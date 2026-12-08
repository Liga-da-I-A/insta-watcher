"""Scheduled posts: the rules for editing them and the loop that publishes them.

Instagram's API has no scheduling, so the post waits here and the publisher creates the
container and publishes it when scheduled_at comes. The safety rules follow the DM queue:

- containers are harmless (nothing appears on the profile), so creating one again is fine;
- media_publish is the send: publish_started_at is written before calling it, and any result
  that does not prove the post failed leaves it UNCONFIRMED, never published again by itself;
- a post whose time passed while the instance was down waits for the owner (MISSED).
"""

import asyncio
import logging
import re
from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import utcnow
from app.media import delete_media, is_video, prune_partials, public_media_url
from app.meta.client import MetaClient
from app.meta.errors import (
    AmbiguousFailure,
    ConfirmedRejection,
    MetaError,
    NotSent,
    RejectionKind,
)
from app.meta.limits import (
    CAPTION_MAX_CHARS,
    CAPTION_MAX_HASHTAGS,
    CAPTION_MAX_MENTIONS,
    CAROUSEL_MAX_ITEMS,
    CONTAINER_STATUS_INTERVAL,
)
from app.models import AccountStatus, MediaAsset, PostKind, PostStatus, ScheduledPost
from app.ops import OpsLevel, OpsSource, record
from app.tokens import TokenDecryptError, load_token, mark_token_invalid

logger = logging.getLogger(__name__)
SessionFactory = async_sessionmaker[AsyncSession]

# How long the media stays downloadable while a post is being published.
PUBLIC_WINDOW = timedelta(hours=1)
LEASE = timedelta(minutes=5)
MAX_ATTEMPTS = 5
RETRY_DELAY = timedelta(minutes=2)
QUOTA_RETRY_DELAY = timedelta(hours=1)
# Images are usually ready at once; poll a little before giving the post back to the loop.
STATUS_POLLS = 5
STATUS_POLL_SECONDS = 2.0
CONTAINER_WAIT = timedelta(seconds=30)
# A video takes minutes. Its status is read once per pass, a pass every CONTAINER_STATUS_INTERVAL
# (the loop is free in between), and a container still not ready after this fails the post.
PROCESSING_MAX = timedelta(minutes=30)
# Orphan uploads (never attached to a post) and media of published posts are removed.
ORPHAN_MEDIA_AGE = timedelta(hours=24)
PUBLISHED_MEDIA_AGE = timedelta(days=7)

EDITABLE = frozenset({PostStatus.SCHEDULED, PostStatus.FAILED, PostStatus.MISSED})
_HASHTAG = re.compile(r"(?<!\w)#\w+")
_MENTION = re.compile(r"(?<![\w@])@[\w.]+")


class PostError(ValueError):
    """A rule of the calendar or of Instagram was broken. The message is safe to show."""


def check_caption(caption: str) -> str:
    caption = caption.strip()
    if len(caption) > CAPTION_MAX_CHARS:
        raise PostError(f"caption longer than {CAPTION_MAX_CHARS} characters")
    if len(_HASHTAG.findall(caption)) > CAPTION_MAX_HASHTAGS:
        raise PostError(f"more than {CAPTION_MAX_HASHTAGS} hashtags")
    if len(_MENTION.findall(caption)) > CAPTION_MAX_MENTIONS:
        raise PostError(f"more than {CAPTION_MAX_MENTIONS} mentions")
    return caption


def check_media_count(kind: PostKind, count: int) -> None:
    if kind == PostKind.IMAGE and count != 1:
        raise PostError("an image post takes exactly 1 image")
    if kind == PostKind.CAROUSEL and not 2 <= count <= CAROUSEL_MAX_ITEMS:
        raise PostError(f"a carousel takes 2 to {CAROUSEL_MAX_ITEMS} items")
    if kind == PostKind.REELS and count != 1:
        raise PostError("a reel takes exactly 1 video")


def check_media(kind: PostKind, assets: list[MediaAsset], thumb_offset_ms: int | None) -> None:
    """Count, type and cover of the media attached to a post. Video in a carousel is not
    supported yet, and a reel is one video."""
    check_media_count(kind, len(assets))
    videos = [a for a in assets if is_video(a.content_type)]
    if kind == PostKind.REELS:
        if len(videos) != 1:
            raise PostError("a reel takes exactly 1 video")
        duration = videos[0].duration_ms
        if thumb_offset_ms is not None and duration is not None and thumb_offset_ms > duration:
            raise PostError("the cover frame is after the end of the video")
    elif videos:
        raise PostError("photos and carousels take images only")


async def attach_media(session: AsyncSession, post: ScheduledPost, media_ids: list[int]) -> None:
    """Point the post at these uploads, in this order. Uploads it no longer uses go free."""
    if len(set(media_ids)) != len(media_ids):
        raise PostError("the same image twice")
    assets = {
        a.id: a
        for a in await session.scalars(select(MediaAsset).where(MediaAsset.id.in_(media_ids)))
    }
    for media_id in media_ids:
        asset = assets.get(media_id)
        if asset is None or (asset.post_id is not None and asset.post_id != post.id):
            raise PostError(f"media {media_id} not found or used by another post")
    for old in await session.scalars(select(MediaAsset).where(MediaAsset.post_id == post.id)):
        if old.id not in assets:
            old.post_id = None  # becomes an orphan; maintenance removes the file
    for position, media_id in enumerate(media_ids):
        assets[media_id].post_id = post.id
        assets[media_id].position = position


async def post_media(session: AsyncSession, post_id: int) -> list[MediaAsset]:
    rows = await session.scalars(
        select(MediaAsset).where(MediaAsset.post_id == post_id).order_by(MediaAsset.position)
    )
    return list(rows)


def reset_for_publishing(post: ScheduledPost) -> None:
    """Anything edited: the old container (if any) no longer matches the post."""
    post.status = PostStatus.SCHEDULED
    post.attempts = 0
    post.locked_until = None
    post.container_id = None
    post.container_created_at = None
    post.publish_started_at = None
    post.error = None


def reel_fields(
    video_url: str, caption: str, share_to_feed: bool, thumb_offset_ms: int | None
) -> dict[str, str]:
    """The container of a reel. cover_url (a separate image) is not offered yet."""
    fields = {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption,
        "share_to_feed": "true" if share_to_feed else "false",
    }
    if thumb_offset_ms is not None:
        fields["thumb_offset"] = str(thumb_offset_ms)
    return fields


# ---- the loop ----------------------------------------------------------------------------


async def recover_stale(sf: SessionFactory, *, at_boot: bool) -> int:
    """PUBLISHING with an expired lease (all of them at boot): back to SCHEDULED if
    media_publish was never called, UNCONFIRMED if it may have been."""
    now = utcnow()
    query = select(ScheduledPost).where(ScheduledPost.status == PostStatus.PUBLISHING)
    if not at_boot:
        query = query.where(ScheduledPost.locked_until < now)
    unconfirmed = 0
    async with sf() as session, session.begin():
        for post in await session.scalars(query):
            post.locked_until = None
            if post.publish_started_at is None:
                post.status = PostStatus.SCHEDULED
            else:
                post.status = PostStatus.UNCONFIRMED
                post.error = "interrupted while publishing; check the profile"
                unconfirmed += 1
        if unconfirmed:
            record(
                session,
                OpsSource.PUBLISHER,
                OpsLevel.WARNING,
                f"{unconfirmed} post(s) interrupted mid-publish are now UNCONFIRMED",
            )
    return unconfirmed


async def mark_missed(sf: SessionFactory, settings: Settings) -> int:
    """Never-tried posts whose time passed long ago wait for the owner."""
    cutoff = utcnow() - timedelta(minutes=settings.schedule_grace_minutes)
    async with sf() as session, session.begin():
        result = await session.execute(
            update(ScheduledPost)
            .where(
                ScheduledPost.status == PostStatus.SCHEDULED,
                ScheduledPost.attempts == 0,
                ScheduledPost.scheduled_at < cutoff,
            )
            .values(
                status=PostStatus.MISSED,
                error="the scheduled time passed while the instance was off",
                updated_at=utcnow(),
            )
        )
        missed = result.rowcount or 0  # type: ignore[attr-defined]
        if missed:
            record(
                session,
                OpsSource.PUBLISHER,
                OpsLevel.WARNING,
                f"{missed} post(s) missed their time and wait for you in the calendar",
            )
    return int(missed)


async def claim_due(sf: SessionFactory) -> int | None:
    now = utcnow()
    due = (
        select(ScheduledPost.id)
        .where(
            ScheduledPost.status == PostStatus.SCHEDULED,
            ScheduledPost.scheduled_at <= now,
            or_(ScheduledPost.locked_until.is_(None), ScheduledPost.locked_until <= now),
        )
        .order_by(ScheduledPost.scheduled_at, ScheduledPost.id)
        .limit(1)
        .scalar_subquery()
    )
    async with sf() as session, session.begin():
        result = await session.execute(
            update(ScheduledPost)
            .where(ScheduledPost.id == due, ScheduledPost.status == PostStatus.SCHEDULED)
            .values(status=PostStatus.PUBLISHING, locked_until=now + LEASE, updated_at=now)
            .returning(ScheduledPost.id)
        )
        return result.scalar_one_or_none()


class Publisher:
    def __init__(self, sf: SessionFactory, settings: Settings, meta: MetaClient) -> None:
        self._sf = sf
        self._settings = settings
        self._meta = meta

    async def run_once(self) -> int:
        """Publish every due post, one at a time. Returns how many were handled."""
        await recover_stale(self._sf, at_boot=False)
        await mark_missed(self._sf, self._settings)
        handled = 0
        while (post_id := await claim_due(self._sf)) is not None:
            try:
                await self._publish(post_id)
            except Exception:
                logger.exception("publisher: post %s crashed", post_id)
                await self._finish(post_id, PostStatus.FAILED, "internal error; see the logs")
            handled += 1
        return handled

    async def _finish(
        self,
        post_id: int,
        status: PostStatus,
        error: str | None,
        *,
        retry_in: timedelta | None = None,
        level: OpsLevel = OpsLevel.ERROR,
        uncount: bool = False,
    ) -> None:
        now = utcnow()
        async with self._sf() as session, session.begin():
            post = await session.get(ScheduledPost, post_id)
            if post is None:
                return
            if uncount:  # the pass only read a status: it was not a try
                post.attempts = max(1, post.attempts - 1)
            post.status = status
            post.error = error
            post.locked_until = now + retry_in if retry_in else None
            if status != PostStatus.SCHEDULED or retry_in is None:
                # Leaving the publishing window: the media stops being reachable from outside.
                for asset in await post_media(session, post_id):
                    asset.public_until = None
            if error and status != PostStatus.SCHEDULED:
                record(session, OpsSource.PUBLISHER, level, f"post {post_id}: {error}")

    async def _retry_or_fail(self, post_id: int, attempts: int, error: str) -> None:
        if attempts >= MAX_ATTEMPTS:
            await self._finish(
                post_id, PostStatus.FAILED, f"gave up after {attempts} tries: {error}"
            )
        else:
            await self._finish(post_id, PostStatus.SCHEDULED, error, retry_in=RETRY_DELAY)

    async def _publish(self, post_id: int) -> None:
        settings, meta = self._settings, self._meta
        now = utcnow()
        async with self._sf() as session, session.begin():
            post = await session.get(ScheduledPost, post_id)
            assert post is not None  # noqa: S101 (claimed in this process)
            post.attempts += 1
            attempts = post.attempts
            kind = PostKind(post.kind)
            caption = post.caption
            container_id = post.container_id
            share_to_feed = post.share_to_feed
            thumb_offset_ms = post.thumb_offset_ms
            if container_id is not None and post.container_created_at is None:
                post.container_created_at = now
            container_created_at = post.container_created_at
            assets = await post_media(session, post_id)
            # Opened (or kept open) on every pass: a video waits for Meta for minutes.
            for asset in assets:
                asset.public_until = now + PUBLIC_WINDOW
            files = [(a.public_token, a.content_type) for a in assets]
            try:
                check_media(kind, assets, thumb_offset_ms)
                media_problem = None
            except PostError as exc:
                media_problem = str(exc)
            try:
                loaded = await load_token(session, settings)
            except TokenDecryptError:
                loaded = None
        if loaded is None or loaded[0].status != AccountStatus.ACTIVE:
            await self._finish(post_id, PostStatus.FAILED, "no active Instagram account")
            return
        token = loaded[1]
        if media_problem is not None:
            await self._finish(post_id, PostStatus.FAILED, media_problem)
            return
        urls = [public_media_url(settings, t, content_type) for t, content_type in files]
        if any(u is None for u in urls):
            await self._finish(
                post_id, PostStatus.FAILED, "PUBLIC_URL is not set: Meta cannot fetch the media"
            )
            return

        try:
            # 1. The quota (100 posts per 24 h, a carousel counts as one). Best effort.
            try:
                quota = await meta.publishing_limit(token)
            except MetaError:
                quota = None
            if quota is not None and quota[0] >= quota[1]:
                await self._finish(
                    post_id,
                    PostStatus.SCHEDULED,
                    f"Meta's limit of {quota[1]} posts per 24 h reached; trying again in 1 h",
                    retry_in=QUOTA_RETRY_DELAY,
                )
                return
            # 2. The container (children first for a carousel).
            new_container = container_id is None
            if container_id is None:
                if kind == PostKind.IMAGE:
                    fields = {"image_url": str(urls[0]), "caption": caption}
                elif kind == PostKind.REELS:
                    fields = reel_fields(str(urls[0]), caption, share_to_feed, thumb_offset_ms)
                else:
                    children = [
                        await meta.create_container(
                            token, {"image_url": str(u), "is_carousel_item": "true"}
                        )
                        for u in urls
                    ]
                    fields = {
                        "media_type": "CAROUSEL",
                        "children": ",".join(children),
                        "caption": caption,
                    }
                container_id = await meta.create_container(token, fields)
                container_created_at = utcnow()
                async with self._sf() as session, session.begin():
                    post = await session.get(ScheduledPost, post_id)
                    assert post is not None  # noqa: S101
                    post.container_id = container_id
                    post.container_created_at = container_created_at
            # 3. Wait until Meta has downloaded and processed the media. Images: a few quick
            # polls in this pass. Video: one read per pass, the loop moves on in between.
            status_code, status_text = "", ""
            polls = 1 if kind == PostKind.REELS else STATUS_POLLS
            for poll in range(polls):
                status_code, status_text = await meta.container_status(token, container_id)
                if status_code != "IN_PROGRESS":
                    break
                if poll < polls - 1:
                    await asyncio.sleep(STATUS_POLL_SECONDS)
        except ConfirmedRejection as exc:
            await self._rejected(post_id, attempts, exc)
            return
        except (NotSent, AmbiguousFailure) as exc:
            # Nothing visible happens before media_publish: safe to try again.
            await self._retry_or_fail(post_id, attempts, str(exc))
            return

        if status_code == "IN_PROGRESS":
            assert container_created_at is not None  # noqa: S101 (set with the container)
            if utcnow() - container_created_at > PROCESSING_MAX:
                await self._drop_container(post_id)
                minutes = int(PROCESSING_MAX.total_seconds() // 60)
                await self._finish(
                    post_id,
                    PostStatus.FAILED,
                    f"Meta did not finish processing the media in {minutes} minutes",
                )
                return
            await self._finish(
                post_id,
                PostStatus.SCHEDULED,
                "Meta is still processing the media",
                retry_in=CONTAINER_STATUS_INTERVAL if kind == PostKind.REELS else CONTAINER_WAIT,
                uncount=not new_container,
            )
            return
        if status_code in {"ERROR", "EXPIRED"}:
            await self._drop_container(post_id)
            await self._finish(
                post_id,
                PostStatus.FAILED,
                f"Meta refused the media ({status_code}): {status_text}"[:300],
            )
            return
        if status_code == "PUBLISHED":  # published by an earlier, interrupted run
            await self._finish(
                post_id,
                PostStatus.UNCONFIRMED,
                "the container was already published; check the profile",
            )
            return

        # 4. The send. Written before the call, so a crash in between is never retried.
        async with self._sf() as session, session.begin():
            post = await session.get(ScheduledPost, post_id)
            assert post is not None  # noqa: S101
            post.publish_started_at = utcnow()
        try:
            media_id = await meta.publish_container(token, container_id)
        except NotSent as exc:
            async with self._sf() as session, session.begin():
                post = await session.get(ScheduledPost, post_id)
                assert post is not None  # noqa: S101
                post.publish_started_at = None
            await self._retry_or_fail(post_id, attempts, str(exc))
            return
        except ConfirmedRejection as exc:
            async with self._sf() as session, session.begin():
                post = await session.get(ScheduledPost, post_id)
                assert post is not None  # noqa: S101
                post.publish_started_at = None
            await self._rejected(post_id, attempts, exc)
            return
        except AmbiguousFailure as exc:
            await self._finish(
                post_id,
                PostStatus.UNCONFIRMED,
                f"no clear answer from Meta; check the profile before publishing again ({exc})",
                level=OpsLevel.WARNING,
            )
            return

        permalink: str | None = None
        try:
            body = await meta.get(token, media_id, {"fields": "permalink"})
            permalink = body.get("permalink") if isinstance(body.get("permalink"), str) else None
        except MetaError:
            pass  # the post is out; the link is a nicety
        async with self._sf() as session, session.begin():
            post = await session.get(ScheduledPost, post_id)
            assert post is not None  # noqa: S101
            post.ig_media_id = media_id
            post.permalink = permalink
            post.published_at = utcnow()
        await self._finish(post_id, PostStatus.PUBLISHED, None)
        async with self._sf() as session, session.begin():
            record(session, OpsSource.PUBLISHER, OpsLevel.INFO, f"post {post_id} published")

    async def _drop_container(self, post_id: int) -> None:
        """The container is dead (refused, expired, too slow): a new try starts from scratch."""
        async with self._sf() as session, session.begin():
            post = await session.get(ScheduledPost, post_id)
            assert post is not None  # noqa: S101
            post.container_id = None
            post.container_created_at = None

    async def _rejected(self, post_id: int, attempts: int, exc: ConfirmedRejection) -> None:
        if exc.kind == RejectionKind.TOKEN_INVALID:
            async with self._sf() as session, session.begin():
                await mark_token_invalid(session, exc.message)
            await self._finish(post_id, PostStatus.FAILED, f"token refused: {exc.message}")
        elif exc.kind == RejectionKind.RATE_LIMITED and attempts < MAX_ATTEMPTS:
            await self._finish(
                post_id,
                PostStatus.SCHEDULED,
                f"rate limited: {exc.message}",
                retry_in=QUOTA_RETRY_DELAY,
            )
        else:
            await self._finish(post_id, PostStatus.FAILED, f"Meta refused: {exc.message}")


async def verify_unconfirmed(
    sf: SessionFactory, settings: Settings, meta: MetaClient, post_id: int
) -> bool:
    """Look for the post on the profile. True (and PUBLISHED) if a post with the same caption
    appeared after publishing started."""
    async with sf() as session:
        post = await session.get(ScheduledPost, post_id)
        if post is None or post.status != PostStatus.UNCONFIRMED:
            raise PostError("only an unconfirmed post can be checked")
        started = post.publish_started_at or post.updated_at
        caption = post.caption.strip()
        loaded = await load_token(session, settings)
    if loaded is None:
        raise PostError("no Instagram account")
    recent = await meta.list_media(loaded[1], limit=10)
    for item in recent:
        stamp = _parse_ts(item.get("timestamp"))
        if stamp is None or stamp < started - timedelta(minutes=2):
            continue
        if str(item.get("caption") or "").strip() == caption:
            async with sf() as session, session.begin():
                post = await session.get(ScheduledPost, post_id)
                assert post is not None  # noqa: S101
                post.status = PostStatus.PUBLISHED
                post.ig_media_id = str(item.get("id") or "") or None
                post.permalink = item.get("permalink")
                post.published_at = stamp
                post.error = None
                record(session, OpsSource.PUBLISHER, OpsLevel.INFO, f"post {post_id} confirmed")
            return True
    return False


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return None


async def prune_media(sf: SessionFactory, settings: Settings) -> int:
    """Delete orphan uploads and the files of posts published a while ago."""
    now = utcnow()
    removed = 0
    async with sf() as session, session.begin():
        orphans = await session.scalars(
            select(MediaAsset).where(
                MediaAsset.post_id.is_(None), MediaAsset.created_at < now - ORPHAN_MEDIA_AGE
            )
        )
        published = await session.scalars(
            select(MediaAsset)
            .join(ScheduledPost, ScheduledPost.id == MediaAsset.post_id)
            .where(
                ScheduledPost.status == PostStatus.PUBLISHED,
                ScheduledPost.published_at < now - PUBLISHED_MEDIA_AGE,
            )
        )
        for asset in [*orphans, *published]:
            delete_media(settings, asset.public_token, asset.content_type)
            await session.delete(asset)
            removed += 1
    # Uploads cut off by a crash or a dropped connection, never registered.
    removed += prune_partials(settings, ORPHAN_MEDIA_AGE.total_seconds())
    return removed
