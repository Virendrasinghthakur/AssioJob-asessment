"""FastAPI app. Routers and the scheduler get added here as they are built."""
from fastapi import FastAPI

from app import config

app = FastAPI(title="Dellivery NDR Rescue")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


if config.EVAL_HOOKS_ENABLED:
    from app.api import eval as eval_api
    app.include_router(eval_api.router)
