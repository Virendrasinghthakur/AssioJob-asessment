import time

import pytest
from sqlalchemy import select, text

from app import config, db
from app.models import Shipment
from tests.conftest import TEST_SCHEMA


async def test_tables_exist_in_the_test_schema(session):
    session.add(Shipment(awb="A1", reason_code="ADDRESS_ISSUE", tms_api_key="k"))
    await session.commit()
    assert (await session.execute(select(Shipment.awb))).scalars().all() == ["A1"]
    # The row is in the test schema, and the real table in public is untouched.
    assert (await session.execute(text(f"select count(*) from {TEST_SCHEMA}.shipments"))).scalar() == 1
    assert (await session.execute(text("select count(*) from public.shipments where awb = 'A1'"))).scalar() == 0


async def test_tables_are_emptied_between_tests(session):
    assert (await session.execute(select(Shipment.awb))).scalars().all() == []


async def test_a_stuck_query_is_given_up_and_the_connection_still_works(monkeypatch):
    if not config.DATABASE_URL:
        pytest.skip("DATABASE_URL is not set")
    monkeypatch.setattr(db, "COMMAND_TIMEOUT_SECONDS", 0.3)
    engine = db.make_app_engine(config.DATABASE_URL)
    try:
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            async with engine.connect() as connection:
                await connection.execute(text("select pg_sleep(20)"))
        assert time.monotonic() - started < 10
        async with engine.connect() as connection:
            assert await connection.scalar(text("select 1")) == 1
    finally:
        await engine.dispose()
