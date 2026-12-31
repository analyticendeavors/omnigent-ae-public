"""The master chat's run: the queue card, the cards, one result (2026-11-30, patch 0478)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from omnigent.runtime import get_conversation_store, pending_elicitations, session_stream
from omnigent.server import ae_family_prompts
from tests.server.helpers import create_test_session

from ae_omni_policies import labels, master_chat, owner_confirm, queue_card, walk_run


def _id(i: int) -> str:
    return f"{i:032x}"


class World:
    """A fake server and owner: what the run calls, and what the owner picks."""

    def __init__(self, questions: int = 2, finished: int = 0, per_call: int | None = None) -> None:
        self.questions = [
            {"id": _id(i), "title": f"Q{i}", "waited": "1h"} for i in range(questions)
        ]
        self.finished = [{"id": _id(100 + i), "title": f"F{i}"} for i in range(finished)]
        self.per_call = per_call
        self.picks: list[str | None] = []
        self.live = True
        self.live_after: int | None = None  # live goes false after this many prepares
        self.prepares: list[str] = []
        self.deliver: dict[str, tuple[int, Any]] = {}
        self.t = 0.0
        self.shown: list[str] = []
        self.popup_error: Exception | None = None
        self.finished_calls: list[dict[str, Any]] = []
        self.prepare_reply: tuple[int, Any] | None = None

    async def call(self, method: str, path: str, **kw: Any) -> tuple[int, Any]:
        if path == "/v1/ae/queue":
            return 200, {
                "questions": self.questions,
                "finished": self.finished,
                "there": [],
                "counts": {"questions": len(self.questions), "finished": len(self.finished)},
                "cards_per_call": self.per_call,
            }
        if path.startswith("/v1/ae/queue/live"):
            gone = self.live_after is not None and len(self.prepares) >= self.live_after
            return 200, {"live": self.live and not gone, "interrupts": 0}
        if path == "/v1/ae/relay/prepare":
            sid = kw["json_body"]["session_id"]
            self.prepares.append(sid)
            if self.prepare_reply is not None:
                return self.prepare_reply
            return 200, {
                "relayable": True,
                "title": f"T{sid[-2:]}",
                "message": "msg",
                "options": ["Yes", "Skip", "Stop"],
                "ticket": f"tk{sid[-2:]}",
                "schema": {"type": "object"},
            }
        if path.endswith("/deliver"):
            ticket = path.split("/")[-2]
            return self.deliver.get(ticket, (200, {"answered": True, "picked": "Yes"}))
        raise AssertionError(path)

    async def choose(self, message: str, options: list[str], schema: Any) -> str | None:
        if self.popup_error:
            raise self.popup_error
        self.shown.append(message)
        return self.picks.pop(0)

    async def close_finished(self, args: dict[str, Any], **kw: Any) -> dict[str, Any]:
        self.finished_calls.append(kw)
        return {
            "closed": [{"title": "F0", "url": "u"}],
            "left": [],
            "changed": [],
            "failed": [],
            "not_shown": 0,
            "shown": [f["id"] for f in self.finished],
            "cards": 1,
        }

    def env(self) -> walk_run.Env:
        async def master() -> bool:
            return True

        return walk_run.Env(
            call=self.call,
            choose=self.choose,
            close_finished=self.close_finished,
            is_master=master,
            url=lambda path: f"https://x.test{path}",
            safe_title=lambda t: t,
            message=lambda s, d: f"{s} {d}",
            clock=lambda: self.t,
        )


@pytest.fixture(autouse=True)
def _clean() -> None:
    walk_run.reset()
    owner_confirm.reset()
    pending_elicitations.reset_for_tests()


async def _run(world: World, args: dict[str, Any] | None = None) -> dict[str, Any]:
    return await walk_run.go_through(world.env(), args or {})


async def test_a_full_run_answers_every_question_and_reports_each() -> None:
    world = World(questions=2)
    world.picks = [queue_card.START_QUESTIONS, "Yes", "Yes"]
    out = await _run(world)
    assert out["outcome"] == "done" and out["cards"] == 3  # the queue card counts
    assert [s["status"] for s in out["sessions"]] == ["answered", "answered"]
    assert all(s["url"].startswith("https://x.test/c/") for s in out["sessions"])


async def test_status_comes_from_the_deliver_reply_alone() -> None:
    world = World(questions=3)
    world.deliver = {
        f"tk{_id(0)[-2:]}": (200, {"answered": False, "stale": "the question changed"}),
        f"tk{_id(1)[-2:]}": (500, {"error": "boom"}),
    }
    world.picks = [queue_card.START_QUESTIONS, "Yes", "Yes", "Yes"]
    out = await _run(world)
    assert [s["status"] for s in out["sessions"]] == ["changed", "picked_not_sent", "answered"]
    assert out["picked_not_sent"] == ["T01"]
    assert "sent" not in out["sessions"][0]["status"].replace("picked_not_sent", "")


async def test_skip_and_stop_and_not_now() -> None:
    world = World(questions=3)
    world.picks = [queue_card.START_QUESTIONS, "Skip", "Stop"]
    out = await _run(world)
    assert out["outcome"] == "ended" and out["ended"] == walk_run.ENDED_WORDS["you_stopped"]
    assert [s["status"] for s in out["sessions"]] == ["skipped", "not_reached", "not_reached"]
    world = World(questions=1)
    world.picks = [queue_card.NOT_NOW]
    assert (await _run(world))["outcome"] == "not_now"
    assert world.prepares == []


async def test_a_stopped_turn_with_its_pop_up_alive_shows_no_next_card() -> None:
    """The lead's state: the turn is cancelled, this call and its pop-up are not."""
    world = World(questions=3)
    world.live_after = 1  # live until the first prepare, then the turn reads idle
    world.picks = [queue_card.START_QUESTIONS, "Yes"]
    out = await _run(world)
    assert world.prepares == [_id(0)], "the pick already showing may deliver; no next prepare"
    assert out["outcome"] == "ended" and out["ended"] == walk_run.ENDED_WORDS["stopped"]
    assert [s["status"] for s in out["sessions"]] == ["answered", "not_reached", "not_reached"]
    assert len(world.shown) == 2  # the queue card and the one question


async def test_no_live_master_turn_means_no_run_at_all() -> None:
    world = World(questions=1)
    world.live = False
    out = await _run(world)
    assert "error" in out and world.shown == []


async def test_the_card_limit_ends_the_run() -> None:
    world = World(questions=walk_run.RUN_CARDS + 3)
    world.picks = [queue_card.START_QUESTIONS] + ["Yes"] * walk_run.RUN_CARDS  # queue card is one
    out = await _run(world)
    assert (
        out["cards"] == walk_run.RUN_CARDS and out["ended"] == walk_run.ENDED_WORDS["card_limit"]
    )
    assert [s["status"] for s in out["sessions"]].count("not_reached") == 4


async def test_the_time_limit_stops_the_next_card() -> None:
    world = World(questions=2)

    async def pick(message: str, options: list[str], schema: Any) -> str | None:
        world.t += walk_run.RUN_SECONDS + 1
        return world.picks.pop(0)

    world.choose = pick  # type: ignore[method-assign]
    world.picks = [queue_card.START_QUESTIONS, "Yes"]
    out = await _run(world)
    assert out["ended"] == walk_run.ENDED_WORDS["time_limit"]


async def test_a_pick_after_the_ticket_life_is_asked_again_not_delivered() -> None:
    world = World(questions=1)
    world.picks = [queue_card.START_QUESTIONS, "Yes", "Yes"]
    real = world.choose

    async def slow(message: str, options: list[str], schema: Any) -> str | None:
        if len(world.prepares) == 1 and len(world.shown) >= 1:
            world.t += walk_run.TICKET_TTL_S + 1
        return await real(message, options, schema)

    world.choose = slow  # type: ignore[method-assign]
    out = await _run(world)
    assert len(world.prepares) == 2 and out["sessions"][0]["status"] == "answered"


async def test_a_dropped_ticket_prepares_once_more() -> None:
    world = World(questions=1)
    state = {"n": 0}
    real = world.call

    async def call(method: str, path: str, **kw: Any) -> tuple[int, Any]:
        if path.endswith("/deliver"):
            state["n"] += 1
            if state["n"] == 1:
                return 404, {"error": "gone"}
        return await real(method, path, **kw)

    world.call = call  # type: ignore[method-assign]
    world.picks = [queue_card.START_QUESTIONS, "Yes", "Yes"]
    out = await _run(world)
    assert len(world.prepares) == 2 and out["sessions"][0]["status"] == "answered"


async def test_an_unrelayable_question_is_named_as_answer_in_its_own_chat() -> None:
    world = World(questions=1)
    real = world.call

    async def call(method: str, path: str, **kw: Any) -> tuple[int, Any]:
        if path == "/v1/ae/relay/prepare":
            return 200, {"relayable": False, "reason": "mcp_form", "title": "Form"}
        return await real(method, path, **kw)

    world.call = call  # type: ignore[method-assign]
    world.picks = [queue_card.START_QUESTIONS]
    out = await _run(world)
    assert out["sessions"][0]["status"] == "answer_there"
    assert out["sessions"][0]["reason"] == "an MCP form"


async def test_the_open_cap_ends_the_run_in_plain_words() -> None:
    world = World(questions=1)
    real = world.call

    async def call(method: str, path: str, **kw: Any) -> tuple[int, Any]:
        if path == "/v1/ae/relay/prepare":
            return 429, {"error": "cap"}
        return await real(method, path, **kw)

    world.call = call  # type: ignore[method-assign]
    world.picks = [queue_card.START_QUESTIONS]
    out = await _run(world)
    assert out["ended"] == walk_run.ENDED_WORDS["too_many_open"]


async def test_a_client_without_pop_ups_gets_an_error_and_nothing_is_sent() -> None:
    world = World(questions=1)
    world.popup_error = RuntimeError("no elicitation")
    out = await _run(world)
    assert "error" in out and world.prepares == []


async def test_finished_first_then_questions_and_the_finished_call_is_gated() -> None:
    world = World(questions=1, finished=2)
    world.picks = [queue_card.START_FINISHED, "Yes"]
    out = await _run(world)
    assert out["finished"]["closed"] and out["cards"] == 3
    kw = world.finished_calls[0]
    assert kw["max_cards"] <= walk_run.RUN_CARDS and callable(kw["gate"])
    assert world.prepares == [_id(0)]


@pytest.mark.parametrize("args", [{"x": 1}, {"run_id": "nope", "y": 2}, {"session_id": "a" * 32}])
async def test_only_a_run_id_is_an_argument(args: dict[str, Any]) -> None:
    world = World(questions=1)
    out = await _run(world, args)
    assert "error" in out and world.shown == []


async def test_an_unknown_run_id_is_refused_and_shows_nothing() -> None:
    world = World(questions=1)
    out = await _run(world, {"run_id": "f" * 16})
    assert "error" in out and world.shown == []


async def test_only_the_master_chat_runs() -> None:
    world = World(questions=1)
    env = world.env()

    async def not_master() -> bool:
        return False

    env.is_master = not_master
    out = await walk_run.go_through(env, {})
    assert "error" in out and world.shown == []


async def test_one_card_per_call_returns_a_run_id_the_tool_made() -> None:
    world = World(questions=3, per_call=1)
    world.picks = [queue_card.START_QUESTIONS, "Yes", "Yes", "Yes"]
    first = await _run(world)
    # the first call shows the queue card alone and returns the run id
    assert first["outcome"] == "more" and len(first["run_id"]) == 16 and first["cards"] == 1
    assert world.prepares == [] and len(world.shown) == 1
    second = await _run(world, {"run_id": first["run_id"]})
    assert second["outcome"] == "more" and second["cards"] == 2 and len(world.prepares) == 1
    third = await _run(world, {"run_id": second["run_id"]})
    assert third["outcome"] == "more" and third["cards"] == 3
    last = await _run(world, {"run_id": third["run_id"]})
    assert last["outcome"] == "done" and len(last["sessions"]) == 3
    assert (await _run(world, {"run_id": first["run_id"]}))["error"]


async def test_nothing_waiting_shows_no_card() -> None:
    world = World(questions=0, finished=0)
    out = await _run(world)
    assert out["outcome"] == "nothing_waits" and world.shown == []


async def test_a_second_call_while_a_card_shows_is_refused_at_once() -> None:
    import asyncio

    world = World(questions=2)
    gate = asyncio.Event()
    real = world.choose

    async def slow(message: str, options: list[str], schema: Any) -> str | None:
        if len(world.shown) >= 1:
            await gate.wait()
        return await real(message, options, schema)

    world.choose = slow  # type: ignore[method-assign]
    world.picks = [queue_card.START_QUESTIONS, "Yes", "Yes"]
    first = asyncio.ensure_future(_run(world))
    for _ in range(20):
        await asyncio.sleep(0)
    second = await _run(world)
    assert "still showing" in second["error"] and "answered or dismissed" in second["error"]
    assert second["error"].endswith("Nothing was shown.")
    assert world.prepares == [_id(0)]  # the refused call prepared nothing
    gate.set()
    out = await first
    assert out["outcome"] == "done" and len(out["sessions"]) == 2
    assert world.prepares == [_id(0), _id(1)]


async def test_finished_closed_before_a_failed_prepare_are_still_named() -> None:
    world = World(questions=0, finished=15)
    world.picks = [queue_card.START_FINISHED]

    async def fails(args: dict[str, Any], **kw: Any) -> dict[str, Any]:
        return {
            "closed": [{"title": "F0", "url": "u0"}, {"title": "F1", "url": "u1"}],
            "left": [],
            "changed": [],
            "failed": [],
            "error": "Could not prepare the list: 500",
            "shown": [f["id"] for f in world.finished[:10]],
            "cards": 1,
        }

    world.close_finished = fails  # type: ignore[method-assign]
    out = await _run(world)
    assert [c["title"] for c in out["finished"]["closed"]] == ["F0", "F1"]
    assert out["finished"]["error"] and out["cards"] == 2
    named = [s["title"] for s in out["sessions"] if s["status"] == "not_reached"]
    assert named == [f"F{i}" for i in range(10, 15)]


async def test_the_queue_card_wait_is_bounded_by_the_run_clock() -> None:
    import asyncio

    world = World(questions=1)

    async def never(message: str, options: list[str], schema: Any) -> str | None:
        await asyncio.sleep(3600)
        return None

    world.choose = never  # type: ignore[method-assign]
    env = world.env()
    real = walk_run.RUN_SECONDS
    walk_run.RUN_SECONDS = 0.05
    try:
        out = await walk_run.go_through(env, {})
    finally:
        walk_run.RUN_SECONDS = real
    assert out["outcome"] == "ended" and out["ended"].startswith("the run reached its limit")
    assert world.prepares == []


async def test_stop_on_the_first_question_names_both_finished_sessions_not_reached() -> None:
    world = World(questions=1, finished=2)
    world.picks = [queue_card.START_QUESTIONS, "Stop"]
    out = await _run(world)
    assert out["outcome"] == "ended" and out["ended"] == walk_run.ENDED_WORDS["you_stopped"]
    got = {s["title"]: s["status"] for s in out["sessions"]}
    assert got == {"Q0": "not_reached", "F0": "not_reached", "F1": "not_reached"}
    assert "finished" not in out and world.finished_calls == []


async def test_a_card_shown_and_stopped_leaves_its_rows_not_reached() -> None:
    world = World(questions=0, finished=2)
    world.picks = [queue_card.START_FINISHED]

    async def stopped(args: dict[str, Any], **kw: Any) -> dict[str, Any]:
        ids = [f["id"] for f in world.finished]
        return {"stopped": True, "shown": ids, "unresolved": ids, "cards": 1, "not_shown": 0}

    world.close_finished = stopped  # type: ignore[method-assign]
    out = await _run(world)
    assert [s["status"] for s in out["sessions"]] == ["not_reached", "not_reached"]


async def test_an_expired_ticket_on_deliver_is_asked_again_once() -> None:
    world = World(questions=1)
    world.picks = [queue_card.START_QUESTIONS, "Yes", "Yes"]
    state = {"n": 0}
    real = world.call

    async def call(method: str, path: str, **kw: Any) -> tuple[int, Any]:
        if path.endswith("/deliver"):
            state["n"] += 1
            if state["n"] == 1:
                return 409, {"message": "That pop-up's ticket is expired. Ask again."}
        return await real(method, path, **kw)

    world.call = call  # type: ignore[method-assign]
    out = await _run(world)
    assert len(world.prepares) == 2 and out["sessions"][0]["status"] == "answered"


async def test_a_relay_answer_without_a_click_is_asked_again_once() -> None:
    world = World(questions=1)
    world.picks = [queue_card.START_QUESTIONS, "Yes", "Yes"]
    words = f"The pop-up was answered with {walk_run.NO_CLICK} (why). Nothing was sent."
    world.deliver["tk00"] = (409, {"message": words})
    out = await _run(world)
    assert len(world.prepares) == 2 and out["sessions"][0]["status"] != "answered"


async def test_the_ticket_margin_asks_again_a_little_before_ten_minutes() -> None:
    world = World(questions=1)
    world.picks = [queue_card.START_QUESTIONS, "Yes", "Yes"]
    real = world.choose

    async def slow(message: str, options: list[str], schema: Any) -> str | None:
        if len(world.prepares) == 1 and len(world.shown) >= 1:
            world.t += walk_run.TICKET_TTL_S - walk_run.TICKET_MARGIN_S + 1
        return await real(message, options, schema)

    world.choose = slow  # type: ignore[method-assign]
    out = await _run(world)
    assert len(world.prepares) == 2 and out["sessions"][0]["status"] == "answered"


@pytest.mark.parametrize(
    ("reply", "ended"),
    [
        ((0, {"error": {"message": "did not answer"}}), "prepare_failed"),
        ((503, {"message": "down"}), "prepare_failed"),
        ((409, {"message": "You have no master chat yet."}), "master_refused"),
    ],
)
async def test_a_failed_prepare_or_a_master_refusal_ends_the_run(
    reply: tuple[int, Any], ended: str
) -> None:
    world = World(questions=2)
    world.picks = [queue_card.START_QUESTIONS]
    world.prepare_reply = reply
    out = await _run(world)
    assert out["outcome"] == "ended" and out["ended"] == walk_run.ENDED_WORDS[ended]
    assert [s["status"] for s in out["sessions"]] == ["not_reached", "not_reached"]
    assert len(world.prepares) == 1


@pytest.mark.parametrize("status", [403, 404])
async def test_a_target_refusal_only_sends_that_session_to_its_own_chat(status: int) -> None:
    world = World(questions=2)
    world.picks = [queue_card.START_QUESTIONS]
    world.prepare_reply = (status, {"message": "not yours"})
    out = await _run(world)
    assert out["outcome"] == "done"
    assert [s["status"] for s in out["sessions"]] == ["answer_there", "answer_there"]


async def test_a_failed_close_names_the_card_s_sessions_not_reached() -> None:
    world = World(questions=0, finished=2)
    world.picks = [queue_card.START_FINISHED]

    async def failed(args: dict[str, Any], **kw: Any) -> dict[str, Any]:
        ids = [f["id"] for f in world.finished]
        return {
            "closed": [],
            "left": [],
            "changed": [],
            "failed": [],
            "error": "Not closed: 500",
            "shown": ids,
            "unresolved": ids,
            "cards": 1,
        }

    world.close_finished = failed  # type: ignore[method-assign]
    out = await _run(world)
    assert [s["status"] for s in out["sessions"]] == ["not_reached", "not_reached"]
    assert out["finished"]["error"].startswith("Not closed")


class RealQueue(World):
    """:class:`World` with the queue and the prepare route answered by the real server."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        super().__init__(questions=0)
        self.client = client
        self.messages: list[str] = []

    async def call(self, method: str, path: str, **kw: Any) -> tuple[int, Any]:
        if path == "/v1/ae/queue":
            response = await self.client.get(path)
            return response.status_code, response.json()
        if path == "/v1/ae/relay/prepare":
            self.prepares.append(kw["json_body"]["session_id"])
            response = await self.client.post(path, json=kw["json_body"])
            self.messages.append(response.json().get("message", ""))
            return response.status_code, response.json()
        return await super().call(method, path, **kw)


async def test_a_folded_helper_never_reaches_the_runs_questions(client: httpx.AsyncClient) -> None:
    """A lead with its own question behind a helper's, one with its own form, a helper alone."""

    async def make(title: str, lead: str | None = None, status: str = "working") -> str:
        wanted = {labels.STATUS: status} | ({labels.ORCH: lead} if lead else {})
        return (await create_test_session(client, title=title, labels=wanted))["id"]

    def ask(text: str) -> dict[str, Any]:
        question = {"question": text, "options": [{"label": "A"}, {"label": "B"}]}
        return {"message": "m", "ask_user_question": {"questions": [question]}}

    def publish(session: str, helper: str | None, params: dict[str, Any], eid: str) -> None:
        event = {"type": "response.elicitation_request", "elicitation_id": eid, "params": params}
        session_stream.publish(helper or session, event)
        if helper is not None:
            mirrored = {**event, "params": {**params, "target_session_id": helper}}
            ae_family_prompts.publish_request(get_conversation_store(), helper, mirrored)

    master = await make("Master chat", status="reference")
    master_chat.store().set(master_chat.SINGLE_USER_KEY, master)
    asks, form, quiet = [await make(name) for name in ("Asks", "Form", "Quiet")]
    helpers = [await make(f"Helper {n}", lead) for n, lead in enumerate((asks, form, quiet))]
    publish(asks, helpers[0], ask("Helper zero asks?"), "h0")
    publish(asks, None, ask("The lead asks?"), "own")
    publish(form, helpers[1], ask("Helper one asks?"), "h1")
    publish(form, None, {"mode": "form", "message": "Delete?", "requestedSchema": {}}, "f")
    publish(quiet, helpers[2], ask("Helper two asks?"), "h2")
    for session_id, count in ((asks, 2), (form, 2), (quiet, 1), *((h, 1) for h in helpers)):
        get_conversation_store().set_pending_elicitation_count(session_id, count)

    world = RealQueue(client)
    world.picks = [queue_card.START_QUESTIONS, "Stop"]
    await _run(world)
    assert world.prepares == [asks], "one question, the lead's: no helper, no helper-only family"
    assert "The lead asks?" in world.messages[0] and "Helper" not in world.messages[0]


# ── the watcher's fix list is the last step ──


def _with_fixes(world: World, out: dict[str, Any], calls: list[str]) -> walk_run.Env:
    env = world.env()

    async def fix_cards(**kw: Any) -> dict[str, Any]:
        calls.append(f"after {len(world.shown)}")
        return dict(out)

    env.fix_cards = fix_cards
    return env


async def test_the_fix_list_comes_last_and_is_in_the_result() -> None:
    world, calls = World(questions=1, finished=1), []
    world.picks = [queue_card.START_QUESTIONS, "Yes"]
    out = await walk_run.go_through(_with_fixes(world, {"cards": 1, "done": ["x"]}, calls), {})
    assert calls == ["after 2"] and world.finished_calls, "after the finished list and questions"
    assert out["fixes"] == {"done": ["x"]} and out["cards"] == 4


async def test_nothing_waiting_still_offers_the_fix_list() -> None:
    world, calls = World(questions=0), []
    out = await walk_run.go_through(_with_fixes(world, {"cards": 1, "left": ["x"]}, calls), {})
    assert calls == ["after 0"] and out["fixes"] == {"left": ["x"]} and world.shown == []


async def test_nothing_to_fix_adds_no_card_and_no_key() -> None:
    world = World(questions=0)
    out = await walk_run.go_through(_with_fixes(world, {}, []), {})
    assert "fixes" not in out and out["outcome"] == "nothing_waits"


@pytest.mark.parametrize("second", [{"cards": 1, "done": ["x"]}, {"cards": 1, "no_click": True}])
async def test_a_fix_list_answered_without_a_click_is_asked_once_more(
    second: dict[str, Any],
) -> None:
    world = World(questions=0)
    env = world.env()
    answers = [{"cards": 1, "no_click": True}, second]

    async def fix_cards(**kw: Any) -> dict[str, Any]:
        return dict(answers.pop(0))

    env.fix_cards = fix_cards
    out = await walk_run.go_through(env, {})
    assert answers == [] and out["outcome"] == "nothing_waits"
    wanted = {"waiting": walk_run.FIXES_WAIT} if "no_click" in second else {"done": ["x"]}
    assert out["fixes"] == wanted


async def test_a_run_that_ended_early_shows_no_fix_list() -> None:
    world, calls = World(questions=2), []
    world.picks = [queue_card.START_QUESTIONS, "Stop"]
    out = await walk_run.go_through(_with_fixes(world, {"cards": 1}, calls), {})
    assert calls == [] and out["outcome"] == "ended"
