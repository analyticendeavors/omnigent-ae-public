"""``POST /v1/ae/watch/host``: what a host-side relay found (2026-11-30).

The public contract a relay is written against. The server never reaches into a host; a
relay posts, with the admin's stored login, the caller check ``/v1/ae/box-health`` uses.

Body, exact keys at every level, at most :data:`MAX_BYTES` bytes::

    {"v": 1, "scan_at": <epoch s>, "git_at": <epoch s or null>,
     "findings": [{"id", "kind", "fp", "fields"}],   # at most 200, unique ids
     "results": [{"order", "ok", "outcome", "why"}]}  # what became of handed orders

``fields`` is a closed set (:data:`FIELDS`), each with a pattern. ``path`` is only ever used
to ask whether a live session works inside it, and is never shown. ``fp`` is
:func:`fingerprint` of the finding's own content, recomputed here; a mismatch refuses the
post. A kind the poster's rules file does not name is dropped. A post replaces the poster's
previous set; it is stored under their own user key in ``/data/ae-watch-host.json``
(``AE_WATCH_HOST_FILE`` overrides; memory only without ``/data``). This module's
:func:`put` is the file's only writer. The answer is ``{"orders": [{"id", "finding", "fp"}]}``.

Orders (the fix card, :mod:`ae_omni_policies.watch_fix`) and the "Leave all" mutes are kept in
``/data/ae-watch-orders.json`` (``AE_WATCH_ORDERS_FILE`` overrides), written only here, under
one lock for the apply route and this one. A post is stored and its orders handed in one step
under that lock. An order is handed in the poster's next answer, never twice, only while the
stored post still holds its finding with the same fingerprint. It is lost
:data:`ORDER_TTL_S` after it was handed without a result, or :data:`ORDER_WAIT_S` after it was
queued without being handed.

Any session holding the owner's login can post here, so everything stored is held to a
pattern, and what the owner reads is the rules file's sentence around those values.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import shlex
import tempfile
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

_logger = logging.getLogger(__name__)

HOST_FILE_ENV = "AE_WATCH_HOST_FILE"
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-watch-host.json"
MAX_BYTES = 256_000
MAX_FINDINGS = 200
MAX_RESULTS = 12
MAX_NAMES = 10
MAX_FILE_BYTES = 4_000_000

ORDERS_FILE_ENV = "AE_WATCH_ORDERS_FILE"
ORDERS_FILE_NAME = "ae-watch-orders.json"
ORDER_TTL_S = 1800.0
ORDER_WAIT_S = 7200.0
#: How long a closed order is kept (a lost one is named in the brief for this long).
ORDER_KEEP_S = 86400.0
MAX_ORDERS = 100

_ID = re.compile(r"[a-z0-9][A-Za-z0-9:._/+-]{0,199}")
_KIND = re.compile(r"[a-z][a-z0-9-]{0,39}")
_FP = re.compile(r"[0-9a-f]{64}")
_SHA = re.compile(r"[0-9a-f]{40}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+-]{0,119}")
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}(/[A-Za-z0-9._-]{1,100})?")
_TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_WORD = re.compile(r"[a-z][a-z0-9_-]{0,39}")
_PATH = re.compile(r"/(home|Users)/[A-Za-z0-9._-]+(/[A-Za-z0-9._ +-]+)+")


def _matches(pattern: re.Pattern[str]) -> Callable[[Any], bool]:
    return lambda v: isinstance(v, str) and pattern.fullmatch(v) is not None


def _number(low: int, high: int) -> Callable[[Any], bool]:
    return lambda v: isinstance(v, int) and not isinstance(v, bool) and low <= v <= high


def _list_of(pattern: re.Pattern[str]) -> Callable[[Any], bool]:
    one = _matches(pattern)
    return lambda v: isinstance(v, list) and 0 < len(v) <= MAX_NAMES and all(map(one, v))


def _path(value: Any) -> bool:
    return (
        _matches(_PATH)(value)
        and len(value) <= 400
        and not any(segment in (".", "..") for segment in value.split("/"))
    )


FIELDS: Mapping[str, Callable[[Any], bool]] = {
    "repo": _matches(_REPO),
    "name": _matches(_NAME),
    "names": _list_of(_NAME),
    "tips": _list_of(_SHA),
    "count": _number(0, 1_000_000),
    "age_h": _number(0, 1_000_000),
    "pr": _number(1, 1_000_000_000),
    "tag": _matches(_TAG),
    "result": _matches(_WORD),
    "path": _path,
}
#: Left out of the fingerprint: it changes every hour while the facts stay the same, so
#: hashing it would re-notify each hour. The fingerprint deduplicates and checks an order
#: against the facts; it does not prove who posted them.
UNHASHED = ("age_h",)


LOST = "lost"


class Refused(ValueError):
    """Why a post is refused."""


def fingerprint(kind: str, fields: Mapping[str, Any]) -> str:
    """sha256 of the kind and the canonical fields (all but :data:`UNHASHED`)."""
    content = {"kind": kind, "fields": {k: v for k, v in fields.items() if k not in UNHASHED}}
    text = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode()).hexdigest()


def _exact(value: Any, what: str, keys: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(keys):
        raise Refused(f"{what} must hold exactly the keys {', '.join(keys)}")
    return value


def _stamp(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and 0 < value < 1e11


def parse(raw: bytes) -> dict[str, Any]:
    """The checked body; raises :class:`Refused`, naming what to fix."""
    if len(raw) > MAX_BYTES:
        raise Refused(f"the body is over {MAX_BYTES} bytes")
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise Refused("the body is not JSON") from exc
    body = _exact(body, "the body", ("v", "scan_at", "git_at", "findings", "results"))
    if body["v"] != 1 or isinstance(body["v"], bool):
        raise Refused("v must be 1")
    if not _stamp(body["scan_at"]) or not (body["git_at"] is None or _stamp(body["git_at"])):
        raise Refused("scan_at is epoch seconds, git_at epoch seconds or null")
    findings, results = body["findings"], body["results"]
    if not isinstance(findings, list) or len(findings) > MAX_FINDINGS:
        raise Refused(f"findings is a list of at most {MAX_FINDINGS}")
    seen: set[str] = set()
    for n, entry in enumerate(findings):
        what = f"findings[{n}]"
        row = _exact(entry, what, ("id", "kind", "fp", "fields"))
        if not (
            _matches(_ID)(row["id"]) and _matches(_KIND)(row["kind"]) and _matches(_FP)(row["fp"])
        ):
            raise Refused(f"{what}: id, kind or fp does not match its pattern")
        if row["id"] in seen:
            raise Refused(f"{what}: the id is listed twice")
        seen.add(row["id"])
        fields = row["fields"]
        if not isinstance(fields, dict):
            raise Refused(f"{what}: fields is an object")
        for name, value in fields.items():
            if name not in FIELDS or not FIELDS[name](value):
                raise Refused(
                    f"{what}: a field is not one of {', '.join(FIELDS)} or does not match"
                )
        if row["fp"] != fingerprint(row["kind"], fields):
            raise Refused(f"{what}: fp is not the fingerprint of its kind and fields")
    if not isinstance(results, list) or len(results) > MAX_RESULTS:
        raise Refused(f"results is a list of at most {MAX_RESULTS}")
    for n, entry in enumerate(results):
        row = _exact(entry, f"results[{n}]", ("order", "ok", "outcome", "why"))
        if not (
            _matches(_ID)(row["order"])
            and isinstance(row["ok"], bool)
            and _matches(_WORD)(row["outcome"])
            # A branch deletion may answer the commit it removed, for the undo.
            and (row["why"] == "" or _matches(_WORD)(row["why"]) or _matches(_SHA)(row["why"]))
        ):
            raise Refused(f"results[{n}] does not match its patterns")
    return body


_lock = threading.RLock()  # store_and_hand holds it across put and hand
_memory: dict[str, dict[str, Any]] = {}


def _path_of(env: str, name: str) -> Path | None:
    raw = (os.environ.get(env) or "").strip()
    if raw:
        return Path(raw)
    return DATA_DIR / name if DATA_DIR.is_dir() else None


def host_path() -> Path | None:
    return _path_of(HOST_FILE_ENV, DATA_FILE_NAME)


def _read_all(path: Path | None) -> dict[str, dict[str, Any]]:
    if path is None:
        return dict(_memory)
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        _logger.warning("watcher: %s is unreadable; the next post replaces it", path)
        return {}
    users = raw.get("users") if isinstance(raw, dict) else None
    return {k: v for k, v in users.items() if isinstance(v, dict)} if users else {}


def read(key: str) -> dict[str, Any] | None:
    """The newest post of the user *key*, or ``None`` when they have never posted."""
    with _lock:
        return _read_all(host_path()).get(key)


def put(key: str, body: Mapping[str, Any], kinds: set[str], now: float) -> int:
    """Replace *key*'s set with the findings of a parsed *body* whose kind is in *kinds*."""
    kept = [f for f in body["findings"] if f["kind"] in kinds]
    entry = {
        "posted_at": now,
        "scan_at": body["scan_at"],
        "git_at": body["git_at"],
        "findings": kept,
    }
    path = host_path()
    with _lock:
        users = _read_all(path)
        users[key] = entry
        if path is None:
            _memory[key] = entry
            return len(kept)
        _write(path, users)
    return len(kept)


def _write(path: Path, users: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".ae-watch-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "users": users}, handle, separators=(",", ":"))
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


_orders_memory: dict[str, dict[str, Any]] = {}


def _orders_read(path: Path | None) -> dict[str, dict[str, Any]]:
    if path is None:
        return json.loads(json.dumps(_orders_memory))
    return _read_all(path)


def _orders_write(path: Path | None, users: dict[str, dict[str, Any]]) -> None:
    if path is None:
        _orders_memory.clear()
        _orders_memory.update(users)
    else:
        _write(path, users)


def _orders_path() -> Path | None:
    return _path_of(ORDERS_FILE_ENV, ORDERS_FILE_NAME)


def _open(row: Mapping[str, Any]) -> bool:
    return row.get("closed") is None


def _stale(order: Mapping[str, Any], now: float) -> bool:
    if order.get("handed") is not None:
        return now - order["handed"] >= ORDER_TTL_S
    return now - order["made"] >= ORDER_WAIT_S


def _end(
    order: dict[str, Any], outcome: str, why: str, now: float, events: list[dict[str, Any]]
) -> None:
    order["closed"], order["outcome"] = now, outcome
    events.append({**order, "why": why})


def _expire(order: dict[str, Any], now: float, events: list[dict[str, Any]]) -> None:
    why = (
        "no result within 30 minutes"
        if order.get("handed") is not None
        else "not handed to the relay within 2 hours"
    )
    _end(order, LOST, why, now, events)


def queue(
    key: str,
    orders: list[dict[str, Any]],
    now: float,
    *,
    full: set[str] | None = None,
    events: list[dict[str, Any]] | None = None,
) -> set[str]:
    """Queue *orders* (``finding``, ``fp`` and what the audit needs) for the user *key*.

    Returns the finding ids queued; one that already has an open order is not queued again.
    No open order is ever dropped to make room: with :data:`MAX_ORDERS` open, a new one is
    refused and its finding id added to *full*. Orders expired here are added to *events*.
    """
    expired = events if events is not None else []
    path = _orders_path()
    queued: set[str] = set()
    with _lock:
        users = _orders_read(path)
        row = users.setdefault(key, {})
        kept = list(row.get("orders") or [])
        for old in kept:
            if _open(old) and _stale(old, now):
                _expire(old, now, expired)
        kept = [o for o in kept if _open(o) or now - o["closed"] < ORDER_KEEP_S]
        waiting = {o["finding"] for o in kept if _open(o)}
        open_count = sum(1 for o in kept if _open(o))
        for order in orders:
            if order["finding"] in waiting:
                continue
            if open_count >= MAX_ORDERS:
                if full is not None:
                    full.add(order["finding"])
                continue
            open_count += 1
            waiting.add(order["finding"])
            queued.add(order["finding"])
            kept.append(
                {**order, "id": secrets.token_hex(12), "made": now, "handed": None, "closed": None}
            )
        row["orders"] = kept
        _orders_write(path, users)
    return queued


def store_and_hand(
    key: str, body: Mapping[str, Any], kinds: set[str], now: float
) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """:func:`put` a parsed *body*, then :func:`hand` against the post that stays stored,
    in one step: another post cannot land between the two."""
    with _lock:
        put(key, body, kinds, now)
        stored = read(key) or {}
        held = {"findings": stored.get("findings") or [], "results": body["results"]}
        return hand(key, held, now)


def hand(
    key: str, body: Mapping[str, Any], now: float
) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """One post of *key*: take its results, expire old orders, hand out the new ones.

    Returns ``(orders for the answer, audit events)``; each event is an order row with its
    ``outcome`` and ``why``. A result counts only for an order handed to this user and still
    open. Raises :class:`OSError` when the file cannot be written; nothing is handed then.
    """
    path = _orders_path()
    answer: list[dict[str, str]] = []
    events: list[dict[str, Any]] = []
    current = {f["id"]: f["fp"] for f in body["findings"]}
    results = {r["order"]: r for r in body["results"]}
    with _lock:
        users = _orders_read(path)
        row = users.get(key)
        if not row or not row.get("orders"):
            return answer, events
        before = json.dumps(row)

        for order in row["orders"]:
            if not _open(order):
                continue
            result = results.get(order["id"])
            if result is not None and order["handed"] is not None:
                if result["ok"] and order.get("branch") and _SHA.fullmatch(result["why"]):
                    repo, name = order["branch"]
                    order["undo"] = shlex.join(["git", "-C", repo, "branch", name, result["why"]])
                _end(order, result["outcome"], result["why"], now, events)
                events[-1]["ok"] = result["ok"]
            elif _stale(order, now):
                _expire(order, now, events)
            elif order["handed"] is None:
                if current.get(order["finding"]) != order["fp"]:
                    _end(order, "changed", "the relay no longer reports it as it was", now, events)
                else:
                    order["handed"] = now
                    answer.append({k: order[k] for k in ("id", "finding", "fp")})
        row["orders"] = [o for o in row["orders"] if _open(o) or now - o["closed"] < ORDER_KEEP_S]
        if json.dumps(row) != before:
            _orders_write(path, users)
    return answer, events


def lost(key: str, now: float) -> int:
    """How many of *key*'s orders of the last day were never confirmed."""
    with _lock:
        row = _orders_read(_orders_path()).get(key) or {}
    return sum(
        1
        for o in row.get("orders") or []
        if now - o["made"] < ORDER_KEEP_S
        and (o.get("outcome") == LOST or (_open(o) and _stale(o, now)))
    )


def mute(key: str, marks: Mapping[str, str], until: float, now: float) -> None:
    """Leave the findings *marks* (``{id: fingerprint}``) out of the brief until *until*."""
    path = _orders_path()
    with _lock:
        users = _orders_read(path)
        row = users.setdefault(key, {})
        kept = {k: v for k, v in (row.get("mutes") or {}).items() if v[1] > now}
        kept.update({finding: [fp, until] for finding, fp in marks.items()})
        row["mutes"] = kept
        _orders_write(path, users)


def muted(key: str, now: float) -> dict[str, str]:
    """``{finding id: fingerprint}`` of *key*'s live mutes."""
    with _lock:
        row = _orders_read(_orders_path()).get(key) or {}
    return {k: v[0] for k, v in (row.get("mutes") or {}).items() if v[1] > now}


def reset() -> None:
    """Forget what is held in memory (tests)."""
    with _lock:
        _memory.clear()
        _orders_memory.clear()
