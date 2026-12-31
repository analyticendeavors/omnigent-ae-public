"""popup_needs_reading: deny only a Claude pop-up with nothing to read."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from ae_omni_policies import popup_reading
from ae_omni_policies.popup_reading import REASON, popup_needs_reading
from ae_omni_policies.question_shape import split_reading

DENY = {"result": "DENY", "reason": REASON}
READ = "Two fixes:\nA renames\nQuestion: Which?"
BARE = "Deploy now?"


def _event(
    *texts: str, target: str = "AskUserQuestion", phase: str = "tool_call"
) -> dict[str, Any]:
    arguments = {"questions": [{"question": text} for text in texts]}
    return {"type": phase, "target": target, "data": {"name": target, "arguments": arguments}}


@pytest.mark.parametrize(
    ("texts", "expected"),
    [
        ((BARE,), DENY),
        ((READ,), None),
        ((READ, BARE), None),
        ((BARE, READ), None),
        ((BARE, "Which extras?"), DENY),
        (("Reading\nQuestion:",), DENY),
        (("   \nQuestion: x?",), DENY),
        (("Reading\nquestion: x?",), DENY),
        (("",), DENY),
    ],
)
def test_the_rule(texts: tuple[str, ...], expected: object) -> None:
    assert popup_needs_reading()(_event(*texts)) == expected


@pytest.mark.parametrize(
    "event",
    [
        _event(BARE, target="mcp__ae__ask_user"),
        _event(BARE, target="ExitPlanMode"),
        _event(BARE, phase="request"),
        _event(BARE, phase="tool_result"),
        {"type": "tool_call", "target": "AskUserQuestion"},
        {"type": "tool_call", "target": "AskUserQuestion", "data": "x"},
        {"type": "tool_call", "target": "AskUserQuestion", "data": {"arguments": "x"}},
        {"type": "tool_call", "target": "AskUserQuestion", "data": {"arguments": {}}},
        _event(),
        {
            "type": "tool_call",
            "target": "AskUserQuestion",
            "data": {"arguments": {"questions": ["Deploy now?"]}},
        },
        {},
        *(
            {"type": "tool_call", "target": "AskUserQuestion", "data": {"arguments": arguments}}
            for arguments in (
                {"questions": [{"question": 5}]},
                {"questions": [{}]},
                {"questions": [{"header": "x"}]},
                {"questions": [{"question": 5}, {"question": BARE}]},
            )
        ),
    ],
)
def test_abstains(event: dict[str, Any]) -> None:
    assert popup_needs_reading()(event) is None


def test_the_example_in_the_reason_passes_the_rule() -> None:
    assert "\\" not in REASON
    example = REASON.split("For example:\n")[1].split("\nThen ask again.")[0]
    assert len(example.split("\n")) == 2
    assert split_reading(example)[0]
    assert popup_needs_reading()(_event(example)) is None


def test_the_module_reads_no_file_and_no_server_code() -> None:
    tree = ast.parse(Path(popup_reading.__file__).read_text(encoding="utf-8"))
    imported = [
        name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in (
            [node.module or ""]
            if isinstance(node, ast.ImportFrom)
            else [alias.name for alias in node.names]
        )
    ]
    assert not [name for name in imported if name.startswith("omnigent.server")]
    called = {
        node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    assert not called & {"open", "read_text", "read_bytes"}


def test_the_reason_says_where_a_choices_details_go() -> None:
    assert "in that choice's description" in REASON
    assert "then a line break, then the details" in REASON
    assert "a summary of what is being decided first" in REASON
    assert "do not leave the reading empty" in REASON
