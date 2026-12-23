"""Hide personal details before text goes to an LLM, a log or the ops console.

Legal rule from the client: no customer phone numbers or addresses in
third-party AI logs. So before a customer message is sent to the LLM we swap
every personal detail for a placeholder such as [PHONE] or [PINCODE_1], and
keep a private map of placeholder -> real value. When the LLM's answer comes
back, unmask() puts the real values in again.

We would rather mask too much than too little: any long number is hidden, even
if it turns out to be a mistyped pincode and not personal at all.
"""
import re

# \d in Python already matches Devanagari (०-९) and Tamil (௦-௯) digits as well
# as 0-9, so the number patterns below work in all four languages.
# Indian mobile numbers start with 6, 7, 8 or 9 (in any of the three scripts).
_FIRST_MOBILE_DIGIT = "[6-9६-९௬-௯]"

# A mobile number: optional +91 / 91 / 0 in front, then 10 digits which may be
# split by single spaces or dashes ("98765 43210", "98765-43210").
_PHONE = re.compile(
    r"(?<!\d)"                          # not in the middle of a longer number
    r"(?:\+?91[ -]?|0)?"                # optional country code or leading 0
    + _FIRST_MOBILE_DIGIT +
    r"(?:[ -]?\d){9}"                   # nine more digits
    r"(?!\d)"
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SIX_DIGITS = re.compile(r"(?<!\d)\d{6}(?!\d)")       # a pincode
_LONG_NUMBER = re.compile(r"(?<!\d)\d{5,}(?!\d)")     # any other number of 5+ digits

# A placeholder we have already put into the text. Later steps must not look
# inside these (otherwise a customer called "Phone" would break "[PHONE]").
_PLACEHOLDER = re.compile(r"(\[[A-Z]+(?:_\d+)?\])")

# Characters that count as "part of a word" in our four languages. Used so a
# known name like "रवि" is not masked inside the longer word "रविवार" (Sunday).
_WORD_CHARS = r"\w\u0900-\u097F\u0B80-\u0BFF"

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


def mask_text(text: str, known: dict | None = None) -> tuple[str, dict]:
    """Replace personal details in `text` with placeholders.

    `known` holds what we already know about this customer from the TMS:
    {"name": ..., "phone": ..., "line1": ..., "landmark": ..., "pincode": ...}.
    Returns the masked text and the map placeholder -> real value.
    """
    masker = _Masker()

    # 1. The values we know from the TMS.
    for label, value in _known_values(known):
        text = masker.replace(_whole_value_pattern(value), label, text)

    # 2. Anything that looks personal, even if we did not know it beforehand.
    #    Order matters: a phone number must be taken before its digits could
    #    be mistaken for a pincode.
    text = masker.replace(_EMAIL, "EMAIL", text)
    text = masker.replace(_PHONE, "PHONE", text)
    text = masker.replace(_SIX_DIGITS, "PINCODE", text)
    # Mistyped pincodes (5 or 7 digits) and mistyped phone numbers.
    text = masker.replace(_LONG_NUMBER, "NUMBER", text)

    return text, masker.mapping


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
