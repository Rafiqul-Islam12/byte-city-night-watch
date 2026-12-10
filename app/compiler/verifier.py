"""Verifier: deterministic sanity checks of a compiled condition against its rule text.

verify(text, cond) -> list of error strings ([] = accepted). Checks:
  structure / allowed fact / valid op / value type vs op / nesting <= 5 /
  every integer of the text is used / every double-quoted string is used / windows agree with the text.
"""
from __future__ import annotations

import re

from app.compiler import keywords as kw
from app.compiler.outcome import mask_quotes

MAX_NESTING = 5
_INT_RE = re.compile(r"(?<![\w.\-])-?\d+(?![\w.]|\.\d)")
_WINDOW_RES = [
    re.compile(r"(?<![\w-])(\d+)\s+minutes?\s+(?:before|prior\s+to|leading\s+up\s+to)\b", re.I),
    re.compile(r"\b(?:in|during|over|within)\s+the\s+(?:last|past|previous|preceding)\s+(\d+)\s+minutes?\b", re.I),
]


def _is_int(v) -> bool:
    return type(v) is int


def _scalar(v) -> bool:
    return v is None or type(v) in (int, str, bool)


def text_integers(text: str) -> set[int]:
    masked, _ = mask_quotes(text)
    return {int(m.group(0)) for m in _INT_RE.finditer(masked)}


def text_windows(text: str) -> set[int]:
    masked, _ = mask_quotes(text)
    return {int(m.group(1)) for rx in _WINDOW_RES for m in rx.finditer(masked)}


def leaves(cond) -> list[dict]:
    out: list[dict] = []

    def walk(c):
        if not isinstance(c, dict):
            return
        if "all" in c or "any" in c:
            for sub in c.get("all", c.get("any")) or []:
                walk(sub)
        elif "not" in c:
            walk(c["not"])
        else:
            out.append(c)

    walk(cond)
    return out


def _structure(c, depth: int, errors: list[str]) -> None:
    if not isinstance(c, dict):
        errors.append(f"node is not an object: {c!r}")
        return
    groups = [k for k in ("all", "any", "not") if k in c]
    if groups:
        if len(groups) > 1 or len(c) != 1:
            errors.append(f"group node must have exactly one key of all/any/not: {sorted(c)}")
            return
        if depth + 1 > MAX_NESTING:
            errors.append(f"nesting deeper than {MAX_NESTING} levels")
            return
        k = groups[0]
        if k == "not":
            _structure(c["not"], depth + 1, errors)
        elif not isinstance(c[k], list):
            errors.append(f"'{k}' must be a list")
        else:
            for sub in c[k]:
                _structure(sub, depth + 1, errors)
        return
    _leaf(c, errors)


def _leaf(c: dict, errors: list[str]) -> None:
    fact, op = c.get("fact"), c.get("op")
    extra = set(c) - {"fact", "op", "value"}
    if extra:
        errors.append(f"leaf has unexpected keys {sorted(extra)}")
    if not kw.is_allowed(fact):
        errors.append(f"fact {fact!r} is not an allowed keyword (use unknown.<snake_name> for undefined things)")
        return
    if op not in kw.OPS:
        errors.append(f"op {op!r} is not valid for {fact}")
        return
    if op != "is_missing" and "value" not in c:
        errors.append(f"{fact} {op}: value is missing")
        return
    v = c.get("value")
    ftype = kw.FACT_TYPES.get(fact)  # None for unknown.*
    if op in ("gt", "gte", "lt", "lte"):
        if not _is_int(v):
            errors.append(f"{fact} {op}: value must be an integer, got {v!r}")
        elif ftype not in (None, "int"):
            errors.append(f"{fact} {op}: numeric compare on a {ftype} fact")
    elif op in ("in", "not_in"):
        if not isinstance(v, list) or not all(_scalar(x) for x in v):
            errors.append(f"{fact} {op}: value must be a list of scalars, got {v!r}")
    elif op == "contains_any":
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            errors.append(f"{fact} contains_any: value must be a list of strings, got {v!r}")
    elif op in ("eq", "neq"):
        if not _scalar(v):
            errors.append(f"{fact} {op}: value must be a single JSON scalar, got {v!r}")


def _values(cond) -> list:
    vals: list = []
    for leaf in leaves(cond):
        if leaf.get("op") == "is_missing":
            continue
        v = leaf.get("value")
        vals.extend(v if isinstance(v, list) else [v])
    return vals


def _check_text(text: str, cond, errors: list[str]) -> None:
    lf = leaves(cond)
    facts = [x.get("fact") for x in lf if isinstance(x.get("fact"), str)]
    values = _values(cond)
    nums = {v for v in values if _is_int(v)}
    strs = [v for v in values if isinstance(v, str)]
    windows = {w for w in (kw.window_of(f) for f in facts) if w is not None}
    intrinsic = set().union(*(kw.INTRINSIC_NUMBERS.get(f, set()) for f in facts)) if facts else set()

    for n in sorted(text_integers(text)):
        if n in nums or n in windows or n in intrinsic:
            continue
        if any(re.search(rf"(?<!\d){re.escape(str(n))}(?!\d)", s) for s in strs):
            continue
        errors.append(f"the number {n} in the text is not used by the condition")
    for q in mask_quotes(text)[1].values():
        if q not in strs:
            errors.append(f'the quoted value "{q}" in the text is not used as a string value')
    said = text_windows(text)
    for f in facts:
        w = kw.window_of(f)
        if w is not None and w not in said and w not in text_integers(text):
            errors.append(f"{f} uses a {w}-minute window that the text never mentions")
    for w in sorted(said - windows):
        errors.append(f"the text mentions a {w}-minute window but no fact uses that window "
                      f"(an undefined window must be unknown.<name>_{w}m)")
    if not lf and "empty" not in text.lower():
        errors.append("the condition has no leaves but the text does not describe an empty group")


def canonical(cond):
    """Equivalent normal form for comparisons: nested all-in-all / any-in-any flattened, single-child
    groups unwrapped, is_missing value dropped, every unknown.* fact named "unknown.*" (always missing)."""
    if not isinstance(cond, dict):
        return cond
    for k in ("all", "any"):
        if k in cond and isinstance(cond[k], list):
            items = []
            for sub in (canonical(c) for c in cond[k]):
                items.extend(sub[k] if isinstance(sub, dict) and set(sub) == {k} else [sub])
            return items[0] if len(items) == 1 else {k: items}
    if "not" in cond:
        return {"not": canonical(cond["not"])}
    leaf = {"fact": "unknown.*" if kw.is_unknown(cond.get("fact")) else cond.get("fact"), "op": cond.get("op")}
    if cond.get("op") != "is_missing":
        leaf["value"] = cond.get("value")
    return leaf


def structure_errors(cond) -> list[str]:
    """Only the schema checks (facts, ops, value types, nesting): a usable but possibly wrong condition."""
    errors: list[str] = []
    _structure(cond, 0, errors)
    return errors


def verify(text: str, cond) -> list[str]:
    errors = structure_errors(cond)
    if errors:
        return errors
    _check_text(text if isinstance(text, str) else "", cond, errors)
    return errors
