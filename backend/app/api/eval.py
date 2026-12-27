"""Test hooks used by the graders. Enabled only when EVAL_HOOKS_ENABLED=true.

The paths and field names are a fixed contract; do not change them.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app import events
from app.agent import machine
from app.api.chat import clean_text, load_conversation
from app.db import get_session
from app.models import Shipment
from app.tms.client import TMSError, TMSUnavailable, get_client

router = APIRouter(prefix="/api/eval")


class StartRequest(BaseModel):
    awb: str
    tms_api_key: str


class MessageRequest(BaseModel):
    text: str


@router.post("/conversations")
async def start(body: StartRequest, session: AsyncSession = Depends(get_session)) -> dict:
    """Read the shipment's NDR from the TMS with the given key and start the conversation."""
    client = get_client(body.tms_api_key)
    try:
        ndr = await client.get_ndr(body.awb)
    except TMSError as exc:
        raise HTTPException(status_code=502, detail=f"TMS rejected the request: {exc.code}")
    except TMSUnavailable:
        raise HTTPException(status_code=503, detail="TMS is not reachable")
    if ndr is None:
        raise HTTPException(status_code=404, detail="No NDR found for this AWB")

    conversation, messages = await machine.start_conversation(session, ndr, body.tms_api_key)
    events.publish_conversation_changed(conversation.id, messages)     # live update for the console
    return {"conversation_id": conversation.id, "messages": [{"text": m.text} for m in messages]}


@router.post("/conversations/{conversation_id}/messages")
async def message(conversation_id: str, body: MessageRequest, session: AsyncSession = Depends(get_session)) -> dict:
    """Deliver one customer message. Returns after the agent has finished, including any TMS write."""
    # The same limits as the customer chat: at most 2,000 characters (422 beyond
    # that) and no NUL character. Without them one huge text would be parsed,
    # stored and sent back to the console in every list row.
    text = clean_text(body.text, allow_empty=True)
    conversation = await load_conversation(session, conversation_id)     # 404 if unknown
    shipment = await session.get(Shipment, conversation.awb)
    client = get_client(conversation.tms_api_key)     # the key this conversation started with

    replies = await machine.handle_customer_message(session, conversation, shipment, text, client)
    events.publish_conversation_changed(conversation.id, replies)
    return {"messages": [{"text": m.text} for m in replies]}
