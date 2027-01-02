"""Writes the sentences that a caller must agree to before anything changes.

Code writes these, and the agent says them word for word. An LLM asked to read details back
leaves some out, and the caller then agrees to something they never heard.
"""

from typing import Any

from ringwell.agent.wording import say_moment, say_phone, say_price
from ringwell.services.booking_changes import BookingMove, ExistingBooking
from ringwell.services.bookings import BookingDetails
from ringwell.services.context import BusinessContext

QUESTION = "Is that all correct?"


def has_every_detail(spoken: str, read_back: str) -> bool:
    """Whether the caller heard all the details, even if they answered during the question."""
    return _letters(read_back.removesuffix(QUESTION)) in _letters(spoken)


def _letters(text: str) -> str:
    # Spaces and punctuation can differ when LiveKit works out which words were spoken.
    return "".join(character for character in text.casefold() if character.isalnum())


def read_back_booking(context: BusinessContext, details: BookingDetails) -> str:
    return _join(
        f"Here is the booking: {details.service_name} on {_when(context, details)}",
        *_describe(context, details),
    )


def read_back_move(context: BusinessContext, move: BookingMove) -> str:
    return _join(
        f"Here is the change: {move.before.service_name} moves from "
        f"{_when(context, move.before)} to {_when(context, move.after)}",
        *_describe(context, move.after, resource_before=move.before.resource_name),
    )


def read_back_cancellation(context: BusinessContext, booking: ExistingBooking) -> str:
    return _join(
        f"This will cancel: {booking.service_name} on {_when(context, booking)}",
        *_describe(context, booking),
    )


def _join(*parts: str) -> str:
    # A caller's own words may already end with a full stop.
    return " ".join([*(f"{part.rstrip(' .')}." for part in parts), QUESTION])


def _when(context: BusinessContext, booking: BookingDetails | ExistingBooking) -> str:
    return say_moment(booking.starts_at.astimezone(context.timezone))


def _describe(
    context: BusinessContext,
    booking: BookingDetails | ExistingBooking,
    resource_before: str | None = None,
) -> list[str]:
    """Everything except the service and time, using the business's own words."""
    config = context.config
    # Such as "Staff" or "Table". A resource removed from the config has no type any more.
    types = {item.name: item.type.capitalize() for item in config.resources}
    resource = f"{types.get(booking.resource_name, 'With')}: {booking.resource_name}"
    if resource_before not in (None, booking.resource_name):
        resource += f", instead of {resource_before}"

    parts = [resource, f"Name: {booking.customer_name}"]
    if isinstance(booking, BookingDetails):
        parts.append(f"Phone: {say_phone(booking.phone)}")
        parts.append(f"Price: {say_price(booking.price, config.business.currency)}")
    # The config sets the order, because PostgreSQL does not keep it. Details that have since
    # been removed from the config come last.
    labels = {item.key: item.label for item in config.booking_fields}
    keys = [key for key in labels if key in booking.fields]
    keys += sorted(booking.fields.keys() - labels.keys())
    parts += [f"{labels.get(key, key)}: {_say(booking.fields[key])}" for key in keys]
    return parts


def _say(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)
