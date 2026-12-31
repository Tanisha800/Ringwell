"""Copies business config files into the database: python -m ringwell.db.sync FOLDER

The files are the source of truth. Anything missing from them is deactivated, not
deleted, so existing bookings still make sense.
"""

import argparse
import hashlib
import json
import sys
import uuid
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ringwell.config import BusinessConfig, ConfigError, load_configs
from ringwell.db.models import Business, Resource, ResourceService, Service, WorkingHours
from ringwell.settings import DatabaseSettings

type OpeningRow = tuple[uuid.UUID | None, int, time, time]


@dataclass
class SyncResult:
    """What happened to one business."""

    slug: str
    outcome: Literal["created", "updated", "unchanged", "deactivated"]
    # Items that were active before this sync and are not any more.
    removed: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        details = f" (deactivated {', '.join(self.removed)})" if self.removed else ""
        return f"{self.slug}: {self.outcome}{details}"


def sync_configs(session: Session, configs: list[BusinessConfig]) -> list[SyncResult]:
    """Make the database match these configs. Pass every business, not only changed ones.

    The session must use the owner role. The caller commits, so either every business is
    updated or none is.
    """
    results = [_sync_business(session, config) for config in configs]

    slugs = [config.business.slug for config in configs]
    missing = select(Business).where(Business.active, Business.slug.not_in(slugs))
    for business in session.scalars(missing.order_by(Business.slug)):
        business.active = False
        results.append(SyncResult(business.slug, "deactivated"))

    session.flush()
    return results


def hash_config(content: dict[str, Any]) -> str:
    """Identify a config by its content. Comments and layout do not matter."""
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def _sync_business(session: Session, config: BusinessConfig) -> SyncResult:
    content = config.model_dump(mode="json")
    config_hash = hash_config(content)
    business = session.scalar(select(Business).where(Business.slug == config.business.slug))

    if business is None:
        business = Business(slug=config.business.slug)
        session.add(business)
        outcome = "created"
    elif business.config_hash == config_hash and business.active:
        outcome = "unchanged"
    else:
        outcome = "updated"

    business.name = config.business.name
    business.timezone = config.business.timezone
    business.config = content
    business.config_hash = config_hash
    business.active = True
    session.flush()  # A new business gets its ID here.

    services, removed_services = _sync_items(
        session,
        Service,
        business.id,
        {
            service.key: {
                "name": service.name,
                "duration_minutes": service.duration_minutes,
                "buffer_minutes": service.buffer_minutes,
                "price_type": service.price.type,
                "price_amount": service.price.amount,
            }
            for service in config.services
        },
    )
    resources, removed_resources = _sync_items(
        session,
        Resource,
        business.id,
        {
            resource.key: {
                "name": resource.name,
                "type": resource.type,
                "capacity": resource.capacity,
            }
            for resource in config.resources
        },
    )
    _sync_offered_services(session, business.id, config, services, resources)
    _sync_working_hours(session, business.id, config, resources)
    return SyncResult(business.slug, outcome, removed_services + removed_resources)


def _sync_items[Item: (Service, Resource)](
    session: Session, model: type[Item], business_id: uuid.UUID, wanted: dict[str, dict[str, Any]]
) -> tuple[dict[str, uuid.UUID], list[str]]:
    """Add, update and deactivate rows by key. Returns the IDs in use and the keys removed."""
    query = select(model).where(model.business_id == business_id).order_by(model.key)
    existing = {item.key: item for item in session.scalars(query)}

    removed = [key for key, item in existing.items() if item.active and key not in wanted]
    for key in removed:
        existing[key].active = False

    for key, values in wanted.items():
        if key not in existing:
            existing[key] = model(business_id=business_id, key=key)
            session.add(existing[key])
        for name, value in (values | {"active": True}).items():
            setattr(existing[key], name, value)
    session.flush()
    return {key: existing[key].id for key in wanted}, removed


def _sync_offered_services(
    session: Session,
    business_id: uuid.UUID,
    config: BusinessConfig,
    services: dict[str, uuid.UUID],
    resources: dict[str, uuid.UUID],
) -> None:
    wanted = {
        (resources[resource.key], services[service])
        for resource in config.resources
        for service in resource.services
    }
    query = select(ResourceService).where(ResourceService.business_id == business_id)
    existing = {(row.resource_id, row.service_id): row for row in session.scalars(query)}

    for pair in existing.keys() - wanted:
        session.delete(existing[pair])
    for resource_id, service_id in wanted - existing.keys():
        session.add(
            ResourceService(business_id=business_id, resource_id=resource_id, service_id=service_id)
        )


def _sync_working_hours(
    session: Session,
    business_id: uuid.UUID,
    config: BusinessConfig,
    resources: dict[str, uuid.UUID],
) -> None:
    # The business's own hours have no resource. A resource without hours follows them.
    schedules = {None: config.hours} | {
        resources[resource.key]: resource.hours for resource in config.resources if resource.hours
    }
    wanted: set[OpeningRow] = {
        (resource_id, weekday, period.open, period.close)
        for resource_id, hours in schedules.items()
        for weekday, (_, periods) in enumerate(hours.days())
        for period in periods
    }
    query = select(WorkingHours).where(WorkingHours.business_id == business_id)
    existing = {
        (row.resource_id, row.weekday, row.opens, row.closes): row for row in session.scalars(query)
    }

    for key in existing.keys() - wanted:
        session.delete(existing[key])
    # Delete first. Otherwise a new closing time would clash with the row it replaces.
    session.flush()
    for resource_id, weekday, opens, closes in wanted - existing.keys():
        session.add(
            WorkingHours(
                business_id=business_id,
                resource_id=resource_id,
                weekday=weekday,
                opens=opens,
                closes=closes,
            )
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ringwell.db.sync",
        description="Make the database match a folder of business config files. "
        "A business with no file in the folder is deactivated.",
    )
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder

    try:
        configs = load_configs(folder)
        settings = DatabaseSettings()
        engine = create_engine("postgresql+psycopg://", connect_args=settings.owner_connection())
        with Session(engine) as session, session.begin():
            results = sync_configs(session, configs)
    except ConfigError as error:
        print(f"Nothing was changed.\n{error}", file=sys.stderr)
        return 1
    except SQLAlchemyError as error:
        print(f"Nothing was changed. The database reported: {error}", file=sys.stderr)
        return 1

    print(*results, sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
