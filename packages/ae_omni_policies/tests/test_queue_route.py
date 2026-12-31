"""The read-only queue route and the relay verdict it uses (2026-11-30, patch 0478)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from omnigent.runtime import pending_elicitations
from tests.server.helpers import create_test_session

from ae_omni_policies import (
    families,
    labels,
    master_chat,
    owner_confirm,
    relay,
    role_prefs,
    your_move,
)
from ae_omni_policies import router as router_module

QUESTION = {
    "question": "Which format?",
    "header": "Format",
    "options": [{"label": "Plain"}, {"label": "Short (Recommended)"}],
    "multiSelect": False,
}
PLAIN = {"message": "m", "ask_user_question": {"questions": [QUESTION]}}
ADMIN = {"X-Forwarded-Email": "owner@example.com"}


@pytest.fixture(autouse=True)
def _clean() -> Any:
    owner_confirm.reset()
    pending_elicitations.reset_for_tests()
    router_module._owner_identity._permissions = None
    yield
    owner_confirm.reset()
    pending_elicitations.reset_for_tests()


def _publish(session: str, params: dict[str, Any], eid: str = "e1") -> None:
    pending_elicitations.record_publish(
        session,
        {"type": "response.elicitation_request", "elicitation_id": eid, "params": params},
    )


async def _make(client: httpx.AsyncClient, title: str) -> str:
    return (await create_test_session(client, title=title))["id"]


def _rows(monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]]) -> None:
    """*rows* as what the family fold reads, each a session of its own."""
    items = [
        {
            **row,
            "kinds": [row["kind"]],
            "lead": row["id"],
            "outcome": families.SOLO,
            "family_title": row["title"],
        }
        for row in rows
    ]
    monkeypatch.setattr(families, "view", lambda *args, **kwargs: (items, {}))


def _row(session: str, kind: str, title: str) -> dict[str, Any]:
    return {"id": session, "kind": kind, "title": title, "since": "2h"}


async def test_the_queue_sorts_questions_finished_and_the_rest_and_opens_no_ticket(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _make(client, "Master chat")
    master_chat.store().set(master_chat.SINGLE_USER_KEY, master)
    ask, form, done, blocked = [await _make(client, n) for n in ("Ask", "Form", "Done", "Stuck")]
    _publish(ask, PLAIN)
    _publish(form, {"mode": "form", "message": "Delete?", "requestedSchema": {"type": "object"}})
    _rows(
        monkeypatch,
        [
            _row(ask, your_move.KIND_AWAITING, "Ask"),
            _row(form, your_move.KIND_AWAITING, "Form"),
            _row(done, your_move.KIND_REVIEW, "Done"),
            _row(blocked, your_move.KIND_BLOCKED, "Stuck"),
        ],
    )
    answer = (await client.get("/v1/ae/queue")).json()
    assert [r["id"] for r in answer["questions"]] == [ask]
    assert [r["id"] for r in answer["finished"]] == [done]
    assert {r["id"]: r["reason"] for r in answer["there"]} == {
        form: "mcp_form",
        blocked: "blocked",
    }
    assert answer["counts"] == {"questions": 1, "finished": 1, "there": 2}
    assert answer["cards_per_call"] is None
    assert owner_confirm._tickets == {}


async def _family(
    client: httpx.AsyncClient, title: str, lead: str | None = None, status: str = "working"
) -> str:
    wanted = {labels.STATUS: status} | ({labels.ORCH: lead} if lead else {})
    return (await create_test_session(client, title=title, labels=wanted))["id"]


async def test_the_queue_counts_one_row_per_family(client: httpx.AsyncClient) -> None:
    """A lead with helpers, a helper-only wait, and two leads in review that are not done."""
    from omnigent.runtime import get_conversation_store

    master = await _make(client, "Master chat")
    master_chat.store().set(master_chat.SINGLE_USER_KEY, master)
    stuck = await _family(client, "Stuck lead", status="blocked")
    for n in range(2):
        await _family(client, f"Stuck helper {n}", stuck, "blocked")
    idle = await _family(client, "Idle lead")
    await _family(client, "Only helper", idle, "blocked")
    waits = await _family(client, "Review, helper waits", status="review")
    await _family(client, "Waiting helper", waits, "blocked")
    stopped = await _family(client, "Review, helper stopped", status="review")
    failed = await _family(client, "Failed helper", stopped)
    get_conversation_store().set_session_live_status(failed, "failed")
    done = await _family(client, "Done lead", status="review")
    await _family(client, "Done helper", done, "review")

    answer = (await client.get("/v1/ae/queue")).json()
    assert [r["id"] for r in answer["finished"]] == [done], "helpers are never listed"
    assert {r["id"]: (r["title"], r["reason"]) for r in answer["there"]} == {
        stuck: ("Stuck lead", "blocked"),
        idle: ("Idle lead", "helper_waits"),
        waits: ("Review, helper waits", "helper_waits"),
        stopped: ("Review, helper stopped", "helper_stopped"),
    }
    assert answer["counts"] == {"questions": 0, "finished": 1, "there": 4}


@pytest.mark.parametrize("lead_status", ["working", "review"])
async def test_a_helpers_popup_is_no_question_of_the_lead_and_links_the_dock(
    client: httpx.AsyncClient, lead_status: str
) -> None:
    from omnigent.runtime import get_conversation_store, session_stream
    from omnigent.server import ae_family_prompts

    master = await _make(client, "Master chat")
    master_chat.store().set(master_chat.SINGLE_USER_KEY, master)
    lead = await _family(client, "Lead", status=lead_status)
    child = await _family(client, "Child", lead)
    grand = await _family(client, "Grandchild", child)
    event = {"type": "response.elicitation_request", "elicitation_id": "e9", "params": PLAIN}
    session_stream.publish(grand, event)
    mirrored = {**event, "params": {**PLAIN, "target_session_id": grand}}
    ae_family_prompts.publish_request(get_conversation_store(), grand, mirrored)
    get_conversation_store().set_pending_elicitation_count(grand, 1)
    answer = (await client.get("/v1/ae/queue")).json()
    assert answer["questions"] == []
    assert [(r["id"], r["title"], r["reason"]) for r in answer["there"]] == [
        (child, "Lead", "helper_waits")
    ]


async def test_a_popup_mirrored_into_the_lead_is_not_the_leads_own_wait(
    client: httpx.AsyncClient,
) -> None:
    from omnigent.runtime import get_conversation_store, session_stream
    from omnigent.server import ae_family_prompts

    master = await _make(client, "Master chat")
    master_chat.store().set(master_chat.SINGLE_USER_KEY, master)
    lead = await _family(client, "Lead")
    child = await _family(client, "Child", lead)
    store = get_conversation_store()
    event = {"type": "response.elicitation_request", "elicitation_id": "e7", "params": PLAIN}
    session_stream.publish(child, event)
    mirrored = {**event, "params": {**PLAIN, "target_session_id": child}}
    ae_family_prompts.publish_request(store, child, mirrored)
    for session_id in (child, lead):  # upstream counts the mirrored copy on the lead too
        store.set_pending_elicitation_count(session_id, 1)
    answer = (await client.get("/v1/ae/queue")).json()
    assert answer["questions"] == []
    assert [(r["id"], r["reason"]) for r in answer["there"]] == [(lead, "helper_waits")]


def _mirror(lead: str, helper: str, params: dict[str, Any], eid: str) -> None:
    """*params* as a pop-up of *helper*, mirrored into *lead* the way upstream does it."""
    from omnigent.runtime import get_conversation_store, session_stream
    from omnigent.server import ae_family_prompts

    event = {"type": "response.elicitation_request", "elicitation_id": eid, "params": params}
    session_stream.publish(helper, event)
    mirrored = {**event, "params": {**params, "target_session_id": helper}}
    ae_family_prompts.publish_request(get_conversation_store(), helper, mirrored)
    get_conversation_store().set_pending_elicitation_count(helper, 1)


HELPERS_OWN = {
    "message": "m",
    "ask_user_question": {"questions": [{**QUESTION, "question": "Helper's question?"}]},
}
FORM = {"mode": "form", "message": "Delete?", "requestedSchema": {"type": "object"}}


async def test_an_earlier_helper_popup_never_stands_in_for_the_leads_own_prompt(
    client: httpx.AsyncClient,
) -> None:
    from omnigent.runtime import get_conversation_store

    master = await _make(client, "Master chat")
    master_chat.store().set(master_chat.SINGLE_USER_KEY, master)
    lead = await _family(client, "Lead")
    helper = await _family(client, "Helper", lead)
    _mirror(lead, helper, HELPERS_OWN, "e-helper")
    _publish(lead, FORM, "e-lead")
    get_conversation_store().set_pending_elicitation_count(lead, 2)
    answer = (await client.get("/v1/ae/queue")).json()
    assert answer["questions"] == [], "the lead's own prompt is a form, not the helper's question"
    assert [(r["id"], r["reason"]) for r in answer["there"]] == [(lead, "mcp_form")]


async def test_the_queue_needs_a_registered_master_chat(client: httpx.AsyncClient) -> None:
    refused = await client.get("/v1/ae/queue")
    assert refused.status_code in (409, 404)


async def test_the_cards_per_call_setting_is_read_into_the_queue(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _make(client, "Master chat")
    master_chat.store().set(master_chat.SINGLE_USER_KEY, master)
    _rows(monkeypatch, [])
    monkeypatch.setattr(role_prefs.store(), "master_cards_per_call", lambda user: 1)
    assert (await client.get("/v1/ae/queue")).json()["cards_per_call"] == 1


async def test_the_live_route_reports_status_and_interrupts(
    client: httpx.AsyncClient,
) -> None:
    master = await _make(client, "Master chat")
    master_chat.store().set(master_chat.SINGLE_USER_KEY, master)
    out = (await client.get("/v1/ae/queue/live")).json()
    assert out["live"] is False and "interrupts" in out


async def test_prepare_takes_the_leads_own_prompt_past_a_helpers_earlier_one(
    client: httpx.AsyncClient,
) -> None:
    master = await _make(client, "Master chat")
    master_chat.store().set(master_chat.SINGLE_USER_KEY, master)
    lead = await _family(client, "Lead")
    helper = await _family(client, "Helper", lead)
    _mirror(lead, helper, HELPERS_OWN, "e-helper")
    assert relay.verdict(lead) == (False, "nothing_pending")
    _publish(lead, PLAIN, "e-lead")
    status, answer = relay.prepare(master_chat.SINGLE_USER_KEY, None, None, lead, 1, 1)
    assert status == 200 and answer["relayable"] is True
    assert "Which format?" in answer["message"] and "Helper's" not in answer["message"]
    assert owner_confirm._tickets[answer["ticket"]].data["eid"] == "e-lead"


def test_verdict_agrees_with_prepare_on_every_prompt_kind() -> None:
    """The queue's test and the relay's own test are one function, never two copies."""
    session = "d" * 32
    assert relay.verdict(session) == (False, "nothing_pending")
    _publish(session, PLAIN)
    assert relay.verdict(session) == (True, None)
    pending_elicitations.reset_for_tests()
    _publish(session, {"message": "Allow Bash?", "phase": "tool_call"})
    assert relay.verdict(session) == (False, "tool_permission")
    pending_elicitations.reset_for_tests()
    many = {"message": "m", "ask_user_question": {"questions": [QUESTION, QUESTION]}}
    _publish(session, many)
    assert relay.verdict(session) == (False, "several_questions")
