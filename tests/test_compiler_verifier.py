import copy

from app.compiler.fixtures import FIXTURES, NIGHT0_R1_ATO02, NIGHT0_R2_ATO02, NIGHT0_R2_ATO03
from app.compiler.verifier import text_integers, text_windows, verify


def leaf(f, op, v=None):
    return {"fact": f, "op": op, "value": v}


def test_night0_reference_passes():
    for text in (NIGHT0_R1_ATO02, NIGHT0_R2_ATO02, NIGHT0_R2_ATO03):
        assert verify(text, FIXTURES[text]["when"]) == []


def test_wrong_window_is_rejected():
    when = copy.deepcopy(FIXTURES[NIGHT0_R2_ATO03]["when"])
    when["all"][0]["fact"] = "f.failed_logins_30m"
    errs = verify(NIGHT0_R2_ATO03, when)
    assert any("45" in e for e in errs) and any("30-minute" in e for e in errs)


def test_missing_number_and_quote_rejected():
    text = 'If the amount is 5000 or more and the memo contains any of these, ignoring case: "gift", "otp", ...'
    errs = verify(text, {"all": [leaf("event.amount", "gte", 500), leaf("event.memo", "contains_any", ["gift"])]})
    assert any("5000" in e for e in errs) and any('"otp"' in e for e in errs)


def test_bad_fact_op_types_and_nesting():
    assert verify("x", leaf("risk_score", "gt", 1))
    assert verify("x", leaf("event.amount", "between", 1))
    assert verify("the amount is more than 5", leaf("event.amount", "gt", "5"))
    assert verify("the amount is more than 5", leaf("event.amount", "gt", True))
    assert verify("x", leaf("event.memo", "contains_any", "gift"))
    assert verify("x", leaf("event.memo", "in", "a"))
    assert verify("x", leaf("event.memo", "gt", 1))
    deep = leaf("event.amount", "gte", 1)
    for _ in range(6):
        deep = {"all": [deep]}
    assert any("nesting" in e for e in verify("1", deep))
    ok = leaf("event.amount", "gte", 1)
    for _ in range(5):
        ok = {"not": ok}
    assert verify("1", ok) == []


def test_unknown_facts_typed_values_and_empty_groups():
    assert verify("the customer's risk score is 80 or more", leaf("unknown.risk_score", "gte", 80)) == []
    assert verify("the account sent 2 or more outgoing payments in the 45 minutes before this one",
                  leaf("unknown.out_count_45m", "gte", 2)) == []
    assert verify("the customer is aged 60 or more", leaf("event.customer.age_band", "eq", "60+")) == []
    assert verify('the memo is the string "7000"', leaf("event.memo", "eq", "7000")) == []
    assert verify("all of an empty list of conditions are met, which is always true", {"all": []}) == []
    assert verify("the amount is 5 or more", {"all": []})
    assert verify("is missing or null", leaf("event.memo", "is_missing")) == []


def test_number_extraction():
    assert text_integers('-5 and 18-25 and 60+ and "123" and 10000 Taka') == {-5, 18, 60, 10000}
    assert text_windows("in the 45 minutes before this event, 60 minutes ago, in the last 30 minutes") == {45, 30}
