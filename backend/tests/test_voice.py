"""Runs whole spoken conversations with scripted speech and a scripted model."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from livekit import api
from livekit.agents import AgentSession, APIConnectionError, JobContext, inference, room_io
from livekit.agents.testing import fake_job_context
from livekit.plugins import assemblyai
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from desk import Desk
from factories import CONFIG
from fake_llm import Confirm, FakeLLM, Reply, ToolCall
from fake_speech import Silence, Speaker, fake_speech
from ringwell import voice
from ringwell.agent.call_session import CallSession
from ringwell.agent.voice_call import create_conversation, end_when_time_is_up
from ringwell.agent.wording import APOLOGY, GOODBYE, TIME_IS_UP
from ringwell.config import BusinessConfig
from ringwell.db.models import Booking, Call, CallPass, TranscriptTurn
from ringwell.services.call_limits import issue_pass
from ringwell.settings import CallLimits, DatabaseSettings, VoiceSettings
from ringwell.speech import create_speech

TEN = {
    "service": "hour",
    "day": "2027-03-01",
    "start_time": "10:00",
    "name": "Ada Example",
    "phone": "312 555 0123",
}


class Phone:
    """The caller's side of one spoken call."""

    def __init__(self, job: JobContext, conversation: AgentSession) -> None:
        self.job = job
        self.conversation = conversation
        self.model: FakeLLM = conversation.llm
        self.agent_says: list[str] = conversation.tts.said

    async def say(self, text: str) -> str:
        """Speak, wait for the agent to finish answering, and return what it said aloud."""
        before = len(self.agent_says)
        self.conversation.stt.hear(text)
        async with asyncio.timeout(10):
            while len(self.agent_says) == before or self.conversation.agent_state != "listening":
                await asyncio.sleep(0.01)
        return " ".join(self.agent_says[before:])

    async def hang_up(self) -> None:
        for callback in self.job._shutdown_callbacks:
            await callback("")


@pytest.fixture
def answer(
    desk: Desk, test_database: DatabaseSettings, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., Any]:
    """Answers a call with the real entry point. Only the providers are replaced."""

    def prepare() -> None:
        monkeypatch.setenv("VOICE_CONSOLE_BUSINESS", CONFIG["business"]["slug"])
        monkeypatch.setattr(voice, "DatabaseSettings", lambda: test_database)
        start = partial(CallSession.start, clock=lambda: desk.now)
        monkeypatch.setattr(voice, "CallSession", SimpleNamespace(start=start))
        # There is no room to send captions to, and LiveKit waits five seconds for each one.
        options = partial(room_io.RoomOptions, text_output=False)
        monkeypatch.setattr(voice, "room_io", SimpleNamespace(RoomOptions=options))
        monkeypatch.setattr(voice, "create_llm", lambda _settings: FakeLLM([]))

    @asynccontextmanager
    async def answer(*replies: Reply) -> AsyncIterator[Phone]:
        conversations = []
        speech = fake_speech()

        def create(model, speech) -> AgentSession:
            conversation = create_conversation(model, speech)
            conversation.input.audio = Silence()
            conversation.output.audio = Speaker()
            conversations.append(conversation)
            return conversation

        prepare()
        monkeypatch.setattr(voice, "create_llm", lambda _settings: FakeLLM(replies))
        monkeypatch.setattr(voice, "create_speech", lambda _settings, _config: speech)
        monkeypatch.setattr(voice, "create_conversation", create)
        with fake_job_context() as job:
            await voice.take_call(job)
            phone = Phone(job, conversations[0])
            yield phone
            await phone.hang_up()

    answer.prepare = prepare
    return answer


def saved(engine: Engine, *query: Any) -> list[Any]:
    with Session(engine) as session:
        return list(session.execute(select(*query)))


async def test_a_caller_can_book_by_voice(answer, owner_engine: Engine):
    replies = ToolCall("create_booking", TEN), Confirm("create_booking"), "You are booked."
    async with answer(*replies) as phone:
        greeting = " ".join(phone.agent_says)
        read_back = await phone.say("Monday at ten, please.")
        assert saved(owner_engine, Booking.id) == []
        assert await phone.say("Yes.") == "You are booked."

    assert "AI assistant" in greeting
    assert "transcribed" in greeting
    assert read_back == (
        "Here is the booking: Hour on Monday, March 1, 2027 at 10:00 AM. Any: Ann. "
        "Name: Ada Example. Phone: (312) 555-0123. Price: free. Is that all correct?"
    )
    assert len(saved(owner_engine, Booking.id)) == 1
    [(channel, outcome, ended_at)] = saved(owner_engine, Call.channel, Call.outcome, Call.ended_at)
    assert (channel, outcome) == ("voice", "booked")
    assert ended_at is not None
    heard = saved(owner_engine, TranscriptTurn.speaker, TranscriptTurn.text)
    assert ("caller", "Monday at ten, please.") in heard
    assert ("agent", read_back) in heard


@pytest.mark.parametrize(
    ("spoken", "books_at_once"),
    [
        ("Here is the booking: Hour on Monday, March 1, 2027", False),
        (
            "Here is the booking: Hour on Monday, March 1, 2027 at 10:00 AM. Any: Ann. Name: "
            + "Ada Example. Phone: (312) 555-0123. Price: free. Is that",
            True,
        ),
    ],
)
async def test_a_caller_who_interrupts_still_hears_every_detail_before_booking(
    answer, owner_engine: Engine, spoken: str, books_at_once: bool
):
    confirm = Confirm("create_booking")
    replies = [ToolCall("create_booking", TEN), confirm, *([] if books_at_once else [confirm])]
    async with answer(*replies, "You are booked.") as phone:
        speaker = phone.conversation.output.audio
        speaker.pause_after = spoken
        phone.conversation.stt.hear("Monday at ten, please.")
        async with asyncio.timeout(10):
            while not phone.agent_says[-1].endswith("correct?"):
                await asyncio.sleep(0.01)
            while phone.conversation.agent_state != "speaking":
                await asyncio.sleep(0.01)
        read_back = phone.agent_says[-1]

        answer_to_yes = await phone.say("Yes.")
        if books_at_once:
            assert answer_to_yes == "You are booked."
        else:
            assert answer_to_yes.endswith(read_back)
            assert saved(owner_engine, Booking.id) == []
            assert await phone.say("Yes.") == "You are booked."

    assert len(saved(owner_engine, Booking.id)) == 1
    # The record shows what the caller heard, not what the agent meant to say.
    assert ("agent", spoken) in saved(owner_engine, TranscriptTurn.speaker, TranscriptTurn.text)


async def test_a_model_failure_is_not_met_with_silence(answer):
    failure = APIConnectionError("offline", retryable=False)
    async with answer(failure, "Hello again.", failure, failure, failure) as phone:
        answers = [await phone.say("Hello?") for _ in range(4)]
        closed = asyncio.Event()
        phone.conversation.on("close", lambda _event: closed.set())
        phone.conversation.stt.hear("Hello?")
        async with asyncio.timeout(10):
            await closed.wait()
        assert " ".join(phone.agent_says).endswith(GOODBYE)

    assert answers == [APOLOGY, "Hello again.", APOLOGY, APOLOGY]


async def test_nobody_in_the_room_can_control_or_record_the_session(answer):
    async with answer() as phone:
        assert phone.conversation._session_host is None
        assert not any(
            phone.conversation.options.recording_options[item]
            for item in ("audio", "transcript", "traces", "logs")
        )


class RealJob:
    """A job from LiveKit, as far as finding the business is concerned."""

    def __init__(self, metadata: str) -> None:
        self.job = type("Job", (), {"metadata": metadata})

    def is_fake_job(self) -> bool:
        return False


async def test_the_business_comes_from_the_job(monkeypatch: pytest.MonkeyPatch):
    business_id = uuid.uuid4()
    job = RealJob(json.dumps({"business_id": str(business_id)}))
    settings = VoiceSettings(_env_file=None, console_business="another")

    assert await voice._find_business(job, settings, database=None) == business_id


@pytest.mark.parametrize("metadata", ["", "{}", '{"business_id": "example"}'])
async def test_a_job_without_a_business_is_refused(metadata: str):
    with pytest.raises((ValueError, KeyError)):
        await voice._find_business(RealJob(metadata), VoiceSettings(_env_file=None), None)


async def test_the_microphone_needs_a_known_business(desk: Desk):
    with fake_job_context() as job, pytest.raises(ValueError, match="VOICE_CONSOLE_BUSINESS"):
        await voice._find_business(job, VoiceSettings(_env_file=None), desk.database)


async def test_a_call_ends_when_its_time_is_up(answer, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        voice, "end_when_time_is_up", lambda call, _seconds: end_when_time_is_up(call, 0.5)
    )
    closed = asyncio.Event()
    async with answer() as phone:
        phone.conversation.on("close", lambda _event: closed.set())
        async with asyncio.timeout(10):
            await closed.wait()

    assert " ".join(phone.agent_says).endswith(TIME_IS_UP)


@pytest.fixture
def join(answer, desk: Desk, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    """Handles a job as if it came from LiveKit. Returns what was done to the room."""

    async def join(pass_id: uuid.UUID) -> list[str]:
        done: list[str] = []

        def note(name: str) -> Callable[..., Any]:
            async def noted(*_arguments: Any, **_options: Any) -> None:
                done.append(name)

            return noted

        metadata = json.dumps({"business_id": str(desk.business_id), "pass_id": str(pass_id)})
        answer.prepare()
        monkeypatch.setattr(voice, "read_clock", lambda: desk.now)
        monkeypatch.setattr(voice, "create_speech", lambda _settings, _config: fake_speech())
        with fake_job_context(job_metadata=metadata) as job:
            monkeypatch.setattr(job, "is_fake_job", lambda: False)
            for name in ("connect", "wait_for_participant"):
                monkeypatch.setattr(job, name, note(name))
            monkeypatch.setattr(voice, "_close_room", note("close_room"))
            monkeypatch.setattr(AgentSession, "start", note("start"))
            monkeypatch.setattr(AgentSession, "say", note("say"))
            await voice.take_call(job)
            await Phone.hang_up(SimpleNamespace(job=job))
        return done

    return join


async def test_a_pass_is_good_for_one_call(join, desk: Desk, owner_engine: Engine):
    pass_id = await desk.run(lambda context: issue_pass(context, CallLimits(), "someone"))

    assert await join(pass_id) == ["connect", "wait_for_participant", "start", "say"]
    [(answered_at, ended_at)] = saved(owner_engine, CallPass.answered_at, CallPass.ended_at)
    assert answered_at is not None
    assert ended_at is not None

    # The same token could still open the room again, but nobody answers.
    assert await join(pass_id) == ["close_room"]
    assert len(saved(owner_engine, Call.id)) == 1


async def test_an_invented_pass_is_refused(join, owner_engine: Engine):
    assert await join(uuid.uuid4()) == ["close_room"]
    assert saved(owner_engine, Call.id) == []


@pytest.mark.parametrize("misses", [0, 3, 100])
async def test_a_refused_room_is_closed_once_livekit_finds_it(
    misses: int, monkeypatch: pytest.MonkeyPatch
):
    """LiveKit does not find a new room for the first few seconds."""
    tries = []

    async def delete_room(request: api.DeleteRoomRequest) -> None:
        tries.append(request.room)
        if len(tries) <= misses:
            raise api.TwirpError(api.TwirpErrorCode.NOT_FOUND, "no such room", status=404)

    monkeypatch.setattr(voice, "CLOSE_ROOM_WAIT", 0)
    room = SimpleNamespace(name="call-1")
    service = SimpleNamespace(room=SimpleNamespace(delete_room=delete_room))
    await voice._close_room(SimpleNamespace(job=SimpleNamespace(room=room), api=service))

    assert tries == ["call-1"] * min(misses + 1, voice.CLOSE_ROOM_TRIES)


async def test_speech_is_closed_when_the_call_ends(answer):
    async with answer() as phone:
        listen, speak = phone.conversation.stt, phone.conversation.tts
        assert not (listen.closed or speak.closed)

    assert listen.closed
    assert speak.closed


async def test_the_job_ends_when_the_conversation_closes(answer, monkeypatch: pytest.MonkeyPatch):
    """LiveKit closes the conversation when the caller leaves or a service keeps failing."""
    ended = []
    async with answer() as phone:
        monkeypatch.setattr(phone.job, "shutdown", ended.append)
        await phone.conversation.aclose()

    assert len(ended) == 1


async def test_everything_is_closed_when_a_call_cannot_start(
    answer, monkeypatch: pytest.MonkeyPatch, owner_engine: Engine
):
    speech, ended = fake_speech(), []

    async def fail(*_arguments: Any, **_options: Any) -> None:
        raise RuntimeError("could not join")

    with fake_job_context() as job:
        answer.prepare()
        monkeypatch.setattr(voice, "create_speech", lambda _settings, _config: speech)
        monkeypatch.setattr(AgentSession, "start", fail)
        monkeypatch.setattr(job, "shutdown", ended.append)
        with pytest.raises(RuntimeError, match="could not join"):
            await voice.take_call(job)
        await Phone.hang_up(SimpleNamespace(job=job))

    assert ended == ["the call could not start"]
    assert speech.listen.closed
    assert speech.speak.closed
    [(ended_at,)] = saved(owner_engine, Call.ended_at)
    assert ended_at is not None


async def test_one_failed_close_does_not_stop_the_others(answer, owner_engine: Engine):
    async def fail() -> None:
        raise RuntimeError("already gone")

    with pytest.raises(RuntimeError, match="already gone"):
        async with answer() as phone:
            phone.conversation.stt.aclose = fail

    assert phone.conversation.tts.closed
    [(ended_at,)] = saved(owner_engine, Call.ended_at)
    assert ended_at is not None


@pytest.fixture
def no_real_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep these tests independent of the developer's own keys."""
    for name in KEYS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(voice, "VoiceSettings", lambda: VoiceSettings(_env_file=None))
    monkeypatch.setenv("LIVEKIT_AGENTS_PRELOAD_LOCAL_INFERENCE", "0")


KEYS = {
    "SPEECH_PROVIDER": "assemblyai",
    "ASSEMBLYAI_API_KEY": "assembly-example",
    "LIVEKIT_API_KEY": "live-key-example",
    "LIVEKIT_API_SECRET": "live-secret-example",
}
EXAMPLE = BusinessConfig.model_validate(CONFIG)


async def test_assemblyai_is_the_default(no_real_settings):
    speech = create_speech(VoiceSettings(_env_file=None, assemblyai_api_key="example"), EXAMPLE)

    assert isinstance(speech.listen, assemblyai.STT)
    assert isinstance(speech.speak, assemblyai.TTS)
    assert speech.listen.model == "assemblyai-stt-3-7-realtime-agent"
    assert speech.speak.model == "assemblyai-tts-1-1"
    # It listens for names from the config.
    assert {"Hour", "Ann", "Bob"} <= set(speech.listen._opts.keyterms_prompt)
    await speech.aclose()


async def test_the_backup_uses_another_companys_models(
    no_real_settings, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("SPEECH_PROVIDER", "livekit")
    settings = VoiceSettings(_env_file=None, livekit_api_key="key", livekit_api_secret="secret")
    speech = create_speech(settings, EXAMPLE)

    assert isinstance(speech.listen, inference.STT)
    assert isinstance(speech.speak, inference.TTS)
    assert speech.listen.model == "cartesia/ink-2"
    assert speech.speak.model == "cartesia/sonic-3.5"
    assert {"Hour", "Ann", "Bob"} <= set(speech.listen._opts.extra_kwargs["keyterm"])
    # LiveKit must not switch models by itself.
    assert speech.speak._opts.disable_system_default_fallback is True
    await speech.aclose()


@pytest.mark.parametrize("provider", ["assemblyai", "livekit"])
async def test_switching_provider_changes_only_the_speech(no_real_settings, provider: str):
    settings = VoiceSettings(
        _env_file=None,
        speech_provider=provider,
        assemblyai_api_key="example",
        livekit_api_key="key",
        livekit_api_secret="secret",
    )
    speech = create_speech(settings, EXAMPLE)
    conversation = create_conversation(FakeLLM([]), speech)

    assert conversation.turn_detection == "stt"
    assert conversation.interruption_detection == "vad"
    assert conversation.options.endpointing["min_delay"] == 0
    assert conversation.options.preemptive_generation["enabled"] is False
    assert conversation.vad is speech.voice_detector
    await speech.aclose()


@pytest.mark.parametrize(
    ("provider", "missing"),
    [
        ("", "ASSEMBLYAI_API_KEY"),
        ("assemblyai", "ASSEMBLYAI_API_KEY"),
        ("livekit", "LIVEKIT_API_KEY"),
        ("livekit", "LIVEKIT_API_SECRET"),
    ],
)
def test_a_missing_key_stops_the_start(
    no_real_settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    provider: str,
    missing: str,
):
    for name, value in (KEYS | {"SPEECH_PROVIDER": provider, missing: ""}).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(voice.cli, "run_app", lambda _server: pytest.fail("It started"))

    assert voice.main() == 1
    assert capsys.readouterr() == ("", f"{missing} is not set\n")


def test_an_unknown_provider_stops_the_start(
    no_real_settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    for name, value in (KEYS | {"SPEECH_PROVIDER": "pasted-key-example"}).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(voice.cli, "run_app", lambda _server: pytest.fail("It started"))

    assert voice.main() == 1
    printed = "".join(capsys.readouterr())
    assert "SPEECH_PROVIDER" in printed
    assert "'assemblyai' or 'livekit'" in printed
    # Not even the wrong value, in case it is a key put on the wrong line.
    assert "example" not in printed


def test_keys_are_hidden_when_settings_are_printed(
    no_real_settings, monkeypatch: pytest.MonkeyPatch
):
    for name, value in KEYS.items():
        monkeypatch.setenv(name, value)

    assert "example" not in repr(VoiceSettings(_env_file=None))


def test_provider_names_are_only_in_the_speech_file():
    package = Path(voice.__file__).parent
    allowed = {package / "speech.py", package / "settings.py"}
    for path in set(package.rglob("*.py")) - allowed:
        text = path.read_text().casefold()
        assert not [name for name in ("assemblyai", "cartesia", "deepgram") if name in text], path
