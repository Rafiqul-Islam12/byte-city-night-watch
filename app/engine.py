"""Event processing pipeline (SPEC §5): ledger, holds, verdicts, freeze, rule engine."""
from __future__ import annotations

import json
import logging

from app.compiler import CompilationFailed, compile_ruleset, empty_ruleset
from app.evaluator import MISSING, collect_facts, evaluate
from app.features import FactContext, Rec, get_path, is_engine_fact
from app.validate import MONEY, MONEY_IN

COMPILATION_FAILED = (422, {"error": "COMPILATION_FAILED"})
log = logging.getLogger("nightwatch.engine")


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
        self.holds: dict[int, Hold] = {}    # seq of the final HOLD -> hold
        self.holds_per_hour: dict[str, int] = {}

    def record(self, ev: dict) -> None:
        rec = Rec(ev)
        self.history.append(rec)
        self.by_seq[rec.seq] = rec

    def hold_slot_free(self, bucket: str) -> bool:
        """True if this Dhaka date+hour still has a hold slot (does not consume it)."""
        cap = self.hold_capacity if type(self.hold_capacity) is int else 0
        return self.holds_per_hour.get(bucket, 0) < cap


class Hold:
    """Amount reserved by a final HOLD; `receiver` = INTERNAL payee credited on a LEGIT verdict."""
    __slots__ = ("account_id", "amount", "receiver", "open")

    def __init__(self, account_id: str, amount: int, receiver: str | None):
        self.account_id, self.amount, self.receiver, self.open = account_id, amount, receiver, True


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
        if t == "ANALYST_VERDICT":
            apply_verdict(night, ev)
        return 200, ack_body()
    finally:
        night.record(ev)  # every processed event joins history, whatever its answer


# ---------- analyst verdicts ----------
def apply_verdict(night: Night, ev: dict) -> None:
    """Resolve an open hold (FRAUD releases, LEGIT captures) and mark FRAUD transfer payees.

    Anything else (not a final HOLD, already resolved, never processed, given up, future seq,
    not money) has no money effect.
    """
    ref, verdict = ev["ref_seq"], ev["verdict"]
    hold = night.holds.get(ref)
    if hold is not None and hold.open:
        if verdict == "FRAUD":
            night.available[hold.account_id] += hold.amount     # release
        elif hold.receiver is not None:
            night.available[hold.receiver] += hold.amount       # capture: INTERNAL payee credited now
        hold.open = False
    if verdict == "FRAUD":
        rec = night.by_seq.get(ref)
        if rec is not None and rec.type == "TRANSFER":
            payee = get_path(rec.ev, "counterparty.account_id")
            if payee is not MISSING:
                night.confirmed_fraud.add(payee)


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
    # 4-7 are TRANSACTIONAL: compute the answer and every state change first (no mutation), then apply.
    # If planning raises, nothing changes and the answer comes from steps 1-3 only.
    try:
        body, changes = plan_rules_step(session, night, ev)
    except Exception:
        log.exception("rule step failed for seq %s; no state changed", ev.get("seq"))
        bal = night.available[acct]
        return money_body("APPROVE", ["NONE"], [], [], bal, {},
                          f"APPROVE: internal error in the rule step; no money moved; balance {bal}.")
    apply_changes(night, changes)
    body["balance_after"] = night.available[acct]
    return body


def plan_rules_step(session, night: Night, ev: dict) -> tuple[dict, dict]:
    """Steps 4-7 without touching `night`. Returns (body without balance_after, changes)."""
    acct, amount = ev["account_id"], ev["amount"]
    changes: dict = {"bucket": None, "freeze": None, "deltas": [], "hold": None}
    # 4. rule engine
    ctx = FactContext(Rec(ev), night.history, night.available[acct], night.confirmed_fraud)
    decision, reasons, matched, facts = run_rules(_ruleset(session), ctx)
    explanation = explain_rules(decision, reasons, matched, facts)
    # 5. hold capacity: only final HOLDs consume it, per Dhaka date + clock hour of ts
    if decision == "HOLD":
        bucket = ctx.cur.date.isoformat() + f"T{ctx.cur.hour:02d}"
        if night.hold_slot_free(bucket):
            changes["bucket"] = bucket
        else:
            decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            explanation = (f"APPROVE: HOLD_CAPACITY_EXCEEDED ({night.hold_capacity} holds already used in "
                           f"hour {bucket}:00); rules said {explanation}")
    # 6. freeze: final DECLINE and any matched DECLINE rule says freeze
    actions = []
    if decision == "DECLINE" and any(r["then"]["decision"] == "DECLINE" and r["then"].get("freeze") is True
                                     for r in matched):
        changes["freeze"] = acct
        actions = [{"type": "FREEZE", "account_id": acct}]
        explanation += f"; account {acct} frozen"
    # 7. money effect
    receiver = _internal_receiver(ev)
    if decision == "APPROVE":
        changes["deltas"].append((acct, -amount))
        if receiver is not None:
            changes["deltas"].append((receiver, amount))
    elif decision == "HOLD":
        changes["deltas"].append((acct, -amount))
        changes["hold"] = (ev["seq"], Hold(acct, amount, receiver))
    body = money_body(decision, reasons, [r["id"] for r in matched], actions, None, facts, explanation + ".")
    return body, changes


def apply_changes(night: Night, changes: dict) -> None:
    """Apply a planned change set: plain dict/set writes on validated keys (cannot raise)."""
    if changes["bucket"] is not None:
        night.holds_per_hour[changes["bucket"]] = night.holds_per_hour.get(changes["bucket"], 0) + 1
    if changes["freeze"] is not None:
        night.frozen.add(changes["freeze"])
    for account, delta in changes["deltas"]:
        night.available[account] += delta
    if changes["hold"] is not None:
        seq, hold = changes["hold"]
        night.holds[seq] = hold


# ---------- rule engine (SPEC §6) ----------
SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def _priority_key(rule: dict):
    p = rule.get("priority")
    num = p if type(p) in (int, float) else float("inf")
    return num, str(rule.get("id"))   # ties: id in ascending code-point order


def enabled_rules(ruleset: dict) -> list[dict]:
    """Enabled rules in evaluation order: priority ascending, then id by code point."""
    rules = [r for r in ruleset.get("rules") or [] if r.get("enabled", True) is True]
    return sorted(rules, key=_priority_key)


def combine_matches(matched: list[dict], default: dict) -> tuple[str, list[str]]:
    """Final (decision, reason_codes) from the matched rules, in evaluation order.

    ASSUMPTION — the PDFs do not fully specify how several matched rules combine (SPEC §6). We take:
      * decision = the most severe matched decision (DECLINE > HOLD > APPROVE);
      * reason_codes = the matched rules' reasons in evaluation order, de-duplicated, with "NONE"
        dropped if any other reason exists; ["NONE"] if nothing is left.
    One matched rule gives exactly that rule's decision and [its reason]. No match gives the
    ruleset default: its decision and [its reason]. Change the policy here and only here.
    """
    if not matched:
        return default["decision"], [default["reason"]]
    decision = max((r["then"]["decision"] for r in matched), key=lambda d: SEVERITY.get(d, -1))
    reasons: list[str] = []
    for r in matched:
        reason = r["then"]["reason"]
        if reason not in reasons:
            reasons.append(reason)
    if len(reasons) > 1:
        reasons = [x for x in reasons if x != "NONE"]
    return decision, reasons or ["NONE"]


def fact_names(rules: list[dict]) -> list[str]:
    """Every built-in/feature leaf of the given rules (no event.* facts), first-seen order."""
    names: list[str] = []
    for r in rules:
        for name in collect_facts(r):
            if is_engine_fact(name) and name not in names:
                names.append(name)
    return names


def run_rules(ruleset: dict, ctx: FactContext) -> tuple[str, list[str], list[dict], dict]:
    """Evaluate the live ruleset. Returns (decision, reason_codes, matched rules, facts)."""
    rules = enabled_rules(ruleset)
    matched: list[dict] = []
    for r in rules:
        if evaluate(r.get("when"), ctx.get):
            matched.append(r)
            if r.get("stop") is True:
                break
    decision, reasons = combine_matches(matched, ruleset["default"])
    facts = {}
    for name in fact_names(rules):
        value = ctx.get(name)
        facts[name] = None if value is MISSING else value
    return decision, reasons, matched, facts


def explain_rules(decision: str, reasons: list[str], matched: list[dict], facts: dict) -> str:
    if matched:
        who = ", ".join(f"{r['id']} ({r['then']['reason']})" for r in matched)
    else:
        who = f"default ({reasons[0]})"
    shown = ", ".join(f"{k}={_fmt(v)}" for k, v in facts.items())
    return f"{decision} by {who}; " + (f"facts: {shown}" if shown else "no facts read")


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
