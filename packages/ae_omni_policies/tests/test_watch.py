"""watch: the session checks, the family fold, host findings and the watcher's notes."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from omnigent.server.routes._sessions.common import _session_status_cache
from test_master_alerts import KEY, SAT, World

from ae_omni_policies import (
    admin_cards,
    attention,
    families,
    github,
    labels,
    master_alerts,
    master_chat,
    master_notes,
    watch,
    watch_fix,
    watch_host,
    watch_rules,
)
from ae_omni_policies import router as router_module

HOUR = 3600
REAL_READ_PULLS = watch._read_pulls
LEAD, KID, OTHER_KID, SIDE, SOURCE = ("1" * 32, "2" * 32, "3" * 32, "4" * 32, "5" * 32)


def session(sid: str, *, status: str | None = None, **extra: Any) -> Any:
    held = {labels.STATUS: status} if status else {}
    held.update(extra.pop("labels", {}))
    fields: dict[str, Any] = {
        "id": sid,
        "title": f"title {sid[0]}",
        "task_summary": "",
        "labels": held,
        "live_status": "idle",
        "archived": False,
        "updated_at": SAT.timestamp() - 600,
        "created_at": SAT.timestamp() - 90 * HOUR,
        "runner_id": "r1",
        "host_id": "h1",
        "pending_elicitation_count": 0,
        "parent_conversation_id": None,
        "kind": "default",
        "workspace": None,
    }
    fields.update(extra)
    return SimpleNamespace(**fields)


def helper(sid: str, lead: str = LEAD, **extra: Any) -> Any:
    return session(sid, labels={labels.ORCH: lead}, **extra)


class Watched(World):
    """The alerts' world, with items, a pull request reader and a permission-free store."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(tmp_path, monkeypatch)
        self.item_at: dict[str, float] = {}
        self.gone: dict[str, Any] = {}
        self.pr: dict[str, str] = {}
        self.pr_reads: list[list[str]] = []
        self.tmp = tmp_path
        monkeypatch.setenv("AE_WATCH_RULES_FILE", str(tmp_path / "rules.json"))
        monkeypatch.setenv("AE_WATCH_HOST_FILE", str(tmp_path / "host.json"))
        watch.reset()
        monkeypatch.setattr(
            "omnigent.runtime.get_conversation_store",
            lambda: SimpleNamespace(get_conversation=self._get, list_items=self._items),
        )
        monkeypatch.setattr(families.Resolver, "_owner", lambda resolver, conv: "")
        monkeypatch.setattr(families.Resolver, "readable", lambda resolver, conv: True)
        monkeypatch.setattr(
            watch.deploy_wrapup,
            "session_state",
            lambda c: "busy" if c.live_status in ("running", "waiting") else "idle",
        )

        async def read_pulls(due: list[tuple[Any, float]], ts: float) -> None:
            self.pr_reads.append([c.id for c, _ in due])
            for conv, newest in due:
                watch._pulls[conv.id] = (ts, newest, self.pr.get(conv.id, watch.NOT_MERGED))

        monkeypatch.setattr(watch, "_read_pulls", read_pulls)

    def _get(self, sid: str) -> Any:
        if sid == "conv_m":
            return session("conv_m", host_id="h-master", created_at=self.now.timestamp() - 86_400)
        found = next((r for r in self.rows if r.id == sid), None)
        return found or self.gone.get(sid)

    def _items(self, sid: str, **_: Any) -> Any:
        at = self.item_at.get(sid, SAT.timestamp() - 3 * HOUR)
        return SimpleNamespace(data=[SimpleNamespace(created_at=at)])

    async def found(self, since: dict[str, float] | None = None) -> watch.Collected:
        return await watch.collect(
            KEY,
            self.rows,
            self.now,
            master_notes.ZoneInfo("UTC"),
            host_id="h-master",
            since=since or {},
            live=True,
        )

    async def kinds(self, since: dict[str, float] | None = None) -> dict[str, str]:
        return {f.session_id or f.id: f.kind for f in (await self.found(since)).findings}

    def rules(self, **extra: Any) -> None:
        body = {"version": 1, "users": [KEY], **extra}
        (self.tmp / "rules.json").write_text(json.dumps(body))


@pytest.fixture()
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Watched:
    return Watched(tmp_path, monkeypatch)


# ── check 2: a finished helper left open ───────────────────────────────────


async def test_an_idle_helper_with_merged_pull_requests_is_found(world: Watched) -> None:
    world.rows = [session(LEAD), helper(KID)]
    assert await world.kinds() == {}
    watch.reset()
    world.pr[KID] = watch.MERGED
    assert await world.kinds() == {KID: watch.FINISHED_CHILD}


@pytest.mark.parametrize(
    "change",
    [
        {"status": "reference"},
        {"status": "parked"},
        {"live_status": "running"},
        {"pending_elicitation_count": 1},
        {"archived": True},
    ],
)
async def test_a_helper_that_is_not_idle_and_open_is_not(
    world: Watched, change: dict[str, Any]
) -> None:
    kid = helper(KID)
    status = change.pop("status", None)
    if status:
        kid.labels[labels.STATUS] = status
    vars(kid).update(change)
    world.rows = [session(LEAD), kid]
    world.pr[KID] = watch.MERGED
    world.item_at[KID] = world.now.timestamp() - 600 - (3 * HOUR if status else 0)
    assert watch.FINISHED_CHILD not in (await world.kinds()).values()


async def test_a_helper_wrote_recently_so_it_is_left(world: Watched) -> None:
    world.rows = [session(LEAD), helper(KID)]
    world.pr[KID] = watch.MERGED
    world.item_at[KID] = world.now.timestamp() - HOUR
    assert await world.kinds() == {}


async def test_a_lead_in_reference_counts_after_two_hours(world: Watched) -> None:
    world.rows = [session(LEAD, status="reference"), helper(KID)]
    first = await world.found()
    assert first.findings == []
    world.now += timedelta(hours=2)
    assert await world.kinds(first.since) == {KID: watch.FINISHED_CHILD}


async def test_an_archived_lead_makes_an_orphan_that_is_found(world: Watched) -> None:
    world.rows = [helper(KID)]
    world.gone[LEAD] = session(LEAD, archived=True)
    assert await world.kinds() == {KID: watch.FINISHED_CHILD}


async def test_pull_requests_are_read_every_15_minutes_and_merged_is_final(
    world: Watched,
) -> None:
    world.rows = [session(LEAD), helper(KID)]
    world.pr[KID] = watch.UNKNOWN
    assert (await world.found()).findings == []  # unknown is never "merged"
    world.now += timedelta(minutes=5)
    await world.found()
    world.pr[KID] = watch.MERGED
    world.now += timedelta(minutes=11)
    await world.found()
    world.now += timedelta(hours=1)
    await world.found()
    assert len(world.pr_reads) == 2


async def test_unread_pull_requests_are_unknown_not_unmerged(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.undo()
    watch.reset()
    monkeypatch.setattr(
        github.GitHubSettings, "from_env", classmethod(lambda cls: SimpleNamespace(configured=0))
    )
    await watch._read_pulls([(helper(KID), 1.0)], 2.0)
    assert watch._pulls[KID][2] == watch.UNKNOWN


# ── checks 3 to 5 ──────────────────────────────────────────────────────────


async def test_a_side_chat_on_an_archived_chat_after_a_day(world: Watched) -> None:
    side = session(
        SIDE,
        labels={watch.SIDE_CHAT_LABEL: "1", watch.SIDE_CHAT_SOURCE_LABEL: SOURCE},
    )
    world.rows = [side]
    world.gone[SOURCE] = session(SOURCE)
    assert (await world.found()).since == {}
    world.gone[SOURCE].archived = True
    first = await world.found()
    assert first.findings == []
    world.now += timedelta(hours=24)
    assert await world.kinds(first.since) == {SIDE: watch.SIDE_CHAT}
    del world.gone[SOURCE]
    assert await world.kinds(first.since) == {SIDE: watch.SIDE_CHAT}


@pytest.mark.parametrize(
    ("hours", "extra", "kind"),
    [
        (3, {"live_status": "running"}, watch.SILENT),
        (1, {"live_status": "running"}, None),
        (3, {"live_status": "running", "pending_elicitation_count": 1}, None),
        # The turn ended and a background agent still runs.
        (3, {"live_status": "waiting"}, None),
        # Only a background shell: no turn runs.
        (3, {"live_status": "idle"}, None),
        (25, {"status": "working"}, watch.STALE_STATUS),
        (25, {"status": "blocked"}, watch.STALE_STATUS),
        (23, {"status": "blocked"}, None),
        (25, {"status": "blocked", "pending_elicitation_count": 1}, None),
        (25, {"status": "blocked", "labels": {labels.GATE: "open"}}, None),
        (25, {"status": "review"}, None),
    ],
)
async def test_silent_and_stale(
    world: Watched, hours: int, extra: dict[str, Any], kind: str | None
) -> None:
    world.rows = [session(LEAD, **extra)]
    world.item_at[LEAD] = world.now.timestamp() - hours * HOUR
    assert await world.kinds() == ({LEAD: kind} if kind else {})


async def test_no_rules_file_means_sessions_only(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the Admin Center was read with no rules file")

    monkeypatch.setattr(attention, "read_one", never)
    host_post(world)
    world.hosts.away.add("h-master")
    found = await world.found()
    assert (found.findings, found.sources, found.rules) == ([], {watch.SESSIONS}, "none")


# ── the brief's rows ───────────────────────────────────────────────────────


async def test_one_row_per_family_with_the_lead_linked(world: Watched) -> None:
    world.rows = [session(LEAD), helper(KID), helper(OTHER_KID)]
    world.pr.update({KID: watch.MERGED, OTHER_KID: watch.MERGED})
    rows, more = watch.needs_look(await world.found(), world.rows)
    assert (len(rows), more) == (1, 0)
    assert rows[0]["family"] == {"id": LEAD, "title": "title 1"}
    assert rows[0]["url"] == f"https://box.test/c/{LEAD}"
    assert rows[0]["line"] == (
        "`title 1`: helper `title 2` is still open and its pull requests are merged. "
        f"And 1 more in this family. [Open it](https://box.test/c/{LEAD})"
    )


async def test_an_orphan_is_its_own_row_with_its_tag(world: Watched) -> None:
    world.rows = [helper(KID)]
    world.gone[LEAD] = session(LEAD, archived=True)
    rows, _ = watch.needs_look(await world.found(), world.rows)
    assert rows[0]["family"]["id"] == KID
    assert rows[0]["line"].startswith("`title 2` (its lead is archived) is still open")


# ── host findings ──────────────────────────────────────────────────────────

HOST_RULE = {
    "example-host-kind": {
        "deliver": "brief",
        "text": "{repo}: {count} items",
        "needs_no_live_session": True,
    }
}


def host_post(world: Watched, age_h: float = 0, path: str = "/home/user/repo") -> None:
    fields = {"repo": "sample", "count": 2, "path": path}
    entry = {"id": "x", "kind": "example-host-kind", "fp": "f", "fields": fields}
    watch_host.put(
        KEY,
        {"scan_at": 1, "git_at": None, "findings": [entry]},
        {"example-host-kind"},
        world.now.timestamp() - age_h * HOUR,
    )


async def test_a_host_finding_reads_in_the_rules_own_sentence(world: Watched) -> None:
    world.rules(host_kinds=HOST_RULE)
    host_post(world)
    found = await world.found()
    assert [f.line for f in found.findings] == ["`sample`: 2 items"]


async def test_a_live_session_inside_the_path_hides_it_by_whole_folders(
    world: Watched,
) -> None:
    world.rules(host_kinds=HOST_RULE)
    host_post(world)
    world.rows = [session(LEAD, workspace="/home/user/repo/sub")]
    assert (await world.found()).findings == []
    world.rows = [session(LEAD, workspace="/home/user/repository")]
    assert len((await world.found()).findings) == 1


async def test_old_host_findings_say_so_then_drop_and_silence_is_named(
    world: Watched,
) -> None:
    world.rules(host_kinds=HOST_RULE)
    host_post(world, age_h=2.5)
    found = await world.found()
    assert found.findings[0].line.endswith("(as of 09:30)")
    assert watch.RELAY in found.unknown
    host_post(world, age_h=27)
    assert [f.line for f in (await world.found()).findings] == [
        "The box watcher has not reported since 09:00."
    ]


async def test_the_host_is_offline_only_after_the_rules_minutes(world: Watched) -> None:
    world.rules(hosts={"offline_minutes": 10})
    world.hosts.away.add("h-master")
    first = await world.found()
    assert first.findings == []
    assert watch.OFFLINE in first.unknown
    world.now += timedelta(minutes=10)
    assert [f.topic for f in (await world.found()).findings] == ["host"]
    world.hosts.away.clear()
    assert (await world.found()).findings == []


# ── the watcher's notes ────────────────────────────────────────────────────


def box(
    monkeypatch: pytest.MonkeyPatch,
    items: dict[str, str],
    state: dict[str, bool],
    topic: str = "disk",
) -> None:
    async def forwarded(rules: Any, login: Any, now: Any, url: Any) -> Any:
        found = [
            watch_rules.Finding(i, "mount", "box", fp, f"`{i}`", topic=topic)
            for i, fp in items.items()
        ]
        return found, {"box"}, {"box"} if state.get("unknown") else set()

    monkeypatch.setattr(watch_rules, "forwarded", forwarded)


async def test_first_run_clear_and_notify_again(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    items, state = {"box:old": "1"}, {}
    box(monkeypatch, items, state)
    world.rules()
    await world.tick(2)
    assert world.notes == []  # first run records and posts nothing
    items["box:new"] = "1"
    world.answers = [(202, json.dumps({"queued": False, "item_id": "item_1"}))]
    await world.tick(6)
    assert len(world.notes) == 1
    assert "Disk or memory needs a look: `box:new`" in world.notes[0]
    assert "box:old" not in world.notes[0]
    assert "\n" not in world.notes[0] and "Server note" not in world.notes[0]
    assert not world.row().get("cards")
    await world.tick(10)
    assert len(world.notes) == 1  # once per fingerprint
    kept = dict(items)
    items.clear()
    state["unknown"] = True
    await world.tick(6)
    assert set(world.row()["watch"]["notified"]) == set(kept)  # unknown prunes nothing
    state["unknown"] = False
    await world.tick(6)
    assert world.row()["watch"]["notified"] == {}
    items["box:new"] = "1"
    await world.tick(6)
    assert len(world.notes) == 1  # named less than 6 hours ago
    world.now += timedelta(hours=6)
    await world.tick(1)
    assert len(world.notes) == 2


async def test_a_failed_unit_still_posts_one_line(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    items: dict[str, str] = {}
    box(monkeypatch, items, {}, topic="unit")
    world.rules()
    await world.tick(2)
    items["box:ae-thing.service"] = "1"
    items["box:ae-other.service"] = "1"
    await world.tick(6)
    (note,) = world.notes
    assert note.startswith("A unit failed: `box:ae-")
    assert "\n" not in note and "Server note" not in note
    assert "And 1 more need a look." in note


async def test_the_hourly_limit_is_shared_with_the_other_notes(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    items: dict[str, str] = {}
    box(monkeypatch, items, {})
    world.rules()
    await world.tick(1)
    row = world.row()
    row["sent"] = [world.now.timestamp()] * master_alerts.PER_HOUR
    world.seed(**row)
    items["box:new"] = "1"
    await world.tick(6)
    assert world.notes == []
    world.now += timedelta(hours=1)
    await world.tick(1)
    assert len(world.notes) == 1


async def test_a_refused_note_is_tried_three_times(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    items: dict[str, str] = {}
    box(monkeypatch, items, {})
    world.rules()
    await world.tick(1)
    items["box:new"] = "1"
    world.answers = [(500, "no")] * 3
    await world.tick(60)
    assert len(world.notes) == 3
    assert world.row()["note_at"] is None


@pytest.mark.parametrize("shown", [True, False, "muted"])
async def test_a_night_finding_is_marked_only_when_the_brief_shows_it(
    world: Watched, monkeypatch: pytest.MonkeyPatch, shown: bool
) -> None:
    items: dict[str, str] = {}
    box(monkeypatch, items, {})
    world.rules()
    world.brief_at = "08:00"
    monday = SAT + timedelta(days=2)
    world.now = monday.replace(hour=1)
    world.seed(brief_date=monday.date().isoformat(), brief_result="skipped: chat busy")
    await world.tick(1)
    items["box:new"] = "1"
    await world.tick(6)
    assert world.notes == []  # the night waits for the brief
    if shown is False:
        monkeypatch.setattr(watch, "needs_look", lambda found, rows: ([], 1))
    if shown == "muted":  # the brief leaves muted rows out, so it did not show this one

        def all_muted(found: Any, key: str, now: float) -> Any:
            found.findings = []  # emptying a shared object would lose the note too
            return found

        monkeypatch.setattr(watch_fix, "unmuted", all_muted)
    row = world.row()
    row.update(brief_result="posted")
    world.seed(**row)
    world.now = monday.replace(hour=9)
    await world.tick(1)
    assert len(world.notes) == (0 if shown is True else 1)
    assert "box:new" in world.row()["watch"]["notified"]


async def test_notes_off_still_keeps_first_sightings(world: Watched) -> None:
    world.alerts_on = False
    world.rows = [session(LEAD, status="reference"), helper(KID)]
    await world.tick(1)
    assert f"leadref:{LEAD}" in world.row()["watch"]["since"]
    assert world.notes == []


async def test_the_route_answers_the_callers_own_rows_and_writes_nothing(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[Any] = []
    monkeypatch.setattr(
        watch.sessions,
        "list_every_top_level",
        lambda **kw: (asked.append(kw.get("owned_by")) or world.rows, False),
    )

    async def find_master(user: Any) -> str:
        return "conv_m"

    monkeypatch.setattr(router_module, "_find_master", find_master)
    monkeypatch.setattr(router_module, "_permission_store", lambda: None)
    monkeypatch.setattr(
        router_module,
        "get_conversation_store",
        lambda: SimpleNamespace(get_conversation=world._get),
    )
    router_module._WATCH_VIEW.clear()
    world.rows = [session(LEAD, live_status="running")]
    world.item_at[LEAD] = 0.0
    answer = await router_module.master_chat_watch(KEY)
    assert asked == [KEY]
    assert [row["kind"] for row in answer["rows"]] == [watch.SILENT]
    assert set(answer["rows"][0]) == {"kind", "family", "line", "url"}
    assert (answer["more"], answer["relay_at"], answer["rules"]) == (0, None, "none")
    world.rows = []
    assert await router_module.master_chat_watch(KEY) == answer  # 5 s cache
    assert not world.path.exists()


async def test_stopped_sessions_are_rows_and_urgent_rows_come_first(world: Watched) -> None:
    stopped = session(OTHER_KID, live_status="failed")
    quiet = session(LEAD, live_status="running")
    world.rows = [quiet, stopped]
    rows, _ = watch.needs_look(await world.found(), world.rows)
    assert [row["kind"] for row in rows] == [watch.STOPPED, watch.SILENT]


# ── fix round 1 ────────────────────────────────────────────────────────────


async def test_the_status_cache_saying_waiting_is_not_silent(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.rows = [session(LEAD, live_status="running")]
    monkeypatch.setitem(_session_status_cache, LEAD, "waiting")
    assert await world.kinds() == {}
    monkeypatch.setitem(_session_status_cache, LEAD, "running")
    assert await world.kinds() == {LEAD: watch.SILENT}


async def test_a_registry_error_keeps_the_outage_and_its_mark(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.rules(hosts={"offline_minutes": 10})
    await world.tick(1)
    world.hosts.away.add("h-master")
    await world.tick(20)
    assert len(world.notes) == 1

    def broken(host_id: str) -> Any:
        raise RuntimeError("no registry")

    with monkeypatch.context() as patched:
        patched.setattr(world.hosts, "get", broken)
        await world.tick(6)
        found = await world.found()
        assert [f.id for f in found.findings if f.topic] == ["offline:h-master"]
        assert watch.OFFLINE in found.unknown
        assert "offline:h-master" in world.row()["watch"]["notified"]
    world.hosts.away.clear()
    await world.tick(6)
    assert world.row()["watch"]["notified"] == {}
    assert len(world.notes) == 1


def read_as(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str | None]]:
    """Stand in for the Admin Center's readers: one item each, remembering who asked."""
    asked: list[tuple[str, str | None]] = []

    async def read_one(source: str, now: Any, login: str | None = None, **_: Any) -> Any:
        asked.append((source, login))
        item = {"id": f"{source}:a", "kind": "mount", "title": "A", "meta": "", "state": {}}
        return attention.Reading(source, items=[item])

    monkeypatch.setattr(attention, "read_one", read_one)
    return asked


FORWARD_BOX = [{"source": "box", "kinds": ["mount"], "deliver": "brief"}]


async def test_a_forward_rule_is_read_with_its_card_off(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    read_as(monkeypatch)
    monkeypatch.setattr(admin_cards, "off_sources", lambda *a, **kw: set(attention.SOURCES))
    world.rules(forward=FORWARD_BOX)
    assert [f.id for f in (await world.found()).findings] == ["box:a"]


async def test_a_single_user_install_reads_git_mine_as_the_local_login(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = read_as(monkeypatch)
    key = master_chat.SINGLE_USER_KEY
    body = {
        "version": 1,
        "users": [key],
        "forward": [{"source": "git-mine", "kinds": ["mount"], "deliver": "brief"}],
    }
    (world.tmp / "rules.json").write_text(json.dumps(body))
    await watch.collect(
        key, [], world.now, master_notes.ZoneInfo("UTC"), host_id=None, since={}, live=False
    )
    assert asked == [("git-mine", "local")]


async def test_a_waiting_helper_gets_one_finding(world: Watched) -> None:
    world.rows = [session(LEAD), helper(KID)]
    world.rows[1].labels[labels.STATUS] = "working"
    world.item_at[KID] = world.now.timestamp() - 25 * HOUR
    assert [f.kind for f in (await world.found()).findings] == [watch.STALE_STATUS]
    watch.reset()
    world.pr[KID] = watch.MERGED
    assert [f.kind for f in (await world.found()).findings] == [watch.FINISHED_CHILD]


async def test_a_source_unknown_on_its_first_pass_still_notifies_later(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    items: dict[str, str] = {}
    state = {"unknown": True}
    box(monkeypatch, items, state)
    world.rules()
    await world.tick(2)
    items["box:new"] = "1"
    state["unknown"] = False
    await world.tick(6)
    assert len(world.notes) == 1


async def test_with_no_github_app_old_first_sightings_are_still_pruned(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(watch, "_read_pulls", REAL_READ_PULLS)
    monkeypatch.setattr(
        github.GitHubSettings, "from_env", classmethod(lambda cls: SimpleNamespace(configured=0))
    )
    world.rows = [session(LEAD), helper(KID)]
    stale = {"leadref:gone": 1.0, "side:gone": 1.0}
    world.seed(watch={"since": stale})
    await world.tick(2)
    assert world.row()["watch"]["since"] == {}


async def test_off_skips_the_watcher_note_and_leaving_off_does_not_send_it(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import master_chat

    items: dict[str, str] = {"box:old": "1"}
    box(monkeypatch, items, {})
    world.rules()
    await world.tick(2)
    master_chat.store().set_mode(KEY, "off")
    items["box:new"] = "1"
    await world.tick(6)
    assert world.notes == []
    assert "box:new" in world.row()["watch"]["notified"]  # skipped, not queued
    master_chat.store().set_mode(KEY, "ask")
    await world.tick(6)
    assert world.notes == []
    items["box:newer"] = "1"  # Ask first: the next finding posts again
    await world.tick(6)
    assert len(world.notes) == 1 and "box:newer" in world.notes[0]


async def test_off_marks_a_watcher_finding_even_when_the_hour_is_full(
    world: Watched, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import master_alerts, master_chat

    items: dict[str, str] = {"box:old": "1"}
    box(monkeypatch, items, {})
    world.rules()
    await world.tick(2)
    master_chat.store().set_mode(KEY, "off")
    data = json.loads(world.path.read_text())
    data["users"][KEY]["sent"] = [world.now.timestamp()] * master_alerts.PER_HOUR
    world.path.write_text(json.dumps(data))
    items["box:new"] = "1"
    await world.tick(6)
    assert world.notes == [] and "box:new" in world.row()["watch"]["notified"]
    master_chat.store().set_mode(KEY, "ask")
    await world.tick(61)  # past the hour
    assert world.notes == []
