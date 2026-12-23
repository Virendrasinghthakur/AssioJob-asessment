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


@asynccontextmanager
async def lifespan(app: FastAPI):
    jobs.start_scheduler()      # poller, reminders, hand-overs
    yield
    jobs.stop_scheduler()


app = FastAPI(title="Dellivery NDR Rescue", lifespan=lifespan)

# The frontend is served from another origin. No cookies are used, so no credentials.
origins = [config.FRONTEND_ORIGIN] if config.FRONTEND_ORIGIN else ["*"]
app.add_middleware(CORSMiddleware, allow_origins=origins,
                   allow_methods=["GET", "POST", "PUT"], allow_headers=["Content-Type"])


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


app.include_router(chat_api.router)
app.include_router(ops_api.router)
app.include_router(webhook_api.router)

if config.EVAL_HOOKS_ENABLED:
    from app.api import eval as eval_api
    app.include_router(eval_api.router)
