from app.compiler import keywords as kw
from app.features import FEATURES


def test_every_feature_and_expansion_is_allowed():
    for n in (20, 30, 45, 60):
        assert f"f.failed_logins_{n}m" in kw.ALLOWED
    for n in (10, 15, 20, 25, 30):
        assert f"f.out_count_{n}m" in kw.ALLOWED
    for n in (15, 30, 60, 90):
        assert f"f.out_sum_{n}m" in kw.ALLOWED
    assert set(FEATURES) <= kw.ALLOWED
    assert "f.out_count_45m" not in kw.ALLOWED and "f.failed_logins_10m" not in kw.ALLOWED


def test_allowed_and_unknown_names():
    assert kw.is_allowed("event.counterparty.first_seen") and kw.is_allowed("txn.hour")
    assert kw.is_allowed("unknown.risk_score") and not kw.is_allowed("risk_score")
    assert not kw.is_allowed("event.foo") and not kw.is_allowed("unknown.Risk Score")


def test_windows_and_meanings():
    assert kw.window_of("f.out_sum_30m_inc") == 30 and kw.window_of("f.failed_logins_45m") == 45
    assert kw.window_of("unknown.out_count_45m") == 45 and kw.window_of("txn.hour") is None
    assert "also counts" in kw.MEANINGS["f.senders_to_cp_60m"]
    assert "does not count" in kw.MEANINGS["f.payers_60m"]
    assert all(kw.MEANINGS[k] for k in kw.ALLOWED)
