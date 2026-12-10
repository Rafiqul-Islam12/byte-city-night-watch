import os

# Tests run against the exact Night 0 compilations (no LLM).
os.environ.setdefault("NIGHTWATCH_COMPILER", "fixture")
