"""
Quick manual test script for resume_parser.py — Task 4.2.
Run with: python -m tests.manual.test_resume_parser
(from inside the backend/ folder, with your venv activated)

You'll need a real resume PDF for the full test — update RESUME_PATH below
to point to one on your machine (any PDF resume works).
"""
import asyncio

from app.services.resume_parser import extract_text_from_pdf, parse_resume_with_llm

RESUME_PATH = "test_resume.pdf"  # <-- put a real resume PDF here to test


def test_pdf_extraction():
    print("\n=== 1. PDF text extraction ===")
    try:
        with open(RESUME_PATH, "rb") as f:
            file_bytes = f.read()
    except FileNotFoundError:
        print(f"No file found at '{RESUME_PATH}'. Put a resume PDF there and re-run.")
        return None

    text = extract_text_from_pdf(file_bytes)
    print(f"Extracted {len(text)} characters. First 300 chars:\n")
    print(text[:300])
    return text


def test_invalid_pdf():
    print("\n=== 2. Error handling ===")
    try:
        extract_text_from_pdf(b"")
        print("FAIL: should have raised ValueError on empty bytes")
    except ValueError as e:
        print("OK - empty bytes raises ValueError:", e)

    try:
        extract_text_from_pdf(b"not a real pdf")
        print("FAIL: should have raised ValueError on garbage bytes")
    except ValueError as e:
        print("OK - invalid PDF raises ValueError:", e)


async def test_llm_parsing(raw_text: str):
    print("\n=== 3. LLM structured parsing (needs GROQ_API_KEY in .env) ===")
    result = await parse_resume_with_llm(raw_text)
    import json
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    test_invalid_pdf()
    text = test_pdf_extraction()
    if text:
        asyncio.run(test_llm_parsing(text))
    print("\n=== Done ===")
