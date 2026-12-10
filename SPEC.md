# NIGHT WATCH — Condensed Spec (source of truth for coding)

Distilled from docs/Night_Watch_Problem_Statement.pdf (PS) and docs/Night_Watch_Rule_Language.pdf (RL).
If anything here seems to conflict with the PDFs, the PDFs win — check the cited section.
Grading = exact field-by-field comparison. Do NOT add any behaviour the spec does not require.

---------------------------------------------------------------------------------------------------
## 0. Endpoints (PS §5)
- `GET /health` → 200 `{"status":"ok"}`
- `POST /decide` → one event JSON in, one JSON response out, synchronously. Every event type uses it.
- Any other path (UI etc.) is ignored by the grader. /decide must answer within 8 s ALWAYS (aim < 7 s).
- Reply statuses: 200 valid body | 400/409 `{"error":"CODE"}` | 422 `{"error":"COMPILATION_FAILED"}` (only SESSION_START / RULES_UPDATE). Anything else = all checks on that event fail. Never return 500 — catch everything.

## 1. Nights / sessions (PS §6)
- One `session_id` = one night; fully isolated state. Several nights run concurrently. Bursts ≈ 30 requests.
- seq = 1..N. seq 1 is always SESSION_START (sent alone; grader waits for its ACK). seq N is SESSION_END.
- `ts` strictly increases with seq. `received_at` has NO order and is never used by any rule/step.
- Timestamps: exactly `YYYY-MM-DDTHH:MM:SS+06:00` (whole seconds, Dhaka time). Unknown extra fields: ignore.

## 2. Ordering, gaps, duplicates (PS §6, §8.4)
- Process events strictly in seq order per session. If seq k arrives while k-1… are missing, HOLD THE HTTP REQUEST OPEN (async wait) until the missing seq arrives.
- Gap timeout = `config.gap_timeout_ms` (1500 ms). If the missing seq has not arrived within that time (measured from when a later event first had to wait for it), GIVE UP that seq (and any other missing seqs below the lowest waiting seq), advance, and process the waiting events in order.
- A given-up seq that arrives later (≥ 4 s later) → `409 {"error":"STALE_SEQ"}`.
- Duplicate (same seq already processed, same payload) → return EXACTLY the stored first response (same status + body), even if rules changed since. Compare payload ignoring `received_at`.
- Same seq already processed/waiting but DIFFERENT payload → `409 {"error":"PAYLOAD_MISMATCH"}`.
- A duplicate of a seq that is still waiting in the buffer (same payload) → await the same result.
- Stagger inside an out-of-order wave ≤ 100 ms. A 422 response IS stored and takes its seq turn; a 400 is NOT stored and does NOT take the turn (the grader may later send a valid event with that seq, or never → gap timeout handles it).

## 3. Validation → 400 (PS §7, §8.4). Each invalid test event has exactly ONE problem. Invalid event changes no state.
Check order: MALFORMED_JSON → (envelope) MISSING_FIELD/INVALID_FIELD → UNKNOWN_TYPE → type fields MISSING_FIELD/INVALID_FIELD → UNKNOWN_SESSION → UNKNOWN_ACCOUNT → (then dedupe/ordering → 409s).
- MALFORMED_JSON: body not valid JSON or not a JSON object.
- MISSING_FIELD: required field absent OR present as null. Exceptions: `memo` may be absent/null; `counterparty.first_seen` key is required but its value may be null.
- INVALID_FIELD: wrong JSON type or impossible value. Integers must be real ints (bool is NOT an int). `amount` must be int > 0. `seq` int ≥ 1. Bad timestamp format. Enums must match exactly:
  - rail ∈ {NPSB, BEFTN, RTGS, INTERNAL}; entry_mode ∈ {ONLINE, POS}; verdict ∈ {FRAUD, LEGIT}
  - customer.segment ∈ {STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL}
  - customer.age_band ∈ {18-25, 26-35, 36-45, 46-59, 60+}
  - success: bool. first_seen: `YYYY-MM-DD` string or null. ref_seq: int.
- UNKNOWN_TYPE: `type` not one of the 15 types below.
- UNKNOWN_SESSION: non-SESSION_START event for a session_id that never had SESSION_START.
- UNKNOWN_ACCOUNT: money event's `account_id` not in config.accounts, OR an INTERNAL transfer's `counterparty.account_id` not in config.accounts.

Envelope (every event): session_id (string), seq (int), type (string), ts (timestamp), received_at (timestamp).

Customer block (required on every type that has `customer`): id str, segment enum, age_band enum, account_age_days int, last_active_days int, avg_monthly_out int (can be 0), home_geo str.

| type | fields besides envelope |
|---|---|
| ANALYST_VERDICT | ref_seq, verdict |
| BENEFICIARY_ADD | customer, beneficiary{account_id, bank, name} |
| BILL_PAY | customer, account_id, amount, biller_category |
| CARD_TXN | customer, account_id, amount, card_id, merchant{id, category, country}, entry_mode |
| DEVICE_CHANGE | customer, old_device_id, new_device_id |
| LOGIN | customer, device_id, geo, success |
| MFS_CASHOUT | customer, account_id, amount, agent_id, geo, memo(optional) |
| PASSWORD_RESET | customer, device_id, method |
| REMITTANCE_IN | customer, account_id, amount, source_country |
| RULES_UPDATE | rules (ruleset object) |
| SALARY_CREDIT | customer, account_id, amount, source |
| SESSION_END | — |
| SESSION_START | config{night_start, night_end, hold_capacity_per_hour, gap_timeout_ms, accounts[{account_id, customer_id, balance}], rules} |
| SIM_SWAP | customer |
| TRANSFER | customer, account_id, amount, rail, device_id, geo, counterparty{account_id, bank, name, first_seen}, memo(optional) |

Rulesets from the grader are always well-formed — never validate ruleset contents.

## 4. Responses (PS §8)
```
{ "decision": "APPROVE"|"HOLD"|"DECLINE"|"ACK",
  "reason_codes": [...], "matched_rules": [...], "actions": [ {"type":"FREEZE","account_id":"A-…"} ],
  "balance_after": int,        // money events only (omit or null otherwise)
  "facts": {name: value},      // events that reached the rule engine
  "explanation": "string" }    // money events (not scored, but required)
```
- Non-money events (incl. SESSION_START, RULES_UPDATE, SESSION_END, LOGIN, SIM_SWAP, ANALYST_VERDICT…): exactly
  `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`
- reason_codes: from matched rules, or one system code. `["NONE"]` when nothing to report. Order matters.
- matched_rules: ids in evaluation order; `[]` if none matched or rules not evaluated.
- facts: for responses that reached the rule engine (money-OUT events at step 4): value of EVERY built-in fact and EVERY feature (`f.*`) that ANY ENABLED rule of the LIVE ruleset reads (all leaves of all enabled rules, matched or not). `null` for missing. Do NOT include `event.*` facts, facts of disabled rules, or unread features. Keyword-table-unknown names: null or omit. Steps 1–3 responses: `facts` may be `{}`.
- Enums exact upper-case.

## 5. Money & pipeline (PS §10)
Money-IN: SALARY_CREDIT, REMITTANCE_IN. Money-OUT: TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY.
Available balance = opening balance − approved debits − open reserved holds + credits.
Every valid NEW money event, in order (first step that answers ends it, except 5–7 always follow 4):
1. Money in → credit amount (even into a frozen account); APPROVE, ["NONE"], matched [], actions [], balance_after. No rules, no facts.
2. account_id frozen → DECLINE, ["ACCOUNT_FROZEN"], matched [], actions [].
3. available < amount → DECLINE, ["INSUFFICIENT_FUNDS"], matched [], actions [].
4. Rule engine (section 6) → decision, reasons, matched rules, facts.
5. If decision HOLD and this hour's hold capacity is used up → decision APPROVE, reason_codes ["HOLD_CAPACITY_EXCEEDED"], matched_rules unchanged.
   Capacity: at most `hold_capacity_per_hour` FINAL holds per Dhaka clock-hour of the event's `ts` (bucket = date+hour). Only final HOLDs consume capacity. Capacity never comes back within the hour.
6. If final decision DECLINE and ANY matched DECLINE rule has freeze=true → actions `[{"type":"FREEZE","account_id":<account_id>}]`, account frozen for rest of night (irreversible). Else actions [].
7. Apply money effect: APPROVE debits amount; HOLD reserves amount (lowers available); DECLINE nothing. Approved INTERNAL transfer immediately credits the receiving A- account; a HELD internal transfer credits it only on later LEGIT verdict. Set balance_after = available balance of account_id after this event. Store response under seq.
Frozen accounts: every later money-OUT from it declined at step 2.

ANALYST_VERDICT (ACK always) — ref_seq points to an earlier event:
- If stored decision for ref_seq was HOLD and hold still open: FRAUD → release (available += amount); LEGIT → capture (stays debited; if INTERNAL transfer, credit receiver now). Hold becomes closed.
- Otherwise no money effect (not a HOLD, already resolved, never processed, given up, still in future, not money).
- FRAUD verdict on a processed TRANSFER (any decision) → its counterparty.account_id becomes confirmed fraudster for the rest of the night. Repeats change nothing.

## 6. Rule language (RL §1)
Ruleset: `{version, default:{decision, reason}, rules:[{id, priority, enabled, text}]}`.
Compiled rule: `{id, when: condition, then:{decision, reason, freeze}, stop}`.
Condition: `{"fact","op","value"}` | `{"all":[...]}` (empty → true) | `{"any":[...]}` (empty → false) | `{"not": c}`. Max 5 nesting levels.
Live ruleset for an event = SESSION_START's or the latest RULES_UPDATE before it (in seq order).
Evaluation: enabled rules only, sorted by priority ASC, ties by id ascending code-point order. Evaluate each; if a rule matches, record it; if a matched rule has stop=true, evaluate no further rules. A non-matching stop rule has no effect. No match → default decision + [default reason].
Combining several matched rules (not fully specified in the PDFs — implement in ONE function `combine_matches()` so it is easy to change):
  decision = most severe of the matched rules' decisions (DECLINE > HOLD > APPROVE);
  reason_codes = matched rules' reasons in evaluation order, de-duplicated, dropping "NONE" if any other reason exists; ["NONE"] if empty.
  (With a single matched rule this is simply that rule's decision and [its reason].)

Operators (RL §1.4):
| op | value | true when |
|---|---|---|
| eq / neq | same JSON type as fact | equal / not equal; strings exact (case-sensitive, no trim) |
| gt gte lt lte | integer | numeric compare; fact must be a number |
| in / not_in | array | fact equals one / none of elements; elements of different type never equal; empty array: in false, not_in true |
| contains_any | array of strings | NFC-normalize + lower-case both sides; fact (string) contains any element as substring; empty array false; "" element matches any present string |
| is_missing | ignored | fact missing or null |
- For EVERY op except is_missing: leaf is FALSE if fact missing/null or wrong type (this includes neq and not_in). `not` around it then gives true — intended.
- Types strict: bool is not a number (`counterparty.is_new eq 1` never matches). Numbers may exceed 32 bits (Python int fine). Unknown op → false. Unknown fact → missing.

## 7. Facts (RL §1.5)
### 7.1 Event fields `event.<dotted.path>`
Any field of the current event by dotted path (event.amount, event.customer.segment, event.merchant.country…). Absent or null → missing. "" is present. No array indexing.
### 7.2 Built-in facts
| fact | value | applies to (else missing) |
|---|---|---|
| account.balance | available balance of account_id just BEFORE this event | money-out |
| txn.hour | Dhaka clock hour of ts, 0–23 | money-out |
| txn.geo_is_home | geo == customer.home_geo (exact) | money-out events carrying geo (TRANSFER, MFS_CASHOUT) |
| txn.amount_pct_of_monthly_avg | floor(amount*100 / max(1, avg_monthly_out)) | money-out |
| counterparty.is_new | first_seen is null | TRANSFER |
| counterparty.first_seen_days | calendar days (Dhaka) from first_seen date to ts date; missing if first_seen null | TRANSFER |
| counterparty.confirmed_fraud | payee account confirmed by an earlier FRAUD verdict | TRANSFER |
| counterparty.mins_since_beneficiary_add | floor minutes since this customer LAST added this payee as beneficiary (beneficiary.account_id == counterparty.account_id); missing if never | TRANSFER |

### 7.3 Features `f.*` (RL §1.6 + keyword table)
History = every valid, non-duplicate event already processed in this night, in seq order, whatever decision it got (incl. events before the RULES_UPDATE that introduced the rule). Lost/invalid/duplicate events are not in history. "Earlier" = in history.
- Key: a past event counts only if it has the same value at the key path as the current event. If the current event has no value at the key → feature MISSING. Past events without the key never count.
- Window "in the W minutes before this event (both ends included)": past ts ∈ [t−W, t] (t = current ts).
- "Minutes since": whole minutes rounded down, from the latest qualifying earlier event to this event.
- Distinct counts: "values of different types differ" (count distinct (type, value) pairs); skip events lacking the field.
- Sums/max: events without `amount` are skipped.
- Features are computed only for events that reach the rule engine (step 4). Never invent features: unknown names → missing.
OUT4 = {TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY}. "cur" = the current event also counts if it qualifies; otherwise it does not.

| feature | what | event types | key | window | cur? | filter | empty |
|---|---|---|---|---|---|---|---|
| f.agents_90m | distinct agent_id | MFS_CASHOUT | account_id | 90 | YES | | 0 |
| f.bills_20m | count | BILL_PAY | account_id | 20 | no | | 0 |
| f.card_30m | count | CARD_TXN | card_id | 30 | no | | 0 |
| f.card_cnt_5m | count | CARD_TXN | card_id | 5 | no | | 0 |
| f.card_count_10m | count | CARD_TXN | card_id | 10 | no | | 0 |
| f.card_max_120m | max amount | CARD_TXN | card_id | 120 | YES | | missing |
| f.card_max_30m | max amount | CARD_TXN | card_id | 30 | no | | missing |
| f.card_txn_15m | count | CARD_TXN | card_id | 15 | no | | 0 |
| f.cash_count_60m | count | MFS_CASHOUT | customer.id | 60 | no | | 0 |
| f.cash_max_45m | max amount | MFS_CASHOUT | account_id | 45 | no | | missing |
| f.cashouts_10m | count | MFS_CASHOUT | account_id | 10 | no | | 0 |
| f.cp_senders_30m | distinct account_id | TRANSFER | counterparty.account_id | 30 | YES | | 0 |
| f.cust_amt_60m | sum amount | TRANSFER, LOGIN | customer.id | 60 | no | | 0 |
| f.dev_big_60m | count | TRANSFER, MFS_CASHOUT | device_id | 60 | no | amount ≥ 10000 | 0 |
| f.dev_fail_30m | count | LOGIN | device_id | 30 | no | success == false | 0 |
| f.dev_people_60m | distinct customer.id | LOGIN, TRANSFER | device_id | 60 | no | | 0 |
| f.devices_60m | distinct device_id | LOGIN | customer.id | 60 | no | | 0 |
| f.failed_25m | count | LOGIN | customer.id | 25 | no | success == false | 0 |
| f.failed_logins_{20,30,45,60}m | count | LOGIN | customer.id | N | no | success == false | 0 |
| f.last_memo | memo of latest earlier | TRANSFER | account_id | none | no | | missing (also if that event has no memo) |
| f.last_out_memo | memo of latest earlier | TRANSFER, MFS_CASHOUT | account_id | none | no | | missing (same) |
| f.last_reset_method | method of latest earlier | PASSWORD_RESET | customer.id | none | no | | missing (same) |
| f.mins_since_device_change | minutes since latest | DEVICE_CHANGE | customer.id | none | no | | missing |
| f.mins_since_fail | minutes since latest | LOGIN | customer.id | none | no | success == false | missing |
| f.mins_since_login | minutes since latest | LOGIN | customer.id | none | no | success == true | missing |
| f.mins_since_out | minutes since latest | OUT4 | account_id | none | no | | missing |
| f.mins_since_reset | minutes since latest | PASSWORD_RESET | customer.id | none | no | | missing |
| f.mins_since_sim_swap | minutes since latest | SIM_SWAP | customer.id | none | no | | missing |
| f.new_device | new_device_id of latest earlier | DEVICE_CHANGE | customer.id | none | no | | missing (same) |
| f.out_cnt_60m | count | OUT4 | account_id | 60 | no | | 0 |
| f.out_count_{10,15,20,25,30}m | count | OUT4 | account_id | N | no | | 0 |
| f.out_new_sum_90m | sum amount | TRANSFER | account_id | 90 | no | counterparty.first_seen missing or null | 0 |
| f.out_sum_30m_inc | sum amount | OUT4 | account_id | 30 | YES | | 0 |
| f.out_sum_{15,30,60,90}m | sum amount | OUT4 | account_id | N | no | | 0 |
| f.payers_60m | distinct account_id | TRANSFER | counterparty.account_id | 60 | no | | 0 |
| f.senders_15m | distinct account_id | TRANSFER | counterparty.account_id | 15 | YES | | 0 |
| f.senders_to_cp_60m | distinct account_id | TRANSFER | counterparty.account_id | 60 | YES | | 0 |
| f.small_card_10m | count | CARD_TXN | card_id | 10 | no | amount ≤ 100 | 0 |
| f.tr_max_60m | max amount | TRANSFER | account_id | 60 | no | | missing |
Windows not listed (e.g. f.out_count_45m, f.failed_logins_10m) do NOT exist → missing.
Key paths: account_id = event.account_id; customer.id = event.customer.id; card_id = event.card_id; device_id = event.device_id; counterparty.account_id = event.counterparty.account_id.

## 8. How the desk speaks (RL §1.7) — compiler contract
- Never code names. Each meaning maps to exactly one keyword. Outgoing payments always listed with their four kinds (transfers, MFS cash-outs, card payments, bill payments).
- Numbers: digits exactly as in rule (50000, 60, -5); "Taka"/"minutes" may follow. Never spelled out/rounded/abbreviated.
- Open text values (memo words, names, places, categories, methods) in double quotes, exact case/spacing/Bangla.
- Enums in plain words fitting exactly one value: "sent by RTGS" → event.rail eq "RTGS"; "elderly customers" → segment "ELDERLY"; "aged 60 or more" → age_band "60+".
- Types: true/false/null; a differing type is named: "the number 1" → 1 (int), "the string \"7000\"" → "7000".
- Boundaries: "X or more"/"at least X" → gte; "X or less"/"no more than X" → lte; "more than X" → gt; "less than X" → lt.
- neq: "is not equal to"/"is something other than". not: "it is not the case that …" (over the whole group). is_missing: "is missing or null".
- Lists: "is one of" → in; "is none of" → not_in (also 1-element lists); "contains any of these, ignoring case: …" → contains_any. Empty: "one of an empty list of values, which is never true" → in []; "all of an empty list of conditions are met, which is always true" → all [].
- Grouping: "both … and …", "either … or …", "all of these: …", "any one of these: …", spoken lists ("three things: …").
- Outcome words: decision "approve it" / "hold it (for the analysts)" / "decline it"; reason "as an account takeover" ACCOUNT_TAKEOVER, "as mule activity" MULE_ACTIVITY, "as a social engineering scam" SOCIAL_ENGINEERING_SCAM, "as card testing" CARD_TESTING, "as a dormant reactivation" DORMANT_REACTIVATION, "with no fraud reason" NONE; freeze: "freeze the account" (absent → false); stop: "don't check any further rules" → true, "keep checking the rest" → false (always said).
- Rules may deliberately mention something NOT in the keyword table (a risk score, an undefined window) → that leaf uses a fact name that is unknown → always missing. Keep the leaf (e.g. fact "unknown.risk_score"); do not drop it.
- 422 (RL §1.8): if compilation fails → 422 COMPILATION_FAILED, the event takes its seq turn and duplicates get the same 422. Failed SESSION_START → session exists (config, accounts) with NO rules → every engine event gets the default. Failed RULES_UPDATE → previous ruleset stays. Compiling counts toward the 8 s limit.

Night 0 reference compilation (RL §1.7) — R-2:
```json
[{"id":"R-ATO-02","when":{"all":[{"fact":"f.mins_since_sim_swap","op":"lte","value":60},
  {"fact":"counterparty.is_new","op":"eq","value":true},
  {"any":[{"fact":"event.amount","op":"gte","value":50000},{"fact":"f.out_count_10m","op":"gte","value":1}]}]},
  "then":{"decision":"DECLINE","reason":"ACCOUNT_TAKEOVER","freeze":true},"stop":true},
 {"id":"R-ATO-03","when":{"all":[{"fact":"f.failed_logins_45m","op":"gte","value":2},
  {"fact":"f.mins_since_sim_swap","op":"lte","value":60}]},
  "then":{"decision":"HOLD","reason":"ACCOUNT_TAKEOVER","freeze":false},"stop":false}]
```
"The customer's SIM was swapped 60 minutes ago or less" → f.mins_since_sim_swap lte 60.
"failed to log in 2 or more times in the 45 minutes before this event" → f.failed_logins_45m gte 2.

## 9. Scoring (PS §11) — what matters
Facts & features 18, Rule engine 14, Concurrency 12, Out-of-order 12, Consequences (Taka) 12, Ledger 10, Idempotency 9, Validation 7, Isolation 6.
Each response field is a check. Graded against your own night (one mistake not re-counted). Taka score: apply the official rules EXACTLY = full marks; never add own fraud checks.

## 10. Reliability (PS §12)
Service up continuously until 12 Dec 22:00 (keep until 14 Dec 22:00 to be safe). /health 200 within 90 s. Per-request 8 s including held-back events. Single process (in-memory state). Submissions lock 10 Dec 22:00: no commits/redeploys after.
