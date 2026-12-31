"""The deploy request: the owner's "deploy now", handed from the server to the box's script.

Added 2026-11-27. ``deploy/auto-update.sh`` waits for quiet before it restarts anything, up to
the wrap-up call's limit. The owner can cut that wait short from the master chat, but only
through a pick the server recorded itself (:mod:`ae_omni_policies.owner_confirm`); the route
that checks the pick then writes the request here. The script asks for it in two places only
(see ``deploy/README.md``): ``peek`` where a failure backoff would end the pass, and ``take``
where the pass is about to defer for sessions mid-turn.

Two files on the server's ``/data`` volume, one writer each, every write a temp file plus an
atomic rename, so neither side ever reads a half-written file:

- the request file ``ae-deploy-request.json``, written only by the server (:func:`write`):
  ``{"version": 1, "id", "tag", "at": <epoch s>, "by": "<user>", "host": "restart"|"stays"}``
  (``host`` added 2026-12-04: the rule the owner's pop-up applied; a file without it reads as
  ``restart``, any other value makes the file unusable);
- the taken file ``ae-deploy-taken.json``, written only by the CLI (:func:`take`):
  ``{"version": 1, "id": "<id of the last request it answered>"}``.

A request is *pending* until it is older than :data:`MAX_AGE_S` or its id is the taken one.
Where they live: :data:`REQUEST_FILE_ENV` and :data:`TAKEN_FILE_ENV` when set; else
``/data`` when it is a directory; else nowhere (the request is kept in memory, so a dev server
or a test never writes to ``/``), the way :mod:`ae_omni_policies.deploy_hold` chooses.

The CLI prints exactly one word and always exits 0, so a broken file or a server that is
half-up can never end the script's pass:

- ``peek [<epoch>]``: ``pending`` or ``none``; changes nothing. With an epoch (the time of the
  failure the script is backing off from) only a request written after it counts, so one
  request lifts one backoff. A missing or non-numeric argument counts every pending request.
- ``take <tag> [restart|stays]``: ``deploy`` when a pending request names exactly that tag (and
  records it as taken); ``stale`` when a pending request names another tag (recorded as taken,
  so it is dropped); ``narrower`` when the request was approved as ``stays`` (only the server
  restarts, so the pop-up named only turns waiting on an approval) and the pass says
  ``restart`` (recorded as taken and dropped: the host restart would cut turns the owner was
  not shown); ``none`` otherwise. No second word counts as ``restart``. The tag is checked
  against the shape of a release tag before any use.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REQUEST_FILE_ENV = "AE_DEPLOY_REQUEST_FILE"
TAKEN_FILE_ENV = "AE_DEPLOY_TAKEN_FILE"
DATA_DIR = Path("/data")
REQUEST_FILE_NAME = "ae-deploy-request.json"
TAKEN_FILE_NAME = "ae-deploy-taken.json"
#: Seconds a request stays good. The script passes every minute, so this is a wide margin.
MAX_AGE_S = 15 * 60
#: A release tag as ``release.py`` reads it (``ae-v0.18.0.371``), with a length cap.
_TAG = re.compile(r"^ae-v\d+(?:\.\d+)+$")
_MAX_TAG_LEN = 40
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MAX_EPOCH_S = 10**11
#: The host rules a request can carry (``restart`` names every turn; ``stays`` only approvals).
RESTART, STAYS = "restart", "stays"
_RULES = (RESTART, STAYS)
#: A request or taken file is a few hundred bytes; a larger one is refused unread (it reads as
#: ``none``, as a broken file does), so a planted huge file cannot slow the server or the CLI.
MAX_FILE_BYTES = 4096
#: The release the server runs (``release.RUNNING_ENV``, repeated so the CLI stays light).
RUNNING_ENV = "OMNIGENT_IMAGE_TAG"


def valid_tag(tag: object) -> bool:
    """Whether *tag* has the shape of a release tag (and so is safe to compare and print)."""
    return isinstance(tag, str) and len(tag) <= _MAX_TAG_LEN and _TAG.fullmatch(tag) is not None


@dataclass(frozen=True)
class Request:
    """A deploy request as stored."""

    id: str
    tag: str
    at: int
    by: str
    host: str = RESTART


class RequestSaveError(OSError):
    """The request could not be written; nothing was changed."""


def _parse_request(raw: object) -> Request:
    """A stored request, checked; raises ValueError with the reason when it is not one."""
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ValueError("not a deploy request file")
    rid, tag, at, by = raw.get("id"), raw.get("tag"), raw.get("at"), raw.get("by")
    if not isinstance(rid, str) or not _ID.fullmatch(rid):
        raise ValueError("the request id is not an id")
    if not valid_tag(tag):
        raise ValueError("the request tag is not a release tag")
    if not isinstance(at, int) or isinstance(at, bool) or not 0 < at < _MAX_EPOCH_S:
        raise ValueError("the request time is not epoch seconds")
    if not isinstance(by, str) or not by.strip():
        raise ValueError("the request has no requester")
    host = raw.get("host", RESTART)
    if host not in _RULES:
        raise ValueError("the request's host rule is neither restart nor stays")
    assert isinstance(tag, str)
    return Request(id=rid, tag=tag, at=at, by=by, host=host)


def _read_json(path: Path) -> object:
    """The JSON in *path*; raises ValueError for a missing, empty, broken or unreadable file."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise ValueError(f"{path} is larger than {MAX_FILE_BYTES} bytes")
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"could not read {path}") from exc
    try:
        return json.loads(text)
    except ValueError as exc:
        raise ValueError(f"{path} is not valid JSON") from exc


def _write_json(path: Path, body: dict[str, Any], prefix: str) -> None:
    tmp: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=prefix, dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(body, handle, separators=(",", ":"))
        os.replace(tmp, path)
    except OSError as exc:
        if tmp is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
        raise RequestSaveError(
            f"could not write {path} ({exc}); check that the folder is writable and has "
            "space, then ask again."
        ) from exc


class DeployRequestStore:
    """The request file (server writes) and the taken file (the CLI writes)."""

    def __init__(self, request_path: Path | None = None, taken_path: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._request_path = request_path
        self._taken_path = taken_path
        self._memory: Request | None = None
        self._memory_taken: str | None = None

    def read(self) -> Request | None:
        """The stored request (pending or not), or ``None`` for none or an unusable file."""
        with self._lock:
            if self._request_path is None:
                return self._memory
            try:
                return _parse_request(_read_json(self._request_path))
            except ValueError:
                return None

    def taken(self) -> str | None:
        """The id of the last request the CLI answered, or ``None``."""
        with self._lock:
            if self._taken_path is None:
                return self._memory_taken
            try:
                raw = _read_json(self._taken_path)
            except ValueError:
                return None
            rid = raw.get("id") if isinstance(raw, dict) and raw.get("version") == 1 else None
            return rid if isinstance(rid, str) and _ID.fullmatch(rid) else None

    def state(self, *, now: int | None = None) -> tuple[str, Request | None]:
        """``(state, request)``: ``none``, ``pending``, ``taken``, ``expired`` or ``served``.

        ``served`` is a request that names the release the server is running: that deploy
        happened (an idle pass deploys without asking), so it is not waiting any more.
        """
        request = self.read()
        if request is None:
            return "none", None
        if self.taken() == request.id:
            return "taken", request
        at = int(time.time()) if now is None else now
        if at - request.at >= MAX_AGE_S or request.at - at > 60:
            return "expired", request
        if request.tag == (os.environ.get(RUNNING_ENV) or "").strip():
            return "served", request
        return "pending", request

    def write(
        self, tag: str, user: str, *, now: int | None = None, host: str = RESTART
    ) -> Request:
        """Record a request for *tag* (the server's only write).

        :param host: The rule the owner's pop-up applied: ``restart`` (every turn named) or
            ``stays`` (only the server restarts; only turns waiting on an approval named).
        :raises ValueError: *tag* is not a release tag, or *host* is not a rule.
        :raises RequestSaveError: The file could not be written.
        """
        if not valid_tag(tag):
            raise ValueError(f"{tag!r} is not a release tag")
        if host not in _RULES:
            raise ValueError(f"{host!r} is neither restart nor stays")
        request = Request(
            id=secrets.token_urlsafe(12),
            tag=tag,
            at=int(time.time()) if now is None else now,
            by=user.strip() or "local",
            host=host,
        )
        with self._lock:
            if self._request_path is None:
                self._memory = request
            else:
                _write_json(
                    self._request_path,
                    {
                        "version": 1,
                        "id": request.id,
                        "tag": request.tag,
                        "at": request.at,
                        "by": request.by,
                        "host": request.host,
                    },
                    ".ae-deploy-request-",
                )
        return request

    def take(self, tag: str, *, now: int | None = None, host: str = RESTART) -> str:
        """The CLI's answer for *tag* on a pass whose host verdict is *host*: ``deploy``,
        ``stale``, ``narrower`` or ``none`` (never raises)."""
        if not valid_tag(tag) or host not in _RULES:
            return "none"
        with self._lock:
            state, request = self.state(now=now)
            if state != "pending" or request is None:
                return "none"
            try:
                self._mark_taken(request.id)
            except OSError:
                return "none"  # not recorded, so not acted on: the next pass asks again
            if request.tag != tag:
                return "stale"
            return "narrower" if request.host == STAYS and host == RESTART else "deploy"

    def _mark_taken(self, request_id: str) -> None:
        if self._taken_path is None:
            self._memory_taken = request_id
        else:
            _write_json(self._taken_path, {"version": 1, "id": request_id}, ".ae-deploy-taken-")


def _path_from(env: str, name: str) -> Path | None:
    raw = (os.environ.get(env) or "").strip()
    if raw:
        return Path(raw)
    return DATA_DIR / name if DATA_DIR.is_dir() else None


_store: DeployRequestStore | None = None
_store_lock = threading.Lock()


def store() -> DeployRequestStore:
    """The process-wide store, built on first use from the environment or ``/data``."""
    global _store
    with _store_lock:
        if _store is None:
            _store = DeployRequestStore(
                _path_from(REQUEST_FILE_ENV, REQUEST_FILE_NAME),
                _path_from(TAKEN_FILE_ENV, TAKEN_FILE_NAME),
            )
        return _store


def reset_store(replacement: DeployRequestStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement


def main(argv: list[str] | None = None, *, now: int | None = None) -> int:
    """The CLI ``deploy/auto-update.sh`` calls: one word on stdout, always exit 0.

    ``peek [<epoch>]`` prints ``pending`` or ``none``. ``take <tag> [restart|stays]`` prints
    ``deploy``, ``stale``, ``narrower`` or ``none`` and records the request as taken for all
    but ``none``. Anything else, a broken file or an unreadable folder prints ``none``.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    answer = "none"
    try:
        if args and args[0] == "peek" and len(args) <= 2:
            state, request = store().state(now=now)
            since = (
                int(args[1]) if len(args) == 2 and args[1].isascii() and args[1].isdigit() else 0
            )
            answer = "pending" if state == "pending" and request and request.at > since else "none"
        elif len(args) in (2, 3) and args[0] == "take":
            answer = store().take(args[1], now=now, host=args[2] if len(args) == 3 else RESTART)
    except Exception:  # noqa: BLE001 (the script must always get one word; a bug reads as none)
        answer = "none"
    print(answer)
    return 0


__all__ = [
    "MAX_AGE_S",
    "MAX_FILE_BYTES",
    "REQUEST_FILE_ENV",
    "RESTART",
    "STAYS",
    "TAKEN_FILE_ENV",
    "DeployRequestStore",
    "Request",
    "RequestSaveError",
    "main",
    "reset_store",
    "store",
    "valid_tag",
]


if __name__ == "__main__":
    sys.exit(main())
