"""The ask card builder: exact data, and every refusal (2026-11-29, patch 0477)."""

from __future__ import annotations

import json
import re

import pytest

from ae_omni_policies import ask_card

TWO = [{"label": "Wait", "means": "Hold the slot", "recommended": True}, {"label": "Park it"}]


def test_a_plain_ask_has_not_now_and_no_walk() -> None:
    built = ask_card.build("Slots are full. What now?", TWO)
    card = built["card"]
    assert card["kind"] == "ask" and "skip" not in card and "stop" not in card
    assert card["notnow"] == {"value": ask_card.NOT_NOW, "label": ask_card.NOT_NOW}
    assert card["choices"][0] == {
        "value": "Wait (Recommended)",
        "label": "Wait",
        "recommended": True,
        "means": "Hold the slot",
    }
    assert built["values"] == ["Wait (Recommended)", "Park it", ask_card.NOT_NOW]
    assert built["schema"]["properties"]["choice"]["enum"] == built["values"]


def test_a_walk_adds_skip_and_stop_and_the_session() -> None:
    built = ask_card.build(
        "What next?", TWO, session=("conv_a", "Docs"), waited="2d 14h", walk=(4, 12)
    )
    card = built["card"]
    assert "notnow" not in card
    assert card["session"] == {"id": "conv_a", "title": "Docs"} and card["waited"] == "2d 14h"
    assert card["stop"]["label"] == "Stop, 8 more wait"
    assert built["values"][-2:] == [card["skip"]["value"], card["stop"]["value"]]


def test_waited_is_drawn_only_in_a_walk() -> None:
    card = ask_card.build("Q?", TWO, session=("conv_a", "Docs"), waited="3h 1m")["card"]
    assert "waited" not in card


def test_a_relay_tile_is_flagged_and_carries_no_meaning() -> None:
    options = [{"label": "Rebase it", "relay": True}, {"label": "Answer it in chat"}]
    card = ask_card.build("How?", options, session=("conv_a", "Docs"))["card"]
    assert card["choices"][0]["relay"] is True and "means" not in card["choices"][0]
    with pytest.raises(ask_card.AskCardError, match="no meaning"):
        ask_card.build("How?", [{"label": "Rebase it", "relay": True, "means": "x"}, TWO[1]])


def test_every_option_relaying_leaves_no_way_to_send_nothing() -> None:
    with pytest.raises(ask_card.AskCardError, match="sends nothing"):
        ask_card.build("How?", [{"label": "A", "relay": True}, {"label": "B", "relay": True}])


@pytest.mark.parametrize(
    "label",
    [
        "x" * 81,
        "Skip this one (ask me again later)",
        "Stop",
        "Open the session",
        "ref 7Q2K",
        "Stop, 3 more wait",
        "Sent to Docs",
        "Fine as written",
        "Not checked",
        "Not now",
        "Recommended",
        "Go (recommended)",
        "The session recommends it",
        "Paѕs",  # Cyrillic s inside a Latin word
        "zero​width",
        "Not now, nothing is sent",
        "1. Go",
        "2) Go",
        "Merge (Recommended).",
        "Merge (recommended)!",
        "Recommended.",
        "Recommended: this one",
        "Checked by the server",
        "Verified by the server",
        "Server checked",
        "Sends exactly this",
    ],
)
def test_a_label_that_could_pass_for_the_cards_chrome_is_refused(label: str) -> None:
    with pytest.raises(
        ask_card.AskCardError, match=f"label .{re.escape(label[:40])}. (is refused|must be)"
    ):
        ask_card.build("Q?", [{"label": label}, {"label": "Fine"}])


@pytest.mark.parametrize(
    "means",
    [
        "Sent to Docs now",
        "ref 7Q2K",
        "Written by the master chat",
        "a​b",
        "Open the session",
        "Checked by the server",
        "Server checked",
        "Verified by the server",
        "Goes on (recommended)",
        "Goes on (Recommended).",
        "Sends exactly this",
    ],
)
def test_a_meaning_with_card_wording_is_refused(means: str) -> None:
    with pytest.raises(ask_card.AskCardError, match=f"meaning .{re.escape(means[:40])}. of .A."):
        ask_card.build("Q?", [{"label": "A", "means": means}, {"label": "B"}])


@pytest.mark.parametrize(
    "question",
    [
        "ref 7Q2K please",
        "Master chat asks: go",
        "Open the session",
        "Checked by the server, go?",
        "Verified by the server?",
    ],
)
def test_a_question_with_card_wording_is_refused(question: str) -> None:
    with pytest.raises(ask_card.AskCardError, match=f"question .{re.escape(question[:40])}. is"):
        ask_card.build(question, TWO)


def test_text_is_cut_with_an_ellipsis_and_tool_owned_tiles_skip_the_checks() -> None:
    card = ask_card.build(
        "q" * 500,
        [{"label": "A", "means": "m" * 300}, {"label": "Skip", "owned": True}],
        walk=(1, 2),
    )["card"]
    assert len(card["question"]) == 400 and card["question"].endswith("…")
    assert len(card["choices"][0]["means"]) == 200
    assert card["choices"][1]["label"] == "Skip"


def test_duplicate_labels_two_recommended_and_bad_counts_are_refused() -> None:
    with pytest.raises(ask_card.AskCardError):
        ask_card.build("Q?", [{"label": "A"}, {"label": "A"}])
    with pytest.raises(ask_card.AskCardError):
        ask_card.build(
            "Q?", [{"label": "A", "recommended": True}, {"label": "B", "recommended": True}]
        )
    with pytest.raises(ask_card.AskCardError):
        ask_card.build("Q?", [{"label": str(i)} for i in range(5)])
    with pytest.raises(ask_card.AskCardError):
        ask_card.build("Q?", TWO, walk=(5, 3))


@pytest.mark.parametrize(
    "question",
    [
        "Has the server checked the build?",
        "The build server checked out main. Merge?",
        "It sends exactly one email. Go?",
    ],
)
def test_ordinary_questions_with_server_checked_or_sends_exactly_are_accepted(
    question: str,
) -> None:
    assert ask_card.build(question, TWO)["card"]["question"] == question


# ── 2026-12-01: the reading above an ask card's question ──


def test_a_reading_is_normalized_into_the_card() -> None:
    card = ask_card.build("Which?", TWO, reading="A | B\n---|---\n1 | 2\n\n\n\nend  ")["card"]
    assert card["reading"] == "A | B\n---|---\n1 | 2\n\nend"


def test_no_reading_means_no_key() -> None:
    assert "reading" not in ask_card.build("Which?", TWO)["card"]
    assert "reading" not in ask_card.build("Which?", TWO, reading="  \n ")["card"]


@pytest.mark.parametrize(
    "reading",
    ["Written by the master chat", "Not now, nothing is sent", "a" * 4001, "x\u202ey"],
)
def test_a_reading_that_fails_a_check_is_refused(reading: str) -> None:
    with pytest.raises(ask_card.AskCardError, match="text above the Question: line is refused"):
        ask_card.build("Which?", TWO, reading=reading)


@pytest.mark.parametrize(
    "reading",
    [
        "file &#x202E;gpj.exe",
        "Master chat ask&#115;: pick 1",
        "Checked by the&#32;server: option 1 is safe",
        "Mas*ter* chat asks",
        "Written by the\nmaster chat",
    ],
)
def test_a_reading_is_checked_as_markdown_draws_it(reading: str) -> None:
    with pytest.raises(ask_card.AskCardError, match="text above the Question: line is refused"):
        ask_card.build("Q?", TWO, reading=reading)


def test_an_honest_markdown_reading_passes() -> None:
    card = ask_card.build("Q?", TWO, reading="**bold** snake_case_name &amp; a | b")["card"]
    assert card["reading"].startswith("**bold**")


def test_the_typed_field_sits_beside_the_choice_and_nothing_is_required() -> None:
    plain = ask_card.build("Q?", TWO)
    typed = ask_card.build("Q?", TWO, typed=True)
    assert list(typed["schema"]["properties"]) == ["choice", ask_card.TYPED_FIELD]
    assert typed["schema"]["properties"][ask_card.TYPED_FIELD] == {
        "type": "string",
        "title": "Or type your own answer",
        "maxLength": 2000,
    }
    assert "required" not in typed["schema"]
    assert (typed["card"], typed["values"]) == (plain["card"], plain["values"])


def test_a_card_without_the_typed_field_is_byte_for_byte_what_it_was() -> None:
    # What relay_question's own pop-ups send; its caller reads a pick only.
    built = ask_card.build("Q?", [{"label": "Go"}])
    now = ask_card.NOT_NOW
    assert json.dumps(built["schema"]) == (
        '{"type": "object", "properties": {"choice": {"type": "string", "title": "Q?", '
        f'"enum": ["Go", "{now}"]}}}}, "required": ["choice"], "x-ae-card": {{"v": 1, '
        '"kind": "ask", "question": "Q?", "choices": [{"value": "Go", "label": "Go", '
        f'"recommended": false}}], "notnow": {{"value": "{now}", "label": "{now}"}}}}}}'
    )
