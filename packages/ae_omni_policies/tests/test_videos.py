"""Videos and blog post approval, server side (2026-12-31). Every name, id and hash is made up.

The store, the Admin Center routes, the Streams site routes and the box relay, against the
contract in the pull request. No test reaches the network.
"""

# ruff: noqa: F811 (the imported fixtures are used as parameters)
from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_streams_site import (  # noqa: F401 (fixtures)
    HOST,
    REID_OID,
    STEVE,
    cookie,
    session_for,
    site,
    web,
    write_headers,
)

from ae_omni_policies import admin_cards, attention, git_issues, omni, videos, videos_relay
from ae_omni_policies import streams_site as ss

OWNER = {"X-Forwarded-Email": "owner@example.com", "Sec-Fetch-Site": "same-origin"}
OTHER = {"X-Forwarded-Email": "other@example.com", "Sec-Fetch-Site": "same-origin"}
NOW = datetime(2026, 12, 31, 18, 0, tzinfo=UTC)
# leak-scan: allow=private-repo-link reason="made-up run of the one workflow repository"
RUN_URL = "https://github.com/analyticendeavors/website_content/actions/runs/123"
SETTINGS = omni.Settings(server_url="https://omni.test", token="secret-token-4")
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + bytes(range(256)) * 100  # 25 KB


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pic(data: bytes = WEBP) -> dict[str, Any]:
    return {"sha256": sha(data), "bytes": len(data), "w": 480, "h": 270}


def row(slug: str = "post-one", **over: Any) -> dict[str, Any]:
    base = {
        "slug": slug,
        "video": "L1u1lLLrd9s",
        "channel": "ae",
        "title": "A Made Up Post",
        "excerpt": "About nothing.",
        "kind": "video",
        "read_time": "6 min watch",
        "status": "draft",
        "date": "2027-01-05",
        "publish_at": "2099-01-05T15:00:00Z",
        "credits": ["Ada Host"],
        "ai_voice": False,
        "approvable": True,
        "hold": None,
        "page_url": f"https://analyticendeavors.com/pages/posts/{slug}.html",
        "pictures": {"thumb": pic(), "wide": pic()},
    }
    return base | over


def raw(*rows: dict[str, Any], read_at: str = "2026-12-31T17:55:00Z") -> bytes:
    return json.dumps({"version": 1, "read_at": read_at, "videos": list(rows)}).encode()


def put(*rows: dict[str, Any]) -> dict[str, Any]:
    return videos.put_packet(raw(*rows), NOW)


@pytest.fixture(autouse=True)
def vd(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("AE_PRIVATE_CARDS", videos.CARD_ID)
    monkeypatch.setenv(videos.FILE_ENV, str(tmp_path / "ae-videos.json"))
    monkeypatch.setenv(videos.DIR_ENV, str(tmp_path / "pics"))
    monkeypatch.setenv(videos.CREDITS_ENV, "Ada Host, Bo Guest")
    videos.reset_store()
    yield tmp_path / "pics"
    videos.reset_store()


def body(rev: int = 1, **over: Any) -> dict[str, Any]:
    return {
        "rev": rev,
        "answer": "publish",
        "credits": ["Bo Guest"],
        "ai_voice": False,
        "when": "video",
    } | over


def opened(slug: str) -> int:
    """The page picture is there and the person looks: the rev they see."""
    if "wide" in videos.detail(slug)["video"]["pictures"]:
        upload(kind="wide", slug=slug)
    return videos.detail(slug)["video"]["rev"]


def ready(*rows: dict[str, Any]) -> None:
    """A packet and the page picture of each post: rev 2, and the drafts wait."""
    put(*rows)
    for one in rows:
        opened(one["slug"])


def say(
    slug: str = "post-one", rev: int | None = None, blind: bool = False, **over: Any
) -> dict[str, Any]:
    """Answer a post; its page picture is there first, unless *blind*."""
    seen = 1 if blind else opened(slug)
    sent = videos.AnswerIn(**body(seen if rev is None else rev, **over))
    return videos.answer(slug, sent, "reid", "Reid", now=NOW)


def get(slug: str = "post-one") -> dict[str, Any]:
    return videos.detail(slug)["video"]


def refused(call: Any) -> videos.VideosError:
    with pytest.raises(videos.VideosError) as err:
        call()
    return err.value


def picture_body(content: bytes = WEBP, kind: str = "thumb", **over: Any) -> dict[str, Any]:
    return {
        "slug": "post-one",
        "kind": kind,
        "sha256": sha(content),
        "part": 0,
        "parts": 1,
        "data": base64.b64encode(content).decode(),
    } | over


def upload(content: bytes = WEBP, kind: str = "thumb", **over: Any) -> dict[str, Any]:
    return videos.put_picture(videos.PictureIn(**picture_body(content, kind, **over)))


# ── the packet ───────────────────────────────────────────────────────────────


def test_a_packet_stores_rows_asks_for_pictures_and_counts_the_waiting() -> None:
    answer = put(row())
    assert {(n["slug"], n["kind"]) for n in answer["need"]} == {
        ("post-one", "thumb"),
        ("post-one", "wide"),
    }
    one = get()
    upload(kind="wide")
    assert one["rev"] == 1 and not one["waiting"] and one["answer"] is None
    listing = videos.list_videos(NOW)
    assert listing["waiting"] == 1 and get()["rev"] == 2 and not listing["stale"]
    assert "excerpt" not in listing["videos"][0]
    assert videos.list_videos(NOW + timedelta(hours=1))["stale"]
    assert upload()["done"]
    assert [n["kind"] for n in put(row())["need"]] == []
    assert get()["rev"] == 2
    put(row(title="Another Title"))
    assert get()["rev"] == 3


@pytest.mark.parametrize(
    "over",
    [
        {"slug": "Bad Slug"},
        {"slug": "../x"},
        {"video": "no"},
        {"channel": "xx"},
        {"title": "t" * 201},
        {"excerpt": "e" * 601},
        {"date": "2027-13-01"},
        {"publish_at": "tomorrow"},
        {"credits": ["<b>"]},
        {"page_url": "http://analyticendeavors.com/a"},
        {"page_url": "https://evil.example/a"},
        {"page_url": "https://analyticendeavors.com.evil.example/a"},
        {"page_url": "https://a" + chr(64) + "analyticendeavors.com/a"},
        {"page_url": "javascript:alert(1)"},
        {"pictures": {"thumb": {"sha256": "no", "bytes": 1, "w": 1, "h": 1}}},
    ],
)
def test_a_broken_row_is_refused_and_nothing_is_stored(over: dict[str, Any]) -> None:
    assert refused(lambda: put(row(**over))).status == 400
    assert videos.list_videos(NOW)["videos"] == []


def test_a_packet_over_its_size_or_row_limit_or_with_a_slug_twice_is_refused() -> None:
    for packet in (
        raw(*[row(f"p{n}") for n in range(81)]),
        raw(row(), row()),
        raw(row()) + b" " * videos.MAX_PACKET_BYTES,
        b"[1]",
        b"{no",
    ):
        assert refused(lambda p=packet: videos.put_packet(p, NOW)).status == 400


def test_a_dropped_row_loses_its_pictures_unless_its_answer_is_open(vd: Path) -> None:
    put(row(), row("post-two"))
    upload()
    say("post-two")
    videos.take(NOW)
    put()
    assert not (vd / "post-one").exists()
    assert refused(lambda: get()).status == 404
    assert get("post-two")["answer"]["state"] == "sent" and get("post-two")["approvable"]


@pytest.mark.parametrize(
    ("choice", "status", "state", "note"),
    [
        ("publish", "live", "done", ""),
        ("skip", "skipped", "done", ""),
        ("publish", "skipped", "failed", "Already skipped in GitHub"),
        ("skip", "live", "failed", "Already published in GitHub"),
    ],
)
def test_a_queued_answer_the_registry_overtook_ends_by_what_it_asked_for(
    choice: str, status: str, state: str, note: str
) -> None:
    put(row())
    say(answer=choice, confirm=True)
    put(row(status=status, approvable=False))
    one = get()
    assert (one["answer"]["state"], one["answer"]["note"], one["rev"]) == (state, note, 4)
    assert not one["waiting"] and videos.take(NOW) == {}


def test_a_packet_never_ends_a_sent_answer_and_take_skips_it_once_live() -> None:
    put(row())
    say()
    job = videos.take(NOW)
    put(row(status="live", approvable=False, video="OtherVideo1"))
    assert get()["answer"]["state"] == "sent"
    assert videos.take(NOW + timedelta(hours=3)) == {}
    assert get()["answer"]["note"] == videos.NO_WORD  # given up for lost, but the word came
    on = videos.FinishIn(id=job["id"], run=job["run"], progress=True, run_url=RUN_URL)
    assert refused(lambda: videos.finish(on)).status == 409
    videos.finish(videos.FinishIn(id=job["id"], run=job["run"], ok=True, run_url=RUN_URL))
    assert get()["answer"]["state"] == "done"


def test_take_hands_out_only_an_approvable_draft() -> None:
    put(row())
    say()
    put(row(approvable=False))
    assert videos.take(NOW) == {} and get()["answer"]["state"] == "failed"
    put(row())
    say(rev=get()["rev"])
    assert videos.take(NOW)["slug"] == "post-one"


def test_a_changed_video_fails_a_queued_answer_and_take_sends_the_answered_one() -> None:
    put(row())
    say()
    put(row(video="OtherVideo1"))
    one = get()
    assert one["answer"]["state"] == "failed" and one["waiting"]
    assert one["answer"]["note"] == "The draft changed, please answer again"
    assert videos.take(NOW) == {}
    say(rev=one["rev"])
    assert videos.take(NOW)["video"] == "OtherVideo1"
    put(row(video="ThirdVideo1"))
    assert videos.take(NOW + timedelta(hours=3))["video"] == "OtherVideo1"


# ── review of the pull request: revisions, order, stale answers ──────────────


def test_a_returning_slug_continues_its_rev_and_only_the_newest_are_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    put(row())
    put(row(title="Second"))
    put()
    put(row(video="OtherVideo1"))
    assert get()["rev"] == 3
    assert refused(lambda: say(rev=1)).status == 409
    assert videos.KEPT_REVS == 200
    monkeypatch.setattr(videos, "KEPT_REVS", 2)
    put(row("p1"), row("p2"), row("p3"))
    put()
    assert len(videos.store().read()["revs"]) == 2


def test_an_older_packet_is_409_and_changes_nothing() -> None:
    put(row())
    old = raw(row(title="Old"), read_at="2026-12-31T17:54:59Z")
    err = refused(lambda: videos.put_packet(old, NOW))
    assert err.status == 409 and "older" in err.message
    assert get()["title"] == "A Made Up Post" and get()["rev"] == 1
    put(row(title="Repeat"))
    assert get()["title"] == "Repeat"


@pytest.mark.parametrize(
    "over",
    [
        {"title": "Another"},
        {"publish_at": "2099-02-01T00:00:00Z"},
        {"pictures": {"thumb": pic(), "wide": pic(b"new")}},
        {"hold": "no_picture", "pictures": {"wide": pic(b"new")}},
    ],
)
def test_a_queued_answer_fails_when_the_page_the_person_saw_changes(
    over: dict[str, Any],
) -> None:
    put(row())
    upload(kind="wide")
    say()
    put(row(**over))
    answer = get()["answer"]
    assert (answer["state"], answer["note"]) == ("failed", videos.POST_CHANGED)
    assert videos.take(NOW) == {}


@pytest.mark.parametrize(
    "over", [{"pictures": {"thumb": pic()}}, {"hold": "no_picture", "pictures": {}}]
)
def test_a_picture_left_out_for_a_while_makes_take_wait_not_fail(over: dict[str, Any]) -> None:
    put(row())
    upload(kind="wide")
    say()
    assert "saw" not in get()["answer"]
    put(row(**over))
    assert get()["answer"]["state"] == "queued" and videos.take(NOW) == {}
    put(row())
    assert videos.take(NOW)["slug"] == "post-one"


def test_a_post_waits_only_once_every_page_picture_it_names_is_here() -> None:
    put(row(pictures={"wide": pic(), "phone": pic()}), row("post-two", pictures={}))
    assert videos.list_videos(NOW)["waiting"] == 0
    for slug in ("post-one", "post-two"):
        assert get(slug)["hold"] == "no_picture" and not get(slug)["waiting"]
        assert refused(lambda slug=slug: say(slug, blind=True)).status == 409
    upload(kind="wide")
    assert not get()["waiting"] and get()["rev"] == 1
    upload(kind="phone")
    assert get()["waiting"] and get()["hold"] is None
    # the view from before the picture came does not count
    assert refused(lambda: say(rev=1)).status == 409
    assert say(rev=2)["answer"]["state"] == "queued"


def test_a_page_picture_whose_file_went_closes_the_post_until_it_is_back(vd: Path) -> None:
    put(row())
    upload(kind="wide")
    (vd / "post-one" / "wide.webp").unlink()
    assert not get()["waiting"]
    assert "wide" in [n["kind"] for n in put(row())["need"]]


def test_a_second_picture_that_comes_later_does_not_end_the_answer() -> None:
    put(row())
    say()
    put(row(pictures={"wide": pic(), "phone": pic()}))
    assert videos.take(NOW)["slug"] == "post-one"


def test_a_queued_answer_without_its_picture_ends_after_a_day() -> None:
    put(row())
    say()
    put(row(pictures={}))
    assert videos.take(NOW) == {} and videos.take(NOW + timedelta(hours=23)) == {}
    assert get()["answer"]["state"] == "queued" and "blocked_at" not in get()["answer"]
    assert videos.take(NOW + timedelta(hours=24)) == {}
    assert get()["answer"]["note"] == videos.NO_PICTURE
    put(row())
    upload(kind="wide")
    assert get()["waiting"]


def test_the_day_starts_again_when_the_picture_was_back() -> None:
    put(row("post-two"), row())
    say("post-two")
    say()
    put(row("post-two"), row(pictures={}))
    assert videos.take(NOW)["slug"] == "post-two"  # and post-one starts to wait
    put(row("post-two"), row(), row("post-six"))
    videos.answer(
        "post-six",
        videos.AnswerIn(**body(rev=opened("post-six"))),
        "reid",
        "Reid",
        now=NOW - timedelta(hours=1),
    )
    assert videos.take(NOW + timedelta(hours=1))["slug"] == "post-six"  # its picture was back
    put(row("post-two"), row(pictures={}), row("post-six"))
    videos.take(NOW + timedelta(hours=2))
    videos.take(NOW + timedelta(hours=25))
    assert get()["answer"]["state"] == "queued"
    videos.take(NOW + timedelta(hours=26))
    assert get()["answer"]["state"] == "failed"


@pytest.mark.parametrize(
    "over",
    [
        {"pictures": {}},
        {"hold": "no_picture"},
        {"approvable": False},
        {"status": "live", "approvable": False},
    ],
)
def test_a_lost_job_that_cannot_go_out_again_ends_after_its_lease(over: dict[str, Any]) -> None:
    put(row())
    say()
    videos.take(NOW)
    put(row(**over))
    assert videos.take(NOW + timedelta(hours=1)) == {} and get()["answer"]["state"] == "sent"
    videos.take(NOW + timedelta(hours=3))
    assert get()["answer"]["note"] == videos.NO_WORD


def test_credits_on_the_post_are_allowed_with_or_without_a_roster(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    put(row(credits=["Cy Other"]), row("post-two", credits=["Cy Other"]))
    assert say(credits=["Cy Other", "Bo Guest"])["answer"]["credits"] == ["Cy Other", "Bo Guest"]
    monkeypatch.delenv(videos.CREDITS_ENV)
    assert refused(lambda: say("post-two", credits=["Bo Guest"])).status == 400
    assert say("post-two", credits=["Cy Other"])["answer"]["credits"] == ["Cy Other"]


def test_a_read_at_from_the_future_is_refused_and_a_stored_one_does_not_block() -> None:
    ahead = raw(row(), read_at="2026-12-31T18:05:01Z")
    assert refused(lambda: videos.put_packet(ahead, NOW)).status == 400
    videos.put_packet(raw(row(), read_at="2026-12-31T18:05:00Z"), NOW)
    videos.put_packet(ahead, NOW + timedelta(minutes=1))
    # the clock was set back: what is stored is now over 5 minutes ahead
    videos.put_packet(raw(row(title="Honest")), NOW - timedelta(minutes=1))
    assert get()["title"] == "Honest"


def test_take_never_hands_out_a_held_row() -> None:
    put(row())
    say()
    videos.take(NOW)
    put(row(hold="no_picture"))
    assert get()["answer"]["state"] == "sent"
    assert videos.take(NOW + timedelta(hours=3)) == {}


@pytest.mark.parametrize("ok", [True, False])
def test_a_finished_answer_does_not_stick_to_a_new_draft(ok: bool) -> None:
    put(row())
    say()
    job = videos.take(NOW)
    videos.finish(videos.FinishIn(id=job["id"], run=job["run"], ok=ok))
    put(row())
    assert get()["answer"] is not None
    rev = get()["rev"]
    put(row(video="OtherVideo1"))
    assert get()["answer"] is None and get()["waiting"] and get()["rev"] == rev + 1


def test_a_draft_that_stops_being_approvable_ends_its_queued_answer() -> None:
    put(row())
    say()
    put(row(approvable=False))
    answer = get()["answer"]
    assert (answer["state"], answer["note"]) == ("failed", videos.NOT_APPROVABLE)
    assert get()["rev"] == 4


def test_an_unnamed_answered_row_is_readable_for_a_week_then_goes(vd: Path) -> None:
    put(row())
    upload()
    say()
    put()
    one = get()
    assert (one["answer"]["state"], one["answer"]["note"]) == ("failed", videos.NOT_LISTED)
    assert not one["approvable"] and not one["waiting"] and one["rev"] == 4
    assert [r["slug"] for r in videos.member_list(NOW)["videos"]] == ["post-one"]
    later = NOW + timedelta(days=7)
    videos.put_packet(raw(), later)
    assert get()["rev"] == 4 and (vd / "post-one" / "thumb.webp").is_file()
    videos.put_packet(raw(), later + timedelta(seconds=1))
    assert refused(lambda: get()).status == 404 and not (vd / "post-one").exists()


@pytest.mark.parametrize("status", ["live", "skipped"])
def test_only_a_draft_may_be_approvable(status: str) -> None:
    err = refused(lambda: put(row(status=status)))
    assert err.status == 400 and "post-one" in err.message


def test_a_dropped_picture_is_deleted_only_after_the_save(vd: Path) -> None:
    put(row())
    upload()
    with pytest.MonkeyPatch.context() as patch:

        def full(*_a: Any) -> None:
            raise OSError("disk full")

        patch.setattr("ae_omni_policies.shorts_review.os.replace", full)
        with pytest.raises(videos.VideosSaveError):
            put(row(pictures={"wide": pic()}))
    assert (vd / "post-one" / "thumb.webp").is_file()
    put(row(pictures={"wide": pic()}))
    assert not (vd / "post-one" / "thumb.webp").exists()


def test_without_a_roster_an_answer_with_names_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(videos.CREDITS_ENV)
    put(row(), row("post-two"), row("post-three"))
    assert refused(lambda: say()).status == 400
    assert say(credits=[])["answer"]["credits"] == []
    assert say("post-two", ai_voice=True)["answer"]["credits"] == []


def test_a_sent_answer_with_no_word_ends_failed_after_its_last_lease() -> None:
    put(row())
    say()
    videos.take(NOW)
    videos.take(NOW + timedelta(hours=3))
    assert videos.take(NOW + timedelta(hours=4)) == {}
    assert get()["answer"]["state"] == "sent"
    rev = get()["rev"]
    assert videos.take(NOW + timedelta(hours=6)) == {}
    one = get()
    assert (one["answer"]["state"], one["answer"]["note"]) == ("failed", videos.NO_WORD)
    assert one["waiting"] and one["rev"] == rev + 1


# ── answers ──────────────────────────────────────────────────────────────────


def test_the_first_answer_wins_and_a_stale_rev_is_409_with_the_row() -> None:
    ready(row())
    stale = refused(lambda: say(rev=0))
    assert stale.status == 409 and stale.state["rev"] == 2
    done = say()
    assert done["rev"] == 3 and done["answer"]["state"] == "queued" and not done["waiting"]
    assert done["answer"]["by_name"] == "Reid" and "run" not in done["answer"]
    second = refused(lambda: say(rev=3))
    assert second.status == 409 and second.state["answer"]["id"] == done["answer"]["id"]


def test_two_answers_at_once_from_two_threads_and_one_wins() -> None:
    ready(row())
    start = threading.Barrier(2)
    results: list[str] = []

    def go(by: str) -> None:
        start.wait()
        try:
            videos.answer("post-one", videos.AnswerIn(**body(2)), by, by, now=NOW)
            results.append("won")
        except videos.VideosError as exc:
            results.append(str(exc.status))

    threads = [threading.Thread(target=go, args=(n,)) for n in ("reid", "steve")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == ["409", "won"]


def test_skip_needs_confirm_and_ai_voice_forces_no_credits() -> None:
    put(row())
    assert refused(lambda: say(answer="skip")).status == 400
    assert say(answer="skip", confirm=True, ai_voice=True)["answer"]["credits"] == []


def test_credits_are_the_listed_names_when_a_list_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    put(row())
    monkeypatch.setenv(videos.CREDITS_ENV, "Ada Host, Bo Guest")
    assert refused(lambda: say(credits=["Cy Other"])).status == 400
    assert say(credits=["Ada Host", "Bo Guest"])["answer"]["credits"] == ["Ada Host", "Bo Guest"]


def test_both_lists_carry_people_in_order_and_the_cap_counts_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(videos.CREDITS_ENV)
    put(*[row(f"p{n:02d}", title="t" * 200) for n in range(40)])
    assert videos.list_videos(NOW)["people"] == videos.member_list(NOW)["people"] == []
    bare = len(videos.list_videos(NOW)["videos"])
    monkeypatch.setenv(videos.CREDITS_ENV, " Bo Guest ,Ada Host,, Bo Guest")
    assert videos.member_list(NOW)["people"] == ["Bo Guest", "Ada Host"]
    assert videos.list_videos(NOW)["people"] == ["Bo Guest", "Ada Host"]
    monkeypatch.setenv(videos.CREDITS_ENV, ",".join(f"Guest {n} {'x' * 50}" for n in range(60)))
    listing = videos.list_videos(NOW)
    assert len(listing["videos"]) < bare
    assert len(json.dumps(listing, separators=(",", ":"))) < videos.LIST_CHARS


def test_a_held_or_unapprovable_row_is_not_answered() -> None:
    put(row(hold="no_picture"), row("post-two", approvable=False, status="live"))
    assert refused(lambda: say()).status == 409
    assert refused(lambda: say("post-two")).status == 409


@pytest.mark.parametrize(
    "when",
    ["video", "now", "2027-01-02T10:00:00Z", "2027-01-02T10:00:00.000Z"],
)
def test_a_good_when_is_taken(when: str) -> None:
    put(row())
    assert say(when=when)["answer"]["when"].startswith(when[:16])


@pytest.mark.parametrize(
    "when",
    ["later", "2026-12-30T10:00:00Z", "2029-01-01T00:00:00Z", "2027-01-02T10:00:00"],
)
def test_a_past_far_or_shapeless_when_is_refused(when: str) -> None:
    put(row())
    assert refused(lambda: say(when=when)).status == 400


def test_a_save_that_fails_keeps_the_row_and_its_pictures(vd: Path) -> None:
    put(row())
    upload()
    upload(kind="wide")
    before = get()
    with pytest.MonkeyPatch.context() as patch:

        def full(*_a: Any) -> None:
            raise OSError("disk full")

        patch.setattr("ae_omni_policies.shorts_review.os.replace", full)
        with pytest.raises(videos.VideosSaveError):
            put()
        with pytest.raises(videos.VideosSaveError):
            say(rev=2, blind=True)
    assert get() == before and (vd / "post-one" / "thumb.webp").is_file()


def test_the_log_names_slug_answer_and_by_never_a_title(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    put(row())
    say()
    assert "post-one" in caplog.text and "publish" in caplog.text
    assert "Made Up" not in caplog.text


# ── take and finish ──────────────────────────────────────────────────────────


def test_take_leases_two_hours_hands_out_once_more_and_finish_checks_the_run() -> None:
    ready(row(), row("post-two"))
    assert videos.take(NOW) == {}
    say("post-two")
    videos.answer(
        "post-one", videos.AnswerIn(**body(2)), "reid", "Reid", now=NOW + timedelta(seconds=5)
    )
    job = videos.take(NOW)
    assert job["slug"] == "post-two" and job["run"].startswith("r_") and job["when"] == "video"
    assert videos.take(NOW)["slug"] == "post-one"
    assert videos.take(NOW + timedelta(hours=1)) == {}
    again = videos.take(NOW + timedelta(hours=3))
    assert again["id"] == job["id"] and again["run"] != job["run"]
    videos.take(NOW + timedelta(hours=3))  # the other one, once more
    assert videos.take(NOW + timedelta(hours=4)) == {}
    stale = videos.FinishIn(id=job["id"], run=job["run"], ok=True)
    assert refused(lambda: videos.finish(stale)).status == 409

    rev = get("post-two")["rev"]
    videos.finish(
        videos.FinishIn(id=job["id"], run=again["run"], progress=True, run_url=RUN_URL, note="on")
    )
    one = get("post-two")
    assert one["answer"]["state"] == "sent" and one["answer"]["run_url"] == RUN_URL
    assert one["rev"] == rev + 1
    videos.finish(videos.FinishIn(id=job["id"], run=again["run"], ok=False, note="x" * 900))
    failed = get("post-two")
    assert failed["answer"]["state"] == "failed" and len(failed["answer"]["note"]) == 300
    assert failed["answer"]["run_url"] == RUN_URL and failed["waiting"]
    assert say("post-two", rev=failed["rev"])["answer"]["state"] == "queued"


# ── the lists ────────────────────────────────────────────────────────────────


def test_the_list_orders_waiting_then_upcoming_then_past() -> None:
    ready(
        row("past-old", approvable=False, status="live", publish_at="2026-12-01T00:00:00Z"),
        row("up-late", approvable=False, status="live", publish_at="2027-03-01T00:00:00Z"),
        row("wait-late", publish_at="2027-02-01T00:00:00Z"),
        row("past-new", approvable=False, status="live", publish_at="2026-12-30T00:00:00Z"),
        row("up-soon", approvable=False, status="live", publish_at="2027-01-02T00:00:00Z"),
        row("wait-soon", publish_at="2027-01-03T00:00:00Z"),
    )
    assert [r["slug"] for r in videos.list_videos(NOW)["videos"]] == [
        "wait-soon",
        "wait-late",
        "up-soon",
        "up-late",
        "past-new",
        "past-old",
    ]


def test_forty_long_rows_stay_under_the_bridge_cap() -> None:
    ready(*[row(f"p{n:02d}-" + "s" * 100, title="𝄞" * 200) for n in range(60)])
    listing = videos.list_videos(NOW)
    text = json.dumps(listing, ensure_ascii=False, separators=(",", ":"))
    assert len(text.encode("utf-16-le")) // 2 < 28_000
    assert 0 < len(listing["videos"]) <= 40 and listing["waiting"] == 60
    put(*[row(f"p{n:02d}", pictures={}) for n in range(60)])
    assert len(videos.list_videos(NOW)["videos"]) <= 40


def test_the_members_list_is_ae_waiting_or_answered_this_week() -> None:
    ready(
        row(),
        row("hc-post", channel="hc"),
        row("done-post", approvable=False, status="live"),
        row("answered"),
    )
    say("answered")
    assert {r["slug"] for r in videos.member_list(NOW)["videos"]} == {"post-one", "answered"}
    later = videos.member_list(NOW + timedelta(days=8))["videos"]
    assert [r["slug"] for r in later] == ["post-one"]
    for slug in ("hc-post", "done-post", "nope"):
        assert refused(lambda s=slug: videos.member_detail(s, NOW)).status == 404


# ── pictures ─────────────────────────────────────────────────────────────────


def test_picture_parts_join_and_are_served_in_bridge_sized_parts(vd: Path) -> None:
    put(row())
    size = 13_000
    chunks = [WEBP[i : i + size] for i in range(0, len(WEBP), size)]
    for n, chunk in enumerate(chunks):
        got = upload(
            part=n,
            parts=len(chunks),
            sha256=sha(WEBP),
            data=base64.b64encode(chunk).decode(),
        )
        assert got == {"ok": True, "done": n == len(chunks) - 1}
    first = videos.picture_part("post-one", "thumb", 0)
    assert first["parts"] == 2 and first["type"] == "image/webp" and len(first["data"]) == 24_000
    second = videos.picture_part("post-one", "thumb", 1)
    assert base64.b64decode(first["data"]) + base64.b64decode(second["data"]) == WEBP
    assert refused(lambda: videos.picture_part("post-one", "thumb", 2)).status == 404
    assert refused(lambda: videos.picture_part("post-one", "wide", 0)).status == 404
    put(row(pictures={"wide": pic()}))
    assert not (vd / "post-one" / "thumb.webp").exists()


def test_a_wrong_sha_type_or_size_is_refused_and_leaves_no_picture(vd: Path) -> None:
    png = b"\x89PNG\r\n\x1a\n" + b"x" * 100
    big = b"RIFF0000WEBP" + b"x" * videos.LIMITS["thumb"]
    put(row(pictures={"thumb": pic(png)}))
    assert refused(lambda: upload(png)).status == 400  # not a webp
    assert refused(lambda: upload(WEBP)).status == 409  # not the declared sha
    assert refused(lambda: upload(png, data=base64.b64encode(b"other").decode())).status == 400
    put(row(pictures={"thumb": pic(big)}))
    assert refused(lambda: upload(big)).status == 400
    assert refused(lambda: upload(big, slug="nope")).status == 404
    assert list((vd / "post-one").glob("*")) == []


# ── the routes ───────────────────────────────────────────────────────────────


async def test_the_admin_routes_read_and_answer(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    ready(row())
    upload()
    listing = (await client.get("/v1/ae/videos", headers=OWNER)).json()
    assert listing["waiting"] == 1
    one = (await client.get("/v1/ae/videos/post-one", headers=OWNER)).json()
    assert one["video"]["excerpt"] == "About nothing."
    part = await client.get("/v1/ae/videos/post-one/picture/thumb/0", headers=OWNER)
    assert part.json()["sha256"] == sha(WEBP)
    assert (await client.get("/v1/ae/videos/nope", headers=OWNER)).status_code == 404
    done = await client.post("/v1/ae/videos/post-one/answer", json=body(2), headers=OWNER)
    assert done.status_code == 200, done.text
    assert done.json()["video"]["answer"]["by"] == "reid"
    again = await client.post("/v1/ae/videos/post-one/answer", json=body(3), headers=OWNER)
    assert again.status_code == 409 and again.json()["state"]["rev"] == 3


async def test_the_routes_are_admin_only_and_the_answer_needs_a_click(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    put(row())
    for method, path, sent in (
        ("get", "/videos", None),
        ("get", "/videos/post-one", None),
        ("get", "/videos/post-one/picture/thumb/0", None),
        ("post", "/videos/packet", json.loads(raw(row()))),
        ("post", "/videos/picture", picture_body()),
        ("post", "/videos/take", {}),
        ("post", "/videos/finish", {"id": "a_" + "a" * 16, "run": "r_" + "b" * 16, "ok": True}),
        ("post", "/videos/post-one/answer", body()),
    ):
        got = await client.request(method, f"/v1/ae{path}", json=sent, headers=OTHER)
        assert got.status_code == 403, (path, got.text)
    for heads in (
        {**OWNER, "Authorization": "Bearer x"},
        {"X-Forwarded-Email": "owner@example.com"},
        {**OWNER, "Sec-Fetch-Site": "cross-site"},
    ):
        got = await client.post("/v1/ae/videos/post-one/answer", json=body(), headers=heads)
        assert got.status_code == 403, heads
    assert get()["rev"] == 1


async def test_the_box_routes_take_an_admin_token(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    heads = {**OWNER, "Authorization": "Bearer x"}
    stored = await client.post("/v1/ae/videos/packet", content=raw(row()), headers={
        **heads, "Content-Type": "application/json"})  # fmt: skip
    assert stored.status_code == 200 and len(stored.json()["need"]) == 2, stored.text
    sent = await client.post("/v1/ae/videos/picture", json=picture_body(), headers=heads)
    assert sent.json() == {"ok": True, "done": True}
    assert (await client.post("/v1/ae/videos/take", json={}, headers=heads)).json() == {}
    say()
    job = (await client.post("/v1/ae/videos/take", json={}, headers=heads)).json()
    finish = {"id": job["id"], "run": job["run"], "ok": True, "note": "", "run_url": RUN_URL}
    assert (await client.post("/v1/ae/videos/finish", json=finish, headers=heads)).json() == {
        "ok": True
    }
    finish["run"] = "r_" + "0" * 16
    stale = await client.post("/v1/ae/videos/finish", json=finish, headers=heads)
    assert stale.status_code == 409


async def test_the_card_off_answers_off_and_refuses_writes(
    client: httpx.AsyncClient, ae_admins: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    put(row())
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    for path in ("", "/post-one", "/post-one/picture/thumb/0"):
        got = await client.get(f"/v1/ae/videos{path}", headers=OWNER)
        assert got.json() == {"off": True, "card": "videos"}, path
    for path, sent in (
        ("/take", {}),
        ("/packet", json.loads(raw(row()))),
        ("/picture", picture_body()),
        ("/finish", {"id": "a_" + "a" * 16, "run": "r_" + "b" * 16, "ok": True}),
        ("/post-one/answer", body()),
    ):
        got = await client.post(f"/v1/ae/videos{path}", json=sent, headers=OWNER)
        assert got.status_code == 404, path


# ── the Streams site ─────────────────────────────────────────────────────────


def _member() -> dict[str, str]:
    return cookie(session_for())


async def test_a_member_reads_ae_posts_and_their_pictures(
    web: httpx.AsyncClient, site: dict[str, Any]
) -> None:
    ready(row(), row("hc-post", channel="hc"))
    upload()
    base = f"{ss.PREFIX}/api/blog"
    listing = await web.get(base, headers=_member())
    assert [r["slug"] for r in listing.json()["videos"]] == ["post-one"]
    assert (await web.get(f"{base}/post-one", headers=_member())).json()["video"]["rev"] == 2
    got = await web.get(f"{base}/post-one/thumb.webp?v={sha(WEBP)}", headers=_member())
    assert got.status_code == 200 and got.content == WEBP
    assert got.headers["cache-control"].startswith("private")
    assert got.headers["content-type"] == "image/webp"
    for path in (
        "/hc-post",
        "/nope",
        "/hc-post/thumb.webp",
        "/post-one/phone.webp",
        "/post-one/thumb.png",
        f"/post-one/thumb.webp?v={'0' * 64}",
    ):
        assert (await web.get(f"{base}{path}", headers=_member())).status_code == 404, path
    for path in ("", "/post-one", "/post-one/thumb.webp"):
        assert (await web.get(f"{base}{path}")).status_code == 401


async def test_a_member_answers_as_steve_behind_the_write_guard(
    web: httpx.AsyncClient, site: dict[str, Any]
) -> None:
    ready(row(), row("hc-post", channel="hc"))
    token = session_for()
    url = f"{ss.PREFIX}/api/blog/post-one/answer"
    good = write_headers(token)
    for name in ("Origin", "Sec-Fetch-Site", "X-AE-Streams"):
        heads = {k: v for k, v in good.items() if k.lower() != name.lower()}
        assert (await web.post(url, json=body(), headers=heads)).status_code == 403, name
    assert (await web.post(url, content=b"x" * 9000, headers=good)).status_code == 413
    assert (await web.post(url, json=body(rev=True), headers=good)).status_code == 400
    hc = await web.post(f"{ss.PREFIX}/api/blog/hc-post/answer", json=body(), headers=good)
    assert hc.status_code == 404
    done = await web.post(url, json=body(2), headers=good)
    assert done.status_code == 200, done.text
    answer = done.json()["video"]["answer"]
    assert answer["by"] == STEVE and answer["by_name"] == "Steve"
    again = await web.post(url, json=body(3), headers=good)
    assert again.status_code == 409 and again.json()["state"]["rev"] == 3


async def test_the_site_blog_is_off_with_the_card_off(
    web: httpx.AsyncClient, site: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    put(row())
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    base = f"{ss.PREFIX}/api/blog"
    for path in ("", "/post-one", "/post-one/thumb.webp"):
        assert (await web.get(f"{base}{path}", headers=_member())).status_code == 404
    got = await web.post(
        f"{base}/post-one/answer", json=body(), headers=write_headers(session_for())
    )
    assert got.status_code == 404


# ── the relay ────────────────────────────────────────────────────────────────


class Server:
    """The box routes, answered by the store."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1/ae/videos/")
        try:
            if path == "packet":
                return httpx.Response(200, json=videos.put_packet(request.content, NOW))
            if path == "picture":
                part = videos.PictureIn.model_validate_json(request.content)
                return httpx.Response(200, json=videos.put_picture(part))
            if path == "take":
                return httpx.Response(200, json=videos.take(NOW))
            if path == "finish":
                done = videos.FinishIn.model_validate_json(request.content)
                return httpx.Response(200, json=videos.finish(done))
        except videos.VideosError as exc:
            return httpx.Response(exc.status, json={"error": {"message": exc.message}})
        return httpx.Response(404)


async def test_the_relay_sends_takes_and_finishes_with_its_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    server = httpx.MockTransport(Server())
    big = WEBP * 30  # two parts
    out = io.StringIO()
    sent = raw(row(pictures={"wide": pic(big)}))
    assert await videos_relay.run_put(sent, SETTINGS, transport=server, out=out) == 0
    assert json.loads(out.getvalue())["need"][0]["kind"] == "wide"
    path = tmp_path / "wide.webp"
    path.write_bytes(big)
    out = io.StringIO()
    code = await videos_relay.run_put_picture(
        "post-one", "wide", path, SETTINGS, transport=server, out=out
    )
    assert code == 0 and json.loads(out.getvalue()) == {"ok": True, "done": True}
    say(rev=2, blind=True)
    out = io.StringIO()
    assert await videos_relay.run_take(SETTINGS, transport=server, out=out) == 0
    job = json.loads(out.getvalue())
    out = io.StringIO()
    args = (job["id"], job["run"], SETTINGS)
    assert (
        await videos_relay.run_finish(
            *args, progress=True, run_url=RUN_URL, transport=server, out=out
        )
        == 0
    )
    assert await videos_relay.run_finish(*args, error="boom", transport=server, out=out) == 0
    assert get()["answer"]["note"] == "boom"
    capsys.readouterr()
    assert await videos_relay.run_finish(*args, transport=server, out=out) == 3
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1 and "409" in err and "secret-token" not in err
    assert await videos_relay.run_finish("bad", job["run"], SETTINGS) == 2
    assert await videos_relay.run_put(b"{no", SETTINGS, transport=server) == 1
    down = httpx.MockTransport(lambda _r: httpx.Response(500))
    assert await videos_relay.run_take(SETTINGS, transport=down) == 1
    assert (
        await videos_relay.run_put_picture("post-one", "thumb", tmp_path / "none", SETTINGS) == 1
    )


def test_the_cli_refuses_an_unusable_finish_or_progress() -> None:
    ids = ["a_" + "a" * 16, "r_" + "b" * 16]
    for argv in (["finish", *ids], ["progress", *ids]):
        with pytest.raises(SystemExit) as err:
            videos_relay.main(argv)
        assert err.value.code == 2


async def test_a_post_with_the_slug_drafts_has_its_own_routes(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    ready(row("drafts"))
    got = await client.get("/v1/ae/videos/drafts", headers=OWNER)
    assert got.status_code == 200 and got.json()["video"]["slug"] == "drafts", got.text
    answered = await client.post("/v1/ae/videos/drafts/answer", json=body(2), headers=OWNER)
    assert answered.status_code == 200, answered.text


# ── the Needs you row ────────────────────────────────────────────────────────


async def needs(now: datetime = NOW) -> dict[str, Any] | None:
    """The one row of a clean read, or None when nothing waits."""
    reading = await attention.read_videos(now)
    assert not reading.unknown and len(reading.items) <= 1
    return reading.items[0] if reading.items else None


async def test_needs_you_has_no_row_while_nothing_waits() -> None:
    put(row())  # its page picture is not here, so nobody can answer it yet
    assert await needs() is None


async def test_needs_you_names_the_one_post_and_opens_it() -> None:
    ready(row())
    item = await needs()
    assert item is not None
    assert (item["id"], item["source"], item["kind"]) == ("videos:blog", "videos", "blog-post")
    assert (item["title"], item["meta"]) == ("Approve the blog post", "AE · A Made Up Post")
    assert (item["tone"], item["count"], item["slug"]) == ("review", 1, "post-one")
    assert item["dismissible"] and item["actions"] == ["dismiss"]


async def test_needs_you_is_one_row_for_several_posts_with_the_next_one_named() -> None:
    ready(
        row("no-time", title="No Time", publish_at=None),
        row("later", title="Later"),
        row("sooner", title="Sooner", channel="hc", publish_at="2098-01-05T15:00:00Z"),
    )
    item = await needs()
    assert item is not None
    assert (item["title"], item["meta"]) == ("Approve 3 blog posts", "HC · Next: Sooner")
    assert item["count"] == 3 and "slug" not in item


@pytest.mark.parametrize(
    ("publish_at", "tone"),
    [
        ("2026-12-31T17:00:00Z", "urgent"),
        ("2027-01-01T18:00:00Z", "urgent"),
        ("2027-01-01T18:00:01Z", "review"),
        (None, "review"),
    ],
)
async def test_needs_you_is_urgent_a_day_before_the_post_goes_out(
    publish_at: str | None, tone: str
) -> None:
    ready(row(publish_at=publish_at))
    item = await needs()
    assert item is not None and item["tone"] == item["state"]["tier"] == tone


async def test_needs_you_comes_back_when_a_second_post_goes_out_within_a_day() -> None:
    ready(
        row("late", publish_at="2026-12-31T17:00:00Z"),
        row("next", publish_at="2027-01-03T18:00:00Z"),
    )
    put_away = await needs()
    same = await needs(NOW + timedelta(minutes=5))
    assert put_away is not None and same is not None and put_away["tone"] == "urgent"
    assert git_issues.worse(put_away["state"], same["state"]) is None
    later = datetime(2027, 1, 2, 19, tzinfo=UTC)
    posts, _sure = videos.waiting_posts(later)
    now = attention.blog_item(posts, later, sure=True)
    assert now["tone"] == "urgent" and git_issues.worse(put_away["state"], now["state"])


async def test_needs_you_drops_an_answered_post_and_lists_it_again_when_undone_or_failed() -> None:
    ready(row())
    first = await needs()
    say()
    assert await needs() is None

    def undo(state: dict[str, Any]) -> None:
        state["rows"]["post-one"]["answer"] = None

    videos.store().mutate(undo, now=NOW)
    assert first is not None and await needs() == first

    say()
    put(row(title="Another Title"))  # ends the queued answer as failed
    assert get()["answer"]["state"] == "failed"
    again = await needs()
    assert again is not None
    # so a row put away before the answer comes back too
    assert set(again["state"]["grows"]) - set(first["state"]["grows"])


async def test_needs_you_says_not_read_for_a_broken_store_and_for_an_old_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ready(row())
    old = await attention.read_videos(NOW + timedelta(hours=1))
    assert old.unknown and [i["dismissible"] for i in old.items] == [False]
    assert [s.ok for s in old.scopes] == [False]

    def broken(*_a: Any) -> None:
        raise OSError("no")

    monkeypatch.setattr(videos, "waiting_posts", broken)
    failed = await attention.read_one("videos", NOW)
    assert failed.unknown and failed.items == []


async def test_needs_you_has_no_blog_source_while_the_card_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ready(row())
    assert "videos" not in admin_cards.off_sources()
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    assert "videos" in admin_cards.off_sources()
    reading = await attention.read_videos(NOW)
    assert (reading.items, reading.scopes, reading.unknown) == ([], [], False)
