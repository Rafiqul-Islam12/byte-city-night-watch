"""LLM client chain against a mock transport (no network, no real keys)."""
import asyncio
import json
import time

import httpx
import pytest

from app.compiler import llm
from app.compiler.fixtures import FIXTURES, NIGHT0_R2_ATO03

TEXT = NIGHT0_R2_ATO03
GOOD = FIXTURES[TEXT]["when"]
WRONG_WINDOW = {"all": [{"fact": "f.failed_logins_30m", "op": "gte", "value": 2},
                        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}
FAKE_KEY = "sk-test-NOT-A-REAL-KEY-123"


def answer(obj, status=200):
    return httpx.Response(status, json={"choices": [{"message": {"content": json.dumps(obj)}}]})


def make(name):
    return llm.Provider(name=name, base_url=f"https://{name}.example/v1", model="m", api_key=FAKE_KEY)


@pytest.fixture
def mock(monkeypatch):
    def install(handler):
        monkeypatch.setattr(llm, "TRANSPORT", httpx.MockTransport(handler))
        llm._clients.clear()
    yield install
    llm._clients.clear()


def run(provs, deadline_s=5.0):
    return asyncio.run(llm.compile_when(TEXT, time.monotonic() + deadline_s, provs))


def test_parse_when_variants():
    assert llm.parse_when('```json\n{"when": {"all": []}}\n```') == {"all": []}
    assert llm.parse_when('Sure: {"fact":"event.amount","op":"gte","value":1}') == {"fact": "event.amount",
                                                                                   "op": "gte", "value": 1}
    with pytest.raises(llm.LLMError):
        llm.parse_when("no json here")


def test_rate_limit_goes_to_next_provider(mock):
    seen = []

    def handler(req):
        seen.append(req.url.host)
        body = json.loads(req.content)
        assert body["temperature"] == 0 and body["response_format"] == {"type": "json_object"}
        return httpx.Response(429) if req.url.host == "a.example" else answer({"when": GOOD})

    mock(handler)
    a, b = make("a"), make("b")
    res = run([a, b])
    assert res.when == GOOD and res.source == "llm:b" and seen == ["a.example", "b.example"]
    assert not a.usable() and a.disabled is None  # cooling down, not disabled


def test_rejected_answer_is_retried_with_errors(mock):
    calls = []

    def handler(req):
        msgs = json.loads(req.content)["messages"]
        calls.append(len(msgs))
        if len(msgs) == 2:
            return answer({"when": WRONG_WINDOW})
        assert "45" in msgs[-1]["content"]  # verifier errors fed back
        return answer({"when": GOOD})

    mock(handler)
    res = run([make("a")])
    assert res.when == GOOD and calls == [2, 4] and [x["result"] for x in res.attempts] == ["rejected", "ok"]


def test_auth_and_model_errors_disable_provider_without_leaking_key(mock):
    def handler(req):
        if req.url.host == "a.example":
            return httpx.Response(401, json={"error": f"Incorrect API key provided: {FAKE_KEY}"})
        return httpx.Response(404, json={"error": {"message": "The model `m` does not exist"}})

    mock(handler)
    a, b = make("a"), make("b")
    res = run([a, b])
    assert res.when is None and a.disabled == "auth" and b.disabled == "model_not_found"
    assert FAKE_KEY not in repr(a) and FAKE_KEY not in json.dumps(res.attempts)


def test_json_mode_fallback_and_unverified_kept(mock):
    def handler(req):
        if "response_format" in json.loads(req.content):
            return httpx.Response(400, json={"error": "response_format json_object is not supported"})
        return answer({"when": WRONG_WINDOW})

    mock(handler)
    p = make("a")
    res = run([p])
    assert p.json_mode is False and res.when is None and res.unverified == WRONG_WINDOW


def test_deadline_stops_the_chain(mock):
    async def slow(req):
        await asyncio.sleep(2)
        return answer({"when": GOOD})

    mock(slow)
    t0 = time.monotonic()
    res = run([make("a"), make("b")], deadline_s=0.6)
    assert res.when is None and time.monotonic() - t0 < 1.5


def test_providers_from_env(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDERS", json.dumps([
        {"name": "x", "base_url": "https://x/v1/", "api_key": FAKE_KEY, "model": "m1", "reasoning_effort": "low"},
        {"name": "bad", "base_url": "https://y"}]))
    ps = llm.providers()
    assert [p.name for p in ps] == ["x"] and ps[0].base_url == "https://x/v1" and ps[0].reasoning_effort == "low"
    monkeypatch.setenv("LLM_PROVIDERS", "not json")
    assert llm.providers() == []


def test_compile_ruleset_meets_budget_with_slow_provider(mock, monkeypatch, tmp_path):
    from app.compiler import compile_ruleset
    monkeypatch.setenv("NIGHTWATCH_COMPILER", "real")
    monkeypatch.setenv("COMPILE_CACHE_PATH", str(tmp_path / "c.json"))
    monkeypatch.setenv("LLM_PROVIDERS", json.dumps([{"name": "slow", "base_url": "https://slow.example/v1",
                                                     "api_key": FAKE_KEY, "model": "m"}]))

    async def slow(req):
        await asyncio.sleep(5)
        return answer({"when": GOOD})

    mock(slow)
    text = "If the amount is 5000 Taka or more, hold it for the analysts as mule activity and keep checking the rest."
    rs = {"version": "T", "default": {"decision": "APPROVE", "reason": "NONE"},
          "rules": [{"id": f"R-{i}", "priority": i, "enabled": True, "text": text} for i in range(6)]}
    t0 = time.monotonic()
    out = asyncio.run(compile_ruleset(rs, budget=1.0))
    assert time.monotonic() - t0 < 1.4
    # parser-first: the first copy compiles via the parser (and is cached), the identical rest hit the cache
    assert [x["source"] for x in out["compile_report"]] == ["parser"] + ["cache"] * 5 and len(out["rules"]) == 6


def test_least_certain_rules_reach_the_llm_first(mock, monkeypatch, tmp_path):
    from app.compiler import compile_ruleset
    monkeypatch.setenv("NIGHTWATCH_COMPILER", "real")
    monkeypatch.setenv("COMPILE_CACHE_PATH", str(tmp_path / "c.json"))
    monkeypatch.setenv("LLM_PROVIDERS", json.dumps([{"name": "one", "base_url": "https://one.example/v1",
                                                     "api_key": FAKE_KEY, "model": "m"}]))
    order = []

    def handler(req):
        order.append(json.loads(req.content)["messages"][-1]["content"])
        return httpx.Response(503)

    mock(handler)
    easy = "If the amount is 5000 Taka or more, hold it for the analysts as mule activity and keep checking the rest."
    hard = "If the moon phase is \"full\", hold it with no fraud reason and keep checking the rest."
    rs = {"version": "T", "default": {"decision": "APPROVE", "reason": "NONE"},
          "rules": [{"id": "E", "priority": 1, "enabled": True, "text": easy},
                    {"id": "H", "priority": 2, "enabled": True, "text": hard}]}
    out = asyncio.run(compile_ruleset(rs, budget=2.0))
    assert "moon" in order[0] and [r["id"] for r in out["rules"]] == ["E", "H"]


def test_reasoning_effort_defaults_and_fallback(mock, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDERS", json.dumps([
        {"name": "g", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "api_key": FAKE_KEY,
         "model": "gemini-3.6-flash"},
        {"name": "q", "base_url": "https://api.groq.com/openai/v1", "api_key": FAKE_KEY, "model": "openai/gpt-oss-120b"},
        {"name": "x", "base_url": "https://api.groq.com/openai/v1", "api_key": FAKE_KEY, "model": "openai/gpt-oss-120b",
         "reasoning_effort": None}]))
    assert [p.reasoning_effort for p in llm.providers()] == ["none", "low", None]

    def handler(req):
        if "reasoning_effort" in json.loads(req.content):
            return httpx.Response(400, json={"error": "Unrecognized request argument: reasoning_effort"})
        return answer({"when": GOOD})

    mock(handler)
    p = llm.providers()[0]
    res = run([p])
    assert res.when == GOOD and p.reasoning_effort is None
