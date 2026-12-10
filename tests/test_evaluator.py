import pytest

from app.evaluator import MISSING, collect_facts, evaluate

FACTS = {"n": 5, "big": 2**40, "s": "Hello", "b": True, "f": False, "z": None, "e": "",
         "bn": "Café", "lst": [1, 2]}


def get(name):
    return FACTS.get(name, MISSING)


def leaf(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


def ev(c):
    return evaluate(c, get)


@pytest.mark.parametrize("fact,op,value,expected", [
    ("n", "eq", 5, True), ("n", "eq", 5.0, True), ("n", "eq", "5", False), ("b", "eq", 1, False),
    ("b", "eq", True, True), ("f", "eq", False, True), ("s", "eq", "hello", False), ("s", "eq", "Hello ", False),
    ("n", "neq", 6, True), ("n", "neq", 5, False), ("n", "neq", "x", False), ("s", "neq", "x", True),
    ("n", "gt", 4, True), ("n", "gt", 5, False), ("n", "gte", 5, True), ("n", "lt", 6, True),
    ("n", "lte", 5, True), ("n", "lte", 4, False), ("big", "gt", 2**32, True),
    ("b", "gte", 0, False), ("s", "gt", 1, False), ("n", "gt", "1", False), ("n", "gt", True, False),
    ("n", "in", [1, 5], True), ("n", "in", ["5"], False), ("b", "in", [1], False), ("n", "in", [], False),
    ("n", "not_in", [1, 2], True), ("n", "not_in", [5], False), ("n", "not_in", [], True),
    ("n", "not_in", ["5"], True), ("n", "in", 5, False),
    ("s", "contains_any", ["LL"], True), ("s", "contains_any", ["xyz", "ELLO"], True),
    ("s", "contains_any", [], False), ("s", "contains_any", [""], True), ("e", "contains_any", [""], True),
    ("n", "contains_any", ["5"], False), ("bn", "contains_any", ["café"], True),
    ("bn", "contains_any", ["CAFÉ"], True), ("s", "contains_any", [5], False),
    ("lst", "eq", [1, 2], True), ("lst", "eq", [1, True], False),
    ("n", "bogus", 5, False), ("n", None, 5, False),
])
def test_operators(fact, op, value, expected):
    assert ev(leaf(fact, op, value)) is expected


@pytest.mark.parametrize("op,value", [
    ("eq", None), ("neq", 1), ("gt", 0), ("gte", 0), ("lt", 9), ("lte", 9), ("in", [None]),
    ("not_in", [1]), ("contains_any", [""]),
])
def test_missing_and_null_are_false_for_every_op(op, value):
    assert ev(leaf("nope", op, value)) is False
    assert ev(leaf("z", op, value)) is False
    assert ev({"not": leaf("nope", op, value)}) is True


def test_is_missing():
    assert ev(leaf("nope", "is_missing")) is True
    assert ev(leaf("z", "is_missing", 123)) is True
    assert ev(leaf("e", "is_missing")) is False
    assert ev(leaf("f", "is_missing")) is False


def test_groups():
    t, f = leaf("n", "eq", 5), leaf("n", "eq", 6)
    assert ev({"all": []}) is True
    assert ev({"any": []}) is False
    assert ev({"all": [t, t]}) and not ev({"all": [t, f]})
    assert ev({"any": [f, t]}) and not ev({"any": [f, f]})
    assert ev({"not": f}) and not ev({"not": t})
    assert ev({"not": {"all": [t, {"any": [f, {"not": f}]}]}}) is False
    assert ev({"all": "x"}) is False and ev({}) is False and ev(None) is False


def test_collect_facts():
    rule = {"id": "R", "when": {"all": [leaf("a", "eq", 1), {"any": [leaf("b", "gt", 1), leaf("a", "lt", 3)]},
                                        {"not": leaf("event.amount", "gte", 1)}, {"all": []}]},
            "then": {}, "stop": False}
    assert collect_facts(rule) == ["a", "b", "event.amount"]
    assert collect_facts(leaf("x", "eq", 1)) == ["x"]
    assert collect_facts({"any": []}) == []
