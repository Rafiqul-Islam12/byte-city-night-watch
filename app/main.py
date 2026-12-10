"""FastAPI app: GET /health, POST /decide. /decide never returns 500."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app import engine, session as sessions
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
    return JSONResponse(body, status_code=status)
