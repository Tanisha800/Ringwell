"""The voice agent: python -m ringwell.voice start

LiveKit gives it one job for each call. To talk to a business through this computer's
microphone, without LiveKit, set VOICE_CONSOLE_BUSINESS and use "console" instead of "start".
"""

import asyncio
import json
import logging
import os
import sys
import uuid
from contextlib import AsyncExitStack

from livekit import api
from livekit.agents import AgentServer, JobContext, cli, room_io
from pydantic import ValidationError

from ringwell.agent.call_session import CallSession
from ringwell.agent.prompt import build_greeting
from ringwell.agent.receptionist import Receptionist
from ringwell.agent.voice_call import (
    apologize_for_failures,
    create_conversation,
    end_when_time_is_up,
)
from ringwell.db.session import Database
from ringwell.llm import create_llm
from ringwell.services.call_limits import end_pass, use_pass
from ringwell.services.context import BusinessContext, read_clock
from ringwell.settings import AGENT_NAME, CallLimits, DatabaseSettings, LLMSettings, VoiceSettings
from ringwell.speech import check_speech_settings, create_speech

logger = logging.getLogger(__name__)

# How many times to try to close a room, and the seconds between tries.
CLOSE_ROOM_TRIES = 20
CLOSE_ROOM_WAIT = 1.0


async def take_call(job: JobContext) -> None:
    """Handle one call, from the greeting to the saved outcome."""
    # However the call ends, everything opened below is closed in the opposite order. If one
    # step fails, the others still run.
    cleanup = AsyncExitStack()
    job.add_shutdown_callback(cleanup.aclose)
    try:
        await _answer(job, cleanup)
    except BaseException:
        job.shutdown("the call could not start")
        raise


async def _answer(job: JobContext, cleanup: AsyncExitStack) -> None:
    settings = VoiceSettings()
    database = Database(DatabaseSettings())
    cleanup.push_async_callback(database.close)

    business_id = await _find_business(job, settings, database)
    if not job.is_fake_job():
        if not await _accept_pass(job, database, business_id, cleanup):
            logger.warning("Refused a call, because its pass was already used or is too old")
            await _close_room(job)
            job.shutdown("the pass was refused")
            return
        # Nothing is saved for a caller who never arrives.
        await job.connect()
        await job.wait_for_participant()

    call = await CallSession.start(database, business_id, "voice")
    cleanup.push_async_callback(call.end)
    speech = create_speech(settings, call.config)
    cleanup.push_async_callback(speech.aclose)
    conversation = create_conversation(create_llm(LLMSettings()), speech)
    cleanup.push_async_callback(conversation.aclose)

    call.follow(conversation)
    apologize_for_failures(conversation)
    # This also happens when the caller leaves, or when speech or the LLM keeps failing.
    conversation.on("close", lambda event: job.shutdown(event.reason.value))

    await conversation.start(
        Receptionist(call),
        room=job.room,
        room_options=room_io.RoomOptions(text_input=False, delete_room_on_close=True),
        # By default, others in the room could watch and control the agent's session.
        session_host=False,
        # Otherwise a setting in LiveKit's dashboard could record the call.
        record=False,
    )
    end_when_time_is_up(conversation, CallLimits().max_minutes * 60)
    await conversation.say(build_greeting(call.config))


async def _close_room(job: JobContext) -> None:
    """Disconnect a refused caller.

    LiveKit says a new room is not found for its first few seconds. Its own delete_room helper
    ignores that answer, which would leave the caller connected.
    """
    request = api.DeleteRoomRequest(room=job.job.room.name)
    for _ in range(CLOSE_ROOM_TRIES):
        try:
            await job.api.room.delete_room(request)
            return
        except api.TwirpError as error:
            if error.code != api.TwirpErrorCode.NOT_FOUND:
                raise
        await asyncio.sleep(CLOSE_ROOM_WAIT)
    # Usually because the caller has already left.
    logger.info("The refused call's room was never found")


async def _accept_pass(
    job: JobContext, database: Database, business_id: uuid.UUID, cleanup: AsyncExitStack
) -> bool:
    """Use up the caller's pass, and free the line when the call ends."""
    pass_id = uuid.UUID(json.loads(job.job.metadata)["pass_id"])

    async def free_the_line() -> None:
        async with database.business_session(business_id) as session:
            await end_pass(await BusinessContext.load(session, business_id, read_clock()), pass_id)

    async with database.business_session(business_id) as session:
        context = await BusinessContext.load(session, business_id, read_clock())
        if not await use_pass(context, pass_id):
            return False
    cleanup.push_async_callback(free_the_line)
    return True


async def _find_business(job: JobContext, settings: VoiceSettings, database: Database) -> uuid.UUID:
    """The business this call is for. The caller cannot choose or change it."""
    if not job.is_fake_job():
        # Only our own server can write this, because sending a job needs the API secret.
        return uuid.UUID(json.loads(job.job.metadata)["business_id"])

    businesses = {item.slug: item.id for item in await database.list_businesses()}
    if settings.console_business not in businesses:
        raise ValueError(f"Set VOICE_CONSOLE_BUSINESS to one of: {', '.join(businesses)}")
    return businesses[settings.console_business]


def main() -> int:
    # LiveKit would otherwise also load its own turn detector, which uses about 450 MB.
    os.environ["LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE"] = "0"

    try:
        settings = VoiceSettings()
        check_speech_settings(settings)
    except ValidationError as error:  # An unknown provider. The value itself is not shown.
        for problem in error.errors(include_input=False):
            print(f"{problem['loc'][0]}: {problem['msg']}", file=sys.stderr)
        return 1
    except ValueError as error:  # A missing key.
        print(error, file=sys.stderr)
        return 1

    key, secret = settings.livekit_api_key, settings.livekit_api_secret
    server = AgentServer(
        ws_url=settings.livekit_url,
        api_key=key.get_secret_value() if key else None,
        api_secret=secret.get_secret_value() if secret else None,
        # How many processes wait ready for the next call. The default of up to four would use
        # too much of a small computer's memory.
        num_idle_processes=1,
        # The more detailed level writes what callers say to the log.
        log_level="INFO",
    )
    server.rtc_session(take_call, agent_name=AGENT_NAME)
    cli.run_app(server)
    return 0


if __name__ == "__main__":
    sys.exit(main())
