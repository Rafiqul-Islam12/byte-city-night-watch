"""Deterministic fallback parser for the SPEC §8 conventions (English rule text -> condition).

parse_condition(text) -> ParseResult(when, warnings). Raises ParseError if the text cannot be read.
Steps: outcome words removed and quoted values masked (outcome.extract) -> fixed phrases masked
(four kinds of outgoing payments, value lists, "or more"/"or less", "this one included", ...) ->
grouping (both/either/all of these/any one of these/N things/not) -> each leaf mapped to a keyword:
history features through their descriptors (types, aggregate, key, window, current, filter),
built-ins and event fields through a phrase lexicon, anything else -> unknown.<snake_name>.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.compiler import keywords as kw
from app.compiler.outcome import QUOTE_TOKEN_RE, extract
from app.features import FEATURES, OUT4


class ParseError(Exception):
    pass


@dataclass
class ParseResult:
    when: dict
    warnings: list = field(default_factory=list)


# ---------------------------------------------------------------- normalisation / masking
NUM = r"-?\d+"
_WORD_NUMBERS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                 "ten": 10, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7, "8": 8, "9": 9, "10": 10}
_KINDS = r"(?:a\s+|an\s+)?transfers?,\s*(?:an?\s+)?mfs\s+cash-?outs?,\s*(?:a\s+)?card\s+payments?,?\s*(?:or|and)\s+" \
         r"(?:a\s+)?bill\s+payments?"
_ENUM_WORDS = sorted({v.lower() for vals in kw.ENUMS.values() for v in vals} |
                     {"students", "elderly", "expat family", "point of sale", "online"}, key=len, reverse=True)
_ITEM = (r"(?:the\s+number\s+" + NUM + r"|the\s+string\s+quote_[a-z]+|quote_[a-z]+|\d+-\d+|\d+\+|" + NUM +
         r"|true|false|null|" + "|".join(re.escape(w) for w in _ENUM_WORDS) + r")(?![\w+])")
_ITEM_SEP = r"(?:\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+)"
_LIST_RE = re.compile(_ITEM + r"(?:" + _ITEM_SEP + _ITEM + r")*")
_LIST_INTROS = [
    ("not_in", re.compile(r"\b(?:is|are|was|were)\s+none\s+of(?:\s+these|\s+the\s+following)?(?:\s+values)?"
                          r"\s*:?\s*")),
    ("contains_any", re.compile(r"\bcontains?\s+any\s+of\s+(?:these|the\s+following)(?:\s+words|\s+texts?)?,?\s*"
                                r"(?:ignoring|regardless\s+of)\s+(?:the\s+)?case\s*:?\s*")),
    ("in", re.compile(r"\b(?:is|are|was|were)\s+(?:one|any)\s+of(?:\s+these|\s+the\s+following)?(?:\s+values)?"
                      r"\s*:?\s*")),
]
_EMPTY_LIST_RE = re.compile(r"\b(?:is|are|was|were)\s+(none|one|any)\s+of\s+an\s+empty\s+list(?:\s+of\s+values)?"
                            r"(?:,?\s*which\s+is\s+(?:never|always)\s+true)?")
_EMPTY_GROUP_RE = re.compile(r"\b(all|any|any\s+one)\s+of\s+an\s+empty\s+list(?:\s+of\s+conditions)?"
                             r"(?:\s+(?:are|is)\s+(?:met|true))?(?:,?\s*which\s+is\s+(?:never|always)\s+true)?")
_CUR_IN_RE = re.compile(r",?\s*\(?\s*(?:including\s+(?:this|the\s+current)\s+(?:one|event|payment|transfer|cash-?out)|"
                        r"(?:this|the\s+current)\s+(?:one|event|payment|transfer|cash-?out)\s+(?:included|counted|"
                        r"also\s+counts|counts\s+too)|counting\s+(?:this|the\s+current)\s+(?:one|event))\s*\)?\s*,?")
_CUR_OUT_RE = re.compile(r",?\s*\(?\s*(?:(?:not\s+counting|excluding|without\s+counting)\s+(?:this|the\s+current)\s+"
                         r"(?:one|event|payment|transfer)|(?:this|the\s+current)\s+(?:one|event)\s+(?:not\s+included|"
                         r"excluded|does\s+not\s+count))\s*\)?\s*,?")


@dataclass
class _Ctx:
    quotes: dict
    lists: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)


def _mask_lists(s: str, ctx: _Ctx) -> str:
    def empty(m):
        op = "not_in" if m.group(1) == "none" else "in"
        tok = f"list_{chr(97 + len(ctx.lists))}"
        ctx.lists[tok] = []
        return f" op_{op} {tok} "

    s = _EMPTY_LIST_RE.sub(empty, s)
    for op, intro in _LIST_INTROS:
        pos = 0
        while True:
            m = intro.search(s, pos)
            if not m:
                break
            lm = _LIST_RE.match(s, m.end())
            if not lm:
                pos = m.end()
                continue
            items = re.split(_ITEM_SEP, lm.group(0))
            tok = f"list_{_alpha(len(ctx.lists))}"
            ctx.lists[tok] = [i.strip() for i in items if i.strip()]
            s = s[:m.start()] + f" op_{op} {tok} " + s[lm.end():]
            pos = m.start()
    return s


def _alpha(i: int) -> str:
    out = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        out = chr(97 + r) + out
    return out


def _normalise(cond: str, ctx: _Ctx) -> str:
    s = cond.replace("’", "'").replace("‘", "'")
    s = re.sub(r"\s+", " ", s).strip().lower()
    s = re.sub(r"\(?\s*with\s+both\s+ends(?:\s+of\s+the\s+window)?\s+included\s*\)?|\(\s*both\s+ends(?:\s+of\s+the"
               r"\s+window)?\s+included\s*\)", " ", s)
    s = _CUR_OUT_RE.sub(" excl_cur ", s)
    s = _CUR_IN_RE.sub(" incl_cur ", s)
    s = re.sub(r"\(\s*" + _KINDS + r"\s*\)", " outpay ", s)
    s = re.sub(_KINDS, " outpay ", s)
    s = re.sub(r"\btransfers?\s+or\s+(?:an?\s+)?mfs\s+cash-?outs?\b", " tr_or_mfs ", s)
    s = re.sub(r"\b(?:logins?\s+or\s+(?:a\s+)?transfers?|transfers?\s+or\s+(?:a\s+)?logins?|log(?:ged)?\s*-?\s*in\s+or\s+"
               r"(?:made\s+)?(?:a\s+)?transfers?|(?:made\s+)?transfers?\s+or\s+log(?:ged)?\s*-?\s*ins?|transferred\s+or\s+"
               r"logged\s+in|logged\s+in\s+or\s+transferred)\b", " login_or_tr ", s)
    s = re.sub(r"\b(?:transferred\s+or\s+cashed\s+out|cashed\s+out\s+or\s+transferred|mfs\s+cash-?outs?\s+or\s+"
               r"transfers?)\b", " tr_or_mfs ", s)
    s = re.sub(r"\bis\s+missing\s+or\s+null\b|\bis\s+null\s+or\s+missing\b", " is_missing_tok ", s)
    s = re.sub(r"\bor\s+more\b|\bor\s+greater\b|\bor\s+higher\b|\bor\s+above\b", " or_more ", s)
    s = re.sub(r"\bor\s+less\b|\bor\s+fewer\b|\bor\s+lower\b|\bor\s+below\b", " or_less ", s)
    s = re.sub(r"\bcity\s+or\s+district\b|\bdistrict\s+or\s+city\b", "city_or_district", s)
    s = re.sub(r"\bsuccess\s+or\s+failure\b", "success_or_failure", s)
    s = _EMPTY_GROUP_RE.sub(lambda m: " empty_all " if m.group(1) == "all" else " empty_any ", s)
    s = _mask_lists(s, ctx)
    s = re.sub(r"\(([^()]*)\)", r" \1 ", s)  # other parentheses: keep the words
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------- grouping
_SEP_RE = re.compile(r"\s*(;|:|,\s*and\s+|,\s*or\s+|,|\s+and\s+|\s+or\s+|\.\s+)\s*")
_LEAD_JUNK_RE = re.compile(r"^(?:and|also|then|on\s+top\s+of\s+(?:both|all)\s+of\s+(?:those|these|that|them)|"
                           r"on\s+top\s+of\s+(?:that|this)|in\s+addition|besides\s+that|as\s+well)\b[\s,]*")
_NOT_RE = re.compile(r"^(?:it\s+is|it's|it\s+was)\s+not\s+the\s+case\s+that\s+")
_LIST_OPENER_RE = re.compile(
    r"^(?:(?P<kind>all|any\s+one|any|at\s+least\s+one)\s+of\s+(?:these|the\s+following)"
    r"(?:\s+(?P<n1>two|three|four|five|six|\d+))?(?:\s+(?:things|conditions))?"
    r"|(?P<n2>two|three|four|five|six|seven|\d+)\s+(?:things|conditions)"
    r"(?:\s+(?:come\s+together|are\s+(?:all\s+)?true|hold|are\s+met|all\s+hold|apply))?)"
    r"(?:\s+(?:is|are)\s+(?:true|met)|\s+holds?|\s+applies|\s+apply)?$")


def _sep_kind(sep: str) -> str:
    sep = sep.strip()
    if sep in (",", ""):
        return ","
    if sep in (";", ".") or sep.startswith("."):
        return ";"
    if sep == ":":
        return ":"
    return "or" if sep.endswith("or") else "and"


class _Grouper:
    def __init__(self, s: str, ctx: _Ctx):
        parts = _SEP_RE.split(s)
        self.items = [p.strip() for p in parts[0::2]]
        self.seps = [_sep_kind(p) for p in parts[1::2]] + [None]
        self.i = 0
        self.ctx = ctx

    def done(self) -> bool:
        return self.i >= len(self.items)

    def sep(self):
        return self.seps[self.i - 1] if 0 < self.i <= len(self.seps) else None

    def top(self):
        node = self.seq()
        if not self.done():
            raise ParseError(f"unexpected text: {' '.join(self.items[self.i:])!r}")
        return node

    def seq(self, n: int | None = None, kind: str | None = None):
        nodes, joins = [self.item()], []
        while not self.done() and (n is None or len(nodes) < n):
            joins.append(self.sep())
            nodes.append(self.item())
        if kind is None:
            kinds = {j for j in joins if j in ("and", "or")}
            if len(kinds) > 1:
                self.ctx.warnings.append("mixed and/or without grouping words")
            kind = "any" if kinds == {"or"} else "all"
        if len(nodes) == 1 and n is None:
            return nodes[0]
        return {kind: nodes}

    def _next_or_ahead(self) -> bool:
        """At a ',' inside 'either': continue only if an 'or' comes before the next 'and'."""
        for j in range(self.i - 1, len(self.seps)):
            s = self.seps[j]
            if s == "or":
                return True
            if s in ("and", ";", ":", None):
                return False
        return False

    def item(self):
        if self.done():
            raise ParseError("condition ends too early")
        t = _LEAD_JUNK_RE.sub("", self.items[self.i]).strip()
        while True:
            t2 = _LEAD_JUNK_RE.sub("", t).strip()
            if t2 == t:
                break
            t = t2
        m = _NOT_RE.match(t)
        if m:
            self.items[self.i] = t[m.end():]
            return {"not": self.item()}
        if t.startswith("both "):
            self.items[self.i] = t[5:]
            a = self.item()
            if self.sep() != "and":
                raise ParseError("'both' without 'and'")
            return {"all": [a, self.item()]}
        if t.startswith("either "):
            self.items[self.i] = t[7:]
            nodes = [self.item()]
            while not self.done() and (self.sep() == "or" or (self.sep() == "," and self._next_or_ahead())):
                nodes.append(self.item())
            return {"any": nodes}
        if t in ("empty_all", "empty_any"):
            self.i += 1
            return {"all": []} if t == "empty_all" else {"any": []}
        m = _LIST_OPENER_RE.match(t)
        if m and self.seps[self.i] == ":":
            self.i += 1
            word = m.group("n1") or m.group("n2")
            n = _WORD_NUMBERS.get(word) if word else None
            kind = "any" if (m.group("kind") or "all").startswith(("any", "at")) else "all"
            if self.done():
                raise ParseError("empty list group")
            return self.seq(n=n, kind=kind) if n else {kind: self._rest_list()}
        leaf_text = t
        self.i += 1
        return parse_leaf(leaf_text, self.ctx)

    def _rest_list(self) -> list:
        nodes = [self.item()]
        while not self.done():
            nodes.append(self.item())
        return nodes


# ---------------------------------------------------------------- leaf: features
_WINDOW_RE = re.compile(r"\b(?:in|during|over|within)\s+the\s+(?:last\s+|past\s+|previous\s+|preceding\s+)?(\d+)\s+"
                        r"minutes?(?:\s+(?:before|prior\s+to|leading\s+up\s+to)\s+(?:this|the\s+current|it)"
                        r"(?:\s+(?:one|event|payment|transfer|transaction|cash-?out|card\s+payment|bill\s+payment|"
                        r"login))?)?|\b(\d+)\s+minutes?\s+before\s+(?:this|the\s+current)(?:\s+(?:one|event|payment|"
                        r"transfer|transaction))?")
_TYPE_CUES = [
    ("outpay", OUT4, None),
    ("outgoing payments?", OUT4, None),
    ("tr_or_mfs", frozenset({"TRANSFER", "MFS_CASHOUT"}), None),
    ("login_or_tr", frozenset({"LOGIN", "TRANSFER"}), None),
    (r"fail(?:ed)?\s+(?:to\s+)?log\s*-?\s*in|failed\s+log\s*-?\s*ins?|unsuccessful\s+log\s*-?\s*ins?|"
     r"log\s*-?\s*ins?\s+that\s+failed|log\s*-?\s*in\s+failed", frozenset({"LOGIN"}), "failed"),
    (r"successful(?:ly)?\s+log|log\s*-?\s*ged\s+in\s+successfully|log\s*-?\s*ins?\s+that\s+worked|"
     r"log\s*-?\s*in\s+(?:worked|succeeded)|last\s+logged\s+in|latest\s+login", frozenset({"LOGIN"}), "success"),
    (r"log\s*-?\s*(?:ged\s+)?ins?\b|logins?\b", frozenset({"LOGIN"}), None),
    (r"sim\b", frozenset({"SIM_SWAP"}), None),
    (r"password", frozenset({"PASSWORD_RESET"}), None),
    (r"device\s+change|changed\s+(?:the|their|his|her)\s+device|moved\s+(?:the|their)\s+account|"
     r"switched\s+(?:to\s+a\s+new\s+)?device", frozenset({"DEVICE_CHANGE"}), None),
    (r"mfs|cash(?:ed)?\s*-?\s*outs?|cashouts?", frozenset({"MFS_CASHOUT"}), None),
    (r"card\s+payments?|card\s+transactions?|card\s+txns?", frozenset({"CARD_TXN"}), None),
    (r"bill\s+payments?|\bbills?\b", frozenset({"BILL_PAY"}), None),
    (r"transfers?\b|transferred", frozenset({"TRANSFER"}), None),
]
_TYPE_CUES = [(re.compile(r"\b(?:" + rx + r")"), types, flt) for rx, types, flt in _TYPE_CUES]
_DISTINCT_FIELDS = [(r"agents?", "agent_id"), (r"devices?", "device_id"),
                    (r"customers?|people|persons|users", "customer.id"),
                    (r"accounts?|senders?|payers?", "account_id")]
_KEY_CUES = [(r"\b(?:same|this|the|that)\s+card\b|card's", "card_id"),
             (r"\b(?:same|this|the|that)\s+device\b|device's", "device_id"),
             (r"\b(?:same|this|the|that)\s+payee\b|payee's|to\s+this\s+payee", "counterparty.account_id"),
             (r"\b(?:same|this|the|that)\s+account\b|account's", "account_id"),
             (r"\b(?:same|this|the)\s+customer\b|customer's|\bthey\b|\btheir\b", "customer.id")]
_LATEST_RE = re.compile(r"\b(?:latest|last|most\s+recent|previous|earlier)\b")
_MINS_SINCE_RE = re.compile(r"\bminutes?\s+ago\b|\bminutes?\s+(?:have\s+)?(?:passed\s+)?since\b|"
                            r"\bminutes?\s+(?:had\s+)?passed\b")


def _feature_descriptor(t: str) -> dict | None:
    types, flt = None, None
    for rx, ty, f in _TYPE_CUES:
        if rx.search(t):
            types, flt = ty, f
            break
    if types is None:
        return None
    window = None
    m = _WINDOW_RE.search(t)
    if m:
        window = int(m.group(1) or m.group(2))
    if re.search(r"\bat\s+least\s+10000\b|\b10000\s+taka\s+or_more\b|\b10000\s+or_more\b", t):
        flt = "big10000"
    elif re.search(r"\b100\s+(?:taka\s+)?or_less\b|\bat\s+most\s+100\b|\bno\s+more\s+than\s+100\b", t):
        flt = "small100"
    elif types == frozenset({"TRANSFER"}) and re.search(r"never\s+paid|new\s+payees?|not\s+paid\s+before", t):
        flt = "newpayee"
    if re.search(r"\b(?:different|distinct|separate|unique)\b", t):
        agg = "distinct"
    elif re.search(r"\b(?:total|sum|added\s+up|altogether|combined|in\s+all)\b", t):
        agg = "sum"
    elif re.search(r"\b(?:largest|biggest|highest|maximum|max|single\s+largest)\b", t):
        agg = "max"
    elif window is None and _MINS_SINCE_RE.search(t):
        agg = "mins_since"
    elif window is None and _LATEST_RE.search(t) and re.search(r"\b(?:memo|method|new\s+device|device\s+after)\b", t):
        agg = "latest"
    elif window is not None:
        agg = "count"
    else:
        return None
    fld = None
    if agg == "distinct":
        rest = re.split(r"\b(?:different|distinct|separate|unique)\b", t, maxsplit=1)[1]
        for rx, f in _DISTINCT_FIELDS:
            if re.match(r"\s*(?:mfs\s+)?(?:" + rx + r")\b", rest):
                fld = f
                break
    elif agg == "latest":
        fld = "memo" if "memo" in t else "method" if "method" in t else "new_device_id"
    key = None
    for rx, k in _KEY_CUES:
        if re.search(rx, t):
            key = k
            break
    cur = True if "incl_cur" in t else False if "excl_cur" in t else None
    return {"types": types, "flt": flt, "agg": agg, "window": window, "field": fld, "key": key, "cur": cur}


def _match_feature(d: dict, ctx: _Ctx) -> str | None:
    def base(name, s, ignore_window=False):
        flt = kw.FEATURE_FILTERS.get(name, (None,))[0]
        return (s.types == d["types"] and s.agg == d["agg"] and flt == d["flt"]
                and (ignore_window or s.window == d["window"])
                and (d["field"] is None or s.field == d["field"]))

    cands = [n for n, s in FEATURES.items() if base(n, s)]
    if not cands:
        if d["window"] is None:
            return None
        near = sorted(n for n, s in FEATURES.items() if base(n, s, ignore_window=True))
        if not near:
            return None
        stem = re.sub(r"_\d+m(?:_inc)?$", "", near[-1][2:])
        return f"unknown.{stem}_{d['window']}m"
    for attr, getter in (("key", lambda s: s.key), ("cur", lambda s: s.cur)):
        if len(cands) > 1 and d[attr] is not None:
            narrowed = [n for n in cands if getter(FEATURES[n]) == d[attr]]
            cands = narrowed or cands
    if len(cands) > 1:
        no_cur = [n for n in cands if not FEATURES[n].cur]
        cands = no_cur or cands
        if len(cands) > 1:
            ctx.warnings.append(f"ambiguous feature {sorted(cands)}")
    return sorted(cands)[0]


# ---------------------------------------------------------------- leaf: built-ins and event fields
_PLAIN_TYPES = [("mfs cash-?outs?|cash-?outs?", "MFS_CASHOUT"), ("card payments?", "CARD_TXN"),
                ("bill payments?", "BILL_PAY"), ("salary credits?", "SALARY_CREDIT"),
                ("incoming remittances?|remittances?", "REMITTANCE_IN"), ("sim swaps?", "SIM_SWAP"),
                ("password resets?", "PASSWORD_RESET"), ("device changes?", "DEVICE_CHANGE"),
                ("beneficiary adds?", "BENEFICIARY_ADD"), ("analyst verdicts?", "ANALYST_VERDICT"),
                ("logins?", "LOGIN"), ("transfers?", "TRANSFER")]

# (regex, fact) in priority order; the first match wins.
_LEXICON = [
    (r"never\s+paid|new\s+payee|not\s+paid\s+(?:this\s+payee\s+)?before|paid\s+(?:this\s+payee\s+)?before|"
     r"first\s+time\s+paying", "counterparty.is_new"),
    (r"fraudster|confirmed\s+(?:as\s+)?fraud|confirmed\s+(?:this|the)\s+payee", "counterparty.confirmed_fraud"),
    (r"beneficiar|saved\s+(?:this|the)\s+payee|added\s+(?:this|the)\s+payee", "counterparty.mins_since_beneficiary_add"),
    (r"date\s+(?:this|the)\s+customer\s+first\s+paid|first[-\s]seen\s+date|date\s+.*first\s+paid",
     "event.counterparty.first_seen"),
    (r"first\s+paid|days\s+since\s+.*first", "counterparty.first_seen_days"),
    (r"percent|per\s+cent|%|percentage", "txn.amount_pct_of_monthly_avg"),
    (r"average\s+monthly|monthly\s+average", "event.customer.avg_monthly_out"),
    (r"balance|could\s+still\s+spend|can\s+still\s+spend|available\s+to\s+spend|available\s+funds",
     "account.balance"),
    (r"event\s+type|type\s+of\s+(?:the\s+)?event|\b(?:event|it)\s+is\s+(?:not\s+)?an?\s+(?:" +
     "|".join(p for p, _ in _PLAIN_TYPES) + r")\b", "event.type"),
    (r"\bhour\b|o'clock|dhaka\s+clock", "txn.hour"),
    (r"account\s+(?:was|is|has\s+been)\s+opened|account\s+age|opened\s+.*days|days\s+old",
     "event.customer.account_age_days"),
    (r"last\s+active|inactive", "event.customer.last_active_days"),
    (r"\bhome\b", "HOME"),
    (r"\baged?\b|age\s+band", "event.customer.age_band"),
    (r"segment|\bstudents?\b|salaried|business\s+customer|\belderly\b|expat|general\s+customer",
     "event.customer.segment"),
    (r"\brail\b|sent\s+(?:by|over|via|through)\s+(?:npsb|beftn|rtgs|internal)|\b(?:npsb|beftn|rtgs)\b|"
     r"internal\s+transfer", "event.rail"),
    (r"entry\s+mode|used\s+online|\bonline\b|point\s+of\s+sale|\bpos\b|in\s+person|card\s+was\s+(?:used|present)",
     "event.entry_mode"),
    (r"merchant's\s+country|merchant\s+country|country\s+of\s+the\s+merchant", "event.merchant.country"),
    (r"merchant's\s+category|merchant\s+category|category\s+of\s+the\s+merchant|merchant\s+sells",
     "event.merchant.category"),
    (r"\bmerchant\b", "event.merchant.id"),
    (r"bill(?:er)?\s+category|kind\s+of\s+bill|type\s+of\s+bill|bill\s+type", "event.biller_category"),
    (r"remittance\s+came\s+from|source\s+country|country\s+the\s+remittance|remittance\s+country",
     "event.source_country"),
    (r"paid\s+the\s+salary|salary\s+source|source\s+of\s+the\s+salary|salary\s+was\s+paid\s+by|\bsource\b",
     "event.source"),
    (r"beneficiary's\s+account|saved\s+payee's\s+account", "event.beneficiary.account_id"),
    (r"beneficiary's\s+bank|saved\s+payee's\s+bank", "event.beneficiary.bank"),
    (r"beneficiary's\s+name|saved\s+payee's\s+name", "event.beneficiary.name"),
    (r"payee's\s+account|payee\s+account|account\s+of\s+the\s+payee", "event.counterparty.account_id"),
    (r"payee's\s+bank|bank\s+of\s+the\s+payee|payee\s+bank", "event.counterparty.bank"),
    (r"payee's\s+name|name\s+of\s+the\s+payee|payee\s+is\s+named|payee\s+name", "event.counterparty.name"),
    (r"\bmemo\b|note\s+the\s+customer\s+wrote|free\s+text", "event.memo"),
    (r"\bagent\b", "event.agent_id"),
    (r"old\s+device|device\s+before\s+the\s+change", "event.old_device_id"),
    (r"new\s+device|device\s+after\s+the\s+change", "event.new_device_id"),
    (r"\bdevice\b", "event.device_id"),
    (r"\bcard\b", "event.card_id"),
    (r"reset\s+method|\bmethod\b|how\s+the\s+password\s+was\s+reset", "event.method"),
    (r"log\s*-?\s*in\s+(?:worked|succeeded|failed|was\s+successful)|\bsuccess\b", "event.success"),
    (r"\bverdict\b", "event.verdict"),
    (r"ref(?:erenced)?\s+seq|seq\s+of\s+the\s+earlier", "event.ref_seq"),
    (r"place|location|\bgeo\b|where\s+(?:this|the)\s+(?:event|payment|transfer)|made\s+(?:in|from|at)\s+quote_",
     "event.geo"),
    (r"customer's\s+id|customer\s+id|the\s+customer\s+is\s+quote_", "event.customer.id"),
    (r"account\s+id|own\s+account|the\s+account\s+is\s+quote_", "event.account_id"),
    (r"\bamount\b|\btaka\b", "event.amount"),
]
_LEXICON = [(re.compile(rx), f) for rx, f in _LEXICON]

_ENUM_VALUE_RES = {
    "event.rail": [(r"\bnpsb\b", "NPSB"), (r"\bbeftn\b", "BEFTN"), (r"\brtgs\b", "RTGS"), (r"\binternal\b", "INTERNAL")],
    "event.entry_mode": [(r"\bonline\b", "ONLINE"), (r"point\s+of\s+sale|\bpos\b|in\s+person|card\s+was\s+present",
                                                     "POS")],
    "event.customer.segment": [(r"\bstudents?\b", "STUDENT"), (r"\bsalaried\b", "SALARIED"),
                               (r"\bbusiness\b", "BUSINESS"), (r"\belderly\b", "ELDERLY"),
                               (r"\bexpat", "EXPAT_FAMILY"), (r"\bgeneral\b", "GENERAL")],
    "event.verdict": [(r"\bfraud\b", "FRAUD"), (r"\blegit\b", "LEGIT")],
    "event.type": [(r"\b(?:" + p + r")\b", v) for p, v in _PLAIN_TYPES],
}


def _age_band(t: str) -> str | None:
    if re.search(r"\b60\s*(?:\+|or_more|or\s+older|and\s+(?:over|above))", t):
        return "60+"
    m = re.search(r"\b(\d+)\s*(?:-|to)\s*(\d+)\b", t)
    if m and f"{m.group(1)}-{m.group(2)}" in kw.ENUMS["event.customer.age_band"]:
        return f"{m.group(1)}-{m.group(2)}"
    return None


def _enum_value(fact: str, t: str):
    for rx, v in _ENUM_VALUE_RES.get(fact, []):
        if re.search(rx, t):
            return v
    return None


def _lexicon_fact(t: str) -> str | None:
    for rx, fact in _LEXICON:
        if rx.search(t):
            return fact
    return None


_UNDEFINED_RE = re.compile(r"\b(?:score|rating|risk\s+level|risk|probability|likelihood|trust\s+level|reputation)\b")


def _snake(t: str) -> str:
    subj = re.split(r"\b(?:is|are|was|were|has|have|had|equals?|op_\w+|is_missing_tok|contains?)\b", t)[0]
    subj = re.sub(r"\b(?:the|this|that|a|an|its|their|customer's|customer|event's|of|whether|it's)\b", " ", subj)
    words = re.findall(r"[a-z][a-z0-9]*", subj)
    return "_".join(words[:5]) or "undefined"


# ---------------------------------------------------------------- leaf: operator and value
_BOOL_FACTS = {"counterparty.is_new", "counterparty.confirmed_fraud", "txn.geo_is_home", "event.success"}
_CMP_RES = [
    ("gte", re.compile(r"\bat\s+least\s+(?:the\s+number\s+)?(" + NUM + r")\b")),
    ("lte", re.compile(r"\b(?:no\s+more\s+than|at\s+most|not\s+more\s+than)\s+(" + NUM + r")\b")),
    ("gte", re.compile(r"(?<![\w-])(" + NUM + r")\b(?:\s+[a-z']+){0,3}?\s+or_more\b")),
    ("lte", re.compile(r"(?<![\w-])(" + NUM + r")\b(?:\s+[a-z']+){0,3}?\s+or_less\b")),
    ("gt", re.compile(r"\b(?:more|greater|higher|larger|bigger)\s+than\s+(" + NUM + r")\b")),
    ("lt", re.compile(r"\b(?:less|fewer|lower|smaller)\s+than\s+(" + NUM + r")\b")),
]
_NEQ_RE = re.compile(r"\b(?:is|are|was|were)\s+(?:not\s+equal\s+to|something\s+other\s+than|different\s+from|"
                     r"anything\s+other\s+than)\s+(.*)$")
_INTRINSIC_RE = re.compile(r"\b(?:of|for|worth|each\s+of)?\s*(?:at\s+least\s+10000|10000\s+taka\s+or_more|"
                           r"10000\s+or_more|100\s+taka\s+or_less|100\s+or_less|at\s+most\s+100|no\s+more\s+than\s+100)"
                           r"(?:\s+taka)?(?:\s+each)?\b")


def _scalar(item: str, fact: str, ctx: _Ctx):
    item = item.strip()
    m = re.fullmatch(r"the\s+number\s+(" + NUM + r")", item)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"(?:the\s+string\s+)?(quote_[a-z]+)", item)
    if m:
        if m.group(1) not in ctx.quotes:
            raise ParseError(f"unknown quote token {m.group(1)}")
        return ctx.quotes[m.group(1)]
    if re.fullmatch(NUM, item):
        return int(item)
    if item in ("true", "false"):
        return item == "true"
    if item == "null":
        return None
    if fact == "event.customer.age_band":
        band = _age_band(item)
        if band:
            return band
    v = _enum_value(fact, item)
    if v is not None:
        return v
    for vals in kw.ENUMS.values():
        for e in vals:
            if e.lower() == item:
                return e
    raise ParseError(f"cannot read value {item!r}")


def _value_after(rest: str, fact: str, ctx: _Ctx):
    rest = rest.strip()
    if fact == "event.customer.age_band" and not rest.startswith(("the ", "quote_")):
        band = _age_band(rest)
        if band:
            return band
    m = re.match(r"(the\s+number\s+" + NUM + r"|(?:the\s+string\s+)?quote_[a-z]+|" + NUM + r"|true|false|null)\b",
                 rest)
    if m:
        return _scalar(m.group(1), fact, ctx)
    v = _enum_value(fact, rest)
    if v is not None:
        return v
    return _scalar(rest.split(" ")[0] if rest else rest, fact, ctx)


def _bool_value(fact: str, t: str) -> bool:
    explicit = re.findall(r"\b(true|false)\b", t)
    if explicit:
        return explicit[-1] == "true"
    if fact == "counterparty.is_new":
        return not re.search(r"\b(?:has|have|had)\s+(?:already\s+)?paid\b(?!.*never)|already\s+paid", t)
    if fact == "txn.geo_is_home":
        return not re.search(r"\bnot\b|\baway\s+from\b|\boutside\b", t)
    if fact == "event.success":
        return not re.search(r"\bfail|unsuccessful|did\s+not\s+work\b", t)
    return not re.search(r"\bnot\b|\bnever\b", t)


def parse_leaf(t: str, ctx: _Ctx) -> dict:
    t = t.strip().rstrip(".").strip()
    if not t:
        raise ParseError("empty condition part")
    fact = None
    d = _feature_descriptor(t)
    strong = _lexicon_fact(t)
    if d is not None and d["window"] is not None:
        fact = _match_feature(d, ctx) or strong
    elif strong in ("counterparty.is_new", "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add",
                  "counterparty.first_seen_days", "event.counterparty.first_seen", "txn.amount_pct_of_monthly_avg",
                  "account.balance", "event.customer.account_age_days", "event.customer.last_active_days"):
        fact = strong
    elif d is not None:
        fact = _match_feature(d, ctx)
        if fact is None:
            fact = strong
    else:
        fact = strong
    if fact == "HOME":
        fact = "event.customer.home_geo" if re.search(r"quote_[a-z]+|op_\w+|is_missing_tok", t) else "txn.geo_is_home"
    if fact is not None and not fact.startswith("unknown.") and _UNDEFINED_RE.search(t):
        fact = None  # "risk score", "fraud rating", ...: not in the keyword table
    if fact is None:
        fact = f"unknown.{_snake(t)}"
        ctx.warnings.append(f"no keyword for {t!r}")
    body = _WINDOW_RE.sub(" ", t)
    if fact in kw.INTRINSIC_NUMBERS:
        body = _INTRINSIC_RE.sub(" ", body)
    opv = _op_value(fact, body, ctx)
    if opv["op"] in ("gt", "gte", "lt", "lte") and kw.FACT_TYPES.get(fact, "int") != "int":
        ctx.warnings.append(f"numeric compare on {fact}: read as an undefined fact")
        fact = f"unknown.{_snake(t)}"
    return {"fact": fact, **opv}


def _op_value(fact: str, t: str, ctx: _Ctx) -> dict:
    if "is_missing_tok" in t:
        return {"op": "is_missing"}
    m = re.search(r"\bop_(in|not_in|contains_any)\s+(list_[a-z]+)", t)
    if m:
        items = ctx.lists[m.group(2)]
        return {"op": m.group(1), "value": [_scalar(i, fact, ctx) for i in items]}
    m = _NEQ_RE.search(t)
    if m:
        return {"op": "neq", "value": _value_after(m.group(1), fact, ctx)}
    if fact == "event.customer.age_band":
        band = _age_band(t)
        if band:
            return {"op": "eq", "value": band}
    m = re.search(r"\bthe\s+(number\s+" + NUM + r"|string\s+quote_[a-z]+)\b", t)
    if m:
        return {"op": "eq", "value": _scalar("the " + m.group(1), fact, ctx)}
    for op, rx in _CMP_RES:
        m = rx.search(t)
        if m:
            return {"op": op, "value": int(m.group(1))}
    if fact in _BOOL_FACTS:
        return {"op": "eq", "value": _bool_value(fact, t)}
    v = _enum_value(fact, t)
    if v is not None:
        return {"op": "eq", "value": v}
    m = QUOTE_TOKEN_RE.search(t)
    if m:
        return {"op": "eq", "value": _scalar(m.group(0).lower(), fact, ctx)}
    m = re.search(r"\b(true|false|null)\b", t)
    if m:
        return {"op": "eq", "value": _scalar(m.group(1), fact, ctx)}
    m = re.search(r"\b(?:is|equals?|is\s+equal\s+to|is\s+exactly|of)\s+(" + NUM + r")\b", t)
    if m:
        return {"op": "eq", "value": int(m.group(1))}
    nums = re.findall(r"(?<![\w-])(" + NUM + r")\b", t)
    if len(nums) == 1:  # "was last active 0 days before tonight"
        return {"op": "eq", "value": int(nums[0])}
    raise ParseError(f"cannot find an operator in {t!r}")


# ---------------------------------------------------------------- entry points
def parse_condition(text: str) -> ParseResult:
    o = extract(text)
    ctx = _Ctx(quotes=o.quotes)
    s = _normalise(o.condition, ctx)
    if not s:
        raise ParseError("no condition text")
    when = _Grouper(s, ctx).top()
    return ParseResult(when=when, warnings=ctx.warnings)


def parse_rule(text: str) -> dict:
    """Full compiled rule {when, then, stop} (outcome from outcome.extract). Raises ParseError."""
    o = extract(text)
    if o.decision is None or o.reason is None:
        raise ParseError("outcome words not found")
    res = parse_condition(text)
    return {"when": res.when, "then": o.then(), "stop": bool(o.stop)}
