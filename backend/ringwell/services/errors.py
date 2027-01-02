"""Problems a caller can fix or be told about."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ringwell.services.availability import DayAvailability


class ServiceError(Exception):
    """A request that cannot be carried out. The message is safe to show to a caller.

    The code never changes, so other code can rely on it.
    """

    code = "service_error"


class BusinessNotFound(ServiceError):
    code = "business_not_found"


class ServiceNotFound(ServiceError):
    code = "service_not_found"


class ResourceNotFound(ServiceError):
    code = "resource_not_found"


class ServiceNotOffered(ServiceError):
    code = "service_not_offered"


class InvalidGroupSize(ServiceError):
    code = "invalid_group_size"


class InvalidDates(ServiceError):
    code = "invalid_dates"


class InvalidName(ServiceError):
    code = "invalid_name"


class InvalidPhone(ServiceError):
    code = "invalid_phone"


class IdentityNotVerified(ServiceError):
    code = "identity_not_verified"


class TooManyIdentityAttempts(ServiceError):
    """No more tries on this call. Offer a human instead."""

    code = "too_many_identity_attempts"


class InvalidBookingFields(ServiceError):
    """Problems with the extra details, by field key."""

    code = "invalid_booking_fields"

    def __init__(self, problems: dict[str, str]) -> None:
        self.problems = problems
        super().__init__("; ".join(f"{key}: {problem}" for key, problem in problems.items()))


class SlotNotAvailable(ServiceError):
    """The time cannot be booked. The day's other slots are included when known."""

    code = "slot_not_available"

    def __init__(self, day: DayAvailability | None = None) -> None:
        self.day = day
        super().__init__("That time is not available")


class PendingActionNotFound(ServiceError):
    code = "nothing_to_confirm"


class ConfirmationExpired(ServiceError):
    code = "confirmation_expired"


class CallerHasNotReplied(ServiceError):
    code = "caller_has_not_replied"


class DetailsChanged(ServiceError):
    code = "details_changed"


class BookingNotFound(ServiceError):
    code = "booking_not_found"


class ChangeTooLate(ServiceError):
    """The business does not allow this change now. Offer a human instead."""

    code = "change_too_late"


class NothingToChange(ServiceError):
    code = "nothing_to_change"


class EmergencyReported(ServiceError):
    """Booking has stopped for the rest of the call."""

    code = "emergency_reported"


class TooManyCalls(ServiceError):
    """A limit on voice calls was reached. Another call may be possible after the wait."""

    code = "too_many_calls"

    def __init__(self, message: str, retry_after_seconds: int) -> None:
        self.retry_after_seconds = retry_after_seconds
        super().__init__(message)
