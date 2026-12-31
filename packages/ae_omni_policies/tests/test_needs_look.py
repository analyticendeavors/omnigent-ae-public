"""The ``needs_look`` fact of a Merge for me waiting-list item (2026-12-11).

The glob cases were also run through ``ae-merge``'s own jq program (its ``g2r`` function, the
UI look gate's ``test(...; "i")``) and agreed; the same table is kept here as ``GLOB_CASES``.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from ae_omni_policies import git_mode, github, prs

HEAD = "a" * 40
OTHER = "b" * 40
UI = ("web/**", "**/*.svg", "**/icons/**", "**/favicon*", "**/*.css", "**/*.TSX", "a?c/*.png")

# (glob, path, matches) as ae-merge's jq g2r answers them, case-insensitively.
GLOB_CASES = [
    ("web/**", "web/src/App.tsx", True),
    ("web/**", "Web/src/App.tsx", True),
    ("web/**", "website/x.tsx", False),
    ("**/*.svg", "logo.svg", True),
    ("**/*.svg", "a/b/logo.SVG", True),
    ("**/*.svg", "logo.svg.txt", False),
    ("**/icons/**", "x/icons/a.png", True),
    ("**/icons/**", "icons/a.png", True),
    ("**/favicon*", "web/public/favicon.ico", True),
    ("*.css", "a/b.css", False),
    ("*.css", "b.css", True),
    ("a?c/*.png", "abc/x.png", True),
    ("a?c/*.png", "a/c/x.png", False),
    ("a.b", "axb", False),
    ("a.b", "a.b", True),
    ("web/**/x.js", "web/x.js", True),
    ("web/**/x.js", "web/a/b/x.js", True),
    ("pkg(1)/*", "pkg(1)/z", True),
    ("**/*.tsx", "a/b.tsx.bak", False),
]


@pytest.mark.parametrize(("glob", "path", "want"), GLOB_CASES)
def test_glob_matching_follows_ae_merge(glob: str, path: str, want: bool) -> None:
    assert bool(prs.glob_regex(glob).fullmatch(path)) is want


def _nl(labels: list[str], files: list[dict], ui: tuple[str, ...]) -> bool:
    return prs.needs_look_of(labels, prs.look_paths(files), ui)


def _patch(inner: list[str], extra: str = "") -> dict:
    body = ["+From abc Mon Sep 17 00:00:00 2001", "+Subject: [PATCH 1/1] thing", "+---"]
    for path in inner:
        body.append(f"+diff --git a/{path} b/{path}")
        body.append(f"+--- a/{path}")
        body.append(f"++++ b/{path}")
    if extra:
        body.append(extra)
    return {
        "filename": "patches/0001-thing.patch",
        "status": "added",
        "additions": len(body),
        "patch": "\n".join(f"{line}" for line in body).replace("\n+", "\n+"),
    }


def _file(name: str, **more: object) -> dict:
    return {"filename": name, "status": "modified", **more}


def test_label_makes_it_true_in_any_case() -> None:
    assert _nl(["Needs-Look"], [_file("docs/a.md")], UI) is True
    assert _nl(["needs-look-not"], [_file("docs/a.md")], UI) is False


def test_ui_path_hit_and_no_hit() -> None:
    assert _nl([], [_file("docs/a.md"), _file("web/src/a.ts")], UI) is True
    assert _nl([], [_file("Docs/ICONS/a.md")], UI) is True
    assert _nl([], [_file("docs/a.md"), _file("src/a.py")], UI) is False


def test_a_renamed_file_checks_its_old_name_too() -> None:
    row = _file("docs/a.md", previous_filename="web/old.md", status="renamed")
    assert _nl([], [row], UI) is True


def test_patch_inner_paths_count_for_every_repository() -> None:
    assert _nl([], [_patch(["web/Panel.tsx"])], UI) is True
    assert _nl([], [_patch(["src/web/Panel.css"])], UI) is True
    assert _nl([], [_patch(["src/a.py"])], UI) is False


def test_an_unreadable_patch_adds_only_its_own_name() -> None:
    row = _patch(["web/x.css"])
    row["additions"] += 3  # GitHub cut the patch short
    assert prs.look_paths([row]) == ["patches/0001-thing.patch"]
    assert _nl([], [row], UI) is False


def test_patch_other_path_lines_are_read() -> None:
    row = _patch(["src/a.py"], extra="+rename to web/new.py")
    assert _nl([], [row], UI) is True


def _write_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, doc: object) -> None:
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setenv(git_mode.POLICY_FILE_ENV, str(path))
    git_mode._policy_cache.clear()


def test_policy_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_policy(
        tmp_path,
        monkeypatch,
        {
            "repos": {
                "Acme/Widgets": {"ui_paths": ["web/**"], "patch_series": {}},
                "acme/bad": {"ui_paths": "x"},
            }
        },
    )
    assert git_mode.look_policy("acme/widgets") == ("web/**",)
    assert git_mode.look_policy("acme/other") is None
    assert git_mode.look_policy("acme/bad") is None
    _write_policy(tmp_path, monkeypatch, ["not", "a", "policy"])
    assert git_mode.look_policy("acme/widgets") is None
    monkeypatch.setenv(git_mode.POLICY_FILE_ENV, str(tmp_path / "missing.json"))
    git_mode._policy_cache.clear()
    assert git_mode.look_policy("acme/widgets") is None


class FakeGitHub:
    heads = [HEAD]
    pulls = 0
    labels: list[str] = []
    files: list[dict] = [_file("web/a.tsx")]
    calls = 0
    fail = False

    def __init__(self, _settings: object) -> None:
        pass

    async def __aenter__(self) -> FakeGitHub:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def pull(self, _repo: str, _n: int, *, conditional: bool = True) -> dict:
        FakeGitHub.pulls += 1
        return {
            "head": {"sha": FakeGitHub.heads[-1]},
            "labels": [{"name": n} for n in FakeGitHub.labels],
        }

    async def pull_files(self, _repo: str, _n: int) -> list[dict]:
        FakeGitHub.calls += 1
        if FakeGitHub.fail:
            raise github.GitHubError("boom")
        return FakeGitHub.files


async def _settle() -> None:
    for _ in range(4):
        await asyncio.sleep(0)


@pytest.fixture()
def fake(monkeypatch: pytest.MonkeyPatch):
    FakeGitHub.heads, FakeGitHub.labels = [HEAD], []
    FakeGitHub.files, FakeGitHub.calls, FakeGitHub.fail = [_file("web/a.tsx")], 0, False
    FakeGitHub.pulls = 0
    monkeypatch.setattr(github, "GitHubClient", FakeGitHub)
    prs.reset_cache()
    yield FakeGitHub
    prs.reset_cache()


POLICY = ("web/**",)


async def test_unread_then_true_then_cached(fake) -> None:
    settings = github.GitHubSettings(token="t")
    assert prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY) is None
    await _settle()
    assert prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY) is True
    assert prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY) is True
    assert fake.calls == 1


async def test_false_when_nothing_matches(fake) -> None:
    fake.files = [_file("docs/a.md")]
    settings = github.GitHubSettings(token="t")
    prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY)
    await _settle()
    assert prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY) is False


async def test_a_label_alone_is_enough(fake) -> None:
    fake.files, fake.labels = [_file("docs/a.md")], ["Needs-Look"]
    settings = github.GitHubSettings(token="t")
    prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY)
    await _settle()
    assert prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY) is True


async def test_a_missing_policy_reads_nothing(fake) -> None:
    settings = github.GitHubSettings(token="t")
    assert prs.needs_look(settings, "acme/widgets", 5, HEAD, None) is None
    await _settle()
    assert fake.calls == 0
    assert prs.needs_look(settings, "acme/widgets", 5, None, POLICY) is None


async def test_a_new_head_reads_again_and_the_old_answer_is_not_served(fake) -> None:
    settings = github.GitHubSettings(token="t")
    prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY)
    await _settle()
    fake.heads, fake.files = [OTHER], [_file("docs/a.md")]
    assert prs.needs_look(settings, "acme/widgets", 5, OTHER, POLICY) is None
    await _settle()
    assert prs.needs_look(settings, "acme/widgets", 5, OTHER, POLICY) is False
    assert fake.calls == 2


async def test_a_failed_read_backs_off_and_answers_null(fake) -> None:
    fake.fail = True
    settings = github.GitHubSettings(token="t")
    for _ in range(3):
        assert prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY) is None
        await _settle()
    assert fake.calls == 1


async def test_a_stale_card_head_reads_once_and_the_answer_is_reused(fake) -> None:
    """Card head A is stale while GitHub says B: many polls, one read; B serves at once."""
    settings = github.GitHubSettings(token="t")
    fake.heads = [OTHER]
    for _ in range(6):
        assert prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY) is None
        await _settle()
    assert fake.calls == 1
    assert prs.needs_look(settings, "acme/widgets", 5, OTHER, POLICY) is True
    assert fake.calls == 1


async def test_a_head_that_moves_during_the_read_is_discarded(
    fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = github.GitHubSettings(token="t")
    fake.heads = [HEAD, OTHER]  # the first pull read says HEAD, the re-read OTHER
    seen = iter(fake.heads)

    async def moving(self, _r: str, _n: int, *, conditional: bool = True) -> dict:
        return {"head": {"sha": next(seen)}, "labels": []}

    monkeypatch.setattr(fake, "pull", moving)
    prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY)
    await _settle()
    assert prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY) is None


async def test_files_are_read_once_per_head_and_a_reread_checks_labels(fake) -> None:
    fake.files = [_file("docs/a.md")]
    settings = github.GitHubSettings(token="t")
    prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY)
    await _settle()
    assert prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY) is False
    key = ("acme/widgets", 5)
    t, h, p = prs._look_tries[key]
    prs._look_tries[key] = (t - prs.LOOK_TTL_S - 1, h, p)
    fake.labels = ["needs-look"]
    assert prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY) is False  # served meanwhile
    await _settle()
    assert prs.needs_look(settings, "acme/widgets", 5, HEAD, POLICY) is True
    assert fake.calls == 1  # the files were not read again
    assert time.monotonic() - prs._look_tries[key][0] < prs.LOOK_TTL_S


async def test_files_over_the_cap_fail_instead_of_answering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pages = 0

    class Client(github.GitHubClient):
        def __init__(self) -> None:
            pass

        async def _get(self, path, params=None, **_k):  # type: ignore[no-untyped-def]
            nonlocal pages
            pages += 1
            return [{"filename": f"f{pages}-{i}"} for i in range(100)]

    with pytest.raises(github.GitHubError):
        await Client().pull_files("acme/widgets", 5)
    assert pages == 30
