"""
LIVE Judge0 smoke test -- Task 4.9.   Run: python test_judge0_live.py

Spends real RapidAPI quota (free plan = 50 requests/day), so by default it
runs ONE evaluation (about 3 requests). Options:

    python test_judge0_live.py                 1 evaluation  (~3 requests)
    python test_judge0_live.py --all           3 evaluations: pass / partial / compile error (~9 requests)
    python test_judge0_live.py --cache-check   run the first evaluation twice; the 2nd should cost 0
                                               requests (from_cache=True). If Redis is unreachable it
                                               will cost 3 more.
"""
import asyncio
import sys

from app.services.judge0 import (
    Judge0NotConfigured, Judge0QuotaExceeded, evaluate_code,
)

TESTS = [
    {"input": "1 2", "expected_output": "3"},
    {"input": "10 20", "expected_output": "30"},
    {"input": "-5 5", "expected_output": "0"},
]

CASES = {
    "PASS (all 3 test cases)": (71, "a, b = map(int, input().split())\nprint(a + b)\n"),
    "PARTIAL (wrong when negative -> expect 2/3)": (71, "a, b = map(int, input().split())\nprint(a + b if a >= 0 else 999)\n"),
    "COMPILE ERROR (C++)": (54, "#include <iostream>\nint main() { int a, b std::cin >> a >> b; }\n"),
}


async def run_case(label, lang, source):
    print(f"\n=== {label} ===")
    res = await evaluate_code(source, lang, TESTS, time_limit=2.0)
    print(f"status={res['status']}  passed={res['passed']}/{res['total']}  score={res['score']}/25  "
          f"runtime={res['runtime_ms']}ms")
    print(f"from_cache={res['from_cache']}  quota_remaining={res['quota_remaining']}")
    for r in res["results"]:
        print(f"   test {r['test_case']}: {r['status']:14s} {r['time_ms']}ms  {r['error'] or ''}")
    if res["compile_output"]:
        print("   compile output:", res["compile_output"][:200])
    return res


async def main(argv):
    items = list(CASES.items()) if "--all" in argv else list(CASES.items())[:1]
    try:
        for label, (lang, src) in items:
            await run_case(label, lang, src)

        if "--cache-check" in argv:
            label, (lang, src) = items[0]
            print("\n--- repeating the first evaluation: should be served from cache ---")
            res = await run_case(label + " [repeat]", lang, src)
            print("CACHE WORKS" if res["from_cache"]
                  else "CACHE MISS (Redis unreachable?) -- this repeat spent real requests")
    except Judge0NotConfigured as e:
        print("\nNOT CONFIGURED:", e)
    except Judge0QuotaExceeded as e:
        print("\nQUOTA:", e)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
