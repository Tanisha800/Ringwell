"""Runs booking steps the way the running app will, for tests."""

import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from ringwell.agent.call_session import CallSession
from ringwell.db.models import Booking, Customer
from ringwell.db.session import Database
from ringwell.services.bookings import (
    BookingRequest,
    ConfirmedBooking,
    PreparedBooking,
    confirm_booking,
    prepare_booking,
)
from ringwell.services.call import CallState
from ringwell.services.call_log import start_call
from ringwell.services.context import BusinessContext

CHICAGO = ZoneInfo("America/Chicago")
# A Friday. The example business next opens on Monday 1 March.
NOW = datetime(2027, 2, 26, 8, tzinfo=CHICAGO)
MONDAY_10 = datetime(2027, 3, 1, 10)


def request(**changes: Any) -> BookingRequest:
    values = {
        "service_key": "hour",
        "starts_at": MONDAY_10,
        "name": "Ada Example",
        "phone": "312 555 0123",
    }
    return BookingRequest(**(values | changes))


class Desk:
    """Runs each step in its own transaction, as separate tool calls will."""

    def __init__(self, database: Database, business_id: uuid.UUID, engine: Engine) -> None:
        self.database = database
        self.business_id = business_id
        self.engine = engine
        self.now = NOW
        self._sessions: list[CallSession] = []

    async def run[T](self, step: Callable[[BusinessContext], Awaitable[T]]) -> T:
        async with self.database.business_session(self.business_id) as session:
            return await step(await BusinessContext.load(session, self.business_id, self.now))

    async def new_call(self, caller_turns: int = 0) -> CallState:
        call = await self.run(lambda context: start_call(context, "text"))
        call.caller_turns = caller_turns
        return call

    async def open_session(self) -> CallSession:
        """A call with everything the tools need, after the caller has spoken once."""
        session = await CallSession.start(
            self.database, self.business_id, "text", clock=lambda: self.now
        )
        session.call.caller_spoke()
        self._sessions.append(session)
        return session

    async def finish_saving(self) -> None:
        """Wait for background saves. One that is cut off could keep a lock on its rows."""
        for session in self._sessions:
            await session.recorder.finish()

    async def prepare(self, call: CallState, **changes: Any) -> PreparedBooking:
        return await self.run(lambda context: prepare_booking(context, call, request(**changes)))

    async def confirm(self, call: CallState, pending_id: uuid.UUID) -> ConfirmedBooking:
        return await self.run(lambda context: confirm_booking(context, call, pending_id))

    async def book(self, call: CallState, **changes: Any) -> ConfirmedBooking:
        prepared = await self.prepare(call, **changes)
        call.caller_spoke()
        return await self.confirm(call, prepared.pending_id)

    def saved[Row: (Booking, Customer)](self, model: type[Row]) -> list[Row]:
        with Session(self.engine) as session:
            return list(session.scalars(select(model).order_by(model.id)))
