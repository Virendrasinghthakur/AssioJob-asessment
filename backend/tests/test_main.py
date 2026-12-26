"""The app shell in main.py: who may call the API from a browser (CORS), and
what the access log is allowed to contain."""
import logging

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.main import NoQueryStringInAccessLog, cors_settings


def app_with_cors(frontend_origin: str) -> FastAPI:
    """A tiny app with the same CORS rules as the real one."""
    app = FastAPI()
    app.add_middleware(CORSMiddleware, allow_methods=["GET", "POST", "PUT"], allow_headers=["Content-Type"],
                       **cors_settings(frontend_origin))

    @app.get("/ping")
    async def ping() -> dict:
        return {"ok": True}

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
