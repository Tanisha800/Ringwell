"""The tool that asks for a person, and stops all booking in an emergency."""

from typing import Any

from livekit.agents import llm

from ringwell.agent.call_session import CallSession
from ringwell.agent.tools import EMERGENCY_ADVICE, Arguments, build_tool
from ringwell.services.context import BusinessContext
from ringwell.services.handoff import HandoffReason, request_callback

REASONS = {
    HandoffReason.CALLER_ASKED: "the caller asked for a person",
    HandoffReason.BUSINESS_RULE: "your instructions say to offer a person for this",
    HandoffReason.NOT_VERIFIED: "the caller's details could not be matched",
    HandoffReason.CHANGE_TOO_LATE: "it is too late to change the booking",
    HandoffReason.NO_ANSWER: "you do not have the answer or cannot do it",
    HandoffReason.EMERGENCY: "someone may be in danger",
}


class _RequestHumanArguments(Arguments):
    reason: HandoffReason
    summary: str | None = None
    name: str | None = None
    phone: str | None = None


def build_human_tool(session: CallSession) -> llm.Tool:
    reasons = "; ".join(f"{reason.value}: {meaning}" for reason, meaning in REASONS.items())
    return build_tool(
        session,
        "request_human",
        "Ask for a person to call the caller back. Calls cannot be transferred. First offer this "
        "and get the caller's name and phone number. In an emergency, call it at once without "
        "asking for anything.",
        _RequestHumanArguments,
        _request_human,
        {
            "reason": {
                "type": "string",
                "enum": [reason.value for reason in HandoffReason],
                "description": reasons,
            },
            "summary": {
                "type": "string",
                "description": "One or two sentences for the person who will call back: what the "
                "caller needs and what has been tried.",
            },
            "name": {"type": ["string", "null"], "description": "The caller's full name."},
            "phone": {"type": ["string", "null"], "description": "The caller's phone number."},
        },
        ["reason", "summary"],
        before=_stop_booking_in_an_emergency,
    )


def _stop_booking_in_an_emergency(session: CallSession, arguments: _RequestHumanArguments) -> None:
    """Runs before the database is used, so booking stops even if saving the request fails."""
    if arguments.reason == HandoffReason.EMERGENCY:
        session.call.emergency = True


async def _request_human(
    session: CallSession, context: BusinessContext, arguments: _RequestHumanArguments
) -> dict[str, Any]:
    await request_callback(
        context,
        session.call,
        reason=arguments.reason,
        summary=arguments.summary or "",
        name=arguments.name,
        phone=arguments.phone,
    )
    if session.call.emergency:
        return {"status": "emergency reported", "next_step": EMERGENCY_ADVICE}
    return {
        "status": "callback requested",
        "next_step": "Tell the caller that a person will call them back. Do not say when.",
    }
