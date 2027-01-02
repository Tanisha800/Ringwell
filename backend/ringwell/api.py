"""The web API: python -m ringwell.api

A browser asks it for a call, and gets what it needs to join one LiveKit room. It never gets
an API key.
"""

import hmac
import ipaddress
import json
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from livekit import api as livekit
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ringwell.db.session import Database
from ringwell.services.call_limits import TIME_TO_JOIN, issue_pass
from ringwell.services.context import BusinessContext, read_clock
from ringwell.services.errors import BusinessNotFound, TooManyCalls
from ringwell.settings import (
    AGENT_NAME,
    CallLimits,
    DatabaseSettings,
    LiveKitSettings,
    WebSettings,
)

# Not the usual 8000, which other projects on the same computer often use. The web app's
# default address in frontend/lib/api.ts must match.
PORT = 8010


class BusinessChoice(BaseModel):
    """What a visitor may know about a business before calling it."""

    slug: str
    name: str


class CallRequest(BaseModel):
    """Only the business. Anything else, such as a speech provider, is refused."""

    model_config = ConfigDict(extra="forbid")

    business: str = Field(max_length=100, description="The short name of the business")


class CallResponse(BaseModel):
    """What LiveKit's browser library needs, with the names its documentation uses."""

    server_url: str
    participant_token: str


def create_app(
    database: Database,
    settings: LiveKitSettings,
    limits: CallLimits,
    web: WebSettings,
    clock: Callable[[], datetime] = read_clock,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await database.close()

    app = FastAPI(title="Ringwell", lifespan=lifespan)
    # Without this, browsers would not let our own pages, on another address, use the API.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[web.origin],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @app.get("/businesses")
    async def list_businesses() -> list[BusinessChoice]:
        """The businesses a visitor can call."""
        return [
            BusinessChoice(slug=item.slug, name=item.name)
            for item in await database.list_businesses()
        ]

    @app.post("/calls", status_code=201)
    async def start_call(body: CallRequest, request: Request) -> CallResponse:
        """Allow one call to a business, if the limits permit it."""
        businesses = {item.slug: item.id for item in await database.list_businesses()}
        business_id = businesses.get(body.business)
        if business_id is None:
            raise HTTPException(404, "This business is not available")

        visitor = _name_visitor(request, settings)
        try:
            async with database.business_session(business_id) as session:
                context = await BusinessContext.load(session, business_id, clock())
                pass_id = await issue_pass(context, limits, visitor)
        except BusinessNotFound as error:
            raise HTTPException(404, str(error)) from None
        except TooManyCalls as error:
            headers = {"Retry-After": str(error.retry_after_seconds)}
            raise HTTPException(429, str(error), headers) from None
        return CallResponse(
            server_url=settings.url,
            participant_token=_create_token(settings, business_id, pass_id),
        )

    return app


def _name_visitor(request: Request, settings: LiveKitSettings) -> str:
    """Tell visitors apart without saving their network address."""
    address = ipaddress.ip_address(request.client.host)
    if address.version == 6:
        # One home or phone has a whole block of these to choose from.
        address = ipaddress.ip_network((address, 64), strict=False).network_address
    secret = settings.api_secret.get_secret_value().encode()
    return hmac.digest(secret, f"visitor {address}".encode(), "sha256").hex()


def _create_token(settings: LiveKitSettings, business_id: uuid.UUID, pass_id: uuid.UUID) -> str:
    """Let the holder join one room, where the agent will meet them.

    LiveKit signs the whole token, so the browser can read these IDs but not change them.
    """
    room = f"call-{pass_id}"
    agent = livekit.RoomAgentDispatch(
        agent_name=AGENT_NAME,
        metadata=json.dumps({"business_id": str(business_id), "pass_id": str(pass_id)}),
    )
    return (
        livekit.AccessToken(
            settings.api_key.get_secret_value(), settings.api_secret.get_secret_value()
        )
        .with_identity("caller")
        # Only the time to join. The agent ends the call when its own time is up.
        .with_ttl(TIME_TO_JOIN)
        .with_grants(
            livekit.VideoGrants(
                room_join=True,
                room=room,
                can_publish_sources=["microphone"],
                can_publish_data=False,
                can_update_own_metadata=False,
            )
        )
        # Agents are not counted, so nobody else can join the caller's room.
        .with_room_config(livekit.RoomConfiguration(max_participants=1, agents=[agent]))
        .to_jwt()
    )


def main() -> int:
    try:
        app = create_app(
            Database(DatabaseSettings()), LiveKitSettings(), CallLimits(), WebSettings()
        )
    except ValidationError as error:  # A missing or invalid setting. Values are not shown.
        prefix = {"LiveKitSettings": "LIVEKIT_", "CallLimits": "CALL_", "WebSettings": "WEB_"}.get(
            error.title, "DB_"
        )
        for problem in error.errors(include_input=False):
            print(f"{prefix}{str(problem['loc'][0]).upper()}: {problem['msg']}", file=sys.stderr)
        return 1
    uvicorn.run(app, host="127.0.0.1", port=PORT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
