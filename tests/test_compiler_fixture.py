import asyncio
import json
import os

import pytest

from app.compiler import CompilationFailed, compile_ruleset

NIGHT0 = os.path.join(os.path.dirname(__file__), "fixtures", "night0.json")

R2_REFERENCE = [
    {"id": "R-ATO-02", "when": {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                                        {"fact": "counterparty.is_new", "op": "eq", "value": True},
                                        {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                                                 {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
     "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, "stop": True},
    {"id": "R-ATO-03", "when": {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                                        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]},
     "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False},
]


def _rulesets():
    with open(NIGHT0, encoding="utf-8") as f:
        night = json.load(f)
    evs = [d["event"] for d in night["deliveries"]]
    r1 = next(e for e in evs if e["type"] == "SESSION_START")["config"]["rules"]
    r2 = next(e for e in evs if e["type"] == "RULES_UPDATE")["rules"]
    return r1, r2


def _strip(rules):
    return [{k: r[k] for k in ("id", "when", "then", "stop")} for r in rules]


def test_night0_r2_matches_reference():
    _, r2 = _rulesets()
    out = asyncio.run(compile_ruleset(r2))
    assert out["version"] == "R-2" and out["default"] == {"decision": "APPROVE", "reason": "NONE"}
    assert _strip(out["rules"]) == R2_REFERENCE
    assert [(r["priority"], r["enabled"]) for r in out["rules"]] == [(10, True), (20, True)]


def test_night0_r1_is_ato02_only():
    r1, _ = _rulesets()
    out = asyncio.run(compile_ruleset(r1))
    assert _strip(out["rules"]) == R2_REFERENCE[:1]


def test_unknown_text_fails_and_disabled_rules_are_skipped():
    rs = {"version": "X", "default": {"decision": "HOLD", "reason": "NONE"},
          "rules": [{"id": "R-1", "priority": 1, "enabled": True, "text": "something new"}]}
    with pytest.raises(CompilationFailed):
        asyncio.run(compile_ruleset(rs))
    rs["rules"][0]["enabled"] = False
    out = asyncio.run(compile_ruleset(rs))
    assert out["rules"] == [] and out["default"]["decision"] == "HOLD"
