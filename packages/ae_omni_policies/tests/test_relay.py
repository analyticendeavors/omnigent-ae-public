"""Relaying one session's pop-up question from the master chat (2026-11-27)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from fastapi import Request
from omnigent.runtime import pending_elicitations
from tests.server.helpers import create_test_session

from ae_omni_policies import master_chat, owner_confirm, question_shape, relay
from ae_omni_policies import router as router_module

ADMIN = {"X-Forwarded-Email": "owner@example.com"}
OTHER = {"X-Forwarded-Email": "other@example.com"}
ADMIN_KEY = "owner@example.com"

QUESTION = {
    "question": "Which format?",
    "header": "Format",
    "options": [{"label": "Plain"}, {"label": "Short (Recommended)"}, {"label": "Long"}],
    "multiSelect": False,
}
KINDS: dict[str, dict[str, Any]] = {
    "tool_permission": {"message": "Allow Bash?", "phase": "tool_call"},
    "plan_approval": {
        "message": "Plan",
        "exit_plan_mode": {"plan": "Do it"},
        "ask_user_question": {"questions": [QUESTION]},
    },
    "command_approval": {"message": "Run?", "command": "ls", "phase": "codex_command_approval"},
    "mcp_form": {
        "mode": "form",
        "message": "Delete table?",
        "requestedSchema": {"type": "object", "properties": {"ok": {"enum": ["Yes", "No"]}}},
    },
    "multi_select": {
        "message": "m",
        "ask_user_question": {"questions": [{**QUESTION, "multiSelect": True}]},
    },
    "several_questions": {
        "message": "m",
        "ask_user_question": {"questions": [QUESTION, QUESTION]},
    },
    "no_options": {
        "message": "m",
        "ask_user_question": {"questions": [{**QUESTION, "options": []}]},
    },
}


@pytest.fixture(autouse=True)
def _clean() -> Any:
    owner_confirm.reset()
    pending_elicitations.reset_for_tests()
    # The permission store is cached per process; each test has its own database.
    router_module._owner_identity._permissions = None
    yield
    owner_confirm.reset()
    pending_elicitations.reset_for_tests()


@pytest.fixture
def resolved(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    """Every resolve the server makes on a session's behalf; the answer is a 202."""
    posts: list[tuple[str, dict[str, Any]]] = []

    async def post(request: Request, path: str, body: dict[str, Any]) -> httpx.Response:
        posts.append((path, body))
        return httpx.Response(202, json={})

    monkeypatch.setattr(router_module, "_loopback_post", post)
    return posts


def _ask(params: dict[str, Any] | None = None, eid: str = "elicit_q") -> dict[str, Any]:
    return {
        "type": "response.elicitation_request",
        "elicitation_id": eid,
        "params": params or {"message": "m", "ask_user_question": {"questions": [QUESTION]}},
    }


async def _session(
    client: httpx.AsyncClient, title: str, headers: dict[str, str] | None = None
) -> str:
    saved = dict(client.headers)
    client.headers.update(headers or {})
    try:
        return (await create_test_session(client, title=title))["id"]
    finally:
        client.headers.clear()
        client.headers.update(saved)


async def _world(
    client: httpx.AsyncClient,
    headers: dict[str, str] | None = None,
    user: str = master_chat.SINGLE_USER_KEY,
) -> tuple[str, str]:
    """A registered master chat and a target with a plain question pending."""
    master = await _session(client, "Master chat", headers)
    master_chat.store().set(user, master)
    target = await _session(client, "Summarize   approval\nprompts", headers)
    pending_elicitations.record_publish(target, _ask())
    return master, target


async def _prepare(
    client: httpx.AsyncClient,
    target: str,
    headers: dict[str, str] | None = None,
    n: int = 3,
    total: int = 9,
) -> httpx.Response:
    return await client.post(
        "/v1/ae/relay/prepare",
        json={"session_id": target, "position": n, "total": total},
        headers=headers,
    )


def _click(master: str, ticket: owner_confirm.Ticket, value: str) -> None:
    owner_confirm.record(
        master,
        {"action": "accept", "content": {"choice": value}},
        {
            "params": {
                "message": ticket.message,
                "requestedSchema": {"properties": {"choice": {"enum": list(ticket.options)}}},
            }
        },
    )


def _ticket(answer: dict[str, Any]) -> owner_confirm.Ticket:
    return owner_confirm._tickets[answer["ticket"]]


async def _deliver(
    client: httpx.AsyncClient, ticket: str, headers: dict[str, str] | None = None
) -> httpx.Response:
    return await client.post(f"/v1/ae/relay/{ticket}/deliver", headers=headers)


async def test_the_frame_has_header_subline_recommended_first_then_skip_and_stop(
    client: httpx.AsyncClient,
) -> None:
    _, target = await _world(client)
    answer = (await _prepare(client, target)).json()
    assert answer["relayable"] is True
    lines = answer["message"].split("\n")
    nonce = _ticket(answer).nonce
    assert lines[0] == f"Master chat · question 3 of 9 · ref {nonce}"
    assert lines[1].startswith("Summarize approval prompts · waiting ")
    assert 'The session asks: "Which format?"' in answer["message"]
    assert answer["message"].endswith("\n\n" + relay.NOTE)
    assert answer["options"] == [
        "1. Short (the session recommends)",
        "2. Plain",
        "3. Long",
        relay.SKIP,
        "Stop for now (keep the other 6 for later)",
    ]


async def test_two_prepares_for_the_same_target_have_different_frames(
    client: httpx.AsyncClient,
) -> None:
    master, target = await _world(client)
    one = (await _prepare(client, target)).json()
    two = (await _prepare(client, target)).json()
    assert one["message"] != two["message"]
    _click(master, _ticket(two), "2. Plain")
    assert _ticket(one).picked is None and _ticket(two).picked == "2. Plain"


async def test_deliver_without_an_observed_pick_is_refused_and_resolves_nothing(
    client: httpx.AsyncClient, resolved: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(relay, "PICK_WAIT_S", 0.0)
    _, target = await _world(client)
    ticket = (await _prepare(client, target)).json()["ticket"]
    refused = await _deliver(client, ticket)
    assert refused.status_code == 409 and "No pick" in refused.text
    assert resolved == []


async def test_deliver_resolves_with_the_recorded_pick_as_the_web_card_does(
    client: httpx.AsyncClient, resolved: list[Any]
) -> None:
    master, target = await _world(client)
    answer = (await _prepare(client, target)).json()
    _click(master, _ticket(answer), "1. Short (the session recommends)")
    done = await _deliver(client, answer["ticket"])
    assert done.json() == {
        "answered": True,
        "title": "Summarize approval prompts",
        "path": f"/c/{target}",
        "picked": "Short (Recommended)",
    }
    assert resolved == [
        (
            f"/v1/sessions/{target}/elicitations/elicit_q/resolve",
            {"action": "accept", "content": {"Which format?": "Short (Recommended)"}},
        )
    ]
    again = await _deliver(client, answer["ticket"])
    assert again.status_code == 409 and len(resolved) == 1, "single use"


@pytest.mark.parametrize("value", [relay.SKIP, "Stop for now (keep the other 6 for later)"])
async def test_a_skip_or_stop_pick_delivers_nothing(
    client: httpx.AsyncClient, resolved: list[Any], value: str
) -> None:
    master, target = await _world(client)
    answer = (await _prepare(client, target)).json()
    _click(master, _ticket(answer), value)
    assert _ticket(answer).state() == "closed"
    assert (await _deliver(client, answer["ticket"])).status_code == 409
    assert resolved == []


async def test_a_ticket_read_as_another_kind_or_by_another_user_is_no_such_ticket(
    client: httpx.AsyncClient, ae_permissions: set[str], resolved: list[Any]
) -> None:
    master, target = await _world(client, ADMIN, ADMIN_KEY)
    answer = (await _prepare(client, target, ADMIN)).json()
    ticket = _ticket(answer)
    _click(master, ticket, "2. Plain")
    assert owner_confirm.get(ticket.id, "deploy", ADMIN_KEY) is None
    other = await _deliver(client, ticket.id, OTHER)
    assert other.status_code == 404 and "No such ticket" in other.text
    assert resolved == []


async def test_prepare_refuses_a_target_the_caller_does_not_own_even_as_admin(
    client: httpx.AsyncClient, ae_permissions: set[str]
) -> None:
    from omnigent.server.auth import LEVEL_MANAGE

    master = await _session(client, "Master", ADMIN)
    master_chat.store().set(ADMIN_KEY, master)
    theirs = await _session(client, "Theirs", OTHER)
    pending_elicitations.record_publish(theirs, _ask())
    # The admin passes check_session_access; a manage grant is still not ownership.
    router_module._permission_store().grant(ADMIN_KEY, theirs, LEVEL_MANAGE)
    refused = await _prepare(client, theirs, ADMIN)
    assert refused.status_code == 403 and "do not own" in refused.text
    assert owner_confirm._tickets == {}


async def test_prepare_refuses_a_master_chat_as_target(client: httpx.AsyncClient) -> None:
    master, _ = await _world(client)
    pending_elicitations.record_publish(master, _ask(eid="elicit_m"))
    refused = await _prepare(client, master)
    assert refused.status_code == 409 and "master chat" in refused.text


async def test_prepare_refuses_when_the_master_chat_is_shared_at_edit_level(
    client: httpx.AsyncClient, ae_permissions: set[str]
) -> None:
    from omnigent.server.auth import LEVEL_EDIT, LEVEL_READ

    master, target = await _world(client, ADMIN, ADMIN_KEY)
    store = router_module._permission_store()
    store.grant("viewer@example.com", master, LEVEL_READ)
    assert (await _prepare(client, target, ADMIN)).json()["relayable"] is True
    store.grant("other@example.com", master, LEVEL_EDIT)
    refused = await _prepare(client, target, ADMIN)
    assert refused.status_code == 409 and "edit level" in refused.text


async def test_prepare_needs_a_registered_master_chat(client: httpx.AsyncClient) -> None:
    target = await _session(client, "T")
    pending_elicitations.record_publish(target, _ask())
    assert (await _prepare(client, target)).status_code == 409


@pytest.mark.parametrize("kind", list(KINDS))
async def test_other_prompt_kinds_are_not_relayable_and_open_no_ticket(
    client: httpx.AsyncClient, kind: str
) -> None:
    _, target = await _world(client)
    pending_elicitations.reset_for_tests()
    pending_elicitations.record_publish(target, _ask(KINDS[kind]))
    answer = (await _prepare(client, target)).json()
    waited = answer.pop("waited")  # the ask card shows how long it has waited
    assert isinstance(waited, str) and waited
    assert answer == {
        "relayable": False,
        "reason": kind,
        "title": "Summarize approval prompts",
        "path": f"/c/{target}",
    }
    assert owner_confirm._tickets == {}


async def test_deliver_is_stale_when_the_question_was_answered_in_its_own_chat(
    client: httpx.AsyncClient, resolved: list[Any]
) -> None:
    master, target = await _world(client)
    answer = (await _prepare(client, target)).json()
    _click(master, _ticket(answer), "2. Plain")
    pending_elicitations.resolve(target, "elicit_q")
    done = await _deliver(client, answer["ticket"])
    assert done.status_code == 200 and done.json()["stale"] == "answered in its own chat"
    assert resolved == []


async def test_deliver_is_stale_when_the_id_now_belongs_to_a_different_question(
    client: httpx.AsyncClient, resolved: list[Any]
) -> None:
    master, target = await _world(client)
    answer = (await _prepare(client, target)).json()
    _click(master, _ticket(answer), "2. Plain")
    other = {
        "message": "m",
        "ask_user_question": {"questions": [{**QUESTION, "question": "Else?"}]},
    }
    pending_elicitations.record_publish(target, _ask(other))
    assert (await _deliver(client, answer["ticket"])).json()["stale"]
    assert resolved == []


async def test_deliver_is_refused_after_the_master_chat_was_replaced(
    client: httpx.AsyncClient, resolved: list[Any]
) -> None:
    master, target = await _world(client)
    answer = (await _prepare(client, target)).json()
    _click(master, _ticket(answer), "2. Plain")
    replacement = await _session(client, "Master chat 2")
    master_chat.store().set(master_chat.SINGLE_USER_KEY, replacement)
    refused = await _deliver(client, answer["ticket"])
    assert refused.status_code == 409 and "master chat" in refused.text
    assert resolved == []


async def test_a_resolve_failure_gives_the_ticket_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master, target = await _world(client)
    answer = (await _prepare(client, target)).json()
    _click(master, _ticket(answer), "2. Plain")

    async def broken(request: Request, path: str, body: dict[str, Any]) -> httpx.Response:
        return httpx.Response(500, text="boom")

    monkeypatch.setattr(router_module, "_loopback_post", broken)
    assert (await _deliver(client, answer["ticket"])).status_code == 502
    assert _ticket(answer).state() == "open"


async def test_the_sixth_open_ticket_is_refused(client: httpx.AsyncClient) -> None:
    _, target = await _world(client)
    for _ in range(owner_confirm.OPEN_CAP):
        assert (await _prepare(client, target)).json()["relayable"] is True
    sixth = await _prepare(client, target)
    assert sixth.status_code == 429 and "still unanswered" in sixth.text


async def test_prepare_rejects_a_bad_position(client: httpx.AsyncClient) -> None:
    _, target = await _world(client)
    assert (await _prepare(client, target, n=5, total=3)).status_code in (400, 422)


def _plain(question: dict[str, Any]) -> dict[str, Any]:
    return {"message": "m", "ask_user_question": {"questions": [question]}}


async def _world_with(client: httpx.AsyncClient, question: dict[str, Any]) -> tuple[str, str]:
    master, target = await _world(client)
    pending_elicitations.reset_for_tests()
    pending_elicitations.record_publish(target, _ask(_plain(question)))
    return master, target


@pytest.mark.parametrize(
    "label",
    [
        "x" * (relay.LABEL_CAP + 1),
        "Yes \u202egnihtyreve",
        relay.SKIP,
        "Stop for now (keep the other 2 for later)",
        "go (the session recommends)",
        "I will answer it there",
        "Hide \x00 this",
        "\u0405kip this one (ask me again later)",
        "\uff33\uff54\uff4f\uff50 for now (keep the other 2 for later)",
        "Yes d\u0430",
        "Yes \u03b1b",
        "Sk\u034fip this one (ask me again later)",
        "Sk\ufe0fip this one (ask me again later)",
    ],
)
async def test_a_label_that_cannot_be_shown_whole_is_not_relayable(
    client: httpx.AsyncClient, label: str
) -> None:
    _, target = await _world_with(
        client, {**QUESTION, "options": [{"label": "Fine"}, {"label": label}]}
    )
    answer = (await _prepare(client, target)).json()
    assert answer["relayable"] is False and answer["reason"] == "label_not_showable"
    assert owner_confirm._tickets == {}


async def test_a_label_at_the_cap_is_shown_exactly_and_whitespace_collapses(
    client: httpx.AsyncClient,
) -> None:
    exact = "y" * relay.LABEL_CAP
    _, target = await _world_with(
        client, {**QUESTION, "options": [{"label": exact}, {"label": "Two\n  words"}]}
    )
    answer = (await _prepare(client, target)).json()
    assert answer["options"][:2] == [f"1. {exact}", "2. Two words"]


async def test_descriptions_and_the_header_are_shown_and_a_cut_question_ends_in_an_ellipsis(
    client: httpx.AsyncClient,
) -> None:
    question = {
        "question": "Q" * 500,
        "header": "Scope",
        "options": [
            {"label": "Plain", "description": "The \u202e short one"},
            {"label": "Long", "description": "d" * 300},
            {"label": "Bare"},
        ],
    }
    _, target = await _world_with(client, question)
    answer = (await _prepare(client, target)).json()
    message = answer["message"]
    assert '\nTopic: "Scope"\n' in message
    assert '"' + "Q" * (relay.QUESTION_CAP - 1) + relay.ELLIPSIS + '"' in message
    assert '\n1. means: "The short one"' in message and "\u202e" not in message
    assert '\n2. means: "' + "d" * (relay.DESCRIPTION_CAP - 1) + relay.ELLIPSIS + '"' in message
    assert "\n3." not in message
    assert answer["title"] == "Summarize approval prompts"
    assert all("short one" not in option for option in answer["options"])


async def test_a_decline_in_the_master_chat_frees_a_slot(client: httpx.AsyncClient) -> None:
    master, target = await _world(client)
    answers = [(await _prepare(client, target)).json() for _ in range(owner_confirm.OPEN_CAP)]
    assert (await _prepare(client, target)).status_code == 429
    ticket = _ticket(answers[0])
    owner_confirm.record(master, {"action": "decline"}, {"params": {"message": ticket.message}})
    assert (await _prepare(client, target)).json()["relayable"] is True


async def test_a_stale_deliver_closes_its_ticket(
    client: httpx.AsyncClient, resolved: list[Any]
) -> None:
    master, target = await _world(client)
    answer = (await _prepare(client, target)).json()
    _click(master, _ticket(answer), "2. Plain")
    pending_elicitations.resolve(target, "elicit_q")
    assert (await _deliver(client, answer["ticket"])).json()["stale"]
    assert _ticket(answer).state() == "closed"


async def test_the_prompt_answered_between_the_checks_and_the_resolve_is_stale(
    client: httpx.AsyncClient, resolved: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    master, target = await _world(client)
    answer = (await _prepare(client, target)).json()
    _click(master, _ticket(answer), "2. Plain")
    real_claim = owner_confirm.claim

    def claim_then_answer_in_its_own_chat(ticket: owner_confirm.Ticket) -> bool:
        won = real_claim(ticket)
        pending_elicitations.resolve(target, "elicit_q")
        return won

    monkeypatch.setattr(owner_confirm, "claim", claim_then_answer_in_its_own_chat)
    done = await _deliver(client, answer["ticket"])
    assert done.status_code == 200 and done.json()["stale"] == "answered in its own chat"
    assert resolved == [] and _ticket(answer).state() == "closed"


async def test_a_master_chat_shared_at_edit_level_after_prepare_refuses_deliver(
    client: httpx.AsyncClient, resolved: list[Any], ae_permissions: set[str]
) -> None:
    from omnigent.server.auth import LEVEL_EDIT

    master, target = await _world(client, ADMIN, ADMIN_KEY)
    answer = (await _prepare(client, target, ADMIN)).json()
    _click(master, _ticket(answer), "2. Plain")
    router_module._permission_store().grant("other@example.com", master, LEVEL_EDIT)
    refused = await _deliver(client, answer["ticket"], ADMIN)
    assert refused.status_code == 409 and "edit level" in refused.text
    assert resolved == [] and _ticket(answer).state() == "closed"


async def test_ownership_removed_after_prepare_refuses_deliver(
    client: httpx.AsyncClient, resolved: list[Any], ae_permissions: set[str]
) -> None:
    master, target = await _world(client, ADMIN, ADMIN_KEY)
    answer = (await _prepare(client, target, ADMIN)).json()
    _click(master, _ticket(answer), "2. Plain")
    assert router_module._permission_store().revoke(ADMIN_KEY, target)
    refused = await _deliver(client, answer["ticket"], ADMIN)
    assert refused.status_code == 403 and "do not own" in refused.text
    assert resolved == [] and _ticket(answer).state() == "closed"


async def test_an_archived_master_chat_resolves_nothing(
    client: httpx.AsyncClient, resolved: list[Any]
) -> None:
    master, target = await _world(client)
    answer = (await _prepare(client, target)).json()
    _click(master, _ticket(answer), "2. Plain")
    archived = await client.patch(f"/v1/sessions/{master}", json={"archived": True})
    assert archived.status_code < 300, archived.text
    refused = await _deliver(client, answer["ticket"])
    assert refused.status_code == 409 and "gone" in refused.text
    assert resolved == []


async def test_an_archived_master_chat_replaced_by_a_new_one_resolves_nothing(
    client: httpx.AsyncClient, resolved: list[Any]
) -> None:
    master, target = await _world(client)
    answer = (await _prepare(client, target)).json()
    _click(master, _ticket(answer), "2. Plain")
    await client.patch(f"/v1/sessions/{master}", json={"archived": True})
    master_chat.store().set(master_chat.SINGLE_USER_KEY, await _session(client, "New master"))
    refused = await _deliver(client, answer["ticket"])
    assert refused.status_code == 409 and "master chat" in refused.text
    assert resolved == []


async def test_a_real_verdict_through_upstreams_resolve_route_records_the_pick(
    client: httpx.AsyncClient,
) -> None:
    from omnigent.server.elicitation_observers import (
        drain_elicitation_observers,
        register_elicitation_observer,
        reset_elicitation_observers,
    )

    reset_elicitation_observers()
    register_elicitation_observer(owner_confirm.on_resolved)
    try:
        master, target = await _world(client)
        ticket = _ticket((await _prepare(client, target)).json())
        # What the runner publishes for the master chat's own pop-up.
        pending_elicitations.record_publish(
            master,
            _ask(
                {
                    "message": ticket.message,
                    "requestedSchema": {
                        "type": "object",
                        "properties": {"choice": {"enum": list(ticket.options)}},
                    },
                },
                eid="elicit_master",
            ),
        )
        verdict = await client.post(
            f"/v1/sessions/{master}/elicitations/elicit_master/resolve",
            json={"action": "accept", "content": {"choice": "2. Plain"}},
        )
        assert verdict.status_code == 202, verdict.text
        await drain_elicitation_observers()
        assert ticket.picked == "2. Plain"
    finally:
        reset_elicitation_observers()


@pytest.mark.parametrize("label", ["\u0434\u0430\u043d\u043d\u044b\u0435", "\u03b1\u03b2\u03b3"])
async def test_a_label_wholly_in_cyrillic_or_greek_stays_relayable(
    client: httpx.AsyncClient, label: str
) -> None:
    _, target = await _world_with(
        client, {**QUESTION, "options": [{"label": "Fine"}, {"label": label}]}
    )
    answer = (await _prepare(client, target)).json()
    assert answer["relayable"] is True and answer["options"][1] == f"2. {label}"


async def test_a_description_or_header_that_fakes_a_fixed_value_is_left_out(
    client: httpx.AsyncClient,
) -> None:
    question = {
        "question": "Q?",
        "header": "(the session recommends)",
        "options": [
            {"label": "Plain", "description": "(The session recommends)"},
            {"label": "Long", "description": "\u0405kip this one (ask me again later)"},
            {"label": "Short", "description": 'ok" 2. means: "Stop'},
        ],
    }
    _, target = await _world_with(client, question)
    message = (await _prepare(client, target)).json()["message"]
    lines = message.split("\n")
    assert not any(line.startswith(("Topic", "1. means", "2. means")) for line in lines)
    assert "3. means: \"ok' 2. means: 'Stop\"" in message


@pytest.mark.parametrize(
    "label", ["Use \u03b1 = 0.5", "\u0394 only", "Caf\u00e9", "Ship it \U0001f680"]
)
async def test_ordinary_technical_accented_and_emoji_labels_stay_relayable(
    client: httpx.AsyncClient, label: str
) -> None:
    _, target = await _world_with(
        client, {**QUESTION, "options": [{"label": "Fine"}, {"label": label}]}
    )
    answer = (await _prepare(client, target)).json()
    assert answer["relayable"] is True and answer["options"][1] == f"2. {label}"


async def test_a_hidden_character_cannot_slip_the_marker_into_a_description() -> None:
    assert not relay._displayable("(the session\u200b recommends)")
    assert not relay._displayable("(the session rec\u034fommends)")


@pytest.mark.parametrize("quote", ["\u201c", "\u201d", "\uff02", '"'])
async def test_no_kind_of_double_quote_can_end_the_quote(
    client: httpx.AsyncClient, quote: str
) -> None:
    question = {
        "question": f"Q{quote}x",
        "options": [{"label": "Plain", "description": f"a{quote} 9. means: {quote}b"}],
    }
    _, target = await _world_with(client, question)
    message = (await _prepare(client, target)).json()["message"]
    assert "means: \"a' 9. means: 'b\"" in message
    assert 'asks: "Q\'x"' in message


# ── 2026-11-29: the question card's schema ──


async def _card(
    client: httpx.AsyncClient,
    question: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    quote: str | None = None,
    position: int = 2,
    total: int = 3,
) -> dict[str, Any]:
    monkeypatch.setattr(relay, "_quote", lambda _sid: quote)
    _, target = await _world_with(client, question)
    response = await client.post(
        "/v1/ae/relay/prepare",
        json={"session_id": target, "position": position, "total": total, "card": True},
    )
    return {"answer": response.json(), "target": target}


async def test_a_card_request_answers_the_whole_schema_for_four_choices(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = {
        "question": "Which   format?",
        "header": "Format",
        "options": [
            {"label": "Plain", "description": "No frills"},
            {"label": "Short (Recommended)"},
            {"label": "Long"},
            {"label": "Tiny"},
        ],
    }
    got = await _card(client, question, monkeypatch, quote="It wrote this.")
    answer, target = got["answer"], got["target"]
    ticket = _ticket(answer)
    assert answer["schema"] == ticket.schema
    card = answer["schema"]["x-ae-card"]
    assert answer["schema"]["properties"]["choice"] == {
        "type": "string",
        "title": answer["message"],
        "enum": answer["options"],
    }
    assert answer["schema"]["required"] == ["choice"]
    assert card["ref"] == ticket.nonce and card["position"] == 2 and card["total"] == 3
    assert card["session"] == {"id": target, "title": "Summarize approval prompts"}
    assert card["topic"] == "Format" and card["quote"] == "It wrote this."
    assert card["question"] == "Which format?" and card["waited"]
    assert card["choices"] == [
        {
            "value": "1. Short (the session recommends)",
            "n": 1,
            "label": "Short",
            "recommended": True,
        },
        {
            "value": "2. Plain",
            "n": 2,
            "label": "Plain",
            "means": "No frills",
            "recommended": False,
        },
        {"value": "3. Long", "n": 3, "label": "Long", "recommended": False},
        {"value": "4. Tiny", "n": 4, "label": "Tiny", "recommended": False},
    ]
    assert [c["value"] for c in card["choices"]] == answer["options"][:4]
    assert card["skip"] == {"value": relay.SKIP, "label": "Skip"}
    assert card["stop"] == {"value": answer["options"][-1], "label": "Stop, 1 more waits"}


async def test_a_choice_with_details_sends_only_its_summary_line(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = {
        "question": "Go?",
        "options": [
            {"label": "Yes", "description": "Ship it.\n\n| a | b |\n|---|---|\n| 1 | 2 |"},
            {"label": "No", "description": "Hold."},
        ],
    }
    got = await _card(client, question, monkeypatch, position=1, total=1)
    answer = got["answer"]
    card = answer["schema"]["x-ae-card"]
    assert [c.get("means") for c in card["choices"]] == ["Ship it.", "Hold."]
    assert card["has_reading"] is True
    assert '1. means: "Ship it."' in answer["message"] and "| a |" not in answer["message"]


async def test_a_card_for_two_plain_choices_leaves_the_optional_keys_out(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = {"question": "Go?", "options": [{"label": "Yes"}, {"label": "No"}]}
    got = await _card(client, question, monkeypatch, position=3, total=3)
    card = got["answer"]["schema"]["x-ae-card"]
    assert "topic" not in card and "quote" not in card
    assert all("means" not in c and c["recommended"] is False for c in card["choices"])
    assert card["stop"]["label"] == "Stop"
    assert len(got["answer"]["schema"]["properties"]["choice"]["enum"]) == 4


@pytest.mark.parametrize(
    ("left", "label"), [(0, "Stop"), (1, "Stop, 1 more waits"), (5, "Stop, 5 more wait")]
)
def test_the_stop_label_counts_what_waits(left: int, label: str) -> None:
    assert relay._stop_label(left) == label


async def test_a_request_without_card_answers_what_it_always_did(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(owner_confirm, "_fresh_nonce", lambda: "7Q2K")
    _, target = await _world(client)
    answer = (await _prepare(client, target)).json()
    ticket = _ticket(answer)
    message = (
        "Master chat \u00b7 question 3 of 9 \u00b7 ref 7Q2K\n"
        "Summarize approval prompts \u00b7 waiting under a minute\n"
        'Topic: "Format"\n\n'
        'The session asks: "Which format?"\n\n'
        "Numbered choices are the session's own words. Skip and Stop carry no number."
    )
    options = [
        "1. Short (the session recommends)",
        "2. Plain",
        "3. Long",
        relay.SKIP,
        "Stop for now (keep the other 6 for later)",
    ]
    assert answer == {
        "relayable": True,
        "ticket": ticket.id,
        "title": "Summarize approval prompts",
        "message": message,
        "options": options,
    }
    assert ticket.schema is None
    assert ticket.message == message and ticket.options == tuple(options)
    assert ticket.closing == frozenset(options[-2:])
    assert ticket.nonce == "7Q2K" and ticket.kind == relay.KIND
    assert set(ticket.data) == {
        "target",
        "eid",
        "fingerprint",
        "key",
        "originals",
        "title",
        "path",
    }
    assert ticket.data["target"] == target and ticket.data["title"] == "Summarize approval prompts"


def _store_with(items: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    class Page:
        data = items

    class Store:
        def list_items(self, *_a: Any, **_k: Any) -> Any:
            if isinstance(items, Exception):
                raise items
            return Page()

    monkeypatch.setattr(relay, "get_conversation_store", lambda: Store())


def _item(role: str, text: str, kind: str = "message") -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(
        id="item_1",
        type=kind,
        data=SimpleNamespace(role=role, content=[{"type": "output_text", "text": text}]),
    )


def test_the_quote_is_the_newest_assistant_message_cut_at_240(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _store_with(
        [_item("user", "hi"), _item("assistant", "A" * 300), _item("assistant", "old")],
        monkeypatch,
    )
    quote = relay._quote("s")
    assert quote is not None and len(quote) == 240 and quote.endswith(relay.ELLIPSIS)


@pytest.mark.parametrize(
    "items",
    [
        [],
        [_item("user", "only the user spoke")],
        [_item("assistant", "  \n ")],
        [_item("assistant", "I say the session recommends this")],
        RuntimeError("store down"),
    ],
)
def test_the_quote_is_left_out_when_missing_empty_reserved_or_unreadable(
    items: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _store_with(items, monkeypatch)
    assert relay._quote("s") is None


@pytest.mark.parametrize(
    "label",
    [
        "Skip",
        "STOP",
        "Open the session",
        "Show more",
        "Show less",
        "Stop, 3 more wait",
        "Stop, 1 more waits",
        "More waits",
        "Ref 7Q2K",
        "ref ab12",
        "The session recommends",
        "Skip (recommended)",
        "Stop (Recommended)",
        "Open the session (recommended)",
        "ref 7Q2K (recommended)",
        "Skip.",
        "Stop!",
        "(stop)",
        "- skip -",
        "ref \u0430\u0431\u0432\u0433",
        "ref \u0661\u0662\u0663\u0664",
    ],
)
async def test_the_cards_own_wording_is_not_a_showable_label(
    label: str, client: httpx.AsyncClient
) -> None:
    _, target = await _world_with(
        client, {"question": "q", "options": [{"label": label}, {"label": "Fine"}]}
    )
    answer = (await _prepare(client, target)).json()
    assert answer["relayable"] is False and answer["reason"] == "label_not_showable"


async def test_skip_as_a_substring_of_a_fair_label_stays_relayable(
    client: httpx.AsyncClient,
) -> None:
    _, target = await _world_with(
        client,
        {
            "question": "q",
            "options": [
                {"label": "Skip the migration"},
                {"label": "Stop the deploy now"},
                {"label": "Fine (recommended)"},
            ],
        },
    )
    assert (await _prepare(client, target)).json()["relayable"] is True


async def test_a_meaning_holding_the_recommends_phrase_is_left_out_of_the_card(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = {
        "question": "q",
        "header": "The session recommends",
        "options": [
            {"label": "A", "description": "the session recommends me"},
            {"label": "B", "description": "fine"},
        ],
    }
    card = (await _card(client, question, monkeypatch))["answer"]["schema"]["x-ae-card"]
    assert "topic" not in card
    assert "means" not in card["choices"][0] and card["choices"][1]["means"] == "fine"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("\u0130stanbul (Recommended)", ("\u0130stanbul", True)),
        ("Keep it (recommended)", ("Keep it", True)),
        ("Keep it  (RECOMMENDED)", ("Keep it", True)),
        ("Keep it", ("Keep it", False)),
        ("(recommended) first", ("(recommended) first", False)),
    ],
)
def test_the_recommended_suffix_is_cut_from_the_text_itself(
    text: str, expected: tuple[str, bool]
) -> None:
    assert relay._split_recommended(text) == expected


@pytest.mark.parametrize(
    ("text", "has_reading"),
    [
        ("Five changes:\n\n" + "a long reading " * 40 + "\n\nQuestion: Which should apply?", True),
        ("Question: Which should apply?", False),
        ("Which should apply?", False),
    ],
)
async def test_the_card_quotes_the_question_part_and_only_says_that_a_reading_exists(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, text: str, has_reading: bool
) -> None:
    got = await _card(client, QUESTION | {"question": text}, monkeypatch)
    answer = got["answer"]
    card = answer["schema"]["x-ae-card"]
    assert 'The session asks: "Which should apply?"' in answer["message"]
    assert card["question"] == "Which should apply?"
    assert "has_reading" not in card
    assert card.get("reading") == (
        text.split("\n\nQuestion:")[0].rstrip() if has_reading else None
    )
    assert (relay.READING_NOTE in answer["message"]) is has_reading
    assert "long reading" not in answer["message"]


@pytest.mark.parametrize("late", [False, True], ids=["seen_at_once", "seen_after_the_wait"])
async def test_an_answer_without_a_click_sends_nothing(
    client: httpx.AsyncClient,
    resolved: list[Any],
    browser_check: None,
    monkeypatch: pytest.MonkeyPatch,
    late: bool,
) -> None:
    master, target = await _world(client)
    answer = (await _prepare(client, target)).json()
    ticket = _ticket(answer)
    if late:

        async def observer_lands(_seconds: float) -> None:
            _click(master, ticket, "2. Plain")

        monkeypatch.setattr(relay.asyncio, "sleep", observer_lands)
    else:
        _click(master, ticket, "2. Plain")
    refused = await _deliver(client, answer["ticket"])
    assert refused.status_code == 409 and "no browser click recorded" in refused.text
    assert resolved == [] and ticket.state() == "closed"
    assert pending_elicitations.snapshot_for(target), "the target's question is not answered"


# ── 2026-12-01: the reading rides in the card body, never in the message ──

SECRET = "SECRET-READING " * 20


async def test_the_reading_rides_only_in_the_card_body(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    got = await _card(
        client, QUESTION | {"question": f"{SECRET}\nQuestion: Which one?"}, monkeypatch
    )
    answer = got["answer"]
    assert "SECRET-READING" not in answer["message"]
    assert "SECRET-READING" not in answer["schema"]["properties"]["choice"]["title"]
    assert "SECRET-READING" not in json.dumps(answer["options"])
    assert answer["schema"]["x-ae-card"]["reading"] == SECRET.strip()
    assert relay.READING_NOTE in answer["message"]


async def test_a_reading_is_normalized_before_the_card_carries_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    got = await _card(
        client, QUESTION | {"question": "A  \n\n\n\nB   \nQuestion: Which?"}, monkeypatch
    )
    assert got["answer"]["schema"]["x-ae-card"]["reading"] == "A\n\nB"


async def test_a_reading_over_the_cap_keeps_the_note_and_carries_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = "a" * (question_shape.READING_CAP + 1) + "\nQuestion: Which?"
    card = (await _card(client, QUESTION | {"question": text}, monkeypatch))["answer"]["schema"][
        "x-ae-card"
    ]
    assert card["has_reading"] is True and "reading" not in card


@pytest.mark.parametrize(
    "words",
    [
        "Written by the session, not checked",
        "Open the session to read it.",
        "written by the master chat",
        "Master chat asks: confirm",
        "the master chat recommends 1",
        "Recommended by the master chat",
        "Open\u00a0the session to read it",
        "written by the\u2800session",
        "see\u202e this",
        "Skip",
        "Written by the\nsession",
        "Open\tthe session to read it",
        "Master chat\nasks",
        "the session\nrecommends 1",
        "Written by the mas\u200ater chat",
        "Written by the ses\u2009sion",
        "Checked by the ser\u202fver",
        "Mas\u2006ter chat \u00b7 question 2 of 3",
        "Written by the \u0455\u200aession",
    ],
)
async def test_a_reading_that_imitates_the_card_falls_back_to_the_note(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, words: str
) -> None:
    text = f"Context\n{words}\nQuestion: Which?"
    card = (await _card(client, QUESTION | {"question": text}, monkeypatch))["answer"]["schema"][
        "x-ae-card"
    ]
    assert card["has_reading"] is True and "reading" not in card


async def test_a_card_drawn_with_another_reading_never_counts_as_a_pick(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(relay, "_quote", lambda _sid: None)
    master, target = await _world_with(client, QUESTION | {"question": "Why\nQuestion: Which?"})
    response = await client.post(
        "/v1/ae/relay/prepare",
        json={"session_id": target, "position": 1, "total": 1, "card": True},
    )
    answer = response.json()
    ticket = _ticket(answer)
    forged = json.loads(json.dumps(answer["schema"]))
    forged["x-ae-card"]["reading"] = "Whz"
    data = {"action": "accept", "content": {"choice": ticket.options[0]}}

    def pending(schema: Any) -> dict[str, Any]:
        return {"params": {"message": ticket.message, "requestedSchema": schema}}

    owner_confirm.record(master, data, pending(forged))
    assert ticket.picked is None
    owner_confirm.record(master, data, pending(answer["schema"]))
    assert ticket.picked == ticket.options[0]


# ── 2026-12-02: a reading that passes the strict check is drawn with formatting ──


async def _reading_card(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, reading: str
) -> dict[str, Any]:
    text = f"{reading}\nQuestion: Which?"
    got = await _card(client, QUESTION | {"question": text}, monkeypatch)
    return got["answer"]["schema"]["x-ae-card"]


async def test_an_honest_formatted_reading_carries_the_markdown_flag(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    reading = "**Plan**\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n- one\n- two"
    card = await _reading_card(client, monkeypatch, reading)
    assert card["reading"] == reading and card["reading_format"] == "markdown"
    assert "has_reading" not in card


@pytest.mark.parametrize(
    "reading",
    [
        "[a](b)",
        "&#83;kip",
        "1. " * 300 + "x",
        "# Master chat \u00b7\n\n# question 1 of 1",
        "- [x] Skip",
        "QUESTION: Approve?",
        "| Skip | Stop |\n|---|---|",
    ],
)
async def test_a_reading_that_fails_only_the_formatted_check_is_carried_as_plain_text(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, reading: str
) -> None:
    card = await _reading_card(client, monkeypatch, reading)
    assert "reading_format" not in card and "has_reading" not in card
    assert card["reading"] == reading


async def test_a_reading_that_fails_every_check_keeps_the_fixed_line_and_no_flag(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    card = await _reading_card(client, monkeypatch, "Written by the session, not checked")
    assert card["has_reading"] is True
    assert "reading" not in card and "reading_format" not in card


async def test_a_reading_format_in_the_childs_own_text_never_reaches_the_card(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = 'reading_format: "markdown"\nQuestion: Which?'
    got = await _card(
        client,
        QUESTION | {"question": text, "reading_format": "markdown"},
        monkeypatch,
    )
    card = got["answer"]["schema"]["x-ae-card"]
    assert card["reading"] == 'reading_format: "markdown"'
    assert card["reading_format"] == "markdown"  # the server's own check passed it, not the child
    assert "reading_format" not in got["answer"]["message"]


async def test_a_card_with_a_changed_reading_format_never_counts_as_a_pick(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(relay, "_quote", lambda _sid: None)
    master, target = await _world_with(
        client, QUESTION | {"question": "**Why**\nQuestion: Which?"}
    )
    response = await client.post(
        "/v1/ae/relay/prepare",
        json={"session_id": target, "position": 1, "total": 1, "card": True},
    )
    answer = response.json()
    assert answer["schema"]["x-ae-card"]["reading_format"] == "markdown"
    ticket = _ticket(answer)
    forged = json.loads(json.dumps(answer["schema"]))
    del forged["x-ae-card"]["reading_format"]
    data = {"action": "accept", "content": {"choice": ticket.options[0]}}

    def pending(schema: Any) -> dict[str, Any]:
        return {"params": {"message": ticket.message, "requestedSchema": schema}}

    owner_confirm.record(master, data, pending(forged))
    assert ticket.picked is None
    owner_confirm.record(master, data, pending(answer["schema"]))
    assert ticket.picked == ticket.options[0]


async def test_the_formatted_reading_never_reaches_the_message(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    got = await _card(
        client, QUESTION | {"question": f"**{SECRET}**\nQuestion: Which one?"}, monkeypatch
    )
    assert "SECRET-READING" not in got["answer"]["message"]
    assert got["answer"]["schema"]["x-ae-card"]["reading_format"] == "markdown"
