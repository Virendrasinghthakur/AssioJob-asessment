"""Tests for the fixed customer-facing templates."""
import re
from datetime import date

import pytest

from app.agent import templates
from app.safety import guard

LANGUAGES = ("en", "hinglish", "hi", "ta")

# The key table from docs/contracts.md, with the placeholders each key takes.
CONTRACT = {
    "chat_invite": {"brand", "link"},
    "opening_CUSTOMER_NOT_REACHABLE": {"name", "brand"},
    "opening_ADDRESS_ISSUE": {"name", "brand"},
    "opening_FUTURE_DELIVERY_REQUESTED": {"name", "brand"},
    "opening_CUSTOMER_REFUSED": {"name", "brand"},
    "opening_COD_NOT_READY": {"name", "brand", "amount"},
    "ask_day_and_slot": set(),
    "ask_day": {"slot"},
    "ask_slot": {"day"},
    "offer_next_valid_day": {"day", "slot"},
    "no_valid_day": set(),
    "ask_address": set(),
    "ask_line1": set(),
    "ask_landmark": set(),
    "ask_pincode": set(),
    "pincode_invalid": {"pincode"},
    "pincode_not_serviceable": {"pincode"},
    "confirm_reattempt": {"day", "slot"},
    "confirm_address": {"line1", "landmark", "pincode"},
    "confirm_address_no_landmark": {"line1", "pincode"},
    "confirm_prepaid": {"amount"},
    "confirm_rto": set(),
    "done_reattempt": {"day", "slot"},
    "done_address": set(),
    "done_prepaid": {"link"},
    "done_prepaid_no_link": {"contact"},
    "done_rto": set(),
    "denied": set(),
    "opt_out_confirmed": set(),
    "close_politely": {"contact"},
    "redirect": set(),
    "no_promise": set(),
    "clarify": set(),
    "action_not_available": set(),
    "reminder": {"name", "brand"},
    "handed_to_ops": set(),
    "write_failed": set(),
}

TODAY = date(2026, 12, 23)       # a Wednesday
TOMORROW = date(2026, 12, 24)

PLACEHOLDER = re.compile(r"\{(\w+)\}")
DEVANAGARI = re.compile(r"[\u0900-\u097F]")
TAMIL = re.compile(r"[\u0B80-\u0BFF]")

ALL_CASES = [(key, language) for key in CONTRACT for language in LANGUAGES]


def sample_values(language: str) -> dict:
    """Realistic values for every placeholder, in the given language."""
    return {
        "name": "Ravi",
        "brand": "Plum",
        "amount": "1299",
        "day": templates.day_label(TOMORROW, TODAY, language),
        "slot": templates.slot_label("evening", language),
        "line1": "Flat 302, Shanti Apartments, Sector 21",
        "landmark": "SBI ATM",
        "pincode": "560038",
        "link": "https://pay.example.com/abc123",
        "contact": "1800-123-4567",
    }


def render(key: str, language: str) -> str:
    return templates.render(key, language, **sample_values(language))


def test_keys_match_the_contract_exactly():
    assert set(templates.TEMPLATE_KEYS) == set(CONTRACT)
    assert len(templates.TEMPLATE_KEYS) == len(CONTRACT)


def test_every_key_has_exactly_the_four_languages():
    for key in templates.TEMPLATE_KEYS:
        assert set(templates.TEMPLATES[key]) == set(LANGUAGES), key


@pytest.mark.parametrize("key,language", ALL_CASES)
def test_placeholders_match_the_contract(key, language):
    used = set(PLACEHOLDER.findall(templates.TEMPLATES[key][language]))
    assert used == CONTRACT[key]


@pytest.mark.parametrize("key,language", ALL_CASES)
def test_renders_without_leftover_placeholders(key, language):
    text = render(key, language)
    assert text.strip()
    assert "{" not in text and "}" not in text


@pytest.mark.parametrize("key,language", ALL_CASES)
def test_no_template_trips_the_promise_guard(key, language):
    assert guard.violates(render(key, language)) is False


@pytest.mark.parametrize("key,language", ALL_CASES)
def test_script_matches_the_language(key, language):
    text = render(key, language)
    if language == "hi":
        assert DEVANAGARI.search(text)
        assert not TAMIL.search(text)
    elif language == "ta":
        assert TAMIL.search(text)
        assert not DEVANAGARI.search(text)
    else:
        # English and Hinglish are typed on a plain keyboard; only the rupee
        # sign is allowed beyond ASCII.
        assert text.replace("₹", "").isascii()


@pytest.mark.parametrize("key,language", ALL_CASES)
def test_no_markdown_and_single_line(key, language):
    text = templates.TEMPLATES[key][language]
    assert "\n" not in text
    assert "*" not in text and "_" not in text and "#" not in text
    assert "  " not in text          # no accidental double spaces from joining strings
    assert text == text.strip()


def test_render_raises_keyerror_for_bad_input():
    with pytest.raises(KeyError):
        templates.render("no_such_key", "en")
    with pytest.raises(KeyError):
        templates.render("clarify", "fr")
    with pytest.raises(KeyError):
        templates.render("ask_day", "en")            # {slot} not given


def test_openings_name_dellivery_and_the_brand():
    for key in templates.TEMPLATE_KEYS:
        if not key.startswith("opening_"):
            continue
        for language in LANGUAGES:
            text = render(key, language)
            assert "Dellivery" in text
            assert "Plum" in text and "Ravi" in text
            assert "STOP" in text


def test_refused_opening_does_not_accuse():
    english = render("opening_CUSTOMER_REFUSED", "en").lower()
    assert "refuse" not in english and "reject" not in english
    assert "deliver it again" in english and "return" in english
    assert "mana" not in render("opening_CUSTOMER_REFUSED", "hinglish").lower().split()
    assert "मना" not in render("opening_CUSTOMER_REFUSED", "hi")
    assert "மறுத்" not in render("opening_CUSTOMER_REFUSED", "ta")


def test_confirmations_say_what_to_reply():
    yes_word = {"en": "YES", "hinglish": "YES", "hi": "हाँ", "ta": "ஆம்"}
    no_word = {"en": "NO", "hinglish": "NO", "hi": "नहीं", "ta": "இல்லை"}
    keys = ("confirm_reattempt", "confirm_address", "confirm_address_no_landmark", "confirm_prepaid",
            "confirm_rto", "offer_next_valid_day")
    for key in keys:
        for language in LANGUAGES:
            text = render(key, language)
            assert yes_word[language] in text, (key, language)
            assert no_word[language] in text, (key, language)


def test_confirmations_read_the_details_back():
    for language in LANGUAGES:
        values = sample_values(language)
        reattempt = render("confirm_reattempt", language)
        assert values["day"] in reattempt and values["slot"] in reattempt
        address = render("confirm_address", language)
        assert values["line1"] in address
        assert values["landmark"] in address
        assert values["pincode"] in address
        assert "₹1299" in render("confirm_prepaid", language)


def test_done_prepaid_ends_with_the_link():
    for language in LANGUAGES:
        assert render("done_prepaid", language).endswith("https://pay.example.com/abc123")


def test_close_politely_gives_the_contact():
    for language in LANGUAGES:
        assert "1800-123-4567" in render("close_politely", language)
    assert "apologise" in render("close_politely", "en")


def test_no_promise_gives_the_two_real_options():
    english = render("no_promise", "en")
    assert "deliver it again" in english and "return it to the seller" in english
    assert "wapas" in render("no_promise", "hinglish")
    assert "वापस" in render("no_promise", "hi")
    assert "திருப்பி" in render("no_promise", "ta")


# ----------------------------------------------------------------------
# day_label and slot_label
# ----------------------------------------------------------------------

def test_day_label_tomorrow_in_each_language():
    assert templates.day_label(TOMORROW, TODAY, "en") == "tomorrow (Thu 24 Dec)"
    assert templates.day_label(TOMORROW, TODAY, "hinglish") == "kal (Thu 24 Dec)"
    assert templates.day_label(TOMORROW, TODAY, "hi") == "कल (गुरु 24 दिसं)"
    assert templates.day_label(TOMORROW, TODAY, "ta") == "நாளை (வியா 24 டிச)"


def test_day_label_today_and_day_after():
    assert templates.day_label(TODAY, TODAY, "en") == "today (Wed 23 Dec)"
    assert templates.day_label(date(2026, 12, 25), TODAY, "en") == "day after tomorrow (Fri 25 Dec)"
    assert templates.day_label(date(2026, 12, 25), TODAY, "hinglish") == "parso (Fri 25 Dec)"
    assert templates.day_label(date(2026, 12, 25), TODAY, "hi") == "परसों (शुक्र 25 दिसं)"
    assert templates.day_label(date(2026, 12, 25), TODAY, "ta") == "நாளை மறுநாள் (வெள் 25 டிச)"


def test_day_label_three_days_ahead_is_just_the_date():
    saturday = date(2026, 12, 26)
    assert templates.day_label(saturday, TODAY, "en") == "Sat 26 Dec"
    assert templates.day_label(saturday, TODAY, "hinglish") == "Sat 26 Dec"
    assert templates.day_label(saturday, TODAY, "hi") == "शनि 26 दिसं"
    assert templates.day_label(saturday, TODAY, "ta") == "சனி 26 டிச"


def test_day_label_crosses_the_year_end():
    assert templates.day_label(date(2027, 1, 1), date(2026, 12, 31), "en") == "tomorrow (Fri 1 Jan)"


def test_day_label_past_day_is_just_the_date():
    assert templates.day_label(date(2026, 12, 22), TODAY, "en") == "Tue 22 Dec"


def test_slot_label():
    assert templates.slot_label("morning", "en") == "morning"
    assert templates.slot_label("morning", "hinglish") == "subah"
    assert templates.slot_label("afternoon", "hinglish") == "dopahar"
    assert templates.slot_label("evening", "hinglish") == "shaam"
    assert templates.slot_label("afternoon", "hi") == "दोपहर"
    assert templates.slot_label("evening", "ta") == "மாலை"
    with pytest.raises(KeyError):
        templates.slot_label("midnight", "en")


def test_an_empty_name_or_brand_still_reads_properly():
    # The state machine passes "" for a name or brand it will not show.
    for key in ("opening_CUSTOMER_NOT_REACHABLE", "opening_COD_NOT_READY", "reminder"):
        for language in LANGUAGES:
            values = {name: "" for name in CONTRACT[key]}
            text = templates.render(key, language, **values)
            assert " ," not in text and "  " not in text, (key, language, text)
            with_values = render(key, language)
            assert len(text) < len(with_values)
    assert templates.render("reminder", "en", name="", brand="").startswith(
        "Hello, a reminder from Dellivery: we could not deliver your order. ")
    assert templates.render("chat_invite", "en", brand="", link="L").startswith(
        "Hello, this is Dellivery. We could not deliver your order. ")
