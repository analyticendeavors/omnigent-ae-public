"""Per-item pruning of a kept chat folder's ``scratchpad`` (2026-12-07). Temp folders only."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from test_box_cleanup import ME, NOW, UUID_A, UUID_B, age, age_tree, put, run, session

from ae_omni_policies import box_cleanup, box_health_relay, box_health_scan


def kept_session(root: Path) -> Path:
    """A chat folder that stays whole because something in it changed just now."""
    path = session(root, days=5)
    put(path / "tasks" / "live.txt")  # fresh: the session is "recent"
    return path


def plan_items(root: Path, **kw: object) -> box_cleanup.Plan:
    kw.setdefault("item_days", 7)
    return box_cleanup.plan_claude_scratch(
        [str(root)],
        now=NOW,
        stale_days=2,
        uid=ME,
        budget=box_health_scan.Budget(10_000, 30),
        clock=box_cleanup.Clock(),
        **kw,  # type: ignore[arg-type]
    )


def old_item(sess: Path, name: str, days: float = 10) -> Path:
    item = sess / "scratchpad" / name
    put(item / "data.bin", "x" * 4096)
    age_tree(item, days)
    return item


def names(plan: box_cleanup.Plan) -> set[str]:
    return {Path(c.path).name for c in plan.items}


def test_old_item_in_a_recent_session_is_a_candidate_and_the_fresh_sibling_kept(
    tmp_path: Path,
) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    old_item(sess, "old")
    put(sess / "scratchpad" / "fresh" / "f.txt")
    plan = plan_items(root)
    assert names(plan) == {"old"}
    assert plan.item_skipped["recent"] == 1
    # The session itself is counted once, as kept, and the folder totals stay at zero.
    assert plan.skipped["recent"] == 1
    assert (plan.count, plan.files, plan.bytes) == (0, 0, 0)
    assert plan.item_count == 1 and plan.item_bytes > 0
    assert plan.items[0].group == box_cleanup.ITEM_GROUP


def test_no_item_days_means_no_items(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    old_item(kept_session(root), "old")
    assert plan_items(root, item_days=None).item_count == 0


def test_an_item_with_old_mtime_but_a_fresh_file_atime_is_kept(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    item = old_item(sess, "read-lately")
    os.utime(item / "data.bin", (NOW, NOW - 10 * 86400))  # read now, written 10 days ago
    os.utime(item, (NOW - 10 * 86400, NOW - 10 * 86400))
    assert plan_items(root).item_count == 0
    assert plan_items(root).item_skipped["recent"] == 1


def test_a_fresh_directory_atime_alone_does_not_keep_an_item(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    item = old_item(sess, "listed")
    os.utime(item, (NOW, NOW - 10 * 86400))  # a scan read the folder just now
    assert names(plan_items(root)) == {"listed"}


def _vcs(sess: Path) -> None:
    put(sess / "scratchpad" / "gitfile" / "sub" / ".git", "gitdir: /elsewhere")
    (sess / "scratchpad" / "gitdir" / ".git" / "refs").mkdir(parents=True)
    put(sess / "scratchpad" / "gitdir" / "x.txt")
    put(sess / "scratchpad" / "hg" / ".hg" / "store")
    put(sess / "scratchpad" / "svn" / "a" / ".svn" / "entries")
    put(sess / "scratchpad" / "bare.git" / "config")
    for sub in ("objects", "refs"):
        (sess / "scratchpad" / "bareshape" / sub).mkdir(parents=True)
    put(sess / "scratchpad" / "bareshape" / "HEAD", "ref: refs/heads/main")
    put(sess / "scratchpad" / ".git", "gitdir: /x")  # a top-level entry named .git


def test_any_vcs_checkout_keeps_its_item(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    _vcs(sess)
    old_item(sess, "plain")
    age_tree(sess / "scratchpad", 10)
    plan = plan_items(root)
    assert names(plan) == {"plain"}
    assert plan.item_skipped["git"] == 7


@pytest.mark.parametrize("kind", ["symlink", "file"])
def test_a_scratchpad_that_is_a_link_or_a_file_is_not_entered(tmp_path: Path, kind: str) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    real = tmp_path / "elsewhere"
    put(real / "old" / "f.txt")
    age_tree(real, 10)
    if kind == "symlink":
        (sess / "scratchpad").symlink_to(real)
    else:
        put(sess / "scratchpad", "not a folder")
    assert plan_items(root).item_count == 0


@pytest.mark.parametrize("why", ["locked", "live", "running", "capped"])
def test_a_locked_live_running_or_capped_session_is_never_descended(
    tmp_path: Path, why: str
) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    old_item(sess, "old")
    kw: dict[str, object] = {}
    if why == "locked":
        info = os.lstat(sess)
        kw["locks"] = frozenset({(os.major(info.st_dev), os.minor(info.st_dev), info.st_ino)})
    elif why == "live":
        kw["live"] = {str(sess)}
    elif why == "running":
        kw["targets"] = [str(sess / "tasks")]
    else:
        kw["group_max_entries"] = 2
    assert plan_items(root, **kw).item_count == 0


def test_a_symlink_entry_is_counted_and_never_followed_or_removed(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    outside = tmp_path / "outside"
    put(outside / "precious.txt")
    age_tree(outside, 30)
    (sess / "scratchpad").mkdir(exist_ok=True)
    (sess / "scratchpad" / "link").symlink_to(outside)
    old_item(sess, "old")
    plan = plan_items(root)
    assert names(plan) == {"old"} and plan.item_skipped["symlink"] == 1
    out = run(plan, root)
    assert out.removed_items == 1
    assert (outside / "precious.txt").exists() and (sess / "scratchpad" / "link").is_symlink()


def test_removal_takes_only_the_item_and_keeps_the_chat_folder(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    item = old_item(sess, "old")
    plan = plan_items(root)
    out = run(plan, root)
    assert (out.removed, out.bytes_freed) == (0, 0)
    assert out.removed_items == 1 and out.bytes_items > 0
    assert not item.exists() and (sess / "tasks" / "live.txt").exists()


def test_a_file_written_into_an_item_after_planning_keeps_it(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    item = old_item(kept_session(root), "old")
    plan = plan_items(root)
    put(item / "late.txt")
    out = run(plan, root)
    assert out.removed_items == 0 and out.skipped["recent"] == 2 and item.exists()


def test_a_scratchpad_swapped_for_a_symlink_after_planning_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    item = old_item(sess, "old")
    plan = plan_items(root)
    real = sess / "moved"
    (sess / "scratchpad").rename(real)
    (sess / "scratchpad").symlink_to(real)
    out = run(plan, root)
    assert out.removed_items == 0 and (real / "old" / "data.bin").exists()
    assert not item.parent.is_dir() or item.parent.is_symlink()


def test_a_scratchpad_replaced_by_another_folder_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    old_item(sess, "old")
    plan = plan_items(root)
    (sess / "scratchpad").rename(sess / "moved")
    other = put(sess / "scratchpad" / "old" / "data.bin")
    age_tree(sess / "scratchpad", 10)
    out = run(plan, root)
    assert out.removed_items == 0 and other.exists() and out.skipped["changed"] == 1


def test_a_hard_linked_file_adds_no_freed_bytes(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    item = old_item(sess, "old")
    keep = tmp_path / "elsewhere.bin"
    put(keep, "y" * 8192)
    os.link(keep, item / "linked.bin")
    age_tree(item, 10)
    plan = plan_items(root)
    assert plan.items[0].bytes < 8192 + 4096 + 8192  # the linked file's blocks are not counted
    assert plan.items[0].files == 3


def test_a_file_item_is_judged_by_its_atime_too(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    old = put(sess / "scratchpad" / "old.txt")
    read = put(sess / "scratchpad" / "read.txt")
    age(old, 10)
    os.utime(read, (NOW, NOW - 10 * 86400))
    age(sess / "scratchpad", 10)
    plan = plan_items(root)
    assert names(plan) == {"old.txt"}
    assert run(plan, root).removed_items == 1 and not old.exists() and read.exists()


def test_the_removal_walk_budget_covers_the_planning_share() -> None:
    remover = box_cleanup.Remover(["/x"], ME, walk_entries=250_000)
    assert remover._walk_entries >= 250_000
    assert box_cleanup.Remover(["/x"], ME)._walk_entries >= box_health_scan.GROUP_MAX_ENTRIES


def test_host_run_removes_items_only_when_asked(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    sess = kept_session(root)
    item = old_item(sess, "old")
    base: dict[str, Any] = {
        "roots": [str(root)],
        "tmp": str(tmp),
        "now": NOW,
        "stale_days": 2,
        "max_entries": 10_000,
        "max_seconds": 30,
    }
    off = box_cleanup.host_run("claude_scratch", proc=str(tmp_path / "noproc"), **base)
    assert off.removed_items == 0
    assert item.exists()
    out = box_cleanup.host_run(
        "claude_scratch",
        proc=str(tmp_path / "noproc"),
        locks_path=str(tmp_path / "nolocks"),
        item_days=7,
        **base,
    )
    assert out.removed_items == 1 and out.removed == 0 and not item.exists()


def test_dry_run_counts_items_apart_from_folders(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    old_item(kept_session(root), "old")
    session(root, uuid=UUID_B, days=5)
    counts = box_cleanup.dry_run_counts(
        roots=[str(root)],
        tmp=str(tmp_path),
        now=NOW,
        stale_days=2,
        max_entries=10_000,
        max_seconds=30,
        proc=str(tmp_path / "noproc"),
        locks_path=str(tmp_path / "nolocks"),
        item_days=7,
    )
    assert counts["claude_scratch"]["count"] == 1
    assert counts["scratch_items"]["count"] == 1 and counts["scratch_items"]["bytes"] > 0
    assert box_cleanup.ITEM_GROUP not in box_cleanup.dry_run_counts(
        roots=[str(root)],
        tmp=str(tmp_path),
        now=NOW,
        stale_days=2,
        max_entries=10_000,
        max_seconds=30,
    )


@pytest.mark.parametrize(
    ("given", "stale", "want"),
    [
        (7, 2, 7),
        (0, 2, 7),
        (-1, 2, 7),
        (float("nan"), 2, 7),
        (float("inf"), 2, 7),
        (1, 2, 2),
        (3, 5, 5),
        (3, 1, 3),
        (0.5, 1, 2),
    ],
)
def test_item_days_floor_and_bad_values(given: float, stale: float, want: float) -> None:
    assert box_cleanup.item_days_for(given, stale) == want


@pytest.mark.parametrize(
    ("raw", "want"),
    [("", 7), ("0", 7), ("-1", 7), ("nan", 7), ("inf", 7), ("junk", 7), ("10", 10), ("1.5", 1.5)],
)
def test_the_setting_parses_safely(raw: str, want: float) -> None:
    settings = box_health_relay.settings_from_env({"AE_BOX_HEALTH_ITEM_DAYS": raw}, home="/h")
    assert settings.item_days == want


def test_the_setting_has_helper_text() -> None:
    from ae_omni_policies import box_health

    row = next(s for s in box_health.HOST_SETTINGS if s.name == "AE_BOX_HEALTH_ITEM_DAYS")
    assert row.default == "7" and "scratchpad" in row.hint and "relatime" in row.hint
    assert UUID_A  # shared fixture import kept for the session helper


@pytest.mark.parametrize("kind", ["dir", "file"])
def test_a_shared_lock_on_the_chat_folder_keeps_its_items(tmp_path: Path, kind: str) -> None:
    import fcntl

    root = tmp_path / "claude"
    sess = kept_session(root)
    if kind == "dir":
        item = old_item(sess, "old")
    else:
        item = put(sess / "scratchpad" / "old.txt")
        age(item, 10)
        age(sess / "scratchpad", 10)
    plan = plan_items(root)
    assert plan.item_count == 1
    guard = os.open(sess, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(guard, fcntl.LOCK_SH)  # the temp guard's lock on a live chat
        out = run(plan, root)
        assert out.removed_items == 0 and out.skipped["locked"] == 1 and item.exists()
    finally:
        os.close(guard)
    assert run(plan, root).removed_items == 1 and not item.exists()


def test_a_chat_a_process_works_in_after_planning_keeps_its_items(tmp_path: Path) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    item = old_item(sess, "old")
    plan = plan_items(root)
    proc = tmp_path / "proc" / "1"
    (proc / "fd").mkdir(parents=True)
    os.symlink(sess / "tasks", proc / "cwd")
    remover = box_cleanup.Remover([str(root)], ME, proc=str(tmp_path / "proc"))
    # busy_targets skips other users' pids; this fake pid dir is ours, so it counts.
    out = box_cleanup.run_plan(plan, remover)
    assert out.removed_items == 0 and out.skipped["running"] == 1 and item.exists()


def test_a_rename_and_replace_after_the_open_deletes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    old_item(sess, "old")
    plan = plan_items(root)
    real = box_cleanup.prove_item_fd
    moved = sess / "moved"

    def swap_then_prove(fd: int, name: str, uid: int, budget: object) -> box_cleanup.Proof:
        (sess / "scratchpad").rename(moved)
        put(moved / "old" / "fresh.txt")  # a chat writes into the original item
        put(sess / "scratchpad" / "old" / "data.bin")  # an old look-alike at the path
        age_tree(sess / "scratchpad", 10)
        return real(fd, name, uid, budget)  # type: ignore[arg-type]

    monkeypatch.setattr(box_cleanup, "prove_item_fd", swap_then_prove)
    out = run(plan, root)
    assert out.removed_items == 0
    assert (moved / "old" / "fresh.txt").exists()
    assert (sess / "scratchpad" / "old" / "data.bin").exists()


def test_a_rename_and_replace_after_the_proof_is_refused_by_the_path_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "claude"
    sess = kept_session(root)
    old_item(sess, "old")
    plan = plan_items(root)
    real = box_cleanup.prove_item_fd

    def prove_then_swap(fd: int, name: str, uid: int, budget: object) -> box_cleanup.Proof:
        proof = real(fd, name, uid, budget)  # type: ignore[arg-type]
        (sess / "scratchpad").rename(sess / "moved")
        put(sess / "scratchpad" / "old" / "data.bin")
        return proof

    monkeypatch.setattr(box_cleanup, "prove_item_fd", prove_then_swap)
    out = run(plan, root)
    assert out.removed_items == 0 and out.skipped["changed"] == 1
    assert (sess / "moved" / "old" / "data.bin").exists()


def test_the_last_hour_item_count_resets_when_a_pass_removes_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ae_omni_policies import box_health

    box_health_relay.last_auto_items = box_health.AutoItems(count=9, bytes=9)
    settings = box_health_relay.settings_from_env({})
    settings.cleanup, settings.dry_run = True, False

    def boom(*_a: object, **_k: object) -> box_cleanup.Outcome:
        raise box_cleanup.Refused("no")

    monkeypatch.setattr(box_cleanup, "host_run", boom)
    box_health_relay.auto_clean_host(
        settings, box_health_relay.SubprocessRunner(), now=0.0, home="/nonexistent"
    )
    assert box_health_relay.last_auto_items == box_health.AutoItems(count=0, bytes=0)
