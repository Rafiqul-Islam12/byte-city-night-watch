"""Mini reference check: 4 generated nights, expected answers from an INDEPENDENT reference engine below
(no app imports; rules are given here already compiled), then replayed against the app and diffed.

  python scripts/gen_nights.py --write            write tests/fixtures/gen_night{1..4}.json
  python scripts/gen_nights.py --local            generate + run in-process (real parser compiler, no LLM)
  python scripts/gen_nights.py --url http://host  generate + run against a server
Exit code = number of mismatches (0 = app agrees with the reference). SPEC.md decides disputes.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import os
import sys
import tempfile
import unicodedata
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT4 = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


# ======================================================================= reference engine
def L(f, op, v=None):
    return {"fact": f, "op": op, "value": v}


def parse_ts(s):
    return datetime.fromisoformat(s)


def get_path(ev, path):
    cur = ev
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _nfc(s):
    return unicodedata.normalize("NFC", s).lower()


def holds(c, get):
    if "all" in c:
        return all(holds(x, get) for x in c["all"])
    if "any" in c:
        return any(holds(x, get) for x in c["any"])
    if "not" in c:
        return not holds(c["not"], get)
    v, op, val = get(c["fact"]), c["op"], c.get("value")
    if op == "is_missing":
        return v is None
    if v is None:
        return False
    if op in ("eq", "neq"):
        return type(v) is type(val) and ((v == val) if op == "eq" else (v != val))
    if op in ("gt", "gte", "lt", "lte"):
        if type(v) is not int or type(val) is not int:
            return False
        return {"gt": v > val, "gte": v >= val, "lt": v < val, "lte": v <= val}[op]
    if op in ("in", "not_in"):
        hit = any(type(x) is type(v) and x == v for x in val)
        return hit if op == "in" else not hit
    if op == "contains_any":
        return isinstance(v, str) and any(isinstance(x, str) and _nfc(x) in _nfc(v) for x in val)
    return False


def leaves(c):
    if "all" in c or "any" in c:
        for x in c.get("all", c.get("any")):
            yield from leaves(x)
    elif "not" in c:
        yield from leaves(c["not"])
    else:
        yield c["fact"]


class Ref:
    """Reference night: SPEC §5-7, only the facts/features these nights use."""

    def __init__(self, config, compiled_rules):
        self.avail = {a["account_id"]: a["balance"] for a in config["accounts"]}
        self.cap = config["hold_capacity_per_hour"]
        self.rules = compiled_rules
        self.frozen, self.fraud, self.history = set(), set(), []
        self.holds, self.per_hour, self.by_seq = {}, {}, {}

    def fact(self, ev, name):
        t = parse_ts(ev["ts"])
        cid = ev["customer"]["id"]
        if name.startswith("event."):
            return get_path(ev, name[6:])
        if name == "account.balance":
            return self.avail[ev["account_id"]]
        if name == "counterparty.is_new":
            return ev["counterparty"]["first_seen"] is None if ev["type"] == "TRANSFER" else None
        if name == "counterparty.confirmed_fraud":
            return ev["counterparty"]["account_id"] in self.fraud if ev["type"] == "TRANSFER" else None
        if name == "f.mins_since_sim_swap":
            sw = [p for p in self.history if p["type"] == "SIM_SWAP" and p["customer"]["id"] == cid]
            return int((t - parse_ts(sw[-1]["ts"])).total_seconds() // 60) if sw else None
        if name == "f.failed_logins_45m":
            return sum(1 for p in self.history if p["type"] == "LOGIN" and p["customer"]["id"] == cid
                       and p["success"] is False and t - timedelta(minutes=45) <= parse_ts(p["ts"]) <= t)
        if name == "f.out_count_10m":
            return sum(1 for p in self.history if p["type"] in OUT4 and p.get("account_id") == ev["account_id"]
                       and t - timedelta(minutes=10) <= parse_ts(p["ts"]) <= t)
        raise KeyError(name)  # this reference only knows what its nights use

    def money(self, ev):
        acct, amt, t = ev["account_id"], ev["amount"], ev["type"]
        def body(d, r, m, a, f):
            return {"decision": d, "reason_codes": r, "matched_rules": m, "actions": a,
                    "balance_after": self.avail[acct], "facts": f}
        if t in MONEY_IN:
            self.avail[acct] += amt
            return body("APPROVE", ["NONE"], [], [], {})
        if acct in self.frozen:
            return body("DECLINE", ["ACCOUNT_FROZEN"], [], [], {})
        if self.avail[acct] < amt:
            return body("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], {})
        live = sorted(self.rules["rules"], key=lambda r: (r["priority"], r["id"]))
        get = lambda n: self.fact(ev, n)  # noqa: E731
        matched = []
        for r in live:
            if holds(r["when"], get):
                matched.append(r)
                if r["stop"]:
                    break
        facts = {n: get(n) for r in live for n in leaves(r["when"]) if not n.startswith("event.")}
        if matched:
            sev = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}
            dec = max((r["then"]["decision"] for r in matched), key=sev.get)
            reasons = list(dict.fromkeys(r["then"]["reason"] for r in matched))
            if len(reasons) > 1:
                reasons = [x for x in reasons if x != "NONE"] or ["NONE"]
        else:
            dec, reasons = self.rules["default"]["decision"], [self.rules["default"]["reason"]]
        if dec == "HOLD":
            bucket = ev["ts"][:13]
            if self.per_hour.get(bucket, 0) >= self.cap:
                dec, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            else:
                self.per_hour[bucket] = self.per_hour.get(bucket, 0) + 1
        actions = []
        if dec == "DECLINE" and any(r["then"]["decision"] == "DECLINE" and r["then"]["freeze"] for r in matched):
            self.frozen.add(acct)
            actions = [{"type": "FREEZE", "account_id": acct}]
        recv = ev["counterparty"]["account_id"] if t == "TRANSFER" and ev["rail"] == "INTERNAL" else None
        if dec == "APPROVE":
            self.avail[acct] -= amt
            if recv:
                self.avail[recv] += amt
        elif dec == "HOLD":
            self.avail[acct] -= amt
            self.holds[ev["seq"]] = [acct, amt, recv, True]
        return body(dec, reasons, [r["id"] for r in matched], actions, facts)

    def verdict(self, ev):
        h = self.holds.get(ev["ref_seq"])
        if h and h[3]:
            if ev["verdict"] == "FRAUD":
                self.avail[h[0]] += h[1]
            elif h[2]:
                self.avail[h[2]] += h[1]
            h[3] = False
        ref = self.by_seq.get(ev["ref_seq"])
        if ev["verdict"] == "FRAUD" and ref and ref["type"] == "TRANSFER":
            self.fraud.add(ref["counterparty"]["account_id"])

    def process(self, ev, compiled_update=None):
        """compiled_update: for RULES_UPDATE, the compiled ruleset or 'FAIL' (-> 422)."""
        try:
            if ev["type"] == "RULES_UPDATE":
                if compiled_update == "FAIL":
                    return 422, {"error": "COMPILATION_FAILED"}
                self.rules = compiled_update
                return 200, dict(ACK)
            if ev["type"] in OUT4 | MONEY_IN:
                return 200, self.money(ev)
            if ev["type"] == "ANALYST_VERDICT":
                self.verdict(ev)
            return 200, dict(ACK)
        finally:
            self.history.append(ev)
            self.by_seq[ev["seq"]] = ev


# ======================================================================= rules (text + compiled form)
R_BIG = ("R-BIG", 20, "If the amount is 20000 Taka or more, hold it for the analysts as a social engineering scam "
         "and keep checking the rest.",
         {"when": L("event.amount", "gte", 20000),
          "then": {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False}, "stop": False})
R_FRAUD = ("R-FRD", 10, "If the analysts have confirmed this payee as a fraudster, decline it as mule activity, freeze "
           "the account, and don't check any further rules.",
           {"when": L("counterparty.confirmed_fraud", "eq", True),
            "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": True}, "stop": True})
R_ATO02 = ("R-ATO-02", 10, "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee "
           "they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the "
           "account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill "
           "payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, "
           "and don't check any further rules.",
           {"when": {"all": [L("f.mins_since_sim_swap", "lte", 60), L("counterparty.is_new", "eq", True),
                             {"any": [L("event.amount", "gte", 50000), L("f.out_count_10m", "gte", 1)]}]},
            "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, "stop": True})
R_ATO03 = ("R-ATO-03", 20, "If the customer failed to log in 2 or more times in the 45 minutes before this event, and "
           "their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover and keep "
           "checking the rest.",
           {"when": {"all": [L("f.failed_logins_45m", "gte", 2), L("f.mins_since_sim_swap", "lte", 60)]},
            "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False})
BAD_TEXT = "This sentence has no outcome words at all."


def ruleset(version, *rules, disabled=()):
    text = {"version": version, "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": r[0], "priority": r[1], "enabled": True, "text": r[2]} for r in rules] +
                     [{"id": r[0], "priority": r[1], "enabled": False, "text": r[2]} for r in disabled]}
    compiled = {"default": text["default"],
                "rules": [{"id": r[0], "priority": r[1], **copy.deepcopy(r[3])} for r in rules]}
    return text, compiled


# ======================================================================= night builder
CUST = {"segment": "SALARIED", "age_band": "26-35", "account_age_days": 900, "last_active_days": 1,
        "avg_monthly_out": 40000, "home_geo": "Rajshahi"}


class Builder:
    def __init__(self, name, sid, accounts, rules, cap=5, start="2026-12-10T23:00:00+06:00"):
        self.name, self.sid, self.seq = name, sid, 0
        self.t = parse_ts(start)
        self.events, self.plan = [], []       # plan: deliveries (kind, event-or-raw, extra)
        text, compiled = rules
        self.owner = {a: c for a, c, _ in accounts}
        cfg = {"night_start": start, "night_end": "2026-12-11T05:00:00+06:00", "hold_capacity_per_hour": cap,
               "gap_timeout_ms": 1500, "accounts": [{"account_id": a, "customer_id": c, "balance": b}
                                                    for a, c, b in accounts], "rules": text}
        self.ref = Ref(cfg, compiled)
        self.updates = {}
        self.add("SESSION_START", 0, config=cfg)

    def cust(self, acct):
        return dict(CUST, id=self.owner.get(acct, "C-X"))

    def add(self, typ, minutes, kind="seq", **f):
        self.seq += 1
        self.t += timedelta(minutes=minutes)
        ts = self.t.isoformat()
        ev = {"session_id": self.sid, "seq": self.seq, "type": typ, "ts": ts, "received_at": ts, **f}
        self.events.append(ev)
        self.plan.append((kind, ev))
        return ev

    def transfer(self, m, acct, cp, amount, rail="NPSB", first_seen=None, kind="seq"):
        return self.add("TRANSFER", m, kind, customer=self.cust(acct), account_id=acct, amount=amount, rail=rail,
                        device_id="D-" + acct, geo="Dhaka", counterparty={"account_id": cp, "bank": "B", "name": "N",
                                                                          "first_seen": first_seen})

    def bill(self, m, acct, amount, kind="seq"):
        return self.add("BILL_PAY", m, kind, customer=self.cust(acct), account_id=acct, amount=amount,
                        biller_category="ELECTRICITY")

    def salary(self, m, acct, amount, kind="seq"):
        return self.add("SALARY_CREDIT", m, kind, customer=self.cust(acct), account_id=acct, amount=amount,
                        source="ACME")

    def login(self, m, acct, ok, kind="seq"):
        return self.add("LOGIN", m, kind, customer=self.cust(acct), device_id="D-" + acct, geo="Dhaka", success=ok)

    def verdict(self, m, ref, v, kind="seq"):
        return self.add("ANALYST_VERDICT", m, kind, ref_seq=ref, verdict=v)

    def update(self, m, rules_or_fail):
        if rules_or_fail == "FAIL":
            text = {"version": "R-BAD", "default": {"decision": "APPROVE", "reason": "NONE"},
                    "rules": [{"id": "R-BAD", "priority": 1, "enabled": True, "text": BAD_TEXT}]}
            ev = self.add("RULES_UPDATE", m, rules=text)
            self.updates[ev["seq"]] = "FAIL"
        else:
            ev = self.add("RULES_UPDATE", m, rules=rules_or_fail[0])
            self.updates[ev["seq"]] = rules_or_fail[1]
        return ev

    # extra deliveries (not new seqs)
    def raw(self, status, body, payload):
        self.plan.append(("raw", payload, (status, body)))

    def dup(self, seq):
        self.plan.append(("dup", seq))

    def mismatch(self, seq):
        ev = copy.deepcopy(next(e for e in self.events if e["seq"] == seq))
        ev["amount"] = ev.get("amount", 0) + 1
        self.plan.append(("raw", ev, (409, {"error": "PAYLOAD_MISMATCH"})))

    def build(self):
        """Reference answers in seq order (dropped seqs never processed), then the delivery list."""
        dropped = {ev["seq"] for kind, ev, *_ in self.plan if kind == "drop"}
        answers = {}
        for ev in sorted(self.events, key=lambda e: e["seq"]):
            if ev["seq"] in dropped:
                continue
            if ev["type"] == "SESSION_START":
                answers[ev["seq"]] = (200, dict(ACK))
                self.ref.history.append(ev)
                self.ref.by_seq[ev["seq"]] = ev
                continue
            answers[ev["seq"]] = self.ref.process(ev, self.updates.get(ev["seq"]))
        deliveries, block = [], -1
        waves = []
        for item in self.plan:
            kind = item[0]
            if kind in ("seq", "ooo"):
                ev = item[1]
                d = {"event": ev, "status": answers[ev["seq"]][0], "body": answers[ev["seq"]][1]}
                if kind == "ooo":
                    if not deliveries or deliveries[-1].get("wave") != "ooo":
                        block += 1
                        waves.append({"kind": "ooo", "order": []})
                    d.update(wave="ooo", block=block)
                deliveries.append(d)
            elif kind == "drop":
                pass
            elif kind == "late":
                deliveries.append({"event": item[1], "late": True, "status": 409, "body": {"error": "STALE_SEQ"}})
            elif kind == "dup":
                ev = next(e for e in self.events if e["seq"] == item[1])
                deliveries.append({"event": ev, "status": answers[ev["seq"]][0], "body": answers[ev["seq"]][1]})
            elif kind == "raw":
                deliveries.append({"event": item[1], "status": item[2][0], "body": item[2][1]})
        for d in deliveries:   # out-of-order waves are sent in reverse seq order
            if d.get("wave") == "ooo":
                waves[d["block"]]["order"].insert(0, d["event"]["seq"])
        return {"night": self.name, "waves": waves, "deliveries": deliveries}


def night1():
    """INTERNAL transfers, HOLD + FRAUD verdict, repeat verdict, freeze then decline, money-in to frozen,
    insufficient funds."""
    b = Builder("GEN-1", "G-1", [("A-1", "C-1", 50000), ("A-2", "C-2", 1000)], ruleset("R1", R_FRAUD, R_BIG))
    b.transfer(1, "A-1", "A-2", 5000, rail="INTERNAL")            # APPROVE, A-2 credited now
    b.transfer(5, "A-1", "X-9", 25000)                             # HOLD
    b.verdict(2, 3, "FRAUD")                                       # release + X-9 confirmed fraud
    b.transfer(3, "A-1", "X-9", 100)                               # DECLINE + FREEZE
    b.bill(1, "A-1", 100)                                          # ACCOUNT_FROZEN
    b.salary(1, "A-1", 1000)                                       # money in into frozen account
    b.verdict(1, 3, "FRAUD")                                       # repeat: nothing
    b.transfer(1, "A-2", "A-1", 25000, rail="INTERNAL")            # INSUFFICIENT_FUNDS
    b.add("SESSION_END", 1)
    return b


def night2():
    """Hold capacity across an hour boundary, LEGIT capture of a held INTERNAL transfer, insufficient funds
    because of reserved holds, verdicts on resolved / non-hold events."""
    b = Builder("GEN-2", "G-2", [("A-1", "C-1", 200000), ("A-2", "C-2", 0)], ruleset("R1", R_FRAUD, R_BIG), cap=1,
                start="2026-12-10T23:40:00+06:00")
    b.transfer(10, "A-1", "A-2", 30000, rail="INTERNAL")          # 23:50 HOLD (A-2 not credited)
    b.transfer(5, "A-1", "X-1", 30000)                             # 23:55 cap used -> HOLD_CAPACITY_EXCEEDED
    b.transfer(10, "A-1", "X-1", 30000)                            # 00:05 new hour -> HOLD
    b.transfer(1, "A-1", "X-3", 120000)                            # avail 110000 -> INSUFFICIENT_FUNDS
    b.verdict(1, 2, "LEGIT")                                       # capture: A-2 credited 30000
    b.verdict(1, 4, "LEGIT")
    b.verdict(1, 2, "FRAUD")                                       # resolved: no money; A-2 becomes fraudster
    b.verdict(1, 3, "FRAUD")                                       # not a hold; X-1 confirmed
    b.transfer(1, "A-2", "X-1", 5000)                              # DECLINE + FREEZE A-2
    b.transfer(1, "A-1", "A-2", 100, rail="INTERNAL")              # payee A-2 confirmed -> DECLINE + FREEZE A-1
    b.salary(1, "A-2", 7)
    b.add("SESSION_END", 1)
    return b


def night3():
    """Night-0 style ATO rules, out-of-order wave, duplicate, payload mismatch, one invalid event per 400 code,
    dropped event + late copy (STALE_SEQ)."""
    b = Builder("GEN-3", "G-3", [("A-1", "C-1", 100000)], ruleset("R1", R_ATO02, R_ATO03))
    b.login(0, "A-1", False)
    b.login(5, "A-1", False)
    b.add("SIM_SWAP", 5, customer=b.cust("A-1"))
    b.transfer(10, "A-1", "X-1", 10000)                            # HOLD (ATO-03)
    b.transfer(5, "A-1", "X-2", 5000, first_seen="2026-11-01", kind="ooo")
    b.transfer(3, "A-1", "X-3", 60000, kind="ooo")                 # DECLINE + FREEZE (ATO-02)
    b.dup(5)
    b.mismatch(5)
    sid = b.sid
    base = {"session_id": sid, "seq": 8, "type": "BILL_PAY", "ts": "2026-12-10T23:40:00+06:00",
            "received_at": "2026-12-10T23:40:00+06:00", "customer": b.cust("A-1"), "account_id": "A-1",
            "amount": 50, "biller_category": "WATER"}
    b.raw(400, {"error": "MALFORMED_JSON"}, '{"session_id": "G-3", "seq": 8,')
    b.raw(400, {"error": "MISSING_FIELD"}, {k: v for k, v in base.items() if k != "amount"})
    b.raw(400, {"error": "INVALID_FIELD"}, dict(base, amount=-5))
    b.raw(400, {"error": "UNKNOWN_TYPE"}, dict(base, type="BILL_PAYMENT"))
    b.raw(400, {"error": "UNKNOWN_SESSION"}, dict(base, session_id="G-NOPE"))
    b.raw(400, {"error": "UNKNOWN_ACCOUNT"}, dict(base, account_id="A-404"))
    b.bill(2, "A-1", 50)                                           # seq 8: frozen -> ACCOUNT_FROZEN
    lost = b.salary(1, "A-1", 999, kind="drop")                    # seq 9 dropped
    b.salary(1, "A-1", 500)                                        # seq 10 waits for the gap timeout
    b.plan.append(("late", lost))                                  # late copy of 9 -> STALE_SEQ
    b.add("SESSION_END", 1)
    return b


def night4():
    """RULES_UPDATE reading history from before the update; a failed update (422) keeps the old ruleset;
    duplicate of the 422; disabled rules add no facts."""
    b = Builder("GEN-4", "G-4", [("A-1", "C-1", 80000)], ruleset("R0"))
    b.login(0, "A-1", False)
    b.login(3, "A-1", False)
    b.add("SIM_SWAP", 2, customer=b.cust("A-1"))
    b.transfer(5, "A-1", "X-1", 1000, first_seen="2026-10-01")     # no rules -> default APPROVE
    b.update(1, ruleset("R1", R_ATO03, disabled=[R_ATO02]))
    b.transfer(5, "A-1", "X-1", 2000, first_seen="2026-10-01")     # HOLD from earlier logins + SIM swap
    bad = b.update(1, "FAIL")                                      # 422, ruleset R1 stays
    b.dup(bad["seq"])
    b.transfer(5, "A-1", "X-2", 3000, first_seen="2026-10-01")     # still HOLD
    b.update(1, ruleset("R2", R_BIG, R_ATO02))
    b.transfer(5, "A-1", "X-3", 60000)                             # ATO-02 decline+freeze, stop before R-BIG
    b.transfer(40, "A-1", "X-4", 10)                               # frozen
    b.add("SESSION_END", 1)
    return b


NIGHTS = [night1, night2, night3, night4]


# ======================================================================= runner
async def _post(client, ev):
    content = ev if isinstance(ev, (str, bytes)) else json.dumps(ev, ensure_ascii=False)
    r = await client.post("/decide", content=content, headers={"content-type": "application/json"})
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, r.text


async def run_night(night, client, prefix=""):
    from scripts.replay import diff
    rows, i, dels = [], 0, night["deliveries"]

    def ev_of(d):
        ev = copy.deepcopy(d["event"])
        if prefix and isinstance(ev, dict):
            ev["session_id"] = prefix + ev["session_id"]
        elif prefix and isinstance(ev, str):
            ev = ev.replace('"G-', '"' + prefix + "G-")
        return ev

    while i < len(dels):
        d = dels[i]
        if d.get("wave") == "ooo":
            group = []
            while i < len(dels) and dels[i].get("wave") == "ooo" and dels[i]["block"] == d["block"]:
                group.append(dels[i])
                i += 1
            order = night["waves"][d["block"]]["order"]
            group.sort(key=lambda g: order.index(g["event"]["seq"]))

            async def later(g, k):
                await asyncio.sleep(0.03 * k)
                return await _post(client, ev_of(g))
            results = await asyncio.gather(*(later(g, k) for k, g in enumerate(group)))
            pairs = list(zip(group, results))
        else:
            if d.get("late"):
                await asyncio.sleep(0.5)
            pairs = [(d, await _post(client, ev_of(d)))]
            i += 1
        for g, (st, body) in pairs:
            errs = diff(g["status"], g["body"], st, body)
            ev = g["event"]
            label = f"{ev.get('seq')} {ev.get('type')}" if isinstance(ev, dict) else "raw"
            rows.append((label, errs))
    bad = [(lbl, e) for lbl, e in rows if e]
    for lbl, e in bad:
        print(f"  MISMATCH {night['night']} {lbl}: {'; '.join(e)}")
    print(f"{night['night']}: {len(rows) - len(bad)}/{len(rows)} match")
    return len(bad)


async def main_async(args) -> int:
    nights = [f().build() for f in NIGHTS]
    if args.write:
        for k, n in enumerate(nights, 1):
            with open(os.path.join(ROOT, "tests", "fixtures", f"gen_night{k}.json"), "w", encoding="utf-8") as f:
                json.dump(n, f, ensure_ascii=False, indent=1)
        print(f"wrote {len(nights)} nights")
        if not (args.local or args.url):
            return 0
    import httpx
    sys.path.insert(0, ROOT)
    if args.local:
        os.environ["NIGHTWATCH_COMPILER"] = "real"
        os.environ["LLM_PROVIDERS"] = "[]"
        os.environ["COMPILE_CACHE_PATH"] = os.path.join(tempfile.mkdtemp(), "cache.json")
        from app.main import app
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local", timeout=30)
    else:
        client = httpx.AsyncClient(base_url=args.url.rstrip("/"), timeout=30)
    async with client:
        counts = await asyncio.gather(*(run_night(n, client, args.session_prefix) for n in nights))
    total = sum(counts)
    print(f"mismatches: {total}")
    return total


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--local", action="store_true")
    ap.add_argument("--url")
    ap.add_argument("--session-prefix", default="")
    args = ap.parse_args()
    if not (args.write or args.local or args.url):
        ap.error("give --write, --local or --url")
    sys.exit(min(asyncio.run(main_async(args)), 100))


if __name__ == "__main__":
    main()
