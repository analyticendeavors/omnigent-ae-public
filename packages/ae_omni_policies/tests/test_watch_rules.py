"""watch_rules: the strict rules file, who it applies to, and forwarded Admin Center items."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from ae_omni_policies import attention, watch_rules

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "config" / "watch-rules.json.example"
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def example() -> dict[str, Any]:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: Any) -> Path:
    path = tmp_path / "rules.json"
    path.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
    monkeypatch.setenv("AE_WATCH_RULES_FILE", str(path))
    return path


def test_the_example_loads_and_holds_only_placeholder_kinds() -> None:
    rules = watch_rules.parse(example())
    kinds = {k for rule in rules.forward for k in rule.kinds} | set(rules.host_kinds)
    assert all(kind.startswith("example-") for kind in kinds)


def test_no_rules_file_ships_but_the_example() -> None:
    found = [
        p.relative_to(ROOT).as_posix()
        for folder in ("config", "deploy", "packages", "agents", "docs", "scripts")
        for p in (ROOT / folder).rglob("*watch*rules*.json*")
        if "node_modules" not in p.parts
    ]
    assert found == ["config/watch-rules.json.example"]


def test_no_file_means_no_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AE_WATCH_RULES_FILE", str(tmp_path / "absent.json"))
    assert watch_rules.for_user("_single_user") == (None, watch_rules.NONE)


def test_a_broken_file_is_ignored_whole_and_logged_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    written(tmp_path, monkeypatch, "{not json")
    for _ in range(3):
        assert watch_rules.for_user("_single_user") == (None, watch_rules.ERROR)
    assert sum("is ignored" in r.message for r in caplog.records) == 1


def test_a_user_the_file_does_not_list_gets_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    written(tmp_path, monkeypatch, example())
    assert watch_rules.for_user("_single_user")[1] == watch_rules.OK
    assert watch_rules.for_user("somebody") == (None, watch_rules.NONE)


@pytest.mark.parametrize(
    "text",
    [
        "see [this]",
        "see (this)",
        "run `this`",
        "<b>",
        "go to https://x.test",
        "go to www.x.test",
        "{path} is left",
        "{repo.__class__}",
        "a { brace",
        "café",
        "two\nlines",
        "x" * 121,
        "",
    ],
)
def test_template_refusals(text: str) -> None:
    body = example()
    body["host_kinds"]["example-host-kind"]["text"] = text
    with pytest.raises(watch_rules.RulesError):
        watch_rules.parse(body)


@pytest.mark.parametrize(
    "change",
    [
        lambda b: b.update(extra=1),
        lambda b: b.update(version=2),
        lambda b: b["forward"][0].update(source="vault"),
        lambda b: b["forward"][0].pop("topic"),
        lambda b: b["forward"][1].update(topic="disk"),
        lambda b: b["forward"][0].update(topic="git"),
        lambda b: b["hosts"].update(offline_minutes=0),
        lambda b: b["host_kinds"]["example-host-kind"].update(command="x"),
        lambda b: b["host_kinds"]["example-host-kind"]["fix"].update(label="x" * 41),
    ],
)
def test_anything_off_the_schema_is_refused(change: Any) -> None:
    body = copy.deepcopy(example())
    change(body)
    with pytest.raises(watch_rules.RulesError):
        watch_rules.parse(body)


async def test_forwarding_keeps_named_kinds_and_tones_in_code_spans(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def item(ident: str, kind: str, tone: str) -> dict[str, Any]:
        return {
            "id": ident,
            "kind": kind,
            "tone": tone,
            "title": "Fix #1 [click](http://x.test) `now`",
            "meta": "a repo",
            "state": {"sha": ident},
        }

    async def read_one(source: str, now: Any, login: Any = None, **_: Any) -> attention.Reading:
        box = attention.Reading("box")
        box.items = [
            item("box:a", "example-box-kind", "urgent"),
            item("box:b", "example-box-kind", "review"),
            item("box:c", "other", "urgent"),
        ]
        git = attention.Reading("git", unknown=True)
        git.items = [item("git:d", "example-git-kind", "review")]
        return {"box": box, "git": git}[source]

    monkeypatch.setattr(attention, "read_one", read_one)
    rules = watch_rules.parse(example())
    found, read, unknown = await watch_rules.forwarded(rules, None, NOW, "https://box.test/a")
    assert [(f.id, f.topic) for f in found] == [("box:a", "disk"), ("git:d", None)]
    assert (read, unknown) == ({"box", "git"}, {"git"})
    assert found[1].line == "`Fix #1 (click)(http://x.test) 'now'` · `a repo`"


def test_a_changed_file_with_the_same_fault_is_logged_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    written(tmp_path, monkeypatch, {"version": 2, "users": []})
    watch_rules.load()
    watch_rules.load()
    written(tmp_path, monkeypatch, {"version": 3, "users": []})
    watch_rules.load()
    watch_rules.load()
    assert sum("is ignored" in r.message for r in caplog.records) == 2
