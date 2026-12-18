"""
LIVE assessment-scoring test -- Task 4.9.   Run: python -m tests.manual.test_assessment_live

Grades a sample submission for a REAL candidate in your Supabase DB (MCQ exact
match + written answers via real Groq), prints the result, then UNDOES its
changes (deletes the AssessmentResult it created and restores the candidate's
status) so your dashboard numbers stay clean.

    python -m tests.manual.test_assessment_live                 MCQ + written, no Judge0 (spends 0 Judge0 quota)
    python -m tests.manual.test_assessment_live --with-coding   also grades 1 coding question (~3 Judge0 requests)
    python -m tests.manual.test_assessment_live --keep          don't undo (keeps the result in the DB)
"""
import asyncio
import json
import sys
from uuid import UUID

from app.database import SessionLocal
from app.models.candidate import AssessmentResult, Candidate
from app.services.assessment_scoring import evaluate_assessment

# Test Student from your earlier uploads -- change if you like.
CANDIDATE_ID = "ad345b25-c00b-44ae-af5a-e3c2d4437148"

MCQ = {
    "answers": {"q1": "B", "q2": " c ", "q3": "A"},
    "answer_key": {"q1": "B", "q2": "C", "q3": "D", "q4": "A"},   # expect 2/4 = 50%
}
WRITTEN = [
    {"question_id": "w1", "question": "Explain what a REST API is.",
     "answer": "A REST API exposes resources over HTTP using standard verbs like GET and POST, and is stateless: "
               "each request carries everything the server needs.",
     "rubric": "Mentions HTTP resources/verbs and statelessness.", "max_score": 10},
    {"question_id": "w2", "question": "What is the difference between SQL and NoSQL databases?",
     "answer": "Databases are used to store things.",       # deliberately weak -> expect a low score
     "rubric": "Relational/tabular vs flexible schema, with an example of each.", "max_score": 10},
]
CODING = [{
    "question_id": "c1", "language_id": 71,
    "source_code": "a, b = map(int, input().split())\nprint(a + b)\n",
    "test_cases": [{"input": "1 2", "expected_output": "3"}, {"input": "10 20", "expected_output": "30"}],
}]


async def main(argv):
    submission = {"mcq": MCQ, "written": WRITTEN, "time_taken_mins": 25}
    if "--with-coding" in argv:
        submission["coding"] = CODING

    db = SessionLocal()
    try:
        candidate = db.get(Candidate, UUID(CANDIDATE_ID))
        if candidate is None:
            print("Candidate not found -- edit CANDIDATE_ID at the top of this file.")
            return
        candidate_id = candidate.id
        original_status = candidate.status
        existing = {r.id for r in db.query(AssessmentResult).filter(AssessmentResult.candidate_id == candidate_id)}

        print(f"Grading submission for {candidate.name} (status: {original_status.value}) ...")
        summary = await evaluate_assessment(CANDIDATE_ID, None, submission, db)

        print("\n=== RESULT ===")
        print(json.dumps(summary, indent=2))
        row = (db.query(AssessmentResult)
               .filter(AssessmentResult.candidate_id == candidate_id, AssessmentResult.round_id.is_(None)).first())
        print("\n=== STORED NOTES ===")
        print(json.dumps(json.loads(row.evaluation_notes), indent=2)[:3500])
        print("\ncandidate status now:", db.get(Candidate, candidate_id).status.value)

        if "--keep" in argv:
            print("\n--keep given: result left in the database.")
        else:
            for r in db.query(AssessmentResult).filter(AssessmentResult.candidate_id == candidate_id).all():
                if r.id not in existing:
                    db.delete(r)
            db.get(Candidate, candidate_id).status = original_status
            db.commit()
            print(f"\nUndone: test result deleted, status restored to '{original_status.value}'.")
    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
