"""Admin API, called only by the dashboard's server (BFF). Bearer API_ADMIN_TOKEN required."""

import asyncio
from datetime import datetime, timedelta
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy import String, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import login_throttle
from app.api_models import (
    OAUTH_CALLBACK_PATH,
    AccountOut,
    CampaignOut,
    CampaignPatch,
    CampaignStats,
    DayStats,
    DeliveryCounts,
    DeliveryOut,
    DeliveryPage,
    LimitsOut,
    MatchTestIn,
    MatchTestOut,
    McpInfoOut,
    McpTokenOut,
    OAuthExchangeIn,
    OAuthInfoOut,
    OAuthStartIn,
    OAuthStartOut,
    OpsEventOut,
    PostOut,
    ReconcileOut,
    RetryIn,
    StatusOut,
    ThrottleKeyIn,
    ThrottleOut,
    TokenIn,
    WebhookEventOut,
)
from app.campaigns import (
    GATE_MESSAGE_MAX_CHARS,
    KEYWORD_MAX_CHARS,
    LINK_MAX_CHARS,
    MAX_KEYWORDS,
    MAX_PUBLIC_REPLIES,
    NAME_MAX_CHARS,
    PUBLIC_REPLY_MAX_CHARS,
    CampaignInput,
    create_campaign,
    duplicate_campaign,
    set_campaign_state,
    update_campaign,
)
from app.db import utcnow
from app.errors import ApiError, invalid
from app.matching import KeywordMatcher
from app.meta.client import (
    OAUTH_AUTHORIZE_URL,
    OAUTH_SCOPES,
    SUBSCRIBED_FIELDS,
    UNIFIED_AUTHORIZE_URL,
    MetaClient,
)
from app.meta.errors import MetaError
from app.meta.limits import BUTTON_TITLE_MAX_CHARS, MESSAGE_TEXT_MAX_CHARS
from app.meta.signature import tokens_equal
from app.models import (
    DM_JOB_TYPES,
    Account,
    AccountStatus,
    Campaign,
    Delivery,
    DeliveryStatus,
    Job,
    JobStatus,
    JobType,
    OpsEvent,
    Trigger,
    WebhookEvent,
)
from app.ops import OpsLevel, OpsSource, record
from app.queries import (
    campaign_view,
    campaign_views,
    deliveries_page,
    delivery_counts,
    delivery_out,
)
from app.reconciler import reconcile
from app.routers.public import SessionFactoryDep, SettingsDep
from app.status import collect_status, summarize_webhook_payload
from app.tokens import (
    DifferentAccountError,
    TokenDecryptError,
    clean_pasted_token,
    load_token,
    set_account_token,
)


def require_admin(
    settings: SettingsDep, authorization: Annotated[str | None, Header()] = None
) -> None:
    scheme, _, token = (authorization or "").partition(" ")
    expected = settings.api_admin_token.get_secret_value()
    if scheme.lower() != "bearer" or not tokens_equal(token, expected):
        raise HTTPException(status_code=401, headers={"WWW-Authenticate": "Bearer"})


def get_meta(request: Request) -> MetaClient:
    meta: MetaClient = request.app.state.meta
    return meta


MetaDep = Annotated[MetaClient, Depends(get_meta)]
SessionFactory = async_sessionmaker[AsyncSession]

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_admin)])


def _not_found(what: str) -> ApiError:
    return ApiError(404, f"{what} not found")


def _aware(value: datetime | None, name: str) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise ApiError(422, f"{name} needs a timezone (e.g. 2026-10-02T00:00:00Z)")
    return value


async def _stored_token(sf: SessionFactory, settings: SettingsDep) -> str:
    async with sf() as session:
        try:
            loaded = await load_token(session, settings)
        except TokenDecryptError:
            raise ApiError(409, "stored token cannot be decrypted: paste it again") from None
    if loaded is None:
        raise ApiError(409, "no token stored yet")
    return loaded[1]


# ---- status and account ------------------------------------------------------------------


@router.get("/status")
async def status(settings: SettingsDep, session_factory: SessionFactoryDep) -> StatusOut:
    return StatusOut.model_validate(await collect_status(session_factory, settings))


async def _account_out(sf: SessionFactory) -> AccountOut | None:
    async with sf() as session:
        account = await session.get(Account, 1)
    return None if account is None else AccountOut.model_validate(account, from_attributes=True)


@router.get("/account")
async def get_account(session_factory: SessionFactoryDep) -> AccountOut | None:
    return await _account_out(session_factory)


@router.put("/account/token")
async def put_token(
    body: TokenIn, settings: SettingsDep, session_factory: SessionFactoryDep, meta: MetaDep
) -> AccountOut:
    token = clean_pasted_token(body.token.get_secret_value())
    if not token:
        raise ApiError(422, "empty token")
    try:
        await set_account_token(session_factory, settings, meta, token)
    except MetaError as exc:
        raise ApiError(422, f"Meta refused the token: {exc}") from None
    except DifferentAccountError as exc:
        raise ApiError(409, str(exc)) from None
    account = await _account_out(session_factory)
    assert account is not None  # noqa: S101
    return account


async def _subscribe_account(sf: SessionFactory, meta: MetaClient, token: str) -> None:
    await meta.subscribe(token, SUBSCRIBED_FIELDS)
    async with sf() as session, session.begin():
        account = await session.get(Account, 1)
        if account is not None:
            account.webhook_subscribed_at = utcnow()
            record(session, OpsSource.WEBHOOK, OpsLevel.INFO, "webhook fields subscribed")


@router.post("/account/subscribe")
async def subscribe(
    settings: SettingsDep, session_factory: SessionFactoryDep, meta: MetaDep
) -> AccountOut:
    token = await _stored_token(session_factory, settings)
    try:
        await _subscribe_account(session_factory, meta, token)
    except MetaError as exc:
        raise ApiError(502, f"subscribe failed: {exc}") from None
    out = await _account_out(session_factory)
    assert out is not None  # noqa: S101
    return out


# ---- MCP (the dashboard page that connects AI clients) -----------------------------------


@router.get("/mcp")
async def mcp_info(settings: SettingsDep) -> McpInfoOut:
    url = f"{settings.public_url}/mcp" if settings.public_url else None
    return McpInfoOut(enabled=settings.mcp_token is not None, url=url)


@router.post("/mcp/token")
async def mcp_token(
    settings: SettingsDep, session_factory: SessionFactoryDep, response: Response
) -> McpTokenOut:
    """The owner already holds API_ADMIN_TOKEN-level access through the dashboard, which is
    more than the MCP token gives. POST, no-store and an ops event: never cached or prefetched,
    and every reveal leaves a trace in Diagnostics."""
    if settings.mcp_token is None:
        raise ApiError(409, "MCP is off: MCP_TOKEN is not set")
    response.headers["Cache-Control"] = "no-store"
    async with session_factory() as session, session.begin():
        record(session, OpsSource.SYSTEM, OpsLevel.INFO, "MCP token shown in the dashboard")
    return McpTokenOut(token=settings.mcp_token.get_secret_value())


# ---- Instagram Login (OAuth) -------------------------------------------------------------
# The dashboard owns the browser side (state cookie, redirects). The API builds the authorize
# URL and does the exchange, because only it holds the Instagram app secret.


@router.get("/account/oauth")
async def oauth_info(settings: SettingsDep) -> OAuthInfoOut:
    unified = settings.unified_login_ready()
    return OAuthInfoOut(
        available=unified or settings.instagram_app_id is not None,
        callback_path=OAUTH_CALLBACK_PATH,
        # Unified Login takes its permissions from the login configuration, in the
        # instagram_* family (instagram_business_basic -> instagram_basic, and so on).
        scopes=[s.replace("instagram_business_", "instagram_") for s in OAUTH_SCOPES]
        if unified
        else list(OAUTH_SCOPES),
    )


def _app_id(settings: SettingsDep) -> str:
    if settings.instagram_app_id is None:
        raise ApiError(
            409,
            "INSTAGRAM_APP_ID (or META_APP_ID and META_LOGIN_CONFIG_ID) is not set: "
            "paste the token instead",
        )
    return settings.instagram_app_id


@router.post("/account/oauth/start")
async def oauth_start(body: OAuthStartIn, settings: SettingsDep) -> OAuthStartOut:
    if settings.unified_login_ready():
        # Unified Login: Facebook Login for Business, the permissions and the Instagram
        # account come from the configuration, so there is no scope here.
        query = urlencode(
            {
                "client_id": settings.meta_app_id,
                "config_id": settings.meta_login_config_id,
                "redirect_uri": body.redirect_uri,
                "response_type": "code",
                "state": body.state,
            }
        )
        return OAuthStartOut(authorize_url=f"{UNIFIED_AUTHORIZE_URL}?{query}")
    query = urlencode(
        {
            "client_id": _app_id(settings),
            "redirect_uri": body.redirect_uri,
            "response_type": "code",
            "scope": ",".join(OAUTH_SCOPES),
            "state": body.state,
            # Always show the login, so the owner picks the professional account on purpose
            # instead of whatever account the browser happens to be logged into.
            "force_reauth": "true",
        }
    )
    return OAuthStartOut(authorize_url=f"{OAUTH_AUTHORIZE_URL}?{query}")


@router.post("/account/oauth/exchange")
async def oauth_exchange(
    body: OAuthExchangeIn,
    settings: SettingsDep,
    session_factory: SessionFactoryDep,
    meta: MetaDep,
) -> AccountOut:
    try:
        if settings.unified_login_ready():
            assert settings.meta_app_id is not None  # noqa: S101
            access_token, expires_in = await meta.exchange_unified_code(
                settings.meta_app_id,
                settings.meta_app_secret.get_secret_value(),
                body.redirect_uri,
                body.code.get_secret_value(),
            )
        else:
            app_id = _app_id(settings)
            if settings.instagram_app_secret is None:
                raise ApiError(409, "INSTAGRAM_APP_SECRET is not set")
            secret = settings.instagram_app_secret.get_secret_value()
            short = await meta.exchange_code(
                app_id, secret, body.redirect_uri, body.code.get_secret_value()
            )
            long_lived = await meta.exchange_long_lived(secret, short)
            access_token, expires_in = long_lived.access_token, long_lived.expires_in_seconds
        await set_account_token(
            session_factory,
            settings,
            meta,
            access_token,
            expires_in_seconds=expires_in,
        )
    except MetaError as exc:
        raise ApiError(422, f"Meta refused the login: {exc}") from None
    except DifferentAccountError as exc:
        raise ApiError(409, str(exc)) from None
    # One click does what used to be two steps: subscribe the account right away. A failure
    # here is not fatal (the token is stored); the dashboard shows the subscribe button.
    try:
        await _subscribe_account(session_factory, meta, access_token)
    except MetaError as exc:
        async with session_factory() as session, session.begin():
            record(
                session,
                OpsSource.WEBHOOK,
                OpsLevel.ERROR,
                f"subscribe after login failed: {exc}",
            )
    account = await _account_out(session_factory)
    assert account is not None  # noqa: S101
    return account


async def _set_paused(sf: SessionFactory, paused: bool) -> AccountOut:
    async with sf() as session, session.begin():
        result = await session.execute(
            update(Account).where(Account.id == 1).values(sending_paused=paused)
        )
    if not result.rowcount:  # type: ignore[attr-defined]
        raise ApiError(409, "no account yet: store a token first")
    out = await _account_out(sf)
    assert out is not None  # noqa: S101
    return out


@router.post("/account/pause")
async def pause_sending(session_factory: SessionFactoryDep) -> AccountOut:
    """Kill switch. Jobs wait; after resume they leave within 5 minutes."""
    return await _set_paused(session_factory, True)


@router.post("/account/resume")
async def resume_sending(session_factory: SessionFactoryDep) -> AccountOut:
    return await _set_paused(session_factory, False)


@router.get("/posts")
async def posts(
    settings: SettingsDep,
    session_factory: SessionFactoryDep,
    meta: MetaDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 12,
) -> list[PostOut]:
    token = await _stored_token(session_factory, settings)
    try:
        media = await meta.list_media(token, limit=limit)
    except MetaError as exc:
        raise ApiError(502, f"could not list posts: {exc}") from None
    return [
        PostOut.model_validate({k: str(v) for k, v in item.items() if v is not None})
        for item in media
        if item.get("id")
    ]


# ---- campaigns ---------------------------------------------------------------------------


async def _campaign_response(sf: SessionFactory, campaign_id: int) -> CampaignOut:
    out = await campaign_view(sf, campaign_id)
    if out is None:
        raise _not_found("campaign")
    return out


@router.get("/limits")
async def limits() -> LimitsOut:
    return LimitsOut(
        name_max=NAME_MAX_CHARS,
        keywords_max=MAX_KEYWORDS,
        keyword_max=KEYWORD_MAX_CHARS,
        message_max=MESSAGE_TEXT_MAX_CHARS,
        button_title_max=BUTTON_TITLE_MAX_CHARS,
        link_max=LINK_MAX_CHARS,
        public_replies_max=MAX_PUBLIC_REPLIES,
        public_reply_max=PUBLIC_REPLY_MAX_CHARS,
        gate_message_max=GATE_MESSAGE_MAX_CHARS,
    )


@router.post("/campaigns/match-test")
async def match_test(body: MatchTestIn) -> MatchTestOut:
    """Would this comment trigger these keywords? Runs the real matcher, so the form's
    answer can never differ from what the dispatcher does."""
    result = KeywordMatcher().match(body.text, body.keywords, body.match_mode)
    return MatchTestOut(matched=result.matched, keyword=result.keyword)


@router.get("/campaigns")
async def get_campaigns(session_factory: SessionFactoryDep) -> list[CampaignOut]:
    return await campaign_views(session_factory)


@router.post("/campaigns", status_code=201)
async def post_campaign(body: CampaignInput, session_factory: SessionFactoryDep) -> CampaignOut:
    campaign = await create_campaign(session_factory, body)
    return await _campaign_response(session_factory, campaign.id)


@router.get("/campaigns/{campaign_id}")
async def get_campaign(campaign_id: int, session_factory: SessionFactoryDep) -> CampaignOut:
    return await _campaign_response(session_factory, campaign_id)


@router.patch("/campaigns/{campaign_id}")
async def patch_campaign(
    campaign_id: int, body: CampaignPatch, session_factory: SessionFactoryDep
) -> CampaignOut:
    try:
        campaign = await update_campaign(
            session_factory, campaign_id, body.model_dump(exclude_unset=True)
        )
    except ValidationError as exc:
        raise invalid(exc) from None
    if campaign is None:
        raise _not_found("campaign")
    return await _campaign_response(session_factory, campaign_id)


@router.delete("/campaigns/{campaign_id}", status_code=204)
async def delete_campaign(campaign_id: int, session_factory: SessionFactoryDep) -> Response:
    """Soft delete: deliveries keep their campaign for history."""
    if await set_campaign_state(session_factory, campaign_id, delete=True) is None:
        raise _not_found("campaign")
    return Response(status_code=204)


@router.post("/campaigns/{campaign_id}/duplicate", status_code=201)
async def duplicate(campaign_id: int, session_factory: SessionFactoryDep) -> CampaignOut:
    """The copy starts inactive."""
    copy = await duplicate_campaign(session_factory, campaign_id)
    if copy is None:
        raise _not_found("campaign")
    return await _campaign_response(session_factory, copy.id)


@router.post("/campaigns/{campaign_id}/pause")
async def pause_campaign(campaign_id: int, session_factory: SessionFactoryDep) -> CampaignOut:
    if await set_campaign_state(session_factory, campaign_id, active=False) is None:
        raise _not_found("campaign")
    return await _campaign_response(session_factory, campaign_id)


@router.post("/campaigns/{campaign_id}/resume")
async def resume_campaign(campaign_id: int, session_factory: SessionFactoryDep) -> CampaignOut:
    if await set_campaign_state(session_factory, campaign_id, active=True) is None:
        raise _not_found("campaign")
    return await _campaign_response(session_factory, campaign_id)


@router.get("/campaigns/{campaign_id}/stats")
async def campaign_stats(
    campaign_id: int,
    session_factory: SessionFactoryDep,
    days: Annotated[int, Query(ge=1, le=90)] = 30,
) -> CampaignStats:
    """Deliveries per UTC day. Clicks and CTR come with tracked links (phase 3)."""
    cutoff = utcnow() - timedelta(days=days)
    day = func.substr(Delivery.created_at, 1, 10, type_=String())
    async with session_factory() as session:
        campaign = await session.get(Campaign, campaign_id)
        if campaign is None or campaign.deleted_at is not None:
            raise _not_found("campaign")
        rows = (
            await session.execute(
                select(day, Delivery.status, func.count(Delivery.id))
                .where(Delivery.campaign_id == campaign_id, Delivery.created_at >= cutoff)
                .group_by(day, Delivery.status)
                .order_by(day)
            )
        ).all()
        totals = (await delivery_counts(session, campaign_id)).get(campaign_id, DeliveryCounts())
    per_day: dict[str, DayStats] = {}
    for d, state, n in rows:
        setattr(per_day.setdefault(d, DayStats(day=d)), str(state).lower(), n)
    return CampaignStats(campaign_id=campaign_id, days=list(per_day.values()), totals=totals)


# ---- deliveries --------------------------------------------------------------------------


@router.get("/deliveries")
async def deliveries(
    session_factory: SessionFactoryDep,
    campaign_id: int | None = None,
    status: DeliveryStatus | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    before: Annotated[int | None, Query(description="cursor: next_cursor of the last page")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> DeliveryPage:
    return await deliveries_page(
        session_factory,
        campaign_id=campaign_id,
        status=status,
        since=_aware(since, "since"),
        until=_aware(until, "until"),
        before=before,
        limit=limit,
    )


@router.post("/deliveries/{delivery_id}/retry")
async def retry_delivery(
    delivery_id: int,
    session_factory: SessionFactoryDep,
    body: Annotated[RetryIn | None, Body()] = None,
) -> DeliveryOut:
    """Requeue the DM of a FAILED delivery. UNCONFIRMED needs the owner to have checked
    the Instagram inbox first: resending something that did arrive sends it twice."""
    confirmed = body is not None and body.confirm_not_delivered
    async with session_factory() as session, session.begin():
        delivery = await session.get(Delivery, delivery_id)
        if delivery is None:
            raise _not_found("delivery")
        if delivery.anonymized_at is not None:
            raise ApiError(409, "delivery is past retention and can no longer be sent")
        if delivery.status == DeliveryStatus.UNCONFIRMED and not confirmed:
            raise ApiError(
                422,
                "check the Instagram inbox, then send confirm_not_delivered: true",
            )
        if delivery.status not in (DeliveryStatus.FAILED, DeliveryStatus.UNCONFIRMED):
            raise ApiError(409, f"only FAILED or UNCONFIRMED can be retried, not {delivery.status}")
        if delivery.dm_sent_at is not None:
            raise ApiError(409, "this DM was already sent")
        now = utcnow()
        # The DM job is a private reply for a comment and a direct message for a story reply.
        job = (
            await session.execute(
                select(Job).where(Job.delivery_id == delivery.id, Job.type.in_(DM_JOB_TYPES))
            )
        ).scalar_one_or_none()
        if job is None:
            direct = delivery.trigger == Trigger.STORY_REPLY
            job = Job(
                type=JobType.DIRECT_MESSAGE if direct else JobType.PRIVATE_REPLY,
                delivery_id=delivery.id,
                dedupe_key=f"{'direct' if direct else 'private'}:{delivery.id}",
            )
            session.add(job)
        previous = delivery.status
        job.status = JobStatus.PENDING
        job.run_at = now
        job.attempts = 0
        job.locked_until = None
        job.send_started_at = None
        job.last_error = None
        delivery.status = DeliveryStatus.PENDING
        delivery.error_message = None
        record(
            session,
            OpsSource.WORKER,
            OpsLevel.INFO,
            f"delivery {delivery.id} requeued from {previous} by the owner",
        )
        campaign = await session.get(Campaign, delivery.campaign_id)
        out = delivery_out(delivery, campaign.name if campaign else "")
    return out


# ---- operation ---------------------------------------------------------------------------


@router.get("/ops-events")
async def ops_events(
    session_factory: SessionFactoryDep,
    level: str | None = None,
    unresolved: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[OpsEventOut]:
    query = select(OpsEvent).order_by(OpsEvent.id.desc()).limit(limit)
    if level:
        query = query.where(OpsEvent.level == level.upper())
    if unresolved:
        query = query.where(OpsEvent.resolved_at.is_(None))
    async with session_factory() as session:
        rows = (await session.execute(query)).scalars().all()
    return [OpsEventOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("/ops-events/{event_id}/resolve")
async def resolve_ops_event(event_id: int, session_factory: SessionFactoryDep) -> OpsEventOut:
    """Acknowledge an error so it stops counting in /status."""
    async with session_factory() as session, session.begin():
        event = await session.get(OpsEvent, event_id)
        if event is None:
            raise _not_found("ops event")
        if event.resolved_at is None:
            event.resolved_at = utcnow()
        out = OpsEventOut.model_validate(event, from_attributes=True)
    return out


@router.get("/webhook-events")
async def webhook_events(
    session_factory: SessionFactoryDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    with_text: bool = False,
) -> list[WebhookEventOut]:
    async with session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(WebhookEvent).order_by(WebhookEvent.id.desc()).limit(limit)
                )
            )
            .scalars()
            .all()
        )
    return [
        WebhookEventOut(
            id=e.id,
            received_at=e.received_at,
            status=e.status,
            error=e.error,
            changes=summarize_webhook_payload(e.payload, with_text=with_text),
        )
        for e in rows
    ]


@router.post("/reconcile")
async def reconcile_now(
    request: Request, settings: SettingsDep, session_factory: SessionFactoryDep, meta: MetaDep
) -> ReconcileOut:
    """One sweep now. Shares a lock with the background loop, so sweeps never overlap."""
    async with session_factory() as session:
        account = await session.get(Account, 1)
    if account is None or account.status != AccountStatus.ACTIVE:
        raise ApiError(409, "no active account: store a valid token first")
    lock: asyncio.Lock = request.app.state.reconcile_lock
    async with lock:
        queued = await reconcile(session_factory, settings, meta, KeywordMatcher())
    if queued:
        wake: asyncio.Event | None = getattr(request.app.state, "worker_wake", None)
        if wake is not None:
            wake.set()
    return ReconcileOut(queued=queued)


# ---- dashboard login throttle ------------------------------------------------------------


@router.post("/login-throttle/check")
async def throttle_check(body: ThrottleKeyIn, session_factory: SessionFactoryDep) -> ThrottleOut:
    """Call before checking a password. retry_after > 0 means refuse without checking."""
    return ThrottleOut(retry_after=await login_throttle.check(session_factory, body.key))


@router.post("/login-throttle/failure")
async def throttle_failure(body: ThrottleKeyIn, session_factory: SessionFactoryDep) -> ThrottleOut:
    wait = await login_throttle.record_failure(session_factory, body.key)
    if wait > 0:
        # A typo is not news; a client that got blocked is. The throttle bounds how many of
        # these can be written, so a flood of guesses cannot fill the table.
        async with session_factory() as session, session.begin():
            record(
                session,
                OpsSource.SYSTEM,
                OpsLevel.WARNING,
                f"dashboard login blocked after repeated failures (retry in {wait} s)",
            )
    return ThrottleOut(retry_after=wait)


@router.post("/login-throttle/success", status_code=204)
async def throttle_success(body: ThrottleKeyIn, session_factory: SessionFactoryDep) -> Response:
    await login_throttle.record_success(session_factory, body.key)
    return Response(status_code=204)
