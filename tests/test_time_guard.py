"""Global time guard: every /decide answers before 7.5 s; the compiler deadline holds with a slow LLM."""
import asyncio
import time

import pytest

from app import engine
from app.compiler import llm
from tests.test_engine import CUSTOMER, Night, rule, ruleset, run, _test_rules  # noqa: F401

UNCOVERED = "If the customer's risk score is 80 or more, decline it as mule activity and keep checking the rest."


@pytest.fixture
def slow_llm(monkeypatch, tmp_path):
    monkeypatch.setenv("NIGHTWATCH_COMPILER", "llm")
    monkeypatch.setenv("COMPILE_CACHE_PATH", str(tmp_path / "cache.json"))
    monkeypatch.delenv("COMPILE_BUDGET_S", raising=False)  # default 6.0 s

    async def never_answers(text, deadline, provs=None):
        await asyncio.sleep(60)

    monkeypatch.setattr(llm, "providers", lambda: [llm.Provider(name="slow", base_url="https://x.example/v1",
                                                               model="m", api_key="k")])
    monkeypatch.setattr(llm, "compile_when", never_answers)


def test_slow_llm_respects_compile_deadline_and_7_5s(slow_llm):
    async def t(n: Night):
        t0 = time.monotonic()
        start = asyncio.ensure_future(n.start(ruleset(rule("R-1", 1, UNCOVERED))))
        await asyncio.sleep(0.5)
        t1 = time.monotonic()  # seq 2 arrives while seq 1 is still compiling
        st2, body2 = await n.transfer(100, 1)
        d2 = time.monotonic() - t1
        st1, _ = await start
        d1 = time.monotonic() - t0
        assert st1 in (200, 422) and d1 < 7.5, d1
        assert st2 == 200 and body2["decision"] in ("APPROVE", "DECLINE") and d2 < 7.5, d2
    run(t)


def test_global_guard_answers_even_if_processing_hangs(monkeypatch):
    monkeypatch.setenv("DECIDE_BUDGET_S", "1.0")

    async def hangs(*_a, **_k):
        await asyncio.sleep(60)

    monkeypatch.setattr(engine, "compile_ruleset", hangs)

    async def t(n: Night):
        t0 = time.monotonic()
        st, body = await n.start(ruleset())
        assert time.monotonic() - t0 < 1.5 and st == 200 and body["decision"] == "ACK"
        t0 = time.monotonic()
        st, body = await n.transfer(100, 1)   # queued behind the hung SESSION_START
        assert time.monotonic() - t0 < 1.5 and st == 200 and body["decision"] == "APPROVE"
    run(t)
