"""The allowed keyword list (SPEC §7, RL §2) with a one-line meaning each.

Used by the LLM prompt (keyword table) and by the verifier (allowed facts, windows).
Feature meanings are generated from app.features.FEATURES so they never drift from the engine.
"""
from __future__ import annotations

import re

from app.features import BUILTINS, FEATURES, OUT4

ENUMS: dict[str, list[str]] = {
    "event.type": ["LOGIN", "DEVICE_CHANGE", "SIM_SWAP", "PASSWORD_RESET", "BENEFICIARY_ADD", "TRANSFER",
                   "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT", "REMITTANCE_IN", "ANALYST_VERDICT",
                   "SESSION_START", "RULES_UPDATE", "SESSION_END"],
    "event.rail": ["NPSB", "BEFTN", "RTGS", "INTERNAL"],
    "event.entry_mode": ["ONLINE", "POS"],
    "event.verdict": ["FRAUD", "LEGIT"],
    "event.customer.segment": ["STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"],
    "event.customer.age_band": ["18-25", "26-35", "36-45", "46-59", "60+"],
}

# JSON type each fact holds: "int" | "str" | "bool" | "date" (str or null).
EVENT_FIELDS: dict[str, tuple[str, str]] = {
    "event.type": ("str", "The event type: LOGIN (login), DEVICE_CHANGE (device change), SIM_SWAP (SIM swap), "
                          "PASSWORD_RESET (password reset), BENEFICIARY_ADD (beneficiary add), TRANSFER (transfer), "
                          "MFS_CASHOUT (MFS cash-out), CARD_TXN (card payment), BILL_PAY (bill payment), "
                          "SALARY_CREDIT (salary credit), REMITTANCE_IN (incoming remittance), "
                          "ANALYST_VERDICT (analyst verdict)."),
    "event.amount": ("int", "The amount in whole Taka (money events)."),
    "event.account_id": ("str", "The customer's own account at the bank (money events)."),
    "event.customer.id": ("str", "The customer."),
    "event.customer.segment": ("str", "The customer's segment: STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY "
                                      "or GENERAL."),
    "event.customer.age_band": ("str", "The customer's age band: 18-25, 26-35, 36-45, 46-59 or 60+ "
                                       "(\"aged 60 or more\" is \"60+\")."),
    "event.customer.account_age_days": ("int", "Days since the customer's account was opened."),
    "event.customer.last_active_days": ("int", "Days since the customer was last active before tonight."),
    "event.customer.avg_monthly_out": ("int", "The customer's average monthly outgoing amount in Taka."),
    "event.customer.home_geo": ("str", "The customer's usual city or district (a place name)."),
    "event.geo": ("str", "Where this event was made (transfer, MFS cash-out, login)."),
    "event.device_id": ("str", "The device used (transfer, login, password reset)."),
    "event.rail": ("str", "The transfer rail: NPSB, BEFTN, RTGS or INTERNAL."),
    "event.memo": ("str", "Free text the customer wrote on a transfer or MFS cash-out; may be absent or null."),
    "event.counterparty.account_id": ("str", "The payee's account (transfer)."),
    "event.counterparty.bank": ("str", "The payee's bank (transfer)."),
    "event.counterparty.name": ("str", "The payee's name (transfer)."),
    "event.counterparty.first_seen": ("date", "The date this customer first paid this payee, or null if never "
                                              "(transfer)."),
    "event.agent_id": ("str", "The MFS agent who paid the cash out."),
    "event.card_id": ("str", "The card used (card payment)."),
    "event.merchant.id": ("str", "The merchant (card payment)."),
    "event.merchant.category": ("str", "What the merchant sells, e.g. GROCERY (card payment)."),
    "event.merchant.country": ("str", "The merchant's country, e.g. BD (card payment)."),
    "event.entry_mode": ("str", "How the card was used: ONLINE or POS (point of sale)."),
    "event.biller_category": ("str", "What kind of bill, e.g. ELECTRICITY (bill payment)."),
    "event.source": ("str", "Who paid the salary (salary credit)."),
    "event.source_country": ("str", "Where the remittance came from (incoming remittance)."),
    "event.success": ("bool", "Whether the login worked (login)."),
    "event.old_device_id": ("str", "The device before the change (device change)."),
    "event.new_device_id": ("str", "The device after the change (device change)."),
    "event.method": ("str", "How the password was reset, e.g. SMS_OTP or CALL_CENTER (password reset)."),
    "event.beneficiary.account_id": ("str", "The account saved as a payee (beneficiary add)."),
    "event.beneficiary.bank": ("str", "The saved payee's bank (beneficiary add)."),
    "event.beneficiary.name": ("str", "The saved payee's name (beneficiary add)."),
    "event.ref_seq": ("int", "The seq of the earlier event the verdict is about (analyst verdict)."),
    "event.verdict": ("str", "FRAUD or LEGIT (analyst verdict)."),
}

BUILTIN_FACTS: dict[str, tuple[str, str]] = {
    "account.balance": ("int", "What the customer could still spend from the account just before this event "
                               "(available balance). Money-out events only."),
    "txn.hour": ("int", "The hour a clock in Dhaka showed when the event happened, 0-23. Money-out events only."),
    "txn.geo_is_home": ("bool", "Whether the event's place (geo) is exactly the customer's home city/district. "
                                "Money-out events that carry a geo (transfer, MFS cash-out)."),
    "txn.amount_pct_of_monthly_avg": ("int", "The amount as a whole percentage of the customer's average monthly "
                                             "outgoing amount: floor(amount x 100 / max(1, avg_monthly_out)). "
                                             "Money-out events only."),
    "counterparty.is_new": ("bool", "Whether this is a transfer to a payee this customer has never paid before "
                                    "(first_seen is null). Transfers only."),
    "counterparty.first_seen_days": ("int", "How many days ago (Dhaka calendar) the customer first paid this payee. "
                                            "Missing if never paid. Transfers only."),
    "counterparty.confirmed_fraud": ("bool", "Whether the bank's analysts have confirmed this payee as a fraudster "
                                             "(a FRAUD verdict on an earlier transfer to it). Transfers only."),
    "counterparty.mins_since_beneficiary_add": ("int", "Full minutes since this customer last added this payee as a "
                                                       "beneficiary (saved payee). Missing if never. Transfers only."),
}
assert set(BUILTIN_FACTS) == set(BUILTINS)

# Extra filter of each filtered feature, as a tag (parser) and in words (meaning).
FEATURE_FILTERS: dict[str, tuple[str, str]] = {
    "f.dev_big_60m": ("big10000", "whose amount is at least 10000"),
    "f.dev_fail_30m": ("failed", "that failed (success false)"),
    "f.failed_25m": ("failed", "that failed (success false)"),
    "f.mins_since_fail": ("failed", "that failed (success false)"),
    "f.mins_since_login": ("success", "that worked (success true)"),
    "f.out_new_sum_90m": ("newpayee", "to a payee never paid before (first_seen missing or null)"),
    "f.small_card_10m": ("small100", "whose amount is at most 100"),
}
for _n in (20, 30, 45, 60):
    FEATURE_FILTERS[f"f.failed_logins_{_n}m"] = FEATURE_FILTERS["f.failed_25m"]

# Numbers that are part of a feature's own definition (may be said in the text without being a value).
INTRINSIC_NUMBERS: dict[str, set[int]] = {"f.dev_big_60m": {10000}, "f.small_card_10m": {100}}

TYPE_WORDS = {
    "LOGIN": "logins", "DEVICE_CHANGE": "device changes", "SIM_SWAP": "SIM swaps",
    "PASSWORD_RESET": "password resets", "TRANSFER": "transfers", "MFS_CASHOUT": "MFS cash-outs",
    "CARD_TXN": "card payments", "BILL_PAY": "bill payments",
}
_TYPE_ORDER = ["TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "LOGIN", "DEVICE_CHANGE", "SIM_SWAP",
               "PASSWORD_RESET"]
KEY_WORDS = {"account_id": "the same account (account_id)", "customer.id": "the same customer (customer.id)",
             "card_id": "the same card (card_id)", "device_id": "the same device (device_id)",
             "counterparty.account_id": "the same payee account (counterparty.account_id)"}


def _types_words(types) -> str:
    if set(types) == set(OUT4):
        return "outgoing payments (OUT4)"
    names = [TYPE_WORDS[t] for t in _TYPE_ORDER if t in types]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


_SHORT_KEY = {"account_id": "same account", "customer.id": "same customer", "card_id": "same card",
              "device_id": "same device", "counterparty.account_id": "same payee account"}


def _feature_meaning(name: str) -> str:
    """Compact meaning; windows are 'in the N minutes before this event, both ends included'."""
    s = FEATURES[name]
    flt = FEATURE_FILTERS.get(name)
    among = f"earlier {_types_words(s.types)} of the {_SHORT_KEY[s.key]}" + (f" {flt[1]}" if flt else "")
    win = f", last {s.window} min" if s.window else ""
    cur = "; current event also counts" if s.cur else ("; current not counted" if s.window else "")
    if s.agg == "count":
        return f"Number of {among}{win}{cur}. 0 if none."
    if s.agg == "sum":
        return f"Sum of amount over {among}{win}{cur}. 0 if none."
    if s.agg == "max":
        return f"Largest amount among {among}{win}{cur}. Missing if none."
    if s.agg == "distinct":
        return f"Number of different {s.field} among {among}{win}{cur}. 0 if none."
    if s.agg == "latest":
        return f"The {s.field} of the latest {among}. Missing if none/absent."
    return f"Whole minutes (rounded down) since the latest {among}. Missing if none."


FEATURE_TYPES = {n: ("str" if FEATURES[n].agg == "latest" else "int") for n in FEATURES}
FEATURE_MEANINGS: dict[str, str] = {n: _feature_meaning(n) for n in sorted(FEATURES)}

FACT_TYPES: dict[str, str] = {**{k: v[0] for k, v in EVENT_FIELDS.items()},
                              **{k: v[0] for k, v in BUILTIN_FACTS.items()}, **FEATURE_TYPES}
MEANINGS: dict[str, str] = {**{k: v[1] for k, v in EVENT_FIELDS.items()},
                            **{k: v[1] for k, v in BUILTIN_FACTS.items()}, **FEATURE_MEANINGS}
ALLOWED: frozenset = frozenset(MEANINGS)

OPS = ("eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing")
DECISIONS = ("APPROVE", "HOLD", "DECLINE")
REASONS = ("ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE")

_UNKNOWN_RE = re.compile(r"^unknown\.[a-z0-9_]+$")
_WINDOW_RE = re.compile(r"_(\d+)m(?:_|$)")


def is_unknown(name) -> bool:
    return isinstance(name, str) and bool(_UNKNOWN_RE.match(name))


def is_allowed(name) -> bool:
    return isinstance(name, str) and (name in ALLOWED or is_unknown(name))


def window_of(name: str) -> int | None:
    """Window in minutes encoded in a feature (or unknown.*) name, e.g. f.out_count_10m -> 10."""
    if not isinstance(name, str) or not (name.startswith("f.") or name.startswith("unknown.")):
        return None
    m = _WINDOW_RE.search(name)
    return int(m.group(1)) if m else None


def keyword_table_text() -> str:
    """The keyword table as plain lines: `keyword (type): meaning`."""
    lines = ["Event fields (read from the current event; missing if the event does not have it):"]
    lines += [f"- {k} ({v[0]}): {v[1]}" for k, v in EVENT_FIELDS.items()]
    lines.append("Built-in facts:")
    lines += [f"- {k} ({v[0]}): {v[1]}" for k, v in BUILTIN_FACTS.items()]
    lines.append("Features (\"last N min\" = in the N minutes before this event, both ends included; \"outgoing "
                 "payments (OUT4)\" = transfers, MFS cash-outs, card payments or bill payments; only these names and "
                 "windows exist, any other window does NOT exist):")
    lines += [f"- {k} ({FEATURE_TYPES[k]}): {FEATURE_MEANINGS[k]}" for k in sorted(FEATURES)]
    return "\n".join(lines)
