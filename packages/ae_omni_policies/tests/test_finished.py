"""The finished-sessions list card: what it lists, what starts ticked, what closes (2026-11-29)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from omnigent.runtime import get_conversation_store, pending_elicitations
from tests.server.helpers import create_test_session

from ae_omni_policies import (
    families,
    finished,
    labels,
    master_chat,
    owner_confirm,
    relay,
    your_move,
)
from ae_omni_policies import router as router_module

KEY = master_chat.SINGLE_USER_KEY
OPEN_CARD = "https://github.com/acme/widgets/pull/"


@pytest.fixture(autouse=True)
def _clean() -> Any:
    owner_confirm.reset()
    pending_elicitations.reset_for_tests()
    router_module._owner_identity._permissions = None
    yield
    owner_confirm.reset()
    pending_elicitations.reset_for_tests()


async def _post_item(client: httpx.AsyncClient, session_id: str, role: str, text: str) -> None:
    block = "output_text" if role == "assistant" else "input_text"
    data = {
        "item_type": "message",
        "item_data": {
            "role": role,
            "content": [{"type": block, "text": text}],
            **({"agent": "claude"} if role == "assistant" else {}),
        },
        "response_id": "resp_test",
    }
    resp = await client.post(
        f"/v1/sessions/{session_id}/events",
        json={"type": "external_conversation_item", "data": data},
    )
    assert resp.status_code in (200, 201, 202), resp.text


async def _session(
    client: httpx.AsyncClient, title: str, status: str | None = labels.REVIEW, said: str = ""
) -> str:
    made = await create_test_session(
        client, title=title, labels={labels.STATUS: status} if status else None
    )
    if said:
        await _post_item(client, made["id"], "assistant", said)
    return made["id"]


async def _master(client: httpx.AsyncClient) -> str:
    master = await _session(client, "Master chat", labels.REFERENCE)
    master_chat.store().set(KEY, master)
    return master


def _fetch(urls: dict[str, list[str]]) -> Any:
    async def fetch(path: str) -> httpx.Response:
        session_id = path.split("/")[3]
        reached = {"authenticated": True, "repo": {"name_with_owner": "acme/app"}}
        listed = [{"url": u} for u in urls.get(session_id, [])]
        return httpx.Response(200, json={"prs": listed, **reached})

    return fetch


def _states(by_number: dict[int, str | Exception]) -> Any:
    async def read_state(repo: str, number: int) -> str | None:
        value = by_number[number]
        if isinstance(value, Exception):
            raise value
        return value

    return read_state


async def _prepare(
    fetch: Any = None, read_state: Any = None, **kw: Any
) -> tuple[int, dict[str, Any]]:
    return await finished.prepare(KEY, None, None, fetch or _fetch({}), read_state, **kw)


def _click(
    master: str, answer: dict[str, Any], choice: str = finished.CLOSE, **ticks: Any
) -> None:
    owner_confirm.record(
        master,
        {"action": "accept", "content": {"choice": choice, **ticks}},
        {"params": {"message": answer["message"], "requestedSchema": answer["schema"]}},
    )


def _ticket(answer: dict[str, Any]) -> owner_confirm.Ticket:
    return owner_confirm._tickets[answer["ticket"]]


# ── the summary line ──


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("Intro\n\n**Done:**\n- Shipped the [card](http://x.test/a)\n- Other", "Shipped the card"),
        ("Done:\n\n1. Fixed `parse`\n", "Fixed parse"),
        ("**Done**:\n* **Bold** item", "Bold item"),
        ("Done:\nnot a bullet\n- later", "Done:"),  # no bullet first: the first line
        ("\n\nJust a plain line\nsecond", "Just a plain line"),
        ("x" * 150, "x" * 99 + "…"),
        ("", None),
        ("pаypal login ok", None),  # a Cyrillic letter inside a Latin word fails the display test
        ("Stop for now (keep the other 3", None),  # the connector's own wording
    ],
)
def test_summary_line(text: str, line: str | None) -> None:
    assert finished.summary_line(text) == line


# ── prepare ──


async def test_rows_are_the_callers_finished_sessions_only(client: httpx.AsyncClient) -> None:
    master = await _master(client)
    done = await _session(client, "Done one", said="Done:\n- Built it")
    await _session(client, "Still working", labels.WORKING)
    await _session(client, "Blocked one", labels.BLOCKED)
    asking = await _session(client, "Asks too")
    pending_elicitations.record_publish(
        asking,
        {
            "type": "response.elicitation_request",
            "elicitation_id": "e1",
            "params": {"message": "m"},
        },
    )
    # record_publish stores the pop-up count on a background thread, and prepare reads the
    # stored count, so a slow write let "Asks too" through as a second finished row. Store the
    # count here first, as the sibling tests do; the queued write stores the same value.
    get_conversation_store().set_pending_elicitation_count(asking, 1)
    status, answer = await _prepare()
    assert status == 200 and answer["rows"] == 1 and answer["shown"] == [done]
    assert master not in answer["shown"]
    ticket = _ticket(answer)
    assert ticket.kind == "close" and ticket.options == finished.CHOICES
    assert ticket.closing == {finished.LEAVE, finished.STOP}
    assert f"ref {ticket.nonce}" in answer["message"] and "ticked ones close" in answer["message"]
    row = answer["schema"]["x-ae-card"]["rows"][0]
    assert row["key"] == "s1" and row["status"] == "review" and row["line"] == "Built it"
    assert row["session"] == {"id": done, "title": "Done one"} and "pr" not in row
    assert row["ticked"] is False and answer["schema"]["properties"]["s1"]["default"] is False
    assert answer["schema"]["properties"]["choice"]["enum"] == list(finished.CHOICES)
    assert answer["schema"]["required"] == ["choice"]


async def test_nothing_finished_answers_no_rows_and_opens_no_ticket(
    client: httpx.AsyncClient,
) -> None:
    await _master(client)
    await _session(client, "Working", labels.WORKING)
    assert await _prepare() == (200, {"rows": 0, "more": 0})
    assert owner_confirm._tickets == {}


async def test_no_master_chat_is_refused(client: httpx.AsyncClient) -> None:
    await _session(client, "Done one")
    status, answer = await _prepare()
    assert status == 409 and "no master chat" in answer["message"]


async def test_cap_more_and_exclude(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _master(client)
    ids = [await _session(client, f"S{i}") for i in range(14)]

    items = [{"id": i, "kind": your_move.KIND_REVIEW, "outcome": "solo"} for i in ids]
    monkeypatch.setattr(families, "view", lambda *args, **kwargs: (items, {}))
    status, first = await _prepare()
    assert status == 200 and first["shown"] == ids[:12] and first["more"] == 2
    assert [r["key"] for r in first["schema"]["x-ae-card"]["rows"]] == [
        f"s{n}" for n in range(1, 13)
    ]
    assert (
        first["schema"]["x-ae-card"]["total"] == 12 and first["schema"]["x-ae-card"]["more"] == 2
    )
    status, second = await _prepare(exclude=first["shown"])
    assert second["shown"] == ids[12:] and second["more"] == 0
    assert (await _prepare(exclude=ids))[1] == {"rows": 0, "more": 0}


async def _helper(
    client: httpx.AsyncClient, title: str, lead: str, status: str = labels.REVIEW
) -> str:
    wanted = {labels.STATUS: status, labels.ORCH: lead}
    return (await create_test_session(client, title=title, labels=wanted))["id"]


def _fail(session_id: str) -> None:
    get_conversation_store().set_session_live_status(session_id, "failed")


async def test_helpers_and_leads_with_a_waiting_or_stopped_helper_are_not_listed(
    client: httpx.AsyncClient,
) -> None:
    await _master(client)
    done = await _session(client, "Done lead")
    await _helper(client, "Done helper", done)
    waits = await _session(client, "Lead, helper waits")
    await _helper(client, "Waits", waits, labels.BLOCKED)
    stopped = await _session(client, "Lead, grandchild stopped")
    middle = await _helper(client, "Middle", stopped, labels.WORKING)
    _fail(await _helper(client, "Failed", middle, labels.WORKING))
    idle = await _session(client, "Idle lead", labels.WORKING)
    await _helper(client, "Only helper", idle, labels.BLOCKED)
    status, answer = await _prepare()
    assert status == 200 and answer["shown"] == [done] and answer["more"] == 0
    # A named session keeps its own checks.
    assert (await _prepare(only=stopped))[1]["shown"] == [stopped]


@pytest.mark.parametrize("only", [False, True])
async def test_a_helper_that_stops_after_the_list_keeps_its_lead_open(
    client: httpx.AsyncClient, only: bool
) -> None:
    master = await _master(client)
    lead = await _session(client, "Lead")
    helper = await _helper(client, "Helper", lead, labels.WORKING)
    _status, answer = await _prepare(**({"only": lead} if only else {}))
    _fail(helper)
    _click(master, answer, s1=True)
    patched: list[str] = []

    async def patch(session_id: str) -> tuple[int, str]:
        patched.append(session_id)
        return 200, ""

    _status, out = await finished.close(KEY, None, None, answer["ticket"], patch)
    if only:
        assert patched == [lead]
    else:
        assert patched == [] and out["changed"][0]["why"] == "a helper of it waits or stopped"


async def test_a_listing_read_that_fails_at_the_click_closes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    done = await _session(client, "Done")
    _status, answer = await _prepare()
    _click(master, answer, s1=True)

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("store down")

    patched: list[str] = []

    async def patch(session_id: str) -> tuple[int, str]:
        patched.append(session_id)
        return 200, ""

    with monkeypatch.context() as patching:
        patching.setattr(your_move, "sessions_source", broken)
        status, out = await finished.close(KEY, None, None, answer["ticket"], patch)
    assert status == 503 and "Ask for the list again" in out["message"] and patched == []
    assert _ticket(answer).state() == "open", "the click's ticket is not spent"
    status, out = await finished.close(KEY, None, None, answer["ticket"], patch)
    assert status == 200 and patched == [done]


@pytest.mark.parametrize("bad", [["nope"], ["A" * 32], ["a" * 32] * 201])
async def test_exclude_must_be_session_ids(client: httpx.AsyncClient, bad: list[str]) -> None:
    await _master(client)
    status, answer = await _prepare(exclude=bad)
    assert status == 400 and "exclude" in answer["message"]


async def test_the_tick_rule_and_the_chip(client: httpx.AsyncClient) -> None:
    await _master(client)
    names = ["merged", "several", "open", "mixed", "none", "unreadable", "closed"]
    ids = {n: await _session(client, n) for n in names}
    urls = {
        ids["merged"]: [OPEN_CARD + "418"],
        ids["several"]: [OPEN_CARD + "400", OPEN_CARD + "401"],
        ids["open"]: [OPEN_CARD + "421"],
        ids["mixed"]: [OPEN_CARD + "410", OPEN_CARD + "411"],
        ids["unreadable"]: [OPEN_CARD + "500"],
        ids["closed"]: [OPEN_CARD + "430"],
    }
    states = {
        418: "merged",
        400: "merged",
        401: "merged",
        421: "open",
        410: "merged",
        411: "open",
        500: RuntimeError("github down"),
        430: "closed",
    }
    _, answer = await _prepare(_fetch(urls), _states(states))
    rows = {r["session"]["title"]: r for r in answer["schema"]["x-ae-card"]["rows"]}
    assert rows["merged"]["pr"] == {"number": 418, "more": 0, "state": "merged"}
    assert rows["several"]["pr"] == {"number": 401, "more": 1, "state": "merged"}
    assert rows["open"]["pr"] == {"number": 421, "more": 0, "state": "open"}
    assert rows["mixed"]["pr"] == {"number": 411, "more": 1, "state": "open"}
    assert rows["closed"]["pr"] == {"number": 430, "more": 0, "state": "closed"}
    assert "pr" not in rows["none"] and "pr" not in rows["unreadable"]
    assert rows["unreadable"]["pr_unknown"] is True and "pr_unknown" not in rows["none"]
    assert {t for t, r in rows.items() if r["ticked"]} == {"merged", "several"}
    props = answer["schema"]["properties"]
    for row in rows.values():  # the plain form's default is the card's tick
        assert props[row["key"]]["default"] is row["ticked"]
    assert "pull request 418, merged" in props[rows["merged"]["key"]]["title"]
    assert "no pull request" in props[rows["none"]["key"]]["title"]
    assert "pull request state unavailable" in props[rows["unreadable"]["key"]]["title"]


async def test_no_github_means_no_chip_and_no_tick(client: httpx.AsyncClient) -> None:
    await _master(client)
    sid = await _session(client, "Merged for real")
    _, answer = await _prepare(_fetch({sid: [OPEN_CARD + "1"]}), None)
    assert answer["schema"]["x-ae-card"]["rows"][0]["ticked"] is False


async def test_the_card_block_is_optional_and_the_ticks_are_not(client: httpx.AsyncClient) -> None:
    await _master(client)
    await _session(client, "One")
    _, answer = await _prepare(card=False)
    assert "x-ae-card" not in answer["schema"] and "s1" in answer["schema"]["properties"]


async def test_the_summary_line_leaves_a_row_with_no_message_and_drops_a_bad_one(
    client: httpx.AsyncClient,
) -> None:
    await _master(client)
    await _session(client, "Silent")
    await _session(client, "Odd", said="Stop for now (keep the other 3")
    _, answer = await _prepare()
    assert all("line" not in r for r in answer["schema"]["x-ae-card"]["rows"])


# ── only ──


async def test_only_builds_one_row_whatever_its_status(client: httpx.AsyncClient) -> None:
    await _master(client)
    busy = await _session(client, "Busy", labels.WORKING)
    other = await _session(client, "Other")
    _, answer = await _prepare(only=busy)
    rows = answer["schema"]["x-ae-card"]["rows"]
    assert answer["shown"] == [busy] and answer["more"] == 0 and other not in answer["shown"]
    assert rows[0]["status"] == "working" and rows[0]["ticked"] is False
    assert "(working)" in answer["schema"]["properties"]["s1"]["title"]
    assert _ticket(answer).data["rows"]["s1"]["status"] == "working"
    merged = await _prepare(_fetch({busy: [OPEN_CARD + "9"]}), _states({9: "merged"}), only=busy)
    merged_row = merged[1]["schema"]["x-ae-card"]["rows"][0]
    assert merged_row["pr"]["state"] == "merged" and merged_row["ticked"] is False
    assert merged[1]["schema"]["properties"]["s1"]["default"] is False
    assert merged[1]["schema"]["x-ae-card"]["mode"] == "only"


async def test_only_refusals(client: httpx.AsyncClient) -> None:
    master = await _master(client)
    closed = await _session(client, "Closed", labels.REFERENCE)
    ok = await _session(client, "Fine")
    for only, code in [
        ("short", 400),
        ("a" * 32, 404),
        (master, 409),
        (closed, 409),
    ]:
        status, answer = await _prepare(only=only)
        assert status == code, (only, answer)
    status, answer = await _prepare(only=ok, exclude=["a" * 32])
    assert status == 400 and "only and exclude" in answer["message"]
    assert owner_confirm._tickets == {}


async def test_only_refuses_a_session_the_caller_does_not_own(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _master(client)
    other = await _session(client, "Theirs")
    monkeypatch.setattr(relay, "check_owner", lambda store, who, session_id: False)
    status, answer = await _prepare(only=other)
    assert status == 403 and "do not own" in answer["message"]


async def test_sessions_the_caller_does_not_own_do_not_use_up_the_cap(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _master(client)
    shared = [await _session(client, f"Shared {i}") for i in range(finished.MAX_ROWS)]
    mine = [await _session(client, f"Mine {i}") for i in range(2)]
    monkeypatch.setattr(relay, "check_owner", lambda store, who, session_id: session_id in mine)
    status, answer = await _prepare()
    assert status == 200 and answer["more"] == 0 and sorted(answer["shown"]) == sorted(mine)
    assert not set(shared) & set(answer["shown"])


async def test_a_failed_resources_read_is_unknown_not_no_pull_request(
    client: httpx.AsyncClient,
) -> None:
    await _master(client)
    down = await _session(client, "Host offline")
    await _session(client, "Merged")

    async def fetch(path: str) -> httpx.Response:
        if path.split("/")[3] == down:
            return httpx.Response(503, text="host offline")
        return httpx.Response(200, json={"prs": [{"url": OPEN_CARD + "7"}]})

    _, answer = await _prepare(fetch, _states({7: "merged"}))
    rows = {r["session"]["title"]: r for r in answer["schema"]["x-ae-card"]["rows"]}
    assert rows["Host offline"]["pr_unknown"] is True and rows["Host offline"]["ticked"] is False
    assert "pr" not in rows["Host offline"] and rows["Merged"]["ticked"] is True
    title = answer["schema"]["properties"][rows["Host offline"]["key"]]["title"]
    assert "pull request state unavailable" in title


async def test_pull_request_reads_are_bounded_and_capped(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _master(client)
    monkeypatch.setattr(finished, "MAX_PR_READS", 3)
    monkeypatch.setattr(finished, "PR_READ_PARALLEL", 2)
    ids = [await _session(client, f"S{i}") for i in range(5)]
    urls = {sid: [OPEN_CARD + str(100 + i)] for i, sid in enumerate(ids)}
    seen: list[int] = []
    live = 0
    peak = 0

    async def read_state(repo: str, number: int) -> str | None:
        nonlocal live, peak
        live += 1
        peak = max(peak, live)
        seen.append(number)
        await asyncio.sleep(0.02)
        live -= 1
        return "merged"

    _, answer = await _prepare(_fetch(urls), read_state)
    rows = answer["schema"]["x-ae-card"]["rows"]
    assert sorted(seen) == [100, 101, 102] and peak == 2
    by_pr = {urls[r["session"]["id"]][0][-3:]: r for r in rows}
    assert all(by_pr[n]["ticked"] for n in ("100", "101", "102"))
    for n in ("103", "104"):  # past the cap: tracked, unknown, never ticked
        assert (
            by_pr[n]["pr_unknown"] is True and by_pr[n]["ticked"] is False and "pr" not in by_pr[n]
        )


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("Fixed ae_omni_policies and build_all.py", "Fixed ae_omni_policies and build_all.py"),
        ("Did **the thing** and `code_x` and *it*", "Did the thing and code_x and it"),
        ("Edited __init__.py and __main__", "Edited __init__.py and __main__"),
        ("call foo(**kwargs) then **done**", "call foo(**kwargs) then done"),
        ("snake_case_name and 2 * 3 * 4", "snake_case_name and 2 * 3 * 4"),
    ],
)
def test_marks_off_keeps_underscores_that_are_not_pairs(text: str, line: str) -> None:
    assert finished.summary_line(text) == line


# ── close ──


class Patches:
    """A stand-in for the server's PATCH of a session; records the calls, fails on request."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any] | None]] = []
        self.fail: set[str] = set()

    async def __call__(
        self, request: Any, method: str, path: str, body: dict[str, Any] | None = None
    ) -> httpx.Response:
        self.calls.append((path, body))
        return httpx.Response(500 if path.rsplit("/", 1)[-1] in self.fail else 200, text="x")


@pytest.fixture
def patches(monkeypatch: pytest.MonkeyPatch) -> Patches:
    fake = Patches()
    monkeypatch.setattr(router_module, "_loopback", fake)
    return fake


async def _list(client: httpx.AsyncClient, n: int = 3) -> tuple[str, list[str], dict[str, Any]]:
    master = await _master(client)
    ids = [await _session(client, f"S{i}", said=f"Done:\n- Item {i}") for i in range(n)]
    _, answer = await _prepare()
    order = answer["shown"]  # whatever order the list came in
    assert sorted(order) == sorted(ids)
    return master, order, answer


async def _close(client: httpx.AsyncClient, answer: dict[str, Any]) -> httpx.Response:
    return await client.post(f"/v1/ae/finished/{answer['ticket']}/close")


async def test_close_sets_only_the_ticked_rows_to_reference(
    client: httpx.AsyncClient, patches: Patches
) -> None:
    master, order, answer = await _list(client)
    _click(master, answer, s1=True, s2=False, s3=True)
    done = await _close(client, answer)
    assert done.status_code == 200, done.text
    body = done.json()
    assert [r["id"] for r in body["closed"]] == [order[0], order[2]]
    assert [r["id"] for r in body["left"]] == [order[1]]
    assert body["changed"] == [] and body["failed"] == []
    assert body["closed"][0]["path"] == f"/c/{order[0]}"
    assert [p for p, _ in patches.calls] == [f"/v1/sessions/{i}" for i in (order[0], order[2])]
    assert patches.calls[0][1] == {"labels": {labels.STATUS: labels.REFERENCE}}


async def test_a_missing_tick_key_counts_as_not_ticked(
    client: httpx.AsyncClient, patches: Patches
) -> None:
    master, order, answer = await _list(client)
    _click(master, answer, s2=True)
    body = (await _close(client, answer)).json()
    assert [r["id"] for r in body["closed"]] == [order[1]]
    assert len(body["left"]) == 2


async def test_the_ticket_is_used_after_one_call(
    client: httpx.AsyncClient, patches: Patches
) -> None:
    master, _, answer = await _list(client, 1)
    _click(master, answer, s1=True)
    assert (await _close(client, answer)).status_code == 200
    again = await _close(client, answer)
    assert again.status_code == 409 and len(patches.calls) == 1


async def test_without_a_recorded_close_pick_nothing_closes(
    client: httpx.AsyncClient, patches: Patches, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(relay, "PICK_WAIT_S", 0.0)
    master, _, answer = await _list(client, 1)
    assert (await _close(client, answer)).status_code == 409  # no click at all
    _click(master, answer, choice=finished.LEAVE, s1=True)  # a Leave pick closes the ticket
    assert (await _close(client, answer)).status_code == 409
    assert patches.calls == []


async def test_an_unknown_ticket_is_404_and_the_master_chat_must_still_be_the_same(
    client: httpx.AsyncClient, patches: Patches
) -> None:
    assert (await client.post("/v1/ae/finished/nope/close")).status_code == 404
    master, _, answer = await _list(client, 1)
    _click(master, answer, s1=True)
    master_chat.store().set(KEY, await _session(client, "New master", labels.REFERENCE))
    assert (await _close(client, answer)).status_code == 409 and patches.calls == []


async def test_a_session_whose_status_changed_stays_open(
    client: httpx.AsyncClient, patches: Patches
) -> None:
    master, order, answer = await _list(client, 2)
    _click(master, answer, s1=True, s2=True)
    moved = await client.patch(
        f"/v1/sessions/{order[0]}", json={"labels": {labels.STATUS: labels.WORKING}}
    )
    assert moved.status_code == 200, moved.text
    body = (await _close(client, answer)).json()
    assert [r["id"] for r in body["closed"]] == [order[1]]
    assert body["changed"][0]["id"] == order[0] and "did something" in body["changed"][0]["why"]


async def test_a_new_assistant_message_keeps_a_session_open_but_a_note_does_not(
    client: httpx.AsyncClient, patches: Patches
) -> None:
    master, order, answer = await _list(client, 2)
    _click(master, answer, s1=True, s2=True)
    await _post_item(client, order[0], "assistant", "One more thing.")
    await _post_item(client, order[1], "user", "Merge watcher: PR #1 merged.")
    body = (await _close(client, answer)).json()
    assert [r["id"] for r in body["changed"]] == [order[0]]
    assert [r["id"] for r in body["closed"]] == [order[1]]


async def test_a_new_tool_item_keeps_a_session_open(
    client: httpx.AsyncClient, patches: Patches
) -> None:
    master, order, answer = await _list(client, 2)
    _click(master, answer, s1=True, s2=True)
    resp = await client.post(
        f"/v1/sessions/{order[0]}/events",
        json={
            "type": "external_conversation_item",
            "data": {
                "item_type": "function_call",
                "item_data": {
                    "name": "Bash",
                    "arguments": "{}",
                    "call_id": "c1",
                    "agent": "claude",
                },
                "response_id": "resp_test",
            },
        },
    )
    assert resp.status_code in (200, 201, 202), resp.text
    body = (await _close(client, answer)).json()
    assert [r["id"] for r in body["changed"]] == [order[0]]
    assert [r["id"] for r in body["closed"]] == [order[1]]


async def test_a_session_that_cannot_be_read_stays_open(
    client: httpx.AsyncClient, patches: Patches, monkeypatch: pytest.MonkeyPatch
) -> None:
    master, _, answer = await _list(client, 1)
    _click(master, answer, s1=True)

    def broken(session_id: str) -> Any:
        raise RuntimeError("store down")

    monkeypatch.setattr(finished, "_newest_assistant", broken)
    body = (await _close(client, answer)).json()
    assert body["closed"] == [] and "could not be read" in body["changed"][0]["why"]
    assert patches.calls == []


async def test_a_session_the_caller_no_longer_owns_stays_open(
    client: httpx.AsyncClient, patches: Patches, monkeypatch: pytest.MonkeyPatch
) -> None:
    master, _, answer = await _list(client, 1)
    _click(master, answer, s1=True)
    monkeypatch.setattr(relay, "check_owner", lambda store, who, session_id: False)
    body = (await _close(client, answer)).json()
    assert "not yours" in body["changed"][0]["why"] and patches.calls == []


async def test_a_failed_patch_is_reported_and_the_rest_still_close(
    client: httpx.AsyncClient, patches: Patches
) -> None:
    master, order, answer = await _list(client, 3)
    _click(master, answer, s1=True, s2=True, s3=True)
    patches.fail = {order[0]}
    body = (await _close(client, answer)).json()
    assert [r["id"] for r in body["failed"]] == [order[0]] and "500" in body["failed"][0]["why"]
    assert [r["id"] for r in body["closed"]] == [order[1], order[2]]


async def test_prepare_route_answers_the_ticket_and_refuses_both_only_and_exclude(
    client: httpx.AsyncClient,
) -> None:
    await _master(client)
    sid = await _session(client, "One")
    ok = await client.post("/v1/ae/finished/prepare", json={})
    assert ok.status_code == 200 and ok.json()["shown"] == [sid]
    both = await client.post("/v1/ae/finished/prepare", json={"only": sid, "exclude": [sid]})
    assert both.status_code == 400
    extra = await client.post("/v1/ae/finished/prepare", json={"session_id": sid})
    assert extra.status_code == 422
    none = await client.post("/v1/ae/finished/prepare", json={"exclude": [sid]})
    assert none.json() == {"rows": 0, "more": 0}
    assert json.dumps(ok.json()["schema"])  # plain JSON all the way down


async def test_a_close_answer_without_a_click_closes_nothing(
    client: httpx.AsyncClient, patches: Patches, browser_check: None
) -> None:
    master, _, answer = await _list(client, 2)
    _click(master, answer, s1=True, s2=True)
    refused = await _close(client, answer)
    assert refused.status_code == 409 and "no browser click recorded" in refused.text
    assert patches.calls == [] and _ticket(answer).state() == "closed"
