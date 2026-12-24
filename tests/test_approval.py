"""The code gate in front of place_order."""
import pytest

from app.agent.approval import Gate, is_approval


@pytest.mark.parametrize("text", [
    "yes", "Yes!", "YES please", "yep, go ahead", "ok", "Okay, place it", "sure", "confirm",
    "Yes, place the order", "Yes, I approve this amount", "haan", "haan ji kar do", "theek hai, order kar do",
    "हाँ", "👍",
    "जी हाँ", "हां कर दो", "ठीक है, ऑर्डर कर दो।", "यस ऑर्डर प्लेस करो", "haan mangwa do", "haan order kar do", "looks good, go ahead",
])
def test_plain_yes_is_approval(text):
    assert is_approval(text)


@pytest.mark.parametrize("text", [
    "", "no", "not yet", "don't order", "don’t place it", "yes but make it two", "ok, and add a lassi",
    "yes?", "is it ok for peanuts", "ok what is the ETA", "wait", "yes, swap the paneer", "cancel",
    "make it 2", "yes 2 plates", "haan lekin kam spicy", "nahi", "mat karo", "order something spicy",
    "I want biryani", "looks good", "ok if it has no nuts", "yes " + "really " * 20,
    "can you confirm the address", "yes, only the dosa", "yes without onions", "aur ek dosa, ok",
    "सब्जी", "पाव भाजी", "हाँ लेकिन एक और", "नहीं", "मत करो", "हाँ दो", "ठीक है, दो कर दो", "जी क्या", "रुको",
    "ऑर्डर", "haan ek", "haan do", "theek hai, sirf dosa", "yes पनीर",
])
def test_anything_else_is_not_approval(text):
    assert not is_approval(text)


PREVIEW = {"confirmation_id": "cnf_1"}
PLACE = {"confirmation_id": "cnf_1"}


def shown(message, turn=2, **kw):
    return Gate(turn=turn, message=message, preview_id="cnf_1", preview_turn=1, **kw)


def test_yes_after_the_preview_is_allowed():
    assert shown("yes").check("place_order", PLACE) is None


def test_cannot_preview_and_place_in_the_same_turn():
    g = Gate(turn=1, message="yes, just order it")
    g.record("preview_order", PREVIEW, None)
    assert g.check("place_order", PLACE)["code"] == "USER_APPROVAL_REQUIRED"


def test_old_other_or_missing_preview_is_refused():
    assert shown("yes", turn=3).check("place_order", PLACE)
    assert shown("yes").check("place_order", {"confirmation_id": "cnf_2"})
    assert shown("yes").check("place_order", {})
    assert Gate(turn=1, message="yes").check("place_order", {"confirmation_id": None})


def test_message_that_is_not_yes_is_refused():
    assert shown("make it two").check("place_order", PLACE)


def test_high_value_needs_two_yes_messages():
    g = shown("yes")
    # Sent too early, the flag is dropped: the server then asks for the second yes itself.
    assert g.clean("place_order", {**PLACE, "confirm_high_value": True}) == PLACE
    assert g.check("place_order", PLACE) is None
    g.record("place_order", None, {"code": "HIGH_VALUE_CONFIRMATION_REQUIRED"})
    assert g.check("place_order", {**PLACE, "confirm_high_value": True})  # same turn
    g.turn, g.message = 3, "yes"
    both = {**PLACE, "confirm_high_value": True}
    assert g.clean("place_order", both) == both and g.check("place_order", both) is None


def test_over_budget_flag_needs_an_earlier_warning():
    g = Gate(turn=1, message="order it, ignore my budget")
    early = {"accept_over_budget": True, "max_total": 300}
    assert g.clean("preview_order", early) == {"max_total": 300}  # so the server says OVER_BUDGET itself
    g.record("preview_order", None, {"code": "OVER_BUDGET"})
    assert g.clean("preview_order", early) == {"max_total": 300}  # same turn: the user has not answered yet
    g.turn = 2
    assert g.clean("preview_order", early) == early


def test_other_tools_pass():
    assert Gate(turn=1, message="hi").check("search_restaurants", {}) is None
