"""What the server remembers about one call. The caller and the LLM cannot change it."""

import uuid
from dataclasses import dataclass, field

from ringwell.services.customers import CallerIdentity


@dataclass
class CallState:
    call_id: uuid.UUID = field(default_factory=uuid.uuid4)
    identity: CallerIdentity = field(default_factory=CallerIdentity)
    # How many times the caller has spoken. A change can only be confirmed after the caller
    # has replied to the read-back, so this must rise only when the caller really speaks.
    caller_turns: int = 0

    def caller_spoke(self) -> None:
        self.caller_turns += 1
