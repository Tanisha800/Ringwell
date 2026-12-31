"""Checks that only real, bookable slots are offered.

The business in these tests opens Monday and Tuesday in Chicago. "Now" is Friday
26 February 2027 at 08:00 there, so Monday 1 March is three days away.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from factories import PHONE
from ringwell.config import BusinessConfig
from ringwell.db.models import Booking, Business, Customer, Resource, Service
from ringwell.db.session import Database
from ringwell.db.sync import sync_configs
from ringwell.services.availability import DayAvailability, NoSlotsReason, check_availability
from ringwell.services.context import BusinessContext
from ringwell.services.errors import (
    BusinessNotFound,
    InvalidDates,
    InvalidGroupSize,
    ResourceNotFound,
    ServiceNotFound,
    ServiceNotOffered,
)

CHICAGO = ZoneInfo("America/Chicago")
FRIDAY = date(2027, 2, 26)
MONDAY = date(2027, 3, 1)
TUESDAY = date(2027, 3, 2)
NOW = datetime(2027, 2, 26, 8, tzinfo=CHICAGO)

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

GROUPS = CONFIG | {
    "resources": [
        {"key": "big", "name": "Big", "type": "any", "capacity": 6, "services": ["hour"]},
        {"key": "small", "name": "Small", "type": "any", "capacity": 2, "services": ["hour"]},
    ],
    "services": [CONFIG["services"][0]],
    "booking_fields": [
        {
            "key": "size",
            "label": "Group size",
            "type": "integer",
            "required": True,
            "question": "How many?",
            "matches_capacity": True,
        }
    ],
}

type Check = Callable[..., Any]


@pytest.fixture
def save(owner_engine: Engine, delete_saved_rows: None) -> Callable[[dict[str, Any]], uuid.UUID]:
    """Save a config and return the business's ID."""

    def save_config(content: dict[str, Any]) -> uuid.UUID:
        with Session(owner_engine) as session, session.begin():
            sync_configs(session, [BusinessConfig.model_validate(content)])
            return session.scalars(select(Business.id)).one()

    return save_config


@pytest.fixture
def book(owner_engine: Engine) -> Callable[..., None]:
    """Hold a resource on Monday between two local hours."""

    def create(resource: str, start: int, end: int, status: str = "confirmed") -> None:
        with Session(owner_engine) as session, session.begin():
            business_id = session.scalars(select(Business.id)).one()
            customer = session.scalar(select(Customer).where(Customer.phone == PHONE))
            if customer is None:
                customer = Customer(business_id=business_id, name="Ada Example", phone=PHONE)
                session.add(customer)
                session.flush()
            starts_at = datetime(2027, 3, 1, start, tzinfo=CHICAGO)
            ends_at = datetime(2027, 3, 1, end, tzinfo=CHICAGO)
            session.add(
                Booking(
                    business_id=business_id,
                    customer_id=customer.id,
                    service_id=session.scalar(select(Service.id).limit(1)),
                    resource_id=session.scalar(select(Resource.id).where(Resource.key == resource)),
                    starts_at=starts_at,
                    ends_at=ends_at,
                    blocked_until=ends_at,
                    status=status,
                    idempotency_key=uuid.uuid4(),
                )
            )

    return create


@pytest.fixture
def check(database: Database, save: Check) -> Check:
    """Check one day through the app role, exactly as the running app will."""
    saved: dict[str, uuid.UUID] = {}

    async def run(
        day: date = MONDAY,
        service: str = "hour",
        now: datetime = NOW,
        config: dict[str, Any] = CONFIG,
        **options: Any,
    ) -> DayAvailability:
        if "id" not in saved:
            saved["id"] = save(config)
        async with database.business_session(saved["id"]) as session:
            context = await BusinessContext.load(session, saved["id"], now)
            days = await check_availability(context, service_key=service, first_day=day, **options)
        return days[0]

    return run


def times(availability: DayAvailability) -> list[str]:
    """Slots as local time and resource, such as '10:00 bob'."""
    return [
        f"{slot.starts_at.astimezone(CHICAGO):%H:%M} {slot.resource_key}"
        for slot in availability.slots
    ]


async def test_slots_follow_each_resource_working_hours(check: Check):
    result = await check()

    assert result.reason is None
    assert times(result) == [
        "09:00 ann",
        "10:00 ann",
        "10:00 bob",
        "11:00 ann",
        "11:00 bob",
        "13:00 ann",
        "14:00 ann",
    ]


async def test_slot_times_are_in_utc_and_include_the_buffer(check: Check):
    slot = (await check(service="buffered")).slots[0]

    assert slot.starts_at == datetime(2027, 3, 1, 15, tzinfo=UTC)
    assert slot.starts_at.utcoffset() == timedelta(0)
    assert slot.ends_at - slot.starts_at == timedelta(minutes=60)
    assert slot.blocked_until - slot.ends_at == timedelta(minutes=30)


async def test_one_resource_can_be_requested(check: Check):
    assert times(await check(resource_key="bob")) == ["10:00 bob", "11:00 bob"]


async def test_booked_times_are_not_offered(check: Check, book: Check):
    await check()
    book("ann", 10, 11)
    book("bob", 11, 12)

    assert times(await check()) == [
        "09:00 ann",
        "10:00 bob",
        "11:00 ann",
        "13:00 ann",
        "14:00 ann",
    ]


async def test_cancelled_bookings_are_ignored(check: Check, book: Check):
    before = times(await check())
    book("ann", 10, 11, status="cancelled")

    assert times(await check()) == before


async def test_new_booking_buffer_must_fit_before_the_next_booking(check: Check, book: Check):
    await check()
    book("ann", 11, 12)

    # A 10:00 start would end at 11:00 but stay blocked until 11:30.
    assert times(await check(service="buffered")) == ["09:00 ann", "13:00 ann", "14:00 ann"]


async def test_only_slots_after_the_notice_period_are_offered(check: Check):
    just_in_time = datetime(2027, 3, 1, 11, tzinfo=CHICAGO)

    assert times(await check(now=just_in_time)) == ["13:00 ann", "14:00 ann"]
    assert times(await check(now=just_in_time + timedelta(seconds=1))) == ["14:00 ann"]


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"day": FRIDAY - timedelta(days=1)}, NoSlotsReason.PAST),
        ({"day": FRIDAY + timedelta(days=31)}, NoSlotsReason.TOO_FAR_AHEAD),
        ({"day": date(2027, 3, 8)}, NoSlotsReason.HOLIDAY),
        ({"day": date(2027, 3, 3)}, NoSlotsReason.CLOSED),
        ({"day": TUESDAY, "resource_key": "bob"}, NoSlotsReason.NOT_WORKING),
        ({"day": TUESDAY, "service": "long"}, NoSlotsReason.SERVICE_TOO_LONG),
        ({"now": datetime(2027, 3, 1, 14, tzinfo=CHICAGO)}, NoSlotsReason.TOO_SOON),
    ],
    ids=lambda value: value.value if isinstance(value, NoSlotsReason) else "",
)
async def test_empty_day_has_a_reason(check: Check, options: dict[str, Any], reason: NoSlotsReason):
    result = await check(**options)

    assert (result.slots, result.reason) == ([], reason)


async def test_full_day_has_a_reason(check: Check, book: Check):
    await check()
    book("bob", 10, 12)

    assert (await check(resource_key="bob")).reason is NoSlotsReason.FULL


async def test_last_bookable_day_is_included(check: Check):
    # Thirty days after Friday 26 February is Sunday 28 March, so start a day later.
    saturday = NOW + timedelta(days=1)

    assert (await check(day=date(2027, 3, 29), now=saturday)).slots
    assert (await check(day=date(2027, 3, 30), now=saturday)).reason is (
        NoSlotsReason.TOO_FAR_AHEAD
    )


async def test_today_is_the_date_where_the_business_is(check: Check):
    # Already Tuesday in UTC, but still Monday evening in Chicago.
    monday_evening = datetime(2027, 3, 2, 1, tzinfo=UTC)

    assert (await check(day=MONDAY, now=monday_evening)).reason is NoSlotsReason.TOO_SOON
    assert (await check(day=TUESDAY, now=monday_evening)).slots


async def test_smallest_suitable_resource_comes_first(check: Check):
    assert times(await check(config=GROUPS, group_size=2))[:2] == ["09:00 small", "09:00 big"]
    assert times(await check(group_size=3))[:2] == ["09:00 big", "10:00 big"]
    assert (await check(group_size=7)).reason is NoSlotsReason.GROUP_TOO_LARGE


async def test_group_size_is_needed_only_when_the_business_uses_it(check: Check):
    with pytest.raises(InvalidGroupSize, match="does not take bookings by group size"):
        await check(group_size=2)


@pytest.mark.parametrize("size", [None, 0, -1])
async def test_group_size_must_make_sense(check: Check, size: int | None):
    with pytest.raises(InvalidGroupSize, match="Group size"):
        await check(config=GROUPS, group_size=size)


@pytest.mark.parametrize(
    ("options", "error"),
    [
        ({"service": "unknown"}, ServiceNotFound),
        ({"resource_key": "unknown"}, ResourceNotFound),
        ({"resource_key": "bob", "service": "long"}, ServiceNotOffered),
        ({"last_day": MONDAY - timedelta(days=1)}, InvalidDates),
        ({"last_day": MONDAY + timedelta(days=31)}, InvalidDates),
    ],
)
async def test_impossible_requests_are_explained(
    check: Check, options: dict[str, Any], error: type[Exception]
):
    with pytest.raises(error):
        await check(**options)


async def test_several_days_are_checked_together(database: Database, save: Check):
    business_id = save(CONFIG)
    async with database.business_session(business_id) as session:
        context = await BusinessContext.load(session, business_id, NOW)
        days = await check_availability(
            context, service_key="hour", first_day=MONDAY, last_day=MONDAY + timedelta(days=7)
        )

    assert [day.day for day in days] == [MONDAY + timedelta(days=n) for n in range(8)]
    assert [len(day.slots) for day in days] == [7, 2, 0, 0, 0, 0, 0, 0]
    assert days[7].reason is NoSlotsReason.HOLIDAY


async def test_removed_items_cannot_be_booked(owner_engine: Engine, check: Check):
    await check()
    smaller = CONFIG | {
        "services": CONFIG["services"][:1],
        "resources": [CONFIG["resources"][0] | {"services": ["hour"]}],
    }
    with Session(owner_engine) as session, session.begin():
        sync_configs(session, [BusinessConfig.model_validate(smaller)])

    assert "bob" not in str(times(await check()))
    with pytest.raises(ResourceNotFound):
        await check(resource_key="bob")
    with pytest.raises(ServiceNotFound):
        await check(service="long")


async def test_inactive_business_is_not_available(owner_engine: Engine, check: Check):
    await check()
    with Session(owner_engine) as session, session.begin():
        session.scalars(select(Business)).one().active = False

    with pytest.raises(BusinessNotFound):
        await check()


async def test_every_offered_slot_is_accepted_by_the_database(
    database: Database, save: Check, owner_engine: Engine
):
    """Book the first slot offered until the day is full. The database must never refuse."""
    business_id = save(CONFIG)
    booked = 0
    async with database.business_session(business_id) as session:
        context = await BusinessContext.load(session, business_id, NOW)
        customer = Customer(business_id=business_id, name="Ada Example", phone=PHONE)
        session.add(customer)
        await session.flush()
        service_id = await session.scalar(select(Service.id).where(Service.key == "buffered"))
        while True:
            [day] = await check_availability(context, service_key="buffered", first_day=MONDAY)
            if not day.slots:
                break
            slot = day.slots[0]
            session.add(
                Booking(
                    business_id=business_id,
                    customer_id=customer.id,
                    service_id=service_id,
                    resource_id=slot.resource_id,
                    starts_at=slot.starts_at,
                    ends_at=slot.ends_at,
                    blocked_until=slot.blocked_until,
                    idempotency_key=uuid.uuid4(),
                )
            )
            await session.flush()
            booked += 1

    # 09:00 and 11:00 in the morning, then 13:00. Each 60 minutes plus a 30-minute buffer.
    assert (booked, day.reason) == (3, NoSlotsReason.FULL)
