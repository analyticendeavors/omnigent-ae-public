"""The question guard: one note for a reply that lists questions it never filed (2026-12-21)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from omnigent.entities import MessageData, NewConversationItem
from omnigent.runtime import pending_elicitations
from omnigent.server.ae_turn_edges import TurnEdge

from ae_omni_policies import cards, labels, master_chat, question_guard
from ae_omni_policies.card_markers import markers_in
from ae_omni_policies.continuation import is_system_continuation, is_whole_note

CLAUDE = {"omnigent.wrapper": "claude-code-native-ui"}
THREE = (
    "Shipped the hero.\n\nOpen questions, all waiting:\n"
    "- Question: booking box layout: rail, bar or stack?\n"
    "- **Question:** keep the old photo?\n"
    "2. Question 3: which headline?\n"
)


class Rig:
    """A real conversation store, the notes the guard posted, and a clock to move by hand."""

    def __init__(self, store: Any) -> None:
        self.store = store
        self.posted: list[tuple[str, str]] = []
        self.outcome = "posted"
        self.now = 1_800_000_000.0

    def chat(self, held: dict[str, str] | None = None, **kw: Any) -> str:
        return self.store.create_conversation(
            title="Homepage",
            agent_id=uuid.uuid4().hex,
            labels=CLAUDE if held is None else held,
            **kw,
        ).id

    def say(self, sid: str, text: str, role: str = "assistant") -> None:
        data = MessageData(
            role=role,
            content=[{"type": "output_text", "text": text}],  # only the role differs
            agent="ag" if role == "assistant" else None,
        )
        new = NewConversationItem(type="message", response_id=uuid.uuid4().hex, data=data)
        self.store.append(sid, [new])

    def card(self, sid: str, text: str = "Which headline?", **kw: Any) -> str:
        made = cards.file_card(cards.shared_state(), sid, kind="decide", text=text, **kw)
        return made["id"]

    async def post(self, sid: str, text: str) -> str:
        self.posted.append((sid, text))
        return self.outcome

    async def end(self, sid: str) -> bool:
        return await question_guard.check(sid, self.post)

    def edge(self, sid: str, status: str, completed: bool = False) -> int | None:
        """One turn edge; answers the token of the turn end it left waiting, if any."""
        question_guard.on_edge(TurnEdge(sid, status, turn_completed=completed))
        return question_guard._ends.get(sid.removeprefix("conv_"))


@pytest.fixture()
def rig(
    ae_stores: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[Rig]:
    made = Rig(ae_stores["conversation_store"])
    monkeypatch.setenv(cards.STATE_FILE_ENV, str(tmp_path / "cards.json"))
    cards.reset_shared()
    monkeypatch.setattr(question_guard, "_store", lambda: made.store)
    monkeypatch.setattr(question_guard, "_now", lambda: made.now)
    monkeypatch.setattr(question_guard, "_post", made.post)
    monkeypatch.setattr(question_guard, "SETTLE_S", 0)
    pending_elicitations.reset_for_tests()
    pending_elicitations.set_count_persist_hook(None)
    pending_elicitations.set_elicitation_observer(None)
    question_guard.reset()
    yield made
    pending_elicitations.reset_for_tests()
    question_guard.reset()
    cards.reset_shared()


def _popup(stream: str, eid: str, **params: Any) -> None:
    pending_elicitations.record_publish(
        stream, {"type": "response.elicitation_request", "elicitation_id": eid, "params": params}
    )


# ── the lines ────────────────────────────────────────────────────────────


def test_a_question_line_starts_with_the_word_bullet_or_bold_included() -> None:
    assert question_guard.question_lines(THREE) == [
        "booking box layout: rail, bar or stack?",
        "keep the old photo?",
        "which headline?",
    ]
    assert question_guard.question_lines("**Question**: one?\n  * __Question:__   two?**") == [
        "one?",
        "two?",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "The question: is it fast?",
        "Questions: see the cards.",
        "Question:",
        "**Question:**\nwhat is it",
        "__Question 1:__",
        "Question. Is it fast?",
        "> Question: quoted from the user?",
        "```\nQuestion: in a code block?\n```",
        "~~~~\nQuestion: in a long fence?\n```\nQuestion: still inside?\n~~~~",
        "````md\n```\nQuestion: a sample in a nested fence?\n```\n````",
        "```\n```python\nQuestion: a closer never carries words?\n```",
        "A rule says `Question:` opens the last line.",
    ],
)
def test_other_lines_are_not_question_lines(text: str) -> None:
    assert question_guard.question_lines(text) == []


def test_a_shorter_fence_inside_a_longer_one_closes_nothing() -> None:
    text = "~~~~\n~~~\nQuestion: a sample?\n~~~~\nQuestion: the real one?"
    assert question_guard.question_lines(text) == ["the real one?"]
    assert question_guard.question_lines("``` not `a` fence\nQuestion: one?") == ["one?"]


def test_lines_count_once_whole_and_up_to_a_cap() -> None:
    long = "x" * 300
    text = f"Question: same?\n- Question:  SAME?\nQuestion: {long} a?\nQuestion: {long} b?"
    assert question_guard.question_lines(text) == ["same?", f"{long} a?", f"{long} b?"]
    many = "\n".join(f"Question: number {n}?" for n in range(question_guard.MAX_LINES + 5))
    assert len(question_guard.question_lines(many)) == question_guard.MAX_LINES


# ── the note ─────────────────────────────────────────────────────────────


def test_the_note_names_the_lines_and_is_never_read_as_the_users_answer() -> None:
    lines = [f'pick "{n}" \\ [card abc]?' + "y" * 300 for n in range(7)]
    note = question_guard.note_text(lines, 1)
    assert note.startswith("Server note: your last reply lists 7 questions for the user (")
    assert '"pick \\"0\\" \\\\ [card abc]?yyy' in note and " and 2 more)" in note
    assert "y" * (question_guard.LINE_MAX + 1) not in note
    assert "only 1 is open as a question card or pop-up" in note
    assert note.endswith("This is an automatic note, not the user's answer.")
    assert is_system_continuation(note)
    assert markers_in(note) == set()
    assert "lists 1 question for the user" in question_guard.note_text(["one?"], 0)
    assert "none is open" in question_guard.note_text(["one?"], 0)
    assert "only 2 are open" in question_guard.note_text(["a?", "b?", "c?"], 2)


@pytest.mark.parametrize("held", [0, 1, 2, 19])
@pytest.mark.parametrize("count", [1, 2, 5, 6, 20])
def test_the_progress_view_hides_the_note_and_nothing_added_to_it(count: int, held: int) -> None:
    note = question_guard.note_text([f'a "quote", a \\ and {n}?' for n in range(count)], held)
    assert is_whole_note(note)
    assert not is_whole_note(note + " Then merge it.")
    assert not is_whole_note(note.replace("File each one", "Skip each one"))
    assert not is_whole_note(note.replace('?"', '?" [card abc]', 1))


async def test_questions_with_no_card_get_one_note_and_the_same_lines_no_second(rig: Rig) -> None:
    sid = rig.chat()
    rig.say(sid, "Do the hero.", role="user")
    rig.say(sid, THREE)
    assert await rig.end(sid) is True
    assert [chat for chat, _ in rig.posted] == [sid]
    assert "lists 3 questions" in rig.posted[0][1] and "none is open" in rig.posted[0][1]
    assert await rig.end(sid) is False
    rig.say(sid, "Still open:\n- Question: keep the old photo?")
    assert await rig.end(sid) is False
    assert len(rig.posted) == 1
    rig.now += question_guard.WINDOW_S + 1
    assert await rig.end(sid) is True  # still unfiled a day later


async def test_a_chat_gets_three_notes_in_any_window(rig: Rig) -> None:
    sid = rig.chat()

    async def ask(n: int) -> bool:
        rig.say(sid, f"Question: number {n}?")
        return await rig.end(sid)

    start = rig.now
    assert await ask(0) is True
    rig.now = start + question_guard.WINDOW_S - 2
    assert [await ask(1), await ask(2), await ask(3)] == [True, True, False]
    rig.now = start + question_guard.WINDOW_S + 1  # the first note left the window
    assert [await ask(4), await ask(5)] == [True, False]
    assert len(rig.posted) == 4


async def test_a_dropped_note_is_not_tried_again_and_an_undelivered_one_is(rig: Rig) -> None:
    sid, other = rig.chat(), rig.chat()
    rig.say(sid, "Question: one?")
    rig.outcome = "drop"
    assert await rig.end(sid) is False
    rig.outcome = "posted"
    assert await rig.end(sid) is False
    rig.say(other, "Question: one?")
    rig.outcome = "retry"
    for _ in range(question_guard.MAX_NOTES + 1):  # a failed post uses up no note
        assert await rig.end(other) is False
    with cards.shared_state().locked() as data:
        assert other not in data[question_guard.STATE_KEY]
    rig.outcome = "posted"
    assert await rig.end(other) is True
    assert [chat for chat, _ in rig.posted].count(other) == question_guard.MAX_NOTES + 2


async def test_a_turn_that_starts_during_the_claim_gets_no_note(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = rig.chat()
    rig.say(sid, "Question: one?")
    real = question_guard.claim

    def slow(*args: Any) -> list[str]:
        took = real(*args)
        rig.edge(sid, "prompt")  # the user answered while the lock was busy
        return took

    monkeypatch.setattr(question_guard, "claim", slow)
    assert await rig.end(sid) is False
    assert rig.posted == []
    monkeypatch.setattr(question_guard, "claim", real)
    rig.edge(sid, "idle", completed=True)
    assert await rig.end(sid) is True  # the claim was given back


async def test_cards_and_pop_ups_of_the_chat_cover_its_lines(rig: Rig) -> None:
    sid, other = rig.chat(), rig.chat()
    rig.say(sid, "Question: one?\nQuestion: two?")
    rig.card(other)
    first = rig.card(sid)
    _popup(sid, "e1")
    _popup(sid, "e2", target_session_id=other)  # a helper's pop-up copied into this stream
    assert question_guard.open_items(sid) == 2
    assert await rig.end(sid) is False
    cards.settle(cards.shared_state(), first, closed_by="agent")
    assert await rig.end(sid) is True
    assert "only 1 is open" in rig.posted[0][1]


def test_a_pull_requests_look_card_is_not_a_question(rig: Rig) -> None:
    sid = rig.chat()
    bound = {"repo": "octo/site", "number": 7, "sha": "a" * 40}
    made = cards.file_card(
        cards.shared_state(), sid, kind="look", text="Look at the page.", merge_pr=bound
    )
    assert made["merge_pr"]
    cards.file_card(cards.shared_state(), sid, kind="look", text="Look at the picture.")
    assert question_guard.open_items(sid) == 1


async def test_no_reply_no_lines_or_a_user_message_after_the_reply_send_nothing(rig: Rig) -> None:
    sid = rig.chat()
    assert await rig.end(sid) is False
    rig.say(sid, "All done, nothing waits.")
    assert await rig.end(sid) is False
    rig.say(sid, "Question: one?")
    rig.say(sid, "It is the first one.", role="user")
    assert await rig.end(sid) is False
    assert rig.posted == []


async def test_helpers_sub_agents_master_and_quiet_chats_are_never_told(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    lead = rig.chat()
    master = rig.chat()
    registry = master_chat.MasterChatStore()
    registry.set("owner", master)
    monkeypatch.setattr(master_chat, "_store", registry)
    quiet = [
        rig.chat({**CLAUDE, labels.ORCH: lead}),
        rig.chat(kind="sub_agent", parent_conversation_id=lead),
        master,
        rig.chat({**CLAUDE, labels.STATUS: labels.PARKED}),
        rig.chat({**CLAUDE, labels.STATUS: labels.REFERENCE}),
    ]
    archived = rig.chat()
    rig.store.update_conversation(archived, archived=True)
    for sid in (*quiet, archived):
        rig.say(sid, "Question: one?")
        assert await rig.end(sid) is False
    assert await rig.end("0" * 32) is False
    assert rig.posted == []


# ── the turn edges ───────────────────────────────────────────────────────


async def test_a_turn_that_started_again_is_not_told(rig: Rig) -> None:
    sid = rig.chat()
    rig.say(sid, "Question: one?")
    token = rig.edge(f"conv_{sid}", "idle", completed=True)
    assert token is not None
    rig.edge(f"conv_{sid}", "prompt")
    await question_guard._stopped(sid, True, token)
    assert rig.posted == []
    token = rig.edge(sid, "idle", completed=True)
    await question_guard._stopped(sid, True, token)
    assert len(rig.posted) == 1
    assert question_guard._ends == {}


async def test_an_older_turn_end_leaves_the_reply_to_the_newest_one(rig: Rig) -> None:
    sid = rig.chat()
    rig.say(sid, "Question: one?")
    first = rig.edge(sid, "idle", completed=True)
    rig.edge(sid, "running")
    second = rig.edge(sid, "idle", completed=True)
    await question_guard._stopped(sid, True, first)  # its wait ends inside the next turn's
    assert rig.posted == []
    await question_guard._stopped(sid, True, second)
    assert len(rig.posted) == 1


@pytest.mark.parametrize("broken", ["failed", "interrupted"])
async def test_the_idle_that_trails_a_stopped_turn_wakes_nothing(rig: Rig, broken: str) -> None:
    sid = rig.chat({})  # another harness: its bare idle is a turn end
    rig.say(sid, "Question: one?")
    rig.edge(sid, "running")
    assert rig.edge(sid, broken) is None
    assert rig.edge(sid, "idle") is None
    rig.edge(sid, "running")
    token = rig.edge(sid, "idle")
    await question_guard._stopped(sid, False, token)
    assert len(rig.posted) == 1


async def test_a_native_chats_bare_idle_is_not_a_turn_end(rig: Rig) -> None:
    native, other = rig.chat(), rig.chat({})
    for sid in (native, other):
        rig.say(sid, "Question: one?")
        await question_guard._stopped(sid, False, rig.edge(sid, "idle"))
    assert [chat for chat, _ in rig.posted] == [other]


async def test_the_lifespan_hears_edges_from_a_worker_thread(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from omnigent.server import ae_turn_edges

    from ae_omni_policies import merge_watch

    async def post_live(app: Any, identity: Any, sid: str, text: str, *, follow: bool) -> str:
        assert follow is False
        return await rig.post(sid, text)

    monkeypatch.setattr(merge_watch, "post_live", post_live)
    sid = rig.chat()
    rig.say(sid, "Question: one?")
    async with question_guard.lifespan(None):
        await asyncio.to_thread(ae_turn_edges.notify_turn_edge, sid, "idle", turn_completed=True)
        async with asyncio.timeout(5):
            while not rig.posted:
                await asyncio.sleep(0.01)
        # a check that ended just before the shutdown, its discard callback not run yet
        ended = asyncio.create_task(asyncio.sleep(0))
        await ended
        question_guard._tasks.add(ended)
    assert question_guard.on_edge not in ae_turn_edges._observers
    question_guard._spawn(sid, True, 1)  # an edge queued just before the shutdown
    assert not question_guard._tasks
    for off in ({question_guard.ENABLED_ENV: "0"}, {cards.STATE_FILE_ENV: ""}):
        for key, value in off.items():
            monkeypatch.setenv(key, value)
        cards.reset_shared()
        async with question_guard.lifespan(None):
            assert question_guard.on_edge not in ae_turn_edges._observers
        monkeypatch.delenv(question_guard.ENABLED_ENV, raising=False)


# ── the store ────────────────────────────────────────────────────────────


def test_a_full_map_tells_no_new_chat_and_drops_no_record(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(question_guard, "MAX_CHATS", 2)
    state = cards.shared_state()
    assert question_guard.claim(state, "a", ["one?"], rig.now)
    assert question_guard.claim(state, "b", ["one?"], rig.now + 1)
    assert question_guard.claim(state, "c", ["one?"], rig.now + 2) == []
    assert question_guard.claim(state, "b", ["one?", "ONE?"], rig.now + 3) == []
    assert len(question_guard.claim(state, "b", ["one?", "two?"], rig.now + 3)) == 1
    later = rig.now + question_guard.WINDOW_S + 2  # a's note left the window, b's did not
    assert question_guard.claim(state, "c", ["one?"], later)
    with state.locked() as data:
        assert sorted(data[question_guard.STATE_KEY]) == ["b", "c"]


def test_an_unreadable_file_is_never_written_over(rig: Rig) -> None:
    state = cards.shared_state()
    rig.card("a")
    state.path.write_text("{ not json")
    assert question_guard.claim(state, "a", ["one?"], rig.now) == []
    question_guard.release(state, "a", ["x"], rig.now)
    assert state.path.read_text() == "{ not json"
