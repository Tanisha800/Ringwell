"""Creates the services that turn speech into text and text into speech.

This is the only file that knows which companies provide them.
"""

from collections.abc import Callable
from dataclasses import dataclass

from livekit.agents import inference, stt, tts, vad
from livekit.plugins import assemblyai

from ringwell.config import BusinessConfig
from ringwell.settings import VoiceSettings, require_key

# Both providers refuse a longer list of names.
MAX_NAMES = 100
MAX_NAME_CHARACTERS = 1200


@dataclass(frozen=True)
class Speech:
    """What one call listens and speaks with."""

    listen: stt.STT
    speak: tts.TTS
    # Notices when the caller starts to speak. It is small and runs on our own server.
    voice_detector: vad.VAD

    async def aclose(self) -> None:
        """Close the connections. LiveKit leaves this to us, and open ones can cost money."""
        try:
            await self.listen.aclose()
        finally:
            await self.speak.aclose()


def create_speech(settings: VoiceSettings, config: BusinessConfig) -> Speech:
    """Return the chosen provider's services. Raises ValueError if a key is missing."""
    check_speech_settings(settings)
    return PROVIDERS[settings.speech_provider](settings, _names(config))


def check_speech_settings(settings: VoiceSettings) -> None:
    """Raise ValueError if the chosen provider's key is missing. It never includes a key."""
    match settings.speech_provider:
        case "assemblyai":
            require_key("ASSEMBLYAI_API_KEY", settings.assemblyai_api_key)
        case "livekit":
            require_key("LIVEKIT_API_KEY", settings.livekit_api_key)
            require_key("LIVEKIT_API_SECRET", settings.livekit_api_secret)


def _create_assemblyai(settings: VoiceSettings, names: list[str]) -> Speech:
    key = require_key("ASSEMBLYAI_API_KEY", settings.assemblyai_api_key)
    return Speech(
        listen=assemblyai.STT(
            model="assemblyai-stt-3-7-realtime-agent",
            api_key=key,
            language_codes="en",
            keyterms_prompt=names,
            # Milliseconds of silence. The turn ends after the first if the sentence sounds
            # finished, and after the second in any case. These are AssemblyAI's own defaults,
            # which the plugin would replace. A maximum of 1000 cut callers off as they paused,
            # and 2000 added a long wait after every name and phone number.
            min_turn_silence=128,
            max_turn_silence=1280,
            vad_threshold=0.3,
        ),
        speak=assemblyai.TTS(model="assemblyai-tts-1-1", voice="aai-montgomery", api_key=key),
        # LiveKit's documentation says to match AssemblyAI's own threshold.
        voice_detector=inference.VAD(model="silero", activation_threshold=0.3),
    )


def _create_livekit(settings: VoiceSettings, names: list[str]) -> Speech:
    """The backup. It uses another company's models, in case AssemblyAI is down."""
    keys = {
        "api_key": require_key("LIVEKIT_API_KEY", settings.livekit_api_key),
        "api_secret": require_key("LIVEKIT_API_SECRET", settings.livekit_api_secret),
    }
    return Speech(
        listen=inference.STT(
            model="cartesia/ink-2", language="en", extra_kwargs={"keyterm": names}, **keys
        ),
        speak=inference.TTS(
            model="cartesia/sonic-3.5",
            # Jacqueline, an American English voice.
            voice="9626c31c-bec5-4cca-baa8-f8ba9e84c8bc",
            language="en",
            # LiveKit would otherwise switch to another model by itself after an error.
            disable_system_default_fallback=True,
            **keys,
        ),
        voice_detector=inference.VAD(model="silero"),
    )


PROVIDERS: dict[str, Callable[[VoiceSettings, list[str]], Speech]] = {
    "assemblyai": _create_assemblyai,
    "livekit": _create_livekit,
}


def _names(config: BusinessConfig) -> list[str]:
    """Names a caller is likely to say, which the provider then recognizes more often."""
    names: list[str] = []
    for item in (config.business, *config.services, *config.resources):
        if len(names) == MAX_NAMES or len("".join([*names, item.name])) > MAX_NAME_CHARACTERS:
            break
        names.append(item.name)
    return names
