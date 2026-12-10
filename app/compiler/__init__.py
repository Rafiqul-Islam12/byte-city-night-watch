"""Rule compiler (stub until P3)."""
from __future__ import annotations


class CompilationFailed(Exception):
    pass


async def compile_ruleset(ruleset: dict) -> dict:
    """Stub: returns an empty compiled ruleset keeping the default outcome."""
    default = ruleset.get("default") if isinstance(ruleset, dict) else None
    return {
        "version": ruleset.get("version") if isinstance(ruleset, dict) else None,
        "default": default if isinstance(default, dict) else {"decision": "APPROVE", "reason": "NONE"},
        "rules": [],
    }
