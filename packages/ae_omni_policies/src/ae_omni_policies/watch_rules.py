"""The watcher's rules file: which box and git faults the master chat names (2026-11-30).

Public code holds no box or git rule. An install that wants them writes a rules file
(``/data/ae-watch-rules.json``; ``AE_WATCH_RULES_FILE`` overrides) in the shape of
``config/watch-rules.json.example``. No file means the watcher checks sessions only. The
schema is strict: any error ignores the whole file, is logged once per change, and the brief
says the file could not be read.

The file is read, never written, by the server. This module also forwards the Admin Center's
items (:mod:`ae_omni_policies.attention`, caches only) that a rule names. Their titles and
detail lines come from GitHub and the box, so each goes through
:func:`question_shape.link_safe_title` into a code span.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ae_omni_policies import question_shape

_logger = logging.getLogger(__name__)

RULES_FILE_ENV = "AE_WATCH_RULES_FILE"
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-watch-rules.json"
MAX_FILE_BYTES = 100_000

NONE = "none"
OK = "ok"
ERROR = "error"

BRIEF = "brief"
NOTE = "note"
TOPICS = ("disk", "unit", "host")
#: The Admin Center sources a rule may forward.
SOURCES = ("box", "git", "git-mine", "host")
TONES = ("urgent", "review")
TEXT_MAX = 120
LABEL_MAX = 40
#: Characters of one forwarded title or detail line.
PART_MAX = 100

SLUG = re.compile(r"[a-z][a-z0-9-]{0,39}")
PLACEHOLDERS = ("repo", "name", "names", "count", "age_h", "tag")
_PLACEHOLDER = re.compile(r"\{(" + "|".join(PLACEHOLDERS) + r")\}")
_URLISH = re.compile(r"://|www\.|mailto:", re.IGNORECASE)


@dataclass(frozen=True)
class Forward:
    source: str
    kinds: tuple[str, ...]
    tone: str | None
    topic: str | None  # a note's topic; ``None`` means brief only


@dataclass(frozen=True)
class HostKind:
    text: str
    topic: str | None
    needs_no_live_session: bool
    fix: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Rules:
    users: tuple[str, ...]
    forward: tuple[Forward, ...] = ()
    offline_minutes: int | None = None
    host_kinds: Mapping[str, HostKind] = field(default_factory=dict)


@dataclass(frozen=True)
class Finding:
    """One thing the watcher found. *line* is ready markdown with no link in it."""

    id: str
    kind: str
    source: str
    fp: str
    line: str
    topic: str | None = None  # set when it also goes out as an urgent note
    url: str | None = None
    session_id: str | None = None


class RulesError(ValueError):
    """What is wrong with the rules file."""


def _keys(value: Any, what: str, required: set[str], optional: set[str] = frozenset()) -> dict:
    if not isinstance(value, dict):
        raise RulesError(f"{what} is not an object")
    missing, unknown = required - set(value), set(value) - required - set(optional)
    if missing or unknown:
        raise RulesError(f"{what}: missing {sorted(missing)}, unknown {sorted(unknown)}")
    return value


def _delivery(value: Mapping[str, Any], what: str) -> str | None:
    """The note topic of one rule, ``None`` for a brief rule."""
    deliver, topic = value.get("deliver"), value.get("topic")
    if deliver == BRIEF and "topic" not in value:
        return None
    if deliver == NOTE and topic in TOPICS:
        return topic
    raise RulesError(f"{what}: deliver is brief, or note with a topic of {', '.join(TOPICS)}")


def check_text(text: Any, what: str) -> str:
    """A host kind's sentence: short printable ASCII, listed placeholders, no link syntax."""
    if not isinstance(text, str) or not 0 < len(text) <= TEXT_MAX:
        raise RulesError(f"{what}: text is 1 to {TEXT_MAX} characters")
    if not (text.isascii() and text.isprintable()):
        raise RulesError(f"{what}: text is printable ASCII")
    if any(c in _PLACEHOLDER.sub("", text) for c in "[]()`<>{}") or _URLISH.search(text):
        raise RulesError(
            f"{what}: text takes no brackets, parentheses, backticks, angle brackets or URLs, "
            f"and only the placeholders {', '.join(PLACEHOLDERS)}"
        )
    return text


def parse(raw: Any) -> Rules:
    """*raw* as :class:`Rules`; raises :class:`RulesError` for anything off the schema."""
    top = _keys(raw, "the file", {"version", "users"}, {"forward", "hosts", "host_kinds"})
    if top["version"] != 1 or isinstance(top["version"], bool):
        raise RulesError("version must be 1")
    users = top["users"]
    if not isinstance(users, list) or not all(isinstance(u, str) and u for u in users):
        raise RulesError("users is a list of user keys")
    forwards: list[Forward] = []
    listed = top.get("forward", [])
    if not isinstance(listed, list):
        raise RulesError("forward is a list")
    for n, entry in enumerate(listed):
        what = f"forward[{n}]"
        row = _keys(entry, what, {"source", "kinds", "deliver"}, {"tone", "topic"})
        kinds = row["kinds"]
        if row["source"] not in SOURCES:
            raise RulesError(f"{what}: source is one of {', '.join(SOURCES)}")
        if not isinstance(kinds, list) or not kinds:
            raise RulesError(f"{what}: kinds is a list of kind names")
        if not all(isinstance(k, str) and SLUG.fullmatch(k) for k in kinds):
            raise RulesError(f"{what}: kinds is a list of kind names")
        if "tone" in row and row["tone"] not in TONES:
            raise RulesError(f"{what}: tone is one of {', '.join(TONES)}")
        forwards.append(
            Forward(row["source"], tuple(kinds), row.get("tone"), _delivery(row, what))
        )
    offline = None
    if "hosts" in top:
        offline = _keys(top["hosts"], "hosts", {"offline_minutes"})["offline_minutes"]
        if not isinstance(offline, int) or isinstance(offline, bool) or not 1 <= offline <= 1440:
            raise RulesError("hosts.offline_minutes is a whole number from 1 to 1440")
    host_kinds: dict[str, HostKind] = {}
    table = top.get("host_kinds", {})
    if not isinstance(table, dict):
        raise RulesError("host_kinds is an object")
    for slug, entry in table.items():
        what = f"host_kinds.{slug}"
        if not SLUG.fullmatch(slug):
            raise RulesError(f"{what}: a kind is lower case letters, digits and hyphens")
        row = _keys(entry, what, {"deliver", "text", "needs_no_live_session"}, {"fix", "topic"})
        if not isinstance(row["needs_no_live_session"], bool):
            raise RulesError(f"{what}: needs_no_live_session is true or false")
        fix = None
        if "fix" in row:
            fix = _keys(row["fix"], f"{what}.fix", {"label", "ticked"})
            label = fix["label"]
            if not isinstance(label, str) or not 0 < len(label) <= LABEL_MAX:
                raise RulesError(f"{what}.fix: label is 1 to {LABEL_MAX} characters")
            if not isinstance(fix["ticked"], bool):
                raise RulesError(f"{what}.fix: ticked is true or false")
        host_kinds[slug] = HostKind(
            check_text(row["text"], what),
            _delivery(row, what),
            row["needs_no_live_session"],
            fix,
        )
    return Rules(tuple(users), tuple(forwards), offline, host_kinds)


def rules_path() -> Path | None:
    raw = (os.environ.get(RULES_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    return DATA_DIR / DATA_FILE_NAME if DATA_DIR.is_dir() else None


#: ``(file digest, fault)`` of the last warning: a changed, still broken file warns again.
_logged: tuple[str, str] | None = None


def load(path: Path | None = None) -> tuple[Rules | None, str]:
    """``(rules, "ok")``, ``(None, "none")`` with no file, or ``(None, "error")``."""
    global _logged
    path = path or rules_path()
    if path is None:
        return None, NONE
    digest = ""
    try:
        stat = path.stat()
        if stat.st_size > MAX_FILE_BYTES:
            digest = f"{stat.st_size}:{stat.st_mtime_ns}"
            raise RulesError("the file is over the size cap")
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        rules = parse(json.loads(raw.decode("utf-8")))
    except FileNotFoundError:
        _logged = None
        return None, NONE
    except (OSError, ValueError, RecursionError) as exc:
        why = str(exc) if isinstance(exc, RulesError) else type(exc).__name__
        if (digest, why) != _logged:
            _logged = (digest, why)
            _logger.warning(
                "watcher: the rules file %s is ignored (%s); fix it to the shape of "
                "config/watch-rules.json.example",
                path,
                why,
            )
        return None, ERROR
    _logged = None
    return rules, OK


def for_user(key: str) -> tuple[Rules | None, str]:
    """The rules that apply to the user *key*; a user the file does not list gets none."""
    rules, status = load()
    if rules is not None and key not in rules.users:
        return None, NONE
    return rules, status


def part(value: Any) -> str:
    """*value* as the inside of one code span."""
    return question_shape.link_safe_title(str(value or ""))[:PART_MAX].strip()


async def forwarded(
    rules: Rules, login: str | None, now: datetime, url: str | None
) -> tuple[list[Finding], set[str], set[str]]:
    """``(findings, sources read, sources unknown)`` for the Admin Center items the rules name.

    Git is asked to refresh a cache past its TTL (as the Admin Center badge does), so the
    watcher does not go blind while nobody has the page open. An unknown source's items still
    show; nothing is cleared on the strength of an unknown source.
    """
    from ae_omni_policies import attention

    wanted = tuple(dict.fromkeys(rule.source for rule in rules.forward))
    if not wanted:
        return [], set(), set()
    # Not read_sources: that skips a source whose Admin Center card is off, and the rules file
    # asked for it whatever the page shows. A reader that cannot read answers unknown.
    readings = [await attention.read_one(source, now, login, kick=True) for source in wanted]
    found: dict[str, Finding] = {}
    read: set[str] = set()
    unknown: set[str] = set()
    for reading in readings:
        read.add(reading.source)
        if reading.unknown:
            unknown.add(reading.source)
        for item in reading.items:
            for rule in rules.forward:
                if rule.source != reading.source or item["kind"] not in rule.kinds:
                    continue
                if rule.tone is not None and item.get("tone") != rule.tone:
                    continue
                line = f"`{part(item.get('title'))}`"
                if meta := part(item.get("meta")):
                    line += f" · `{meta}`"
                found.setdefault(
                    item["id"],
                    Finding(
                        id=item["id"],
                        kind=item["kind"],
                        source=reading.source,
                        fp=attention.fingerprint(item.get("state") or {}),
                        line=line,
                        topic=rule.topic,
                        url=url,
                    ),
                )
    return list(found.values()), read, unknown
