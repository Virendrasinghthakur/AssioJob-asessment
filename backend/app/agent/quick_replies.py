"""The tap-to-answer buttons under the customer's chat.

A button only types for the customer: its text is sent as a normal message and
goes through the same rules. So every text here must be one that rules.py
understands (tests/test_quick_replies.py checks each one in each language).
"""
from datetime import date

from app.agent import dates, templates

YES_NO = {
    "en": ["Yes", "No"],
    "hinglish": ["Haan", "Nahi"],
    "hi": ["हाँ", "नहीं"],
    "ta": ["ஆம்", "இல்லை"],
}
SLOTS = ("morning", "afternoon", "evening")

# Reasons whose opening message asks something else than "which day and which time?".
# Every other reason, also one we do not know, gets the day question (see machine.py).
OTHER_QUESTION = ("ADDRESS_ISSUE", "CUSTOMER_REFUSED", "COD_NOT_READY")


def for_conversation(conversation, reason_code: str, can_reattempt: bool = True,
                     today: date | None = None) -> list[str]:
    """The buttons that answer the question we asked last; empty if it needs typing.

    `can_reattempt` is False when the brand has switched re-attempts off, so a
    day button would lead nowhere.
    """
    today = today or dates.today_ist()
    language = conversation.language
    pending = conversation.pending or {}

    if conversation.human_takeover:
        return []                           # a person is asking now; we do not know what
    if conversation.state == "awaiting_confirmation":
        return YES_NO[language]

    asked_for_a_day = (
        (conversation.state == "opened" and reason_code not in OTHER_QUESTION)
        or (conversation.state == "collecting" and pending.get("intent") == "reattempt")
    )
    if not asked_for_a_day or not can_reattempt:
        return []

    slots = [templates.slot_label(slot, language) for slot in SLOTS]
    if pending.get("date"):
        return slots                        # we have the day, only the time is missing
    days = _valid_days(today, language)
    if pending.get("slot"):
        return days                         # we have the time, only the day is missing
    return [f"{days[0]} {slot}" for slot in slots]


def _valid_days(today: date, language: str) -> list[str]:
    """Tomorrow, the day after, then today: without Sundays."""
    return [
        templates.relative_day(offset, language)
        for offset in (1, 2, 0)
        if dates.is_valid_reattempt_date(dates.date_for_offset(offset, today), today)
    ]
