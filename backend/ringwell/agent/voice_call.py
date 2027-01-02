"""A spoken conversation. It uses the same agent and tools as text chat."""

import asyncio
import logging

from livekit.agents import (
    AgentSession,
    ConversationItemAddedEvent,
    ErrorEvent,
    TurnHandlingOptions,
    llm,
)

from ringwell.agent.receptionist import MAX_TOOL_STEPS
from ringwell.agent.wording import APOLOGY, GOODBYE, MAX_FAILURES_IN_A_ROW, TIME_IS_UP
from ringwell.speech import Speech

logger = logging.getLogger(__name__)


def create_conversation(model: llm.LLM, speech: Speech) -> AgentSession:
    return AgentSession(
        llm=model,
        stt=speech.listen,
        tts=speech.speak,
        vad=speech.voice_detector,
        max_tool_steps=MAX_TOOL_STEPS,
        turn_handling=TurnHandlingOptions(
            # The speech-to-text service decides when the caller has finished. It has already
            # waited, so LiveKit's own extra half second is not needed.
            turn_detection="stt",
            endpointing={"min_delay": 0},
            # The small voice detector notices when the caller starts to speak. The other
            # choice, "adaptive", sends audio to a LiveKit service with limited free use.
            interruption={"mode": "vad"},
            # Guessing a reply early would use extra LLM requests, which are limited. It could
            # also use up a read-back before the caller's turn has been counted.
            preemptive_generation={"enabled": False},
        ),
    )


def apologize_for_failures(conversation: AgentSession) -> None:
    """Say something when the LLM fails, because silence sounds like a dropped call."""
    failures = 0

    def on_error(event: ErrorEvent) -> None:
        nonlocal failures
        # LiveKit retries a recoverable error by itself.
        if getattr(event.error, "type", None) != "llm_error" or event.error.recoverable:
            return
        failures += 1
        # Only the type, because the error's own text may repeat what the caller said.
        logger.warning("The language model failed: %s", type(event.error.error).__name__)
        if failures < MAX_FAILURES_IN_A_ROW:
            conversation.say(APOLOGY)
        elif failures == MAX_FAILURES_IN_A_ROW:
            conversation.say(GOODBYE, allow_interruptions=False)
            conversation.shutdown(drain=True)

    def on_item(event: ConversationItemAddedEvent) -> None:
        nonlocal failures
        message = event.item
        if message.type != "message" or message.role != "assistant":
            return
        if message.text_content not in (APOLOGY, GOODBYE):
            failures = 0

    conversation.on("error", on_error)
    conversation.on("conversation_item_added", on_item)


def end_when_time_is_up(conversation: AgentSession, seconds: float) -> None:
    """End a long call. LiveKit's token only limits when a caller can join, not how long."""

    def end() -> None:
        conversation.interrupt(force=True)
        conversation.say(TIME_IS_UP, allow_interruptions=False)
        conversation.shutdown(drain=True)

    timer = asyncio.get_running_loop().call_later(seconds, end)
    conversation.on("close", lambda _event: timer.cancel())
