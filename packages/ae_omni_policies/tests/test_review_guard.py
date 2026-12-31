"""The issues reviewer's tool gate: four tools, exact arguments, nothing else."""

from __future__ import annotations

from typing import Any

import pytest

from ae_omni_policies import review_guard


def _call(name: str, args: Any = None, labels: dict[str, str] | None = None) -> dict[str, Any]:
    event: dict[str, Any] = {"type": "tool_call", "data": {"name": name, "arguments": args or {}}}
    if labels is not None:
        event["context"] = {"labels": labels}
    return event


def _allowed(result: Any) -> bool:
    return result is not None and result.get("result") == "ALLOW"


@pytest.mark.parametrize("name", ["ae__review_items", "ae__review_ready"])
def test_the_no_argument_tools_pass_only_without_arguments(name: str) -> None:
    assert _allowed(review_guard.gate(_call(name)))
    assert not _allowed(review_guard.gate(_call(name, {"k": 1})))


@pytest.mark.parametrize("k", [1, 7, 20])
def test_review_issue_takes_one_item_number(k: int) -> None:
    assert _allowed(review_guard.gate(_call("ae__review_issue", {"k": k})))


@pytest.mark.parametrize(
    "args",
    [{}, {"k": 0}, {"k": 21}, {"k": "1"}, {"k": True}, {"k": 1.0}, {"k": 1, "repo": "a/b"}],
)
def test_review_issue_refuses_any_other_argument(args: dict[str, Any]) -> None:
    assert not _allowed(review_guard.gate(_call("ae__review_issue", args)))


@pytest.mark.parametrize(("k", "pick"), [(1, 1), (20, 9), (3, 4)])
def test_review_propose_takes_an_item_and_an_option_number(k: int, pick: int) -> None:
    assert _allowed(review_guard.gate(_call("ae__review_propose", {"k": k, "pick": pick})))


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"k": 1},
        {"pick": 1},
        {"k": 0, "pick": 1},
        {"k": 21, "pick": 1},
        {"k": 1, "pick": 0},
        {"k": 1, "pick": 10},
        {"k": True, "pick": 1},
        {"k": 1, "pick": True},
        {"k": "1", "pick": 1},
        {"k": 1, "pick": 1.0},
        {"k": 1, "pick": 1, "repo": "a/b"},
        {"k": 1, "pick": 1, "workflow": "deploy.yml"},
        {"k": 1, "pick": 1, "text": "close it"},
    ],
)
def test_review_propose_refuses_any_other_argument(args: dict[str, Any]) -> None:
    denied = review_guard.gate(_call("ae__review_propose", args))
    assert not _allowed(denied) and denied["reason"] == review_guard.BAD_ARGS


@pytest.mark.parametrize(
    "name",
    [
        "sys_os_shell",
        "sys_os_read",
        "sys_session_send",
        "sys_session_get_history",
        "sys_call_async",
        "browser_navigate",
        "load_skill",
        "ae__draft_post",
        "ae__omni_transcript",
        "ae__create_session",
        "Bash",
    ],
)
def test_every_other_tool_is_denied(name: str) -> None:
    assert not _allowed(review_guard.gate(_call(name)))


def test_a_chat_started_for_something_else_is_denied() -> None:
    event = _call("ae__review_items", labels={"ae.attention_action": "draft"})
    assert not _allowed(review_guard.gate(event))
    event = _call("ae__review_items", labels={"ae.attention_action": "issues-review"})
    assert _allowed(review_guard.gate(event))


def test_other_events_pass_through() -> None:
    assert review_guard.gate({"type": "message", "data": {}}) is None
