"""Built-in personas follow the newest served model of their family (2026-12-22).

Security was written as Opus 5.5; a reviewer slot that takes its model from it names none of its
own, so Update all in Settings > Roles skipped it and it stayed on Opus 5.5 after Opus 5.6 came.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from ae_omni_policies import model_watch, personas


@pytest.fixture(autouse=True)
def _watch() -> Iterator[None]:
    model_watch.reset_store(model_watch.WatchStore())
    yield
    model_watch.reset_store()


def _serve(*ids: str, probe: str = "served") -> None:
    def apply(state: dict[str, Any]) -> None:
        for n, model_id in enumerate(ids):
            state["models"][model_id] = {
                "id": model_id,
                "probe": probe,
                "first_seen": f"2026-12-0{n + 1}T00:00:00Z",
            }

    state = model_watch.store().read()
    apply(state)
    model_watch.store().write(state)


def _models(view: list[dict[str, Any]]) -> dict[str, Any]:
    return {p["id"]: p.get("model") for p in view}


def test_written_model_when_the_watch_has_seen_nothing() -> None:
    assert personas.builtin("security").model == "claude-opus-5-5"
    assert _models(personas.builtin_view())["general"] == "claude-sonnet-5-5"


def test_each_built_in_moves_to_the_newest_served_model_of_its_family() -> None:
    _serve("claude-opus-5-6", "claude-sonnet-5-6", "claude-opus-5-7", "claude-haiku-5-9")
    models = _models(personas.builtin_view())
    assert models["security"] == "claude-opus-5-7"
    assert models["general"] == "claude-sonnet-5-6"
    found = personas.builtin("security")
    assert found is not None and found.model == "claude-opus-5-7"
    # The find the lead notice and the spawn use reads the same.
    assert personas.find("security", []).model == "claude-opus-5-7"
    # The definition itself is left as written.
    assert next(p for p in personas.BUILTIN_PERSONAS if p.id == "security").model == (
        "claude-opus-5-5"
    )


def test_never_moves_to_an_older_or_unserved_model_or_another_family() -> None:
    _serve("claude-opus-5-4", "claude-fable-5-9")
    _serve("claude-opus-5-8", probe="not_served")
    assert personas.builtin("security").model == "claude-opus-5-5"


def test_a_user_persona_keeps_its_own_model() -> None:
    _serve("claude-opus-5-6")
    mine = personas.Persona(
        id="mine",
        name="Mine",
        purpose="Mine",
        model="claude-opus-5-5",
        effort="high",
        instructions="Review it.",
    )
    assert personas.find("mine", [mine]).model == "claude-opus-5-5"


def test_a_known_model_counts_without_the_watch(monkeypatch: pytest.MonkeyPatch) -> None:
    from ae_omni_policies import newer_models

    monkeypatch.setattr(
        newer_models, "KNOWN_CLAUDE_MODELS", (*newer_models.KNOWN_CLAUDE_MODELS, "claude-opus-5-6")
    )
    assert personas.builtin("security").model == "claude-opus-5-6"


def test_an_unreadable_watch_keeps_the_written_model(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> list[str]:
        raise OSError("unreadable")

    monkeypatch.setattr(model_watch, "served_ids", broken)
    assert personas.builtin("security").model == "claude-opus-5-5"
    assert personas.newest_served(None) is None


def test_a_variant_or_codex_id_stays_as_written_with_a_newer_model_served() -> None:
    _serve("claude-opus-5-6", "claude-opus-5-6[1m]")
    assert personas.newest_served("claude-opus-5-5[1m]") == "claude-opus-5-5[1m]"
    assert personas.newest_served("gpt-6-astra") == "gpt-6-astra"
    assert personas.newest_served("claude-opus-5-5") == "claude-opus-5-6"


def test_the_notice_tiers_follow_the_newest_served_model() -> None:
    from ae_omni_policies import role_prefs

    assert role_prefs.current_ids()["opus"] == role_prefs.OPUS
    _serve("claude-opus-5-6", "claude-sonnet-5-6")
    current = role_prefs.current_ids()
    assert current["opus"] == "claude-opus-5-6"
    assert current["sonnet"] == "claude-sonnet-5-6"
    assert current["fable"] == role_prefs.FABLE
