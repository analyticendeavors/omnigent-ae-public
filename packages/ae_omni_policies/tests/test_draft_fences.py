"""The fences around a Draft reply chat on upstream's fork, mcp and events routes (2026-12-11)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ae_omni_policies import auth, draft_fences

DRAFTER = "conv_draft"


class World:
    def __init__(self) -> None:
        self.reached: list[tuple[str, Any]] = []
        self.owner = True


@pytest.fixture()
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    held = World()

    def drafter_session(session_id: str) -> tuple[bool, str | None]:
        if session_id == "conv_broken":
            raise RuntimeError("store down")
        return session_id == DRAFTER, "ag_drafter" if session_id == DRAFTER else "ag_other"

    async def user(_request: Any) -> str:
        return "owner@example.com"

    monkeypatch.setattr(draft_fences, "drafter_session", drafter_session)
    monkeypatch.setattr(draft_fences, "owner_grant", lambda _u, _s: held.owner)
    monkeypatch.setattr(auth, "require_ae_user", user)
    return held


def app_for(world: World, base_path: str = "") -> Starlette:
    async def fork(request: Request) -> JSONResponse:
        body = await request.body()
        world.reached.append(("fork", json.loads(body or b"{}")))
        return JSONResponse({"id": "conv_copy", "title": "Fork"}, status_code=201)

    async def mcp(request: Request) -> JSONResponse:
        world.reached.append(("mcp", await request.body()))
        return JSONResponse({"jsonrpc": "2.0"})

    async def events(request: Request) -> JSONResponse:
        world.reached.append(("events", json.loads(await request.body())))
        return JSONResponse({"ok": True})

    app = Starlette(
        routes=[
            Route(base_path + "/v1/sessions/{sid}/fork", fork, methods=["POST"]),
            Route(base_path + "/v1/sessions/{sid}/mcp", mcp, methods=["POST"]),
            Route(base_path + "/v1/sessions/{sid}/events", events, methods=["POST"]),
        ]
    )
    app.state.base_path = base_path
    draft_fences.install(app)
    return app


def client(world: World, base_path: str = "") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app_for(world, base_path))
    return httpx.AsyncClient(transport=transport, base_url="http://test")


@pytest.mark.parametrize(
    "body", [{}, {"agent_id": None}, {"agent_id": "ag_drafter"}, {"agent_id": "ag_orchestrator"}]
)
async def test_a_fork_of_a_drafter_chat_is_refused_and_upstream_never_runs(
    world: World, body: dict[str, Any]
) -> None:
    async with client(world) as c:
        r = await c.post(f"/v1/sessions/{DRAFTER}/fork", json=body)
    assert r.status_code == 403 and "cannot be forked" in r.json()["error"]["message"]
    assert world.reached == []


async def test_client_tools_on_a_drafter_message_are_refused(world: World) -> None:
    message = {"type": "message", "content": "hi", "tools": [{"name": "run", "parameters": {}}]}
    async with client(world) as c:
        r = await c.post(f"/v1/sessions/{DRAFTER}/events", json=message)
        assert r.status_code == 403 and "no client tools" in r.json()["error"]["message"]
        batch = [{"type": "message", "content": "a"}, message]
        listed = await c.post(f"/v1/sessions/{DRAFTER}/events", json=batch)
        assert listed.status_code == 403
        plain = {"type": "message", "content": "hi", "tools": []}
        ok = await c.post(f"/v1/sessions/{DRAFTER}/events", json=plain)
    assert ok.status_code == 200 and world.reached == [("events", plain)]


async def test_only_the_chats_own_owner_drives_its_tools(world: World) -> None:
    async with client(world) as c:
        ok = await c.post(f"/v1/sessions/{DRAFTER}/mcp", content=b'{"jsonrpc":"2.0"}')
        world.owner = False
        refused = await c.post(f"/v1/sessions/{DRAFTER}/mcp", content=b'{"jsonrpc":"2.0"}')
    assert ok.status_code == 200 and refused.status_code == 403
    assert world.reached == [("mcp", b'{"jsonrpc":"2.0"}')]


async def test_other_chats_and_other_routes_pass_untouched(world: World) -> None:
    world.owner = False
    async with client(world) as c:
        fork = await c.post("/v1/sessions/conv_other/fork", json={"agent_id": "ag_x"})
        tools = await c.post("/v1/sessions/conv_other/events", json={"tools": [{"name": "x"}]})
        mcp = await c.post("/v1/sessions/conv_other/mcp", content=b"{}")
    assert [fork.status_code, tools.status_code, mcp.status_code] == [201, 200, 200]


async def test_a_chat_that_cannot_be_read_is_refused_and_base_path_is_honoured(
    world: World,
) -> None:
    async with client(world, "/omni") as c:
        broken = await c.post("/omni/v1/sessions/conv_broken/events", json={})
        tools = await c.post(f"/omni/v1/sessions/{DRAFTER}/events", json={"tools": [{"n": 1}]})
    assert broken.status_code == 503 and tools.status_code == 403
    assert world.reached == []


async def test_an_oversized_body_is_refused(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(draft_fences, "BODY_MAX", 10)
    async with client(world) as c:
        r = await c.post(f"/v1/sessions/{DRAFTER}/events", json={"content": "x" * 50})
    assert r.status_code == 413 and world.reached == []


class _Agent:
    def __init__(self, agent_id: str) -> None:
        self.id = agent_id


class _Conv:
    def __init__(self, agent_id: str, labels: dict[str, str] | None = None) -> None:
        self.agent_id = agent_id
        self.labels = labels or {}


def test_a_confined_chat_is_found_by_its_agents_id_with_the_label_as_a_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reviewer and the drafter alike: the registered agent's id first (a chat can rewrite
    its labels, not its agent), the action label only as a fallback."""
    agents = {"community-drafter": _Agent("ag_drafter"), "issues-reviewer": _Agent("ag_review")}
    convs = {
        "conv_r": _Conv("ag_review"),
        "conv_d": _Conv("ag_drafter"),
        "conv_label": _Conv("ag_other", {"ae.attention_action": "issues-review"}),
        "conv_plain": _Conv("ag_other", {"ae.attention_action": "fix"}),
    }

    class Agents:
        def get_by_name(self, name: str) -> _Agent | None:
            return agents.get(name)

    class Convs:
        def get_conversation(self, session_id: str) -> _Conv | None:
            return convs.get(session_id)

    monkeypatch.setattr(draft_fences, "get_agent_store", Agents)
    monkeypatch.setattr(draft_fences, "get_conversation_store", Convs)
    assert draft_fences.drafter_session("conv_r") == (True, "ag_review")
    assert draft_fences.drafter_session("conv_d") == (True, "ag_drafter")
    assert draft_fences.drafter_session("conv_label") == (True, "ag_other")
    assert draft_fences.drafter_session("conv_plain") == (False, "ag_other")
    assert draft_fences.drafter_session("conv_none") == (False, None)
