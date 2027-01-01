"""The tools that book, move and cancel.

Each one works in two calls. The first checks everything and changes nothing. It returns the
details to read back and a confirmation_id. The second passes that ID and makes the change, but
the service layer refuses it unless the caller has spoken in between.
"""

import uuid
from collections.abc import Mapping
from datetime import date, datetime, time
from typing import Any

from livekit.agents import llm
from pydantic import field_validator, model_validator

from ringwell.agent.call_session import CallSession
from ringwell.agent.tools import (
    START_AGAIN,
    Arguments,
    build_tool,
    describe_booking,
)
from ringwell.agent.wording import say_phone, say_price
from ringwell.config.schema import BookingField
from ringwell.services.booking_changes import (
    ExistingBooking,
    confirm_cancellation,
    confirm_reschedule,
    prepare_cancellation,
    prepare_reschedule,
)
from ringwell.services.bookings import (
    BookingDetails,
    BookingRequest,
    confirm_booking,
    prepare_booking,
)
from ringwell.services.context import BusinessContext
from ringwell.services.customers import names_match, normalize_phone

TWO_CALLS = (
    "This takes two calls. First call it with the details: nothing changes yet, and you get a "
    "confirmation_id. Read the details back and ask if they are right. Only after the caller "
    "clearly says yes, call it again with just the confirmation_id. If the caller changes "
    "anything, start again with the new details and no confirmation_id."
)

CONFIRMATION_ID = {
    "type": ["string", "null"],
    "description": "Only for the second call, after the caller has said yes.",
}
DAY = {"type": ["string", "null"], "description": "Date as YYYY-MM-DD."}
START_TIME = {
    "type": ["string", "null"],
    "description": "Start time as HH:MM on the 24-hour clock, local to the business.",
}
BOOKING_ID = {"type": ["string", "null"], "description": "The booking_id from find_booking."}


class _WriteArguments(Arguments):
    """Everything is optional here, because the second call needs only the confirmation_id."""

    confirmation_id: uuid.UUID | None = None

    @model_validator(mode="before")
    @classmethod
    def _read_blank_as_missing(cls, values: Any) -> Any:
        if not isinstance(values, Mapping):
            return values
        return {key: None if value == "" else value for key, value in values.items()}

    def require(self, *names: str) -> None:
        """Ask for anything the first call left out."""
        if missing := [name for name in names if getattr(self, name) is None]:
            raise llm.ToolError(f"Still needed: {', '.join(missing)}. Ask the caller.")


class _TimedArguments(_WriteArguments):
    day: date | None = None
    start_time: time | None = None
    resource: str | None = None

    @field_validator("start_time")
    @classmethod
    def _is_local(cls, value: time | None) -> time | None:
        # "10:00Z" would otherwise book a different hour from the one the caller asked for.
        if value is not None and value.tzinfo is not None:
            raise ValueError("Use the local time, without a timezone")
        return value

    @property
    def starts_at(self) -> datetime:
        return datetime.combine(self.day, self.start_time)


class _CreateArguments(_TimedArguments):
    service: str | None = None
    name: str | None = None
    phone: str | None = None
    details: dict[str, Any] | None = None


class _RescheduleArguments(_TimedArguments):
    booking_id: uuid.UUID | None = None


class _CancelArguments(_WriteArguments):
    booking_id: uuid.UUID | None = None


def build_write_tools(session: CallSession) -> list[llm.Tool]:
    """Tools that change bookings, and only after the caller has agreed."""
    config = session.config
    resource = {
        "type": ["string", "null"],
        "enum": [*(item.key for item in config.resources), None],
        "description": "Only if the caller asks for one in particular.",
    }
    create = {
        "service": {
            "type": ["string", "null"],
            "enum": [*(service.key for service in config.services), None],
        },
        "day": DAY,
        "start_time": START_TIME,
        "name": {"type": ["string", "null"], "description": "The caller's full name."},
        "phone": {"type": ["string", "null"], "description": "The caller's phone number."},
        "resource": resource,
        "confirmation_id": CONFIRMATION_ID,
    }
    if config.booking_fields:
        create["details"] = {
            "type": ["object", "null"],
            "properties": {item.key: _describe_field(item) for item in config.booking_fields},
            "additionalProperties": False,
        }

    return [
        build_tool(
            session,
            "create_booking",
            f"Make a new booking. {TWO_CALLS}",
            _CreateArguments,
            _create_booking,
            create,
        ),
        build_tool(
            session,
            "reschedule_booking",
            f"Move a booking to a new time. Use find_booking first. {TWO_CALLS}",
            _RescheduleArguments,
            _reschedule_booking,
            {
                "booking_id": BOOKING_ID,
                "day": DAY,
                "start_time": START_TIME,
                "resource": resource,
                "confirmation_id": CONFIRMATION_ID,
            },
        ),
        build_tool(
            session,
            "cancel_booking",
            f"Cancel a booking. Use find_booking first. {TWO_CALLS}",
            _CancelArguments,
            _cancel_booking,
            {"booking_id": BOOKING_ID, "confirmation_id": CONFIRMATION_ID},
        ),
    ]


def _describe_field(field: BookingField) -> dict[str, Any]:
    need = "Required" if field.required else "Optional"
    schema: dict[str, Any] = {"description": f"{need}. {field.label}"}
    if field.type == "choice":
        return schema | {"type": ["string", "null"], "enum": [*(field.options or []), None]}
    return schema | {"type": ["string" if field.type == "text" else field.type, "null"]}


async def _create_booking(
    session: CallSession, context: BusinessContext, arguments: _CreateArguments
) -> dict[str, Any]:
    if pending_id := arguments.confirmation_id:
        _refuse_changes(session, context, arguments)
        booked = await confirm_booking(context, session.call, pending_id)
        return {
            "status": "booked",
            "booking_id": str(booked.booking_id),
            "booking": _read_back(context, booked.details),
        }

    arguments.require("service", "day", "start_time", "name", "phone")
    request = BookingRequest(
        service_key=arguments.service,
        starts_at=arguments.starts_at,
        name=arguments.name,
        phone=arguments.phone,
        resource_key=arguments.resource,
        fields=arguments.details or {},
    )
    prepared = await prepare_booking(context, session.call, request)
    return _ask_for_yes(
        session,
        prepared.pending_id,
        _as_arguments(context, prepared.details),
        _read_back(context, prepared.details),
    )


async def _reschedule_booking(
    session: CallSession, context: BusinessContext, arguments: _RescheduleArguments
) -> dict[str, Any]:
    if pending_id := arguments.confirmation_id:
        _refuse_changes(session, context, arguments)
        moved = await confirm_reschedule(context, session.call, pending_id)
        return {"status": "moved", "booking": _read_back(context, moved.after)}

    arguments.require("booking_id", "day", "start_time")
    prepared = await prepare_reschedule(
        context,
        session.call,
        arguments.booking_id,
        starts_at=arguments.starts_at,
        resource_key=arguments.resource,
    )
    move = prepared.move
    return _ask_for_yes(
        session,
        prepared.pending_id,
        _as_arguments(context, move.after) | {"booking_id": arguments.booking_id},
        {"now": _read_back(context, move.before), "new": _read_back(context, move.after)},
    )


async def _cancel_booking(
    session: CallSession, context: BusinessContext, arguments: _CancelArguments
) -> dict[str, Any]:
    if pending_id := arguments.confirmation_id:
        _refuse_changes(session, context, arguments)
        cancelled = await confirm_cancellation(context, session.call, pending_id)
        return {"status": "cancelled", "booking": _read_back(context, cancelled)}

    arguments.require("booking_id")
    prepared = await prepare_cancellation(context, session.call, arguments.booking_id)
    return _ask_for_yes(
        session,
        prepared.pending_id,
        {"booking_id": arguments.booking_id},
        _read_back(context, prepared.booking),
    )


def _ask_for_yes(
    session: CallSession,
    pending_id: uuid.UUID,
    expected: dict[str, Any],
    read_back: dict[str, Any],
) -> dict[str, Any]:
    session.prepared[pending_id] = expected
    return {
        "status": "nothing has changed yet",
        "next_step": "Read these details back and ask if they are right. Then wait.",
        "details": read_back,
        "confirmation_id": str(pending_id),
    }


def _read_back(
    context: BusinessContext, booking: BookingDetails | ExistingBooking
) -> dict[str, Any]:
    described = describe_booking(context, booking) | {"name": booking.customer_name}
    if isinstance(booking, BookingDetails):
        described["phone"] = say_phone(booking.phone)
        described["price"] = say_price(booking.price, context.config.business.currency)
    return described


def _as_arguments(context: BusinessContext, details: BookingDetails) -> dict[str, Any]:
    """The prepared details in the form that the LLM would pass them."""
    local = details.starts_at.astimezone(context.timezone)
    return {
        "service": details.service_key,
        "day": local.date(),
        "start_time": local.time(),
        "resource": details.resource_key,
        "name": details.customer_name,
        "phone": details.phone,
        "details": details.fields,
    }


def _refuse_changes(
    session: CallSession, context: BusinessContext, arguments: _WriteArguments
) -> None:
    """Refuse a confirmation that also carries different details.

    Ignoring them would book the old version after a caller says "yes, but make it eleven".
    Repeating the same details is fine. The service layer handles an unknown ID.
    """
    expected = session.prepared.get(arguments.confirmation_id)
    if expected is None:
        return

    def is_same(key: str, value: Any) -> bool:
        match key:
            case "name":
                return names_match(value, expected.get("name", ""))
            case "phone":
                region = context.config.business.phone_region
                return normalize_phone(value, region) == expected.get("phone")
            case "details":
                saved = expected.get("details", {})
                return all(
                    str(answer).strip().casefold() == str(saved.get(item, "")).casefold()
                    for item, answer in value.items()
                    if answer is not None
                )
            case _:
                return value == expected.get(key)

    given = arguments.model_dump(exclude_none=True, exclude={"confirmation_id"})
    if different := [key for key, value in given.items() if not is_same(key, value)]:
        raise llm.ToolError(
            f"Nothing has changed. These differ from what was read back: {', '.join(different)}. "
            + START_AGAIN
        )
