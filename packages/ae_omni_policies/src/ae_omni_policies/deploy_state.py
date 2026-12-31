"""Reading the host's auto-update state files, for ``deploy_status`` and the fleet snapshot.

Moved out of :mod:`ae_omni_policies.mcp` on 2026-12-03 (the output of ``deploy_status`` is
unchanged). The MCP process runs on the host and reads ``~/.omnigent-ae-auto-update``; the
server container reads the same directory through a read-only mount at ``/host-auto-update``
(``deploy/docker-compose.override.yml``), and only the files named in :data:`STATE_FILES`:
never ``dumps/`` (full database dumps) or ``log``.
"""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

#: The only files the server container reads from the mounted state directory.
STATE_FILES = (
    "last",
    "last-pass",
    "last-ok",
    "previous",
    "failed",
    "pin",
    "deferred",
    "host-pending",
    "hold-upstream",
    "drafter-check",
)

#: One pass line of the auto-update: ``<time> from=<tag> to=<tag> result=<r> [detail=...]``.
_PASS_LINE = re.compile(
    r"^(?P<at>\S+) from=(?P<from>\S+) to=(?P<to>\S+) result=(?P<result>\S+)"
    r"(?: detail=(?P<detail>.*))?$"
)
_GOES_AHEAD = re.compile(r"goes ahead anyway at (\d{1,2}):(\d{2})Z")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def parse_deploy_line(line: str) -> dict[str, Any] | None:
    """One line of the auto-update ``last`` or ``log`` file as a dict, ``None`` when it is not one.

    ``goes_ahead_at`` is set when the detail says "goes ahead anyway at HH:MMZ": the first
    such time on or after the line's own time.
    """
    match = _PASS_LINE.match(line.strip())
    if match is None:
        return None
    try:
        at = datetime.strptime(match["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    detail = match["detail"]
    parsed: dict[str, Any] = {
        "at": match["at"],
        "from": match["from"],
        "to": match["to"],
        "result": match["result"],
        "detail": detail,
        "goes_ahead_at": None,
    }
    ahead = _GOES_AHEAD.search(detail or "")
    if ahead is not None:
        hour, minute = int(ahead[1]), int(ahead[2])
        if hour < 24 and minute < 60:
            moment = at.replace(hour=hour, minute=minute, second=0)
            if moment < at.replace(second=0):
                moment += timedelta(days=1)
            parsed["goes_ahead_at"] = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    return parsed


def _state_dir() -> Path:
    return Path(os.environ.get("AE_AUTO_UPDATE_STATE") or Path.home() / ".omnigent-ae-auto-update")


def _tilde(path: Path) -> str:
    home = str(Path.home())
    text = str(path)
    return "~" + text[len(home) :] if text == home or text.startswith(home + os.sep) else text


def _read_pass_lines(directory: Path) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """``(newest pass, newest result=ok line)`` from ``last`` and ``log``; raises ``OSError``."""
    newest = None
    for line in reversed((directory / "last").read_text(encoding="utf-8").splitlines()):
        if line.strip():
            newest = parse_deploy_line(line)
            break
    deployed = None
    try:
        log = (directory / "log").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        log = []
    for line in reversed(log):
        parsed = parse_deploy_line(line)
        if parsed is not None and parsed["result"] == "ok":
            deployed = parsed
            break
    return newest, deployed


def _host_restart(directory: Path, from_tag: str | None, to_tag: str | None) -> bool:
    """Whether the release from *from_tag* to *to_tag* restarts the host (added 2026-12-04).

    Read from ``host-verdict``, which each pass of deploy/auto-update.sh writes as
    ``FROM TO restart|stays``. Only ``stays`` for exactly these two tags means the host stays
    up; a missing or unreadable file, other tags or any other word means a restart.
    """
    try:
        words = (directory / "host-verdict").read_text(encoding="utf-8").split()
    except (OSError, UnicodeDecodeError):
        return True
    return not (
        from_tag is not None and to_tag is not None and words == [from_tag, to_tag, "stays"]
    )


def _without_emails(text: str) -> str:
    """*text* with every email address cut out: a hold's detail names who set it."""
    return _EMAIL.sub("someone", text)


#: result word of a pass line -> (state, which tag is running, whether ``to`` is pending).
#: "to" is the new tag, "from" the old, "to_else_from" the new one when the line names it
#: (a host rebuild runs after the server moved). Read from the ``status`` and ``fail`` calls
#: in deploy/auto-update.sh.
_DEPLOY_RESULTS: dict[str, tuple[str, str, bool]] = {
    "noop": ("up-to-date", "from", False),
    "ok": ("up-to-date", "to", False),
    "host-ok": ("up-to-date", "to_else_from", False),
    "host-failed": ("failed", "to_else_from", False),
    "host-deferred": ("waiting", "from", False),
    "deferred": ("waiting", "from", True),
    "waiting": ("waiting", "from", True),
    "held": ("held", "from", True),
    "on-hold": ("held", "from", True),
    "refused": ("failed", "from", True),
    "busy": ("failed", "from", True),
    "git-failed": ("failed", "from", True),
    "pull-failed": ("failed", "from", True),
    "dump-failed": ("failed", "from", True),
    "fetch-failed": ("failed", "from", True),
    "skipped": ("failed", "from", True),
    "rolled-back": ("failed", "from", False),
    "rollback-failed": ("failed", "from", False),
    "restarted": ("up-to-date", "from", False),
    "restart-failed": ("failed", "from", False),
}


def _unknown_deploy(why: str) -> dict[str, Any]:
    """Every key the tool documents, for a state that could not be read."""
    return {
        "state": "unknown",
        "why": why,
        "running_tag": None,
        "pending_tag": None,
        "goes_ahead_at": None,
        "last_deploy": None,
    }


def _deploy_state(
    newest: dict[str, Any] | None, deployed: dict[str, Any] | None
) -> dict[str, Any]:
    """The state, the one-sentence why and the tags, from the newest pass and the last deploy."""
    if newest is None:
        return _unknown_deploy("The newest auto-update line could not be read.") | {
            "running_tag": (deployed or {}).get("to")
        }
    result = newest["result"]
    state, which, pends = _DEPLOY_RESULTS.get(result, ("unknown", "from", False))
    if which == "from" or (which == "to_else_from" and newest["to"] == "none"):
        running = newest["from"]
    else:
        running = newest["to"]
    if running == "none":
        running = (deployed or {}).get("to")
    pending = newest["to"] if pends and newest["to"] != "none" else None
    detail = newest["detail"] or ""
    # Only a hold's detail names a person; a fetch error's "git@host" is not one.
    why = (_without_emails(detail) if result == "on-hold" else detail) or {
        "noop": f"{running} is the newest release.",
        "ok": f"Deployed {running}.",
    }.get(result, f"The newest pass ended {result}.")
    if state == "unknown":
        why = f"The newest auto-update pass ended with the unrecognised result {result}."
    return {"state": state, "why": why, "running_tag": running, "pending_tag": pending}


#: Where the server container sees the host's state directory (read-only mount).
CONTAINER_STATE_DIR = "/host-auto-update"


def newest_pass(directory: Path) -> dict[str, Any] | None:
    """The newest line of ``last`` as a dict; raises ``OSError`` when it cannot be read.

    Reads the one file only: the fleet snapshot never opens ``log`` or ``dumps/``.
    """
    for line in reversed((directory / "last").read_text(encoding="utf-8").splitlines()):
        if line.strip():
            return parse_deploy_line(line)
    return None


def snapshot(directory: Path) -> dict[str, Any]:
    """The deploy block of the fleet snapshot from the mounted state files.

    ``held`` is true while ``hold-upstream`` exists or the newest pass says so; ``pending`` is
    then the word ``unknown`` (a held pass does not fetch releases), never "nothing pending".
    ``released_at`` is the time on the ``last-ok`` line (the newest deploy that finished; not
    ``previous``, which is written before a deploy runs and so moves on a refused or rolled-back
    one): a pull request merged after it is in no release. Missing until the first deploy that
    wrote ``last-ok``, and then every recently merged pull request counts as unreleased.
    """
    try:
        newest = newest_pass(directory)
    except (OSError, UnicodeDecodeError):
        return {
            "state": "unknown",
            "held": None,
            "pending": "unknown",
            "why": "pending unknown: no pass lines on the server",
        }
    fields = _deploy_state(newest, None)
    held = (directory / "hold-upstream").exists() or fields["state"] == "held"
    block: dict[str, Any] = {
        "state": fields["state"],
        "held": held,
        "running": fields["running_tag"],
        "pending": "unknown" if held else fields["pending_tag"],
        "why": fields["why"],
        "goes_ahead_at": (newest or {}).get("goes_ahead_at"),
        "as_of": (newest or {}).get("at"),
    }
    if (directory / "host-pending").exists():
        block["host_pending"] = True
    if (directory / "pin").exists():
        block["pinned"] = True
    try:
        deployed = parse_deploy_line((directory / "last-ok").read_text(encoding="utf-8").strip())
    except (OSError, UnicodeDecodeError):
        deployed = None
    if deployed is not None and deployed["result"] == "ok":
        block["released_at"] = deployed["at"]
    return block


#: The Draft reply context check's file (2026-12-11), written by deploy/drafter-context-check.py
#: and deploy/auto-update.sh. One line: ``ok cli=<v> sdk=<v> agents=<a,b> at=<UTC>``,
#: ``fail cli=<v> sdk=<v> agents=<a,b> at=<UTC> why=<text>`` or ``stale at=<UTC>``. ``agents``
#: (2026-12-12) names every confined agent the check launched; a line without it is from before
#: the issues reviewer and covers the drafter only. Since 2026-12-18 each name may carry its
#: tools (``agent:tool+tool``); only the name before ``:`` is kept.
DRAFTER_CHECK = "drafter-check"
REVIEWER_AGENT = "issues-reviewer"
_DRAFTER_LINE = re.compile(
    r"^(?P<state>ok|fail) cli=(?P<cli>\S+) sdk=(?P<sdk>\S+)"
    r"(?: agents=(?P<agents>[a-z0-9,:+_-]+))? at=(?P<at>\S+)"
    r"(?: why=(?P<why>.*))?$|^(?P<stale>stale) at=(?P<stale_at>\S+)$"
)
_DRAFTER_MAX_BYTES = 4096


def drafter_check(directory: Path | None = None) -> dict[str, Any]:
    """The drafter check file as ``{state, cli, sdk, at, why, agents}``.

    ``state`` is ``ok``, ``fail``, ``stale`` or ``missing``. Anything that cannot be read or
    parsed (no file, more than one line, an ``ok`` line carrying a ``why``, a ``fail`` without
    one) is ``missing``, so Draft reply stays off unless the file says ``ok`` plainly.
    """
    empty: dict[str, Any] = {
        "state": "missing",
        "cli": None,
        "sdk": None,
        "at": None,
        "why": None,
        "agents": [],
    }
    path = (directory if directory is not None else _state_dir()) / DRAFTER_CHECK
    try:
        with path.open("rb") as handle:
            raw = handle.read(_DRAFTER_MAX_BYTES + 1)
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return empty
    lines = [line for line in text.splitlines() if line.strip()]
    if len(raw) > _DRAFTER_MAX_BYTES or len(lines) != 1:
        return empty
    match = _DRAFTER_LINE.match(lines[0].strip())
    if match is None:
        return empty
    if match["stale"]:
        return empty | {"state": "stale", "at": match["stale_at"]}
    why = match["why"]
    if (match["state"] == "ok") == (why is not None):
        return empty
    return {
        "state": match["state"],
        "cli": match["cli"],
        "sdk": match["sdk"],
        "at": match["at"],
        "why": why,
        "agents": (
            [a.partition(":")[0] for a in match["agents"].split(",")]
            if match["agents"]
            else ["community-drafter"]
        ),
    }


def reviewer_check_ok(directory: Path | None = None) -> bool:
    """Whether the context check passed with the issues reviewer among the agents it launched."""
    found = drafter_check() if directory is None else drafter_check(directory)
    return found.get("state") == "ok" and REVIEWER_AGENT in (found.get("agents") or [])
