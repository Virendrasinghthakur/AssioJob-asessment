"""Database tables.

Customer PII (name, phone, address) lives only here, in our own database.
It is masked in logs and in anything sent to the LLM.
"""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid4().hex


class Shipment(Base):
    """One NDR event, copied from the TMS."""
    __tablename__ = "shipments"

    awb: Mapped[str] = mapped_column(String(40), primary_key=True)
    ndr_id: Mapped[str | None] = mapped_column(String(40))
    brand: Mapped[str | None] = mapped_column(String(80))
    reason_code: Mapped[str] = mapped_column(String(40))
    payment_mode: Mapped[str | None] = mapped_column(String(20))
    cod_amount: Mapped[int | None] = mapped_column(Integer)
    customer_name: Mapped[str | None] = mapped_column(String(120))
    customer_phone: Mapped[str | None] = mapped_column(String(20))
    address_line1: Mapped[str | None] = mapped_column(Text)
    landmark: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(80))
    pincode: Mapped[str | None] = mapped_column(String(10))
    language_hint: Mapped[str | None] = mapped_column(String(10))   # preferred_language from the TMS
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tms_api_key: Mapped[str] = mapped_column(Text)                  # which TMS tenant this shipment belongs to
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    awb: Mapped[str] = mapped_column(ForeignKey("shipments.awb"), index=True)
    # opened, collecting, awaiting_confirmation, writing, closed, handed_to_ops, opted_out
    state: Mapped[str] = mapped_column(String(30), default="opened", index=True)
    language: Mapped[str] = mapped_column(String(10), default="en")       # en, hinglish, hi, ta
    # Final result: reattempt, address_update, prepaid, rto, opt_out, close_politely, no_reply
    outcome: Mapped[str | None] = mapped_column(String(30))
    # What we have collected so far and are waiting to confirm, e.g.
    # {"intent": "reattempt", "date": "2026-12-24", "slot": "morning"}
    pending: Mapped[dict] = mapped_column(JSON, default=dict)
    human_takeover: Mapped[bool] = mapped_column(Boolean, default=False)
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False)
    tms_api_key: Mapped[str] = mapped_column(Text)                        # later turns write with the same key
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_customer_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    sender: Mapped[str] = mapped_column(String(10))       # agent, customer, ops
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TimelineEvent(Base):
    """Everything that happened to a shipment, in order. detail is masked (no PII)."""
    __tablename__ = "timeline_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    awb: Mapped[str] = mapped_column(String(40), index=True)
    type: Mapped[str] = mapped_column(String(40))         # e.g. ndr_received, message_sent, tms_write_done
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TmsWrite(Base):
    """Outbox: one row per write we intend to make. A `done` row is never sent again."""
    __tablename__ = "tms_writes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    awb: Mapped[str] = mapped_column(String(40), index=True)
    action: Mapped[str] = mapped_column(String(20))       # reattempt, address, payment-mode, rto, opt-out
    payload: Mapped[dict] = mapped_column(JSON)
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(10), default="pending")   # pending, done, failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(40))
    response: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class BrandConfig(Base):
    """Per-brand settings (G2). A brand with no row gets the defaults."""
    __tablename__ = "brand_config"

    brand: Mapped[str] = mapped_column(String(80), primary_key=True)
    tone: Mapped[str] = mapped_column(String(20), default="friendly")    # friendly, formal
    allowed_actions: Mapped[list] = mapped_column(JSON, default=lambda: ["reattempt", "address_update", "prepaid", "rto"])
    languages: Mapped[list] = mapped_column(JSON, default=lambda: ["en", "hinglish", "hi", "ta"])
