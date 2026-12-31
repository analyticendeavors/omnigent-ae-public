"""DBX Tracker (2026-12-05): aired Databricks-topic uploads, the queue and its box hand-over."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from ae_omni_policies import attention, attention_dismissals, omni, social, social_relay

OWNER = {"X-Forwarded-Email": "owner@example.com"}
OTHER_USER = {"X-Forwarded-Email": "user-b@example.com"}
NOW = datetime(2026, 11, 11, 20, 0, tzinfo=UTC)
LONG = "aaaaaaaaaaa"
SHORT = "bbbbbbbbbbb"
OTHER = "ccccccccccc"


@pytest.fixture(autouse=True)
def _set_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    monkeypatch.setenv(social.TOOLS_ENV, "[]")
    social.reset_store()


def _item(vid: str, kind: str, when: datetime, title: str, **over: Any) -> dict[str, Any]:
    return {
        "video_id": vid,
        "title": title,
        "kind": kind,
        "privacy": "public",
        "public_at": when.isoformat(),
        "live_state": "none",
        "duration_s": 600,
        "url": "",
    } | over


def _lister(items: list[dict[str, Any]], read_at: datetime = NOW) -> dict[str, Any]:
    return {
        "read_at": read_at.isoformat(),
        "channels": {
            "ae": {"ok": True, "error": None, "items": items},
            "hc": {"ok": True, "error": None, "items": []},
        },
    }


def _state(items: list[dict[str, Any]], words: list[str] | None = None) -> social.State:
    state = social.State()
    state.start_at = NOW - timedelta(days=200)
    social.apply_rules(state, social.RulesPatch(collab_words=words or ["Databricks"]))
    social.apply_uploads(state, social.UploadsPost.model_validate(_lister(items)), NOW)
    return social.plan(state, NOW)


def _aired() -> social.State:
    return _state(
        [
            _item(LONG, "long", NOW - timedelta(days=1), "Databricks for analysts"),
            _item(SHORT, "short", NOW - timedelta(days=2), "A DATABRICKS tip"),
            _item(OTHER, "long", NOW - timedelta(days=1), "Fabric only"),
        ]
    )


# ── match and live ──────────────────────────────────────────────────────────


def test_only_linkedin_posts_with_a_title_word_carry_dbx_and_no_page_is_needed() -> None:
    state = _aired()
    assert state.rules.collab_page == ""
    rows = {r["id"]: r for r in social.view(state, NOW)["slots"]}
    assert rows[f"li-video-ae-{LONG}"]["dbx"] == {
        "live": True,
        "state": "none",
        "link": f"https://youtu.be/{LONG}",
    }
    assert rows[f"li-short-ae-{SHORT}"]["dbx"]["link"] == f"https://youtube.com/shorts/{SHORT}"
    assert "dbx" not in rows[f"yc-video-ae-{LONG}"]  # a Community post never matches
    assert "dbx" not in rows[f"li-video-ae-{OTHER}"]
    assert "collab" not in rows[f"li-video-ae-{LONG}"]  # the collaborator reminder stays off


def test_no_title_words_turns_the_feature_off() -> None:
    state = _aired()
    social.apply_rules(state, social.RulesPatch(collab_words=[]))
    assert all("dbx" not in r for r in social.view(state, NOW)["slots"])
    with pytest.raises(social.SocialError) as err:
        social.queue_dbx(state, f"li-video-ae-{LONG}", NOW)
    assert err.value.status == 422


@pytest.mark.parametrize(
    ("over", "live"),
    [
        ({}, True),
        ({"duration_s": 0}, False),  # a scheduled placeholder
        ({"duration_s": None}, False),
        ({"privacy": "private"}, False),
        ({"privacy": "unlisted"}, False),
        ({"live_state": "upcoming"}, False),
        ({"live_state": "live"}, False),
        ({"public_at": (NOW + timedelta(hours=1)).isoformat()}, False),
    ],
)
def test_live_needs_public_a_length_no_live_state_and_a_past_public_time(
    over: dict[str, Any], live: bool
) -> None:
    item = social.Item.model_validate(
        _item(LONG, "long", NOW - timedelta(hours=1), "Databricks") | over
    )
    assert social.dbx_live(item, NOW) is live


def test_the_link_is_the_linkedin_post_once_posted_with_a_linkedin_url() -> None:
    state = _aired()
    sid = f"li-video-ae-{LONG}"
    item = social._anchor_item(state, state.slots[sid])
    assert item is not None
    social.mark_posted(state, sid, "https://example.com/not-linkedin", NOW)
    assert social.dbx_link(state, item) == f"https://youtu.be/{LONG}"
    state.posted[sid].url = "https://www.linkedin.com/feed/update/urn:li:activity:1/"
    assert (
        social.dbx_link(state, item) == "https://www.linkedin.com/feed/update/urn:li:activity:1/"
    )


# ── queue, take, finish, known ──────────────────────────────────────────────


def test_queue_refuses_a_non_match_a_placeholder_and_an_active_one() -> None:
    state = _state(
        [
            _item(LONG, "long", NOW - timedelta(days=1), "Databricks", duration_s=0),
            _item(OTHER, "long", NOW - timedelta(days=1), "Fabric only"),
        ]
    )
    for sid, status in ((f"li-video-ae-{OTHER}", 422), (f"li-video-ae-{LONG}", 409)):
        with pytest.raises(social.SocialError) as err:
            social.queue_dbx(state, sid, NOW)
        assert err.value.status == status
    with pytest.raises(social.SocialError) as err:
        social.queue_dbx(state, "li-video-ae-nothere0000", NOW)
    assert err.value.status == 404
    state = _aired()
    sid = f"li-video-ae-{LONG}"
    social.queue_dbx(state, sid, NOW)
    for later in (NOW, NOW + timedelta(minutes=1)):
        with pytest.raises(social.SocialError) as err:
            social.queue_dbx(state, sid, later)
        assert err.value.status == 409


def test_take_hands_over_once_and_a_claim_expires_after_fifteen_minutes() -> None:
    state = _aired()
    social.queue_dbx(state, f"li-video-ae-{LONG}", NOW)
    taken = social.take_dbx(state, NOW)
    assert taken == {
        "id": LONG,
        "run": taken["run"],
        "link": f"https://youtu.be/{LONG}",
        "title": "Databricks for analysts",
    }
    assert social.take_dbx(state, NOW + timedelta(minutes=14)) == {}
    row = social._slot_row(state, state.slots[f"li-video-ae-{LONG}"], NOW)
    assert row["dbx"]["state"] == "queued"  # claimed shows as queued
    again = social.take_dbx(state, NOW + timedelta(minutes=15))
    assert again["id"] == LONG and again["run"] != taken["run"]
    stale = social.DbxDoneIn(id=LONG, run=taken["run"], ok=True)
    with pytest.raises(social.SocialError) as err:
        social.finish_dbx(state, stale, NOW + timedelta(minutes=16))
    assert err.value.status == 409


def test_a_late_finish_nobody_retook_still_lands() -> None:
    state = _aired()
    social.queue_dbx(state, f"li-video-ae-{LONG}", NOW)
    taken = social.take_dbx(state, NOW)
    late = NOW + timedelta(minutes=20)
    social.finish_dbx(state, social.DbxDoneIn(id=LONG, run=taken["run"], ok=True), late)
    assert social.dbx_state(state.dbx[LONG], late) == "done"


def test_a_failed_send_shows_its_error_and_may_be_sent_again() -> None:
    state = _aired()
    sid = f"li-video-ae-{LONG}"
    social.queue_dbx(state, sid, NOW)
    taken = social.take_dbx(state, NOW)
    social.finish_dbx(
        state, social.DbxDoneIn(id=LONG, run=taken["run"], ok=False, error=" form closed "), NOW
    )
    row = social._slot_row(state, state.slots[sid], NOW)
    assert row["dbx"]["state"] == "failed" and row["dbx"]["error"] == "form closed"
    social.queue_dbx(state, sid, NOW + timedelta(minutes=1))
    assert state.dbx[LONG].state == "queued" and state.dbx[LONG].error is None
    taken = social.take_dbx(state, NOW + timedelta(minutes=1))
    social.finish_dbx(
        state, social.DbxDoneIn(id=LONG, run=taken["run"], ok=True, confirm="Thanks"), NOW
    )
    row = social._slot_row(state, state.slots[sid], NOW)
    assert row["dbx"] == {"live": True, "state": "done", "link": f"https://youtu.be/{LONG}"}
    assert state.dbx[LONG].confirm == "Thanks"


def test_known_is_idempotent_never_downgrades_and_takes_unlisted_ids() -> None:
    state = _aired()
    social.queue_dbx(state, f"li-video-ae-{LONG}", NOW)
    assert social.mark_dbx_known(state, [LONG, "zzzzzzzzzzz"], NOW) == 2
    assert state.dbx[LONG].state == "done"
    assert state.dbx[LONG].link == f"https://youtu.be/{LONG}"
    assert state.dbx["zzzzzzzzzzz"].state == "done"
    assert social.mark_dbx_known(state, [LONG, "zzzzzzzzzzz"], NOW) == 0
    assert social.take_dbx(state, NOW) == {}
    # The entries outlive the plan's pruning: they are keyed by video, not by post.
    later = social.plan(state, NOW + timedelta(days=100))
    assert "zzzzzzzzzzz" in later.dbx


def test_dbx_inputs_are_validated() -> None:
    with pytest.raises(ValueError):
        social.DbxDoneIn(id="short", run="r", ok=True)
    with pytest.raises(ValueError):
        social.DbxDoneIn(id=LONG, run="", ok=True)
    # Too long is clipped, never refused: a refusal would leave a real submit unfinished.
    clipped = social.DbxDoneIn(id=LONG, run="r", ok=False, error="x" * 301, confirm="y" * 900)
    assert clipped.error == "x" * social.MAX_DBX_TEXT
    assert clipped.confirm == "y" * social.MAX_DBX_TEXT
    with pytest.raises(ValueError):
        social.DbxKnownIn(ids=["bad id!"])
    with pytest.raises(ValueError):
        social.DbxKnownIn(ids=[])


# ── Needs you ───────────────────────────────────────────────────────────────


def _dbx_items(state: social.State, now: datetime = NOW) -> list[dict[str, Any]]:
    return [i for i in attention.social_items(state, now, sure=True) if i["kind"] == "dbx-live"]


def test_one_item_per_aired_video_within_fourteen_days() -> None:
    state = _state(
        [
            _item(LONG, "long", NOW - timedelta(days=1), "Databricks for analysts"),
            _item(SHORT, "short", NOW - timedelta(days=15), "Databricks old one"),
            _item(OTHER, "long", NOW + timedelta(days=1), "Databricks next week"),
        ]
    )
    # A second LinkedIn post promoting the same video does not add a second item.
    state.slots["li-own-extra"] = social.Slot(
        id="li-own-extra", kind="video", platform="linkedin", channel="ae", anchor=LONG,
        due=NOW, manual=True,
    )  # fmt: skip
    items = _dbx_items(state)
    assert [i["id"] for i in items] == [f"social:dbx:{LONG}"]
    item = items[0]
    assert item["tone"] == "review" and item["source"] == "social"
    assert item["dbx_slot"] == f"li-video-ae-{LONG}" and "slot" not in item
    assert item["dbx"] == {"link": f"https://youtu.be/{LONG}", "error": None}
    assert item["url"] == f"https://youtu.be/{LONG}"
    assert item["dismissible"] and "review" not in item["actions"]
    ids = lambda at: [i["id"] for i in _dbx_items(state, at)]  # noqa: E731
    assert f"social:dbx:{LONG}" in ids(NOW + timedelta(days=13))  # day 14 since it went public
    assert f"social:dbx:{LONG}" not in ids(NOW + timedelta(days=13, hours=1))
    assert ids(NOW + timedelta(days=2)) == [f"social:dbx:{LONG}", f"social:dbx:{OTHER}"]


def test_the_item_leaves_once_queued_and_returns_when_it_fails() -> None:
    state = _aired()
    social.queue_dbx(state, f"li-video-ae-{LONG}", NOW)
    assert [i["id"] for i in _dbx_items(state)] == [f"social:dbx:{SHORT}"]
    taken = social.take_dbx(state, NOW)
    social.finish_dbx(
        state, social.DbxDoneIn(id=LONG, run=taken["run"], ok=False, error="form closed"), NOW
    )
    failed = next(i for i in _dbx_items(state) if i["id"] == f"social:dbx:{LONG}")
    assert failed["dbx"]["error"] == "form closed"
    assert (
        attention_dismissals.worse("dbx-live", {"state": "none"}, failed["state"])
        == "its send to the tracker failed"
    )
    assert attention_dismissals.worse("dbx-live", failed["state"], failed["state"]) is None
    social.mark_dbx_known(state, [LONG, SHORT], NOW)
    assert _dbx_items(state) == []


def test_a_dismissal_taken_while_failed_does_not_hide_a_later_failure() -> None:
    state = _aired()

    def fail(text: str, at: datetime) -> dict[str, Any]:
        social.queue_dbx(state, f"li-video-ae-{LONG}", at)
        taken = social.take_dbx(state, at)
        body = social.DbxDoneIn(id=LONG, run=taken["run"], ok=False, error=text)
        social.finish_dbx(state, body, at)
        return next(i for i in _dbx_items(state, at) if i["id"] == f"social:dbx:{LONG}")["state"]

    first = fail("form closed", NOW)
    assert attention_dismissals.worse("dbx-live", first, first) is None
    second = fail("captcha shown", NOW + timedelta(minutes=5))
    assert (
        attention_dismissals.worse("dbx-live", first, second)
        == "another send to the tracker failed"
    )
    # The same words on a later retry are a new failure too.
    third = fail("captcha shown", NOW + timedelta(minutes=10))
    assert attention_dismissals.worse("dbx-live", second, third) is not None


def test_a_state_saved_before_the_tracker_loads_with_no_entries() -> None:
    saved = _aired().model_dump(mode="json")
    saved.pop("dbx")
    state = social.State.model_validate_json(json.dumps(saved))
    assert state.dbx == {}
    assert {i["id"] for i in _dbx_items(state)} == {f"social:dbx:{LONG}", f"social:dbx:{SHORT}"}


# ── routes ──────────────────────────────────────────────────────────────────


async def _seed(client: httpx.AsyncClient) -> str:
    now = datetime.now(UTC)
    # A first reading starts the plan at its own time; this one starts a week earlier, so a
    # video that aired yesterday has its posts.
    social.store().mutate(lambda s: setattr(s, "start_at", now - timedelta(days=7)))
    rules = await client.post(
        "/v1/ae/social/rules", json={"collab_words": ["Databricks"]}, headers=OWNER
    )
    assert rules.status_code == 200, rules.text
    body = _lister(
        [
            _item(LONG, "long", now - timedelta(days=1), "Databricks for analysts"),
            _item(OTHER, "long", now - timedelta(days=1), "Fabric only"),
        ],
        read_at=now,
    )
    got = await client.post("/v1/ae/social/uploads", json=body, headers=OWNER)
    assert got.status_code == 200, got.text
    return f"li-video-ae-{LONG}"


async def test_the_dbx_routes_run_a_submit_end_to_end(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    sid = await _seed(client)
    page = (await client.get("/v1/ae/social", headers=OWNER)).json()
    row = next(r for r in page["slots"] if r["id"] == sid)
    assert row["dbx"]["state"] == "none" and row["dbx"]["live"] is True
    other = await client.post(
        "/v1/ae/social/dbx", json={"id": f"li-video-ae-{OTHER}"}, headers=OWNER
    )
    assert other.status_code == 422, other.text
    sent = await client.post("/v1/ae/social/dbx", json={"id": sid}, headers=OWNER)
    assert sent.status_code == 200 and sent.json() == {"ok": True}
    again = await client.post("/v1/ae/social/dbx", json={"id": sid}, headers=OWNER)
    assert again.status_code == 409, again.text
    taken = (await client.post("/v1/ae/social/dbx/take", json={}, headers=OWNER)).json()
    assert taken["id"] == LONG and taken["link"] == f"https://youtu.be/{LONG}"
    assert (await client.post("/v1/ae/social/dbx/take", json={}, headers=OWNER)).json() == {}
    # Text past the limit is clipped by the route too, not refused.
    long_error = {"id": LONG, "run": "stale", "ok": False, "error": "e" * 1000}
    assert (
        await client.post("/v1/ae/social/dbx/done", json=long_error, headers=OWNER)
    ).status_code == 409
    stale = {"id": LONG, "run": "stale", "ok": True}
    assert (
        await client.post("/v1/ae/social/dbx/done", json=stale, headers=OWNER)
    ).status_code == 409
    done = {"id": LONG, "run": taken["run"], "ok": True, "confirm": "R" * 1000}
    finished = await client.post("/v1/ae/social/dbx/done", json=done, headers=OWNER)
    assert finished.status_code == 200, finished.text
    assert social.store().read().dbx[LONG].confirm == "R" * social.MAX_DBX_TEXT
    slot = (await client.post("/v1/ae/social/slot", json={"id": sid}, headers=OWNER)).json()
    assert slot["dbx"]["state"] == "done"
    known = {"ids": [LONG, "zzzzzzzzzzz"]}
    marked = await client.post("/v1/ae/social/dbx/known", json=known, headers=OWNER)
    assert marked.json() == {"ok": True, "marked": 1}
    bad = await client.post("/v1/ae/social/dbx/known", json={"ids": ["no"]}, headers=OWNER)
    assert bad.status_code == 422


async def test_the_dbx_routes_are_admin_only(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    for path, payload in (
        ("/v1/ae/social/dbx", {"id": f"li-video-ae-{LONG}"}),
        ("/v1/ae/social/dbx/take", {}),
        ("/v1/ae/social/dbx/done", {"id": LONG, "run": "r", "ok": True}),
        ("/v1/ae/social/dbx/known", {"ids": [LONG]}),
    ):
        refused = await client.post(path, json=payload, headers=OTHER_USER)
        assert refused.status_code == 403, (path, refused.text)


# ── the relay ───────────────────────────────────────────────────────────────


SETTINGS = omni.Settings(server_url="https://omni.test", token="secret-token-3")


def _recorder(
    answer: dict[str, Any], status: int = 200
) -> tuple[list[tuple[str, Any]], httpx.MockTransport]:
    seen: list[tuple[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(status, json=answer)

    return seen, httpx.MockTransport(handler)


@pytest.mark.parametrize("answer", [{}, {"id": LONG, "run": "r1", "link": "l", "title": "t"}])
async def test_dbx_take_prints_one_json_line(answer: dict[str, Any]) -> None:
    seen, transport = _recorder(answer)
    out = io.StringIO()
    assert await social_relay.run_dbx_take(SETTINGS, transport=transport, out=out) == 0
    assert seen == [("/v1/ae/social/dbx/take", {})]
    lines = out.getvalue().splitlines()
    assert len(lines) == 1 and json.loads(lines[0]) == answer
    assert "secret-token-3" not in out.getvalue()


async def test_dbx_finish_sends_ok_with_confirm_or_the_clipped_error() -> None:
    seen, transport = _recorder({"ok": True})
    out = io.StringIO()
    code = await social_relay.run_dbx_finish(
        LONG, "r1", None, SETTINGS, confirm=" Thanks ", transport=transport, out=out
    )
    assert code == 0
    assert seen[-1] == (
        "/v1/ae/social/dbx/done",
        {"id": LONG, "run": "r1", "ok": True, "confirm": "Thanks"},
    )
    code = await social_relay.run_dbx_finish(
        LONG, "r1", "x" * 400, SETTINGS, transport=transport, out=out
    )
    assert code == 0 and seen[-1][1]["error"] == "x" * social.MAX_DBX_TEXT
    assert seen[-1][1]["ok"] is False and "confirm" not in seen[-1][1]
    assert (
        await social_relay.run_dbx_finish(
            "bad", "r1", None, SETTINGS, transport=transport, out=out
        )
        == 2
    )
    assert len(seen) == 2
    _, refusing = _recorder({"error": {"message": "not current"}}, status=409)
    out = io.StringIO()
    code = await social_relay.run_dbx_finish(
        LONG, "r1", None, SETTINGS, transport=refusing, out=out
    )
    assert code == 1 and "409" in out.getvalue()


async def test_dbx_known_validates_every_id_before_sending() -> None:
    seen, transport = _recorder({"ok": True, "marked": 1})
    out = io.StringIO()
    code = await social_relay.run_dbx_known(
        [LONG, LONG, OTHER], SETTINGS, transport=transport, out=out
    )
    assert code == 0 and seen == [("/v1/ae/social/dbx/known", {"ids": [LONG, OTHER]})]
    assert "1 of 2 marked" in out.getvalue()
    code = await social_relay.run_dbx_known(
        [LONG, "bad id"], SETTINGS, transport=transport, out=out
    )
    assert code == 2 and len(seen) == 1


def test_dbx_finish_needs_ok_or_error_and_confirm_only_with_ok() -> None:
    with pytest.raises(SystemExit):
        social_relay.main(["dbx-finish", LONG, "r1"])
    with pytest.raises(SystemExit):
        social_relay.main(["dbx-finish", LONG, "r1", "--ok", "--error", "x"])
    with pytest.raises(SystemExit):
        social_relay.main(["dbx-finish", LONG, "r1", "--error", "x", "--confirm", "y"])
    with pytest.raises(SystemExit):
        social_relay.main(["dbx-known"])
