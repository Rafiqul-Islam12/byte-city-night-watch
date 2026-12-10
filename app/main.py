"""FastAPI app: GET /health, POST /decide. /decide never returns 500."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app import engine, session as sessions
from app.compiler import compile_budget, llm
from app.compiler.llm import load_local_env
from app.validate import ValidationError, check_session, parse_body, validate_static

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


@app.post("/decide")
async def decide(request: Request):
    try:
        raw = await request.body()
        status, body = await decide_event(raw)
    except Exception:
        status, body = 200, engine.ack_body()
    return JSONResponse(body, status_code=status)
