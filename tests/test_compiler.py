"""Compiler tests on tests/compiler_cases.json.

Offline: deterministic parser + verifier on all cases (target >= 90% exact, canonical form).
"""
import json
import os

import pytest

from app.compiler.fixtures import FIXTURES, NIGHT0_R1_ATO02, NIGHT0_R2_ATO02, NIGHT0_R2_ATO03
from app.compiler.parser import ParseError, parse_rule
from app.compiler.verifier import canonical, verify

CASES_PATH = os.path.join(os.path.dirname(__file__), "compiler_cases.json")
with open(CASES_PATH, encoding="utf-8") as _f:
    CASES = json.load(_f)


def same_rule(got: dict, exp: dict) -> bool:
    return (canonical(got["when"]) == canonical(exp["when"]) and got["then"] == exp["then"]
            and got["stop"] == exp["stop"])


def test_cases_file_shape():
    assert len(CASES) == 40 and len({c["id"] for c in CASES}) == 40
    for c in CASES:
        assert verify(c["text"], c["expected"]["when"]) == [], c["id"]


@pytest.mark.parametrize("text", [NIGHT0_R1_ATO02, NIGHT0_R2_ATO02, NIGHT0_R2_ATO03])
def test_parser_compiles_night0_exactly(text):
    assert parse_rule(text) == FIXTURES[text]


def test_parser_keeps_undefined_scores_as_unknown():
    when = parse_rule("If the device's fraud score is 70 or more, hold it as an account takeover and keep "
                      "checking the rest.")["when"]
    assert when["fact"].startswith("unknown.") and when["op"] == "gte" and when["value"] == 70


def test_parser_exact_match_rate():
    hits, misses = 0, []
    for c in CASES:
        try:
            got = parse_rule(c["text"])
        except ParseError as e:
            misses.append((c["id"], str(e)))
            continue
        if same_rule(got, c["expected"]) and verify(c["text"], got["when"]) == []:
            hits += 1
        else:
            misses.append((c["id"], got["when"]))
    rate = hits / len(CASES)
    print(f"\nparser exact match: {hits}/{len(CASES)} = {rate:.0%}")
    assert rate >= 0.9, misses
