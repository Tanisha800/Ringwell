"""Checks that the database follows the config files without losing history."""

import subprocess
import sys
import uuid
from datetime import UTC, datetime, time
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import ringwell
from factories import add, make_customer
from ringwell.config import BusinessConfig, load_configs
from ringwell.db.models import (
    Booking,
    Business,
    Resource,
    ResourceService,
    Service,
    WorkingHours,
)
from ringwell.db.sync import sync_configs

BUSINESSES = Path(ringwell.__file__).parents[2] / "businesses"


def make_config(**changes: Any) -> BusinessConfig:
    content = {
        "schema_version": 1,
        "business": {
            "slug": "example",
            "name": "Example",
            "greeting": "Hello.",
            "tone": "calm",
            "timezone": "America/Chicago",
            "currency": "USD",
            "phone_region": "US",
        },
        "hours": {"monday": [{"open": "09:00", "close": "17:00"}]},
        "services": [service("short"), service("long")],
        "resources": [resource("one", ["short", "long"]), resource("two", ["short"])],
        "policies": {
            "minimum_notice_minutes": 0,
            "cancellation_window_hours": 0,
            "max_days_ahead": 30,
        },
    }
    return BusinessConfig.model_validate(content | changes)


def service(key: str, minutes: int = 30) -> dict[str, Any]:
    return {"key": key, "name": key, "duration_minutes": minutes, "price": {"type": "free"}}


def resource(key: str, services: list[str], **changes: Any) -> dict[str, Any]:
    return {"key": key, "name": key, "type": "any", "services": services} | changes


def active_keys(session: Session, model: type[Service] | type[Resource]) -> set[str]:
    return set(session.scalars(select(model.key).where(model.active)))


def offered(session: Session) -> set[tuple[str, str]]:
    query = (
        select(Resource.key, Service.key)
        .join(ResourceService, ResourceService.resource_id == Resource.id)
        .join(Service, ResourceService.service_id == Service.id)
    )
    return {(resource_key, service_key) for resource_key, service_key in session.execute(query)}


def test_demo_businesses_are_saved_completely(session: Session):
    configs = load_configs(BUSINESSES)

    results = sync_configs(session, configs)

    assert {result.outcome for result in results} == {"created"}
    for config in configs:
        business = session.scalars(
            select(Business).where(Business.slug == config.business.slug)
        ).one()
        for model, items in ((Service, config.services), (Resource, config.resources)):
            keys = session.scalars(select(model.key).where(model.business_id == business.id))
            assert set(keys) == {item.key for item in items}
        # What was saved can be read back as exactly the same config.
        session.refresh(business)
        assert BusinessConfig.model_validate(business.config) == config


def test_syncing_again_changes_nothing(session: Session):
    def snapshot() -> list[tuple[Any, ...]]:
        rows: list[tuple[Any, ...]] = []
        for model in (Business, Service, Resource, ResourceService, WorkingHours):
            table = model.__table__
            rows += session.execute(select(table).order_by(*table.primary_key)).all()
        return rows

    sync_configs(session, [make_config()])
    before = snapshot()
    [result] = sync_configs(session, [make_config()])

    assert result.outcome == "unchanged"
    assert snapshot() == before


def test_changes_update_the_same_rows(session: Session):
    sync_configs(session, [make_config()])
    service_id = session.scalar(select(Service.id).where(Service.key == "long"))

    [result] = sync_configs(
        session, [make_config(services=[service("short"), service("long", minutes=90)])]
    )

    assert result.outcome == "updated"
    changed = session.scalars(select(Service).where(Service.key == "long")).one()
    assert (changed.id, changed.duration_minutes) == (service_id, 90)


def test_removed_items_are_deactivated_and_can_return(session: Session):
    sync_configs(session, [make_config()])
    ids = set(session.scalars(select(Resource.id)))

    smaller = make_config(services=[service("short")], resources=[resource("one", ["short"])])
    [result] = sync_configs(session, [smaller])

    assert result.removed == ["long", "two"]
    assert str(result) == "example: updated (deactivated long, two)"
    assert active_keys(session, Service) == {"short"}
    assert active_keys(session, Resource) == {"one"}
    assert offered(session) == {("one", "short")}

    sync_configs(session, [make_config()])

    assert active_keys(session, Resource) == {"one", "two"}
    assert set(session.scalars(select(Resource.id))) == ids


def test_bookings_survive_when_their_resource_is_removed(session: Session):
    sync_configs(session, [make_config()])
    business = session.scalars(select(Business)).one()
    end = datetime(2027, 3, 1, 16, tzinfo=UTC)
    booking = add(
        session,
        Booking(
            business_id=business.id,
            customer_id=make_customer(session, business).id,
            service_id=session.scalar(select(Service.id).where(Service.key == "short")),
            resource_id=session.scalar(select(Resource.id).where(Resource.key == "two")),
            starts_at=end.replace(hour=15),
            ends_at=end,
            blocked_until=end,
            idempotency_key=uuid.uuid4(),
        ),
    )

    sync_configs(session, [make_config(resources=[resource("one", ["short", "long"])])])

    session.refresh(booking)
    assert booking.status == "confirmed"
    assert session.get(Resource, booking.resource_id).active is False


def test_missing_business_is_deactivated_and_can_return(session: Session):
    other = make_config().model_dump(mode="json")
    other["business"]["slug"] = "other"
    both = [make_config(), BusinessConfig.model_validate(other)]
    sync_configs(session, both)

    results = sync_configs(session, both[:1])
    assert [str(result) for result in results] == ["example: unchanged", "other: deactivated"]
    assert set(session.scalars(select(Business.slug).where(Business.active))) == {"example"}

    results = sync_configs(session, both)
    assert [str(result) for result in results] == ["example: unchanged", "other: updated"]


def test_working_hours_are_replaced(session: Session):
    own_hours = {"monday": [{"open": "10:00", "close": "12:00"}]}
    sync_configs(session, [make_config()])

    sync_configs(
        session,
        [
            make_config(
                hours={"monday": [{"open": "09:00", "close": "18:00"}]},
                resources=[
                    resource("one", ["short", "long"], hours=own_hours),
                    resource("two", ["short"]),
                ],
            )
        ],
    )

    one = session.scalar(select(Resource.id).where(Resource.key == "one"))
    rows = session.execute(
        select(
            WorkingHours.resource_id, WorkingHours.weekday, WorkingHours.opens, WorkingHours.closes
        )
    )
    assert {tuple(row) for row in rows} == {
        (None, 0, time(9), time(18)),
        (one, 0, time(10), time(12)),
    }


@pytest.fixture
def run_sync(migrations: Any, monkeypatch: pytest.MonkeyPatch):
    """Run the real command against the test database."""
    monkeypatch.setenv("DB_NAME", "ringwell_test")

    def run(folder: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "ringwell.db.sync", str(folder)],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

    return run


def test_one_bad_file_stops_the_whole_sync(run_sync: Any, tmp_path: Path, session: Session):
    good = (BUSINESSES / "copper-fig.yaml").read_text()
    (tmp_path / "good.yaml").write_text(good)
    (tmp_path / "worse.yaml").write_text(good.replace("America/New_York", "Nowhere"))

    result = run_sync(tmp_path)

    assert result.returncode == 1
    assert "Nothing was changed" in result.stderr
    assert "business.timezone" in result.stderr
    assert session.scalar(select(func.count()).select_from(Business)) == 0


def test_command_saves_every_business(run_sync: Any, session: Session, delete_saved_rows: None):
    result = run_sync(BUSINESSES)

    assert result.returncode == 0, result.stderr
    assert "copper-fig: created" in result.stdout
    assert session.scalar(select(func.count()).select_from(Business)) == len(
        load_configs(BUSINESSES)
    )
