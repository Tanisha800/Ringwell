"""Database access for the running app. Every session is tied to one business."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from ringwell.settings import DatabaseSettings


class Database:
    """Connects as the app role, which row-level security applies to."""

    def __init__(self, settings: DatabaseSettings) -> None:
        self._engine = create_async_engine(
            "postgresql+psycopg://",
            connect_args=settings.app_connection(),
            # Replaces connections that closed while idle, as a sleeping database does.
            pool_pre_ping=True,
            # Errors would otherwise copy names and phone numbers into the server's logs.
            hide_parameters=True,
        )

    @asynccontextmanager
    async def business_session(self, business_id: uuid.UUID) -> AsyncIterator[AsyncSession]:
        """Run one transaction that can only see and change this business's rows.

        It commits at the end, or rolls back if there is an error. The business_id must
        come from the server's own session, never from the caller or the LLM.
        """
        async with (
            AsyncSession(self._engine, expire_on_commit=False) as session,
            session.begin(),
        ):
            # "true" limits the setting to this transaction, so it cannot leak to the next
            # user of a pooled connection.
            await session.execute(
                select(func.set_config("ringwell.business_id", str(business_id), True))
            )
            yield session

    async def close(self) -> None:
        await self._engine.dispose()
