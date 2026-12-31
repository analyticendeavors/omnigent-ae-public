"""The watcher's fix list: what it offers, and what a tick may and may not do (2026-11-30)."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from omnigent.runtime import get_conversation_store, pending_elicitations
from omnigent.server.auth import LEVEL_OWNER, LEVEL_READ
from tests.server.helpers import create_test_session

from ae_omni_policies import (
    browser_click,
    deploy_wrapup,
    labels,
    master_chat,
    owner_confirm,
    relay,
    sessions,
    walk_run,
    watch,
    watch_fix,
    watch_host,
)
from ae_omni_policies import router as router_module

KEY = master_chat.SINGLE_USER_KEY
PATH = "/home/user/trees/sample"
BRANCH_SHA, TREE_SHA = "a" * 40, "b" * 40
RULES = {
    "version": 1,
    "users": [KEY, "me"],
    "host_kinds": {
        "example-branches": {
            "deliver": "brief",
            "text": "{repo}: can go {names}",
            "needs_no_live_session": False,
            "fix": {"label": "Delete them", "ticked": True},
        },
        "example-tree": {
            "deliver": "brief",
            "text": "{repo}: folder of {name}",
            "needs_no_live_session": True,
            "fix": {"label": "Remove it", "ticked": False},
        },
        "example-look": {
            "deliver": "brief",
            "text": "{repo}: unsent work on {name}",
            "needs_no_live_session": False,
        },
    },
}


def finding(ident: str, kind: str, **fields: Any) -> dict[str, Any]:
    fp = watch_host.fingerprint(kind, fields)
    return {"id": ident, "kind": kind, "fp": fp, "fields": fields}


BRANCHES = finding(
    "branches:sample",
    "example-branches",
    repo="sample",
    names=["topic/one"],
    tips=[BRANCH_SHA],
    count=1,
    age_h=50,
)
TREE = finding(
    "tree:sample",
    "example-tree",
    repo="sample",
    name="topic/two",
    tips=[TREE_SHA],
    path=PATH,
    age_h=40,
)
LOOK = finding("look:sample", "example-look", repo="sample", name="topic/three", age_h=90)


@pytest.fixture(autouse=True)
def _world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps(RULES))
    monkeypatch.setenv("AE_WATCH_RULES_FILE", str(rules))
    monkeypatch.setenv(watch_host.HOST_FILE_ENV, str(tmp_path / "host.json"))
    monkeypatch.setenv(watch_host.ORDERS_FILE_ENV, str(tmp_path / "orders.json"))
    monkeypatch.setenv(watch_fix.AUDIT_FILE_ENV, str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(relay, "PICK_WAIT_S", 0)
    router_module._owner_identity._permissions = None
    owner_confirm.reset()
    watch.reset()
    pending_elicitations.reset_for_tests()
    yield tmp_path
    owner_confirm.reset()
    watch.reset()
    pending_elicitations.reset_for_tests()


def post(*findings: dict[str, Any], key: str = KEY, age_s: float = 0) -> None:
    body = {"scan_at": 1, "git_at": None, "findings": list(findings), "results": []}
    watch_host.put(key, body, set(RULES["host_kinds"]), time.time() - age_s)


class World:
    """The master chat, one side chat whose source is gone, and the patches made."""

    def __init__(self) -> None:
        self.master = ""
        self.side = ""
        self.patched: list[str] = []
        self.since: dict[str, float] = {}

    async def read(self) -> tuple[watch.Collected, list[Any], bool]:
        rows, truncated = sessions.list_every_top_level()
        found = await watch.collect(
            KEY,
            rows,
            datetime.now(UTC),
            ZoneInfo("UTC"),
            host_id=None,
            since=self.since,
            live=False,
        )
        return found, rows, truncated

    async def patch(self, session_id: str) -> tuple[int, str]:
        self.patched.append(session_id)
        return 200, ""

    async def prepare(self, who: str | None = None, store: Any = None) -> dict[str, Any]:
        status, answer = await watch_fix.prepare(who or KEY, who, store, self.read)
        assert status == 200, answer
        return answer

    async def apply(
        self, answer: dict[str, Any], who: str | None = None, store: Any = None
    ) -> tuple[int, dict[str, Any]]:
        return await watch_fix.apply(
            who or KEY, who, store, answer["ticket"], self.read, self.patch
        )

    def click(self, answer: dict[str, Any], choice: str = watch_fix.FIX, *ticked: str) -> None:
        keys = [k for k in answer["schema"]["properties"] if k != "choice"]
        picks = {k: self.key_of(answer, ticked, k) for k in keys}
        verdict = {"action": "accept", "content": {"choice": choice, **picks}}
        self.answer(answer, verdict, browser=True)

    def answer(self, answer: dict[str, Any], verdict: dict[str, Any], *, browser: bool) -> None:
        ticket = owner_confirm._tickets[answer["ticket"]]
        who = (ticket.user, self.master, "e1") if browser else None
        token = browser_click.came_from_browser.set(who)
        try:
            owner_confirm.record(
                self.master,
                verdict,
                {"params": {"message": answer["message"], "requestedSchema": answer["schema"]}},
                "e1",
            )
        finally:
            browser_click.came_from_browser.reset(token)

    def key_of(self, answer: dict[str, Any], ticked: tuple[str, ...], key: str) -> bool:
        row = next(r for r in rows_of(answer) if r["key"] == key)
        return any(word in row["subject"] for word in ticked)


def rows_of(answer: dict[str, Any]) -> list[dict[str, Any]]:
    return answer["schema"]["x-ae-card"]["rows"]


async def build(client: httpx.AsyncClient, key: str = KEY) -> World:
    world = World()
    made = await create_test_session(
        client, title="Master chat", labels={labels.STATUS: labels.REFERENCE}
    )
    world.master = made["id"]
    master_chat.store().set(key, world.master)
    side = await create_test_session(client, title="Side talk")
    world.side = side["id"]
    # The source label is server-internal: only the store writes it. Its chat does not exist.
    get_conversation_store().set_labels(
        world.side, {watch.SIDE_CHAT_LABEL: "1", watch.SIDE_CHAT_SOURCE_LABEL: "f" * 32}
    )
    world.since = {f"side:{world.side}": time.time() - 25 * 3600}
    return world


def audit_lines(folder: Path) -> list[dict[str, Any]]:
    path = folder / "audit.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


async def test_the_list_ticks_what_the_rules_say_and_gives_no_fix_no_tick(
    client: httpx.AsyncClient,
) -> None:
    world = await build(client)
    post(BRANCHES, TREE, LOOK)
    answer = await world.prepare()
    rows = rows_of(answer)
    # Oldest first: the unsent work (90 h), the branches (50 h), the folder (40 h), the chat.
    assert [r["fix"] for r in rows] == [None, "host", "host", "close_side"]
    assert [r["ticked"] for r in rows] == [False, True, False, True]
    assert [r["key"] for r in rows] == ["f1", "f2", "f3", "f4"]
    assert sorted(answer["schema"]["properties"]) == ["choice", "f2", "f3", "f4"]
    assert "3 fixes offered" in answer["message"] and PATH not in json.dumps(answer["schema"])
    ticket = owner_confirm.get(answer["ticket"], watch_fix.KIND, KEY)
    assert ticket is not None and "f1" not in ticket.data["rows"]


async def test_nothing_to_fix_opens_no_ticket(client: httpx.AsyncClient) -> None:
    world = await build(client)
    world.since = {}
    post(LOOK)
    assert await world.prepare() == {"rows": 0, "more": 0}
    assert owner_confirm._tickets == {}


async def test_only_ticked_rows_run_once_and_each_is_audited(
    client: httpx.AsyncClient, _world: Path
) -> None:
    world = await build(client)
    post(BRANCHES, TREE)
    answer = await world.prepare()
    world.click(answer, watch_fix.FIX, "can go", "Side talk")
    status, out = await world.apply(answer)
    assert status == 200
    assert world.patched == [world.side]
    assert [e["title"] for e in out["queued"]] == ["sample: can go topic/one"]
    assert [e["title"] for e in out["left"]] == ["sample: folder of topic/two"]
    # After the ticket: a second call does nothing.
    status, _ = await world.apply(answer)
    assert status == 409 and world.patched == [world.side]
    lines = audit_lines(_world)
    assert sorted(x["outcome"] for x in lines) == ["done", "queued"]
    by_outcome = {x["outcome"]: x for x in lines}
    assert by_outcome["done"]["target"] == world.side
    assert by_outcome["done"]["undo"] == watch_fix.SESSION_UNDO
    assert by_outcome["queued"]["target"] == "sample:topic/one"
    assert by_outcome["queued"]["undo"] == (
        f"deletion tip unknown; from the scan tip: git -C sample branch topic/one {BRANCH_SHA}"
    )


def test_a_worktree_undo_brings_back_the_folder_on_its_branch() -> None:
    assert watch_fix._undo(TREE["fields"]) == (
        f"git -C sample worktree prune && (git -C sample worktree add {PATH} topic/two "
        f"|| git -C sample worktree add -b topic/two {PATH} {TREE_SHA})"
    )
    spaced = watch_fix._undo(TREE["fields"] | {"path": "/home/user/a tree"})
    assert "worktree add '/home/user/a tree' topic/two" in spaced


def test_names_and_tips_that_do_not_pair_up_give_no_command() -> None:
    fields = BRANCHES["fields"] | {"names": ["topic/one", "topic/four"]}
    assert watch_fix._undo(fields) == (
        "the finding carried no tip sha; see the sweep log on the host"
    )


async def test_a_worktree_row_never_starts_ticked(client: httpx.AsyncClient, _world: Path) -> None:
    rules = json.loads(json.dumps(RULES))
    rules["host_kinds"]["example-tree"]["fix"]["ticked"] = True
    (_world / "rules.json").write_text(json.dumps(rules))
    world = await build(client)
    post(TREE)
    rows = rows_of(await world.prepare())
    assert [r["ticked"] for r in rows if r["fix"] == "host"] == [False]


@pytest.mark.parametrize("deleted", ["c" * 40, ""])
async def test_the_undo_uses_the_deleted_commit_when_the_result_carries_it(
    client: httpx.AsyncClient, deleted: str
) -> None:
    world = await build(client)
    post(BRANCHES)
    answer = await world.prepare()
    world.click(answer, watch_fix.FIX, "can go")
    await world.apply(answer)
    orders, _ = hand(BRANCHES)
    result = {"order": orders[0]["id"], "ok": True, "outcome": "removed", "why": deleted}
    body = {"v": 1, "scan_at": 1.0, "git_at": None, "findings": [], "results": [result]}
    assert watch_host.parse(json.dumps(body).encode())["results"] == [result]
    _, events = hand(BRANCHES, results=[result])
    wanted = (
        f"git -C sample branch topic/one {deleted}"
        if deleted
        else "deletion tip unknown; from the scan tip: "
        f"git -C sample branch topic/one {BRANCH_SHA}"
    )
    assert events[0]["undo"] == wanted


@pytest.mark.parametrize("choice", [watch_fix.FIX, watch_fix.LEAVE, watch_fix.STOP])
async def test_an_answer_without_a_browser_click_runs_nothing_and_says_so(
    client: httpx.AsyncClient, choice: str
) -> None:
    world = await build(client)
    answer = await world.prepare()
    keys = {k: True for k in answer["schema"]["properties"] if k != "choice"}
    verdict = {"action": "accept", "content": {"choice": choice, **keys}}
    world.answer(answer, verdict, browser=False)
    status, out = await world.apply(answer)
    assert status == 409 and walk_run.NO_CLICK in out["message"] and world.patched == []
    assert watch_host.muted(KEY, time.time()) == {}


async def test_an_expired_ticket_runs_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await build(client)
    answer = await world.prepare()
    world.click(answer, watch_fix.FIX, "Side talk")
    later = owner_confirm._clock() + owner_confirm.TTL_S + 1
    monkeypatch.setattr(owner_confirm, "_clock", lambda: later)
    status, _ = await world.apply(answer)
    assert status == 409 and world.patched == []


async def test_no_pick_and_another_users_ticket_run_nothing(client: httpx.AsyncClient) -> None:
    world = await build(client)
    answer = await world.prepare()
    status, _ = await world.apply(answer)
    assert status == 409
    world.click(answer, watch_fix.FIX, "Side talk")
    status, _ = await watch_fix.apply(
        "other", "other", None, answer["ticket"], world.read, world.patch
    )
    assert status == 404 and world.patched == []


def _pop_up(sid: str, monkeypatch: pytest.MonkeyPatch) -> None:
    event = {"type": "response.elicitation_request", "elicitation_id": "e", "params": {}}
    pending_elicitations.record_publish(sid, event)


def _gate(sid: str, monkeypatch: pytest.MonkeyPatch) -> None:
    get_conversation_store().set_labels(sid, {labels.GATE: "open"})


def _turn(sid: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deploy_wrapup, "session_state", lambda conv: "busy")


def _moved(sid: str, monkeypatch: pytest.MonkeyPatch) -> None:
    get_conversation_store().set_labels(sid, {labels.STATUS: labels.WORKING})


@pytest.mark.parametrize("change", [_pop_up, _gate, _turn, _moved])
async def test_a_session_that_waits_works_or_moved_since_the_list_stays_open(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, change: Any
) -> None:
    world = await build(client)
    answer = await world.prepare()
    world.click(answer, watch_fix.FIX, "Side talk")
    # Changed after the list's own read: the check right before the write has to see it.
    before = await world.read()

    async def stale_read() -> Any:
        return before

    change(world.side, monkeypatch)
    status, out = await watch_fix.apply(KEY, None, None, answer["ticket"], stale_read, world.patch)
    assert status == 200 and world.patched == []
    assert len(out["changed"]) == 1 and out["changed"][0]["why"]


class Grants:
    """A permission store: ``owner`` per session, plus what a test shares."""

    def __init__(self, who: str) -> None:
        self.who = who
        self.not_mine: set[str] = set()
        self.shared: set[str] = set()

    def get(self, user: str, sid: str) -> Any:
        if sid in self.not_mine:
            return None
        return SimpleNamespace(user_id=user, level=LEVEL_OWNER)

    def list_for_session(self, sid: str, after_user_id: str | None = None) -> Any:
        grants = [SimpleNamespace(user_id=self.who, level=LEVEL_OWNER)]
        if sid in self.shared:
            grants.append(SimpleNamespace(user_id="guest", level=LEVEL_READ))
        return grants, None


@pytest.mark.parametrize("what", ["not_mine", "shared"])
async def test_another_users_session_and_a_shared_one_are_never_closed(
    client: httpx.AsyncClient, what: str
) -> None:
    world = await build(client, "me")
    grants = Grants("me")
    getattr(grants, what).add(world.side)
    assert await world.prepare("me", grants) == {"rows": 0, "more": 0}
    getattr(grants, what).clear()
    answer = await world.prepare("me", grants)
    world.click(answer, watch_fix.FIX, "Side talk")
    getattr(grants, what).add(world.side)
    status, out = await world.apply(answer, "me", grants)
    assert status == 200 and world.patched == [] and out["changed"]


def hand(*findings: dict[str, Any], results: Any = (), now: float | None = None) -> Any:
    body = {"findings": list(findings), "results": list(results)}
    return watch_host.hand(KEY, body, now or time.time())


@pytest.mark.parametrize(
    "later",
    [
        [],  # the newest post no longer reports it
        [finding("branches:sample", "example-branches", **(BRANCHES["fields"] | {"count": 2}))],
    ],
)
async def test_no_order_for_a_finding_the_newest_post_dropped_or_changed(
    client: httpx.AsyncClient, later: list[dict[str, Any]]
) -> None:
    world = await build(client)
    post(BRANCHES)
    answer = await world.prepare()
    world.click(answer, watch_fix.FIX, "can go")
    post(*later)
    # Even against the list's own earlier read, the newest post decides.
    status, out = await world.apply(answer)
    assert status == 200 and not out["queued"] and len(out["changed"]) == 1
    assert hand(*later)[0] == []


async def test_an_old_post_offers_no_fix_and_a_worked_in_folder_is_left(
    client: httpx.AsyncClient,
) -> None:
    world = await build(client)
    world.since = {}
    post(BRANCHES, age_s=watch_fix.HOST_FRESH_S + 5)
    assert await world.prepare() == {"rows": 0, "more": 0}
    post(TREE)
    answer = await world.prepare()
    world.click(answer, watch_fix.FIX, "folder of")
    rows, _ = sessions.list_every_top_level()
    found, _rows, _t = await world.read()
    busy = [*rows, SimpleNamespace(archived=False, labels={}, workspace=PATH + "/sub")]

    async def read() -> Any:
        return found, busy, False

    status, out = await watch_fix.apply(KEY, None, None, answer["ticket"], read, world.patch)
    assert status == 200 and not out["queued"] and "works there" in out["changed"][0]["why"]


async def test_an_order_is_handed_once_and_its_result_is_audited(
    client: httpx.AsyncClient, _world: Path
) -> None:
    world = await build(client)
    post(BRANCHES)
    answer = await world.prepare()
    world.click(answer, watch_fix.FIX, "can go")
    await world.apply(answer)
    orders, events = hand(BRANCHES)
    assert events == [] and [sorted(o) for o in orders] == [["finding", "fp", "id"]]
    assert orders[0]["finding"] == BRANCHES["id"] and orders[0]["fp"] == BRANCHES["fp"]
    assert hand(BRANCHES) == ([], [])
    result = {"order": orders[0]["id"], "ok": True, "outcome": "removed", "why": ""}
    _, events = hand(BRANCHES, results=[result])
    watch_fix.audit(KEY, events, time.time())
    line = audit_lines(_world)[-1]
    assert line["outcome"] == "removed" and line["target"] == "sample:topic/one"
    assert hand(BRANCHES, results=[result]) == ([], [])  # a result counts once
    assert watch_host.lost(KEY, time.time()) == 0


async def test_an_order_without_a_result_is_lost_after_30_minutes(
    client: httpx.AsyncClient,
) -> None:
    world = await build(client)
    post(BRANCHES)
    answer = await world.prepare()
    world.click(answer, watch_fix.FIX, "can go")
    await world.apply(answer)
    handed_at = time.time()
    assert len(hand(BRANCHES, now=handed_at)[0]) == 1
    later = handed_at + watch_host.ORDER_TTL_S + 1
    assert watch_host.lost(KEY, later) == 1
    orders, events = hand(BRANCHES, now=later)
    assert orders == [] and [e["outcome"] for e in events] == [watch_host.LOST]
    found, _rows, _t = await world.read()
    assert watch.LOST_LINE in [f.line for f in found.findings]


async def test_leave_all_mutes_the_fixable_rows_until_they_change(
    client: httpx.AsyncClient,
) -> None:
    world = await build(client)
    post(BRANCHES, LOOK)
    answer = await world.prepare()
    world.click(answer, watch_fix.LEAVE)
    status, out = await world.apply(answer)
    assert status == 200 and len(out["left"]) == 2 and world.patched == []
    found, _rows, _t = await world.read()
    kept = [f.line for f in watch_fix.unmuted(found, KEY, time.time()).findings]
    assert kept == ["`sample`: unsent work on `topic/three`"]  # no fix, never muted
    changed = finding("branches:sample", "example-branches", **BRANCHES["fields"] | {"count": 3})
    post(changed)
    found, _rows, _t = await world.read()
    assert len(watch_fix.unmuted(found, KEY, time.time()).findings) == 1
    assert watch_host.muted(KEY, time.time() + watch_fix.MUTE_S + 1) == {}


async def test_stop_mutes_nothing(client: httpx.AsyncClient) -> None:
    world = await build(client)
    answer = await world.prepare()
    world.click(answer, watch_fix.STOP)
    status, _ = await world.apply(answer)
    assert status == 409 and watch_host.muted(KEY, time.time()) == {}


def test_the_cap_keeps_oldest_first_and_never_crowds_out_a_fix() -> None:
    rows = [{"at": n, "fix": None} for n in range(14)] + [{"at": 99, "fix": "host"}]
    kept = watch_fix._capped(rows)
    assert len(kept) == watch_fix.MAX_ROWS and kept[-1]["fix"] == "host"
    assert [r["at"] for r in kept] == sorted(r["at"] for r in kept)


def test_the_audit_keeps_30_days_and_2000_lines(_world: Path) -> None:
    now = time.time()
    watch_fix.audit(KEY, [{"ref": "OLD"}], now - watch_fix.AUDIT_KEEP_S - 1)
    watch_fix.audit(KEY, [{"ref": str(n)} for n in range(watch_fix.AUDIT_MAX_LINES + 3)], now)
    lines = audit_lines(_world)
    assert len(lines) == watch_fix.AUDIT_MAX_LINES and lines[0]["ref"] == "3"


async def test_an_order_whose_finding_changed_before_hand_out_never_goes_out(
    client: httpx.AsyncClient,
) -> None:
    world = await build(client)
    post(BRANCHES)
    answer = await world.prepare()
    world.click(answer, watch_fix.FIX, "can go")
    _, out = await world.apply(answer)
    assert len(out["queued"]) == 1
    changed = finding("branches:sample", "example-branches", **BRANCHES["fields"] | {"count": 2})
    orders, events = hand(changed)
    assert orders == [] and len(events) == 1
    assert hand(BRANCHES) == ([], [])  # closed for good, even if the old state comes back
