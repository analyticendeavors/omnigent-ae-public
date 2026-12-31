"""The picture a Social post shares (2026-11-07): fetched by the server, served in chunks.

The extension frame can show only ``data:`` and ``blob:`` images and cannot fetch, so the card
asks ``GET /v1/ae/social/visual/{slot}/{part}`` for the image in base64 pieces that each stay
under the bridge's 32,768-character cap, and builds a ``blob:`` URL from them. The server
fetches only from a short list of sources, never follows a redirect off them, keeps at most
:data:`MAX_BYTES`, and holds the last :data:`CACHE_ENTRIES` pictures for :data:`CACHE_TTL_S`.
"""

from __future__ import annotations

import asyncio
import base64
import io
import os
import re
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image, UnidentifiedImageError

MAX_BYTES = 3 * 1024 * 1024
CHUNK_CHARS = 24_000
"""Base64 characters per part: a multiple of 4, so every part decodes on its own."""
CACHE_ENTRIES = 20
CACHE_TTL_S = 3600
FETCH_TIMEOUT_S = 15.0
MAX_REDIRECTS = 3
MAX_PIXELS = 16_000_000
"""An image from outside is not decoded past this many pixels."""
IMAGE_TYPES = ("image/jpeg", "image/png")
# The hosts a tool's picture may be fetched from: GitHub's social previews always, plus the
# comma-separated hosts in AE_SOCIAL_IMAGE_HOSTS. The owner's own site is no longer in code
# (2026-11-07, card setup): the public install carries none of the owner's names.
IMAGE_HOSTS_ENV = "AE_SOCIAL_IMAGE_HOSTS"
PUBLIC_IMAGE_HOSTS = ("opengraph.githubassets.com",)
YOUTUBE_HOST = "i.ytimg.com"
THUMBNAIL_NAMES = ("maxresdefault.jpg", "hqdefault.jpg")
TALL_NAMES = ("oardefault.jpg", "maxresdefault.jpg")
"""A Short's tall picture (2026-12-29). YouTube serves the 1080 x 1920 ``oardefault`` only for a
Short with no designed cover. A designed cover is there only as the middle of ``maxresdefault``,
between blurred sides. Never ``hqdefault``: it is too small to cut a tall picture from."""
MIN_THUMB_SIDE = 200
"""A Short's source picture under this on its short side is YouTube's grey placeholder."""
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


class VisualError(Exception):
    """A picture that cannot be served; ``status`` is the answer's HTTP status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class Picture:
    type: str
    size: int
    b64: str

    @property
    def parts(self) -> int:
        return max(1, -(-len(self.b64) // CHUNK_CHARS))


def host_allowed(url: str, hosts: tuple[str, ...]) -> bool:
    """Whether *url* is plain https (no userinfo, no port) on one of *hosts*."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname in hosts
        and port is None
        and "@" not in parts.netloc
    )


def tool_image_hosts() -> tuple[str, ...]:
    """The hosts a tool's picture may come from, read from the environment at each call."""
    extra = tuple(
        host.strip().lower()
        for host in (os.environ.get(IMAGE_HOSTS_ENV) or "").split(",")
        if host.strip()
    )
    return PUBLIC_IMAGE_HOSTS + extra


def tool_image_ok(url: str | None) -> bool:
    """A tool's image link is one the server may fetch."""
    return bool(url) and host_allowed(url or "", tool_image_hosts())


def thumbnail_urls(video_id: str, names: tuple[str, ...] = THUMBNAIL_NAMES) -> list[str]:
    """The YouTube thumbnail links to try, best first."""
    if not _VIDEO_ID.fullmatch(video_id):
        return []
    return [f"https://{YOUTUBE_HOST}/vi/{video_id}/{name}" for name in names]


def _tall(picture: Picture) -> Picture | None:
    """*picture* as it is when it is taller than wide, else its middle 9:16 as a JPEG; ``None``
    when it is too small to use.

    :raises VisualError: 502 when it is not a readable JPEG or PNG, or too large to decode.
    """
    try:
        with Image.open(
            io.BytesIO(base64.b64decode(picture.b64)), formats=["JPEG", "PNG"]
        ) as opened:
            width, height = opened.size
            if width * height > MAX_PIXELS:
                raise VisualError(502, f"the image is {width} by {height}; it is too large")
            if min(width, height) < MIN_THUMB_SIDE:
                return None
            opened.load()
            if height > width:
                return picture
            wanted = max(1, round(height * 9 / 16))
            left = (width - wanted) // 2
            out = io.BytesIO()
            opened.crop((left, 0, left + wanted, height)).convert("RGB").save(
                out, "JPEG", quality=92
            )
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise VisualError(502, "the image host sent a file that is not a readable image") from exc
    data = out.getvalue()
    return Picture("image/jpeg", len(data), base64.b64encode(data).decode("ascii"))


# ── the cache ─────────────────────────────────────────────────────────────────────────────────

_cache: OrderedDict[str, tuple[float, Picture]] = OrderedDict()
_transport: httpx.AsyncBaseTransport | None = None


def reset_cache(transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Empty the cache; tests also set the transport the fetch uses (``None`` is the network)."""
    global _transport
    _cache.clear()
    _transport = transport


def _cached(key: str, now: float) -> Picture | None:
    entry = _cache.get(key)
    if entry is None:
        return None
    if now - entry[0] > CACHE_TTL_S:
        del _cache[key]
        return None
    _cache.move_to_end(key)
    return entry[1]


def _remember(key: str, picture: Picture, now: float) -> None:
    _cache[key] = (now, picture)
    _cache.move_to_end(key)
    while len(_cache) > CACHE_ENTRIES:
        _cache.popitem(last=False)


# ── the fetch ─────────────────────────────────────────────────────────────────────────────────


async def _fetch_one(
    client: httpx.AsyncClient,
    url: str,
    hosts: tuple[str, ...],
    *,
    headers: dict[str, str] | None = None,
    missing: tuple[int, ...] = (404,),
    vet: Callable[[str, bool], str | None] | None = None,
) -> Picture | None:
    """*url*'s picture, or ``None`` for a status in *missing*. Redirects are followed only
    within *hosts*. *headers* go to the first request only, never to a redirect's target
    (2026-12-11, issue reader: a token must not travel to another host)."""
    for hop in range(MAX_REDIRECTS + 1):
        if vet is not None:
            # The vet's answer is the address sent, so what was checked is what goes out.
            vetted = vet(url, hop == 0)
            if vetted is None:
                raise VisualError(
                    502, "the image link redirects off the allowed hosts; not fetched"
                )
            url = vetted
        elif not host_allowed(url, hosts):
            raise VisualError(502, "the image link redirects off the allowed hosts; not fetched")
        async with client.stream(
            "GET", url, follow_redirects=False, headers=headers if hop == 0 else None
        ) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                target = response.headers.get("location", "")
                url = urljoin(url, target)
                continue
            if response.status_code in missing:
                return None
            if response.status_code != 200:
                raise VisualError(502, f"the image host answered {response.status_code}")
            kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if kind not in IMAGE_TYPES:
                raise VisualError(
                    502, f"the image host sent {kind or 'no type'}, not a jpeg or png"
                )
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > MAX_BYTES:
                    raise VisualError(502, "the image is larger than 3 MB; not used")
            if not body:
                raise VisualError(502, "the image host sent an empty file")
            return Picture(kind, len(body), base64.b64encode(bytes(body)).decode("ascii"))
    raise VisualError(502, "the image link redirects too many times")


async def fetch(
    key: str,
    urls: list[str],
    hosts: tuple[str, ...],
    *,
    shape: Callable[[Picture], Picture | None] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    now: float | None = None,
) -> Picture:
    """The first of *urls* that exists (a 404 tries the next), cached under *key* as *shape*
    leaves it. One *shape* returns ``None`` for is passed over and not cached."""
    clock = time.monotonic() if now is None else now
    if (hit := _cached(key, clock)) is not None:
        return hit
    if not urls:
        raise VisualError(404, "this post has no image")
    try:
        async with httpx.AsyncClient(
            timeout=FETCH_TIMEOUT_S, transport=transport or _transport
        ) as client:
            for url in urls:
                picture = await _fetch_one(client, url, hosts)
                if picture is not None and shape is not None:
                    picture = await asyncio.to_thread(shape, picture)
                if picture is not None:
                    _remember(key, picture, clock)
                    return picture
    except httpx.HTTPError as exc:
        raise VisualError(
            502, f"could not fetch the image ({type(exc).__name__}); try again"
        ) from exc
    raise VisualError(404, "the image host has no such image")


async def fetch_thumbnail(video_id: str, *, tall: bool) -> Picture:
    """One video's thumbnail: the wide one a post shares, or a Short's tall one, each under its
    own cache key."""
    if not tall:
        return await fetch(f"yt:{video_id}", thumbnail_urls(video_id), (YOUTUBE_HOST,))
    urls = thumbnail_urls(video_id, TALL_NAMES)
    return await fetch(f"yt-tall:{video_id}", urls, (YOUTUBE_HOST,), shape=_tall)


async def fetch_guarded(
    key: str,
    url: str,
    hosts: tuple[str, ...],
    *,
    token: str | None = None,
    token_host: str | None = None,
    vet: Callable[[str, bool], str | None] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    now: float | None = None,
) -> Picture:
    """One *url*'s picture, cached under *key*, asked for without a credential first.

    Only when that answers 403 or 404, and *url*'s host is exactly *token_host*, is it asked
    again with ``Authorization: Bearer <token>``. The header goes to that one request and is
    never carried through a redirect (:func:`_fetch_one`). Added 2026-12-11 for the issue
    reader: a picture dropped into a private repo's issue is served to the token alone.
    """
    clock = time.monotonic() if now is None else now
    if (hit := _cached(key, clock)) is not None:
        return hit
    try:
        async with httpx.AsyncClient(
            timeout=FETCH_TIMEOUT_S, transport=transport or _transport
        ) as client:
            picture = await _fetch_one(client, url, hosts, missing=(403, 404), vet=vet)
            if picture is None and token and token_host and urlsplit(url).hostname == token_host:
                picture = await _fetch_one(
                    client,
                    url,
                    hosts,
                    headers={"Authorization": f"Bearer {token}"},
                    missing=(403, 404),
                    vet=vet,
                )
    except httpx.HTTPError as exc:
        raise VisualError(
            502, f"could not fetch the image ({type(exc).__name__}); try again"
        ) from exc
    if picture is None:
        raise VisualError(404, "the image host has no such image, or it is private")
    _remember(key, picture, clock)
    return picture


def chunk(picture: Picture, part: int) -> dict[str, Any]:
    """Part *part* of *picture*, in the shape the card reads."""
    if part < 0 or part >= picture.parts:
        raise VisualError(
            400, f"part {part} does not exist; this image has {picture.parts} parts (from 0)"
        )
    start = part * CHUNK_CHARS
    return {
        "type": picture.type,
        "size": picture.size,
        "parts": picture.parts,
        "part": part,
        "data": picture.b64[start : start + CHUNK_CHARS],
    }
