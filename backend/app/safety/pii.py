"""Hide personal details before text goes to an LLM, a log or the ops console.

Legal rule from the client: no customer phone numbers or addresses in
third-party AI logs. So before a customer message is sent to the LLM we swap
every personal detail for a placeholder such as [PHONE] or [PINCODE_1], and
keep a private map of placeholder -> real value. When the LLM's answer comes
back, unmask() puts the real values in again.

We would rather mask too much than too little: any long number is hidden, even
if it turns out to be a mistyped pincode and not personal at all.

Masking cannot find a name it has never seen. still_looks_personal() is the
second line of defence: it tells the LLM module when masked text should not be
sent at all.
"""
import re

# \d in Python already matches Devanagari (०-९) and Tamil (௦-௯) digits as well
# as 0-9, so the number patterns below work in all four languages.
# Indian mobile numbers start with 6, 7, 8 or 9 (in any of the three scripts).
_FIRST_MOBILE_DIGIT = "[6-9६-९௬-௯]"

# A mobile number: optional +91 / 0091 / 91 / 0 in front, then 10 digits which
# may be split by single spaces, dashes or dots ("98765 43210", "987.654.3210").
_PHONE = re.compile(
    r"(?<!\d)"                          # not in the middle of a longer number
    r"(?:(?:\+|00)?91[ .-]?|0)?"        # optional country code or leading 0
    + _FIRST_MOBILE_DIGIT +
    r"(?:[ .-]?\d){9}"                  # nine more digits
    r"(?!\d)"
)
# Three groups of four digits, which is how an Aadhaar number is written
# ("1234 5678 9012"). Taken before the phone pattern, which could otherwise
# hide ten of the twelve digits and leave two behind.
_FOUR_FOUR_FOUR = re.compile(r"(?<!\d)\d{4}[ .-]\d{4}[ .-]\d{4}(?!\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SIX_DIGITS = re.compile(r"(?<!\d)\d{6}(?!\d)")       # a pincode
_LONG_NUMBER = re.compile(r"(?<!\d)\d{5,}(?!\d)")     # any other number of 5+ digits

# A placeholder we have already put into the text. Later steps must not look
# inside these (otherwise a customer called "Phone" would break "[PHONE]").
_PLACEHOLDER = re.compile(r"(\[[A-Z]+(?:_\d+)?\])")

# Characters that count as "part of a word" in our four languages. Used so a
# known name like "रवि" is not masked inside the longer word "रविवार" (Sunday).
_WORD_CHARS = r"\w\u0900-\u097F\u0B80-\u0BFF"

# The same idea for names, but "_" is left out: in "ravi_kumar" the underscore
# joins two name words, it does not make one longer word.
_NAME_CHARS = r"A-Za-z0-9\u0900-\u097F\u0B80-\u0BFF"

# A title in front of a name: "Mrs Sharma", "Shri Verma", "श्री वर्मा",
# "திரு முருகன்". The title and the word after it are hidden together as one
# [NAME]. The longer title comes first so that "திருமதி" is tried before
# "திரு". "Miss" is left out: "miss call de dena" is far more common.
_TITLES = (
    "mr", "mrs", "ms", "dr", "shri", "shree", "sri", "smt", "shrimati",
    "श्रीमती", "श्री", "डॉ", "डॉक्टर",
    "திருமதி", "திரு",
)
_TITLE_AND_NAME = re.compile(
    rf"(?<![{_NAME_CHARS}])"
    r"(?:" + "|".join(_TITLES) + r")"
    r"\.?\s+"                           # "Mr Rao" or "Mr. Rao"
    rf"[{_NAME_CHARS}]+",                # the name: one word
    re.IGNORECASE,
)

# Which placeholder each known value gets.
_LABELS = {
    "name": "NAME",
    "phone": "PHONE",
    "line1": "ADDRESS",
    "address": "ADDRESS",
    "landmark": "LANDMARK",
    "pincode": "PINCODE",
}
# These labels always carry a number ([PINCODE_1]); the others only from the
# second different value onwards ([PHONE], then [PHONE_2]).
_ALWAYS_NUMBERED = ("PINCODE", "NUMBER")


class _Masker:
    """Hands out placeholders and remembers which real value each one hides."""

    def __init__(self):
        self.mapping = {}     # "[PHONE]" -> "9167021521"
        self._given = {}      # ("PHONE", "9167021521") -> "[PHONE]"
        self._counts = {}     # "PHONE" -> how many different values so far

    def placeholder_for(self, label: str, value: str) -> str:
        """The same value always gets the same placeholder; a new value gets a new one."""
        if (label, value) in self._given:
            return self._given[(label, value)]

        count = self._counts.get(label, 0) + 1
        self._counts[label] = count
        if count == 1 and label not in _ALWAYS_NUMBERED:
            placeholder = f"[{label}]"
        else:
            placeholder = f"[{label}_{count}]"

        self._given[(label, value)] = placeholder
        self.mapping[placeholder] = value
        return placeholder

    def replace(self, pattern: re.Pattern, label: str, text: str) -> str:
        """Replace every match of `pattern` in `text`, skipping existing placeholders."""
        def swap(match: re.Match) -> str:
            # We store the text exactly as the customer wrote it, so that
            # unmask() gives back the original message character for character.
            return self.placeholder_for(label, match.group(0))

        # re.split with a capturing group keeps the placeholders in the list,
        # at the odd positions. Only the even positions are ordinary text.
        pieces = _PLACEHOLDER.split(text)
        for index in range(0, len(pieces), 2):
            pieces[index] = pattern.sub(swap, pieces[index])
        return "".join(pieces)


def _known_values(known: dict | None) -> list[tuple[str, str]]:
    """Turn the `known` dict into (label, value) pairs, longest value first.

    Longest first, so a full address is replaced before a shorter value that
    happens to sit inside it. Each word of the name is added too, because a
    customer called "Ravi Kumar" usually signs off as just "Ravi".
    """
    pairs = []
    for key, value in (known or {}).items():
        value = str(value).strip() if value is not None else ""
        if not value:
            continue
        label = _LABELS.get(key, "PII")
        pairs.append((label, value))
        if key == "name":
            for word in value.split():
                # Very short words ("K", "Md") would match all over the text.
                if len(word) >= 3 and word != value:
                    pairs.append((label, word))
    pairs.sort(key=lambda pair: len(pair[1]), reverse=True)
    return pairs


def _whole_value_pattern(value: str) -> re.Pattern:
    """A case-insensitive pattern for `value` that does not match inside a longer word."""
    return re.compile(
        rf"(?<![{_WORD_CHARS}])" + re.escape(value) + rf"(?![{_WORD_CHARS}])",
        re.IGNORECASE,
    )


def _name_pattern(name: str) -> re.Pattern:
    """A pattern for a known name that ignores case and how its words are joined.

    "Ravi Kumar" is also found as "RAVI KUMAR", "ravikumar", "ravi_kumar" and
    "Ravi.Kumar". As with other known values it is not matched inside a longer
    word, so the name "Ravi" leaves "Ravindra" alone.
    """
    words = [re.escape(word) for word in name.split()]
    return re.compile(
        rf"(?<![{_NAME_CHARS}])" + r"[\s._-]*".join(words) + rf"(?![{_NAME_CHARS}])",
        re.IGNORECASE,
    )


def mask_text(text: str, known: dict | None = None) -> tuple[str, dict]:
    """Replace personal details in `text` with placeholders.

    `known` holds what we already know about this customer from the TMS:
    {"name": ..., "phone": ..., "line1": ..., "landmark": ..., "pincode": ...}.
    Returns the masked text and the map placeholder -> real value.
    """
    masker = _Masker()

    # 1. The values we know from the TMS.
    for label, value in _known_values(known):
        if label == "NAME":
            pattern = _name_pattern(value)
        else:
            pattern = _whole_value_pattern(value)
        text = masker.replace(pattern, label, text)

    # 2. Anything that looks personal, even if we did not know it beforehand.
    #    Order matters: a phone number must be taken before its digits could
    #    be mistaken for a pincode.
    text = masker.replace(_TITLE_AND_NAME, "NAME", text)
    text = masker.replace(_EMAIL, "EMAIL", text)
    text = masker.replace(_FOUR_FOUR_FOUR, "NUMBER", text)
    text = masker.replace(_PHONE, "PHONE", text)
    text = masker.replace(_SIX_DIGITS, "PINCODE", text)
    # Mistyped pincodes (5 or 7 digits) and mistyped phone numbers.
    text = masker.replace(_LONG_NUMBER, "NUMBER", text)

    return text, masker.mapping


# ---------------------------------------------------------------------------
# Last gate before an LLM call
# ---------------------------------------------------------------------------
# mask_text() can only hide what it knows (the values from the TMS) or what has
# a clear shape (phones, emails, long numbers, a title with a name). A name it
# has never seen, such as "meri beti Priya Sharma le legi", has no shape. So
# after masking we look for three hints that personal data is still there. If
# any is found, the text is not sent to the LLM at all. Not asking the LLM is
# always safe: the customer just gets a clarifying question.

# Hint 1: a number of 3 or more digits (a house number, part of an ID, an amount).
_DIGIT_RUN = re.compile(r"\d{3,}")

# Hint 2: a word that is usually followed by a person's name. These are
# titles, family words and "name" itself, in each of the four languages.
_NAME_HINTS_EN = (
    "mr", "mrs", "ms", "dr", "wife", "husband", "brother", "sister", "son",
    "daughter", "father", "mother", "dad", "mom", "mum", "uncle", "aunt", "aunty",
    "auntie", "friend", "neighbour", "neighbor", "name", "named",
)
_NAME_HINTS_HINGLISH = (
    "shri", "shree", "sri", "smt", "shrimati", "bhai", "bhaiya", "bhaiyya", "behen",
    "behan", "didi", "beti", "beta", "papa", "mummy", "mammi", "maa", "pitaji",
    "mataji", "pati", "patni", "biwi", "chacha", "chachi", "mama", "mami", "dost",
    "padosi", "naam",
)
_NAME_HINTS_HI = (
    "श्री", "श्रीमती", "भाई", "भैया", "बहन", "दीदी", "बेटी", "बेटा", "पापा", "मम्मी",
    "माँ", "मां", "पिताजी", "पति", "पत्नी", "चाचा", "मामा", "दोस्त", "पड़ोसी", "नाम",
)
_NAME_HINTS_TA = (
    "திரு", "திருமதி", "அண்ணா", "அண்ணன்", "தம்பி", "அக்கா", "தங்கை", "மகன்", "மகள்",
    "அப்பா", "அம்மா", "கணவர்", "மனைவி", "நண்பர்", "பெயர்",
)
# English, Hinglish and Hindi hints must be whole words ("son" is not a hint
# inside "sona"). Tamil joins endings to a word ("அம்மாவிடம்" = to mother), so
# a Tamil hint only has to be the start of a word.
_WHOLE_WORD_HINTS = "|".join(_NAME_HINTS_EN + _NAME_HINTS_HINGLISH + _NAME_HINTS_HI)
_WORD_START_HINTS = "|".join(_NAME_HINTS_TA)
_NAME_HINT_THEN_WORD = re.compile(
    rf"(?<![{_NAME_CHARS}])"                             # start of a word
    rf"(?:(?:{_WHOLE_WORD_HINTS})(?![{_NAME_CHARS}])"    # the hint, as a whole word
    rf"|(?:{_WORD_START_HINTS})[\u0B80-\u0BFF]*)"        # or a Tamil hint with any ending
    rf"[^{_NAME_CHARS}]+[{_NAME_CHARS}]",                # a gap, then another word
    re.IGNORECASE,
)

_SENTENCE_ENDS = (".", "!", "?", "।")
_EDGE_PUNCTUATION = ".,;:!?।\"'()"


def _has_two_capitalised_words_in_a_row(text: str) -> bool:
    """Hint 3: "Priya Sharma" in the middle of a sentence looks like a full name.

    The first word of a sentence is skipped, because it has a capital letter
    whatever it is ("Please Call me" is not a name, "call Priya Sharma" is).
    Hindi and Tamil have no capital letters, so this hint only helps with
    Roman script.
    """
    previous_looks_like_a_name = False
    at_sentence_start = True
    for word in text.split():
        bare = word.strip(_EDGE_PUNCTUATION)
        capitalised = len(bare) >= 2 and bare.isalpha() and bare[0].isupper()
        if capitalised and previous_looks_like_a_name:
            return True
        previous_looks_like_a_name = capitalised and not at_sentence_start
        at_sentence_start = word.endswith(_SENTENCE_ENDS)
    return False


def still_looks_personal(masked_text: str) -> bool:
    """True if text that has already been masked may still hold personal data.

    Used as the last gate before an LLM call (see agent/llm.py). It leans
    towards True on purpose: a wrong True costs one clarifying question, a
    wrong False sends somebody's name or number to a third party.
    """
    # Placeholders are safe, and their own digits ("[PINCODE_1]") must not count.
    text = _PLACEHOLDER.sub(" ", masked_text)
    if _DIGIT_RUN.search(text):
        return True
    if _NAME_HINT_THEN_WORD.search(text):
        return True
    return _has_two_capitalised_words_in_a_row(text)


def unmask(text: str, mapping: dict) -> str:
    """Put the real values back in place of the placeholders."""
    def real_value(match: re.Match) -> str:
        placeholder = match.group(0)
        # A placeholder we never issued is left as it is.
        return mapping.get(placeholder, placeholder)

    return _PLACEHOLDER.sub(real_value, text)


def mask_phone(phone: str) -> str:
    """Show only the last four digits: "9167021521" -> "******1521".

    The ops console uses this so an agent can recognise a number without the
    full number sitting on screen.
    """
    digits = "".join(character for character in str(phone or "") if character.isdigit())
    if len(digits) <= 4:
        return "*" * len(digits)
    return "*" * (len(digits) - 4) + digits[-4:]


# Keys in a timeline detail dict whose values are personal, and what each is
# replaced with. A phone keeps its last four digits (see mask_phone).
_DETAIL_MASKS = {
    "name": "[NAME]",
    "customer": "[CUSTOMER]",
    "phone": "[PHONE]",
    "line1": "[ADDRESS]",
    "address": "[ADDRESS]",
    "landmark": "[LANDMARK]",
    "pincode": "[PINCODE]",
}


def _safe_value(key, value, replacement):
    """Mask one value from a detail dict.

    `replacement` is None while we are outside any personal key. Once we are
    under one (say "address"), everything below it is masked, and dicts and
    lists keep their shape so the console still shows which fields were there.
    """
    if isinstance(value, dict):
        return {
            inner_key: _safe_value(inner_key, inner, _DETAIL_MASKS.get(inner_key, replacement))
            for inner_key, inner in value.items()
        }
    if isinstance(value, list):
        return [_safe_value(key, item, replacement) for item in value]
    if replacement is None or value is None:
        return value
    if key == "phone":
        return mask_phone(value)
    return replacement


def safe_detail(detail: dict) -> dict:
    """Return a copy of a timeline detail dict with personal values masked.

    Masks the values under the keys name, phone, line1, landmark, address,
    pincode and customer, at any depth. The original dict is not changed.
    """
    return _safe_value(None, detail, None)
