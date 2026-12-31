"""A typed message tells the chat which question cards are open."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from test_cards import _file

from ae_omni_policies import card_note, cards, chat_pairs, continuation


@pytest.fixture(autouse=True)
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> cards.CardsState:
    monkeypatch.setenv(cards.STATE_FILE_ENV, str(tmp_path / "cards.json"))
    cards.reset_shared()
    card_note._posted.clear()
    return cards.shared_state()


def _request(text: Any = "Use the second one", sid: str = "conv_a") -> dict[str, Any]:
    return {
        "type": "request",
        "data": {"user_content": text, "attachments": []},
        "context": {"conversation_id": sid},
    }


def test_an_unmarked_message_names_this_chats_open_cards_only(state: cards.CardsState) -> None:
    mine = _file(state, "conv_a", text="Which [plan] to buy?")
    done = _file(state, "conv_a", text="Old question?")
    other = _file(state, "conv_b", text="Not here?")
    cards.settle(state, done["id"], answer="yes")
    got = card_note.open_card_note(_request())
    assert got is not None and got["result"] == "ALLOW"
    said = got["data"]["user_content"]
    assert said.startswith(f"Use the second one\n\n{card_note.NOTE_LEAD}")
    assert f'"Which (plan) to buy?" (card id {mine["id"]})' in said
    assert done["id"] not in said and other["id"] not in said
    assert got["data"]["attachments"] == []


def test_a_bare_string_prompt_is_kept_and_a_second_note_is_not_added(
    state: cards.CardsState,
) -> None:
    _file(state, "conv_a")
    got = card_note.open_card_note(_request() | {"data": "hello"})
    assert got is not None and got["data"].startswith("hello\n\n")
    assert card_note.open_card_note(_request() | {"data": got["data"]}) is None


def test_messages_that_answer_nothing_new_abstain(state: cards.CardsState) -> None:
    assert card_note.open_card_note(_request()) is None  # no open card
    card = _file(state, "conv_a")
    answered = cards.answer_text(card, "yes")
    for text in (
        "  ",
        answered,
        f"{answered}\nplus a note",
        cards.dismiss_text(card, "not_needed"),
        continuation.COMPACT_PREP_TEXT,
        "Merge watcher: PR #12 (a/b) merged.",
    ):
        assert card_note.open_card_note(_request(text)) is None, text
    assert card_note.open_card_note(_request() | {"type": "response"}) is None


def test_many_cards_are_capped_and_a_long_question_is_cut(state: cards.CardsState) -> None:
    for n in range(card_note.MAX_CARDS + 2):
        _file(state, "conv_a", text=f"Question {n} " + "x" * 200 + "?")
    said = card_note.open_card_note(_request())["data"]["user_content"]  # type: ignore[index]
    assert said.count("(card id ") == card_note.MAX_CARDS and "and 2 more" in said
    assert "x" * card_note.TEXT_CHARS not in said


def test_a_store_that_cannot_be_read_leaves_the_message(
    state: cards.CardsState, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any, **__: Any) -> Any:
        raise OSError("unreadable")

    monkeypatch.setattr(cards, "session_cards", broken)
    assert card_note.open_card_note(_request()) is None


@pytest.mark.parametrize(
    ("target", "arguments"),
    [
        ("mcp__ae__post_message", {"session_id": "conv_a", "text": "Go with B,\n\nship it"}),
        ("mcp__omnigent__sys_session_send", '{"args": {"input": "Go with B,\\n\\nship it"}}'),
    ],
)
def test_words_another_chat_posts_get_no_note(
    state: cards.CardsState, target: str, arguments: Any
) -> None:
    _file(state, "conv_a")
    call = {"type": "tool_call", "target": target, "data": {"arguments": arguments}}
    assert card_note.open_card_note(call) is None
    assert card_note.open_card_note(_request("Go with B, ship it")) is None
    assert card_note.open_card_note(_request("Go with B")) is not None


def test_the_same_words_from_the_owner_in_another_chat_keep_the_note(
    state: cards.CardsState,
) -> None:
    _file(state, "conv_a")
    arguments = {"session_id": "conv_b", "text": "Yes"}
    card_note.open_card_note(
        {
            "type": "tool_call",
            "target": "mcp__ae__post_message",
            "data": {"arguments": arguments},
        }
    )
    assert card_note.open_card_note(_request("Yes")) is not None


def test_a_free_note_that_followed_a_handoff_gets_no_card_note(
    state: cards.CardsState,
) -> None:
    _file(state, "conv_new")
    said = "Which one did you pick?"
    card_note.open_card_note(
        {
            "type": "tool_call",
            "target": "mcp__ae__post_message",
            "data": {"arguments": {"session_id": "conv_old", "text": said}},
        }
    )
    posted = chat_pairs.with_note("Opener", "conv_b", said)
    assert card_note.open_card_note(_request(posted, "conv_new")) is None
    assert card_note.open_card_note(_request(said, "conv_new")) is not None


def test_a_free_note_from_another_chat_gets_no_card_note(state: cards.CardsState) -> None:
    _file(state, "conv_a")
    said = "Use the second one, please"
    card_note.open_card_note(
        {
            "type": "tool_call",
            "target": "mcp__ae__post_message",
            "data": {"arguments": {"session_id": "conv_a", "text": said}},
            "context": {"conversation_id": "conv_b"},
        }
    )
    posted = chat_pairs.with_note("Opener", "conv_b", said)
    assert card_note.open_card_note(_request(posted)) is None
    assert card_note.open_card_note(_request("Something the owner typed")) is not None
