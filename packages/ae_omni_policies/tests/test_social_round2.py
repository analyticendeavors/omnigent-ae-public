"""New post, round 2 (2026-12-22): ideas with pictures, sources, checks and the drafter's wait."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import struct
import time
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import httpx
import pytest
from PIL import Image
from pydantic import BaseModel, Field, ValidationError

from ae_omni_policies import (
    admin_cards,
    omni,
    social,
    social_comments,
    social_made,
    social_refs,
    social_relay,
    social_sources,
)

OWNER = {"X-Forwarded-Email": "owner@example.com"}
# Wednesday 2026-11-11, 12:00 in Los Angeles.
NOW = datetime(2026, 11, 11, 20, 0, tzinfo=UTC)
API = "/v1/ae/social"
NOTE = "Why a weekly plan beats a daily one\n\nTwo reasons:\n- fewer switches\n- a real rest"
TOPIC = "Why a weekly plan beats a daily one"
PAGE = {"title": "Lakehouse overview", "url": "https://learn.microsoft.com/fabric/overview"}
OTHER = {"title": "Delta tables", "url": "https://docs.databricks.com/en/delta/index.html"}
FACT = {"text": "A lakehouse keeps its tables in Delta format.", "source": 0}
SHOWN = FACT | {"against": None}
"""The fact as the slot detail gives it."""
PART = PAGE | {"url": PAGE["url"] + "#details"}
VIEW = PAGE | {"url": PAGE["url"] + "?view=x"}
THIRD = {"title": "Third page", "url": "https://docs.databricks.com/en/third"}
SAYS = "A kettle never holds water."
AGAINST = FACT | {"against": SAYS}
SETTINGS = omni.Settings(server_url="https://omni.test", token="secret-token-3")


@pytest.fixture(autouse=True)
def _set_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    monkeypatch.setenv(social.TOOLS_ENV, "[]")
    social.reset_store()
    social_refs.reset_parts()


@pytest.fixture()
def admin(ae_admins: set[str]) -> dict[str, str]:
    return OWNER


def _new(**fields: Any) -> social.NewPostIn:
    body = {
        "kind": "own",
        "platform": "linkedin",
        "channel": "ae",
        "due": (NOW + timedelta(days=3)).isoformat(),
    } | fields
    return social.NewPostIn.model_validate(body)


def _state() -> social.State:
    return social.plan(social.State(), NOW)


def _written(text: str = "My own words", **fields: Any) -> tuple[social.State, str]:
    state = _state()
    return state, social.add_post(state, _new(text=text, **fields), NOW)


def _held(state: social.State, count: int, now: datetime = NOW) -> list[str]:
    refs = [f"{n:016x}" for n in range(1, count + 1)]
    for ref in refs:
        social.hold_ref(state, ref, now)
    return refs


def _refused(status: int, call: Any, *args: Any) -> str:
    with pytest.raises(social.SocialError) as caught:
        call(*args)
    assert caught.value.status == status, caught.value.message
    return caught.value.message


def _png(width: int = 60, height: int = 40, fmt: str = "PNG", **save: Any) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), (20, 120, 130)).save(out, fmt, **save)
    return out.getvalue()


async def _post(client: httpx.AsyncClient, path: str, body: dict[str, Any]) -> httpx.Response:
    return await client.post(f"{API}{path}", json=body, headers=OWNER)


async def _paste(client: httpx.AsyncClient, data: bytes, token: str = "tokentoken") -> str:
    text = base64.b64encode(data).decode("ascii")
    size = social_made.UPLOAD_PART_CHARS
    parts = [text[i : i + size] for i in range(0, len(text), size)]
    for n, part in enumerate(parts):
        got = await _post(
            client,
            "/ref-picture",
            {"token": token, "part": n, "parts": len(parts), "data": part},
        )
        assert got.status_code == 200, got.text
    return got.json()["ref"]


async def _post_new(client: httpx.AsyncClient, **fields: Any) -> httpx.Response:
    due = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    body = {"kind": "own", "platform": "linkedin", "channel": "ae", "due": due} | fields
    return await _post(client, "/new", body)


# ── 1. start at once ────────────────────────────────────────────────────────


async def test_the_page_says_whether_the_drafter_listens(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    async def live() -> Any:
        return (await client.get(API, headers=OWNER)).json()["drafter_live"]

    assert await live() is False  # no listener ever seen
    social.store().touch_live(social.utcnow())
    assert await live() is True
    social.store().touch_live(social.utcnow() - timedelta(seconds=91))
    assert await live() is False
    assert "drafter_live" not in (await client.get(f"{API}/week", headers=OWNER)).json()


async def test_wait_wakes_on_a_request_and_takes_nothing(
    client: httpx.AsyncClient, admin: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(social_comments, "WAIT_SECONDS", 0.2)
    assert (await _post(client, "/requests/wait", {})).json() == {"ready": False}
    assert social.store().is_live(social.utcnow())
    monkeypatch.setattr(social_comments, "WAIT_SECONDS", 20)
    waiter = asyncio.create_task(_post(client, "/requests/wait", {}))
    await asyncio.sleep(0.2)
    assert not waiter.done()
    assert (await _post_new(client, note=NOTE)).status_code == 200
    # Well under the 5 s re-read: the save itself woke it.
    assert (await asyncio.wait_for(waiter, 3)).json() == {"ready": True}
    assert (await _post(client, "/requests/wait", {})).json() == {"ready": True}
    assert (await _post(client, "/requests/take", {})).json()["topic"] == TOPIC


async def test_wait_counts_a_check_only_when_asked_for_checks(
    client: httpx.AsyncClient, admin: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(social_comments, "WAIT_SECONDS", 0.2)
    sid = (await _post_new(client, text="Words")).json()["id"]
    assert (await _post(client, "/check", {"id": sid})).status_code == 200
    assert (await _post(client, "/requests/wait", {})).json() == {"ready": False}
    assert (await _post(client, "/requests/wait", {"checks": True})).json() == {"ready": True}
    monkeypatch.setattr(admin_cards, "all_off", lambda _card: True)
    assert (await _post(client, "/requests/wait", {"checks": True})).json() == {"ready": False}


# ── 2. the idea ─────────────────────────────────────────────────────────────


def test_an_idea_keeps_its_lines_and_names_the_topic() -> None:
    state = _state()
    sid = social.add_post(state, _new(note=NOTE.replace("\n", "\r\n")), NOW)
    taken = social.take_request(state, NOW)
    assert taken["id"] == sid and taken["note"] == NOTE and taken["topic"] == TOPIC
    sid = social.add_post(state, _new(note=NOTE, topic="My own line"), NOW)
    taken = social.take_request(state, NOW)
    assert taken["topic"] == "My own line" and taken["note"] == NOTE


@pytest.mark.parametrize(
    ("note", "topic"),
    [
        ("\n\n  Spaced \t out  \nsecond", "Spaced out"),
        ("\u200b\nReal words", "Real words"),
        ("word " * 60, ("word " * 40).strip()),
        ("words " * 60, ("words " * 33).strip()),
        ("x" * 300, "x" * 199),
        ("Joined \U0001f468\u200d\U0001f469 people", "Joined \U0001f468\U0001f469 people"),
    ],
)
def test_the_topic_of_an_idea_is_its_first_line(note: str, topic: str) -> None:
    assert social.topic_from_note(note) == topic
    assert social.clean_request_topic(topic) == topic


def test_a_bad_idea_is_refused() -> None:
    for fields in (
        {"note": "x" * 2001},
        {"note": "a\tb"},
        {"note": "a\x00b"},
        {"note": NOTE, "text": "And a text"},
        {"note": NOTE, "kind": "tool", "anchor": "t"},
        {"refs": ["0" * 16], "text": "Words"},
        {"note": NOTE, "refs": ["../../etc/passwd"]},
        {"note": NOTE, "refs": ["0" * 16] * 2},
        {"note": NOTE, "refs": [f"{n:016x}" for n in range(4)]},
    ):
        with pytest.raises(ValidationError):
            _new(**fields)
    assert len(_new(note="x" * 2000).note) == 2000
    assert "no words" in _refused(422, social.add_post, _state(), _new(note="\u200b"), NOW)


def test_an_expert_post_takes_an_idea_too() -> None:
    state = _state()
    sid = social.add_post(state, _new(kind="expert", note=NOTE), NOW)
    taken = social.take_request(state, NOW)
    assert taken["id"] == sid and taken["kind"] == "expert" and taken["note"] == NOTE


def test_a_request_without_the_new_fields_reads_as_before() -> None:
    state = _state()
    social.add_post(state, _new(topic=TOPIC, pictures=True), NOW)
    taken = social.take_request(state, NOW)
    assert (taken["note"], taken["refs"]) == ("", [])
    assert (taken["picture_style"], taken["picture_count"]) == ("mix", 5)


# ── pasted pictures ─────────────────────────────────────────────────────────


async def test_a_pasted_picture_goes_only_to_the_claim_that_owns_it(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    exif = Image.Exif()
    exif[0x010E] = "a private caption"
    ref = await _paste(client, _png(3000, 1500, "JPEG", exif=exif))
    assert (await _post_new(client, note=NOTE, refs=[ref])).status_code == 200
    taken = (await _post(client, "/requests/take", {})).json()
    assert taken["refs"] == [ref]
    ask = {"id": taken["id"], "run": taken["run"], "ref": ref}
    got = await _post(client, "/requests/ref", ask)
    assert got.status_code == 200 and set(got.json()) == {"data"}
    data = base64.b64decode(got.json()["data"])
    assert data.startswith(b"\xff\xd8\xff") and b"private caption" not in data
    with Image.open(io.BytesIO(data)) as picture:
        assert picture.size == (1568, 784) and not picture.getexif()
    # Another request's claim, and a stale one.
    assert (await _post_new(client, topic="Another")).status_code == 200
    other = (await _post(client, "/requests/take", {})).json()
    foreign = {"id": other["id"], "run": other["run"], "ref": ref}
    assert (await _post(client, "/requests/ref", foreign)).status_code == 404
    assert (await _post(client, "/requests/ref", ask | {"run": "stale"})).status_code == 409
    assert (await _post(client, "/requests/ref", ask | {"run": other["run"]})).status_code == 409
    done = {"id": taken["id"], "run": taken["run"], "ok": True, "error": None}
    assert (await _post(client, "/requests/done", done)).status_code == 200
    assert (await _post(client, "/requests/ref", ask)).status_code == 409


async def test_a_pasted_picture_is_used_once(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    ref = await _paste(client, _png())
    unknown = await _post_new(client, note=NOTE, refs=["f" * 16])
    assert unknown.status_code == 422 and "paste it again" in unknown.text
    assert (await _post_new(client, note=NOTE, refs=[ref])).status_code == 200
    again = await _post_new(client, note=NOTE, refs=[ref])
    assert again.status_code == 422, again.text


def _bomb(width: int, height: int) -> bytes:
    """A tiny PNG that says it is huge."""

    def chunk(name: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))
        )

    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", head)
        + chunk(b"IDAT", zlib.compress(b"\x00" * 1000))
        + chunk(b"IEND", b"")
    )


@pytest.mark.parametrize(
    "data",
    [b"GIF89a" + b"\x00" * 50, b"<svg onload='x'/>", b"\xff\xd8\xff nope", _bomb(20_000, 20_000)],
)
async def test_a_pasted_file_that_is_no_picture_is_refused(
    client: httpx.AsyncClient, admin: dict[str, str], data: bytes
) -> None:
    body = {"token": "tokentoken", "part": 0, "parts": 1}
    got = await _post(
        client, "/ref-picture", body | {"data": base64.b64encode(data).decode("ascii")}
    )
    assert got.status_code == 400, got.text
    assert social.store().read().refs == {}


def test_the_picture_caps_run_before_the_work(monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the picture was decoded")

    monkeypatch.setattr(Image.Image, "load", never)
    with pytest.raises(social_made.MadeError) as caught:
        social_made.ref_from_upload(base64.b64encode(_bomb(20_000, 20_000)).decode("ascii"))
    assert caught.value.status == 400
    monkeypatch.setattr(social_made.base64, "b64decode", never)
    with pytest.raises(social_made.MadeError) as caught:
        social_made.ref_from_upload("A" * (social_made.UPLOAD_MAX_B64 + 4))
    assert caught.value.status == 400 and "limit" in caught.value.message


def test_pasted_pictures_live_in_their_own_folder_under_ids_the_server_makes(
    tmp_path: Path,
) -> None:
    store = social.SocialStore(tmp_path / "ae-social.json")
    folder = tmp_path / social_refs.DIR_NAME
    folder.mkdir()
    (folder / "keep.txt").write_text("not ours")
    (folder / f"{'a' * 16}.jpg").write_bytes(b"left by a crash")
    ref = store.add_ref(b"picture", now=NOW)
    assert sorted(p.name for p in folder.iterdir()) == sorted(["keep.txt", f"{ref}.jpg"])
    for bad in ("../ae-social", "a" * 15, "A" * 16, "a" * 16 + "\n", ""):
        with pytest.raises(social_made.MadeError):
            social_refs.RefStore(folder).read(bad)
    # Nobody used it: file and row go together a day later.
    store.mutate(lambda s: None, now=NOW + timedelta(hours=23))
    assert (folder / f"{ref}.jpg").exists()
    store.mutate(lambda s: None, now=NOW + timedelta(hours=24))
    assert not (folder / f"{ref}.jpg").exists() and store.read().refs == {}


def test_a_failed_save_leaves_no_picture_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = social.SocialStore(tmp_path / "ae-social.json")
    store.mutate(lambda s: None, now=NOW)
    with monkeypatch.context() as patched:
        patched.setattr(social, "plan", lambda *_a: (_ for _ in ()).throw(OSError("full")))
        with pytest.raises(OSError):
            store.add_ref(b"picture", now=NOW)
    store.mutate(lambda s: None, now=NOW)
    assert list((tmp_path / social_refs.DIR_NAME).iterdir()) == []


def test_twelve_are_held_and_an_active_requests_are_never_dropped() -> None:
    state = _state()
    refs = _held(state, 3)
    sid = social.add_post(state, _new(note=NOTE, refs=refs), NOW)
    for n in range(20):
        social.hold_ref(state, f"{n + 100:016x}", NOW + timedelta(minutes=n))
    assert len(state.refs) == social.MAX_REFS_HELD
    assert set(refs) <= set(state.refs) and f"{119:016x}" in state.refs
    # Once its request ended, they are the first to go.
    run = social.take_request(state, NOW)["run"]
    done = social.RequestDoneIn(id=sid, run=run, ok=True)
    social.finish_request(state, done, NOW)
    for n in range(3):
        social.hold_ref(state, f"{n + 200:016x}", NOW)
    assert not set(refs) & set(state.refs)


def test_claimed_pictures_go_a_day_after_their_request_ended() -> None:
    state = _state()
    refs = _held(state, 2)
    sid = social.add_post(state, _new(note=NOTE, refs=refs), NOW)
    run = social.take_request(state, NOW + timedelta(hours=20))["run"]
    ended = NOW + timedelta(hours=20, minutes=5)
    social.finish_request(state, social.RequestDoneIn(id=sid, run=run, ok=True), ended)
    state = social.plan(state, ended + timedelta(hours=23))
    assert set(state.refs) == set(refs)
    state = social.plan(state, ended + timedelta(hours=24))
    assert state.refs == {} and state.draft_requests == {}


def test_a_new_request_drops_the_pictures_of_the_old_one() -> None:
    state = _state()
    refs = _held(state, 2)
    sid = social.add_post(state, _new(note=NOTE, refs=refs[:1]), NOW)
    later = NOW + timedelta(hours=1)
    run = social.take_request(state, NOW)["run"]  # and it is never heard of again
    social.queue_request(
        state, sid, "", False, later, social.RequestOptions(note=NOTE, refs=refs[1:])
    )
    assert set(state.refs) == {refs[1]}
    _refused(409, social.ref_allowed, state, sid, run, refs[1], later)


# ── 3. picture style and count ──────────────────────────────────────────────


@pytest.mark.parametrize(
    ("fields", "count"),
    [
        ({}, 5),
        ({"picture_count": 1}, 1),
        ({"picture_style": "sketch", "picture_count": 5}, 5),
        ({"picture_style": "animated"}, 2),
        ({"picture_style": "illustration", "picture_count": 2}, 2),
        ({"picture_style": "animated", "picture_count": 3}, None),
        ({"picture_style": "illustration", "picture_count": 3}, None),
        ({"picture_count": 0}, None),
        ({"picture_count": 6}, None),
        ({"picture_style": "isometric"}, 4),
        ({"picture_style": "isometric", "picture_count": 4}, 4),
        ({"picture_style": "isometric", "picture_count": 5}, None),
        ({"picture_style": "watercolor"}, None),
    ],
)
async def test_picture_style_and_count(
    client: httpx.AsyncClient, admin: dict[str, str], fields: dict[str, Any], count: int | None
) -> None:
    got = await _post_new(client, note=NOTE, pictures=True, **fields)
    assert got.status_code == (422 if count is None else 200), got.text
    if count is None:
        return
    sid = got.json()["id"]
    await _post(client, "/draft-request/cancel", {"id": sid})
    asked = {"id": sid, "topic": "", "note": NOTE, "pictures": True} | fields
    again = await _post(client, "/draft-request", asked)
    assert again.status_code == 200, again.text
    taken = (await _post(client, "/requests/take", {})).json()
    assert taken["picture_count"] == count and taken["pictures"] is True
    assert taken["picture_style"] == fields.get("picture_style", "mix")


async def test_a_sketch_keeps_its_style_and_old_candidates_still_work(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    jpeg = base64.b64encode(_png(1200, 627, "JPEG")).decode("ascii")
    plain = {"kind": "diagram", "label": "Steps", "full": jpeg, "preview": jpeg}
    sid = (await _post_new(client, note=NOTE, pictures=True)).json()["id"]
    run = (await _post(client, "/requests/take", {})).json()["run"]
    body = {
        "id": sid,
        "request": run,
        "candidates": [plain | {"style": "sketch"}, plain | {"label": "Two"}],
    }
    bad = body | {"candidates": [plain | {"style": "oil"}]}
    assert (await _post(client, "/visuals", bad)).status_code == 422
    got = await _post(client, "/visuals", body)
    assert got.status_code == 200, got.text
    kept = social.store().read().visuals[sid].candidates
    assert [(c.kind, c.style) for c in kept] == [("diagram", "sketch"), ("diagram", None)]


# ── 6. try again ────────────────────────────────────────────────────────────


def _failed(**fields: Any) -> tuple[social.State, str]:
    """A post whose request, with two pasted pictures, ended in a failure at NOW."""
    state = _state()
    asked = {
        "note": NOTE,
        "topic": "My own line",
        "refs": _held(state, 2),
        "pictures": True,
        "picture_style": "sketch",
        "picture_count": 4,
    } | fields
    sid = social.add_post(state, _new(**asked), NOW)
    run = social.take_request(state, NOW)["run"]
    bad = social.RequestDoneIn(id=sid, run=run, ok=False, error="the model was down")
    social.finish_request(state, bad, NOW)
    return state, sid


def _request_row(state: social.State, sid: str, now: datetime = NOW) -> dict[str, Any]:
    return next(r for r in social.view(state, now)["slots"] if r["id"] == sid)["draft_request"]


ASKED = ("topic", "note", "refs", "pictures", "picture_style", "picture_count")


@pytest.mark.parametrize("kind", ["own", "expert"])
def test_again_asks_for_everything_once_more(kind: str) -> None:
    state, sid = _failed(kind=kind)
    before = state.draft_requests[sid].model_copy(deep=True)
    later = NOW + timedelta(hours=23)
    social.queue_again(state, sid, later)
    after = state.draft_requests[sid]
    assert [getattr(after, k) for k in ASKED] == [getattr(before, k) for k in ASKED]
    assert social.request_state(after, later) == "queued" and after.run is None
    # The pictures live on with the new request, past the day the old one had left.
    state = social.plan(state, NOW + timedelta(hours=30))
    taken = social.take_request(state, NOW + timedelta(hours=30))
    assert taken["refs"] == before.refs and taken["note"] == NOTE
    social.ref_allowed(state, sid, taken["run"], before.refs[0], NOW + timedelta(hours=30))


def test_again_leaves_out_pictures_that_are_gone() -> None:
    state, sid = _failed()
    first, second = state.draft_requests[sid].refs
    del state.refs[first]
    assert _request_row(state, sid)["refs"] == 1
    social.queue_again(state, sid, NOW)
    assert state.draft_requests[sid].refs == [second] and set(state.refs) == {second}


def test_again_works_after_an_expired_and_a_lost_request() -> None:
    state = _state()
    sid = social.add_post(state, _new(note=NOTE, refs=_held(state, 1)), NOW)
    assert "on its way" in _refused(409, social.queue_again, state, sid, NOW)
    expired = NOW + timedelta(hours=24)
    social.queue_again(state, sid, expired)
    social.take_request(state, expired)
    assert "on its way" in _refused(409, social.queue_again, state, sid, expired)
    social.queue_again(state, sid, expired + timedelta(minutes=30))
    assert state.draft_requests[sid].note == NOTE and len(state.refs) == 1


def test_again_is_refused_where_a_new_request_would_be() -> None:
    state, written = _written()
    assert "no earlier request" in _refused(409, social.queue_again, state, written, NOW)
    _refused(404, social.queue_again, state, "new-own-nope", NOW)
    state, sid = _failed()
    social.skip(state, sid, NOW)
    assert "closed" in _refused(409, social.queue_again, state, sid, NOW)
    social.reopen(state, sid)
    social.queue_again(state, sid, NOW)  # the pictures went when it closed, the idea did not
    assert state.draft_requests[sid].note == NOTE and state.draft_requests[sid].refs == []
    state, sid = _failed()
    social.edit_draft(state, sid, "My words", None, NOW)
    assert "your text" in _refused(409, social.queue_again, state, sid, NOW)
    state, sid = _failed()
    for _ in range(3):
        social.add_post(state, _new(topic=TOPIC), NOW)
    assert "Three drafts" in _refused(409, social.queue_again, state, sid, NOW)
    assert len(state.refs) == 2  # a refusal costs no picture


def test_only_again_may_use_a_pasted_picture_twice() -> None:
    state, sid = _failed()
    options = social.RequestOptions(note=NOTE, refs=state.draft_requests[sid].refs)
    _refused(422, social.queue_request, state, sid, "", False, NOW, options)


def test_again_reads_a_request_an_older_or_newer_server_stored() -> None:
    state, sid = _failed()
    raw = json.loads(state.model_dump_json())
    for key in ("note", "refs", "picture_style", "picture_count"):
        del raw["draft_requests"][sid][key]
    old = social.State.model_validate(raw)
    social.queue_again(old, sid, NOW)
    assert old.draft_requests[sid].topic == "My own line"
    assert old.draft_requests[sid].picture_count == 5 and old.refs == {}
    raw["draft_requests"][sid] |= {"picture_style": "animated", "picture_count": 9}
    raw["draft_requests"][sid]["note"] = "x" * 5000
    new = social.State.model_validate(raw)
    social.queue_again(new, sid, NOW)
    assert new.draft_requests[sid].picture_count == 2
    # And the release before this one still reads what it leaves.
    assert OldState.model_validate_json(new.model_dump_json()).draft_requests[sid].run is None


async def test_again_on_the_route_stands_alone(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    ref = await _paste(client, _png())
    asked = {"note": NOTE, "refs": [ref], "pictures": True, "picture_style": "sketch"}
    sid = (await _post_new(client, **asked, picture_count=3)).json()["id"]
    body = {"id": sid, "again": True}
    assert (await _post(client, "/draft-request", body)).status_code == 409
    run = (await _post(client, "/requests/take", {})).json()["run"]
    done = {"id": sid, "run": run, "ok": False, "error": "the model was down"}
    await _post(client, "/requests/done", done)
    for more in (
        {"topic": ""},
        {"note": NOTE},
        {"refs": []},
        {"pictures": False},
        {"picture_style": "mix"},
        {"picture_count": 3},
    ):
        got = await _post(client, "/draft-request", body | more)
        assert got.status_code == 422, (more, got.text)
    assert (await _post(client, "/draft-request", {"again": True})).status_code == 422
    assert (await _post_new(client, note=NOTE, again=True)).status_code == 422
    got = await _post(client, "/draft-request", body)
    assert got.status_code == 200, got.text
    row = got.json()["draft_request"]
    assert row["state"] == "queued" and row["error"] is None
    want = {"note": NOTE, "refs": 1, "picture_style": "sketch", "picture_count": 3}
    assert {key: row[key] for key in want} == want
    page = (await client.get(API, headers=OWNER)).json()
    assert next(r for r in page["slots"] if r["id"] == sid)["draft_request"] == row
    taken = (await _post(client, "/requests/take", {})).json()
    ask = {"id": sid, "run": taken["run"], "ref": ref}
    assert taken["refs"] == [ref]
    assert (await _post(client, "/requests/ref", ask)).status_code == 200


@pytest.mark.parametrize("kind", ["own", "expert"])
def test_the_daily_run_reads_the_whole_idea(kind: str) -> None:
    state, sid = _failed(kind=kind)
    rows = {r["id"]: r for r in social.week_context(state, NOW)["slots"]}
    assert rows[sid]["note"] == NOTE
    for row in rows.values():
        assert ("note" in row) == (row["kind"] in ("own", "expert")), row
    del state.draft_requests[sid]
    rows = {r["id"]: r for r in social.week_context(state, NOW)["slots"]}
    assert rows[sid]["note"] == ""


def test_long_ideas_never_push_a_post_off_the_list() -> None:
    state = _state()
    for _ in range(20):
        sid = social.add_post(state, _new(note="x" * 2000), NOW)
        social.finish_request(
            state,
            social.RequestDoneIn(
                id=sid, run=social.take_request(state, NOW)["run"], ok=False, error="down"
            ),
            NOW,
        )
    page = social.view(state, NOW)
    assert page["truncated"] is False and len(page["slots"]) == 20
    assert {row["draft_request"]["note"] for row in page["slots"]} == {None}
    assert len(json.dumps(page, ensure_ascii=False)) < social.RESPONSE_CAP
    assert social.slot_detail(state, sid)["draft_request"]["note"] == "x" * 2000


@pytest.mark.parametrize("kind", ["own", "expert"])
@pytest.mark.parametrize("before", ["first ask", "try again"])
def test_a_cancelled_request_can_be_tried_again_whole(kind: str, before: str) -> None:
    state, sid = _failed(kind=kind)
    social.queue_again(state, sid, NOW)
    if before == "first ask":
        state = _state()
        refs = _held(state, 2)
        asked = {"note": NOTE, "refs": refs, "pictures": True, "picture_style": "sketch"}
        sid = social.add_post(state, _new(kind=kind, **asked, picture_count=4), NOW)
    asked_for = state.draft_requests[sid].model_copy(deep=True)
    social.cancel_request(state, sid, NOW)
    row = _request_row(state, sid)
    assert (row["state"], row["error"], row["note"], row["refs"]) == (
        "failed",
        "You cancelled this draft",
        NOTE,
        2,
    )
    assert social.take_request(state, NOW) == {}
    assert "cancelled" in _refused(409, social.cancel_request, state, sid, NOW)
    # Kept for a day after the cancel, however old the pictures are, and then gone.
    later = NOW + timedelta(hours=23)
    state = social.plan(state, later)
    gone = social.plan(state.model_copy(deep=True), NOW + timedelta(hours=24))
    assert gone.draft_requests == {} and gone.refs == {}
    social.queue_again(state, sid, later)
    after = state.draft_requests[sid]
    assert [getattr(after, k) for k in ASKED] == [getattr(asked_for, k) for k in ASKED]
    assert after.error is None and social.request_state(after, later) == "queued"


@pytest.mark.parametrize("kind", ["own", "expert"])
def test_a_cancelled_request_counts_for_nothing_else(kind: str) -> None:
    state = _state()
    before = social.view(state, NOW)
    sids = [social.add_post(state, _new(kind=kind, note=NOTE), NOW) for _ in range(3)]
    for sid in sids:
        social.cancel_request(state, sid, NOW)
    social.add_post(state, _new(note=NOTE), NOW)  # the cap of three is free again
    after = social.view(state, NOW)
    assert (after["gaps"], after["late"]) == (before["gaps"], before["late"])
    # The daily run gets the post as one nobody asked a draft for, not the idea taken back.
    row = next(r for r in social.week_context(state, NOW)["slots"] if r["id"] == sids[0])
    assert row["context"] == {} and row["note"] == "" and row["draft_error"] is None
    assert OldState.model_validate_json(state.model_dump_json()).draft_requests[sids[0]].error


def test_an_unclaimed_picture_past_its_day_cannot_be_used() -> None:
    state = _state()
    ref = _held(state, 1)[0]
    late = NOW + timedelta(hours=24)
    fresh = state.model_copy(deep=True)
    social.add_post(fresh, _new(note=NOTE, refs=[ref]), late - timedelta(seconds=1))
    assert "gone" in _refused(422, social.add_post, state, _new(note=NOTE, refs=[ref]), late)


def test_try_again_after_a_day_leaves_the_pictures_behind() -> None:
    # No other write ran in between, so nothing was deleted yet.
    state, sid = _failed()
    late = NOW + timedelta(hours=25)
    assert _request_row(state, sid, late)["refs"] == 0
    social.queue_again(state, sid, late)
    assert state.draft_requests[sid].note == NOTE
    assert state.draft_requests[sid].refs == [] and state.refs == {}


def test_the_week_run_gets_every_idea_once_and_whole() -> None:
    state = _state()
    for _ in range(9):
        sid = social.add_post(state, _new(kind="expert", note="x" * 2000), NOW)
        state.draft_requests[sid].finished_at, state.draft_requests[sid].ok = NOW, False
    page = social.week_context(state, NOW)
    assert len(page["slots"]) == 9 and not page["truncated"]
    assert {row["note"] for row in page["slots"]} == {"x" * 2000}
    assert len(page["needs_visuals"]) == 9 and not page["needs_visuals_truncated"]
    assert not any("note" in row for row in page["needs_visuals"])
    # Ideas that do not all fit wait for the next run whole, the soonest due go first.
    for _ in range(12):
        sid = social.add_post(state, _new(kind="own", note='"' * 2000), NOW)
        state.draft_requests[sid].finished_at, state.draft_requests[sid].ok = NOW, False
    page = social.week_context(state, NOW)
    assert page["truncated"] and len(json.dumps(page, ensure_ascii=False)) < social.RESPONSE_CAP
    assert {len(row["note"]) for row in page["slots"]} == {2000}


# ── 4. sources and facts ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        "http://learn.microsoft.com/x",
        "https://learn.microsoft.com.evil.example/x",
        "https://evil.example/learn.microsoft.com",
        "https://learn-microsoft.com/x",
        # leak-scan: allow=email reason="a link with user info that must be refused, no address"
        "https://user@learn.microsoft.com/x",
        "https://learn.microsoft.com@evil.example/x",
        "https://learn.microsoft.com:443/x",
        "https://learn.microsoft.com./x",
        "https://LEARN.microsoft.com/x",
        "HTTPS://learn.microsoft.com/x",
        "https://evil.example\\@learn.microsoft.com/x",
        "https://learn.microsoft.com\\.evil.example/x",
        "https://learn.micro\tsoft.com/x",
        "https://learn.microsoft.com/a\nb",
        "https://learn.microsoft.com/a b",
        "https://learn.microsoft.com/a\u200bb",
        "https://learn.microsoft.c\u043em/x",
        " https://learn.microsoft.com/x",
        "javascript:alert(1)//learn.microsoft.com",
        "//learn.microsoft.com/x",
        "https:///learn.microsoft.com/x",
        "https://[learn.microsoft.com/x",
        "https://docs.databricks.com?@evil.example\x00",
        "https://learn.microsoft.com/" + "x" * 500,
        "",
        # Pages the public writes on Microsoft Learn.
        "https://learn.microsoft.com/en-us/answers/questions/1/x",
        "https://learn.microsoft.com/answers/a/2",
        "https://learn.microsoft.com/en-us/ANSWERS",
        "https://learn.microsoft.com/en-us/%61nswers/questions/1",
        "https://learn.microsoft.com/en-us/%2561nswers/questions/1",
        "https://learn.microsoft.com/en-us%2Fanswers/questions/1",
        "https://learn.microsoft.com/x/y//answers?z=1",
        "https://learn.microsoft.com/users/someone",
        "https://learn.microsoft.com/en-us/users/someone/collections/1",
        "https://learn.microsoft.com//en-us//users/someone",
        "https://learn.microsoft.com/sr-latn-rs/collections/abc",
        "https://learn.microsoft.com/en-us/plans/abc",
        "https://learn.microsoft.com/en-us/archive/msdn-technet-forums/1",
        "https://learn.microsoft.com/en-us/fabric/../users/someone",
        "https://learn.microsoft.com/en-us/fabric/%2E%2e/users/someone",
    ],
)
def test_a_hostile_source_link_is_refused(url: str) -> None:
    with pytest.raises(ValidationError):
        social_sources.SourceIn(title="A page", url=url)


def test_the_two_documentation_sites_are_taken() -> None:
    learn = "https://learn.microsoft.com"
    for page in (
        PAGE,
        OTHER,
        PAGE | {"url": PAGE["url"] + "?view=x&tabs=a%20b#part-2"},
        # Words of the areas left out, where they are documentation.
        PAGE | {"url": f"{learn}/en-us/graph/api/resources/users"},
        PAGE | {"url": f"{learn}/en-us/dotnet/standard/collections/"},
        PAGE | {"url": f"{learn}/en-us/azure/ai/question-answers-overview?q=answers"},
        PAGE | {"url": learn},
    ):
        assert social_sources.SourceIn(**page).url == page["url"]


REPO = "https://github.com/example-owner/example-mod"
SITE = "https://tools.example.com"
OWN_PLACES = "github.com/example-owner/example-mod, tools.example.com"


@pytest.fixture
def own(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(social_sources.OWN_SOURCES_ENV, OWN_PLACES)


@pytest.mark.parametrize(
    "url",
    [
        REPO,
        f"{REPO}#readme",
        f"{REPO}/blob/main/README.md",
        f"{REPO}/blob/main/docs/check.md#part-2",
        SITE,
        f"{SITE}/",
        f"{SITE}/tools/example/",
        f"{SITE}/pages/tool.html#top",
    ],
)
@pytest.mark.usefixtures("own")
def test_the_owners_own_pages_are_taken(url: str) -> None:
    assert social_sources.SourceIn(title="A page", url=url).url == url


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com",
        "https://github.com/example-owner",
        "https://github.com/example-owner/another-repo",
        "https://github.com/someone/example-mod",
        "https://github.com/Example-Owner/example-mod",
        f"{REPO}/",
        f"{REPO}-fork",
        f"{REPO}/issues/1",
        f"{REPO}/pull/1",
        f"{REPO}/discussions/1",
        f"{REPO}/wiki",
        f"{REPO}/commit/abc",
        f"{REPO}/raw/main/README.md",
        f"{REPO}/blob/main",
        f"{REPO}/blob/other-branch/README.md",
        f"{REPO}/blob/main/../..",
        f"{REPO}/blob/main/../../issues/1",
        f"{REPO}/blob/main/./README.md",
        f"{REPO}/blob/main//README.md",
        f"{REPO}/blob/main/%2e%2e/x",
        f"{REPO}?tab=readme",
        f"{REPO}?",
        f"{REPO}#a%20b",
        "http://tools.example.com/a",
        "https://www.tools.example.com/a",
        "https://tools.example.com.example.org/a",
        "https://Tools.example.com/a",
        "https://tools.example.com:443/a",
        # leak-scan: allow=email reason="a link with user info that must be refused, no address"
        "https://user@tools.example.com/a",
        f"{SITE}/a/../b",
        f"{SITE}//a",
        f"{SITE}/a?x=1",
        f"{SITE}/a%2Fb",
        "https://raw.githubusercontent.com/example-owner/example-mod/main/README.md",
    ],
)
@pytest.mark.usefixtures("own")
def test_the_rest_of_the_owners_places_is_refused(url: str) -> None:
    with pytest.raises(ValidationError):
        social_sources.SourceIn(title="A page", url=url)


@pytest.mark.parametrize(
    "entry",
    [
        "",
        "github.com",
        "github.com/example-owner",
        "github.com/example-owner/example-mod/",
        "github.com/example-owner/..",
        "github.com/example-owner/example-mod/issues",
        "https://tools.example.com",
        "tools.example.com/path",
        "tools.example.com:443",
        # leak-scan: allow=email reason="an entry with user info that must be ignored, no address"
        "user@tools.example.com",
        "Tools.example.com",
        "localhost",
        "learn.microsoft.com",
        "docs.databricks.com",
    ],
)
def test_a_malformed_own_place_is_ignored(monkeypatch: pytest.MonkeyPatch, entry: str) -> None:
    monkeypatch.setenv(social_sources.OWN_SOURCES_ENV, f"{entry},other.example.org")
    assert social_sources.own_places() == ["other.example.org"]


@pytest.mark.parametrize("url", [REPO, SITE])
def test_without_the_setting_only_documentation_is_taken(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.delenv(social_sources.OWN_SOURCES_ENV, raising=False)
    assert social_sources.own_places() == []
    with pytest.raises(ValidationError):
        social_sources.SourceIn(title="A page", url=url)
    assert social_sources.SourceIn(**PAGE).url == PAGE["url"]


@pytest.mark.usefixtures("own")
def test_the_first_comment_never_names_the_owners_own_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pages = [{"title": "Repo", "url": REPO}, {"title": "Site", "url": f"{SITE}/tools/"}]
    state, sid = _drafted(sources=[*pages, PAGE])
    want = f"Sources:\n{PAGE['title']}: {PAGE['url']}"
    detail = social.slot_detail(state, sid)
    assert detail["first_comment_text"] == want
    assert [s["url"] for s in detail["sources"]] == [REPO, f"{SITE}/tools/", PAGE["url"]]
    assert detail["own_sources"] == OWN_PLACES.split(", ")
    assert social.slot_detail(*_drafted(sources=pages))["first_comment_text"] is None
    assert social_relay.CAPABILITIES["own_sources"] is True
    # Entries removed later: the stored pages still stay out of the comment.
    monkeypatch.delenv(social_sources.OWN_SOURCES_ENV)
    later = social.slot_detail(state, sid)
    assert later["first_comment_text"] == want and later["own_sources"] == []


def test_facts_name_a_source_that_is_there() -> None:
    social.DraftIn(id="new-own-1", text="x", sources=[PAGE], facts=[FACT, {"text": "No source"}])
    for fields in (
        {"facts": [FACT]},
        {"sources": [PAGE], "facts": [FACT | {"source": 1}]},
        {"sources": [PAGE], "facts": [FACT | {"source": -1}]},
        {"sources": [PAGE], "facts": [FACT | {"source": True}]},
        {"sources": [PAGE], "facts": [FACT | {"text": "x" * 301}]},
        {"sources": [PAGE] * 5},
        {"sources": "x"},
        {"sources": [PAGE], "facts": [FACT] * 13},
        # Leaving a source out never makes a wrong place right.
        {"sources": [{"url": "x"}, PAGE], "facts": [FACT | {"source": 2}]},
    ):
        with pytest.raises(ValidationError):
            social.DraftIn(id="new-own-1", text="x", **fields)


@pytest.mark.parametrize(
    "bad",
    [
        PAGE | {"url": "https://learn.microsoft.com/en-us/answers/questions/1/x"},
        PAGE | {"url": "https://evil.example/x"},
        PAGE | {"title": ""},
        PAGE | {"title": "x" * 201},
        PAGE | {"title": "https://evil.example/x"},
        PAGE | {"more": 1},
        {"title": "No link"},
        "not a source",
    ],
)
def test_a_bad_source_is_left_out_and_the_rest_stays(bad: Any) -> None:
    facts = [{"text": f"Fact {n}", "source": n} for n in (0, 1, 2, 3, None)]
    want = [0, None, 1, None, None]
    state, sid = _drafted(sources=[PAGE, bad, OTHER, bad], facts=facts)
    detail = social.slot_detail(state, sid)
    assert detail["draft"]["text"] == "Drafted words" and detail["sources"] == [PAGE, OTHER]
    assert [fact["source"] for fact in detail["facts"]] == want
    state, sid = _written()
    social.queue_check(state, sid, NOW)
    _check_done(state, NOW, sources=[PAGE, bad, OTHER, bad], facts=facts)
    detail = social.slot_detail(state, sid)
    assert detail["sources"] == [PAGE, OTHER]
    assert [fact["source"] for fact in detail["facts"]] == want


@pytest.mark.parametrize(
    ("title", "want"),
    [
        ("Lakehouse overview | https://evil.example/x", "Lakehouse overview"),
        ("evil.example/x: Lakehouse overview", "Lakehouse overview"),
        ("Overview (www.evil.example) of lakes", "Overview of lakes"),
        ("Overview evil.com", "Overview"),
        ("Overview evil\uff0ecom", "Overview"),
        ("Overview evil\u3002example/x", "Overview"),
        ("Overview evil.ex\u200bample/x", "Overview"),
        ("Overview evil.example:8080/x", "Overview"),
        ("Overview \uff48ttps\uff1a//evil", "Overview"),
        ("https://evil.example www.evil.example", None),
        ("| https://evil.example |", None),
        ("ASP.NET Core 10.0 and Node.js", "ASP.NET Core 10.0 and Node.js"),
        ("What is databricks.yml?", "What is databricks.yml?"),
        ("CI/CD, TCP/IP and Python 3.11/3.12", "CI/CD, TCP/IP and Python 3.11/3.12"),
        ("System.IO.Path (C#)", "System.IO.Path (C#)"),
    ],
)
def test_a_source_title_holds_no_web_address(title: str, want: str | None) -> None:
    if want is None:
        with pytest.raises(ValidationError):
            social_sources.SourceIn(title=title, url=PAGE["url"])
        return
    assert social_sources.SourceIn(title=title, url=PAGE["url"]).title == want


def _drafted(**fields: Any) -> tuple[social.State, str]:
    state = _state()
    sid = social.add_post(state, _new(topic=TOPIC), NOW)
    run = social.take_request(state, NOW)["run"]
    item = social.DraftIn(id=sid, text="Drafted words", request=run, **fields)
    assert social.apply_drafts(state, [item], [], NOW)["written"] == [sid]
    social.finish_request(state, social.RequestDoneIn(id=sid, run=run, ok=True), NOW)
    return state, sid


def test_sources_follow_the_draft_and_outlive_an_edit() -> None:
    state, sid = _drafted(sources=[PAGE, OTHER], facts=[FACT])
    detail = social.slot_detail(state, sid)
    assert detail["sources"] == [PAGE, OTHER] and detail["facts"] == [SHOWN]
    assert detail["check"] is None
    # A draft that replaces the draft replaces its sources, also with none (an old drafter).
    item = social.DraftIn(id=sid, text="Newer words", sources=[OTHER])
    social.apply_drafts(state, [item], [], NOW)
    assert social.slot_detail(state, sid)["sources"] == [OTHER]
    assert social.slot_detail(state, sid)["facts"] == []
    social.edit_draft(state, sid, "My words now", None, NOW)
    detail = social.slot_detail(state, sid)
    assert detail["draft"]["text"] == "My words now" and detail["sources"] == [OTHER]
    state2, sid2 = _drafted(sources=[PAGE])
    social.apply_drafts(state2, [social.DraftIn(id=sid2, text="Old drafter")], [], NOW)
    assert social.slot_detail(state2, sid2)["sources"] == []


def test_the_first_comment_names_two_sources_at_most() -> None:
    state, sid = _drafted(sources=[PAGE, OTHER, PAGE])
    want = f"Sources:\n{PAGE['title']}: {PAGE['url']}\n{OTHER['title']}: {OTHER['url']}"
    assert social.slot_detail(state, sid)["first_comment_text"] == want
    assert social.slot_detail(*_drafted())["first_comment_text"] is None


def test_the_first_comment_never_drops_a_link_for_a_source() -> None:
    first, second = (social_sources.Source(**page) for page in (PAGE, OTHER))
    links = ["Watch: https://youtu.be/abc", "Diagram: https://tools.example.com/d"]
    base = "\n\n".join(links)
    text = social_sources.first_comment(links, [first, second])
    assert text is not None and text.startswith(f"{base}\n\nSources:\n{PAGE['title']}: ")
    room = social_sources.MAX_FIRST_COMMENT
    long = ["x" * (room - len(f"\n\nSources:\n{first.title}: {first.url}"))]
    one = social_sources.first_comment(long, [first, second])
    assert one is not None and len(one) == room and OTHER["url"] not in one
    assert social_sources.first_comment(["x" * room], [first]) == "x" * room
    assert social_sources.first_comment(["x" * (room + 9)], [first]) == "x" * (room + 9)


def test_a_community_post_keeps_its_sources_off_the_comment() -> None:
    state, sid = _written(platform="yt_community")
    social.queue_check(state, sid, NOW)
    _check_done(state, NOW, sources=[PAGE])
    detail = social.slot_detail(state, sid)
    assert detail["sources"] == [PAGE] and detail["first_comment_text"] is None


def test_a_stale_check_gives_the_first_comment_no_sources() -> None:
    state, sid = _drafted(sources=[OTHER])
    social.edit_draft(state, sid, "My words", None, NOW)
    social.queue_check(state, sid, NOW)
    _check_done(state, NOW, sources=[PAGE], facts=[FACT])
    assert PAGE["url"] in social.slot_detail(state, sid)["first_comment_text"]
    social.edit_draft(state, sid, "Other words", None, NOW)
    detail = social.slot_detail(state, sid)
    assert detail["check"]["stale"] is True and detail["first_comment_text"] is None
    assert detail["sources"] == [PAGE] and detail["facts"] == [SHOWN]  # the private list
    social.edit_draft(state, sid, "My words", None, NOW)
    assert PAGE["url"] in social.slot_detail(state, sid)["first_comment_text"]


@pytest.mark.parametrize("sent_by", ["draft", "check"])
def test_a_fact_carries_what_the_page_says_against_it(sent_by: str) -> None:
    lists = {"sources": [PAGE], "facts": [AGAINST, FACT, {"text": "No page", "against": None}]}
    if sent_by == "draft":
        state, sid = _drafted(**lists)
    else:
        state, sid = _written()
        social.queue_check(state, sid, NOW)
        _check_done(state, NOW, **lists)
    want = [SAYS, None, None]
    assert [fact["against"] for fact in social.slot_detail(state, sid)["facts"]] == want
    back = social.State.model_validate_json(state.model_dump_json())
    assert [fact["against"] for fact in social.slot_detail(back, sid)["facts"]] == want
    if sent_by == "draft":  # an edit of the text keeps it, like the fact
        social.edit_draft(state, sid, "My words", None, NOW)
        assert social.slot_detail(state, sid)["facts"][0] == AGAINST


@pytest.mark.parametrize(
    ("sent", "want"),
    [
        ("One\nline\tonly", "One line only"),
        ("a\x00b\x1b[31m", "a b [31m"),
        ("safe \u202etxt\u202c\u200b here", "safe txt here"),
        ("<img src=x onerror=alert(1)>", "<img src=x onerror=alert(1)>"),  # shown as text only
        ("See https://evil.example/x", "See https://evil.example/x"),
        ("x" * 300, "x" * 300),
    ],
)
def test_what_a_page_says_is_cleaned_like_the_fact(sent: str, want: str) -> None:
    fact = social_sources.FactIn.model_validate({"text": sent, "source": 0, "against": sent})
    assert fact.against == fact.text == want


@pytest.mark.parametrize("sent", ["x" * 301, "a" + " " * 301, "a" + "\u200b" * 300, ""])
@pytest.mark.parametrize("field", ["text", "against"])
def test_the_length_counts_before_cleaning_in_both_fields(field: str, sent: str) -> None:
    with pytest.raises(ValidationError, match=field):
        social_sources.FactIn.model_validate(AGAINST | {field: sent})
    assert social_sources.FactIn.model_validate(AGAINST | {field: "a" + " " * 299})


async def test_a_wrong_against_is_refused(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    sid = (await _post_new(client, text="My words")).json()["id"]
    await _post(client, "/check", {"id": sid})
    run = (await _post(client, "/requests/take", {"checks": True})).json()["run"]
    body = {"id": sid, "run": run, "sources": [PAGE]}
    for wrong in (
        {"source": None},  # no page that says so
        {"against": ""},
        {"against": " \u200b\n"},
        {"against": "x" * 301},
        {"against": 1},
        {"against": [SAYS]},
    ):
        sent = body | {"facts": [AGAINST | wrong]}
        refused = await _post(client, "/requests/check-done", sent)
        assert refused.status_code == 422, (wrong, refused.text)
        with pytest.raises(ValidationError):
            social.DraftIn(id="new-own-1", text="x", sources=[PAGE], facts=sent["facts"])
    done = await _post(client, "/requests/check-done", body | {"facts": [AGAINST]})
    assert done.status_code == 200, done.text
    assert (await _post(client, "/slot", {"id": sid})).json()["facts"] == [AGAINST]


def test_a_source_left_out_takes_its_against_along() -> None:
    bad = PAGE | {"url": "https://evil.example/x"}
    facts = [AGAINST, AGAINST | {"source": 1}]
    state, sid = _drafted(sources=[bad, OTHER], facts=facts)
    detail = social.slot_detail(state, sid)
    assert detail["sources"] == [OTHER]
    assert detail["facts"] == [SHOWN | {"source": None}, AGAINST | {"source": 0}]


@pytest.mark.parametrize(
    ("sources", "facts", "named"),
    [
        # Only facts it disagrees with name the first page.
        ([PAGE, OTHER], [AGAINST, AGAINST], [OTHER]),
        ([PAGE], [AGAINST], []),
        # It also backs another fact.
        ([PAGE, OTHER], [AGAINST, FACT], [PAGE, OTHER]),
        # At most two are counted after the page is left out.
        ([PAGE, OTHER, THIRD], [AGAINST, FACT | {"source": 2}], [OTHER, THIRD]),
        # The same page listed twice is one page.
        ([PAGE, OTHER, PAGE], [AGAINST], [OTHER]),
        # So is another part of it, whichever of the two the fact names; a query is not a part.
        ([PART, OTHER, PAGE], [AGAINST], [OTHER]),
        ([PAGE, OTHER, PART], [AGAINST], [OTHER]),
        ([PART, PAGE], [AGAINST, FACT | {"source": 1}], [PART, PAGE]),
        ([PAGE, VIEW], [AGAINST], [VIEW]),
    ],
)
def test_the_first_comment_leaves_out_a_page_that_disagrees(
    sources: list[Any], facts: list[Any], named: list[Any]
) -> None:
    state, sid = _drafted(sources=sources, facts=facts)
    detail = social.slot_detail(state, sid)
    lines = "\n".join(f"{page['title']}: {page['url']}" for page in named)
    assert detail["first_comment_text"] == (f"Sources:\n{lines}" if named else None)
    assert detail["sources"] == sources  # the private list keeps every page


@pytest.mark.parametrize("ends", ["failed", "queued", "claimed"])
def test_a_first_check_with_no_result_says_the_draft_was_edited(ends: str) -> None:
    state, sid = _drafted(sources=[OTHER], facts=[FACT])

    def stale(text: str | None) -> bool:
        if text is not None:
            social.edit_draft(state, sid, text, None, NOW)
        detail = social.slot_detail(state, sid)
        assert detail["facts"] == [SHOWN] and "written_hash" not in detail["draft"]
        named = OTHER["url"] in (detail["first_comment_text"] or "")
        assert named is not detail["check"]["stale"]
        return detail["check"]["stale"]

    social.queue_check(state, sid, NOW)
    if ends != "queued":
        run = social.take_check(state, NOW)["run"]
    if ends == "failed":
        bad = social.RequestDoneIn(id=sid, run=run, ok=False, error="the model was down")
        social.finish_request(state, bad, NOW)
    assert stale(None) is False
    assert stale("Drafted words\n\n#Fabric #PowerBI\n") is False
    assert stale("Drafted word") is True
    assert stale("Drafted word, twice edited") is True
    assert stale("Drafted words") is False  # undone by hand
    social.edit_draft(state, sid, "Other words", None, NOW)
    # A save and a load keep it, and the release before this one reads the file.
    state = social.State.model_validate_json(state.model_dump_json())
    assert stale(None) is True
    assert OldState.model_validate_json(state.model_dump_json()).drafts[sid].edited is True


def test_a_first_check_of_the_owners_own_text_is_never_stale() -> None:
    state, sid = _written()
    social.edit_draft(state, sid, "Other words of mine", None, NOW)
    social.queue_check(state, sid, NOW)
    assert social.slot_detail(state, sid)["check"]["stale"] is False


def test_the_words_the_screen_knows_a_cancel_by() -> None:
    # ``postText.ts`` compares with this exact text; change both or neither.
    assert social.CANCELLED == "You cancelled this draft"
    screen = Path(__file__).parents[2] / "ae_omni_extension/web/src/social/postText.ts"
    assert f'"{social.CANCELLED}"' in screen.read_text(encoding="utf-8")


# ── 5. the check ────────────────────────────────────────────────────────────


def _check_done(state: social.State, now: datetime, **found: Any) -> dict[str, Any]:
    taken = social.take_check(state, now)
    body = social.CheckDoneIn(id=taken["id"], run=taken["run"], **found)
    social.finish_check(state, body, now)
    return taken


async def test_a_check_runs_end_to_end_and_never_changes_the_text(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    sid = (await _post_new(client, text="My words #Fabric")).json()["id"]
    queued = (await _post(client, "/check", {"id": sid})).json()
    assert queued["id"] == sid and queued["check"]["state"] == "queued"
    assert set(queued["check"]) == {"state", "error", "at", "stale", "hashtags"}
    assert (await _post(client, "/check", {"id": sid})).status_code == 409
    # An older drafter sends an empty body: it never sees the check.
    assert (await _post(client, "/requests/take", {})).json() == {}
    taken = (await _post(client, "/requests/take", {"checks": True})).json()
    assert taken == {
        "id": sid,
        "run": taken["run"],
        "kind": "check",
        "platform": "linkedin",
        "post_kind": "own",
        "text": "My words #Fabric",
        "hashtags_wanted": False,
    }
    assert (await _post(client, "/requests/take", {"checks": True})).json() == {}
    found = {
        "id": sid,
        "run": taken["run"],
        "sources": [PAGE],
        "facts": [FACT],
        "hashtags": ["#Fabric", "#DataEngineering"],
    }
    foreign = await _post(client, "/requests/check-done", found | {"run": "stale"})
    assert foreign.status_code == 409, foreign.text
    done = await _post(client, "/requests/check-done", found)
    assert done.status_code == 200, done.text
    assert (await _post(client, "/requests/check-done", found)).status_code == 409
    detail = (await _post(client, "/slot", {"id": sid})).json()
    assert detail["draft"]["text"] == "My words #Fabric"
    assert detail["sources"] == [PAGE] and detail["facts"] == [SHOWN]
    check = detail["check"]
    assert (check["state"], check["stale"], check["error"]) == ("done", False, None)
    assert check["hashtags"] == ["#DataEngineering"]  # the text already has the other
    await _post(client, "/draft", {"id": sid, "text": "Changed words"})
    detail = (await _post(client, "/slot", {"id": sid})).json()
    assert detail["check"]["stale"] is True and detail["sources"] == [PAGE]


def test_a_check_reads_the_text_it_was_handed() -> None:
    state, sid = _written("First words")
    social.queue_check(state, sid, NOW)
    taken = social.take_check(state, NOW)
    social.edit_draft(state, sid, "Second words", None, NOW)
    social.finish_check(state, social.CheckDoneIn(id=sid, run=taken["run"]), NOW)
    assert social.slot_detail(state, sid)["check"]["stale"] is True


@pytest.mark.parametrize(
    ("before", "after", "stale"),
    [
        ("Some words", "Some words\n\n#Data #Fabric", False),
        ("Some words\n\n#Data", "Some words\n\n#Data #Fabric #SQL", False),
        ("Some words\n\n#Data", "Some words", False),
        ("Some words\n#Data\nmore words", "Some words\nmore words", False),
        ("Some words", "Some words  \n\n ", False),
        ("Some words", "Some word", True),
        ("Some words", "Other words\n\n#Data", True),
        ("Some words", "Some words\n\nSee #Data", True),
        ("Some words about #Data", "Some words about #Fabric", True),
        ("Some words", "Some words\n#1", True),
        ("One line\nTwo", "Two\nOne line", True),
    ],
)
def test_adding_hashtags_leaves_a_check_current_and_a_changed_word_does_not(
    before: str, after: str, stale: bool
) -> None:
    state, sid = _written(before)
    social.queue_check(state, sid, NOW)
    _check_done(state, NOW, hashtags=["#Data", "#Fabric"])
    social.edit_draft(state, sid, after, None, NOW)
    check = social.slot_detail(state, sid)["check"]
    assert check["stale"] is stale
    assert not {"#Data", "#Fabric"} & set(check["hashtags"]) & set(after.split())


def test_a_long_line_of_hashtags_is_read_quickly() -> None:
    started = time.process_time()  # a busy machine's waits do not count
    social_sources.text_hash("#aa " * 1500 + "!")
    social_sources.text_hash("#" + "a" * 6000 + "!")
    assert time.process_time() - started < 1


def test_draft_requests_go_before_checks_and_hashtags_are_for_linkedin() -> None:
    state, sid = _written()
    social.queue_check(state, sid, NOW)
    assert social.takeable(state, NOW)[0] is False
    assert social.takeable(state, NOW, checks=True)[0] is True
    assert social.take_request(state, NOW) == {}
    assert social.take_check(state, NOW)["hashtags_wanted"] is True
    state, sid = _written(platform="yt_community")
    social.queue_check(state, sid, NOW)
    assert social.take_check(state, NOW)["hashtags_wanted"] is False


async def test_take_hands_the_draft_over_first(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    sid = (await _post_new(client, text="Words")).json()["id"]
    await _post(client, "/check", {"id": sid})
    asked = (await _post_new(client, note=NOTE)).json()["id"]
    first = (await _post(client, "/requests/take", {"checks": True})).json()
    second = (await _post(client, "/requests/take", {"checks": True})).json()
    assert (first["id"], second["id"], second["kind"]) == (asked, sid, "check")


def test_a_check_is_refused_without_text_and_at_the_cap() -> None:
    state = _state()
    empty = social.add_post(state, _new(topic=TOPIC), NOW)
    assert "no saved text" in _refused(409, social.queue_check, state, empty, NOW)
    _refused(404, social.queue_check, state, "new-own-nope", NOW)
    ids = [social.add_post(state, _new(text=f"Text {n}"), NOW) for n in range(4)]
    for sid in ids[:3]:
        social.queue_check(state, sid, NOW)
    assert "Three checks" in _refused(409, social.queue_check, state, ids[3], NOW)
    # The cap of drafts is another one: a draft can still be asked for.
    asked = social.add_post(state, _new(topic=TOPIC), NOW)
    assert social.take_request(state, NOW)["id"] == empty
    assert social.take_request(state, NOW)["id"] == asked
    social.skip(state, ids[0], NOW)
    _refused(409, social.queue_check, state, ids[0], NOW)
    social.queue_check(state, ids[3], NOW)


def test_a_failed_or_lost_check_keeps_what_the_last_one_found() -> None:
    state, sid = _written()
    social.queue_check(state, sid, NOW)
    _check_done(state, NOW, sources=[PAGE], hashtags=["#Data"])
    social.queue_check(state, sid, NOW)
    run = social.take_check(state, NOW)["run"]
    fine = social.RequestDoneIn(id=sid, run=run, ok=True)
    assert "put-check" in _refused(422, social.finish_request, state, fine, NOW)
    bad = social.RequestDoneIn(id=sid, run=run, ok=False, error="the search was down")
    social.finish_request(state, bad, NOW)
    detail = social.slot_detail(state, sid)
    assert detail["check"]["state"] == "failed" and detail["sources"] == [PAGE]
    assert detail["check"]["error"] == "the search was down"
    social.queue_check(state, sid, NOW)
    run = social.take_check(state, NOW)["run"]
    late = NOW + timedelta(minutes=30)
    assert social.request_state(state.checks[sid], late) == "lost"
    _refused(409, social.finish_check, state, social.CheckDoneIn(id=sid, run=run), late)
    social.queue_check(state, sid, late)
    assert social.request_state(state.checks[sid], late + timedelta(hours=24)) == "expired"


def test_a_new_draft_drops_the_check_of_the_old_one() -> None:
    state, sid = _drafted(sources=[OTHER])
    social.queue_check(state, sid, NOW)
    _check_done(state, NOW, sources=[PAGE])
    assert social.slot_detail(state, sid)["sources"] == [PAGE]
    social.apply_drafts(state, [social.DraftIn(id=sid, text="New", sources=[OTHER])], [], NOW)
    detail = social.slot_detail(state, sid)
    assert detail["sources"] == [OTHER] and detail["check"] is None


@pytest.mark.parametrize(
    ("tags", "ok"),
    [
        (["#Data", "#Power_BI", "#ab"], True),
        (["Data"], False),
        (["#1Data"], False),
        (["#a"], False),
        (["#two words"], False),
        (["#Data\n"], False),
        (["#D\u00e4ta"], False),
        (["#" + "a" * 51], False),
        (["#Aa", "#Bb", "#Cc", "#Dd"], False),
    ],
)
def test_hashtags_are_checked(tags: list[str], ok: bool) -> None:
    if ok:
        assert social.CheckDoneIn(id="new-own-1", run="r", hashtags=tags).hashtags == tags
        return
    with pytest.raises(ValidationError):
        social.CheckDoneIn(id="new-own-1", run="r", hashtags=tags)


# ── nothing is left behind ──────────────────────────────────────────────────


def _busy() -> tuple[social.State, str, str]:
    """A post with a claimed draft request that has a pasted picture, and one with a check."""
    state = _state()
    asked = social.add_post(state, _new(note=NOTE, refs=_held(state, 1), pictures=True), NOW)
    social.take_request(state, NOW)
    checked = social.add_post(state, _new(text="Words"), NOW)
    social.queue_check(state, checked, NOW)
    social.take_check(state, NOW)
    return state, asked, checked


@pytest.mark.parametrize("close", ["skip", "posted"])
def test_closing_a_post_ends_its_work_and_reopening_brings_none_back(close: str) -> None:
    state, asked, checked = _busy()
    for sid in (asked, checked):
        if close == "skip":
            social.skip(state, sid, NOW)
        else:
            social.mark_posted(state, sid, None, NOW)
    assert state.refs == {}
    for claim in (state.draft_requests[asked], state.checks[checked]):
        assert social.request_state(claim, NOW) == "failed" and "closed" in (claim.error or "")
    for sid in (asked, checked):
        social.reopen(state, sid)
    assert social.request_state(state.checks[checked], NOW) == "failed"
    assert social.takeable(state, NOW, checks=True)[0] is False
    social.queue_check(state, checked, NOW)  # and a fresh one is welcome


def test_rescheduling_keeps_the_work_and_an_old_post_takes_it_along() -> None:
    state, asked, checked = _busy()
    for sid in (asked, checked):
        social.reschedule(state, sid, NOW + timedelta(days=5), NOW)
    assert social.request_state(state.checks[checked], NOW) == "claimed"
    assert social.request_state(state.draft_requests[asked], NOW) == "claimed"
    assert len(state.refs) == 1
    for sid in (asked, checked):
        del state.slots[sid]
    state = social.plan(state, NOW)
    assert (state.refs, state.checks, state.check_results, state.draft_requests) == ({},) * 4


# ── rollback ────────────────────────────────────────────────────────────────


class OldDraft(BaseModel):
    """The state models as they were on 2026-12-21, copied: what a rollback runs."""

    text: str = Field(max_length=6000)
    topic: str | None = Field(default=None, max_length=300)
    by: Literal["auto", "reid"]
    at: datetime
    audit_ok: bool | None = None
    edited: bool = False


class OldDraftRequest(BaseModel):
    topic: social.RequestTopic
    pictures: bool = False
    requested_at: datetime
    run: str | None = None
    claimed_at: datetime | None = None
    finished_at: datetime | None = None
    ok: bool | None = None
    error: str | None = Field(default=None, max_length=300)


class OldMadeVisual(BaseModel):
    id: str
    kind: Literal["diagram", "picture", "screenshot"]
    label: str
    sha: str
    diagram_url: str | None = None
    motion: bool = False


class OldVisualSet(BaseModel):
    candidates: list[OldMadeVisual]
    chosen: str
    at: datetime


class OldState(BaseModel):
    slots: dict[str, social.Slot] = {}
    drafts: dict[str, OldDraft] = {}
    visuals: dict[str, OldVisualSet] = {}
    draft_requests: dict[str, OldDraftRequest] = {}


def _full_state() -> tuple[social.State, str, str]:
    state, asked, checked = _busy()
    req = state.draft_requests[asked]
    req.picture_style, req.picture_count = "illustration", 2
    draft = state.drafts[checked]
    draft.sources = [social_sources.Source(**PAGE)]
    draft.facts = [social_sources.Fact(**FACT)]
    made = [("diagram", "Steps", "a" * 16, None)]
    social.apply_visuals(state, asked, made, NOW, req.run, styles=["sketch"])
    run = state.checks[checked].run
    found = {"sources": [PAGE], "facts": [FACT], "hashtags": ["#Data"]}
    social.finish_check(state, social.CheckDoneIn(id=checked, run=run, **found), NOW)
    return state, asked, checked


def test_the_server_before_this_reads_a_file_with_every_new_field() -> None:
    state, asked, checked = _full_state()
    text = state.model_dump_json()
    raw = json.loads(text)
    assert raw["refs"] and raw["checks"] and raw["check_results"]
    assert raw["draft_requests"][asked]["note"] == NOTE and raw["drafts"][checked]["sources"]
    assert raw["visuals"][asked]["candidates"][0]["style"] == "sketch"
    old = OldState.model_validate_json(text)
    assert old.draft_requests[asked].topic == TOPIC and old.drafts[checked].text == "Words"
    # What that server saves loads here again, with the new fields at their defaults.
    back = social.State.model_validate_json(old.model_dump_json())
    assert back.draft_requests[asked].note == "" and back.checks == {} and back.refs == {}


def test_a_value_only_a_newer_server_knows_never_costs_the_file() -> None:
    state, asked, checked = _full_state()
    raw = json.loads(state.model_dump_json())
    raw["draft_requests"][asked] |= {"picture_style": "hologram", "picture_count": 9}
    raw["visuals"][asked]["candidates"][0]["style"] = "oil"
    raw["check_results"][checked]["sources"][0]["url"] = "https://docs.example.com/x"
    back = social.State.model_validate(raw)
    assert back.draft_requests[asked].picture_style == "mix"
    assert back.visuals[asked].candidates[0].style is None


class OldFact(BaseModel):
    """A fact and the two lists as the first server that kept them reads them, copied."""

    text: str
    source: int | None = None


class OldSourced(BaseModel):
    sources: list[social_sources.Source] = []
    facts: list[OldFact] = []


def test_against_survives_no_rollback_but_never_costs_the_file() -> None:
    state, _, checked = _full_state()
    for held in (state.drafts[checked], state.check_results[checked]):
        held.facts = [social_sources.Fact(**AGAINST)]
    raw = json.loads(state.model_dump_json())
    for table in ("drafts", "check_results"):
        assert raw[table][checked]["facts"] == [AGAINST]
        old = OldSourced.model_validate(raw[table][checked])
        assert old.facts[0].text == FACT["text"] and old.facts[0].source == 0
        # What that server saves, a file with no such key, loads here again.
        raw[table][checked]["facts"] = [fact.model_dump() for fact in old.facts]
    back = social.State.model_validate(raw)
    assert social.slot_detail(back, checked)["facts"] == [SHOWN]


# ── the relay ───────────────────────────────────────────────────────────────


def _answering(answer: Any, status: int = 200) -> tuple[list[tuple[str, Any]], Any]:
    seen: list[tuple[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(status, json=answer)

    return seen, httpx.MockTransport(handler)


async def test_the_relay_waits_and_takes_with_and_without_checks() -> None:
    seen, transport = _answering({"ready": True})
    for checks, body in ((False, {}), (True, {"checks": True})):
        out = io.StringIO()
        code = await social_relay.run_wait_request(
            SETTINGS, checks=checks, transport=transport, out=out
        )
        assert code == 0 and json.loads(out.getvalue()) == {"ready": True}
        assert seen[-1] == (f"{API}/requests/wait", body)
        await social_relay.run_take_request(
            SETTINGS, checks=checks, transport=transport, out=io.StringIO()
        )
        assert seen[-1] == (f"{API}/requests/take", body)
    _, down = _answering({"error": {"message": "no"}}, 500)
    out = io.StringIO()
    assert await social_relay.run_wait_request(SETTINGS, transport=down, out=out) == 1
    assert "500" in out.getvalue() and "secret-token-3" not in out.getvalue()


async def test_the_relay_sends_a_check_and_a_style(tmp_path: Path) -> None:
    seen, transport = _answering({"ok": True})
    found = {"id": "new-own-1", "run": "r", "sources": [PAGE], "facts": [AGAINST], "hashtags": []}
    spec = tmp_path / "check.json"
    spec.write_text(json.dumps(found), encoding="utf-8")
    code = await social_relay.run_put_check(spec, SETTINGS, transport=transport, out=io.StringIO())
    assert code == 0 and seen[-1] == (f"{API}/requests/check-done", found)
    (tmp_path / "c.jpg").write_bytes(b"\xff\xd8\xff" + b"\x01" * 100)
    one = {"kind": "diagram", "label": "L", "full": "c.jpg", "preview": "c.jpg"}
    body = {"id": "new-own-1", "candidates": [one | {"style": "sketch"}, one]}
    spec.write_text(json.dumps(body), encoding="utf-8")
    code = await social_relay.run_put_visuals(
        spec, SETTINGS, transport=transport, out=io.StringIO()
    )
    assert code == 0
    first, second = seen[-1][1]["candidates"]
    assert first["style"] == "sketch" and "style" not in second


async def test_the_relay_writes_a_pasted_picture(tmp_path: Path) -> None:
    jpeg = _png(fmt="JPEG")
    seen, transport = _answering({"data": base64.b64encode(jpeg).decode("ascii")})
    target = tmp_path / "ref.jpg"
    args = ("new-own-1", "r", "0" * 16, target, SETTINGS)
    out = io.StringIO()
    assert await social_relay.run_ref_picture(*args, transport=transport, out=out) == 0
    assert target.read_bytes() == jpeg
    assert seen == [(f"{API}/requests/ref", {"id": "new-own-1", "run": "r", "ref": "0" * 16})]
    target.unlink()
    for answer, status in (({"data": "AAAA"}, 200), ({"error": {"message": "stale"}}, 409)):
        _, transport = _answering(answer, status)
        out = io.StringIO()
        assert await social_relay.run_ref_picture(*args, transport=transport, out=out) == 1
        assert not target.exists() and out.getvalue()


def test_the_relay_commands_reach_their_functions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[str, Any, Any]] = []

    def record(name: str) -> Any:
        async def call(*args: Any, **kwargs: Any) -> int:
            calls.append((name, args[:-1], kwargs))
            return 0

        return call

    for name in ("wait_request", "take_request", "put_check", "ref_picture"):
        monkeypatch.setattr(social_relay, f"run_{name}", record(name))
    out = str(tmp_path / "r.jpg")
    for argv in (
        ["wait-request"],
        ["wait-request", "--checks"],
        ["take-request"],
        ["take-request", "--checks"],
        ["put-check", "f.json"],
        ["ref-picture", "--id", "a", "--run", "b", "--ref", "c", "--out", out],
    ):
        assert social_relay.main(argv) == 0
    assert calls == [
        ("wait_request", (), {"checks": False}),
        ("wait_request", (), {"checks": True}),
        ("take_request", (), {"checks": False}),
        ("take_request", (), {"checks": True}),
        ("put_check", (Path("f.json"),), {}),
        ("ref_picture", ("a", "b", "c", Path(out)), {}),
    ]
