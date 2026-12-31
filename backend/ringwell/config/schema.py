"""The shape of a business config file, and the rules it must follow.

Nothing here may depend on a particular business or kind of business.
"""

import re
from collections.abc import Iterable, Iterator
from datetime import date, time
from decimal import Decimal
from itertools import pairwise
from typing import Annotated, Any, Literal, Self
from zoneinfo import available_timezones

import phonenumbers
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _parse_time(value: Any) -> Any:
    if isinstance(value, time):
        return value
    if isinstance(value, str) and re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", value):
        return time.fromisoformat(value)
    raise ValueError("Use a 24-hour time from 00:00 to 23:59, such as 09:00")


def _check_timezone(value: str) -> str:
    if value not in available_timezones():
        raise ValueError(f"'{value}' is not a known timezone. Use a name such as America/Chicago")
    return value


def _matches(pattern: str, hint: str) -> AfterValidator:
    """Check text against a pattern, but explain the rule in words."""

    def check(value: str) -> str:
        if not re.fullmatch(pattern, value):
            raise ValueError(f"'{value}' is not valid. {hint}")
        return value

    return AfterValidator(check)


def _check_region(value: str) -> str:
    if value not in phonenumbers.SUPPORTED_REGIONS:
        raise ValueError(f"'{value}' is not a known region. Use a two-letter code such as US")
    return value


def _find_duplicates(values: Iterable[Any]) -> list[Any]:
    seen: set[Any] = set()
    return [value for value in values if value in seen or seen.add(value)]


def _check_unique(values: list[str]) -> list[str]:
    if duplicates := _find_duplicates(values):
        raise ValueError(f"'{duplicates[0]}' is listed more than once")
    return values


ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Key = Annotated[
    str,
    StringConstraints(max_length=60),
    _matches(r"[a-z][a-z0-9_]*", "Use lowercase letters, numbers and underscores, letter first"),
]
Slug = Annotated[
    str,
    StringConstraints(max_length=60),
    _matches(r"[a-z0-9]+(-[a-z0-9]+)*", "Use lowercase letters, numbers and single hyphens"),
]
# Written back in the same format it is read, so a saved config can be loaded again.
ClockTime = Annotated[
    time,
    BeforeValidator(_parse_time),
    PlainSerializer(lambda value: value.strftime("%H:%M"), return_type=str, when_used="json"),
]


class ConfigModel(BaseModel):
    """Rejects unknown fields, so a typo is an error and not a silent default."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class BusinessInfo(ConfigModel):
    slug: Slug
    name: ShortText
    greeting: LongText
    tone: ShortText
    timezone: Annotated[str, AfterValidator(_check_timezone)]
    currency: Annotated[str, _matches(r"[A-Z]{3}", "Use a three-letter code such as USD")]
    phone_region: Annotated[str, AfterValidator(_check_region)]


class OpenPeriod(ConfigModel):
    """One stretch of opening time within a single day."""

    open: ClockTime
    close: ClockTime

    @model_validator(mode="after")
    def _opens_before_it_closes(self) -> Self:
        if self.open >= self.close:
            raise ValueError("The opening time must be before the closing time on the same day")
        return self

    @property
    def minutes(self) -> int:
        return (self.close.hour * 60 + self.close.minute) - (self.open.hour * 60 + self.open.minute)


def _check_periods(periods: list[OpenPeriod]) -> list[OpenPeriod]:
    ordered = sorted(periods, key=lambda period: period.open)
    for earlier, later in pairwise(ordered):
        if later.open <= earlier.close:
            raise ValueError("Opening periods overlap or touch. Merge them into one")
    return ordered


DayHours = Annotated[list[OpenPeriod], AfterValidator(_check_periods)]


class WeeklyHours(ConfigModel):
    """Opening periods for each day. A day that is left out is closed."""

    monday: DayHours = []
    tuesday: DayHours = []
    wednesday: DayHours = []
    thursday: DayHours = []
    friday: DayHours = []
    saturday: DayHours = []
    sunday: DayHours = []

    @model_validator(mode="after")
    def _is_open_sometimes(self) -> Self:
        if not any(periods for _, periods in self.days()):
            raise ValueError("At least one day must have opening hours")
        return self

    def days(self) -> Iterator[tuple[str, list[OpenPeriod]]]:
        for day in WEEKDAYS:
            yield day, getattr(self, day)


class Holiday(ConfigModel):
    date: date
    name: ShortText


class Price(ConfigModel):
    """'from' means the price starts at the amount. 'on_request' means a person must quote it."""

    type: Literal["fixed", "from", "free", "on_request"]
    amount: Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2)] | None = None

    @model_validator(mode="after")
    def _amount_matches_type(self) -> Self:
        needs_amount = self.type in ("fixed", "from")
        if needs_amount and self.amount is None:
            raise ValueError(f"A '{self.type}' price needs an amount")
        if not needs_amount and self.amount is not None:
            raise ValueError(f"A price of type '{self.type}' cannot have an amount")
        return self


class Service(ConfigModel):
    key: Key
    name: ShortText
    duration_minutes: Annotated[int, Field(ge=5, le=1440)]
    buffer_minutes: Annotated[int, Field(ge=0, le=240)] = 0
    price: Price


class Resource(ConfigModel):
    key: Key
    name: ShortText
    # Free text on purpose. A fixed list would need a code change for a new kind of business.
    type: ShortText
    capacity: Annotated[int, Field(ge=1, le=1000)] = 1
    # None means the resource follows the business hours. Write it as "inherit" in the file.
    hours: WeeklyHours | None = None
    services: Annotated[list[Key], Field(min_length=1), AfterValidator(_check_unique)]

    @field_validator("hours", mode="before")
    @classmethod
    def _read_inherit(cls, value: Any) -> Any:
        return None if value == "inherit" else value


class BookingField(ConfigModel):
    """An extra detail to collect, on top of the caller's name and phone number."""

    key: Key
    label: ShortText
    type: Literal["text", "integer", "boolean", "choice"]
    required: bool
    question: LongText
    options: Annotated[list[ShortText], AfterValidator(_check_unique)] | None = None
    max_length: Annotated[int, Field(ge=1, le=2000)] | None = None
    # The answer must fit within the resource's capacity, such as the number of people.
    matches_capacity: bool = False

    @model_validator(mode="after")
    def _settings_match_type(self) -> Self:
        if self.type == "choice" and len(self.options or []) < 2:
            raise ValueError("A 'choice' field needs at least two options")
        if self.type != "choice" and self.options is not None:
            raise ValueError("Only a 'choice' field can have options")
        if self.type != "text" and self.max_length is not None:
            raise ValueError("Only a 'text' field can have max_length")
        if self.matches_capacity and not (self.type == "integer" and self.required):
            raise ValueError("A field with matches_capacity must be a required 'integer' field")
        return self


class Policies(ConfigModel):
    minimum_notice_minutes: Annotated[int, Field(ge=0)]
    cancellation_window_hours: Annotated[int, Field(ge=0)]
    # What to do when a caller wants a change inside the cancellation window.
    late_change: Literal["handoff", "allow"] = "handoff"
    max_days_ahead: Annotated[int, Field(ge=1, le=730)]
    slot_interval_minutes: Literal[5, 10, 15, 20, 30, 60] = 15

    @model_validator(mode="after")
    def _some_time_is_bookable(self) -> Self:
        if self.minimum_notice_minutes >= self.max_days_ahead * 24 * 60:
            raise ValueError("minimum_notice_minutes must be shorter than max_days_ahead")
        return self


class Faq(ConfigModel):
    question: LongText
    answer: LongText


class BusinessConfig(ConfigModel):
    """One complete business config file."""

    schema_version: Literal[1]
    business: BusinessInfo
    hours: WeeklyHours
    holidays: list[Holiday] = []
    services: Annotated[list[Service], Field(min_length=1)]
    resources: Annotated[list[Resource], Field(min_length=1)]
    booking_fields: list[BookingField] = []
    policies: Policies
    faqs: list[Faq] = []
    handoff_rules: list[LongText] = []
    forbidden_topics: list[LongText] = []

    @model_validator(mode="after")
    def _sections_agree(self) -> Self:
        problems = [
            *self._duplicate_problems(),
            *self._resource_problems(),
            *self._service_problems(),
        ]
        if problems:
            # The loader reads "problems" to show each one with its own location.
            raise PydanticCustomError(
                "config_sections_disagree",
                "{summary}",
                {"summary": "; ".join(f"{p}: {m}" for p, m in problems), "problems": problems},
            )
        return self

    def _duplicate_problems(self) -> Iterator[tuple[str, str]]:
        lists = {
            "services": [service.key for service in self.services],
            "resources": [resource.key for resource in self.resources],
            "booking_fields": [field.key for field in self.booking_fields],
            "holidays": [holiday.date.isoformat() for holiday in self.holidays],
        }
        for section, values in lists.items():
            for duplicate in _find_duplicates(values):
                yield section, f"'{duplicate}' is used more than once"
        if sum(field.matches_capacity for field in self.booking_fields) > 1:
            yield "booking_fields", "Only one field can use matches_capacity"

    def _resource_problems(self) -> Iterator[tuple[str, str]]:
        known_services = {service.key for service in self.services}
        business_days = dict(self.hours.days())
        for index, resource in enumerate(self.resources):
            for service in resource.services:
                if service not in known_services:
                    yield f"resources[{index}].services", f"There is no service called '{service}'"
            for day, periods in resource.hours.days() if resource.hours else ():
                for period in periods:
                    if not any(
                        opening.open <= period.open and period.close <= opening.close
                        for opening in business_days[day]
                    ):
                        yield (
                            f"resources[{index}].hours.{day}",
                            f"{period.open:%H:%M} to {period.close:%H:%M} is outside "
                            + "the business opening hours",
                        )

    def _service_problems(self) -> Iterator[tuple[str, str]]:
        for index, service in enumerate(self.services):
            offered_by = [r for r in self.resources if service.key in r.services]
            if not offered_by:
                yield f"services[{index}]", f"No resource offers '{service.key}'"
                continue
            longest = max(
                period.minutes
                for resource in offered_by
                for _, periods in (resource.hours or self.hours).days()
                for period in periods
            )
            if service.duration_minutes > longest:
                yield (
                    f"services[{index}].duration_minutes",
                    f"{service.duration_minutes} minutes does not fit in any opening period "
                    + f"of a resource that offers it. The longest is {longest} minutes",
                )
