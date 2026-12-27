"""The graders' two hooks. Paths and field names are a fixed contract (CLAUDE.md section 9).

One database scenario, because every database test is slow. The TMS is FakeTMS.
"""
import respx
from sqlalchemy import func, select

from app.agent import machine
from app.api import eval as eval_api
from app.api.chat import MESSAGES_PER_MINUTE
from app.models import Message, Shipment
from app.tms.client import TMSClient
from app.tms.ndr import usable_ndr
from tests.test_api_chat import api_client, make_app, ndr_event, use_fakes


async def test_eval_hooks_keep_their_shape_and_limit_the_text(session_factory, monkeypatch):
    tms = use_fakes(monkeypatch, eval_api)

    async def get_ndr(awb):
        return ndr_event(awb) if awb == "DLVS0100" else None

    tms.get_ndr = get_ndr

    async with api_client(make_app(session_factory, eval_api.router)) as http:
        started = await http.post("/api/eval/conversations", json={"awb": "DLVS0100", "tms_api_key": "grader-key"})
        assert started.status_code == 200
        assert set(started.json()) == {"conversation_id", "messages"}
        assert [set(message) for message in started.json()["messages"]] == [{"text"}]
        base = f"/api/eval/conversations/{started.json()['conversation_id']}/messages"

        missing = await http.post("/api/eval/conversations", json={"awb": "NOPE", "tms_api_key": "grader-key"})
        assert missing.status_code == 404

        # A normal turn: only `messages`, each with only `text`.
        asked = await http.post(base, json={"text": "tomorrow morning"})
        assert asked.status_code == 200
        assert set(asked.json()) == {"messages"}
        assert [set(message) for message in asked.json()["messages"]] == [{"text"}]

        # Too long: refused with one readable sentence, and nothing is stored.
        too_long = await http.post(base, json={"text": "a" * 2001})
        assert too_long.status_code == 422 and isinstance(too_long.json()["detail"], str)
        async with session_factory() as session:
            assert await session.scalar(select(func.max(func.length(Message.text)))) < 2000

        # A NUL character is removed instead of making Postgres fail; the hook still answers.
        confirmed = await http.post(base, json={"text": "y\x00es"})
        assert confirmed.status_code == 200
        assert [action for _, action, _ in tms.writes] == ["reattempt"]

        # An empty text was always accepted by this hook and still is.
        assert (await http.post(base, json={"text": ""})).status_code == 200

        assert (await http.post("/api/eval/conversations/nope/messages", json={"text": "hi"})).status_code == 404
        assert (await http.post("/api/eval/conversations/no%00pe/messages", json={"text": "hi"})).status_code == 404


async def test_start_hook_survives_odd_input_and_odd_tms_answers(session_factory, monkeypatch):
    tms = use_fakes(monkeypatch, eval_api)
    keys = []
    monkeypatch.setattr(eval_api, "get_client", lambda api_key: keys.append(api_key) or tms)
    answer = {}

    async def get_ndr(awb):
        return answer["ndr"]

    tms.get_ndr = get_ndr

    async with api_client(make_app(session_factory, eval_api.router)) as http:
        async def start(awb="DLVS0100", key="grader-key"):
            return await http.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})

        for awb, key in (("", "k"), ("  ", "k"), ("A" * 41, "k"), ("A\x00B", "k"),
                         ("DLVS0100", ""), ("DLVS0100", " "), ("DLVS0100", "ключ"), ("DLVS0100", "a\nb")):
            refused = await start(awb, key)
            assert refused.status_code == 422 and isinstance(refused.json()["detail"], str)
        assert keys == []

        # The TMS answers about another shipment: not the chat the grader asked for.
        answer["ndr"] = ndr_event("DLVS0999")
        assert (await start()).status_code == 404

        # Values that do not fit our columns are left out; the chat still starts.
        odd = ndr_event("DLVS0100")
        odd.update(brand="B" * 200, reason_code="R" * 200, cod_amount=10 ** 12, payment_mode=["COD"])
        odd["customer"].update(name="N" * 500, phone="9" * 60, preferred_language="x" * 60)
        odd["address"].update(city="C" * 300, pincode=400013, line1="12 \x00 MG Road")
        answer["ndr"] = odd
        started = await start(awb=" DLVS0100 ", key=" grader-key ")
        assert started.status_code == 200 and len(started.json()["messages"]) == 1
        assert keys[-1] == "grader-key"

        answer["ndr"] = {"awb": "DLVS0100", "customer": "x", "address": None}
        assert (await start()).status_code == 200

    async with session_factory() as session:
        shipment = await session.get(Shipment, "DLVS0100")
    assert (shipment.reason_code, shipment.customer_name, shipment.pincode) == ("UNKNOWN", None, None)


def test_usable_ndr_keeps_a_normal_event_as_it_is():
    event = ndr_event("DLVS0100")
    assert usable_ndr(event) == event


async def test_a_tms_answer_without_data_is_a_503(session_factory, monkeypatch):
    client = TMSClient("k", base_url="https://tms.test")
    monkeypatch.setattr(eval_api, "get_client", lambda api_key: client)
    with respx.mock:
        respx.get("https://tms.test/v1/ndr").respond(200, json={"oops": True})
        async with api_client(make_app(session_factory, eval_api.router)) as http:
            answer = await http.post("/api/eval/conversations", json={"awb": "DLVS0100", "tms_api_key": "k"})
    await client.close()
    assert answer.status_code == 503


async def test_the_message_hook_is_never_rate_limited(session_factory, monkeypatch):
    use_fakes(monkeypatch, eval_api)
    async with session_factory() as session:
        conversation, _ = await machine.start_conversation(session, ndr_event("DLVS0101"), "test-key")
    async with api_client(make_app(session_factory, eval_api.router)) as http:
        statuses = {(await http.post(f"/api/eval/conversations/{conversation.id}/messages",
                                     json={"text": "hello"})).status_code
                    for _ in range(MESSAGES_PER_MINUTE + 5)}
    assert statuses == {200}
