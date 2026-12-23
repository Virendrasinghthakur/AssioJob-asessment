"""Alembic environment (async). The database URL comes from DATABASE_URL."""
import asyncio

from alembic import context

from app import config
from app.db import Base, make_engine
import app.models  # noqa: F401  (registers tables on Base.metadata)

target_metadata = Base.metadata


def _run(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    # Schema changes go over Neon's direct connection, not the "-pooler" one:
    # a dropped pooled connection once left a migration stuck holding locks.
    engine = make_engine(config.DATABASE_URL.replace("-pooler", ""))
    async with engine.connect() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


asyncio.run(run_migrations_online())
