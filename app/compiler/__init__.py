"""Rule compiler: English ruleset -> compiled ruleset.

Compiled ruleset: {"version", "default": {decision, reason},
                   "rules": [{id, priority, enabled, when, then: {decision, reason, freeze}, stop}],
                   "compile_report": [per-rule record]}
Only enabled rules are compiled (disabled rules never affect a decision or the facts).

Per rule, in parallel, within a hard deadline (COMPILE_BUDGET_S, default 6.0 s):
  outcome.extract (deterministic; always decides then/stop) ->
  cache -> parser (verified, every phrase covered: no LLM call) -> LLM chain (verified)
  -> parser (verified, with warnings) -> best unverified answer (LLM, then parser).
Every verified result is cached.
Best effort: every rule that some path compiled is used (unverified ones are logged);
CompilationFailed (-> 422) only if a rule cannot be compiled by ANY path.

NIGHTWATCH_COMPILER=fixture -> FixtureCompiler (exact Night 0 texts; unknown text fails).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import deque

from app.compiler import llm
from app.compiler.cache import CompileCache
from app.compiler.fixtures import FixtureCompiler
from app.compiler.outcome import extract
from app.compiler.parser import ParseError, parse_condition
from app.compiler.verifier import structure_errors, verify

log = logging.getLogger("nightwatch.compiler")

DEFAULT_OUTCOME = {"decision": "APPROVE", "reason": "NONE"}
PARSER_RESERVE_S = 0.25
COMPILE_LOG: deque = deque(maxlen=500)  # per-rule records for the dashboard


class CompilationFailed(Exception):
    pass


def default_of(ruleset) -> dict:
    default = ruleset.get("default") if isinstance(ruleset, dict) else None
    return default if isinstance(default, dict) else dict(DEFAULT_OUTCOME)


def empty_ruleset(ruleset) -> dict:
    """The ruleset with its default but no rules (also used after a failed SESSION_START)."""
    return {"version": ruleset.get("version") if isinstance(ruleset, dict) else None,
            "default": default_of(ruleset), "rules": []}


def compile_budget() -> float:
    try:
        return float(os.environ.get("COMPILE_BUDGET_S", "6.0"))
    except ValueError:
        return 6.0


_cache: CompileCache | None = None


def get_cache() -> CompileCache:
    global _cache
    path = os.environ.get("COMPILE_CACHE_PATH", "compile_cache.json")
    if _cache is None or _cache.path != path:
        _cache = CompileCache(path=path)
    return _cache


def _fixture_mode() -> bool:
    return os.environ.get("NIGHTWATCH_COMPILER", "").lower() == "fixture"


async def compile_rule(rule: dict, deadline: float) -> tuple[dict | None, dict]:
    """Compile one rule. Returns ({when, then, stop} or None, record). Never raises."""
    t0 = time.monotonic()
    text = rule.get("text") if isinstance(rule.get("text"), str) else ""
    rec = {"id": rule.get("id"), "source": None, "verified": False, "latency_ms": 0, "errors": [],
           "warnings": [], "attempts": []}
    try:
        compiled = await _compile_text(text, deadline, rec)
    except Exception as e:  # defensive: a bug here must not turn into a 500
        log.exception("compiler error on rule %s", rule.get("id"))
        rec["errors"].append(f"internal: {type(e).__name__}")
        compiled = None
    rec["latency_ms"] = round((time.monotonic() - t0) * 1000)
    COMPILE_LOG.append({"ts": time.time(), **rec})
    if compiled is None:
        log.warning("rule %s not compiled: %s", rule.get("id"), rec["errors"][:3])
    elif not rec["verified"]:
        log.warning("rule %s compiled unverified via %s: %s", rule.get("id"), rec["source"], rec["errors"][:3])
    return compiled, rec


async def _compile_text(text: str, deadline: float, rec: dict) -> dict | None:
    o = extract(text)
    if o.decision is None:
        rec["errors"].append("no decision words (approve/hold/decline it) in the text")
        return None
    if o.reason is None:
        rec["warnings"].append("no reason words: NONE used")
        o.reason = "NONE"
    if o.stop is None:
        rec["warnings"].append("no stop words: keep checking the rest used")
    then, stop = o.then(), bool(o.stop)

    cache = get_cache()
    hit = cache.get(text)
    if hit is not None:
        rec.update(source="cache", verified=True)
        return {"when": hit["when"], "then": then, "stop": stop}

    parsed, parse_errors, parse_warnings = None, ["parser: not run"], []
    try:
        pr = parse_condition(text)
        parsed, parse_errors, parse_warnings = pr.when, verify(text, pr.when), list(pr.warnings)
        rec["warnings"] += pr.warnings
    except ParseError as e:
        parse_errors = [f"parser: {e}"]

    # Parser first: a verified parse with every phrase covered (no warnings) needs no LLM call.
    if parsed is not None and not parse_errors and not parse_warnings:
        rec.update(source="parser", verified=True)
        cache.put(text, {"when": parsed, "then": then, "stop": stop}, "parser")
        return {"when": parsed, "then": then, "stop": stop}

    res = llm.LLMResult()
    provs = [p for p in llm.providers() if p.usable()]
    left = deadline - time.monotonic() - PARSER_RESERVE_S
    if provs and left > 0.3:
        try:
            res = await asyncio.wait_for(llm.compile_when(text, deadline - PARSER_RESERVE_S, provs), timeout=left)
        except asyncio.TimeoutError:
            rec["errors"].append("llm: deadline")
        rec["attempts"] = res.attempts

    if res.when is not None:
        rec.update(source=res.source, verified=True)
        cache.put(text, {"when": res.when, "then": then, "stop": stop}, res.source)
        return {"when": res.when, "then": then, "stop": stop}
    if parsed is not None and not parse_errors:
        rec.update(source="parser", verified=True)
        cache.put(text, {"when": parsed, "then": then, "stop": stop}, "parser")
        return {"when": parsed, "then": then, "stop": stop}
    rec["errors"] += parse_errors
    if res.unverified is not None:
        rec.update(source=res.unverified_source, verified=False)
        return {"when": res.unverified, "then": then, "stop": stop}
    if parsed is not None and not structure_errors(parsed):
        rec.update(source="parser?", verified=False)
        return {"when": parsed, "then": then, "stop": stop}
    return None


def parser_confident(text) -> bool:
    """True if the deterministic parser reads the text with no warning and the verifier accepts it."""
    if not isinstance(text, str):
        return False
    try:
        pr = parse_condition(text)
    except ParseError:
        return False
    except Exception:
        return False
    return not pr.warnings and not verify(text, pr.when)


async def compile_ruleset(ruleset: dict, budget: float | None = None) -> dict:
    if not isinstance(ruleset, dict) or not isinstance(ruleset.get("rules") or [], list):
        raise CompilationFailed("ruleset structure")
    out = empty_ruleset(ruleset)
    rules = [r for r in ruleset.get("rules") or [] if isinstance(r, dict) and r.get("enabled") is True]
    if _fixture_mode():
        compiler = FixtureCompiler()
        for rule in rules:
            compiled = compiler.compile_text(rule.get("text"))
            if compiled is None:
                raise CompilationFailed(rule.get("id"))
            out["rules"].append({"id": rule.get("id"), "priority": rule.get("priority"), "enabled": True,
                                 **compiled})
        return out

    deadline = time.monotonic() + (compile_budget() if budget is None else budget)
    # LLM quota is scarce (free tiers rate-limit after a few calls): start the rules the parser is least
    # sure of first, so they get the provider slots (semaphores are FIFO).
    order = sorted(range(len(rules)), key=lambda i: parser_confident(rules[i].get("text")))
    tasks = {i: asyncio.ensure_future(compile_rule(rules[i], deadline)) for i in order}
    # Hard bound: whatever a provider does, compilation ends shortly after the deadline.
    done, late = set(), set()
    if tasks:
        done, late = await asyncio.wait(list(tasks.values()), timeout=max(0.0, deadline - time.monotonic()) + 0.2)
    for t in late:
        t.cancel()
    results = []
    for i in range(len(rules)):
        t = tasks[i]
        if t in done and not t.cancelled() and t.exception() is None:
            results.append(t.result())
        else:
            results.append((None, {"id": rules[i].get("id"), "errors": ["compile deadline"]}))
    failed = [rec["id"] for compiled, rec in results if compiled is None]
    out["compile_report"] = [rec for _, rec in results]
    if failed:
        raise CompilationFailed(",".join(str(x) for x in failed))
    for rule, (compiled, _) in zip(rules, results):
        out["rules"].append({"id": rule.get("id"), "priority": rule.get("priority"), "enabled": True, **compiled})
    return out
