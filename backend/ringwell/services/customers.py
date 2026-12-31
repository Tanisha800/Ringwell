"""Matches callers to customers and checks who they are.

A name and phone number are weak proof of identity. These checks stop mistakes and
casual snooping, not someone who already knows both.
"""

import unicodedata
import uuid
from dataclasses import dataclass

import phonenumbers
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from ringwell.db.models import Customer
from ringwell.services.context import BusinessContext
from ringwell.services.errors import (
    IdentityNotVerified,
    InvalidName,
    InvalidPhone,
    TooManyIdentityAttempts,
)

MAX_FAILED_ATTEMPTS = 3
MAX_NAME_LENGTH = 120


@dataclass
class CallerIdentity:
    """Who the caller has shown they are. Keep one for each call, on the server.

    Failed attempts are counted here, not in the database, so undoing a transaction
    cannot reset the count.
    """

    customer_id: uuid.UUID | None = None
    failed_attempts: int = 0

    def require_verified(self) -> uuid.UUID:
        """Return the verified customer. Call this before showing or changing a booking."""
        if self.customer_id is None:
            raise IdentityNotVerified("Your name and phone number are needed first")
        return self.customer_id

    def _check_attempts_left(self) -> None:
        if self.failed_attempts >= MAX_FAILED_ATTEMPTS:
            raise TooManyIdentityAttempts("The details did not match too many times")

    def _fail(self) -> IdentityNotVerified:
        self.customer_id = None
        self.failed_attempts += 1
        # The same message whether the phone number is unknown or the name is wrong, so a
        # lookup does not reveal which numbers are saved. A new booking still can, because
        # an unknown number is accepted and a saved one with another name is refused.
        return IdentityNotVerified("Those details could not be matched")


async def verify_customer(
    context: BusinessContext, identity: CallerIdentity, *, name: str, phone: str
) -> Customer:
    """Find an existing customer by name and phone number. Both must match."""
    identity._check_attempts_left()
    clean_name(name)
    customer = await _find_by_phone(context, normalize_phone(phone, _region(context)))
    if customer is None or not names_match(customer.name, name):
        raise identity._fail()
    identity.customer_id = customer.id
    return customer


async def check_new_booking_identity(
    context: BusinessContext, identity: CallerIdentity, *, name: str, phone: str
) -> tuple[str, str]:
    """Check the details for a new booking without saving anything.

    Returns the name and phone number to use. Refuses a number that is already saved
    under a different name.
    """
    identity._check_attempts_left()
    name = clean_name(name)
    phone = normalize_phone(phone, _region(context))
    customer = await _find_by_phone(context, phone)
    if customer is None:
        return name, phone
    if not names_match(customer.name, name):
        raise identity._fail()
    identity.customer_id = customer.id
    return customer.name, phone


async def get_or_create_customer(
    context: BusinessContext, identity: CallerIdentity, *, name: str, phone: str
) -> Customer:
    """Find the customer for a new booking, or save a new one.

    A number already saved under a different name is refused. Accepting it would let a
    caller act as someone else, and changing the name would overwrite their details.
    """
    identity._check_attempts_left()
    name = clean_name(name)
    phone = normalize_phone(phone, _region(context))

    # Does nothing if the number is already saved, even by another call at this moment.
    await context.session.execute(
        insert(Customer)
        .values(business_id=context.business_id, name=name, phone=phone)
        .on_conflict_do_nothing(index_elements=["business_id", "phone"])
    )
    customer = await _find_by_phone(context, phone)
    if customer is None or not names_match(customer.name, name):
        raise identity._fail()
    identity.customer_id = customer.id
    return customer


def normalize_phone(phone: str, region: str) -> str:
    """Return the number in international format, such as +15555550123.

    Checks that the length is possible, not that the number is in use, because the demo
    uses fictional numbers.
    """
    try:
        number = phonenumbers.parse(phone, region)
    except phonenumbers.NumberParseException as error:
        raise InvalidPhone("That does not look like a phone number") from error
    # Also refuses a number without its area code, which is_possible_number() accepts.
    reason = phonenumbers.is_possible_number_with_reason(number)
    if reason != phonenumbers.ValidationResult.IS_POSSIBLE:
        raise InvalidPhone("That phone number has the wrong number of digits")
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def clean_name(name: str) -> str:
    """Tidy the spacing, and refuse text that cannot be a name."""
    cleaned = " ".join(name.split())
    if not any(character.isalpha() for character in cleaned) or len(cleaned) > MAX_NAME_LENGTH:
        raise InvalidName("A full name is needed")
    return cleaned


def names_match(first: str, second: str) -> bool:
    """Compare names, ignoring capitals, accents, spaces and punctuation.

    Speech-to-text varies in these, so "Mary-Ann O'Neil" matches "maryann oneil". It does
    not guess at similar names: "Jon" and "John" are different.
    """
    return _letters(first) == _letters(second)


def _letters(name: str) -> str:
    # NFKD splits an accented letter into the letter and its accent.
    decomposed = unicodedata.normalize("NFKD", name.casefold())
    return "".join(character for character in decomposed if character.isalnum())


async def _find_by_phone(context: BusinessContext, phone: str) -> Customer | None:
    return await context.session.scalar(
        select(Customer).where(Customer.business_id == context.business_id, Customer.phone == phone)
    )


def _region(context: BusinessContext) -> str:
    return context.config.business.phone_region
