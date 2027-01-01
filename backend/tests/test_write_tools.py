"""Checks that bookings change only after a read-back and a reply, called as an LLM would."""

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from livekit.agents.llm import ToolError

from desk import Desk
from factories import CONFIG
from ringwell.agent.tools import CallSession, build_read_tools
from ringwell.agent.write_tools import build_write_tools
from ringwell.config import BusinessConfig
from ringwell.db.models import Booking
from ringwell.db.session import Database
from ringwell.services.call import CallState

ADA = {"name": "Ada Example", "phone": "312 555 0123"}
TEN = {"service": "hour", "day": "2027-03-01", "start_time": "10:00", **ADA}
FIELDS = [
    {"key": "guests", "label": "Guests", "type": "integer", "required": True, "question": "?"},
    {"key": "gift", "label": "Gift", "type": "boolean", "required": False, "question": "?"},
    {
        "key": "mood",
        "label": "Mood",
        "type": "choice",
        "required": False,
        "question": "?",
        "options": ["Calm", "Lively"],
    },
]


class Caller:
    """One call, with the tools used the way an LLM uses them."""

    def __init__(self, desk: Desk, config: dict[str, Any] = CONFIG) -> None:
        self.desk = desk
        self.session = CallSession(
            desk.database,
            desk.business_id,
            BusinessConfig.model_validate(config),
            call=CallState(caller_turns=1),
            clock=lambda: desk.now,
        )
        tools = build_read_tools(self.session) + build_write_tools(self.session)
        self.tools = {tool.info.name: tool for tool in tools}

    async def use(self, tool: str, /, **arguments: Any) -> dict[str, Any]:
        return await self.tools[tool](raw_arguments=arguments)

    def says_something(self) -> None:
        self.session.call.caller_spoke()

    async def agree(self, tool: str, /, **arguments: Any) -> dict[str, Any]:
        """Prepare, let the caller reply, then confirm."""
        prepared = await self.use(tool, **arguments)
        self.says_something()
        return await self.use(tool, confirmation_id=prepared["confirmation_id"])

    def bookings(self) -> list[tuple[str, int]]:
        """Each saved booking's status and its hour in UTC."""
        return [(row.status, row.starts_at.hour) for row in self.desk.saved(Booking)]


@pytest.fixture
def caller(desk: Desk) -> Caller:
    return Caller(desk)


async def test_first_call_reads_back_and_second_call_books(caller: Caller):
    prepared = await caller.use("create_booking", **TEN)

    assert prepared["status"] == "nothing has changed yet"
    assert prepared["details"] == {
        "service": "Hour",
        "with": "Ann",
        "starts": "Monday, March 1, 2027 at 10:00 AM",
        "name": "Ada Example",
        "phone": "(312) 555-0123",
        "price": "free",
        "details": {},
    }
    assert caller.bookings() == []

    caller.says_something()
    booked = await caller.use("create_booking", confirmation_id=prepared["confirmation_id"])

    assert booked["status"] == "booked"
    assert caller.bookings() == [("confirmed", 16)]


@pytest.mark.parametrize("tool", ["create_booking", "reschedule_booking", "cancel_booking"])
async def test_nothing_changes_until_the_caller_replies(caller: Caller, tool: str):
    arguments = TEN
    if tool != "create_booking":
        booked = await caller.agree("create_booking", **TEN)
        arguments = {"booking_id": booked["booking_id"]}
        if tool == "reschedule_booking":
            arguments |= {"day": "2027-03-01", "start_time": "11:00"}
    before = caller.bookings()

    prepared = await caller.use(tool, **arguments)
    with pytest.raises(ToolError, match="wait for the caller to answer"):
        await caller.use(tool, confirmation_id=prepared["confirmation_id"])

    assert caller.bookings() == before


async def test_a_retried_confirmation_books_once(caller: Caller):
    booked = await caller.agree("create_booking", **TEN)
    [confirmation_id] = caller.session.prepared

    again = await caller.use("create_booking", confirmation_id=str(confirmation_id))

    assert again == booked
    assert len(caller.bookings()) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"start_time": "11:00"},
        {"day": "2027-03-02"},
        {"service": "buffered"},
        {"resource": "bob"},
        {"name": "Eve Other"},
        {"phone": "312 555 0199"},
        {"details": {"guests": 2}},
    ],
)
async def test_a_yes_with_a_change_does_not_book_the_old_details(
    caller: Caller, change: dict[str, Any]
):
    prepared = await caller.use("create_booking", **TEN)
    caller.says_something()

    with pytest.raises(ToolError, match=f"differ from what was read back: {next(iter(change))}"):
        await caller.use(
            "create_booking", confirmation_id=prepared["confirmation_id"], **(TEN | change)
        )

    assert caller.bookings() == []


async def test_repeating_the_same_details_with_the_yes_is_fine(caller: Caller):
    prepared = await caller.use("create_booking", **TEN)
    caller.says_something()

    same = TEN | {"name": "ada example", "phone": "(312) 555-0123", "resource": "ann"}
    await caller.use("create_booking", confirmation_id=prepared["confirmation_id"], **same)

    assert caller.bookings() == [("confirmed", 16)]


async def test_a_changed_mind_cancels_the_earlier_read_back(caller: Caller):
    old = await caller.use("create_booking", **TEN)
    caller.says_something()
    await caller.use("create_booking", **(TEN | {"start_time": "11:00"}))
    caller.says_something()

    with pytest.raises(ToolError, match="no confirmation_id"):
        await caller.use("create_booking", confirmation_id=old["confirmation_id"])
    assert caller.bookings() == []


async def test_booking_can_be_moved_then_cancelled(caller: Caller):
    booked = await caller.agree("create_booking", **TEN)
    booking_id = booked["booking_id"]

    prepared = await caller.use(
        "reschedule_booking", booking_id=booking_id, day="2027-03-01", start_time="13:00"
    )
    assert prepared["details"]["now"]["starts"].endswith("10:00 AM")
    assert prepared["details"]["new"]["starts"].endswith("1:00 PM")
    caller.says_something()
    moved = await caller.use("reschedule_booking", confirmation_id=prepared["confirmation_id"])
    assert moved["status"] == "moved"
    assert caller.bookings() == [("confirmed", 19)]

    cancelled = await caller.agree("cancel_booking", booking_id=booking_id)
    assert cancelled["status"] == "cancelled"
    assert caller.bookings() == [("cancelled", 19)]


async def test_a_confirmation_cannot_be_used_by_another_tool(caller: Caller):
    booked = await caller.agree("create_booking", **TEN)
    prepared = await caller.use("cancel_booking", booking_id=booked["booking_id"])
    caller.says_something()

    with pytest.raises(ToolError, match="nothing waiting to be confirmed"):
        await caller.use("reschedule_booking", confirmation_id=prepared["confirmation_id"])
    with pytest.raises(ToolError, match="differ from what was read back"):
        await caller.use(
            "create_booking", confirmation_id=prepared["confirmation_id"], start_time="11:00"
        )
    assert caller.bookings() == [("confirmed", 16)]


async def test_bookings_cannot_be_changed_before_the_caller_is_verified(desk: Desk):
    booked = await Caller(desk).agree("create_booking", **TEN)
    stranger = Caller(desk)

    with pytest.raises(ToolError, match="name and phone number are needed first"):
        await stranger.use("cancel_booking", booking_id=booked["booking_id"])

    await stranger.agree(
        "create_booking",
        **(TEN | {"start_time": "13:00", "name": "Eve Other"}) | {"phone": "312 555 0199"},
    )
    with pytest.raises(ToolError, match="could not be found"):
        await stranger.use("cancel_booking", booking_id=booked["booking_id"])


async def test_a_taken_time_comes_with_other_times(desk: Desk):
    await Caller(desk).agree("create_booking", **(TEN | {"start_time": "09:00"}))

    with pytest.raises(ToolError) as error:
        await Caller(desk).use("create_booking", **(TEN | {"start_time": "09:00"}))

    assert "not available" in error.value.message
    assert "10:00 to 11:00" in error.value.message


async def test_late_changes_offer_a_person(caller: Caller):
    booked = await caller.agree("create_booking", **TEN)
    caller.desk.now = caller.desk.now.replace(day=28, hour=12)

    with pytest.raises(ToolError, match="Offer to pass the caller to a person"):
        await caller.use("cancel_booking", booking_id=booked["booking_id"])


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"phone": None}, "Still needed: phone"),
        ({"name": "", "day": ""}, "Still needed: day, name"),
        ({"start_time": "10:00Z"}, "without a timezone"),
        ({"start_time": "ten"}, "start_time: "),
        ({"details": {"extra": "x"}}, "extra: This detail is not collected"),
    ],
)
async def test_wrong_or_missing_details_are_explained(
    caller: Caller, change: dict[str, Any], message: str
):
    with pytest.raises(ToolError, match=message):
        await caller.use("create_booking", **(TEN | change))


async def test_extra_details_follow_the_config(
    database: Database, save_config: Callable[..., uuid.UUID], owner_engine: Any
):
    content = CONFIG | {"booking_fields": FIELDS}
    caller = Caller(Desk(database, save_config(content), owner_engine), content)

    schema = caller.tools["create_booking"].info.raw_schema["parameters"]["properties"]["details"]
    assert schema["properties"] == {
        "guests": {"type": ["integer", "null"], "description": "Required. Guests"},
        "gift": {"type": ["boolean", "null"], "description": "Optional. Gift"},
        "mood": {
            "type": ["string", "null"],
            "enum": ["Calm", "Lively", None],
            "description": "Optional. Mood",
        },
    }

    with pytest.raises(ToolError, match="guests: Still needed"):
        await caller.use("create_booking", **TEN, details={"mood": "Calm"})

    details = {"guests": 3, "gift": None, "mood": "calm"}
    booked = await caller.agree("create_booking", **TEN, details=details)
    assert booked["booking"]["details"] == {"Guests": 3, "Mood": "Calm"}


def test_a_business_without_extra_details_is_not_asked_for_them(caller: Caller):
    parameters = caller.tools["create_booking"].info.raw_schema["parameters"]

    assert "details" not in parameters["properties"]
