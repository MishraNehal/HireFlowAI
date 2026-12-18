"""
Judge0 service -- runs candidate code against test cases and scores it.

Milestone 4, Task 4.9.

Quota-conscious by design. The free RapidAPI plan allows 50 requests/day, so
one evaluation is ONE batch POST (all test cases together) plus a few GET
polls -- typically 2-4 requests, never one request per test case.
Judge0 does the output comparison itself (expected_output), so we never need
to fetch stdout.

Other safeguards:
  * Results are cached in Redis (24h) by a hash of language + code + tests, so
    Celery retries and repeated runs don't re-spend quota.
  * A 429 raises Judge0QuotaExceeded immediately -- no automatic retrying.
  * Remaining quota is read from RapidAPI's response headers and logged.

Works with RapidAPI out of the box. To use another Judge0 host later, add
optional JUDGE0_BASE_URL and JUDGE0_AUTH_HEADER to config.Settings (see
_connection()); no other code changes.
"""
import asyncio
import base64
import hashlib
import json
import logging
from typing import Any, Optional

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

# language_id values for Judge0 CE (any valid Judge0 id is accepted)
LANGUAGE_IDS = {"python": 71, "javascript": 63, "cpp": 54, "java": 62, "c": 50}

MAX_CODING_SCORE = 25.0       # spec: score = passed / total * 25
MAX_TEST_CASES = 20           # Judge0's default batch-size limit
MAX_SOURCE_BYTES = 64 * 1024
MIN_TIME_LIMIT = 0.5
MAX_TIME_LIMIT = 10.0
HTTP_TIMEOUT = 20.0
CACHE_TTL_SECONDS = 24 * 3600
LOW_QUOTA_WARNING = 5

# Seconds to wait before each poll; every poll is one API request, so this is
# a short first wait (most runs finish in ~1-2s) then backs off.
POLL_DELAYS = (1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 5.0, 5.0)

# Judge0 status ids
_IN_QUEUE, _PROCESSING = 1, 2
_ACCEPTED, _WRONG_ANSWER, _TIME_LIMIT, _COMPILE_ERROR = 3, 4, 5, 6
_RUNTIME_ERRORS = {7, 8, 9, 10, 11, 12, 14}
_PENDING_IDS = {_IN_QUEUE, _PROCESSING}


class Judge0Error(Exception):
    """Judge0 failed in a way that may be transient (network, 5xx, timeout)."""


class Judge0NotConfigured(Judge0Error):
    """Missing/rejected API key or plan. Retrying will not help."""


class Judge0QuotaExceeded(Judge0Error):
    """Daily/hourly quota used up (HTTP 429). Retrying will not help."""


class Judge0Timeout(Judge0Error):
    """Submissions were still queued/running after the last poll."""


# Replaceable in tests so polling doesn't actually sleep.
_sleep = asyncio.sleep


# -- public API ----------------------------------------------------------------

async def evaluate_code(
    source_code: str,
    language_id: int,
    test_cases: list,
    time_limit: float = 2.0,
    *,
    use_cache: bool = True,
    client: Optional[httpx.AsyncClient] = None,
) -> dict:
    """Runs source_code against every test case and returns:

        {
          "passed": int, "total": int,
          "score": float,          # passed / total * 25
          "runtime_ms": int,       # slowest test case
          "status": "accepted" | "wrong_answer" | "time_limit"
                    | "compile_error" | "runtime_error" | "error",
          "results": [{"test_case": 1, "status": ..., "time_ms": ..., "error": ...}],
          "compile_output": str | None,
          "quota_remaining": int | None,
          "from_cache": bool,
        }

    test_cases: [{"input": "...", "expected_output": "..."}] ("input" optional).
    Hidden expected outputs are never echoed back in the result.

    Raises ValueError on bad input, Judge0NotConfigured / Judge0QuotaExceeded
    (do not retry), Judge0Error / Judge0Timeout (transient).
    """
    tests = _validate_inputs(source_code, language_id, test_cases)
    time_limit = max(MIN_TIME_LIMIT, min(float(time_limit), MAX_TIME_LIMIT))

    key = _cache_key(language_id, source_code, tests, time_limit)
    if use_cache:
        cached = await _cache_get(key)
        if cached:
            cached["from_cache"] = True
            logger.info("[Judge0] cache hit -- no API requests spent")
            return cached

    base_url, headers = _connection()
    payload = [{
        "language_id": language_id,
        "source_code": _b64(source_code),
        "stdin": _b64(t["input"]),
        "expected_output": _b64(t["expected_output"]),
        "cpu_time_limit": time_limit,
        "wall_time_limit": min(time_limit * 2 + 1, 20.0),
    } for t in tests]

    own_client = client is None
    http = client or httpx.AsyncClient(timeout=HTTP_TIMEOUT)
    try:
        quota: Optional[int] = None

        resp = await _request(http, "POST", f"{base_url}/submissions/batch", headers,
                              params={"base64_encoded": "true"}, json={"submissions": payload})
        quota = _min_quota(quota, _parse_quota(resp.headers))
        tokens = _extract_tokens(resp.json())

        raw, poll_quota = await _poll(http, base_url, headers, tokens)
        quota = _min_quota(quota, poll_quota)
    finally:
        if own_client:
            await http.aclose()

    result = _summarise([raw[t] for t in tokens])
    result["quota_remaining"] = quota
    result["from_cache"] = False
    _log_quota(quota)

    if use_cache and _is_cacheable(result):
        await _cache_set(key, result)
    return result


# -- request plumbing ----------------------------------------------------------

def _connection() -> tuple:
    api_key = settings.JUDGE0_API_KEY
    if not api_key:
        raise Judge0NotConfigured("JUDGE0_API_KEY is not set in .env")
    host = settings.JUDGE0_API_HOST
    base_url = (getattr(settings, "JUDGE0_BASE_URL", "") or f"https://{host}").rstrip("/")
    auth_header = getattr(settings, "JUDGE0_AUTH_HEADER", "")
    if auth_header:
        headers = {auth_header: api_key}
    else:  # RapidAPI
        headers = {"X-RapidAPI-Key": api_key, "X-RapidAPI-Host": host}
    headers["Content-Type"] = "application/json"
    return base_url, headers


async def _request(http: httpx.AsyncClient, method: str, url: str, headers: dict, **kwargs):
    try:
        resp = await http.request(method, url, headers=headers, **kwargs)
    except httpx.HTTPError as e:
        raise Judge0Error(f"Could not reach Judge0: {type(e).__name__}: {e}") from e

    if resp.status_code == 429:
        raise Judge0QuotaExceeded(
            "Judge0 rate/quota limit reached (HTTP 429). The free RapidAPI plan "
            "allows 50 requests/day; try again after the quota resets."
        )
    if resp.status_code in (401, 403):
        raise Judge0NotConfigured(
            f"Judge0 rejected the credentials (HTTP {resp.status_code}). Check "
            "JUDGE0_API_KEY and that you are subscribed to the Judge0 CE plan on RapidAPI."
        )
    if resp.status_code >= 400:
        raise Judge0Error(f"Judge0 returned HTTP {resp.status_code}: {resp.text[:300]}")
    return resp


def _extract_tokens(body: Any) -> list:
    if not isinstance(body, list) or not body:
        raise Judge0Error(f"Unexpected Judge0 response when creating submissions: {str(body)[:300]}")
    tokens = []
    for item in body:
        token = item.get("token") if isinstance(item, dict) else None
        if not token:
            # Judge0 reports per-submission validation problems in place of a token.
            raise Judge0Error(f"Judge0 rejected a submission: {str(item)[:300]}")
        tokens.append(token)
    return tokens


async def _poll(http: httpx.AsyncClient, base_url: str, headers: dict, tokens: list) -> tuple:
    quota: Optional[int] = None
    results: dict = {}
    for delay in POLL_DELAYS:
        await _sleep(delay)
        resp = await _request(
            http, "GET", f"{base_url}/submissions/batch", headers,
            params={
                "tokens": ",".join(tokens),
                "base64_encoded": "true",
                "fields": "token,status_id,time,compile_output,stderr,message",
            },
        )
        quota = _min_quota(quota, _parse_quota(resp.headers))
        submissions = resp.json().get("submissions") or []
        results = {s["token"]: s for s in submissions if isinstance(s, dict) and s.get("token")}
        done = all(
            t in results and (results[t].get("status_id") or _IN_QUEUE) not in _PENDING_IDS
            for t in tokens
        )
        if done:
            return results, quota
    raise Judge0Timeout(
        f"Judge0 still had submissions queued/running after {len(POLL_DELAYS)} polls"
    )


# -- result handling -----------------------------------------------------------

def _case_status(status_id: int) -> str:
    if status_id == _ACCEPTED:
        return "accepted"
    if status_id == _WRONG_ANSWER:
        return "wrong_answer"
    if status_id == _TIME_LIMIT:
        return "time_limit"
    if status_id == _COMPILE_ERROR:
        return "compile_error"
    if status_id in _RUNTIME_ERRORS:
        return "runtime_error"
    return "error"  # 13 = Judge0 internal error, or anything unknown


def _summarise(raw_results: list) -> dict:
    results, statuses = [], []
    compile_output: Optional[str] = None

    for i, r in enumerate(raw_results, start=1):
        status = _case_status(int(r.get("status_id") or 0))
        statuses.append(status)

        try:
            time_ms = int(round(float(r["time"]) * 1000)) if r.get("time") is not None else None
        except (TypeError, ValueError):
            time_ms = None

        detail = None
        if status != "accepted":
            detail = _b64_decode(r.get("stderr")) or _b64_decode(r.get("message")) or None
            if detail:
                detail = detail.strip()[:500]
        if status == "compile_error" and compile_output is None:
            compile_output = (_b64_decode(r.get("compile_output")) or "").strip()[:1000] or None

        results.append({"test_case": i, "status": status, "time_ms": time_ms, "error": detail})

    passed = statuses.count("accepted")
    total = len(statuses)

    if passed == total:
        overall = "accepted"
    elif "compile_error" in statuses:
        overall = "compile_error"
    elif "runtime_error" in statuses:
        overall = "runtime_error"
    elif "time_limit" in statuses:
        overall = "time_limit"
    elif "wrong_answer" in statuses:
        overall = "wrong_answer"
    else:
        overall = "error"

    return {
        "passed": passed,
        "total": total,
        "score": round(passed / total * MAX_CODING_SCORE, 2),
        "runtime_ms": max((r["time_ms"] or 0 for r in results), default=0),
        "status": overall,
        "results": results,
        "compile_output": compile_output,
    }


def _is_cacheable(result: dict) -> bool:
    """Never cache an outcome caused by Judge0 itself misbehaving."""
    return all(r["status"] != "error" for r in result["results"])


# -- input validation ----------------------------------------------------------

def _validate_inputs(source_code: str, language_id: int, test_cases: list) -> list:
    if not isinstance(source_code, str) or not source_code.strip():
        raise ValueError("source_code must be a non-empty string")
    if len(source_code.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ValueError(f"source_code is too large (max {MAX_SOURCE_BYTES // 1024} KB)")
    if not isinstance(language_id, int) or isinstance(language_id, bool) or language_id <= 0:
        raise ValueError("language_id must be a positive integer (71=Python, 63=JavaScript, 54=C++)")
    if not isinstance(test_cases, list) or not test_cases:
        raise ValueError("test_cases must be a non-empty list")
    if len(test_cases) > MAX_TEST_CASES:
        raise ValueError(f"At most {MAX_TEST_CASES} test cases per evaluation")

    tests = []
    for i, tc in enumerate(test_cases, start=1):
        if not isinstance(tc, dict) or "expected_output" not in tc:
            raise ValueError(f"test case {i} must be a dict with 'expected_output' (and optional 'input')")
        tests.append({
            "input": "" if tc.get("input") is None else str(tc["input"]),
            "expected_output": str(tc["expected_output"]),
        })
    return tests


# -- quota header parsing ------------------------------------------------------

def _parse_quota(headers) -> Optional[int]:
    """RapidAPI reports remaining calls in x-ratelimit-*-remaining headers (the
    exact names vary per plan/object), so take the smallest numeric value."""
    values = []
    for name, value in headers.items():
        lname = name.lower()
        if lname.startswith("x-ratelimit") and "remaining" in lname:
            try:
                values.append(int(float(value)))
            except (TypeError, ValueError):
                continue
    return min(values) if values else None


def _min_quota(a: Optional[int], b: Optional[int]) -> Optional[int]:
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


def _log_quota(quota: Optional[int]) -> None:
    if quota is None:
        return
    if quota <= LOW_QUOTA_WARNING:
        logger.warning(f"[Judge0] Only {quota} API request(s) left on your quota")
    else:
        logger.info(f"[Judge0] {quota} API request(s) left on your quota")


# -- encoding helpers ----------------------------------------------------------

def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _b64_decode(value: Optional[str]) -> str:
    if not value:
        return ""
    try:
        return base64.b64decode(value).decode("utf-8", "replace")
    except Exception:
        return ""


# -- result cache (Redis, best-effort) -----------------------------------------

def _cache_key(language_id: int, source_code: str, tests: list, time_limit: float) -> str:
    digest = hashlib.sha256(json.dumps(
        {"l": language_id, "s": source_code, "t": tests, "tl": time_limit},
        sort_keys=True,
    ).encode("utf-8")).hexdigest()
    return f"judge0:v1:{digest}"


def _redis_url() -> str:
    url = settings.REDIS_URL
    if url.startswith("rediss://") and "ssl_cert_reqs" not in url:
        url += ("&" if "?" in url else "?") + "ssl_cert_reqs=CERT_NONE"
    return url


async def _with_redis(op):
    """Runs op(client) on a short-lived client (Celery calls asyncio.run per
    task, so a long-lived async client would be bound to a dead event loop).
    Any failure just means 'no cache'."""
    try:
        import redis.asyncio as aioredis
        client = aioredis.from_url(_redis_url(), socket_timeout=2, socket_connect_timeout=2)
        try:
            return await op(client)
        finally:
            closer = getattr(client, "aclose", None) or client.close
            await closer()
    except Exception as e:
        logger.debug(f"[Judge0] cache unavailable ({type(e).__name__}: {e})")
        return None


async def _cache_get(key: str) -> Optional[dict]:
    async def op(client):
        raw = await client.get(key)
        return json.loads(raw) if raw else None
    return await _with_redis(op)


async def _cache_set(key: str, value: dict) -> None:
    async def op(client):
        await client.set(key, json.dumps(value), ex=CACHE_TTL_SECONDS)
    await _with_redis(op)
