"""Checks the tools that look things up, called the way an LLM calls them."""

import asyncio
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from livekit.agents import Agent, AgentSession
from livekit.agents.llm import ToolError

from desk import Desk
from factories import CONFIG
from fake_llm import FakeLLM, ToolCall
from ringwell.agent.prompt import build_instructions
from ringwell.agent.tools import NO_SLOTS, CallSession, build_read_tools
from ringwell.config import BusinessConfig, load_configs
from ringwell.db.session import Database
from ringwell.services import customers
from ringwell.services.availability import NoSlotsReason
from ringwell.services.call import CallState

ADA = {"name": "Ada Example", "phone": "312 555 0123"}
MONDAY = "2027-03-01"


def open_session(desk: Desk, config: dict[str, Any] = CONFIG) -> CallSession:
    return CallSession(
        desk.database,
        desk.business_id,
        BusinessConfig.model_validate(config),
        clock=lambda: desk.now,
    )


async def use(session: CallSession, name: str, /, **arguments: Any) -> dict[str, Any]:
    [tool] = [tool for tool in build_read_tools(session) if tool.info.name == name]
    return await tool(raw_arguments=arguments)


def schemas(config: BusinessConfig) -> dict[str, dict[str, Any]]:
    """What the LLM is told about each tool. No database is needed for this."""
    session = CallSession(None, uuid.uuid4(), config)
    return {
        tool.info.name: tool.info.raw_schema["parameters"] for tool in build_read_tools(session)
    }


def test_no_tool_lets_the_llm_choose_the_business_call_or_time():
    arguments = {
        name
        for schema in schemas(BusinessConfig.model_validate(CONFIG)).values()
        for name in schema["properties"]
    }

    assert arguments == {"service", "first_day", "last_day", "resource", "name", "phone"}


def test_each_business_gets_tools_that_match_its_config():
    for config in load_configs(Path(__file__).parents[2] / "businesses"):
        schema = schemas(config)["check_availability"]
        needs_size = any(field.matches_capacity for field in config.booking_fields)

        assert schema["properties"]["service"]["enum"] == [item.key for item in config.services]
        assert ("group_size" in schema["properties"]) == needs_size
        assert ("group_size" in schema["required"]) == needs_size


async def test_services_come_with_prices_in_words(
    database: Database, save_config: Callable[..., uuid.UUID]
):
    prices = [
        {"type": "fixed", "amount": "55.00"},
        {"type": "from", "amount": "140.00"},
        {"type": "free"},
        {"type": "on_request"},
    ]
    keys = ["a", "b", "c", "d"]
    content = CONFIG | {
        "services": [
            {"key": key, "name": key.upper(), "duration_minutes": 60, "price": price}
            for key, price in zip(keys, prices, strict=True)
        ],
        "resources": [{"key": "ann", "name": "Ann", "type": "any", "services": keys}],
    }
    config = BusinessConfig.model_validate(content)
    result = await use(CallSession(database, save_config(content), config), "get_services")

    assert [service["price"] for service in result["services"]] == [
        "55.00 USD",
        "starts at 140.00 USD",
        "free",
        "no set price, a person must quote it",
    ]
    assert result["services"][0] == {
        "service": "a",
        "name": "A",
        "minutes": 60,
        "price": "55.00 USD",
        "provided_by": [{"resource": "ann", "name": "Ann"}],
    }


async def test_free_times_are_grouped_into_local_ranges(desk: Desk, call: CallState):
    await desk.book(call, resource_key="ann")

    result = await use(open_session(desk), "check_availability", service="hour", first_day=MONDAY)

    assert "every 60 minutes" in result["how_to_read"]
    assert result["days"] == [
        {
            "date": MONDAY,
            "day": "Monday, March 1, 2027",
            "free_start_times": [
                {"resource": "ann", "name": "Ann", "from_to": ["09:00", "11:00", "13:00 to 14:00"]},
                {"resource": "bob", "name": "Bob", "from_to": ["10:00 to 11:00"]},
            ],
        }
    ]


async def test_days_without_times_say_why(desk: Desk):
    result = await use(
        open_session(desk),
        "check_availability",
        service="hour",
        first_day="2027-03-08",
        last_day="2027-03-10",
        resource="bob",
    )

    assert [day["no_times_because"] for day in result["days"]] == [
        "closed for a holiday",
        "open, but nobody or nothing suitable is available on this day",
        "closed on this day",
    ]


def test_every_reason_has_words():
    assert NO_SLOTS.keys() == set(NoSlotsReason)


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"service": "unknown"}, "That service is not available"),
        ({"first_day": "next Monday"}, "first_day: "),
        ({"last_day": "2027-03-15"}, "at most 14 days"),
        ({"last_day": "2027-02-27"}, "at a time"),
        ({"business_id": str(uuid.uuid4())}, "business_id: "),
    ],
)
async def test_wrong_arguments_are_explained(desk: Desk, arguments: dict[str, str], message: str):
    values = {"service": "hour", "first_day": MONDAY} | arguments

    with pytest.raises(ToolError, match=message):
        await use(open_session(desk), "check_availability", **values)


async def test_a_verified_caller_hears_about_their_booking(desk: Desk, call: CallState):
    booked = await desk.book(call)
    session = open_session(desk)

    result = await use(session, "find_booking", **ADA)

    assert result == {
        "caller_verified": True,
        "upcoming_bookings": [
            {
                "booking_id": str(booked.booking_id),
                "service": "Hour",
                "with": "Ann",
                "starts": "Monday, March 1, 2027 at 10:00 AM",
                "details": {},
            }
        ],
    }
    assert session.call.identity.customer_id is not None


async def test_a_wrong_name_and_an_unknown_number_get_the_same_answer(desk: Desk, call: CallState):
    await desk.book(call)
    session = open_session(desk)

    messages = []
    for wrong in ({"name": "Eve Other"}, {"phone": "312 555 0199"}):
        with pytest.raises(ToolError) as error:
            await use(session, "find_booking", **(ADA | wrong))
        messages.append(error.value.message)

    assert messages[0] == messages[1]
    assert "could not be matched" in messages[0]
    assert session.call.identity.customer_id is None


async def test_guesses_sent_together_still_count_towards_the_limit(
    desk: Desk, call: CallState, monkeypatch: pytest.MonkeyPatch
):
    await desk.book(call)
    find_by_phone = customers._find_by_phone

    async def find_slowly(*arguments: Any) -> Any:
        # Long enough for every guess to get past the attempt check, if they ran together.
        await asyncio.sleep(0.2)
        return await find_by_phone(*arguments)

    monkeypatch.setattr(customers, "_find_by_phone", find_slowly)
    session = open_session(desk)
    guesses = [ADA | {"name": f"Guess {letter}"} for letter in "abcdefgh"]

    # The last one is right, but it comes after too many wrong ones.
    results = await asyncio.gather(
        *(use(session, "find_booking", **guess) for guess in [*guesses, ADA]),
        return_exceptions=True,
    )

    assert all(isinstance(result, ToolError) for result in results)
    assert sum("could not be matched" in result.message for result in results) == 3
    assert "Offer to pass the caller to a person" in results[-1].message


async def test_one_business_cannot_find_anothers_booking(
    desk: Desk, call: CallState, save_config: Callable[..., uuid.UUID]
):
    await desk.book(call)
    other = CONFIG | {"business": CONFIG["business"] | {"slug": "other"}}
    session = open_session(desk, other)
    session.business_id = save_config(other, CONFIG)

    with pytest.raises(ToolError, match="could not be matched"):
        await use(session, "find_booking", **ADA)


async def test_an_agent_can_use_the_tools_in_a_conversation(desk: Desk):
    session = open_session(desk)
    fake = FakeLLM(
        [
            ToolCall("check_availability", {"service": "hour", "first_day": "soon"}),
            ToolCall("check_availability", {"service": "hour", "first_day": "2027-03-02"}),
            "I have nine or ten on Tuesday.",
        ]
    )
    agent = Agent(
        instructions=build_instructions(session.config, desk.now), tools=build_read_tools(session)
    )

    async with AgentSession(llm=fake) as conversation:
        await conversation.start(agent)
        result = await conversation.run(user_input="Anything on Tuesday?")

    outputs = [event.item for event in result.events if event.type == "function_call_output"]
    assert [output.is_error for output in outputs] == [True, False]
    assert "first_day" in outputs[0].output
    assert "09:00 to 10:00" in outputs[1].output
    assert fake.unused_replies == []
