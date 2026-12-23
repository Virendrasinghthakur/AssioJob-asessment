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
from app.models import Conversation, Message, Shipment, TimelineEvent, utcnow
from app.tms.client import TMSClient
from app.tms.limiter import RateLimiter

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
    session.add(Conversation(
        id=awb, awb=awb, tms_api_key="test-key", pending={},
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


# ---- scheduler -------------------------------------------------------------------

async def test_scheduler_registers_the_three_jobs_and_survives_a_failing_job(monkeypatch):
    monkeypatch.setattr(db, "SessionLocal", object())      # "a database is configured"; never used here
    jobs.start_scheduler()
    try:
        scheduled = {job.id: job for job in jobs._scheduler.get_jobs()}
        assert set(scheduled) == {"poll_ndr", "send_reminders", "hand_over_silent"}
        assert all(job.max_instances == 1 and job.coalesce for job in scheduled.values())
        assert scheduled["poll_ndr"].trigger.interval == timedelta(seconds=config.POLL_INTERVAL_SECONDS)
    finally:
        jobs.stop_scheduler()
    assert jobs._scheduler is None

    async def broken_job(session_factory):
        raise RuntimeError("boom")

    await jobs._run_safely(broken_job)                     # logged, not raised
