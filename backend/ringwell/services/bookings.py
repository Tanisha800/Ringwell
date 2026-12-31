"""Creates bookings in two steps, so nothing is booked without the caller's agreement.

1. prepare_booking checks everything and saves a pending action. The agent reads it back.
2. confirm_booking runs that action, but only after the caller has spoken again.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from ringwell.config.schema import Price
from ringwell.db.models import Booking, Service
from ringwell.services.availability import Slot
from ringwell.services.booking_fields import check_booking_fields, get_group_size
from ringwell.services.call import CallState
from ringwell.services.context import BusinessContext
from ringwell.services.customers import check_new_booking_identity, get_or_create_customer
from ringwell.services.errors import DetailsChanged
from ringwell.services.pending import (
    check_can_confirm,
    lock_pending_action,
    mark_used,
    save_pending_action,
)
from ringwell.services.slots import find_slot, lock_resource, refusing_overlaps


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

    This does not reserve the time.
    """
    details, _ = await _plan_booking(context, call, request)
    pending_id = await save_pending_action(context, call, "create", details.model_dump(mode="json"))
    return PreparedBooking(pending_id, details)


async def confirm_booking(
    context: BusinessContext, call: CallState, pending_id: uuid.UUID
) -> ConfirmedBooking:
    """Make the prepared booking. Repeating this returns the same booking.

    Everything is checked again, because time has passed since the read-back. If anything
    is different, nothing is booked and the caller must agree to the new details.
    """
    pending = await lock_pending_action(context, call, pending_id, "create")
    details = BookingDetails.model_validate(pending.details)
    if pending.used_at is not None:
        assert pending.booking_id is not None  # Guaranteed by a database constraint.
        return ConfirmedBooking(pending.booking_id, details)
    check_can_confirm(context, call, pending)

    await lock_resource(context, details.resource_key)
    request = BookingRequest(
        service_key=details.service_key,
        starts_at=details.starts_at,
        name=details.customer_name,
        phone=details.phone,
        # The one that was read back. Another is never swapped in without asking.
        resource_key=details.resource_key,
        fields=details.fields,
    )
    current, slot = await _plan_booking(context, call, request)
    if current != details:
        raise DetailsChanged("The details have changed since they were read back")

    customer = await get_or_create_customer(
        context, call.identity, name=details.customer_name, phone=details.phone
    )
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
        idempotency_key=pending.id,
    )
    async with refusing_overlaps(context):
        context.session.add(booking)
    await mark_used(context, pending, booking.id)
    return ConfirmedBooking(booking.id, details)


async def _plan_booking(
    context: BusinessContext, call: CallState, request: BookingRequest
) -> tuple[BookingDetails, Slot]:
    """Check a request against the config, the caller's identity and the open slots."""
    fields = check_booking_fields(context.config, request.fields)
    name, phone = await check_new_booking_identity(
        context, call.identity, name=request.name, phone=request.phone
    )
    slot = await find_slot(
        context,
        service_key=request.service_key,
        starts_at=request.starts_at,
        resource_key=request.resource_key,
        group_size=get_group_size(context.config, fields),
    )
    return describe_booking(context, request.service_key, slot, name, phone, fields), slot


def describe_booking(
    context: BusinessContext,
    service_key: str,
    slot: Slot,
    customer_name: str,
    phone: str,
    fields: dict[str, Any],
) -> BookingDetails:
    """Put together the details to read back, with the current name and price."""
    service = next(s for s in context.config.services if s.key == service_key)
    return BookingDetails(
        service_key=service.key,
        service_name=service.name,
        resource_key=slot.resource_key,
        resource_name=slot.resource_name,
        starts_at=slot.starts_at,
        ends_at=slot.ends_at,
        price=service.price,
        customer_name=customer_name,
        phone=phone,
        fields=fields,
    )
