"""The queue card the master chat's go_through shows first (2026-11-30, patch 0478)."""

from __future__ import annotations

from typing import Any

from ae_omni_policies import queue_card

ID = "a" * 32


def _row(i: int, **extra: Any) -> dict[str, Any]:
    return {"id": f"{i:032x}", "title": f"Session {i}", "waited": "2h", **extra}


def test_nothing_to_start_builds_no_card() -> None:
    assert queue_card.build({"questions": [], "finished": [], "there": [{"id": ID}]}) is None


def test_full_queue_offers_both_starts_and_not_now_and_claims_no_check() -> None:
    built = queue_card.build(
        {"questions": [_row(1), _row(2)], "finished": [_row(3, merged=True)], "there": [_row(4)]}
    )
    assert built is not None
    card = built["card"]
    assert [s["first"] for s in card["starts"]] == ["questions", "finished"]
    assert built["values"] == [
        queue_card.START_QUESTIONS,
        queue_card.START_FINISHED,
        queue_card.NOT_NOW,
    ]
    assert card["total"] == 4 and card["finished"]["merged"] == 1
    assert not {"ticket", "ref", "checked", "reject"} & set(card)
    assert built["schema"]["x-ae-card"] is card


def test_a_group_with_nothing_offers_no_start_for_it() -> None:
    built = queue_card.build({"questions": [_row(1)], "finished": [], "there": []})
    assert built is not None
    assert [s["first"] for s in built["card"]["starts"]] == ["questions"]


def test_names_are_capped_counted_and_reasons_use_fixed_words() -> None:
    rows = [_row(i, reason="tool_permission") for i in range(1, 8)]
    card = queue_card.build({"questions": [], "finished": [_row(9)], "there": rows})["card"]
    assert len(card["there"]["names"]) == queue_card.NAMES_PER_ROW
    assert card["there"]["more"] == 4
    assert {n["reason"] for n in card["there"]["names"]} == {"a tool permission"}


def test_hostile_data_cannot_widen_or_forge_the_card() -> None:
    hostile = {"id": "not-an-id", "title": "x" * 5000}
    forged = _row(5, reason="<script>alert(1)</script>")
    built = queue_card.build(
        {
            "questions": [hostile, _row(1, title="a\nb‮title")],
            "finished": [],
            "there": [forged],
            "counts": {"questions": "9", "finished": True, "there": -4},
        }
    )
    card = built["card"]
    assert [n["id"] for n in card["questions"]["names"]] == [f"{1:032x}"]
    assert card["there"]["names"][0]["reason"] == queue_card.OTHER_REASON
    assert all(len(n["title"]) < 200 for n in card["questions"]["names"])
    assert card["finished"]["count"] == 0 and card["there"]["count"] == 1


def test_oldest_wait_is_trimmed() -> None:
    row = _row(1, waited="9" * 500)
    card = queue_card.build({"questions": [row], "finished": [], "there": []})["card"]
    assert len(card["questions"]["oldest"]) == queue_card.WAITED_CAP


def test_a_family_held_by_its_helper_reads_in_fixed_words() -> None:
    codes = ("helper_waits", "helper_stopped", "blocked")
    rows = [_row(n, reason=code) for n, code in enumerate(codes, start=1)]
    built = queue_card.build({"questions": [_row(3)], "finished": [], "there": rows})
    assert built is not None
    assert [n["reason"] for n in built["card"]["there"]["names"]] == [
        "a helper",
        "a stopped helper",
        "a blocker",
    ]
