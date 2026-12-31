"""The session progress record (2026-11-30): store, read-time facts and the finish time."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from ae_omni_policies import (
    cards,
    continuation,
    labels,
    merge_watch,
    preset_runs,
    progress,
    prs,
    report_push,
    router,
)
from ae_omni_policies.progress import Child, Facts, Helper, Message, ProgressPost
from ae_omni_policies.schedules import CHECKIN_TEXT

NOW = 1_000_000.0


@pytest.fixture(autouse=True)
def _state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> progress.ProgressState:
    monkeypatch.setenv(progress.STATE_FILE_ENV, str(tmp_path / "progress.json"))
    progress.reset_shared()
    prs.reset_cache()
    yield progress.shared_state()
    progress.reset_shared()
    prs.reset_cache()


def cp(cid: str, ask: str = "a1", **kw: Any) -> dict[str, Any]:
    return {
        "id": cid,
        "ask": ask,
        "name": kw.pop("name", cid),
        "kind": kw.pop("kind", "build"),
        "owner": kw.pop("owner", "lead"),
        "state": kw.pop("state", "next"),
        **kw,
    }


def post(
    *cps: dict[str, Any], asks: list[dict[str, Any]] | None = None, **kw: Any
) -> ProgressPost:
    return ProgressPost.model_validate(
        {"asks": asks or [{"id": "a1", "title": "First ask"}], "checkpoints": list(cps), **kw}
    )


def record(*cps: dict[str, Any], **kw: Any) -> dict[str, Any]:
    full = [{"started_at": None, "ended_at": None, **c} for c in cps]
    return {
        "asks": kw.pop("asks", [{"id": "a1", "title": "First ask", "at": NOW}]),
        "checkpoints": full,
        "replies": kw.pop("replies", []),
        "finish_log": kw.pop("finish_log", []),
        "first_write_at": NOW - 600,
    }


def kinds(learned: dict[str, int]) -> dict[str, int]:
    """The per-kind entries of a learned table, without model keys or p90 entries."""
    return {k: v for k, v in learned.items() if "/" not in k and ":" not in k}


def rows(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["id"]: r for ask in view["asks"] for r in ask["checkpoints"]}


# -- the store


def test_store_round_trip_and_times_survive_a_rewrite(_state: progress.ProgressState) -> None:
    progress.write_record(_state, "s1", post(cp("c1", state="running")), Facts(), NOW)
    first = progress.read_record(progress.ProgressState(_state.path), "s1")
    assert first is not None and first["first_write_at"] == NOW
    assert first["checkpoints"][0]["started_at"] == NOW
    assert first["asks"][0]["at"] == NOW
    # A rewrite later keeps the first stamps and stamps the end.
    progress.write_record(
        _state, "s1", post(cp("c1", state="done"), replies=["m1"]), Facts(), NOW + 300
    )
    progress.write_record(
        _state, "s1", post(cp("c1", state="done"), replies=["m2"]), Facts(), NOW + 400
    )
    again = progress.read_record(_state, "s1")
    assert again is not None
    assert again["checkpoints"][0]["started_at"] == NOW
    assert again["checkpoints"][0]["ended_at"] == NOW + 300
    assert again["asks"][0]["at"] == NOW and again["first_write_at"] == NOW
    assert again["replies"] == ["m1", "m2"]


def test_helper_owned_checkpoints_get_no_lead_stamp(_state: progress.ProgressState) -> None:
    written = progress.write_record(
        _state, "s1", post(cp("c1", owner="agent:Build it", state="running")), Facts(), NOW
    )
    assert written["checkpoints"][0]["started_at"] is None


def test_the_post_refuses_bad_shapes() -> None:
    with pytest.raises(ValidationError):
        post(cp("c1", ask="nope"))
    with pytest.raises(ValidationError):
        post(cp("c1", owner="someone"))
    with pytest.raises(ValidationError):
        post(cp("c1"), cp("c1"))
    # An unknown after id is the record's call (it may be a finished step): see write_record.
    with pytest.raises(progress.RecordInvalid, match="unknown checkpoints"):
        progress.write_record(
            progress.shared_state(), "s1", post(cp("c1", after=["c9"])), Facts(), NOW
        )
    with pytest.raises(ValidationError):
        post(cp("c1", after=["c1"]))
    with pytest.raises(ValidationError):
        post(cp("c1", name="x" * 121))
    with pytest.raises(ValidationError):
        ProgressPost.model_validate({"asks": [], "checkpoints": [], "extra": 1})
    with pytest.raises(ValidationError):
        post(*[cp(f"c{i}") for i in range(61)])
    assert post(cp("c1", owner="pr:acme/web#12"), cp("c2", owner="session:conv_x"))


def test_finish_log_records_a_new_ask_that_moves_the_finish(
    _state: progress.ProgressState,
) -> None:
    progress.write_record(_state, "s1", post(cp("c1")), Facts(), NOW)
    first = progress.read_record(_state, "s1")
    assert first is not None and first["finish_log"] == [
        {
            "at": NOW,
            "ask": "a1",
            "before": None,
            "after": int(NOW + 40 * 60),
        }
    ]
    assert first["machine_log"] == [{"at": NOW, "before": None, "after": int(NOW + 40 * 60)}]
    asks = [{"id": "a1", "title": "First"}, {"id": "a2", "title": "Second"}]
    progress.write_record(
        _state,
        "s1",
        post(
            cp("c1"),
            cp("c2", ask="a2", kind="review", owner="agent:Review", size_min=48),
            asks=asks,
        ),
        Facts(),
        NOW,
    )
    later = progress.read_record(_state, "s1")
    assert later is not None and later["finish_log"][-1] == {
        "at": NOW,
        "ask": "a2",
        "before": int(NOW + 40 * 60),
        "after": int(NOW + 48 * 60),
    }
    view = progress.reconcile(later, Facts(), NOW)
    # The first ask had no finish before it, so only the second one counts as a move.
    assert view["moved"] == {"before": int(NOW + 40 * 60), "after": int(NOW + 48 * 60), "asks": 1}
    assert [a["added_min"] for a in view["asks"]] == [None, 8]
    # Rewriting without a new ask adds nothing to finish_log; the machine move goes to its own log.
    progress.write_record(
        _state, "s1", post(cp("c1", state="done"), cp("c2", ask="a2"), asks=asks), Facts(), NOW
    )
    stored = progress.read_record(_state, "s1")
    assert stored is not None and len(stored["finish_log"]) == 2
    assert len(stored["machine_log"]) == 3 and stored["machine_log"][-1]["at"] == NOW


def test_moved_summarises_the_whole_log_and_each_ask_carries_its_minutes() -> None:
    rec = record(cp("c1"))
    rec["asks"] = [{"id": i, "title": i, "at": NOW} for i in ("a1", "a2", "a3", "a4")]
    rec["finish_log"] = [
        {"at": NOW, "ask": "a1", "before": None, "after": NOW + 600},
        {"at": NOW, "ask": "a2", "before": NOW + 600, "after": NOW + 900},
        {"at": NOW, "ask": "a3", "before": NOW + 900, "after": NOW + 1560},
    ]
    view = progress.reconcile(rec, Facts(), NOW)
    assert view["moved"] == {"before": NOW + 600, "after": NOW + 1560, "asks": 2}
    assert {a["id"]: a["added_min"] for a in view["asks"]} == {
        "a1": None,
        "a2": 5,
        "a3": 11,
        "a4": None,
    }
    rec["finish_log"] = []
    assert progress.reconcile(rec, Facts(), NOW)["moved"] is None


def test_an_ask_whose_write_pulled_the_finish_earlier_moved_nothing() -> None:
    rec = record(cp("a"))
    rec["finish_log"] = [{"ask": "a1", "before": NOW + 1200, "after": NOW + 480, "at": NOW}]
    view = progress.reconcile(rec, Facts(), NOW)
    assert view["moved"] is None
    assert [a["added_min"] for a in view["asks"]] == [None]


def test_a_mixed_finish_log_counts_only_the_entries_that_added_time() -> None:
    rec = record(cp("a"))
    rec["asks"] = [{"id": key, "title": key, "at": NOW} for key in ("a1", "a2", "a3")]
    rec["finish_log"] = [
        {"ask": "a1", "before": NOW + 600, "after": NOW + 900, "at": NOW},
        {"ask": "a2", "before": NOW + 900, "after": NOW + 180, "at": NOW},
        # Under a minute later: nothing to report.
        {"ask": "a3", "before": NOW + 180, "after": NOW + 239, "at": NOW},
    ]
    view = progress.reconcile(rec, Facts(), NOW)
    assert view["moved"] == {"before": NOW + 600, "after": NOW + 900, "asks": 1}
    assert {a["id"]: a["added_min"] for a in view["asks"]} == {"a1": 5, "a2": None, "a3": None}


@pytest.mark.parametrize(
    ("spans", "after", "asks"),
    [
        # The finish was pulled earlier between two asks.
        ([(600, 900), (900, 180), (180, 480)], 1200, 2),
        # And after the last one.
        ([(600, 900), (900, 1200), (1200, 180)], 1200, 2),
    ],
)
def test_the_finish_move_is_the_sum_of_what_asks_added(spans, after, asks) -> None:
    rec = record(cp("a"))
    rec["finish_log"] = [
        {"ask": f"a{index}", "before": NOW + start, "after": NOW + end, "at": NOW}
        for index, (start, end) in enumerate(spans, 1)
    ]
    view = progress.reconcile(rec, Facts(), NOW)
    assert view["moved"] == {"before": NOW + 600, "after": NOW + after, "asks": asks}


def test_each_checkpoint_carries_its_effective_dependencies() -> None:
    view = progress.reconcile(
        record(
            cp("a", size_min=5),
            cp("b", size_min=5),
            cp("c", size_min=5, after=[]),
            cp("d", size_min=5, after=["a", "c"]),
            cp("e", ask="a2"),
            asks=[
                {"id": "a1", "title": "One", "at": NOW},
                {"id": "a2", "title": "Two", "at": NOW},
            ],
        ),
        Facts(),
        NOW,
    )
    got = rows(view)
    assert {k: v["after"] for k, v in got.items()} == {
        "a": [],
        "b": ["a"],
        "c": [],
        "d": ["a", "c"],
        "e": [],
    }
    for row in got.values():
        assert {"after", "remaining_min", "over"} <= set(row)


# -- owners in reconcile


def test_each_owner_type_takes_its_facts() -> None:
    facts = Facts(
        children={
            "k1": Child("k1", "Builder", labels.REVIEW, False, False, NOW - 900, NOW - 60, (3, 4)),
            "k2": Child("k2", "Fixer", labels.WORKING, True, False, NOW - 120, NOW - 5),
        },
        helpers=[Helper("h1", "Review the diff", True, NOW - 60, None)],
        prs={"acme/web#7": {"state": "merged"}, "acme/web#8": {"state": "closed"}},
    )
    view = progress.reconcile(
        record(
            cp("lead", state="running", started_at=NOW - 60),
            cp("kid", owner="session:k1"),
            cp("kid2", owner="session:k2"),
            cp("help", owner="agent:Review the diff", kind="review"),
            cp("merged", owner="pr:acme/web#7", kind="check"),
            cp("closed", owner="pr:Acme/Web#8", kind="check"),
            cp("miss", owner="pr:acme/web#9", kind="check", state="running"),
            cp("you", owner="user", kind="check"),
        ),
        facts,
        NOW,
    )
    got = rows(view)
    assert got["lead"]["state"] == "running" and got["lead"]["owner_label"] == "Lead"
    assert got["kid"]["state"] == "done" and got["kid"]["count"] == [3, 4]
    assert got["kid"]["ended_at"] == NOW - 60 and got["kid"]["owner_label"] == "Builder"
    assert got["kid2"]["state"] == "running" and got["kid2"]["ended_at"] is None
    assert got["help"]["state"] == "running" and got["help"]["started_at"] == NOW - 60
    assert got["merged"]["state"] == "done"
    assert got["closed"]["state"] == "dropped"
    assert got["miss"]["state"] == "running"  # a cache miss leaves the lead's word
    assert got["you"]["owner_label"] == "You"
    assert view["counts"] == {
        "done": 2,
        "running": 4,
        "total": 7,
        "left": 5,
        "on_you": 0,  # the user step is still behind open work
        "on_you_now": 0,
        "waiting": 1,
        "merging": 0,
    }


def test_repeated_helper_descriptions_match_oldest_to_oldest() -> None:
    finished = Helper("h1", "Review", False, NOW - 900, NOW - 600)
    one = progress.reconcile(
        record(
            cp("c1", owner="agent:Review", kind="review", state="done"),
            cp("c2", owner="agent:Review", kind="review"),
        ),
        Facts(helpers=[finished]),
        NOW,
    )
    got = rows(one)
    assert got["c1"]["state"] == "done" and got["c1"]["ended_at"] == NOW - 600
    assert got["c2"]["state"] == "next"  # no helper left: the lead's word stands
    two = progress.reconcile(
        record(
            cp("f1", owner="agent:Fix check", kind="check"),
            cp("f2", owner="agent:Fix check", kind="check"),
        ),
        Facts(helpers=[Helper("h2", "Fix check", True, NOW - 30, None), finished]),
        NOW,
    )
    assert rows(two)["f1"]["state"] == "running"  # "Review" is another description
    assert rows(two)["f2"]["state"] == "next"
    later = Helper("h3", "Fix check", False, NOW - 400, NOW - 300)
    three = rows(
        progress.reconcile(
            record(
                cp("f1", owner="agent:Fix check", kind="check"),
                cp("f2", owner="agent:Fix check", kind="check"),
            ),
            Facts(helpers=[Helper("h2", "Fix check", True, NOW - 30, None), later]),
            NOW,
        )
    )
    assert three["f1"]["state"] == "done" and three["f1"]["ended_at"] == NOW - 300
    assert three["f2"]["state"] == "running" and three["f2"]["started_at"] == NOW - 30


def test_a_dropped_checkpoint_stays_dropped() -> None:
    facts = Facts(children={"k1": Child("k1", "B", None, True, False, NOW, NOW)})
    view = progress.reconcile(record(cp("c", owner="session:k1", state="dropped")), facts, NOW)
    assert rows(view)["c"]["state"] == "dropped" and view["counts"]["total"] == 0


# -- unplaced messages


def test_unplaced_lists_unfiled_messages_and_marks_stale_ones() -> None:
    facts = Facts(
        messages=[
            Message("m4", NOW - 10, "newest"),
            Message("m3", NOW - 100, "a reply"),
            Message("m2", NOW - 200, "the ask"),
            Message("m1", NOW - 300, "older"),
        ],
        replies_at=[NOW - 250, NOW - 150, NOW - 5],
    )
    rec = record(
        cp("c1"),
        asks=[{"id": "a1", "title": "First", "message_id": "m2", "at": NOW}],
        replies=["m3"],
    )
    view = progress.reconcile(rec, facts, NOW)
    assert [(u["id"], u["stale"]) for u in view["unplaced"]] == [("m4", False), ("m1", True)]


@dataclass
class Store:
    items: list[Any] = field(default_factory=list)  # newest first
    convs: dict[str, Any] = field(default_factory=dict)
    kids: list[Any] = field(default_factory=list)

    def list_items(self, session_id: str, **kw: Any) -> Any:
        return SimpleNamespace(data=self.items, has_more=False, last_id=None)

    def get_conversation(self, session_id: str) -> Any:
        return self.convs.get(session_id)

    def list_conversations(self, **kw: Any) -> Any:
        return SimpleNamespace(data=self.kids, has_more=False, last_id=None)


def _item(iid: str, at: float, role: str, text: str, **data: Any) -> Any:
    return SimpleNamespace(
        id=iid,
        created_at=int(at),
        data=SimpleNamespace(role=role, content=[{"type": "input_text", "text": text}], **data),
    )


def test_new_messages_drops_harness_items_and_old_ones() -> None:
    store = Store(
        items=[
            _item("i6", NOW - 10, "assistant", "ok"),
            _item("i5", NOW - 20, "user", CHECKIN_TEXT),
            _item("i5b", NOW - 25, "user", progress.SCHEDULED_WAKE_TEXT),
            _item("i4", NOW - 30, "user", "a hand-back", is_meta=True),
            _item("i3", NOW - 40, "user", "a return", subagent_return_id="t1"),
            _item("i2", NOW - 50, "user", "x" * 200),
            _item("i1", NOW - 700, "user", "before the first write"),
        ]
    )
    users, replies = progress.new_messages(store, "s1", NOW - 600)
    assert [(m.id, len(m.text)) for m in users] == [("i2", 80)]
    assert replies == [int(NOW - 10)]


def test_gather_facts_reads_children_helpers_todos_and_cached_cards(
    monkeypatch: pytest.MonkeyPatch, _state: progress.ProgressState
) -> None:
    monkeypatch.setattr(progress, "_busy", lambda conv: conv.id == "native")
    kid = SimpleNamespace(
        id="kid",
        title="Builder",
        labels={labels.STATUS: labels.WORKING},
        kind="default",
        created_at=int(NOW - 500),
        updated_at=int(NOW - 10),
        session_todos=[{"status": "completed"}, {"status": "pending"}],
    )
    native = SimpleNamespace(
        id="native",
        labels={preset_runs._NATIVE_DESCRIPTION: "Review it"},
        kind="sub_agent",
        created_at=int(NOW - 60),
        updated_at=int(NOW - 1),
    )
    lead = SimpleNamespace(id="s1", session_todos=[{"content": "x", "status": "pending"}])
    prs._cards[("acme/web", 3)] = (0.0, {"state": "merged", "draft": False, "title": "T"})
    prs._cards[("acme/web", 4)] = (0.0, {"state": "closed", "draft": False, "title": "U"})
    prs._cards[("acme/web", 5)] = (0.0, {"state": "merged", "draft": False, "title": "V"})

    async def _scan() -> dict[str, Any]:
        return {
            "by_url": {
                "https://github.com/acme/web/pull/3": [{"id": "s1"}],
                "https://github.com/acme/web/pull/4": [{"id": "kid"}],
                "https://github.com/acme/web/pull/5": [{"id": "someone_else"}],
            }
        }

    asyncio.run(prs._scan.get("member", _scan))
    facts = progress.gather_facts(Store(convs={"s1": lead}, kids=[kid, native]), "s1")
    assert facts.children["kid"].count == (1, 2) and not facts.children["kid"].busy
    assert [h.description for h in facts.helpers] == ["Review it"]
    assert facts.helpers[0].running and facts.helpers[0].ended_at is None
    # Only cards the lead or its children track; #5 is another session's.
    assert set(facts.prs) == {"acme/web#3", "acme/web#4"}
    assert facts.todos == lead.session_todos
    # A child's own progress record wins over its todos.
    progress.write_record(_state, "kid", post(cp("c1", state="done"), cp("c2")), Facts(), NOW)
    again = progress.gather_facts(Store(convs={"s1": lead}, kids=[kid]), "s1")
    assert again.children["kid"].count == (1, 2)
    progress.write_record(
        _state, "kid", post(cp("c1", state="done"), cp("c2", state="done")), Facts(), NOW
    )
    assert progress.gather_facts(Store(kids=[kid]), "s1").children["kid"].count == (2, 2)


def test_family_children_by_label_count_as_children(_state: progress.ProgressState) -> None:
    family = SimpleNamespace(
        id="fam",
        title="Builder",
        labels={labels.ORCH: "s1", labels.STATUS: labels.REVIEW},
        kind="default",
        parent_conversation_id=None,
        created_at=int(NOW - 900),
        updated_at=int(NOW - 120),
        session_todos=[{"status": "completed"}],
    )
    stranger = SimpleNamespace(
        id="other",
        title="Elsewhere",
        labels={labels.ORCH: "s9"},
        kind="default",
        parent_conversation_id=None,
        created_at=int(NOW - 900),
        updated_at=int(NOW - 120),
    )
    store = Store(convs={"s1": SimpleNamespace(id="s1", session_todos=[])})
    facts = progress.gather_facts(store, "s1", family_rows=lambda: [family, stranger])
    assert set(facts.children) == {"fam"}
    view = progress.reconcile(
        record(cp("b", owner="session:fam", kind="build", state="next")), facts, NOW
    )
    got = rows(view)["b"]
    assert got["state"] == "done" and got["ended_at"] == NOW - 120
    assert [r["name"] for r in progress.reconcile(None, facts, NOW)["rows"]] == ["Builder"]


def _family(cid: str, **kw: Any) -> Any:
    base = {
        "id": cid,
        "title": "Builder",
        "labels": {labels.ORCH: "s1"},
        "kind": "default",
        "parent_conversation_id": None,
        "archived": False,
        "created_at": int(NOW - 900),
        "updated_at": int(NOW - 120),
        "session_todos": [],
    }
    return SimpleNamespace(**(base | kw))


def _lead_store() -> Store:
    return Store(convs={"s1": SimpleNamespace(id="s1", session_todos=[])})


def test_a_pr_tracked_by_a_family_child_resolves() -> None:
    prs._cards[("acme/web", 7)] = (0.0, {"state": "merged", "draft": False, "title": "T"})
    prs._cards[("acme/web", 8)] = (0.0, {"state": "merged", "draft": False, "title": "U"})

    async def _scan() -> dict[str, Any]:
        return {
            "by_url": {
                "https://github.com/acme/web/pull/7": [{"id": "fam"}],
                "https://github.com/acme/web/pull/8": [{"id": "unrelated"}],
            }
        }

    asyncio.run(prs._scan.get("member", _scan))
    facts = progress.gather_facts(_lead_store(), "s1", family_rows=lambda: [_family("fam")])
    got = rows(
        progress.reconcile(
            record(
                cp("a", owner="pr:acme/web#7", after=[]), cp("b", owner="pr:acme/web#8", after=[])
            ),
            facts,
            NOW,
        )
    )
    assert got["a"]["state"] == "done" and got["b"]["state"] == "next"


def test_an_existing_child_written_next_is_running() -> None:
    facts = Facts(children={"k": Child("k", "Builder", None, False, False, NOW - 300, NOW - 5)})
    got = rows(progress.reconcile(record(cp("b", owner="session:k", state="next")), facts, NOW))
    assert got["b"]["state"] == "running" and got["b"]["started_at"] == NOW - 300
    held = rows(progress.reconcile(record(cp("b", owner="session:k", state="parked")), facts, NOW))
    assert held["b"]["state"] == "parked"  # any other written state stays


def test_a_finished_steps_end_is_frozen_at_the_first_write_that_sees_it(
    _state: progress.ProgressState,
) -> None:
    t1, t2 = NOW - 600, NOW - 60
    body = post(
        cp("b", owner="session:k", kind="build"),
        cp("r", owner="agent:Review", kind="review"),
    )

    def facts(updated: float, status: str | None = labels.REVIEW) -> Facts:
        return Facts(
            children={"k": Child("k", "Builder", status, False, False, NOW - 900, updated)},
            helpers=[Helper("h", "Review", False, NOW - 900, updated)],
        )

    progress.write_record(_state, "s1", body, facts(t1), NOW)
    stored = progress.read_record(_state, "s1")
    assert stored is not None
    assert [c["ended_at"] for c in stored["checkpoints"]] == [t1, t1]
    got = rows(progress.reconcile(stored, facts(t2), NOW))
    assert got["b"]["ended_at"] == t1 and got["r"]["ended_at"] == t1
    # A later write still keeps t1, and one that sees the child working again clears it.
    progress.write_record(_state, "s1", body, facts(t2), NOW)
    assert progress.read_record(_state, "s1")["checkpoints"][0]["ended_at"] == t1
    progress.write_record(_state, "s1", body, facts(t2, labels.WORKING), NOW)
    assert progress.read_record(_state, "s1")["checkpoints"][0]["ended_at"] is None


def test_family_edges_archived_child_done_and_the_lead_is_not_its_own_child() -> None:
    lead_row = _family("s1", labels={labels.ORCH: "1"})
    self_named = _family("s1x", labels={labels.ORCH: "s1x"})
    gone = _family("old", archived=True, labels={labels.ORCH: "s1", labels.STATUS: labels.WORKING})
    facts = progress.gather_facts(
        _lead_store(), "s1", family_rows=lambda: [lead_row, self_named, gone]
    )
    assert set(facts.children) == {"old"}
    got = rows(progress.reconcile(record(cp("b", owner="session:old")), facts, NOW))
    assert got["b"]["state"] == "done"


def test_the_no_record_view_caps_rows_and_counts_the_rest() -> None:
    helpers = [
        Helper(
            f"h{i}",
            f"Helper {i}",
            i in (3, 150),
            NOW - 2000 + i,
            None if i in (3, 150) else NOW - 1000 + i,
        )
        for i in range(200)
    ]
    view = progress.reconcile(None, Facts(helpers=helpers), NOW)
    names = [r["name"] for r in view["rows"]]
    assert len(names) == progress.FALLBACK_ROWS and view["hidden"] == 188
    assert {"Helper 3", "Helper 150"} <= set(names)  # every running row stays
    assert "Helper 199" in names and "Helper 0" not in names  # newest finished first
    assert view["counts"] == {
        "done": 198,
        "running": 2,
        "total": 200,
        "left": 2,
        "on_you": 0,
        "on_you_now": 0,
        "waiting": 0,
        "merging": 0,
    }
    assert view["machine_finish_at"] is None and view["finished"] == []
    assert view["machine_unknown"] == 0 and view["on_you_after"] == 0


# -- the finish time


def test_a_chain_adds_up_and_parallel_asks_overlap() -> None:
    asks = [{"id": "a1", "title": "A", "at": NOW}, {"id": "a2", "title": "B", "at": NOW}]
    view = progress.reconcile(
        record(
            cp("p", kind="plan"),
            cp("b", kind="build"),
            cp("r", ask="a2", kind="review", owner="agent:R"),
            asks=asks,
        ),
        Facts(),
        NOW,
    )
    # plan 10 then build 40 in a1; review 6 in a2 runs beside them.
    assert view["finish_at"] == int(NOW + 50 * 60)
    assert rows(view)["b"]["remaining_min"] == 40 and view["waits_on_user"] is False


def test_side_by_side_running_counts_once_and_over_is_flagged() -> None:
    view = progress.reconcile(
        record(
            cp("x", kind="build", state="running", started_at=NOW - 50 * 60),
            cp("y", kind="build", state="running", started_at=NOW - 2 * 60, after=[]),
            cp("z", kind="check", after=["x", "y"]),
        ),
        Facts(sizes={"lead/check": 20}),
        NOW,
    )
    got = rows(view)
    # x ran past its 40 minutes with no history: a quarter of its size is left, not 1 min.
    assert got["x"]["over"] is True and got["x"]["remaining_min"] == 10
    assert got["y"]["over"] is False and got["y"]["remaining_min"] == 38
    # y and x overlap: z starts after the longer one (38 min), then a 20 minute check.
    assert view["finish_at"] == int(NOW + 58 * 60)


def test_the_seed_table_holds_the_measured_sizes() -> None:
    seeds = {"plan": 10, "build": 40, "review": 6, "fix": 35, "check": 20}
    assert seeds == progress.SEED_SIZES_MIN
    assert progress.SPAN_MIN_SAMPLES == 3
    with pytest.raises(ValidationError):
        post(cp("a", size_min=241))
    assert post(cp("a", size_min=240))


def test_a_step_with_no_measured_size_makes_the_finish_unknown() -> None:
    view = progress.reconcile(
        record(cp("b", kind="build"), cp("w", kind="wait", owner="lead"), cp("c", kind="check")),
        Facts(),
        NOW,
    )
    assert view["finish_at"] is None and view["finish_unknown"] is True
    assert view["unknown_step"] == "w" and rows(view)["w"]["remaining_min"] is None
    sized = progress.reconcile(
        record(cp("b", kind="build"), cp("w", kind="wait", owner="lead", size_min=3)),
        Facts(),
        NOW,
    )
    assert sized["finish_at"] == int(NOW + 43 * 60) and sized["finish_unknown"] is False
    assert sized["unknown_step"] is None
    # A user wait reached first still stops the clock; a done wait counts for nothing.
    first = progress.reconcile(
        record(
            cp("u", kind="wait", owner="user", size_min=None),
            cp("w", kind="wait", owner="lead"),
        ),
        Facts(),
        NOW,
    )
    assert first["waits_on_user"] is True and first["unknown_step"] is None
    # What waits behind the user has no finish either.
    assert first["finish_unknown"] is True and first["behind_you"] == 1
    past = progress.reconcile(
        record(cp("w", kind="wait", owner="lead", state="done"), cp("b", kind="build")),
        Facts(),
        NOW,
    )
    assert past["finish_at"] == int(NOW + 40 * 60) and past["finish_unknown"] is False


def test_steps_sharing_one_child_session_each_keep_their_own_state_and_start(
    _state: progress.ProgressState,
) -> None:
    child = Child("k", "Builder", labels.WORKING, True, False, NOW - 900, NOW - 1)
    facts = Facts(children={"k": child})
    steps = [("build", "Build"), ("f1", "Fix round 1"), ("f2", "Fix round 2")]

    def body(*states: str) -> progress.ProgressPost:
        return post(
            *[
                cp(cid, name=name, owner="session:k", kind="fix", state=st)
                for (cid, name), st in zip(steps, states, strict=False)
            ]
        )

    # Each fix round is listed when it is sent to the same session.
    progress.write_record(_state, "s1", body("running"), facts, NOW)
    progress.write_record(_state, "s1", body("done", "running"), facts, NOW + 100)
    progress.write_record(_state, "s1", body("done", "done", "running"), facts, NOW + 200)
    view = progress.reconcile(progress.read_record(_state, "s1"), facts, NOW + 300)
    got = rows(view)
    assert [got[c]["state"] for c, _ in steps] == ["done", "done", "running"]
    starts = [got[c]["started_at"] for c, _ in steps]
    assert starts == [NOW, NOW + 100, NOW + 200]
    assert got["build"]["ended_at"] == NOW + 100 and got["f1"]["ended_at"] == NOW + 200
    # A later step written next does not read running while the session is idle.
    idle = Facts(children={"k": Child("k", "Builder", None, False, False, NOW - 900, NOW)})
    view = progress.reconcile(
        record(*[cp(c, owner="session:k", state=st) for c, st in (("a", "done"), ("b", "next"))]),
        idle,
        NOW,
    )
    assert rows(view)["b"]["state"] == "next"


def test_a_user_wait_stops_the_clock() -> None:
    view = progress.reconcile(
        record(
            cp("b", kind="build", size_min=5),
            cp("w", kind="wait", owner="user"),
            cp("after", kind="fix"),
        ),
        Facts(),
        NOW,
    )
    assert view["waits_on_user"] is True and view["finish_at"] == int(NOW + 5 * 60)


def test_all_done_has_no_finish() -> None:
    done = progress.reconcile(record(cp("a", state="done")), Facts(), NOW)
    assert done["finish_at"] is None and done["counts"]["done"] == 1


def test_cycles_and_oversized_after_lists_are_refused() -> None:
    with pytest.raises(ValidationError, match="loop"):
        post(cp("a", after=["b"]), cp("b", after=["a"]))
    # b waits on a by default (same ask), so a waiting on b is a loop too.
    with pytest.raises(ValidationError, match="loop"):
        post(cp("a", after=["b"]), cp("b"))
    with pytest.raises(ValidationError):
        post(*[cp(f"c{i}") for i in range(9)], cp("z", after=[f"c{i}" for i in range(9)]))
    with pytest.raises(ValidationError, match="twice"):
        post(cp("a"), cp("b", after=["a", "a"]))
    assert post(*[cp(f"c{i}") for i in range(8)], cp("z", after=[f"c{i}" for i in range(8)]))


def test_an_empty_after_means_no_dependency() -> None:
    parallel = progress.reconcile(
        record(cp("a", size_min=12), cp("b", size_min=6, owner="agent:B", after=[])), Facts(), NOW
    )
    assert parallel["finish_at"] == int(NOW + 12 * 60)
    chained = progress.reconcile(record(cp("a", size_min=12), cp("b", size_min=6)), Facts(), NOW)
    assert chained["finish_at"] == int(NOW + 18 * 60)
    # Stored as written, so the difference survives the round trip.
    assert post(cp("a"), cp("b", after=[])).checkpoints[1].after == []
    assert post(cp("a"), cp("b")).checkpoints[1].after is None


def test_needs_you_stops_the_clock() -> None:
    view = progress.reconcile(
        record(
            cp("b", kind="build", size_min=5),
            cp("ask", kind="check", state="needs_you"),
            cp("after", kind="fix"),
        ),
        Facts(),
        NOW,
    )
    assert view["waits_on_user"] is True and view["finish_at"] == int(NOW + 5 * 60)
    assert rows(view)["ask"]["remaining_min"] is None


def test_eviction_drops_the_least_recently_written_never_the_one_written(
    _state: progress.ProgressState, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(progress, "MAX_SESSIONS", 2)
    progress.write_record(_state, "old", post(cp("c1")), Facts(), NOW)
    progress.write_record(_state, "mid", post(cp("c1")), Facts(), NOW + 1)
    progress.write_record(_state, "old", post(cp("c1", state="done")), Facts(), NOW + 2)
    progress.write_record(_state, "new", post(cp("c1")), Facts(), NOW + 3)
    with _state.locked() as data:
        assert set(data["sessions"]) == {"old", "new"}
        assert data["sessions"]["old"]["last_write_at"] == NOW + 2
    # A clock that stepped back still never evicts the record being written.
    monkeypatch.setattr(progress, "MAX_SESSIONS", 1)
    progress.write_record(_state, "behind", post(cp("c1")), Facts(), NOW - 100)
    with _state.locked() as data:
        assert set(data["sessions"]) == {"behind"}


def test_a_record_over_the_size_cap_is_refused_and_not_stored(
    _state: progress.ProgressState,
) -> None:
    big = post(
        *[cp(f"c{i}", name="n" * 120) for i in range(60)],
        replies=[f"{i:03d}" + "m" * 117 for i in range(200)],
    )
    with pytest.raises(progress.RecordTooLarge, match="shorten"):
        progress.write_record(_state, "s1", big, Facts(), NOW)
    assert progress.read_record(_state, "s1") is None


# -- no record yet


def test_without_a_record_rows_come_from_todos_children_and_helpers() -> None:
    assert progress.reconcile(None, Facts(), NOW)["rows"] == []
    facts = Facts(
        todos=[
            {"content": "Plan", "status": "completed"},
            {"content": "Build", "status": "in_progress"},
        ],
        children={"k": Child("k", "Builder", labels.REVIEW, False, False, NOW - 9, NOW - 1)},
        helpers=[Helper("h", "Scan", True, NOW - 5, None)],
    )
    view = progress.reconcile(None, facts, NOW)
    assert view["has_record"] is False
    assert [(r["name"], r["state"]) for r in view["rows"]] == [
        ("Plan", "done"),
        ("Build", "running"),
        ("Builder", "done"),
        ("Scan", "running"),
    ]
    assert view["counts"] == {
        "done": 2,
        "running": 2,
        "total": 4,
        "left": 2,
        "on_you": 0,
        "on_you_now": 0,
        "waiting": 0,
        "merging": 0,
    }


def test_the_tools_ask_for_measured_sizes_and_real_dependencies() -> None:
    from ae_omni_policies import mcp

    tools = {t.name: t for t in mcp.TOOLS}
    for name in ("set_progress", "get_progress"):
        text = tools[name].description
        assert "measured time" in text and "plan's hours" in text and "time limit" in text
    assert "a queue of at most 3 workers" in tools["set_progress"].description
    assert "longest chain" not in tools["set_progress"].description
    assert "after: []" in tools["set_progress"].description
    size = mcp.SET_PROGRESS_SCHEMA["properties"]["checkpoints"]["items"]["properties"]["size_min"]
    assert size["maximum"] == progress.MAX_SIZE_MIN == 240


def test_a_round_listed_ahead_stays_next_until_the_build_is_closed(
    _state: progress.ProgressState,
) -> None:
    busy = Facts(
        children={"k": Child("k", "Builder", labels.WORKING, True, False, NOW - 900, NOW)}
    )

    def body(*states: str) -> progress.ProgressPost:
        return post(
            cp("build", owner="session:k", kind="build", state=states[0]),
            cp("fix", owner="session:k", kind="fix", state=states[1]),
        )

    progress.write_record(_state, "s1", body("running", "next"), busy, NOW)
    got = rows(progress.reconcile(progress.read_record(_state, "s1"), busy, NOW + 50))
    assert (got["build"]["state"], got["fix"]["state"]) == ("running", "next")
    assert got["fix"]["started_at"] is None
    progress.write_record(_state, "s1", body("done", "next"), busy, NOW + 100)
    # The closing write is no sighting for the fix; the next view that finds it busy is.
    held = progress.read_record(_state, "s1")
    assert held["checkpoints"][1]["started_at"] is None
    held = progress.note_busy(_state, "s1", held, busy, NOW + 150)
    got = rows(progress.reconcile(held, busy, NOW + 150))
    assert (got["build"]["state"], got["fix"]["state"]) == ("done", "running")
    # The build's start is the write that first listed it, later than the child's creation.
    assert got["build"]["started_at"] == NOW and got["fix"]["started_at"] == NOW + 150


def test_the_no_record_view_reads_an_idle_child_without_status_as_done() -> None:
    idle = Child("k", "Builder", None, False, False, NOW - 900, NOW - 60)
    view = progress.reconcile(None, Facts(children={"k": idle}), NOW)
    assert [(r["name"], r["state"], r["ended_at"]) for r in view["rows"]] == [
        ("Builder", "done", NOW - 60)
    ]
    working = Child("k", "Builder", labels.WORKING, False, False, NOW - 900, NOW - 60)
    assert progress.reconcile(None, Facts(children={"k": working}), NOW)["rows"][0]["state"] == (
        "running"
    )


def test_done_steps_without_a_dated_fact_end_at_the_write_and_never_before_they_start(
    _state: progress.ProgressState,
) -> None:
    finished = Facts(
        children={"k": Child("k", "Builder", labels.REVIEW, False, False, NOW - 900, NOW - 60)}
    )
    body = post(
        cp("build", owner="session:k", kind="build", state="done"),
        cp("fix", owner="session:k", kind="fix", state="running"),
        cp("scan", owner="agent:Scan", kind="check", state="done"),
        cp("gone", owner="session:missing", kind="build", state="done"),
    )
    progress.write_record(_state, "s1", body, finished, NOW)
    stored = {c["id"]: c for c in progress.read_record(_state, "s1")["checkpoints"]}
    # The later step is first seen done at this write: its end is clamped to its start.
    assert stored["fix"]["started_at"] == NOW and stored["fix"]["ended_at"] == NOW
    # Written done with no fact to date it: stamped with the write's time.
    assert stored["build"]["ended_at"] == NOW
    assert stored["scan"]["ended_at"] == NOW and stored["gone"]["ended_at"] == NOW
    got = rows(progress.reconcile(progress.read_record(_state, "s1"), finished, NOW + 50))
    assert got["fix"]["ended_at"] >= got["fix"]["started_at"]
    # A later write keeps the first stamp.
    progress.write_record(_state, "s1", body, finished, NOW + 100)
    again = {c["id"]: c for c in progress.read_record(_state, "s1")["checkpoints"]}
    assert again["scan"]["ended_at"] == NOW and again["build"]["ended_at"] == NOW
    # The view clamps a stored end older than the start as well.
    raw = record(cp("x", state="done", started_at=NOW, ended_at=NOW - 30))
    assert rows(progress.reconcile(raw, Facts(), NOW))["x"]["ended_at"] == NOW


def test_a_wait_on_a_pull_request_stops_the_clock_like_a_user_wait() -> None:
    view = progress.reconcile(
        record(cp("b"), cp("m", kind="wait", owner="pr:acme/web#7"), cp("c", kind="check")),
        Facts(),
        NOW,
    )
    assert view["waits_on_user"] is True and view["unknown_step"] is None
    assert view["finish_unknown"] is True and view["behind_you"] == 1
    assert view["finish_at"] == int(NOW + 40 * 60)


def test_a_merged_card_dates_its_step_and_a_closed_one_has_no_end() -> None:
    prs._cards[("acme/web", 7)] = (0.0, {"state": "merged", "merged_at": "2026-11-30T10:00:00Z"})
    prs._cards[("acme/web", 8)] = (0.0, {"state": "closed", "merged_at": None})

    async def _scan() -> dict[str, Any]:
        url = "https://github.com/acme/web/pull/"
        return {"by_url": {url + "7": [{"id": "s1"}], url + "8": [{"id": "s1"}]}}

    asyncio.run(prs._scan.get("member", _scan))
    facts = Facts(prs=progress.cached_pr_states({"s1"}))
    got = rows(
        progress.reconcile(
            record(cp("m", owner="pr:acme/web#7"), cp("x", owner="pr:acme/web#8", ended_at=NOW)),
            facts,
            NOW,
        )
    )
    assert got["m"]["ended_at"] == datetime(2026, 11, 30, 10, tzinfo=UTC).timestamp()
    assert got["x"]["state"] == "dropped" and got["x"]["ended_at"] is None


def test_a_step_first_written_done_ends_when_its_child_or_helper_did(
    _state: progress.ProgressState,
) -> None:
    ended = NOW - 180
    facts = Facts(
        children={"k": Child("k", "Builder", labels.REVIEW, False, False, NOW - 900, ended)},
        helpers=[Helper("h", "Scan", False, NOW - 700, NOW - 400)],
    )
    body = post(
        cp("kid", owner="session:k", state="done"),
        cp("scan", owner="agent:Scan", kind="check", state="done"),
    )
    progress.write_record(_state, "s1", body, facts, NOW)
    stored = {c["id"]: c for c in progress.read_record(_state, "s1")["checkpoints"]}
    assert (stored["kid"]["ended_at"], stored["scan"]["ended_at"]) == (ended, NOW - 400)
    run = {"helper": "h", "kind": "check", "start": NOW - 700, "end": NOW - 400}
    assert stored["scan"]["measured"] == run
    assert "measured" not in stored["kid"]
    # Later label changes move both rows' updated_at; neither the end nor the run moves.
    facts.children["k"].updated_at = NOW + 50
    facts.helpers[0].ended_at = NOW + 50
    progress.write_record(_state, "s1", body, facts, NOW + 100)
    again = {c["id"]: c for c in progress.read_record(_state, "s1")["checkpoints"]}
    assert again["kid"]["ended_at"] == ended and again["scan"]["measured"]["end"] == NOW - 400


def test_the_learned_rule_needs_five_takes_the_last_twenty_p75_and_p90_rounded_up() -> None:
    four = [(float(i), 90.0) for i in range(4)]
    assert progress._learned_table({"review": four}) == {}
    spread = [(float(i), 60.0 * (i + 1)) for i in range(5)]  # 1 to 5 minutes
    # p75 of 60..300 s is 240 s; p90 is 276 s, rounded up to 5 minutes.
    assert progress._learned_table({"review": spread}) == {"review": 4, "p90:review": 5}
    tiny = [(float(i), 5.0) for i in range(5)]
    assert progress._learned_table({"plan": tiny}) == {"plan": 1, "p90:plan": 1}
    old = [(float(i), 6000.0) for i in range(30)]
    new = [(100.0 + i, 414.0) for i in range(20)]
    assert progress._learned_table({"build": old + new}) == {"build": 7, "p90:build": 7}


def test_learned_sizes_come_from_helper_runs_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _state: progress.ProgressState
) -> None:
    def sub(role: str, seconds: int, sid: str) -> dict[str, Any]:
        return {"kind": "subagent", "role": role, "seconds": seconds, "session": sid}

    # The lead's reference medians: reviewer 1.6, planner 7.6, builder 6.9 minutes.
    agents = [
        sub(role, seconds, f"{role}{i}")
        for role, seconds in (("reviewer", 96), ("planner", 456), ("builder", 414))
        for i in range(5)
    ]
    whole_life = {"kind": "session", "role": "builder", "seconds": 7740, "session": "kid"}
    line = {"at": NOW - 60, "agents": [*agents, whole_life]}
    stale = {"at": NOW - 40 * 86400, "agents": [sub("builder", 9999, "old")]}
    log = tmp_path / "runs.jsonl"
    log.write_text("".join(json.dumps(x) + "\n" for x in (stale, line, line)))
    monkeypatch.setenv(preset_runs.FILE_ENV, str(log))
    assert kinds(progress.learned_sizes(_state, NOW)) == {"review": 2, "plan": 8, "build": 7}

    # Five finished helper checks join in; lead and child steps never join them.
    helpers = [Helper(f"c{i}", f"Check {i}", False, NOW - 300, NOW - 120) for i in range(5)]
    steps = [cp(f"c{i}", kind="check", owner=f"agent:Check {i}", state="done") for i in range(5)]
    steps += [cp(f"l{i}", kind="fix", state="done", after=[]) for i in range(5)]
    progress.write_record(_state, "s1", post(*steps), Facts(helpers=helpers), NOW)
    learned = progress.learned_sizes(_state, NOW)
    assert kinds(learned) == {"review": 2, "plan": 8, "build": 7, "check": 3}

    # Helper and lead steps take the learned size; size_min still wins.
    def finish(**kw: Any) -> int | None:
        view = progress.reconcile(record(cp("x", **kw)), Facts(sizes=learned), NOW)
        return None if view["finish_at"] is None else round((view["finish_at"] - NOW) / 60)

    assert finish(owner="agent:A") == 7 and finish(owner="agent:A", size_min=3) == 3
    assert finish() == 7 and finish(owner="session:k") is None
    assert finish(owner="agent:A", kind="fix") == 35  # no fix runs: the seed
    # A helper check takes its learned 3. A lead's check (CI, a deploy), a PR's and a child's
    # have no spans here, so no helper run or seed stands in.
    assert finish(owner="agent:A", kind="check") == 3
    assert finish(kind="check") is None and finish(owner="session:k", kind="check") is None
    assert finish(owner="pr:acme/web#7", kind="check") is None
    assert finish(owner="pr:acme/web#7", kind="build") == 40  # the build seed, never learned


def test_unplaced_count_matches_the_view_and_pages_nothing_without_a_record(
    _state: progress.ProgressState,
) -> None:
    assert progress.unplaced_count(None, "s1") == 0  # no record: the store is never touched
    progress.write_record(_state, "s1", post(cp("a"), replies=["m2"]), Facts(), NOW)
    store = Store(
        items=[
            _item("m3", NOW + 3, "user", "also this"),
            _item("m2", NOW + 2, "user", "thanks"),
            _item("m1", NOW + 1, "user", "[System: scheduled prompt fired]"),
        ]
    )
    assert progress.unplaced_count(store, "s1") == 1


def test_a_new_round_waits_for_its_child_to_be_busy_before_it_can_tick_done(
    _state: progress.ProgressState,
) -> None:
    child = Child("k", "Builder", labels.REVIEW, False, False, NOW - 900, NOW - 300)
    facts = Facts(children={"k": child})
    body = post(
        cp("build", owner="session:k", kind="build", state="done"),
        cp("fix", owner="session:k", kind="fix"),
    )
    progress.write_record(_state, "s1", body, facts, NOW)

    def seen(at: float) -> dict[str, Any]:
        held = progress.read_record(_state, "s1")
        held = progress.note_busy(_state, "s1", held, facts, at)
        return rows(progress.reconcile(held, facts, at))["fix"]

    assert (seen(NOW + 10)["state"], seen(NOW + 10)["ended_at"]) == ("next", None)
    child.busy, child.status = True, labels.WORKING
    assert (seen(NOW + 20)["state"], seen(NOW + 30)["started_at"]) == ("running", NOW + 20)
    # A rewrite keeps what was seen, and the finished child then ticks the round.
    progress.write_record(_state, "s1", body, facts, NOW + 40)
    child.busy, child.status, child.updated_at = False, labels.REVIEW, NOW + 90
    assert (seen(NOW + 100)["state"], seen(NOW + 100)["ended_at"]) == ("done", NOW + 90)


def test_a_new_round_the_lead_writes_running_takes_the_finished_status() -> None:
    child = Child("k", "Builder", labels.REVIEW, False, False, NOW - 900, NOW - 60)
    view = progress.reconcile(
        record(
            cp("a", owner="session:k", state="done"),
            cp("b", owner="session:k", state="running", started_at=NOW - 200),
        ),
        Facts(children={"k": child}),
        NOW,
    )
    assert rows(view)["b"]["state"] == "done"


def test_unplaced_count_never_waits_on_a_held_lock_and_reads_one_page(
    _state: progress.ProgressState,
) -> None:
    progress.write_record(_state, "s1", post(cp("a")), Facts(), NOW)
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with _state.locked():
            held.set()
            release.wait(10)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert held.wait(5)
        began = time.monotonic()
        assert progress.unplaced_count(None, "s1", _state) == 0
        assert time.monotonic() - began < 2
    finally:
        release.set()
        thread.join()
    calls = []

    class Paged:
        def list_items(self, *args: Any, **kwargs: Any) -> Any:
            # The lock is free while messages are read.
            thread = threading.Thread(target=lambda: progress.read_record(_state, "s1", 0.1))
            thread.start()
            thread.join()
            calls.append(1)
            return SimpleNamespace(
                data=[_item("m1", NOW + 1, "user", "more")], has_more=True, last_id="m1"
            )

    assert progress.unplaced_count(Paged(), "s1", _state) == 1 and len(calls) == 1
    assert progress.unplaced_count(None, "s1", _state) == 0  # a failing store answers 0


def test_learned_sizes_take_only_the_viewers_runs_with_their_first_kind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _state: progress.ProgressState
) -> None:
    def sub(sid: str, **kw: Any) -> dict[str, Any]:
        return {"kind": "subagent", "role": "reviewer", "seconds": 96, "session": sid} | kw

    def line(user: str | None, prefix: str, **kw: Any) -> dict[str, Any]:
        agents = [sub(f"{prefix}{i}", **kw) for i in range(5)]
        return {"at": NOW - 60, "user": user, "agents": agents, "hang_rule": 2}

    log = tmp_path / "runs.jsonl"
    log.write_text(
        json.dumps(line("b@x.test", "theirs")) + "\n" + json.dumps(line(None, "h", hung=True))
    )
    monkeypatch.setenv(preset_runs.FILE_ENV, str(log))
    assert progress.learned_sizes(_state, NOW, "a@x.test") == {}  # theirs, and hung
    assert kinds(progress.learned_sizes(_state, NOW, "b@x.test")) == {"review": 2}
    log.write_text(json.dumps(line(None, "pooled")))
    assert kinds(progress.learned_sizes(_state, NOW, "a@x.test")) == {"review": 2}
    log.write_text("")

    helpers = [Helper(f"c{i}", f"Check {i}", False, NOW - 300, NOW - 120) for i in range(5)]
    facts = Facts(helpers=helpers)

    def steps(kind: str) -> Any:
        return post(
            *(cp(f"c{i}", kind=kind, owner=f"agent:Check {i}", state="done") for i in range(5))
        )

    progress.write_record(_state, "s1", steps("check"), facts, NOW, "a@x.test")
    progress.write_record(_state, "s1", steps("plan"), facts, NOW + 1, "a@x.test")
    assert kinds(progress.learned_sizes(_state, NOW, "a@x.test")) == {"check": 3}
    assert progress.learned_sizes(_state, NOW, "b@x.test") == {}
    with _state.locked() as data:
        del data["sessions"]["s1"]["user"]  # written before records named their owner
    assert progress.learned_sizes(_state, NOW, "a@x.test") == {}


def test_a_failed_size_load_is_held_and_the_owners_held_are_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def boom(state: Any, now: float, owner: str) -> dict[str, int]:
        calls.append(owner)
        raise OSError("unreadable")

    monkeypatch.setattr(progress, "learned_sizes", boom)
    monkeypatch.setattr(router, "_PROGRESS_SIZE_OWNERS", 2)
    router._progress_sizes.reset()

    async def run() -> None:
        for user in ("a", "a", "b", "c"):
            assert await router._learned_sizes(user) == {}

    asyncio.run(run())
    assert calls == ["a", "b", "c"]
    assert router._progress_sizes.held_keys() == ["b", "c"]
    router._progress_sizes.reset()


@pytest.mark.parametrize("closed_while_busy", [False, True])
def test_a_step_queued_behind_a_busy_round_does_not_tick_when_that_round_ends(
    _state: progress.ProgressState, closed_while_busy: bool
) -> None:
    child = Child("k", "Builder", labels.WORKING, True, False, NOW - 900, NOW - 5)
    facts = Facts(children={"k": child})

    def write(at: float, a: str, *more: str) -> None:
        steps = [cp("a", owner="session:k", kind="build", state=a)]
        steps += [cp(name, owner="session:k", kind="fix") for name in more]
        progress.write_record(_state, "s1", post(*steps), facts, at)

    def view(at: float) -> dict[str, Any]:
        held = progress.read_record(_state, "s1")
        held = progress.note_busy(_state, "s1", held, facts, at)
        return rows(progress.reconcile(held, facts, at))

    def finish(at: float) -> None:
        child.busy, child.status, child.updated_at = False, labels.REVIEW, at

    write(NOW, "running")
    if closed_while_busy:
        write(NOW + 10, "done", "b")  # one write closes A and queues B
    else:
        write(NOW + 10, "running", "b")
        assert view(NOW + 20)["b"]["state"] == "next"
    finish(NOW + 30)
    got = view(NOW + 40)["b"]
    assert (got["state"], got["started_at"], got["ended_at"]) == ("next", None, None)
    write(NOW + 50, "done", "b")
    assert view(NOW + 60)["b"]["state"] == "next"
    child.busy, child.status = True, labels.WORKING
    got = view(NOW + 70)["b"]
    assert (got["state"], got["started_at"]) == ("running", NOW + 70)
    finish(NOW + 90)
    got = view(NOW + 100)["b"]
    assert (got["state"], got["ended_at"]) == ("done", NOW + 90)


def test_a_records_owner_is_set_once(_state: progress.ProgressState) -> None:
    def owner() -> Any:
        return progress.read_record(_state, "s1").get("user")

    progress.write_record(_state, "s1", post(cp("a")), Facts(), NOW, None)
    assert owner() is None  # unknown stays unowned
    progress.write_record(_state, "s1", post(cp("a")), Facts(), NOW, "a@x.test")
    progress.write_record(_state, "s1", post(cp("a")), Facts(), NOW, "admin@x.test")
    assert owner() == "a@x.test"


def test_model_family_reads_a_call_and_a_session_model_the_same() -> None:
    assert progress.model_family("opus") == progress.model_family("claude-opus-5-5") == "opus"
    assert progress.model_family("Claude-Sonnet-5-5") == "sonnet"
    assert progress.model_family("gpt-5") == "gpt-5" and progress.model_family("") is None
    # An effort reset names no tier, so it falls back to the model key.
    assert progress._effort_of("default") is None and progress._effort_of(" High ") == "high"
    keys = ["build/opus/high", "build/opus", "build"]
    assert progress.size_keys("build", "opus", "high") == keys
    assert progress.size_keys("build", None, "high") == ["build"]


def test_learned_sizes_key_on_model_and_effort_and_fall_back_per_kind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _state: progress.ProgressState
) -> None:
    def sub(sid: str, seconds: int, **kw: Any) -> dict[str, Any]:
        return {"kind": "subagent", "role": "builder", "seconds": seconds, "session": sid} | kw

    agents = [sub(f"oh{i}", 2400, model="opus", effort="high") for i in range(5)]
    agents += [sub(f"s{i}", 300, model="claude-sonnet-5-5") for i in range(5)]
    agents += [sub(f"om{i}", 600, model="opus", effort="medium") for i in range(4)]  # too few
    log = tmp_path / "runs.jsonl"
    log.write_text(json.dumps({"at": NOW - 60, "agents": agents}) + "\n")
    monkeypatch.setenv(preset_runs.FILE_ENV, str(log))
    learned = progress.learned_sizes(_state, NOW)
    assert learned["build/opus/high"] == 40 and learned["build/sonnet"] == 5
    assert "build/opus/medium" not in learned and "build/opus" in learned and "build" in learned

    def finish(facts: Facts, **kw: Any) -> int:
        view = progress.reconcile(record(cp("x", **kw)), replace(facts, sizes=learned), NOW)
        return round((view["finish_at"] - NOW) / 60)

    def helper(model: str | None, effort: str | None) -> Facts:
        return Facts(helpers=[Helper("h", "B", True, NOW, None, model, effort)])

    # A helper finds its own model and effort, then its model; one with no model its kind.
    assert finish(helper("opus", "high"), owner="agent:B") == 40
    assert finish(helper("sonnet", None), owner="agent:B") == 5
    om = finish(helper("opus", "medium"), owner="agent:B")  # four runs: the opus key
    assert om == learned["build/opus"]
    assert finish(helper(None, None), owner="agent:B") == learned["build"]
    # A lead step takes the lead's own model and effort; a child session step no helper's.
    assert finish(Facts(lead_model="opus", lead_effort="high")) == 40
    assert finish(Facts(lead_model="haiku")) == learned["build"]
    kid = Child("k", "Kid", None, False, False, NOW, NOW, model="sonnet")
    child = progress.reconcile(
        record(cp("x", owner="session:k")), Facts(children={"k": kid}, sizes=learned), NOW
    )
    assert child["finish_at"] is None and child["unknown_step"] == "x"


def test_an_overrun_takes_the_p90_left_then_a_quarter_and_past_it_has_no_end() -> None:
    learned = {"build": 40, "p90:build": 60}

    def left(started_min_ago: float, sizes: Any = learned, **kw: Any) -> tuple[Any, bool, bool]:
        step = cp("x", state="running", started_at=NOW - started_min_ago * 60, **kw)
        got = rows(progress.reconcile(record(step), Facts(sizes=sizes), NOW))["x"]
        return got["remaining_min"], got["over"], got["overdue"]

    assert left(30) == (10, False, False)  # within its size: the rest of it
    assert left(50) == (10, True, False)  # past 40, the p90 of 60 is 10 minutes ahead
    assert left(59.5) == (10, True, False)  # near the p90: a quarter floors it
    assert left(75) == (None, True, True)  # past the p90: nobody knows when it ends
    assert left(45, size_min=30) == (15, True, False)  # size_min sizes it; history prices it
    # With no history: a quarter up to twice its size, then no known end.
    assert left(70, sizes={"build": 40}) == (10, True, False)
    assert left(81, sizes={"build": 40}) == (None, True, True)
    assert left(1.5, sizes={}, size_min=1) == (1, True, False)  # never under a minute


def _notice(call: str, summary: str) -> str:
    return (
        f"<task-notification>\n<tool-use-id>{call}</tool-use-id>\n<status>completed</status>\n"
        f"<summary>{summary}</summary>\n</task-notification>"
    )


def test_a_helper_waiting_on_its_own_background_work_is_still_running(
    monkeypatch: pytest.MonkeyPatch, _state: progress.ProgressState
) -> None:
    waiting = 'Agent "Builder: page" is waiting on its own background work'
    store = Store(
        items=[
            _item("n4", NOW - 10, "user", _notice("toolu_B", 'Agent "B" completed'), is_meta=True),
            _item("n3", NOW - 2000, "user", _notice("toolu_A", waiting), is_meta=True),
            _item("n2", NOW - 2100, "user", _notice("toolu_B", waiting), is_meta=True),
            _item("n1", NOW - 2200, "user", _notice("toolu_C", waiting)),  # typed, not stamped
            _item("n0", NOW - 3 * 3600, "user", _notice("toolu_D", waiting), is_meta=True),
        ]
    )
    wanted = {"toolu_A", "toolu_B", "toolu_C", "toolu_D"}
    # A's newest notice says it waits, even from before the record's first write; B's newest
    # says it finished; C's is not the harness's; D's is past the two-hour hold.
    assert progress.backgrounded_calls(store, "s1", wanted, NOW) == {"toolu_A"}
    users, _ = progress.new_messages(store, "s1", NOW - 600)
    assert users == []  # the unplaced-message window is apart from the notice scan

    monkeypatch.setattr(progress, "_busy", lambda conv: False)
    monkeypatch.setattr(progress.time, "time", lambda: NOW)

    def native(rid: str, call: str) -> Any:
        return SimpleNamespace(
            id=rid,
            labels={
                preset_runs._NATIVE_DESCRIPTION: f"Builder {rid}",
                preset_runs._NATIVE_CALL_ID: call,
            },
            kind="sub_agent",
            created_at=int(NOW - 1800),
            updated_at=int(NOW - 20),
        )

    store.kids = [native("a", "toolu_A"), native("b", "toolu_B")]
    facts = progress.gather_facts(store, "s1", since=NOW - 600)
    got = {h.id: (h.running, h.ended_at) for h in facts.helpers}
    assert got == {"a": (True, None), "b": (False, float(int(NOW - 20)))}
    # The step its helper still runs is not ticked done, so no false end is measured.
    steps = [cp("ra", owner="agent:Builder a", state="running")]
    steps.append(cp("rb", owner="agent:Builder b", state="running", after=[]))
    progress.write_record(_state, "s1", post(*steps), facts, NOW)
    view = progress.reconcile(progress.read_record(_state, "s1"), facts, NOW)
    assert rows(view)["ra"]["state"] == "running" and rows(view)["rb"]["state"] == "done"
    # B went idle 20 seconds ago: too soon to store its run, as a late notice may yet hold it.
    stored = {c["id"]: c for c in progress.read_record(_state, "s1")["checkpoints"]}
    assert "measured" not in stored["rb"]


def test_a_helper_run_keeps_the_model_read_while_it_ran(_state: progress.ProgressState) -> None:
    running = Helper("h", "Build", True, NOW - 3000, None, model="opus", effort="high")
    step = cp("b", owner="agent:Build", state="running")
    progress.write_record(_state, "s1", post(step), Facts(helpers=[running]), NOW - 600)
    # Once done, its Agent call is no longer read, so the step's kept model names the run.
    done = Helper("h", "Build", False, NOW - 3000, NOW - 300)
    progress.write_record(_state, "s1", post(step), Facts(helpers=[done]), NOW)
    stored = progress.read_record(_state, "s1")["checkpoints"][0]
    assert stored["measured"] == {
        "helper": "h",
        "kind": "build",
        "start": NOW - 3000,
        "end": NOW - 300,
        "model": "opus",
        "effort": "high",
    }


# -- the timeline rework (2026-12-08): finished archive, machine finish, counts, seen stamp


def test_two_writes_in_a_row_keep_finished_and_the_view_serves_it(
    _state: progress.ProgressState,
) -> None:
    progress.write_record(
        _state, "s1", post(cp("a", state="done"), cp("b", state="running")), Facts(), NOW
    )
    progress.write_record(_state, "s1", post(cp("b", state="running")), Facts(), NOW + 60)
    progress.write_record(_state, "s1", post(cp("b", state="running")), Facts(), NOW + 120)
    stored = progress.read_record(_state, "s1")
    assert stored is not None and [e["id"] for e in stored["finished"]] == ["a"]
    view = progress.reconcile(stored, Facts(), NOW + 120)
    assert view["finished"] == [
        {
            "id": "a",
            "ask": "a1",
            "ask_title": "First ask",
            "name": "a",
            "owner": "lead",
            "owner_label": "Lead",
            "kind": "build",
            "ended_at": NOW,
        }
    ]
    # Pruned to 48 hours at every write.
    progress.write_record(
        _state, "s1", post(cp("b", state="running")), Facts(), NOW + progress.FINISHED_KEEP_S + 1
    )
    stored = progress.read_record(_state, "s1")
    assert stored is not None and stored["finished"] == []


def test_pr_and_helper_steps_are_archived_with_their_real_end(
    _state: progress.ProgressState,
) -> None:
    old = post(
        cp("pr", owner="pr:acme/web#7", kind="check", state="running"),
        cp("h", owner="agent:Review it", kind="review", state="running"),
        cp("open", state="next"),
        cp("open2", state="next"),
    )
    progress.write_record(_state, "s1", old, Facts(), NOW)
    facts = Facts(
        prs={"acme/web#7": {"state": "merged", "merged_at": NOW + 50}},
        helpers=[Helper("h1", "Review it", False, NOW, NOW + 90)],
    )
    # All four go from the list: only the two that are done (by the facts) are kept.
    progress.write_record(_state, "s1", post(cp("z", state="next")), facts, NOW + 200)
    stored = progress.read_record(_state, "s1")
    assert stored is not None
    assert {e["id"]: e["ended_at"] for e in stored["finished"]} == {"pr": NOW + 50, "h": NOW + 90}


def test_dropping_then_relisting_a_finished_step_does_not_count_it_twice(
    _state: progress.ProgressState,
) -> None:
    progress.write_record(_state, "s1", post(cp("a", state="running")), Facts(), NOW)
    progress.write_record(_state, "s1", post(cp("a", state="done")), Facts(), NOW + 100)
    progress.write_record(_state, "s1", post(cp("b")), Facts(), NOW + 200)  # a archived
    # Back under its own id: out of finished, with its first start and end.
    progress.write_record(_state, "s1", post(cp("a", state="done"), cp("b")), Facts(), NOW + 300)
    stored = progress.read_record(_state, "s1")
    assert stored is not None and stored["finished"] == []
    done = next(c for c in stored["checkpoints"] if c["id"] == "a")
    assert (done["started_at"], done["ended_at"]) == (NOW, NOW + 100)
    # A new id with the same name is another round, never merged into the archived step.
    progress.write_record(_state, "s1", post(cp("b")), Facts(), NOW + 400)
    progress.write_record(
        _state, "s1", post(cp("a2", name="a", state="done"), cp("b")), Facts(), NOW + 500
    )
    stored = progress.read_record(_state, "s1")
    assert stored is not None and [e["id"] for e in stored["finished"]] == ["a"]
    again = next(c for c in stored["checkpoints"] if c["id"] == "a2")
    assert again["ended_at"] == NOW + 500


def test_a_refused_write_saves_nothing_and_leaves_finished_alone(
    _state: progress.ProgressState,
) -> None:
    progress.write_record(_state, "s1", post(cp("a", state="done"), cp("b")), Facts(), NOW)
    progress.write_record(_state, "s1", post(cp("b")), Facts(), NOW + 10)
    before = json.dumps(progress.read_record(_state, "s1"), sort_keys=True)
    big = post(
        cp("b"),
        *[cp(f"c{i}", name="n" * 120) for i in range(59)],
        replies=[f"{i:03d}" + "m" * 117 for i in range(200)],
    )
    with pytest.raises(progress.RecordTooLarge, match="the server keeps them"):
        progress.write_record(_state, "s1", big, Facts(), NOW + 20)
    assert json.dumps(progress.read_record(_state, "s1"), sort_keys=True) == before
    # Finished steps do not count toward the cap.
    stored = progress.read_record(_state, "s1")
    assert stored is not None and len(stored["finished"]) == 1


def test_an_after_naming_a_dropped_finished_step_counts_as_settled(
    _state: progress.ProgressState,
) -> None:
    progress.write_record(_state, "s1", post(cp("a", state="done"), cp("b")), Facts(), NOW)
    written = progress.write_record(
        _state, "s1", post(cp("b", after=["a"]), cp("c", after=["b"])), Facts(), NOW + 60
    )
    assert [e["id"] for e in written["finished"]] == ["a"]
    view = progress.reconcile(written, Facts(), NOW + 60)
    assert view["finish_at"] == int(NOW + 60 + 80 * 60)  # b then c, a adds nothing
    with pytest.raises(progress.RecordInvalid, match=r"\['zz'\]"):
        progress.write_record(_state, "s1", post(cp("b", after=["a", "zz"])), Facts(), NOW + 90)


def test_the_machine_finish_is_not_given_while_work_is_left_out() -> None:
    only_waits = progress.reconcile(
        record(cp("w", kind="wait", owner="user"), cp("after", kind="fix")), Facts(), NOW
    )
    assert only_waits["machine_finish_at"] is None and only_waits["finish_at"] == int(NOW)
    side = progress.reconcile(
        record(
            cp("b", kind="build", size_min=5, after=[]),
            cp("w", kind="wait", owner="user", after=[]),
            cp("after", kind="fix", after=["w"]),
        ),
        Facts(),
        NOW,
    )
    assert side["machine_finish_at"] is None and side["behind_you"] == 1
    assert side["asks"][0]["finish_at"] == int(NOW + 5 * 60)
    # A step with no measured size is counted and no finish is given over the rest; the same
    # for a step behind a wait.
    unmeasured = progress.reconcile(
        record(cp("b", size_min=5, after=[]), cp("x", kind="wait", owner="lead", after=[])),
        Facts(),
        NOW,
    )
    assert unmeasured["machine_finish_at"] is None
    assert unmeasured["machine_unknown"] == 1 and unmeasured["finish_unknown"] is True
    alone = progress.reconcile(record(cp("x", kind="wait", owner="lead")), Facts(), NOW)
    assert alone["machine_finish_at"] is None and alone["machine_unknown"] == 1
    behind = progress.reconcile(
        record(
            cp("b", size_min=5, after=[]),
            cp("w", kind="wait", owner="user", after=[]),
            cp("x", kind="wait", owner="lead", after=["w"]),
        ),
        Facts(),
        NOW,
    )
    assert behind["machine_finish_at"] is None
    assert behind["machine_unknown"] == behind["behind_you"] == 1


def test_counts_sum_to_left_and_unlocks_and_waiting_since_follow_the_waits() -> None:
    view = progress.reconcile(
        record(
            cp(
                "run",
                size_min=10,
                owner="agent:Run",
                state="running",
                started_at=NOW - 60,
                after=[],
            ),
            cp("next", size_min=7, after=["run"]),
            cp("ask", kind="wait", owner="user", after=[], ended_at=None),
            cp("then", size_min=30, after=["ask"]),
            cp("far", kind="wait", owner="user", after=["then"]),
            cp("late", size_min=9, after=["far"]),
            cp("fin", state="done", after=[], ended_at=NOW - 30, started_at=NOW - 90),
            cp("gone", state="dropped", after=[]),
        ),
        Facts(),
        NOW,
    )
    assert view["counts"] == {
        "done": 1,
        "total": 7,
        "left": 6,
        "on_you": 1,  # far is behind then, so it is waiting
        "on_you_now": 1,
        "waiting": 4,
        "merging": 0,
        "running": 1,
    }
    counts = view["counts"]
    assert counts["on_you"] + counts["waiting"] + counts["running"] == counts["left"]
    assert view["on_you_after"] == 1  # ask; far sits behind ask, so the machines never reach it
    got = rows(view)
    assert got["ask"]["unlocks_at"] == int(NOW + 30 * 60)  # then, stopping at the next wait
    assert got["ask"]["waiting_since"] == NOW  # the ask's at is NOW
    assert got["far"]["unlocks_at"] == int(NOW + 9 * 60)  # answered now, late starts at once
    assert got["far"]["waiting_since"] is None  # not reachable yet
    assert got["ask"]["unlocks_at"] and "unlocks_at" not in got["run"]
    assert view["asks"][0]["waits_on_you"] is True
    # A wait nothing waits on unlocks nothing.
    last = progress.reconcile(record(cp("w", kind="wait", owner="user")), Facts(), NOW)
    assert rows(last)["w"]["unlocks_at"] == 0
    # A wait with unmeasured work behind it is unknown, not zero.
    unknown = progress.reconcile(
        record(cp("w", kind="wait", owner="user"), cp("x", kind="wait", owner="lead")),
        Facts(),
        NOW,
    )
    assert rows(unknown)["w"]["unlocks_at"] is None


def test_on_you_counts_only_user_steps_reachable_now() -> None:
    # A merge wait behind open work is waiting; once that work is done it is on you.
    steps = [cp("b", size_min=5, after=[]), cp("m", kind="wait", owner="pr:acme/web#7")]
    view = progress.reconcile(record(*steps), Facts(), NOW)
    later = view["counts"]
    assert (later["on_you"], later["on_you_now"], later["waiting"], later["left"]) == (0, 0, 2, 2)
    assert view["on_you_after"] == 1  # the machine work reaches it after the build
    probe = record(cp("b", size_min=5), cp("u", kind="wait", owner="user"))
    built = progress.reconcile(probe, Facts(), NOW)
    assert built["counts"]["on_you"] == 0 and built["on_you_after"] == 1
    steps[0] = cp("b", state="done", started_at=NOW - 90, ended_at=NOW - 30, after=[])
    now = progress.reconcile(record(*steps), Facts(), NOW)["counts"]
    assert (now["on_you"], now["on_you_now"], now["waiting"], now["left"]) == (1, 1, 0, 1)


def test_waiting_since_is_the_latest_end_of_what_it_waits_on() -> None:
    view = progress.reconcile(
        record(
            cp("a", state="done", ended_at=NOW - 500, started_at=NOW - 900, after=[]),
            cp("b", state="done", ended_at=NOW - 200, started_at=NOW - 900, after=[]),
            cp("w", kind="wait", owner="user", after=["a", "b"]),
        ),
        Facts(),
        NOW,
    )
    assert rows(view)["w"]["waiting_since"] == NOW - 200
    assert view["asks"][0]["waits_on_you"] is True


def test_the_seen_stamp_answers_what_changed_since_the_last_look(
    _state: progress.ProgressState,
) -> None:
    # A session with no record: a stamp, no record, no moved write time.
    assert progress.mark_seen(_state, "none", "me", None, None, NOW) == {
        "seen_at": NOW,
        "since": None,
    }
    assert progress.read_record(_state, "none") is None
    assert progress.mark_seen(_state, "none", "me", None, None, NOW + 5)["since"] == {
        "from": NOW,
        "done": [],
        "done_count": 0,
        "asks_added": [],
        "moved_min": 0,
    }
    progress.write_record(_state, "s1", post(cp("a", size_min=10)), Facts(), NOW)
    rec = progress.read_record(_state, "s1")
    first = progress.mark_seen(_state, "s1", "me", progress.reconcile(rec, Facts(), NOW), rec, NOW)
    assert first["since"] is None
    # Later: a is done, an ask is added that moves the machine finish out 30 minutes.
    asks = [{"id": "a1", "title": "First ask"}, {"id": "a2", "title": "Second ask"}]
    progress.write_record(
        _state,
        "s1",
        post(cp("a", state="done"), cp("n", ask="a2", size_min=30), asks=asks),
        Facts(),
        NOW + 600,
    )
    progress.write_record(
        _state,
        "s1",
        post(cp("n", ask="a2", size_min=30), cp("m", ask="a2", size_min=15), asks=asks),
        Facts(),
        NOW + 700,
    )
    rec = progress.read_record(_state, "s1")
    view = progress.reconcile(rec, Facts(), NOW + 800)
    second = progress.mark_seen(_state, "s1", "me", view, rec, NOW + 800)
    since = second["since"]
    assert since["done"] == [{"name": "a", "ask_title": "First ask", "ended_at": NOW + 600}]
    assert since["done_count"] == 1
    assert since["asks_added"] == [{"title": "Second ask", "at": NOW + 600}]
    assert since["from"] == NOW
    # Net of the logged machine moves since the stamp: from where the first started to the last.
    assert since["moved_min"] == round((int(NOW + 3400) - int(NOW + 1200)) / 60)
    # Another user has their own stamp; the stamp never touched the record.
    assert progress.mark_seen(_state, "s1", "you", view, rec, NOW + 900)["since"] is None
    assert progress.read_record(_state, "s1")["last_write_at"] == NOW + 700  # type: ignore[index]
    # The window is never longer than 48 hours.
    late = progress.mark_seen(_state, "s1", "me", view, rec, NOW + 800 + 3 * 86400)
    assert late["since"]["done"] == [] and late["since"]["asks_added"] == []


def test_an_old_record_without_the_new_keys_reads_and_writes(
    _state: progress.ProgressState,
) -> None:
    old = record(cp("a", state="done", ended_at=NOW - 10), cp("b"))
    old["finish_log"] = [{"at": NOW - 500, "ask": "a1", "before": None, "after": NOW + 60}]
    view = progress.reconcile(old, Facts(), NOW)
    assert view["finished"] == [] and view["counts"]["left"] == 1
    assert view["moved"] is None
    progress.write_record(_state, "s1", post(cp("a", state="done"), cp("b")), Facts(), NOW)
    with _state.locked() as data:
        data["sessions"]["s1"].pop("finished")
    assert progress.reconcile(progress.read_record(_state, "s1"), Facts(), NOW)["finished"] == []
    progress.write_record(_state, "s1", post(cp("b")), Facts(), NOW + 1)
    assert [e["id"] for e in progress.read_record(_state, "s1")["finished"]] == ["a"]  # type: ignore[index]


# -- review round 1 (2026-12-08)


def test_a_finished_step_a_live_one_waits_on_outlives_the_48_hours(
    _state: progress.ProgressState,
) -> None:
    progress.write_record(_state, "s1", post(cp("a", state="done"), cp("b")), Facts(), NOW)
    progress.write_record(_state, "s1", post(cp("b", after=["a"])), Facts(), NOW + 10)
    late = NOW + progress.FINISHED_KEEP_S + 3600
    for step in range(2):  # and the write after it, and the one after that
        written = progress.write_record(
            _state, "s1", post(cp("b", after=["a"])), Facts(), late + step
        )
        assert [e["id"] for e in written["finished"]] == ["a"]
    # The view still shows only the last 48 hours; the entry goes once nothing names it.
    assert progress.reconcile(written, Facts(), late)["finished"] == []
    written = progress.write_record(_state, "s1", post(cp("b", after=[])), Facts(), late + 5)
    assert written["finished"] == []


def test_finished_is_capped_but_waited_on_entries_do_not_count(
    _state: progress.ProgressState, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(progress, "MAX_FINISHED", 3)
    old = progress.write_record(
        _state, "s1", post(*[cp(f"c{i}", state="done") for i in range(6)]), Facts(), NOW
    )
    assert old["finished"] == []
    for i in range(6):  # six done steps with distinct ends, all dropped
        progress.write_record(
            _state, "s1", post(cp(f"d{i}", state="done"), cp("keep")), Facts(), NOW + 10 * i
        )
    written = progress.write_record(_state, "s1", post(cp("keep")), Facts(), NOW + 100)
    assert len(written["finished"]) == 3
    assert [e["id"] for e in written["finished"]] == ["d5", "d4", "d3"]  # newest first
    view = progress.reconcile(
        {**written, "finished": [{**written["finished"][0], "id": f"x{i}"} for i in range(5)]},
        Facts(),
        NOW + 100,
    )
    assert len(view["finished"]) == 3


def test_machine_moves_have_their_own_log_and_leave_finish_log_alone(
    _state: progress.ProgressState,
) -> None:
    progress.write_record(_state, "s1", post(cp("a", size_min=10)), Facts(), NOW)
    for i in range(60):  # a machine finish that moves on every write
        progress.write_record(_state, "s1", post(cp("a", size_min=10 + i + 1)), Facts(), NOW + i)
    stored = progress.read_record(_state, "s1")
    assert stored is not None
    assert len(stored["finish_log"]) == 1 and stored["finish_log"][0]["ask"] == "a1"
    assert len(stored["machine_log"]) == progress.MAX_MACHINE_LOG
    sized = len(json.dumps({k: v for k, v in stored.items() if k != "machine_log"}))
    assert sized < progress.MAX_RECORD_BYTES  # the machine log is outside the size check


def test_steps_downstream_of_an_unmeasured_step_are_unknown_not_timed() -> None:
    rec = record(
        cp("x", kind="wait", owner="lead", ask="a1", after=[]),  # no measured size
        cp("y", size_min=5, ask="a2", after=["x"]),
        cp("z", size_min=7, ask="a2", after=[]),
        cp("w", kind="wait", owner="user", ask="a3", after=[]),
        cp("v", size_min=3, ask="a3", after=["w", "x"]),
        asks=[{"id": k, "title": k, "at": NOW} for k in ("a1", "a2", "a3")],
    )
    view = progress.reconcile(rec, Facts(), NOW)
    by_ask = {a["id"]: a for a in view["asks"]}
    assert by_ask["a2"]["finish_at"] is None  # y waits on the unmeasured x, z alone is not it
    assert by_ask["a3"]["finish_at"] is None
    assert rows(view)["w"]["unlocks_at"] is None
    assert view["machine_finish_at"] is None  # z alone is not the finish
    assert view["machine_unknown"] == 2  # x, and v behind the user; y is not counted again
    assert view["finish_unknown"] is True and view["unknown_step"] == "x"


def test_the_machine_pass_sets_finish_unknown_even_before_a_user_wait() -> None:
    # The legacy finish stops at the user wait (0 min in); the unmeasured step runs beside it.
    rec = record(
        cp("w", kind="wait", owner="user", after=[]),
        cp("b", size_min=5, after=[]),
        cp("x", kind="wait", owner="lead", after=["b"]),
    )
    view = progress.reconcile(rec, Facts(), NOW)
    assert view["waits_on_user"] is True and view["finish_at"] == int(NOW)
    assert view["finish_unknown"] is True and view["unknown_step"] == "x"


def test_moved_min_is_the_net_change_clamped_at_zero(_state: progress.ProgressState) -> None:
    def seen(log: list[dict[str, Any]]) -> Any:
        rec = {"machine_log": log, "finish_log": [], "asks": []}
        progress.mark_seen(_state, "n", "me", {"asks": [], "finished": []}, rec, NOW)
        return progress.mark_seen(
            _state, "n", "me", {"asks": [], "finished": []}, rec, NOW + 1000
        )["since"]["moved_min"]

    rise_fall = [
        {"at": NOW + 10, "before": NOW + 600, "after": NOW + 3600},
        {"at": NOW + 20, "before": NOW + 3600, "after": NOW + 1200},
    ]
    assert seen(rise_fall) == 10  # +50 then -40: net 10, not 50
    fall = [{"at": NOW + 10, "before": NOW + 3600, "after": NOW + 600}]
    assert seen(fall) == 0
    assert seen([{"at": NOW + 10, "before": NOW + 60, "after": None}]) == 0


def test_a_running_step_is_not_unknown_for_what_it_waited_on() -> None:
    rec = record(
        cp("u", kind="wait", owner="lead", state="running", ask="a1", after=[]),
        cp("d", size_min=10, state="running", ask="a2", started_at=NOW - 60, after=["u"]),
        asks=[{"id": k, "title": k, "at": NOW} for k in ("a1", "a2")],
    )
    view = progress.reconcile(rec, Facts(), NOW)
    by_ask = {a["id"]: a for a in view["asks"]}
    assert rows(view)["d"]["remaining_min"] == 9
    assert by_ask["a2"]["finish_at"] == int(NOW + 9 * 60)
    assert by_ask["a1"]["finish_at"] is None and view["machine_unknown"] == 1
    assert view["machine_finish_at"] is None


# ---------------------------------------------------------------------------
# The queue: at most three of the lead and its sessions at once, one step per agent (2026-12-09)


def _minutes(view: dict[str, Any], key: str = "machine_finish_at") -> int:
    return round((view[key] - NOW) / 60)


def _sessions(count: int, size: int, kind: str = "build") -> list[dict[str, Any]]:
    return [
        cp(f"s{i}", kind=kind, owner=f"session:k{i}", size_min=size, after=[])
        for i in range(count)
    ]


def test_the_drizzle_shape_finishes_at_the_end_of_the_lead_queue() -> None:
    helpers = [
        cp(f"h{i}", owner=f"agent:H{i}", state="running", size_min=size, started_at=NOW, after=[])
        for i, size in enumerate((4, 4, 17, 17))
    ]
    leads = [
        cp(f"l{i}", kind="review", size_min=size, after=[])
        for i, size in enumerate((3, 5, 6, 8, 10, 12, 14))
    ]
    steps = [*helpers, *leads, cp("you", kind="wait", owner="user", after=[])]
    view = progress.reconcile(record(*steps), Facts(), NOW)
    # Subagents take no place; the lead's seven reviews run one after the other: 3 + 5 + 6 +
    # 8 + 10 + 12 + 14 = 58 minutes (it was 17, the longest single step, before the queue).
    assert _minutes(view) == 58


def test_a_fourth_ready_session_step_starts_when_the_first_ends() -> None:
    steps = [
        cp(f"s{i}", owner=f"session:k{i}", size_min=size, after=[])
        for i, size in enumerate((5, 20, 20, 10))
    ]
    assert _minutes(progress.reconcile(record(*steps), Facts(), NOW)) == 20  # 5 to 15
    steps[3] = cp("s3", owner="session:k3", size_min=30, after=[])
    assert _minutes(progress.reconcile(record(*steps), Facts(), NOW)) == 35


def test_subagents_take_no_shared_place() -> None:
    steps = [cp(f"h{i}", owner=f"agent:H{i}", size_min=10 + i, after=[]) for i in range(5)]
    assert _minutes(progress.reconcile(record(*steps), Facts(), NOW)) == 14


def test_two_ready_lead_reviews_run_one_after_the_other() -> None:
    steps = [
        cp("r1", kind="review", size_min=6, after=[]),
        cp("r2", kind="review", size_min=6, after=[]),
    ]
    assert _minutes(progress.reconcile(record(*steps), Facts(), NOW)) == 12
    mixed = [*steps, cp("h", owner="agent:H", size_min=9, after=[])]
    assert _minutes(progress.reconcile(record(*mixed), Facts(), NOW)) == 12


def test_one_session_does_one_step_at_a_time_and_two_sessions_overlap() -> None:
    same = [
        cp("b", owner="session:k", size_min=10, after=[]),
        cp("r", kind="review", owner="session:k", size_min=6, after=[]),
    ]
    assert _minutes(progress.reconcile(record(*same), Facts(), NOW)) == 16
    two = [same[0], cp("r", kind="review", owner="session:j", size_min=6, after=[])]
    assert _minutes(progress.reconcile(record(*two), Facts(), NOW)) == 10


def test_a_lead_check_and_a_pr_wait_take_no_place() -> None:
    kids = _sessions(3, 10)
    ci = cp("ci", kind="check", size_min=30, after=[])
    pr_check = cp("pc", kind="check", owner="pr:acme/web#7", size_min=25, after=[])
    assert _minutes(progress.reconcile(record(*kids, ci, pr_check), Facts(), NOW)) == 30


def test_a_user_step_still_stops_the_clock_and_an_unmeasured_step_is_unknown() -> None:
    steps = [
        cp("b", owner="agent:B", size_min=5, after=[]),
        cp("w", kind="wait", owner="user", after=["b"]),
        cp("late", owner="agent:L", size_min=9, after=["w"]),
    ]
    view = progress.reconcile(record(*steps), Facts(), NOW)
    assert _minutes(view, "finish_at") == 5 and view["unknown_step"] is None
    assert view["finish_unknown"] is True and view["machine_finish_at"] is None
    unknown = progress.reconcile(
        record(cp("b", owner="agent:B", size_min=5, after=[]), cp("x", kind="wait", after=[])),
        Facts(),
        NOW,
    )
    assert unknown["finish_unknown"] is True and unknown["machine_unknown"] == 1


def test_a_session_wait_or_check_takes_no_place_like_the_lead_s() -> None:
    waits = [cp(f"u{i}", kind="wait", owner=f"session:k{i}", after=[]) for i in range(3)]
    review = cp("r", kind="review", size_min=5, after=[])
    view = progress.reconcile(record(*waits, review), Facts(), NOW)
    # Three children waiting on CI hold nothing: the review is measured and ends at 5.
    assert view["machine_finish_at"] is None and view["machine_unknown"] == 3
    checks = [
        cp(f"c{i}", kind="check", owner=f"session:k{i}", size_min=30, after=[]) for i in range(4)
    ]
    assert _minutes(progress.reconcile(record(*checks), Facts(), NOW)) == 30


def test_one_subagent_does_one_step_at_a_time_and_two_subagents_overlap() -> None:
    same = [
        cp("b", owner="agent:A", size_min=10, after=[]),
        cp("r", kind="review", owner="agent:A", size_min=6, after=[]),
    ]
    assert _minutes(progress.reconcile(record(*same), Facts(), NOW)) == 16
    two = [same[0], cp("r", kind="review", owner="agent:B", size_min=6, after=[])]
    assert _minutes(progress.reconcile(record(*two), Facts(), NOW)) == 10


def test_an_unknown_step_holds_its_place_and_what_waits_for_it_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No step can reach this today (every plan, build, review and fix has a seed size), so
    # the guard is checked on the simulation itself with the size of three session builds
    # taken away.
    real = progress._size

    def sized(cp: Any, learned: Any, who: Any = (None, None)) -> Any:
        if cp["id"].startswith("u"):
            return None, None
        return real(cp, learned, who)

    monkeypatch.setattr(progress, "_size", sized)
    holders = [cp(f"u{i}", kind="build", owner=f"session:k{i}", after=[]) for i in range(3)]
    waiting = cp("r", kind="review", size_min=5, after=[])
    view = progress.reconcile(record(*holders, waiting), Facts(), NOW)
    # The three unmeasured steps keep all three places, so the review never gets one.
    assert view["machine_finish_at"] is None and view["machine_unknown"] == 4
    assert view["finish_unknown"] is True
    free = progress.reconcile(record(*holders[:2], waiting), Facts(), NOW)
    assert free["machine_finish_at"] is None and free["machine_unknown"] == 2
    # A step chained behind the blocked review is unknown too, and the pass still ends.
    chain = progress.reconcile(
        record(*holders, waiting, cp("t", kind="fix", size_min=4)), Facts(), NOW
    )
    assert chain["machine_finish_at"] is None and chain["machine_unknown"] == 4


def _helper_builds(count: int, minutes: int) -> tuple[list[Helper], list[dict[str, Any]]]:
    helpers = [
        Helper(f"c{i}", f"Build {i}", False, NOW - 200 - minutes * 60, NOW - 200)
        for i in range(count)
    ]
    steps = [cp(f"c{i}", owner=f"agent:Build {i}", state="done", after=[]) for i in range(count)]
    return helpers, steps


def _measured_builds(count: int, minutes: int) -> list[dict[str, Any]]:
    return [
        cp(
            f"d{i}",
            owner=f"agent:D{i}",
            state="done",
            after=[],
            measured={
                "helper": f"d{i}",
                "kind": "build",
                "start": NOW - 9000,
                "end": NOW - 9000 + minutes * 60,
            },
        )
        for i in range(count)
    ]


def test_a_chat_with_five_measured_builds_sizes_the_next_one_by_them() -> None:
    new = cp("n", owner="agent:New", after=[])
    five = progress.reconcile(
        record(*_measured_builds(5, 40), new), Facts(sizes={"build": 14}), NOW
    )
    assert _minutes(five, "finish_at") == 40
    four = progress.reconcile(
        record(*_measured_builds(4, 40), new), Facts(sizes={"build": 14}), NOW
    )
    assert _minutes(four, "finish_at") == 14


def test_the_archive_counts_only_measured_runs_once_per_helper() -> None:
    new = cp("n", owner="agent:New", after=[])
    box = Facts(sizes={"build": 14})

    def view(finished: list[dict[str, Any]]) -> int:
        rec = record(new)
        rec["finished"] = finished
        return _minutes(progress.reconcile(rec, box, NOW), "finish_at")

    def run(helper: str) -> dict[str, Any]:
        return {"helper": helper, "kind": "build", "start": NOW - 9000, "end": NOW - 6600}

    def entry(cid: str, helper: str) -> dict[str, Any]:
        return {"id": cid, "owner": f"agent:{cid}", "kind": "build", "measured": run(helper)}

    assert view([entry(f"f{i}", f"h{i}") for i in range(5)]) == 40
    # One helper renamed five times is one sample, not five.
    assert view([entry(f"f{i}", "h0") for i in range(5)]) == 14
    # A finished step with no measured run (write times only) is never a sample.
    plain = [
        {
            "id": f"p{i}",
            "owner": f"agent:P{i}",
            "kind": "build",
            "started_at": NOW - 9000,
            "ended_at": NOW,
        }
        for i in range(5)
    ]
    assert view(plain) == 14
    # The same helper live and archived counts once.
    both = record(*_measured_builds(4, 40), new)
    both["finished"] = [entry("old", "d0")]
    assert _minutes(progress.reconcile(both, box, NOW), "finish_at") == 14


def test_a_dropped_step_archives_its_measured_run(_state: progress.ProgressState) -> None:
    helpers, steps = _helper_builds(5, 40)
    facts = Facts(helpers=helpers, sizes={"build": 14})
    new = cp("n", owner="agent:New", after=[])
    progress.write_record(_state, "s1", post(*steps, new), facts, NOW)
    progress.write_record(_state, "s1", post(new), facts, NOW)
    kept = progress.read_record(_state, "s1")
    assert kept is not None and len(kept["finished"]) == 5
    assert {e["measured"]["helper"] for e in kept["finished"]} == {f"c{i}" for i in range(5)}
    assert _minutes(progress.reconcile(kept, facts, NOW), "finish_at") == 40


def test_an_unchanged_write_logs_no_machine_move(_state: progress.ProgressState) -> None:
    helpers, steps = _helper_builds(5, 40)
    facts = Facts(helpers=helpers, sizes={"build": 14})
    new = cp("n", owner="agent:New", after=[])
    progress.write_record(_state, "s1", post(*steps, new), facts, NOW)
    first = progress.read_record(_state, "s1")
    assert first is not None
    progress.write_record(_state, "s1", post(new), facts, NOW)
    second = progress.read_record(_state, "s1")
    # Dropping the five done steps changes nothing the reader sees (the archive still sizes
    # the new build), so the log gains no move.
    assert second is not None and second["machine_log"] == first["machine_log"]
    progress.write_record(_state, "s1", post(new), facts, NOW)
    third = progress.read_record(_state, "s1")
    assert third is not None and third["machine_log"] == first["machine_log"]


def test_a_lead_check_scheduled_for_tomorrow_is_not_todays_machine_finish() -> None:
    # The shape of the live record (2026-12-09): everything done, one open lead check with no
    # size whose time is a scheduled reminder tomorrow morning.
    tomorrow = NOW + 15 * 3600
    steps = [
        cp("w-install", kind="check", state="done", after=[]),
        cp("live", kind="check", after=["w-install"], until_at=tomorrow),
    ]
    view = progress.reconcile(record(*steps), Facts(), NOW)
    assert view["machine_finish_at"] == int(tomorrow) and view["finish_at"] == int(tomorrow)
    assert rows(view)["live"]["remaining_min"] == 15 * 60
    # A wait with a time is measured too; behind it, work starts after that time.
    wait = cp("w", kind="wait", after=[], until_at=tomorrow)
    after = cp("b", kind="review", owner="session:k", size_min=6, after=["w"])
    view = progress.reconcile(record(wait, after), Facts(), NOW)
    assert view["machine_finish_at"] == int(tomorrow + 6 * 60) and view["machine_unknown"] == 0
    # A time already past changes nothing; the owner's waits stay apart.
    past = cp("c", kind="check", size_min=5, after=[], until_at=NOW - 60)
    mine = cp("you", kind="wait", owner="user", after=[])
    view = progress.reconcile(record(past, mine), Facts(), NOW)
    assert _minutes(view) == 5


def _through_store(
    state: progress.ProgressState, *steps: dict[str, Any], now: float = NOW, view_at: float
) -> dict[str, Any]:
    progress.write_record(state, "s1", post(*steps), Facts(), now)
    stored = progress.read_record(state, "s1")
    assert stored is not None
    return progress.reconcile(stored, Facts(), view_at)


def test_a_running_dated_lead_step_ends_at_its_time(_state: progress.ProgressState) -> None:
    tomorrow = NOW + 15 * 3600
    check = cp("c", kind="check", state="running", after=[], until_at=tomorrow)
    view = _through_store(_state, check, view_at=NOW + 5 * 60)
    assert view["machine_finish_at"] == int(tomorrow) and view["finish_at"] == int(tomorrow)
    assert rows(view)["c"]["over"] is False
    wait = cp("w", kind="wait", state="running", after=[], until_at=tomorrow)
    view = _through_store(_state, wait, view_at=NOW + 5 * 60)
    got = rows(view)["w"]
    assert view["machine_finish_at"] == int(tomorrow) and got["over"] is False
    assert got["remaining_min"] == 15 * 60 - 5


def test_until_at_must_be_finite_and_within_thirty_days(_state: progress.ProgressState) -> None:
    for bad in (float("inf"), float("nan")):
        with pytest.raises(ValidationError):
            post(cp("w", kind="wait", after=[], until_at=bad))
    with pytest.raises(progress.RecordInvalid, match="30 days"):
        progress.write_record(
            _state,
            "s1",
            post(cp("w", kind="wait", after=[], until_at=NOW + 31 * 86400)),
            Facts(),
            NOW,
        )
    ok = post(cp("w", kind="wait", after=[], until_at=NOW + 29 * 86400))
    assert progress.write_record(_state, "s1", ok, Facts(), NOW)


def test_a_dated_wait_behind_a_user_step_shows_its_time_not_zero() -> None:
    tomorrow = NOW + 15 * 3600
    steps = [
        cp("you", kind="wait", owner="user", after=[]),
        cp("w", kind="wait", after=["you"], until_at=tomorrow),
    ]
    got = rows(progress.reconcile(record(*steps), Facts(), NOW))["w"]
    assert got["remaining_min"] == 15 * 60


def test_a_row_without_until_at_stores_no_such_key(_state: progress.ProgressState) -> None:
    stored = progress.write_record(
        _state,
        "s1",
        post(cp("a", after=[]), cp("w", kind="wait", after=[], until_at=NOW + 3600)),
        Facts(),
        NOW,
    )
    by_id = {c["id"]: c for c in stored["checkpoints"]}
    assert "until_at" not in by_id["a"] and by_id["w"]["until_at"] == NOW + 3600


# -- the server's own notes, answers and auto-placed messages (2026-12-10)


def _unplaced_ids(*texts: str, markers: tuple[str, ...] = ()) -> list[str]:
    store = Store(items=[_item(f"m{i}", NOW + i, "user", t) for i, t in enumerate(texts, 1)])
    messages, _ = progress.new_messages(store, "s1", NOW, markers=markers)
    return [m.id for m in messages]


def _merge_note(**pull: Any) -> str:
    watched = merge_watch.Watched(
        repo="acme/web", number=5, url="https://github.com/acme/web/pull/5"
    )
    return merge_watch.note_text(watched, {"title": "Fix (the) header", **pull})


SERVER_NOTES = [
    _merge_note(
        state="closed",
        merged=True,
        merged_at="2026-10-21T17:00:04Z",
        merge_commit_sha="11c89f51aaaa",
        merged_by={"login": "some-bot[bot]"},
    ),
    _merge_note(state="closed", closed_at="2026-10-21T17:00:04Z"),
    "Child prompt answered: Build it (ab12...): the user picked Yes.",
    "\n\n".join(
        report_push.entry_text(entry)
        for entry in (
            {"child": "conv_a", "title": "Builder", "text": "done\n\nall green", "shells": 2},
            {"child": "conv_b", "title": "Other", "kind": "notice"},
        )
    ),
    continuation.BACKGROUND_RESUME_TEXT,
    continuation.WRAPUP_DONE_TEXT,
    continuation.WRAPUP_FAILED_TEXT,
    continuation.WRAPUP_POSTPONED_TEXT,
    continuation.COMPACT_RESUME_TEXT,
    continuation.RUNNER_INTERRUPTED_TEXT,
]


def test_the_servers_own_notes_are_not_unplaced() -> None:
    assert _unplaced_ids(*SERVER_NOTES) == []


def test_a_request_added_to_a_notes_words_is_still_unplaced() -> None:
    added = [f"{note}\nplease also fix the header" for note in SERVER_NOTES]
    added.append("Merge watcher: PR #5 (x) can you merge this one too?")
    assert len(_unplaced_ids(*added)) == len(added)


def test_the_runner_interrupted_note_matches_upstreams_words() -> None:
    source = Path(__file__).parents[3] / "upstream" / "omnigent" / "runner" / "app.py"
    joined = "".join(re.findall(r'^\s*"([^"\n]*)"$', source.read_text(), re.MULTILINE))
    assert continuation.RUNNER_INTERRUPTED_TEXT in joined


def test_lines_for_a_real_card_or_step_are_not_unplaced(
    _state: progress.ProgressState, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(cards.STATE_FILE_ENV, str(tmp_path / "cards.json"))
    cards.reset_shared()
    card = cards.file_card(
        cards.shared_state(),
        session_id="s1",
        kind="vote",
        text="Which?",
        tag="follow-page",
        now=time.time(),
    )
    progress.write_record(_state, "s1", post(cp("s9")), Facts(), NOW)
    long = "x" * 200  # the marker sits past the snippet
    texts = (
        f'Answer to your question "{long}": yes [card {card["id"]}]',
        "Done: Run the tests. [step s9]",
        f"Looks good {long} [vote follow-page]",
        "what does [step s9] mean?",
        "please redo [step 3]",
        "and this one [card x]",
    )
    store = Store(items=[_item(f"m{i}", NOW + i, "user", t) for i, t in enumerate(texts, 1)])
    messages = progress.gather_facts(store, "s1", since=NOW).messages
    assert [m.id for m in messages] == ["m4", "m5", "m6"]
    assert progress.unplaced_count(store, "s1") == 3
    cards.reset_shared()


def _turn(iid: str, at: float, response: str, kind: str = "message") -> Any:
    item = _item(iid, at, "assistant", "ok")
    item.type, item.response_id = kind, response
    if kind != "message":
        item.data = SimpleNamespace()
    return item


def _answered(*items: Any) -> set[str]:
    """Items oldest first."""
    store = Store(items=list(reversed(items)))
    wanted = {i.id for i in items if getattr(i.data, "role", None) == "user"}
    return progress.answered_messages(store, "s1", wanted)


def test_only_a_turn_that_began_after_a_message_answers_it() -> None:
    ask = _item("m1", NOW + 100, "user", "and the footer")
    closed = _turn("a0", NOW + 90, "r0")
    assert _answered(closed, ask, _turn("a1", NOW + 110, "r1")) == {"m1"}
    assert _answered(closed, ask, _turn("a1", NOW + 110, "r0")) == set()  # the same turn
    assert _answered(ask, _turn("a1", NOW + 110, "r1")) == {"m1"}  # the chat's first turn
    assert _answered(closed, ask) == set()


def test_text_from_a_turn_already_running_does_not_answer() -> None:
    running = _turn("f1", NOW + 90, "r1", "function_call_output")
    queued = _item("m1", NOW + 100, "user", "and the footer")
    # A Claude chat gives the rest of the running turn a new response id.
    rest = _turn("a1", NOW + 110, "r2")
    assert _answered(running, queued, rest) == set()
    later = _item("m2", NOW + 200, "user", "thanks")
    reply = _turn("a2", NOW + 210, "r3")
    assert _answered(running, queued, rest, later, reply) == {"m1", "m2"}


def test_a_write_reads_which_messages_were_answered() -> None:
    reply = _turn("a1", NOW + 20, "r1")
    store = Store(items=[reply, _item("m1", NOW + 10, "user", "and the footer")])
    assert progress.gather_facts(store, "s1", since=NOW).answered == set()
    assert progress.gather_facts(store, "s1", since=NOW, answers=True).answered == {"m1"}


def test_a_message_stays_unplaced_until_a_write_names_it(
    _state: progress.ProgressState,
) -> None:
    progress.write_record(_state, "s1", post(cp("c1")), Facts(), NOW)
    message = Message("m1", NOW + 110, "merge them when ready")
    progress.write_record(_state, "s1", post(cp("c1")), Facts(messages=[message]), NOW + 115)
    replied = Facts(messages=[message], replies_at=[NOW + 120])

    def listed() -> list[str]:
        view = progress.reconcile(progress.read_record(_state, "s1"), replied, NOW + 200)
        return [u["id"] for u in view["unplaced"]]

    assert listed() == ["m1"]
    named = replace(replied, answered={"m1"})
    written = progress.write_record(_state, "s1", post(cp("c1")), named, NOW + 130)
    assert written["auto_placed"] == [{"id": "m1", "text": "merge them when ready"}]
    assert listed() == []
    again = progress.write_record(_state, "s1", post(cp("c1")), named, NOW + 140)
    assert again["auto_placed"] == [] and listed() == []


def _many(count: int) -> Facts:
    messages = [Message(f"msg_{i:032d}", NOW + 10 + i, f"ask {i}") for i in range(count)]
    return Facts(messages=messages, answered={m.id for m in messages})


@pytest.mark.parametrize("count", [11, 201])
def test_every_answered_message_is_named_once(_state: progress.ProgressState, count: int) -> None:
    progress.write_record(_state, "s1", post(cp("c1")), Facts(), NOW)
    facts = _many(count)
    written = progress.write_record(_state, "s1", post(cp("c1")), facts, NOW + 900)
    assert len(written["auto_placed"]) == count
    again = progress.write_record(_state, "s1", post(cp("c1")), facts, NOW + 901)
    assert again["auto_placed"] == []
    assert len(again["auto_named"]) == count


def test_names_that_do_not_fit_the_record_stay_unplaced(
    _state: progress.ProgressState, monkeypatch: pytest.MonkeyPatch
) -> None:
    progress.write_record(_state, "s1", post(cp("c1")), Facts(), NOW)
    monkeypatch.setattr(progress, "MAX_RECORD_BYTES", 2000)
    facts = _many(100)
    written = progress.write_record(_state, "s1", post(cp("c1")), facts, NOW + 900)
    named = {m["id"] for m in written["auto_placed"]}
    assert 0 < len(named) < 100 and named == set(written["auto_named"])
    view = progress.reconcile(written, facts, NOW + 900)
    assert len(view["unplaced"]) == 100 - len(named)


# -- a step's pull request (2026-12-10)


@pytest.mark.parametrize(
    "link", ["acme/web#379", "https://github.com/Acme/Web/pull/379"], ids=["short", "url"]
)
def test_a_step_with_a_pr_field_ticks_done_on_merge(
    _state: progress.ProgressState, link: str
) -> None:
    progress.write_record(_state, "s1", post(cp("smoke", pr=link)), Facts(), NOW)
    stored = progress.read_record(_state, "s1")
    merged = Facts(prs={"acme/web#379": {"state": "merged", "merged_at": NOW + 50}})
    step = rows(progress.reconcile(stored, merged, NOW + 60))["smoke"]
    assert (step["state"], step["ended_at"]) == ("done", NOW + 50)
    assert step["pr"].lower() == "acme/web#379"  # a rebuilt record keeps the link
    for other in ("open", "closed"):
        facts = Facts(prs={"acme/web#379": {"state": other}})
        assert rows(progress.reconcile(stored, facts, NOW + 60))["smoke"]["state"] == "next"


@pytest.mark.parametrize("link", ["PR 379", "./..#1", "acme/..#1"])
def test_a_bad_pr_field_is_refused(link: str) -> None:
    with pytest.raises(ValidationError, match="pr must be"):
        post(cp("c1", pr=link))


def test_a_lead_step_that_names_a_pr_without_a_link_is_noted_once(
    _state: progress.ProgressState,
) -> None:
    name = "Full smoke and owner review PR 379"
    linked = progress.write_record(
        _state, "s0", post(cp("c1", name=name, pr="acme/web#379")), Facts(), NOW
    )
    assert linked["pr_note"] is None
    first = progress.write_record(_state, "s1", post(cp("c1", name=name)), Facts(), NOW)
    assert "c1 names PR 379" in first["pr_note"]
    again = progress.write_record(_state, "s1", post(cp("c1", name=name)), Facts(), NOW + 1)
    assert again["pr_note"] is None


def test_done_on_an_open_pr_step_is_refused(_state: progress.ProgressState) -> None:
    owner = "pr:acme/web#378"
    open_pr = Facts(prs={"acme/web#378": {"state": "open"}})
    progress.write_record(
        _state, "s1", post(cp("m", owner=owner, kind="wait", state="running")), open_pr, NOW
    )
    written = progress.write_record(
        _state, "s1", post(cp("m", owner=owner, kind="wait", state="done")), open_pr, NOW + 5
    )
    step = written["checkpoints"][0]
    assert (step["state"], step["ended_at"]) == ("running", None)
    assert "acme/web#378 is still open" in written["pr_note"]


def test_done_on_a_pr_step_nobody_can_check_is_allowed_and_said(
    _state: progress.ProgressState,
) -> None:
    body = post(cp("m", owner="pr:acme/web#378", kind="wait", state="done"))
    written = progress.write_record(_state, "s1", body, Facts(), NOW)
    assert written["checkpoints"][0]["state"] == "done"
    assert "could not be checked" in written["pr_note"]
    again = progress.write_record(_state, "s1", body, Facts(), NOW + 1)
    assert again["pr_note"] is None


async def test_the_route_passes_on_what_the_write_says(monkeypatch: pytest.MonkeyPatch) -> None:
    async def found(*args: Any) -> Any:
        return object()

    async def same(facts: Facts, *args: Any) -> Facts:
        return facts

    monkeypatch.setattr(router, "_conversation", found)
    monkeypatch.setattr(router, "_may_write_session", found)
    monkeypatch.setattr(router, "_progress_owner", found)
    monkeypatch.setattr(router, "_live_facts", same)
    monkeypatch.setattr(router, "_gather_progress", lambda *args, **kw: Facts())
    monkeypatch.setattr(progress, "write_record", lambda *args: record(cp("c1")) | said)
    said = {"auto_placed": [{"id": "m1", "text": "hi"}], "pr_note": "m is still open"}
    view = await router.post_progress("s1", post(cp("c1")), None)
    assert {key: view[key] for key in said} == said
    said = {"auto_placed": [], "pr_note": None}
    view = await router.post_progress("s1", post(cp("c1")), None)
    assert not {"auto_placed", "pr_note"} & view.keys()


def test_an_answered_card_does_not_finish_an_open_pr_step(
    _state: progress.ProgressState,
) -> None:
    facts = Facts(prs={"acme/web#378": {"state": "open"}}, cards={"k1": NOW})
    step = cp("m", owner="pr:acme/web#378", kind="wait", state="done", card_id="k1")
    written = progress.write_record(_state, "s1", post(step), facts, NOW)
    assert written["checkpoints"][0]["state"] == "running"
    assert written["checkpoints"][0]["ended_at"] is None
    assert "still open" in written["pr_note"]
    assert progress.freeze_card_steps(_state, "s1", "k1", NOW) == 0
    assert rows(progress.reconcile(written, facts, NOW))["m"]["state"] == "running"


# ---------------------------------------------------------------------------
# An honest finish: overdue, idle, spans per class of step, and what the clock leaves out


def _span(cid: str, owner: str, kind: str, minutes: float, ago: float = 60) -> dict[str, Any]:
    """A finished-archive entry whose step ran *minutes* and ended *ago* minutes back."""
    end = NOW - ago * 60
    return {
        "id": cid,
        "ask": "a1",
        "ask_title": "First ask",
        "name": cid,
        "owner": owner,
        "owner_label": owner,
        "kind": kind,
        "started_at": end - minutes * 60,
        "ended_at": end,
    }


def _kid(cid: str, busy: bool = True, ran: float = 0, quiet: float = 1, **kw: Any) -> Child:
    seen = NOW - quiet * 60
    return Child(cid, cid, labels.WORKING, busy, False, NOW - ran * 60, seen, **kw)


def _with_spans(rec: dict[str, Any], owner: str, kind: str, *minutes: float) -> dict[str, Any]:
    rec["finished"] = [
        *rec.get("finished", []),
        *(_span(f"{owner}-{kind}-{i}", owner, kind, m) for i, m in enumerate(minutes)),
    ]
    return rec


def test_a_child_session_build_is_sized_by_session_spans_not_helper_runs() -> None:
    new = cp("n", owner="session:new", after=[])
    rec = _with_spans(record(new), "session:old", "build", 66, 117, 117)
    view = progress.reconcile(rec, Facts(sizes={"build": 15, "build/opus": 15}), NOW)
    assert rows(view)["n"]["remaining_min"] == 117
    assert view["finish_basis"] == "measured" and _minutes(view) == 117


@pytest.mark.parametrize("spans", [(), (66, 117)])
def test_a_child_session_step_with_no_span_history_is_unknown(spans) -> None:
    new = cp("n", owner="session:new", after=[])
    rec = _with_spans(record(new), "session:old", "build", *spans)
    view = progress.reconcile(rec, Facts(sizes={"build": 15}), NOW)
    assert rows(view)["n"]["remaining_min"] is None
    assert view["machine_finish_at"] is None and view["machine_unknown"] == 1
    assert view["finish_unknown"] is True and view["finish_basis"] == "lower_bound"


@pytest.mark.parametrize(("owner", "key"), [("lead", "lead/check"), ("pr:acme/web#7", "pr/check")])
def test_lead_and_pr_checks_are_sized_by_their_own_spans(owner: str, key: str) -> None:
    step = cp("c", kind="check", owner=owner, after=[])
    box = progress.reconcile(record(step), Facts(sizes={key: 50, "check": 8}), NOW)
    assert rows(box)["c"]["remaining_min"] == 50
    own = _with_spans(record(step), owner, "check", 80, 90, 100)
    view = progress.reconcile(own, Facts(sizes={key: 50}), NOW)
    assert rows(view)["c"]["remaining_min"] == 95  # the chat's own p75 first
    none = progress.reconcile(record(step), Facts(sizes={"check": 8}), NOW)
    assert rows(none)["c"]["remaining_min"] is None and none["machine_finish_at"] is None


def test_box_wide_span_sizes_come_from_the_viewers_finished_steps(
    _state: progress.ProgressState,
) -> None:
    done = {"state": "done", "started_at": NOW - 6000, "ended_at": NOW}
    with _state.locked() as data:
        data["sessions"]["mine"] = {
            "user": "local",
            "checkpoints": [
                cp("a", owner="session:k", **done),
                cp("dated", kind="check", until_at=NOW, **done),
                cp("gone", owner="session:k", **{**done, "state": "dropped"}),
            ],
            "finished": [
                _span("b", "session:j", "build", 20),
                _span("c", "session:i", "build", 40),
                _span("h", "agent:H", "build", 5),
            ],
        }
        data["sessions"]["theirs"] = {
            "user": "other",
            "finished": [_span(f"t{i}", "lead", "check", 5) for i in range(3)],
        }
    learned = progress.learned_sizes(_state, NOW)
    assert learned == {"session/build": 70, "p90:session/build": 88}


def test_a_child_step_past_its_p90_has_no_known_end() -> None:
    step = cp("x", owner="session:k", kind="fix", state="running", after=[])
    rec = _with_spans(record(step), "session:o", "fix", 80, 120, 130)
    view = progress.reconcile(rec, Facts(children={"k": _kid("k", ran=550)}), NOW)
    got = rows(view)["x"]
    assert (got["remaining_min"], got["overdue"], got["idle"]) == (None, True, False)
    assert view["overdue"] == 1 and view["finish_basis"] == "lower_bound"
    assert view["machine_finish_at"] is None and view["machine_unknown"] == 1
    assert view["finish_unknown"] is True and view["unknown_reason"] == "overdue"


def test_an_idle_child_step_has_no_known_end() -> None:
    step = cp("x", owner="session:k", state="running", size_min=60, after=[])
    review = cp("r", kind="review", size_min=5, after=[])
    facts = Facts(children={"k": _kid("k", busy=False, ran=40, quiet=30)})
    view = progress.reconcile(record(step, review), facts, NOW)
    got = rows(view)["x"]
    assert (got["remaining_min"], got["idle"], got["overdue"]) == (None, True, False)
    assert view["idle"] == 1 and view["finish_basis"] == "lower_bound"
    assert view["machine_finish_at"] is None and view["finish_unknown"] is True
    # A child waiting on its own CI or background shell is still going.
    held = Facts(children={"k": _kid("k", busy=False, ran=10, quiet=30, waiting=True)})
    view = progress.reconcile(record(step, review), held, NOW)
    assert view["idle"] == 0 and rows(view)["x"]["remaining_min"] == 50
    assert view["finish_basis"] == "measured" and _minutes(view) == 50


@pytest.mark.parametrize(
    ("shells", "touched_min_ago", "ci_pending", "waiting"),
    [
        ("1", 5, 0, True),
        ("1", 600, 0, False),  # a stale label no longer holds
        (None, 5, 2, True),
        (None, 5, 0, False),
    ],
)
def test_a_child_waiting_on_its_own_shell_or_ci_is_marked_waiting(
    monkeypatch: pytest.MonkeyPatch,
    shells: str | None,
    touched_min_ago: int,
    ci_pending: int,
    waiting: bool,
) -> None:
    row = _family(
        "k",
        updated_at=time.time() - touched_min_ago * 60,
        labels={labels.ORCH: "s1", **({labels.BG_SHELLS: shells} if shells else {})},
    )
    card = {"state": "open", "ci": {"pending": ci_pending}}
    monkeypatch.setattr(prs, "_cards", {("acme/web", 7): (0.0, card)})
    monkeypatch.setattr(prs, "cached_trackers", lambda: {("acme/web", 7): {"k"}})
    facts = progress.gather_facts(_lead_store(), "s1", family_rows=lambda: [row])
    assert facts.children["k"].waiting is waiting


def test_machine_steps_behind_a_merge_wait_are_counted() -> None:
    steps = [
        cp("now", kind="review", size_min=5, after=[]),
        cp("lv-merge", kind="wait", owner="pr:acme/web#8", after=[]),
        cp("r3-web", size_min=15, after=["lv-merge"]),
        cp("in-build", size_min=15, after=["r3-web"]),
    ]
    view = progress.reconcile(record(*steps), Facts(), NOW)
    assert view["behind_you"] == 2 and view["finish_basis"] == "lower_bound"
    assert view["machine_finish_at"] is None and view["machine_unknown"] == 2
    assert view["finish_unknown"] is True
    alone = progress.reconcile(record(*steps[:2]), Facts(), NOW)
    assert alone["behind_you"] == 0 and alone["finish_basis"] == "measured"
    assert _minutes(alone) == 5 and alone["finish_unknown"] is False


def test_listed_at_is_stamped_once_and_growth_is_counted(
    _state: progress.ProgressState,
) -> None:
    a, b = cp("a", state="running"), cp("b")
    progress.write_record(_state, "s1", post(a), Facts(), NOW - 8 * 3600)
    progress.write_record(_state, "s1", post(a, b), Facts(), NOW - 3600)
    done = cp("a", state="done")
    progress.write_record(_state, "s1", post(done, b), Facts(), NOW - 600)
    kept = progress.read_record(_state, "s1")
    assert kept is not None
    assert [c["listed_at"] for c in kept["checkpoints"]] == [NOW - 8 * 3600, NOW - 3600]
    view = progress.reconcile(kept, Facts(), NOW)
    assert (view["added_6h"], view["done_6h"]) == (1, 1)
    assert rows(view)["b"]["listed_at"] == NOW - 3600
    # Dropped into the archive and listed again, a step is neither new nor done twice.
    progress.write_record(_state, "s1", post(b), Facts(), NOW)
    progress.write_record(_state, "s1", post(done, b), Facts(), NOW)
    again = progress.reconcile(progress.read_record(_state, "s1"), Facts(), NOW)
    assert (again["added_6h"], again["done_6h"]) == (1, 1)


def test_a_record_from_before_listed_at_counts_nothing_as_added(
    _state: progress.ProgressState,
) -> None:
    with _state.locked() as data:
        data["sessions"]["s1"] = record(cp("a"))
    progress.write_record(_state, "s1", post(cp("a")), Facts(), NOW)
    view = progress.reconcile(progress.read_record(_state, "s1"), Facts(), NOW)
    assert view["added_6h"] == 0 and "listed_at" not in rows(view)["a"]


def test_a_running_pr_check_is_stamped_and_ends_at_the_merge(
    _state: progress.ProgressState,
) -> None:
    step = cp("ci", kind="check", owner="pr:acme/web#7", state="running")
    progress.write_record(_state, "s1", post(step), Facts(), NOW - 5400)
    merged = Facts(prs={"acme/web#7": {"state": "merged", "merged_at": NOW - 600}})
    progress.write_record(_state, "s1", post(step), merged, NOW)
    kept = progress.read_record(_state, "s1")
    assert kept is not None
    row = kept["checkpoints"][0]
    assert (row["started_at"], row["ended_at"]) == (NOW - 5400, NOW - 600)


def test_a_finished_child_step_keeps_its_own_start(_state: progress.ProgressState) -> None:
    first, second = cp("a", owner="session:k"), cp("b", owner="session:k")
    kid = _kid("k", ran=500)
    progress.write_record(_state, "s1", post(first), Facts(children={"k": kid}), NOW)
    stored = progress.read_record(_state, "s1")
    assert stored is not None and stored["checkpoints"][0]["started_at"] == NOW
    closed = cp("a", owner="session:k", state="done")
    running = cp("b", owner="session:k", state="running")
    progress.write_record(
        _state, "s1", post(closed, second | {"state": "next"}), Facts(children={"k": kid}), NOW
    )
    progress.write_record(
        _state, "s1", post(closed, running), Facts(children={"k": kid}), NOW + 600
    )
    # With the first round dropped, the second is not dated back to the child's creation.
    progress.write_record(_state, "s1", post(running), Facts(children={"k": kid}), NOW + 900)
    view = progress.reconcile(
        progress.read_record(_state, "s1"), Facts(children={"k": kid}), NOW + 900
    )
    assert rows(view)["b"]["started_at"] == NOW + 600


def test_an_ask_ending_on_a_build_or_fix_is_noted_once(
    _state: progress.ProgressState,
) -> None:
    asks = [{"id": "a1", "title": "First ask"}, {"id": "a2", "title": "Second ask"}]
    short = post(
        cp("b"),
        cp("f", "a2", kind="fix", after=[]),
        cp("c", "a2", kind="check", after=["f"]),
        asks=asks,
    )
    written = progress.write_record(_state, "s1", short, Facts(), NOW)
    assert "b (b)" in written["chain_note"] and "f (f)" not in written["chain_note"]
    assert progress.write_record(_state, "s1", short, Facts(), NOW)["chain_note"] is None
    merge = post(cp("b"), cp("m", kind="wait", owner="pr:acme/web#7"))
    assert progress.write_record(_state, "s2", merge, Facts(), NOW)["chain_note"] is None


def test_drizzle_snapshot_does_not_promise_a_finish_within_the_hour() -> None:
    """The shape of a real chat's record at one evening look (names made generic). Its clock
    read 21 minutes ahead with a step 9 hours into a "35 minute" fix."""

    def running(cid: str, owner: str, kind: str, ran: float) -> dict[str, Any]:
        start = NOW - ran * 60
        return cp(cid, owner=owner, kind=kind, state="running", after=[], started_at=start)

    steps = [
        running("s-ci", "session:ci", "fix", 550),
        running("dx-fix", "session:dx", "fix", 199),
        running("wr-build", "session:wr", "build", 84),
        running("eo-live", "lead", "check", 32),
        cp("s-ship", kind="review", owner="pr:acme/web#1", after=["s-ci"]),
        cp("card-ship", kind="review", after=["s-ship"]),
        cp("fr-ship", kind="wait", owner="pr:acme/web#2", after=[]),
        cp("dx-ship", kind="wait", owner="pr:acme/web#3", after=["dx-fix"]),
    ]
    rec = record(*steps)
    _with_spans(rec, "session:o", "fix", 60, 124, 272)
    _with_spans(rec, "session:o", "build", 39, 66, 117)
    _with_spans(rec, "lead", "check", 20, 37, 121)
    ran_by = (("ci", 550), ("dx", 199), ("wr", 84))
    kids = {k: _kid(k, busy=False, ran=ran, quiet=45) for k, ran in ran_by}
    learned = {"build": 17, "review": 4, "plan": 11, "check": 8}
    view = progress.reconcile(rec, Facts(children=kids, sizes=learned), NOW)
    assert view["machine_finish_at"] is None and view["finish_basis"] == "lower_bound"
    # The three children are idle; the one far past its size counts as overdue only.
    assert view["overdue"] + view["idle"] >= 3 and rows(view)["s-ci"]["idle"] is False
    assert rows(view)["s-ci"]["overdue"] is True
    assert view["finish_unknown"] is True


def test_long_child_spans_are_not_cut_to_the_size_input_cap() -> None:
    step = cp("n", owner="session:k", state="running", after=[])
    rec = _with_spans(record(step), "session:o", "build", 599, 599, 599)
    view = progress.reconcile(rec, Facts(children={"k": _kid("k", ran=9)}), NOW)
    assert rows(view)["n"]["remaining_min"] == 590 and _minutes(view) == 590
    wild = _with_spans(record(), "session:o", "build", 9000, 9000, 9000)
    assert progress.chat_spans(wild)["chat:session/build"] == 72 * 60


def test_a_running_step_after_a_user_wait_is_not_behind_you() -> None:
    steps = [
        cp("w", kind="wait", owner="user", after=[]),
        cp("b", state="running", size_min=20, after=["w"], started_at=NOW - 300),
        cp("r", kind="review", size_min=5, after=["b"]),
    ]
    view = progress.reconcile(record(*steps), Facts(), NOW)
    assert view["behind_you"] == 0 and view["finish_basis"] == "measured"
    assert _minutes(view) == 20


def test_a_child_is_idle_only_after_twenty_quiet_minutes() -> None:
    step = cp("x", owner="session:k", state="running", size_min=60, after=[])
    for quiet, idle in ((19, False), (21, True)):
        facts = Facts(children={"k": _kid("k", busy=False, ran=30, quiet=quiet)})
        assert rows(progress.reconcile(record(step), facts, NOW))["x"]["idle"] is idle


@pytest.mark.parametrize(
    "sign", ["shell", "helper", "wake", "bare", "paused wake", "held wake", None]
)
def test_a_quiet_child_with_work_of_its_own_is_marked_waiting(
    monkeypatch: pytest.MonkeyPatch, sign: str | None
) -> None:
    from omnigent.server.routes._sessions import ae_session_activity as activity
    from omnigent.stores.scheduled_task_store import sqlalchemy_store

    quiet = time.time() - 30 * 60
    row = _family("k", updated_at=quiet)
    grand = _family("g", updated_at=quiet, labels={labels.ORCH: "k"})
    monkeypatch.setattr(
        activity, "session_background_task_count", lambda sid: int(sign == "shell")
    )
    monkeypatch.setattr(
        activity, "session_active_child_count", lambda ids: int(sign == "helper" and "g" in ids)
    )
    state = "paused" if sign == "paused wake" else "active"
    prompt = "Wake session k." if sign and sign.endswith("wake") else "Nightly triage."
    prompt = "Poll k every ten minutes." if sign == "bare" else prompt
    tasks = SimpleNamespace(list=lambda: [SimpleNamespace(prompt=prompt, state=state)])
    monkeypatch.setattr(sqlalchemy_store, "SqlAlchemyScheduledTaskStore", lambda _: tasks)
    store = _lead_store()
    store.storage_location = "sqlite://"  # type: ignore[attr-defined]
    if sign == "held wake":  # a one-time wake-up the server holds (2026-12-15)
        from ae_omni_policies import wakeups

        wakeups.create(
            wakeups.shared_state(),
            session_id="k",
            owner=None,
            at=time.time() + 600,
            note="look again",
            zone="UTC",
        )
    facts = progress.gather_facts(store, "s1", family_rows=lambda: [row, grand])
    waits = ("shell", "helper", "wake", "bare", "held wake")
    assert facts.children["k"].waiting is (sign in waits)


def test_a_size_longer_than_the_p90_is_overdue_only_past_the_size() -> None:
    step = cp("x", owner="session:k", state="running", size_min=200, after=[])
    rec = _with_spans(record(step), "session:o", "build", 80, 120, 130)
    for ran, overdue in ((150, False), (201, True)):
        view = progress.reconcile(rec, Facts(children={"k": _kid("k", ran=ran)}), NOW)
        assert rows(view)["x"]["overdue"] is overdue


def test_unknown_step_names_only_an_unmeasured_step() -> None:
    step = cp("x", owner="session:k", state="running", size_min=10, after=[])
    late = Facts(children={"k": _kid("k", ran=90)})
    view = progress.reconcile(record(step), late, NOW)
    assert (view["unknown_step"], view["unknown_reason"]) == (None, "overdue")
    assert view["finish_unknown"] is True
    quiet = Facts(children={"k": _kid("k", busy=False, ran=5, quiet=30)})
    view = progress.reconcile(record(step), quiet, NOW)
    assert (view["unknown_step"], view["unknown_reason"]) == (None, "idle")
    bare = cp("n", owner="session:k2", after=[])
    view = progress.reconcile(record(step, bare), late, NOW)
    assert (view["unknown_step"], view["unknown_reason"]) == ("n", "unmeasured")
    wait = cp("w", kind="wait", owner="user", after=[])
    behind = cp("r", kind="review", size_min=5, after=["w"])
    view = progress.reconcile(record(wait, behind), Facts(), NOW)
    assert view["unknown_reason"] == "behind_you"
    done = progress.reconcile(record(cp("r", kind="review", size_min=5)), Facts(), NOW)
    assert done["unknown_reason"] is None


def test_a_step_both_overdue_and_idle_counts_as_overdue_only() -> None:
    step = cp("x", owner="session:k", state="running", size_min=10, after=[])
    facts = Facts(children={"k": _kid("k", busy=False, ran=90, quiet=30)})
    view = progress.reconcile(record(step), facts, NOW)
    got = rows(view)["x"]
    assert (got["overdue"], got["idle"]) == (True, False)
    assert (view["overdue"], view["idle"]) == (1, 0)


def test_a_reused_childs_first_step_starts_when_it_was_listed(
    _state: progress.ProgressState,
) -> None:
    kid = _kid("k", ran=24 * 60)
    step = post(cp("a", owner="session:k", state="running"))
    progress.write_record(_state, "s1", step, Facts(children={"k": kid}), NOW)
    stored = progress.read_record(_state, "s1")
    assert stored is not None and stored["checkpoints"][0]["started_at"] == NOW
    listed = cp("a", owner="session:k", state="running", listed_at=NOW - 60)
    view = progress.reconcile(record(listed), Facts(children={"k": kid}), NOW)
    assert rows(view)["a"]["started_at"] == NOW - 60


def test_span_sizes_are_worked_out_outside_the_lock(
    _state: progress.ProgressState, monkeypatch: pytest.MonkeyPatch
) -> None:
    held: list[bool] = []
    inside = [False]
    locked, spans = _state.locked, progress._span_sizes

    @contextlib.contextmanager
    def watched(*args: Any) -> Any:
        with locked(*args) as data:
            inside[0] = True
            try:
                yield data
            finally:
                inside[0] = False

    def seen(records: Any) -> dict[str, int]:
        held.append(inside[0])
        return spans(records)

    monkeypatch.setattr(_state, "locked", watched)
    monkeypatch.setattr(progress, "_span_sizes", seen)
    progress.learned_sizes(_state, NOW, "me")
    assert held == [False]


def test_a_gap_is_found_by_the_after_graph_and_a_later_one_is_still_noted(
    _state: progress.ProgressState,
) -> None:
    check = cp("c", kind="check", after=["b"])
    loose = cp("f", kind="fix", after=[])
    # Listed in an order where the last row is the check, with the fix leading nowhere.
    first = post(cp("b"), loose, check)
    note = progress.write_record(_state, "s1", first, Facts(), NOW)["chain_note"]
    assert "f (f)" in note and "b (b)" not in note
    later = post(cp("b"), loose, check, cp("g", after=["c"]))
    note = progress.write_record(_state, "s1", later, Facts(), NOW)["chain_note"]
    assert "g (g)" in note and "f (f)" not in note


def test_a_step_listed_after_its_child_finished_has_no_start(
    _state: progress.ProgressState,
) -> None:
    kid = Child("k", "Builder", labels.REVIEW, False, False, NOW - 86400, NOW - 3600)
    step = post(cp("a", owner="session:k", state="done"))
    progress.write_record(_state, "s1", step, Facts(children={"k": kid}), NOW)
    stored = progress.read_record(_state, "s1")
    assert stored is not None
    got = stored["checkpoints"][0]
    assert (got["started_at"], got["ended_at"]) == (None, NOW - 3600)


def test_a_stored_chain_noted_that_is_no_list_counts_as_none(
    _state: progress.ProgressState,
) -> None:
    body = post(cp("b"), cp("c", kind="check", after=["b"]), cp("g", after=["c"]))
    progress.write_record(_state, "s1", body, Facts(), NOW)
    with _state.locked() as data:
        data["sessions"]["s1"]["asks"][0]["chain_noted"] = True
    note = progress.write_record(_state, "s1", body, Facts(), NOW)["chain_note"]
    assert note is not None and "g (g)" in note
    assert progress.write_record(_state, "s1", body, Facts(), NOW)["chain_note"] is None


def _merge_view(
    _state: progress.ProgressState, merges: frozenset[str] | None, **extra: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The record and view of one machine build, then a merge wait on ``o/r#5``."""
    facts = Facts(questions=progress.Questions(merges=merges), **extra)
    body = post(
        cp("build", kind="build", owner="lead", state="done"),
        cp("merge", kind="wait", owner="pr:o/r#5", state="next", after=["build"]),
        cp("after", kind="check", owner="lead", state="next", after=["merge"]),
    )
    stored = progress.write_record(_state, "s1", body, facts, NOW)
    return stored, progress.reconcile(stored, facts, NOW)


def _merge_row(view: dict[str, Any]) -> dict[str, Any]:
    return next(c for a in view["asks"] for c in a["checkpoints"] if c["id"] == "merge")


@pytest.mark.parametrize(
    ("merges", "on_you"), [(frozenset(), 0), (frozenset({"o/r#5"}), 1), (None, 1)]
)
def test_a_merge_wait_is_on_the_owner_only_where_the_owner_has_a_merge_button(
    _state: progress.ProgressState, merges: frozenset[str] | None, on_you: int
) -> None:
    _, view = _merge_view(_state, merges)
    assert view["counts"]["on_you"] == on_you and view["counts"]["on_you_now"] == on_you
    assert bool(_merge_row(view).get("unasked")) is (on_you == 0)
    assert view["on_you_after"] == on_you
    assert (_merge_row(view)["waiting_since"] is None) is (on_you == 0)
    assert view["asks"][0]["waits_on_you"] is bool(on_you)


def test_a_quiet_merge_wait_keeps_its_state_and_the_finish_basis(
    _state: progress.ProgressState,
) -> None:
    _, loud = _merge_view(_state, None)
    stored, quiet = _merge_view(_state, frozenset())
    assert _merge_row(quiet)["state"] == _merge_row(loud)["state"]
    assert quiet["finish_basis"] == loud["finish_basis"]
    assert quiet["counts"]["waiting"] == 2 and quiet["counts"]["left"] == 2
    assert stored["ask_for"] == []  # a merge step is never named for a card


def test_a_merge_wait_marked_needs_you_stays_needs_you_when_quiet(
    _state: progress.ProgressState,
) -> None:
    facts = Facts(questions=progress.Questions(merges=frozenset()))
    body = post(cp("merge", kind="wait", owner="pr:o/r#5", state="needs_you", after=[]))
    stored = progress.write_record(_state, "s1", body, facts, NOW)
    view = progress.reconcile(stored, facts, NOW)
    assert view["counts"]["on_you"] == 0 and stored["ask_for"] == []


@pytest.mark.parametrize("state", ["needs_you", "running"])
def test_a_quiet_merge_wait_keeps_the_state_it_was_written_with(
    _state: progress.ProgressState, state: str
) -> None:
    facts = Facts(questions=progress.Questions(merges=frozenset()))
    body = post(cp("merge", kind="wait", owner="pr:o/r#5", state=state, after=[]))
    stored = progress.write_record(_state, "s1", body, facts, NOW)
    row = _merge_row(progress.reconcile(stored, facts, NOW))
    assert row["unasked"] is True and row["state"] == state


def test_a_merge_wait_with_an_open_card_is_not_quiet(_state: progress.ProgressState) -> None:
    facts = Facts(questions=progress.Questions(cards={"card1": NOW}, merges=frozenset()))
    body = post(
        cp("merge", kind="wait", owner="pr:o/r#5", state="needs_you", after=[], card_id="card1")
    )
    stored = progress.write_record(_state, "s1", body, facts, NOW)
    view = progress.reconcile(stored, facts, NOW)
    assert view["counts"]["on_you"] == 1 and not _merge_row(view).get("unasked")


def test_a_malformed_merge_owner_stays_counted() -> None:
    facts = Facts(questions=progress.Questions(merges=frozenset()))
    stored = record(cp("merge", kind="wait", owner="pr:o/r#05", state="next", after=[]))
    view = progress.reconcile(stored, facts, NOW)
    assert view["counts"]["on_you"] == 1 and not _merge_row(view).get("unasked")


def test_waits_on_user_and_finish_follow_a_quiet_merge_wait(
    _state: progress.ProgressState,
) -> None:
    _, loud = _merge_view(_state, None)
    _, quiet = _merge_view(_state, frozenset())
    assert loud["waits_on_user"] is True and quiet["waits_on_user"] is False
    # finish_at is the scheduler's own and does not move for a quiet merge wait.
    assert quiet["finish_at"] == loud["finish_at"]


def test_a_merge_from_before_the_server_start_still_ticks_its_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No card is held after a start, so the merge watcher's record answers for it. Its time
    counts only when it saw the merge: a record made anew for an old one is stamped late."""
    from ae_omni_policies import merge_watch

    prs.reset_cache()
    seen = merge_watch.Watched(
        repo="acme/web", number=7, url="u", state="merged", title="T", settled_at=NOW - 60
    )
    monkeypatch.setattr(merge_watch, "current", SimpleNamespace(records={"acme/web#7": seen}))

    async def _scan() -> dict[str, Any]:
        return {"by_url": {"https://github.com/acme/web/pull/7": [{"id": "s1"}]}}

    asyncio.run(prs._scan.get("member", _scan))
    assert progress.cached_pr_states({"other"}) == {}
    facts = Facts(prs=progress.cached_pr_states({"s1"}))
    step = record(cp("m", owner="pr:acme/web#7", ended_at=NOW - 9000))
    got = rows(progress.reconcile(step, facts, NOW))
    assert (got["m"]["state"], got["m"]["ended_at"]) == ("done", NOW - 9000)
    seen.note = "Merge watcher: PR #7 (T) merged"
    facts = Facts(prs=progress.cached_pr_states({"s1"}))
    got = rows(progress.reconcile(step, facts, NOW))
    assert (got["m"]["state"], got["m"]["ended_at"]) == ("done", NOW - 60)
