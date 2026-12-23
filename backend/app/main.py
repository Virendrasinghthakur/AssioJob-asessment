"""FastAPI app. Routers and the scheduler get added here as they are built."""
from fastapi import FastAPI

app = FastAPI(title="Dellivery NDR Rescue")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}
