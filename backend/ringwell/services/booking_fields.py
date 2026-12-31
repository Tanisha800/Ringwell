"""Checks a caller's answers against the business's own booking_fields."""

from typing import Any

from ringwell.config.schema import BookingField, BusinessConfig
from ringwell.services.errors import InvalidBookingFields


def check_booking_fields(config: BusinessConfig, answers: dict[str, Any]) -> dict[str, Any]:
    """Return the cleaned answers, or raise an error that lists every problem."""
    fields = {field.key: field for field in config.booking_fields}
    problems = {key: "This detail is not collected" for key in answers.keys() - fields.keys()}
    cleaned: dict[str, Any] = {}

    for key, field in fields.items():
        answer = answers.get(key)
        if isinstance(answer, str):
            answer = answer.strip()
        if answer is None or answer == "":
            if field.required:
                problems[key] = f"Still needed. Ask: {field.question}"
            continue
        try:
            cleaned[key] = _read_answer(field, answer)
        except ValueError as error:
            problems[key] = str(error)

    if problems:
        raise InvalidBookingFields(problems)
    return cleaned


def get_group_size(config: BusinessConfig, answers: dict[str, Any]) -> int | None:
    """The answer that must fit the resource's capacity, if this business has one."""
    return next((answers.get(f.key) for f in config.booking_fields if f.matches_capacity), None)


def _read_answer(field: BookingField, answer: Any) -> Any:
    match field.type:
        case "text":
            if not isinstance(answer, str):
                raise ValueError("Must be text")
            if field.max_length and len(answer) > field.max_length:
                raise ValueError(f"Must be {field.max_length} characters or fewer")
            return answer
        case "integer":
            if isinstance(answer, str) and answer.isascii() and answer.isdigit():
                answer = int(answer)
            # Python counts True as a number, so it is refused by name.
            if not isinstance(answer, int) or isinstance(answer, bool) or answer < 0:
                raise ValueError("Must be a whole number")
            return answer
        case "boolean":
            if not isinstance(answer, bool):
                raise ValueError("Must be true or false")
            return answer
        case "choice":
            options = {option.casefold(): option for option in field.options or []}
            if not isinstance(answer, str) or answer.casefold() not in options:
                raise ValueError(f"Must be one of: {', '.join(options.values())}")
            return options[answer.casefold()]
