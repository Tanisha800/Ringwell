"""Saves what was said and which tools ran, without slowing the call or breaking it."""

import asyncio
import logging
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from livekit.agents import llm

from ringwell.db.models import ToolCall, TranscriptTurn
from ringwell.db.session import Database

logger = logging.getLogger(__name__)


@dataclass
class ToolRecord:
    result: dict[str, Any] | None = None


class CallRecorder:
    """Writes one call's rows in the background, in order.

    A row that cannot be saved is logged and skipped. The caller matters more than the record.
    """

    def __init__(
        self,
        database: Database,
        business_id: uuid.UUID,
        call_id: uuid.UUID,
        clock: Callable[[], datetime],
    ) -> None:
        self._database = database
        self._ids = {"business_id": business_id, "call_id": call_id}
        self._clock = clock
        self._last_position = 0
        self._last_save: asyncio.Task[None] | None = None

    def record_turn(self, speaker: Literal["caller", "agent"], text: str) -> None:
        self._save(
            TranscriptTurn(
                **self._ids,
                position=self._next_position(),
                speaker=speaker,
                text=text,
                said_at=self._clock(),
            )
        )

    @contextmanager
    def record_tool(self, name: str, arguments: Mapping[str, object]) -> Iterator[ToolRecord]:
        """Record one tool call, whether it works, is refused or fails."""
        # Taken before the tool runs, so that it comes before the reply that uses its result.
        position, started_at, started = self._next_position(), self._clock(), time.perf_counter()
        record = ToolRecord()
        error = None
        try:
            yield record
        except BaseException as problem:
            # Only a ToolError is written for the LLM. Others may hold internal details.
            is_refusal = isinstance(problem, llm.ToolError)
            error = problem.message if is_refusal else type(problem).__name__
            raise
        finally:
            self._save(
                ToolCall(
                    **self._ids,
                    position=position,
                    name=name,
                    arguments=dict(arguments),
                    succeeded=error is None,
                    result={"error": error} if error is not None else record.result,
                    started_at=started_at,
                    duration_ms=round((time.perf_counter() - started) * 1000),
                )
            )

    async def finish(self) -> None:
        """Wait until everything recorded so far is saved."""
        if self._last_save is not None:
            await self._last_save

    def _next_position(self) -> int:
        self._last_position += 1
        return self._last_position

    def _save(self, row: TranscriptTurn | ToolCall) -> None:
        # Each save waits for the one before it, so a call uses one connection for its log.
        self._last_save = asyncio.create_task(self._save_after(self._last_save, row))

    async def _save_after(
        self, earlier: asyncio.Task[None] | None, row: TranscriptTurn | ToolCall
    ) -> None:
        if earlier is not None:
            await earlier
        try:
            async with self._database.business_session(self._ids["business_id"]) as session:
                session.add(row)
        except Exception:
            logger.exception("Could not save a row in %s", row.__tablename__)
