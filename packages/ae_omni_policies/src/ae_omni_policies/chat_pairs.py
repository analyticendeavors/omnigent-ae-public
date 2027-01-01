"""Which chat was opened as a child of which, and the free notes between the two (2026-12-24).

A chat and the chat that opened it as a child may message each other with ``post_message``
without the owner pressing Send, up to :data:`HOUR_CAP` and :data:`DAY_CAP` notes. The record
here is written only by the server's own create; no label ever grants it. ``ae.opened_by``,
which any agent can write, only narrows: cleared or changed, the pair is over.

Since 2027-01-01 the owner can also allow two other chats, from the Send card (its third
button, :data:`SEND_ALWAYS`). Only his own press does that: the server builds the card and
keeps an **ask**, and an elicitation observer writes the allowed row only when the resolve came
from his own browser or desktop app (:mod:`ae_omni_policies.browser_click`), the waiting pop-up
names our MCP server (Claude's hook or Codex; a claude-sdk pop-up names none) and the resolve
says the card on the screen held that pop-up's words (:data:`SHOWN_META`). No request turns a
pair on. It ends when he presses Stop (which also stops a child pair's free notes and ends the
cards still open for the two) or when either chat is archived.

State: ``{"pairs": {child_id: {"opener": id, "at": t, "stopped"?: true}},
"sent": {"id|id": [t, ...]}, "allowed": {"id|id": {"a", "b", "by", "at"}},
"asks": {ask: {"caller", "target", "user", "message_hash", "schema_hash", "at",
"on"? | "why"?}}}``. The count of a pair is every ``sent`` entry whose two chats, each at its
newest successor, are that pair, so a child record and an allowed row share one count (an older
file keys ``sent`` by the child id). An ask with ``on`` or ``why`` has been answered.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import time
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI

from ae_omni_policies import preset_runs

try:  # Patch 0216; absent on an unpatched upstream.
    from omnigent.server.elicitation_observers import (
        register_elicitation_observer,
        unregister_elicitation_observer,
    )
except ImportError:  # pragma: no cover - exercised only on an unpatched upstream
    register_elicitation_observer = None  # type: ignore[assignment]
    unregister_elicitation_observer = None  # type: ignore[assignment]

_logger = logging.getLogger(__name__)

STATE_FILE_ENV = "AE_CHAT_PAIRS_FILE"
STATE_FILE_NAME = "ae-chat-pairs.json"
#: Free notes per pair, both directions together. Measured 2026-12-24: the busiest hour so far
#: held 4 notes in one pair and 11 messages between a lead and its helper. The caps stop two
#: chats answering each other without end.
HOUR_CAP = 8
DAY_CAP = 30
HOUR_S = 3600
DAY_S = 86400
#: Pairs kept (child records, and allowed pairs); the oldest is dropped past this.
PAIRS_CAP = 2000
#: The Send card's three values, in this order. The web app matches the third one exactly
#: (``AE_PAIR_ALLOW_VALUE``).
SEND_IT = "Send it"
DO_NOT_SEND = "Do not send"
SEND_ALWAYS = "Send it, and always allow these two"
#: A note asked about on the Send card may be this long at most.
NOTE_MAX_CHARS = 2000
#: How long an ask lives. A pop-up waits up to 24 hours, and the Claude hook posts the same
#: question again after a server restart, so asks are on disk.
ASK_TTL_S = 25 * HOUR_S
#: How long a pop-up waits; an unanswered ask older than this may be replaced by the same card.
POPUP_S = DAY_S
#: The key of the resolve body's ``_meta`` in which the web
#: app's allow tile sends the exact message of the card it drew.
SHOWN_META = "ae_pair_shown"
#: Unanswered asks one user may hold (answered ones make room first).
ASKS_CAP = 50
#: Seconds between the sweeps that drop the allowed pairs of archived chats.
SWEEP_S = 300
#: What the Claude ``Elicitation`` hook puts before our message
#: (``routes_ae_mcp_elicitation.mcp_elicitation_params``), and the tool name it then sets.
_HOOK_PREFIX = "ae asks: "
_HOOK_TOOL = "mcp:ae"
#: The MCP server name a Codex pop-up carries (``params.server_name``).
_SERVER = "ae"
#: Characters of the sender's title in the note's first line.
TITLE_CHARS = 80

_TITLE_DROP = re.compile(r"[\"`\[\](){}<>\u201c\u201d]")
_NOTE = re.compile(
    r"\A\s*Note from the chat \"[^\"\n]*\" \(/c/[\w-]+\), not from the user:[ \t]*\n\n"
)


def with_note(title: str, session_id: str, text: str) -> str:
    """*text* as a free note is posted: a first line that names the sending chat."""
    name = " ".join(_TITLE_DROP.sub("", title).split())[:TITLE_CHARS].strip() or session_id
    return f'Note from the chat "{name}" (/c/{session_id}), not from the user:\n\n{text}'


def strip_note(text: str) -> str:
    """The sender's own words of a posted free note; any other text as it came."""
    return _NOTE.sub("", text, count=1)


def send_card(
    title: str, text: str, *, limited: bool = False, always: bool = False
) -> tuple[str, dict[str, Any]]:
    """``(question, schema)`` of the Send card for a note to the chat called *title*.

    :param limited: The two chats' free notes are used up for now.
    :param always: Offer :data:`SEND_ALWAYS` too (only for a card the server built).
    """
    used_up = f'the free notes between this chat and "{title}" are used up for now'
    # The destination leads, so a client that cuts after three lines still shows it.
    first = (
        f'To: "{title}". {used_up[0].upper()}{used_up[1:]}.'
        if limited
        else f'To: "{title}", a session this chat did not start.'
    )
    values = [SEND_IT, DO_NOT_SEND, *([SEND_ALWAYS] if always else [])]
    schema = {
        "type": "object",
        "properties": {
            "choice": {
                "type": "string",
                "title": f'Send this note to "{title}"?',
                "enum": values,
            }
        },
        "required": ["choice"],
    }
    return f'{first}\n\n{text}\n\nQuestion: Send this note to "{title}"?', schema


class PairsState(preset_runs.StateFile):
    @staticmethod
    def _empty() -> dict[str, Any]:
        return {"pairs": {}, "sent": {}, "allowed": {}, "asks": {}}

    def _clean(self, data: dict[str, Any]) -> dict[str, Any]:
        data["pairs"] = {
            child: row
            for child, row in data["pairs"].items()
            if isinstance(row, dict)
            and isinstance(row.get("opener"), str)
            and isinstance(row.get("at"), (int, float))
        }
        data["sent"] = {
            child: [t for t in times if isinstance(t, (int, float))]
            for child, times in data["sent"].items()
            if isinstance(times, list)
        }
        data["allowed"] = {
            key: row
            for key, row in data["allowed"].items()
            if isinstance(row, dict)
            and all(isinstance(row.get(k), str) for k in ("a", "b"))
            and isinstance(row.get("at"), (int, float))
        }
        fields = ("caller", "target", "user", "message_hash", "schema_hash")
        data["asks"] = {
            ask: row
            for ask, row in data["asks"].items()
            if isinstance(row, dict)
            and all(isinstance(row.get(k), str) for k in fields)
            and isinstance(row.get("at"), (int, float))
        }
        return data


def _commit(state: PairsState, data: dict[str, Any], before: dict[str, Any]) -> bool:
    """Save *data* (inside ``state.locked()``); a write the disk refused puts *before* back."""
    if state.wrote(data):
        return True
    data.clear()
    data.update(before)
    state.checkpoint(data)
    return False


def bare(session_id: str) -> str:
    """*session_id* without a ``conv_`` prefix, so both spellings of one id compare equal."""
    return session_id.removeprefix("conv_")


def _pair_key(a: str, b: str) -> str:
    return "|".join(sorted((bare(a), bare(b))))


def record(state: PairsState, child_id: str, opener_id: str, now: float | None = None) -> bool:
    """Keep that *child_id* was opened as a child of *opener_id*. ``False`` when the store
    cannot be read, so it is not overwritten, or the disk refused the write."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        if state.read_failed:
            return False
        before = preset_runs.copied(data)
        pairs = data["pairs"]
        pairs[child_id] = {"opener": opener_id, "at": stamp}
        for old in sorted(pairs, key=lambda c: pairs[c]["at"])[: max(len(pairs) - PAIRS_CAP, 0)]:
            del pairs[old]
            data["sent"].pop(old, None)
        return _commit(state, data, before)


def _records(
    data: Mapping[str, Any], caller: str, target: str, latest: Callable[[str], str]
) -> list[tuple[str, str]]:
    if caller == target:
        return []
    return [
        (child, row["opener"])
        for child, row in data["pairs"].items()
        if not row.get("stopped") and {latest(child), latest(row["opener"])} == {caller, target}
    ]


def find(
    state: PairsState, caller: str, target: str, latest: Callable[[str], str]
) -> list[tuple[str, str]] | None:
    """The ``(child_id, opener_id)`` records not stopped whose two chats, each at its *latest*
    successor, are exactly *caller* and *target*; ``None`` when the store cannot be read."""
    data, failed = state.snapshot()
    if failed:
        return None
    return _records(data, caller, target, latest)


def _allowed_keys(
    data: Mapping[str, Any], caller: str, target: str, latest: Callable[[str], str]
) -> list[str]:
    """The rows for exactly these two chats. The owner allowed the two he saw on the card, so,
    unlike a child record, a row does not follow a handoff: the new chat asks again."""
    if caller == target:
        return []
    return [
        key
        for key, row in data["allowed"].items()
        if {row["a"], row["b"]} == {caller, target} and not handed_off(row, latest)
    ]


def handed_off(row: Mapping[str, Any], latest: Callable[[str], str]) -> bool:
    """Whether either chat of an allowed row has moved on to a new chat."""
    return any(latest(row[end]) != row[end] for end in ("a", "b"))


def allowed(
    state: PairsState, caller: str, target: str, latest: Callable[[str], str]
) -> dict[str, float]:
    """``{key: at}`` of the allowed rows for *caller* and *target*; none when the store cannot
    be read."""
    data, failed = state.snapshot()
    if failed:
        return {}
    return {k: data["allowed"][k]["at"] for k in _allowed_keys(data, caller, target, latest)}


def partners(state: PairsState, session_id: str, latest: Callable[[str], str]) -> set[str]:
    """Every chat a child record or an allowed row pairs with *session_id*, at its newest id."""
    data, failed = state.snapshot()
    if failed:
        return set()
    rows = [(c, r["opener"]) for c, r in data["pairs"].items() if not r.get("stopped")]
    rows += [(r["a"], r["b"]) for r in data["allowed"].values() if not handed_off(r, latest)]
    found: set[str] = set()
    for first, second in rows:
        ends = {latest(first), latest(second)}
        if session_id in ends:
            found |= ends - {session_id}
    return found


def drop_allowed(state: PairsState, rows: Mapping[str, float]) -> None:
    """Drop each row of ``{key: at}`` that is still the one read; a newer allow stays."""
    with state.locked() as data:
        if not state.read_failed:
            for key, at in rows.items():
                if data["allowed"].get(key, {}).get("at") == at:
                    del data["allowed"][key]


def stop(state: PairsState, session_id: str, other: str, latest: Callable[[str], str]) -> bool:
    """End the free notes between two chats, in one write: every child record is marked
    stopped, every allowed row goes and so does every card still open for the two, so a late
    answer books nothing. The counts stay. ``False`` when it could not be saved."""
    with state.locked() as data:
        if state.read_failed:
            return False
        before = preset_runs.copied(data)
        for child, _opener in _records(data, session_id, other, latest):
            data["pairs"][child]["stopped"] = True
        for key, row in list(data["allowed"].items()):
            if {latest(row["a"]), latest(row["b"])} == {session_id, other}:
                del data["allowed"][key]
        for ask, row in list(data["asks"].items()):
            ends = {latest(row["caller"]), latest(row["target"])}
            if not _answered(row) and ends == {session_id, other}:
                del data["asks"][ask]
        return data == before or _commit(state, data, before)


def _chats_of(data: Mapping[str, Any], key: str, latest: Callable[[str], str]) -> set[str]:
    """The two chats a ``sent`` key counts for; an older file keys by the child id."""
    first, sep, second = key.partition("|")
    if sep:
        return {latest(first), latest(second)}
    row = data["pairs"].get(key)
    return {latest(key), latest(row["opener"])} if row else set()


def take(
    state: PairsState,
    caller: str,
    target: str,
    latest: Callable[[str], str],
    now: float | None = None,
) -> str:
    """Count one free note between *caller* and *target*: ``free``, ``limit`` or ``not_pair``
    (nothing counted) or ``unavailable``. ``not_pair``: since the caller's own check, every
    child record and allowed row of the two has gone (a Stop)."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        if state.read_failed:
            return "unavailable"
        # Again, under this lock: a Stop may have landed since the caller looked.
        if not (
            _records(data, caller, target, latest) or _allowed_keys(data, caller, target, latest)
        ):
            return "not_pair"
        before = preset_runs.copied(data)
        sent = {
            key: kept
            for key, times in data["sent"].items()
            if (kept := [t for t in times if stamp - t < DAY_S])
        }
        pair = {caller, target}
        mine = [t for key, ts in sent.items() if _chats_of(data, key, latest) == pair for t in ts]
        if len(mine) >= DAY_CAP or sum(stamp - t < HOUR_S for t in mine) >= HOUR_CAP:
            return "limit"
        own = _pair_key(caller, target)
        data["sent"] = sent | {own: [*sent.get(own, []), stamp]}
        if not _commit(state, data, before):
            return "unavailable"
    return "free"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _schema_hash(schema: Any) -> str | None:
    try:
        return _hash(json.dumps(schema, sort_keys=True, separators=(",", ":")))
    except (TypeError, ValueError):
        return None


def _live_asks(data: Mapping[str, Any], now: float) -> dict[str, Any]:
    return {k: v for k, v in data["asks"].items() if now - v["at"] < ASK_TTL_S}


def _answered(ask: Mapping[str, Any]) -> bool:
    return "on" in ask or "why" in ask


def add_ask(
    state: PairsState,
    *,
    caller: str,
    target: str,
    user: str,
    message: str,
    schema: Mapping[str, Any],
    now: float | None = None,
) -> tuple[str | None, str]:
    """Keep the card the server just built: ``(ask id, "")`` or ``(None, why not)``."""
    stamp = time.time() if now is None else now
    message_hash, schema_hash = _hash(message), _schema_hash(schema)
    if schema_hash is None:
        return None, "the card could not be built"
    with state.locked() as data:
        if state.read_failed:
            return None, "the pair store cannot be read"
        before = preset_runs.copied(data)
        asks = _live_asks(data, stamp)
        for key, row in list(asks.items()):
            if row["caller"] != caller or row["message_hash"] != message_hash:
                continue
            if row["target"] != target and not _answered(row):
                return None, "the same card is already open in this chat for another chat"
            if row["target"] == target:
                if not _answered(row) and stamp - row["at"] < POPUP_S:
                    return None, "the same card is already open in this chat"
                del asks[key]
        mine = sorted(
            (k for k, v in asks.items() if v["user"] == user),
            key=lambda k: (not _answered(asks[k]), asks[k]["at"]),
        )
        for key in mine[: max(len(mine) - ASKS_CAP + 1, 0)]:
            if not _answered(asks[key]):
                return None, f"{ASKS_CAP} of these cards are already waiting for an answer"
            del asks[key]
        ask = secrets.token_urlsafe(16)
        asks[ask] = {
            "caller": caller,
            "target": target,
            "user": user,
            "message_hash": message_hash,
            "schema_hash": schema_hash,
            "at": stamp,
        }
        data["asks"] = asks
        if not _commit(state, data, before):
            return None, "the card could not be saved"
    return ask, ""


def read_ask(state: PairsState, ask: str, now: float | None = None) -> dict[str, Any] | None:
    stamp = time.time() if now is None else now
    data, failed = state.snapshot()
    row = None if failed else _live_asks(data, stamp).get(ask)
    return None if row is None else dict(row)


def open_ask(
    state: PairsState,
    session_id: str,
    pending: Mapping[str, Any],
    now: float | None = None,
) -> tuple[str, dict[str, Any]] | None:
    """The unanswered ask of *session_id* whose card is the pending pop-up, if any. The pop-up
    must name our MCP server, so another server's look-alike finds nothing."""
    params = pending.get("params")
    if not isinstance(params, Mapping):
        return None
    message, schema_hash = params.get("message"), _schema_hash(params.get("requestedSchema"))
    if not isinstance(message, str) or schema_hash is None:
        return None
    if params.get("tool_name") == _HOOK_TOOL and message.startswith(_HOOK_PREFIX):
        message = message[len(_HOOK_PREFIX) :]  # our message has no outer whitespace
    elif params.get("server_name") != _SERVER:
        return None
    stamp = time.time() if now is None else now
    data, failed = state.snapshot()
    if failed:
        return None
    for ask, row in _live_asks(data, stamp).items():
        if (
            not _answered(row)
            and bare(row["caller"]) == bare(session_id)
            and row["message_hash"] == _hash(message)
            and row["schema_hash"] == schema_hash
        ):
            return ask, dict(row)
    return None


def end_ask(state: PairsState, ask: str, why: str | None = None) -> None:
    """Close an ask that books nothing: forget it, or keep *why* it did not count."""
    with state.locked() as data:
        if state.read_failed or ask not in data["asks"]:
            return
        if why is None:
            del data["asks"][ask]
        else:
            data["asks"][ask]["why"] = why


def allow(state: PairsState, ask: str, now: float | None = None) -> bool:
    """Write the allowed row of an unanswered ask. Only the observer calls this."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        row = None if state.read_failed else _live_asks(data, stamp).get(ask)
        if row is None or _answered(row):
            return False
        before = preset_runs.copied(data)
        a, b = bare(row["caller"]), bare(row["target"])
        rows = data["allowed"]
        rows[_pair_key(a, b)] = {"a": a, "b": b, "by": row["user"], "at": stamp}
        for old in sorted(rows, key=lambda k: rows[k]["at"])[: max(len(rows) - PAIRS_CAP, 0)]:
            del rows[old]
        data["asks"][ask]["on"] = True
        return _commit(state, data, before)


def observers_available() -> bool:
    return register_elicitation_observer is not None


async def _book(
    session_id: str, elicitation_id: str, data: Mapping[str, Any], pending: Mapping[str, Any]
) -> None:
    # Imported here: the stdio MCP server imports this module and needs none of the server's.
    from ae_omni_policies import browser_click, router

    state = shared_state()
    found = await asyncio.to_thread(open_ask, state, session_id, pending)
    if found is None:
        return
    ask, row = found
    if data.get("action") != "accept" or data.get("content") != {"choice": SEND_ALWAYS}:
        await asyncio.to_thread(end_ask, state, ask)
        return
    if browser_click.came_from_browser.get() != (row["user"], session_id, elicitation_id):
        why = browser_click.why_not_browser.get() or "it was not the owner's own click"
        _logger.info("chat pairs: a pop-up answer allowed nothing: %s", why)
        await asyncio.to_thread(
            end_ask, state, ask, f"the answer was not a click in your browser or app ({why})"
        )
        return
    meta = data.get("_meta")
    shown = meta.get(SHOWN_META) if isinstance(meta, Mapping) else None
    # The click is tied to an elicitation id, and the id can be published again with another
    # card while an open page still draws the old one.
    if shown != pending["params"]["message"]:
        await asyncio.to_thread(
            end_ask, state, ask, "the card on your screen was not the one waiting"
        )
        return
    try:
        problem = await router.pair_chats_problem(row["user"], row["caller"], row["target"])
    except Exception:  # noqa: BLE001 (cannot tell, so nothing is allowed)
        _logger.warning("chat pairs: the two chats could not be checked", exc_info=True)
        problem = (503, "the two chats could not be checked")
    if problem is not None:
        await asyncio.to_thread(end_ask, state, ask, problem[1])
        return
    if not await asyncio.to_thread(allow, state, ask):
        await asyncio.to_thread(end_ask, state, ask, "the permission could not be saved")


async def on_resolved(
    session_id: str,
    elicitation_id: str,
    data: dict[str, Any],
    pending: dict[str, Any] | None,
) -> None:
    """Elicitation observer: the one writer of an allowed row. Never raises into the resolve."""
    if pending is None:
        return
    try:
        await _book(session_id, elicitation_id, data, pending)
    except Exception:  # an observer must never break the resolve (logged, so BLE001 is quiet)
        _logger.exception("chat pairs could not record a verdict for session=%s", session_id)


async def sweep() -> None:
    """Drop the allowed rows whose chat is archived, gone or handed off, so an unarchive does not
    bring the permission back. Any read that fails drops nothing."""
    from ae_omni_policies import router

    state = shared_state()
    data, failed = await asyncio.to_thread(state.snapshot)
    if failed or not data["allowed"]:
        return
    latest = await router.pair_latest()
    gone = {
        key: row["at"]
        for key, row in list(data["allowed"].items())
        if handed_off(row, latest)
        or await router.chat_gone(row["a"])
        or await router.chat_gone(row["b"])
    }
    if gone:
        await asyncio.to_thread(drop_allowed, state, gone)


async def _sweep_loop() -> None:
    while True:
        await asyncio.sleep(SWEEP_S)
        try:
            await sweep()
        except Exception:  # noqa: BLE001 (the next sweep tries again)
            _logger.warning("chat pairs: the sweep failed", exc_info=True)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:  # noqa: ARG001 (the router's signature)
    """Register the observer and run the sweep for the life of the server."""
    if register_elicitation_observer is None or unregister_elicitation_observer is None:
        _logger.info("chat pairs: no elicitation observers (patch 0216), so no allowed pairs")
    else:
        register_elicitation_observer(on_resolved)
    task = asyncio.get_running_loop().create_task(_sweep_loop(), name="ae-chat-pairs")
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        if unregister_elicitation_observer is not None:
            unregister_elicitation_observer(on_resolved)


#: No routes; included for its lifespan (the routes are in ``router.py``).
lifespan_router = APIRouter(lifespan=lifespan)


def state_path(environ: Mapping[str, str] | None = None) -> Path | None:
    """:data:`STATE_FILE_ENV` (empty: memory only), else the ``/data`` file if ``/data`` exists."""
    env = environ if environ is not None else os.environ
    if STATE_FILE_ENV in env:
        raw = (env[STATE_FILE_ENV] or "").strip()
        return Path(raw) if raw else None
    if preset_runs.DATA_DIR.is_dir():
        return preset_runs.DATA_DIR / STATE_FILE_NAME
    return None


_shared: PairsState | None = None


def shared_state() -> PairsState:
    """The one state object per path the routes use."""
    global _shared
    path = state_path()
    if _shared is None or _shared.path != path:
        _shared = PairsState(path)
    return _shared


def reset_shared() -> None:
    """Forget the shared state object (tests)."""
    global _shared
    _shared = None
