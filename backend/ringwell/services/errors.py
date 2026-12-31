"""Problems a caller can fix or be told about."""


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
