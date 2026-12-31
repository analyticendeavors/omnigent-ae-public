"""Social phase 2 (2026-12-04): Reid's own posts, his uploaded pictures, the full episode file."""

from __future__ import annotations

import base64
import io
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image

from ae_omni_policies import omni, social, social_made, social_relay, social_visual

TOOLS = [
    {
        "id": "diagram",
        "name": "Diagram tool",
        "url": "https://tools.example.com/diagram",
        "image": "https://tools.example.com/og-card-1200.jpg",
    }
]
OWNER = {"X-Forwarded-Email": "owner@example.com"}
OTHER_USER = {"X-Forwarded-Email": "user-b@example.com"}
# Wednesday 2026-11-11, 12:00 in Los Angeles.
NOW = datetime(2026, 11, 11, 20, 0, tzinfo=UTC)
VIDEO = "aaaaaaaaaaa"
SHORT = "sssssssssss"
URL = "https://example.sharepoint.com/sites/x/Shared%20Documents/short.mp4"
FULL_URL = "https://example.sharepoint.com/sites/x/Shared%20Documents/full.mp4"
PART = social_made.UPLOAD_PART_CHARS
TOKEN = "upload-token-1"
T = TOKEN


@pytest.fixture(autouse=True)
def _set_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    monkeypatch.setenv(social.TOOLS_ENV, json.dumps(TOOLS))
    monkeypatch.setenv(social.CHANNEL_IDS_ENV, json.dumps({"ae": "UCexample", "hc": "UCother"}))
    monkeypatch.setenv(social_visual.IMAGE_HOSTS_ENV, "tools.example.com")


@pytest.fixture()
def admin(ae_admins: set[str]) -> dict[str, str]:
    return OWNER


def _item(vid: str, kind: str, when: datetime, title: str = "A title") -> dict[str, Any]:
    return {
        "video_id": vid,
        "title": title,
        "kind": kind,
        "privacy": "public",
        "public_at": when.isoformat(),
        "live_state": "none",
        "duration_s": 600,
        "url": f"https://youtu.be/{vid}",
    }


def _uploads(when: datetime, items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "read_at": when.isoformat(),
        "channels": {
            "ae": {"ok": True, "error": None, "items": items or []},
            "hc": {"ok": True, "error": None, "items": []},
        },
    }


def _state(items: list[dict[str, Any]] | None = None) -> social.State:
    state = social.State()
    social.apply_uploads(state, social.UploadsPost.model_validate(_uploads(NOW, items)), NOW)
    return social.plan(state, NOW)


def _new(**fields: Any) -> social.NewPostIn:
    body = {
        "kind": "own",
        "platform": "linkedin",
        "channel": "ae",
        "due": (NOW + timedelta(days=3)).isoformat(),
        "text": "My own words",
    } | fields
    return social.NewPostIn.model_validate(body)


def _picture(fmt: str = "JPEG", size: tuple[int, int] = (900, 600), mode: str = "RGB") -> bytes:
    rng = random.Random(7)
    picture = Image.frombytes(
        mode, size, bytes(rng.getrandbits(8) for _ in range(size[0] * size[1] * len(mode)))
    )
    out = io.BytesIO()
    picture.save(out, fmt)
    return out.getvalue()


def _parts(data: bytes) -> list[str]:
    text = base64.b64encode(data).decode("ascii")
    return [text[i : i + PART] for i in range(0, len(text), PART)]


# ── own posts ───────────────────────────────────────────────────────────────


def test_an_own_post_is_a_manual_slot_with_reids_draft() -> None:
    state = _state()
    sid = social.add_post(state, _new(), NOW)
    assert sid.startswith("new-own-20261114-")
    slot = state.slots[sid]
    assert (slot.kind, slot.platform, slot.channel, slot.manual) == ("own", "linkedin", "ae", True)
    assert state.drafts[sid].by == "reid"
    assert state.drafts[sid].text == "My own words"
    detail = social.slot_detail(state, sid)
    assert detail["draft"]["text"] == "My own words"
    assert detail["kind"] == "own"


def test_an_empty_post_is_left_for_the_drafter() -> None:
    state = _state()
    sid = social.add_post(state, _new(kind="expert", text="   "), NOW)
    assert sid not in state.drafts
    assert sid in {row["id"] for row in social.week_context(state, NOW)["slots"]}


@pytest.mark.parametrize("kind", ["own", "expert", "tool", "video"])
def test_the_weeks_rebuild_keeps_every_manual_post_once(kind: str) -> None:
    state = _state([_item(VIDEO, "long", NOW - timedelta(days=1))])
    extra = {"tool": "diagram"} if kind == "tool" else {}
    extra |= {"video_id": VIDEO} if kind == "video" else {}
    sid = social.add_post(state, _new(kind=kind, **extra), NOW)
    due = state.slots[sid].due
    before = set(state.slots)
    for step in range(3):
        later = NOW + timedelta(hours=step)
        state = social.plan(state, later)
        assert state.slots[sid].due == due
        assert not state.slots[sid].orphan
    # A rules change makes the planner redo the week's tool and expert slots.
    social.apply_rules(state, social.RulesPatch(expert_per_week=2, li_weekly_target=5))
    state = social.plan(state, NOW)
    assert state.slots[sid].due == due
    assert sum(1 for s in state.slots.values() if s.manual) == 1
    assert set(state.slots) >= before - {
        s for s in before if s.startswith(("li-expert-", "li-tool-"))
    }


def test_a_video_promotion_shares_the_thumbnail_and_does_not_move_the_score() -> None:
    state = _state([_item(VIDEO, "long", NOW - timedelta(days=1))])
    score = social.score(state, NOW)
    sid = social.add_post(state, _new(kind="video", video_id=VIDEO, text=""), NOW)
    state = social.plan(state, NOW)
    row = social.slot_detail(state, sid)
    assert row["visual"] == {"kind": "thumbnail", "key": VIDEO}
    assert row["url"] == f"https://youtu.be/{VIDEO}"
    assert social.score(state, NOW)["promoted_of"] == score["promoted_of"]


def test_the_weeks_fill_counts_an_own_post() -> None:
    state = _state()
    rules = state.rules
    monday = NOW.date() + timedelta(days=7 - NOW.date().weekday())

    def planned_by_rule(current: social.State) -> int:
        return sum(
            1
            for s in social._week_li(current, monday)
            if not (s.kind == "expert" and (social._expert_n(s.id) or 0) > rules.expert_per_week)
        )

    base = planned_by_rule(state)
    busy = {social._local_date(s.due, rules) for s in social._week_li(state, monday)}
    free = next(day for d in range(7) if (day := monday + timedelta(days=d)) not in busy)
    due = datetime(free.year, free.month, free.day, 17, 0, tzinfo=UTC)
    social.add_post(state, _new(due=due.isoformat()), NOW)
    state = social.plan(state, NOW)
    # The planner's filler posts make up only what the rules and Reid's post leave short.
    assert len(social._week_li(state, monday)) == max(rules.li_weekly_target, base + 1)


@pytest.mark.parametrize(
    ("fields", "words"),
    [
        ({"due": (NOW - timedelta(minutes=1)).isoformat()}, "after now"),
        ({"due": (NOW + timedelta(days=29)).isoformat()}, "28 days"),
        ({"kind": "tool", "tool": "nope"}, "no tool"),
        ({"kind": "video", "video_id": "bbbbbbbbbbb"}, "not in that channel"),
    ],
)
def test_a_new_post_is_refused(fields: dict[str, Any], words: str) -> None:
    state = _state()
    with pytest.raises(social.SocialError) as caught:
        social.add_post(state, _new(**fields), NOW)
    assert caught.value.status == 422
    assert words in caught.value.message


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "tool"},
        {"kind": "own", "tool": "diagram"},
        {"kind": "video"},
        {"kind": "expert", "platform": "yt_community"},
        {"text": "x" * (social.MAX_DRAFT + 1)},
        {"surprise": 1},
        {"text": ""},
        {"text": "  \n "},
        {"due": "2026-11-14T09:00:00"},
    ],
)
def test_a_new_post_body_is_checked(fields: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _new(**fields)


# ── Draft it for me (phase 3) ───────────────────────────────────────────────


def test_a_topic_lifts_the_empty_text_refusal_for_an_own_post() -> None:
    state = _state()
    sid = social.add_post(state, _new(text="", topic="  A post about planning  "), NOW)
    assert sid not in state.drafts
    req = state.draft_requests[sid]
    assert (req.topic, req.pictures, req.requested_at) == ("A post about planning", False, NOW)
    row = social._slot_row(state, state.slots[sid], NOW)
    assert row["draft_request"]["state"] == "queued"
    assert row["draft_request"]["topic"] == "A post about planning"


def test_the_slot_and_its_request_are_made_together() -> None:
    state = _state()
    sid = social.add_post(state, _new(text="", topic="Planning", pictures=True), NOW)
    assert sid in state.slots and state.draft_requests[sid].pictures
    # On a YouTube Community post there are no made pictures to ask for.
    yt = social.add_post(
        state, _new(text="", topic="Planning", pictures=True, platform="yt_community"), NOW
    )
    assert not state.draft_requests[yt].pictures
    # A refusal (here the cap) leaves no slot behind: the store saves nothing on a raise.
    store = social.SocialStore()
    for _ in range(social.MAX_ACTIVE_REQUESTS):
        store.mutate(lambda s: social.add_post(s, _new(text="", topic="Planning"), NOW), now=NOW)
    before = set(store.read().slots)
    with pytest.raises(social.SocialError) as caught:
        store.mutate(lambda s: social.add_post(s, _new(text="", topic="Planning"), NOW), now=NOW)
    assert caught.value.status == 409
    assert set(store.read().slots) == before


@pytest.mark.parametrize(
    "fields",
    [
        {"text": "", "topic": "x" * (social.MAX_REQUEST_TOPIC + 1)},
        {"text": "", "topic": "first line\nsecond line"},
        {"text": "", "topic": "a bell \x07 here"},
        {"text": "", "topic": "   "},
        {"text": "Words", "topic": "Planning"},
        {"kind": "expert", "text": "", "topic": "Planning"},
    ],
)
def test_a_draft_topic_is_checked(fields: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _new(**fields)


def test_a_topic_of_the_full_length_is_taken() -> None:
    body = _new(text="", topic="x" * social.MAX_REQUEST_TOPIC)
    assert body.topic is not None and len(body.topic) == social.MAX_REQUEST_TOPIC


async def _seed(client: httpx.AsyncClient) -> None:
    now = datetime.now(UTC)
    body = _uploads(now, [_item(VIDEO, "long", now - timedelta(days=1))])
    got = await client.post("/v1/ae/social/uploads", json=body, headers=OWNER)
    assert got.status_code == 200, got.text


async def _post_new(client: httpx.AsyncClient, **fields: Any) -> httpx.Response:
    body = {
        "kind": "own",
        "platform": "linkedin",
        "channel": "hc",
        "due": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
        "text": "Hello",
    } | fields
    return await client.post("/v1/ae/social/new", json=body, headers=OWNER)


async def test_the_new_route_answers_the_slot_and_the_card_lists_it(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    await _seed(client)
    got = await _post_new(client)
    assert got.status_code == 200, got.text
    row = got.json()
    assert row["kind"] == "own" and row["channel"] == "hc"
    assert row["draft"]["by"] == "reid" and row["draft_by"] == "reid"
    page = (await client.get("/v1/ae/social", headers=OWNER)).json()
    assert row["id"] in {r["id"] for r in page["slots"]}
    again = await client.post("/v1/ae/social/slot", json={"id": row["id"]}, headers=OWNER)
    assert again.json() == row
    late = await _post_new(client, due=(datetime.now(UTC) - timedelta(hours=1)).isoformat())
    assert late.status_code == 422, late.text


async def test_the_new_routes_are_admin_only(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    body = {"id": "new-own-20261114-abcdef", "token": TOKEN, "part": 0, "parts": 1, "data": "AAAA"}
    for path, payload in (
        ("/v1/ae/social/new", {"kind": "own", "platform": "linkedin", "channel": "ae",
                               "due": "2030-01-01T00:00:00Z", "text": "Hi"}),
        ("/v1/ae/social/upload-picture", body),
    ):  # fmt: skip
        refused = await client.post(path, json=payload, headers=OTHER_USER)
        assert refused.status_code == 403, refused.text


# ── uploaded pictures ───────────────────────────────────────────────────────


async def _upload(
    client: httpx.AsyncClient, sid: str, parts: list[str], token: str = TOKEN
) -> httpx.Response:
    got: httpx.Response | None = None
    for n, data in enumerate(parts):
        body = {"id": sid, "token": token, "part": n, "parts": len(parts), "data": data}
        got = await client.post("/v1/ae/social/upload-picture", json=body, headers=OWNER)
        if n < len(parts) - 1:
            assert got.json() == {"ok": True, "id": sid, "received": n + 1, "parts": len(parts)}
    assert got is not None
    return got


async def _whole(client: httpx.AsyncClient, sid: str, query: str = "") -> bytes:
    head = (await client.get(f"/v1/ae/social/visual/{sid}/0{query}", headers=OWNER)).json()
    parts = [head["data"]]
    for part in range(1, head["parts"]):
        got = await client.get(f"/v1/ae/social/visual/{sid}/{part}{query}", headers=OWNER)
        parts.append(got.json()["data"])
    return base64.b64decode("".join(parts))


@pytest.mark.parametrize(("fmt", "mode"), [("JPEG", "RGB"), ("PNG", "RGBA")])
async def test_a_good_upload_becomes_the_chosen_picture(
    client: httpx.AsyncClient, admin: dict[str, str], fmt: str, mode: str
) -> None:
    await _seed(client)
    sid = (await _post_new(client)).json()["id"]
    parts = _parts(_picture(fmt, mode=mode))
    assert len(parts) > 2
    done = await _upload(client, sid, parts)
    assert done.status_code == 200, done.text
    answer = done.json()
    assert answer["c"] == "c1" and answer["ok"] is True
    row = (await client.post("/v1/ae/social/slot", json={"id": sid}, headers=OWNER)).json()
    assert row["visuals"] == [
        {"id": "c1", "kind": "picture", "label": "Your picture", "key": answer["sha"]}
    ]
    assert row["visual"] == {"kind": "made", "key": f"c1:{answer['sha']}"}
    assert row["visual_choice"] == "c1" and row["visual_choice_by"] == "reid"
    stored = await _whole(client, sid)
    assert stored.startswith(social_made.JPEG_MAGIC)
    assert Image.open(io.BytesIO(stored)).size == (900, 600)
    preview = await _whole(client, sid, "?preview=1")
    assert Image.open(io.BytesIO(preview)).size == (360, 240)


async def test_a_second_upload_replaces_the_first_and_joins_made_pictures(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    await _seed(client)
    sid = (await _post_new(client, kind="expert", channel="ae")).json()["id"]
    made = [
        {
            "kind": "diagram",
            "label": "Made",
            "full": base64.b64encode(b"\xff\xd8\xff" + b"1" * 500).decode(),
            "preview": base64.b64encode(b"\xff\xd8\xff" + b"2" * 50).decode(),
        }
    ]
    got = await client.post(
        "/v1/ae/social/visuals", json={"id": sid, "candidates": made}, headers=OWNER
    )
    assert got.status_code == 200, got.text
    first = (await _upload(client, sid, _parts(_picture(size=(40, 30))))).json()
    second = (await _upload(client, sid, _parts(_picture(size=(50, 30))))).json()
    assert first["c"] == second["c"] == "c2"
    assert first["sha"] != second["sha"]
    row = (await client.post("/v1/ae/social/slot", json={"id": sid}, headers=OWNER)).json()
    assert [v["label"] for v in row["visuals"]] == ["Made", "Your picture"]
    assert row["visual_choice"] == "c2"


async def test_a_videos_own_picture_stays_a_choice_beside_an_upload(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    await _seed(client)
    thumb = b"\xff\xd8\xff" + b"t" * 900
    head = {"content-type": "image/jpeg"}
    social_visual.reset_cache(
        httpx.MockTransport(lambda _: httpx.Response(200, content=thumb, headers=head))
    )
    try:
        made = await _post_new(client, kind="video", channel="ae", video_id=VIDEO, text="")
        post = made.json()
        sid = post["id"]
        assert "visuals" not in post and post["visual"]["kind"] == "thumbnail"
        sha = (await _upload(client, sid, _parts(_picture(size=(40, 30))))).json()["sha"]

        async def read() -> dict[str, Any]:
            got = await client.post("/v1/ae/social/slot", json={"id": sid}, headers=OWNER)
            return dict(got.json())

        async def pick(choice: str) -> int:
            body = {"id": sid, "choice": choice}
            url = "/v1/ae/social/visual-choice"
            return (await client.post(url, json=body, headers=OWNER)).status_code

        row = await read()
        own = {"id": "c0", "kind": "picture", "label": "The video's own picture", "key": VIDEO}
        assert [v["id"] for v in row["visuals"]] == ["c1", "c0"] and row["visuals"][1] == own
        assert row["visual_choice"] == "c1"
        assert await _whole(client, sid, "?c=c0&preview=true") == thumb
        assert await pick("c0") == 200
        row = await read()
        assert row["visual_choice"] == "c0"
        assert row["visual"] == {"kind": "made", "key": f"c0:{VIDEO}"}
        assert await _whole(client, sid) == thumb
        # A server from before the choice reads the set as "no picture", never as a broken one.
        kept = social.store().read().visuals[sid]
        assert kept.chosen == "none" and kept.own is True
        assert await pick("c1") == 200
        row = await read()
        assert row["visual"]["key"] == f"c1:{sha}"
        assert await pick("none") == 200
        row = await read()
        assert row["visual_choice"] == "none" and "visual" not in row
    finally:
        social_visual.reset_cache(None)


def test_a_picture_set_from_before_the_own_choice_still_loads() -> None:
    one = {"id": "c1", "kind": "picture", "label": "Your picture", "sha": "0" * 16}
    old = {"candidates": [one], "chosen": "none", "at": NOW.isoformat()}
    assert social.VisualSet.model_validate(old).own is False


async def test_an_upload_with_the_wrong_magic_bytes_is_refused(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    await _seed(client)
    sid = (await _post_new(client)).json()["id"]
    gif = b"GIF89a" + b"\x00" * 600
    got = await _upload(client, sid, _parts(gif))
    assert got.status_code == 400, got.text
    assert "not a JPEG or PNG" in got.text
    # A PNG header over JPEG bytes is read as what the header says, and refused.
    fake = social_made.PNG_MAGIC + _picture()[8:]
    got = await _upload(client, sid, _parts(fake))
    assert got.status_code == 400, got.text


async def test_an_upload_for_a_closed_post_is_refused(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    await _seed(client)
    sid = (await _post_new(client)).json()["id"]
    skipped = await client.post("/v1/ae/social/skip", json={"id": sid}, headers=OWNER)
    assert skipped.status_code == 200, skipped.text
    got = await _upload(client, sid, _parts(_picture(size=(20, 20))))
    assert got.status_code == 409, got.text
    gone = await _upload(client, "new-own-20991231-abcdef", _parts(_picture(size=(20, 20))))
    assert gone.status_code == 404, gone.text


async def test_a_missing_part_is_refused_by_the_route(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    await _seed(client)
    sid = (await _post_new(client)).json()["id"]
    parts = _parts(_picture())
    send = [(0, parts[0]), (2, parts[2])]
    answers = [
        await client.post(
            "/v1/ae/social/upload-picture",
            json={"id": sid, "token": TOKEN, "part": n, "parts": len(parts), "data": data},
            headers=OWNER,
        )
        for n, data in send
    ]
    assert answers[0].status_code == 200
    assert answers[1].status_code == 409, answers[1].text
    assert "missing" in answers[1].text


def test_the_parts_buffer_refuses_gaps_order_expiry_and_bad_lengths() -> None:
    held = social_made.UploadParts()
    a, b = "A" * PART, "BBBB"
    assert held.add("s1", T, 0, 2, a, now=0) is None
    assert held.add("s1", T, 1, 2, b, now=1) == a + b
    held.done("s1", T)
    # Out of order: part 1 with nothing held.
    with pytest.raises(social_made.MadeError) as caught:
        held.add("s1", T, 1, 2, b, now=2)
    assert caught.value.status == 409
    # A missing part: 0, then 2 of 3.
    held.add("s1", T, 0, 3, a, now=3)
    with pytest.raises(social_made.MadeError) as caught:
        held.add("s1", T, 2, 3, b, now=4)
    assert caught.value.status == 409
    # The part count changing mid-upload.
    held.add("s1", T, 0, 3, a, now=5)
    with pytest.raises(social_made.MadeError):
        held.add("s1", T, 1, 4, a, now=6)
    # A part after the ten minutes.
    held.add("s1", T, 0, 2, a, now=10)
    with pytest.raises(social_made.MadeError) as caught:
        held.add("s1", T, 1, 2, b, now=10 + social_made.UPLOAD_TTL_S + 1)
    assert caught.value.status == 409 and "minutes" in caught.value.message
    # A short middle part, and a length that is not a multiple of 4.
    with pytest.raises(social_made.MadeError) as caught:
        held.add("s1", T, 0, 2, "AAAA", now=20)
    assert caught.value.status == 400
    with pytest.raises(social_made.MadeError):
        held.add("s1", T, 0, 1, "AAA", now=21)
    # Part 0 restarts an upload; only a few uploads are held at once.
    for n in range(social_made.UPLOAD_PENDING + 1):
        held.add(f"slot{n}", T, 0, 2, a, now=30)
    with pytest.raises(social_made.MadeError):
        held.add("slot0", T, 1, 2, b, now=31)
    assert held.add(f"slot{social_made.UPLOAD_PENDING}", T, 1, 2, b, now=31) == a + b


def test_a_picture_over_the_size_limit_is_refused() -> None:
    big = social_made.JPEG_MAGIC + b"\x00" * social_visual.MAX_BYTES
    with pytest.raises(social_made.MadeError) as caught:
        social_made.picture_from_upload(base64.b64encode(big).decode())
    assert caught.value.status == 400 and "limit" in caught.value.message


def test_an_upload_too_big_for_the_route_is_refused_by_its_part_count() -> None:
    text_len = len(base64.b64encode(b"\x00" * (social_visual.MAX_BYTES + 1)))
    assert -(-text_len // PART) <= social_made.UPLOAD_MAX_PARTS  # the size check catches it
    too_many = social_made.UPLOAD_MAX_PARTS + 1
    from ae_omni_policies.router import _SocialPicturePart

    with pytest.raises(ValueError):
        _SocialPicturePart(id="new-own-x", token=TOKEN, part=0, parts=too_many, data="AAAA")
    with pytest.raises(ValueError):
        _SocialPicturePart(id="new-own-x", token=TOKEN, part=2, parts=2, data="AAAA")
    with pytest.raises(ValueError):
        _SocialPicturePart(id="new-own-x", token="short", part=0, parts=1, data="AAAA")


@pytest.mark.parametrize(
    "data",
    [b"not base64 at all!", base64.b64encode(social_made.JPEG_MAGIC + b"\x00" * 64)],
)
def test_an_unreadable_picture_is_refused(data: bytes) -> None:
    with pytest.raises(social_made.MadeError) as caught:
        social_made.picture_from_upload(data.decode())
    assert caught.value.status == 400


def test_a_huge_picture_is_scaled_and_its_metadata_dropped() -> None:
    picture = Image.new("RGB", (3200, 1000), (10, 120, 200))
    exif = Image.Exif()
    exif[0x010F] = "Camera maker"
    out = io.BytesIO()
    picture.save(out, "JPEG", exif=exif)
    full, preview = social_made.picture_from_upload(base64.b64encode(out.getvalue()).decode())
    stored = Image.open(io.BytesIO(full))
    assert stored.size == (1600, 500)
    assert not stored.getexif()
    assert len(full) <= social_made.MAX_FULL_BYTES
    assert len(preview) <= social_made.MAX_PREVIEW_BYTES


# ── the full episode file ───────────────────────────────────────────────────


def _short_state() -> social.State:
    return _state([_item(SHORT, "short", NOW + timedelta(days=1)), _item(VIDEO, "long", NOW)])


def test_media_keeps_the_full_file_and_the_slot_shows_it() -> None:
    state = _short_state()
    short = next(s for s in state.slots.values() if s.kind == "short")
    assert "full_file" not in social.slot_detail(state, short.id)["collab_steps"]
    body = {
        "items": [
            {
                "video_id": SHORT,
                "li_file_url": URL,
                "full_file_name": "Episode 4.mp4",
                "full_file_url": FULL_URL,
            }
        ]
    }
    social.apply_media(state, social.MediaPost.model_validate(body), NOW)
    assert state.media[SHORT].full_file_url == FULL_URL
    steps = social.slot_detail(state, short.id)["collab_steps"]
    assert steps["video"] == {"name": None, "url": URL}
    assert steps["full_file"] == {"name": "Episode 4.mp4", "url": FULL_URL}
    # A later entry without the fields keeps them.
    later = {"items": [{"video_id": SHORT, "full_video_id": VIDEO}]}
    social.apply_media(state, social.MediaPost.model_validate(later), NOW)
    assert state.media[SHORT].full_file_name == "Episode 4.mp4"
    assert state.media[SHORT].full_video_id == VIDEO
    # The same link sent again with no name keeps the name (review round 2).
    again = {"items": [{"video_id": SHORT, "full_file_url": FULL_URL}]}
    social.apply_media(state, social.MediaPost.model_validate(again), NOW)
    assert state.media[SHORT].full_file_name == "Episode 4.mp4"
    # A new link with no name clears the old name, which named another file.
    moved = {"items": [{"video_id": SHORT, "full_file_url": FULL_URL + "2"}]}
    social.apply_media(state, social.MediaPost.model_validate(moved), NOW)
    assert state.media[SHORT].full_file_url == FULL_URL + "2"
    assert state.media[SHORT].full_file_name is None


@pytest.mark.parametrize(
    "entry",
    [
        {"full_file_url": "https://example.com/full.mp4"},
        {"full_file_name": "a/b.mp4"},
        {"full_file_name": "x" * 201},
    ],
)
def test_the_full_file_fields_are_checked(entry: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        social.MediaIn.model_validate({"video_id": SHORT, **entry})


def test_a_record_saved_before_the_full_file_still_loads() -> None:
    record = social.ShortMedia.model_validate({"li_file_url": URL, "at": NOW.isoformat()})
    assert record.full_file_url is None and record.full_file_name is None


def test_the_relay_passes_the_full_file_through_and_leaves_absent_fields_out() -> None:
    given = {
        "items": [
            {"video_id": SHORT, "full_file_name": "Full.mp4", "full_file_url": FULL_URL},
            {"video_id": VIDEO, "li_file_url": URL},
        ]
    }
    assert social_relay.media_body(given) == given
    with pytest.raises(social_relay.RelayError):
        social_relay.media_body({"items": [{"video_id": SHORT, "surprise": 1}]})


async def test_put_media_sends_the_full_file(tmp_path: Path) -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"saved": [SHORT], "ignored": []})

    file = tmp_path / "media.json"
    entry = {"video_id": SHORT, "full_video_id": None, "full_file_url": FULL_URL}
    file.write_text(json.dumps({"items": [entry]}), encoding="utf-8")
    settings = omni.Settings(server_url="https://omni.test", token="t")
    code = await social_relay.run_put_media(
        file, settings, transport=httpx.MockTransport(handler), out=io.StringIO()
    )
    assert code == 0
    assert seen == [{"items": [{"video_id": SHORT, "full_file_url": FULL_URL}]}]
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"items": [{"video_id": SHORT, "x": 1}]}), encoding="utf-8")
    out = io.StringIO()
    assert await social_relay.run_put_media(bad, settings, out=out) == 1
    assert "contract" in out.getvalue()


async def test_the_media_route_stores_the_full_file(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    now = datetime.now(UTC)
    body = _uploads(now, [_item(SHORT, "short", now + timedelta(days=1))])
    assert (await client.post("/v1/ae/social/uploads", json=body, headers=OWNER)).is_success
    media = {"items": [{"video_id": SHORT, "full_file_name": "F.mp4", "full_file_url": FULL_URL}]}
    got = await client.post("/v1/ae/social/media", json=media, headers=OWNER)
    assert got.json()["saved"] == [SHORT], got.text
    page = (await client.get("/v1/ae/social", headers=OWNER)).json()
    short = next(r["id"] for r in page["slots"] if r["kind"] == "short")
    row = (await client.post("/v1/ae/social/slot", json={"id": short}, headers=OWNER)).json()
    assert row["collab_steps"]["full_file"] == {"name": "F.mp4", "url": FULL_URL}


# ── review round 1 (2026-12-04) ─────────────────────────────────────────────


async def test_the_new_route_refuses_a_naive_time_a_textless_own_post_and_past_the_view(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    await _seed(client)
    naive = (datetime.now(UTC) + timedelta(days=2)).replace(tzinfo=None).isoformat()
    assert (await _post_new(client, due=naive)).status_code == 422
    assert (await _post_new(client, text="  ")).status_code == 422
    far = await _post_new(client, due=(datetime.now(UTC) + timedelta(days=29)).isoformat())
    assert far.status_code == 422 and "28 days" in far.text
    # The furthest a post may go is still in the view the card reads.
    edge = await _post_new(client, due=(datetime.now(UTC) + timedelta(days=27)).isoformat())
    assert edge.status_code == 200, edge.text
    page = (await client.get("/v1/ae/social", headers=OWNER)).json()
    assert edge.json()["id"] in {r["id"] for r in page["slots"]}
    assert social.NEW_POST_DAYS == social.VIEW_DAYS


def test_a_phone_photo_is_turned_upright() -> None:
    picture = Image.new("RGB", (80, 40), (200, 30, 30))
    picture.paste((30, 30, 200), (0, 0, 40, 40))  # the left half blue
    exif = Image.Exif()
    exif[0x0112] = 6  # stored sideways: turn 90 degrees clockwise to show
    out = io.BytesIO()
    picture.save(out, "JPEG", exif=exif, quality=95)
    full, _ = social_made.picture_from_upload(base64.b64encode(out.getvalue()).decode())
    stored = Image.open(io.BytesIO(full))
    assert stored.size == (40, 80)
    assert not stored.getexif().get(0x0112)
    top = stored.getpixel((20, 10))
    assert isinstance(top, tuple) and top[2] > 150 and top[0] < 100  # blue now on top


def _encoded(picture: Image.Image, fmt: str = "PNG") -> str:
    out = io.BytesIO()
    picture.save(out, fmt)
    return base64.b64encode(out.getvalue()).decode()


def test_palette_alpha_and_wide_grey_pictures_keep_their_tones() -> None:
    # "PA": a palette picture with alpha; the clear half lands on white.
    pa = Image.new("RGBA", (20, 10), (0, 0, 0, 0))
    pa.paste((0, 0, 255, 255), (0, 0, 10, 10))
    pa = pa.convert("PA")
    assert pa.mode == "PA"  # PNG cannot carry "PA", so the flattening step takes it directly
    stored = social_made._flatten(pa)
    left, right = stored.getpixel((3, 5)), stored.getpixel((16, 5))
    assert left == (0, 0, 255) and right == (255, 255, 255)
    # A palette PNG with a clear colour (tRNS) lands on white too, through the whole upload.
    p = Image.new("P", (20, 10), 0)
    p.putpalette([0, 0, 0, 0, 0, 255])
    p.paste(1, (0, 0, 10, 10))
    p.info["transparency"] = 0
    full, _ = social_made.picture_from_upload(_encoded(p))
    shown = Image.open(io.BytesIO(full)).convert("RGB")
    blue, clear = shown.getpixel((3, 5)), shown.getpixel((16, 5))
    assert isinstance(blue, tuple) and isinstance(clear, tuple)
    assert blue[2] > 200 and blue[0] < 60 and min(clear) > 230
    # 16-bit grey: mid grey stays mid grey, not clipped to white.
    grey = Image.new("I;16", (10, 10), 32768)
    full, _ = social_made.picture_from_upload(_encoded(grey))
    shade = Image.open(io.BytesIO(full)).convert("L").getpixel((5, 5))
    assert isinstance(shade, int) and 110 < shade < 145


def test_the_pixel_cap_is_16_megapixels() -> None:
    assert social_made.UPLOAD_MAX_PIXELS == 16_000_000
    picture = Image.new("L", (4001, 4000), 0)
    with pytest.raises(social_made.MadeError) as caught:
        social_made.picture_from_upload(_encoded(picture))
    assert "too large" in caught.value.message


def test_two_uploads_to_one_post_never_splice() -> None:
    held = social_made.UploadParts()
    a0, a1, b0, b1 = "A" * PART, "AAAA", "B" * PART, "BBBB"
    held.add("s1", "token-aaaa", 0, 3, a0, now=0)
    held.add("s1", "token-bbbb", 0, 2, b0, now=1)  # a new upload takes the post's buffer
    with pytest.raises(social_made.MadeError) as caught:
        held.add("s1", "token-aaaa", 1, 3, a0, now=2)  # the old upload's next part
    assert caught.value.status == 409 and "another upload" in caught.value.message
    assert held.add("s1", "token-bbbb", 1, 2, b1, now=3) == b0 + b1
    with pytest.raises(social_made.MadeError):
        held.add("s1", "token-aaaa", 2, 3, a1, now=4)
    with pytest.raises(social_made.MadeError) as caught:
        held.add("s1", "bad token!", 0, 1, a1, now=5)
    assert caught.value.status == 400


def test_parts_stay_held_until_stored_and_expire_on_any_add() -> None:
    held = social_made.UploadParts()
    a, b = "A" * PART, "BBBB"
    held.add("s1", T, 0, 2, a, now=0)
    assert held.add("s1", T, 1, 2, b, now=1) == a + b
    # Storing failed: the last part may come again, and the whole text is still there.
    assert held.add("s1", T, 1, 2, "CCCC", now=2) == a + "CCCC"
    held.done("s1", "other-token")  # another upload's done leaves these alone
    assert held.held(now=3) == ["s1"]
    held.done("s1", T)
    assert held.held(now=3) == []
    # An abandoned upload goes when any other post sends a part after the ten minutes.
    held.add("s2", T, 0, 2, a, now=10)
    held.add("s3", T, 0, 2, a, now=10 + social_made.UPLOAD_TTL_S + 1)
    assert "s2" not in held._held
    assert list(held._held) == ["s3"]


async def test_a_full_post_is_refused_at_part_0(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    await _seed(client)
    sid = (await _post_new(client, kind="expert", channel="ae")).json()["id"]
    made = [
        {
            "kind": "diagram",
            "label": f"Made {n}",
            "full": base64.b64encode(b"\xff\xd8\xff" + bytes([n]) * 500).decode(),
            "preview": base64.b64encode(b"\xff\xd8\xff" + bytes([n]) * 50).decode(),
        }
        for n in range(social.MAX_VISUALS)
    ]
    got = await client.post(
        "/v1/ae/social/visuals", json={"id": sid, "candidates": made}, headers=OWNER
    )
    assert got.status_code == 200, got.text
    first = await client.post(
        "/v1/ae/social/upload-picture",
        json={"id": sid, "token": TOKEN, "part": 0, "parts": 3, "data": "A" * PART},
        headers=OWNER,
    )
    assert first.status_code == 409, first.text
    assert "pictures" in first.text
    assert social_made.upload_parts().held() == []


async def test_a_reupload_drops_the_old_gif_and_frees_its_parts(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    await _seed(client)
    sid = (await _post_new(client)).json()["id"]
    picture = _picture(size=(40, 30))
    first = (await _upload(client, sid, _parts(picture))).json()
    assert social_made.upload_parts().held() == []
    made = social_made.store(social.state_file())
    gif = b"GIF89a" + b"\x00" * 20 + b"\x3b"
    made.put_gif(sid, first["sha"], gif)
    assert made.read(sid, first["sha"], motion=True)
    # The same bytes again: same sha, and its GIF is gone.
    again = (await _upload(client, sid, _parts(picture), token="upload-token-2")).json()
    assert again["sha"] == first["sha"]
    with pytest.raises(social_made.MadeError) as caught:
        made.read(sid, first["sha"], motion=True)
    assert caught.value.status == 404
