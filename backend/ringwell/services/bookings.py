"""Creates bookings in two steps, so nothing is booked without the caller's agreement.

1. prepare_booking checks everything and saves a pending action. The agent reads it back.
2. confirm_booking runs that action, but only after the caller has spoken again.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg.errors import ExclusionViolation
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from ringwell.config.schema import Price
from ringwell.db.models import Booking, Customer, PendingAction, Service
from ringwell.services.availability import Slot, check_availability
from ringwell.services.booking_fields import check_booking_fields, get_group_size
from ringwell.services.call import CallState
from ringwell.services.context import BusinessContext
from ringwell.services.customers import check_new_booking_identity, get_or_create_customer
from ringwell.services.errors import (
    CallerHasNotReplied,
    ConfirmationExpired,
    DetailsChanged,
    PendingActionNotFound,
    SlotNotAvailable,
)

CONFIRMATION_LIFETIME = timedelta(minutes=10)


@dataclass(frozen=True)
class BookingRequest:
    service_key: str
    # A time without a timezone is taken as local time where the business is.
    starts_at: datetime
    name: str
    phone: str
    # None means any suitable resource.
    resource_key: str | None = None
    # Answers to the business's booking_fields.
    fields: dict[str, Any] = field(default_factory=dict)


class BookingDetails(BaseModel):
    """Everything to read back to the caller. Times are in UTC."""

    model_config = ConfigDict(frozen=True)

    service_key: str
    service_name: str
    resource_key: str
    resource_name: str
    starts_at: datetime
    ends_at: datetime
    price: Price
    customer_name: str
    phone: str
    fields: dict[str, Any]


@dataclass(frozen=True)
class PreparedBooking:
    """Nothing is booked yet."""

    pending_id: uuid.UUID
    details: BookingDetails


@dataclass(frozen=True)
class ConfirmedBooking:
    booking_id: uuid.UUID
    details: BookingDetails


async def prepare_booking(
    context: BusinessContext, call: CallState, request: BookingRequest
) -> PreparedBooking:
    """Check a booking and hold its details until the caller agrees.

    This does not reserve the time. Preparing again replaces anything still waiting on
    this call, so a caller who changes their mind cannot confirm the old version.
    """
    details, _ = await _plan_booking(context, call, request)

    await context.session.execute(
        update(PendingAction)
        .where(
            PendingAction.business_id == context.business_id,
            PendingAction.call_id == call.call_id,
            PendingAction.used_at.is_(None),
            PendingAction.expires_at > context.now,
        )
        .values(expires_at=context.now)
    )
    pending = PendingAction(
        business_id=context.business_id,
        call_id=call.call_id,
        action="create",
        details=details.model_dump(mode="json"),
        prepared_at_turn=call.caller_turns,
        expires_at=context.now + CONFIRMATION_LIFETIME,
    )
    context.session.add(pending)
    await context.session.flush()
    return PreparedBooking(pending.id, details)


async def confirm_booking(
    context: BusinessContext, call: CallState, pending_id: uuid.UUID
) -> ConfirmedBooking:
    """Make the prepared booking. Repeating this returns the same booking.

    Everything is checked again, because time has passed since the read-back. If anything
    is different, nothing is booked and the caller must agree to the new details.
    """
    pending = await _lock_pending_action(context, call, pending_id, action="create")
    details = BookingDetails.model_validate(pending.details)
    if pending.used_at is not None:
        assert pending.booking_id is not None  # Guaranteed by a database constraint.
        return ConfirmedBooking(pending.booking_id, details)
    if pending.expires_at <= context.now:
        raise ConfirmationExpired("Those details are no longer waiting for confirmation")
    if call.caller_turns <= pending.prepared_at_turn:
        raise CallerHasNotReplied("Read the details back and wait for the caller to answer")

    request = BookingRequest(
        service_key=details.service_key,
        starts_at=details.starts_at,
        name=details.customer_name,
        phone=details.phone,
        # The one that was read back. Another is never swapped in without asking.
        resource_key=details.resource_key,
        fields=details.fields,
    )
    current, slot = await _plan_booking(context, call, request, lock=True)
    if current != details:
        raise DetailsChanged("The details have changed since they were read back")

    customer = await get_or_create_customer(
        context, call.identity, name=details.customer_name, phone=details.phone
    )
    booking = await _save_booking(context, pending.id, details, slot, customer)
    pending.used_at = context.now
    pending.booking_id = booking.id
    await context.session.flush()
    return ConfirmedBooking(booking.id, details)


async def _plan_booking(
    context: BusinessContext, call: CallState, request: BookingRequest, *, lock: bool = False
) -> tuple[BookingDetails, Slot]:
    """Check a request against the config, the caller's identity and the open slots."""
    fields = check_booking_fields(context.config, request.fields)
    name, phone = await check_new_booking_identity(
        context, call.identity, name=request.name, phone=request.phone
    )
    slot = await _find_slot(context, request, get_group_size(context.config, fields), lock=lock)
    service = next(s for s in context.config.services if s.key == request.service_key)
    details = BookingDetails(
        service_key=service.key,
        service_name=service.name,
        resource_key=slot.resource_key,
        resource_name=slot.resource_name,
        starts_at=slot.starts_at,
        ends_at=slot.ends_at,
        price=service.price,
        customer_name=name,
        phone=phone,
        fields=fields,
    )
    return details, slot


async def _find_slot(
    context: BusinessContext, request: BookingRequest, group_size: int | None, *, lock: bool
) -> Slot:
    starts_at = request.starts_at
    if starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=context.timezone)
    # Compare in UTC. Python ignores the offset when both times share a timezone.
    starts_at = starts_at.astimezone(UTC)
    if lock:
        await _lock_resource(context, request.resource_key)

    [day] = await check_availability(
        context,
        service_key=request.service_key,
        first_day=starts_at.astimezone(context.timezone).date(),
        resource_key=request.resource_key,
        group_size=group_size,
    )
    for slot in day.slots:
        if slot.starts_at == starts_at:
            return slot
    raise SlotNotAvailable(day)


async def _lock_resource(context: BusinessContext, resource_key: str | None) -> None:
    """Make bookings for one resource wait for each other until this transaction ends.

    The exclusion constraint already prevents a double-booking. Taking turns lets the
    second caller see the first booking and get other times, instead of a database
    deadlock when both insert at the same moment.
    """
    name = f"{context.business_id}:{resource_key}"
    await context.session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(name, 0)))
    )


async def _save_booking(
    context: BusinessContext,
    pending_id: uuid.UUID,
    details: BookingDetails,
    slot: Slot,
    customer: Customer,
) -> Booking:
    service_id = await context.session.scalar(
        select(Service.id).where(
            Service.business_id == context.business_id, Service.key == details.service_key
        )
    )
    booking = Booking(
        business_id=context.business_id,
        customer_id=customer.id,
        service_id=service_id,
        resource_id=slot.resource_id,
        starts_at=slot.starts_at,
        ends_at=slot.ends_at,
        blocked_until=slot.blocked_until,
        extra_fields=details.fields,
        idempotency_key=pending_id,
    )
    try:
        # A savepoint, so the session still works if the database refuses the row.
        async with context.session.begin_nested():
            context.session.add(booking)
    except IntegrityError as error:
        if isinstance(error.orig, ExclusionViolation):
            raise SlotNotAvailable from error
        raise
    return booking


async def _lock_pending_action(
    context: BusinessContext, call: CallState, pending_id: uuid.UUID, *, action: str
) -> PendingAction:
    """Load the action from this call. A second attempt waits here until the first ends."""
    pending = await context.session.scalar(
        select(PendingAction)
        .where(
            PendingAction.business_id == context.business_id,
            PendingAction.call_id == call.call_id,
            PendingAction.id == pending_id,
            PendingAction.action == action,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if pending is None:
        raise PendingActionNotFound("There is nothing waiting to be confirmed")
    return pending
