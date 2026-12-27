"""Ops console API tests.

Few and broad on purpose: every test here uses the remote Postgres test schema
(about 10 seconds each). The list and metrics tests share one hand-built data
set, described in `seed()`, so the expected numbers can be checked by hand.
"""
from collections import deque
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app import config, events
from app.agent import machine
from app.api import chat, ops
from app.models import Conversation, Message, Shipment, TimelineEvent, TmsWrite
from app.tms.client import TMSError, TMSUnavailable
from tests.test_api_chat import ADDRESS, PHONE, api_client, make_app, ndr_event, use_fakes

T0 = datetime(2026, 12, 23, 6, 0, tzinfo=timezone.utc)

SUMMARY_KEYS = {
    "id", "awb", "brand", "reason_code", "state", "outcome", "language", "human_takeover", "opted_out",
    "customer_name", "customer_phone_masked", "city", "last_message", "last_message_at", "created_at", "resolved_at",
}


def minutes(count: int) -> datetime:
    return T0 + timedelta(minutes=count)


# One row per conversation:
# (id, brand, reason, customer, language, state, outcome, resolved after N minutes, last agent message after N minutes)
SEED = [
    ("c1", "Wakefit",       "CUSTOMER_NOT_REACHABLE", "Ravi Kumar",   "en",       "closed",        "reattempt",      10,   10),
    ("c2", "boAt",          "ADDRESS_ISSUE",          "Priya Sharma", "hi",       "closed",        "address_update", 20,   20),
    ("c3", "Mamaearth",     "CUSTOMER_REFUSED",       "Arun Raj",     "ta",       "closed",        "rto",            60,   60),
    ("c4", "Wakefit",       "CUSTOMER_NOT_REACHABLE", "Sunita Devi",  "hinglish", "handed_to_ops", None,             None, 30),
    ("c5", "boAt",          "COD_NOT_READY",          "Imran Khan",   "en",       "opted_out",     "opt_out",        1,    1),
    ("c6", "Wakefit Sleep", "CUSTOMER_NOT_REACHABLE", "Meena Iyer",   "en",       "opened",        None,             None, None),
]


async def seed(session_factory) -> None:
    """Six conversations, all created at T0.

    c1 to c5 each have one agent message; c1 also has an earlier customer
    message. c6 has no message at all and is under human takeover. c5 opted out.
    Three LLM fallback calls were made in total.
    """
    async with session_factory() as session:
        for number, (cid, brand, reason, name, language, state, outcome, resolved, last) in enumerate(SEED, start=1):
            awb = f"DLVB000{number}"
            session.add(Shipment(awb=awb, brand=brand, reason_code=reason, customer_name=name,
                                 customer_phone=PHONE, city="Pune" if cid == "c2" else "Mumbai", tms_api_key="k"))
            await session.flush()       # the shipment must exist before the conversation points at it
            session.add(Conversation(
                id=cid, awb=awb, state=state, language=language, outcome=outcome, tms_api_key="k",
                human_takeover=(cid == "c6"), opted_out=(cid == "c5"), created_at=T0,
                resolved_at=minutes(resolved) if resolved is not None else None,
            ))
            await session.flush()
            if cid == "c1":
                session.add(Message(conversation_id=cid, sender="customer", text="tomorrow", created_at=minutes(5)))
                await session.flush()   # keeps the message ids in time order
            if last is not None:
                session.add(Message(conversation_id=cid, sender="agent", text=f"last of {cid}", created_at=minutes(last)))
        for _ in range(3):
            session.add(TimelineEvent(awb="DLVB0001", type="llm_fallback_used", detail={}))
        await session.commit()


async def ids(http, query: str = "") -> list[str]:
    response = await http.get(f"/api/ops/conversations{query}")
    assert response.status_code == 200
    return [row["id"] for row in response.json()["data"]]


async def test_list_sort_filters_and_pagination(session_factory):
    await seed(session_factory)
    async with api_client(make_app(session_factory, ops.router)) as http:
        # Newest message first; c6 has no message, so it comes last.
        everything = await http.get("/api/ops/conversations")
        body = everything.json()
        assert [row["id"] for row in body["data"]] == ["c3", "c4", "c2", "c1", "c5", "c6"]
        assert (body["total"], body["page"], body["per_page"]) == (6, 1, 25)
        assert PHONE not in everything.text

        by_id = {row["id"]: row for row in body["data"]}
        assert set(by_id["c1"]) == SUMMARY_KEYS
        assert by_id["c1"]["last_message"] == "last of c1"
        assert datetime.fromisoformat(by_id["c1"]["last_message_at"]) == minutes(10)
        assert by_id["c1"]["customer_phone_masked"] == "******1521"
        assert (by_id["c1"]["awb"], by_id["c1"]["outcome"], by_id["c1"]["city"]) == ("DLVB0001", "reattempt", "Mumbai")
        assert (by_id["c6"]["last_message"], by_id["c6"]["last_message_at"]) == (None, None)
        assert by_id["c6"]["human_takeover"] is True and by_id["c5"]["opted_out"] is True

        # Filters, one at a time and combined.
        assert await ids(http, "?state=closed") == ["c3", "c2", "c1"]
        assert await ids(http, "?reason_code=CUSTOMER_NOT_REACHABLE") == ["c4", "c1", "c6"]
        assert await ids(http, "?language=hi") == ["c2"]
        assert await ids(http, "?brand=WAKE") == ["c4", "c1", "c6"]       # partial, any case
        assert await ids(http, "?q=dlvb0003") == ["c3"]                   # AWB
        assert await ids(http, "?q=priya") == ["c2"]                      # customer name
        assert await ids(http, "?q=BOAT") == ["c2", "c5"]                 # brand
        assert await ids(http, "?q=pune") == ["c2"]                       # city
        assert await ids(http, "?q=%25") == []                            # a typed % is not a wildcard
        # A NUL character (Postgres cannot compare it) is dropped instead of causing a 500.
        assert await ids(http, "?q=pri%00ya") == ["c2"]
        assert await ids(http, "?state=clo%00sed&brand=wakefit%00") == ["c1"]
        assert (await http.get("/api/ops/conversations/c%001")).status_code == 404
        assert await ids(http, "?state=closed&brand=wakefit") == ["c1"]

        # The tabs, and the outcome filter behind the donut chart.
        assert await ids(http, "?view=needs_person") == ["c4", "c6"]      # handed over, or taken over
        assert await ids(http, "?view=in_progress") == []                 # c6 is open, but a person has it
        assert await ids(http, "?view=rescued") == ["c2", "c1"]
        assert await ids(http, "?outcome=rto") == ["c3"]
        assert (await http.get("/api/ops/conversations?view=nope")).status_code == 422

        # Pagination: total counts every match, not only this page.
        second = (await http.get("/api/ops/conversations?per_page=2&page=2")).json()
        assert [row["id"] for row in second["data"]] == ["c2", "c1"]
        assert (second["total"], second["page"], second["per_page"]) == (6, 2, 2)
        assert await ids(http, "?per_page=2&page=4") == []
        assert (await http.get("/api/ops/conversations?per_page=101")).status_code == 422
        assert (await http.get("/api/ops/conversations?page=0")).status_code == 422

        # A very long last message reaches the list only as a short preview.
        async with session_factory() as session:
            session.add(Message(conversation_id="c6", sender="customer", text="x" * 5000, created_at=minutes(90)))
            await session.commit()
        first = (await http.get("/api/ops/conversations?per_page=1")).json()["data"][0]
        assert (first["id"], first["last_message"]) == ("c6", "x" * ops.LAST_MESSAGE_PREVIEW_LENGTH)
        assert len((await http.get("/api/ops/conversations/c6")).json()["messages"][0]["text"]) == 5000    # the detail keeps it whole


async def test_metrics_empty_then_hand_checked_numbers(session_factory, monkeypatch):
    monkeypatch.setattr(config, "CHANNEL_COST_PER_CONVERSATION_INR", 1.5)
    monkeypatch.setattr(config, "LLM_COST_PER_CALL_INR", 0.5)
    async with api_client(make_app(session_factory, ops.router)) as http:
        empty = (await http.get("/api/ops/metrics")).json()
        assert empty == {
            "total": 0, "contacted": 0, "resolved": 0, "rescued": 0, "rescued_pct": 0,
            "handed_to_ops": 0, "opted_out": 0, "median_minutes_to_resolve": None,
            "by_outcome": {}, "by_reason": {}, "cost_per_rescued_inr": None,
        }

        await seed(session_factory)
        assert (await http.get("/api/ops/metrics")).json() == {
            "total": 6,
            "contacted": 5,                     # c6 never got a message
            "resolved": 3,                      # c1, c2, c3
            "rescued": 2,                       # c1 (reattempt), c2 (address_update)
            "rescued_pct": 40.0,                # 2 of 5
            "handed_to_ops": 2,                 # c4 by state, c6 by takeover
            "opted_out": 1,                     # c5
            "median_minutes_to_resolve": 20.0,  # median of 10, 20, 60; c5's opt-out does not count
            "by_outcome": {"reattempt": 1, "address_update": 1, "rto": 1, "opt_out": 1},
            "by_reason": {"CUSTOMER_NOT_REACHABLE": 3, "ADDRESS_ISSUE": 1, "CUSTOMER_REFUSED": 1, "COD_NOT_READY": 1},
            "cost_per_rescued_inr": 4.5,        # (5 x 1.5 + 3 x 0.5) / 2
        }
        before = (await http.get("/api/ops/metrics")).json()

        # The shipment of c1 was started a second time earlier on: that older
        # conversation got an agent message and was then closed as `superseded`.
        # It is the same shipment, so no number may change except by_outcome.
        async with session_factory() as session:
            session.add(Conversation(id="c0", awb="DLVB0001", state="closed", language="en", outcome="superseded",
                                     tms_api_key="k", created_at=T0, resolved_at=minutes(2)))
            await session.flush()
            session.add(Message(conversation_id="c0", sender="agent", text="opening of c0", created_at=minutes(1)))
            await session.commit()
        after = (await http.get("/api/ops/metrics")).json()
        assert after["by_outcome"] == {**before["by_outcome"], "superseded": 1}
        assert {**after, "by_outcome": before["by_outcome"]} == before     # total 6, contacted 5, rescued 40 %


async def test_detail_shows_timeline_and_writes_but_no_phone_or_tms_response(session_factory):
    async with session_factory() as session:
        conversation, _ = await machine.start_conversation(session, ndr_event("DLVS0002"), "test-key")
        session.add(TmsWrite(awb="DLVS0002", action="address", idempotency_key="key-1", status="done", attempts=1,
                             payload={"line1": "12 MG Road", "landmark": "Metro", "pincode": "560001"},
                             response={"secret": "RAW-TMS-RESPONSE"}))
        session.add(TmsWrite(awb="OTHER", action="rto", idempotency_key="key-2", payload={}))   # another shipment
        await session.commit()

    async with api_client(make_app(session_factory, ops.router)) as http:
        response = await http.get(f"/api/ops/conversations/{conversation.id}")
        assert response.status_code == 200
        detail = response.json()
        assert set(detail) == {"conversation", "shipment", "messages", "timeline", "tms_writes"}
        assert set(detail["conversation"]) == SUMMARY_KEYS
        # The summary carries a preview of the last message; the full text is in `messages`.
        assert detail["conversation"]["last_message"] == detail["messages"][-1]["text"][:ops.LAST_MESSAGE_PREVIEW_LENGTH]

        assert detail["shipment"] == {
            "awb": "DLVS0002", "brand": "Wakefit", "reason_code": "CUSTOMER_NOT_REACHABLE",
            "payment_mode": "COD", "cod_amount": 399, "address_line1": ADDRESS, "landmark": "Near City Mall",
            "city": "Mumbai", "pincode": "400013", "customer_name": "Ravi Kumar",
            "customer_phone_masked": "******1521",
        }
        assert [m["sender"] for m in detail["messages"]] == ["agent"]

        # Oldest first: the NDR arrived, then the opening message went out.
        assert [event["type"] for event in detail["timeline"]] == ["ndr_received", "message_sent"]
        assert set(detail["timeline"][0]) == {"id", "type", "detail", "created_at"}

        assert len(detail["tms_writes"]) == 1       # the other shipment's write is not shown
        write = detail["tms_writes"][0]
        assert set(write) == {"id", "action", "status", "payload", "attempts", "error_code", "updated_at"}
        assert (write["action"], write["status"], write["payload"]["pincode"]) == ("address", "done", "560001")

        assert PHONE not in response.text
        assert "RAW-TMS-RESPONSE" not in response.text

        # After a switch to prepaid the card must not say COD any more.
        async with session_factory() as session:
            session.add(TmsWrite(awb="DLVS0002", action="payment-mode", idempotency_key="key-3", status="done", payload={}))
            await session.commit()
        after = (await http.get(f"/api/ops/conversations/{conversation.id}")).json()
        assert after["shipment"]["payment_mode"] == "PREPAID_PENDING"
        assert (await http.get("/api/ops/conversations/nope")).status_code == 404


async def test_takeover_ops_message_silent_agent_then_release(session_factory, monkeypatch):
    use_fakes(monkeypatch, chat, ops)
    async with session_factory() as session:
        conversation, _ = await machine.start_conversation(session, ndr_event("DLVS0003"), "test-key")
    cid = conversation.id
    base = f"/api/ops/conversations/{cid}"
    customer_screen = events.subscribe(f"chat:{cid}")     # what the customer's open chat page would receive

    try:
        async with api_client(make_app(session_factory, ops.router, chat.router)) as http:
            taken = await http.post(f"{base}/takeover")
            assert taken.status_code == 200
            assert set(taken.json()) == SUMMARY_KEYS
            assert taken.json()["human_takeover"] is True
            await http.post(f"{base}/takeover")           # a second click changes nothing

            sent = await http.post(f"{base}/messages", json={"text": "Hello, this is Asha from the delivery desk."})
            assert sent.status_code == 200
            assert set(sent.json()) == {"id", "sender", "text", "created_at"}
            assert sent.json()["sender"] == "ops"
            assert customer_screen.get_nowait() == ("message", sent.json())

            # During takeover the customer's message is stored but the agent stays silent.
            quiet = await http.post(f"/api/chat/{cid}/messages", json={"text": "tomorrow morning"})
            assert quiet.json() == {"messages": [], "state": "opened", "quick_replies": []}

            released = await http.post(f"{base}/release")
            assert released.json()["human_takeover"] is False
            assert released.json()["last_message"] == "tomorrow morning"

            # Released: the agent answers again.
            answered = await http.post(f"/api/chat/{cid}/messages", json={"text": "tomorrow morning"})
            assert [m["sender"] for m in answered.json()["messages"]] == ["agent"]

            detail = (await http.get(base)).json()
            assert [m["sender"] for m in detail["messages"]] == ["agent", "ops", "customer", "customer", "agent"]
            types = [event["type"] for event in detail["timeline"]]
            assert types.count("human_takeover") == 1
            assert types.count("human_release") == 1
            ops_event = next(event for event in detail["timeline"] if event["type"] == "ops_message_sent")
            assert ops_event["detail"] == {}              # the text is not copied into the timeline

            # A conversation the agent handed over stays `handed_to_ops` after a release.
            async with session_factory() as session:
                row = await session.get(Conversation, cid)
                row.state = "handed_to_ops"
                await session.commit()
            await http.post(f"{base}/takeover")
            assert (await http.post(f"{base}/release")).json()["state"] == "handed_to_ops"

            for path in ("takeover", "release", "messages"):
                assert (await http.post(f"/api/ops/conversations/nope/{path}", json={"text": "hi"})).status_code == 404
    finally:
        events.unsubscribe(f"chat:{cid}", customer_screen)


async def test_ops_message_guard_and_conflicts(session_factory, monkeypatch):
    tms = use_fakes(monkeypatch, chat, ops)
    async with session_factory() as session:
        conversation, _ = await machine.start_conversation(session, ndr_event("DLVS0004"), "test-key")
    cid = conversation.id
    base = f"/api/ops/conversations/{cid}"

    async with api_client(make_app(session_factory, ops.router, chat.router)) as http:
        # Not taken over yet.
        early = await http.post(f"{base}/messages", json={"text": "Hello"})
        assert early.status_code == 409
        assert "Take over" in early.json()["detail"]

        await http.post(f"{base}/takeover")

        # People may not promise money either, in any language.
        for promise in ("Sorry! We will refund you today.", "आपको 10% छूट मिलेगी", "Aapko cashback milega"):
            blocked = await http.post(f"{base}/messages", json={"text": promise})
            assert blocked.status_code == 422
            assert isinstance(blocked.json()["detail"], str) and "refunds" in blocked.json()["detail"]
        assert (await http.post(f"{base}/messages", json={"text": "  "})).status_code == 422
        assert (await http.post(f"{base}/messages", json={"text": "a" * 2001})).status_code == 422

        # STOP works even during a takeover; after it nobody may write to the customer.
        stopped = await http.post(f"/api/chat/{cid}/messages", json={"text": "STOP"})
        assert stopped.json()["state"] == "opted_out"
        assert [action for _, action, _ in tms.writes] == ["opt-out"]
        assert (await http.post(f"{base}/messages", json={"text": "Hello"})).status_code == 409
        refused = await http.post(f"{base}/takeover")
        assert refused.status_code == 409
        assert "opted out" in refused.json()["detail"]

    # None of the refused messages was stored.
    async with session_factory() as session:
        ops_messages = await session.scalars(select(Message).where(Message.sender == "ops"))
        assert list(ops_messages) == []


def test_simulation_allowance_is_a_rolling_minute(monkeypatch):
    monkeypatch.setattr(ops, "_simulation_times", deque())
    monkeypatch.setattr(ops, "SIMULATIONS_PER_MINUTE", 2)
    assert ops._simulation_allowed(100.0) is True
    assert ops._simulation_allowed(130.0) is True
    assert ops._simulation_allowed(159.0) is False      # two in the last 60 seconds already
    assert ops._simulation_allowed(160.0) is True       # the one at 100 is a minute old now
    assert ops._simulation_allowed(161.0) is False      # 130 and 160 still count
    assert list(ops._simulation_times) == [130.0, 160.0]    # refused calls are not counted


async def test_simulate_ndr_opens_a_conversation_and_maps_tms_errors(session_factory, monkeypatch):
    tms = use_fakes(monkeypatch, chat, ops)
    monkeypatch.setattr(ops, "_simulation_times", deque())     # a fresh allowance for this test
    monkeypatch.setattr(config, "TMS_API_KEY", "sandbox-key")
    async with api_client(make_app(session_factory, ops.router, chat.router)) as http:
        created = await http.post("/api/ops/simulate-ndr", json={"reason_code": "ADDRESS_ISSUE", "language": "ta"})
        assert created.status_code == 200
        assert set(created.json()) == {"conversation_id", "awb"}
        assert created.json()["awb"] == "DLVS9001"
        assert tms.created == [("ADDRESS_ISSUE", "ta")]

        chat_view = (await http.get(f"/api/chat/{created.json()['conversation_id']}")).json()
        assert (chat_view["language"], chat_view["state"], len(chat_view["messages"])) == ("ta", "opened", 1)

        # Bad input never reaches the TMS.
        for bad in ({"reason_code": "BOGUS", "language": "en"}, {"reason_code": "ADDRESS_ISSUE", "language": "xx"}):
            rejected = await http.post("/api/ops/simulate-ndr", json=bad)
            assert rejected.status_code == 422 and isinstance(rejected.json()["detail"], str)
        assert len(tms.created) == 1

        tms.create_error = TMSUnavailable("down")
        assert (await http.post("/api/ops/simulate-ndr", json={"reason_code": "COD_NOT_READY"})).status_code == 503
        tms.create_error = TMSError(401, "UNAUTHORIZED", "bad key")
        failed = await http.post("/api/ops/simulate-ndr", json={"reason_code": "COD_NOT_READY", "language": None})
        assert failed.status_code == 502 and "UNAUTHORIZED" in failed.json()["detail"]

        # The allowance for this minute is used up: 429, and the TMS is not called.
        tms.create_error = None
        assert len(ops._simulation_times) == 3              # the three calls above that reached the TMS
        monkeypatch.setattr(ops, "SIMULATIONS_PER_MINUTE", 3)
        throttled = await http.post("/api/ops/simulate-ndr", json={"reason_code": "ADDRESS_ISSUE", "language": "ta"})
        assert throttled.status_code == 429 and isinstance(throttled.json()["detail"], str)
        assert len(tms.created) == 1


async def test_brand_config_create_update_list_and_validation(session_factory):
    async with api_client(make_app(session_factory, ops.router)) as http:
        assert (await http.get("/api/ops/brand-config")).json() == {"data": []}

        created = await http.put("/api/ops/brand-config/Wakefit", json={
            "tone": "formal", "allowed_actions": ["rto", "reattempt", "rto"], "languages": ["ta", "en"]})
        assert created.status_code == 200
        assert created.json() == {"brand": "Wakefit", "tone": "formal",
                                  "allowed_actions": ["reattempt", "rto"], "languages": ["en", "ta"]}

        # A second PUT replaces the row; an empty action list is allowed (chat only, no writes).
        updated = await http.put("/api/ops/brand-config/Wakefit", json={
            "tone": "friendly", "allowed_actions": [], "languages": ["hi"]})
        assert updated.json() == {"brand": "Wakefit", "tone": "friendly", "allowed_actions": [], "languages": ["hi"]}
        await http.put("/api/ops/brand-config/boAt", json={
            "tone": "friendly", "allowed_actions": ["prepaid"], "languages": ["en", "hinglish"]})
        listed = (await http.get("/api/ops/brand-config")).json()["data"]
        assert [(row["brand"], row["tone"]) for row in listed] == [("boAt", "friendly"), ("Wakefit", "friendly")]

        good = {"tone": "formal", "allowed_actions": ["rto"], "languages": ["en"]}
        for change in ({"tone": "rude"}, {"allowed_actions": ["refund"]}, {"languages": []}, {"languages": ["fr"]}):
            rejected = await http.put("/api/ops/brand-config/Wakefit", json={**good, **change})
            assert rejected.status_code == 422 and isinstance(rejected.json()["detail"], str)


async def test_invite_has_the_link_and_is_refused_after_the_end(session_factory, monkeypatch):
    monkeypatch.setattr(config, "CHAT_BASE_URL", "https://chat.example")
    await seed(session_factory)
    async with api_client(make_app(session_factory, ops.router)) as http:
        # c4 went silent and was handed to the desk: exactly who needs an invite.
        invite = await http.post("/api/ops/conversations/c4/invite")
        assert invite.status_code == 200
        body = invite.json()
        assert body["link"] == "https://chat.example/chat/c4"
        assert body["link"] in body["text"] and "Wakefit" in body["text"]
        assert body["text"].startswith("Namaste")               # c4 is a Hinglish conversation
        assert "Sunita" not in body["text"] and PHONE not in body["text"]

        assert (await http.post("/api/ops/conversations/c5/invite")).status_code == 409     # opted out
        assert (await http.post("/api/ops/conversations/c1/invite")).status_code == 409     # closed
        assert (await http.post("/api/ops/conversations/nope/invite")).status_code == 404

        # The brand list for the settings page: each name once, any case order.
        assert (await http.get("/api/ops/brands")).json() == {"data": ["boAt", "Mamaearth", "Wakefit", "Wakefit Sleep"]}

    async with session_factory() as session:
        prepared = await session.scalars(select(TimelineEvent.awb).where(TimelineEvent.type == "chat_invite_prepared"))
        assert list(prepared) == ["DLVB0004"]                   # the refused ones left no trace
