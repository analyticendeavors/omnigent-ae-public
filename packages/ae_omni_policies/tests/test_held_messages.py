"""Messages saved while the slot limit asks (:mod:`ae_omni_policies.held_messages`).

Each test names its number in the design's list. They run through the real ``POST /events`` route,
policy engine, approval card and resolve route; only the runner behind the chat is a stub. Number
16 is the web client's (``upstream/web/src/lib/aeHeldMessages.test.tsx``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from omnigent.runtime import get_caps, get_conversation_store, pending_inputs, session_stream
from omnigent.runtime.caps import RuntimeCaps
from omnigent.server import ae_input_hold
from omnigent.server.routes import sessions as sessions_module
from omnigent.server.routes._sessions import orchestration
from omnigent.server.routes._sessions.common import _session_status_cache
from omnigent.server.routes._sessions.helpers import _NativeTerminalEnsureOutcome
from omnigent.spec.types import FunctionPolicySpec, FunctionRef
from tests.server.helpers import create_test_agent, create_test_session

from ae_omni_policies import archived_return, cards, held_messages, labels, merge_watch

#: What the app's own page sends; a loopback, a runner and an agent do not.
APP = {"sec-fetch-site": "same-origin"}


def other_policy(event: dict[str, Any]) -> dict[str, Any] | None:
    """A second policy that asks about, or denies, lines that say so."""
    if event.get("type") != "request":
        return None
    text = json.dumps(event.get("data"))
    if "deny this" in text:
        return {"result": "DENY", "reason": "other policy says no"}
    return {"result": "ASK", "reason": "other policy asks"} if "ask this" in text else None


def _sid(n: int) -> str:
    return f"{n:032x}"


def _message(text: str, n: int | None = None, files: tuple[str, ...] = ()) -> dict[str, Any]:
    content: list[dict[str, Any]] = [{"type": "input_text", "text": text}] if text else []
    content += [{"type": "input_image", "file_id": f} for f in files]
    data: dict[str, Any] = {"role": "user", "content": content}
    if n is not None:
        data["stable_id"] = _sid(n)
    return {"type": "message", "data": data}


async def _until(check: Callable[[], Any], timeout_s: float = 10.0) -> Any:
    async with asyncio.timeout(timeout_s):
        while not (found := check()):
            await asyncio.sleep(0.01)
    return found


class Box:
    """One server with the limit full, a new native chat, and a stub runner."""

    def __init__(self, app: FastAPI, client: httpx.AsyncClient, path: Path) -> None:
        self.app = app
        self.client = client
        self.path = path
        self.sid = ""
        self.sent: list[str] = []
        self.events: list[dict[str, Any]] = []
        self.on_forward: Callable[[str], Any] | None = None
        self._lifespan: Any = None

    async def boot(self) -> None:
        cards.reset_shared()
        self._lifespan = held_messages.lifespan(self.app)
        await self._lifespan.__aenter__()

    async def down(self) -> None:
        if self._lifespan is not None:
            await self._lifespan.__aexit__(None, None, None)
            self._lifespan = None

    async def runner(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/events"):
            body = json.loads(request.content)
            if body.get("type") == "message":
                text = "".join(b.get("text", "") for b in body.get("content") or [])
                self.sent.append(text)
                if self.on_forward is not None:
                    await self.on_forward(text)
        return httpx.Response(202, json={})

    async def send(self, body: dict[str, Any], headers: dict[str, str] | None = None) -> Any:
        return await self.client.post(
            f"/v1/sessions/{self.sid}/events",
            json=body,
            headers=APP if headers is None else headers,
        )

    async def picture(self, name: str) -> str:
        answer = await self.client.post(
            f"/v1/sessions/{self.sid}/resources/files",
            files={"file": (name, b"\x89PNG\r\n\x1a\n", "image/png")},
        )
        assert answer.status_code < 300, answer.text
        return answer.json()["id"]

    async def press(self, action: str) -> httpx.Response:
        hold = await _until(self.holds)
        card = held_messages.CARD_PREFIX + hold[0]["id"]
        await _until(lambda: card in orchestration._harness_elicitation_registry)
        return await self.client.post(
            f"/v1/sessions/{self.sid}/elicitations/{card}/resolve",
            json={"action": action},
            headers=APP,
        )

    def holds(self) -> list[dict[str, Any]]:
        """What the file on disk says, not what memory says."""
        try:
            held = json.loads(self.path.read_text()).get("held", {})
        except FileNotFoundError:
            return []
        return list(held.values())

    def lines(self) -> list[str]:
        return [held_messages._text(x["event"]) for h in self.holds() for x in h["lines"]]

    def statuses(self) -> list[str]:
        return [e["status"] for e in self.events if e["type"] == "session.status"]

    async def returned(self) -> dict[str, Any]:
        (hold,) = await _until(lambda: [h for h in self.holds() if h["state"] == "returned"])
        return hold

    async def held_route(self, hold_id: str, what: str, **body: Any) -> httpx.Response:
        return await self.client.post(f"/v1/ae/held/{hold_id}/{what}", json=body, headers=APP)

    def cards_open(self) -> list[str]:
        return [
            key
            for key in orchestration._harness_elicitation_registry
            if key.startswith(held_messages.CARD_PREFIX)
        ]


@pytest_asyncio.fixture()
async def box(
    app: FastAPI, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> AsyncIterator[Box]:
    path = tmp_path / "ae-cards.json"
    monkeypatch.setenv(cards.STATE_FILE_ENV, str(path))
    monkeypatch.setenv(held_messages.ENABLED_ENV, "1")
    monkeypatch.setattr(held_messages, "POLL_S", 0.05)
    policies = [
        FunctionPolicySpec(
            name="ae_slot_cap",
            on=None,
            function=FunctionRef(
                path="ae_omni_policies.slot_cap.slot_cap", arguments={"limit": 1, "mode": "warn"}
            ),
        ),
        FunctionPolicySpec(
            name="other", on=None, function=FunctionRef(path=f"{__name__}.other_policy")
        ),
    ]
    caps = RuntimeCaps(execution_timeout=get_caps().execution_timeout, default_policies=policies)
    monkeypatch.setattr("omnigent.server.routes.sessions.get_caps", lambda: caps)
    monkeypatch.setattr(
        sessions_module,
        "_ensure_native_terminal_ready",
        AsyncMock(return_value=_NativeTerminalEnsureOutcome(error=None)),
    )
    monkeypatch.setattr(
        sessions_module, "_ensure_runner_session_initialized", AsyncMock(return_value=True)
    )
    pending_inputs.reset_for_tests()
    made = Box(app, client, path)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(made.runner), base_url="http://runner"
    ) as runner:
        for target in (
            "omnigent.server.routes.sessions._get_runner_client",
            "omnigent.server.routes._sessions.orchestration._get_runner_client",
        ):
            monkeypatch.setattr(target, AsyncMock(return_value=runner))
        await create_test_session(
            client, title="Busy", labels={labels.STATUS: "working", labels.STARTED: "1700000000"}
        )
        agent = await create_test_agent(client, name="claude-native-ui")
        created = await client.post(
            "/v1/sessions",
            json={
                "agent_id": agent["id"],
                "labels": {
                    "omnigent.ui": "terminal",
                    "omnigent.wrapper": "claude-code-native-ui",
                },
            },
        )
        assert created.status_code == 201, created.text
        made.sid = created.json()["id"]
        publish = session_stream.publish

        def watch(session_id: str, event: dict[str, Any]) -> None:
            if session_id == made.sid:
                made.events.append({**event, "lines_on_disk": made.lines()})
            publish(session_id, event)

        monkeypatch.setattr(session_stream, "publish", watch)
        await made.boot()
        try:
            yield made
        finally:
            await made.down()
            ae_input_hold.reset_input_hold()
            held_messages._holding.clear()
            held_messages._delivered.clear()
            cards.reset_shared()
            pending_inputs.reset_for_tests()


def _text_events(box: Box) -> str:
    return json.dumps([{k: v for k, v in e.items() if k != "lines_on_disk"} for e in box.events])


# --------------------------------------------------------------------------- 1, 2, 15


async def test_01_saved_whole_before_the_card_is_published(box: Box) -> None:
    files = (await box.picture("a.png"), await box.picture("b.png"))
    answer = await box.send(_message("fix the header", 1, files))
    assert answer.status_code == 202, answer.text
    assert answer.json()["held"] is True and answer.json()["queued"] is False
    slash = {"type": "slash_command", "data": {"kind": "skill", "name": "x", "arguments": "y"}}
    joined = await box.send(slash)
    assert joined.json()["hold_id"] == answer.json()["hold_id"], joined.text
    (hold,) = box.holds()
    assert answer.json()["line_id"] == hold["lines"][0]["id"]
    assert hold["lines"][0]["event"] == _message("fix the header", 1, files)
    assert hold["lines"][1]["event"]["type"] == "slash_command"
    minted = {"stable_id": hold["lines"][1]["stable_id"]}
    assert hold["lines"][1]["event"]["data"] == slash["data"] | minted
    asked = await _until(
        lambda: [e for e in box.events if e["type"] == "response.elicitation_request"]
    )
    assert asked[0]["lines_on_disk"][0] == "fix the header"
    assert asked[0]["elicitation_id"] == held_messages.CARD_PREFIX + hold["id"]
    assert box.sent == []


async def test_01_the_route_takes_the_id_it_gave_on_every_kind_of_event(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``post_event`` asks the hooks about two kinds of event, so only these are ever saved."""
    skill = AsyncMock(return_value="Do x with y.")
    monkeypatch.setattr(
        "omnigent.server.routes._sessions.helpers._resolve_skill_meta_text_via_runner", skill
    )
    bare = _message("fix the header")
    assert "stable_id" not in bare["data"]
    slash = {"type": "slash_command", "data": {"kind": "skill", "name": "x", "arguments": "y"}}
    for event in (bare, slash):
        assert (await box.send(event)).json()["held"] is True
    (hold,) = box.holds()
    given = [line["stable_id"] for line in hold["lines"]]
    assert [line["event"]["data"]["stable_id"] for line in hold["lines"]] == given
    assert len(set(given)) == 2 and all(re.fullmatch(r"[0-9a-f]{32}", x) for x in given)
    assert (await box.press("accept")).status_code < 300
    await _until(lambda: not box.holds())  # neither was refused, so none is given back
    assert held_messages.delivered(given) == given
    assert box.sent[0] == "fix the header"
    skill.assert_awaited_once()


async def test_02_the_sender_hangs_up_after_the_save(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    saving = asyncio.Event()
    loop = asyncio.get_running_loop()
    real = held_messages.save

    def slow(*args: Any, **kwargs: Any) -> Any:
        loop.call_soon_threadsafe(saving.set)
        time.sleep(0.1)
        return real(*args, **kwargs)

    monkeypatch.setattr(held_messages, "save", slow)
    request = asyncio.create_task(box.send(_message("keep me", 1)))
    await saving.wait()
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    await _until(box.cards_open)
    assert box.lines() == ["keep me"]
    assert "Denied by policy" not in _text_events(box)
    items = get_conversation_store().list_items(box.sid).data
    assert "Denied" not in repr(items)


@pytest.mark.parametrize("answer", ["held", "duplicate"])
@pytest.mark.parametrize("status", [None, "running", "failed"])
async def test_15_the_sender_hears_the_present_status(
    box: Box, answer: str, status: str | None
) -> None:
    """The page went to Working when it sent; only the chat's real status brings it back, and
    ``idle`` would be a lie while a turn runs."""
    if answer == "duplicate":
        held_messages._delivered[_sid(1)] = time.time()
    if status is not None:
        _session_status_cache[box.sid] = status
    try:
        assert (await box.send(_message("one", 1))).json()[answer] is True
        assert box.statuses() == [status or "idle"]
    finally:
        _session_status_cache.pop(box.sid, None)


# --------------------------------------------------------------------------- 3, 6, 13: boots


async def test_03_a_restart_keeps_the_lines_and_asks_again(box: Box) -> None:
    await box.send(_message("one", 1))
    await box.send(_message("two", 2))
    await _until(box.cards_open)
    before = box.holds()
    await box.down()
    assert box.cards_open() == []
    box.events.clear()
    await box.boot()
    await _until(box.cards_open)
    assert box.holds() == before
    assert [e["type"] for e in box.events][:1] == ["response.elicitation_request"]
    assert (await box.press("accept")).status_code < 300
    await _until(lambda: box.sent == ["one", "two"])
    await _until(lambda: not box.holds())


async def test_06_a_crash_after_sending_at_never_posts_again(box: Box) -> None:
    stuck = asyncio.Event()

    async def hang(_: str) -> None:
        stuck.set()
        await asyncio.Event().wait()

    box.on_forward = hang
    await box.send(_message("one", 1))
    await box.send(_message("two", 2))
    await box.press("accept")
    await stuck.wait()
    await box.down()  # the process ends in the middle of the first post
    box.on_forward = None
    assert box.holds()[0]["state"] == "releasing"
    await box.boot()
    (hold,) = box.holds()
    assert hold["state"] == "returned" and hold["note"] == held_messages.NOTE_UNSURE
    assert [x["unsure"] for x in hold["lines"]] == [True, False]
    await asyncio.sleep(0.2)
    assert box.sent == ["one"] and box.cards_open() == []


def _lose_the_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """The chat takes a released line, and the server never hears that it did."""
    real = held_messages.merge_watch._call

    async def cut(app: Any, method: str, path: str, *args: Any, **kwargs: Any) -> httpx.Response:
        answer = await real(app, method, path, *args, **kwargs)
        if path.endswith("/events"):
            raise httpx.ReadTimeout("no answer")
        return answer

    monkeypatch.setattr(held_messages.merge_watch, "_call", cut)


async def test_06_a_post_with_no_answer_is_unsure_too(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lose_the_answer(monkeypatch)
    await box.send(_message("one", 1))
    await box.press("accept")
    (hold,) = await _until(lambda: [h for h in box.holds() if h["state"] == "returned"])
    assert hold["lines"][0]["unsure"] is True
    assert box.sent == ["one"]


async def test_06_a_hanging_post_ends_at_the_limit_in_process_too(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AE_SELF_URL", raising=False)
    # Long enough for the post to reach the server on a loaded machine.
    monkeypatch.setattr(held_messages, "POST_TIMEOUT_S", 3.0)
    box.on_forward = lambda _: asyncio.Event().wait()
    await box.send(_message("one", 1))
    await box.press("accept")
    hold = await box.returned()
    assert hold["note"] == held_messages.NOTE_UNSURE
    assert hold["lines"][0]["unsure"] is True and box.sent == ["one"]


async def test_06_releasing_with_nothing_sent_goes_on_at_boot(box: Box) -> None:
    await box.send(_message("one", 1))
    await box.down()
    data = json.loads(box.path.read_text())
    next(iter(data["held"].values()))["state"] = "releasing"
    box.path.write_text(json.dumps(data))
    await box.boot()
    await _until(lambda: box.sent == ["one"])


async def test_13_switched_off_at_boot_gives_everything_back(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    await box.send(_message("one", 1))
    await box.down()
    monkeypatch.setenv(held_messages.ENABLED_ENV, "0")
    await box.boot()
    (hold,) = box.holds()
    assert (hold["state"], hold["note"]) == ("returned", held_messages.NOTE_OFF)
    assert ae_input_hold._before is not None  # only the archived-chat return stays
    # The routes stay on: the words can still be collected.
    listed = await box.client.get(f"/v1/ae/held?session_id={box.sid}", headers=APP)
    assert listed.json()["held"][0]["lines"][0]["event"] == _message("one", 1)


@pytest.mark.parametrize(
    ("value", "on"), [(None, True), ("", True), ("1", True), ("0", False), (" 0 ", False)]
)
def test_on_unless_the_variable_is_0(value: str | None, on: bool) -> None:
    assert held_messages.enabled({} if value is None else {held_messages.ENABLED_ENV: value}) is on


async def test_the_list_names_the_lines_that_went_in(box: Box) -> None:
    """Gone from the list can also mean taken back; a page must be able to tell."""

    async def look() -> dict[str, Any]:
        ask = {"session_id": box.sid, "sent": [_message("", 1)["data"]["stable_id"], "0" * 32]}
        return (await box.client.get("/v1/ae/held", params=ask, headers=APP)).json()

    await box.send(_message("one", 1))
    before = await look()
    assert [line["stable_id"] for line in before["held"][0]["lines"]] == [
        _message("", 1)["data"]["stable_id"]
    ]
    assert before["delivered"] == []
    await box.press("accept")
    await _until(lambda: box.sent == ["one"] and not box.holds())
    after = await look()
    assert after == {"held": [], "delivered": [_message("", 1)["data"]["stable_id"]]}


async def test_a_line_without_an_id_gets_one_and_goes_in_under_it(box: Box) -> None:
    plain = _message("no id", 1)
    del plain["data"]["stable_id"]
    await box.send(plain)
    (line,) = box.holds()[0]["lines"]
    assert len(line["stable_id"]) == 32
    assert line["event"]["data"]["stable_id"] == line["stable_id"]


async def test_switched_off_an_ordinary_message_changes_nothing(
    box: Box, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    await box.down()
    monkeypatch.setenv(held_messages.ENABLED_ENV, "0")
    await box.boot()
    get_conversation_store().set_labels(box.sid, {labels.STATUS: "working"})
    reads: list[int] = []
    real = cards.CardsState._read
    monkeypatch.setattr(cards.CardsState, "_read", lambda self: (reads.append(1), real(self))[1])
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="ae_omni_policies.held_messages"):
        answer = await box.send(_message("plain", 1))
    assert set(answer.json()) == {"queued", "pending_id"}
    assert reads == [] and box.holds() == []
    assert [r for r in caplog.records if r.name == "ae_omni_policies.held_messages"] == []


# --------------------------------------------------------------------------- 4, 5, 7, 10, 11


async def test_04_two_devices_press_and_each_line_goes_once(box: Box) -> None:
    await box.send(_message("one", 1))
    await box.send(_message("two", 2))
    await asyncio.gather(box.press("accept"), box.press("accept"))
    await _until(lambda: not box.holds())
    await asyncio.sleep(0.1)
    assert box.sent == ["one", "two"]
    conv = get_conversation_store().get_conversation(box.sid)
    assert conv is not None
    assert conv.labels[labels.STATUS] == "working" and conv.labels[labels.OVERFLOW] == "1"
    assert box.cards_open() == []


async def test_05_order_is_kept_with_a_line_that_joins_meanwhile(box: Box) -> None:
    async def join(text: str) -> None:
        if text == "one":
            assert (await box.send(_message("four", 4))).json()["held"] is True

    box.on_forward = join
    for n, text in enumerate(("one", "two", "three"), start=1):
        await box.send(_message(text, n))
    await box.press("accept")
    await _until(lambda: not box.holds())
    assert box.sent == ["one", "two", "three", "four"]


async def test_07_the_same_stable_id_again(box: Box) -> None:
    first = (await box.send(_message("one", 1))).json()
    again = (await box.send(_message("one", 1))).json()
    assert again == first and box.lines() == ["one"]
    await box.press("accept")
    await _until(lambda: not box.holds())
    late = await box.send(_message("one", 1))
    assert late.json() == {"queued": True, "duplicate": True}
    assert box.sent == ["one"]


async def test_07_a_given_back_stable_id_is_a_new_message(box: Box) -> None:
    first = (await box.send(_message("one", 1))).json()
    await box.press("decline")
    await _until(lambda: [h for h in box.holds() if h["state"] == "returned"])
    again = (await box.send(_message("one", 1))).json()
    assert again["held"] is True and again["hold_id"] != first["hold_id"]
    assert sorted(h["state"] for h in box.holds()) == ["held", "returned"]
    assert box.sent == []


async def test_10_a_card_answer_joins_and_releases_in_order(box: Box) -> None:
    card = cards.file_card(
        cards.shared_state(), session_id=box.sid, kind="decide", text="Red or blue?"
    )
    await box.send(_message("one", 1))
    answer = await box.send(_message(f"Blue [card {card['id']}]", 2))
    assert answer.json()["held"] is True
    await _until(lambda: not box.holds())
    assert box.sent == ["one", f"Blue [card {card['id']}]"]
    await _until(lambda: not box.cards_open())


async def test_11_the_chat_opens_another_way(box: Box) -> None:
    await box.send(_message("one", 1))
    await _until(box.cards_open)
    get_conversation_store().set_labels(box.sid, {labels.STATUS: "working"})
    await _until(lambda: not box.holds())
    assert box.sent == ["one"] and box.cards_open() == []
    closed = [e for e in box.events if e["type"] == "response.elicitation_resolved"]
    assert closed and held_messages.CARD_PREFIX in closed[0]["elicitation_id"]


async def test_a_cancelled_card_comes_back(box: Box) -> None:
    await box.send(_message("one", 1))
    await box.press("cancel")
    await _until(lambda: not box.cards_open())
    await box.press("accept")
    await _until(lambda: box.sent == ["one"])


# --------------------------------------------------------------------------- 8, 12: refusals


async def test_08_a_token_passes_one_line_of_one_chat_once(box: Box) -> None:
    line = _message("one", 1)

    class Ask:
        def __init__(self, *names: str) -> None:
            self.deciding_policies = list(names)
            self.reason = "because"

    class Req:
        cookies: dict[str, str] = {}

        def __init__(self, token: str) -> None:
            self.headers = {held_messages.PASS_HEADER: token}

    from omnigent.server.schemas import SessionEventInput

    made = held_messages.HeldMessages(
        cards.shared_state,
        card=AsyncMock(),
        settle=lambda *_: False,
        chat=lambda _: "open",
        post=AsyncMock(),
    )
    body = SessionEventInput(**line)
    made._passes["good"] = (box.sid, line)

    async def ask(token: str, sid: str, what: Any, *names: str) -> Any:
        return await made.on_ask(Req(token), sid, what, Ask(*names))  # type: ignore[arg-type]

    other = SessionEventInput(**_message("two", 2))
    assert await ask("made-up", box.sid, body, "ae_slot_cap") is None
    assert await ask("good", "conv_other", body, "ae_slot_cap") is None
    assert await ask("good", box.sid, other, "ae_slot_cap") is None
    assert await ask("good", box.sid, body, "ae_slot_cap") is ae_input_hold.PASS
    assert await ask("good", box.sid, body, "ae_slot_cap") is None  # used
    made._passes["good"] = (box.sid, line)
    both = await ask("good", box.sid, body, "ae_slot_cap", "other")
    assert both == {"verdict": "deny", "reason": "because"}


@pytest.mark.parametrize("word", ["ask this", "deny this"])
async def test_08_another_policy_at_release_gives_the_line_back(box: Box, word: str) -> None:
    await box.send(_message("one", 1))
    await box.send(_message(word, 2))  # joins unevaluated, so order is kept
    await box.send(_message("three", 3))
    await box.press("accept")
    (hold,) = await _until(lambda: [h for h in box.holds() if h["state"] == "returned"])
    assert box.sent == ["one"]
    assert box.lines() == [word, "three"] and "other policy" in hold["note"]
    assert [x["unsure"] for x in hold["lines"]] == [False, False]


async def test_12_a_native_chat_without_a_runner_stops_the_release(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    await box.send(_message("one", 1))
    await box.send(_message("two", 2))
    for target in (
        "omnigent.server.routes.sessions._get_runner_client",
        "omnigent.server.routes._sessions.orchestration._get_runner_client",
    ):
        monkeypatch.setattr(target, AsyncMock(return_value=None))
    await box.press("accept")
    (hold,) = await _until(lambda: [h for h in box.holds() if h["state"] == "returned"])
    assert box.sent == []
    stored = repr(get_conversation_store().list_items(box.sid).data)
    # The chat kept the first line, or refused it; it is never both stored and given back.
    assert box.lines() == (["two"] if "'one'" in stored else ["one", "two"]), hold["note"]


def test_12_what_the_route_said() -> None:
    plain, btw = _message("hi"), _message("/btw hi")
    say = held_messages.outcome
    assert say(200, '{"queued": true, "pending_id": "p"}', plain, True)[0] == "arrived"
    assert say(200, '{"queued": true, "item_id": "i"}', plain, True)[0] == "stored"
    assert say(200, '{"queued": true, "item_id": "i"}', plain, False)[0] == "arrived"
    assert say(200, '{"queued": true, "item_id": "i"}', btw, True)[0] == "arrived"
    slash = {"type": "slash_command", "data": {}}
    assert say(200, '{"queued": true, "item_id": "i"}', slash, True)[0] == "arrived"
    assert say(200, '{"queued": false, "denied": true, "reason": "no"}', plain, True) == (
        "refused",
        "no",
    )
    assert say(409, '{"error": {"code": "conflict", "message": "closed"}}', plain, True) == (
        "refused",
        "closed",
    )
    assert say(503, '{"error": {"code": "runner_unavailable"}}', plain, False)[0] == "refused"
    for status, body in ((500, "{}"), (502, ""), (503, ""), (200, "<html>")):
        assert say(status, body, plain, True)[0] == "unclear"


# --------------------------------------------------------------------------- 9: the disk


def _full_disk(monkeypatch: pytest.MonkeyPatch, allow: int = 0) -> None:
    """Every write of the state file past the next *allow* fails."""
    real = held_messages.cards.preset_runs.os.replace
    left = [allow]

    def replace(src: Any, dst: Any) -> None:
        if str(dst).endswith("ae-cards.json"):
            left[0] -= 1
            if left[0] < 0:
                raise OSError(28, "No space left on device")
        real(src, dst)

    monkeypatch.setattr(held_messages.cards.preset_runs.os, "replace", replace)


async def test_09_no_space_at_the_first_save_is_the_ordinary_gate(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    _full_disk(monkeypatch)
    request = asyncio.create_task(box.send(_message("one", 1)))
    asked = await _until(
        lambda: [e for e in box.events if e["type"] == "response.elicitation_request"]
    )
    card = asked[0]["elicitation_id"]
    assert not card.startswith(held_messages.CARD_PREFIX)
    assert held_messages.for_session(box.sid, "local") == []
    await box.client.post(
        f"/v1/sessions/{box.sid}/elicitations/{card}/resolve", json={"action": "accept"}
    )
    assert (await request).json()["queued"] is True
    assert box.sent == ["one"]


async def test_09_no_space_while_joining_is_a_409(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    await box.send(_message("one", 1))
    with monkeypatch.context() as patch:
        _full_disk(patch)
        refused = await box.send(_message("two", 2))
    assert refused.status_code == 409
    assert held_messages.NOT_SAVED in refused.text
    assert [len(h["lines"]) for h in held_messages.for_session(box.sid, "local")] == [1]


@pytest.mark.parametrize("writes", [0, 1], ids=["releasing", "sending_at"])
async def test_09_no_space_after_the_press_never_asks_again(
    box: Box, monkeypatch: pytest.MonkeyPatch, writes: int
) -> None:
    await box.send(_message("one", 1))
    await _until(box.cards_open)
    with monkeypatch.context() as patch:
        _full_disk(patch, writes)
        box.events.clear()
        await box.press("accept")
        await asyncio.sleep(0.5)
        assert box.sent == [] and box.cards_open() == []
        assert "response.elicitation_request" not in [e["type"] for e in box.events]
        (hold,) = held_messages.for_session(box.sid, "local")
        assert (hold["state"], hold["note"]) == ("returned", held_messages.NOTE_DISK)
        assert hold["lines"][0]["unsure"] is False
        # Not on disk as returned yet, so a restart could still send it: no device gets it now.
        assert (await box.held_route(hold["id"], "take")).status_code == 503
    taken = await box.held_route(hold["id"], "take")  # with space again
    assert taken.status_code == 200 and taken.json()["taken_before"] is False


async def test_the_caps_refuse_a_join_and_leave_a_first_line_to_the_gate(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(held_messages, "MAX_LINES", 1)
    await box.send(_message("one", 1))
    refused = await box.send(_message("two", 2))
    assert refused.status_code == 409 and box.lines() == ["one"]
    state = cards.shared_state()
    big = _message("x" * held_messages.MAX_BYTES, 3)
    kept = held_messages.save(state, "conv_big", None, big, create=True)
    assert kept is not None and kept["verdict"] == "hold_refused"
    assert held_messages.for_session("conv_big", None) == []


async def test_a_join_refused_at_the_ask_is_a_409_and_no_second_card(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both messages pass ``before`` while no hold exists; only one fits."""
    monkeypatch.setattr(held_messages, "MAX_LINES", 1)
    both, real = asyncio.Barrier(2), ae_input_hold._on_ask
    assert real is not None

    async def together(*args: Any) -> Any:
        await both.wait()
        return await real(*args)

    monkeypatch.setattr(ae_input_hold, "_on_ask", together)
    sends = [asyncio.create_task(box.send(_message(f"line {n}", n))) for n in (1, 2)]
    done, waiting = await asyncio.wait(sends, timeout=5)
    for task in waiting:
        task.cancel()
    assert not waiting, "one message waits at the ordinary gate"
    assert sorted(task.result().status_code for task in done) == [202, 409]
    await _until(box.cards_open)
    asked = [e for e in box.events if e["type"] == "response.elicitation_request"]
    assert len(asked) == 1 and len(box.lines()) == 1


async def test_returned_lines_do_not_fill_the_cap(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(held_messages, "MAX_LINES", 1)
    await box.send(_message("one", 1))
    await box.press("decline")
    await box.returned()
    again = await asyncio.wait_for(box.send(_message("two", 2)), 5)
    assert again.json()["held"] is True
    assert sorted(h["state"] for h in box.holds()) == ["held", "returned"]


# --------------------------------------------------------------------------- 14: who is held


@pytest.mark.parametrize(
    "headers", [{}, {**APP, "authorization": "Bearer x"}], ids=["loopback", "agent"]
)
async def test_14_other_senders_keep_the_ordinary_gate(box: Box, headers: dict[str, str]) -> None:
    request = asyncio.create_task(box.send(_message("one", 1), headers))
    asked = await _until(
        lambda: [e for e in box.events if e["type"] == "response.elicitation_request"]
    )
    assert not asked[0]["elicitation_id"].startswith(held_messages.CARD_PREFIX)
    assert box.holds() == [] and not request.done()
    await box.client.post(
        f"/v1/sessions/{box.sid}/elicitations/{asked[0]['elicitation_id']}/resolve",
        json={"action": "decline"},
    )
    assert (await request).json()["denied"] is True


async def test_14_a_terminal_line_never_reaches_the_hold(box: Box) -> None:
    request = asyncio.create_task(
        box.client.post(
            f"/v1/sessions/{box.sid}/policies/evaluate",
            json={"event": {"type": "PHASE_REQUEST", "data": {"text": "typed"}}},
            headers=APP,
        )
    )
    asked = await _until(
        lambda: [e for e in box.events if e["type"] == "response.elicitation_request"]
    )
    assert not asked[0]["elicitation_id"].startswith(held_messages.CARD_PREFIX)
    assert box.holds() == []
    await box.client.post(
        f"/v1/sessions/{box.sid}/elicitations/{asked[0]['elicitation_id']}/resolve",
        json={"action": "decline"},
    )
    await request


async def test_14_an_ask_with_another_policy_is_not_saved(box: Box) -> None:
    request = asyncio.create_task(box.send(_message("ask this", 1)))
    asked = await _until(
        lambda: [e for e in box.events if e["type"] == "response.elicitation_request"]
    )
    assert not asked[0]["elicitation_id"].startswith(held_messages.CARD_PREFIX)
    assert box.holds() == []
    request.cancel()


# --------------------------------------------------------------------------- giving back


async def test_take_and_ack_over_the_routes(box: Box) -> None:
    files = (await box.picture("a.png"),)
    await box.send(_message("one", 1, files))
    (hold,) = box.holds()
    hid, lines = hold["id"], [hold["lines"][0]["id"]]
    assert (await box.held_route(hid, "take")).status_code == 409  # still waits on the owner
    assert (await box.held_route(hid, "ack", line_ids=lines, take_id="x")).status_code == 409
    await box.press("decline")
    await box.returned()
    foreign = await box.client.post(f"/v1/ae/held/{hid}/take", json={}, headers={"x": "y"})
    assert foreign.status_code == 403  # not a page of this server
    taken = (await box.held_route(hid, "take")).json()
    assert taken["hold"]["lines"][0]["event"] == _message("one", 1, files)
    assert taken["taken_before"] is False and "takes" not in taken["hold"]
    assert (await box.held_route(hid, "take")).status_code == 409  # another device, too soon
    renewed = await box.held_route(hid, "take", take_id=taken["take_id"])
    assert renewed.json() == taken
    # Without the claim a line is not deleted, whatever its id.
    assert (await box.held_route(hid, "ack", line_ids=lines)).status_code == 409
    assert (await box.held_route(hid, "ack", line_ids=lines, take_id="old")).status_code == 409
    ack = {"line_ids": lines, "take_id": taken["take_id"]}
    assert (await box.held_route(hid, "ack", **ack)).json() == {"ok": True}
    assert box.holds() == []
    assert (await box.held_route(hid, "ack", **ack)).json() == {"ok": True}
    assert (await box.held_route(hid, "take", take_id=taken["take_id"])).status_code == 404


async def test_a_claim_that_ran_out_is_told_so(box: Box, monkeypatch: pytest.MonkeyPatch) -> None:
    """Device A reads its pictures for over a minute; B claims; A must not insert or delete."""
    await box.send(_message("one", 1))
    await box.press("decline")
    hold = await box.returned()
    first = (await box.held_route(hold["id"], "take")).json().get("take_id")
    monkeypatch.setattr(held_messages, "TAKE_LEASE_S", 0.0)
    second = (await box.held_route(hold["id"], "take")).json()
    assert second.get("taken_before") is True
    assert (await box.held_route(hold["id"], "take", take_id=first)).status_code == 409
    ids = [hold["lines"][0]["id"]]
    late = await box.held_route(hold["id"], "ack", line_ids=ids, take_id=first)
    assert late.status_code == 409 and box.lines() == ["one"]


async def test_an_unsure_line_stays_until_it_is_dismissed(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    _lose_the_answer(monkeypatch)
    files = (await box.picture("a.png"),)
    await box.send(_message("maybe", 1, files))
    await box.send(_message("surely not", 2))
    await box.press("accept")
    hold = await box.returned()
    maybe, plain = (x["id"] for x in hold["lines"])
    taken = (await box.held_route(hold["id"], "take")).json()
    assert [x["id"] for x in taken["hold"]["lines"]] == [plain]
    both = await box.held_route(
        hold["id"], "ack", line_ids=[maybe, plain], take_id=taken["take_id"]
    )
    assert both.status_code == 409  # an unsure line is never part of a claim
    await box.held_route(hold["id"], "ack", line_ids=[plain], take_id=taken["take_id"])
    await box.down()
    await box.boot()
    listed = await box.client.get(f"/v1/ae/held?session_id={box.sid}", headers=APP)
    (left,) = listed.json()["held"]
    assert [x["event"] for x in left["lines"]] == [_message("maybe", 1, files)]
    assert (await box.held_route(hold["id"], "take")).status_code == 409  # nothing to claim
    dismissed = await box.held_route(hold["id"], "ack", line_ids=[maybe])
    assert dismissed.json() == {"ok": True} and box.holds() == []


async def test_an_ack_the_disk_refused_is_a_503_and_deletes_nothing(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    await box.send(_message("one", 1))
    await box.send(_message("two", 2))
    await box.press("decline")
    hold = await box.returned()
    taken = (await box.held_route(hold["id"], "take")).json()
    ack = {"line_ids": [x["id"] for x in hold["lines"]], "take_id": taken.get("take_id")}
    with monkeypatch.context() as patch:
        _full_disk(patch)
        refused = await box.held_route(hold["id"], "ack", **ack)
        assert refused.status_code == 503, refused.text
        (kept,) = held_messages.for_session(box.sid, "local")
        assert [x["id"] for x in kept["lines"]] == ack["line_ids"]
    await box.down()
    await box.boot()
    assert box.lines() == ["one", "two"]
    assert (await box.held_route(hold["id"], "ack", **ack)).status_code == 200  # tried again
    assert box.holds() == []


@pytest.fixture()
def stale_owner_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """A permission store an earlier test's app left cached in the router."""
    from ae_omni_policies import router as router_module

    monkeypatch.setattr(router_module._owner_identity, "_permissions", object())


async def test_words_go_back_only_to_who_typed_them(
    stale_owner_store: None,  # ahead of ``client``: the app fixture has to drop it
    client: httpx.AsyncClient,
    ae_permissions: set[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Two people in one chat, and an admin who owns neither line, over the real access check."""
    from omnigent.server.auth import LEVEL_EDIT, LEVEL_READ

    from ae_omni_policies import auth
    from ae_omni_policies import router as router_module

    monkeypatch.setenv(cards.STATE_FILE_ENV, str(tmp_path / "ae-cards.json"))
    cards.reset_shared()

    async def signed_in(_request: Any, _user: str | None) -> tuple[None, None]:
        return None, None

    monkeypatch.setattr(auth, "browser_problem", signed_in)
    admin, ann, bob = "owner@example.com", "ann@example.com", "bob@example.com"
    viewer = "viewer@example.com"

    def who(user: str) -> dict[str, str]:
        return {**APP, "X-Forwarded-Email": user}

    client.headers.update(who(ann))
    sid = (await create_test_session(client, title="Shared"))["id"]
    grants = router_module._permission_store()
    assert grants is not None
    grants.ensure_user(bob)
    grants.ensure_user(viewer)
    grants.ensure_user(admin)
    grants.set_admin(admin, True)
    grants.grant(bob, sid, LEVEL_EDIT)
    grants.grant(viewer, sid, LEVEL_READ)
    state = cards.shared_state()
    for n, user in enumerate((ann, bob, ann), start=1):
        kept = held_messages.save(state, sid, user, _message(f"{user} {n}", n), create=True)
        assert kept is not None and kept["verdict"] == "held"
    hid = kept["hold_id"]
    held_messages.give_back(state, hid, "note")

    async def listed(user: str) -> list[str] | int:
        answer = await client.get(f"/v1/ae/held?session_id={sid}", headers=who(user))
        if answer.status_code != 200:
            return answer.status_code
        return [held_messages._text(x["event"]) for h in answer.json()["held"] for x in h["lines"]]

    async def post(user: str, what: str, **body: Any) -> httpx.Response:
        return await client.post(f"/v1/ae/held/{hid}/{what}", json=body, headers=who(user))

    assert await listed(ann) == [f"{ann} 1", f"{ann} 3"]
    assert await listed(bob) == [f"{bob} 2"]  # edit access is enough
    assert await listed(admin) == []
    assert await listed(viewer) == 404
    assert (await post(admin, "take")).status_code == 404
    assert (await post(viewer, "take")).status_code == 404
    anns = (await post(ann, "take")).json()
    bobs = (await post(bob, "take")).json()  # one person's claim does not block another's
    assert [len(x["hold"]["lines"]) for x in (anns, bobs)] == [2, 1]
    every = [x["id"] for x in anns["hold"]["lines"] + bobs["hold"]["lines"]]
    await post(admin, "ack", line_ids=every, take_id=anns["take_id"])
    assert await listed(ann) == [f"{ann} 1", f"{ann} 3"] and await listed(bob) == [f"{bob} 2"]
    assert (await post(bob, "ack", line_ids=every, take_id=bobs["take_id"])).status_code == 200
    assert await listed(ann) == [f"{ann} 1", f"{ann} 3"] and await listed(bob) == []
    cards.reset_shared()


def _patch_does(monkeypatch: pytest.MonkeyPatch, what: Callable[[], Any]) -> None:
    """Only the unarchive call goes wrong; the line's own post is the real one."""
    real = merge_watch._call

    async def call(app: Any, method: str, *args: Any, **kwargs: Any) -> Any:
        if method == "PATCH":
            return await what()
        return await real(app, method, *args, **kwargs)

    monkeypatch.setattr(merge_watch, "_call", call)


async def _no_way_back(monkeypatch: pytest.MonkeyPatch) -> None:
    async def refuse() -> Any:
        raise httpx.ConnectError("down")

    _patch_does(monkeypatch, refuse)


async def test_archived_in_the_middle_of_a_release(box: Box) -> None:
    async def archive(_: str) -> None:
        get_conversation_store().update_conversation(box.sid, archived=True)

    box.on_forward = archive
    for n, text in enumerate(("one", "two", "three"), start=1):
        await box.send(_message(text, n))
    await box.press("accept")
    hold = await box.returned()
    assert box.sent == ["one"] and box.lines() == ["two", "three"]
    assert hold["note"] == held_messages.NOTE_ARCHIVED
    assert [x["unsure"] for x in hold["lines"]] == [False, False]


async def test_archived_gives_back_and_deleted_drops(box: Box) -> None:
    await box.send(_message("one", 1))
    await _until(box.cards_open)
    store = get_conversation_store()
    store.update_conversation(box.sid, archived=True)
    (hold,) = await _until(lambda: [h for h in box.holds() if h["state"] == "returned"])
    assert hold["note"] == held_messages.NOTE_ARCHIVED and box.cards_open() == []
    await box.down()
    await store.delete_conversation(box.sid)
    await box.boot()
    assert box.holds() == []


# --------------------------------------------------------------------------- archived chats


def _archive(box: Box, status: str | None = "reference") -> None:
    store = get_conversation_store()
    if status is not None:
        store.set_labels(box.sid, {labels.STATUS: status})
    store.update_conversation(box.sid, archived=True)


def _back(box: Box) -> tuple[bool, str | None]:
    conv = get_conversation_store().get_conversation(box.sid)
    return conv.archived, labels.status_of(conv.labels)


async def test_typing_into_an_archived_chat_brings_it_back_with_the_count_full(box: Box) -> None:
    _archive(box)
    answer = await box.send(_message("hello", 1))
    assert answer.status_code == 202 and "held" not in answer.json()
    assert _back(box) == (False, "working")
    assert box.sent == ["hello"] and box.holds() == [] and box.cards_open() == []


async def test_a_picture_and_a_card_answer_bring_it_back_too(box: Box) -> None:
    card = cards.file_card(cards.shared_state(), session_id=box.sid, kind="decide", text="A or B?")
    for body in (
        _message("", 1, files=(await box.picture("a.png"),)),
        _message(f"B [card {card['id']}]", 2),
    ):
        _archive(box)
        assert (await box.send(body)).status_code == 202
        assert _back(box) == (False, "working") and box.holds() == []


@pytest.mark.parametrize(
    ("headers", "text"),
    [
        ({}, "a merge watcher note"),
        ({}, "[System: a background task ended]"),
        ({}, "Check-in: run your check-in now. Focus: x"),
        ({**APP, "authorization": "Bearer x"}, "an agent's post"),
    ],
    ids=["watcher", "system", "check-in", "agent"],
)
async def test_what_a_person_did_not_type_leaves_it_archived(
    box: Box, headers: dict[str, str], text: str
) -> None:
    _archive(box)
    await box.send(_message(text, 1), headers)
    assert _back(box) == (True, "reference")


async def test_a_closed_chat_not_yet_archived_is_left_as_it_is(box: Box) -> None:
    get_conversation_store().set_labels(box.sid, {labels.STATUS: "reference"})
    await box.send(_message("hello", 1))
    assert _back(box) == (False, "reference")


async def test_a_failing_unarchive_still_lets_the_message_in(
    box: Box, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    await _no_way_back(monkeypatch)
    _archive(box)
    with caplog.at_level(logging.WARNING):
        answer = await box.send(_message("hello", 1))
    assert answer.status_code == 202 and box.sent == ["hello"]
    assert _back(box) == (True, "reference") and "failed" in caplog.text


async def test_a_slow_unarchive_waits_only_the_limit(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def hang() -> Any:
        await asyncio.sleep(30)

    _patch_does(monkeypatch, hang)
    monkeypatch.setattr(archived_return, "LIMIT_S", 0.1)
    _archive(box)
    started = time.monotonic()
    answer = await box.send(_message("hello", 1))
    assert answer.status_code == 202 and box.sent == ["hello"]
    assert time.monotonic() - started < 5


async def test_a_chat_of_someone_else_stays_archived(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(merge_watch.OwnerIdentity, "owner", lambda self, sid: "someone-else")
    _archive(box)
    await box.send(_message("hello", 1))
    assert _back(box) == (True, "reference") and box.sent == ["hello"]


async def test_switched_off_an_archived_chat_still_comes_back(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    await box.down()
    monkeypatch.setenv(held_messages.ENABLED_ENV, "0")
    await box.boot()
    _archive(box)
    assert (await box.send(_message("hello", 1))).status_code == 202
    assert _back(box) == (False, "working") and box.sent == ["hello"]


def _fake_row(**fields: Any) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(
        **{"archived": True, "parent_conversation_id": None, "kind": "default", **fields}
    )


class _Calls:
    """A stand-in for the loopback that records each PATCH."""

    def __init__(self) -> None:
        self.bodies: list[Any] = []

    async def __call__(
        self, app: Any, method: str, path: str, headers: Any, body: Any = None, **_: Any
    ) -> Any:
        await asyncio.sleep(0.05)
        self.bodies.append(body)
        return httpx.Response(200, json={})


def _returner(
    monkeypatch: pytest.MonkeyPatch, row: Any
) -> tuple[archived_return.Returner, _Calls]:
    calls = _Calls()
    monkeypatch.setattr(merge_watch, "_call", calls)
    monkeypatch.setattr(archived_return.Returner, "_row", staticmethod(lambda sid: row))
    identity = merge_watch.OwnerIdentity()
    monkeypatch.setattr(identity, "owner", lambda sid: "local")
    return archived_return.Returner(None, identity), calls  # type: ignore[arg-type]


async def test_a_sub_agent_row_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    back, calls = _returner(monkeypatch, _fake_row(parent_conversation_id="lead"))
    assert await back.revive("c", "local") is False and calls.bodies == []


async def test_the_master_chat_comes_back_with_no_status(monkeypatch: pytest.MonkeyPatch) -> None:
    from ae_omni_policies import master_chat

    back, calls = _returner(monkeypatch, _fake_row())
    monkeypatch.setattr(master_chat, "is_master", lambda sid: True)
    assert await back.revive("c", "local") is True
    assert calls.bodies == [{"archived": False}]


async def test_two_messages_at_once_unarchive_once(monkeypatch: pytest.MonkeyPatch) -> None:
    back, calls = _returner(monkeypatch, _fake_row())
    assert await asyncio.gather(back.revive("c", "local"), back.revive("c", "local")) == [True] * 2
    assert len(calls.bodies) == 1 and calls.bodies[0]["labels"][labels.STATUS] == "working"


async def test_a_line_saved_before_the_archive_is_given_back_and_the_chat_stays_archived(
    box: Box,
) -> None:
    await box.send(_message("one", 1))
    await _until(box.cards_open)
    _archive(box, status=None)
    hold = await box.returned()
    assert hold["note"] == held_messages.NOTE_ARCHIVED and box.sent == []
    assert _back(box)[0] is True


async def test_a_card_answer_into_an_archived_chat_brings_it_back(box: Box) -> None:
    card = cards.file_card(cards.shared_state(), session_id=box.sid, kind="decide", text="A or B?")
    _archive(box)
    answer = await box.client.post(
        f"/v1/ae/cards/{card['id']}/answer", json={"answer": "A", "deliver": "client"}, headers=APP
    )
    assert answer.status_code == 200, answer.text
    assert _back(box) == (False, "working")


async def test_a_new_line_does_not_bring_back_a_chat_with_a_line_waiting(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The hold's poll must not see the archived chat before "two" is in: on a busy machine it did,
    # "one" went back first and "two" was sent (2026-12-22).
    may_read = threading.Event()
    may_read.set()
    read_chat = held_messages._read_chat

    def gated(session_id: str) -> str:
        may_read.wait(10)
        return read_chat(session_id)

    monkeypatch.setattr(held_messages, "_read_chat", gated)
    await box.down()
    await box.boot()
    await box.send(_message("one", 1))
    await _until(box.cards_open)
    may_read.clear()
    try:
        _archive(box, status=None)
        await box.send(_message("two", 2))
    finally:
        may_read.set()
    hold = await box.returned()
    assert hold["note"] == held_messages.NOTE_ARCHIVED and box.sent == []
    assert _back(box)[0] is True


async def test_the_limit_covers_the_first_read_too(monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(sid: str) -> Any:
        time.sleep(0.6)
        return _fake_row()

    back, _ = _returner(monkeypatch, _fake_row())
    monkeypatch.setattr(archived_return.Returner, "_row", staticmethod(slow))
    monkeypatch.setattr(archived_return, "LIMIT_S", 0.1)
    started = time.monotonic()
    await back.before(None, "c")  # type: ignore[arg-type]
    assert time.monotonic() - started < 0.4


async def test_an_editors_line_does_not_stand_in_for_the_owners(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    back, calls = _returner(monkeypatch, _fake_row())

    def owner(sid: str) -> str:
        time.sleep(0.1)
        return "local"

    monkeypatch.setattr(back._identity, "owner", owner)
    editor, owners = await asyncio.gather(back.revive("c", "editor"), back.revive("c", "local"))
    assert (editor, owners) == (False, True) and len(calls.bodies) == 1


@pytest.mark.parametrize(
    ("what", "body"),
    [
        ("explain", {}),
        ("restore", {}),
        ("dismiss", {"reason": "not_needed"}),
    ],
)
async def test_acts_that_put_no_line_in_the_chat_leave_it_archived(
    box: Box, what: str, body: dict[str, Any]
) -> None:
    card = cards.file_card(cards.shared_state(), session_id=box.sid, kind="decide", text="A or B?")
    _archive(box)
    answer = await box.client.post(f"/v1/ae/cards/{card['id']}/{what}", json=body, headers=APP)
    assert answer.status_code == 409, answer.text
    assert _back(box)[0] is True


async def test_a_queued_dismiss_brings_the_chat_back(box: Box) -> None:
    card = cards.file_card(cards.shared_state(), session_id=box.sid, kind="decide", text="A or B?")
    _archive(box)
    answer = await box.client.post(
        f"/v1/ae/cards/{card['id']}/dismiss",
        json={"reason": "not_needed", "deliver": "queue"},
        headers=APP,
    )
    assert answer.status_code == 200, answer.text
    assert _back(box) == (False, "working")


# ------------------------------------------------------------------ the swap card (step 6)


def _busy_id() -> str:
    (busy,) = [
        row
        for row in get_conversation_store().list_conversations(limit=50).data
        if row.title == "Busy"
    ]
    return busy.id


async def _held_card(box: Box) -> str:
    assert (await box.send(_message("start me", 1))).json()["held"] is True
    (hold,) = await _until(box.holds)
    await _until(box.cards_open)
    return hold["id"]


@pytest.fixture()
def fresh_presses() -> Any:
    from ae_omni_policies import start_card

    start_card.reset()
    yield
    start_card.reset()


async def test_start_card_lists_the_chats_at_work(box: Box, fresh_presses: None) -> None:
    await _held_card(box)
    answer = await box.client.get(f"/v1/ae/start-card?session_id={box.sid}", headers=APP)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    # The limit is the one GET /v1/ae/capacity reads (slot_limit.resolve), not the test policy's.
    capacity = (await box.client.get("/v1/ae/capacity", headers=APP)).json()
    assert body["on"] is True and body["limit"] == capacity["limit"] and body["used"] == 1
    assert capacity["moon"] is True
    assert [(c["id"], c["title"]) for c in body["chats"]] == [(_busy_id(), "Busy")]
    assert body["chats"][0]["why"] == "moved a moment ago"  # created by the fixture just now


async def test_park_it_parks_one_and_starts_once_under_two_presses(
    box: Box, fresh_presses: None
) -> None:
    hold_id = await _held_card(box)
    busy = _busy_id()
    first, second = await asyncio.gather(
        box.held_route(hold_id, "start", answer="park", park_id=busy),
        box.held_route(hold_id, "start", answer="start"),
    )
    codes = sorted([first.status_code, second.status_code])
    assert codes == [200, 409], (first.text, second.text)
    await _until(lambda: box.sent == ["start me"])
    if first.status_code == 200:
        assert labels.status_of(get_conversation_store().get_conversation(busy).labels) == "parked"
    again = await box.held_route(hold_id, "start", answer="park", park_id=busy)
    assert again.status_code in (404, 409)
    await asyncio.sleep(0.2)
    assert box.sent == ["start me"]


async def test_park_it_with_no_start_left_parks_nothing(box: Box, fresh_presses: None) -> None:
    hold_id = await _held_card(box)
    assert (await box.held_route(hold_id, "start", answer="start")).status_code == 200
    busy = _busy_id()
    late = await box.held_route(hold_id, "start", answer="park", park_id=busy)
    assert late.status_code in (404, 409)
    assert labels.status_of(get_conversation_store().get_conversation(busy).labels) == "working"


async def test_not_now_gives_the_words_back(box: Box, fresh_presses: None) -> None:
    hold_id = await _held_card(box)
    assert (await box.held_route(hold_id, "start", answer="not_now")).status_code == 200
    hold = await box.returned()
    assert hold["id"] == hold_id and hold["note"] == held_messages.NOTE_DECLINED
    assert box.sent == []


async def test_the_switch_off_keeps_the_approval_card(
    box: Box, fresh_presses: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import start_card

    hold_id = await _held_card(box)
    monkeypatch.setenv(start_card.ENABLED_ENV, "0")
    answer = await box.client.get(f"/v1/ae/start-card?session_id={box.sid}", headers=APP)
    assert answer.json() == {"on": False}
    refused = await box.held_route(hold_id, "start", answer="start")
    assert refused.status_code == 409
    assert box.cards_open()


def _status(session_id: str) -> str | None:
    return labels.status_of(get_conversation_store().get_conversation(session_id).labels)


async def test_park_it_refuses_a_chat_that_holds_no_slot(box: Box, fresh_presses: None) -> None:
    hold_id = await _held_card(box)
    review = (
        await create_test_session(box.client, title="Done", labels={labels.STATUS: "review"})
    )["id"]
    refused = await box.held_route(hold_id, "start", answer="park", park_id=review)
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert error["message"] == "That chat is no longer at work; the card has been refreshed."
    assert "same" not in error
    assert _status(review) == "review"
    assert box.cards_open() and box.sent == []
    assert held_messages.get(cards.shared_state(), hold_id).get("park_id") is None


async def test_a_park_stands_when_the_card_was_settled_meanwhile(
    box: Box, fresh_presses: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import start_card

    hold_id = await _held_card(box)
    busy = _busy_id()
    monkeypatch.setattr(held_messages, "settle_card", lambda *_: False)
    pressed = await box.held_route(hold_id, "start", answer="park", park_id=busy)
    assert pressed.status_code == 200, pressed.text
    assert pressed.json()["parked"] == busy and pressed.json()["note"]
    assert start_card.pressed_as(hold_id) == f"park:{busy}"
    assert _status(busy) == "parked"
    second = await box.held_route(hold_id, "start", answer="start")
    assert second.status_code == 409 and "same" not in second.json()["error"]


async def test_a_press_after_a_restart_reuses_the_recorded_park(
    box: Box, fresh_presses: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import start_card

    hold_id = await _held_card(box)
    busy = _busy_id()
    real = held_messages.settle_card
    monkeypatch.setattr(held_messages, "settle_card", lambda *_: False)
    assert (await box.held_route(hold_id, "start", answer="park", park_id=busy)).status_code == 200
    assert held_messages.get(cards.shared_state(), hold_id)["park_id"] == busy
    # A restart forgets the presses this process saw; the record on the hold stays.
    start_card.reset()
    monkeypatch.setattr(held_messages, "settle_card", real)
    other = (
        await create_test_session(
            box.client,
            title="Other",
            labels={labels.STATUS: "working", labels.STARTED: "1700000001"},
        )
    )["id"]
    again = await box.held_route(hold_id, "start", answer="park", park_id=other)
    assert again.status_code == 200, again.text
    assert again.json()["parked"] == busy and again.json()["note"]
    assert _status(other) == "working"
    await _until(lambda: box.sent == ["start me"])


async def test_a_repeat_of_the_same_press_says_so(box: Box, fresh_presses: None) -> None:
    hold_id = await _held_card(box)
    assert (await box.held_route(hold_id, "start", answer="start")).status_code == 200
    repeat = await box.held_route(hold_id, "start", answer="start")
    assert repeat.status_code == 409 and repeat.json()["error"]["same"] is True
    other = await box.held_route(hold_id, "start", answer="not_now")
    assert other.status_code == 409 and "same" not in other.json()["error"]


async def test_a_recorded_park_whose_chat_left_work_is_dropped(
    box: Box, fresh_presses: None
) -> None:
    hold_id = await _held_card(box)
    done = (await create_test_session(box.client, title="Done", labels={labels.STATUS: "review"}))[
        "id"
    ]
    # A park that failed in transport left its record; the chat has since left work another way.
    assert held_messages.note_park(cards.shared_state(), hold_id, done) is None
    busy = _busy_id()
    pressed = await box.held_route(hold_id, "start", answer="park", park_id=busy)
    assert pressed.status_code == 200, pressed.text
    assert pressed.json()["parked"] == busy and "note" not in pressed.json()
    assert _status(busy) == "parked" and _status(done) == "review"
    await _until(lambda: box.sent == ["start me"])


async def test_a_press_after_a_restart_is_same_only_for_the_answer_given(
    box: Box, fresh_presses: None
) -> None:
    from ae_omni_policies import start_card

    hold_id = await _held_card(box)
    busy = _busy_id()
    assert held_messages.note_park(cards.shared_state(), hold_id, busy) is None
    assert (await box.held_route(hold_id, "start", answer="not_now")).status_code == 200
    await box.returned()
    assert held_messages.answered_as(cards.shared_state(), hold_id)["key"] == "not_now"
    start_card.reset()
    park = await box.held_route(hold_id, "start", answer="park", park_id=busy)
    assert park.status_code == 409 and "same" not in park.json()["error"]
    assert _status(busy) == "working"
    repeat = await box.held_route(hold_id, "start", answer="not_now")
    assert repeat.status_code == 409 and repeat.json()["error"]["same"] is True


async def test_a_repeat_press_after_delivery_and_a_restart_is_same(
    box: Box, fresh_presses: None
) -> None:
    """PR 964 fix round 1 (F7): delivering the message drops the hold, so the answer is
    recorded before the card is settled, beside the hold, and still tells a repeat press."""
    from ae_omni_policies import start_card

    hold_id = await _held_card(box)
    assert (await box.held_route(hold_id, "start", answer="start")).status_code == 200
    await _until(lambda: box.sent == ["start me"])
    await _until(lambda: held_messages.get(cards.shared_state(), hold_id) is None)
    start_card.reset()
    repeat = await box.held_route(hold_id, "start", answer="start")
    assert repeat.status_code == 409 and repeat.json()["error"]["same"] is True
    other = await box.held_route(hold_id, "start", answer="not_now")
    assert other.status_code == 409 and "same" not in other.json()["error"]
    assert box.sent == ["start me"]
