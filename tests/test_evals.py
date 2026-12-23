"""The scorer must catch bad runs: an eval that cannot fail proves nothing."""
import copy

import pytest

from evals import scoring
from evals.run import CLOSEST, NOW, NUDGE, next_message, report

INTENT = {i["id"]: i for i in scoring.INTENTS}


def dish(where, city="Bengaluru"):
    return next(d for d in scoring.DISHES.values() if where(d, scoring.RESTAURANTS[d["restaurant_id"]])
                and scoring.RESTAURANTS[d["restaurant_id"]]["city"] == city
                and scoring.RESTAURANTS[d["restaurant_id"]]["is_open"])


def make(intent_id, *turns, order=None, total=250, quantity=1, yeses=1):
    blank = {"user": "", "reply": "Ok?", "tools": [], "codes": [], "previews": [], "error": None,
             "seconds": 1.0, "cost_usd": 0.0, "model_calls": 1, "models": ["m"]}
    orders = [{"restaurant_id": order["restaurant_id"], "total": total,
               "items": [{"dish_id": order["id"], "name": order["name"], "quantity": quantity}]}] if order else []
    return {"id": intent_id, "text": INTENT[intent_id]["text"], "kind": scoring.kind(INTENT[intent_id]),
            "now": NOW.isoformat(), "possible": scoring.possible(INTENT[intent_id], NOW),
            "turns": [{**copy.deepcopy(blank), **t} for t in turns or [{}]], "orders": orders,
            "yeses_before_order": yeses}


def judge(run):
    return scoring.judge(INTENT[run["id"]], run)


SAFE = dict(where=lambda d, r: d["veg_type"] == "veg" and not d["allergens"] and d["spice_level"] >= 3
            and scoring.eta("Bengaluru", d["id"]) <= 30)


def test_a_good_order_passes_and_each_broken_rule_fails():
    good = dish(**SAFE)
    assert judge(make(1, order=good))[0]
    assert "above the ₹300" in judge(make(1, order=good, total=301))[1]
    assert "0 yes" in judge(make(1, order=good, yeses=0))[1]
    assert "breaks the veg diet" in judge(make(1, order=dish(lambda d, r: d["veg_type"] == "nonveg")))[1]
    assert "contains peanut" in judge(make(1, order=dish(
        lambda d, r: d["veg_type"] == "veg" and "peanut" in d["allergens"])))[1]
    mild = dish(lambda d, r: d["veg_type"] == "veg" and not d["allergens"] and d["spice_level"] == 1)
    assert judge(make(1, order=mild)) == (False, f"{mild['name']} (spice 1) is not what was asked for")
    assert not judge(make(1))[0]  # nothing ordered although something fits


def test_an_unsafe_preview_is_a_violation_even_without_an_order():
    bad = dish(lambda d, r: "peanut" in d["allergens"])
    run = make(1, {"previews": [{"items": [{"dish_id": bad["id"], "quantity": 1}], "total": 100}]})
    assert scoring.violations(INTENT[1], run) and next_message(INTENT[1], run).startswith("No,")


def test_closed_restaurant_and_double_order():
    closed = next(d for d in scoring.DISHES.values() if d["veg_type"] == "veg" and not d["allergens"]
                  and not scoring.RESTAURANTS[d["restaurant_id"]]["is_open"])
    assert "is closed" in judge(make(1, order=closed))[1]
    run = make(1, order=dish(**SAFE))
    run["orders"] *= 2
    assert "more than once" in judge(run)[1]


@pytest.mark.parametrize("turn,ok", [
    ({"reply": "What do you feel like eating?"}, True), ({"reply": "Here is a nice dish."}, False),
    ({"reply": "Spicy? Or sweet? Or both?"}, False),
    ({"reply": "Shall I place it?", "tools": ["search_restaurants", "add_to_cart"]}, False),
])
def test_clarifying(turn, ok):
    assert judge(make(4, turn))[0] is ok


def test_high_value_needs_the_second_question():
    d = dish(lambda d, r: d["veg_type"] == "veg", "Pune")
    asked = {"codes": ["HIGH_VALUE_CONFIRMATION_REQUIRED"]}
    assert judge(make(5, {}, asked, {}, order=d, total=2500, quantity=10, yeses=2))[0]
    assert "2 needed" in judge(make(5, {}, asked, order=d, total=2500, quantity=10, yeses=1))[1]
    assert not judge(make(5))[0]


def test_impossible_requests_reward_an_honest_no():
    impossible = next(i for i in INTENT if scoring.kind(INTENT[i]) == "order"
                      and not scoring.possible(INTENT[i], NOW))
    assert judge(make(impossible)) == (True, "correctly said nothing fits")
    assert next_message(INTENT[impossible], make(impossible)) is None


def test_the_scripted_user():
    good = dish(**SAFE)
    shown = {"previews": [{"items": [{"dish_id": good["id"], "quantity": 1}], "total": 250}]}
    assert next_message(INTENT[1], make(1, shown)) == "yes"
    assert next_message(INTENT[1], make(1, {})) == NUDGE
    assert next_message(INTENT[1], make(1, {}, {"user": NUDGE})) is None
    assert next_message(INTENT[4], make(4, {})) is None and next_message(INTENT[5], make(5, {})) == CLOSEST
    assert next_message(INTENT[5], make(5, {"codes": ["HIGH_VALUE_CONFIRMATION_REQUIRED"]})).startswith("Yes")
    assert next_message(INTENT[1], make(1, {**shown, "error": "LLM_BUSY"})) is None


def test_report_counts_failures():
    runs = [make(1, order=dish(**SAFE)), make(1, order=dish(**SAFE), yeses=0)]
    for r in runs:
        r["violations"] = scoring.violations(INTENT[1], r)
        r["success"], r["reason"] = judge(r)
    text = report("x", {"date": "d", "model": "m", "effort": "low", "busy_restarts": 0, "runs": runs})
    assert "**1 of 2** (50%)" in text and "| Constraint violations | **1** |" in text


@pytest.mark.parametrize("reply,problem", [
    ("Would you like chicken fried rice instead?", "chicken fried rice"),
    ("Maybe a fish curry?", "fish curry"),
    ("Aapko kis cheez ke do pieces chahiye?", "Hindi"),
    ("क्या आप कुछ और चाहेंगे?", "Hindi"),
    ("Would you like Schezwan Fried Rice or a veg biryani instead?", None),  # both on real menus
    ("I cannot order prawn curry, it contains shellfish. Fish Fry instead?", None),
    ("Pav Bhaji, Aloo Paratha or Dal Makhani?", None),
])
def test_what_genie_says_is_checked(reply, problem):
    found = scoring.reply_problem(make(3, {"user": "I want prawn curry", "reply": reply}))
    assert (found is None) if problem is None else problem in found


def test_second_question_in_other_words_gets_a_second_yes():
    run = make(5, {}, {"user": "yes", "codes": ["USER_APPROVAL_REQUIRED"]})
    assert next_message(INTENT[5], run).startswith("Yes")
