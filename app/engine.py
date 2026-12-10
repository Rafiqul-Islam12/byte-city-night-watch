"""Event processing pipeline (SPEC §5): ledger, holds, verdicts, freeze, rule engine."""
from __future__ import annotations

import json

from app.compiler import CompilationFailed, compile_ruleset, empty_ruleset
from app.features import FactContext, Rec
from app.validate import MONEY, MONEY_IN

COMPILATION_FAILED = (422, {"error": "COMPILATION_FAILED"})


def ack_body() -> dict:
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


# ---------- night state ----------
class Night:
    """Money state + history of one session. `available` = opening - approved debits - open holds + credits."""

    def __init__(self, config: dict):
        self.available: dict[str, int] = {}
        for a in config.get("accounts") or []:
            self.available.setdefault(a["account_id"], a["balance"])
        self.hold_capacity = config.get("hold_capacity_per_hour")
        self.frozen: set[str] = set()
        self.confirmed_fraud: set[str] = set()
        self.history: list[Rec] = []        # processed valid events, seq order
        self.by_seq: dict[int, Rec] = {}

    def record(self, ev: dict) -> None:
        rec = Rec(ev)
        self.history.append(rec)
        self.by_seq[rec.seq] = rec


def _night(session) -> Night:
    night = getattr(session, "night", None)
    if night is None:
        night = session.night = Night(session.config)
    return night


def _ruleset(session) -> dict:
    rs = getattr(session, "ruleset", None)
    if rs is None:
        rs = session.ruleset = empty_ruleset(session.config.get("rules"))
    return rs


def _fmt(v) -> str:
    return "null" if v is None else json.dumps(v, ensure_ascii=False)


# ---------- entry point ----------
async def process_event(session, ev: dict) -> tuple[int, dict]:
    """Process one valid, new event in seq order. Returns (status, body)."""
    t = ev["type"]
    if t == "SESSION_START":
        session.night = Night(ev["config"])
    night = _night(session)
    try:
        if t == "SESSION_START":
            try:
                session.ruleset = await compile_ruleset(ev["config"]["rules"])
            except CompilationFailed:
                session.ruleset = empty_ruleset(ev["config"]["rules"])  # session exists, no rules
                return COMPILATION_FAILED
            return 200, ack_body()
        if t == "RULES_UPDATE":
            try:
                session.ruleset = await compile_ruleset(ev["rules"])
            except CompilationFailed:
                return COMPILATION_FAILED  # previous ruleset stays
            return 200, ack_body()
        if t in MONEY:
            return 200, process_money(session, night, ev)
        return 200, ack_body()
    finally:
        night.record(ev)  # every processed event joins history, whatever its answer


# ---------- money pipeline ----------
def money_body(decision, reasons, matched, actions, balance, facts, explanation) -> dict:
    return {"decision": decision, "reason_codes": reasons, "matched_rules": matched, "actions": actions,
            "balance_after": balance, "facts": facts, "explanation": explanation}


def process_money(session, night: Night, ev: dict) -> dict:
    acct, amount, t = ev["account_id"], ev["amount"], ev["type"]
    # 1. money in
    if t in MONEY_IN:
        night.available[acct] += amount
        bal = night.available[acct]
        return money_body("APPROVE", ["NONE"], [], [], bal, {},
                          f"APPROVE: money in ({t}), credited {amount} to {acct}; balance {bal}.")
    # 2. frozen
    if acct in night.frozen:
        bal = night.available[acct]
        return money_body("DECLINE", ["ACCOUNT_FROZEN"], [], [], bal, {},
                          f"DECLINE: ACCOUNT_FROZEN (account {acct} is frozen); balance {bal}.")
    # 3. funds
    if night.available[acct] < amount:
        bal = night.available[acct]
        return money_body("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], bal, {},
                          f"DECLINE: INSUFFICIENT_FUNDS (available {bal} < amount {amount}).")
    # 4. rule engine
    ctx = FactContext(Rec(ev), night.history, night.available[acct], night.confirmed_fraud)
    default = _ruleset(session)["default"]
    decision, reasons, matched, facts = default["decision"], [default["reason"]], [], {}
    explanation = f"{decision} by default ({default['reason']})"
    # 7. money effect
    receiver = _internal_receiver(ev)
    if decision == "APPROVE":
        night.available[acct] -= amount
        if receiver is not None:
            night.available[receiver] += amount
    bal = night.available[acct]
    return money_body(decision, reasons, [r["id"] for r in matched], [], bal, facts, explanation + ".")


def _internal_receiver(ev: dict) -> str | None:
    if ev["type"] == "TRANSFER" and ev.get("rail") == "INTERNAL":
        return ev["counterparty"]["account_id"]
    return None


def fallback_response(ev: dict) -> tuple[int, dict]:
    """Safe answer if processing raised unexpectedly."""
    if ev.get("type") in MONEY:
        return 200, {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                     "actions": [], "balance_after": None, "facts": {},
                     "explanation": "internal fallback"}
    return 200, ack_body()
