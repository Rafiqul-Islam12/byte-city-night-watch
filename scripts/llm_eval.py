"""Measure the LLM providers of LLM_PROVIDERS: latency and exact-match rate on tests/compiler_cases.json.

  python scripts/llm_eval.py --latency 5      # 5 rules per provider, sequential; tries lower reasoning
                                               # effort when a model is slower than 3 s
  python scripts/llm_eval.py --cases           # exact-match rate per provider on all cases

Loads the repo-root .env for local runs. Prints provider names, models and hosts only, never keys.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import statistics
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.compiler import llm, prompt  # noqa: E402
from app.compiler.verifier import canonical, verify  # noqa: E402

CASES = json.loads((ROOT / "tests" / "compiler_cases.json").read_text(encoding="utf-8"))
SLOW_MS = 3000
EFFORTS = ["none", "minimal", "low"]


def describe(p: llm.Provider) -> str:
    extra = f", reasoning_effort={p.reasoning_effort}" if p.reasoning_effort else ""
    return f"{p.name} [{p.model} @ {urlparse(p.base_url).hostname}{extra}]"


async def one_call(p: llm.Provider, text: str, timeout: float = 20.0) -> tuple[int, str]:
    msgs = [{"role": "system", "content": prompt.system_prompt()}, {"role": "user", "content": prompt.user_prompt(text)}]
    t0 = time.monotonic()
    try:
        when = llm.parse_when(await llm.chat(p, msgs, timeout))
        result = "ok" if not verify(text, when) else "rejected"
    except llm.LLMError as e:
        result = e.kind + (f" (HTTP {e.status})" if e.status else "")
    return round((time.monotonic() - t0) * 1000), result


async def latency(p: llm.Provider, n: int) -> tuple[list[int], list[str]]:
    ms, res = [], []
    for case in CASES[:n]:
        m, r = await one_call(p, case["text"])
        ms.append(m)
        res.append(r)
        if r.startswith(("auth", "model_not_found")):
            break
    return ms, res


def fmt(ms: list[int], res: list[str]) -> str:
    med = statistics.median(ms) if ms else 0
    return f"median {med:.0f} ms, calls {ms}, results {res}"


async def run_latency(n: int) -> dict:
    report = {}
    for p in llm.providers():
        ms, res = await latency(p, n)
        print(f"- {describe(p)}: {fmt(ms, res)}")
        report[p.name] = {"model": p.model, "ms": ms, "results": res, "effort": p.reasoning_effort}
        fatal = [r for r in res if r.startswith(("auth", "model_not_found"))]
        if fatal:
            print(f"  ! {p.name}: {fatal[0]} - check this provider's key/model in LLM_PROVIDERS; skipped")
            continue
        if ms and statistics.median(ms) > SLOW_MS:
            for effort in EFFORTS:
                q = copy.copy(p)
                q.reasoning_effort, q.stats = effort, {"calls": 0, "ok": 0, "errors": {}, "latency_ms": []}
                ms2, res2 = await latency(q, n)
                print(f"  with reasoning_effort={effort}: {fmt(ms2, res2)}")
                report[p.name][f"effort_{effort}"] = {"ms": ms2, "results": res2}
                if res2 and not any(r.startswith("bad_request") for r in res2) and \
                        statistics.median(ms2) <= SLOW_MS:
                    break
    return report


async def run_cases(provider_names: list[str] | None = None, budget_s: float = 30.0, limit: int | None = None,
                    pace_s: float = 0.0, max_waits: int = 8) -> dict:
    """Exact-match rate per provider (single-provider chain incl. its verifier retry).
    pace_s > 0: one case at a time, and on a 429 wait pace_s and try the case again (free-tier quotas)."""
    out = {}
    cases = CASES[:limit] if limit else CASES
    for p in llm.providers():
        if provider_names and p.name not in provider_names:
            continue
        if p.disabled:
            out[p.name] = {"disabled": p.disabled}
            continue

        async def one(case, p=p):
            for _ in range(max_waits + 1):
                p.cooldown_until = 0.0
                res = await llm.compile_when(case["text"], time.monotonic() + budget_s, [p])
                limited = res.when is None and any(a["result"] in ("rate_limit", "server") for a in res.attempts)
                if not (pace_s and limited) or p.disabled:
                    break
                await asyncio.sleep(pace_s)
            when = res.when if res.when is not None else res.unverified
            return case["id"], when is not None and canonical(when) == canonical(case["expected"]["when"]), \
                res.when is not None, res.attempts

        t0 = time.monotonic()
        if pace_s:
            results = [await one(c) for c in cases]
        else:
            results = await asyncio.gather(*(one(c) for c in cases))
        hits = sum(1 for _, ok, _, _ in results if ok)
        misses = [cid for cid, ok, _, _ in results if not ok]
        out[p.name] = {"model": p.model, "exact": hits, "total": len(cases), "misses": misses,
                       "disabled": p.disabled, "seconds": round(time.monotonic() - t0, 1),
                       "median_ms": statistics.median(p.stats["latency_ms"]) if p.stats["latency_ms"] else None}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--latency", type=int, default=0, help="rules per provider for the latency test")
    ap.add_argument("--cases", action="store_true", help="exact-match rate on all compiler cases")
    ap.add_argument("--provider", action="append", help="only these provider names")
    ap.add_argument("--limit", type=int, default=0, help="only the first N cases")
    ap.add_argument("--pace", type=float, default=0.0, help="sequential; wait this many seconds after a 429")
    ap.add_argument("--model", action="append", default=[], help="in-memory override NAME=MODEL (not saved)")
    ap.add_argument("--effort", action="append", default=[], help="in-memory override NAME=REASONING_EFFORT")
    args = ap.parse_args()
    llm.load_local_env()
    ps = llm.providers()
    for spec in args.model + args.effort:
        name, _, value = spec.partition("=")
        for p in ps:
            if p.name == name:
                if spec in args.model:
                    p.model = value
                else:
                    p.reasoning_effort = value or None
    if not ps:
        print("LLM_PROVIDERS is not set (or has no valid entry).")
        return
    print("Providers:", ", ".join(describe(p) for p in ps))
    if args.latency:
        print(f"\nLatency ({args.latency} rules each, sequential):")
        asyncio.run(run_latency(args.latency))
    if args.cases:
        print("\nExact match on tests/compiler_cases.json:")
        for name, r in asyncio.run(run_cases(args.provider, limit=args.limit or None, pace_s=args.pace)).items():
            if "exact" in r:
                print(f"- {name} [{r['model']}]: {r['exact']}/{r['total']} in {r['seconds']} s "
                      f"(median call {r['median_ms']} ms){'; disabled: ' + r['disabled'] if r['disabled'] else ''}"
                      f"; misses: {r['misses']}")
            else:
                print(f"- {name}: disabled ({r['disabled']})")


if __name__ == "__main__":
    main()
