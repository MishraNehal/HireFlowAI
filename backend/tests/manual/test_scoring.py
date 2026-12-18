"""
Quick manual test script for scoring.py — Task 4.1.
Run with: python -m tests.manual.test_scoring
(from inside the backend/ folder, with your venv activated)
"""
import asyncio
import json

from app.services.scoring import (
    calculate_skills_score,
    calculate_education_score,
    calculate_certification_score,
    get_recommendation,
    score_candidate,
)


def test_rule_based():
    print("\n=== 1. Exact-match skills test ===")
    result = calculate_skills_score(
        ["Python", "SQL", "Git"],
        ["Python", "SQL", "FastAPI", "Git", "Docker"],
    )
    print(result)
    print("Expected: (24.0, ['Python', 'SQL', 'Git'], ['FastAPI', 'Docker'])")

    print("\n=== 2. Non-tech education tiers ===")
    print("B.Com  ->", calculate_education_score([{"degree": "B.Com Honours"}]), "(expected 15.0)")
    print("12th   ->", calculate_education_score([{"degree": "12th standard"}]), "(expected 8.0)")

    print("\n=== 3. Recommendation buckets ===")
    print(get_recommendation(75), "(expected strong_match)")
    print(get_recommendation(50), "(expected moderate_match)")
    print(get_recommendation(20), "(expected weak_match)")


def test_semantic_skills():
    print("\n=== 4. Semantic skill matching (loads sentence-transformers, first run is slow) ===")
    result = calculate_skills_score(["MS Excel", "Python"], ["Excel", "Cloud Computing"])
    print(result)
    print("Expected: Excel should be matched, Cloud Computing should stay missing")


def test_certifications():
    print("\n=== 5. Certification relevance bonus ===")
    result = calculate_certification_score(
        ["AWS Certified Cloud Practitioner", "Yoga Instructor Certificate"],
        ["AWS", "Python"],
        "Backend Developer",
    )
    print(result)
    print("Expected: bonus=1.0, only the AWS cert counted as relevant")


async def test_full_pipeline():
    print("\n=== 6. Full pipeline (needs GROQ_API_KEY in .env) ===")
    result = await score_candidate(
        candidate_skills=["Python", "FastAPI", "PostgreSQL", "MS Excel"],
        required_skills=["Python", "FastAPI", "Docker", "Excel"],
        education=[{"degree": "B.Tech Computer Science", "institution": "AITR Indore"}],
        projects=[{
            "name": "Campus Recruitment Bot",
            "tech_stack": "FastAPI, LangGraph",
            "description": "Built an autonomous hiring pipeline",
        }],
        experience=[],
        job_role="Backend Developer Intern",
        experience_level="fresher",
        certifications=["AWS Certified Cloud Practitioner"],
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    test_rule_based()
    test_semantic_skills()
    test_certifications()
    asyncio.run(test_full_pipeline())
    print("\n=== Done ===")
