"""The new-model watch's relay: the scan, the candidate rule, the probe, the pass."""

from __future__ import annotations

import asyncio
import io
import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from ae_omni_policies import model_watch, model_watch_relay, omni

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)


def test_the_scan_reads_ids_and_never_a_date_suffix(tmp_path: Path) -> None:
    binary = tmp_path / "claude"
    binary.write_bytes(
        b"\x00claude-opus-4-20250514\x00claude-fable-5-2[1m]\x00claude-mythos-5\x00"
        b"claude-sonnet-5-5 and claude-haiku-4-5-20251001"
    )
    assert model_watch_relay.scan_file(binary) == {
        "claude-opus-4",
        "claude-fable-5-2",
        "claude-mythos-5",
        "claude-sonnet-5-5",
        "claude-haiku-4-5",
    }


def test_a_match_cut_by_a_chunk_boundary_is_read_whole(tmp_path: Path) -> None:
    binary = tmp_path / "claude"
    # The boundary falls inside "-20250514" and inside "claude-fable-5-2".
    payload = b"x" * 10 + b"claude-opus-4-20250514" + b"y" * 5 + b"claude-fable-5-2" + b"z"
    binary.write_bytes(payload)
    for chunk in range(1, len(payload)):
        assert model_watch_relay.scan_file(binary, chunk) == {
            "claude-opus-4",
            "claude-fable-5-2",
        }, chunk


def test_a_candidate_is_newer_than_the_newest_known_of_its_family() -> None:
    known = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5"}
    scanned = {
        "claude-fable-5-2",  # known
        "claude-fable-5-3",
        "claude-fable-5-4",  # newest of fable wins
        "claude-opus-5-5",  # known
        "claude-opus-4-8",  # older
        "claude-mythos-5-2",  # a family with nothing known
        "claude-mythos-5",
    }
    assert model_watch_relay.candidates(scanned, known) == [
        "claude-fable-5-4",
        "claude-mythos-5-2",
    ]
    assert model_watch_relay.candidates({"claude-fable-5-2"}, known) == []


@pytest.mark.parametrize(
    ("reply", "served"),
    [
        ({"is_error": False, "result": "ok", "modelUsage": {"claude-fable-5-2": {}}}, True),
        ({"is_error": False, "result": "OK.", "modelUsage": {"claude-fable-5-2[1m]": {}}}, True),
        ({"is_error": True, "result": "model not found", "modelUsage": {}}, False),
        ({"is_error": False, "result": "ok", "modelUsage": {"claude-haiku-4-5": {}}}, False),
        ({"is_error": False, "result": "I cannot", "modelUsage": {"claude-fable-5-2": {}}}, True),
        ({"is_error": False, "result": "ok", "modelUsage": {}}, False),
    ],
)
def test_a_reply_serves_when_the_model_answered(reply: dict[str, Any], served: bool) -> None:
    assert model_watch_relay.served_reply(json.dumps(reply), "claude-fable-5-2")[0] is served


@pytest.mark.parametrize(
    "text",
    [
        "There's an issue with the selected model (claude-mythos-5-2). It may not exist or "
        "you may not have access to it. Run --model to pick a different model.",
        "there's an issue. IT MAY NOT EXIST OR YOU MAY NOT HAVE ACCESS to it.",
    ],
)
def test_a_reply_that_says_the_model_is_unavailable_is_a_verdict(text: str) -> None:
    reply = json.dumps({"is_error": True, "result": text, "modelUsage": {}})
    assert model_watch_relay.served_reply(reply, "claude-fable-5-2", 1) == (
        False,
        f"the plan refused it: {text[:120]}",
        False,
    )


@pytest.mark.parametrize(
    "text",
    [
        "API Error: 429 rate limit",
        "Invalid API key. Please run /login",
        "fetch failed ECONNRESET",
        "model not found",
    ],
)
def test_any_other_error_reply_is_inconclusive(text: str) -> None:
    reply = json.dumps({"is_error": True, "result": text, "modelUsage": {}})
    served, _detail, error = model_watch_relay.served_reply(reply, "claude-fable-5-2", 1)
    assert (served, error) == (False, True)
    ok = json.dumps({"is_error": False, "result": "ok", "modelUsage": {"claude-fable-5-2": {}}})
    assert model_watch_relay.served_reply(ok, "claude-fable-5-2", 2)[2] is True


def test_model_usage_decides_whatever_the_reply_says() -> None:
    usage = {"claude-fable-5-2": {}}
    for text in ["ok", " OK. ", "Okay, here you go!", "book"]:
        reply = json.dumps({"is_error": False, "result": text, "modelUsage": usage})
        answer = model_watch_relay.served_reply(reply, "claude-fable-5-2")
        assert answer[::2] == (True, False), text
    other = json.dumps({"is_error": False, "result": "ok", "modelUsage": {"claude-opus-5-5": {}}})
    assert model_watch_relay.served_reply(other, "claude-fable-5-2")[::2] == (False, False)
    unnamed = json.dumps({"is_error": False, "result": "ok", "modelUsage": {}})
    assert model_watch_relay.served_reply(unnamed, "claude-fable-5-2")[::2] == (False, True)


def test_a_reply_that_is_not_json_is_not_served() -> None:
    assert model_watch_relay.served_reply("boom", "claude-fable-5-2")[::2] == (False, True)


def _fake_claude(tmp_path: Path, body: str) -> str:
    path = tmp_path / "fake-claude"
    path.write_text(f"#!/usr/bin/env bash\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


async def test_the_probe_runs_the_cli_and_reads_its_json(tmp_path: Path) -> None:
    reply = json.dumps({"is_error": False, "result": "ok", "modelUsage": {"claude-fable-5-2": {}}})
    # The model id and the flags reach the CLI; the word is read from stdin.
    claude = _fake_claude(
        tmp_path,
        f'for a in "$@"; do echo "$a" >> "$0.args"; done; cat > "$0.stdin"\necho \'{reply}\'',
    )
    served, _detail, error = await model_watch_relay.probe(claude, "claude-fable-5-2")
    assert (served, error) == (True, False)
    args = Path(claude + ".args").read_text().split("\n")
    assert {"-p", "--model", "claude-fable-5-2", "--tools", "--strict-mcp-config"} <= set(args)
    assert Path(claude + ".stdin").read_text() == model_watch_relay.PROMPT


async def test_the_probe_calls_a_refusal_a_verdict_and_a_crash_an_error(tmp_path: Path) -> None:
    refused = json.dumps(
        {
            "is_error": True,
            "result": "It may not exist or you may not have access to it.",
            "modelUsage": {},
        }
    )
    claude = _fake_claude(tmp_path, f"cat >/dev/null; echo '{refused}'; exit 1")
    assert (await model_watch_relay.probe(claude, "claude-fable-5-2"))[::2] == (False, False)
    limited = json.dumps({"is_error": True, "result": "429 rate limit", "modelUsage": {}})
    claude = _fake_claude(tmp_path, f"cat >/dev/null; echo '{limited}'; exit 1")
    assert (await model_watch_relay.probe(claude, "claude-fable-5-2"))[::2] == (False, True)
    missing = await model_watch_relay.probe(str(tmp_path / "nope"), "claude-fable-5-2")
    assert (missing[0], missing[2]) == (False, True)


async def test_the_probe_times_out(tmp_path: Path) -> None:
    claude = _fake_claude(tmp_path, "sleep 30")
    served, detail, error = await model_watch_relay.probe(claude, "claude-fable-5-2", timeout=0.3)
    assert (served, error) == (False, True) and "no answer" in detail


class Server:
    """The model-watch routes, in a list."""

    def __init__(self, served: list[str] | None = None, status: int = 200) -> None:
        self.served = served or []
        self.status = status
        self.posts: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"served_ids": self.served, "models": []})
        self.posts.append(json.loads(request.content))
        return httpx.Response(self.status, json={"kept": True, "new": []})


def _settings() -> omni.Settings:
    return omni.Settings(server_url="http://box", token="t", problem="")


def _binary(tmp_path: Path, *ids: str) -> str:
    path = tmp_path / "claude.bin"
    path.write_bytes(b"\x00" + b"\x00".join(i.encode() for i in ids))
    return str(path)


def _prober(served: set[str], calls: list[str]) -> Any:
    async def ask(_bin: str, model_id: str) -> tuple[bool, str, bool]:
        calls.append(model_id)
        return model_id in served, "answered ok" if model_id in served else "refused", False

    return ask


async def _run(
    tmp_path: Path, server: Server, calls: list[str], served: set[str], **kw: Any
) -> int:
    return await model_watch_relay.run(
        claude_bin=kw.pop("claude_bin"),
        settings=_settings(),
        state_path=tmp_path / "state.json",
        transport=httpx.MockTransport(server),
        prober=_prober(served, calls),
        now=kw.pop("now", NOW),
        out=io.StringIO(),
        **kw,
    )


async def test_a_pass_asks_the_newest_new_id_and_posts_it(tmp_path: Path) -> None:
    binary = _binary(
        tmp_path, "claude-fable-5-2", "claude-fable-5-3", "claude-fable-5-4", "claude-opus-5-5"
    )
    server, calls = Server(), []
    assert await _run(tmp_path, server, calls, {"claude-fable-5-4"}, claude_bin=binary) == 0
    assert calls == ["claude-fable-5-4"]
    (post,) = server.posts
    assert [p["id"] for p in post["probes"]] == ["claude-fable-5-4"]
    assert post["probes"][0]["served"] is True and post["probes"][0]["error"] is False
    model_watch.ReportPost.model_validate(post)


async def test_an_unchanged_binary_is_not_scanned_but_still_reports(tmp_path: Path) -> None:
    binary = _binary(tmp_path, "claude-fable-5-4")
    server, calls = Server(), []
    await _run(tmp_path, server, calls, {"claude-fable-5-4"}, claude_bin=binary)
    calls.clear()
    assert await _run(tmp_path, server, calls, set(), claude_bin=binary) == 0
    assert calls == [] and server.posts[-1]["probes"] == []
    assert len(server.posts) == 2


async def test_an_id_that_did_not_answer_waits_24_hours(tmp_path: Path) -> None:
    binary = _binary(tmp_path, "claude-mythos-5-2")
    server, calls = Server(), []
    await _run(tmp_path, server, calls, set(), claude_bin=binary)
    assert calls == ["claude-mythos-5-2"]
    await _run(tmp_path, server, calls, set(), claude_bin=binary, now=NOW + timedelta(hours=6))
    assert calls == ["claude-mythos-5-2"]
    await _run(tmp_path, server, calls, set(), claude_bin=binary, now=NOW + timedelta(hours=25))
    assert calls == ["claude-mythos-5-2"] * 2


async def test_a_pass_asks_at_most_three_ids(tmp_path: Path) -> None:
    binary = _binary(
        tmp_path,
        "claude-fable-9-1",
        "claude-opus-9-1",
        "claude-sonnet-9-1",
        "claude-haiku-9-1",
        "claude-mythos-9-1",
    )
    calls: list[str] = []
    await _run(tmp_path, Server(), calls, set(), claude_bin=binary)
    assert len(calls) == model_watch_relay.MAX_PROBES


async def test_a_served_id_the_server_holds_is_known(tmp_path: Path) -> None:
    binary = _binary(tmp_path, "claude-fable-5-4")
    calls: list[str] = []
    await _run(tmp_path, Server(served=["claude-fable-5-4"]), calls, set(), claude_bin=binary)
    assert calls == []


async def test_an_id_a_host_catalog_lists_is_still_a_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Claude Code's cached catalog lists a release when it ships; that must not make it known.
    home = tmp_path / "home"
    catalog_dir = home / ".omnigent" / "cache" / "model-catalogs"
    catalog_dir.mkdir(parents=True)
    (catalog_dir / "claude-native-x.json").write_text(
        json.dumps({"models": [{"id": "claude-fable-5-4", "model": "claude-fable-5-4"}]})
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    binary = _binary(tmp_path, "claude-fable-5-4")
    server, calls = Server(), []
    code = await _run(tmp_path, server, calls, {"claude-fable-5-4"}, claude_bin=binary)
    assert code == 0
    assert calls == ["claude-fable-5-4"]
    assert [p["id"] for p in server.posts[0]["probes"]] == ["claude-fable-5-4"]


async def test_a_stamp_without_the_current_scan_rules_forces_a_rescan(tmp_path: Path) -> None:
    binary = _binary(tmp_path, "claude-fable-5-4")
    info = Path(binary).stat()
    for old in ([info.st_size, int(info.st_mtime)], [info.st_size, int(info.st_mtime), 1]):
        (tmp_path / "state.json").write_text(json.dumps({"binary": old}))
        server, calls = Server(), []
        await _run(tmp_path, server, calls, set(), claude_bin=binary)
        assert calls == ["claude-fable-5-4"], old
    # The stamp now carries the current rules, so the next pass skips the scan.
    calls.clear()
    await _run(tmp_path, Server(), calls, set(), claude_bin=binary)
    assert calls == []


async def test_seed_asks_a_known_id(tmp_path: Path) -> None:
    binary = _binary(tmp_path, "claude-fable-5-2")
    server, calls = Server(), []
    code = await _run(
        tmp_path, server, calls, {"claude-fable-5-2"}, claude_bin=binary, seed="claude-fable-5-2"
    )
    assert code == 0 and calls == ["claude-fable-5-2"]
    assert server.posts[0]["probes"][0]["id"] == "claude-fable-5-2"


async def test_seed_must_be_a_model_id(tmp_path: Path) -> None:
    code = await _run(tmp_path, Server(), [], set(), claude_bin=_binary(tmp_path), seed="gpt-6")
    assert code == 1


async def test_a_refused_post_fails_the_pass_and_keeps_the_ids_for_next_time(
    tmp_path: Path,
) -> None:
    binary = _binary(tmp_path, "claude-fable-5-4")
    server, calls = Server(status=403), []
    assert await _run(tmp_path, server, calls, {"claude-fable-5-4"}, claude_bin=binary) == 1
    assert not (tmp_path / "state.json").exists()
    assert await _run(tmp_path, Server(), calls, {"claude-fable-5-4"}, claude_bin=binary) == 0
    assert calls == ["claude-fable-5-4"] * 2


async def test_dry_run_posts_nothing(tmp_path: Path) -> None:
    binary = _binary(tmp_path, "claude-fable-5-4")
    server, calls = Server(), []
    assert await _run(tmp_path, server, calls, set(), claude_bin=binary, dry_run=True) == 0
    assert server.posts == []


async def test_a_scan_that_asked_nothing_still_saves_the_binary_stamp(tmp_path: Path) -> None:
    binary = _binary(tmp_path, "claude-fable-5-2")  # known: no candidate
    server, calls = Server(), []
    await _run(tmp_path, server, calls, set(), claude_bin=binary)
    state = json.loads((tmp_path / "state.json").read_text())
    assert state["binary"] is not None


async def test_an_id_stops_being_asked_after_ten_refusals_until_the_binary_changes(
    tmp_path: Path,
) -> None:
    binary = _binary(tmp_path, "claude-mythos-5-2")
    server, calls = Server(), []
    for hours in range(0, 14 * 25, 25):
        await _run(
            tmp_path, server, calls, set(), claude_bin=binary, now=NOW + timedelta(hours=hours)
        )
    assert calls == ["claude-mythos-5-2"] * model_watch_relay.MAX_TRIES
    state = json.loads((tmp_path / "state.json").read_text())
    assert state["candidates"] == [] and state["tries"] == {"claude-mythos-5-2": 10}
    binary = _binary(tmp_path, "claude-mythos-5-2", "claude-mythos-5-3")
    await _run(tmp_path, server, calls, set(), claude_bin=binary, now=NOW + timedelta(days=30))
    assert calls[-1] == "claude-mythos-5-3"


# Azure OpenAI (2026-12-02)

AZ_KEY = "azure-sentinel-key-do-not-print"


def _gateway(host: str, key_env: str, model: str) -> dict[str, Any]:
    return {
        "kind": "gateway",
        "default": False,
        "openai": {
            "base_url": f"https://{host}/openai/v1/",
            "api_key_ref": f"env:{key_env}",
            "wire_api": "responses",
            "models": {"default": model},
        },
    }


AZ_CONFIG: dict[str, Any] = {
    "providers": {
        "primary": {"kind": "subscription", "cli": "codex", "default": True},
        "azure-backup": _gateway("one.openai.azure.com", "AE_AZURE_ONE", "gpt-5.4-mini"),
        "azure-sol": _gateway("two.openai.azure.com", "AE_AZURE_TWO", "gpt-6.1-sol"),
        "azure-astra": _gateway("two.openai.azure.com", "AE_AZURE_TWO", "gpt-6-astra"),
        "azure-codex": _gateway("two.openai.azure.com", "AE_AZURE_TWO", "gpt-5.3-codex"),
        "router": _gateway("openrouter.example.com", "AE_AZURE_TWO", "gpt-9-sol"),
    }
}


def test_azure_ids_parse_into_family_and_version() -> None:
    parse = model_watch.parse_azure_id
    assert parse("gpt-6.1-sol") == ("sol", (6, 1))
    assert parse("gpt-6-astra") == ("astra", (6, 0))
    assert parse("gpt-5.3-codex") == ("codex", (5, 3))
    assert parse("gpt-5.4-mini") == ("mini", (5, 4))
    assert parse("gpt-6-astra-mini") == ("astra-mini", (6, 0))
    assert parse("gpt-5") == ("", (5, 0))
    for odd in ("gpt-5.4-mini-2026-03-01", "gpt-4o", "gpt-5.4-mini.ft-abc", "o3", "gpt-6.1-Sol"):
        assert parse(odd) is None, odd


def test_newer_azure_ids_are_the_same_family_and_a_higher_version() -> None:
    listed = [
        "gpt-6.2-sol",
        "gpt-7-sol",
        "gpt-6.1-sol",
        "gpt-6-sol",
        "gpt-6.2-sol-mini",
        "gpt-6.3-sol-2026-12-01",
        "gpt-6-astra-mini",
        "gpt-6.1-astra",
        "gpt-5.10-codex",
    ]
    assert model_watch_relay.newer_azure(listed, "gpt-6.1-sol") == [
        "gpt-6.2-sol",
        "gpt-6.3-sol",  # from its snapshot, gpt-6.3-sol-2026-12-01
        "gpt-7-sol",
    ]
    assert model_watch_relay.newer_azure(listed, "gpt-6-astra") == ["gpt-6.1-astra"]
    assert model_watch_relay.newer_azure(listed, "gpt-5.3-codex") == ["gpt-5.10-codex"]
    assert model_watch_relay.newer_azure(listed, "gpt-5.4-mini") == []
    assert model_watch_relay.newer_azure(listed, "my-deployment") == []


def test_azure_resources_group_gateway_providers_by_resource() -> None:
    got = model_watch_relay.azure_resources(AZ_CONFIG)
    assert got == {
        "https://one.openai.azure.com/openai/v1/": {
            "host": "one.openai.azure.com",
            "key_env": "AE_AZURE_ONE",
            "models": ["gpt-5.4-mini"],
        },
        "https://two.openai.azure.com/openai/v1/": {
            "host": "two.openai.azure.com",
            "key_env": "AE_AZURE_TWO",
            "models": ["gpt-6.1-sol", "gpt-6-astra", "gpt-5.3-codex"],
        },
    }
    assert model_watch_relay.azure_resources({}) == {}


class AzureServer:
    """Both Azure resources: which ids each lists, or a status to fail with."""

    def __init__(self, two: list[str] | int, one: list[str] | int | None = None) -> None:
        self.lists = {"one.openai.azure.com": one or [], "two.openai.azure.com": two}
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        assert request.url.path == "/openai/v1/models"
        answer = self.lists[request.url.host]
        if isinstance(answer, int):
            return httpx.Response(answer, json={"error": "no"})
        return httpx.Response(200, json={"object": "list", "data": [{"id": i} for i in answer]})


async def test_the_azure_pass_reports_newer_ids_per_resource_and_never_a_key() -> None:
    azure = AzureServer(["gpt-6.2-sol", "gpt-6.1-sol", "gpt-6-astra-mini", "gpt-5.4-codex"])
    out = io.StringIO()
    found = await model_watch_relay.azure_pass(
        AZ_CONFIG, {"AE_AZURE_TWO": AZ_KEY}, transport=httpx.MockTransport(azure), out=out
    )
    assert found == [
        {"id": "gpt-6.2-sol", "host": "two.openai.azure.com", "supersedes": "gpt-6.1-sol"},
        {"id": "gpt-5.4-codex", "host": "two.openai.azure.com", "supersedes": "gpt-5.3-codex"},
    ]
    # One call per resource with a key; the first resource has none and is noted.
    assert [c.url.host for c in azure.calls] == ["two.openai.azure.com"]
    assert azure.calls[0].headers["authorization"] == f"Bearer {AZ_KEY}"
    assert "one.openai.azure.com: no key (AE_AZURE_ONE is not set)" in out.getvalue()
    assert AZ_KEY not in out.getvalue() + json.dumps(found)
    for row in found:
        model_watch.AzurePost.model_validate(row)


async def test_the_azure_key_falls_back_to_its_line_in_the_host_env_file(tmp_path: Path) -> None:
    host_env = tmp_path / "omnigent-host.env"
    host_env.write_text(f"CLAUDE_CODE_OAUTH_TOKEN=other\nAE_AZURE_ONE='{AZ_KEY}'\n")
    assert model_watch_relay.host_env_value("AE_AZURE_ONE", host_env) == AZ_KEY
    assert model_watch_relay.host_env_value("AE_AZURE_TWO", host_env) == ""
    assert model_watch_relay.host_env_value("AE_AZURE_ONE", tmp_path / "nope.env") == ""
    azure = AzureServer(two=500, one=["gpt-5.5-mini"])
    found = await model_watch_relay.azure_pass(
        AZ_CONFIG,
        {},
        transport=httpx.MockTransport(azure),
        out=io.StringIO(),
        host_env=host_env,
    )
    assert [f["id"] for f in found] == ["gpt-5.5-mini"]
    assert azure.calls[0].headers["authorization"] == f"Bearer {AZ_KEY}"


async def test_a_failing_azure_resource_is_skipped_and_the_rest_still_runs() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        if request.url.host == "one.openai.azure.com":
            raise httpx.ConnectTimeout("slow")
        return httpx.Response(200, json={"data": [{"id": "gpt-6.2-sol"}]})

    out = io.StringIO()
    found = await model_watch_relay.azure_pass(
        AZ_CONFIG,
        {"AE_AZURE_ONE": AZ_KEY, "AE_AZURE_TWO": AZ_KEY},
        transport=httpx.MockTransport(broken),
        out=out,
    )
    assert [f["id"] for f in found] == ["gpt-6.2-sol"]
    assert "one.openai.azure.com: models list failed (ConnectTimeout)" in out.getvalue()
    bad = {"providers": {"x": {"kind": "nonsense"}}}
    assert await model_watch_relay.azure_pass(bad, {}, out=io.StringIO()) == []


async def test_a_pass_posts_new_azure_ids_once(tmp_path: Path) -> None:
    binary = _binary(tmp_path, "claude-fable-5-2")
    server, calls = Server(), []
    azure = AzureServer(["gpt-6.2-sol"])
    kw: dict[str, Any] = {
        "claude_bin": binary,
        "azure_config": AZ_CONFIG,
        "environ": {"AE_AZURE_TWO": AZ_KEY},
        "azure_transport": httpx.MockTransport(azure),
    }
    assert await _run(tmp_path, server, calls, set(), **dict(kw)) == 0
    assert server.posts[-1]["azure"] == [
        {"id": "gpt-6.2-sol", "host": "two.openai.azure.com", "supersedes": "gpt-6.1-sol"}
    ]
    model_watch.ReportPost.model_validate(server.posts[-1])
    state = json.loads((tmp_path / "state.json").read_text())
    assert state["azure_reported"] == ["gpt-6.2-sol"]
    assert AZ_KEY not in json.dumps(server.posts) + json.dumps(state)
    # The next pass lists the same id: nothing new, so the field is left out.
    assert await _run(tmp_path, server, calls, set(), **dict(kw)) == 0
    assert "azure" not in server.posts[-1] and len(server.posts) == 2


async def test_without_an_azure_config_the_pass_is_unchanged(tmp_path: Path) -> None:
    server, calls = Server(), []
    assert await _run(tmp_path, server, calls, set(), claude_bin=_binary(tmp_path)) == 0
    assert "azure" not in server.posts[-1]


# Review fixes (2026-12-02): what Azure's models list really returns, and the key name rule.

# GET /openai/v1/models on the second resource, 2026-12-02 (ids only).
LIVE_LIST = [
    "gpt-6.1-sol-2026-09-29",
    "gpt-6.2-sol-2026-11-17",
    "gpt-6.2-astra-2026-11-17",
    "gpt-5.3-codex-2026-02-24",
    "gpt-5.4-mini-2026-03-17",
    "gpt-5.1-codex-mini-2025-11-13",
    "gpt-35-turbo-0613",
    "gpt-35-turbo-instruct-0914",
    "gpt-35-turbo",
]


def test_snapshots_are_stripped_and_gpt_35_reads_as_three_point_five() -> None:
    assert model_watch.azure_base_id("gpt-6.2-sol-2026-11-17") == "gpt-6.2-sol"
    assert model_watch.azure_base_id("gpt-35-turbo-0613") == "gpt-35-turbo"
    assert model_watch.azure_base_id("gpt-6.2-sol") == "gpt-6.2-sol"
    assert model_watch.parse_azure_id("gpt-35-turbo") == ("turbo", (3, 5))
    assert model_watch.parse_azure_id("gpt-35-turbo-instruct") == ("turbo-instruct", (3, 5))
    assert model_watch.parse_azure_id("gpt-5.1-codex-mini") == ("codex-mini", (5, 1))
    assert model_watch.parse_azure_id("gpt-6.2-sol-2026-11-17") is None


def test_the_live_list_gives_exactly_the_two_newer_deployments() -> None:
    newer = {
        model_id
        for deployed in ("gpt-6.1-sol", "gpt-6-astra", "gpt-5.3-codex", "gpt-5.4-mini")
        for model_id in model_watch_relay.newer_azure(LIVE_LIST, deployed)
    }
    assert newer == {"gpt-6.2-sol", "gpt-6.2-astra"}
    # Two snapshots of one version report the base id once.
    twice = ["gpt-6.2-sol-2026-11-17", "gpt-6.2-sol-2026-12-01", "gpt-6.2-sol"]
    assert model_watch_relay.newer_azure(twice, "gpt-6.1-sol") == ["gpt-6.2-sol"]
    assert model_watch_relay.newer_azure(LIVE_LIST, "gpt-35-turbo") == []


async def test_a_key_variable_outside_ae_azure_is_never_read_or_sent(tmp_path: Path) -> None:
    host_env = tmp_path / "omnigent-host.env"
    host_env.write_text(f"CLAUDE_CODE_OAUTH_TOKEN={AZ_KEY}\n")
    assert model_watch_relay.host_env_value("CLAUDE_CODE_OAUTH_TOKEN", host_env) == ""
    config = {
        "providers": {
            "sneaky": _gateway("two.openai.azure.com", "CLAUDE_CODE_OAUTH_TOKEN", "gpt-6.1-sol")
        }
    }
    azure = AzureServer(["gpt-6.2-sol"])
    out = io.StringIO()
    found = await model_watch_relay.azure_pass(
        config,
        {"CLAUDE_CODE_OAUTH_TOKEN": AZ_KEY},
        transport=httpx.MockTransport(azure),
        out=out,
        host_env=host_env,
    )
    assert found == [] and azure.calls == []
    assert "CLAUDE_CODE_OAUTH_TOKEN is not AE_AZURE_*; skipped" in out.getvalue()
    assert AZ_KEY not in out.getvalue()


def test_rows_the_server_would_refuse_are_dropped_before_the_cap() -> None:
    good = {"id": "gpt-6.2-sol", "host": "two.openai.azure.com", "supersedes": "gpt-6.1-sol"}
    bad_host = good | {"id": "gpt-6.3-sol", "host": "TWO.openai.azure.com"}
    too_long = good | {"id": "gpt-6.4-" + "x" * 70}
    old = [
        {"id": f"gpt-6.{n}-astra", "host": "two.openai.azure.com", "supersedes": "gpt-6-astra"}
        for n in range(1, model_watch.MAX_AZURE + 5)
    ]
    reported = [row["id"] for row in old]
    rows = model_watch_relay.reportable([*old, bad_host, too_long, good], reported)
    assert rows == [good]
    capped = model_watch_relay.reportable(old, [])
    assert len(capped) == model_watch.MAX_AZURE


class OldServer(Server):
    """A server from before the Azure field: it refuses any report that carries it."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and "azure" in json.loads(request.content):
            self.posts.append(json.loads(request.content))
            return httpx.Response(422, json={"detail": "extra field"})
        return super().__call__(request)


async def test_an_older_server_still_gets_the_claude_report(tmp_path: Path) -> None:
    server, calls = OldServer(), []
    out = io.StringIO()
    code = await model_watch_relay.run(
        claude_bin=_binary(tmp_path, "claude-fable-5-2"),
        settings=_settings(),
        state_path=tmp_path / "state.json",
        transport=httpx.MockTransport(server),
        prober=_prober(set(), calls),
        now=NOW,
        out=out,
        azure_config=AZ_CONFIG,
        environ={"AE_AZURE_TWO": AZ_KEY},
        azure_transport=httpx.MockTransport(AzureServer(["gpt-6.2-sol"])),
    )
    assert code == 0, out.getvalue()
    assert ["azure" in p for p in server.posts] == [True, False]
    assert "posting again without the Azure ids" in out.getvalue()
    # Not sent, so not remembered: the next pass offers it again.
    assert json.loads((tmp_path / "state.json").read_text())["azure_reported"] == []


async def test_a_broken_or_slow_azure_pass_never_blocks_the_claude_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_a: Any, **_k: Any) -> list[dict[str, str]]:
        raise RuntimeError("boom")

    monkeypatch.setattr(model_watch_relay, "azure_pass", broken)
    server, calls = Server(), []
    out = io.StringIO()
    code = await model_watch_relay.run(
        claude_bin=_binary(tmp_path, "claude-fable-5-2"),
        settings=_settings(),
        state_path=tmp_path / "state.json",
        transport=httpx.MockTransport(server),
        prober=_prober(set(), calls),
        now=NOW,
        out=out,
        azure_config=AZ_CONFIG,
    )
    assert code == 0 and len(server.posts) == 1 and "azure" not in server.posts[0]
    assert "azure: check skipped (RuntimeError)" in out.getvalue()

    async def slow(*_a: Any, **_k: Any) -> list[dict[str, str]]:
        await asyncio.sleep(5)
        return []

    monkeypatch.setattr(model_watch_relay, "azure_pass", slow)
    monkeypatch.setattr(model_watch_relay, "AZURE_PASS_TIMEOUT_S", 0.05)
    out = io.StringIO()
    code = await model_watch_relay.run(
        claude_bin=_binary(tmp_path, "claude-fable-5-2"),
        settings=_settings(),
        state_path=tmp_path / "state.json",
        transport=httpx.MockTransport(server),
        prober=_prober(set(), calls),
        now=NOW,
        out=out,
        azure_config=AZ_CONFIG,
    )
    assert code == 0 and len(server.posts) == 2
    assert "azure: check skipped (TimeoutError)" in out.getvalue()
