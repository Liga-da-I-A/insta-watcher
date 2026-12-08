"""Calendar actions on scheduled posts, shared by the admin API (routers/posts.py) and the MCP
server. Publishing itself is the publisher loop's job (app.publisher).

Every rule lives here or in app.publisher (check_caption, check_media_count, attach_media), so
the dashboard and an AI client can never schedule something the other would refuse. A post kind
is a member of PostKind, of ScheduleKind in app.api_models and a rule in publisher.check_media
(count, image or video, the reel's cover frame).
"""

from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api_models import MediaOut, PublishedOut, ScheduledPostOut
from app.db import utcnow
from app.media import is_video
from app.models import InsightMedia, MediaAsset, PostKind, PostStatus, ScheduledPost
from app.publisher import (
    EDITABLE,
    ORPHAN_MEDIA_AGE,
    PostError,
    attach_media,
    check_caption,
    check_media,
    check_media_count,
    post_media,
    reset_for_publishing,
)

SessionFactory = async_sessionmaker[AsyncSession]

# A post may be scheduled a little in the past (the form was open a while): it goes out now.
PAST_TOLERANCE = timedelta(minutes=5)
MAX_RANGE = timedelta(days=62)


class _Unset:
    """Marks an argument left out, where None is a value (the reel's cover back to frame 0)."""


UNSET = _Unset()


class PostNotFound(PostError):
    """No post (or no upload) with that id."""


class PostConflict(PostError):
    """The post exists but its state does not allow the action."""


def aware(value: datetime, name: str) -> datetime:
    if value.tzinfo is None:
        raise PostError(f"{name} needs a timezone (e.g. 2026-12-10T12:00:00-03:00)")
    return value


def check_scheduled_at(value: datetime) -> datetime:
    value = aware(value, "scheduled_at")
    if value < utcnow() - PAST_TOLERANCE:
        raise PostError("scheduled_at is in the past: use 'publish now' instead")
    return value


def check_range(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    start, end = aware(start, "start"), aware(end, "end")
    if end <= start or end - start > MAX_RANGE:
        raise PostError("end must come after start, at most 62 days later")
    return start, end


def media_out(asset: MediaAsset) -> MediaOut:
    return MediaOut(
        id=asset.id,
        kind="VIDEO" if is_video(asset.content_type) else "IMAGE",
        width=asset.width,
        height=asset.height,
        size_bytes=asset.size_bytes,
        duration_ms=asset.duration_ms,
    )


async def post_out(session: AsyncSession, post: ScheduledPost) -> ScheduledPostOut:
    media = await post_media(session, post.id)
    return ScheduledPostOut(
        id=post.id,
        kind=post.kind,
        caption=post.caption,
        scheduled_at=post.scheduled_at,
        status=post.status,
        error=post.error,
        attempts=post.attempts,
        permalink=post.permalink,
        published_at=post.published_at,
        media=[media_out(m) for m in media],
        editable=post.status in EDITABLE,
        share_to_feed=post.share_to_feed,
        thumb_offset_ms=post.thumb_offset_ms,
    )


async def get_post(session: AsyncSession, post_id: int) -> ScheduledPost:
    post = await session.get(ScheduledPost, post_id)
    if post is None:
        raise PostNotFound("post not found")
    return post


async def scheduled_in_range(
    session: AsyncSession, start: datetime, end: datetime
) -> list[ScheduledPost]:
    """Posts scheduled or published in [start, end), in calendar order."""
    rows = await session.scalars(
        select(ScheduledPost)
        .where(
            or_(
                and_(ScheduledPost.scheduled_at >= start, ScheduledPost.scheduled_at < end),
                and_(ScheduledPost.published_at >= start, ScheduledPost.published_at < end),
            )
        )
        .order_by(ScheduledPost.scheduled_at, ScheduledPost.id)
    )
    return list(rows)


async def published_elsewhere(
    session: AsyncSession, start: datetime, end: datetime, ours: set[str]
) -> list[PublishedOut]:
    """Posts on the profile in the range that did not come from the calendar (insights copy)."""
    rows = await session.scalars(
        select(InsightMedia)
        .where(InsightMedia.posted_at >= start, InsightMedia.posted_at < end)
        .order_by(InsightMedia.posted_at)
    )
    return [
        PublishedOut(
            media_id=m.media_id,
            posted_at=m.posted_at,
            media_type=m.media_type,
            caption=m.caption,
            permalink=m.permalink,
            thumbnail_url=m.thumbnail_url or m.media_url,
        )
        for m in rows
        if m.media_id not in ours
    ]


async def unattached_media(sf: SessionFactory, limit: int) -> list[tuple[MediaAsset, datetime]]:
    """Uploads not used by any post yet, newest first, with when maintenance removes them."""
    async with sf() as session:
        rows = await session.scalars(
            select(MediaAsset)
            .where(MediaAsset.post_id.is_(None))
            .order_by(MediaAsset.id.desc())
            .limit(limit)
        )
        return [(a, a.created_at + ORPHAN_MEDIA_AGE) for a in rows]


async def create_post(
    sf: SessionFactory,
    *,
    kind: PostKind,
    caption: str,
    scheduled_at: datetime,
    media_ids: Sequence[int],
    share_to_feed: bool = True,
    thumb_offset_ms: int | None = None,
) -> ScheduledPostOut:
    """Raises PostError with a message that is safe to show. share_to_feed and thumb_offset_ms
    are for reels (also in the feed grid; the cover frame, in ms)."""
    caption = check_caption(caption)
    check_media_count(kind, len(media_ids))
    scheduled_at = check_scheduled_at(scheduled_at)
    async with sf() as session, session.begin():
        post = ScheduledPost(
            kind=kind,
            caption=caption,
            scheduled_at=scheduled_at,
            share_to_feed=share_to_feed,
            thumb_offset_ms=thumb_offset_ms if kind == PostKind.REELS else None,
        )
        session.add(post)
        await session.flush()
        await attach_media(session, post, list(media_ids))
        await session.flush()
        check_media(kind, await post_media(session, post.id), post.thumb_offset_ms)
        return await post_out(session, post)


async def update_post(
    sf: SessionFactory,
    post_id: int,
    *,
    kind: PostKind | None = None,
    caption: str | None = None,
    scheduled_at: datetime | None = None,
    media_ids: Sequence[int] | None = None,
    share_to_feed: bool | None = None,
    thumb_offset_ms: int | _Unset | None = UNSET,
) -> ScheduledPostOut:
    """Edit or move a post that has not gone out. It goes back to SCHEDULED. thumb_offset_ms
    left out keeps the cover; None sets it back to the first frame."""
    async with sf() as session, session.begin():
        post = await get_post(session, post_id)
        if post.status not in EDITABLE:
            raise PostConflict(f"a {post.status.lower()} post cannot be edited")
        new_kind = kind or PostKind(post.kind)
        if share_to_feed is not None:
            post.share_to_feed = share_to_feed
        if not isinstance(thumb_offset_ms, _Unset):
            post.thumb_offset_ms = thumb_offset_ms
        if new_kind != PostKind.REELS:
            post.thumb_offset_ms = None
        if caption is not None:
            post.caption = check_caption(caption)
        if media_ids is not None:
            check_media_count(new_kind, len(media_ids))
            await attach_media(session, post, list(media_ids))
            await session.flush()
        check_media(new_kind, await post_media(session, post.id), post.thumb_offset_ms)
        post.kind = new_kind
        if scheduled_at is not None:
            post.scheduled_at = check_scheduled_at(scheduled_at)
        elif post.status == PostStatus.MISSED or post.scheduled_at < utcnow() - PAST_TOLERANCE:
            raise PostError("choose a new date: the old one has passed")
        reset_for_publishing(post)
        await session.flush()
        return await post_out(session, post)


async def delete_post(sf: SessionFactory, post_id: int, *, only_unpublished: bool = False) -> None:
    """Take the post off the calendar. A published post stays on Instagram: the API cannot
    delete it. With only_unpublished, only posts that never went out (or failed) qualify."""
    async with sf() as session, session.begin():
        post = await get_post(session, post_id)
        if post.status == PostStatus.PUBLISHING:
            raise PostConflict("the post is being published right now")
        if only_unpublished and post.status not in EDITABLE:
            raise PostConflict(f"a {post.status.lower()} post cannot be cancelled")
        for asset in await post_media(session, post.id):
            asset.post_id = None  # orphan: the file is removed by maintenance
            asset.public_until = None
        await session.delete(post)
