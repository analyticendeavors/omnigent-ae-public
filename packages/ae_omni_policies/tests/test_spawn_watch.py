"""AE Spawn Watch: a warn-only note on a fast helper rate or an Opus start the preset would not."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from ae_omni_policies import deploy_wrapup, spawn_role, spawn_watch
from ae_omni_policies.registry import POLICY_REGISTRY

NOW = 1_800_000_000.0
OPUS = "claude-opus-5-5"


def _fixed(model: str) -> dict[str, str]:
    return {"mode": "fixed", "model": model, "effort": "medium"}


def _preset(**roles: Any) -> dict[str, Any]:
    base = {
        "lead": {"mode": "session"},
        "planner": _fixed(OPUS),
        "reviewer": {"mode": "multi", "reviewers": [_fixed("claude-sonnet-5-5")]},
        "builder": _fixed("claude-sonnet-5-5"),
        "helper": _fixed("claude-haiku-5-5"),
    }
    return {"preset": {"id": "balanced", "title": "b", "roles": base | roles, "rules": {}}}


@pytest.fixture(autouse=True)
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    log = tmp_path / "spawn-log.jsonl"
    monkeypatch.setenv(spawn_watch.LOG_FILE_ENV, str(log))
    monkeypatch.setenv(deploy_wrapup.CONTROL_FILE_ENV, str(tmp_path / "control.json"))
    monkeypatch.setattr(spawn_watch.sessions, "own_row", lambda *a, **k: None)
    monkeypatch.setattr(spawn_role, "_effective", lambda parent, user: _preset())
    monkeypatch.setattr(spawn_watch, "_now", lambda: NOW)
    spawn_watch.reset()
    deploy_wrapup.reset_cache()
    yield log
    spawn_watch.reset()
    deploy_wrapup.reset_cache()


def _call(
    tool: str = "Agent", lead: str = "conv_a", harness: str = "claude-native", **args: Any
) -> dict[str, Any]:
    return {
        "type": "tool_call",
        "target": tool,
        "data": {"name": tool, "arguments": args},
        "context": {"harness": harness, "conversation_id": lead},
    }


def _result(
    tool: str = "Agent", lead: str = "conv_a", harness: str = "claude-native", sent: Any = None
) -> dict:
    return {
        "request_data": sent,
        "type": "tool_result",
        "target": tool,
        "data": {"result": "ok"},
        "context": {"harness": harness, "conversation_id": lead},
    }


def _spawn(policy: Any, **kw: Any) -> str | None:
    """Run one spawn through the call and its result; the note text, or None."""
    tool = kw.get("tool", "Agent")
    lead = kw.get("lead", "conv_a")
    args = {k: v for k, v in kw.items() if k not in ("tool", "lead")}
    assert policy(_call(tool, lead, **args)) == {"result": "ALLOW"}
    out = policy(_result(tool, lead))
    assert out is not None and out["result"] == "ALLOW"
    return (out.get("data") or {}).get("ae_note")


def test_the_fifteenth_start_is_quiet_and_the_sixteenth_warns() -> None:
    policy = spawn_watch.spawn_watch()
    notes = [_spawn(policy, description="Builder A: x") for _ in range(16)]
    assert notes[:15] == [None] * 15
    assert notes[15] is not None and "16 helpers" in notes[15] and "(guide: 15)" in notes[15]


def test_the_cap_note_goes_out_once_per_lead_per_hour(monkeypatch: pytest.MonkeyPatch) -> None:
    policy = spawn_watch.spawn_watch(per_hour=2)
    notes = [_spawn(policy, description="Helper: x") for _ in range(5)]
    assert [n is not None for n in notes] == [False, False, True, False, False]
    monkeypatch.setattr(spawn_watch, "_now", lambda: NOW + 3700)
    assert _spawn(policy, description="Helper: x") is None  # the window rolled; count is 1


def test_the_window_rolls_and_leads_stay_separate(monkeypatch: pytest.MonkeyPatch) -> None:
    policy = spawn_watch.spawn_watch(per_hour=3)
    for _ in range(3):
        _spawn(policy, description="Helper: x")
    assert _spawn(policy, lead="conv_b", description="Helper: x") is None
    monkeypatch.setattr(spawn_watch, "_now", lambda: NOW + 3601)
    assert _spawn(policy, description="Helper: x") is None


def test_the_count_survives_a_restart() -> None:
    policy = spawn_watch.spawn_watch(per_hour=2)
    _spawn(policy, description="Helper: x")
    _spawn(policy, description="Helper: x")
    spawn_watch.reset()  # a new process keeps nothing in memory
    assert "3 helpers" in (_spawn(spawn_watch.spawn_watch(per_hour=2), description="Helper: x"))


def test_the_log_holds_no_description_or_prompt_text(env: Path) -> None:
    policy = spawn_watch.spawn_watch()
    _spawn(policy, description="Builder A: SECRETWORDS", prompt="PROMPTSECRET", model=OPUS)
    text = env.read_text()
    assert "SECRETWORDS" not in text and "PROMPTSECRET" not in text
    row = json.loads(text.splitlines()[0])
    assert row["lead"] == "conv_a" and row["tool"] == "Agent" and row["role"] == "builder"
    assert row["model"] == OPUS and row["at"] == NOW


@pytest.mark.parametrize(
    ("tool", "counted"),
    [
        ("Agent", True),
        ("Task", True),
        ("mcp__ae__create_session", True),
        ("spawn_agent", True),
        ("mcp__omnigent__sys_session_create", False),  # never reaches the policy
        ("Workflow", True),
        ("SendMessage", False),  # no fix phrase and no known target
        ("mcp__ae__post_message", False),
        ("Bash", False),
    ],
)
def test_which_tools_count(tool: str, counted: bool, env: Path) -> None:
    policy = spawn_watch.spawn_watch()
    policy(_call(tool, description="Helper: x"))
    assert env.exists() == counted


def test_a_non_native_harness_is_untouched(env: Path) -> None:
    policy = spawn_watch.spawn_watch()
    assert policy(_call(harness="other")) == {"result": "ALLOW"}
    assert not env.exists()


@pytest.mark.parametrize(
    ("description", "warns"),
    [
        ("Builder A: add the thing", True),  # builders run on Sonnet
        ("Reviewer: look at the diff", True),
        ("Helper: grep", True),
        ("Planner: design", False),  # the preset runs planners on Opus
        ("Security: review the auth change", False),  # no security slot: unknown, quiet
        ("look into the thing", False),  # unknown role
    ],
)
def test_opus_against_the_preset_role(description: str, warns: bool) -> None:
    note = _spawn(spawn_watch.spawn_watch(), description=description, model=OPUS)
    assert (note is not None) == warns
    if warns:
        assert "Opus" in note and "Leave the model out" in note


def test_the_security_reviewer_uses_its_own_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    slots = [
        {**_fixed(OPUS), "persona": "security"},
        {**_fixed("claude-sonnet-5-5"), "persona": "general"},
    ]
    effective = _preset(reviewer={"mode": "multi", "reviewers": list(reversed(slots))})
    monkeypatch.setattr(spawn_role, "_effective", lambda parent, user: effective)
    policy = spawn_watch.spawn_watch()
    assert _spawn(policy, description="Security: review auth", model=OPUS) is None
    assert _spawn(policy, description="Reviewer: look", model=OPUS) is not None


def test_opus_needs_a_named_model_and_the_check_on() -> None:
    assert _spawn(spawn_watch.spawn_watch(), description="Builder A: x") is None
    assert _spawn(spawn_watch.spawn_watch(), description="Builder A: x", model="sonnet") is None
    off = spawn_watch.spawn_watch(opus_check=False)
    assert _spawn(off, description="Builder A: x", model=OPUS) is None


def test_create_session_uses_its_role_and_lead_picks_stays_quiet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = spawn_watch.spawn_watch()
    assert _spawn(policy, tool="mcp__ae__create_session", role="builder", model=OPUS)
    monkeypatch.setattr(spawn_role, "_effective", lambda parent, user: {})
    spawn_watch.reset()
    assert _spawn(policy, tool="mcp__ae__create_session", role="builder", model=OPUS) is None
    assert _spawn(policy, tool="mcp__ae__create_session", model=OPUS) is None


def test_the_opus_note_goes_out_once_per_role_per_hour() -> None:
    policy = spawn_watch.spawn_watch()
    assert _spawn(policy, description="Builder A: x", model=OPUS) is not None
    assert _spawn(policy, description="Builder B: x", model=OPUS) is None
    assert _spawn(policy, description="Helper: x", model=OPUS) is not None


def test_quiet_while_a_deploy_wrapup_note_is_waiting(tmp_path: Path) -> None:
    (tmp_path / "control.json").write_text(
        json.dumps(
            {
                "version": 1,
                "key": "k",
                "since": int(NOW) - 5,
                "deadline": int(NOW) + 1000,
                "state": "waiting",
            }
        )
    )
    deploy_wrapup.reset_cache()
    policy = spawn_watch.spawn_watch(per_hour=1)
    assert _spawn(policy, description="Builder A: x", model=OPUS) is None
    assert _spawn(policy, description="Builder A: x", model=OPUS) is None


def test_per_hour_zero_turns_the_cap_off() -> None:
    policy = spawn_watch.spawn_watch(per_hour=0)
    assert all(_spawn(policy, description="Helper: x") is None for _ in range(30))


def test_a_broken_log_still_allows_the_call(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env.mkdir()  # the log path is a directory, so every append and read fails
    policy = spawn_watch.spawn_watch(per_hour=1)
    assert policy(_call(description="Helper: x", model=OPUS)) == {"result": "ALLOW"}
    assert policy(_result()) == {"result": "ALLOW"}


def test_an_error_inside_the_policy_is_a_plain_allow(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("x")

    monkeypatch.setattr(spawn_watch, "_role_and_model", boom)
    assert spawn_watch.spawn_watch()(_call(description="Helper: x")) == {"result": "ALLOW"}


def test_other_phases_and_garbage_events_allow() -> None:
    policy = spawn_watch.spawn_watch()
    assert policy({"type": "request"}) == {"result": "ALLOW"}
    assert policy({"type": "tool_call", "data": "junk", "context": None}) == {"result": "ALLOW"}


def test_bad_settings_are_refused() -> None:
    with pytest.raises(ValueError):
        spawn_watch.spawn_watch(per_hour=-1)


def test_report_counts_the_log(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    policy = spawn_watch.spawn_watch()
    for _ in range(3):
        _spawn(policy, description="Builder A: x", model=OPUS)
    assert spawn_watch.main(["report"]) == 0
    out = capsys.readouterr().out
    assert "conv_a" in out and "3" in out


def test_the_registry_entry_has_helper_text_for_each_setting() -> None:
    entry = next(
        e for e in POLICY_REGISTRY if e["handler"] == "ae_omni_policies.spawn_watch.spawn_watch"
    )
    assert entry["kind"] == "factory" and entry["name"] == "AE Spawn Watch"
    props = entry["params_schema"]["properties"]  # type: ignore[index]
    assert set(props) == {"per_hour", "opus_check", "fix_rounds"}
    assert all(p["description"] for p in props.values())
    assert props["per_hour"]["default"] == 15 and props["opus_check"]["default"] is True


# ── review round 1 (2026-12-16) ───────────────────────────────────────────


def test_only_a_sonnet_or_haiku_role_is_called_smaller(monkeypatch: pytest.MonkeyPatch) -> None:
    effective = _preset(builder=_fixed("claude-fable-5-2"))
    monkeypatch.setattr(spawn_role, "_effective", lambda parent, user: effective)
    assert _spawn(spawn_watch.spawn_watch(), description="Builder A: x", model=OPUS) is None
    assert _spawn(spawn_watch.spawn_watch(), description="Helper: x", model=OPUS) is not None


def test_a_reviewer_persona_is_judged_by_its_own_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    slots = [
        {**_fixed("claude-sonnet-5-5"), "persona": "general"},
        {**_fixed(OPUS), "persona": "security"},
    ]
    effective = _preset(reviewer={"mode": "multi", "reviewers": slots})
    monkeypatch.setattr(spawn_role, "_effective", lambda parent, user: effective)
    policy = spawn_watch.spawn_watch()
    assert _spawn(policy, description="Reviewer B: security pass", model=OPUS) is None
    assert _spawn(policy, description="Reviewer: general pass", model=OPUS) is not None
    # not a reviewer at all, so it is not the security reviewer
    assert _spawn(policy, description="Security headers build", model=OPUS) is None
    assert _spawn(policy, description="Security: audit", model=OPUS) is None


def test_a_session_mode_role_is_judged_by_the_leads_model(monkeypatch: pytest.MonkeyPatch) -> None:
    lead = type("Lead", (), {"id": "conv_a", "model_override": "claude-sonnet-5-5"})()
    effective = _preset(builder={"mode": "session"})
    seen: list[Any] = []

    def eff(parent: Any, user: str) -> dict[str, Any]:
        seen.append(parent)
        return effective

    monkeypatch.setattr(spawn_watch.sessions, "own_row", lambda *a, **k: lead)
    monkeypatch.setattr(spawn_role, "_effective", eff)
    monkeypatch.setattr(spawn_role, "_harness_of", lambda conv: "claude")
    assert _spawn(spawn_watch.spawn_watch(), description="Builder A: x", model=OPUS) is not None
    assert seen and seen[0] is lead


def test_the_owner_comes_from_the_store(monkeypatch: pytest.MonkeyPatch) -> None:
    lead = type("Lead", (), {"id": "conv_a", "root_conversation_id": "conv_a"})()
    store = type("S", (), {"get_session_owner": lambda self, cid, owner_only=False: "alice"})()
    users: list[str] = []

    def eff(parent: Any, user: str) -> dict[str, Any]:
        users.append(user)
        return _preset()

    monkeypatch.setattr(spawn_watch.sessions, "own_row", lambda *a, **k: lead)
    monkeypatch.setattr(spawn_watch, "get_conversation_store", lambda: store)
    monkeypatch.setattr(spawn_role, "_effective", eff)
    _spawn(spawn_watch.spawn_watch(), description="Builder A: x", model=OPUS)
    assert users == ["alice"]


def test_a_note_that_was_never_delivered_does_not_use_up_the_hour() -> None:
    policy = spawn_watch.spawn_watch(per_hour=1)
    policy(_call(description="Helper: x"))
    policy(_call(description="Helper: x"))  # queues the cap note; its start never answers
    spawn_watch.reset()  # a restart or another worker loses the pending note
    assert "3 helpers" in _spawn(policy, description="Helper: x")
    assert _spawn(policy, description="Helper: x") is None  # now told, once per hour


def test_a_pending_note_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    policy = spawn_watch.spawn_watch(per_hour=1)
    policy(_call(description="Helper: x"))
    policy(_call(description="Helper: x"))
    monkeypatch.setattr(spawn_watch, "_now", lambda: NOW + spawn_watch.PENDING_TTL_S + 1)
    assert policy(_result()) == {"result": "ALLOW"}


def test_another_helpers_result_does_not_take_the_leads_note() -> None:
    policy = spawn_watch.spawn_watch(per_hour=1)
    policy(_call(description="Helper: x"))
    mine = {"name": "Agent", "arguments": {"description": "Helper: y"}}
    policy(_call(description="Helper: y"))
    other = {"name": "Agent", "arguments": {"description": "Helper: other"}}
    assert policy(_result(sent=other)) == {"result": "ALLOW"}
    assert (policy(_result(sent=mine)).get("data") or {}).get("ae_note")


def test_two_starts_before_a_result_queue_one_cap_note() -> None:
    policy = spawn_watch.spawn_watch(per_hour=1)
    for _ in range(4):
        policy(_call(description="Helper: x"))
    first = policy(_result())
    second = policy(_result())
    assert (first.get("data") or {}).get("ae_note") and "data" not in second


def test_counting_reads_only_the_tail_of_a_long_log(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = json.dumps({"at": NOW - 99999, "lead": "conv_a", "tool": "Agent"}) + "\n"
    env.write_text(old * 200)
    monkeypatch.setattr(spawn_watch, "TAIL_BYTES", 500)
    seen: list[int] = []
    real = Path.read_bytes

    def spy(self: Path) -> bytes:
        seen.append(1)
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", spy)
    policy = spawn_watch.spawn_watch(per_hour=3)
    assert _spawn(policy, description="Helper: x") is None
    assert not seen  # the counting path never reads the whole file
    assert spawn_watch.main(["report"]) == 0  # the report still reads everything


# ── review round 2 (2026-12-16) ───────────────────────────────────────────


def _sent(**args: Any) -> dict[str, Any]:
    return {"name": "Agent", "arguments": args}


def test_a_result_long_after_the_call_still_delivers_the_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = spawn_watch.spawn_watch(per_hour=1)
    policy(_call(description="Helper: x"))
    policy(_call(description="Helper: y"))
    monkeypatch.setattr(spawn_watch, "_now", lambda: NOW + 360)
    out = policy(_result(sent=_sent(description="Helper: y")))
    assert (out.get("data") or {}).get("ae_note")


def test_a_model_added_by_another_hook_still_matches() -> None:
    policy = spawn_watch.spawn_watch(per_hour=1)
    policy(_call(description="Helper: x"))
    policy(_call(description="Helper: y"))
    out = policy(_result(sent=_sent(description="Helper: y", model="haiku")))
    assert (out.get("data") or {}).get("ae_note")


def test_a_start_that_never_answers_blocks_a_new_note_only_briefly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = spawn_watch.spawn_watch(per_hour=1)
    policy(_call(description="Helper: x"))
    policy(_call(description="Helper: denied"))
    monkeypatch.setattr(spawn_watch, "_now", lambda: NOW + 360)
    policy(_call(description="Helper: z"))
    out = policy(_result(sent=_sent(description="Helper: z")))
    assert (out.get("data") or {}).get("ae_note")
    # the older note, should its helper end after all, is not told a second time
    assert policy(_result(sent=_sent(description="Helper: denied"))) == {"result": "ALLOW"}


def test_an_unmatched_result_is_logged_without_its_text(caplog: pytest.LogCaptureFixture) -> None:
    policy = spawn_watch.spawn_watch(per_hour=1)
    policy(_call(description="Helper: SECRETWORDS"))
    policy(_call(description="Helper: SECRETWORDS two", prompt="PROMPTSECRET"))
    with caplog.at_level("DEBUG", logger=spawn_watch.__name__):
        policy(_result(sent=_sent(description="Helper: OTHERSECRET")))
    assert "matched no pending note" in caplog.text
    assert "SECRET" not in caplog.text


# --- B1 (2026-12-16): fix rounds go back to the same builder and first reviewer ---


def _run(policy: Any, tool: str = "Agent", lead: str = "conv_a", **args: Any) -> str | None:
    """One call and its result, the result carrying the call's arguments as the server sends."""
    assert policy(_call(tool, lead, **args)) == {"result": "ALLOW"}
    out = policy(_result(tool, lead, sent=args))
    return (out.get("data") or {}).get("ae_note")


def _start(
    policy: Any, description: str, ident: str = "a1", lead: str = "conv_a", **args: Any
) -> str | None:
    """An Agent start whose result names the new helper, so follow-ups can find it."""
    sent = {"description": description, **args}
    assert policy(_call("Agent", lead, **sent)) == {"result": "ALLOW"}
    result = _result("Agent", lead, sent=sent)
    result["data"] = {"result": json.dumps({"agentId": ident, "status": "async_launched"})}
    return (policy(result).get("data") or {}).get("ae_note")


def _send(policy: Any, summary: str, to: str = "a1", **args: Any) -> str | None:
    return _run(policy, tool="SendMessage", to=to, summary=summary, message="x", **args)


def _rows(env: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in env.read_text().splitlines()]


def _conts(env: Path) -> list[dict[str, Any]]:
    return [r for r in _rows(env) if r.get("kind") == "cont"]


def test_the_pr_930_first_review_title_gets_no_note() -> None:
    policy = spawn_watch.spawn_watch()
    for _ in range(3):
        assert _run(policy, description="Reviewers: PR 930 flaky test fixes") is None


def test_two_first_reviewers_started_together_get_no_note() -> None:
    policy = spawn_watch.spawn_watch()
    assert _run(policy, description="Reviewer 1: PR 931 review") is None
    assert _run(policy, description="Reviewer 2: PR 931 review") is None


def test_a_second_builder_fix_start_gets_the_fix_note_once() -> None:
    policy = spawn_watch.spawn_watch()
    assert _run(policy, description="Builder: PR 940 build") is None
    note = _run(policy, description="Builder: PR 940 fix round 1")
    assert note and note.startswith("Fix round notice: PR 940 already has a builder from ")
    assert _run(policy, description="Builder: PR 940 fix round 2 again") is None  # once


def test_a_fix_check_start_for_a_reviewed_pr_gets_the_fix_note() -> None:
    policy = spawn_watch.spawn_watch()
    assert _run(policy, description="Reviewer 1: PR 941 review") is None
    note = _run(policy, description="Reviewer 1: PR 941 fix check")
    assert note and "already has a reviewer" in note


def test_another_pr_another_lead_and_no_pr_get_no_fix_note() -> None:
    policy = spawn_watch.spawn_watch()
    _run(policy, description="Builder: PR 950 build")
    assert _run(policy, description="Builder: PR 951 fix round 1") is None
    assert _run(policy, lead="conv_b", description="Builder: PR 950 fix round 1") is None
    assert _run(policy, description="Builder: fix round 1") is None
    assert _run(policy, description="Builder: fix round 1 for #950") is None


def test_the_same_role_test_looks_back_six_hours(monkeypatch: pytest.MonkeyPatch) -> None:
    policy = spawn_watch.spawn_watch()
    _run(policy, description="Builder: PR 960 build")
    monkeypatch.setattr(spawn_watch, "_now", lambda: NOW + 6 * 3600 + 5)
    assert _run(policy, description="Builder: PR 960 fix round 1") is None


def test_round_three_by_continuation_gets_the_cap_note_on_that_result() -> None:
    policy = spawn_watch.spawn_watch()
    assert _start(policy, "Builder: PR 970 build") is None
    assert _send(policy, "PR 970 fix round 1") is None
    assert _send(policy, "fix round 2") is None  # the PR comes from the who row
    note = _send(policy, "PR 970 fix round 3")
    assert note and note.startswith("Round cap notice: this is fix round 3 on PR 970;")
    assert "caps fix rounds at 2" in note
    assert _send(policy, "PR 970 fix round 4") is None  # once per lead and PR


def test_round_three_by_a_post_message_to_a_child_session() -> None:
    policy = spawn_watch.spawn_watch()
    sent = {"role": "builder", "title": "Builder: PR 971", "brief": "b"}
    result = _result("mcp__ae__create_session", sent=sent)
    block = {"type": "text", "text": json.dumps({"session_id": "s1", "existing": False})}
    result["data"] = {"result": [block]}
    policy(result)
    for n in (1, 2):
        assert _run(policy, tool="post_message", session_id="s1", text=f"fix round {n}") is None
    note = _run(policy, tool="post_message", session_id="s1", text="apply the findings\nmore")
    assert note and "fix round 3 on PR 971" in note


def test_round_three_counts_fresh_starts_and_continuations() -> None:
    policy = spawn_watch.spawn_watch()
    assert _start(policy, "Builder: PR 972 fix round 1") is None
    assert _send(policy, "PR 972 fix round 2") is None
    note = _run(policy, description="Builder: PR 972 fix round 3")
    assert note and "Round cap notice" in note


def test_a_reviewer_is_never_a_builder_round(env: Path) -> None:
    policy = spawn_watch.spawn_watch()
    _start(policy, "Reviewer 1: PR 973 review", "r")
    for n in range(1, 5):
        assert _send(policy, f"PR 973 fix round {n} is pushed, please check", to="r") is None
    assert [r["role"] for r in _conts(env)] == ["reviewer"] * 4


def test_a_builder_is_not_a_reviewer_and_a_bare_re_review_counts_for_nothing(env: Path) -> None:
    policy = spawn_watch.spawn_watch()
    _start(policy, "Builder: PR 974 build", "b")
    _send(policy, "Fix the findings, then I'll re-review PR 974", to="b")
    _send(policy, "PR 974 re-review once you push", to="b")
    assert [r["role"] for r in _conts(env)] == ["builder"]


@pytest.mark.parametrize(
    "ident",
    [
        {"result": "agentId: zz9 (use SendMessage to continue)"},
        {"result": [{"type": "text", "text": "done\nagentId: zz9 (internal)"}]},
        {"result": {"content": [{"type": "text", "text": "agentId: zz9"}]}},
    ],
)
def test_who_rows_are_read_from_each_result_shape(ident: dict[str, Any], env: Path) -> None:
    policy = spawn_watch.spawn_watch()
    result = _result(sent={"description": "Builder: PR 975 SECRET", "name": "bob"})
    result["data"] = ident
    policy(result)
    rows = _rows(env)
    assert [r["id"] for r in rows] == ["zz9", "bob"]
    assert all(r["kind"] == "who" and r["role"] == "builder" and r["pr"] == 975 for r in rows)
    assert "SECRET" not in env.read_text()
    _send(policy, "fix round 1", to="bob")
    assert _conts(env)[0]["pr"] == 975


def _from_hook(tool: str, sent: dict[str, Any], response: Any) -> Any:
    """A tool result as the policy gets it live: the hook's payload through the server's code."""
    from omnigent.native.native_policy_hook import hook_payload_to_evaluation_request
    from omnigent.policies.function import _build_event
    from omnigent.policies.types import Phase
    from omnigent.server.routes._sessions.helpers import _build_evaluation_context

    payload = {"tool_name": tool, "tool_input": sent, "tool_response": response}
    request = hook_payload_to_evaluation_request("PostToolUse", payload)
    assert request is not None
    sent_event: Any = request["event"]
    sent_event["context"]["harness"] = "claude-native"
    event: Any = _build_event(
        _build_evaluation_context(Phase.TOOL_RESULT, sent_event["data"], sent_event)
    )
    event["context"]["conversation_id"] = "conv_a"
    return event


@pytest.mark.parametrize(
    ("tool", "follow_up", "response"),
    [
        # A background helper, a foreground one whose answer names another id, and a chat start:
        # the shapes Claude Code sends, read from real transcripts.
        (
            "Agent",
            "SendMessage",
            {"isAsync": True, "status": "async_launched", "agentId": "new1", "prompt": "x"},
        ),
        (
            "Agent",
            "SendMessage",
            {"agentId": "new1", "content": [{"type": "text", "text": "done\nagentId: other"}]},
        ),
        (
            "mcp__ae__create_session",
            "mcp__ae__post_message",
            [{"type": "text", "text": json.dumps({"session_id": "new1", "existing": False})}],
        ),
    ],
)
def test_a_follow_up_is_counted_on_the_results_the_server_really_sends(
    tool: str, follow_up: str, response: Any, env: Path
) -> None:
    policy = spawn_watch.spawn_watch()
    named = "title" if tool.endswith("create_session") else "description"
    sent = {named: "Builder: PR 978 build", "role": "builder"}
    policy(_call(tool, **sent))
    assert policy(_from_hook(tool, sent, response)) == {"result": "ALLOW"}
    assert [r["id"] for r in _rows(env) if r.get("kind") == "who"] == ["new1"]
    to = {"session_id": "new1", "text": "PR 978 fix round 1"}
    if follow_up == "SendMessage":
        to = {"to": "new1", "message": "PR 978 fix round 1"}
    policy(_call(follow_up, **to))
    assert [(r["role"], r["pr"], r["fix"]) for r in _conts(env)] == [("builder", 978, True)]


def test_an_unknown_target_another_role_and_no_pr_log_nothing(env: Path) -> None:
    policy = spawn_watch.spawn_watch()
    _start(policy, "Helper: PR 976 watch", "h")
    _start(policy, "Builder: tidy up", "n")
    before = _rows(env)
    _send(policy, "PR 976 fix round 1", to="nobody")
    _send(policy, "PR 976 fix round 1", to="h")
    _send(policy, "fix round 1", to="n")
    _send(policy, "PR 1 and PR 2 fix round 1", to="n")
    assert _rows(env) == before


def test_a_message_that_cannot_matter_reads_no_log(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(now: float) -> list[dict[str, Any]]:
        raise AssertionError("read the log")

    monkeypatch.setattr(spawn_watch, "_read_recent", boom)
    policy = spawn_watch.spawn_watch()
    assert _send(policy, "PR 977 status, all good") is None


def test_fix_rounds_zero_turns_both_notes_off() -> None:
    policy = spawn_watch.spawn_watch(fix_rounds=0)
    _start(policy, "Builder: PR 980 build")
    assert _run(policy, description="Builder: PR 980 fix round 1") is None
    for n in range(1, 5):
        assert _send(policy, f"PR 980 fix round {n}") is None


def test_a_negative_fix_rounds_raises() -> None:
    with pytest.raises(ValueError, match="fix_rounds"):
        spawn_watch.spawn_watch(fix_rounds=-1)


def test_who_rows_and_continuations_leave_per_hour_unchanged() -> None:
    policy = spawn_watch.spawn_watch(per_hour=2, fix_rounds=0)
    assert _start(policy, "Builder: PR 990 build") is None
    for _ in range(6):
        assert _send(policy, "PR 990 fix round 1") is None
    assert _start(policy, "Helper: x", "a2") is None
    assert "3 helpers" in (_start(policy, "Helper: x", "a3") or "")


def test_a_continuation_never_takes_the_opus_note() -> None:
    policy = spawn_watch.spawn_watch()
    _start(policy, "Builder: PR 1 build")
    assert _send(policy, "fix round 1", model=OPUS) is None


def test_the_report_counts_starts_and_builder_rounds_only(
    capsys: pytest.CaptureFixture[str],
) -> None:
    policy = spawn_watch.spawn_watch()
    _start(policy, "Builder: PR 991 build", "b")
    _start(policy, "Reviewer 1: PR 991 review", "r")
    _send(policy, "PR 991 fix round 1", to="b")
    for _ in range(3):
        _send(policy, "PR 991 fix check", to="r")
    _run(policy, description="Reviewer: PR 992 fix check")
    assert spawn_watch.main(["report"]) == 0
    out = capsys.readouterr().out
    assert "conv_a  3  (0)" in out
    assert "PR 991  1\n" in out and "PR 992" not in out


def test_an_old_log_row_still_parses(env: Path) -> None:
    old = {"at": NOW - 10, "lead": "conv_a", "tool": "Agent", "role": "builder", "model": ""}
    env.write_text(json.dumps(old) + "\n")
    policy = spawn_watch.spawn_watch(per_hour=2)
    assert _run(policy, description="Helper: x") is None
    assert "3 helpers" in (_run(policy, description="Helper: x") or "")


def test_a_log_row_holds_ids_numbers_and_flags_never_text(env: Path) -> None:
    policy = spawn_watch.spawn_watch()
    _start(policy, "Builder: PR 995 SECRETWORDS fix round 1", prompt="PROMPTSECRET")
    _run(policy, tool="SendMessage", to="a1", summary="PR 995 fix round SECRETSUM", message="MSG")
    text = env.read_text()
    assert not any(w in text for w in ("SECRETWORDS", "PROMPTSECRET", "SECRETSUM", "MSG"))
    start, cont = _rows(env)[0], _conts(env)[0]
    assert start["pr"] == 995 and start["fix"] is True and "kind" not in start
    assert cont["pr"] == 995 and cont["role"] == "builder" and cont["fix"] is True


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Builder: PR 931 fix round 1", "round"),
        ("PR 931 fix round 1: apply the reviewer findings, then request a re-review", "round"),
        ("Builder: apply the review findings on PR 40", "round"),
        ("PR 3 round 2 fixes", "round"),
        ("address the findings", "round"),
        ("PR 3 fixes round 2", "round"),
        ("Reviewer 1: PR 3 fix check", "check"),
        ("PR 3 fix-check", "check"),
        ("PR 3 re-review", "check"),
        ("PR 3 rereview", "check"),
        ("verify the fix on PR 3", "check"),
        ("verify the fixes on PR 3", "check"),
        ("fix check, then fix round 2", "check"),
        ("Build: fix flaky test, base PR 900", ""),
        ("Review PR 5 (fixes included)", ""),
        ("Build step 2 (round 1) PR 40", ""),
        ("PR 12 merged. Fixes landed in follow-up", ""),
        ("Reviewers: PR 931 round 2 of 3 reviewers", ""),
        ("PR 931 prefix-check implementation", ""),
        ("PR 931 pre-review architecture", ""),
        ("PR 931 verify the fixture loader", ""),
        ("PR 931 fixes are ready; review the diff", ""),
    ],
)
def test_the_fix_phrases(text: str, kind: str) -> None:
    assert spawn_watch._fix_kind(spawn_watch._line(text)) == kind


@pytest.mark.parametrize(
    ("texts", "pr"),
    [
        (["PR 12 fix"], 12),
        (["PR #12 fix"], 12),
        (["see pull/12"], 12),
        (["the pull request #12"], 12),
        (["fix #12"], None),  # a bare number is an issue or task
        (["PR 12 and PR 13"], None),
        (["PR 12", "pull/12"], 12),
        (["no number"], None),
        (["x\nPR 12"], None),  # the first line only
        (["x" * 300 + " PR 12"], None),  # cut to 300 characters
    ],
)
def test_pr_number_parsing(texts: list[str], pr: int | None) -> None:
    assert spawn_watch.pr_number(*texts) == pr


@pytest.mark.parametrize("tool", ["Agent", "SendMessage", "post_message"])
def test_a_huge_run_of_spaces_costs_little(tool: str) -> None:
    text = "PR" + " " * 100_000 + "x"
    args = {
        "Agent": {"description": text},
        "SendMessage": {"to": "a1", "summary": text, "message": text},
        "post_message": {"session_id": "s1", "text": text},
    }[tool]
    policy = spawn_watch.spawn_watch()
    began = time.process_time()
    _run(policy, tool=tool, **args)
    assert time.process_time() - began < 0.3


@pytest.mark.parametrize(("flag", "quiet_for"), [("fix", 86400), ("rounds", 86400), ("cap", 3600)])
def test_how_long_a_delivered_note_stays_quiet(
    flag: str, quiet_for: int, env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = {"fix": "fix:builder:5", "rounds": "rounds:5", "cap": "cap"}[flag]
    rows = [{"at": NOW, "lead": "conv_a", "flag": name}]
    assert spawn_watch._told(rows, NOW + quiet_for - 1) == {name}
    assert spawn_watch._told(rows, NOW + quiet_for + 1) == set()
    assert spawn_watch._told([{"at": NOW, "flag": "opus:builder"}], NOW + 3601) == set()


def test_the_fix_and_rounds_notes_return_after_a_day(monkeypatch: pytest.MonkeyPatch) -> None:
    policy = spawn_watch.spawn_watch(fix_rounds=1)

    def cycle(at: float) -> str:
        monkeypatch.setattr(spawn_watch, "_now", lambda: at)
        notes = [_run(policy, description=f"Builder: PR 6 fix round {n}") for n in (1, 2)]
        return " ".join(n for n in notes if n)

    first = cycle(NOW)
    assert "Fix round notice" in first and "Round cap notice" in first
    assert cycle(NOW + 3 * 3600) == ""
    later = cycle(NOW + 86400 + 10)
    assert "Fix round notice" in later and "Round cap notice" in later


def test_an_exception_answers_allow(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: Any, **k: Any) -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(spawn_watch, "_wording", boom)
    monkeypatch.setattr(spawn_watch, "_result_id", boom)
    policy = spawn_watch.spawn_watch()
    assert policy(_call("SendMessage", to="a", summary="PR 1 fix")) == {"result": "ALLOW"}
    assert policy(_result(sent={"description": "x"})) == {"result": "ALLOW"}


def test_nothing_is_sent_while_a_wrapup_note_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spawn_watch, "_wrapup_waiting", lambda now: True)
    policy = spawn_watch.spawn_watch()
    _start(policy, "Builder: PR 997 build")
    assert _run(policy, description="Builder: PR 997 fix round 1") is None
    for n in (1, 2, 3):
        assert _send(policy, f"PR 997 fix round {n}") is None


def test_the_registry_entry_has_fix_rounds_and_the_seed_matches() -> None:
    entry = next(e for e in POLICY_REGISTRY if e["handler"].endswith("spawn_watch.spawn_watch"))
    prop = entry["params_schema"]["properties"]["fix_rounds"]
    assert prop["default"] == 2 and prop["minimum"] == 0 and prop["description"]
    assert "fix" in entry["description"].lower()
    seed = (Path(__file__).resolve().parents[3] / "config" / "server.yaml").read_text()
    assert "fix_rounds: 2" in seed
