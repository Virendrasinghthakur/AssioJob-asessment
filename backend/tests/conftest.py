"""Shared test fixtures.

Database tests run against DATABASE_URL but inside their own Postgres schema,
so they never touch the real tables in `public`. The schema name includes the
process id, so two test runs at the same time do not disturb each other.
"""
import asyncio
import os

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.pool import NullPool

from app import config, models  # noqa: F401  (models registers the tables)
from app.db import Base, make_engine

TEST_SCHEMA = f"ndr_test_{os.getpid()}"
_tables_ready = False


def _test_engine():
    # schema_translate_map makes SQLAlchemy write "<schema>.shipments" wherever a
    # model says "shipments". NullPool: each test opens its own connection.
    engine = make_engine(config.DATABASE_URL.replace("-pooler", ""), poolclass=NullPool)
    return engine.execution_options(schema_translate_map={None: TEST_SCHEMA})


@pytest.fixture
async def session_factory():
    """A session factory bound to the test schema. Tables are emptied after each test."""
    global _tables_ready
    if not config.DATABASE_URL:
        pytest.skip("DATABASE_URL is not set")

    engine = _test_engine()
    if not _tables_ready:
        async with engine.begin() as conn:
            await conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {TEST_SCHEMA}"))
            await conn.run_sync(Base.metadata.create_all)
        _tables_ready = True

    yield async_sessionmaker(engine, expire_on_commit=False)

    async with engine.begin() as conn:
        tables = ", ".join(f"{TEST_SCHEMA}.{table.name}" for table in Base.metadata.sorted_tables)
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    await engine.dispose()


@pytest.fixture
async def session(session_factory):
    async with session_factory() as s:
        yield s


def pytest_sessionfinish(session, exitstatus):
    """Remove this run's schema when the test run ends."""
    if not _tables_ready:
        return

    async def drop():
        engine = _test_engine()
        async with engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE"))
        await engine.dispose()

    asyncio.run(drop())
