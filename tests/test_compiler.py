"""Compiler tests on tests/compiler_cases.json.

Offline: deterministic parser + verifier on all cases (target >= 90% exact, canonical form).
"""
import asyncio
import json
import os

import pytest

from app.compiler.fixtures import FIXTURES, NIGHT0_R1_ATO02, NIGHT0_R2_ATO02, NIGHT0_R2_ATO03
from app.compiler.parser import ParseError, parse_rule
from app.compiler.verifier import canonical, verify

CASES_PATH = os.path.join(os.path.dirname(__file__), "compiler_cases.json")
with open(CASES_PATH, encoding="utf-8") as _f:
    CASES = json.load(_f)


def same_rule(got: dict, exp: dict) -> bool:
    return (canonical(got["when"]) == canonical(exp["when"]) and got["then"] == exp["then"]
            and got["stop"] == exp["stop"])


def test_cases_file_shape():
    assert len(CASES) == 40 and len({c["id"] for c in CASES}) == 40
    for c in CASES:
        assert verify(c["text"], c["expected"]["when"]) == [], c["id"]


@pytest.mark.parametrize("text", [NIGHT0_R1_ATO02, NIGHT0_R2_ATO02, NIGHT0_R2_ATO03])
def test_parser_compiles_night0_exactly(text):
    assert parse_rule(text) == FIXTURES[text]


def test_parser_keeps_undefined_scores_as_unknown():
    when = parse_rule("If the device's fraud score is 70 or more, hold it as an account takeover and keep "
                      "checking the rest.")["when"]
    assert when["fact"].startswith("unknown.") and when["op"] == "gte" and when["value"] == 70


@pytest.fixture
def real_offline(monkeypatch, tmp_path):
    """Real compiler (not the fixture), no LLM providers, temporary cache file."""
    monkeypatch.setenv("NIGHTWATCH_COMPILER", "real")
    monkeypatch.setenv("LLM_PROVIDERS", "[]")
    monkeypatch.setenv("COMPILE_CACHE_PATH", str(tmp_path / "cache.json"))


def _ruleset(*texts, enabled=True):
    return {"version": "T", "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": f"R-{i}", "priority": i, "enabled": enabled, "text": t} for i, t in enumerate(texts)]}


def test_real_compiler_uses_cache_then_parser(real_offline):
    from app.compiler import compile_ruleset
    case = next(c for c in CASES if c["id"] == "hour-in-elderly")
    out = asyncio.run(compile_ruleset(_ruleset(NIGHT0_R2_ATO03, case["text"])))
    assert [x["source"] for x in out["compile_report"]] == ["cache", "parser"]
    assert all(x["verified"] for x in out["compile_report"])
    assert {k: out["rules"][0][k] for k in ("when", "then", "stop")} == FIXTURES[NIGHT0_R2_ATO03]
    assert same_rule(out["rules"][1], case["expected"]) and out["rules"][1]["priority"] == 1


def test_real_compiler_fails_only_when_no_path_compiles(real_offline):
    from app.compiler import CompilationFailed, compile_ruleset
    with pytest.raises(CompilationFailed):
        asyncio.run(compile_ruleset(_ruleset("Something with no outcome words at all.")))
    out = asyncio.run(compile_ruleset(_ruleset("Something with no outcome words at all.", enabled=False)))
    assert out["rules"] == []
    # unverified but usable parse (unknown subject) is still compiled, not a 422
    out = asyncio.run(compile_ruleset(_ruleset(
        "If the moon phase is \"full\", hold it with no fraud reason and keep checking the rest.")))
    assert out["rules"][0]["when"]["fact"].startswith("unknown.")


def test_session_start_and_rules_update_422_semantics(real_offline):
    import httpx
    from app import session as sessions
    from app.main import app
    from tests.test_core import post, start, transfer

    async def go(c):
        ev = start("S-C1")
        ev["config"]["rules"] = _ruleset("No outcome words here at all.")
        assert await post(c, ev) == (422, {"error": "COMPILATION_FAILED"})
        assert await post(c, ev) == (422, {"error": "COMPILATION_FAILED"})  # duplicate: same 422
        st, body = await post(c, transfer("S-C1", 2, amount=6000))
        assert st == 200 and body["decision"] == "APPROVE" and body["matched_rules"] == []
        upd = {"session_id": "S-C1", "seq": 3, "type": "RULES_UPDATE", "ts": "2026-12-10T23:03:00+06:00",
               "received_at": "2026-12-10T23:03:00+06:00",
               "rules": _ruleset("If the amount is 5000 Taka or more, hold it for the analysts as mule activity "
                                 "and keep checking the rest.")}
        st, body = await post(c, upd)
        assert st == 200 and body["decision"] == "ACK"
        st, body = await post(c, transfer("S-C1", 4, amount=5500))
        assert body["decision"] == "HOLD" and body["reason_codes"] == ["MULE_ACTIVITY"]
        bad = dict(upd, seq=5, rules=_ruleset("Nothing to compile."))
        assert await post(c, bad) == (422, {"error": "COMPILATION_FAILED"})
        st, body = await post(c, transfer("S-C1", 6, amount=5500))
        assert body["decision"] == "HOLD"  # previous ruleset stays

    async def wrapper():
        sessions.reset()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            await go(c)
    asyncio.run(wrapper())


def test_parser_exact_match_rate():
    hits, misses = 0, []
    for c in CASES:
        try:
            got = parse_rule(c["text"])
        except ParseError as e:
            misses.append((c["id"], str(e)))
            continue
        if same_rule(got, c["expected"]) and verify(c["text"], got["when"]) == []:
            hits += 1
        else:
            misses.append((c["id"], got["when"]))
    rate = hits / len(CASES)
    print(f"\nparser exact match: {hits}/{len(CASES)} = {rate:.0%}")
    assert rate >= 0.9, misses


LLM_ON = os.environ.get("NIGHTWATCH_LLM_TESTS") == "1"


@pytest.mark.skipif(not LLM_ON, reason="LLM tests need LLM_PROVIDERS (or NIGHTWATCH_LLM_TESTS=1 with a local .env)")
def test_llm_exact_match_per_provider():
    """Per provider, paced for free-tier quotas: NIGHTWATCH_LLM_CASES (default 10), NIGHTWATCH_LLM_PACE (20 s)."""
    from app.compiler import llm
    from scripts.llm_eval import run_cases
    llm.load_local_env()
    if not llm.providers():
        pytest.skip("LLM_PROVIDERS has no valid provider")
    report = asyncio.run(run_cases(limit=int(os.environ.get("NIGHTWATCH_LLM_CASES", "10")),
                                   pace_s=float(os.environ.get("NIGHTWATCH_LLM_PACE", "20"))))
    for name, r in report.items():
        print(f"\nLLM {name}: " + (f"{r['exact']}/{r['total']} exact, misses {r['misses']}" if "exact" in r
                                   else f"disabled ({r['disabled']})"))
    usable = [r for r in report.values() if "exact" in r and not r.get("disabled")]
    if not usable:
        pytest.skip(f"no usable provider: {report}")
    assert max(r["exact"] / r["total"] for r in usable) >= 0.8


@pytest.mark.parametrize("text,when", [
    ("If the number of different customers who logged in or made transfers from this device in the 60 minutes before "
     "this event is 3 or more, hold it as an account takeover and keep checking the rest.",
     {"fact": "f.dev_people_60m", "op": "gte", "value": 3}),
    ("Hold it as mule activity and keep checking the rest if the total of this account's transfers to payees it has "
     "never paid before in the 90 minutes before this one is at least 150000 Taka.",
     {"fact": "f.out_new_sum_90m", "op": "gte", "value": 150000}),
    ("If the device after the customer's latest device change is not equal to \"D-9\", hold it as an account "
     "takeover and keep checking the rest.", {"fact": "f.new_device", "op": "neq", "value": "D-9"}),
    ("If the event is a card payment and the merchant's category is one of \"JEWELRY\" or \"GIFT_CARDS\", hold it "
     "for the analysts as card testing and keep checking the rest.",
     {"all": [{"fact": "event.type", "op": "eq", "value": "CARD_TXN"},
              {"fact": "event.merchant.category", "op": "in", "value": ["JEWELRY", "GIFT_CARDS"]}]}),
    ("If the customer's account is 7 days old or less and the customer was last active 0 days before tonight, hold "
     "it as a dormant reactivation, and keep checking the rest.",
     {"all": [{"fact": "event.customer.account_age_days", "op": "lte", "value": 7},
              {"fact": "event.customer.last_active_days", "op": "eq", "value": 0}]}),
])
def test_parser_held_out_wordings(text, when):
    got = parse_rule(text)["when"]
    assert canonical(got) == canonical(when) and verify(text, got) == []
