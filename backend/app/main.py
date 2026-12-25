"""FastAPI app: routers, CORS and the background scheduler."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import config, jobs
from app.api import chat as chat_api
from app.api import ops as ops_api
from app.api import webhook as webhook_api

# Our own loggers at INFO, so job counts and webhook payload keys show in the deploy logs.
logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("app").setLevel(logging.INFO)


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
    origins = [origin.strip().rstrip("/") for origin in frontend_origin.split(",") if origin.strip()]
    if origins:
        return {"allow_origins": origins}
    return {"allow_origin_regex": LOCAL_ORIGINS_REGEX}


@asynccontextmanager
async def lifespan(app: FastAPI):
    jobs.start_scheduler()      # poller, reminders, hand-overs
    yield
    jobs.stop_scheduler()


app = FastAPI(title="Dellivery NDR Rescue", lifespan=lifespan)

# The frontend is served from another origin. No cookies are used, so no credentials.
app.add_middleware(CORSMiddleware, allow_methods=["GET", "POST", "PUT"], allow_headers=["Content-Type"],
                   **cors_settings(config.FRONTEND_ORIGIN))


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


app.include_router(chat_api.router)
app.include_router(ops_api.router)
app.include_router(webhook_api.router)

if config.EVAL_HOOKS_ENABLED:
    from app.api import eval as eval_api
    app.include_router(eval_api.router)
