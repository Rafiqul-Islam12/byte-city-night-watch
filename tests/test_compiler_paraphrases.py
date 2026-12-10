"""Parser robustness on 60 paraphrased SPEC §8 texts (tests/compiler_paraphrases.json)."""
import json
import os

from app.compiler.verifier import verify
from scripts.parser_rate import rate

HERE = os.path.dirname(__file__)
PATH = os.path.join(HERE, "compiler_paraphrases.json")


def test_paraphrases_file_shape():
    with open(PATH, encoding="utf-8") as f:
        cases = json.load(f)
    assert len(cases) == 60 and len({c["id"] for c in cases}) == 60
    for c in cases:
        assert verify(c["text"], c["expected"]["when"]) == [], c["id"]


def test_parser_paraphrase_rate():
    hits, n, misses = rate(PATH, show=False)
    print(f"\nparser paraphrases: {hits}/{n}")
    assert hits / n >= 0.95, misses


def test_parser_original_cases_unbroken():
    hits, n, misses = rate(os.path.join(HERE, "compiler_cases.json"), show=False)
    assert hits / n >= 0.95, misses
