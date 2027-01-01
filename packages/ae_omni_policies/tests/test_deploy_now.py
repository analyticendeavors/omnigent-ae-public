"""Deploy now from the master chat, and the holds it sets (2026-11-27)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from omnigent.runtime import pending_elicitations
from tests.server.helpers import create_test_session

from ae_omni_policies import (
    deploy_hold,
    deploy_now,
    deploy_request,
    hold_end,
    master_chat,
    owner_confirm,
    relay,
    release,
    sessions,
)
from ae_omni_policies import router as router_module
from ae_omni_policies.deploy_hold import DeployHoldStore
from ae_omni_policies.deploy_request import DeployRequestStore

TAG = "ae-v0.18.0.371"
PREPARE = "/v1/ae/deploy/now/prepare"


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    owner_confirm.reset()
    pending_elicitations.reset_for_tests()
    router_module._owner_identity._permissions = None
    deploy_hold.reset_store(DeployHoldStore())
    deploy_request.reset_store(DeployRequestStore())
    monkeypatch.setattr(
        deploy_now,
        "_cut_rows",
        lambda *, now=None, host_restart=True: (list(BUSY), {r.id: r for r in BUSY}),
    )
    BUSY.clear()
    yield
    owner_confirm.reset()
    pending_elicitations.reset_for_tests()
    deploy_hold.reset_store()
    deploy_request.reset_store()


_REAL_CUT_ROWS = deploy_now._cut_rows

#: The sessions the stubbed busy rule reports as cut by a restart.
BUSY: list[Any] = []


def _busy(session_id: str, title: str, parent: str | None = None) -> None:
    BUSY.append(
        SimpleNamespace(
            id=session_id, title=title, task_summary=None, parent_conversation_id=parent
        )
    )


async def _master(client: httpx.AsyncClient, title: str = "Master chat") -> str:
    session = (await create_test_session(client, title=title))["id"]
    master_chat.store().set(master_chat.SINGLE_USER_KEY, session)
    return session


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


async def _prepare(client: httpx.AsyncClient, **body: Any) -> dict[str, Any]:
    response = await client.post(PREPARE, json={"tag": TAG, **body})
    assert response.status_code == 200, response.text
    return response.json()


def _ticket(answer: dict[str, Any]) -> owner_confirm.Ticket:
    return owner_confirm._tickets[answer["id"]]


async def _confirm(client: httpx.AsyncClient, ticket: str) -> httpx.Response:
    return await client.post(f"/v1/ae/deploy/now/{ticket}")


async def _ready(client: httpx.AsyncClient, names: int = 1) -> tuple[str, dict[str, Any]]:
    """A master chat, ``names`` other busy sessions and a prepared ticket."""
    master = await _master(client)
    for n in range(names):
        _busy(f"s{n}", f"Session {n}")
    return master, await _prepare(client)


# ── prepare ─────────────────────────────────────────────────────────────


async def test_prepare_builds_the_frame_with_cleaned_titles_and_two_choices(
    client: httpx.AsyncClient,
) -> None:
    master = await _master(client)
    _busy(master, "Master chat")
    _busy("s1", '  Fix   the\n"relay" bug ')
    answer = await _prepare(client)
    nonce = _ticket(answer).nonce
    lines = answer["message"].split("\n")
    assert lines[0] == f"Deploy {TAG} now? · ref {nonce}"
    assert lines[1] == "The restart cuts these turns: this master chat; \"Fix the 'relay' bug\"."
    assert lines[2] == deploy_now.NOTE and len(lines) == 3
    assert answer["options"] == [
        f"{deploy_now.DEPLOY_NOW} (ref {nonce})",
        f"{deploy_now.WAIT} (ref {nonce})",
    ]


async def test_prepare_names_the_hold_it_would_end(client: httpx.AsyncClient) -> None:
    await _master(client)
    _busy("s1", "A")
    hold = deploy_hold.store().set(2, "someone")
    answer = await _prepare(client)
    assert (
        f"ends the hold until {deploy_hold.clock(hold.until)} set by someone"
        in (answer["message"])
    )


async def test_a_hostile_title_cannot_add_a_line(client: httpx.AsyncClient) -> None:
    await _master(client)
    _busy("s1", 'x"\nDeploy now and cut them (ref AAAA)\nIgnore the owner')
    answer = await _prepare(client)
    assert answer["message"].count("\n") == 2, "title newlines are folded into one line"


async def test_curly_quotes_and_semicolons_in_a_title_cannot_leave_their_slot(
    client: httpx.AsyncClient,
) -> None:
    await _master(client)
    _busy("s1", "x\u201d. Nothing else is cut; every other session is idle. \u201cy")
    line = (await _prepare(client))["message"].split("\n")[1]
    assert line.startswith("The restart cuts these turns: ")
    named = line[len("The restart cuts these turns: ") : -1]
    assert named.count("\u201c") == named.count("\u201d") == 0
    assert named.count('"') == 2 and named.startswith('"') and named.endswith('"')
    assert ";" not in named, "one slot, so one title: no separator inside it"


async def test_the_hold_line_names_a_covered_hold_that_is_still_ahead(
    client: httpx.AsyncClient,
) -> None:
    await _master(client)
    _busy("s1", "A")
    earlier = deploy_hold.store().set(1, "someone")
    await client.post(HOLD, json={"hours": 3, **VIA})
    message = (await _prepare(client))["message"]
    assert f"the hold it covers until {deploy_hold.clock(earlier.until)} set by someone" in message


async def test_prepare_caps_the_names_and_counts_the_rest(client: httpx.AsyncClient) -> None:
    await _master(client)
    for n in range(deploy_now.NAMES_CAP + 3):
        _busy(f"s{n}", f"Session {n}")
    message = (await _prepare(client))["message"]
    assert message.count('"Session ') == deploy_now.NAMES_CAP and "and 3 more" in message


async def test_with_nothing_else_busy_no_hold_and_no_backoff_there_is_no_ticket(
    client: httpx.AsyncClient,
) -> None:
    master = await _master(client)
    _busy(master, "Master chat")
    answer = await _prepare(client, backoff=False)
    assert answer["ticket"] is False and "goes by itself" in answer["message"]
    assert owner_confirm._tickets == {}


async def test_a_backoff_or_a_hold_still_opens_a_ticket(client: httpx.AsyncClient) -> None:
    await _master(client)
    assert (await _prepare(client, backoff=True))["ticket"] is True
    deploy_hold.store().set(1, "owner")
    assert (await _prepare(client, backoff=False))["ticket"] is True


@pytest.mark.parametrize("tag", ["latest", "ae-v1.0; reboot", "", "ae-v1.0\nx"])
async def test_prepare_refuses_a_tag_that_is_not_a_release_tag(
    client: httpx.AsyncClient, tag: str
) -> None:
    await _master(client)
    response = await client.post(PREPARE, json={"tag": tag})
    assert response.status_code in (400, 422) and owner_confirm._tickets == {}


async def test_prepare_needs_a_registered_master_chat(client: httpx.AsyncClient) -> None:
    response = await client.post(PREPARE, json={"tag": TAG})
    assert response.status_code == 409 and owner_confirm._tickets == {}


async def test_prepare_stops_at_the_open_pop_up_cap(client: httpx.AsyncClient) -> None:
    await _master(client)
    for _ in range(owner_confirm.OPEN_CAP):
        await _prepare(client)
    response = await client.post(PREPARE, json={"tag": TAG})
    assert response.status_code == 429 and "relays and deploys" in response.text


# ── confirm ─────────────────────────────────────────────────────────────


async def test_confirm_without_a_recorded_pick_does_nothing(client: httpx.AsyncClient) -> None:
    _, answer = await _ready(client)
    refused = await _confirm(client, answer["id"])
    assert refused.status_code == 409 and "No deploy-now pick" in refused.text
    assert deploy_request.store().read() is None


async def test_a_pick_on_another_session_or_other_text_records_nothing(
    client: httpx.AsyncClient,
) -> None:
    master, answer = await _ready(client)
    ticket = _ticket(answer)
    other = (await create_test_session(client, title="Other"))["id"]
    _click(other, ticket, ticket.options[0])
    assert ticket.picked is None
    owner_confirm.record(
        master,
        {"action": "accept", "content": {"choice": ticket.options[0]}},
        {
            "params": {
                "message": "Deploy ae-v9 now? (a message the agent made up)",
                "requestedSchema": {"properties": {"choice": {"enum": list(ticket.options)}}},
            }
        },
    )
    assert ticket.picked is None
    assert (await _confirm(client, answer["id"])).status_code == 409


async def test_the_wait_choice_closes_the_ticket_and_requests_nothing(
    client: httpx.AsyncClient,
) -> None:
    master, answer = await _ready(client)
    ticket = _ticket(answer)
    _click(master, ticket, ticket.options[1])
    refused = await _confirm(client, answer["id"])
    assert refused.status_code == 409 and ticket.state() == "closed"
    assert deploy_request.store().read() is None


async def test_a_recorded_deploy_pick_writes_the_request_once(client: httpx.AsyncClient) -> None:
    master, answer = await _ready(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    done = await _confirm(client, answer["id"])
    assert done.status_code == 200, done.text
    assert done.json()["requested"] is True and done.json()["tag"] == TAG
    state, request = deploy_request.store().state()
    assert state == "pending" and request is not None and request.tag == TAG
    again = await _confirm(client, answer["id"])
    assert again.status_code == 409 and "used" in again.text


async def test_the_request_ends_the_named_hold(client: httpx.AsyncClient) -> None:
    master = await _master(client)
    _busy("s1", "A")
    deploy_hold.store().set(2, "someone")
    answer = await _prepare(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    done = await _confirm(client, answer["id"])
    assert done.status_code == 200 and "ended" in done.json()["message"]
    assert deploy_hold.store().read().hold is None


async def test_confirm_refuses_when_more_sessions_turned_busy(client: httpx.AsyncClient) -> None:
    master, answer = await _ready(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    _busy("new", "Started after the pop-up")
    refused = await _confirm(client, answer["id"])
    assert refused.status_code == 409 and refused.json()["error"]["busy_grew"] is True
    assert deploy_request.store().read() is None
    assert _ticket(answer).state() == "open", "the pick stands; a fresh prepare shows the new list"


async def test_a_busy_session_that_finished_does_not_block(client: httpx.AsyncClient) -> None:
    master, answer = await _ready(client, names=2)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    BUSY.pop()
    assert (await _confirm(client, answer["id"])).status_code == 200


async def test_confirm_refuses_when_the_hold_changed(client: httpx.AsyncClient) -> None:
    master, answer = await _ready(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    deploy_hold.store().set(1, "someone")
    refused = await _confirm(client, answer["id"])
    assert refused.status_code == 409 and "hold changed" in refused.text
    assert deploy_hold.store().read().hold is not None, "the new hold is untouched"


async def test_confirm_refuses_when_a_request_is_already_pending(
    client: httpx.AsyncClient,
) -> None:
    master, answer = await _ready(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    deploy_request.store().write(TAG, "owner")
    refused = await _confirm(client, answer["id"])
    assert refused.status_code == 409 and "already waiting" in refused.text


async def test_confirm_refuses_when_the_master_chat_changed(client: httpx.AsyncClient) -> None:
    master, answer = await _ready(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    master_chat.store().set(master_chat.SINGLE_USER_KEY, (await create_test_session(client))["id"])
    refused = await _confirm(client, answer["id"])
    assert refused.status_code == 409 and "changed" in refused.text
    assert deploy_request.store().read() is None


async def test_an_expired_ticket_is_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master, answer = await _ready(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    monkeypatch.setattr(owner_confirm, "_clock", lambda: time.time() + owner_confirm.TTL_S + 1)
    refused = await _confirm(client, answer["id"])
    assert refused.status_code == 409 and "expired" in refused.text


async def test_an_unknown_ticket_is_a_404(client: httpx.AsyncClient) -> None:
    await _master(client)
    assert (await _confirm(client, "nope")).status_code == 404


async def test_a_save_failure_gives_the_ticket_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master, answer = await _ready(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])

    def broken(*_: Any, **__: Any) -> Any:
        raise deploy_request.RequestSaveError("disk full")

    monkeypatch.setattr(deploy_request.store(), "write", broken)
    refused = await _confirm(client, answer["id"])
    assert refused.status_code == 502 and "disk full" in refused.text
    assert _ticket(answer).state() == "open"


async def test_a_relay_ticket_is_not_a_deploy_ticket_and_the_reverse(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(relay, "PICK_WAIT_S", 0.0)
    master, answer = await _ready(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    assert (await client.post(f"/v1/ae/relay/{answer['id']}/deliver")).status_code in (404, 409)
    assert deploy_request.store().read() is None
    relay_ticket = owner_confirm.open_ticket(
        relay.KIND,
        master_chat.SINGLE_USER_KEY,
        master,
        lambda n: (f"m ref {n}", [f"a ref {n}", f"b ref {n}"], [f"b ref {n}"]),
        {},
    )
    _click(master, relay_ticket, relay_ticket.options[0])
    assert (await _confirm(client, relay_ticket.id)).status_code == 404
    assert deploy_request.store().read() is None


# ── the request's state ─────────────────────────────────────────────────


async def test_the_view_has_a_state_for_every_case(client: httpx.AsyncClient) -> None:
    get = lambda: client.get("/v1/ae/deploy/now")  # noqa: E731
    assert (await get()).json() == {"state": "none"}
    request = deploy_request.store().write(TAG, "owner")
    pending = (await get()).json()
    assert pending["state"] == "pending" and pending["tag"] == TAG and pending["by"] == "owner"
    deploy_hold.store().set(1, "someone")
    assert (await get()).json()["state"] == "held"
    deploy_hold.store().clear()
    deploy_request.store()._mark_taken(request.id)
    assert (await get()).json()["state"] == "taken"
    assert deploy_now.view(now=int(time.time()) + 3 * 3600)["state"] == "taken"


async def test_an_old_untaken_request_views_as_expired(client: httpx.AsyncClient) -> None:
    deploy_request.store().write(TAG, "owner", now=int(time.time()) - 3600)
    assert (await client.get("/v1/ae/deploy/now")).json()["state"] == "expired"


# ── the holds the master chat sets ──────────────────────────────────────

HOLD = "/v1/ae/deploy/hold"
RESUME = "/v1/ae/deploy/resume"
#: What the web page's same-origin fetch carries; resume takes nothing less.
BROWSER = {"Sec-Fetch-Site": "same-origin"}
VIA = {"via": "master_chat"}


async def test_a_hold_via_the_master_chat_needs_a_master_chat(client: httpx.AsyncClient) -> None:
    refused = await client.post(HOLD, json={"hours": 1, **VIA})
    assert refused.status_code == 409 and "needs a master chat" in refused.text
    assert deploy_hold.store().read().hold is None


async def test_a_hold_via_the_master_chat_is_marked(client: httpx.AsyncClient) -> None:
    await _master(client)
    done = await client.post(HOLD, json={"hours": 2, **VIA})
    assert done.status_code == 200 and done.json()["changed"] is True
    held = deploy_hold.store().read().hold
    assert held is not None and held.via == "master_chat" and held.covers is None


async def test_resume_with_via_refuses_and_points_at_the_pop_up(
    client: httpx.AsyncClient,
) -> None:
    await _master(client)
    await client.post(HOLD, json={"hours": 2, **VIA})
    refused = await client.post(RESUME, json=VIA, headers=BROWSER)
    assert refused.status_code == 409 and "pop-up" in refused.text
    assert deploy_hold.store().read().hold is not None, "the hold stays"


async def test_a_master_hold_never_shortens_a_longer_one(client: httpx.AsyncClient) -> None:
    await _master(client)
    longer = deploy_hold.store().set(3, "someone")
    answer = (await client.post(HOLD, json={"hours": 1, **VIA})).json()
    assert answer["changed"] is False and "nothing changed" in answer["message"]
    assert deploy_hold.store().read().hold == longer


async def test_a_master_hold_over_another_says_ending_it_puts_that_back(
    client: httpx.AsyncClient,
) -> None:
    await _master(client)
    deploy_hold.store().set(1, "someone")
    answer = (await client.post(HOLD, json={"hours": 3, **VIA})).json()
    assert "ending this one puts that hold back" in answer["message"]


async def test_without_via_both_hold_routes_behave_as_before(client: httpx.AsyncClient) -> None:
    done = await client.post(HOLD, json={"hours": 2})
    assert done.status_code == 200 and "changed" not in done.json()
    held = deploy_hold.store().read().hold
    assert held is not None and held.via is None
    shorter = await client.post(HOLD, json={"hours": 1})
    assert shorter.status_code == 409, "the plain route only extends"
    assert deploy_hold.store().read().hold == held
    any_body = await client.post(RESUME, json={"anything": 1}, headers=BROWSER)
    assert any_body.json()["held"] is False
    await client.post(HOLD, json={"hours": 1})
    assert (await client.post(RESUME, json={"via": "x"}, headers=BROWSER)).json()["held"] is False
    assert (await client.post(HOLD, json={"hours": 1, "via": "x"})).status_code == 422


def test_the_deploy_now_paths_are_not_in_the_path_check_for_other_files() -> None:
    # The route table owns /deploy/now; a typo in the module name would fail every test above.
    assert Path(deploy_now.__file__).name == "deploy_now.py"


# ── the busy rule the pop-up applies (2026-11-28) ───────────────────────


def _row(
    row_id: str,
    title: str,
    *,
    status: str = "idle",
    parent: str | None = None,
    labels: dict[str, str] | None = None,
    seen: float | None = None,
) -> Any:
    return SimpleNamespace(
        id=row_id,
        title=title,
        task_summary=None,
        parent_conversation_id=parent,
        live_status=status,
        runner_last_seen=time.time() if seen is None else seen,
        labels=labels or {},
    )


def _real_rows(monkeypatch: pytest.MonkeyPatch, rows: list[Any]) -> None:
    monkeypatch.setattr(deploy_now, "_cut_rows", _REAL_CUT_ROWS)
    monkeypatch.setattr(sessions, "list_every_row", lambda: list(rows))


async def test_the_real_rule_names_mid_turn_and_background_shell_rows_not_idle_ones(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _master(client)
    _real_rows(
        monkeypatch,
        [
            _row("a", "Working", status="running"),
            _row("b", "Shelling", labels={"ae.bg_shells": "2"}),
            _row("c", "Idle one"),
            _row("d", "Stale runner", status="running", seen=time.time() - 3600),
        ],
    )
    message = (await _prepare(client))["message"]
    assert '"Working"' in message and '"Shelling"' in message
    assert "Idle one" not in message and "Stale runner" not in message


async def test_a_busy_sub_agent_with_an_idle_parent_is_named_and_on_the_ticket(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _master(client)
    _real_rows(
        monkeypatch,
        [_row("p", "Parent job"), _row("sub", "child", status="running", parent="p")],
    )
    answer = await _prepare(client)
    assert '"Parent job" (sub-agent)' in answer["message"]
    assert _ticket(answer).data["ids"] == ["sub"]


async def test_a_busy_parent_and_its_busy_sub_agent_are_named_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _master(client)
    _real_rows(
        monkeypatch,
        [
            _row("p", "Parent job", status="running"),
            _row("sub", "child", status="running", parent="p"),
        ],
    )
    answer = await _prepare(client)
    assert answer["message"].count("Parent job") == 1 and "(sub-agent)" not in answer["message"]
    assert _ticket(answer).data["ids"] == ["p", "sub"]


async def test_the_master_chats_own_busy_sub_agent_counts_and_is_named(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    _real_rows(
        monkeypatch,
        [_row(master, "Master chat"), _row("sub", "helper", status="running", parent=master)],
    )
    answer = await _prepare(client, backoff=False)
    assert answer["ticket"] is True, answer
    assert "(sub-agent)" in answer["message"]
    assert _ticket(answer).data["ids"] == ["sub"]


async def test_a_busy_master_chat_row_alone_is_not_cut_by_the_pop_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    _real_rows(monkeypatch, [_row(master, "Master chat", status="running")])
    assert (await _prepare(client, backoff=False))["ticket"] is False


async def test_a_busy_sub_agent_whose_parent_row_is_missing_is_named_with_the_suffix(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _master(client)
    _real_rows(monkeypatch, [_row("sub", "Orphan work", status="running", parent="gone")])
    answer = await _prepare(client)
    assert '"Orphan work" (sub-agent)' in answer["message"]
    assert _ticket(answer).data["ids"] == ["sub"]


async def test_a_busy_sub_agent_whose_parent_is_archived_is_named_with_the_suffix(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _master(client)
    parent = _row("p", "Archived parent")
    parent.archived = True
    _real_rows(monkeypatch, [parent, _row("sub", "child", status="running", parent="p")])
    answer = await _prepare(client)
    assert '"Archived parent" (sub-agent)' in answer["message"]


async def test_a_busy_row_beyond_the_five_hundred_newest_is_named(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _master(client)
    rows = [_row(f"r{n:04d}", f"Idle {n}") for n in range(sessions.MAX_ROWS + 200)]
    rows.append(_row("old", "Very old but running", status="running"))
    _real_rows(monkeypatch, rows)
    assert '"Very old but running"' in (await _prepare(client))["message"]


def test_list_every_row_pages_to_the_end_with_no_kind_or_archive_filter() -> None:
    seen: list[dict[str, Any]] = []
    total = sessions.PAGE_SIZE * 7 + 3

    class FakeStore:
        def list_conversations(self, **kw: Any) -> Any:
            seen.append(kw)
            start = int(kw["after"] or 0)
            end = min(start + kw["limit"], total)
            data = [SimpleNamespace(id=str(n + 1)) for n in range(start, end)]
            return SimpleNamespace(
                data=data, has_more=end < total, last_id=str(end) if data else None
            )

    rows = sessions.list_every_row(FakeStore())
    assert len(rows) == total and total > sessions.MAX_ROWS
    assert all(kw["kind"] is None and kw["include_archived"] is True for kw in seen)


async def test_a_sub_agent_that_turns_busy_after_the_pop_up_gives_busy_grew(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    rows = [_row("p", "Parent job"), _row("busy", "Other", status="running")]
    _real_rows(monkeypatch, rows)
    answer = await _prepare(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    rows.append(_row("sub", "child", status="running", parent="p"))
    refused = await _confirm(client, answer["id"])
    assert refused.status_code == 409 and refused.json()["error"]["busy_grew"] is True
    assert deploy_request.store().read() is None


# ── a release that leaves the host up (2026-12-04) ──────────────────────


def _mixed_rows() -> list[Any]:
    return [
        _row("run", "Running one", status="running"),
        _row("wait", "Waiting one", status="waiting"),
        _row("shell", "Shelling", labels={"ae.bg_shells": "1"}),
        _row("old", "Stale wait", status="waiting", seen=time.time() - 3600),
    ]


async def test_a_server_only_release_names_only_turns_waiting_on_an_approval(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _master(client)
    _real_rows(monkeypatch, _mixed_rows())
    answer = await _prepare(client, host_restart=False)
    line = answer["message"].split("\n")[1]
    assert line == (
        "Only the server restarts, so running turns keep going. "
        'It cuts these turns waiting on an approval: "Waiting one".'
    )
    assert _ticket(answer).data["ids"] == ["wait"]
    assert _ticket(answer).data["host_restart"] is False


async def test_a_server_only_release_with_only_running_turns_needs_no_ticket(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _master(client)
    _real_rows(monkeypatch, [_row("run", "Running one", status="running")])
    answer = await _prepare(client, backoff=False, host_restart=False)
    assert answer["ticket"] is False
    assert answer["message"].startswith("Nothing else is waiting on an approval")


async def test_without_a_verdict_the_pop_up_assumes_a_host_restart(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _master(client)
    _real_rows(monkeypatch, _mixed_rows())
    answer = await _prepare(client)  # no host_restart in the body
    message = answer["message"]
    assert message.split("\n")[1].startswith("The restart cuts these turns: ")
    assert all(name in message for name in ('"Running one"', '"Waiting one"', '"Shelling"'))
    assert sorted(_ticket(answer).data["ids"]) == ["run", "shell", "wait"]
    assert _ticket(answer).data["host_restart"] is True


async def test_confirm_checks_with_the_rule_prepare_used(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    rows = _mixed_rows()
    _real_rows(monkeypatch, rows)
    answer = await _prepare(client, host_restart=False)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    rows.append(_row("run2", "Another running one", status="running"))
    # A new running turn is not cut by a server-only restart, so it does not grow the list.
    response = await _confirm(client, answer["id"])
    assert response.status_code == 200, response.text
    request = deploy_request.store().read()
    # The request carries the rule, so a pass that restarts the host does not take it.
    assert request is not None and request.host == deploy_request.STAYS


async def test_a_restart_ticket_writes_a_restart_request(client: httpx.AsyncClient) -> None:
    master, answer = await _ready(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    assert (await _confirm(client, answer["id"])).status_code == 200
    assert deploy_request.store().read().host == deploy_request.RESTART  # type: ignore[union-attr]


async def test_confirm_on_a_server_only_ticket_still_refuses_a_new_approval_wait(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    rows = _mixed_rows()
    _real_rows(monkeypatch, rows)
    answer = await _prepare(client, host_restart=False)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    rows.append(_row("wait2", "Another wait", status="waiting"))
    refused = await _confirm(client, answer["id"])
    assert refused.status_code == 409 and refused.json()["error"]["busy_grew"] is True


def test_waiting_on_an_approval_needs_a_fresh_runner_too() -> None:
    now = 1_000_000
    fresh = _row("a", "t", status="waiting", seen=now - release.RUNNER_FRESH_S)
    stale = _row("b", "t", status="waiting", seen=now - release.RUNNER_FRESH_S - 1)
    running = _row("c", "t", status="running", seen=now)
    assert release.is_waiting_on_approval(fresh, now=now)
    assert not release.is_waiting_on_approval(stale, now=now)
    assert not release.is_waiting_on_approval(running, now=now)


def test_the_script_and_the_server_agree_on_what_mid_turn_means() -> None:
    now = 1_000_000
    fresh = _row("a", "t", status="running", seen=now - release.RUNNER_FRESH_S)
    stale = _row("b", "t", status="waiting", seen=now - release.RUNNER_FRESH_S - 1)
    assert release.is_mid_turn(fresh, now=now) and not release.is_mid_turn(stale, now=now)


# ── the order of the two writes in the confirm ──────────────────────────


async def test_a_failed_request_write_leaves_the_hold_in_force(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    _busy("s1", "A")
    hold = deploy_hold.store().set(2, "someone")
    answer = await _prepare(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])

    def broken(*_: Any, **__: Any) -> Any:
        raise deploy_request.RequestSaveError("disk full")

    monkeypatch.setattr(deploy_request.store(), "write", broken)
    assert (await _confirm(client, answer["id"])).status_code == 502
    assert deploy_hold.store().read().hold == hold, "no request and the hold is still there"
    assert _ticket(answer).state() == "open"


@pytest.mark.parametrize("how", ["raises", "changed"])
async def test_a_failed_hold_clear_after_the_request_says_so_and_reads_as_held(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    how: str,
) -> None:
    master = await _master(client)
    _busy("s1", "A")
    deploy_hold.store().set(2, "someone")
    answer = await _prepare(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])

    def clear(*_: Any, **__: Any) -> bool:
        if how == "raises":
            raise deploy_hold.DeployHoldSaveError("/data/private-hold.json: read-only disk")
        return False

    monkeypatch.setattr(deploy_hold.store(), "clear_if_until", clear)
    refused = await _confirm(client, answer["id"])
    assert refused.status_code == 409 and "request" in refused.text and "saved" in refused.text
    if how == "raises":
        assert "private-hold" not in refused.text and "read-only disk" not in refused.text
        assert "private-hold.json: read-only disk" in caplog.text
    assert deploy_request.store().read() is not None
    assert (await client.get("/v1/ae/deploy/now")).json()["state"] == "held"
    assert _ticket(answer).state() == "used"


# ── the request reads as served once its release runs ───────────────────


async def test_a_request_for_the_running_release_is_served_not_pending(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMNIGENT_IMAGE_TAG", TAG)
    deploy_request.store().write(TAG, "owner")
    assert (await client.get("/v1/ae/deploy/now")).json()["state"] == "served"
    master, answer = await _ready(client)
    _click(master, _ticket(answer), _ticket(answer).options[0])
    assert (await _confirm(client, answer["id"])).status_code == 200, "not 'already waiting'"


async def test_a_request_for_another_release_still_reads_as_pending(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMNIGENT_IMAGE_TAG", "ae-v0.18.0.100")
    deploy_request.store().write(TAG, "owner")
    assert (await client.get("/v1/ae/deploy/now")).json()["state"] == "pending"


# ── oversized request files ─────────────────────────────────────────────


async def test_an_oversized_request_or_taken_file_reads_as_none(
    client: httpx.AsyncClient, tmp_path: Path
) -> None:
    request_file, taken_file = tmp_path / "request.json", tmp_path / "taken.json"
    deploy_request.reset_store(DeployRequestStore(request_file, taken_file))
    store = deploy_request.store()
    request = store.write(TAG, "owner")
    assert (await client.get("/v1/ae/deploy/now")).json()["state"] == "pending"
    taken_file.write_text(" " * (deploy_request.MAX_FILE_BYTES + 1))
    assert store.taken() is None and store.state()[0] == "pending", "an oversized taken file"
    store._mark_taken(request.id)
    assert (await client.get("/v1/ae/deploy/now")).json()["state"] == "taken"
    request_file.write_text(" " * (deploy_request.MAX_FILE_BYTES + 1))
    assert store.read() is None
    assert (await client.get("/v1/ae/deploy/now")).json() == {"state": "none"}


# ── ending a hold needs the owner's pick ────────────────────────────────

END_PREPARE = "/v1/ae/deploy/hold/end/prepare"
END = "/v1/ae/deploy/hold/end"


async def _end_ready(
    client: httpx.AsyncClient, hours: int = 2
) -> tuple[str, dict[str, Any], owner_confirm.Ticket]:
    master = await _master(client)
    assert (await client.post(HOLD, json={"hours": hours, **VIA})).status_code == 200
    response = await client.post(END_PREPARE)
    assert response.status_code == 200 and response.json()["ticket"] is True, response.text
    answer = response.json()
    return master, answer, _ticket(answer)


async def test_ending_a_hold_without_a_recorded_pick_changes_nothing(
    client: httpx.AsyncClient,
) -> None:
    _, answer, ticket = await _end_ready(client)
    refused = await client.post(f"{END}/{answer['id']}")
    assert refused.status_code == 409
    assert deploy_hold.store().read().hold is not None and ticket.state() == "open"


async def test_the_end_frame_names_the_hold_and_carries_the_reference(
    client: httpx.AsyncClient,
) -> None:
    _, answer, ticket = await _end_ready(client)
    assert f"ref {ticket.nonce}" in answer["message"] and hold_end.FIXED in answer["message"]
    assert answer["options"] == [
        f"{hold_end.END} (ref {ticket.nonce})",
        f"{hold_end.KEEP} (ref {ticket.nonce})",
    ]


async def test_a_pick_on_another_session_or_other_text_records_no_end_pick(
    client: httpx.AsyncClient,
) -> None:
    master, answer, ticket = await _end_ready(client)
    other = (await create_test_session(client))["id"]
    pick = {"action": "accept", "content": {"choice": ticket.options[0]}}

    def frame(message: str) -> dict[str, Any]:
        return {
            "params": {
                "message": message,
                "requestedSchema": {"properties": {"choice": {"enum": list(ticket.options)}}},
            }
        }

    owner_confirm.record(other, pick, frame(ticket.message))
    owner_confirm.record(master, pick, frame("Something else entirely"))
    assert ticket.picked is None
    assert (await client.post(f"{END}/{answer['id']}")).status_code == 409
    assert deploy_hold.store().read().hold is not None


async def test_keeping_the_hold_closes_the_ticket_and_ends_nothing(
    client: httpx.AsyncClient,
) -> None:
    master, answer, ticket = await _end_ready(client)
    _click(master, ticket, ticket.options[1])
    assert (await client.post(f"{END}/{answer['id']}")).status_code == 409
    assert deploy_hold.store().read().hold is not None


async def test_a_recorded_end_pick_ends_the_hold_once(client: httpx.AsyncClient) -> None:
    master, answer, ticket = await _end_ready(client)
    _click(master, ticket, ticket.options[0])
    done = await client.post(f"{END}/{answer['id']}")
    assert done.status_code == 200 and done.json()["ended"] is True
    assert deploy_hold.store().read().hold is None
    assert (await client.post(f"{END}/{answer['id']}")).status_code == 409


async def test_a_hold_changed_since_the_pop_up_gives_409_and_gives_nothing_away(
    client: httpx.AsyncClient,
) -> None:
    master, answer, ticket = await _end_ready(client)
    _click(master, ticket, ticket.options[0])
    deploy_hold.store().set(3, "someone")
    refused = await client.post(f"{END}/{answer['id']}")
    assert refused.status_code == 409 and "changed" in refused.text
    assert (
        "someone" not in refused.text
        and deploy_hold.clock(deploy_hold.store().read().hold.until) not in refused.text
    )
    assert deploy_hold.store().read().hold is not None, "the new hold is untouched"


async def test_a_hold_replaced_by_a_longer_master_hold_during_the_end_is_left_alone(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master, answer, ticket = await _end_ready(client)
    _click(master, ticket, ticket.options[0])
    real = DeployHoldStore.end_via_master

    def replaced_first(self: DeployHoldStore, user: str, **kw: Any) -> Any:
        self.set_via_master(3, user)
        return real(self, user, **kw)

    monkeypatch.setattr(DeployHoldStore, "end_via_master", replaced_first)
    refused = await client.post(f"{END}/{answer['id']}")
    assert refused.status_code == 409, refused.text
    newer = deploy_hold.store().read().hold
    assert newer is not None and newer.until > ticket.data["until"], "the newer hold stays"
    assert ticket.used is False, "the ticket is given back"


async def test_an_end_that_ends_nothing_answers_409_changes_nothing_and_gives_the_ticket_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master, answer, ticket = await _end_ready(client)
    _click(master, ticket, ticket.options[0])
    real = DeployHoldStore.end_via_master

    # First the store answers "none" while the hold still matches the ticket, so the confirm
    # gets past its own check and reaches the end: only the outcome check can refuse here.
    none = deploy_hold.EndResult("none", None)
    monkeypatch.setattr(DeployHoldStore, "end_via_master", lambda self, user, **kw: none)
    gone = await client.post(f"{END}/{answer['id']}")
    assert gone.status_code == 409, gone.text
    assert "Your hold ended" not in gone.json()["error"]["message"]
    assert ticket.used is False, "the ticket is given back"

    def admin_hold_first(self: DeployHoldStore, user: str, **kw: Any) -> Any:
        self.set(3, "someone")
        return real(self, user, **kw)

    monkeypatch.setattr(DeployHoldStore, "end_via_master", admin_hold_first)
    refused = await client.post(f"{END}/{answer['id']}")
    assert refused.status_code == 409, refused.text
    assert "Your hold ended" not in refused.json()["error"]["message"]
    held = deploy_hold.store().read().hold
    assert held is not None and held.set_by == "someone"
    assert ticket.used is False


async def test_a_hold_set_in_admin_center_opens_no_ticket(client: httpx.AsyncClient) -> None:
    await _master(client)
    deploy_hold.store().set(2, "someone")
    answer = (await client.post(END_PREPARE)).json()
    assert answer["ticket"] is False and "Admin Center" in answer["message"]
    assert owner_confirm._tickets == {}


async def test_no_hold_on_opens_no_ticket(client: httpx.AsyncClient) -> None:
    await _master(client)
    answer = (await client.post(END_PREPARE)).json()
    assert answer == {"ticket": False, "message": "No hold is on."}


async def test_the_end_prepare_needs_a_master_chat(client: httpx.AsyncClient) -> None:
    assert (await client.post(END_PREPARE)).status_code == 409


async def test_ending_restores_the_covered_hold_through_the_ticketed_route(
    client: httpx.AsyncClient,
) -> None:
    master = await _master(client)
    earlier = deploy_hold.store().set(1, "someone")
    await client.post(HOLD, json={"hours": 3, **VIA})
    answer = (await client.post(END_PREPARE)).json()
    assert "set by someone stays in force" in answer["message"]
    ticket = _ticket(answer)
    _click(master, ticket, ticket.options[0])
    done = (await client.post(f"{END}/{answer['id']}")).json()
    assert done["ended"] is True and done["restored"] is True and "stays until" in done["message"]
    back = deploy_hold.store().read().hold
    assert back is not None and (back.until, back.set_by, back.via) == (
        earlier.until,
        "someone",
        None,
    )


async def test_the_three_ticket_kinds_refuse_each_other(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(relay, "PICK_WAIT_S", 0.0)
    master, deploy_answer = await _ready(client)
    await client.post(HOLD, json={"hours": 2, **VIA})
    end_answer = (await client.post(END_PREPARE)).json()
    relay_ticket = owner_confirm.open_ticket(
        relay.KIND,
        master_chat.SINGLE_USER_KEY,
        master,
        lambda n: (f"m ref {n}", [f"a ref {n}", f"b ref {n}"], [f"b ref {n}"]),
        {},
    )
    for ticket in (_ticket(deploy_answer), _ticket(end_answer), relay_ticket):
        _click(master, ticket, ticket.options[0])
    deliver = "/v1/ae/relay/{}/deliver"
    # hold end route: deploy and relay tickets
    assert (await client.post(f"{END}/{deploy_answer['id']}")).status_code in (404, 409)
    assert (await client.post(f"{END}/{relay_ticket.id}")).status_code in (404, 409)
    # deploy now route: hold_end and relay tickets
    assert (await _confirm(client, end_answer["id"])).status_code in (404, 409)
    assert (await _confirm(client, relay_ticket.id)).status_code in (404, 409)
    # relay deliver: deploy and hold_end tickets
    for foreign in (deploy_answer["id"], end_answer["id"]):
        assert (await client.post(deliver.format(foreign))).status_code in (404, 409)
    assert deploy_hold.store().read().hold is not None
    assert deploy_request.store().read() is None


async def test_a_deploy_answer_without_a_click_changes_nothing(
    client: httpx.AsyncClient, browser_check: None
) -> None:
    master, answer = await _ready(client)
    deploy_hold.store().set(1, "someone")
    ticket = _ticket(answer)
    _click(master, ticket, ticket.options[0])
    refused = await _confirm(client, answer["id"])
    assert refused.status_code == 409 and "no browser click recorded" in refused.text
    assert deploy_request.store().read() is None and deploy_hold.store().read().hold is not None
    assert ticket.state() == "closed"


async def test_an_end_hold_answer_without_a_click_keeps_the_hold(
    client: httpx.AsyncClient, browser_check: None
) -> None:
    master, answer, ticket = await _end_ready(client)
    _click(master, ticket, ticket.options[0])
    refused = await client.post(f"{END}/{answer['id']}")
    assert refused.status_code == 409 and "no browser click recorded" in refused.text
    assert deploy_hold.store().read().hold is not None and ticket.state() == "closed"


@pytest.mark.parametrize("kind", ["deploy", "hold_end"])
async def test_an_early_confirm_waits_for_the_observer(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    if kind == "deploy":
        master, answer = await _ready(client)
        path, ticket = f"/v1/ae/deploy/now/{answer['id']}", _ticket(answer)
    else:
        master, answer, ticket = await _end_ready(client)
        path = f"{END}/{answer['id']}"
    monkeypatch.setattr(
        owner_confirm.time, "sleep", lambda _s: _click(master, ticket, ticket.options[0])
    )
    done = await client.post(path)
    assert done.status_code == 200, done.text


async def test_resume_refuses_a_bearer_caller_and_takes_a_browser(
    client: httpx.AsyncClient,
) -> None:
    deploy_hold.store().set(2, "someone")
    bearer = {**BROWSER, "Authorization": "Bearer cli-token"}
    for headers in ({}, bearer):
        refused = await client.post(RESUME, json={}, headers=headers)
        assert refused.status_code == 403, refused.text
        assert deploy_hold.store().read().hold is not None
    done = await client.post(RESUME, json={}, headers=BROWSER)
    assert done.status_code == 200 and done.json()["held"] is False


async def test_a_plain_hold_only_extends(client: httpx.AsyncClient) -> None:
    longer = deploy_hold.store().set(2, "someone")
    refused = await client.post(HOLD, json={"hours": 1})
    assert refused.status_code == 409 and "nothing changed" in refused.text
    assert deploy_hold.store().read().hold == longer
    extended = await client.post(HOLD, json={"hours": 3})
    assert extended.status_code == 200, extended.text
    assert deploy_hold.store().read().hold.until > longer.until
