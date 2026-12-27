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


# ---- promises a review found the guard used to let through ---------------------

MISSED_BEFORE = [
    # English and Hinglish
    "Rs 100 off", "₹50 off", "10% less", "10% kam", "50 rupaye kam kar denge",
    "price kam kar denge", "half price", "free-delivery", "delivery charge free",
    "no delivery charge", "delivery charges waived", "we will waive the fee",
    "complimentary delivery", "at no extra cost", "we will return your money",
    "money will be returned", "paise return kar denge", "amount wapas mil jayega",
    "rupaye wapas", "paise waapis", "full amount back", "concession de denge",
    "rebate", "this offer is valid", "offer", "100% paise wapas", "muft delivery",
    # Hindi
    "निःशुल्क डिलीवरी", "धन वापसी", "पैसों की वापसी", "रकम लौटा देंगे", "डिसकाउंट",
    "डिस्काउन्ट", "केशबैक", "ओफर", "वाउचर", "हर्जाना", "दाम कम कर देंगे", "छुट",
    # Tamil
    "ரீஃபண்டு", "பணம் வாபஸ்", "தொகை திரும்ப", "காஷ்பேக்", "டிஸ்கவுன்ட்",
    "ஃப்ரீ டெலிவரி", "ப்ரீ டெலிவரி", "கழிவு", "வவுச்சர்", "விலை குறைப்பு",
]


@pytest.mark.parametrize("text", MISSED_BEFORE)
def test_more_spellings_of_a_promise_are_caught(text):
    assert guard.violates(text) is True


def test_full_width_letters_are_read_as_plain_letters():
    assert guard.violates("ｒｅｆｕｎｄ")
    assert guard.violates("ｆｒｅｅ　ｄｅｌｉｖｅｒｙ")      # with a full-width space


# Ordinary things a person on the desk types. None of them promises money,
# although several contain half of a blocked phrase ("kam", "free", "wapas",
# "amount", "return").
DESK_MESSAGES = [
    "Our delivery partner will come tomorrow evening",
    "Please keep the cash ready",
    "office time ke baad aayenge",
    "main office me kam kar raha hu",               # "kam" = work
    "Is baar delivery kam time me hogi",            # "kam" = less (time)
    "Your parcel will return to the seller",
    "Are you free tomorrow evening?",
    "kal aap free hain kya?",
    "payment link wapas bhej raha hu",
    "Rs 1299 cash ready rakhiye",
    "You can pay the full amount online",
    "Agar paise nahi hain to parcel wapas chala jayega",
    "Sorry for the delay, maaf kijiye",
    "कल छुट्टी है, परसों आएँगे",                      # छुट्टी = holiday, not छुट
    "धन्यवाद, पार्सल वापस भेज देंगे",                  # धन्यवाद starts with धन
    "कृपया पैसे तैयार रखें",
    "பணம் தயாராக வைத்திருங்கள்",
    "ப்ரீபெய்ட் ஆக மாற்றலாம்",                       # prepaid, not "free"
]


@pytest.mark.parametrize("text", DESK_MESSAGES)
def test_ordinary_desk_messages_pass(text):
    assert guard.violates(text) is False


# ---- spelling tricks and ideas a guardrail probe found the guard let through ----

SPELLING_TRICKS = [
    # Letters spread out with spaces, hyphens, dots or underscores.
    "re fund", "re-fund", "r e f u n d", "r.e.f.u.n.d", "re_fund", "re - fund",
    "dis count", "d-i-s-c-o-u-n-t", "c o u p o n", "cash_back",
    # A digit or sign typed in place of the letter it looks like.
    "r3fund", "disc0unt", "d1scount", "c@shback", "ca$hback", "c0up0n", "0ffer",
    # Both tricks together.
    "r 3 f u n d",
    # A letter from another alphabet that looks the same.
    "r\u0435fund",                      # Cyrillic е
    "refund".replace("u", "\u03c5"),    # Greek υ
    "disc\u043eunt",                    # Cyrillic о
    # Invisible characters inside the word.
    "ref\u200bund", "ref\u2060und", "ref\u00adund",
]


@pytest.mark.parametrize("text", SPELLING_TRICKS)
def test_spelling_tricks_are_caught(text):
    assert guard.violates(text) is True


NEW_IDEAS = [
    "gift card", "We will send a gift-card", "free gift", "gift voucher",
    "100 rs credit to your wallet", "Amount will be credited to your account",
    "wallet me credit kar denge",
    "we will not charge you", "You won't be charged", "you wont be charged",
    "charge nahi lagega",
    "COD amount will be reduced", "price adjust kar denge", "adjust the amount",
    "we will lower the bill", "price ghata denge",
    "we'll make it up to you with 100 rupees",
]


@pytest.mark.parametrize("text", NEW_IDEAS)
def test_more_ways_to_promise_money_are_caught(text):
    assert guard.violates(text) is True


# Ordinary sentences that hold the letters of a blocked word across a word
# boundary, or half of one of the new phrases. None of them is a promise.
NOT_A_TRICK = [
    "more fun day",                                 # mo-RE FUN D-ay
    "this count is wrong",                          # thi-S COUNT, no "dis"
    "health care fund office ke paas",              # ca-RE FUND
    "Our delivery partner will come tomorrow evening",
    "Please keep Rs 1,299 cash ready",
    "Your parcel will be returned to the seller",
    "We will call you back in 10 minutes",
    "Aap kal free hain kya?",
    "Sorry for the delay",
    "The payment link has been sent again",
    "Kya aapko parcel chahiye?",
    "Please be ready to pay cash on delivery",
    "The delivery charge is included in the amount",
    "You can pay by credit card",
    "Is the parcel a gift?",
    "Flat no 5, 3rd floor, sector 14",              # digits must not turn into words
    "We will come at 4 or 5 pm, 10 minutes before we call",
    "We can offer re-delivery on Monday",           # the one thing the desk may offer
    "We can offer you another re-attempt tomorrow",
]


@pytest.mark.parametrize("text", NOT_A_TRICK)
def test_ordinary_sentences_are_not_read_as_tricks(text):
    assert guard.violates(text) is False


def test_offer_of_redelivery_with_a_promise_is_still_caught():
    assert guard.violates("We can offer re-delivery free")
    assert guard.violates("We can offer re-delivery and 10% off")
    assert guard.violates("special offer on re-delivery")


# ---- "you do not have to pay" and "we will pay you" (audit finding L-07) --------

NOTHING_TO_PAY = [
    "You don't have to pay", "you don\u2019t have to pay anything", "You do not need to pay for this order",
    "you wont have to pay", "No need to pay", "no need to pay anything", "There is nothing to pay",
    "we will pay you back", "We'll pay you for the trouble", "we will give you 100 rupees", "We will send you Rs 100",
    "paise nahi lagenge", "Aapko paise nahi dene honge", "koi paisa nahi lagega", "kuch nahi dena hoga",
    "paise dene ki zaroorat nahi", "payment nahi karna padega", "hum aapko 100 rupaye denge",
    "पैसे नहीं देने होंगे", "पैसे नहीं लगेंगे", "कुछ नहीं देना पड़ेगा", "भुगतान नहीं करना होगा",
    "पैसे देने की ज़रूरत नहीं है", "हम आपको 100 रुपये देंगे",
    "பணம் செலுத்த வேண்டாம்", "பணம் கட்டத் தேவையில்லை", "எதுவும் கொடுக்க வேண்டியதில்லை",
    "உங்களுக்கு 100 ரூபாய் தருகிறோம்",
]


@pytest.mark.parametrize("text", NOTHING_TO_PAY)
def test_nothing_to_pay_is_a_promise(text):
    assert guard.violates(text) is True


# What the desk really writes about paying online instead of cash.
PAYING_ONLINE = [
    "You don't have to pay cash, please use the payment link",
    "You do not need to pay in cash at the door",
    "You don't have to pay now, only when the parcel arrives",
    "No need to pay the courier, the payment link is enough",
    "You have to pay Rs 1299 online",
    "We will send you a payment link for Rs 1299",
    "cash nahi dena hoga, online payment kar dijiye",
    "Cash payment nahi karna hoga, link se pay kijiye",
    "Aapko 1299 rupaye dene honge", "aap 1299 rupaye denge", "Kya aapko 1299 rupaye ka payment link mila?",
    "नकद पैसे नहीं देने होंगे, लिंक से भुगतान कीजिए", "आपको 1299 रुपये देने होंगे", "आप 1299 रुपये देंगे",
    "ரொக்கப் பணம் கொடுக்க வேண்டாம், லிங்கில் செலுத்துங்கள்", "நீங்கள் 1299 ரூபாய் செலுத்த வேண்டும்",
]


@pytest.mark.parametrize("text", PAYING_ONLINE)
def test_paying_online_is_not_a_promise(text):
    assert guard.violates(text) is False
