"""Quick load test: N sessions x bursts of 30 concurrent /decide requests; reports 5xx count and latency.

  python scripts/load_test.py --url http://127.0.0.1:8000 [--sessions 8 --bursts 2 --burst-size 30]
Exit code 1 if any 5xx/transport error or p95 >= 1 s.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import time
import uuid
from datetime import datetime, timedelta

import httpx

RULES = {"version": "L-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
    {"id": "R-1", "priority": 10, "enabled": True, "text":
     "If the customer failed to log in 2 or more times in the 45 minutes before this event, and their SIM was "
     "swapped 60 minutes ago or less, hold it for the analysts as an account takeover and keep checking the rest."},
    {"id": "R-2", "priority": 20, "enabled": True, "text":
     "If the amount is 20000 Taka or more, hold it for the analysts as a social engineering scam and keep checking "
     "the rest."}]}
CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 900, "last_active_days": 1,
        "avg_monthly_out": 40000, "home_geo": "Dhaka"}


def make_event(sid, seq, t, rng):
    ts = t.isoformat()
    ev = {"session_id": sid, "seq": seq, "ts": ts, "received_at": ts}
    kind = rng.choice(["TRANSFER", "TRANSFER", "LOGIN", "BILL_PAY", "SIM_SWAP", "SALARY_CREDIT"])
    if kind == "TRANSFER":
        ev.update(type=kind, customer=CUST, account_id="A-1", amount=rng.choice([500, 5000, 25000]), rail="NPSB",
                  device_id="D-1", geo="Dhaka", counterparty={"account_id": f"X-{rng.randint(1, 5)}", "bank": "B",
                                                              "name": "N", "first_seen": None})
    elif kind == "LOGIN":
        ev.update(type=kind, customer=CUST, device_id="D-1", geo="Dhaka", success=rng.random() < 0.5)
    elif kind == "BILL_PAY":
        ev.update(type=kind, customer=CUST, account_id="A-1", amount=300, biller_category="GAS")
    elif kind == "SALARY_CREDIT":
        ev.update(type=kind, customer=CUST, account_id="A-1", amount=40000, source="ACME")
    else:
        ev.update(type=kind, customer=CUST)
    return ev


async def post(client, ev, lat, errors):
    t0 = time.monotonic()
    try:
        r = await client.post("/decide", content=json.dumps(ev), headers={"content-type": "application/json"})
        if r.status_code >= 500:
            errors.append(r.status_code)
    except Exception as e:
        errors.append(type(e).__name__)
    lat.append(time.monotonic() - t0)


async def session(client, k, args, lat, errors):
    rng = random.Random(k)
    sid = f"LOAD-{uuid.uuid4().hex[:8]}-{k}"
    t = datetime.fromisoformat("2026-12-10T23:00:00+06:00")
    start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": t.isoformat(), "received_at": t.isoformat(),
             "config": {"night_start": t.isoformat(), "night_end": "2026-12-11T05:00:00+06:00",
                        "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                        "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 10_000_000}],
                        "rules": RULES}}
    await post(client, start, lat, errors)
    seq = 1
    for _ in range(args.bursts):
        evs = []
        for _ in range(args.burst_size):
            seq += 1
            t += timedelta(minutes=1)
            evs.append(make_event(sid, seq, t, rng))
        rng.shuffle(evs)   # a burst arrives in any order
        await asyncio.gather(*(post(client, ev, lat, errors) for ev in evs))


async def _one(k, args):
    lat, errors = [], []
    async with httpx.AsyncClient(base_url=args.url.rstrip("/"), timeout=15,
                                 limits=httpx.Limits(max_connections=args.burst_size + 5)) as client:
        await session(client, k, args, lat, errors)
    return lat, errors


def _proc(k, args):
    return asyncio.run(_one(k, args))


async def main_async(args) -> int:
    """Each session runs in its own client process (like independent grader workers), so client CPU does not
    queue behind other sessions' clients; --single-process runs them all in one event loop instead."""
    t0 = time.monotonic()
    if args.single_process:
        parts = await asyncio.gather(*(_one(k, args) for k in range(args.sessions)))
    else:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=args.sessions) as pool:
            parts = list(pool.map(_proc, range(args.sessions), [args] * args.sessions))
    wall = time.monotonic() - t0
    lat = [x for p in parts for x in p[0]]
    errors = [x for p in parts for x in p[1]]
    lat.sort()
    p50, p95 = lat[len(lat) // 2], lat[int(len(lat) * 0.95) - 1]
    print(f"requests={len(lat)} errors_5xx_or_transport={len(errors)} p50={p50 * 1000:.0f}ms "
          f"p95={p95 * 1000:.0f}ms max={lat[-1] * 1000:.0f}ms wall={wall:.1f}s")
    return 1 if errors or p95 >= 1.0 else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--sessions", type=int, default=8)
    ap.add_argument("--bursts", type=int, default=2)
    ap.add_argument("--burst-size", type=int, default=30)
    ap.add_argument("--single-process", action="store_true")
    raise SystemExit(asyncio.run(main_async(ap.parse_args())))


if __name__ == "__main__":
    main()
