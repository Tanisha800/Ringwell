"""A conversation in text. It needs no audio and no LiveKit server."""

import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Self

from livekit.agents import AgentSession, llm

from ringwell.agent.call_session import CallSession, read_clock
from ringwell.agent.prompt import build_greeting
from ringwell.agent.receptionist import MAX_TOOL_STEPS, Receptionist
from ringwell.db.session import Database

logger = logging.getLogger(__name__)

# It does not say that nothing happened, because a booking may have been saved just before the
# reply failed. Repeating a "yes" is safe, because the same confirmation never books twice.
APOLOGY = "Sorry, I had a problem just then. Could you say that again?"
GOODBYE = "Sorry, I'm having technical problems and have to end this chat. Please try again later."

# LiveKit closes a conversation after more failures than this, without telling the caller.
MAX_FAILURES_IN_A_ROW = 3


class TextChat:
    def __init__(self, call: CallSession, conversation: AgentSession) -> None:
        self.call = call
        self.greeting = build_greeting(call.config)
        self.is_open = True
        # Set when the chat ends.
        self.outcome: str | None = None
        self._conversation = conversation
        self._failures_in_a_row = 0

    @classmethod
    @asynccontextmanager
    async def open(
        cls,
        database: Database,
        business_id: uuid.UUID,
        model: llm.LLM,
        clock: Callable[[], datetime] = read_clock,
    ) -> AsyncIterator[Self]:
        """Start a chat, and save how it ended when the block finishes."""
        call = await CallSession.start(database, business_id, "text", clock)
        chat = None
        try:
            async with AgentSession(llm=model, max_tool_steps=MAX_TOOL_STEPS) as conversation:
                call.follow(conversation)
                chat = cls(call, conversation)
                conversation.on("close", lambda _event: setattr(chat, "is_open", False))
                await conversation.start(Receptionist(call))
                await conversation.say(chat.greeting)
                yield chat
        finally:
            outcome = await call.end()
            if chat is not None:
                chat.is_open, chat.outcome = False, outcome

    async def send(self, text: str) -> str:
        """Say something as the caller, and return the reply. There is always a reply."""
        if not self.is_open:
            raise RuntimeError("This chat has ended")
        try:
            result = await self._conversation.run(user_input=text)
        except Exception as error:  # noqa: BLE001 - whatever went wrong, the caller needs a reply
            # Only the type, because the error's own text may repeat what the caller said.
            logger.warning("The language model failed to reply: %s", type(error).__name__)
        else:
            replies = [
                event.item.text_content
                for event in result.events
                if event.type == "message" and event.item.role == "assistant"
            ]
            if reply := " ".join(filter(None, replies)):
                self._failures_in_a_row = 0
                return reply
        return await self._apologize()

    async def _apologize(self) -> str:
        self._failures_in_a_row += 1
        if self._failures_in_a_row >= MAX_FAILURES_IN_A_ROW:
            self.is_open = False
        message = APOLOGY if self.is_open else GOODBYE
        await self._conversation.say(message)
        return message
