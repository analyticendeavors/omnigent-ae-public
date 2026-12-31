"""Delete a post (2026-12-22): only a post added by hand, for good, and nothing brings it back."""

from __future__ import annotations

import base64
import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image
from pydantic import BaseModel

from ae_omni_policies import social, social_made, social_refs

OWNER = {"X-Forwarded-Email": "owner@example.com"}
OTHER_USER = {"X-Forwarded-Email": "user-b@example.com"}
# Wednesday 2026-11-11, 12:00 in Los Angeles.
NOW = datetime(2026, 11, 11, 20, 0, tzinfo=UTC)
VIDEO = "aaaaaaaaaaa"
TOOLS = [{"id": "diagram", "name": "Diagram tool", "url": "https://tools.example.com/diagram"}]
TOKEN = "upload-token-1"


@pytest.fixture(autouse=True)
def _set_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    monkeypatch.setenv(social.TOOLS_ENV, json.dumps(TOOLS))


@pytest.fixture()
def admin(ae_admins: set[str]) -> dict[str, str]:
    return OWNER


def _uploads(when: datetime) -> social.UploadsPost:
    item = {
        "video_id": VIDEO,
        "title": "A title",
        "kind": "long",
        "privacy": "public",
        "public_at": (when + timedelta(days=1)).isoformat(),
        "live_state": "none",
        "duration_s": 600,
        "url": f"https://youtu.be/{VIDEO}",
    }
    return social.UploadsPost.model_validate(
        {
            "read_at": when.isoformat(),
            "channels": {
                "ae": {"ok": True, "error": None, "items": [item]},
                "hc": {"ok": True, "error": None, "items": []},
            },
        }
    )


def _state() -> social.State:
    state = social.State()
    social.apply_uploads(state, _uploads(NOW), NOW)
    return social.plan(state, NOW)


def _new(now: datetime = NOW, **fields: Any) -> social.NewPostIn:
    body = {
        "kind": "own",
        "platform": "linkedin",
        "channel": "ae",
        "due": (now + timedelta(days=3)).isoformat(),
        "text": "Invented words",
    } | fields
    return social.NewPostIn.model_validate(body)


def _deleted(state: social.State, sid: str, now: datetime = NOW) -> social.State:
    social.delete(state, sid, now)
    return social.plan(state, now)


def _refused(state: social.State, sid: str, status: int) -> None:
    with pytest.raises(social.SocialError) as refused:
        social.delete(state, sid, NOW)
    assert refused.value.status == status


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"kind": "expert"},
        {"kind": "tool", "tool": "diagram"},
        {"kind": "video", "video_id": VIDEO},
    ],
)
def test_each_hand_added_kind_deletes_planned_or_skipped(fields: dict[str, Any]) -> None:
    state = _state()
    for skipped in (False, True):
        sid = social.add_post(state, _new(**fields), NOW)
        if skipped:
            social.skip(state, sid, NOW)
        assert social.slot_detail(state, sid)["deletable"] is True
        state = _deleted(state, sid)
        assert sid not in state.slots
        assert sid not in [row["id"] for row in social.view(state, NOW)["slots"]]


def test_a_plan_post_and_a_posted_post_and_a_missing_one_are_refused() -> None:
    state = _state()
    planned = [s.id for s in state.slots.values() if not s.manual]
    assert {state.slots[sid].kind for sid in planned} >= {"video", "expert", "tool"}
    for sid in planned:
        assert social.slot_detail(state, sid)["deletable"] is False
        _refused(state, sid, 409)
        social.skip(state, sid, NOW)
        _refused(state, sid, 409)
    mine = social.add_post(state, _new(), NOW)
    social.mark_posted(state, mine, None, NOW)
    assert social.slot_detail(state, mine)["deletable"] is False
    _refused(state, mine, 409)
    social.reopen(state, mine)
    state = _deleted(state, mine)
    _refused(state, mine, 404)
    assert all("deletable" in row for row in social.view(state, NOW)["slots"])


def test_every_record_leaves_the_saved_file_and_media_and_dbx_stay(tmp_path: Path) -> None:
    path = tmp_path / "ae-social.json"
    store = social.SocialStore(path)
    store.mutate(lambda s: social.apply_uploads(s, _uploads(NOW), NOW), now=NOW)
    ref = store.add_ref(b"\xff\xd8\xff-invented", now=NOW)
    body = _new(kind="video", video_id=VIDEO, text="")
    sid = store.mutate(lambda s: social.add_post(s, body, NOW), now=NOW)

    def fill(s: social.State) -> None:
        options = social.RequestOptions(refs=[ref])
        social.queue_request(s, sid, "", False, NOW, options)
        s.drafts[sid] = social.Draft(text="Invented words", at=NOW)
        social.queue_check(s, sid, NOW)
        s.check_results[sid] = social.CheckResult(at=NOW, text_hash="x")
        s.visuals[sid] = social.VisualSet(
            candidates=[social.MadeVisual(id="c1", kind="picture", label="One", sha="a" * 16)],
            chosen="c1",
            at=NOW,
        )
        s.posted[sid] = social.Posted(at=NOW)
        s.media[VIDEO] = social.ShortMedia(at=NOW)
        s.dbx[VIDEO] = social.DbxEntry(state="queued", link="https://example.com/x", at=NOW)

    store.mutate(fill, now=NOW)
    before = store.read()
    for table in (
        before.drafts,
        before.posted,
        before.visuals,
        before.draft_requests,
        before.asked,
        before.checks,
        before.check_results,
    ):
        assert sid in table
    assert ref in before.refs
    store.mutate(lambda s: social.delete(s, sid, NOW), now=NOW)
    text = path.read_text(encoding="utf-8")
    assert sid not in text and ref not in text
    assert not list((tmp_path / social_refs.DIR_NAME).glob(f"{ref}*"))
    after = store.read()
    assert VIDEO in after.media and VIDEO in after.dbx


def _li_in_week(state: social.State, due: datetime) -> list[str]:
    week = social._week_of(due, state.rules)
    return [s.id for s in social._week_li(state, week)]


@pytest.mark.parametrize("weeks_out", [0, 2])
@pytest.mark.parametrize("skipped", [False, True])
def test_the_week_keeps_its_gap(weeks_out: int, skipped: bool) -> None:
    state = social.State(start_at=NOW - timedelta(days=30))
    state.rules.expert_per_week = 0
    state.rules.tool_every_days = 70
    state.rules.li_weekly_target = 2  # what the days left of this week can hold
    state.tools = []
    due = NOW + timedelta(weeks=weeks_out, days=1)
    sid = social.add_post(state, _new(due=due.isoformat()), NOW)
    state = social.plan(state, NOW)
    had = _li_in_week(state, due)
    assert len(had) == state.rules.li_weekly_target
    if skipped:
        social.skip(state, sid, NOW)
    state = _deleted(state, sid)
    state = social.plan(state, NOW)
    assert _li_in_week(state, due) == [s for s in had if s != sid]
    # A week nothing was deleted from is still filled to the target.
    later = NOW + timedelta(weeks=3)
    assert len(_li_in_week(state, later)) == state.rules.li_weekly_target


def _bare(target: int = 2) -> social.State:
    """A plan of fillers only, so a week holds exactly the target and what is added by hand."""
    state = social.State(start_at=NOW - timedelta(days=30))
    state.rules.expert_per_week = 0
    state.rules.tool_every_days = 70
    state.rules.li_weekly_target = target
    state.tools = []
    return social.plan(state, NOW)


def _keep(state: social.State, due: datetime) -> None:
    """Give the week's posts a text: the plan then keeps them beside one added by hand."""
    for sid in _li_in_week(state, due):
        state.drafts[sid] = social.Draft(text="Invented words", at=NOW)


def test_a_post_deleted_beyond_the_filled_weeks_costs_that_week_nothing() -> None:
    state = _bare()
    day = NOW.date() + timedelta(weeks=10)
    state = _deleted(state, social.add_expert(state, day, NOW))
    assert state.week_deleted == {}
    then = NOW + timedelta(weeks=9)
    filled = social.plan(state, then)
    assert len(_li_in_week(filled, NOW + timedelta(weeks=10))) == 2


def test_an_extra_post_in_a_full_week_is_not_counted() -> None:
    state = _bare(3)
    due = NOW + timedelta(weeks=1, days=1)
    _keep(state, due)
    sid = social.add_post(state, _new(due=due.isoformat()), NOW)
    state = social.plan(state, NOW)
    assert len(_li_in_week(state, due)) == 4
    state = _deleted(state, sid)
    assert state.week_deleted == {}
    # The week still takes a filler when it really comes up short.
    state.slots.pop(_li_in_week(state, due)[0])
    assert len(_li_in_week(social.plan(state, NOW), due)) == 3


def test_two_deletes_in_one_week_keep_both_gaps() -> None:
    state = _bare(0)
    due = NOW + timedelta(weeks=2)
    mine = [social.add_post(state, _new(due=due.isoformat()), NOW) for _ in range(2)]
    state.rules.li_weekly_target = 3
    state = social.plan(state, NOW)
    assert len(_li_in_week(state, due)) == 3
    for sid in mine:
        state = _deleted(state, sid)
    assert list(state.week_deleted.values()) == [2]
    assert len(_li_in_week(state, due)) == 1


def test_a_moved_post_is_judged_by_the_week_it_is_in() -> None:
    state = _bare()
    first, second = NOW + timedelta(weeks=1, days=1), NOW + timedelta(weeks=2, days=1)
    _keep(state, second)
    sid = social.add_post(state, _new(due=first.isoformat()), NOW)
    social.reschedule(state, sid, second, NOW)
    state = social.plan(state, NOW)
    assert len(_li_in_week(state, second)) == 3  # one over, where it went
    state = _deleted(state, sid)
    assert state.week_deleted == {}
    assert len(_li_in_week(state, first)) == len(_li_in_week(state, second)) == 2


@pytest.mark.parametrize(("target", "posts"), [(0, 0), (1, 0), (3, 2)])
def test_a_target_changed_after_the_delete_never_refills_the_gap(target: int, posts: int) -> None:
    state = _bare()
    due = NOW + timedelta(weeks=1, days=1)
    mine = social.add_post(state, _new(due=due.isoformat()), NOW)
    state = social.plan(state, NOW)
    state = _deleted(state, mine)
    assert list(state.week_deleted.values()) == [1] and len(_li_in_week(state, due)) == 1
    state.rules.li_weekly_target = target
    state = social.plan(state, NOW)
    # Lowered: the untouched filler goes too. Raised by one: one more, and the gap stays.
    assert len(_li_in_week(state, due)) == posts
    assert list(state.week_deleted.values()) == [1]


def test_the_count_of_deleted_posts_goes_with_history() -> None:
    state = _state()
    state.rules.li_weekly_target = 14  # so the delete leaves the week short
    state = _deleted(state, social.add_post(state, _new(), NOW))
    assert sum(state.week_deleted.values()) == 1
    assert social.plan(state, NOW + timedelta(days=30)).week_deleted == state.week_deleted
    assert social.plan(state, NOW + timedelta(days=90)).week_deleted == {}


def test_a_new_expert_post_has_a_random_id_and_an_old_one_is_not_handed_out_again() -> None:
    state = _state()
    day = NOW.date() + timedelta(days=5)
    first = social.add_expert(state, day, NOW)
    state = _deleted(state, first)
    assert first.startswith("new-expert-") and social.add_expert(state, day, NOW) != first
    # A post added before ids were random.
    key = social._week_key(social._monday(day))
    n = state.rules.expert_per_week + 20
    old = f"li-expert-{key}-{n}"
    state.slots[old] = social.Slot(
        id=old, kind="expert", platform="linkedin", due=NOW + timedelta(days=5), manual=True
    )
    state = _deleted(state, old)
    assert social._free_expert_n(state, key, n) == n + 1
    # Raising the weekly number does not plan the id either, until a day has passed.
    state.rules.expert_per_week = n
    assert old not in social.plan(state, NOW + timedelta(hours=23)).slots
    later = social.plan(state, NOW + timedelta(hours=25))
    assert later.retired == {} and old in later.slots


class _BeforeDelete(BaseModel):
    """The keys of ``State`` before delete, frozen; like it, no ``extra`` setting, so ignore."""

    version: Any
    uploads: Any
    tools: Any
    rules: Any
    slots: dict[str, social.Slot]
    drafts: Any
    posted: Any
    visuals: Any
    best_streak: Any
    week_posted: Any
    start_at: Any
    media: Any
    draft_requests: Any
    asked: Any
    refs: Any
    checks: Any
    check_results: Any
    dbx: Any


def test_an_old_file_loads_and_the_old_keys_are_all_in_a_new_one() -> None:
    state = _state()
    new = json.loads(state.model_dump_json())
    old = {k: v for k, v in new.items() if k not in ("week_deleted", "retired")}
    loaded = social.State.model_validate(old)
    assert loaded.week_deleted == {} and loaded.retired == {}
    assert set(new) == set(_BeforeDelete.model_fields) | {"week_deleted", "retired"}
    assert _BeforeDelete.model_validate(new).slots == state.slots


# ── routes and files ─────────────────────────────────────────────────────────


async def _post(client: httpx.AsyncClient, route: str, body: Any) -> httpx.Response:
    return await client.post(f"/v1/ae/social/{route}", json=body, headers=OWNER)


async def _added(client: httpx.AsyncClient, **fields: Any) -> str:
    body = _new(datetime.now(UTC), **fields).model_dump(mode="json", exclude_defaults=True)
    got = await _post(client, "new", body)
    assert got.status_code == 200, got.text
    assert got.json()["deletable"] is True
    return got.json()["id"]


def _png() -> str:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (10, 120, 130)).save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


def _upload(sid: str, data: str, part: int = 0, parts: int = 1) -> dict[str, Any]:
    return {"id": sid, "token": TOKEN, "part": part, "parts": parts, "data": data}


def _files(sid: str) -> list[str]:
    made = social_made.store(social.state_file())
    if made._root is None:
        return [name for slot, name in made._memory if slot == sid]
    folder = made._root / sid
    return [f.name for f in folder.iterdir()] if folder.exists() else []


@pytest.fixture(params=["disk", "memory"])
def pictures(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "visuals" if request.param == "disk" else None
    social_made.reset_store(social_made.MadeStore(root))


async def _with_pictures(client: httpx.AsyncClient, sid: str) -> None:
    got = await _post(client, "upload-picture", _upload(sid, _png()))
    assert got.status_code == 200, got.text
    social_made.store(social.state_file()).put_gif(sid, got.json()["sha"], b"GIF89a-invented")
    social_made.store(social.state_file()).read(sid, got.json()["sha"])  # cached too
    assert len(_files(sid)) == 3


async def test_the_delete_route_and_its_access_rules(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    sid = await _added(client)
    refused = await client.post("/v1/ae/social/delete", json={"id": sid}, headers=OTHER_USER)
    skipping = await client.post("/v1/ae/social/skip", json={"id": sid}, headers=OTHER_USER)
    assert refused.status_code == skipping.status_code == 403
    plain = await client.post(
        "/v1/ae/social/delete",
        content=json.dumps({"id": sid}),
        headers=OWNER | {"Content-Type": "text/plain"},
    )
    assert plain.status_code >= 400
    assert (await _post(client, "slot", {"id": sid})).status_code == 200
    got = await _post(client, "delete", {"id": sid})
    assert got.status_code == 200 and got.json() == {"ok": True}
    assert (await _post(client, "delete", {"id": sid})).status_code == 404
    assert (await _post(client, "slot", {"id": sid})).status_code == 404


async def test_pictures_and_held_upload_parts_go_with_the_post(
    client: httpx.AsyncClient, admin: dict[str, str], pictures: None
) -> None:
    sid, other = await _added(client), await _added(client)
    await _with_pictures(client, sid)
    await _with_pictures(client, other)
    part = "A" * social_made.UPLOAD_PART_CHARS
    assert (await _post(client, "upload-picture", _upload(sid, part, 0, 2))).status_code == 200
    assert sid in social_made.upload_parts().held()
    assert (await _post(client, "delete", {"id": sid})).status_code == 200
    assert _files(sid) == [] and len(_files(other)) == 3
    assert sid not in social_made.upload_parts().held()
    assert not [k for k in social_made.store(social.state_file())._cache if k[0] == sid]


async def test_a_failed_save_keeps_the_pictures(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    pictures: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sid = await _added(client)
    await _with_pictures(client, sid)

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise social.SocialSaveError("disk full")

    monkeypatch.setattr(social.store(), "mutate", fail)
    assert (await _post(client, "delete", {"id": sid})).status_code == 500
    assert len(_files(sid)) == 3


async def test_an_upload_that_lands_after_the_delete_leaves_no_file(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    pictures: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sid = await _added(client)
    real = social_made.picture_from_upload

    def deleted_meanwhile(whole: str) -> tuple[bytes, bytes]:
        social.store().mutate(lambda s: social.delete(s, sid, social.utcnow()))
        return real(whole)

    monkeypatch.setattr(social_made, "picture_from_upload", deleted_meanwhile)
    got = await _post(client, "upload-picture", _upload(sid, _png()))
    assert got.status_code == 404
    assert _files(sid) == [] and sid not in social_made.upload_parts().held()


async def test_a_run_that_reports_late_brings_nothing_back(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    sid = await _added(client, text="", topic="An invented topic")
    taken = (await _post(client, "requests/take", {})).json()
    assert taken["id"] == sid
    run = taken["run"]
    assert (await _post(client, "delete", {"id": sid})).status_code == 200
    put = await _post(
        client, "drafts", {"drafts": [{"id": sid, "text": "Late words", "request": run}]}
    )
    assert put.status_code == 200 and put.json()["kept"] == [sid]
    failed = await _post(client, "drafts", {"errors": [{"id": sid, "error": "no luck"}]})
    assert failed.status_code == 200 and failed.json()["errors_set"] == []
    jpeg = base64.b64encode(b"\xff\xd8\xff" + b"x" * 40).decode("ascii")
    one = {"kind": "picture", "label": "One", "full": jpeg, "preview": jpeg}
    for route, body, status in (
        ("visuals", {"id": sid, "candidates": [one], "request": run}, 404),
        ("visual-motion", {"id": sid, "c": "c1", "sha": "a" * 16, "gif": jpeg}, 404),
        ("requests/done", {"id": sid, "run": run, "ok": True}, 409),
        ("requests/check-done", {"id": sid, "run": run}, 409),
        ("requests/ref", {"id": sid, "run": run, "ref": "a" * 16}, 409),
    ):
        got = await _post(client, route, body)
        assert got.status_code == status, (route, got.text)
    state = social.store().read()
    assert sid not in state.slots and sid not in state.drafts and sid not in state.visuals
    assert _files(sid) == []


async def test_made_pictures_that_land_after_the_delete_leave_no_file(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    pictures: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sid = await _added(client, text="", topic="An invented topic", pictures=True)
    run = (await _post(client, "requests/take", {})).json()["run"]
    made = social_made.store(social.state_file())
    real = made.put

    def put_then_delete(slot_id: str, full: bytes, preview: bytes) -> str:
        sha = real(slot_id, full, preview)
        social.store().mutate(lambda s: social.delete(s, slot_id, social.utcnow()))
        return sha

    monkeypatch.setattr(made, "put", put_then_delete)
    jpeg = base64.b64encode(b"\xff\xd8\xff" + b"x" * 40).decode("ascii")
    one = {"kind": "picture", "label": "One", "full": jpeg, "preview": jpeg}
    got = await _post(client, "visuals", {"id": sid, "candidates": [one], "request": run})
    assert got.status_code == 404, got.text
    assert _files(sid) == []
