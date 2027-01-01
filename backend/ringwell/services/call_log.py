"""Saves the start and end of each call."""

from typing import Literal

from sqlalchemy import select, update

from ringwell.db.models import Call, CallbackRequest, PendingAction
from ringwell.services.call import CallState
from ringwell.services.context import BusinessContext
from ringwell.services.handoff import HandoffReason

type Channel = Literal["text", "voice"]

OUTCOMES = {"create": "booked", "reschedule": "moved", "cancel": "cancelled"}


async def start_call(context: BusinessContext, channel: Channel) -> CallState:
    call = Call(business_id=context.business_id, channel=channel, started_at=context.now)
    context.session.add(call)
    await context.session.flush()
    return CallState(call.id)


async def end_call(context: BusinessContext, call: CallState) -> str:
    """Save when the call ended and what came of it. Ending a call twice changes nothing.

    The outcome comes from what was saved during the call, not from what the LLM said.
    """
    outcome = await _find_outcome(context, call)
    await context.session.execute(
        update(Call)
        .where(
            Call.business_id == context.business_id,
            Call.id == call.call_id,
            Call.ended_at.is_(None),
        )
        .values(ended_at=context.now, outcome=outcome)
    )
    return outcome


async def _find_outcome(context: BusinessContext, call: CallState) -> str:
    """The most important result, because one call can have several."""
    reason = await context.session.scalar(
        select(CallbackRequest.reason).where(
            CallbackRequest.business_id == context.business_id,
            CallbackRequest.call_id == call.call_id,
        )
    )
    # The call remembers an emergency even if the request could not be saved.
    if call.emergency or reason == HandoffReason.EMERGENCY.value:
        return "emergency"
    if reason is not None:
        return "callback"
    last_action = await context.session.scalar(
        select(PendingAction.action)
        .where(
            PendingAction.business_id == context.business_id,
            PendingAction.call_id == call.call_id,
            PendingAction.used_at.is_not(None),
        )
        # IDs are in time order, which separates two changes at the same moment.
        .order_by(PendingAction.used_at.desc(), PendingAction.id.desc())
        .limit(1)
    )
    return OUTCOMES[last_action] if last_action else "no_change"
