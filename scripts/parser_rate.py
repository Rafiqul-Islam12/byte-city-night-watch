"""Parser exact-match rate on a cases file. Usage: python scripts/parser_rate.py [tests/compiler_paraphrases.json]"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.compiler.parser import ParseError, parse_rule  # noqa: E402
from app.compiler.verifier import canonical, verify  # noqa: E402


def rate(path: str, show: bool = True) -> tuple[int, int, list]:
    with open(path, encoding="utf-8") as f:
        cases = json.load(f)
    misses = []
    for c in cases:
        exp = c["expected"]
        try:
            got = parse_rule(c["text"])
        except ParseError as e:
            misses.append((c["id"], f"ParseError: {e}"))
            continue
        ok = (canonical(got["when"]) == canonical(exp["when"]) and got["then"] == exp["then"]
              and got["stop"] == exp["stop"] and verify(c["text"], got["when"]) == [])
        if not ok:
            misses.append((c["id"], json.dumps({k: got[k] for k in ("when", "then", "stop")}, ensure_ascii=False)))
    if show:
        for cid, why in misses:
            print(f"MISS {cid}: {why[:400]}")
    return len(cases) - len(misses), len(cases), misses


if __name__ == "__main__":
    for p in sys.argv[1:] or ["tests/compiler_cases.json", "tests/compiler_paraphrases.json"]:
        hits, n, _ = rate(p)
        print(f"{p}: {hits}/{n} = {hits / n:.0%}")
