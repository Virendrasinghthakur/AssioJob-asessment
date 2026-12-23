from sqlalchemy import select, text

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
