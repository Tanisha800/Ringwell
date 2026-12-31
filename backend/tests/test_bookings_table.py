"""Checks that the database itself refuses double-bookings and mixed-up businesses."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from factories import add, make_customer, make_resource, make_service
from ringwell.db.models import Booking, Business

NO_OVERLAP = "ex_bookings_no_overlap"

type Book = Callable[..., Booking]


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2027, 3, 2, hour, minute, tzinfo=UTC)


@pytest.fixture
def book(session: Session, first: Business) -> Book:
    """Book from one time to another, with sensible values for everything else."""
    defaults = {
        "business_id": first.id,
        "customer_id": make_customer(session, first).id,
        "service_id": make_service(session, first).id,
        "resource_id": make_resource(session, first).id,
    }

    def create(start: datetime, end: datetime, **changes: Any) -> Booking:
        values = {"blocked_until": end, "idempotency_key": uuid.uuid4()}
        booking = Booking(starts_at=start, ends_at=end, **(defaults | values | changes))
        # A savepoint, so the test can continue after the database refuses a row.
        with session.begin_nested():
            return add(session, booking)

    return create


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (at(10), at(11)),
        (at(9, 30), at(10, 30)),
        (at(10, 30), at(11, 30)),
        (at(10, 15), at(10, 45)),
        (at(9), at(12)),
    ],
    ids=["same time", "overlaps start", "overlaps end", "inside", "around"],
)
def test_overlapping_bookings_are_refused(book: Book, start: datetime, end: datetime):
    book(at(10), at(11))

    with pytest.raises(IntegrityError, match=NO_OVERLAP):
        book(start, end)


def test_bookings_can_be_back_to_back(book: Book):
    book(at(10), at(11))
    book(at(11), at(12))
    book(at(9), at(10))


def test_buffer_keeps_the_resource_busy(book: Book):
    book(at(10), at(11), blocked_until=at(11, 15))

    with pytest.raises(IntegrityError, match=NO_OVERLAP):
        book(at(11), at(12))
    book(at(11, 15), at(12))


def test_other_resources_are_not_affected(session: Session, first: Business, book: Book):
    other = make_resource(session, first, key="two")

    book(at(10), at(11))
    book(at(10), at(11), resource_id=other.id)


def test_cancelling_frees_the_time(session: Session, book: Book):
    booking = book(at(10), at(11))
    booking.status = "cancelled"
    session.flush()

    book(at(10), at(11))


def test_cancelled_booking_cannot_return_to_a_taken_time(session: Session, book: Book):
    cancelled = book(at(10), at(11), status="cancelled")
    book(at(10), at(11))

    cancelled.status = "confirmed"
    with pytest.raises(IntegrityError, match=NO_OVERLAP):
        session.flush()


def test_booking_can_move_within_its_own_time_but_not_onto_another(session: Session, book: Book):
    booking = book(at(10), at(11))
    book(at(12), at(13))

    booking.starts_at, booking.ends_at, booking.blocked_until = at(10, 30), at(11, 30), at(11, 30)
    session.flush()

    booking.ends_at = booking.blocked_until = at(12, 30)
    with pytest.raises(IntegrityError, match=NO_OVERLAP):
        session.flush()


@pytest.mark.parametrize(
    ("start", "end", "changes", "constraint"),
    [
        (at(11), at(10), {}, "starts_before_ends"),
        (at(10), at(10), {}, "starts_before_ends"),
        (at(10), at(11), {"blocked_until": at(10, 30)}, "blocked_through_the_end"),
        (at(10), at(11), {"status": "maybe"}, "status_valid"),
    ],
    ids=["ends before start", "no length", "blocked too briefly", "unknown status"],
)
def test_impossible_bookings_are_refused(
    book: Book, start: datetime, end: datetime, changes: dict[str, Any], constraint: str
):
    with pytest.raises(IntegrityError, match=constraint):
        book(start, end, **changes)


@pytest.mark.parametrize("make", [make_customer, make_service, make_resource])
def test_booking_cannot_use_another_business_data(
    session: Session, second: Business, book: Book, make: Callable[..., Any]
):
    column = make.__name__.replace("make_", "") + "_id"
    theirs = make(session, second)

    with pytest.raises(IntegrityError, match=f"fk_bookings_business_id_{column}"):
        book(at(10), at(11), **{column: theirs.id})


def test_repeated_request_is_refused(book: Book):
    key = uuid.uuid4()
    book(at(10), at(11), idempotency_key=key)

    with pytest.raises(IntegrityError, match="uq_bookings_business_id_idempotency_key"):
        book(at(14), at(15), idempotency_key=key)


def test_times_are_the_same_moment_in_any_timezone(session: Session, book: Book):
    local = datetime(2027, 3, 2, 10, tzinfo=ZoneInfo("America/Chicago"))
    booking = book(local, local + timedelta(hours=1))
    session.refresh(booking)

    assert booking.starts_at == at(16)
    with pytest.raises(IntegrityError, match=NO_OVERLAP):
        book(at(16), at(17))


def test_new_booking_is_confirmed_with_no_extra_fields(session: Session, book: Book):
    booking = book(at(10), at(11))
    session.refresh(booking)

    assert (booking.status, booking.extra_fields) == ("confirmed", {})
