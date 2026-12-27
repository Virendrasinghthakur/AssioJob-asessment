"""Customer chat API tests.

Each database test walks one whole scenario, because every test against the
remote Postgres costs about 10 seconds. The TMS is replaced by FakeTMS.

The helpers at the top (make_app, FakeTMS, ndr_event, api_client) are also used
by test_api_ops.py.
"""
import asyncio
import json
from datetime import date

import httpx
from fastapi import FastAPI

from app import events
from app.agent import dates, machine
from app.api import chat
from app.db import get_session

PHONE = "9167021521"
ADDRESS = "108, Civil Lines"
WEDNESDAY = date(2026, 12, 23)      # a fixed "today", so "tomorrow" is never a Sunday


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

class FakeTMS:
    """Stands in for TMSClient: remembers every write and always succeeds."""

    def __init__(self):
        self.writes = []            # (awb, action, payload)
        self.created = []           # (reason_code, language) from create_test_ndr
        self.create_error = None    # set to an exception to make create_test_ndr fail

    async def write(self, awb, action, payload, idempotency_key):
        self.writes.append((awb, action, payload))
        return {"awb": awb, "status": "OK", "payment_link": None}

    async def check_pincode(self, pincode):
        return {"pincode": pincode, "valid": True, "serviceable": True}

    async def get_shipment(self, awb):
        return {"awb": awb}

    async def create_test_ndr(self, reason_code, language=None, customer_name=None):
        if self.create_error is not None:
            raise self.create_error
        self.created.append((reason_code, language))
        return ndr_event("DLVS9001", reason_code=reason_code, language=language)


def ndr_event(awb: str, reason_code: str = "CUSTOMER_NOT_REACHABLE", brand: str = "Wakefit",
              name: str = "Ravi Kumar", city: str = "Mumbai", language: str | None = "en") -> dict:
    """One NDR in the shape the TMS sends it."""
    return {
        "awb": awb, "ndr_id": f"NDR-{awb}", "brand": brand, "reason_code": reason_code,
        "payment_mode": "COD", "cod_amount": 399,
        "customer": {"name": name, "phone": PHONE, "preferred_language": language},
        "address": {"line1": ADDRESS, "landmark": "Near City Mall", "city": city, "pincode": "400013"},
    }


def make_app(session_factory, *routers) -> FastAPI:
    """A small app with only the routers under test, reading from the test schema."""
    app = FastAPI()
    for router in routers:
        app.include_router(router)

    async def test_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = test_session
    return app


def api_client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def use_fakes(monkeypatch, *modules) -> FakeTMS:
    """Replace the TMS in the given API modules, switch the LLM off and fix the date."""
    tms = FakeTMS()
    for module in modules:
        monkeypatch.setattr(module, "get_client", lambda api_key: tms)

    async def no_llm(*args, **kwargs):
        return None

    monkeypatch.setattr(machine.llm, "parse_message", no_llm)
    monkeypatch.setattr(dates, "today_ist", lambda now=None: WEDNESDAY)
    return tms


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

async def test_chat_scenario_reschedule_without_leaking_pii(session_factory, monkeypatch):
    tms = use_fakes(monkeypatch, chat)
    async with session_factory() as session:
        conversation, _ = await machine.start_conversation(session, ndr_event("DLVS0001"), "test-key")
    base = f"/api/chat/{conversation.id}"
    bodies = []                     # every response body, checked for PII at the end

    async with api_client(make_app(session_factory, chat.router)) as http:
        # Opening the link shows the brand and the opening message.
        opened = await http.get(base)
        bodies.append(opened.text)
        assert opened.status_code == 200
        view = opened.json()
        assert set(view) == {"conversation_id", "state", "language", "brand", "messages", "quick_replies"}
        assert (view["conversation_id"], view["state"], view["brand"]) == (conversation.id, "opened", "Wakefit")
        assert [m["sender"] for m in view["messages"]] == ["agent"]
        assert set(view["messages"][0]) == {"id", "sender", "text", "created_at"}

        # A day and a slot: the agent reads it back and waits for a yes.
        asked = await http.post(f"{base}/messages", json={"text": "  tomorrow morning  "})
        bodies.append(asked.text)
        assert asked.status_code == 200
        assert asked.json()["state"] == "awaiting_confirmation"
        assert asked.json()["quick_replies"] == ["Yes", "No"]
        assert [m["sender"] for m in asked.json()["messages"]] == ["agent"]
        assert tms.writes == []     # nothing is written before the customer confirms

        # Yes: one write to the TMS, then the conversation is closed.
        confirmed = await http.post(f"{base}/messages", json={"text": "yes"})
        bodies.append(confirmed.text)
        assert confirmed.json()["state"] == "closed"
        assert len(confirmed.json()["messages"]) == 1
        assert [(awb, action) for awb, action, _ in tms.writes] == [("DLVS0001", "reattempt")]
        assert tms.writes[0][2]["date"] == "2026-12-24"
        assert tms.writes[0][2]["slot"] == "morning"

        # The page now shows all five messages, oldest first.
        final = await http.get(base)
        bodies.append(final.text)
        assert [m["sender"] for m in final.json()["messages"]] == ["agent", "customer", "agent", "customer", "agent"]
        assert final.json()["messages"][1]["text"] == "tomorrow morning"      # stored trimmed

        # Bad input.
        assert (await http.post(f"{base}/messages", json={"text": "   "})).status_code == 422
        assert (await http.post(f"{base}/messages", json={"text": "a" * 2001})).status_code == 422
        assert (await http.post(f"{base}/messages", json={})).status_code == 422
        assert (await http.post(f"{base}/messages", json={"text": " \x00 "})).status_code == 422   # nothing left
        assert (await http.get("/api/chat/no%00pe")).status_code == 404      # a NUL would make Postgres fail
        assert (await http.get("/api/chat/nope")).status_code == 404
        assert (await http.post("/api/chat/nope/messages", json={"text": "hi"})).status_code == 404
        assert (await http.get("/api/chat/nope/events")).status_code == 404

    for body in bodies:
        assert PHONE not in body
        assert ADDRESS not in body
        assert "400013" not in body


async def test_a_flood_of_messages_gets_429_but_stop_always_gets_through(session_factory, monkeypatch):
    use_fakes(monkeypatch, chat)
    monkeypatch.setattr(chat, "MESSAGES_PER_MINUTE", 3)
    async with session_factory() as session:
        one, _ = await machine.start_conversation(session, ndr_event("DLVS0002"), "test-key")
        two, _ = await machine.start_conversation(session, ndr_event("DLVS0003"), "test-key")

    async with api_client(make_app(session_factory, chat.router)) as http:
        async def send(conversation, text):
            return await http.post(f"/api/chat/{conversation.id}/messages", json={"text": text})

        assert [(await send(one, "hello")).status_code for _ in range(4)] == [200, 200, 200, 429]
        assert isinstance((await send(one, "hello")).json()["detail"], str)
        assert (await send(two, "hello")).status_code == 200        # another customer is not affected
        stopped = await send(one, "STOP")
        assert (stopped.status_code, stopped.json()["state"]) == (200, "opted_out")


async def test_event_stream_delivers_events_and_unsubscribes():
    stream = chat.event_stream("chat:abc", keep_alive_seconds=0.05)

    # The first item is a comment; by then the stream is subscribed.
    assert await anext(stream) == ": connected\n\n"
    events.publish("chat:abc", "message", {"id": 7, "sender": "agent", "text": "வணக்கம்"})
    events.publish("chat:other", "message", {"id": 8})       # another chat: must not arrive here

    lines = (await anext(stream)).split("\n")
    assert lines[0] == "event: message"
    assert lines[1].startswith("data: ")
    assert json.loads(lines[1][len("data: "):]) == {"id": 7, "sender": "agent", "text": "வணக்கம்"}
    assert lines[2:] == ["", ""]                               # an empty line ends the event

    # Nothing published: after the timeout a keep-alive comment comes instead.
    assert await asyncio.wait_for(anext(stream), timeout=2) == ": keep-alive\n\n"

    # Closing the stream (what a disconnect does) removes the subscription.
    assert "chat:abc" in events._queues
    await stream.aclose()
    assert "chat:abc" not in events._queues


def test_clean_text_trims_and_removes_nul_characters():
    assert chat.clean_text("  to\x00morrow  ") == "tomorrow"
    assert chat.clean_text(" \x00 ", allow_empty=True) == ""       # the eval hook accepts an empty text


def test_sse_response_has_the_streaming_headers():
    response = chat.sse_response("ops")
    assert response.media_type == "text/event-stream"
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
