"""Condition evaluator (SPEC §6, RL §1.4).

A condition is a leaf {"fact","op","value"} or {"all":[...]} / {"any":[...]} / {"not": c}.
Facts are looked up through a callable get(name) that returns the value or MISSING.
Types are strict JSON types: bool is never a number, 1 never equals "1".
"""
from __future__ import annotations

import unicodedata
from typing import Callable


class _Missing:
    __slots__ = ()

    def __repr__(self) -> str:
        return "MISSING"

    def __bool__(self) -> bool:
        return False


MISSING = _Missing()


# ---------- JSON type helpers ----------
def is_number(v) -> bool:
    return type(v) in (int, float)


def json_type(v) -> str:
    if v is None:
        return "null"
    if type(v) is bool:
        return "bool"
    if is_number(v):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, list):
        return "array"
    if isinstance(v, dict):
        return "object"
    return "other"


def strict_eq(a, b) -> bool:
    """Equality where values of different JSON types never match (deep for arrays/objects)."""
    ta = json_type(a)
    if ta != json_type(b):
        return False
    if ta == "array":
        return len(a) == len(b) and all(strict_eq(x, y) for x, y in zip(a, b))
    if ta == "object":
        return a.keys() == b.keys() and all(strict_eq(a[k], b[k]) for k in a)
    return a == b


def _fold(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


# ---------- operators: (fact, value) -> bool; fact is present and not null ----------
def _eq(f, v):
    return strict_eq(f, v)


def _neq(f, v):
    return json_type(f) == json_type(v) and not strict_eq(f, v)


def _cmp(fn):
    def op(f, v):
        return is_number(f) and is_number(v) and fn(f, v)
    return op


def _in(f, v):
    return isinstance(v, list) and any(strict_eq(f, x) for x in v)


def _not_in(f, v):
    return isinstance(v, list) and not any(strict_eq(f, x) for x in v)


def _contains_any(f, v):
    if not isinstance(f, str) or not isinstance(v, list):
        return False
    hay = _fold(f)
    return any(isinstance(x, str) and _fold(x) in hay for x in v)


OPS: dict[str, Callable] = {
    "eq": _eq,
    "neq": _neq,
    "gt": _cmp(lambda a, b: a > b),
    "gte": _cmp(lambda a, b: a >= b),
    "lt": _cmp(lambda a, b: a < b),
    "lte": _cmp(lambda a, b: a <= b),
    "in": _in,
    "not_in": _not_in,
    "contains_any": _contains_any,
}


def eval_leaf(leaf: dict, get: Callable[[str], object]) -> bool:
    name = leaf.get("fact")
    op = leaf.get("op")
    fact = get(name) if isinstance(name, str) else MISSING
    absent = fact is MISSING or fact is None
    if op == "is_missing":
        return absent
    fn = OPS.get(op) if isinstance(op, str) else None
    if fn is None or absent:
        return False
    return bool(fn(fact, leaf.get("value")))


def evaluate(cond, get: Callable[[str], object]) -> bool:
    """Evaluate a condition. Malformed nodes evaluate to false."""
    if not isinstance(cond, dict):
        return False
    if "all" in cond:
        items = cond["all"]
        return isinstance(items, list) and all(evaluate(c, get) for c in items)
    if "any" in cond:
        items = cond["any"]
        return isinstance(items, list) and any(evaluate(c, get) for c in items)
    if "not" in cond:
        return not evaluate(cond["not"], get)
    if "fact" in cond:
        return eval_leaf(cond, get)
    return False


def collect_facts(rule) -> list[str]:
    """Every leaf fact name of a compiled rule (or bare condition), first-seen order, no repeats."""
    out: list[str] = []
    seen: set[str] = set()

    def walk(c):
        if not isinstance(c, dict):
            return
        for key in ("all", "any"):
            if key in c:
                if isinstance(c[key], list):
                    for sub in c[key]:
                        walk(sub)
                return
        if "not" in c:
            walk(c["not"])
            return
        name = c.get("fact")
        if isinstance(name, str) and name not in seen:
            seen.add(name)
            out.append(name)

    walk(rule.get("when") if isinstance(rule, dict) and "when" in rule else rule)
    return out
