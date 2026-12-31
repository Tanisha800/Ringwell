"""Checks that callers are matched correctly and strangers learn nothing."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from factories import CONFIG
from ringwell.db.models import Customer
from ringwell.db.session import Database
from ringwell.services.context import BusinessContext
from ringwell.services.customers import (
    CallerIdentity,
    get_or_create_customer,
    names_match,
    normalize_phone,
    verify_customer,
)
from ringwell.services.errors import (
    IdentityNotVerified,
    InvalidName,
    InvalidPhone,
    TooManyIdentityAttempts,
)

NOW = datetime(2027, 2, 26, 14, tzinfo=UTC)
ADA = {"name": "Ada Example", "phone": "(312) 555-0123"}

type Save = Callable[..., uuid.UUID]


@pytest.fixture
def business_id(save_config: Save) -> uuid.UUID:
    return save_config(CONFIG)


@pytest.fixture
async def context(database: Database, business_id: uuid.UUID) -> AsyncIterator[BusinessContext]:
    async with database.business_session(business_id) as session:
        yield await BusinessContext.load(session, business_id, NOW)


@pytest.mark.parametrize(
    ("spoken", "saved"),
    [
        ("(312) 555-0123", "+13125550123"),
        ("312 555 0123", "+13125550123"),
        ("+1 312 555 0123", "+13125550123"),
        ("555 555 0123", "+15555550123"),
        ("+44 20 7946 0123", "+442079460123"),
    ],
)
def test_phone_numbers_are_saved_in_one_format(spoken: str, saved: str):
    assert normalize_phone(spoken, "US") == saved


def test_phone_region_comes_from_the_business():
    assert normalize_phone("020 7946 0123", "GB") == "+442079460123"


@pytest.mark.parametrize(
    "phone", ["", "none", "555-0123", "312 555 01", "312 555 0123 4567", "+999 123456789"]
)
def test_incomplete_phone_numbers_are_refused(phone: str):
    with pytest.raises(InvalidPhone):
        normalize_phone(phone, "US")


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("Ada Example", "ada  EXAMPLE", True),
        ("Mary-Ann O'Neil", "maryann oneil", True),
        ("José Núñez", "Jose Nunez", True),
        ("李 小龙", "李小龙", True),
        ("Jon Smith", "John Smith", False),
        ("Ada Example", "Ada", False),
        ("Ada Example", "Example Ada", False),
    ],
)
def test_names_ignore_formatting_but_not_spelling(first: str, second: str, same: bool):
    assert names_match(first, second) is same


async def test_new_caller_is_saved_and_verified(context: BusinessContext):
    identity = CallerIdentity()

    customer = await get_or_create_customer(
        context, identity, name="  Ada   Example ", phone=ADA["phone"]
    )

    assert (customer.name, customer.phone) == ("Ada Example", "+13125550123")
    assert identity.require_verified() == customer.id


async def test_returning_caller_is_the_same_customer(context: BusinessContext):
    first = await get_or_create_customer(context, CallerIdentity(), **ADA)
    again = await get_or_create_customer(
        context, CallerIdentity(), name="ada example", phone="+13125550123"
    )

    assert again.id == first.id
    assert again.name == "Ada Example"


async def test_booking_under_another_name_is_refused_and_changes_nothing(
    context: BusinessContext,
):
    customer = await get_or_create_customer(context, CallerIdentity(), **ADA)
    stranger = CallerIdentity()

    with pytest.raises(IdentityNotVerified):
        await get_or_create_customer(context, stranger, name="Eve Other", phone=ADA["phone"])

    await context.session.refresh(customer)
    assert customer.name == "Ada Example"
    with pytest.raises(IdentityNotVerified):
        stranger.require_verified()


async def test_correct_details_verify_the_caller(context: BusinessContext):
    customer = await get_or_create_customer(context, CallerIdentity(), **ADA)
    identity = CallerIdentity()

    assert await verify_customer(context, identity, **ADA) is customer
    assert identity.customer_id == customer.id


async def test_wrong_name_and_unknown_phone_look_the_same(context: BusinessContext):
    await get_or_create_customer(context, CallerIdentity(), **ADA)

    messages = set()
    for name, phone in [("Eve Other", ADA["phone"]), (ADA["name"], "312 555 0199")]:
        with pytest.raises(IdentityNotVerified) as caught:
            await verify_customer(context, CallerIdentity(), name=name, phone=phone)
        messages.add(str(caught.value))

    assert len(messages) == 1
    assert "Ada" not in messages.pop()


async def test_looking_someone_up_never_saves_them(context: BusinessContext):
    with pytest.raises(IdentityNotVerified):
        await verify_customer(context, CallerIdentity(), **ADA)

    assert await context.session.scalar(select(func.count()).select_from(Customer)) == 0


async def test_three_failures_end_the_attempts(context: BusinessContext):
    await get_or_create_customer(context, CallerIdentity(), **ADA)
    identity = CallerIdentity()

    # Both ways in share one count, so switching between them gives no extra tries.
    for attempt in (verify_customer, get_or_create_customer, verify_customer):
        with pytest.raises(IdentityNotVerified):
            await attempt(context, identity, name="Eve Other", phone=ADA["phone"])

    for attempt in (verify_customer, get_or_create_customer):
        with pytest.raises(TooManyIdentityAttempts):
            await attempt(context, identity, **ADA)


async def test_failed_attempt_removes_earlier_verification(context: BusinessContext):
    identity = CallerIdentity()
    await get_or_create_customer(context, identity, **ADA)

    with pytest.raises(IdentityNotVerified):
        await verify_customer(context, identity, name="Eve Other", phone=ADA["phone"])

    assert identity.customer_id is None


async def test_unclear_details_do_not_use_up_an_attempt(context: BusinessContext):
    identity = CallerIdentity()

    with pytest.raises(InvalidPhone):
        await verify_customer(context, identity, name=ADA["name"], phone="555-0123")
    for name in ("", "  ", "123", "A" * 121):
        with pytest.raises(InvalidName):
            await get_or_create_customer(context, identity, name=name, phone=ADA["phone"])

    assert identity.failed_attempts == 0


async def test_customers_of_one_business_are_unknown_to_another(
    database: Database, save_config: Save
):
    other = CONFIG | {"business": CONFIG["business"] | {"slug": "other"}}
    first_id = save_config(CONFIG, other)
    second_id = save_config(other, CONFIG)
    async with database.business_session(first_id) as session:
        context = await BusinessContext.load(session, first_id, NOW)
        await get_or_create_customer(context, CallerIdentity(), **ADA)

    async with database.business_session(second_id) as session:
        context = await BusinessContext.load(session, second_id, NOW)
        with pytest.raises(IdentityNotVerified):
            await verify_customer(context, CallerIdentity(), **ADA)
        # The same number under another name is fine here, because it is a new customer.
        await get_or_create_customer(
            context, CallerIdentity(), name="Eve Other", phone=ADA["phone"]
        )


async def test_two_first_calls_at_once_save_one_customer(
    database: Database, business_id: uuid.UUID
):
    async def call() -> uuid.UUID:
        async with database.business_session(business_id) as session:
            context = await BusinessContext.load(session, business_id, NOW)
            return (await get_or_create_customer(context, CallerIdentity(), **ADA)).id

    ids = await asyncio.gather(*(call() for _ in range(10)))

    assert len(set(ids)) == 1
