"""Scheduled posts: uploads, the calendar rules and the publisher's safety rules."""

import json
import os
import struct
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import respx
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db import utcnow
from app.media import (
    MediaError,
    VideoInfo,
    check_jpeg,
    check_video,
    media_path,
    probe_video,
)
from app.meta.client import GRAPH_HOST, MetaClient
from app.models import Account, MediaAsset, PostStatus, ScheduledPost
from app.publisher import Publisher, mark_missed, prune_media, recover_stale
from app.tokens import TokenCipher
from tests.conftest import strong_secrets

TOKEN = "IGAAplaintexttoken" + "y" * 40
BASE = f"{GRAPH_HOST}/v25.0"
PUBLIC = "https://insta.exemplo.com"


def fake_jpeg(width: int = 1080, height: int = 1350, *, exif: bool = True) -> bytes:
    """A JPEG with the markers the checker reads. Pixels are not decoded, so they are noise."""

    def seg(marker: int, payload: bytes) -> bytes:
        return bytes((0xFF, marker)) + (len(payload) + 2).to_bytes(2, "big") + payload

    parts = [b"\xff\xd8", seg(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")]
    if exif:
        parts.append(seg(0xE1, b"Exif\x00\x00GPS-LATITUDE-SECRET"))
    parts.append(seg(0xDB, b"\x00" + bytes(64)))
    sof = b"\x08" + height.to_bytes(2, "big") + width.to_bytes(2, "big") + b"\x01\x01\x11\x00"
    parts.append(seg(0xC0, sof))
    parts.append(seg(0xDA, b"\x01\x01\x00\x00\x3f\x00"))
    parts.append(b"\x12\x34\xff\x00\x56" * 20 + b"\xff\xd9")
    return b"".join(parts)


@pytest.fixture
def settings(database_url: str, tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        database_url=database_url,
        media_dir=str(tmp_path / "media"),
        public_url=PUBLIC,
        **strong_secrets(),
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


@pytest.fixture
def publisher(app: FastAPI, settings: Settings, sf: async_sessionmaker[AsyncSession]) -> Publisher:
    meta: MetaClient = app.state.meta
    return Publisher(sf, settings, meta)


@pytest.fixture(autouse=True)
def fast_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.publisher.STATUS_POLL_SECONDS", 0)


async def add_account(sf: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    blob = TokenCipher(settings.encryption_key.get_secret_value()).encrypt(TOKEN)
    async with sf() as session, session.begin():
        session.add(
            Account(
                id=1,
                ig_user_id="17841400000000001",
                username="dono",
                token_encrypted=blob,
                token_set_at=utcnow(),
            )
        )


async def upload(api: httpx.AsyncClient, data: bytes | None = None) -> int:
    response = await api.post(
        "/api/v1/schedule/media",
        content=data or fake_jpeg(),
        headers={"content-type": "image/jpeg"},
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def schedule(
    api: httpx.AsyncClient, kind: str = "IMAGE", n: int = 1, at: timedelta = timedelta(hours=2)
) -> dict[str, object]:
    ids = [await upload(api) for _ in range(n)]
    response = await api.post(
        "/api/v1/schedule/posts",
        json={
            "kind": kind,
            "caption": "Novo post #liga",
            "scheduled_at": (utcnow() + at).isoformat(),
            "media_ids": ids,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


async def make_due(sf: async_sessionmaker[AsyncSession], post_id: int) -> None:
    async with sf() as session, session.begin():
        post = await session.get(ScheduledPost, post_id)
        assert post is not None
        post.scheduled_at = utcnow() - timedelta(seconds=5)


def mock_publish(*, publish: httpx.Response | None = None) -> dict[str, respx.Route]:
    counter = {"n": 0}

    def container(request: httpx.Request) -> httpx.Response:
        counter["n"] += 1
        return httpx.Response(200, json={"id": f"c{counter['n']}"})

    return {
        "limit": respx.get(f"{BASE}/me/content_publishing_limit").mock(
            return_value=httpx.Response(
                200, json={"data": [{"quota_usage": 3, "config": {"quota_total": 100}}]}
            )
        ),
        "container": respx.post(f"{BASE}/me/media").mock(side_effect=container),
        "status": respx.get(url__regex=rf"{BASE}/c\d+").mock(
            return_value=httpx.Response(200, json={"status_code": "FINISHED", "id": "c"})
        ),
        "publish": respx.post(f"{BASE}/me/media_publish").mock(
            return_value=publish or httpx.Response(200, json={"id": "17900000000000001"})
        ),
        "permalink": respx.get(f"{BASE}/17900000000000001").mock(
            return_value=httpx.Response(200, json={"permalink": "https://instagram.com/p/X/"})
        ),
    }


async def get_post(sf: async_sessionmaker[AsyncSession], post_id: int) -> ScheduledPost:
    async with sf() as session:
        post = await session.get(ScheduledPost, post_id)
    assert post is not None
    return post


# ---- the JPEG check ----------------------------------------------------------------------


def test_jpeg_metadata_is_stripped() -> None:
    image = check_jpeg(fake_jpeg(1080, 1350))
    assert (image.width, image.height) == (1080, 1350)
    assert b"GPS-LATITUDE-SECRET" not in image.data
    assert image.data.startswith(b"\xff\xd8") and image.data.endswith(b"\xff\xd9")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"\x89PNG\r\n\x1a\n" + bytes(100), "not a JPEG"),
        (fake_jpeg()[:-60], "truncated"),
        (fake_jpeg(1080, 2000), "aspect ratio"),  # taller than 4:5
        (fake_jpeg(2100, 1000), "aspect ratio"),  # wider than 1.91:1
        (fake_jpeg(200, 200), "narrower"),
        (b"\xff\xd8\xff\xd9", "without image data"),
    ],
)
def test_bad_images_are_refused(data: bytes, message: str) -> None:
    with pytest.raises(MediaError, match=message):
        check_jpeg(data)


# ---- uploads and the calendar ------------------------------------------------------------


async def test_upload_stores_a_clean_copy(
    api: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    media_id = await upload(api)
    async with sf() as session:
        asset = await session.get(MediaAsset, media_id)
    assert asset is not None
    stored = media_path(settings, asset.public_token).read_bytes()
    assert b"GPS-LATITUDE-SECRET" not in stored
    file = await api.get(f"/api/v1/schedule/media/{media_id}/file")
    assert file.status_code == 200 and file.headers["content-type"] == "image/jpeg"


async def test_upload_needs_a_jpeg(api: httpx.AsyncClient) -> None:
    response = await api.post(
        "/api/v1/schedule/media", content=b"x" * 100, headers={"content-type": "image/png"}
    )
    assert response.status_code == 415
    response = await api.post(
        "/api/v1/schedule/media", content=b"x" * 100, headers={"content-type": "image/jpeg"}
    )
    assert response.status_code == 422


async def test_media_is_not_public_outside_publishing(
    api: httpx.AsyncClient, client: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    media_id = await upload(api)
    async with sf() as session:
        asset = await session.get(MediaAsset, media_id)
    assert asset is not None
    url = f"/media/{asset.public_token}.jpg"
    assert (await client.get(url)).status_code == 404
    async with sf() as session, session.begin():
        row = await session.get(MediaAsset, media_id)
        assert row is not None
        row.public_until = utcnow() + timedelta(minutes=10)
    response = await client.get(url)
    assert response.status_code == 200 and response.content.startswith(b"\xff\xd8")
    assert (await client.get("/media/not-a-token.jpg")).status_code == 404
    assert (await client.get(f"/media/{asset.public_token}.png")).status_code == 404


async def test_calendar_lists_the_month(api: httpx.AsyncClient) -> None:
    post = await schedule(api, "CAROUSEL", 3)
    start = (utcnow() - timedelta(days=1)).isoformat()
    end = (utcnow() + timedelta(days=30)).isoformat()
    response = await api.get("/api/v1/schedule/posts", params={"start": start, "end": end})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [p["id"] for p in body["posts"]] == [post["id"]]
    assert len(body["posts"][0]["media"]) == 3
    assert body["posts"][0]["editable"] is True
    assert body["can_publish"] is True


@pytest.mark.parametrize(
    ("kind", "n", "caption", "message"),
    [
        ("IMAGE", 2, "", "exactly 1"),
        ("CAROUSEL", 1, "", "2 to 10"),
        ("IMAGE", 1, " ".join(f"#t{i}" for i in range(31)), "hashtags"),
        ("IMAGE", 1, " ".join(f"@p{i}" for i in range(21)), "mentions"),
    ],
)
async def test_instagram_rules_are_checked(
    api: httpx.AsyncClient, kind: str, n: int, caption: str, message: str
) -> None:
    ids = [await upload(api) for _ in range(n)]
    response = await api.post(
        "/api/v1/schedule/posts",
        json={
            "kind": kind,
            "caption": caption,
            "scheduled_at": (utcnow() + timedelta(hours=1)).isoformat(),
            "media_ids": ids,
        },
    )
    assert response.status_code == 422
    assert message in response.text


async def test_past_dates_and_reused_media_are_refused(api: httpx.AsyncClient) -> None:
    media_id = await upload(api)
    past = await api.post(
        "/api/v1/schedule/posts",
        json={
            "kind": "IMAGE",
            "scheduled_at": (utcnow() - timedelta(hours=1)).isoformat(),
            "media_ids": [media_id],
        },
    )
    assert past.status_code == 422
    first = await schedule(api)
    media = first["media"]
    assert isinstance(media, list)
    reuse = await api.post(
        "/api/v1/schedule/posts",
        json={
            "kind": "IMAGE",
            "scheduled_at": (utcnow() + timedelta(hours=1)).isoformat(),
            "media_ids": [media[0]["id"]],
        },
    )
    assert reuse.status_code == 422


async def test_move_edit_and_delete(api: httpx.AsyncClient) -> None:
    post = await schedule(api)
    new_time = (utcnow() + timedelta(days=3)).replace(microsecond=0)
    moved = await api.patch(
        f"/api/v1/schedule/posts/{post['id']}",
        json={"scheduled_at": new_time.isoformat(), "caption": "Outra legenda"},
    )
    assert moved.status_code == 200
    assert moved.json()["caption"] == "Outra legenda"
    assert moved.json()["scheduled_at"].startswith(new_time.strftime("%Y-%m-%dT%H:%M:%S"))
    assert (await api.delete(f"/api/v1/schedule/posts/{post['id']}")).status_code == 204
    assert (await api.patch(f"/api/v1/schedule/posts/{post['id']}", json={})).status_code == 404


# ---- publishing --------------------------------------------------------------------------


@respx.mock
async def test_publishes_an_image_when_due(
    api: httpx.AsyncClient,
    sf: async_sessionmaker[AsyncSession],
    settings: Settings,
    publisher: Publisher,
) -> None:
    await add_account(sf, settings)
    post = await schedule(api)
    post_id = int(str(post["id"]))
    routes = mock_publish()
    assert await publisher.run_once() == 0  # not due yet
    await make_due(sf, post_id)
    assert await publisher.run_once() == 1

    done = await get_post(sf, post_id)
    assert done.status == PostStatus.PUBLISHED
    assert done.permalink == "https://instagram.com/p/X/"
    sent = json.loads(routes["container"].calls.last.request.content)
    assert sent["image_url"].startswith(f"{PUBLIC}/media/") and sent["caption"] == "Novo post #liga"
    assert json.loads(routes["publish"].calls.last.request.content) == {"creation_id": "c1"}
    async with sf() as session:
        assets = (await session.scalars(select(MediaAsset))).all()
    assert all(a.public_until is None for a in assets)  # closed again


@respx.mock
async def test_carousel_creates_children_first(
    api: httpx.AsyncClient,
    sf: async_sessionmaker[AsyncSession],
    settings: Settings,
    publisher: Publisher,
) -> None:
    await add_account(sf, settings)
    post_id = int(str((await schedule(api, "CAROUSEL", 3))["id"]))
    routes = mock_publish()
    await make_due(sf, post_id)
    await publisher.run_once()
    bodies = [json.loads(c.request.content) for c in routes["container"].calls]
    assert [b.get("is_carousel_item") for b in bodies[:3]] == ["true"] * 3
    assert bodies[3] == {
        "media_type": "CAROUSEL",
        "children": "c1,c2,c3",
        "caption": "Novo post #liga",
    }
    assert (await get_post(sf, post_id)).status == PostStatus.PUBLISHED


@respx.mock
async def test_unclear_publish_is_never_repeated(
    api: httpx.AsyncClient,
    sf: async_sessionmaker[AsyncSession],
    settings: Settings,
    publisher: Publisher,
) -> None:
    await add_account(sf, settings)
    post_id = int(str((await schedule(api))["id"]))
    routes = mock_publish(publish=httpx.Response(500, text="oops"))
    await make_due(sf, post_id)
    await publisher.run_once()
    assert (await get_post(sf, post_id)).status == PostStatus.UNCONFIRMED
    await publisher.run_once()
    assert routes["publish"].call_count == 1
    refused = await api.post(f"/api/v1/schedule/posts/{post_id}/publish-now", json={})
    assert refused.status_code == 409
    again = await api.post(
        f"/api/v1/schedule/posts/{post_id}/publish-now", json={"accept_duplicate_risk": True}
    )
    assert again.status_code == 200 and again.json()["status"] == "SCHEDULED"


@respx.mock
async def test_verify_finds_the_post_on_the_profile(
    api: httpx.AsyncClient,
    sf: async_sessionmaker[AsyncSession],
    settings: Settings,
    publisher: Publisher,
) -> None:
    await add_account(sf, settings)
    post_id = int(str((await schedule(api))["id"]))
    mock_publish(publish=httpx.Response(500, text="oops"))
    await make_due(sf, post_id)
    await publisher.run_once()
    stamp = (utcnow() + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%S+0000")
    respx.get(f"{BASE}/me/media").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "1790",
                        "timestamp": stamp,
                        "caption": "Novo post #liga",
                        "permalink": "https://instagram.com/p/Y/",
                    }
                ]
            },
        )
    )
    body = (await api.post(f"/api/v1/schedule/posts/{post_id}/verify")).json()
    assert body["found"] is True and body["post"]["status"] == "PUBLISHED"


@respx.mock
async def test_refused_media_fails_with_the_reason(
    api: httpx.AsyncClient,
    sf: async_sessionmaker[AsyncSession],
    settings: Settings,
    publisher: Publisher,
) -> None:
    await add_account(sf, settings)
    post_id = int(str((await schedule(api))["id"]))
    routes = mock_publish()
    routes["container"].mock(
        return_value=httpx.Response(
            400, json={"error": {"message": "Only photo or video can be accepted", "code": 9004}}
        )
    )
    await make_due(sf, post_id)
    await publisher.run_once()
    post = await get_post(sf, post_id)
    assert post.status == PostStatus.FAILED and "Only photo or video" in (post.error or "")
    assert routes["publish"].call_count == 0


@respx.mock
async def test_connection_failure_before_publishing_is_retried(
    api: httpx.AsyncClient,
    sf: async_sessionmaker[AsyncSession],
    settings: Settings,
    publisher: Publisher,
) -> None:
    await add_account(sf, settings)
    post_id = int(str((await schedule(api))["id"]))
    routes = mock_publish()
    routes["container"].mock(side_effect=httpx.ConnectError("down"))
    await make_due(sf, post_id)
    await publisher.run_once()
    post = await get_post(sf, post_id)
    assert post.status == PostStatus.SCHEDULED and post.attempts == 1
    assert post.locked_until is not None and post.locked_until > utcnow()


async def test_without_public_url_nothing_is_published(database_url: str, tmp_path: Path) -> None:
    from app.factory import create_app

    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, database_url=database_url, media_dir=str(tmp_path), **strong_secrets()
    )
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        sf: async_sessionmaker[AsyncSession] = application.state.session_factory
        await add_account(sf, settings)
        transport = httpx.ASGITransport(app=application)
        headers = {"authorization": f"Bearer {settings.api_admin_token.get_secret_value()}"}
        async with httpx.AsyncClient(
            transport=transport, base_url="http://t", headers=headers
        ) as c:
            post_id = int(str((await schedule(c))["id"]))
        await make_due(sf, post_id)
        await Publisher(sf, settings, application.state.meta).run_once()
        post = await get_post(sf, post_id)
    assert post.status == PostStatus.FAILED and "PUBLIC_URL" in (post.error or "")


async def test_old_posts_are_missed_not_sent_late(
    api: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    post_id = int(str((await schedule(api))["id"]))
    async with sf() as session, session.begin():
        post = await session.get(ScheduledPost, post_id)
        assert post is not None
        post.scheduled_at = utcnow() - timedelta(hours=3)
    assert await mark_missed(sf, settings) == 1
    assert (await get_post(sf, post_id)).status == PostStatus.MISSED
    stale = await api.patch(f"/api/v1/schedule/posts/{post_id}", json={"caption": "x"})
    assert stale.status_code == 422  # needs a new date
    fixed = await api.patch(
        f"/api/v1/schedule/posts/{post_id}",
        json={"scheduled_at": (utcnow() + timedelta(hours=1)).isoformat()},
    )
    assert fixed.json()["status"] == "SCHEDULED"


async def test_interrupted_publish_becomes_unconfirmed(
    api: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession]
) -> None:
    a = int(str((await schedule(api))["id"]))
    b = int(str((await schedule(api))["id"]))
    async with sf() as session, session.begin():
        for post_id, started in ((a, True), (b, False)):
            post = await session.get(ScheduledPost, post_id)
            assert post is not None
            post.status = PostStatus.PUBLISHING
            post.publish_started_at = utcnow() if started else None
    assert await recover_stale(sf, at_boot=True) == 1
    assert (await get_post(sf, a)).status == PostStatus.UNCONFIRMED
    assert (await get_post(sf, b)).status == PostStatus.SCHEDULED


async def test_orphan_uploads_are_pruned(
    api: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    media_id = await upload(api)
    async with sf() as session, session.begin():
        asset = await session.get(MediaAsset, media_id)
        assert asset is not None
        asset.created_at = utcnow() - timedelta(days=2)
        token = asset.public_token
    assert media_path(settings, token).exists()
    assert await prune_media(sf, settings) == 1
    assert not media_path(settings, token).exists()


# ---- reels ---------------------------------------------------------------------------------


def box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def fake_video(
    width: int = 1080,
    height: int = 1920,
    seconds: float = 10.0,
    *,
    brand: bytes = b"isom",
    rotate: bool = False,
    track: bytes = b"vide",
    moov: bool = True,
    data: int = 64,
) -> bytes:
    """An MP4 with the boxes the checker reads (width and height as shown). The frames are
    noise: nothing is decoded."""
    ftyp = box(b"ftyp", brand + b"\x00\x00\x02\x00" + brand + b"mp41")
    mvhd = box(
        b"mvhd", bytes(4) + bytes(8) + struct.pack(">II", 1000, int(seconds * 1000)) + bytes(80)
    )
    a, b, c, d = (0, 0x10000, -0x10000, 0) if rotate else (0x10000, 0, 0, 0x10000)
    matrix = struct.pack(">9i", a, b, 0, c, d, 0, 0, 0, 0x40000000)
    stored = (height, width) if rotate else (width, height)
    tkhd = box(
        b"tkhd",
        b"\x00\x00\x00\x03" + bytes(36) + matrix + struct.pack(">II", *(v << 16 for v in stored)),
    )
    hdlr = box(b"hdlr", bytes(8) + track + bytes(12) + b"\x00")
    trak = box(b"trak", tkhd + box(b"mdia", hdlr))
    mdat = box(b"mdat", bytes(data))
    # moov after mdat, as phone cameras write it.
    return ftyp + mdat + (box(b"moov", mvhd + trak) if moov else b"")


def probe_bytes(tmp_path: Path, data: bytes) -> VideoInfo:
    path = tmp_path / "v.bin"
    path.write_bytes(data)
    info = probe_video(path)
    check_video(info)
    return info


async def upload_video(api: httpx.AsyncClient, data: bytes | None = None) -> int:
    response = await api.post(
        "/api/v1/schedule/videos",
        content=data or fake_video(),
        headers={"content-type": "video/mp4"},
    )
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def schedule_reel(api: httpx.AsyncClient, **fields: object) -> dict[str, object]:
    video_id = await upload_video(api)
    response = await api.post(
        "/api/v1/schedule/posts",
        json={
            "kind": "REELS",
            "caption": "Reel novo #liga",
            "scheduled_at": (utcnow() + timedelta(hours=2)).isoformat(),
            "media_ids": [video_id],
            **fields,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def files_in(settings: Settings, pattern: str = "*") -> list[Path]:
    return list(Path(settings.media_dir).glob(pattern))


def chunked(data: bytes, size: int, pulled: list[int]) -> AsyncIterator[bytes]:
    async def gen() -> AsyncIterator[bytes]:
        for i in range(0, len(data), size):
            pulled.append(i)
            yield data[i : i + size]

    return gen()


def test_video_headers_are_read(tmp_path: Path) -> None:
    info = probe_bytes(tmp_path, fake_video(1080, 1920, 12.5))
    assert info == VideoInfo("video/mp4", 1080, 1920, 12500)
    # A phone's portrait video: landscape frames plus a quarter turn in the track matrix.
    rotated = probe_bytes(tmp_path, fake_video(1080, 1920, rotate=True))
    assert (rotated.width, rotated.height) == (1080, 1920)
    assert probe_bytes(tmp_path, fake_video(brand=b"qt  ")).content_type == "video/quicktime"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (fake_jpeg(), "not an MP4 or MOV"),
        (fake_video(brand=b"heic").replace(b"mp41", b"mif1"), "not an MP4 or MOV"),
        (fake_video(moov=False), "without a movie header"),
        (fake_video(track=b"soun"), "without a video track"),
        (fake_video(seconds=2), "shorter than 3 seconds"),
        (fake_video(seconds=15 * 60 + 1), "longer than 15 minutes"),
        (fake_video(2160, 3840), "wider than 1920"),
        (fake_video()[:-20], "damaged"),
    ],
)
def test_bad_videos_are_refused(tmp_path: Path, data: bytes, message: str) -> None:
    with pytest.raises(MediaError, match=message):
        probe_bytes(tmp_path, data)


async def test_video_upload_is_written_to_disk_and_served_in_ranges(
    api: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    pulled: list[int] = []
    video = fake_video(data=300_000)
    response = await api.post(
        "/api/v1/schedule/videos",
        content=chunked(video, 64 * 1024, pulled),
        headers={"content-type": "video/mp4"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["kind"] == "VIDEO" and body["duration_ms"] == 10000
    assert (body["width"], body["height"], body["size_bytes"]) == (1080, 1920, len(video))
    async with sf() as session:
        asset = await session.get(MediaAsset, body["id"])
    assert asset is not None and asset.content_type == "video/mp4"
    assert media_path(settings, asset.public_token, "video/mp4").read_bytes() == video
    assert not files_in(settings, "*.part")

    part = await api.get(
        f"/api/v1/schedule/media/{body['id']}/file", headers={"range": "bytes=0-99"}
    )
    assert part.status_code == 206 and part.headers["content-type"] == "video/mp4"
    assert part.content == video[:100]


async def test_video_size_cap_is_enforced_while_streaming(
    api: httpx.AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.routers.posts.REEL_MAX_BYTES", 8 * 1024)
    pulled: list[int] = []
    response = await api.post(
        "/api/v1/schedule/videos",
        content=chunked(fake_video(data=200 * 1024), 1024, pulled),
        headers={"content-type": "video/mp4"},
    )
    assert response.status_code == 413
    assert len(pulled) < 20  # stopped near the cap, not after reading all 200 chunks
    assert not files_in(settings)
    declared = await api.post(
        "/api/v1/schedule/videos",
        content=b"x" * 10,
        headers={"content-type": "video/mp4", "content-length": str(9 * 1024)},
    )
    assert declared.status_code == 413


async def test_not_a_video_is_refused_on_the_first_bytes(
    api: httpx.AsyncClient, settings: Settings
) -> None:
    pulled: list[int] = []
    response = await api.post(
        "/api/v1/schedule/videos",
        content=chunked(b"<html>" + bytes(500_000), 1024, pulled),
        headers={"content-type": "video/mp4"},
    )
    assert response.status_code == 422 and "not an MP4 or MOV" in response.text
    assert len(pulled) < 5
    assert not files_in(settings)
    wrong_type = await api.post(
        "/api/v1/schedule/videos", content=fake_video(), headers={"content-type": "image/jpeg"}
    )
    assert wrong_type.status_code == 415


async def test_reel_rules_are_checked(api: httpx.AsyncClient) -> None:
    image_id = await upload(api)
    video_id = await upload_video(api)
    at = (utcnow() + timedelta(hours=1)).isoformat()
    cases = [
        ({"kind": "REELS", "media_ids": [image_id]}, "exactly 1 video"),
        ({"kind": "IMAGE", "media_ids": [video_id]}, "images only"),
        ({"kind": "CAROUSEL", "media_ids": [image_id, video_id]}, "images only"),
        (
            {"kind": "REELS", "media_ids": [video_id], "thumb_offset_ms": 10_001},
            "after the end",
        ),
    ]
    for fields, message in cases:
        response = await api.post("/api/v1/schedule/posts", json={"scheduled_at": at, **fields})
        assert response.status_code == 422, fields
        assert message in response.text


@respx.mock
async def test_reel_waits_for_processing_without_holding_the_loop(
    api: httpx.AsyncClient,
    client: httpx.AsyncClient,
    sf: async_sessionmaker[AsyncSession],
    settings: Settings,
    publisher: Publisher,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await add_account(sf, settings)
    reel = await schedule_reel(api, share_to_feed=False, thumb_offset_ms=1500)
    assert reel["share_to_feed"] is False and reel["thumb_offset_ms"] == 1500
    reel_id = int(str(reel["id"]))
    image_id = int(str((await schedule(api))["id"]))
    routes = mock_publish()
    states = {"c1": "IN_PROGRESS"}
    routes["status"].mock(
        side_effect=lambda request: httpx.Response(
            200, json={"status_code": states.get(request.url.path.rsplit("/", 1)[-1], "FINISHED")}
        )
    )

    async def no_sleep(_: float) -> None:
        raise AssertionError("the publisher slept while a video was processing")

    monkeypatch.setattr("app.publisher.asyncio.sleep", no_sleep)
    await make_due(sf, reel_id)
    await make_due(sf, image_id)
    assert await publisher.run_once() == 2  # the reel waits, the photo goes out meanwhile

    sent = json.loads(routes["container"].calls[0].request.content)
    assert sent["media_type"] == "REELS" and sent["video_url"].endswith(".mp4")
    assert sent["video_url"].startswith(f"{PUBLIC}/media/")
    assert (sent["share_to_feed"], sent["thumb_offset"]) == ("false", "1500")
    assert sent["caption"] == "Reel novo #liga"
    assert (await get_post(sf, image_id)).status == PostStatus.PUBLISHED
    waiting = await get_post(sf, reel_id)
    assert waiting.status == PostStatus.SCHEDULED and waiting.attempts == 1
    assert waiting.locked_until is not None
    assert timedelta(seconds=50) < waiting.locked_until - utcnow() <= timedelta(minutes=1)
    # Meta can still download the video while it waits.
    video_path = sent["video_url"].removeprefix(PUBLIC)
    fetched = await client.get(video_path)
    assert fetched.status_code == 200 and fetched.headers["content-type"] == "video/mp4"
    assert (await client.get(video_path.replace(".mp4", ".jpg"))).status_code == 404

    async def unlock() -> None:
        async with sf() as session, session.begin():
            post = await session.get(ScheduledPost, reel_id)
            assert post is not None
            post.locked_until = utcnow() - timedelta(seconds=1)

    await unlock()
    await publisher.run_once()
    again = await get_post(sf, reel_id)
    assert again.status == PostStatus.SCHEDULED and again.attempts == 1  # a poll is not a try
    assert routes["container"].call_count == 2  # reel + photo, never created again

    states["c1"] = "FINISHED"
    await unlock()
    await publisher.run_once()
    done = await get_post(sf, reel_id)
    assert done.status == PostStatus.PUBLISHED
    assert json.loads(routes["publish"].calls.last.request.content) == {"creation_id": "c1"}
    assert (await client.get(video_path)).status_code == 404  # window closed


@respx.mock
async def test_reel_that_never_finishes_processing_fails(
    api: httpx.AsyncClient,
    sf: async_sessionmaker[AsyncSession],
    settings: Settings,
    publisher: Publisher,
) -> None:
    await add_account(sf, settings)
    reel_id = int(str((await schedule_reel(api))["id"]))
    routes = mock_publish()
    routes["status"].mock(return_value=httpx.Response(200, json={"status_code": "IN_PROGRESS"}))
    await make_due(sf, reel_id)
    await publisher.run_once()
    async with sf() as session, session.begin():
        post = await session.get(ScheduledPost, reel_id)
        assert post is not None
        post.container_created_at = utcnow() - timedelta(minutes=31)
        post.locked_until = None
    await publisher.run_once()
    failed = await get_post(sf, reel_id)
    assert failed.status == PostStatus.FAILED and "30 minutes" in (failed.error or "")
    assert failed.container_id is None
    assert routes["publish"].call_count == 0
    async with sf() as session:
        assets = (await session.scalars(select(MediaAsset))).all()
    assert all(a.public_until is None for a in assets)


@respx.mock
async def test_unclear_reel_publish_is_never_repeated(
    api: httpx.AsyncClient,
    sf: async_sessionmaker[AsyncSession],
    settings: Settings,
    publisher: Publisher,
) -> None:
    await add_account(sf, settings)
    reel_id = int(str((await schedule_reel(api))["id"]))
    routes = mock_publish(publish=httpx.Response(502, text="bad gateway"))
    await make_due(sf, reel_id)
    await publisher.run_once()
    post = await get_post(sf, reel_id)
    assert post.status == PostStatus.UNCONFIRMED and post.publish_started_at is not None
    await publisher.run_once()
    assert routes["publish"].call_count == 1


async def test_video_files_follow_the_same_retention(
    api: httpx.AsyncClient, sf: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    orphan_id = await upload_video(api)
    reel = await schedule_reel(api)
    media = reel["media"]
    assert isinstance(media, list)
    kept_id = await upload_video(api)  # recent orphan: stays
    stale_part = Path(settings.media_dir) / "cut-off-upload.part"
    stale_part.write_bytes(b"half a video")
    old = utcnow().timestamp() - 2 * 24 * 3600
    os.utime(stale_part, (old, old))
    async with sf() as session, session.begin():
        orphan = await session.get(MediaAsset, orphan_id)
        assert orphan is not None
        orphan.created_at = utcnow() - timedelta(days=2)
        post = await session.get(ScheduledPost, int(str(reel["id"])))
        assert post is not None
        post.status = PostStatus.PUBLISHED
        post.published_at = utcnow() - timedelta(days=8)
        tokens = {a.id: a.public_token for a in (await session.scalars(select(MediaAsset))).all()}
    assert await prune_media(sf, settings) == 3
    assert not media_path(settings, tokens[orphan_id], "video/mp4").exists()
    assert not media_path(settings, tokens[media[0]["id"]], "video/mp4").exists()
    assert media_path(settings, tokens[kept_id], "video/mp4").exists()
    assert not stale_part.exists()
