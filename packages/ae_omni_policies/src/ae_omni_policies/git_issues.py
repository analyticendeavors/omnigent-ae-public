"""GitHub issues in the Admin Center's Needs you list (2026-12-09; phase 2 adds row actions).

The Git card's load (:mod:`ae_omni_policies.git_center`) reads each company repo's open issues
in a second GraphQL call, only when the repo has any, and keeps :func:`parse`'s trimmed facts in
the row's ``_facts`` (never sent to the page). The body is read once, here, and dropped; only its
sha256 print stays, so an action (:mod:`ae_omni_policies.git_issue_actions`) can tell whether the
issue changed since the row was drawn.
:func:`needs` turns those facts into Needs you items for one viewer: the ``issues`` source in
:mod:`ae_omni_policies.attention`.

Ranking is one ordered table, :data:`RULES`: the first rule that matches an issue names its kind,
and the kind its tier (urgent, review, or hidden behind the "reports hidden" link). Body markers
count only from a trusted author (a bot, or a login in ``AE_GIT_ISSUE_PEOPLE``), so an outsider
on a public repo cannot make an issue urgent or claim a review box. No rule: review.

``AE_GIT_ISSUE_PEOPLE`` (the Git card's "Issue people" field) lists who issues are for, as
``github-login=Name=omnigent-login`` entries, comma separated. The first entry also owns an
unassigned issue a bot opened. Only issues assigned to a listed person, or to nobody, are
listed; with no entries every issue is listed and no name chip is shown. A viewer whose
OmniGent login is not listed counts every issue.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from ae_omni_policies import card_config

PEOPLE_ENV = "AE_GIT_ISSUE_PEOPLE"
#: The OmniGent login of the person ``AE_GITHUB_TOKEN`` belongs to (review fix, 2026-12-09). Read
#: from the server's environment only, never from a card field: the Issue people list is editable
#: by every admin, so it alone cannot say whose name the token writes in.
OWNER_ENV = "AE_GITHUB_TOKEN_OWNER"
#: Issues read per repo, newest update first; a repo with more is read in part (scope unclean).
MAX_ISSUES = 50
#: A body is cut to this before it is parsed (the tracker's is the longest, about 30 KB).
BODY_MAX = 64 * 1024
TITLE_MAX = 120
#: A stream slot this many days away or nearer (Pacific dates) with open tasks is urgent.
STREAM_DAYS = 3
PACIFIC = ZoneInfo("America/Los_Angeles")
#: Logins that count as a bot when GitHub does not say ``Bot`` (a machine user).
BOT_LOGINS = frozenset({"ae-automation-bot", "github-actions"})
#: Labels that say nothing about what an issue needs: skipped when ranking.
IGNORED_LABELS = frozenset({"automated", "automation"})

ISSUES_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    nameWithOwner
    issues(states: OPEN, first: 50, orderBy: {field: UPDATED_AT, direction: DESC}) {
      pageInfo { hasNextPage }
      nodes {
        number title url createdAt updatedAt
        author { __typename login }
        assignees(first: 10) { nodes { login } }
        labels(first: 20) { nodes { name } }
        body
      }
    }
  }
}
"""

#: Kind to tier. ``hidden`` items are listed under the "reports hidden" link and never counted.
TIERS: dict[str, str] = {
    "issue-hold": "urgent",
    "issue-sentinel": "urgent",
    "issue-stream": "urgent",
    "issue-checklist": "review",
    "issue-prune": "review",
    "issue-shorts": "review",
    "issue-review": "review",
    "issue-report": "hidden",
}
KINDS = tuple(TIERS)
_TIER_RANK = {"hidden": 0, "review": 1, "urgent": 2}
#: Order inside a tier (vote 4A, "by kind", 2026-12-09): the mockups list Shorts to approve, then
#: review checklists, then other reviews, then pruning; newest issue first within a kind.
_KIND_RANK = {
    kind: n
    for n, kind in enumerate(
        (
            "issue-hold",
            "issue-sentinel",
            "issue-stream",
            "issue-shorts",
            "issue-checklist",
            "issue-review",
            "issue-prune",
            "issue-report",
        )
    )
}

#: The table to edit: ``(match, kind)`` in order, first match wins. ``marker:<name>`` is an HTML
#: comment ``<!-- <name> ... -->`` alone on a line of the body of an issue from a trusted author;
#: ``label:<name>`` is a label. The tracker rule runs before ``needs-review``, which the tracker
#: also carries. A bot's body can quote outside text (a contact's name, a page title), so a marker
#: is believed only on a line of its own, only with the label its producer also sets (see
#: :data:`MARKER_LABELS`), and never ranks an issue lower than its labels alone would.
RULES: tuple[tuple[str, str], ...] = (
    ("marker:collab-review-checklist", "issue-checklist"),
    ("marker:automation-sentinel", "issue-sentinel"),
    ("label:youtube-guests", "issue-stream"),
    ("marker:tracker-last-updated", "issue-stream"),
    ("marker:youtube-geo-audit", "issue-report"),
    ("label:outbound-hold", "issue-hold"),
    ("label:outbound-health-error", "issue-hold"),
    ("label:automation-sentinel", "issue-sentinel"),
    ("label:hubspot-pruning", "issue-prune"),
    ("label:mailchimp-pruning", "issue-prune"),
    ("label:youtube-shorts", "issue-shorts"),
    ("label:youtube-review", "issue-shorts"),
    ("label:model-currency", "issue-review"),
    ("label:lead-enrichment", "issue-review"),
    ("label:needs-review", "issue-review"),
    ("label:parked", "issue-report"),
    ("label:digest", "issue-report"),
    ("label:diagram-tool", "issue-report"),
    ("label:content-freshness", "issue-report"),
    ("label:solution-freshness", "issue-report"),
    ("label:youtube-performance", "issue-report"),
    ("label:analytics-weekly", "issue-report"),
    # Bot weekly reports in two other repos (2026-12-09, phase 2 decision 5).
    ("label:architecture", "issue-report"),
    ("label:home-audit", "issue-report"),
)
_MARKERS = tuple(m.split(":", 1)[1] for m, _k in RULES if m.startswith("marker:"))
#: A marker whose producer also sets a label counts only on an issue carrying that label.
MARKER_LABELS: dict[str, str] = {
    "automation-sentinel": "automation-sentinel",
    "tracker-last-updated": "youtube-guests",
}
#: The review checklist block sits at the top of the body, above its marker line, within this
#: many lines; above the marker only headings, tick lines, an italic note and blank lines may sit.
CHECKLIST_LINES = 20

_CHECK_LINE = re.compile(r"^\s*[-*] \[([ xX])\] @([A-Za-z0-9-]+) reviewed\s*$", re.M)
_SLOT_LINE = re.compile(
    r"^\s*[-*] \[([ xX])\] [^\n]*"
    r"<!--\s*slot:([a-z]+)-(\d{4}-\d{2}-\d{2})\s+action:([a-z0-9-]+)\s*-->\s*$",
    re.M,
)
_RUN_LINK = re.compile(r"\[`?([^`\]\n]{1,120})`?\]\((https://github\.com/[^)\s]+)\)")
#: A run link's tail after ``.../actions/runs/``: the run id, then optionally ``/job/<id>`` or a
#: ``#fragment``; the link kept is trimmed back to the run.
_RUN_TAIL = re.compile(r"(\d+)(?:/job/\d+)?(?:#[^\s]*)?")
_CHECK_BLOCK_LINE = re.compile(
    r"^\s*(?:#{1,6}\s.*|[-*] \[[ xX]\] @[A-Za-z0-9-]+ reviewed|_.*)?\s*$"
)
_LAST_GOOD = re.compile(r"last success was (\d+)d ago")
_CLIP = re.compile(r"<!--\s*approve:([A-Za-z0-9_-]+)\s*-->")
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_TAIL = re.compile(r"\s+(?:—|--)\s+.*$")
_COUNTS = re.compile(r"\(([^()]{1,80})\)\s*$")

#: Run prune (phase 2): the hidden list a pruning report writes into its own body, one whole line
#: (the monthly Mailchimp and HubSpot pruning workflows write it; see :func:`prune_list`).
_PRUNE_LIST = re.compile(r"^<!-- prune-list v1 ([A-Za-z0-9+/]{1,200000}={0,2}) -->\r?$", re.M)
#: The pruning label to the list ``kind`` its report writes. ``execute=true`` with ``from_issue``
#: prunes only ids both in that list and in the run's own fresh list.
PRUNE_LABELS: dict[str, str] = {"mailchimp-pruning": "mailchimp", "hubspot-pruning": "hubspot"}

#: Approve (phase 2): the livestream-shorts box review issue, as the skill's ``box_digest.py``
#: writes it and ``publish_watch.py`` reads it. Every box line ends in an HTML comment id.
SHORTS_LABEL = "youtube-shorts"
_SHORTS_MARKER = re.compile(r"^<!-- box-shorts video=[A-Za-z0-9_-]+ channel=([a-z0-9-]+) -->")
_SHORTS_DRAWN_ONLY = "<!-- box-shorts-drawn-only -->"
_BOX = r"^\s*- \[( |x|X)\] "
_SHORTS_TITLE = re.compile(_BOX + r".*?<!-- title:([A-Za-z0-9_-]+):\d+ -->\s*$")
_SHORTS_APPROVE = re.compile(_BOX + r".*?<!-- approve:([A-Za-z0-9_-]+) -->\s*$")
_SHORTS_SPEAKERS = re.compile(_BOX + r".*?<!-- speakers:([A-Za-z0-9_-]+) -->\s*$")
_SHORTS_HOST = re.compile(_BOX + r".*?<!-- host:([a-z0-9-]+) -->\s*$")
_SHORTS_TREATMENT = re.compile(_BOX + r".*?<!-- treatment:([A-Za-z0-9_-]+):(drawn|plain) -->\s*$")
#: The publish watcher's ``MAX_APPROVED`` (its daily upload cap): more approved clips are refused.
SHORTS_MAX_ENV = "AE_SHORTS_MAX_APPROVED"
SHORTS_MAX_DEFAULT = 6
#: The host keys and channel codes the publish watcher knows (Git card fields, 2026-12-09).
#: Set, a ticked host or a channel outside its list means not ready; unset, any key of the shape.
SHORTS_HOSTS_ENV = "AE_SHORTS_HOSTS"
SHORTS_CHANNELS_ENV = "AE_SHORTS_CHANNELS"


def shorts_max_approved() -> int:
    """:data:`SHORTS_MAX_ENV` (the environment, else the Git card) as a whole number from 1 to
    100, else :data:`SHORTS_MAX_DEFAULT`."""
    raw = (card_config.value(SHORTS_MAX_ENV) or "").strip()
    return int(raw) if raw.isdigit() and 0 < int(raw) <= 100 else SHORTS_MAX_DEFAULT


def _shorts_keys(env_name: str) -> frozenset[str] | None:
    """The listed keys, lower-cased, or ``None`` when the setting is unset (loose match)."""
    keys = {k.strip().lower() for k in (card_config.value(env_name) or "").split(",")} - {""}
    return frozenset(keys) or None


@dataclass(frozen=True)
class Person:
    login: str
    name: str
    omni: str


def people(environ: Mapping[str, str] | None = None) -> list[Person]:
    """The configured people, in order; an entry without three parts is skipped."""
    out: list[Person] = []
    for entry in re.split(r"[,\n]", card_config.value(PEOPLE_ENV, environ) or ""):
        parts = [p.strip() for p in entry.split("=")]
        if len(parts) == 3 and all(parts):
            out.append(Person(parts[0], parts[1], parts[2]))
    return out


def _marker_line(name: str) -> re.Pattern[str]:
    """``<!-- name ... -->`` as a whole line; a marker quoted mid-line is not one."""
    return re.compile(r"^<!--\s*" + re.escape(name) + r"\b.*-->\s*$", re.M)


def checklist_marker(body: str) -> int | None:
    """Where the first whole-line review checklist marker starts in *body*, else ``None``."""
    m = _marker_line("collab-review-checklist").search(body)
    return None if m is None else m.start()


def checklist(body: str) -> dict[str, bool] | None:
    """The tick lines of the block above the first checklist marker line, or ``None`` when that
    block is not the producer's: the marker is missing or deep in the body, or something other than
    a heading, a tick line, an italic note or a blank line sits above it (outside text)."""
    at = checklist_marker(body)
    if at is None:
        return None
    above = body[:at].splitlines()
    if len(above) > CHECKLIST_LINES or not all(_CHECK_BLOCK_LINE.match(line) for line in above):
        return None
    return {c.group(2).lower(): c.group(1) != " " for c in _CHECK_LINE.finditer("\n".join(above))}


def prune_list(body: str, label: str) -> dict[str, int | None] | None:
    """``{"ids": n, "segments": n}`` from the body's one ``prune-list v1`` line, or ``None``.

    ``None`` unless the body names ``<!-- prune-list`` exactly once, on a whole line whose base64
    holds a JSON object with ``v`` 1 and the ``kind`` *label* writes (:data:`PRUNE_LABELS`), in
    one of the two forms the workflows write: inline (``ids``, a list of strings, plus
    ``segments`` for Mailchimp) or, for a big list, a reference (exactly ``run``, ``count`` and
    ``sha256``; the list itself is that run's artifact, added to the pruning workflows on
    2026-12-09). A reference says
    nothing of segments, so ``segments`` is ``None`` there. The workflow checks all of this again,
    and the artifact against the hash, before it prunes anything.
    """
    kind = PRUNE_LABELS.get(label)
    if kind is None or body.count("<!-- prune-list") != 1:
        return None
    found = _PRUNE_LIST.findall(body)
    if len(found) != 1:
        return None
    try:
        data = json.loads(base64.b64decode(found[0], validate=True))
    except (binascii.Error, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or type(data.get("v")) is not int or data["v"] != 1:
        return None
    if data.get("kind") != kind:
        return None
    if "ids" not in data:
        count, sha, run = data.get("count"), data.get("sha256"), data.get("run")
        if set(data) != {"v", "kind", "run", "count", "sha256"}:
            return None
        if type(run) is not int or run <= 0 or type(count) is not int or count < 0:
            return None
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
            return None
        return {"ids": count, "segments": None}
    if set(data) - {"v", "kind", "ids", *(["segments"] if kind == "mailchimp" else [])}:
        return None
    ids, segments = data["ids"], data.get("segments", [])
    if not isinstance(ids, list) or not all(isinstance(i, str) and i for i in ids):
        return None
    if not isinstance(segments, list):
        return None
    return {"ids": len(set(ids)), "segments": len(segments)}


def shorts_ready(body: str) -> int:
    """How many clips a ``/publish`` comment would publish now, or 0 when it would be refused.

    Mirrors what the livestream-shorts publish watcher requires of a drawn-only review issue
    (``box_digest.parse_issue`` and ``publish_watch``'s version rules): the box-shorts marker on
    the first line and the drawn-only line, exactly one Host ticked, at least one clip with
    Approve ticked, and every approved clip with exactly one title ticked, Who speaks is right
    ticked, and the drawn version chosen. A clip with version boxes needs exactly one ticked and
    that one Drawn; a clip without them needs its drawn section (its Who speaks line). Lines are
    read in the watcher's order and the last box of a kind wins, as there. Issues that are not
    drawn-only (a Plain cut to choose) are left to GitHub. More approved clips than
    :func:`shorts_max_approved`, or a channel or host box outside :data:`SHORTS_CHANNELS_ENV` and
    :data:`SHORTS_HOSTS_ENV` when those are set (the ticked host), are refused too.
    """
    lines = body.splitlines()
    marker = _SHORTS_MARKER.match(lines[0]) if lines else None
    if marker is None:
        return 0
    channels, known_hosts = _shorts_keys(SHORTS_CHANNELS_ENV), _shorts_keys(SHORTS_HOSTS_ENV)
    if channels is not None and marker.group(1) not in channels:
        return 0
    if not any(line.strip() == _SHORTS_DRAWN_ONLY for line in lines[:3]):
        return 0
    approved: dict[str, bool] = {}
    titles: dict[str, int] = {}
    speakers: dict[str, bool] = {}
    versions: dict[str, set[str]] = {}
    hosts = 0
    for line in lines:
        if m := _SHORTS_TREATMENT.match(line):
            ticked = versions.setdefault(m.group(2), set())
            if m.group(1) != " ":
                ticked.add(m.group(3))
        elif m := _SHORTS_SPEAKERS.match(line):
            speakers[m.group(2)] = m.group(1) != " "
        elif m := _SHORTS_HOST.match(line):
            if m.group(1) != " ":
                if known_hosts is not None and m.group(2) not in known_hosts:
                    return 0
                hosts += 1
        elif m := _SHORTS_TITLE.match(line):
            titles[m.group(2)] = titles.get(m.group(2), 0) + (m.group(1) != " ")
        elif m := _SHORTS_APPROVE.match(line):
            approved[m.group(2)] = m.group(1) != " "
    chosen = [c for c, ok in approved.items() if ok]
    if hosts != 1 or not chosen or len(chosen) > shorts_max_approved():
        return 0
    for c in chosen:
        if titles.get(c) != 1 or not speakers.get(c):
            return 0
        if c in versions and versions[c] != {"drawn"}:
            return 0
    return len(chosen)


def body_print(body: str) -> str:
    """The first 16 hex of the body's sha256: what an action checks the issue still says."""
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def _cut(text: Any, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def parse(node: Mapping[str, Any], repo: str) -> dict[str, Any] | None:
    """The facts one issue node is ranked on; the body is read here and dropped.

    Returns ``None`` for a node with no number. Markers, checklist boxes, slots, run links and
    clip counts are read whoever wrote the issue; :func:`needs` decides whether to believe them.
    A run link is kept only when it points at this same repo's Actions runs.
    """
    number = node.get("number")
    if not isinstance(number, int):
        return None
    body = str(node.get("body") or "")[:BODY_MAX]
    author = node.get("author") or {}
    login = str(author.get("login") or "")
    facts: dict[str, Any] = {
        "number": number,
        "title": _cut(node.get("title"), TITLE_MAX),
        "url": str(node.get("url") or f"https://github.com/{repo}/issues/{number}"),
        "created_at": node.get("createdAt"),
        "author": login,
        "bot": author.get("__typename") == "Bot" or login.lower() in BOT_LOGINS,
        # A GitHub App (github-actions[bot]) opened it, not a token's user: what Run prune needs.
        "app": author.get("__typename") == "Bot",
        "labels": sorted(
            {
                str(n.get("name") or "").lower()
                for n in (node.get("labels") or {}).get("nodes") or []
                if n
            }
            - {""}
        ),
        "assignees": [
            str(n.get("login"))
            for n in (node.get("assignees") or {}).get("nodes") or []
            if n and n.get("login")
        ],
        "markers": sorted(m for m in _MARKERS if _marker_line(m).search(body)),
        "body_fp": body_print(body),
    }
    if "collab-review-checklist" in facts["markers"]:
        boxes = checklist(body)
        if boxes is None:
            facts["markers"].remove("collab-review-checklist")
        else:
            facts["checklist"] = boxes
    slots: dict[str, dict[str, Any]] = {}
    # Slot lines are the livestream tracker's: read only on an issue with its label.
    for m in (
        _SLOT_LINE.finditer(body)
        if MARKER_LABELS["tracker-last-updated"] in facts["labels"]
        else ()
    ):
        ticked, show, day, action = m.group(1) != " ", m.group(2), m.group(3), m.group(4)
        slot = slots.setdefault(f"{show}-{day}", {"open": 0, "skip": False, "book": False})
        if action == "skip":
            slot["skip"] = slot["skip"] or ticked
        elif not ticked:
            slot["open"] += 1
            slot["book"] = slot["book"] or action == "book"
    if slots:
        facts["slots"] = slots
    if "automation-sentinel" in facts["labels"]:
        prefix = f"https://github.com/{repo}/actions/runs/"
        runs = []
        for m in _RUN_LINK.finditer(body):
            link = m.group(2)
            if not link.lower().startswith(prefix.lower()):
                continue
            tail = _RUN_TAIL.fullmatch(link[len(prefix) :])
            if tail:
                runs.append({"name": _cut(m.group(1), 80), "url": prefix + tail.group(1)})
        facts["runs"] = runs[:10]
        days = [int(d) for d in _LAST_GOOD.findall(body)]
        facts["failing_days"] = max(days) if days else None
    clips = sorted(set(_CLIP.findall(body)))
    if clips:
        facts["clips"] = len(clips)
    if SHORTS_LABEL in facts["labels"] and (ready := shorts_ready(body)):
        facts["shorts_ready"] = ready
    for label in PRUNE_LABELS:
        if label in facts["labels"] and (held := prune_list(body, label)) is not None:
            facts["prune"] = {"label": label, **held}
            break
    return facts


# ── ranking ──────────────────────────────────────────────────────────────────


def _trusted(issue: Mapping[str, Any], crew: Sequence[Person]) -> bool:
    login = str(issue.get("author") or "").lower()
    return bool(issue.get("bot")) or login in {p.login.lower() for p in crew}


def _first_rule(markers: set[str], labels: set[str]) -> str | None:
    for match, kind in RULES:
        how, _, name = match.partition(":")
        if (how == "marker" and name in markers) or (how == "label" and name in labels):
            return kind
    return None


def kind_of(issue: Mapping[str, Any], crew: Sequence[Person]) -> str:
    """The first :data:`RULES` match; no match (no label, or only unknown ones) is review.

    Markers count from a trusted author only, each with its producer's label when it has one, and
    a marker never ranks an issue below the tier a label rule gives it (an issue with no
    matching label, such as a geo audit, takes its marker's rank).
    """
    labels = set(issue.get("labels") or []) - IGNORED_LABELS
    markers = {
        m
        for m in (issue.get("markers") or [] if _trusted(issue, crew) else [])
        if m not in MARKER_LABELS or MARKER_LABELS[m] in labels
    }
    by_labels = _first_rule(set(), labels)
    kind = _first_rule(markers, labels) or "issue-review"
    if by_labels and _TIER_RANK[TIERS[kind]] < _TIER_RANK[TIERS[by_labels]]:
        return by_labels
    return kind


def _pacific_day(now: float) -> date:
    return datetime.fromtimestamp(now, UTC).astimezone(PACIFIC).date()


def due_slots(issue: Mapping[str, Any], now: float) -> list[str]:
    """Slot ids within :data:`STREAM_DAYS` days (today included) with open tasks and no skip."""
    today = _pacific_day(now)
    out = []
    for slot_id, slot in (issue.get("slots") or {}).items():
        try:
            day = date.fromisoformat(slot_id.split("-", 1)[1])
        except (IndexError, ValueError):
            continue
        if 0 <= (day - today).days <= STREAM_DAYS and slot.get("open") and not slot.get("skip"):
            out.append(slot_id)
    return sorted(out, key=lambda s: s.split("-", 1)[1])


def _stamp(iso: Any) -> float:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("nan")


def _open_for(issue: Mapping[str, Any], now: float) -> str:
    at = _stamp(issue.get("created_at"))
    if math.isnan(at):
        return "Open"
    days = max(0, int((now - at) // 86400))
    return "Open today" if days == 0 else f"Open {days} d"


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def clean_title(title: str) -> str:
    """GitHub's title without a trailing " — note" or " -- date", ISO dates as "Dec 7"."""
    text = _TAIL.sub("", title).strip() or title

    def short(m: re.Match[str]) -> str:
        try:
            day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return m.group(0)
        return f"{day:%b} {day.day}"

    return _cut(_ISO_DATE.sub(short, text), TITLE_MAX)


def _slot_title(slot_id: str, slot: Mapping[str, Any]) -> str:
    show, _, iso = slot_id.partition("-")
    try:
        day = date.fromisoformat(iso)
        when = f"{show.upper()} {day:%a %b} {day.day}"
    except ValueError:
        when = slot_id
    if slot.get("book"):
        return f"{when} has no guest"
    return f"{when}: {_plural(int(slot.get('open') or 0), 'task')} open"


def _days_to(slot_id: str, now: float) -> str:
    days = (date.fromisoformat(slot_id.split("-", 1)[1]) - _pacific_day(now)).days
    return "Today" if days == 0 else ("Tomorrow" if days == 1 else f"In {days} days")


def _names(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def viewer_person(viewer: str | None) -> Person | None:
    """The configured person whose OmniGent login is *viewer*, else ``None``."""
    return next((p for p in people() if viewer and p.omni.lower() == viewer.lower()), None)


def token_owner(environ: Mapping[str, str] | None = None) -> str:
    """:data:`OWNER_ENV` from the server's environment (never a card field), else ``""``."""
    return str((os.environ if environ is None else environ).get(OWNER_ENV) or "").strip()


def owner_person(viewer: str | None) -> Person | None:
    """*viewer*'s person when *viewer* is the token's owner (:data:`OWNER_ENV`), else ``None``.

    Mark reviewed and Approve write in the token's name, so they are offered and run only for
    that one OmniGent login, and then only when the token's ``GET /user`` login is the GitHub
    login the people list gives it (checked by the caller).
    """
    owner = token_owner()
    if not owner or not viewer or viewer.lower() != owner.lower():
        return None
    return viewer_person(viewer)


def wants_actor(overview: Mapping[str, Any], viewer: str | None) -> bool:
    """Whether :func:`needs` for *viewer* could offer Mark reviewed or Approve, which act as the
    server's GitHub account: only then is that account's login worth asking GitHub for."""
    if owner_person(viewer) is None:
        return False
    return any(
        "checklist" in issue or issue.get("shorts_ready")
        for repo in overview.get("repos") or []
        for issue in (repo.get("_facts") or {}).get("issues") or []
    )


def needs(
    overview: Mapping[str, Any],
    viewer: str | None,
    now: float,
    actor: str | None = None,
    *,
    skip: frozenset[str] = frozenset(),
    skip_streams: bool = False,
) -> list[dict[str, Any]]:
    """The issue items for *viewer* (an OmniGent login, or ``None`` for the background pass).

    Each item: ``{id, kind, tone, title, meta, url, state, scope, people, for_you, open_url,
    open_label, quiet, act}``; *people* only when :data:`PEOPLE_ENV` is set, and a row naming no
    one is for every viewer. *tone* is urgent or review; a hidden-tier item, or a review checklist
    the viewer already ticked, is review with ``quiet`` true (listed under the hidden link, never
    counted). The id carries no kind, so a tier change keeps a dismissal. *state* holds the
    tier and a ``grows`` set (failing workflows, due slots, clips, prune counts), never a time.

    *act* (phase 2) is the row's in-place action, only when the viewer may take it: ``{do,
    label, fp}`` plus ``confirm`` for Run prune (see :func:`_act`). *actor* is the GitHub login
    the server's token acts as; Mark reviewed and Approve are offered only to the viewer whose
    configured GitHub login it is, so nobody ticks or approves in someone else's name.

    *skip* holds the community ids (``community:<repo>#<n>``, lower case) of outside people's
    issues listed under From the community, so those are never listed twice; a team or bot issue
    stays here with its own kind even when the community block also lists a comment on it.

    *skip_streams* leaves out the livestream tracker's rows (``issue-stream``): while the
    Livestreams card is on, its own source carries them (2026-12-10).
    """
    crew = people()
    me = viewer_person(viewer)
    by_login = {p.login.lower(): p for p in crew}
    out: list[dict[str, Any]] = []
    for repo in overview.get("repos") or []:
        if repo.get("view_only") or repo.get("error"):
            continue
        name = str(repo.get("repo") or "")
        for issue in (repo.get("_facts") or {}).get("issues") or []:
            if skip and f"community:{name.lower()}#{issue.get('number')}" in skip:
                continue
            item = _item(issue, name, crew, me, by_login, now)
            if item is not None and not (skip_streams and item["kind"] == "issue-stream"):
                act = _act(issue, item, crew, me, actor)
                if act is not None:
                    item["act"] = act
                out.append(item)
    out.sort(
        key=lambda i: (
            -_TIER_RANK[i["state"]["tier"]],
            _KIND_RANK[i["kind"]],
            -int(i["state"]["number"]),
        )
    )
    return out


def _item(
    issue: Mapping[str, Any],
    repo: str,
    crew: Sequence[Person],
    me: Person | None,
    by_login: Mapping[str, Person],
    now: float,
) -> dict[str, Any] | None:
    assigned = [by_login[a.lower()] for a in issue.get("assignees") or [] if a.lower() in by_login]
    if crew and issue.get("assignees") and not assigned:
        return None  # assigned only to people the list is not for
    kind = kind_of(issue, crew)
    tier = TIERS[kind]
    names = {p.name for p in assigned}
    if not names and issue.get("bot") and crew:
        names.add(crew[0].name)
    number = int(issue["number"])
    title = clean_title(str(issue.get("title") or ""))
    fact = _open_for(issue, now)
    grows: list[str] = []
    open_url, open_label = str(issue.get("url") or ""), "Open issue"
    quiet = False
    if kind == "issue-sentinel":
        runs = issue.get("runs") or []
        grows = sorted({str(r["name"]) for r in runs})
        title = ", ".join(grows) or title
        if issue.get("failing_days") is not None:
            fact = f"Failing {_plural(int(issue['failing_days']), 'day')}"
        if runs:
            open_url, open_label = str(runs[0]["url"]), "Open run"
    elif kind == "issue-stream":
        due = due_slots(issue, now)
        if due:
            grows = due
            title = _slot_title(due[0], issue["slots"][due[0]])
            fact = _days_to(due[0], now)
        else:
            tier = "hidden"
    elif kind == "issue-checklist":
        boxes = issue.get("checklist") or {}
        unticked = [k for k, ticked in boxes.items() if not ticked]
        waiting = [by_login[k].name for k in unticked if k in by_login]
        names |= set(waiting)
        if not (waiting if crew else unticked):
            tier = "hidden"
        elif me is not None and boxes.get(me.login.lower()) is True:
            quiet = True  # the viewer ticked theirs; the rest is someone else's
        others = [n for n in waiting if me is None or n != me.name]
        if me is not None and me.name in waiting and others:
            fact = f"{_names(others)} {'has' if len(others) == 1 else 'have'} not ticked either"
        elif me is None and waiting:
            fact = f"Waiting on {_names(waiting)}"
    elif kind == "issue-prune":
        counts = _COUNTS.search(str(issue.get("title") or ""))
        tool = re.split(r"\s+pruning", str(issue.get("title") or ""), maxsplit=1, flags=re.I)[0]
        if counts:
            title = _cut(f"{tool}: {counts.group(1)}", TITLE_MAX)
            grows = [counts.group(1)]
        fact = "Report only until you run it"
    elif kind == "issue-shorts":
        clips = int(issue.get("clips") or 0)
        if clips:
            grows = [str(clips)]
            fact = f"{_plural(clips, 'Short')} {'waits' if clips == 1 else 'wait'} for /publish"
    if tier == "hidden":
        quiet = True
    order = {p.name: i for i, p in enumerate(crew)}
    who = sorted(names, key=lambda n: order.get(n, len(order)))
    return {
        "id": f"issues:{repo}#{number}",
        "kind": kind,
        "tone": "urgent" if tier == "urgent" else "review",
        "title": title,
        "meta": f"{fact} · {repo.split('/', 1)[-1]} #{number}",
        "url": str(issue.get("url") or ""),
        "state": {"repo": repo, "number": number, "tier": tier, "grows": grows},
        "scope": f"issues:repo:{repo}",
        # Without AE_GIT_ISSUE_PEOPLE nobody is named, so no chip; [] is "No one" (unassigned).
        **({"people": who} if crew else {}),
        # A row for no one is everyone's: a hand-opened, unassigned issue still counts.
        "for_you": me is None or not names or me.name in names,
        "open_url": open_url,
        "open_label": open_label,
        "quiet": quiet,
    }


ACT_LABELS = {"reviewed": "Mark reviewed", "approve": "Approve", "prune": "Run prune"}
_PRUNE_WHAT = {"mailchimp": ("Mailchimp", "contact"), "hubspot": ("HubSpot", "contact")}


def prune_confirm(prune: Mapping[str, Any]) -> str:
    """What the Run prune dialog says: the irreversible effect and how many reviewed ids."""
    tool, noun = _PRUNE_WHAT[PRUNE_LABELS[str(prune["label"])]]
    count = _plural(int(prune["ids"]), f"reviewed {noun}")
    segments = prune.get("segments")
    if segments is None:  # a reference list: the segments sit in the run's artifact
        also = " and deletes the dead segments it lists" if tool == "Mailchimp" else ""
    else:
        also = f" and deletes {_plural(int(segments), 'dead segment')}" if segments else ""
    # What each workflow's execute step does (agents-and-automation, 2026-12-09).
    effect = "archives them in HubSpot" if tool == "HubSpot" else "deletes them permanently"
    return (
        f"Run prune starts the {tool} pruning workflow on the {count} this report lists. It "
        f"{effect}{also}, and that cannot be undone from here. Only ids still found as "
        "candidates when the run starts are pruned."
    )


def _act(
    issue: Mapping[str, Any],
    item: Mapping[str, Any],
    crew: Sequence[Person],
    me: Person | None,
    actor: str | None,
) -> dict[str, Any] | None:
    """The row's in-place action for this viewer, or ``None`` (the row keeps Open issue).

    *fp* is the fingerprint the action route checks: the item's state and the issue body as read,
    so a row drawn from an older read is refused (409) instead of acting on text nobody saw.
    """
    kind = item["kind"]
    owner = token_owner().lower()
    as_me = (
        me is not None
        and bool(owner)
        and me.omni.lower() == owner
        and bool(actor)
        and me.login.lower() == str(actor).lower()
    )
    do: str | None = None
    if kind == "issue-checklist" and as_me and me is not None:
        if (issue.get("checklist") or {}).get(me.login.lower()) is False:
            do = "reviewed"
    elif kind == "issue-shorts" and as_me and issue.get("shorts_ready"):
        if SHORTS_LABEL in (issue.get("labels") or []) and _trusted(issue, crew):
            do = "approve"
    elif kind == "issue-prune" and issue.get("app") and issue.get("prune"):
        do = "prune"
    if do is None:
        return None
    out: dict[str, Any] = {
        "do": do,
        "label": ACT_LABELS[do],
        "fp": act_print(item["state"], str(issue.get("body_fp") or ""), do),
    }
    if do == "prune":
        out["confirm"] = prune_confirm(issue["prune"])
    return out


def act_print(state: Mapping[str, Any], body_fp: str, do: str) -> str:
    """The action's fingerprint: 16 hex over the item's state, the body's print and the action."""
    text = json.dumps(
        {"state": state, "body": body_fp, "do": do}, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def scope_ids(overview: Mapping[str, Any]) -> list[dict[str, Any]]:
    """``{id, ok}`` per company repo: ok only when its issues were read whole and clean."""
    cut = bool(overview.get("list_cut"))
    out = []
    for repo in overview.get("repos") or []:
        if repo.get("view_only"):
            continue
        facts = repo.get("_facts") or {}
        ok = (
            not repo.get("error")
            and not cut
            and "issues" in facts
            and not facts.get("issues_error")
            and not facts.get("issues_truncated")
        )
        ok = bool(ok) or bool(repo.get("archived"))
        out.append(
            {"id": f"issues:repo:{repo['repo']}", "ok": ok and not facts.get("issues_hidden")}
        )
    return out


def worse(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    """Why a dismissed issue comes back: its tier rose, or its ``grows`` set gained a member."""
    if _TIER_RANK.get(str(now.get("tier")), 1) > _TIER_RANK.get(str(old.get("tier")), 1):
        return f"it is now {now.get('tier')}"
    added = set(now.get("grows") or []) - set(old.get("grows") or [])
    return "something new was added to it" if added else None


BACK_IF = (
    "it turns urgent, or something new is added to it (a failing workflow, a slot coming due)"
)
