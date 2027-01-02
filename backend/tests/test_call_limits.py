"""Checks the limits on voice calls, including many requests at the same moment."""

import asyncio
import copy
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from desk import Desk
from factories import CONFIG
from ringwell.db.models import CallPass
from ringwell.db.session import Database
from ringwell.services.call_limits import end_pass, issue_pass, use_pass
from ringwell.services.errors import TooManyCalls
from ringwell.settings import CallLimits

MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)


def limits(**changes: int) -> CallLimits:
    """High enough to stay out of the way, except for the limit being tested."""
    high = {
        "max_at_once": 1000,
        "max_per_minute": 1000,
        "max_per_visitor_per_hour": 1000,
        "max_per_day": 1000,
    }
    return CallLimits(_env_file=None, **(high | changes))


async def ask(desk: Desk, allowed: CallLimits, visitor: str = "one") -> uuid.UUID:
    return await desk.run(lambda context: issue_pass(context, allowed, visitor))


@pytest.mark.parametrize(
    ("limit", "period"),
    [
        ("max_per_minute", MINUTE),
        ("max_per_visitor_per_hour", HOUR),
        ("max_per_day", timedelta(days=1)),
    ],
)
async def test_calls_are_limited_in_each_period(desk: Desk, limit: str, period: timedelta):
    allowed = limits(**{limit: 2})
    await ask(desk, allowed)
    desk.now += period / 4
    await ask(desk, allowed)

    with pytest.raises(TooManyCalls) as refused:
        await ask(desk, allowed)
    # A place is free when the first call is old enough, and not a second earlier.
    wait = timedelta(seconds=refused.value.retry_after_seconds)
    assert wait == period * 3 / 4
    desk.now += wait - timedelta(seconds=1)
    with pytest.raises(TooManyCalls):
        await ask(desk, allowed)
    desk.now += timedelta(seconds=1)
    await ask(desk, allowed)


async def test_one_visitor_does_not_use_up_anothers_calls(desk: Desk):
    allowed = limits(max_per_visitor_per_hour=1)
    await ask(desk, allowed, "one")

    await ask(desk, allowed, "two")
    with pytest.raises(TooManyCalls, match="from one place"):
        await ask(desk, allowed, "one")


async def test_a_line_is_free_again_when_a_call_ends(desk: Desk):
    allowed = limits(max_at_once=1)
    pass_id = await ask(desk, allowed)
    assert await desk.run(lambda context: use_pass(context, pass_id))
    desk.now += 3 * MINUTE
    with pytest.raises(TooManyCalls, match="busy"):
        await ask(desk, allowed)

    await desk.run(lambda context: end_pass(context, pass_id))
    await ask(desk, allowed)


async def test_a_call_that_never_started_or_ended_does_not_hold_the_line(desk: Desk):
    allowed = limits(max_at_once=1, max_minutes=5)
    await ask(desk, allowed)
    desk.now += 2 * MINUTE
    pass_id = await ask(desk, allowed)
    await desk.run(lambda context: use_pass(context, pass_id))

    # As if the server stopped during the call.
    desk.now += 6 * MINUTE
    await ask(desk, allowed)


async def test_a_pass_works_once_and_not_for_long(desk: Desk):
    used, old = await ask(desk, limits()), await ask(desk, limits())

    assert await desk.run(lambda context: use_pass(context, used))
    assert not await desk.run(lambda context: use_pass(context, used))
    desk.now += 5 * MINUTE
    assert not await desk.run(lambda context: use_pass(context, old))


async def test_requests_at_the_same_moment_cannot_pass_the_limit(desk: Desk):
    allowed = limits(max_per_day=3)
    results = await asyncio.gather(
        *(ask(desk, allowed, f"visitor {number}") for number in range(12)), return_exceptions=True
    )

    assert sum(isinstance(item, uuid.UUID) for item in results) == 3
    assert sum(isinstance(item, TooManyCalls) for item in results) == 9


async def test_limits_cover_all_businesses_together(
    database: Database, save_config: Callable[..., uuid.UUID], owner_engine: Engine
):
    other: dict[str, Any] = copy.deepcopy(CONFIG)
    other["business"] |= {"slug": "other", "name": "Other"}
    first = Desk(database, save_config(CONFIG, other), owner_engine)
    second = Desk(database, save_config(other, CONFIG), owner_engine)
    pass_id = await ask(first, limits(max_per_day=1))

    with pytest.raises(TooManyCalls):
        await ask(second, limits(max_per_day=1))
    # One business still cannot use another's pass.
    assert not await second.run(lambda context: use_pass(context, pass_id))


async def test_old_passes_are_deleted(desk: Desk, owner_engine: Engine):
    await ask(desk, limits())
    desk.now += timedelta(days=1)
    await ask(desk, limits())

    with Session(owner_engine) as session:
        assert session.scalar(select(func.count()).select_from(CallPass)) == 1


def test_the_count_is_only_for_the_app(session: Session):
    allowed = session.scalar(
        text(
            "SELECT has_function_privilege('public', 'recent_call_passes(timestamptz)', 'EXECUTE')"
        )
    )
    assert allowed is False
