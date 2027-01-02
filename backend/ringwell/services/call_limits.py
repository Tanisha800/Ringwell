"""Limits on voice calls, because the demo is public and runs on free plans.

A caller needs a pass, and each pass is good for one call. LiveKit's own token is not enough,
because it can be used again until it expires.
"""

import math
import uuid
from datetime import datetime, timedelta

from sqlalchemy import Row, delete, func, insert, select, text, update

from ringwell.db.models import CallPass
from ringwell.services.context import BusinessContext
from ringwell.services.errors import TooManyCalls
from ringwell.settings import CallLimits

# How long a caller has to join after asking for a call.
TIME_TO_JOIN = timedelta(minutes=2)
# How long a call may run past its limit while the agent says goodbye.
TIME_TO_LEAVE = timedelta(minutes=1)
DAY = timedelta(days=1)

# Any fixed number works. It makes requests for a pass take turns.
LOCK = 2_201_001


async def issue_pass(context: BusinessContext, limits: CallLimits, visitor: str) -> uuid.UUID:
    """Allow one call, or raise TooManyCalls. The limits count calls to every business."""
    session, now = context.session, context.now
    # Otherwise requests at the same moment could all see the same free place.
    await session.execute(select(func.pg_advisory_xact_lock(LOCK)))
    recent = (
        await session.execute(
            text("SELECT * FROM recent_call_passes(:since) ORDER BY issued_at DESC"),
            {"since": now - DAY},
        )
    ).all()

    def check(calls: list[Row], most: int, period: timedelta, message: str) -> None:
        within = [item for item in calls if item.issued_at > now - period]
        if len(within) >= most:
            # When enough of them will be old enough for one more call.
            free_at = within[most - 1].issued_at + period
            raise TooManyCalls(message, math.ceil((free_at - now).total_seconds()))

    mine = [item for item in recent if item.visitor == visitor]
    check(
        mine,
        limits.max_per_visitor_per_hour,
        timedelta(hours=1),
        "You have reached the limit for calls from one place. Please try again later.",
    )
    check(
        recent, limits.max_per_day, DAY, "This demo has used its calls for today. Try again later."
    )
    busy = "All lines are busy. Please try again in a minute."
    check(recent, limits.max_per_minute, timedelta(minutes=1), busy)
    if sum(_is_active(item, limits, now) for item in recent) >= limits.max_at_once:
        raise TooManyCalls(busy, 60)

    # Nothing needs these any more, and they say who called.
    await session.execute(
        delete(CallPass).where(
            CallPass.business_id == context.business_id, CallPass.issued_at <= now - DAY
        )
    )
    return await session.scalar(
        insert(CallPass)
        .values(business_id=context.business_id, visitor=visitor, issued_at=now)
        .returning(CallPass.id)
    )


def _is_active(item: Row, limits: CallLimits, now: datetime) -> bool:
    if item.ended_at is not None:
        return False
    if item.answered_at is None:
        return item.issued_at > now - TIME_TO_JOIN
    # A call with no end has stopped if it is older than this, such as after a crash.
    return item.answered_at > now - timedelta(minutes=limits.max_minutes) - TIME_TO_LEAVE


async def use_pass(context: BusinessContext, pass_id: uuid.UUID) -> bool:
    """Start the call this pass is for. Returns False if it was used before or is too old."""
    used = await context.session.scalar(
        update(CallPass)
        .where(
            CallPass.business_id == context.business_id,
            CallPass.id == pass_id,
            CallPass.answered_at.is_(None),
            # The caller may join at the last moment, and the agent a little later.
            CallPass.issued_at > context.now - 2 * TIME_TO_JOIN,
        )
        .values(answered_at=context.now)
        .returning(CallPass.id)
    )
    return used is not None


async def end_pass(context: BusinessContext, pass_id: uuid.UUID) -> None:
    """Free the line for another caller."""
    await context.session.execute(
        update(CallPass)
        .where(
            CallPass.business_id == context.business_id,
            CallPass.id == pass_id,
            CallPass.ended_at.is_(None),
        )
        .values(ended_at=context.now)
    )
