"""A look card whose merge the owner already said yes to (:mod:`.look_merge`, 2026-12-16)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ae_omni_policies import git_mode, look_merge, prs

SHA = "a" * 40
POLICY = {
    "ask_paths": ["scripts/**", "**/*secret*"],
    "patch_series": {
        "ask_paths_ci": ["**/justfile", "**/*relay*"],
        "inner_ask_paths": ["**/*token*"],
    },
}


@pytest.fixture()
def globs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> look_merge.AskGlobs:
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({"repos": {"Acme/Widgets": POLICY}}))
    monkeypatch.setenv(git_mode.POLICY_FILE_ENV, str(path))
    git_mode._policy_cache.clear()
    found = look_merge.ask_globs("acme/widgets")
    assert found is not None and look_merge.ask_globs("acme/other") is None
    return found


@pytest.fixture(autouse=True)
def _clean() -> None:
    look_merge._idle_since.clear()


@pytest.mark.parametrize(
    ("own", "inner", "want"),
    [
        (["docs/a.md"], ["web/src/a.tsx"], None),
        (["docs/a.md", "justfile"], [], "justfile"),
        (["sub/JustFile"], [], "sub/JustFile"),  # these globs match any case
        (["scripts/run.py"], [], "scripts/run.py"),
        (["Scripts/run.py"], [], None),  # ask_paths keep their case on the pull's own files
        ([], ["web/src/aeTokenDefrag.ts"], "web/src/aeTokenDefrag.ts"),
        ([], ["web/my-token-kit/a.ts"], "web/my-token-kit/a.ts"),  # a folder of that name
        (["docs/token.md"], [], None),  # inner globs never match the pull's own files
    ],
)
def test_own_press_follows_the_gates_file_lists(globs, own, inner, want) -> None:
    assert look_merge.own_press_file(globs, own, inner) == want


def test_a_policy_without_a_patch_series_checks_ask_paths_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({"repos": {"acme/plain": {"ask_paths": [".github/**", 5]}}}))
    monkeypatch.setenv(git_mode.POLICY_FILE_ENV, str(path))
    git_mode._policy_cache.clear()
    found = look_merge.ask_globs("acme/plain")
    assert found == look_merge.AskGlobs((".github/**",), (), ())


def _subject(old: str, new: str, **more: object) -> dict:
    patch = f"@@ -1,3 +1,3 @@\n From x\n-{old}\n+{new}\n body"
    row = {"filename": "patches/0007-relay.patch", "status": "modified", "patch": patch}
    return row | {"additions": 1, "deletions": 1} | more


def test_a_patch_that_was_only_renumbered_is_left_out() -> None:
    moved = _subject("Subject: [PATCH 7/9] Relay", "Subject: [PATCH 7/10] Relay")
    assert prs.gate_paths([moved]) == ([], [])
    for other in (
        _subject("Subject: [PATCH 7/9] Relay", "Subject: [PATCH 7/10] Relay on"),
        _subject("Subject: [PATCH 7/9] Relay", "Subject: [PATCH 7/10] Relay", additions=2),
        _subject("a", "b"),
        moved | {"status": "renamed", "previous_filename": "patches/0006-relay.patch"},
    ):
        assert "patches/0007-relay.patch" in prs.gate_paths([other])[0]


@pytest.mark.parametrize(
    ("yes", "look", "want"),
    [
        ({"head": SHA}, SHA, True),
        ({"head": SHA.upper()}, SHA, True),
        (None, SHA, False),
        ({"head": "b" * 40}, SHA, False),  # a yes for an older commit
        ({"head": SHA}, None, False),  # the look still waits on the owner
        ({"head": SHA}, "b" * 40, False),
    ],
)
def test_a_yes_covers_the_card_only_at_its_commit_with_the_look(yes, look, want) -> None:
    assert look_merge.yes_covers({"sha": SHA}, yes, look) is want


def test_a_yes_stalls_only_after_the_checks_are_done_and_the_chat_sat_idle() -> None:
    done, running = {"ci": {"state": "passing"}}, {"ci": {"state": "pending"}}
    wait = look_merge.STALL_S
    assert not look_merge.stalled("c", done, False, now=0)
    assert not look_merge.stalled("c", done, False, now=wait - 1)
    assert look_merge.stalled("c", done, False, now=wait)
    # The chat works again, or new checks run: the wait starts over.
    assert not look_merge.stalled("c", done, True, now=wait + 1)
    assert not look_merge.stalled("c", done, False, now=wait + 2)
    assert not look_merge.stalled("c", running, False, now=3 * wait)
    assert not look_merge.stalled("c", done, False, now=4 * wait)
    # A failing check the chat does not work on is a stop too.
    assert look_merge.stalled("c", {"ci": {"state": "failing"}}, False, now=5 * wait - 1) is False
    assert look_merge.stalled("c", {"ci": {"state": "failing"}}, False, now=5 * wait)
    # A new yes starts over.
    look_merge.stalled("d", done, False, now=0)
    look_merge.forget("d")
    assert not look_merge.stalled("d", done, False, now=wait)


@pytest.mark.parametrize("pull", [None, {}, {"ci": {"state": "pending"}}])
def test_checks_that_never_report_stall_too_after_a_longer_wait(pull: dict | None) -> None:
    """Review, 2026-12-16: a check that never reports hid the card for the yes's whole day."""
    look_merge.forget("p")
    limit = look_merge.PENDING_STALL_S
    for now in range(0, int(limit), 60):
        assert not look_merge.stalled("p", pull, False, now=now)
    assert look_merge.stalled("p", pull, False, now=limit)


def test_a_gap_between_reads_starts_the_wait_over_but_never_clears_a_stall() -> None:
    """Review, 2026-12-16: with no list read for a while the chat may have worked unseen."""
    done, wait = {"ci": {"state": "passing"}}, look_merge.STALL_S
    look_merge.forget("g")
    look_merge.stalled("g", done, False, now=0)
    assert not look_merge.stalled("g", done, False, now=10 * wait)
    assert not look_merge.stalled("g", done, False, now=11 * wait - 1)
    assert look_merge.stalled("g", done, False, now=11 * wait)
    assert look_merge.stalled("g", done, False, now=20 * wait)
