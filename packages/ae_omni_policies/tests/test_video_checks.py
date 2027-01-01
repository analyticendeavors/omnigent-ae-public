"""The video checks, server side (2026-12-31). Every name, id and hash is made up.

The store, the Admin Center routes and the box relay. No test reaches the network.
"""

from __future__ import annotations

import io
import json
import logging
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_videos import NOW, OTHER, OWNER, RUN_URL, SETTINGS, WEBP, pic, ready, refused, sha
from test_videos import row as post_row
from test_videos import say as answer_post

from ae_omni_policies import video_checks, video_checks_relay, videos

AE = "aaaaaaaaaaa"
HC = "hhhhhhhhhhh"
READ = "2026-12-31T17:55:00Z"
SOON = "2027-01-05T15:00:00Z"
OUT = "2026-12-20T15:00:00Z"
OLD = "2026-10-01T15:00:00Z"


@pytest.fixture(autouse=True)
def checks_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("AE_PRIVATE_CARDS", videos.CARD_ID)
    for env, name in (
        (videos.FILE_ENV, "ae-videos.json"),
        (videos.DIR_ENV, "post-pics"),
        (video_checks.FILE_ENV, "ae-video-checks.json"),
        (video_checks.DIR_ENV, "thumbs"),
    ):
        monkeypatch.setenv(env, str(tmp_path / name))
    monkeypatch.setenv(videos.CREDITS_ENV, "Ada Host, Bo Guest")
    videos.reset_store()
    video_checks.reset_store()
    return tmp_path


def checks(**states: str) -> dict[str, Any]:
    return {c: {"state": states.get(c, "ok"), "note": "", "n": None} for c in video_checks.CHECKS}


def vid(video: str = AE, channel: str = "ae", public_at: str = OUT, **over: Any) -> dict[str, Any]:
    base = {
        "video": video,
        "channel": channel,
        "kind": "long",
        "title": "A Made Up Video",
        "public_at": public_at,
        "thumb": None,
        "checks": checks(),
    }
    return base | over


def job(state: str = "ok", **over: Any) -> dict[str, Any]:
    base = {
        "id": f"job-{state}",
        "label": "A job",
        "effect": "Nothing waits.",
        "state": state,
        "last_ok": READ,
        "url": "https://github.com/someone/something/actions/runs/1",
    }
    return base | over


def channel(**over: Any) -> dict[str, Any]:
    return {"read_at": READ, "held": 2, "complete": True, "note": ""} | over


def raw(
    *rows: dict[str, Any],
    channels: tuple[str, ...] = ("ae", "hc"),
    read_at: str = READ,
    jobs: list[dict[str, Any]] | None = None,
    **chan: Any,
) -> bytes:
    return json.dumps(
        {
            "version": 1,
            "read_at": read_at,
            "channels": {c: channel(**{"read_at": read_at} | chan) for c in channels},
            "videos": list(rows),
            "jobs": jobs or [],
        },
        ensure_ascii=False,
    ).encode()


def put(*rows: dict[str, Any], **over: Any) -> dict[str, Any]:
    return video_checks.put_packet(raw(*rows, **over), NOW)


def one(video: str = AE) -> dict[str, Any]:
    return video_checks.detail(video, NOW)["video"]


def press(video: str = AE, tick: str = "endscreen", on: bool = True) -> dict[str, Any]:
    return video_checks.tick(video, video_checks.TickIn(tick=tick, on=on), NOW)


def ids(rows: list[dict[str, Any]]) -> list[str]:
    return [r["video"] for r in rows]


def listed() -> dict[str, Any]:
    return video_checks.list_checks(NOW)


def upload(content: bytes = WEBP, video: str = AE) -> dict[str, Any]:
    body = picture_body(content, video)
    return video_checks.put_picture(video_checks.PictureIn(**body))


def picture_body(content: bytes = WEBP, video: str = AE) -> dict[str, Any]:
    import base64

    data = base64.b64encode(content).decode()
    return {"video": video, "sha256": sha(content), "part": 0, "parts": 1, "data": data}


def finish(job_: dict[str, Any], **over: Any) -> dict[str, Any]:
    body = {"id": job_["id"], "run": job_["run"], "ok": True} | over
    return video_checks.finish(video_checks.FinishIn(**body), NOW)


# ── the packet ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("over", [{}, {"complete": False}], ids=["left-out", "read-in-part"])
def test_a_channel_not_read_in_full_keeps_its_videos(over: dict[str, Any]) -> None:
    put(vid(), vid(HC, "hc"))
    later = "2026-12-31T17:58:00Z"
    if over:
        put(vid(), read_at=later, **over)
        assert one(HC)["kept_from"] == READ and one(AE)["kept_from"] is None
    else:
        put(vid(), channels=("ae",), read_at=later)
        assert one(HC)["kept_from"] == READ and one(AE)["kept_from"] is None
        assert listed()["kept_from"] == {"hc": READ} and listed()["held"]["hc"] == 2
    assert sorted(ids(listed()["recent"])) == [AE, HC]


def test_a_complete_read_drops_what_it_no_longer_names_with_its_thumbnail(
    checks_dir: Path,
) -> None:
    assert put(vid(thumb=pic()))["need"] == [{"video": AE, "sha256": sha(WEBP)}]
    assert upload() == {"ok": True, "done": True}
    assert put(vid(thumb=pic()))["need"] == []
    assert video_checks.picture_part(AE, 0)["sha256"] == sha(WEBP)
    put()
    assert not (checks_dir / "thumbs" / AE).exists()
    assert refused(lambda: one()).status == 404


@pytest.mark.parametrize(
    "bad",
    [
        {"video": "short"},
        {"video": "../../aaaaa"},
        {"title": "x" * 201},
        {"public_at": "2026-13-01T00:00:00Z"},
        {"checks": {"lead": {"state": "ok"}}},
        {"kind": "short"},
    ],
)
def test_a_broken_video_is_refused_and_nothing_is_stored(bad: dict[str, Any]) -> None:
    assert refused(lambda: put(vid(**bad))).status == 400
    assert listed()["read_at"] is None


def test_the_packet_limits_and_its_age() -> None:
    assert refused(lambda: put(vid(), vid())).status == 400
    assert refused(lambda: put(vid(HC, "hc"), channels=("ae",))).status == 400
    many = [vid(f"v{n:010d}") for n in range(161)]
    assert refused(lambda: put(*many)).status == 400
    assert refused(lambda: video_checks.put_packet(b" " * 262_145, NOW)).status == 400
    assert refused(lambda: put(read_at="2026-12-31T18:06:00Z")).status == 400
    assert refused(lambda: put(jobs=[job(url="https://example.com/x")])).status == 400
    put(vid())
    assert refused(lambda: put(read_at="2026-12-31T17:00:00Z")).status == 409
    assert listed()["recent"]


def test_a_thumbnail_is_capped_and_must_be_the_named_webp() -> None:
    big = WEBP[:12] + b"0" * (120 * 1024)
    put(vid(thumb=pic(big)))
    assert refused(lambda: upload(big)).status == 400
    assert refused(lambda: upload(WEBP)).status == 409
    put(vid(thumb=pic(b"plain")), read_at="2026-12-31T17:56:00Z")
    assert refused(lambda: upload(b"plain")).status == 400


# ── ticks ────────────────────────────────────────────────────────────────────


def test_ticks_outlive_packets_and_make_the_studio_square() -> None:
    put(vid(checks=checks(comment="open")))
    why = refused(lambda: press(tick="pinned"))
    assert why.status == 409 and why.state["video"] == AE and why.state["ticks"]["pinned"] is None
    put(vid(), read_at="2026-12-31T17:56:00Z")
    assert one()["open"] == 3
    for name in video_checks.TICKS:
        done = press(tick=name)["video"]
    assert done["squares"]["studio"] == "ok" and done["open"] == 0
    put(vid(), read_at="2026-12-31T17:57:00Z")
    assert one()["ticks"]["pinned"] == {"at": "2026-12-31T18:00:00Z"}
    assert press(on=False)["video"]["squares"]["studio"] == "open"


def test_a_video_not_out_yet_waits_for_its_studio_steps() -> None:
    put(vid(public_at=SOON, checks=checks(comment="later")))
    assert one()["squares"]["studio"] == "later" and one()["open"] == 0


def test_ticks_of_a_video_that_left_go_after_200_days() -> None:
    put(vid())
    press()
    put()
    put(vid(), read_at="2026-12-31T17:56:00Z")
    assert one()["ticks"]["endscreen"]
    put(read_at="2026-12-31T17:57:00Z")
    video_checks.store().mutate(lambda _s: None, now=NOW + timedelta(days=199))
    assert AE in video_checks.store().read()["mine"]
    video_checks.store().mutate(lambda _s: None, now=NOW + timedelta(days=201))
    assert video_checks.store().read()["mine"] == {}


def test_ticks_and_packets_arriving_together_keep_both() -> None:
    put(vid())
    errors: list[BaseException] = []

    def ticker() -> None:
        try:
            for name in video_checks.TICKS:
                press(tick=name)
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    def packets() -> None:
        for _ in range(20):
            put(vid(title="Newest"))

    threads = [threading.Thread(target=ticker), threading.Thread(target=packets)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert one()["title"] == "Newest" and all(one()["ticks"].values())


@pytest.mark.parametrize("name", video_checks.CHECKS)
def test_a_row_with_a_check_that_could_not_be_read_says_so(name: str) -> None:
    put(vid(checks=checks(**{name: "unknown"})), vid(HC, "hc"))
    got = {r["video"]: r for r in listed()["recent"]}
    assert got[AE]["unknown"] is True and "unknown" not in got[HC]
    assert got[AE]["open"] == got[HC]["open"] == 3  # the Studio ticks only
    assert one()["unknown"] is True and "unknown" not in one(HC)


# ── the blog square and the HC button ────────────────────────────────────────


def test_the_blog_square_follows_the_videos_store_live() -> None:
    put(vid(), vid(HC, "hc"))
    assert one()["squares"]["blog"] == "unknown" and one(HC)["squares"]["blog"] == "none"
    post = {"version": 1, "read_at": READ, "videos": [post_row(video=AE)]}
    videos.put_packet(json.dumps(post).encode(), NOW)
    # no page picture yet, so nothing waits for a person
    assert one()["squares"]["blog"] == "later" and not one()["blog_waits"]
    ready(post_row(video=AE))
    got = one()
    assert got["squares"]["blog"] == "open" and got["blog_waits"]
    assert got["blog_slug"] == "post-one"
    assert got["open"] == 4
    answer_post()
    got = one()
    assert got["squares"]["blog"] == "ok" and not got["blog_waits"] and got["open"] == 3


def test_an_hc_video_is_put_on_the_blog_once_and_can_be_asked_again_after_failing() -> None:
    put(vid(), vid(HC, "hc"), vid("s" * 11, "hc", SOON))
    assert refused(lambda: video_checks.ask_blog(AE, NOW)).status == 409
    assert refused(lambda: video_checks.ask_blog("s" * 11, NOW)).status == 409
    assert refused(lambda: video_checks.ask_blog("z" * 11, NOW)).status == 404
    asked = video_checks.ask_blog(HC, NOW)["video"]["blog"]
    assert asked["state"] == "queued" and asked["id"].startswith("b_")
    again = refused(lambda: video_checks.ask_blog(HC, NOW))
    assert again.status == 409 and again.state["blog"] == asked
    job_ = video_checks.take(NOW)
    assert job_["video"] == HC and video_checks.take(NOW) == {}
    finish(job_, progress=True, run_url=RUN_URL, note="working")
    assert one(HC)["blog"]["state"] == "sent" and "run" not in one(HC)["blog"]
    finish(job_, ok=False, note="no transcript")
    assert one(HC)["blog"]["state"] == "failed"
    assert refused(lambda: finish(job_)).status == 409
    video_checks.ask_blog(HC, NOW)
    finish(video_checks.take(NOW))
    assert one(HC)["blog"]["state"] == "done"
    assert refused(lambda: video_checks.ask_blog(HC, NOW)).status == 409


def test_a_video_with_a_post_is_not_asked_and_a_queued_one_ends_done() -> None:
    post = json.dumps(
        {"version": 1, "read_at": READ, "videos": [post_row(video=HC, channel="hc")]}
    ).encode()
    put(vid(HC, "hc"))
    video_checks.ask_blog(HC, NOW)
    videos.put_packet(post, NOW)
    assert video_checks.take(NOW) == {} and one(HC)["blog"]["state"] == "done"
    put(vid("k" * 11, "hc"), vid(HC, "hc"), read_at="2026-12-31T17:56:00Z")
    assert refused(lambda: video_checks.ask_blog(HC, NOW)).status == 409


def test_a_sent_request_gets_one_more_take_then_fails() -> None:
    put(vid(HC, "hc"))
    video_checks.ask_blog(HC, NOW)
    first = video_checks.take(NOW)
    second = video_checks.take(NOW + timedelta(hours=3))
    assert second["id"] == first["id"] and second["run"] != first["run"]
    assert (first["takes"], second["takes"]) == (1, 2)
    assert first["at"] == second["at"] == "2026-12-31T18:00:00Z"
    assert video_checks.take(NOW + timedelta(hours=6)) == {}
    assert one(HC)["blog"]["note"] == video_checks.NO_WORD
    # the end of a job given up for lost still counts
    assert refused(lambda: finish(second, progress=True)).status == 409
    finish(second)
    assert one(HC)["blog"]["state"] == "done"


def test_a_queued_request_for_a_video_that_left_fails() -> None:
    put(vid(HC, "hc"))
    video_checks.ask_blog(HC, NOW)
    put()
    assert video_checks.take(NOW) == {}
    put(vid(HC, "hc"), read_at="2026-12-31T17:56:00Z")
    assert one(HC)["blog"]["note"] == video_checks.NOT_LISTED


def test_a_post_slug_cannot_be_the_checks_page() -> None:
    body = {"version": 1, "read_at": READ, "videos": [post_row("checks")]}
    assert refused(lambda: videos.put_packet(json.dumps(body).encode(), NOW)).status == 400


@pytest.mark.parametrize(
    ("later_row", "note"),
    [
        (None, video_checks.NOT_LISTED),
        (vid(HC, "ae"), video_checks.NOT_LISTED),
        (vid(HC, "hc", SOON), video_checks.NOT_PUBLIC),
    ],
    ids=["gone", "not-hc", "not-public"],
)
def test_a_lapsed_request_is_checked_again_before_it_is_handed_out(
    later_row: dict[str, Any] | None, note: str
) -> None:
    put(vid(HC, "hc"))
    video_checks.ask_blog(HC, NOW)
    assert video_checks.take(NOW)["video"] == HC
    put(*([later_row] if later_row else []), read_at="2026-12-31T17:56:00Z")
    assert video_checks.take(NOW + timedelta(hours=3)) == {}
    blog = video_checks.store().read()["mine"][HC]["blog"]
    assert (blog["state"], blog["note"]) == ("failed", note)


def test_the_rows_own_word_on_the_post_fills_in_for_the_videos_store() -> None:
    put(vid(post="live-one"), vid(HC, "hc", post=""))
    assert one()["squares"]["blog"] == "ok" and one()["blog_slug"] == "live-one"
    assert one(HC)["squares"]["blog"] == "none" and one(HC)["blog_slug"] is None
    put(vid(post=""), read_at="2026-12-31T17:56:00Z")
    assert one()["squares"]["blog"] == "none"
    ready(post_row(video=AE))  # the store has the post: it wins
    assert one()["squares"]["blog"] == "open" and one()["blog_slug"] == "post-one"
    assert refused(lambda: put(vid(post="Not A Slug"))).status == 400


def test_a_video_whose_row_names_a_post_is_not_asked_or_handed_out() -> None:
    put(vid(HC, "hc"))
    video_checks.ask_blog(HC, NOW)
    put(vid(HC, "hc", post="live-one"), read_at="2026-12-31T17:56:00Z")
    assert video_checks.take(NOW) == {} and one(HC)["blog"]["state"] == "done"
    put(vid("k" * 11, "hc", post="live-two"), read_at="2026-12-31T17:57:00Z")
    assert refused(lambda: video_checks.ask_blog("k" * 11, NOW)).status == 409


# ── age and dates ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("how", ["left-out", "read-in-part"])
def test_a_row_public_over_185_days_goes_even_without_a_full_read(how: str) -> None:
    edge, gone = "e" * 11, "g" * 11
    put(vid(edge, "hc", "2026-07-01T15:00:00Z"), vid(gone, "hc", "2026-06-28T15:00:00Z"))
    press(gone)
    over: dict[str, Any] = {"channels": ("ae",)} if how == "left-out" else {"complete": False}
    put(read_at="2026-12-31T17:56:00Z", **over)
    state = video_checks.store().read()
    assert list(state["rows"]) == [edge]
    assert state["mine"][gone]["ticks"]["endscreen"] and state["mine"][gone]["left"]


def test_a_channels_own_date_follows_the_clock_rule_and_never_goes_back() -> None:
    put(vid(), vid(HC, "hc"))
    ahead = raw(vid(), read_at=READ)
    body = json.loads(ahead)
    body["channels"]["hc"]["read_at"] = "2026-12-31T18:06:00Z"
    assert refused(lambda: video_checks.put_packet(json.dumps(body).encode(), NOW)).status == 400
    body = json.loads(raw(vid(title="Newer"), vid("n" * 11, "hc"), read_at=READ, held=7))
    body["channels"]["hc"]["read_at"] = "2026-12-31T17:00:00Z"
    video_checks.put_packet(json.dumps(body).encode(), NOW)
    assert one()["title"] == "Newer" and listed()["held"] == {"ae": 7, "hc": 2}
    assert sorted(video_checks.store().read()["rows"]) == [AE, HC]


def test_a_row_a_partial_read_missed_says_when_it_was_last_read() -> None:
    put(vid(), vid(HC, "hc"))
    put(vid(), read_at="2026-12-31T17:56:00Z", complete=False)
    assert one(HC)["kept_from"] == READ and one()["kept_from"] is None
    assert listed()["kept_from"] == {"hc": READ}
    put(vid(), channels=("ae",), read_at="2026-12-31T17:57:00Z")
    assert one(HC)["kept_from"] == READ


def test_a_thumbnail_is_not_served_once_the_row_names_another() -> None:
    put(vid(thumb=pic()))
    upload()
    put(vid(thumb=pic(WEBP + b"new")), read_at="2026-12-31T17:56:00Z")
    assert refused(lambda: video_checks.picture_part(AE, 0)).status == 404


def test_every_older_one_is_listed_but_only_open_checks_are_counted() -> None:
    put(vid(public_at=OLD), vid(HC, "hc", OLD, checks=checks(lead="open")))
    assert listed()["older"] == {"count": 2, "missing": 1, "by": {"ae": 0, "hc": 1}}
    assert ids(video_checks.list_older(1, now=NOW)["videos"]) == [HC, AE]


def test_the_lists_kept_from_comes_only_from_the_rows_it_shows() -> None:
    put(vid(), vid(HC, "hc", OLD))
    put(vid(), read_at="2026-12-31T17:56:00Z", complete=False)
    assert listed()["kept_from"] == {} and one(HC)["kept_from"] == READ


# ── the lists ────────────────────────────────────────────────────────────────


def test_the_list_groups_counts_and_orders() -> None:
    far, near = "f" * 11, "n" * 11
    newest, old, done = "w" * 11, "o" * 11, "d" * 11
    put(
        vid(near, public_at="2027-01-05T15:00:00Z", checks=checks(captions="open")),
        vid(far, public_at="2027-01-19T15:00:00Z", checks=checks(captions="unknown")),
        vid(AE, public_at="2026-12-10T15:00:00Z"),
        vid(newest, "hc", "2026-12-30T15:00:00Z"),
        vid(old, "hc", OLD, checks=checks(lead="open")),
        vid(done, "ae", OLD),
        jobs=[job("ok"), job("late"), job("failed"), job("unknown")],
    )
    for name in video_checks.TICKS:
        press(done, name)
    got = listed()
    assert ids(got["coming"]) == [far, near] and ids(got["recent"]) == [newest, AE]
    assert got["need"] == 3 and got["need_by"] == {"ae": 2, "hc": 1}
    assert got["older"] == {"count": 2, "missing": 1, "by": {"ae": 0, "hc": 1}}
    assert [j["state"] for j in got["jobs"]] == ["late", "failed"]
    assert len(video_checks.list_jobs()["jobs"]) == 4
    assert got["held"] == {"ae": 2, "hc": 2} and got["kept_from"] == {} and not got["stale"]
    assert "cut" not in got
    assert video_checks.list_checks(NOW + timedelta(hours=15))["stale"]
    assert ids(video_checks.list_older(1, now=NOW)["videos"]) == [old, done]
    assert ids(video_checks.list_older(1, "ae", NOW)["videos"]) == [done]


def test_the_older_ones_come_forty_a_page_newest_first() -> None:
    put(*[vid(f"v{n:010d}", public_at=f"2026-09-01T{n // 60:02d}:{n % 60:02d}:00Z")
          for n in range(45)])  # fmt: skip
    first, second = (video_checks.list_older(n, now=NOW) for n in (1, 2))
    assert first["pages"] == 2 and len(first["videos"]) == 40 and len(second["videos"]) == 5
    assert first["videos"][0]["video"] == "v0000000044"


def test_a_large_list_cuts_titles_before_rows_and_says_so() -> None:
    long = "\U0001f600" * 200  # two UTF-16 units each, as the bridge counts
    jobs = [job(id=f"j{n}", state="failed", effect="e" * 160, label="l" * 60) for n in range(40)]
    put(*[vid(f"v{n:010d}", title=long) for n in range(50)])
    got = listed()
    assert videos._size(got) < videos.LIST_CHARS and len(got["recent"]) == 50
    assert got["cut"] == {"titles": True, "rows": 0}
    put(*[vid(f"v{n:010d}", title=long) for n in range(160)], jobs=jobs)
    got = listed()
    assert videos._size(got) < videos.LIST_CHARS and len(got["jobs"]) == 40
    assert got["cut"]["titles"] and got["cut"]["rows"] == 160 - len(got["recent"]) > 0
    assert got["need"] == 160  # counted before the cut
    assert videos._size(video_checks.list_jobs()) < videos.LIST_CHARS


def test_the_size_cut_leaves_out_a_waiting_post_last() -> None:
    long = "\U0001f600" * 200
    rows = [vid(f"v{n:010d}", title=long) for n in range(159)]
    oldest = vid(AE, public_at="2026-12-05T15:00:00Z", title=long)
    ready(post_row(video=AE))
    put(*rows, oldest)
    got = listed()
    assert got["cut"]["rows"] > 0 and AE in ids(got["recent"])


def test_the_log_names_no_title(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    put(vid(HC, "hc", title="Secret Words"))
    video_checks.ask_blog(HC, NOW)
    finish(video_checks.take(NOW))
    assert "Secret Words" not in caplog.text


# ── the routes ───────────────────────────────────────────────────────────────


async def test_the_admin_routes_read_tick_and_ask(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    now = "2026-01-02T00:00:00Z"  # public whatever today is
    put(vid(thumb=pic()), vid(HC, "hc", now))
    upload()
    base = "/v1/ae/videos/checks"
    listing = (await client.get(base, headers=OWNER)).json()
    assert set(listing) >= {"need", "coming", "recent", "older"}
    assert "videos" not in listing  # not swallowed by /videos/{slug}
    assert (await client.get(f"{base}/jobs", headers=OWNER)).json() == {"jobs": []}
    assert (await client.get(f"{base}/older?page=1&channel=hc", headers=OWNER)).json()["page"] == 1
    assert (await client.get(f"{base}/older?page=0", headers=OWNER)).status_code != 200
    assert (await client.get(f"{base}/{AE}", headers=OWNER)).json()["video"]["video"] == AE
    part = await client.get(f"{base}/{AE}/thumb/0", headers=OWNER)
    assert part.json()["sha256"] == sha(WEBP)
    ticked = await client.post(
        f"{base}/{AE}/tick", json={"tick": "endscreen", "on": True}, headers=OWNER
    )
    assert ticked.json()["video"]["ticks"]["endscreen"], ticked.text
    asked = await client.post(f"{base}/{HC}/blog", json={}, headers=OWNER)
    assert asked.json()["video"]["blog"]["state"] == "queued", asked.text
    twice = await client.post(f"{base}/{HC}/blog", json={}, headers=OWNER)
    assert twice.status_code == 409 and twice.json()["state"]["video"] == HC


async def test_who_may_call_what(client: httpx.AsyncClient, ae_admins: set[str]) -> None:
    put(vid(HC, "hc"))
    base = "/v1/ae/videos/checks"
    finish_body = {"id": "b_" + "a" * 16, "run": "r_" + "b" * 16, "ok": True}
    calls = (
        ("get", "", None),
        ("get", "/older", None),
        ("get", "/jobs", None),
        ("get", f"/{HC}", None),
        ("get", f"/{HC}/thumb/0", None),
        ("post", "/packet", json.loads(raw())),
        ("post", "/picture", picture_body()),
        ("post", "/blog/take", {}),
        ("post", "/blog/finish", finish_body),
        ("post", f"/{HC}/tick", {"tick": "endscreen", "on": True}),
        ("post", f"/{HC}/blog", {}),
    )
    for method, path, sent in calls:
        got = await client.request(method, base + path, json=sent, headers=OTHER)
        assert got.status_code == 403, (path, got.text)
    for heads in (
        {**OWNER, "Authorization": "Bearer x"},
        {"X-Forwarded-Email": "owner@example.com"},
        {**OWNER, "Sec-Fetch-Site": "cross-site"},
    ):
        for method, path, sent in calls[-2:]:
            got = await client.request(method, base + path, json=sent, headers=heads)
            assert got.status_code == 403, (path, heads)
    assert one(HC)["blog"] is None and not one(HC)["ticks"]["endscreen"]
    box = {**OWNER, "Authorization": "Bearer x"}
    took = await client.post(f"{base}/blog/take", json={}, headers=box)
    assert took.status_code == 200 and took.json() == {}


async def test_the_card_off_answers_off_and_refuses_writes(
    client: httpx.AsyncClient, ae_admins: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    put(vid(HC, "hc"))
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    base = "/v1/ae/videos/checks"
    for path in ("", "/older", "/jobs", f"/{HC}", f"/{HC}/thumb/0"):
        got = await client.get(base + path, headers=OWNER)
        assert got.json() == {"off": True, "card": "videos"}, path
    for path, sent in (
        ("/packet", json.loads(raw())),
        ("/picture", picture_body()),
        ("/blog/take", {}),
        ("/blog/finish", {"id": "b_" + "a" * 16, "run": "r_" + "b" * 16, "ok": True}),
        (f"/{HC}/tick", {"tick": "endscreen", "on": True}),
        (f"/{HC}/blog", {}),
    ):
        got = await client.post(base + path, json=sent, headers=OWNER)
        assert got.status_code == 404, path


# ── the relay ────────────────────────────────────────────────────────────────


async def test_the_relay_sends_takes_and_finishes_with_its_exit_codes(
    client: httpx.AsyncClient, ae_admins: set[str], tmp_path: Path
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        seen.append(path)
        if path.endswith("/blog/finish") and json.loads(request.content)["ok"] is False:
            return httpx.Response(409, json={"error": {"message": "stale"}})
        if path.endswith("/blog/take"):
            return httpx.Response(200, json={"id": "b_1"})
        return httpx.Response(200, json={"ok": True, "need": [], "done": True})

    seen: list[str] = []
    server, out = httpx.MockTransport(handle), io.StringIO()
    relay = video_checks_relay
    path = tmp_path / "t.webp"
    path.write_bytes(WEBP)
    ids_ = ("b_" + "a" * 16, "r_" + "b" * 16)
    assert await relay.run_put(raw(), SETTINGS, transport=server, out=out) == 0
    assert await relay.run_put_picture(AE, path, SETTINGS, transport=server, out=out) == 0
    assert await relay.run_take(SETTINGS, transport=server, out=out) == 0
    assert await relay.run_finish(*ids_, SETTINGS, transport=server, out=out) == 0
    assert await relay.run_finish(*ids_, SETTINGS, error="boom", transport=server) == 3
    assert await relay.run_put_picture("nope", path, SETTINGS, transport=server) == 2
    assert await relay.run_finish("a_x", "r_x", SETTINGS, transport=server) == 2
    assert seen == [
        f"/v1/ae/videos/checks/{p}"
        for p in ("packet", "picture", "blog/take", "blog/finish", "blog/finish")
    ]
