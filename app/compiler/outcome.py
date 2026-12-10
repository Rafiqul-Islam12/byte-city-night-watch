"""Deterministic outcome extractor (SPEC §8 outcome words). Always used; overrides the LLM.

extract(text) -> Outcome(decision, reason, freeze, stop, condition)
  decision: APPROVE | HOLD | DECLINE | None (not found)
  reason:   ACCOUNT_TAKEOVER | ... | NONE | None (not found)
  freeze:   True only if "freeze the account" is said (absent -> False)
  stop:     True for "don't check any further rules", False for "keep checking the rest" (None if neither)
  condition: the text with quoted values masked and the outcome words removed (input of the parser)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

APO = "['’]"
_QUOTE_RE = re.compile(r'"([^"]*)"|“([^”]*)”')


def _token(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(97 + r) + s
    return f"quote_{s}"


QUOTE_TOKEN_RE = re.compile(r"\bquote_([a-z]+)\b", re.I)


def mask_quotes(text: str) -> tuple[str, dict[str, str]]:
    """Replace each double-quoted value by a token quote_a, quote_b, ... Returns (masked, {token: value})."""
    values: dict[str, str] = {}

    def sub(m):
        tok = _token(len(values))
        values[tok] = m.group(1) if m.group(1) is not None else m.group(2)
        return tok

    return _QUOTE_RE.sub(sub, text), values


def quoted_values(text: str) -> list[str]:
    return list(mask_quotes(text)[1].values())


_DECISION_WORD = {"approv": "APPROVE", "hold": "HOLD", "held": "HOLD", "declin": "DECLINE"}
_DECISION_RES = [
    re.compile(r"\b(?:to\s+)?(approve|hold|decline)\s+(?:it|this(?:\s+one)?|the\s+(?:event|payment|transaction|"
               r"transfer|cash-?out|request))\b(?:\s+for\s+(?:the\s+)?analysts?(?:\s+to\s+review)?)?", re.I),
    re.compile(r"\b(?:(?:it|this(?:\s+one)?)\s+)?(?:is|gets|should\s+be|must\s+be|will\s+be|be)\s+"
               r"(approved|held|declined)\b(?:\s+for\s+(?:the\s+)?analysts?(?:\s+to\s+review)?)?", re.I),
    re.compile(r"\b(approving|holding|declining)\s+it\b(?:\s+for\s+(?:the\s+)?analysts?)?", re.I),
    re.compile(r"\b(?:the\s+(?:decision|outcome)\s+is\s+(?:to\s+)?)(approve|hold|decline)\b", re.I),
]
_REASONS = [
    ("ACCOUNT_TAKEOVER", r"account\s+takeover"),
    ("MULE_ACTIVITY", r"mule\s+activity"),
    ("SOCIAL_ENGINEERING_SCAM", r"social\s+engineering\s+scam"),
    ("CARD_TESTING", r"card\s+testing"),
    ("DORMANT_REACTIVATION", r"dormant\s+reactivation"),
]
_REASON_AS_RE = re.compile(r"\b(?:as|for)\s+(?:an?\s+)?(?:case\s+of\s+)?(" + "|".join(p for _, p in _REASONS) + r")\b",
                           re.I)
_REASON_BARE_RE = re.compile(r"\b(" + "|".join(p for _, p in _REASONS) + r")\b", re.I)
_REASON_NONE_RE = re.compile(r"\b(?:with\s+|for\s+|giving\s+)?no\s+fraud\s+reason\b", re.I)
_FREEZE_RE = re.compile(r"\b(?:(?:and|also|then)\s+)?(?:(don" + APO + r"?t|do\s+not|never|without)\s+)?"
                        r"(?:freez(?:e|es|ing)|frozen)\s+(?:the|their|this|that|its|the\s+customer" + APO +
                        r"s)\s+account\b", re.I)
_STOP_TRUE_RE = re.compile(
    r"\b(?:(?:and|then)\s+)?(?:(?:don" + APO + r"?t|do\s+not|does\s+not|doesn" + APO + r"?t|no\s+need\s+to)\s+"
    r"(?:check|evaluate|look\s+at)\s+any\s+(?:further|more|other|later)\s+rules?"
    r"|check\s+no\s+further\s+rules?|no\s+further\s+rules?\s+(?:are|is|should\s+be)\s+checked)\b", re.I)
_STOP_FALSE_RE = re.compile(r"\b(?:(?:and|then)\s+)?(?:keep|go\s+on|carry\s+on|continue)\s+(?:on\s+)?checking\s+"
                            r"(?:the\s+rest|the\s+other\s+rules|the\s+remaining\s+rules|further\s+rules)\b", re.I)
_JUNK_GAP_RE = re.compile(r"^(?:[\s,;.:]|\band\b|\bthen\b|\balso\b|\bit\b)*$", re.I)
_LEAD_RE = re.compile(r"^(?:[\s,;.:]|\band\b|\bthen\b|\bso\b)*", re.I)
_CONNECTIVE_RE = re.compile(
    r"\b(?:once\s+(?:that|this|it|the\s+rule)\s+(?:matches|applies|has\s+matched|is\s+met)|in\s+that\s+case|"
    r"if\s+so|when\s+(?:that|this)\s+happens|when\s+it\s+matches|if\s+it\s+matches)\b[\s,]*", re.I)


@dataclass
class Outcome:
    decision: str | None = None
    reason: str | None = None
    freeze: bool = False
    stop: bool | None = None
    condition: str = ""
    quotes: dict = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return self.decision is not None and self.reason is not None and self.stop is not None

    def then(self) -> dict:
        return {"decision": self.decision, "reason": self.reason, "freeze": self.freeze}


def _first(regexes, text):
    best = None
    for rx in regexes:
        m = rx.search(text)
        if m and (best is None or m.start() < best.start()):
            best = m
    return best


def _decision(word: str) -> str:
    w = word.lower()
    for stem, d in _DECISION_WORD.items():
        if w.startswith(stem):
            return d
    return w.upper()


def extract(text: str) -> Outcome:
    out = Outcome()
    if not isinstance(text, str):
        return out
    masked, quotes = mask_quotes(text)
    out.quotes = quotes
    spans: list[tuple[int, int]] = []

    m = _first(_DECISION_RES, masked)
    if m:
        out.decision = _decision(m.group(1))
        spans.append(m.span())
    m = _REASON_AS_RE.search(masked) or _REASON_BARE_RE.search(masked)
    if m:
        phrase = re.sub(r"\s+", " ", m.group(1).lower())
        out.reason = next(code for code, p in _REASONS if re.fullmatch(p, phrase))
        spans.append(m.span())
    else:
        m = _REASON_NONE_RE.search(masked)
        if m:
            out.reason = "NONE"
            spans.append(m.span())
    m = _FREEZE_RE.search(masked)
    if m:
        out.freeze = m.group(1) is None
        spans.append(m.span())
    m_true, m_false = _STOP_TRUE_RE.search(masked), _STOP_FALSE_RE.search(masked)
    if m_true:
        out.stop = True
        spans.append(m_true.span())
    elif m_false:
        out.stop = False
        spans.append(m_false.span())
    out.condition = _strip_outcome(masked, spans)
    return out


def _strip_outcome(masked: str, spans: list[tuple[int, int]]) -> str:
    """Remove the outcome phrases (merged with the junk between them) and leftover connectives."""
    spans = sorted(spans)
    merged: list[list[int]] = []
    for s, e in spans:
        if merged and (s <= merged[-1][1] or _JUNK_GAP_RE.match(masked[merged[-1][1]:s])):
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    pieces, pos = [], 0
    for s, e in merged:
        pieces.append(masked[pos:s])
        pos = e
    pieces.append(masked[pos:])
    cleaned = []
    for p in pieces:
        p = _CONNECTIVE_RE.sub("", p)
        p = re.sub(r"[\s,;]*\bthen\s*$", "", p.strip(), flags=re.I)
        p = _LEAD_RE.sub("", p).strip()
        p = re.sub(r"^(?:if|when|whenever|where|in\s+case|provided\s+that)\b[\s,]*", "", p, flags=re.I)
        p = re.sub(r"[\s,;.:]+$", "", p).strip()
        p = re.sub(r"[\s,;]*\b(?:and|then)$", "", p, flags=re.I).strip()
        if re.search(r"[a-z0-9]", p, re.I):
            cleaned.append(p)
    return ". ".join(cleaned)
