# CLAUDE.md — Night Watch (RUET CSE Fest 2K27 · Byte City AI Hackathon, Mission 01)

## What this repo is
A real-time fraud rule engine API ("Night Watch") + a live dashboard. The grader calls ONLY
`GET /health` and `POST /decide`. Hidden test nights decide our score. Deadline: 10 Dec 2026, 22:00 BST.

## Source of truth
- Read `SPEC.md` (condensed, complete). Read it fully once per session; do NOT re-read the PDFs unless
  SPEC.md is unclear on a point — then read only the cited section of `docs/*.pdf`.
- `tests/fixtures/night0.json` = the official practice night with exact expected responses.
- Never add behaviour beyond the spec. Never add own fraud checks. Exact field names, enums, status codes.

## Stack (fixed — do not change)
- Python 3.11+, FastAPI + uvicorn (single worker, in-memory state, asyncio), httpx for LLM calls.
- Dashboard: static `web/` (HTML + Tailwind CDN + Chart.js CDN + vanilla JS), served by the same app at `/`.
- Tests: pytest. Replay tool: `scripts/replay.py`.

## Layout
```
app/main.py         FastAPI app, routes (/health, /decide, /ui-api/*, static)
app/validate.py     400 validation
app/session.py      per-session state, ordering buffer, gap timeout, idempotency, locks
app/engine.py       pipeline, ledger, holds, verdicts, freeze
app/features.py     built-in facts + all f.* features (table-driven)
app/evaluator.py    condition evaluator (ops, missing, strict types)
app/compiler/       English → compiled rules: outcome extractor, LLM chain, deterministic parser, cache, verifier
app/telemetry.py    bounded in-memory stats for the dashboard (never affects /decide answers)
web/                dashboard
scripts/replay.py   replays a night JSON against a base URL (honours out-of-order waves), diffs responses
tests/              pytest
```

## Hard rules for you (Claude Code)
1. NEVER `git push`. The user pushes.
2. Commit at the end of each task with a clear message. NEVER add a `Co-Authored-By` trailer or any
   AI attribution line to commit messages.
3. Never commit secrets. Keys only via env vars; `.env` is in .gitignore. Provide `.env.example`.
4. Run `pytest -q` and `python scripts/replay.py --local tests/fixtures/night0.json` before every commit
   (once they exist). Do not commit red tests.
5. /decide must never return 500 and never take > 7 s. Wrap everything; fall back safely.
6. Keep output short to save tokens: no long explanations, no echoing whole files, run tests with `-q`,
   do not print large JSON. Read files only when needed.
7. At the end of every task, print a short report in this exact shape:
   - ✅ Done: (bullets)
   - 🧪 Tests: (pass counts)
   - 🖥️ UI: (what is visible now, if anything)
   - ▶️ How to run/test locally: (commands)
   - 📤 To push: `git push origin main`
   - ⚠️ Open issues: (if any)

## Env vars
LLM_PROVIDERS (JSON list, tried in order) e.g.
`[{"name":"gemini","base_url":"https://generativelanguage.googleapis.com/v1beta/openai","api_key":"...","model":"..."},
  {"name":"groq","base_url":"https://api.groq.com/openai/v1","api_key":"...","model":"..."}]`
LLM_TIMEOUT_S (default 3.5), COMPILE_BUDGET_S (default 6.0), PLAYGROUND_RPM (default 6), PORT.
