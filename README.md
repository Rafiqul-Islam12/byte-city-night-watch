# 🌙 Night Watch: real-time fraud rule engine

> Analysts write fraud rules in plain English. Night Watch compiles them once and decides every payment
> event in milliseconds: deterministic, idempotent, never a 500.

![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)
![Tests](https://img.shields.io/badge/tests-229%20passing-138A3F)
![Night 0](https://img.shields.io/badge/Night%200-7%2F7-138A3F)
![Railway](https://img.shields.io/badge/Live%20on-Railway-0B0D0E?logo=railway&logoColor=white)

**Live API:** https://byte-city-night-watch-production-05c2cd09.up.railway.app
· **Dashboard:** [open the live dashboard](https://byte-city-night-watch-production-05c2cd09.up.railway.app/)
(tabs can be linked directly, e.g. [`/#how`](https://byte-city-night-watch-production-05c2cd09.up.railway.app/#how))

Byte City AI Hackathon, RUET CSE Fest 2K27, Mission 01 · **Team NeuroProp, Comilla University**

**All data in this repository is synthetic.** No real customers, accounts or transactions.

## 📸 Screenshots

| Overview | How it works | Rules & Playground |
|---|---|---|
| ![Overview](docs/screenshots/overview.png) | ![How it works](docs/screenshots/how-it-works.png) | ![Rules](docs/screenshots/rules.png) |
| Live KPIs, decision mix, request rate, reason and error codes | The path from event to response, with the rule compiler | Each English rule beside its compiled condition tree, plus a playground and the practice-night replay |

## 🧩 Problem

Byte City Bank receives a stream of payment events (transfers, MFS cash-outs, card payments, logins, SIM
swaps and others). Each event arrives as one HTTP request, and the API must answer synchronously with
**APPROVE**, **HOLD** or **DECLINE** and a reason. Events can arrive out of order or more than once. The fraud
rules are written in English by analysts and can change mid-night. A hidden grader replays whole nights and
compares every response field by field.

## ✨ Features

- ⚡ **Fast, synchronous decisions**: one event in, one JSON answer out, well within the 7 s limit.
- 🧠 **English → rules compiler**: a deterministic parser first, an LLM only as a verified fallback.
- 🔁 **Ordering & idempotency**: out-of-order buffering with a gap timeout, exact replay for duplicates.
- 💰 **Ledger, holds & freezes**: balances, hold capacity, analyst verdicts and account freezes.
- 🛡️ **Never a 500**: every step is wrapped and falls back safely.
- 📊 **Live dashboard**: KPIs, live feed with a per-event pipeline drawer, rules playground, night explorer,
  `/health` badge, toast alerts for new holds and freezes.
- 🧪 **Heavily tested**: 229 tests, the Night 0 replay, generated nights and a load test.

## 🏗️ Architecture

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

| Layer | Code | Role |
|---|---|---|
| Validation | `app/validate.py` | fixed-order checks, 400 codes; an invalid event changes no state |
| Ordering buffer | `app/session.py` | per-session seq, gap timeout, duplicates, 409 for stale or mismatched events |
| Pipeline + engine | `app/engine.py`, `app/features.py`, `app/evaluator.py` | money movement, holds, freezes, facts, features, rules in priority order |
| Compiler | `app/compiler/` | English rules → condition trees |
| Telemetry | `app/telemetry.py` | bounded in-memory stats for the dashboard; never affects `/decide` |

## 🛠️ How rules are compiled

Compilation happens on `SESSION_START` and `RULES_UPDATE`, never per event, under a hard budget
(`COMPILE_BUDGET_S`).

1. **Cache**: every verified compilation is cached (the Night 0 rules are pre-seeded), so a repeated rule is instant.
2. **Deterministic parser**: turns the English text into a condition tree with no network call.
3. **Verifier**: checks every fact, operator and value type, and that every phrase of the rule is covered.
   If the parser's result passes, it is used and no LLM is called.
4. **LLM fallback**: only when the parser is unsure or rejected. **Gemini** is the primary provider and
   **Groq** the backup (`LLM_PROVIDERS`, tried in order). Each LLM answer goes through the same verifier.
5. **Cache write**: the verified result is stored for next time. If nothing passes, the event gets
   `422 COMPILATION_FAILED`.

## 🔁 Ordering & idempotency

- Each session has its own sequence. An event that arrives ahead of a gap waits in the buffer until the
  missing seq arrives or the gap timeout expires.
- A **duplicate** (same seq, same payload apart from `received_at`) gets exactly the stored response, even
  if the first copy is still waiting.
- A different payload for a seq already seen gets `409 PAYLOAD_MISMATCH`; an old seq gets `409 STALE_SEQ`.

## 💰 Ledger & holds

Money-out events run a 7-step pipeline: money in → frozen check → funds check → rules → hold capacity →
freeze → apply. HOLDs reserve funds until an `ANALYST_VERDICT` resolves them. A rule can freeze an
account, after which its money-out events are declined with `ACCOUNT_FROZEN`. The dashboard's event
drawer shows which step decided each event.

## 📜 API contract

| Endpoint | Status | Body |
|---|---|---|
| `GET /health` | 200 | `{"status":"ok"}` |
| `POST /decide` | 200 | decision, reason codes, actions, balance (or ACK for non-money events) |
| `POST /decide` | 400 | `{"error":"<VALIDATION_CODE>"}` |
| `POST /decide` | 409 | `{"error":"STALE_SEQ" \| "PAYLOAD_MISMATCH"}` |
| `POST /decide` | 422 | `{"error":"COMPILATION_FAILED"}` (SESSION_START / RULES_UPDATE only) |

`/decide` never returns 500. Full detail is in `SPEC.md`. The dashboard uses a separate read-only API
under `/ui-api/*` that the grader never calls.

## 📈 Results

| Check | Result |
|---|---|
| `pytest -q` | 229 passed, 1 skipped |
| Night 0 replay (`scripts/replay.py --local`) | **7/7** exact match |
| Generated nights (`scripts/gen_nights.py --local`) | 0 mismatches |
| Parser accuracy | 40/40 + 60/60 rule sets |
| Load test (8 concurrent sessions, bursts of 30) | p95 < 1 s, no 5xx |

## ▶️ Run locally

```powershell
pip install -r requirements-dev.txt
copy .env.example .env        # optional: add LLM keys
uvicorn app.main:app --port 8000 --workers 1
# open http://localhost:8000/  (dashboard), e.g. http://localhost:8000/#how
```

## 🧪 Tests

```powershell
pytest -q
python scripts/replay.py --local tests/fixtures/night0.json
python scripts/replay.py --url http://localhost:8000 tests/fixtures/night0.json --session-prefix T1-
```

## ⚙️ Environment variables

| Name | Default | Meaning |
|---|---|---|
| `LLM_PROVIDERS` | none | JSON list of OpenAI-compatible providers `{name, base_url, api_key, model}`, tried in order |
| `LLM_TIMEOUT_S` | 3.5 | timeout for each LLM call |
| `COMPILE_BUDGET_S` | 6.0 | hard deadline for compiling a ruleset |
| `COMPILE_CACHE_PATH` | `compile_cache.json` | file for the compile cache |
| `NIGHTWATCH_COMPILER` | unset | `fixture` = exact Night 0 compilations only (tests, offline replay) |
| `PLAYGROUND_RPM` | 6 | rate limit for the playground |
| `PORT` | 8000 | HTTP port (set by Railway) |

The service runs without `LLM_PROVIDERS`, using the cache and the parser only. Keys are set only as
environment variables and never committed.

## 🗂️ Project structure

```
byte-city-night-watch/
├── app/
│   ├── main.py          FastAPI app: /health, /decide, /ui-api/*, static dashboard
│   ├── validate.py      400 validation
│   ├── session.py       ordering buffer, gap timeout, idempotency, locks
│   ├── engine.py        pipeline, ledger, holds, verdicts, freeze
│   ├── features.py      built-in facts and f.* features
│   ├── evaluator.py     condition evaluator
│   ├── telemetry.py     dashboard stats
│   └── compiler/        parser, verifier, LLM chain, cache
├── web/                 dashboard (index.html, app.js; Tailwind + Chart.js via CDN)
├── scripts/replay.py    replays a night JSON and diffs the responses
├── tests/               pytest suite + fixtures/night0.json
├── docs/                problem statement, rule language, screenshots
├── SPEC.md · AUDIT.md   condensed spec and requirement-to-test audit
└── railway.json · Procfile · .python-version
```

## 🤖 AI tools used

- **Claude Code (Anthropic)**: design, coding, tests and documentation during development.
- **Runtime LLMs (Gemini primary, Groq backup)**: only a fallback rule compiler, called when the
  deterministic parser cannot compile a rule with full confidence. Their output is always verified, and
  decisions never call an LLM.

## 🙏 Credits

FastAPI, Starlette, Pydantic, Uvicorn, httpx, python-dotenv and pytest (MIT/BSD licenses); Tailwind CSS
and Chart.js (MIT) for the dashboard; shields.io badges.

---

**Team NeuroProp — Comilla University** · RUET CSE Fest 2K27 · Byte City AI Hackathon

*All data is synthetic.*
