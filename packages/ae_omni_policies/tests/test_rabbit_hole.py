"""rabbit_hole: what counts as a message, and that the policy itself never asks."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from omnigent.entities.conversation import Conversation
from omnigent.runtime import get_caps, get_conversation_store
from omnigent.runtime.caps import RuntimeCaps
from omnigent.spec.types import FunctionPolicySpec, FunctionRef
from sqlalchemy.exc import OperationalError
from tests.server.helpers import create_test_session

from ae_omni_policies import cards, labels, sessions
from ae_omni_policies.rabbit_hole import ACK_KEY, RABBIT_HANDOFF_TEXT, TURNS_KEY, rabbit_hole

NOW = 1_800_000_000
HOUR = 3_600


def _event(
    state: dict[str, Any] | None = None, labels_: dict[str, str] | None = None
) -> dict[str, Any]:
    return {
        "type": "request",
        "data": {"user_content": "keep going"},
        "context": {"labels": labels_ or {}},
        "session_state": state or {},
    }


def _conv(
    id: str = "conv_a", title: str = "Fix the build", parent: str | None = None
) -> Conversation:
    return Conversation(
        id=id,
        created_at=NOW - 5 * HOUR,
        updated_at=NOW,
        root_conversation_id=parent or id,
        title=title,
        kind="sub_agent" if parent else "default",
        parent_conversation_id=parent,
    )


@pytest.fixture()
def store(monkeypatch: pytest.MonkeyPatch) -> dict[str, Conversation]:
    monkeypatch.setattr(sessions, "current_session_id", lambda: "conv_a")
    rows = {"conv_a": _conv()}

    class _Store:
        def get_conversation(self, conversation_id: str) -> Conversation | None:
            return rows.get(conversation_id)

    monkeypatch.setattr(sessions, "get_conversation_store", lambda: _Store())
    return rows


COUNTED = {
    "result": "ALLOW",
    "state_updates": [{"key": TURNS_KEY, "action": "increment", "value": 1}],
}

OVER = {TURNS_KEY: 500}
LONG_AGO = {labels.STARTED: str(NOW - 90 * HOUR)}


def _typed(text: str, **kw: Any) -> dict[str, Any]:
    return {**_event(**kw), "data": {"user_content": text}}


def test_a_typed_line_is_counted_and_never_held(store: dict[str, Conversation]) -> None:
    policy = rabbit_hole(hours=4, turns=60)
    assert policy(_event()) == COUNTED
    assert policy(_event(OVER, LONG_AGO)) == COUNTED  # far past both: still no ASK
    assert policy(_event({**OVER, ACK_KEY: "1"}, LONG_AGO)) == COUNTED


def test_server_notes_helper_reports_and_card_lines_do_not_count(
    store: dict[str, Conversation],
) -> None:
    from ae_omni_policies.continuation import COMPACT_PREP_TEXT, COMPACT_RESUME_TEXT

    lines = (
        "Merge watcher: PR #7 (Fix it) merged at 09:00Z as abc.",
        COMPACT_PREP_TEXT,
        COMPACT_RESUME_TEXT,
        "Child prompt answered: Builder (ab12...): the user picked Yes.",
        cards.answer_text({"text": "Ship it?"}, "Yes"),
        "Yes, ship it [card abc123]",
        "Option B [vote my-tag]",
        f"{cards.EXPLAIN_LEAD} something",
        f"{cards.CLEARED_LEAD} something",
        f"{cards.NOTE_LEAD} something",
        f"{cards.KEPT_LEAD} something",
        RABBIT_HANDOFF_TEXT,
    )
    policy = rabbit_hole(hours=4, turns=60)
    for line in lines:
        assert policy(_typed(line, state=OVER)) is None, line
    # Words added before a server note make it an ordinary message.
    assert policy(_typed("Also do this. " + COMPACT_PREP_TEXT)) == COUNTED


def test_hours_zero_counts_nothing_and_turns_zero_still_counts(
    store: dict[str, Conversation],
) -> None:
    assert rabbit_hole(hours=0, turns=60)(_event(OVER)) is None
    assert rabbit_hole(hours=4, turns=0)(_event(OVER)) == COUNTED


def test_sub_agents_helpers_the_master_chat_and_other_phases_are_left_alone(
    store: dict[str, Conversation], monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import master_chat

    policy = rabbit_hole(hours=4, turns=60)
    assert policy({**_event(), "type": "tool_call"}) is None
    assert policy(_event(labels_={labels.ORCH: "conv_lead"})) is None
    store["conv_a"] = _conv(parent="conv_p")
    assert policy(_event()) is None
    store["conv_a"] = _conv()
    registry = master_chat.MasterChatStore()
    registry.set("owner", "conv_a")
    monkeypatch.setattr(master_chat, "_store", registry)
    assert policy(_event()) is None


def test_a_store_outage_still_lets_the_message_through(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(**_kw: Any) -> None:
        raise OperationalError("select", {}, Exception("down"))

    monkeypatch.setattr(sessions, "own_row", broken)
    assert rabbit_hole()(_event(OVER)) == COUNTED


def test_thresholds_must_not_be_negative() -> None:
    for kwargs in ({"hours": -1}, {"turns": -1}):
        with pytest.raises(ValueError, match="at least 0"):
            rabbit_hole(**kwargs)


async def test_through_the_evaluate_route_nothing_waits(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    policies = [
        FunctionPolicySpec(
            name="ae_rabbit_hole",
            on=None,
            function=FunctionRef(
                path="ae_omni_policies.rabbit_hole.rabbit_hole",
                arguments={"hours": 4, "turns": 1},
            ),
        )
    ]
    original = get_caps()
    patched = RuntimeCaps(execution_timeout=original.execution_timeout, default_policies=policies)
    monkeypatch.setattr("omnigent.server.routes.sessions.get_caps", lambda: patched)
    session_id = (await create_test_session(client, title="Long haul"))["id"]
    body = {"event": {"type": "PHASE_REQUEST", "data": {"text": "go"}, "context": {}}}
    for turn in (1, 2, 3):
        answer = await client.post(f"/v1/sessions/{session_id}/policies/evaluate", json=body)
        assert answer.json()["result"] == "POLICY_ACTION_ALLOW"
        conv = get_conversation_store().get_conversation(session_id)
        assert conv is not None and conv.session_state[TURNS_KEY] == turn
        assert ACK_KEY not in conv.session_state
