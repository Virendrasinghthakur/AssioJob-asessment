"""FastAPI app: routers, CORS and the background scheduler."""
import asyncio
import logging
import os
import traceback
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import config, db, jobs
from app.api import chat as chat_api
from app.api import ops as ops_api
from app.api import webhook as webhook_api
from app.tms.client import close_shared_http

# Our own loggers at INFO, so job counts and webhook payload keys show in the deploy logs.
logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("app").setLevel(logging.INFO)
log = logging.getLogger(__name__)


class NoQueryStringInAccessLog(logging.Filter):
    """Cut the query string out of uvicorn's access log lines.

    The console's search box sends what the desk types as `?q=...`, and that is
    usually a customer's name. The access log would store it; the path alone
    is enough to see which endpoint was called.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn passes (client address, method, path with query, HTTP version, status).
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            path = args[2].split("?", 1)[0]
            record.args = (args[0], args[1], path, args[3], args[4])
        return True         # always keep the line, only shortened


logging.getLogger("uvicorn.access").addFilter(NoQueryStringInAccessLog())


# A developer's own machine: the Vite dev server (any port) on localhost.
LOCAL_ORIGINS_REGEX = r"http://(localhost|127\.0\.0\.1)(:\d+)?"


def cors_settings(frontend_origin: str) -> dict:
    """Which websites may call this API from a browser.

    - FRONTEND_ORIGIN set (production): exactly that site. Several sites can be
      given separated by commas. A trailing slash is removed, because the
      browser sends the origin without one and the match must be exact.
    - FRONTEND_ORIGIN empty (local development): only pages served from this
      machine. It used to be "*", which let any website call a server whose
      owner forgot to set the variable.
    """
    origins = config.split_origins(frontend_origin)
    if origins:
        return {"allow_origins": origins}
    return {"allow_origin_regex": LOCAL_ORIGINS_REGEX}


class CatchServerErrors:
    """Turn any unexpected error in an endpoint into a JSON 500.

    Without this, FastAPI answers a crash from its outermost layer, which sits
    OUTSIDE the CORS middleware. The 500 then has no CORS headers, the browser
    hides it from the page, and the frontend believes the server is asleep and
    retries for a minute. This class is placed INSIDE the CORS middleware (see
    add_middleware_stack), so its 500 gets the headers like any other response.

    It is written as a plain ASGI middleware (a callable that wraps the app)
    because it must not touch the long-lived event streams.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":             # start-up / shut-down messages: pass through
            await self.app(scope, receive, send)
            return

        if scope["path"].startswith("/api/"):   # not /health: the uptime pinger is not a user
            jobs.note_api_request()
        response_started = False

        async def send_and_remember(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, send_and_remember)
        except Exception as exc:
            # Only the error's type and where it was raised. Never its message:
            # a database error message can contain the values of a row (PII).
            frame = traceback.extract_tb(exc.__traceback__)[-1]
            log.error("unhandled %s on %s %s (raised at %s:%s)", type(exc).__name__,
                      scope["method"], scope["path"], frame.filename, frame.lineno)
            if response_started:
                raise       # part of an answer is already sent (a stream); a second one is impossible
            response = JSONResponse(status_code=500, content={"detail": "Something went wrong on the server"})
            await response(scope, receive, send)


def add_middleware_stack(app: FastAPI, frontend_origin: str) -> None:
    """Add the two middlewares in the order that matters.

    The middleware added LAST is the outermost one. CORS must be outside
    CatchServerErrors so that it can put its headers on the 500 as well.
    """
    app.add_middleware(CatchServerErrors)
    # The frontend is served from another origin. No cookies are used, so no credentials.
    app.add_middleware(CORSMiddleware, allow_methods=["GET", "POST", "PUT"], allow_headers=["Content-Type"],
                       **cors_settings(frontend_origin))


def startup_warnings() -> list[str]:
    """Settings that are missing in a way that breaks the live service quietly.

    The app still starts without them (so /health is 200), which makes the
    mistake easy to miss. Only the variable NAMES are mentioned, never a value.
    """
    warnings = []
    if not config.DATABASE_URL:
        warnings.append("DATABASE_URL is not set: every endpoint that needs the database answers 503")
    if not config.EVAL_HOOKS_ENABLED:
        warnings.append("EVAL_HOOKS_ENABLED is not true: the graders' hooks under /api/eval return 404")
    if not config.TMS_API_KEY:
        warnings.append("TMS_API_KEY is empty: the poller, the webhook and 'simulate NDR' cannot reach the TMS")
    if not config.GOOGLE_API_KEY:
        warnings.append("GOOGLE_API_KEY is empty: the LLM fallback is off, unusual phrasing gets a clarifying question")
    if not config.WEBHOOK_SECRET:
        warnings.append("WEBHOOK_SECRET is empty: anyone may call the NDR webhook (limited to a few lookups a minute)")
    if os.getenv("RENDER"):         # Render sets this itself; on a developer's machine localhost is right
        warnings += _frontend_origin_warnings(config.FRONTEND_ORIGIN)
    return warnings


def _frontend_origin_warnings(frontend_origin: str) -> list[str]:
    """What is wrong with FRONTEND_ORIGIN for a live service."""
    origins = config.split_origins(frontend_origin)
    if not origins:
        return ["FRONTEND_ORIGIN is not set: the browser blocks the console and chat links point at localhost"]
    if any(urlsplit(origin).hostname in ("localhost", "127.0.0.1") for origin in origins):
        return ["FRONTEND_ORIGIN points at localhost: it must be the public address of the console site"]
    if any(not origin.startswith("https://") for origin in origins):
        return ["FRONTEND_ORIGIN does not start with https://: the browser will block the console"]
    return []


@asynccontextmanager
async def lifespan(app: FastAPI):
    for warning in startup_warnings():
        log.warning("configuration: %s", warning)
    jobs.start_scheduler()      # poller, reminders, hand-overs, opt-out retries
    try:
        yield
    finally:
        jobs.stop_scheduler()
        # The scheduler cancels a running job in the next turns of the event loop.
        # Let that happen before the connections the job uses are closed.
        await asyncio.sleep(0.1)
        await close_shared_http()       # the connections to the TMS
        if db.engine is not None:
            await db.engine.dispose()   # the connections to the database


app = FastAPI(title="Dellivery NDR Rescue", lifespan=lifespan)
add_middleware_stack(app, config.FRONTEND_ORIGIN)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


app.include_router(chat_api.router)
app.include_router(ops_api.router)
app.include_router(webhook_api.router)

if config.EVAL_HOOKS_ENABLED:
    from app.api import eval as eval_api
    app.include_router(eval_api.router)
