"""Background job tests. respx fakes the TMS, `now` is passed in, nothing really sleeps.

Database tests are slow (remote Postgres), so there are few and each one covers
a whole scenario.
"""
import asyncio
from datetime import timedelta

import httpx
import pytest
import respx
from sqlalchemy import func, select

from app import config, db, jobs
from app.models import Conversation, Message, Shipment, TimelineEvent, TmsWrite, utcnow
from app.tms.client import TMSClient
from app.tms.limiter import RateLimiter
from app.tms.writeback import idempotency_key

BASE = "https://tms.test"


class FakeTime:
    """A clock that only moves when someone sleeps."""

    def __init__(self):
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
async def fake_tms(monkeypatch):
    """Make jobs.py talk to a TMS client that respx can fake and that never waits."""
    fake_time = FakeTime()
    limiter = RateLimiter(clock=fake_time.clock, sleep=fake_time.sleep)
    client = TMSClient("test-key", base_url=BASE, limiter=limiter, sleep=fake_time.sleep)
    monkeypatch.setattr(config, "TMS_API_KEY", "test-key")
    monkeypatch.setattr(jobs, "get_client", lambda api_key: client)
    yield client
    await client.close()


def ndr_event(awb: str, reason_code: str = "CUSTOMER_NOT_REACHABLE") -> dict:
    return {
        "ndr_id": f"NDR-{awb}", "awb": awb, "brand": "Wakefit", "reason_code": reason_code,
        "payment_mode": "COD", "cod_amount": 399,
        "customer": {"name": "Asha Rao", "phone": "9000000001", "preferred_language": None},
        "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
    }


def ndr_page(awbs: list[str], next_page: int | None) -> httpx.Response:
    return httpx.Response(200, json={"data": [ndr_event(awb) for awb in awbs], "next_page": next_page})


async def count(session_factory, model, *where) -> int:
    async with session_factory() as session:
        return await session.scalar(select(func.count()).select_from(model).where(*where))


async def add_conversation(session, awb: str, now, minutes_old: int, reminded_ago: int | None = None,
                           replied_ago: int | None = None, **fields) -> None:
    """A shipment and its conversation, created `minutes_old` minutes before `now`."""
    session.add(Shipment(awb=awb, reason_code="CUSTOMER_NOT_REACHABLE", brand="Wakefit",
                         customer_name="Asha Rao", tms_api_key="test-key"))
    await session.flush()
    fields = {"tms_api_key": "test-key", "pending": {}, **fields}
    session.add(Conversation(
        id=awb, awb=awb,
        created_at=now - timedelta(minutes=minutes_old),
        reminder_sent_at=None if reminded_ago is None else now - timedelta(minutes=reminded_ago),
        last_customer_message_at=None if replied_ago is None else now - timedelta(minutes=replied_ago),
        **fields,
    ))


async def conversations_by_awb(session_factory) -> dict[str, Conversation]:
    async with session_factory() as session:
        rows = await session.scalars(select(Conversation))
        return {row.awb: row for row in rows}


# ---- ingest ------------------------------------------------------------------

async def test_ingest_starts_one_conversation_per_awb(session_factory):
    # The poller and the webhook deliver the same event at the same moment.
    results = await asyncio.gather(
        jobs.ingest_ndr(session_factory, ndr_event("A1"), "test-key"),
        jobs.ingest_ndr(session_factory, ndr_event("A1"), "test-key"),
    )
    assert sorted(results) == [False, True]

    # Later the event arrives once more.
    assert await jobs.ingest_ndr(session_factory, ndr_event("A1"), "test-key") is False
    # An event without an AWB is ignored; one without a reason still gets a conversation.
    assert await jobs.ingest_ndr(session_factory, {"reason_code": "ADDRESS_ISSUE"}, "test-key") is False
    no_reason = {key: value for key, value in ndr_event("A2").items() if key != "reason_code"}
    assert await jobs.ingest_ndr(session_factory, no_reason, "test-key") is True

    assert await count(session_factory, Conversation) == 2
    assert await count(session_factory, Conversation, Conversation.awb == "A1") == 1
    assert await count(session_factory, Message) == 2          # one opening message each
    assert await count(session_factory, TimelineEvent, TimelineEvent.type == "ndr_received") == 2


# ---- poll --------------------------------------------------------------------

@respx.mock
async def test_poll_ingests_every_page_once(session_factory, fake_tms):
    pages = {1: ndr_page(["P1", "P2", "P3"], next_page=2), 2: ndr_page(["P4", "P3"], next_page=None)}
    route = respx.get(f"{BASE}/v1/ndr").mock(
        side_effect=lambda request: pages[int(request.url.params["page"])])

    assert await jobs.poll_ndr(session_factory) == 4       # P3 is listed twice, started once
    assert route.call_count == 2
    assert route.calls[0].request.url.params["status"] == "open"
    assert set(await conversations_by_awb(session_factory)) == {"P1", "P2", "P3", "P4"}

    assert await jobs.poll_ndr(session_factory) == 0       # second sweep: all known
    assert await count(session_factory, Conversation) == 4


@respx.mock
async def test_poll_ends_quietly_when_the_tms_goes_down(session_factory, fake_tms, monkeypatch):
    def tms(request):
        if request.url.params["page"] == "1":
            return ndr_page(["Q1", "Q2"], next_page=2)
        return httpx.Response(500)                         # page 2 never works

    route = respx.get(f"{BASE}/v1/ndr").mock(side_effect=tms)

    assert await jobs.poll_ndr(session_factory) == 2       # no exception; page 1 is kept
    assert set(await conversations_by_awb(session_factory)) == {"Q1", "Q2"}

    # Without an API key the job does nothing at all.
    calls_so_far = route.call_count
    monkeypatch.setattr(config, "TMS_API_KEY", "")
    assert await jobs.poll_ndr(session_factory) == 0
    assert route.call_count == calls_so_far


@respx.mock
async def test_poll_pauses_between_pages(session_factory, fake_tms, monkeypatch):
    # The pause leaves room in the rate limit for customers' own requests.
    pauses = []

    async def remember(seconds):
        pauses.append(seconds)

    monkeypatch.setattr(fake_tms, "_sleep", remember)
    pages = {1: ndr_page([], next_page=2), 2: ndr_page([], next_page=3), 3: ndr_page([], next_page=None)}
    respx.get(f"{BASE}/v1/ndr").mock(side_effect=lambda request: pages[int(request.url.params["page"])])

    assert await jobs.poll_ndr(session_factory) == 0
    assert pauses == [jobs.POLL_PAGE_PAUSE_SECONDS] * 2


# ---- reminder ------------------------------------------------------------------

async def test_reminder_is_sent_once_when_due(session_factory, monkeypatch):
    monkeypatch.setattr(config, "REMINDER_AFTER_MINUTES", 30)
    now = utcnow()
    async with session_factory() as session:
        await add_conversation(session, "FRESH", now, minutes_old=10)
        await add_conversation(session, "SILENT", now, minutes_old=45, state="collecting")
        await add_conversation(session, "ACTIVE", now, minutes_old=45, replied_ago=5)
        await session.commit()

    assert await jobs.send_reminders(session_factory, now=now) == 1
    rows = await conversations_by_awb(session_factory)
    assert rows["SILENT"].reminder_sent_at is not None
    assert rows["SILENT"].state == "collecting"            # a reminder does not change the state
    assert rows["FRESH"].reminder_sent_at is None
    assert rows["ACTIVE"].reminder_sent_at is None

    assert await jobs.send_reminders(session_factory, now=now) == 0     # never twice

    # Half an hour later the other two are due; SILENT still gets nothing more.
    assert await jobs.send_reminders(session_factory, now=now + timedelta(minutes=30)) == 2
    assert await jobs.send_reminders(session_factory, now=now + timedelta(days=2)) == 0
    assert await count(session_factory, Message, Message.conversation_id == "SILENT") == 1
    assert await count(session_factory, TimelineEvent, TimelineEvent.type == "reminder_sent") == 3


# ---- hand-over -----------------------------------------------------------------

async def test_hand_over_after_the_reminder_and_who_is_left_alone(session_factory, monkeypatch):
    monkeypatch.setattr(config, "REMINDER_AFTER_MINUTES", 30)
    monkeypatch.setattr(config, "HANDOFF_AFTER_MINUTES", 60)
    now = utcnow()
    async with session_factory() as session:
        await add_conversation(session, "SILENT", now, minutes_old=90, reminded_ago=50)
        # Replied after the reminder: the clock starts again from the reply.
        await add_conversation(session, "REPLIED", now, minutes_old=90, reminded_ago=50, replied_ago=20)
        # Reminded only 5 minutes ago: the customer gets time to answer it.
        await add_conversation(session, "JUST_REMINDED", now, minutes_old=90, reminded_ago=5)
        # Nobody below may be touched by either job.
        await add_conversation(session, "TAKEOVER", now, minutes_old=90, reminded_ago=50, human_takeover=True)
        await add_conversation(session, "TAKEOVER_NEW", now, minutes_old=90, human_takeover=True)
        await add_conversation(session, "OPTED_OUT", now, minutes_old=90, state="opted_out", opted_out=True)
        await add_conversation(session, "CLOSED", now, minutes_old=90, reminded_ago=50,
                               state="closed", outcome="reattempt")
        await session.commit()

    assert await jobs.send_reminders(session_factory, now=now) == 0     # no second reminder for anyone
    assert await jobs.hand_over_silent(session_factory, now=now) == 1

    rows = await conversations_by_awb(session_factory)
    assert (rows["SILENT"].state, rows["SILENT"].outcome) == ("handed_to_ops", "no_reply")
    assert rows["REPLIED"].state == "opened"
    assert rows["JUST_REMINDED"].state == "opened"
    assert rows["TAKEOVER"].state == "opened" and rows["TAKEOVER_NEW"].reminder_sent_at is None
    assert rows["OPTED_OUT"].state == "opted_out"
    assert (rows["CLOSED"].state, rows["CLOSED"].outcome) == ("closed", "reattempt")
    assert await count(session_factory, Message) == 1                   # only SILENT was told

    # 45 minutes later REPLIED and JUST_REMINDED have been silent long enough too.
    later = now + timedelta(minutes=45)
    assert await jobs.hand_over_silent(session_factory, now=later) == 2
    assert await jobs.hand_over_silent(session_factory, now=later) == 0
    assert await jobs.send_reminders(session_factory, now=later) == 0
    assert await count(session_factory, Message) == 3


async def test_interrupted_write_is_handed_to_ops(session_factory, monkeypatch):
    monkeypatch.setattr(config, "REMINDER_AFTER_MINUTES", 30)
    now = utcnow()
    async with session_factory() as session:
        # The customer said yes 10 minutes ago and the write never finished.
        await add_conversation(session, "STUCK", now, minutes_old=40, replied_ago=10, state="writing")
        # A write that started a minute ago is probably still running.
        await add_conversation(session, "BUSY", now, minutes_old=40, replied_ago=1, state="writing")
        await add_conversation(session, "WAITING", now, minutes_old=10, replied_ago=8, state="collecting")
        await session.commit()

    assert await jobs.send_reminders(session_factory, now=now) == 0     # "writing" is never reminded
    assert await jobs.hand_over_interrupted_writes(session_factory, now=now) == 1
    assert await jobs.hand_over_interrupted_writes(session_factory, now=now) == 0

    rows = await conversations_by_awb(session_factory)
    # No outcome: nobody knows yet whether the TMS applied the write.
    assert (rows["STUCK"].state, rows["STUCK"].outcome) == ("handed_to_ops", None)
    assert rows["BUSY"].state == "writing"
    assert rows["WAITING"].state == "collecting"
    assert await count(session_factory, Message, Message.conversation_id == "STUCK") == 1
    async with session_factory() as session:
        details = list(await session.scalars(
            select(TimelineEvent.detail).where(TimelineEvent.type == "handed_to_ops")))
    assert details == [{"reason": "write_interrupted"}]


@respx.mock
async def test_interrupted_write_is_finished_when_the_tms_shows_the_change(session_factory, fake_tms):
    now = utcnow()
    slot = {"intent": "reattempt", "date": "2026-12-24", "slot": "morning"}
    payload = {"date": "2026-12-24", "slot": "morning", "note": "Rescheduled by the customer on chat"}
    async with session_factory() as session:
        for awb, pending, fields in (
            ("APPLIED", slot, {}),
            ("NOT_THERE", slot, {}),
            ("NO_ANSWER", {"intent": "rto"}, {}),
            ("DESK_APPLIED", {"intent": "rto"}, {"human_takeover": True}),
            ("DESK_NOT_THERE", {"intent": "rto"}, {"human_takeover": True}),
        ):
            await add_conversation(session, awb, now, minutes_old=40, replied_ago=10, state="writing",
                                   pending=pending, **fields)
        # The outbox row the interrupted write left behind.
        session.add(TmsWrite(awb="APPLIED", action="reattempt", payload=payload, status="pending", attempts=1,
                             idempotency_key=idempotency_key("APPLIED", "reattempt", payload, "APPLIED")))
        await session.commit()

    # respx fails on any call that is not listed here, so no write can be sent.
    booked = {"next_attempt": {"date": "2026-12-24", "slot": "morning"}, "status": "REATTEMPT_SCHEDULED"}
    respx.get(f"{BASE}/v1/shipments/APPLIED").respond(200, json=booked)
    respx.get(f"{BASE}/v1/shipments/NOT_THERE").respond(200, json={"next_attempt": None, "status": "NDR"})
    respx.get(f"{BASE}/v1/shipments/NO_ANSWER").respond(500)
    respx.get(f"{BASE}/v1/shipments/DESK_APPLIED").respond(200, json={"status": "RTO_CONFIRMED"})
    respx.get(f"{BASE}/v1/shipments/DESK_NOT_THERE").respond(200, json={"status": "NDR"})

    assert await jobs.hand_over_interrupted_writes(session_factory, now=now) == 3
    assert await jobs.hand_over_interrupted_writes(session_factory, now=now) == 0

    rows = await conversations_by_awb(session_factory)
    assert {awb: (row.state, row.outcome) for awb, row in rows.items()} == {
        "APPLIED": ("closed", "reattempt"),
        "NOT_THERE": ("handed_to_ops", None),
        "NO_ANSWER": ("handed_to_ops", None),
        "DESK_APPLIED": ("closed", "rto"),
        "DESK_NOT_THERE": ("handed_to_ops", None),
    }
    assert rows["APPLIED"].resolved_at is not None
    async with session_factory() as session:
        [write] = await session.scalars(select(TmsWrite))
        messages = await session.scalars(select(Message.conversation_id))
        # One message each, and none where a person from the desk has the chat.
        assert sorted(messages) == ["APPLIED", "NOT_THERE", "NO_ANSWER"]
    assert (write.status, write.attempts, write.response["status"]) == ("done", 1, "REATTEMPT_SCHEDULED")


@respx.mock
async def test_interrupted_write_is_left_alone_when_the_customer_writes_during_the_check(session_factory, fake_tms):
    now = utcnow()
    async with session_factory() as session:
        await add_conversation(session, "BACK", now, minutes_old=40, replied_ago=10, state="writing",
                               pending={"intent": "rto"})
        await session.commit()

    async def customer_writes_meanwhile(request):
        async with session_factory() as session:
            conversation = await session.get(Conversation, "BACK")
            conversation.state = "collecting"
            await session.commit()          # would hang if the job held the row lock during the call
        return httpx.Response(200, json={"status": "RTO_CONFIRMED"})

    respx.get(f"{BASE}/v1/shipments/BACK").mock(side_effect=customer_writes_meanwhile)
    assert await jobs.hand_over_interrupted_writes(session_factory, now=now) == 0
    assert (await conversations_by_awb(session_factory))["BACK"].state == "collecting"
    assert await count(session_factory, Message) == 0


# ---- opt-out -------------------------------------------------------------------

async def test_a_stop_counts_for_every_conversation_of_the_shipment(session_factory, monkeypatch):
    monkeypatch.setattr(config, "REMINDER_AFTER_MINUTES", 30)
    monkeypatch.setattr(config, "HANDOFF_AFTER_MINUTES", 60)
    now = utcnow()
    long_ago = now - timedelta(minutes=90)
    async with session_factory() as session:
        await add_conversation(session, "S1", now, minutes_old=100, state="opted_out", opted_out=True)
        await session.flush()
        for name, key, reminded in (("NEW", "test-key", None), ("NEW_REMINDED", "test-key", long_ago),
                                    ("OTHER_TENANT", "other-key", None)):
            session.add(Conversation(id=name, awb="S1", tms_api_key=key, pending={},
                                     created_at=long_ago, reminder_sent_at=reminded))
        await session.commit()

    assert await jobs.send_reminders(session_factory, now=now) == 1       # only the other tenant's customer
    assert await jobs.hand_over_silent(session_factory, now=now) == 0
    async with session_factory() as session:
        assert list(await session.scalars(select(Message.conversation_id))) == ["OTHER_TENANT"]


@respx.mock
async def test_opt_outs_that_did_not_reach_the_tms_are_sent_again(session_factory, fake_tms):
    now = utcnow()

    def write_row(awb, status, attempts, minutes_ago, error_code=None):
        return TmsWrite(awb=awb, action="opt-out", payload={}, status=status, attempts=attempts,
                        error_code=error_code, updated_at=now - timedelta(minutes=minutes_ago),
                        idempotency_key=idempotency_key(awb, "opt-out", {}, awb))

    async with session_factory() as session:
        for awb in ("MISSING", "FAILED", "PENDING", "DONE", "REFUSED", "TOO_OFTEN", "JUST_TRIED", "BACKING_OFF"):
            await add_conversation(session, awb, now, minutes_old=600, replied_ago=500,
                                   state="opted_out", opted_out=True)
        # Said STOP a moment ago: the request itself is still sending the write.
        await add_conversation(session, "JUST_NOW", now, minutes_old=600, replied_ago=1,
                               state="opted_out", opted_out=True)
        await add_conversation(session, "NOT_OPTED_OUT", now, minutes_old=600)
        session.add_all([
            write_row("FAILED", "failed", 1, 6, "UNAVAILABLE"),
            write_row("PENDING", "pending", 1, 6),
            write_row("DONE", "done", 1, 400),
            write_row("REFUSED", "failed", 1, 400, "UNAUTHORIZED"),
            write_row("TOO_OFTEN", "failed", jobs.OPT_OUT_MAX_ATTEMPTS, 5000, "UNAVAILABLE"),
            write_row("JUST_TRIED", "failed", 1, 2, "UNAVAILABLE"),
            write_row("BACKING_OFF", "failed", 4, 30, "UNAVAILABLE"),       # waits 40 minutes after 4 tries
        ])
        await session.commit()

    route = respx.post(url__regex=rf"{BASE}/v1/shipments/\w+/opt-out").respond(200, json={"opted_out": True})
    assert await jobs.retry_opt_outs(session_factory, now=now) == 3

    sent = {call.request.url.path.split("/")[3]: call.request.headers["Idempotency-Key"] for call in route.calls}
    assert sent == {awb: idempotency_key(awb, "opt-out", {}, awb) for awb in ("MISSING", "FAILED", "PENDING")}
    assert await jobs.retry_opt_outs(session_factory, now=now) == 0         # all three are done now
    assert route.call_count == 3
    assert await count(session_factory, TmsWrite, TmsWrite.status == "done") == 4
    assert await count(session_factory, Message) == 0                       # never a word to the customer


@respx.mock
async def test_an_opt_out_retry_that_fails_waits_longer_and_a_refusal_ends_it(session_factory, fake_tms):
    now = utcnow()
    async with session_factory() as session:
        await add_conversation(session, "DOWN", now, minutes_old=60, state="opted_out", opted_out=True)
        await add_conversation(session, "UNKNOWN", now, minutes_old=60, state="opted_out", opted_out=True)
        await session.commit()

    down = respx.post(f"{BASE}/v1/shipments/DOWN/opt-out").respond(500)
    respx.get(f"{BASE}/v1/shipments/DOWN").respond(500)
    unknown = respx.post(f"{BASE}/v1/shipments/UNKNOWN/opt-out").respond(
        404, json={"error": {"code": "NOT_FOUND", "message": "No such shipment"}})

    assert await jobs.retry_opt_outs(session_factory, now=now) == 0
    calls_after_one_run = down.call_count
    assert await jobs.retry_opt_outs(session_factory, now=now) == 0         # too soon for DOWN
    assert down.call_count == calls_after_one_run

    assert await jobs.retry_opt_outs(session_factory, now=now + timedelta(minutes=6)) == 0
    assert down.call_count == 2 * calls_after_one_run
    assert unknown.call_count == 1                                          # refused once: never again
    async with session_factory() as session:
        attempts = dict((await session.execute(select(TmsWrite.awb, TmsWrite.attempts))).all())
    assert attempts == {"DOWN": 2, "UNKNOWN": 1}


async def test_silence_job_leaves_a_conversation_alone_while_a_request_is_saving_it(session_factory, monkeypatch):
    monkeypatch.setattr(config, "REMINDER_AFTER_MINUTES", 30)
    monkeypatch.setattr(config, "HANDOFF_AFTER_MINUTES", 60)
    now = utcnow()
    async with session_factory() as session:
        await add_conversation(session, "RACE", now, minutes_old=90, reminded_ago=50)
        await session.commit()

    # A customer's request closes the conversation but has not committed yet.
    async with session_factory() as customer_request:
        conversation = await customer_request.get(Conversation, "RACE")
        conversation.state, conversation.outcome = "closed", "reattempt"
        await customer_request.flush()

        # The job runs in that same moment: the row is locked, so it is skipped
        # and left alone. (Without the lock the job read the old state and
        # its save then overwrote "closed" with "handed_to_ops".)
        assert await jobs.hand_over_silent(session_factory, now=now) == 0
        await customer_request.commit()

    rows = await conversations_by_awb(session_factory)
    assert (rows["RACE"].state, rows["RACE"].outcome) == ("closed", "reattempt")
    assert await jobs.hand_over_silent(session_factory, now=now) == 0   # closed now: nothing to do


# ---- scheduler -------------------------------------------------------------------

async def test_scheduler_registers_the_jobs_and_survives_a_failing_job(monkeypatch):
    monkeypatch.setattr(db, "SessionLocal", object())      # "a database is configured"; never used here
    jobs.start_scheduler()
    first = jobs._scheduler
    jobs.start_scheduler()                                 # a second call must not run every job twice
    assert jobs._scheduler is first
    try:
        scheduled = {job.id: job for job in jobs._scheduler.get_jobs()}
        assert set(scheduled) == {"poll_ndr", "send_reminders", "hand_over_silent",
                                  "hand_over_interrupted_writes", "retry_opt_outs"}
        assert all(job.max_instances == 1 and job.coalesce for job in scheduled.values())
        # A run that fires late (busy event loop) must still run, not be skipped.
        assert all(job.misfire_grace_time is None for job in scheduled.values())
        assert scheduled["poll_ndr"].trigger.interval == timedelta(seconds=config.POLL_INTERVAL_SECONDS)
    finally:
        jobs.stop_scheduler()
    assert jobs._scheduler is None

    async def broken_job(session_factory):
        raise RuntimeError("boom")

    await jobs._run_safely(broken_job)                     # logged, not raised


def test_jobs_rest_between_rounds_when_nobody_uses_the_service(monkeypatch):
    # Keeps the free database asleep most of the time.
    monkeypatch.setattr(jobs, "_last_api_request", None)
    hour = utcnow().replace(minute=0, second=0, microsecond=0)
    due = [minute for minute in range(60) if jobs.jobs_are_due(hour + timedelta(minutes=minute))]
    assert due == [0, 1, 2, 3, 4, 30, 31, 32, 33, 34]
    # A request switches the normal rhythm back on for 90 minutes.
    monkeypatch.setattr(jobs, "_last_api_request", hour)
    assert jobs.jobs_are_due(hour + timedelta(minutes=89))
    assert not jobs.jobs_are_due(hour + timedelta(minutes=100))


async def test_an_api_request_wakes_the_jobs_but_a_health_check_does_not(monkeypatch):
    from app.main import app
    monkeypatch.setattr(jobs, "_last_api_request", None)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        await client.get("/health")
        assert jobs._last_api_request is None
        await client.get("/api/no-such-route")
        assert jobs._last_api_request is not None
