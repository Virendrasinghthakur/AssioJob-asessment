"""Ops console endpoints: the live list, one conversation, human takeover,
metrics, the "simulate an NDR" button and the per-brand settings.

Two rules run through this file:
- The raw phone number is never returned; the console only sees the last four digits.
- The database is remote, so every screen is built from a few SQL statements,
  never from one query per row.
"""
import time
from collections import deque
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import config, events
from app.agent import machine, templates
from app.api.chat import MessageRequest, clean_text, load_conversation, load_messages, sse_response, without_nul
from app.db import get_session
from app.models import BrandConfig, Conversation, Message, Shipment, TimelineEvent, TmsWrite, utcnow
from app.safety import guard, pii
from app.tms.client import TMSError, TMSUnavailable, get_client

router = APIRouter(prefix="/api/ops")

RESCUED_OUTCOMES = ("reattempt", "address_update", "prepaid")     # the parcel still gets delivered
RESOLVED_OUTCOMES = RESCUED_OUTCOMES + ("rto",)                   # the customer gave a clear answer
IN_PROGRESS_STATES = ("opened", "collecting", "awaiting_confirmation", "writing")
REASON_CODES = ("CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED",
                "CUSTOMER_REFUSED", "COD_NOT_READY")
SIMULATE_LANGUAGES = ("en", "hi", "ta")                           # what the TMS accepts as preferred_language
TONES = ("friendly", "formal")
ACTIONS = ("reattempt", "address_update", "prepaid", "rto")
LANGUAGES = ("en", "hinglish", "hi", "ta")
# What a person on the desk may record when they finish a chat. `opt_out` is missing on
# purpose: only the customer's own STOP opts them out, and that also writes to the TMS.
DESK_OUTCOMES = ("reattempt", "address_update", "prepaid", "rto", "no_reply", "close_politely")
MAX_NOTE_LENGTH = 500
OPEN_QUICKLY_MINUTES = 30               # the client's target: reach the customer within 30 minutes
MAX_PER_PAGE = 100
LAST_MESSAGE_PREVIEW_LENGTH = 200       # the list shows one line per conversation, not whole messages

# "Simulate an NDR" needs no login, and every call creates a permanent NDR in the
# sandbox and uses the rate limiter that real customer writes wait on.
# So the whole process allows only a few per minute.
SIMULATIONS_PER_MINUTE = 10
_simulation_times: deque[float] = deque()       # when the last few simulations happened (time.monotonic)


class SimulateRequest(BaseModel):
    reason_code: str
    language: str | None = None


class BrandConfigRequest(BaseModel):
    tone: str
    allowed_actions: list[str]
    languages: list[str]


class ResolveRequest(BaseModel):
    outcome: str
    note: str | None = None


# ---------------------------------------------------------------------------
# Building a ConversationSummary
# ---------------------------------------------------------------------------

def _latest_message():
    """A subquery with one row per conversation: its newest message.

    row_number() numbers the messages of each conversation from the newest
    (1) to the oldest; we keep number 1. This way the whole list needs one
    statement instead of one extra query per conversation.
    """
    ranked = select(
        Message.conversation_id,
        # left(): only the start of the text leaves the database. The list shows
        # one line, and a very long message would be sent with every row.
        func.left(Message.text, LAST_MESSAGE_PREVIEW_LENGTH).label("text"),
        Message.created_at,
        func.row_number().over(partition_by=Message.conversation_id, order_by=Message.id.desc()).label("position"),
    ).subquery()
    return (
        select(ranked.c.conversation_id, ranked.c.text, ranked.c.created_at)
        .where(ranked.c.position == 1)
        .subquery("latest")
    )


def _summary_query(latest):
    """Conversation + its shipment + its newest message (if it has one)."""
    return (
        select(Conversation, Shipment, latest.c.text, latest.c.created_at)
        .join(Shipment, Shipment.awb == Conversation.awb)
        .outerjoin(latest, latest.c.conversation_id == Conversation.id)
    )


def _summary(conversation: Conversation, shipment: Shipment, last_text, last_at) -> dict:
    """The `ConversationSummary` shape from docs/contracts.md."""
    return {
        "id": conversation.id,
        "awb": conversation.awb,
        "brand": shipment.brand or "",
        "reason_code": shipment.reason_code,
        "state": conversation.state,
        "outcome": conversation.outcome,
        "language": conversation.language,
        "human_takeover": conversation.human_takeover,
        "opted_out": conversation.opted_out,
        "customer_name": shipment.customer_name or "",
        "customer_phone_masked": pii.mask_phone(shipment.customer_phone),
        "city": shipment.city or "",
        "last_message": last_text,
        "last_message_at": last_at.isoformat() if last_at else None,
        "created_at": conversation.created_at.isoformat(),
        "resolved_at": conversation.resolved_at.isoformat() if conversation.resolved_at else None,
    }


async def _load_summary(session: AsyncSession, conversation_id: str) -> tuple[dict, Shipment]:
    """One conversation as a summary, plus its shipment row. 404 if unknown."""
    query = _summary_query(_latest_message()).where(Conversation.id == conversation_id)
    # An id with a NUL character cannot exist, and Postgres would fail on the lookup.
    row = None if "\x00" in conversation_id else (await session.execute(query)).first()
    if row is None:
        raise HTTPException(status_code=404, detail="No such conversation")
    conversation, shipment, last_text, last_at = row
    return _summary(conversation, shipment, last_text, last_at), shipment


# ---------------------------------------------------------------------------
# List and detail
# ---------------------------------------------------------------------------

def _needs_person():
    """The agent gave up, or somebody on the desk has the chat. Never after an opt-out."""
    return and_(
        or_(Conversation.state == "handed_to_ops", Conversation.human_takeover.is_(True)),
        Conversation.opted_out.is_(False),
    )


def _view_condition(view: str):
    """The WHERE condition behind each tab above the list."""
    return {
        "needs_person": _needs_person(),
        "in_progress": and_(Conversation.state.in_(IN_PROGRESS_STATES), Conversation.human_takeover.is_(False)),
        "rescued": Conversation.outcome.in_(RESCUED_OUTCOMES),
    }[view]


def _list_conditions(state, reason_code, language, brand, q, view=None, outcome=None) -> list:
    """The WHERE conditions for the filters that were actually given."""
    conditions = []
    if view:
        conditions.append(_view_condition(view))
    if outcome:
        conditions.append(Conversation.outcome == outcome)
    if state:
        conditions.append(Conversation.state == state)
    if reason_code:
        conditions.append(Shipment.reason_code == reason_code)
    if language:
        conditions.append(Conversation.language == language)
    if brand:
        # icontains = case-insensitive "contains"; autoescape stops a typed % or _ acting as a wildcard.
        conditions.append(Shipment.brand.icontains(brand, autoescape=True))
    if q:
        conditions.append(or_(
            Shipment.customer_name.icontains(q, autoescape=True),
            Shipment.awb.icontains(q, autoescape=True),
            Shipment.brand.icontains(q, autoescape=True),
            Shipment.city.icontains(q, autoescape=True),     # the search box offers "name, AWB, city"
        ))
    return conditions


@router.get("/conversations")
async def list_conversations(
    state: str | None = None,
    reason_code: str | None = None,
    language: str | None = None,
    brand: str | None = None,
    q: str | None = None,
    view: Literal["needs_person", "in_progress", "rescued"] | None = None,
    outcome: str | None = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=1, le=MAX_PER_PAGE),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """The live list: newest activity first, conversations without messages last."""
    # Postgres fails on a NUL character in a text it has to compare, so drop it from every typed filter.
    state, reason_code, language, brand, q, outcome = (
        without_nul(value) if value else value
        for value in (state, reason_code, language, brand, q, outcome)
    )
    conditions = _list_conditions(state, reason_code, language, brand, q, view, outcome)

    count_query = (
        select(func.count())
        .select_from(Conversation)
        .join(Shipment, Shipment.awb == Conversation.awb)
        .where(*conditions)
    )
    total = await session.scalar(count_query)

    latest = _latest_message()
    page_query = (
        _summary_query(latest)
        .where(*conditions)
        # The second key keeps the order stable when two rows tie or have no message.
        .order_by(latest.c.created_at.desc().nulls_last(), Conversation.created_at.desc(), Conversation.id)
        .limit(per_page)
        .offset((page - 1) * per_page)
    )
    rows = await session.execute(page_query)
    return {
        "data": [_summary(*row) for row in rows],
        "total": total,
        "page": page,
        "per_page": per_page,
    }


def _shipment_dict(shipment: Shipment) -> dict:
    # The address is shown: the desk needs it to judge an address correction.
    return {
        "awb": shipment.awb,
        "brand": shipment.brand or "",
        "reason_code": shipment.reason_code,
        "payment_mode": shipment.payment_mode or "",
        "cod_amount": shipment.cod_amount,
        "address_line1": shipment.address_line1 or "",
        "landmark": shipment.landmark,
        "city": shipment.city or "",
        "pincode": shipment.pincode or "",
        "customer_name": shipment.customer_name or "",
        "customer_phone_masked": pii.mask_phone(shipment.customer_phone),
    }


def _timeline_dict(event: TimelineEvent) -> dict:
    # Details are stored masked already; masking again costs nothing and
    # protects the console if some writer ever forgets.
    return {
        "id": str(event.id),
        "type": event.type,
        "detail": pii.safe_detail(event.detail or {}),
        "created_at": event.created_at.isoformat(),
    }


def _tms_write_dict(write: TmsWrite) -> dict:
    # `response` (the raw TMS answer) is left out on purpose: it repeats the
    # customer's details and the console has no use for it.
    return {
        "id": str(write.id),
        "action": write.action,
        "status": write.status,
        "payload": write.payload,
        "attempts": write.attempts,
        "error_code": write.error_code,
        "updated_at": write.updated_at.isoformat(),
    }


@router.get("/conversations/{conversation_id}")
async def get_conversation(conversation_id: str, session: AsyncSession = Depends(get_session)) -> dict:
    """Everything the console shows for one conversation."""
    summary, shipment = await _load_summary(session, conversation_id)
    timeline = await session.scalars(
        select(TimelineEvent).where(TimelineEvent.awb == shipment.awb).order_by(TimelineEvent.id)
    )
    writes = list(await session.scalars(
        select(TmsWrite).where(TmsWrite.awb == shipment.awb).order_by(TmsWrite.id)
    ))
    shipment_view = _shipment_dict(shipment)
    # The shipment row keeps the payment mode of the NDR event. Once a switch to
    # prepaid is written, show the status the TMS itself uses for it. Only writes made since
    # this conversation started count: the same AWB may have had an earlier one.
    started = datetime.fromisoformat(summary["created_at"])
    if any(write.action == "payment-mode" and write.status == "done" and write.updated_at >= started for write in writes):
        shipment_view["payment_mode"] = "PREPAID_PENDING"
    return {
        "conversation": summary,
        "shipment": shipment_view,
        "messages": await load_messages(session, conversation_id),
        "timeline": [_timeline_dict(event) for event in timeline],
        "tms_writes": [_tms_write_dict(write) for write in writes],
    }


# ---------------------------------------------------------------------------
# Human takeover
# ---------------------------------------------------------------------------

@router.post("/conversations/{conversation_id}/takeover")
async def takeover(conversation_id: str, session: AsyncSession = Depends(get_session)) -> dict:
    """A person takes the chat. The agent stays silent from now on (see machine.py)."""
    conversation = await load_conversation(session, conversation_id)
    if conversation.opted_out:
        raise HTTPException(status_code=409, detail="This customer has opted out and must not be contacted")
    if not conversation.human_takeover:       # pressing the button twice adds no second event
        conversation.human_takeover = True
        session.add(TimelineEvent(awb=conversation.awb, type="human_takeover", detail={}))
        await session.commit()
        events.publish_conversation_changed(conversation.id)
    summary, _ = await _load_summary(session, conversation_id)
    return summary


@router.post("/conversations/{conversation_id}/release")
async def release(conversation_id: str, session: AsyncSession = Depends(get_session)) -> dict:
    """Give the chat back to the agent.

    Only the flag changes. A conversation in state `handed_to_ops` stays there:
    the agent gave up on it, so it still needs a person.
    """
    conversation = await load_conversation(session, conversation_id)
    if conversation.human_takeover:
        conversation.human_takeover = False
        session.add(TimelineEvent(awb=conversation.awb, type="human_release", detail={}))
        await session.commit()
        events.publish_conversation_changed(conversation.id)
    summary, _ = await _load_summary(session, conversation_id)
    return summary


@router.post("/conversations/{conversation_id}/messages")
async def send_ops_message(conversation_id: str, body: MessageRequest,
                           session: AsyncSession = Depends(get_session)) -> dict:
    """A message typed by a person on the desk, shown to the customer as sender `ops`."""
    text = clean_text(body.text)
    conversation = await load_conversation(session, conversation_id)
    if conversation.opted_out:
        raise HTTPException(status_code=409, detail="This customer has opted out and must not be contacted")
    if not conversation.human_takeover:
        raise HTTPException(status_code=409, detail="Take over the conversation before sending a message")

    # The client's rule applies to people too: nobody promises money on this channel.
    try:
        guard.check_outgoing(text)
    except guard.PromiseViolation:
        raise HTTPException(
            status_code=422,
            detail="Messages must not mention refunds, discounts, cashback, offers or compensation, "
                   "or say that the customer does not have to pay",
        )

    message = Message(conversation_id=conversation.id, sender="ops", text=text)
    session.add(message)
    # The text itself stays out of the timeline: it can contain personal details.
    session.add(TimelineEvent(awb=conversation.awb, type="ops_message_sent", detail={}))
    await session.commit()
    events.publish_conversation_changed(conversation.id, [message])     # reaches the customer's open chat
    return events.message_dict(message)


def _timeline_note(note: str, shipment: Shipment) -> dict:
    """The part of the `ops_resolved` detail that comes from the desk's free note.

    The timeline holds no personal data. Details we know are masked. If what is left
    may still name somebody, the text is dropped and we only say that there was a note.
    """
    if not note:
        return {}
    known = {"name": shipment.customer_name, "phone": shipment.customer_phone, "line1": shipment.address_line1,
             "landmark": shipment.landmark, "pincode": shipment.pincode}
    masked, _ = pii.mask_text(note, known)
    return {"note_withheld": True} if pii.still_looks_personal(masked) else {"note": masked}


@router.post("/conversations/{conversation_id}/resolve")
async def resolve(conversation_id: str, body: ResolveRequest, session: AsyncSession = Depends(get_session)) -> dict:
    """The desk finishes a chat and records how it ended.

    This only RECORDS what the person did. It never writes to the TMS: the desk
    makes the change there first.
    """
    if body.outcome not in DESK_OUTCOMES:
        raise HTTPException(status_code=422, detail=f"outcome must be one of: {', '.join(DESK_OUTCOMES)}")
    note = without_nul(body.note or "").strip()
    if len(note) > MAX_NOTE_LENGTH:
        raise HTTPException(status_code=422, detail=f"The note is longer than {MAX_NOTE_LENGTH} characters")

    conversation = await load_conversation(session, conversation_id)
    # Lock the row and read it again, so two clicks (or a STOP arriving now) cannot both
    # act on what the chat looked like a moment ago.
    await session.refresh(conversation, with_for_update=True)
    if conversation.opted_out:
        raise HTTPException(status_code=409, detail="This customer has opted out, so the chat has already ended")
    if conversation.state == "closed":      # a superseded conversation is always closed too
        raise HTTPException(status_code=409, detail="This conversation is already closed")
    if conversation.state == "writing":
        raise HTTPException(status_code=409, detail="A change is being written to the TMS, please wait a moment and try again")
    if not (conversation.human_takeover or conversation.state == "handed_to_ops"):
        raise HTTPException(status_code=409, detail="Take over the conversation before recording an outcome")

    shipment = await session.get(Shipment, conversation.awb)
    conversation.state = "closed"
    conversation.outcome = body.outcome
    conversation.resolved_at = utcnow()
    conversation.pending = {}
    conversation.human_takeover = False
    session.add(TimelineEvent(awb=conversation.awb, type="ops_resolved",
                              detail={"outcome": body.outcome, **_timeline_note(note, shipment)}))
    await session.commit()
    events.publish_conversation_changed(conversation.id)
    summary, _ = await _load_summary(session, conversation_id)
    return summary


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

def _not_superseded():
    """Leave out conversations that were closed only because a newer one for the
    same shipment replaced them. Counting both would count one shipment twice
    and push the rescued percentage down.

    `is_distinct_from` is used instead of `!=` because most outcomes are NULL
    (still open), and in SQL `NULL != 'superseded'` is not true.
    """
    return Conversation.outcome.is_distinct_from("superseded")


def _contacted():
    """The customer wrote at least once, or the desk prepared an invite with the chat link.

    Our own opening message does not count: it is created with the conversation,
    and nobody may ever have opened the link. Timeline rows are keyed by AWB, so the
    invite stores the conversation id in its detail; an invite for an earlier
    conversation of the same shipment does not count for this one.
    """
    customer_wrote = (
        select(Message.id)
        .where(Message.conversation_id == Conversation.id, Message.sender == "customer")
        .exists()
    )
    invited = (
        select(TimelineEvent.id)
        .where(
            TimelineEvent.awb == Conversation.awb,
            TimelineEvent.type == "chat_invite_prepared",
            TimelineEvent.detail["conversation_id"].as_string() == Conversation.id,
        )
        .exists()
    )
    return or_(customer_wrote, invited)


def _count_conversations(*conditions):
    """A scalar subquery: how many conversations match the conditions."""
    return select(func.count()).select_from(Conversation).where(*conditions).scalar_subquery()


def _totals_query():
    """All the single numbers in one statement (one round trip to the database)."""
    llm_calls = (
        select(func.count())
        .select_from(TimelineEvent)
        # A failed call was still made (and may be billed), so it counts too.
        .where(TimelineEvent.type.in_(("llm_fallback_used", "llm_fallback_failed")))
        .scalar_subquery()
    )
    # percentile_cont(0.5) is Postgres's median. "epoch" turns the time difference into seconds.
    seconds_to_resolve = func.extract("epoch", Conversation.resolved_at - Conversation.created_at)
    median_seconds = (
        select(func.percentile_cont(0.5).within_group(seconds_to_resolve))
        .where(Conversation.outcome.in_(RESOLVED_OUTCOMES), Conversation.resolved_at.is_not(None))
        .scalar_subquery()
    )
    return select(
        _count_conversations(_not_superseded()).label("total"),
        _count_conversations(_not_superseded(), _contacted()).label("contacted"),
        # Only contacted chats, so that rescued_pct can never pass 100. A chat the desk
        # settled by phone, with no customer message and no invite, is rescued but not contacted.
        _count_conversations(Conversation.outcome.in_(RESCUED_OUTCOMES), _contacted()).label("rescued_contacted"),
        _count_conversations(_needs_person()).label("handed_to_ops"),
        _count_conversations(Conversation.opted_out.is_(True)).label("opted_out"),
        llm_calls.label("llm_calls"),
        median_seconds.label("median_seconds"),
    )


def _opening_speed_query():
    """How long after the failed delivery attempt the chat was opened: median, and how many were quick.

    Only rows that have both times count. The shipment row holds the latest attempt of
    its AWB, so a chat older than that attempt belongs to an earlier one and is left out.
    """
    seconds_to_open = func.extract("epoch", Conversation.created_at - Shipment.attempted_at)
    return (
        select(
            func.count().label("measured"),
            func.count().filter(seconds_to_open <= OPEN_QUICKLY_MINUTES * 60).label("quick"),
            func.percentile_cont(0.5).within_group(seconds_to_open).label("median_seconds"),
        )
        .select_from(Conversation)
        .join(Shipment, Shipment.awb == Conversation.awb)
        .where(_not_superseded(), Conversation.created_at >= Shipment.attempted_at)     # NULL never matches
    )


def _minutes(seconds) -> float | None:
    return round(float(seconds) / 60, 1) if seconds is not None else None


def _cost_per_rescued(contacted: int, llm_calls: int, rescued: int) -> float | None:
    """Rupees spent (channel fee per contacted chat + LLM calls) per rescued parcel."""
    if rescued == 0:
        return None
    spent = contacted * config.CHANNEL_COST_PER_CONVERSATION_INR + llm_calls * config.LLM_COST_PER_CALL_INR
    return round(spent / rescued, 2)


@router.get("/metrics")
async def metrics(session: AsyncSession = Depends(get_session)) -> dict:
    totals = (await session.execute(_totals_query())).one()
    opening = (await session.execute(_opening_speed_query())).one()

    outcome_rows = await session.execute(
        select(Conversation.outcome, func.count())
        .where(Conversation.outcome.is_not(None))
        .group_by(Conversation.outcome)
    )
    by_outcome = {outcome: count for outcome, count in outcome_rows}     # the only place `superseded` is counted

    reason_rows = await session.execute(
        select(Shipment.reason_code, func.count())
        .select_from(Conversation)
        .join(Shipment, Shipment.awb == Conversation.awb)
        .where(_not_superseded())
        .group_by(Shipment.reason_code)
    )
    by_reason = {reason: count for reason, count in reason_rows}

    resolved = sum(by_outcome.get(outcome, 0) for outcome in RESOLVED_OUTCOMES)
    rescued = sum(by_outcome.get(outcome, 0) for outcome in RESCUED_OUTCOMES)
    contacted = totals.contacted
    return {
        "total": totals.total,
        "chats_opened": totals.total,       # the same number under a name that says what it is
        "contacted": contacted,
        "resolved": resolved,
        "rescued": rescued,
        "rescued_pct": round(100 * totals.rescued_contacted / contacted, 1) if contacted else 0,
        "handed_to_ops": totals.handed_to_ops,
        "opted_out": totals.opted_out,
        "median_minutes_to_resolve": _minutes(totals.median_seconds),
        "median_minutes_to_open": _minutes(opening.median_seconds),
        "opened_within_30_min_pct": round(100 * opening.quick / opening.measured, 1) if opening.measured else None,
        "by_outcome": by_outcome,
        "by_reason": by_reason,
        "cost_per_rescued_inr": _cost_per_rescued(contacted, totals.llm_calls, rescued),
    }


# ---------------------------------------------------------------------------
# Live updates
# ---------------------------------------------------------------------------

@router.get("/events")
async def ops_events() -> StreamingResponse:
    """Stream of `conversation` events ({"id": ...}); the console refetches that conversation."""
    return sse_response("ops")


# ---------------------------------------------------------------------------
# Invite: the text that carries the chat link to the customer
# ---------------------------------------------------------------------------

@router.post("/conversations/{conversation_id}/invite")
async def prepare_invite(conversation_id: str, session: AsyncSession = Depends(get_session)) -> dict:
    """The invite text with the chat link, in the conversation's language.

    We only prepare the text; a person on the desk sends it. There is no SMS or
    WhatsApp account behind this, so the timeline says "prepared", never "sent".
    """
    conversation = await load_conversation(session, conversation_id)
    if conversation.opted_out:
        raise HTTPException(status_code=409, detail="This customer has opted out and must not be contacted")
    if conversation.state == "closed":
        raise HTTPException(status_code=409, detail="This conversation is closed, so there is nothing to invite the customer to")

    shipment = await session.get(Shipment, conversation.awb)
    link = f"{config.CHAT_BASE_URL}/chat/{conversation.id}"
    # The brand comes from the TMS, so it gets the same check as in the agent's
    # own messages: a "brand" that is a link or a promise is left out.
    brand = machine.safe_to_show(shipment.brand, digits_allowed=True)
    text = templates.render("chat_invite", conversation.language, brand=brand, link=link)
    # The guard reads the wording without the link: a web address is not a promise,
    # but its letters could match one by accident.
    guard.check_outgoing(templates.render("chat_invite", conversation.language, brand=brand, link=""))

    session.add(TimelineEvent(awb=conversation.awb, type="chat_invite_prepared",
                              detail={"conversation_id": conversation.id}))       # the metrics need to know which chat
    await session.commit()
    events.publish_conversation_changed(conversation.id)
    return {"text": text, "link": link}


# ---------------------------------------------------------------------------
# Simulate an NDR (demo button)
# ---------------------------------------------------------------------------

def _simulation_allowed(now: float) -> bool:
    """True, and the call is counted, if fewer than SIMULATIONS_PER_MINUTE
    simulations happened in the 60 seconds before `now`."""
    while _simulation_times and now - _simulation_times[0] >= 60:
        _simulation_times.popleft()             # older than a minute: no longer counts
    if len(_simulation_times) >= SIMULATIONS_PER_MINUTE:
        return False
    _simulation_times.append(now)
    return True


@router.post("/simulate-ndr")
async def simulate_ndr(body: SimulateRequest, session: AsyncSession = Depends(get_session)) -> dict:
    """Create a test NDR in the TMS sandbox and open a conversation for it."""
    # The sandbox accepts anything, so we check the values here.
    if body.reason_code not in REASON_CODES:
        raise HTTPException(status_code=422, detail=f"reason_code must be one of: {', '.join(REASON_CODES)}")
    if body.language is not None and body.language not in SIMULATE_LANGUAGES:
        raise HTTPException(status_code=422, detail=f"language must be one of: {', '.join(SIMULATE_LANGUAGES)}, or left empty")
    if not config.TMS_API_KEY:
        raise HTTPException(status_code=503, detail="TMS_API_KEY is not set on the server")
    # Checked last, so a request with bad values does not use up the allowance.
    if not _simulation_allowed(time.monotonic()):
        raise HTTPException(status_code=429, detail="Too many simulated NDRs in the last minute, please wait and try again")

    client = get_client(config.TMS_API_KEY)
    try:
        ndr = await client.create_test_ndr(body.reason_code, body.language)
    except TMSError as exc:
        raise HTTPException(status_code=502, detail=f"TMS rejected the request: {exc.code}")
    except TMSUnavailable:
        raise HTTPException(status_code=503, detail="TMS is not reachable, please try again")

    conversation, messages = await machine.start_conversation(session, ndr, config.TMS_API_KEY)
    events.publish_conversation_changed(conversation.id, messages)
    return {"conversation_id": conversation.id, "awb": conversation.awb}


# ---------------------------------------------------------------------------
# Brand settings (G2)
# ---------------------------------------------------------------------------

def _brand_config_dict(row: BrandConfig) -> dict:
    return {"brand": row.brand, "tone": row.tone, "allowed_actions": row.allowed_actions, "languages": row.languages}


def _check_brand_config(body: BrandConfigRequest) -> None:
    if body.tone not in TONES:
        raise HTTPException(status_code=422, detail=f"tone must be one of: {', '.join(TONES)}")
    # With no action at all the agent could talk but never fix a delivery, so an empty list is refused.
    if not body.allowed_actions or not set(body.allowed_actions) <= set(ACTIONS):
        raise HTTPException(status_code=422, detail=f"allowed_actions needs at least one of: {', '.join(ACTIONS)}")
    if not body.languages or not set(body.languages) <= set(LANGUAGES):
        raise HTTPException(status_code=422, detail=f"languages needs at least one of: {', '.join(LANGUAGES)}")


def _in_standard_order(chosen: list[str], standard: tuple[str, ...]) -> list[str]:
    """Drop duplicates and store the values in one fixed order."""
    return [value for value in standard if value in chosen]


@router.get("/brands")
async def list_brands(session: AsyncSession = Depends(get_session)) -> dict:
    """Every brand that has a shipment. Settings are looked up by the exact name,
    so the settings page offers these instead of a free text box."""
    names = await session.scalars(select(Shipment.brand).where(Shipment.brand.is_not(None)).distinct())
    return {"data": sorted((name for name in names if name), key=str.lower)}


@router.get("/brand-config")
async def list_brand_config(session: AsyncSession = Depends(get_session)) -> dict:
    # Sort on the lower-cased name: plain ORDER BY depends on the database's collation,
    # so "boAt" and "Wakefit" came out in a different order on Neon and on local Postgres.
    rows = await session.scalars(select(BrandConfig).order_by(func.lower(BrandConfig.brand), BrandConfig.brand))
    return {"data": [_brand_config_dict(row) for row in rows]}


@router.put("/brand-config/{brand}")
async def put_brand_config(brand: str, body: BrandConfigRequest,
                           session: AsyncSession = Depends(get_session)) -> dict:
    """Create the settings for a brand, or replace them if they exist."""
    brand = without_nul(brand).strip()
    if not brand or len(brand) > 80:
        raise HTTPException(status_code=422, detail="brand must be 1 to 80 characters")
    _check_brand_config(body)

    row = await session.get(BrandConfig, brand)
    if row is None:
        row = BrandConfig(brand=brand)
        session.add(row)
    row.tone = body.tone
    row.allowed_actions = _in_standard_order(body.allowed_actions, ACTIONS)
    row.languages = _in_standard_order(body.languages, LANGUAGES)
    await session.commit()
    return _brand_config_dict(row)
