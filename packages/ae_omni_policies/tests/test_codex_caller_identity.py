"""The AE server's caller follows Codex's bridge state, and fails closed without it."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from omnigent.harnesses.codex_native.ae_caller_identity import with_ae_caller_identity

from ae_omni_policies import labels, mcp

_URL = "ws://127.0.0.1:1"


class _Client:
    """Records the paths the tools call."""

    def __init__(self) -> None:
        self.paths: list[str] = []

    async def call(self, method: str, path: str, **_: Any) -> tuple[int, dict[str, Any]]:
        self.paths.append(path)
        return 200, {"asks": []}


def _stamp(monkeypatch: pytest.MonkeyPatch, bridge: Path, owner: str | None) -> None:
    server = {"command": sys.executable, "args": ["-m", "ae_omni_policies.mcp"]}
    stamped = with_ae_caller_identity({"ae": server}, owner, bridge, _URL)
    for name, value in stamped["ae"]["env"].items():
        monkeypatch.setenv(name, value)


def _state(bridge: Path, session_id: Any, url: str = _URL) -> None:
    (bridge / "state.json").write_text(
        json.dumps(
            {
                "session_id": session_id,
                "socket_path": url,
                "thread_id": "t",
                "codex_home": str(bridge),
            }
        ),
        encoding="utf-8",
    )


async def test_rotation_moves_progress_and_family_without_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stamp(monkeypatch, tmp_path, "conv_a")
    client = _Client()
    child_of_a = {"labels": {labels.ORCH: "conv_a"}}
    child_of_b = {"labels": {labels.ORCH: "conv_b"}}

    async def family(row: dict[str, Any]) -> bool:
        return await mcp._in_family(client, mcp._caller_session(), "conv_kid", row)

    for owner, mine, other in (
        ("conv_a", child_of_a, child_of_b),
        ("conv_b", child_of_b, child_of_a),
    ):
        _state(tmp_path, owner)
        client.paths.clear()
        await mcp.set_progress(client, {})
        assert client.paths == [f"/v1/ae/sessions/{owner}/progress"]
        assert await family(mine)
        assert not await mcp._in_family(_NoRow(), mcp._caller_session(), "conv_kid", other)


class _NoRow(_Client):
    async def call(self, method: str, path: str, **_: Any) -> tuple[int, dict[str, Any]]:
        return 404, {}


@pytest.mark.parametrize(
    "content",
    [
        None,
        b"not json",
        b"\xff\xfe",
        b"[]",
        b"{}",
    ],
)
async def test_unreadable_state_never_falls_back_to_the_launch_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: bytes | None
) -> None:
    _stamp(monkeypatch, tmp_path, "conv_a")
    if content is not None:
        (tmp_path / "state.json").write_bytes(content)
    client = _Client()

    answer = await mcp.set_progress(client, {})

    assert client.paths == []
    assert "Could not find this session's own id" in answer["error"]


@pytest.mark.parametrize(
    ("session_id", "url"),
    [(7, _URL), ("", _URL), ("  ", _URL), ("conv_other", "ws://127.0.0.1:2")],
)
def test_wrong_state_or_another_app_server_gives_no_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session_id: Any, url: str
) -> None:
    _stamp(monkeypatch, tmp_path, "conv_a")
    _state(tmp_path, session_id, url)

    assert mcp._caller_session() == ""


def test_no_owner_fails_closed_and_no_bridge_variable_keeps_the_env_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _state(tmp_path, "conv_a")
    _stamp(monkeypatch, tmp_path, None)
    assert mcp._caller_session() == ""

    monkeypatch.delenv("OMNIGENT_AE_CODEX_BRIDGE_DIR")
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_env")
    assert mcp._caller_session() == "conv_env"
