"""The voice agent: python -m ringwell.voice start

LiveKit gives it one job for each call. To talk to a business through this computer's
microphone, without LiveKit, set VOICE_CONSOLE_BUSINESS and use "console" instead of "start".
"""

import json
import os
import sys
import uuid
from contextlib import AsyncExitStack

from livekit.agents import AgentServer, JobContext, cli, room_io
from pydantic import ValidationError

from ringwell.agent.call_session import CallSession
from ringwell.agent.prompt import build_greeting
from ringwell.agent.receptionist import Receptionist
from ringwell.agent.voice_call import apologize_for_failures, create_conversation
from ringwell.db.session import Database
from ringwell.llm import create_llm
from ringwell.settings import DatabaseSettings, LLMSettings, VoiceSettings
from ringwell.speech import check_speech_settings, create_speech

# A named agent joins only the rooms it is sent to.
AGENT_NAME = "receptionist"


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
    await conversation.say(build_greeting(call.config))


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
