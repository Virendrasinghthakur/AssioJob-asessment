"""Last check before a message leaves: the agent must never promise money.

The client was billed by a brand after someone on the desk promised 10% off,
so no outgoing message may mention a refund, a discount, a lower price, a
waived charge, cashback, free delivery, money back, a coupon, an offer,
compensation or "you don't have to pay", in any of the four languages. The guard looks at vocabulary
only; it does not try to tell "we will give a discount" from "we cannot give
a discount". Declining such a request is therefore done with wording that
avoids these words altogether (see the `no_promise` template). The templates
are fixed text, so in practice the guard protects what a person on the desk
types in the console.

"Return" is NOT blocked. Returning the parcel to the seller is a real option,
so "return", "wapas", "वापस" and "திருப்பி" are fine on their own. Only
"money ... back" combinations are blocked.

Spelling tricks are covered by three passes over the same message (see
`violates`): the text as typed, the text with look-alike characters turned
into letters ("r3fund", "disc0unt", a Cyrillic "е"), and a search for the main
promise words with their letters spread out ("r e f u n d", "re-fund").

The guard is deliberately strict: a wrongly blocked message is a bug we see in
tests, a wrongly sent promise costs the client money.
"""
import re
import unicodedata


class PromiseViolation(Exception):
    """Raised when an outgoing message contains promise vocabulary."""


# Words for "money" and for "back", per script. They are joined into the
# "money ... back" patterns below, so a new spelling is added in one place.
_MONEY_ROMAN = r"(?:money|amount|paise|paisa|paisay|pese|rupees?|rupaye|rupay|rupaiye|rs|rakam|raqam)"
# wapas, vapas, waapas, waapis, wapis, vapis, wapsi, vaapsi ...
_WAPAS_ROMAN = r"[wv]aa?p(?:[ai]s|si)\w*"
_BACK_ROMAN = rf"(?:back|return\w*|lauta\w*|{_WAPAS_ROMAN})"
# The thing whose price is lowered: "price kam kar denge", "half price".
_PRICE_ROMAN = r"(?:price|prices|rate|rates|daam|dam|keemat|kimat|amount|bill|charges?|fees?)"
_RUPEES_ROMAN = r"(?:rs\.?|inr|₹|rupees?|rupaye|rupay|rupaiye)"
# Making a price smaller: reduce, reduced, lower, lowered, adjust, adjusted,
# decrease, and Hinglish "ghata denge".
_LOWER_ROMAN = r"(?:reduc\w+|lower\w*|adjust\w*|decreas\w+|ghata\w*)"
# Where promised money would land: "credit to your wallet".
_WALLET_ROMAN = r"(?:wallet|account|khata|khate)"
# "credit", "credits", "credited", but not "credit card" (a way to pay).
_CREDIT_ROMAN = r"credit(?:s|ed)?\b(?!\s+cards?\b)"
# What may follow "you don't have to pay" without it being a promise.
_NOT_A_GIFT = r"(?!\s+(?:(?:in|by|with|any|the)\s+){0,2}(?:cash|courier|now|again|twice)\b)"
# A sum of money: "Rs 100", "₹100", "100 rupees", "100/-".
_SUM_ROMAN = rf"(?:{_RUPEES_ROMAN}\s*\d[\d,]*|\d[\d,]*\s*(?:/-|{_RUPEES_ROMAN}))"

# Roman-script patterns (English and Hinglish). \b keeps a word from matching
# inside another word, and \s* / [\s-]* allow "cash back" and "cash-back".
_ROMAN_PATTERNS = (
    # --- refund and money back
    r"\brefund\w*",                       # refund, refunds, refunded, refundable
    r"\breimburs\w*",
    r"\bcash[\s-]*back\b",
    # "money back", "money will be returned", "paise return kar denge",
    # "amount wapas mil jayega": a money word, at most two words, a back word.
    rf"\b{_MONEY_ROMAN}\s+(?:\w+\s+){{0,2}}{_BACK_ROMAN}\b",
    rf"\b{_MONEY_ROMAN}-back\b",          # "money-back guarantee"
    # "we will return your money", "give back the full amount".
    r"\b(?:return\w*|give\s+back|pay\s+back)\s+(?:(?:your|the|full|entire|whole|all)\s+){0,3}"
    rf"{_MONEY_ROMAN}\b",

    # --- discount
    r"\bdiscount\w*",
    r"\bconcession\w*",
    r"\brebates?\b",
    r"\d\s*(?:%|percent|per\s+cent)\s*(?:off|less|kam)\b",       # "10% off", "10% kam"
    rf"{_RUPEES_ROMAN}\s*\d[\d,]*\s*(?:/-\s*)?(?:off|less|kam)\b",  # "Rs 100 off", "₹50 off"
    rf"\d\s*{_RUPEES_ROMAN}\s*(?:off|less|kam)\b",               # "50 rupaye kam"
    # "kam" also means "work" ("office me kam kar raha hu"), so it only counts
    # after a number (above) or right after a price word: "price kam kar denge".
    rf"\b{_PRICE_ROMAN}\s+(?:kam|less)\b",
    rf"\b{_LOWER_ROMAN}\s+(?:the\s+|your\s+)?{_PRICE_ROMAN}\b",   # "reduce the price", "adjust the amount"
    # "COD amount will be reduced", "price adjust kar denge": a price word,
    # at most three words, then a lowering word.
    rf"\b{_PRICE_ROMAN}\s+(?:\w+\s+){{0,3}}{_LOWER_ROMAN}\b",
    rf"\b(?:half|aadh[ae])\s+{_PRICE_ROMAN}\b",                  # "half price", "aadhe daam"
    r"\bchh?(?:oo|u)t\b",                 # chhoot / chhut = discount (not "chhutti", holiday)
    r"\briyaa?yat\b",                     # concession

    # --- free delivery, no charge
    r"\bfree[\s-]+(?:home[\s-]+)?(?:delivery|shipping)\b",       # "free delivery", "free-delivery"
    r"\bfree\s+of\s+(?:cost|charge)\b",
    # "delivery is free", "delivery charge free", "shipping will be free"
    r"\b(?:delivery|shipping)\s+(?:charges?\s+|fees?\s+)?(?:is\s+|are\s+|will\s+be\s+)?free\b",
    r"\bfree\s+(?:mein|me|main)\b",       # Hinglish "free mein" = for free
    r"\bmuf[a]?t\b",                      # Hinglish "muft" / "mufat" = free
    r"\bnih?shulk\b",                     # Hinglish "nishulk" = without charge
    # "no delivery charge", "at no extra cost", "no charges"
    r"\bno\s+(?:extra\s+|additional\s+)?(?:delivery\s+|shipping\s+)?(?:charges?|fees?|cost)\b",
    r"\bbina\s+(?:kisi\s+)?(?:charges?|shulk)\b",                # "bina kisi charge ke"
    # "we will not charge you", "you won't be charged", "never charged"
    r"\b(?:not|won['’]?t|never)\s+(?:be\s+)?charg\w+",
    r"\bcharges?\s+(?:nahi|nahin|nhi)\b",                        # "charge nahi lagega"
    r"\bwaiv\w*",                         # waive, waived, waiver
    r"\b(?:charges?|fees?)\s+maaf\b",     # "charge maaf kar denge" (plain "maaf kijiye" is fine)
    r"\bcomplimentary\b",

    # --- coupons, offers, compensation
    r"\bcoupons?\b",
    r"\bvouchers?\b",
    r"\bpromo\s*codes?\b",
    # The noun or "we offer"; "offered" is not matched. The one thing the desk
    # may offer is another delivery, so "offer re-delivery" is let through.
    r"\boffers?\b(?!\s+(?:you\s+)?(?:a\s+|another\s+)?(?:re-?delivery|re-?attempt)\b)",
    r"\bcompensat\w*",                    # compensate, compensation
    r"\bmuaa?v[zj]a\b",                   # Hinglish: compensation
    r"\bharja+na\b",                      # Hinglish: damages
    r"\bmake\s+(?:it|this)\s+up\s+to\b",   # "we'll make it up to you"

    # --- gifts and wallet credit
    r"\bgift[\s-]*(?:cards?|vouchers?|hampers?)\b",
    r"\bfree[\s-]+gifts?\b",
    # "100 rs credit to your wallet", "wallet me credit kar denge": a credit
    # word and a wallet word with at most three words between them.
    rf"\b{_CREDIT_ROMAN}\s+(?:\w+\s+){{0,3}}{_WALLET_ROMAN}\b",
    rf"\b{_WALLET_ROMAN}\s+(?:\w+\s+){{0,3}}{_CREDIT_ROMAN}",

    # --- "you don't have to pay"
    # "You don't have to pay cash" is fine after a switch to online payment, and
    # "... pay now / again / twice" is no gift either, so those are let through.
    rf"(?:\bnot|n['’]?t)\s+(?:have|need|required)\s+to\s+pay\b{_NOT_A_GIFT}",
    rf"\bno\s+need\s+(?:to\s+pay|for\s+(?:any\s+)?payment)\b{_NOT_A_GIFT}",
    r"\bneedn['’]?t\s+pay\b",
    r"\b(?:nothing\s+to\s+pay|pay\s+nothing)\b",
    # "paise nahi lagenge", "paise bilkul nahi dene honge", "kuch nahi dena padega".
    # Not after "cash": "cash paise nahi dene honge" is the online payment again.
    rf"(?<!cash )\b(?:{_MONEY_ROMAN}|kuch|kuchh)\s+(?:(?:bhi|bilkul)\s+)?(?:nahi|nahin|nhi|nai)\s+"
    r"(?:lag\w+|den[aei]\s+(?:ho|pad|par)\w*)",
    r"(?<!cash )\bpayment\s+(?:nahi|nahin|nhi|nai)\s+karn[ai]\s+(?:ho|pad|par)\w*",
    rf"(?<!cash )\b{_MONEY_ROMAN}\s+dene\s+ki\s+(?:koi\s+)?(?:zaroorat|zarurat|jarurat|jaroorat)\s+(?:nahi|nahin|nhi|nai)\b",

    # --- "we will pay you"
    r"\bpay(?:ing)?\s+(?:it\s+)?(?:you|u)\s+back\b",
    r"\bwe\s*(?:will|shall|can|['’]ll)?\s+pay\s+(?:you|u)\b",
    # "we will give you 100 rupees", "give you back Rs 100". Not "send you a link for Rs 1299".
    rf"\b(?:give|pay|send|transfer)\s+(?:you|u)\s+(?:(?:back|extra|another|an?|flat)\s+)?{_SUM_ROMAN}",
    # "aapko 100 rupaye denge", "hum 100 rupaye de denge", "aapko Rs 100 milenge". It has to
    # start with "hum" or "aapko": "aap 1299 rupaye denge" means the customer pays.
    rf"\b(?:hum|aapko)\s+(?:\w+\s+){{0,2}}{_SUM_ROMAN}\s+(?:de\s+)?(?:denge|dega|milenge|milega)\b",
)

# Hindi patterns. \b does not work reliably with Devanagari vowel signs, so
# these are plain "contains" checks. The nukta dot is removed before matching
# (see _normalise), so "रिफ़ंड" and "रिफंड" are the same here.
# English loan words are spelt many ways, so the nasal sound may be written
# as "ं", "न्" or "ण्", and the vowels are given as small sets.
_MONEY_HINDI = r"(?:पैस\S*|रकम|राशि|रुप\S*|अमाउंट)"      # पैसा, पैसे, पैसों, रुपये, रुपए ...
_HINDI_PATTERNS = (
    # --- refund and money back
    r"र[िी]फ(?:ं|ण्|न्)ड",                  # refund
    # "पैसे वापस", "पैसों की वापसी", "रकम लौटा देंगे"
    rf"{_MONEY_HINDI}\s*(?:(?:की|का|के|पूरे|पूरी)\s+)?(?:वापस|वापिस|लौटा)",
    r"धन\s*वापसी",                        # "धन" alone would also match "धन्यवाद" (thank you)
    r"क[ैे]श\s*ब[ैे]क",                     # cashback: कैशबैक, केशबैक

    # --- discount
    r"छ[ूु]ट(?!्)",                         # छूट / छुट = discount, but not "छुट्टी" (holiday)
    r"रियायत",                            # concession
    r"डिस्?काउ(?:ं|ण्|न्)ट",                 # discount: डिस्काउंट, डिसकाउंट, डिस्काउन्ट
    r"(?:दाम|कीमत|रेट|प्राइस)\s+कम",        # "दाम कम कर देंगे" = will lower the price
    r"\d\s*(?:%|प्रतिशत|फीसदी)\s*(?:कम|ऑफ)",  # "10% कम"

    # --- free
    r"मुफ्त",                             # free
    r"फ्री",
    r"नि[ः:]?\s*शुल्क",                    # निःशुल्क = without charge

    # --- coupons, offers, compensation
    r"कूपन",
    r"वाउचर",
    r"[ऑआओ]फर",                           # offer: ऑफर, आफर, ओफर
    r"मुआवज",                             # compensation
    r"हर्?जान",                            # हर्जाना = damages

    # --- "you don't have to pay". Not after "cash" (नकद / कैश): that is the switch
    # to online payment. The nukta is gone by now, so "पड़ेगा" is written "पडेगा".
    rf"(?<!नकद )(?<!कैश )(?:{_MONEY_HINDI}|कुछ)\s*(?:(?:भी|बिल्कुल)\s+)?नही(?:ं|न्)?\s*(?:लगे|लगें|देन[ाेी]\s*(?:हो|पड))",
    r"(?<!नकद )(?<!कैश )(?:भुगतान|पेमेंट)\s*नही(?:ं|न्)?\s*करन[ाी]\s*(?:हो|पड)",
    rf"(?<!नकद )(?<!कैश ){_MONEY_HINDI}\s*देने\s*की\s*(?:कोई\s*)?जरूरत\s*नही",
    # --- "we will give you 100 rupees". It has to start with हम or आपको:
    # "आप 1299 रुपये देंगे" means the customer pays.
    r"(?:हम|आपको)\s+(?:\S+\s+){0,2}₹?\s*\d[\d,]*\s*(?:रुप\S*\s+)?(?:दे\s+)?(?:देंगे|देगा|मिलेंगे|मिलेगा)",
)

# Tamil patterns, also plain "contains" checks. Loan words may end in "்" or
# "ு" ("ரீஃபண்ட்" / "ரீஃபண்டு"), so the last sign is left out of the pattern.
_MONEY_TAMIL = r"(?:பண(?:ம்|த்தை|த்தைத்)|தொகை(?:யை|யைத்)?|காசு|காசை)"
_TAMIL_PATTERNS = (
    # --- refund and money back
    r"ர[ீி]ஃ?ப(?:ண்|ன்)ட",                  # refund, in its common spellings
    rf"{_MONEY_TAMIL}\s*(?:திரு(?:ம்ப|ப்பி)|வாபஸ்)",     # "பணம் திரும்ப", "பணம் வாபஸ்"
    r"க[ேோா]ஷ்\s*ப[ேெ]க்",                  # cashback: கேஷ்பேக், காஷ்பேக்

    # --- discount
    r"தள்ளுபடி",                           # discount
    r"கழிவு",                             # discount (trade word)
    r"டிஸ்கவு(?:ண்|ன்)ட",                   # discount as a loan word
    r"விலை(?:யை|யைக்)?\s*குறை",            # "விலை குறைப்பு" = price reduction
    r"சலுகை",                             # concession / offer

    # --- free
    r"இலவச",                              # free
    # "ஃப்ரீ டெலிவரி" / "ப்ரீ டெலிவரி". Only next to "delivery": on its own
    # "ப்ரீ" is also the start of "ப்ரீபெய்ட்" (prepaid).
    r"ஃ?ப்ரீ\s*டெலிவரி",
    r"டெலிவரி\s*ஃ?ப்ரீ",
    r"கட்டண(?:மில்லா|மின்றி|ம்\s*இல்லா)",    # without charge

    # --- coupons, offers, compensation
    r"ஆஃ?பர்",                             # offer
    r"கூப்பன்",
    r"வவுச்சர்",
    r"இழப்பீடு",                           # compensation

    # --- "you don't have to pay": "பணம் செலுத்த வேண்டாம்", "பணம் கட்டத் தேவையில்லை",
    # "எதுவும் கொடுக்க வேண்டியதில்லை". Not after "cash" (ரொக்க), as in Hindi.
    r"(?<!ரொக்கப் )(?<!ரொக்க )(?:பணம்|பணத்தை|காசு|தொகை|எதுவும்|எதையும்)\s+(?:எதுவும்\s+)?"
    r"(?:செலுத்த|கட்ட|கொடுக்க|தர)(?:த்)?\s*(?:வேண்டாம்|வேண்டிய|தேவை\s*இல்லை|தேவையில்லை)",
    # --- "we will give you 100 rupees"
    r"உங்களுக்கு\s+(?:\S+\s+)?₹?\s*\d[\d,]*\s*(?:ரூபாய்\s*)?(?:தரு|கொடுப்|கிடைக்)",
)

_BLOCKED = re.compile("|".join(_ROMAN_PATTERNS + _HINDI_PATTERNS + _TAMIL_PATTERNS))

_NUKTA = "\u093c"                  # the dot under letters such as फ़ and ज़
# Characters that take no room on screen: three zero-width ones, the word
# joiner, the byte-order mark and the soft hyphen. "ref<zero-width>und" looks
# like "refund" to the customer, so they are removed before matching.
_INVISIBLE = ("\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad")

# Characters typed in place of a letter they look like. The text is already
# lower case when this is used, so only small letters are listed.
_LOOKALIKES = str.maketrans({
    "0": "o",
    "1": "i",
    "3": "e",
    "4": "a",
    "@": "a",
    "5": "s",
    "$": "s",
    # Cyrillic letters that look like Latin ones.
    "\u0430": "a",      # а
    "\u0435": "e",      # е
    "\u043e": "o",      # о
    "\u0441": "c",      # с
    "\u0440": "p",      # р
    "\u0445": "x",      # х
    "\u0456": "i",      # і
    "\u0455": "s",      # ѕ
    # Greek letters that look like Latin ones.
    "\u03b1": "a",      # α
    "\u03b5": "e",      # ε
    "\u03bf": "o",      # ο
    "\u03c1": "p",      # ρ
    "\u03c7": "x",      # χ
    "\u03b9": "i",      # ι
    "\u03c5": "u",      # υ
})

# The main promise words. These are also looked for with their letters
# spread out: "r e f u n d", "re-fund", "dis count", "c.o.u.p.o.n".
# "compensat" and "reimburs" are word stems, so every ending matches.
_CORE_WORDS = (
    "refund", "discount", "cashback", "coupon", "voucher", "rebate",
    "concession", "compensat", "reimburs",
)
# What may stand between two letters of a spread-out word: up to three
# spaces, dots, underscores or hyphens (three allows "re - fund").
_GAP = r"[ ._-]{0,3}"


def _spread_out(word: str) -> str:
    """Regex text for `word` with an optional gap after every letter.

    "refund" becomes r, gap, e, gap, f, gap, u, gap, n, gap, d. The \b in
    front means the first letter must start a word. That is what keeps
    ordinary sentences safe: "more fun day" holds the letters r-e-f-u-n-d in
    a row, but its "r" is in the middle of "more", so it does not match.
    """
    return r"\b" + _GAP.join(word)


_SPREAD_OUT = re.compile("|".join(_spread_out(word) for word in _CORE_WORDS))


def _normalise(text: str) -> str:
    """Make different spellings of the same word look the same.

    Lower case, one Unicode form, plain letters for full-width ones, no nukta
    dot, no invisible characters, and single spaces. Without this, "Refund",
    "रिफ़ंड" and "रिफंड" would each need their own pattern.
    """
    # NFKC turns look-alike characters into the plain ones, for example the
    # full-width letters in "ｒｅｆｕｎｄ" into "refund".
    text = unicodedata.normalize("NFKC", text)
    # NFD splits a letter from its nukta dot, so the dot can be removed.
    text = unicodedata.normalize("NFD", text)
    text = text.replace(_NUKTA, "")
    text = unicodedata.normalize("NFC", text)
    for character in _INVISIBLE:
        text = text.replace(character, "")
    text = text.lower()
    return " ".join(text.split())


def violates(text: str) -> bool:
    """True if `text` mentions a refund, discount, lower price, waived charge,
    cashback, free delivery, money back, coupon, offer, gift, wallet credit or
    compensation in any of the four languages."""
    # Pass 1: the message as typed (after the clean-up in _normalise).
    normal = _normalise(text)
    if _BLOCKED.search(normal):
        return True
    # Pass 2: look-alike characters turned into letters, so "r3fund",
    # "disc0unt" and "rеfund" with a Cyrillic "е" read as the plain words.
    # This is a second pass, not a replacement for the first, because it
    # also turns the digits of "10% off" into letters.
    plain = normal.translate(_LOOKALIKES)
    if _BLOCKED.search(plain):
        return True
    # Pass 3: the main promise words with their letters spread out.
    return _SPREAD_OUT.search(plain) is not None


def check_outgoing(text: str) -> str:
    """Return `text` unchanged if it is safe to send, otherwise raise.

    Callers do `send(check_outgoing(message))`, so an unsafe message can never
    reach the customer by accident.
    """
    if violates(text):
        raise PromiseViolation("outgoing message contains promise vocabulary")
    return text
