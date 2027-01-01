"""Reminders (2026-12-31): one test at least per rule of the plan, named for what it prevents.

A fake task store and a fixed clock; every title and date here is made up.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import threading
from base64 import b64encode
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import httpx
import pytest

from ae_omni_policies import (
    admin_cards,
    attention,
    attention_dismissals,
    attention_log,
    livestreams,
    reminders,
    shared_accounts_routes,
    shorts_related,
    shorts_review,
    social,
    social_comments,
    taskstore,
    video_checks,
    videos,
)
from ae_omni_policies.reminders import Item, Waiting

ZONE = ZoneInfo("America/Los_Angeles")
ON = reminders.Config(mode="on", owner="owner", zone=ZONE)
LOG = reminders.Config(mode="log", owner="owner", zone=ZONE)
ALL = {"social", "comments", "studio", "streams", "shorts", "videos"}


def at(day: int, hour: int = 10, minute: int = 0, month: int = 12, year: int = 2026) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=ZONE).astimezone(UTC)


class FakeTasks:
    """The task app, with its rules for ``X-Task-Id`` and ``expect_updated_at``."""

    def __init__(self) -> None:
        self.tasks: dict[str, dict[str, Any]] = {}
        self.deleted: set[str] = set()
        self.calls: list[str] = []
        self.unreadable: set[str] = set()
        self.create_fails: str | None = None  # "lost" lands, "late" at land(), "never" does not
        self.late: list[tuple[dict[str, Any], str]] = []
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.now = at(1)
        self.stamps = 0

    def stamp(self, when: datetime) -> str:
        """An ``updated_at``: never the same twice."""
        self.stamps += 1
        return f"{reminders._iso(when)[:-1]}.{self.stamps:06}Z"

    async def list_tasks(self, status: str = "open") -> taskstore.Result:
        self.calls.append(f"list {status}")
        if status in self.unreadable:
            return taskstore.Result(ok=False, status=0, error="timeout", kind="transport")
        rows = [dict(t) for t in self.tasks.values() if t["status"] == status]
        return taskstore.Result(ok=True, status=200, data={"tasks": rows})

    async def get_task(self, task_id: str) -> taskstore.Result:
        self.calls.append("get")
        if task_id not in self.tasks:
            return taskstore.Result(ok=False, status=404, error="gone", kind="client")
        return taskstore.Result(ok=True, status=200, data=dict(self.tasks[task_id]))

    def land(self, body: dict[str, Any], task_id: str) -> taskstore.Result:
        assert re.fullmatch(r"[0-7][0-9A-HJKMNP-TV-Z]{25}", task_id)
        if task_id in self.deleted:
            return taskstore.Result(ok=False, status=409, error="deleted", kind="client")
        made = task_id not in self.tasks
        if made:
            stamps = dict.fromkeys(("created_at", "updated_at"), self.stamp(self.now))
            self.tasks[task_id] = {**body, **stamps, "id": task_id}
        data = dict(self.tasks[task_id])
        return taskstore.Result(ok=True, status=201 if made else 200, data=data)

    def land_late(self) -> None:
        for body, task_id in self.late:
            self.land(body, task_id)
        self.late = []

    async def create_task(self, body: dict[str, Any], *, task_id: str) -> taskstore.Result:
        self.calls.append("create")
        self.sent.append((task_id, body))
        if self.create_fails == "late":
            self.late.append((body, task_id))
        elif self.create_fails != "never":
            answer = self.land(body, task_id)
            if self.create_fails is None:
                return answer
        return taskstore.Result(ok=False, status=0, error="timeout", kind="transport")

    async def _write_once(self, task_id: str, body: dict[str, Any]) -> tuple[None, str]:
        self.calls.append("write")
        body = dict(body)
        if body.pop("expect_updated_at") != self.tasks[task_id]["updated_at"]:
            return None, "rejected"
        self.tasks[task_id].update(body, updated_at=self.stamp(self.now))
        return None, "saved"

    async def list_buckets(self) -> taskstore.Result:
        return taskstore.Result(ok=True, status=200, data={"buckets": []})

    async def list_tags(self) -> taskstore.Result:
        return taskstore.Result(ok=True, status=200, data={"tags": [{"name": "ae"}]})

    def only(self) -> dict[str, Any]:
        (task,) = self.tasks.values()
        return task

    def edit(self, when: datetime, **changes: Any) -> None:
        """The owner changes the one task."""
        self.only().update(changes, updated_at=self.stamp(when))

    def delete(self) -> None:
        self.deleted.add(self.only()["id"])
        self.tasks.clear()


def post(name: str, start: datetime, **extra: Any) -> Item:
    return Item(
        f"social:{name}",
        "social",
        f"Late post: {name}",
        start=start,
        delay=reminders.SOCIAL_AFTER,
        **extra,
    )


def short(start: datetime) -> Item:
    return Item("shorts:v:c1", "shorts:v", "Shorts review", start=start, delay=timedelta(days=2))


def guest(day: date, key: str = "ae-s") -> Item:
    begins = datetime.combine(day - timedelta(days=35), time(0), ZONE).astimezone(UTC)
    return Item(
        f"guest:{key}",
        f"guest:{key}",
        "No guest yet",
        deadline=day,
        start=begins,
        again_on=day - timedelta(days=21),
    )


class Rig:
    def __init__(self, cfg: reminders.Config = ON) -> None:
        self.cfg = cfg
        self.api = FakeTasks()
        self.store = reminders.Store()
        self.store.write(reminders.State())  # not a first start

    def tick(self, now: datetime, *items: Item, **waiting: Any) -> None:
        self.api.now = now
        found = Waiting(items=[Item(**vars(i)) for i in items], **{"sure": set(ALL), **waiting})
        asyncio.run(
            reminders.run_once(
                self.cfg,
                now,
                waiting=found,
                client=self.api,  # type: ignore[arg-type]
                held_store=self.store,
            )
        )

    def book(self) -> reminders.Book:
        return self.store.read().books[self.cfg.mode]

    def log(self, what: str) -> list[reminders.Entry]:
        return [e for e in self.store.read().log if e.what == what]


OLD = post("a", at(1))


def test_clock_starts_at_each_items_own_time_not_first_sight() -> None:
    rig = Rig()
    rig.tick(at(3, 9), OLD)
    assert rig.api.tasks == {}
    rig.tick(at(4), OLD, post("b", at(4)))
    task = rig.api.only()
    assert task["title"] == "Social: 2 waiting"
    assert task["reminder_at"] == task["due_at"] == "2026-12-04T18:10:00Z"
    assert "Reminder key: social " in task["notes"]


def test_task_is_not_closed_on_an_unread_source_or_a_single_clean_pass() -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    for _ in range(3):
        rig.tick(at(5), sure=ALL - {"comments"}, unread={"comments"})
    rig.tick(at(5), sure=ALL - {"studio"})  # a source that is off
    rig.tick(at(5), holding={"social"})
    assert rig.api.only()["status"] == "open"
    assert reminders.view(ON, rig.store)["unread"] == []  # the last pass read everything
    rig.tick(at(5))
    assert rig.api.only()["status"] == "open"
    rig.tick(at(5))
    task = rig.api.only()
    assert task["status"] == "done"
    assert "reminders: nothing left open" in task["notes"]


def test_tracker_item_that_ages_out_is_not_closed_as_done() -> None:
    rig = Rig()
    item = post("x", at(1))
    item.id = "social:dbx:x"
    rig.tick(at(5), item)
    for _ in range(2):
        rig.tick(at(20), expired={"social:dbx:x"})
    assert rig.api.only()["status"] == "dropped"
    assert "expired, not sent" in rig.api.only()["notes"]


def test_publishing_short_does_not_close_the_review_task() -> None:
    rig = Rig()
    rig.tick(at(5), short(at(1)))
    for _ in range(3):
        rig.tick(at(5), holding={"shorts:v"})
    assert rig.api.only()["status"] == "open"


def test_ticked_task_is_not_filed_again_for_the_same_items() -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.api.only()["status"] = "done"
    rig.tick(at(5, 11), OLD)  # the tick is noticed
    new = post("b", at(6))
    for day in (6, 7, 8):
        rig.tick(at(day), OLD, new)
    assert len(rig.api.tasks) == 1
    rig.tick(at(9, 11), OLD, new)  # the new item reaches its own time
    assert len(rig.api.tasks) == 2
    assert list(rig.api.tasks.values())[1]["title"] == "Social: 1 waiting"
    assert rig.book().ignored["social"] == [OLD.id]


def test_needs_you_has_a_row_for_every_stream_reminder() -> None:
    rows = [
        {"empty": True, "open": [], "days": 35},
        {"empty": True, "open": [], "days": 36},
        {"empty": False, "open": ["test"], "days": 7},
        {"empty": False, "open": ["test"], "days": 8},
        {"empty": False, "open": ["paid-promotion"], "days": -4},
    ]
    assert [r["days"] for r in attention.stream_rows(rows)] == [35, 7, -4]


def test_guest_and_stream_tasks_never_share_a_key() -> None:
    rig = Rig()
    day = date(2026, 12, 9)
    task = Item("task:ae-s:test", "tasks:ae-s", "Test", deadline=day, start=at(1), again_on=day)
    rig.tick(at(5), guest(day), task)
    keys = sorted(t.key.split()[0] for t in rig.book().tasks.values())
    assert keys == ["guest:ae-s", "tasks:ae-s"]


def test_snoozed_item_does_not_count_and_restarts_its_clock_on_return() -> None:
    rig = Rig()
    rig.tick(at(5), post("a", at(1), hidden=True))
    assert rig.api.tasks == {}
    rig.tick(at(10), OLD)  # the snooze ended
    rig.tick(at(12), OLD)
    assert rig.api.tasks == {}
    rig.tick(at(13, 11), OLD)
    assert len(rig.api.tasks) == 1


def test_area_with_only_hidden_items_closes_as_snoozed() -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    for _ in range(2):
        rig.tick(at(5), post("a", at(1), hidden=True))
    assert rig.api.only()["status"] == "dropped"
    assert "reminders: snoozed" in rig.api.only()["notes"]


def test_unreadable_dismissals_do_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken() -> attention_dismissals.Snapshot:
        return attention_dismissals.Snapshot(False)

    monkeypatch.setattr(attention_dismissals.store(), "snapshot", broken)
    api, store = FakeTasks(), reminders.Store()
    for _ in range(2):
        asyncio.run(reminders.run_once(ON, at(5), client=api, held_store=store))  # type: ignore[arg-type]
    assert api.calls == []
    assert reminders.view(ON, store)["unread"] == ["dismissals"]
    assert reminders.view(ON, store)["pausedSince"] == "2026-12-05T18:00:00Z"


def test_restart_between_create_and_save_does_not_file_twice() -> None:
    rig = Rig()

    class Restart(Exception):
        pass

    real = rig.api.create_task

    async def create_then_die(body: dict[str, Any], **kept: Any) -> taskstore.Result:
        await real(body, **kept)
        raise Restart

    rig.api.create_task = create_then_die  # type: ignore[method-assign]
    with pytest.raises(Restart):
        rig.tick(at(5), OLD)
    assert rig.book().tasks["social"].sent is not None
    assert reminders.view(ON, rig.store)["tasks"] == []
    rig.api.create_task = real  # type: ignore[method-assign]
    rig.tick(at(5), OLD)
    assert len(rig.api.tasks) == 1
    assert rig.book().tasks["social"].task_id == rig.api.only()["id"]


@pytest.mark.parametrize("status", ["open", "active", "blocked"])
def test_one_unread_list_means_no_create(status: str) -> None:
    rig = Rig()
    rig.api.unreadable = {status}
    rig.tick(at(5), OLD)
    assert "create" not in rig.api.calls
    assert rig.book().made == {"2026-12-05": []}


@pytest.mark.parametrize("fails", ["lost", "never", "late"])
def test_every_try_of_a_create_is_the_same_one(fails: str) -> None:
    rig = Rig()
    rig.api.create_fails = fails
    for minute in (0, 5, 10):
        rig.tick(at(5, 10, minute), OLD, *([post("b", at(2))] if minute else []))
        rig.api.land_late()
    rig.api.create_fails = None
    rig.tick(at(5, 10, 15), OLD, post("b", at(2)))
    rig.api.land_late()
    rig.tick(at(5, 10, 20), OLD, post("b", at(2)))
    assert len(rig.api.sent) == 4
    assert all(again == rig.api.sent[0] for again in rig.api.sent)
    assert rig.api.only()["title"] == "Social: 2 waiting"
    assert rig.book().tasks["social"].day == date(2026, 12, 5)
    assert rig.store.read().error is None


def test_lost_answers_never_make_more_than_two_tasks_a_day() -> None:
    rig = Rig()
    items = (OLD, short(at(1)), guest(date(2026, 12, 20)))
    rig.api.create_fails = "late"
    for minute in range(0, 30, 5):
        rig.tick(at(5, 10, minute), *items)
    rig.api.create_fails = None
    rig.tick(at(5, 11), *items)
    rig.api.land_late()
    rig.tick(at(5, 12), *items)
    assert len(rig.api.tasks) == len({task_id for task_id, _body in rig.api.sent}) == 2
    assert [h.group for h in rig.book().held] == ["social"]


def test_lost_state_file_adopts_the_open_task() -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.store = reminders.Store()
    rig.tick(at(6), OLD, post("b", at(2)))
    assert len(rig.api.tasks) == 1


def test_damaged_state_file_pauses_instead_of_refiling(tmp_path: Any) -> None:
    path = tmp_path / "r.json"
    path.write_text("{not json")
    rig = Rig()
    rig.store = reminders.Store(path)
    with pytest.raises(reminders.StateError):
        rig.tick(at(5), OLD)
    assert rig.api.calls == []
    assert "paused" in reminders.view(ON, rig.store)["error"]


def test_hand_edits_are_not_overwritten() -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.tick(at(5), OLD, post("b", at(2)))
    task = rig.api.only()
    assert task["title"] == "Social: 2 waiting"
    task.update(title="Mine", notes="my note", reminder_at="2026-12-12T20:00:00Z")
    task["due_at"] = task["reminder_at"]
    rig.tick(at(9), OLD)
    rig.tick(at(11), OLD)
    assert (task["title"], task["notes"]) == ("Mine", "my note")
    assert task["reminder_at"] == "2026-12-12T20:00:00Z"  # the second one waits
    rig.tick(at(12, 13), OLD)  # his time has passed: still his
    assert task["reminder_at"] == "2026-12-12T20:00:00Z"
    assert len(rig.log("keep")) == 1


def test_second_notification_is_saved_first_and_sent_once() -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.tick(at(8), OLD)
    rig.tick(at(9, 8), OLD)  # before the hours
    assert "write" not in rig.api.calls

    async def unknown(task_id: str, body: dict[str, Any]) -> tuple[None, str]:
        assert rig.book().tasks["social"].again_at == body["reminder_at"]
        rig.api.calls.append("write")
        rig.api.tasks[task_id].update(body)
        return None, "unknown"

    rig.api._write_once = unknown  # type: ignore[method-assign]
    rig.tick(at(9), OLD)
    rig.tick(at(9, 11), OLD)
    rig.tick(at(10), OLD)
    assert rig.api.calls.count("write") == 1
    assert rig.api.only()["due_at"] == "2026-12-09T18:10:00Z"
    assert len(rig.log("notify")) == 1


@pytest.mark.parametrize("hour", [8, 18])
def test_no_notification_outside_the_hours_makes_it_at_nine(hour: int) -> None:
    rig = Rig()
    rig.tick(at(5, hour), OLD)
    assert rig.api.tasks == {}
    assert rig.book().held[0].reason.startswith("outside the notification hours")
    rig.tick(at(6, 9), OLD)
    assert rig.api.only()["reminder_at"] == "2026-12-06T17:10:00Z"


def test_daily_limit_gives_the_last_places_to_the_nearest_deadline() -> None:
    rig = Rig()
    items = (OLD, short(at(1)), guest(date(2026, 12, 20)))
    rig.tick(at(5), *items)
    assert sorted(rig.book().tasks) == ["guest:ae-s", "shorts:v"]
    assert [h.group for h in reminders.view(ON, rig.store)["held"] and rig.book().held] == [
        "social"
    ]
    rig.tick(at(5, 11), *items)
    assert len(rig.api.tasks) == 2
    assert len(rig.log("hold")) == 1
    rig.tick(at(6), *items)
    assert len(rig.api.tasks) == 3


@pytest.mark.parametrize("zone", [None, "", "Not/AZone"])
def test_no_home_zone_means_off_and_says_so(
    monkeypatch: pytest.MonkeyPatch, zone: str | None
) -> None:
    monkeypatch.setenv("AE_REMINDERS", "on")
    monkeypatch.setenv("AE_REMINDERS_OWNER", "owner")
    monkeypatch.delenv("AE_TASK_STORE_TZ", raising=False)
    if zone is not None:
        monkeypatch.setenv("AE_TASK_STORE_TZ", zone)
    cfg = reminders.config()
    assert cfg.mode == "off"
    assert "AE_TASK_STORE_TZ" in str(cfg.off_reason)


def test_an_install_that_sets_nothing_is_off() -> None:
    assert reminders.config().mode == "off"


@pytest.mark.parametrize(("month", "day", "utc_hour"), [(3, 14, 16), (11, 7, 17)])
def test_daylight_saving_days_keep_the_hours(month: int, day: int, utc_hour: int) -> None:
    opens = datetime(2027, month, day, utc_hour, tzinfo=UTC)
    assert reminders.in_hours(opens, ZONE)
    assert not reminders.in_hours(opens - timedelta(minutes=1), ZONE)
    rig = Rig()
    rig.tick(opens, post("a", opens - timedelta(days=4)))
    assert rig.api.only()["reminder_at"] == f"2027-{month:02}-{day:02}T{utc_hour}:10:00Z"


def test_log_mode_never_touches_the_task_app_and_never_carries_over_to_on() -> None:
    rig = Rig(LOG)
    for day in (5, 9, 9):
        rig.tick(at(day), OLD)
    rig.tick(at(10))
    rig.tick(at(10))
    assert rig.api.calls == []
    assert [e.what for e in rig.store.read().log] == ["make", "notify", "close"]
    rig.tick(at(11), OLD)
    rig.cfg = ON
    rig.tick(at(12), OLD)
    assert len(rig.api.tasks) == 1


def test_replayed_month_gives_two_social_tasks_and_one_second_notification() -> None:
    rig = Rig()
    first = [post("one", at(1, 9)), post("two", at(2, 9))]
    later = [post("three", at(14, 9))]
    for day in range(1, 29):
        now = at(day)
        items = first if day < 6 else []
        items = items + (later if 14 <= day < 23 else [])
        rig.tick(now, *items)
        rig.tick(now + timedelta(minutes=5), *items)
    assert len(rig.api.tasks) == 2
    assert [t["status"] for t in rig.api.tasks.values()] == ["done", "done"]
    assert len(rig.log("notify")) == 1


def test_gather_reads_comments_streams_and_skips_an_off_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(admin_cards, "off_sources", set)
    monkeypatch.setattr(shorts_related, "enabled", lambda: False)
    monkeypatch.setattr(shorts_review, "enabled", lambda: False)
    monkeypatch.setattr(livestreams, "enabled", lambda: True)

    async def upcoming(within: int, now: datetime) -> tuple[list[dict[str, Any]], bool]:
        assert within == 35
        day = date(2026, 12, 9)
        booked = {"key": "ae-s", "channel": "ae", "date": day, "days": 4}
        return [{**booked, "empty": False, "open": ["test"]}], True

    def unreadable() -> Any:
        raise OSError("no")

    monkeypatch.setattr(livestreams, "upcoming", upcoming)
    monkeypatch.setattr(social_comments.store(), "read", unreadable)
    found = asyncio.run(reminders.gather(ON, at(5)))
    assert found is not None
    assert found.sure == {"social", "streams"}
    assert found.unread == {"comments"}
    (item,) = found.items
    assert (item.group, item.again_on) == ("tasks:ae-s", date(2026, 12, 7))

    monkeypatch.setattr(admin_cards, "off_sources", lambda: {"streams", "social"})
    found = asyncio.run(reminders.gather(ON, at(5)))
    assert found is not None
    assert (found.sure, found.unread, found.items) == (set(), set(), [])


def test_late_post_is_read_from_the_plan_and_assigned_away_is_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(admin_cards, "off_sources", set)
    state = social.State()
    slot_id = social.add_post(
        state,
        social.NewPostIn(platform="linkedin", channel="ae", kind="own", due=at(1), topic="x"),
        at(1, 9),
    )
    state.uploads = {c: social.ChannelReading(ok=True, read_at=at(5)) for c in social.CHANNELS}
    social.store()._memory = state
    found = asyncio.run(reminders.gather(ON, at(5)))
    assert found is not None
    (item,) = [i for i in found.items if i.id == f"social:{slot_id}"]
    assert item.start == at(1) and not item.hidden
    asyncio.run(
        attention_log.store().set_assigned(
            attention_log.key_for(item.id, "owner"), "someone", "owner", at(5)
        )
    )
    found = asyncio.run(reminders.gather(ON, at(5)))
    assert found is not None
    assert [i.hidden for i in found.items if i.id == item.id] == [True]


def test_task_titles_are_built_from_counts_and_dates_only() -> None:
    items = [post("a", at(1))]
    assert reminders.title_of("shorts:v", items, date(2026, 12, 9)) == "Shorts review: 1 open"
    assert reminders.title_of("guest:ae-s", items, date(2026, 12, 9)).startswith("AE Wed Dec 9")


async def test_the_reminders_route_is_admin_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    answer = await client.get("/v1/ae/reminders")
    assert answer.status_code == 200
    assert answer.json()["mode"] == "off"

    async def not_admin(request: Any, user: str | None) -> bool:
        return False

    monkeypatch.setattr(shared_accounts_routes, "admin_state", not_admin)
    assert (await client.get("/v1/ae/reminders")).status_code == 403


# ── fix round 1 (2026-12-31) ────────────────────────────────────────────────


def comment(comment_id: str, start: datetime) -> Item:
    return Item(
        f"comment:{comment_id}",
        "social",
        "YouTube comment waiting",
        start=start,
        delay=reminders.SOCIAL_AFTER,
    )


def test_comments_that_are_all_sending_still_hold_social(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = SimpleNamespace(status="open")
    inbox = SimpleNamespace(items={"c1": entry})
    monkeypatch.setattr(social_comments.store(), "read", lambda: inbox)
    monkeypatch.setattr(social_comments, "_has_send", lambda e, now: True)
    monkeypatch.setattr(attention, "comments_items", lambda i, now: [])
    part = Waiting()
    asyncio.run(reminders._comments(part, None, ON, at(5)))  # type: ignore[arg-type]
    assert part.holding == {"social"}


@pytest.mark.parametrize(
    ("item", "group"),
    [(comment("c1", at(1)), "social"), (short(at(1)), "shorts:v")],
)
def test_item_in_flight_keeps_its_tick_and_its_clock(item: Item, group: str) -> None:
    rig = Rig()
    rig.tick(at(5), item)
    rig.api.only()["status"] = "done"
    rig.tick(at(5, 11), item)
    rig.tick(at(6), holding={group})
    assert rig.book().ignored[group] == [item.id]
    assert item.id in rig.store.read().clocks
    rig.tick(at(9, 11), item)  # the send failed: it is back
    assert len(rig.api.tasks) == 1


def test_tick_does_not_cover_what_arrived_after_it() -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.api.only().update(status="done", completed_at="2026-12-05T18:01:00Z")
    rig.tick(at(5, 11), OLD, post("late", at(5, 10, 30)))
    assert rig.book().ignored["social"] == [OLD.id]


@pytest.mark.parametrize(
    "edit",
    [
        {"due_at": "2026-12-12T20:00:00Z"},
        {"reminder_at": None},
        {"due_at": None, "reminder_at": None},
        {"reminder_at": "2026-12-06T20:00:00Z"},
    ],
)
def test_dates_changed_by_hand_are_never_written_over(edit: dict[str, Any]) -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.api.only().update(edit)
    for day in (9, 13, 20):
        rig.tick(at(day), OLD)
    assert "write" not in rig.api.calls


@pytest.mark.parametrize(
    "rows",
    [None, "x", [{"id": "t1"}], [{"id": "t1", "status": "open", "title": "a"}]],
)
def test_half_a_list_answer_files_nothing(rows: Any) -> None:
    rig = Rig()

    async def half(status: str = "open") -> taskstore.Result:
        data = {} if rows is None else {"tasks": rows}
        return taskstore.Result(ok=True, status=200, data=data)

    rig.api.list_tasks = half  # type: ignore[method-assign]
    rig.tick(at(5), OLD)
    assert "create" not in rig.api.calls


def test_half_a_task_answer_changes_nothing() -> None:
    rig = Rig()
    rig.tick(at(5), OLD)

    async def half(task_id: str) -> taskstore.Result:
        return taskstore.Result(ok=True, status=200, data={"id": task_id})

    rig.api.get_task = half  # type: ignore[method-assign]
    for _ in range(3):
        rig.tick(at(5))
    rig.tick(at(9), OLD, post("b", at(2)))
    assert "write" not in rig.api.calls
    assert "social" in rig.book().tasks


def test_source_file_that_disappears_is_unread_not_empty() -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    for _ in range(3):
        rig.tick(at(5), missing={"social"})
    assert rig.api.only()["status"] == "open"
    never = Rig()  # a source that has listed nothing may have no file
    never.tick(at(5), comment("c", at(1)))
    never.tick(at(5), missing={"social"})
    never.tick(at(5), missing={"social"})
    assert never.api.only()["status"] == "done"


def test_gather_reports_a_missing_source_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setattr(admin_cards, "off_sources", set)
    monkeypatch.setattr(social_comments.store(), "_path", tmp_path / "gone.json")
    found = asyncio.run(reminders.gather(ON, at(5)))
    assert found is not None
    assert "comments" in found.missing


def test_start_without_a_state_file_adopts_and_waits_a_day() -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.store = reminders.Store()
    rig.tick(at(9), OLD, short(at(1)))
    rig.tick(at(9, 11), OLD, short(at(1)))
    assert len(rig.api.tasks) == 1
    assert "write" not in rig.api.calls  # counted as notified twice
    assert [e.what for e in rig.store.read().log] == ["adopt", "hold"]
    rig.tick(at(10), OLD, short(at(1)))
    assert len(rig.api.tasks) == 2
    log_rig = Rig(LOG)
    log_rig.store = reminders.Store()
    log_rig.tick(at(5), OLD)
    assert [e.what for e in log_rig.store.read().log] == ["make"]


def test_two_loops_never_run_a_pass_together(tmp_path: Any) -> None:
    rig = Rig()
    rig.store = reminders.Store(tmp_path / "r.json")
    rig.store.write(reminders.State())
    with reminders.Store(tmp_path / "r.json").locked() as mine:
        assert mine
        rig.tick(at(5), OLD)
    assert rig.api.calls == []
    rig.tick(at(5), OLD)
    assert len(rig.api.tasks) == 1


def test_aired_stream_starts_no_task_and_no_second_notification() -> None:
    rig = Rig()
    aired = Item(
        "task:ae-s:paid-promotion",
        "tasks:ae-s",
        "Paid promotion",
        deadline=date(2026, 12, 4),
        start=at(1),
        again_on=date(2026, 12, 2),
    )
    rig.tick(at(5), aired)
    assert rig.api.tasks == {}
    rig.tick(at(3), aired)
    for day in (5, 6):
        rig.tick(at(day), aired)
    assert "write" not in rig.api.calls
    assert rig.api.only()["status"] == "open"


@pytest.mark.parametrize(
    "other",
    [
        {"origin_surface": "web"},
        {"notes": None},
        {"notes": "Quoted:\n> Reminder key: social 0123456789ab"},
        {"notes": "Reminder key: other 0123456789ab"},
        {"notes": "Reminder key: shorts:v 0123456789ab"},
    ],
)
@pytest.mark.parametrize("state", ["kept", "lost"])
def test_another_task_is_never_taken_over(other: dict[str, Any], state: str) -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.api.edit(at(5, 11), **other)
    before = dict(rig.api.only())
    rig.store = reminders.Store()
    if state == "kept":
        rig.store.write(reminders.State())
    for day in (6, 7):
        rig.tick(at(day), OLD, sure=ALL - {"shorts"}, unread={"shorts"})
    assert len(rig.api.tasks) == 2
    assert next(iter(rig.api.tasks.values())) == before


@pytest.mark.parametrize("lost", [True, False])  # taken back by _recover, or by _adopt
def test_adopted_task_with_an_old_count_gets_the_new_one(lost: bool) -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.api.only()["title"] = "Social: 9 waiting"
    rig.store = reminders.Store()
    if not lost:
        rig.store.write(reminders.State())
    rig.tick(at(6), OLD)
    rig.tick(at(6), OLD)
    assert rig.api.only()["title"] == "Social: 1 waiting"
    assert rig.api.calls.count("create") == 1


def test_unread_pass_breaks_the_run_of_clean_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.tick(at(5))

    async def unreadable(cfg: reminders.Config, now: datetime) -> None:
        return None

    monkeypatch.setattr(reminders, "gather", unreadable)
    asyncio.run(
        reminders.run_once(ON, at(5), client=rig.api, held_store=rig.store)  # type: ignore[arg-type]
    )
    rig.tick(at(5))
    assert rig.api.only()["status"] == "open"


@pytest.mark.parametrize("later", [at(5, 18, 1), at(6, 10)])
def test_long_pass_does_not_write_after_the_window(later: datetime) -> None:
    rig = Rig()

    def run(now: datetime, when: datetime) -> None:
        asyncio.run(
            reminders.run_once(
                ON,
                now,
                waiting=Waiting(items=[Item(**vars(OLD))], sure=set(ALL)),
                client=rig.api,  # type: ignore[arg-type]
                held_store=rig.store,
                clock=lambda: when,
            )
        )

    run(at(5), later)
    assert "create" not in rig.api.calls
    run(at(5), at(5))
    run(at(9), later + timedelta(days=4))
    assert "write" not in rig.api.calls


def test_state_is_written_off_the_event_loop() -> None:
    rig = Rig()
    threads: list[threading.Thread] = []
    real = rig.store.write

    def write(state: reminders.State) -> None:
        threads.append(threading.current_thread())
        real(state)

    rig.store.write = write  # type: ignore[method-assign]
    rig.tick(at(5), OLD)
    assert threads and threading.main_thread() not in threads


def test_task_app_words_never_reach_the_log_or_the_route() -> None:
    rig = Rig()

    async def refused(body: dict[str, Any], **_id: Any) -> taskstore.Result:
        return taskstore.Result(ok=False, status=400, kind="client", error="400 SECRET words")

    rig.api.create_task = refused  # type: ignore[method-assign]
    rig.tick(at(5), OLD)
    error = reminders.view(ON, rig.store)["error"]
    assert "SECRET" not in error
    assert "HTTP 400" in error


@pytest.mark.parametrize(("status", "kind", "kept"), [(400, "client", 0), (0, "transport", 1)])
def test_refused_create_gives_its_place_back(status: int, kind: str, kept: int) -> None:
    rig = Rig()

    async def fails(body: dict[str, Any], **_id: Any) -> taskstore.Result:
        return taskstore.Result(ok=False, status=status, kind=kind, error="no")

    rig.api.create_task = fails  # type: ignore[method-assign]
    rig.tick(at(5), OLD)
    assert sum(len(keys) for keys in rig.book().made.values()) == kept


def test_expired_tracker_item_is_remembered_until_the_task_closes() -> None:
    rig = Rig()
    item = post("x", at(1))
    item.id = "social:dbx:x"
    rig.tick(at(5), item, OLD)
    rig.tick(at(20), OLD, expired={"social:dbx:x"})
    rig.tick(at(20))  # the Tracker entry itself is gone by now
    rig.tick(at(20))
    assert "expired, not sent" in rig.api.only()["notes"]


@pytest.mark.parametrize(("days", "tone"), [(-1, "urgent"), (3, "urgent"), (4, "review")])
def test_far_off_stream_row_is_not_urgent(days: int, tone: str) -> None:
    row = {
        "key": "ae-s",
        "channel": "ae",
        "date": date(2026, 12, 9),
        "days": days,
        "empty": True,
        "open": [],
    }
    item = attention.stream_item(row, sure=True)
    assert (item["tone"], item["state"]["tier"]) == (tone, tone)
    far = {**item["state"], "tier": "review"}
    near = {**item["state"], "tier": "urgent"}
    assert attention_dismissals.worse("stream-empty", far, near)


# ── part 2, ready to switch on (2027-01-01) ─────────────────────────────────


def test_every_link_opens_the_row_needs_you_shows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AE_PUBLIC_URL", "https://omni.example.com")
    stream = {"key": "ae-s/1", "channel": "ae", "date": date(2026, 12, 9), "days": 4}
    row = attention.stream_item({**stream, "empty": True, "open": []}, sure=True)["id"]
    blog = attention.blog_item([blog_row("one")], at(5), sure=True)["id"]
    for group, target in {
        "guest:ae-s/1": row,
        "tasks:ae-s/1": row,
        "shorts:vid_1": "shorts:vid_1",
        "blog:posts": blog,
        "social": "social",
    }.items():
        link = reminders.item_link(group)
        assert link.startswith("https://omni.example.com/extensions/")
        assert parse_qs(urlsplit(link).query) == {"open": [target]}
        assert link.count("/") == 5  # the id is encoded whole
    assert reminders.item_link("blog:posts").endswith("/fabric?open=videos%3Ablog")


@pytest.mark.parametrize("tail", ["", "\nOpen: https://x.test/a/fabric", None])
def test_notes_from_before_and_after_the_links_are_ours(
    monkeypatch: pytest.MonkeyPatch, tail: str | None
) -> None:
    monkeypatch.setenv("AE_PUBLIC_URL", "https://omni.example.com")
    note = reminders.note_of("social", [OLD], "social 0123456789ab")
    assert "?open=social" in note
    if tail is not None:
        note = note.split("\nOpen: ")[0] + tail
    found = reminders._KEY.search(note)
    assert found is not None and found[1] == "social"


def blog_row(slug: str, publish_at: str | None = None, **extra: Any) -> dict[str, Any]:
    row = {"slug": slug, "channel": "ae", "title": f"Post {slug}", "publish_at": publish_at}
    return {**row, "answer": None, "waiting": True, **extra}


def blog(slug: str, goes_out: datetime | None = None, **extra: Any) -> Item:
    """What :func:`reminders._blog` builds for one post."""
    day = goes_out.astimezone(ZONE).date() if goes_out else None
    return Item(
        f"blog:{slug}",
        "blog:posts",
        f"Blog post: {slug}",
        deadline=day,
        delay=timedelta(days=3),
        by=goes_out - timedelta(days=2) if goes_out else None,
        again_on=day - timedelta(days=1) if day else None,
        **extra,
    )


@pytest.fixture
def posts(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The blog posts :func:`reminders.gather` reads, with every other source off."""
    held: dict[str, Any] = {"rows": [], "sure": True}
    others = {"social", "studio", "streams", "shorts"}
    monkeypatch.setattr(admin_cards, "off_sources", lambda: others)
    monkeypatch.setattr(videos, "enabled", lambda: True)
    monkeypatch.setattr(videos, "unfinished_posts", lambda now: (held["rows"], held["sure"]))
    return held


def read_blog(now: datetime) -> Waiting:
    found = asyncio.run(reminders.gather(ON, now))
    assert found is not None
    return found


def test_blog_posts_are_read_with_their_own_clock_and_day(posts: dict[str, Any]) -> None:
    # 06:00 UTC on the 10th is still the 9th at home.
    posts["rows"] = [blog_row("one", "2026-12-10T06:00:00Z", title="A\n`b`"), blog_row("two")]
    found = read_blog(at(1))
    assert found.sure == {"videos"}
    one, two = found.items
    assert one.group == two.group == "blog:posts"
    assert one.label == "Blog post, goes out Wed Dec 9: A 'b'"
    assert one.by == datetime(2026, 12, 8, 6, tzinfo=UTC)
    assert one.again_on == date(2026, 12, 8)
    assert (two.start, two.by, two.again_on, two.deadline) == (None, None, None, None)
    assert reminders.source_of(one.id) == "videos"
    assert reminders.group_of(one.id) == "blog:posts"
    built = blog("one", datetime(2026, 12, 10, 6, tzinfo=UTC))
    assert (built.by, built.again_on, built.deadline) == (one.by, one.again_on, one.deadline)


def test_blog_row_hidden_by_the_owner_hides_its_posts(posts: dict[str, Any]) -> None:
    posts["rows"] = [blog_row("one")]
    asyncio.run(
        attention_log.store().set_assigned(
            attention_log.key_for("videos:blog", "owner"), "someone", "owner", at(1)
        )
    )
    assert [i.hidden for i in read_blog(at(1)).items] == [True]


def test_blog_list_that_is_old_or_broken_is_unread(
    posts: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    posts["sure"] = False
    assert read_blog(at(1)).unread == {"videos"}

    def broken(now: datetime) -> Any:
        raise videos.VideosError(503, "no")

    monkeypatch.setattr(videos, "unfinished_posts", broken)
    assert read_blog(at(1)).unread == {"videos"}
    monkeypatch.setattr(videos, "enabled", lambda: False)
    found = read_blog(at(1))
    assert "videos" not in found.sure | found.unread


def test_missing_blog_file_is_unread(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    monkeypatch.setenv("AE_PRIVATE_CARDS", videos.CARD_ID)
    monkeypatch.setenv(videos.FILE_ENV, str(tmp_path / "gone.json"))
    monkeypatch.setenv(videos.DIR_ENV, str(tmp_path / "pics"))
    videos.reset_store()
    try:
        assert "videos" in read_blog(at(1)).unread
    finally:
        videos.reset_store()


@pytest.mark.parametrize(
    ("goes_out", "filed"),
    [
        (at(20), 4),  # three days waiting comes first
        (at(5, 9), 3),  # two days before it goes out comes first
        (at(2, 12), 1),  # seen late: at once
        (None, 4),
    ],
)
def test_blog_task_is_due_at_the_first_of_its_two_clocks(
    goes_out: datetime | None, filed: int
) -> None:
    rig = Rig()
    for day in range(1, 5):
        rig.tick(at(day), blog("one", goes_out))
    assert rig.api.only()["title"] == "Blog posts: 1 to approve"
    assert rig.book().tasks["blog:posts"].day == date(2026, 12, filed)


@pytest.mark.parametrize(
    ("goes_out", "again"),
    [(at(20), 19), (at(3, 9), 2), (at(2, 12), 2), (None, 8)],
)
def test_blog_second_notification_day(goes_out: datetime | None, again: int) -> None:
    rig = Rig()
    for day in range(1, 21):
        rig.tick(at(day), blog("one", goes_out))
    (entry,) = rig.log("notify")
    assert entry.at.astimezone(ZONE).date() == date(2026, 12, again)
    assert len(rig.api.tasks) == 1


def test_post_that_joins_the_open_task_moves_its_second_notification() -> None:
    rig = Rig()
    rig.tick(at(1), blog("one"))
    rig.tick(at(4), blog("one"))  # alone it would notify again on the 8th
    rig.tick(at(5), blog("one"), blog("two", at(7)))
    assert rig.api.only()["title"] == "Blog posts: 2 to approve"
    assert rig.book().tasks["blog:posts"].again_on == date(2026, 12, 6)
    rig.tick(at(5), blog("one"))
    assert rig.book().tasks["blog:posts"].again_on == date(2026, 12, 8)


def test_answered_post_closes_its_task_and_an_unread_list_does_not() -> None:
    rig = Rig()
    rig.tick(at(1), blog("one", at(3)))
    for _ in range(3):
        rig.tick(at(1), sure=ALL - {"videos"}, unread={"videos"})
    assert rig.api.only()["status"] == "open"
    rig.tick(at(1))
    rig.tick(at(1))
    assert rig.api.only()["status"] == "done"


def test_blog_post_snoozed_closes_and_starts_again_on_return() -> None:
    rig = Rig()
    goes_out = at(20)
    rig.tick(at(1), blog("one", goes_out))
    rig.tick(at(4), blog("one", goes_out))
    for _ in range(2):
        rig.tick(at(5), blog("one", goes_out, hidden=True))
    assert rig.api.only()["status"] == "dropped"
    rig.tick(at(10), blog("one", goes_out))
    rig.tick(at(12), blog("one", goes_out))
    assert len(rig.api.tasks) == 1
    rig.tick(at(13, 11), blog("one", goes_out))
    assert len(rig.api.tasks) == 2


def test_blog_comes_after_shorts_and_before_social() -> None:
    rig = Rig()
    items = (OLD, short(at(1)), blog("one", at(6)), guest(date(2026, 12, 20)))
    rig.tick(at(5), *items)
    assert sorted(rig.book().tasks) == ["guest:ae-s", "shorts:v"]
    assert [h.group for h in rig.book().held] == ["blog:posts", "social"]


def test_switch_from_log_to_on_starts_clean(tmp_path: Any) -> None:
    rig = Rig(LOG)
    rig.store = reminders.Store(tmp_path / "r.json")
    items = (OLD, short(at(1)), blog("one", at(6)), guest(date(2026, 12, 31)))
    for day in (5, 6):  # log mode uses up its own two places on both days
        rig.tick(at(day), *items)
    logged = rig.book()
    assert {t.task_id for t in logged.tasks.values()} == {reminders.SIMULATED}
    assert len(logged.tasks) == 4

    rig.cfg = ON
    rig.store = reminders.Store(tmp_path / "r.json")  # the server restarts
    assert reminders.view(ON, rig.store)["tasks"] == []
    assert reminders.view(ON, rig.store)["held"] == []
    rig.tick(at(6, 11), *items)
    assert rig.api.calls.count("create") == len(rig.api.tasks) == 2  # the same day, at once
    assert sorted(rig.book().tasks) == ["guest:ae-s", "shorts:v"]
    assert {t.task_id for t in rig.book().tasks.values()} == set(rig.api.tasks)
    assert [h["group"] for h in reminders.view(ON, rig.store)["held"]] == ["blog:posts", "social"]
    assert rig.store.read().books["log"] == logged
    rig.tick(at(7), *items)
    rig.tick(at(7, 11), *items)
    assert len(rig.api.tasks) == 4
    assert "write" not in rig.api.calls  # no second notification from what log mode counted


class TaskApp:
    """The task app behind the real client: what it answers, and what it holds."""

    def __init__(self) -> None:
        self.tasks: list[dict[str, Any]] = []
        self.posts = self.writes = 0
        self.broken: str | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.broken == "401":
            return httpx.Response(401, json={"error": "no"})
        if self.broken == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if request.method == "POST":
            self.posts += 1
            if self.broken == "create 401":
                return httpx.Response(401, json={"error": "no"})
            task_id = request.headers["x-task-id"]
            held = next((t for t in self.tasks if t["id"] == task_id), None)
            if held is not None:
                return httpx.Response(200, json=held)
            stamp = "2026-12-05T18:00:00.000Z"
            task = {**json.loads(request.content), "id": task_id, "updated_at": stamp}
            self.tasks.append(task)
            if self.broken in ("timeout after create", "part after create"):
                self.broken = self.broken.split()[0]
                raise httpx.ReadTimeout("slow", request=request)
            return httpx.Response(201, json=task)
        head, _, last = request.url.path.rpartition("/")
        if request.method == "PATCH":
            body = json.loads(request.content)
            task = next(t for t in self.tasks if t["id"] == last)
            if body.pop("expect_updated_at") != task["updated_at"]:
                return httpx.Response(409, json={"error": "the task changed"})
            self.writes += 1
            task.update(body, updated_at=f"2026-12-05T18:00:00.{self.writes:03}Z")
            if self.broken == "write answer lost":
                raise httpx.ReadTimeout("slow", request=request)
            return httpx.Response(200, json=task)
        if last == "tasks":
            status = request.url.params["status"]
            rows = [t for t in self.tasks if t["status"] == status]
            if self.broken == "part":  # the rows in it are whole, but ours is not among them
                other = {
                    "id": "x",
                    "status": status,
                    "title": "Other",
                    "notes": "",
                    "due_at": None,
                    "updated_at": "2026-12-05T18:00:00.000Z",
                }
                part = {"tasks": [{**other, "origin_surface": "web"}]}
                return httpx.Response(206, json=part, headers={"etag": '"part"'})
            if "if-none-match" in request.headers:
                return httpx.Response(304)
            if self.broken == "cut text":
                return httpx.Response(200, text=json.dumps({"tasks": rows})[:-3])
            if self.broken == "no rows":
                return httpx.Response(200, json={})
            if self.broken == "cut rows":
                return httpx.Response(200, json={"tasks": [{"id": "t1", "status": "open"}]})
            return httpx.Response(200, json={"tasks": rows})
        if head.endswith("/tasks"):
            return httpx.Response(200, json=next(t for t in self.tasks if t["id"] == last))
        return httpx.Response(200, json={"buckets": [], "tags": []})


async def real_tick(app: TaskApp, store: reminders.Store, now: datetime, *items: Item) -> None:
    """One pass through the real client."""
    async with httpx.AsyncClient(transport=httpx.MockTransport(app)) as http:
        await reminders.run_once(
            ON,
            now,
            waiting=Waiting(items=[Item(**vars(i)) for i in items], sure=set(ALL)),
            client=taskstore.TaskStoreClient(
                taskstore.Settings(app_url="https://tasks.test"), http=http
            ),
            held_store=store,
        )


@pytest.mark.parametrize(
    "broken",
    [
        "401",
        "create 401",
        "timeout after create",
        "part after create",
        "cut text",
        "cut rows",
        "no rows",
    ],
)
def test_on_never_files_twice_whatever_the_task_app_answers(broken: str) -> None:
    app, store = TaskApp(), reminders.Store()
    store.write(reminders.State(books={"log": reminders.Book()}))

    app.broken = broken
    for minute in (0, 5, 10):
        asyncio.run(real_tick(app, store, at(5, 10, minute), OLD))
    lost = broken.endswith("after create")
    assert len(app.tasks) == (1 if lost else 0)
    if broken == "create 401":
        assert app.posts == 3
    if broken != "part after create":  # the second try needs no list
        assert store.read().error
    app.broken = None
    for minute in (15, 20, 25):
        asyncio.run(real_tick(app, store, at(5, 10, minute), OLD))
    assert len(app.tasks) == 1
    assert store.read().books["on"].tasks["social"].task_id == app.tasks[0]["id"]


def test_write_that_landed_without_an_answer_is_ours() -> None:
    app, store = TaskApp(), reminders.Store()
    store.write(reminders.State())
    asyncio.run(real_tick(app, store, at(5), OLD))
    app.broken = "write answer lost"
    asyncio.run(real_tick(app, store, at(5, 11), OLD, post("b", at(2))))
    assert store.read().books["on"].tasks["social"].title == "Social: 2 waiting"
    app.broken = None
    asyncio.run(real_tick(app, store, at(5, 12), OLD, post("b", at(2)), post("c", at(3))))
    assert app.tasks[0]["title"] == "Social: 3 waiting"


def lost_create(now: datetime, *items: Item) -> Rig:
    """A rig whose create landed, but its answer was lost."""
    rig = Rig()
    rig.api.create_fails = "lost"
    rig.tick(now, *items)
    assert rig.book().tasks[items[0].group].sent is not None
    rig.api.create_fails = None
    return rig


def test_dates_moved_before_a_lost_create_is_found_are_his() -> None:
    rig = lost_create(at(5), OLD)
    his = "2026-12-20T20:00:00Z"
    rig.api.edit(at(5, 11), due_at=his, reminder_at=his)
    for day in (5, 9, 12):
        rig.tick(at(day, 12), OLD)
    assert rig.api.only()["reminder_at"] == rig.api.only()["due_at"] == his
    assert "write" not in rig.api.calls


def test_tick_before_a_lost_create_is_found_does_not_cover_a_later_post() -> None:
    rig = lost_create(at(5), OLD)
    rig.api.edit(at(5, 10, 10), status="done", completed_at=reminders._iso(at(5, 10, 10)))
    new = post("new", at(5, 11))
    for _ in range(2):
        rig.tick(at(5, 12), OLD, new)
    assert rig.book().ignored == {"social": ["social:a"]}
    rig.tick(at(8, 12), OLD, new)
    assert [t["status"] for t in rig.api.tasks.values()] == ["done", "open"]
    assert rig.book().tasks["social"].ids == ["social:new"]


def test_lost_create_found_on_a_later_day_keeps_its_own_day() -> None:
    rig = lost_create(at(5), OLD)
    rig.tick(at(7), OLD, post("b", at(2)))
    task = rig.book().tasks["social"]
    assert (task.day, task.again_on) == (date(2026, 12, 5), date(2026, 12, 9))
    assert rig.book().made == {"2026-12-07": []}  # it took its place on the 5th
    rig.tick(at(7), OLD, post("b", at(2)))
    assert rig.api.only()["title"] == "Social: 2 waiting"
    rig.tick(at(9), OLD)
    assert [e.at for e in rig.log("notify")] == [at(9)]


def test_retry_on_a_new_day_takes_one_of_its_places() -> None:
    rig = Rig()
    rig.api.create_fails = "never"
    rig.tick(at(5), OLD)
    rig.api.create_fails = None
    items = (OLD, short(at(1)), guest(date(2026, 12, 20)))
    for hour in (10, 11):
        rig.tick(at(6, hour), *items)
    assert rig.api.sent[0] == rig.api.sent[1]
    assert sorted(rig.book().tasks) == ["guest:ae-s", "social"]
    assert [h.group for h in rig.book().held] == ["shorts:v"]
    rig.tick(at(7), *items)
    assert len(rig.api.tasks) == 3


def test_retry_waits_when_the_day_has_no_place_left() -> None:
    rig = Rig()
    rig.api.create_fails = "never"
    rig.tick(at(5), OLD, short(at(1)))
    rig.tick(at(6, 8), OLD, short(at(1)), guest(date(2026, 12, 20)))
    state = rig.store.read()
    state.books["on"].made = {"2026-12-06": ["x", "y"]}
    rig.store.write(state)
    rig.api.create_fails = None
    rig.tick(at(6, 9), OLD, short(at(1)))
    assert rig.api.tasks == {}
    rig.tick(at(7, 9), OLD, short(at(1)), guest(date(2026, 12, 20)))
    assert sorted(t["title"] for t in rig.api.tasks.values()) == [
        "Shorts review: 1 open",
        "Social: 1 waiting",
    ]


def test_create_that_landed_yesterday_takes_no_place_today() -> None:
    rig = lost_create(at(5), OLD)
    rig.tick(at(6), OLD, short(at(1)), guest(date(2026, 12, 20)))
    assert len(rig.api.tasks) == 3
    assert len(rig.book().made["2026-12-06"]) == 2


@pytest.mark.parametrize(
    ("tried", "lands"),
    [(at(5), at(5, 11)), (at(5, 17, 40), at(6, 9)), (at(5, 17, 40), at(9, 9))],
)
def test_create_that_lands_late_still_sends_its_first_notification(
    tried: datetime, lands: datetime
) -> None:
    rig = Rig()
    rig.api.create_fails = "never"
    rig.tick(tried, OLD)
    rig.tick(lands - timedelta(hours=1), OLD)  # at 8:00 nothing may be sent
    rig.api.create_fails = None
    rig.tick(lands, OLD)
    sent = reminders._iso(lands + timedelta(minutes=10))
    assert rig.api.only()["reminder_at"] == rig.api.only()["due_at"] == sent
    for minutes in (5, 60, 300):
        rig.tick(lands + timedelta(minutes=minutes), OLD)
    assert rig.api.only()["reminder_at"] == sent
    assert rig.log("notify") == []
    again = lands + timedelta(days=4, hours=1)
    rig.tick(again, OLD)  # the new time was ours, so the second one still goes out
    assert rig.api.only()["reminder_at"] == reminders._iso(again + timedelta(minutes=10))
    assert sum(len(keys) for keys in rig.book().made.values()) == 0


@pytest.mark.parametrize("fault", ["changed", "moved", "lost", "never"])
def test_late_first_notification_is_guarded_and_sent_once(fault: str) -> None:
    rig = Rig()
    rig.api.create_fails = "never"
    rig.tick(at(5), OLD)
    rig.api.create_fails = None
    real = rig.api._write_once

    async def faulty(task_id: str, body: dict[str, Any]) -> tuple[None, str]:
        rig.api._write_once = real  # type: ignore[method-assign]
        if fault == "changed":
            rig.api.edit(at(5, 11), notes="My text")
        elif fault == "moved":
            rig.api.edit(at(5, 11), due_at=HIS, reminder_at=HIS)
        if fault == "never":
            return None, "unknown"
        answer = await real(task_id, body)
        return (None, "unknown") if fault == "lost" else answer

    rig.api._write_once = faulty  # type: ignore[method-assign]
    rig.tick(at(5, 11), OLD)
    for hour in (12, 13):
        rig.tick(at(5, hour), OLD)
    writes = {"changed": 2, "moved": 1, "lost": 1, "never": 1}[fault]
    assert rig.api.calls.count("write") == writes
    due = {"moved": HIS, "lost": "2026-12-05T19:10:00Z"}.get(fault, "2026-12-05T20:10:00Z")
    assert rig.api.only()["reminder_at"] == due
    assert rig.api.only()["notes"].startswith("My text") == (fault == "changed")


def test_create_whose_items_are_gone_is_not_sent_again() -> None:
    never, landed = Rig(), lost_create(at(5), OLD)
    never.api.create_fails = "never"
    never.tick(at(5), OLD)
    for rig in (never, landed):
        rig.tick(at(5, 11))
        rig.tick(at(5, 12))
        assert rig.api.calls.count("create") == 1
    assert landed.api.only()["status"] == "done"
    assert "social" in never.book().tasks  # it may still be on its way
    never.tick(at(6))
    assert never.book().tasks == {}


@pytest.mark.parametrize(("status", "kind"), [(401, "client"), (302, "auth"), (502, "server")])
def test_refused_retry_says_nothing_about_the_first_try(status: int, kind: str) -> None:
    rig = lost_create(at(5), OLD)
    rig.api.edit(at(5, 11), notes="My text", title="Mine")
    create = rig.api.create_task

    async def refused(body: dict[str, Any], **_id: Any) -> taskstore.Result:
        return taskstore.Result(ok=False, status=status, kind=kind, error="no")  # type: ignore[arg-type]

    rig.api.create_task = refused  # type: ignore[method-assign]
    rig.tick(at(5, 11), OLD)
    assert rig.store.read().error
    rig.api.create_task = create  # type: ignore[method-assign]
    rig.tick(at(5, 12), OLD)
    assert rig.api.only()["title"] == "Mine"
    assert rig.store.read().error is None


HIS = "2026-12-20T20:00:00Z"


@pytest.mark.parametrize("status", ["open", "active", "blocked", "done", "dropped"])
@pytest.mark.parametrize(
    "edit",
    [
        {},
        {"title": "Mine"},
        {"notes": "My text"},
        {"notes": "Reminder key: social 0123456789ab (mine)"},
        {"due_at": HIS, "reminder_at": HIS},
        {"notes": None, "title": "Mine", "due_at": None, "reminder_at": None},
    ],
)
def test_what_he_did_before_a_lost_create_is_found_stays(
    edit: dict[str, Any], status: str
) -> None:
    rig = lost_create(at(5), OLD)
    over = status in ("done", "dropped")
    when = {"completed_at": reminders._iso(at(5, 10, 2))} if status == "done" else {}
    rig.api.edit(at(5, 10, 2), status=status, **edit, **when)
    before = dict(rig.api.only())
    rig.tick(at(5, 11), OLD)  # seen in the very pass that finds it
    assert ("social" in rig.book().tasks) != over
    rig.tick(at(5, 12), OLD)
    assert rig.api.only() == before
    assert rig.store.read().error is None
    for day in (9, 10):
        rig.tick(at(day), OLD)
    assert rig.api.only()["title"] == before["title"]
    assert rig.api.only()["notes"] == before["notes"]
    his_date = over or "due_at" in edit
    assert (rig.api.only()["reminder_at"] == before["reminder_at"]) == his_date
    if not over:  # his title stays, ours gets the new count
        rig.tick(at(11), OLD, post("b", at(2)))
        assert rig.api.only()["title"] == edit.get("title", "Social: 2 waiting")
        assert rig.api.only()["status"] == status


def test_lost_create_that_he_deleted_is_not_made_again() -> None:
    rig = lost_create(at(5), OLD)
    rig.api.delete()
    new = post("new", at(5, 10, 30))
    for hour in (11, 12):
        rig.tick(at(5, hour), OLD, new)
    assert rig.api.tasks == {}
    assert rig.book().ignored == {"social": [OLD.id]}
    rig.tick(at(8, 12), OLD, new)  # the later item on its own clock
    assert rig.book().tasks["social"].ids == [new.id]
    assert rig.api.only()["title"] == "Social: 1 waiting"


def test_record_of_older_code_gets_an_id_on_its_next_try() -> None:
    rig = Rig()
    old = {"key": "social 0123456789ab", "group": "social", "title": "Social: 1 waiting"}
    days = {"day": "2026-12-04", "deadline": "2026-12-04", "again_on": "2026-12-08"}
    record = {**old, **days, "tried": None, "ids": [OLD.id]}
    book = {"tasks": {"social": record}, "made": {"2026-12-04": [old["key"]]}}
    rig.store.write(reminders.State.model_validate({"books": {"on": book}}))
    rig.tick(at(5), OLD)
    rig.tick(at(5), OLD)
    assert rig.book().tasks["social"].task_id == rig.api.only()["id"]


@pytest.mark.parametrize("status", ["active", "blocked"])
def test_started_or_blocked_task_is_unfinished_work(status: str) -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.api.edit(at(5, 11), status=status)
    rig.tick(at(9), OLD, post("b", at(2)))
    assert rig.api.only()["title"] == "Social: 2 waiting"
    assert rig.api.only()["reminder_at"] == "2026-12-09T18:10:00Z"
    rig.store = reminders.Store()
    rig.tick(at(10), OLD)
    assert rig.book().tasks["social"].task_id == rig.api.only()["id"]
    for _ in range(2):
        rig.tick(at(11))
    assert rig.api.only()["status"] == "done"


@pytest.mark.parametrize("state", ["lost", "kept"])
def test_reopened_task_is_taken_back(state: str) -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    for _ in range(2):
        rig.tick(at(6))
    assert "Closed 2026-12-06: reminders: nothing left open" in rig.api.only()["notes"]
    rig.api.edit(at(7), status="open", title="Mine")
    if state == "lost":
        rig.store = reminders.Store()
    new = post("new", at(5))
    for day in (8, 9):
        rig.tick(at(day), new)
    assert len(rig.api.tasks) == 1
    assert rig.api.only()["title"] == "Mine"
    for _ in range(2):  # closed and opened a second time
        rig.tick(at(10))
    rig.api.edit(at(10, 11), status="open")
    rig.tick(at(11), post("more", at(8)))
    assert len(rig.api.tasks) == 1


@pytest.mark.parametrize("status", ["open", "active", "blocked"])
@pytest.mark.parametrize(
    "notes",
    [
        "{key}",
        "My text\n{key}\nmore of it",
        "- Late post: a\n\n{key} (asked Ann)\n",
        "My text\r\n\r\n{key}\r\n",
    ],
)
def test_key_line_counts_wherever_it_stands(notes: str, status: str) -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    key = f"Reminder key: {rig.book().tasks['social'].key}"
    rig.api.edit(at(5, 11), notes=notes.format(key=key), status=status)
    rig.store = reminders.Store()
    for day in (6, 7, 12):
        rig.tick(at(day), OLD, post("new", at(2)))
    assert rig.api.only()["title"] == "Social: 2 waiting"
    assert rig.api.only()["reminder_at"] == "2026-12-05T18:10:00Z"  # nothing more is sent
    assert rig.store.read().error is None


@pytest.mark.parametrize("write", ["title", "second notification", "close"])
@pytest.mark.parametrize("edit", [{"notes": "My text"}, {"title": "Mine"}, {"status": "active"}])
def test_edit_between_the_read_and_a_write_is_kept(write: str, edit: dict[str, Any]) -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    if write == "close":
        rig.tick(at(6))
    real = rig.api._write_once

    async def late(task_id: str, body: dict[str, Any]) -> tuple[None, str]:
        rig.api._write_once = real  # type: ignore[method-assign]
        rig.api.edit(at(6, 10), **edit)
        before = dict(rig.api.only())
        answer = await real(task_id, body)
        assert answer == (None, "rejected")
        assert rig.api.only() == before
        return answer

    rig.api._write_once = late  # type: ignore[method-assign]
    when = at(9) if write == "second notification" else at(6)
    items = {"title": (OLD, post("b", at(2))), "close": ()}.get(write, (OLD,))
    rig.tick(when, *items)
    assert rig.api._write_once == real
    rig.tick(when + timedelta(minutes=5), *items)
    task = rig.api.only()
    assert task["title"] == edit.get("title", f"Social: {len(items) or 1} waiting")
    assert task["notes"].startswith(edit.get("notes", "- Late post: a"))
    if write == "close":
        assert task["status"] == "done" and "Closed 2026-12-06" in task["notes"]
    elif write == "second notification":
        assert task["reminder_at"] == "2026-12-09T18:10:00Z"


def test_task_closed_here_is_not_taken_as_his_tick() -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    for _ in range(2):
        rig.tick(at(5))
    rig.store = reminders.Store()
    rig.tick(at(6), OLD)
    rig.tick(at(7), OLD)  # the same item is back, and with it the same key
    assert [t["status"] for t in rig.api.tasks.values()] == ["done", "open"]


@pytest.mark.parametrize("moment", ["before the last read", "after it", "ticked", "unreadable"])
def test_closing_never_writes_an_old_note(moment: str) -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.tick(at(6))
    reads, get, write = [0], rig.api.get_task, rig.api._write_once
    his = f"{rig.api.only()['notes']}\n\nMy text"

    async def read(task_id: str) -> taskstore.Result:
        reads[0] += 1
        if reads[0] == 2 and moment == "unreadable":
            return taskstore.Result(ok=False, status=0, error="timeout", kind="transport")
        result = await get(task_id)
        if reads[0] == 1 and moment != "after it":
            rig.api.edit(at(6, 11), notes=his)
            if moment == "ticked":
                rig.api.edit(at(6, 11), status="done")
        return result

    async def late(task_id: str, body: dict[str, Any]) -> tuple[None, str]:
        if moment == "after it" and his != rig.api.only()["notes"]:
            rig.api.edit(at(6, 11), notes=his)
        return await write(task_id, body)

    rig.api.get_task, rig.api._write_once = read, late  # type: ignore[method-assign]
    rig.tick(at(6, 11))
    assert rig.api.only()["notes"].startswith(his)
    closed_now = moment == "before the last read"
    assert ("social" in rig.book().tasks) != closed_now
    rig.tick(at(6, 12))
    assert rig.api.only()["status"] == "done"
    assert rig.api.only()["notes"].startswith(his)
    assert "social" not in rig.book().tasks
    assert ("Closed" in rig.api.only()["notes"]) == (moment != "ticked")


def test_source_never_read_since_the_state_file_was_lost_closes_nothing() -> None:
    rig = Rig()
    rig.tick(at(5), short(at(1)))
    rig.store = reminders.Store()
    for hour in range(10, 14):
        rig.tick(at(6, hour), missing={"shorts"})
    assert rig.api.only()["status"] == "open"
    assert reminders.view(ON, rig.store)["unread"] == ["shorts"]
    for _ in range(2):  # the file is back, and nothing is open in it
        rig.tick(at(7))
    assert rig.api.only()["status"] == "done"


def test_adopted_task_takes_its_items_when_its_source_is_read() -> None:
    day = date(2026, 12, 9)
    rig = Rig()
    rig.tick(at(5), guest(day))
    rig.store = reminders.Store()
    unread = {"sure": ALL - {"streams"}, "unread": {"streams"}}
    for _ in range(3):
        rig.tick(at(6), **unread)
    rig.tick(at(6), guest(day))
    assert rig.api.only()["title"] == "AE Wed Dec 9 guest: 1 open"
    assert rig.book().tasks["guest:ae-s"].ids == ["guest:ae-s"]
    assert "write" not in rig.api.calls


@pytest.mark.parametrize("status", ["done", "dropped", "gone"])
def test_adopted_task_he_ends_is_over_while_a_source_is_unread(status: str) -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.store = reminders.Store()
    unread = {"sure": ALL - {"studio"}, "unread": {"studio"}}
    rig.tick(at(6), OLD, **unread)
    if status == "gone":
        rig.api.delete()
    else:
        rig.api.edit(at(6, 11), status=status)
    rig.tick(at(6, 12), OLD, **unread)
    assert rig.book().tasks == {}
    assert rig.book().ignored["social"] == [OLD.id]
    new = post("new", at(7))
    for day in (7, 10):
        rig.tick(at(day, 11), OLD, new, **unread)
    assert rig.book().tasks["social"].ids == ["social:new"]


def test_tick_right_after_an_adoption_does_not_cover_a_later_post() -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.store.write(reminders.State())
    rig.tick(at(6), OLD)
    assert len(rig.log("adopt")) == 1
    done = reminders._iso(at(6, 10, 1))
    rig.api.edit(at(6, 10, 1), status="done", completed_at=done)
    rig.tick(at(6, 10, 5), OLD, post("new", at(6, 10, 2)))
    assert rig.book().ignored["social"] == [OLD.id]


STUDIO_OFF = {"sure": ALL - {"studio"}}


def test_source_that_is_off_holds_nothing_open() -> None:
    pending, adopted = Rig(), Rig()
    pending.api.create_fails = "never"
    pending.tick(at(5), OLD, **STUDIO_OFF)
    pending.api.create_fails = None
    adopted.tick(at(5), OLD, **STUDIO_OFF)
    adopted.store = reminders.Store()
    adopted.tick(at(5, 11), OLD, **STUDIO_OFF)
    for rig in (pending, adopted):
        for hour in (12, 13):
            rig.tick(at(6, hour), **STUDIO_OFF)
        assert rig.book().tasks == {}
        rig.tick(at(7), post("new", at(4)), **STUDIO_OFF)
        assert rig.book().tasks["social"].ids == ["social:new"]
    assert [t["status"] for t in adopted.api.tasks.values()] == ["done", "open"]


def test_studio_file_that_disappears_is_unread_not_off() -> None:
    ready = Item("studio:s1", "social", "Short ready to link: Ep", delay=OLD.delay)
    rig = Rig()
    for day in (1, 4):
        rig.tick(at(day), ready)
    for hour in (11, 12, 13):
        rig.tick(at(4, hour), gone={"studio"}, **STUDIO_OFF)
    assert rig.api.only()["status"] == "open"
    assert rig.store.read().unread["studio"].passes == 3
    for hour in (14, 15):  # the card itself switched off
        rig.tick(at(4, hour), **STUDIO_OFF)
    assert rig.api.only()["status"] == "done"
    never = Rig()  # it never listed anything, so its file says nothing
    never.tick(at(5), OLD, gone={"studio"}, **STUDIO_OFF)
    for hour in (11, 12):
        never.tick(at(5, hour), gone={"studio"}, **STUDIO_OFF)
    assert never.api.only()["status"] == "done"


def test_gather_tells_a_missing_studio_file_from_a_card_that_is_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setattr(admin_cards, "off_sources", set)
    monkeypatch.setattr(shorts_related, "source_path", lambda: tmp_path / "gone.json")
    for on in (True, False):
        monkeypatch.setattr(admin_cards, "is_on", lambda _card, on=on: on)
        found = asyncio.run(reminders.gather(ON, at(5)))
        assert found is not None
        assert ("studio" in found.gone) is on
        assert "studio" not in found.sure | found.unread


def test_tick_covers_only_what_was_known_before_it() -> None:
    rig = Rig()
    rig.tick(at(5), OLD)
    rig.store = reminders.Store()
    unread = {"sure": ALL - {"comments"}, "unread": {"comments"}}
    rig.tick(at(6), OLD, **unread)
    done = reminders._iso(at(6, 10, 30))
    rig.api.edit(at(6, 10, 30), status="done", completed_at=done)
    first_seen, began = comment("seen", at(4)), post("began", at(6, 10, 45))
    rig.tick(at(6, 11), OLD, first_seen, began)
    assert rig.book().ignored["social"] == [OLD.id]


def test_what_log_mode_read_does_not_count_for_on() -> None:
    rig = Rig(LOG)
    rig.tick(at(5))
    rig.cfg = ON
    rig.tick(at(5), missing={"comments"})
    assert rig.store.read().unread.keys() == {"comments"}


@pytest.mark.parametrize("answer", ["401", "half", "close refused"])
def test_failed_call_for_a_filed_task_reaches_the_job_list(
    answer: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig()
    monkeypatch.setattr(reminders, "config", lambda: ON)
    monkeypatch.setattr(reminders, "_store", rig.store)
    rig.tick(at(5), OLD)
    good = reminders.job_rows(at(5))[0]
    assert (good["state"], good["last_ok"]) == ("ok", reminders._iso(at(5)))

    async def refused(task_id: str) -> taskstore.Result:
        return taskstore.Result(ok=False, status=401, error="no", kind="client")

    async def half(task_id: str) -> taskstore.Result:
        return taskstore.Result(ok=True, status=200, data={"id": task_id})

    async def no_write(task_id: str, body: dict[str, Any]) -> tuple[None, str]:
        return None, "rejected"

    get, write = rig.api.get_task, rig.api._write_once
    if answer == "close refused":
        rig.api._write_once = no_write  # type: ignore[method-assign]
        rig.tick(at(5))
        good = reminders.job_rows(at(5))[0]
    else:
        rig.api.get_task = refused if answer == "401" else half  # type: ignore[method-assign]
    for hour in (11, 12):
        rig.tick(at(5, hour))
        row = reminders.job_rows(at(5, hour))[0]
        assert (row["state"], row["last_ok"]) == ("failed", good["last_ok"])
    assert rig.api.only()["status"] == "open"
    rig.api.get_task, rig.api._write_once = get, write  # type: ignore[method-assign]
    rig.tick(at(5, 13), OLD)
    row = reminders.job_rows(at(5, 13))[0]
    assert (row["state"], row["last_ok"]) == ("ok", reminders._iso(at(5, 13)))


class BlogRig(Rig):
    """Reminders over the real blog list of a made-up box."""

    def __init__(self) -> None:
        super().__init__()
        self.slugs = ["one"]
        self.over: dict[str, Any] = {}
        self.only: dict[str, dict[str, Any]] = {}

    def packet(self, now: datetime) -> None:
        rows = [
            blog_packet_row(slug, **self.over, **self.only.get(slug, {})) for slug in self.slugs
        ]
        body = {"version": 1, "read_at": reminders._iso(now), "videos": rows}
        videos.put_packet(json.dumps(body).encode(), now)
        for name in self.slugs:
            if "wide" in videos.detail(name)["video"]["pictures"]:
                sent = {"slug": name, "kind": "wide", "sha256": PAGE_SHA, "part": 0, "parts": 1}
                videos.put_picture(videos.PictureIn(**sent, data=b64encode(PAGE).decode()))

    def see(self, now: datetime) -> None:
        self.packet(now)
        self.tick_read(now)

    def tick_read(self, now: datetime) -> None:
        found = read_blog(now)
        sure = {"sure": ALL - found.unread, "unread": found.unread}
        kept = {"stuck": found.stuck, "answered": found.answered}
        self.tick(now, *found.items, **sure, **kept)

    def answer(self, now: datetime, answer: str = "publish", by: str = "owner") -> None:
        rev = videos.detail("one")["video"]["rev"]
        body = {"rev": rev, "answer": answer, "credits": [], "ai_voice": True, "when": "video"}
        videos.answer("one", videos.AnswerIn(**body, confirm=True), by, by, now=now)


PAGE = b"RIFF\x24\x00\x00\x00WEBPVP8 " + bytes(64)
PAGE_SHA = hashlib.sha256(PAGE).hexdigest()


def blog_packet_row(slug: str, **over: Any) -> dict[str, Any]:
    picture = {"sha256": PAGE_SHA, "bytes": len(PAGE), "w": 480, "h": 270}
    row = {
        "slug": slug,
        "video": "L1u1lLLrd9s",
        "channel": "ae",
        "title": f"Post {slug}",
        "kind": "video",
        "status": "draft",
        "date": "2027-02-05",
        "publish_at": None,
        "approvable": True,
        "hold": None,
        "page_url": "https://analyticendeavors.com/pages/posts/x.html",
        "pictures": {"wide": picture},
    }
    return row | over


@pytest.fixture
def box(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Iterator[BlogRig]:
    monkeypatch.setattr(admin_cards, "off_sources", lambda: {"social", "studio", "shorts"})
    monkeypatch.setattr(livestreams, "enabled", lambda: False)
    monkeypatch.setenv("AE_PRIVATE_CARDS", videos.CARD_ID)
    monkeypatch.setenv(videos.FILE_ENV, str(tmp_path / "videos.json"))
    monkeypatch.setenv(videos.DIR_ENV, str(tmp_path / "pics"))
    videos.reset_store()
    rig = BlogRig()
    rig.see(at(1))
    rig.see(at(4))
    assert rig.api.only()["title"] == "Blog posts: 1 to approve"
    yield rig
    videos.reset_store()


@pytest.mark.parametrize(
    "stuck",
    [
        {"hold": "no_picture"},
        {"hold": "no_picture", "pictures": {}},
        {"pictures": {}},
        {"approvable": False},
    ],
)
def test_post_that_cannot_be_answered_now_keeps_its_task_and_clock(
    box: BlogRig, stuck: dict[str, Any]
) -> None:
    first = box.store.read().clocks["blog:one"]
    box.over = stuck
    for day in (5, 6, 9):  # the day of the second notification too
        box.see(at(day))
    assert box.api.only()["status"] == "open"
    assert "write" not in box.api.calls
    assert box.store.read().clocks["blog:one"] == first
    box.over = {}
    box.see(at(10))
    assert [e.at for e in box.log("notify")] == [at(10)]
    assert len(box.api.tasks) == 1


def test_post_held_from_the_start_gets_no_task_and_no_clock(box: BlogRig) -> None:
    box.slugs, box.only = ["one", "two"], {"two": {"hold": "no_picture"}}
    box.see(at(4, 11))
    box.answer(at(4, 12))
    for day in (5, 6, 12):  # it was never in the task, so it does not hold it open
        box.see(at(day))
    assert box.api.only()["status"] == "done"
    assert "blog:two" not in box.store.read().clocks
    box.only = {}
    box.see(at(13))
    box.see(at(15))
    assert len(box.api.tasks) == 1
    box.see(at(16))
    assert len(box.api.tasks) == 2


@pytest.mark.parametrize("by", ["owner", "cohost"])
@pytest.mark.parametrize("answer", ["publish", "skip"])
def test_answer_still_on_its_way_closes_the_task(box: BlogRig, answer: str, by: str) -> None:
    box.answer(at(5), answer, by)
    box.see(at(5, 11))
    box.see(at(5, 12))
    assert box.api.only()["status"] == "done"


def test_answer_that_fails_brings_the_post_back_with_its_old_clock(box: BlogRig) -> None:
    first = box.store.read().clocks["blog:one"]
    box.answer(at(5))
    run = videos.take(at(5))
    for hour in (11, 12):
        box.see(at(5, hour))
    assert box.api.only()["status"] == "done"
    videos.finish(videos.FinishIn(id=run["id"], run=run["run"], ok=False), at(5, 13))
    box.see(at(6))
    assert [t["status"] for t in box.api.tasks.values()] == ["done", "open"]
    assert box.store.read().clocks["blog:one"] == first


def test_answer_that_fails_on_a_held_post_makes_no_task_until_it_is_ready(box: BlogRig) -> None:
    box.answer(at(5))
    run = videos.take(at(5))
    for hour in (11, 12):
        box.see(at(5, hour))
    box.over = {"hold": "no_picture"}
    box.see(at(5, 13))
    videos.finish(videos.FinishIn(id=run["id"], run=run["run"], ok=False), at(5, 13))
    for day in (6, 7):
        box.see(at(day))
    assert len(box.api.tasks) == 1
    box.over = {}
    box.see(at(8))
    assert len(box.api.tasks) == 2


def test_post_that_went_out_or_left_the_box_closes_its_task(box: BlogRig) -> None:
    box.over = {"status": "live", "approvable": False}
    for day in (5, 6):
        box.see(at(day))
    assert box.api.only()["status"] == "done"
    assert "blog:one" not in box.store.read().clocks


@pytest.mark.parametrize("unread", [False, True])
def test_held_post_survives_a_lost_state_file(box: BlogRig, unread: bool) -> None:
    box.over = {"hold": "no_picture"}
    box.store = reminders.Store()
    if unread:  # the list is a day old, then it is read
        for hour in (10, 11, 12):
            box.tick_read(at(5, hour))
            assert box.store.read().unread.keys() == {"videos"}
    for day in (5, 6, 7):
        box.see(at(day, 13))
    assert box.api.only()["status"] == "open"


def test_queued_answer_that_fails_while_held_keeps_the_task_open(box: BlogRig) -> None:
    box.slugs = ["one", "two"]
    box.see(at(4, 11))
    box.answer(at(5))  # "one"
    run = videos.take(at(5))
    box.see(at(5, 11))
    assert box.api.only()["title"] == "Blog posts: 1 to approve"
    box.only = {"one": {"hold": "no_picture"}}
    box.see(at(5, 12))
    videos.finish(videos.FinishIn(id=run["id"], run=run["run"], ok=False), at(5, 13))
    box.slugs = ["one"]  # "two" is gone
    for day in (6, 7, 8):
        box.see(at(day))
    assert box.api.only()["status"] == "open"


def test_tick_while_a_post_is_held_covers_it(box: BlogRig) -> None:
    box.over = {"hold": "no_picture"}
    box.see(at(5))
    box.api.edit(at(5, 11), status="done", completed_at=reminders._iso(at(5, 11)))
    box.see(at(5, 12))
    box.over = {}
    for day in (6, 9):
        box.see(at(day))
    assert len(box.api.tasks) == 1


def told(*slugs_goes_out: tuple[str, datetime | None]) -> tuple[Rig, list[Item]]:
    """A blog rig on the 8th: the task of the 4th has had its second notification."""
    rig = Rig()
    first = blog("one")
    for day in range(1, 9):
        rig.tick(at(day), first)
    assert [e.at for e in rig.log("notify")] == [at(8)]
    return rig, [first, *(blog(slug, goes_out) for slug, goes_out in slugs_goes_out)]


@pytest.mark.parametrize(
    ("goes_out", "again"),
    [
        (at(20), 19),  # the day before it goes out
        (at(10, 12), 9),
        (at(8, 20), 9),  # its day is today, when one already went out
        (None, 15),  # seen on the 8th, due on the 11th, four days more
    ],
)
def test_post_that_joins_after_the_second_notification_gets_its_own(
    goes_out: datetime | None, again: int
) -> None:
    rig, items = told(("two", goes_out))
    for day in range(8, 29):
        for hour in (7, 11, 12, 19):
            rig.tick(at(day, hour), *items)
    days = [e.at.astimezone(ZONE) for e in rig.log("notify")]
    assert [d.day for d in days] == [8, again]
    assert all(9 <= d.hour < 18 for d in days)
    assert len(rig.api.tasks) == 1
    assert rig.api.only()["reminder_at"] == reminders._iso(at(again, 11, 10))


def test_post_that_joined_late_and_was_answered_or_came_back_sends_nothing() -> None:
    rig, (one, two) = told(("two", at(12)))
    rig.tick(at(9), one, two)
    for day in (10, 11, 12):  # answered before its day
        rig.tick(at(day), one)
    for day in (13, 14):  # "one" leaves and comes back: it had its notification
        rig.tick(at(day), two)
    for day in range(15, 24):
        rig.tick(at(day), one)
    assert len(rig.log("notify")) == 2  # the 8th, and "two" on the 14th
    assert reminders.view(ON, rig.store)["tasks"][0]["again"]


def test_late_post_never_moves_a_date_he_set() -> None:
    rig, items = told(("two", at(12)))
    his = "2026-12-10T20:00:00Z"
    rig.api.edit(at(9), due_at=his, reminder_at=his)
    for day in range(9, 20):
        rig.tick(at(day), *items)
    assert rig.api.only()["reminder_at"] == his
    assert len(rig.log("keep")) == 1


def test_second_notification_with_a_lost_answer_covers_what_it_was_sent_for() -> None:
    rig = Rig()
    one, two = blog("one"), blog("two", at(20))
    for day in range(1, 8):
        rig.tick(at(day), one)
    write = rig.api._write_once

    async def unknown(task_id: str, body: dict[str, Any]) -> tuple[None, str]:
        await write(task_id, body)
        return None, "unknown"

    rig.api._write_once = unknown  # type: ignore[method-assign]
    rig.tick(at(8), one)
    rig.api._write_once = write  # type: ignore[method-assign]
    for day in range(8, 21):  # "two" joins before the pass that finds the write
        rig.tick(at(day, 11), one, two)
    assert [e.at for e in rig.log("notify")] == [at(8, 11), at(19, 11)]


def test_log_mode_shows_the_notification_of_a_late_post() -> None:
    rig = Rig(LOG)
    for day in range(1, 21):
        rig.tick(at(day), blog("one"), *([blog("two", at(20))] if day > 8 else []))
    assert [e.at for e in rig.log("notify")] == [at(8), at(19)]


@pytest.mark.parametrize("month", [date(2027, 3, 1), date(2026, 10, 20)])  # clocks change
def test_replayed_month_keeps_every_limit(month: date) -> None:
    rig = Rig()
    starts = datetime.combine(month, time(0), ZONE).astimezone(UTC)
    made: dict[date, int] = {}
    notified: list[datetime] = []
    now = starts

    def note_time(body: dict[str, Any]) -> None:
        if stamp := body.get("reminder_at"):
            moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            assert moment > now
            notified.append(moment.astimezone(ZONE))

    create, write = rig.api.create_task, rig.api._write_once

    async def created(body: dict[str, Any], *, task_id: str) -> taskstore.Result:
        day = now.astimezone(ZONE).date()
        made[day] = made.get(day, 0) + 1
        note_time(body)
        return await create(body, task_id=task_id)

    async def written(task_id: str, body: dict[str, Any]) -> tuple[None, str]:
        note_time(body)
        return await write(task_id, body)

    rig.api.create_task = created  # type: ignore[method-assign]
    rig.api._write_once = written  # type: ignore[method-assign]

    def after(days: float) -> datetime:
        return starts + timedelta(days=days)

    plan: list[tuple[Item, float, float]] = []  # made up: what, the day it shows, and is handled
    for n in range(8):  # late posts, in two runs with a quiet gap
        first = n * 1.3 + (14 if n > 3 else 0)
        plan.append((post(f"p{n}", after(first)), first, first + 7 + n % 3))
    for n, video in enumerate("vwx"):
        item = short(after(n * 6.4))
        item.id, item.group = f"shorts:{video}:c1", f"shorts:{video}"
        plan.append((item, n * 6.4, n * 6.4 + 3 + 4 * (n % 2)))
    for n in range(4):
        airs = month + timedelta(days=9 + 7 * n)
        plan.append((guest(airs, f"ae-{n}"), 0, 3 + 5 * n))
        begins = datetime.combine(airs - timedelta(days=7), time(0), ZONE).astimezone(UTC)
        again = airs - timedelta(days=2)
        group = f"tasks:ae-{n}"
        stream = Item(f"task:ae-{n}:t", group, "T", deadline=airs, start=begins, again_on=again)
        plan.append((stream, 2 + 7 * n, 8.5 + 7 * n))
    for n in range(6):
        goes_out = after(5 * n + 6.2) if n % 3 else None
        plan.append((blog(f"b{n}", goes_out), 5 * n + 0.4, 5 * n + 5 + n % 2))

    ticked = 0
    while now < after(31):
        day = (now - starts) / timedelta(days=1)
        rig.tick(now, *(item for item, shows, handled in plan if shows <= day < handled))
        still = [t for t in rig.api.tasks.values() if t["status"] == "open"]
        groups = [reminders._KEY.findall(t["notes"])[0] for t in still]
        assert len(groups) == len(set(groups))
        if still and day > 10 + 9 * ticked:  # now and then he ticks one himself
            still[0].update(status="done", completed_at=reminders._iso(now))
            ticked += 1
        now += timedelta(minutes=65)  # drifts over the edges of the hours

    assert max(made.values()) == reminders.DAILY_LIMIT
    assert sum(made.values()) == len(rig.api.tasks) > 10
    assert len(notified) > len(rig.api.tasks)  # some second notifications went out
    assert all(time(9) <= moment.time() <= time(18) for moment in notified)
    assert len({moment.utcoffset() for moment in notified}) == 2  # both sides of the change


# ── the job list of the Videos place ────────────────────────────────────────


@pytest.mark.parametrize(
    ("state", "shown", "effect"),
    [
        ({"last_run": at(5), "last_ok": at(5)}, "ok", ""),
        ({}, "unknown", ""),
        (
            {"last_run": at(5), "last_ok": at(4), "error": "Could not file."},
            "failed",
            "Could not file.",
        ),
        ({"last_run": at(5) - timedelta(minutes=31)}, "failed", "No waiting item becomes"),
        (
            {
                "last_run": at(5),
                "unread": {
                    s: reminders.Unread(since=at(4, 15), passes=2) for s in ("videos", "comments")
                },
            },
            "late",
            "Paused since Fri Dec 4, 15:00. Not read: Comments, Blog posts",
        ),
        (
            {
                "last_run": at(5),
                "last_ok": at(5),
                "unread": {"videos": {"since": at(5), "passes": 1}},
            },
            "ok",
            "",
        ),
    ],
)
async def test_job_list_says_how_reminders_are(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    state: dict[str, Any],
    shown: str,
    effect: str,
) -> None:
    store = reminders.Store()
    store.write(reminders.State(**state))
    monkeypatch.setattr(reminders, "_store", store)
    monkeypatch.setenv("AE_REMINDERS", "log")
    monkeypatch.setenv("AE_REMINDERS_OWNER", "owner")
    monkeypatch.setenv("AE_TASK_STORE_TZ", "America/Los_Angeles")
    (row,) = reminders.job_rows(at(5, 10, 1))
    assert row["state"] == shown
    assert row["effect"].startswith(effect) and bool(row["effect"]) == bool(effect)
    good = state.get("last_ok")
    assert row["last_ok"] == (reminders._iso(good) if good else None)
    assert video_checks.Job.model_validate(row).model_dump(mode="json") == row  # no new field

    monkeypatch.setenv("AE_PRIVATE_CARDS", videos.CARD_ID)
    listed = (await client.get("/v1/ae/videos/checks/jobs")).json()["jobs"]
    assert [j["id"] for j in listed] == ["reminders"]
    monkeypatch.setenv("AE_REMINDERS", "off")
    assert (await client.get("/v1/ae/videos/checks/jobs")).json() == {"jobs": []}


def test_job_list_shows_an_unreadable_state_file_as_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    path = tmp_path / "r.json"
    path.write_text("{not json")
    monkeypatch.setattr(reminders, "_store", reminders.Store(path))
    monkeypatch.setenv("AE_REMINDERS", "on")
    monkeypatch.setenv("AE_REMINDERS_OWNER", "owner")
    monkeypatch.setenv("AE_TASK_STORE_TZ", "America/Los_Angeles")
    (row,) = reminders.job_rows(at(5))
    assert row["state"] == "failed" and "cannot be read" in row["effect"]
    video_checks.Job.model_validate(row)
