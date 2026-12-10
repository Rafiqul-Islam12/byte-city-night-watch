import json

from app.compiler.cache import CompileCache, text_key
from app.compiler.fixtures import FIXTURES, NIGHT0_R2_ATO03

RULE = {"when": {"fact": "event.amount", "op": "gte", "value": 5},
        "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": False}
TEXT = "If the amount is 5 or more, hold it with no fraud reason and keep checking the rest."


def test_seeded_with_night0_and_whitespace_insensitive(tmp_path):
    c = CompileCache(path=str(tmp_path / "c.json"))
    got = c.get("  " + NIGHT0_R2_ATO03.replace(" ", "   \n") + " ")
    assert got["when"] == FIXTURES[NIGHT0_R2_ATO03]["when"] and got["source"] == "seed"
    assert text_key("a  b\n c") == text_key("a b c") != text_key("A b c")


def test_put_persists_and_reloads(tmp_path):
    path = str(tmp_path / "c.json")
    c = CompileCache(path=path)
    c.put(TEXT, RULE, "llm:test")
    c.get(TEXT)["when"]["value"] = 99  # returned copies never alias the cache
    assert c.get(TEXT)["when"]["value"] == 5
    saved = json.load(open(path, encoding="utf-8"))
    assert list(saved.values())[0]["source"] == "llm:test" and len(saved) == 1  # seeds not written
    assert CompileCache(path=path).get(TEXT)["source"] == "llm:test"


def test_unverified_rule_not_cached_and_corrupt_file_ignored(tmp_path):
    path = tmp_path / "c.json"
    path.write_text("{not json", encoding="utf-8")
    c = CompileCache(path=str(path))
    c.put(TEXT, {**RULE, "when": {"fact": "event.amount", "op": "gte", "value": 6}}, "llm:test")
    assert c.get(TEXT) is None and len(c) == len(FIXTURES)
