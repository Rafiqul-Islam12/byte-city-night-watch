"""Per-session state, ordering buffer, gap timeout, idempotency (SPEC §2)."""
from __future__ import annotations

import asyncio
import json
import time

from app import engine

DEFAULT_GAP_MS = 1500
_BG: set = set()  # strong refs so background tasks are not garbage-collected


def _spawn(coro) -> asyncio.Task:
    t = asyncio.ensure_future(coro)
    _BG.add(t)
    t.add_done_callback(_BG.discard)
    return t


def payload_key(ev: dict) -> str:
    """Canonical JSON of the event without received_at."""
    return json.dumps({k: v for k, v in ev.items() if k != "received_at"},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def err(code: str, status: int = 409) -> tuple[int, dict]:
    return status, {"error": code}


class Session:
    def __init__(self, session_id: str, config: dict):
        self.id = session_id
        self.config = config
        self.account_ids = {a["account_id"] for a in config.get("accounts", [])}
        gap = config.get("gap_timeout_ms")
        self.gap_s = (gap if type(gap) is int else DEFAULT_GAP_MS) / 1000.0
        self.next_seq = 1
        self.results: dict[int, tuple[int, dict, str]] = {}
        # seq -> (event, key, future, arrival monotonic time)
        self.pending: dict[int, tuple[dict, str, asyncio.Future, float]] = {}
        self.given_up: set[int] = set()
        self.lock = asyncio.Lock()
        self._gap_task: asyncio.Task | None = None
        self._gap_deadline: float | None = None
        self.ruleset = None  # compiled live ruleset (engine state follows in P2)

    # ---------- arrival ----------
    async def submit(self, ev: dict) -> tuple[int, dict]:
        """Called after validation. No awaits before the event is registered (atomic in asyncio)."""
        seq = ev["seq"]
        key = payload_key(ev)
        if seq in self.results:
            status, body, stored_key = self.results[seq]
            if stored_key == key:
                return status, body
            return err("PAYLOAD_MISMATCH")
        if seq in self.pending:
            _, stored_key, fut, _ = self.pending[seq]
            if stored_key != key:
                return err("PAYLOAD_MISMATCH")
            return await asyncio.shield(fut)
        if seq < self.next_seq:
            return err("STALE_SEQ")
        fut = asyncio.get_running_loop().create_future()
        self.pending[seq] = (ev, key, fut, time.monotonic())
        if seq == self.next_seq:
            _spawn(self.drain())
        else:
            self._update_gap_timer()
        return await asyncio.shield(fut)

    # ---------- processing ----------
    async def drain(self) -> None:
        async with self.lock:
            await self._drain_locked()

    async def _drain_locked(self) -> None:
        while self.next_seq in self.pending:
            seq = self.next_seq
            ev, key, fut, _ = self.pending[seq]
            try:
                status, body = await engine.process_event(self, ev)
            except Exception:
                status, body = engine.fallback_response(ev)
            self.results[seq] = (status, body, key)
            del self.pending[seq]
            self.next_seq = seq + 1
            if not fut.done():
                fut.set_result((status, body))
        self._update_gap_timer()

    # ---------- gap timer ----------
    def _waiting_on_gap(self) -> bool:
        return bool(self.pending) and self.next_seq not in self.pending

    def _update_gap_timer(self) -> None:
        if not self._waiting_on_gap():
            self._cancel_gap_timer()
            return
        # Measured from when the earliest still-waiting event first had to wait.
        deadline = min(p[3] for p in self.pending.values()) + self.gap_s
        if self._gap_task is not None and not self._gap_task.done() and self._gap_deadline == deadline:
            return
        self._cancel_gap_timer()
        self._gap_deadline = deadline
        self._gap_task = _spawn(self._gap_fire(deadline))

    def _cancel_gap_timer(self) -> None:
        if self._gap_task is not None and not self._gap_task.done() \
                and self._gap_task is not asyncio.current_task():
            self._gap_task.cancel()
        self._gap_task = None
        self._gap_deadline = None

    async def _gap_fire(self, deadline: float) -> None:
        try:
            await asyncio.sleep(max(0.0, deadline - time.monotonic()))
        except asyncio.CancelledError:
            return
        async with self.lock:
            if self._gap_task is asyncio.current_task():
                self._gap_task = None
                self._gap_deadline = None
            if not self._waiting_on_gap():
                self._update_gap_timer()
                return
            lowest = min(self.pending)
            for s in range(self.next_seq, lowest):
                if s not in self.results:
                    self.given_up.add(s)
            self.next_seq = lowest
            await self._drain_locked()


SESSIONS: dict[str, Session] = {}


def get(session_id: str) -> Session | None:
    return SESSIONS.get(session_id)


def get_or_create(ev: dict) -> Session:
    """SESSION_START creates the session (synchronous, so concurrent starts are safe)."""
    s = SESSIONS.get(ev["session_id"])
    if s is None:
        s = Session(ev["session_id"], ev["config"])
        s.next_seq = ev["seq"]
        SESSIONS[ev["session_id"]] = s
    return s


def reset() -> None:
    SESSIONS.clear()
