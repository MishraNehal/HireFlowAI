"""
Manual test script for evaluation_node -- Task 4.4.
Run with: python -m tests.manual.test_evaluation
(from inside backend/, with your venv activated)

This bypasses the full LangGraph pipeline (which needs a complete run
through hiring_intelligence -> ... -> checkpoint_shortlist approval to
reach this node naturally) and calls evaluation_node() directly against
your real Supabase DB -- exercising the exact same DB logic, just without
needing a full graph run first.

Uses the campaign_id you already uploaded Test 1/2/3 Student resumes
against, so it should find those real scored candidates.
"""
from app.agents.evaluation import evaluation_node
from app.database import SessionLocal

# ── Fill in your real campaign_id (the one Test 1/2/3 Student were uploaded to) ──
CAMPAIGN_ID = "0861deb6-fb07-4061-9441-fb4bff1d7e03"
COMPANY_ID = "REPLACE_ME"  # not strictly used by evaluation_node's DB query, but kept for state shape


def main():
    db = SessionLocal()
    try:
        state = {
            "campaign_id": CAMPAIGN_ID,
            "company_id": COMPANY_ID,
            "workflow_config": {},  # uses defaults: top 30% OR score >= 60
        }

        result = evaluation_node(state, db=db)

        print("\n=== RESULT ===")
        print("current_stage:", result["current_stage"])
        print("error:", result["error"])
        print(f"\nShortlisted ({len(result['shortlisted'])}):")
        for c in result["shortlisted"]:
            print(f"  rank={c['rank']}  {c['name']:20s}  score={c['total_score']}  {c['recommendation']}")

        # ── Verify against the DB directly ──────────────────────────────────
        from app.models.candidate import Candidate
        from uuid import UUID
        all_candidates = db.query(Candidate).filter(Candidate.campaign_id == UUID(CAMPAIGN_ID)).all()
        print(f"\n=== DB STATUS CHECK ({len(all_candidates)} candidates in this campaign) ===")
        for c in all_candidates:
            score = c.score.total_score if c.score else "N/A"
            print(f"  {c.name:20s}  status={c.status.value:15s}  score={score}")

    finally:
        db.close()


if __name__ == "__main__":
    main()
