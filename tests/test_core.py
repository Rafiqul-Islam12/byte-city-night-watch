import asyncio
import copy
import json
import random

import httpx
import pytest

from app import session as sessions
from app.main import app

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
CUSTOMER = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 100,
            "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Dhaka"}


def ts(minute: int = 0) -> str:
    return f"2026-12-10T23:{minute:02d}:00+06:00"


def start(sid: str, gap_ms: int = 1500) -> dict:
    return {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0),
            "config": {"night_start": ts(0), "night_end": "2026-12-11T04:00:00+06:00",
                       "hold_capacity_per_hour": 5, "gap_timeout_ms": gap_ms,
                       "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 80000},
                                    {"account_id": "A-2", "customer_id": "C-2", "balance": 1000}],
                       "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
                                 "rules": []}}}


def login(sid: str, seq: int, **over) -> dict:
    ev = {"session_id": sid, "seq": seq, "type": "LOGIN", "ts": ts(seq % 60), "received_at": ts(seq % 60),
          "customer": dict(CUSTOMER), "device_id": "D-1", "geo": "Dhaka", "success": False}
    ev.update(over)
    return ev


def transfer(sid: str, seq: int, **over) -> dict:
    ev = {"session_id": sid, "seq": seq, "type": "TRANSFER", "ts": ts(seq % 60), "received_at": ts(seq % 60),
          "customer": dict(CUSTOMER), "account_id": "A-1", "amount": 100, "rail": "NPSB",
          "device_id": "D-1", "geo": "Dhaka",
          "counterparty": {"account_id": "X-9", "bank": "B", "name": "N", "first_seen": None}}
    ev.update(over)
    return ev


def run(coro_fn):
    async def wrapper():
        sessions.reset()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t", timeout=30) as c:
            return await coro_fn(c)
    return asyncio.run(wrapper())


async def post(c, ev):
    content = ev if isinstance(ev, (bytes, str)) else json.dumps(ev)
    r = await c.post("/decide", content=content)
    return r.status_code, r.json()


def test_health():
    async def t(c):
        r = await c.get("/health")
        assert r.status_code == 200 and r.json() == {"status": "ok"}
    run(t)


# ---------------- validation: one test per error code ----------------
def test_malformed_json():
    async def t(c):
        await post(c, start("S"))
        for bad in [b"{not json", b"[1,2]", b"42", b'"x"', b"", b'{"a": NaN}']:
            assert await post(c, bad) == (400, {"error": "MALFORMED_JSON"})
    run(t)


def test_missing_field():
    async def t(c):
        await post(c, start("S"))
        cases = []
        ev = login("S", 2); del ev["ts"]; cases.append(ev)
        ev = login("S", 2); ev["device_id"] = None; cases.append(ev)
        ev = login("S", 2); del ev["customer"]["home_geo"]; cases.append(ev)
        ev = transfer("S", 2); del ev["counterparty"]["first_seen"]; cases.append(ev)
        ev = start("S2"); del ev["config"]["accounts"]; cases.append(ev)
        for ev in cases:
            assert await post(c, ev) == (400, {"error": "MISSING_FIELD"}), ev
    run(t)


def test_invalid_field():
    async def t(c):
        await post(c, start("S"))
        cases = []
        cases.append(login("S", True))                          # bool is not int
        cases.append(login("S", 0))                             # seq >= 1
        cases.append(login("S", 2, success="false"))
        cases.append(login("S", 2, ts="2026-12-10T23:00:00+05:00"))
        cases.append(login("S", 2, ts="2026-02-30T23:00:00+06:00"))   # not a real date
        cases.append(login("S", 2, ts="2026-12-10T23:00:00.5+06:00"))
        cases.append(transfer("S", 2, amount=0))
        cases.append(transfer("S", 2, amount=10.0))
        cases.append(transfer("S", 2, rail="npsb"))
        ev = transfer("S", 2); ev["counterparty"]["first_seen"] = "2026/01/01"; cases.append(ev)
        ev = login("S", 2); ev["customer"]["segment"] = "VIP"; cases.append(ev)
        ev = login("S", 2); ev["customer"]["age_band"] = "60"; cases.append(ev)
        ev = login("S", 2); ev["customer"]["avg_monthly_out"] = True; cases.append(ev)
        cases.append(transfer("S", 2, memo=5))
        cases.append(login("S", 2, customer="C-1"))
        for ev in cases:
            assert await post(c, ev) == (400, {"error": "INVALID_FIELD"}), ev
        # memo optional / null and first_seen date are fine
        assert (await post(c, transfer("S", 2, memo=None)))[0] == 200
        ev = transfer("S", 3); ev["counterparty"]["first_seen"] = "2026-01-01"
        assert (await post(c, ev))[0] == 200
    run(t)


def test_negative_ints_are_not_invalid():
    """SPEC only restricts amount (> 0) and seq (>= 1); other ints just need the int type."""
    async def t(c):
        ev = start("S")
        ev["config"]["hold_capacity_per_hour"] = -1
        ev["config"]["accounts"][0]["balance"] = -5
        assert (await post(c, ev))[0] == 200
        ev = start("S2")
        ev["config"]["gap_timeout_ms"] = -1
        assert (await post(c, ev))[0] == 200
        seq = 2
        for field in ("account_age_days", "last_active_days", "avg_monthly_out"):
            e = login("S", seq); e["customer"][field] = -3
            assert (await post(c, e))[0] == 200, field
            seq += 1
        for field, bad in (("balance", 1.5), ("hold_capacity_per_hour", "5"), ("gap_timeout_ms", True)):
            e = start("S3")
            (e["config"]["accounts"][0] if field == "balance" else e["config"])[field] = bad
            assert await post(c, e) == (400, {"error": "INVALID_FIELD"}), field
        e = login("S", seq); e["customer"]["account_age_days"] = 1.0
        assert await post(c, e) == (400, {"error": "INVALID_FIELD"})
    run(t)


def test_unknown_type():
    async def t(c):
        await post(c, start("S"))
        assert await post(c, login("S", 2, type="LOGOUT")) == (400, {"error": "UNKNOWN_TYPE"})
    run(t)


def test_unknown_session():
    async def t(c):
        assert await post(c, login("NOPE", 2)) == (400, {"error": "UNKNOWN_SESSION"})
    run(t)


def test_unknown_account():
    async def t(c):
        await post(c, start("S"))
        assert await post(c, transfer("S", 2, account_id="A-404")) == (400, {"error": "UNKNOWN_ACCOUNT"})
        ev = transfer("S", 2, rail="INTERNAL")  # counterparty X-9 not ours
        assert await post(c, ev) == (400, {"error": "UNKNOWN_ACCOUNT"})
        ev["counterparty"]["account_id"] = "A-2"
        assert (await post(c, ev))[0] == 200
    run(t)


def test_invalid_event_does_not_take_turn():
    async def t(c):
        await post(c, start("S"))
        assert (await post(c, login("S", 2, success=1)))[0] == 400
        assert await post(c, login("S", 2)) == (200, ACK)
    run(t)


# ---------------- idempotency ----------------
def test_duplicate_returns_stored_response():
    async def t(c):
        await post(c, start("S"))
        first = await post(c, login("S", 2))
        dup = login("S", 2, received_at=ts(59))  # received_at ignored
        assert await post(c, dup) == first
        assert await post(c, start("S")) == (200, ACK)
    run(t)


def test_payload_mismatch():
    async def t(c):
        await post(c, start("S"))
        await post(c, login("S", 2))
        assert await post(c, login("S", 2, geo="Khulna")) == (409, {"error": "PAYLOAD_MISMATCH"})
    run(t)


def test_waiting_duplicate_and_mismatch():
    async def t(c):
        await post(c, start("S"))
        a = asyncio.create_task(post(c, login("S", 3)))
        await asyncio.sleep(0.05)
        b = asyncio.create_task(post(c, login("S", 3)))
        await asyncio.sleep(0.05)
        assert await post(c, login("S", 3, geo="X")) == (409, {"error": "PAYLOAD_MISMATCH"})
        assert await post(c, login("S", 2)) == (200, ACK)
        assert await a == (200, ACK) and await b == (200, ACK)
    run(t)


# ---------------- ordering ----------------
def test_out_of_order_4_before_3():
    async def t(c):
        await post(c, start("S"))
        await post(c, login("S", 2))
        order = []

        async def send(ev):
            res = await post(c, ev)
            order.append(ev["seq"])
            return res
        t4 = asyncio.create_task(send(login("S", 4)))
        await asyncio.sleep(0.03)
        t3 = asyncio.create_task(send(login("S", 3)))
        assert await t4 == (200, ACK) and await t3 == (200, ACK)
        s = sessions.get("S")
        assert s.next_seq == 5 and not s.given_up
        assert sorted(s.results) == [1, 2, 3, 4]
    run(t)


def test_gap_timeout_then_stale_seq():
    async def t(c):
        await post(c, start("S", gap_ms=200))
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        assert await post(c, login("S", 3)) == (200, ACK)   # waits for 2, gives up
        assert loop.time() - t0 >= 0.19
        s = sessions.get("S")
        assert 2 in s.given_up and s.next_seq == 4
        assert await post(c, login("S", 2)) == (409, {"error": "STALE_SEQ"})
        assert await post(c, login("S", 4)) == (200, ACK)
    run(t)


def test_gap_two_missing():
    async def t(c):
        await post(c, start("S", gap_ms=150))
        a = asyncio.create_task(post(c, login("S", 4)))
        b = asyncio.create_task(post(c, login("S", 6)))
        assert await a == (200, ACK) and await b == (200, ACK)
        s = sessions.get("S")
        assert s.given_up == {2, 3, 5} and s.next_seq == 7
    run(t)


def test_gap_filled_before_timeout():
    async def t(c):
        await post(c, start("S", gap_ms=300))
        a = asyncio.create_task(post(c, login("S", 3)))
        await asyncio.sleep(0.1)
        assert await post(c, login("S", 2)) == (200, ACK)
        assert await a == (200, ACK)
        s = sessions.get("S")
        assert not s.given_up and s._gap_task is None
    run(t)


# ---------------- isolation / concurrency ----------------
def test_sessions_isolated():
    async def t(c):
        await post(c, start("S1"))
        await post(c, start("S2", gap_ms=100))
        await post(c, login("S1", 2))
        # same seq, different payload, other session -> no mismatch
        assert await post(c, login("S2", 2, geo="Sylhet")) == (200, ACK)
        # gap in S2 does not affect S1
        a = asyncio.create_task(post(c, login("S2", 4)))
        assert await post(c, login("S1", 3)) == (200, ACK)
        assert await a == (200, ACK)
        assert sessions.get("S1").next_seq == 4 and not sessions.get("S1").given_up
        assert sessions.get("S2").given_up == {3}
    run(t)


def test_30_concurrent_requests():
    async def t(c):
        await post(c, start("S"))
        evs = [login("S", s) for s in range(2, 32)]
        random.Random(7).shuffle(evs)
        res = await asyncio.gather(*(post(c, e) for e in evs))
        assert all(r == (200, ACK) for r in res)
        s = sessions.get("S")
        assert s.next_seq == 32 and not s.given_up and not s.pending
    run(t)


def test_concurrent_sessions_bursts():
    async def t(c):
        await asyncio.gather(*(post(c, start(f"S{i}")) for i in range(8)))
        evs = [login(f"S{i}", s) for i in range(8) for s in range(2, 32)]
        random.Random(3).shuffle(evs)
        res = await asyncio.gather(*(post(c, e) for e in evs))
        assert all(r == (200, ACK) for r in res)
        assert all(sessions.get(f"S{i}").next_seq == 32 for i in range(8))
    run(t)


def test_money_placeholder_never_500():
    async def t(c):
        await post(c, start("S"))
        status, body = await post(c, transfer("S", 2))
        assert status == 200 and "decision" in body
    run(t)
