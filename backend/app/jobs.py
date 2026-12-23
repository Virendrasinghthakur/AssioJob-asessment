"""Background jobs: what makes the agent run without anyone pressing a button.

- ingest_ndr        start the conversation for one NDR event (used by the poller AND the webhook)
- poll_ndr          walk the TMS list of open NDRs and ingest the ones we have not seen
- send_reminders    the single reminder after silence
- hand_over_silent  still silent after the reminder: the NDR desk takes it

Every job is a plain `async def` that takes a session factory, so a test can call
it directly. The scheduler at the bottom only decides WHEN they run.

Logging rule: AWBs and counts only. Never a customer name, phone number or address.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import func, select

from app import config, db, events
from app.agent.machine import hand_to_ops, send_reminder, start_conversation
from app.models import Conversation, Shipment, utcnow
from app.tms.client import TMSError, TMSUnavailable, get_client

log = logging.getLogger(__name__)

# States in which we are waiting for the customer. "writing", "closed",
# "handed_to_ops" and "opted_out" are never reminded.
WAITING_STATES = ("opened", "collecting", "awaiting_confirmation")

INGEST_CONCURRENCY = 5      # conversations started at the same time during a sweep
BATCH_SIZE = 100            # reminders / hand-overs saved in one commit
MAX_BATCHES_PER_RUN = 10    # so one run handles at most 1,000 and then lets the next run continue
FIRST_POLL_DELAY_SECONDS = 5


# ---------------------------------------------------------------------------
# Ingest: one NDR event -> one conversation
# ---------------------------------------------------------------------------

# AWBs being ingested right now. The poller and the webhook can receive the same
# event at the same moment; both would see "no conversation yet" and both would
# create one. Checking and adding to this set has no `await` in between, so only
# one of them gets through. This protects ONE process, which is how we deploy.
# With several processes we would need a unique index on conversations.awb.
_ingesting: set[str] = set()


async def ingest_ndr(session_factory, ndr: dict, tms_api_key: str) -> bool:
    """Start a conversation for this NDR unless the AWB already has one (in any state).

    Returns True if a conversation was started.
    """
    awb = ndr.get("awb")
    if not awb or awb in _ingesting:
        return False

    _ingesting.add(awb)
    try:
        async with session_factory() as session:
            existing = await session.scalar(select(Conversation.id).where(Conversation.awb == awb).limit(1))
            if existing is not None:
                return False
            # The state machine needs a reason code. An event without one still
            # gets a conversation; the machine uses its general opening message.
            ndr = {**ndr, "reason_code": ndr.get("reason_code") or "UNKNOWN"}
            conversation, messages = await start_conversation(session, ndr, tms_api_key)   # commits
    finally:
        _ingesting.discard(awb)

    events.publish_conversation_changed(conversation.id, messages)
    log.info("conversation started for awb %s", awb)
    return True


# ---------------------------------------------------------------------------
# Poll: the source of truth for NDR events (the webhook drops some)
# ---------------------------------------------------------------------------

_poll_lock = asyncio.Lock()     # held for a whole sweep, so two sweeps never overlap


async def poll_ndr(session_factory) -> int:
    """One sweep over the open NDRs. Returns how many conversations were started."""
    if not config.TMS_API_KEY:
        return 0                # nothing to poll with (for example in tests)
    if _poll_lock.locked():
        log.info("poll skipped: the previous sweep is still running")
        return 0

    async with _poll_lock:
        # One query for all known AWBs, instead of one query per event.
        known = await _known_awbs(session_factory)
        client = get_client(config.TMS_API_KEY)
        started = 0
        waiting: list[dict] = []        # new events not yet ingested

        try:
            async for ndr in client.iter_ndr(status="open"):
                awb = ndr.get("awb")
                if not awb or awb in known:
                    continue
                known.add(awb)
                waiting.append(ndr)
                if len(waiting) >= INGEST_CONCURRENCY:
                    started += await _ingest_together(session_factory, waiting)
                    waiting = []
        except (TMSUnavailable, TMSError) as exc:
            # The TMS is down or refused us. Keep what we have; the next run starts again.
            log.warning("poll stopped early: %s", exc)

        started += await _ingest_together(session_factory, waiting)
        log.info("poll finished: %d conversations started", started)
        return started


async def _known_awbs(session_factory) -> set[str]:
    """Every AWB that already has a conversation."""
    async with session_factory() as session:
        rows = await session.scalars(select(Conversation.awb))
        return set(rows)


async def _ingest_together(session_factory, ndrs: list[dict]) -> int:
    """Ingest a few events at the same time. Each one opens its own short session,
    so no session stays open for the whole sweep. One failure does not stop the rest.

    Why at the same time: the database is remote, and 2,000 new events one after
    the other would take far longer than the 30 minutes we have to reach a customer.
    """
    results = await asyncio.gather(*(_ingest_safely(session_factory, ndr) for ndr in ndrs))
    return sum(results)


async def _ingest_safely(session_factory, ndr: dict) -> bool:
    try:
        return await ingest_ndr(session_factory, ndr, config.TMS_API_KEY)
    except Exception as exc:
        # Only the type: a database error message can contain the row, which has PII.
        log.error("ingest failed for awb %s: %s", ndr.get("awb"), type(exc).__name__)
        return False


# ---------------------------------------------------------------------------
# Silence: one reminder, then the NDR desk
# ---------------------------------------------------------------------------

async def send_reminders(session_factory, now: datetime | None = None) -> int:
    """Send the one reminder to customers who have been silent for
    REMINDER_AFTER_MINUTES. Returns how many reminders were sent."""
    now = now or utcnow()
    silent_since = now - timedelta(minutes=config.REMINDER_AFTER_MINUTES)
    # reminder_sent_at is set by send_reminder(), so a conversation matches this
    # query only once in its life: exactly one reminder, ever.
    query = _silent_conversations(silent_since).where(Conversation.reminder_sent_at.is_(None))

    sent = await _run_in_batches(session_factory, query, _remind)
    if sent:
        log.info("reminders sent: %d", sent)
    return sent


async def hand_over_silent(session_factory, now: datetime | None = None) -> int:
    """Hand conversations to the NDR desk when the customer stayed silent after
    the reminder. Returns how many were handed over."""
    now = now or utcnow()
    silent_since = now - timedelta(minutes=config.HANDOFF_AFTER_MINUTES)
    # The reminder itself must also have had its share of the waiting time.
    # Normally this changes nothing (reminder at 30 minutes, hand-over at 60).
    # It matters after downtime: a reminder that went out late must not be
    # followed by a hand-over one minute later.
    gap = max(config.HANDOFF_AFTER_MINUTES - config.REMINDER_AFTER_MINUTES, 0)
    reminded_before = now - timedelta(minutes=gap)
    query = _silent_conversations(silent_since).where(Conversation.reminder_sent_at < reminded_before)

    handed = await _run_in_batches(session_factory, query, _hand_over)
    if handed:
        log.info("handed to ops after no reply: %d", handed)
    return handed


def _silent_conversations(silent_since: datetime):
    """Conversations (with their shipment) that wait for a customer who has not
    been active since `silent_since`. Oldest first, one batch."""
    # Last activity = the later of "created" and "last customer message".
    # A customer message is always later than the creation, so: the message
    # time if there is one, otherwise the creation time.
    last_activity = func.coalesce(Conversation.last_customer_message_at, Conversation.created_at)
    return (
        select(Conversation, Shipment)
        .join(Shipment, Shipment.awb == Conversation.awb)
        .where(
            Conversation.state.in_(WAITING_STATES),
            Conversation.opted_out.is_(False),
            Conversation.human_takeover.is_(False),
            last_activity < silent_since,
        )
        .order_by(Conversation.created_at)
        .limit(BATCH_SIZE)
    )


def _remind(session, conversation, shipment):
    return send_reminder(session, conversation, shipment)


def _hand_over(session, conversation, shipment):
    message = hand_to_ops(session, conversation, reason="no_reply")
    conversation.outcome = "no_reply"
    return message


async def _run_in_batches(session_factory, query, act) -> int:
    """Run `act` on every conversation the query finds, BATCH_SIZE at a time,
    with one commit per batch. Returns how many were done.

    Why batches: on the first run 2,000 conversations become due together and
    every database round trip costs about 0.3 seconds. One commit per row would
    take many minutes; one commit per 100 rows takes a few seconds.
    """
    total = 0
    for _ in range(MAX_BATCHES_PER_RUN):
        found, done = await _run_one_batch(session_factory, query, act)
        total += len(done)
        # Stop when nothing is left. Also stop if a full batch produced nothing,
        # otherwise the same broken rows would be picked again and again.
        if found < BATCH_SIZE or not done:
            break
    return total


async def _run_one_batch(session_factory, query, act) -> tuple[int, list]:
    """Returns (rows found, [(conversation id, message), ...] that were done)."""
    done = []
    async with session_factory() as session:
        rows = (await session.execute(query)).all()
        for conversation, shipment in rows:
            try:
                message = act(session, conversation, shipment)
            except Exception as exc:
                # One bad row must not block the other 99. Type only, no PII.
                log.error("silence job failed for awb %s: %s", conversation.awb, type(exc).__name__)
                continue
            done.append((conversation.id, message))
        await session.commit()

    # Tell the open chat windows and the ops console, only after the commit.
    for conversation_id, message in done:
        events.publish_conversation_changed(conversation_id, [message])
    return len(rows), done


# ---------------------------------------------------------------------------
# Scheduler (APScheduler 3.x)
# ---------------------------------------------------------------------------

_scheduler: AsyncIOScheduler | None = None


async def _run_safely(job) -> None:
    """Run one job with the real database. A job that fails is logged and runs
    again at its next time; an exception must never reach the scheduler."""
    try:
        await job(db.SessionLocal)
    except Exception as exc:
        # Only the type: a database error message can contain row values (PII).
        log.error("job %s failed: %s", job.__name__, type(exc).__name__)


def start_scheduler() -> None:
    """Call once from the FastAPI lifespan (the event loop must be running)."""
    global _scheduler
    if _scheduler is not None:
        return
    if db.SessionLocal is None:
        log.warning("scheduler not started: DATABASE_URL is not set")
        return

    scheduler = AsyncIOScheduler(timezone=timezone.utc)
    # max_instances=1: a slow run is never joined by a second copy of itself.
    # coalesce=True: if several runs were missed, run once, not once per missed run.
    common = {"max_instances": 1, "coalesce": True}
    first_poll = datetime.now(timezone.utc) + timedelta(seconds=FIRST_POLL_DELAY_SECONDS)
    scheduler.add_job(_run_safely, "interval", args=[poll_ndr], id="poll_ndr",
                      seconds=config.POLL_INTERVAL_SECONDS, next_run_time=first_poll, **common)
    scheduler.add_job(_run_safely, "interval", args=[send_reminders], id="send_reminders",
                      minutes=1, **common)
    scheduler.add_job(_run_safely, "interval", args=[hand_over_silent], id="hand_over_silent",
                      minutes=1, **common)
    scheduler.start()
    _scheduler = scheduler
    log.info("scheduler started (poll every %ds)", config.POLL_INTERVAL_SECONDS)


def stop_scheduler() -> None:
    """Call from the FastAPI lifespan on shutdown. Does not wait for a running sweep."""
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
