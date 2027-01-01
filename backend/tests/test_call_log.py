"""Checks what is saved about each call, and that saving never gets in the caller's way."""

import logging
from typing import Any

import pytest
from livekit.agents import Agent, AgentSession
from livekit.agents.llm import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session

from desk import Desk
from fake_llm import FakeLLM, ToolCall
from ringwell.agent import tools
from ringwell.agent.call_session import CallSession
from ringwell.agent.human_tool import build_human_tool
from ringwell.agent.tools import build_read_tools
from ringwell.agent.write_tools import build_write_tools
from ringwell.db import models
from ringwell.db.models import Booking, Call, TranscriptTurn

ADA = {"name": "Ada Example", "phone": "312 555 0123"}
TEN = {"service": "hour", "day": "2027-03-01", "start_time": "10:00", **ADA}


@pytest.fixture
async def session(desk: Desk) -> CallSession:
    return await desk.open_session()


def all_tools(session: CallSession) -> list[Any]:
    return [*build_read_tools(session), *build_write_tools(session), build_human_tool(session)]


async def use(session: CallSession, tool: str, /, **arguments: Any) -> dict[str, Any]:
    [chosen] = [item for item in all_tools(session) if item.info.name == tool]
    return await chosen(raw_arguments=arguments)


async def book(session: CallSession, **changes: Any) -> str:
    prepared = await use(session, "create_booking", **(TEN | changes))
    session.call.caller_spoke()
    booked = await use(session, "create_booking", confirmation_id=prepared["confirmation_id"])
    return booked["booking_id"]


def saved[Row: (Call, TranscriptTurn, models.ToolCall)](desk: Desk, model: type[Row]) -> list[Row]:
    with Session(desk.engine) as session:
        return list(session.scalars(select(model).order_by(model.id)))


class ConfirmingLLM(FakeLLM):
    """Passes on the confirmation_id it was given, as a real model does."""

    def chat(self, *, chat_ctx: Any, **options: Any) -> Any:
        if self.unused_replies and self.unused_replies[0] == "CONFIRM":
            [output] = [item for item in chat_ctx.items if item.type == "function_call_output"]
            confirmation_id = output.output.split("'confirmation_id': '")[1].split("'")[0]
            arguments = {"confirmation_id": confirmation_id}
            self.unused_replies[0] = ToolCall("create_booking", arguments)
        return super().chat(chat_ctx=chat_ctx, **options)


async def test_a_whole_booking_conversation_is_saved_in_order(desk: Desk):
    session = await CallSession.start(
        desk.database, desk.business_id, "text", clock=lambda: desk.now
    )
    fake = ConfirmingLLM(
        [ToolCall("create_booking", TEN), "Monday at ten. Right?", "CONFIRM", "You are booked."]
    )

    async with AgentSession(llm=fake) as conversation:
        session.follow(conversation)
        await conversation.start(Agent(instructions="Help.", tools=all_tools(session)))
        await conversation.say("Hello.")
        await conversation.run(user_input="Monday at ten, please.")
        await conversation.run(user_input="Yes.")
    outcome = await session.end()

    # The second step needs the caller's turn to have been counted from the conversation.
    assert outcome == "booked"
    assert len(desk.saved(Booking)) == 1

    turns = [(row.position, row.speaker, row.text) for row in saved(desk, TranscriptTurn)]
    used = [(row.position, row.name, row.result["status"]) for row in saved(desk, models.ToolCall)]
    assert sorted(turns + used) == [
        (1, "agent", "Hello."),
        (2, "caller", "Monday at ten, please."),
        (3, "create_booking", "nothing has changed yet"),
        (4, "agent", "Monday at ten. Right?"),
        (5, "caller", "Yes."),
        (6, "create_booking", "booked"),
        (7, "agent", "You are booked."),
    ]

    [call] = saved(desk, Call)
    assert (call.channel, call.outcome) == ("text", "booked")
    assert call.ended_at is not None


async def test_a_refused_tool_call_is_saved_with_its_reason(desk: Desk, session: CallSession):
    for arguments in ({"service": "unknown", "first_day": "2027-03-01"}, {"wrong": 1}):
        with pytest.raises(ToolError):
            await use(session, "check_availability", **arguments)
    await session.recorder.finish()

    refused, invalid = saved(desk, models.ToolCall)
    assert (refused.succeeded, invalid.succeeded) == (False, False)
    assert refused.result == {"error": "That service is not available."}
    assert "first_day: Field required" in invalid.result["error"]
    assert invalid.arguments == {"wrong": 1}


async def test_an_unexpected_error_is_saved_without_its_details(
    desk: Desk, session: CallSession, monkeypatch: pytest.MonkeyPatch
):
    async def fail(*_arguments: Any, **_options: Any) -> None:
        raise RuntimeError("internal detail")

    monkeypatch.setattr(tools, "check_availability", fail)
    with pytest.raises(RuntimeError):
        await use(session, "check_availability", service="hour", first_day="2027-03-01")
    await session.recorder.finish()

    [row] = saved(desk, models.ToolCall)
    assert row.result == {"error": "RuntimeError"}


async def test_a_failed_save_does_not_stop_the_call_or_log_what_was_said(
    desk: Desk, session: CallSession, caplog: pytest.LogCaptureFixture
):
    # PostgreSQL cannot store this character, so saving this turn fails.
    with caplog.at_level(logging.ERROR):
        session.recorder.record_turn("caller", "My number is 312 555 0123 \x00")
        await book(session)
        session.recorder.record_turn("agent", "Booked.")
        outcome = await session.end()

    assert outcome == "booked"
    assert [row.text for row in saved(desk, TranscriptTurn)] == ["Booked."]
    assert "Could not save a row in transcript_turns" in caplog.text
    assert "555" not in caplog.text


async def test_outcome_is_the_last_change(desk: Desk, session: CallSession):
    booking_id = await book(session)
    prepared = await use(session, "cancel_booking", booking_id=booking_id)
    session.call.caller_spoke()
    await use(session, "cancel_booking", confirmation_id=prepared["confirmation_id"])

    assert await session.end() == "cancelled"


async def test_outcome_is_no_change_when_nothing_was_confirmed(session: CallSession):
    await use(session, "create_booking", **TEN)

    assert await session.end() == "no_change"


@pytest.mark.parametrize(
    ("reason", "outcome"), [("caller_asked", "callback"), ("emergency", "emergency")]
)
async def test_needing_a_person_matters_more_than_a_booking(
    session: CallSession, reason: str, outcome: str
):
    await book(session)
    await use(session, "request_human", reason=reason, summary="Help", **ADA)

    assert await session.end() == outcome


async def test_ending_twice_keeps_the_first_end(desk: Desk, session: CallSession):
    await session.end()
    [first] = saved(desk, Call)
    desk.now = desk.now.replace(hour=20)
    await session.end()

    [second] = saved(desk, Call)
    assert second.ended_at == first.ended_at


async def test_blank_messages_are_not_turns(session: CallSession):
    async with AgentSession(llm=FakeLLM(["Sorry?"])) as conversation:
        session.follow(conversation)
        before = session.call.caller_turns
        await conversation.start(Agent(instructions="Help."))
        await conversation.run(user_input="  ")
    await session.end()

    assert session.call.caller_turns == before
