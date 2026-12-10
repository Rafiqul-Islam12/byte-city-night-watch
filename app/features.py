"""Built-in facts (SPEC §7.2) and f.* features (SPEC §7.3), table-driven.

History = processed, valid, non-duplicate events of the night in seq order, stored as Rec
(a private copy of the event with its ts parsed once). The current event is never in history
while its facts are computed. Windows are inclusive: past ts in [t - W, t].
"""
from __future__ import annotations

import copy
import json
from datetime import date, datetime
from typing import Callable, NamedTuple

from app.evaluator import MISSING, json_type, strict_eq

OUT4 = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


# ---------- events ----------
class Rec:
    """A processed event: private copy + parsed time fields (Dhaka = the ts's own +06:00 offset)."""
    __slots__ = ("seq", "type", "t", "hour", "date", "ev")

    def __init__(self, ev: dict):
        self.ev = copy.deepcopy(ev)
        self.seq = ev["seq"]
        self.type = ev["type"]
        dt = datetime.fromisoformat(ev["ts"])
        self.t = int(dt.timestamp())
        self.hour = dt.hour
        self.date = dt.date()


def get_path(ev: dict, path: str):
    """Value at a dotted path; MISSING if any part is absent, not an object, or the value is null."""
    if not path:
        return MISSING
    cur = ev
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return MISSING if cur is None else cur


def floor_minutes(t_from: int, t_to: int) -> int:
    return (t_to - t_from) // 60


# ---------- f.* feature table ----------
class Feature(NamedTuple):
    types: frozenset          # event types that count
    key: str                  # key path; past events must have the same value as the current event
    window: int | None        # minutes, inclusive [t-W, t]; None = whole history
    cur: bool                 # the current event also counts if it qualifies
    where: Callable | None    # extra filter on the event dict
    agg: str                  # count | sum | max | distinct | latest | mins_since
    field: str | None         # field read by sum/max/distinct/latest
    empty: object             # value when nothing qualifies


def _t(*types: str) -> frozenset:
    return frozenset(types)


def _amount_gte(n):
    return lambda ev: type(ev.get("amount")) is int and ev["amount"] >= n


def _amount_lte(n):
    return lambda ev: type(ev.get("amount")) is int and ev["amount"] <= n


def _failed(ev):
    return ev.get("success") is False


def _succeeded(ev):
    return ev.get("success") is True


def _new_payee(ev):
    return get_path(ev, "counterparty.first_seen") is MISSING


M = MISSING
ACC, CUST, CARD, DEV, CP = "account_id", "customer.id", "card_id", "device_id", "counterparty.account_id"
MFS, CARDT, LOGIN, TR, BILL = _t("MFS_CASHOUT"), _t("CARD_TXN"), _t("LOGIN"), _t("TRANSFER"), _t("BILL_PAY")

#        name                    types                         key   win   cur    filter              agg           field          empty
_ROWS = [
    ("f.agents_90m",             MFS,                          ACC,  90,   True,  None,               "distinct",   "agent_id",    0),
    ("f.bills_20m",              BILL,                         ACC,  20,   False, None,               "count",      None,          0),
    ("f.card_30m",               CARDT,                        CARD, 30,   False, None,               "count",      None,          0),
    ("f.card_cnt_5m",            CARDT,                        CARD, 5,    False, None,               "count",      None,          0),
    ("f.card_count_10m",         CARDT,                        CARD, 10,   False, None,               "count",      None,          0),
    ("f.card_max_120m",          CARDT,                        CARD, 120,  True,  None,               "max",        "amount",      M),
    ("f.card_max_30m",           CARDT,                        CARD, 30,   False, None,               "max",        "amount",      M),
    ("f.card_txn_15m",           CARDT,                        CARD, 15,   False, None,               "count",      None,          0),
    ("f.cash_count_60m",         MFS,                          CUST, 60,   False, None,               "count",      None,          0),
    ("f.cash_max_45m",           MFS,                          ACC,  45,   False, None,               "max",        "amount",      M),
    ("f.cashouts_10m",           MFS,                          ACC,  10,   False, None,               "count",      None,          0),
    ("f.cp_senders_30m",         TR,                           CP,   30,   True,  None,               "distinct",   "account_id",  0),
    ("f.cust_amt_60m",           _t("TRANSFER", "LOGIN"),      CUST, 60,   False, None,               "sum",        "amount",      0),
    ("f.dev_big_60m",            _t("TRANSFER", "MFS_CASHOUT"), DEV, 60,   False, _amount_gte(10000), "count",      None,          0),
    ("f.dev_fail_30m",           LOGIN,                        DEV,  30,   False, _failed,            "count",      None,          0),
    ("f.dev_people_60m",         _t("LOGIN", "TRANSFER"),      DEV,  60,   False, None,               "distinct",   "customer.id", 0),
    ("f.devices_60m",            LOGIN,                        CUST, 60,   False, None,               "distinct",   "device_id",   0),
    ("f.failed_25m",             LOGIN,                        CUST, 25,   False, _failed,            "count",      None,          0),
    ("f.last_memo",              TR,                           ACC,  None, False, None,               "latest",     "memo",        M),
    ("f.last_out_memo",          _t("TRANSFER", "MFS_CASHOUT"), ACC, None, False, None,               "latest",     "memo",        M),
    ("f.last_reset_method",      _t("PASSWORD_RESET"),         CUST, None, False, None,               "latest",     "method",      M),
    ("f.mins_since_device_change", _t("DEVICE_CHANGE"),        CUST, None, False, None,               "mins_since", None,          M),
    ("f.mins_since_fail",        LOGIN,                        CUST, None, False, _failed,            "mins_since", None,          M),
    ("f.mins_since_login",       LOGIN,                        CUST, None, False, _succeeded,         "mins_since", None,          M),
    ("f.mins_since_out",         OUT4,                         ACC,  None, False, None,               "mins_since", None,          M),
    ("f.mins_since_reset",       _t("PASSWORD_RESET"),         CUST, None, False, None,               "mins_since", None,          M),
    ("f.mins_since_sim_swap",    _t("SIM_SWAP"),               CUST, None, False, None,               "mins_since", None,          M),
    ("f.new_device",             _t("DEVICE_CHANGE"),          CUST, None, False, None,               "latest",     "new_device_id", M),
    ("f.out_cnt_60m",            OUT4,                         ACC,  60,   False, None,               "count",      None,          0),
    ("f.out_new_sum_90m",        TR,                           ACC,  90,   False, _new_payee,         "sum",        "amount",      0),
    ("f.out_sum_30m_inc",        OUT4,                         ACC,  30,   True,  None,               "sum",        "amount",      0),
    ("f.payers_60m",             TR,                           CP,   60,   False, None,               "distinct",   "account_id",  0),
    ("f.senders_15m",            TR,                           CP,   15,   True,  None,               "distinct",   "account_id",  0),
    ("f.senders_to_cp_60m",      TR,                           CP,   60,   True,  None,               "distinct",   "account_id",  0),
    ("f.small_card_10m",         CARDT,                        CARD, 10,   False, _amount_lte(100),   "count",      None,          0),
    ("f.tr_max_60m",             TR,                           ACC,  60,   False, None,               "max",        "amount",      M),
]
_ROWS += [(f"f.failed_logins_{n}m", LOGIN, CUST, n, False, _failed, "count", None, 0) for n in (20, 30, 45, 60)]
_ROWS += [(f"f.out_count_{n}m", OUT4, ACC, n, False, None, "count", None, 0) for n in (10, 15, 20, 25, 30)]
_ROWS += [(f"f.out_sum_{n}m", OUT4, ACC, n, False, None, "sum", "amount", 0) for n in (15, 30, 60, 90)]

FEATURES: dict[str, Feature] = {row[0]: Feature(*row[1:]) for row in _ROWS}


def _distinct_key(v):
    """(type, value) so that values of different JSON types never collapse."""
    return json_type(v), json.dumps(v, sort_keys=True, ensure_ascii=False)


def compute_feature(spec: Feature, cur: Rec, history: list[Rec]):
    kv = get_path(cur.ev, spec.key)
    if kv is MISSING:
        return MISSING

    def qualifies(r: Rec) -> bool:
        if r.type not in spec.types:
            return False
        pv = get_path(r.ev, spec.key)
        return pv is not MISSING and strict_eq(pv, kv) and (spec.where is None or spec.where(r.ev))

    lo = cur.t - spec.window * 60 if spec.window is not None else None
    first_only = spec.agg in ("latest", "mins_since")
    hits: list[Rec] = []
    if spec.cur and qualifies(cur):
        hits.append(cur)
    for r in reversed(history):  # newest first; ts strictly increases with seq
        if lo is not None and r.t < lo:
            break
        if r.t > cur.t:
            continue
        if qualifies(r):
            hits.append(r)
            if first_only:
                break

    if not hits:
        return spec.empty
    if spec.agg == "count":
        return len(hits)
    if spec.agg == "mins_since":
        return floor_minutes(hits[0].t, cur.t)
    if spec.agg == "latest":
        return get_path(hits[0].ev, spec.field)
    values = [get_path(r.ev, spec.field) for r in hits]
    if spec.agg == "distinct":
        return len({_distinct_key(v) for v in values if v is not MISSING})
    nums = [v for v in values if type(v) is int]
    if spec.agg == "sum":
        return sum(nums)
    if spec.agg == "max":
        return max(nums) if nums else spec.empty
    return MISSING
