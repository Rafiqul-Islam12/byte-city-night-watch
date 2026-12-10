# Night Watch: Claude Code-এর prompt (ক্রম অনুযায়ী)

## ⏱️ সময়ের plan (মোট ~২ ঘণ্টা ১৫ মিনিট)
| কখন | কী | কেন এই ক্রমে |
|---|---|---|
| 0:00–0:05 | Setup (নিচে) | |
| 0:05–0:30 | **P1** Server core: validation, ordering, idempotency | এগুলোতেই ৩৪ নম্বর |
| 0:30–0:55 | **P2** Engine: features, evaluator, ledger → Night 0 pass | |
| 0:55–1:20 | **P3** Rule compiler: LLM chain + fallback | |
| 1:20–1:30 | **P4** Deploy-এর জন্য তৈরি → **তুমি deploy করবে** (প্রথম নিরাপদ version) | এরপর কিছু ভাঙলেও এটা অন্তত চালু থাকবে |
| 1:30–1:45 | **P5** Hardening: hidden-test-এর মতো test, load, timeout | |
| 1:45–2:05 | **P6** Dashboard UI | |
| 2:05–2:15 | **P7** Final audit → শেষ push আর deploy → video → submit | **৯:৪০-এর মধ্যে submit** |

## 🔧 Setup (একবারই)
1. GitHub-এ **private** repo বানাও (যেমন `night-watch`), clone করো, VS Code-এ খোলো।
2. এই kit-এর সব file repo-র root-এ copy করো (`SPEC.md`, `CLAUDE.md`, `PROMPTS.md`, `.claude/`, `.gitignore`, `docs/`, `tests/fixtures/night0.json`)।
3. Terminal-এ: `git add -A && git commit -m "Add problem spec and fixtures" && git push origin main`
4. VS Code-এ Claude Code খোলো। **প্রতিটা prompt শুরুর আগে `/clear` দাও।** এতে token বাঁচে, আর CLAUDE.md নিজে থেকেই আবার load হয়।
5. Model: core logic-এর P1–P3, P5 আর P7-এ সবচেয়ে শক্তিশালী model ব্যবহার করো। UI (P6)-এ দ্রুত model দিলেও চলবে।

## 💡 Token বাঁচানোর নিয়ম
- প্রতিটা prompt-এর আগে `/clear`। context লম্বা হয়ে গেলে মাঝে `/compact`।
- PDF পড়তে দিও না, SPEC.md-তেই সব আছে।
- Error হলে পুরো log paste কোরো না, শুধু শেষের ২০ লাইন দাও।
- এক prompt-এ এক stage-এর কাজ। নিচের prompt-গুলো হুবহু copy করো।

---

## P1: Server core
```
Read CLAUDE.md and SPEC.md fully (sections 0–4 are this task). Build the server core:

1. Project: requirements.txt (fastapi, uvicorn[standard], httpx, pytest), app/ package, single uvicorn worker.
2. app/main.py: GET /health -> {"status":"ok"}; POST /decide reads the RAW body (do not let FastAPI auto-validate),
   so malformed JSON returns 400 {"error":"MALFORMED_JSON"}. Global try/except: never return 500.
3. app/validate.py: full validation per SPEC §3 in the stated check order, with exact error codes. Strict types
   (bool is not int), timestamp regex ^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$ plus a real-date check,
   enums, nested blocks (customer, counterparty incl. required first_seen key, merchant, beneficiary, config,
   accounts), memo optional/null, amount int > 0, seq int >= 1. UNKNOWN_SESSION and UNKNOWN_ACCOUNT need session state.
4. app/session.py: per-session state object + async ordering per SPEC §2:
   - results[seq] = (status, body, payload_key) where payload_key = canonical JSON of the event without received_at.
   - next_seq, pending buffer {seq: (event, key, asyncio.Future)}, given_up set, an asyncio.Lock per session.
   - On arrival: processed seq -> same key: return stored response; different key: 409 PAYLOAD_MISMATCH.
     Waiting seq -> same key: await the same future; different key: 409 PAYLOAD_MISMATCH.
     seq < next_seq and not processed -> 409 STALE_SEQ. Otherwise buffer + drain.
   - drain(): under the session lock, process next_seq while present in the buffer; resolve futures.
   - Gap timer: when something waits on a missing seq, start one timer (gap_timeout_ms from config). On fire, if still
     missing: give up every missing seq below the lowest buffered seq, jump next_seq, drain. Cancel/restart correctly.
   - 400-invalid events are never stored and never take a seq turn. 422 results ARE stored and take the turn.
   - SESSION_START creates the session (seq 1, processed immediately). Sessions are fully isolated (dict by session_id).
   - Processing is delegated to a function process_event(session, event) -> (status, body) that is async (it may await
     the rule compiler). For now: every non-money event returns the ACK body; SESSION_START/RULES_UPDATE call a
     stub compiler that returns an empty ruleset; money events return a placeholder (P2 implements them).
5. scripts/replay.py: replays a night JSON (format of tests/fixtures/night0.json) against --url BASE or --local (start the
   app in-process with httpx ASGITransport). Honour waves: deliveries with wave "seq" are sent one by one awaiting each
   response; consecutive deliveries with wave "ooo" and the same block are sent concurrently in the order given by the
   wave's "order" list with ~30 ms stagger. Diff status and body field-by-field (ignore "explanation"; compare facts as
   dicts). Print a compact PASS/FAIL table and a final score line. Add --session-prefix to rewrite session_id.
6. tests/test_core.py: validation (one test per error code), duplicates, payload mismatch, out-of-order (4 before 3),
   gap timeout then STALE_SEQ for the late copy, concurrent sessions isolation, 30 concurrent requests.
Commit (no co-author trailer). Print the report from CLAUDE.md.
```

## P2: Engine, features, ledger
```
/clear first. Read CLAUDE.md and SPEC.md (§4–7, §9 are this task). Implement:

1. app/evaluator.py: conditions + operators exactly per SPEC §6 (strict JSON types, missing/null => false for all ops
   except is_missing, NFC + lower-case for contains_any, empty all true / empty any false, unknown op false). Also a
   function collect_facts(rule) returning every leaf fact name.
2. app/features.py: TABLE-DRIVEN implementation of every built-in fact (SPEC §7.2) and every f.* feature (SPEC §7.3,
   including every listed {N} window and nothing else). Use one spec row per feature (types, key path, window, include
   current, filter, aggregate, empty value). Windows inclusive [t-W, t] on ts; minutes since = floor; distinct by
   (type,value); key missing on current event => missing. Parse ts once into epoch seconds. History = list of processed
   valid events in seq order (store parsed copies). Unknown fact names => missing.
3. app/engine.py: the 7-step pipeline of SPEC §5 exactly; ledger with available balances; holds (open/closed, amount,
   internal receiver); hold capacity per Dhaka date+hour bucket counting only final HOLDs; freeze; INTERNAL transfer
   credits; ANALYST_VERDICT effects incl. confirmed-fraud payees; money-in path. Rule engine: enabled rules sorted by
   (priority, id code-point), stop semantics, default when no match, combine_matches() exactly as SPEC §6 in ONE
   function with a docstring explaining the assumption. facts = all built-in/feature leaves of all enabled live rules
   (exclude event.*), null when missing. balance_after on money events. explanation: deterministic human-readable string
   like the night0 example ("HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: ...") and for system codes.
4. Add app/compiler/fixtures.py: a FixtureCompiler with the exact compiled rules of Night 0 (SPEC §8 R-2, and R-1 =
   only R-ATO-02 with the same compiled form) keyed by exact text, used in tests and when NIGHTWATCH_COMPILER=fixture.
5. Tests: tests/test_features.py (every feature: window edges inclusive, current-event inclusion, key missing, empty
   values, distinct-by-type), tests/test_engine.py (each pipeline step, hold capacity rollover by hour, verdict
   release/capture/no-effect cases, freeze then decline, INTERNAL credit, insufficient funds incl. reserved holds,
   combine_matches, facts set). Night 0 replay with --local must be 7/7 PASS (with fixture compiler).
Commit (no co-author trailer). Print the report.
```

## P3: Rule compiler (LLM chain + fallback, never misses)
```
/clear first. Read CLAUDE.md and SPEC.md (§6, §8 are this task). Build app/compiler/ so English rule text -> compiled
rule, robust until 14 Dec:

1. outcome.py (DETERMINISTIC, always used): extract decision / reason / freeze / stop from the outcome words of SPEC §8
   with regexes (decision: approve|hold|decline it; reason phrases; "freeze the account"; "don't check any further
   rules" vs "keep checking the rest"). Its result OVERRIDES whatever the LLM says for then/stop.
2. keywords.py: the full allowed keyword list (event.* paths from SPEC §3 blocks, built-ins, every f.* incl. {N}
   expansions) with a one-line meaning each (from SPEC §7) — used in the LLM prompt and the verifier.
3. llm.py: OpenAI-compatible chat client (httpx.AsyncClient) over LLM_PROVIDERS (JSON env list, tried in order;
   works for Gemini's OpenAI-compatible endpoint, Groq, OpenRouter, OpenAI). temperature 0, JSON output
   (response_format json_object where supported), timeout LLM_TIMEOUT_S. System prompt = SPEC §6 operators + §7 keyword
   list with meanings + §8 conventions verbatim + the Night 0 example pair + 6 more tricky worked examples you write
   (not / not_in single element / contains_any with quotes and Bangla / typed values "the number 1" / empty lists /
   nested either-or inside all / undefined fact like a risk score -> fact "unknown.<snake_name>"). Output schema:
   {"when": condition}. One request per RULE (parallel with asyncio.gather), semaphore limit 4 per provider, 429/5xx ->
   next provider immediately.
4. verifier.py: reject a compiled condition if: a fact is not an allowed keyword and not "unknown.*"; an op is invalid;
   a value type does not match the op; nesting > 5; any integer in the text (outside the outcome part) is absent from
   the condition values; any double-quoted string in the text is absent; a window/number mismatch with the fact
   (e.g. text says 45 minutes failed logins but fact is f.failed_logins_30m). On rejection: one retry with the
   verifier errors fed back, then next provider, then the deterministic parser.
5. parser.py: deterministic fallback parser for the SPEC §8 conventions: phrase lexicon mapping each keyword's meaning
   (event fields, built-ins, every feature incl. windows) to its keyword; boundary words; neq/not/is_missing; lists;
   quoted values; enums in plain words; grouping constructs ("both … and …", "either … or …", "all of these:",
   "any one of these:", "three things: …", "on top of both of those"). It must compile both Night 0 texts exactly.
6. cache.py: in-memory + JSON file cache keyed by sha256 of the whitespace-normalized text; pre-seed with Night 0.
7. compile_ruleset(ruleset, budget=COMPILE_BUDGET_S): cache -> LLM chain -> parser, per rule, in parallel, hard
   deadline. Best-effort policy: if at least the ruleset structure is usable, ACK with every rule that compiled (log
   the failed ones); return 422 COMPILATION_FAILED only if a rule cannot be compiled by ANY path. Record per rule:
   source (cache/llm:<name>/parser), latency, verifier result — for the dashboard.
8. tests/compiler_cases.json: 40 varied texts you write that follow SPEC §8 (cover every operator, grouping, typed
   values, every fraud reason, freeze/stop variants, outcome first vs last, undefined facts) with expected compiled
   JSON. tests/test_compiler.py runs the parser + verifier offline on all of them (target >= 90% exact); LLM tests run
   only if LLM_PROVIDERS is set. Wire the compiler into SESSION_START / RULES_UPDATE (422 semantics of SPEC §8).
9. .env.example with LLM_PROVIDERS example. Never log API keys.
Commit (no co-author trailer). Print the report, including the parser exact-match rate.
```

## P4: Deploy-এর জন্য তৈরি (এটার পরেই তুমি deploy করবে)
```
/clear first. Prepare deployment on Railway (also works on Render):
1. Procfile and railway.json: start command `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`;
   healthcheck path /health. runtime/python version file. Pin requirements versions.
2. Startup must be fast (< 5 s), no network calls at import. Log a one-line startup summary (providers configured: names only).
3. README.md: what it is, architecture (mermaid diagram of request -> validation -> ordering buffer -> pipeline ->
   rule engine/compiler chain -> response), API contract summary, how to run locally, how to run tests and replay,
   env vars, tech stack, "AI tools used" section (Claude Code by Anthropic for development; runtime LLM providers
   listed in LLM_PROVIDERS for rule compilation, with deterministic parser fallback), credits (open-source libs),
   and the note that all data is synthetic.
4. Verify: pytest -q green; replay --local night0 7/7.
Commit (no co-author trailer). Print the report plus EXACT Railway steps for me (create service from GitHub repo,
set variables, generate domain, check /health, run `python scripts/replay.py --url https://<domain> tests/fixtures/night0.json --session-prefix T1-`).
```

## P5: Hardening (hidden test-এর জন্য)
```
/clear first. Harden for the hidden nights (SPEC §2, §5, §9, §10):
1. scripts/gen_nights.py: generate 10 synthetic nights in the night0.json format WITH expected responses computed by an
   independent, simple reference implementation written in this script (do NOT import app code) using the fixture
   compiled rules (provide compiled rules directly, not English). Cover: many accounts, INTERNAL transfers, holds +
   verdicts (FRAUD/LEGIT/repeat/not-a-hold), hold capacity exhaustion across an hour boundary, freeze, insufficient
   funds with reserved holds, money-in into frozen account, every feature family, out-of-order waves, duplicates,
   dropped events with late copies (STALE_SEQ), invalid events (each 400 code), RULES_UPDATE mid-night reading
   history from before the update. Compare the app vs reference via replay --local with compiled rules injected; fix
   every mismatch by re-reading SPEC (if app and reference disagree, SPEC decides).
2. Load test: 8 sessions concurrently, bursts of 30 requests; assert p95 < 1 s (excluding gap waits) and no 5xx.
3. Timeouts: a global per-request guard returns a safe answer before 7.5 s; compiler deadline respected; slow LLM
   simulated with a fake provider in tests.
4. Memory: cap telemetry buffers; sessions after SESSION_END kept (duplicates must still be answered) but compact.
Commit (no co-author trailer). Print the report with the mismatch count before/after.
```

## P6: Dashboard UI (Pubali Bank-এর green আর off-white theme)
```
/clear first. Build a professional, impressive, fully dynamic dashboard in web/ served at "/" by the same app.
It must NEVER change /decide behaviour or speed. Read-only JSON endpoints under /ui-api/* fed by app/telemetry.py
(bounded ring buffers). Brand: "Byte City Bank · Night Watch" (fictional bank). Do NOT use any real bank's logo or name
as our brand. Visual theme inspired by our sponsor's site: deep green #0E6B30, primary green #138A3F, light green
#1FA34A, off-white/cream background #FFF9E8 / #FAF8F2, white cards, gold accent #F2C511 for headline numbers, dark
text #1E2A22. Font: Nunito or Poppins (Google Fonts). Rounded cards, soft shadows, subtle green gradient hero header.
Tech: Tailwind CDN + Chart.js CDN + vanilla JS, single page with tabs, auto-refresh every 2 s (pause button).
Sections:
1. Overview: KPI cards (events processed, nights live, decisions APPROVE/HOLD/DECLINE/ACK, Taka protected =
   declined+held money-out amount, frozen accounts, open holds, p50/p95 latency, compiler cache hit rate); donut of
   decisions; line chart events/min; bar chart reason codes; error-code bar (400/409/422 by code).
2. Live feed: newest events table (time, session, seq, type, amount, decision chip coloured, reasons, matched rules,
   latency), filter by session/type/decision; click a row -> drawer with request JSON, response JSON, facts table, and
   an animated 7-step pipeline flow (Money in → Frozen → Funds → Rule engine → Hold capacity → Freeze → Apply) that
   highlights the path this event took.
3. Night explorer: pick a session -> timeline of seq (processed / waited / given up / duplicate / invalid badges),
   per-account balance line chart over the night, holds table (open/released/captured), frozen accounts, live ruleset.
4. Rules: for the selected night, each rule's English text side by side with its compiled JSON rendered as a
   readable condition tree (all/any/not chips), with source badge (cache / llm:name / parser), latency and verifier status.
5. Playground: textarea for an English rule -> compile (POST /ui-api/compile, cache-first, rate limited to
   PLAYGROUND_RPM per IP, uses the same compiler) -> show tree + JSON; and a "Run practice night" button that replays
   tests/fixtures/night0.json IN-PROCESS under session id DEMO-<random> and animates the results step by step with the
   expected vs actual diff (green ticks).
6. Footer: "RUET CSE Fest 2K27 · Byte City AI Hackathon · Mission 01 — synthetic data only".
Responsive, accessible contrast, no console errors, empty states when no data. Keep JS in web/app.js, CSS minimal.
Commit (no co-author trailer). Print the report with a list of what each tab shows.
```

## P7: Final audit (শেষ commit)
```
/clear first. Final audit against SPEC.md, line by line. Produce AUDIT.md: a checklist table of every requirement in
SPEC §0–§10 -> file:function implementing it -> test covering it -> status. Fix any gap you find (minimal, safe
changes only). Then: pytest -q, replay --local night0 (7/7), gen_nights comparison (0 mismatches), load test.
Confirm: single worker, PORT env, no secrets in repo, .env ignored, /health fast, README complete with AI tools.
Commit "Final audit" (no co-author trailer). Print the report and a 60-second script I can read for the explanation
video (what the problem is, architecture, how rules are compiled with LLM + verifier + parser fallback, dashboard demo).
```

---

## 📤 প্রতিটা prompt-এর পর তোমার কাজ
1. Claude Code-এর report পড়ো (✅ / 🧪 / ⚠️)। Test লাল থাকলে বলো: `fix the failing tests, then commit`
2. `git log --oneline -3`, দেখে নাও commit হয়েছে আর message-এ কোনো Co-Authored-By লাইন নেই
3. `git push origin main`

## 🚀 Deploy (P4-এর পরে, Railway)
1. railway.app → New Project → Deploy from GitHub repo → তোমার repo বেছে নাও
2. Variables-এ `LLM_PROVIDERS` দাও (নিচের format-এ, তোমার key আর model দিয়ে)
3. Settings → Networking → **Generate Domain** → browser-এ `https://<domain>/health` খুলে দেখো `{"status":"ok"}` আসে কিনা
4. নিজের computer থেকে চালাও: `python scripts/replay.py --url https://<domain> tests/fixtures/night0.json --session-prefix T1-`, ফলাফল 7/7 PASS হওয়া উচিত
5. `https://<domain>/` খুললে dashboard দেখা যাবে (P6-এর পরে)

`LLM_PROVIDERS`-এর উদাহরণ (এক লাইনে):
```
[{"name":"gemini","base_url":"https://generativelanguage.googleapis.com/v1beta/openai","api_key":"AIza...","model":"<gemini flash model>"},{"name":"groq","base_url":"https://api.groq.com/openai/v1","api_key":"gsk_...","model":"<groq model>"}]
```

## 🏁 শেষ ধাপ (৯:৩০–১০:০৫)
- ৯:৩০-এর মধ্যে শেষ push → Railway-তে deploy শেষ হলে /health আর replay আবার চালিয়ে দেখো
- Dashboard দেখিয়ে ৬০ সেকেন্ডের video বানাও (script P7 দেবে) → YouTube unlisted বা Drive link
- Form: base URL + repo link + video → **৯:৫০-এর মধ্যে submit**
- Submit-এর পর: Railway → Settings → auto-deploy বন্ধ করো অথবা repo disconnect করো। Variables-এও আর হাত দেবে না (variable বদলালে redeploy হয়)
- **১০:০০–১০:০৫-এর মধ্যে repo public করো**
- ১৪ ডিসেম্বর রাত ১০টা পর্যন্ত Railway-তে credit আছে কিনা মাঝে মাঝে দেখে নিও
