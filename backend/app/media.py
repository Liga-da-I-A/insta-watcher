"""Uploaded media for scheduled posts: validation and storage on the data volume.

Images arrive as JPEG (the dashboard converts, crops and resizes in the browser). Here they are
checked by reading the JPEG markers, without decoding pixels, and stripped of metadata
segments (EXIF can carry the GPS position of the photo) before they are written.

Videos (Reels) arrive as they are, up to 300 MB, so they are never held in memory. The body is
written to the data volume in chunks while it arrives (never to /tmp, a small tmpfs in the
container), the size cap is enforced mid-stream, and the file is then checked by reading the
MP4/MOV box headers (ftyp, moov/mvhd, trak/tkhd, hdlr), without decoding a frame.
"""

import asyncio
import os
import secrets
import struct
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from app.config import Settings
from app.meta.limits import (
    IMAGE_MAX_BYTES,
    IMAGE_MAX_RATIO,
    IMAGE_MAX_WIDTH,
    IMAGE_MIN_RATIO,
    IMAGE_MIN_WIDTH,
    REEL_MAX_DURATION,
    REEL_MAX_RATIO,
    REEL_MAX_WIDTH,
    REEL_MIN_DURATION,
    REEL_MIN_RATIO,
)

JPEG = "image/jpeg"
MP4 = "video/mp4"
MOV = "video/quicktime"
VIDEO_TYPES = frozenset({MP4, MOV})
_EXTENSIONS = {JPEG: "jpg", MP4: "mp4", MOV: "mov"}
# Start-of-frame markers (baseline, progressive, ...); C4, C8 and CC are not frames.
_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
# APP1 (EXIF, XMP), APP13 (IPTC/Photoshop) and comments: metadata, never needed to show it.
_STRIPPED = {0xE1, 0xED, 0xFE}
# Ratio rounding of the browser crop: 4:5 at odd sizes lands a hair outside the range.
_RATIO_SLACK = 0.01


class MediaError(ValueError):
    """The file is not something Instagram would accept. The message is safe to show."""


@dataclass(frozen=True)
class CheckedImage:
    data: bytes
    width: int
    height: int


def check_jpeg(raw: bytes) -> CheckedImage:
    if len(raw) > IMAGE_MAX_BYTES:
        raise MediaError("image larger than 8 MB")
    if len(raw) < 4 or raw[:2] != b"\xff\xd8":
        raise MediaError("not a JPEG image")
    out = bytearray(b"\xff\xd8")
    width = height = 0
    i = 2
    while i < len(raw):
        if raw[i] != 0xFF:
            raise MediaError("damaged JPEG")
        while i < len(raw) and raw[i] == 0xFF:  # fill bytes
            i += 1
        if i >= len(raw):
            raise MediaError("damaged JPEG")
        marker = raw[i]
        i += 1
        if marker == 0xD9:
            raise MediaError("JPEG without image data")
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:
            out += bytes((0xFF, marker))
            continue
        if i + 2 > len(raw):
            raise MediaError("damaged JPEG")
        length = int.from_bytes(raw[i : i + 2], "big")
        if length < 2 or i + length > len(raw):
            raise MediaError("damaged JPEG")
        segment = raw[i : i + length]
        if marker in _SOF:
            if length < 7:
                raise MediaError("damaged JPEG")
            height = int.from_bytes(segment[3:5], "big")
            width = int.from_bytes(segment[5:7], "big")
        if marker not in _STRIPPED:
            out += bytes((0xFF, marker)) + segment
        i += length
        if marker == 0xDA:  # start of scan: the rest is image data up to the end marker
            if not width or not height:
                raise MediaError("JPEG without a frame header")
            if raw.rstrip(b"\x00")[-2:] != b"\xff\xd9":
                raise MediaError("truncated JPEG")
            out += raw[i:]
            _check_size(width, height)
            return CheckedImage(bytes(out), width, height)
    raise MediaError("JPEG without image data")


def _check_size(width: int, height: int) -> None:
    if width < IMAGE_MIN_WIDTH:
        raise MediaError(f"image narrower than {IMAGE_MIN_WIDTH} px")
    if width > IMAGE_MAX_WIDTH * 4 or height > IMAGE_MAX_WIDTH * 4:
        raise MediaError("image too large in pixels")
    ratio = width / height
    if ratio < IMAGE_MIN_RATIO - _RATIO_SLACK or ratio > IMAGE_MAX_RATIO + _RATIO_SLACK:
        raise MediaError("aspect ratio outside 4:5 to 1.91:1")


def new_token() -> str:
    return secrets.token_urlsafe(32)


def is_video(content_type: str) -> bool:
    return content_type in VIDEO_TYPES


def extension(content_type: str) -> str:
    return _EXTENSIONS[content_type]


def media_path(settings: Settings, token: str, content_type: str = JPEG) -> Path:
    # The token is ours (token_urlsafe): letters, digits, - and _. Never a path from outside.
    return Path(settings.media_dir) / f"{token}.{extension(content_type)}"


def part_path(settings: Settings, token: str) -> Path:
    """Where an upload is written while it arrives. Renamed once it passed the checks."""
    return Path(settings.media_dir) / f"{token}.part"


def write_media(settings: Settings, token: str, data: bytes) -> None:
    path = media_path(settings, token)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = part_path(settings, token)
    tmp.write_bytes(data)
    os.replace(tmp, path)


def delete_media(settings: Settings, token: str, content_type: str = JPEG) -> None:
    media_path(settings, token, content_type).unlink(missing_ok=True)


def prune_partials(settings: Settings, older_than: float) -> int:
    """An upload cut off by a crash leaves its .part file behind. Remove those older than this
    many seconds (a live upload keeps writing, so its file is always recent)."""
    directory = Path(settings.media_dir)
    if not directory.is_dir():
        return 0
    cutoff = time.time() - older_than
    removed = 0
    for path in directory.glob("*.part"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except FileNotFoundError:
            continue
    return removed


def public_media_url(settings: Settings, token: str, content_type: str = JPEG) -> str | None:
    if settings.public_url is None:
        return None
    return f"{settings.public_url}/media/{token}.{extension(content_type)}"


# ---- video -------------------------------------------------------------------------------

# Brands of video files in the ftyp box. Image formats built on the same boxes (HEIC, AVIF)
# carry none of these and are refused.
_VIDEO_BRANDS = frozenset(
    {
        b"isom",
        b"iso2",
        b"iso3",
        b"iso4",
        b"iso5",
        b"iso6",
        b"mp41",
        b"mp42",
        b"avc1",
        b"hvc1",
        b"qt  ",
        b"M4V ",
        b"M4VP",
        b"MSNV",
        b"XAVC",
        b"3gp4",
        b"3gp5",
        b"3gp6",
        b"mmp4",
    }
)
# Enough of the file to read the ftyp box before writing the rest to disk.
SNIFF_BYTES = 64
# Written to disk in pieces of about this size (one thread hop each).
_WRITE_CHUNK = 1024 * 1024
# A broken or hostile file could chain boxes without end; real files have a few dozen.
_MAX_BOXES = 10_000


class MediaTooLarge(MediaError):
    """The body went past the size cap while it arrived."""


@dataclass(frozen=True)
class VideoInfo:
    content_type: str
    width: int  # as shown, after the rotation of the track
    height: int
    duration_ms: int


def sniff_video(head: bytes) -> str:
    """The content type from the first bytes (the ftyp box), or MediaError."""
    if len(head) < 12 or head[4:8] != b"ftyp":
        raise MediaError("not an MP4 or MOV video")
    size = struct.unpack(">I", head[:4])[0]
    major = head[8:12]
    brands = {major}
    end = min(size, len(head))
    for i in range(16, end - 3, 4):
        brands.add(head[i : i + 4])
    if not brands & _VIDEO_BRANDS:
        raise MediaError("not an MP4 or MOV video")
    return MOV if major == b"qt  " else MP4


async def store_stream(chunks: AsyncIterator[bytes], dest: Path, limit: int) -> tuple[int, str]:
    """Write the body to dest as it arrives. Returns (size, content type).

    The container is checked on the first bytes and the size on every chunk: a file that is not
    a video, or that goes past the limit, stops the upload there. On any failure (including the
    client going away) dest is removed."""
    await asyncio.to_thread(dest.parent.mkdir, parents=True, exist_ok=True)
    handle: BinaryIO = await asyncio.to_thread(dest.open, "wb")
    size = 0
    content_type: str | None = None
    pending = bytearray()
    try:
        async for chunk in chunks:
            size += len(chunk)
            if size > limit:
                raise MediaTooLarge("video larger than the limit")
            pending += chunk
            if content_type is None and len(pending) >= SNIFF_BYTES:
                content_type = sniff_video(bytes(pending[:SNIFF_BYTES]))
            if len(pending) >= _WRITE_CHUNK:
                data = bytes(pending)
                pending.clear()
                await asyncio.to_thread(handle.write, data)
        if content_type is None:
            content_type = sniff_video(bytes(pending))
        if pending:
            await asyncio.to_thread(handle.write, bytes(pending))
        await asyncio.to_thread(handle.close)
    except BaseException:
        await asyncio.to_thread(handle.close)
        await asyncio.to_thread(dest.unlink, missing_ok=True)
        raise
    return size, content_type


def _boxes(
    f: BinaryIO, start: int, end: int, budget: list[int]
) -> Iterator[tuple[bytes, int, int]]:
    """(type, payload start, payload end) of each box between start and end."""
    pos = start
    while pos + 8 <= end:
        budget[0] -= 1
        if budget[0] < 0:
            raise MediaError("damaged video")
        f.seek(pos)
        header = f.read(8)
        if len(header) < 8:
            raise MediaError("damaged video")
        size, kind = struct.unpack(">I4s", header)
        header_size = 8
        if size == 1:
            large = f.read(8)
            if len(large) < 8:
                raise MediaError("damaged video")
            size = struct.unpack(">Q", large)[0]
            header_size = 16
        elif size == 0:  # "to the end of the file"
            size = end - pos
        if size < header_size or pos + size > end:
            raise MediaError("damaged video")
        yield kind, pos + header_size, pos + size
        pos += size


def _child(f: BinaryIO, start: int, end: int, kind: bytes, budget: list[int]) -> tuple[int, int]:
    for found, s, e in _boxes(f, start, end, budget):
        if found == kind:
            return s, e
    return -1, -1


def _read(f: BinaryIO, start: int, end: int, at_most: int) -> bytes:
    f.seek(start)
    return f.read(min(end - start, at_most))


def _movie_duration_ms(data: bytes) -> int:
    """From mvhd: version 1 has 64-bit times, version 0 32-bit."""
    if data[:1] == b"\x01":
        if len(data) < 32:
            raise MediaError("damaged video")
        timescale, duration = struct.unpack(">IQ", data[20:32])
    else:
        if len(data) < 20:
            raise MediaError("damaged video")
        timescale, duration = struct.unpack(">II", data[12:20])
    if not timescale or not duration:
        raise MediaError("could not read the video duration")
    return int(duration * 1000 // timescale)


def _track_size(data: bytes) -> tuple[int, int]:
    """Width and height as shown: the tkhd size, swapped when the matrix turns it a quarter
    (phones record portrait video as landscape frames plus a rotation)."""
    matrix_at, size_at = (52, 88) if data[:1] == b"\x01" else (40, 76)
    if len(data) < size_at + 8:
        raise MediaError("damaged video")
    a, b, _u, c, d = struct.unpack(">iiiii", data[matrix_at : matrix_at + 20])
    width, height = struct.unpack(">II", data[size_at : size_at + 8])
    width, height = width >> 16, height >> 16  # 16.16 fixed point
    if a == 0 and d == 0 and b != 0 and c != 0:
        width, height = height, width
    return width, height


def probe_video(path: Path) -> VideoInfo:
    """Read what Instagram checks from the box headers. Blocking: run it in a thread."""
    budget = [_MAX_BOXES]
    with path.open("rb") as f:
        end = os.fstat(f.fileno()).st_size
        content_type = sniff_video(f.read(256))
        moov_start, moov_end = _child(f, 0, end, b"moov", budget)
        if moov_start < 0:
            raise MediaError("video without a movie header (moov box)")
        mvhd_start, mvhd_end = _child(f, moov_start, moov_end, b"mvhd", budget)
        if mvhd_start < 0:
            raise MediaError("video without a movie header (moov box)")
        duration_ms = _movie_duration_ms(_read(f, mvhd_start, mvhd_end, 32))
        for kind, trak_start, trak_end in _boxes(f, moov_start, moov_end, budget):
            if kind != b"trak":
                continue
            mdia_start, mdia_end = _child(f, trak_start, trak_end, b"mdia", budget)
            if mdia_start < 0:
                continue
            hdlr_start, hdlr_end = _child(f, mdia_start, mdia_end, b"hdlr", budget)
            if hdlr_start < 0 or _read(f, hdlr_start, hdlr_end, 12)[8:12] != b"vide":
                continue
            tkhd_start, tkhd_end = _child(f, trak_start, trak_end, b"tkhd", budget)
            if tkhd_start < 0:
                raise MediaError("damaged video")
            width, height = _track_size(_read(f, tkhd_start, tkhd_end, 96))
            return VideoInfo(content_type, width, height, duration_ms)
    raise MediaError("file without a video track")


def check_video(info: VideoInfo) -> None:
    """Instagram's rules for a reel that can be read without decoding."""
    seconds = info.duration_ms / 1000
    if seconds < REEL_MIN_DURATION.total_seconds():
        raise MediaError(f"video shorter than {int(REEL_MIN_DURATION.total_seconds())} seconds")
    if seconds > REEL_MAX_DURATION.total_seconds():
        minutes = int(REEL_MAX_DURATION.total_seconds() // 60)
        raise MediaError(f"video longer than {minutes} minutes")
    if info.width <= 0 or info.height <= 0:
        raise MediaError("could not read the video size")
    if info.width > REEL_MAX_WIDTH:
        raise MediaError(f"video wider than {REEL_MAX_WIDTH} px")
    ratio = info.width / info.height
    if ratio < REEL_MIN_RATIO or ratio > REEL_MAX_RATIO:
        raise MediaError("video aspect ratio outside 0.01:1 to 10:1")
