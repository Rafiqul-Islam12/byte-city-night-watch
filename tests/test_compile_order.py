"""Compile order: parser first (no LLM call when it is verified with full phrase coverage), LLM otherwise."""
import asyncio

import pytest

from app import compiler
from app.compiler import llm

CONFIDENT = ("If the customer's SIM was swapped 45 minutes ago or less and it's a transfer to a payee they have "
             "never paid before, then decline it as an account takeover and don't check any further rules.")
UNCOVERED = "If the customer's risk score is 80 or more, decline it as mule activity and keep checking the rest."
LLM_WHEN = {"fact": "event.amount", "op": "gte", "value": 1}


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("NIGHTWATCH_COMPILER", "llm")
    monkeypatch.setenv("COMPILE_CACHE_PATH", str(tmp_path / "cache.json"))
    calls = []

    async def fake_compile_when(text, deadline, provs=None):
        calls.append(text)
        return llm.LLMResult(when=LLM_WHEN, source="llm:fake")

    monkeypatch.setattr(llm, "providers", lambda: [llm.Provider(name="fake", base_url="https://x.example/v1",
                                                               model="m", api_key="k")])
    monkeypatch.setattr(llm, "compile_when", fake_compile_when)
    yield calls


def ruleset(text):
    return {"version": "t", "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": "R1", "priority": 1, "enabled": True, "text": text}]}


def test_parser_first_skips_llm_and_caches(env):
    assert compiler.parser_confident(CONFIDENT)
    out = asyncio.run(compiler.compile_ruleset(ruleset(CONFIDENT), budget=5.0))
    assert out["compile_report"][0]["source"] == "parser" and env == []
    out = asyncio.run(compiler.compile_ruleset(ruleset(CONFIDENT), budget=5.0))
    assert out["compile_report"][0]["source"] == "cache" and env == []


def test_uncovered_phrase_goes_to_llm(env):
    assert not compiler.parser_confident(UNCOVERED)
    out = asyncio.run(compiler.compile_ruleset(ruleset(UNCOVERED), budget=5.0))
    assert out["compile_report"][0]["source"] == "llm:fake" and env == [UNCOVERED]
    assert out["rules"][0]["when"] == LLM_WHEN
