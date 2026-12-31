"""What every service needs to know about the business it is working for."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Self
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ringwell.config import BusinessConfig
from ringwell.db.models import Business
from ringwell.services.errors import BusinessNotFound


@dataclass(frozen=True)
class BusinessContext:
    session: AsyncSession
    business_id: uuid.UUID
    config: BusinessConfig
    # Passed in, not read from the clock, so tests can choose the date.
    now: datetime

    @classmethod
    async def load(cls, session: AsyncSession, business_id: uuid.UUID, now: datetime) -> Self:
        if now.tzinfo is None:
            raise ValueError("now must include a timezone")
        config = await session.scalar(
            select(Business.config).where(Business.id == business_id, Business.active)
        )
        if config is None:
            raise BusinessNotFound("This business is not available")
        return cls(session, business_id, BusinessConfig.model_validate(config), now)

    @property
    def timezone(self) -> ZoneInfo:
        return ZoneInfo(self.config.business.timezone)

    @property
    def today(self) -> date:
        """The current date where the business is."""
        return self.now.astimezone(self.timezone).date()
