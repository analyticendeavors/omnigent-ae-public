"""The Draft reply chat's tool gate: every row of the decision table (plan v2, 3.4)."""

from __future__ import annotations

from typing import Any

import pytest

from ae_omni_policies import draft_guard

DRAFT = {"ae.attention": "community:contoso/skins#1", "ae.attention_action": "draft"}


def event(name: str, arguments: Any = None, labels: Any = DRAFT, kind: str = "tool_call") -> Any:
    return {
        "type": kind,
        "target": name,
        "data": {"name": name, "arguments": {} if arguments is None else arguments},
        "context": {"labels": labels},
    }


@pytest.mark.parametrize(
    "phase", ["input", "output", "tool_result", "request", "response", "llm_request", None]
)
@pytest.mark.parametrize("labels", [DRAFT, {"ae.attention_action": "fix"}, {}])
def test_row_1_another_phase_is_never_judged(phase: Any, labels: Any) -> None:
    # Upstream drops ``on: tool_call``, so the handler sees every phase (launch builder,
    # 2026-12-11): it must not deny one, whatever the labels say.
    assert draft_guard.gate(event("sys_os_shell", labels=labels, kind=phase)) is None


@pytest.mark.parametrize("labels", [{"ae.attention": "x"}, {"ae.attention_action": "fix"}])
def test_row_2_a_chat_that_is_not_a_draft_chat_is_denied(labels: dict[str, str]) -> None:
    answer = draft_guard.gate(event("ae__draft_thread", labels=labels))
    assert answer == {"result": "DENY", "reason": draft_guard.ONLY_DRAFT}


@pytest.mark.parametrize("labels", [DRAFT, {}, None])
@pytest.mark.parametrize("name", ["ae__draft_thread", "ae__draft_ready"])
def test_row_3_the_two_readers_with_no_arguments_are_allowed(name: str, labels: Any) -> None:
    # Empty labels (an evaluation without context) still allow: every route checks the label.
    assert draft_guard.gate(event(name, labels=labels)) == {"result": "ALLOW"}


@pytest.mark.parametrize("text", ["x", "y" * 4000])
def test_row_4_draft_post_with_only_text_is_allowed(text: str) -> None:
    assert draft_guard.gate(event("ae__draft_post", {"text": text})) == {"result": "ALLOW"}


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("ae__draft_thread", {"repo": "contoso/other"}),
        ("ae__draft_ready", {"x": 1}),
        ("ae__draft_post", {}),
        ("ae__draft_post", {"text": ""}),
        ("ae__draft_post", {"text": "z" * 4001}),
        ("ae__draft_post", {"text": 5}),
        ("ae__draft_post", {"text": "hi", "number": 2}),
        ("ae__draft_post", None),
    ],
)
def test_row_5_the_three_with_other_arguments_are_denied(name: str, arguments: Any) -> None:
    payload = event(name, arguments)
    if arguments is None:
        payload["data"]["arguments"] = "not a mapping"
    assert draft_guard.gate(payload) == {"result": "DENY", "reason": draft_guard.BAD_ARGS}


@pytest.mark.parametrize(
    "name",
    [
        "sys_os_shell",
        "sys_session_list",
        "browser_navigate",
        "load_skill",
        "read_skill_file",
        "sys_add_policy",
        "sys_call_async",
        "sys_cancel_async",
        "sys_read_inbox",
        "sys_scheduled_task_create",
        "ae__steer",
        "ae__omni_set_status",
        "mcp__ae__draft_post",
        "Bash",
        "WebFetch",
        "Skill",
        "",
    ],
)
@pytest.mark.parametrize("labels", [DRAFT, {}])
def test_row_6_anything_else_is_denied(name: str, labels: Any) -> None:
    answer = draft_guard.gate(event(name, labels=labels))
    assert answer == {"result": "DENY", "reason": draft_guard.ONLY_THREE}


def test_row_7_a_raising_helper_is_left_to_the_engine_which_denies() -> None:
    # The handler itself raises on a malformed event; the engine turns that into DENY.
    with pytest.raises(AttributeError):
        draft_guard.gate(None)  # type: ignore[arg-type]
