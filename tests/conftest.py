import os

# LLM tests run only if LLM_PROVIDERS is in the real environment, or with NIGHTWATCH_LLM_TESTS=1
# (then the local .env is loaded). Decided here, before app.main loads .env for local runs.
os.environ.setdefault("NIGHTWATCH_LLM_TESTS", "1" if os.environ.get("LLM_PROVIDERS") else "0")

# Tests run against the exact Night 0 compilations (no LLM).
os.environ.setdefault("NIGHTWATCH_COMPILER", "fixture")
