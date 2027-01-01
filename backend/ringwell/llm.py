"""Creates the language model chosen in the settings.

The rest of the code uses LiveKit's `LLM` interface, so it never needs to know the provider.
"""

from livekit.agents import llm
from livekit.plugins import google, groq
from pydantic import SecretStr

from ringwell.settings import LLMSettings

# Named here so that a plugin update cannot quietly change the model.
DEFAULT_MODELS = {
    "gemini": "gemini-3.5-flash-lite",
    "groq": "openai/gpt-oss-120b",
}


def create_llm(settings: LLMSettings) -> llm.LLM:
    """Return the chosen model. Raises ValueError if its API key is missing."""
    model = settings.model or DEFAULT_MODELS[settings.provider]
    match settings.provider:
        case "gemini":
            key = _require_key("GOOGLE_API_KEY", settings.google_api_key)
            # Vertex AI is a paid service. An environment variable could otherwise select it.
            return google.LLM(model=model, api_key=key, vertexai=False)
        case "groq":
            return groq.LLM(
                model=model, api_key=_require_key("GROQ_API_KEY", settings.groq_api_key)
            )


def _require_key(name: str, key: SecretStr | None) -> str:
    if key is None:
        raise ValueError(f"{name} is not set")
    return key.get_secret_value()
