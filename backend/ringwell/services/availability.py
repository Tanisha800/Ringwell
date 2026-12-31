"""Finds open slots from working hours, holidays, bookings and booking policies."""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum

from sqlalchemy import select

from ringwell.config import BusinessConfig
from ringwell.db.models import Booking, Resource, ResourceService, Service, WorkingHours
from ringwell.services.context import BusinessContext
from ringwell.services.errors import (
    InvalidDates,
    InvalidGroupSize,
    ResourceNotFound,
    ServiceNotFound,
    ServiceNotOffered,
)

MAX_DAYS_PER_SEARCH = 31


class NoSlotsReason(StrEnum):
    """Why a day has nothing to offer, so the agent never has to guess."""

    PAST = "past"
    TOO_FAR_AHEAD = "too_far_ahead"
    HOLIDAY = "holiday"
    CLOSED = "closed"
    # The business is open, but nobody or nothing suitable is working.
    NOT_WORKING = "not_working"
    GROUP_TOO_LARGE = "group_too_large"
    SERVICE_TOO_LONG = "service_too_long"
    # Only times inside the minimum notice period are left.
    TOO_SOON = "too_soon"
    FULL = "full"


@dataclass(frozen=True)
class Slot:
    """A time that one resource can be booked for. All times are in UTC."""

    starts_at: datetime
    ends_at: datetime
    # The end plus the service's buffer.
    blocked_until: datetime
    resource_id: uuid.UUID
    resource_key: str
    resource_name: str


@dataclass(frozen=True)
class DayAvailability:
    day: date
    # In time order. For the same time, the smallest suitable resource comes first.
    slots: list[Slot] = field(default_factory=list)
    # Set only when there are no slots.
    reason: NoSlotsReason | None = None


@dataclass(frozen=True)
class _Period:
    opens: time
    closes: time


# Opening periods by resource, then weekday. The key None holds the business's own hours.
type _Schedule = dict[uuid.UUID | None, dict[int, list[_Period]]]


async def check_availability(
    context: BusinessContext,
    *,
    service_key: str,
    first_day: date,
    last_day: date | None = None,
    resource_key: str | None = None,
    group_size: int | None = None,
    ignore_booking: uuid.UUID | None = None,
) -> list[DayAvailability]:
    """Return the open slots for each day, or the reason there are none.

    Days are dates where the business is. A slot is only a snapshot: someone else may book
    it first, and the database has the final say when the booking is made. When moving a
    booking, pass it as ignore_booking so that its current time counts as free.
    """
    last_day = last_day or first_day
    if not 0 <= (last_day - first_day).days < MAX_DAYS_PER_SEARCH:
        raise InvalidDates(f"Search between 1 and {MAX_DAYS_PER_SEARCH} days at a time")
    places = _places_needed(context.config, group_size)

    service = await _get_service(context, service_key)
    resources = await _get_resources(context, service, resource_key)
    large_enough = [resource for resource in resources if resource.capacity >= places]
    schedule = await _get_schedule(context)
    bookings = await _get_bookings(context, large_enough, first_day, last_day, ignore_booking)

    days = [first_day + timedelta(days=n) for n in range((last_day - first_day).days + 1)]
    return [_check_day(context, day, service, large_enough, schedule, bookings) for day in days]


def _places_needed(config: BusinessConfig, group_size: int | None) -> int:
    """How much capacity to look for. Only some businesses ask for a group size."""
    size_field = next((f for f in config.booking_fields if f.matches_capacity), None)
    if size_field is None:
        if group_size is not None:
            raise InvalidGroupSize("This business does not take bookings by group size")
        return 1
    if group_size is None:
        raise InvalidGroupSize(f"{size_field.label} is needed to check availability")
    if group_size < 1:
        raise InvalidGroupSize(f"{size_field.label} must be at least 1")
    return group_size


async def _get_service(context: BusinessContext, key: str) -> Service:
    service = await context.session.scalar(
        select(Service).where(
            Service.business_id == context.business_id, Service.key == key, Service.active
        )
    )
    if service is None:
        raise ServiceNotFound("That service is not available")
    return service


async def _get_resources(
    context: BusinessContext, service: Service, key: str | None
) -> list[Resource]:
    """The resources that offer the service, smallest first."""
    query = (
        select(Resource)
        .join(ResourceService, ResourceService.resource_id == Resource.id)
        .where(
            Resource.business_id == context.business_id,
            ResourceService.business_id == context.business_id,
            ResourceService.service_id == service.id,
            Resource.active,
        )
        .order_by(Resource.capacity, Resource.name, Resource.key)
    )
    resources = list(await context.session.scalars(query))
    if key is None:
        return resources
    chosen = [resource for resource in resources if resource.key == key]
    if chosen:
        return chosen

    name = await context.session.scalar(
        select(Resource.name).where(
            Resource.business_id == context.business_id, Resource.key == key, Resource.active
        )
    )
    if name is None:
        raise ResourceNotFound("That choice is not available")
    raise ServiceNotOffered(f"{name} does not offer {service.name}")


async def _get_schedule(context: BusinessContext) -> _Schedule:
    rows = await context.session.scalars(
        select(WorkingHours)
        .where(WorkingHours.business_id == context.business_id)
        .order_by(WorkingHours.opens)
    )
    schedule: _Schedule = defaultdict(lambda: defaultdict(list))
    for row in rows:
        schedule[row.resource_id][row.weekday].append(_Period(row.opens, row.closes))
    return schedule


async def _get_bookings(
    context: BusinessContext,
    resources: list[Resource],
    first_day: date,
    last_day: date,
    ignore_booking: uuid.UUID | None,
) -> dict[uuid.UUID, list[tuple[datetime, datetime]]]:
    """The times each resource is blocked. A day either side covers buffers past midnight."""
    search_start = _to_utc(context, first_day - timedelta(days=1), time.min)
    search_end = _to_utc(context, last_day + timedelta(days=2), time.min)
    query = select(Booking.resource_id, Booking.starts_at, Booking.blocked_until).where(
        Booking.business_id == context.business_id,
        Booking.resource_id.in_([resource.id for resource in resources]),
        Booking.status != "cancelled",
        Booking.starts_at < search_end,
        Booking.blocked_until > search_start,
    )
    if ignore_booking is not None:
        query = query.where(Booking.id != ignore_booking)
    rows = await context.session.execute(query)
    bookings: dict[uuid.UUID, list[tuple[datetime, datetime]]] = defaultdict(list)
    for resource_id, starts_at, blocked_until in rows:
        bookings[resource_id].append((starts_at, blocked_until))
    return bookings


def _check_day(
    context: BusinessContext,
    day: date,
    service: Service,
    resources: list[Resource],
    schedule: _Schedule,
    bookings: dict[uuid.UUID, list[tuple[datetime, datetime]]],
) -> DayAvailability:
    policies = context.config.policies

    def nothing(reason: NoSlotsReason) -> DayAvailability:
        return DayAvailability(day, reason=reason)

    if day < context.today:
        return nothing(NoSlotsReason.PAST)
    if day > context.today + timedelta(days=policies.max_days_ahead):
        return nothing(NoSlotsReason.TOO_FAR_AHEAD)
    if any(holiday.date == day for holiday in context.config.holidays):
        return nothing(NoSlotsReason.HOLIDAY)
    if not schedule[None][day.weekday()]:
        return nothing(NoSlotsReason.CLOSED)
    if not resources:
        return nothing(NoSlotsReason.GROUP_TOO_LARGE)

    working = {
        # A resource with no hours of its own follows the business hours.
        resource.id: schedule[resource.id if resource.id in schedule else None][day.weekday()]
        for resource in resources
    }
    if not any(working.values()):
        return nothing(NoSlotsReason.NOT_WORKING)

    possible = [
        slot
        for resource in resources
        for period in working[resource.id]
        for slot in _slots_in_period(context, day, period, service, resource)
    ]
    if not possible:
        return nothing(NoSlotsReason.SERVICE_TOO_LONG)

    earliest = context.now + timedelta(minutes=policies.minimum_notice_minutes)
    in_time = [slot for slot in possible if slot.starts_at >= earliest]
    if not in_time:
        return nothing(NoSlotsReason.TOO_SOON)

    free = [slot for slot in in_time if _is_free(slot, bookings.get(slot.resource_id, []))]
    if not free:
        return nothing(NoSlotsReason.FULL)
    # Sorting is stable, so resources stay smallest first within each time.
    return DayAvailability(day, sorted(free, key=lambda slot: slot.starts_at))


def _slots_in_period(
    context: BusinessContext, day: date, period: _Period, service: Service, resource: Resource
) -> list[Slot]:
    """Every start time where the service finishes by closing time.

    The buffer may run past closing time, because no customer is there for it.
    """
    # Steps are taken in UTC, so they stay the right length when the clocks change.
    start = _to_utc(context, day, period.opens)
    closes = _to_utc(context, day, period.closes)
    duration = timedelta(minutes=service.duration_minutes)
    buffer = timedelta(minutes=service.buffer_minutes)
    step = timedelta(minutes=context.config.policies.slot_interval_minutes)

    slots = []
    while start + duration <= closes:
        end = start + duration
        slots.append(Slot(start, end, end + buffer, resource.id, resource.key, resource.name))
        start += step
    return slots


def _is_free(slot: Slot, blocked: list[tuple[datetime, datetime]]) -> bool:
    """Uses the same overlap rule as the database constraint on bookings."""
    return not any(
        slot.starts_at < until and start < slot.blocked_until for start, until in blocked
    )


def _to_utc(context: BusinessContext, day: date, clock_time: time) -> datetime:
    return datetime.combine(day, clock_time, tzinfo=context.timezone).astimezone(UTC)
