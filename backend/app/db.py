"""Async database engine and session factory."""
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app import config


class Base(DeclarativeBase):
    pass


def asyncpg_url(url: str) -> str:
    """Turn any Postgres URL into one the asyncpg driver accepts.

    Neon hands out `postgresql://...?sslmode=require&channel_binding=require`.
    asyncpg does not know those query parameters, so we drop the query string
    and ask for SSL in connect_args instead (see make_engine).
    """
    parts = urlsplit(url)
    return urlunsplit(("postgresql+asyncpg", parts.netloc, parts.path, "", ""))


def make_engine(url: str, poolclass=None, pool_size: int = 5, max_overflow: int = 10, **connect_args):
    """Create the engine. Local Docker Postgres has no SSL; hosted Postgres needs it."""
    is_local = "@localhost" in url or "@127.0.0.1" in url
    if not is_local:
        connect_args.setdefault("ssl", "require")
    # Neon's pooled endpoint is PgBouncer, which cannot share prepared statements
    # between connections. Turn the statement cache off and give each one a unique name.
    connect_args.setdefault("statement_cache_size", 0)
    connect_args.setdefault("prepared_statement_name_func", lambda: f"__asyncpg_{uuid4()}__")
    if poolclass is not None:          # tests pass NullPool: no connection reuse
        return create_async_engine(asyncpg_url(url), connect_args=connect_args, poolclass=poolclass)
    return create_async_engine(
        asyncpg_url(url),
        connect_args=connect_args,
        hide_parameters=True,   # keep row values (PII) out of error messages and logs
        pool_pre_ping=True,     # Neon sleeps when idle; check a connection before using it
        pool_recycle=300,
        pool_size=pool_size,
        max_overflow=max_overflow,
    )


# How long we wait for the database, in seconds. Without a limit one stuck query
# holds its connection for ever, and there are only 15. Both are kept by the
# driver on our side. A server setting (statement_timeout) would do the same, but
# Neon's pooled endpoint may refuse it. They are given here and not inside
# make_engine, so that a slow migration (alembic/env.py) is not cut off.
CONNECT_TIMEOUT_SECONDS = 10
COMMAND_TIMEOUT_SECONDS = 30


def make_app_engine(url: str):
    return make_engine(url, timeout=CONNECT_TIMEOUT_SECONDS, command_timeout=COMMAND_TIMEOUT_SECONDS)


engine = make_app_engine(config.DATABASE_URL) if config.DATABASE_URL else None
SessionLocal = async_sessionmaker(engine, expire_on_commit=False) if engine else None


async def get_session():
    """FastAPI dependency: one session per request."""
    if SessionLocal is None:
        # No DATABASE_URL: answer with a clear 503 instead of crashing on `None()`.
        raise HTTPException(status_code=503, detail="The database is not configured on the server (DATABASE_URL is not set)")
    async with SessionLocal() as session:
        yield session
