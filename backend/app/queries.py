"""Read models shared by the admin API and the MCP server: campaigns, deliveries, the chat and
the insights copy. Only the database is read here; nothing calls Meta."""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api_models import (
    CampaignOut,
    ChatMessageOut,
    ChatSummary,
    ChatUsage,
    ContactDetail,
    ContactOut,
    ContactsPage,
    DeliveryCounts,
    DeliveryOut,
    DeliveryPage,
    Demographics,
    InsightDayOut,
    InsightPost,
    InsightsAudience,
    InsightsOut,
    InsightsProfile,
    InsightsSyncOut,
    OutboxOut,
)
from app.campaigns import list_campaigns
from app.config import Settings
from app.db import utcnow
from app.insights import SNAPSHOT_AUDIENCE, SNAPSHOT_PROFILE, SNAPSHOT_STATUS, media_kind
from app.meta.limits import MESSAGING_WINDOW
from app.models import (
    Campaign,
    ChatMessage,
    ChatOutbox,
    ChatSource,
    Contact,
    Delivery,
    InsightDay,
    InsightMedia,
    InsightSnapshot,
    OutboxKind,
    OutboxStatus,
)

SessionFactory = async_sessionmaker[AsyncSession]

PREVIEW_CHARS = 120
MESSAGES_SHOWN = 200


# ---- campaigns ---------------------------------------------------------------------------


async def delivery_counts(
    session: AsyncSession, campaign_id: int | None = None
) -> dict[int, DeliveryCounts]:
    query = select(Delivery.campaign_id, Delivery.status, func.count(Delivery.id)).group_by(
        Delivery.campaign_id, Delivery.status
    )
    if campaign_id is not None:
        query = query.where(Delivery.campaign_id == campaign_id)
    counts: dict[int, DeliveryCounts] = {}
    for cid, state, n in (await session.execute(query)).all():
        setattr(counts.setdefault(cid, DeliveryCounts()), str(state).lower(), n)
    return counts


def campaign_out(campaign: Campaign, counts: DeliveryCounts | None) -> CampaignOut:
    return CampaignOut(
        id=campaign.id,
        name=campaign.name,
        is_active=campaign.is_active,
        post_id=campaign.post_id,
        match_any_post=campaign.match_any_post,
        trigger_comments=campaign.trigger_comments,
        trigger_story_replies=campaign.trigger_story_replies,
        trigger_messages=campaign.trigger_messages,
        keywords=list(campaign.keywords),
        match_mode=campaign.match_mode,
        dm_message=campaign.dm_message,
        link_url=campaign.link_url,
        link_button_label=campaign.link_button_label,
        follow_gate_enabled=campaign.follow_gate_enabled,
        follow_gate_message=campaign.follow_gate_message,
        follow_gate_button_label=campaign.follow_gate_button_label,
        public_reply_messages=list(campaign.public_reply_messages),
        created_at=campaign.created_at,
        updated_at=campaign.updated_at,
        deliveries=counts or DeliveryCounts(),
    )


async def campaign_view(sf: SessionFactory, campaign_id: int) -> CampaignOut | None:
    """One campaign with its delivery counts, or None if it does not exist or was deleted."""
    async with sf() as session:
        campaign = await session.get(Campaign, campaign_id)
        if campaign is None or campaign.deleted_at is not None:
            return None
        counts = await delivery_counts(session, campaign_id)
    return campaign_out(campaign, counts.get(campaign_id))


async def campaign_views(sf: SessionFactory) -> list[CampaignOut]:
    async with sf() as session:
        campaigns = await list_campaigns(session)
        counts = await delivery_counts(session)
    return [campaign_out(c, counts.get(c.id)) for c in campaigns]


# ---- deliveries --------------------------------------------------------------------------


def delivery_out(delivery: Delivery, campaign_name: str) -> DeliveryOut:
    return DeliveryOut(
        id=delivery.id,
        created_at=delivery.created_at,
        campaign_id=delivery.campaign_id,
        campaign_name=campaign_name,
        trigger=delivery.trigger,
        origin=delivery.origin,
        media_id=delivery.media_id,
        actor_username=delivery.actor_username,
        text=delivery.text,
        matched_keyword=delivery.matched_keyword,
        status=delivery.status,
        attempts=delivery.attempts,
        dm_sent_at=delivery.dm_sent_at,
        error_message=delivery.error_message,
        public_reply_status=delivery.public_reply_status,
        public_reply_sent_at=delivery.public_reply_sent_at,
        public_reply_error=delivery.public_reply_error,
        gate_state=delivery.gate_state,
        gate_taps=delivery.gate_taps,
        followup_status=delivery.followup_status,
        followup_sent_at=delivery.followup_sent_at,
        followup_error=delivery.followup_error,
        anonymized=delivery.anonymized_at is not None,
    )


async def deliveries_page(
    sf: SessionFactory,
    *,
    campaign_id: int | None = None,
    status: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    before: int | None = None,
    limit: int = 50,
) -> DeliveryPage:
    """Newest first, paged by id. Dates must carry a timezone (callers check)."""
    query = (
        select(Delivery, Campaign.name)
        .join(Campaign, Campaign.id == Delivery.campaign_id)
        .order_by(Delivery.id.desc())
        .limit(limit + 1)
    )
    if campaign_id is not None:
        query = query.where(Delivery.campaign_id == campaign_id)
    if status is not None:
        query = query.where(Delivery.status == status)
    if since is not None:
        query = query.where(Delivery.created_at >= since)
    if until is not None:
        query = query.where(Delivery.created_at < until)
    if before is not None:
        query = query.where(Delivery.id < before)
    async with sf() as session:
        rows = (await session.execute(query)).all()
    items = [delivery_out(d, name) for d, name in rows[:limit]]
    next_cursor = items[-1].id if len(rows) > limit else None
    return DeliveryPage(items=items, next_cursor=next_cursor)


# ---- chat --------------------------------------------------------------------------------


def contact_out(c: Contact, last: ChatMessage | None) -> ContactOut:
    now = utcnow()
    closes = (
        c.last_inbound_at + MESSAGING_WINDOW
        if c.last_inbound_at and c.last_inbound_at + MESSAGING_WINDOW > now
        else None
    )
    return ContactOut(
        id=c.id,
        username=c.username,
        tags=list(c.tags or []),
        first_seen_at=c.first_seen_at,
        last_inbound_at=c.last_inbound_at,
        last_outbound_at=c.last_outbound_at,
        window_closes_at=closes,
        human_until=c.human_until if c.human_until and c.human_until > now else None,
        human_reason=c.human_reason if c.human_until and c.human_until > now else None,
        messages_in=c.messages_in,
        messages_out=c.messages_out,
        last_text=(last.text[:PREVIEW_CHARS] if last and last.text else None),
        last_source=last.source if last else None,
    )


def outbox_out(row: ChatOutbox) -> OutboxOut:
    text = row.payload.get("text") if isinstance(row.payload, dict) else None
    preview = str(text)[:PREVIEW_CHARS] if text else None
    if preview is None and row.kind == OutboxKind.STEP:
        preview = f"passo {row.payload.get('step_id')}"
    return OutboxOut(
        id=row.id,
        kind=row.kind,
        status=row.status,
        run_at=row.run_at,
        preview=preview,
        error=row.error,
        created_at=row.created_at,
    )


async def chat_usage(session: AsyncSession) -> ChatUsage:
    day = utcnow() - timedelta(days=1)
    rows = (
        await session.execute(
            select(
                ChatMessage.source, func.count(), func.coalesce(func.sum(ChatMessage.cost_usd), 0.0)
            )
            .where(
                ChatMessage.created_at >= day,
                ChatMessage.source.in_((ChatSource.AI, ChatSource.HANDOFF)),
            )
            .group_by(ChatMessage.source)
        )
    ).all()
    counts = {source: (int(n), float(cost or 0)) for source, n, cost in rows}
    ai_n, ai_cost = counts.get(ChatSource.AI, (0, 0.0))
    handoff_n, handoff_cost = counts.get(ChatSource.HANDOFF, (0, 0.0))
    return ChatUsage(
        ai_replies_24h=ai_n,
        ai_cost_24h_usd=round(ai_cost + handoff_cost, 4),
        handoffs_24h=handoff_n,
    )


async def chat_summary(session: AsyncSession) -> ChatSummary:
    now = utcnow()
    day = now - timedelta(days=1)

    async def count(query: object) -> int:
        return int(await session.scalar(query) or 0)  # type: ignore[call-overload]

    usage = await chat_usage(session)
    return ChatSummary(
        contacts=await count(select(func.count()).select_from(Contact)),
        open_windows=await count(
            select(func.count()).select_from(Contact).where(Contact.last_inbound_at > day)
        ),
        in_human_mode=await count(
            select(func.count()).select_from(Contact).where(Contact.human_until > now)
        ),
        ai_replies_24h=usage.ai_replies_24h,
        ai_cost_24h_usd=usage.ai_cost_24h_usd,
        scheduled=await count(
            select(func.count())
            .select_from(ChatOutbox)
            .where(ChatOutbox.status == OutboxStatus.PENDING)
        ),
        failed_24h=await count(
            select(func.count())
            .select_from(ChatOutbox)
            .where(
                ChatOutbox.status.in_((OutboxStatus.FAILED, OutboxStatus.UNCONFIRMED)),
                ChatOutbox.updated_at >= day,
            )
        ),
    )


async def _last_messages(session: AsyncSession, ids: list[int]) -> dict[int, ChatMessage]:
    if not ids:
        return {}
    newest = (
        select(ChatMessage.contact_id, func.max(ChatMessage.id).label("mid"))
        .where(ChatMessage.contact_id.in_(ids))
        .group_by(ChatMessage.contact_id)
        .subquery()
    )
    rows = await session.scalars(select(ChatMessage).join(newest, ChatMessage.id == newest.c.mid))
    return {m.contact_id: m for m in rows}


async def contacts_page(
    sf: SessionFactory,
    *,
    search: str | None = None,
    tag: str | None = None,
    view: str = "all",
    offset: int = 0,
    limit: int = 50,
) -> ContactsPage:
    """People who wrote to the account, the most recent conversation first.
    view: all, open (wrote in the last 24 h) or human (automation paused for them)."""
    now = utcnow()
    query = select(Contact).where(Contact.anonymized_at.is_(None))
    if search:
        query = query.where(Contact.username.contains(search.strip().lstrip("@").lower()))
    if view == "open":
        query = query.where(Contact.last_inbound_at > now - MESSAGING_WINDOW)
    elif view == "human":
        query = query.where(Contact.human_until > now)
    async with sf() as session:
        rows = list(
            await session.scalars(
                query.order_by(func.coalesce(Contact.last_inbound_at, Contact.first_seen_at).desc())
            )
        )
        if tag:
            rows = [c for c in rows if tag in (c.tags or [])]
        page = rows[offset : offset + limit]
        last = await _last_messages(session, [c.id for c in page])
        summary = await chat_summary(session)
        all_tags = sorted(
            {t for tags in await session.scalars(select(Contact.tags)) for t in (tags or [])}
        )
    return ContactsPage(
        summary=summary,
        contacts=[contact_out(c, last.get(c.id)) for c in page],
        total=len(rows),
        tags=all_tags,
    )


async def find_contact(session: AsyncSession, contact_id: int) -> Contact | None:
    """The contact, unless it does not exist or was anonymized (then it is gone for good)."""
    contact = await session.get(Contact, contact_id)
    if contact is None or contact.anonymized_at is not None:
        return None
    return contact


async def contact_detail(
    session: AsyncSession, contact: Contact, *, message_limit: int = MESSAGES_SHOWN
) -> ContactDetail:
    """The contact, its last messages (oldest first), what is scheduled and recent problems."""
    messages = list(
        await session.scalars(
            select(ChatMessage)
            .where(ChatMessage.contact_id == contact.id)
            .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
            .limit(message_limit)
        )
    )[::-1]
    scheduled = list(
        await session.scalars(
            select(ChatOutbox)
            .where(
                ChatOutbox.contact_id == contact.id,
                ChatOutbox.status.in_((OutboxStatus.PENDING, OutboxStatus.RUNNING)),
            )
            .order_by(ChatOutbox.run_at)
        )
    )
    problems = list(
        await session.scalars(
            select(ChatOutbox)
            .where(
                ChatOutbox.contact_id == contact.id,
                ChatOutbox.status.in_((OutboxStatus.FAILED, OutboxStatus.UNCONFIRMED)),
            )
            .order_by(ChatOutbox.updated_at.desc())
            .limit(10)
        )
    )
    return ContactDetail(
        contact=contact_out(contact, messages[-1] if messages else None),
        messages=[
            ChatMessageOut(
                id=m.id,
                direction=m.direction,
                source=m.source,
                text=m.text,
                payload=m.payload,
                flow_id=m.flow_id,
                step_id=m.step_id,
                cost_usd=m.cost_usd,
                created_at=m.created_at,
            )
            for m in messages
        ],
        scheduled=[outbox_out(o) for o in scheduled],
        problems=[outbox_out(o) for o in problems],
    )


# ---- insights ----------------------------------------------------------------------------


def numbers(values: dict[str, Any] | None) -> dict[str, float]:
    return {
        k: float(v)
        for k, v in (values or {}).items()
        if isinstance(v, int | float) and not isinstance(v, bool)
    }


def _sync_out(row: InsightSnapshot | None, running: bool, interval: int) -> InsightsSyncOut:
    data: dict[str, Any] = row.data if row is not None and isinstance(row.data, dict) else {}
    finished = data.get("finished_at")
    return InsightsSyncOut(
        finished_at=datetime.fromisoformat(finished) if isinstance(finished, str) else None,
        running=running,
        partial=bool(data.get("partial")),
        missing_permission=bool(data.get("missing_permission")),
        errors=[str(e) for e in data.get("errors") or []],
        interval_seconds=interval,
    )


def _audience_out(row: InsightSnapshot | None) -> InsightsAudience | None:
    if row is None or not isinstance(row.data, dict):
        return None
    data = row.data

    def groups(key: str) -> Demographics | None:
        value = data.get(key)
        return Demographics.model_validate(value) if isinstance(value, dict) else None

    def flat(key: str) -> dict[str, float] | None:
        value = data.get(key)
        return numbers(value) if isinstance(value, dict) else None

    return InsightsAudience(
        fetched_at=row.fetched_at,
        window_days=int(data.get("window_days") or 28),
        followers=groups("followers"),
        engaged=groups("engaged"),
        reach_by_follow_type=flat("reach_by_follow_type"),
        reach_by_product=flat("reach_by_product"),
        interactions_by_product=flat("interactions_by_product"),
        online_followers=flat("online_followers"),
    )


def insight_post(m: InsightMedia) -> InsightPost:
    return InsightPost(
        id=m.media_id,
        posted_at=m.posted_at,
        media_type=m.media_type,
        kind=media_kind(m.media_type, m.product_type),
        caption=m.caption,
        permalink=m.permalink,
        thumbnail_url=m.thumbnail_url,
        media_url=m.media_url,
        like_count=m.like_count,
        comments_count=m.comments_count,
        metrics=numbers(m.metrics),
        terms={k: int(v) for k, v in numbers(m.terms).items()},
        insights_error=m.insights_error,
    )


async def insights_view(sf: SessionFactory, settings: Settings, *, running: bool) -> InsightsOut:
    """Everything the last insights sync copied: profile, posts, daily metrics, audience."""
    async with sf() as session:
        media = (
            (await session.execute(select(InsightMedia).order_by(InsightMedia.posted_at.desc())))
            .scalars()
            .all()
        )
        days = (await session.execute(select(InsightDay).order_by(InsightDay.day))).scalars().all()
        status = await session.get(InsightSnapshot, SNAPSHOT_STATUS)
        profile = await session.get(InsightSnapshot, SNAPSHOT_PROFILE)
        audience = await session.get(InsightSnapshot, SNAPSHOT_AUDIENCE)
    return InsightsOut(
        sync=_sync_out(status, running, settings.insights_sync_interval_seconds),
        utc_offset_minutes=settings.insights_utc_offset_minutes,
        profile=(
            InsightsProfile.model_validate(profile.data)
            if profile is not None and isinstance(profile.data, dict)
            else None
        ),
        posts=[insight_post(m) for m in media],
        days=[
            InsightDayOut(
                day=d.day,
                followers_count=d.followers_count,
                complete=d.complete,
                metrics=numbers(d.metrics),
            )
            for d in days
        ],
        audience=_audience_out(audience),
    )
