"""Checks finding, moving and cancelling bookings, and who is allowed to."""

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine

from desk import CHICAGO, MONDAY_10, Desk
from factories import CONFIG
from ringwell.db.models import Booking
from ringwell.db.session import Database
from ringwell.services.booking_changes import (
    BookingMove,
    ExistingBooking,
    PreparedCancellation,
    PreparedMove,
    confirm_cancellation,
    confirm_reschedule,
    find_bookings,
    prepare_cancellation,
    prepare_reschedule,
)
from ringwell.services.call import CallState
from ringwell.services.customers import verify_customer
from ringwell.services.errors import (
    BookingNotFound,
    CallerHasNotReplied,
    ChangeTooLate,
    ConfirmationExpired,
    DetailsChanged,
    IdentityNotVerified,
    NothingToChange,
    PendingActionNotFound,
    SlotNotAvailable,
)

EVE = {"name": "Eve Other", "phone": "312 555 0199"}


def monday(hour: int) -> datetime:
    return datetime(2027, 3, 1, hour)


def utc(local: datetime) -> datetime:
    return local.replace(tzinfo=CHICAGO).astimezone(UTC)


class Changes:
    """Short names for each step, run through the desk."""

    def __init__(self, desk: Desk) -> None:
        self.desk = desk

    async def verify(self, call: CallState, name: str, phone: str) -> None:
        await self.desk.run(lambda c: verify_customer(c, call.identity, name=name, phone=phone))

    async def find(self, call: CallState) -> list[ExistingBooking]:
        return await self.desk.run(lambda c: find_bookings(c, call))

    async def prepare_move(
        self, call: CallState, booking_id: uuid.UUID, starts_at: datetime, **options: Any
    ) -> PreparedMove:
        return await self.desk.run(
            lambda c: prepare_reschedule(c, call, booking_id, starts_at=starts_at, **options)
        )

    async def confirm_move(self, call: CallState, pending_id: uuid.UUID) -> BookingMove:
        return await self.desk.run(lambda c: confirm_reschedule(c, call, pending_id))

    async def move(
        self, call: CallState, booking_id: uuid.UUID, starts_at: datetime, **options: Any
    ) -> BookingMove:
        prepared = await self.prepare_move(call, booking_id, starts_at, **options)
        call.caller_spoke()
        return await self.confirm_move(call, prepared.pending_id)

    async def prepare_cancel(self, call: CallState, booking_id: uuid.UUID) -> PreparedCancellation:
        return await self.desk.run(lambda c: prepare_cancellation(c, call, booking_id))

    async def confirm_cancel(self, call: CallState, pending_id: uuid.UUID) -> ExistingBooking:
        return await self.desk.run(lambda c: confirm_cancellation(c, call, pending_id))

    async def cancel(self, call: CallState, booking_id: uuid.UUID) -> ExistingBooking:
        prepared = await self.prepare_cancel(call, booking_id)
        call.caller_spoke()
        return await self.confirm_cancel(call, prepared.pending_id)


@pytest.fixture
def changes(desk: Desk) -> Changes:
    return Changes(desk)


@pytest.fixture
async def booking_id(desk: Desk, call: CallState) -> uuid.UUID:
    """Ada's booking with Ann on Monday at 10:00. The call is verified as Ada."""
    return (await desk.book(call)).booking_id


async def test_caller_finds_only_their_own_upcoming_bookings(
    desk: Desk, changes: Changes, call: CallState, booking_id: uuid.UUID
):
    eve = await desk.new_call()
    await desk.book(eve, starts_at=monday(14), **EVE)
    later = await desk.book(call, starts_at=monday(13))
    cancelled = await desk.book(call, starts_at=monday(9))
    await changes.cancel(call, cancelled.booking_id)

    assert [found.booking_id for found in await changes.find(call)] == [
        booking_id,
        later.booking_id,
    ]

    desk.now = utc(monday(11))
    assert [found.booking_id for found in await changes.find(call)] == [later.booking_id]


async def test_nothing_is_possible_before_identity_is_verified(
    changes: Changes, booking_id: uuid.UUID
):
    stranger = await changes.desk.new_call()

    for attempt in (
        changes.find(stranger),
        changes.prepare_move(stranger, booking_id, monday(14)),
        changes.prepare_cancel(stranger, booking_id),
        changes.confirm_move(stranger, uuid.uuid4()),
        changes.confirm_cancel(stranger, uuid.uuid4()),
    ):
        with pytest.raises(IdentityNotVerified):
            await attempt


async def test_someone_elses_booking_looks_like_it_does_not_exist(
    desk: Desk, changes: Changes, booking_id: uuid.UUID
):
    eve = await desk.new_call()
    await desk.book(eve, starts_at=monday(14), **EVE)

    messages = set()
    for target in (booking_id, uuid.uuid4()):
        for attempt in (
            changes.prepare_move(eve, target, monday(13)),
            changes.prepare_cancel(eve, target),
        ):
            with pytest.raises(BookingNotFound) as caught:
                await attempt
            messages.add(str(caught.value))
    assert len(messages) == 1


async def test_returning_caller_can_verify_and_cancel(
    changes: Changes, desk: Desk, booking_id: uuid.UUID
):
    new_call = await desk.new_call()
    await changes.verify(new_call, "ada example", "(312) 555-0123")

    await changes.cancel(new_call, booking_id)

    assert desk.saved(Booking)[0].status == "cancelled"


async def test_moving_updates_the_same_booking(
    desk: Desk, changes: Changes, call: CallState, booking_id: uuid.UUID
):
    prepared = await changes.prepare_move(call, booking_id, monday(14))

    assert prepared.move.before.starts_at == utc(MONDAY_10)
    assert prepared.move.after.starts_at == utc(monday(14))
    assert desk.saved(Booking)[0].starts_at == utc(MONDAY_10)

    call.caller_spoke()
    await changes.confirm_move(call, prepared.pending_id)

    [booking] = desk.saved(Booking)
    assert booking.id == booking_id
    assert booking.starts_at == utc(monday(14))
    assert booking.ends_at == booking.blocked_until == utc(monday(15))
    # The old time is free again.
    await desk.book(await desk.new_call(), resource_key="ann", **EVE)


async def test_move_keeps_the_resource_if_it_is_free(desk: Desk, changes: Changes, call: CallState):
    booking = await desk.book(call, resource_key="bob")

    move = await changes.move(call, booking.booking_id, monday(11))

    # Ann is listed first, but the booking was with Bob.
    assert move.after.resource_key == "bob"


async def test_move_shows_when_the_resource_must_change(
    desk: Desk, changes: Changes, call: CallState
):
    booking = await desk.book(call, resource_key="bob")

    prepared = await changes.prepare_move(call, booking.booking_id, monday(14))

    assert prepared.move.before.resource_name == "Bob"
    assert prepared.move.after.resource_name == "Ann"


async def test_resource_can_be_changed_at_the_same_time(
    changes: Changes, call: CallState, booking_id: uuid.UUID
):
    move = await changes.move(call, booking_id, MONDAY_10, resource_key="bob")

    assert move.after.resource_key == "bob"
    with pytest.raises(NothingToChange):
        await changes.prepare_move(call, booking_id, MONDAY_10)


async def test_booking_does_not_block_its_own_move(
    database: Database, save_config: Callable[..., uuid.UUID], owner_engine: Engine
):
    policies = CONFIG["policies"] | {"slot_interval_minutes": 30}
    desk = Desk(database, save_config(CONFIG | {"policies": policies}), owner_engine)
    call = await desk.new_call()
    booking = await desk.book(call)

    # 10:30 overlaps the booking's current time, 10:00 to 11:00.
    move = await Changes(desk).move(call, booking.booking_id, datetime(2027, 3, 1, 10, 30))

    assert move.after.resource_key == "ann"


async def test_failed_move_keeps_the_original_time(
    desk: Desk, changes: Changes, call: CallState, booking_id: uuid.UUID
):
    prepared = await changes.prepare_move(call, booking_id, monday(14))
    await desk.book(await desk.new_call(), starts_at=monday(14), **EVE)
    call.caller_spoke()

    with pytest.raises(SlotNotAvailable):
        await changes.confirm_move(call, prepared.pending_id)

    [found] = await changes.find(call)
    assert found.starts_at == utc(MONDAY_10)


async def test_cancelling_keeps_the_record_and_frees_the_time(
    desk: Desk, changes: Changes, call: CallState, booking_id: uuid.UUID
):
    await changes.cancel(call, booking_id)

    assert [(b.id, b.status) for b in desk.saved(Booking)] == [(booking_id, "cancelled")]
    await desk.book(await desk.new_call(), resource_key="ann", **EVE)
    with pytest.raises(BookingNotFound):
        await changes.prepare_cancel(call, booking_id)


@pytest.mark.parametrize("kind", ["move", "cancel"])
async def test_changes_need_a_reply_and_expire(
    desk: Desk, changes: Changes, call: CallState, booking_id: uuid.UUID, kind: str
):
    if kind == "move":
        prepared = await changes.prepare_move(call, booking_id, monday(14))
        confirm = changes.confirm_move
    else:
        prepared = await changes.prepare_cancel(call, booking_id)
        confirm = changes.confirm_cancel

    with pytest.raises(CallerHasNotReplied):
        await confirm(call, prepared.pending_id)

    call.caller_spoke()
    desk.now += timedelta(minutes=10)
    with pytest.raises(ConfirmationExpired):
        await confirm(call, prepared.pending_id)

    [booking] = desk.saved(Booking)
    assert (booking.status, booking.starts_at) == ("confirmed", utc(MONDAY_10))


async def test_repeated_confirmations_change_nothing_more(
    desk: Desk, changes: Changes, call: CallState, booking_id: uuid.UUID
):
    move = await changes.prepare_move(call, booking_id, monday(14))
    call.caller_spoke()
    moves = await asyncio.gather(*(changes.confirm_move(call, move.pending_id) for _ in range(5)))
    assert len({result.after.starts_at for result in moves}) == 1

    cancellation = await changes.prepare_cancel(call, booking_id)
    call.caller_spoke()
    await asyncio.gather(*(changes.confirm_cancel(call, cancellation.pending_id) for _ in range(5)))

    assert [b.status for b in desk.saved(Booking)] == ["cancelled"]


async def test_only_the_latest_request_can_be_confirmed(
    changes: Changes, call: CallState, booking_id: uuid.UUID
):
    cancellation = await changes.prepare_cancel(call, booking_id)
    move = await changes.prepare_move(call, booking_id, monday(14))
    call.caller_spoke()

    with pytest.raises(ConfirmationExpired):
        await changes.confirm_cancel(call, cancellation.pending_id)
    # A move cannot be confirmed as if it were a cancellation.
    with pytest.raises(PendingActionNotFound):
        await changes.confirm_cancel(call, move.pending_id)
    await changes.confirm_move(call, move.pending_id)


async def test_booking_changed_on_another_call_needs_a_new_yes(
    changes: Changes, call: CallState, booking_id: uuid.UUID
):
    cancellation = await changes.prepare_cancel(call, booking_id)
    call.caller_spoke()
    other_call = await changes.desk.new_call()
    await changes.verify(other_call, "Ada Example", "312 555 0123")
    await changes.move(other_call, booking_id, monday(14))

    with pytest.raises(DetailsChanged):
        await changes.confirm_cancel(call, cancellation.pending_id)


@pytest.mark.parametrize("policy", ["handoff", "allow"])
async def test_late_changes_follow_the_business_rule(
    database: Database,
    save_config: Callable[..., uuid.UUID],
    owner_engine: Engine,
    policy: str,
):
    """The window is 24 hours, so changes close at 10:00 on Sunday."""
    policies = CONFIG["policies"] | {"late_change": policy}
    desk = Desk(database, save_config(CONFIG | {"policies": policies}), owner_engine)
    changes = Changes(desk)
    call = await desk.new_call()
    booking_id = (await desk.book(call)).booking_id

    desk.now = utc(MONDAY_10) - timedelta(hours=24)
    await changes.prepare_move(call, booking_id, monday(14))
    prepared = await changes.prepare_cancel(call, booking_id)
    call.caller_spoke()

    desk.now += timedelta(seconds=1)
    if policy == "allow":
        await changes.confirm_cancel(call, prepared.pending_id)
        return
    for attempt in (
        # Agreeing just after the window closes is also too late.
        changes.confirm_cancel(call, prepared.pending_id),
        changes.prepare_cancel(call, booking_id),
        changes.prepare_move(call, booking_id, monday(14)),
    ):
        with pytest.raises(ChangeTooLate, match="24 hours"):
            await attempt


async def test_started_booking_cannot_change_even_if_late_changes_are_allowed(
    database: Database, save_config: Callable[..., uuid.UUID], owner_engine: Engine
):
    policies = CONFIG["policies"] | {"late_change": "allow"}
    desk = Desk(database, save_config(CONFIG | {"policies": policies}), owner_engine)
    call = await desk.new_call()
    booking_id = (await desk.book(call)).booking_id

    desk.now = utc(MONDAY_10)

    with pytest.raises(ChangeTooLate, match="already started"):
        await Changes(desk).prepare_cancel(call, booking_id)
