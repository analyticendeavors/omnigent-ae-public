"""How much of GitHub's hourly limit is left, and whether it will last (2026-12-22).

GitHub allows an account 5,000 REST calls an hour, shared by the server and every chat on
the box. On 2026-12-22 half was gone 21 minutes into the hour and nothing said so until
merges and checks stopped working. Every answer carries the count in its headers, so
:func:`note` keeps it from the calls the server makes anyway (``github._observe``): no extra
request.

One read is made for it (2026-12-23): most GraphQL goes through ``gh`` or the App, so the bot's
GraphQL count rarely rode in on the server's own answers. ``GET /rate_limit`` gives both counters
and does not count against the REST limit (GitHub's "Rate limit" REST page). It is made only for
the badge's route and the Git card's background load (``github.read_rate_limit``, kept here by
:func:`note_rate_limit`), at most once a minute (:func:`read_due`).

GitHub counts in more than one place: on 2026-12-22 the ``rate_limit`` endpoint and a normal
answer gave 436 and 296 used for one token, with refills five minutes apart. So a count is
kept per refill time. The answer is the one that runs out first when any will not last, else
the fullest one that has not refilled.

GraphQL is counted apart from REST, with 5,000 calls of its own (2026-12-23: it ran empty and
nothing said so, because only REST was kept). Both are kept per account; *resource* names one,
as GitHub does. ``counted`` in :func:`view` and :func:`pace` adds calls known to be made since
GitHub's last answer (``gh_calls.py``), so a count does not stand still while only ``gh`` asks.

A counter GitHub called used up (nothing remaining, as a refused call says) stays used up until
the refill that answer named. ``/rate_limit`` may read another of GitHub's counts and show room;
that clears nothing early, and the reserve holds as well.

The same count slows the server's own background reads (:func:`pace`): less often while the
warning is on, and none for the last calls, which are kept for merges and buttons.

The warning is on when at least half is used and the pace of the last few minutes would use
the rest before the refill. In memory only: the first answers after a start fill it again.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

#: The share of the limit that must be used before a warning.
WARN_SHARE = 0.5
#: The pace is measured over this many seconds, and over this many at least.
PACE_WINDOW_S = 600.0
PACE_MIN_S = 60.0
#: GitHub's window; a count's window began this long before its refill.
HOUR_S = 3600.0
#: A shown warning stays until the pace clears the refill by this much, so it does not flicker.
CLEAR_MARGIN_S = 300.0
#: The last calls kept for merges and buttons: this many, or this share of a small limit.
RESERVE_CALLS = 500
RESERVE_SHARE = 0.1
#: Refill times this close are one count: GitHub's moves by a second between answers.
SAME_RESET_S = 30.0
#: How far this server's clock may run behind GitHub's before a new window is not believed.
CLOCK_S = 300.0


#: The least time between two ``/rate_limit`` reads for one token.
READ_EVERY_S = 60.0


#: GitHub's two counters: REST and GraphQL, as its answers name them.
Resource = Literal["core", "graphql"]
#: Calls made after a time, known from somewhere else than GitHub's answers.
Counted = Callable[[float], int]


def _key(token: str, resource: Resource) -> str:
    """What a counter of *token* is kept under; REST under the token itself, as before."""
    return token if resource == "core" else f"{resource}:{token}"


@dataclass
class _Window:
    """One count: the refill it runs to and its readings (time, used), oldest first."""

    reset: float
    limit: int
    used: int
    readings: deque[tuple[float, int]] = field(default_factory=deque)
    warned: bool = False
    #: GitHub said nothing remains: so it stays until the refill, whatever is read later.
    empty: bool = False


_lock = threading.Lock()
_windows: dict[str, list[_Window]] = {}
#: When ``/rate_limit`` was last asked for a token, answered or not, and when GitHub last gave
#: each counter. Monotonic seconds: a changed wall clock must not stop or double the reads.
_read_at: dict[str, float] = {}
_heard_at: dict[str, float] = {}
#: Calls background reads have begun and may still make, per token.
_claimed: dict[str, int] = {}


def reset() -> None:
    """Forget every count (tests)."""
    with _lock:
        _windows.clear()
        _claimed.clear()
        _read_at.clear()
        _heard_at.clear()


def _number(headers: Mapping[str, str], name: str) -> int | None:
    value = headers.get(name, "")
    return int(value) if value.isascii() and value.isdigit() and len(value) <= 12 else None


def note(token: str, headers: Mapping[str, str], now: float | None = None) -> None:
    """Keep the count an answer to *token* carried, REST or GraphQL; any other is ignored."""
    resource = headers.get("x-ratelimit-resource")
    if resource not in ("core", "graphql"):
        return
    limit = _number(headers, "x-ratelimit-limit")
    remaining = _number(headers, "x-ratelimit-remaining")
    refill = _number(headers, "x-ratelimit-reset")
    if not limit or remaining is None or refill is None:
        return
    at = time.time() if now is None else now
    if not at < refill <= at + HOUR_S + CLOCK_S:
        return
    used = max(limit - remaining, 0)
    with _lock:
        # Every token's refilled counts go, so a token no longer in use is not kept.
        for key, windows in list(_windows.items()):
            live = [w for w in windows if w.reset > at]
            if live:
                _windows[key] = live
            else:
                del _windows[key]
                _heard_at.pop(key, None)
        held = _windows.setdefault(_key(token, resource), [])
        _heard_at[_key(token, resource)] = time.monotonic()
        window = next((w for w in held if abs(w.reset - refill) <= SAME_RESET_S), None)
        if window is None:
            window = _Window(float(refill), limit, used)
            held.append(window)
        window.limit = limit
        # Answers arrive out of order, and a count only grows until its refill.
        window.used = max(window.used, used)
        window.empty = window.empty or remaining == 0
        readings = window.readings
        # One reading a second is enough for a pace.
        if readings and at - readings[-1][0] < 1.0:
            readings[-1] = (readings[-1][0], window.used)
        else:
            readings.append((at, window.used))
        # Keep one reading older than the pace window: the pace is measured from it.
        while len(readings) > 2 and at - readings[1][0] >= PACE_WINDOW_S:
            readings.popleft()


def known(token: str) -> bool:
    """Whether both counters of *token* have a count that has not refilled since."""
    return all(last_read(token, resource) is not None for resource in ("core", "graphql"))


def read_due(token: str) -> bool:
    """Whether to read ``/rate_limit`` for *token* now; a yes is booked, so a failed read waits
    a minute too. No while GitHub's answers of the last minute gave both counters."""
    both = known(token)
    at = time.monotonic()
    with _lock:
        heard = (_heard_at.get(_key(token, r), -math.inf) for r in ("core", "graphql"))
        if both and at - min(heard) < READ_EVERY_S:
            return False
        if at - _read_at.get(token, -math.inf) < READ_EVERY_S:
            return False
        _read_at[token] = at
    return True


def note_rate_limit(token: str, body: object, now: float | None = None) -> None:
    """Keep both counts of a ``/rate_limit`` answer, each checked as :func:`note` checks an
    answer's headers. What is missing or malformed is ignored."""
    resources = body.get("resources") if isinstance(body, Mapping) else None
    if not isinstance(resources, Mapping):
        return
    for resource in ("core", "graphql"):
        count = resources.get(resource)
        if not isinstance(count, Mapping):
            continue
        headers = {
            f"x-ratelimit-{name}": str(count[name])
            for name in ("limit", "remaining", "reset")
            if type(count.get(name)) is int
        }
        note(token, headers | {"x-ratelimit-resource": resource}, now)


def _used(window: _Window, counted: Counted | None) -> int:
    """GitHub's own count, and the calls *counted* since its last answer."""
    if window.empty:
        return max(window.limit, window.used)
    if counted is None:
        return window.used
    return min(window.used + counted(window.readings[-1][0]), max(window.limit, window.used))


def _runs_out(window: _Window, at: float, now_used: int) -> float | None:
    """When the count reaches the limit at its present pace, or ``None`` when it does not."""
    left = window.limit - now_used
    if left <= 0:
        return at
    # The oldest reading kept is the last one before the pace window, or the first there is.
    since, used = window.readings[0]
    span = at - since
    last = at if now_used > window.used else window.readings[-1][0]
    if last - since < PACE_MIN_S:
        # Too few minutes read to measure a pace: the average since the window began.
        span, used = at - (window.reset - HOUR_S), 0
    pace = (now_used - used) / span if span > 0 else 0.0
    return at + left / pace if pace > 0 else None


def view(
    token: str,
    now: float | None = None,
    resource: Resource = "core",
    counted: Counted | None = None,
) -> dict[str, Any]:
    """The count that matters for *token* and *resource*: ``limit``, ``used``, ``remaining``,
    ``resets_at``, ``runs_out_at`` (``None`` when the pace lasts to the refill) and ``warn``.
    Every number is ``None`` before the first answer and after a refill nobody has read yet."""
    at = time.time() if now is None else now
    with _lock:
        held = [w for w in _windows.get(_key(token, resource), []) if w.reset > at]
        if not held:
            return {
                "limit": None,
                "used": None,
                "remaining": None,
                "resets_at": None,
                "runs_out_at": None,
                "warn": False,
            }
        uses = {id(w): _used(w, counted) for w in held}
        outs = {id(w): _runs_out(w, at, uses[id(w)]) for w in held}
        for w in held:
            ends, margin = outs[id(w)], CLEAR_MARGIN_S if w.warned else 0.0
            early = ends is not None and ends < w.reset + margin
            w.warned = early and uses[id(w)] >= w.limit * WARN_SHARE
        warned = [w for w in held if w.warned]
        window = (
            min(warned, key=lambda w: outs[id(w)] or at)
            if warned
            else max(held, key=lambda w: uses[id(w)] / w.limit)
        )
        out, used = outs[id(window)], uses[id(window)]
        return {
            "limit": window.limit,
            "used": used,
            "remaining": max(window.limit - used, 0),
            "resets_at": int(window.reset),
            "runs_out_at": int(out) if out is not None and out < window.reset else None,
            "warn": window.warned,
        }


Pace = Literal["full", "slow", "reserve"]


def last_read(token: str, resource: Resource = "core", now: float | None = None) -> float | None:
    """When GitHub last said a count of *token* that has not refilled since."""
    at = time.time() if now is None else now
    with _lock:
        held = [w for w in _windows.get(_key(token, resource), []) if w.reset > at]
        return max((w.readings[-1][0] for w in held), default=None)


def claim(token: str, calls: int, resource: Resource = "core") -> None:
    """Count *calls* a background read is about to make, so reads that start together cannot
    pass the reserve before the first answer shows it. Pair with :func:`release`; until then an
    answered call counts twice, which only errs toward the reserve."""
    key = _key(token, resource)
    with _lock:
        _claimed[key] = _claimed.get(key, 0) + calls


def release(token: str, calls: int, resource: Resource = "core") -> None:
    """Give back a :func:`claim` once its read has ended."""
    key = _key(token, resource)
    with _lock:
        left = _claimed.get(key, 0) - calls
        if left > 0:
            _claimed[key] = left
        else:
            _claimed.pop(key, None)


def _reserved(
    token: str, at: float, resource: Resource = "core", counted: Counted | None = None
) -> list[_Window]:
    """The counts of *token* that are down to the calls kept for merges and buttons."""
    with _lock:
        key = _key(token, resource)
        claimed = _claimed.get(key, 0)
        return [
            w
            for w in _windows.get(key, [])
            if w.reset > at
            and w.limit - _used(w, counted) - claimed
            <= min(RESERVE_CALLS, w.limit * RESERVE_SHARE)
        ]


def pace(
    token: str,
    now: float | None = None,
    resource: Resource = "core",
    counted: Counted | None = None,
) -> Pace:
    """How freely a background read may ask GitHub: ``full``; ``slow`` while :func:`view` warns;
    ``reserve`` once only the calls kept for merges and buttons are left, until the refill.
    ``full`` when nothing is known. A person's press never asks this."""
    at = time.time() if now is None else now
    if _reserved(token, at, resource, counted):
        return "reserve"
    return "slow" if view(token, at, resource, counted)["warn"] else "full"


def reserve_text(
    token: str,
    now: float | None = None,
    resource: Resource = "core",
    counted: Counted | None = None,
) -> str:
    """Why a read was held back, and when it is asked again."""
    at = time.time() if now is None else now
    refill = max((w.reset for w in _reserved(token, at, resource, counted)), default=at)
    minutes = max(1, round((refill - at) / 60))
    return (
        "GitHub's hourly limit is nearly used up, so the last calls are kept for merges and "
        f"buttons. It refills in {minutes} minute{'' if minutes == 1 else 's'}."
    )
