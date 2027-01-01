"""A stream's YouTube details and the channel report, server side (2026-12-31). Every name, id,
address and hash is made up.

The store, the stream list lookup, the routes and the box relay. No test reaches the network.
"""

from __future__ import annotations

import io
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_livestreams import GIST, FakeGist, make_slot
from test_streams_site import cookie, session_for, site, web  # noqa: F401 (fixtures)
from test_videos import NOW, OTHER, OWNER, SETTINGS, row
from test_videos import refused as refusal

from ae_omni_policies import (
    admin_cards,
    livestreams,
    stream_details,
    stream_details_relay,
    streams_site,
    videos,
)

VID, HCV = "aaaaaaaaaaa", "hhhhhhhhhhh"
DAY = date(2027, 1, 7)
START = datetime.fromisoformat("2027-01-07T17:30:00+00:00")
SHA, SHA2 = "1" * 64, "2" * 64


def stream(video: str = VID, channel: str = "ae", **over: Any) -> stream_details.Stream:
    base = {
        "video": video,
        "channel": channel,
        "day": DAY,
        "start": START,
        "host": "reid",
        "guest_email": "pat@example.com",
    }
    return stream_details.Stream(**(base | over))


KNOWN = {VID: stream(), HCV: stream(HCV, "hc")}


def refused(status: int, call: Any) -> videos.VideosError:
    why = refusal(call)
    assert why.status == status, why.message
    return why


@pytest.fixture(autouse=True)
def state_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "ae-stream-details.json"
    monkeypatch.setenv("AE_PRIVATE_CARDS", videos.CARD_ID)
    monkeypatch.setenv(stream_details.FILE_ENV, str(path))
    stream_details.reset_store()
    return path


def draft(sha: str = SHA, **over: Any) -> dict[str, Any]:
    return {
        "made_at": "2026-12-31T17:00:00Z",
        "mail": {"from": "pat@example.com", "at": "2026-12-30T17:00:00Z"},
        "title": "A made-up title",
        "description": "Line one\nLine two",
        "tags": ["dax", "power bi"],
        "playlists": ["Livestreams"],
        "playlist_choices": ["Livestreams", "DAX"],
        "settings": [{"label": "Latency", "now": "low", "then": "ultra low"}],
        "blog": {"date": "2027-01-05", "host": "reid"},
        "notes": [{"field": "title", "text": "cut"}, {"field": "title", "text": "again"}],
        "sha256": sha,
    } | over


def view(video: str = VID, now: datetime = NOW) -> dict[str, Any]:
    return stream_details.view(video, KNOWN, now)


def click(
    op: str, video: str = VID, now: datetime = NOW, known: Any = None, **over: Any
) -> dict[str, Any]:
    held = stream_details.view(video, KNOWN, now)
    known = KNOWN if known is None else known
    if op != "publish":
        body = stream_details.RevIn(**({"rev": held["rev"]} | over))
        return getattr(stream_details, op)(video, known, body, now)
    shown = held["draft"] or draft()
    body = {
        "rev": held["rev"],
        "sha256": shown["sha256"],
        "title": shown["title"],
        "description": shown["description"],
        "tags": shown["tags"],
        "playlists": shown["playlists"],
        "blog": shown["blog"] if video == VID else None,
    } | over
    return stream_details.publish(video, known, stream_details.PublishIn(**body), now)


def take(now: datetime = NOW, known: Any = KNOWN) -> dict[str, Any]:
    return stream_details.take(known, now)


def end(job: dict[str, Any], ok: bool = True, now: datetime = NOW, **over: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"id": job["id"], "run": job["run"], "ok": ok}
    if ok and job["kind"] == "draft":
        body["draft"] = draft()
    return stream_details.finish(stream_details.FinishIn(**(body | over)), now)


def reach(state: str, video: str = VID) -> dict[str, Any]:
    """Bring the record to *state*; the job last taken."""
    if state == "none":
        return {}
    click("ask_draft", video)
    if state == "asked":
        return {}
    job = take()
    if state == "drafting":
        return job
    if state == "failed":
        end(job, ok=False, note="no luck")
        return job
    end(job)
    if state == "ready":
        return job
    click("publish", video)
    if state == "queued":
        return job
    job = take()
    if state == "done":
        end(job, done={"settings": ["Latency"], "playlists": ["Livestreams"], "blog": True})
    return job


CLICKS = ("ask_draft", "publish", "dismiss", "reopen")
ALLOWED = {
    "none": {"ask_draft"},
    "asked": set(),
    "drafting": set(),
    "ready": {"ask_draft", "publish", "dismiss"},
    "failed": {"ask_draft", "dismiss"},  # publish too once there is a draft, below
    "queued": set(),
    "sent": set(),
    "done": {"ask_draft"},
}


@pytest.mark.parametrize("state", ALLOWED)
def test_every_state_against_every_click_and_box_call(state: str) -> None:
    for op in CLICKS:
        stream_details.reset_store(stream_details.DetailsStore(None))
        reach(state)
        before = view()
        assert before["state"] == state
        if op in ALLOWED[state]:
            assert click(op)["rev"] == before["rev"] + 1
        else:
            why = refused(409, lambda o=op: click(o))
            assert why.state["rev"] == before["rev"] and view() == before
    stream_details.reset_store(stream_details.DetailsStore(None))
    job = reach(state)
    taken = take()
    assert bool(taken) == (state in ("asked", "queued"))
    if state not in ("drafting", "sent"):
        stale = {"id": job.get("id", "s_" + "0" * 16), "run": "r_" + "0" * 16, "kind": "draft"}
        refused(409, lambda: end(stale))


def test_the_view_never_shows_the_job_and_done_drops_the_draft() -> None:
    reach("sent")
    shown = view()
    assert "job" not in shown and "run" not in json.dumps(shown)
    stream_details.reset_store(stream_details.DetailsStore(None))
    reach("done")
    shown = view()
    assert shown["draft"] is None and shown["done"]["blog"] and shown["done_at"]


def test_publish_sends_exactly_what_was_typed_and_keeps_it_after_a_failure() -> None:
    reach("ready")
    click("publish", title=" Mine ", tags=["a b"], playlists=["DAX", "Livestreams"])
    job = take()
    assert job["kind"] == "publish" and job["channel"] == "ae" and job["host"] == "reid"
    assert job["content"] == {
        "title": "Mine",
        "description": "Line one\nLine two",
        "tags": ["a b"],
        "playlists": ["Livestreams", "DAX"],
        "blog": {"date": "2027-01-05", "host": "reid"},
        "settings": draft()["settings"],
    }
    end(job, ok=False, note="no")
    assert view()["draft"]["title"] == "Mine" and view()["state"] == "failed"
    assert click("publish")["state"] == "queued"


def test_an_old_rev_or_sha_and_a_second_press_are_refused() -> None:
    reach("ready")
    refused(409, lambda: click("publish", rev=0))
    refused(409, lambda: click("publish", sha256=SHA2))
    rev = view()["rev"]
    click("publish")
    refused(409, lambda: click("publish", rev=rev))
    refused(409, lambda: click("publish"))
    stream_details.reset_store(stream_details.DetailsStore(None))
    click("ask_draft")
    refused(409, lambda: click("ask_draft", rev=0))


@pytest.mark.parametrize(
    ("over", "word"),
    [
        ({"title": " "}, "title"),
        ({"title": "a" * 101}, "title"),
        ({"title": "\U0001f600" * 51}, "title"),  # 51 to Python, 102 to JavaScript
        ({"title": "a <b>"}, "title"),
        ({"title": "a\nb"}, "title"),
        ({"description": "é" * 2501}, "description"),
        ({"description": "a > b"}, "description"),
        ({"tags": ["a" * 249, "b" * 251]}, "tags"),  # 500 plus the comma
        ({"tags": ["a" * 496 + " bb"]}, "tags"),  # a tag with a space counts two more
        ({"tags": ["a" * 496 + "\xa0bb"]}, "tags"),  # so does any other white space
        ({"tags": ["a,b"]}, "tags"),
        ({"tags": [""]}, "tags"),
        ({"playlists": ["DAX"]}, "playlists"),
        ({"playlists": ["Livestreams", "Other"]}, "playlists"),
        ({"blog": {"date": "2026-12-30", "host": "reid"}}, "blog"),
        ({"blog": {"date": "2027-01-08", "host": "reid"}}, "blog"),
    ],
)
def test_a_refused_publish_names_the_field(over: dict[str, Any], word: str) -> None:
    reach("ready")
    assert word in refused(400, lambda: click("publish", **over)).message.lower()
    assert view()["state"] == "ready"


def test_the_limits_themselves_pass_and_no_blog_is_allowed() -> None:
    reach("ready")
    click(
        "publish",
        title="\U0001f600" * 50,
        description="é" * 2500,
        tags=["a" * 249, "b" * 250],
        blog={"date": "2027-01-07", "host": "both"},
    )
    stream_details.reset_store(stream_details.DetailsStore(None))
    reach("ready")
    assert click("publish", blog=None)["state"] == "queued"


def test_a_tag_with_a_non_breaking_space_passes_at_500() -> None:
    reach("ready")
    assert click("publish", tags=["a" * 495 + "\xa0bb"])["state"] == "queued"


def test_hc_has_no_blog() -> None:
    reach("ready", HCV)
    why = refused(400, lambda: click("publish", HCV, blog={"date": None, "host": "reid"}))
    assert "AE" in why.message
    click("publish", HCV)
    job = take()
    assert job["channel"] == "hc" and job["content"]["blog"] is None


def test_a_draft_needs_a_guest_address_and_a_host_and_a_stream_not_aired() -> None:
    for over, why in (
        ({"guest_email": None}, stream_details.NO_MAIL),
        ({"host": None}, "Pick the host first."),
    ):
        known = {VID: stream(**over)}
        assert stream_details.view(VID, known, NOW)["can_draft"] == {"ok": False, "why": why}
        assert refused(409, lambda k=known: click("ask_draft", known=k)).message == why
    reach("ready")
    for op in CLICKS:
        why = refused(409, lambda o=op: click(o, now=START))
        assert why.message == stream_details.AIRED
    refused(404, lambda: click("ask_draft", known={}))
    refused(503, lambda: stream_details.view(VID, None, NOW))


@pytest.mark.parametrize(
    ("state", "known", "why"),
    [
        ("asked", {}, stream_details.NOT_LISTED),
        ("queued", {}, stream_details.NOT_LISTED),
        ("asked", {VID: stream(start=NOW)}, stream_details.AIRED),
        ("queued", {VID: stream(channel="hc")}, stream_details.OTHER_CHANNEL),
    ],
)
def test_a_waiting_job_is_rechecked_before_it_is_handed_out(
    state: str, known: dict[str, Any], why: str
) -> None:
    reach(state)
    assert take(known=None) == {} and view()["state"] == state  # no schedule, nothing ends
    assert take(known=known) == {}
    assert (view()["state"], view()["note"]) == ("failed", why)


def test_a_passed_blog_date_is_not_published_and_an_answer_binds_the_channel() -> None:
    reach("queued")
    assert take(NOW + timedelta(days=6)) == {}
    assert view()["note"] == stream_details.DATE_PASSED
    moved = {VID: stream(channel="hc")}
    refused(409, lambda: click("publish", known=moved, blog=None))


def test_the_queue_is_in_the_order_of_the_presses() -> None:
    click("ask_draft", HCV)
    click("ask_draft", VID)
    assert [take()["video"], take()["video"], take()] == [HCV, VID, {}]


@pytest.mark.parametrize(("state", "hours"), [("drafting", 1), ("sent", 2)])
def test_silence_ends_a_job_once_and_its_late_end_still_counts(state: str, hours: int) -> None:
    job = reach(state)
    almost, later = NOW + timedelta(hours=hours), NOW + timedelta(hours=hours, minutes=1)
    assert take(almost) == {} and view(now=almost)["state"] == state
    assert (view(now=later)["state"], view(now=later)["note"]) == (
        "failed",
        stream_details.NO_WORD,
    )
    assert take(later) == {} and take(later + timedelta(days=1)) == {}  # never handed out again
    assert end(job, now=later) == {"ok": True}
    assert view(now=later)["state"] == ("ready" if state == "drafting" else "done")
    refused(409, lambda: end(job, now=later))


def lost_draft_job() -> tuple[dict[str, Any], datetime]:
    """A ready draft, and a second draft job that was given up for silence."""
    reach("ready")
    click("ask_draft")
    old = take()
    later = NOW + timedelta(hours=2)
    assert view(now=later)["state"] == "failed"
    return old, later


def late_end(old: dict[str, Any], later: datetime) -> None:
    before = view(now=later)
    assert end(old, now=later, draft=draft("3" * 64, title="Late")) == {"ok": True}
    assert view(now=later) == before
    refused(409, lambda: end(old, now=later))


def test_a_late_draft_does_not_replace_a_newer_one() -> None:
    old, later = lost_draft_job()
    click("ask_draft", now=later)
    end(take(later), now=later, draft=draft(SHA2, title="Newer"))
    late_end(old, later)
    assert view()["draft"]["title"] == "Newer"


def test_a_late_draft_does_not_replace_the_one_kept_by_not_now() -> None:
    old, later = lost_draft_job()
    click("dismiss", now=later)
    late_end(old, later)
    assert click("reopen", now=later)["draft"]["sha256"] == SHA


def test_a_late_draft_does_not_replace_typed_text_of_a_publish() -> None:
    old, later = lost_draft_job()
    click("publish", now=later, title="Mine")
    late_end(old, later)
    job = take(later)
    assert job["content"]["title"] == "Mine"
    end(job, ok=False, note="no", now=later)
    assert view()["draft"]["title"] == "Mine"


def test_a_publish_carries_the_approved_settings_of_the_stored_draft() -> None:
    reach("ready")
    rows = view()["draft"]["settings"]
    assert rows
    with pytest.raises(ValueError):
        click("publish", settings=[])  # never from the request
    click("publish")
    assert take()["content"]["settings"] == rows


@pytest.mark.parametrize(
    ("day", "why"),
    [(date(2027, 1, 4), stream_details.DATE_LATE), (date(2027, 1, 5), "")],
)
def test_the_blog_date_is_checked_against_the_stream_day_of_now(day: date, why: str) -> None:
    reach("queued")  # blog date 2027-01-05
    job = take(known={VID: stream(day=day)})
    assert bool(job) == (not why) and view()["note"] == why


def test_a_draft_job_takes_the_guest_host_and_channel_of_now() -> None:
    click("ask_draft")
    moved = stream(channel="hc", host="steve", guest_email="new@example.com")
    job = take(known={VID: moved})
    assert (job["channel"], job["host"], job["guest_email"]) == ("hc", "steve", "new@example.com")
    end(job)
    assert stream_details.store().read()["rows"][VID]["channel"] == "hc"


@pytest.mark.parametrize(
    ("over", "why"),
    [({"guest_email": None}, stream_details.NO_MAIL), ({"host": None}, stream_details.NO_HOST)],
)
def test_a_waiting_draft_without_guest_or_host_fails(over: dict[str, Any], why: str) -> None:
    click("ask_draft")
    assert take(known={VID: stream(**over)}) == {}
    assert (view()["state"], view()["note"]) == ("failed", why)


def test_a_late_failure_or_publish_does_not_undo_a_newer_press() -> None:
    job = reach("sent")
    later = NOW + timedelta(hours=3)
    assert take(later) == {}
    click("publish", now=later)
    refused(409, lambda: end(job, now=later))
    refused(409, lambda: end(job, ok=False, now=later))
    assert view()["state"] == "queued"


def test_a_good_draft_job_needs_its_draft_and_a_stale_run_is_refused() -> None:
    job = reach("drafting")
    refused(400, lambda: end(job, draft=None))
    refused(409, lambda: end({**job, "run": "r_" + "0" * 16}))
    assert view()["state"] == "drafting"


def test_dismiss_keeps_the_draft_30_days() -> None:
    reach("ready")
    shown = click("dismiss")
    assert shown["state"] == "none" and shown["kept"] and shown["draft"] is None
    assert click("reopen")["draft"]["sha256"] == SHA
    click("dismiss")
    month = NOW + timedelta(days=31)
    far = {VID: stream(start=month + timedelta(days=5))}
    refused(409, lambda: click("reopen", now=month, known=far))
    stream_details.store().mutate(lambda s: None, now=month)
    assert not view()["kept"]


def test_the_list_rows_count_what_needs_him() -> None:
    def rows(now: datetime = NOW) -> dict[str, Any]:
        return stream_details.summary(f"{VID},{HCV}", KNOWN, now)

    assert rows()[VID] == {"state": "none", "needs": 0}
    reach("ready")
    assert rows()[VID] == {"state": "ready", "needs": 1}  # one part, two notes
    assert rows(START)[VID]["needs"] == 0
    refused(400, lambda: stream_details.summary(",".join([VID] * 21), KNOWN))
    refused(400, lambda: stream_details.summary("../x", KNOWN))


def test_a_broken_state_file_is_never_written_over(state_file: Path) -> None:
    state_file.write_text("{half")
    for call in (lambda: click("ask_draft"), take, lambda: stream_details.put_report(packet())):
        with pytest.raises(OSError, match="not valid JSON"):
            call()
    assert state_file.read_text() == "{half"


def test_the_fullest_view_fits_the_bridge() -> None:
    q = '"'
    full = draft(
        title=q * 200,
        description=q * 5000,
        tags=[q * 100] * 6,
        playlists=[q * 150] + [c * 150 for c in "abcdefghi"],
        playlist_choices=[q * 150] + [c * 150 for c in "abcdefghijklm"],
        settings=[{"label": q * 40, "now": q * 40, "then": q * 40}] * 12,
        notes=[{"field": "description", "text": q * 200}] * 12,
        mail={"from": q * 254, "at": "2026-12-30T17:00:00Z"},
    )
    end(reach("drafting"), draft=full)
    assert livestreams._units(view()) < livestreams.RESPONSE_CAP
    click(
        "publish",
        title=q * 100,
        tags=[q * 100] * 4,
        playlists=full["playlists"],
        blog=None,
    )
    job = take()
    end(job, ok=False, note=q * 900)
    assert livestreams._units(view()) < livestreams.RESPONSE_CAP


@pytest.mark.parametrize(
    "over",
    [
        {"title": "\U0001f600" * 101},
        {"description": "é" * 2501},
        {"notes": [{"field": "title", "text": "x" * 201}]},
        {"title": "a\x00"},
        {"title": "\ud800"},
    ],
)
def test_a_draft_over_a_limit_is_refused(over: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        stream_details.Draft.model_validate(draft(**over))


# ── the report ────────────────────────────────────────────────────────────────


def packet(day: str = "2026-12-28", **over: Any) -> bytes:
    numbers = {"views": 10, "hours": 2.5, "subs": 1, "gained": 2, "lost": 1}
    body = {
        "version": 1,
        "date": day,
        "next": "2027-01-04",
        "channels": {"ae": numbers | {"usual": numbers, "ideas": ["a", "b", "c"]}},
        "text": "# Week\n",
        "url": "https://github.com/example/example/issues/1",
    }
    return json.dumps(body | over).encode()


def test_six_reports_are_kept_and_an_older_one_does_not_take_over() -> None:
    assert stream_details.report() == {"date": None, "dates": []}
    for n in range(1, 9):
        stream_details.put_report(packet(f"2026-12-{n:02d}"), NOW)
    stream_details.put_report(packet("2026-12-05", text="again"), NOW)
    got = stream_details.report()
    assert got["date"] == "2026-12-08" and len(got["dates"]) == 6
    assert stream_details.report("2026-12-05")["text"] == "again"
    stream_details.put_report(packet("2026-11-01"), NOW)
    assert "2026-11-01" not in stream_details.report()["dates"]
    refused(404, lambda: stream_details.report("2026-11-01"))
    refused(400, lambda: stream_details.put_report(packet("2027-02-01"), NOW))
    refused(400, lambda: stream_details.put_report(packet(text="é" * 40_000), NOW))


def test_a_long_report_with_the_worst_characters_comes_in_parts_under_the_cap() -> None:
    text = ('"' * 99 + "\n") * 500 + "\\" * 10_000
    usual = {"views": 1e12, "hours": 1e12, "subs": 1e12}
    full = usual | {"gained": 1e12, "lost": 1e12, "usual": usual, "ideas": ['"' * 140] * 3}
    stream_details.put_report(packet(text=text, channels={"ae": full, "hc": full}), NOW)
    parts = stream_details.report()["parts"]
    got = [stream_details.report(None, n) for n in range(1, parts + 1)]
    assert parts > 1 and "".join(g["text"] for g in got) == text
    assert max(livestreams._units(g) for g in got) < livestreams.RESPONSE_CAP
    refused(404, lambda: stream_details.report(None, parts + 1))


def test_a_report_without_numbers_is_taken() -> None:
    stream_details.put_report(packet(channels={"hc": {"ideas": ["a"]}}), NOW)
    assert stream_details.report()["channels"]["hc"]["views"] is None


def test_a_long_idea_is_cut_to_one_line_and_the_report_is_kept() -> None:
    ideas = ["one\r\ntwo\x07\tthree", "a" * 139 + "\U0001f600", "b" * 500]
    stream_details.put_report(packet(channels={"ae": {"ideas": ideas}}), NOW)
    got = stream_details.report()["channels"]["ae"]["ideas"]
    assert got == ["one two three", "a" * 139, "b" * 140]


# ── the stream list, the routes, the other pages ─────────────────────────────


@pytest.fixture
def gist(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeGist:
    watch = "https://www.youtube.com/watch?v="
    fake = FakeGist(
        make_slot("ae-2027-01-07", host="joint", youtubeBroadcastUrl=watch + VID),
        make_slot("hc-2027-01-08", youtubeBroadcastUrl=f"https://youtu.be/{HCV}"),
    )
    monkeypatch.setenv(livestreams.TOKEN_ENV, "test-token")
    monkeypatch.setenv(livestreams.GIST_ENV, GIST)
    monkeypatch.setenv(livestreams.FILE_ENV, str(tmp_path / "ticks.json"))
    monkeypatch.setenv(admin_cards.PRIVATE_ENV, f"{videos.CARD_ID},livestreams")
    monkeypatch.setattr(livestreams, "_gist_call", fake)
    monkeypatch.setattr(livestreams, "utcnow", lambda: NOW)
    monkeypatch.setattr(stream_details.shorts, "utcnow", lambda: NOW)
    livestreams.reset_service()
    return fake


@pytest.mark.usefixtures("gist")
async def test_the_stream_list_gives_video_channel_and_host() -> None:
    known = await stream_details.streams()
    assert known is not None
    assert (known[VID].channel, known[VID].host, known[VID].day) == ("ae", "both", DAY)
    assert (known[HCV].channel, known[HCV].host) == ("hc", "reid")
    assert known[VID].guest_email == "pat@example.com"
    for url in (f"https://youtube.com/live/{VID}", f"https://studio.youtube.com/video/{VID}/edit"):
        assert stream_details.video_id(url) == VID
    assert stream_details.video_id("https://example.com/watch?v=" + VID) is None


@pytest.mark.parametrize(("clock", "aired"), [("08:59", False), ("09:00", True)])
async def test_a_calendar_start_today_counts_as_aired(
    gist: FakeGist, clock: str, aired: bool
) -> None:
    today = NOW.astimezone(livestreams.PACIFIC).date().isoformat()
    slot = make_slot(
        f"ae-{today}",
        youtubeBroadcastUrl=f"https://youtu.be/{VID}",
        youtubeScheduledStartTime=None,
        calendarStartTime=f"{today}T09:00:00",
        calendarStartTimeZone="Pacific Standard Time",
    )
    gist.__init__(slot)
    known = await stream_details.streams()
    assert known is not None
    now = datetime.fromisoformat(f"{today}T{clock}:00").replace(tzinfo=livestreams.PACIFIC)
    assert known[VID].aired(now) is aired


async def test_a_failed_refresh_refuses_presses_and_take_but_not_the_view(
    client: httpx.AsyncClient,
    ae_admins: set[str],
    gist: FakeGist,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await stream_details.streams() is not None
    reach("asked")

    def down(*_args: Any, **_kwargs: Any) -> bytes:
        raise livestreams.GistError("GitHub did not answer")

    monkeypatch.setattr(livestreams, "_gist_call", down)
    monkeypatch.setattr(livestreams, "CACHE_S", 0)
    assert await stream_details.streams() is None
    box = {**OWNER, "Authorization": "Bearer x"}
    took = await client.post(BASE + "/streams/take", json={}, headers=box)
    assert took.json() == {} and view()["state"] == "asked", took.text
    path, sent = CLICK_ROUTES[0]
    pressed = await client.post(BASE + path, json=sent, headers=OWNER)
    assert pressed.status_code == 503, pressed.text
    for read in (f"/streams/{VID}", f"/streams?ids={VID}"):
        got = await client.get(BASE + read, headers=OWNER)
        assert got.status_code == 200, got.text


BASE = "/v1/ae/videos"
CLICK_ROUTES = (
    (f"/streams/{VID}/draft", {"rev": 0}),
    (
        f"/streams/{VID}/publish",
        {
            "rev": 0,
            "sha256": SHA,
            "title": "t",
            "description": "d",
            "tags": [],
            "playlists": [],
            "blog": None,
        },
    ),
    (f"/streams/{VID}/dismiss", {"rev": 0}),
    (f"/streams/{VID}/reopen", {"rev": 0}),
)
BOX_ROUTES = (
    ("/streams/take", {}),
    ("/streams/finish", {"id": "s_" + "a" * 16, "run": "r_" + "b" * 16, "ok": False}),
    ("/report", json.loads(packet())),
)
READS = ("/streams?ids=" + VID, f"/streams/{VID}", "/report")


@pytest.mark.usefixtures("gist")
async def test_who_may_call_the_new_routes(
    client: httpx.AsyncClient, ae_admins: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for path, sent in CLICK_ROUTES + BOX_ROUTES:
        got = await client.post(BASE + path, json=sent, headers=OTHER)
        assert got.status_code == 403, (path, got.text)
    for path in READS:
        assert (await client.get(BASE + path, headers=OTHER)).status_code == 403, path
    for heads in (
        {**OWNER, "Authorization": "Bearer x"},
        {"X-Forwarded-Email": "owner@example.com"},
        {**OWNER, "Sec-Fetch-Site": "cross-site"},
    ):
        for path, sent in CLICK_ROUTES:
            got = await client.post(BASE + path, json=sent, headers=heads)
            assert got.status_code == 403, (path, heads)
    monkeypatch.setenv("OMNIGENT_WS_ALLOWED_ORIGINS", "https://omni.example")
    cross = {**OWNER, "Origin": "https://evil.example"}
    for path, sent in BOX_ROUTES:
        got = await client.post(BASE + path, json=sent, headers=cross)
        assert got.status_code == 403, path
    assert view()["state"] == "none"
    box = {**OWNER, "Authorization": "Bearer x"}
    sent = await client.post(BASE + "/report", json=json.loads(packet()), headers=box)
    assert sent.status_code == 200, sent.text
    for path in READS:
        assert (await client.get(BASE + path, headers=OWNER)).status_code == 200, path
    asked = await client.post(BASE + CLICK_ROUTES[0][0], json={"rev": 0}, headers=OWNER)
    assert asked.status_code == 200 and asked.json()["state"] == "asked", asked.text
    again = await client.post(BASE + CLICK_ROUTES[0][0], json={"rev": 0}, headers=OWNER)
    assert again.status_code == 409 and again.json()["state"]["state"] == "asked"
    took = await client.post(BASE + "/streams/take", json={}, headers=box)
    assert took.json()["host"] == "both", took.text


async def test_the_card_off_refuses_every_new_route(
    client: httpx.AsyncClient, ae_admins: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    for path, sent in CLICK_ROUTES + BOX_ROUTES:
        got = await client.post(BASE + path, json=sent, headers=OWNER)
        assert got.status_code == 404, path
    for path in READS:
        got = await client.get(BASE + path, headers=OWNER)
        assert got.json() == {"off": True, "card": "videos"}, path


@pytest.mark.usefixtures("gist")
async def test_the_streams_site_shows_nothing_of_this(
    web: httpx.AsyncClient,  # noqa: F811
) -> None:
    mark = "MARKER-only-the-private-card"
    end(reach("drafting"), draft=draft(title=mark, description=mark))
    stream_details.put_report(packet(text=mark, channels={"ae": {"ideas": [mark]}}), NOW)
    assert mark in json.dumps(view()) and mark in json.dumps(stream_details.report())
    values = {
        "key": "ae-2027-01-07",
        "video": VID,
        "slug": VID,
        "cid": "1",
        "name": "a.png",
        "rest": "a.png",
    }
    signed_in = cookie(session_for())
    paths = [
        re.sub(r"\{(\w+)(:\w+)?\}", lambda m: values[m[1]], route.path)
        for route in streams_site.router.routes
        if "GET" in route.methods and "/auth/" not in route.path
    ]
    ok = set()
    for path in paths:
        got = await web.get(streams_site.PREFIX + path, headers=signed_in)
        assert mark not in got.text, path
        if got.status_code == 200:
            ok.add(path)
    assert {"/api/schedule", "/api/slot/ae-2027-01-07"} <= ok, ok


def test_a_post_with_a_new_route_name_is_left_out_not_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(videos.FILE_ENV, str(tmp_path / "videos.json"))
    videos.reset_store()
    rows = [row("streams"), row("report"), row("a-post")]
    body = {"version": 1, "read_at": "2026-12-31T17:00:00Z", "videos": rows}
    videos.put_packet(json.dumps(body).encode(), NOW)
    assert list(videos.store().read()["rows"]) == ["a-post"]


async def test_the_relay_takes_finishes_and_reports_with_its_exit_codes() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        sent.append((request.url.path, json.loads(request.content)))
        if sent[-1][1].get("ok") is False:
            return httpx.Response(409, json={"error": {"message": "stale"}})
        return httpx.Response(200, json={"ok": True})

    sent: list[tuple[str, Any]] = []
    server, out = httpx.MockTransport(handle), io.StringIO()
    relay = stream_details_relay
    ids = ("s_" + "a" * 16, "r_" + "b" * 16)
    kw: dict[str, Any] = {"transport": server, "out": out}
    assert await relay.run_take(SETTINGS, **kw) == 0
    assert await relay.run_report(packet(), SETTINGS, **kw) == 0
    assert await relay.run_finish(*ids, SETTINGS, result=json.dumps(draft()).encode(), **kw) == 0
    assert await relay.run_finish(*ids, SETTINGS, result=b'{"blog": true}', **kw) == 0
    assert await relay.run_finish(*ids, SETTINGS, error="boom", transport=server) == 3
    assert await relay.run_finish(*ids, SETTINGS, result=b"[", transport=server) == 2
    assert await relay.run_finish("x", "y", SETTINGS, transport=server) == 2
    assert [p for p, _ in sent] == [
        f"{BASE}/streams/take",
        f"{BASE}/report",
        *[f"{BASE}/streams/finish"] * 3,
    ]
    assert sent[2][1]["draft"]["sha256"] == SHA and sent[3][1]["done"] == {"blog": True}
