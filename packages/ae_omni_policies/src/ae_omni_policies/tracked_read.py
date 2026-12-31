"""Which pull requests a chat tracks, read without calling GitHub (2026-12-23).

The scans need only the URLs and relationships in a chat's registry, but they loaded its whole
GitHub panel, which runs ``gh`` for every tracked pull request. They now ask with
``tracked_only`` (a fork patch): the runner or host answers from the registry file alone. One
that predates the flag ignores it and answers in full; :attr:`Listed.short` tells the two apart.

The short answer cannot discover a pull request known only from the chat's branch; the full one
does and stores it, so later short answers have it. Hence :class:`FullReads`: an active chat
whose registry lists nothing gets a full read at most every :data:`FULL_EVERY_S`, at most
:data:`FULL_PER_PASS` in one pass, longest due first. A list with any entry, of any provider, is
not empty. An archived or reference chat gets none: it does no new work, and what it had found
while active is in its registry. A quiet scheduled run is the exception until it is judged: it
is archived from its start, and still works.

An empty list says nothing by itself. Only a full read that really looked the branch up
(:func:`_looked`) may clear a chat's records, in the pass that made it; it lets the chat read as
"tracks nothing" for :data:`KNOWN_S`. Until then the chat is unread.
"""

from __future__ import annotations

import asyncio
import itertools
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import httpx

from ae_omni_policies import labels

#: Seconds between two full reads of one chat, counted from the start of the first.
FULL_EVERY_S = 600.0
#: The same when a person or an agent waits for the answer (:meth:`FullReads.start_now`).
WAITING_EVERY_S = 60.0
#: Full reads one pass may make.
FULL_PER_PASS = 5
#: A full read is given up after this long; the in-process loopback has no limit of its own.
FULL_TIMEOUT_S = 30.0
#: How long a good full read lets an empty list read as "tracks nothing".
KNOWN_S = 3600.0
#: Chats remembered, waiting ones included; the one no pass asked about for longest goes first.
REMEMBERED_MAX = 5000
#: Why a chat with an empty list and no good full read counts as unread.
NOT_YET = "branch not checked yet"
#: The same for a closed chat, which gets no full read; the finished list shows no pull request.
CLOSED = "closed chat, branch not checked"


@dataclass(frozen=True)
class Listed:
    """One read of a chat's list; *error* is why there is none (a status or a reason).
    *looked*: a full answer that lists nothing because there is nothing."""

    prs: list[dict[str, Any]] = field(default_factory=list)
    short: bool = False
    looked: bool = False
    error: str | None = None


def _looked(payload: dict[str, Any]) -> bool:
    """Whether a full answer with an empty list looked the branch up on GitHub, or had nothing
    to look up. A ``gh`` that was refused, signed out or timed out also answers 200 with an
    empty list. A workspace whose first remote is another forge is never sure: its answer does
    not say whether a second, GitHub remote could be read."""
    if payload.get("warnings") or payload.get("pr"):
        return False
    if payload.get("no_remote") is True:  # a git workspace with nothing to look up
        return True
    if payload.get("available") is False:
        if payload.get("reason") == "not_a_git_repo":
            return True
        # ``provider`` is set when a known provider's lookup broke. An ssh alias of github.com
        # also reads as an unsupported host when ``gh`` could not be asked.
        host = str(payload.get("remote_host") or "")
        return (
            payload.get("reason") == "unsupported_remote"
            and payload.get("provider") is None
            and not payload.get("discovery_warnings")
            and "." in host
            and "github" not in host.lower()
        )
    repo = payload.get("repo")
    named = isinstance(repo, dict) and bool(repo.get("name_with_owner"))
    return payload.get("authenticated") is True and named


async def read(
    fetch: Callable[[str], Awaitable[httpx.Response]], session_id: str, *, full: bool = False
) -> Listed:
    """The chat's tracked list from the registry, or the whole panel when *full*."""
    path = f"/v1/sessions/{session_id}/resources/github"
    try:
        async with asyncio.timeout(FULL_TIMEOUT_S if full else None):
            response = await fetch(path if full else f"{path}?tracked_only=true")
    except (httpx.HTTPError, TimeoutError) as exc:
        return Listed(error=type(exc).__name__)
    if response.status_code >= 300:
        return Listed(error=f"{response.status_code}")
    try:
        payload = response.json()
    except ValueError:
        payload = None
    entries = payload.get("prs") if isinstance(payload, dict) else None
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        return Listed(error="unreadable answer")
    short = payload.get("tracked_only") is True
    return Listed(prs=entries, short=short, looked=not short and not entries and _looked(payload))


def quiet(conv: Any) -> bool:
    """An archived chat, or one at reference status."""
    return bool(getattr(conv, "archived", False)) or (
        labels.status_of(getattr(conv, "labels", None)) == labels.REFERENCE
    )


@dataclass
class _Chat:
    due: float  # first seen with an empty list, or the last start plus FULL_EVERY_S
    started: float = float("-inf")
    attempt: int = 0
    good: float = float("-inf")  # when the last good full read ended


class FullReads:
    """The queue of full reads, and which chats had a good one. In memory, bounded."""

    def __init__(self) -> None:
        self._chats: dict[str, _Chat] = {}  # the one asked about longest ago first
        self._attempts = itertools.count(1)

    def _admit(self, session_ids: Iterable[str], now: float) -> list[str]:
        """Remember the chats, as due now when new; answers those there is room for."""
        ids = dict.fromkeys(session_ids)
        for sid in ids:
            if sid in self._chats:
                self._chats[sid] = self._chats.pop(sid)
        for sid in ids:
            if sid in self._chats:
                continue
            if len(self._chats) >= REMEMBERED_MAX:
                oldest = next(iter(self._chats))
                if oldest in ids:
                    break  # all held ones are waiting in this pass: none loses its place
                del self._chats[oldest]
            self._chats[sid] = _Chat(due=now)
        return [sid for sid in ids if sid in self._chats]

    def _start(self, session_id: str, now: float) -> int:
        chat = self._chats[session_id]
        chat.started, chat.due, chat.attempt = now, now + FULL_EVERY_S, next(self._attempts)
        return chat.attempt

    def take(self, session_ids: Iterable[str]) -> dict[str, int]:
        """The chats a pass reads in full now, each with its attempt: the longest due, at most
        :data:`FULL_PER_PASS`."""
        now = time.monotonic()
        due = [sid for sid in self._admit(session_ids, now) if self._chats[sid].due <= now]
        due.sort(key=lambda sid: self._chats[sid].due)
        return {sid: self._start(sid, now) for sid in due[:FULL_PER_PASS]}

    def start_now(self, session_id: str) -> int | None:
        """An attempt for a chat somebody waits on, outside a pass's share; ``None`` when one
        started less than :data:`WAITING_EVERY_S` ago."""
        now = time.monotonic()
        if not self._admit([session_id], now):
            return None
        if now - self._chats[session_id].started < WAITING_EVERY_S:
            return None
        return self._start(session_id, now)

    def current(self, session_id: str, attempt: int) -> bool:
        """Whether no newer full read of the chat has started since *attempt*."""
        chat = self._chats.get(session_id)
        return chat is not None and chat.attempt == attempt

    def overtake(self, session_id: str) -> None:
        """The chat's list has entries now: a full read still under way may not say it is empty."""
        if session_id in self._chats:
            self._chats[session_id].attempt = 0

    def finish(self, session_id: str, attempt: int, answer: Listed) -> None:
        """Record how an attempt ended; one that was overtaken says nothing. One that never
        ends (cancelled) leaves the earlier result, until that is :data:`KNOWN_S` old."""
        if self.current(session_id, attempt):
            good = bool(answer.prs) or answer.looked
            self._chats[session_id].good = time.monotonic() if good else float("-inf")

    def known(self, session_id: str) -> bool:
        """Whether a full read of the chat worked within :data:`KNOWN_S`."""
        chat = self._chats.get(session_id)
        return chat is not None and time.monotonic() - chat.good < KNOWN_S

    def reset(self) -> None:
        """Forget every read (tests)."""
        self._chats.clear()


full_reads = FullReads()


__all__ = [
    "CLOSED",
    "FULL_EVERY_S",
    "FULL_PER_PASS",
    "FULL_TIMEOUT_S",
    "KNOWN_S",
    "NOT_YET",
    "REMEMBERED_MAX",
    "WAITING_EVERY_S",
    "FullReads",
    "Listed",
    "full_reads",
    "quiet",
    "read",
]
