"""Small helpers that create rows for tests."""

from typing import Any

from sqlalchemy.orm import Session

from ringwell.db.models import Base, Business, Customer, Resource, Service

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


def make_resource(session: Session, business: Business, key: str = "one") -> Resource:
    return add(
        session,
        Resource(business_id=business.id, key=key, name=key, type="any", capacity=1),
    )


def make_customer(session: Session, business: Business) -> Customer:
    return add(session, Customer(business_id=business.id, name="Ada Example", phone=PHONE))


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
