"""The Social card's collaborator reminder: the match, the steps, the media store (2026-11-29)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from ae_omni_policies import social, social_relay

NOW = datetime(2026, 11, 11, 20, 0, tzinfo=UTC)
SHORT = "aaaaaaaaaaa"
FULL = "bbbbbbbbbbb"
URL = "https://example-my.sharepoint.com/personal/x/Documents/short.mp4"


def _item(vid: str, kind: str, title: str, days: int = 2) -> dict[str, Any]:
    return {
        "video_id": vid,
        "title": title,
        "kind": kind,
        "privacy": "public",
        "public_at": (NOW + timedelta(days=days)).isoformat(),
        "live_state": "none",
        "duration_s": 60,
        "url": "",
    }


def _state(items: list[dict[str, Any]], words: list[str], page: str = "Example Page") -> Any:
    state = social.State()
    state.start_at = NOW - timedelta(days=100)
    social.apply_rules(state, social.RulesPatch(collab_page=page, collab_words=words))
    body = {
        "read_at": NOW.isoformat(),
        "channels": {
            "ae": {"ok": True, "error": None, "items": items},
            "hc": {"ok": True, "error": None, "items": []},
        },
    }
    social.apply_uploads(state, social.UploadsPost.model_validate(body))
    return social.plan(state, NOW)


def _slot(state: social.State, kind: str, platform: str = "linkedin") -> social.Slot:
    return next(s for s in state.slots.values() if s.kind == kind and s.platform == platform)


def _match(kind: str, title: str, words: list[str], page: str = "Example Page") -> str | None:
    state = _state([_item(SHORT, kind, title)], words, page)
    slot = next(s for s in state.slots.values() if s.anchor == SHORT and s.platform == "linkedin")
    return social.collab_match(state.rules, slot, social._anchor_item(state, slot))


@pytest.mark.parametrize(
    ("title", "words", "found"),
    [
        ("All about Widgets today", ["widgets"], "widgets"),
        ("WIDGETS", ["Widgets"], "Widgets"),
        ("The widget's story", ["widget"], "widget"),
        ("Widgets everywhere", ["widget"], None),
        ("widgetsxyz", ["widgets"], None),
        ("A data  lake  tour", ["data lake"], "data lake"),
        ("A datalake tour", ["data lake"], None),
        ("Fullwidth ＷＩＤＧＥＴＳ", ["widgets"], "widgets"),
        ("Plain title", ["widgets", "plain"], "plain"),
        ("Regex a.c", ["a.c"], "a.c"),
        ("Regex abc", ["a.c"], None),
    ],
)
def test_collab_match_table(title: str, words: list[str], found: str | None) -> None:
    assert _match("short", title, words) == found


def test_collab_match_is_off_without_a_page_or_words_and_for_other_posts() -> None:
    assert _match("short", "Widgets", ["widgets"], page="") is None
    assert _match("short", "Widgets", []) is None
    state = _state([_item(SHORT, "short", "Widgets"), _item(FULL, "long", "Widgets")], ["widgets"])
    assert social.collab_match(state.rules, _slot(state, "short"), None) is None
    anchor = social._anchor_item(state, _slot(state, "short"))
    due = NOW + timedelta(days=1)
    for kind, platform in (
        ("tool", "linkedin"),
        ("expert", "linkedin"),
        ("short", "yt_community"),
    ):
        other = social.Slot(id="x-slot-1", kind=kind, platform=platform, due=due)
        assert social.collab_match(state.rules, other, anchor) is None
    community = social.Slot(id="x-slot-2", kind="community", platform="yt_community", due=due)
    assert social.collab_match(state.rules, community, anchor) is None


def test_rules_trim_dedupe_and_cap() -> None:
    rules = social.Rules(
        collab_page="  Example Page ", collab_words=[" a  b ", "A B", "", "  ", "c", "C"]
    )
    assert rules.collab_page == "Example Page"
    assert rules.collab_words == ["a b", "c"]
    with pytest.raises(ValidationError):
        social.Rules(collab_words=["x" * 41])
    # The cap counts after cleaning: 20 distinct words plus empties and a duplicate pass.
    twenty = [f"w{n}" for n in range(20)]
    assert social.Rules(collab_words=[*twenty, "", "W0"]).collab_words == twenty
    with pytest.raises(ValidationError):
        social.Rules(collab_words=[f"w{n}" for n in range(21)])
    with pytest.raises(ValidationError):
        social.Rules(collab_page="p" * 101)
    with pytest.raises(ValidationError):
        social.RulesPatch(collab_pages="x")  # type: ignore[call-arg]


def test_a_row_has_collab_only_on_a_match_and_a_short_gains_the_video_label() -> None:
    state = _state(
        [
            _item(SHORT, "short", "Widgets"),
            _item(FULL, "long", "Widgets"),
            _item("ccccccccccc", "long", "Other"),
        ],
        ["widgets"],
    )
    short = social._slot_row(state, _slot(state, "short"), NOW)
    assert short["collab"] == {"page": "Example Page", "short": True, "word": "widgets"}
    assert short["visual_label"] == "video_file"
    long = social._slot_row(
        state,
        next(s for s in state.slots.values() if s.anchor == FULL and s.platform == "linkedin"),
        NOW,
    )
    assert long["collab"]["short"] is False and "visual_label" not in long
    other = social._slot_row(
        state,
        next(
            s
            for s in state.slots.values()
            if s.anchor == "ccccccccccc" and s.platform == "linkedin"
        ),
        NOW,
    )
    assert "collab" not in other and "collab_steps" not in other


def test_steps_per_kind_comment_text_and_link_flag() -> None:
    state = _state([_item(SHORT, "short", "Widgets"), _item(FULL, "long", "Widgets")], ["widgets"])
    long_slot = next(
        s for s in state.slots.values() if s.anchor == FULL and s.platform == "linkedin"
    )
    long = social.slot_detail(state, long_slot.id)["collab_steps"]
    assert long == {
        "page": "Example Page",
        "word": "widgets",
        "video": None,
        "first_comment": None,
        "draft_has_link": False,
    }
    short_slot = _slot(state, "short")
    steps = social.slot_detail(state, short_slot.id)["collab_steps"]
    assert steps["video"] == {"name": None, "url": None}
    assert steps["first_comment"] == {
        "text": f"Watch on YouTube: https://www.youtube.com/shorts/{SHORT}",
        "full": False,
    }
    body = social.MediaPost.model_validate(
        {
            "items": [
                {
                    "video_id": SHORT,
                    "full_video_id": FULL,
                    "li_file_name": "a.mp4",
                    "li_file_url": URL,
                }
            ]
        }
    )
    social.apply_media(state, body, NOW)
    state.drafts[short_slot.id] = social.Draft(text="See https://youtu.be/x", at=NOW)
    steps = social.slot_detail(state, short_slot.id)["collab_steps"]
    assert steps["video"] == {"name": "a.mp4", "url": URL}
    assert steps["first_comment"] == {
        "text": f"Short: https://www.youtube.com/shorts/{SHORT}\nFull video: https://youtu.be/{FULL}",
        "full": True,
    }
    assert steps["draft_has_link"] is True


def test_first_comment_has_both_links_when_the_short_left_the_uploads() -> None:
    state = _state([_item(SHORT, "short", "Widgets"), _item(FULL, "long", "Widgets")], ["widgets"])
    short_slot = _slot(state, "short")
    state.media[SHORT] = social.ShortMedia(full_video_id=FULL, at=NOW)
    for reading in state.uploads.values():
        reading.items = [i for i in reading.items if i.video_id != SHORT]
    assert social._anchor_item(state, short_slot) is None
    steps = social._collab_steps(state, short_slot, None, None)
    assert steps["first_comment"] == {
        "text": f"Short: https://www.youtube.com/shorts/{SHORT}\nFull video: https://youtu.be/{FULL}",
        "full": True,
    }


def test_apply_media_ignores_unknown_ids_overwrites_and_keeps_on_null() -> None:
    state = _state([_item(SHORT, "short", "Widgets"), _item(FULL, "long", "Widgets")], ["widgets"])

    def post(**fields: Any) -> dict[str, list[str]]:
        body = social.MediaPost.model_validate({"items": [{"video_id": SHORT, **fields}]})
        return social.apply_media(state, body, NOW)

    assert post(full_video_id=FULL, li_file_url=URL) == {"saved": [SHORT], "ignored": []}
    post(li_file_name="b.mp4")
    media = state.media[SHORT]
    assert (media.full_video_id, media.li_file_url, media.li_file_name) == (FULL, URL, "b.mp4")
    post(li_file_name="c.mp4")
    assert state.media[SHORT].li_file_name == "c.mp4"
    other = social.MediaPost.model_validate(
        {"items": [{"video_id": FULL}, {"video_id": "zzzzzzzzzzz"}]}
    )
    assert social.apply_media(state, other, NOW) == {"saved": [], "ignored": [FULL, "zzzzzzzzzzz"]}


@pytest.mark.parametrize(
    "fields",
    [
        {"li_file_url": "https://evil.example.com/x.mp4"},
        {"li_file_url": "http://a.sharepoint.com/x"},
        {"li_file_url": URL + "\n"},
        {"li_file_url": URL + " "},
        {"li_file_url": "https://x.sharepoint.com.example.org/a"},
        {"li_file_name": "a/b.mp4"},
        {"li_file_name": "a\\b.mp4"},
        {"full_video_id": "short"},
        {"extra": 1},
    ],
)
def test_media_validation_refuses_bad_values(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        social.MediaPost.model_validate({"items": [{"video_id": SHORT, **fields}]})
    with pytest.raises(ValidationError):
        social.MediaPost.model_validate({"items": [{"video_id": SHORT}] * 61})


def test_old_state_files_load_and_media_is_pruned_with_its_upload() -> None:
    old = social.State().model_dump(mode="json")
    old.pop("media")
    old["rules"].pop("collab_page")
    old["rules"].pop("collab_words")
    loaded = social.State.model_validate(json.loads(json.dumps(old)))
    assert loaded.media == {} and loaded.rules.collab_words == []
    state = _state([_item(SHORT, "short", "Widgets")], ["widgets"])
    state.media[SHORT] = social.ShortMedia(li_file_url=URL, at=NOW)
    # A record with no matching upload goes only once it is older than the history window, so a
    # partial channel reading cannot drop a stored file link.
    state.media["zzzzzzzzzzz"] = social.ShortMedia(li_file_url=URL, at=NOW)
    state.media["yyyyyyyyyyy"] = social.ShortMedia(
        li_file_url=URL, at=NOW - timedelta(days=social.HISTORY_DAYS + 1)
    )
    assert set(social.plan(state, NOW).media) == {SHORT, "zzzzzzzzzzz"}


def test_a_short_without_a_match_gets_the_video_and_comment_steps_and_keeps_its_picture() -> None:
    state = _state([_item(SHORT, "short", "Plain"), _item(FULL, "long", "Plain")], ["widgets"])
    short_slot = _slot(state, "short")
    state.drafts[short_slot.id] = social.Draft(text="See https://youtu.be/x", at=NOW)
    state.media[SHORT] = social.ShortMedia(full_video_id=FULL, li_file_url=URL, at=NOW)
    detail = social.slot_detail(state, short_slot.id)
    assert "collab" not in detail and "visual_label" not in detail
    assert detail["collab_steps"] == {
        "page": None,
        "word": None,
        "video": {"name": None, "url": URL},
        "first_comment": {
            "text": f"Short: https://www.youtube.com/shorts/{SHORT}\nFull video: https://youtu.be/{FULL}",
            "full": True,
        },
        "draft_has_link": True,
    }
    long_slot = next(
        s for s in state.slots.values() if s.anchor == FULL and s.platform == "linkedin"
    )
    assert "collab_steps" not in social.slot_detail(state, long_slot.id)


@pytest.mark.parametrize(("words", "page"), [([], ""), (["widgets"], "Example Page")])
def test_week_context_lists_needs_media_for_every_linkedin_short(
    words: list[str], page: str
) -> None:
    state = _state([_item(SHORT, "short", "Plain"), _item(FULL, "long", "Plain")], words, page)
    found = social.week_context(state, NOW)["needs_media"]
    assert [(r["id"], r["video_id"]) for r in found] == [(_slot(state, "short").id, SHORT)]
    state.media[SHORT] = social.ShortMedia(full_video_id=FULL, li_file_url=URL, at=NOW)
    assert social.week_context(state, NOW)["needs_media"] == []


def test_week_context_flags_collab_and_lists_needs_media() -> None:
    state = _state([_item(SHORT, "short", "Widgets"), _item(FULL, "long", "Widgets")], ["widgets"])
    page = social.week_context(state, NOW)
    rows = {r["id"]: r for r in page["slots"]}
    short_id = _slot(state, "short").id
    assert rows[short_id]["context"]["collab"] is True
    assert not any("collab" in r["context"] for i, r in rows.items() if i != short_id)
    assert [(r["id"], r["video_id"], r["missing"]) for r in page["needs_media"]] == [
        (short_id, SHORT, ["full_video_id", "li_file"])
    ]
    assert page["needs_media_truncated"] is False
    social.apply_media(
        state,
        social.MediaPost.model_validate({"items": [{"video_id": SHORT, "full_video_id": FULL}]}),
        NOW,
    )
    assert social.week_context(state, NOW)["needs_media"][0]["missing"] == ["li_file"]
    social.apply_media(
        state,
        social.MediaPost.model_validate({"items": [{"video_id": SHORT, "li_file_url": URL}]}),
        NOW,
    )
    assert social.week_context(state, NOW)["needs_media"] == []


def test_sixty_matching_rows_stay_under_the_response_cap() -> None:
    items = [_item(f"{n:011d}", "short", "Widgets " + "T" * 180, days=n % 10) for n in range(300)]
    state = _state(items, ["widgets"], page="P" * 100)
    for item in items:
        # A file link without the full episode id still leaves the Short in needs_media.
        state.media[item["video_id"]] = social.ShortMedia(li_file_url=URL, at=NOW)
    assert len(json.dumps(social.view(state, NOW), ensure_ascii=False)) < social.RESPONSE_CAP
    page = social.week_context(state, NOW)
    assert len(json.dumps(page, ensure_ascii=False)) < social.RESPONSE_CAP
    matching = [
        s
        for s in state.slots.values()
        if s.state == "planned" and s.kind == "short" and s.due <= NOW + timedelta(days=14)
    ]
    assert page["needs_media_truncated"] is True
    assert len(page["needs_media"]) < len(matching)


async def test_put_media_posts_the_file_and_prints_the_answer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import httpx

    from ae_omni_policies import omni

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"saved": [SHORT], "ignored": []})

    file = tmp_path / "media.json"
    file.write_text(json.dumps({"items": [{"video_id": SHORT}]}), encoding="utf-8")
    settings = omni.Settings(server_url="https://omni.test", token="t")
    out = __import__("io").StringIO()
    code = await social_relay.run_put_media(
        file, settings, transport=httpx.MockTransport(handler), out=out
    )
    assert code == 0
    assert seen[0].url.path == "/v1/ae/social/media"
    assert json.loads(out.getvalue()) == {"saved": [SHORT], "ignored": []}
    bad = tmp_path / "bad.json"
    bad.write_text("nope", encoding="utf-8")
    assert await social_relay.run_put_media(bad, settings, out=out) == 1
