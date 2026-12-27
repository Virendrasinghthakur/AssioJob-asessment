"""The app shell in main.py: who may call the API from a browser (CORS), what
the access log is allowed to contain, what happens when an endpoint crashes,
and how the settings are read (config.py, db.py)."""
import asyncio
import logging
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI

from app import config, db, jobs, main
from app.main import NoQueryStringInAccessLog, add_middleware_stack
from app.tms import client as tms_client


def app_with_cors(frontend_origin: str) -> FastAPI:
    """A tiny app with the same middlewares, in the same order, as the real one."""
    app = FastAPI()
    add_middleware_stack(app, frontend_origin)

    @app.get("/ping")
    async def ping() -> dict:
        return {"ok": True}

    @app.get("/crash")
    async def crash() -> dict:
        raise RuntimeError("row value: Ravi Kumar 9167021521")     # stands in for a database error

    return app


async def allowed_origin(app: FastAPI, origin: str) -> str | None:
    """The Access-Control-Allow-Origin header a browser page on `origin` gets back."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        response = await http.get("/ping", headers={"Origin": origin})
    return response.headers.get("access-control-allow-origin")


async def test_without_frontend_origin_only_this_machine_may_call():
    app = app_with_cors("")
    assert await allowed_origin(app, "http://localhost:5173") == "http://localhost:5173"
    assert await allowed_origin(app, "http://127.0.0.1:5174") == "http://127.0.0.1:5174"
    assert await allowed_origin(app, "https://evil.example") is None
    # The name must match completely, not only at the start.
    assert await allowed_origin(app, "http://localhost.evil.example") is None
    assert await allowed_origin(app, "http://localhost:5173.evil.example") is None


async def test_with_frontend_origin_only_that_site_may_call():
    app = app_with_cors("https://console.example.com/, https://second.example.com")
    assert await allowed_origin(app, "https://console.example.com") == "https://console.example.com"
    assert await allowed_origin(app, "https://second.example.com") == "https://second.example.com"
    assert await allowed_origin(app, "https://evil.example") is None
    # In production a page on someone's own machine gets no access either.
    assert await allowed_origin(app, "http://localhost:5173") is None


async def test_preflight_for_a_json_post_is_accepted():
    app = app_with_cors("")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        response = await http.options("/ping", headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        })
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def access_record(path: str) -> logging.LogRecord:
    """A log record built the way uvicorn builds its access lines."""
    return logging.LogRecord("uvicorn.access", logging.INFO, __file__, 0, '%s - "%s %s HTTP/%s" %d',
                             ("127.0.0.1:5000", "GET", path, "1.1", 200), None)


def test_access_log_drops_the_query_string():
    record = access_record("/api/ops/conversations?q=Ravi+Kumar&page=1")
    assert NoQueryStringInAccessLog().filter(record) is True
    line = record.getMessage()
    assert "Ravi" not in line and "?" not in line
    assert line == '127.0.0.1:5000 - "GET /api/ops/conversations HTTP/1.1" 200'


def test_access_log_keeps_other_lines_as_they_are():
    record = access_record("/health")
    NoQueryStringInAccessLog().filter(record)
    assert record.getMessage() == '127.0.0.1:5000 - "GET /health HTTP/1.1" 200'

    # The webhook secret may travel in the URL; it must not reach the log.
    record = access_record("/api/webhook/ndr?token=SECRET")
    NoQueryStringInAccessLog().filter(record)
    assert "SECRET" not in record.getMessage()

    # A record in some other shape passes through untouched.
    other = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 0, "plain %s", ("text?x=1",), None)
    assert NoQueryStringInAccessLog().filter(other) is True
    assert other.getMessage() == "plain text?x=1"


def test_chat_link_uses_the_first_frontend_origin(monkeypatch):
    import importlib

    from app import config
    try:
        for value, expected in (("https://a.example/, https://b.example", "https://a.example"),
                                ("", "http://localhost:5173")):
            monkeypatch.setenv("FRONTEND_ORIGIN", value)
            assert importlib.reload(config).CHAT_BASE_URL == expected
    finally:
        monkeypatch.undo()
        importlib.reload(config)        # back to the real settings for the other tests


async def test_a_crashing_endpoint_answers_500_with_cors_headers_and_logs_no_message(caplog):
    app = app_with_cors("")
    with caplog.at_level(logging.ERROR, logger="app.main"):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            response = await http.get("/crash", headers={"Origin": "http://localhost:5173"})
            stranger = await http.get("/crash", headers={"Origin": "https://evil.example"})

    assert response.status_code == 500
    assert response.json() == {"detail": "Something went wrong on the server"}
    # Without this header the browser hides the 500 and the page thinks the server is asleep.
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert stranger.status_code == 500
    assert "access-control-allow-origin" not in stranger.headers

    # The log names the error type and the path, never the message (it can hold row values).
    assert "RuntimeError" in caplog.text and "/crash" in caplog.text
    assert "Ravi" not in caplog.text and "9167021521" not in caplog.text


async def test_without_a_database_the_endpoints_answer_503(monkeypatch):
    monkeypatch.setattr(db, "SessionLocal", None)       # what db.py leaves when DATABASE_URL is missing
    app = FastAPI()

    @app.get("/rows")
    async def rows(session=Depends(db.get_session)) -> dict:
        return {}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        response = await http.get("/rows")
    assert response.status_code == 503
    assert "DATABASE_URL" in response.json()["detail"]


def test_startup_warnings_name_what_is_missing_but_never_a_value(monkeypatch):
    monkeypatch.setattr(config, "DATABASE_URL", "postgresql://user:SECRET-PASSWORD@host/db")
    monkeypatch.setattr(config, "EVAL_HOOKS_ENABLED", True)
    monkeypatch.setattr(config, "TMS_API_KEY", "SECRET-KEY")
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "SECRET-KEY")
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "SECRET-TOKEN")
    monkeypatch.delenv("RENDER", raising=False)
    assert main.startup_warnings() == []

    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "EVAL_HOOKS_ENABLED", False)
    monkeypatch.setattr(config, "TMS_API_KEY", "")
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "")
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "")
    warnings = main.startup_warnings()
    assert [warning.split(" ")[0] for warning in warnings] == [
        "DATABASE_URL", "EVAL_HOOKS_ENABLED", "TMS_API_KEY", "GOOGLE_API_KEY", "WEBHOOK_SECRET"]

    # One missing, two set: the warning must not repeat the values that are set.
    monkeypatch.setattr(config, "DATABASE_URL", "postgresql://user:SECRET-PASSWORD@host/db")
    monkeypatch.setattr(config, "TMS_API_KEY", "SECRET-KEY")
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "SECRET-TOKEN")
    assert "SECRET" not in " ".join(main.startup_warnings())


def test_on_render_a_frontend_origin_that_cannot_work_is_reported(monkeypatch):
    def reported(value):
        monkeypatch.setattr(config, "FRONTEND_ORIGIN", value)
        return [warning for warning in main.startup_warnings() if warning.startswith("FRONTEND_ORIGIN")]

    monkeypatch.delenv("RENDER", raising=False)
    assert reported("") == []                       # fine on a developer's machine
    monkeypatch.setenv("RENDER", "true")
    for wrong in ("", " , ", "http://localhost:5173", "https://127.0.0.1", "console.example.com",
                  "http://console.example.com"):
        [warning] = reported(wrong)
        assert "console.example" not in warning
    assert reported(" https://console.example.com/ ") == []


async def test_shutdown_stops_the_jobs_and_closes_the_connections(monkeypatch):
    monkeypatch.setattr(db, "SessionLocal", object())      # "a database is configured"; never used here
    monkeypatch.setattr(db, "engine", None)
    monkeypatch.setattr(jobs, "FIRST_POLL_DELAY_SECONDS", 0)
    monkeypatch.setattr(jobs, "_last_api_request", jobs.utcnow())     # in use, so the jobs run
    seen = []

    async def slow_poll(session_factory):
        seen.append("started")
        try:
            await asyncio.sleep(30)
        finally:
            seen.append("cancelled")

    monkeypatch.setattr(jobs, "poll_ndr", slow_poll)
    http = tms_client._shared_http()
    async with main.lifespan(main.app):
        await asyncio.sleep(0.2)
        assert seen == ["started"]
    assert seen == ["started", "cancelled"]
    assert http.is_closed and jobs._scheduler is None


def test_env_file_line_drops_a_trailing_comment_but_keeps_a_hash_inside_a_value():
    parse = config._parse_env_line
    # The line that broke CORS after `cp .env.example .env`.
    assert parse("FRONTEND_ORIGIN=              # empty: only localhost") == ("FRONTEND_ORIGIN", "")
    assert parse("POLL_INTERVAL_SECONDS=300    # one full sweep") == ("POLL_INTERVAL_SECONDS", "300")
    assert parse("NAME=value\t# after a tab") == ("NAME", "value")
    # A # that does not follow a space is part of the value.
    assert parse("FRONTEND_ORIGIN=https://site.example/#top") == ("FRONTEND_ORIGIN", "https://site.example/#top")
    assert parse("DATABASE_URL=postgresql://user:pa#ss@host/db?a=1&b=2") == (
        "DATABASE_URL", "postgresql://user:pa#ss@host/db?a=1&b=2")
    assert parse('OPS_CONTACT="desk # 4"') == ("OPS_CONTACT", '"desk # 4"')      # quoted: untouched
    assert parse(" SPACED = yes ") == ("SPACED", "yes")
    for not_a_setting in ("", "   ", "# a comment", "#NAME=value", "no equals sign"):
        assert parse(not_a_setting) is None


def test_env_example_gives_usable_values_when_copied_as_it_is():
    example = Path(__file__).resolve().parents[2] / ".env.example"
    values = {}
    for line in example.read_text(encoding="utf-8").splitlines():
        # Comments live on their own lines; a value must never carry one.
        assert line.startswith("#") or "#" not in line, line
        parsed = config._parse_env_line(line)
        if parsed is not None:
            values[parsed[0]] = parsed[1]
    assert values["FRONTEND_ORIGIN"] == ""              # so only localhost may call, and CORS works locally
    assert values["EVAL_HOOKS_ENABLED"] == "true"
    assert main.cors_settings(values["FRONTEND_ORIGIN"]) == {"allow_origin_regex": main.LOCAL_ORIGINS_REGEX}
