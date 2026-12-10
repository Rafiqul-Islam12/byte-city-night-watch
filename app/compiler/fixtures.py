"""FixtureCompiler: exact compiled rules of Night 0, keyed by exact rule text.

Used by tests and when NIGHTWATCH_COMPILER=fixture. Unknown text -> CompilationFailed.
R-2 is the reference compilation of RL §1.7 (SPEC §8); R-1's single rule (R-ATO-02, other wording)
compiles to the same form.
"""
from __future__ import annotations

import copy

_ATO02 = {
    "when": {"all": [
        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
        {"fact": "counterparty.is_new", "op": "eq", "value": True},
        {"any": [
            {"fact": "event.amount", "op": "gte", "value": 50000},
            {"fact": "f.out_count_10m", "op": "gte", "value": 1},
        ]},
    ]},
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
    "stop": True,
}

_ATO03 = {
    "when": {"all": [
        {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    ]},
    "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
    "stop": False,
}

NIGHT0_R1_ATO02 = (
    "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have "
    "never paid before, and on top of both of those either the amount is 50000 Taka or more or the account "
    "has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) "
    "in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and "
    "don't check any further rules."
)
NIGHT0_R2_ATO02 = (
    "Decline it as an account takeover and freeze the account when three things come together: the "
    "customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer has "
    "never paid before, and either the amount is at least 50000 Taka or this account already made at least "
    "1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before "
    "this one. Once that matches, don't check any further rules."
)
NIGHT0_R2_ATO03 = (
    "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their "
    "SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep "
    "checking the rest."
)

FIXTURES: dict[str, dict] = {
    NIGHT0_R1_ATO02: _ATO02,
    NIGHT0_R2_ATO02: _ATO02,
    NIGHT0_R2_ATO03: _ATO03,
}


class FixtureCompiler:
    """Compiles a rule text by exact lookup. Returns {when, then, stop} or None if unknown."""

    def __init__(self, fixtures: dict[str, dict] | None = None):
        self.fixtures = FIXTURES if fixtures is None else fixtures

    def compile_text(self, text: str) -> dict | None:
        found = self.fixtures.get(text) if isinstance(text, str) else None
        return copy.deepcopy(found) if found is not None else None
