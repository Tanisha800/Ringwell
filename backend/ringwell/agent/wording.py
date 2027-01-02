"""Writes dates, times and prices in words the agent can read out."""

from datetime import date, datetime, time
from decimal import Decimal

import phonenumbers

from ringwell.config.schema import Price

# It does not say that nothing happened, because a booking may have been saved just before the
# reply failed. Repeating a "yes" is safe, because the same confirmation never books twice.
APOLOGY = "Sorry, I had a problem just then. Could you say that again?"
GOODBYE = "Sorry, I'm having technical problems and have to stop here. Please try again later."
TIME_IS_UP = "Sorry, this call has reached its time limit, so I have to stop here. Goodbye."

# LiveKit closes a conversation after more failures than this, without telling the caller.
MAX_FAILURES_IN_A_ROW = 3


def say_date(day: date) -> str:
    return f"{day:%A}, {day:%B} {day.day}, {day.year}"


def say_time(value: time) -> str:
    return f"{value.hour % 12 or 12}:{value:%M %p}"


def say_moment(local: datetime) -> str:
    return f"{say_date(local.date())} at {say_time(local.time())}"


def say_minutes(minutes: int) -> str:
    amount, unit = (minutes // 60, "hour") if minutes % 60 == 0 else (minutes, "minute")
    return f"{amount} {unit}{'' if amount == 1 else 's'}"


def say_amount(amount: Decimal, currency: str) -> str:
    number = f"{amount:,.0f}" if amount == amount.to_integral_value() else f"{amount:,.2f}"
    return f"${number}" if currency == "USD" else f"{number} {currency}"


def say_price(price: Price, currency: str) -> str:
    match price.type:
        case "fixed":
            return say_amount(price.amount, currency)
        case "from":
            return f"starts at {say_amount(price.amount, currency)}"
        case "free":
            return "free"
        case "on_request":
            return "no set price, a person must quote it"


def say_phone(phone: str) -> str:
    """Write a saved number, such as +13125550123, the way people do in its country."""
    return phonenumbers.format_number(
        phonenumbers.parse(phone), phonenumbers.PhoneNumberFormat.NATIONAL
    )
