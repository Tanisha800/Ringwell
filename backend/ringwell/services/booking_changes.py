"""Finds, moves and cancels bookings for a caller whose identity is verified.

Moves and cancellations use the same two steps as new bookings: prepare, read back, then
confirm after the caller has spoken again.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Select, select

from ringwell.db.models import Booking, Customer, Resource, Service
from ringwell.services.availability import Slot
from ringwell.services.booking_fields import get_group_size
from ringwell.services.bookings import BookingDetails, describe_booking
from ringwell.services.call import CallState
from ringwell.services.context import BusinessContext
from ringwell.services.errors import (
    BookingNotFound,
    ChangeTooLate,
    DetailsChanged,
    NothingToChange,
)
from ringwell.services.pending import (
    check_can_confirm,
    lock_pending_action,
    mark_used,
    save_pending_action,
)
from ringwell.services.slots import find_slot, lock_resource, refusing_overlaps


class ExistingBooking(BaseModel):
    """A saved booking. Times are in UTC."""

    model_config = ConfigDict(frozen=True)

    booking_id: uuid.UUID
    service_name: str
    resource_name: str
    starts_at: datetime
    ends_at: datetime
    customer_name: str
    fields: dict[str, Any]


class BookingMove(BaseModel):
    """A booking as it is now, and as it will be."""

    model_config = ConfigDict(frozen=True)

    before: ExistingBooking
    after: BookingDetails


@dataclass(frozen=True)
class PreparedMove:
    """Nothing has moved yet."""

    pending_id: uuid.UUID
    move: BookingMove


@dataclass(frozen=True)
class PreparedCancellation:
    """Nothing is cancelled yet."""

    pending_id: uuid.UUID
    booking: ExistingBooking


@dataclass(frozen=True)
class _Found:
    booking: Booking
    service: Service
    resource: Resource
    customer: Customer

    def describe(self) -> ExistingBooking:
        return ExistingBooking(
            booking_id=self.booking.id,
            service_name=self.service.name,
            resource_name=self.resource.name,
            starts_at=self.booking.starts_at,
            ends_at=self.booking.ends_at,
            customer_name=self.customer.name,
            fields=self.booking.extra_fields,
        )


async def find_bookings(context: BusinessContext, call: CallState) -> list[ExistingBooking]:
    """The verified caller's upcoming bookings, soonest first."""
    query = _own_bookings(context, call).where(Booking.starts_at > context.now)
    rows = await context.session.execute(query.order_by(Booking.starts_at))
    return [_Found(*row).describe() for row in rows]


async def prepare_reschedule(
    context: BusinessContext,
    call: CallState,
    booking_id: uuid.UUID,
    *,
    starts_at: datetime,
    resource_key: str | None = None,
) -> PreparedMove:
    """Check a new time for a booking and hold it until the caller agrees.

    The booking keeps its resource if that is free. Otherwise another suitable one is
    offered, and the read-back says so.
    """
    found = await _get_own_booking(context, call, booking_id)
    _check_in_time(context, found.booking)
    after, slot = await _plan_move(context, found, starts_at, resource_key)
    if (slot.starts_at, slot.resource_id) == (found.booking.starts_at, found.booking.resource_id):
        raise NothingToChange("The booking is already at that time")

    move = BookingMove(before=found.describe(), after=after)
    pending_id = await save_pending_action(
        context, call, "reschedule", move.model_dump(mode="json"), booking_id
    )
    return PreparedMove(pending_id, move)


async def confirm_reschedule(
    context: BusinessContext, call: CallState, pending_id: uuid.UUID
) -> BookingMove:
    """Move the booking. Repeating this changes nothing more.

    The same row is updated in one step, so the caller never loses the old time without
    getting the new one.
    """
    call.identity.require_verified()
    pending = await lock_pending_action(context, call, pending_id, "reschedule")
    move = BookingMove.model_validate(pending.details)
    if pending.used_at is not None:
        return move
    check_can_confirm(context, call, pending)

    found = await _get_own_booking(context, call, move.before.booking_id, lock=True)
    _check_in_time(context, found.booking)
    await lock_resource(context, move.after.resource_key)
    after, slot = await _plan_move(context, found, move.after.starts_at, move.after.resource_key)
    if BookingMove(before=found.describe(), after=after) != move:
        raise DetailsChanged("The details have changed since they were read back")

    async with refusing_overlaps(context):
        found.booking.resource_id = slot.resource_id
        found.booking.starts_at = slot.starts_at
        found.booking.ends_at = slot.ends_at
        found.booking.blocked_until = slot.blocked_until
    await mark_used(context, pending, found.booking.id)
    return move


async def prepare_cancellation(
    context: BusinessContext, call: CallState, booking_id: uuid.UUID
) -> PreparedCancellation:
    """Check that a booking can be cancelled and hold the request until the caller agrees."""
    found = await _get_own_booking(context, call, booking_id)
    _check_in_time(context, found.booking)
    booking = found.describe()
    pending_id = await save_pending_action(
        context, call, "cancel", booking.model_dump(mode="json"), booking_id
    )
    return PreparedCancellation(pending_id, booking)


async def confirm_cancellation(
    context: BusinessContext, call: CallState, pending_id: uuid.UUID
) -> ExistingBooking:
    """Cancel the booking and free its time. Repeating this changes nothing more."""
    call.identity.require_verified()
    pending = await lock_pending_action(context, call, pending_id, "cancel")
    booking = ExistingBooking.model_validate(pending.details)
    if pending.used_at is not None:
        return booking
    check_can_confirm(context, call, pending)

    found = await _get_own_booking(context, call, booking.booking_id, lock=True)
    _check_in_time(context, found.booking)
    if found.describe() != booking:
        raise DetailsChanged("The booking has changed since it was read back")

    found.booking.status = "cancelled"
    await mark_used(context, pending, found.booking.id)
    return booking


def _own_bookings(
    context: BusinessContext, call: CallState
) -> Select[tuple[Booking, Service, Resource, Customer]]:
    """Active bookings of the verified caller. Everything here starts from this query."""
    return (
        select(Booking, Service, Resource, Customer)
        .join(Service, Booking.service_id == Service.id)
        .join(Resource, Booking.resource_id == Resource.id)
        .join(Customer, Booking.customer_id == Customer.id)
        .where(
            Booking.business_id == context.business_id,
            Booking.customer_id == call.identity.require_verified(),
            Booking.status == "confirmed",
        )
    )


async def _get_own_booking(
    context: BusinessContext, call: CallState, booking_id: uuid.UUID, *, lock: bool = False
) -> _Found:
    query = _own_bookings(context, call).where(Booking.id == booking_id)
    if lock:
        # A change from another call waits here, then sees the result of this one.
        query = query.with_for_update(of=Booking).execution_options(populate_existing=True)
    row = (await context.session.execute(query)).one_or_none()
    if row is None:
        # The same answer for a wrong ID, a cancelled booking and someone else's booking.
        raise BookingNotFound("That booking could not be found")
    return _Found(*row)


def _check_in_time(context: BusinessContext, booking: Booking) -> None:
    """Apply the business's rule for changes close to the booking."""
    policies = context.config.policies
    if booking.starts_at <= context.now:
        raise ChangeTooLate("That booking has already started")
    window = timedelta(hours=policies.cancellation_window_hours)
    if policies.late_change == "handoff" and booking.starts_at - context.now < window:
        raise ChangeTooLate(
            f"Changes need at least {policies.cancellation_window_hours} hours' notice"
        )


async def _plan_move(
    context: BusinessContext, found: _Found, starts_at: datetime, resource_key: str | None
) -> tuple[BookingDetails, Slot]:
    fields = found.booking.extra_fields
    slot = await find_slot(
        context,
        service_key=found.service.key,
        starts_at=starts_at,
        resource_key=resource_key,
        group_size=get_group_size(context.config, fields),
        prefer_resource=found.booking.resource_id,
        # Its own time does not get in the way of moving it by a few minutes.
        ignore_booking=found.booking.id,
    )
    details = describe_booking(
        context, found.service.key, slot, found.customer.name, found.customer.phone, fields
    )
    return details, slot
