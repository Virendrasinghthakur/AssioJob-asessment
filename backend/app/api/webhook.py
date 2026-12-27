"""Webhook: the TMS tells us about a new NDR straight away.

The webhook is only a speed-up. The TMS team said it drops events, so the poller
in jobs.py stays the source of truth: anything missed here is picked up by the
next sweep. That is also why a failed lookup below answers 200 and moves on.

Who may call it: the TMS signs nothing, so we cannot prove a request is from it.
If WEBHOOK_SECRET is set, the caller must send it, either in the URL we register
(`/api/webhook/ndr?token=...`) or in the header X-Webhook-Secret. The access log
drops query strings (main.py), so the token is not logged.

The real `ndr.created` payload is still unknown (docs/tms-notes.md), so several
likely shapes are accepted and the top-level keys of each payload are logged.
"""
import asyncio
import hmac
import logging
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select

from app import config, db, jobs
from app.models import Conversation
from app.tms.client import TMSError, TMSUnavailable, get_client
from app.tms.limiter import RollingMinuteCap

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/webhook")

# Keys under which the NDR may be wrapped, e.g. {"event": "ndr.created", "data": {...}}.
WRAPPER_KEYS = ("data", "ndr", "payload")
# The fetch shares the rate limiter with the poller and could wait behind a
# sweep. The TMS must get its answer quickly, so we give up after this long.
FETCH_TIMEOUT_SECONDS = 10
# TMS lookups a flood of webhook calls may cause per minute. They share 25
# requests a minute with the poller and with customers' confirmed writes. A real
# burst above this is not lost: the poller finds those events.
LOOKUPS_PER_MINUTE = 10
_lookups = RollingMinuteCap(LOOKUPS_PER_MINUTE)
# What an AWB looks like: letters and digits only (the sandbox uses 13, e.g.
# DLVB870100000). The endpoint may be open to anyone, so anything else is
# refused before it can reach the TMS, the database or a log line.
AWB_SHAPE = re.compile(r"[A-Za-z0-9]{6,40}")


def get_session_factory():
    """FastAPI dependency, so tests can swap in the test database."""
    return db.SessionLocal


@router.post("/ndr")
async def ndr_created(request: Request, session_factory=Depends(get_session_factory)) -> dict:
    if not _has_the_secret(request):
        raise HTTPException(status_code=401, detail="the webhook secret is missing or wrong")
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="body is not JSON")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="body is not a JSON object")

    # Keys only, never values: the values hold customer details.
    log.info("ndr webhook received, top-level keys: %s", sorted(body.keys()))

    ndr = _find_ndr(body)
    if ndr is None:
        raise HTTPException(status_code=400, detail="no awb in the body")
    awb = ndr["awb"]
    if not AWB_SHAPE.fullmatch(awb):
        raise HTTPException(status_code=400, detail="awb is not valid")

    started = await _ingest(session_factory, awb)
    return {"received": True, "started": started}


def _has_the_secret(request: Request) -> bool:
    if not config.WEBHOOK_SECRET:
        return True             # not configured: open, with a warning at start-up
    given = request.query_params.get("token") or request.headers.get("X-Webhook-Secret") or ""
    # compare_digest takes the same time wherever the first difference is, so the
    # secret cannot be guessed letter by letter from the response time.
    return hmac.compare_digest(given.encode("utf-8"), config.WEBHOOK_SECRET.encode("utf-8"))


def _find_ndr(body: dict, depth: int = 0) -> dict | None:
    """The object that carries the AWB: the body itself, or one of the wrappers
    (looked into at most two levels deep, e.g. {"data": {"ndr": {...}}})."""
    awb = body.get("awb")
    if isinstance(awb, str) and awb:
        return body
    if depth >= 2:
        return None
    for key in WRAPPER_KEYS:
        inner = body.get(key)
        if isinstance(inner, dict):
            found = _find_ndr(inner, depth + 1)
            if found is not None:
                return found
    return None


async def _ingest(session_factory, awb: str) -> bool:
    """Start the conversation. Any failure means False: the poller will catch up.

    Logging: the AWB came from an unauthenticated request. Even with the right
    shape it could be someone's phone number, so it is not logged here. Once the
    TMS has confirmed it, jobs.ingest_ndr logs it.
    """
    try:
        # Our own database first: a repeated webhook for a shipment we already
        # handle must not spend one of the 25 TMS requests per minute.
        if await _has_conversation(session_factory, awb):
            return False
        if not _lookups.allow():
            raise HTTPException(status_code=429, detail="too many new shipments in the last minute, try again later")
        # We cannot be sure who sent this, so we take only the AWB from the
        # request and read the event itself from the TMS. A forged request can
        # then at worst make us look up a real AWB a little earlier.
        ndr = await _fetch_ndr(awb)
        if ndr is None:
            return False
        # A lookup by AWB carries "status" (docs/tms-notes.md). A closed NDR is
        # already resolved, so the customer must not get a chat about it.
        if ndr.get("status") == "closed":
            log.info("ndr webhook: the NDR is closed, nothing to do")
            return False
        return await jobs.ingest_ndr(session_factory, ndr, config.TMS_API_KEY)
    except HTTPException:
        raise                   # the 429 above is an answer, not a failure
    except Exception as exc:
        # Type only: a database error message can contain the row (PII).
        log.error("ndr webhook: ingest failed: %s", type(exc).__name__)
        return False


async def _has_conversation(session_factory, awb: str) -> bool:
    async with session_factory() as session:
        found = await session.scalar(select(Conversation.id).where(Conversation.awb == awb).limit(1))
    return found is not None


async def _fetch_ndr(awb: str) -> dict | None:
    """The full NDR event from the TMS, or None if we cannot get it right now."""
    if not config.TMS_API_KEY:
        log.warning("ndr webhook: no TMS_API_KEY, cannot fetch the event")
        return None
    client = get_client(config.TMS_API_KEY)
    try:
        ndr = await asyncio.wait_for(client.get_ndr(awb), timeout=FETCH_TIMEOUT_SECONDS)
    except (TMSUnavailable, TMSError, asyncio.TimeoutError) as exc:
        log.warning("ndr webhook: could not fetch the event (%s), left for the poller", type(exc).__name__)
        return None
    if ndr is None:
        log.warning("ndr webhook: the TMS has no NDR for this awb")
    return ndr
