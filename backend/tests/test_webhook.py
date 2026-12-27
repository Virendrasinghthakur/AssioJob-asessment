"""Webhook tests. The router is mounted on a small app of its own, so these
tests do not depend on how main.py wires things."""
import logging

import httpx
import pytest
import respx
from fastapi import FastAPI
from sqlalchemy import select

from app import config
from app.api import webhook
from app.models import Conversation, Shipment
from app.tms.client import TMSClient
from app.tms.limiter import RateLimiter, RollingMinuteCap

BASE = "https://tms.test"


class FakeTime:
    """A clock that only moves when someone sleeps."""

    def __init__(self):
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def open_webhook_with_a_fresh_allowance(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "")
    monkeypatch.setattr(webhook, "_lookups", RollingMinuteCap(webhook.LOOKUPS_PER_MINUTE))


@pytest.fixture
async def fake_tms(monkeypatch):
    fake_time = FakeTime()
    limiter = RateLimiter(clock=fake_time.clock, sleep=fake_time.sleep)
    client = TMSClient("test-key", base_url=BASE, limiter=limiter, sleep=fake_time.sleep)
    monkeypatch.setattr(config, "TMS_API_KEY", "test-key")
    monkeypatch.setattr(webhook, "get_client", lambda api_key: client)
    yield client
    await client.close()


def make_http(session_factory) -> httpx.AsyncClient:
    """An HTTP client that calls the webhook router directly (no network)."""
    app = FastAPI()
    app.include_router(webhook.router)
    app.dependency_overrides[webhook.get_session_factory] = lambda: session_factory
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def ndr_event(awb: str) -> dict:
    return {
        "ndr_id": f"NDR-{awb}", "awb": awb, "brand": "Wakefit", "reason_code": "ADDRESS_ISSUE",
        "payment_mode": "COD", "cod_amount": 399,
        "customer": {"name": "Asha Rao", "phone": "9000000001", "preferred_language": "hi"},
        "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
    }


@respx.mock
async def test_every_accepted_payload_shape_starts_one_conversation(session_factory, fake_tms, caplog):
    # Whatever the body holds, the event itself is always read from the TMS by AWB.
    def tms_ndr(request):
        return httpx.Response(200, json={"data": [ndr_event(request.url.params["awb"])], "next_page": None})

    fetch = respx.get(f"{BASE}/v1/ndr").mock(side_effect=tms_ndr)
    payloads = [
        {**ndr_event("DLVW01"), "customer": {"name": "Forged Name", "phone": "9999999999"}},   # the NDR itself
        {"event": "ndr.created", "data": ndr_event("DLVW02")},
        {"type": "ndr.created", "ndr": ndr_event("DLVW03")},
        {"payload": ndr_event("DLVW04")},
        {"event": "ndr.created", "data": {"awb": "DLVW05"}},
    ]

    caplog.set_level(logging.INFO)
    async with make_http(session_factory) as http:
        for payload in payloads:
            resp = await http.post("/api/webhook/ndr", json=payload)
            assert (resp.status_code, resp.json()) == (200, {"received": True, "started": True})
        # The same event again (the TMS retried, or the poller was first).
        resp = await http.post("/api/webhook/ndr", json=payloads[1])
        assert (resp.status_code, resp.json()) == (200, {"received": True, "started": False})

    assert fetch.call_count == 5                # the repeat was answered from our own database
    async with session_factory() as session:
        awbs = sorted(await session.scalars(select(Conversation.awb)))
        names = set(await session.scalars(select(Shipment.customer_name)))
    assert awbs == ["DLVW01", "DLVW02", "DLVW03", "DLVW04", "DLVW05"]
    assert names == {"Asha Rao"}                # customer data in the request body was ignored

    # The log shows the shape of the payload but none of its values.
    assert "['data', 'event']" in caplog.text
    assert "Asha" not in caplog.text and "9000000001" not in caplog.text and "Civil Lines" not in caplog.text


@respx.mock
async def test_bad_bodies_get_400_and_a_tms_failure_still_gets_200(session_factory, fake_tms, caplog):
    # As in main.py: our own loggers at INFO, libraries (httpx logs every URL) at WARNING.
    caplog.set_level(logging.INFO, logger="app")
    async with make_http(session_factory) as http:
        for body in ({"event": "ndr.created"}, {"data": {"customer": {}}}, {"awb": ""}, ["DLVW01"]):
            assert (await http.post("/api/webhook/ndr", json=body)).status_code == 400
        assert (await http.post("/api/webhook/ndr", content=b"not json")).status_code == 400

        # An "awb" that is not letters and digits of a sensible length is refused
        # before anything is done with it: no TMS request (respx would fail on an
        # unmocked call) and no log line.
        for awb in ("Asha Rao 9000000001", "DLVW01\nforged log line", "W1", "D" * 41):
            assert (await http.post("/api/webhook/ndr", json={"awb": awb})).status_code == 400
        assert "Asha" not in caplog.text and "forged" not in caplog.text

        # The TMS is down while we fetch the full event: answer 200, the poller catches up.
        respx.get(f"{BASE}/v1/ndr").respond(500)
        resp = await http.post("/api/webhook/ndr", json={"event": "ndr.created", "data": {"awb": "DLVW09"}})
        assert (resp.status_code, resp.json()) == (200, {"received": True, "started": False})

        # The TMS does not know the AWB at all.
        respx.get(f"{BASE}/v1/ndr").respond(200, json={"data": [], "next_page": None})
        resp = await http.post("/api/webhook/ndr", json={"awb": "DLVW10"})
        assert (resp.status_code, resp.json()) == (200, {"received": True, "started": False})

    # A value of the right shape can still be a phone number, so the AWB from the
    # request is never logged while the TMS has not confirmed it.
    assert "DLVW09" not in caplog.text and "DLVW10" not in caplog.text


@respx.mock
async def test_a_closed_ndr_does_not_open_a_chat(session_factory, fake_tms):
    closed = {**ndr_event("DLVW20"), "status": "closed"}
    respx.get(f"{BASE}/v1/ndr").respond(200, json={"data": [closed], "next_page": None})

    async with make_http(session_factory) as http:
        resp = await http.post("/api/webhook/ndr", json={"awb": "DLVW20"})
    assert (resp.status_code, resp.json()) == (200, {"received": True, "started": False})

    async with session_factory() as session:
        assert list(await session.scalars(select(Conversation.awb))) == []


async def test_the_secret_is_required_when_one_is_configured(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "long-random-text")
    async with make_http(None) as http:
        async def status(**kwargs):
            # An empty body: a caller with the right secret gets past the check, to the 400.
            return (await http.post("/api/webhook/ndr", json={}, **kwargs)).status_code

        assert await status() == 401
        assert await status(params={"token": "wrong"}) == 401
        assert await status(params={"token": "ünïcode"}) == 401
        assert await status(headers={"X-Webhook-Secret": "wrong"}) == 401
        assert await status(params={"token": "long-random-text"}) == 400
        assert await status(headers={"X-Webhook-Secret": "long-random-text"}) == 400


@respx.mock
async def test_a_flood_of_made_up_awbs_cannot_use_up_the_tms_allowance(session_factory, fake_tms, monkeypatch):
    clock = FakeTime()
    monkeypatch.setattr(webhook, "_lookups", RollingMinuteCap(2, clock=clock.clock))
    lookups = respx.get(f"{BASE}/v1/ndr").respond(200, json={"data": [], "next_page": None})

    async with make_http(session_factory) as http:
        async def status(awb):
            return (await http.post("/api/webhook/ndr", json={"awb": awb})).status_code

        assert [await status(awb) for awb in ("DLVX01", "DLVX02", "DLVX03")] == [200, 200, 429]
        assert lookups.call_count == 2              # refused before the TMS was asked
        clock.now += 60
        assert await status("DLVX03") == 200
