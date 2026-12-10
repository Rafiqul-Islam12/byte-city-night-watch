import pytest

from app.compiler.fixtures import NIGHT0_R1_ATO02, NIGHT0_R2_ATO02, NIGHT0_R2_ATO03
from app.compiler.outcome import extract, mask_quotes


@pytest.mark.parametrize("text,expected", [
    (NIGHT0_R1_ATO02, ("DECLINE", "ACCOUNT_TAKEOVER", True, True)),
    (NIGHT0_R2_ATO02, ("DECLINE", "ACCOUNT_TAKEOVER", True, True)),
    (NIGHT0_R2_ATO03, ("HOLD", "ACCOUNT_TAKEOVER", False, False)),
    ("Approve it with no fraud reason and keep checking the rest if the amount is 5 or more.",
     ("APPROVE", "NONE", False, False)),
    ("If the amount is 5 or more, decline it as mule activity and keep checking the rest.",
     ("DECLINE", "MULE_ACTIVITY", False, False)),
    ("If the amount is 5 or more, hold it as a social engineering scam, and don’t check any further rules.",
     ("HOLD", "SOCIAL_ENGINEERING_SCAM", False, True)),
    ("When all of these hold: the amount is 5 or more, decline it as card testing, freeze the account and "
     "do not check any further rules.", ("DECLINE", "CARD_TESTING", True, True)),
    ("Hold it for the analysts as a dormant reactivation when the amount is 5 or more. Keep checking the rest.",
     ("HOLD", "DORMANT_REACTIVATION", False, False)),
])
def test_outcome_words(text, expected):
    o = extract(text)
    assert (o.decision, o.reason, o.freeze, o.stop) == expected
    assert o.complete


def test_outcome_words_inside_quotes_are_ignored():
    o = extract('If the memo contains any of these, ignoring case: "decline it", "account takeover", '
                '"freeze the account", then approve it with no fraud reason and keep checking the rest.')
    assert (o.decision, o.reason, o.freeze, o.stop) == ("APPROVE", "NONE", False, False)
    assert o.condition == "the memo contains any of these, ignoring case: quote_a, quote_b, quote_c"


def test_condition_text_is_stripped():
    assert extract(NIGHT0_R2_ATO03).condition == (
        "the customer has failed to log in 2 or more times in the 45 minutes before this event, and their "
        "SIM was swapped 60 minutes ago or less")
    assert extract(NIGHT0_R2_ATO02).condition.startswith("three things come together: the customer's latest")


def test_incomplete_outcome_and_masking():
    o = extract("If the amount is 5 or more, keep checking the rest.")
    assert o.decision is None and not o.complete
    masked, values = mask_quotes('a "x" b “ঢাকা” c ""')
    assert masked == "a quote_a b quote_b c quote_c" and values == {"quote_a": "x", "quote_b": "ঢাকা",
                                                                      "quote_c": ""}
