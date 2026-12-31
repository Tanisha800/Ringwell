"""Checks that a session for one business can never reach another's rows.

These queries leave out the business filter on purpose. That is the mistake that
row-level security has to protect against.
"""

import asyncio
import uuid

import psycopg
import pytest
from sqlalchemy import Table, func, insert, inspect, select, text, update
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from ringwell.db.models import Base, Booking, Business, Customer
from ringwell.db.session import Database

TABLES = list(Base.metadata.sorted_tables)
REFUSED = "violates row-level security policy"


def business_column(table: Table):
    return table.c.id if table.name == "businesses" else table.c.business_id


def test_every_table_is_protected(session: Session):
    protected = set(
        session.scalars(
            text(
                """
                SELECT relname FROM pg_class
                JOIN pg_policy ON polrelid = pg_class.oid
                WHERE relrowsecurity AND relnamespace = 'public'::regnamespace
                """
            )
        )
    )
    all_tables = set(inspect(session.connection()).get_table_names())

    assert protected == all_tables - {"alembic_version"}


@pytest.mark.parametrize("table", TABLES, ids=lambda table: table.name)
async def test_session_sees_only_its_own_rows(
    database: Database, saved_businesses: list[uuid.UUID], table: Table
):
    for business_id in saved_businesses:
        async with database.business_session(business_id) as session:
            owners = (await session.scalars(select(business_column(table)))).all()

        assert owners, f"The test data needs a row in {table.name}"
        assert set(owners) == {business_id}


@pytest.mark.parametrize("table", TABLES, ids=lambda table: table.name)
def test_nothing_is_visible_until_a_business_is_chosen(
    app: psycopg.Connection, saved_businesses: list[uuid.UUID], table: Table
):
    assert app.execute(f"SELECT count(*) FROM {table.name}").fetchone() == (0,)


async def test_unknown_business_sees_nothing(database: Database, saved_businesses: list[uuid.UUID]):
    async with database.business_session(uuid.uuid4()) as session:
        assert await session.scalar(select(func.count()).select_from(Business)) == 0


async def test_cannot_add_a_row_for_another_business(
    database: Database, saved_businesses: list[uuid.UUID]
):
    mine, theirs = saved_businesses

    with pytest.raises(ProgrammingError, match=REFUSED):
        async with database.business_session(mine) as session:
            await session.execute(
                insert(Customer).values(business_id=theirs, name="Ada", phone="+15555550199")
            )


async def test_cannot_give_a_row_to_another_business(
    database: Database, saved_businesses: list[uuid.UUID]
):
    mine, theirs = saved_businesses

    with pytest.raises(ProgrammingError, match=REFUSED):
        async with database.business_session(mine) as session:
            await session.execute(update(Customer).values(business_id=theirs))


async def test_update_without_a_filter_changes_only_its_own_rows(
    database: Database, saved_businesses: list[uuid.UUID]
):
    mine, theirs = saved_businesses

    async with database.business_session(mine) as session:
        await session.execute(update(Booking).values(status="cancelled"))

    statuses = {}
    for business_id in (mine, theirs):
        async with database.business_session(business_id) as session:
            statuses[business_id] = await session.scalar(select(Booking.status))
    assert statuses == {mine: "cancelled", theirs: "confirmed"}


async def test_chosen_business_does_not_leak_to_the_next_transaction(
    database: Database, saved_businesses: list[uuid.UUID]
):
    current_connection = text("SELECT pg_backend_pid()")
    async with database.business_session(saved_businesses[0]) as session:
        first_connection = await session.scalar(current_connection)

    async with database._engine.connect() as connection:
        assert await connection.scalar(current_connection) == first_connection
        assert await connection.scalar(select(func.count()).select_from(Customer)) == 0


async def test_sessions_running_together_stay_separate(
    database: Database, saved_businesses: list[uuid.UUID]
):
    async def visible_owners(business_id: uuid.UUID) -> set[uuid.UUID]:
        async with database.business_session(business_id) as session:
            await session.execute(text("SELECT pg_sleep(0.01)"))
            return set(await session.scalars(select(Customer.business_id)))

    chosen = saved_businesses * 20
    results = await asyncio.gather(*(visible_owners(business_id) for business_id in chosen))

    assert results == [{business_id} for business_id in chosen]


async def test_error_undoes_the_whole_session(
    database: Database, saved_businesses: list[uuid.UUID]
):
    business_id = saved_businesses[0]

    with pytest.raises(RuntimeError):
        async with database.business_session(business_id) as session:
            await session.execute(update(Customer).values(name="Changed"))
            raise RuntimeError

    async with database.business_session(business_id) as session:
        assert await session.scalar(select(Customer.name)) == "Ada Example"
