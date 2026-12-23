"""TMS client and limiter tests. respx fakes the TMS; no real waiting happens."""
import httpx
import pytest
import respx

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


# ---- one client per key ----------------------------------------------------------

async def test_get_client_gives_each_key_its_own_limiter():
    a, b = get_client("key-a"), get_client("key-b")
    assert a is get_client("key-a")
    assert a is not b
    assert a.limiter is not b.limiter
    await a.close()
    await b.close()
