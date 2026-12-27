"""TMS client and limiter tests. respx fakes the TMS; no real waiting happens."""
import asyncio
import logging

import httpx
import pytest
import respx

from app.tms import client as client_module
from app.tms.client import MAX_TRIES, TMSClient, TMSError, TMSUnavailable, get_client
from app.tms.limiter import RateLimiter

BASE = "https://tms.test"


class FakeTime:
    """A clock that only moves when someone sleeps."""

    def __init__(self):
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def fake_time():
    return FakeTime()


@pytest.fixture
async def client(fake_time):
    limiter = RateLimiter(clock=fake_time.clock, sleep=fake_time.sleep)
    tms = TMSClient("test-key", base_url=BASE, limiter=limiter, sleep=fake_time.sleep)
    yield tms
    await tms.close()


# ---- limiter ---------------------------------------------------------------

async def test_limiter_allows_25_then_waits_for_the_window(fake_time):
    limiter = RateLimiter(max_requests=25, clock=fake_time.clock, sleep=fake_time.sleep)
    for _ in range(25):
        await limiter.acquire()
    assert fake_time.sleeps == []          # the first 25 go straight through

    await limiter.acquire()                # number 26 must wait a full window
    assert fake_time.now == 60.0


async def test_limiter_block_for_delays_the_next_request(fake_time):
    limiter = RateLimiter(clock=fake_time.clock, sleep=fake_time.sleep)
    limiter.block_for(53)
    await limiter.acquire()
    assert fake_time.now == 53.0


# ---- retries -----------------------------------------------------------------

@respx.mock
async def test_sends_bearer_key(client):
    route = respx.get(f"{BASE}/v1/shipments/A1").respond(200, json={"awb": "A1"})
    assert await client.get_shipment("A1") == {"awb": "A1"}
    assert route.calls[0].request.headers["Authorization"] == "Bearer test-key"


@respx.mock
async def test_retries_5xx_then_succeeds(client):
    route = respx.get(f"{BASE}/v1/shipments/A1").mock(side_effect=[
        httpx.Response(500, json={"error": {"code": "INTERNAL", "message": "Upstream timeout"}}),
        httpx.Response(503),
        httpx.Response(200, json={"awb": "A1"}),
    ])
    assert await client.get_shipment("A1") == {"awb": "A1"}
    assert route.call_count == 3


@respx.mock
async def test_retries_timeouts_and_connection_errors(client):
    route = respx.get(f"{BASE}/v1/shipments/A1").mock(side_effect=[
        httpx.ReadTimeout("slow"),
        httpx.ConnectError("down"),
        httpx.Response(200, json={"awb": "A1"}),
    ])
    assert await client.get_shipment("A1") == {"awb": "A1"}
    assert route.call_count == 3


@respx.mock
async def test_gives_up_after_max_tries(client):
    route = respx.get(f"{BASE}/v1/shipments/A1").respond(500)
    with pytest.raises(TMSUnavailable):
        await client.get_shipment("A1")
    assert route.call_count == MAX_TRIES


@respx.mock
async def test_backoff_grows(client, fake_time):
    respx.get(f"{BASE}/v1/shipments/A1").respond(500)
    with pytest.raises(TMSUnavailable):
        await client.get_shipment("A1")
    waits = fake_time.sleeps
    assert len(waits) == MAX_TRIES - 1
    # base 0.5, 1, 2, 4 with up to 50% jitter on top
    for wait, base in zip(waits, [0.5, 1, 2, 4]):
        assert base <= wait <= base * 1.5


@respx.mock
async def test_429_waits_for_retry_after(client, fake_time):
    route = respx.get(f"{BASE}/v1/shipments/A1").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "53"},
                       json={"error": {"code": "RATE_LIMITED", "message": "Too many requests"}}),
        httpx.Response(200, json={"awb": "A1"}),
    ])
    assert await client.get_shipment("A1") == {"awb": "A1"}
    assert route.call_count == 2
    assert fake_time.sleeps == [53.0]


@respx.mock
async def test_4xx_is_not_retried_and_carries_the_code(client):
    route = respx.post(f"{BASE}/v1/shipments/A1/reattempt").respond(
        422, json={"error": {"code": "BAD_DATE", "message": "date must be between ..."}})
    with pytest.raises(TMSError) as caught:
        await client.write("A1", "reattempt", {"date": "2020-01-01", "slot": "morning"}, "key-1")
    assert caught.value.status == 422
    assert caught.value.code == "BAD_DATE"
    assert route.call_count == 1


@respx.mock
async def test_2xx_with_an_unreadable_body_is_retried_like_a_lost_response(client):
    # An empty 200 and a 204 used to escape as JSONDecodeError (a 500 for our caller).
    route = respx.post(f"{BASE}/v1/shipments/A1/rto").mock(side_effect=[
        httpx.Response(200),
        httpx.Response(204),
        httpx.Response(200, json={"awb": "A1", "status": "RTO_CONFIRMED"}),
    ])
    assert (await client.write("A1", "rto", {"reason": "x"}, "key-1"))["status"] == "RTO_CONFIRMED"
    assert [call.request.headers["Idempotency-Key"] for call in route.calls] == ["key-1"] * 3

    # If it never gets better the caller sees TMSUnavailable, which makes the
    # write-back read the shipment.
    respx.post(f"{BASE}/v1/shipments/A2/rto").respond(200, text="not json")
    with pytest.raises(TMSUnavailable):
        await client.write("A2", "rto", {"reason": "x"}, "key-2")


@respx.mock
async def test_the_pincode_is_not_logged_when_a_check_fails(client, caplog):
    respx.get(f"{BASE}/v1/pincodes/400013").respond(500)
    caplog.set_level(logging.WARNING)
    with pytest.raises(TMSUnavailable) as caught:
        await client.check_pincode("400013")
    assert "400013" not in caplog.text and "400013" not in str(caught.value)
    assert "/v1/pincodes/******" in caplog.text


def test_retry_after_is_always_a_sensible_wait():
    def seconds(value):
        return client_module._retry_after_seconds(httpx.Response(429, headers={"Retry-After": value}))

    assert seconds("53") == 53
    assert seconds("86400") == client_module.MAX_RETRY_AFTER
    assert seconds("-5") == seconds("0") == 1
    for useless in ("inf", "-inf", "nan", "soon", "", "Wed, 21 Oct 2026 07:28:00 GMT"):
        assert seconds(useless) == client_module.DEFAULT_RETRY_AFTER
    assert client_module._retry_after_seconds(httpx.Response(429)) == client_module.DEFAULT_RETRY_AFTER


@respx.mock
async def test_429s_do_not_use_up_the_tries_but_are_bounded(client):
    limited = httpx.Response(429, headers={"Retry-After": "1"})
    route = respx.get(f"{BASE}/v1/shipments/A1").mock(side_effect=[
        limited, limited, limited, httpx.Response(500), httpx.Response(500), limited, httpx.Response(500),
        httpx.Response(200, json={"awb": "A1"}),
    ])
    assert await client.get_shipment("A1") == {"awb": "A1"}
    assert route.call_count == 8

    route = respx.get(f"{BASE}/v1/shipments/A2").mock(return_value=limited)
    with pytest.raises(TMSUnavailable):
        await client.get_shipment("A2")
    assert route.call_count == client_module.MAX_RATE_LIMIT_WAITS + 1


@respx.mock
async def test_one_operation_ends_in_time_as_unavailable(client, monkeypatch):
    monkeypatch.setattr(client_module, "OPERATION_TIMEOUT_SECONDS", 0.05)

    async def never_answers(request):
        await asyncio.sleep(30)

    respx.post(f"{BASE}/v1/shipments/A1/rto").mock(side_effect=never_answers)
    with pytest.raises(TMSUnavailable):
        await client.write("A1", "rto", {"reason": "x"}, "key-1")

    # Queueing behind the rate limit counts too, and the queue still works afterwards.
    respx.get(f"{BASE}/v1/shipments/A2").respond(200, json={"awb": "A2"})
    waiting = TMSClient("k", base_url=BASE)
    waiting.limiter.block_for(0.2)
    with pytest.raises(TMSUnavailable):
        await waiting.get_shipment("A2")
    await asyncio.sleep(0.2)
    assert await waiting.get_shipment("A2") == {"awb": "A2"}


# ---- writes ------------------------------------------------------------------

@respx.mock
async def test_write_reuses_the_same_idempotency_key_on_retry(client):
    route = respx.post(f"{BASE}/v1/shipments/A1/reattempt").mock(side_effect=[
        httpx.ReadTimeout("response lost"),
        httpx.Response(200, json={"awb": "A1", "status": "REATTEMPT_SCHEDULED"}),
    ])
    await client.write("A1", "reattempt", {"date": "2026-12-24", "slot": "morning"}, "key-1")
    keys = [call.request.headers["Idempotency-Key"] for call in route.calls]
    assert keys == ["key-1", "key-1"]


@respx.mock
async def test_posts_without_an_idempotency_key_are_not_repeated_after_a_lost_response(client):
    # The TMS may have created the NDR before the response was lost; a second
    # POST would create a second one.
    create = respx.post(f"{BASE}/v1/sandbox/ndr").mock(side_effect=httpx.ReadTimeout("response lost"))
    with pytest.raises(TMSUnavailable):
        await client.create_test_ndr("ADDRESS_ISSUE")
    assert create.call_count == 1

    register = respx.post(f"{BASE}/v1/webhooks").respond(200)       # 200 with an empty body
    with pytest.raises(TMSUnavailable):
        await client.register_webhook("https://example.test/hook")
    assert register.call_count == 1

    # A 5xx is an answer, not a lost one: that is still retried.
    create.mock(side_effect=[httpx.Response(500), httpx.Response(201, json={"awb": "DLVS1"})])
    assert await client.create_test_ndr("ADDRESS_ISSUE") == {"awb": "DLVS1"}
    assert create.call_count == 3


# ---- pagination ----------------------------------------------------------------

@respx.mock
async def test_iter_ndr_follows_next_page_until_null(client):
    def page(request):
        number = int(request.url.params["page"])
        return httpx.Response(200, json={
            "data": [{"awb": f"A{number}"}],
            "page": number, "per_page": 50, "total": 3,
            "next_page": number + 1 if number < 3 else None,
        })

    route = respx.get(f"{BASE}/v1/ndr").mock(side_effect=page)
    awbs = [event["awb"] async for event in client.iter_ndr()]
    assert awbs == ["A1", "A2", "A3"]
    assert route.call_count == 3
    assert route.calls[0].request.url.params["status"] == "open"


@respx.mock
async def test_get_ndr_returns_none_when_unknown(client):
    respx.get(f"{BASE}/v1/ndr").respond(200, json={"data": [], "next_page": None})
    assert await client.get_ndr("NOPE") is None


@respx.mock
async def test_iter_ndr_stops_when_next_page_does_not_advance(client):
    # A TMS that keeps answering "next_page: 1" must not make us loop for ever.
    route = respx.get(f"{BASE}/v1/ndr").respond(200, json={"data": [{"awb": "A1"}], "next_page": 1})
    assert [event["awb"] async for event in client.iter_ndr()] == ["A1"]
    assert route.call_count == 1

    route = respx.get(f"{BASE}/v1/ndr").respond(200, json={"data": [{"awb": "A1"}], "next_page": "2"})
    assert [event["awb"] async for event in client.iter_ndr()] == ["A1"]


@respx.mock
async def test_iter_ndr_pauses_between_pages_when_asked(client, fake_time):
    pages = {"1": 2, "2": 3, "3": None}
    respx.get(f"{BASE}/v1/ndr").mock(side_effect=lambda request: httpx.Response(
        200, json={"data": [], "next_page": pages[request.url.params["page"]]}))
    assert [event async for event in client.iter_ndr(pause_seconds=3)] == []
    assert fake_time.sleeps == [3, 3]      # before pages 2 and 3, not before the first or after the last


@respx.mock
async def test_an_ndr_answer_without_a_list_of_events_means_unavailable(client):
    route = respx.get(f"{BASE}/v1/ndr")
    for body in ({}, {"data": None}, {"data": "x"}, {"data": ["x"]}):
        route.respond(200, json=body)
        with pytest.raises(TMSUnavailable):
            await client.get_ndr("A1")
        with pytest.raises(TMSUnavailable):
            [event async for event in client.iter_ndr()]


# ---- one client per key ----------------------------------------------------------

async def test_get_client_gives_each_key_its_own_limiter():
    a, b = get_client("key-a"), get_client("key-b")
    assert a is get_client("key-a")
    assert a is not b
    assert a.limiter is not b.limiter
    await a.close()
    await b.close()


@respx.mock
async def test_made_up_keys_cannot_fill_the_memory(monkeypatch):
    monkeypatch.setattr(client_module, "_clients", type(client_module._clients)())
    first = get_client("key-0")
    for number in range(1, client_module.MAX_CLIENTS):
        get_client(f"key-{number}")
    assert get_client("key-0") is first            # still remembered, and now the most recently used

    get_client("one-key-too-many")
    assert len(client_module._clients) == client_module.MAX_CLIENTS
    assert "key-1" not in client_module._clients   # the one used longest ago was dropped
    assert "key-0" in client_module._clients

    # Clients share the connections but each sends its own key.
    route = respx.get(f"{BASE}/v1/shipments/A1").respond(200, json={"awb": "A1"})
    for key in ("key-a", "key-b"):
        await TMSClient(key, base_url=BASE).get_shipment("A1")
    assert [call.request.headers["Authorization"] for call in route.calls] == ["Bearer key-a", "Bearer key-b"]
    await first.close()
