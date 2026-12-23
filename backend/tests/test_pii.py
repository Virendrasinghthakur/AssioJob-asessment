"""Tests for PII masking: nothing personal may reach an LLM prompt or a log."""
import pytest

from app.safety import pii

KNOWN = {
    "name": "Ravi Kumar",
    "phone": "9167021521",
    "line1": "Flat 302, Shanti Apartments, Sector 21",
    "landmark": "SBI ATM",
    "pincode": "560038",
}

MESSAGES = [
    # English
    "This is Ravi Kumar. Address is Flat 302, Shanti Apartments, Sector 21, "
    "near SBI ATM, pincode 560038. Call me on 9167021521.",
    # Hinglish
    "Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, "
    "pincode 560038. Mera number 9167021521 hai, Ravi bol raha hoon",
    # Hindi
    "पता गलत है। Flat 302, Shanti Apartments, Sector 21, SBI ATM के पास, "
    "पिनकोड 560038। मेरा नंबर 9167021521 है।",
    # Tamil
    "முகவரி தவறு. Flat 302, Shanti Apartments, Sector 21, SBI ATM அருகில், "
    "பின்கோடு 560038. என் எண் 9167021521.",
]


@pytest.mark.parametrize("message", MESSAGES)
def test_known_values_are_removed_and_round_trip(message):
    masked, mapping = pii.mask_text(message, KNOWN)

    for value in ("Ravi", "Kumar", "9167021521", "Flat 302", "Shanti", "SBI ATM", "560038"):
        assert value not in masked

    assert "[ADDRESS]" in masked
    assert "[LANDMARK]" in masked
    assert "[PHONE]" in masked
    assert "[PINCODE_1]" in masked
    assert pii.unmask(masked, mapping) == message


def test_mapping_is_placeholder_to_real_value():
    masked, mapping = pii.mask_text("Call 9167021521, pincode 560038", KNOWN)
    assert masked == "Call [PHONE], pincode [PINCODE_1]"
    assert mapping == {"[PHONE]": "9167021521", "[PINCODE_1]": "560038"}


def test_known_values_match_in_any_case():
    message = "ravi kumar here, near sbi atm"
    masked, mapping = pii.mask_text(message, KNOWN)
    assert masked == "[NAME] here, near [LANDMARK]"
    assert pii.unmask(masked, mapping) == message


def test_first_name_alone_is_masked():
    masked, _ = pii.mask_text("Ravi here", KNOWN)
    assert masked == "[NAME] here"


def test_name_is_not_masked_inside_a_longer_word():
    # "रवि" (Ravi) is the start of "रविवार" (Sunday), which the agent must still read.
    masked, _ = pii.mask_text("रविवार को मत आना", {"name": "रवि"})
    assert masked == "रविवार को मत आना"
    masked, _ = pii.mask_text("Ravindra will collect it", {"name": "Ravi"})
    assert masked == "Ravindra will collect it"


@pytest.mark.parametrize("phone", [
    "9876543210",
    "+919876543210",
    "+91 9876543210",
    "+91-98765-43210",
    "919876543210",
    "09876543210",
    "98765 43210",
    "98765-43210",
    "९८७६५४३२१०",       # Devanagari digits
    "௯௮௭௬௫௪௩௨௧௦",       # Tamil digits
])
def test_unknown_phone_formats_are_masked(phone):
    message = f"call me on {phone} please"
    masked, mapping = pii.mask_text(message)
    assert masked == "call me on [PHONE] please"
    assert mapping == {"[PHONE]": phone}
    assert pii.unmask(masked, mapping) == message


def test_two_different_phones_get_different_placeholders():
    message = "9876543210 ya 9123456780 par call karo, 9876543210 pehle"
    masked, mapping = pii.mask_text(message)
    assert masked == "[PHONE] ya [PHONE_2] par call karo, [PHONE] pehle"
    assert pii.unmask(masked, mapping) == message


def test_pincodes_are_numbered():
    message = "pehle 110016 tha, ab 226010 hai"
    masked, mapping = pii.mask_text(message)
    assert masked == "pehle [PINCODE_1] tha, ab [PINCODE_2] hai"
    assert mapping == {"[PINCODE_1]": "110016", "[PINCODE_2]": "226010"}


def test_devanagari_pincode_is_masked():
    message = "पिनकोड ५६००३८ है"
    masked, mapping = pii.mask_text(message)
    assert masked == "पिनकोड [PINCODE_1] है"
    assert pii.unmask(masked, mapping) == message


def test_mistyped_pincodes_are_masked_as_numbers():
    message = "pin 22601 or maybe 2260100"
    masked, mapping = pii.mask_text(message)
    assert masked == "pin [NUMBER_1] or maybe [NUMBER_2]"
    assert pii.unmask(masked, mapping) == message


def test_short_numbers_are_left_alone():
    # House and flat numbers are needed by the address parser and are not
    # personal on their own.
    message = "Flat 302, Sector 21, 2nd Cross, 4 baje"
    masked, mapping = pii.mask_text(message)
    assert masked == message
    assert mapping == {}


def test_email_is_masked():
    message = "mail me at ravi.kumar+shop@example.co.in ok"
    masked, mapping = pii.mask_text(message)
    assert masked == "mail me at [EMAIL] ok"
    assert pii.unmask(masked, mapping) == message


@pytest.mark.parametrize("message", [
    "Sorry, 110016 hai",
    "माफ़ कीजिए, 226010 है। फ़ोन 9876543210",
    "மன்னிக்கவும், 641012. போன் 98765 43210",
    "My new pin is 400021 and number is +91 98765 43210",
])
def test_round_trip_without_known_values(message):
    masked, mapping = pii.mask_text(message)
    assert not any(character.isdigit() for character in masked.replace("_1", "").replace("_2", ""))
    assert pii.unmask(masked, mapping) == message


def test_a_known_value_cannot_break_an_earlier_placeholder():
    # A landmark called "Phone" must not be replaced inside "[PHONE]".
    message = "9876543210 near Phone Booth"
    masked, mapping = pii.mask_text(message, {"phone": "9876543210", "landmark": "Phone"})
    assert masked == "[PHONE] near [LANDMARK] Booth"
    assert pii.unmask(masked, mapping) == message


def test_empty_and_missing_known_values_are_ignored():
    masked, mapping = pii.mask_text("hello", {"name": "", "phone": None})
    assert masked == "hello"
    assert mapping == {}


def test_unmask_leaves_unknown_placeholders_alone():
    assert pii.unmask("[PHONE] and [PINCODE_9]", {"[PHONE]": "9876543210"}) == "9876543210 and [PINCODE_9]"


def test_unmask_works_on_llm_style_output():
    _, mapping = pii.mask_text("pincode 560038, landmark SBI ATM", KNOWN)
    llm_answer = '{"pincode": "[PINCODE_1]", "landmark": "[LANDMARK]"}'
    assert pii.unmask(llm_answer, mapping) == '{"pincode": "560038", "landmark": "SBI ATM"}'


def test_mask_phone():
    assert pii.mask_phone("9167021521") == "******1521"
    assert pii.mask_phone("+91 91670 21521") == "********1521"
    assert pii.mask_phone("123") == "***"
    assert pii.mask_phone("") == ""
    assert pii.mask_phone(None) == ""


def test_safe_detail_masks_pii_keys_recursively():
    detail = {
        "action": "address_update",
        "awb": "DL1234567890",
        "name": "Ravi Kumar",
        "phone": "9167021521",
        "pincode": "560038",
        "address": {"line1": "Flat 302", "landmark": "SBI ATM", "pincode": "560038", "city": "Bengaluru"},
        "customer": {"name": "Ravi Kumar", "phone": "9167021521", "language": "hi"},
        "attempts": [{"slot": "morning", "landmark": "SBI ATM"}],
        "nothing": None,
    }
    safe = pii.safe_detail(detail)

    assert safe == {
        "action": "address_update",
        "awb": "DL1234567890",
        "name": "[NAME]",
        "phone": "******1521",
        "pincode": "[PINCODE]",
        # everything under a PII key is masked, even keys we do not know
        "address": {"line1": "[ADDRESS]", "landmark": "[LANDMARK]", "pincode": "[PINCODE]", "city": "[ADDRESS]"},
        "customer": {"name": "[NAME]", "phone": "******1521", "language": "[CUSTOMER]"},
        "attempts": [{"slot": "morning", "landmark": "[LANDMARK]"}],
        "nothing": None,
    }
    for value in ("Ravi", "9167021521", "Flat 302", "SBI ATM", "560038"):
        assert value not in repr(safe)


def test_safe_detail_does_not_change_the_original():
    detail = {"phone": "9167021521", "address": {"line1": "Flat 302"}}
    pii.safe_detail(detail)
    assert detail == {"phone": "9167021521", "address": {"line1": "Flat 302"}}
