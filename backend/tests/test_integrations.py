"""Apify and OpenRouter from the dashboard: login buttons (PKCE), paste, disconnect, renewal."""

from collections.abc import AsyncIterator
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.apify import APIFY_HOST
from app.config import Settings
from app.db import utcnow
from app.integrations import (
    APIFY_AUTHORIZE_URL,
    APIFY_REGISTER_URL,
    APIFY_TOKEN_URL,
    OPENROUTER_AUTHORIZE_URL,
    OPENROUTER_EXCHANGE_URL,
    Integrations,
)
from app.models import Integration, OAuthClient
from app.openrouter import OPENROUTER_HOST
from tests.conftest import strong_secrets

APIFY_REDIRECT = "https://insta.exemplo.com/api/integrations/apify/callback"
OR_REDIRECT = "https://insta.exemplo.com/api/integrations/openrouter/callback"
STATE = "s" * 12 + "abcdEFGH_-12"
CHALLENGE = "c" * 43
VERIFIER = "v" * 64
CODE = "code-" + "x" * 40
ACCESS = "apify_access_" + "a" * 40
ACCESS2 = "apify_access_" + "b" * 40
REFRESH = "apify_refresh_" + "r" * 40
OR_KEY = "sk-or-v1-" + "k" * 64
ENV_OR_KEY = "sk-or-v1-" + "e" * 64
ME = f"{APIFY_HOST}/v2/users/me"
OR_KEY_INFO = f"{OPENROUTER_HOST}/api/v1/key"


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings(_env_file=None, database_url=database_url, **strong_secrets())  # type: ignore[call-arg]


@pytest.fixture
async def api(app: FastAPI, settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    headers = {"authorization": f"Bearer {settings.api_admin_token.get_secret_value()}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://t", headers=headers) as c:
        yield c


@pytest.fixture
def sf(app: FastAPI) -> async_sessionmaker[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = app.state.session_factory
    return factory


def keys(app: FastAPI) -> Integrations:
    k: Integrations = app.state.integrations
    return k


def mock_apify(expires_in: int = 3600) -> dict[str, respx.Route]:
    return {
        "register": respx.post(APIFY_REGISTER_URL).mock(
            return_value=httpx.Response(201, json={"client_id": "client123"})
        ),
        "token": respx.post(APIFY_TOKEN_URL).mock(
            return_value=httpx.Response(
                200,
                json={"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": expires_in},
            )
        ),
        "me": respx.get(ME).mock(
            return_value=httpx.Response(200, json={"data": {"id": "u1", "username": "dono"}})
        ),
    }


async def test_nothing_connected_by_default(api: httpx.AsyncClient) -> None:
    body = (await api.get("/api/v1/integrations")).json()
    assert body["apify"] == {
        "provider": "apify",
        "connected": False,
        "source": None,
        "label": None,
        "connected_at": None,
    }
    assert body["openrouter"]["connected"] is False


async def test_needs_the_admin_token(app: FastAPI) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        assert (await c.get("/api/v1/integrations")).status_code == 401


# ---- Apify login ----


@respx.mock
async def test_apify_start_registers_once_and_sends_pkce(
    api: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    routes = mock_apify()
    payload = {"redirect_uri": APIFY_REDIRECT, "state": STATE, "code_challenge": CHALLENGE}
    first = await api.post("/api/v1/integrations/apify/login/start", json=payload)
    await api.post("/api/v1/integrations/apify/login/start", json=payload)
    assert first.status_code == 200
    url = urlsplit(first.json()["authorize_url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == APIFY_AUTHORIZE_URL
    query = parse_qs(url.query)
    assert query["client_id"] == ["client123"]
    assert query["redirect_uri"] == [APIFY_REDIRECT]
    assert query["state"] == [STATE]
    assert query["code_challenge"] == [CHALLENGE]
    assert query["code_challenge_method"] == ["S256"]
    # The client is registered once per return address, then reused.
    assert routes["register"].call_count == 1
    async with sf() as session:
        stored = await session.get(OAuthClient, ("apify", APIFY_REDIRECT))
    assert stored is not None and stored.client_id == "client123"


@respx.mock
async def test_apify_exchange_stores_encrypted_and_goes_live(
    app: FastAPI, api: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    routes = mock_apify()
    response = await api.post(
        "/api/v1/integrations/apify/login/exchange",
        json={"redirect_uri": APIFY_REDIRECT, "code": CODE, "code_verifier": VERIFIER},
    )
    assert response.status_code == 200
    assert response.json()["source"] == "login"
    assert response.json()["label"] == "dono"
    form = parse_qs(routes["token"].calls.last.request.content.decode())
    assert form["code_verifier"] == [VERIFIER]
    assert form["grant_type"] == ["authorization_code"]
    async with sf() as session:
        row = await session.get(Integration, "apify")
    assert row is not None and row.client_id == "client123"
    assert ACCESS.encode() not in row.secret_encrypted
    assert row.refresh_encrypted is not None and REFRESH.encode() not in row.refresh_encrypted
    assert keys(app).apify is not None
    # The competitors page sees it at once, without a restart.
    page = (await api.get("/api/v1/competitors")).json()
    assert page["collect_enabled"] is True


@respx.mock
async def test_apify_refused_login_stores_nothing(
    api: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    mock_apify()
    respx.post(APIFY_TOKEN_URL).mock(
        return_value=httpx.Response(400, json={"error": "invalid_grant"})
    )
    response = await api.post(
        "/api/v1/integrations/apify/login/exchange",
        json={"redirect_uri": APIFY_REDIRECT, "code": CODE, "code_verifier": VERIFIER},
    )
    assert response.status_code == 422
    assert "invalid_grant" in response.json()["error"]["message"]
    async with sf() as session:
        assert await session.get(Integration, "apify") is None


@respx.mock
async def test_apify_token_is_renewed_before_it_expires(
    app: FastAPI, api: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    routes = mock_apify()
    await api.post(
        "/api/v1/integrations/apify/login/exchange",
        json={"redirect_uri": APIFY_REDIRECT, "code": CODE, "code_verifier": VERIFIER},
    )
    async with sf() as session, session.begin():
        await session.execute(
            update(Integration).values(expires_at=utcnow() + timedelta(seconds=30))
        )
    await keys(app).load()
    routes["token"].mock(
        return_value=httpx.Response(200, json={"access_token": ACCESS2, "expires_in": 3600})
    )
    client = keys(app).apify
    assert client is not None
    await client.me()
    assert routes["me"].calls.last.request.headers["authorization"] == f"Bearer {ACCESS2}"
    form = parse_qs(routes["token"].calls.last.request.content.decode())
    assert form["grant_type"] == ["refresh_token"] and form["refresh_token"] == [REFRESH]
    # Saved: a restart keeps the new token, and the old refresh token when none came back.
    await keys(app).load()
    async with sf() as session:
        row = await session.get(Integration, "apify")
    assert row is not None and row.expires_at is not None and row.expires_at > utcnow()


@respx.mock
async def test_apify_401_renews_once_and_retries(app: FastAPI, api: httpx.AsyncClient) -> None:
    routes = mock_apify()
    await api.post(
        "/api/v1/integrations/apify/login/exchange",
        json={"redirect_uri": APIFY_REDIRECT, "code": CODE, "code_verifier": VERIFIER},
    )
    routes["me"].mock(
        side_effect=[
            httpx.Response(401, json={"error": {"message": "expired"}}),
            httpx.Response(200, json={"data": {"username": "dono"}}),
        ]
    )
    routes["token"].mock(
        return_value=httpx.Response(200, json={"access_token": ACCESS2, "expires_in": 3600})
    )
    client = keys(app).apify
    assert client is not None
    assert await client.me() == "dono"
    assert routes["me"].calls.last.request.headers["authorization"] == f"Bearer {ACCESS2}"


async def test_redirect_must_match_the_provider(api: httpx.AsyncClient) -> None:
    response = await api.post(
        "/api/v1/integrations/apify/login/start",
        json={"redirect_uri": OR_REDIRECT, "state": STATE, "code_challenge": CHALLENGE},
    )
    assert response.status_code == 422


async def test_redirect_must_be_https_outside_localhost(api: httpx.AsyncClient) -> None:
    response = await api.post(
        "/api/v1/integrations/openrouter/login/start",
        json={
            "redirect_uri": "http://insta.exemplo.com/api/integrations/openrouter/callback",
            "state": STATE,
            "code_challenge": CHALLENGE,
        },
    )
    assert response.status_code == 422


# ---- OpenRouter login ----


async def test_openrouter_start_builds_the_pkce_url(api: httpx.AsyncClient) -> None:
    response = await api.post(
        "/api/v1/integrations/openrouter/login/start",
        json={"redirect_uri": OR_REDIRECT, "state": STATE, "code_challenge": CHALLENGE},
    )
    url = urlsplit(response.json()["authorize_url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == OPENROUTER_AUTHORIZE_URL
    query = parse_qs(url.query)
    assert query == {
        "callback_url": [OR_REDIRECT],
        "code_challenge": [CHALLENGE],
        "code_challenge_method": ["S256"],
    }


@respx.mock
async def test_openrouter_exchange_switches_the_chat_ai_on(
    app: FastAPI, api: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    exchange = respx.post(OPENROUTER_EXCHANGE_URL).mock(
        return_value=httpx.Response(200, json={"key": OR_KEY, "user_id": "u1"})
    )
    respx.get(OR_KEY_INFO).mock(
        return_value=httpx.Response(200, json={"data": {"label": "sk-or-v1-kkk...kkk"}})
    )
    assert (await api.get("/api/v1/chat/config")).json()["ai_available"] is False
    response = await api.post(
        "/api/v1/integrations/openrouter/login/exchange",
        json={"redirect_uri": OR_REDIRECT, "code": CODE, "code_verifier": VERIFIER},
    )
    assert response.status_code == 200
    assert response.json()["source"] == "login"
    sent = exchange.calls.last.request
    assert b'"code_verifier":"' + VERIFIER.encode() in sent.content.replace(b" ", b"")
    assert (await api.get("/api/v1/chat/config")).json()["ai_available"] is True
    async with sf() as session:
        row = await session.get(Integration, "openrouter")
    assert row is not None and OR_KEY.encode() not in row.secret_encrypted


# ---- paste and disconnect ----


@respx.mock
async def test_pasted_key_is_checked_first(api: httpx.AsyncClient) -> None:
    respx.get(OR_KEY_INFO).mock(return_value=httpx.Response(401, json={}))
    response = await api.put("/api/v1/integrations/openrouter/key", json={"key": OR_KEY})
    assert response.status_code == 422
    assert OR_KEY not in response.text


@respx.mock
async def test_disconnect_falls_back_to_the_env_key(database_url: str) -> None:
    from app.factory import create_app

    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, database_url=database_url, openrouter_api_key=ENV_OR_KEY, **strong_secrets()
    )
    app = create_app(settings)
    respx.get(OR_KEY_INFO).mock(return_value=httpx.Response(200, json={"data": {"label": "x"}}))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        headers = {"authorization": f"Bearer {settings.api_admin_token.get_secret_value()}"}
        async with httpx.AsyncClient(
            transport=transport, base_url="http://t", headers=headers
        ) as c:
            assert (await c.get("/api/v1/integrations")).json()["openrouter"]["source"] == "env"
            pasted = await c.put("/api/v1/integrations/openrouter/key", json={"key": OR_KEY})
            assert pasted.json()["source"] == "pasted"
            back = await c.delete("/api/v1/integrations/openrouter")
            assert back.json()["source"] == "env"
            sf: async_sessionmaker[AsyncSession] = app.state.session_factory
            async with sf() as session:
                assert (await session.scalars(select(Integration))).all() == []
