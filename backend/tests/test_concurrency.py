"""Checks that many callers acting at the same moment can never double-book.

Each caller has their own call and their own transaction, as in the running app.
"""

import asyncio
import random
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from desk import MONDAY_10, Desk
from factories import CONFIG
from ringwell.db.models import Booking, Customer
from ringwell.db.session import Database
from ringwell.services import bookings
from ringwell.services.booking_changes import (
    confirm_cancellation,
    confirm_reschedule,
    prepare_cancellation,
    prepare_reschedule,
)
from ringwell.services.call import CallState
from ringwell.services.errors import ServiceError, SlotNotAvailable

CALLERS = 50


def caller(number: int) -> dict[str, str]:
    return {"name": f"Caller {number} Example", "phone": f"312 555 {number:04}"}


async def outcomes(attempts: list[Any]) -> Counter[str]:
    """Run everything at once and count each kind of result."""
    results = await asyncio.gather(*attempts, return_exceptions=True)
    return Counter(
        type(result).__name__ if isinstance(result, BaseException) else "done" for result in results
    )


def overlapping_pairs(engine: Engine) -> int:
    """Look for double-bookings directly, without using the constraint."""
    with engine.connect() as connection:
        return connection.scalar(
            text(
                """
                SELECT count(*) FROM bookings a JOIN bookings b
                  ON a.resource_id = b.resource_id AND a.id < b.id
                 AND a.starts_at < b.blocked_until AND b.starts_at < a.blocked_until
                WHERE a.status = 'confirmed' AND b.status = 'confirmed'
                """
            )
        )


async def ready_to_confirm(desk: Desk, number: int, **request: Any) -> tuple[CallState, uuid.UUID]:
    """A caller who has heard the details and said yes."""
    call = await desk.new_call()
    prepared = await desk.prepare(call, **caller(number), **request)
    call.caller_spoke()
    return call, prepared.pending_id


async def test_many_callers_for_one_slot_make_exactly_one_booking(desk: Desk, owner_engine: Engine):
    waiting = [
        await ready_to_confirm(desk, number, resource_key="ann") for number in range(CALLERS)
    ]

    results = await outcomes([desk.confirm(call, pending) for call, pending in waiting])

    assert results == {"done": 1, "SlotNotAvailable": CALLERS - 1}
    [booking] = desk.saved(Booking)
    # Callers who missed out leave nothing behind.
    assert [customer.id for customer in desk.saved(Customer)] == [booking.customer_id]


async def test_constraint_alone_still_allows_only_one_booking(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
):
    """Skip the turn-taking lock, as a bug might. The database must still hold the line."""

    async def no_lock(*_: Any) -> None:
        pass

    monkeypatch.setattr(bookings, "lock_resource", no_lock)
    waiting = [await ready_to_confirm(desk, number, resource_key="ann") for number in range(10)]

    results = await asyncio.gather(
        *(desk.confirm(call, pending) for call, pending in waiting), return_exceptions=True
    )

    assert len(desk.saved(Booking)) == 1
    errors = [result for result in results if isinstance(result, BaseException)]
    assert len(errors) == 9
    # Without turns, PostgreSQL may end some attempts as deadlocks.
    assert all(isinstance(error, SlotNotAvailable | DBAPIError) for error in errors)


async def test_new_bookings_and_moves_compete_fairly(desk: Desk, owner_engine: Engine):
    mover = await desk.new_call()
    booked = await desk.book(mover, **caller(0), resource_key="ann")
    target = datetime(2027, 3, 1, 14)
    move = await desk.run(
        lambda c: prepare_reschedule(c, mover, booked.booking_id, starts_at=target)
    )
    mover.caller_spoke()
    waiting = [await ready_to_confirm(desk, number, starts_at=target) for number in range(1, 20)]

    results = await outcomes(
        [
            desk.run(lambda c: confirm_reschedule(c, mover, move.pending_id)),
            *(desk.confirm(call, pending) for call, pending in waiting),
        ]
    )

    assert results == {"done": 1, "SlotNotAvailable": 19}
    assert overlapping_pairs(owner_engine) == 0


async def test_businesses_do_not_compete_with_each_other(
    database: Database, save_config: Callable[..., uuid.UUID], owner_engine: Engine
):
    other = CONFIG | {"business": CONFIG["business"] | {"slug": "other"}}
    desks = [
        Desk(database, save_config(CONFIG, other), owner_engine),
        Desk(database, save_config(other, CONFIG), owner_engine),
    ]

    results = await outcomes(
        [desk.book(await desk.new_call(), **caller(0), resource_key="ann") for desk in desks]
    )

    assert results == {"done": 2}


@pytest.mark.parametrize("seed", range(3))
async def test_busy_day_of_mixed_requests_never_double_books(
    desk: Desk, owner_engine: Engine, seed: int
):
    """Callers book, move and cancel at random times until everyone is finished."""
    chance = random.Random(seed)
    starts = [MONDAY_10.replace(hour=hour) for hour in (9, 10, 11, 13, 14)]
    plans = [[chance.choice(starts) for _ in range(3)] for _ in range(CALLERS)]
    cancels = [chance.random() < 0.3 for _ in range(CALLERS)]
    refused: Counter[str] = Counter()

    async def make_calls(number: int) -> None:
        call = await desk.new_call()
        first, *moves = plans[number]
        try:
            booking = await desk.book(call, **caller(number), starts_at=first)
        except ServiceError as error:
            refused[error.code] += 1
            return
        for new_time in moves:
            try:
                move = await desk.run(
                    lambda c, t=new_time: prepare_reschedule(
                        c, call, booking.booking_id, starts_at=t
                    )
                )
                call.caller_spoke()
                await desk.run(lambda c, p=move.pending_id: confirm_reschedule(c, call, p))
            except ServiceError as error:
                refused[error.code] += 1
        if cancels[number]:
            cancellation = await desk.run(
                lambda c: prepare_cancellation(c, call, booking.booking_id)
            )
            call.caller_spoke()
            await desk.run(lambda c: confirm_cancellation(c, call, cancellation.pending_id))

    # Any error other than an expected refusal, such as a deadlock, fails the test here.
    await asyncio.gather(*(make_calls(number) for number in range(CALLERS)))

    assert overlapping_pairs(owner_engine) == 0
    assert refused.keys() <= {"slot_not_available", "nothing_to_change"}
    assert refused["slot_not_available"] > 0, "The callers never competed"
    assert any(booking.status == "confirmed" for booking in desk.saved(Booking))
