"""Rule compiler: English ruleset -> compiled ruleset.

Compiled ruleset: {"version", "default": {decision, reason},
                   "rules": [{id, priority, enabled, when, then: {decision, reason, freeze}, stop}]}
Only enabled rules are compiled (disabled rules never affect a decision or the facts).

NIGHTWATCH_COMPILER=fixture -> FixtureCompiler (exact Night 0 texts; unknown text fails).
Otherwise the stub keeps only the default outcome (LLM chain arrives in P3).
"""
from __future__ import annotations

import os

from app.compiler.fixtures import FixtureCompiler

DEFAULT_OUTCOME = {"decision": "APPROVE", "reason": "NONE"}


class CompilationFailed(Exception):
    pass


def default_of(ruleset) -> dict:
    default = ruleset.get("default") if isinstance(ruleset, dict) else None
    return default if isinstance(default, dict) else dict(DEFAULT_OUTCOME)


def empty_ruleset(ruleset) -> dict:
    """The ruleset with its default but no rules (also used after a failed SESSION_START)."""
    return {"version": ruleset.get("version") if isinstance(ruleset, dict) else None,
            "default": default_of(ruleset), "rules": []}


async def compile_ruleset(ruleset: dict) -> dict:
    out = empty_ruleset(ruleset)
    if os.environ.get("NIGHTWATCH_COMPILER", "").lower() != "fixture":
        return out
    compiler = FixtureCompiler()
    for rule in ruleset.get("rules") or []:
        if not isinstance(rule, dict) or rule.get("enabled") is not True:
            continue
        compiled = compiler.compile_text(rule.get("text"))
        if compiled is None:
            raise CompilationFailed(rule.get("id"))
        out["rules"].append({"id": rule.get("id"), "priority": rule.get("priority"), "enabled": True,
                             **compiled})
    return out
