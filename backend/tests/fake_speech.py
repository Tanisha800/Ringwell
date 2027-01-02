"""Scripted speech for tests, so a spoken conversation needs no microphone, network or keys."""

import asyncio

from livekit import rtc
from livekit.agents import LanguageCode, inference, stt, tts
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, NOT_GIVEN, APIConnectOptions
from livekit.agents.voice import io

from ringwell.speech import Speech

RATE = 24000


class FakeSTT(stt.STT):
    """Hears exactly what the test says, and ends the turn the way the real service does."""

    def __init__(self) -> None:
        super().__init__(
            capabilities=stt.STTCapabilities(
                streaming=True, interim_results=True, offline_recognize=False
            )
        )
        self._heard: asyncio.Queue[str] = asyncio.Queue()
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True
        await super().aclose()

    def hear(self, text: str) -> None:
        self._heard.put_nowait(text)

    def stream(
        self, *, language=NOT_GIVEN, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> stt.RecognizeStream:
        return _FakeSTTStream(stt=self, conn_options=conn_options)

    async def _recognize_impl(self, buffer, *, language, conn_options) -> stt.SpeechEvent:
        raise NotImplementedError


class _FakeSTTStream(stt.RecognizeStream):
    async def _run(self) -> None:
        while True:
            text = await self._stt._heard.get()
            words = stt.SpeechData(language=LanguageCode("en"), text=text, confidence=1.0)
            self._event_ch.send_nowait(stt.SpeechEvent(stt.SpeechEventType.START_OF_SPEECH))
            self._event_ch.send_nowait(
                stt.SpeechEvent(stt.SpeechEventType.FINAL_TRANSCRIPT, alternatives=[words])
            )
            self._event_ch.send_nowait(stt.SpeechEvent(stt.SpeechEventType.END_OF_SPEECH))


class FakeTTS(tts.TTS):
    """Produces a moment of silence for each text, and remembers the text."""

    def __init__(self) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False), sample_rate=RATE, num_channels=1
        )
        self.said: list[str] = []
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True
        await super().aclose()

    def synthesize(
        self, text: str, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> tts.ChunkedStream:
        self.said.append(text)
        return _FakeTTSStream(tts=self, input_text=text, conn_options=conn_options)


class _FakeTTSStream(tts.ChunkedStream):
    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        output_emitter.initialize(
            request_id="fake", sample_rate=RATE, num_channels=1, mime_type="audio/pcm"
        )
        output_emitter.push(bytes(RATE // 50 * 2))


def fake_speech() -> Speech:
    return Speech(FakeSTT(), FakeTTS(), inference.VAD(model="silero"))


class Silence(io.AudioInput):
    """A microphone that hears nothing. What the caller says comes from FakeSTT."""

    def __init__(self) -> None:
        super().__init__(label="silence")

    async def __anext__(self) -> rtc.AudioFrame:
        await asyncio.sleep(0.02)
        return rtc.AudioFrame.create(RATE, 1, RATE // 50)


class Speaker(io.AudioOutput):
    """A loudspeaker that finishes playing almost at once."""

    def __init__(self) -> None:
        super().__init__(
            label="speaker",
            capabilities=io.AudioOutputCapabilities(pause=False),
            sample_rate=RATE,
        )
        self._played = 0.0
        # Words after which the next long reply stops, until the caller interrupts it.
        self.pause_after: str | None = None

    async def capture_frame(self, frame: rtc.AudioFrame) -> None:
        await super().capture_frame(frame)
        if not self._played:
            self.on_playback_started(created_at=asyncio.get_running_loop().time())
        self._played += frame.duration

    def flush(self) -> None:
        super().flush()
        if self._played and self.pause_after is None:
            played, self._played = self._played, 0.0
            # LiveKit first needs a moment to match the words to the sound.
            asyncio.get_running_loop().call_later(
                0.05,
                lambda: self.on_playback_finished(playback_position=played, interrupted=False),
            )

    def clear_buffer(self) -> None:
        if self.pause_after is None:
            self.flush()
            return
        spoken, self.pause_after = self.pause_after, None
        played, self._played = self._played, 0.0
        self.on_playback_finished(
            playback_position=played, interrupted=True, synchronized_transcript=spoken
        )
