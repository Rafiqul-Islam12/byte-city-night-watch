"""Dashboard API: read-only views over telemetry; telemetry can never break /decide."""
import asyncio
import json

import httpx

from app import session as sessions, telemetry
from app.main import app

NIGHT0 = json.load(open("tests/fixtures/night0.json", encoding="utf-8"))


def _run(fn):
    async def go():
        sessions.reset()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=30) as c:
            return await fn(c)
    return asyncio.run(go())


def test_ui_api_views_after_a_night():
    async def t(c):
        for d in NIGHT0["deliveries"]:
            await c.post("/decide", content=json.dumps(d["event"]))
        await asyncio.sleep(0)
        sid = NIGHT0["deliveries"][0]["event"]["session_id"]
        ov = (await c.get("/ui-api/overview")).json()
        assert ov["events"] >= 7 and ov["decisions"]["ACK"] >= 1 and ov["p95_ms"] is not None
        evs = (await c.get(f"/ui-api/events?session={sid}")).json()
        assert evs and evs[0]["session_id"] == sid
        det = (await c.get(f"/ui-api/session/{sid}")).json()
        assert det["timeline"] and "A-113" in det["balances"]
        rules = (await c.get(f"/ui-api/rules/{sid}")).json()
        assert [r["id"] for r in rules["rules"]] and rules["rules"][0]["compiled"]
        assert (await c.get("/ui-api/session/NOPE")).status_code == 404
        assert (await c.get("/")).status_code == 200
    _run(t)


def test_telemetry_failure_never_breaks_decide(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(telemetry, "record", boom)

    async def t(c):
        r = await c.post("/decide", content=json.dumps(NIGHT0["deliveries"][0]["event"]))
        await asyncio.sleep(0)
        assert r.status_code == 200 and r.json()["decision"] == "ACK"
    _run(t)


def test_compile_rate_limit(monkeypatch):
    monkeypatch.setenv("PLAYGROUND_RPM", "2")
    from app import main
    main._COMPILE_HITS.clear()

    async def t(c):
        text = "If the amount is 20000 Taka or more, hold it for the analysts as mule activity and keep checking the rest."
        codes = [(await c.post("/ui-api/compile", content=json.dumps({"text": text}))).status_code for _ in range(3)]
        assert codes[:2] == [200, 200] and codes[2] == 429
    _run(t)
