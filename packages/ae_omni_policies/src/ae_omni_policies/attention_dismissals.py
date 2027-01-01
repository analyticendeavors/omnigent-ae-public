"""Per-person dismissals for the Admin Center's Needs you list (2026-11-03, plan section 3.4).

A dismissed item is hidden for the person who dismissed it until one of three things happens:
it gets **worse** (:func:`worse`, one comparator per kind, decided on the stored state and never
on a hash or a time text), it **expires** (3 days for an urgent item, 14 for a review item), or
the person restores it. Nothing here deletes a dismissal because an item looked absent: the
cleanup (:meth:`DismissalStore.tidy`, run every five minutes by ``attention.py``) only starts the
clock for an item missing from a scope that read fresh and clean, and drops the record after
an hour of that, so a problem that was fixed and later recurs shows again.

Snooze (2026-11-16, D2 phase 2) lives in the same file under the same lock: a record with
``kind: "snooze"`` and ``until`` hides the item until that time (a preset slot or, for
``pick``, a time the viewer chose), or sooner when the item gets
worse (the same comparators), and a dismissal and a snooze of one item replace each other.
A record without ``kind`` is a dismissal.

The file is one JSON document on the data volume (``AE_ATTENTION_DISMISSALS_FILE``, default
``/data/ae-attention-dismissals.json``), written with the same atomic replace as
``cost_targets``. Keyed by sign-in login, then item id. Every write takes one asyncio lock and
re-reads the file inside it, so two tabs or two people dismissing at once both land.

An unreadable file (bad JSON, wrong shape) is **unknown**, never empty: reads report
``ok=False``, writes raise :class:`DismissalsUnreadable`, and the file is left exactly as it is
until it reads again. A broken file must not show every dismissed item as new.

Privacy: a record holds the item id, its state, the tone, the scope, a reason and times. For a
Box health item the state is keys, tones, steps and counts, and the reason comes from
:data:`BOX_REASONS`, so a typed folder or session name can never land in the file
(``tests/test_attention.py`` runs the box privacy test over it). The reason of a Git item is
free text up to :data:`REASON_MAX` characters, shown only to its author.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ae_omni_policies import areas, community_issues, git_issues, owner_only, taskstore

_logger = logging.getLogger(__name__)

FILE_ENV = "AE_ATTENTION_DISMISSALS_FILE"
FILE_NAME = "ae-attention-dismissals.json"
DATA_DIR = Path("/data")

#: Days a dismissal lasts before the item comes back for a look, by the item's tone.
EXPIRY_DAYS = {"urgent": 3, "review": 14}
#: How long an item must be absent from fresh, clean reads before its dismissal is dropped.
ABSENT_HOURS = 1
#: Most dismissals kept per person; when full, expired and absent ones go first.
CAP = 500
REASON_MAX = 200
#: The only reasons a Box health item takes: a typed one could carry a folder or session name.
BOX_REASONS = ("Known", "Fix planned", "Not a problem")
VERSION = 1


class DismissalsUnreadable(Exception):
    """The dismissals file exists but cannot be read; nothing was written."""


class ReasonRefused(ValueError):
    """The reason is not one the item's source takes."""


# ── the "worse" rule, one comparator per kind (plan 3.3) ──────────────────────

_SEVERITY = {"CRITICAL": 0, "HIGH": 1, "MODERATE": 2, "LOW": 3, None: 9}


def _numbers(state: Mapping[str, Any], key: str) -> set[Any]:
    value = state.get(key)
    return set(value) if isinstance(value, list) else set()


def _pr_failing(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    # The item only exists while the PR fails or conflicts, so a new head commit means "a new
    # head that still fails". An UNKNOWN merge state right after a push never makes the item.
    if now.get("sha") != old.get("sha"):
        return "a new commit still fails"
    if now.get("conflicts") and not old.get("conflicts"):
        return "it now has conflicts"
    before, after = old.get("failing"), now.get("failing")
    if isinstance(before, list) and isinstance(after, list):
        extra = set(after) - set(before)
        if extra:
            return f"{len(extra)} more check{'s' if len(extra) != 1 else ''} fail"
    return None


def _new_sha(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    return "a new commit" if now.get("sha") != old.get("sha") else None


def _pr_update(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    if now.get("sha") != old.get("sha"):
        return "a new commit"
    if old.get("merge") == "BEHIND" and now.get("merge") == "BLOCKED":
        return "it is now blocked"
    return None


def _alerts_fix(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    added = _numbers(now, "alerts") - _numbers(old, "alerts")
    if added:
        return f"{len(added)} new alert{'s' if len(added) != 1 else ''}"
    if _SEVERITY.get(now.get("severity"), 9) < _SEVERITY.get(old.get("severity"), 9):
        return "a higher severity"
    return None


def _alerts_stuck(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    added = _numbers(now, "alerts") - _numbers(old, "alerts")
    return f"{len(added)} more alert{'s' if len(added) != 1 else ''} stuck" if added else None


def _sweep(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    # Present means failed or late; a different run that is also bad is a later problem.
    return "a later run is also bad" if now.get("run") != old.get("run") else None


def _error_code(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    return "a different error" if now.get("error") != old.get("error") else None


def _amber_to_red(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    return "it is now red" if old.get("tone") == "amber" and now.get("tone") == "red" else None


def _stepped(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    if _amber_to_red(old, now):
        return "it is now red"
    return "it grew a step" if int(now.get("step") or 0) > int(old.get("step") or 0) else None


def _kill(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    # 2026-12-17: the kill's time is read time minus an age in whole seconds, so it wobbles by a
    # second or two between readings; the guard never stops two renders that close together.
    return (
        "another render was stopped"
        if int(now.get("kill_at") or 0) > int(old.get("kill_at") or 0) + 2
        else None
    )


def _units(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    added = _numbers(now, "units") - _numbers(old, "units")
    if added:
        return f"{len(added)} more unit{'s' if len(added) != 1 else ''} failed"
    if int(now.get("other") or 0) > int(old.get("other") or 0):
        return "more units failed"
    return None


def _scan(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    # Capped and late are different problems; the same one stays hidden until it expires.
    return "a different scan problem" if now.get("key") != old.get("key") else None


#: Secrets (2026-11-06): a lower rank is worse. A missing, expired, refused or disabled secret is
#: out of service; one expiring soon or kept in step across two vaults is a warning.
_SECRET_RANK = {"missing": 0, "refused": 0, "expired": 0, "disabled": 0, "soon": 1, "apart": 1}


def _secret(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    before = _SECRET_RANK.get(str(old.get("trouble")), 1)
    after = _SECRET_RANK.get(str(now.get("trouble")), 1)
    if after < before:
        return f"it is now {now.get('trouble')}"
    expires = now.get("expires")
    if expires and expires != old.get("expires"):
        return "the expiry date moved"
    return None


def _cost(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    # Only a later period is worse: pausing the newer of two capacities lowers the maximum.
    if str(now.get("period") or "") > str(old.get("period") or ""):
        return "a new period is over too"
    added = _numbers(now, "over") - _numbers(old, "over")
    return f"{len(added)} more over" if added else None


def _credit(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    return "a new credit period is over too" if now.get("end") != old.get("end") else None


def _host(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    return "a newer failure" if int(now.get("since") or 0) > int(old.get("since") or 0) else None


def _account(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    return "the next window filled too" if now.get("resets") != old.get("resets") else None


def _family(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    return "over the flag again today" if now.get("day") != old.get("day") else None


def _home(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    critical = now.get("severity") == "critical" and old.get("severity") != "critical"
    return "it turned critical" if critical else None


def _post_late(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    # Tiers (1 to 2 days late, 3 to 6, a week or more) instead of a daily count, so a dismissed
    # late post does not come back every morning. A post that was only due today had no tier.
    before, after = int(old.get("tier") or 0), int(now.get("tier") or 0)
    if after > before:
        return "it is now past its slot" if before == 0 else "it is more overdue"
    return None


def _post_today(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    return "its time moved" if now.get("due") != old.get("due") else None


def _dbx_live(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    if now.get("state") != "failed":
        return None
    if old.get("state") != "failed":
        return "its send to the tracker failed"
    # Dismissed while failed: a later failure (new text or time) still comes back.
    return (
        "another send to the tracker failed" if now.get("failure") != old.get("failure") else None
    )


def _yt_comments(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    # Back only when a comment newer than any open one arrives (review round 1, 2026-12-09):
    # answering the newest one moves the fingerprint back, which must not resurface the row.
    try:
        newer = datetime.fromisoformat(str(now["newest"])) > datetime.fromisoformat(
            str(old["newest"])
        )
    except (KeyError, TypeError, ValueError):
        newer = now.get("newest") != old.get("newest")
    return "a new comment came in" if newer else None


#: Kind to comparator. A kind with none (a stale or unreadable box reading) is never dismissible.
COMPARATORS: dict[str, Callable[[Mapping[str, Any], Mapping[str, Any]], str | None]] = {
    "pr-failing": _pr_failing,
    "pr-ready": _new_sha,
    "pr-update": _pr_update,
    "alerts-fix": _alerts_fix,
    "alerts-stuck": _alerts_stuck,
    "branch": _new_sha,
    "sweep": _sweep,
    "account": _error_code,
    "repo-error": _error_code,
    "heat": _amber_to_red,
    "cpu": _amber_to_red,
    "memory": _amber_to_red,
    "container": _amber_to_red,
    "guard": _amber_to_red,
    "kill": _kill,
    "queue": _stepped,
    "frozen": _stepped,
    "mount": _stepped,
    "temp": _stepped,
    "litter": _stepped,
    "docker": _stepped,
    "units": _units,
    "scan": _scan,
    "host-failed": _host,
    "home-alarm": _home,
    "home-alert": _home,
    "cost-over": _cost,
    "credit-over": _credit,
    "secret-missing": _secret,
    "secret-expired": _secret,
    "secret-refused": _secret,
    "secret-soon": _secret,
    "vault-expired": _secret,
    "vault-soon": _secret,
    "vault-disabled": _secret,
    "vault-apart": _secret,
    "account-full": _account,
    "family-over": _family,
    "post-overdue": _post_late,
    "post-today": _post_today,
    "dbx-live": _dbx_live,
    "yt-comments": _yt_comments,
    # Livestreams (2026-12-10): back when a task it did not have is open on the stream.
    **dict.fromkeys(("stream-empty", "stream-tasks"), git_issues.worse),
    # Shorts to link (2026-12-10): back when another Short of that episode is ready.
    "studio-link": git_issues.worse,
    # Shorts review (2026-12-19): back when another clip of the stream needs the owner.
    "shorts-review": git_issues.worse,
    # Blog posts (2026-12-31): back when another post waits, or an answer failed.
    "blog-post": git_issues.worse,
    # GitHub issues (2026-12-09): one comparator for every kind, so a tier change keeps the record.
    **dict.fromkeys(git_issues.KINDS, git_issues.worse),
    # From the community (2026-12-10): back only when they write again, not when it turns red.
    **dict.fromkeys(community_issues.KINDS, community_issues.worse),
}

_SECRET_BACK = "it expires, goes missing or is refused, or its date moves"

#: The dialog's "Comes back if ..." words, by kind.
BACK_IF = {
    "pr-failing": "a new commit still fails, another check fails, or it starts to conflict",
    "pr-ready": "a new commit is pushed",
    "pr-update": "a new commit is pushed, or it becomes blocked",
    "alerts-fix": "an alert not in this set appears, or one gets more severe",
    "alerts-stuck": "another alert gets stuck",
    "branch": "someone pushes to it",
    "sweep": "a later run also fails or runs late",
    "account": "the error changes",
    "repo-error": "the error changes",
    "home-alarm": "it turns critical",
    "home-alert": "it turns critical",
    "heat": "it turns red",
    "cpu": "it turns red",
    "memory": "it turns red",
    "container": "it turns red",
    "guard": "it turns red",
    "kill": "another render is stopped",
    "queue": "the wait doubles",
    "frozen": "twice as many are frozen",
    "mount": "it turns red or fills another 5 points",
    "temp": "it turns red or the pile doubles again",
    "litter": "it turns red or the pile doubles again",
    "docker": "it turns red or the pile doubles again",
    "units": "another unit fails",
    "scan": "the scan problem changes from stopped early to late, or the other way",
    "host-failed": "a newer failure is reported",
    "cost-over": "a new period goes over, or something else goes over",
    "credit-over": "a new credit period is used up too",
    "secret-missing": _SECRET_BACK,
    "secret-expired": _SECRET_BACK,
    "secret-refused": _SECRET_BACK,
    "secret-soon": _SECRET_BACK,
    "vault-expired": _SECRET_BACK,
    "vault-soon": _SECRET_BACK,
    "vault-disabled": _SECRET_BACK,
    "vault-apart": _SECRET_BACK,
    "account-full": "the next weekly window fills too",
    "family-over": "it is over the flag again on another day",
    "post-overdue": "it is 3 days late, or a week late",
    "post-today": "its time moves",
    "dbx-live": "a send to the tracker fails",
    "yt-comments": "a new comment comes in",
    **dict.fromkeys(("stream-empty", "stream-tasks"), "something new is open on that stream"),
    "studio-link": "another Short of that episode is ready to link",
    "shorts-review": "another Short of that stream needs you, or its publish fails",
    "blog-post": "another post waits, an answer fails, or one goes out within a day",
    **dict.fromkeys(git_issues.KINDS, git_issues.BACK_IF),
    **dict.fromkeys(community_issues.KINDS, community_issues.BACK_IF),
}


def _add_area(area: areas.Area) -> None:
    COMPARATORS.update(dict.fromkeys(area.kinds, area.worse))
    BACK_IF.update(dict.fromkeys(area.kinds, area.back_if))


areas.on_area(_add_area)


def dismissible(kind: str) -> bool:
    return kind in COMPARATORS


def worse(kind: str, dismissed: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    """Why *now* is worse than the *dismissed* state of the same item, or ``None``.

    Better never resurfaces: fixing two of five alerts keeps the other three hidden. The states
    hold no timestamp, "ago" text or ticking counter, so time text never matters.
    """
    compare = COMPARATORS.get(kind)
    return compare(dismissed, now) if compare else None


# ── records ───────────────────────────────────────────────────────────────────


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(text: Any) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def expiry_of(tone: str, at: datetime) -> datetime:
    return at + timedelta(days=EXPIRY_DAYS.get(tone, EXPIRY_DAYS["review"]))


def returns_at(item: Mapping[str, Any], at: datetime) -> datetime:
    """When *item* comes back if it is dismissed at *at*: an area's item on the day it changes,
    anything else after its tone's days, and an urgent one of an area no later than that change.
    The row's label and the stored record both use this."""
    change, expiry = None, expiry_of(item["tone"], at)
    kind = item.get("kind")
    if area := next((a for a in areas.registered() if kind in a.kinds), None):
        try:
            change = area.changes_at(item, at)
        except Exception as exc:  # noqa: BLE001 (the tone's days, as for any other item)
            _logger.warning("attention: %s gave no return date (%s)", area.id, type(exc).__name__)
    if change is None:
        return expiry
    return min(change, expiry) if item["tone"] == "urgent" else change


def judge(
    record: Mapping[str, Any], kind: str, state: Mapping[str, Any], now: datetime
) -> tuple[bool, str | None]:
    """(still hidden, why it came back) for a dismissed item seen with *state* at *now*."""
    expires = parse(record.get("expires_at"))
    if expires is not None and now >= expires:
        at = parse(record.get("at"))
        days = (expires - at).days if at is not None else EXPIRY_DAYS["review"]
        if areas.by_id(record.get("source")):
            # Its record ends on the day it changes, and that is the reason to give.
            why = worse(kind, record.get("state") or {}, state)
            return False, why or f"{days} days passed"
        return False, f"{days} days passed"
    why = worse(kind, record.get("state") or {}, state)
    return (why is None), why


#: The snooze choices a page sends (2026-12-15): each id names the slot, not the menu word, so a
#: menu drawn at 10:59 and pressed at 11:01 still gets the 1:00 PM it showed.
SNOOZE_CHOICES = (
    "today_1pm",
    "today_6pm",
    "tomorrow_am",
    "tomorrow_pm",
    "weekend",
    "next_monday",
    "next_tuesday",
    "pick",
)
#: Older pages and a rollback still send these; they keep their old meaning.
LEGACY_SNOOZE_CHOICES = ("tomorrow", "monday", "week")
SNOOZE_HOUR = 9
CODE_SNOOZE_TIME = "attention_snooze_time"
CODE_SNOOZE_PAST = "attention_snooze_past"
#: ``at`` must be at least this far ahead and at most this far.
PICK_MIN = timedelta(seconds=60)
PICK_MAX = timedelta(days=366)
_AT_MAX_CHARS = 40
_SLOTS = {
    "today_1pm": (13, "Later today 1:00 PM"),
    "today_6pm": (18, "Later today 6:00 PM"),
}


class SnoozeRefused(Exception):
    """A snooze choice the server will not take: 422 for a malformed one, 409 for a slot that
    has passed. The route answers it through ``_error`` (status, code, message)."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def is_snooze(record: Mapping[str, Any]) -> bool:
    return record.get("kind") == "snooze"


def _local(day: Any, hour: int, zone: ZoneInfo) -> datetime:
    return datetime(day.year, day.month, day.day, hour, 0, tzinfo=zone).astimezone(UTC)


def snooze_until(choice: str, now: datetime, tz: str | None = None) -> datetime:
    """When a snooze of *choice* ends, as a UTC instant (every choice but ``pick``).

    ``tomorrow`` and ``tomorrow_am`` are 09:00 the next day, ``tomorrow_pm`` 13:00; ``monday`` and
    ``next_monday`` are 09:00 on the next Monday (a week away when today is Monday, and
    ``next_monday`` also skips a Monday that is tomorrow, as My Task does), ``next_tuesday`` the
    day after that; ``weekend`` is Saturday 09:00; ``today_1pm`` and ``today_6pm`` are today at
    13:00 and 18:00; all on the home clock (``AE_TASK_STORE_TZ``, read the way ``secret_alerts``
    reads it). ``week`` is seven days from now. Presets never land in a DST gap.

    :raises ValueError: for a choice that is not a preset (``pick`` included).
    """
    if choice == "week":
        return now + timedelta(days=7)
    known = (*SNOOZE_CHOICES, *LEGACY_SNOOZE_CHOICES)
    if choice not in known or choice == "pick":
        raise ValueError(f"snooze until one of: {', '.join(known)}")
    zone = ZoneInfo(tz or taskstore.Settings.from_env().tz)
    today = now.astimezone(zone).date()
    if choice in ("tomorrow", "tomorrow_am"):
        return _local(today + timedelta(days=1), SNOOZE_HOUR, zone)
    if choice == "tomorrow_pm":
        return _local(today + timedelta(days=1), 13, zone)
    if choice in _SLOTS:
        return _local(today, _SLOTS[choice][0], zone)
    if choice == "weekend":
        return _local(today + timedelta(days=5 - today.weekday()), SNOOZE_HOUR, zone)
    days = 7 - today.weekday()
    if choice != "monday" and days == 1:
        days += 7  # Sunday: Monday is tomorrow, so the "next" one is the week after
    if choice == "next_tuesday":
        days += 1
    return _local(today + timedelta(days=days), SNOOZE_HOUR, zone)


def _time_refusal(message: str) -> SnoozeRefused:
    return SnoozeRefused(422, CODE_SNOOZE_TIME, message)


def _parse_at(at: Any, now: datetime, zone: ZoneInfo) -> datetime:
    """The picked instant in UTC. Strict on purpose: :func:`parse` accepts naive text."""
    if at is None:
        raise _time_refusal(
            "Pick a date needs at: a time with a UTC offset, such as 2026-12-31T17:00:00Z."
        )
    stamp = "at must be an ISO 8601 time such as 2026-12-31T17:00:00Z; got "
    if not isinstance(at, str) or len(at) > _AT_MAX_CHARS:
        raise _time_refusal(f"{stamp}{repr(at)[:_AT_MAX_CHARS]}.")
    try:
        value = datetime.fromisoformat(at)
    except ValueError:
        raise _time_refusal(f"{stamp}{repr(at)[:_AT_MAX_CHARS]}.") from None
    if value.utcoffset() is None:
        raise _time_refusal(
            "at has no UTC offset; add Z or an offset such as -08:00, so the time is not guessed."
        )
    try:
        value = value.astimezone(UTC)
    except (OverflowError, ValueError):
        raise _time_refusal(f"{stamp}{repr(at)[:_AT_MAX_CHARS]}.") from None
    if value < now + PICK_MIN:
        raise _time_refusal("Pick a time at least a minute from now.")
    if value > now + PICK_MAX:
        limit = (now + PICK_MAX).astimezone(zone).date().isoformat()
        raise _time_refusal(f"Pick a time within a year (before {limit}).")
    return value


def resolve_snooze(choice: str, at: Any, now: datetime, tz: str | None = None) -> datetime:
    """The one entry both snooze routes use: *choice* (and *at* for ``pick``) to a UTC instant.

    :raises SnoozeRefused: 422 for an unknown choice or a bad ``at``; 409 when ``today_1pm``,
        ``today_6pm`` or ``weekend`` has already passed on the home clock.
    """
    known = (*SNOOZE_CHOICES, *LEGACY_SNOOZE_CHOICES)
    if choice not in known:
        raise _time_refusal(
            f"until must be one of: {', '.join(SNOOZE_CHOICES)} (older pages may still send "
            "tomorrow, monday or week)."
        )
    zone = ZoneInfo(tz or taskstore.Settings.from_env().tz)
    if choice == "pick":
        return _parse_at(at, now, zone)
    if at is not None:
        raise _time_refusal("at goes only with until pick; drop at or send pick.")
    until = snooze_until(choice, now, tz)
    if choice in _SLOTS and until < now + PICK_MIN:
        raise SnoozeRefused(
            409,
            CODE_SNOOZE_PAST,
            f"{_SLOTS[choice][1]} has already passed on the home clock; pick another time.",
        )
    if choice == "weekend" and now.astimezone(zone).weekday() >= 5:
        raise SnoozeRefused(
            409,
            CODE_SNOOZE_PAST,
            "This weekend has already passed on the home clock; pick another time.",
        )
    return until


def judge_snooze(
    record: Mapping[str, Any], kind: str, state: Mapping[str, Any], now: datetime
) -> tuple[bool, str | None]:
    """(still hidden, why it came back) for a snoozed item seen with *state* at *now*."""
    until = parse(record.get("until"))
    if until is None or now >= until:
        return False, "the snooze ended"
    why = worse(kind, record.get("state") or {}, state)
    return (why is None), why


def clean_reason(source: str, reason: str | None) -> str:
    """*reason* as it may be stored, or :class:`ReasonRefused`."""
    text = " ".join((reason or "").split())
    if source == "box":
        if text and text not in BOX_REASONS:
            raise ReasonRefused(
                "A Box health reason must be one of: " + ", ".join(BOX_REASONS) + "."
            )
        return text
    if len(text) > REASON_MAX:
        raise ReasonRefused(f"The reason is {len(text)} characters; the limit is {REASON_MAX}.")
    return text


def dismissal_record(
    source: str,
    scope: str,
    tone: str,
    state: Mapping[str, Any],
    reason: str,
    now: datetime,
    expires: datetime | None = None,
) -> dict[str, Any]:
    """A dismissal until *expires* (:func:`returns_at`), else for its tone's days."""
    return {
        "source": source,
        "scope": scope,
        "tone": tone,
        "state": dict(state),
        "reason": reason,
        "at": iso(now),
        "expires_at": iso(expires or expiry_of(tone, now)),
        "absent_at": None,
    }


def snooze_record(
    source: str,
    scope: str,
    tone: str,
    state: Mapping[str, Any],
    until: datetime,
    now: datetime,
) -> dict[str, Any]:
    """A snooze record: the dismissal's fields plus ``kind`` and ``until`` (``expires_at`` is the
    same instant, so the eviction order and the tidy treat it like any other record)."""
    return {
        "kind": "snooze",
        "source": source,
        "scope": scope,
        "tone": tone,
        "state": dict(state),
        "reason": "",
        "at": iso(now),
        "until": iso(until),
        "expires_at": iso(until),
        "absent_at": None,
    }


@dataclass
class Snapshot:
    """What the file held when it was read."""

    ok: bool
    people: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)

    def mine(self, login: str) -> dict[str, dict[str, Any]]:
        return self.people.get(login, {})


def _atomic_write(path: Path, text: str) -> None:
    tmp: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".ae-attention-", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except OSError:
        if tmp is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
        raise


def _path_from_env() -> Path | None:
    raw = os.environ.get(FILE_ENV)
    if raw is not None:
        return Path(raw.strip()) if raw.strip() else None
    return DATA_DIR / FILE_NAME if DATA_DIR.is_dir() else None


class DismissalStore:
    """The dismissals file (memory only without a path)."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._memory: dict[str, dict[str, dict[str, Any]]] = {}
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None

    def _guard(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock, self._lock_loop = asyncio.Lock(), loop
        return self._lock

    def _read(self) -> Snapshot:
        if self._path is None:
            return Snapshot(True, json.loads(json.dumps(self._memory)))
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return Snapshot(True)
        except OSError:
            return Snapshot(False)
        if not text.strip():
            return Snapshot(True)
        try:
            body = json.loads(text)
            people = body["people"]
            if not isinstance(people, dict) or not all(
                isinstance(rows, dict) and all(isinstance(r, dict) for r in rows.values())
                for rows in people.values()
            ):
                return Snapshot(False)
        except (ValueError, KeyError, TypeError):
            return Snapshot(False)
        return Snapshot(True, people)

    def _write(self, people: dict[str, dict[str, dict[str, Any]]]) -> None:
        if self._path is None:
            self._memory = people
            return
        _atomic_write(
            self._path, json.dumps({"version": VERSION, "people": people}, separators=(",", ":"))
        )

    async def snapshot(self) -> Snapshot:
        """The file as it is now (no lock: a write is one atomic replace)."""
        return await asyncio.to_thread(self._read)

    async def _edit(self, change: Callable[[dict[str, dict[str, dict[str, Any]]]], Any]) -> Any:
        async with self._guard():
            current = await asyncio.to_thread(self._read)
            if not current.ok:
                raise DismissalsUnreadable(
                    "The dismissals file cannot be read, so nothing was saved. Fix or remove "
                    f"the file named by {FILE_ENV} on the server, then try again."
                )
            result = change(current.people)
            await asyncio.to_thread(self._write, current.people)
            return result

    async def dismiss(
        self,
        login: str,
        item_id: str,
        *,
        source: str,
        scope: str,
        tone: str,
        state: Mapping[str, Any],
        reason: str,
        now: datetime,
        expires: datetime | None = None,
    ) -> dict[str, Any]:
        """Hide *item_id* for *login*; replaces an older record of the same item."""
        record = dismissal_record(source, scope, tone, state, reason, now, expires)

        def change(people: dict[str, dict[str, dict[str, Any]]]) -> dict[str, Any]:
            rows = people.setdefault(login, {})
            rows[item_id] = record
            _evict(rows, now, keep=item_id)
            return record

        return await self._edit(change)

    async def snooze(
        self,
        login: str,
        item_id: str,
        *,
        source: str,
        scope: str,
        tone: str,
        state: Mapping[str, Any],
        until: datetime,
        now: datetime,
    ) -> dict[str, Any]:
        """Hide *item_id* for *login* until *until*; replaces a dismissal or snooze of it."""
        record = snooze_record(source, scope, tone, state, until, now)

        def change(people: dict[str, dict[str, dict[str, Any]]]) -> dict[str, Any]:
            rows = people.setdefault(login, {})
            rows[item_id] = record
            _evict(rows, now, keep=item_id)
            return record

        return await self._edit(change)

    async def put_many(
        self, login: str, records: Mapping[str, Mapping[str, Any]], now: datetime
    ) -> None:
        """Write several dismissal or snooze records for *login* in one locked write."""

        def change(people: dict[str, dict[str, dict[str, Any]]]) -> None:
            rows = people.setdefault(login, {})
            for item_id, record in records.items():
                rows[item_id] = dict(record)
            for item_id in records:
                _evict(rows, now, keep=item_id)

        await self._edit(change)

    async def wake(self, login: str, item_id: str) -> bool:
        """End a snooze early; ``False`` when *item_id* is not snoozed by *login*."""

        def change(people: dict[str, dict[str, dict[str, Any]]]) -> bool:
            rows = people.get(login, {})
            record = rows.get(item_id)
            if record is None or not is_snooze(record):
                return False
            del rows[item_id]
            if not rows:
                people.pop(login, None)
            return True

        return await self._edit(change)

    async def restore(self, login: str, item_id: str) -> bool:
        """Show *item_id* again for *login*; ``False`` if it is not dismissed (not a snooze)."""

        def change(people: dict[str, dict[str, dict[str, Any]]]) -> bool:
            rows = people.get(login, {})
            # A snooze is ended by Wake, never by Restore (which answers "not dismissed").
            record = rows.get(item_id)
            found = record is not None and not is_snooze(record)
            if found:
                del rows[item_id]
            if not rows:
                people.pop(login, None)
            return found

        return await self._edit(change)

    async def tidy(
        self, now: datetime, present: set[str], clean_scopes: set[str]
    ) -> dict[str, int]:
        """Run the absent-item clock over every person's records.

        :param present: Ids of every item any source lists now.
        :param clean_scopes: Scopes that read fresh, clean and uncapped just now. Only an item
            missing from one of those counts as absent; a record whose scope did not read
            cleanly has its clock reset, because nothing in that scope reads as absent.
        :returns: Counts: ``started``, ``cleared``, ``reset``, ``dropped``.
        """
        counts = {"started": 0, "cleared": 0, "reset": 0, "dropped": 0}

        def change(people: dict[str, dict[str, dict[str, Any]]]) -> None:
            for login in list(people):
                rows = people[login]
                for item_id in list(rows):
                    record = rows[item_id]
                    absent = parse(record.get("absent_at"))
                    # A hidden repository lists nothing: its records never count as absent.
                    if item_id in present or owner_only.hides_id(item_id):
                        if record.get("absent_at") is not None:
                            record["absent_at"] = None
                            counts["cleared"] += 1
                    elif record.get("scope") in clean_scopes:
                        if absent is None:
                            record["absent_at"] = iso(now)
                            counts["started"] += 1
                        elif now - absent >= timedelta(hours=ABSENT_HOURS):
                            del rows[item_id]
                            counts["dropped"] += 1
                    elif record.get("absent_at") is not None:
                        record["absent_at"] = None
                        counts["reset"] += 1
                if not rows:
                    del people[login]

        await self._edit(change)
        return counts


def _evict(rows: dict[str, dict[str, Any]], now: datetime, *, keep: str) -> None:
    """Hold *rows* to :data:`CAP`: expired and absent records first, then the oldest."""
    if len(rows) <= CAP:
        return

    def rank(item: tuple[str, dict[str, Any]]) -> tuple[int, str]:
        record = item[1]
        expires = parse(record.get("expires_at"))
        spent = (expires is not None and now >= expires) or record.get("absent_at") is not None
        return (0 if spent else 1, str(record.get("at") or ""))

    for item_id, _ in sorted((i for i in rows.items() if i[0] != keep), key=rank):
        if len(rows) <= CAP:
            break
        del rows[item_id]


_store: DismissalStore | None = None


def store() -> DismissalStore:
    """The process-wide store, built from the environment on first use."""
    global _store
    if _store is None:
        _store = DismissalStore(_path_from_env())
    return _store


def reset_store(replacement: DismissalStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment)."""
    global _store
    _store = replacement
