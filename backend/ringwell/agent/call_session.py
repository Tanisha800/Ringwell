"""One call, from start to end."""

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Self

from livekit.agents import AgentSession, ConversationItemAddedEvent

from ringwell.agent.recorder import CallRecorder
from ringwell.config import BusinessConfig
from ringwell.db.session import Database
from ringwell.services.call import CallState
from ringwell.services.call_log import Channel, end_call, start_call
from ringwell.services.context import BusinessContext


def _read_clock() -> datetime:
    return datetime.now(UTC)


@dataclass
class CallSession:
    """Everything the tools need for one call. All of it is set by the server."""

    database: Database
    business_id: uuid.UUID
    config: BusinessConfig
    call: CallState
    recorder: CallRecorder
    clock: Callable[[], datetime] = _read_clock
    # The arguments the caller is being asked to agree to, by confirmation ID.
    prepared: dict[uuid.UUID, dict[str, Any]] = field(default_factory=dict)
    # An LLM can ask for several tools at once. Running them one at a time means that
    # guesses made together still count towards the limit on identity attempts.
    one_at_a_time: asyncio.Lock = field(default_factory=asyncio.Lock)

    @classmethod
    async def start(
        cls,
        database: Database,
        business_id: uuid.UUID,
        channel: Channel,
        clock: Callable[[], datetime] = _read_clock,
    ) -> Self:
        """Save a new call and load the business's config for it."""
        async with database.business_session(business_id) as transaction:
            context = await BusinessContext.load(transaction, business_id, clock())
            call = await start_call(context, channel)
        recorder = CallRecorder(database, business_id, call.call_id, clock)
        return cls(database, business_id, context.config, call, recorder, clock)

    def follow(self, conversation: AgentSession) -> None:
        """Record what is said, and count the caller's turns.

        LiveKit reports what the caller said before it runs any tools. A confirmation in the
        same turn therefore sees that the caller has spoken.
        """

        def on_item(event: ConversationItemAddedEvent) -> None:
            message = event.item
            if message.type != "message" or not (message.text_content or "").strip():
                return
            if message.role == "user":
                self.call.caller_spoke()
                self.recorder.record_turn("caller", message.text_content)
            elif message.role == "assistant":
                self.recorder.record_turn("agent", message.text_content)

        conversation.on("conversation_item_added", on_item)

    async def end(self) -> str:
        """Finish saving the call, and return what came of it."""
        await self.recorder.finish()
        async with self.database.business_session(self.business_id) as transaction:
            context = await BusinessContext.load(transaction, self.business_id, self.clock())
            return await end_call(context, self.call)
