"""The tools that look things up, and the parts shared by every tool.

Each tool checks its arguments, then calls a service.

The business, the call and the time come from the server. The LLM cannot choose them.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from itertools import groupby
from typing import Any

from livekit.agents import function_tool, llm
from pydantic import BaseModel, ConfigDict, ValidationError

from ringwell.agent.wording import say_date, say_moment, say_price
from ringwell.config import BusinessConfig
from ringwell.db.session import Database
from ringwell.services.availability import (
    DayAvailability,
    NoSlotsReason,
    Slot,
    check_availability,
)
from ringwell.services.booking_changes import ExistingBooking, find_bookings
from ringwell.services.bookings import BookingDetails
from ringwell.services.call import CallState
from ringwell.services.context import BusinessContext
from ringwell.services.customers import verify_customer
from ringwell.services.errors import (
    BookingNotFound,
    ChangeTooLate,
    ConfirmationExpired,
    DetailsChanged,
    EmergencyReported,
    IdentityNotVerified,
    InvalidDates,
    InvalidPhone,
    PendingActionNotFound,
    ServiceError,
    SlotNotAvailable,
    TooManyIdentityAttempts,
)

logger = logging.getLogger(__name__)

# The whole result goes to the LLM, so a long search would use up the free token quota.
MAX_DAYS_PER_SEARCH = 14

NO_SLOTS = {
    NoSlotsReason.PAST: "this day has passed",
    NoSlotsReason.TOO_FAR_AHEAD: "too far ahead to book",
    NoSlotsReason.HOLIDAY: "closed for a holiday",
    NoSlotsReason.CLOSED: "closed on this day",
    NoSlotsReason.NOT_WORKING: "open, but nobody or nothing suitable is available on this day",
    NoSlotsReason.GROUP_TOO_LARGE: "nothing is large enough for this group",
    NoSlotsReason.SERVICE_TOO_LONG: "the service does not fit in the working hours",
    NoSlotsReason.TOO_SOON: "any times left are too soon to book",
    NoSlotsReason.FULL: "fully booked",
}

START_AGAIN = (
    "Call the tool again with all the details and no confirmation_id. Then read the details back "
    "and ask again."
)

EMERGENCY_ADVICE = (
    "Tell the caller to contact their local emergency services now. Booking has stopped for the "
    "rest of this call, so do not offer it."
)

# What the LLM should do next, for errors where the message alone is not enough.
ADVICE = {
    IdentityNotVerified.code: "Do not say which detail was wrong, because you do not know. Ask "
    "the caller to check both their full name and phone number.",
    TooManyIdentityAttempts.code: "Do not try again. Offer a callback from a person.",
    InvalidPhone.code: "Ask for the whole number, including the area code.",
    BookingNotFound.code: "Use find_booking to get the right booking_id.",
    ChangeTooLate.code: "Offer a callback from a person.",
    PendingActionNotFound.code: START_AGAIN,
    ConfirmationExpired.code: START_AGAIN,
    DetailsChanged.code: START_AGAIN,
    EmergencyReported.code: EMERGENCY_ADVICE,
}


@dataclass
class CallSession:
    """Everything the tools need for one call. All of it is set by the server."""

    database: Database
    business_id: uuid.UUID
    config: BusinessConfig
    call: CallState = field(default_factory=CallState)
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    # The arguments the caller is being asked to agree to, by confirmation ID.
    prepared: dict[uuid.UUID, dict[str, Any]] = field(default_factory=dict)
    # An LLM can ask for several tools at once. Running them one at a time means that
    # guesses made together still count towards the limit on identity attempts.
    one_at_a_time: asyncio.Lock = field(default_factory=asyncio.Lock)


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _NoArguments(Arguments):
    pass


class _AvailabilityArguments(Arguments):
    service: str
    first_day: date
    last_day: date | None = None
    resource: str | None = None
    group_size: int | None = None


class _FindBookingArguments(Arguments):
    name: str
    phone: str


def build_read_tools(session: CallSession) -> list[llm.Tool]:
    """Tools that look things up and change nothing."""
    config = session.config
    availability = {
        "service": {
            "type": "string",
            "enum": [service.key for service in config.services],
            "description": "The service to look for.",
        },
        "first_day": {"type": "string", "description": "First date to check, as YYYY-MM-DD."},
        "last_day": {
            "type": ["string", "null"],
            "description": "Last date to check, as YYYY-MM-DD. Leave out to check one day. "
            f"At most {MAX_DAYS_PER_SEARCH} days in total.",
        },
        "resource": {
            "type": ["string", "null"],
            "enum": [*(resource.key for resource in config.resources), None],
            "description": "Only if the caller asks for one in particular.",
        },
    }
    required = ["service", "first_day"]
    # Other businesses never see this, so the LLM is not tempted to fill it in.
    if size := next((item for item in config.booking_fields if item.matches_capacity), None):
        availability["group_size"] = {
            "type": "integer",
            "description": f"{size.label}. If the caller has not said, ask: {size.question}",
        }
        required.append("group_size")

    return [
        build_tool(
            session,
            "get_services",
            "List the services, with their prices, lengths and who or what provides them.",
            _NoArguments,
            _get_services,
        ),
        build_tool(
            session,
            "check_availability",
            "Find the free start times for a service. Times are local to the business. Offer "
            "the caller two or three that suit them, not the whole list.",
            _AvailabilityArguments,
            _check_availability,
            availability,
            required,
        ),
        build_tool(
            session,
            "find_booking",
            "Check who the caller is and find their upcoming bookings. Ask for both details "
            "first, and use exactly what the caller says.",
            _FindBookingArguments,
            _find_booking,
            {
                "name": {"type": "string", "description": "The caller's full name."},
                "phone": {"type": "string", "description": "The caller's phone number."},
            },
            ["name", "phone"],
        ),
    ]


def refuse_after_emergency(session: CallSession, _arguments: Arguments) -> None:
    session.call.refuse_after_emergency()


def build_tool[Args: Arguments](
    session: CallSession,
    name: str,
    description: str,
    arguments_type: type[Args],
    run: Callable[[CallSession, BusinessContext, Args], Awaitable[dict[str, Any]]],
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
    *,
    before: Callable[[CallSession, Args], None] = refuse_after_emergency,
) -> llm.Tool:
    """Wrap a function so that it runs in one transaction and explains its errors.

    `before` runs without the database. Every tool refuses to work after an emergency unless
    it says otherwise, so a new tool cannot forget the rule.
    """

    async def tool(raw_arguments: dict[str, object]) -> dict[str, Any]:
        try:
            arguments = arguments_type.model_validate(raw_arguments)
        except ValidationError as error:
            problems = (
                f"{'.'.join(map(str, problem['loc']))}: {problem['msg']}"
                for problem in error.errors()
            )
            raise llm.ToolError(f"Wrong arguments. {'; '.join(problems)}") from None
        try:
            async with session.one_at_a_time:
                before(session, arguments)
                return await run_in_transaction(arguments)
        except ServiceError as error:
            raise llm.ToolError(f"{error}. {ADVICE.get(error.code, '')}".strip()) from error
        except llm.ToolError:
            raise
        except Exception as error:
            if not session.call.emergency:
                raise  # LiveKit logs it and tells the LLM only that something went wrong.
            # Even if the request cannot be saved, the caller must be told to get help.
            logger.exception("An emergency could not be saved")
            raise llm.ToolError(EMERGENCY_ADVICE) from error

    async def run_in_transaction(arguments: Args) -> dict[str, Any]:
        async with session.database.business_session(session.business_id) as transaction:
            context = await BusinessContext.load(transaction, session.business_id, session.clock())
            try:
                return await run(session, context, arguments)
            except SlotNotAvailable as error:
                raise llm.ToolError(_explain_lost_slot(context, error)) from error

    return function_tool(
        tool,
        raw_schema={
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties or {},
                "required": required or [],
                "additionalProperties": False,
            },
        },
    )


def _explain_lost_slot(context: BusinessContext, error: SlotNotAvailable) -> str:
    """Include the day's other times, so the LLM does not need another request to find them."""
    if error.day is None:
        return f"{error}. Use check_availability to find other times."
    return f"{error}. Offer the caller another time: {describe_day(context, error.day)}"


async def _get_services(
    session: CallSession, context: BusinessContext, arguments: _NoArguments
) -> dict[str, Any]:
    config = context.config
    return {
        "services": [
            {
                "service": service.key,
                "name": service.name,
                "minutes": service.duration_minutes,
                "price": say_price(service.price, config.business.currency),
                "provided_by": [
                    {"resource": resource.key, "name": resource.name}
                    for resource in config.resources
                    if service.key in resource.services
                ],
            }
            for service in config.services
        ]
    }


async def _check_availability(
    session: CallSession, context: BusinessContext, arguments: _AvailabilityArguments
) -> dict[str, Any]:
    last_day = arguments.last_day or arguments.first_day
    if (last_day - arguments.first_day).days >= MAX_DAYS_PER_SEARCH:
        raise InvalidDates(f"Search at most {MAX_DAYS_PER_SEARCH} days at a time")
    days = await check_availability(
        context,
        service_key=arguments.service,
        first_day=arguments.first_day,
        last_day=last_day,
        resource_key=arguments.resource,
        group_size=arguments.group_size,
    )
    step = context.config.policies.slot_interval_minutes
    return {
        "how_to_read": f"Start times are every {step} minutes in each range, including both ends",
        "days": [describe_day(context, day) for day in days],
    }


def describe_day(context: BusinessContext, day: DayAvailability) -> dict[str, Any]:
    described: dict[str, Any] = {"date": day.day.isoformat(), "day": say_date(day.day)}
    if day.reason:
        return described | {"no_times_because": NO_SLOTS[day.reason]}

    def by_resource(slot: Slot) -> tuple[str, str]:
        return slot.resource_key, slot.resource_name

    # Ranges, because listing every slot of a quiet week would take thousands of tokens.
    return described | {
        "free_start_times": [
            {"resource": key, "name": name, "from_to": list(_join_ranges(context, list(slots)))}
            for (key, name), slots in groupby(sorted(day.slots, key=by_resource), by_resource)
        ]
    }


def _join_ranges(context: BusinessContext, slots: list[Slot]) -> Iterator[str]:
    """Turn one resource's slots, in time order, into ranges such as "09:00 to 11:30"."""
    step = timedelta(minutes=context.config.policies.slot_interval_minutes)

    def describe(first: datetime, last: datetime) -> str:
        start, end = (f"{time.astimezone(context.timezone):%H:%M}" for time in (first, last))
        return start if first == last else f"{start} to {end}"

    first = last = slots[0].starts_at
    for slot in slots[1:]:
        if slot.starts_at - last != step:
            yield describe(first, last)
            first = slot.starts_at
        last = slot.starts_at
    yield describe(first, last)


async def _find_booking(
    session: CallSession, context: BusinessContext, arguments: _FindBookingArguments
) -> dict[str, Any]:
    identity = session.call.identity
    await verify_customer(context, identity, name=arguments.name, phone=arguments.phone)
    bookings = await find_bookings(context, session.call)
    return {
        "caller_verified": True,
        "upcoming_bookings": [
            {"booking_id": str(booking.booking_id)} | describe_booking(context, booking)
            for booking in bookings
        ],
    }


def describe_booking(
    context: BusinessContext, booking: ExistingBooking | BookingDetails
) -> dict[str, Any]:
    """A booking in words, with the business's own labels for its extra details."""
    labels = {item.key: item.label for item in context.config.booking_fields}
    return {
        "service": booking.service_name,
        "with": booking.resource_name,
        "starts": say_moment(booking.starts_at.astimezone(context.timezone)),
        "details": {labels.get(key, key): value for key, value in booking.fields.items()},
    }
