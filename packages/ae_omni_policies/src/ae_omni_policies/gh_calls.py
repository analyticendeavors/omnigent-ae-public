"""What the chats and scripts on the box asked GitHub, from the files the box keeps (2026-12-23).

GitHub's answers tell the server only about its own calls. ``deploy/gh-count/`` puts a small
wrapper in front of ``gh``, which appends one line per command to ``gh-calls/<hour>`` in the
deploy state folder; the server container already sees that folder read only, and reading it costs
no call. A line is the time, the chat's id or ``-``, and a kind from :data:`KINDS`: no argument,
repository or text. The numbers are estimates. One line is one command, so a command that asks
several times (``gh pr checks --watch``) counts once, and one that failed counts too.

Another program writes the files, so they are read as untrusted: a missing, broken, foreign or
oversized file means nothing is known, never an error. :func:`refresh` reads and adds up (in a
thread); everything else answers from what it kept.
"""

from __future__ import annotations

import os
import re
import stat
import threading
import time
from bisect import bisect_right
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ae_omni_policies import deploy_state

HOUR_S = 3600.0
#: How long one reading of the files answers for.
FRESH_S = 10.0
#: The wrapper stops writing at 1 MB an hour (``deploy/gh-count/gh.sh``); more is not its file.
MAX_BYTES = 2_000_000
#: The kinds the wrapper writes. ``local`` uses neither counter and is left out.
KINDS = frozenset(
    {
        "pr view",
        "pr checks",
        "pr other",
        "issue",
        "api rest",
        "api graphql",
        "local",
        "other graphql",
        "other",
    }
)
#: The kinds that use the GraphQL counter; the rest use REST.
GRAPHQL_KINDS = frozenset(
    {"pr view", "pr checks", "pr other", "issue", "api graphql", "other graphql"}
)
_CHAT = re.compile(r"[A-Za-z0-9_-]{1,64}")


@dataclass(frozen=True)
class _Kept:
    """The last hour, added up: calls per counter by chat ("" for scripts), and when each
    GraphQL command ran, oldest first."""

    chats: Mapping[str, Counter[str]] = field(default_factory=dict)
    graphql: tuple[int, ...] = ()


_lock = threading.Lock()
_kept = _Kept()
_read_at = float("-inf")


def reset() -> None:
    """Forget what was read (tests)."""
    global _kept, _read_at
    with _lock:
        _kept, _read_at = _Kept(), float("-inf")


def _read(path: Path) -> bytes:
    """A regular file's bytes; empty when it is missing, too big, a link or not readable."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        with os.fdopen(os.open(path, flags), "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                return b""
            return handle.read(MAX_BYTES)
    except OSError:
        return b""


def _add_up(files: list[bytes], now: float) -> _Kept:
    """The last hour's calls in *files*; a line that is not the wrapper's, or that is not
    written to its end yet, is skipped."""
    chats: dict[str, Counter[str]] = {}
    graphql: list[int] = []
    for raw in files:
        for line in raw.decode("ascii", "replace").split("\n")[:-1]:
            at, _, rest = line.partition("\t")
            chat, _, kind = rest.partition("\t")
            if not (at.isascii() and at.isdigit() and len(at) <= 12):
                continue
            if not now - HOUR_S < int(at) <= now + 60 or kind not in KINDS or kind == "local":
                continue
            if chat != "-" and _CHAT.fullmatch(chat) is None:
                continue
            resource = "graphql" if kind in GRAPHQL_KINDS else "core"
            chats.setdefault("" if chat == "-" else chat, Counter())[resource] += 1
            if resource == "graphql":
                graphql.append(int(at))
    return _Kept(chats, tuple(sorted(graphql)))


def refresh(now: float | None = None) -> None:
    """Read and add up the files again when that was last done more than :data:`FRESH_S` ago;
    one caller at a time. It blocks, so an async caller sends it to a thread. Never raises."""
    global _kept, _read_at
    with _lock:
        if 0 <= time.monotonic() - _read_at < FRESH_S:
            return
        at = time.time() if now is None else now
        folder = deploy_state._state_dir() / "gh-calls"
        names = (time.strftime("%Y%m%d%H", time.gmtime(hour)) for hour in (at - HOUR_S, at))
        _kept, _read_at = _add_up([_read(folder / n) for n in names], at), time.monotonic()


def by_chat() -> Mapping[str, Counter[str]]:
    """``{chat id, or "" for scripts: {"core": calls, "graphql": calls}}`` of the hour before the
    last :func:`refresh`."""
    return _kept.chats


def graphql_since(moment: float) -> int:
    """GraphQL commands begun after *moment* (``github_budget.Counted``)."""
    return len(_kept.graphql) - bisect_right(_kept.graphql, moment)


__all__ = ["GRAPHQL_KINDS", "KINDS", "by_chat", "graphql_since", "refresh", "reset"]
