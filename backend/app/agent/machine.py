"""Conversation state machine.

This is the only place that decides what the agent says and what gets written
to the TMS. The order for every customer message is fixed:

1. Detect the language (limited to the languages the brand allows).
2. STOP check. Nothing below can prevent an opt-out.
3. rules.py parses the text. Only if it cannot decide, the LLM fallback is tried.
4. This module validates the result, moves the state and picks reply templates.
5. A write to the TMS happens only after the customer says yes (except opt-out).
   Whether a message is that yes is decided by code alone (see `_is_yes`),
   never by the LLM.

States: opened -> collecting -> awaiting_confirmation -> writing -> closed,
plus handed_to_ops and opted_out.

A shipment (one AWB under one TMS key) has at most one open conversation.
Starting again closes the open one with the outcome "superseded".

`conversation.pending` holds what we have collected so far, for example
{"intent": "reattempt", "date": "2026-12-24", "slot": "morning"}.

Each brand can have a row in `brand_config` (see BrandSettings below).
"""
import asyncio
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from weakref import WeakValueDictionary

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import config
from app.agent import dates, language, llm, rules, templates
from app.agent.outcome import Parsed
from app.models import BrandConfig, Conversation, Message, Shipment, TimelineEvent, utcnow
from app.safety import guard
from app.tms.client import TMSClient, TMSError, TMSUnavailable
from app.tms.writeback import execute_write

log = logging.getLogger(__name__)

KNOWN_REASONS = ("CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED",
                 "CUSTOMER_REFUSED", "COD_NOT_READY")
OPENING_LANGUAGES = ("en", "hi", "ta")      # the TMS never sends "hinglish"
MAX_UNCLEAR_IN_A_ROW = 3                    # after this many, a human takes over
RESCUED_OUTCOMES = ("reattempt", "address_update", "prepaid")
ACTIONS = ("reattempt", "address_update", "prepaid", "rto")    # what a brand can switch on or off
# Every state except "closed" and "opted_out": the conversation is still live.
OPEN_STATES = ("opened", "collecting", "awaiting_confirmation", "writing", "handed_to_ops")
SUPERSEDED = "superseded"                   # outcome of a conversation that a newer one replaced

# Words customers put in front of a landmark; we store the landmark without them.
LANDMARK_PREFIX = re.compile(r"^\s*(near( to)?|opp(osite)?\.?|behind|beside|next to)\s+", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Per-brand settings (requirement G2)
# ---------------------------------------------------------------------------

@dataclass
class BrandSettings:
    """One brand's row from `brand_config`. These defaults apply to a brand with no row."""
    tone: str = "friendly"
    allowed_actions: tuple = ACTIONS
    languages: tuple = templates.LANGUAGES


async def load_brand_settings(session: AsyncSession, brand: str | None) -> BrandSettings:
    """Read the brand's settings (one query). Values we do not know are ignored."""
    row = await session.get(BrandConfig, brand) if brand else None
    if row is None:
        return BrandSettings()
    languages = tuple(lang for lang in (row.languages or []) if lang in templates.LANGUAGES)
    return BrandSettings(
        tone=row.tone or "friendly",
        # An empty list would switch every fix off, so it means "nothing chosen": all of them.
        # (The console refuses to save one; this covers a row stored before that.)
        allowed_actions=tuple(action for action in (row.allowed_actions or []) if action in ACTIONS) or ACTIONS,
        # A row with no usable language would leave us unable to speak at all.
        languages=languages or templates.LANGUAGES,
    )


def _brand_language(wanted: str, settings: BrandSettings) -> str:
    """The language to reply in: the customer's, or the brand's first one if theirs is not allowed."""
    return wanted if wanted in settings.languages else settings.languages[0]


# ---------------------------------------------------------------------------
# Starting a conversation
# ---------------------------------------------------------------------------

async def start_conversation(session: AsyncSession, ndr: dict, tms_api_key: str) -> tuple[Conversation, list[Message]]:
    """Store the NDR event, open a conversation and send the opening message.

    Always returns a new conversation. If this shipment (the same AWB under the
    same TMS key) still has an open one, that one is closed as superseded.
    """
    still_open = await _open_conversations(session, ndr["awb"], tms_api_key)

    # The shipment row is keyed by the AWB alone, so it is overwritten with the
    # event just read: the new conversation acts on today's reason code, customer
    # and address, also when the row was first stored under another TMS key.
    shipment = await session.get(Shipment, ndr["awb"])
    if shipment is None:
        shipment = Shipment(awb=ndr["awb"], reason_code=ndr["reason_code"], tms_api_key=tms_api_key)
        session.add(shipment)
    customer = ndr.get("customer") or {}
    address = ndr.get("address") or {}
    shipment.ndr_id = ndr.get("ndr_id")
    shipment.brand = ndr.get("brand")
    shipment.reason_code = ndr["reason_code"]
    shipment.payment_mode = ndr.get("payment_mode")
    shipment.cod_amount = ndr.get("cod_amount")
    shipment.customer_name = customer.get("name")
    shipment.customer_phone = customer.get("phone")
    shipment.address_line1 = address.get("line1")
    shipment.landmark = address.get("landmark")
    shipment.city = address.get("city")
    shipment.pincode = address.get("pincode")
    shipment.language_hint = customer.get("preferred_language")
    shipment.attempted_at = _parse_time(ndr.get("attempted_at"))
    shipment.tms_api_key = tms_api_key
    await session.flush()       # the shipment row must exist before the conversation points at it

    settings = await load_brand_settings(session, shipment.brand)
    hint = shipment.language_hint
    conversation = Conversation(
        awb=shipment.awb,
        state="opened",
        language=_brand_language(hint if hint in OPENING_LANGUAGES else "en", settings),
        tms_api_key=tms_api_key,
        pending={},
    )
    session.add(conversation)
    await session.flush()       # gives the conversation its id

    for old in still_open:
        _supersede(session, old, replaced_by=conversation.id)

    _event(session, shipment.awb, "ndr_received", {"reason_code": shipment.reason_code, "conversation_id": conversation.id})
    reason = shipment.reason_code if shipment.reason_code in KNOWN_REASONS else "CUSTOMER_NOT_REACHABLE"
    opening = _say(session, conversation, f"opening_{reason}", **_customer_values(shipment, settings))
    await session.commit()
    return conversation, [opening]


def _parse_time(value) -> datetime | None:
    """"2026-12-19T17:52:16.742Z" -> datetime. Missing or malformed -> None:
    a bad time must not stop us from contacting the customer."""
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


async def _open_conversations(session: AsyncSession, awb: str, tms_api_key: str) -> list[Conversation]:
    """The open conversations of this shipment. The same AWB under another TMS
    key is another tenant's shipment, so the key is part of the question."""
    found = await session.scalars(select(Conversation).where(
        Conversation.awb == awb,
        Conversation.tms_api_key == tms_api_key,
        Conversation.state.in_(OPEN_STATES),
    ))
    return list(found)


def _supersede(session, conversation: Conversation, replaced_by: str) -> None:
    """Close a conversation because a newer one for the same shipment replaces it.

    Two live conversations for one parcel would both be reminded and could both
    write. The state "closed" already means no reminder and no hand-over, and the
    console knows it. The outcome "superseded" keeps it out of the resolved and
    rescued numbers; resolved_at stays empty because nothing was resolved.

    A conversation that already has an outcome keeps it: a re-attempt that was
    booked (and then handed to the desk for a later question) is still booked
    in the TMS and must stay in the rescued numbers.
    """
    conversation.state = "closed"
    conversation.outcome = conversation.outcome or SUPERSEDED
    conversation.pending = {}               # whatever waited for a yes is dropped, never written
    conversation.human_takeover = False     # nobody on the desk needs to look at it any more
    _event(session, conversation.awb, "conversation_superseded",
           {"conversation_id": conversation.id, "replaced_by": replaced_by})    # ids only, no PII


async def _was_superseded(session, conversation: Conversation) -> bool:
    """Has a newer conversation replaced this one?

    Normally the outcome says so. A conversation that kept an earlier outcome
    (see _supersede) is recognised by its timeline event instead. We reuse the
    timeline because it already records every supersede with the conversation
    id: no new database column, and no new state for the console to learn.
    """
    if conversation.outcome == SUPERSEDED:
        return True
    if conversation.state != "closed":
        return False        # _supersede always closes, so only a closed one needs the lookup
    events = await session.scalars(select(TimelineEvent).where(
        TimelineEvent.awb == conversation.awb, TimelineEvent.type == "conversation_superseded"))
    return any((event.detail or {}).get("conversation_id") == conversation.id for event in events)


# ---------------------------------------------------------------------------
# Handling one customer message
# ---------------------------------------------------------------------------

async def handle_customer_message(session: AsyncSession, conversation: Conversation, shipment: Shipment,
                                  text: str, client: TMSClient, today: date | None = None) -> list[Message]:
    """Act on one customer message and return the agent's replies (possibly none).

    Returns only after any TMS write has finished.

    Messages of one conversation are handled one after the other: two at the
    same moment could both see "waiting for a yes" and write two different
    outcomes. A STOP that arrives during a write waits for it to finish and
    then opts the customer out.
    """
    lock = _turn_locks.setdefault(conversation.id, asyncio.Lock())
    async with lock:
        # The turn before this one may have changed the conversation. Refresh
        # reads the row again and drops unsaved changes, so the caller's go first.
        await session.flush()
        await session.refresh(conversation)
        return await _handle_turn(session, conversation, shipment, text, client, today or dates.today_ist())


# One lock per conversation that has a message in progress. The dictionary is
# "weak": an entry disappears by itself when no request uses the lock any more,
# so it does not grow. It protects one process, which is how we deploy.
_turn_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


async def _handle_turn(session: AsyncSession, conversation: Conversation, shipment: Shipment,
                       text: str, client: TMSClient, today: date) -> list[Message]:
    """One customer message, with the conversation to ourselves."""

    # An opted-out customer is never messaged again, whatever they send.
    if conversation.opted_out:
        return []

    session.add(Message(conversation_id=conversation.id, sender="customer", text=text))
    conversation.last_customer_message_at = utcnow()
    _event(session, conversation.awb, "message_received", {})

    # 1. Reply in the language of the customer's last message, if the brand
    #    allows it. Done first so that even the opt-out confirmation uses it.
    settings = await load_brand_settings(session, shipment.brand)
    detected = language.detect(text, hint=conversation.language)
    conversation.language = _brand_language(detected, settings)

    # 2. STOP comes before everything else, even during a human takeover,
    #    and whatever the brand's settings say.
    #    "Kothrud stop" is a place when we have just asked for a landmark.
    asked_for_landmark = (conversation.pending or {}).get("asking") == "landmark"
    if rules.is_stop(text, expecting_landmark=asked_for_landmark):
        replies = await _opt_out(session, conversation, shipment, client)
        await session.commit()
        return replies

    # When a human has taken over, the agent stays silent. The same goes for a
    # superseded conversation: the newer one is where the shipment is handled.
    if (conversation.human_takeover or conversation.state == "handed_to_ops"
            or await _was_superseded(session, conversation)):
        await session.commit()
        return []

    # "writing" is only ever seen here if an earlier request died in the middle
    # of a TMS write. The outcome is still in `pending`, so go back to the
    # confirmation step: a yes sends the same write again, and its idempotency
    # key stops the TMS from applying it twice.
    if conversation.state == "writing":
        conversation.state = "awaiting_confirmation"

    # 3. Rules first. At a read-back, code decides here whether the message is
    #    the customer's yes, before the LLM is even asked.
    parsed = rules.parse(text, today, expecting_landmark=asked_for_landmark)
    said_yes = (conversation.state == "awaiting_confirmation"
                and _is_yes(text, parsed, conversation.pending or {}, today))

    #    The LLM only when the rules cannot decide.
    if parsed.intent == "unclear" and not said_yes and not _is_answer_to_our_question(conversation):
        try:
            from_llm = await llm.parse_message(text, _known_pii(shipment), today)
        except Exception as error:
            # parse_message promises not to raise. If it ever does, the customer
            # still gets our clarifying question and not an error page.
            log.error("Unexpected %s in the LLM fallback", type(error).__name__)
            from_llm = None
        if from_llm is not None:
            parsed = from_llm
            _event(session, conversation.awb, "llm_fallback_used", {"intent": parsed.intent})
            # The LLM never decides a TMS write. If it reads a yes that the
            # code above did not accept, we ask the customer again.
            if parsed.intent == "confirm":
                parsed = Parsed()
        elif llm.call_was_attempted():
            _event(session, conversation.awb, "llm_fallback_failed", {})     # the call still cost money

    # 4. Decide.
    if conversation.state == "closed":
        replies = _after_close(session, conversation, parsed)
    else:
        replies = await _decide(session, conversation, shipment, text, parsed, said_yes, client, today, settings)

    await session.commit()
    return replies


async def _decide(session, conversation, shipment, text, parsed: Parsed, said_yes: bool, client, today,
                  settings: BrandSettings) -> list[Message]:
    intent = parsed.intent
    pending = dict(conversation.pending or {})
    at_read_back = conversation.state == "awaiting_confirmation"

    # The customer said yes to the read-back. `said_yes` comes from _is_yes,
    # which is code only. Apart from STOP, this is the one place that leads to
    # a TMS write.
    if at_read_back and said_yes:
        return await _write_outcome(session, conversation, shipment, pending, client, today)

    # These three never lead to a write, whatever state we are in.
    if intent == "abuse":
        _close(session, conversation, "close_politely")
        return [_say(session, conversation, "close_politely", contact=config.OPS_CONTACT)]
    if intent == "promise_request":
        return _side_reply(session, conversation, shipment, "no_promise", today)
    if intent == "off_topic" and not _is_answer_to_our_question(conversation):
        return _side_reply(session, conversation, shipment, "redirect", today)

    # A message we understood resets the count of unclear ones. A bare yes or
    # no does not: it only means something at the confirmation step, where it
    # is handled here and never reaches the counter.
    if intent not in ("unclear", "confirm", "deny"):
        pending.pop("unclear_count", None)

    if intent == "deny" and at_read_back:
        _set_pending(conversation, {})
        conversation.state = "collecting"
        return [_say(session, conversation, "denied")]

    asking = pending.get("asking")

    # We asked for a pincode (or said that the last one cannot be used).
    if asking == "pincode":
        if intent == "deny":
            # "No" to "do you have another address?": this address cannot be
            # used, so drop it and ask what the customer wants instead.
            _set_pending(conversation, {})
            conversation.state = "collecting"
            return [_say(session, conversation, "denied")]
        digits = text.strip(" .,!")
        if digits.isdigit() and len(digits) != 6:
            # "560": clearly meant as the pincode, so say what is wrong with it
            # instead of the general "I did not understand".
            _event(session, conversation.awb, "pincode_rejected", {"reason": "pincode_invalid"})
            return [_say(session, conversation, "pincode_invalid", pincode=digits)]

    # We asked for a landmark and the customer has none. The TMS does not need
    # one (docs/tms-notes.md, "Address"), so we ask once and then go on without.
    if asking == "landmark" and _says_no_landmark(text, intent):
        pending["landmark"] = ""            # empty means: asked, and there is none
        return await _collect_address(session, conversation, pending, Parsed(intent="address_update"), client)

    # We asked for a landmark or a house number. Short free text is the answer,
    # even when the parser sees a slot or day word in it ("Shanivar Wada").
    if asking == "line1" and _says_no_house_number(text, intent):
        # "Shanti Villa, koi number nahi hai": keep the part that is a name.
        named = [part.strip(" .") for part in text.split(",") if not _has_word(_answer_words(part), NO_WORDS)]
        answer = Parsed(intent="address_update", line1=", ".join(part for part in named if part) or None)
        return await _collect_address(session, conversation, pending, answer, client)
    if asking in ("landmark", "line1"):
        if intent in ("unclear", "off_topic") or _looks_like_a_place_name(text, parsed):
            answer = Parsed(intent="address_update")
            if asking == "landmark":
                answer.landmark = LANDMARK_PREFIX.sub("", text).strip(" .,")
            else:
                answer.line1 = text.strip(" .,")
            return await _collect_address(session, conversation, pending, answer, client)

    # The brand has switched this action off: say so, collect nothing, stay open.
    if intent in ACTIONS and intent not in settings.allowed_actions:
        return _side_reply(session, conversation, shipment, "action_not_available", today)

    # At the return read-back the customer asks for the parcel after all: "no
    # wait, please deliver it", "yes send it back to me". That drops the return.
    # "Yes, deliver it" says two opposite things, so there we ask again (below).
    if at_read_back and pending.get("intent") == "rto":
        wants_it_back = bool(BACK_TO_ME.search(text))
        if wants_it_back or (intent == "reattempt" and not _starts_with_yes(_answer_words(text))):
            pending = {}
            at_read_back = False
            intent = "reattempt"            # the rules read "send it back" as a return

    if intent == "reattempt":
        names_no_time = parsed.day_offset is None and parsed.slot is None
        if at_read_back and names_no_time and pending.get("intent") != "reattempt":
            # "Please deliver it" with no day and no slot, while an address or a
            # payment change waits for its yes. Starting a re-attempt here would
            # throw away what the customer gave us, so we ask for the yes again.
            return [_ask_confirmation(session, conversation, shipment, today)]
        return _collect_reattempt(session, conversation, pending, parsed, today)

    if intent == "address_update":
        if at_read_back and pending.get("intent") == "address_update" and _starts_with_yes(_answer_words(text)):
            # "Yes, Flat 12 Rose Apartments is correct" talks ABOUT the address we
            # read back. Its words must never replace that address; only a new
            # pincode is taken. The read-back is then repeated.
            parsed.line1 = None
            parsed.landmark = None
        return await _collect_address(session, conversation, pending, parsed, client)

    if intent == "prepaid":
        _set_pending(conversation, {"intent": "prepaid"})
        conversation.state = "awaiting_confirmation"
        return [_ask_confirmation(session, conversation, shipment, today)]

    if intent == "rto":
        _set_pending(conversation, {"intent": "rto"})
        conversation.state = "awaiting_confirmation"
        return [_ask_confirmation(session, conversation, shipment, today)]

    # Not understood, or a yes that was not clear enough ("ok wait"). At the
    # read-back we ask for the yes again: asking twice is cheap, a wrong write
    # is not. After a few such messages in a row a person takes over.
    pending["unclear_count"] = pending.get("unclear_count", 0) + 1
    _set_pending(conversation, pending)
    if pending["unclear_count"] >= MAX_UNCLEAR_IN_A_ROW:
        return [hand_to_ops(session, conversation, reason="not_understood")]
    if at_read_back:
        return [_ask_confirmation(session, conversation, shipment, today)]
    return [_say(session, conversation, "clarify")]


# ---------------------------------------------------------------------------
# Is this message the customer's yes to the read-back?
# ---------------------------------------------------------------------------
#
# A wrong TMS write is the worst thing this agent can do, and asking for the
# yes a second time costs almost nothing. So a message is a yes only when it
# fits one of two narrow shapes; everything else gets the read-back again.
#
#   1. A plain yes: every word is a yes-word or a polite filler word.
#      "Yes, correct", "Haan ji sahi hai", "ok thank you", "ठीक है", "ஆம், சரி".
#   2. A yes that repeats the outcome: the first word is a yes-word, there is
#      no hedge word, and the rules read the rest as the outcome that is waiting.
#      "Yes, return it", "haan kal subah theek hai", "Yes! Please deliver it".
#
# All word lists are lower case and are compared word by word.

# A yes wherever it stands, and good enough to start shape 2.
YES_WORDS_EN = ("yes", "yeah", "yep", "yup", "yea", "ok", "okay", "okk", "sure", "correct", "alright")
YES_WORDS_HINGLISH = ("haan", "han", "haa", "ha", "hanji", "haanji", "ji", "bilkul", "theek", "thik", "sahi",
                      "aama", "aamam", "sari", "seri")      # the last four are Tamil in Roman letters
YES_WORDS_HI = ("हाँ", "हा", "हाँजी", "जी", "ठीक", "सही", "बिल्कुल", "बिलकुल", "ओके")
YES_WORDS_TA = ("ஆம்", "ஆமாம்", "ஆமா", "ஆமாங்க", "சரி", "சரிங்க", "சரிதான்", "ஓகே", "ஓக்கே")

# Words that mean yes only when nothing else is said ("fine", "done"). They
# cannot start shape 2: "Right now I'm busy" and "done with you people" begin
# with one of them and are not a yes.
YES_ONLY_ALONE_EN = ("right", "fine", "done", "perfect", "great", "good", "agreed", "agree", "confirm",
                     "confirmed", "works", "k", "kk", "y", "ya", "yah", "course", "absolutely",
                     "definitely", "exactly")
YES_ONLY_ALONE_HINGLISH = ("chalega", "kardo", "pakka", "tik", "teek")
YES_ONLY_ALONE_HI = ("चलेगा", "पक्का", "यस")
YES_ONLY_ALONE_TA = ("சரியாக", "சரியானது", "உறுதி", "செய்யுங்கள்")
YES_PHRASES = ("go ahead", "do it", "please do", "kar do", "kar dijiye", "kar dena", "कर दो", "कर दीजिए")
YES_EMOJI = ("👍", "👌", "✅")

# Polite words that add nothing to a yes: "yes PLEASE", "sahi HAI", "ok THANK YOU SIR".
# The words of YES_PHRASES are here too, so that "haan kar do" is all yes and filler.
# Delivery verbs (send, deliver, bhej) are NOT here: after "we will return the
# parcel, right?" the answer "haan bhej do" could mean either direction.
FILLER_WORDS_EN = ("please", "pls", "plz", "sir", "madam", "maam", "mam", "bro", "dear", "thanks", "thank",
                   "you", "u", "so", "much", "very", "it", "its", "is", "that", "thats", "this", "the", "all",
                   "i", "am", "me", "for", "of", "and", "then", "go", "ahead", "do", "sounds", "looks",
                   "book", "proceed")
FILLER_WORDS_HINGLISH = ("hai", "h", "hain", "ye", "yeh", "hi", "ekdum", "kar", "karo", "dijiye", "dena",
                         "kijiye", "bhai", "bhaiya", "dhanyavaad", "dhanyavad", "shukriya")
FILLER_WORDS_HI = ("है", "हैं", "यह", "ये", "ही", "एकदम", "कर", "दो", "दीजिए", "कीजिए", "धन्यवाद",
                   "शुक्रिया", "कृपया", "भाई", "सर")
FILLER_WORDS_TA = ("தான்", "இது", "அது", "நன்றி", "சார்", "தயவுசெய்து", "உள்ளது", "இருக்கு", "இருக்கிறது")

# Words that say "no" somewhere in the message.
NO_WORDS_EN = ("no", "not", "nope", "nah", "never", "dont", "doesnt", "didnt", "cant", "cannot", "wont",
               "isnt", "wouldnt", "shouldnt", "without", "wrong", "incorrect")
NO_WORDS_HINGLISH = ("nahi", "nahin", "nhi", "nai", "nahee", "na", "naa", "mat", "galat", "galt", "ghalat",
                     "illa", "illai", "vendam", "vendaam", "venda")
NO_WORDS_HI = ("नहीं", "नही", "नहि", "ना", "न", "मत", "गलत")
NO_WORDS_TA = ("இல்ல", "வேண்டாம்", "வேணாம்", "தவறு", "கிடையாது", "முடியாது", "சரியில்ல")
# ... except inside these, which are friendly: "ok, no problem".
HARMLESS_NO_PHRASES = ("no problem", "no issue", "no issues", "no worries",
                       "koi baat nahi", "koi dikkat nahi", "koi problem nahi")

# Hedge words: wait, later, a condition, a question, or another choice. With
# one of these, a message that starts with "yes" is still not a yes:
# "ok wait", "sure, but first ...", "haan lekin cash hi dunga", "ji ek minute".
HEDGE_WORDS_EN = ("wait", "hold", "later", "minute", "minutes", "min", "moment", "sec", "second", "think",
                  "thinking", "check", "ask", "call", "busy", "let", "first", "but", "however", "though",
                  "although", "if", "unless", "maybe", "perhaps", "actually", "instead", "otherwise", "or",
                  "leave", "forget", "old", "previous", "other", "another", "different", "change",
                  "cash", "cod", "why", "what", "when", "how", "where", "who")
HEDGE_WORDS_HINGLISH = ("ruko", "ruk", "rukiye", "rukna", "baad", "lekin", "magar", "agar", "shayad",
                        "pehle", "phir", "fir", "soch", "sochke", "sochkar", "sochta", "sochti", "puch",
                        "pooch", "puchke", "batata", "batati", "bataunga", "bataungi", "purana", "purane",
                        "purani", "wahi", "rehne", "chhodo", "chodo", "nakad", "kyun", "kyu", "kya", "kab",
                        "kaise")
HEDGE_WORDS_HI = ("रुको", "रुकिए", "रुकें", "ठहरो", "ठहरिए", "बाद", "लेकिन", "मगर", "परंतु", "किंतु",
                  "अगर", "यदि", "शायद", "पहले", "फिर", "मिनट", "सोच", "सोचकर", "सोचता", "सोचती", "पूछ",
                  "पूछकर", "बताता", "बताती", "बताऊंगा", "बताऊंगी", "पुराना", "पुराने", "पुरानी", "वही",
                  "रहने", "छोड़ो", "कैश", "नकद", "क्यों", "क्या", "कब", "कैसे")
# Tamil joins endings to a word, so these only have to match its start.
HEDGE_WORDS_TA = ("பொறு", "காத்திரு", "பிறகு", "அப்புறம்", "பின்னர்", "ஆனால்", "ஆனா", "முதலில்", "யோசி",
                  "நிமிஷ", "நிமிட", "கேட்டு", "ஒருவேளை", "ரொக்க", "கேஷ்", "காசு", "பழைய", "ஏன்", "என்ன",
                  "எப்போ", "எப்படி")

# "par" / "पर" is "but" in Hindi, but far more often it is "on / at": "haan isi
# address par bhej do". It is a hedge only where it reads as "but": straight
# after the yes ("haan par ...") or after a comma or full stop ("theek hai, par ...").
BUT_OR_AT_WORDS = ("par", "पर")
BUT_AFTER_PUNCTUATION = re.compile(r"[,.;!\u0964]\s*(?:par|पर)(?![a-z\u0900-\u0963\u0966-\u097F])")

# After "we will send you a payment link, right?", "haan link bhej do" is a yes.
LINK_WORDS = ("link", "लिंक", "லிங்க")
# "landmark" in the three scripts, for "there is no landmark near my house".
LANDMARK_WORDS = ("landmark", "लैंडमार्क", "லேண்ட்மார்க்")
NOTHING_WORDS = ("none", "nothing", "nil")

# Everything that is not a letter of the three scripts. The Hindi full stop
# "।" (U+0964, U+0965) lies inside the Devanagari block, so it is left out.
NOT_A_LETTER = re.compile(r"[^a-z\u0900-\u0963\u0966-\u097F\u0B80-\u0BFF]+")
MAX_PLACE_NAME_WORDS = 4


def _fold(text: str) -> str:
    """Lower case, with the spelling variants made equal: "हाँ" and "हां",
    "don't" and "dont", "छोड़ो" and "छोडो". Zero-width characters are dropped.
    NFKC (as in rules.py) also turns full-width letters ("ＹＥＳ") into plain ones."""
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = text.replace("\u0901", "\u0902")                 # chandrabindu -> anusvara
    for mark in ("'", "\u2019", "\u093c", "\u200b", "\u200c", "\u200d"):
        text = text.replace(mark, "")
    return text


def _word_set(*word_lists) -> frozenset:
    """The lists above as one set, folded the same way as the customer's words."""
    return frozenset(_fold(word) for word_list in word_lists for word in word_list)


YES_WORDS = _word_set(YES_WORDS_EN, YES_WORDS_HINGLISH, YES_WORDS_HI, YES_WORDS_TA)
YES_ONLY_ALONE = _word_set(YES_ONLY_ALONE_EN, YES_ONLY_ALONE_HINGLISH, YES_ONLY_ALONE_HI, YES_ONLY_ALONE_TA)
FILLER_WORDS = _word_set(FILLER_WORDS_EN, FILLER_WORDS_HINGLISH, FILLER_WORDS_HI, FILLER_WORDS_TA)
NO_WORDS = _word_set(NO_WORDS_EN, NO_WORDS_HINGLISH, NO_WORDS_HI, NO_WORDS_TA)
HEDGE_WORDS = _word_set(HEDGE_WORDS_EN, HEDGE_WORDS_HINGLISH, HEDGE_WORDS_HI, HEDGE_WORDS_TA)


def _answer_words(text: str) -> list[str]:
    """The words of a customer message: folded, friendly "no problem" removed,
    split on anything that is not a letter ("Yes!Please" is two words)."""
    text = _fold(text)
    for phrase in HARMLESS_NO_PHRASES:
        text = text.replace(phrase, " ")
    return [word for word in NOT_A_LETTER.split(text) if word]


def _is_tamil(word: str) -> bool:
    return "\u0b80" <= word[0] <= "\u0bff"


def _has_word(words: list[str], listed_words) -> bool:
    """Is one of `listed_words` among the customer's words? A Tamil entry also
    matches a longer word that starts with it (Tamil joins endings to a word)."""
    for word in words:
        for listed in listed_words:
            if word == listed or (_is_tamil(listed) and word.startswith(listed)):
                return True
    return False


def _says_but_with_par(text: str, words: list[str]) -> bool:
    """Is "par" / "पर" used as "but" here? See BUT_OR_AT_WORDS."""
    if BUT_AFTER_PUNCTUATION.search(_fold(text)):
        return True
    for word in words:
        if word in BUT_OR_AT_WORDS:
            return True                     # only yes and filler words came before it
        if word not in YES_WORDS and word not in FILLER_WORDS:
            return False
    return False


def _starts_with_yes(words: list[str]) -> bool:
    return bool(words) and words[0] in YES_WORDS


def _is_plain_yes(text: str, words: list[str]) -> bool:
    """Shape 1: a yes and nothing else. "Yes, correct", "haan ji sahi hai", "👍"."""
    for word in words:
        if word not in YES_WORDS and word not in YES_ONLY_ALONE and word not in FILLER_WORDS:
            return False
    # Filler alone ("please", "thank you") is not a yes: one yes must be in it.
    sentence = " " + " ".join(words) + " "
    return (any(word in YES_WORDS or word in YES_ONLY_ALONE for word in words)
            or any(f" {_fold(phrase)} " in sentence for phrase in YES_PHRASES)
            or (not words and any(emoji in text for emoji in YES_EMOJI)))


def _address_words(text: str | None) -> set[str]:
    """The words and numbers of an address part, for comparing two of them."""
    return set(re.findall(r"\w+", _fold(text or "")))


def _changes_pending(by_rules: Parsed, pending: dict, today: date) -> bool:
    """Does the message name a detail that differs from what waits for the yes?

    "Yes, tomorrow morning is fine" repeats the pending day and slot. "Yes but
    make it evening" or "ok, Flat 14" changes something: that is not a yes.
    """
    if by_rules.day_offset is not None:
        if dates.date_for_offset(by_rules.day_offset, today).isoformat() != pending.get("date"):
            return True
    if by_rules.slot and by_rules.slot != pending.get("slot"):
        return True
    if pending.get("intent") != "address_update":
        return False
    if by_rules.pincode and by_rules.pincode != pending.get("pincode"):
        return True
    said = _address_words(by_rules.line1) | _address_words(by_rules.landmark)
    known = _address_words(pending.get("line1")) | _address_words(pending.get("landmark"))
    # "Flat 12 Rose Apartments is correct": only "is" and "correct" are new, and they are filler.
    new_words = said - known - YES_WORDS - YES_ONLY_ALONE - FILLER_WORDS
    return bool(new_words)


def _is_yes(text: str, by_rules: Parsed, pending: dict, today: date) -> bool:
    """Is this message a clear yes to the read-back of `pending`?

    Code only: `by_rules` is what rules.py read, never the LLM's answer.
    """
    if "?" in text or QUESTION_WITHOUT_MARK.search(_fold(text)):
        return False                        # a question is not an answer
    words = _answer_words(text)

    # "Yes send it back to me", "yes cancel, no wait, deliver it": the customer
    # wants the parcel, so this never confirms a return.
    if pending.get("intent") == "rto" and (BACK_TO_ME.search(text) or _also_asks_for_delivery(text)):
        return False

    # Shape 1: a plain yes, and the rules found nothing else in it.
    if _is_plain_yes(text, words):
        return by_rules.intent in ("confirm", "unclear")

    # Shape 2: a yes-word first, no hedge, and the rest repeats the outcome.
    if not _starts_with_yes(words) or _has_word(words, HEDGE_WORDS) or _says_but_with_par(text, words):
        return False
    waiting = pending.get("intent")
    says_no = _has_word(words, NO_WORDS)

    if by_rules.intent == waiting:
        # A return is asked for in no-words ("yes, I don't want it"), and the
        # rules still read it as a return. For every other outcome a no-word
        # next to the yes ("ji nahi, bhej do") is too unclear to write.
        if says_no and waiting != "rto":
            return False
        return not _changes_pending(by_rules, pending, today)
    if says_no:
        return False

    # "Yes! Please deliver it": a delivery request with no day and no slot
    # agrees with a new address or a payment change (the parcel still comes).
    # It does not agree with a return.
    asks_delivery_only = (by_rules.intent == "reattempt"
                          and by_rules.day_offset is None and by_rules.slot is None)
    if asks_delivery_only:
        return waiting in ("address_update", "prepaid")

    # "haan link bhej do" after the payment read-back.
    if by_rules.intent == "confirm" and waiting == "prepaid":
        return _has_word(words, LINK_WORDS)
    return False


# "is it ok", "ok is this correct": a question typed without its "?". Not "do
# it" (an order) and not "yes this is it".
QUESTION_WITHOUT_MARK = re.compile(
    r"^(?:(?:ok|okay|yes|so|sir|haan)[\s,.]+)*(?:is|are|was|can|could|will|would|shall|should|does|did)\s+"
    r"(?:it|this|that|these|everything|all|my|the|you|i|we)\b")
# The parcel should come back TO the customer, not to the seller.
BACK_TO_ME = re.compile(r"\bback\s+to\s+(?:me|us|my\s+(?:home|house|place|address|flat))\b", re.IGNORECASE)


def _also_asks_for_delivery(text: str) -> bool:
    """Is there a request for the parcel next to the refusal words?"""
    return rules._asks_for_delivery(rules._without_refusals(_fold(text)))


def _says_no_house_number(text: str, intent: str) -> bool:
    """Is this the answer "I have no house number"? A message with a digit in it
    gives one ("no, it is 12"), and a refusal of the parcel is something else."""
    if intent == "deny":
        return True
    return (intent in ("unclear", "address_update", "off_topic") and not re.search(r"\d", text)
            and _has_word(_answer_words(text), NO_WORDS))


def _says_no_landmark(text: str, intent: str) -> bool:
    """Is this the answer "I have no landmark" to our landmark question?

    "no", "nahi hai", "none", "koi landmark nahi hai", "there is no landmark
    near my house". But "No, it's near SBI ATM" gives one: the rules read an
    address there, and the message does not say "landmark".
    """
    if intent == "deny":
        return True                         # the rules read a short "no"
    words = _answer_words(text)
    says_no = _has_word(words, NO_WORDS) or _has_word(words, NOTHING_WORDS)
    return says_no and (intent == "unclear" or _has_word(words, LANDMARK_WORDS))


def _looks_like_a_place_name(text: str, parsed: Parsed) -> bool:
    """A short landmark whose name holds one day or slot word: "Shanivar Wada",
    "Mangal Karyalay". A change of mind is not a name: "deliver tomorrow
    morning" has a day AND a slot, "kal bhej do" has a delivery verb.
    """
    if parsed.intent != "reattempt" or len(text.split()) > MAX_PLACE_NAME_WORDS:
        return False
    one_time_word = (parsed.day_offset is None) != (parsed.slot is None)
    return one_time_word and not rules.DELIVERY_WORDS.search(text.lower())


# ---------------------------------------------------------------------------
# Collecting a re-attempt (day + slot)
# ---------------------------------------------------------------------------

def _collect_reattempt(session, conversation, pending: dict, parsed: Parsed, today: date) -> list[Message]:
    if pending.get("intent") != "reattempt":
        pending = {"intent": "reattempt"}
    if parsed.day_offset is not None:
        pending["date"] = dates.date_for_offset(parsed.day_offset, today).isoformat()
    if parsed.slot:
        pending["slot"] = parsed.slot

    day = date.fromisoformat(pending["date"]) if "date" in pending else None
    slot = pending.get("slot")
    conversation.state = "collecting"

    if day and not dates.is_valid_reattempt_date(day, today):
        # Sunday or outside the 3-day window: offer the closest valid day and ask.
        offer = _closest_valid_day(day, today)
        if offer is None or not slot:
            pending.pop("date", None)
            _set_pending(conversation, pending)
            return [_say(session, conversation, "no_valid_day" if offer is None else "ask_day_and_slot")]
        pending["date"] = offer.isoformat()
        _set_pending(conversation, pending)
        conversation.state = "awaiting_confirmation"      # a yes to the offer is the confirmation
        return [_say(session, conversation, "offer_next_valid_day",
                     day=templates.day_label(offer, today, conversation.language),
                     slot=templates.slot_label(slot, conversation.language))]

    _set_pending(conversation, pending)
    if day and slot:
        conversation.state = "awaiting_confirmation"
        return [_say(session, conversation, "confirm_reattempt", **_reattempt_values(conversation, pending, today))]
    if day:
        return [_say(session, conversation, "ask_slot", day=templates.day_label(day, today, conversation.language))]
    if slot:
        return [_say(session, conversation, "ask_day", slot=templates.slot_label(slot, conversation.language))]
    return [_say(session, conversation, "ask_day_and_slot")]


def _closest_valid_day(day: date, today: date) -> date | None:
    """The next valid day on or after `day`; if there is none, the last valid day in the window."""
    offer = dates.next_valid_date(day, today)
    if offer is not None:
        return offer
    for back in range(dates.MAX_DAYS_AHEAD, -1, -1):
        candidate = today + timedelta(days=back)
        if dates.is_valid_reattempt_date(candidate, today):
            return candidate
    return None


# ---------------------------------------------------------------------------
# Collecting an address (line1 + landmark + serviceable 6-digit pincode)
# ---------------------------------------------------------------------------
#
# The landmark is our own stricter rule (the TMS only needs line1 and pincode).
# pending["landmark"] is missing until the customer has answered; an empty
# string means "asked, and the customer has none".

# The client asks for a house, flat, plot or building number. Numbers that
# belong to a street or an area do not count: "2nd cross", "Sector 21", "gali
# no 3", "80 feet road". Every other number does ("Flat 12", "B-204", "MG Road
# 45"): we would rather accept too much than ask again without need.
STREET_NUMBER = re.compile(
    r"\d+\s*(?:st|nd|rd|th)\b|\d+\s*(?:feet|foot|ft)\b"
    r"|\b(?:sector|phase|lane|gali|galli|cross|ward|stage|nh|highway)\s*(?:no\.?|number)?\s*[:#-]?\s*\d+"
    r"|\b(?:road|street|main)\s+(?:no\.?|number)\s*[:#-]?\s*\d+"
    r"|(?:गली|सेक्टर|वार्ड)\s*(?:नंबर|नं\.?)?\s*[:-]?\s*\d+|(?:செக்டர்|வார்டு)\s*(?:எண்)?\s*[:-]?\s*\d+")
# A building with a name can be found without a number: "Shanti Villa".
NAMED_BUILDING = re.compile(
    r"\b(?:villas?|niwas|nivas|bhavan|bhawan|building|apartments?|residency|heights|kothi|haveli|mansion|palace"
    r"|towers?|complex|society|cottage|sadan|kunj|nilayam|illam|manzil)\b"
    r"|निवास|भवन|विला|कोठी|सदन|हवेली|बिल्डिंग|अपार्टमेंट|இல்லம்|பவனம்|வில்லா|அபார்ட்மெண்ட்|பில்டிங்")
MAX_ANSWERS_WITHOUT_NUMBER = 2


def has_house_number(line1: str) -> bool:
    return bool(re.search(r"\d", STREET_NUMBER.sub(" ", _fold(line1))))


def _take_line1(pending: dict, parsed: Parsed) -> None:
    """Store the house number and street from this message in `pending`.

    A street without a house number ("Gandhi Nagar") is kept apart as "street"
    until the number comes, and then the two are joined: "12, Gandhi Nagar".
    "no_number_count" counts the answers that gave no number.
    """
    if parsed.line1:
        street = pending.pop("street", "")
        line1 = parsed.line1
        if street and not _address_words(street) <= _address_words(line1):
            line1 = f"{line1}, {street}"
        if has_house_number(line1):
            pending["line1"] = line1
            pending.pop("no_number_count", None)
            return
        pending.pop("line1", None)
        pending["street"] = line1
    elif pending.get("asking") != "line1" or parsed.landmark or parsed.pincode:
        return                              # nothing was said about the house number
    pending["no_number_count"] = pending.get("no_number_count", 0) + 1


async def _collect_address(session, conversation, pending: dict, parsed: Parsed, client: TMSClient) -> list[Message]:
    if pending.get("intent") != "address_update":
        pending = {"intent": "address_update"}
    _take_line1(pending, parsed)
    if parsed.landmark:
        pending["landmark"] = parsed.landmark
    conversation.state = "collecting"

    # Check a new pincode before anything is written (the TMS would reject it anyway).
    if parsed.pincode:
        problem = await _pincode_problem(parsed.pincode, client)
        if problem:
            pending.pop("pincode", None)
            pending["asking"] = "pincode"
            _set_pending(conversation, pending)
            _event(session, conversation.awb, "pincode_rejected", {"reason": problem})
            return [_say(session, conversation, problem, pincode=parsed.pincode)]
        pending["pincode"] = parsed.pincode

    if not pending.get("line1") and pending.get("no_number_count", 0) >= MAX_ANSWERS_WITHOUT_NUMBER:
        # Asked, and there is no house number. A named building can be found
        # without one; anything else needs a person, or we would ask for ever.
        if not NAMED_BUILDING.search(_fold(pending.get("street", ""))):
            _set_pending(conversation, pending)
            return [hand_to_ops(session, conversation, reason="no_house_number")]
        pending["line1"] = pending.pop("street")

    missing = []
    if not pending.get("line1"):
        missing.append("line1")
    if "landmark" not in pending:           # an empty landmark is an answer, see above
        missing.append("landmark")
    if not pending.get("pincode"):
        missing.append("pincode")

    if not missing:
        pending.pop("asking", None)
        _set_pending(conversation, pending)
        conversation.state = "awaiting_confirmation"
        return [_read_address_back(session, conversation, pending)]

    if len(missing) == 3 and not pending.get("street"):
        pending.pop("asking", None)
        _set_pending(conversation, pending)
        return [_say(session, conversation, "ask_address")]

    pending["asking"] = missing[0]          # ask for one thing at a time
    _set_pending(conversation, pending)
    return [_say(session, conversation, f"ask_{missing[0]}")]


async def _pincode_problem(pincode: str, client: TMSClient) -> str | None:
    """Return the template key that explains what is wrong, or None if the pincode is fine."""
    if not (pincode.isascii() and pincode.isdigit() and len(pincode) == 6):
        return "pincode_invalid"
    try:
        result = await client.check_pincode(pincode)
    except (TMSError, TMSUnavailable):
        return None      # cannot check right now; the address write itself will still validate it
    if not result.get("valid", True):
        return "pincode_invalid"
    if not result.get("serviceable", True):
        return "pincode_not_serviceable"
    return None


# ---------------------------------------------------------------------------
# Confirmation and the TMS write
# ---------------------------------------------------------------------------

def _side_reply(session, conversation, shipment, key: str, today) -> list[Message]:
    """Answer a side question ("give me a discount") without changing anything.

    These replies can end with a question of their own. If an outcome is waiting
    for its yes, read it back again, so that a "yes" answers that and nothing else.
    """
    replies = [_say(session, conversation, key)]
    if conversation.state == "awaiting_confirmation":
        replies.append(_ask_confirmation(session, conversation, shipment, today))
    return replies


def _ask_confirmation(session, conversation, shipment, today) -> Message:
    """Read the pending outcome back and ask for a yes or no."""
    pending = conversation.pending
    intent = pending.get("intent")
    if intent == "reattempt":
        return _say(session, conversation, "confirm_reattempt", **_reattempt_values(conversation, pending, today))
    if intent == "address_update":
        return _read_address_back(session, conversation, pending)
    if intent == "prepaid":
        return _say(session, conversation, "confirm_prepaid", amount=shipment.cod_amount or "")
    return _say(session, conversation, "confirm_rto")


def _read_address_back(session, conversation, pending: dict) -> Message:
    if not pending["landmark"]:
        return _say(session, conversation, "confirm_address_no_landmark",
                    line1=pending["line1"], pincode=pending["pincode"])
    return _say(session, conversation, "confirm_address", line1=pending["line1"],
                landmark=pending["landmark"], pincode=pending["pincode"])


def pending_write(conversation, today: date) -> tuple[str, dict] | None:
    """The (action, payload) that the outcome waiting in `pending` sends to the
    TMS, or None if nothing complete is waiting.

    Also used by the job that finishes an interrupted write. The payload is part
    of the idempotency key, so it is built from `pending` alone: the retry gets
    the same key as the first try. That is why `today` changes nothing here: a
    date that has passed since is still returned as it was sent.
    """
    pending = conversation.pending or {}
    intent = pending.get("intent")
    if intent == "reattempt" and pending.get("date") and pending.get("slot"):
        return "reattempt", {"date": pending["date"], "slot": pending["slot"],
                             "note": "Rescheduled by the customer on chat"}
    if intent == "address_update" and pending.get("line1") and pending.get("pincode"):
        payload = {"line1": pending["line1"], "pincode": pending["pincode"]}
        if pending.get("landmark"):         # no landmark: the field is left out, the TMS stores null
            payload["landmark"] = pending["landmark"]
        return "address", payload
    if intent == "prepaid":
        return "payment-mode", {"mode": "prepaid"}
    if intent == "rto":
        return "rto", {"reason": "Customer confirmed the return on chat"}
    return None


def finish_interrupted_write(session, conversation, shipment, response: dict, today: date) -> list[Message]:
    """The TMS has applied the pending outcome: close with it and tell the customer.

    `response` is the TMS answer (it holds the payment link). Used after every
    successful write, and by the job that finishes an interrupted one. The
    caller commits.
    """
    pending = dict(conversation.pending or {})      # _close empties it
    intent = pending["intent"]
    _close(session, conversation, intent)
    if intent == "reattempt":
        return [_say(session, conversation, "done_reattempt", **_reattempt_values(conversation, pending, today))]
    if intent == "address_update":
        shipment.address_line1 = pending["line1"]
        shipment.landmark = pending.get("landmark") or None
        shipment.pincode = pending["pincode"]
        return [_say(session, conversation, "done_address")]
    if intent == "prepaid":
        link = ((response or {}).get("payment_link") or "").strip()
        if not link:
            # Never "pay using this link:" with nothing after it.
            _event(session, conversation.awb, "payment_link_missing", {})
            return [_say(session, conversation, "done_prepaid_no_link", contact=config.OPS_CONTACT)]
        return [_say(session, conversation, "done_prepaid", link=link)]
    return [_say(session, conversation, "done_rto")]


async def _write_outcome(session, conversation, shipment, pending: dict, client, today) -> list[Message]:
    """The customer said yes. Write the outcome to the TMS and close."""
    intent = pending.get("intent")

    if intent == "reattempt":
        day = date.fromisoformat(pending["date"])
        if not dates.is_valid_reattempt_date(day, today):
            # The day rolled over while we waited for the yes: collect it again.
            return _collect_reattempt(session, conversation, pending, Parsed(intent="reattempt"), today)

    write = pending_write(conversation, today)
    if write is None:
        conversation.state = "collecting"
        return [_say(session, conversation, "clarify")]
    action, payload = write

    # The desk may have taken over while this message was being worked on (the
    # check at the start of the request can be seconds old). Read the flag
    # again from the database: if a person has the chat now, the agent neither
    # writes nor replies.
    await session.refresh(conversation, attribute_names=["human_takeover"])
    if conversation.human_takeover:
        return []

    # Save "writing" first, so a crash during the write is visible afterwards.
    conversation.state = "writing"
    await session.commit()
    # The conversation id is part of the idempotency key: a repeated yes sends
    # the same key again, a later conversation gets a key of its own.
    try:
        result = await execute_write(session, client, conversation.awb, action, payload, scope=conversation.id)
    except Exception as error:
        # execute_write handles the TMS saying no and the TMS being down. This
        # is anything else (the database dropped, a bug in the client).
        return await _write_crashed(session, conversation, shipment, error)

    if result.ok:
        return finish_interrupted_write(session, conversation, shipment, result.response or {}, today)

    # The write failed. What we do depends on why.
    if result.error_code == "OPTED_OUT":
        _mark_opted_out(conversation)
        return []
    if result.error_code in ("BAD_PINCODE", "NOT_SERVICEABLE") and intent == "address_update":
        rejected = pending.pop("pincode")
        pending["asking"] = "pincode"
        _set_pending(conversation, pending)
        conversation.state = "collecting"
        key = "pincode_invalid" if result.error_code == "BAD_PINCODE" else "pincode_not_serviceable"
        return [_say(session, conversation, key, pincode=rejected)]
    if result.error_code == "BAD_DATE" and intent == "reattempt":
        pending.pop("date", None)
        _set_pending(conversation, pending)
        conversation.state = "collecting"
        return [_say(session, conversation, "no_valid_day")]

    # Anything else (TMS down, unknown error): a person follows up. We never claim success.
    conversation.state = "handed_to_ops"
    _event(session, conversation.awb, "handed_to_ops", {"reason": "write_failed", "error_code": result.error_code})
    return [_say(session, conversation, "write_failed")]


async def _write_crashed(session, conversation, shipment, error: Exception) -> list[Message]:
    """The write ended in an error nobody expected. We do not know whether the
    TMS changed anything, so the customer is never told "done": the desk takes over.

    Without this the conversation would stay in the state "writing", which the
    reminder and hand-over jobs skip, and nobody would look at it again.
    `pending` is left as it is: a later retry in this conversation builds the
    same idempotency key, so the TMS cannot apply the outcome twice.
    """
    # Only the type of the error is logged: its text can hold customer data.
    log.error("Unexpected %s during a TMS write; the conversation goes to the desk", type(error).__name__)
    # A failed commit leaves the session unusable until it is rolled back, and a
    # rollback forgets the loaded rows, so both are read again.
    await session.rollback()
    await session.refresh(conversation)
    await session.refresh(shipment)
    conversation.state = "handed_to_ops"
    _event(session, conversation.awb, "handed_to_ops",
           {"reason": "write_failed", "error_code": "UNEXPECTED_" + type(error).__name__})
    return [_say(session, conversation, "write_failed")]


# ---------------------------------------------------------------------------
# Opt-out, close, hand-over, reminder
# ---------------------------------------------------------------------------

async def _opt_out(session, conversation, shipment, client) -> list[Message]:
    """STOP: no confirmation question. Confirm once, tell the TMS, never message again.

    Our own opt-out is saved BEFORE the TMS is called. Whatever happens during
    that call (an error, a cancelled request, a restart), the customer stays
    opted out here and gets no reminder. A background job sends an opt-out
    again when it did not reach the TMS.
    """
    confirmation = _say(session, conversation, "opt_out_confirmed")
    _mark_opted_out(conversation)
    await session.commit()
    try:
        await execute_write(session, client, conversation.awb, "opt-out", {}, scope=conversation.id)
    except Exception as error:
        # Only the type of the error is logged: its text can hold customer data.
        log.error("Unexpected %s during the opt-out write; the customer is opted out on our side", type(error).__name__)
        # A rollback forgets the loaded rows, and the caller still needs these.
        await session.rollback()
        for row in (conversation, shipment, confirmation):
            await session.refresh(row)
    return [confirmation]


def _mark_opted_out(conversation) -> None:
    conversation.opted_out = True
    conversation.state = "opted_out"
    # A STOP after we already closed keeps the earlier outcome: a booked
    # re-attempt is still booked in the TMS and still counts as rescued.
    conversation.outcome = conversation.outcome or "opt_out"
    conversation.resolved_at = conversation.resolved_at or utcnow()
    conversation.pending = {}


def _close(session, conversation, outcome: str) -> None:
    conversation.state = "closed"
    conversation.outcome = outcome
    conversation.resolved_at = utcnow()
    conversation.pending = {}
    _event(session, conversation.awb, "conversation_closed", {"outcome": outcome})


def _after_close(session, conversation, parsed: Parsed) -> list[Message]:
    """A message after we closed. We never write again from a closed conversation
    (the TMS would accept it: see docs/tms-notes.md, "RTO is not final")."""
    if parsed.intent in ("confirm", "deny", "unclear", "off_topic", "abuse"):
        return []                           # "thanks", "ok", "no thanks" and the like need no answer
    return [hand_to_ops(session, conversation, reason="message_after_close")]


def hand_to_ops(session, conversation, reason: str) -> Message:
    """Pass the conversation to the NDR desk and tell the customer once."""
    message = _say(session, conversation, "handed_to_ops")
    conversation.state = "handed_to_ops"
    _event(session, conversation.awb, "handed_to_ops", {"reason": reason})
    return message


def send_reminder(session, conversation, shipment, settings: BrandSettings | None = None) -> Message:
    """The single reminder after silence. The caller checks the timing.

    Pass the result of load_brand_settings() to respect the brand's tone;
    without it the reminder uses the defaults.
    """
    message = _say(session, conversation, "reminder", **_customer_values(shipment, settings or BrandSettings()))
    conversation.reminder_sent_at = utcnow()
    _event(session, conversation.awb, "reminder_sent", {})
    return message


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _say(session, conversation, key: str, **values) -> Message:
    """Render a template, run the promise guard, store the message."""
    # The guard checks our own wording, with the values left blank. Otherwise a
    # customer's landmark such as "Discount Bazaar" would block the read-back.
    guard.check_outgoing(templates.render(key, conversation.language, **{name: "" for name in values}))
    text = templates.render(key, conversation.language, **values)
    message = Message(conversation_id=conversation.id, sender="agent", text=text)
    session.add(message)
    _event(session, conversation.awb, "message_sent", {"template": key})   # the key only, never the text
    return message


def _event(session, awb: str, type_: str, detail: dict) -> None:
    session.add(TimelineEvent(awb=awb, type=type_, detail=detail))


def _set_pending(conversation, pending: dict) -> None:
    # Assign a new dict: SQLAlchemy does not notice changes made inside a JSON value.
    conversation.pending = dict(pending)


def _is_answer_to_our_question(conversation) -> bool:
    """True when we just asked for free text (a landmark or a house number)."""
    return (conversation.pending or {}).get("asking") in ("landmark", "line1")


def _reattempt_values(conversation, pending: dict, today: date) -> dict:
    day = date.fromisoformat(pending["date"])
    return {
        "day": templates.day_label(day, today, conversation.language),
        "slot": templates.slot_label(pending["slot"], conversation.language),
    }


MAX_SHOWN_NAME_LENGTH = 40
URL_LIKE_TEXT = ("http", "www", ".", "/", "@")


def safe_to_show(text: str | None, digits_allowed: bool) -> str:
    """Return a customer or brand name if it may appear in our own message, else "".

    _say runs the promise guard on the template with the values left blank, so
    these two values would reach the customer unchecked. They come from outside
    (the TMS, and the public simulate-NDR endpoint): a "name" such as "You get
    a 100% refund, click http://x.example" would be sent in our voice. So a
    value is shown only if it looks like a name: short, no link, nothing the
    promise guard blocks, and for a person no digits. Otherwise the message is
    sent without it (templates.render makes that read properly).
    """
    text = (text or "").strip()
    looks_like_a_name = (
        0 < len(text) <= MAX_SHOWN_NAME_LENGTH
        and text.isprintable()                                  # no line breaks or control characters
        and not any(part in text.lower() for part in URL_LIKE_TEXT)
        and (digits_allowed or not any(char.isdigit() for char in text))
        and not guard.violates(text)
    )
    return text if looks_like_a_name else ""


def _customer_values(shipment, settings: BrandSettings) -> dict:
    # Tone is deliberately minimal: a "formal" brand greets the customer by
    # their full name, every other tone by their first name. We did not write
    # a second copy of every template for a second tone.
    full_name = safe_to_show(shipment.customer_name, digits_allowed=False)
    name = full_name if settings.tone == "formal" else full_name.split(" ")[0]
    # A brand may hold a digit ("82E"); everything else is checked the same way.
    brand = safe_to_show(shipment.brand, digits_allowed=True)
    return {"name": name, "brand": brand, "amount": shipment.cod_amount or ""}


def _known_pii(shipment) -> dict:
    """What pii.mask_text should hide before any LLM call."""
    return {
        "name": shipment.customer_name, "phone": shipment.customer_phone,
        "line1": shipment.address_line1, "landmark": shipment.landmark, "pincode": shipment.pincode,
    }
