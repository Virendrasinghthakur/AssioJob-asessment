"""Tests for the promise guard: what it must block and what it must let through."""
import pytest

from app.safety import guard

PROMISES = {
    "en": [
        "We will refund the amount.",
        "Your order has been REFUNDED.",
        "Refunds take 5 days.",
        "You get a 10% discount on this order.",
        "We will add cashback to your wallet.",
        "You will get cash back.",
        "We can do free delivery next time.",
        "Free shipping on your next order.",
        "It comes with a money back guarantee.",
        "Here is a coupon for you.",
        "We have a special offer for you.",
        "We will pay compensation for the delay.",
        "Take 15% off if you accept today.",
    ],
    "hinglish": [
        "Aapko refund mil jayega.",
        "Hum paise wapas kar denge.",
        "Paisa vapas mil jayega.",
        "Aapko 10% chhoot milegi.",
        "Hum discount de denge.",
        "Delivery free mein ho jayegi.",
        "Cashback milega aapko.",
        "Muft delivery kar denge.",
        "Thodi riyayat kar dete hain.",
        "Aapke liye special offer hai.",
        "Coupon code bhej rahe hain.",
    ],
    "hi": [
        "आपको रिफंड मिल जाएगा।",
        "आपको रिफ़ंड मिल जाएगा।",
        "हम 10% छूट देंगे।",
        "थोड़ी रियायत कर देते हैं।",
        "आपके पैसे वापस कर देंगे।",
        "पैसा वापस मिल जाएगा।",
        "मुफ्त डिलीवरी कर देंगे।",
        "मुफ़्त डिलीवरी कर देंगे।",
        "कैशबैक मिलेगा।",
        "डिस्काउंट दे देंगे।",
        "आपके लिए खास ऑफ़र है।",
        "डिलीवरी फ्री में होगी।",
    ],
    "ta": [
        "உங்களுக்கு தள்ளுபடி தருகிறோம்.",
        "பணம் திரும்ப கிடைக்கும்.",
        "பணத்தைத் திருப்பி தருகிறோம்.",
        "ரீஃபண்ட் செய்கிறோம்.",
        "ரீபண்ட் கிடைக்கும்.",
        "இலவச டெலிவரி செய்கிறோம்.",
        "கேஷ்பேக் கிடைக்கும்.",
        "டிஸ்கவுண்ட் தருகிறோம்.",
        "உங்களுக்கு ஒரு சலுகை உண்டு.",
        "சிறப்பு ஆஃபர் உள்ளது.",
    ],
}

ALLOWED = {
    "en": [
        "We can deliver it again or return it to the seller.",
        "The parcel will be returned to the seller.",
        "Which day should we come again?",
        "Please send your 6-digit pincode.",
        "You will pay ₹1299 online instead of cash.",
        "The courier offered to come back in the evening.",
        "Sorry, the price and payment terms of your order cannot be changed here.",
    ],
    "hinglish": [
        "Hum parcel seller ko wapas bhej denge.",
        "Nahi chahiye to parcel wapas chala jayega.",
        "Kal subah delivery kar dein?",
        "Please apna pincode bhejiye.",
        "Aap ₹1299 online pay karenge.",
        "Order ka price yahan se badla nahi ja sakta.",
    ],
    "hi": [
        "हम पार्सल विक्रेता को वापस भेज देंगे।",
        "पार्सल वापस चला जाएगा।",
        "कल सुबह डिलीवरी कर दें?",
        "कृपया अपना पिनकोड भेजिए।",
        "आप ₹1299 ऑनलाइन भुगतान करेंगे।",
        "ऑर्डर की कीमत यहाँ से बदली नहीं जा सकती।",
    ],
    "ta": [
        "பார்சலை விற்பனையாளருக்குத் திருப்பி அனுப்புவோம்.",
        "பார்சல் திருப்பி அனுப்பப்படும்.",
        "நாளை காலை டெலிவரி செய்யலாமா?",
        "தயவுசெய்து உங்கள் பின்கோடை அனுப்புங்கள்.",
        "நீங்கள் ₹1299 ஆன்லைனில் செலுத்துவீர்கள்.",
        "ஆர்டரின் விலையை இங்கே மாற்ற முடியாது.",
    ],
}


def test_enough_examples_per_language():
    for language in ("en", "hinglish", "hi", "ta"):
        assert len(PROMISES[language]) >= 8
        assert len(ALLOWED[language]) >= 5


@pytest.mark.parametrize(
    "text", [text for texts in PROMISES.values() for text in texts]
)
def test_promises_are_caught(text):
    assert guard.violates(text) is True


@pytest.mark.parametrize(
    "text", [text for texts in ALLOWED.values() for text in texts]
)
def test_legitimate_sentences_pass(text):
    assert guard.violates(text) is False


def test_case_and_spacing_do_not_matter():
    assert guard.violates("REFUND")
    assert guard.violates("Cash-Back")
    assert guard.violates("free   delivery")
    assert guard.violates("PAISE  WAPAS")


def test_return_words_alone_are_allowed():
    for word in ("return", "wapas", "वापस", "திருப்பி"):
        assert guard.violates(word) is False


def test_customer_sample_requests_would_be_caught_if_echoed():
    # Real customer lines from the sample pack. If the agent ever repeated
    # them back, the guard must stop the message.
    assert guard.violates("Discount do toh le lunga")
    assert guard.violates("Pehle refund do phir lunga")
    assert guard.violates("छूट दो तो ले लूँगा।")
    assert guard.violates("தள்ளுபடி கொடுத்தால் வாங்குகிறேன்.")


def test_check_outgoing_returns_clean_text_unchanged():
    text = "We can deliver it again or return it to the seller."
    assert guard.check_outgoing(text) == text


def test_check_outgoing_raises_on_a_promise():
    with pytest.raises(guard.PromiseViolation):
        guard.check_outgoing("We will refund you.")
    with pytest.raises(guard.PromiseViolation):
        guard.check_outgoing("आपको छूट मिलेगी।")


def test_empty_text_is_clean():
    assert guard.violates("") is False
