"""Every quick-reply button must be understood by the rules, in every language."""
from datetime import date
from types import SimpleNamespace

import pytest

from app.agent import quick_replies, rules, templates

LANGUAGES = ("en", "hinglish", "hi", "ta")
WEDNESDAY = date(2026, 12, 23)
SATURDAY = date(2026, 12, 26)
SUNDAY = date(2026, 12, 27)


def buttons(state, language="en", pending=None, today=WEDNESDAY, reason="CUSTOMER_NOT_REACHABLE", takeover=False, last_text="", can_reattempt=True):
    conversation = SimpleNamespace(state=state, language=language, pending=pending or {}, human_takeover=takeover)
    return quick_replies.for_conversation(conversation, reason, last_text, can_reattempt, today)


@pytest.mark.parametrize("language", LANGUAGES)
def test_rules_understand_every_button(language):
    yes, no = buttons("awaiting_confirmation", language)
    assert rules.parse(yes, WEDNESDAY).intent == "confirm"
    assert rules.parse(no, WEDNESDAY).intent == "deny"

    both = [rules.parse(text, WEDNESDAY) for text in buttons("opened", language)]
    assert [(p.intent, p.day_offset, p.slot) for p in both] == [
        ("reattempt", 1, "morning"), ("reattempt", 1, "afternoon"), ("reattempt", 1, "evening")]

    slots = buttons("collecting", language, {"intent": "reattempt", "date": "2026-12-24"})
    assert [rules.parse(text, WEDNESDAY).slot for text in slots] == ["morning", "afternoon", "evening"]

    days = buttons("collecting", language, {"intent": "reattempt", "slot": "morning"})
    assert [rules.parse(text, WEDNESDAY).day_offset for text in days] == [1, 2, 0]


def test_sunday_is_never_a_button():
    slot_known = {"intent": "reattempt", "slot": "morning"}
    assert buttons("collecting", pending=slot_known, today=SATURDAY) == ["day after tomorrow", "today"]
    assert buttons("collecting", pending=slot_known, today=SUNDAY) == ["tomorrow", "day after tomorrow"]
    assert buttons("opened", today=SATURDAY)[0] == "day after tomorrow morning"


def test_no_buttons_when_the_answer_needs_typing_or_the_chat_is_over():
    assert buttons("opened", reason="ADDRESS_ISSUE") == []
    assert buttons("collecting", pending={"intent": "address_update", "asking": "pincode"}) == []
    assert buttons("awaiting_confirmation", takeover=True) == []
    for state in ("closed", "opted_out", "handed_to_ops", "writing"):
        assert buttons(state) == []


@pytest.mark.parametrize("language", LANGUAGES)
def test_no_yes_button_under_a_different_question(language):
    """"Deliver again or return?" while a return waits for its yes: a Yes button could write the wrong thing."""
    for key in ("no_promise", "redirect", "action_not_available"):
        assert buttons("awaiting_confirmation", language, last_text=templates.render(key, language)) == []
    assert len(buttons("awaiting_confirmation", language, last_text=templates.render("confirm_rto", language))) == 2


def test_day_buttons_follow_the_question_and_the_brand():
    assert buttons("opened", can_reattempt=False) == []
    assert len(buttons("opened", reason="SOMETHING_NEW")) == 3      # gets the general opening, which asks for a day
