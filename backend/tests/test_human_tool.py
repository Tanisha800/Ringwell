"""Checks callback requests, and that an emergency stops all booking on the call."""

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from livekit.agents import llm
from livekit.agents.llm import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session

from desk import Desk
from factories import CONFIG
from ringwell.agent.human_tool import REASONS, build_human_tool
from ringwell.agent.tools import CallSession, build_read_tools
from ringwell.agent.write_tools import build_write_tools
from ringwell.config import BusinessConfig
from ringwell.db.models import Booking, CallbackRequest
from ringwell.services.call import CallState
from ringwell.services.handoff import HandoffReason

ADA = {"name": "Ada Example", "phone": "312 555 0123"}
TEN = {"service": "hour", "day": "2027-03-01", "start_time": "10:00", **ADA}


@pytest.fixture
def session(desk: Desk) -> CallSession:
    return CallSession(
        desk.database,
        desk.business_id,
        BusinessConfig.model_validate(CONFIG),
        call=CallState(caller_turns=1),
        clock=lambda: desk.now,
    )


def all_tools(session: CallSession) -> dict[str, llm.Tool]:
    tools = [*build_read_tools(session), *build_write_tools(session), build_human_tool(session)]
    return {tool.info.name: tool for tool in tools}


async def use(session: CallSession, tool: str, /, **arguments: Any) -> dict[str, Any]:
    return await all_tools(session)[tool](raw_arguments=arguments)


def saved(desk: Desk) -> list[tuple[str, str, str | None, str | None]]:
    with Session(desk.engine) as session:
        rows = session.scalars(select(CallbackRequest).order_by(CallbackRequest.id))
        return [(row.reason, row.summary, row.name, row.phone) for row in rows]


def test_the_agent_has_exactly_the_seven_planned_tools(session: CallSession):
    assert set(all_tools(session)) == {
        "get_services",
        "check_availability",
        "create_booking",
        "find_booking",
        "reschedule_booking",
        "cancel_booking",
        "request_human",
    }


def test_every_reason_is_explained():
    assert REASONS.keys() == set(HandoffReason)


async def test_a_callback_is_saved_without_verifying_the_caller(desk: Desk, session: CallSession):
    result = await use(
        session, "request_human", reason="caller_asked", summary=" Has a complaint. ", **ADA
    )

    assert result["status"] == "callback requested"
    assert saved(desk) == [("caller_asked", "Has a complaint.", "Ada Example", "+13125550123")]
    assert session.call.identity.customer_id is None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"name": None}, "A full name is needed"),
        ({"phone": None}, "phone number"),
        ({"phone": "555 0123"}, "area code"),
        ({"reason": "bored"}, "reason: "),
    ],
)
async def test_a_callback_needs_someone_to_call(
    desk: Desk, session: CallSession, change: dict[str, Any], message: str
):
    with pytest.raises(ToolError, match=message):
        await use(
            session,
            "request_human",
            **({"reason": "no_answer", "summary": "Question", **ADA} | change),
        )
    assert saved(desk) == []


async def test_asking_twice_on_one_call_updates_the_request(desk: Desk, session: CallSession):
    await use(session, "request_human", reason="no_answer", summary="First", **ADA)
    await use(session, "request_human", reason="caller_asked", summary="Both", **ADA)

    assert saved(desk) == [("caller_asked", "Both", "Ada Example", "+13125550123")]


@pytest.mark.parametrize("details", [{}, {"name": "", "phone": "12"}])
async def test_an_emergency_needs_no_details(
    desk: Desk, session: CallSession, details: dict[str, str]
):
    result = await use(session, "request_human", reason="emergency", **details)

    assert "local emergency services" in result["next_step"]
    assert saved(desk) == [("emergency", "", None, None)]


async def test_an_emergency_keeps_what_was_saved_earlier(desk: Desk, session: CallSession):
    await use(session, "request_human", reason="no_answer", summary="Question", **ADA)
    await use(session, "request_human", reason="emergency", summary="Smoke")
    await use(session, "request_human", reason="caller_asked", summary="Later", **ADA)

    assert saved(desk) == [("emergency", "Later", "Ada Example", "+13125550123")]


async def test_an_emergency_stops_every_other_tool_for_the_rest_of_the_call(
    desk: Desk, session: CallSession
):
    prepared = await use(session, "create_booking", **TEN)
    session.call.caller_spoke()
    await use(session, "request_human", reason="emergency", summary="Smoke")
    session.call.caller_spoke()

    # The caller had already heard the details, so only the lock stops this one.
    attempts = {"create_booking": {"confirmation_id": prepared["confirmation_id"]}}
    for name in all_tools(session).keys() - {"request_human"}:
        with pytest.raises(ToolError, match="local emergency services"):
            await use(session, name, **attempts.get(name, _valid_arguments(name)))
    assert desk.saved(Booking) == []


def _valid_arguments(tool: str) -> dict[str, Any]:
    match tool:
        case "check_availability":
            return {"service": "hour", "first_day": "2027-03-01"}
        case "find_booking":
            return ADA
        case "reschedule_booking" | "cancel_booking":
            return {"booking_id": str(uuid.uuid4())}
        case _:
            return {}


async def test_an_emergency_on_one_call_does_not_affect_another(desk: Desk, session: CallSession):
    await use(session, "request_human", reason="emergency", summary="Smoke")
    other = CallSession(desk.database, desk.business_id, session.config, clock=session.clock)

    assert (await use(other, "create_booking", **TEN))["status"] == "nothing has changed yet"


async def test_the_caller_is_told_to_get_help_even_if_saving_fails(session: CallSession):
    class BrokenDatabase:
        def business_session(self, business_id: uuid.UUID) -> None:
            raise OSError("offline")

    session.database = BrokenDatabase()

    with pytest.raises(ToolError, match="local emergency services"):
        await use(session, "request_human", reason="emergency", summary="Smoke")
    assert session.call.emergency

    session.call.emergency = False
    with pytest.raises(OSError, match="offline"):
        await use(session, "request_human", reason="caller_asked", summary="Help", **ADA)


async def test_one_business_cannot_see_anothers_requests(
    desk: Desk, session: CallSession, save_config: Callable[..., uuid.UUID]
):
    await use(session, "request_human", reason="caller_asked", summary="Private", **ADA)
    other = CONFIG | {"business": CONFIG["business"] | {"slug": "other"}}

    async with desk.database.business_session(save_config(other, CONFIG)) as transaction:
        assert (await transaction.scalars(select(CallbackRequest))).all() == []
