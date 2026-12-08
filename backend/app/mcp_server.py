"""MCP server: lets an AI client (Claude, ChatGPT, Cursor...) read this account's data and manage
its automations, over Streamable HTTP at /mcp, inside the API process.

What it can do is fixed by the tools below, and on purpose it is narrower than the dashboard:

- read: status, insights, posts, campaigns, deliveries (never the comment text), conversations,
  the calendar and the uploads waiting for a post;
- manage: create, pause and resume campaigns; schedule, reschedule and cancel posts made from
  media already uploaded in the dashboard.

No tool sends a DM, a private reply or a comment reply, and none touches the Instagram token,
the secrets, the settings or the global pause. Every write goes through the same validation as
the dashboard (app.campaigns, app.schedule) and leaves an ops event with source MCP.

Auth: a static bearer token (MCP_TOKEN), compared in constant time. Without MCP_TOKEN the route
does not exist (404). The SDK runs stateless with JSON responses: no session state to keep
between requests, and nothing streams through the gateway.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, TypeVar

from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp, StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.responses import Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api_models import (
    CampaignOut,
    ContactDetail,
    ContactsPage,
    DeliveryCounts,
    InsightPost,
    ScheduledPostOut,
    ScheduleKind,
    StatusAccount,
    StatusJobs,
    StatusRateLimit,
)
from app.campaigns import CampaignInput, set_campaign_state
from app.campaigns import create_campaign as store_campaign
from app.config import Settings
from app.db import utcnow
from app.meta.signature import tokens_equal
from app.models import (
    AccountStatus,
    InsightMedia,
    PostKind,
    PostStatus,
    ScheduledPost,
)
from app.ops import OpsLevel, OpsSource, record
from app.publisher import PostError
from app.queries import (
    campaign_view,
    campaign_views,
    contact_detail,
    contacts_page,
    deliveries_page,
    find_contact,
    insight_post,
    insights_view,
)
from app.schedule import (
    check_range,
    create_post,
    delete_post,
    post_out,
    scheduled_in_range,
    unattached_media,
    update_post,
)
from app.status import collect_status

MCP_PATH = "/mcp"
# Tool calls are small JSON. The gateway caps bodies at 1 MB; this is the SDK's own cap.
MAX_BODY_BYTES = 256 * 1024
CAPTION_EXCERPT = 200
TOP_AUDIENCE = 5

SessionFactory = async_sessionmaker[AsyncSession]
_Fn = TypeVar("_Fn", bound=Callable[..., Any])

INSTRUCTIONS = """\
insta-watcher automates one Instagram professional account: keyword campaigns that answer \
comments, story replies and DMs with a DM (the automation sends, never this server), a chat \
inbox and a calendar of scheduled posts.

You can read the account's status, insights, posts, campaigns, deliveries, conversations and \
calendar, create/pause/resume campaigns, and schedule, move or cancel posts made from images \
the owner already uploaded in the dashboard. You cannot send messages or comment replies, \
change the Instagram token or settings, delete campaigns or pause all sending: the owner does \
that in the dashboard. Conversations and deliveries contain personal data of third parties: \
use them only for what the owner asked. Dates are ISO 8601 with a timezone."""

READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
PERSONAL = "Contains personal data of people who wrote to the account; handle with care."


# ---- auth --------------------------------------------------------------------------------


class BearerAuth:
    """ASGI wrapper: only requests with `Authorization: Bearer <MCP_TOKEN>` get through.

    Anything else is a 401 with an empty body, so a probe learns nothing. The comparison is
    constant time (hmac.compare_digest), like the admin token's.
    """

    def __init__(self, app: ASGIApp, token: SecretStr) -> None:
        self.app = app
        self._token = token

    def allowed(self, scope: Scope) -> bool:
        raw = next((v for k, v in scope.get("headers", []) if k == b"authorization"), b"")
        scheme, _, given = raw.decode("latin-1").partition(" ")
        if scheme.lower() != "bearer":
            # Still compare, so a missing scheme costs the same as a wrong token.
            tokens_equal("", self._token.get_secret_value())
            return False
        return tokens_equal(given.strip(), self._token.get_secret_value())

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self.allowed(scope):
            await Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})(
                scope, receive, send
            )
            return
        if scope.get("method") == "GET":
            # GET would open an event stream for server-initiated messages. Stateless with JSON
            # answers, this server never sends any, so the stream would only sit open (and get
            # cut by tunnels and proxies). The spec allows 405 for "no stream here".
            await Response(status_code=405, headers={"Allow": "POST, DELETE"})(scope, receive, send)
            return
        await self.app(scope, receive, send)


# ---- outputs -----------------------------------------------------------------------------


class Overview(BaseModel):
    account: StatusAccount | None = Field(description="null before the Instagram token is set")
    token_valid: bool = Field(description="the stored Instagram token works (never shown)")
    active_campaigns: int
    last_webhook_at: datetime | None
    pending_webhook_events: int
    jobs: StatusJobs = Field(description="DM queue by state")
    rate_limit: StatusRateLimit = Field(
        description="private replies sent in the last 60 minutes and the hourly limit"
    )
    unresolved_errors: int
    upcoming_posts: int = Field(description="scheduled posts waiting to be published")
    can_publish: bool = Field(description="PUBLIC_URL is set, so scheduled posts can go out")


class PostSummary(BaseModel):
    id: str
    posted_at: datetime
    kind: str = Field(description="REELS or FEED")
    media_type: str
    caption: str | None = Field(description=f"first {CAPTION_EXCERPT} characters")
    permalink: str | None
    like_count: int | None
    comments_count: int | None
    metrics: dict[str, float] = Field(description="Meta's names: reach, views, saved, shares...")


class RecentPosts(BaseModel):
    posts: list[PostSummary]
    total: int = Field(description="posts in the local copy")
    synced_at: datetime | None = Field(description="last insights sync")


class ProfileSummary(BaseModel):
    username: str | None = None
    name: str | None = None
    followers_count: int | None = None
    follows_count: int | None = None
    media_count: int | None = None


class AudienceSummary(BaseModel):
    window_days: int
    followers_age: dict[str, float] | None
    followers_gender: dict[str, float] | None
    followers_city: dict[str, float] | None = Field(description=f"top {TOP_AUDIENCE}")
    followers_country: dict[str, float] | None = Field(description=f"top {TOP_AUDIENCE}")
    reach_by_follow_type: dict[str, float] | None
    best_hours: list[int] = Field(
        description="local hours (0-23) with the most followers online, best first"
    )


class InsightsSummary(BaseModel):
    synced_at: datetime | None
    partial: bool = Field(description="the last sync did not finish everything")
    missing_permission: bool = Field(description="the token lacks the insights permission")
    profile: ProfileSummary | None
    period_days: int
    days_with_data: int
    totals: dict[str, float] = Field(description="account metrics summed over the period")
    followers_change: int | None
    best_posts: list[PostSummary]
    audience: AudienceSummary | None


class CampaignSummary(BaseModel):
    id: int
    name: str
    is_active: bool
    triggers: list[str] = Field(description="comments, story_replies, messages")
    keywords: list[str]
    match_mode: str
    post_id: str | None
    match_any_post: bool
    has_link: bool
    follow_gate_enabled: bool
    deliveries: DeliveryCounts


class CampaignList(BaseModel):
    campaigns: list[CampaignSummary]


class DeliverySummary(BaseModel):
    """One automated answer. The text of the comment or message is never included."""

    id: int
    created_at: datetime
    campaign_id: int
    campaign_name: str
    trigger: str
    origin: str
    media_id: str | None
    actor_username: str | None
    matched_keyword: str | None
    status: str
    attempts: int
    dm_sent_at: datetime | None
    error_message: str | None
    public_reply_status: str | None
    gate_state: str | None
    followup_status: str | None
    anonymized: bool


class DeliveryList(BaseModel):
    items: list[DeliverySummary]
    next_cursor: int | None = Field(description="pass as `before` for the next page")


class Calendar(BaseModel):
    start: datetime
    end: datetime
    posts: list[ScheduledPostOut]
    truncated: bool = Field(description="more posts in the range than `limit`")
    can_publish: bool = Field(description="PUBLIC_URL is set, so scheduled posts can go out")


class Upload(BaseModel):
    id: int = Field(description="use in schedule_post's media_ids")
    width: int
    height: int
    size_bytes: int
    content_type: str = Field(description="image/jpeg, or video/mp4 or video/quicktime for a reel")
    duration_ms: int | None = Field(default=None, description="videos only")
    uploaded_at: datetime
    removed_after: datetime = Field(description="deleted then if no post uses it")


class Uploads(BaseModel):
    items: list[Upload]


class Cancelled(BaseModel):
    post_id: int
    cancelled: bool


class McpCampaignInput(CampaignInput):
    """CampaignInput with every rule of the dashboard and CLI. Only the default differs: a
    campaign made by an AI client starts paused, so the owner reviews it before it answers."""

    is_active: bool = Field(
        default=False, description="false (default) creates it paused; resume it after review"
    )


# ---- helpers -----------------------------------------------------------------------------


def _excerpt(text: str | None) -> str | None:
    if text is None or len(text) <= CAPTION_EXCERPT:
        return text
    return text[:CAPTION_EXCERPT] + "..."


def _post_summary(full: InsightPost) -> PostSummary:
    return PostSummary(
        id=full.id,
        posted_at=full.posted_at,
        kind=full.kind,
        media_type=full.media_type,
        caption=_excerpt(full.caption),
        permalink=full.permalink,
        like_count=full.like_count,
        comments_count=full.comments_count,
        metrics=full.metrics,
    )


def _top(values: dict[str, float] | None, n: int = TOP_AUDIENCE) -> dict[str, float] | None:
    if values is None:
        return None
    return dict(sorted(values.items(), key=lambda kv: kv[1], reverse=True)[:n])


def _rank_value(post: PostSummary, metric: str) -> float:
    if metric in post.metrics:
        return post.metrics[metric]
    if metric == "likes":
        return float(post.like_count or 0)
    if metric == "comments":
        return float(post.comments_count or 0)
    return -1.0


def _campaign_summary(c: CampaignOut) -> CampaignSummary:
    triggers = [
        name
        for name, on in (
            ("comments", c.trigger_comments),
            ("story_replies", c.trigger_story_replies),
            ("messages", c.trigger_messages),
        )
        if on
    ]
    return CampaignSummary(
        id=c.id,
        name=c.name,
        is_active=c.is_active,
        triggers=triggers,
        keywords=c.keywords,
        match_mode=c.match_mode,
        post_id=c.post_id,
        match_any_post=c.match_any_post,
        has_link=c.link_url is not None,
        follow_gate_enabled=c.follow_gate_enabled,
        deliveries=c.deliveries,
    )


async def _audit(sf: SessionFactory, message: str) -> None:
    """Ops event for a change made through MCP. Ids and states only, never user text."""
    async with sf() as session, session.begin():
        record(session, OpsSource.MCP, OpsLevel.INFO, message)


# ---- the server --------------------------------------------------------------------------


def build_server(app: FastAPI) -> MCPServer:
    """The tools. They read app.state at call time, so the lifespan must have run."""
    server = MCPServer(name="insta-watcher", instructions=INSTRUCTIONS)

    def tool(description: str, annotations: ToolAnnotations) -> Callable[[_Fn], _Fn]:
        # Unstructured: the result is one JSON text block. With structured output the SDK
        # would also send it a second time (structuredContent) and publish an output schema
        # per tool, which more than triples what a client loads into the model's context.
        return server.tool(
            description=description, annotations=annotations, structured_output=False
        )

    def sf() -> SessionFactory:
        factory: SessionFactory = app.state.session_factory
        return factory

    def settings() -> Settings:
        value: Settings = app.state.settings
        return value

    def wake_publisher() -> None:
        event: asyncio.Event | None = getattr(app.state, "publisher_wake", None)
        if event is not None:
            event.set()

    # ---- read ----------------------------------------------------------------------------

    @tool(
        description="Account status: token validity (the token itself is never shown), "
        "global pause, DM queue, hourly private-reply limit usage, last webhook, errors "
        "and scheduled posts waiting.",
        annotations=READ,
    )
    async def get_status() -> Overview:
        data = await collect_status(sf(), settings())
        async with sf()() as session:
            upcoming = await session.scalar(
                select(func.count())
                .select_from(ScheduledPost)
                .where(ScheduledPost.status == PostStatus.SCHEDULED)
            )
        account = data["account"]
        return Overview(
            **data,
            token_valid=account is not None and account["status"] == AccountStatus.ACTIVE,
            upcoming_posts=int(upcoming or 0),
            can_publish=settings().public_url is not None,
        )

    @tool(
        description="Account insights from the last sync (no call to Instagram): profile, "
        "account metrics summed over the last `days`, follower change, best posts ranked by "
        "`rank_by`, and audience (top ages, genders, cities, countries, best hours).",
        annotations=READ,
    )
    async def get_insights_summary(
        days: Annotated[int, Field(ge=1, le=90)] = 30,
        top_posts: Annotated[int, Field(ge=1, le=20)] = 5,
        rank_by: Literal[
            "reach", "views", "total_interactions", "saved", "shares", "likes", "comments"
        ] = "reach",
    ) -> InsightsSummary:
        lock: asyncio.Lock | None = getattr(app.state, "insights_lock", None)
        full = await insights_view(sf(), settings(), running=bool(lock and lock.locked()))
        since = utcnow() - timedelta(days=days)
        first_day = since.date().isoformat()
        period = [d for d in full.days if d.day >= first_day]
        totals: dict[str, float] = {}
        for d in period:
            for name, value in d.metrics.items():
                totals[name] = totals.get(name, 0.0) + value
        followers = [d.followers_count for d in period if d.followers_count is not None]
        posts = [_post_summary(p) for p in full.posts if p.posted_at >= since]
        posts.sort(key=lambda p: _rank_value(p, rank_by), reverse=True)
        audience = None
        if full.audience is not None:
            a = full.audience
            online = a.online_followers or {}
            audience = AudienceSummary(
                window_days=a.window_days,
                followers_age=a.followers.age if a.followers else None,
                followers_gender=a.followers.gender if a.followers else None,
                followers_city=_top(a.followers.city) if a.followers else None,
                followers_country=_top(a.followers.country) if a.followers else None,
                reach_by_follow_type=a.reach_by_follow_type,
                best_hours=[
                    int(h)
                    for h, _ in sorted(online.items(), key=lambda kv: kv[1], reverse=True)[:3]
                    if h.isdigit()
                ],
            )
        profile = full.profile
        return InsightsSummary(
            synced_at=full.sync.finished_at,
            partial=full.sync.partial,
            missing_permission=full.sync.missing_permission,
            profile=(
                ProfileSummary.model_validate(profile.model_dump()) if profile is not None else None
            ),
            period_days=days,
            days_with_data=len(period),
            totals={k: round(v, 2) for k, v in totals.items()},
            followers_change=(followers[-1] - followers[0]) if len(followers) >= 2 else None,
            best_posts=posts[:top_posts],
            audience=audience,
        )

    @tool(
        description="The account's recent posts and reels from the insights copy, newest "
        "first: id (use as a campaign's post_id), caption excerpt, permalink, type and metrics.",
        annotations=READ,
    )
    async def list_recent_posts(
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> RecentPosts:
        lock: asyncio.Lock | None = getattr(app.state, "insights_lock", None)
        async with sf()() as session:
            rows = await session.scalars(
                select(InsightMedia)
                .order_by(InsightMedia.posted_at.desc())
                .offset(offset)
                .limit(limit)
            )
            posts = [_post_summary(insight_post(m)) for m in rows]
            total = await session.scalar(select(func.count()).select_from(InsightMedia))
        sync = (await insights_view(sf(), settings(), running=bool(lock and lock.locked()))).sync
        return RecentPosts(posts=posts, total=int(total or 0), synced_at=sync.finished_at)

    @tool(
        description="Campaigns (not deleted), with triggers, keywords, target post and "
        "delivery counts by state. Use get_campaign for the full message and link.",
        annotations=READ,
    )
    async def list_campaigns(active_only: bool = False) -> CampaignList:
        views = await campaign_views(sf())
        return CampaignList(
            campaigns=[_campaign_summary(c) for c in views if c.is_active or not active_only]
        )

    @tool(
        description="One campaign in full: DM message, link, button, follow gate, public "
        "replies and delivery counts.",
        annotations=READ,
    )
    async def get_campaign(campaign_id: int) -> CampaignOut:
        out = await campaign_view(sf(), campaign_id)
        if out is None:
            raise ToolError("campaign not found")
        return out

    @tool(
        description="Recent deliveries (automated DMs), newest first, without the comment or "
        "message text. Includes the Instagram username of each person. " + PERSONAL,
        annotations=READ,
    )
    async def list_deliveries(
        campaign_id: int | None = None,
        status: Literal["PENDING", "SENT", "FAILED", "UNCONFIRMED"] | None = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
        before: Annotated[int | None, Field(description="next_cursor of the last page")] = None,
    ) -> DeliveryList:
        page = await deliveries_page(
            sf(), campaign_id=campaign_id, status=status, before=before, limit=limit
        )
        return DeliveryList(
            items=[DeliverySummary.model_validate(d.model_dump()) for d in page.items],
            next_cursor=page.next_cursor,
        )

    @tool(
        description="Chat inbox: people who wrote to the account, most recent first, with "
        "the last message (120 characters), tags and whether the 24 h window is open. "
        "view: all, open (wrote in the last 24 h) or human (automation paused). " + PERSONAL,
        annotations=READ,
    )
    async def list_conversations(
        search: Annotated[str | None, Field(max_length=64, description="username part")] = None,
        tag: Annotated[str | None, Field(max_length=32)] = None,
        view: Literal["all", "open", "human"] = "all",
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
    ) -> ContactsPage:
        return await contacts_page(
            sf(), search=search, tag=tag, view=view, offset=offset, limit=limit
        )

    @tool(
        description="One conversation, read-only: the contact, the last `limit` messages "
        "(oldest first), messages scheduled to go out and recent failed sends. " + PERSONAL,
        annotations=READ,
    )
    async def get_conversation(
        contact_id: int, limit: Annotated[int, Field(ge=1, le=200)] = 30
    ) -> ContactDetail:
        async with sf()() as session:
            contact = await find_contact(session, contact_id)
            if contact is None:
                raise ToolError("conversation not found")
            return await contact_detail(session, contact, message_limit=limit)

    @tool(
        description="Scheduled and published posts of the calendar in [start, end) (at most "
        "62 days; default: from 1 day ago to 30 days ahead), with status, caption and media.",
        annotations=READ,
    )
    async def list_scheduled_posts(
        start: datetime | None = None,
        end: datetime | None = None,
        limit: Annotated[int, Field(ge=1, le=50)] = 30,
    ) -> Calendar:
        now = utcnow()
        try:
            first, last = check_range(
                start or now - timedelta(days=1), end or now + timedelta(days=30)
            )
        except PostError as exc:
            raise ToolError(str(exc)) from None
        async with sf()() as session:
            posts = await scheduled_in_range(session, first, last)
            out = [await post_out(session, p) for p in posts[:limit]]
        return Calendar(
            start=first,
            end=last,
            posts=out,
            truncated=len(posts) > limit,
            can_publish=settings().public_url is not None,
        )

    @tool(
        description="Images and videos uploaded in the dashboard that no post uses yet, newest "
        "first. Their ids go in schedule_post. Unused uploads are deleted 24 h after upload. "
        "This server cannot upload media.",
        annotations=READ,
    )
    async def list_unattached_media(limit: Annotated[int, Field(ge=1, le=50)] = 20) -> Uploads:
        rows = await unattached_media(sf(), limit)
        return Uploads(
            items=[
                Upload(
                    id=a.id,
                    width=a.width,
                    height=a.height,
                    size_bytes=a.size_bytes,
                    content_type=a.content_type,
                    duration_ms=a.duration_ms,
                    uploaded_at=a.created_at,
                    removed_after=removed,
                )
                for a, removed in rows
            ]
        )

    # ---- manage --------------------------------------------------------------------------

    @tool(
        description="Create a keyword campaign, with the same rules as the dashboard. It "
        "starts paused unless is_active is true; resume_campaign turns it on. Once active, "
        "the automation DMs everyone whose comment (or story reply, or DM) matches a keyword. "
        "Comment campaigns need post_id (from list_recent_posts) or match_any_post.",
        annotations=ToolAnnotations(destructive_hint=False, open_world_hint=False),
    )
    async def create_campaign(campaign: McpCampaignInput) -> CampaignOut:
        created = await store_campaign(sf(), CampaignInput.model_validate(campaign.model_dump()))
        state = "active" if created.is_active else "paused"
        await _audit(sf(), f"campaign {created.id} created via MCP ({state})")
        out = await campaign_view(sf(), created.id)
        assert out is not None  # noqa: S101
        return out

    async def _set_active(campaign_id: int, active: bool) -> CampaignOut:
        if await set_campaign_state(sf(), campaign_id, active=active) is None:
            raise ToolError("campaign not found")
        await _audit(sf(), f"campaign {campaign_id} {'resumed' if active else 'paused'} via MCP")
        out = await campaign_view(sf(), campaign_id)
        assert out is not None  # noqa: S101
        return out

    @tool(
        description="Pause a campaign: it stops answering new comments and messages.",
        annotations=ToolAnnotations(idempotent_hint=True, open_world_hint=False),
    )
    async def pause_campaign(campaign_id: int) -> CampaignOut:
        return await _set_active(campaign_id, False)

    @tool(
        description="Resume (activate) a campaign: the automation starts DMing people whose "
        "comments or messages match its keywords. Confirm with the owner first.",
        annotations=ToolAnnotations(idempotent_hint=True, open_world_hint=False),
    )
    async def resume_campaign(campaign_id: int) -> CampaignOut:
        return await _set_active(campaign_id, True)

    @tool(
        description="Schedule a post from media already uploaded in the dashboard "
        "(list_unattached_media), in order. kind IMAGE takes 1 image, CAROUSEL 2 to 10 images, "
        "REELS exactly 1 video (share_to_feed: also in the feed grid; thumb_offset_ms: the "
        "cover frame, in ms from the start). "
        "Caption up to 2200 characters, 30 hashtags, 20 mentions. scheduled_at needs a "
        "timezone; up to 5 minutes in the past means now. The publisher posts it at that time.",
        annotations=ToolAnnotations(destructive_hint=False, open_world_hint=True),
    )
    async def schedule_post(
        kind: ScheduleKind,
        media_ids: Annotated[list[int], Field(min_length=1, max_length=10)],
        scheduled_at: datetime,
        caption: Annotated[str, Field(max_length=2200)] = "",
        share_to_feed: bool = True,
        thumb_offset_ms: Annotated[int | None, Field(ge=0)] = None,
    ) -> ScheduledPostOut:
        try:
            out = await create_post(
                sf(),
                kind=PostKind(kind),
                caption=caption,
                scheduled_at=scheduled_at,
                media_ids=media_ids,
                share_to_feed=share_to_feed,
                thumb_offset_ms=thumb_offset_ms,
            )
        except PostError as exc:
            raise ToolError(str(exc)) from None
        await _audit(sf(), f"post {out.id} scheduled via MCP ({out.kind})")
        wake_publisher()
        return out

    @tool(
        description="Move a scheduled, failed or missed post to a new time, optionally with a "
        "new caption. It goes back to SCHEDULED.",
        annotations=ToolAnnotations(destructive_hint=False, open_world_hint=True),
    )
    async def reschedule_post(
        post_id: int,
        scheduled_at: datetime,
        caption: Annotated[str | None, Field(max_length=2200)] = None,
    ) -> ScheduledPostOut:
        try:
            out = await update_post(sf(), post_id, scheduled_at=scheduled_at, caption=caption)
        except PostError as exc:
            raise ToolError(str(exc)) from None
        await _audit(sf(), f"post {post_id} rescheduled via MCP")
        wake_publisher()
        return out

    @tool(
        description="Cancel a post that has not been published (scheduled, failed or missed): "
        "it leaves the calendar and its images are freed. Published posts are not touched.",
        annotations=ToolAnnotations(destructive_hint=True, open_world_hint=False),
    )
    async def cancel_scheduled_post(post_id: int) -> Cancelled:
        try:
            await delete_post(sf(), post_id, only_unpublished=True)
        except PostError as exc:
            raise ToolError(str(exc)) from None
        await _audit(sf(), f"post {post_id} cancelled via MCP")
        return Cancelled(post_id=post_id, cancelled=True)

    return server


class McpMount:
    """The /mcp route and the session manager the app's lifespan must run."""

    def __init__(self, app: FastAPI, token: SecretStr) -> None:
        self.server = build_server(app)
        # Builds the session manager. The Starlette app it returns is not used: the route below
        # goes into the FastAPI app, and its lifespan runs the manager (run()).
        self.server.streamable_http_app(
            streamable_http_path=MCP_PATH,
            stateless_http=True,
            json_response=True,
            max_request_body_size=MAX_BODY_BYTES,
            # DNS rebinding protection checks Host and Origin against a list. Here every request
            # needs the bearer token, which a rebinding page does not have, and the public host
            # varies by install (domain, tunnel, proxy), so the check would only get in the way.
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )
        self.session_manager: StreamableHTTPSessionManager = self.server.session_manager
        self.route = Route(
            MCP_PATH,
            endpoint=BearerAuth(StreamableHTTPASGIApp(self.session_manager), token),
        )

    @contextlib.asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        async with self.session_manager.run():
            yield


def mount_mcp(app: FastAPI, token: SecretStr | None) -> McpMount | None:
    """Add /mcp to the app when MCP_TOKEN is set. Unset: no route, so /mcp is a 404."""
    if token is None:
        return None
    mount = McpMount(app, token)
    app.router.routes.append(mount.route)
    return mount
