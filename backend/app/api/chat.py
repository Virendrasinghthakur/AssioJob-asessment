"""Customer chat endpoints: what the WhatsApp-style web chat calls.

The conversation id in the URL is the customer's only "login": it is a random
32-character id sent to them in a link. Because of that these endpoints never
return the phone number or the stored address, only the chat itself.

All conversation logic lives in agent/machine.py; this file only translates
between HTTP and the state machine.
"""
import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import events
from app.agent import machine, quick_replies, rules
from app.db import get_session
from app.models import Conversation, Message, Shipment
from app.tms.client import get_client
from app.tms.limiter import RollingMinuteCap

router = APIRouter(prefix="/api/chat")

MAX_TEXT_LENGTH = 2000          # far longer than any real chat message
MESSAGES_PER_MINUTE = 20        # per conversation; nobody types that fast
KEEP_ALIVE_SECONDS = 20         # free hosting drops a stream that stays silent for long

# no-cache: a proxy must not store the stream. X-Accel-Buffering: tells nginx-style
# proxies to pass each event on at once instead of collecting them.
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


class MessageRequest(BaseModel):
    text: str


# ---------------------------------------------------------------------------
# Helpers shared with api/ops.py
# ---------------------------------------------------------------------------

def without_nul(text: str) -> str:
    """Remove NUL characters. Postgres refuses to store or compare a text that
    contains one, and the request would end as a 500."""
    return text.replace("\x00", "")


def clean_text(text: str, allow_empty: bool = False) -> str:
    """Trim the text and reject it if it is empty or too long.

    We raise the 422 ourselves (instead of using pydantic limits) so that
    `detail` is one readable sentence the frontend can show as it is.
    `allow_empty` is for the eval hook, which has always accepted an empty text.
    """
    text = without_nul(text).strip()
    if not text and not allow_empty:
        raise HTTPException(status_code=422, detail="The message is empty")
    if len(text) > MAX_TEXT_LENGTH:
        raise HTTPException(status_code=422, detail=f"The message is longer than {MAX_TEXT_LENGTH} characters")
    return text


async def load_conversation(session: AsyncSession, conversation_id: str) -> Conversation:
    # An id with a NUL character cannot exist, and Postgres would fail on the lookup.
    conversation = None if "\x00" in conversation_id else await session.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="No such conversation")
    return conversation


async def load_messages(session: AsyncSession, conversation_id: str) -> list[dict]:
    """Every message of one conversation, oldest first, in the API shape."""
    # The id is an auto-increment number, so id order is the order they were stored in.
    rows = await session.scalars(
        select(Message).where(Message.conversation_id == conversation_id).order_by(Message.id)
    )
    return [events.message_dict(message) for message in rows]


def format_sse(event: str, data: dict) -> str:
    """One server-sent event: a name line, a data line and an empty line."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


async def event_stream(channel: str, keep_alive_seconds: float = KEEP_ALIVE_SECONDS):
    """Yield everything published on `channel` as server-sent events, for ever.

    Lines that start with ":" are comments; browsers ignore them. We send one
    straight away (so the client knows the stream is open) and one whenever
    nothing happened for `keep_alive_seconds`.
    """
    queue = events.subscribe(channel)
    try:
        yield ": connected\n\n"
        while True:
            try:
                event, data = await asyncio.wait_for(queue.get(), timeout=keep_alive_seconds)
            except asyncio.TimeoutError:
                yield ": keep-alive\n\n"
                continue
            yield format_sse(event, data)
    finally:
        # Runs when the client disconnects (the server cancels this generator).
        events.unsubscribe(channel, queue)


def sse_response(channel: str) -> StreamingResponse:
    return StreamingResponse(event_stream(channel), media_type="text/event-stream", headers=SSE_HEADERS)


# ---------------------------------------------------------------------------
# Limit on customer messages
# ---------------------------------------------------------------------------

# One counter per conversation that wrote in the last minute. Each message can
# cost an LLM call from a small free quota, so a script must not send thousands.
# The graders' hooks (eval.py) do not use this: they are never limited.
_message_caps: dict[str, RollingMinuteCap] = {}


def check_message_rate(conversation_id: str, text: str) -> None:
    """Answer 429 when a conversation sends too many messages in a minute."""
    if rules.is_stop(text):
        return                  # STOP must always get through
    cap = _message_caps.get(conversation_id)
    if cap is None:
        # A new writer: first forget the counters nobody used in the last minute.
        for idle in [key for key, other in _message_caps.items() if other.is_idle()]:
            del _message_caps[idle]
        cap = _message_caps[conversation_id] = RollingMinuteCap(MESSAGES_PER_MINUTE)
    if not cap.allow():
        raise HTTPException(status_code=429, detail="Too many messages in a short time. Please wait a minute and try again")


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

async def _buttons(session: AsyncSession, conversation: Conversation, shipment: Shipment) -> list[str]:
    """The quick replies that fit the last question."""
    can_reattempt = True
    if conversation.state in ("opened", "collecting"):      # only here can a day button appear
        settings = await machine.load_brand_settings(session, shipment.brand)
        can_reattempt = "reattempt" in settings.allowed_actions
    return quick_replies.for_conversation(conversation, shipment.reason_code, can_reattempt)


@router.get("/{conversation_id}")
async def get_chat(conversation_id: str, session: AsyncSession = Depends(get_session)) -> dict:
    """The chat as the customer sees it when they open the link."""
    conversation = await load_conversation(session, conversation_id)
    shipment = await session.get(Shipment, conversation.awb)
    messages = await load_messages(session, conversation.id)
    return {
        "conversation_id": conversation.id,
        "state": conversation.state,
        "language": conversation.language,
        "brand": shipment.brand or "",
        "messages": messages,
        "quick_replies": await _buttons(session, conversation, shipment),
    }


@router.post("/{conversation_id}/messages")
async def post_message(conversation_id: str, body: MessageRequest,
                       session: AsyncSession = Depends(get_session)) -> dict:
    """Deliver one customer message. Returns once the agent has finished acting
    on it, including any write to the TMS."""
    text = clean_text(body.text)
    conversation = await load_conversation(session, conversation_id)
    check_message_rate(conversation.id, text)       # after the lookup, so made-up ids are not counted
    shipment = await session.get(Shipment, conversation.awb)
    client = get_client(conversation.tms_api_key)     # the key this conversation started with

    replies = await machine.handle_customer_message(session, conversation, shipment, text, client)
    events.publish_conversation_changed(conversation.id, replies)
    return {
        "messages": [events.message_dict(message) for message in replies],
        "state": conversation.state,      # lets the page lock the input once the chat is closed
        "quick_replies": await _buttons(session, conversation, shipment),
    }


@router.get("/{conversation_id}/events")
async def chat_events(conversation_id: str, session: AsyncSession = Depends(get_session)) -> StreamingResponse:
    """Live stream of new agent and ops messages for this chat (event `message`)."""
    await load_conversation(session, conversation_id)
    # The stream can stay open for hours. Give the database connection back
    # now, otherwise every open chat would hold one from the pool.
    await session.close()
    return sse_response(f"chat:{conversation_id}")
