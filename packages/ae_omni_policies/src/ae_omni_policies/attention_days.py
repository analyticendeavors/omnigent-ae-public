"""The last seven days of the Needs you log, for the Activity tab's line of time (2026-12-23).

``GET /attention/done`` sends seven days in one answer and cuts it to the bridge's size, so in a
busy week the tab stopped after three days and what people did never showed at all. Here the same
log is read in three small answers instead:

* :func:`counts`: per day, how many things left the list (by source), how often anything left, and
  how many actions the viewer and other people took. It always fits.
* :func:`day_rows`: the things of one day, one row per thing, newest first.
* :func:`action_rows`: what people did in the seven days, one row per action, newest first.

The last two are cut to :data:`git_center.SIZE_BUDGET` and say so: ``total``, and ``more`` for the
rows left out. ``oldest=<more>`` asks for exactly those. They also name the list they were cut from
(``rev``): a thing that leaves again between two reads moves from the old end to the top, where no
follow-up read sees it, so a reader whose ``rev`` changed starts the list again.

A *thing* is a pull request whatever its kind (behind, failing and ready are one row), and any
other item by its id. A day is a calendar day in the viewer's own time zone, so the days a clock
changes have 23 or 25 hours and still hold what happened on them.

Everything is counted after the viewer rules, never before: a source the caller may not read, a
personal Git item of somebody else and an assignment a box admin may not see are in no row and in
no number. The functions only read a :class:`attention_log.Snapshot`; ``router.py`` finds the
viewer, reads the file and says "unknown" when it cannot be read.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from . import attention, attention_log, git_center

#: Days the Activity tab shows, today included.
WINDOW_DAYS = 7
#: The kinds one pull request moves between; they are one thing.
PR_KINDS = ("pr-ready", "pr-failing", "pr-update")
#: ``git:<kind>:<owner/name>#<n>``, or ``git-mine:<login>:<kind>:...`` for a personal one.
#: A long subject is cut to ``<start>~<hash of the whole>`` (``git_center._subject``), the same for
#: every kind of one pull request, so it groups by that; two that share only the start differ.
_PR_ID = re.compile(
    rf"^(git|git-mine:[^:]+):(?:{'|'.join(PR_KINDS)}):(.+(?:#\d+|~[0-9a-f]{{8}}))$"
)
_PERSONAL = "git-mine"

#: What a person did to an item, as the Activity tab lists it.
ACTION_WHAT = (
    "dismissed",
    "snoozed",
    "woke",
    "restored",
    "chat-started",
    "assigned",
    "unassigned",
)
ASSIGN_EVENTS = ("assigned", "unassigned")


def zone_of(name: str | None) -> tuple[tzinfo, str]:
    """The time zone called *name* and the name used: UTC when it is missing or unknown."""
    if name:
        try:
            return ZoneInfo(name), name
        except (ValueError, OSError, LookupError):
            pass  # not a zone, a folder of zones, or a path
    return UTC, "UTC"


def window(now: datetime, tz: tzinfo) -> list[str]:
    """The seven days the tab shows, newest first, as ``YYYY-MM-DD`` in *tz*."""
    today = now.astimezone(tz).date()
    return [(today - timedelta(days=n)).isoformat() for n in range(WINDOW_DAYS)]


def _day_of(moment: datetime, tz: tzinfo) -> str:
    return moment.astimezone(tz).date().isoformat()


def thing_of(item_id: str) -> str:
    """The key of the thing *item_id* is about: one for all kinds of a pull request."""
    found = _PR_ID.match(item_id)
    return f"{found[1]}:pr:{found[2]}" if found else item_id


def _own_id(key: str, login: str) -> str | None:
    """The item id behind a log key, or ``None`` for a personal Git item that is not *login*'s.

    A personal item whose key names no login is nobody's, so it is left out too."""
    if "|" in key and key.split("|", 1)[1].startswith(f"{_PERSONAL}:"):
        owner, item_id = key.split("|", 1)
        return item_id if owner == login else None
    return None if key.startswith(f"{_PERSONAL}:") else key


def person_events(
    snap: attention_log.Snapshot, login: str, sources: Iterable[str], *, assignments: bool
) -> Iterator[tuple[str, str, datetime, dict[str, Any]]]:
    """``(item id, source, time, event)`` for every action the viewer may see, in file order.

    :param assignments: False for a box admin, who never reads who an item was given to.
    """
    allowed = frozenset(sources)
    for key in snap.items:
        item_id = _own_id(key, login)
        if item_id is None:
            continue
        source = item_id.split(":", 1)[0]
        if source not in allowed:
            continue
        for event in snap.with_chats(key):
            what, at = event.get("what"), attention_log.parse(event.get("at"))
            if what not in ACTION_WHAT or at is None:
                continue
            if not assignments and what in ASSIGN_EVENTS:
                continue
            yield item_id, source, at, event


def _actions(
    snap: attention_log.Snapshot,
    login: str,
    sources: Iterable[str],
    now: datetime,
    *,
    assignments: bool,
) -> Iterator[tuple[str, str, datetime, dict[str, Any]]]:
    """:func:`person_events` up to now, without what the server did itself (an assignment it ended
    because the item left): that is no person's action, and the item's own history says it."""
    for found in person_events(snap, login, sources, assignments=assignments):
        if found[2] <= now and found[3].get("by") != attention_log.SYSTEM:
            yield found


def _done(
    snap: attention_log.Snapshot, login: str, sources: Iterable[str], tz: tzinfo
) -> Iterator[tuple[str, str, datetime, dict[str, Any]]]:
    """``(day, item id, time, row)`` for every Done row the viewer may see. A row without a
    readable time belongs to no day and is left out."""
    allowed = frozenset(sources)
    for row in snap.done:
        at = attention_log.parse(row.get("done_at"))
        item_id = _own_id(str(row.get("id") or ""), login)
        if at is None or not item_id or row.get("source") not in allowed:
            continue
        yield _day_of(at, tz), item_id, at, row


def counts(
    snap: attention_log.Snapshot,
    login: str,
    sources: Iterable[str],
    now: datetime,
    tz: tzinfo,
    *,
    assignments: bool,
) -> list[dict[str, Any]]:
    """One entry per day, newest first, the empty ones too: ``{day, things, left, you, others}``.

    ``things`` maps a source to its things that left that day (one thing, one count), ``left`` is
    how often anything left, which moves when a thing leaves again and its count does not."""
    days: dict[str, dict[str, Any]] = {
        day: {"day": day, "things": {}, "left": 0, "you": 0, "others": 0}
        for day in window(now, tz)
    }
    seen: set[tuple[str, str]] = set()
    for day, item_id, _at, row in _done(snap, login, sources, tz):
        entry = days.get(day)
        if entry is None:
            continue
        entry["left"] += 1
        mark = (day, thing_of(item_id))
        if mark not in seen:
            seen.add(mark)
            source = row["source"]
            entry["things"][source] = entry["things"].get(source, 0) + 1
    for _id, _source, at, event in _actions(snap, login, sources, now, assignments=assignments):
        entry = days.get(_day_of(at, tz))
        if entry is not None:
            entry["you" if event.get("by") == login else "others"] += 1
    return list(days.values())


def _ids_of(snap: attention_log.Snapshot, login: str, newest: str, known: Iterable[str]) -> dict:
    """``{"ids": [...]}`` when the thing has a history under more than one id, else nothing.

    A pull request that was dismissed as blocked and left as ready has both histories; the page
    shows them as one. Only ids with a row in the log are named, so reading one asks no source."""
    found = _PR_ID.match(newest)
    ids = {newest, *known}
    if found:
        for kind in PR_KINDS:
            item_id = f"{found[1]}:{kind}:{found[2]}"
            if attention_log.key_for(item_id, login) in snap.items:
                ids.add(item_id)
    return {"ids": sorted(ids)} if len(ids) > 1 else {}


def day_rows(
    snap: attention_log.Snapshot,
    login: str,
    sources: Iterable[str],
    day: date,
    tz: tzinfo,
) -> list[dict[str, Any]]:
    """The things that left on *day*, one row each, the one that left last first: ``{id, source,
    kind, title, times, first_at, last_at, ids?}``. Kind and title are the newest."""
    wanted = day.isoformat()
    groups: dict[str, dict[str, Any]] = {}
    for found_day, item_id, at, row in _done(snap, login, sources, tz):
        if found_day != wanted:
            continue
        group = groups.setdefault(
            thing_of(item_id), {"times": 0, "first": at, "last": at, "row": row, "ids": set()}
        )
        group["times"] += 1
        group["ids"].add(item_id)
        group["first"] = min(group["first"], at)
        if at >= group["last"]:
            group["last"], group["row"], group["id"] = at, row, item_id
    ordered = sorted(groups.items(), key=lambda kv: (kv[1]["last"], kv[0]), reverse=True)
    return [
        {
            "id": group["id"],
            "source": group["row"]["source"],
            "kind": group["row"].get("kind"),
            "title": group["row"].get("title") or "",
            "times": group["times"],
            "first_at": attention_log.iso(group["first"]),
            "last_at": attention_log.iso(group["last"]),
            **_ids_of(snap, login, group["id"], group["ids"]),
        }
        for _key, group in ordered
    ]


def _titles(snap: attention_log.Snapshot) -> dict[str, str]:
    """Item id and thing to the title the log kept: a dismissal has none of its own, and the pull
    request it was about may have left under another kind."""
    titles: dict[str, str] = {}
    rows = [(str(i), row) for i, row in snap.tracked.items()]
    rows += [(str(row.get("id") or ""), row) for row in snap.done]
    for item_id, row in rows:
        if row.get("title"):
            titles[item_id] = titles[thing_of(item_id)] = str(row["title"])
    return titles


def action_rows(
    snap: attention_log.Snapshot,
    login: str,
    sources: Iterable[str],
    now: datetime,
    tz: tzinfo,
    *,
    assignments: bool,
) -> list[dict[str, Any]]:
    """What people did in the seven days, newest first: ``{id, source, what, at, by, mine, title,
    to?, chat?, ids?}``. ``chat`` is whatever the log holds; the route takes it off a row whose
    chat the viewer may not open."""
    days = frozenset(window(now, tz))
    titles = _titles(snap)
    out = [
        (
            at,
            item_id,
            {
                "id": item_id,
                "source": source,
                "what": event["what"],
                "at": event["at"],
                "by": event.get("by"),
                "mine": event.get("by") == login,
                "title": titles.get(item_id) or titles.get(thing_of(item_id), ""),
                **({"to": event["to"]} if event.get("to") else {}),
                **({"chat": event["chat"]} if event.get("chat") else {}),
                **_ids_of(snap, login, item_id, ()),
            },
        )
        for item_id, source, at, event in _actions(
            snap, login, sources, now, assignments=assignments
        )
        if _day_of(at, tz) in days
    ]
    out.sort(key=lambda found: (found[0], found[1], found[2]["what"]), reverse=True)
    return [row for _at, _id, row in out]


def fit(answer: Mapping[str, Any], rows: list[dict[str, Any]], oldest: int | None) -> dict:
    """*answer* with as many of *rows* (newest first) as the bridge takes, plus ``total``,
    ``more`` (the rows left out after these) and ``rev``, which changes whenever *rows* did.

    :param oldest: Only the last *oldest* rows, for the read that follows a cut one."""
    asked = rows if oldest is None else rows[max(0, len(rows) - oldest) :]
    newest = rows[0].get("last_at") or rows[0].get("at") if rows else ""
    rev = f"{len(rows)}:{sum(r.get('times', 1) for r in rows)}:{newest}"
    empty = {**answer, "rows": [], "total": len(rows), "more": len(rows), "rev": rev}
    room = git_center.SIZE_BUDGET - attention._units(empty)
    kept: list[dict[str, Any]] = []
    for row in asked:
        room -= attention._units(row) + 1
        if room < 0:
            break
        kept.append(row)
    return {**empty, "rows": kept, "more": len(asked) - len(kept)}


def fit_history(answer: Mapping[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
    """*answer* with the newest of *events* (oldest first) that the bridge takes, still oldest
    first, and ``more``: how many older ones were left out. One item can hold the log's whole
    2,000 events."""
    room = git_center.SIZE_BUDGET - attention._units({**answer, "events": [], "more": len(events)})
    kept = 0
    for event in reversed(events):
        room -= attention._units(event) + 1
        if room < 0:
            break
        kept += 1
    more = len(events) - kept
    return {**answer, "events": events[more:], "more": more}
