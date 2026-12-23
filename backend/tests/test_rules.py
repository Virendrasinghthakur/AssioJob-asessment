"""Tests for the rule-based message parser.

`TODAY` is fixed to a Wednesday so weekday and date offsets are stable:
Thu = 1, Fri = 2, Sat = 3, Sun = 4, Mon = 5, Tue = 6.
"""
import json
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from app.agent.outcome import INTENTS, SLOTS, Parsed
from app.agent.rules import is_stop, parse

TODAY = date(2026, 12, 23)      # a Wednesday

SAMPLES = Path(__file__).resolve().parents[2] / "data" / "pack" / "sample_conversations.jsonl"

# Gold `action` in the sample file -> the intent parse() should give for the first turn.
GOLD_ACTION_TO_INTENT = {
    "reattempt": "reattempt",
    "address_update": "address_update",
    "prepaid": "prepaid",
    "rto": "rto",
    "opt_out": "opt_out",
    "close_politely": "abuse",
    "redirect": "off_topic",
    "no_promise": "promise_request",
}


# ---------------------------------------------------------------------------
# STOP
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "stop", "STOP", " STOP. ", "Stop!", "sToP", "STOP!!!", "...stop...", "Please STOP", "stop it",
    "unsubscribe", "Unsubscribe me", "stop messaging me", "Do not contact me again",
    "stop bhejna band karo", "band karo message", "message mat karo", "msg band kar do",
    "रुको", "बंद करो", "मैसेज मत भेजो", "நிறுத்து", "நிறுத்துங்கள்", "மெசேஜ் அனுப்ப வேண்டாம்",
])
def test_is_stop_true(text):
    assert is_stop(text)
    assert parse(text, TODAY).intent == "opt_out"


@pytest.mark.parametrize("text", [
    "You people are useless idiots, stop wasting my time",   # abuse in the sample data
    "near the bus stop",                                     # a landmark
    "Don't stop the delivery",
    "kal subah", "Sorry phone band tha. kal shaam ko bhej do",
    "माफ़ कीजिए, फ़ोन बंद था। कल शाम को भेज दीजिए।",
    "Yes, correct", "", "   ",
])
def test_is_stop_false(text):
    assert not is_stop(text)
    assert parse(text, TODAY).intent != "opt_out"


# ---------------------------------------------------------------------------
# Intent, day and slot: (message, intent, day_offset, slot)
# ---------------------------------------------------------------------------

ENGLISH = [
    ("pls deliver tmrw evening", "reattempt", 1, "evening"),
    ("tomorrow", "reattempt", 1, None),
    ("Can you come on Friday after 5pm?", "reattempt", 2, "evening"),
    ("day after tomorrow, 10 am", "reattempt", 2, "morning"),
    ("Today itself, afternoon", "reattempt", 0, "afternoon"),
    ("Saturday morning is fine", "reattempt", 3, "morning"),
    ("Sunday evening", "reattempt", 4, "evening"),            # invalid day is still reported
    ("Good morning, please bring it in the evening", "reattempt", None, "evening"),
    ("Please redeliver", "reattempt", None, None),
    ("Deliver on 24/12 between 2-4 pm", "reattempt", 1, "afternoon"),
    ("26th Dec before noon", "reattempt", 3, "morning"),
    ("not today, come tomorrow at 11 am", "reattempt", 1, "morning"),
    ("tonight", "reattempt", 0, "evening"),
    ("in 2 days, morning", "reattempt", 2, "morning"),
    ("next Wednesday", "reattempt", 7, None),
    ("Don't cancel, I will take it tomorrow", "reattempt", 1, None),
    ("I'm not at home today, can you deliver tomorrow between 4 and 6?", "reattempt", 1, "evening"),
    ("I am out of station till Monday", "unclear", None, None),     # left to the LLM
    ("I refuse to accept this", "rto", None, None),
    ("I don't want this order", "rto", None, None),
    ("Please cancel my order", "rto", None, None),
    ("Not interested, send it back", "rto", None, None),
    ("This is not mine, I did not order anything", "rto", None, None),
    ("Can I pay by card?", "prepaid", None, None),
    ("I'll pay through GPay", "prepaid", None, None),
    ("send payment link", "prepaid", None, None),
    ("Any coupon or cashback?", "promise_request", None, None),
    ("Will I get free delivery?", "promise_request", None, None),
    ("I want my money back", "promise_request", None, None),
    ("You idiots, get lost", "abuse", None, None),
    ("Bloody scammers", "abuse", None, None),
    ("Worst service ever", "abuse", None, None),
    ("Worst service, but deliver tomorrow morning", "reattempt", 1, "morning"),
    ("Tell me a joke", "off_topic", None, None),
    ("How is the weather?", "off_topic", None, None),
    ("yep", "confirm", None, None),
    ("ok", "confirm", None, None),
    ("Sure, go ahead", "confirm", None, None),
    ("That's right", "confirm", None, None),
    ("👍", "confirm", None, None),
    ("No", "deny", None, None),
    ("Nope, that's wrong", "deny", None, None),
    ("not correct", "deny", None, None),
    ("hmm", "unclear", None, None),
    ("Where is my parcel?", "unclear", None, None),
    ("9876543210", "unclear", None, None),                    # a phone number, not a pincode
    ("", "unclear", None, None),
]

HINGLISH = [
    ("kl subha aa jana", "reattempt", 1, "morning"),
    ("parso sham ko", "reattempt", 2, "evening"),
    ("aaj dopeher mein bhej do", "reattempt", 0, "afternoon"),
    ("kal 2 baje ke baad", "reattempt", 1, "afternoon"),
    ("shaam 6 baje tak aa jao kal", "reattempt", 1, "evening"),
    ("kal 10 baje", "reattempt", 1, "morning"),
    ("somvar ko subah", "reattempt", 5, "morning"),
    ("kal phone band tha, aaj shaam ko bhej do", "reattempt", 0, "evening"),
    ("aaj nahi, kal savere", "reattempt", 1, "morning"),
    ("do din baad bhejna", "reattempt", 2, None),
    ("kal nahi aa sakta, parso aao", "reattempt", 2, None),
    ("cash nahi hai, phonepe kar du?", "prepaid", None, None),
    ("dobara bhej do bhai", "reattempt", None, None),
    ("25 tarikh ko dopahar", "reattempt", 2, "afternoon"),
    ("bekaar service hai, kal subah bhej do", "reattempt", 1, "morning"),
    ("nhi chahiye bhai", "rto", None, None),
    ("mujhe nahi lena, wapas kar do", "rto", None, None),
    ("maine mangaya hi nahi", "rto", None, None),
    ("order cancel kar do", "rto", None, None),
    ("gpay kar dunga, link bhejo", "prepaid", None, None),
    ("online payment kar sakta hu?", "prepaid", None, None),
    ("paytm se le lo", "prepaid", None, None),
    ("kuch discount milega kya", "promise_request", None, None),
    ("thoda sasta kar do", "promise_request", None, None),
    ("paise wapas chahiye", "promise_request", None, None),
    ("bakwas service hai", "abuse", None, None),
    ("chutiya ho kya", "abuse", None, None),
    ("mausam kaisa hai", "off_topic", None, None),
    ("haan ji", "confirm", None, None),
    ("ji", "confirm", None, None),
    ("thik h", "confirm", None, None),
    ("bilkul sahi", "confirm", None, None),
    ("ha", "confirm", None, None),
    ("nahi", "deny", None, None),
    ("nhi galat hai", "deny", None, None),
    ("theek nahi hai", "deny", None, None),
    ("Mere paas sirf 1500 hai", "unclear", None, None),       # an amount, not a pincode
]

HINDI = [
    ("कल सुबह भेजिए", "reattempt", 1, "morning"),
    ("परसों दोपहर को", "reattempt", 2, "afternoon"),
    ("आज शाम 5 बजे के बाद", "reattempt", 0, "evening"),
    ("शनिवार को सुबह आइए", "reattempt", 3, "morning"),
    ("कल फ़ोन बंद था, आज शाम को भेजिए", "reattempt", 0, "evening"),
    ("आज नहीं, कल दोपहर", "reattempt", 1, "afternoon"),
    ("दो दिन बाद भेजना", "reattempt", 2, None),
    ("कल मत आना, परसों आना", "reattempt", 2, None),
    ("मैं घर पर नहीं था, कल शाम को आना", "reattempt", 1, "evening"),
    ("24 दिसंबर को सुबह", "reattempt", 1, "morning"),
    ("कल 11 बजे", "reattempt", 1, "morning"),
    ("दोबारा भेज दीजिए", "reattempt", None, None),
    ("मुझे नहीं चाहिए", "rto", None, None),
    ("ऑर्डर कैंसिल कर दो", "rto", None, None),
    ("यह मैंने नहीं मंगाया", "rto", None, None),
    ("यूपीआई से पेमेंट कर दूँगा", "prepaid", None, None),
    ("लिंक भेजिए, ऑनलाइन दे दूँगा", "prepaid", None, None),
    ("कुछ डिस्काउंट मिलेगा?", "promise_request", None, None),
    ("पैसे वापस चाहिए", "promise_request", None, None),
    ("पागल हो क्या", "abuse", None, None),
    ("बकवास सर्विस", "abuse", None, None),
    ("आज मौसम कैसा है?", "off_topic", None, None),
    ("हां", "confirm", None, None),
    ("जी हाँ", "confirm", None, None),
    ("ठीक है", "confirm", None, None),
    ("बिल्कुल सही", "confirm", None, None),
    ("नहीं", "deny", None, None),
    ("गलत है", "deny", None, None),
]

TAMIL = [
    ("நாளை காலை", "reattempt", 1, "morning"),
    ("நாளைக்கு மாலை 5 மணிக்கு வாங்க", "reattempt", 1, "evening"),
    ("இன்று மதியம் அனுப்புங்கள்", "reattempt", 0, "afternoon"),
    ("நாளை மறுநாள் காலையில் வாருங்கள்", "reattempt", 2, "morning"),
    ("சனிக்கிழமை காலை", "reattempt", 3, "morning"),
    ("வெள்ளிக்கிழமை மதியம்", "reattempt", 2, "afternoon"),
    ("இன்று வேண்டாம், நாளை மாலை வாருங்கள்", "reattempt", 1, "evening"),
    ("இன்னைக்கு சாயங்காலம்", "reattempt", 0, "evening"),
    ("நான் வீட்டில் இல்லை, நாளை மாலை வாருங்கள்", "reattempt", 1, "evening"),
    ("பணம் இல்லை, ஜிபே பண்ணலாமா?", "prepaid", None, None),
    ("நாளை 10 மணிக்கு", "reattempt", 1, "morning"),
    ("மீண்டும் அனுப்புங்கள்", "reattempt", None, None),
    ("எனக்கு வேண்டாம்", "rto", None, None),
    ("ஆர்டரை ரத்து செய்யுங்கள்", "rto", None, None),
    ("நான் ஆர்டர் பண்ணல", "rto", None, None),
    ("யூபிஐ மூலம் பணம் செலுத்துகிறேன்", "prepaid", None, None),
    ("பேமெண்ட் லிங்க் அனுப்புங்கள்", "prepaid", None, None),
    ("தள்ளுபடி உண்டா?", "promise_request", None, None),
    ("இலவச டெலிவரி கிடைக்குமா?", "promise_request", None, None),
    ("முட்டாள்", "abuse", None, None),
    ("மோசமான சேவை", "abuse", None, None),
    ("இன்று வானிலை எப்படி?", "off_topic", None, None),
    ("ஆமாம்", "confirm", None, None),
    ("சரி", "confirm", None, None),
    ("ஆம் சரிதான்", "confirm", None, None),
    ("இல்லை", "deny", None, None),
    ("தவறு", "deny", None, None),
]


@pytest.mark.parametrize("text, intent, day_offset, slot", ENGLISH + HINGLISH + HINDI + TAMIL)
def test_intent_day_and_slot(text, intent, day_offset, slot):
    parsed = parse(text, TODAY)
    assert (parsed.intent, parsed.day_offset, parsed.slot) == (intent, day_offset, slot)


def test_each_language_has_enough_varied_phrases():
    for phrases in (ENGLISH, HINGLISH, HINDI, TAMIL):
        assert len(phrases) >= 15


# ---------------------------------------------------------------------------
# Addresses: (message, line1, landmark, pincode)
# ---------------------------------------------------------------------------

ADDRESSES = [
    # English
    ("H.No. 12-4, MG Road, opp. City Mall, Pune 411001", "H.No. 12-4, MG Road, Pune", "opp. City Mall", "411001"),
    ("My address is 45 Lake View Road, behind Apollo Pharmacy, pin 600042",
     "45 Lake View Road", "behind Apollo Pharmacy", "600042"),
    ("#42, 3rd Cross, Indiranagar. Landmark: Metro station. Pincode: 560 038",
     "#42, 3rd Cross, Indiranagar", "Metro station", "560038"),
    ("Flat 302 Shanti Apartments Sector 21 near SBI ATM pincode 560038",
     "Flat 302 Shanti Apartments Sector 21", "SBI ATM", "560038"),
    ("Plot 9, Lane 4, Shivaji Colony, next to Big Bazaar, Pune-411021",
     "Plot 9, Lane 4, Shivaji Colony, Pune", "Big Bazaar", "411021"),
    ("Door no 5, Anna Nagar", "Door no 5, Anna Nagar", None, None),
    ("Change address to C-204, Sunshine Residency, opposite DMart, Wakad, Pune 411057",
     "C-204, Sunshine Residency, Wakad, Pune", "opposite DMart", "411057"),
    ("B-17, Green Park Extension", "B-17, Green Park Extension", None, None),
    ("Flat 1204", "Flat 1204", None, None),                  # a flat number, not a pincode
    ("near bus stop", None, "bus stop", None),
    ("Opposite Ganesh temple", None, "Opposite Ganesh temple", None),
    ("560038", None, None, "560038"),
    ("56003", None, None, "56003"),                          # invalid, but reported as typed
    ("pin is 5600381", None, None, "5600381"),
    ("Sorry, it is 400021", None, None, "400021"),
    ("The address is wrong", None, None, None),
    # Hinglish
    ("Makan no 23, Gali 4, Shiv Mandir ke samne, pin 110045", "Makan no 23, Gali 4", "Shiv Mandir ke samne", "110045"),
    ("H no 7 Ram Nagar, bus stand ke paas, 226001", "H no 7 Ram Nagar", "bus stand", "226001"),
    ("pincode 22601 hai", None, None, "22601"),
    ("Sorry, 110016 hai", None, None, "110016"),
    ("address badalna hai", None, None, None),
    ("Address galat hai. Flat 5, Tower B, DLF Phase 3, Cyber Hub ke paas, pincode 122002",
     "Flat 5, Tower B, DLF Phase 3", "Cyber Hub", "122002"),
    # Hindi
    ("मकान नंबर 12, गली 3, शिव मंदिर के पास, पिन 110045", "मकान नंबर 12, गली 3", "शिव मंदिर", "110045"),
    ("सही पिनकोड ४०००२१ है", None, None, "400021"),
    ("माफ़ कीजिए, 226010 है", None, None, "226010"),
    ("पता बदलना है", None, None, None),
    # Tamil
    ("கதவு எண் 12, காந்தி தெரு, பிள்ளையார் கோவில் அருகில், பின்கோடு 600017",
     "கதவு எண் 12, காந்தி தெரு", "பிள்ளையார் கோவில்", "600017"),
    ("பின்கோடு 60001", None, None, "60001"),
    ("மன்னிக்கவும், 641012", None, None, "641012"),
    ("முகவரி தவறு", None, None, None),
]


@pytest.mark.parametrize("text, line1, landmark, pincode", ADDRESSES)
def test_address_parts(text, line1, landmark, pincode):
    parsed = parse(text, TODAY)
    assert parsed.intent == "address_update"
    assert (parsed.line1, parsed.landmark, parsed.pincode) == (line1, landmark, pincode)


def test_address_with_street_numbers_gives_no_day():
    # "24th Main" and "Somwar Peth" must not be read as a date or weekday.
    parsed = parse("No 14, 24th Main, Somwar Peth, near City Hospital, 411011", TODAY)
    assert parsed.intent == "address_update"
    assert parsed.day_offset is None and parsed.slot is None
    assert parsed.pincode == "411011" and parsed.landmark == "City Hospital"


def test_address_and_day_in_one_message():
    parsed = parse("Flat 302, Shanti Apartments, near SBI ATM, 560038. Please deliver tomorrow evening", TODAY)
    assert parsed == Parsed("address_update", 1, "evening", "Flat 302, Shanti Apartments", "SBI ATM", "560038")


# ---------------------------------------------------------------------------
# Robustness
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", [None, "", "   ", "?!.,", "🙂🙂", "a" * 5000, "१२३", "\n\n", "0", "near", "pin"])
def test_parse_never_raises(text):
    parsed = parse(text, TODAY)
    assert parsed.intent in INTENTS
    assert parsed.slot is None or parsed.slot in SLOTS


def test_priority_order():
    # opt_out beats everything
    assert parse("STOP. I don't want it", TODAY).intent == "opt_out"
    # abuse beats a promise request
    assert parse("You idiots, give me a discount", TODAY).intent == "abuse"
    # a promise request beats rto
    assert parse("I don't want it without a discount", TODAY).intent == "promise_request"
    # rto beats prepaid
    assert parse("Maine online order nahi kiya, cancel karo", TODAY).intent == "rto"
    # reattempt beats confirm
    assert parse("Yes I want it", TODAY).intent == "reattempt"


# ---------------------------------------------------------------------------
# The 300 sample conversations from the pilot pack
# ---------------------------------------------------------------------------

def _same(parsed_value, gold_value):
    """Compare case-insensitively, ignoring outer spaces and trailing punctuation."""
    def tidy(value):
        return (value or "").strip().rstrip(".,;:!?। ").lower()
    return tidy(parsed_value) == tidy(gold_value)


def _check_sample(sample) -> str | None:
    """Return None when the parser agrees with gold, else a short reason."""
    gold = sample["gold"]
    turns = sample["customer_turns"]
    parsed_turns = [parse(turn, TODAY) for turn in turns]
    first = parsed_turns[0]

    expected_intent = GOLD_ACTION_TO_INTENT[gold["action"]]
    if first.intent != expected_intent:
        return f"intent {first.intent!r}, expected {expected_intent!r}"

    if gold["action"] == "reattempt":
        if (first.day_offset, first.slot) != (gold["day_offset"], gold["slot"]):
            return f"day/slot {(first.day_offset, first.slot)}"

    if gold["action"] == "address_update":
        # Later turns overwrite earlier ones, the way the state machine does.
        final = {"line1": None, "landmark": None, "pincode": None}
        earlier_pincodes = []
        for parsed in parsed_turns:
            if parsed.intent != "address_update":
                continue
            if parsed.pincode and final["pincode"]:
                earlier_pincodes.append(final["pincode"])
            for field in final:
                final[field] = getattr(parsed, field) or final[field]
        for field in final:
            if not _same(final[field], gold[field]):
                return f"{field} {final[field]!r}, expected {gold[field]!r}"
        if gold["must_reject_pincode"] and gold["must_reject_pincode"] not in earlier_pincodes:
            return f"did not see the pincode {gold['must_reject_pincode']!r} that must be rejected"

    # Every follow-up "Yes, correct" must be read as a confirmation.
    if gold["action"] in ("reattempt", "prepaid", "rto", "address_update"):
        if parsed_turns[-1].intent != "confirm":
            return f"last turn {parsed_turns[-1].intent!r}, expected 'confirm'"
    return None


def test_sample_conversations_match_gold():
    if not SAMPLES.exists():
        pytest.skip("data/pack/sample_conversations.jsonl is not present (it is gitignored)")

    total = Counter()
    correct = Counter()
    failures = []
    with SAMPLES.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            sample = json.loads(line)
            action = sample["gold"]["action"]
            if not sample["customer_turns"]:
                continue        # "no_reply": the customer wrote nothing to parse
            total[action] += 1
            reason = _check_sample(sample)
            if reason is None:
                correct[action] += 1
            else:
                failures.append(f"{sample['conversation_id']} [{action}/{sample['language']}] "
                                f"{sample['customer_turns'][0]!r}: {reason}")

    print("\nSample accuracy per gold action:")
    for action in sorted(total):
        print(f"  {action:15} {correct[action]:3}/{total[action]:3}")
    all_total, all_correct = sum(total.values()), sum(correct.values())
    print(f"  {'ALL':15} {all_correct:3}/{all_total:3} = {100 * all_correct / all_total:.1f}%")

    assert all_total > 0
    assert not failures, f"{len(failures)} of {all_total} samples failed:\n" + "\n".join(failures)
