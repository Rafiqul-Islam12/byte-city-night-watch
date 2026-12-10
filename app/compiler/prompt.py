"""System prompt for the LLM compiler: SPEC §6 operators + §7 keyword table + §8 conventions verbatim
+ the Night 0 example pair + worked examples. Output schema: {"when": condition}."""
from __future__ import annotations

import json

from app.compiler import keywords as kw
from app.compiler.fixtures import FIXTURES, NIGHT0_R2_ATO02, NIGHT0_R2_ATO03

OPERATORS = """\
Condition: {"fact","op","value"} | {"all":[...]} (empty -> true) | {"any":[...]} (empty -> false) | {"not": c}. Max 5 nesting levels.
| op | value | true when |
|---|---|---|
| eq / neq | same JSON type as fact | equal / not equal; strings exact (case-sensitive, no trim) |
| gt gte lt lte | integer | numeric compare; fact must be a number |
| in / not_in | array | fact equals one / none of elements; elements of different type never equal; empty array: in false, not_in true |
| contains_any | array of strings | NFC-normalize + lower-case both sides; fact (string) contains any element as substring; empty array false |
| is_missing | ignored | fact missing or null |
- For EVERY op except is_missing: leaf is FALSE if fact missing/null or wrong type (this includes neq and not_in). `not` around it then gives true - intended.
- Types strict: bool is not a number (`counterparty.is_new eq 1` never matches). Unknown op -> false. Unknown fact -> missing."""

CONVENTIONS = """\
- Never code names. Each meaning maps to exactly one keyword. Outgoing payments always listed with their four kinds (transfers, MFS cash-outs, card payments, bill payments).
- Numbers: digits exactly as in rule (50000, 60, -5); "Taka"/"minutes" may follow. Never spelled out/rounded/abbreviated.
- Open text values (memo words, names, places, categories, methods) in double quotes, exact case/spacing/Bangla.
- Enums in plain words fitting exactly one value: "sent by RTGS" -> event.rail eq "RTGS"; "elderly customers" -> segment "ELDERLY"; "aged 60 or more" -> age_band "60+".
- Types: true/false/null; a differing type is named: "the number 1" -> 1 (int), "the string \\"7000\\"" -> "7000".
- Boundaries: "X or more"/"at least X" -> gte; "X or less"/"no more than X" -> lte; "more than X" -> gt; "less than X" -> lt.
- neq: "is not equal to"/"is something other than". not: "it is not the case that ..." (over the whole group). is_missing: "is missing or null".
- Lists: "is one of" -> in; "is none of" -> not_in (also 1-element lists); "contains any of these, ignoring case: ..." -> contains_any. Empty: "one of an empty list of values, which is never true" -> in []; "all of an empty list of conditions are met, which is always true" -> all [].
- Grouping: "both ... and ...", "either ... or ...", "all of these: ...", "any one of these: ...", spoken lists ("three things: ...").
- Outcome words: decision "approve it" / "hold it (for the analysts)" / "decline it"; reason "as an account takeover" ACCOUNT_TAKEOVER, "as mule activity" MULE_ACTIVITY, "as a social engineering scam" SOCIAL_ENGINEERING_SCAM, "as card testing" CARD_TESTING, "as a dormant reactivation" DORMANT_REACTIVATION, "with no fraud reason" NONE; freeze: "freeze the account" (absent -> false); stop: "don't check any further rules" -> true, "keep checking the rest" -> false (always said).
- Rules may deliberately mention something NOT in the keyword table (a risk score, an undefined window) -> that leaf uses a fact name that is unknown -> always missing. Keep the leaf (e.g. fact "unknown.risk_score"); do not drop it."""

EXAMPLES: list[tuple[str, dict]] = [
    (NIGHT0_R2_ATO02, FIXTURES[NIGHT0_R2_ATO02]["when"]),
    (NIGHT0_R2_ATO03, FIXTURES[NIGHT0_R2_ATO03]["when"]),
    ("Approve it with no fraud reason and keep checking the rest when it is not the case that both the customer's "
     "segment is students and the card was used online.",
     {"not": {"all": [{"fact": "event.customer.segment", "op": "eq", "value": "STUDENT"},
                      {"fact": "event.entry_mode", "op": "eq", "value": "ONLINE"}]}}),
    ("If the payee's bank is none of these: \"Sonali Bank\", and the memo contains any of these, ignoring case: "
     "\"Prize\", \"জরুরি টাকা\", \"otp \", hold it for the analysts as a social engineering scam and keep checking "
     "the rest.",
     {"all": [{"fact": "event.counterparty.bank", "op": "not_in", "value": ["Sonali Bank"]},
              {"fact": "event.memo", "op": "contains_any", "value": ["Prize", "জরুরি টাকা", "otp "]}]}),
    ("If the payee's name is the number 0 or the biller category is the string \"12\", decline it as mule activity "
     "and don't check any further rules.",
     {"any": [{"fact": "event.counterparty.name", "op": "eq", "value": 0},
              {"fact": "event.biller_category", "op": "eq", "value": "12"}]}),
    ("If either the rail is one of an empty list of values, which is never true, or all of an empty list of "
     "conditions are met, which is always true, hold it with no fraud reason and keep checking the rest.",
     {"any": [{"fact": "event.rail", "op": "in", "value": []}, {"all": []}]}),
    ("Decline it as mule activity, freeze the account and don't check any further rules when all of these: the "
     "customer was last active 200 days or more before tonight; the transfer is sent by NPSB; either the account "
     "made 3 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 15 minutes "
     "before this one or the total amount of the account's outgoing payments (transfers, MFS cash-outs, card "
     "payments or bill payments) in the 30 minutes before this event, this one included, is more than 90000 Taka.",
     {"all": [{"fact": "event.customer.last_active_days", "op": "gte", "value": 200},
              {"fact": "event.rail", "op": "eq", "value": "NPSB"},
              {"any": [{"fact": "f.out_count_15m", "op": "gte", "value": 3},
                       {"fact": "f.out_sum_30m_inc", "op": "gt", "value": 90000}]}]}),
    ("If either the device's fraud score is 70 or more or the customer failed to log in 3 or more times in the 10 minutes "
     "before this event, hold it as an account takeover and keep checking the rest.",
     {"any": [{"fact": "unknown.device_fraud_score", "op": "gte", "value": 70},
              {"fact": "unknown.failed_logins_10m", "op": "gte", "value": 3}]}),
]


def system_prompt() -> str:
    ex = "\n\n".join(f"Text: {t}\nAnswer: {json.dumps({'when': w}, ensure_ascii=False)}" for t, w in EXAMPLES)
    return f"""You compile one fraud rule written in English into a JSON condition for a bank's rule engine.

Return ONLY a JSON object {{"when": <condition>}}. The outcome words (approve/hold/decline, the reason, freeze, \
stop) are handled elsewhere: do not encode them. Every part of the condition the text says must appear, nothing else.
Use only fact names from the keyword table. For anything the table does not define (a score, a window that is not \
listed, ...) use "unknown.<snake_case_name>" and keep the leaf; for an undefined window put the window in the name \
(e.g. unknown.out_count_45m). Copy quoted values exactly (case, spaces, Bangla). Integers are JSON integers.

# Operators
{OPERATORS}

# Keyword table (fact names with their meaning)
{kw.keyword_table_text()}

# How the desk speaks (conventions)
{CONVENTIONS}

# Examples
{ex}"""


def user_prompt(text: str) -> str:
    return f'Text: {text}\nAnswer with the JSON object {{"when": ...}} only.'


def retry_prompt(errors: list[str]) -> str:
    return ("Your answer was rejected by the checker:\n- " + "\n- ".join(errors[:8]) +
            '\nFix it and answer with the corrected JSON object {"when": ...} only.')
