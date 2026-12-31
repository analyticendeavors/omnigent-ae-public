"""The Activity tab's seven days (2026-12-23): grouping, days in the viewer's zone, the size of
every answer, the viewer rules in rows and in counts, an unreadable log, and who reads the id of a
chat that was started on an item."""

from __future__ import annotations

import json
import types
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from test_attention import (  # noqa: F401 (fixtures are used by name)
    FAILING,
    Started,
    _quiet_new_sources,
    git_cache,
    started,
)
from test_box_health import MEMBER, OWNER

from ae_omni_policies import admin_cards, attention, attention_days, attention_log, git_center
from ae_omni_policies import router as router_module

DAYS = "/v1/ae/attention/days"
ROWS = "/v1/ae/attention/days/rows"
ACTIONS = "/v1/ae/attention/days/actions"
HISTORY = "/v1/ae/attention/history"
ME = "owner@example.com"
BOB = "bob@example.com"
ALL = attention.SOURCES
SHOP = "contoso/demo-shop"
NOW = datetime(2026, 11, 20, 18, 0, tzinfo=UTC)


def done(item_id: str, at: datetime, title: str = "T", kind: str | None = None) -> dict[str, Any]:
    source = item_id.split("|")[-1].split(":", 1)[0]
    return {
        "id": item_id,
        "source": source,
        "kind": kind or item_id.split(":")[1],
        "title": title,
        "done_at": attention_log.iso(at),
        "first_seen": None,
    }


def acted(at: datetime, what: str = "dismissed", by: str | None = ME, **more: Any) -> dict:
    return {"at": attention_log.iso(at), "what": what, "by": by, **more}


def item(*events: dict[str, Any]) -> dict[str, Any]:
    at = attention_log.iso(NOW - timedelta(days=5))
    return {"first_seen": at, "last_seen": at, "events": list(events)}


def snap(rows: list[dict] | None = None, items: dict | None = None) -> attention_log.Snapshot:
    return attention_log.Snapshot(True, items or {}, rows or [], {})


def counted(s: attention_log.Snapshot, sources: Any = ALL, tz: Any = UTC, **kw: Any) -> list[dict]:
    kw.setdefault("assignments", True)
    return attention_days.counts(s, ME, sources, kw.pop("now", NOW), tz, **kw)


# ── grouping ─────────────────────────────────────────────────────────────────


def test_a_pull_request_is_one_row_a_day_whatever_its_kind() -> None:
    s = snap(
        [
            done(f"git:pr-update:{SHOP}#7", NOW - timedelta(hours=5), "#7 Bump x is behind"),
            done(f"git:pr-failing:{SHOP}#7", NOW - timedelta(hours=4), "Fix #7 Bump x"),
            done(f"git:pr-ready:{SHOP}#7", NOW - timedelta(hours=1), "Merge #7 Bump x"),
            done(f"git:pr-ready:{SHOP}#70", NOW - timedelta(hours=2), "Merge #70 Other"),
            done("box:units", NOW - timedelta(hours=3), "Box health: Failed units"),
            done("box:units", NOW - timedelta(hours=2, minutes=30), "Box health: Failed units"),
            done(f"git:pr-ready:{SHOP}#7", NOW - timedelta(days=1), "Merge #7 Bump x"),
        ]
    )
    rows = attention_days.day_rows(s, ME, ALL, NOW.date(), UTC)
    assert [(r["title"], r["times"]) for r in rows] == [
        ("Merge #7 Bump x", 3),
        ("Merge #70 Other", 1),
        ("Box health: Failed units", 2),
    ]
    first = rows[0]
    assert first["kind"] == "pr-ready" and first["id"] == f"git:pr-ready:{SHOP}#7"
    assert (
        first["first_at"] == "2026-11-20T13:00:00Z" and first["last_at"] == "2026-11-20T17:00:00Z"
    )
    assert first["ids"] == [f"git:{k}:{SHOP}#7" for k in ("pr-failing", "pr-ready", "pr-update")]
    assert "ids" not in rows[1] and "ids" not in rows[2]
    days = counted(s)
    assert [d["day"] for d in days][:2] == ["2026-11-20", "2026-11-19"] and len(days) == 7
    assert days[0]["things"] == {"git": 2, "box": 1} and days[0]["left"] == 6
    assert days[1]["things"] == {"git": 1} and days[2]["things"] == {}


def test_a_row_names_every_history_its_pull_request_has() -> None:
    # Dismissed as blocked, left as ready: the opened row reads both, and only ids the log holds.
    blocked, ready = f"git:pr-update:{SHOP}#7", f"git:pr-ready:{SHOP}#7"
    s = snap(
        [done(ready, NOW - timedelta(hours=1))],
        {ready: item(), blocked: item(acted(NOW - timedelta(hours=2)))},
    )
    (row,) = attention_days.day_rows(s, ME, ALL, NOW.date(), UTC)
    assert row["ids"] == [ready, blocked]
    (action,) = attention_days.action_rows(s, ME, ALL, NOW, UTC, assignments=True)
    assert action["ids"] == [ready, blocked]
    assert action["title"] == "T"  # the title the log kept under the other kind


def test_a_personal_pull_request_groups_like_any_other() -> None:
    ids = [f"git-mine:{ME}:{kind}:{SHOP}#7" for kind in attention_days.PR_KINDS]
    assert len({attention_days.thing_of(i) for i in ids}) == 1
    assert attention_days.thing_of(ids[0]) != attention_days.thing_of(f"git:pr-ready:{SHOP}#7")
    assert attention_days.thing_of(f"git:alerts-fix:{SHOP}") == f"git:alerts-fix:{SHOP}"


def test_a_shortened_id_groups_with_its_other_states_and_with_nothing_else() -> None:
    # git_center cuts a subject over 100 characters and puts a hash where the number was.
    repo = "contoso/" + "a-very-long-shop-name-" * 5
    ids = [
        f"git:{kind}:{git_center._subject(f'{repo}#{n}')}"
        for n in (7, 8)
        for kind in attention_days.PR_KINDS
    ]
    assert "#7" not in ids[0]
    assert len({attention_days.thing_of(i) for i in ids[:3]}) == 1
    assert len({attention_days.thing_of(i) for i in ids}) == 2
    s = snap(
        [done(i, NOW - timedelta(minutes=m)) for m, i in enumerate(ids)], {i: item() for i in ids}
    )
    rows = attention_days.day_rows(s, ME, ALL, NOW.date(), UTC)
    assert [(r["times"], len(r["ids"])) for r in rows] == [(3, 3), (3, 3)]


# ── days ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("day", "hours"),
    [(date(2026, 3, 29), 23), (date(2026, 10, 25), 25), (date(2026, 6, 10), 24)],
)
def test_a_day_the_clock_changes_holds_all_its_hours(day: date, hours: int) -> None:
    tz = ZoneInfo("Europe/Berlin")
    start = datetime(day.year, day.month, day.day, tzinfo=tz).astimezone(UTC)
    # One thing at every half hour from an hour before the day to an hour after it.
    rows = [
        done(f"issues:{SHOP}#{n}", start + timedelta(minutes=30 * n - 60), kind="issue-report")
        for n in range(2 * hours + 4)
    ]
    now = start + timedelta(hours=40)
    s = snap(rows)
    inside = attention_days.day_rows(s, ME, ALL, day, tz)
    assert len(inside) == 2 * hours
    entry = next(d for d in counted(s, tz=tz, now=now) if d["day"] == day.isoformat())
    assert entry["things"] == {"issues": 2 * hours}


def test_the_zone_decides_the_day_and_an_unknown_one_is_utc() -> None:
    late = datetime(2026, 11, 20, 2, 0, tzinfo=UTC)  # the evening before in New York
    s = snap([done("box:units", late)], {"box:units": item(acted(late))})
    here = counted(s, tz=ZoneInfo("America/New_York"))
    assert here[0]["left"] == 0 and here[1]["left"] == 1 and here[1]["you"] == 1
    assert counted(s)[0]["left"] == 1
    assert attention_days.zone_of("America/New_York")[1] == "America/New_York"
    for bad in (None, "", "Mars/Olympus", "America", "../../etc/passwd", "/etc/passwd", "a\0b"):
        assert attention_days.zone_of(bad) == (UTC, "UTC"), bad


# ── the viewer rules, in rows and in counts ──────────────────────────────────

PERSONAL = "git-mine:someone:pr-ready:someone/private#1"


def viewer_snap() -> attention_log.Snapshot:
    hour = timedelta(hours=1)
    return snap(
        [
            done(f"git:pr-ready:{SHOP}#1", NOW - hour),
            done("box:units", NOW - hour),
            done(f"{BOB}|{PERSONAL}", NOW - hour),
            done(PERSONAL, NOW - hour),  # no owner named: nobody's
        ],
        {
            f"git:pr-ready:{SHOP}#1": item(acted(NOW - hour, "snoozed")),
            "box:units": item(
                acted(NOW - hour, "assigned", ME, to=BOB),
                acted(NOW - hour, "unassigned", attention_log.SYSTEM),
                acted(NOW - hour, "dismissed", BOB),
            ),
            f"{BOB}|{PERSONAL}": item(acted(NOW - hour, "dismissed", BOB)),
            f"{ME}|{PERSONAL}": item(acted(NOW - hour, "dismissed", ME)),
        },
    )


def test_an_admin_reads_every_source_and_no_one_elses_personal_items() -> None:
    s = viewer_snap()
    rows = attention_days.day_rows(s, ME, ALL, NOW.date(), UTC)
    assert {r["source"] for r in rows} == {"git", "box"}
    acts = attention_days.action_rows(s, ME, ALL, NOW, UTC, assignments=True)
    # The server's own "unassigned" is no person's action.
    assert sorted((a["source"], a["what"], a["mine"]) for a in acts) == [
        ("box", "assigned", True),
        ("box", "dismissed", False),
        ("git", "snoozed", True),
        ("git-mine", "dismissed", True),
    ]
    today = counted(s)[0]
    assert today["things"] == {"git": 1, "box": 1}
    assert today["you"] == 3 and today["others"] == 1


def test_a_box_admin_and_a_card_that_is_off_count_only_what_they_list() -> None:
    s = viewer_snap()
    today = counted(s, ("box",), assignments=False)[0]
    assert today["things"] == {"box": 1} and today["left"] == 1
    assert today["you"] == 0 and today["others"] == 1  # the assignment is in no number either
    acts = attention_days.action_rows(s, ME, ("box",), NOW, UTC, assignments=False)
    assert [a["what"] for a in acts] == ["dismissed"]
    without_git = tuple(x for x in ALL if x != "git")
    assert counted(s, without_git)[0]["things"] == {"box": 1}


# ── size ─────────────────────────────────────────────────────────────────────


def test_a_long_day_fits_and_the_rest_can_be_read() -> None:
    rows = [
        done(f"git:pr-ready:{SHOP}#{n}", NOW - timedelta(minutes=n), "Tä" * 60)
        for n in range(1, 401)
    ]
    listed = attention_days.day_rows(snap(rows), ME, ALL, NOW.date(), UTC)
    seen: list[str] = []
    oldest: int | None = None
    for _ in range(20):
        answer = attention_days.fit({"unknown": [], "read_at": "x"}, listed, oldest)
        assert attention._units(answer) <= git_center.SIZE_BUDGET
        assert answer["total"] == 400 and answer["rev"] == "400:400:2026-11-20T17:59:00Z"
        seen += [r["id"] for r in answer["rows"]]
        oldest = answer["more"]
        assert len(seen) + oldest == 400
        if not oldest:
            break
    assert seen == [r["id"] for r in listed]


def test_a_thing_that_moves_to_the_top_between_two_reads_is_noticed() -> None:
    rows = [
        done(f"git:pr-ready:{SHOP}#{n}", NOW - timedelta(minutes=n), "T" * 200)
        for n in range(1, 201)
    ]
    first = attention_days.fit(
        {}, attention_days.day_rows(snap(rows), ME, ALL, NOW.date(), UTC), None
    )
    assert first["more"]
    # The oldest leaves again: as many things as before, but the next part no longer holds it.
    rows.append(done(f"git:pr-ready:{SHOP}#200", NOW, "T" * 200))
    listed = attention_days.day_rows(snap(rows), ME, ALL, NOW.date(), UTC)
    second = attention_days.fit({}, listed, first["more"])
    assert second["total"] == first["total"]
    assert f"git:pr-ready:{SHOP}#200" not in {r["id"] for r in first["rows"] + second["rows"]}
    assert second["rev"] != first["rev"]


def test_a_history_keeps_its_newest_steps_and_counts_the_rest() -> None:
    events = [
        acted(NOW - timedelta(minutes=400 - n), "chat-started", chat="c" * 40) for n in range(400)
    ]
    answer = attention_days.fit_history({"id": "box:units", "first_seen": None}, events)
    assert attention._units(answer) <= git_center.SIZE_BUDGET
    assert answer["more"] > 0 and answer["events"] == events[answer["more"] :]
    assert attention_days.fit_history({}, events[:3]) == {"events": events[:3], "more": 0}


def test_counts_of_a_full_log_fit() -> None:
    rows = [
        done(f"{source}:k:{n}", NOW - timedelta(hours=n % 160), "T" * 200, "k")
        for n in range(120)
        for source in ALL
        if source != "git-mine"
    ]
    answer = {"days": counted(snap(rows)), "unknown": [], "tz": "UTC"}
    assert attention._units(answer) < git_center.SIZE_BUDGET / 4


# ── the routes ───────────────────────────────────────────────────────────────


@pytest.fixture()
def log(tmp_path: Path) -> Any:
    store = attention_log.LogStore(tmp_path / "log.json")
    attention_log.reset_store(store)
    yield store
    attention_log.reset_store()


async def get(client: httpx.AsyncClient, url: str, who: dict = OWNER, **params: Any) -> Any:
    return await client.get(url, params=params, headers=who)


async def test_the_routes_keep_the_viewer_rules(
    client: httpx.AsyncClient,
    ae_admins: set[str],
    log: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    for item_id, source in (
        (f"git:pr-ready:{SHOP}#1", "git"),
        ("box:units", "box"),
    ):
        for minutes, present in ((3, True), (2, False), (1, False)):
            await log.track(
                now - timedelta(minutes=minutes),
                {item_id: {"source": source, "kind": "k", "title": "t", "scope": source}}
                if present
                else {},
                {source},
                blocked=lambda _i: False,
                off_sources=set(),
            )
    await log.add_events([("box:units", "assigned", ME)], now)
    left = attention_log.parse((await log.snapshot()).done[-1]["done_at"])
    day = left.date().isoformat()

    body = (await get(client, DAYS, tz="Mars/Olympus")).json()
    assert body["tz"] == "UTC" and body["me"] == ME and body["unknown"] == []
    assert "git " in body["view"] and body["view"].endswith(" assignments")
    entry = next(d for d in body["days"] if d["day"] == day)
    assert entry["things"] == {"git": 1, "box": 1}
    assert (await get(client, DAYS, tz="Asia/Tokyo")).json()["tz"] == "Asia/Tokyo"
    rows = (await get(client, ROWS, day=day)).json()
    assert {r["source"] for r in rows["rows"]} == {"git", "box"}
    assert rows["total"] == 2 and rows["more"] == 0 and rows["day"] == day
    assert (await get(client, ACTIONS)).json()["total"] == 1

    # Not an admin: nothing is read, in no answer.
    assert (await get(client, DAYS, MEMBER)).json()["days"] == []
    assert (await get(client, ROWS, MEMBER, day=day)).json()["rows"] == []
    assert (await get(client, ACTIONS, MEMBER)).json()["rows"] == []
    # A box admin: Box health only, without the assignment, in the counts too.
    monkeypatch.setenv("AE_BOX_ADMINS", "member@example.com")
    boxer = (await get(client, DAYS, MEMBER)).json()
    assert next(d for d in boxer["days"] if d["day"] == day)["things"] == {"box": 1}
    assert sum(d["you"] + d["others"] for d in boxer["days"]) == 0
    assert boxer["view"] == "box"
    assert (await get(client, ACTIONS, MEMBER)).json()["total"] == 0
    # A card that is off is in no row and no number.
    monkeypatch.setattr(admin_cards, "off_sources", lambda: frozenset({"git"}))
    off = (await get(client, DAYS)).json()
    assert next(d for d in off["days"] if d["day"] == day)["things"] == {"box": 1}
    assert [r["source"] for r in (await get(client, ROWS, day=day)).json()["rows"]] == ["box"]

    old = (now - timedelta(days=9)).date().isoformat()
    assert (await get(client, ROWS, day=old)).status_code == 422
    assert (await get(client, ROWS, day="soon")).status_code == 422
    assert (await get(client, ACTIONS, oldest=0)).status_code == 422


async def test_a_long_history_is_cut_to_the_bridge(
    client: httpx.AsyncClient, ae_admins: set[str], log: Any
) -> None:
    now = datetime.now(UTC)
    await log.add_events([("box:units", "dismissed", ME)] * 700, now)
    body = (await get(client, HISTORY, id="box:units")).json()
    assert attention._units(body) <= git_center.SIZE_BUDGET
    assert body["more"] + len(body["events"]) == 701 and body["more"] > 0  # with its first sight


async def test_an_unreadable_log_is_unknown_in_every_answer(
    client: httpx.AsyncClient, ae_admins: set[str], log: Any, tmp_path: Path
) -> None:
    (tmp_path / "log.json").write_text("{not json")
    today = datetime.now(UTC).date().isoformat()
    days = (await get(client, DAYS)).json()
    assert days["days"] == [] and days["unknown"] == ["The activity log could not be read"]
    for url, params in ((ROWS, {"day": today}), (ACTIONS, {})):
        body = (await get(client, url, **params)).json()
        assert body["rows"] == [] and body["unknown"], url


# ── the chat a "chat started" names ──────────────────────────────────────────


async def test_a_started_chat_is_named_only_to_the_one_who_may_open_it(
    client: httpx.AsyncClient,
    ae_admins: set[str],
    log: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ae_admins.add(BOB)
    owners = {"conv_mine": ME, "conv_bob": BOB, "conv_gone": ME}
    store = types.SimpleNamespace(
        get_conversation=lambda sid: None if sid == "conv_gone" else types.SimpleNamespace(id=sid)
    )
    monkeypatch.setattr(router_module, "get_conversation_store", lambda: store)
    monkeypatch.setattr(router_module._owner_identity, "owner", owners.get)
    now = datetime.now(UTC)
    for who, chat in ((ME, "conv_mine"), (BOB, "conv_bob"), (ME, "conv_gone"), (ME, None)):
        await router_module._attention_note(who, [("box:units", "chat-started")], now, chat)
    await router_module._attention_note(ME, [("box:units", "dismissed")], now, "conv_mine")

    def chats(rows: list[dict[str, Any]]) -> list[str]:
        return sorted(r["chat"] for r in rows if "chat" in r)

    # The log knows them all, also two starts by one person in one second, on "chat-started" alone.
    kept = (await log.snapshot()).with_chats("box:units")
    assert [e.get("chat") for e in kept] == ["conv_mine", "conv_bob", "conv_gone", None, None]
    assert "chat" not in kept[3]
    # No event in the file names one: an older server hands stored events out as they are.
    file = json.loads((tmp_path / "log.json").read_text())
    assert "conv_" not in json.dumps({part: file[part] for part in ("items", "done", "tracked")})
    for who, theirs in ((ME, ["conv_mine"]), (BOB, ["conv_bob"])):
        head = {"X-Forwarded-Email": who}
        rows = (await get(client, ACTIONS, head)).json()["rows"]
        assert len(rows) == 5 and chats(rows) == theirs
        events = (await get(client, HISTORY, head, id="box:units")).json()["events"]
        assert len(events) == 6 and chats(events) == theirs
    # The answer the Overview reads is as it was: no chat in it.
    old = (await get(client, "/v1/ae/attention/done", days=7)).json()
    assert old["events"] and chats(old["events"]) == []
    # A box admin who did not start it reads the item, never the id.
    monkeypatch.setenv("AE_BOX_ADMINS", "member@example.com")
    boxed = (await get(client, HISTORY, MEMBER, id="box:units")).json()["events"]
    assert boxed and chats(boxed) == []


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("session", {"id": FAILING, "action": "review"}),
        ("batch", {"line": "pr-failing", "ids": [FAILING]}),
        ("review", {"ids": [FAILING]}),
    ],
)
async def test_every_way_to_start_a_chat_keeps_its_id(
    client: httpx.AsyncClient,
    ae_admins: set[str],
    git_cache: dict[str, Any],  # noqa: F811
    started: Started,  # noqa: F811
    log: Any,
    path: str,
    body: dict[str, Any],
) -> None:
    r = await client.post(f"/v1/ae/attention/{path}", json=body, headers=OWNER)
    assert r.status_code == 200, r.text
    events = (await log.snapshot()).with_chats(FAILING)
    assert [(e["what"], e["chat"]) for e in events] == [("chat-started", "conv_abc")]
