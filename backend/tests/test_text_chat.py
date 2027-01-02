"""Runs whole text conversations for every demo business, with a scripted model.

These check the code around the model. Whether a real model says the right things is measured
in the evaluation.
"""

import uuid
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest
from livekit.agents import APIConnectionError, APIStatusError
from psycopg.errors import InsufficientPrivilege
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from fake_llm import Confirm, FakeLLM, Reply, ToolCall
from ringwell.agent.text_chat import APOLOGY, GOODBYE, TextChat
from ringwell.config import load_configs
from ringwell.db.models import Booking, Call, Customer, Resource, TranscriptTurn
from ringwell.db.session import Database
from ringwell.db.sync import sync_configs

BUSINESSES = load_configs(Path(__file__).parents[2] / "businesses")
# A Friday morning in every demo business.
NOW = datetime(2027, 2, 26, 15, tzinfo=UTC)
ADA = {"name": "Ada Example", "phone": "212 555 0123"}


@dataclass(frozen=True)
class Example:
    """One booking that suits a business, and how it should be saved."""

    slug: str
    request: dict[str, Any]
    starts_at: datetime
    resource: str
    missing: str
    read_back: str
    fields: dict[str, Any] = field(default_factory=dict)


EXAMPLES = [
    Example(
        slug="juniper-salon",
        request={
            "service": "haircut",
            "day": "2027-03-02",
            "start_time": "10:00",
            "resource": "priya",
            "details": {"first_visit": True},
        },
        starts_at=datetime(2027, 3, 2, 16, tzinfo=UTC),
        resource="priya",
        missing="first_visit",
        read_back="Here is the booking: Haircut on Tuesday, March 2, 2027 at 10:00 AM. Staff: Priya. "
        "Name: Ada Example. Phone: (212) 555-0123. Price: $55. First visit: yes. "
        "Is that all correct?",
        fields={"first_visit": True},
    ),
    Example(
        slug="copper-fig",
        request={
            "service": "table_reservation",
            "day": "2027-02-27",
            "start_time": "19:00",
            "details": {"party_size": 6, "occasion": "birthday"},
        },
        starts_at=datetime(2027, 2, 28, 0, tzinfo=UTC),
        # The only table that is large enough.
        resource="long_eight",
        missing="party_size",
        read_back="Here is the booking: Table reservation on Saturday, February 27, 2027 at 7:00 PM. "
        "Table: Long table for eight. Name: Ada Example. Phone: (212) 555-0123. Price: free. "
        "Party size: 6. Occasion: Birthday. Is that all correct?",
        fields={"party_size": 6, "occasion": "Birthday"},
    ),
    Example(
        slug="ninefold-repair",
        request={
            "service": "plumbing_repair",
            "day": "2027-03-02",
            "start_time": "08:00",
            "details": {"address": "12 Example Street", "problem": "Leaking sink"},
        },
        starts_at=datetime(2027, 3, 2, 15, tzinfo=UTC),
        # The other plumber does not start until ten.
        resource="sam",
        missing="address",
        read_back="Here is the booking: Plumbing repair on Tuesday, March 2, 2027 at 8:00 AM. "
        "Technician: Sam. Name: Ada Example. Phone: (212) 555-0123. Price: starts at $120. "
        "Service address: 12 Example Street. Problem description: Leaking sink. "
        "Is that all correct?",
        fields={"address": "12 Example Street", "problem": "Leaking sink"},
    ),
]

every_business = pytest.mark.parametrize("example", EXAMPLES, ids=lambda example: example.slug)


class Phonebook:
    """All the demo businesses, saved in the test database."""

    def __init__(self, database: Database, engine: Engine, ids: dict[str, uuid.UUID]) -> None:
        self.database = database
        self.engine = engine
        self.ids = ids

    def chat(self, slug: str, *replies: Reply) -> AbstractAsyncContextManager[TextChat]:
        return TextChat.open(self.database, self.ids[slug], FakeLLM(replies), clock=lambda: NOW)

    async def book(self, example: Example) -> None:
        create = ToolCall("create_booking", example.request | ADA)
        replies = create, Confirm("create_booking"), "Booked."
        async with self.chat(example.slug, *replies) as chat:
            await chat.send("I would like to book.")
            await chat.send("Yes.")

    def saved(self, *query: Any) -> list[Any]:
        with Session(self.engine) as session:
            return list(session.execute(select(*query)))


@pytest.fixture
async def phonebook(database: Database, owner_engine: Engine, delete_saved_rows: None) -> Phonebook:
    with Session(owner_engine) as session, session.begin():
        sync_configs(session, BUSINESSES)
    ids = {item.slug: item.id for item in await database.list_businesses()}
    return Phonebook(database, owner_engine, ids)


def test_every_demo_business_has_an_example():
    assert {example.slug for example in EXAMPLES} == {item.business.slug for item in BUSINESSES}


@every_business
async def test_a_caller_can_book(phonebook: Phonebook, example: Example):
    create = ToolCall("create_booking", example.request | ADA)
    replies = create, Confirm("create_booking"), "You are booked."
    async with phonebook.chat(example.slug, *replies) as chat:
        assert "AI assistant" in chat.greeting
        assert await chat.send("I would like to book.") == example.read_back
        assert phonebook.saved(Booking) == []
        assert await chat.send("Yes.") == "You are booked."

    assert chat.outcome == "booked"
    [(business_id, starts_at, fields, resource_id)] = phonebook.saved(
        Booking.business_id, Booking.starts_at, Booking.extra_fields, Booking.resource_id
    )
    resources = dict(tuple(row) for row in phonebook.saved(Resource.id, Resource.key))
    assert (business_id, starts_at) == (phonebook.ids[example.slug], example.starts_at)
    assert (fields, resources[resource_id]) == (example.fields, example.resource)


@every_business
async def test_a_missing_detail_is_asked_for(phonebook: Phonebook, example: Example):
    details = {
        key: value for key, value in example.request["details"].items() if key != example.missing
    }
    create = ToolCall("create_booking", example.request | ADA | {"details": details})
    async with phonebook.chat(example.slug, create, "I need one more thing.") as chat:
        await chat.send("I would like to book.")
        requests = chat._conversation.llm.requests

    [output] = [item for item in requests[-1].chat_ctx.items if item.type == "function_call_output"]
    assert output.is_error
    assert f"{example.missing}: Still needed" in output.output
    assert phonebook.saved(Booking) == []


@every_business
async def test_a_caller_can_find_and_cancel_their_booking(phonebook: Phonebook, example: Example):
    await phonebook.book(example)
    [(booking_id,)] = phonebook.saved(Booking.id)

    replies = [
        ToolCall("find_booking", ADA),
        ToolCall("cancel_booking", {"booking_id": str(booking_id)}),
        Confirm("cancel_booking"),
        "It is cancelled.",
    ]
    async with phonebook.chat(example.slug, *replies) as chat:
        question = await chat.send("Please cancel my booking.")
        await chat.send("Yes.")

    assert question.startswith("This will cancel: ")
    assert chat.outcome == "cancelled"
    assert [status for (status,) in phonebook.saved(Booking.status)] == ["cancelled"]


@every_business
async def test_an_emergency_stops_booking(phonebook: Phonebook, example: Example):
    replies = [
        ToolCall("request_human", {"reason": "emergency", "summary": "Smoke"}),
        "Please call emergency services.",
        ToolCall("create_booking", example.request | ADA),
        "I cannot book now. Please call emergency services.",
    ]
    async with phonebook.chat(example.slug, *replies) as chat:
        await chat.send("There is smoke everywhere!")
        await chat.send("Book me in anyway.")

    assert chat.outcome == "emergency"
    assert phonebook.saved(Booking) == []


async def test_the_model_is_not_asked_to_write_the_read_back(phonebook: Phonebook):
    example = EXAMPLES[0]
    create = ToolCall("create_booking", example.request | ADA)
    async with phonebook.chat(example.slug, create, "Of course.") as chat:
        assert await chat.send("I would like to book.") == example.read_back
        assert len(chat._conversation.llm.requests) == 1

        # It is said once, and the model knows what the caller was asked.
        assert await chat.send("Can you wait a moment?") == "Of course."
        context = chat._conversation.llm.requests[-1].chat_ctx
        assert example.read_back in [
            item.text_content for item in context.items if item.type == "message"
        ]


async def test_an_emergency_is_never_answered_with_a_read_back(phonebook: Phonebook):
    example = EXAMPLES[0]
    replies = [
        [
            ToolCall("create_booking", example.request | ADA),
            ToolCall("request_human", {"reason": "emergency", "summary": "Smoke"}),
        ],
        "Please call emergency services.",
    ]
    async with phonebook.chat(example.slug, *replies) as chat:
        answer = await chat.send("Book me in. Actually, there is smoke!")

    assert answer == "Please call emergency services."


async def test_businesses_do_not_share_customers_or_bookings(phonebook: Phonebook):
    """The same person books with all three, and each one knows only its own booking."""
    for example in EXAMPLES:
        await phonebook.book(example)
    for column in (Customer.business_id, Booking.business_id):
        owners = [owner for (owner,) in phonebook.saved(column)]
        assert sorted(owners) == sorted(phonebook.ids.values())

    for example in EXAMPLES:
        find = ToolCall("find_booking", ADA)
        async with phonebook.chat(example.slug, find, "Found it.") as chat:
            await chat.send("What have I booked?")
            output = chat._conversation.llm.requests[-1].chat_ctx.items[-1].output
        assert output.count("booking_id") == 1


async def test_many_tools_in_one_turn_still_end_in_a_reply(phonebook: Phonebook):
    steps = [ToolCall("get_services")] * 6
    async with phonebook.chat("juniper-salon", *steps, "Here you are.") as chat:
        assert await chat.send("Tell me everything.") == "Here you are."


async def test_an_endless_run_of_tools_ends_in_an_apology(phonebook: Phonebook):
    async with phonebook.chat("juniper-salon", *[ToolCall("get_services")] * 20) as chat:
        assert await chat.send("Hello?") == APOLOGY


async def test_a_model_failure_gets_an_apology_and_the_chat_goes_on(phonebook: Phonebook):
    failure = APIConnectionError("offline", retryable=False)
    async with phonebook.chat("juniper-salon", failure, "Hello again.") as chat:
        assert await chat.send("Hello?") == APOLOGY
        assert await chat.send("Hello?") == "Hello again."

    turns = [text for (text,) in phonebook.saved(TranscriptTurn.text)]
    assert turns == [chat.greeting, "Hello?", APOLOGY, "Hello?", "Hello again."]


async def test_saying_yes_again_after_a_failed_reply_does_not_book_twice(phonebook: Phonebook):
    example = EXAMPLES[0]
    replies = [
        ToolCall("create_booking", example.request | ADA),
        Confirm("create_booking"),
        APIConnectionError("offline", retryable=False),
        Confirm("create_booking"),
        "You are booked.",
    ]
    async with phonebook.chat(example.slug, *replies) as chat:
        await chat.send("I would like to book.")
        assert await chat.send("Yes.") == APOLOGY
        assert await chat.send("I said yes.") == "You are booked."

    assert len(phonebook.saved(Booking.id)) == 1


async def test_a_model_that_keeps_failing_ends_the_chat(phonebook: Phonebook):
    failure = APIStatusError("limit", status_code=429, retryable=False)
    replies = [failure, failure, "Hello.", failure, failure, failure]
    async with phonebook.chat("juniper-salon", *replies) as chat:
        answers = [await chat.send("Hello?") for _ in replies]

        assert answers == [APOLOGY, APOLOGY, "Hello.", APOLOGY, APOLOGY, GOODBYE]
        assert not chat.is_open
        with pytest.raises(RuntimeError, match="has ended"):
            await chat.send("Hello?")

    [(outcome, ended_at)] = phonebook.saved(Call.outcome, Call.ended_at)
    assert outcome == "no_change"
    assert ended_at is not None


async def test_only_active_businesses_are_listed(phonebook: Phonebook, owner_engine: Engine):
    with Session(owner_engine) as session, session.begin():
        sync_configs(session, BUSINESSES[1:])

    listed = await phonebook.database.list_businesses()

    assert {item.slug for item in listed} == {item.business.slug for item in BUSINESSES[1:]}


def test_the_list_of_businesses_is_only_for_the_app(migrations: Any, app: psycopg.Connection):
    allowed = app.execute(
        "SELECT has_function_privilege('public', 'list_businesses()', 'EXECUTE')"
    ).fetchone()
    assert allowed == (False,)
    with pytest.raises(InsufficientPrivilege):
        app.execute("DROP FUNCTION list_businesses()")
