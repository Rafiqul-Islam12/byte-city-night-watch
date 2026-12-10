# Night Watch — real-time fraud rule engine

Byte City AI Hackathon (RUET CSE Fest 2K27), Mission 01. Night Watch is an HTTP API that receives a
stream of payment events, one per request, and returns a decision for each: APPROVE, HOLD or DECLINE, with a
reason. Analysts write the fraud rules in plain English. Night Watch compiles them into structured conditions
and applies them deterministically to every event.

**All data in this repository is synthetic.** No real customers, accounts or transactions.

## Architecture

```mermaid
flowchart LR
    R[POST /decide] --> V[Validation<br/>400 codes]
    V --> B[Ordering buffer<br/>per session: seq, gaps,<br/>duplicates, stale]
    B --> P[Pipeline<br/>ledger, holds, freeze]
    P --> E[Rule engine<br/>facts + f.* features<br/>condition evaluator]
    P -- SESSION_START /<br/>RULES_UPDATE --> C
    subgraph C[Compiler chain, hard deadline]
      direction LR
      K[Cache] --> PA[Deterministic parser<br/>+ verifier]
      PA -- unsure / rejected --> L[LLM providers<br/>LLM_PROVIDERS, in order]
    end
    C --> E
    E --> O[JSON response]
```

- **Validation** (`app/validate.py`): checks each event in a fixed order and returns a 400 code. An invalid
  event does not change any state.
- **Ordering buffer** (`app/session.py`): per-session sequencing. It buffers out-of-order events, gives up
  on a gap after a timeout, replays stored responses for duplicates, and returns 409 for stale or mismatched
  events.
- **Pipeline + rule engine** (`app/engine.py`, `app/features.py`, `app/evaluator.py`): money movement,
  holds, freezes, built-in facts and features, and rule evaluation in priority order.
- **Compiler** (`app/compiler/`): turns English rules into conditions.
  1. Cache: the Night 0 rules are pre-seeded, and every verified compilation is cached.
  2. Deterministic parser: if its result passes the verifier and every phrase is covered, it is used and no
     LLM call is made.
  3. LLM chain: called only when the parser fails, leaves phrases uncovered or is rejected by the verifier.
     Providers are tried in order and every answer is verified.
  4. Best-effort fallback. The whole chain runs under `COMPILE_BUDGET_S`.

## API contract (summary; full detail in `SPEC.md`)

| Endpoint | Response |
|---|---|
| `GET /health` | `200 {"status":"ok"}` |
| `POST /decide` | one event in, one JSON response out, synchronously, within 7 s |

`/decide` status codes:
- `200`: a valid response body.
- `400 {"error":"CODE"}`: validation failed.
- `409 {"error":"STALE_SEQ" | "PAYLOAD_MISMATCH"}`: ordering conflict.
- `422 {"error":"COMPILATION_FAILED"}`: SESSION_START or RULES_UPDATE only.

`/decide` never returns 500. A duplicate event gets exactly the response stored for the first one.

## Run, test, replay

```powershell
pip install -r requirements-dev.txt
copy .env.example .env        # optional: add LLM keys for local runs
uvicorn app.main:app --port 8000 --workers 1
pytest -q
python scripts/replay.py --local tests/fixtures/night0.json
python scripts/replay.py --url http://localhost:8000 tests/fixtures/night0.json --session-prefix T1-
```

## Dashboard
Open `/` on the running service (static `web/index.html` + `web/app.js`, Tailwind + Chart.js from CDN,
refreshes every 2 s, with a pause button). The grader never calls it, and it cannot change `/decide`:
`app/telemetry.py` records each request after its answer is computed, keeps only the last 2000 requests,
and swallows its own errors.
- **Overview**: KPIs (events, live nights, decision counts, Taka protected = held + declined money-out,
  frozen accounts, open holds, p50/p95 latency, compiler source split), plus decision, rate, reason-code
  and error-code charts.
- **Live feed**: the latest requests, with filters. Click a row to open the request/response JSON, the
  facts table and the 7-step pipeline the event went through.
- **Rules & Playground**: each rule's English text beside its compiled condition tree, with a source badge.
  You can compile a rule (`POST /ui-api/compile`, parser first, `PLAYGROUND_RPM` per IP per minute) and
  run the practice night (`POST /ui-api/practice` replays Night 0 under `DEMO-<random>`).
- **Night explorer**: seq timeline (processed / waited / given up / duplicate / invalid), balance per
  account, holds and frozen accounts.

Read-only API: `GET /ui-api/overview`, `/ui-api/events?session=&type=&decision=`, `/ui-api/sessions`,
`/ui-api/session/{id}`, `/ui-api/rules/{id}`.

## Environment variables

| Name | Default | Meaning |
|---|---|---|
| `LLM_PROVIDERS` | none | JSON list of OpenAI-compatible providers `{name, base_url, api_key, model}`, tried in order (see `.env.example`) |
| `LLM_TIMEOUT_S` | 3.5 | timeout for each LLM call |
| `COMPILE_BUDGET_S` | 6.0 | hard deadline for compiling a ruleset |
| `COMPILE_CACHE_PATH` | `compile_cache.json` | file for the compile cache |
| `NIGHTWATCH_COMPILER` | unset | set to `fixture` to use the exact Night 0 compilations only (tests and offline replay) |
| `PLAYGROUND_RPM` | 6 | rate limit for the playground |
| `PORT` | 8000 | HTTP port (set by Railway) |

The service runs without `LLM_PROVIDERS`; it then uses the cache and the parser only. Set keys only as
environment variables and never commit them.

## Deployment

The repository includes `railway.json`, a `Procfile` and `.python-version`. The service runs as a single
uvicorn worker (all state is in memory) with a health check on `/health`.

## Tech stack

Python 3.11, FastAPI, Uvicorn, httpx, python-dotenv, pytest.

## AI tools used

- **Claude Code (Anthropic)** was used during development: design, coding, tests and documentation.
- **Runtime LLMs.** The OpenAI-compatible providers listed in `LLM_PROVIDERS` (for example Gemini, Groq or
  OpenRouter models) serve only as a fallback rule compiler. They are called when the deterministic parser
  cannot compile a rule with full confidence. Their output is always verified, and decisions themselves never
  call an LLM.

## Open-source credits

FastAPI, Starlette, Pydantic, Uvicorn, httpx, python-dotenv and pytest, each under its own open-source license
(MIT or BSD).
