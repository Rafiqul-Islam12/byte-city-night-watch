"""App vs the independent reference in scripts/gen_nights.py: 0 mismatches on all 4 generated nights."""
import asyncio

import httpx

from app import session as sessions
from app.main import app
from scripts.gen_nights import NIGHTS, run_night


def test_generated_nights_match_reference(monkeypatch, tmp_path):
    monkeypatch.setenv("NIGHTWATCH_COMPILER", "real")
    monkeypatch.setenv("LLM_PROVIDERS", "[]")
    monkeypatch.setenv("COMPILE_CACHE_PATH", str(tmp_path / "cache.json"))
    nights = [f().build() for f in NIGHTS]

    async def go():
        sessions.reset()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=30) as c:
            return await asyncio.gather(*(run_night(n, c, "T-") for n in nights))
    assert sum(asyncio.run(go())) == 0
