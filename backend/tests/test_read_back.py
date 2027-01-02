"""Checks that a read-back contains every detail, for any kind of booking."""

import uuid
from collections.abc import Callable
from decimal import Decimal

import pytest
from livekit.agents.llm import ToolError
from sqlalchemy import Engine

from desk import Desk
from factories import CONFIG
from ringwell.agent.receptionist import build_tools
from ringwell.agent.wording import say_amount
from ringwell.db.models import Booking
from ringwell.db.session import Database

FIELDS = [
    {"key": "quiet", "label": "Quiet", "type": "boolean", "required": True, "question": "?"},
    {"key": "notes", "label": "Notes", "type": "text", "required": False, "question": "?"},
]
ADA = {"name": "Ada Example", "phone": "312 555 0123"}


@pytest.fixture
def desk(database: Database, save_config: Callable[..., uuid.UUID], owner_engine: Engine) -> Desk:
    content = CONFIG | {
        "booking_fields": FIELDS,
        "resources": [item | {"type": "guide"} for item in CONFIG["resources"]],
    }
    return Desk(database, save_config(content), owner_engine)


async def test_every_detail_is_read_back_at_each_step(desk: Desk):
    session = await desk.open_session()
    tools = {tool.info.name: tool for tool in build_tools(session)}

    async def prepare(name: str, /, **arguments: object) -> dict[str, str]:
        return await tools[name](raw_arguments=arguments)

    async def agree(name: str, prepared: dict[str, str]) -> dict[str, str]:
        session.call.caller_spoke()
        return await prepare(name, confirmation_id=prepared["confirmation_id"])

    details = {"quiet": False, "notes": "Use the side door."}
    monday = {"day": "2027-03-01"}
    new = await prepare(
        "create_booking",
        service="hour",
        start_time="10:00",
        resource="bob",
        details=details,
        **monday,
        **ADA,
    )
    booking_id = (await agree("create_booking", new))["booking_id"]
    move = await prepare("reschedule_booking", booking_id=booking_id, start_time="13:00", **monday)
    await agree("reschedule_booking", move)
    cancel = await prepare("cancel_booking", booking_id=booking_id)

    assert new["read_back"] == (
        "Here is the booking: Hour on Monday, March 1, 2027 at 10:00 AM. Guide: Bob. "
        "Name: Ada Example. Phone: (312) 555-0123. Price: free. Quiet: no. "
        "Notes: Use the side door. Is that all correct?"
    )
    # Bob does not work in the afternoon, so the caller must hear that it is now Ann.
    assert move["read_back"] == (
        "Here is the change: Hour moves from Monday, March 1, 2027 at 10:00 AM to Monday, "
        "March 1, 2027 at 1:00 PM. Guide: Ann, instead of Bob. Name: Ada Example. "
        "Phone: (312) 555-0123. Price: free. Quiet: no. Notes: Use the side door. "
        "Is that all correct?"
    )
    assert cancel["read_back"] == (
        "This will cancel: Hour on Monday, March 1, 2027 at 1:00 PM. Guide: Ann. "
        "Name: Ada Example. Quiet: no. Notes: Use the side door. Is that all correct?"
    )


async def test_a_read_back_is_said_once(desk: Desk):
    session = await desk.open_session()
    session.read_back_next(uuid.uuid4(), "Is that all correct?")

    assert session.take_read_back() == "Is that all correct?"
    assert session.take_read_back() is None


async def test_a_caller_cannot_agree_to_details_they_never_heard(desk: Desk):
    session = await desk.open_session()
    [create] = [tool for tool in build_tools(session) if tool.info.name == "create_booking"]
    request = {"service": "hour", "day": "2027-03-01", "start_time": "10:00", **ADA}
    prepared = await create(raw_arguments=request | {"details": {"quiet": True}})

    # The caller speaks while the tool is still running, so the old details are not said.
    session.call.caller_spoke()
    assert session.take_read_back() is None

    with pytest.raises(ToolError, match="before hearing the details"):
        await create(raw_arguments={"confirmation_id": prepared["confirmation_id"]})
    assert desk.saved(Booking) == []


@pytest.mark.parametrize(
    ("amount", "currency", "words"),
    [
        ("55.00", "USD", "$55"),
        ("1250.50", "USD", "$1,250.50"),
        ("40.00", "EUR", "40 EUR"),
    ],
)
def test_amounts_are_easy_to_say(amount: str, currency: str, words: str):
    assert say_amount(Decimal(amount), currency) == words
