# AUDIT — SPEC.md requirements → code → tests

Audited 2026-12-10. Status: ✅ = implemented and covered by a passing test or check.

| § | Requirement | Code (file:function) | Test(s) | Status |
|---|---|---|---|---|
| 0 | `GET /health` → 200 `{"status":"ok"}` | app/main.py:health | test_core::test_health | ✅ |
| 0 | `POST /decide`, sync, one event in / one response out | app/main.py:decide, decide_event | test_core (all), replay night0 7/7 | ✅ |
| 0 | Answer < 8 s always; never 500 | app/main.py:decide_budget, timeout_response, _any_error; engine.py:fallback_response | test_time_guard::test_global_guard_answers_even_if_processing_hangs, test_slow_llm_respects_compile_deadline_and_7_5s; test_core::test_money_placeholder_never_500 | ✅ |
| 1 | One session = one night, isolated state | app/session.py:get_or_create, Session | test_core::test_sessions_isolated | ✅ |
| 1 | Concurrent nights, bursts ≈ 30 | app/session.py:Session.submit (per-session lock) | test_core::test_30_concurrent_requests, test_concurrent_sessions_bursts | ✅ |
| 1 | Timestamp format, ignore unknown fields | app/validate.py:is_ts, validate_static | test_core::test_invalid_field | ✅ |
| 2 | Strict seq order, hold request open for missing seq | app/session.py:submit, _drain_locked | test_core::test_out_of_order_4_before_3 | ✅ |
| 2 | Gap timeout (gap_timeout_ms) → give up, advance | app/session.py:_update_gap_timer, _gap_fire | test_core::test_gap_timeout_then_stale_seq, test_gap_two_missing, test_gap_filled_before_timeout | ✅ |
| 2 | Late given-up seq → 409 STALE_SEQ | app/session.py:submit | test_core::test_gap_timeout_then_stale_seq | ✅ |
| 2 | Duplicate → exact stored response (ignore received_at) | app/session.py:payload_key, submit | test_core::test_duplicate_returns_stored_response | ✅ |
| 2 | Different payload → 409 PAYLOAD_MISMATCH; waiting dup awaits same result | app/session.py:submit | test_core::test_payload_mismatch, test_waiting_duplicate_and_mismatch | ✅ |
| 2 | 422 stored and takes turn; 400 not stored | app/session.py:submit; main.py:decide_event | test_core::test_invalid_event_does_not_take_turn; test_engine::test_rules_update_and_compilation_failures | ✅ |
| 3 | Check order MALFORMED → envelope → UNKNOWN_TYPE → type fields → UNKNOWN_SESSION → UNKNOWN_ACCOUNT | app/validate.py:parse_body, validate_static, _check_fields, check_session | test_core::test_malformed_json, test_missing_field, test_invalid_field, test_unknown_type, test_unknown_session, test_unknown_account | ✅ |
| 3 | null = missing (memo / first_seen exceptions); bool ≠ int; enums exact | app/validate.py:is_int, enum, first_seen_ok | test_core::test_missing_field, test_invalid_field, test_negative_ints_are_not_invalid | ✅ |
| 3 | Invalid event changes no state | app/validate.py (before session); engine.py:apply_changes | test_core::test_invalid_event_does_not_take_turn; test_transactional::test_error_before_apply_changes_nothing | ✅ |
| 4 | ACK body for non-money events | app/engine.py:ack_body | test_engine::test_night0_exact_bodies | ✅ |
| 4 | Money body: decision, reasons, matched, actions, balance_after, facts, explanation | app/engine.py:money_body, explain_rules | test_engine::test_explanation_shape, test_night0_exact_bodies | ✅ |
| 4 | facts = every built-in + f.* read by enabled live rules, null for missing | app/engine.py:fact_names, run_rules; evaluator.py:collect_facts | test_engine::test_disabled_rules_ignored_and_facts_set; test_evaluator::test_collect_facts | ✅ |
| 5 | Step 1 money-in credits (even frozen) | app/engine.py:process_money | test_engine::test_money_in_credits_without_rules, test_freeze_then_decline_and_money_in_still_credits | ✅ |
| 5 | Step 2 frozen → ACCOUNT_FROZEN; step 3 → INSUFFICIENT_FUNDS | app/engine.py:process_money | test_engine::test_freeze_then_decline_and_money_in_still_credits, test_insufficient_funds_and_exact_balance | ✅ |
| 5 | Step 5 hold capacity per Dhaka clock-hour | app/engine.py:Night.hold_slot_free, plan_rules_step | test_engine::test_hold_capacity_per_dhaka_hour_rolls_over, test_default_hold_uses_capacity_and_zero_capacity | ✅ |
| 5 | Step 6 freeze on final DECLINE with freeze rule | app/engine.py:plan_rules_step | test_engine::test_no_freeze_without_freeze_flag_or_when_final_not_decline | ✅ |
| 5 | Step 7 ledger: debit / reserve / internal credit | app/engine.py:apply_changes, _internal_receiver | test_engine::test_approve_debits_and_internal_credit, test_hold_reserves_and_counts_against_funds | ✅ |
| 5 | ANALYST_VERDICT: FRAUD release, LEGIT capture, once; no effect otherwise | app/engine.py:apply_verdict | test_engine::test_verdict_fraud_releases_once, test_verdict_legit_captures, test_verdict_on_held_internal_transfer, test_verdict_without_open_hold_has_no_money_effect, test_verdict_on_future_seq | ✅ |
| 5 | FRAUD verdict on TRANSFER → payee confirmed fraudster | app/engine.py:apply_verdict | test_engine::test_fraud_verdict_marks_transfer_payee | ✅ |
| 6 | Live ruleset = SESSION_START or latest RULES_UPDATE | app/engine.py:_ruleset, process_event | test_engine::test_rules_update_and_compilation_failures | ✅ |
| 6 | Enabled only; priority ASC, id code-point; stop semantics | app/engine.py:enabled_rules, _priority_key, run_rules | test_engine::test_priority_then_id_code_point_order_and_combination, test_stop_semantics | ✅ |
| 6 | combine_matches() in one function; default when none | app/engine.py:combine_matches | test_engine::test_combine_matches_policy, test_default_outcome_when_no_rules_match | ✅ |
| 6 | Operators, missing/null false, strict types, unknown op false | app/evaluator.py:eval_leaf, evaluate, strict_eq, _contains_any | test_evaluator::test_operators, test_missing_and_null_are_false_for_every_op, test_is_missing, test_groups | ✅ |
| 7.1 | `event.<dotted.path>` | app/features.py:get_path, resolve | test_features::test_get_path, test_resolver_event_unknown_and_features | ✅ |
| 7.2 | Built-in facts (balance, hour, geo, pct, counterparty.*) | app/features.py:_balance, _hour, _geo_is_home, _pct_of_monthly, _cp_* | test_features::test_builtins_on_transfer, test_builtin_edge_values, test_builtins_apply_only_to_listed_types, test_txn_hour_midnight_dhaka, test_mins_since_beneficiary_add | ✅ |
| 7.3 | All f.* features, table-driven; windows, keys, cur, filters, distinct-by-type | app/features.py:compute_feature (FEATURES table) | test_features::test_exact_feature_set, test_window_edges_and_current, test_unwindowed_empty_and_key_missing, test_current_inclusion_only_where_listed, test_distinct_by_type, test_login_filters, test_sum_skips_events_without_amount_and_new_payee_filter, test_amount_filter_boundaries, test_last_memo_uses_latest_event_only | ✅ |
| 7.3 | History = every valid non-duplicate processed event | app/engine.py:Night.record | test_engine::test_history_holds_every_processed_event; test_features::test_history_records_are_private_copies | ✅ |
| 8 | English → rules: parser first, LLM fallback, verifier, cache | app/compiler/__init__.py:compile_ruleset, _compile_text, parser_confident; parser.py:parse_rule; llm.py:compile_when; verifier.py:verify; cache.py:CompileCache | test_compiler*, test_compiler_paraphrases, test_compiler_verifier, test_compiler_llm, test_compiler_cache, test_compile_order | ✅ |
| 8 | Outcome words, freeze, stop | app/compiler/outcome.py:extract | test_compiler_outcome | ✅ |
| 8 | Unknown keyword → kept leaf, always missing | app/compiler/keywords.py:is_unknown, is_allowed | test_compiler_keywords | ✅ |
| 8 | 422 COMPILATION_FAILED; failed START = no rules; failed UPDATE keeps old | app/engine.py:process_event; compiler:empty_ruleset | test_engine::test_rules_update_and_compilation_failures | ✅ |
| 8 | Night 0 reference compilation | app/compiler | test_compiler_fixture; replay night0 7/7 | ✅ |
| 9 | Exact field-by-field correctness | whole pipeline | replay night0 7/7; gen_nights --local 0 mismatches (GEN-1..4) | ✅ |
| 10 | Single process, in-memory, `--workers 1`, `$PORT` | Procfile, railway.json | manual check | ✅ |
| 10 | /health healthcheck | railway.json healthcheckPath | manual check | ✅ |

## Checks run
- `pytest -q` → 229 passed, 1 skipped.
- `python scripts/replay.py --local tests/fixtures/night0.json` → 7/7 PASS.
- `python scripts/gen_nights.py --local` → 0 mismatches (R-BAD compile failure is the intended 422 case).

## Hygiene
- `.env` is in `.gitignore` and not tracked.
- `git log -p --all` for `AIza`, `AQ.`, `gsk_`: only the placeholder `"AIza..."` / `"gsk_..."` example line in PROMPTS.md. No real keys.
- README lists AI tools used (Claude Code; Gemini + Groq as runtime fallback compiler) and open-source credits.

## Gaps found
None. No code changes were needed.
