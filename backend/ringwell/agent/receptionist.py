"""The agent itself. Text chat and voice use the same one."""

from livekit.agents import Agent, llm

from ringwell.agent.call_session import CallSession
from ringwell.agent.human_tool import build_human_tool
from ringwell.agent.prompt import build_instructions
from ringwell.agent.tools import build_read_tools
from ringwell.agent.write_tools import build_write_tools

# LiveKit stops a turn that uses more tool steps than this, and then says nothing. Its default
# of 3 is too few to find a booking, check times, and prepare a change in one turn.
MAX_TOOL_STEPS = 8


class Receptionist(Agent):
    def __init__(self, session: CallSession) -> None:
        super().__init__(
            instructions=build_instructions(session.config, session.clock()),
            tools=build_tools(session),
        )


def build_tools(session: CallSession) -> list[llm.Tool]:
    return [*build_read_tools(session), *build_write_tools(session), build_human_tool(session)]
