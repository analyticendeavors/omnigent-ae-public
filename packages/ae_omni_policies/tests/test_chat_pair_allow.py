"""The owner allows two chats from the Send card (2027-01-01).

The card tests drive upstream's real resolve and events routes on the production-shaped OIDC app
of ``test_desktop_signin`` through :class:`browser_click.BrowserClick`, with the pending pop-up
built by upstream's own Claude, Codex and claude-sdk code. Nothing here reaches a live server.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.responses import JSONResponse
from omnigent.runtime import get_conversation_store, pending_elicitations, session_stream
from omnigent.server.elicitation_observers import (
    register_elicitation_observer,
    unregister_elicitation_observer,
)
from omnigent.server.routes._codex_elicitation import (
    _codex_mcp_elicitation_params,
    _codex_mcp_elicitation_response,
)
from omnigent.server.routes.sessions.routes_ae_mcp_elicitation import (
    mcp_elicitation_answer,
    mcp_elicitation_params,
)
from omnigent.server.schemas import ElicitationRequestEvent, ElicitationResult
from test_browser_click import OTHER, _browser, _master, _post, _resolve, _signed_in
from test_browser_proof import OWNER, Oidc
from test_desktop_signin import desk  # noqa: F401 (fixture)
from test_router import _session

from ae_omni_policies import browser_click, chat_pairs, git_mode, labels
from ae_omni_policies import router as router_module

NOTE = "Rebase?"
PICK = {"action": "accept", "content": {"choice": chat_pairs.SEND_ALWAYS}}
WRAPPERS = {"claude": "claude-code-native-ui", "codex": "codex-native-ui"}


def _pressed(card: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """The resolve body of the allow tile: the pick plus the words its card held."""
    shown = card["message"]
    if "form" in extra:
        shown = BUILDERS[extra["form"]](card).message
    return PICK | {"_meta": {chat_pairs.SHOWN_META: shown}}


def _same(session_id: str) -> str:
    return session_id


def _rows() -> dict[str, Any]:
    return chat_pairs.shared_state().snapshot()[0]["allowed"]


def _asks() -> dict[str, Any]:
    return chat_pairs.shared_state().snapshot()[0]["asks"]


def _handoff(old: str, new: str) -> None:
    with git_mode.shared_state().locked() as data:
        data["successors"][old] = {"to": new, "at": 1.0}


# ── the real card and the real resolve ──


@pytest.fixture
def _observer(browser_check: None) -> Iterator[None]:
    pending_elicitations.reset_for_tests()
    register_elicitation_observer(chat_pairs.on_resolved)
    yield
    unregister_elicitation_observer(chat_pairs.on_resolved)


def _publish(chat: str, params: Any, eid: str = "e1") -> None:
    event = ElicitationRequestEvent(
        type="response.elicitation_request", elicitation_id=eid, params=params
    )
    session_stream.publish(chat, event.model_dump())


def _claude(card: dict[str, Any], server: str = "ae") -> Any:
    payload = {
        "mcp_server_name": server,
        "message": card["message"],
        "requested_schema": card["schema"],
    }
    return mcp_elicitation_params(payload)


def _codex(card: dict[str, Any], server: str = "ae") -> Any:
    params = {
        "mode": "form",
        "serverName": server,
        "message": card["message"],
        "requestedSchema": card["schema"],
        "threadId": "t",
        "turnId": "u",
    }
    return _codex_mcp_elicitation_params(1, "mcpServer/elicitation/request", params)


BUILDERS = {"claude": _claude, "codex": _codex}


def _wrap(stores: dict[str, Any], chat: str, form: str) -> None:
    stores["conversation_store"].set_labels(chat, {"omnigent.wrapper": WRAPPERS[form]})


async def _chats(stack: Oidc, stores: dict[str, Any], form: str = "claude") -> tuple[str, str]:
    caller, target = _master(stack, stores), _master(stack, stores)
    stores["conversation_store"].update_conversation(target, title="Their chat")
    if form in WRAPPERS:
        _wrap(stores, caller, form)
    return caller, target


async def _ask(caller: str, target: str, text: str = NOTE) -> Any:
    body = router_module.PairAskRequest(caller=caller, target=target, text=text)
    return await router_module.pair_note_ask(body, user=OWNER)


async def _shown(stack: Oidc, chat: str, card: dict[str, Any], form: str) -> str:
    """Put the card up the way *form* does; the elicitation id."""
    if form in BUILDERS:
        _publish(chat, BUILDERS[form](card))
        return "e1"
    # claude-sdk: the runner's own event, on upstream's real events route.
    _token, cookie = _signed_in(stack)
    published: list[dict[str, Any]] = []
    real = session_stream.publish

    def spy(session_id: str, event: dict[str, Any]) -> Any:
        published.append(event)
        return real(session_id, event)

    session_stream.publish = spy  # type: ignore[assignment]
    try:
        data = {"message": card["message"], "requestedSchema": card["schema"]}
        status = await _post(
            stack,
            f"/v1/sessions/{chat}/events",
            _browser(stack, cookie),
            {"type": "mcp_elicitation", "data": data},
        )
    finally:
        session_stream.publish = real  # type: ignore[assignment]
    assert status == 202
    return next(e["elicitation_id"] for e in published if "elicitation_id" in e)


@pytest.mark.parametrize("form", ["claude", "codex"])
async def test_the_owners_click_on_the_real_card_allows_the_two_chats(
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
    _observer: None,
    form: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caller, target = await _chats(desk, ae_stores, form)
    card = await _ask(caller, f"conv_{target}")
    assert card["message"].startswith('To: "Their chat", a session')
    eid = await _shown(desk, caller, card, form)
    _token, cookie = _signed_in(desk)
    verdicts: list[dict[str, Any]] = []

    def spy(_session: str, _eid: str, data: dict[str, Any], _pending: Any) -> None:
        verdicts.append(data)

    register_elicitation_observer(spy)
    try:
        body = _pressed(card, form=form)
        assert await _post(desk, _resolve(caller, eid), _browser(desk, cookie), body) == 202
    finally:
        unregister_elicitation_observer(spy)
    assert [{r["a"], r["b"]} for r in _rows().values()] == [{caller, target}]
    answer = await router_module.pair_note_ask_result(card["ask"], caller, user=OWNER)
    assert answer == {"on": True, "why": None}
    assert await router_module._pair_note_why(target, caller) is None
    assert await router_module._pair_note_why(caller, target) is None
    # The ``_meta`` reaches the observer and stays out of what either harness is answered.
    sent = {k: v for k, v in verdicts[0].items() if k != "elicitation_id"}
    result = ElicitationResult.model_validate(sent)
    for reply in (
        mcp_elicitation_answer(result).body.decode(),
        json.dumps(_codex_mcp_elicitation_response(result, "mcpServer/elicitation/request", {})),
    ):
        assert chat_pairs.SEND_ALWAYS in reply and chat_pairs.SHOWN_META not in reply


@pytest.mark.parametrize("form", ["claude", "codex"])
@pytest.mark.parametrize("shown", ["missing", "another_card", "without_the_hook_prefix"])
async def test_a_click_on_another_card_than_the_waiting_one_allows_nothing(
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
    _observer: None,
    form: str,
    shown: str,
) -> None:
    if shown == "without_the_hook_prefix" and form == "codex":
        pytest.skip("Codex adds no prefix")
    caller, target = await _chats(desk, ae_stores, form)
    card = await _ask(caller, target)
    _publish(caller, BUILDERS[form](card))
    body = dict(PICK)
    if shown != "missing":
        text = "an older card" if shown == "another_card" else card["message"]
        body["_meta"] = {chat_pairs.SHOWN_META: text}
    _token, cookie = _signed_in(desk)
    assert await _post(desk, _resolve(caller), _browser(desk, cookie), body) == 202
    assert _rows() == {}
    answer = await router_module.pair_note_ask_result(card["ask"], caller, user=OWNER)
    assert answer == {"on": False, "why": "the card on your screen was not the one waiting"}


@pytest.mark.parametrize("form", ["claude", "codex"])
async def test_the_same_card_from_another_server_books_nothing(
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
    _observer: None,
    form: str,
) -> None:
    caller, target = await _chats(desk, ae_stores, form)
    card = await _ask(caller, target)
    params = BUILDERS[form](card, "other")
    if form == "claude":  # its own words without the prefix, as the dangerous look-alike
        params = params.model_copy(update={"message": card["message"]})
    _publish(caller, params)
    _token, cookie = _signed_in(desk)
    body = PICK | {"_meta": {chat_pairs.SHOWN_META: params.message}}
    assert await _post(desk, _resolve(caller), _browser(desk, cookie), body) == 202
    assert _rows() == {}
    assert "on" not in _asks()[card["ask"]] and "why" not in _asks()[card["ask"]]


async def test_a_claude_sdk_chat_gets_two_buttons_and_its_popup_books_nothing(
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
    _observer: None,
) -> None:
    caller, target = await _chats(desk, ae_stores, "claude-sdk")
    assert await _refused(caller, target) == 409
    assert _asks() == {}
    # Even with an ask (a forged label), the sdk pop-up names no server.
    _wrap(ae_stores, caller, "claude")
    card = await _ask(caller, target)
    eid = await _shown(desk, caller, card, "claude-sdk")
    _token, cookie = _signed_in(desk)
    body = _pressed(card)
    assert await _post(desk, _resolve(caller, eid), _browser(desk, cookie), body) == 202
    assert _rows() == {}


@pytest.mark.parametrize("form", ["claude", "codex"])
@pytest.mark.parametrize(
    ("how", "keeps"),
    [
        ("bearer", "why"),
        ("another_user", "why"),
        ("events_route", "why"),
        ("other_elicitation", "why"),
        ("other_session", "open"),
        ("changed_message", "open"),
        ("changed_schema", "open"),
        ("extra_content", "gone"),
        ("send_it", "gone"),
        ("do_not_send", "gone"),
        ("decline", "gone"),
    ],
)
async def test_nothing_else_allows_a_pair(
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
    _observer: None,
    how: str,
    keeps: str,
    form: str,
) -> None:
    caller, target = await _chats(desk, ae_stores, form)
    card = await _ask(caller, target)
    shown, chat = dict(card), caller
    if how == "changed_message":
        shown["message"] = card["message"] + " now"
    if how == "changed_schema":
        shown["schema"] = card["schema"] | {"title": "x"}
    if how == "other_session":
        chat = _master(desk, ae_stores)
    _publish(chat, BUILDERS[form](shown))
    token, cookie = _signed_in(desk)
    pick = _pressed(shown, form=form)
    headers, path, body = _browser(desk, cookie), _resolve(chat), pick
    if how == "bearer":
        headers = {"Authorization": f"Bearer {token}"}
    elif how == "another_user":
        headers = _browser(desk, _signed_in(desk, OTHER)[1])
    elif how == "events_route":
        path = f"/v1/sessions/{chat}/events"
        body = {"type": "approval", "data": {"elicitation_id": "e1", **pick}}
    elif how == "extra_content":
        body = pick | {"content": PICK["content"] | {"x": True}}
    elif how in ("send_it", "do_not_send"):
        value = chat_pairs.SEND_IT if how == "send_it" else chat_pairs.DO_NOT_SEND
        body = {"action": "accept", "content": {"choice": value}}
    elif how == "decline":
        body = {"action": "decline"}
    if how == "other_elicitation":
        # A real waiting pop-up, and the browser mark of a click on another id.
        entry = pending_elicitations.lookup("e1")
        assert entry is not None
        data = {"action": "accept", "content": PICK["content"], "_meta": pick["_meta"]}
        mark = browser_click.came_from_browser.set((OWNER, chat, "e2"))
        try:
            await chat_pairs.on_resolved(chat, "e1", data, entry[1])
        finally:
            browser_click.came_from_browser.reset(mark)
    else:
        await _post(desk, path, headers, body)
    assert _rows() == {}
    row = _asks().get(card["ask"])
    if keeps == "gone":
        assert row is None
    else:
        assert row is not None and "on" not in row and ("why" in row) is (keeps == "why")


async def _refused(caller: str, target: str, text: str = NOTE) -> int:
    answer = await _ask(caller, target, text)
    assert isinstance(answer, JSONResponse), answer
    return answer.status_code


async def test_the_ask_is_refused_where_no_pair_may_be(
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
    _observer: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caller, target = await _chats(desk, ae_stores)
    assert await _refused(caller, caller) == 409
    assert await _refused(caller, ae_stores["conversation_store"].create_conversation().id) == 403
    other = _master(desk, ae_stores)
    ae_stores["conversation_store"].update_conversation(other, title="Their chat")
    first = await _ask(caller, target)
    assert isinstance(first, dict)
    assert await _refused(caller, target) == 409, "the same card is open"
    assert list(_asks()) == [first["ask"]], "and the first sender keeps its ask"
    _wrap(ae_stores, other, "claude")
    assert await _refused(caller, other) == 409, "same words, another chat"
    monkeypatch.setattr(router_module.master_chat, "is_master", lambda sid: sid == other)
    assert await _refused(other, target) == 409
    ae_stores["conversation_store"].update_conversation(target, archived=True)
    assert await _refused(caller, target) == 409
    ae_stores["conversation_store"].update_conversation(target, archived=False)
    _handoff(target, other)
    assert await _refused(caller, target) == 409
    monkeypatch.setattr(router_module.browser_click, "installed", lambda: False)
    assert await _refused(caller, other) == 409


@pytest.mark.parametrize("change", ["archived", "handed_off"])
async def test_a_chat_that_changed_while_the_card_waited_is_not_allowed(
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
    _observer: None,
    change: str,
) -> None:
    caller, target = await _chats(desk, ae_stores)
    card = await _ask(caller, target)
    _publish(caller, _claude(card))
    if change == "archived":
        ae_stores["conversation_store"].update_conversation(target, archived=True)
    else:
        _handoff(target, _master(desk, ae_stores))
    _token, cookie = _signed_in(desk)
    await _post(desk, _resolve(caller), _browser(desk, cookie), _pressed(card, form="claude"))
    assert _rows() == {}
    answer = await router_module.pair_note_ask_result(card["ask"], caller, user=OWNER)
    assert answer["on"] is False and change.split("_")[0] in answer["why"]


def test_the_card_carries_no_extra_key() -> None:
    _question, schema = chat_pairs.send_card("T", "words", always=True)
    assert set(schema) == {"type", "properties", "required"}
    field = schema["properties"]["choice"]
    assert set(field) == {"type", "title", "enum"}
    assert field["enum"] == ["Send it", "Do not send", "Send it, and always allow these two"]
    assert len(chat_pairs.send_card("T", "words")[1]["properties"]["choice"]["enum"]) == 2


# ── the record ──


def _add(state: chat_pairs.PairsState, now: float, target: str = "b", text: str = "m") -> Any:
    return chat_pairs.add_ask(
        state, caller="a", target=target, user="u", message=text, schema={}, now=now
    )


def test_an_ask_survives_a_reload_and_ends_after_25_hours(tmp_path: Path) -> None:
    path = tmp_path / "pairs.json"
    ask, _why = _add(chat_pairs.PairsState(path), now=0.0)
    state = chat_pairs.PairsState(path)
    assert chat_pairs.read_ask(state, ask, now=25 * 3600 - 1) is not None
    assert chat_pairs.read_ask(state, ask, now=25 * 3600) is None
    assert chat_pairs.allow(state, ask, now=25 * 3600) is False
    assert chat_pairs.allow(state, ask, now=1.0) is True
    assert chat_pairs.allow(state, ask, now=2.0) is False, "used once"


def test_an_identical_open_card_is_replaced_only_after_the_popup_life() -> None:
    state = chat_pairs.shared_state()
    assert _add(state, 0.0)[0]
    assert _add(state, chat_pairs.POPUP_S - 1)[0] is None
    second, _ = _add(state, float(chat_pairs.POPUP_S))
    assert second and list(state.snapshot()[0]["asks"]) == [second]
    chat_pairs.end_ask(state, second, "no click")
    assert _add(state, chat_pairs.POPUP_S + 1.0)[0], "an answered card never blocks"


def test_stop_ends_the_cards_still_open_for_the_two_chats() -> None:
    state = chat_pairs.shared_state()
    first, _ = chat_pairs.add_ask(state, caller="a", target="b", user="u", message="1", schema={})
    second, _ = chat_pairs.add_ask(state, caller="b", target="a", user="u", message="2", schema={})
    elsewhere, _ = chat_pairs.add_ask(
        state, caller="a", target="c", user="u", message="3", schema={}
    )
    assert chat_pairs.allow(state, first)
    assert chat_pairs.stop(state, "a", "b", _same)
    assert chat_pairs.allow(state, second) is False, "pressed before Stop, booked after"
    assert _rows() == {} and set(_asks()) == {first, elsewhere}


def test_a_stop_between_the_check_and_the_count_counts_nothing() -> None:
    state = chat_pairs.shared_state()
    chat_pairs.record(state, "c", "o", now=1.0)
    _allow("c", "o")
    assert chat_pairs.find(state, "c", "o", _same) and chat_pairs.allowed(state, "c", "o", _same)
    assert chat_pairs.stop(state, "c", "o", _same)
    assert chat_pairs.take(state, "c", "o", _same) == "not_pair"
    assert state.snapshot()[0]["sent"] == {}


def test_a_drop_from_an_old_reading_keeps_a_newer_allow() -> None:
    state = chat_pairs.shared_state()
    _allow("a", "b")
    read = chat_pairs.allowed(state, "a", "b", _same)
    stale = {key: at - 1 for key, at in read.items()}
    chat_pairs.drop_allowed(state, stale)
    assert len(_rows()) == 1
    chat_pairs.drop_allowed(state, read)
    assert _rows() == {}


def test_open_asks_are_capped_and_answered_ones_make_room(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(chat_pairs, "ASKS_CAP", 2)
    state = chat_pairs.shared_state()
    first, _ = _add(state, 1.0, text="1")
    assert _add(state, 2.0, text="2")[0]
    assert _add(state, 3.0, text="3")[0] is None
    chat_pairs.end_ask(state, first, "no click")
    assert _add(state, 4.0, text="3")[0]
    assert len(state.snapshot()[0]["asks"]) == 2


def test_an_old_file_loads_and_an_unreadable_one_grants_nothing(tmp_path: Path) -> None:
    path = tmp_path / "old.json"
    old = {"pairs": {"c": {"opener": "o", "at": 1.0}}, "sent": {"c": [1.0] * 8}}
    path.write_text(json.dumps(old))
    state = chat_pairs.PairsState(path)
    assert chat_pairs.find(state, "c", "o", _same) == [("c", "o")]
    assert chat_pairs.take(state, "o", "c", _same, now=2.0) == "limit"
    path.write_text("{not json")
    broken = chat_pairs.PairsState(path)
    assert chat_pairs.allowed(broken, "c", "o", _same) == {}
    assert chat_pairs.partners(broken, "c", _same) == set()
    assert _add(broken, 1.0)[0] is None
    assert chat_pairs.stop(broken, "c", "o", _same) is False
    assert path.read_text() == "{not json"


def _allow(a: str, b: str) -> None:
    state = chat_pairs.shared_state()
    ask, why = chat_pairs.add_ask(
        state, caller=a, target=b, user="u", message=f"{a} {b}", schema={}
    )
    assert ask and chat_pairs.allow(state, ask), why


def test_one_count_for_a_pair_whatever_grants_it_and_a_stop_keeps_it() -> None:
    state = chat_pairs.shared_state()
    chat_pairs.record(state, "c", "o", now=1.0)
    _allow("o", "c")
    for n in range(chat_pairs.HOUR_CAP):
        sides = ("c", "o") if n % 2 else ("o", "c")
        assert chat_pairs.take(state, *sides, _same, now=10.0) == "free"
    assert chat_pairs.take(state, "c", "o", _same, now=10.0) == "limit", "not doubled"
    assert chat_pairs.stop(state, "c", "o", _same)
    assert chat_pairs.find(state, "c", "o", _same) == [] and _rows() == {}
    _allow("c", "o")
    assert chat_pairs.take(state, "c", "o", _same, now=11.0) == "limit"


# ── the routes ──


async def _two(client: httpx.AsyncClient) -> tuple[str, str]:
    return await _session(client, "A"), await _session(client, "B")


async def _others(client: httpx.AsyncClient, chat: str) -> list[str]:
    response = await client.get("/v1/ae/pair-notes", params={"session_id": chat})
    assert response.status_code == 200, response.text
    return response.json()["others"]


async def _stop(client: httpx.AsyncClient, chat: str, other: str) -> None:
    response = await client.post(
        "/v1/ae/pair-notes/stop", json={"session_id": chat, "other": other}
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"stopped": True}


async def _free(chat: str, other: str) -> bool:
    return await router_module._pair_note_why(chat, other) is None


async def test_stop_ends_an_allowed_pair_and_every_child_record(
    client: httpx.AsyncClient,
) -> None:
    opener = await _session(client, "Opener")
    child = await _session(client, "Child", {labels.OPENED_BY: opener})
    assert await _others(client, child) == []
    await _stop(client, child, opener)  # nothing on
    new = await _session(client, "New child", {labels.OPENED_BY: opener})
    for made in (child, new):
        chat_pairs.record(chat_pairs.shared_state(), made, opener)
    _handoff(child, new)  # two records now join the same two chats
    _allow(new, opener)
    assert await _others(client, opener) == sorted([child, new])
    assert await _others(client, f"conv_{new}") == [opener]
    await _stop(client, opener, f"conv_{child}")
    assert await _others(client, opener) == []
    assert not await _free(new, opener) and _rows() == {}
    chat_pairs.record(chat_pairs.shared_state(), new, opener)
    assert await _free(new, opener), "a new child start is a new pair"


async def test_an_allowed_pair_ends_when_a_chat_hands_off(client: httpx.AsyncClient) -> None:
    a, b = await _two(client)
    _allow(a, b)
    new = await _session(client, "New")
    _handoff(b, new)
    for caller, target in ((a, new), (new, a), (a, b), (b, a)):
        assert not await _free(caller, target), "the new chat asks again, the old one is over"
    assert await _others(client, a) == [] and await _others(client, new) == []
    await chat_pairs.sweep()
    assert _rows() == {}


async def test_stop_also_clears_the_row_of_a_chat_that_handed_off(
    client: httpx.AsyncClient,
) -> None:
    a, b = await _two(client)
    _allow(a, b)
    _handoff(b, await _session(client, "New"))
    await _stop(client, a, b)
    assert _rows() == {}


@pytest.mark.parametrize("seen_by", ["note", "sweep"])
async def test_an_archived_chat_ends_an_allowed_pair_for_good(
    client: httpx.AsyncClient, seen_by: str
) -> None:
    a, b = await _two(client)
    _allow(a, b)
    await chat_pairs.sweep()
    assert await _free(a, b)
    get_conversation_store().update_conversation(b, archived=True)
    if seen_by == "sweep":
        await chat_pairs.sweep()
    else:
        assert not await _free(a, b)
    assert _rows() == {}
    get_conversation_store().update_conversation(b, archived=False)
    assert not await _free(a, b)


async def test_a_store_that_cannot_be_read_drops_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = await _two(client)
    _allow(a, b)

    async def broken(_session_id: str) -> bool:
        raise OSError("database away")

    monkeypatch.setattr(router_module, "chat_gone", broken)
    with pytest.raises(OSError):
        await chat_pairs.sweep()
    assert len(_rows()) == 1
    assert await _others(client, a) == []


async def test_a_result_not_recorded_yet_is_unknown_never_off(
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
    _observer: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(router_module, "PAIR_WAIT_S", 0.0)
    assert router_module.relay.PICK_WAIT_S > 0
    caller, target = await _chats(desk, ae_stores)
    card = await _ask(caller, target)
    answer = await router_module.pair_note_ask_result(card["ask"], caller, user=OWNER)
    assert answer["on"] is None and "not known yet" in answer["why"]


async def test_the_pair_routes_refuse_a_user_without_access(
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = ae_stores["conversation_store"].create_conversation().id  # granted to nobody

    async def denied(*_args: Any, **_kwargs: Any) -> httpx.Response:
        return httpx.Response(403)

    monkeypatch.setattr(router_module, "_loopback", denied)
    answers = [
        await router_module.pair_note_others(None, chat, user=OWNER),  # type: ignore[arg-type]
        await router_module.pair_note_stop(
            router_module.PairStopRequest(session_id=chat, other="x"), user=OWNER
        ),
        await router_module.pair_note_ask_result("nope", chat, user=OWNER),
    ]
    assert [a.status_code for a in answers] == [403, 403, 403]  # type: ignore[union-attr]


async def test_no_request_turns_a_pair_on(client: httpx.AsyncClient) -> None:
    a, b = await _two(client)
    body = {"caller": a, "target": b, "text": NOTE}
    assert (await client.post("/v1/ae/pair-notes/asks", json=body)).status_code == 409
    result = await client.get("/v1/ae/pair-notes/asks/nope", params={"caller": a})
    assert result.json()["on"] is False
    assert (await client.post("/v1/ae/pair-notes", json=body)).status_code == 422
    assert _rows() == {}
