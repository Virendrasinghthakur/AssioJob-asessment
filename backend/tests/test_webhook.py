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
        {**ndr_event("W1"), "customer": {"name": "Forged Name", "phone": "9999999999"}},   # the NDR itself
        {"event": "ndr.created", "data": ndr_event("W2")},
        {"type": "ndr.created", "ndr": ndr_event("W3")},
        {"payload": ndr_event("W4")},
        {"event": "ndr.created", "data": {"awb": "W5"}},
    ]

    caplog.set_level(logging.INFO)
    async with make_http(session_factory) as http:
        for payload in payloads:
            resp = await http.post("/api/webhook/ndr", json=payload)
            assert (resp.status_code, resp.json()) == (200, {"received": True, "started": True})
        # The same event again (the TMS retried, or the poller was first).
        resp = await http.post("/api/webhook/ndr", json=payloads[1])
        assert (resp.status_code, resp.json()) == (200, {"received": True, "started": False})

    assert fetch.call_count == 6                # one TMS read per request
    async with session_factory() as session:
        awbs = sorted(await session.scalars(select(Conversation.awb)))
        names = set(await session.scalars(select(Shipment.customer_name)))
    assert awbs == ["W1", "W2", "W3", "W4", "W5"]
    assert names == {"Asha Rao"}                # customer data in the request body was ignored

    # The log shows the shape of the payload but none of its values.
    assert "['data', 'event']" in caplog.text
    assert "Asha" not in caplog.text and "9000000001" not in caplog.text and "Civil Lines" not in caplog.text


@respx.mock
async def test_bad_bodies_get_400_and_a_tms_failure_still_gets_200(fake_tms):
    # No database is needed: none of these requests gets as far as ingesting.
    async with make_http(session_factory=None) as http:
        for body in ({"event": "ndr.created"}, {"data": {"customer": {}}}, {"awb": ""}, ["W1"]):
            assert (await http.post("/api/webhook/ndr", json=body)).status_code == 400
        assert (await http.post("/api/webhook/ndr", content=b"not json")).status_code == 400

        # The TMS is down while we fetch the full event: answer 200, the poller catches up.
        respx.get(f"{BASE}/v1/ndr").respond(500)
        resp = await http.post("/api/webhook/ndr", json={"event": "ndr.created", "data": {"awb": "W9"}})
        assert (resp.status_code, resp.json()) == (200, {"received": True, "started": False})

        # The TMS does not know the AWB at all.
        respx.get(f"{BASE}/v1/ndr").respond(200, json={"data": [], "next_page": None})
        resp = await http.post("/api/webhook/ndr", json={"awb": "W10"})
        assert (resp.status_code, resp.json()) == (200, {"received": True, "started": False})
