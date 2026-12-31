"""The thumbnails a Social post offers as files, and a Short's tall one (2026-12-29)."""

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

from ae_omni_policies import admin_cards, shorts_related, social, social_visual

OWNER = {"X-Forwarded-Email": "owner@example.com"}
SHORT, FULL, EPISODE, SEEN = "aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc", "ddddddddddd"
SHORT_ROW = {"id": "short", "name": "Short thumbnail", "key": SHORT}


def video_row(key: str, name: str = "Video thumbnail") -> dict[str, str]:
    return {"id": "video", "name": name, "key": key}


def yt(video_id: str, name: str) -> str:
    return f"https://i.ytimg.com/vi/{video_id}/{name}.jpg"


def item(video_id: str, kind: str, *, days: int = 2, privacy: str = "public") -> dict[str, Any]:
    return {
        "video_id": video_id,
        "title": "A made-up title",
        "kind": kind,
        "privacy": privacy,
        "public_at": (datetime.now(UTC) + timedelta(days=days)).isoformat(),
        "live_state": "upcoming" if kind == "live" else "none",
        "duration_s": 60,
        "url": "",
    }


def uploads(ae: list[dict[str, Any]], hc: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    reading = {"ok": True, "error": None}
    return {
        "read_at": datetime.now(UTC).isoformat(),
        "channels": {"ae": {**reading, "items": ae}, "hc": {**reading, "items": hc or []}},
    }


def planned(ae: list[dict[str, Any]], hc: list[dict[str, Any]] | None = None) -> social.State:
    state = social.State()
    now = datetime.now(UTC)
    state.start_at = now - timedelta(days=100)
    social.apply_uploads(state, social.UploadsPost.model_validate(uploads(ae, hc)))
    return social.plan(state, now)


def thumbs(state: social.State, slot_id: str) -> list[dict[str, str]] | None:
    """The post's list. The picture route must find each video through the same rule."""
    rows = social.slot_detail(state, slot_id).get("thumbnails")
    now = datetime.now(UTC)
    for row in rows or []:
        assert social.thumbnail_target(state, slot_id, row["id"], now) == row["key"]
    for missing in {"short", "video"} - {row["id"] for row in rows or []}:
        with pytest.raises(social.SocialError) as caught:
            social.thumbnail_target(state, slot_id, missing, now)
        assert caught.value.status == 404
    return rows


def know(state: social.State, full: str | None) -> None:
    state.media[SHORT] = social.ShortMedia(full_video_id=full, at=datetime.now(UTC))


LI_SHORT = f"li-short-ae-{SHORT}"


# ── the list per post ─────────────────────────────────────────────────────────────────────────


def test_a_short_offers_its_own_and_the_full_videos_once_that_is_known() -> None:
    state = planned([item(SHORT, "short")])
    assert thumbs(state, LI_SHORT) == [SHORT_ROW]
    know(state, None)
    assert thumbs(state, LI_SHORT) == [SHORT_ROW]
    know(state, FULL)
    assert thumbs(state, LI_SHORT) == [SHORT_ROW, video_row(FULL)]


def test_a_video_and_a_livestream_offer_their_one_thumbnail() -> None:
    state = planned([item(FULL, "long"), item(SHORT, "live", days=5)])
    assert thumbs(state, f"li-video-ae-{FULL}") == [video_row(FULL)]
    assert thumbs(state, f"yc-video-ae-{FULL}") == [video_row(FULL)]
    assert thumbs(state, f"li-live-ae-{SHORT}") == [video_row(SHORT, "Livestream thumbnail")]


def test_a_post_added_by_hand_goes_by_what_its_upload_is() -> None:
    state = planned([item(SHORT, "short"), item(FULL, "live"), item(EPISODE, "long")])
    due = datetime.now(UTC) + timedelta(days=1)
    want = {
        SHORT: [SHORT_ROW],
        FULL: [video_row(FULL, "Livestream thumbnail")],
        EPISODE: [video_row(EPISODE)],
    }
    for n, (anchor, rows) in enumerate(want.items()):
        sid = f"li-new-{n}"
        state.slots[sid] = social.Slot(
            id=sid,
            kind="video",
            platform="linkedin",
            channel="ae",
            anchor=anchor,
            due=due,
            manual=True,
        )
        assert thumbs(state, sid) == rows


def test_a_tool_an_expert_and_an_own_post_have_no_list() -> None:
    state = planned([item(SHORT, "short")])
    due = datetime.now(UTC) + timedelta(days=1)
    for kind in ("tool", "expert", "own"):
        sid = f"li-{kind}-x"
        state.slots[sid] = social.Slot(
            id=sid, kind=kind, platform="linkedin", channel="ae", anchor=SHORT, due=due
        )
        assert thumbs(state, sid) is None


def test_a_video_that_is_not_public_yet_has_no_row() -> None:
    state = planned([item(SHORT, "short"), item(FULL, "long", privacy="private")])
    know(state, FULL)
    assert thumbs(state, LI_SHORT) == [SHORT_ROW]
    assert thumbs(state, f"li-video-ae-{FULL}") is None
    # The full video may be on the other channel.
    state = planned([item(SHORT, "short")], [item(FULL, "long", privacy="private")])
    know(state, FULL)
    assert thumbs(state, LI_SHORT) == [SHORT_ROW]
    # The Short waits, its full video is out.
    state = planned([item(SHORT, "short", privacy="private"), item(FULL, "long")])
    know(state, FULL)
    assert thumbs(state, LI_SHORT) == [video_row(FULL)]
    # Private in the list, but its time to go public has passed.
    state = planned([item(SHORT, "short"), item(FULL, "long", days=-1, privacy="private")])
    know(state, FULL)
    assert thumbs(state, LI_SHORT) == [SHORT_ROW, video_row(FULL)]


def test_a_hand_added_short_that_left_the_uploads_is_still_a_short() -> None:
    state = planned([item(FULL, "long")])
    due = datetime.now(UTC) + timedelta(days=1)
    state.slots["li-new-0"] = social.Slot(
        id="li-new-0",
        kind="video",
        platform="linkedin",
        channel="ae",
        anchor=SHORT,
        due=due,
        manual=True,
    )
    assert thumbs(state, "li-new-0") == [video_row(SHORT)]  # nothing says it is a Short
    know(state, FULL)
    assert thumbs(state, "li-new-0") == [SHORT_ROW, video_row(FULL)]


def test_a_short_named_as_its_own_full_video_is_not_offered_twice() -> None:
    state = planned([item(SHORT, "short")])
    know(state, SHORT)
    assert thumbs(state, LI_SHORT) == [SHORT_ROW]


# ── the full video from the Shorts tracker ────────────────────────────────────────────────────


class Tracker:
    def __init__(self, source: Path, store: Path) -> None:
        self.source, self.store = source, store

    def write(self, episode: str | None) -> None:
        """The job's file. YouTube shows SEEN as the related video, which is not the episode."""
        held = {"id": episode, "title": "x", "privacy": "public", "publishAt": None}
        row = {
            "id": SHORT,
            "channel": "ae",
            "title": "x",
            "privacy": "public",
            "publishAt": "2026-12-01T17:00:00.000Z",
            "episode": held if episode else None,
            "match": "link" if episode else "none",
            "related": SEEN,
        }
        body = {
            "generatedAt": datetime.now(UTC).isoformat(),
            "errors": [],
            "episodes": [],
            "shorts": [row],
            "linked_seed": [],
        }
        self.source.write_text(json.dumps(body))


@pytest.fixture()
def tracker(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Tracker:
    held = Tracker(tmp_path / "shorts-related.json", tmp_path / "store.json")
    monkeypatch.setenv(shorts_related.FILE_ENV, str(held.source))
    monkeypatch.setenv(shorts_related.STORE_ENV, str(held.store))
    monkeypatch.setenv(admin_cards.PRIVATE_ENV, "social,shorts_related")
    shorts_related.reset_service()
    held.write(EPISODE)
    return held


def test_the_tracker_fills_in_a_full_video_the_media_does_not_name(tracker: Tracker) -> None:
    state = planned([item(SHORT, "short")])
    assert thumbs(state, LI_SHORT) == [SHORT_ROW, video_row(EPISODE)]
    know(state, None)
    assert thumbs(state, LI_SHORT) == [SHORT_ROW, video_row(EPISODE)]
    know(state, FULL)  # the media names one: it wins
    assert thumbs(state, LI_SHORT) == [SHORT_ROW, video_row(FULL)]


def test_a_correction_in_the_tracker_wins_over_the_jobs_match(tracker: Tracker) -> None:
    state = planned([item(SHORT, "short")])
    shorts_related.service().store.correct(SHORT, FULL, "owner", "2026-12-20T00:00:00Z")
    assert thumbs(state, LI_SHORT) == [SHORT_ROW, video_row(FULL)]


def test_the_tracker_answers_when_the_media_names_the_short_itself(tracker: Tracker) -> None:
    state = planned([item(SHORT, "short")])
    know(state, SHORT)
    assert thumbs(state, LI_SHORT) == [SHORT_ROW, video_row(EPISODE)]
    tracker.write(SHORT)
    shorts_related.reset_service()
    assert thumbs(state, LI_SHORT) == [SHORT_ROW]


def test_no_episode_in_the_tracker_never_becomes_what_youtube_shows(tracker: Tracker) -> None:
    tracker.write(None)
    assert thumbs(planned([item(SHORT, "short")]), LI_SHORT) == [SHORT_ROW]


def test_a_tracker_that_is_off_gives_no_video_row(
    tracker: Tracker, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = planned([item(SHORT, "short")])
    monkeypatch.setenv(admin_cards.PRIVATE_ENV, "social")
    assert thumbs(state, LI_SHORT) == [SHORT_ROW]
    monkeypatch.setenv(admin_cards.PRIVATE_ENV, "social,shorts_related")
    assert thumbs(state, LI_SHORT) == [SHORT_ROW, video_row(EPISODE)]
    monkeypatch.setenv(shorts_related.FILE_ENV, "")
    assert thumbs(state, LI_SHORT) == [SHORT_ROW]


@pytest.mark.parametrize("broken", ["source", "store", "store damaged"])
def test_a_tracker_that_cannot_be_read_gives_no_video_row(tracker: Tracker, broken: str) -> None:
    state = planned([item(SHORT, "short")])
    assert thumbs(state, LI_SHORT) == [SHORT_ROW, video_row(EPISODE)]
    if broken == "source":
        tracker.source.write_text("{ not json at all")  # an earlier good read is not used
    elif broken == "store":
        tracker.store.mkdir()  # a folder where the corrections should be
    else:
        tracker.store.write_text("{ not json at all")
    if broken != "source":
        shorts_related.reset_service()
    assert thumbs(state, LI_SHORT) == [SHORT_ROW]


def test_the_tracker_is_read_once_for_a_post_and_not_when_the_media_knows(
    tracker: Tracker, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def episode(short_id: str) -> str:
        calls.append(short_id)
        return EPISODE

    monkeypatch.setattr(shorts_related, "known_episode", episode)
    state = planned([item(SHORT, "short"), item(FULL, "long")])
    social.slot_detail(state, LI_SHORT)
    assert calls == [SHORT]
    social.slot_detail(state, f"li-video-ae-{FULL}")
    know(state, FULL)
    social.slot_detail(state, LI_SHORT)
    assert calls == [SHORT]


# ── the picture route ─────────────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _social_is_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(admin_cards.PRIVATE_ENV, "social")


@pytest.fixture()
def admin(ae_admins: set[str]) -> dict[str, str]:
    return OWNER


def jpeg(width: int, height: int, stripe: tuple[int, int] | None = None) -> bytes:
    """A blue JPEG, red from x to x in *stripe*."""
    picture = Image.new("RGB", (width, height), (0, 0, 255))
    if stripe:
        picture.paste((255, 0, 0), (stripe[0], 0, stripe[1], height))
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=95)
    return out.getvalue()


def ok(body: bytes, kind: str = "image/jpeg") -> httpx.Response:
    return httpx.Response(200, content=body, headers={"content-type": kind})


TALL = jpeg(1080, 1920)
WIDE = jpeg(1280, 720, (437, 842))


@pytest.fixture()
def host() -> Any:
    """YouTube's image host: a table of url to answer (404 for the rest) and the calls made."""

    class Host:
        routes: dict[str, httpx.Response] = {}
        calls: list[str] = []

        def __call__(self, request: httpx.Request) -> httpx.Response:
            self.calls.append(str(request.url))
            return self.routes.get(str(request.url), httpx.Response(404))

    fake = Host()
    fake.routes, fake.calls = {}, []
    social_visual.reset_cache(httpx.MockTransport(fake))
    yield fake
    social_visual.reset_cache(None)


async def seed(client: httpx.AsyncClient) -> None:
    body = uploads([item(SHORT, "short"), item(FULL, "long", days=3)])
    got = await client.post("/v1/ae/social/uploads", json=body, headers=OWNER)
    assert got.status_code == 200, got.text
    media = {"items": [{"video_id": SHORT, "full_video_id": FULL}]}
    got = await client.post("/v1/ae/social/media", json=media, headers=OWNER)
    assert got.status_code == 200, got.text


async def ask(
    client: httpx.AsyncClient, query: str, slot: str = LI_SHORT, part: int = 0
) -> httpx.Response:
    return await client.get(f"/v1/ae/social/visual/{slot}/{part}{query}", headers=OWNER)


async def whole(client: httpx.AsyncClient, query: str, slot: str = LI_SHORT) -> bytes:
    first = await ask(client, query, slot)
    assert first.status_code == 200, first.text
    text = first.json()["data"]
    for part in range(1, first.json()["parts"]):
        text += (await ask(client, query, slot, part)).json()["data"]
    return base64.b64decode(text)


async def test_a_short_with_no_designed_cover_gives_its_tall_picture_untouched(
    client: httpx.AsyncClient, admin: dict[str, str], host: Any
) -> None:
    await seed(client)
    host.routes = {yt(SHORT, "oardefault"): ok(TALL), yt(SHORT, "maxresdefault"): ok(WIDE)}
    assert await whole(client, "?thumb=short") == TALL
    assert host.calls == [yt(SHORT, "oardefault")]


async def test_a_designed_cover_is_the_middle_of_the_wide_picture(
    client: httpx.AsyncClient, admin: dict[str, str], host: Any
) -> None:
    await seed(client)
    host.routes = {yt(SHORT, "maxresdefault"): ok(WIDE)}
    cut = Image.open(io.BytesIO(await whole(client, "?thumb=short")))
    assert (cut.format, cut.size) == ("JPEG", (405, 720))
    # Only the red middle is left, from edge to edge.
    for x in (2, 200, 402):
        red, _, blue = cut.getpixel((x, 360))
        assert red > 200 and blue < 60, (x, red, blue)


async def test_the_short_and_the_video_never_share_a_cached_picture(
    client: httpx.AsyncClient, admin: dict[str, str], host: Any
) -> None:
    await seed(client)
    other = jpeg(1280, 720)
    host.routes = {yt(SHORT, "maxresdefault"): ok(WIDE), yt(FULL, "maxresdefault"): ok(other)}
    own = await whole(client, "")
    short = await whole(client, "?thumb=short")
    assert own == WIDE and short != WIDE
    assert await whole(client, "?thumb=video") == other
    assert await whole(client, "") == WIDE and await whole(client, "?thumb=short") == short
    # The video post's own picture is that same thumbnail: no second fetch.
    assert await whole(client, "", f"li-video-ae-{FULL}") == other
    assert host.calls.count(yt(FULL, "maxresdefault")) == 1


async def test_a_thumbnail_youtube_does_not_have_is_a_404(
    client: httpx.AsyncClient, admin: dict[str, str], host: Any
) -> None:
    await seed(client)
    # hqdefault is there, and is never cut for the tall one.
    host.routes = {yt(SHORT, "hqdefault"): ok(jpeg(480, 360))}
    assert (await ask(client, "?thumb=short")).status_code == 404
    assert host.calls == [yt(SHORT, "oardefault"), yt(SHORT, "maxresdefault")]
    assert (await ask(client, "?thumb=video")).status_code == 404


async def test_a_thumbnail_the_post_does_not_offer_is_a_404_and_asks_nobody(
    client: httpx.AsyncClient, admin: dict[str, str], host: Any
) -> None:
    await seed(client)
    assert (await ask(client, "?thumb=short", f"li-video-ae-{FULL}")).status_code == 404
    assert (await ask(client, "?thumb=video", "li-short-ae-zzzzzzzzzzz")).status_code == 404
    assert (await ask(client, "?thumb=wide")).status_code in (400, 422)
    assert host.calls == []


async def test_a_thumb_answer_names_its_video_and_the_posts_own_picture_does_not(
    client: httpx.AsyncClient, admin: dict[str, str], host: Any
) -> None:
    await seed(client)
    host.routes = {yt(SHORT, "maxresdefault"): ok(WIDE), yt(FULL, "maxresdefault"): ok(WIDE)}
    assert (await ask(client, "?thumb=video")).json()["video_id"] == FULL
    assert (await ask(client, "?thumb=short")).json()["video_id"] == SHORT
    assert "video_id" not in (await ask(client, "")).json()


@pytest.mark.parametrize("name", ["oardefault", "maxresdefault"])
async def test_the_grey_placeholder_is_never_the_shorts_picture(
    client: httpx.AsyncClient, admin: dict[str, str], host: Any, name: str
) -> None:
    await seed(client)
    host.routes = {yt(SHORT, name): ok(jpeg(120, 90))}
    assert (await ask(client, "?thumb=short")).status_code == 404
    assert host.calls == [yt(SHORT, "oardefault"), yt(SHORT, "maxresdefault")]
    # Not kept: the real one is served once YouTube has it, past a placeholder.
    host.routes = {
        yt(SHORT, "oardefault"): ok(jpeg(120, 90)),
        yt(SHORT, "maxresdefault"): ok(WIDE),
    }
    assert Image.open(io.BytesIO(await whole(client, "?thumb=short"))).size == (405, 720)


SHA = "sha=0123456789abcdef"


@pytest.mark.parametrize("more", ["c=c1", f"c=c1&motion=1&{SHA}", "preview=true", SHA])
async def test_thumb_goes_alone(
    client: httpx.AsyncClient, admin: dict[str, str], host: Any, more: str
) -> None:
    await seed(client)
    host.routes = {yt(SHORT, "oardefault"): ok(TALL)}
    got = await ask(client, f"?thumb=short&{more}")
    assert got.status_code == 400 and "thumb goes without" in got.text, got.text
    assert host.calls == []


async def test_thumb_is_for_admins_only(client: httpx.AsyncClient, host: Any) -> None:
    got = await client.get(
        f"/v1/ae/social/visual/{LI_SHORT}/0?thumb=short",
        headers={"X-Forwarded-Email": "user-b@example.com"},
    )
    assert got.status_code == 403 and host.calls == []


@pytest.mark.parametrize(
    ("answer", "words"),
    [
        (ok(b"<html>not a picture</html>"), "not a readable image"),
        (ok(TALL[:400]), "not a readable image"),
        (ok(b"<html>", "text/html"), "not a jpeg or png"),
        (ok(b"x" * (social_visual.MAX_BYTES + 1)), "larger than 3 MB"),
        (ok(jpeg(4100, 4100)), "too large"),
        (
            httpx.Response(302, headers={"location": "https://evil.example.com/a.jpg"}),
            "off the allowed hosts",
        ),
    ],
)
async def test_a_bad_answer_is_refused_and_not_kept(
    client: httpx.AsyncClient,
    admin: dict[str, str],
    host: Any,
    answer: httpx.Response,
    words: str,
) -> None:
    await seed(client)
    host.routes = {
        yt(SHORT, "oardefault"): answer,
        "https://evil.example.com/a.jpg": ok(TALL),
    }
    got = await ask(client, "?thumb=short")
    assert got.status_code == 502 and words in got.text, got.text
    assert "https://evil.example.com/a.jpg" not in host.calls
    host.routes = {yt(SHORT, "oardefault"): ok(TALL)}
    assert await whole(client, "?thumb=short") == TALL
