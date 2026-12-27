"""Background jobs: what makes the agent run without anyone pressing a button.

- ingest_ndr        start the conversation for one NDR event (used by the poller AND the webhook)
- poll_ndr          walk the TMS list of open NDRs and ingest the ones we have not seen
- send_reminders    the single reminder after silence
- hand_over_silent  still silent after the reminder: the NDR desk takes it
- hand_over_interrupted_writes  a TMS write that never finished: finish it if the TMS
                    shows the change, otherwise the NDR desk checks it
- retry_opt_outs    a STOP that never reached the TMS: tell the TMS again

Every job is a plain `async def` that takes a session factory, so a test can call
it directly. The scheduler at the bottom only decides WHEN they run.

Logging rule: AWBs and counts only. Never a customer name, phone number or address.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from app import config, db, events
from app.agent.dates import today_ist
from app.agent.machine import (finish_interrupted_write, hand_to_ops, pending_write, send_reminder,
                               start_conversation)
from app.models import Conversation, Shipment, TimelineEvent, TmsWrite, utcnow
from app.tms.client import TMSError, TMSUnavailable, get_client
from app.tms.ndr import usable_ndr
from app.tms.writeback import (UNAVAILABLE, check_interrupted_write, execute_write, idempotency_key,
                               record_write_applied)

log = logging.getLogger(__name__)

# States in which we are waiting for the customer. "writing", "closed",
# "handed_to_ops" and "opted_out" are never reminded.
WAITING_STATES = ("opened", "collecting", "awaiting_confirmation")
# "writing" normally lasts a few seconds. A conversation still in it after this
# long was interrupted (a restart in the middle of the write, or a failed save).
WRITE_STUCK_AFTER_MINUTES = 5
INTERRUPTED_PER_RUN = 20    # each one costs a TMS call; the next run (a minute later) continues

# Opt-outs that did not reach the TMS. The wait doubles after every try: 5, 10,
# 20 ... minutes. Eight tries cover about ten hours of a TMS that is down.
OPT_OUT_RETRY_AFTER_MINUTES = 5
OPT_OUT_MAX_ATTEMPTS = 8
OPT_OUTS_PER_RUN = 10

INGEST_CONCURRENCY = 5      # conversations started at the same time during a sweep
BATCH_SIZE = 100            # reminders / hand-overs saved in one commit
MAX_BATCHES_PER_RUN = 10    # so one run handles at most 1,000 and then lets the next run continue
FIRST_POLL_DELAY_SECONDS = 5
# Wait between two pages of a sweep. A sweep is about 40 pages; without a pause
# the first 25 go out at once and fill the rate limit, and a customer's
# confirmed write on the same key then waits up to a minute behind the sweep.
# With 3 seconds the sweep uses at most 20 of the 25 requests in any minute.
POLL_PAGE_PAUSE_SECONDS = 3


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
            # An event with an odd or missing value still gets a conversation.
            conversation, messages = await start_conversation(session, usable_ndr(ndr), tms_api_key)   # commits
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
            async for ndr in client.iter_ndr(status="open", pause_seconds=POLL_PAGE_PAUSE_SECONDS):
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


def _last_activity():
    """When something last happened: the later of "created" and "last customer message".

    A customer message is always later than the creation, so: the message time
    if there is one, otherwise the creation time.
    """
    return func.coalesce(Conversation.last_customer_message_at, Conversation.created_at)


def _silent_conversations(silent_since: datetime):
    """Conversations (with their shipment) that wait for a customer who has
    not been active since `silent_since`. Oldest first, one batch."""
    return (
        select(Conversation, Shipment)
        .join(Shipment, Shipment.awb == Conversation.awb)
        .where(
            Conversation.state.in_(WAITING_STATES),
            Conversation.opted_out.is_(False),
            ~_said_stop_elsewhere(),
            Conversation.human_takeover.is_(False),
            _last_activity() < silent_since,
        )
        .order_by(Conversation.created_at)
        .limit(BATCH_SIZE)
        # Lock the conversation rows until the batch commits. Without the lock
        # a customer could finish (state "closed") between our read and our
        # save, and the hand-over would overwrite that. skip_locked: a row that
        # a customer's request is saving right now is left for the next run.
        .with_for_update(skip_locked=True, of=Conversation)
    )


def _said_stop_elsewhere():
    """SQL condition: the customer said STOP in ANY conversation of this shipment
    (the same AWB under the same TMS key). The STOP counts for the newer ones too."""
    other = aliased(Conversation)
    return (
        select(other.id)
        .where(other.awb == Conversation.awb, other.tms_api_key == Conversation.tms_api_key,
               other.opted_out.is_(True))
        .exists()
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
# A write that was interrupted (a restart between the customer's yes and "done")
# ---------------------------------------------------------------------------

async def hand_over_interrupted_writes(session_factory, now: datetime | None = None) -> int:
    """Settle conversations that are stuck in "writing".

    The customer has already said yes and will not write again, so without this
    job the conversation would look "in progress" for ever. For each one we read
    the shipment in the TMS:
    - the change is there: the conversation is finished as if nothing had happened
    - it is not there, or we cannot find out: the NDR desk takes it
    We do NOT send the write again from here. Returns how many were handed over.
    """
    now = now or utcnow()
    # The last activity of a "writing" conversation is the customer's yes.
    stuck_since = now - timedelta(minutes=WRITE_STUCK_AFTER_MINUTES)
    async with session_factory() as session:
        stuck_ids = list(await session.scalars(
            select(Conversation.id)
            .where(*_is_stuck_writing(stuck_since))
            .order_by(Conversation.created_at)
            .limit(INTERRUPTED_PER_RUN)))

    finished = handed = 0
    for conversation_id in stuck_ids:
        try:
            write, response = await _look_for_the_change(session_factory, conversation_id)
            result = await _settle(session_factory, conversation_id, stuck_since, write, response)
        except Exception as exc:
            # Never leave it stuck: a person can still sort it out. Type only, no PII.
            log.error("could not check an interrupted write: %s", type(exc).__name__)
            result = await _settle(session_factory, conversation_id, stuck_since, None, None)
        finished += result == "finished"
        handed += result == "handed_over"
    if finished or handed:
        log.info("interrupted writes: %d finished, %d handed to ops", finished, handed)
    return handed


def _is_stuck_writing(stuck_since: datetime) -> tuple:
    # Conversations under human takeover are included: see `quiet` in _settle.
    return (Conversation.state == "writing", Conversation.opted_out.is_(False), _last_activity() < stuck_since)


async def _look_for_the_change(session_factory, conversation_id: str) -> tuple[tuple | None, dict | None]:
    """Returns (write, response): the (action, payload) this conversation was
    sending, and what the TMS shows if it was applied (otherwise None).

    No database session is open during the TMS call, so nothing is locked.
    """
    async with session_factory() as session:
        conversation = await session.get(Conversation, conversation_id)
    write = pending_write(conversation, today_ist())
    if write is None:
        return None, None
    action, payload = write
    result = await check_interrupted_write(get_client(conversation.tms_api_key), conversation.awb, action, payload)
    return write, result.response if result.ok else None


async def _settle(session_factory, conversation_id: str, stuck_since: datetime,
                  write: tuple | None, response: dict | None) -> str | None:
    """Finish the conversation (`response` given) or hand it to the desk."""
    async with session_factory() as session:
        # Look again, now with the row locked: while we asked the TMS the
        # customer may have written, and then this is no longer our business.
        found = (await session.execute(
            select(Conversation, Shipment, _said_stop_elsewhere())
            .join(Shipment, Shipment.awb == Conversation.awb)
            .where(Conversation.id == conversation_id, *_is_stuck_writing(stuck_since))
            .with_for_update(skip_locked=True, of=Conversation))).first()
        if found is None:
            return None
        conversation, shipment, said_stop = found

        # Say nothing to the customer when a person has the chat, or when the
        # customer has said STOP in another conversation about this shipment.
        quiet = conversation.human_takeover or said_stop
        messages = []
        if response is not None:
            await record_write_applied(session, conversation.awb, *write, scope=conversation.id, response=response)
            if quiet:
                _close_without_a_message(session, conversation, shipment, write[1])
            else:
                messages = finish_interrupted_write(session, conversation, shipment, response, today_ist())
        elif quiet:
            conversation.state = "handed_to_ops"
            session.add(TimelineEvent(awb=conversation.awb, type="handed_to_ops",
                                      detail={"reason": "write_interrupted"}))
        else:
            # No outcome is set: we do not know whether the write reached the TMS.
            messages = [hand_to_ops(session, conversation, reason="write_interrupted")]
        await session.commit()

    events.publish_conversation_changed(conversation_id, messages)
    return "finished" if response is not None else "handed_over"


def _close_without_a_message(session, conversation, shipment, payload: dict) -> None:
    """The write was applied, but the agent must not speak in this chat: record
    the outcome for the console and the metrics, and tell the customer nothing."""
    conversation.outcome = conversation.pending["intent"]
    if conversation.outcome == "address_update":
        shipment.address_line1 = payload["line1"]
        shipment.landmark = payload.get("landmark")
        shipment.pincode = payload["pincode"]
    conversation.state = "closed"
    conversation.resolved_at = utcnow()
    conversation.pending = {}
    session.add(TimelineEvent(awb=conversation.awb, type="conversation_closed",
                              detail={"outcome": conversation.outcome}))


# ---------------------------------------------------------------------------
# A STOP that did not reach the TMS
# ---------------------------------------------------------------------------

async def retry_opt_outs(session_factory, now: datetime | None = None) -> int:
    """Send opt-outs to the TMS that did not get there the first time.

    On our side the customer is already opted out. This only tells the TMS, with
    the same idempotency key as the first try, and never writes to the customer.
    Returns how many reached the TMS.
    """
    now = now or utcnow()
    done = 0
    for conversation_id, awb, tms_api_key in await _opt_outs_due(session_factory, now):
        try:
            async with session_factory() as session:
                result = await execute_write(session, get_client(tms_api_key), awb, "opt-out", {},
                                             scope=conversation_id)
        except Exception as exc:
            log.error("opt-out retry failed for awb %s: %s", awb, type(exc).__name__)
            continue
        done += result.ok
        events.publish_conversation_changed(conversation_id)       # the console shows the new try
    if done:
        log.info("opt-outs sent to the TMS late: %d", done)
    return done


async def _opt_outs_due(session_factory, now: datetime) -> list[tuple[str, str, str]]:
    """(conversation id, awb, TMS key) of the opt-outs to send again, oldest first.

    Two queries for any number of conversations: everyone who opted out, and
    every opt-out write. Both are a small part of their tables.
    """
    async with session_factory() as session:
        opted_out = (await session.execute(
            select(Conversation.id, Conversation.awb, Conversation.tms_api_key, _last_activity())
            .where(Conversation.opted_out.is_(True))
            .order_by(_last_activity()))).all()
        if not opted_out:
            return []
        writes = (await session.execute(
            select(TmsWrite.idempotency_key, TmsWrite.status, TmsWrite.error_code, TmsWrite.attempts,
                   TmsWrite.updated_at)
            .where(TmsWrite.action == "opt-out"))).all()

    write_by_key = {write.idempotency_key: write for write in writes}
    due = []
    for conversation_id, awb, tms_api_key, said_stop_at in opted_out:
        write = write_by_key.get(idempotency_key(awb, "opt-out", {}, conversation_id))
        if _opt_out_is_due(write, said_stop_at, now):
            due.append((conversation_id, awb, tms_api_key))
    return due[:OPT_OUTS_PER_RUN]


def _opt_out_is_due(write, said_stop_at: datetime, now: datetime) -> bool:
    first_wait = timedelta(minutes=OPT_OUT_RETRY_AFTER_MINUTES)
    if write is None:               # stopped before the write was even noted down
        return now - said_stop_at >= first_wait
    if write.status == "done" or write.attempts >= OPT_OUT_MAX_ATTEMPTS:
        return False
    if write.status == "failed" and write.error_code != UNAVAILABLE:
        return False                # the TMS understood and said no: asking again changes nothing
    return now - write.updated_at >= first_wait * 2 ** max(write.attempts - 1, 0)


# ---------------------------------------------------------------------------
# Scheduler (APScheduler 3.x)
# ---------------------------------------------------------------------------

_scheduler: AsyncIOScheduler | None = None


# The free database plan pays for about 400 hours a month, and it only sleeps
# after 5 minutes without a query. Jobs that run every minute would keep it awake
# all month (744 hours) and it would be switched off half-way. So when nobody has
# used the API for a while, the jobs run only in the first 5 minutes of each half hour.
BUSY_AFTER_REQUEST = timedelta(minutes=90)      # covers the reminder (30) and the hand-over (60)
QUIET_ROUND_EVERY_MINUTES = 30
QUIET_ROUND_LENGTH_MINUTES = 5                  # one poll interval, so each round polls once

_last_api_request: datetime | None = None


def note_api_request() -> None:
    """Called for every /api/ request (see main.py)."""
    global _last_api_request
    _last_api_request = utcnow()


def jobs_are_due(now: datetime) -> bool:
    """False while the service is unused and we are between two quiet rounds."""
    if _last_api_request is not None and now - _last_api_request < BUSY_AFTER_REQUEST:
        return True
    return now.minute % QUIET_ROUND_EVERY_MINUTES < QUIET_ROUND_LENGTH_MINUTES


async def _run_if_due(job) -> None:
    if jobs_are_due(utcnow()):
        await _run_safely(job)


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
    # misfire_grace_time=None: a run that starts late still runs. The default is
    # 1 second, and on a small busy host a late run would be skipped until the
    # next interval.
    common = {"max_instances": 1, "coalesce": True, "misfire_grace_time": None}
    first_poll = datetime.now(timezone.utc) + timedelta(seconds=FIRST_POLL_DELAY_SECONDS)
    scheduler.add_job(_run_if_due, "interval", args=[poll_ndr], id="poll_ndr",
                      seconds=config.POLL_INTERVAL_SECONDS, next_run_time=first_poll, **common)
    scheduler.add_job(_run_if_due, "interval", args=[send_reminders], id="send_reminders",
                      minutes=1, **common)
    scheduler.add_job(_run_if_due, "interval", args=[hand_over_silent], id="hand_over_silent",
                      minutes=1, **common)
    scheduler.add_job(_run_if_due, "interval", args=[hand_over_interrupted_writes],
                      id="hand_over_interrupted_writes", minutes=1, **common)
    scheduler.add_job(_run_if_due, "interval", args=[retry_opt_outs], id="retry_opt_outs",
                      minutes=OPT_OUT_RETRY_AFTER_MINUTES, **common)
    scheduler.start()
    _scheduler = scheduler
    log.info("scheduler started (poll every %ds)", config.POLL_INTERVAL_SECONDS)


def stop_scheduler() -> None:
    """Call from the FastAPI lifespan on shutdown. A job that is running is
    cancelled, not waited for: a sweep can take minutes, and every job can be
    stopped half-way and continues at its next run."""
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
