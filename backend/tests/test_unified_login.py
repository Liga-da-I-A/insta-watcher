"""Unified Login (Meta apps created since late 2026): system user token on graph.facebook.com,
account id from /me/assigned_instagram_accounts, "me/..." paths sent to the account id."""

from collections.abc import AsyncIterator
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import utcnow
from app.meta.client import UNIFIED_GRAPH_HOST, MetaClient, is_unified_token
from app.meta.errors import ConfirmedRejection
from app.models import Account
from app.tokens import refresh_token_if_due, set_account_token
from tests.conftest import strong_secrets

META_APP_ID = "1122334455667788"
CONFIG_ID = "9988776655443322"
REDIRECT = "https://insta.exemplo.com/api/instagram/callback"
STATE = "s" * 12 + "abcdEFGH_-12"
CODE = "AQB" + "c" * 60
TOKEN = "EAAunified" + "x" * 80
IG_ID = "17841400000000099"
BASE = f"{UNIFIED_GRAPH_HOST}/v27.0"
ASSIGNED = f"{BASE}/me/assigned_instagram_accounts"


def assigned(rows: list[dict[str, str]] | None = None) -> respx.Route:
    data = [{"id": IG_ID, "username": "liga"}] if rows is None else rows
    return respx.get(ASSIGNED).mock(return_value=httpx.Response(200, json={"data": data}))


@pytest.fixture
async def meta() -> AsyncIterator[MetaClient]:
    async with httpx.AsyncClient() as http:
        yield MetaClient(http, "v25.0", "v27.0")


def test_token_kind() -> None:
    assert is_unified_token(TOKEN)
    assert not is_unified_token("IGAAabc")


@respx.mock
async def test_me_reads_the_assigned_account(meta: MetaClient) -> None:
    route = assigned()
    me = await meta.me(TOKEN)
    assert me == {"user_id": IG_ID, "username": "liga"}
    assert route.calls.last.request.headers["authorization"] == f"Bearer {TOKEN}"


@respx.mock
async def test_no_assigned_account_is_a_clear_rejection(meta: MetaClient) -> None:
    assigned([])
    with pytest.raises(ConfirmedRejection, match="no Instagram account assigned"):
        await meta.me(TOKEN)


@respx.mock
async def test_me_paths_go_to_the_account_id_on_graph_facebook(meta: MetaClient) -> None:
    lookup = assigned()
    send = respx.post(f"{BASE}/{IG_ID}/messages").mock(
        return_value=httpx.Response(200, json={"recipient_id": "1", "message_id": "m1"})
    )
    media = respx.get(f"{BASE}/{IG_ID}/media").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "9"}]})
    )
    profile = respx.get(f"{BASE}/{IG_ID}").mock(
        return_value=httpx.Response(200, json={"id": IG_ID})
    )
    reply = respx.post(f"{BASE}/c1/replies").mock(
        return_value=httpx.Response(200, json={"id": "r1"})
    )
    subscribe = respx.post(f"{BASE}/{IG_ID}/subscribed_apps").mock(
        return_value=httpx.Response(200, json={"success": True})
    )

    assert await meta.send_private_reply(TOKEN, "c1", "oi") == "m1"
    assert await meta.list_media(TOKEN) == [{"id": "9"}]
    await meta.get(TOKEN, "me", {"fields": "user_id,username,followers_count"})
    assert await meta.reply_to_comment(TOKEN, "c1", "valeu") == "r1"
    await meta.subscribe(TOKEN, "comments,messages,messaging_postbacks")

    assert send.called and media.called and reply.called and subscribe.called
    # "user_id" is an Instagram Login field; graph.facebook.com calls it "id".
    assert profile.calls.last.request.url.params["fields"] == "id,username,followers_count"
    assert lookup.call_count == 1  # learned once per token


async def test_instagram_login_tokens_keep_graph_instagram(meta: MetaClient) -> None:
    with respx.mock:
        route = respx.post("https://graph.instagram.com/v25.0/me/messages").mock(
            return_value=httpx.Response(200, json={"message_id": "m2"})
        )
        assert await meta.send_private_reply("IGAAtoken123", "c1", "oi") == "m2"
        assert route.called


# ---- dashboard login and stored token -----------------------------------------------------


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        database_url=database_url,
        meta_app_id=META_APP_ID,
        meta_login_config_id=CONFIG_ID,
        **{**strong_secrets(), "instagram_app_secret": ""},
    )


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


async def test_info_and_start_use_facebook_login_with_config(api: httpx.AsyncClient) -> None:
    info = (await api.get("/api/v1/account/oauth")).json()
    assert info["available"] is True
    assert "instagram_manage_messages" in info["scopes"]

    response = await api.post(
        "/api/v1/account/oauth/start", json={"redirect_uri": REDIRECT, "state": STATE}
    )
    assert response.status_code == 200, response.text
    url = urlsplit(response.json()["authorize_url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://www.facebook.com/dialog/oauth"
    query = parse_qs(url.query)
    assert query["client_id"] == [META_APP_ID]
    assert query["config_id"] == [CONFIG_ID]
    assert query["redirect_uri"] == [REDIRECT]
    assert query["response_type"] == ["code"]
    assert query["state"] == [STATE]
    assert "scope" not in query


@respx.mock
async def test_exchange_stores_the_system_user_token_and_subscribes(
    api: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    code = respx.get(f"{BASE}/oauth/access_token").mock(
        return_value=httpx.Response(200, json={"access_token": TOKEN, "token_type": "bearer"})
    )
    assigned()
    subscribe = respx.post(f"{BASE}/{IG_ID}/subscribed_apps").mock(
        return_value=httpx.Response(200, json={"success": True})
    )
    response = await api.post(
        "/api/v1/account/oauth/exchange", json={"redirect_uri": REDIRECT, "code": CODE}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["username"] == "liga"
    assert body["webhook_subscribed_at"] is not None
    assert TOKEN not in response.text and CODE not in response.text

    params = code.calls.last.request.url.params
    assert params["client_id"] == META_APP_ID
    assert params["client_secret"] == settings.meta_app_secret.get_secret_value()
    assert params["redirect_uri"] == REDIRECT
    assert params["code"] == CODE
    assert subscribe.calls.last.request.url.params["subscribed_fields"] == (
        "comments,messages,messaging_postbacks"
    )
    async with sf() as session:
        account = await session.get(Account, 1)
    assert account is not None
    assert account.ig_user_id == IG_ID
    assert account.token_expires_at is None


@respx.mock
async def test_pasted_unified_token_is_never_refreshed(
    sf: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    assigned()
    async with httpx.AsyncClient() as http:
        meta = MetaClient(http, "v25.0", "v27.0")
        then = utcnow() - timedelta(days=50)
        info = await set_account_token(sf, settings, meta, TOKEN, now=then)
        assert info.ig_user_id == IG_ID
        refresh = respx.get(url__regex=r".*refresh_access_token.*")
        assert await refresh_token_if_due(sf, settings, meta) is False
        assert not refresh.called
