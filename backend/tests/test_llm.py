"""Checks which model is created, and that the fake model behaves like a real one."""

import pytest
from livekit.agents import Agent, AgentSession, APIConnectionError, function_tool, llm
from livekit.plugins import google, groq
from pydantic import ValidationError

from fake_llm import FakeLLM, ToolCall
from ringwell.llm import create_llm
from ringwell.settings import LLMSettings


@pytest.fixture(autouse=True)
def no_real_settings(monkeypatch: pytest.MonkeyPatch):
    """Keep these tests independent of the developer's own keys."""
    for name in ("LLM_PROVIDER", "LLM_MODEL", "GOOGLE_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def settings(**values: str) -> LLMSettings:
    return LLMSettings(_env_file=None, **values)


async def test_gemini_is_the_default():
    model = create_llm(settings(google_api_key="example"))

    assert isinstance(model, google.LLM)
    assert model.model == "gemini-3.5-flash-lite"


async def test_environment_variables_choose_the_provider_and_model(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "example")
    default = create_llm(settings())
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-20b")
    chosen = create_llm(settings())

    assert isinstance(default, groq.LLM)
    assert default.model == "openai/gpt-oss-120b"
    assert chosen.model == "openai/gpt-oss-20b"


@pytest.mark.parametrize(
    ("provider", "other_key", "missing"),
    [
        ("gemini", "groq_api_key", "GOOGLE_API_KEY"),
        ("groq", "google_api_key", "GROQ_API_KEY"),
    ],
)
def test_the_chosen_provider_needs_its_own_key(provider: str, other_key: str, missing: str):
    with pytest.raises(ValueError, match=f"{missing} is not set"):
        create_llm(settings(provider=provider, **{other_key: "example"}))


def test_a_blank_key_counts_as_missing(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "")

    with pytest.raises(ValueError, match="GOOGLE_API_KEY is not set"):
        create_llm(settings())


def test_an_unknown_provider_is_rejected():
    with pytest.raises(ValidationError, match="'gemini' or 'groq'"):
        settings(provider="fake")


async def test_gemini_never_switches_to_paid_vertex_ai(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "example")

    assert create_llm(settings(google_api_key="example")).provider == "Gemini"


def test_keys_are_hidden_when_settings_are_printed():
    printed = repr(settings(google_api_key="google-example", groq_api_key="groq-example"))

    assert "google-example" not in printed
    assert "groq-example" not in printed


class Receptionist(Agent):
    def __init__(self) -> None:
        super().__init__(instructions="Answer the caller.")

    @function_tool
    async def opening_time(self, day: str) -> str:
        """Look up when the business opens."""
        return f"{day}: 09:00"


async def test_fake_llm_drives_a_livekit_conversation():
    fake = FakeLLM([ToolCall("opening_time", {"day": "Monday"}), "We open at nine."])

    async with AgentSession(llm=fake) as session:
        await session.start(Receptionist())
        result = await session.run(user_input="When do you open on Monday?")

    result.expect.next_event().is_function_call(name="opening_time", arguments={"day": "Monday"})
    result.expect.next_event().is_function_call_output(output="Monday: 09:00")
    message = result.expect.next_event().is_message(role="assistant")
    assert message.event().item.text_content == "We open at nine."
    result.expect.no_more_events()

    first, second = fake.requests
    assert len(first.tools) == 1
    assert "function_call_output" not in [item.type for item in first.chat_ctx.items]
    assert "function_call_output" in [item.type for item in second.chat_ctx.items]
    assert fake.unused_replies == []


async def test_fake_llm_can_fail_like_a_real_one():
    fake = FakeLLM([APIConnectionError("offline", retryable=False)])

    with pytest.raises(APIConnectionError, match="offline"):
        await fake.chat(chat_ctx=llm.ChatContext.empty()).collect()


async def test_fake_llm_reports_an_unexpected_request():
    with pytest.raises(AssertionError, match="more often than the test expected"):
        FakeLLM([]).chat(chat_ctx=llm.ChatContext.empty())
