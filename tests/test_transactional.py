"""Steps 4-7 are planned first and applied atomically: an error before apply changes nothing."""
import pytest

from app import engine, session as sessions
from tests.test_engine import Night, rule, ruleset, run, short, _test_rules  # noqa: F401


def _boom(*_a, **_k):
    raise RuntimeError("injected")


@pytest.mark.parametrize("where", ["explain_rules", "_internal_receiver"])
def test_error_before_apply_changes_nothing(monkeypatch, where):
    async def t(n: Night):
        await n.start(ruleset(rule("R-1", 1, "decline huge freeze"), rule("R-2", 2, "hold big")), cap=1)
        night = sessions.get(n.sid).night
        original = getattr(engine, where)
        monkeypatch.setattr(engine, where, _boom)
        # would DECLINE + FREEZE
        st, body = await n.transfer(6000, 1)
        assert st == 200 and short(body) == ("APPROVE", ["NONE"], [], [], 10000)
        # would HOLD (consume the only slot of the hour)
        st, body = await n.transfer(2000, 2)
        assert short(body) == ("APPROVE", ["NONE"], [], [], 10000)
        assert night.frozen == set() and night.holds == {} and night.holds_per_hour == {}
        assert night.available == {"A-1": 10000, "A-2": 500}
        monkeypatch.setattr(engine, where, original)
        # state intact: the hold slot is still free, the account is not frozen
        st, body = await n.transfer(2000, 3)
        assert short(body) == ("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-2"], [], 8000)
        st, body = await n.transfer(6000, 4)
        assert body["decision"] == "DECLINE" and body["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    run(t)
