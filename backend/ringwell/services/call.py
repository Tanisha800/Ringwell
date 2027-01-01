"""What the server remembers about one call. The caller and the LLM cannot change it."""

import uuid
from dataclasses import dataclass, field

from ringwell.services.customers import CallerIdentity
from ringwell.services.errors import EmergencyReported


@dataclass
class CallState:
    # The saved call, from start_call.
    call_id: uuid.UUID
    identity: CallerIdentity = field(default_factory=CallerIdentity)
    # How many times the caller has spoken. A change can only be confirmed after the caller
    # has replied to the read-back, so this must rise only when the caller really speaks.
    caller_turns: int = 0
    # Once set, this stays set. Booking does not start again on a call with an emergency.
    emergency: bool = False

    def caller_spoke(self) -> None:
        self.caller_turns += 1

    def refuse_after_emergency(self) -> None:
        if self.emergency:
            raise EmergencyReported("An emergency was reported on this call")
