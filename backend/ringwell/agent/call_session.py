"""One call, from start to end."""

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Self

from livekit.agents import AgentSession, ConversationItemAddedEvent

from ringwell.agent.read_back import has_every_detail
from ringwell.agent.recorder import CallRecorder
from ringwell.config import BusinessConfig
from ringwell.db.session import Database
from ringwell.services.call import CallState
from ringwell.services.call_log import Channel, end_call, start_call
from ringwell.services.context import BusinessContext, read_clock


@dataclass
class CallSession:
    """Everything the tools need for one call. All of it is set by the server."""

    database: Database
    business_id: uuid.UUID
    config: BusinessConfig
    call: CallState
    recorder: CallRecorder
    clock: Callable[[], datetime] = read_clock
    # The arguments the caller is being asked to agree to, by confirmation ID.
    prepared: dict[uuid.UUID, dict[str, Any]] = field(default_factory=dict)
    # Read-backs the caller has not heard to the end, by confirmation ID. The caller cannot
    # agree to these yet.
    unheard: dict[uuid.UUID, str] = field(default_factory=dict)
    # What to say next exactly as written: the caller's turn, the confirmation ID and the words.
    _read_back: tuple[int, uuid.UUID, str] | None = None
    # An LLM can ask for several tools at once. Running them one at a time means that
    # guesses made together still count towards the limit on identity attempts.
    one_at_a_time: asyncio.Lock = field(default_factory=asyncio.Lock)

    @classmethod
    async def start(
        cls,
        database: Database,
        business_id: uuid.UUID,
        channel: Channel,
        clock: Callable[[], datetime] = read_clock,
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
                # If the caller interrupted, this holds only the words that were spoken.
                self._note_heard(message.text_content)
                self.recorder.record_turn("agent", message.text_content)

        conversation.on("conversation_item_added", on_item)

    def read_back_next(self, confirmation_id: uuid.UUID, text: str) -> None:
        self._read_back = self.call.caller_turns, confirmation_id, text

    def take_read_back(self) -> str | None:
        """The read-back to say now, if there is one. It is given out only once.

        An old one is dropped if the caller has spoken since, or if there is an emergency.
        """
        waiting, self._read_back = self._read_back, None
        if waiting is None:
            return None
        turn, confirmation_id, text = waiting
        # Until it has been spoken, because the caller may interrupt it.
        self.unheard[confirmation_id] = text
        if self.call.emergency or turn != self.call.caller_turns:
            return None
        return text

    def _note_heard(self, spoken: str) -> None:
        for confirmation_id, text in list(self.unheard.items()):
            if has_every_detail(spoken, text):
                del self.unheard[confirmation_id]

    async def end(self) -> str:
        """Finish saving the call, and return what came of it."""
        await self.recorder.finish()
        async with self.database.business_session(self.business_id) as transaction:
            context = await BusinessContext.load(transaction, self.business_id, self.clock())
            return await end_call(context, self.call)
