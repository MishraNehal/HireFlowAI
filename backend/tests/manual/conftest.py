# These are manual smoke-test scripts that talk to real services (Groq, Supabase,
# Judge0). Run them one at a time from the backend/ folder, for example:
#     python -m tests.manual.test_scoring
# pytest must never collect them as automated tests.
collect_ignore_glob = ["test_*.py"]
