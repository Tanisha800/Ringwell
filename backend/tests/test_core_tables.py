"""Checks the core tables, their constraints and what the app role may do with them."""

import uuid
from datetime import time
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ringwell.db.models import (
    Base,
    Business,
    Customer,
    Resource,
    ResourceService,
    Service,
    WorkingHours,
)

PHONE = "+15555550123"


def add[Row: Base](session: Session, row: Row) -> Row:
    session.add(row)
    session.flush()
    return row


def make_business(session: Session, slug: str) -> Business:
    return add(
        session,
        Business(slug=slug, name=slug, timezone="America/Chicago", config={}, config_hash="x"),
    )


def make_resource(session: Session, business: Business) -> Resource:
    return add(
        session,
        Resource(business_id=business.id, key="one", name="One", type="any", capacity=1),
    )


def make_service(session: Session, business: Business, **changes: Any) -> Service:
    values = {
        "key": "basic",
        "name": "Basic",
        "duration_minutes": 30,
        "buffer_minutes": 0,
        "price_type": "free",
        "price_amount": None,
    }
    return add(session, Service(business_id=business.id, **(values | changes)))


@pytest.fixture
def first(session: Session) -> Business:
    return make_business(session, "first")


@pytest.fixture
def second(session: Session) -> Business:
    return make_business(session, "second")


def test_models_match_the_migrations(owner_engine: Engine, migrations: Config):
    with owner_engine.connect() as connection:
        migrations.attributes["connection"] = connection
        try:
            command.check(migrations)
        finally:
            del migrations.attributes["connection"]


def test_migrations_can_be_undone_and_reapplied(owner_engine: Engine, migrations: Config):
    with owner_engine.connect() as connection:
        # Alembic joins this transaction, so the rollback below undoes everything.
        transaction = connection.begin()
        migrations.attributes["connection"] = connection
        try:
            command.downgrade(migrations, "base")
            assert inspect(connection).get_table_names() == ["alembic_version"]
            command.upgrade(migrations, "head")
            assert set(Base.metadata.tables) <= set(inspect(connection).get_table_names())
        finally:
            del migrations.attributes["connection"]
            transaction.rollback()
        assert set(Base.metadata.tables) <= set(inspect(connection).get_table_names())


def test_every_table_belongs_to_a_business(session: Session):
    inspector = inspect(session.connection())
    tables = set(inspector.get_table_names()) - {"alembic_version", "businesses"}
    assert "customers" in tables
    for table in tables:
        columns = {column["name"]: column for column in inspector.get_columns(table)}
        assert "business_id" in columns, f"{table} has no business_id"
        assert not columns["business_id"]["nullable"], f"{table}.business_id can be empty"


def test_foreign_keys_between_business_tables_include_the_business(session: Session):
    inspector = inspect(session.connection())
    keys = [
        (table, key)
        for table in inspector.get_table_names()
        for key in inspector.get_foreign_keys(table)
        if key["referred_table"] != "businesses"
    ]
    assert keys
    for table, key in keys:
        assert "business_id" in key["constrained_columns"], f"{table}: {key['name']}"


def test_resource_cannot_offer_another_business_service(
    session: Session, first: Business, second: Business
):
    resource = make_resource(session, first)
    service = make_service(session, second)

    for business in (first, second):
        with pytest.raises(IntegrityError, match="fk_resource_services"), session.begin_nested():
            add(
                session,
                ResourceService(
                    business_id=business.id, resource_id=resource.id, service_id=service.id
                ),
            )


def test_same_phone_is_allowed_once_in_each_business(
    session: Session, first: Business, second: Business
):
    add(session, Customer(business_id=first.id, name="Ada Example", phone=PHONE))
    add(session, Customer(business_id=second.id, name="Ada Example", phone=PHONE))

    with pytest.raises(IntegrityError, match="uq_customers_business_id_phone"):
        add(session, Customer(business_id=first.id, name="Someone Else", phone=PHONE))


@pytest.mark.parametrize("phone", ["5555550123", "+1 555 555 0123", "+0123456789", ""])
def test_phone_must_be_in_international_format(session: Session, first: Business, phone: str):
    with pytest.raises(IntegrityError, match="phone_is_e164"):
        add(session, Customer(business_id=first.id, name="Ada Example", phone=phone))


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"duration_minutes": 0}, "duration_positive"),
        ({"buffer_minutes": -1}, "buffer_not_negative"),
        ({"price_type": "fixed", "price_amount": None}, "price_amount_matches_type"),
        ({"price_type": "free", "price_amount": 5}, "price_amount_matches_type"),
        ({"price_type": "unknown", "price_amount": 5}, "price_amount_matches_type"),
    ],
)
def test_impossible_services_are_rejected(
    session: Session, first: Business, changes: dict[str, Any], constraint: str
):
    with pytest.raises(IntegrityError, match=constraint):
        make_service(session, first, **changes)


def test_business_hours_cannot_be_repeated(session: Session, first: Business):
    def hours(opens: time, closes: time) -> WorkingHours:
        return WorkingHours(business_id=first.id, weekday=0, opens=opens, closes=closes)

    add(session, hours(time(9), time(12)))

    with pytest.raises(IntegrityError, match="uq_working_hours"), session.begin_nested():
        add(session, hours(time(9), time(17)))
    with pytest.raises(IntegrityError, match="opens_before_closes"):
        add(session, hours(time(17), time(13)))


def test_ids_are_created_by_the_database(first: Business):
    assert isinstance(first.id, uuid.UUID)
    assert first.id.version == 7


def test_app_role_can_change_customers_but_not_business_settings(session: Session):
    actions = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
    allowed = {
        table: {
            action
            for action in actions
            if session.scalar(
                text("SELECT has_table_privilege('ringwell_app', :table, :action)"),
                {"table": table, "action": action},
            )
        }
        for table in inspect(session.connection()).get_table_names()
    }

    assert allowed == {
        "alembic_version": set(),
        "businesses": {"SELECT"},
        "services": {"SELECT"},
        "resources": {"SELECT"},
        "resource_services": {"SELECT"},
        "working_hours": {"SELECT"},
        "customers": {"SELECT", "INSERT", "UPDATE"},
    }
