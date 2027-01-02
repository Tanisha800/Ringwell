"""A language model that replies from a script, so tests use no network and no quota."""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from livekit.agents import llm
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions


@dataclass(frozen=True)
class ToolCall:
    """Makes the fake model call a tool."""

    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Confirm:
    """Makes the fake model call a tool again with the last confirmation_id it was given."""

    name: str

    def to_tool_call(self, chat_ctx: llm.ChatContext) -> ToolCall:
        outputs = [item.output for item in chat_ctx.items if item.type == "function_call_output"]
        ids = re.findall(r"'confirmation_id': '([^']+)'", " ".join(outputs))
        return ToolCall(self.name, {"confirmation_id": ids[-1]})


@dataclass(frozen=True)
class Request:
    """What the code under test sent to the model."""

    chat_ctx: llm.ChatContext
    tools: list[llm.Tool]


# A list makes the model call several tools at once.
Reply = str | ToolCall | list[ToolCall] | Confirm | Exception


class FakeLLM(llm.LLM):
    """Gives each reply once, in order. An exception as a reply is raised."""

    def __init__(self, replies: Iterable[Reply]) -> None:
        super().__init__()
        self.unused_replies = list(replies)
        self.requests: list[Request] = []

    @property
    def model(self) -> str:
        return "fake"

    @property
    def provider(self) -> str:
        return "fake"

    def chat(
        self,
        *,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool] | None = None,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
        **_options: Any,
    ) -> llm.LLMStream:
        # Copied, because the caller keeps adding to the same conversation.
        self.requests.append(Request(chat_ctx.copy(), list(tools or [])))
        if not self.unused_replies:
            raise AssertionError("The fake LLM was called more often than the test expected")
        reply = self.unused_replies.pop(0)
        if isinstance(reply, Confirm):
            reply = reply.to_tool_call(chat_ctx)
        return _FakeStream(
            self,
            reply,
            chat_ctx=chat_ctx,
            tools=tools or [],
            conn_options=conn_options,
        )


class _FakeStream(llm.LLMStream):
    def __init__(self, fake: FakeLLM, reply: Reply, **options: Any) -> None:
        self._reply = reply
        super().__init__(fake, **options)

    async def _run(self) -> None:
        match self._reply:
            case Exception():
                raise self._reply
            case ToolCall() | list():
                wanted = self._reply if isinstance(self._reply, list) else [self._reply]
                calls = [
                    llm.FunctionToolCall(
                        name=tool.name, arguments=json.dumps(tool.arguments), call_id=uuid4().hex
                    )
                    for tool in wanted
                ]
                self._send(llm.ChoiceDelta(role="assistant", tool_calls=calls))
            case str():
                # Sent in pieces, as a real model does.
                for piece in re.findall(r"\s*\S+", self._reply):
                    self._send(llm.ChoiceDelta(role="assistant", content=piece))

    def _send(self, delta: llm.ChoiceDelta) -> None:
        self._event_ch.send_nowait(llm.ChatChunk(id="fake", delta=delta))
