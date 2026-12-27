"""The graders' two hooks. Paths and field names are a fixed contract (CLAUDE.md section 9).

One database scenario, because every database test is slow. The TMS is FakeTMS.
"""
from sqlalchemy import func, select

from app.api import eval as eval_api
from app.models import Message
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
