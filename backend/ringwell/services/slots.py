"""Finds and claims one exact slot, for a new booking or a move."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from psycopg.errors import ExclusionViolation
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ringwell.services.availability import Slot, check_availability
from ringwell.services.context import BusinessContext
from ringwell.services.errors import SlotNotAvailable


async def find_slot(
    context: BusinessContext,
    *,
    service_key: str,
    starts_at: datetime,
    resource_key: str | None,
    group_size: int | None,
    prefer_resource: uuid.UUID | None = None,
    ignore_booking: uuid.UUID | None = None,
) -> Slot:
    """Return the open slot at this time, or raise an error with the day's other slots.

    A time without a timezone is taken as local time where the business is.
    """
    # Compare in UTC. Python ignores the offset when both times share a timezone.
    if starts_at.tzinfo is None:
        wanted = starts_at.replace(tzinfo=context.timezone).astimezone(UTC)
        # When the clocks go forward, an hour does not exist, and Python would quietly use
        # the hour after it. That is not the time the caller asked for.
        exists = wanted.astimezone(context.timezone).replace(tzinfo=None) == starts_at
    else:
        wanted, exists = starts_at.astimezone(UTC), True

    [day] = await check_availability(
        context,
        service_key=service_key,
        first_day=wanted.astimezone(context.timezone).date(),
        resource_key=resource_key,
        group_size=group_size,
        ignore_booking=ignore_booking,
    )
    matches = [slot for slot in day.slots if exists and slot.starts_at == wanted]
    if not matches:
        raise SlotNotAvailable(day)
    return next((slot for slot in matches if slot.resource_id == prefer_resource), matches[0])


async def lock_resource(context: BusinessContext, resource_key: str) -> None:
    """Make bookings for one resource wait for each other until this transaction ends.

    The exclusion constraint already prevents a double-booking. Taking turns lets the
    second caller see the first booking and get other times, instead of a database
    deadlock when both insert at the same moment.
    """
    name = f"{context.business_id}:{resource_key}"
    await context.session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(name, 0)))
    )


@asynccontextmanager
async def refusing_overlaps(context: BusinessContext) -> AsyncIterator[None]:
    """Save changes made inside, and explain it if the database refuses an overlap."""
    try:
        # A savepoint, so the session still works if the database refuses the row.
        async with context.session.begin_nested():
            yield
    except IntegrityError as error:
        if isinstance(error.orig, ExclusionViolation):
            raise SlotNotAvailable from error
        raise
