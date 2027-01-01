"""The video drafts, server side (2026-12-31). Every name, id and hash is made up.

The store, the join into the checks, the routes and the box relay. No test reaches the network.
"""

from __future__ import annotations

import io
import json
import os
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_video_checks import AE, checks, listed, one, press, put, vid
from test_videos import NOW, OTHER, OWNER, SETTINGS
from test_videos import refused as refusal

from ae_omni_policies import video_checks, video_drafts, video_drafts_relay, videos

MADE = "2026-12-31T17:00:00Z"
ONE, TWO = "1" * 64, "2" * 64
COMMENT = "Start small\nMeasure twice\nShip it\n\nArticle: https://analyticendeavors.com/a.html"
ROWS = [
    {"start": 0, "title": "Intro"},
    {"start": 30, "title": "Model"},
    {"start": 90, "title": "Wrap up"},
]


def refused(status: int, call: Any) -> videos.VideosError:
    why = refusal(call)
    assert why.status == status, why.message
    return why


@pytest.fixture(autouse=True)
def stores(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AE_PRIVATE_CARDS", videos.CARD_ID)
    for env, name in (
        (videos.FILE_ENV, "ae-videos.json"),
        (video_checks.FILE_ENV, "ae-video-checks.json"),
        (video_drafts.FILE_ENV, "ae-video-drafts.json"),
    ):
        monkeypatch.setenv(env, str(tmp_path / name))
    videos.reset_store()
    video_checks.reset_store()
    video_drafts.reset_store()


def open_video(video: str = AE, public_at: str = "2026-12-20T15:00:00Z", **states: str) -> dict:
    states = {"chapters": "open", "captions": "open", "comment": "open"} | states
    return vid(video, public_at=public_at, checks=checks(**states))


def parts(sha: str = ONE, made_at: str = MADE) -> dict[str, Any]:
    base = {"sha256": sha, "made_at": made_at}
    return {
        "chapters": base | {"rows": ROWS, "duration_s": 600},
        "captions": base
        | {
            "words": [{"before": "dax", "after": "DAX", "n": 3}],
            "lines": 3,
            "total": 90,
            "more": 0,
        },
        "comment": base | {"text": COMMENT},
    }


def send(
    drafts: dict[str, Any] | None = None, video: str = AE, read_at: str = MADE
) -> dict[str, Any]:
    item = {"video": video, "channel": "ae", **(parts() if drafts is None else drafts)}
    body = {"version": 1, "read_at": read_at, "videos": [item]}
    return video_drafts.put_packet(json.dumps(body, ensure_ascii=False).encode(), NOW)


def draft(part: str, video: str = AE) -> dict[str, Any]:
    return one(video)["drafts"][part]


CONTENT = {"chapters": ROWS, "comment": COMMENT, "captions": None}


def click(part: str, answer: str = "publish", video: str = AE, **over: Any) -> dict[str, Any]:
    held = draft(part, video)
    body = {
        "rev": held["rev"],
        "answer": answer,
        "sha256": held["draft"]["sha256"],
        "content": CONTENT[part] if answer == "publish" else None,
    } | over
    return video_drafts.answer(video, part, video_drafts.AnswerIn(**body), NOW)["video"]


def undo(part: str, rev: int | None = None) -> dict[str, Any]:
    body = video_drafts.UndoIn(rev=draft(part)["rev"] if rev is None else rev)
    return video_drafts.undo(AE, part, body, NOW)["video"]


def end(job: dict[str, Any], ok: bool = True, at: Any = NOW, **over: Any) -> dict[str, Any]:
    body = {"id": job["id"], "run": job["run"], "ok": ok} | over
    return video_drafts.finish(video_drafts.FinishIn(**body), at)


@pytest.fixture
def ready_video() -> None:
    put(open_video())
    send()


@pytest.mark.usefixtures("ready_video")
def test_an_answer_to_an_old_rev_or_draft_is_refused_with_the_open_video() -> None:
    for over in ({"rev": 0}, {"sha256": TWO}):
        why = refused(409, lambda o=over: click("comment", **o))
        assert why.state["video"] == AE and why.state["drafts"]["comment"]["rev"] == 1
    assert draft("comment")["answer"] is None


@pytest.mark.usefixtures("ready_video")
def test_a_second_press_is_refused_while_queued_sent_or_done() -> None:
    queued = click("comment")
    assert queued["drafts"]["comment"]["answer"]["state"] == "queued"
    refused(409, lambda: click("comment"))
    job = video_drafts.take(NOW)
    assert (job["part"], job["content"], job["sha256"]) == ("comment", COMMENT, ONE)
    refused(409, lambda: click("comment", "skip"))
    end(job)
    refused(409, lambda: click("comment"))


@pytest.mark.usefixtures("ready_video")
def test_a_sent_answer_that_hears_nothing_fails_and_is_never_handed_out_again() -> None:
    click("comment")
    job = video_drafts.take(NOW)
    assert video_drafts.take(NOW + timedelta(hours=1)) == {}
    assert draft("comment")["answer"]["state"] == "sent"
    assert video_drafts.take(NOW + timedelta(hours=3)) == {}
    answer = draft("comment")["answer"]
    assert (answer["state"], answer["note"]) == ("failed", video_drafts.NO_WORD)
    assert "run" not in answer
    assert video_drafts.take(NOW + timedelta(days=2)) == {}
    # the late end of that job still counts
    assert end(job, at=NOW + timedelta(hours=4)) == {"ok": True}
    assert draft("comment")["answer"]["state"] == "done"
    refused(409, lambda: end(job))


@pytest.mark.usefixtures("ready_video")
def test_a_stale_run_is_refused_and_a_failed_part_can_be_answered_again() -> None:
    click("captions")
    job = video_drafts.take(NOW)
    refused(409, lambda: end({**job, "run": "r_" + "0" * 16}))
    end(job, ok=False, note="no luck")
    assert draft("captions")["answer"]["note"] == "no luck"
    assert one()["drafts"]["captions"]["draft"]["total"] == 90
    assert click("captions")["drafts"]["captions"]["answer"]["state"] == "queued"


@pytest.mark.usefixtures("ready_video")
def test_a_new_draft_waits_behind_a_queued_answer_and_clears_a_failed_one() -> None:
    click("comment")
    send(parts(TWO))
    assert draft("comment")["draft"]["sha256"] == ONE
    assert draft("chapters")["draft"]["sha256"] == TWO
    end(video_drafts.take(NOW), ok=False)
    send(parts(TWO))
    assert draft("comment")["draft"]["sha256"] == TWO
    assert draft("comment")["answer"] is None


@pytest.mark.usefixtures("ready_video")
def test_a_part_or_video_left_out_keeps_its_draft_for_200_days() -> None:
    send({})
    assert draft("comment")["draft"]["text"] == COMMENT
    refused(409, lambda: send(read_at="2026-12-31T16:00:00Z"))
    video_drafts.store().mutate(lambda state: None, now=NOW + timedelta(days=199))
    assert draft("comment")["draft"] is not None
    video_drafts.store().mutate(lambda state: None, now=NOW + timedelta(days=201))
    assert draft("comment") == {"rev": 0, "draft": None, "answer": None}


def test_a_comment_needs_a_public_video() -> None:
    put(open_video(public_at="2027-01-05T15:00:00Z", comment="later"))
    send()
    assert refused(400, lambda: click("comment")).message == video_drafts.NOT_PUBLIC
    assert one()["drafts"]["comment"]["answer"] is None
    assert listed()["coming"][0]["drafts"] == 2  # not the comment


@pytest.mark.usefixtures("ready_video")
def test_a_queued_answer_is_rechecked_before_it_is_handed_out() -> None:
    click("comment")
    put(open_video(public_at="2027-01-05T15:00:00Z"))
    assert video_drafts.take(NOW) == {}
    assert draft("comment")["answer"]["note"] == video_drafts.NOT_PUBLIC


@pytest.mark.usefixtures("ready_video")
def test_a_queued_answer_for_a_video_that_left_fails() -> None:
    click("chapters")
    put()
    assert video_drafts.take(NOW) == {}
    stored = video_drafts.snapshot()[AE]["parts"]["chapters"]["answer"]
    assert stored["note"] == video_drafts.NOT_LISTED
    refused(404, lambda: undo("chapters", 1))


@pytest.mark.usefixtures("ready_video")
def test_a_skip_counts_in_nothing_and_can_be_taken_back() -> None:
    before = one()
    assert (before["open"], listed()["recent"][0]["drafts"]) == (6, 3)
    refused(409, lambda: undo("comment"))  # nothing skipped yet
    after = click("comment", "skip")
    assert (after["squares"]["comment"], after["open"]) == ("none", 4)  # nor the pin
    assert listed()["recent"][0]["drafts"] == 2
    assert video_drafts.take(NOW) == {}
    refused(409, lambda: undo("comment", 1))
    back = undo("comment")
    assert (back["squares"]["comment"], back["open"]) == ("open", 6)


@pytest.mark.usefixtures("ready_video")
def test_a_done_part_reads_ok_until_a_packet_read_after_it_says_open() -> None:
    refused(409, lambda: press(tick="pinned"))
    click("comment")
    end(video_drafts.take(NOW))
    done = one()
    assert (done["squares"]["comment"], done["checks"]["comment"]["state"]) == ("ok", "ok")
    assert (done["open"], listed()["recent"][0]["squares"]["comment"]) == (5, "ok")
    assert press(tick="pinned")["video"]["ticks"]["pinned"]
    put(open_video())  # read before the job ended
    assert one()["squares"]["comment"] == "ok"
    video_checks.put_packet(
        json.dumps(
            {
                "version": 1,
                "read_at": "2026-12-31T23:00:00Z",
                "channels": {
                    "ae": {"read_at": "2026-12-31T23:00:00Z", "complete": True, "held": 0}
                },
                "videos": [open_video()],
                "jobs": [],
            }
        ).encode(),
        NOW + timedelta(hours=6),
    )
    assert one()["squares"]["comment"] == "open"
    refused(409, lambda: click("comment"))  # the same draft stays answered
    send(parts(TWO))
    assert draft("comment")["answer"] is None
    assert click("comment")["drafts"]["comment"]["answer"]["state"] == "queued"


@pytest.mark.parametrize(
    ("rows", "says"),
    [
        (ROWS[:2], "at least 3"),
        ([{"start": i * 20, "title": "a"} for i in range(31)], "at most 30"),
        ([{"start": 5, "title": "a"}, *ROWS[1:]], "Row 1"),
        ([ROWS[0], ROWS[2], ROWS[1]], "Row 3"),
        ([ROWS[0], {"start": 9, "title": "a"}, ROWS[2]], "Row 2"),
        ([*ROWS[:2], {"start": 591, "title": "a"}], "Row 3"),
        ([ROWS[0], {"start": True, "title": "a"}, ROWS[2]], "Row 2"),
        ([ROWS[0], {"start": 30, "title": " "}, ROWS[2]], "Row 2"),
        ([ROWS[0], {"start": 30, "title": "a" * 101}, ROWS[2]], "Row 2"),
        ([ROWS[0], {"start": 30, "title": "a\nb"}, ROWS[2]], "Row 2"),
        *[([ROWS[0], {"start": 30, "title": f"a {c}"}, ROWS[2]], "Row 2") for c in "<>@#"],
    ],
)
@pytest.mark.usefixtures("ready_video")
def test_wrong_chapters_are_refused_with_their_row(rows: list[Any], says: str) -> None:
    assert says in refused(400, lambda: click("chapters", content=rows)).message
    assert draft("chapters")["answer"] is None


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("", "empty"),
        (COMMENT.replace("Ship it\n", ""), "exactly 3"),
        (COMMENT.replace("Ship it", "See evil.com"), "Row 3"),
        (COMMENT.replace("Ship it", "#win"), "Row 3"),
        (COMMENT.replace("Ship it", "a" * 201), "Row 3"),
        (COMMENT.replace("analyticendeavors.com", "example.org"), "Row 5"),
        (COMMENT.split("\n\n")[0], "Article"),
        (COMMENT + "\nOne more", "Row 6"),
    ],
)
@pytest.mark.usefixtures("ready_video")
def test_a_comment_the_box_would_refuse_is_refused(text: str, says: str) -> None:
    assert says in refused(400, lambda: click("comment", content=text)).message


@pytest.mark.usefixtures("ready_video")
def test_captions_and_a_skip_take_no_text() -> None:
    refused(400, lambda: click("captions", content="x"))
    refused(400, lambda: click("comment", "skip", content=COMMENT))


def test_a_full_captions_draft_still_fits_the_bridge() -> None:
    put(open_video())
    long = parts()["captions"] | {
        "words": [{"before": "é" * 80, "after": "è" * 80, "n": 1}] * 100,
    }
    send(parts() | {"captions": long})
    shown = one()
    assert videos._size({"video": shown}) < videos.LIST_CHARS
    kept = shown["drafts"]["captions"]["draft"]
    assert len(kept["words"]) + kept["more"] == 100


BASE = "/v1/ae/videos"
ROUTES = (
    ("/drafts/packet", {"version": 1, "read_at": MADE, "videos": []}),
    ("/drafts/take", {}),
    ("/drafts/finish", {"id": "d_" + "a" * 16, "run": "r_" + "b" * 16, "ok": True}),
    (f"/checks/{AE}/drafts/comment", {"rev": 1, "answer": "skip", "sha256": ONE}),
    (f"/checks/{AE}/drafts/comment/undo", {"rev": 2}),
)


@pytest.mark.usefixtures("ready_video")
async def test_who_may_call_the_new_routes(client: httpx.AsyncClient, ae_admins: set[str]) -> None:
    for path, sent in ROUTES:
        got = await client.post(BASE + path, json=sent, headers=OTHER)
        assert got.status_code == 403, (path, got.text)
    for heads in (
        {**OWNER, "Authorization": "Bearer x"},
        {"X-Forwarded-Email": "owner@example.com"},
        {**OWNER, "Sec-Fetch-Site": "cross-site"},
    ):
        for path, sent in ROUTES[-2:]:
            got = await client.post(BASE + path, json=sent, headers=heads)
            assert got.status_code == 403, (path, heads)
    assert draft("comment")["answer"] is None
    box = {**OWNER, "Authorization": "Bearer x"}
    took = await client.post(f"{BASE}/drafts/take", json={}, headers=box)
    assert took.status_code == 200 and took.json() == {}
    for path, sent in ROUTES[-2:]:
        got = await client.post(BASE + path, json=sent, headers=OWNER)
        assert got.status_code == 200 and got.json()["video"]["video"] == AE, got.text
    stale = await client.post(BASE + ROUTES[-1][0], json={"rev": 2}, headers=OWNER)
    assert stale.status_code == 409 and stale.json()["state"]["video"] == AE


async def test_the_card_off_refuses_every_new_route(
    client: httpx.AsyncClient, ae_admins: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    for path, sent in ROUTES:
        got = await client.post(BASE + path, json=sent, headers=OWNER)
        assert got.status_code == 404, path


async def test_the_relay_puts_takes_and_finishes_with_its_exit_codes() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path.endswith("/finish") and not json.loads(request.content)["ok"]:
            return httpx.Response(409, json={"error": {"message": "stale"}})
        return httpx.Response(200, json={"ok": True})

    seen: list[str] = []
    server, out = httpx.MockTransport(handle), io.StringIO()
    relay = video_drafts_relay
    ids = ("d_" + "a" * 16, "r_" + "b" * 16)
    assert await relay.run_put(b"{}", SETTINGS, transport=server, out=out) == 0
    assert await relay.run_take(SETTINGS, transport=server, out=out) == 0
    assert await relay.run_finish(*ids, SETTINGS, transport=server, out=out) == 0
    assert await relay.run_finish(*ids, SETTINGS, error="boom", transport=server) == 3
    assert await relay.run_finish("x", "y", SETTINGS, transport=server) == 2
    assert seen == [f"{BASE}/drafts/{p}" for p in ("packet", "take", "finish", "finish")]


def test_a_livestream_is_not_published_from_here() -> None:
    put(open_video() | {"kind": "live"})
    send()
    assert "livestream" in refused(400, lambda: click("comment")).message


@pytest.mark.usefixtures("ready_video")
def test_a_docs_line_may_link_documentation_only() -> None:
    docs = COMMENT + "\nDocs: https://learn.microsoft.com/en-us/"
    refused(400, lambda: click("comment", content=docs + "answers/1"))
    queued = click("comment", content=docs + "power-bi/")
    assert queued["drafts"]["comment"]["answer"]["content"].endswith("power-bi/")


def checks_read_later(row: dict[str, Any], read_at: str = "2026-12-31T23:00:00Z") -> None:
    channels = {"ae": {"read_at": read_at, "complete": True, "held": 0}}
    body = {"version": 1, "read_at": read_at, "channels": channels, "videos": [row], "jobs": []}
    video_checks.put_packet(json.dumps(body).encode(), NOW + timedelta(hours=6))


@pytest.mark.parametrize("how", ["done", "failed", "silence"])
@pytest.mark.usefixtures("ready_video")
def test_a_draft_sent_once_behind_an_answer_becomes_the_draft_when_it_ends(how: str) -> None:
    click("comment")
    job = video_drafts.take(NOW)
    send({"comment": parts("3" * 64)["comment"]})
    send({"comment": parts(TWO)["comment"]})  # the newest one only is kept
    assert draft("comment")["draft"]["sha256"] == ONE
    if how == "silence":
        video_drafts.take(NOW + timedelta(hours=3))
    else:
        end(job, ok=how == "done")
    held = draft("comment")
    assert held["draft"]["sha256"] == TWO
    assert held["answer"] is None  # A's answer is never shown with B
    # why A failed is still said, above B
    assert bool(held.get("failed_note")) == (how != "done")
    if how == "silence":
        assert held["failed_note"] == video_drafts.NO_WORD
    assert one()["squares"]["comment"] == ("ok" if how == "done" else "open")
    if how == "silence":
        assert end(job, at=NOW + timedelta(hours=4)) == {"ok": True}
        assert one()["squares"]["comment"] == "ok"


@pytest.mark.usefixtures("ready_video")
def test_a_draft_after_a_done_answer_comes_without_that_answer() -> None:
    click("comment")
    end(video_drafts.take(NOW))
    send(parts(TWO))
    held = draft("comment")
    assert (held["draft"]["sha256"], held["answer"]) == (TWO, None)
    assert one()["squares"]["comment"] == "ok"


@pytest.mark.parametrize("change", [{"channel": "hc"}, {"kind": "live"}])
@pytest.mark.usefixtures("ready_video")
def test_a_video_that_changed_channel_or_kind_is_not_published(change: dict[str, str]) -> None:
    click("chapters")
    row = open_video() | change
    channel = {"read_at": "2026-12-31T23:00:00Z", "complete": True, "held": 0}
    body = {
        "version": 1,
        "read_at": "2026-12-31T23:00:00Z",
        "channels": {row["channel"]: channel},
        "videos": [row],
        "jobs": [],
    }
    video_checks.put_packet(json.dumps(body).encode(), NOW + timedelta(hours=6))
    assert video_drafts.take(NOW) == {}
    assert draft("chapters")["answer"]["note"] == video_drafts.OTHER_VIDEO


@pytest.mark.parametrize("part", ["chapters", "captions", "comment"])
@pytest.mark.usefixtures("ready_video")
def test_a_part_the_checks_say_is_there_is_refused_at_the_click(part: str) -> None:
    put(open_video(**{part: "ok"}))
    why = refused(409, lambda: click(part))
    assert why.message == video_drafts.ALREADY[part] and why.state["video"] == AE


@pytest.mark.usefixtures("ready_video")
def test_a_queued_comment_is_not_posted_on_a_video_that_has_one() -> None:
    click("comment")
    put(open_video(comment="ok"))
    assert video_drafts.take(NOW) == {}
    assert draft("comment")["answer"]["note"] == "The video already has a first comment."


def state_file() -> Path:
    return Path(os.environ[video_drafts.FILE_ENV])


@pytest.mark.usefixtures("ready_video")
def test_a_state_file_with_holes_breaks_nothing() -> None:
    click("comment")
    end(video_drafts.take(NOW))
    state = json.loads(state_file().read_text())
    del state["rows"][AE]["parts"]["comment"]["answer"]["done_at"]
    state["rows"]["x" * 11] = {}
    state_file().write_text(json.dumps(state))
    assert listed()["recent"][0]["squares"]["comment"] == "ok"
    assert video_drafts.take(NOW) == {}
    assert "x" * 11 in json.loads(state_file().read_text())["rows"]


@pytest.mark.usefixtures("ready_video")
def test_a_state_file_of_an_unknown_version_is_left_alone() -> None:
    text = json.dumps({"version": 2, "rows": {AE: {"else": 1}}})
    state_file().write_text(text)
    assert listed()["recent"][0]["squares"]["comment"] == "open"
    with pytest.raises(OSError):
        video_drafts.take(NOW)
    with pytest.raises(OSError):
        send()
    assert state_file().read_text() == text


@pytest.mark.parametrize("char", ["\U0001f600", '"'])
def test_an_open_video_with_wide_or_escaped_drafts_always_fits_the_bridge(char: str) -> None:
    put(open_video())
    drafts = parts()
    drafts["chapters"] |= {"rows": [{"start": i * 20, "title": char * 200} for i in range(60)]}
    drafts["captions"] |= {"words": [{"before": char * 80, "after": char * 80, "n": 1}] * 100}
    drafts["comment"] |= {"text": char * 2000}
    send(drafts)
    shown = one()
    assert videos._size({"video": shown}) < videos.LIST_CHARS
    chapters = shown["drafts"]["chapters"]
    assert chapters["draft"] is None and chapters["left_out"] == video_checks.DRAFT_TOO_LONG


@pytest.mark.usefixtures("ready_video")
def test_comment_limits_count_utf16_units_as_the_box_does() -> None:
    wide = "\U0001f600" * 101  # 101 characters, 202 units
    why = refused(400, lambda: click("comment", content=COMMENT.replace("Ship it", wide)))
    assert "Row 3" in why.message
    long = COMMENT.replace("a.html", "\U0001f600" * 1000)
    assert len(long) < video_drafts.MAX_COMMENT
    why = refused(400, lambda: click("comment", content=long))
    assert "2000 characters" in why.message


@pytest.mark.usefixtures("ready_video")
def test_a_late_finish_does_not_hang_on_the_note_text() -> None:
    click("comment")
    job = video_drafts.take(NOW)
    end(job, ok=False, note=video_drafts.NO_WORD)
    refused(409, lambda: end(job))


def test_answers_in_the_same_second_are_taken_in_the_order_given() -> None:
    first, second = "z" * 11, "a" * 11
    put(open_video(first), open_video(second))
    send(video=first)
    send(video=second)
    click("comment", video=first)
    click("comment", video=second)
    assert [video_drafts.take(NOW)["video"] for _ in range(2)] == [first, second]


@pytest.mark.usefixtures("ready_video")
def test_a_skipped_comment_leaves_nothing_to_pin_until_a_packet_finds_one() -> None:
    press(tick="endscreen")
    press(tick="thumbnail")
    assert one()["squares"]["studio"] == "open"
    after = click("comment", "skip")
    assert (after["squares"]["studio"], after["open"]) == ("ok", 2)
    assert "skipped" in refused(409, lambda: press(tick="pinned")).message
    checks_read_later(open_video(comment="ok"))  # he wrote his own
    found = one()
    assert (found["squares"]["comment"], found["squares"]["studio"]) == ("ok", "open")
    assert press(tick="pinned")["video"]["squares"]["studio"] == "ok"
