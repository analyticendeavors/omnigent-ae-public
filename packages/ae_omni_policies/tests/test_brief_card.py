"""The live card's JSON and the decisions card's pop-up, built from a digest."""

from __future__ import annotations

from typing import Any

from ae_omni_policies import brief_card

A, B, C, D = ("a" * 32, "b" * 32, "c" * 32, "d" * 32)
PR1 = "https://github.com/o/r/pull/1"
PR2 = "https://github.com/o/r/pull/2"


def digest(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "as_of": "2026-12-03T17:52:00Z",
        "slots": {"used": 6, "limit": 4, "over": True},
        "deploy": {
            "held": True,
            "running": "ae-v1",
            "hold_until": "2026-12-03T22:32:00Z",
            "merged_unreleased": [PR1, "https://evil.test/pull/9", PR2],
        },
        "stopped": [{"id": A, "t": "Stopped one"}, {"id": "not-an-id", "t": "x"}],
        "counts": {"waiting": 3, "lot_due": 2, "needs_look": 1},
        "ask": [{"id": B, "kind": "awaiting", "q": "secret question text"}],
        "sessions": [
            {
                "id": C,
                "t": "Ready one",
                "s": "review",
                "move": "user",
                "age": "7h",
                "pr": [{"url": PR1, "ci": "pass"}],
            },
            {"id": B, "t": "Asks", "s": "blocked", "move": "user", "age": "3h"},
            {
                "id": D,
                "t": "Merged one",
                "s": "review",
                "move": "agent",
                "closeout": True,
                "pr": [{"url": PR2, "ci": "pass", "att": "close_out"}],
            },
        ],
    }
    return base | over


def test_live_view_carries_only_data_the_web_may_link() -> None:
    view = brief_card.live_view(digest())
    assert view["working"] == {"n": 6, "limit": 4, "over": True}
    assert view["stopped"] == [{"id": A, "t": "Stopped one"}]  # a bad id is dropped
    assert [m["n"] for m in view["deploy"]["merged"]] == [1, 2]  # a foreign address is dropped
    assert view["deploy"]["held"] is True and view["deploy"]["until"].endswith("Z")
    assert view["prs"] == [{"url": PR1, "n": 1, "ci": "pass"}]  # merged PRs are not "open"
    assert view["waiting"] == 3


def test_brief_orders_merge_then_answer_and_never_carries_session_text() -> None:
    pop = brief_card.brief_pop_up(digest())
    card = pop["card"]
    assert [r["kind"] for r in card["rows"]] == ["merge", "answer"]
    assert card["rows"][0]["pr"] == {"url": PR1, "repo": "o/r", "number": 1}
    assert "secret question text" not in str(card)  # a session's own words never ride along
    assert pop["values"] == ["Done", "Answer 2"]
    assert card["rows"][1]["value"] == "Answer 2"
    assert card["handled"]["count"] == 1 and "ready to close" in card["handled"]["lines"][0]
    assert card["watching"].startswith("Watching: 6 working (limit 4)")
    assert pop["schema"]["x-ae-card"] is card


def test_brief_with_nothing_waiting_still_builds() -> None:
    pop = brief_card.brief_pop_up(digest(sessions=[], ask=[]))
    assert pop["card"]["total"] == 0 and pop["card"]["rows"] == []
    assert pop["values"] == ["Done"]


def test_rows_past_the_cap_are_counted() -> None:
    sessions = [
        {"id": f"{i:032x}", "t": f"S{i}", "s": "blocked", "move": "user"} for i in range(1, 12)
    ]
    card = brief_card.brief_pop_up(digest(sessions=sessions, ask=[]))["card"]
    assert len(card["rows"]) == 8 and card["more"] == 3 and card["total"] == 11


def test_a_session_with_two_green_pull_requests_and_a_question_owes_three_decisions() -> None:
    sessions = [
        {
            "id": C,
            "t": "Busy",
            "s": "review",
            "move": "user",
            "pr": [{"url": PR1, "ci": "pass"}, {"url": PR2, "ci": "pass"}],
        }
    ]
    ask = [{"id": C, "kind": "awaiting", "q": "q"}]
    card = brief_card.brief_pop_up(digest(sessions=sessions, ask=ask))["card"]
    assert [r["kind"] for r in card["rows"]] == ["merge", "merge", "answer"]
    assert [r["pr"]["number"] for r in card["rows"][:2]] == [1, 2]
    assert card["total"] == 3


def test_a_helpers_question_is_an_answer_row_aimed_at_the_helper() -> None:
    sessions = [{"id": C, "t": "Lead", "s": "working", "move": "user"}]
    ask = [{"id": D, "lead": C, "kind": "awaiting", "q": "q"}]
    card = brief_card.brief_pop_up(digest(sessions=sessions, ask=ask))["card"]
    (row,) = card["rows"]
    assert row["kind"] == "answer" and row["session"]["id"] == C and row["answer_id"] == D


def test_orphan_pull_requests_show_with_checked_links_and_a_count() -> None:
    orphans = {"n": 5, "urls": [PR1, "https://evil.test/pull/9"]}
    snap = digest(sessions=[], ask=[], orphan_prs=orphans)
    live = brief_card.live_view(snap)
    assert live["prs"] == [{"url": PR1, "n": 1, "ci": "unknown"}] and live["prs_more"] == 4
    watch = brief_card.brief_pop_up(snap)["card"]["watch"]["orphans"]
    assert watch == {"n": 5, "prs": [{"url": PR1, "repo": "o/r", "number": 1}]}


def test_failed_sources_are_named_and_the_count_is_marked_low() -> None:
    snap = digest(sessions=[], ask=[], sources=["pull requests: refused (403)"])
    assert brief_card.live_view(snap)["sources"] == ["pull requests: refused (403)"]
    pop = brief_card.brief_pop_up(snap)
    assert pop["card"]["sources"] == ["pull requests: refused (403)"]
    assert "0+ need you" in pop["message"] and "counts may be low" in pop["card"]["watching"]
    assert brief_card.live_view(digest())["sources"] == []


def test_watching_carries_rows_behind_its_counts() -> None:
    snap = digest(
        needs_look=["a", "b", "c", "d"], lot_due=[{"t": "Pay the invoice", "url": "https://x"}]
    )
    watch = brief_card.brief_pop_up(snap)["card"]["watch"]
    assert watch["look"] == ["a", "b", "c"] and watch["lot"] == ["Pay the invoice"]


def test_a_merged_session_in_review_is_handled_not_needed() -> None:
    sessions = [
        {
            "id": D,
            "t": "Done",
            "s": "review",
            "move": "user",
            "closeout": True,
            "pr": [{"url": PR2, "ci": "pass", "att": "close_out"}],
        }
    ]
    card = brief_card.brief_pop_up(digest(sessions=sessions, ask=[]))["card"]
    assert card["rows"] == [] and card["handled"]["count"] == 1


def test_a_leads_gate_and_a_helpers_question_are_both_rows() -> None:
    sessions = [{"id": C, "t": "Lead", "s": "working", "move": "user"}]
    ask = [
        {"id": C, "kind": "gate", "q": "open gate"},
        {"id": D, "lead": C, "kind": "awaiting", "q": "q"},
    ]
    card = brief_card.brief_pop_up(digest(sessions=sessions, ask=ask))["card"]
    kinds = sorted((r["kind"], r.get("answer_id")) for r in card["rows"])
    assert kinds == [("answer", D), ("open", None)] and card["total"] == 2
