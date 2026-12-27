"""Work out which language a customer message is written in.

Returns one of "en", "hinglish" (Hindi typed in Roman letters), "hi" (Hindi in
Devanagari script) or "ta" (Tamil script). No LLM: the script tells us Hindi
and Tamil directly, and a word list separates Hinglish from English.
"""
import re

DEFAULT_LANGUAGE = "en"
LANGUAGES = ("en", "hinglish", "hi", "ta")

# Unicode blocks of the two Indian scripts we support.
DEVANAGARI_CHARS = re.compile(r"[\u0900-\u097F]")
TAMIL_CHARS = re.compile(r"[\u0B80-\u0BFF]")

# Roman words, lower case. Apostrophes are kept so that "don't" is one word.
ROMAN_WORD = re.compile(r"[a-z']+")

# Words that only a Hindi speaker typing in Roman letters would use.
# Words that are also English ("do", "to", "the", "main", "me", "is", "par",
# "hi", "use", "ab", "bus") are left out on purpose.
HINGLISH_WORDS = frozenset("""
    hai hain hoon hun hu ho hoga hogi honge hua hui tha thi nahi nahin nhi nai
    haan han hanji haanji ji theek thik sahi galat bilkul accha acha achha
    kya kyun kyu kyon kaise kaisa kab kahan kaun kitna kitne kaunsa
    mera meri mere mujhe mujhko maine hum humko hamara tum tumhara tumne aap aapka aapko
    yeh ye woh wo yahan wahan iska uska isko usko
    ka ki ke ko se mein pe pr aur ya lekin magar toh bhi sirf bas
    kar karo karna karta karti karte kardo kiya kijiye karunga karungi karenge
    de dena dedo dijiye lo lena lelo lunga lungi lijiye
    bhej bhejo bhejna bhejdo bhejiye aa aao aana aaja aajao aaiye lao laiye
    ja jao jana gaya gayi raha rahi rahe rahunga sakta sakti sakte
    chahiye chaiye chahie wapas vapas dobara dubara phir fir abhi baad pehle
    kal kl parso parson aaj aj subah subha savere shaam sham dopahar dopeher raat din
    ghar makan gali paas samne saamne peeche pata
    paisa paise rupaye rupay bhaiya bhai bhaiyya sir madam
    band karo mat bekaar bekar pagal dimaag khao baar batao jeeta ek
    kuch kuchh koi sab bahut zyada thoda jaldi der
    milega mila aaya aayega ayega aayi hoti hota
""".split())

# Common English function words. Content words such as "address", "pincode",
# "phone" or "sorry" are left out because Hinglish speakers use them too.
ENGLISH_WORDS = frozenset("""
    i i'm i'll you your we they he she it it's my our this that these those
    am are was were be been will would can could should did does don't didn't
    not no yes and or but if because so then when what which who why how where
    a an of in on at for from with by as about into after before
    please thanks thank want wanted need have has had get got give send
    come coming deliver tomorrow today morning afternoon evening night
    never ordered cancel return correct wrong instead anymore now
    people time there here any some all very
""".split())

# Short answers that people type in the same Roman letters whatever language
# they are chatting in. Our Hinglish read-back even asks for the word "YES".
# A message made only of these says nothing about the language, so the
# conversation keeps the language it already has.
NEUTRAL_ANSWERS = frozenset("""
    yes yeah yep yup ya no nope ok okay okk k kk y n sure done fine
    please pls sir madam thanks thank you
""".split())


def detect(text: str, hint: str | None = None) -> str:
    """Return the language of `text`.

    `hint` is the language we used last time (or the TMS preferred_language).
    It is only used when the text itself gives no signal, for example "STOP",
    "ok", "YES", an emoji or a bare pincode.
    """
    text = text or ""

    # 1. Script. Any Devanagari or Tamil letters decide it, even when the
    #    message also has an address in Roman letters.
    devanagari_count = len(DEVANAGARI_CHARS.findall(text))
    tamil_count = len(TAMIL_CHARS.findall(text))
    if devanagari_count or tamil_count:
        return "ta" if tamil_count > devanagari_count else "hi"

    # 2. Roman letters: count the words that give each language away.
    words = ROMAN_WORD.findall(text.lower())

    # "YES" after a Hinglish or Hindi read-back must not switch the chat to
    # English: a message of neutral answer words only keeps the current language.
    only_neutral_answers = bool(words) and all(word in NEUTRAL_ANSWERS for word in words)
    if only_neutral_answers and hint in LANGUAGES:
        return hint

    hinglish_count = sum(1 for word in words if word in HINGLISH_WORDS)
    english_count = sum(1 for word in words if word in ENGLISH_WORDS)

    # Two Hindi words are enough even inside a mostly English sentence:
    # "I was not home, kal bhej do" should get a Hinglish reply.
    if hinglish_count >= 2:
        return "hinglish"
    if hinglish_count == 1 and hinglish_count >= english_count:
        return "hinglish"
    if english_count > 0:
        return "en"
    if hinglish_count > 0:
        return "hinglish"

    # 3. No usable signal: fall back to the hint.
    if hint in LANGUAGES:
        return hint
    return DEFAULT_LANGUAGE
