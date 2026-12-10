import asyncio
import copy
import json

import httpx
import pytest

from app import session as sessions
from app.compiler import fixtures
from app.engine import combine_matches
from app.main import app

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
CUSTOMER = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 100,
            "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Dhaka"}


def leaf(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


def compiled(when, decision, reason, freeze=False, stop=False):
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


# Test-only rule texts, compiled through the real FixtureCompiler.
TEST_RULES = {
    "hold big": compiled(leaf("event.amount", "gte", 1000), "HOLD", "SOCIAL_ENGINEERING_SCAM"),
    "hold big stop": compiled(leaf("event.amount", "gte", 1000), "HOLD", "SOCIAL_ENGINEERING_SCAM", stop=True),
    "decline huge freeze": compiled(leaf("event.amount", "gte", 5000), "DECLINE", "MULE_ACTIVITY", freeze=True),
    "decline huge": compiled(leaf("event.amount", "gte", 5000), "DECLINE", "CARD_TESTING"),
    "approve all": compiled({"all": []}, "APPROVE", "NONE"),
    "approve all stop": compiled({"all": []}, "APPROVE", "NONE", stop=True),
    "hold gift": compiled(leaf("event.memo", "contains_any", ["gift"]), "HOLD", "SOCIAL_ENGINEERING_SCAM"),
    "never": compiled({"any": []}, "DECLINE", "MULE_ACTIVITY", stop=True),
    "facts mix": compiled({"any": [leaf("account.balance", "lt", 0), leaf("event.amount", "lt", 0),
                                   leaf("unknown.score", "gt", 1), leaf("f.card_30m", "gt", 99),
                                   leaf("counterparty.is_new", "eq", "x")]}, "DECLINE", "NONE"),
    "facts other": compiled(leaf("txn.hour", "lt", 0), "DECLINE", "NONE"),
    "fraud payee": compiled(leaf("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY"),
}


@pytest.fixture(autouse=True)
def _test_rules(monkeypatch):
    for text, comp in TEST_RULES.items():
        monkeypatch.setitem(fixtures.FIXTURES, text, comp)


def ts(minute: int, hour: int = 23) -> str:
    day = 10 + hour // 24
    return f"2026-12-{day:02d}T{hour % 24:02d}:{minute:02d}:00+06:00"


def rule(rid, prio, text, enabled=True):
    return {"id": rid, "priority": prio, "enabled": enabled, "text": text}


def ruleset(*rules, default=("APPROVE", "NONE"), version="R-T"):
    return {"version": version, "default": {"decision": default[0], "reason": default[1]}, "rules": list(rules)}


class Night:
    """Drives one session through the HTTP app; seq is auto-incremented."""

    def __init__(self, client, sid="S"):
        self.c, self.sid, self.seq, self.minute, self.hour = client, sid, 0, 0, 23

    async def post(self, ev):
        r = await self.c.post("/decide", content=json.dumps(ev))
        return r.status_code, r.json()

    def env(self, typ, minute=None, hour=None, **fields):
        self.seq += 1
        if minute is not None:
            self.minute = minute
        if hour is not None:
            self.hour = hour
        ev = {"session_id": self.sid, "seq": self.seq, "type": typ,
              "ts": ts(self.minute, self.hour), "received_at": ts(self.minute, self.hour)}
        ev.update(fields)
        return ev

    async def start(self, rules=None, accounts=None, cap=5):
        accounts = accounts or [("A-1", "C-1", 10000), ("A-2", "C-2", 500)]
        ev = self.env("SESSION_START", 0, config={
            "night_start": ts(0), "night_end": ts(0, 28), "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500,
            "accounts": [{"account_id": a, "customer_id": c, "balance": b} for a, c, b in accounts],
            "rules": rules or ruleset()})
        return await self.post(ev)

    async def send(self, typ, minute=None, hour=None, **fields):
        return await self.post(self.env(typ, minute, hour, **fields))

    async def transfer(self, amount, minute=None, hour=None, acct="A-1", cp="X-1", rail="NPSB", **f):
        cust = dict(CUSTOMER, **f.pop("customer", {}))
        return await self.send("TRANSFER", minute, hour, customer=cust, account_id=acct, amount=amount,
                               rail=rail, device_id="D-1", geo="Dhaka",
                               counterparty={"account_id": cp, "bank": "B", "name": "N",
                                             "first_seen": f.pop("first_seen", None)}, **f)

    async def bill(self, amount, minute=None, hour=None, acct="A-1"):
        return await self.send("BILL_PAY", minute, hour, customer=dict(CUSTOMER), account_id=acct,
                               amount=amount, biller_category="power")

    async def salary(self, amount, minute=None, acct="A-1"):
        return await self.send("SALARY_CREDIT", minute, customer=dict(CUSTOMER), account_id=acct,
                               amount=amount, source="ACME")

    async def remit(self, amount, minute=None, acct="A-1"):
        return await self.send("REMITTANCE_IN", minute, customer=dict(CUSTOMER), account_id=acct,
                               amount=amount, source_country="AE")

    async def verdict(self, ref_seq, verdict, minute=None):
        return await self.send("ANALYST_VERDICT", minute, ref_seq=ref_seq, verdict=verdict)

    async def rules_update(self, rules):
        return await self.send("RULES_UPDATE", rules=rules)

    def available(self, acct):
        return sessions.get(self.sid).night.available[acct]


def run(coro_fn):
    async def wrapper():
        sessions.reset()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t", timeout=30) as c:
            return await coro_fn(Night(c))
    return asyncio.run(wrapper())


def short(body):
    return body["decision"], body["reason_codes"], body["matched_rules"], body["actions"], body.get("balance_after")


# ---------------- step 1: money in ----------------
def test_money_in_credits_without_rules():
    async def t(n):
        assert await n.start(ruleset(rule("R-1", 1, "decline huge freeze"))) == (200, ACK)
        st, body = await n.salary(9000, 1)
        assert st == 200 and short(body) == ("APPROVE", ["NONE"], [], [], 19000)
        assert body["facts"] == {} and isinstance(body["explanation"], str)
        st, body = await n.remit(1, 2, acct="A-2")
        assert short(body) == ("APPROVE", ["NONE"], [], [], 501)
    run(t)


# ---------------- step 3: insufficient funds ----------------
def test_insufficient_funds_and_exact_balance():
    async def t(n):
        await n.start()
        st, body = await n.transfer(10001, 1)
        assert short(body) == ("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 10000) and body["facts"] == {}
        st, body = await n.transfer(10000, 2)
        assert short(body) == ("APPROVE", ["NONE"], [], [], 0)
        st, body = await n.bill(1, 3)
        assert short(body)[:2] == ("DECLINE", ["INSUFFICIENT_FUNDS"])
    run(t)


# ---------------- step 7: approve debits, INTERNAL credits ----------------
def test_approve_debits_and_internal_credit():
    async def t(n):
        await n.start()
        st, body = await n.transfer(3000, 1, cp="A-2", rail="INTERNAL")
        assert short(body) == ("APPROVE", ["NONE"], [], [], 7000)
        assert n.available("A-2") == 3500
        st, body = await n.transfer(3500, 2, acct="A-2", cp="A-1", rail="INTERNAL")
        assert body["balance_after"] == 0 and n.available("A-1") == 10500
        st, body = await n.transfer(100, 3, cp="A-2", rail="NPSB")   # not INTERNAL: no credit
        assert n.available("A-2") == 0
    run(t)


def test_default_outcome_when_no_rules_match():
    async def t(n):
        await n.start(ruleset(rule("R-1", 1, "never"), default=("DECLINE", "NONE")))
        st, body = await n.transfer(100, 1)
        assert short(body) == ("DECLINE", ["NONE"], [], [], 10000)
    run(t)


# ---------------- step 4: rule engine ----------------
def test_combine_matches_policy():
    def r(d, reason):
        return {"id": "x", "then": {"decision": d, "reason": reason, "freeze": False}}
    default = {"decision": "HOLD", "reason": "DORMANT_REACTIVATION"}
    assert combine_matches([], default) == ("HOLD", ["DORMANT_REACTIVATION"])
    assert combine_matches([r("APPROVE", "NONE")], default) == ("APPROVE", ["NONE"])
    assert combine_matches([r("HOLD", "A"), r("DECLINE", "B"), r("APPROVE", "A")], default) == ("DECLINE", ["A", "B"])
    assert combine_matches([r("APPROVE", "NONE"), r("HOLD", "C")], default) == ("HOLD", ["C"])
    assert combine_matches([r("APPROVE", "NONE"), r("APPROVE", "NONE")], default) == ("APPROVE", ["NONE"])


def test_priority_then_id_code_point_order_and_combination():
    async def t(n):
        await n.start(ruleset(rule("R-a", 5, "hold big"), rule("R-B", 5, "approve all"),
                              rule("R-0", 9, "decline huge"), rule("R-Z", 1, "hold gift")))
        st, body = await n.transfer(6000, 1)
        assert short(body) == ("DECLINE", ["SOCIAL_ENGINEERING_SCAM", "CARD_TESTING"],
                               ["R-B", "R-a", "R-0"], [], 10000)
    run(t)


def test_stop_semantics():
    async def t(n):
        # matched stop rule ends evaluation; a non-matching stop rule has no effect
        await n.start(ruleset(rule("R-1", 1, "never"), rule("R-2", 2, "hold big stop"),
                              rule("R-3", 3, "decline huge")))
        st, body = await n.transfer(6000, 1)
        assert short(body)[:3] == ("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-2"])
        st, body = await n.transfer(10, 2)
        assert short(body)[:3] == ("APPROVE", ["NONE"], [])
    run(t)


def test_disabled_rules_ignored_and_facts_set():
    async def t(n):
        await n.start(ruleset(rule("R-1", 1, "facts mix"), rule("R-2", 2, "facts other", enabled=False),
                              rule("R-3", 3, "never")))
        st, body = await n.transfer(100, 1)
        assert short(body)[:3] == ("APPROVE", ["NONE"], [])
        # all leaves of enabled rules, matched or not; no event.*; unknown/missing -> null
        assert body["facts"] == {"account.balance": 10000, "unknown.score": None, "f.card_30m": None,
                                 "counterparty.is_new": True}
        assert "txn.hour" not in body["facts"]
        st, body = await n.bill(100, 2)
        assert body["facts"]["counterparty.is_new"] is None and body["facts"]["account.balance"] == 9900
    run(t)


def test_rules_update_and_compilation_failures():
    async def t(n):
        bad = ruleset(rule("R-X", 1, "text nobody can compile"))
        st, body = await n.start(bad)
        assert (st, body) == (422, {"error": "COMPILATION_FAILED"})
        st, body = await n.transfer(5000, 1)          # failed start: no rules, default only
        assert short(body) == ("APPROVE", ["NONE"], [], [], 5000)
        assert await n.rules_update(ruleset(rule("R-1", 1, "decline huge"))) == (200, ACK)
        st, body = await n.transfer(5000, 2)
        assert short(body)[:3] == ("DECLINE", ["CARD_TESTING"], ["R-1"])
        failed_update = n.env("RULES_UPDATE", rules=bad)
        assert (await n.post(failed_update))[0] == 422   # previous ruleset stays
        st, body = await n.transfer(5000, 3)
        assert short(body)[:3] == ("DECLINE", ["CARD_TESTING"], ["R-1"])
        assert await n.post(failed_update) == (422, {"error": "COMPILATION_FAILED"})  # stored 422
    run(t)


def test_explanation_shape():
    async def t(n):
        await n.start(ruleset(rule("R-1", 1, "hold big")))
        st, body = await n.transfer(1000, 1)
        assert body["explanation"] == "HOLD by R-1 (SOCIAL_ENGINEERING_SCAM); no facts read."
        st, body = await n.transfer(10, 2)
        assert body["explanation"] == "APPROVE by default (NONE); no facts read."
    run(t)


# ---------------- step 5 + 7: holds and hold capacity ----------------
def test_hold_reserves_and_counts_against_funds():
    async def t(n):
        await n.start(ruleset(rule("R-1", 1, "hold big")))
        st, body = await n.transfer(6000, 1)
        assert short(body) == ("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-1"], [], 4000)
        st, body = await n.transfer(4001, 2)         # the reserved hold lowers available
        assert short(body) == ("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 4000)
        st, body = await n.transfer(4000, 3)
        assert short(body)[:2] == ("HOLD", ["SOCIAL_ENGINEERING_SCAM"]) and body["balance_after"] == 0
        assert sorted(sessions.get("S").night.holds) == [2, 4]
    run(t)


def test_hold_capacity_per_dhaka_hour_rolls_over():
    async def t(n):
        await n.start(ruleset(rule("R-1", 1, "hold big"), rule("R-2", 2, "approve all")), cap=2)
        assert short((await n.transfer(1000, 1))[1])[:3] == ("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-1", "R-2"])
        assert (await n.transfer(100, 2))[1]["decision"] == "APPROVE"   # approvals use no capacity
        assert (await n.transfer(1000, 3))[1]["decision"] == "HOLD"
        st, body = await n.transfer(1000, 59)
        assert short(body) == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-1", "R-2"], [], 6900)
        assert "HOLD_CAPACITY_EXCEEDED" in body["explanation"]
        # 00:00 next Dhaka day = new date+hour bucket
        assert short((await n.transfer(1000, 0, hour=24))[1])[:2] == ("HOLD", ["SOCIAL_ENGINEERING_SCAM"])
        assert (await n.transfer(1000, 30))[1]["decision"] == "HOLD"
        assert (await n.transfer(1000, 59))[1]["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
        assert (await n.transfer(1000, 0, hour=25))[1]["decision"] == "HOLD"
        assert sessions.get("S").night.holds_per_hour == {"2026-12-10T23": 2, "2026-12-11T00": 2,
                                                          "2026-12-11T01": 1}
    run(t)


def test_default_hold_uses_capacity_and_zero_capacity():
    async def t(n):
        await n.start(ruleset(default=("HOLD", "NONE")), cap=0)
        st, body = await n.transfer(100, 1)
        assert short(body) == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], [], [], 9900)
    run(t)


# ---------------- step 6 + 2: freeze, then frozen declines ----------------
def test_freeze_then_decline_and_money_in_still_credits():
    async def t(n):
        await n.start(ruleset(rule("R-1", 1, "decline huge freeze")))
        st, body = await n.transfer(5000, 1)
        assert short(body) == ("DECLINE", ["MULE_ACTIVITY"], ["R-1"],
                               [{"type": "FREEZE", "account_id": "A-1"}], 10000)
        assert body["explanation"].endswith("account A-1 frozen.")
        st, body = await n.bill(1, 2)
        assert short(body) == ("DECLINE", ["ACCOUNT_FROZEN"], [], [], 10000) and body["facts"] == {}
        st, body = await n.salary(500, 3)                       # money in still credited
        assert short(body) == ("APPROVE", ["NONE"], [], [], 10500)
        st, body = await n.transfer(999999, 4)                  # frozen beats insufficient funds
        assert short(body)[:2] == ("DECLINE", ["ACCOUNT_FROZEN"])
        st, body = await n.transfer(10, 5, acct="A-2")          # other accounts unaffected
        assert short(body)[:2] == ("APPROVE", ["NONE"])
    run(t)


def test_no_freeze_without_freeze_flag_or_when_final_not_decline():
    async def t(n):
        await n.start(ruleset(rule("R-1", 1, "decline huge"), rule("R-2", 2, "decline huge freeze")))
        st, body = await n.transfer(5000, 1)    # any matched DECLINE rule with freeze=true freezes
        assert body["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
        n.sid = "S2"; n.seq = 0
        await n.start(ruleset(rule("R-1", 1, "decline huge")))
        st, body = await n.transfer(5000, 1)
        assert short(body)[:4] == ("DECLINE", ["CARD_TESTING"], ["R-1"], [])
        assert (await n.transfer(10, 2))[1]["decision"] == "APPROVE"
        # default DECLINE never freezes
        n.sid = "S3"; n.seq = 0
        await n.start(ruleset(default=("DECLINE", "NONE")))
        assert short((await n.transfer(10, 1))[1])[:4] == ("DECLINE", ["NONE"], [], [])
        assert (await n.transfer(10, 2))[1]["reason_codes"] == ["NONE"]
    run(t)


# ---------------- ANALYST_VERDICT ----------------
def test_verdict_fraud_releases_once():
    async def t(n):
        await n.start(ruleset(rule("R-1", 1, "hold big")))
        await n.transfer(6000, 1)                              # seq 2 HOLD
        assert n.available("A-1") == 4000
        assert await n.verdict(2, "FRAUD", 2) == (200, ACK)
        assert n.available("A-1") == 10000
        await n.verdict(2, "FRAUD", 3)                         # already resolved
        await n.verdict(2, "LEGIT", 4)
        assert n.available("A-1") == 10000
    run(t)


def test_verdict_legit_captures():
    async def t(n):
        await n.start(ruleset(rule("R-1", 1, "hold big")))
        await n.transfer(6000, 1)
        await n.verdict(2, "LEGIT", 2)
        assert n.available("A-1") == 4000                      # stays debited
        await n.verdict(2, "FRAUD", 3)                         # closed: no release
        assert n.available("A-1") == 4000
    run(t)


def test_verdict_on_held_internal_transfer():
    async def t(n):
        await n.start(ruleset(rule("R-1", 1, "hold big")))
        await n.transfer(2000, 1, cp="A-2", rail="INTERNAL")   # seq 2 HOLD
        await n.transfer(3000, 2, cp="A-2", rail="INTERNAL")   # seq 3 HOLD
        assert n.available("A-2") == 500                       # held: receiver not credited yet
        await n.verdict(2, "LEGIT", 3)
        assert (n.available("A-1"), n.available("A-2")) == (5000, 2500)
        await n.verdict(3, "FRAUD", 4)
        assert (n.available("A-1"), n.available("A-2")) == (8000, 2500)
    run(t)


def test_verdict_without_open_hold_has_no_money_effect():
    async def t(n):
        await n.start(ruleset(rule("R-1", 1, "hold big"), rule("R-2", 2, "decline huge")), cap=1)
        await n.transfer(100, 1)                               # 2 APPROVE
        await n.transfer(6000, 2)                              # 3 DECLINE (most severe)
        await n.transfer(1000, 3)                              # 4 HOLD (uses the only slot)
        st, body = await n.transfer(1000, 4)                   # 5 capacity exceeded -> APPROVE
        assert body["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
        await n.salary(10, 5)                                  # 6 money in
        await n.send("SIM_SWAP", 6, customer=dict(CUSTOMER))  # 7 not money
        before = n.available("A-1")
        for ref in (2, 3, 5, 6, 7, 1, 99, 0, -4):
            assert await n.verdict(ref, "FRAUD", 7) == (200, ACK)
        assert n.available("A-1") == before
        # releasing seq 4 frees money, but not the hour's hold capacity
        await n.verdict(4, "FRAUD", 8)
        assert n.available("A-1") == before + 1000
        assert (await n.transfer(1000, 9))[1]["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    run(t)


def test_verdict_on_future_seq():
    async def t(n):
        await n.start(ruleset(rule("R-1", 1, "hold big")))
        night = sessions.get("S").night
        # verdict pointing at its own / a future seq: nothing yet to resolve
        assert await n.verdict(3, "FRAUD", 1) == (200, ACK)    # seq 2 -> ref 3 (future)
        await n.transfer(6000, 2)                              # seq 3 HOLD
        assert n.available("A-1") == 4000 and night.holds[3].open
        assert not night.confirmed_fraud
    run(t)


def test_fraud_verdict_marks_transfer_payee():
    async def t(n):
        await n.start(ruleset(rule("R-1", 1, "fraud payee")))
        await n.transfer(99999, 1, cp="X-7")                   # 2 DECLINE (funds) — still a processed TRANSFER
        await n.transfer(100, 2, cp="X-8")                     # 3 APPROVE
        st, body = await n.transfer(100, 3, cp="X-7")
        assert body["facts"] == {"counterparty.confirmed_fraud": False}
        await n.verdict(3, "LEGIT", 4)                         # LEGIT marks nothing
        await n.verdict(2, "FRAUD", 5)
        await n.verdict(2, "FRAUD", 6)                         # repeat: no change
        assert sessions.get("S").night.confirmed_fraud == {"X-7"}
        st, body = await n.transfer(100, 7, cp="X-7")
        assert short(body)[:3] == ("DECLINE", ["MULE_ACTIVITY"], ["R-1"])
        assert body["facts"] == {"counterparty.confirmed_fraud": True}
        assert (await n.transfer(100, 8, cp="X-8"))[1]["decision"] == "APPROVE"
        cash = n.env("MFS_CASHOUT", 9, customer=dict(CUSTOMER), account_id="A-1", amount=10,
                     agent_id="X-9", geo="Dhaka")
        await n.post(cash)
        await n.verdict(cash["seq"], "FRAUD", 10)              # not a TRANSFER: no payee
        assert sessions.get("S").night.confirmed_fraud == {"X-7"}
    run(t)


# ---------------- Night 0, in seq order, full bodies incl. explanation ----------------
def test_night0_exact_bodies():
    import os
    path = os.path.join(os.path.dirname(__file__), "fixtures", "night0.json")
    with open(path, encoding="utf-8") as f:
        deliveries = json.load(f)["deliveries"]

    async def t(n):
        for d in sorted(deliveries, key=lambda d: d["event"]["seq"]):
            st, body = await n.post(d["event"])
            assert st == d["status"]
            assert body == d["body"], d["event"]["seq"]
        night = sessions.get("S-014").night
        assert night.available["A-113"] == 65000 and night.holds[6].open
    run(t)


def test_history_holds_every_processed_event():
    async def t(n):
        await n.start()
        await n.transfer(99999, 1)                # declined: still history
        await n.send("SIM_SWAP", 2, customer=dict(CUSTOMER))
        assert (await n.send("SIM_SWAP", 3, customer={"id": 1}))[0] == 400   # invalid: not history
        n.seq -= 1
        await n.send("SESSION_END", 4)
        night = sessions.get("S").night
        assert [r.type for r in night.history] == ["SESSION_START", "TRANSFER", "SIM_SWAP", "SESSION_END"]
        assert [r.seq for r in night.history] == [1, 2, 3, 4]
    run(t)
