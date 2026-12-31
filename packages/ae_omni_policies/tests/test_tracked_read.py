"""The short read of a chat's tracked pull requests, its full read limits, and the lint that
keeps new code from loading the whole panel (which calls GitHub) by accident."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from ae_omni_policies import prs, tracked_read

REPO_ROOT = Path(__file__).resolve().parents[3]
SID = "a" * 32
URL = "https://github.com/acme/app/pull/5"
SHORT = {"tracked_only": True}


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [1000.0]
    monkeypatch.setattr(tracked_read, "time", SimpleNamespace(monotonic=lambda: now[0]))
    tracked_read.full_reads.reset()
    return now


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"prs": [], **SHORT}, tracked_read.Listed(short=True)),
        ({"prs": [{"url": URL}]}, tracked_read.Listed(prs=[{"url": URL}])),
        ({}, tracked_read.Listed(error="unreadable answer")),
        ({"prs": [None]}, tracked_read.Listed(error="unreadable answer")),
        (dict(SHORT), tracked_read.Listed(error="unreadable answer")),
        ({"prs": None, **SHORT}, tracked_read.Listed(error="unreadable answer")),
        ([], tracked_read.Listed(error="unreadable answer")),
    ],
)
async def test_an_answer_without_a_list_is_an_error(
    body: Any, expected: tracked_read.Listed
) -> None:
    async def fetch(path: str) -> httpx.Response:
        assert path.endswith("/resources/github?tracked_only=true")
        return httpx.Response(200, json=body)

    assert await tracked_read.read(fetch, SID) == expected


async def test_a_failed_read_is_an_error() -> None:
    async def refused(path: str) -> httpx.Response:
        return httpx.Response(503, json={"prs": []})

    async def broken(path: str) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    assert (await tracked_read.read(refused, SID)).error == "503"
    assert (await tracked_read.read(broken, SID)).error == "ReadTimeout"


REPO = {"name_with_owner": "acme/app"}


@pytest.mark.parametrize(
    ("answer", "looked"),
    [
        # github_resource._workspace_github_info: no pull request on the branch.
        ({"available": True, "authenticated": True, "repo": REPO, "pr": None}, True),
        # The same when gh was refused, timed out, is signed out, or is missing.
        ({"available": True, "authenticated": True, "repo": None, "accounts": []}, False),
        ({"available": True, "authenticated": False, "repo": None, "accounts": []}, False),
        ({"available": True, "gh_available": False, "authenticated": False, "repo": None}, False),
        ({"available": False, "reason": "not_a_git_repo", "auth": None}, True),
        # pr_resource._associate_discovered_pr could not store what it found.
        (
            {
                "available": True,
                "authenticated": True,
                "repo": REPO,
                "warnings": ["Could not associate this pull request."],
            },
            False,
        ),
        # unsupported_remote_info: a host no provider knows; then a lookup that broke, and an
        # ssh alias of github.com.
        ({"available": False, "reason": "unsupported_remote", "remote_host": "git.acme.io"}, True),
        (
            {
                "available": False,
                "reason": "unsupported_remote",
                "remote_host": "github.com",
                "provider": "github",
                "warnings": ["github pull request discovery failed. Refresh to retry."],
            },
            False,
        ),
        ({"available": False, "reason": "unsupported_remote", "remote_host": "work"}, False),
        ({"available": False, "reason": "unsupported_remote", "remote_host": "github-w.x"}, False),
        # Another forge answers under ``auth``: a second, GitHub remote stays unsure.
        ({"available": True, "auth": {"authenticated": True}, "repo": REPO}, False),
        ({}, False),
        # A git workspace with no remote; and an ssh alias with a dot whose lookup failed.
        ({"available": True, "no_remote": True, "repo": None}, True),
        (
            {
                "available": False,
                "reason": "unsupported_remote",
                "remote_host": "gh.work",
                "warnings": ["GitHub could not be asked about this branch's pull request."],
            },
            False,
        ),
    ],
)
async def test_an_empty_full_answer_counts_only_when_the_branch_was_looked_up(
    answer: dict[str, Any], looked: bool
) -> None:
    async def fetch(path: str) -> httpx.Response:
        return httpx.Response(200, json={"prs": [], **answer})

    got = await tracked_read.read(fetch, SID, full=True)
    assert got == tracked_read.Listed(looked=looked)


def test_the_queue_is_capped_spaced_and_in_turn(clock: list[float]) -> None:
    reads = tracked_read.FullReads()
    ids = [f"s{n}" for n in range(8)]
    assert list(reads.take(ids)) == ids[:5]
    clock[0] += 1
    assert list(reads.take(["new", *ids])) == [*ids[5:], "new"]  # waiting ones before a new one
    assert reads.take(ids) == {}
    clock[0] += tracked_read.FULL_EVERY_S - 1
    assert list(reads.take([f"n{n}" for n in range(5)])) == [f"n{n}" for n in range(5)]
    clock[0] += 1
    # Never read ones do not starve the reads that are due again.
    assert list(reads.take([*(f"m{n}" for n in range(9)), *ids])) == ids[:5]


def test_the_memory_is_bounded_for_waiting_chats_too(
    clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tracked_read, "REMEMBERED_MAX", 6)
    reads = tracked_read.FullReads()
    ids = [f"s{n}" for n in range(9)]
    assert list(reads.take(ids)) == ids[:5]
    assert list(reads._chats) == ids[:6]  # the rest wait for room; none loses its place
    reads.take(["other"])
    assert len(reads._chats) == 6 and "s0" not in reads._chats
    reads.finish("s0", 1, tracked_read.Listed(looked=True))  # forgotten: not brought back
    assert not reads.known("s0")


def test_only_the_newest_attempt_counts(clock: list[float]) -> None:
    reads = tracked_read.FullReads()
    good, bad = tracked_read.Listed(looked=True), tracked_read.Listed(error="503")
    first = reads.take([SID])[SID]
    reads.finish(SID, first, good)
    clock[0] += tracked_read.WAITING_EVERY_S
    second = reads.start_now(SID)
    assert second is not None and reads.known(SID)  # the earlier one stands meanwhile
    reads.finish(SID, first, bad)
    assert reads.known(SID)
    reads.finish(SID, second, bad)
    assert not reads.known(SID)


@pytest.mark.parametrize("archived", [False, True])
async def test_somebody_who_waits_gets_a_look_once_a_minute(
    clock: list[float], archived: bool
) -> None:
    """The look card's read, and the steer and conflict fix's; whatever the chat's status."""
    asked: list[str] = []

    async def fetch(path: str) -> httpx.Response:
        asked.append(path)
        if "tracked_only" in path:
            return httpx.Response(200, json={"prs": [], **SHORT})
        return httpx.Response(200, json={"prs": [{"url": URL, "relationship": "inferred"}]})

    conv: Any = SimpleNamespace(id=SID, labels={}, archived=archived, title="", task_summary="")
    tracked_read.full_reads.take([f"other{n}" for n in range(5)])  # a pass used its share
    assert await prs.session_track(fetch, SID, "acme/app", 5) == "inferred"
    assert await prs.session_track(fetch, SID, "acme/app", 5) is None
    clock[0] += tracked_read.WAITING_EVERY_S
    by_url, errors, _ = await prs.tracked_by_session([conv], fetch, waiting=True)
    assert list(by_url) == [URL] and errors == []
    assert sum("tracked_only" not in path for path in asked) == 2


async def test_one_chats_track_keeps_the_registry_relationship() -> None:
    async def fetch(path: str) -> httpx.Response:
        assert "tracked_only" in path  # a chat with a list never gets the full read
        return httpx.Response(
            200, json={"prs": [{"url": URL, "relationship": "attached"}], **SHORT}
        )

    assert await prs.session_track(fetch, SID, "acme/app", 5) == "attached"
    assert await prs.session_track(fetch, SID, "acme/app", 6) is None


# ── the lint ─────────────────────────────────────────────────────────────

PANEL = "resources/github"
#: ``(file, text)`` that may name the panel route without ``tracked_only``, and why.
ALLOWED = {
    ("tracked_read.py", "/resources/github"): "the one reader; it adds the flag itself, and "
    "leaves it out only for the capped full read",
    ("git_mode_guard.py", "/sessions/{session_id}/resources/github/prs"): "the attach and remove "
    "route it wraps, not a read",
}


def _named(path: Path) -> set[tuple[str, str]]:
    """The strings of a source file that name the panel route without the flag."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if PANEL not in text:
        return set()
    if path.suffix != ".py":
        lines = [line.strip() for line in text.splitlines()]
        found = [x for x in lines if PANEL in x and not x.startswith(("//", "*", "/*", "#"))]
    else:
        tree = ast.parse(text)
        # A bare string statement is a docstring, not code.
        prose = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
        found = [
            n.value
            for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in prose
        ]
    return {(path.name, x) for x in found if PANEL in x and "tracked_only" not in x}


def test_no_source_reads_the_whole_panel() -> None:
    skipped = {"node_modules", "dist", "tests", ".venv", "build"}
    roots = [REPO_ROOT / name for name in ("packages", "scripts", "deploy", "agents", "config")]
    found: set[tuple[str, str]] = set()
    for root in roots:
        for folder, folders, files in root.walk():
            folders[:] = [name for name in folders if name not in skipped]
            for name in files:
                path = folder / name
                if path.suffix in {".py", ".sh", ".js", ".mjs", ".ts", ".tsx"}:
                    if not name.endswith((".test.ts", ".test.tsx")):
                        found |= _named(path)
    assert found - ALLOWED.keys() == set(), (
        "reading resources/github makes the runner call GitHub for every pull request the chat "
        "tracks; use ae_omni_policies.tracked_read.read, or add an ALLOWED entry with a reason"
    )
    assert ALLOWED.keys() - found == set(), "an ALLOWED entry nothing needs any more"


def test_the_lint_sees_a_new_reader(tmp_path: Path) -> None:
    source = tmp_path / "reader.py"
    source.write_text('"""resources/github"""\nurl = f"/v1/sessions/{s}/resources/github"\n')
    assert _named(source) == {("reader.py", "/resources/github")}
    source.write_text('url = f"/v1/sessions/{s}/resources/github?tracked_only=1"\n')
    assert _named(source) == set()
    script = tmp_path / "reader.sh"
    script.write_text('# resources/github\ncurl "$U/resources/github"\n')
    assert _named(script) == {("reader.sh", 'curl "$U/resources/github"')}
