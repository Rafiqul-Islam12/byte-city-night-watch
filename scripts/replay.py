"""Replay a night JSON (tests/fixtures/night0.json format) against the API and diff responses.

  python scripts/replay.py --local tests/fixtures/night0.json     (NIGHTWATCH_COMPILER defaults to fixture)
  python scripts/replay.py --url https://host tests/fixtures/night0.json --session-prefix T1-
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import os
import sys

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

STAGGER_S = 0.03
IGNORE = {"explanation"}


def _norm(body):
    if not isinstance(body, dict):
        return body
    out = {}
    for k, v in body.items():
        if k in IGNORE or v is None:
            continue
        if k == "facts" and v == {}:
            continue
        out[k] = v
    return out


def diff(exp_status, exp_body, status, body) -> list[str]:
    errs = []
    if exp_status != status:
        errs.append(f"status {status}!={exp_status}")
    e, a = _norm(exp_body), _norm(body)
    if not isinstance(e, dict) or not isinstance(a, dict):
        if e != a:
            errs.append("body differs")
        return errs
    for k in sorted(set(e) | set(a)):
        if k == "facts" and isinstance(e.get(k), dict) and isinstance(a.get(k), dict):
            ef, af = e[k], a[k]
            for fk in sorted(set(ef) | set(af)):
                if ef.get(fk, "<absent>") != af.get(fk, "<absent>"):
                    errs.append(f"facts.{fk}: {af.get(fk, '<absent>')!r}!={ef.get(fk, '<absent>')!r}")
        elif e.get(k, "<absent>") != a.get(k, "<absent>"):
            errs.append(f"{k}: {a.get(k, '<absent>')!r}!={e.get(k, '<absent>')!r}")
    return errs


def build_steps(night: dict) -> list[list[dict]]:
    """Group deliveries: each step is a list of deliveries sent concurrently (in list order)."""
    waves = night.get("waves", [])
    deliveries = night["deliveries"]
    steps, i = [], 0
    while i < len(deliveries):
        d = deliveries[i]
        if d.get("wave") != "ooo":
            steps.append([d])
            i += 1
            continue
        block = d.get("block")
        group = []
        while i < len(deliveries) and deliveries[i].get("wave") == "ooo" \
                and deliveries[i].get("block") == block:
            group.append(deliveries[i])
            i += 1
        order = waves[block].get("order", []) if isinstance(block, int) and block < len(waves) else []
        remaining = list(group)
        ordered = []
        for s in order:
            for g in remaining:
                if g["event"].get("seq") == s:
                    ordered.append(g)
                    remaining.remove(g)
                    break
        steps.append(ordered + remaining)
    return steps


async def send(client: httpx.AsyncClient, ev, delay: float = 0.0):
    if delay:
        await asyncio.sleep(delay)
    content = ev if isinstance(ev, (str, bytes)) else json.dumps(ev, ensure_ascii=False)
    r = await client.post("/decide", content=content, headers={"content-type": "application/json"})
    try:
        body = r.json()
    except Exception:
        body = r.text
    return r.status_code, body


async def replay(night: dict, client: httpx.AsyncClient, prefix: str = "") -> int:
    rows = []
    for step in build_steps(night):
        evs = []
        for d in step:
            ev = copy.deepcopy(d["event"])
            if prefix and isinstance(ev, dict) and isinstance(ev.get("session_id"), str):
                ev["session_id"] = prefix + ev["session_id"]
            evs.append(ev)
        results = await asyncio.gather(*(send(client, ev, i * STAGGER_S) for i, ev in enumerate(evs)))
        for d, (status, body) in zip(step, results):
            errs = diff(d.get("status"), d.get("body"), status, body)
            ev = d["event"]
            seq = ev.get("seq") if isinstance(ev, dict) else "?"
            typ = ev.get("type") if isinstance(ev, dict) else "?"
            rows.append((seq, typ, d.get("wave", "seq"), status, errs))
    rows.sort(key=lambda r: (r[0] if isinstance(r[0], int) else 10**9))
    passed = 0
    print(f"{'seq':>4}  {'type':<16} {'wave':<4} {'st':>3}  result")
    for seq, typ, wave, status, errs in rows:
        ok = not errs
        passed += ok
        print(f"{seq!s:>4}  {typ!s:<16} {wave:<4} {status:>3}  {'PASS' if ok else 'FAIL ' + '; '.join(errs)}")
    total = len(rows)
    print(f"Score: {passed}/{total} PASS ({night.get('night', '?')})")
    return 0 if passed == total else 1


async def main_async(args) -> int:
    with open(args.night, encoding="utf-8") as f:
        night = json.load(f)
    if args.local:
        # In-process runs use the exact Night 0 compilations unless another compiler is chosen.
        os.environ.setdefault("NIGHTWATCH_COMPILER", "fixture")
        from app.main import app
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://local", timeout=30) as c:
            return await replay(night, c, args.session_prefix)
    async with httpx.AsyncClient(base_url=args.url.rstrip("/"), timeout=30) as c:
        return await replay(night, c, args.session_prefix)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("night")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--url", help="base URL of a running server")
    g.add_argument("--local", action="store_true", help="run the app in-process")
    ap.add_argument("--session-prefix", default="", help="prefix added to every session_id")
    sys.exit(asyncio.run(main_async(ap.parse_args())))


if __name__ == "__main__":
    main()
