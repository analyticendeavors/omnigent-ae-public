"""The fleet-state digest, its version token, diff and wake gate (pure; no server needed)."""

from __future__ import annotations

from pathlib import Path

from ae_omni_policies import fleet_state

NOW = 1_800_000_000.0
PR = "https://github.com/o/r/pull/1"


def _parts(**over):
    parts = {
        "now": NOW,
        "rows": [
            {"id": "a", "title": "Build the thing", "status": "working", "elapsed_s": 600},
            {"id": "b", "title": "Old", "status": "reference", "elapsed_s": 5},
            {"id": "h", "title": "Helper", "status": "working", "helper": True, "family": "a"},
        ],
        "waiting": [],
        "stopped": [],
        "pulls": [
            {
                "url": "https://github.com/o/r/pull/1",
                "state": "open",
                "title": "SECRET TITLE",
                "body": "SECRET BODY",
                "ci": {"state": "failing"},
                "sessions": [{"id": "a"}],
            }
        ],
        "deploy": {"state": "held", "held": True, "pending": "unknown"},
        "limit": 3,
    }
    parts.update(over)
    return parts


def test_digest_has_open_sessions_only_and_no_pr_text() -> None:
    digest = fleet_state.build(_parts())
    assert [r["id"] for r in digest["sessions"]] == ["a"]
    assert digest["sessions"][0]["helpers"] == 1
    assert digest["counts"]["reference"] == 1
    flat = str(digest)
    assert "SECRET" not in flat
    assert digest["sessions"][0]["pr"][0]["att"] == "rebrief_ci"


def test_token_ignores_ages_and_moves_with_state() -> None:
    first = fleet_state.build(_parts())
    older = fleet_state.build(_parts(now=NOW + 900))
    older["sessions"][0]["age"] = "99h"
    assert fleet_state.version(first) == fleet_state.version(older)
    done = _parts()
    done["rows"][0]["status"] = "review"
    assert fleet_state.build(done)["v"] != first["v"]


def test_diff_added_removed_changed() -> None:
    old = fleet_state.build(_parts())
    other = _parts()
    other["rows"][0]["status"] = "review"
    other["rows"].append({"id": "c", "title": "New", "status": "working"})
    changes = fleet_state.diff(old, fleet_state.build(other))
    assert [r["id"] for r in changes["added"]] == ["c"]
    assert changes["changed"][0]["id"] == "a" and changes["changed"][0]["s"] == "review"
    assert fleet_state.diff(old, old) == {}
    gone = fleet_state.build(_parts(rows=[]))
    assert fleet_state.diff(old, gone)["removed"] == ["a"]


def test_wake_rules() -> None:
    quiet = _parts(pulls=[])
    digest = fleet_state.build(quiet)
    assert fleet_state.wake(None, digest, NOW) == (True, "first look")
    seen = {"digest": digest, "last_wake_at": NOW}
    assert fleet_state.wake(seen, digest, NOW + 60) == (False, "no change")
    assert fleet_state.wake(seen, digest, NOW + fleet_state.BACKSTOP_S) == (True, "backstop")
    moved = _parts(pulls=[])
    moved["rows"][0]["status"] = "review"
    assert fleet_state.wake(seen, fleet_state.build(moved), NOW + 60)[0]
    owed = fleet_state.build(_parts())
    # A re-brief still owed is quiet once the chat has looked at that very digest.
    assert fleet_state.wake({"digest": owed, "last_wake_at": NOW}, owed, NOW + 60)[0] is False
    assert fleet_state.wake(None, owed, NOW)[0] is True
    owed_done = fleet_state.build(_parts(rebriefed=[PR + "\x00ci"]))
    assert not fleet_state.wake({"digest": owed_done, "last_wake_at": NOW}, owed_done, NOW + 60)[0]


def test_seen_store_round_trip_cap_and_broken_file(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    store = fleet_state.SeenStore(path)
    for n in range(5):
        store.update("u", f"s{n}", v=str(n))
    assert len([k for k in store._rows if k.startswith("u\x00")]) == fleet_state.PER_USER
    again = fleet_state.SeenStore(path)
    assert again.get("u", "s4") == {**store.get("u", "s4")}
    assert again.get("u", "s0") is None and again.get("other", "s4") is None
    path.write_text("{not json", encoding="utf-8")
    assert fleet_state.SeenStore(path).get("u", "s4") is None


def _seen(digest):
    return {"digest": digest, "last_wake_at": NOW}


def test_a_recorded_rebrief_counts_only_for_the_same_problem() -> None:
    """H1: the original brief naming the PR never counts; a new problem wakes once."""
    # No record (the brief or a child report that names the PR leaves none): not re-briefed.
    owed = fleet_state.build(_parts())
    assert "rebriefed" not in owed["sessions"][0]["pr"][0]
    # A recorded CI re-brief: re-briefed, and repeated gate calls stay quiet.
    done = fleet_state.build(_parts(rebriefed=[PR + "\x00ci"]))
    assert done["sessions"][0]["pr"][0]["rebriefed"] is True
    for later in (60, 3600):
        assert not fleet_state.wake(_seen(done), done, NOW + later)[0]
    # The conflict problem arrives on the same PR: the CI record does not cover it, wake once.
    pulls = _parts()["pulls"]
    pulls[0]["mergeable"] = {"state": "conflicted"}
    pulls[0]["ci"] = {"state": "passing"}
    conflict = fleet_state.build(_parts(pulls=pulls, rebriefed=[PR + "\x00ci"]))
    assert "rebriefed" not in conflict["sessions"][0]["pr"][0]
    assert fleet_state.wake(_seen(done), conflict, NOW + 60)[0]
    # After the chat re-briefs the conflict and looks, the same state is quiet.
    both = fleet_state.build(_parts(pulls=pulls, rebriefed=[PR + "\x00ci", PR + "\x00conflict"]))
    assert not fleet_state.wake(_seen(both), both, NOW + 60)[0]


def test_wake_key_sees_a_new_question_a_longer_hold_and_a_new_needs_look_line() -> None:
    def digest(**over):
        base = {
            "waiting": [{"id": "a", "kind": "gate", "next": "Ship it?"}],
            "deploy": {"state": "held", "held": True, "hold_until": "T1", "pending": "unknown"},
            "needs_look": ["one problem"],
        }
        return fleet_state.build(_parts(pulls=[], **(base | over)))

    base = digest()
    assert not fleet_state.wake(_seen(base), digest(), NOW + 60)[0]
    new_question = digest(waiting=[{"id": "a", "kind": "gate", "next": "Another question?"}])
    assert fleet_state.wake(_seen(base), new_question, NOW + 60)[0]
    longer = digest(
        deploy={"state": "held", "held": True, "hold_until": "T2", "pending": "unknown"}
    )
    assert fleet_state.wake(_seen(base), longer, NOW + 60)[0]
    swapped = digest(needs_look=["a different problem"])
    assert fleet_state.wake(_seen(base), swapped, NOW + 60)[0]


def test_pr_order_does_not_move_the_token_or_the_wake_key() -> None:
    def pull(n):
        return {
            "url": f"https://github.com/o/r/pull/{n}",
            "state": "open",
            "ci": {"state": "passing"},
            "sessions": [{"id": "a"}],
        }

    one = fleet_state.build(_parts(pulls=[pull(1), pull(2)]))
    two = fleet_state.build(_parts(pulls=[pull(2), pull(1)]))
    assert one["v"] == two["v"]
    assert fleet_state.wake_key(one) == fleet_state.wake_key(two)
    assert not fleet_state.wake(_seen(one), two, NOW + 60)[0]


def test_a_failed_source_wakes_once_then_stays_quiet_until_it_changes() -> None:
    ok = fleet_state.build(_parts(pulls=[]))
    failing = fleet_state.build(_parts(pulls=[], sources=["pull requests: rate limited"]))
    assert fleet_state.wake(_seen(ok), failing, NOW + 60)[0]
    # The chat looked (seen now carries the failure): three more gate calls stay quiet.
    for n in range(1, 4):
        assert not fleet_state.wake(_seen(failing), failing, NOW + 60 * n)[0]
    other = fleet_state.build(_parts(pulls=[], sources=["pull requests: forbidden"]))
    assert fleet_state.wake(_seen(failing), other, NOW + 60)[0]


def test_a_merged_pr_is_closeout_housekeeping_not_a_user_move() -> None:
    merged = {"url": PR, "state": "merged", "sessions": [{"id": "a"}]}
    row = fleet_state.build(_parts(pulls=[merged]))["sessions"][0]
    assert row["closeout"] is True and row["move"] == "agent"
    asked = _parts(pulls=[merged], waiting=[{"id": "a", "kind": "gate", "next": "Q?"}])
    assert fleet_state.build(asked)["sessions"][0]["move"] == "user"


def test_failed_rows_orphan_prs_due_lot_items_and_the_deploy_why() -> None:
    parts = _parts(
        pulls=[{"url": "https://github.com/o/r/pull/9", "state": "open", "sessions": []}],
        lot_due=[{"t": "Draft plan", "url": "https://tasks/1"}] * 5,
        deploy={"state": "held", "held": True, "pending": "unknown", "why": "held until 03:00Z"},
    )
    parts["rows"][0]["failed"] = True
    digest = fleet_state.build(parts)
    assert digest["sessions"][0]["failed"] is True and digest["sessions"][0]["move"] == "user"
    assert digest["orphan_prs"] == {"n": 1, "urls": ["https://github.com/o/r/pull/9"]}
    assert len(digest["lot_due"]) == 3 and digest["lot_due"][0]["t"] == "Draft plan"
    assert digest["deploy"]["why"] == "held until 03:00Z"


def test_a_question_in_a_helper_is_its_leads_move() -> None:
    parts = _parts(
        pulls=[], waiting=[{"id": "h", "lead": "a", "kind": "awaiting", "next": "Allow it?"}]
    )
    digest = fleet_state.build(parts)
    assert digest["sessions"][0]["move"] == "user" and digest["counts"]["waiting"] == 1


def test_the_master_chats_row_is_never_evicted(tmp_path: Path) -> None:
    store = fleet_state.SeenStore(tmp_path / "s.json")
    store.update("u", "master", protect="master", v="m")
    for n in range(6):
        store.update("u", f"other{n}", protect="master", v=str(n))
    assert store.get("u", "master") is not None
    assert len([k for k in store._rows if k.startswith("u\x00")]) == fleet_state.PER_USER
