"""Checks that a booking needs the caller's agreement and is made exactly once."""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from factories import CONFIG, add, make_customer
from ringwell.config import BusinessConfig
from ringwell.db.models import Booking, Business, Customer, Resource, Service
from ringwell.db.session import Database
from ringwell.db.sync import sync_configs
from ringwell.services.booking_fields import check_booking_fields
from ringwell.services.bookings import (
    BookingRequest,
    ConfirmedBooking,
    PreparedBooking,
    confirm_booking,
    prepare_booking,
)
from ringwell.services.call import CallState
from ringwell.services.context import BusinessContext
from ringwell.services.errors import (
    CallerHasNotReplied,
    ConfirmationExpired,
    DetailsChanged,
    IdentityNotVerified,
    InvalidBookingFields,
    PendingActionNotFound,
    ServiceNotFound,
    SlotNotAvailable,
)

CHICAGO = ZoneInfo("America/Chicago")
NOW = datetime(2027, 2, 26, 8, tzinfo=CHICAGO)
MONDAY_10 = datetime(2027, 3, 1, 10)

FIELDS: list[dict[str, Any]] = [
    {
        "key": "size",
        "label": "Group size",
        "type": "integer",
        "required": True,
        "question": "How many people?",
        "matches_capacity": True,
    },
    {
        "key": "note",
        "label": "Note",
        "type": "text",
        "required": False,
        "question": "Any notes?",
        "max_length": 10,
    },
    {
        "key": "first_time",
        "label": "First time",
        "type": "boolean",
        "required": False,
        "question": "Is it your first time?",
    },
    {
        "key": "room",
        "label": "Room",
        "type": "choice",
        "required": False,
        "options": ["Quiet", "Lively"],
        "question": "Which room?",
    },
]


def request(**changes: Any) -> BookingRequest:
    values = {
        "service_key": "hour",
        "starts_at": MONDAY_10,
        "name": "Ada Example",
        "phone": "312 555 0123",
    }
    return BookingRequest(**(values | changes))


class Desk:
    """Runs each step in its own transaction, as separate tool calls will."""

    def __init__(self, database: Database, business_id: uuid.UUID, engine: Engine) -> None:
        self.database = database
        self.business_id = business_id
        self.engine = engine
        self.now = NOW

    async def run[T](self, step: Callable[[BusinessContext], Awaitable[T]]) -> T:
        async with self.database.business_session(self.business_id) as session:
            return await step(await BusinessContext.load(session, self.business_id, self.now))

    async def prepare(self, call: CallState, **changes: Any) -> PreparedBooking:
        return await self.run(lambda context: prepare_booking(context, call, request(**changes)))

    async def confirm(self, call: CallState, pending_id: uuid.UUID) -> ConfirmedBooking:
        return await self.run(lambda context: confirm_booking(context, call, pending_id))

    async def book(self, call: CallState, **changes: Any) -> ConfirmedBooking:
        prepared = await self.prepare(call, **changes)
        call.caller_spoke()
        return await self.confirm(call, prepared.pending_id)

    def saved[Row: (Booking, Customer)](self, model: type[Row]) -> list[Row]:
        with Session(self.engine) as session:
            return list(session.scalars(select(model).order_by(model.id)))


@pytest.fixture
def desk(database: Database, save_config: Callable[..., uuid.UUID], owner_engine: Engine) -> Desk:
    return Desk(database, save_config(CONFIG), owner_engine)


@pytest.fixture
def call() -> CallState:
    return CallState(caller_turns=1)


async def test_preparing_books_and_saves_nothing(desk: Desk, call: CallState):
    prepared = await desk.prepare(call)

    assert prepared.details.model_dump(mode="json") == {
        "service_key": "hour",
        "service_name": "Hour",
        "resource_key": "ann",
        "resource_name": "Ann",
        "starts_at": "2027-03-01T16:00:00Z",
        "ends_at": "2027-03-01T17:00:00Z",
        "price": {"type": "free", "amount": None},
        "customer_name": "Ada Example",
        "phone": "+13125550123",
        "fields": {},
    }
    assert desk.saved(Booking) == []
    assert desk.saved(Customer) == []


async def test_confirming_saves_the_booking(desk: Desk, call: CallState):
    confirmed = await desk.book(call, service_key="buffered")

    [booking] = desk.saved(Booking)
    [customer] = desk.saved(Customer)
    assert booking.id == confirmed.booking_id
    assert booking.customer_id == customer.id == call.identity.customer_id
    assert booking.status == "confirmed"
    assert booking.starts_at == datetime(2027, 3, 1, 16, tzinfo=UTC)
    assert booking.ends_at - booking.starts_at == timedelta(minutes=60)
    assert booking.blocked_until - booking.ends_at == timedelta(minutes=30)


async def test_caller_must_speak_before_confirming(desk: Desk, call: CallState):
    prepared = await desk.prepare(call)

    with pytest.raises(CallerHasNotReplied):
        await desk.confirm(call, prepared.pending_id)
    assert desk.saved(Booking) == []

    call.caller_spoke()
    await desk.confirm(call, prepared.pending_id)
    assert len(desk.saved(Booking)) == 1


async def test_repeating_the_confirmation_returns_the_same_booking(desk: Desk, call: CallState):
    prepared = await desk.prepare(call)
    call.caller_spoke()

    first = await desk.confirm(call, prepared.pending_id)
    desk.now += timedelta(hours=1)
    again = await desk.confirm(call, prepared.pending_id)

    assert again == first
    assert len(desk.saved(Booking)) == 1


async def test_confirmations_at_the_same_moment_make_one_booking(desk: Desk, call: CallState):
    prepared = await desk.prepare(call)
    call.caller_spoke()

    results = await asyncio.gather(*(desk.confirm(call, prepared.pending_id) for _ in range(10)))

    assert len({result.booking_id for result in results}) == 1
    assert len(desk.saved(Booking)) == 1


async def test_changing_their_mind_cancels_the_earlier_version(desk: Desk, call: CallState):
    old = await desk.prepare(call)
    call.caller_spoke()
    new = await desk.prepare(call, starts_at=datetime(2027, 3, 1, 14))
    call.caller_spoke()

    with pytest.raises(ConfirmationExpired):
        await desk.confirm(call, old.pending_id)
    await desk.confirm(call, new.pending_id)

    [booking] = desk.saved(Booking)
    assert booking.starts_at == datetime(2027, 3, 1, 20, tzinfo=UTC)


async def test_confirmation_expires(desk: Desk, call: CallState):
    prepared = await desk.prepare(call)
    call.caller_spoke()
    desk.now += timedelta(minutes=10)

    with pytest.raises(ConfirmationExpired):
        await desk.confirm(call, prepared.pending_id)
    assert desk.saved(Booking) == []


async def test_another_call_cannot_confirm_it(desk: Desk, call: CallState):
    prepared = await desk.prepare(call)

    for pending_id, other in [
        (prepared.pending_id, CallState(caller_turns=5)),
        (uuid.uuid4(), call),
    ]:
        with pytest.raises(PendingActionNotFound):
            await desk.confirm(other, pending_id)


async def test_slot_taken_after_the_read_back_is_refused_with_other_times(
    desk: Desk, call: CallState
):
    prepared = await desk.prepare(call)
    await desk.book(CallState(), name="Eve Other", phone="312 555 0199")
    call.caller_spoke()

    with pytest.raises(SlotNotAvailable) as caught:
        await desk.confirm(call, prepared.pending_id)

    # Ann was read back, so Bob is not swapped in, even though he is free at 10:00.
    assert caught.value.day is not None
    assert {slot.resource_key for slot in caught.value.day.slots} == {"ann"}
    assert len(desk.saved(Booking)) == 1
    assert [customer.name for customer in desk.saved(Customer)] == ["Eve Other"]


async def test_database_refusal_at_the_last_moment_is_explained(
    desk: Desk, call: CallState, owner_engine: Engine
):
    """Another program books the slot without taking turns. Only the constraint can stop it."""
    prepared = await desk.prepare(call)
    call.caller_spoke()

    with Session(owner_engine) as session:
        business = session.scalars(select(Business)).one()
        resource = session.scalars(select(Resource).where(Resource.key == "ann")).one()
        service = session.scalars(select(Service).where(Service.key == "hour")).one()
        add(
            session,
            Booking(
                business_id=business.id,
                customer_id=make_customer(session, business).id,
                service_id=service.id,
                resource_id=resource.id,
                starts_at=prepared.details.starts_at,
                ends_at=prepared.details.ends_at,
                blocked_until=prepared.details.ends_at,
                idempotency_key=uuid.uuid4(),
            ),
        )
        # The search cannot see this unsaved row, so confirming reaches the insert and waits.
        confirming = asyncio.create_task(desk.confirm(call, prepared.pending_id))
        await asyncio.sleep(0.3)
        assert not confirming.done()
        session.commit()

    with pytest.raises(SlotNotAvailable):
        await confirming
    assert len(desk.saved(Booking)) == 1


async def test_any_free_resource_is_used_when_none_is_requested(desk: Desk):
    first = await desk.book(CallState())
    second = await desk.book(CallState(), name="Eve Other", phone="312 555 0199")

    assert (first.details.resource_key, second.details.resource_key) == ("ann", "bob")
    with pytest.raises(SlotNotAvailable):
        await desk.prepare(CallState())


async def test_price_change_after_the_read_back_needs_a_new_yes(
    desk: Desk, call: CallState, owner_engine: Engine
):
    prepared = await desk.prepare(call)
    call.caller_spoke()
    dearer = CONFIG["services"][0] | {"price": {"type": "fixed", "amount": "20"}}
    changed = CONFIG | {"services": [dearer, *CONFIG["services"][1:]]}
    with Session(owner_engine) as session, session.begin():
        sync_configs(session, [BusinessConfig.model_validate(changed)])

    with pytest.raises(DetailsChanged):
        await desk.confirm(call, prepared.pending_id)
    assert desk.saved(Booking) == []


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"starts_at": datetime(2027, 3, 1, 10, 5)}, SlotNotAvailable),
        ({"starts_at": datetime(2027, 3, 1, 12)}, SlotNotAvailable),
        ({"starts_at": datetime(2027, 3, 3, 10)}, SlotNotAvailable),
        ({"service_key": "unknown"}, ServiceNotFound),
        ({"fields": {"colour": "blue"}}, InvalidBookingFields),
    ],
    ids=["between slots", "lunch break", "closed day", "unknown service", "unknown field"],
)
async def test_impossible_bookings_cannot_be_prepared(
    desk: Desk, call: CallState, changes: dict[str, Any], error: type[Exception]
):
    with pytest.raises(error):
        await desk.prepare(call, **changes)


async def test_saved_number_with_another_name_cannot_book(desk: Desk, call: CallState):
    await desk.book(CallState())

    with pytest.raises(IdentityNotVerified):
        await desk.prepare(call, name="Eve Other", starts_at=datetime(2027, 3, 1, 14))
    assert call.identity.failed_attempts == 1


async def test_time_can_be_given_in_any_timezone(desk: Desk, call: CallState):
    prepared = await desk.prepare(call, starts_at=datetime(2027, 3, 1, 16, tzinfo=UTC))

    assert prepared.details.starts_at == datetime(2027, 3, 1, 16, tzinfo=UTC)


def config_with_fields() -> BusinessConfig:
    return BusinessConfig.model_validate(CONFIG | {"booking_fields": FIELDS})


def test_answers_are_cleaned():
    answers = {"size": "4", "note": "  hello ", "first_time": False, "room": "quiet"}

    assert check_booking_fields(config_with_fields(), answers) == {
        "size": 4,
        "note": "hello",
        "first_time": False,
        "room": "Quiet",
    }


def test_optional_answers_can_be_left_out():
    answers = {"size": 2, "note": " ", "room": None}

    assert check_booking_fields(config_with_fields(), answers) == {"size": 2}


@pytest.mark.parametrize(
    ("answers", "key", "problem"),
    [
        ({}, "size", "Still needed. Ask: How many people?"),
        ({"size": "four"}, "size", "whole number"),
        ({"size": True}, "size", "whole number"),
        ({"size": 2.5}, "size", "whole number"),
        ({"size": -1}, "size", "whole number"),
        ({"size": 1, "note": "far too long"}, "note", "10 characters"),
        ({"size": 1, "note": 5}, "note", "text"),
        ({"size": 1, "first_time": "yes"}, "first_time", "true or false"),
        ({"size": 1, "room": "Noisy"}, "room", "Quiet, Lively"),
        ({"size": 1, "business_id": "x"}, "business_id", "not collected"),
    ],
)
def test_bad_answers_name_the_field(answers: dict[str, Any], key: str, problem: str):
    with pytest.raises(InvalidBookingFields) as caught:
        check_booking_fields(config_with_fields(), answers)

    assert caught.value.problems.keys() == {key}
    assert problem in caught.value.problems[key]


async def test_group_size_chooses_a_large_enough_resource(
    database: Database, save_config: Callable[..., uuid.UUID], owner_engine: Engine
):
    ann, bob = CONFIG["resources"]
    business_id = save_config(
        CONFIG
        | {
            "booking_fields": FIELDS,
            "resources": [ann | {"capacity": 2}, bob | {"capacity": 6}],
        }
    )
    desk = Desk(database, business_id, owner_engine)

    confirmed = await desk.book(CallState(), fields={"size": 5, "room": "lively"})

    assert confirmed.details.resource_key == "bob"
    [booking] = desk.saved(Booking)
    assert booking.extra_fields == {"size": 5, "room": "Lively"}
