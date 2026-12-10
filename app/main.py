"""FastAPI app: GET /health, POST /decide. /decide never returns 500."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from app import engine, session as sessions, telemetry
from app.compiler import compile_budget, llm
from app.compiler.llm import load_local_env
from app.validate import ValidationError, check_session, parse_body, validate_static

log = logging.getLogger("nightwatch.main")
load_local_env()  # local runs: repo-root .env; production: real env vars (never overridden)


@asynccontextmanager
async def lifespan(_app):
    # One line, provider NAMES only (never keys/URLs); no network at startup.
    try:
        names = [p.name for p in llm.providers()]
    except Exception:
        names = []
    logging.getLogger("uvicorn.error").info("nightwatch ready: llm_providers=%s compile_budget_s=%s",
                                            ",".join(names) or "none", compile_budget())
    yield


app = FastAPI(title="Night Watch", lifespan=lifespan)


@app.exception_handler(Exception)
async def _any_error(request: Request, exc: Exception):  # last-resort guard
    if request.url.path == "/decide":
        return JSONResponse(engine.ack_body(), status_code=200)
    return JSONResponse({"error": "INTERNAL"}, status_code=503)


@app.get("/health")
async def health():
    return {"status": "ok"}


async def decide_event(raw: bytes) -> tuple[int, dict]:
    try:
        ev = parse_body(raw)
        validate_static(ev)
        sess = sessions.get(ev["session_id"])
        check_session(ev, sess)
    except ValidationError as e:
        return 400, {"error": e.code}
    if ev["type"] == "SESSION_START" and sess is None:
        sess = sessions.get_or_create(ev)
    return await sess.submit(ev)


def decide_budget() -> float:
    """Every /decide answers within this many seconds of arrival (SPEC: 8 s hard limit)."""
    try:
        return float(os.environ.get("DECIDE_BUDGET_S", "7.3"))
    except ValueError:
        return 7.3


def timeout_response(raw: bytes) -> tuple[int, dict]:
    try:
        ev = json.loads(raw)
    except Exception:
        ev = {}
    return engine.fallback_response(ev if isinstance(ev, dict) else {})


@app.post("/decide")
async def decide(request: Request):
    t0 = time.monotonic()
    raw = b""
    try:
        raw = await request.body()
        # The work keeps running in the background if the guard fires, so session state stays consistent
        # (the stored response is what later duplicates get).
        task = sessions._spawn(decide_event(raw))
        left = max(0.05, decide_budget() - (time.monotonic() - t0))
        status, body = await asyncio.wait_for(asyncio.shield(task), timeout=left)
    except asyncio.TimeoutError:
        log.warning("/decide time guard fired after %.2fs", time.monotonic() - t0)
        status, body = timeout_response(raw)
    except Exception:
        log.exception("/decide failed")
        status, body = 200, engine.ack_body()
    try:  # dashboard telemetry: after the answer is computed, off the response path, never raises
        asyncio.get_running_loop().call_soon(telemetry.record, raw, status, body, (time.monotonic() - t0) * 1000)
    except Exception:
        pass
    return JSONResponse(body, status_code=status)


# ---------------------------------------------------------------- dashboard (ignored by the grader)
WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
NIGHT0 = os.path.join(os.path.dirname(WEB), "tests", "fixtures", "night0.json")
_COMPILE_HITS: dict[str, list] = {}


def _rpm() -> int:
    try:
        return int(os.environ.get("PLAYGROUND_RPM", "6"))
    except ValueError:
        return 6


@app.get("/")
async def dashboard():
    return FileResponse(os.path.join(WEB, "index.html"))


@app.get("/web/{name}")
async def web_file(name: str):
    path = os.path.join(WEB, os.path.basename(name))
    if not os.path.isfile(path):
        return JSONResponse({"error": "NOT_FOUND"}, status_code=404)
    return FileResponse(path)


def _ui(fn):
    try:
        return JSONResponse(fn())
    except Exception:
        log.exception("ui-api error")
        return JSONResponse({"error": "UI_API"}, status_code=503)


def _session_or_404(sid):
    s = sessions.get(sid)
    if s is None:
        raise KeyError(sid)
    return s


@app.get("/ui-api/overview")
async def ui_overview():
    from app.compiler import COMPILE_LOG
    return _ui(lambda: telemetry.overview(sessions.SESSIONS, COMPILE_LOG))


@app.get("/ui-api/events")
async def ui_events(session: str | None = None, type: str | None = None, decision: str | None = None,
                    limit: int = 200):
    return _ui(lambda: telemetry.events(session, type, decision, max(1, min(limit, 500))))


@app.get("/ui-api/sessions")
async def ui_sessions():
    return _ui(lambda: telemetry.session_list(sessions.SESSIONS))


@app.get("/ui-api/session/{sid}")
async def ui_session(sid: str):
    s = sessions.get(sid)
    if s is None:
        return JSONResponse({"error": "UNKNOWN_SESSION"}, status_code=404)
    return _ui(lambda: telemetry.session_detail(s))


@app.get("/ui-api/rules/{sid}")
async def ui_rules(sid: str):
    s = sessions.get(sid)
    if s is None:
        return JSONResponse({"error": "UNKNOWN_SESSION"}, status_code=404)
    return _ui(lambda: telemetry.rules_view(s))


@app.post("/ui-api/compile")
async def ui_compile(request: Request):
    ip = request.client.host if request.client else "?"
    now = time.time()
    hits = [t for t in _COMPILE_HITS.get(ip, []) if now - t < 60]
    if len(hits) >= _rpm():
        return JSONResponse({"error": "RATE_LIMITED", "retry_after_s": int(60 - (now - hits[0])) + 1},
                            status_code=429)
    hits.append(now)
    _COMPILE_HITS[ip] = hits
    try:
        data = json.loads(await request.body())
        text = data.get("text") if isinstance(data, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            return JSONResponse({"error": "BAD_TEXT"}, status_code=400)
        from app.compiler import compile_budget, compile_rule
        compiled, rec = await compile_rule({"id": "PLAYGROUND", "text": text}, time.monotonic() + compile_budget())
        return JSONResponse({"compiled": compiled, "record": rec})
    except Exception:
        log.exception("playground compile failed")
        return JSONResponse({"error": "COMPILE_ERROR"}, status_code=503)


@app.post("/ui-api/practice")
async def ui_practice():
    """Replay night0.json in-process under DEMO-<random>; expected vs actual per delivery."""
    import copy
    import uuid

    import httpx
    from scripts.replay import build_steps, diff
    try:
        with open(NIGHT0, encoding="utf-8") as f:
            night = json.load(f)
        sid = f"DEMO-{uuid.uuid4().hex[:6]}"
        rows = []
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://demo", timeout=30) as c:
            for step in build_steps(night):
                async def one(d, k):
                    await asyncio.sleep(0.03 * k)
                    ev = copy.deepcopy(d["event"])
                    ev["session_id"] = sid
                    r = await c.post("/decide", content=json.dumps(ev, ensure_ascii=False))
                    return d, r.status_code, r.json()
                for d, st, body in await asyncio.gather(*(one(d, k) for k, d in enumerate(step))):
                    errs = diff(d.get("status"), d.get("body"), st, body)
                    rows.append({"seq": d["event"].get("seq"), "type": d["event"].get("type"),
                                 "expected": {"status": d.get("status"), "body": d.get("body")},
                                 "actual": {"status": st, "body": body}, "ok": not errs, "diff": errs})
        rows.sort(key=lambda r: r["seq"] or 0)
        return JSONResponse({"session_id": sid, "night": night.get("night"), "rows": rows,
                             "passed": sum(r["ok"] for r in rows), "total": len(rows)})
    except Exception:
        log.exception("practice night failed")
        return JSONResponse({"error": "PRACTICE_FAILED"}, status_code=503)
