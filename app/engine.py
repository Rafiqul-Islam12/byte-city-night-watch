"""Event processing pipeline (money pipeline is a placeholder until P2)."""
from __future__ import annotations

from app.compiler import CompilationFailed, compile_ruleset
from app.validate import MONEY

COMPILATION_FAILED = (422, {"error": "COMPILATION_FAILED"})


def ack_body() -> dict:
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


async def process_event(session, ev: dict) -> tuple[int, dict]:
    """Process one valid, new event in seq order. Returns (status, body)."""
    t = ev["type"]
    if t == "SESSION_START":
        try:
            session.ruleset = await compile_ruleset(ev["config"]["rules"])
        except CompilationFailed:
            session.ruleset = None  # session exists with no rules
            return COMPILATION_FAILED
        return 200, ack_body()
    if t == "RULES_UPDATE":
        try:
            session.ruleset = await compile_ruleset(ev["rules"])
        except CompilationFailed:
            return COMPILATION_FAILED  # previous ruleset stays
        return 200, ack_body()
    if t in MONEY:
        # Placeholder: P2 implements the 7-step pipeline.
        return 200, {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                     "actions": [], "balance_after": None, "facts": {},
                     "explanation": "placeholder"}
    return 200, ack_body()


def fallback_response(ev: dict) -> tuple[int, dict]:
    """Safe answer if processing raised unexpectedly."""
    if ev.get("type") in MONEY:
        return 200, {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                     "actions": [], "balance_after": None, "facts": {},
                     "explanation": "internal fallback"}
    return 200, ack_body()
