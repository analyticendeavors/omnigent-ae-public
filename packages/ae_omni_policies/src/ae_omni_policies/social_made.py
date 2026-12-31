"""The pictures made for a Social post: diagrams, generated pictures, screenshots (2026-11-15).

Why: an expert post has no picture and a tool post only the generic site card. The weekly
drafter on the box now makes 4 or 5 candidates per post (branded diagrams, generated pictures,
and a screenshot of the tool's own page when one is clean), ranks them and uploads them through
the relay (``POST /social/visuals``). The card shows them in rank order with the first
preselected, and Reid can pick another or none (``POST /social/visual-choice``).

The pictures are files, not part of the Social state: ``<dir>/<slot>/<sha>.jpg`` and
``<sha>.prev.jpg`` (a small preview for the picker's tiles), next to ``ae-social.json``
(``AE_SOCIAL_VISUALS_DIR`` moves them). The state keeps only the list of candidates, their
order, and the choice. A candidate may also carry an animated GIF (2026-12-01), ``<sha>.gif``,
named for its still's sha; the server reads only its header and never decodes it.
A store with no directory keeps the bytes in memory (tests, and an install with no data
volume). Files of posts that left the state are swept at each upload.

Reid may also upload his own picture for a post (2026-12-04, ``POST /social/upload-picture``):
it arrives in base64 parts under the bridge's cap (:class:`UploadParts`), is checked for a JPEG
or PNG header, re-encoded as a JPEG with its preview (:func:`picture_from_upload`, which also
drops any camera metadata), and stored here like a made picture.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import io
import os
import re
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from ae_omni_policies import social_visual

VISUALS_DIR_ENV = "AE_SOCIAL_VISUALS_DIR"
DIR_NAME = "social-visuals"
MAX_FULL_BYTES = 600 * 1024
"""One 1200 by 627 JPEG; the drafter writes about 150 to 300 KB."""
MAX_PREVIEW_BYTES = 60 * 1024
"""One picker tile, about 360 px wide."""
MAX_CANDIDATES = 5
MAX_GIF_BYTES = 4608 * 1024
"""One animated GIF (4.5 MB)."""
MAX_GIF_B64 = (MAX_GIF_BYTES + 2) // 3 * 4
MAX_GIF_SIDE = 1200
GIF_MAGICS = (b"GIF87a", b"GIF89a")
GIF_TRAILER = 0x3B
SWEEP_GRACE_S = 600
_SHA = re.compile(r"^[0-9a-f]{16}$")
_OWN_FILE = re.compile(r"^([0-9a-f]{16})(?:(?:\.prev)?\.jpg|\.gif)$")
"""The only file names the sweep ever deletes: a shared folder's other files are never touched."""
READ_CACHE_BYTES = 16 * 1024 * 1024
"""Base64 text kept encoded, in bytes: the card asks for one file in many parts (a 600 KB
picture in about 34, a 4.5 MB GIF in about 260). Room for two of the largest GIFs."""
_SLOT = re.compile(r"^[A-Za-z0-9_-]{3,80}$")
JPEG_MAGIC = b"\xff\xd8\xff"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
UPLOAD_PART_CHARS = social_visual.CHUNK_CHARS
"""Base64 characters in every part of an upload but the last (a multiple of 4)."""
UPLOAD_MAX_B64 = (social_visual.MAX_BYTES + 2) // 3 * 4
"""Longer base64 text is refused before it is decoded."""
UPLOAD_MAX_PARTS = -(-UPLOAD_MAX_B64 // UPLOAD_PART_CHARS)
UPLOAD_TTL_S = 600
"""An upload's parts are dropped this long after its first part."""
UPLOAD_PENDING = 4
"""Uploads held at once; a fifth drops the oldest."""
UPLOAD_MAX_SIDE = 1600
UPLOAD_PREVIEW_SIDE = 360
REF_MAX_SIDE = 1568
"""A pasted picture's longest side: more than the drafter's model reads is scaled down anyway."""
UPLOAD_MAX_PIXELS = social_visual.MAX_PIXELS
"""A header claiming more pixels is refused before anything is decoded (a 16 MP picture
decodes to about 64 MB as RGBA)."""
UPLOAD_TOKEN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
"""The card's random id for one upload, sent with every part of it."""
_WIDE_GREY = ("I;16", "I;16B", "I;16L", "I;16N", "I")
_ALPHA = ("RGBA", "LA", "PA", "La", "RGBa")


class MadeError(Exception):
    """A picture that cannot be stored or served; ``status`` is the answer's HTTP status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def decode_jpeg(b64: str, *, limit: int, what: str) -> bytes:
    """The JPEG bytes in *b64*, checked for type and size.

    :raises MadeError: 400 when it is not base64, not a JPEG, or larger than *limit*.
    """
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise MadeError(400, f"{what} is not valid base64") from exc
    if len(data) > limit:
        raise MadeError(400, f"{what} is {len(data)} bytes; the limit is {limit}")
    if not data.startswith(JPEG_MAGIC):
        raise MadeError(400, f"{what} is not a JPEG; the drafter writes JPEG files")
    return data


def decode_gif(b64: str, *, what: str = "the GIF") -> bytes:
    """The GIF bytes in *b64*: magic, trailer, size, and the header's width and height.

    Nothing past those is read: the frames are outside input and are never decoded here.

    :raises MadeError: 400 when one of those checks fails.
    """
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise MadeError(400, f"{what} is not valid base64") from exc
    if len(data) > MAX_GIF_BYTES:
        raise MadeError(400, f"{what} is {len(data)} bytes; the limit is {MAX_GIF_BYTES}")
    if len(data) < 14 or not data.startswith(GIF_MAGICS):
        raise MadeError(400, f"{what} is not a GIF; the drafter writes GIF87a or GIF89a files")
    if data[-1] != GIF_TRAILER:
        raise MadeError(400, f"{what} does not end with the GIF trailer; it may be cut short")
    width = int.from_bytes(data[6:8], "little")
    height = int.from_bytes(data[8:10], "little")
    if not (0 < width <= MAX_GIF_SIDE and 0 < height <= MAX_GIF_SIDE):
        raise MadeError(
            400, f"{what} is {width} by {height}; each side must be 1 to {MAX_GIF_SIDE}"
        )
    return data


def picture_from_upload(b64: str) -> tuple[bytes, bytes]:
    """The stored JPEG and its preview from an uploaded picture's whole base64 text.

    The header must say JPEG or PNG (the name is never trusted) and the bytes stay within
    ``social_visual.MAX_BYTES``. The picture is re-encoded: a PNG becomes a JPEG on white, a
    large one is scaled to :data:`UPLOAD_MAX_SIDE`, and metadata such as a location is dropped.

    :raises MadeError: 400 when it is not base64, too large, not a JPEG or PNG, or unreadable.
    """
    flat = _flat_from_upload(b64)
    flat.thumbnail((UPLOAD_MAX_SIDE, UPLOAD_MAX_SIDE))
    full = _jpeg_within(flat, MAX_FULL_BYTES)
    small = flat.copy()
    small.thumbnail((UPLOAD_PREVIEW_SIDE, UPLOAD_PREVIEW_SIDE))
    return full, _jpeg_within(small, MAX_PREVIEW_BYTES)


def ref_from_upload(b64: str) -> bytes:
    """The stored JPEG of a picture pasted into an idea (:mod:`.social_refs`), under the same
    checks as :func:`picture_from_upload`, at most :data:`REF_MAX_SIDE` on its longest side.

    :raises MadeError: as :func:`picture_from_upload`.
    """
    flat = _flat_from_upload(b64)
    flat.thumbnail((REF_MAX_SIDE, REF_MAX_SIDE))
    return _jpeg_within(flat, MAX_FULL_BYTES)


def _flat_from_upload(b64: str) -> Image.Image:
    """The checked and decoded picture, upright, RGB on white, with no metadata."""
    if len(b64) > UPLOAD_MAX_B64:
        raise MadeError(400, f"the picture is over the limit of {social_visual.MAX_BYTES} bytes")
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise MadeError(400, "the picture is not valid base64; choose it again") from exc
    if len(data) > social_visual.MAX_BYTES:
        raise MadeError(
            400, f"the picture is {len(data)} bytes; the limit is {social_visual.MAX_BYTES}"
        )
    if data.startswith(JPEG_MAGIC):
        expected = "JPEG"
    elif data.startswith(PNG_MAGIC):
        expected = "PNG"
    else:
        raise MadeError(400, "the picture is not a JPEG or PNG; save it as one and try again")
    try:
        with Image.open(io.BytesIO(data), formats=[expected]) as opened:
            width, height = opened.size
            if width * height > UPLOAD_MAX_PIXELS:
                raise MadeError(400, f"the picture is {width} by {height}; it is too large")
            opened.load()
            return _flatten(ImageOps.exif_transpose(opened))
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise MadeError(400, f"the picture could not be read as a {expected}") from exc


def _flatten(picture: Image.Image) -> Image.Image:
    """*picture* as RGB on white: alpha kept as coverage, 16-bit grey scaled, not clipped."""
    if picture.mode in _WIDE_GREY:
        wide = picture.convert("I")
        top = wide.getextrema()[1]
        scale = 255 / 65535 if isinstance(top, int) and top > 255 else 1
        picture = wide.point(lambda v: v * scale).convert("L")
    has_alpha = picture.mode in _ALPHA or (picture.mode == "P" and "transparency" in picture.info)
    flat = Image.new("RGB", picture.size, (255, 255, 255))
    if has_alpha:
        rgba = picture.convert("RGBA")
        flat.paste(rgba, mask=rgba.getchannel("A"))
    else:
        flat.paste(picture.convert("RGB"))
    return flat


def _jpeg_within(picture: Image.Image, limit: int) -> bytes:
    """*picture* as a JPEG of at most *limit* bytes, lowering the quality, then the size."""
    while True:
        for quality in (85, 75, 65, 55):
            out = io.BytesIO()
            picture.save(out, "JPEG", quality=quality, optimize=True)
            if out.tell() <= limit:
                return out.getvalue()
        picture = picture.resize((max(1, picture.width * 3 // 4), max(1, picture.height * 3 // 4)))


class UploadParts:
    """An upload's base64 parts in memory, per slot, until the last arrives (:meth:`add`).

    Every part carries the card's *token* for that upload. Parts come in order from 0; part 0
    with a new token starts a new upload in place of the held one, and a later part with
    another token is refused without touching the held upload, so two uploads to one post
    never splice. A gap, a part out of order or a change in the part count drops the upload,
    and the card starts again. The parts stay held after the last one arrives, so the last
    part may be sent again if storing failed, until :meth:`done` frees them on success or
    :data:`UPLOAD_TTL_S` after part 0, checked on every call.
    """

    def __init__(self) -> None:
        self._held: OrderedDict[str, tuple[float, int, str, list[str]]] = OrderedDict()
        self._lock = threading.Lock()

    def add(
        self,
        slot_id: str,
        token: str,
        part: int,
        parts: int,
        data: str,
        *,
        now: float | None = None,
    ) -> str | None:
        """Hold one part; the whole base64 text once *part* is the last, else ``None``.

        :raises MadeError: 400 for a part of the wrong length or a bad token; 409 for a part
            out of order, a missing part, another upload's part, or an upload that expired.
        """
        clock = time.monotonic() if now is None else now
        last = part == parts - 1
        if not UPLOAD_TOKEN.match(token):
            raise MadeError(400, "the upload token must be 8 to 64 letters, digits, - or _")
        with self._lock:
            for key in [k for k, h in self._held.items() if clock - h[0] > UPLOAD_TTL_S]:
                del self._held[key]
            held = self._held.get(slot_id)
            if held is not None and held[2] != token and part != 0:
                raise MadeError(409, "another upload to this post started; send the picture again")
            if (not last and len(data) != UPLOAD_PART_CHARS) or len(data) % 4 or not data:
                self._held.pop(slot_id, None)
                raise MadeError(
                    400,
                    f"part {part} must be {UPLOAD_PART_CHARS} base64 characters (the last fewer)",
                )
            if part == 0:
                self._held.pop(slot_id, None)
                while len(self._held) >= UPLOAD_PENDING:
                    self._held.popitem(last=False)
                held = self._held[slot_id] = (clock, parts, token, [])
            if held is None:
                raise MadeError(
                    409,
                    f"part {part} came before part 0, or the upload took over "
                    f"{UPLOAD_TTL_S // 60} minutes; send the picture again",
                )
            _, count, _, got = held
            if last and count == parts and len(got) == count:
                got[-1] = data  # the last part again: storing it failed the first time
                return "".join(got)
            if count != parts or part != len(got):
                del self._held[slot_id]
                raise MadeError(
                    409, f"part {part} is out of order or a part is missing; send it again"
                )
            got.append(data)
            return "".join(got) if last else None

    def done(self, slot_id: str, token: str) -> None:
        """Free a stored upload's parts (another upload's are left alone)."""
        with self._lock:
            held = self._held.get(slot_id)
            if held is not None and held[2] == token:
                del self._held[slot_id]

    def drop(self, slot_id: str) -> None:
        with self._lock:
            self._held.pop(slot_id, None)

    def held(self, *, now: float | None = None) -> list[str]:
        """The posts with parts held (for tests and the sweep)."""
        clock = time.monotonic() if now is None else now
        with self._lock:
            return [k for k, h in self._held.items() if clock - h[0] <= UPLOAD_TTL_S]


_parts = UploadParts()


def upload_parts() -> UploadParts:
    """The process-wide upload buffer."""
    return _parts


def sha_of(data: bytes) -> str:
    """The picture's identity: the first 16 hex characters of its SHA-256."""
    return hashlib.sha256(data).hexdigest()[:16]


class MadeStore:
    """Made pictures on disk (or in memory when *root* is None), keyed by slot and sha."""

    def __init__(self, root: Path | None) -> None:
        self._root = root
        self._memory: dict[tuple[str, str], tuple[bytes, float]] = {}
        self._cache: OrderedDict[tuple[str, str], social_visual.Picture] = OrderedDict()
        self._cached_bytes = 0
        self._lock = threading.Lock()

    def _path(self, slot_id: str, name: str) -> Path:
        assert self._root is not None
        if not _SLOT.match(slot_id):
            raise MadeError(400, f"{slot_id!r} is not a slot id")
        return self._root / slot_id / name

    def put(self, slot_id: str, full: bytes, preview: bytes) -> str:
        """Store one candidate's two files; its sha (the same bytes give the same sha)."""
        sha = sha_of(full)
        with self._lock:
            self._write(slot_id, ((f"{sha}.jpg", full), (f"{sha}.prev.jpg", preview)))
        return sha

    def put_gif(self, slot_id: str, sha: str, data: bytes) -> None:
        """Store the animated GIF of the stored still *sha*."""
        if not _SHA.match(sha):
            raise MadeError(400, f"{sha!r} is not a picture id")
        with self._lock:
            self._write(slot_id, ((f"{sha}.gif", data),))
            self._forget((slot_id, f"{sha}.gif"))

    def drop_gif(self, slot_id: str, sha: str) -> None:
        """Delete the GIF of *sha*, if one is stored (a re-uploaded still has no motion)."""
        if not _SHA.match(sha):
            raise MadeError(400, f"{sha!r} is not a picture id")
        with self._lock:
            self._forget((slot_id, f"{sha}.gif"))
            if self._root is None:
                self._memory.pop((slot_id, f"{sha}.gif"), None)
                return
            with contextlib.suppress(OSError):
                self._path(slot_id, f"{sha}.gif").unlink()

    def _write(self, slot_id: str, files: tuple[tuple[str, bytes], ...]) -> None:
        """Save *files* in the slot's folder, each in one step. The caller holds the lock."""
        if self._root is None:
            stamp = time.time()
            for name, data in files:
                self._memory[(slot_id, name)] = (data, stamp)
            return
        for name, data in files:
            path = self._path(slot_id, name)
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix=".made-", dir=str(path.parent))
            except OSError as exc:
                raise MadeError(500, f"could not save the picture: {exc}") from exc
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                os.replace(tmp, path)
            except OSError as exc:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
                raise MadeError(500, f"could not save the picture: {exc}") from exc

    def _forget(self, key: tuple[str, str]) -> None:
        if (old := self._cache.pop(key, None)) is not None:
            self._cached_bytes -= len(old.b64)

    def _remember(self, key: tuple[str, str], picture: social_visual.Picture) -> None:
        self._forget(key)
        self._cache[key] = picture
        self._cached_bytes += len(picture.b64)
        while self._cached_bytes > READ_CACHE_BYTES and self._cache:
            _, old = self._cache.popitem(last=False)
            self._cached_bytes -= len(old.b64)

    def read(
        self, slot_id: str, sha: str, *, preview: bool = False, motion: bool = False
    ) -> social_visual.Picture:
        """One stored picture, its preview, or its GIF (*motion*), as the visual route chunks it.

        :raises MadeError: 404 when it is not stored (swept, or never uploaded).
        """
        if not _SHA.match(sha):
            raise MadeError(400, f"{sha!r} is not a picture id")
        if motion:
            name, kind = f"{sha}.gif", "image/gif"
        else:
            name, kind = f"{sha}.prev.jpg" if preview else f"{sha}.jpg", "image/jpeg"
        with self._lock:
            if (hit := self._cache.get((slot_id, name))) is not None:
                self._cache.move_to_end((slot_id, name))
                return hit
            if self._root is None:
                entry = self._memory.get((slot_id, name))
                data = entry[0] if entry is not None else None
            else:
                try:
                    data = self._path(slot_id, name).read_bytes()
                except FileNotFoundError:
                    data = None
                except OSError as exc:
                    raise MadeError(500, f"could not read the picture: {exc}") from exc
            if data is None:
                raise MadeError(404, "that picture is gone; the drafter makes new ones next run")
            picture = social_visual.Picture(
                kind, len(data), base64.b64encode(data).decode("ascii")
            )
            self._remember((slot_id, name), picture)
            return picture

    def drop_post(self, slot_id: str) -> None:
        """Delete a deleted post's pictures at once, no grace; other files stay. A file that
        will not go is left to :meth:`keep_only`."""
        with self._lock:
            for key in [k for k in self._cache if k[0] == slot_id]:
                self._forget(key)
            if self._root is None:
                for key in [k for k in self._memory if k[0] == slot_id]:
                    del self._memory[key]
                return
            folder = self._root / slot_id
            if not _SLOT.match(slot_id) or folder.is_symlink() or not folder.is_dir():
                return
            with contextlib.suppress(OSError):
                for file in folder.iterdir():
                    if _OWN_FILE.match(file.name) and file.is_file() and not file.is_symlink():
                        file.unlink()
                folder.rmdir()  # only when empty

    def keep_only(
        self, slot_ids: set[str], shas: dict[str, set[str]], *, now: float | None = None
    ) -> None:
        """Delete every slot folder not in *slot_ids*, and files whose sha is not kept.

        Files written in the last :data:`SWEEP_GRACE_S` stay: another upload may have saved
        them and not yet recorded them in the state."""
        clock = time.time() if now is None else now

        def stale(slot_id: str, name: str, written: float) -> bool:
            if clock - written < SWEEP_GRACE_S:
                return False
            kept = shas.get(slot_id, set()) if slot_id in slot_ids else set()
            return name.split(".")[0] not in kept

        with self._lock:
            self._cache.clear()
            self._cached_bytes = 0
            if self._root is None:
                for key in [k for k, (_, at) in self._memory.items() if stale(k[0], k[1], at)]:
                    del self._memory[key]
                return
            if not self._root.is_dir():
                return
            for folder in self._root.iterdir():
                if not folder.is_dir() or folder.is_symlink() or not _SLOT.match(folder.name):
                    continue
                for file in folder.iterdir():
                    if not _OWN_FILE.match(file.name) or not file.is_file() or file.is_symlink():
                        continue  # never ours: left alone
                    try:
                        written = file.stat().st_mtime
                    except OSError:
                        continue
                    if stale(folder.name, file.name, written):
                        with contextlib.suppress(OSError):
                            file.unlink()
                with contextlib.suppress(OSError):
                    folder.rmdir()  # only when empty


def default_root(state_file: Path | None) -> Path | None:
    """``AE_SOCIAL_VISUALS_DIR``, else ``social-visuals`` next to the state file, else memory."""
    raw = (os.environ.get(VISUALS_DIR_ENV) or "").strip()
    if raw:
        return Path(raw)
    if state_file is None:
        return None
    return state_file.parent / DIR_NAME


_store: MadeStore | None = None
_store_lock = threading.Lock()


def store(state_file: Path | None) -> MadeStore:
    """The process-wide store, rooted beside *state_file* on first use."""
    global _store
    with _store_lock:
        if _store is None:
            _store = MadeStore(default_root(state_file))
        return _store


def reset_store(replacement: MadeStore | None = None) -> None:
    """Drop the process-wide store and any held upload parts (tests change the environment
    between cases)."""
    global _store, _parts
    with _store_lock:
        _store = replacement
        _parts = UploadParts()
