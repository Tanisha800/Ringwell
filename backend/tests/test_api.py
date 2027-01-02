"""Checks what a browser is given for a call, and what it is never given."""

import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import jwt
import pytest
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient
from livekit import api as livekit
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from desk import Desk
from factories import CONFIG
from ringwell import api
from ringwell.db.models import CallPass
from ringwell.settings import AGENT_NAME, CallLimits, LiveKitSettings, WebSettings

KEY = "live-key-example"
SECRET = "live-secret-example-that-is-long-enough"
SLUG = CONFIG["business"]["slug"]
PAGES = "https://pages.example.test"


@pytest.fixture
def app(desk: Desk) -> FastAPI:
    settings = LiveKitSettings(
        _env_file=None, url="wss://example.test", api_key=KEY, api_secret=SECRET
    )
    limits = CallLimits(_env_file=None, max_per_visitor_per_hour=2)
    web = WebSettings(_env_file=None, origin=PAGES)
    return api.create_app(desk.database, settings, limits, web, clock=lambda: desk.now)


@pytest.fixture
async def browser(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with browse(app) as client:
        yield client


def browse(app: FastAPI, address: str = "203.0.113.5") -> AsyncClient:
    transport = ASGITransport(app=app, client=(address, 1234), raise_app_exceptions=False)
    return AsyncClient(transport=transport, base_url="http://test")


async def test_a_visitor_sees_only_the_names_of_businesses(browser: AsyncClient):
    response = await browser.get("/businesses")

    assert response.status_code == 200
    assert response.json() == [{"slug": SLUG, "name": CONFIG["business"]["name"]}]


@pytest.mark.parametrize(("origin", "allowed"), [(PAGES, True), ("https://other.test", False)])
async def test_only_our_own_pages_can_use_the_api(browser: AsyncClient, origin: str, allowed: bool):
    asking = {"Origin": origin, "Access-Control-Request-Method": "POST"}
    # Browsers ask this first, because the request holds JSON.
    first = await browser.options(
        "/calls", headers=asking | {"Access-Control-Request-Headers": "content-type"}
    )
    listing = await browser.get("/businesses", headers={"Origin": origin})

    assert (first.status_code == 200) == allowed
    for response in (first, listing):
        seen_by = response.headers.get("Access-Control-Allow-Origin")
        assert seen_by == (PAGES if allowed else None)


def test_the_web_app_looks_for_the_api_where_it_runs():
    web_app = Path(__file__).parents[2] / "frontend/lib/api.ts"

    assert f'"http://127.0.0.1:{api.PORT}"' in web_app.read_text()


async def test_a_browser_gets_a_short_token_for_one_room(
    browser: AsyncClient, desk: Desk, owner_engine: Engine
):
    response = await browser.post("/calls", json={"business": SLUG})

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"server_url", "participant_token"}
    assert body["server_url"] == "wss://example.test"

    claims = livekit.TokenVerifier(KEY, SECRET).verify(body["participant_token"])
    with Session(owner_engine) as session:
        saved = session.scalars(select(CallPass)).one()
    assert claims.video.room_join is True
    assert claims.video.room == f"call-{saved.id}"
    assert claims.video.can_publish_sources == ["microphone"]
    assert claims.video.can_publish_data is False
    for power in ("room_create", "room_list", "room_admin", "room_record", "agent"):
        assert not getattr(claims.video, power)
    assert claims.room_config.max_participants == 1
    [agent] = claims.room_config.agents
    assert agent.agent_name == AGENT_NAME
    assert json.loads(agent.metadata) == {
        "business_id": str(desk.business_id),
        "pass_id": str(saved.id),
    }


async def test_a_token_only_lasts_long_enough_to_join(browser: AsyncClient):
    response = await browser.post("/calls", json={"business": SLUG})
    claims = jwt.decode(
        response.json()["participant_token"], SECRET, algorithms=["HS256"], issuer=KEY
    )

    assert claims["exp"] - claims["nbf"] == 120


async def test_keys_and_providers_are_never_sent(
    app: FastAPI, browser: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    responses = [
        await browser.post("/calls", json={"business": SLUG}),
        await browser.post("/calls", json={"business": "unknown"}),
        await browser.post("/calls", json={"business": SLUG, "speech_provider": "livekit"}),
        await browser.get("/openapi.json"),
    ]

    async def fail(*_arguments: object) -> None:
        raise RuntimeError(f"internal detail {SECRET}")

    monkeypatch.setattr(api, "issue_pass", fail)
    responses.append(await browser.post("/calls", json={"business": SLUG}))

    assert [item.status_code for item in responses] == [201, 404, 422, 200, 500]
    for response in responses:
        sent = response.text + str(response.headers)
        assert SECRET not in sent
        assert "internal detail" not in sent
        assert "assemblyai" not in sent.casefold()


async def test_the_limit_says_when_to_try_again(app: FastAPI, browser: AsyncClient):
    for _ in range(2):
        assert (await browser.post("/calls", json={"business": SLUG})).status_code == 201
    refused = await browser.post("/calls", json={"business": SLUG})

    assert refused.status_code == 429
    assert refused.headers["Retry-After"] == "3600"
    assert "try again later" in refused.json()["detail"]
    async with browse(app, "203.0.113.6") as another:
        assert (await another.post("/calls", json={"business": SLUG})).status_code == 201


async def test_addresses_are_not_saved_and_one_ipv6_network_is_one_visitor(
    app: FastAPI, owner_engine: Engine
):
    for address in ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9", "2001:db8:1:3::1"):
        async with browse(app, address) as client:
            assert (await client.post("/calls", json={"business": SLUG})).status_code == 201

    with Session(owner_engine) as session:
        first, second, third = session.scalars(select(CallPass.visitor).order_by(CallPass.id))
    assert first == second != third
    assert len(first) == 64


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LIVEKIT_URL", ""),
        ("LIVEKIT_URL", "pasted-example"),
        ("LIVEKIT_API_KEY", ""),
        ("LIVEKIT_API_SECRET", ""),
        ("LIVEKIT_API_SECRET", "\u2022" * 32),
        ("WEB_ORIGIN", "*"),
        ("WEB_ORIGIN", "https://pages.example.test/"),
    ],
)
def test_a_missing_setting_stops_the_start(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str, value: str
):
    good = {
        "LIVEKIT_URL": "wss://example.test",
        "LIVEKIT_API_KEY": KEY,
        "LIVEKIT_API_SECRET": SECRET,
    }
    for item, text in (good | {name: value}).items():
        monkeypatch.setenv(item, text)
    # Ignore the developer's own file.
    monkeypatch.setattr(api, "LiveKitSettings", make_settings_without_a_file())
    monkeypatch.setattr(api.uvicorn, "run", lambda *_a, **_k: pytest.fail("It started"))

    assert api.main() == 1
    printed = capsys.readouterr().err
    assert printed.startswith(f"{name}: ")
    assert "example" not in printed


def make_settings_without_a_file() -> Callable[[], LiveKitSettings]:
    return lambda: LiveKitSettings(_env_file=None)
