"""Write a confirmed outcome to the TMS exactly once.

The problem: the TMS sometimes applies a write and then loses the response.
If we simply sent it again with a fresh request we could reschedule twice.

How we avoid that:
1. Every outcome gets an idempotency key made from the AWB, the action, the
   payload and the conversation that confirmed it. Sending the same outcome of
   the same conversation again gives the same key, and the TMS ignores a second
   request with a key it has already seen.
2. Before calling the TMS we save a row in `tms_writes` (the outbox) and commit.
   If we crash mid-call, the row is the evidence that a write was in flight.
3. A row marked `done` is never sent again.
4. If every try fails we do not know what happened, so we read the shipment
   and compare it with what we wanted.

A write that is still not settled after that is picked up by two jobs in
jobs.py, which use check_interrupted_write() and record_write_applied() below.
"""
import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import TimelineEvent, TmsWrite
from app.tms.client import TMSClient, TMSError, TMSUnavailable

log = logging.getLogger(__name__)

UNAVAILABLE = "UNAVAILABLE"    # our own error code: the TMS could not be reached
# The look at the shipment after an uncertain write. Short, because it comes on
# top of the time the write itself has already used (see client.py).
READ_BACK_TIMEOUT_SECONDS = 25.0

# The fields a normal write response has. When we confirm a write by reading the
# shipment instead, we keep the same fields so callers see one shape.
RESPONSE_FIELDS = ("awb", "status", "next_attempt", "address", "payment_mode", "payment_link", "opted_out")


@dataclass
class WriteResult:
    ok: bool
    response: dict | None      # the TMS write response (has payment_link, next_attempt ...)
    error_code: str | None     # TMS code such as BAD_DATE, NOT_SERVICEABLE, OPTED_OUT, or "UNAVAILABLE"


def idempotency_key(awb: str, action: str, payload: dict, scope: str) -> str:
    """sha256 of "awb|action|canonical JSON|scope".

    Canonical JSON sorts the keys and uses no spaces, so {"date", "slot"} and
    {"slot", "date"} give the same key. The payload is part of the key because
    the TMS looks at the key alone: the same key with a different payload would
    silently replay the old response (see docs/tms-notes.md, Idempotency).

    `scope` is the id of the conversation that confirmed the outcome. Without
    it, a later conversation that confirms an outcome written before (booked
    morning, changed to evening, changed back to morning) would get the old
    key, and neither we nor the TMS would apply it. The same holds for the same
    AWB under another TMS key, which is another tenant's shipment.
    """
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    text = f"{awb}|{action}|{canonical}|{scope}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def change_is_applied(action: str, payload: dict, shipment: dict) -> bool:
    """Does this GET /v1/shipments/{awb} body already show the change we wanted?"""
    if action == "reattempt":
        next_attempt = shipment.get("next_attempt") or {}     # null until one is scheduled
        return (next_attempt.get("date") == payload.get("date")
                and next_attempt.get("slot") == payload.get("slot"))

    if action == "address":
        address = shipment.get("address") or {}
        return (address.get("line1") == payload.get("line1")
                and str(address.get("pincode")) == str(payload.get("pincode")))

    if action == "payment-mode":
        # The link only appears after a switch to prepaid.
        return shipment.get("payment_mode") == "PREPAID_PENDING" or bool(shipment.get("payment_link"))

    if action == "rto":
        return shipment.get("status") == "RTO_CONFIRMED"

    if action == "opt-out":
        return shipment.get("opted_out") is True

    return False    # unknown action: never claim it was applied


async def execute_write(session: AsyncSession, client: TMSClient, awb: str,
                        action: str, payload: dict, scope: str) -> WriteResult:
    """Send one outcome to the TMS, once. Safe to call again for the same
    outcome of the same conversation (`scope` is the conversation id).

    Note: this commits the session, so anything else the caller has added to it
    is committed too.
    """
    key = idempotency_key(awb, action, payload, scope)

    # Step 1: already done? Then answer from our own table, no TMS call.
    row = await _find_row(session, key)
    if row is not None and row.status == "done":
        return WriteResult(ok=True, response=row.response, error_code=None)

    # Step 2: save our intent BEFORE calling the TMS, so a crash leaves evidence.
    if row is None:
        row = await _insert_row(session, awb, action, payload, key)
    row.status = "pending"
    row.error_code = None
    row.attempts += 1
    await session.commit()

    # Steps 3 and 4: call the TMS and work out what happened.
    result = await _send(client, awb, action, payload, key)

    row.status = "done" if result.ok else "failed"
    row.response = result.response
    row.error_code = result.error_code

    # Step 5: one timeline row per try, without PII.
    session.add(TimelineEvent(
        awb=awb,
        type="tms_write_done" if result.ok else "tms_write_failed",
        detail=_timeline_detail(action, payload, row.status, result.error_code),
    ))
    await session.commit()
    return result


async def _send(client: TMSClient, awb: str, action: str, payload: dict, key: str) -> WriteResult:
    """Call the TMS. Never raises for TMS problems; the result says what happened."""
    try:
        response = await client.write(awb, action, payload, key)
        return WriteResult(ok=True, response=response, error_code=None)
    except TMSError as exc:
        # 4xx: the TMS understood and said no (bad date, not serviceable, opted out).
        # Nothing was changed, and retrying the same payload would fail the same way.
        log.warning("TMS rejected %s for %s: %s", action, awb, exc.code)
        return WriteResult(ok=False, response=None, error_code=exc.code)
    except TMSUnavailable:
        # All tries failed. The write may still have been applied with the
        # response lost, so look at the shipment before deciding.
        log.warning("TMS write %s for %s got no answer, checking the shipment", action, awb)
        return await _verify_by_reading(client, awb, action, payload)


async def _verify_by_reading(client: TMSClient, awb: str, action: str, payload: dict) -> WriteResult:
    try:
        async with asyncio.timeout(READ_BACK_TIMEOUT_SECONDS):
            shipment = await client.get_shipment(awb)
    except (TMSUnavailable, TMSError, TimeoutError):
        # We cannot even read, so we still do not know whether the write was
        # applied. The row is marked `failed` and nothing sends it again by
        # itself (except an opt-out, see retry_opt_outs in jobs.py): the state
        # machine hands the conversation to ops, and a person checks the
        # shipment in the TMS.
        return WriteResult(ok=False, response=None, error_code=UNAVAILABLE)

    if change_is_applied(action, payload, shipment):
        response = {field: shipment.get(field) for field in RESPONSE_FIELDS}
        return WriteResult(ok=True, response=response, error_code=None)
    return WriteResult(ok=False, response=None, error_code=UNAVAILABLE)


async def check_interrupted_write(client: TMSClient, awb: str, action: str, payload: dict) -> WriteResult:
    """Was a write that never finished applied after all? Only reads the TMS, never writes.

    ok=True comes with the shipment's present state in the shape of a write
    response. ok=False means "not there, or we could not find out".
    """
    return await _verify_by_reading(client, awb, action, payload)


async def record_write_applied(session: AsyncSession, awb: str, action: str, payload: dict,
                               scope: str, response: dict) -> None:
    """Mark the outbox row of an interrupted write as done, because the TMS shows
    the change. Does not commit: the caller saves it together with the conversation."""
    row = await _find_row(session, idempotency_key(awb, action, payload, scope))
    if row is None or row.status == "done":
        return                  # nothing to correct, and the timeline already has its event
    row.status = "done"
    row.response = response
    row.error_code = None
    session.add(TimelineEvent(awb=awb, type="tms_write_done",
                              detail=_timeline_detail(action, payload, "done", None)))


async def _find_row(session: AsyncSession, key: str) -> TmsWrite | None:
    found = await session.execute(select(TmsWrite).where(TmsWrite.idempotency_key == key))
    return found.scalar_one_or_none()


async def _insert_row(session: AsyncSession, awb: str, action: str, payload: dict, key: str) -> TmsWrite:
    """Insert the outbox row. If another request inserted the same key a moment
    ago, the unique constraint rejects ours and we use theirs instead."""
    row = TmsWrite(awb=awb, action=action, payload=payload, idempotency_key=key,
                   status="pending", attempts=0)
    try:
        # A savepoint, so a rejected insert does not undo the caller's other work.
        async with session.begin_nested():
            session.add(row)
            await session.flush()
        return row
    except IntegrityError:
        return await _find_row(session, key)


def _timeline_detail(action: str, payload: dict, status: str, error_code: str | None) -> dict:
    """What we keep in the timeline. No address line or landmark: the timeline must not hold PII."""
    detail = {"action": action, "status": status, "error_code": error_code}
    if action == "reattempt":
        detail["date"] = payload.get("date")
        detail["slot"] = payload.get("slot")
    if action == "address":
        detail["pincode"] = _mask_pincode(payload.get("pincode"))
    return detail


def _mask_pincode(pincode) -> str:
    """ "400013" -> "4000**". The first digits show the area, which is enough for ops."""
    text = str(pincode or "")
    return text[:4] + "**"
