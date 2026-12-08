"""Scheduled posts: uploads, the calendar and the actions on each post. Publishing itself is
the publisher loop's job (app.publisher)."""

import asyncio
import os
from datetime import datetime
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api_models import (
    CalendarOut,
    MediaOut,
    PostIn,
    PostPatch,
    PublishNowIn,
    ScheduledPostOut,
    VerifyOut,
)
from app.db import utcnow
from app.errors import ApiError
from app.media import (
    JPEG,
    MediaError,
    MediaTooLarge,
    VideoInfo,
    check_jpeg,
    check_video,
    media_path,
    new_token,
    part_path,
    probe_video,
    store_stream,
    write_media,
)
from app.meta.errors import MetaError
from app.meta.limits import IMAGE_MAX_BYTES, REEL_MAX_BYTES
from app.models import MediaAsset, PostKind, PostStatus, ScheduledPost
from app.publisher import EDITABLE, PostError, reset_for_publishing, verify_unconfirmed
from app.routers.admin import MetaDep, require_admin
from app.routers.public import BodyTooLarge, SessionFactoryDep, SettingsDep, _read_limited
from app.schedule import (
    UNSET,
    PostConflict,
    PostNotFound,
    check_range,
    media_out,
    post_out,
    published_elsewhere,
    scheduled_in_range,
)
from app.schedule import create_post as schedule_post
from app.schedule import delete_post as unschedule_post
from app.schedule import get_post as _find_post
from app.schedule import update_post as reschedule_post

router = APIRouter(prefix="/api/v1/schedule", dependencies=[Depends(require_admin)])

# The video upload is the raw file as the body. The type is read from the file itself (ftyp),
# so a generic Content-Type is fine too.
VIDEO_CONTENT_TYPES = frozenset({"video/mp4", "video/quicktime", "application/octet-stream"})


def _wake(request: Request) -> None:
    event: asyncio.Event | None = getattr(request.app.state, "publisher_wake", None)
    if event is not None:
        event.set()


def _api_error(exc: PostError) -> NoReturn:
    status = 404 if isinstance(exc, PostNotFound) else 409 if isinstance(exc, PostConflict) else 422
    raise ApiError(status, str(exc)) from None


async def _get_post(session: AsyncSession, post_id: int) -> ScheduledPost:
    try:
        return await _find_post(session, post_id)
    except PostError as exc:
        _api_error(exc)


# ---- media -------------------------------------------------------------------------------


@router.post("/media", status_code=201)
async def upload_media(
    request: Request, settings: SettingsDep, session_factory: SessionFactoryDep
) -> MediaOut:
    """The raw JPEG as the body (Content-Type: image/jpeg). The dashboard converts first."""
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if content_type != JPEG:
        raise ApiError(415, "send the image as image/jpeg")
    try:
        raw = await _read_limited(request, IMAGE_MAX_BYTES)
        image = check_jpeg(raw)
    except BodyTooLarge:
        raise ApiError(413, "image larger than 8 MB") from None
    except MediaError as exc:
        raise ApiError(422, str(exc)) from None
    token = new_token()
    await asyncio.to_thread(write_media, settings, token, image.data)
    async with session_factory() as session, session.begin():
        asset = MediaAsset(
            public_token=token,
            content_type=JPEG,
            size_bytes=len(image.data),
            width=image.width,
            height=image.height,
        )
        session.add(asset)
        await session.flush()
        return media_out(asset)


@router.post("/videos", status_code=201)
async def upload_video(
    request: Request, settings: SettingsDep, session_factory: SessionFactoryDep
) -> MediaOut:
    """The raw MP4 or MOV file as the body, for a reel. Streamed to the data volume while it
    arrives (never held in memory or spooled to /tmp) and refused as soon as it passes 300 MB
    or its first bytes are not an MP4/MOV container. Then the box headers are read for the
    duration and the frame size; nothing is decoded."""
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if content_type not in VIDEO_CONTENT_TYPES:
        raise ApiError(415, "send the video as video/mp4 or video/quicktime")
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > REEL_MAX_BYTES:
        raise ApiError(413, "video larger than 300 MB")
    token = new_token()
    part = part_path(settings, token)
    try:
        size, _ = await store_stream(request.stream(), part, REEL_MAX_BYTES)
        info: VideoInfo = await asyncio.to_thread(probe_video, part)
        check_video(info)
    except MediaTooLarge:
        raise ApiError(413, "video larger than 300 MB") from None
    except MediaError as exc:
        await asyncio.to_thread(part.unlink, missing_ok=True)
        raise ApiError(422, str(exc)) from None
    await asyncio.to_thread(os.replace, part, media_path(settings, token, info.content_type))
    async with session_factory() as session, session.begin():
        asset = MediaAsset(
            public_token=token,
            content_type=info.content_type,
            size_bytes=size,
            width=info.width,
            height=info.height,
            duration_ms=info.duration_ms,
        )
        session.add(asset)
        await session.flush()
        return media_out(asset)


@router.get("/media/{media_id}/file", response_class=Response)
async def media_file(
    media_id: int, settings: SettingsDep, session_factory: SessionFactoryDep
) -> Response:
    """The file for the dashboard. Streamed from disk, with Range support so a video can be
    sought without downloading all of it."""
    async with session_factory() as session:
        asset = await session.get(MediaAsset, media_id)
    if asset is None:
        raise ApiError(404, "media not found")
    path = media_path(settings, asset.public_token, asset.content_type)
    if not await asyncio.to_thread(path.is_file):
        raise ApiError(404, "media file is gone")
    return FileResponse(
        path, media_type=asset.content_type, headers={"Cache-Control": "private, max-age=3600"}
    )


# ---- calendar ----------------------------------------------------------------------------


@router.get("/posts")
async def calendar(
    settings: SettingsDep,
    session_factory: SessionFactoryDep,
    start: Annotated[datetime, Query()],
    end: Annotated[datetime, Query()],
) -> CalendarOut:
    try:
        start, end = check_range(start, end)
    except PostError as exc:
        _api_error(exc)
    async with session_factory() as session:
        posts = await scheduled_in_range(session, start, end)
        ours = {p.ig_media_id for p in posts if p.ig_media_id}
        return CalendarOut(
            posts=[await post_out(session, p) for p in posts],
            published=await published_elsewhere(session, start, end, ours),
            can_publish=settings.public_url is not None,
        )


@router.post("/posts", status_code=201)
async def create_post(
    body: PostIn, request: Request, session_factory: SessionFactoryDep
) -> ScheduledPostOut:
    try:
        out = await schedule_post(
            session_factory,
            kind=PostKind(body.kind),
            caption=body.caption,
            scheduled_at=body.scheduled_at,
            media_ids=body.media_ids,
            share_to_feed=body.share_to_feed,
            thumb_offset_ms=body.thumb_offset_ms,
        )
    except PostError as exc:
        _api_error(exc)
    _wake(request)
    return out


@router.patch("/posts/{post_id}")
async def update_post(
    post_id: int, body: PostPatch, request: Request, session_factory: SessionFactoryDep
) -> ScheduledPostOut:
    try:
        out = await reschedule_post(
            session_factory,
            post_id,
            kind=PostKind(body.kind) if body.kind else None,
            caption=body.caption,
            scheduled_at=body.scheduled_at,
            media_ids=body.media_ids,
            share_to_feed=body.share_to_feed,
            thumb_offset_ms=(
                body.thumb_offset_ms if "thumb_offset_ms" in body.model_fields_set else UNSET
            ),
        )
    except PostError as exc:
        _api_error(exc)
    _wake(request)
    return out


@router.delete("/posts/{post_id}", status_code=204)
async def delete_post(post_id: int, session_factory: SessionFactoryDep) -> Response:
    """Removes the post from the calendar. A published post stays on Instagram: the API
    cannot delete it."""
    try:
        await unschedule_post(session_factory, post_id)
    except PostError as exc:
        _api_error(exc)
    return Response(status_code=204)


@router.post("/posts/{post_id}/publish-now")
async def publish_now(
    post_id: int, body: PublishNowIn, request: Request, session_factory: SessionFactoryDep
) -> ScheduledPostOut:
    async with session_factory() as session, session.begin():
        post = await _get_post(session, post_id)
        if post.status == PostStatus.UNCONFIRMED and not body.accept_duplicate_risk:
            raise ApiError(409, "the post may already be on the profile: check it first")
        if post.status not in {*EDITABLE, PostStatus.UNCONFIRMED}:
            raise ApiError(409, f"a {post.status.lower()} post cannot be published again")
        reset_for_publishing(post)
        post.scheduled_at = utcnow()
        await session.flush()
        out = await post_out(session, post)
    _wake(request)
    return out


@router.post("/posts/{post_id}/verify")
async def verify_post(
    post_id: int, settings: SettingsDep, session_factory: SessionFactoryDep, meta: MetaDep
) -> VerifyOut:
    """For an UNCONFIRMED post: look for it on the profile."""
    try:
        found = await verify_unconfirmed(session_factory, settings, meta, post_id)
    except PostError as exc:
        raise ApiError(409, str(exc)) from None
    except MetaError as exc:
        raise ApiError(502, f"could not read the profile: {exc}") from None
    async with session_factory() as session:
        post = await _get_post(session, post_id)
        return VerifyOut(found=found, post=await post_out(session, post))
