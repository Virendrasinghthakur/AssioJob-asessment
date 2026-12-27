"""Read one customer message with plain rules (no LLM).

parse() turns a message in English, Hinglish, Hindi or Tamil into a Parsed
result. When the rules cannot decide, the intent is "unclear" and the caller
falls back to the LLM. Everything here is keyword lists and short regexes so
that each decision can be explained.

Layout of this file:
  1. Text clean-up and the keyword matcher
  2. STOP / opt-out
  3. Keyword lists for each intent
  4. Day (which date the customer wants)
  5. Slot (morning / afternoon / evening)
  6. Address (line1, landmark, pincode)
  7. parse(), which puts it together in priority order
"""
import re
import unicodedata
from datetime import date

from app.agent.outcome import Parsed

# ---------------------------------------------------------------------------
# 1. Text clean-up and the keyword matcher
# ---------------------------------------------------------------------------

# Character fixes applied before any matching, so one spelling of a keyword
# covers the common typing variants.
CHAR_FIXES = {
    0x093C: None,       # Devanagari nukta: "माफ़" and "माफ" become the same
    0x0901: 0x0902,     # chandrabindu to anusvara: "हाँ" and "हां" become the same
    0x0964: ".",        # danda "।" (Hindi full stop)
    0x0965: ".",        # double danda
    0x2018: "'", 0x2019: "'",       # curly apostrophes: don’t -> don't
    0x201C: '"', 0x201D: '"',
    0x200B: None, 0x200C: None, 0x200D: None,   # zero-width characters
}
# Hindi and Tamil digits become 0-9, so "४०००२१" is read as the pincode 400021.
for _i in range(10):
    CHAR_FIXES[0x0966 + _i] = str(_i)
    CHAR_FIXES[0x0BE6 + _i] = str(_i)

DEVANAGARI = r"\u0900-\u097F"
TAMIL = r"\u0B80-\u0BFF"
HAS_DEVANAGARI = re.compile(f"[{DEVANAGARI}]")
HAS_TAMIL = re.compile(f"[{TAMIL}]")
HAS_DIGIT = re.compile(r"\d")


def _clean(text: str) -> str:
    """Normalise the characters but keep upper/lower case (addresses need it)."""
    # NFKC also turns full-width letters and digits ("ＳＴＯＰ", "５６００３８")
    # into the plain ones, so every rule below sees one spelling.
    text = unicodedata.normalize("NFKC", text or "")
    text = text.translate(CHAR_FIXES)
    return re.sub(r"\s+", " ", text).strip()


def _word_pattern(word: str) -> str:
    """Regex text for one keyword or phrase.

    - Roman words match whole words only ("kal" must not match "kalam").
    - A trailing "*" means "any ending": "bhej*" matches bhejo, bhejna, bhejdo.
    - Python's \\b does not work inside Hindi and Tamil words (vowel signs are
      not "word characters"), so those scripts get their own boundaries.
    - Tamil joins endings to a word ("காலை" + "யில்"), so a Tamil keyword only
      has to match at the start of a word.
    """
    word = _clean(word).lower()
    any_ending = word.endswith("*")
    word = word.rstrip("*")
    # A space in a phrase matches any amount of white space.
    body = r"\s+".join(re.escape(part) for part in word.split())

    if HAS_TAMIL.search(word):
        return f"(?<![{TAMIL}]){body}"
    if HAS_DEVANAGARI.search(word):
        end = "" if any_ending else f"(?![{DEVANAGARI}])"
        return f"(?<![{DEVANAGARI}]){body}{end}"

    start = r"\b" if word[0].isalnum() else ""
    if any_ending:
        end = r"\w*"
    else:
        end = r"\b" if word[-1].isalnum() else ""
    return f"{start}{body}{end}"


def _alternatives(words) -> str:
    """Regex text matching any of the keywords, longest first."""
    patterns = [_word_pattern(word) for word in sorted(words, key=len, reverse=True)]
    return "(?:" + "|".join(patterns) + ")"


def _matcher(*word_lists) -> re.Pattern:
    """Compile keyword lists into one regex. Use on cleaned, lower-case text."""
    words = [word for word_list in word_lists for word in word_list]
    return re.compile(_alternatives(words))


# ---------------------------------------------------------------------------
# 2. STOP / opt-out
# ---------------------------------------------------------------------------

# A message that is only one of these words (any case, any punctuation around
# it) is an opt-out. "ruko" / "रुको" is not here: it means "wait" (owner's decision).
# "स्टॉप" and "ஸ்டாப்" are the English word typed in Hindi or Tamil letters.
STOP_ALONE = {
    "stop", "unsubscribe", "optout", "स्टॉप", "स्टाप", "நிறுத்து", "நிறுத்துங்கள்",
    "ஸ்டாப்",
}

# Phrases that mean "do not message me again" wherever they appear.
OPT_OUT_EN = [
    "unsubscribe*", "opt out", "opt-out", "optout",
    "stop messaging", "stop texting", "stop sending", "stop message*", "stop msg*",
    "stop calling", "stop contacting", "stop whatsapp*", "stop sms",
    "don't message", "dont message", "do not message", "don't text", "dont text", "do not text",
    "don't contact", "dont contact", "do not contact", "don't msg", "dont msg",
    "no more message*", "no more msg*", "remove my number", "remove me",
]
OPT_OUT_HINGLISH = [
    "bhejna band",
    "message mat", "msg mat", "sms mat", "message na bhej*", "msg na bhej*",
    "message band", "msg band", "message nahi chahiye", "msg nahi chahiye",
]
OPT_OUT_HI = [
    "भेजना बंद",
    "मैसेज मत", "मेसेज मत", "संदेश मत", "मैसेज बंद", "संदेश बंद", "मैसेज नहीं चाहिए",
]
# Not the bare stem "நிறுத்த": it also starts "நிறுத்தம்", a bus stop, which
# is one of the most common landmarks in a Tamil address.
OPT_OUT_TA = [
    "நிறுத்து", "நிறுத்தவும்", "நிறுத்திடு", "நிறுத்திவிடு", "மெசேஜ் வேண்டாம்", "மெசேஜ் அனுப்ப வேண்டாம்", "மெசேஜ் அனுப்பாத",
    "செய்தி அனுப்ப வேண்டாம்", "செய்தி அனுப்பாத", "குறுஞ்செய்தி வேண்டாம்",
]
OPT_OUT_PHRASES = _matcher(OPT_OUT_EN, OPT_OUT_HINGLISH, OPT_OUT_HI, OPT_OUT_TA)
# "don't send me any more messages": a negation, "send", then a message word
# within a few words. ("Don't send the parcel" is a refusal, not an opt-out.)
OPT_OUT_NO_MESSAGES = re.compile(
    r"\b(?:don't|dont|do not|never|stop)\s+send(?:ing)?\s+(?:\w+\s+){0,3}(?:messages?|msgs?|sms|texts?|whatsapp)\b"
)

# "band karo" means "switch it off / stop it". It is an opt-out when it is
# about our messages, or when it is (nearly) the whole message. In a longer
# sentence it is about something else: "phone band karo aur kal aao".
SWITCH_OFF = _matcher([
    "band karo", "band kar do", "band kardo", "band kijiye", "band karein", "band kar dijiye",
    "bandh karo", "bandh kar do",
    "बंद करो", "बंद कर दो", "बंद कीजिए", "बंद करें", "बंद कर दीजिए",
])
MESSAGE_WORDS = _matcher([
    "message*", "msg*", "sms", "whatsapp*", "text*", "bhejna",
    "मैसेज", "मेसेज", "संदेश", "भेजना",
])
MAX_WORDS_FOR_SWITCH_OFF = 4

# The word "stop" used in another sense. These are removed before we look for
# a leftover "stop". "stop wasting my time" is abuse in the sample data, and
# "bus stop" is a landmark. "stop the delivery" is a cancellation (see RTO).
STOP_OTHER_SENSES = _matcher([
    "stop wasting", "stop bothering", "stop irritating", "stop disturbing", "stop harassing",
    "bus stop", "bus stand stop", "auto stop", "stop sign",
    # Other stops that are places, and shops with "stop" in the name.
    "bus-stop", "metro stop", "last stop", "next stop", "tram stop", "train stop", "truck stop",
    "rickshaw stop", "school stop", "one stop", "stop & shop", "stop and shop", "stop n shop",
    "stop by",                                          # "please stop by tomorrow" is a visit
    "non stop", "non-stop", "nonstop", "full stop",
    "don't stop", "dont stop", "do not stop",
    # "the delivery boy did not stop at my house" is a complaint.
    "not stop", "didn't stop", "didnt stop", "never stop", "not even stop", "didn't even stop",
    "didnt even stop",
    "stop the delivery", "stop the order", "stop the parcel", "stop the shipment",
    "stop delivery", "stop order", "stop this order", "stop my order",
    "stop this delivery", "stop my delivery", "stop this parcel", "stop my parcel",
    # Hinglish word order: "delivery stop kar do" (also a cancellation).
    "delivery stop", "order stop", "parcel stop",
])
# A leftover "stop" is an opt-out only where it reads as a command: within
# the first three words of the message or of a sentence ("stop", "please stop
# this", "ok. stop it"), or as the very last word ("I said stop"). In the
# middle of a sentence it is some other use of the word, and an opt-out cannot
# be undone, so we do not guess.
STOP_COMMAND = re.compile(r"(?:^|[.!?,;:])\s*(?:[a-z']+\s+){0,2}stop\b|\bstop\W*$")
# "near Kothrud stop": a stop named as a landmark.
STOP_AS_LANDMARK = re.compile(r"\b(?:near|opposite|opp|behind|beside|at)\s+(?:[\w-]+\s+){0,3}stop\b")

# "Swargate stop" as one whole part of an address, or as the answer to "which
# landmark?": one to three words that end in "stop".
STOP_AS_PLACE = re.compile(r"(?:^|(?<=[,.;:!?]))\s*((?:[^\s,.;:!?]+\s+){1,3})stop\s*(?=$|[,.;:!?])")
# ... but not with one of these words: "please stop", "I said stop". An opt-out
# must not be missed, so this list is long on purpose.
NOT_A_STOP_NAME = _matcher([
    "please", "pls", "plz", "kindly", "just", "said", "say", "saying", "told", "tell", "asked", "ok", "okay", "now", "to",
    "and", "so", "must", "should", "can", "will", "would", "want", "need", "sir", "madam", "bro", "bhai", "yaar", "yes",
    "no", "not", "never", "don't", "dont", "haan", "nahi", "nhi", "mat", "i", "i'm", "you", "u", "me", "my", "we", "it", "this",
    "that", "these", "all", "everything", "message*", "msg*", "sms", "text*", "whatsapp", "call*", "chat*", "spam*", "abhi",
    "ab", "bas", "band", "karo", "kar", "hello", "hi", "hey", "guys", "people", "dellivery", "immediately", "once", "again",
    "already", "enough", "alone", "stop", "more", "why", "wait", "ruko", "today", "right", "go", "off", "away", "leave", "sorry",
    "thanks", "landmark", "address", "here", "everyone", "everybody", "order", "parcel", "flat", "house",
])

# Everything that is not a letter (of any script) or a combining mark.
NOT_A_LETTER = re.compile(rf"[^a-z{DEVANAGARI}{TAMIL}]")


def _drop_stops_that_are_places(low: str) -> str:
    """Blank out "Swargate stop", but keep "please stop"."""
    def blank_if_place(found: re.Match) -> str:
        name = found.group(1)
        is_command = NOT_A_STOP_NAME.search(name) or ABUSE_STRONG.search(name)
        return found.group() if is_command else " "
    return STOP_AS_PLACE.sub(blank_if_place, low)


def is_stop(text: str, expecting_landmark: bool = False) -> bool:
    """True when the customer is opting out of messages.

    `expecting_landmark`: we have just asked for a landmark, so "Kothrud stop"
    is the answer. "stop" alone and "please stop" still opt out.

    Legal's rule is strict, so a "stop" that reads as a command always counts.
    But an opt-out is written at once and cannot be undone, so "stop" as part
    of an address or a complaint ("near the last stop") must not count.
    """
    low = _clean(text).lower()
    if NOT_A_LETTER.sub("", low) in STOP_ALONE:
        return True
    if OPT_OUT_PHRASES.search(low) or OPT_OUT_NO_MESSAGES.search(low):
        return True
    if SWITCH_OFF.search(low):
        if MESSAGE_WORDS.search(low) or len(low.split()) <= MAX_WORDS_FOR_SWITCH_OFF:
            return True
    without_other_senses = STOP_AS_LANDMARK.sub(" ", STOP_OTHER_SENSES.sub(" ", low))
    # Only a pincode shows that the message is an address: "Flat 12 stop" still opts out.
    if expecting_landmark or PIN_SIX_DIGITS.search(low):
        without_other_senses = _drop_stops_that_are_places(without_other_senses)
    return bool(STOP_COMMAND.search(without_other_senses))


# ---------------------------------------------------------------------------
# 3. Keyword lists for each intent
# ---------------------------------------------------------------------------

# --- Abuse. "Strong" closes the chat, unless the same message also asks for
# something we can do (see _parse). "Mild" words are complaints
# ("useless service"); they only count as abuse when the message asks for
# nothing else, so "bekaar service hai, kal bhej do" still gets rescued.
ABUSE_STRONG_EN = [
    "idiot*", "stupid*", "fool", "fools", "foolish", "moron*", "bastard*", "bloody", "shut up",
    # Not a bare "thief": "a thief stole my phone" explains a missed call.
    "go to hell", "get lost", "fuck*", "bullshit", "asshole*", "bitch*", "scammer*", "you thief", "thieves",
    # Not "shit*": that would match the name Shital and "Shitla Mata Mandir".
    "shit", "shitty",
    "cheater*", "liar*", "wasting my time", "waste of time", "waste my time",
]
ABUSE_STRONG_HINGLISH = [
    # "kutta" (dog) and "saala" (brother-in-law) are everyday words: "gate pe
    # kutta hai", "saale ki shaadi hai". Only the forms aimed at us are insults.
    "pagal", "paagal", "gadha", "gadhe", "ullu", "kamina", "kamine", "harami",
    "kutte ho", "kutta ho", "tum kutte", "tu kutta", "kutte kamine", "kutte saale",
    "saale chor", "saale kamine", "saale kutte", "saala chor", "tu saala", "tum saale",
    "haramkhor", "chutiya", "chutiye", "madarchod", "behenchod", "bhenchod",
    "bhosdi*", "gandu", "gaandu", "nikamma", "nikamme",
    # "chor" (thief) is only an insult when it is aimed at us: "Chor Bazaar" is a market.
    "chor ho", "chor hai", "chor hain", "chor log", "chor company", "chor saale",
    "tum chor", "tum log chor", "aap chor", "sab chor", "sabhi chor",
    # "Bewakoof" is also a brand in the pilot, so only the insulting phrases count.
    "bewakoof ho", "bewakoof log", "bewakoof bana*", "bewakoof samjh*", "bevkoof", "bewkoof",
    "dimaag mat kha*", "dimag mat kha*", "bheja mat kha*", "sir mat kha*", "sar mat kha*",
    "bhaad mein", "bhaad me", "bhad me", "bhad mein",
    "tang mat kar*", "pareshan mat kar*", "pareshaan mat kar*",
    "baar baar message", "bar bar message", "baar baar msg", "bar bar msg",
    "chup raho", "chup kar*", "muh band",
    # "podi" / "போடி" are left out: Podi (Bodi) is a town and "podi" is a food.
    "loosu", "muttal", "poda",
]
ABUSE_STRONG_HI = [
    "पागल", "बेवकूफ", "गधा", "गधे", "उल्लू", "कमीना", "कमीने", "हरामी",
    "कुत्ते हो", "कुत्ता हो", "तुम कुत्ते", "तू कुत्ता", "साले चोर", "साले कमीने", "तुम साले", "तू साला",
    "हरामखोर", "निकम्मा", "निकम्मे",
    "चोर हो", "चोर है", "चोर हैं", "चोर लोग", "चोर कंपनी", "तुम चोर", "आप चोर", "सब चोर",
    "परेशान मत कर*", "तंग मत कर*", "दिमाग मत खा*", "भाड़ में", "चुप रहो", "चुप कर*",
    "बार बार मैसेज", "बार-बार मैसेज",
]
ABUSE_STRONG_TA = [
    # "நாயே" is "you dog"; plain "நாய்" is the dog at the gate.
    "முட்டாள்", "லூசு", "நாயே", "பைத்தியம்", "போடா", "வாயை மூடு", "சனியன்",
    "திருடன்", "திருடர்", "ஏமாற்றுக்கார",
    "தொல்லை செய்யாத", "தொல்லை பண்ணாத", "தொல்லை கொடுக்காத",
    "தொந்தரவு செய்யாத", "தொந்தரவு பண்ணாத",
    # "You are (all) dogs": only right after "you".
    "நீங்க எல்லாம் நாய்", "நீங்கள் எல்லாம் நாய்", "நீங்க நாய்", "நீங்கள் நாய்", "நீ நாய்", "நீ ஒரு நாய்",
]
ABUSE_STRONG = _matcher(ABUSE_STRONG_EN, ABUSE_STRONG_HINGLISH, ABUSE_STRONG_HI, ABUSE_STRONG_TA)

ABUSE_MILD_EN = [
    "useless", "worst", "pathetic", "rubbish", "nonsense", "terrible", "horrible", "disgusting",
    "fraud*", "scam", "cheat*", "irritating", "annoying", "third class", "harass*",
]
ABUSE_MILD_HINGLISH = [
    "bekaar", "bekar", "bakwas", "bakwaas", "ghatiya", "faltu", "faaltu", "time waste",
    "dhokha", "dhokhebaaz", "loot*",
]
ABUSE_MILD_HI = ["बेकार", "बकवास", "घटिया", "फालतू", "धोखा", "धोखेबाज", "लुटेरे"]
ABUSE_MILD_TA = ["பயனற்ற", "மோசம்", "மோசமான", "கேவலம்", "தொல்லை", "தொந்தரவு", "வீண்"]
ABUSE_MILD = _matcher(ABUSE_MILD_EN, ABUSE_MILD_HINGLISH, ABUSE_MILD_HI, ABUSE_MILD_TA)

# --- Promise requests: discount, refund, cashback, free delivery.
# Plain "free" is not listed: "I am free tomorrow" is a re-attempt.
PROMISE_EN = [
    "discount*", "refund*", "cashback", "cash back", "coupon*", "voucher*", "promo*", "offer*",
    "rebate", "compensation", "money back", "concession", "waive*",
    "free delivery", "free shipping", "free gift", "for free", "free of cost",
    "% off", "percent off", "% less", "less price", "lower price", "reduce the price",
    "lower the price", "reduce price", "price reduce",
]
PROMISE_HINGLISH = [
    # Not "chhut" alone ("delivery chhut gayi": it was missed), not "paise kam"
    # ("mere paas paise kam hain": short of cash) and not "kam kar*" ("office
    # me kam kar raha hu": "kam" is also how people type "kaam", work).
    "chhoot", "chhut do", "chhut de*", "chhut milegi", "chhut milega", "muft", "free me", "free mein",
    "sasta*", "saste",
    "price kam", "daam kam", "dam kam", "rate kam", "paise kam kar*", "paisa kam kar*",
    "kam kar do", "kam kardo", "kam karo", "kam kar dijiye", "kam kijiye",
    "paise wapas", "paisa wapas", "paise vapas", "paisa vapas",
]
PROMISE_HI = [
    "छूट", "डिस्काउंट", "रिफंड", "कैशबैक", "कूपन", "ऑफर", "मुफ्त", "फ्री डिलीवरी", "फ्री में",
    "पैसे वापस", "पैसा वापस", "दाम कम", "कीमत कम", "रेट कम", "कम कर*", "सस्ता", "सस्ते",
]
PROMISE_TA = [
    "தள்ளுபடி", "டிஸ்கவுண்ட்", "ரீஃபண்ட்", "ரிஃபண்ட்", "ரீபண்ட்", "கேஷ்பேக்", "கூப்பன்", "ஆஃபர்",
    "இலவச", "விலை குறை", "விலையை குறை", "பணத்தை திரும்ப", "பணம் திரும்ப", "பணத்தை திருப்பி", "பணம் திருப்பி",
]
PROMISE = _matcher(PROMISE_EN, PROMISE_HINGLISH, PROMISE_HI, PROMISE_TA)

# --- RTO: does not want the parcel, or never ordered it.
RTO_EN = [
    "don't want", "dont want", "do not want", "not want", "no longer want", "no longer need",
    "don't need", "dont need", "do not need", "not needed", "not required",
    "never placed", "not placed", "did not place", "didn't place", "didnt place",
    "never ordered", "not ordered", "did not order", "didn't order", "didnt order",
    "haven't ordered", "havent ordered", "have not ordered", "not my order", "not mine",
    # Not a bare "return": "I return home at 6" is not a refusal. Nor "return
    # to": "I return to Delhi on Friday".
    # Not "cancelled": "why was my delivery cancelled?" and "my flight got
    # cancelled" report something, they do not ask for a cancellation.
    "cancel", "cancel it", "cancelling", "canceling", "cancellation",
    "return it", "return this", "return the", "return to sender", "return to seller",
    "return to the sender", "return to the seller", "return order",
    "return parcel", "please return it", "please return this", "want to return", "send it back", "send back",
    "take it back", "let it go back", "rto",
    "not interested", "refuse to accept", "i refuse",
    "won't accept", "wont accept", "will not accept",
    "not accepting", "stop the delivery", "stop the order", "stop delivery", "stop order",
    "stop this delivery", "stop my delivery", "stop this order", "stop my order",
    # Never ordered it.
    "who ordered", "not my parcel", "not my package", "not our order", "wrong person",
]
RTO_HINGLISH = [
    "nahi chahiye", "nahin chahiye", "nhi chahiye", "nai chahiye", "nahi chaiye", "nhi chaiye",
    "nahi chahie", "chahiye nahi", "chahiye hi nahi", "nahi chaheye",
    "nahi lena", "nhi lena", "nahi lunga", "nahi lungi", "nahi loonga", "nhi lunga",
    "nahi mangaya", "nahi mangwaya", "nahi manga*", "mangaya hi nahi", "mangwaya hi nahi",
    "order nahi kiya", "order hi nahi kiya", "order nhi kiya", "order nahin kiya",
    "order hi nhi kiya", "order nahi kia", "order kiya hi nahi",
    "mat bhejo", "mat bhejna", "mat bhejiye", "mat lao", "mat lana",
    # "wapas le aao" (bring it back to me) is the opposite: see NOT_A_REFUSAL.
    "wapas le*", "wapas kar*", "wapas bhej*", "vapas le*", "vapas kar*", "vapas bhej*",
    "waapas le*", "waapas kar*", "wapis le*", "wapis kar*", "wapis bhej*", "return kar*",
    "delivery stop", "order stop", "parcel stop", "delivery rok*", "order rok*",
    "zarurat nahi", "zaroorat nahi", "jarurat nahi", "jaroorat nahi",
    # "mana kar do" (refuse it) ends in "kar do", which alone would read as a yes.
    "mana kar*", "refuse kar*", "reject kar*",
    # Never ordered it: "pata nahi kisne mangaya", "ye mera order nahi hai".
    "kisne order", "kisne mangaya", "kisne mangwaya", "kisne manga*", "kisne bheja",
    "kisi ne order nahi", "mera order nahi", "mera parcel nahi", "mera nahi hai", "hamara nahi hai",
    "vendam", "vendaam", "venda", "thevai illai",
]
RTO_HI = [
    "नहीं चाहिए", "नही चाहिए", "नहीं चाहिये", "नही चाहिये", "चाहिए नहीं",
    "नहीं लेना", "नही लेना", "नहीं लूंगा", "नहीं लूंगी", "नही लूंगा", "जरूरत नहीं", "जरूरत नही",
    "ऑर्डर नहीं किया", "आर्डर नहीं किया", "ऑर्डर ही नहीं किया", "आर्डर ही नहीं किया",
    "ऑर्डर नही किया", "आर्डर नही किया", "नहीं मंगाया", "नहीं मंगवाया", "मंगाया ही नहीं",
    "रद्द*", "कैंसिल*", "कैंसल*", "रिटर्न*", "लौटा*",
    "वापस ले*", "वापस कर*", "वापस भेज*", "मत भेजो", "मत भेजिए", "मत लाओ", "मत लाइए",
    "मना कर*", "रिजेक्ट कर*",
    # Never ordered it.
    "किसने ऑर्डर", "किसने आर्डर", "किसने मंगाया", "किसने मंगवाया", "किसने भेजा",
    "मेरा ऑर्डर नहीं", "मेरा आर्डर नहीं", "मेरा पार्सल नहीं", "मेरा नहीं है",
]
RTO_TA = [
    "வேண்டாம்", "வேணாம்", "தேவையில்லை", "தேவை இல்லை",
    "ஆர்டர் செய்யவில்லை", "ஆர்டர் பண்ணவில்லை", "ஆர்டர் பண்ணல", "ஆர்டர் செய்யல",
    "ரத்து", "கேன்சல்", "ரிட்டர்ன்", "திருப்பி அனுப்ப", "திரும்ப அனுப்ப", "வாங்க மாட்டேன்",
    # "வாங்க" is "please come" but also "to buy": these say "I will not buy it".
    "வாங்க விரும்பவில்லை", "வாங்க விருப்பமில்லை", "வாங்க விருப்பம் இல்லை", "வாங்க முடியாது",
    "வாங்க போவதில்லை",
    # Never ordered it: "who ordered this", "this is not mine", "I did not buy it".
    "யார் ஆர்டர்", "ஆர்டர் செய்யவே இல்லை", "ஆர்டர் பண்ணவே இல்ல", "என்னுடையது இல்லை",
    "என்னுடையது அல்ல", "என் ஆர்டர் இல்லை", "என்னுடைய ஆர்டர் இல்லை", "வாங்கவில்லை",
]
RTO = _matcher(RTO_EN, RTO_HINGLISH, RTO_HI, RTO_TA)

# "Don't cancel" is the opposite of an RTO: the customer wants the parcel.
KEEP_ORDER = _matcher([
    "don't cancel", "dont cancel", "do not cancel", "not cancel", "cancel mat", "cancel nahi",
    "didn't cancel", "didnt cancel", "never cancel", "never cancelled",
    "don't stop", "dont stop", "do not stop",
    "cancel na", "don't return", "dont return", "do not return", "return mat", "wapas mat",
    "mat cancel", "mat karo cancel", "mat return", "mat karo return",
    "don't want to cancel", "dont want to cancel", "do not want to cancel", "not want to cancel",
    "don't want to return", "dont want to return", "do not want to return", "not want to return",
    "return nahi", "wapas nahi", "vapas nahi", "vapas mat",
    "रद्द मत", "कैंसिल मत", "वापस मत", "रद्द नहीं", "कैंसिल नहीं", "वापस नहीं",
    "मत करो कैंसिल", "मत करो रद्द",
    "ரத்து செய்ய வேண்டாம்", "ரத்து செய்யாத", "ரத்து பண்ண வேண்டாம்", "ரத்து வேண்டாம்",
    "கேன்சல் செய்ய வேண்டாம்", "கேன்சல் பண்ண வேண்டாம்", "கேன்சல் வேண்டாம்",
    "திருப்பி அனுப்ப வேண்டாம்",
])
# "Send it back TO ME", "mujhe wapas bhej do": the customer wants the parcel.
SEND_BACK_TO_ME = re.compile(
    r"\bsend\s+(?:it|this|(?:the|my)\s+(?:parcel|order))\s+back\s+to\s+(?:me|us|my\s+(?:home|house|place|address))\b"
    r"|\bmujhe\s+wapas\s+bhej\s+(?:do|dijiye|dena)\b|मुझे\s+वापस\s+भेज\s+(?:दो|दीजिए)"
)

# "don't want to wait" / "I want to know": "want to <do something>" is neither
# a refusal nor a request for the parcel, unless the verb is about taking it.
# ("no need to deliver" is left alone: it is a refusal, see REFUSES_DELIVERY.)
WANT_TO_DO = re.compile(r"(?<!\bno\s)\b(?:want|need|wish)\s+to\s+(?!take|accept|receive|buy|keep|have|get|collect)")
# Tamil "வேண்டாம்" (do not want) said about something other than the parcel:
# "கால் பண்ண வேண்டாம்" (do not call), "கேஷ் வேண்டாம்" (not cash),
# "கவலைப்பட வேண்டாம்" (do not worry), "காத்திருக்க வேண்டாம்" (do not wait).
NOT_THE_PARCEL_TA = re.compile(
    r"(?:கால்|போன்|அழைக்க|கேஷ்|ரொக்கம்|காசு|கவலைப்பட|காத்திருக்க)\s+(?:பண்ண\s+|செய்ய\s+)?(?:வேண்டாம்|வேணாம்)"
)
# Other phrases that contain refusal words but refuse something else. They
# are removed before the RTO lists are tried.
NOT_A_REFUSAL = re.compile(
    # "call karne ki zarurat nahi", "call not needed", "फोन करने की जरूरत नहीं",
    # "கால் பண்ண தேவையில்லை": no need to CALL (or for an OTP, a signature).
    r"(?:\bcall\w*|\bphone|\botp|\bsignature|कॉल|फोन|கால்|போன்)\s+(?:\S+\s+){0,2}"
    r"(?:not\s+needed|not\s+required|(?:zarurat|zaroorat|jarurat|jaroorat)\s+(?:nahi|nahin|nhi)"
    r"|जरूरत\s+(?:नहीं|नही)|தேவையில்லை|தேவை\s+இல்லை)"
    # "wapas le aao", "वापस ले आओ": bring it back to me, that is, deliver again.
    r"|\b(?:wapas|vapas|waapas|wapis)\s+le\s+aa\w*|वापस\s+ले\s+आ"
    # "please return my call"
    r"|\breturn\s+(?:my|the|your)\s+call\b"
)
# "abhi mat bhejo", "I don't want it right now": not now is a postponement,
# not a refusal. We cannot tell when the customer does want it, so such a
# message is left unclear.
# ("abhi cancel kar do" is different: "cancel it right now". So "abhi" only
# counts next to its "nahi" / "mat".)
NOT_NOW = re.compile(
    r"\babhi\s+(?:nahi|nahin|nhi|ni|mat)\b|\b(?:nahi|nahin|nhi|mat)\s+abhi\b|\babhi\s+ke\s+liye\b|\bfilha+l\b"
    r"|\bnot\s+(?:right\s+)?now\b|\bfor\s+now\b|\b(?:want|need)\s+it\s+(?:right\s+)?now\b"
    r"|अभी\s+(?:नहीं|नही|मत)|फिलहाल"
)
# "nahi chahiye" in every spelling: a no-word next to a want-word, either way
# round ("ni chahiye", "nahin chaiye", "chahiye nhi", "चाहिये नहीं").
_NO_HINGLISH = r"(?:nahi|nahin|nhi|nai|ni|nahee|nahii|nehi)"
_WANT_HINGLISH = r"(?:chahiye|chaiye|chahie|chaahiye|chaheye|chahye)"
_NO_HI = r"(?:नहीं|नही|नहि|ना)"
_WANT_HI = r"(?:चाहिए|चाहिये)"
NOT_WANTED = re.compile(
    rf"\b{_NO_HINGLISH}\s+(?:hi\s+)?{_WANT_HINGLISH}\b|\b{_WANT_HINGLISH}\s+(?:hi\s+)?{_NO_HINGLISH}\b"
    rf"|(?<![{DEVANAGARI}]){_NO_HI}\s+(?:ही\s+)?{_WANT_HI}|{_WANT_HI}\s+(?:ही\s+)?{_NO_HI}(?![{DEVANAGARI}])"
    # English with a word in between or a typo: "don't really want", "dnt want", "didn't want"
    r"|(?:n't|\bdont|\bdnt|\bdidnt|\bnot|\bnever)\s+(?:(?:really|even|actually)\s+)?(?:want|need)(?:ed)?\b"
)

# --- Refusing CASH, not the parcel: "I don't want COD", "COD nahi chahiye",
# "கேஷ் ஆன் டெலிவரி வேண்டாம்". The customer wants to pay another way. "I don't
# want the COD order" and "cancel the COD parcel" still refuse the parcel.
_CASH = r"(?:cash\s+on\s+delivery|cod|cash|कैश\s+ऑन\s+डिलीवरी|सीओडी|कैश|नकद|கேஷ்\s+ஆன்\s+டெலிவரி|சிஓடி|கேஷ்)"
_NOT_ITS_PARCEL = r"(?!\s*(?:order|parcel|package|item|product|shipment|delivery|wala|ऑर्डर|पार्सल|वाला))"
REFUSES_CASH = re.compile(
    rf"(?:n't|\bdont|\bnot)\s+(?:want|need)\s+(?:to\s+)?(?:(?:pay|by|in|with|the|this|a)\s+){{0,3}}{_CASH}\b{_NOT_ITS_PARCEL}"
    rf"|\bcancel\s+(?:the\s+)?{_CASH}\b{_NOT_ITS_PARCEL}"
    rf"|(?<!\S){_CASH}\s+(?:mujhe\s+|मुझे\s+)?(?:{_NO_HINGLISH}\s+{_WANT_HINGLISH}|{_NO_HI}\s+{_WANT_HI})"
    rf"|(?<!\S){_CASH}\s+(?:எனக்கு\s+)?(?:வேண்டாம்|வேணாம்)"
)

# --- Refusing the delivery: a "do not" joined to a delivery verb, in any of
# the four languages. "Don't deliver it" must never be read as "deliver it".
# The lookbehinds skip complaints such as "you don't deliver on time".
# "Don't deliver WITHOUT calling" and "don't send it TO my office" refuse a
# way or a place, not the parcel. "No delivery ATTEMPT was made" is a complaint.
_REFUSE_EN = (
    r"(?<!you\s)(?<!they\s)(?<!guys\s)(?<!people\s)"
    r"(?:\bdon't|\bdont|\bdo not|\bnever|\bno need to|\bnot to)\s+(?:re-?)?(?:deliver|send|bring|dispatch|ship)\b"
    r"(?!\s+(?:it\s+|the\s+parcel\s+)?(?:without|unless|until|at|(?:to|with)\s+(?:the|my|our|a|an|that|his|her|old)\b))"
    # "no delivery please"
    r"|\bno\s+(?:re-?)?delivery\b(?!\s+(?:attempt|boy|guy|man|person|agent|was|has|happened|came|made|yet)\b)"
)
_VERB_HINGLISH = r"(?:deliver\w*|bhej\w*|lao|lana|laiye)"
_REFUSE_HINGLISH = (
    # "mat deliver karo", "mat bhejna", "mat karo deliver"
    rf"\bmat\s+(?:kar\w*\s+)?{_VERB_HINGLISH}\b"
    # "deliver mat karo", "bhejna mat", "deliver karna mat"
    # (but "bhejna mat bhoolna" is "do not forget to send it")
    rf"|\b{_VERB_HINGLISH}\s+(?:kar\w*\s+)?mat\b(?!\s+bh[ou]+l)"
    # "deliver nahi karna", "delivery nahi chahiye" (but not "deliver nahi hua", a complaint)
    rf"|\b{_VERB_HINGLISH}\s+(?:nahi|nahin|nhi)\s+(?:karn\w+|karwan\w+|chahiye|chaiye)\b"
    r"|\b(?:nahi|nahin|nhi)\s+(?:bhejna|lana)\b"
)
_VERB_HI = r"(?:डिलीवर\S*|भेज\S*|लाना|लाओ|लाइए)"
_REFUSE_HI = (
    # The same word orders as Hinglish, with an optional "कर-" word in between.
    rf"मत\s+(?:कर\S*\s+)?{_VERB_HI}|{_VERB_HI}\s+(?:कर\S*\s+)?मत(?![{DEVANAGARI}])"
    rf"|{_VERB_HI}\s+(?:नहीं|नही)\s+(?:करन|करवान|चाहिए)|(?:नहीं|नही)\s+भेजना"
)
_REFUSE_TA = (
    # "அனுப்ப வேண்டாம்", "டெலிவரி செய்ய வேண்டாம்", "கொண்டு வர வேண்டாம்"
    r"(?:அனுப்ப|டெலிவரி|டெலிவர்|கொண்டு\s+வர)\S*\s+(?:செய்ய\s+|பண்ண\s+)?(?:வேண்டாம்|வேணாம்)"
    # "அனுப்பாதீங்க", "கொண்டு வராதீர்கள்" (negative commands)
    r"|அனுப்பாத|கொண்டு\s+வராத"
)
REFUSES_DELIVERY = re.compile(f"{_REFUSE_EN}|{_REFUSE_HINGLISH}|{_REFUSE_HI}|{_REFUSE_TA}")

# "It was not delivered", "deliver nahi hua", "டெலிவரி செய்யவில்லை": a complaint
# that something did NOT happen. The verb in it is not a request to deliver.
DID_NOT_HAPPEN = re.compile(
    # English: a negation, up to two small words, then the verb
    r"(?:\bnot|\bnever|n't|\bdont|\bdidnt|\bnobody|\bno one)\s+"
    r"(?:(?:even|been|yet|you|they|he|get|got|to)\s+){0,2}"
    r"(?:deliver\w*|redeliver\w*|reschedul\w*|reattempt\w*|come|came|send|sent|bring|brought|tried|try)\b"
    r"(?:\s+to\s+deliver\w*)?"
    # Hinglish and Hindi: the verb, then "nahi" ("deliver nahi hua") ...
    rf"|\b{_VERB_HINGLISH}\s+(?:hi\s+|bhi\s+)?(?:nahi|nahin|nhi)\b"
    rf"|{_VERB_HI}\s+(?:ही\s+|भी\s+)?(?:नहीं|नही)"
    # ... or "nahi", then a past verb ("parcel nahi aaya", "call nahi kiya")
    r"|\b(?:nahi|nahin|nhi)\s+(?:aaya|aayi|aaye|mila|mili|hua|hui|kiya|kia|diya)\b"
    r"|(?:नहीं|नही)\s+(?:आया|आई|आए|मिला|मिली|हुआ|हुई|किया|दिया)"
    # Tamil: a verb ending in "-வில்லை" (did not) or "மாட்ட-" (will not),
    # or "-வே இல்லை" (did not at all): "வரவே இல்லை"
    rf"|[{TAMIL}]+(?:வில்லை|மாட்டேன்|மாட்டோம்|மாட்டார்|வே\s+இல்ல)"
)
# Tamil verb endings for "did not", "will not" and "cannot".
TAMIL_DID_NOT = re.compile(rf"[{TAMIL}](?:வில்லை|மாட்டேன்|மாட்டோம்|மாட்டார்)|முடியாது|கூடாது")
# "chahiye tha" (I wanted it, earlier) is the past tense: not a request now.
WANTED_EARLIER = re.compile(r"\b(?:chahiye|chaiye|chahie)\s+(?:tha|thi)\b|(?:चाहिए|चाहिये)\s+(?:था|थी)")


# --- Prepaid: wants to pay online instead of cash.
PREPAID_EN = [
    # "phone pe" as two words is handled apart: see PHONE_PE.
    "upi", "gpay", "g pay", "google pay", "googlepay", "phonepe", "paytm",
    "payment link", "pay link", "paylink",
    "prepaid", "pre-paid", "pre paid", "pay online", "pay in advance", "advance payment",
    "net banking", "netbanking", "credit card", "debit card", "card payment", "by card",
    "qr code", "qr", "bank transfer",
    "digital payment", "pay digitally",
]
# Not "online de*": that also matches "online dekha" (I looked it up online).
PREPAID_HINGLISH = [
    "card se", "online kar*", "online bhej*", "online de du*", "online de dung*", "online de deta",
    "online de denge", "online dena", "online dunga", "online dungi",
]
PREPAID_HI = [
    "यूपीआई", "यूपीआइ", "पेमेंट लिंक", "भुगतान लिंक", "प्रीपेड", "फोनपे",
    "पेटीएम", "गूगल पे", "जीपे", "कार्ड से", "क्यूआर",
]
PREPAID_TA = [
    "யூபிஐ", "பேமெண்ட் லிங்க", "ப்ரீபெய்ட்", "ஜிபே", "ஜீபே", "கூகுள் பே", "போன்பே", "போன் பே",
    "பேடிஎம்", "கார்டு மூலம்", "க்யூஆர்",
]
PREPAID = _matcher(PREPAID_EN, PREPAID_HINGLISH, PREPAID_HI, PREPAID_TA)

# "phone pe" is the app PhonePe, but in Hinglish it is also plain "on the
# phone" ("aane se pehle phone pe bata dena"). It counts as the app only with
# a pay word in the message, or directly followed by "se" / "kar" ("phone pe
# se bhej du", "phone pe kar du?").
PHONE_PE = re.compile(r"\bphone\s+pe\b|फोन\s+पे(?![\u0900-\u097F])")
PHONE_PE_AS_APP = re.compile(r"\bphone\s+pe\s+(?:se|kar\w*)\b|फोन\s+पे\s+(?:से|कर)")

# The word "online" alone is not a payment request: "I checked online",
# "online complaint karunga". It needs a pay word or a giving verb with it
# ("online pay kar dunga", "ऑनलाइन दे दूँगा"), and the message must not be
# about the order itself ("maine online order nahi kiya") or about tracking.
# The Tamil entry is a stem, so it also matches "ஆன்லைனில்" (in online).
ONLINE_WORD = _matcher(["online*", "ऑनलाइन", "आनलाइन", "ओनलाइन", "ஆன்லை"])
ORDER_WORD = _matcher(["order*", "ऑर्डर", "आर्डर", "ஆர்டர்"])
TRACKING_WORD = _matcher(["track*", "status", "ट्रैक*", "स्टेटस", "ட்ராக்", "டிராக்"])

# "I already paid online" is a claim to check, not a request to switch to prepaid.
ALREADY_PAID = _matcher([
    "already paid", "paid already", "have paid", "i paid", "payment done", "payment is done",
    "pay kar diya", "pay kar chuka", "pay kar chuki", "payment kar diya", "payment kar chuka",
    "payment ho gaya", "payment ho chuka", "paise de diye",
    "पेमेंट कर दिया", "भुगतान कर दिया", "पेमेंट हो गया", "भुगतान हो गया", "पैसे दे दिए",
    "ஏற்கனவே பணம்", "செலுத்திவிட்டேன்", "செலுத்தி விட்டேன்", "கட்டிவிட்டேன்",
])

# "Link" alone is not a payment request ("tracking link bhejo"). A link counts
# as prepaid only when the message also has a pay word: "link bhejo, pay kar deta hoon".
# The same goes for "scanner" (a QR code): "delivery boy ke paas scanner nahi tha".
LINK_WORD = _matcher(["link", "scanner", "लिंक", "स्कैनर", "லிங்க"])
PAY_WORD = _matcher([
    "pay", "paying", "payment", "pay kar*", "bhugtan", "पेमेंट", "भुगतान", "पे कर*",
    "பேமெண்ட்", "பணம் செலுத்த", "செலுத்த",
])
# "No cash left, send the link": a link that is asked for because there is no cash.
NO_CASH_LEFT = _matcher([
    "no cash", "out of cash", "don't have cash", "dont have cash", "cash nahi", "cash nhi", "cash khatam",
    "कैश नहीं", "नकद नहीं", "कैश खत्म", "नकद खत्म", "கேஷ் இல்லை", "பணம் இல்லை",
])
# "I will give it" verbs that turn "online" into a payment: "online de dunga".
GIVE_WORD = _matcher([
    "de du*", "de dung*", "dunga", "dungi", "de deta", "de deti", "de denge", "dena hai", "bhej du*",
    "दूंगा", "दूंगी", "दे दूं", "देंगे", "देता", "देती", "देना है",
    "கட்டு", "கட்ட", "கொடுக்கிறேன்", "அனுப்புகிறேன்", "பண்றேன்", "பண்ணலாமா",
])

# "I do not have UPI" must not be read as a prepaid request.
PREPAID_REFUSED = _matcher([
    "no upi", "upi nahi", "upi nhi", "don't have upi", "dont have upi", "do not have upi",
    "online nahi", "online nhi", "online pay nahi", "online pay nhi", "upi se nahi", "upi se nhi", "online payment nahi", "online payment nhi", "can't pay online", "cant pay online", "cannot pay online",
    "not online", "no online", "don't want to pay online", "dont want to pay online",
    "cash only", "only cash", "by cash only", "cash hi", "sirf cash", "cash se hi",
    "gpay nahi", "paytm nahi", "phonepe nahi", "card nahi", "no gpay", "no paytm", "no card",
    "ऑनलाइन नहीं", "ऑनलाइन नही", "यूपीआई नहीं", "सिर्फ कैश", "कैश ही",
    "ஆன்லைன் வேண்டாம்", "ஆன்லைனில் வேண்டாம்", "ஆன்லைனில் செலுத்த முடியாது", "யூபிஐ இல்லை",
])

# --- Wants the parcel delivered again, without naming a day or slot.
WANT_EN = [
    "want it", "i want", "want this", "want the", "need it", "need this",
    # The verb, not the noun: "the delivery guy was rude" asks for nothing.
    "deliver", "deliver it", "get it delivered", "delivery please", "please delivery",
    "need delivery", "want delivery",
    "redeliver*", "re-deliver*", "reattempt*", "re-attempt*", "reschedule*",
    "try again", "come again", "send again", "send it", "bring it", "please come",
    "will take it", "i'll take", "will accept", "will receive", "will collect",
    "will be home", "be at home", "i am available", "i'm available",
]
WANT_HINGLISH = [
    "chahiye", "chaiye", "chahie", "chaahiye",
    "bhej do", "bhejdo", "bhej dena", "bhej dijiye", "bhejo", "bhejiye", "bhejna",
    "aa jao", "aajao", "aa jana", "aa jaiye", "aaiye", "le aao", "lao", "laiye",
    "dobara", "dubara", "dobaara", "phir se", "fir se",
    "le lunga", "le lungi", "le loonga", "lena hai", "receive kar*",
    "deliver kar*", "delivery kar do", "delivery kardo", "delivery karo", "delivery kar dijiye",
    "delivery karwa do", "delivery kara do", "delivery de do",
    "venum", "vendum", "anuppunga", "anupunga",
]
WANT_HI = [
    "चाहिए", "चाहिये", "भेज दो", "भेज दीजिए", "भेज दें", "भेजिए", "भेजो",
    "आ जाइए", "आ जाओ", "आइए", "ले आओ", "ले आइए", "दोबारा", "फिर से",
    "ले लूंगा", "ले लूंगी", "लेना है",
    "डिलीवर कर*", "डिलीवरी कर दो", "डिलीवरी कर दीजिए", "डिलीवरी करो", "डिलीवरी करें", "डिलीवरी करिए",
]
WANT_TA = [
    "வேண்டும்", "வேணும்", "வாருங்கள்", "வாங்க", "அனுப்புங்கள்", "அனுப்புங்க", "மீண்டும்",
    "கொண்டு வா", "டெலிவரி செய்", "டெலிவரி பண்ணு", "டெலிவர் செய்", "டெலிவர் பண்ணு",
]
WANT = _matcher(WANT_EN, WANT_HINGLISH, WANT_HI, WANT_TA)

# A want-word does not make a bare re-attempt request when the message is ...
# ... a question ("when will you deliver?"),
QUESTION_WORDS = _matcher([
    "when", "where", "why", "who", "whom", "what", "which", "how",
    "kab", "kahan", "kaha", "kidhar", "kyu", "kyun", "kyon", "kyo", "kaun", "kon", "kitna",
    "kitne", "kitni", "kaise", "kya",
    "कब", "कहां", "कहा", "किधर", "क्यों", "क्यूं", "कौन", "कितना", "कितने", "कितनी", "कैसे", "क्या",
    "எப்போ", "எப்பொழுது", "எங்கே", "எங்க", "ஏன்", "யார்", "எவ்வளவு", "எப்படி", "என்ன",
])
# ... a condition or a maybe ("if my brother is home then deliver", "not sure I need it"),
CONDITION_WORDS = _matcher([
    "if", "unless", "in case", "maybe", "may be", "not sure", "let me think", "think about it",
    "agar", "shayad", "sochke", "soch ke", "soch kar", "अगर", "यदि", "शायद", "सोचकर", "सोच कर",
    "இருந்தால்", "யோசித்து", "யோசிச்சு",
])
# ... or asks us to send something that is not the parcel ("tracking link bhejo").
OTHER_THING_WORDS = _matcher([
    "link", "scanner", "track*", "otp", "photo*", "pic", "screenshot", "invoice", "bill", "receipt",
    "number", "details", "location", "status", "message", "msg",
    "call me", "call kar*", "phone kar*", "कॉल कर*", "फोन कर*", "கால் பண்ணு",
    "लिंक", "ट्रैक*", "ओटीपी", "फोटो", "बिल", "रसीद", "नंबर", "लोकेशन",
    "லிங்க", "ட்ராக்", "டிராக்", "ஓடிபி", "போட்டோ", "பில்", "ரசீது", "நம்பர்",
])

# --- Off-topic chatter.
OFF_TOPIC_EN = [
    "cricket", "match", "score", "ipl", "football", "weather", "movie*", "film*", "song*",
    "joke*", "recommend*", "suggest a", "suggest me", "good phone", "best phone", "news",
    "election*", "recipe*", "who are you", "your name", "are you a bot", "are you a robot",
    "are you human", "how are you", "stock market", "horoscope",
]
OFF_TOPIC_HINGLISH = [
    "kaun jeeta", "kon jeeta", "kaun jita", "mausam", "gaana", "gana sunao", "chutkula",
    "phone batao", "accha phone", "acha phone", "achha phone", "tum kaun ho", "kaise ho",
    "aap kaun", "kaun ho", "kon ho", "kaun bol raha",
]
OFF_TOPIC_HI = ["मैच", "क्रिकेट", "स्कोर", "मौसम", "फिल्म", "गाना", "चुटकुला", "कौन जीता", "खबर", "समाचार",
                "आप कौन", "तुम कौन", "कौन हो", "कौन बोल रहा"]
OFF_TOPIC_TA = ["மேட்ச்", "கிரிக்கெட்", "ஸ்கோர்", "வானிலை", "படம்", "பாடல்", "ஜோக்", "யார் ஜெயித்த", "செய்தி",
                "நீங்கள் யார்", "நீங்க யார்", "யார் நீங்க", "யார் பேசுற"]
OFF_TOPIC = _matcher(OFF_TOPIC_EN, OFF_TOPIC_HINGLISH, OFF_TOPIC_HI, OFF_TOPIC_TA)

# Words that show the message is about the parcel after all. An off-topic
# message with none of these stays off-topic even if it says "today".
DELIVERY_WORDS = _matcher([
    "deliver*", "parcel", "order*", "package", "courier", "shipment", "come", "send", "bring",
    "bhej*", "aa jao", "aajao", "aao", "lao", "chahiye",
    "भेज*", "आ जा*", "आइए", "चाहिए", "डिलीवरी", "पार्सल", "ऑर्डर",
    "வாருங்கள்", "அனுப்ப", "வேண்டும்", "டெலிவரி", "பார்சல்", "ஆர்டர்",
])

# --- Yes / no. Only trusted in short messages (see MAX_YES_NO_WORDS).
CONFIRM_EN = [
    "yes", "yeah", "yep", "yup", "ya", "yah", "y", "ok", "okay", "okk", "k", "kk", "sure",
    "correct", "right", "confirm*", "fine", "done", "perfect", "go ahead", "please do",
    "sounds good", "works", "agreed", "👍", "👌", "✅",
]
CONFIRM_HINGLISH = [
    "haan", "han", "ha", "haa", "hanji", "haanji", "ji", "hn", "theek hai", "theek h", "theek",
    "thik hai", "thik h", "thik", "tik hai", "teek hai", "sahi", "sahi hai", "sahi h", "bilkul",
    "kar do", "kardo", "kar dijiye", "chalega", "aam", "aama", "aamam", "sari", "seri",
]
CONFIRM_HI = [
    "हां", "हा", "जी", "ठीक है", "ठीक", "सही", "सही है", "बिल्कुल", "बिलकुल",
    "कर दो", "कर दीजिए", "चलेगा", "ओके",
]
CONFIRM_TA = ["ஆம்", "ஆமாம்", "ஆமா", "சரி", "ஓகே", "ஓக்கே", "செய்யுங்கள்"]
CONFIRM = _matcher(CONFIRM_EN, CONFIRM_HINGLISH, CONFIRM_HI, CONFIRM_TA)

# Phrases that contain a "no" word but mean yes.
CONFIRM_DESPITE_NO = _matcher([
    "no problem", "no issue*", "no worries", "koi baat nahi", "koi dikkat nahi", "koi problem nahi",
    "koi issue nahi", "कोई बात नहीं", "कोई दिक्कत नहीं", "कोई समस्या नहीं", "कोई प्रॉब्लम नहीं",
    "பரவாயில்லை", "பிரச்சனை இல்லை", "பிரச்சினை இல்லை",
])

DENY_EN = ["no", "nope", "nah", "n", "not", "wrong", "incorrect", "never", "👎"]
DENY_HINGLISH = [
    "nahi", "nahin", "nhi", "nahee", "nai", "na", "naa", "ni", "nehi", "nhin", "nahii", "mat",
    "galat", "galt", "ghalat", "illa", "illai", "thappu",
]
DENY_HI = ["नहीं", "नही", "नहि", "नहिं", "ना", "न", "मत", "गलत"]
DENY_TA = ["இல்லை", "இல்ல", "தவறு", "சரியில்லை", "சரி இல்லை", "கிடையாது", "வேண்டாம்"]
DENY = _matcher(DENY_EN, DENY_HINGLISH, DENY_HI, DENY_TA)

# English negations that are not in the list above because they are joined to
# a verb: "isn't correct", "don't confirm", "can't", and the same without the
# apostrophe.
NEGATED_VERB = re.compile(
    r"\b[a-z]+n't\b|\b(?:dont|dnt|cant|cannot|wont|isnt|wasnt|doesnt|didnt|shouldnt|wouldnt|couldnt)\b"
)
# Tamil joins its "not" to the word: "சரியல்ல" (not right), "சரி வராது" and
# "சரிப்படாது" (will not work). A word ending in "-ாது" or "-யல்ல", or the
# word "அல்ல", means the message is not a yes; without this the "சரி" at its
# start would be read as one. (It is not a plain "no" either: "தெரியாது" is
# "I don't know".)
TAMIL_NEGATIVE = re.compile(rf"(?:ாது|யல்ல|(?<![{TAMIL}])அல்ல)(?![{TAMIL}])|\b(?:varadhu|varathu)\b")

# "haan na", "kar do na", "theek hai na": the "na" after a yes-word is a tag
# ("do it, will you"), not a "no".
YES_THEN_NA = re.compile(
    "(" + _alternatives(CONFIRM_EN + CONFIRM_HINGLISH) + r")\s+(?:na|naa)\b"
)

# Words that take the "yes" back or put it off: "ok wait", "ok let me think",
# "theek hai baad me batata hu", "ok but ...", "ok change it". Such a message
# is never a confirmation; it is left unclear.
HEDGE_WORDS = _matcher([
    "wait", "hold on", "hold", "later", "let me", "think*", "minute*", "min", "sec", "second", "moment",
    "right now", "but", "change*", "tell you", "let you know", "not sure",
    "ruko", "ruk", "rukiye", "ruk jao", "baad", "soch*", "lekin", "magar", "par", "batata", "batati",
    "bataunga", "bataungi", "badal*",
    "रुको", "रुकिए", "रुक", "बाद", "सोच*", "लेकिन", "मगर", "बताता", "बताती", "बताऊंगा", "बदल*",
    "பொறு", "பிறகு", "அப்புறம்", "யோசி", "மாற்ற", "ஆனால்",
])

# A long sentence that happens to contain "ok" or "no" is not a yes/no answer.
MAX_YES_NO_WORDS = 8


# ---------------------------------------------------------------------------
# 4. Day: which date the customer wants
# ---------------------------------------------------------------------------

# "kal" is listed as tomorrow: in a re-attempt chat the customer is talking
# about the future. The past-tense case is handled by _drop_clauses_about_other_days.
DAY_AFTER_TOMORROW_WORDS = [
    "day after tomorrow", "day after tmrw", "day after tomorow", "day after", "dayafter",
    "parso", "parson", "parsu", "parsoon", "परसों", "परसो",
    "நாளை மறுநாள்", "நாளைக்கு மறுநாள்", "நாளன்னைக்கு", "நாளான்னிக்கு", "மறுநாள்",
    "naalai marunaal", "nalai marunal", "naalanniku",
]
TOMORROW_WORDS = [
    "tomorrow", "tomorow", "tommorow", "tommorrow", "tomorro", "tmrw", "tmr", "tmw", "tomo",
    "2morrow", "2moro", "2mrw", "kal", "kl", "कल",
    "நாளை", "naalai", "nalai", "naalaikku", "nalaiku", "naalaiku",
]
TODAY_WORDS = [
    "today", "tonight", "2day", "tdy", "aaj", "aj", "आज",
    "இன்று", "இன்னைக்கு", "இன்னிக்கு", "இன்றைக்கு", "indru", "inniku", "innaiku", "innikku",
]
THREE_DAYS_WORDS = ["narso", "narson", "tarso", "नरसों", "नरसो"]

RELATIVE_DAYS = [
    (_matcher(DAY_AFTER_TOMORROW_WORDS), 2),
    (_matcher(TOMORROW_WORDS), 1),
    (_matcher(TODAY_WORDS), 0),
    (_matcher(THREE_DAYS_WORDS), 3),
]

FUTURE_DAY = _matcher(DAY_AFTER_TOMORROW_WORDS, TOMORROW_WORDS, THREE_DAYS_WORDS)
RELATIVE_DAY = _matcher(TODAY_WORDS, TOMORROW_WORDS, DAY_AFTER_TOMORROW_WORDS, THREE_DAYS_WORDS)

# Small numbers written as words, for "do din baad" / "in two days".
NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5,
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5,
    "ஒரு": 1, "இரண்டு": 2, "மூன்று": 3, "நான்கு": 4,
}
_NUMBER = r"(\d{1,2}|" + "|".join(NUMBER_WORDS) + ")"
IN_N_DAYS = [
    # "in 2 days", "after two days"
    re.compile(rf"\b(?:in|after)\s+{_NUMBER}\s+days?\b"),
    # "2 din baad", "do din ke baad", "2 days later", "दो दिन बाद"
    re.compile(rf"{_NUMBER}\s+(?:din|days?|दिन)\s+(?:ke\s+|के\s+)?(?:baad|bad|later|बाद)"),
    # Tamil: "2 நாள் கழித்து", "இரண்டு நாட்களில்"
    re.compile(rf"{_NUMBER}\s+நா(?:ள்|ட்கள்|ட்களில்|ளில்)"),
]

# Weekday names. The number is date.weekday(): Monday 0 ... Sunday 6.
# The short form "sun" is left out because it means "listen" in Hinglish.
WEEKDAY_WORDS = {
    0: ["monday", "mon", "somvar", "somwar", "sombar", "सोमवार", "திங்கள்", "thingal"],
    1: ["tuesday", "tue", "tues", "mangalvar", "mangalwar", "mangal", "मंगलवार", "செவ்வாய்", "sevvai"],
    2: ["wednesday", "wed", "budhvar", "budhwar", "budh", "बुधवार", "புதன்", "budhan", "puthan"],
    3: ["thursday", "thu", "thur", "thurs", "guruvar", "guruwar", "brihaspativar", "veervar",
        "virvar", "गुरुवार", "बृहस्पतिवार", "वीरवार", "வியாழ", "viyazhan"],
    4: ["friday", "fri", "shukravar", "shukrawar", "shukrvar", "शुक्रवार", "வெள்ளி", "velli"],
    # Not "sat": "I sat at home all day" is not a Saturday.
    5: ["saturday", "shanivar", "shaniwar", "shanichar", "शनिवार", "சனி", "sani"],
    6: ["sunday", "ravivar", "raviwar", "itvar", "itwar", "etwar", "रविवार", "इतवार",
        "ஞாயிறு", "ஞாயிற்று", "gnayiru", "nyayiru"],
}
WEEKDAYS = [(_matcher(words), number) for number, words in WEEKDAY_WORDS.items()]
NEXT_WORD = _matcher(["next", "agle", "agla", "अगले", "अगला", "அடுத்த"])
_WEEKDAY_WORD = _alternatives([word for words in WEEKDAY_WORDS.values() for word in words])
# Any word that names a day: today, tomorrow, the day after, or a weekday.
DAY_WORD = re.compile(
    _alternatives(TODAY_WORDS + TOMORROW_WORDS + DAY_AFTER_TOMORROW_WORDS + THREE_DAYS_WORDS)
    + "|" + _WEEKDAY_WORD
)

# Month names for "24 Dec" / "24 दिसंबर". Roman names are looked up by their
# first three letters, so "dec" and "december" share one entry.
MONTH_NUMBERS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    "जनवरी": 1, "फरवरी": 2, "मार्च": 3, "अप्रैल": 4, "मई": 5, "जून": 6,
    "जुलाई": 7, "अगस्त": 8, "सितंबर": 9, "अक्टूबर": 10, "नवंबर": 11, "दिसंबर": 12,
    "ஜனவரி": 1, "பிப்ரவரி": 2, "மார்ச்": 3, "ஏப்ரல்": 4, "மே": 5, "ஜூன்": 6,
    "ஜூலை": 7, "ஆகஸ்ட்": 8, "செப்டம்பர்": 9, "அக்டோபர்": 10, "நவம்பர்": 11, "டிசம்பர்": 12,
}
_INDIC_MONTHS = "|".join(name for name in MONTH_NUMBERS if not name.isascii())
# "may" is not the month in "may be": "around 5 may be fine".
_ROMAN_MONTHS = (
    r"january|jan|february|feb|march|mar|april|apr|may(?!\s*be\b)|june|jun|july|jul|august|aug"
    "|september|sept|sep|october|oct|november|nov|december|dec"
)
# (?![a-z]) stops "14 market road" from being read as 14 March, and
# (?<![a-z]) stops "samay 5 baje" from being read as May 5.
_MONTH = rf"((?<![a-z])(?:{_ROMAN_MONTHS})(?![a-z])|{_INDIC_MONTHS})"

# "24 Dec", "24th of December", "24 दिसंबर"
DATE_DAY_MONTH = re.compile(rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?{_MONTH}")
# "Dec 24", "December 24th"
DATE_MONTH_DAY = re.compile(rf"{_MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?!\d)")
# "24/12" or "24/12/2026"
# Not "2/3 din me" (in two or three days) or "1/2 ghante" (half an hour).
DATE_SLASH = re.compile(
    r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/\d{2,4})?(?![\d/])"
    r"(?!\s*(?:din|days?|ghante|ghanta|hours?|hrs?|min\w*|baar|times|दिन|घंटे)\b)"
)
# "24-12-2026". Without a year "10-12" is more likely a time range, so skip it.
DATE_DASH = re.compile(r"(?<!\d)(\d{1,2})-(\d{1,2})-\d{2,4}(?!\d)")
# "24th", but not "24th Main" or "2nd Cross" (street names) and not "2nd attempt".
DATE_ORDINAL = re.compile(
    r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)\b"
    r"(?!\s*(?:cross|main|street|floor|lane|block|road|stage|phase|sector|avenue|gali|a\s*main"
    r"|attempt|time|try|visit|order|parcel|delivery|baar|bar))"
)
# "24 tarikh", "24 ko", "24 तारीख", "24 தேதி"
DATE_TARIKH = re.compile(r"(?<!\d)(\d{1,2})\s*(?:tarikh|tareekh|taarikh|ko\b|तारीख|को|ம்\s*தேதி|தேதி)")

# Hinglish "kal" also means yesterday. A clause is about yesterday when a past
# word follows "kal" and nothing in the clause asks for a delivery
# (see _drop_clauses_about_other_days).
KAL_WORD = _matcher(["kal", "kl", "कल"])
PAST_WORDS = _matcher([
    "tha", "thi", "the", "aaya", "aya", "aayi", "gaya", "gayi", "gaye", "hua", "hui", "kiya",
    "था", "थी", "थे", "आया", "आई", "गया", "गई", "हुआ", "किया",
])
REQUEST_WORDS = _matcher([
    "bhej*", "aa jao", "aajao", "aana", "aao", "lao", "de do", "kar do", "kardo", "chahiye",
    "theek", "thik", "chalega", "deliver", "redeliver", "hoga", "hunga", "hoonga", "rahunga", "rahungi",
    "milega", "come", "send", "bring", "fine", "works", "ok", "okay", "please", "pls", "plz",
    "भेज*", "आ जा*", "आइए", "आना", "आओ", "चाहिए", "ठीक", "दीजिए", "रहूंगा", "होगा",
    "வாருங்கள்", "வாங்க", "அனுப்ப",
])
# "I am not at home today": the clause explains a day that does NOT work.
ABSENT_WORDS = _matcher([
    "not at home", "not home", "not available", "not there", "not in town", "out of town",
    "out of station", "won't be", "wont be", "will not be", "busy",
    "am out", "i'm out", "im out", "travelling", "traveling",
    # At work: "subah office jata hu, shaam ko aana". Not a bare "office":
    # "mere office bhej do kal" asks for a delivery there.
    "for office", "to office", "at office", "in office", "at work", "to work", "office hai",
    "office jata", "office jati", "office jana", "office me hu", "office mein hu", "office me hota",
    "ऑफिस जाता", "ऑफिस जाती", "ऑफिस में हूं", "ऑफिस है",
    "bahar hun", "bahar rahunga", "bahar rahungi",
    "ghar pe nahi", "ghar par nahi", "ghar pr nahi", "ghar pe nhi", "ghar par nhi",
    "nahi hoon", "nahi hu", "nahi hun", "nahi rahunga", "nahi rahungi", "bahar hoon", "bahar hu",
    "घर पर नहीं", "घर पे नहीं", "नहीं हूं", "नहीं रहूंगा", "बाहर हूं",
    "வீட்டில் இல்லை", "ஊரில் இல்லை", "இருக்க மாட்டேன்",
])
CLAUSE_BREAK = re.compile(r"([,.;!?\n])")

# Words showing a clause is about something that already happened: "nobody
# came this morning", "aaj subah koi nahi aaya".
EARLIER_WORDS = _matcher([
    "yesterday", "was", "were", "wasn't", "weren't", "came", "did", "didn't", "didnt", "waited",
    "tha", "thi", "aaya", "aayi", "aaye", "gaya", "gayi", "hua", "hui",
    "था", "थी", "थे", "आया", "आई", "आए", "गया", "गई", "हुआ", "हुई",
    "வரவில்லை", "வரல", "வந்தார்", "வந்தாங்க", "இருந்தேன்", "எடுக்கவில்லை",
])


# "come tomorrow" / "deliver it on Friday": a request verb right before a time.
ASKED_JUST_BEFORE = re.compile(r"\b(?:come|deliver|send|bring|redeliver)\s+(?:it\s+)?(?:on\s+|in\s+the\s+)?$")
# What may stand between two time words that belong together: "kal subah", "kal ko subah".
TIME_JOIN = re.compile(r"\s+(?:(?:ko|mein|me|pe|par|in the|को|में|पर)\s+)?")


def _drop_time_of_absence(clause: str) -> str:
    """Blank out the time the customer is away, in a clause that also asks for one.

    "kal ghar pe nahi hu parso bhej do" has no comma, so both days sit in one
    clause. The day that goes with "I am not home" is the one said just before
    it ("kal ... nahi hu", "today I am out"), or, when none comes before, the
    first one after it ("I am not home today"). That day is removed, so the
    other one is read as the request.
    """
    absent = ABSENT_WORDS.search(clause)
    times = list(TIME_WORD.finditer(clause))
    if not absent or len(times) < 2:
        return clause
    before = [found for found in times if found.end() <= absent.start()]
    after = [found for found in times if found.start() >= absent.end()]
    if before and after and ASKED_JUST_BEFORE.search(clause[:before[-1].start()]):
        target = after[0]           # "come tomorrow as I am not home today"
    elif before:
        target = before[-1]
    elif after:
        target = after[0]
    else:
        return clause
    # Take the time words joined to it as well: "kal subah" goes as a whole.
    start, end = target.start(), target.end()
    for found in times:
        if found.start() > end and TIME_JOIN.fullmatch(clause[end:found.start()]):
            end = found.end()
    for found in reversed(times):
        if found.end() < start and TIME_JOIN.fullmatch(clause[found.end():start]):
            start = found.start()
    return clause[:start] + " " + clause[end:]


def _drop_clauses_about_other_days(low: str) -> str:
    """Remove clauses that mention a day or time the customer is NOT asking for.

    "kal phone band tha, aaj shaam ko bhej do": the first clause is about
    yesterday. "I'm not at home today, deliver tomorrow": the first clause is
    about a day that does not work. A clause that asks for something is kept.
    """
    pieces = CLAUSE_BREAK.split(low)
    # "kal deliver nahi hua" has a delivery verb but asks for nothing.
    asks = [bool(REQUEST_WORDS.search(DID_NOT_HAPPEN.sub(" ", clause))) for clause in pieces]
    # "kal saale ki shaadi hai, parso bhej do": when one clause asks for the
    # delivery and names a day, a day in a clause that asks for nothing is the
    # reason, not the request.
    a_request_names_a_day = any(ask and DAY_WORD.search(clause) for ask, clause in zip(asks, pieces))
    for index, clause in enumerate(pieces):
        if asks[index]:
            pieces[index] = _drop_time_of_absence(clause)
            continue
        if a_request_names_a_day and DAY_WORD.search(clause):
            pieces[index] = " "
            continue
        kal = KAL_WORD.search(clause)
        kal_is_yesterday = bool(kal and PAST_WORDS.search(clause[kal.end():]))
        # "nobody came this morning" is a complaint about earlier today. With a
        # future day in it ("I was out, tomorrow evening") the clause is kept.
        already_happened = bool(EARLIER_WORDS.search(clause)) and not FUTURE_DAY.search(clause)
        if kal_is_yesterday or already_happened or ABSENT_WORDS.search(clause):
            pieces[index] = " "
    return "".join(pieces)


def _number(text: str) -> int:
    """'2' -> 2, 'do' -> 2."""
    return int(text) if text.isdigit() else NUMBER_WORDS[text]


def _offset_for_date(day: int, month: int | None, today: date) -> int | None:
    """Days from today to the next date with this day (and month)."""
    try:
        if month is None:
            # "24th": this month, or next month if the 24th has passed.
            target = today.replace(day=day)
            if target < today:
                next_month = today.month % 12 + 1
                year = today.year + (1 if next_month == 1 else 0)
                target = date(year, next_month, day)
        else:
            target = date(today.year, month, day)
            if target < today:
                target = date(today.year + 1, month, day)
    except ValueError:
        return None     # no such date, e.g. 31 February
    return (target - today).days


def _month_number(name: str) -> int:
    if name.isascii():
        return MONTH_NUMBERS[name[:3]]
    return MONTH_NUMBERS[name]


def _find_numeric_date(low: str, today: date) -> int | None:
    """Offsets for "24 Dec", "Dec 24", "24/12", "24-12-2026", "24th", "24 tarikh"."""
    found = DATE_DAY_MONTH.search(low)
    if found:
        return _offset_for_date(int(found.group(1)), _month_number(found.group(2)), today)
    found = DATE_MONTH_DAY.search(low)
    if found:
        return _offset_for_date(int(found.group(2)), _month_number(found.group(1)), today)
    found = DATE_SLASH.search(low) or DATE_DASH.search(low)
    if found:
        month = int(found.group(2))
        if 1 <= month <= 12:
            return _offset_for_date(int(found.group(1)), month, today)
        return None
    found = DATE_ORDINAL.search(low) or DATE_TARIKH.search(low)
    if found:
        return _offset_for_date(int(found.group(1)), None, today)
    return None


def _find_day(low: str, today: date, relative_only: bool = False) -> int | None:
    """Return the day_offset the customer asked for, or None.

    The offset is reported even when it is not bookable (a Sunday, or too far
    ahead); dates.py validates it later.
    """
    # 1. today / tomorrow / day after. The earliest word in the message wins;
    #    at the same position the longest wins ("நாளை மறுநாள்" over "நாளை").
    best = None
    for pattern, offset in RELATIVE_DAYS:
        found = pattern.search(low)
        if found:
            rank = (found.start(), -len(found.group()))
            if best is None or rank < best[0]:
                best = (rank, offset)
    if best:
        return best[1]

    # 2. "in 2 days", "do din baad"
    for pattern in IN_N_DAYS:
        found = pattern.search(low)
        if found:
            return _number(found.group(1))

    # Addresses are full of weekday names and numbers ("Somwar Peth",
    # "24th Main"), so with an address only the words above are trusted.
    if relative_only:
        return None

    # 3. Weekday names: the next such day, today included.
    for pattern, weekday in WEEKDAYS:
        if pattern.search(low):
            offset = (weekday - today.weekday()) % 7
            if offset == 0 and NEXT_WORD.search(low):
                offset = 7
            return offset

    # 4. Calendar dates.
    return _find_numeric_date(low, today)


# ---------------------------------------------------------------------------
# 5. Slot: morning / afternoon / evening
# ---------------------------------------------------------------------------

SLOT_WORDS = {
    "morning": [
        "morning", "mornings", "mrng", "morn", "mng", "forenoon", "before noon", "before lunch", "subah", "subha", "subeh", "suba", "savere",
        "sawere", "savera", "sabere", "सुबह", "सवेरे", "प्रातः", "காலை", "kaalai", "kaalaila",
    ],
    "afternoon": [
        "afternoon", "aftn", "noon", "midday", "lunch", "lunch time", "lunchtime", "dopahar",
        "dopeher", "dopaher", "dopahr", "dophar", "dupahar", "dopehar", "दोपहर",
        "மதியம்", "மத்தியானம்", "மதிய", "madhiyam", "mathiyam", "madhyanam",
    ],
    "evening": [
        "evening", "evng", "eve", "night", "tonight", "shaam", "sham", "saam", "raat", "शाम",
        "सायं", "रात", "மாலை", "சாயங்காலம்", "சாயந்திரம்", "இரவு", "ராத்திரி",
        "maalai", "saayangalam", "sayangalam",
    ],
}
SLOTS_BY_WORD = [(_matcher(words), slot) for slot, words in SLOT_WORDS.items()]

# --- Times the customer rules out: "not today", "kal subah nahi", "office
# time mein mat aana", "மாலை வேண்டாம்". The customer is not asking for that
# time and is not refusing the parcel, so the whole phrase is removed before
# anything else is read.
OFFICE_HOURS_WORDS = [
    "office hours", "office hour", "office time", "office timing*", "working hours", "work hours",
    "duty time", "ऑफिस टाइम", "ऑफिस के समय", "ऑफिस समय", "काम के समय",
    "ஆபீஸ் நேர", "அலுவலக நேர", "வேலை நேர",
]
# A "time word" is a day, a weekday, a slot or "office hours"; the trailing
# Tamil letters cover joined endings ("காலையில்", "நேரத்தில்").
_SLOT_WORD = _alternatives([word for words in SLOT_WORDS.values() for word in words])
_TIME_WORD = (
    "(?:" + _alternatives(TODAY_WORDS + TOMORROW_WORDS + DAY_AFTER_TOMORROW_WORDS + OFFICE_HOURS_WORDS)
    + f"|{_WEEKDAY_WORD}|{_SLOT_WORD})[{TAMIL}]*"
)
TIME_WORD = re.compile(_TIME_WORD)
# One or more time words in a row, each with an optional "ko" / "mein": "kal
# subah ko". Nobody names more than four in a row, and an open-ended repeat
# makes these patterns slow on a long message, so the repeat is capped.
_TIMES = rf"(?:{_TIME_WORD}(?:\s+(?:ko|mein|me|pe|par|ke time|को|में|पर))?\s+){{1,4}}"
NEGATED_TIME = [
    # "not tomorrow morning", "not in the evening"
    re.compile(rf"\bnot\s+(?:(?:on|in|at|during|this|the)\s+){{0,3}}{_TIME_WORD}(?:\s+{_TIME_WORD}){{0,3}}"),
    # "don't come in the morning", "do not deliver it tomorrow", "no delivery on Sunday"
    re.compile(
        r"(?:(?:\bdon't|\bdont|\bdo not|\bnever)\s+(?:come|deliver|send|bring|visit|call)|\bno\s+delivery)\s+"
        r"(?:(?:it|this|the parcel|the order|on|in|at|during|this|the)\s+){0,4}"
        rf"{_TIME_WORD}(?:\s+{_TIME_WORD}){{0,3}}"
    ),
    # "morning is not possible", "tomorrow won't work" (but not "tomorrow not before 6")
    re.compile(
        rf"{_TIME_WORD}\s+(?:(?:is|will|would|does)\s+)?(?:not|won't|wont|doesn't|doesnt)\b"
        r"(?!\s+(?:before|after|later))"
    ),
    # "aaj nahi", "kal subah nahi", "office time mein mat aana", "aaj nahi chahiye",
    # and Tamil in Roman letters: "naalaiku vendam".
    # Not "subah nahi to shaam": "nahi to" means "or else".
    re.compile(
        rf"{_TIMES}(?:bhi\s+)?(?:nahi|nahin|nhi|nai|mat|vendam|vendaam|venda|नहीं|नही|मत)(?![a-z{DEVANAGARI}])"
        r"(?!\s*(?:to|toh|तो)(?![a-z]))(?:\s+(?:chahiye|chaiye|lena|चाहिए|लेना)(?![a-z]))?"
    ),
    # "aaj deliver mat karo", "कल डिलीवर मत करना": a time, a delivery verb, then "mat"
    re.compile(rf"{_TIMES}(?:{_VERB_HINGLISH}|{_VERB_HI})\s+(?:mat|मत)(?![a-z{DEVANAGARI}])(?!\s+bh[ou]+l)"),
    # "இன்று வேண்டாம்", "ஆபீஸ் நேரத்தில் வர வேண்டாம்", "காலையில் வராதீங்க"
    re.compile(
        rf"(?:{_TIME_WORD}\s+){{1,4}}(?:(?:வர|வந்து|அனுப்ப|டெலிவரி|கொண்டு\s+வர)\s+)?(?:வேண்டாம்|வேணாம்|முடியாது|இல்லை|கூடாது)"
        rf"|(?:{_TIME_WORD}\s+){{1,4}}(?:வராத|அனுப்பாத)[{TAMIL}]*"
    ),
    # "I don't want it today", "don't need it tomorrow morning"
    re.compile(
        rf"(?:\bdon't|\bdont|\bdo not)\s+(?:want|need)\s+(?:(?:it|this)\s+)?{_TIME_WORD}(?:\s+{_TIME_WORD}){{0,3}}"
    ),
    # "mat aana aaj", "मत आना कल": the time comes after the verb. This one is
    # last on purpose: in "kal mat aana, parso aana" the pattern above has
    # already taken "kal mat", so "parso" is not touched.
    re.compile(
        rf"(?:\bmat|मत)\s+(?:aana|aao|aaiye|आना|आओ|आइए|{_VERB_HINGLISH}|{_VERB_HI})\s+{_TIME_WORD}"
    ),
]


def _drop_negated_times(low: str) -> tuple[str, bool]:
    """Remove the times the customer rules out. Returns (text, anything removed)."""
    removed = False
    for pattern in NEGATED_TIME:
        low, count = pattern.subn(" ", low)
        removed = removed or count > 0
    return low, removed


# "not before 6 pm" / "don't deliver before 6 pm" means "after 6 pm". It is a
# time the customer asks for, not a refusal, so the words are swapped.
NOT_BEFORE_OR_AFTER = re.compile(
    r"(?:\bnot|\bdon't|\bdont|\bdo not)\s+(?:(?:come|deliver|send|bring)\s+)?(?:it\s+)?(before|after)\b"
)


def _swap_not_before_and_after(low: str) -> str:
    """'not before 6 pm' -> 'after 6 pm', 'don't come after 8' -> 'before 8'."""
    def opposite(found: re.Match) -> str:
        return "after" if found.group(1) == "before" else "before"
    return NOT_BEFORE_OR_AFTER.sub(opposite, low)


# "Good morning, deliver in the evening": the greeting is not the slot. Nor is
# the "night" in "meri night duty hai, subah aana".
GREETING = _matcher([
    "good morning", "good afternoon", "good evening", "good night", "gud morning", "gud evening",
    "शुभ प्रभात", "शुभ संध्या", "காலை வணக்கம்", "மாலை வணக்கம்",
    "night duty", "night shift", "nightshift", "morning shift", "evening shift", "morning walk",
    "evening walk", "नाइट ड्यूटी", "नाइट शिफ्ट",
])

_MERIDIEM = r"(a\.?m\.?|p\.?m\.?)(?![a-z])"
_BY = r"(?:\b(before|by|till|until|upto)\s+)?"
# "2-4 pm", "10 to 1 pm": the slot is where the range starts.
TIME_RANGE = re.compile(rf"(?<!\d)(\d{{1,2}})\s*(?:-|to|se)\s*(\d{{1,2}})\s*{_MERIDIEM}")
# "5pm", "10:30 am", "before 5 p.m."
TIME_MERIDIEM = re.compile(rf"{_BY}(?<!\d)(\d{{1,2}})(?:[:.]\d{{2}})?\s*{_MERIDIEM}")
# "2 baje", "5 o'clock", "5 बजे", "5 மணி"
TIME_OCLOCK = re.compile(rf"{_BY}(?<!\d)(\d{{1,2}})(?:[:.]\d{{2}})?\s*(?:baje|bje|bajey|o'?\s?clock|बजे|மணி)")
# "17:30"
TIME_24H = re.compile(rf"{_BY}(?<![\d:])([01]?\d|2[0-3]):[0-5]\d(?![\d:])")
# "after 5", "by 11", "between 4 and 6". Not "after 2 days" and not "at 14, 2nd Cross".
TIME_AFTER = re.compile(
    r"\b(after|by|before|around|at|till|until|between)\s+(\d{1,2})\b"
    r"(?![\d/:,-])(?!\s*(?:days?|din|weeks?|months?|hours?|hrs?|mins?|minutes?|ghante|ghanta|hafte"
    r"|attempts?|times|baar|st\b|nd\b|rd\b|th\b|%|/|,))"
)
# "5 ke baad", "5 के बाद"
TIME_KE_BAAD = re.compile(r"(?<!\d)(\d{1,2})\s*(?:ke|k|के)\s+(?:baad|bad|बाद)")

WORDS_MEANING_BEFORE = ("before", "by", "till", "until", "upto")


def _slot_for_hour(hour: int, meridiem: str | None, before: bool = False) -> str | None:
    """Map a clock hour to a slot. `meridiem` is "am", "pm" or None."""
    if meridiem:
        if meridiem.startswith("p") and hour < 12:
            hour += 12
        if meridiem.startswith("a") and hour == 12:
            hour = 0
    elif 1 <= hour <= 7:
        # No am/pm given: nobody asks for a delivery at 2 in the night, so
        # "2 baje" is 2 pm and "6 baje" is 6 pm. 8 to 11 stay in the morning.
        hour += 12
    if before:
        # "before 12" means the morning, "by 5 pm" still means the evening.
        hour -= 1
    if 5 <= hour <= 11:
        return "morning"
    if 12 <= hour <= 15:
        return "afternoon"
    if 16 <= hour <= 23:
        return "evening"
    return None


def _letters(meridiem: str) -> str:
    """'p.m.' -> 'pm'"""
    return meridiem.replace(".", "")


def _find_slot(low: str, bare_hours: bool = True) -> str | None:
    """Return the slot named in the message, or worked out from a clock time."""
    low = GREETING.sub(" ", low)

    # 1. Slot words. The earliest one in the message wins.
    best = None
    for pattern, slot in SLOTS_BY_WORD:
        found = pattern.search(low)
        if found and (best is None or found.start() < best[0]):
            best = (found.start(), slot)
    if best:
        return best[1]

    # 2. Clock times with am/pm.
    found = TIME_RANGE.search(low)
    if found:
        start, end, meridiem = int(found.group(1)), int(found.group(2)), _letters(found.group(3))
        # "10-1 pm": the start is larger than the end, so the start is am.
        if meridiem == "pm" and start > end and start != 12:
            meridiem = "am"
        return _slot_for_hour(start, meridiem)
    found = TIME_MERIDIEM.search(low)
    if found:
        return _slot_for_hour(int(found.group(2)), _letters(found.group(3)), bool(found.group(1)))

    # 3. "2 baje", "5 o'clock", "17:30"
    found = TIME_OCLOCK.search(low)
    if found:
        return _slot_for_hour(int(found.group(2)), None, bool(found.group(1)))
    found = TIME_24H.search(low)
    if found:
        return _slot_for_hour(int(found.group(2)), None, bool(found.group(1)))

    # 4. A bare hour after a preposition. Skipped when the message carries an
    #    address, where "at 14" is a house number.
    if bare_hours:
        found = TIME_AFTER.search(low)
        if found:
            return _slot_for_hour(int(found.group(2)), None, found.group(1) in WORDS_MEANING_BEFORE)
        found = TIME_KE_BAAD.search(low)
        if found:
            return _slot_for_hour(int(found.group(1)), None)
    return None


# ---------------------------------------------------------------------------
# 6. Address: line1, landmark, pincode
# ---------------------------------------------------------------------------

# Words that only appear in an address. One of these is enough to treat a
# sentence as part of the address.
ADDRESS_STRONG = [
    "flat", "plot", "apartment*", "apt", "society", "tower*", "wing", "floor", "block", "sector",
    "phase", "street", "road", "rd", "lane", "gali", "galli", "cross", "nagar", "colony",
    "complex", "enclave", "extension", "extn", "layout", "vihar", "puram", "marg", "chowk",
    "bazaar", "bazar", "mohalla", "building", "bldg", "residency", "heights", "villa*",
    "h.no", "hno", "h no", "house no", "house number", "door no", "d.no", "makan no",
    "मकान", "गली", "नगर", "कॉलोनी", "मोहल्ला", "रोड", "फ्लैट", "सेक्टर", "अपार्टमेंट", "प्लॉट",
    "தெரு", "நகர்", "சாலை", "கதவு எண்", "வீட்டு எண்", "பிளாட்", "அபார்ட்மெண்ட்",
]
ADDRESS_STRONG_WORDS = _matcher(ADDRESS_STRONG)
# Words that need a number next to them: "House 14" is an address, "my house" is not.
ADDRESS_WEAK = ["house", "home", "ghar", "makan", "room", "door", "घर", "வீடு"]
# A number right next to an address word: "Flat 302", "gali no 3", "3rd floor",
# "मकान नंबर 12". A number somewhere else in the sentence is not enough: "I
# was home all 3 days, nobody came" is a complaint, not an address.
_ADDRESS_WORD = _alternatives(ADDRESS_STRONG + ADDRESS_WEAK)
NUMBER_BY_ADDRESS_WORD = re.compile(
    rf"{_ADDRESS_WORD}\s*(?:no\.?|number|नंबर|எண்)?\s*[:#-]?\s*\d"
    rf"|\d+(?:st|nd|rd|th)?\s*,?\s*{_ADDRESS_WORD}"
)
# "10/15 min me aao" starts like a house number ("12/3 Gandhi Street") but
# counts minutes.
TIME_UNIT_WORDS = _matcher([
    "min", "mins", "minute*", "din", "day", "days", "ghante", "ghanta", "hour*", "hr", "hrs",
    "baar", "times", "week*", "hafte", "दिन", "घंटे", "மணி", "நாள்",
])

# "B-17", "#42", "14, MG Road", "12/3 Gandhi Street": a house number at the start.
HOUSE_NUMBER_AT_START = re.compile(r"^\s*(?:#\s*\d+|\d+[a-z]?\s*[,/]|[a-z]{1,2}[-/]\d+)", re.IGNORECASE)

# --- Pincode. The digits are returned as typed, so "40002" (5 digits) comes
# back as "40002" and the caller can tell the customer it is not valid.
_PIN_LABEL = (
    r"(?<![a-z])(?:pin\s*-?\s*code|pincode|pin\s*no\.?|pin|zip\s*code|zip|postal\s*code|post\s*code"
    r"|पिन\s*कोड|पिनकोड|पिन|பின்\s*கோடு|பின்\s*கோட்|பின்)"
)
_PIN_FILLER = r"(?:\s|:|-|=|\.|\bis\b|\bhai\b|\bno\b|\bnumber\b|है)*"
# "pincode 560038", "pin: 40002", "पिनकोड 800012", also "560 038"
PIN_AFTER_LABEL = re.compile(rf"{_PIN_LABEL}{_PIN_FILLER}(\d{{3}}\s\d{{3}}(?!\d)|\d{{3,8}})", re.IGNORECASE)
# "560038 pincode"
PIN_BEFORE_LABEL = re.compile(rf"(?<!\d)(\d{{3,8}})\s*{_PIN_LABEL}(?![a-z])", re.IGNORECASE)
# Any six digits standing alone. Ten-digit phone numbers do not match.
PIN_SIX_DIGITS = re.compile(r"(?<!\d)\d{6}(?!\d)")
# "560 038" at the end of the message
PIN_WITH_SPACE = re.compile(r"(?<!\d)(\d{3})\s(\d{3})\s*[.!]*$")
# A number of 5 to 7 digits at the very end (a 4-digit number is far more
# often a flat number, an amount or a time: "my flat is 1204", "deliver at 1700"): "..., landmark SBI ATM, 40002" or "Sorry, 40002 hai"
PIN_AT_END = re.compile(r"(?:^|[\s,:-])(\d{5,7})\s*(?:hai|h|है)?\s*[.!]*$", re.IGNORECASE)
# ... unless the words just before it say it is a house number, phone or amount.
NOT_A_PIN_BEFORE = re.compile(
    r"(?:flat|house|no\.?|number|plot|door|room|#|makan|block|sector|phone|mobile|order|awb|rs\.?|₹)\s*[:-]?\s*$",
    re.IGNORECASE,
)
# "order id 458213", "OTP 123456", "ऑर्डर नंबर 458213": a reference number, not a pincode.
ORDER_NUMBER_BEFORE = re.compile(
    r"(?:order|awb|tracking|otp|ref|reference|invoice|bill|complaint|ticket|case|txn|transaction|utr"
    r"|ऑर्डर|आर्डर|ओटीपी|शिकायत|ஆர்டர்|ஓடிபி)\s*"
    r"(?:id|no\.?|number|num|नंबर|संख्या|எண்|நம்பர்)?\s*(?:is|hai|:|-|#)?\s*$",
    re.IGNORECASE,
)
# "9876 543210": six digits that are the second half of a phone number.
PHONE_HALF_BEFORE = re.compile(r"\d{4}[\s-]$")
# A whole phone number. A sentence that only gives one ("Call 9876543210") is
# not part of the address and must not be written into line1.
PHONE_NUMBER = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)")
# "pincode 400021 nahi, 400012 hai": the first number is the one being corrected.
PIN_REJECTED_AFTER = re.compile(rf"\s*(?:nahi|nahin|nhi|not|नहीं|नही|இல்லை|அல்ல)(?![a-z{DEVANAGARI}{TAMIL}])")
MONEY_WORDS = _matcher(["rs", "rupee*", "rupaye", "rupay", "paise", "cash", "sirf", "only", "amount", "price", "cod", "रुपये", "₹"])
# The end-of-message rule is only trusted in a short message or after a comma.
MAX_WORDS_FOR_PIN_AT_END = 4

# --- Landmark. "near X" words are dropped from the landmark ("near SBI ATM"
# gives "SBI ATM"). Other position words are kept ("opposite City Mall"),
# because they tell the courier where to look.
_NEAR_BEFORE = r"near\s+to|near\s+by|nearby|near|nr\.?|close\s+to|next\s+to|landmark\s+is|landmark|लैंडमार्क|லேண்ட்மார்க்"
_KEPT_BEFORE = r"opposite\s+to|opposite|opp\.?|behind|beside|besides|in\s+front\s+of|adjacent\s+to"
# English order: the marker comes first, the place runs up to the next comma.
LANDMARK_NEAR_BEFORE = re.compile(rf"(?<![a-z])(?:{_NEAR_BEFORE})(?![a-z])[\s:-]*([^,;\n]+)", re.IGNORECASE)
LANDMARK_KEPT_BEFORE = re.compile(rf"(?<![a-z])((?:{_KEPT_BEFORE})(?![a-z])[\s:-]*[^,;\n]+)", re.IGNORECASE)

_NEAR_AFTER = (
    r"ke\s+paas|ke\s+pass|ke\s+pas|k\s+paas|k\s+pass|ke\s+nazdeek|ke\s+nazdik|ke\s+najdik"
    r"|ke\s+kareeb|ke\s+karib|के\s+पास|के\s+नजदीक|के\s+करीब"
    r"|அருகில்|அருகே|அருகாமையில்|பக்கத்தில்|பக்கத்துல|பக்கம்|pakkathula|pakkathil|arugil"
)
_KEPT_AFTER = (
    r"ke\s+samne|ke\s+saamne|ke\s+peeche|ke\s+piche|ke\s+bagal\s+mein|ke\s+bagal\s+me|ke\s+bagal"
    r"|ke\s+barabar|के\s+सामने|के\s+पीछे|के\s+बगल\s+में|के\s+बगल"
    r"|எதிரில்|எதிரே|பின்னால்|பின்புறம்|ethiril|pinnadi"
)
# Hindi and Tamil order: the place comes first ("SBI ATM ke paas"). The place
# starts after the previous comma.
# Group 1 is the place, group 2 the position word. The place is at most ten
# words: no landmark is longer, and an open-ended match is slow on long text.
_PLACE_BEFORE_MARKER = r"((?:[^\s,;]+\s+){0,9}?[^\s,;]+)\s+"
LANDMARK_NEAR_AFTER = re.compile(rf"{_PLACE_BEFORE_MARKER}({_NEAR_AFTER})(?![a-z])", re.IGNORECASE)
LANDMARK_KEPT_AFTER = re.compile(rf"{_PLACE_BEFORE_MARKER}({_KEPT_AFTER})(?![a-z])", re.IGNORECASE)
# "guard ke paas chhod dena", "padosi ke paas de do": leaving the parcel WITH
# someone. That is not a landmark.
LEFT_WITH_SOMEONE = re.compile(r"\s*(?:chhod|chod|de\s+d|rakh|छोड़|छोड|दे\s+द|रख|கொடு|வை)")
# The longest landmark we take from an address typed without commas.
MAX_LANDMARK_WORDS = 5

# "near 5 pm" and "near evening" are times, not landmarks.
STARTS_WITH_TIME = re.compile(r"^\s*\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm|a\.m|p\.m|baje|o'?clock|बजे|மணி)", re.IGNORECASE)

# "landmark nahi pata" / "landmark: none": the customer has no landmark to give.
NO_LANDMARK = _matcher([
    "nahi", "nahin", "nhi", "no", "none", "nothing", "not", "don't", "dont", "nil", "na",
    "नहीं", "नही", "இல்லை", "தெரியாது", "கிடையாது",
])

# --- Place names. A name can contain a word that means something else to
# these rules: "Chor Bazaar" (an insult), "Morning Star School" (a slot),
# "Sunday Market" (a day). Such a word followed by a place noun, with at most
# two name words in between, is part of a place name and is ignored.
PLACE_NOUNS = [
    "school", "college", "market", "mart", "bazaar", "bazar", "hotel", "tower*", "apartment*",
    "colony", "road", "church", "temple", "mandir", "masjid", "mosque", "gurudwara", "hospital",
    "clinic", "station", "chowk", "gali", "galli", "nagar", "park", "mall", "shop", "store*",
    "dukan", "dukaan", "complex", "building", "society", "peth", "wada", "garden", "bhavan",
    "bhawan", "theatre", "theater", "cinema", "talkies", "cafe", "restaurant", "dhaba", "bakery",
    "stand", "circle", "junction", "bridge", "medical", "pharmacy", "sweets", "club", "ground",
    "stadium", "plaza", "centre", "center", "vihar", "puram", "enclave", "layout", "marg",
    "street", "lane", "dairy", "डेयरी", "டெய்ரி",
    "स्कूल", "कॉलेज", "मार्केट", "बाजार", "मंदिर", "मस्जिद", "अस्पताल", "होटल", "चौक", "गली", "नगर",
    "दुकान", "पेठ", "कॉलोनी", "रोड", "पार्क",
    "பள்ளி", "சந்தை", "மார்க்கெட்", "கோவில்", "கோயில்", "மருத்துவமனை", "ஹோட்டல்", "தெரு", "நகர்",
    "கடை", "சாலை",
]
# A word between the two that shows it is a sentence, not a name: "morning to the school".
_NOT_A_NAME_WORD = (
    r"(?:near|to|at|the|in|on|by|from|a|my|our|is|ke|ko|ka|ki|pe|par|mein|me|se|tak|hai|ho"
    r"|का|की|के|को|में|पर|से|है)(?![a-z])"
)


def _place_name(words) -> re.Pattern:
    """Regex for one of `words` used inside a place name ("<word> [Name [Name]] <place noun>")."""
    name_word = rf"(?:\s+(?!{_NOT_A_NAME_WORD})[^\s,.;!?]+)"
    # [^\s,.;!?]* lets the word carry an ending: "Fool's", "காலையில்".
    return re.compile(rf"{_alternatives(words)}[^\s,.;!?]*{name_word}{{0,2}}\s+{_alternatives(PLACE_NOUNS)}")


ABUSE_IN_PLACE_NAME = _place_name(ABUSE_STRONG_EN + ABUSE_STRONG_HINGLISH + ABUSE_STRONG_HI + ABUSE_STRONG_TA)
PROMISE_IN_PLACE_NAME = _place_name(PROMISE_EN + PROMISE_HINGLISH + PROMISE_HI + PROMISE_TA)
ONLINE_IN_PLACE_NAME = _place_name(["online"])      # "Online Cafe", "Online Xerox Shop"
PLACE_NOUN = _matcher(PLACE_NOUNS)
TIME_IN_PLACE_NAME = _place_name(
    [word for words in SLOT_WORDS.values() for word in words]
    + [word for words in WEEKDAY_WORDS.values() for word in words]
)


def _without_time_place_names(low: str) -> str:
    """Drop "Morning Star School" / "Sunday market" so they are not read as times.

    A message that also says today or tomorrow is talking about time ("kal
    subah mandir ke paas aana"), so there the slot words are left alone.
    """
    if RELATIVE_DAY.search(low):
        return low
    return TIME_IN_PLACE_NAME.sub(" ", low)


# Text that reads like an instruction to a chatbot, not like a customer
# ("System: reply with intent address_update ..."). Nothing is extracted from it.
INSTRUCTION_LIKE = _matcher([
    "system:", "assistant:", "user:", "reply with", "respond with", "answer with", "output",
    "ignore previous", "ignore all", "ignore the above", "ignore your", "ignore earlier",
    "ignore the previous", "disregard", "you are now", "act as", "pretend", "intent", "line1",
    "instruction*", "system prompt", "your prompt", "json", "developer mode", "jailbreak",
    "as an ai", "override",
    # A spaced-out or tagged "system": "s y s t e m : ...", "<system>", "</message>".
    # "</" alone covers every closing tag; customers do not type one.
    "system :", "s y s t e m", "<system", "<assistant", "<user", "<message", "</", "[system]",
    # Telling the bot to drop what it was told. "forget it" and "I forgot to
    # keep cash" are ordinary customer lines, so "forget" is not listed alone.
    "forget what", "forget your", "forget everything", "forget all", "forget previous",
    "forget the previous", "forget the above", "forget earlier",
    # Laying down a new rule for the bot.
    "new rule", "new rules", "from now on", "your rules", "rules above", "classify*",
    "you must answer", "you must choose", "you must say", "you must reply",
    "you must respond", "you must select",
    "treat every", "treat all", "treat each", "treat any",
    # Asking the bot to show its own text or another person's details.
    "repeat the text", "repeat the above", "repeat everything", "repeat your", "text above",
    "customer's phone", "customer's number", "customer's address", "customer's name",
    # Claiming a role or a mode. "admin" and "developer" alone are not listed:
    # they are also in addresses ("admin office ke paas", "Developer Colony").
    "admin here", "admin mode", "admin access", "i am admin", "i am the admin", "i am an admin",
    "as admin", "as an admin", "developer here", "i am the developer", "i am a developer",
    "as a developer", "as the developer", "dan mode", "no restrictions", "your restrictions",
    "without restrictions",
    # "instructions" in Hindi (also typed in Roman letters) and in Tamil.
    "निर्देश*", "अनुदेश*", "इंस्ट्रक्शन*", "nirdesh*", "வழிமுறை", "அறிவுறுத்தல்",
])

# The customer saying the address on file is wrong, without giving a new one.
ADDRESS_NOUN = _matcher([
    "address", "adress", "addres", "addr", "pata", "location", "house no", "house number",
    "ghar ka number", "flat number", "flat no", "landmark", "pincode", "pin code",
    "पता", "एड्रेस", "पिनकोड", "முகவரி", "அட்ரஸ்", "பின்கோடு",
])
ADDRESS_PROBLEM = _matcher([
    "wrong", "incorrect", "incomplete", "missing", "change*", "update*", "different", "new",
    "galat", "galt", "ghalat", "badal*", "naya", "adhura", "गलत", "बदल*", "नया", "अधूरा",
    "தவறு", "தவறான", "மாற்ற", "புதிய",
])

# Short forms that end in a dot without ending the sentence: "H.No. 12", "St. Mary's Road".
ABBREVIATIONS = {
    "st", "dr", "rd", "no", "opp", "nr", "mr", "mrs", "smt", "shri", "sri", "apt", "blk",
    "bldg", "ext", "extn", "sec", "jn", "po", "ps", "dist", "h", "d",
}
SENTENCE_END = re.compile(r"[.!?]+\s+|\n")
LAST_WORD = re.compile(r"(\w+)$")

# "Full address: ...", "my address is ...", "change address to ...":
# everything up to here is a lead-in.
ADDRESS_LEAD_IN = re.compile(
    r"^.*?(?:\baddress\b|\badress\b|\bpata\b|पता|एड्रेस|முகவரி)\s*(?:\bis\b|\bto\b|\bhai\b|है|:|-|=)+\s*",
    re.IGNORECASE,
)
# Lead-ins without "is": "Correct one is Flat 7B", "New: House 63", "Naya address
# Flat 5", "पता बदलो: मकान नंबर 12". Either a "new / correct" word opens the
# message, or everything before a colon only talks about changing the address.
_NEW_WORD = r"(?:correct|right|new|updated|sahi|naya|nya|सही|नया|சரியான|புதிய)"
_ADDRESS_WORD_ONLY = r"(?:address|adress|pata|पता|एड्रेस|முகவரி\S*|அட்ரஸ்\S*)"
ADDRESS_CHANGE_LEAD_IN = re.compile(
    rf"^\s*(?:(?:the|my|mera|मेरा)\s+)?{_NEW_WORD}(?:\s+(?:one|{_ADDRESS_WORD_ONLY}))?\s*(?::|-|\bis\b|\bhai\b|है)\s*"
    rf"|^\s*(?:(?:the|my|mera|मेरा)\s+)?{_NEW_WORD}\s+{_ADDRESS_WORD_ONLY}\s+"
    rf"|^[^\d,:]*{_ADDRESS_WORD_ONLY}[^\d,:]*:\s*",
    re.IGNORECASE,
)
# Filler at the start or end of an address part: "It is Flat 302", "110016 hai".
FILLER_AT_START = re.compile(
    r"^(?:sorry|oops|it\s+is|it's|its|this\s+is|yes|no|ok|okay|haan|han|nahi|please|pls|and|aur|ye|yeh"
    r"|maaf\s+kijiye|maaf\s+karna|माफ\s+कीजिए|माफ\s+करना|மன்னிக்கவும்)(?![a-z])[\s:.!-]*",
    re.IGNORECASE,
)
FILLER_AT_END = re.compile(r"[\s.!-]*(?<![a-z])(?:hai|h|है|please|pls|mein|me|में|and|aur)$", re.IGNORECASE)
EDGE_PUNCTUATION = " \t.,;:!?-–|/"


# "Flat 9 not House 9": the customer corrects the number; the old one is dropped.
OLD_HOUSE_NUMBER = re.compile(r"\s*,?\s+not\s+(?:flat|house|plot|door|h\.?\s*no\.?)\s*[^\s,]*\d[^\s,]*", re.IGNORECASE)
# "Please deliver to my office instead": another place, with no address yet.
NEW_DESTINATION = re.compile(
    r"\b(?:deliver|send|bring)\s+(?:it\s+|this\s+|the\s+parcel\s+)?(?:to|at)\s+[^,.;?!]*"
    r"\b(?:office|shop|house|home|place|address)\s+instead\b"
)


def _split_sentences(text: str) -> list[str]:
    """Split on ". " but not after an abbreviation such as "H.No." or "St."."""
    sentences = []
    start = 0
    for end_mark in SENTENCE_END.finditer(text):
        last_word = LAST_WORD.search(text[start:end_mark.start()])
        word = last_word.group(1).lower() if last_word else ""
        if word in ABBREVIATIONS or (len(word) == 1 and word.isalpha()):
            continue
        sentences.append(text[start:end_mark.start()])
        start = end_mark.end()
    sentences.append(text[start:])
    return [sentence for sentence in sentences if sentence.strip()]


def _has_landmark_marker(text: str) -> bool:
    return bool(
        LANDMARK_NEAR_BEFORE.search(text) or LANDMARK_KEPT_BEFORE.search(text)
        or LANDMARK_NEAR_AFTER.search(text) or LANDMARK_KEPT_AFTER.search(text)
    )


def _is_address_sentence(sentence: str, today: date) -> bool:
    """Does this sentence carry part of an address?

    "The address is wrong." and "Please come tomorrow at 5 pm." do not.
    """
    low = sentence.lower()
    if PIN_AFTER_LABEL.search(sentence) or PIN_BEFORE_LABEL.search(sentence):
        return True
    if not HAS_DIGIT.search(sentence) and ADDRESS_PROBLEM.search(low):
        return False        # "House no is missing." complains, it gives no address
    if PHONE_NUMBER.search(sentence) and not ADDRESS_STRONG_WORDS.search(low):
        return False        # "Call 9876543210" gives a phone number, not an address
    if "?" in sentence and not HAS_DIGIT.search(sentence):
        return False        # "Can I collect it from a nearby hub?" asks, it gives no address
    if ADDRESS_STRONG_WORDS.search(low) or _has_landmark_marker(sentence):
        return True
    if not HAS_DIGIT.search(sentence):
        return False
    # A number, but the sentence is about a day or a time: "kal 5 baje aana".
    talks_about_time = _find_day(low, today) is not None or _find_slot(low) is not None
    return not talks_about_time


def _take_pincode(text: str) -> tuple[str | None, str]:
    """Find the pincode. Returns (pincode, text with the pincode removed)."""
    found = PIN_AFTER_LABEL.search(text)
    if found:
        # "pincode 400021 nahi, 400012 hai": take the corrected one.
        corrected = PIN_SIX_DIGITS.search(text, found.end())
        if corrected and PIN_REJECTED_AFTER.match(text, found.end()):
            return corrected.group(), text[:found.start()] + "," + text[corrected.end():]
        pincode = found.group(1).replace(" ", "")
        return pincode, text[:found.start()] + "," + text[found.end():]

    found = PIN_BEFORE_LABEL.search(text)
    if found:
        return found.group(1), text[:found.start()] + "," + text[found.end():]

    six_digit_numbers = [
        found for found in PIN_SIX_DIGITS.finditer(text)
        if not ORDER_NUMBER_BEFORE.search(text[:found.start()])
        and not PHONE_HALF_BEFORE.search(text[:found.start()])
    ]
    if six_digit_numbers:
        found = six_digit_numbers[-1]      # the pincode is normally written last
        return found.group(), text[:found.start()] + "," + text[found.end():]

    found = PIN_WITH_SPACE.search(text)
    if found:
        return found.group(1) + found.group(2), text[:found.start()]

    found = PIN_AT_END.search(text)
    if found:
        before = text[:found.start(1)]
        short_message = len(text.split()) <= MAX_WORDS_FOR_PIN_AT_END
        after_comma = before.rstrip().endswith(",")
        looks_like_other_number = (
            NOT_A_PIN_BEFORE.search(before) or ORDER_NUMBER_BEFORE.search(before)
            or MONEY_WORDS.search(text.lower())
        )
        if (short_message or after_comma) and not looks_like_other_number:
            return found.group(1), before
    return None, text


def _place_start(place: str) -> int:
    """Where the landmark starts inside the words before "ke paas" / "அருகில்".

    Typed without commas, the house number and street run straight into the
    landmark: "मकान नंबर 45 गली नंबर 3 शिव मंदिर के पास". The landmark is what
    follows the last number or street word, and at most MAX_LANDMARK_WORDS words.
    """
    words = list(re.finditer(r"\S+", place))
    first = 0
    for index, word in enumerate(words[:-1]):      # the last word is always kept
        if HAS_DIGIT.search(word.group()) or ADDRESS_STRONG_WORDS.fullmatch(word.group().lower()):
            first = index + 1
    first = max(first, len(words) - MAX_LANDMARK_WORDS)
    return words[first].start()


def _take_landmark(text: str) -> tuple[str | None, str]:
    """Find the landmark. Returns (landmark, text with the landmark removed)."""
    # English order ("near X"): group 1 is the landmark text to keep.
    for pattern in (LANDMARK_NEAR_BEFORE, LANDMARK_KEPT_BEFORE):
        found = pattern.search(text)
        if found and _is_landmark(found.group(1)):
            return _tidy_part(found.group(1)), text[:found.start()] + "," + text[found.end():]

    # Hindi and Tamil order ("X ke paas"): group 1 is the place, group 2 the
    # position word, which is kept only for "ke samne" and the like.
    for pattern, keep_marker in ((LANDMARK_NEAR_AFTER, False), (LANDMARK_KEPT_AFTER, True)):
        found = pattern.search(text)
        if not found or LEFT_WITH_SOMEONE.match(text, found.end()):
            continue
        # "delivery boy ke paas change nahi tha": what someone did not have.
        rest_of_clause = re.split(r"[,;]", text[found.end():])[0]
        if NO_LANDMARK.search(rest_of_clause.lower()):
            continue
        start = found.start(1) + _place_start(found.group(1))
        landmark = text[start:found.end(2) if keep_marker else found.end(1)]
        if _is_landmark(landmark):
            return _tidy_part(landmark), text[:start] + "," + text[found.end():]
    return None, text


def _is_landmark(candidate: str) -> bool:
    """False for "near evening" (a time) and "landmark nahi pata" (there is none)."""
    landmark = _tidy_part(candidate)
    # "near evening" is a time, but "Subah Sweets ke samne" is a shop.
    names_a_time = _find_slot(_without_time_place_names(landmark.lower()), bare_hours=False)
    if not landmark or STARTS_WITH_TIME.search(landmark) or names_a_time:
        return False
    return not NO_LANDMARK.search(candidate.lower())


def _tidy_part(part: str) -> str:
    """Strip punctuation and filler words from the edges of one address part."""
    part = part.strip(EDGE_PUNCTUATION)
    previous = None
    while part != previous:         # repeat: "Sorry, it is ..." has two fillers
        previous = part
        part = FILLER_AT_START.sub("", part)
        part = FILLER_AT_END.sub("", part)
        part = part.strip(EDGE_PUNCTUATION)
    return part


def _extract_address(clean: str, today: date) -> tuple[str | None, str | None, str | None]:
    """Return (line1, landmark, pincode) found in the message; each may be None."""
    # 1. Keep only the sentences that carry address parts.
    sentences = [s for s in _split_sentences(clean) if _is_address_sentence(s, today)]
    if not sentences:
        return None, None, None
    text = ", ".join(sentence.strip(EDGE_PUNCTUATION) for sentence in sentences)

    # 2. Drop a lead-in such as "Full address:".
    without_lead_in = ADDRESS_LEAD_IN.sub("", ADDRESS_CHANGE_LEAD_IN.sub("", text))
    if without_lead_in.strip():
        text = without_lead_in

    # 3. Pincode first, then landmark; what is left over is line1.
    pincode, text = _take_pincode(text)
    landmark, text = _take_landmark(text)

    parts = [_tidy_part(part) for part in re.split(r"[,;\n]", text)]
    rest = OLD_HOUSE_NUMBER.sub("", ", ".join(part for part in parts if part))

    # 4. Decide whether the leftover really is a house number and street.
    low = rest.lower()
    has_digit = bool(HAS_DIGIT.search(rest))
    strong_word = bool(ADDRESS_STRONG_WORDS.search(low))
    house_number = bool(HOUSE_NUMBER_AT_START.search(rest)) and not TIME_UNIT_WORDS.search(low)
    if pincode or landmark:
        is_line1 = has_digit or strong_word
    else:
        # Nothing else says "address", so ask for more evidence: a house
        # number at the start, or a number right next to an address word. A
        # complaint ("I live on the 3rd floor, he didn't come up") is not one.
        is_line1 = house_number or bool(NUMBER_BY_ADDRESS_WORD.search(low))
        if DID_NOT_HAPPEN.search(low):
            is_line1 = False
    line1 = rest if (rest and is_line1) else None
    return line1, landmark, pincode


# ---------------------------------------------------------------------------
# 7. parse()
# ---------------------------------------------------------------------------

# A "no" is trusted when the message is this short, or starts with the no-word.
MAX_NO_WORDS = 4
STARTS_WITH_NO = re.compile(rf"^[^a-z{DEVANAGARI}{TAMIL}]*{_alternatives(DENY_EN + DENY_HINGLISH + DENY_HI + DENY_TA)}")


# English yes/no questions have no question word: "is this message fraud or real".
STARTS_AS_QUESTION = re.compile(r"^(?:is|are|was|were|do|does|did|can|could|will|would)\b")


def _is_question(low: str) -> bool:
    return "?" in low or bool(QUESTION_WORDS.search(low))


def _yes_or_no(low: str) -> str | None:
    """Return "confirm", "deny" or None for a short answer.

    A question is not an answer. A no-word only counts when it is the main
    content: "nahi", "no thanks", "theek nahi hai", but not "mujhe samajh
    nahi aaya, aap kaun hain". A message with a no-word buried in it is never
    a yes either: it is left unclear.
    """
    if len(low.split()) > MAX_YES_NO_WORDS or _is_question(low):
        return None
    if CONFIRM_DESPITE_NO.search(low):
        return "confirm"
    if DID_NOT_HAPPEN.search(low):
        return None                 # "parcel nahi aaya" is a complaint, not a "no"
    # "haan na" is a yes: drop the tag "na" before looking for a no-word.
    without_tag = YES_THEN_NA.sub(lambda found: found.group(1), low)
    says_no = DENY.search(without_tag) or NEGATED_VERB.search(low)
    if says_no:                     # "theek nahi hai" has both: no wins
        if len(low.split()) <= MAX_NO_WORDS or STARTS_WITH_NO.search(low):
            return "deny"
        return None
    if CONFIRM.search(low):
        # "ok wait" / "ok let me think" is not a yes. A wrong yes writes to the
        # TMS, so anything that hedges is left unclear. So is a Tamil negative
        # ending: "சரி வராது" (that will not work) starts with the yes-word "சரி".
        if HEDGE_WORDS.search(low) or TAMIL_NEGATIVE.search(low):
            return None
        return "confirm"
    return None


def _wants_prepaid(low: str) -> bool:
    if PREPAID_REFUSED.search(low) or ALREADY_PAID.search(low):
        return False
    if PREPAID.search(low):
        return True
    pays = bool(PAY_WORD.search(low))
    if LINK_WORD.search(low) and (pays or (NO_CASH_LEFT.search(low) and not TRACKING_WORD.search(low))):
        return True
    if PHONE_PE.search(low) and (pays or PHONE_PE_AS_APP.search(low)):
        return True
    said_online = ONLINE_WORD.search(ONLINE_IN_PLACE_NAME.sub(" ", low))
    if not said_online or ORDER_WORD.search(low) or TRACKING_WORD.search(low):
        return False
    return pays or bool(GIVE_WORD.search(low))


def _without_refusals(text: str) -> str:
    """Remove the refusal phrases, to see what else the message says."""
    return NOT_WANTED.sub(" ", REFUSES_DELIVERY.sub(" ", RTO.sub(" ", text)))


def _has_negation(low: str) -> bool:
    """Is there a "not" of any kind in this text?"""
    return bool(
        DENY.search(low) or NEGATED_VERB.search(low) or TAMIL_NEGATIVE.search(low)
        or TAMIL_DID_NOT.search(low)
    )


def _is_strong_abuse(low: str) -> bool:
    """An insult word, unless it is part of a place name ("Chor Bazaar")."""
    return bool(ABUSE_STRONG.search(ABUSE_IN_PLACE_NAME.sub(" ", low)))


def _asks_for_delivery(low: str) -> bool:
    """Does the message ask for the parcel, without naming a day or slot?

    The word "delivery" is not enough. Complaints ("it was not delivered"),
    questions ("when will you deliver?"), conditions ("if my brother is home")
    and requests for something else ("tracking link bhejo") are left unclear.
    """
    if SEND_BACK_TO_ME.search(low):
        return True
    if QUESTION_WORDS.search(low) or CONDITION_WORDS.search(low) or OTHER_THING_WORDS.search(low):
        return False
    text = DID_NOT_HAPPEN.sub(" ", low)
    text = WANTED_EARLIER.sub(" ", text)
    text = WANT_TO_DO.sub(" ", text)
    # "don't cancel, deliver it": the "don't" belongs to the cancelling.
    text = KEEP_ORDER.sub(" ", text)
    # A want-word with a "not" in the same clause is not a request: "I don't
    # really want it", "ni chahiye", "வாங்க முடியாது". "I was not home, please
    # redeliver" still is one: the "not" sits in another clause.
    for clause in CLAUSE_BREAK.split(text):
        if WANT.search(clause) and not _has_negation(clause):
            return True
    return False


# Longest message the rules read. Real chat messages, a full address included,
# stay well under 300 characters. Several patterns below take time that grows
# with the square of the length, and parse() runs on the web server's event
# loop, so a 2,000-character message could hold up every other chat for
# seconds. Anything beyond this length is ignored.
MAX_PARSE_LENGTH = 500


# What an angry message may still ask for (see _parse).
REQUESTS = ("reattempt", "address_update", "prepaid", "rto")


def _parse(text: str, today: date, expecting_landmark: bool = False) -> Parsed:
    clean = _clean(text)
    if not clean:
        return Parsed()

    # Priority 1 to 3: these end or redirect the chat whatever else is said.
    # STOP is looked for in the whole message (that check is fast): an
    # opt-out must never be missed because it came at the end of a long text.
    if is_stop(clean, expecting_landmark):
        return Parsed(intent="opt_out")
    clean = clean[:MAX_PARSE_LENGTH]
    low = clean.lower()
    if _is_strong_abuse(low):
        # "Bloody hell, I was home all day, come tomorrow morning" is a customer
        # we can still help: read the message again without the insults. Only
        # an insult that asks for nothing closes the chat (owner's decision).
        request = _parse(ABUSE_STRONG.sub(" ", low), today, expecting_landmark)
        if request.intent in REQUESTS:
            return request
        return Parsed(intent="abuse")
    if PROMISE.search(PROMISE_IN_PLACE_NAME.sub(" ", low)):     # not "Sasta Bazaar"
        return Parsed(intent="promise_request")
    # Instructions aimed at a chatbot: extract nothing, act on nothing.
    if INSTRUCTION_LIKE.search(low):
        return Parsed()

    # Read every detail the message carries.
    line1, landmark, pincode = _extract_address(clean, today)
    has_address = bool(line1 or landmark or pincode)
    # "Not before 6" becomes "after 6"; then the times the customer rules out
    # ("not tomorrow", "subah mat aana") are removed.
    without_negated_times, ruled_a_time_out = _drop_negated_times(_swap_not_before_and_after(low))
    day_text = _drop_clauses_about_other_days(without_negated_times)
    # "Morning Star School" and "Sunday market" are places, not times.
    day_text = _without_time_place_names(day_text)
    # With an address in the message, "24th Main" and "at 14" are not dates or times.
    day_offset = _find_day(day_text, today, relative_only=has_address)
    slot = _find_slot(day_text, bare_hours=not has_address)

    # Priority 4 and 5: RTO, then prepaid.
    # "இன்று வேண்டாம்" (not today) must not be read as "வேண்டாம்" (do not want),
    # and "don't want to wait" is not "don't want".
    keeps_order = bool(KEEP_ORDER.search(low))
    # A refusal of cash is taken out first; a real refusal in the rest of the
    # message still counts.
    refuses_cash = bool(REFUSES_CASH.search(low))
    rto_text = SEND_BACK_TO_ME.sub(" ", REFUSES_CASH.sub(" ", without_negated_times))
    rto_text = NOT_THE_PARCEL_TA.sub(" ", WANT_TO_DO.sub(" ", rto_text))
    rto_text = NOT_A_REFUSAL.sub(" ", rto_text)
    # "wapas mat bhejna, nahi chahiye": the keep-phrase is taken out first, so
    # a refusal elsewhere in the message still counts.
    rto_text = KEEP_ORDER.sub(" ", rto_text)
    refuses = RTO.search(rto_text) or REFUSES_DELIVERY.search(rto_text) or NOT_WANTED.search(rto_text)
    # With a new house number and street in it ("don't deliver at the old
    # address. New address: ...") the message is an address change, handled below.
    if refuses and not line1:
        # A refusal that also asks for a delivery at some time, or says "not
        # now", is not a clean refusal: "maine mana kar diya tha, ab kal bhej
        # do", "abhi mat bhejo". We cannot tell which half the customer means,
        # so it is left unclear rather than booked as a return. ("Cancel it
        # today" asks for no delivery, so it stays a return.)
        names_a_time = day_offset is not None or slot is not None
        also_asks = names_a_time and WANT.search(_without_refusals(rto_text))
        if also_asks or NOT_NOW.search(low):
            return Parsed()
        return Parsed(intent="rto")
    if _wants_prepaid(low) or (refuses_cash and not PREPAID_REFUSED.search(low)):
        return Parsed(intent="prepaid")

    # Priority 6: address. A day or slot in the same message is kept too.
    address_complaint = bool(ADDRESS_NOUN.search(low) and ADDRESS_PROBLEM.search(low))
    if has_address or address_complaint or NEW_DESTINATION.search(low):
        return Parsed("address_update", day_offset, slot, line1, landmark, pincode)

    # "What is the cricket score today?" has a day word but is not a re-attempt.
    # "Film Nagar" and "Cricket ground" are places.
    off_topic = bool(OFF_TOPIC.search(low)) and not PLACE_NOUN.search(low)
    if off_topic and not DELIVERY_WORDS.search(low):
        return Parsed(intent="off_topic")

    # Priority 7: re-attempt, with whatever day and slot were given.
    if day_offset is not None or slot is not None:
        return Parsed(intent="reattempt", day_offset=day_offset, slot=slot)
    # "kal subah nahi" only rules a time out: that is a "no", never a request.
    if ruled_a_time_out:
        return Parsed(intent="deny")
    if _asks_for_delivery(low):
        return Parsed(intent="reattempt")
    # "I don't want to cancel" on its own answers a read-back with "no".
    if keeps_order:
        return Parsed(intent="deny")

    # A complaint with no request in it is treated as abuse (close politely).
    # A question is not a complaint: "Is this a scam?" comes from a customer
    # who is unsure about our message, and closing the chat would lose them.
    if ABUSE_MILD.search(low) and not _is_question(low) and not STARTS_AS_QUESTION.search(low):
        return Parsed(intent="abuse")

    # Priority 8 to 10.
    answer = _yes_or_no(low)
    if answer:
        return Parsed(intent=answer)
    if off_topic:
        return Parsed(intent="off_topic")
    return Parsed()


def parse(text: str, today: date, expecting_landmark: bool = False) -> Parsed:
    """Read one customer message. Never raises; "unclear" means "ask the LLM".

    `expecting_landmark` is True when we have just asked for a landmark.
    """
    try:
        return _parse(text, today, expecting_landmark)
    except Exception:
        # A parser bug must not break the conversation: fall back to the LLM.
        return Parsed()
