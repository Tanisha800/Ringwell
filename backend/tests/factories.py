"""Small helpers that create rows for tests."""

import uuid
from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy.orm import Session

from ringwell.db.models import (
    Base,
    Booking,
    Business,
    Call,
    CallbackRequest,
    CallPass,
    Customer,
    PendingAction,
    Resource,
    ResourceService,
    Service,
    ToolCall,
    TranscriptTurn,
    WorkingHours,
)

PHONE = "+15555550123"

# A small business that opens on Monday and Tuesday.
CONFIG: dict[str, Any] = {
    "schema_version": 1,
    "business": {
        "slug": "example",
        "name": "Example",
        "greeting": "Hello.",
        "tone": "calm",
        "timezone": "America/Chicago",
        "currency": "USD",
        "phone_region": "US",
    },
    "hours": {
        "monday": [{"open": "09:00", "close": "12:00"}, {"open": "13:00", "close": "15:00"}],
        "tuesday": [{"open": "09:00", "close": "11:00"}],
    },
    "holidays": [{"date": "2027-03-08", "name": "Founders Day"}],
    "services": [
        {"key": "hour", "name": "Hour", "duration_minutes": 60, "price": {"type": "free"}},
        {
            "key": "buffered",
            "name": "Buffered",
            "duration_minutes": 60,
            "buffer_minutes": 30,
            "price": {"type": "free"},
        },
        {"key": "long", "name": "Long", "duration_minutes": 150, "price": {"type": "free"}},
    ],
    "resources": [
        {"key": "ann", "name": "Ann", "type": "any", "services": ["hour", "buffered", "long"]},
        {
            "key": "bob",
            "name": "Bob",
            "type": "any",
            "hours": {"monday": [{"open": "10:00", "close": "12:00"}]},
            "services": ["hour"],
        },
    ],
    "policies": {
        "minimum_notice_minutes": 120,
        "cancellation_window_hours": 24,
        "max_days_ahead": 30,
        "slot_interval_minutes": 60,
    },
}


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
    call = add(session, Call(business_id=business.id, channel="text", started_at=end))
    add(
        session,
        TranscriptTurn(
            business_id=business.id,
            call_id=call.id,
            position=1,
            speaker="caller",
            text="Hello",
            said_at=end,
        ),
    )
    add(
        session,
        ToolCall(
            business_id=business.id,
            call_id=call.id,
            position=2,
            name="example",
            arguments={},
            succeeded=True,
            result={},
            started_at=end,
            duration_ms=1,
        ),
    )
    add(
        session,
        PendingAction(
            business_id=business.id,
            call_id=call.id,
            action="create",
            details={},
            prepared_at_turn=1,
            expires_at=end,
        ),
    )
    add(
        session,
        CallbackRequest(
            business_id=business.id, call_id=call.id, reason="emergency", summary="Example"
        ),
    )
    add(session, CallPass(business_id=business.id, visitor="example", issued_at=end))
    return business
