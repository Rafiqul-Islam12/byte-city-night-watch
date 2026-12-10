"""400 validation per SPEC §3.

Order: MALFORMED_JSON -> envelope MISSING/INVALID -> UNKNOWN_TYPE -> type fields MISSING/INVALID
-> UNKNOWN_SESSION -> UNKNOWN_ACCOUNT. Session-dependent checks live in check_session().
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}
SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY = MONEY_IN | MONEY_OUT


class ValidationError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------- primitive checkers: return True if valid ----------
def is_int(v) -> bool:
    return type(v) is int


def is_str(v) -> bool:
    return isinstance(v, str)


def is_bool(v) -> bool:
    return type(v) is bool


def is_ts(v) -> bool:
    if not isinstance(v, str) or not TS_RE.match(v):
        return False
    try:
        datetime.strptime(v[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return False
    return True


def is_date(v) -> bool:
    if not isinstance(v, str) or not DATE_RE.match(v):
        return False
    try:
        date.fromisoformat(v)
    except ValueError:
        return False
    return True


def enum(values):
    return lambda v: isinstance(v, str) and v in values


def int_min(lo):
    return lambda v: type(v) is int and v >= lo


def is_obj(v) -> bool:
    return isinstance(v, dict)


def first_seen_ok(v) -> bool:
    return v is None or is_date(v)


# ---------- field schemas ----------
# Each spec: (name, checker) or (name, nested_schema_list) for objects.
# Special flags: OPTIONAL (absent/null ok), NULLABLE_KEY (key required, value may be null).
OPTIONAL = "optional"
NULLABLE_KEY = "nullable_key"

CUSTOMER = [
    ("id", is_str),
    ("segment", enum(SEGMENTS)),
    ("age_band", enum(AGE_BANDS)),
    ("account_age_days", int_min(0)),
    ("last_active_days", int_min(0)),
    ("avg_monthly_out", int_min(0)),
    ("home_geo", is_str),
]
COUNTERPARTY = [
    ("account_id", is_str),
    ("bank", is_str),
    ("name", is_str),
    ("first_seen", first_seen_ok, NULLABLE_KEY),
]
MERCHANT = [("id", is_str), ("category", is_str), ("country", is_str)]
BENEFICIARY = [("account_id", is_str), ("bank", is_str), ("name", is_str)]
ACCOUNT = [("account_id", is_str), ("customer_id", is_str), ("balance", int_min(0))]
CONFIG = [
    ("night_start", is_ts),
    ("night_end", is_ts),
    ("hold_capacity_per_hour", int_min(0)),
    ("gap_timeout_ms", int_min(0)),
    ("accounts", ("list", ACCOUNT)),
    ("rules", is_obj),  # ruleset contents never validated
]

AMOUNT = ("amount", int_min(1))
ACCT = ("account_id", is_str)
CUST = ("customer", CUSTOMER)
MEMO = ("memo", is_str, OPTIONAL)

ENVELOPE = [
    ("session_id", is_str),
    ("seq", int_min(1)),
    ("type", is_str),
    ("ts", is_ts),
    ("received_at", is_ts),
]

TYPES: dict[str, list] = {
    "ANALYST_VERDICT": [("ref_seq", is_int), ("verdict", enum(VERDICTS))],
    "BENEFICIARY_ADD": [CUST, ("beneficiary", BENEFICIARY)],
    "BILL_PAY": [CUST, ACCT, AMOUNT, ("biller_category", is_str)],
    "CARD_TXN": [CUST, ACCT, AMOUNT, ("card_id", is_str), ("merchant", MERCHANT),
                 ("entry_mode", enum(ENTRY_MODES))],
    "DEVICE_CHANGE": [CUST, ("old_device_id", is_str), ("new_device_id", is_str)],
    "LOGIN": [CUST, ("device_id", is_str), ("geo", is_str), ("success", is_bool)],
    "MFS_CASHOUT": [CUST, ACCT, AMOUNT, ("agent_id", is_str), ("geo", is_str), MEMO],
    "PASSWORD_RESET": [CUST, ("device_id", is_str), ("method", is_str)],
    "REMITTANCE_IN": [CUST, ACCT, AMOUNT, ("source_country", is_str)],
    "RULES_UPDATE": [("rules", is_obj)],
    "SALARY_CREDIT": [CUST, ACCT, AMOUNT, ("source", is_str)],
    "SESSION_END": [],
    "SESSION_START": [("config", CONFIG)],
    "SIM_SWAP": [CUST],
    "TRANSFER": [CUST, ACCT, AMOUNT, ("rail", enum(RAILS)), ("device_id", is_str), ("geo", is_str),
                 ("counterparty", COUNTERPARTY), MEMO],
}


def _check_fields(obj: dict, schema: list) -> None:
    for spec in schema:
        name, checker = spec[0], spec[1]
        flag = spec[2] if len(spec) > 2 else None
        if name not in obj:
            if flag == OPTIONAL:
                continue
            raise ValidationError("MISSING_FIELD")
        val = obj[name]
        if val is None:
            if flag in (OPTIONAL, NULLABLE_KEY):
                continue
            raise ValidationError("MISSING_FIELD")
        if isinstance(checker, list):  # nested object
            if not isinstance(val, dict):
                raise ValidationError("INVALID_FIELD")
            _check_fields(val, checker)
        elif isinstance(checker, tuple) and checker[0] == "list":
            if not isinstance(val, list):
                raise ValidationError("INVALID_FIELD")
            for item in val:
                if item is None:
                    raise ValidationError("INVALID_FIELD")
                if not isinstance(item, dict):
                    raise ValidationError("INVALID_FIELD")
                _check_fields(item, checker[1])
        elif not checker(val):
            raise ValidationError("INVALID_FIELD")


def _reject_constant(name):
    raise ValueError(f"invalid JSON constant {name}")


def parse_body(raw: bytes) -> dict:
    """Parse raw body; raise ValidationError('MALFORMED_JSON') if not a JSON object."""
    try:
        data = json.loads(raw, parse_constant=_reject_constant)
    except Exception:
        raise ValidationError("MALFORMED_JSON")
    if not isinstance(data, dict):
        raise ValidationError("MALFORMED_JSON")
    return data


def validate_static(ev: dict) -> None:
    """Session-independent checks: envelope, UNKNOWN_TYPE, type fields."""
    _check_fields(ev, ENVELOPE)
    schema = TYPES.get(ev["type"])
    if schema is None:
        raise ValidationError("UNKNOWN_TYPE")
    _check_fields(ev, schema)


def check_session(ev: dict, session) -> None:
    """UNKNOWN_SESSION then UNKNOWN_ACCOUNT. `session` is None if never started."""
    t = ev["type"]
    if t == "SESSION_START":
        return
    if session is None:
        raise ValidationError("UNKNOWN_SESSION")
    if t in MONEY:
        if ev["account_id"] not in session.account_ids:
            raise ValidationError("UNKNOWN_ACCOUNT")
        if t == "TRANSFER" and ev["rail"] == "INTERNAL" \
                and ev["counterparty"]["account_id"] not in session.account_ids:
            raise ValidationError("UNKNOWN_ACCOUNT")
