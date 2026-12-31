"""deploy/drafter-context-check.py without a model turn (2026-12-11).

The real launch is proved on the box (the Draft reply build's evidence); these pin the
judging, the check file's one line and its agreement with the launch gate in upstream.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "drafter-context-check.py"
LINE_RE = re.compile(
    r"^(ok cli=\S+ sdk=\S+ agents=\S+ at=\S+Z|fail cli=\S+ sdk=\S+ agents=\S+ at=\S+Z why=.+"
    r"|stale at=\S+Z)$"
)


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("drafter_context_check", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = _load()


def _clean() -> dict[str, Any]:
    return {
        "cli": "2.1.341",
        "sdk": "0.2.159",
        "init": {
            "keys": ["mcp_servers", "plugins", "tools"],
            "mcp_servers": ["omnigent"],
            "tools": ["Skill", "ToolSearch", "mcp__omnigent__draft_thread"],
            "plugins": [{"name": "community-drafter"}, {"name": "cc-plugin-privacy"}],
        },
        "skill_results": [
            "<tool_use_error>Unknown skill: ae-mascot</tool_use_error>",
            "<tool_use_error>Skill dataviz is not in this session's skills allowlist</tool_use_error>",
        ],
        "errors": [],
    }


def test_a_clean_launch_passes() -> None:
    assert check.judge(_clean()) == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda r: r["init"]["keys"].append("memory_paths"), "memory_paths"),
        (lambda r: r["init"]["mcp_servers"].append("claude.ai Gmail"), "claude.ai"),
        (lambda r: r["init"]["tools"].append("mcp__m365__send"), "MCP tools outside omnigent"),
        (lambda r: r["init"]["plugins"].append({"name": "new-plugin"}), "new-plugin"),
        (lambda r: r.update(skill_results=["Launching skill: dataviz"]), "not refused"),
        (lambda r: r.update(skill_results=[]), "no Skill call"),
        (lambda r: r.pop("init"), "no init message"),
    ],
)
def test_each_leak_fails_the_check(change: Any, expected: str) -> None:
    result = _clean()
    change(result)
    assert any(expected in problem for problem in check.judge(result))


@pytest.mark.parametrize("tool", ["Bash", "Read", "WebFetch", "Task"])
def test_a_built_in_tool_outside_the_gate_fails_the_check(tool: str) -> None:
    result = _clean()
    result["init"]["tools"].append(tool)
    assert any("built-in tools" in p and tool in p for p in check.judge(result))


@pytest.mark.parametrize("tools", [None, [], "Skill", [3]])
def test_a_missing_or_empty_tool_list_fails_the_check(tools: Any) -> None:
    result = _clean()
    if tools is None:
        del result["init"]["tools"]
    else:
        result["init"]["tools"] = tools
    assert "the CLI listed no tools" in check.judge(result)


def test_the_host_must_carry_and_pass_through_the_check_file(tmp_path: Path) -> None:
    target = tmp_path / "drafter-check"
    good = {
        "AE_SKILLS_NONE_CHECK_FILE": str(target),
        "OMNIGENT_RUNNER_ENV_PASSTHROUGH": "OMNIGENT_SERVER_URL,AE_SKILLS_NONE_CHECK_FILE",
    }
    assert check.host_problems(good, target) == []
    assert check.host_problems(None, target) == [f"{check.HOST_UNIT} is not running"]
    unset = {"OMNIGENT_RUNNER_ENV_PASSTHROUGH": good["OMNIGENT_RUNNER_ENV_PASSTHROUGH"]}
    assert "does not carry" in check.host_problems(unset, target)[0]
    dropped = {**good, "OMNIGENT_RUNNER_ENV_PASSTHROUGH": "OMNIGENT_SERVER_URL"}
    assert "does not list" in check.host_problems(dropped, target)[0]
    elsewhere = {**good, "AE_SKILLS_NONE_CHECK_FILE": str(tmp_path / "other")}
    assert "not " + str(target) in check.host_problems(elsewhere, target)[0]


def test_a_shared_account_token_is_asked_of_the_hosts_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The launch's dead server URL would stop a shared account before the CLI starts."""
    import os

    shared = pytest.importorskip("omnigent.onboarding.ae_shared_claude_accounts")
    identity = pytest.importorskip("omnigent.runner.identity")
    names = (
        "RUNNER_SERVER_URL",
        identity.RUNNER_DELEGATED_AUTH_ENV_VAR,
        identity.RUNNER_TUNNEL_BINDING_TOKEN_ENV_VAR,
    )
    seen: dict[str, Any] = {}

    def fetch(account: str) -> tuple[str, str]:
        seen.update(account=account, env={n: os.environ.get(n) for n in names})
        return "sk-ant-oat-test", "Team"

    monkeypatch.setattr(shared, "fetch_shared_token", fetch)
    launch_env = {
        "RUNNER_SERVER_URL": "http://127.0.0.1:9",
        identity.RUNNER_DELEGATED_AUTH_ENV_VAR: "1",
        identity.RUNNER_TUNNEL_BINDING_TOKEN_ENV_VAR: "unused",
    }
    for name, value in launch_env.items():
        monkeypatch.setenv(name, value)

    check.fetch_shared_account_as_host("https://host.example:8010")

    assert shared.fetch_shared_token("shared:Team") == ("sk-ant-oat-test", "Team")
    assert seen["account"] == "shared:Team"
    assert seen["env"] == {
        "RUNNER_SERVER_URL": "https://host.example:8010",
        identity.RUNNER_DELEGATED_AUTH_ENV_VAR: None,
        identity.RUNNER_TUNNEL_BINDING_TOKEN_ENV_VAR: None,
    }
    assert {n: os.environ.get(n) for n in names} == launch_env


def test_a_failed_shared_account_request_still_restores_the_launch_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os

    shared = pytest.importorskip("omnigent.onboarding.ae_shared_claude_accounts")

    def fetch(_account: str) -> tuple[str, str]:
        raise RuntimeError("the server did not hand it over")

    monkeypatch.setattr(shared, "fetch_shared_token", fetch)
    monkeypatch.setenv("RUNNER_SERVER_URL", "http://127.0.0.1:9")
    check.fetch_shared_account_as_host("https://host.example:8010")
    with pytest.raises(RuntimeError, match="did not hand it over"):
        shared.fetch_shared_token("shared:Team")
    assert os.environ["RUNNER_SERVER_URL"] == "http://127.0.0.1:9"


def _run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, launch: Any, *extra: str) -> str:
    monkeypatch.setattr(check, "versions", lambda: "cli=2.1.341 sdk=0.2.159")
    monkeypatch.setattr(check, "launch_and_judge", launch)
    target = tmp_path / "state" / "drafter-check"
    check.main(["--check-file", str(target), *extra])
    text = target.read_text(encoding="utf-8")
    assert text.endswith("\n") and text.count("\n") == 1
    line = text.rstrip("\n")
    assert LINE_RE.match(line), line
    return line


def test_a_pass_writes_ok_that_the_launch_gate_accepts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    launched: list[str] = []

    def launch(_args: Any, _file: Path, result: dict[str, Any], agent: str) -> list[str]:
        launched.append(agent)
        result.update(cli="2.1.341", sdk="0.2.159")
        return []

    line = _run(monkeypatch, tmp_path, launch)
    assert launched == ["community-drafter", "issues-reviewer"]
    assert line.startswith(
        "ok cli=2.1.341 sdk=0.2.159 agents=community-drafter:draft_thread+draft_ready+draft_post,issues-reviewer:review_items+review_issue+review_propose+review_ready at="
    )
    gate = pytest.importorskip("omnigent.inner.ae_skills_none_env")
    assert gate.check_passes(line, "2.1.341", "0.2.159")
    assert not gate.check_passes(line, "2.1.342", "0.2.159")


def test_a_crash_still_writes_fail_with_the_pair(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def launch(_args: Any, _file: Path, _result: dict[str, Any], _agent: str) -> list[str]:
        raise RuntimeError("no harness")

    line = _run(monkeypatch, tmp_path, launch)
    assert line.startswith("fail cli=2.1.341 sdk=0.2.159 agents=")
    assert "why=community-drafter: the check crashed: RuntimeError('no harness')" in line
    gate = pytest.importorskip("omnigent.inner.ae_skills_none_env")
    assert not gate.check_passes(line, "2.1.341", "0.2.159")


def test_a_different_launched_version_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def launch(_args: Any, _file: Path, result: dict[str, Any], _agent: str) -> list[str]:
        result.update(cli="2.1.340", sdk="0.2.159")
        return []

    assert "the launch ran cli=2.1.340" in _run(monkeypatch, tmp_path, launch)


def test_one_failing_agent_fails_the_line_for_both(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def launch(_args: Any, _file: Path, result: dict[str, Any], agent: str) -> list[str]:
        result.update(cli="2.1.341", sdk="0.2.159")
        return ["init has memory_paths"] if agent == "issues-reviewer" else []

    line = _run(monkeypatch, tmp_path, launch)
    assert line.startswith("fail ") and "why=issues-reviewer: init has memory_paths" in line
    assert "community-drafter:" not in line.split(" why=", 1)[1]
    gate = pytest.importorskip("omnigent.inner.ae_skills_none_env")
    assert not gate.check_passes(line, "2.1.341", "0.2.159")


def test_agent_names_one_agent_and_the_line_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    launched: list[str] = []

    def launch(_args: Any, _file: Path, result: dict[str, Any], agent: str) -> list[str]:
        launched.append(agent)
        result.update(cli="2.1.341", sdk="0.2.159")
        return []

    line = _run(monkeypatch, tmp_path, launch, "--agent", "issues-reviewer")
    assert launched == ["issues-reviewer"]
    assert (
        " agents=issues-reviewer:review_items+review_issue+review_propose+review_ready at=" in line
    )


def test_versions_names_every_agent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check, "versions", lambda: "cli=2.1.341 sdk=0.2.159")
    assert check.main(["--versions"]) == 0
    assert capsys.readouterr().out == (
        "cli=2.1.341 sdk=0.2.159 agents=community-drafter:draft_thread+draft_ready+draft_post,"
        "issues-reviewer:review_items+review_issue+review_propose+review_ready\n"
    )


def test_each_agent_allows_only_its_own_bundle() -> None:
    result = _clean()
    result["init"]["plugins"] = [{"name": "issues-reviewer"}]
    assert check.judge(result, "issues-reviewer") == []
    assert any("issues-reviewer" in p for p in check.judge(result, "community-drafter"))


@pytest.mark.parametrize(
    "flag",
    [
        ["--no-auto-memory-env"],
        ["--no-strict-mcp-config"],
        ["--config-dir", "/x"],
        ["--host-env-add", "A=B"],
        ["--agent", "community-drafter"],
    ],
)
def test_test_only_flags_never_write_the_real_file(flag: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        check.main(flag)
    assert exc.value.code == 2
