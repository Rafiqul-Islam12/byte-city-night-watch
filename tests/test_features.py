import copy
from datetime import datetime, timedelta, timezone

import pytest

from app.evaluator import MISSING
from app.features import FEATURES, OUT4, FactContext, Rec, compute_feature, get_path, is_engine_fact

DHAKA = timezone(timedelta(hours=6))
T0 = datetime(2026, 12, 10, 22, 0, 0, tzinfo=DHAKA)
T = 3 * 3600  # "now" = 01:00 next day, leaves room for 120-minute windows
_seq = [0]


def at(sec: int) -> str:
    return (T0 + timedelta(seconds=sec)).isoformat()


def mk(typ: str, sec: int, **over) -> dict:
    _seq[0] += 1
    ev = {"session_id": "S", "seq": _seq[0], "type": typ, "ts": at(sec), "received_at": at(sec),
          "customer": {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 10,
                       "last_active_days": 1, "avg_monthly_out": 1000, "home_geo": "Dhaka"}}
    extra = {
        "TRANSFER": {"account_id": "A-1", "amount": 100, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
                     "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None}},
        "MFS_CASHOUT": {"account_id": "A-1", "amount": 100, "agent_id": "AG-1", "geo": "Dhaka"},
        "CARD_TXN": {"account_id": "A-1", "amount": 100, "card_id": "K-1",
                     "merchant": {"id": "M", "category": "c", "country": "BD"}, "entry_mode": "ONLINE"},
        "BILL_PAY": {"account_id": "A-1", "amount": 100, "biller_category": "power"},
        "LOGIN": {"device_id": "D-1", "geo": "Dhaka", "success": False},
        "PASSWORD_RESET": {"device_id": "D-1", "method": "OTP"},
        "DEVICE_CHANGE": {"old_device_id": "D-0", "new_device_id": "D-1"},
        "BENEFICIARY_ADD": {"beneficiary": {"account_id": "X-1", "bank": "B", "name": "N"}},
        "SIM_SWAP": {},
    }[typ]
    ev.update(copy.deepcopy(extra))
    for k, v in over.items():
        set_path(ev, k.replace("__", "."), v)
    return ev


def set_path(ev: dict, path: str, value) -> None:
    parts = path.split(".")
    cur = ev
    for p in parts[:-1]:
        cur = cur[p]
    if value is DELETE:
        cur.pop(parts[-1], None)
    else:
        cur[parts[-1]] = value


DELETE = object()


def feat(name: str, history: list[dict], current: dict):
    return compute_feature(FEATURES[name], Rec(current), [Rec(e) for e in history])


# ---------------- the table itself ----------------
def test_exact_feature_set():
    expected = {
        "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m", "f.card_count_10m", "f.card_max_120m",
        "f.card_max_30m", "f.card_txn_15m", "f.cash_count_60m", "f.cash_max_45m", "f.cashouts_10m",
        "f.cp_senders_30m", "f.cust_amt_60m", "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m",
        "f.devices_60m", "f.failed_25m", "f.last_memo", "f.last_out_memo", "f.last_reset_method",
        "f.mins_since_device_change", "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out",
        "f.mins_since_reset", "f.mins_since_sim_swap", "f.new_device", "f.out_cnt_60m", "f.out_new_sum_90m",
        "f.out_sum_30m_inc", "f.payers_60m", "f.senders_15m", "f.senders_to_cp_60m", "f.small_card_10m",
        "f.tr_max_60m",
        *(f"f.failed_logins_{n}m" for n in (20, 30, 45, 60)),
        *(f"f.out_count_{n}m" for n in (10, 15, 20, 25, 30)),
        *(f"f.out_sum_{n}m" for n in (15, 30, 60, 90)),
    }
    assert set(FEATURES) == expected
    for absent in ("f.out_count_45m", "f.failed_logins_10m", "f.out_sum_45m"):
        assert absent not in FEATURES


# ---------------- generic window test over every windowed feature ----------------
DISTINCT_VALUES = ["v1", "v2", "v3", "v4"]


def _amounts(name):
    if name == "f.dev_big_60m":
        return [10000, 20000, 40000, 80000]
    if name == "f.small_card_10m":
        return [1, 10, 100, 50]
    return [1, 10, 100, 1000]


def _pick_type(spec):
    with_key = [t for t in spec.types if get_path(mk(t, 0), spec.key) is not MISSING]
    return sorted(with_key, key=lambda t: (t not in OUT4, t))[0]


WINDOWED = sorted(n for n, s in FEATURES.items() if s.window is not None)


@pytest.mark.parametrize("name", WINDOWED)
def test_window_edges_and_current(name):
    spec = FEATURES[name]
    typ = _pick_type(spec)
    w = spec.window * 60
    amts = _amounts(name)

    def ev(i, sec):
        e = mk(typ, sec)
        if "amount" in e:
            e["amount"] = amts[i]
        if spec.field and spec.field != "amount" and spec.agg == "distinct":
            set_path(e, spec.field, DISTINCT_VALUES[i])
        return e

    out_edge = ev(0, T - w - 1)       # one second outside the window
    in_edge = ev(1, T - w)            # exactly on the window start: included
    late = ev(2, T - 1)
    current = ev(3, T)
    other_key = ev(2, T - 1)
    set_path(other_key, spec.key, "OTHER-KEY")
    hist = [out_edge, in_edge, other_key, late]
    counted = [1, 2] + ([3] if spec.cur else [])
    if spec.agg == "count":
        expected = len(counted)
    elif spec.agg == "distinct":
        expected = len(counted)
    elif spec.agg == "sum":
        expected = sum(amts[i] for i in counted) if "amount" in in_edge else 0
    elif spec.agg == "max":
        expected = max(amts[i] for i in counted)
    else:
        raise AssertionError(spec.agg)
    assert feat(name, hist, current) == expected

    # empty history -> empty value (or just the current event, if it counts)
    empty = feat(name, [], current)
    if spec.cur:
        assert empty == (1 if spec.agg in ("count", "distinct") else amts[3])
    else:
        assert empty == spec.empty

    # current event without the key -> MISSING
    no_key = copy.deepcopy(current)
    set_path(no_key, spec.key, DELETE)
    assert feat(name, hist, no_key) is MISSING


@pytest.mark.parametrize("name", sorted(n for n, s in FEATURES.items() if s.window is None))
def test_unwindowed_empty_and_key_missing(name):
    spec = FEATURES[name]
    current = mk("TRANSFER", T)
    assert feat(name, [], current) is MISSING
    set_path(current, spec.key, DELETE)
    past = mk(_pick_type(spec), 0, success=spec.where is not None and spec.where({"success": True}))
    assert feat(name, [past], current) is MISSING


# ---------------- specific behaviour ----------------
def test_current_inclusion_only_where_listed():
    cur = mk("TRANSFER", T, amount=500)
    assert feat("f.out_count_10m", [], cur) == 0
    assert feat("f.out_sum_30m", [], cur) == 0
    assert feat("f.out_sum_30m_inc", [], cur) == 500
    assert feat("f.cp_senders_30m", [], cur) == 1
    assert feat("f.senders_15m", [], cur) == 1
    assert feat("f.senders_to_cp_60m", [], cur) == 1
    assert feat("f.payers_60m", [], cur) == 0
    cash = mk("MFS_CASHOUT", T)
    assert feat("f.agents_90m", [], cash) == 1
    assert feat("f.agents_90m", [], mk("TRANSFER", T)) == 0   # current is not a cash-out
    card = mk("CARD_TXN", T, amount=7)
    assert feat("f.card_max_120m", [], card) == 7
    assert feat("f.card_max_30m", [], card) is MISSING


def test_mins_since_floor_and_latest():
    hist = [mk("SIM_SWAP", T - 3600), mk("SIM_SWAP", T - 119)]
    assert feat("f.mins_since_sim_swap", hist, mk("TRANSFER", T)) == 1
    assert feat("f.mins_since_sim_swap", [mk("SIM_SWAP", T)], mk("TRANSFER", T)) == 0
    other = mk("SIM_SWAP", T - 60, customer__id="C-2")
    assert feat("f.mins_since_sim_swap", [other], mk("TRANSFER", T)) is MISSING


def test_login_filters():
    hist = [mk("LOGIN", T - 600, success=False), mk("LOGIN", T - 300, success=True),
            mk("LOGIN", T - 240, success=False, device_id="D-2")]
    cur = mk("TRANSFER", T)
    assert feat("f.failed_logins_20m", hist, cur) == 2
    assert feat("f.failed_25m", hist, cur) == 2
    assert feat("f.mins_since_fail", hist, cur) == 4
    assert feat("f.mins_since_login", hist, cur) == 5
    assert feat("f.devices_60m", hist, cur) == 2
    assert feat("f.dev_fail_30m", hist, cur) == 1   # key device D-1
    assert feat("f.dev_people_60m", hist + [mk("TRANSFER", T - 10, customer__id="C-9")], cur) == 2


def test_distinct_by_type():
    hist = [mk("MFS_CASHOUT", T - 60, agent_id="7"), mk("MFS_CASHOUT", T - 50, agent_id=7),
            mk("MFS_CASHOUT", T - 40, agent_id="7"), mk("MFS_CASHOUT", T - 30, agent_id=DELETE)]
    assert feat("f.agents_90m", hist, mk("MFS_CASHOUT", T, agent_id=7)) == 2
    assert feat("f.agents_90m", hist, mk("MFS_CASHOUT", T, agent_id="8")) == 3


def test_last_memo_uses_latest_event_only():
    hist = [mk("TRANSFER", T - 300, memo="rent"), mk("TRANSFER", T - 200)]
    cur = mk("TRANSFER", T)
    assert feat("f.last_memo", hist, cur) is MISSING                 # latest has no memo
    hist.append(mk("MFS_CASHOUT", T - 100, memo="cash"))
    assert feat("f.last_out_memo", hist, cur) == "cash"
    assert feat("f.last_memo", hist + [mk("TRANSFER", T - 50, memo="")], cur) == ""
    assert feat("f.last_memo", [mk("TRANSFER", T - 50, memo=None)], cur) is MISSING


def test_reset_device_and_out():
    hist = [mk("PASSWORD_RESET", T - 600, method="EMAIL"), mk("PASSWORD_RESET", T - 300, method="SMS"),
            mk("DEVICE_CHANGE", T - 125, new_device_id="D-7"), mk("BILL_PAY", T - 61)]
    cur = mk("CARD_TXN", T)
    assert feat("f.last_reset_method", hist, cur) == "SMS"
    assert feat("f.mins_since_reset", hist, cur) == 5
    assert feat("f.new_device", hist, cur) == "D-7"
    assert feat("f.mins_since_device_change", hist, cur) == 2
    assert feat("f.mins_since_out", hist, cur) == 1
    assert feat("f.mins_since_out", hist, mk("CARD_TXN", T, account_id="A-2")) is MISSING


def test_sum_skips_events_without_amount_and_new_payee_filter():
    hist = [mk("LOGIN", T - 60), mk("TRANSFER", T - 50, amount=300)]
    assert feat("f.cust_amt_60m", hist, mk("LOGIN", T)) == 300
    hist = [mk("TRANSFER", T - 100, amount=1), mk("TRANSFER", T - 90, amount=2, counterparty__first_seen="2026-01-01"),
            mk("TRANSFER", T - 80, amount=4)]
    del hist[2]["counterparty"]["first_seen"]
    assert feat("f.out_new_sum_90m", hist, mk("TRANSFER", T)) == 5


def test_amount_filter_boundaries():
    hist = [mk("TRANSFER", T - 10, amount=9999), mk("TRANSFER", T - 9, amount=10000),
            mk("MFS_CASHOUT", T - 8, amount=50000)]                 # cash-out carries no device_id
    assert feat("f.dev_big_60m", hist, mk("LOGIN", T)) == 1
    hist = [mk("CARD_TXN", T - 10, amount=100), mk("CARD_TXN", T - 9, amount=101)]
    assert feat("f.small_card_10m", hist, mk("CARD_TXN", T)) == 1


# ---------------- built-in facts and resolver ----------------
def facts_for(current, history=(), **ctx):
    return FactContext(Rec(current), [Rec(e) for e in history], **ctx)


def test_builtins_on_transfer():
    cur = mk("TRANSFER", T, amount=1500, geo="Dhaka", counterparty__first_seen="2026-12-01")
    cur["customer"]["avg_monthly_out"] = 1000
    c = facts_for(cur, balance_before=777, confirmed_fraud={"X-1"})
    assert c.get("account.balance") == 777
    assert c.get("txn.hour") == 1                      # 01:00 Dhaka
    assert c.get("txn.geo_is_home") is True
    assert c.get("txn.amount_pct_of_monthly_avg") == 150
    assert c.get("counterparty.is_new") is False
    assert c.get("counterparty.first_seen_days") == 10  # 2026-12-01 -> 2026-12-11
    assert c.get("counterparty.confirmed_fraud") is True
    assert c.get("counterparty.mins_since_beneficiary_add") is MISSING


def test_builtin_edge_values():
    cur = mk("TRANSFER", T, amount=7, geo="dhaka")
    cur["customer"]["avg_monthly_out"] = 0
    c = facts_for(cur)
    assert c.get("txn.geo_is_home") is False            # exact compare
    assert c.get("txn.amount_pct_of_monthly_avg") == 700  # max(1, 0)
    assert c.get("counterparty.is_new") is True
    assert c.get("counterparty.first_seen_days") is MISSING
    assert c.get("counterparty.confirmed_fraud") is False
    assert c.get("account.balance") is MISSING           # engine gave no balance
    cur["customer"]["avg_monthly_out"] = 3
    assert facts_for(cur).get("txn.amount_pct_of_monthly_avg") == 233


def test_builtins_apply_only_to_listed_types():
    card = facts_for(mk("CARD_TXN", T), balance_before=5)
    assert card.get("account.balance") == 5 and card.get("txn.hour") == 1
    for name in ("txn.geo_is_home", "counterparty.is_new", "counterparty.first_seen_days",
                 "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add"):
        assert card.get(name) is MISSING, name
    assert facts_for(mk("MFS_CASHOUT", T)).get("txn.geo_is_home") is True
    assert facts_for(mk("LOGIN", T), balance_before=5).get("account.balance") is MISSING


def test_txn_hour_midnight_dhaka():
    ev = mk("BILL_PAY", 2 * 3600 + 59)  # 2026-12-11T00:00:59+06:00
    assert facts_for(ev).get("txn.hour") == 0


def test_mins_since_beneficiary_add():
    hist = [mk("BENEFICIARY_ADD", T - 3600), mk("BENEFICIARY_ADD", T - 179),
            mk("BENEFICIARY_ADD", T - 60, beneficiary__account_id="X-2"),
            mk("BENEFICIARY_ADD", T - 30, customer__id="C-2")]
    assert facts_for(mk("TRANSFER", T), hist).get("counterparty.mins_since_beneficiary_add") == 2


def test_resolver_event_unknown_and_features():
    cur = mk("TRANSFER", T, memo="")
    c = facts_for(cur, [mk("SIM_SWAP", T - 600)])
    assert c.get("event.amount") == 100
    assert c.get("event.merchant.country") is MISSING
    assert c.get("event.memo") == ""
    assert c.get("event.counterparty.first_seen") is MISSING
    assert c.get("unknown.risk_score") is MISSING
    assert c.get("f.out_count_45m") is MISSING
    assert c.get("f.mins_since_sim_swap") == 10
    assert is_engine_fact("f.x") and is_engine_fact("txn.hour") and not is_engine_fact("event.amount")


def test_history_records_are_private_copies():
    ev = mk("TRANSFER", T)
    rec = Rec(ev)
    ev["amount"] = 999
    assert rec.ev["amount"] == 100 and rec.t == int((T0 + timedelta(seconds=T)).timestamp())


def test_get_path():
    ev = mk("TRANSFER", T, memo="")
    assert get_path(ev, "counterparty.first_seen") is MISSING
    assert get_path(ev, "memo") == ""
    assert get_path(ev, "customer.id") == "C-1"
    assert get_path(ev, "amount.x") is MISSING
    assert get_path(ev, "") is MISSING
