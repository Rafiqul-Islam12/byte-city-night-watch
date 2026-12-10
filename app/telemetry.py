"""Bounded in-memory stats for the dashboard. Never affects /decide answers.

record() is scheduled by /decide AFTER its response is computed (loop.call_soon) and swallows every error.
Everything here is read-only for /ui-api/*.
"""
from __future__ import annotations

import json
import time
from collections import Counter, deque

MAXLEN = 2000
EVENTS: deque = deque(maxlen=MAXLEN)      # one entry per /decide request
RULE_TEXTS: dict[str, dict] = {}          # session_id -> latest accepted English ruleset
_SEEN: dict[str, set] = {}                # session_id -> seqs already answered (duplicate detection)
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}


def record(raw: bytes, status: int, body, latency_ms: float) -> None:
    try:
        try:
            ev = json.loads(raw)
        except Exception:
            ev = None
        if not isinstance(ev, dict):
            ev = {"_raw": raw[:300].decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)[:300]}
        sid = ev.get("session_id") if isinstance(ev.get("session_id"), str) else None
        seq = ev.get("seq") if type(ev.get("seq")) is int else None
        typ = ev.get("type") if isinstance(ev.get("type"), str) else None
        dup = False
        if sid is not None and seq is not None and status in (200, 422):
            seen = _SEEN.setdefault(sid, set())
            dup = seq in seen
            seen.add(seq)
            if len(_SEEN) > 500:
                _SEEN.pop(next(iter(_SEEN)))
        if status == 200 and not dup and sid is not None:
            rules = (ev.get("config") or {}).get("rules") if typ == "SESSION_START" else \
                ev.get("rules") if typ == "RULES_UPDATE" else None
            if isinstance(rules, dict):
                RULE_TEXTS[sid] = rules
                if len(RULE_TEXTS) > 200:
                    RULE_TEXTS.pop(next(iter(RULE_TEXTS)))
        EVENTS.append({"id": time.time_ns(), "t": time.time(), "session_id": sid, "seq": seq, "type": typ,
                       "status": status, "body": body, "request": ev, "latency_ms": round(latency_ms, 2),
                       "duplicate": dup, "error": body.get("error") if isinstance(body, dict) else None,
                       "decision": body.get("decision") if isinstance(body, dict) else None})
    except Exception:
        pass


def _pct(sorted_vals, p):
    if not sorted_vals:
        return None
    return sorted_vals[min(len(sorted_vals) - 1, int(len(sorted_vals) * p))]


def overview(sessions: dict, compile_log) -> dict:
    evs = list(EVENTS)
    fresh = [e for e in evs if not e["duplicate"]]
    decisions = Counter(e["decision"] for e in fresh if e["decision"])
    reasons = Counter(r for e in fresh if e["decision"] and e["decision"] != "ACK"
                      for r in (e["body"].get("reason_codes") or []))
    errors = Counter(f"{e['status']} {e['error']}" for e in fresh if e["error"])
    protected = sum(e["request"].get("amount", 0) for e in fresh
                    if e["type"] in MONEY_OUT and e["decision"] in ("HOLD", "DECLINE")
                    and type(e["request"].get("amount")) is int)
    lat = sorted(e["latency_ms"] for e in evs)
    now = time.time()
    per_min = Counter(int((now - e["t"]) // 60) for e in evs if now - e["t"] < 1800)
    frozen = open_holds = live = 0
    for s in list(sessions.values()):
        night = getattr(s, "night", None)
        if night is None:
            continue
        frozen += len(night.frozen)
        open_holds += sum(1 for h in night.holds.values() if h.open)
        live += 0 if _ended(s) else 1
    sources = Counter(_source_group(r.get("source")) for r in list(compile_log))
    return {"events": len(fresh), "requests": len(evs), "live_nights": live, "sessions": len(sessions),
            "decisions": {k: decisions.get(k, 0) for k in ("APPROVE", "HOLD", "DECLINE", "ACK")},
            "taka_protected": protected, "frozen_accounts": frozen, "open_holds": open_holds,
            "p50_ms": _pct(lat, 0.5), "p95_ms": _pct(lat, 0.95),
            "compiler_sources": {k: sources.get(k, 0) for k in ("parser", "llm", "cache", "failed")},
            "events_per_min": [{"min_ago": m, "count": per_min.get(m, 0)} for m in range(29, -1, -1)],
            "reason_codes": dict(reasons.most_common(12)), "error_codes": dict(errors.most_common(12))}


def _source_group(src) -> str:
    if not src:
        return "failed"
    if src.startswith("parser"):
        return "parser"
    if src == "cache":
        return "cache"
    return "llm"


def _ended(s) -> bool:
    night = getattr(s, "night", None)
    return bool(night and night.history and night.history[-1].type == "SESSION_END")


def events(session=None, typ=None, decision=None, limit=200) -> list:
    out = []
    for e in reversed(EVENTS):
        if session and e["session_id"] != session:
            continue
        if typ and e["type"] != typ:
            continue
        if decision and (e["decision"] or f"{e['status']}") != decision and e["error"] != decision:
            continue
        out.append(e)
        if len(out) >= limit:
            break
    return out


def session_list(sessions: dict) -> list:
    out = []
    for sid, s in list(sessions.items()):
        out.append({"session_id": sid, "next_seq": s.next_seq, "processed": len(s.results),
                    "waiting": len(s.pending), "given_up": len(s.given_up), "ended": _ended(s)})
    return out


def session_detail(s) -> dict:
    sid = s.id
    mine = [e for e in EVENTS if e["session_id"] == sid]
    timeline = []
    for e in mine:
        if e["status"] == 400:
            kind = "invalid"
        elif e["duplicate"]:
            kind = "duplicate"
        elif e["error"] in ("STALE_SEQ", "PAYLOAD_MISMATCH"):
            kind = "rejected"
        elif e["latency_ms"] > 150:
            kind = "waited"
        else:
            kind = "processed"
        timeline.append({"seq": e["seq"], "type": e["type"], "kind": kind, "status": e["status"],
                         "decision": e["decision"], "error": e["error"], "latency_ms": e["latency_ms"]})
    for g in sorted(s.given_up):
        timeline.append({"seq": g, "type": None, "kind": "given_up", "status": None, "decision": None,
                         "error": None, "latency_ms": None})
    timeline.sort(key=lambda x: (x["seq"] if x["seq"] is not None else 10**9))
    night = getattr(s, "night", None)
    opening = {a["account_id"]: a["balance"] for a in s.config.get("accounts", [])}
    series = {a: [{"seq": 1, "balance": b}] for a, b in opening.items()}
    for e in sorted((e for e in mine if not e["duplicate"] and isinstance(e["body"], dict)
                     and type(e["body"].get("balance_after")) is int), key=lambda e: e["seq"] or 0):
        acct = e["request"].get("account_id")
        if acct in series:
            series[acct].append({"seq": e["seq"], "balance": e["body"]["balance_after"]})
    holds, frozen, available = [], [], {}
    if night is not None:
        holds = [{"seq": q, "account_id": h.account_id, "amount": h.amount, "receiver": h.receiver,
                  "open": h.open} for q, h in sorted(night.holds.items())]
        frozen = sorted(night.frozen)
        available = dict(night.available)
    return {"session_id": sid, "timeline": timeline, "balances": series, "available": available,
            "holds": holds, "frozen": frozen, "confirmed_fraud": sorted(night.confirmed_fraud) if night else []}


def rules_view(s) -> dict:
    rs = getattr(s, "ruleset", None) or {}
    texts = {r.get("id"): r for r in (RULE_TEXTS.get(s.id) or {}).get("rules", []) if isinstance(r, dict)}
    report = {r.get("id"): r for r in rs.get("compile_report", []) or []}
    out = []
    for rid, r in texts.items():
        comp = next((c for c in rs.get("rules", []) if c.get("id") == rid), None)
        rec = report.get(rid) or {}
        out.append({"id": rid, "priority": r.get("priority"), "enabled": r.get("enabled"), "text": r.get("text"),
                    "compiled": {k: comp[k] for k in ("when", "then", "stop")} if comp else None,
                    "source": rec.get("source") or ("fixture" if comp else None), "verified": rec.get("verified")})
    return {"session_id": s.id, "version": rs.get("version"), "default": rs.get("default"), "rules": out}
