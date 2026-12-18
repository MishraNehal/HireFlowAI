"""
Manual test script for resume_intelligence_agent — Task 4.3.
Run with: python -m tests.manual.test_resume_intelligence
(from inside backend/, with your venv activated)

This hits your REAL Supabase DB, REAL Supabase Storage, and REAL Groq —
so it needs a candidate + resume that actually exist in your DB, with the
resume PDF already uploaded to Supabase Storage at the expected path:
    resumes/{company_id}/{campaign_id}/{candidate_id}/resume.pdf

Since Task 4.6 (upload API) isn't built yet, you'll need to manually:
  1. Insert a Candidate + Resume row for your test company/campaign
  2. Upload a resume PDF to Supabase Storage at the path above
  3. Fill in the IDs below
"""
import asyncio

from app.agents.resume_intelligence import resume_intelligence_agent
from app.database import SessionLocal

# ── Fill these in with real IDs from your Supabase data ─────────────────────
COMPANY_ID = "REPLACE_ME"
CAMPAIGN_ID = "REPLACE_ME"
CANDIDATE_ID = "REPLACE_ME"


async def main():
    db = SessionLocal()
    try:
        result = await resume_intelligence_agent(
            candidate_id=CANDIDATE_ID,
            campaign_id=CAMPAIGN_ID,
            company_id=COMPANY_ID,
            db=db,
        )
        print("\n=== RESULT ===")
        print(result)
    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
