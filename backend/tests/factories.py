"""Small helpers that create rows for tests."""

import uuid
from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy.orm import Session

from ringwell.db.models import (
    Base,
    Booking,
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


def fill_business(session: Session, slug: str) -> Business:
    """Create a business with one row in every table."""
    business = make_business(session, slug)
    customer = make_customer(session, business)
    resource = make_resource(session, business)
    service = make_service(session, business)
    add(
        session,
        ResourceService(business_id=business.id, resource_id=resource.id, service_id=service.id),
    )
    add(
        session,
        WorkingHours(business_id=business.id, weekday=0, opens=time(9), closes=time(17)),
    )
    end = datetime(2027, 3, 2, 11, tzinfo=UTC)
    add(
        session,
        Booking(
            business_id=business.id,
            customer_id=customer.id,
            service_id=service.id,
            resource_id=resource.id,
            starts_at=end.replace(hour=10),
            ends_at=end,
            blocked_until=end,
            idempotency_key=uuid.uuid4(),
        ),
    )
    return business
