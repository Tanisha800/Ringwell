"""Checks days when the clocks change.

In Chicago in 2027, 02:00 to 03:00 does not exist on Sunday 14 March, and 01:00 to 02:00
happens twice on Sunday 7 November.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine

from desk import CHICAGO, Desk
from factories import CONFIG
from ringwell.db.session import Database
from ringwell.services.availability import NoSlotsReason, Slot, check_availability
from ringwell.services.call import CallState
from ringwell.services.errors import SlotNotAvailable

SPRING = date(2027, 3, 14)
AUTUMN = date(2027, 11, 7)

type MakeDesk = Callable[..., Desk]


@pytest.fixture
def make_desk(
    database: Database, save_config: Callable[..., uuid.UUID], owner_engine: Engine
) -> MakeDesk:
    """A business that opens at weekends, with the clock set shortly before the change."""

    def make(
        now: datetime,
        opens: str = "00:00",
        closes: str = "06:00",
        timezone: str = "America/Chicago",
    ) -> Desk:
        period = [{"open": opens, "close": closes}]
        content: dict[str, Any] = CONFIG | {
            "business": CONFIG["business"] | {"timezone": timezone},
            "hours": {"saturday": period, "sunday": period},
            "services": CONFIG["services"][:1],
            "resources": [CONFIG["resources"][0] | {"services": ["hour"]}],
        }
        desk = Desk(database, save_config(content), owner_engine)
        desk.now = now
        return desk

    return make


async def slots_on(desk: Desk, day: date) -> list[Slot]:
    [result] = await desk.run(lambda c: check_availability(c, service_key="hour", first_day=day))
    return result.slots


def local_times(slots: list[Slot], timezone: str = "America/Chicago") -> list[str]:
    return [f"{slot.starts_at.astimezone(ZoneInfo(timezone)):%H:%M}" for slot in slots]


async def test_same_local_time_is_a_different_moment_after_the_change(make_desk: MakeDesk):
    desk = make_desk(datetime(2027, 3, 10, tzinfo=UTC), opens="09:00", closes="10:00")

    [saturday] = await slots_on(desk, SPRING - timedelta(days=1))
    [sunday] = await slots_on(desk, SPRING)

    assert saturday.starts_at == datetime(2027, 3, 13, 15, tzinfo=UTC)
    assert sunday.starts_at == datetime(2027, 3, 14, 14, tzinfo=UTC)
    assert local_times([saturday, sunday]) == ["09:00", "09:00"]


async def test_timezone_without_clock_changes_stays_the_same(make_desk: MakeDesk):
    desk = make_desk(
        datetime(2027, 3, 10, tzinfo=UTC),
        opens="09:00",
        closes="10:00",
        timezone="America/Phoenix",
    )

    [saturday] = await slots_on(desk, SPRING - timedelta(days=1))
    [sunday] = await slots_on(desk, SPRING)

    assert sunday.starts_at - saturday.starts_at == timedelta(hours=24)


async def test_missing_hour_is_never_offered(make_desk: MakeDesk):
    slots = await slots_on(make_desk(datetime(2027, 3, 10, tzinfo=UTC)), SPRING)

    assert local_times(slots) == ["00:00", "01:00", "03:00", "04:00", "05:00"]
    assert {slot.ends_at - slot.starts_at for slot in slots} == {timedelta(hours=1)}


async def test_repeated_hour_is_offered_twice(make_desk: MakeDesk):
    slots = await slots_on(make_desk(datetime(2027, 11, 1, tzinfo=UTC)), AUTUMN)

    assert local_times(slots) == ["00:00", "01:00", "01:00", "02:00", "03:00", "04:00", "05:00"]
    assert len({slot.starts_at for slot in slots}) == 7


async def test_time_that_does_not_exist_is_refused_not_moved(make_desk: MakeDesk):
    desk = make_desk(datetime(2027, 3, 10, tzinfo=UTC))

    with pytest.raises(SlotNotAvailable) as caught:
        await desk.prepare(CallState(), starts_at=datetime(2027, 3, 14, 2))

    assert caught.value.day is not None
    assert "03:00" in local_times(caught.value.day.slots)


async def test_repeated_time_means_the_first_one(make_desk: MakeDesk):
    desk = make_desk(datetime(2027, 11, 1, tzinfo=UTC))

    prepared = await desk.prepare(CallState(), starts_at=datetime(2027, 11, 7, 1))

    assert prepared.details.starts_at == datetime(2027, 11, 7, 6, tzinfo=UTC)


@pytest.mark.parametrize("timezone", [UTC, CHICAGO], ids=["UTC", "local"])
async def test_notice_period_counts_real_hours(
    save_config: Callable[..., uuid.UUID], make_desk: MakeDesk, timezone: Any
):
    """Four hours after 00:30 is 05:30, not 04:30, because an hour is skipped."""
    midnight_thirty = datetime(2027, 3, 14, 6, 30, tzinfo=UTC).astimezone(timezone)
    desk = make_desk(midnight_thirty, closes="08:00")
    policies = CONFIG["policies"] | {"minimum_notice_minutes": 240}
    period = [{"open": "00:00", "close": "08:00"}]
    save_config(
        CONFIG
        | {
            "hours": {"sunday": period},
            "services": CONFIG["services"][:1],
            "resources": [CONFIG["resources"][0] | {"services": ["hour"]}],
            "policies": policies,
        }
    )

    assert local_times(await slots_on(desk, SPRING)) == ["06:00", "07:00"]


async def test_day_after_the_change_is_still_tomorrow(make_desk: MakeDesk):
    # 23:30 on Saturday in Chicago. Sunday has only 23 hours.
    desk = make_desk(datetime(2027, 3, 14, 5, 30, tzinfo=UTC))
    [saturday, sunday] = await desk.run(
        lambda c: check_availability(
            c, service_key="hour", first_day=SPRING - timedelta(days=1), last_day=SPRING
        )
    )

    assert saturday.reason is NoSlotsReason.TOO_SOON
    # Two hours' notice from 23:30 is 01:30, so 01:00 is too soon and 02:00 does not exist.
    assert local_times(sunday.slots) == ["03:00", "04:00", "05:00"]
