"""Write-back tests: each outcome reaches the TMS exactly once.

respx fakes the TMS and a fake clock replaces sleeping, as in test_tms_client.py.
The tests that take `session` use the real Postgres test schema and are slow
(about 10 seconds each), so the pure-function tests above them stay DB-free.
"""
import asyncio

import httpx
import pytest
import respx
from sqlalchemy import select

from app.models import TimelineEvent, TmsWrite
from app.tms import writeback
from app.tms.client import MAX_TRIES, TMSClient
from app.tms.limiter import RateLimiter
from app.tms.writeback import change_is_applied, execute_write, idempotency_key

BASE = "https://tms.test"
AWB = "DLVS0001"
SCOPE = "conversation-1"       # the id of the conversation whose outcome is written
REATTEMPT = {"date": "2026-12-24", "slot": "morning"}
REATTEMPT_URL = f"{BASE}/v1/shipments/{AWB}/reattempt"
SHIPMENT_URL = f"{BASE}/v1/shipments/{AWB}"

# What the TMS returns after a successful reattempt write.
REATTEMPT_RESPONSE = {
    "awb": AWB, "status": "REATTEMPT_SCHEDULED",
    "next_attempt": {"date": "2026-12-24", "slot": "morning"},
    "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
    "payment_mode": "COD", "payment_link": None, "opted_out": False,
}

# GET /v1/shipments/{awb} before anything was written.
UNTOUCHED_SHIPMENT = {
    "awb": AWB, "brand": "Wakefit", "status": "NDR",
    "payment_mode": "COD", "cod_amount": 399,
    "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
    "next_attempt": None, "opted_out": False, "timeline": [],
}


class FakeTime:
    """A clock that only moves when someone sleeps."""

    def __init__(self):
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
async def client():
    fake_time = FakeTime()
    limiter = RateLimiter(clock=fake_time.clock, sleep=fake_time.sleep)
    tms = TMSClient("test-key", base_url=BASE, limiter=limiter, sleep=fake_time.sleep)
    yield tms
    await tms.close()


async def all_rows(session, model) -> list:
    return list((await session.execute(select(model))).scalars())


# ---- idempotency key (no database) -------------------------------------------

def test_key_is_stable_and_is_a_sha256_hex():
    first = idempotency_key(AWB, "reattempt", REATTEMPT, SCOPE)
    second = idempotency_key(AWB, "reattempt", dict(REATTEMPT), SCOPE)
    assert first == second
    assert len(first) == 64


def test_key_ignores_the_order_of_payload_keys():
    one = idempotency_key(AWB, "reattempt", {"date": "2026-12-24", "slot": "morning"}, SCOPE)
    other = idempotency_key(AWB, "reattempt", {"slot": "morning", "date": "2026-12-24"}, SCOPE)
    assert one == other


def test_key_changes_with_payload_action_and_awb():
    base = idempotency_key(AWB, "reattempt", REATTEMPT, SCOPE)
    assert idempotency_key(AWB, "reattempt", {"date": "2026-12-24", "slot": "evening"}, SCOPE) != base
    assert idempotency_key(AWB, "rto", REATTEMPT, SCOPE) != base
    assert idempotency_key("DLVS0002", "reattempt", REATTEMPT, SCOPE) != base


def test_key_changes_with_the_conversation():
    # The same outcome confirmed in another conversation is a new write.
    assert (idempotency_key(AWB, "reattempt", REATTEMPT, "conversation-1")
            != idempotency_key(AWB, "reattempt", REATTEMPT, "conversation-2"))


# ---- change_is_applied (no database) -----------------------------------------

def test_reattempt_is_applied_when_date_and_slot_match():
    done = {**UNTOUCHED_SHIPMENT, "next_attempt": {"date": "2026-12-24", "slot": "morning"}}
    other_slot = {**UNTOUCHED_SHIPMENT, "next_attempt": {"date": "2026-12-24", "slot": "evening"}}
    assert change_is_applied("reattempt", REATTEMPT, done) is True
    assert change_is_applied("reattempt", REATTEMPT, other_slot) is False
    assert change_is_applied("reattempt", REATTEMPT, UNTOUCHED_SHIPMENT) is False   # next_attempt is null


def test_address_is_applied_when_line1_and_pincode_match():
    wanted = {"line1": "12 MG Road", "landmark": "Near SBI", "pincode": "400014"}
    done = {**UNTOUCHED_SHIPMENT, "address": {"line1": "12 MG Road", "city": "Mumbai", "pincode": "400014"}}
    other_pincode = {**UNTOUCHED_SHIPMENT, "address": {"line1": "12 MG Road", "city": "Mumbai", "pincode": "400013"}}
    assert change_is_applied("address", wanted, done) is True
    assert change_is_applied("address", wanted, other_pincode) is False
    assert change_is_applied("address", wanted, UNTOUCHED_SHIPMENT) is False


def test_payment_mode_is_applied_when_pending_or_a_link_exists():
    wanted = {"mode": "prepaid"}
    pending = {**UNTOUCHED_SHIPMENT, "payment_mode": "PREPAID_PENDING"}
    has_link = {**UNTOUCHED_SHIPMENT, "payment_link": "https://pay.dellivery.example/DLVS0001"}
    assert change_is_applied("payment-mode", wanted, pending) is True
    assert change_is_applied("payment-mode", wanted, has_link) is True
    assert change_is_applied("payment-mode", wanted, UNTOUCHED_SHIPMENT) is False


def test_rto_is_applied_when_status_is_rto_confirmed():
    wanted = {"reason": "customer refused"}
    assert change_is_applied("rto", wanted, {**UNTOUCHED_SHIPMENT, "status": "RTO_CONFIRMED"}) is True
    assert change_is_applied("rto", wanted, UNTOUCHED_SHIPMENT) is False


def test_opt_out_is_applied_when_opted_out_is_true():
    assert change_is_applied("opt-out", {}, {**UNTOUCHED_SHIPMENT, "opted_out": True}) is True
    assert change_is_applied("opt-out", {}, UNTOUCHED_SHIPMENT) is False


def test_unknown_action_is_never_applied():
    assert change_is_applied("teleport", {}, UNTOUCHED_SHIPMENT) is False


# ---- execute_write (database) ------------------------------------------------

@respx.mock
async def test_happy_path_one_post_row_done_and_timeline(session, session_factory, client):
    seen_during_call = []

    async def tms_answers(request):
        # A second connection can only see the row if it was committed before the call.
        async with session_factory() as other:
            seen_during_call.extend(row.status for row in await all_rows(other, TmsWrite))
        return httpx.Response(200, json=REATTEMPT_RESPONSE)

    route = respx.post(REATTEMPT_URL).mock(side_effect=tms_answers)

    result = await execute_write(session, client, AWB, "reattempt", REATTEMPT, SCOPE)

    assert result.ok is True
    assert result.response == REATTEMPT_RESPONSE
    assert result.error_code is None
    assert route.call_count == 1
    key = idempotency_key(AWB, "reattempt", REATTEMPT, SCOPE)
    assert route.calls[0].request.headers["Idempotency-Key"] == key
    assert seen_during_call == ["pending"]

    [row] = await all_rows(session, TmsWrite)
    assert (row.status, row.attempts, row.idempotency_key) == ("done", 1, key)
    assert row.response == REATTEMPT_RESPONSE

    [event] = await all_rows(session, TimelineEvent)
    assert event.awb == AWB
    assert event.type == "tms_write_done"
    assert event.detail == {"action": "reattempt", "status": "done", "error_code": None,
                            "date": "2026-12-24", "slot": "morning"}


@respx.mock
async def test_same_write_twice_sends_one_post(session, client):
    route = respx.post(REATTEMPT_URL).respond(200, json=REATTEMPT_RESPONSE)

    first = await execute_write(session, client, AWB, "reattempt", REATTEMPT, SCOPE)
    # Same outcome, keys in another order: must be recognised as the same write.
    second = await execute_write(session, client, AWB, "reattempt", {"slot": "morning", "date": "2026-12-24"}, SCOPE)

    assert route.call_count == 1
    assert second.ok is True
    assert second.response == first.response
    assert len(await all_rows(session, TmsWrite)) == 1
    assert len(await all_rows(session, TimelineEvent)) == 1     # the replay adds no event


@respx.mock
async def test_a_then_b_then_a_from_three_conversations_sends_three_writes(session, client):
    # Booked morning, changed to evening, changed back to morning, each time in a
    # new conversation. The third write must reach the TMS: answering it from the
    # first `done` row would leave the TMS on "evening".
    evening = {"date": "2026-12-24", "slot": "evening"}
    route = respx.post(REATTEMPT_URL).respond(200, json=REATTEMPT_RESPONSE)

    await execute_write(session, client, AWB, "reattempt", REATTEMPT, "conversation-1")
    await execute_write(session, client, AWB, "reattempt", evening, "conversation-2")
    third = await execute_write(session, client, AWB, "reattempt", REATTEMPT, "conversation-3")

    assert third.ok is True
    assert route.call_count == 3
    keys = [call.request.headers["Idempotency-Key"] for call in route.calls]
    assert len(set(keys)) == 3                  # the TMS replays by key alone, so each needs its own
    rows = await all_rows(session, TmsWrite)
    assert [(row.status, row.payload["slot"]) for row in rows] == [
        ("done", "morning"), ("done", "evening"), ("done", "morning")]


@respx.mock
async def test_same_outcome_for_two_tenants_reaches_each_tenants_tms(session, client):
    # The same AWB under another TMS key is another tenant's shipment. A write
    # we already made for our tenant says nothing about theirs.
    fake_time = FakeTime()
    limiter = RateLimiter(clock=fake_time.clock, sleep=fake_time.sleep)
    other_tenant = TMSClient("other-key", base_url=BASE, limiter=limiter, sleep=fake_time.sleep)
    route = respx.post(REATTEMPT_URL).respond(200, json=REATTEMPT_RESPONSE)

    try:
        ours = await execute_write(session, client, AWB, "reattempt", REATTEMPT, "conversation-ours")
        theirs = await execute_write(session, other_tenant, AWB, "reattempt", REATTEMPT, "conversation-theirs")
    finally:
        await other_tenant.close()

    assert (ours.ok, theirs.ok) == (True, True)
    assert [call.request.headers["Authorization"] for call in route.calls] == ["Bearer test-key", "Bearer other-key"]
    assert len(await all_rows(session, TmsWrite)) == 2


@respx.mock
async def test_response_lost_but_shipment_shows_the_change(session, client):
    payload = {"line1": "12 MG Road", "landmark": "Near SBI", "pincode": "400014"}
    post = respx.post(f"{BASE}/v1/shipments/{AWB}/address").mock(side_effect=httpx.ReadTimeout("response lost"))
    updated = {**UNTOUCHED_SHIPMENT, "address": {"line1": "12 MG Road", "city": "Mumbai", "pincode": "400014"}}
    get = respx.get(SHIPMENT_URL).respond(200, json=updated)

    result = await execute_write(session, client, AWB, "address", payload, SCOPE)

    assert post.call_count == MAX_TRIES
    assert get.call_count == 1
    assert result.ok is True
    assert result.response["address"]["pincode"] == "400014"

    [row] = await all_rows(session, TmsWrite)
    assert row.status == "done"
    assert row.error_code is None

    # The timeline keeps only a masked pincode: no address line, no landmark.
    [event] = await all_rows(session, TimelineEvent)
    assert event.type == "tms_write_done"
    assert event.detail == {"action": "address", "status": "done", "error_code": None, "pincode": "4000**"}


@respx.mock
async def test_response_lost_and_not_applied_then_a_retry_reuses_the_row(session, client):
    lost = [httpx.ReadTimeout("response lost")] * MAX_TRIES
    post = respx.post(REATTEMPT_URL).mock(side_effect=lost + [httpx.Response(200, json=REATTEMPT_RESPONSE)])
    respx.get(SHIPMENT_URL).respond(200, json=UNTOUCHED_SHIPMENT)

    first = await execute_write(session, client, AWB, "reattempt", REATTEMPT, SCOPE)

    assert first.ok is False
    assert first.error_code == "UNAVAILABLE"
    [row] = await all_rows(session, TmsWrite)
    assert (row.status, row.error_code, row.attempts) == ("failed", "UNAVAILABLE", 1)

    second = await execute_write(session, client, AWB, "reattempt", REATTEMPT, SCOPE)

    assert second.ok is True
    [row] = await all_rows(session, TmsWrite)                  # still one row: it was reused
    assert (row.status, row.error_code, row.attempts) == ("done", None, 2)

    # Every POST, first round and retry, carried the same key.
    keys = {call.request.headers["Idempotency-Key"] for call in post.calls}
    assert keys == {idempotency_key(AWB, "reattempt", REATTEMPT, SCOPE)}
    assert post.call_count == MAX_TRIES + 1

    events = await all_rows(session, TimelineEvent)
    assert [event.type for event in events] == ["tms_write_failed", "tms_write_done"]


@respx.mock
async def test_response_lost_and_the_check_also_fails(session, client):
    respx.post(REATTEMPT_URL).mock(side_effect=httpx.ReadTimeout("response lost"))
    get = respx.get(SHIPMENT_URL).respond(500)

    result = await execute_write(session, client, AWB, "reattempt", REATTEMPT, SCOPE)

    assert get.call_count == MAX_TRIES
    assert result.ok is False
    assert result.error_code == "UNAVAILABLE"
    [row] = await all_rows(session, TmsWrite)
    assert (row.status, row.error_code) == ("failed", "UNAVAILABLE")


@respx.mock
async def test_a_write_cut_off_by_the_time_limit_is_checked_and_the_check_is_limited_too(session, client, monkeypatch):
    monkeypatch.setattr("app.tms.client.OPERATION_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(writeback, "READ_BACK_TIMEOUT_SECONDS", 0.02)

    async def never_answers(request):
        await asyncio.sleep(30)

    respx.post(REATTEMPT_URL).mock(side_effect=never_answers)
    get = respx.get(SHIPMENT_URL).respond(200, json={**UNTOUCHED_SHIPMENT, "next_attempt": REATTEMPT})
    assert (await execute_write(session, client, AWB, "reattempt", REATTEMPT, SCOPE)).ok is True
    assert get.call_count == 1

    get.mock(side_effect=never_answers)
    result = await execute_write(session, client, AWB, "reattempt", REATTEMPT, "conversation-2")
    assert (result.ok, result.error_code) == (False, "UNAVAILABLE")


@respx.mock
async def test_4xx_marks_the_row_failed_with_the_tms_code(session, client):
    route = respx.post(REATTEMPT_URL).respond(
        422, json={"error": {"code": "BAD_DATE", "message": "date must be between ..."}})

    result = await execute_write(session, client, AWB, "reattempt", {"date": "2020-01-01", "slot": "morning"}, SCOPE)

    assert route.call_count == 1                                # a 4xx is never retried
    assert result.ok is False
    assert result.response is None
    assert result.error_code == "BAD_DATE"

    [row] = await all_rows(session, TmsWrite)
    assert (row.status, row.error_code, row.attempts) == ("failed", "BAD_DATE", 1)

    [event] = await all_rows(session, TimelineEvent)
    assert event.type == "tms_write_failed"
    assert event.detail["error_code"] == "BAD_DATE"
