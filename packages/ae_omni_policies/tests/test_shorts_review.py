"""Shorts review, server side (2026-12-19). Every name, id and hash here is made up.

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

from ae_omni_policies import omni, shorts_relay, shorts_review
from ae_omni_policies import streams_site as ss

OWNER = {"X-Forwarded-Email": "owner@example.com", "Sec-Fetch-Site": "same-origin"}
OTHER = {"X-Forwarded-Email": "other@example.com", "Sec-Fetch-Site": "same-origin"}
VIDEO = "L1u1lLLrd9s"
HC_VIDEO = "HcStream0001"
NOW = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)
FUTURE = "2099-01-01"
PREVIEW = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 400  # 100 KB
STILLS = b"\x89PNG\r\n\x1a\n" + b"stills" * 50
SETTINGS = omni.Settings(server_url="https://omni.test", token="secret-token-3")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def clip(cid: str = "c08", **over: Any) -> dict[str, Any]:
    base = {
        "cid": cid,
        "rank": 1,
        "score": 8.5,
        "start_s": 2275.73,
        "length_s": 45.7,
        "hook": "Rules can handcuff models",
        "description": "A short about rules.",
        "tags": ["agents"],
        "hashtags": ["#agents"],
        "titles": ["Rules Can Handcuff Models", "Why Agent Rules Backfire", "Less Is More"],
        "qa_line": "PASS: all good",
        "qa_pass": True,
        "banner": {"a": "Agent Rules", "b": "Rules Can Handcuff Models"},
        "cast": [{"key": "daniel", "name": "Daniel Liden", "confidence": "high"}],
        "rows": [
            {"row": 1, "t": "37:55", "line": "hello", "speaker": "daniel", "confidence": "high"}
        ],
        "rows_total": 31,
        "preview": {"file": f"{cid}-preview.mp4", "sha256": sha(PREVIEW)},
        "stills": {"file": f"{cid}-stills.png", "sha256": sha(STILLS)},
        "youtube_id": None,
        "fixes_used": 0,
        "not_drawn": None,
    }
    return base | over


def packet(video: str = VIDEO, channel: str = "ae", **over: Any) -> dict[str, Any]:
    base = {
        "version": 1,
        "video": video,
        "channel": channel,
        "title": "Beyond Chat: Repeatable Agent Workflows",
        "stream_url": f"https://youtube.com/watch?v={video}",
        "made_at": "2026-12-19T17:00:00Z",
        "usage_line": "Model usage this run: x",
        "host_default": "reid",
        "clips": [clip("c08"), clip("c09", rank=2)],
        "not_shown": [{"cid": "c05", "reason": "not drawn"}],
        "chapters": {"status": "ok", "reason": None, "text": "00:00 Intro\n04:12 Rules"},
        "corrections": {"status": "ok", "count": 1, "changes": [], "too_many": False},
        "takeaways": {"status": "ok", "reason": None, "text": "Be brief."},
    }
    return base | over


def raw(data: dict[str, Any]) -> bytes:
    return json.dumps(data).encode()


@pytest.fixture(autouse=True)
def rv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("AE_PRIVATE_CARDS", shorts_review.CARD_ID)
    monkeypatch.setenv(shorts_review.FILE_ENV, str(tmp_path / "ae-shorts-review.json"))
    monkeypatch.setenv(shorts_review.DIR_ENV, str(tmp_path / "media"))
    shorts_review.reset_store()
    yield tmp_path / "media"
    shorts_review.reset_store()


def put_media(video: str, cid: str, kind: str, data: bytes, size: int = 40_000) -> None:
    parts = max(1, -(-len(data) // size))
    for n in range(parts):
        shorts_review.put_media(
            shorts_review.MediaIn(
                video=video,
                cid=cid,
                kind=kind,
                sha256=sha(data),
                part=n,
                parts=parts,
                data=base64.b64encode(data[n * size : (n + 1) * size]).decode(),
            ),
            NOW,
        )


def seed(video: str = VIDEO, channel: str = "ae") -> dict[str, Any]:
    return shorts_review.put_packet(raw(packet(video, channel)), NOW)


def ready(rev: int | None = None) -> int:
    """c08 approved with a title, speakers ticked and a host: ready to publish; its rev."""
    rev = rev or shorts_review.detail(VIDEO)["rev"]
    for choice in (
        {"clip": "c08", "approved": True},
        {"clip": "c08", "title": "Rules Can Handcuff Models"},
        {"clip": "c08", "speakers_ok": True},
    ):
        rev = shorts_review.decide(VIDEO, rev, choice, "reid", now=NOW)["rev"]
    return rev


# ── the packet ───────────────────────────────────────────────────────────────


def test_a_good_packet_is_kept_and_asks_for_its_media() -> None:
    answer = seed()
    assert answer["ok"] and answer["rev"] == 1
    assert {(n["cid"], n["kind"]) for n in answer["need"]} == {
        (c, k) for c in ("c08", "c09") for k in ("preview", "stills")
    }
    held = shorts_review.detail(VIDEO)
    assert held["packet"]["title"].startswith("Beyond Chat")
    assert held["decisions"]["host"] == "reid"  # the box's default
    assert shorts_review.list_streams()["streams"][0]["state"] == "reviewing"


def _bad(**over: Any) -> dict[str, Any]:
    return packet(**over)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update(clips=[clip(f"c{n:02d}") for n in range(11)]),
        lambda p: p["clips"][0].update(hook="x" * 5001),
        lambda p: p["clips"][0].update(titles=["t" * 101]),
        lambda p: p["clips"][0].update(rows=[{"row": n} for n in range(26)]),
        lambda p: p.update(video="no"),
        lambda p: p.update(video="has space!"),
        lambda p: p["clips"][0].update(cid="x08"),
        lambda p: p["clips"][0].update(cid="c1"),
        lambda p: p.update(channel="other"),
        lambda p: p.update(version=2),
        lambda p: p.update(clips=[clip("c08"), clip("c08")]),
        lambda p: p["chapters"].update(text="c" * 5001),
        lambda p: p["clips"][0]["preview"].update(file="../../etc/passwd"),
        lambda p: p["clips"][0]["preview"].update(sha256="nothex"),
        lambda p: p.update(stream_url="javascript:alert(1)"),
    ],
)
def test_each_packet_bound_is_refused_with_a_400(mutate: Any) -> None:
    data = packet()
    mutate(data)
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.put_packet(raw(data), NOW)
    assert err.value.status == 400 and err.value.message


def test_a_packet_over_512_kb_or_not_json_is_refused() -> None:
    big = packet(usage_line="u" * 10)
    big["clips"][0]["tags"] = ["t" * 100] * 40
    big["padding"] = "p" * (512 * 1024)
    for body in (raw(big), b"{nope", b"[1]"):
        with pytest.raises(shorts_review.ShortsError) as err:
            shorts_review.put_packet(body, NOW)
        assert err.value.status == 400


def test_packet_text_is_kept_as_data_not_markup() -> None:
    evil = packet()
    evil["clips"][0]["hook"] = "<script>alert(1)</script> [x](http://e.test) `y`"
    seed_raw = raw(evil)
    shorts_review.put_packet(seed_raw, NOW)
    assert shorts_review.detail(VIDEO)["packet"]["clips"][0]["hook"] == evil["clips"][0]["hook"]


def test_the_server_holds_at_most_200_streams() -> None:
    for n in range(shorts_review.MAX_STREAMS):
        shorts_review.put_packet(raw(packet(f"vid{n:08d}")), NOW)
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.put_packet(raw(packet("onetoomany1")), NOW)
    assert err.value.status == 400


# ── media ────────────────────────────────────────────────────────────────────


def test_media_parts_join_check_the_sha_and_stop_being_needed(rv: Path) -> None:
    seed()
    put_media(VIDEO, "c08", "preview", PREVIEW)
    put_media(VIDEO, "c08", "stills", STILLS)
    assert (rv / VIDEO / "c08-preview.mp4").read_bytes() == PREVIEW
    assert not [p for p in (rv / VIDEO).iterdir() if p.name.startswith(".")]
    again = seed()
    assert {(n["cid"], n["kind"]) for n in again["need"]} == {
        ("c09", "preview"),
        ("c09", "stills"),
    }
    first = shorts_review.media_part(VIDEO, "c08", "preview", 0)
    assert first["parts"] == -(-len(PREVIEW) // shorts_review.SERVE_BYTES)
    assert len(first["data"]) == shorts_review.SERVE_CHARS <= 24_000
    joined = b"".join(
        base64.b64decode(shorts_review.media_part(VIDEO, "c08", "preview", n)["data"])
        for n in range(first["parts"])
    )
    assert joined == PREVIEW and first["type"] == "video/mp4" and first["sha256"] == sha(PREVIEW)
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.media_part(VIDEO, "c08", "preview", first["parts"])
    assert err.value.status == 404


def test_media_with_the_wrong_sha_or_shape_is_refused_and_leaves_nothing(rv: Path) -> None:
    seed()
    other = b"\x00\x00\x00\x18ftypmp42" + b"z" * 100
    # The packet names PREVIEW's sha256: another file under that sha is not accepted.
    bad = shorts_review.MediaIn(
        video=VIDEO, cid="c08", kind="preview", sha256=sha(PREVIEW), part=0, parts=1,
        data=base64.b64encode(other).decode(),
    )  # fmt: skip
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.put_media(bad, NOW)
    assert err.value.status == 400 and "sha256" in err.value.message
    assert not (rv / VIDEO / "c08-preview.mp4").exists()
    # A sha256 the packet does not name is a conflict.
    wrong = bad.model_copy(update={"sha256": sha(other)})
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.put_media(wrong, NOW)
    assert err.value.status == 409
    # A file that is not a PNG under a sha256 that matches is refused by its first bytes.
    notpng = b"not a png at all"
    data = packet()
    data["clips"][0]["stills"]["sha256"] = sha(notpng)
    shorts_review.put_packet(raw(data), NOW)
    with pytest.raises(shorts_review.ShortsError) as err:
        put_media(VIDEO, "c08", "stills", notpng)
    assert err.value.status == 400 and "png" in err.value.message


def test_media_needs_the_packet_first_and_a_known_clip() -> None:
    body = shorts_review.MediaIn(
        video=VIDEO, cid="c08", kind="preview", sha256=sha(PREVIEW), part=0, parts=1, data="AAAA"
    )
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.put_media(body, NOW)
    assert err.value.status == 404
    seed()
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.put_media(body.model_copy(update={"cid": "c77"}), NOW)
    assert err.value.status == 404


@pytest.mark.parametrize(
    "over",
    [
        {"video": "../../x"},
        {"cid": "../c08"},
        {"kind": "movie"},
        {"part": 5, "parts": 2},
        {"parts": 500},
        {"data": "not base64 !!"},
        {"data": "A" * (shorts_review.PART_B64_MAX + 4)},
    ],
)
def test_media_body_tricks_are_refused(over: dict[str, Any]) -> None:
    seed()
    fields = {
        "video": VIDEO, "cid": "c08", "kind": "preview", "sha256": sha(PREVIEW),
        "part": 0, "parts": 1, "data": "AAAA",
    }  # fmt: skip
    fields |= over
    with pytest.raises((shorts_review.ShortsError, ValueError)) as err:
        shorts_review.put_media(shorts_review.MediaIn(**fields), NOW)
    assert isinstance(err.value, (shorts_review.ShortsError, ValueError))


# ── re-putting a packet ──────────────────────────────────────────────────────


def test_a_re_put_keeps_decisions_and_resets_speakers_only_for_a_changed_preview() -> None:
    seed()
    rev = shorts_review.detail(VIDEO)["rev"]
    for cid in ("c08", "c09"):
        for choice in (
            {"clip": cid, "approved": True},
            {"clip": cid, "title": "Edited Title Here"},
            {"clip": cid, "speakers_ok": True},
        ):
            rev = shorts_review.decide(VIDEO, rev, choice, "steve", now=NOW)["rev"]
    shorts_review.decide(VIDEO, rev, {"host": "steve"}, "steve", now=NOW)
    again = packet()
    again["clips"][0]["preview"]["sha256"] = sha(b"a re-rendered preview")
    shorts_review.put_packet(raw(again), NOW)
    held = shorts_review.detail(VIDEO)["decisions"]
    assert held["host"] == "steve"
    assert held["clips"]["c08"] == {
        "approved": True, "title": "Edited Title Here", "speakers_ok": False,
    }  # fmt: skip
    assert held["clips"]["c09"]["speakers_ok"] is True
    # A clip dropped from the packet loses its decisions; the rest stay.
    shorts_review.put_packet(raw(packet(clips=[clip("c09")])), NOW)
    assert set(shorts_review.detail(VIDEO)["decisions"]["clips"]) == {"c09"}


def test_a_re_put_that_changes_nothing_keeps_the_rev() -> None:
    seed()
    rev = shorts_review.decide(VIDEO, 1, {"clip": "c08", "approved": True}, "reid", now=NOW)["rev"]
    assert shorts_review.put_packet(raw(packet()), NOW)["rev"] == rev
    up = packet(clips=[clip("c08", youtube_id="abcdef12345"), clip("c09")])
    shorts_review.put_packet(raw(up), NOW)
    assert shorts_review.detail(VIDEO)["decisions"]["clips"]["c08"]["approved"] is False


# ── decisions ────────────────────────────────────────────────────────────────


def test_decide_saves_each_choice_records_who_and_refuses_a_stale_rev() -> None:
    seed()
    out = shorts_review.decide(VIDEO, 1, {"clip": "c08", "approved": True}, "steve", now=NOW)
    assert out == {"ok": True, "rev": 2}
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.decide(VIDEO, 1, {"clip": "c08", "approved": False}, "reid", now=NOW)
    assert err.value.status == 409
    assert err.value.state["rev"] == 2
    assert err.value.state["decisions"]["clips"]["c08"]["approved"] is True
    last = shorts_review.detail(VIDEO)["history"][-1]
    assert last["by"] == "steve" and last["at"] == "2026-12-19T18:00:00Z"
    for choice in (
        {"chapters": {"approved": True, "text": "00:00 Intro"}},
        {"captions": {"approved": True}},
        {"comment": {"approved": True, "text": "Thanks for watching"}},
        {"host": None},
    ):
        out = shorts_review.decide(VIDEO, out["rev"], choice, "reid", now=NOW)
    held = shorts_review.detail(VIDEO)["decisions"]
    assert held["chapters"] == {"approved": True, "text": "00:00 Intro"}
    assert held["captions"] == {"approved": True} and held["host"] is None


@pytest.mark.parametrize(
    "choice",
    [
        {},
        {"host": "craig"},
        {"clip": "c99", "approved": True},
        {"clip": "c08"},
        {"clip": "c08", "approved": "yes"},
        {"clip": "c08", "approved": True, "title": "x"},
        {"clip": "c08", "title": ""},
        {"clip": "c08", "title": "x" * 101},
        {"clip": "c08", "title": "bad\x00title"},
        {"clip": "c08", "speakers_ok": 1},
        {"chapters": {"text": "x" * 5001}},
        {"chapters": {"nope": 1}},
        {"captions": {"approved": True, "text": "x"}},
        {"comment": "text"},
        {"unknown": 1},
        {"host": "reid", "clip": "c08"},
    ],
)
def test_bad_decisions_are_400_and_change_nothing(choice: dict[str, Any]) -> None:
    seed()
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.decide(VIDEO, 1, choice, "reid", now=NOW)
    assert err.value.status in (400, 404)
    assert shorts_review.detail(VIDEO)["rev"] == 1


def test_a_clip_on_youtube_or_not_drawn_cannot_be_approved() -> None:
    shorts_review.put_packet(
        raw(packet(clips=[clip("c08", youtube_id="abcdef12345"), clip("c09", not_drawn="plain")])),
        NOW,
    )
    for cid in ("c08", "c09"):
        with pytest.raises(shorts_review.ShortsError) as err:
            shorts_review.decide(VIDEO, 1, {"clip": cid, "approved": True}, "reid", now=NOW)
        assert err.value.status == 409


# ── publish pre-check ────────────────────────────────────────────────────────


def publish(rev: int, **over: Any) -> dict[str, Any]:
    args: dict[str, Any] = {"date_": None, "retry": [], "by": "reid", "now": NOW} | over
    return shorts_review.publish(VIDEO, rev, args.pop("date_"), args.pop("retry"), **args)


def refusal(rev: int, **over: Any) -> str:
    with pytest.raises(shorts_review.ShortsError) as err:
        publish(rev, **over)
    assert err.value.status == 400
    return err.value.message


def test_publish_queues_one_job_with_the_decisions_frozen() -> None:
    seed()
    rev = ready()
    out = publish(rev, date_=datetime(2099, 1, 1, tzinfo=UTC).date())
    assert out["ok"] and out["rev"] == rev + 1
    held = shorts_review.detail(VIDEO)
    assert held["state"] == "queued" and held["jobs"][0]["kind"] == "publish"
    assert "run" not in held["jobs"][0]
    taken = shorts_review.take(NOW)
    assert taken["decisions"]["clips"] == {
        "c08": {"approved": True, "title": "Rules Can Handcuff Models", "speakers_ok": True}
    }
    assert taken["decisions"]["host"] == "reid" and taken["date"] == FUTURE
    assert taken["by"] == "reid" and taken["fix"] is None and taken["channel"] == "ae"
    # A later change does not touch the frozen copy.
    shorts_review.decide(VIDEO, rev + 1, {"clip": "c08", "title": "Another One"}, "reid", now=NOW)
    assert (
        shorts_review.store().read()["streams"][VIDEO]["jobs"][0]["decisions"]["clips"]["c08"][
            "title"
        ]
        == "Rules Can Handcuff Models"
    )


def test_publish_refuses_each_rule_with_the_whole_list() -> None:
    seed()
    assert "nothing is approved" in refusal(1)
    rev = shorts_review.decide(VIDEO, 1, {"clip": "c08", "approved": True}, "reid", now=NOW)["rev"]
    message = refusal(rev)
    assert "c08 title has no title" in message and "c08: tick Who speaks" in message
    rev = shorts_review.decide(VIDEO, rev, {"host": None}, "reid", now=NOW)["rev"]
    assert "set the host" in refusal(rev)
    rev = shorts_review.decide(VIDEO, rev, {"host": "steve"}, "reid", now=NOW)["rev"]
    rev = shorts_review.decide(VIDEO, rev, {"clip": "c08", "speakers_ok": True}, "r", now=NOW)[
        "rev"
    ]
    for title, fragment in (
        ("x" * 70, "is 70 characters; at most 69"),
        ("Has <Angle> Brackets", "< > [ ] or a backtick"),
        ("Square [Brackets] Here", "< > [ ] or a backtick"),
        ("Back`tick Title", "< > [ ] or a backtick"),
        ("See https://x.test Now", "has a link"),
        ("Visit www.example Today", "has a link"),
        ("Why Databricks.com Wins", "has a link"),
        ("rules can handcuff models", "is not Title Case (rules, can, handcuff)"),
    ):
        rev = shorts_review.decide(VIDEO, rev, {"clip": "c08", "title": title}, "r", now=NOW)[
            "rev"
        ]
        assert fragment in refusal(rev), title
    rev = shorts_review.decide(VIDEO, rev, {"clip": "c08", "title": "Good Title"}, "r", now=NOW)[
        "rev"
    ]
    assert "date must be tomorrow" in refusal(rev, date_=datetime(2020, 1, 1, tzinfo=UTC).date())
    tomorrow = (NOW.astimezone(shorts_review.ZONE) + timedelta(days=1)).date()
    assert "date must be" not in refusal(rev, date_=tomorrow, retry=["c09"])  # only the retry
    assert "retry c09 is not an approved clip" in refusal(rev, retry=["c09"])
    today = NOW.astimezone(shorts_review.ZONE).date()
    assert "date must be tomorrow" in refusal(rev, date_=today)
    assert publish(rev, date_=tomorrow)["ok"]


def test_publish_refuses_more_than_six_approved_and_empty_chapters_or_comment() -> None:
    clips = [clip(f"c{n:02d}") for n in range(1, 9)]
    shorts_review.put_packet(raw(packet(clips=clips)), NOW)
    rev = 1
    for c in clips[:7]:
        for choice in (
            {"clip": c["cid"], "approved": True},
            {"clip": c["cid"], "title": "Fine Title"},
            {"clip": c["cid"], "speakers_ok": True},
        ):
            rev = shorts_review.decide(VIDEO, rev, choice, "r", now=NOW)["rev"]
    assert "7 clips are approved; at most 6" in refusal(rev)
    seed2 = shorts_review.decide(VIDEO, rev, {"clip": "c07", "approved": False}, "r", now=NOW)[
        "rev"
    ]
    rev = shorts_review.decide(
        VIDEO, seed2, {"chapters": {"approved": True, "text": " "}}, "r", now=NOW
    )["rev"]
    assert "chapters are approved but empty" in refusal(rev)
    rev = shorts_review.decide(VIDEO, rev, {"chapters": {"approved": False}}, "r", now=NOW)["rev"]
    rev = shorts_review.decide(VIDEO, rev, {"comment": {"approved": True}}, "r", now=NOW)["rev"]
    assert "the comment is approved but empty" in refusal(rev)


def test_chapters_captions_or_a_comment_alone_are_enough_to_publish() -> None:
    seed()
    rev = shorts_review.decide(VIDEO, 1, {"captions": {"approved": True}}, "reid", now=NOW)["rev"]
    assert publish(rev)["ok"]


def test_one_open_job_per_stream_and_a_stale_rev_is_409() -> None:
    seed()
    rev = ready()
    with pytest.raises(shorts_review.ShortsError) as err:
        publish(rev - 1)
    assert err.value.status == 409 and err.value.state["rev"] == rev
    assert publish(rev)["ok"]
    with pytest.raises(shorts_review.ShortsError) as err:
        publish(rev + 1)
    assert err.value.status == 409 and "already has a job" in err.value.message
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.fix(
            VIDEO, rev + 1, shorts_review.FixRow(cid="c08", op="row", row=2, name="reid"), "reid"
        )
    assert err.value.status == 409


# ── jobs: take, finish, leases ───────────────────────────────────────────────


def test_take_hands_over_once_leases_two_hours_and_a_stale_finish_is_409() -> None:
    seed()
    publish(ready())
    assert shorts_review.take(NOW + timedelta(minutes=1))["kind"] == "publish"
    assert shorts_review.take(NOW + timedelta(hours=1)) == {}
    job = shorts_review.store().read()["streams"][VIDEO]["jobs"][0]
    first_run = job["run"]
    second = shorts_review.take(NOW + timedelta(hours=2, minutes=5))
    assert second["id"] == job["id"] and second["run"] != first_run
    stale = shorts_review.FinishIn(id=job["id"], run=first_run, ok=True)
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.finish(stale, NOW)
    assert err.value.status == 409
    body = shorts_review.FinishIn(
        id=job["id"],
        run=second["run"],
        ok=True,
        reply="x" * 9000,
        done=True,
        clips={
            "c08": {
                "youtube_id": "abcdef12345",
                "publish_at": "2026-12-21T17:00:00Z",
                "title": "T",
            },
            "zz": {"youtube_id": "x"},
            "c09": "junk",
        },
    )
    assert body.reply is not None and len(body.reply) == shorts_review.MAX_REPLY
    shorts_review.finish(body, NOW + timedelta(hours=3))
    held = shorts_review.detail(VIDEO)
    assert held["state"] == "published" and list(held["jobs"][0]["clips"]) == ["c08"]
    assert held["packet"]["clips"][0]["youtube_id"] == "abcdef12345"
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.finish(body, NOW)  # the same run twice
    assert err.value.status == 409


def test_a_failed_job_and_one_the_box_could_not_finish_are_told_apart() -> None:
    seed()
    publish(ready())
    job = shorts_review.take(NOW)
    shorts_review.finish(
        shorts_review.FinishIn(id=job["id"], run=job["run"], ok=False, error="boom")
    )
    assert shorts_review.detail(VIDEO)["state"] == "failed"
    assert shorts_review.list_streams()["streams"][0]["last_reply"] == "boom"
    rev = shorts_review.detail(VIDEO)["rev"]
    publish(rev)  # a new job may follow a failed one
    job = shorts_review.take(NOW)
    shorts_review.finish(
        shorts_review.FinishIn(id=job["id"], run=job["run"], ok=True, reply="two titles refused")
    )
    assert shorts_review.detail(VIDEO)["state"] == "refused"


def test_the_oldest_job_across_streams_is_taken_first() -> None:
    shorts_review.put_packet(raw(packet(HC_VIDEO, "hc")), NOW)
    seed()
    rev = ready()
    shorts_review.decide(HC_VIDEO, 1, {"captions": {"approved": True}}, "reid", now=NOW)
    shorts_review.publish(HC_VIDEO, 2, None, [], "reid", now=NOW)
    publish(rev, now=NOW + timedelta(minutes=5))
    first = shorts_review.take(NOW + timedelta(minutes=6))
    assert first["video"] == HC_VIDEO and first["channel"] == "hc"
    assert shorts_review.take(NOW + timedelta(minutes=6))["video"] == VIDEO


def test_status_notes_show_on_the_stream_and_are_bounded() -> None:
    seed()
    shorts_review.set_note(VIDEO, "archived", NOW)
    assert shorts_review.detail(VIDEO)["note"]["text"] == "archived"
    for text in ("", "n" * 2001):
        with pytest.raises(shorts_review.ShortsError):
            shorts_review.set_note(VIDEO, text, NOW)
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.set_note("unknownvideo1", "x", NOW)
    assert err.value.status == 404


# ── fixes ────────────────────────────────────────────────────────────────────


def test_fix_jobs_are_capped_at_three_per_clip_and_carry_the_fix() -> None:
    seed()
    rev = 1
    for n in range(3):
        spec = shorts_review.FixRow(cid="c08", op="row", row=n + 1, name="reid")
        out = shorts_review.fix(VIDEO, rev, spec, "reid", now=NOW)
        rev = out["rev"]
        job = shorts_review.take(NOW)
        assert job["kind"] == "fix" and job["decisions"] is None
        assert job["fix"] == {"cid": "c08", "op": "row", "row": n + 1, "name": "reid"}
        shorts_review.finish(shorts_review.FinishIn(id=job["id"], run=job["run"], ok=True))
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.fix(
            VIDEO, rev, shorts_review.FixSwap(cid="c08", op="swap", a="a", b="b"), "r"
        )
    assert err.value.status == 409 and "3 fixes" in err.value.message
    banner = shorts_review.FixBanner(cid="c09", op="banner", a="NO MENTAL MATH", b="ONE SCREEN")
    assert shorts_review.fix(VIDEO, rev, banner, "reid", now=NOW)["ok"]
    assert shorts_review.detail(VIDEO)["state"] == "queued"


def test_the_boxs_own_fix_count_counts_and_a_row_past_the_end_is_refused() -> None:
    shorts_review.put_packet(raw(packet(clips=[clip("c08", fixes_used=3)])), NOW)
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.fix(
            VIDEO, 1, shorts_review.FixRow(cid="c08", op="row", row=1, name="a"), "r"
        )
    assert err.value.status == 409
    shorts_review.put_packet(raw(packet(clips=[clip("c09")])), NOW)
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.fix(
            VIDEO,
            shorts_review.detail(VIDEO)["rev"],
            shorts_review.FixRow(cid="c09", op="row", row=32, name="a"),
            "r",
        )
    assert err.value.status == 400


@pytest.mark.parametrize(
    "fix",
    [
        {"cid": "c08", "op": "row", "row": 0, "name": "a"},
        {"cid": "c08", "op": "row", "row": 1, "name": "bad/name"},
        {"cid": "c08", "op": "swap", "a": "x"},
        {"cid": "c08", "op": "banner", "a": "one\nline", "b": "b"},
        {"cid": "c08", "op": "banner", "a": "x" * 61, "b": "b"},
        {"cid": "c08", "op": "other"},
        {"cid": "../c08", "op": "row", "row": 1, "name": "a"},
    ],
)
def test_bad_fix_shapes_do_not_validate(fix: dict[str, Any]) -> None:
    from pydantic import TypeAdapter, ValidationError

    with pytest.raises(ValidationError):
        TypeAdapter(shorts_review.FixSpec).validate_python(fix)


# ── retention ────────────────────────────────────────────────────────────────


def test_media_goes_after_14_days_and_the_record_after_90_of_a_finished_stream(rv: Path) -> None:
    seed()
    put_media(VIDEO, "c08", "stills", STILLS)
    publish(ready())
    job = shorts_review.take(NOW)
    finish = shorts_review.FinishIn(id=job["id"], run=job["run"], ok=True, done=True)
    shorts_review.finish(finish, NOW)
    shorts_review.set_note(VIDEO, "ok", NOW + timedelta(days=13))
    assert (rv / VIDEO / "c08-stills.png").exists()
    shorts_review.set_note(VIDEO, "ok", NOW + timedelta(days=15))
    assert not (rv / VIDEO).exists()
    held = shorts_review.detail(VIDEO)
    assert held["media_deleted"] and held["media"] == {}
    assert not shorts_review.list_streams(now=NOW + timedelta(days=15))["streams"]
    seed_other = packet("other0000001")
    shorts_review.put_packet(raw(seed_other), NOW + timedelta(days=91))
    assert list(shorts_review.store().read()["streams"]) == ["other0000001"]


def test_an_unfinished_stream_loses_media_after_30_idle_days_and_its_record_after_90(
    rv: Path,
) -> None:
    seed()
    put_media(VIDEO, "c08", "stills", STILLS)
    shorts_review.put_packet(raw(packet("other0000001")), NOW + timedelta(days=29))
    assert (rv / VIDEO / "c08-stills.png").exists()
    shorts_review.put_packet(raw(packet("other0000001")), NOW + timedelta(days=31))
    assert not (rv / VIDEO).exists()
    assert shorts_review.detail(VIDEO)["media_deleted"] is True
    shorts_review.put_packet(raw(packet("other0000002")), NOW + timedelta(days=91))
    assert VIDEO not in shorts_review.store().read()["streams"]


def test_an_unchanged_re_put_of_an_idle_swept_stream_asks_for_media_once(rv: Path) -> None:
    seed()
    put_media(VIDEO, "c08", "stills", STILLS)
    st = shorts_review.store()
    # a mutate 40 idle days on sweeps the never-finished stream's media; the record stays
    shorts_review.put_packet(raw(packet("other0000001")), NOW + timedelta(days=40))
    stream = st.read()["streams"][VIDEO]
    assert stream["done_at"] is None and stream["media_deleted"] is True
    again = NOW + timedelta(days=40, minutes=1)
    first = shorts_review.put_packet(raw(packet()), again)
    assert first["need"]
    stream = st.read()["streams"][VIDEO]  # not swept again in the same mutate
    assert not stream["media_deleted"]
    assert stream["history"][-1]["what"] == "media requested again"
    count = len(stream["history"])
    second = shorts_review.put_packet(raw(packet()), again + timedelta(minutes=1))
    assert second["need"]
    stream = st.read()["streams"][VIDEO]
    assert len(stream["history"]) == count and not stream["media_deleted"]


def test_an_unchanged_re_put_past_90_idle_days_keeps_the_record(rv: Path) -> None:
    seed()
    put_media(VIDEO, "c08", "stills", STILLS)
    st = shorts_review.store()
    shorts_review.put_packet(raw(packet("other0000001")), NOW + timedelta(days=40))
    assert st.read()["streams"][VIDEO]["media_deleted"] is True
    # the next write is 95 days on; the re-put must restart the clock before the sweep runs
    result = shorts_review.put_packet(raw(packet()), NOW + timedelta(days=95))
    assert result["need"]
    stream = st.read()["streams"][VIDEO]
    assert not stream["media_deleted"]
    assert stream["updated_at"] is not None


def test_media_is_deleted_only_after_the_state_is_saved(
    rv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed()
    put_media(VIDEO, "c08", "stills", STILLS)
    st = shorts_review.store()

    def boom(state: dict[str, Any]) -> None:
        raise shorts_review.ShortsSaveError("disk full")

    monkeypatch.setattr(st, "_save", boom)
    with pytest.raises(shorts_review.ShortsSaveError):
        st.mutate(lambda state: None, now=NOW + timedelta(days=40))
    assert (rv / VIDEO / "c08-stills.png").exists()


def test_an_unchanged_re_put_of_a_long_finished_stream_asks_for_media_once(rv: Path) -> None:
    seed()
    put_media(VIDEO, "c08", "stills", STILLS)
    publish(ready())
    job = shorts_review.take(NOW)
    shorts_review.finish(
        shorts_review.FinishIn(id=job["id"], run=job["run"], ok=True, done=True), NOW
    )
    st = shorts_review.store()

    def age(state: dict[str, Any]) -> None:
        stream = state["streams"][VIDEO]
        stream["media_deleted"] = True
        stream["media"] = {}

    # the stream finished 100 days ago; no mutate has swept it since
    later = NOW + timedelta(days=100)
    st.mutate(age, now=NOW)
    first = shorts_review.put_packet(raw(packet()), later)
    assert first["need"]  # it asks for the media again
    stream = st.read()["streams"][VIDEO]  # and the record survived the sweep in the same mutate
    assert stream["done_at"] is None and not stream["media_deleted"]
    assert stream["history"][-1]["what"] == "media requested again"
    # a second unchanged re-put does not loop: no new history, record and media flag intact
    count = len(stream["history"])
    second = shorts_review.put_packet(raw(packet()), later + timedelta(minutes=1))
    assert second["need"]
    stream = st.read()["streams"][VIDEO]
    assert len(stream["history"]) == count and not stream["media_deleted"]


def test_a_finished_stream_that_is_reopened_is_not_swept_by_the_old_done_at(rv: Path) -> None:
    seed()
    put_media(VIDEO, "c08", "stills", STILLS)
    publish(ready())
    job = shorts_review.take(NOW)
    shorts_review.finish(
        shorts_review.FinishIn(id=job["id"], run=job["run"], ok=True, done=True), NOW
    )
    assert shorts_review.store().read()["streams"][VIDEO]["done_at"] is not None
    later = NOW + timedelta(days=10)
    # a new packet reopens it
    again = packet()
    again["title"] = "A new title for the stream"
    shorts_review.put_packet(raw(again), later)
    assert shorts_review.store().read()["streams"][VIDEO]["done_at"] is None
    shorts_review.set_note(VIDEO, "x", NOW + timedelta(days=20))
    assert (rv / VIDEO / "c08-stills.png").exists()  # 20 days after the old done_at, 10 after now
    # a decision reopens it too, and so does a new job
    st = shorts_review.store()

    def close(state: dict[str, Any]) -> None:
        state["streams"][VIDEO]["done_at"] = "2026-12-19T18:00:00Z"

    st.mutate(close, now=NOW)
    rev = shorts_review.detail(VIDEO)["rev"]
    shorts_review.decide(VIDEO, rev, {"host": "steve"}, "reid", now=NOW)
    assert st.read()["streams"][VIDEO]["done_at"] is None
    st.mutate(close, now=NOW)
    rev = shorts_review.detail(VIDEO)["rev"]
    shorts_review.fix(VIDEO, rev, shorts_review.FixRow(cid="c08", op="row", row=1, name="a"), "r")
    assert st.read()["streams"][VIDEO]["done_at"] is None
    # only a finish with done true sets it, and a later one without done clears it
    job = shorts_review.take(NOW)
    shorts_review.finish(shorts_review.FinishIn(id=job["id"], run=job["run"], ok=True), NOW)
    assert st.read()["streams"][VIDEO]["done_at"] is None


def test_the_media_cap_is_300_mb_and_a_replacement_does_not_count_twice(
    rv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert shorts_review.MAX_STREAM_MEDIA == 300 * 1024 * 1024
    assert shorts_review.MAX_STREAM_MEDIA >= 10 * 28 * 1024 * 1024
    monkeypatch.setattr(shorts_review, "MAX_STREAM_MEDIA", len(PREVIEW) + len(STILLS) + 100)
    seed()
    put_media(VIDEO, "c08", "preview", PREVIEW)
    put_media(VIDEO, "c08", "stills", STILLS)
    # Re-sending c08's preview in small parts: the old copy is not counted while it is replaced.
    put_media(VIDEO, "c08", "preview", PREVIEW, size=20_000)
    assert (rv / VIDEO / "c08-preview.mp4").read_bytes() == PREVIEW
    # Another clip's preview does not fit beside the first two.
    with pytest.raises(shorts_review.ShortsError) as err:
        put_media(VIDEO, "c09", "preview", PREVIEW)
    assert err.value.status == 400 and "size limit" in err.value.message


# ── title case ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "title",
    [
        "Rules Can Handcuff Models",
        "Why the Rules of Agents Fail",
        "Why The Rules Of Agents Fail",
        "Using iPhone and macOS Together",
        "Fabric vs Databricks: Which to Pick",
        "Self-Serve BI That Works",
        "50 Tips for Agents",
        "Building Agents with Omnigent",
        "Work with Python3",
        "Why x86 Chips Win",
    ],
)
def test_good_titles_have_no_title_case_problems(title: str) -> None:
    assert shorts_review.title_case_problems(title) == []


@pytest.mark.parametrize(
    ("title", "words"),
    [
        ("rules can handcuff models", ["rules", "can", "handcuff", "models"]),
        ("Rules can Handcuff", ["can"]),
        ("Self-serve BI", ["serve"]),
    ],
)
def test_lowercase_big_words_are_flagged(title: str, words: list[str]) -> None:
    assert shorts_review.title_case_problems(title) == words


# ── the Admin Center routes ──────────────────────────────────────────────────


def _body(**over: Any) -> dict[str, Any]:
    return {"rev": 1, "set": {"clip": "c08", "approved": True}} | over


async def test_a_page_reads_the_list_the_stream_and_the_media(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    seed()
    put_media(VIDEO, "c08", "stills", STILLS)
    listing = (await client.get("/v1/ae/shorts-review", headers=OWNER)).json()
    assert listing["streams"][0] | {} == {
        "video": VIDEO, "channel": "ae", "title": packet()["title"],
        "made_at": "2026-12-19T17:00:00Z", "clips": 2, "approved": 0, "state": "reviewing",
        "last_reply": None, "note": None,
    }  # fmt: skip
    one = (await client.get(f"/v1/ae/shorts-review/{VIDEO}", headers=OWNER)).json()
    assert one["rev"] == 1 and one["packet"]["clips"][0]["cid"] == "c08" and one["jobs"] == []
    part = (
        await client.get(f"/v1/ae/shorts-review/{VIDEO}/media/c08/stills/0", headers=OWNER)
    ).json()
    assert base64.b64decode(part["data"]) == STILLS and part["parts"] == 1
    missing = await client.get(f"/v1/ae/shorts-review/{VIDEO}/media/c09/stills/0", headers=OWNER)
    assert missing.status_code == 404
    odd = await client.get(f"/v1/ae/shorts-review/{VIDEO}/media/c08/movie/0", headers=OWNER)
    assert odd.status_code == 422
    for path in (
        "/v1/ae/shorts-review/no",
        f"/v1/ae/shorts-review/{VIDEO}/media/..%2Fc08/stills/0",
        f"/v1/ae/shorts-review/{VIDEO}/media/c08/stills/-1",
    ):
        assert (await client.get(path, headers=OWNER)).status_code in (404, 422), path
    assert (
        await client.get("/v1/ae/shorts-review/nonexistent1", headers=OWNER)
    ).status_code == 404


def _long_packet() -> dict[str, Any]:
    """Ten clips with full text, about the size of a real stream's answer."""
    line = "Again, this is the best tool for making sure that you run it, every time. "
    rows = [
        {"row": r, "t": f"0:{r:02d}", "line": line, "speaker": "daniel", "confidence": "high"}
        for r in range(1, 13)
    ]
    clips = [
        clip(f"c{n:02d}", rank=n, description="A description of the Short. " * 20, rows=rows)
        for n in range(1, 11)
    ]
    return packet(
        clips=clips, takeaways={"status": "ok", "reason": None, "text": "Be brief. " * 90}
    )


async def _read_parts(client: httpx.AsyncClient) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    first = (await client.get(f"/v1/ae/shorts-review/{VIDEO}/part/0", headers=OWNER)).json()
    parts = [first]
    for n in range(1, first["parts"]):
        parts.append(
            (await client.get(f"/v1/ae/shorts-review/{VIDEO}/part/{n}", headers=OWNER)).json()
        )
    joined = base64.b64decode("".join(p["data"] for p in parts)).decode("utf-8")
    return parts, json.loads(joined)


async def test_a_long_stream_reads_in_parts_that_join_to_the_whole_answer(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    shorts_review.put_packet(raw(_long_packet()), NOW)
    whole = (await client.get(f"/v1/ae/shorts-review/{VIDEO}", headers=OWNER)).json()
    assert len(json.dumps(whole)) > 32_768  # one answer would be over the bridge's cap
    parts, joined = await _read_parts(client)
    assert len(parts) > 1 and joined == whole
    assert all(len(p["data"]) <= shorts_review.DETAIL_PART_CHARS for p in parts)
    assert all(len(json.dumps(p)) * 2 <= 64 * 1024 for p in parts)
    assert {p["rev"] for p in parts} == {whole["rev"]}
    assert len({p["sha256"] for p in parts}) == 1
    for n in (len(parts), 99):
        over = await client.get(f"/v1/ae/shorts-review/{VIDEO}/part/{n}", headers=OWNER)
        assert over.status_code == 404, n
    for path in (f"/v1/ae/shorts-review/{VIDEO}/part/-1", f"/v1/ae/shorts-review/{VIDEO}/part/x"):
        assert (await client.get(path, headers=OWNER)).status_code == 422, path
    missing = await client.get("/v1/ae/shorts-review/nonexistent1/part/0", headers=OWNER)
    assert missing.status_code == 404


async def test_a_save_between_parts_changes_the_rev_and_sha_a_reader_checks(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    shorts_review.put_packet(raw(_long_packet()), NOW)
    first = (await client.get(f"/v1/ae/shorts-review/{VIDEO}/part/0", headers=OWNER)).json()
    shorts_review.decide(VIDEO, first["rev"], {"host": "reid"}, "reid", now=NOW)
    second = (await client.get(f"/v1/ae/shorts-review/{VIDEO}/part/1", headers=OWNER)).json()
    assert second["rev"] == first["rev"] + 1 and second["sha256"] != first["sha256"]
    _, joined = await _read_parts(client)  # a restart reads one consistent answer
    assert joined["rev"] == second["rev"] and joined["decisions"]["host"] == "reid"


async def test_the_page_routes_are_admin_only(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    seed()
    for method, path, body in (
        ("get", "/v1/ae/shorts-review", None),
        ("get", f"/v1/ae/shorts-review/{VIDEO}", None),
        ("get", f"/v1/ae/shorts-review/{VIDEO}/media/c08/stills/0", None),
        ("get", f"/v1/ae/shorts-review/{VIDEO}/part/0", None),
        ("post", "/v1/ae/shorts-review/packet", packet()),
        (
            "post",
            "/v1/ae/shorts-review/media",
            {
                "video": VIDEO,
                "cid": "c08",
                "kind": "stills",
                "sha256": sha(STILLS),
                "part": 0,
                "parts": 1,
                "data": "AAAA",
            },
        ),
        ("post", "/v1/ae/shorts-review/take", {}),
        (
            "post",
            "/v1/ae/shorts-review/finish",
            {"id": "j_" + "a" * 16, "run": "r_" + "b" * 16, "ok": True},
        ),
        ("post", "/v1/ae/shorts-review/status", {"video": VIDEO, "text": "x"}),
        ("post", f"/v1/ae/shorts-review/{VIDEO}/decide", _body()),
        ("post", f"/v1/ae/shorts-review/{VIDEO}/publish", {"rev": 1}),
        (
            "post",
            f"/v1/ae/shorts-review/{VIDEO}/fix",
            {"rev": 1, "fix": {"cid": "c08", "op": "row", "row": 1, "name": "reid"}},
        ),
    ):
        got = await client.request(method, path, json=body, headers=OTHER)
        assert got.status_code == 403, (path, got.text)


async def test_decide_publish_and_fix_need_a_browser_click_not_a_token(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    seed()
    refused_heads = [
        {**OWNER, "Authorization": "Bearer x"},
        {"X-Forwarded-Email": "owner@example.com"},
        {**OWNER, "Sec-Fetch-Site": "cross-site"},
    ]
    posts = {
        "decide": _body(),
        "publish": {"rev": 1},
        "fix": {"rev": 1, "fix": {"cid": "c08", "op": "row", "row": 1, "name": "reid"}},
    }
    for name, body in posts.items():
        for heads in refused_heads:
            got = await client.post(
                f"/v1/ae/shorts-review/{VIDEO}/{name}", json=body, headers=heads
            )
            assert got.status_code == 403, (name, heads, got.text)
    assert shorts_review.detail(VIDEO)["rev"] == 1
    plain = await client.post(
        f"/v1/ae/shorts-review/{VIDEO}/decide",
        content=json.dumps(_body()),
        headers={**OWNER, "Content-Type": "text/plain"},
    )
    assert plain.status_code == 415
    for name in posts:
        route = next(
            r
            for r in _routes()
            if getattr(r, "path", "").endswith(f"/shorts-review/{{video}}/{name}")
        )
        from ae_omni_policies import auth

        calls = {dep.call for dep in route.dependant.dependencies}
        assert auth.require_browser_caller in calls


def _routes() -> list[Any]:
    from ae_omni_policies import router as router_module

    return list(router_module.router.routes)


async def test_the_box_routes_take_json_from_an_admin_token(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    heads = {**OWNER, "Authorization": "Bearer x"}
    stored = await client.post("/v1/ae/shorts-review/packet", json=packet(), headers=heads)
    assert stored.status_code == 200 and len(stored.json()["need"]) == 4, stored.text
    text = await client.post(
        "/v1/ae/shorts-review/packet",
        content=raw(packet()),
        headers={**heads, "Content-Type": "text/plain"},
    )
    assert text.status_code == 415
    bad = await client.post("/v1/ae/shorts-review/packet", json=packet(video="no"), headers=heads)
    assert bad.status_code == 400 and "video" in bad.json()["error"]["message"]
    assert (await client.post("/v1/ae/shorts-review/take", json={}, headers=heads)).json() == {}
    extra = await client.post("/v1/ae/shorts-review/take", json={"x": 1}, headers=heads)
    assert extra.status_code == 422
    part = {
        "video": VIDEO, "cid": "c08", "kind": "stills", "sha256": sha(STILLS), "part": 0,
        "parts": 1, "data": base64.b64encode(STILLS).decode(),
    }  # fmt: skip
    ok = await client.post("/v1/ae/shorts-review/media", json=part, headers=heads)
    assert ok.json() == {"ok": True, "complete": True}
    note = await client.post(
        "/v1/ae/shorts-review/status", json={"video": VIDEO, "text": "archived"}, headers=heads
    )
    assert note.status_code == 200


async def test_the_whole_click_path_over_http(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    seed()
    base = f"/v1/ae/shorts-review/{VIDEO}"
    rev = 1
    for choice in (
        {"clip": "c08", "approved": True},
        {"clip": "c08", "title": "Rules Can Handcuff Models"},
        {"clip": "c08", "speakers_ok": True},
    ):
        got = await client.post(f"{base}/decide", json={"rev": rev, "set": choice}, headers=OWNER)
        assert got.status_code == 200, got.text
        rev = got.json()["rev"]
    stale = await client.post(
        f"{base}/decide", json={"rev": 1, "set": {"host": "steve"}}, headers=OWNER
    )
    assert stale.status_code == 409 and stale.json()["error"]["state"]["rev"] == rev
    bad = await client.post(
        f"{base}/publish", json={"rev": rev, "date": "2020-01-01"}, headers=OWNER
    )
    assert bad.status_code == 400 and "date must be tomorrow" in bad.json()["error"]["message"]
    done = await client.post(f"{base}/publish", json={"rev": rev, "date": FUTURE}, headers=OWNER)
    assert done.status_code == 200, done.text
    again = await client.post(f"{base}/publish", json={"rev": rev + 1}, headers=OWNER)
    assert again.status_code == 409
    heads = {**OWNER, "Authorization": "Bearer x"}
    job = (await client.post("/v1/ae/shorts-review/take", json={}, headers=heads)).json()
    assert job["by"] == "reid" and job["kind"] == "publish"
    finish = {"id": job["id"], "run": job["run"], "ok": True, "done": True, "reply": "up"}
    assert (
        await client.post("/v1/ae/shorts-review/finish", json=finish, headers=heads)
    ).status_code == 200
    stale_finish = await client.post("/v1/ae/shorts-review/finish", json=finish, headers=heads)
    assert stale_finish.status_code == 409
    assert (await client.get(base, headers=OWNER)).json()["state"] == "published"


async def test_the_card_off_answers_off_and_refuses_writes(
    client: httpx.AsyncClient, ae_admins: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed()
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    assert not shorts_review.enabled()
    off = (await client.get("/v1/ae/shorts-review", headers=OWNER)).json()
    assert off == {"off": True, "card": "shorts_review"}
    assert (await client.get(f"/v1/ae/shorts-review/{VIDEO}", headers=OWNER)).json()["off"] is True
    part = await client.get(f"/v1/ae/shorts-review/{VIDEO}/part/0", headers=OWNER)
    assert part.json()["off"] is True
    assert (await client.post("/v1/ae/shorts-review/take", json={}, headers=OWNER)).json() == {}
    for path, body in (
        ("/v1/ae/shorts-review/packet", packet()),
        (f"/v1/ae/shorts-review/{VIDEO}/decide", _body()),
        (f"/v1/ae/shorts-review/{VIDEO}/publish", {"rev": 1}),
    ):
        got = await client.post(path, json=body, headers=OWNER)
        assert got.status_code == 404, path
    assert shorts_review.detail(VIDEO)["rev"] == 1


# ── the Streams site ─────────────────────────────────────────────────────────


def _member() -> dict[str, str]:
    return cookie(session_for())


async def test_a_member_reads_ae_streams_and_gets_404_for_hc(
    web: httpx.AsyncClient, site: dict[str, Any]
) -> None:
    seed()
    put_media(VIDEO, "c08", "stills", STILLS)
    shorts_review.put_packet(raw(packet(HC_VIDEO, "hc")), NOW)
    listing = await web.get(f"{ss.PREFIX}/api/shorts", headers=_member())
    assert listing.status_code == 200
    assert [s["video"] for s in listing.json()["streams"]] == [VIDEO]  # never the HC one
    one = await web.get(f"{ss.PREFIX}/api/shorts/{VIDEO}", headers=_member())
    assert one.status_code == 200 and one.json()["rev"] == 1
    for path in (
        f"/api/shorts/{HC_VIDEO}",
        f"/api/shorts/{HC_VIDEO}/c08/preview.mp4",
        f"/api/shorts/{HC_VIDEO}/c08/stills.png",
        "/api/shorts/unknownvideo",
        f"/api/shorts/{VIDEO}/c08/other.bin",
        f"/api/shorts/{VIDEO}/zzz/stills.png",
        f"/api/shorts/{VIDEO}/c09/stills.png",  # held by no one
        f"/api/shorts/{VIDEO}/..%2F..%2Fx/stills.png",
    ):
        got = await web.get(f"{ss.PREFIX}{path}", headers=_member())
        assert got.status_code == 404, path
    sent = {
        "decide": _body(),
        "publish": {"rev": 1},
        "fix": {"rev": 1, "fix": {"cid": "c08", "op": "row", "row": 1, "name": "reid"}},
    }
    for name, body in sent.items():
        got = await web.post(
            f"{ss.PREFIX}/api/shorts/{HC_VIDEO}/{name}",
            json=body,
            headers=write_headers(session_for()),
        )
        assert got.status_code == 404, name
    assert shorts_review.detail(HC_VIDEO)["rev"] == 1


async def test_nothing_is_served_to_a_stranger_or_a_bearer(
    web: httpx.AsyncClient, site: dict[str, Any]
) -> None:
    seed()
    put_media(VIDEO, "c08", "stills", STILLS)
    for path in ("/api/shorts", f"/api/shorts/{VIDEO}", f"/api/shorts/{VIDEO}/c08/stills.png"):
        assert (await web.get(f"{ss.PREFIX}{path}")).status_code == 401
        got = await web.get(
            f"{ss.PREFIX}{path}", headers={**_member(), "Authorization": "Bearer x"}
        )
        assert got.status_code == 401


async def test_the_preview_answers_range_requests_with_the_right_bytes(
    web: httpx.AsyncClient, site: dict[str, Any]
) -> None:
    seed()
    put_media(VIDEO, "c08", "preview", PREVIEW)
    url = f"{ss.PREFIX}/api/shorts/{VIDEO}/c08/preview.mp4"
    whole = await web.get(url, headers=_member())
    assert whole.status_code == 200 and whole.content == PREVIEW
    assert (
        whole.headers["accept-ranges"] == "bytes" and whole.headers["content-type"] == "video/mp4"
    )
    assert "media-src 'self'" in whole.headers["content-security-policy"]
    size = len(PREVIEW)
    cases = {
        "bytes=0-99": (0, 99),
        "bytes=1000-": (1000, size - 1),
        "bytes=-50": (size - 50, size - 1),
        f"bytes=10-{size + 500}": (10, size - 1),
    }
    for header, (first, last) in cases.items():
        got = await web.get(url, headers={**_member(), "Range": header})
        assert got.status_code == 206, header
        assert got.content == PREVIEW[first : last + 1]
        assert got.headers["content-range"] == f"bytes {first}-{last}/{size}"
        assert got.headers["content-length"] == str(last - first + 1)
    for header in (f"bytes={size}-", "bytes=5-2", "bytes=-0", "bytes=-"):
        got = await web.get(url, headers={**_member(), "Range": header})
        assert got.status_code == 416, header
        assert got.headers["content-range"] == f"bytes */{size}"
    odd = await web.get(url, headers={**_member(), "Range": "bytes=0-1,5-9"})
    assert odd.status_code == 200 and odd.content == PREVIEW  # several ranges: the whole file
    still = await web.get(f"{ss.PREFIX}/api/shorts/{VIDEO}/c08/stills.png", headers=_member())
    assert still.status_code == 404  # never uploaded


async def test_a_member_saves_publishes_and_fixes_as_steve_behind_the_write_guard(
    web: httpx.AsyncClient, site: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    seed()
    token = session_for()
    base = f"{ss.PREFIX}/api/shorts/{VIDEO}"
    rev = 1
    for choice in (
        {"clip": "c08", "approved": True},
        {"clip": "c08", "title": "Rules Can Handcuff Models"},
        {"clip": "c08", "speakers_ok": True},
    ):
        got = await web.post(
            f"{base}/decide", json={"rev": rev, "set": choice}, headers=write_headers(token)
        )
        assert got.status_code == 200, got.text
        rev = got.json()["rev"]
    held = shorts_review.detail(VIDEO)
    assert {h["by"] for h in held["history"][-3:]} == {STEVE}
    stale = await web.post(
        f"{base}/decide", json={"rev": 1, "set": {"host": "steve"}}, headers=write_headers(token)
    )
    assert stale.status_code == 409 and stale.json()["state"]["rev"] == rev
    bad = await web.post(
        f"{base}/publish", json={"rev": rev, "date": "nope"}, headers=write_headers(token)
    )
    assert bad.status_code == 400
    refused = await web.post(
        f"{base}/publish", json={"rev": rev, "date": "2020-01-01"}, headers=write_headers(token)
    )
    assert (
        refused.status_code == 400
        and "date must be tomorrow" in refused.json()["error"]["message"]
    )
    done = await web.post(
        f"{base}/publish",
        json={"rev": rev, "date": FUTURE, "retry": ["c08"]},
        headers=write_headers(token),
    )
    assert done.status_code == 200, done.text
    assert shorts_review.take(NOW)["by"] == STEVE
    again = await web.post(f"{base}/publish", json={"rev": rev + 1}, headers=write_headers(token))
    assert again.status_code == 409
    fixed = await web.post(
        f"{base}/fix",
        json={"rev": rev + 1, "fix": {"cid": "c09", "op": "banner", "a": "ONE", "b": "TWO"}},
        headers=write_headers(token),
    )
    assert fixed.status_code == 409  # the publish job is still open
    junk = await web.post(
        f"{base}/fix", json={"rev": 1, "fix": {"op": "row"}}, headers=write_headers(token)
    )
    assert junk.status_code == 400
    assert any("shorts write by" in r.message and STEVE in r.message for r in caplog.records)


@pytest.mark.parametrize(
    ("over", "status"),
    [
        ({"Origin": "https://evil.test"}, 403),
        ({"Origin": None}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"X-AE-Streams": None}, 403),
        ({"Content-Type": "text/plain"}, 415),
    ],
)
async def test_each_shorts_write_check_alone_refuses(
    web: httpx.AsyncClient, site: dict[str, Any], over: dict[str, str | None], status: int
) -> None:
    seed()
    for name in ("decide", "publish", "fix"):
        got = await web.post(
            f"{ss.PREFIX}/api/shorts/{VIDEO}/{name}",
            content=json.dumps(_body()),
            headers=write_headers(session_for(), **over),
        )
        assert got.status_code == status, (name, got.text)
    assert shorts_review.detail(VIDEO)["rev"] == 1


async def test_shorts_write_bodies_are_checked_and_capped(
    web: httpx.AsyncClient, site: dict[str, Any]
) -> None:
    seed()
    heads = write_headers(session_for())
    url = f"{ss.PREFIX}/api/shorts/{VIDEO}/decide"
    big = await web.post(
        url,
        content=json.dumps({"rev": 1, "set": {"comment": {"text": "x" * 30_000}}}),
        headers=heads,
    )
    assert big.status_code == 413
    for content in (
        "{nope",
        "[1]",
        json.dumps({"set": {}}),
        json.dumps({"rev": "1", "set": {}}),
        json.dumps({"rev": 1, "set": {}, "by": "reid"}),
        json.dumps({"rev": 1, "set": "x"}),
    ):
        got = await web.post(url, content=content, headers=heads)
        assert got.status_code == 400, content
    # The caller cannot choose who they are: `by` is not a field at all.
    assert shorts_review.detail(VIDEO)["history"][-1]["by"] == "box"


async def test_the_site_is_off_with_the_card_off(
    web: httpx.AsyncClient, site: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed()
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    assert (await web.get(f"{ss.PREFIX}/api/shorts", headers=_member())).status_code == 404
    got = await web.post(
        f"{ss.PREFIX}/api/shorts/{VIDEO}/decide",
        json=_body(),
        headers=write_headers(session_for()),
    )
    assert got.status_code == 404


async def test_each_member_is_recorded_by_their_own_login_never_as_reid(
    web: httpx.AsyncClient, site: dict[str, Any]
) -> None:
    seed()
    token = session_for("reid@example.com")
    got = await web.post(
        f"{ss.PREFIX}/api/shorts/{VIDEO}/decide",
        json={"rev": 1, "set": {"host": "reid"}},
        headers=write_headers(token),
    )
    assert got.status_code == 200
    assert shorts_review.detail(VIDEO)["history"][-1]["by"] == "reid@example.com"
    assert HOST and REID_OID


# ── the relay ────────────────────────────────────────────────────────────────


def _folder(tmp_path: Path, data: dict[str, Any] | None = None) -> Path:
    folder = tmp_path / "out"
    folder.mkdir()
    (folder / "review-packet.json").write_bytes(raw(data or packet()))
    for cid in ("c08", "c09"):
        (folder / f"{cid}-preview.mp4").write_bytes(PREVIEW)
        (folder / f"{cid}-stills.png").write_bytes(STILLS)
    return folder


class Server:
    """The relay's server, in process: every call goes to the real routes' store functions."""

    def __init__(self, status: int = 200) -> None:
        self.calls: list[tuple[str, int]] = []
        self.status = status

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1/ae/shorts-review/")
        body = request.content
        self.calls.append((path, len(body)))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "stale"}})
        try:
            if path == "packet":
                return httpx.Response(200, json=shorts_review.put_packet(body, NOW))
            if path == "media":
                return httpx.Response(
                    200,
                    json=shorts_review.put_media(
                        shorts_review.MediaIn.model_validate_json(body), NOW
                    ),
                )
            if path == "take":
                return httpx.Response(200, json=shorts_review.take(NOW))
            if path == "finish":
                return httpx.Response(
                    200,
                    json=shorts_review.finish(
                        shorts_review.FinishIn.model_validate_json(body), NOW
                    ),
                )
        except shorts_review.ShortsError as exc:
            return httpx.Response(exc.status, json={"error": {"message": exc.message}})
        return httpx.Response(404)


async def test_put_packet_sends_the_packet_then_each_missing_file_in_small_parts(
    tmp_path: Path,
) -> None:
    folder = _folder(tmp_path)
    server = Server()
    out = io.StringIO()
    code = await shorts_relay.run_put_packet(
        folder, SETTINGS, transport=httpx.MockTransport(server), out=out
    )
    assert code == 0 and json.loads(out.getvalue()) == {"ok": True, "sent": 4, "skipped": 0}
    assert server.calls[0][0] == "packet"
    sizes = [n for path, n in server.calls if path == "media"]
    assert len(sizes) == 4 and max(sizes) < 1_000_000
    again = io.StringIO()
    server.calls.clear()
    code = await shorts_relay.run_put_packet(
        folder, SETTINGS, transport=httpx.MockTransport(server), out=again
    )
    assert json.loads(again.getvalue()) == {"ok": True, "sent": 0, "skipped": 4}
    assert [c[0] for c in server.calls] == ["packet"]
    assert "secret-token-3" not in again.getvalue()


async def test_put_packet_sends_a_big_file_in_parts_of_at_most_512_kb(tmp_path: Path) -> None:
    big = b"\x00\x00\x00\x18ftypmp42" + b"v" * (1_300_000)
    data = packet(
        clips=[clip("c08", preview={"file": "c08-preview.mp4", "sha256": sha(big)}, stills=None)]
    )
    folder = tmp_path / "out"
    folder.mkdir()
    (folder / "review-packet.json").write_bytes(raw(data))
    (folder / "c08-preview.mp4").write_bytes(big)
    server = Server()
    code = await shorts_relay.run_put_packet(
        folder, SETTINGS, transport=httpx.MockTransport(server), out=io.StringIO()
    )
    assert code == 0
    assert [p for p, _ in server.calls].count("media") == 3
    assert (await _held_bytes()) == big


async def _held_bytes() -> bytes:
    path = shorts_review.store().media_path(VIDEO, "c08", "preview")
    return path.read_bytes()


async def test_put_packet_refuses_a_file_that_is_missing_wrong_or_outside_the_folder(
    tmp_path: Path,
) -> None:
    folder = _folder(tmp_path)
    (folder / "c09-stills.png").unlink()
    out = io.StringIO()
    server = Server()
    assert (
        await shorts_relay.run_put_packet(
            folder, SETTINGS, transport=httpx.MockTransport(server), out=out
        )
        == 1
    )
    assert "c09-stills.png" in out.getvalue() and server.calls == []
    (folder / "c09-stills.png").write_bytes(b"\x89PNG\r\n\x1a\nother")
    out = io.StringIO()
    code = await shorts_relay.run_put_packet(
        folder, SETTINGS, transport=httpx.MockTransport(server), out=out
    )
    assert code == 1 and "sha256" in out.getvalue()
    out = io.StringIO()
    assert await shorts_relay.run_put_packet(tmp_path / "none", SETTINGS, out=out) == 1


async def test_take_and_finish_print_one_line_and_exit_3_on_a_stale_run(tmp_path: Path) -> None:
    seed()
    publish(ready())
    server = Server()
    transport = httpx.MockTransport(server)
    out = io.StringIO()
    assert await shorts_relay.run_take(SETTINGS, transport=transport, out=out) == 0
    job = json.loads(out.getvalue())
    assert job["kind"] == "publish" and len(out.getvalue().splitlines()) == 1
    out = io.StringIO()
    stdin = io.StringIO(json.dumps({"reply": "done", "done": True, "clips": {}, "extra": 1}))
    code = await shorts_relay.run_finish(
        job["id"], job["run"], None, SETTINGS, stdin=stdin, transport=transport, out=out
    )
    assert code == 0 and json.loads(out.getvalue()) == {"ok": True}
    out = io.StringIO()
    code = await shorts_relay.run_finish(
        job["id"], job["run"], None, SETTINGS, stdin=io.StringIO(""), transport=transport, out=out
    )
    assert code == 3 and "409" in out.getvalue()
    out = io.StringIO()
    assert await shorts_relay.run_finish("bad", job["run"], None, SETTINGS, out=out) == 2
    assert (
        await shorts_relay.run_finish(
            job["id"], job["run"], None, SETTINGS, stdin=io.StringIO("[1]"), out=out
        )
        == 2
    )
    out = io.StringIO()
    stale = httpx.MockTransport(Server(409))
    code = await shorts_relay.run_finish(
        job["id"], job["run"], "boom", SETTINGS, stdin=io.StringIO(""), transport=stale, out=out
    )
    assert code == 3


async def test_an_error_finish_sends_the_clipped_error_and_status_is_bounded() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)
    out = io.StringIO()
    code = await shorts_relay.run_finish(
        "j_" + "a" * 16,
        "r_" + "b" * 16,
        "e" * 5000,
        SETTINGS,
        stdin=io.StringIO(""),
        transport=transport,
        out=out,
    )
    assert code == 0 and seen[0]["ok"] is False and len(seen[0]["error"]) == 2000
    assert (
        await shorts_relay.run_status(VIDEO, "archived", SETTINGS, transport=transport, out=out)
        == 0
    )
    assert seen[-1] == {"video": VIDEO, "text": "archived"}
    assert (
        await shorts_relay.run_status(VIDEO, "x" * 2001, SETTINGS, transport=transport, out=out)
        == 2
    )
    assert await shorts_relay.run_status("no", "x", SETTINGS, transport=transport, out=out) == 2


def test_the_cli_refuses_an_unusable_finish() -> None:
    with pytest.raises(SystemExit):
        shorts_relay.main(["finish", "j_" + "a" * 16, "r_" + "b" * 16])
    with pytest.raises(SystemExit):
        shorts_relay.main(["status", VIDEO])


# ── fix round 1 (2026-12-19) ─────────────────────────────────────────────────


def _redrawn(cid: str = "c08") -> bytes:
    data = packet()
    for item in data["clips"]:
        if item["cid"] == cid:
            item["preview"]["sha256"] = sha(b"redrawn " + cid.encode())
    return raw(data)


def test_a_redrawn_preview_cancels_a_queued_publish_with_a_reason_the_page_shows() -> None:
    seed()
    publish(ready())
    assert shorts_review.detail(VIDEO)["state"] == "queued"
    shorts_review.put_packet(_redrawn(), NOW)
    held = shorts_review.detail(VIDEO)
    assert held["jobs"][0]["state"] == "cancelled"
    assert held["jobs"][0]["error"] == (
        "Short c08 was redrawn; confirm Who speaks and publish again"
    )
    assert (
        held["state"] == "reviewing" and held["decisions"]["clips"]["c08"]["speakers_ok"] is False
    )
    assert held["last_reply"] == held["jobs"][0]["error"]
    assert shorts_review.take(NOW) == {}  # nothing stale is handed out
    rev = shorts_review.decide(
        VIDEO, held["rev"], {"clip": "c08", "speakers_ok": True}, "r", now=NOW
    )
    assert publish(rev["rev"])["ok"]  # a new job may follow the cancelled one


def test_a_redraw_after_the_box_took_the_job_leaves_it_to_the_box() -> None:
    seed()
    publish(ready())
    job = shorts_review.take(NOW)
    shorts_review.put_packet(_redrawn(), NOW)
    held = shorts_review.detail(VIDEO)
    assert held["jobs"][0]["state"] == "claimed" and held["state"] == "publishing"
    shorts_review.finish(shorts_review.FinishIn(id=job["id"], run=job["run"], ok=True), NOW)


def test_a_packet_that_keeps_every_preview_cancels_nothing() -> None:
    seed()
    publish(ready())
    again = packet()
    again["title"] = "A different stream title"
    shorts_review.put_packet(raw(again), NOW)
    assert shorts_review.detail(VIDEO)["jobs"][0]["state"] == "queued"


def test_the_box_titles_pass_and_its_small_words_and_links_are_the_servers() -> None:
    for title in ("Building Agents with Omnigent", "Work with Python3", "Why x86 Chips Win"):
        assert shorts_review.title_problems(title) == [], title
    assert shorts_review.title_case_problems("Things to Do in") == ["in"]  # last word is forced
    assert shorts_review.title_case_problems("Agents: the Plan") == ["the"]  # after a colon
    assert shorts_review.title_case_problems("Fabric Vs Databricks") == []
    assert shorts_review.title_case_problems("Fabric from Databricks over Spark") == []
    for linked in ("Visit Example.com Now", "See Bit.ly Now", "Go to Site.dev Now"):
        assert "has a link" in " ".join(shorts_review.title_problems(linked)), linked
    for plain in ("Watch It Here", "Why Be Brave Today", "Visit Goo.gl Now", "Watch Youtu.be Now"):
        assert "has a link" not in " ".join(shorts_review.title_problems(plain)), plain


def test_a_clip_on_youtube_counts_as_uploaded_not_approved_so_the_rest_can_retry() -> None:
    seed()
    rev = ready()
    for choice in (
        {"clip": "c09", "approved": True},
        {"clip": "c09", "title": "Another Fine Title"},
        {"clip": "c09", "speakers_ok": True},
    ):
        rev = shorts_review.decide(VIDEO, rev, choice, "reid", now=NOW)["rev"]
    publish(rev)
    job = shorts_review.take(NOW)
    assert set(job["decisions"]["clips"]) == {"c08", "c09"}
    shorts_review.finish(
        shorts_review.FinishIn(
            id=job["id"], run=job["run"], ok=True, clips={"c08": {"youtube_id": "abcdef12345"}}
        ),
        NOW,
    )
    held = shorts_review.detail(VIDEO)
    assert held["uploaded"] == ["c08"] and held["approved"] == 1
    assert "retry c08 is not an approved clip" in refusal(held["rev"], retry=["c08"])
    publish(held["rev"], retry=["c09"])
    again = shorts_review.take(NOW)
    assert set(again["decisions"]["clips"]) == {"c09"}  # the box never sees c08 as approved


def test_uploaded_clips_do_not_count_against_the_cap_of_six() -> None:
    clips = [clip(f"c{n:02d}") for n in range(1, 9)]
    clips[0]["youtube_id"] = "abcdef12345"
    shorts_review.put_packet(raw(packet(clips=clips)), NOW)

    def force(state: dict[str, Any]) -> None:
        decisions = state["streams"][VIDEO]["decisions"]["clips"]
        for c in clips:
            decisions[c["cid"]] = {"approved": True, "title": "Fine Title", "speakers_ok": True}

    shorts_review.store().mutate(force, now=NOW)
    assert shorts_review.detail(VIDEO)["approved"] == 7
    stream = shorts_review.store().read()["streams"][VIDEO]
    assert "7 clips are approved" in " ".join(
        shorts_review.publish_problems(stream, None, [], NOW)
    )
    stream["packet"]["clips"][1]["youtube_id"] = "bbbbbbbbbbb"
    assert shorts_review.publish_problems(stream, None, [], NOW) == []


def test_a_replacement_is_served_whole_with_the_headers_it_was_recorded_under(rv: Path) -> None:
    seed()
    put_media(VIDEO, "c08", "preview", PREVIEW)
    handle, meta = shorts_review.store().open_media(VIDEO, "c08", "preview", "ae")
    new = b"\x00\x00\x00\x18ftypmp42" + b"new bytes " * 500
    data = packet()
    data["clips"][0]["preview"]["sha256"] = sha(new)
    shorts_review.put_packet(raw(data), NOW)
    put_media(VIDEO, "c08", "preview", new)
    with handle:  # opened before the swap: still the old file, still described by its own meta
        assert meta["sha256"] == sha(PREVIEW) and meta["size"] == len(PREVIEW)
        assert handle.read() == PREVIEW
    after, meta2 = shorts_review.store().open_media(VIDEO, "c08", "preview", "ae")
    with after:
        assert meta2["sha256"] == sha(new) and after.read() == new
    with pytest.raises(shorts_review.ShortsError):
        shorts_review.store().open_media(VIDEO, "c08", "preview", "hc")


def test_a_member_is_recorded_by_login_in_a_short_safe_charset() -> None:
    assert ss.shorts_by("Steve@Example.com") == "steve@example.com"
    assert ss.shorts_by('a b\n{"x"}/..') == "a_b___x___.."
    assert len(ss.shorts_by("x" * 300)) == 64
    assert ss.shorts_by(None) == "member" and ss.shorts_by("") == "member"


async def test_a_forged_video_segment_never_reaches_the_log_and_is_404(
    web: httpx.AsyncClient, site: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    seed()
    for video in ("x%0Aforged%20line", "..%2F..", "no", VIDEO + "%0A"):
        got = await web.post(
            f"{ss.PREFIX}/api/shorts/{video}/decide",
            json=_body(),
            headers=write_headers(session_for()),
        )
        assert got.status_code in (404, 400), video
    assert all("\n" not in r.getMessage() for r in caplog.records)
    assert not any("forged" in r.getMessage() for r in caplog.records)


async def test_a_huge_or_malformed_range_is_416_never_500(
    web: httpx.AsyncClient, site: dict[str, Any]
) -> None:
    seed()
    put_media(VIDEO, "c08", "preview", PREVIEW)
    url = f"{ss.PREFIX}/api/shorts/{VIDEO}/c08/preview.mp4"
    for header in ("bytes=" + "9" * 5000 + "-", "bytes=0-" + "9" * 5000, "bytes=-" + "1" * 5000):
        got = await web.get(url, headers={**_member(), "Range": header})
        assert got.status_code == 416, header[:20]


async def test_a_rev_of_true_is_refused_on_both_sides(
    web: httpx.AsyncClient, client: httpx.AsyncClient, site: dict[str, Any], ae_admins: set[str]
) -> None:
    seed()
    got = await web.post(
        f"{ss.PREFIX}/api/shorts/{VIDEO}/decide",
        json={"rev": True, "set": {"host": "reid"}},
        headers=write_headers(session_for()),
    )
    assert got.status_code == 400
    admin = await client.post(
        f"/v1/ae/shorts-review/{VIDEO}/decide",
        json={"rev": True, "set": {"host": "reid"}},
        headers=OWNER,
    )
    assert admin.status_code == 422
    with pytest.raises(shorts_review.ShortsError) as err:
        shorts_review.decide(VIDEO, True, {"host": "reid"}, "reid", now=NOW)  # type: ignore[arg-type]
    assert err.value.status == 400


async def test_fix_and_retry_only_reach_a_stored_packet_and_its_own_clips(
    web: httpx.AsyncClient, client: httpx.AsyncClient, site: dict[str, Any], ae_admins: set[str]
) -> None:
    seed()
    fix = {"cid": "c08", "op": "row", "row": 1, "name": "reid"}
    nope = {"cid": "c77", "op": "row", "row": 1, "name": "reid"}
    for video, spec in (("Unknown00001", fix), (VIDEO, nope)):
        site_got = await web.post(
            f"{ss.PREFIX}/api/shorts/{video}/fix",
            json={"rev": 1, "fix": spec},
            headers=write_headers(session_for()),
        )
        admin_got = await client.post(
            f"/v1/ae/shorts-review/{video}/fix", json={"rev": 1, "fix": spec}, headers=OWNER
        )
        assert site_got.status_code == 404 and admin_got.status_code == 404, video
    # retry belongs to publish alone, and names only approved clips of the packet
    for path in ("decide", "fix"):
        extra = await web.post(
            f"{ss.PREFIX}/api/shorts/{VIDEO}/{path}",
            json={"rev": 1, "retry": ["c08"], "set": {"host": "reid"}, "fix": fix},
            headers=write_headers(session_for()),
        )
        assert extra.status_code == 400, path
    assert "retry c77 is not an approved clip" in refusal(1, retry=["c77"])
    assert shorts_review.detail(VIDEO)["rev"] == 1 and shorts_review.detail(VIDEO)["jobs"] == []


def test_an_identical_re_put_after_the_media_went_does_not_loop_the_upload(rv: Path) -> None:
    seed()
    put_media(VIDEO, "c08", "stills", STILLS)
    publish(ready())
    job = shorts_review.take(NOW)
    shorts_review.finish(
        shorts_review.FinishIn(id=job["id"], run=job["run"], ok=True, done=True), NOW
    )
    late = NOW + timedelta(days=20)
    shorts_review.set_note(VIDEO, "x", late)  # the sweep drops the media
    assert shorts_review.detail(VIDEO)["media_deleted"] is True
    again = shorts_review.put_packet(raw(packet()), late)
    assert again["need"]  # the box is asked for the files
    assert shorts_review.store().read()["streams"][VIDEO]["done_at"] is None
    put_media(VIDEO, "c08", "stills", STILLS)
    assert (rv / VIDEO / "c08-stills.png").exists()
    second = shorts_review.put_packet(raw(packet()), late)  # the next re-put
    assert {(n["cid"], n["kind"]) for n in second["need"]} == {
        ("c08", "preview"),
        ("c09", "preview"),
        ("c09", "stills"),
    }
    assert (rv / VIDEO / "c08-stills.png").exists()  # nothing swept it again
