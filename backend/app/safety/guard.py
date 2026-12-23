"""Last check before a message leaves: the agent must never promise money.

The client was billed by a brand after someone on the desk promised 10% off,
so no outgoing message may mention a refund, a discount, cashback, free
delivery, money back, a coupon, an offer or compensation, in any of the four
languages. Declining such a request is done with wording that avoids these
words altogether (see the `no_promise` template).

"Return" is NOT blocked. Returning the parcel to the seller is a real option,
so "return", "wapas", "वापस" and "திருப்பி" are fine on their own. Only
"money ... back" combinations are blocked.

The guard is deliberately strict: a wrongly blocked message is a bug we see in
tests, a wrongly sent promise costs the client money.
"""
import re
import unicodedata


class PromiseViolation(Exception):
    """Raised when an outgoing message contains promise vocabulary."""


# Roman-script patterns (English and Hinglish). \b keeps "offer" from matching
# inside another word, and \s* / [\s-]* allow "cash back" and "cash-back".
_ROMAN_PATTERNS = (
    r"\brefund\w*",                       # refund, refunds, refunded, refundable
    r"\breimburs\w*",
    r"\bdiscount\w*",
    r"\bcash[\s-]*back\b",
    r"\bmoney[\s-]*back\b",
    r"\bfree\s+(?:home\s+)?(?:delivery|shipping)\b",
    r"\bfree\s+of\s+(?:cost|charge)\b",
    r"\b(?:delivery|shipping)\s+(?:is\s+|will\s+be\s+)?free\b",
    r"\bfree\s+(?:mein|me|main)\b",       # Hinglish "free mein" = for free
    r"\bmuft\b",                          # Hinglish "free"
    r"\bcoupons?\b",
    r"\bvouchers?\b",
    r"\bpromo\s*codes?\b",
    r"\d\s*(?:%|percent)\s*off\b",        # "10% off"
    r"\bcompensat\w*",                    # compensate, compensation
    # "offer" only when it is a promise, not every use of the verb:
    r"\boffers\b",
    r"\b(?:special|best|great|new|festive|exclusive|limited)\s+offer\b",
    r"\b(?:we|i|can|will|to)\s+offer\b",
    r"\boffer\s+(?:hai|milega|code|price)\b",
    # Hinglish
    r"\bpais[ae]\s+(?:wapas|vapas|waapas|vaapas|wapis|vapis|lauta)",  # money back
    r"\bchh?(?:oo|u)t\b",                 # chhoot / chhut = discount
    r"\briyaa?yat\b",                     # concession
    r"\bmuaa?v[zj]a\b",                   # compensation
)

# Hindi patterns. \b does not work reliably with Devanagari vowel signs, so
# these are plain "contains" checks. The nukta dot is removed before matching
# (see _normalise), so "रिफ़ंड" and "रिफंड" are the same here.
_HINDI_PATTERNS = (
    r"र[िी]फ(?:ं|ण्|न्)ड",                  # refund
    r"छूट",                               # discount
    r"रियायत",                            # concession
    r"डिस्काउंट",
    r"कैश\s*बैक",
    r"पैस[ेा]\s*(?:वापस|वापिस|लौटा)",       # money back
    r"रकम\s*वापस",
    r"धनवापसी",
    r"मुफ्त",                             # free
    r"फ्री",
    r"कूपन",
    r"[ऑआ]फर",                            # offer
    r"मुआवज",                             # compensation
)

# Tamil patterns, also plain "contains" checks.
_TAMIL_PATTERNS = (
    r"தள்ளுபடி",                           # discount
    r"ர[ீி]ஃ?பண்ட்",                        # refund, in its common spellings
    r"பண(?:ம்|த்தை|த்தைத்)\s*திரு(?:ம்ப|ப்பி)",  # money back
    r"இலவச",                              # free
    r"கேஷ்\s*பேக்",
    r"டிஸ்கவுண்ட்",
    r"சலுகை",                             # concession / offer
    r"ஆஃ?பர்",                             # offer
    r"கூப்பன்",
    r"இழப்பீடு",                           # compensation
)

_BLOCKED = re.compile("|".join(_ROMAN_PATTERNS + _HINDI_PATTERNS + _TAMIL_PATTERNS))

_NUKTA = "\u093c"                  # the dot under letters such as फ़ and ज़
_INVISIBLE = ("\u200b", "\u200c", "\u200d")   # zero-width characters


def _normalise(text: str) -> str:
    """Make different spellings of the same word look the same.

    Lower case, one Unicode form, no nukta dot, no invisible characters, and
    single spaces. Without this, "Refund", "रिफ़ंड" and "रिफंड" would each
    need their own pattern.
    """
    text = unicodedata.normalize("NFD", text)
    text = text.replace(_NUKTA, "")
    text = unicodedata.normalize("NFC", text)
    for character in _INVISIBLE:
        text = text.replace(character, "")
    text = text.lower()
    return " ".join(text.split())


def violates(text: str) -> bool:
    """True if `text` mentions a refund, discount, cashback, free delivery,
    money back, coupon, offer or compensation in any of the four languages."""
    return _BLOCKED.search(_normalise(text)) is not None


def check_outgoing(text: str) -> str:
    """Return `text` unchanged if it is safe to send, otherwise raise.

    Callers do `send(check_outgoing(message))`, so an unsafe message can never
    reach the customer by accident.
    """
    if violates(text):
        raise PromiseViolation("outgoing message contains promise vocabulary")
    return text
