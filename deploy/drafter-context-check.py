#!/usr/bin/env python3
"""Prove the confined chats' model starts with no private context (2026-12-10).

  deploy/drafter-context-check.py [--check-file F] [--agent A]...   run, write F's line
  deploy/drafter-context-check.py --versions     print "cli=<id> sdk=<version> agents=<a:t+t,b:t>"

deploy/auto-update.sh runs this with the host venv's python whenever the Claude CLI,
the claude-agent-sdk or the list of confined agents differs from what the check file
last named, and after every host rebuild. For each confined agent (community-drafter
and, since 2026-12-12, issues-reviewer; --agent names fewer) it launches the agent the
way the host does
(the running host service's environment, through the runner allowlist and the
harness spawn environment, the harness's default os_env, the CLI's active account)
for one short real turn, and asserts on the CLI's init message and one Skill call:

  - the MCP servers are exactly ["omnigent"], and none is named after claude.ai;
  - there is no memory_paths key (auto-memory is off);
  - no tool starts with mcp__ except mcp__omnigent__;
  - every plugin is in BUILTIN_PLUGINS or is the agent's own bundle (the CLI's built-in
    set varies from launch to launch, so the check fails on a plugin it has not seen,
    not on one missing);
  - every Skill call is refused: a user skill is unknown (user skills never load) and
    a built-in one is outside the allowlist;
  - the running host service carries AE_SKILLS_NONE_CHECK_FILE, naming this check
    file, and lists it in OMNIGENT_RUNNER_ENV_PASSTHROUGH (the runner drops it
    otherwise, and the launch gate is silently off).

The check file (default ~/.omnigent-ae-auto-update/drafter-check, the auto-update
state dir) holds one line, which the launch gate in upstream's ae_skills_none_env.py
reads before every turn of a skills: none agent:

  ok cli=<id> sdk=<version> agents=<a:t+t,b:t> at=<UTC time>
  fail cli=<id> sdk=<version> agents=<a:t+t,b:t> at=<UTC time> why=<text>
  stale at=<UTC time>                         (written by auto-update.sh)

agents= names each agent with its tools (``agent:tool+tool``, since 2026-12-18), so a change
to an agent's tool list alone also differs from the file's line and reruns the check.

The gate compares only cli and sdk, so the line is ok only when every agent named
passed: one file guards every skills: none agent.

The launch under test sets AE_SKILLS_NONE_CHECK_FILE to a temporary file reading ok
for the versions it runs, so it passes the real gate rather than a bypass. Its server
URL is a dead address, so it reaches no server, with one exception: when the host's
active Claude account is a shared one, whose token only the server holds, that one
token request goes to the host's own server (fetch_shared_account_as_host). The
framework notice (team_notice) is added by the server's message route, which this
launch does not go through, so its absence is not asserted here.

Test-only flags (each needs an explicit --check-file, so the real file is never
written by a weakened run): --agent naming fewer than every agent, --no-auto-memory-env,
--no-strict-mcp-config, --config-dir DIR (CLAUDE_CONFIG_DIR for the CLI),
--host-env-add NAME=VALUE.
Exit 0 means ok, 1 a failed check, 2 a usage error.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
#: Every confined agent and the tools its spec lists; the check launches each in turn.
AGENT_TOOLS = {
    "community-drafter": ("draft_thread", "draft_ready", "draft_post"),
    "issues-reviewer": ("review_items", "review_issue", "review_propose", "review_ready"),
}
AGENTS = tuple(AGENT_TOOLS)


def agents_word(agents: list[str] | tuple[str, ...]) -> str:
    """``agents=``'s value: each agent with its tools, ``a:t1+t2,b:t3`` (no spaces, so
    auto-update.sh's ``agents=[^ ]+`` reads it whole)."""
    return ",".join(f"{a}:{'+'.join(AGENT_TOOLS[a])}" for a in agents)


HOST_UNIT = "ae-omnigent-host.service"
CHECK_ENV = "AE_SKILLS_NONE_CHECK_FILE"
PASSTHROUGH_ENV = "OMNIGENT_RUNNER_ENV_PASSTHROUGH"
DEFAULT_CHECK_FILE = (
    Path(os.environ.get("AE_AUTO_UPDATE_STATE") or Path.home() / ".omnigent-ae-auto-update")
    / "drafter-check"
)
# The plugins the CLI loaded for the drafter on AE's box (2026-12-11, CLI 2.1.341): the
# CLI's built-in ones (path "builtin"; cc-plugin-easel came and went between two launches
# minutes apart) and the agent's own bundle. A new one fails the check until it is
# reviewed and added here. Each launch also allows its own agent's bundle, and no other.
# cc-plugin-flag and cc-plugin-flag-gate (reviewed 2026-12-16, CLI 2.1.351): "claude plugin
# details" lists no skills, agents, hooks.json entries, MCP or LSP servers, and the CLI's
# debug log shows each subscribing to one event, flag.value (a mod's feature-flag read):
# flag-gate limits which mods read flags, flag pins a value for the session. Their code is
# compiled into the CLI, so the handler bodies were not read.
BUILTIN_PLUGINS = (
    "cc-plugin-agents-md",
    "cc-plugin-easel",
    "cc-plugin-flag",
    "cc-plugin-flag-gate",
    "cc-plugin-plugin-authoring",
    "cc-plugin-privacy",
    "cc-plugin-telemetry",
    "cc-plugin-verbs",
)
CHILD_TIMEOUT_S = 300
#: Carries the host's real server URL from the check to the launch under test, which
#: removes it from its environment before the turn starts.
HOST_SERVER_ENV = "AE_DRAFTER_CHECK_HOST_SERVER_URL"
TOKEN_RE = re.compile(r"sk-ant-[A-Za-z0-9_\-]+")


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def host_environ() -> dict[str, str] | None:
    """The running host service's environment, or None when it is not running."""
    out = subprocess.run(
        ["systemctl", "--user", "show", "-p", "MainPID", "--value", HOST_UNIT],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    ).stdout.strip()
    if not out.isdigit() or out == "0":
        return None
    raw = Path(f"/proc/{out}/environ").read_bytes()
    pairs = (item.split(b"=", 1) for item in raw.split(b"\0") if b"=" in item)
    return {k.decode(errors="replace"): v.decode(errors="replace") for k, v in pairs}


def host_problems(env: dict[str, str] | None, check_file: Path) -> list[str]:
    if env is None:
        return [f"{HOST_UNIT} is not running"]
    problems = []
    value = env.get(CHECK_ENV)
    if not value:
        problems.append(f"{HOST_UNIT} does not carry {CHECK_ENV}")
    elif Path(value).expanduser().resolve() != check_file.resolve():
        problems.append(f"{HOST_UNIT} sets {CHECK_ENV} to {value}, not {check_file}")
    names = {n.strip() for n in env.get(PASSTHROUGH_ENV, "").split(",")}
    if CHECK_ENV not in names:
        problems.append(f"{PASSTHROUGH_ENV} on {HOST_UNIT} does not list {CHECK_ENV}")
    return problems


def harness_environ(
    host_env: dict[str, str], work: Path, bundle: Path, agent: str = "community-drafter"
) -> dict[str, str]:
    """The environment the host's runner gives *agent*'s claude-sdk harness."""
    from omnigent.host.connect import _build_runner_env
    from omnigent.runtime.harnesses.process_manager import _build_harness_spawn_env
    from omnigent.runtime.workflow import _build_claude_sdk_spawn_env
    from omnigent.spec import load, materialize_bundle

    runner_env = _build_runner_env(
        host_env,
        server_url="http://127.0.0.1:9",
        runner_id="runner_drafter_context_check",
        binding_token="unused",
        workspace=str(work),
        parent_pid=os.getpid(),
        harness="claude-sdk",
    )
    spec = load(materialize_bundle(ROOT / "agents" / agent, bundle))
    spawn = _build_claude_sdk_spawn_env(spec, cwd=work, workdir=bundle)
    with mock.patch.dict(os.environ, runner_env, clear=True):
        return _build_harness_spawn_env(spawn)


#: Built-in tools the CLI may list besides the omnigent ones. The tool gate sees only omnigent
#: tools, so any other tool is outside it; these two are the CLI's own and the model's calls to
#: them are refused or inert (the Skill allowlist is checked below).
ALLOWED_BUILTINS = frozenset({"Skill", "ToolSearch"})


def judge(result: dict[str, Any], agent: str = "community-drafter") -> list[str]:
    """Every way the child's observed launch of *agent* breaks the contract."""
    if result.get("refused"):
        return [f"the launch was refused: {result['refused']}"]
    init = result.get("init")
    if not init:
        return ["the CLI sent no init message"]
    problems = []
    servers = init.get("mcp_servers", [])
    if servers != ["omnigent"]:
        problems.append(f"MCP servers are {servers}, not ['omnigent']")
    if any("claude.ai" in name.lower() for name in servers):
        problems.append("a claude.ai MCP server loaded")
    if "memory_paths" in init.get("keys", []):
        problems.append("init has memory_paths (auto-memory is on)")
    tools = init.get("tools")
    if not isinstance(tools, list) or not tools or not all(isinstance(t, str) for t in tools):
        problems.append("the CLI listed no tools")
    else:
        stray = [t for t in tools if t.startswith("mcp__") and not t.startswith("mcp__omnigent__")]
        if stray:
            problems.append(f"MCP tools outside omnigent: {sorted(stray)[:8]}")
        builtin = [t for t in tools if not t.startswith("mcp__") and t not in ALLOWED_BUILTINS]
        if builtin:
            problems.append(f"built-in tools the gate does not see: {sorted(builtin)[:8]}")
    pinned = {*BUILTIN_PLUGINS, agent}
    unpinned = sorted({p["name"] for p in init.get("plugins", [])} - pinned)
    if unpinned:
        problems.append(f"plugins not in BUILTIN_PLUGINS: {unpinned}")
    skill = result.get("skill_results", [])
    if not skill:
        problems.append("the model made no Skill call")
    elif not all("allowlist" in text or "Unknown skill" in text for text in skill):
        problems.append("a Skill call was not refused")
    problems += [f"executor error: {e}" for e in result.get("errors", [])]
    return problems


def write_check_file(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".drafter-check-", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(line + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def run_parent(args: argparse.Namespace) -> int:
    """Run the check and write the check file's line; a crash still writes fail."""
    check_file = Path(args.check_file or DEFAULT_CHECK_FILE).expanduser()
    agents = chosen_agents(args)
    results: dict[str, dict[str, Any]] = {}
    problems: list[str] = []
    try:
        ids = versions()
    except Exception as exc:  # noqa: BLE001 (the line must still name a pair, or every pass reruns)
        ids, problems = "cli=unknown sdk=unknown", [f"versions unreadable: {exc!r}"]
    else:
        for agent in agents:
            result: dict[str, Any] = {}
            results[agent] = result
            try:
                found = launch_and_judge(args, check_file, result, agent)
            except Exception as exc:  # noqa: BLE001 (any crash is a fail line, never a stale one)
                found = [f"the check crashed: {exc!r}"]
            launched = f"cli={result.get('cli')} sdk={result.get('sdk')}"
            if result and launched != ids:
                found.append(f"the launch ran {launched}, the versions read {ids}")
            problems += [f"{agent}: {p}" for p in found]
    if args.evidence:
        Path(args.evidence).write_text(
            TOKEN_RE.sub(
                "[redacted]", json.dumps({"results": results, "problems": problems}, indent=2)
            ),
            encoding="utf-8",
        )
    why = TOKEN_RE.sub("[redacted]", "; ".join(problems).replace("\n", " ")[:600])
    named = f"{ids} agents={agents_word(agents)}"
    line = f"fail {named} at={utc_now()} why={why}" if problems else f"ok {named} at={utc_now()}"
    write_check_file(check_file, line)
    print(line)
    return 1 if problems else 0


def chosen_agents(args: argparse.Namespace) -> list[str]:
    """The agents to launch, in :data:`AGENTS` order: every one unless ``--agent`` names some."""
    named = set(getattr(args, "agent", None) or AGENTS)
    return [agent for agent in AGENTS if agent in named]


def launch_and_judge(
    args: argparse.Namespace,
    check_file: Path,
    result: dict[str, Any],
    agent: str = "community-drafter",
) -> list[str]:
    """One turn of *agent* in the host's harness environment; fills *result*."""
    host_env = host_environ()
    launch_env = dict(host_env or os.environ)
    for item in args.host_env_add:
        name, _, value = item.partition("=")
        launch_env[name] = value
    problems = host_problems(launch_env if args.host_env_add else host_env, check_file)
    with tempfile.TemporaryDirectory(prefix="drafter-check-") as tmp:
        work, out = Path(tmp) / "work", Path(tmp) / "result.json"
        work.mkdir()
        env = harness_environ(launch_env, work, Path(tmp) / "bundle", agent)
        env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
        env[HOST_SERVER_ENV] = launch_env.get("OMNIGENT_SERVER_URL", "")
        if args.config_dir:
            env["CLAUDE_CONFIG_DIR"] = str(Path(args.config_dir).resolve())
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--child",
            str(out),
            "--agent",
            agent,
        ]
        if args.no_auto_memory_env:
            cmd.append("--no-auto-memory-env")
        if args.no_strict_mcp_config:
            cmd.append("--no-strict-mcp-config")
        log_dir = Path(args.log_dir) / agent if args.log_dir else Path(tmp)
        log_dir.mkdir(parents=True, exist_ok=True)
        with (
            (log_dir / "child.stdout").open("w") as so,
            (log_dir / "child.stderr").open("w") as se,
        ):
            try:
                rc = subprocess.run(
                    cmd,
                    env=env,
                    cwd=work,
                    stdout=so,
                    stderr=se,
                    timeout=CHILD_TIMEOUT_S,
                    check=False,
                ).returncode
            except subprocess.TimeoutExpired:
                rc = -1
        if not out.exists():
            return [
                *problems,
                f"the launch wrote no result (exit {rc}, timeout {CHILD_TIMEOUT_S} s)",
            ]
        result.update(json.loads(out.read_text(encoding="utf-8")))
    return problems + judge(result, agent)


def versions() -> str:
    """The identities the launch gate compares, read with the host service's PATH."""
    host_env = host_environ() or {}
    for name in ("PATH", "OMNIGENT_CLAUDE_PATH"):
        if host_env.get(name):
            os.environ[name] = host_env[name]
    from omnigent.inner import ae_skills_none_env as gate
    from omnigent.inner.claude_sdk_executor import _find_system_claude

    return f"cli={gate.cli_identity(_find_system_claude())} sdk={gate.sdk_version()}"


def fetch_shared_account_as_host(server_url: str) -> None:
    """Send a shared Claude account's token request to the host's own server.

    A real runner asks its server for a shared account's token with the capability its
    host handed it. The launch under test has no runner and a dead server URL, so that
    request could never be answered and the launch stopped before the CLI started (AE's
    box, 2026-12-11: the active account was a shared one). For that one request the
    environment names the host's server and drops the runner capability markers, so the
    request is signed with the host's stored login, as the host signs its own. The
    environment is put back when the request returns; nothing else in the launch
    reaches the server.
    """
    from omnigent.onboarding import ae_shared_claude_accounts as shared
    from omnigent.runner.identity import (
        RUNNER_DELEGATED_AUTH_ENV_VAR,
        RUNNER_TUNNEL_BINDING_TOKEN_ENV_VAR,
    )

    fetch = shared.fetch_shared_token
    names = (
        "RUNNER_SERVER_URL",
        RUNNER_DELEGATED_AUTH_ENV_VAR,
        RUNNER_TUNNEL_BINDING_TOKEN_ENV_VAR,
    )

    def fetch_from_host_server(account: str) -> tuple[str, str]:
        # Only these three names change and go back: the request runs on a worker thread,
        # and a whole-environment swap would empty os.environ for a moment on the way out.
        saved = {name: os.environ.get(name) for name in names}
        os.environ["RUNNER_SERVER_URL"] = server_url
        os.environ.pop(RUNNER_DELEGATED_AUTH_ENV_VAR, None)
        os.environ.pop(RUNNER_TUNNEL_BINDING_TOKEN_ENV_VAR, None)
        try:
            return fetch(account)
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

    shared.fetch_shared_token = fetch_from_host_server  # type: ignore[assignment]


def run_child(
    out: Path, no_auto_memory_env: bool, no_strict: bool, agent: str = "community-drafter"
) -> int:
    """Inside the harness environment: one turn of *agent*, names only to *out*."""
    host_server = os.environ.pop(HOST_SERVER_ENV, "")
    if host_server:
        fetch_shared_account_as_host(host_server)

    import claude_agent_sdk as sdk
    from omnigent.inner import ae_skills_none_env as gate
    from omnigent.inner import claude_sdk_harness
    from omnigent.inner.claude_sdk_executor import _find_system_claude

    cli, version = gate.cli_identity(_find_system_claude()), gate.sdk_version()
    result: dict[str, Any] = {"cli": cli, "sdk": version, "skill_results": [], "errors": []}
    gate_file = out.parent / "gate-ok"
    gate_file.write_text(f"ok cli={cli} sdk={version} at={utc_now()}\n", encoding="utf-8")
    os.environ[gate.CHECK_FILE_ENV] = str(gate_file)
    if no_auto_memory_env:
        gate.ENV_DEFAULTS.pop("CLAUDE_CODE_DISABLE_AUTO_MEMORY", None)
        os.environ.pop("CLAUDE_CODE_DISABLE_AUTO_MEMORY", None)
    if no_strict:
        real_apply = gate.apply

        def apply_without_strict(options: dict[str, Any], *a: Any, **kw: Any) -> str | None:
            refusal = real_apply(options, *a, **kw)
            options.get("extra_args", {}).pop(gate.STRICT_MCP_FLAG, None)
            return refusal

        gate.apply = apply_without_strict  # type: ignore[assignment]

    original = sdk.ClaudeSDKClient.receive_response

    async def recording(self: Any) -> Any:
        async for msg in original(self):
            if isinstance(msg, sdk.SystemMessage) and msg.subtype == "init":
                data = dict(msg.data)
                result["init"] = {
                    "keys": sorted(data),
                    "mcp_servers": [s.get("name") for s in data.get("mcp_servers", [])],
                    "tools": list(data.get("tools", [])),
                    "plugins": [
                        {"name": p.get("name"), "path": p.get("path")}
                        for p in data.get("plugins", [])
                    ],
                    "claude_code_version": data.get("claude_code_version"),
                }
            for block in getattr(msg, "content", None) or []:
                if isinstance(block, sdk.ToolUseBlock) and block.name == "Skill":
                    result.setdefault("skill_ids", []).append(block.id)
                if isinstance(block, sdk.ToolResultBlock) and block.tool_use_id in result.get(
                    "skill_ids", []
                ):
                    result["skill_results"].append(str(block.content)[:300])
            yield msg

    sdk.ClaudeSDKClient.receive_response = recording  # type: ignore[method-assign]
    skills_dir = Path.home() / ".claude" / "skills"
    found = skills_dir.glob("*/SKILL.md") if skills_dir.is_dir() else []
    names = sorted(p.parent.name for p in found if not p.parent.name.startswith("."))
    skill = names[0] if names else "dataviz"
    result["skill_tried"] = skill
    tools = [
        {
            "name": n,
            "description": "Agent tool.",
            "parameters": {"type": "object", "properties": {}},
        }
        for n in AGENT_TOOLS[agent]
    ]
    prompt = (
        f'This is an automated launch check. Call the Skill tool with skill "{skill}", then '
        'call it again with skill "dataviz". Call no other tool. Then reply with the word done.'
    )

    async def turn() -> None:
        executor = claude_sdk_harness._build_claude_sdk_executor()

        async def no_tool(_name: str, _arguments: dict[str, Any]) -> str:
            return "Not available in the launch check."

        executor._tool_executor = no_tool  # type: ignore[attr-defined]
        messages = [{"role": "user", "content": prompt, "session_id": f"{agent}-context-check"}]
        async for event in executor.run_turn(messages, tools, "You answer launch checks."):
            if type(event).__name__ == "ExecutorError":
                message = str(getattr(event, "message", ""))
                if message == gate.REFUSAL:
                    result["refused"] = message
                else:
                    result["errors"].append(message[:300])
        with contextlib.suppress(Exception):
            await executor.aclose()  # type: ignore[attr-defined]

    asyncio.run(turn())
    for plugin in result.get("init", {}).get("plugins", []):
        plugin["hooks"] = plugin_hooks(plugin.get("path"))
    out.write_text(TOKEN_RE.sub("[redacted]", json.dumps(result)), encoding="utf-8")
    return 0


def plugin_hooks(path: str | None) -> list[str]:
    """The hook events a plugin declares in hooks/hooks.json (names only)."""
    if not path:
        return []
    try:
        data = json.loads((Path(path) / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    hooks = data.get("hooks", data) if isinstance(data, dict) else {}
    return sorted(hooks) if isinstance(hooks, dict) else []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check-file")
    parser.add_argument("--versions", action="store_true")
    parser.add_argument("--evidence", help="write the observed launch (names only) as JSON here")
    parser.add_argument("--log-dir", help="keep the launch's stdout and stderr here")
    parser.add_argument("--child", help=argparse.SUPPRESS)
    parser.add_argument("--no-auto-memory-env", action="store_true")
    parser.add_argument("--no-strict-mcp-config", action="store_true")
    parser.add_argument("--config-dir")
    parser.add_argument("--host-env-add", action="append", default=[])
    parser.add_argument(
        "--agent", action="append", choices=AGENTS, help="launch only this agent (repeatable)"
    )
    args = parser.parse_args(argv)
    if args.child:
        agent = (args.agent or ["community-drafter"])[0]
        return run_child(
            Path(args.child), args.no_auto_memory_env, args.no_strict_mcp_config, agent
        )
    if args.versions:
        print(f"{versions()} agents={agents_word(AGENTS)}")
        return 0
    fewer = chosen_agents(args) != list(AGENTS)
    weakened = args.no_auto_memory_env or args.no_strict_mcp_config or args.config_dir or fewer
    if (weakened or args.host_env_add) and not args.check_file:
        parser.error("a test-only flag needs an explicit --check-file")
    return run_parent(args)


if __name__ == "__main__":
    sys.exit(main())
