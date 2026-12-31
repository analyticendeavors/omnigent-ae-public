"""Reminder tools: create_task, list_lists and cancel_task against respx.

The worker's ``create_task`` is the reference (``task-store-worker/src/index.ts``).
Cancel is this fork's own: a drop through PATCH, because the task app refuses DELETE
from a machine credential.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import respx

from ae_omni_policies import notes
from ae_omni_policies.taskstore import (
    ORIGIN_SURFACE,
    ReminderFields,
    Settings,
    TaskStoreClient,
    UpdateFields,
)

BASE = "https://tasks.test"
SETTINGS = Settings(
    app_url=BASE, client_id="test-client-id.access", client_secret="s3", tz="America/Los_Angeles"
)
AE_WORK = {"id": "B1", "name": "AE Work", "kind": "list", "surface": "tasks"}
HIDDEN = {"id": "B2", "name": "AE Work", "kind": "list", "surface": "tasks", "hidden": 1}
OTHER = {"id": "B3", "name": "Home", "kind": "list", "surface": "tasks"}
NOW = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)


def _task(**over: Any) -> dict[str, Any]:
    return {
        "id": "T1",
        "title": "Check scan",
        "kind": "task",
        "status": "open",
        "origin_surface": ORIGIN_SURFACE,
        **over,
    }


# ── the home clock ──────────────────────────────────────────────────────


def test_home_clock_instant_winter_and_summer() -> None:
    assert notes.home_clock_instant("2026-11-09", "10:00", "America/Los_Angeles") == (
        "2026-11-09T18:00:00Z"
    )
    assert notes.home_clock_instant("2026-07-01", "10:00", "America/Los_Angeles") == (
        "2026-07-01T17:00:00Z"
    )


def test_home_clock_instant_matches_the_worker_on_both_dst_edges() -> None:
    # Autumn fold: 01:30 happens twice on 2026-11-01; the first (PDT, -7) wins.
    assert notes.home_clock_instant("2026-11-01", "01:30", "America/Los_Angeles") == (
        "2026-11-01T08:30:00Z"
    )
    # Spring gap: 02:30 does not exist on 2026-03-08; it lands an hour later, 03:30 PDT.
    assert notes.home_clock_instant("2026-03-08", "02:30", "America/Los_Angeles") == (
        "2026-03-08T10:30:00Z"
    )


def test_task_helpers() -> None:
    assert notes.normalize_task_tags([" AE ", "ae", "", "Power BI"]) == ["ae", "power bi"]
    assert notes.task_estimate("45") == "45"
    assert notes.task_estimate("about an hour") == "60plus"
    assert notes.task_estimate("5 minutes") == "15"
    assert notes.task_estimate(" ") is None
    assert notes.task_estimate("whenever") is None
    assert notes.build_task_notes("Read the log.", ["Open it", "  "]) == (
        "- [ ] Open it\n\nRead the log."
    )
    assert notes.build_task_notes(None, None) == ""
    assert notes.TIME_ONLY.match("23:59") and not notes.TIME_ONLY.match("24:00")


# ── create_task ─────────────────────────────────────────────────────────


async def test_timed_reminder_sets_due_and_alarm_to_the_same_instant() -> None:
    fields = ReminderFields(
        title="Check scan",
        list_name="ae work",
        due_date="2026-11-09",
        due_time="10:00",
        notes="Read the turns line.",
        tags=["AE"],
        quadrant="feature",
        est="minutes",
    )
    with respx.mock(base_url=BASE) as mock:
        mock.get("/api/buckets").respond(200, json={"buckets": [HIDDEN, AE_WORK, OTHER]})
        post = mock.post("/api/tasks").respond(201, json=_task(quadrant="q3", tags=["ae"]))
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.create_reminder(fields, now=NOW)
    body = json.loads(post.calls[0].request.content)
    assert body["due_at"] == body["reminder_at"] == "2026-11-09T18:00:00Z"
    assert body["due_is_all_day"] == 0
    assert body["floating"] == 1
    assert body["bucket_id"] == "B1"
    assert body["origin_surface"] == ORIGIN_SURFACE
    assert body["tags"] == ["ae"]
    assert body["estimate"] == "15"
    assert (body["urgent"], body["important"]) == (
        notes.QUADRANT_AXES["feature"]["urgent"],
        notes.QUADRANT_AXES["feature"]["important"],
    )
    assert out["outcome"] == "created"
    assert out["reminder"] == "pushed at 2026-11-09 10:00 (America/Los_Angeles)"
    assert out["url"].startswith(f"{BASE}/#/all?list=B1")
    assert out["warnings"] == []


async def test_date_only_is_all_day_with_no_alarm() -> None:
    with respx.mock(base_url=BASE) as mock:
        post = mock.post("/api/tasks").respond(201, json=_task())
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.create_reminder(
                ReminderFields(
                    quadrant="neither", est="15", title="Check scan", due_date="2026-11-09"
                ),
                now=NOW,
            )
    body = json.loads(post.calls[0].request.content)
    assert body["due_at"] == "2026-11-09T00:00:00Z"
    assert body["due_is_all_day"] == 1
    assert body["reminder_at"] is None
    assert body["bucket_id"] is None
    assert body["estimate"] == "15" and (body["urgent"], body["important"]) == (0, 0)
    assert out["reminder"] == "none: no time was given"


async def test_bad_input_is_refused_before_any_request() -> None:
    cases = [
        (ReminderFields(title="  "), "A title is required."),
        (ReminderFields(title="x", due_time="10:00"), "due_time needs a due_date."),
        (ReminderFields(title="x", due_date="2026-02-30"), "is not a real YYYY-MM-DD date."),
        (
            ReminderFields(title="x", due_date="2026-11-09", due_time="25:00"),
            "is not HH:MM on a 24-hour clock.",
        ),
        (ReminderFields(title="x", quadrant="urgent"), "is not one of"),
    ]
    with respx.mock(base_url=BASE) as mock:
        async with TaskStoreClient(SETTINGS) as client:
            for fields, reason in cases:
                out = await client.create_reminder(fields, now=NOW)
                assert out["outcome"] == "not_created", fields
                assert reason in out["reason"], (fields, out["reason"])
        assert mock.calls.call_count == 0


async def test_unknown_or_ambiguous_list_comes_back_with_the_real_names() -> None:
    dupe = {**OTHER, "id": "B4", "name": "AE WORK"}
    with respx.mock(base_url=BASE, assert_all_called=False) as mock:
        mock.get("/api/buckets").respond(200, json={"buckets": [AE_WORK, dupe, OTHER, HIDDEN]})
        post = mock.post("/api/tasks").respond(201, json=_task())
        async with TaskStoreClient(SETTINGS) as client:
            missing = await client.create_reminder(
                ReminderFields(quadrant="neither", est="15", title="x", list_name="Nope"), now=NOW
            )
            twice = await client.create_reminder(
                ReminderFields(quadrant="neither", est="15", title="x", list_name="AE Work"),
                now=NOW,
            )
    assert missing["outcome"] == "not_created"
    assert missing["lists"] == ["AE Work", "AE WORK", "Home"]
    assert "No list is called" in missing["reason"]
    assert "More than one list" in twice["reason"]
    assert post.call_count == 0


async def test_a_time_already_past_warns_but_still_files() -> None:
    with respx.mock(base_url=BASE) as mock:
        mock.post("/api/tasks").respond(201, json=_task())
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.create_reminder(
                ReminderFields(
                    quadrant="neither",
                    est="15",
                    title="x",
                    due_date="2026-11-03",
                    due_time="01:00",
                ),
                now=NOW,
            )
    assert out["outcome"] == "created"
    assert out["warnings"] and "already passed" in out["warnings"][0]


async def test_a_timed_out_create_is_reread_and_never_resent() -> None:
    landed = _task(due_at="2026-11-09T18:00:00Z", id="T-LANDED")
    with respx.mock(base_url=BASE) as mock:
        post = mock.post("/api/tasks").mock(side_effect=httpx.ReadTimeout("slow"))
        mock.get("/api/tasks", params={"status": "open"}).respond(
            200, json={"tasks": [_task(id="T-OLD", due_at=None), landed]}
        )
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.create_reminder(
                ReminderFields(
                    quadrant="neither",
                    est="15",
                    title="Check scan",
                    due_date="2026-11-09",
                    due_time="10:00",
                ),
                now=NOW,
            )
    assert post.call_count == 1
    assert out["outcome"] == "created"
    assert out["task_id"] == "T-LANDED"
    assert "not sent twice" in out["warnings"][0]


async def test_a_5xx_create_that_landed_is_found_and_not_resent() -> None:
    landed = _task(due_at="2026-11-09T18:00:00Z", id="T-LANDED", created_at="2099-01-01T00:00:00Z")
    with respx.mock(base_url=BASE) as mock:
        post = mock.post("/api/tasks").respond(504, json={"error": "gateway timeout"})
        mock.get("/api/tasks", params={"status": "open"}).respond(200, json={"tasks": [landed]})
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.create_reminder(
                ReminderFields(
                    quadrant="neither",
                    est="15",
                    title="Check scan",
                    due_date="2026-11-09",
                    due_time="10:00",
                ),
                now=NOW,
            )
    assert post.call_count == 1
    assert out["outcome"] == "created"
    assert out["task_id"] == "T-LANDED"


async def test_a_5xx_create_that_did_not_land_is_reported_not_resent() -> None:
    with respx.mock(base_url=BASE) as mock:
        post = mock.post("/api/tasks").respond(502, json={"error": "bad gateway"})
        mock.get("/api/tasks", params={"status": "open"}).respond(200, json={"tasks": []})
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.create_reminder(
                ReminderFields(quadrant="neither", est="15", title="Check scan"), now=NOW
            )
    assert post.call_count == 1
    assert out["outcome"] == "not_created"
    assert "add by hand" in out["instruction"]


async def test_the_reread_ignores_an_older_or_other_list_look_alike() -> None:
    older = _task(id="T-OLD", created_at="2026-01-01T00:00:00Z")
    elsewhere = _task(id="T-HOME", bucket_id="B3", created_at="2099-01-01T00:00:00Z")
    with respx.mock(base_url=BASE, assert_all_called=False) as mock:
        mock.get("/api/buckets").respond(200, json={"buckets": [AE_WORK, OTHER]})
        post = mock.post("/api/tasks").mock(side_effect=httpx.ReadTimeout("slow"))
        mock.get("/api/tasks", params={"status": "open"}).respond(
            200, json={"tasks": [older, elsewhere]}
        )
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.create_reminder(
                ReminderFields(
                    quadrant="neither", est="15", title="Check scan", list_name="AE Work"
                ),
                now=NOW,
            )
    assert post.call_count == 1
    assert out["outcome"] == "not_created"


async def test_a_failed_create_tells_the_agent_to_hand_it_to_the_user() -> None:
    with respx.mock(base_url=BASE) as mock:
        mock.post("/api/tasks").respond(400, json={"error": "bad due_at"})
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.create_reminder(
                ReminderFields(quadrant="neither", est="15", title="x"), now=NOW
            )
    assert out["outcome"] == "not_created"
    assert "add by hand" in out["instruction"]


# ── list_lists ──────────────────────────────────────────────────────────


async def test_list_lists_leaves_hidden_ones_out_and_reports_a_failure() -> None:
    with respx.mock(base_url=BASE) as mock:
        route = mock.get("/api/buckets")
        route.respond(200, json={"buckets": [AE_WORK, HIDDEN, OTHER]})
        async with TaskStoreClient(SETTINGS) as client:
            ok = await client.list_lists()
        route.respond(403, json={"error": "nope"})
        async with TaskStoreClient(SETTINGS) as client:
            bad = await client.list_lists()
    assert ok["count"] == 2
    assert [row["name"] for row in ok["lists"]] == ["AE Work", "Home"]
    assert bad["error"].startswith("Could not read the lists:")


# ── cancel ──────────────────────────────────────────────────────────────


async def test_cancel_drops_an_open_task_this_server_made() -> None:
    with respx.mock(base_url=BASE, assert_all_called=False) as mock:
        mock.get("/api/tasks/T1").respond(200, json=_task())
        patch = mock.patch("/api/tasks/T1").respond(200, json=_task(status="dropped"))
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.cancel("T1")
        delete = mock.delete("/api/tasks/T1")
    assert json.loads(patch.calls[0].request.content) == {"status": "dropped"}
    assert out["outcome"] == "cancelled"
    assert out["status"] == "dropped"
    assert delete.call_count == 0


async def test_cancel_refuses_what_it_did_not_make_or_is_not_open() -> None:
    cases = [
        _task(origin_surface="todo"),
        _task(origin_surface="claude"),
        _task(status="active"),
        _task(status="done"),
        _task(status="dropped"),
        _task(kind="note"),
        _task(tags=["parked", "ae"]),
        _task(origin_surface=None),
    ]
    for task in cases:
        with respx.mock(base_url=BASE, assert_all_called=False) as mock:
            mock.get("/api/tasks/T1").respond(200, json=task)
            patch = mock.patch("/api/tasks/T1").respond(200, json=task)
            async with TaskStoreClient(SETTINGS) as client:
                out = await client.cancel("T1")
            assert out["outcome"] == "not_cancelled", task
            assert patch.call_count == 0, task


async def test_cancel_reports_a_missing_task_and_a_failed_patch() -> None:
    with respx.mock(base_url=BASE) as mock:
        mock.get("/api/tasks/T-GONE").respond(404, json={"error": "no task T-GONE"})
        mock.get("/api/tasks/T1").respond(200, json=_task())
        mock.patch("/api/tasks/T1").respond(409, json={"error": "stale"})
        async with TaskStoreClient(SETTINGS) as client:
            gone = await client.cancel("T-GONE")
            stale = await client.cancel("T1")
    assert gone == {
        "outcome": "not_cancelled",
        "task_id": "T-GONE",
        "reason": "404 no task T-GONE",
    }
    assert stale["outcome"] == "not_cancelled"
    assert "stale" in stale["reason"]


async def test_quadrant_and_est_are_required_and_est_must_map() -> None:
    cases = [
        (ReminderFields(title="x", est="15"), "quadrant is required: one of hotfix, "),
        (ReminderFields(title="x", quadrant="admin"), "est is required: "),
        (
            ReminderFields(title="x", quadrant="admin", est="whenever"),
            'est "whenever" maps to no estimate. Use 15, 30, 45 or 60plus',
        ),
    ]
    with respx.mock(base_url=BASE) as mock:
        async with TaskStoreClient(SETTINGS) as client:
            for fields, reason in cases:
                out = await client.create_reminder(fields, now=NOW)
                assert out["outcome"] == "not_created", fields
                assert reason in out["reason"], (fields, out["reason"])
        assert mock.calls.call_count == 0


async def test_neither_maps_to_urgent_0_important_0() -> None:
    assert notes.TASK_QUADRANT_AXES["neither"] == {"urgent": 0, "important": 0}
    assert "neither" not in notes.QUADRANT_AXES  # park_fork keeps three values
    for quadrant, axes in [("hotfix", (1, 1)), ("feature", (0, 1)), ("admin", (1, 0))]:
        assert (
            notes.TASK_QUADRANT_AXES[quadrant]["urgent"],
            notes.TASK_QUADRANT_AXES[quadrant]["important"],
        ) == axes
    with respx.mock(base_url=BASE) as mock:
        post = mock.post("/api/tasks").respond(201, json=_task())
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.create_reminder(
                ReminderFields(title="x", quadrant="neither", est="about an hour"), now=NOW
            )
    body = json.loads(post.calls[0].request.content)
    assert (body["urgent"], body["important"]) == (0, 0)
    assert body["estimate"] == "60plus"
    assert out["outcome"] == "created"


# ── update and complete (2026-12-02) ───────────────────────────────────

VOCAB = {"tags": [{"name": "ae"}, {"name": "power bi"}, {"name": "home"}], "counts": {}}


def _timed(**over: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "notes": "First line.",
        "tags": ["home"],
        "quadrant": "q4",
        "estimate": "15",
        "bucket_id": "B3",
        "due_at": "2026-11-09T18:00:00Z",
        "due_is_all_day": 0,
        "reminder_at": "2026-11-09T18:00:00Z",
    }
    return _task(**{**fields, **over})


async def test_update_patches_only_what_was_asked_and_reports_before_and_after() -> None:
    before = _timed()
    after = _timed(
        title="Check the scan",
        notes="First line.\n\nSecond.",
        tags=["ae"],
        quadrant="q1",
        estimate="60plus",
        bucket_id="B1",
        due_at="2026-11-10T17:30:00Z",
        reminder_at="2026-11-10T17:30:00Z",
    )
    with respx.mock(base_url=BASE) as mock:
        mock.get("/api/tasks/T1").mock(
            side_effect=[httpx.Response(200, json=before), httpx.Response(200, json=after)]
        )
        mock.get("/api/tags").respond(200, json=VOCAB)
        mock.get("/api/buckets").respond(200, json={"buckets": [AE_WORK, OTHER]})
        patch = mock.patch("/api/tasks/T1").respond(200, json=after)
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.update(
                "T1",
                UpdateFields(
                    title="Check the scan",
                    append_notes="Second.",
                    due_date="2026-11-10",
                    due_time="09:30",
                    add_tags=["AE"],
                    remove_tags=["home"],
                    quadrant="hotfix",
                    est="about an hour",
                    list_name="ae work",
                ),
                now=NOW,
            )
    assert json.loads(patch.calls[0].request.content) == {
        "title": "Check the scan",
        "urgent": 1,
        "important": 1,
        "estimate": "60plus",
        "notes": "First line.\n\nSecond.",
        "tags": ["ae"],
        "bucket_id": "B1",
        "due_at": "2026-11-10T17:30:00Z",
        "due_is_all_day": 0,
        "reminder_at": "2026-11-10T17:30:00Z",
    }
    assert out["outcome"] == "updated"
    assert (out["title_before"], out["title_after"]) == ("Check scan", "Check the scan")
    assert out["changes"]["due"] == {
        "before": "2026-11-09 10:00 (America/Los_Angeles)",
        "after": "2026-11-10 09:30 (America/Los_Angeles)",
    }
    assert out["changes"]["quadrant"] == {"before": "neither", "after": "hotfix"}
    assert out["changes"]["list"] == {"before": "Home", "after": "AE Work"}
    assert out["changes"]["tags"] == {"before": ["home"], "after": ["ae"]}
    assert set(out["changes"]) == {
        "title",
        "notes",
        "due",
        "reminder",
        "tags",
        "quadrant",
        "estimate",
        "list",
    }
    assert out["url"].startswith(f"{BASE}/#/all?list=B1&q=")
    assert out["warnings"] == []


async def test_update_refuses_bad_input_before_any_request() -> None:
    cases = [
        (UpdateFields(), "Nothing to change"),
        (UpdateFields(add_tags=[]), "Nothing to change"),
        (UpdateFields(notes="a", append_notes="b"), "not both"),
        (UpdateFields(title=" \n "), "title cannot be empty"),
        (UpdateFields(due_time="10:00"), "due_time needs a due_date"),
        (UpdateFields(due_date="none", due_time="10:00"), 'cannot go with due_date "none"'),
        (UpdateFields(due_date="2026-02-30"), "is not a real YYYY-MM-DD date"),
        (UpdateFields(due_date="2026-11-10", due_time="25:00"), "is not HH:MM"),
        (UpdateFields(quadrant="urgent"), 'quadrant "urgent" is not one of'),
        (UpdateFields(est="whenever"), 'est "whenever" maps to no estimate'),
        (UpdateFields(add_tags=["AE"], remove_tags=["ae"]), "both added and removed: ae"),
        (UpdateFields(list_name="  "), "list cannot be empty"),
    ]
    with respx.mock(base_url=BASE) as mock:
        async with TaskStoreClient(SETTINGS) as client:
            for change, reason in cases:
                out = await client.update("T1", change, now=NOW)
                assert out["outcome"] == "not_updated", change
                assert reason in out["reason"], (change, out["reason"])
        assert mock.calls.call_count == 0


async def test_update_writes_nothing_for_a_missing_task_an_unknown_tag_or_list() -> None:
    with respx.mock(base_url=BASE, assert_all_called=False) as mock:
        mock.get("/api/tasks/T-GONE").respond(404, json={"error": "no task T-GONE"})
        mock.get("/api/tasks/T1").respond(200, json=_timed())
        mock.get("/api/tags").respond(200, json=VOCAB)
        mock.get("/api/buckets").respond(200, json={"buckets": [AE_WORK, HIDDEN, OTHER]})
        patch = mock.patch(url__regex=r"/api/tasks/.*").respond(200, json=_timed())
        async with TaskStoreClient(SETTINGS) as client:
            gone = await client.update("T-GONE", UpdateFields(title="x"))
            tag = await client.update("T1", UpdateFields(add_tags=["ae", "Urgentish"]))
            listed = await client.update("T1", UpdateFields(list_name="Nowhere"))
    assert gone == {"outcome": "not_updated", "task_id": "T-GONE", "reason": "404 no task T-GONE"}
    assert tag["reason"].startswith("Not in the tag vocabulary: urgentish.")
    assert tag["tags"] == ["ae", "home", "power bi"]
    assert listed["reason"] == 'No list is called "Nowhere".'
    assert listed["lists"] == ["AE Work", "Home"]
    assert patch.call_count == 0


async def test_update_clears_a_date_and_warns_when_a_date_alone_drops_the_alarm() -> None:
    cleared = _timed(due_at=None, due_is_all_day=0, reminder_at=None)
    all_day = _timed(due_at="2026-11-12T00:00:00Z", due_is_all_day=1, reminder_at=None)
    with respx.mock(base_url=BASE) as mock:
        mock.get("/api/tasks/T1").mock(
            side_effect=[
                httpx.Response(200, json=_timed()),
                httpx.Response(200, json=cleared),
                httpx.Response(200, json=_timed()),
                httpx.Response(200, json=all_day),
            ]
        )
        patch = mock.patch("/api/tasks/T1").respond(200, json=cleared)
        async with TaskStoreClient(SETTINGS) as client:
            none = await client.update("T1", UpdateFields(due_date="none"))
            day = await client.update("T1", UpdateFields(due_date="2026-11-12"))
    assert json.loads(patch.calls[0].request.content) == {
        "due_at": None,
        "due_is_all_day": 0,
        "reminder_at": None,
    }
    assert none["changes"]["due"] == {
        "before": "2026-11-09 10:00 (America/Los_Angeles)",
        "after": None,
    }
    assert json.loads(patch.calls[1].request.content) == {
        "due_at": "2026-11-12T00:00:00Z",
        "due_is_all_day": 1,
        "reminder_at": None,
    }
    assert day["changes"]["due"]["after"] == "2026-11-12, all day"
    assert day["changes"]["reminder"]["after"] is None
    assert any("alarm was cleared" in warning for warning in day["warnings"])


async def test_update_that_changes_nothing_says_so() -> None:
    with respx.mock(base_url=BASE) as mock:
        mock.get("/api/tasks/T1").respond(200, json=_timed())
        mock.patch("/api/tasks/T1").respond(200, json=_timed())
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.update("T1", UpdateFields(est="15"))
    assert out["outcome"] == "updated"
    assert out["changes"] == {}
    assert out["warnings"] == ["Nothing changed: the task already had these values."]


async def test_complete_appends_the_note_and_reads_the_status_back() -> None:
    done = _timed(status="done", notes="First line.\n\nShipped in PR 7.")
    with respx.mock(base_url=BASE) as mock:
        mock.get("/api/tasks/T1").mock(
            side_effect=[httpx.Response(200, json=_timed()), httpx.Response(200, json=done)]
        )
        patch = mock.patch("/api/tasks/T1").respond(200, json=done)
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.complete("T1", "done", "Shipped in PR 7.")
    assert json.loads(patch.calls[0].request.content) == {
        "notes": "First line.\n\nShipped in PR 7.",
        "status": "done",
    }
    assert out["outcome"] == "completed"
    assert (out["status_before"], out["status_after"]) == ("open", "done")
    assert out["title"] == "Check scan"
    assert out["url"].startswith(f"{BASE}/#/all?list=B3&q=")
    assert out["warnings"] == []


async def test_complete_says_when_a_repeating_task_rolled_instead_of_closing() -> None:
    repeating = _timed(recurrence={"freq": "daily"})
    with respx.mock(base_url=BASE) as mock:
        mock.get("/api/tasks/T1").respond(200, json=repeating)
        mock.patch("/api/tasks/T1").respond(200, json=repeating)
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.complete("T1")
    assert out["outcome"] == "rolled_forward"
    assert out["status_after"] == "open"
    assert "repeating task moves to its next date" in out["warnings"][0]


async def test_complete_links_to_a_search_that_shows_done_tasks() -> None:
    done = _timed(status="done")
    with respx.mock(base_url=BASE) as mock:
        mock.get("/api/tasks/T1").respond(200, json=done)
        mock.patch("/api/tasks/T1").respond(200, json=done)
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.complete("T1")
    assert out["url"] == f"{BASE}/#/all?list=B3&q=Check+scan&qd=1"


# ── blank inputs (review fixes 8 and 9) ────────────────────────────────


async def test_update_refuses_a_blank_note_and_writes_nothing() -> None:
    with respx.mock(base_url=BASE, assert_all_called=False) as mock:
        get = mock.get("/api/tasks/T1").respond(200, json=_timed())
        patch = mock.patch("/api/tasks/T1").respond(200, json=_timed())
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.update("T1", UpdateFields(notes="  \n "))
    assert out["outcome"] == "not_updated"
    assert "notes cannot be blank" in out["reason"]
    assert get.call_count == 0 and patch.call_count == 0


async def test_update_with_only_blank_values_is_unchanged_and_never_writes() -> None:
    blanks = [
        UpdateFields(append_notes=""),
        UpdateFields(due_date=" "),
        UpdateFields(due_time=""),
        UpdateFields(add_tags=[""]),
        UpdateFields(remove_tags=["  "]),
        UpdateFields(append_notes=" ", due_date="", add_tags=[" "]),
    ]
    with respx.mock(base_url=BASE, assert_all_called=False) as mock:
        patch = mock.patch("/api/tasks/T1").respond(200, json=_timed())
        mock.get("/api/tasks/T1").respond(200, json=_timed())
        async with TaskStoreClient(SETTINGS) as client:
            outs = [await client.update("T1", change) for change in blanks]
    assert [out["outcome"] for out in outs] == ["unchanged"] * len(blanks)
    assert patch.call_count == 0


async def test_update_still_refuses_when_nothing_at_all_was_given() -> None:
    async with TaskStoreClient(SETTINGS) as client:
        out = await client.update("T1", UpdateFields())
    assert out["outcome"] == "not_updated"
    assert "Nothing to change" in out["reason"]


def test_given_ignores_blank_values_but_counts_real_ones() -> None:
    assert not UpdateFields(append_notes="", due_date=" ", due_time="", add_tags=[""]).given()
    assert UpdateFields(add_tags=["", "ae"]).given()
    assert UpdateFields(title=" ").given()  # a blank title has its own refusal


# ── a failed write is never resent (review fix 13) ─────────────────────


async def test_update_does_not_resend_after_a_5xx_and_reconciles_a_landed_write() -> None:
    after = _timed(title="Check the scan")
    with respx.mock(base_url=BASE) as mock:
        mock.get("/api/tasks/T1").mock(
            side_effect=[
                httpx.Response(200, json=_timed()),
                httpx.Response(200, json=after),
                httpx.Response(200, json=after),
            ]
        )
        patch = mock.patch("/api/tasks/T1").respond(502, text="bad gateway")
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.update("T1", UpdateFields(title="Check the scan"))
    assert patch.call_count == 1
    assert out["outcome"] == "updated"
    assert out["title_after"] == "Check the scan"


async def test_update_says_unknown_when_the_reread_does_not_match() -> None:
    with respx.mock(base_url=BASE) as mock:
        mock.get("/api/tasks/T1").respond(200, json=_timed())
        patch = mock.patch("/api/tasks/T1").mock(side_effect=httpx.ReadTimeout("slow"))
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.update("T1", UpdateFields(title="Check the scan"))
    assert patch.call_count == 1
    assert out["outcome"] == "unknown"
    assert out["reason"] == (
        "Could not confirm whether the change was saved. Check the task before trying again."
    )


async def test_complete_says_unknown_when_the_reread_fails_and_never_resends() -> None:
    with respx.mock(base_url=BASE) as mock:
        mock.get("/api/tasks/T1").mock(
            side_effect=[
                httpx.Response(200, json=_timed()),
                httpx.ConnectError("down"),
                httpx.ConnectError("down"),  # the GET retries once on a transport failure
            ]
        )
        patch = mock.patch("/api/tasks/T1").respond(503, text="unavailable")
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.complete("T1")
    assert patch.call_count == 1
    assert out["outcome"] == "unknown"


async def test_complete_reconciles_a_timeout_whose_write_landed() -> None:
    done = _timed(status="done")
    with respx.mock(base_url=BASE) as mock:
        mock.get("/api/tasks/T1").mock(
            side_effect=[
                httpx.Response(200, json=_timed()),
                httpx.Response(200, json=done),
                httpx.Response(200, json=done),
            ]
        )
        patch = mock.patch("/api/tasks/T1").mock(side_effect=httpx.ReadTimeout("slow"))
        async with TaskStoreClient(SETTINGS) as client:
            out = await client.complete("T1")
    assert patch.call_count == 1
    assert out["outcome"] == "completed"


async def test_a_4xx_rejection_is_a_definite_not_updated_and_not_completed() -> None:
    with respx.mock(base_url=BASE) as mock:
        mock.get("/api/tasks/T1").respond(200, json=_timed())
        mock.patch("/api/tasks/T1").respond(422, json={"error": "bad status"})
        async with TaskStoreClient(SETTINGS) as client:
            edited = await client.update("T1", UpdateFields(title="x"))
            done = await client.complete("T1")
    assert edited["outcome"] == "not_updated"
    assert done["outcome"] == "not_completed"
