import json
from pathlib import Path

import pytest

from app.agent.language import detect

SAMPLES = Path(__file__).resolve().parents[2] / "data" / "pack" / "sample_conversations.jsonl"


@pytest.mark.parametrize("text", [
    "I was travelling. Deliver tomorrow in the afternoon please",
    "Yes, correct",
    "Sorry, it is 400021",
    "I never ordered this. Cancel it.",
    "Can I pay online instead?",
    "What is the cricket score today?",
    "You people are useless idiots, stop wasting my time",
    "The address is wrong. It is Flat 302, Shanti Apartments, near SBI ATM, pincode 560038",
    "Please come on Friday after 5 pm",
    "no",
    "Give me 20% discount and I will accept it",
    "Sir please deliver tomorrow",
    "Send me a UPI link, I will pay now",
    "Not interested, send it back",
    "Where is my parcel?",
])
def test_english(text):
    assert detect(text) == "en"


@pytest.mark.parametrize("text", [
    "Main ghar pe nahi tha, parso subah theek hai",
    "Haan sahi hai",
    "Sorry, 110016 hai",
    "kal subah",
    "kl subha aa jana",
    "nhi chahiye bhai",
    "Discount do toh le lunga",
    "UPI link bhej do, abhi pay karta hoon",
    "Pagal ho kya, baar baar message kyun",
    "stop bhejna band karo",
    "Address galat hai. Flat 302, Shanti Apartments, Reliance Fresh ke paas, pincode 226010",
    "Ek accha phone batao",
    "Aaj match kaun jeeta?",
    "I was not home, kal bhej do",             # mostly English, but two Hindi words
    "Maine order hi nahi kiya. Cancel karo",
    "theek hai",
])
def test_hinglish(text):
    assert detect(text) == "hinglish"


@pytest.mark.parametrize("text", [
    "हाँ, सही है",
    "कल सुबह भेजिए",
    "पता गलत है। B-17, Green Park Extension, SBI ATM के पास, पिनकोड 800012",   # Roman address inside
    "माफ़ कीजिए, 226010 है",
    "छूट दो तो ले लूँगा।",
    "आज मैच कौन जीता?",
    "नहीं",
    "रुको",
    "अब नहीं चाहिए, वापस ले जाइए।",
    "नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?",
    "तुम लोग बेकार हो, परेशान मत करो।",
    "जी",
    "UPI से कर दूँगा",
    "परसों शाम",
    "ok ठीक है",
])
def test_hindi(text):
    assert detect(text) == "hi"
    assert detect(text, hint="en") == "hi"      # script beats the hint


@pytest.mark.parametrize("text", [
    "ஆம், சரி",
    "நாளை காலை வாருங்கள்.",
    "முகவரி தவறு. B-17, Green Park Extension, Hanuman temple அருகில், பின்கோடு 600020",
    "மன்னிக்கவும், 641012",
    "தள்ளுபடி கொடுத்தால் வாங்குகிறேன்.",
    "இன்று மேட்ச் யார் ஜெயித்தார்?",
    "இல்லை",
    "நிறுத்து",
    "இனி வேண்டாம், திருப்பி அனுப்புங்கள்.",
    "பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?",
    "நீங்கள் பயனற்றவர்கள், தொல்லை செய்யாதீர்கள்.",
    "சரி",
    "UPI மூலம் செலுத்துகிறேன்",
    "நாளை மறுநாள் மாலை",
    "ok சரி",
])
def test_tamil(text):
    assert detect(text) == "ta"
    assert detect(text, hint="hinglish") == "ta"


@pytest.mark.parametrize("text", ["STOP", "ok", "560038", "👍", "", "   ", "?", "B-17, Green Park Extension, 400021", None])
def test_no_signal_uses_the_hint(text):
    for hint in ("en", "hinglish", "hi", "ta"):
        assert detect(text, hint=hint) == hint
    assert detect(text) == "en"                 # no hint: default to English
    assert detect(text, hint="fr") == "en"      # an unknown hint is ignored


# Review finding 6: our Hinglish read-back asks the customer to type "YES". A bare
# yes or no is the same word in every language, so it must not switch the chat to English.
@pytest.mark.parametrize("text", ["YES", "Yes", "yes.", "No", "NO", "y", "n", "yes please", "Okay, thanks", "sure"])
def test_a_neutral_answer_keeps_the_current_language(text):
    for hint in ("en", "hinglish", "hi", "ta"):
        assert detect(text, hint=hint) == hint
    assert detect(text) == "en"                 # no hint: default to English
    assert detect(text, hint="fr") == "en"      # an unknown hint is ignored


def test_an_answer_with_other_words_still_shows_its_language():
    assert detect("Yes, correct", hint="hinglish") == "en"
    assert detect("No, deliver tomorrow", hint="hi") == "en"
    assert detect("haan ok", hint="en") == "hinglish"
    assert detect("ok sir", hint="ta") == "ta"          # "sir" alone must not turn a Tamil chat into Hinglish
    assert detect("ok ठीक है", hint="en") == "hi"


def test_hint_does_not_override_a_clear_signal():
    assert detect("Please deliver tomorrow", hint="ta") == "en"
    assert detect("kal bhej do", hint="en") == "hinglish"


def test_sample_conversations_language():
    """The first customer turn of every sample should be detected as its labelled language."""
    if not SAMPLES.exists():
        pytest.skip("data/pack/sample_conversations.jsonl is not present (it is gitignored)")
    total = 0
    wrong = []
    with SAMPLES.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            sample = json.loads(line)
            for turn in sample["customer_turns"]:
                total += 1
                # The labelled language is passed as the hint, as the TMS preferred_language would be.
                detected = detect(turn, hint=sample["language"])
                if detected != sample["language"]:
                    wrong.append(f"{sample['conversation_id']} {turn!r}: {detected}, expected {sample['language']}")
    print(f"\nLanguage accuracy on sample turns: {total - len(wrong)}/{total}")
    assert not wrong, "\n".join(wrong)
