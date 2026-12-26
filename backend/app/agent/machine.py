"""Conversation state machine.

This is the only place that decides what the agent says and what gets written
to the TMS. The order for every customer message is fixed:

1. Detect the language (limited to the languages the brand allows).
2. STOP check. Nothing below can prevent an opt-out.
3. rules.py parses the text. Only if it cannot decide, the LLM fallback is tried.
4. This module validates the result, moves the state and picks reply templates.
5. A write to the TMS happens only after the customer says yes (except opt-out).

States: opened -> collecting -> awaiting_confirmation -> writing -> closed,
plus handed_to_ops and opted_out.

A shipment (one AWB under one TMS key) has at most one open conversation.
Starting again closes the open one with the outcome "superseded".

`conversation.pending` holds what we have collected so far, for example
{"intent": "reattempt", "date": "2026-12-24", "slot": "morning"}.

Each brand can have a row in `brand_config` (see BrandSettings below).
"""
import re
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import config
from app.agent import dates, language, llm, rules, templates
from app.agent.outcome import Parsed
from app.models import BrandConfig, Conversation, Message, Shipment, TimelineEvent, utcnow
from app.safety import guard
from app.tms.client import TMSClient, TMSError, TMSUnavailable
from app.tms.writeback import execute_write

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
        allowed_actions=tuple(action for action in (row.allowed_actions or []) if action in ACTIONS),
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
    """
    conversation.state = "closed"
    conversation.outcome = SUPERSEDED
    conversation.pending = {}               # whatever waited for a yes is dropped, never written
    conversation.human_takeover = False     # nobody on the desk needs to look at it any more
    _event(session, conversation.awb, "conversation_superseded",
           {"conversation_id": conversation.id, "replaced_by": replaced_by})    # ids only, no PII


# ---------------------------------------------------------------------------
# Handling one customer message
# ---------------------------------------------------------------------------

async def handle_customer_message(session: AsyncSession, conversation: Conversation, shipment: Shipment,
                                  text: str, client: TMSClient, today: date | None = None) -> list[Message]:
    """Act on one customer message and return the agent's replies (possibly none).

    Returns only after any TMS write has finished.
    """
    today = today or dates.today_ist()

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
    if rules.is_stop(text):
        replies = await _opt_out(session, conversation, client)
        await session.commit()
        return replies

    # When a human has taken over, the agent stays silent. The same goes for a
    # superseded conversation: the newer one is where the shipment is handled.
    if (conversation.human_takeover or conversation.state == "handed_to_ops"
            or conversation.outcome == SUPERSEDED):
        await session.commit()
        return []

    # "writing" is only ever seen here if an earlier request died in the middle
    # of a TMS write. The outcome is still in `pending`, so go back to the
    # confirmation step: a yes sends the same write again, and its idempotency
    # key stops the TMS from applying it twice.
    if conversation.state == "writing":
        conversation.state = "awaiting_confirmation"

    # 3. Rules first; the LLM only when the rules cannot decide.
    parsed = rules.parse(text, today)
    if parsed.intent == "unclear" and not _is_answer_to_our_question(conversation):
        from_llm = await llm.parse_message(text, _known_pii(shipment), today)
        if from_llm is not None:
            parsed = from_llm
            _event(session, conversation.awb, "llm_fallback_used", {"intent": parsed.intent})

    # 4. Decide.
    if conversation.state == "closed":
        replies = _after_close(session, conversation, parsed)
    else:
        replies = await _decide(session, conversation, shipment, text, parsed, client, today, settings)

    await session.commit()
    return replies


async def _decide(session, conversation, shipment, text, parsed: Parsed, client, today,
                  settings: BrandSettings) -> list[Message]:
    intent = parsed.intent
    pending = dict(conversation.pending or {})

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
    # is handled below and never reaches the counter.
    if intent not in ("unclear", "confirm", "deny"):
        pending.pop("unclear_count", None)

    # "haan bhej do" / "yes, please deliver" parses as a re-attempt request with
    # no day or slot. While we wait for a yes on a delivery outcome, that is a yes,
    # but only when the message really starts with a yes-word. Anything else
    # ("don't deliver it") gets the read-back again instead of a write.
    if (conversation.state == "awaiting_confirmation" and intent == "reattempt"
            and parsed.day_offset is None and parsed.slot is None and pending.get("intent") != "rto"
            and _starts_with_yes(text)):
        intent = "confirm"

    if intent == "confirm" and conversation.state == "awaiting_confirmation":
        return await _write_outcome(session, conversation, shipment, pending, client, today)

    if intent == "deny" and conversation.state == "awaiting_confirmation":
        _set_pending(conversation, {})
        conversation.state = "collecting"
        return [_say(session, conversation, "denied")]

    # We asked for a landmark or a house number. Short free text is the answer,
    # even when the parser sees a slot or day word in it ("Morning Star School",
    # "Sunday market"). "No landmark" gets the question again.
    asking = pending.get("asking")
    if asking in ("landmark", "line1"):
        if intent == "deny":
            return [_say(session, conversation, f"ask_{asking}")]
        looks_like_a_name = intent == "reattempt" and len(text.split()) <= 4
        if intent in ("unclear", "off_topic") or looks_like_a_name:
            answer = Parsed(intent="address_update")
            if asking == "landmark":
                answer.landmark = LANDMARK_PREFIX.sub("", text).strip(" .,")
            else:
                answer.line1 = text.strip(" .,")
            return await _collect_address(session, conversation, pending, answer, client)

    # The brand has switched this action off: say so, collect nothing, stay open.
    if intent in ACTIONS and intent not in settings.allowed_actions:
        return _side_reply(session, conversation, shipment, "action_not_available", today)

    if intent == "reattempt":
        return _collect_reattempt(session, conversation, pending, parsed, today)

    if intent == "address_update":
        return await _collect_address(session, conversation, pending, parsed, client)

    if intent == "prepaid":
        _set_pending(conversation, {"intent": "prepaid"})
        conversation.state = "awaiting_confirmation"
        return [_ask_confirmation(session, conversation, shipment, today)]

    if intent == "rto":
        _set_pending(conversation, {"intent": "rto"})
        conversation.state = "awaiting_confirmation"
        return [_ask_confirmation(session, conversation, shipment, today)]

    # Not understood (or a bare yes/no that answers nothing).
    if conversation.state == "awaiting_confirmation":
        return [_ask_confirmation(session, conversation, shipment, today)]

    pending["unclear_count"] = pending.get("unclear_count", 0) + 1
    _set_pending(conversation, pending)
    if pending["unclear_count"] >= MAX_UNCLEAR_IN_A_ROW:
        return [hand_to_ops(session, conversation, reason="not_understood")]
    return [_say(session, conversation, "clarify")]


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

async def _collect_address(session, conversation, pending: dict, parsed: Parsed, client: TMSClient) -> list[Message]:
    if pending.get("intent") != "address_update":
        pending = {"intent": "address_update"}
    if parsed.line1:
        pending["line1"] = parsed.line1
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

    missing = [field for field in ("line1", "landmark", "pincode") if not pending.get(field)]
    if not missing:
        pending.pop("asking", None)
        _set_pending(conversation, pending)
        conversation.state = "awaiting_confirmation"
        return [_say(session, conversation, "confirm_address", line1=pending["line1"],
                     landmark=pending["landmark"], pincode=pending["pincode"])]

    if len(missing) == 3:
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
        return _say(session, conversation, "confirm_address", line1=pending["line1"],
                    landmark=pending["landmark"], pincode=pending["pincode"])
    if intent == "prepaid":
        return _say(session, conversation, "confirm_prepaid", amount=shipment.cod_amount or "")
    return _say(session, conversation, "confirm_rto")


async def _write_outcome(session, conversation, shipment, pending: dict, client, today) -> list[Message]:
    """The customer said yes. Write the outcome to the TMS and close."""
    intent = pending.get("intent")

    if intent == "reattempt":
        day = date.fromisoformat(pending["date"])
        if not dates.is_valid_reattempt_date(day, today):
            # The day rolled over while we waited for the yes: collect it again.
            return _collect_reattempt(session, conversation, pending, Parsed(intent="reattempt"), today)
        action = "reattempt"
        payload = {"date": pending["date"], "slot": pending["slot"], "note": "Rescheduled by the customer on chat"}
    elif intent == "address_update":
        action = "address"
        payload = {"line1": pending["line1"], "landmark": pending["landmark"], "pincode": pending["pincode"]}
    elif intent == "prepaid":
        action, payload = "payment-mode", {"mode": "prepaid"}
    elif intent == "rto":
        action, payload = "rto", {"reason": "Customer confirmed the return on chat"}
    else:
        conversation.state = "collecting"
        return [_say(session, conversation, "clarify")]

    # Save "writing" first, so a crash during the write is visible afterwards.
    conversation.state = "writing"
    await session.commit()
    # The conversation id is part of the idempotency key: a repeated yes sends
    # the same key again, a later conversation gets a key of its own.
    result = await execute_write(session, client, conversation.awb, action, payload, scope=conversation.id)

    if result.ok:
        _close(session, conversation, intent)
        if intent == "reattempt":
            return [_say(session, conversation, "done_reattempt", **_reattempt_values(conversation, pending, today))]
        if intent == "address_update":
            shipment.address_line1 = pending["line1"]
            shipment.landmark = pending["landmark"]
            shipment.pincode = pending["pincode"]
            return [_say(session, conversation, "done_address")]
        if intent == "prepaid":
            link = (result.response or {}).get("payment_link") or ""
            return [_say(session, conversation, "done_prepaid", link=link)]
        return [_say(session, conversation, "done_rto")]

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


# ---------------------------------------------------------------------------
# Opt-out, close, hand-over, reminder
# ---------------------------------------------------------------------------

async def _opt_out(session, conversation, client) -> list[Message]:
    """STOP: no confirmation question. Tell the TMS, confirm once, never message again."""
    await execute_write(session, client, conversation.awb, "opt-out", {}, scope=conversation.id)
    # Even if the TMS write failed, we honour the opt-out on our side. The failed
    # row stays in tms_writes so it can be retried.
    confirmation = _say(session, conversation, "opt_out_confirmed")
    _mark_opted_out(conversation)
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
    if parsed.intent in ("confirm", "unclear", "off_topic", "abuse"):
        return []                           # "thanks", "ok" and the like need no answer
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


# First words that make "... bhej do" / "... please deliver" a yes at the read-back.
YES_WORDS = ("yes", "yeah", "yep", "ok", "okay", "sure", "haan", "han", "ha", "ji", "theek", "thik", "sahi",
             "हाँ", "हां", "जी", "ठीक", "सही", "ஆம்", "ஆமா", "சரி")


def _starts_with_yes(text: str) -> bool:
    words = text.strip().lower().replace(",", " ").replace(".", " ").split()
    return bool(words) and words[0] in YES_WORDS


def _is_answer_to_our_question(conversation) -> bool:
    """True when we just asked for free text (a landmark or a house number)."""
    return (conversation.pending or {}).get("asking") in ("landmark", "line1")


def _reattempt_values(conversation, pending: dict, today: date) -> dict:
    day = date.fromisoformat(pending["date"])
    return {
        "day": templates.day_label(day, today, conversation.language),
        "slot": templates.slot_label(pending["slot"], conversation.language),
    }


def _customer_values(shipment, settings: BrandSettings) -> dict:
    # Tone is deliberately minimal: a "formal" brand greets the customer by
    # their full name, every other tone by their first name. We did not write
    # a second copy of every template for a second tone.
    full_name = (shipment.customer_name or "").strip()
    name = full_name if settings.tone == "formal" else full_name.split(" ")[0]
    return {"name": name, "brand": shipment.brand or "", "amount": shipment.cod_amount or ""}


def _known_pii(shipment) -> dict:
    """What pii.mask_text should hide before any LLM call."""
    return {
        "name": shipment.customer_name, "phone": shipment.customer_phone,
        "line1": shipment.address_line1, "landmark": shipment.landmark, "pincode": shipment.pincode,
    }
