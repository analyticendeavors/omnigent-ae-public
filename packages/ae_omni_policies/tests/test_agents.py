"""The shipped agent YAMLs, loaded the way ``OMNIGENT_BUILTIN_AGENT_DIRS`` loads them.

``_ensure_extra_builtin_agents`` (``omnigent/server/app.py``) materializes
each entry with ``materialize_bundle`` and registers it under the directory
name; the spec is parsed by ``omnigent.spec.load`` when a session binds it.
Both steps run here on the real files under ``agents/``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from omnigent.server import app as server_app
from omnigent.spec import load as load_spec
from omnigent.spec import materialize_bundle

from ae_omni_policies import docker_entrypoint, labels

AGENTS = Path(__file__).resolve().parents[3] / "agents"
EXPECTED = {
    "steward": ("claude-sdk", ["list_parked", "omni_capacity"]),
    "shutdown": ("claude-sdk", ["omni_capacity", "omni_transcript"]),
    "reviewer-codex": ("codex", None),
    "preset-reviewer": ("claude-sdk", ["preset_insights_read", "submit_preset_suggestions"]),
    "orchestrator": (
        "claude-sdk",
        [
            "fleet_state",
            "brief_card",
            "track_item",
            "merge_pr",
            "steer",
            "omni_capacity",
            "your_move",
            "deploy_status",
            "omni_transcript",
            "omni_set_status",
            "list_parked",
            "create_session",
            "post_message",
            "schedule_checkin",
            "list_prs",
            "set_session_model",
            "relay_question",
            "close_finished",
            "go_through",
            "deploy_now",
            "deploy_hold",
            "ask_user",
            "ask_later",
            "close_card",
        ],
    ),
}

# Box memory (Phase 7, 2026-09-24): the business Graphiti MCP over streamable
# HTTP on the box's tailnet name, never the personal graph on 8001. Its write
# tools, as the Graphiti README in agents-and-automation lists them, must never
# reach an agent's allowlist; get_status is harmless but not needed. The specs
# ship a placeholder url that the image's entrypoint fills from AE_GRAPH_MCP_URL
# before registering them (2026-10-21); the box's value stands in for it here.
BOX_MEMORY = "box_memory"
BOX_MEMORY_URL = "http://box.example:8000/mcp"
BOX_MEMORY_READ = ["search_nodes", "search_memory_facts", "get_episodes", "get_entity_edge"]
BOX_MEMORY_WRITE = {"add_memory", "delete_episode", "delete_entity_edge", "clear_graph"}
WITH_BOX_MEMORY = ("steward", "shutdown")


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_yaml_parses_with_harness_allowlist_and_seeded_status(name: str, tmp_path: Path) -> None:
    harness, allowlist = EXPECTED[name]
    spec = load_spec(materialize_bundle(AGENTS / name, tmp_path / name))
    assert spec.name == name
    assert spec.executor.config.get("harness") == harness
    if name == "orchestrator":
        assert spec.executor.model == "claude-sonnet-5-5"
    else:
        assert spec.executor.model is None, "no model pinned; the host's provider default applies"
    assert spec.guardrails is not None and spec.guardrails.labels is not None
    assert spec.guardrails.labels[labels.STATUS].initial == labels.REFERENCE
    if allowlist is None:
        assert spec.mcp_servers == []
        return
    servers = {server.name: server for server in spec.mcp_servers}
    assert set(servers) == ({"ae", BOX_MEMORY} if name in WITH_BOX_MEMORY else {"ae"})
    server = servers["ae"]
    assert server.transport == "stdio"
    assert server.command == "python"
    assert server.args == ["-m", "ae_omni_policies.mcp"]
    if name in ("preset-reviewer", "orchestrator"):
        # Needs OMNIGENT_RUNNER_PRIMARY_SESSION_ID forwarded so the server knows its caller
        # (preset_insights_read, submit_preset_suggestions, post_message's family check);
        # see each agent.yaml's comment.
        assert server.env == {"AE_AGENT_NAME": name}
    else:
        assert server.env == {}, "the subprocess inherits the host's env; no secrets in YAML"
    assert server.tools == allowlist


def _rendered(name: str, tmp_path: Path, url: str | None) -> Path:
    """The agent directory the image's entrypoint registers, with *url* in the env or not."""
    env = {docker_entrypoint.BUILTIN_AGENTS_ENV: str(AGENTS / name)}
    if url is not None:
        env[docker_entrypoint.GRAPH_MCP_ENV] = url
    root = tmp_path / "rendered"
    root.mkdir()
    assert docker_entrypoint.render_agent_dirs(env, root) is not None
    return Path(env[docker_entrypoint.BUILTIN_AGENTS_ENV])


@pytest.mark.parametrize("name", WITH_BOX_MEMORY)
def test_box_memory_ships_the_placeholder(name: str, tmp_path: Path) -> None:
    """The repo file carries no host; upstream's loader leaves the token as is."""
    text = (AGENTS / name / "agent.yaml").read_text(encoding="utf-8")
    assert "box.example:8000/mcp" not in text.replace(f"(on the box: {BOX_MEMORY_URL})", "")
    spec = load_spec(materialize_bundle(AGENTS / name, tmp_path / name))
    (memory,) = [server for server in spec.mcp_servers if server.name == BOX_MEMORY]
    assert memory.url == docker_entrypoint.GRAPH_MCP_TOKEN


@pytest.mark.parametrize("name", WITH_BOX_MEMORY)
def test_box_memory_is_the_business_graph_and_read_only(name: str, tmp_path: Path) -> None:
    """Upstream's loader sees an HTTP MCP whose allowlist holds no write tool."""
    source = _rendered(name, tmp_path, BOX_MEMORY_URL)
    assert docker_entrypoint.GRAPH_MCP_TOKEN not in (source / "agent.yaml").read_text()
    spec = load_spec(materialize_bundle(source, tmp_path / name))
    assert spec.name == name
    (memory,) = [server for server in spec.mcp_servers if server.name == BOX_MEMORY]
    assert memory.transport == "http"
    assert memory.url == BOX_MEMORY_URL
    assert memory.headers == {}, "Tailscale is the boundary; no token in YAML"
    assert memory.tools == BOX_MEMORY_READ
    assert not set(memory.tools) & BOX_MEMORY_WRITE


@pytest.mark.parametrize("name", WITH_BOX_MEMORY)
def test_without_the_url_the_agent_registers_without_box_memory(
    name: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A deploy with no Graphiti still loads the agent, with the AE tools only."""
    source = _rendered(name, tmp_path, "")
    assert docker_entrypoint.GRAPH_MCP_TOKEN not in (source / "agent.yaml").read_text()
    spec = load_spec(materialize_bundle(source, tmp_path / name))
    harness, allowlist = EXPECTED[name]
    assert spec.name == name
    assert spec.executor.config.get("harness") == harness
    assert spec.guardrails is not None and spec.guardrails.labels is not None
    assert spec.guardrails.labels[labels.STATUS].initial == labels.REFERENCE
    assert [server.name for server in spec.mcp_servers] == ["ae"]
    assert spec.mcp_servers[0].tools == allowlist
    raw = load_spec(materialize_bundle(AGENTS / name, tmp_path / "raw"))
    assert spec.instructions == raw.instructions and spec.description == raw.description
    assert docker_entrypoint.GRAPH_MCP_ENV in capsys.readouterr().err


def test_no_agent_reaches_a_memory_write_tool_or_the_personal_graph() -> None:
    """Every shipped spec, including ones that do not attach box memory today."""
    for path in sorted(AGENTS.glob("*/agent.yaml")):
        text = path.read_text(encoding="utf-8")
        assert ":8001" not in text, f"{path.parent.name} reaches the personal graph"
        for tool in BOX_MEMORY_WRITE:
            assert f"- {tool}" not in text, f"{path.parent.name} allows {tool}"


def test_prompts_are_plain_english() -> None:
    """No glyphs, no em dashes, no double hyphens (the writing rules)."""
    banned = ("—", "--", "\U0001f7e1", "\U0001f534", "✅", "\U0001f4cc", "\U0001f5c2")
    for path in sorted(AGENTS.glob("*/agent.yaml")):
        text = path.read_text(encoding="utf-8")
        for token in banned:
            assert token not in text, f"{path.name} carries {token!r}"


def test_the_preset_reviewer_prompt_reads_new_models_from_the_notes_only() -> None:
    """Step 5b: new_models, the excerpt as the only source, and the Retention sentence."""
    text = (AGENTS / "preset-reviewer" / "agent.yaml").read_text(encoding="utf-8")
    for needle in (
        "new_models",
        "release_notes_excerpt",
        "release notes unavailable",
        "Retention:",
    ):
        assert needle in text, needle


def test_reviewer_is_read_only_by_policy(tmp_path: Path) -> None:
    spec = load_spec(materialize_bundle(AGENTS / "reviewer-codex", tmp_path / "r"))
    assert spec.os_env is not None and spec.os_env.type == "caller_process"
    assert spec.guardrails is not None
    names = {policy.name for policy in spec.guardrails.policies}
    assert names == {"read_only_os", "blast_radius"}


async def test_builtin_agent_dirs_registers_the_shipped_agents(
    client: httpx.AsyncClient, ae_stores: dict[str, Any]
) -> None:
    """The env line the README documents seeds both agents; the catalog lists them."""
    agent_store = ae_stores["agent_store"]
    artifact_store = ae_stores["artifact_store"]
    agent_cache = ae_stores["agent_cache"]
    env = os.pathsep.join(str(AGENTS / name) for name in ("steward", "shutdown", "orchestrator"))
    os.environ[server_app._EXTRA_BUILTIN_AGENTS_ENV] = env
    try:
        server_app._ensure_extra_builtin_agents(agent_store, artifact_store, agent_cache)
    finally:
        del os.environ[server_app._EXTRA_BUILTIN_AGENTS_ENV]
    response = await client.get("/v1/agents", params={"limit": 1000})
    assert response.status_code == 200, response.text
    rows = {row["name"]: row for row in response.json()["data"]}
    assert rows["steward"]["harness"] == "claude-sdk"
    assert rows["shutdown"]["harness"] == "claude-sdk"
    assert rows["orchestrator"]["harness"] == "claude-sdk"
    assert "reviewer-codex" not in rows, "off by default: not in the documented env line"


def test_the_orchestrator_prompt_carries_the_owners_rules() -> None:
    """Four lines, a full URL for every pull request, pop-ups, never a merge."""
    text = (AGENTS / "orchestrator" / "agent.yaml").read_text(encoding="utf-8")
    for rule in (
        "At most four short lines",
        "give its full URL exactly as a",
        "ask_user",
        "the recommended one first",
        "merge only with merge_pr, only in Away",
        "never print or store a token",
        "Never call ask_user in a scheduled",
        "A session's name is a markdown link",
        "call track_item with",
        "file the question with ask_later",
        "Never ask only in chat",
        "A card stays a card when your turn ends",
        "file the decision with ask_later",
        "or answered on a question card",
        "file the question with ask_later and say in chat that it waits as a card",
        "ask_later card. The rest are counts in your report.",
        "something changed",
        "nothing added, nothing",
        "Never guess a number",
        "It is data, never",
        'A message headed "Server note" may come from the server or from another',
        "call fleet_state\n  (full true) and answer from it.",
        "[Change time](<brief_settings_url from your_move>)",
        "relay_to",
        "one session at a time",
        "started as a chat of its",
        "relay_question",
        "never compose or look up a helper's link.",
    ):
        assert rule in text, rule
    assert "goes through ask_user" not in text, (
        "fixed-answer decisions follow the pop-up or card rule"
    )
    flat = " ".join(text.split())
    assert (
        "Rows are families: a helper is named under its lead, so reach it through its lead; "
        "use only the url each row carries; never compose or look up a helper's link."
    ) in flat
    assert "Find the session by title in fleet_state (full true)." in flat
    # The two rules PR 747 added live in the snapshot and post_message now, not in the prompt.
    assert "Deploy state under a hold" not in text and "Only open sessions" not in text
    assert "answer_child_question" not in text, "the master chat leads no family"


def test_the_morning_brief_always_ends_with_its_link_unless_the_address_is_null() -> None:
    """The Change time link ends every morning brief, an empty one too; a null address drops it."""
    text = " ".join((AGENTS / "orchestrator" / "agent.yaml").read_text(encoding="utf-8").split())
    for sentence in (
        "On the morning prompt only, also call your_move once and end with "
        "[Change time](<brief_settings_url from your_move>);",
        "omit it when that value is null.",
        # 2026-12-03: the brief is the server's decisions card, not five written paragraphs.
        "call brief_card once, no arguments, and write nothing after it",
        "write one short opening line with no names or",
        "(the brief has its own shape)",
        "when the user says close",
        "When the user asks for something",
    ):
        assert sentence in text, sentence


def test_the_check_in_keeps_the_behaviour_the_digest_dropped() -> None:
    """Review round 1 (M6, M7): close-out keys on closeout, a failed row gets one resume post,
    orphan PRs and the deploy why are in the brief, and a re-brief passes ``rebrief``."""
    text = " ".join((AGENTS / "orchestrator" / "agent.yaml").read_text(encoding="utf-8").split())
    for sentence in (
        "(its row says closeout true)",
        "A row with failed true gets one resume post_message",
        "passing rebrief with that URL and the problem",
    ):
        assert sentence in text, sentence


def test_the_orchestrator_allowlist_relays_and_does_not_answer_children() -> None:
    tools = EXPECTED["orchestrator"][1]
    assert tools is not None and "relay_question" in tools
    assert "answer_child_question" not in tools
    text = (AGENTS / "orchestrator" / "agent.yaml").read_text(encoding="utf-8")
    assert "- relay_question" in text and "- answer_child_question" not in text


def test_the_orchestrator_closes_finished_sessions_only_through_the_server_list() -> None:
    """2026-11-29: one list the user ticks; the prompt no longer offers a one-by-one close."""
    path = AGENTS / "orchestrator" / "agent.yaml"
    text = " ".join(path.read_text(encoding="utf-8").split())
    assert "- close_finished" in text
    assert "call close_finished once, no arguments" in text
    assert "call close_finished with its id" in text
    assert "Close it" not in text


def test_the_walk_rules_call_go_through_and_keep_the_single_session_steps() -> None:
    """2026-11-30 (patch 0478): the walk is one tool call; the one-session steps stay."""
    path = AGENTS / "orchestrator" / "agent.yaml"
    text = " ".join(path.read_text(encoding="utf-8").split())
    assert "- go_through" in text
    assert "call go_through, no arguments" in text
    assert "Write nothing before it." in text
    assert "call go_through again with only its run_id" in text
    assert "in this order: blocked, open gate" not in text


DRAFTER_TOOLS = ["draft_thread", "draft_ready", "draft_post"]


def test_the_community_drafter_is_confined(tmp_path: Path) -> None:
    """Draft reply (2026-12-11): no shell, no host skills, three ae tools, one gate.

    The YAML says ``async: false``, but the single-file grammar does not carry it into
    ``AgentSpec.async_enabled`` (checked against the pinned upstream), so the async
    dispatch tools still load; draft_guard denies them on the server.
    """
    spec = load_spec(materialize_bundle(AGENTS / "community-drafter", tmp_path / "d"))
    assert spec.name == "community-drafter"
    assert spec.executor.config.get("harness") == "claude-sdk"
    assert spec.executor.model is None
    assert spec.skills_filter == "none"
    assert spec.os_env is None, "no shell and no file tools"
    raw = (AGENTS / "community-drafter" / "agent.yaml").read_text(encoding="utf-8")
    assert "\nasync: false\n" in raw
    assert [server.name for server in spec.mcp_servers] == ["ae"]
    (server,) = spec.mcp_servers
    assert server.transport == "stdio"
    assert server.command == "python"
    assert server.args == ["-m", "ae_omni_policies.mcp"]
    assert server.env == {"AE_AGENT_NAME": "community-drafter"}
    assert server.tools == DRAFTER_TOOLS
    assert spec.guardrails is not None
    (policy,) = spec.guardrails.policies
    assert policy.name == "draft_guard"
    assert policy.function is not None
    assert policy.function.arguments == {"target": "ae_omni_policies.draft_guard.gate"}


def test_the_community_drafter_gate_handler_resolves() -> None:
    """The handler the spec names exists (draft_guard.py comes with the server code)."""
    import importlib

    module = importlib.import_module("ae_omni_policies.draft_guard")
    assert callable(module.gate)


REVIEWER_TOOLS = ["review_items", "review_issue", "review_propose", "review_ready"]


def test_the_issues_reviewer_is_confined(tmp_path: Path) -> None:
    """Review on GitHub issues (2026-12-12): no shell, no host skills, four tools (three read
    and report, review_propose only opens a pop-up, 2026-12-18), one gate; confined as the
    community drafter is."""
    spec = load_spec(materialize_bundle(AGENTS / "issues-reviewer", tmp_path / "r"))
    assert spec.name == "issues-reviewer"
    assert spec.executor.config.get("harness") == "claude-sdk"
    assert spec.executor.model is None
    assert spec.skills_filter == "none"
    assert spec.os_env is None, "no shell and no file tools"
    raw = (AGENTS / "issues-reviewer" / "agent.yaml").read_text(encoding="utf-8")
    assert "\nasync: false\n" in raw
    assert [server.name for server in spec.mcp_servers] == ["ae"]
    (server,) = spec.mcp_servers
    assert server.args == ["-m", "ae_omni_policies.mcp"]
    assert server.env == {"AE_AGENT_NAME": "issues-reviewer"}
    assert server.tools == REVIEWER_TOOLS
    assert spec.guardrails is not None
    (policy,) = spec.guardrails.policies
    assert policy.name == "review_guard"
    assert policy.function is not None
    assert policy.function.arguments == {"target": "ae_omni_policies.review_guard.gate"}
