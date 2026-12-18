"""
Evaluation Tasks — Celery tasks for the candidate resume pipeline.

process_resume_task is the bridge between the synchronous Celery worker
and the async resume_intelligence_agent: it opens a DB session, runs the
agent via asyncio.run(), and closes the session — mirroring the pattern
established in pipeline_tasks.py for LangGraph invocation.

process_assessment_task grades an assessment submission (MCQ exact match,
coding via Judge0, written via Groq) — see services/assessment_scoring.py for
the payload contract and scoring rules.
"""
import asyncio
import logging
from typing import Optional

from app.tasks.celery_app import celery_app
from app.database import SessionLocal
from app.agents.resume_intelligence import resume_intelligence_agent
from app.services.assessment_scoring import evaluate_assessment

logger = logging.getLogger("hireflow.tasks.evaluation")


@celery_app.task(
    bind=True,
    max_retries=3,
    default_retry_delay=30,
    name="tasks.process_resume",
)
def process_resume_task(self, candidate_id: str, campaign_id: str, company_id: str):
    """Parses and scores one candidate's resume.

    Queued once per candidate right after upload (see api/resumes.py).
    resume_intelligence_agent already marks the resume "failed" and
    commits that state before raising on error -- this task's job is just
    to run it and hand transient failures to Celery's retry mechanism.
    """
    logger.info(f"[Tasks:ProcessResume] Starting - candidate={candidate_id}")
    db = SessionLocal()

    try:
        result = asyncio.run(
            resume_intelligence_agent(
                candidate_id=candidate_id,
                campaign_id=campaign_id,
                company_id=company_id,
                db=db,
            )
        )
        logger.info(f"[Tasks:ProcessResume] Completed - candidate={candidate_id}: {result}")

        # NOTE: evaluation is intentionally NOT auto-triggered here.
        # Applications are rolling, not a fixed batch, so "all resumes
        # processed" doesn't reliably mean "ready to shortlist" -- HR
        # decides when the window is effectively closed and triggers
        # evaluation manually via POST /campaigns/{id}/evaluate
        # (see api/resumes.py), informed by GET .../resumes/status.

        return {"status": "ok", **result}

    except ValueError as e:
        # Candidate/resume/campaign not found -- not a transient error,
        # retrying won't help, so fail the task outright.
        logger.error(f"[Tasks:ProcessResume] Non-retryable error - candidate={candidate_id}: {e}")
        return {"status": "error", "candidate_id": candidate_id, "reason": str(e)}

    except Exception as e:
        logger.error(
            f"[Tasks:ProcessResume] Error - candidate={candidate_id}: {e}", exc_info=True
        )
        raise self.retry(exc=e, countdown=30)

    finally:
        db.close()


@celery_app.task(
    bind=True,
    max_retries=3,
    default_retry_delay=30,
    name="tasks.process_assessment",
)
def process_assessment_task(self, candidate_id: str, round_id: Optional[str], submission: dict):
    """Grades one candidate's assessment submission and saves the result.

    Retry policy matters here because coding runs on a rate-limited API:
      * bad payload / unknown ids      -> ValueError, returned as an error (no retry)
      * Judge0 quota exhausted / key   -> handled INSIDE the scorer: the coding
        section is flagged for manual review (auto_evaluated=False), no retry
      * network / 5xx / unexpected     -> retried; Judge0 results are cached, so
        questions already graded cost no further API requests
    """
    logger.info(f"[Tasks:ProcessAssessment] Starting - candidate={candidate_id} round={round_id}")
    db = SessionLocal()

    try:
        result = asyncio.run(evaluate_assessment(candidate_id, round_id, submission, db))
        logger.info(f"[Tasks:ProcessAssessment] Completed - candidate={candidate_id}: {result}")
        return {"status": "ok", **result}

    except ValueError as e:
        db.rollback()
        logger.error(f"[Tasks:ProcessAssessment] Non-retryable error - candidate={candidate_id}: {e}")
        return {"status": "error", "candidate_id": candidate_id, "reason": str(e)[:500]}

    except Exception as e:
        db.rollback()
        logger.error(
            f"[Tasks:ProcessAssessment] Error - candidate={candidate_id}: {e}", exc_info=True
        )
        raise self.retry(exc=e, countdown=30)

    finally:
        db.close()
