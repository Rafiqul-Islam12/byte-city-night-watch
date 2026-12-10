"""Builds tests/compiler_paraphrases.json: 60 NEW rule texts (SPEC §8 wording, different from
tests/compiler_cases.json) with hand-written expected compilations. Run: python scripts/build_paraphrases.py"""
import json
import os

OUT4 = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"


def L(f, op, v=None):
    return {"fact": f, "op": op, "value": v}


def A(*c):
    return {"all": list(c)}


def O(*c):
    return {"any": list(c)}


def N(c):
    return {"not": c}


def T(dec, reason, freeze=False, stop=False):
    return {"decision": dec, "reason": reason, "freeze": freeze}, stop


CASES = []


def case(cid, text, when, outcome):
    then, stop = outcome
    CASES.append({"id": cid, "text": text, "expected": {"when": when, "then": then, "stop": stop}})


# ---- card family
case("p-card-5m", "Decline it as card testing and keep checking the rest if the same card made 3 or more card "
     "payments in the 5 minutes before this one.", L("f.card_cnt_5m", "gte", 3), T("DECLINE", "CARD_TESTING"))
case("p-card-small", "If this card made more than 2 card payments of 100 Taka or less in the 10 minutes before this "
     "event, hold it for the analysts as card testing and keep checking the rest.",
     L("f.small_card_10m", "gt", 2), T("HOLD", "CARD_TESTING"))
case("p-card-max120", "If the largest card payment on this card in the 120 minutes before this event, this one "
     "included, is 20000 Taka or more, decline it as card testing, freeze the account and don't check any further rules.",
     L("f.card_max_120m", "gte", 20000), T("DECLINE", "CARD_TESTING", True, True))
case("p-card-max30", "Hold it for the analysts as card testing and keep checking the rest when the biggest card "
     "payment on this card in the 30 minutes before this one, not counting this one, is more than 5000 Taka.",
     L("f.card_max_30m", "gt", 5000), T("HOLD", "CARD_TESTING"))
case("p-card-30m-online", "Decline it as card testing and keep checking the rest when both the card was used online "
     "and the same card made 6 or more card payments in the 30 minutes before this one.",
     A(L("event.entry_mode", "eq", "ONLINE"), L("f.card_30m", "gte", 6)), T("DECLINE", "CARD_TESTING"))
case("p-card-10m-pos", "If the card was used at a point of sale and the same card made no more than 1 card payments "
     "in the 10 minutes before this one, approve it with no fraud reason and keep checking the rest.",
     A(L("event.entry_mode", "eq", "POS"), L("f.card_count_10m", "lte", 1)), T("APPROVE", "NONE"))
# ---- MFS family
case("p-mfs-agents", "Hold it for the analysts as mule activity and keep checking the rest if this account cashed out "
     "through 2 or more different MFS agents in the 90 minutes before this event, this one included.",
     L("f.agents_90m", "gte", 2), T("HOLD", "MULE_ACTIVITY"))
case("p-mfs-cust60", "If the customer made 3 or more MFS cash-outs in the 60 minutes before this one, hold it for the "
     "analysts as mule activity and keep checking the rest.", L("f.cash_count_60m", "gte", 3),
     T("HOLD", "MULE_ACTIVITY"))
case("p-mfs-max45", "If the largest MFS cash-out from this account in the 45 minutes before this one is at least "
     "15000 Taka, hold it for the analysts as mule activity and keep checking the rest.",
     L("f.cash_max_45m", "gte", 15000), T("HOLD", "MULE_ACTIVITY"))
case("p-mfs-agent-in", "If the agent is one of \"AG-7\", \"AG-9\" and the memo is missing or null, hold it for the "
     "analysts as mule activity and keep checking the rest.",
     A(L("event.agent_id", "in", ["AG-7", "AG-9"]), L("event.memo", "is_missing")), T("HOLD", "MULE_ACTIVITY"))
# ---- devices
case("p-dev-cust60", "Hold it as an account takeover and keep checking the rest if the customer logged in from more "
     "than 2 different devices in the 60 minutes before this event.", L("f.devices_60m", "gt", 2),
     T("HOLD", "ACCOUNT_TAKEOVER"))
case("p-dev-people", "If 3 or more different customers logged in or made transfers on this device in the 60 minutes "
     "before this event, decline it as mule activity and keep checking the rest.", L("f.dev_people_60m", "gte", 3),
     T("DECLINE", "MULE_ACTIVITY"))
case("p-dev-big", "If this device made 2 or more transfers or MFS cash-outs of 10000 Taka or more in the 60 minutes "
     "before this event, decline it as mule activity and don't check any further rules.",
     L("f.dev_big_60m", "gte", 2), T("DECLINE", "MULE_ACTIVITY", stop=True))
case("p-dev-change", "If the customer changed their device 20 minutes ago or less, hold it for the analysts as an "
     "account takeover and keep checking the rest.", L("f.mins_since_device_change", "lte", 20),
     T("HOLD", "ACCOUNT_TAKEOVER"))
case("p-dev-newdev", "If the new device of the customer's latest device change is \"D-77\", decline it as an account "
     "takeover and keep checking the rest.", L("f.new_device", "eq", "D-77"), T("DECLINE", "ACCOUNT_TAKEOVER"))
# ---- logins
case("p-login-devfail", "If this device had at least 5 failed logins in the 30 minutes before this event, decline it "
     "as an account takeover, freeze the account and don't check any further rules.",
     L("f.dev_fail_30m", "gte", 5), T("DECLINE", "ACCOUNT_TAKEOVER", True, True))
case("p-login-20m", "Decline it as an account takeover and keep checking the rest if the customer had more than 4 "
     "failed logins in the 20 minutes before this one.", L("f.failed_logins_20m", "gt", 4),
     T("DECLINE", "ACCOUNT_TAKEOVER"))
case("p-login-undef-win", "If the customer failed to log in 2 or more times in the 10 minutes before this event, "
     "hold it for the analysts as an account takeover and keep checking the rest.",
     L("unknown.failed_logins_10m", "gte", 2), T("HOLD", "ACCOUNT_TAKEOVER"))
case("p-login-sincefail", "If the customer's latest failed login was 15 minutes ago or less and the amount is 10000 "
     "Taka or more, hold it for the analysts as an account takeover and keep checking the rest.",
     A(L("f.mins_since_fail", "lte", 15), L("event.amount", "gte", 10000)), T("HOLD", "ACCOUNT_TAKEOVER"))
case("p-login-sinceok", "Decline it as an account takeover and keep checking the rest when the customer's latest "
     "successful login was more than 120 minutes ago.", L("f.mins_since_login", "gt", 120),
     T("DECLINE", "ACCOUNT_TAKEOVER"))
# ---- payees / senders
case("p-cp-30", "If 3 or more different accounts sent transfers to this payee in the 30 minutes before this event, "
     "this one included, hold it for the analysts as mule activity and keep checking the rest.",
     L("f.cp_senders_30m", "gte", 3), T("HOLD", "MULE_ACTIVITY"))
case("p-cp-60inc", "If more than 6 different accounts sent transfers to this payee in the 60 minutes before this "
     "event, this one included, decline it as mule activity, freeze the account and keep checking the rest.",
     L("f.senders_to_cp_60m", "gt", 6), T("DECLINE", "MULE_ACTIVITY", True))
case("p-cp-60exc", "If 2 or more different accounts sent transfers to this payee in the 60 minutes before this event, "
     "not counting this one, hold it for the analysts as mule activity and keep checking the rest.",
     L("f.payers_60m", "gte", 2), T("HOLD", "MULE_ACTIVITY"))
case("p-cp-isnew-false", "If the customer has already paid this payee before and the payee's bank is \"City Bank\", "
     "approve it with no fraud reason and keep checking the rest.",
     A(L("counterparty.is_new", "eq", False), L("event.counterparty.bank", "eq", "City Bank")), T("APPROVE", "NONE"))
case("p-cp-firstseen", "Hold it for the analysts as a social engineering scam and keep checking the rest if the "
     "customer first paid this payee less than 7 days ago.", L("counterparty.first_seen_days", "lt", 7),
     T("HOLD", "SOCIAL_ENGINEERING_SCAM"))
case("p-cp-fraud-not", "If it is not the case that the analysts have confirmed this payee as a fraudster, approve it "
     "with no fraud reason and keep checking the rest.", N(L("counterparty.confirmed_fraud", "eq", True)),
     T("APPROVE", "NONE"))
case("p-cp-name-missing", "If the payee's name is missing or null, hold it for the analysts with no fraud reason and "
     "keep checking the rest.", L("event.counterparty.name", "is_missing"), T("HOLD", "NONE"))
# ---- memos
case("p-memo-last", "If the memo of this account's latest earlier transfer is \"rent\", approve it with no fraud "
     "reason and keep checking the rest.", L("f.last_memo", "eq", "rent"), T("APPROVE", "NONE"))
case("p-memo-lastout", "If the memo of this account's latest earlier transfer or MFS cash-out contains any of these, "
     "ignoring case: \"loan\", \"ধার\", hold it for the analysts as a social engineering scam and keep checking the rest.",
     L("f.last_out_memo", "contains_any", ["loan", "ধার"]), T("HOLD", "SOCIAL_ENGINEERING_SCAM"))
case("p-memo-banglish", "Decline it as a social engineering scam and keep checking the rest when the memo contains "
     "any of these, ignoring case: \"taka pathao\", \"bKash agent\", \"টাকা\".",
     L("event.memo", "contains_any", ["taka pathao", "bKash agent", "টাকা"]), T("DECLINE", "SOCIAL_ENGINEERING_SCAM"))
case("p-memo-number", "If the memo is the string \"500\", hold it for the analysts with no fraud reason and keep "
     "checking the rest.", L("event.memo", "eq", "500"), T("HOLD", "NONE"))
# ---- resets / SIM / beneficiary
case("p-reset-mins", "If the customer reset their password 30 minutes ago or less, hold it for the analysts as an "
     "account takeover and keep checking the rest.", L("f.mins_since_reset", "lte", 30),
     T("HOLD", "ACCOUNT_TAKEOVER"))
case("p-reset-method", "If the method of the customer's latest password reset is one of \"CALL_CENTER\", \"BRANCH\", "
     "decline it as an account takeover and keep checking the rest.",
     L("f.last_reset_method", "in", ["CALL_CENTER", "BRANCH"]), T("DECLINE", "ACCOUNT_TAKEOVER"))
case("p-sim-lt", "Decline it as an account takeover, freeze the account and don't check any further rules if the "
     "customer's latest SIM swap was less than 90 minutes ago.", L("f.mins_since_sim_swap", "lt", 90),
     T("DECLINE", "ACCOUNT_TAKEOVER", True, True))
case("p-benef-lt", "If the customer added this payee as a beneficiary less than 5 minutes ago, hold it for the "
     "analysts as a social engineering scam and keep checking the rest.",
     L("counterparty.mins_since_beneficiary_add", "lt", 5), T("HOLD", "SOCIAL_ENGINEERING_SCAM"))
# ---- balance / hour / geo / pct / outgoing history
case("p-balance", "If the available balance just before this event is 1000 Taka or less, hold it for the analysts "
     "with no fraud reason and keep checking the rest.", L("account.balance", "lte", 1000), T("HOLD", "NONE"))
case("p-hour-range", "Hold it for the analysts as a social engineering scam and keep checking the rest when both the "
     "hour on a Dhaka clock when this payment happened is at least 1 and the hour on a Dhaka clock when this payment "
     "happened is less than 5.", A(L("txn.hour", "gte", 1), L("txn.hour", "lt", 5)),
     T("HOLD", "SOCIAL_ENGINEERING_SCAM"))
case("p-geo-away", "If this payment was not made in the customer's home city or district and the amount is more than "
     "20000 Taka, hold it for the analysts as an account takeover and keep checking the rest.",
     A(L("txn.geo_is_home", "eq", False), L("event.amount", "gt", 20000)), T("HOLD", "ACCOUNT_TAKEOVER"))
case("p-home-in", "If the customer's home city or district is one of \"Dhaka\", \"Gazipur\", approve it with no "
     "fraud reason and keep checking the rest.", L("event.customer.home_geo", "in", ["Dhaka", "Gazipur"]),
     T("APPROVE", "NONE"))
case("p-pct", "If the amount is more than 300 percent of the customer's average monthly outgoing amount, hold it for "
     "the analysts as an account takeover and keep checking the rest.",
     L("txn.amount_pct_of_monthly_avg", "gt", 300), T("HOLD", "ACCOUNT_TAKEOVER"))
case("p-out-60", "If the account made 6 or more " + OUT4 + " in the 60 minutes before this one, hold it for the "
     "analysts as mule activity and keep checking the rest.", L("f.out_cnt_60m", "gte", 6), T("HOLD", "MULE_ACTIVITY"))
case("p-out-sum30inc", "Decline it as mule activity and keep checking the rest if the total amount of " + OUT4 +
     " from this account in the 30 minutes before this event, this one included, is more than 60000 Taka.",
     L("f.out_sum_30m_inc", "gt", 60000), T("DECLINE", "MULE_ACTIVITY"))
case("p-out-newsum", "If the total amount of transfers to payees never paid before from this account in the 90 "
     "minutes before this event is 100000 Taka or more, hold it for the analysts as mule activity and keep checking "
     "the rest.", L("f.out_new_sum_90m", "gte", 100000), T("HOLD", "MULE_ACTIVITY"))
case("p-out-since", "If this account's latest " + OUT4 + " was 2 minutes ago or less, hold it for the analysts as "
     "mule activity and keep checking the rest.", L("f.mins_since_out", "lte", 2), T("HOLD", "MULE_ACTIVITY"))
case("p-tr-max", "If the largest transfer from this account in the 60 minutes before this one is more than 50000 "
     "Taka, decline it as mule activity and keep checking the rest.", L("f.tr_max_60m", "gt", 50000),
     T("DECLINE", "MULE_ACTIVITY"))
case("p-cust-amt", "If the total amount of the customer's transfers or logins in the 60 minutes before this event is "
     "200000 Taka or more, hold it for the analysts as mule activity and keep checking the rest.",
     L("f.cust_amt_60m", "gte", 200000), T("HOLD", "MULE_ACTIVITY"))
# ---- enums, types, lists, grouping, sentences
case("p-rail-rtgs", "If the transfer was sent by RTGS and the amount is more than 500000 Taka, hold it for the "
     "analysts as mule activity and keep checking the rest.",
     A(L("event.rail", "eq", "RTGS"), L("event.amount", "gt", 500000)), T("HOLD", "MULE_ACTIVITY"))
case("p-rail-none", "If the rail is none of INTERNAL, BEFTN, hold it for the analysts with no fraud reason and keep "
     "checking the rest.", L("event.rail", "not_in", ["INTERNAL", "BEFTN"]), T("HOLD", "NONE"))
case("p-seg-in-age", "Hold it for the analysts as a social engineering scam and keep checking the rest when the "
     "customer's segment is one of business, salaried and the customer is aged 18-25.",
     A(L("event.customer.segment", "in", ["BUSINESS", "SALARIED"]), L("event.customer.age_band", "eq", "18-25")),
     T("HOLD", "SOCIAL_ENGINEERING_SCAM"))
case("p-age-neq", "If the customer's age band is something other than 60+ and the customer is a student, approve it "
     "with no fraud reason and keep checking the rest.",
     A(L("event.customer.age_band", "neq", "60+"), L("event.customer.segment", "eq", "STUDENT")), T("APPROVE", "NONE"))
case("p-typed-num", "If the merchant's country is the number 50, decline it as card testing and keep checking the rest.",
     L("event.merchant.country", "eq", 50), T("DECLINE", "CARD_TESTING"))
case("p-undefined", "If the payee's reputation rating is less than 3, decline it as mule activity and keep checking "
     "the rest.", L("unknown.payee_reputation_rating", "lt", 3), T("DECLINE", "MULE_ACTIVITY"))
case("p-empty-in", "If the merchant's category is one of an empty list of values, which is never true, decline it as "
     "card testing and keep checking the rest.", L("event.merchant.category", "in", []), T("DECLINE", "CARD_TESTING"))
case("p-empty-all-dormant", "Hold it for the analysts as a dormant reactivation and keep checking the rest when both "
     "all of an empty list of conditions are met, which is always true, and the customer was last active more than "
     "180 days ago.", A(A(), L("event.customer.last_active_days", "gt", 180)), T("HOLD", "DORMANT_REACTIVATION"))
case("p-grp-anyone", "Decline it as mule activity and don't check any further rules when any one of these: the "
     "analysts have confirmed this payee as a fraudster; both the payee is a new payee and the amount is 90000 Taka or "
     "more; the account made 5 or more " + OUT4 + " in the 15 minutes before this one.",
     O(L("counterparty.confirmed_fraud", "eq", True),
       A(L("counterparty.is_new", "eq", True), L("event.amount", "gte", 90000)),
       L("f.out_count_15m", "gte", 5)), T("DECLINE", "MULE_ACTIVITY", stop=True))
case("p-grp-three", "If three things come together: the event is a transfer, the rail is INTERNAL, and the payee's "
     "account is \"A-2002\", approve it with no fraud reason and don't check any further rules.",
     A(L("event.type", "eq", "TRANSFER"), L("event.rail", "eq", "INTERNAL"),
       L("event.counterparty.account_id", "eq", "A-2002")), T("APPROVE", "NONE", stop=True))
case("p-grp-not-either", "Hold it for the analysts as an account takeover and keep checking the rest when it is not "
     "the case that either this payment was made in the customer's home city or district or the customer is aged 60 "
     "or more.", N(O(L("txn.geo_is_home", "eq", True), L("event.customer.age_band", "eq", "60+"))),
     T("HOLD", "ACCOUNT_TAKEOVER"))
case("p-grp-allofthese", "If all of these: the customer is elderly; the account made 2 or more " + OUT4 + " in the 20 "
     "minutes before this one; the total amount of " + OUT4 + " from this account in the 90 minutes before this one "
     "is 40000 Taka or more, then hold it for the analysts as a social engineering scam and keep checking the rest.",
     A(L("event.customer.segment", "eq", "ELDERLY"), L("f.out_count_20m", "gte", 2), L("f.out_sum_90m", "gte", 40000)),
     T("HOLD", "SOCIAL_ENGINEERING_SCAM"))
case("p-two-sent", "If the event is a bill payment and the kind of bill is \"GAS\", approve it with no fraud reason. "
     "Keep checking the rest.", A(L("event.type", "eq", "BILL_PAY"), L("event.biller_category", "eq", "GAS")),
     T("APPROVE", "NONE"))
case("p-two-sent-outfirst", "Decline it as mule activity and freeze the account. Do this if the total amount of " +
     OUT4 + " from this account in the 15 minutes before this one is 70000 Taka or more, and don't check any further "
     "rules.", L("f.out_sum_15m", "gte", 70000), T("DECLINE", "MULE_ACTIVITY", True, True))

if __name__ == "__main__":
    assert len(CASES) == 60 and len({c["id"] for c in CASES}) == 60, len(CASES)
    path = os.path.join(os.path.dirname(__file__), "..", "tests", "compiler_paraphrases.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(CASES, f, ensure_ascii=False, indent=1)
    print(f"wrote {len(CASES)} cases")
