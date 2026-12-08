"""MCP server at /mcp: auth, the tool list, each read tool on seeded data and the writes."""

import asyncio
import hmac
import inspect
import json
import secrets
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.mcp_server as mcp_module
from app.config import Settings
from app.db import utcnow
from app.factory import create_app
from app.insights import SNAPSHOT_AUDIENCE, SNAPSHOT_PROFILE, SNAPSHOT_STATUS
from app.models import (
    Account,
    Campaign,
    ChatMessage,
    Contact,
    Delivery,
    DeliveryStatus,
    InsightDay,
    InsightMedia,
    InsightSnapshot,
    MediaAsset,
    OpsEvent,
    Origin,
    PostStatus,
    ScheduledPost,
)
from app.tokens import TokenCipher
from tests.conftest import strong_secrets
from tests.factories import POST_ID, add_campaign

MCP_TOKEN = secrets.token_hex(32)
COMMENT_TEXT = "quero o ebook secreto"
HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json"}

READ_TOOLS = {
    "get_status",
    "get_insights_summary",
    "list_recent_posts",
    "list_campaigns",
    "get_campaign",
    "list_deliveries",
    "list_conversations",
    "get_conversation",
    "list_scheduled_posts",
    "list_unattached_media",
}
WRITE_TOOLS = {
    "create_campaign",
    "pause_campaign",
    "resume_campaign",
    "schedule_post",
    "reschedule_post",
    "cancel_scheduled_post",
}


def plain_settings(database_url: str, **extra: Any) -> Settings:
    return Settings(_env_file=None, database_url=database_url, **strong_secrets(), **extra)  # type: ignore[call-arg]


@pytest.fixture
def settings(database_url: str, tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        database_url=database_url,
        media_dir=str(tmp_path / "media"),
        public_url="https://insta.exemplo.com",
        mcp_token=MCP_TOKEN,
        **strong_secrets(),
    )


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    """The lifespan runs in its own task: the SDK's task group must be entered and left by the
    same task, and pytest runs fixture setup and teardown in different ones."""
    application = create_app(settings)
    started, stop = asyncio.Event(), asyncio.Event()

    async def run() -> None:
        async with application.router.lifespan_context(application):
            started.set()
            await stop.wait()

    task = asyncio.create_task(run())
    await started.wait()
    yield application
    stop.set()
    await task


@pytest.fixture
async def http(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


@pytest.fixture
def sf(app: FastAPI) -> async_sessionmaker[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = app.state.session_factory
    return factory


async def rpc(
    http: httpx.AsyncClient,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    token: str | None = MCP_TOKEN,
) -> httpx.Response:
    headers = dict(HEADERS)
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    return await http.post("/mcp", headers=headers, json=body)


async def call(http: httpx.AsyncClient, name: str, **arguments: Any) -> dict[str, Any]:
    response = await rpc(http, "tools/call", {"name": name, "arguments": arguments})
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()["result"]
    return result


async def ok(http: httpx.AsyncClient, name: str, **arguments: Any) -> Any:
    result = await call(http, name, **arguments)
    assert result["isError"] is False, result["content"]
    assert len(result["content"]) == 1
    assert "structuredContent" not in result  # one copy of the answer, not two
    return json.loads(result["content"][0]["text"])


async def error(http: httpx.AsyncClient, name: str, **arguments: Any) -> str:
    result = await call(http, name, **arguments)
    assert result["isError"] is True, result
    return str(result["content"][0]["text"])


async def add_account(sf: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    blob = TokenCipher(settings.encryption_key.get_secret_value()).encrypt("IGAA" + "x" * 60)
    async with sf() as session, session.begin():
        session.add(
            Account(
                id=1,
                ig_user_id="17841400000000001",
                username="dono",
                token_encrypted=blob,
                token_set_at=utcnow(),
                token_expires_at=utcnow() + timedelta(days=40),
            )
        )


async def add_upload(sf: async_sessionmaker[AsyncSession], post_id: int | None = None) -> int:
    async with sf() as session, session.begin():
        asset = MediaAsset(
            public_token=secrets.token_hex(32),
            content_type="image/jpeg",
            size_bytes=1000,
            width=1080,
            height=1350,
            post_id=post_id,
        )
        session.add(asset)
        await session.flush()
        return asset.id


async def ops_messages(sf: async_sessionmaker[AsyncSession]) -> list[tuple[str, str]]:
    async with sf() as session:
        rows = await session.scalars(select(OpsEvent).order_by(OpsEvent.id))
        return [(e.source, e.message) for e in rows]


# ---- auth --------------------------------------------------------------------------------


async def test_disabled_without_token(database_url: str) -> None:
    """Without MCP_TOKEN the route does not exist, with or without a token in the request."""
    settings = plain_settings(database_url)
    assert settings.mcp_token is None
    application = create_app(settings)
    async with (
        application.router.lifespan_context(application),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=application), base_url="http://t") as c,
    ):
        for headers in (HEADERS, {**HEADERS, "authorization": f"Bearer {MCP_TOKEN}"}):
            response = await c.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1})
            assert response.status_code == 404


async def test_missing_token_is_401_without_detail(http: httpx.AsyncClient) -> None:
    response = await rpc(http, "tools/list", token=None)
    assert response.status_code == 401
    assert response.content == b""
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "header",
    [
        f"Bearer {secrets.token_hex(32)}",
        f"Bearer {MCP_TOKEN[:-1]}",
        f"Basic {MCP_TOKEN}",
        MCP_TOKEN,
        "Bearer ",
    ],
)
async def test_wrong_token_is_401(http: httpx.AsyncClient, header: str) -> None:
    response = await http.post(
        "/mcp",
        headers={**HEADERS, "authorization": header},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert response.status_code == 401
    assert response.content == b""


async def test_right_token_lists_tools(http: httpx.AsyncClient) -> None:
    response = await rpc(http, "tools/list")
    assert response.status_code == 200
    assert response.json()["result"]["tools"]


async def test_get_stream_is_not_offered(http: httpx.AsyncClient) -> None:
    """Nothing is ever pushed from the server, so no idle event stream is held open."""
    headers = {"accept": "text/event-stream", "authorization": f"Bearer {MCP_TOKEN}"}
    response = await http.get("/mcp", headers=headers)
    assert response.status_code == 405
    assert (await http.get("/mcp", headers={"accept": "text/event-stream"})).status_code == 401


async def test_body_size_is_capped(http: httpx.AsyncClient) -> None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"x": "a" * 300_000}}
    headers = {**HEADERS, "authorization": f"Bearer {MCP_TOKEN}"}
    response = await http.post("/mcp", headers=headers, json=body)
    assert response.status_code == 413


async def test_initialize_handshake(http: httpx.AsyncClient) -> None:
    response = await rpc(
        http,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    )
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["serverInfo"]["name"] == "insta-watcher"
    assert "cannot send messages" in result["instructions"]


async def test_token_compared_in_constant_time(
    http: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[bytes, bytes]] = []
    real = hmac.compare_digest

    def spy(a: Any, b: Any) -> bool:
        seen.append((a, b))
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    wrong = secrets.token_hex(32)
    assert (await rpc(http, "tools/list", token=wrong)).status_code == 401
    assert (await rpc(http, "tools/list")).status_code == 200
    assert (wrong.encode(), MCP_TOKEN.encode()) in seen
    assert (MCP_TOKEN.encode(), MCP_TOKEN.encode()) in seen


@pytest.mark.parametrize(
    "value",
    ["short", "changeme" * 10, "a" * 64, "0123456789abcdef" * 3],
)
def test_weak_mcp_token_refused(value: str) -> None:
    with pytest.raises(ValidationError) as caught:
        plain_settings("sqlite+aiosqlite://", mcp_token=value)
    assert value not in str(caught.value.errors(include_input=False))


def test_empty_mcp_token_means_off() -> None:
    settings = plain_settings("sqlite+aiosqlite://", mcp_token="")
    assert settings.mcp_token is None


async def test_token_never_logged(
    http: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    await rpc(http, "tools/list")
    await rpc(http, "tools/list", token=secrets.token_hex(32))
    await ok(http, "list_campaigns")
    assert MCP_TOKEN not in caplog.text


# ---- the tool list -----------------------------------------------------------------------


async def tools(http: httpx.AsyncClient) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = (await rpc(http, "tools/list")).json()["result"]["tools"]
    return result


async def test_tool_list(http: httpx.AsyncClient) -> None:
    listed = await tools(http)
    assert {t["name"] for t in listed} == READ_TOOLS | WRITE_TOOLS
    # What a client loads into the model's context for this server: keep it small.
    assert len(json.dumps(listed)) < 16_000
    for tool in listed:
        assert tool["description"], tool["name"]
        assert tool["inputSchema"]["type"] == "object"
        assert "outputSchema" not in tool, tool["name"]
        read_only = (tool.get("annotations") or {}).get("readOnlyHint") is True
        assert read_only == (tool["name"] in READ_TOOLS), tool["name"]


async def test_no_tool_sends_messages_or_touches_secrets(http: httpx.AsyncClient) -> None:
    """The allowlist above is the whole surface. Nothing that sends, replies, or reaches the
    token, the settings or the global pause."""
    forbidden = ("send", "reply", "message", "dm", "comment", "token", "secret", "setting")
    for tool in await tools(http):
        words = tool["name"].split("_")
        assert not any(word in forbidden for word in words), tool["name"]
        assert tool["name"] not in {"pause_sending", "resume_sending", "delete_campaign"}
    # The module never reaches the Meta client nor the chat outbox, the two ways out.
    source = inspect.getsource(mcp_module)
    for way_out in ("state.meta", "MetaClient", "enqueue_outbox", "ChatOutbox(", "Job("):
        assert way_out not in source


# ---- read tools --------------------------------------------------------------------------


async def test_get_status(
    http: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    before = await ok(http, "get_status")
    assert before["account"] is None
    assert before["token_valid"] is False
    await add_account(sf, settings)
    await add_campaign(sf)
    status = await ok(http, "get_status")
    assert status["account"]["username"] == "dono"
    assert status["account"]["token_days_left"] in (39, 40)
    assert status["token_valid"] is True
    assert status["active_campaigns"] == 1
    assert status["rate_limit"] == {"used": 0, "limit": 750}
    assert status["can_publish"] is True
    text = json.dumps(status)
    assert "token_encrypted" not in text and "IGAA" not in text


async def seed_insights(sf: async_sessionmaker[AsyncSession]) -> None:
    now = utcnow()
    async with sf() as session, session.begin():
        for i, reach in enumerate([100, 900, 300]):
            session.add(
                InsightMedia(
                    media_id=f"1790000000000000{i}",
                    posted_at=now - timedelta(days=i + 1),
                    media_type="IMAGE",
                    product_type="FEED",
                    caption="legenda " + "x" * 400 if i == 1 else f"post {i}",
                    permalink=f"https://www.instagram.com/p/{i}/",
                    like_count=10 * i,
                    comments_count=i,
                    metrics={"reach": reach, "views": reach * 2},
                    terms={},
                )
            )
        for i in range(3):
            day = (now - timedelta(days=i + 1)).date().isoformat()
            session.add(
                InsightDay(
                    day=day,
                    metrics={"reach": 50, "views": 80},
                    followers_count=1000 - i * 5,
                    complete=True,
                )
            )
        session.add(
            InsightSnapshot(
                key=SNAPSHOT_PROFILE,
                data={"username": "dono", "followers_count": 1000, "media_count": 3},
            )
        )
        session.add(
            InsightSnapshot(
                key=SNAPSHOT_STATUS,
                data={"finished_at": now.isoformat(), "partial": False, "errors": []},
            )
        )
        session.add(
            InsightSnapshot(
                key=SNAPSHOT_AUDIENCE,
                data={
                    "window_days": 28,
                    "followers": {
                        "city": {f"Cidade {i}": float(i) for i in range(10)},
                        "gender": {"F": 60.0, "M": 40.0},
                    },
                    "online_followers": {str(h): float(h) for h in range(24)},
                },
            )
        )


async def test_get_insights_summary(
    http: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    await seed_insights(sf)
    summary = await ok(http, "get_insights_summary", days=30, top_posts=2)
    assert summary["profile"]["followers_count"] == 1000
    assert summary["days_with_data"] == 3
    assert summary["totals"] == {"reach": 150.0, "views": 240.0}
    assert summary["followers_change"] == 10
    assert [p["metrics"]["reach"] for p in summary["best_posts"]] == [900.0, 300.0]
    assert len(summary["best_posts"][0]["caption"]) <= 203
    audience = summary["audience"]
    assert len(audience["followers_city"]) == 5
    assert audience["best_hours"] == [23, 22, 21]
    by_likes = await ok(http, "get_insights_summary", rank_by="likes", top_posts=1)
    assert by_likes["best_posts"][0]["like_count"] == 20


async def test_list_recent_posts(
    http: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    await seed_insights(sf)
    page = await ok(http, "list_recent_posts", limit=2)
    assert page["total"] == 3
    assert [p["id"] for p in page["posts"]] == ["17900000000000000", "17900000000000001"]
    assert page["posts"][0]["kind"] == "FEED"
    assert page["posts"][1]["caption"].endswith("...")
    rest = await ok(http, "list_recent_posts", limit=2, offset=2)
    assert [p["id"] for p in rest["posts"]] == ["17900000000000002"]


async def test_campaigns_read(
    http: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    active = await add_campaign(sf, name="ativa")
    paused = await add_campaign(sf, name="parada", is_active=False)
    listed = await ok(http, "list_campaigns")
    assert [c["name"] for c in listed["campaigns"]] == ["ativa", "parada"]
    assert listed["campaigns"][0]["triggers"] == ["comments"]
    only = await ok(http, "list_campaigns", active_only=True)
    assert [c["id"] for c in only["campaigns"]] == [active.id]
    full = await ok(http, "get_campaign", campaign_id=paused.id)
    assert full["dm_message"] == "Aqui está: https://exemplo.com"
    assert "not found" in await error(http, "get_campaign", campaign_id=999)


async def test_list_deliveries_never_shows_text(
    http: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    campaign = await add_campaign(sf)
    async with sf() as session, session.begin():
        for i, status in enumerate([DeliveryStatus.SENT, DeliveryStatus.FAILED]):
            session.add(
                Delivery(
                    campaign_id=campaign.id,
                    origin=Origin.WEBHOOK,
                    source_id=f"c_{i}",
                    actor_id="1",
                    actor_username="fan",
                    text=COMMENT_TEXT,
                    matched_keyword="ebook",
                    status=status,
                )
            )
    page = await ok(http, "list_deliveries", limit=1)
    assert len(page["items"]) == 1
    assert page["items"][0]["status"] == "FAILED"
    assert "text" not in page["items"][0]
    assert page["next_cursor"] is not None
    rest = await ok(http, "list_deliveries", before=page["next_cursor"])
    assert [d["status"] for d in rest["items"]] == ["SENT"]
    failed = await ok(http, "list_deliveries", status="FAILED")
    assert len(failed["items"]) == 1
    raw = (await rpc(http, "tools/call", {"name": "list_deliveries", "arguments": {}})).text
    assert COMMENT_TEXT not in raw


async def test_conversations_read(
    http: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    now = utcnow()
    async with sf() as session, session.begin():
        contact = Contact(
            ig_user_id="28542923325365400",
            username="fan",
            last_inbound_at=now - timedelta(hours=1),
            tags=["lead"],
            messages_in=3,
        )
        session.add(contact)
        await session.flush()
        for i in range(3):
            session.add(
                ChatMessage(
                    contact_id=contact.id,
                    direction="IN",
                    source="USER",
                    mid=f"mid_{i}",
                    text=f"mensagem {i}",
                    created_at=now - timedelta(minutes=10 - i),
                )
            )
        contact_id = contact.id
    inbox = await ok(http, "list_conversations", view="open")
    assert inbox["total"] == 1
    assert inbox["contacts"][0]["username"] == "fan"
    assert inbox["contacts"][0]["last_text"] == "mensagem 2"
    assert inbox["tags"] == ["lead"]
    detail = await ok(http, "get_conversation", contact_id=contact_id, limit=2)
    assert [m["text"] for m in detail["messages"]] == ["mensagem 1", "mensagem 2"]
    assert "not found" in await error(http, "get_conversation", contact_id=999)


async def test_calendar_and_uploads_read(
    http: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    free = await add_upload(sf)
    async with sf() as session, session.begin():
        post = ScheduledPost(kind="IMAGE", caption="oi", scheduled_at=utcnow() + timedelta(days=2))
        session.add(post)
        await session.flush()
        post_id = post.id
    await add_upload(sf, post_id=post_id)
    calendar = await ok(http, "list_scheduled_posts")
    assert [p["id"] for p in calendar["posts"]] == [post_id]
    assert calendar["posts"][0]["editable"] is True
    assert calendar["truncated"] is False
    uploads = await ok(http, "list_unattached_media")
    assert [u["id"] for u in uploads["items"]] == [free]
    assert "62 days" in await error(
        http,
        "list_scheduled_posts",
        start="2026-12-01T00:00:00Z",
        end="2027-03-01T00:00:00Z",
    )


# ---- writes ------------------------------------------------------------------------------


CAMPAIGN = {
    "name": "ebook",
    "keywords": ["ebook"],
    "match_any_post": True,
    "dm_message": "Aqui está o link",
    "link_url": "https://exemplo.com/ebook",
}


async def test_create_campaign_starts_paused_and_is_audited(
    http: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    created = await ok(http, "create_campaign", campaign=CAMPAIGN)
    assert created["is_active"] is False
    assert created["keywords"] == ["ebook"]
    events = await ops_messages(sf)
    assert events == [("MCP", f"campaign {created['id']} created via MCP (paused)")]
    resumed = await ok(http, "resume_campaign", campaign_id=created["id"])
    assert resumed["is_active"] is True
    paused = await ok(http, "pause_campaign", campaign_id=created["id"])
    assert paused["is_active"] is False
    assert [m for _, m in await ops_messages(sf)][1:] == [
        f"campaign {created['id']} resumed via MCP",
        f"campaign {created['id']} paused via MCP",
    ]
    assert "not found" in await error(http, "pause_campaign", campaign_id=999)
    active = await ok(http, "create_campaign", campaign={**CAMPAIGN, "is_active": True})
    assert active["is_active"] is True


@pytest.mark.parametrize(
    "change",
    [
        {"match_any_post": False},  # comments need a post or match_any_post
        {"post_id": POST_ID},  # both a post and match_any_post
        {"link_url": "http://exemplo.com"},  # https only
        {"link_url": "https://user:pw@exemplo.com"},  # no credentials
        {"keywords": ["!!!"]},  # no letters or digits
        {"link_button_label": "x" * 21},  # Meta's button limit
        {"trigger_comments": False, "match_any_post": False},  # no trigger left
        {"unknown_field": 1},  # extra fields are refused, like the admin API
    ],
)
async def test_create_campaign_applies_admin_validation(
    http: httpx.AsyncClient,
    sf: async_sessionmaker[AsyncSession],
    app: FastAPI,
    settings: Settings,
    change: dict[str, Any],
) -> None:
    body = {**CAMPAIGN, **change}
    await error(http, "create_campaign", campaign=body)
    admin = await http.post(
        "/api/v1/campaigns",
        json=body,
        headers={"authorization": f"Bearer {settings.api_admin_token.get_secret_value()}"},
    )
    assert admin.status_code == 422
    async with sf() as session:
        assert await session.scalar(select(func.count()).select_from(Campaign)) == 0


async def test_schedule_reschedule_and_cancel(
    http: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession], app: FastAPI
) -> None:
    first, second = await add_upload(sf), await add_upload(sf)
    when = (utcnow() + timedelta(days=1)).isoformat()
    app.state.publisher_wake.clear()
    post = await ok(
        http,
        "schedule_post",
        kind="CAROUSEL",
        media_ids=[second, first],
        scheduled_at=when,
        caption="  nova coleção #moda  ",
    )
    assert post["status"] == "SCHEDULED"
    assert post["caption"] == "nova coleção #moda"
    assert [m["id"] for m in post["media"]] == [second, first]
    assert app.state.publisher_wake.is_set()
    assert (await ok(http, "list_unattached_media"))["items"] == []

    later = (utcnow() + timedelta(days=3)).isoformat()
    moved = await ok(http, "reschedule_post", post_id=post["id"], scheduled_at=later)
    assert moved["scheduled_at"][:16] == later[:16]
    assert moved["caption"] == "nova coleção #moda"

    cancelled = await ok(http, "cancel_scheduled_post", post_id=post["id"])
    assert cancelled == {"post_id": post["id"], "cancelled": True}
    assert len((await ok(http, "list_unattached_media"))["items"]) == 2
    assert [m for s, m in await ops_messages(sf) if s == "MCP"] == [
        f"post {post['id']} scheduled via MCP (CAROUSEL)",
        f"post {post['id']} rescheduled via MCP",
        f"post {post['id']} cancelled via MCP",
    ]


async def test_schedule_rules_are_the_dashboard_rules(
    http: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    one = await add_upload(sf)
    tomorrow = (utcnow() + timedelta(days=1)).isoformat()
    assert "2 to 10" in await error(
        http, "schedule_post", kind="CAROUSEL", media_ids=[one], scheduled_at=tomorrow
    )
    assert "timezone" in await error(
        http, "schedule_post", kind="IMAGE", media_ids=[one], scheduled_at="2030-01-01T10:00:00"
    )
    assert "past" in await error(
        http, "schedule_post", kind="IMAGE", media_ids=[one], scheduled_at="2020-01-01T10:00:00Z"
    )
    assert "not found" in await error(
        http, "schedule_post", kind="IMAGE", media_ids=[9999], scheduled_at=tomorrow
    )
    hashtags = " ".join(f"#t{i}" for i in range(31))
    assert "hashtags" in await error(
        http,
        "schedule_post",
        kind="IMAGE",
        media_ids=[one],
        scheduled_at=tomorrow,
        caption=hashtags,
    )
    await error(http, "schedule_post", kind="REELS", media_ids=[one], scheduled_at=tomorrow)
    async with sf() as session:
        assert await session.scalar(select(func.count()).select_from(ScheduledPost)) == 0


async def test_schedule_a_reel(
    http: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    """A reel goes through the same rules as in the dashboard: one video, cover inside it."""
    async with sf() as session, session.begin():
        video = MediaAsset(
            public_token=secrets.token_hex(32),
            content_type="video/mp4",
            size_bytes=5_000_000,
            width=1080,
            height=1920,
            duration_ms=12_000,
        )
        session.add(video)
        await session.flush()
        video_id = video.id
    uploads = (await ok(http, "list_unattached_media"))["items"]
    assert uploads[0]["content_type"] == "video/mp4" and uploads[0]["duration_ms"] == 12_000
    tomorrow = (utcnow() + timedelta(days=1)).isoformat()
    assert "after the end" in await error(
        http,
        "schedule_post",
        kind="REELS",
        media_ids=[video_id],
        scheduled_at=tomorrow,
        thumb_offset_ms=20_000,
    )
    assert "images only" in await error(
        http, "schedule_post", kind="IMAGE", media_ids=[video_id], scheduled_at=tomorrow
    )
    post = await ok(
        http,
        "schedule_post",
        kind="REELS",
        media_ids=[video_id],
        scheduled_at=tomorrow,
        caption="bastidores",
        share_to_feed=False,
        thumb_offset_ms=3_000,
    )
    assert post["kind"] == "REELS" and post["media"][0]["kind"] == "VIDEO"
    assert post["share_to_feed"] is False and post["thumb_offset_ms"] == 3_000


async def test_cancel_refuses_published_posts(
    http: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    async with sf() as session, session.begin():
        post = ScheduledPost(
            kind="IMAGE",
            caption="já foi",
            scheduled_at=utcnow() - timedelta(days=1),
            status=PostStatus.PUBLISHED,
            published_at=utcnow() - timedelta(days=1),
        )
        session.add(post)
        await session.flush()
        post_id = post.id
    assert "cannot be cancelled" in await error(http, "cancel_scheduled_post", post_id=post_id)
    assert "cannot be edited" in await error(
        http,
        "reschedule_post",
        post_id=post_id,
        scheduled_at=(utcnow() + timedelta(days=1)).isoformat(),
    )
    assert "not found" in await error(http, "cancel_scheduled_post", post_id=999)
