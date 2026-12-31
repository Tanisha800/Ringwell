"""The shared confirmation step. Every booking, change or cancellation goes through it."""

import uuid
from datetime import timedelta
from typing import Any, Literal

from sqlalchemy import select, update

from ringwell.db.models import PendingAction
from ringwell.services.call import CallState
from ringwell.services.context import BusinessContext
from ringwell.services.errors import (
    CallerHasNotReplied,
    ConfirmationExpired,
    PendingActionNotFound,
)

CONFIRMATION_LIFETIME = timedelta(minutes=10)

type Action = Literal["create", "reschedule", "cancel"]


async def save_pending_action(
    context: BusinessContext,
    call: CallState,
    action: Action,
    details: dict[str, Any],
    booking_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Hold the details until the caller agrees.

    This replaces anything still waiting on this call, so a caller who changes their mind
    cannot confirm the old version.
    """
    await context.session.execute(
        update(PendingAction)
        .where(
            PendingAction.business_id == context.business_id,
            PendingAction.call_id == call.call_id,
            PendingAction.used_at.is_(None),
            PendingAction.expires_at > context.now,
        )
        .values(expires_at=context.now)
    )
    pending = PendingAction(
        business_id=context.business_id,
        call_id=call.call_id,
        action=action,
        details=details,
        prepared_at_turn=call.caller_turns,
        expires_at=context.now + CONFIRMATION_LIFETIME,
        booking_id=booking_id,
    )
    context.session.add(pending)
    await context.session.flush()
    return pending.id


async def lock_pending_action(
    context: BusinessContext, call: CallState, pending_id: uuid.UUID, action: Action
) -> PendingAction:
    """Load an action from this call. A second attempt waits here until the first ends.

    Check used_at first: if it is set, return the earlier result and change nothing.
    """
    pending = await context.session.scalar(
        select(PendingAction)
        .where(
            PendingAction.business_id == context.business_id,
            PendingAction.call_id == call.call_id,
            PendingAction.id == pending_id,
            PendingAction.action == action,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if pending is None:
        raise PendingActionNotFound("There is nothing waiting to be confirmed")
    return pending


def check_can_confirm(context: BusinessContext, call: CallState, pending: PendingAction) -> None:
    """Refuse an old action, or one the caller has not had a chance to answer."""
    if pending.expires_at <= context.now:
        raise ConfirmationExpired("Those details are no longer waiting for confirmation")
    if call.caller_turns <= pending.prepared_at_turn:
        raise CallerHasNotReplied("Read the details back and wait for the caller to answer")


async def mark_used(
    context: BusinessContext, pending: PendingAction, booking_id: uuid.UUID
) -> None:
    pending.used_at = context.now
    pending.booking_id = booking_id
    await context.session.flush()
