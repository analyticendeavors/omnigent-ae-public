"""The stdio MCP server: in-process over the memory transport, the HTTP side on the app.

The MCP client is the real one (``mcp.shared.memory``); the server's HTTP
client is upstream's test ``client`` fixture, so every tool call lands on
the real app with the AE routes mounted, and task-store is respx. The one
process boundary the memory transport skips, stdin and stdout, is covered
by ``test_stdio_entry_point`` with a subprocess.
"""

from __future__ import annotations

import json
import os
import re
import sys
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session
from omnigent.runtime import get_conversation_store
from omnigent.spec import load as load_spec
from omnigent.spec import materialize_bundle
from tests.server.helpers import create_test_session

from ae_omni_policies import labels, notes
from ae_omni_policies import mcp as mcp_module
from ae_omni_policies.mcp import (
    TOOL_NAMES,
    TOOLS,
    WRITING_TOOLS,
    OmniClient,
    create_server,
)
from ae_omni_policies.omni import SERVER_URL_ENV, Settings
from ae_omni_policies.taskstore import ORIGIN_SURFACE, URL_IS

BASE = "https://tasks.test"
LOT_ID = "01M1PARKINGLOT000000000000"
FIXTURES = Path(__file__).parent / "fixtures"
LOT = json.loads((FIXTURES / "lot.json").read_text(encoding="utf-8"))
AGENTS = Path(__file__).resolve().parents[3] / "agents"
PARK_ARGS: dict[str, Any] = {
    "summary": "EUR currency formatting broken in the pricing table",
    "thread": "eur-currency-formatting",
    "state": "The formatting helper drops the EUR symbol.",
    "next": "Open shared/js/money.js and add the EUR branch.",
    "slot": "never opened",
    "quadrant": "feature",
    "est": "about an hour",
    "from": "pricing padding fix, claude-sdk session, 2026-09-23",
    "repo": "analyticendeavors/website_content",
    "tags": ["Content", "content"],
}
CREATED = {
    "id": "T-NEW",
    "title": "eur-currency-formatting",
    "quadrant": "q3",
    "estimate": "60plus",
}


@pytest.fixture()
def omni(client: httpx.AsyncClient) -> OmniClient:
    """The server's HTTP side, pointed at the app through upstream's client."""
    return OmniClient(Settings(server_url="http://test"), http=client)


def connect(omni: OmniClient) -> AbstractAsyncContextManager[ClientSession]:
    """The real MCP client over the memory transport, on the server over *omni*.

    A helper and not an async fixture: the transport's task group must be
    entered and left by the same task, and pytest-asyncio tears an async
    fixture down from another one.
    """
    return create_connected_server_and_client_session(create_server(omni))


def _payload(result: types.CallToolResult) -> Any:
    assert result.content and isinstance(result.content[0], types.TextContent)
    return json.loads(result.content[0].text)


def _allowlist(name: str, tmp_path: Path) -> list[str]:
    spec = load_spec(materialize_bundle(AGENTS / name, tmp_path / name))
    (server,) = [server for server in spec.mcp_servers if server.name == "ae"]
    assert server.tools is not None
    return list(server.tools)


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


async def test_lists_the_worker_tools_and_ours(omni: OmniClient) -> None:
    async with connect(omni) as session:
        listed = await session.list_tools()
        # The judge model is not set up in this app, so its two tools are hidden (2026-11-07).
        assert [tool.name for tool in listed.tools] == [
            n for n in TOOL_NAMES if n not in mcp_module.JUDGE_TOOLS
        ]
        assert TOOL_NAMES == (
            "park_fork",
            "list_tags",
            "link_issue",
            "list_parked",
            "complete_task",
            "create_task",
            "list_lists",
            "cancel_task",
            "omni_capacity",
            "your_move",
            "deploy_status",
            "omni_set_status",
            "omni_transcript",
            "create_session",
            "post_message",
            "hand_off",
            "answer_child_question",
            "schedule_checkin",
            "list_prs",
            "relay_question",
            "deploy_now",
            "deploy_hold",
            "ask_user",
            "set_session_model",
            "report_review",
            "advise_preset",
            "ask_judge",
            "preset_insights_read",
            "submit_preset_suggestions",
        )
        by_name = {tool.name: tool for tool in listed.tools}
        park = by_name["park_fork"].inputSchema
        # The worker's zod schema: seven required lines, `from` spelled as the note spells it.
        assert park["required"] == ["thread", "state", "next", "slot", "quadrant", "est", "from"]
        assert park["properties"]["slot"]["enum"] == ["never opened", "freed", "swapped-back"]
        assert park["properties"]["quadrant"]["enum"] == ["hotfix", "feature", "admin"]
        create = by_name["create_task"].inputSchema
        assert create["required"] == ["title", "quadrant", "est"]
        assert create["properties"]["quadrant"]["enum"] == [
            "hotfix",
            "feature",
            "admin",
            "neither",
        ]
        assert set(park["properties"]) == {
            "summary",
            "thread",
            "state",
            "next",
            "slot",
            "quadrant",
            "est",
            "from",
            "checklist",
            "repo",
            "tags",
            "due_date",
            "issue_url",
        }
        assert by_name["link_issue"].inputSchema["required"] == ["task_id", "issue_url"]
        assert by_name["list_parked"].inputSchema["properties"]["status"]["enum"][0] == "open"
        assert by_name["omni_set_status"].inputSchema["properties"]["status"]["enum"] == list(
            labels.STATUS_VALUES
        )


async def test_park_fork_sends_the_worker_body_and_returns_filed(omni: OmniClient) -> None:
    async with connect(omni) as session:
        with respx.mock(base_url=BASE, assert_all_called=True) as mock:
            mock.get("/api/buckets").respond(200, json=LOT["buckets"])
            created = mock.post("/api/tasks").respond(201, json=CREATED)
            stamped = mock.patch("/api/tasks/T-NEW").respond(200, json=CREATED)
            result = await session.call_tool("park_fork", PARK_ARGS)
            sent = json.loads(created.calls[0].request.content)
            restamped = json.loads(stamped.calls[0].request.content)

        note = notes.NoteFields(
            summary=PARK_ARGS["summary"],
            thread=PARK_ARGS["thread"],
            repo="analyticendeavors/website_content",
            state=PARK_ARGS["state"],
            next=PARK_ARGS["next"],
            slot=PARK_ARGS["slot"],
            quadrant=PARK_ARGS["quadrant"],
            est=PARK_ARGS["est"],
            from_=PARK_ARGS["from"],
        )
        due = notes.resurface_date(notes.DEFAULT_TZ, notes.RESURFACE_DAYS["feature"])
        assert sent == {
            "title": "eur-currency-formatting",
            "notes": notes.build_notes(note, None),
            "kind": "task",
            "status": "open",
            "urgent": 0,
            "important": 1,
            "estimate": "60plus",
            "tags": ["parked", "content"],
            "origin_surface": ORIGIN_SURFACE,
            "bucket_id": LOT_ID,
            "due_at": f"{due}T00:00:00Z",
            "due_is_all_day": 1,
        }
        url = f"{BASE}/#/all?list={LOT_ID}&q=eur-currency-formatting"
        assert restamped == {"notes": notes.build_notes(note, None, url)}

        assert result.isError is False
        body = _payload(result)
        assert body == {
            "outcome": "filed",
            "task_id": "T-NEW",
            "title": "eur-currency-formatting",
            "url": url,
            "url_is": URL_IS,
            "list": {"id": LOT_ID, "name": "Parking Lot", "surface": "parking"},
            "quadrant": "q3",
            "estimate": "60plus",
            "tags": None,
            "resurfaces": due,
            "issue_link": None,
            "warnings": [],
        }


async def test_park_fork_reports_unfiled_with_the_note(omni: OmniClient) -> None:
    async with connect(omni) as session:
        with respx.mock(base_url=BASE) as mock:
            mock.get("/api/buckets").respond(302, headers={"location": "https://login.example/"})
            mock.post("/api/tasks").respond(302, headers={"location": "https://login.example/"})
            result = await session.call_tool("park_fork", PARK_ARGS)
        body = _payload(result)
        assert result.isError is False
        assert body["outcome"] == "unfiled"
        assert "Cloudflare Access redirected" in body["reason"]
        assert body["note"].startswith("[analyticendeavors/website_content]")
        assert "THREAD: eur-currency-formatting" in body["note"]
        assert body["instruction"].startswith("Report this as UNFILED")


async def test_park_fork_rejects_a_bad_body_as_text(omni: OmniClient) -> None:
    async with connect(omni) as session:
        broken = {**PARK_ARGS, "quadrant": "q3"}
        result = await session.call_tool("park_fork", broken)
        # The SDK checks the schema before the handler runs and answers with
        # text and isError, which is still an answer and not a crash.
        assert result.isError is True
        assert "'q3' is not one of ['hotfix', 'feature', 'admin']" in result.content[0].text


async def test_every_tool_is_text_when_the_server_is_unset() -> None:
    unset = OmniClient(Settings())
    async with create_connected_server_and_client_session(create_server(unset)) as bare:
        capacity = _payload(await bare.call_tool("omni_capacity", {}))
        assert SERVER_URL_ENV in capacity["error"]
        parked = _payload(await bare.call_tool("park_fork", PARK_ARGS))
        assert parked["outcome"] == "unfiled"
        assert SERVER_URL_ENV in parked["reason"]
        # The note is built locally so the agent can still file by hand.
        assert "NEXT: Open shared/js/money.js" in parked["note"]
        assert parked["instruction"].startswith("Report this as UNFILED")


async def test_list_tags_and_link_issue(omni: OmniClient) -> None:
    async with connect(omni) as session:
        with respx.mock(base_url=BASE) as mock:
            mock.get("/api/tags").respond(
                200,
                json={
                    "tags": [{"name": "ae"}, {"name": "content"}, {"name": "power bi"}],
                    "counts": {"ae": {"tasks": 4}, "content": 9, "power bi": {"tasks": 1}},
                },
            )
            link = mock.post("/api/tasks/T-NEW/links").respond(201, json={"id": "L9"})
            tags = _payload(await session.call_tool("list_tags", {}))
            linked = _payload(
                await session.call_tool(
                    "link_issue",
                    {"task_id": "T-NEW", "issue_url": "https://github.com/a/b/issues/1"},
                )
            )
            assert json.loads(link.calls[0].request.content) == {
                "kind": "url",
                "url": "https://github.com/a/b/issues/1",
                "label": "GitHub issue",
            }
        assert tags == {
            "count": 3,
            "tags": [
                {"name": "content", "tasks": 9, "color": None, "icon": None},
                {"name": "ae", "tasks": 4, "color": None, "icon": None},
                {"name": "power bi", "tasks": 1, "color": None, "icon": None},
            ],
        }
        assert linked == {
            "outcome": "linked",
            "task_id": "T-NEW",
            "issue_url": "https://github.com/a/b/issues/1",
            "link_id": "L9",
        }


async def test_complete_task_posts_to_the_complete_route(omni: OmniClient) -> None:
    task = {"id": "T-NEW", "title": "x", "links": []}
    async with connect(omni) as session:
        with respx.mock(base_url=BASE) as mock:
            mock.get("/api/tasks/T-NEW").respond(200, json=task)
            patched = mock.patch("/api/tasks/T-NEW").respond(200, json=task)
            done = _payload(await session.call_tool("complete_task", {"task_id": "T-NEW"}))
            assert json.loads(patched.calls[0].request.content) == {"status": "done"}
            mock.get("/api/tasks/T-GONE").respond(404, json={"error": "no task T-GONE"})
            gone = _payload(await session.call_tool("complete_task", {"task_id": "T-GONE"}))
    assert done["outcome"] == "completed"
    assert done["status"] == "done"
    assert gone == {
        "outcome": "not_completed",
        "task_id": "T-GONE",
        "reason": "404 no task T-GONE",
    }


async def test_create_task_posts_to_the_create_route(omni: OmniClient) -> None:
    created = {"id": "T-REM", "title": "Check scan", "quadrant": "q4", "tags": ["ae"]}
    async with connect(omni) as session:
        with respx.mock(base_url=BASE) as mock:
            mock.get("/api/buckets").respond(
                200, json={"buckets": [{"id": "B1", "name": "AE Work", "kind": "list"}]}
            )
            post = mock.post("/api/tasks").respond(201, json=created)
            made = _payload(
                await session.call_tool(
                    "create_task",
                    {
                        "title": "Check scan",
                        "due_date": "2026-11-09",
                        "due_time": "10:00",
                        "tags": ["AE"],
                        "list": "AE Work",
                        "quadrant": "neither",
                        "est": "minutes",
                    },
                )
            )
            body = json.loads(post.calls[0].request.content)
            # A refused input never reaches the store; the agent gets the worker's shape back.
            refused = _payload(
                await session.call_tool(
                    "create_task",
                    {"title": "x", "due_time": "10:00", "quadrant": "admin", "est": "15"},
                )
            )
            # The SDK checks the schema first, so a missing field never reaches the handler.
            no_quadrant = await session.call_tool("create_task", {"title": "x", "est": "15"})
            no_est = await session.call_tool("create_task", {"title": "x", "quadrant": "admin"})
            bad_est = _payload(
                await session.call_tool(
                    "create_task", {"title": "x", "quadrant": "admin", "est": "soon"}
                )
            )
            bad_quadrant = await session.call_tool(
                "create_task", {"title": "x", "quadrant": "urgent", "est": "15"}
            )
            posts_after = len(post.calls)
    assert made["outcome"] == "created"
    assert made["task_id"] == "T-REM"
    assert body["reminder_at"] == body["due_at"]
    assert body["origin_surface"] == "omnigent-ae"
    assert body["tags"] == ["ae"]
    # The worker's field name `list` reaches the store as the list's id.
    assert body["bucket_id"] == "B1"
    assert refused["outcome"] == "not_created"
    assert refused["reason"].endswith("due_time needs a due_date.")
    assert (body["urgent"], body["important"]) == (0, 0)
    assert no_quadrant.isError and "quadrant" in no_quadrant.content[0].text
    assert no_est.isError and "est" in no_est.content[0].text
    assert 'est "soon" maps to no estimate' in bad_est["reason"]
    assert bad_quadrant.isError and "urgent" in bad_quadrant.content[0].text
    assert bad_est["outcome"] == "not_created"
    assert posts_after == 1
    assert post.call_count == 1


async def test_list_lists_hides_hidden_lists(omni: OmniClient) -> None:
    buckets = {
        "buckets": [
            {"id": "B1", "name": "AE Work", "kind": "list", "surface": "tasks"},
            {"id": "B2", "name": "Secret", "kind": "list", "surface": "tasks", "hidden": 1},
        ]
    }
    async with connect(omni) as session:
        with respx.mock(base_url=BASE) as mock:
            mock.get("/api/buckets").respond(200, json=buckets)
            listed = _payload(await session.call_tool("list_lists", {}))
    assert listed["count"] == 1
    assert [row["name"] for row in listed["lists"]] == ["AE Work"]


async def test_cancel_task_drops_only_what_this_server_created(omni: OmniClient) -> None:
    ours = {
        "id": "T-OURS",
        "title": "x",
        "kind": "task",
        "status": "open",
        "origin_surface": "omnigent-ae",
    }
    theirs = {**ours, "id": "T-THEIRS", "origin_surface": "todo"}
    async with connect(omni) as session:
        with respx.mock(base_url=BASE, assert_all_called=False) as mock:
            mock.get("/api/tasks/T-OURS").respond(200, json=ours)
            mock.get("/api/tasks/T-THEIRS").respond(200, json=theirs)
            patched = mock.patch("/api/tasks/T-OURS").respond(200, json=ours)
            other = mock.patch("/api/tasks/T-THEIRS").respond(200, json=theirs)
            done = _payload(await session.call_tool("cancel_task", {"task_id": "T-OURS"}))
            refused = _payload(await session.call_tool("cancel_task", {"task_id": "T-THEIRS"}))
    assert json.loads(patched.calls[0].request.content) == {"status": "dropped"}
    assert done["outcome"] == "cancelled"
    assert refused["outcome"] == "not_cancelled"
    assert other.call_count == 0


async def test_link_issue_not_linked_keeps_the_url(omni: OmniClient) -> None:
    async with connect(omni) as session:
        with respx.mock(base_url=BASE) as mock:
            mock.post("/api/tasks/T-GONE/links").respond(404, json={"error": "no task T-GONE"})
            body = _payload(
                await session.call_tool(
                    "link_issue", {"task_id": "T-GONE", "issue_url": "https://x/1", "label": "PR"}
                )
            )
        assert body["outcome"] == "not_linked"
        assert body["issue_url"] == "https://x/1"
        assert "404" in body["reason"]
        assert body["instruction"].startswith("The task and the issue both exist")


async def test_list_parked_and_its_error(omni: OmniClient) -> None:
    async with connect(omni) as session:
        with respx.mock(base_url=BASE) as mock:
            mock.get("/api/buckets").respond(200, json=LOT["buckets"])
            mock.get("/api/tasks", params={"status": "open"}).respond(200, json=LOT["tasks"])
            body = _payload(await session.call_tool("list_parked", {"limit": 1}))
        assert body["list"] == {"id": LOT_ID, "name": "Parking Lot"}
        assert body["count"] == 2
        assert len(body["tasks"]) == 1
        assert body["tasks"][0]["resurfaces"] == "2026-09-28"
        with respx.mock(base_url=BASE) as mock:
            mock.get("/api/buckets").respond(500, json={"error": "boom"})
            failed = _payload(await session.call_tool("list_parked", {}))
        assert failed["error"].startswith("Could not read the lists: 502")


async def test_omni_capacity_and_transcript(omni: OmniClient, client: httpx.AsyncClient) -> None:
    async with connect(omni) as session:
        working = (
            await create_test_session(
                client, title="Fix pricing padding", labels={labels.STATUS: "working"}
            )
        )["id"]
        await _post_item(client, working, "user", "Fix the padding on the pricing table.")
        await _post_item(client, working, "assistant", "Done: padding is 12px now.")
        await _post_item(client, working, "user", "Ship it.")
        crashed = (
            await create_test_session(client, title="Crashed", labels={labels.STATUS: "working"})
        )["id"]
        get_conversation_store().set_session_live_status(crashed, "failed")

        summary = _payload(await session.call_tool("omni_capacity", {}))
        assert summary["slots_used"] == 1
        assert summary["slots_free"] == summary["limit"] - 1
        assert [row["id"] for row in summary["holders"]] == [working]
        assert set(summary["holders"][0]) <= {"id", "title", "elapsed", "url"}
        assert summary["holders"][0]["url"] == f"http://test/c/{summary['holders'][0]['id']}"
        assert summary["helpers_working"] == 0
        assert [row["id"] for row in summary["blocked"]] == [crashed]
        assert summary["blocked"][0]["failed"] is True
        assert summary["counts"] == {
            "review": 0,
            "parked": 0,
            "reference": 0,
            "unlabelled_running": 0,
        }
        assert "started" not in summary["holders"][0] and "today" not in summary
        capacity = _payload(await session.call_tool("omni_capacity", {"detail": "full"}))
        assert capacity["slots_used"] == 1, "a failed session holds no slot"
        assert [row["id"] for row in capacity["working"]] == [working]
        assert [row["id"] for row in capacity["blocked"]] == [crashed]
        assert capacity["blocked"][0]["failed"] is True
        assert capacity["timezone"] == notes.DEFAULT_TZ
        assert len(capacity["today"]) == 10

        transcript = _payload(
            await session.call_tool("omni_transcript", {"session_id": working, "last_n": 2})
        )
        assert transcript["session_id"] == working
        assert transcript["count"] == 2
        assert [(row["role"], row["text"]) for row in transcript["items"]] == [
            ("assistant", "Done: padding is 12px now."),
            ("user", "Ship it."),
        ]
        missing = _payload(
            await session.call_tool("omni_transcript", {"session_id": "conv_" + "f" * 32})
        )
        assert missing["error"].startswith("Could not read session")


async def test_omni_set_status_writes_the_label(
    omni: OmniClient, client: httpx.AsyncClient
) -> None:
    async with connect(omni) as session:
        session_id = (await create_test_session(client, title="Renewal note"))["id"]
        body = _payload(
            await session.call_tool(
                "omni_set_status", {"session_id": session_id, "status": "review"}
            )
        )
        assert body == {
            "session_id": session_id,
            "status": "review",
            "labels": {labels.STATUS: "review"},
        }
        conv = get_conversation_store().get_conversation(session_id)
        assert conv is not None and conv.labels[labels.STATUS] == "review"

        bad = await session.call_tool(
            "omni_set_status", {"session_id": session_id, "status": "done"}
        )
        assert "done" in bad.content[0].text
        conv = get_conversation_store().get_conversation(session_id)
        assert conv is not None and conv.labels[labels.STATUS] == "review"


async def test_a_failing_handler_answers_with_text(
    omni: OmniClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with connect(omni) as session:

        async def _explode(client: OmniClient, args: dict[str, Any]) -> Any:
            raise RuntimeError("wire cut")

        monkeypatch.setitem(mcp_module.HANDLERS, "omni_capacity", _explode)
        result = await session.call_tool("omni_capacity", {})
        assert result.isError is False
        assert _payload(result) == {"error": "omni_capacity failed: RuntimeError: wire cut"}


# 2026-10-22: an httpx error's text can carry the request URL and its query,
# so the agent gets the class name only.
SECRET_URL = "http://box.test/v1/thing?sig=s3cret-sig"


def _refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"refused {SECRET_URL}", request=request)


async def test_a_transport_failure_never_shows_the_error_text() -> None:
    status, body = await _stub(_refuse).call("GET", "/v1/thing")
    assert status == 0
    assert body == {"error": {"message": "http://box.test did not answer: ConnectError"}}


async def test_a_checkin_transport_failure_never_shows_the_error_text() -> None:
    answer = await mcp_module.schedule_checkin(_stub(_refuse), {"stop": True})
    assert answer == {"error": "Could not reach the scheduled tasks: ConnectError"}


async def test_a_handler_httpx_failure_never_shows_the_error_text(
    omni: OmniClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with connect(omni) as session:

        async def _explode(client: OmniClient, args: dict[str, Any]) -> Any:
            raise httpx.ReadTimeout(f"timed out on {SECRET_URL}")

        monkeypatch.setitem(mcp_module.HANDLERS, "omni_capacity", _explode)
        result = await session.call_tool("omni_capacity", {})
        assert _payload(result) == {"error": "omni_capacity failed: ReadTimeout"}


ORCHESTRATOR_TOOLS = [
    "omni_capacity",
    "your_move",
    "deploy_status",
    "omni_transcript",
    "omni_set_status",
    "list_parked",
    "create_session",
    "post_message",
    "schedule_checkin",
    "list_prs",
    "set_session_model",
    "relay_question",
    "deploy_now",
    "deploy_hold",
    "ask_user",
]


def test_the_orchestrator_writes_only_what_it_needs(tmp_path: Path) -> None:
    """Sessions, messages, its check-in, a status, a model change; never the lot or a merge."""
    allowlist = _allowlist("orchestrator", tmp_path)
    assert allowlist == ORCHESTRATOR_TOOLS
    assert set(allowlist) <= set(TOOL_NAMES)
    assert set(allowlist) & WRITING_TOOLS == {
        "create_session",
        "post_message",
        "relay_question",
        "deploy_now",
        "deploy_hold",
        "schedule_checkin",
        "omni_set_status",
        "set_session_model",
    }
    assert "answer_child_question" not in allowlist
    assert "park_fork" not in allowlist and "link_issue" not in allowlist


def test_every_new_writer_is_on_writing_tools() -> None:
    assert {
        "hand_off",
        "create_session",
        "post_message",
        "answer_child_question",
        "schedule_checkin",
        "report_review",
        "submit_preset_suggestions",
    } <= WRITING_TOOLS
    assert "preset_insights_read" not in WRITING_TOOLS
    assert not {"list_prs", "ask_user"} & WRITING_TOOLS
    assert set(TOOL_NAMES) >= WRITING_TOOLS


def test_the_preset_reviewer_lists_exactly_its_two_tools_and_one_writer(tmp_path: Path) -> None:
    allowlist = _allowlist("preset-reviewer", tmp_path)
    assert allowlist == ["preset_insights_read", "submit_preset_suggestions"]
    assert set(allowlist) <= set(TOOL_NAMES)
    assert set(allowlist) & WRITING_TOOLS == {"submit_preset_suggestions"}


async def test_preset_tools_post_as_the_calling_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_rev")
    seen: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)))
        if request.url.path.endswith("preset-suggestions"):
            return httpx.Response(422, json={"error": {"message": "suggestions[0]: bad"}})
        return httpx.Response(200, json={"due": False, "why": "soon"})

    args = {"summary": "s", "suggestions": []}
    async with create_connected_server_and_client_session(create_server(_stub(handler))) as s:
        read = _payload(await s.call_tool("preset_insights_read", {}))
        failed = _payload(await s.call_tool("submit_preset_suggestions", args))
        monkeypatch.delenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID")
        monkeypatch.delenv("OMNIGENT_TERMINAL_LAUNCH_SESSION_ID", raising=False)
        missing = _payload(await s.call_tool("preset_insights_read", {}))
    assert read == {"due": False, "why": "soon"}
    assert "suggestions[0]: bad" in failed["error"]
    assert "own id" in missing["error"]
    assert seen == [
        ("/v1/ae/sessions/conv_rev/preset-insights", {}),
        ("/v1/ae/sessions/conv_rev/preset-suggestions", args),
    ]


@pytest.mark.parametrize(
    ("agent", "allowed"),
    [
        ("steward", ["list_parked", "omni_capacity"]),
        ("shutdown", ["omni_capacity", "omni_transcript"]),
    ],
)
def test_scheduled_agents_cannot_reach_a_writing_tool(
    agent: str, allowed: list[str], tmp_path: Path
) -> None:
    """The server offers every tool; the YAML's allowlist is what the agent sees.

    The filtering itself is upstream's (``server/mcp_pool.py`` and
    ``runner/mcp_manager.py`` honour ``MCPServerConfig.tools``), so what this
    package can prove is that each shipped allowlist names only tools this
    server has and none that writes, and that filtering the server's list by
    it leaves ``park_fork`` out.
    """
    allowlist = _allowlist(agent, tmp_path)
    assert allowlist == allowed
    assert set(allowlist) <= set(TOOL_NAMES)
    assert not set(allowlist) & WRITING_TOOLS
    exposed = [tool.name for tool in TOOLS if tool.name in allowlist]
    assert "park_fork" not in exposed
    assert "omni_set_status" not in exposed
    assert exposed == allowed


async def test_stdio_entry_point(tmp_path: Path) -> None:
    """``python -m ae_omni_policies.mcp`` speaks MCP over stdio, even with nothing configured."""
    # No server anywhere: the variable dropped and HOME (the login files) emptied.
    env = {k: v for k, v in os.environ.items() if k != SERVER_URL_ENV}
    env |= {"HOME": str(tmp_path), "OMNIGENT_DATA_DIR": str(tmp_path)}
    env.pop("OMNIGENT_CONFIG_HOME", None)
    # Import this checkout's package, not a copy installed from another clone.
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = os.pathsep.join([src, *filter(None, [env.get("PYTHONPATH")])])
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "ae_omni_policies.mcp"], env=env
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as remote:
        await remote.initialize()
        listed = await remote.list_tools()
        assert [tool.name for tool in listed.tools] == [
            n for n in TOOL_NAMES if n not in mcp_module.JUDGE_TOOLS
        ]
        body = _payload(await remote.call_tool("omni_capacity", {}))
    assert SERVER_URL_ENV in body["error"]


# ── 2026-09-25: the orchestrator's tools ──


def _stub(handler: Any) -> OmniClient:
    """An OmniClient whose server is *handler* (an ``httpx.MockTransport`` function)."""
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://box.test")
    return OmniClient(Settings(server_url="http://box.test", token="t0ken-never-shown"), http=http)


async def test_create_session_answers_the_url_slots_full_and_failures() -> None:
    seen: list[dict[str, Any]] = []
    answers = iter(
        [
            httpx.Response(200, json={"session_id": "conv_1", "path": "/c/conv_1"}),
            httpx.Response(
                409,
                json={
                    "error": {
                        "code": "slots_full",
                        "message": "Slots full: 3 of 3 taken; this one would make 4 of 3.",
                        "working": [{"id": "conv_a", "title": "A"}],
                        "limit": 3,
                    }
                },
            ),
            httpx.Response(
                409,
                json={
                    "error": {
                        "code": "family_full",
                        "message": "Nothing was started: 3 of this family's sessions are working",
                        "working": [{"id": "conv_k", "title": "K"}],
                        "limit": 3,
                    }
                },
            ),
            httpx.Response(
                502,
                json={
                    "error": {
                        "code": "session_brief_not_posted",
                        "message": "session conv_2 started but the brief was not posted",
                        "session_id": "conv_2",
                        "path": "/c/conv_2",
                    }
                },
            ),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert (request.method, request.url.path) == ("POST", "/v1/ae/sessions")
        seen.append(json.loads(request.content))
        return next(answers)

    async with connect(_stub(handler)) as session:
        args = {"title": "T", "brief": "B", "workspace": "", "ride_unparked": False}
        ok = _payload(await session.call_tool("create_session", args))
        assert ok["url"] == "http://box.test/c/conv_1"
        assert seen[0] == {"title": "T", "brief": "B", "ride_unparked": False}
        full = _payload(await session.call_tool("create_session", {"title": "T", "brief": "B"}))
        assert full["outcome"] == "slots_full"
        assert full["working"] == [{"id": "conv_a", "title": "A"}]
        assert "ask_user" in full["instruction"]
        family = _payload(await session.call_tool("create_session", {"title": "T", "brief": "B"}))
        assert (family["outcome"], family["limit"]) == ("family_full", 3)
        assert "ask_user" not in family["instruction"]
        half = _payload(await session.call_tool("create_session", {"title": "T", "brief": "B"}))
        assert half["error"].startswith("Could not start the session: 502 session conv_2")
        assert half["url"] == "http://box.test/c/conv_2"
    assert "t0ken" not in json.dumps([ok, full, family, half])


async def test_create_session_fills_the_orchestrator_from_the_calling_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"session_id": "conv_1", "path": "/c/conv_1"})

    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "abc123")
    async with connect(_stub(handler)) as session:
        await session.call_tool("create_session", {"title": "T", "brief": "B", "role": "builder"})
        await session.call_tool(
            "create_session", {"title": "T", "brief": "B", "orchestrator": "given"}
        )
    assert seen[0] == {"title": "T", "brief": "B", "role": "builder", "orchestrator": "abc123"}
    assert seen[1]["orchestrator"] == "given", "an explicit id wins"


async def test_create_session_standalone_keeps_the_opener_and_says_paste_when_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        error = {"code": "slots_full", "message": "Slots full", "working": [], "limit": 3}
        return httpx.Response(409, json={"error": error})

    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "abc123")
    async with connect(_stub(handler)) as session:
        full = _payload(
            await session.call_tool(
                "create_session",
                {"title": "T", "brief": "B", "standalone": True, "preset": "balanced"},
            )
        )
        helper = _payload(await session.call_tool("create_session", {"title": "T", "brief": "B"}))
    assert seen[0]["standalone"] is True
    assert seen[0]["orchestrator"] == "abc123", "the opener lends a session-role model"
    assert full["outcome"] == "slots_full"
    assert "paste" in full["instruction"] and "ride_unparked" not in full["instruction"]
    assert "ride_unparked" in helper["instruction"]


async def test_create_session_through_the_real_route(
    omni: OmniClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tool on the app: the idempotent answer for a key a live session carries."""
    from tests.server.helpers import create_test_session as _create

    async with connect(omni) as session:
        client = omni._client()
        live = (
            await _create(
                client,
                title="Overflow",
                labels={labels.ORCH_KEY: "claude/x", labels.STATUS: "working"},
            )
        )["id"]
        body = _payload(
            await session.call_tool(
                "create_session", {"title": "Overflow", "brief": "Go.", "key": "claude/x"}
            )
        )
    assert (body["session_id"], body["existing"]) == (live, True)
    assert body["url"] == f"http://test/c/{live}"


def _post_server(
    rows: dict[str, dict[str, Any]],
    posted: list[tuple[str, dict[str, Any]]],
    *,
    deliver: bool = True,
    checkin_for: tuple[str, ...] | None = (),
    checkin_state: str | None = None,
) -> OmniClient:
    """Sessions in *rows* answer GET; events are recorded; items echo what was posted.

    *checkin_for* are the session ids the check-in schedule hands off to (``None``: the
    schedule list fails); *checkin_state* is that schedule's ``state`` when given.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        parts = request.url.path.split("/")
        if request.url.path == "/v1/scheduled-tasks":
            if checkin_for is None:
                return httpx.Response(500, json={})
            prompt = " ".join(mcp_module.schedules.handoff_clause(sid) for sid in checkin_for)
            row = {"name": mcp_module.schedules.CHECKIN_NAME, "id": "t1", "prompt": prompt}
            if checkin_state is not None:
                row["state"] = checkin_state
            return httpx.Response(200, json={"scheduled_tasks": [row]})
        if request.method == "POST" and request.url.path.endswith("/events"):
            posted.append((parts[3], json.loads(request.content)))
            return httpx.Response(202, json={})
        if request.method == "GET" and request.url.path.endswith("/items"):
            texts = [body["data"]["content"][0]["text"] for sid, body in posted if sid == parts[3]]
            data = [
                {
                    "id": f"m{i}",
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": text}],
                }
                for i, text in enumerate(reversed(texts))
            ]
            return httpx.Response(200, json={"data": data if deliver else []})
        if request.method == "GET" and len(parts) == 4 and parts[3] in rows:
            return httpx.Response(200, json=rows[parts[3]])
        return httpx.Response(404, json={"error": {"message": f"no session {parts[-1]}"}})

    return _stub(handler)


def _owned(title: str, owner: str) -> dict[str, Any]:
    return {"title": title, "labels": {labels.ORCH: owner}}


async def _post(
    client: OmniClient,
    text: str = "Rebase?",
    session_id: str = "conv_ok",
    pick: str | None = None,
) -> tuple[Any, list[types.ElicitRequestParams]]:
    """Call post_message; *pick* answers the pop-up (``None``: a client with no pop-ups)."""
    asked: list[types.ElicitRequestParams] = []

    async def answer(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        asked.append(params)
        return types.ElicitResult(action="accept", content={"choice": pick})

    callback = answer if pick is not None else None
    async with create_connected_server_and_client_session(
        create_server(client), elicitation_callback=callback
    ) as session:
        body = _payload(
            await session.call_tool("post_message", {"session_id": session_id, "text": text})
        )
    return body, asked


def _event_text(body: dict[str, Any]) -> str:
    return str(body["data"]["content"][0]["text"])


async def test_post_message_to_the_callers_own_child_posts_without_a_pop_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_lead")
    posted: list[tuple[str, dict[str, Any]]] = []
    client = _post_server({"conv_ok": _owned("Fix it", "conv_lead")}, posted)
    answer, asked = await _post(client)
    assert answer == {
        "posted": True,
        "session_id": "conv_ok",
        "title": "Fix it",
        "status": 202,
        "delivered": True,
    }
    assert asked == []
    assert [(sid, _event_text(body)) for sid, body in posted] == [("conv_ok", "Rebase?")]
    assert posted[0][1]["type"] == "message"


async def test_post_message_to_the_callers_own_lead_posts_without_a_pop_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_me")
    posted: list[tuple[str, dict[str, Any]]] = []
    rows = {"conv_ok": {"title": "Lead", "labels": {}}, "conv_me": _owned("Me", "conv_ok")}
    answer, asked = await _post(_post_server(rows, posted))
    assert answer["posted"] is True
    assert asked == []
    assert len(posted) == 1


async def test_post_message_outside_the_family_posts_only_after_send_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_lead")
    posted: list[tuple[str, dict[str, Any]]] = []
    client = _post_server({"conv_ok": _owned("Someone's chat", "conv_other")}, posted)
    answer, asked = await _post(client, pick=mcp_module.SEND_IT)
    assert answer["posted"] is True and answer["title"] == "Someone's chat"
    (params,) = asked
    assert "Someone's chat" in params.message and "Rebase?" in params.message
    assert params.requestedSchema["properties"]["choice"]["enum"] == [
        mcp_module.SEND_IT,
        mcp_module.DO_NOT_SEND,
    ]
    assert [sid for sid, _ in posted] == ["conv_ok"]
    posted.clear()
    declined, _ = await _post(client, pick=mcp_module.DO_NOT_SEND)
    assert declined["posted"] is False
    assert posted == []


async def test_post_message_outside_the_family_without_pop_ups_sends_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_lead")
    posted: list[tuple[str, dict[str, Any]]] = []
    client = _post_server({"conv_ok": _owned("Theirs", "conv_other")}, posted)
    answer, _ = await _post(client)
    assert "pop-ups are not available" in answer["error"]
    assert posted == []


async def test_post_message_with_an_unknown_caller_counts_as_outside(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", raising=False)
    monkeypatch.delenv("OMNIGENT_TERMINAL_LAUNCH_SESSION_ID", raising=False)
    posted: list[tuple[str, dict[str, Any]]] = []
    client = _post_server({"conv_ok": _owned("Mine?", "conv_lead")}, posted)
    answer, asked = await _post(client)
    assert "pop-ups are not available" in answer["error"] and posted == []
    sent, asked = await _post(client, pick=mcp_module.SEND_IT)
    assert len(asked) == 1 and sent["posted"] is True and len(posted) == 1


async def test_post_message_checkin_handoff_line_skips_the_pop_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_sched")
    posted: list[tuple[str, dict[str, Any]]] = []
    rows = {"conv_ok": _owned("Orchestrator", "conv_other"), "conv_x": _owned("X", "conv_other")}
    client = _post_server(rows, posted, checkin_for=("conv_ok",))
    answer, asked = await _post(client, text=mcp_module.CHECKIN_TEXT)
    assert answer["posted"] is True and asked == [] and len(posted) == 1
    # The same line to a session no schedule names asks first; nothing is sent without a tap.
    other, asked = await _post(client, text=mcp_module.CHECKIN_TEXT, session_id="conv_x")
    assert "pop-ups are not available" in other["error"] and len(posted) == 1
    # A schedule list that fails is no exemption either.
    broken = _post_server(rows, posted, checkin_for=None)
    failed, _ = await _post(broken, text=mcp_module.CHECKIN_TEXT)
    assert "pop-ups are not available" in failed["error"] and len(posted) == 1
    sent, asked = await _post(broken, text=mcp_module.CHECKIN_TEXT, pick=mcp_module.SEND_IT)
    assert len(asked) == 1 and sent["posted"] is True and len(posted) == 2


async def test_post_message_outside_the_family_refuses_long_text_and_unreadable_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_lead")
    posted: list[tuple[str, dict[str, Any]]] = []
    client = _post_server({"conv_ok": _owned("Theirs", "conv_other")}, posted)
    long, asked = await _post(
        client, text="x" * (mcp_module.POST_CONFIRM_MAX_CHARS + 1), pick=mcp_module.SEND_IT
    )
    assert "characters at most" in long["error"] and asked == [] and posted == []
    gone, asked = await _post(client, session_id="conv_gone", pick=mcp_module.SEND_IT)
    assert gone["error"] == "Could not read session conv_gone; nothing was posted."
    assert asked == [] and posted == []
    empty, _ = await _post(client, text="  ")
    assert empty["error"].startswith("text is empty")


async def test_post_message_reports_whether_the_session_has_the_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_lead")
    for deliver in (True, False):
        posted: list[tuple[str, dict[str, Any]]] = []
        rows = {"conv_ok": _owned("Fix it", "conv_lead")}
        answer, _ = await _post(_post_server(rows, posted, deliver=deliver))
        assert answer["posted"] is True
        assert answer["delivered"] is deliver
        assert len(posted) == 1


LEAD = "conv_lead"
CHILD = "conv_child"
ASK = {
    "type": "response.elicitation_request",
    "elicitation_id": "elicit_q",
    "params": {
        "message": "Keep it?",
        "ask_user_question": {
            "questions": [
                {
                    "question": "Keep the Fuel Cost measure?",
                    "header": "Measure",
                    "options": [{"label": "Keep it"}, {"label": "Drop it"}],
                    "multiSelect": False,
                },
                {
                    "id": "folders",
                    "question": "Which folders?",
                    "options": [{"label": "A"}, {"label": "B"}],
                    "multiSelect": True,
                },
            ]
        },
    },
}
ANSWERS = {"Keep the Fuel Cost measure?": "Keep it", "folders": ["A", "B"]}


def _family_server(
    *,
    relay: bool | None = True,
    labels_: dict[str, str] | None = None,
    pending: list[dict[str, Any]] | None = None,
    parent: str | None = None,
) -> tuple[OmniClient, list[dict[str, Any]]]:
    """A server whose child session is ``CHILD`` with *pending* prompts; posts land in the list."""
    posted: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/ae/roles":
            return httpx.Response(200, json={} if relay is None else {"child_relay": relay})
        if request.url.path == f"/v1/sessions/{CHILD}":
            return httpx.Response(
                200,
                json={
                    "id": CHILD,
                    "labels": {"ae.orch": LEAD} if labels_ is None else labels_,
                    "parent_session_id": parent,
                    "pending_elicitations": [ASK] if pending is None else pending,
                },
            )
        if request.url.path == f"/v1/sessions/{CHILD}/elicitations/elicit_q/resolve":
            posted.append(json.loads(request.content))
            return httpx.Response(202, json={"queued": False})
        return httpx.Response(404, json={"error": {"message": "no such route"}})

    return _stub(handler), posted


@pytest.fixture(autouse=True)
def _caller_is_the_lead(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    # Only the relay tests run as the lead; other tools read the same variable.
    if request.node.name.startswith("test_answer_child_question"):
        monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", LEAD)


async def _relay(client: OmniClient, **args: Any) -> Any:
    body = {
        "child_session_id": CHILD,
        "elicitation_id": "elicit_q",
        **args,
    }
    async with connect(client) as session:
        return _payload(await session.call_tool("answer_child_question", body))


async def test_answer_child_question_posts_the_web_cards_content_shape() -> None:
    client, posted = _family_server()
    answered = await _relay(client, answers=ANSWERS)
    assert answered == {"answered": True, "child_session_id": CHILD, "elicitation_id": "elicit_q"}
    # askUserQuestion.ts: a flat {question id or text: label | [labels]} map under accept.
    assert posted == [{"action": "accept", "content": ANSWERS}]


async def test_answer_child_question_cancel_declines() -> None:
    client, posted = _family_server()
    assert (await _relay(client, cancel=True))["answered"] is True
    assert posted == [{"action": "decline"}]


async def test_answer_child_question_refuses_when_relay_is_off() -> None:
    client, posted = _family_server(relay=False)
    refused = await _relay(client, answers=ANSWERS)
    assert "Lead relays answers" in refused["error"] and "action dock" in refused["error"]
    assert posted == []


async def test_answer_child_question_defaults_on_when_the_setting_is_absent() -> None:
    client, posted = _family_server(relay=None)
    assert (await _relay(client, answers=ANSWERS))["answered"] is True
    assert len(posted) == 1


@pytest.mark.parametrize(
    "child",
    [
        {"labels_": {"ae.orch": "conv_other"}},
        {"labels_": {"ae.orch": "1"}},
        {"labels_": {}},
        {"labels_": {"ae.orch": LEAD, "omnigent.fork.source_id": "conv_src"}},
        {"parent": "conv_parent"},
    ],
    ids=["other-lead", "a-lead", "unlabelled", "fork", "sub-agent"],
)
async def test_answer_child_question_refuses_a_session_the_lead_did_not_start(
    child: dict[str, Any],
) -> None:
    client, posted = _family_server(**child)
    refused = await _relay(client, answers=ANSWERS)
    assert "not a session" in refused["error"] and "action dock" in refused["error"]
    assert posted == []


async def test_answer_child_question_says_already_answered() -> None:
    client, posted = _family_server(pending=[])
    answered = await _relay(client, answers=ANSWERS)
    assert answered["error"].startswith("Already answered")
    assert posted == []


@pytest.mark.parametrize(
    "params",
    [
        {"message": "Allow Bash?", "phase": "tool_call"},
        {
            "message": "Plan",
            "exit_plan_mode": {"plan": "Do it"},
            "ask_user_question": ASK["params"]["ask_user_question"],
        },
        {"message": "Run?", "command": "ls", "phase": "codex_command_approval"},
        {
            "message": "MCP write?",
            "_meta": {"codex_approval_kind": "mcp_tool_call"},
            "ask_user_question": ASK["params"]["ask_user_question"],
        },
        {
            # A native Claude MCP-server elicitation (patch 0211): a permission-type card with
            # the server's schema as a form and no ask_user_question payload.
            "mode": "form",
            "message": "powerbi-modeling-sp asks: Delete table Sales?",
            "phase": "pre_tool_use",
            "policy_name": "claude_native_permission",
            "tool_name": "mcp:powerbi-modeling-sp",
            "requestedSchema": {
                "type": "object",
                "properties": {
                    "Confirm the operation": {
                        "type": "string",
                        "enum": ["Yes", "No"],
                        "enumNames": ["Continue the operation", "Decline the operation"],
                    }
                },
                "required": ["Confirm the operation"],
            },
        },
    ],
    ids=["tool-permission", "plan-approval", "codex-command", "mcp-write", "mcp-elicitation"],
)
async def test_answer_child_question_refuses_every_other_prompt_kind(
    params: dict[str, Any],
) -> None:
    pending = [{**ASK, "params": params}]
    client, posted = _family_server(pending=pending)
    refused = await _relay(client, answers=ANSWERS)
    assert "only a question" in refused["error"] and "action dock" in refused["error"]
    assert posted == []


@pytest.mark.parametrize(
    "answers",
    [
        None,
        {},
        {"Keep the Fuel Cost measure?": "Keep it"},
        {**ANSWERS, "extra": "x"},
        {"Keep the Fuel Cost measure?": ["Keep it"], "folders": ["A"]},
        {"Keep the Fuel Cost measure?": "Keep it", "folders": []},
    ],
    ids=["none", "empty", "missing-key", "unknown-key", "list-for-single", "empty-multi"],
)
async def test_answer_child_question_refuses_a_malformed_answer(answers: Any) -> None:
    client, posted = _family_server()
    refused = await _relay(client, **({} if answers is None else {"answers": answers}))
    assert refused["error"].startswith("Could not answer the child's question")
    assert posted == []


ORCHESTRATED = [
    {
        "id": "conv_fix",
        "title": "Overflow fix",
        "status": "working",
        "blocked": False,
        "failed": False,
        "repo": "analyticendeavors/omnigent-ae",
        "branch": "claude/overflow",
    },
    {
        "id": "conv_done",
        "title": "Docs",
        "status": "working",
        "blocked": False,
        "failed": False,
        "repo": "analyticendeavors/omnigent-ae",
        "branch": "claude/docs",
    },
]
SERVER_CARD = {
    "repo": "analyticendeavors/omnigent-ae",
    "number": 50,
    "url": "https://github.com/analyticendeavors/omnigent-ae/pull/50",
    "state": "open",
    "head_ref": "claude/ci",
    "ci": {"state": "failing", "failing": 1, "total": 3},
    "mergeable": {"state": "clean"},
    "review": {"state": "none"},
    "merge": {"allowed": False},
    "updated_at": "2026-09-25T03:00:00Z",
    "sessions": [{"id": "conv_ci", "title": "CI fix", "status": "working"}],
}


def _server(prs_body: dict[str, Any] | None) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/ae/sessions":
            return httpx.Response(200, json={"items": ORCHESTRATED, "slots_used": 2, "limit": 3})
        if request.url.path == "/v1/ae/prs" and prs_body is not None:
            return httpx.Response(200, json=prs_body)
        return httpx.Response(500, text="boom")

    return handler


async def test_list_prs_degrades_plainly_without_gh(monkeypatch: pytest.MonkeyPatch) -> None:
    from ae_omni_policies import gh

    async def _missing() -> dict[str, Any]:
        return {"available": False, "reason": gh.NOT_INSTALLED, "binary": None}

    monkeypatch.setattr(gh, "status", _missing)
    body = {"configured": True, "items": [SERVER_CARD], "errors": []}
    async with connect(_stub(_server(body))) as session:
        answer = _payload(await session.call_tool("list_prs", {}))
    assert answer["gh"] == {"available": False, "reason": gh.NOT_INSTALLED}
    assert "gh auth login" in answer["gh"]["reason"]
    (pr,) = answer["prs"]
    assert pr["url"] == SERVER_CARD["url"]
    assert pr["attention"] == "rebrief_ci"
    assert pr["sessions"][0]["id"] == "conv_ci"
    assert "merge" not in pr, "the merge gate is the owner's, not the orchestrator's"
    assert [row["id"] for row in answer["sessions"]] == ["conv_fix", "conv_done"]

    async with connect(_stub(_server(None))) as session:
        down = _payload(await session.call_tool("list_prs", {}))
    assert down["prs"] == []
    assert down["server_cards"]["configured"] is False
    assert down["server_cards"]["note"].startswith("GET /v1/ae/prs failed: 500")


async def test_list_prs_merges_gh_matches_owners_and_flags_attention(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ae_omni_policies import gh

    async def _ready() -> dict[str, Any]:
        return {"available": True, "reason": None, "binary": "/usr/bin/gh"}

    asked: list[tuple[str, str]] = []

    async def _pulls(binary: str, repo: str, *, state: str, limit: int) -> list[dict[str, Any]]:
        asked.append((repo, state))
        if repo == "analyticendeavors/other":
            raise RuntimeError("gh pr list --repo analyticendeavors/other failed: no access")
        base = {"repo": repo, "review": {"state": "none"}, "ci": {"state": "passing"}}
        if state == "merged":
            return [
                base
                | {
                    "url": "https://github.com/analyticendeavors/omnigent-ae/pull/48",
                    "state": "merged",
                    "head_ref": "claude/docs",
                    "mergeable": {"state": "merged"},
                }
            ]
        return [
            base
            | {
                "url": "https://github.com/analyticendeavors/omnigent-ae/pull/49",
                "state": "open",
                "head_ref": "claude/overflow",
                "mergeable": {"state": "conflicted"},
                "updated_at": "2026-09-25T04:00:00Z",
            },
            base
            | {
                "url": SERVER_CARD["url"]
                .upper()
                .replace("HTTPS://GITHUB.COM", "https://github.com"),
                "state": "open",
                "head_ref": "claude/ci",
                "mergeable": {"state": "clean"},
            },
        ]

    monkeypatch.setattr(gh, "status", _ready)
    monkeypatch.setattr(gh, "pull_requests", _pulls)
    body = {"configured": True, "items": [SERVER_CARD], "errors": []}
    async with connect(_stub(_server(body))) as session:
        answer = _payload(
            await session.call_tool(
                "list_prs", {"repos": ["AnalyticEndeavors/Other"], "include_merged": True}
            )
        )
    assert sorted(asked) == [
        ("analyticendeavors/omnigent-ae", "merged"),
        ("analyticendeavors/omnigent-ae", "open"),
        ("analyticendeavors/other", "merged"),
        ("analyticendeavors/other", "open"),
    ]
    by_url = {pr["url"]: pr for pr in answer["prs"]}
    assert len(by_url) == 3, "the server's card and gh's row for #50 are one entry"
    conflict = by_url["https://github.com/analyticendeavors/omnigent-ae/pull/49"]
    assert conflict["attention"] == "rebrief_conflict"
    assert [owner["id"] for owner in conflict["sessions"]] == ["conv_fix"]
    assert conflict["sessions"][0]["url"] == "http://box.test/c/conv_fix"
    merged = by_url["https://github.com/analyticendeavors/omnigent-ae/pull/48"]
    assert merged["attention"] == "close_out"
    assert [owner["id"] for owner in merged["sessions"]] == ["conv_done"]
    assert by_url[SERVER_CARD["url"]]["source"] == ["server", "gh"]
    assert answer["gh"] == {"available": True, "reason": None}
    assert any("no access" in error for error in answer["errors"])


async def test_ask_user_is_a_pop_up_with_the_recommendation_first(omni: OmniClient) -> None:
    asked: list[types.ElicitRequestParams] = []

    async def pick_second(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        asked.append(params)
        return types.ElicitResult(action="accept", content={"choice": "Park Docs"})

    async def pick_first(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        return types.ElicitResult(action="accept", content={"choice": "Wait (Recommended)"})

    async def dismiss(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        return types.ElicitResult(action="decline")

    args = {
        "question": "Slots are full. What now?",
        "options": ["Wait", "Park Docs", "Run anyway"],
    }
    server = create_server(omni)
    async with create_connected_server_and_client_session(
        server, elicitation_callback=pick_second
    ) as session:
        second = _payload(await session.call_tool("ask_user", args))
    (params,) = asked
    assert params.message == "Slots are full. What now?"
    assert params.requestedSchema["properties"]["choice"]["enum"] == [
        "Wait (Recommended)",
        "Park Docs",
        "Run anyway",
    ]
    assert second == {"answer": "Park Docs", "action": "accept", "recommended": False}
    async with create_connected_server_and_client_session(
        create_server(omni), elicitation_callback=pick_first
    ) as session:
        first = _payload(await session.call_tool("ask_user", args))
        # One option is refused by the schema before the handler runs.
        bad = await session.call_tool("ask_user", {"question": "?", "options": ["one"]})
    assert first == {"answer": "Wait", "action": "accept", "recommended": True}
    assert bad.isError is True
    assert await mcp_module.ask_user(omni, None, {"question": " ", "options": ["a", "b"]}) == {
        "error": "ask_user needs a question and two to four options"
    }
    async with create_connected_server_and_client_session(
        create_server(omni), elicitation_callback=dismiss
    ) as session:
        declined = _payload(await session.call_tool("ask_user", args))
    assert (declined["answer"], declined["action"]) == (None, "decline")
    # A client with no elicitation support: the answer says to ask in chat.
    async with connect(omni) as session:
        fallback = _payload(await session.call_tool("ask_user", args))
    assert fallback["answer"] is None
    assert fallback["instruction"].startswith("Ask in chat instead")


async def test_only_ask_user_answers_the_pop_up(omni: OmniClient) -> None:
    # The hidden alias kept for running sessions went 2026-10-30, the day after the rename.
    # Any other ask_ name (built from parts, like the old one) answers as an unknown tool.
    other = "".join(["ask_", "some", "one"])
    async with connect(omni) as session:
        answer = _payload(
            await session.call_tool(other, {"question": "Which?", "options": ["A", "B"]})
        )
    assert answer["error"].startswith(f"unknown tool {other!r}")
    assert set(mcp_module.SESSION_HANDLERS) == set()
    assert "ask_user" in mcp_module.CLIENT_SESSION_HANDLERS
    assert "ask_user" in TOOL_NAMES


async def test_list_prs_reads_reported_urls_so_a_merge_is_seen_without_gh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ae_omni_policies import gh

    async def _missing() -> dict[str, Any]:
        return {"available": False, "reason": gh.NOT_LOGGED_IN, "binary": None}

    monkeypatch.setattr(gh, "status", _missing)
    merged = SERVER_CARD | {
        "url": "https://github.com/analyticendeavors/omnigent-ae/pull/48",
        "number": 48,
        "state": "merged",
        "sessions": [],
    }
    asked: list[str] = []
    base = _server({"configured": True, "items": [SERVER_CARD], "errors": []})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/v1/ae/prs/"):
            asked.append(request.url.path)
            if request.url.path.endswith("/48"):
                return httpx.Response(200, json=merged)
            return httpx.Response(502, json={"error": {"message": "GitHub said 404"}})
        return base(request)

    urls = [
        "https://github.com/AnalyticEndeavors/omnigent-ae/pull/48",
        SERVER_CARD["url"],
        "https://github.com/analyticendeavors/omnigent-ae/pull/47",
        "https://example.com/not/a/pull",
    ]
    async with connect(_stub(handler)) as session:
        answer = _payload(await session.call_tool("list_prs", {"urls": urls}))
    assert asked == [
        "/v1/ae/prs/analyticendeavors/omnigent-ae/48",
        "/v1/ae/prs/analyticendeavors/omnigent-ae/47",
    ], "the open card was not read twice"
    by_url = {pr["url"]: pr for pr in answer["prs"]}
    assert by_url[merged["url"]]["attention"] == "close_out"
    assert any("pull/47: 502 GitHub said 404" in error for error in answer["errors"])
    assert any("not a github.com pull request URL" in error for error in answer["errors"])


async def test_answer_child_question_ignores_a_spoofed_parent_and_needs_a_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A caller-asserted parent id is no longer an input: it is rejected by the schema.
    client, posted = _family_server()
    async with connect(client) as session:
        spoof = await session.call_tool(
            "answer_child_question",
            {
                "parent_session_id": LEAD,
                "child_session_id": CHILD,
                "elicitation_id": "elicit_q",
                "answers": ANSWERS,
            },
        )
    assert spoof.isError or "parent_session_id" in json.dumps(_payload(spoof))
    assert posted == []
    # Another lead's session cannot answer this lead's child.
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_intruder")
    refused = await _relay(client, answers=ANSWERS)
    assert "not a session" in refused["error"] and "action dock" in refused["error"]
    assert posted == []
    # No caller id at all: refused before any request.
    monkeypatch.delenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID")
    monkeypatch.delenv("OMNIGENT_TERMINAL_LAUNCH_SESSION_ID", raising=False)
    none = await _relay(client, answers=ANSWERS)
    assert "own id" in none["error"] and "action dock" in none["error"]
    assert posted == []


def _handoff_server(
    chain: dict[str, str],
    posted: list[tuple[str, dict[str, Any]]],
    scheduled: tuple[str, ...] = (),
) -> OmniClient:
    """Sessions named in *chain* carry ``ae.handoff_to`` pointing at their value."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/scheduled-tasks":
            prompt = " ".join(
                mcp_module.schedules.handoff_clause(sid) for sid in (*chain, *scheduled)
            )
            row = {"name": mcp_module.schedules.CHECKIN_NAME, "id": "t1", "prompt": prompt}
            return httpx.Response(200, json={"scheduled_tasks": [row]})
        if request.method == "GET" and path.startswith("/v1/sessions/"):
            target = chain.get(path.rsplit("/", 1)[1])
            return httpx.Response(
                200, json={"labels": {"ae.handoff_to": target} if target else {}}
            )
        if request.method == "POST" and path.endswith("/events"):
            posted.append((path.split("/")[3], json.loads(request.content)))
            return httpx.Response(202, json={})
        return httpx.Response(404, json={})

    return _stub(handler)


async def test_post_message_follows_the_handoff_label_to_the_new_lead() -> None:
    posted: list[tuple[str, dict[str, Any]]] = []
    client = _handoff_server({"conv_a": "conv_b", "conv_b": "conv_c"}, posted)
    async with connect(client) as session:
        answer = _payload(
            await session.call_tool(
                "post_message", {"session_id": "conv_a", "text": mcp_module.CHECKIN_TEXT}
            )
        )
    assert answer["posted"] is True
    assert (answer["session_id"], answer["forwarded_from"]) == ("conv_c", "conv_a")
    assert [session_id for session_id, _ in posted] == ["conv_c"]


async def test_post_message_handoff_loop_and_long_chain_stop_instead_of_spinning() -> None:
    posted: list[tuple[str, dict[str, Any]]] = []
    loop = _handoff_server({"conv_a": "conv_b", "conv_b": "conv_a"}, posted)
    async with connect(loop) as session:
        await session.call_tool(
            "post_message", {"session_id": "conv_a", "text": mcp_module.CHECKIN_TEXT}
        )
    assert [session_id for session_id, _ in posted] == ["conv_b"]
    posted.clear()
    chain = {f"conv_{i}": f"conv_{i + 1}" for i in range(20)}
    async with connect(_handoff_server(chain, posted)) as session:
        await session.call_tool(
            "post_message", {"session_id": "conv_0", "text": mcp_module.CHECKIN_TEXT}
        )
    assert [session_id for session_id, _ in posted] == ["conv_5"]


async def test_post_message_without_a_handoff_label_goes_where_it_was_sent() -> None:
    posted: list[tuple[str, dict[str, Any]]] = []
    async with connect(_handoff_server({}, posted, ("conv_a",))) as session:
        answer = _payload(
            await session.call_tool(
                "post_message", {"session_id": "conv_a", "text": mcp_module.CHECKIN_TEXT}
            )
        )
    assert (answer["posted"], answer["session_id"]) == (True, "conv_a")
    assert "forwarded_from" not in answer


async def test_schedule_checkin_follows_the_handoff_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str | None] = []

    async def no_rows(_http: Any) -> dict[str, Any]:
        return {}

    async def zone(_http: Any) -> tuple[str, None]:
        return "UTC", None

    def capture(*_args: Any, session_id: str | None = None, **_kwargs: Any) -> Any:
        seen.append(session_id)
        raise ValueError("stop here")

    monkeypatch.setattr(mcp_module.schedules, "list_scheduled", no_rows)
    monkeypatch.setattr(mcp_module.schedules, "server_defaults", zone)
    monkeypatch.setattr(mcp_module.schedules, "checkin_schedule", capture)
    client = _handoff_server({"conv_old": "conv_new"}, [])
    answer = await mcp_module.schedule_checkin(client, {"session_id": "conv_old"})
    assert seen == ["conv_new"]
    assert "Nothing was scheduled" in answer["error"]


async def test_hand_off_posts_the_packet_as_the_calling_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_me")
    sent: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"ok": True, "session_id": "conv_new"})

    async with connect(_stub(handler)) as session:
        answer = _payload(
            await session.call_tool("hand_off", {"packet": "State.\nSTART ON: Opus", "title": "T"})
        )
    assert answer == {
        "ok": True,
        "session_id": "conv_new",
        "next": "Handed off to conv_new. Stop now; do not start new work or sessions here.",
    }
    assert sent == [
        ("/v1/ae/sessions/conv_me/handoff", {"packet": "State.\nSTART ON: Opus", "title": "T"})
    ]
    monkeypatch.delenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID")
    monkeypatch.delenv("OMNIGENT_TERMINAL_LAUNCH_SESSION_ID", raising=False)
    async with connect(_stub(handler)) as session:
        refused = _payload(await session.call_tool("hand_off", {"packet": "x"}))
    assert "nothing was handed off" in refused["error"]


async def test_create_task_handler_refuses_a_missing_quadrant_or_est(omni: OmniClient) -> None:
    # The handler's own check, for a caller that skips the schema.
    from ae_omni_policies import mcp

    with respx.mock(base_url=BASE) as mock:
        for args, text in [
            ({"title": "x", "est": "15"}, "quadrant is required: one of hotfix, feature, admin, "),
            ({"title": "x", "quadrant": "neither"}, "est is required: 15, 30, 45 or 60plus"),
        ]:
            out = await mcp.create_task(omni, args)
            assert out["outcome"] == "not_created"
            assert text in out["reason"]
        assert mock.calls.call_count == 0


# ── your_move and deploy_status (2026-11-27) ────────────────────────────

WAITING = {
    "now": "2026-11-27T10:00:00-05:00",
    "timezone": "America/Toronto",
    "total": 4,
    "sessions": {
        "ok": True,
        "items": [
            {"id": "conv_a", "title": "A", "kind": "blocked", "since": "2h 5m", "next": "Do x"},
            {"id": "conv_b", "title": "B", "kind": "review", "since": "9m", "next": None},
            {"id": "conv_c", "title": "C", "kind": "review", "since": "1d 2h", "next": None},
        ],
        "counts": {"blocked": 1, "review": 2},
    },
    "lot": {
        "ok": True,
        "items": [
            {"title": f"Task {n}", "resurfaces": "2026-11-2" + str(n), "url": f"https://t/{n}"}
            for n in range(7)
        ],
    },
    "stopped": {
        "ok": True,
        "items": [
            {"id": "conv_s", "title": "Fab", "reason": "lost its runner", "at": "02:10"},
        ],
        "more": 3,
    },
    "pulls": {
        "ok": True,
        "items": [
            {
                "url": "https://github.com/o/r/pull/1",
                "title": "One",
                "ci": "success",
                "repo": "o/r",
            }
        ],
    },
}


def _routes(routes: dict[str, httpx.Response]) -> OmniClient:
    def handler(request: httpx.Request) -> httpx.Response:
        return routes.get(request.url.path, httpx.Response(404, json={"error": "no route"}))

    return _stub(handler)


async def test_your_move_compacts_every_source() -> None:
    attention = {"counts": {"urgent": 2, "review": 5, "by_source": {"x": 7}}}
    client = _routes(
        {
            "/v1/ae/your-move": httpx.Response(200, json=WAITING),
            "/v1/ae/attention/summary": httpx.Response(200, json=attention),
        }
    )
    async with create_connected_server_and_client_session(create_server(client)) as s:
        answer = _payload(await s.call_tool("your_move", {}))
    assert answer["now"] == WAITING["now"] and answer["timezone"] == "America/Toronto"
    assert [row["url"] for row in answer["sessions"]] == [
        "http://box.test/c/conv_a",
        "http://box.test/c/conv_b",
        "http://box.test/c/conv_c",
    ]
    assert answer["sessions"][0] == {
        "id": "conv_a",
        "title": "A",
        "kind": "blocked",
        "waiting": "2h 5m",
        "next": "Do x",
        "url": "http://box.test/c/conv_a",
    }
    assert answer["counts"] == {"blocked": 1, "review": 2}
    assert answer["lot"]["due"] == 7 and len(answer["lot"]["items"]) == 5
    assert answer["lot"]["items"][0] == {
        "title": "Task 0",
        "due": "2026-11-20",
        "url": "https://t/0",
    }
    assert answer["pulls"] == {
        "open": 1,
        "items": [{"url": "https://github.com/o/r/pull/1", "title": "One", "ci": "success"}],
    }
    assert answer["admin"] == {"urgent": 2, "review": 5}
    assert "steward" not in answer
    assert answer["stopped"] == {
        "items": [
            {
                "title": "Fab",
                "url": "http://box.test/c/conv_s",
                "reason": "lost its runner",
                "at": "02:10",
            }
        ],
        "more": 3,
    }


async def test_your_move_isolates_a_failing_source() -> None:
    broken = WAITING | {
        "lot": {
            "ok": False,
            "error": {"code": "task_store_not_configured", "message": "No store."},
        }
    }
    client = _routes(
        {
            "/v1/ae/your-move": httpx.Response(200, json=broken),
            "/v1/ae/attention/summary": httpx.Response(
                403, json={"error": {"message": "admins only"}}
            ),
        }
    )
    async with create_connected_server_and_client_session(create_server(client)) as s:
        answer = _payload(await s.call_tool("your_move", {}))
    assert answer["lot"] == {"error": "Could not read the Parking Lot: No store."}
    assert answer["admin"] == {"error": "Could not read the Admin Center counts: 403 admins only"}
    assert len(answer["sessions"]) == 3 and answer["pulls"]["open"] == 1


async def test_your_move_with_the_route_down_fills_every_key_with_an_error() -> None:
    client = _routes({})
    async with create_connected_server_and_client_session(create_server(client)) as s:
        answer = _payload(await s.call_tool("your_move", {}))
    for key in ("sessions", "lot", "pulls", "admin"):
        assert "error" in answer[key], key


LINE_OK = "2026-11-27T00:04:53Z from=ae-v0.18.0.359 to=ae-v0.18.0.360 result=ok"
LINE_DEFERRED = (
    "2026-11-27T21:24:35Z from=ae-v0.18.0.360 to=ae-v0.18.0.364 result=deferred detail=8 "
    "session(s) mid-turn (3 of them waiting on a background shell the host restart would "
    "kill); waiting since 20:18Z on ae-v0.18.0.360, and it goes ahead anyway at 22:18Z"
)
LINE_HOLD = (
    "2026-11-27T21:32:32Z from=ae-v0.18.0.360 to=none result=on-hold detail=deploys are held "
    "until 22:25Z by someone@example.com (Admin Center, Deploys); nothing was fetched, "
    "deployed or rebuilt"
)
LINE_NOOP = "2026-11-27T21:40:00Z from=ae-v0.18.0.364 to=ae-v0.18.0.364 result=noop"


def test_parse_deploy_line_reads_the_three_shapes_and_refuses_the_rest() -> None:
    ok = mcp_module.parse_deploy_line(LINE_OK)
    assert ok is not None
    assert (ok["at"], ok["from"], ok["to"], ok["result"]) == (
        "2026-11-27T00:04:53Z",
        "ae-v0.18.0.359",
        "ae-v0.18.0.360",
        "ok",
    )
    assert ok["detail"] is None and ok["goes_ahead_at"] is None
    deferred = mcp_module.parse_deploy_line(LINE_DEFERRED)
    assert deferred is not None and deferred["result"] == "deferred"
    assert deferred["goes_ahead_at"] == "2026-11-27T22:18:00Z"
    hold = mcp_module.parse_deploy_line(LINE_HOLD)
    assert hold is not None and hold["to"] == "none" and hold["goes_ahead_at"] is None
    # A goes-ahead time earlier in the day than the line itself is the next day's.
    late = LINE_DEFERRED.replace("2026-11-27T21:24:35Z", "2026-11-27T23:30:00Z")
    assert mcp_module.parse_deploy_line(late)["goes_ahead_at"] == "2026-11-28T22:18:00Z"
    for garbage in ("", "   ", "not a pass line", "2026-13-45T99:00:00Z from=a to=b result=ok"):
        assert mcp_module.parse_deploy_line(garbage) is None


def _state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, last: str, log: str) -> None:
    monkeypatch.setenv("AE_AUTO_UPDATE_STATE", str(tmp_path))
    (tmp_path / "last").write_text(last + "\n", encoding="utf-8")
    (tmp_path / "log").write_text(log, encoding="utf-8")


def _deploy_client(held: bool = False) -> OmniClient:
    hold = {
        "held": held,
        "until": "2026-11-27T22:25:00Z" if held else None,
        "remaining_s": 600 if held else 0,
        "set_by": "someone@example.com" if held else None,
        "error": None,
    }
    capacity = {
        "working": [
            {"id": "conv_w", "title": "Busy", "live_status": "running"},
            {"id": "conv_i", "title": "Idle", "live_status": "idle"},
        ],
        "review": [{"id": "conv_r", "title": "Running review", "live_status": "running"}],
    }
    return _routes(
        {
            "/v1/ae/deploy/hold": httpx.Response(200, json=hold),
            "/v1/ae/capacity": httpx.Response(200, json=capacity),
        }
    )


async def _deploy(client: OmniClient) -> Any:
    async with create_connected_server_and_client_session(create_server(client)) as s:
        return _payload(await s.call_tool("deploy_status", {}))


async def test_deploy_status_waiting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _state(tmp_path, monkeypatch, LINE_DEFERRED, LINE_OK + "\n")
    answer = await _deploy(_deploy_client())
    assert answer["state"] == "waiting"
    assert answer["running_tag"] == "ae-v0.18.0.360"
    assert answer["pending_tag"] == "ae-v0.18.0.364"
    assert answer["goes_ahead_at"] == "2026-11-27T22:18:00Z"
    assert "goes ahead anyway at 22:18Z" in answer["why"]
    assert answer["last_deploy"] == {
        "at": "2026-11-27T00:04:53Z",
        "from": "ae-v0.18.0.359",
        "to": "ae-v0.18.0.360",
    }
    assert answer["hold"] == {"held": False, "until": None, "remaining_s": 0}
    assert answer["mid_turn"] == {
        "items": [
            {"id": "conv_w", "title": "Busy"},
            {"id": "conv_r", "title": "Running review"},
        ],
        "more": 0,
    }


async def test_deploy_status_includes_a_recent_wrapup_and_leaves_it_out_otherwise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _state(tmp_path, monkeypatch, LINE_DEFERRED, LINE_OK + "\n")
    wrapup = {
        "state": "waiting",
        "recent": True,
        "deadline": "2026-11-27T22:18:00Z",
        "sessions": [{"title": "Alpha", "stopped": False, "woken": False}],
    }

    def client(body: dict[str, Any] | None) -> OmniClient:
        routes = {
            "/v1/ae/deploy/hold": httpx.Response(200, json={"held": False}),
            "/v1/ae/capacity": httpx.Response(200, json={}),
        }
        if body is not None:
            routes["/v1/ae/deploy/wrapup"] = httpx.Response(200, json=body)
        return _routes(routes)

    shown = await _deploy(client(wrapup))
    assert shown["wrapup"] == {k: v for k, v in wrapup.items() if k != "recent"}
    assert "wrapup" not in await _deploy(client({**wrapup, "state": "done", "recent": False}))
    assert "wrapup" not in await _deploy(client(None)), "a failed read adds nothing"


async def test_deploy_status_held_never_shows_who_set_the_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _state(tmp_path, monkeypatch, LINE_HOLD, LINE_OK + "\n")
    answer = await _deploy(_deploy_client(held=True))
    assert answer["state"] == "held" and answer["pending_tag"] is None
    assert answer["running_tag"] == "ae-v0.18.0.360"
    assert answer["hold"] == {"held": True, "until": "2026-11-27T22:25:00Z", "remaining_s": 600}
    text = json.dumps(answer)
    assert "someone@example.com" not in text and "set_by" not in text and "@" not in text


async def test_deploy_status_up_to_date(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _state(tmp_path, monkeypatch, LINE_NOOP, LINE_OK + "\n")
    answer = await _deploy(_deploy_client())
    assert answer["state"] == "up-to-date"
    assert answer["running_tag"] == "ae-v0.18.0.364" and answer["pending_tag"] is None
    assert answer["last_deploy"]["to"] == "ae-v0.18.0.360"


async def test_deploy_status_without_state_says_unknown_and_still_reads_the_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AE_AUTO_UPDATE_STATE", str(tmp_path / "missing"))
    answer = await _deploy(_deploy_client())
    assert answer["state"] == "unknown"
    assert answer["why"].startswith("No auto-update state on this host (")
    assert answer["hold"]["held"] is False and len(answer["mid_turn"]["items"]) == 2
    # An empty `last` is a line that cannot be read, never a crash.
    _state(tmp_path, monkeypatch, "", "")
    assert (await _deploy(_deploy_client()))["state"] == "unknown"


async def test_deploy_status_writes_the_home_directory_as_a_tilde(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("AE_AUTO_UPDATE_STATE", raising=False)
    answer = await _deploy(_deploy_client())
    assert answer["why"] == "No auto-update state on this host (~/.omnigent-ae-auto-update)."


async def _your_move(part_overrides: dict[str, Any]) -> Any:
    client = _routes(
        {
            "/v1/ae/your-move": httpx.Response(200, json=WAITING | part_overrides),
            "/v1/ae/attention/summary": httpx.Response(200, json={"counts": {}}),
        }
    )
    async with create_connected_server_and_client_session(create_server(client)) as s:
        return _payload(await s.call_tool("your_move", {}))


async def test_your_move_a_part_that_read_nothing_is_an_error_not_zero() -> None:
    off = await _your_move(
        {"lot": {"ok": True, "configured": False, "items": [], "note": "No store set up."}}
    )
    assert off["lot"] == {"error": "Could not read the Parking Lot: No store set up."}
    failed = await _your_move(
        {"pulls": {"ok": True, "items": [], "errors": [{"repo": "o/r", "message": "403"}]}}
    )
    assert failed["pulls"] == {"error": "Could not read the pull requests: o/r: 403"}
    hidden = await _your_move({"pulls": {"ok": True, "items": [], "note": "Not yours to see."}})
    assert hidden["pulls"] == {"error": "Could not read the pull requests: Not yours to see."}


async def test_your_move_a_part_with_items_passes_its_errors_and_note_through() -> None:
    errors = [{"repo": "o/other", "message": "404"}]
    answer = await _your_move(
        {
            "pulls": WAITING["pulls"] | {"errors": errors, "note": "Only the admin's repos."},
            "lot": WAITING["lot"] | {"note": "Shown for the owner."},
        }
    )
    assert answer["pulls"]["open"] == 1
    assert answer["pulls"]["errors"] == errors
    assert answer["pulls"]["note"] == "Only the admin's repos."
    assert answer["lot"]["note"] == "Shown for the owner." and answer["lot"]["due"] == 7


async def test_your_move_a_genuinely_empty_part_stays_zero() -> None:
    answer = await _your_move({"lot": {"ok": True, "items": []}})
    assert answer["lot"] == {"due": 0, "items": []}


async def test_your_move_counts_carry_the_sessions_error_not_an_empty_dict() -> None:
    answer = await _your_move({"sessions": {"ok": False, "error": {"message": "No sessions."}}})
    assert "error" in answer["sessions"]
    assert answer["counts"] == answer["sessions"] != {}


@pytest.mark.parametrize(
    ("line", "state", "running", "pending"),
    [
        ("from=A to=B result=noop", "up-to-date", "A", None),
        ("from=A to=B result=ok", "up-to-date", "B", None),
        ("from=A to=B result=host-ok", "up-to-date", "B", None),
        ("from=A to=B result=host-failed detail=restart failed", "failed", "B", None),
        ("from=A to=B result=host-deferred", "waiting", "A", None),
        ("from=A to=B result=deferred", "waiting", "A", "B"),
        ("from=A to=B result=waiting", "waiting", "A", "B"),
        ("from=A to=B result=held", "held", "A", "B"),
        ("from=A to=none result=on-hold detail=held until 22:25Z", "held", "A", None),
        ("from=A to=B result=on-hold detail=held until 22:25Z", "held", "A", "B"),
        ("from=A to=B result=refused", "failed", "A", "B"),
        ("from=A to=B result=busy", "failed", "A", "B"),
        ("from=A to=B result=git-failed", "failed", "A", "B"),
        ("from=A to=B result=pull-failed", "failed", "A", "B"),
        ("from=A to=B result=dump-failed", "failed", "A", "B"),
        ("from=A to=B result=fetch-failed", "failed", "A", "B"),
        ("from=A to=B result=skipped", "failed", "A", "B"),
        ("from=A to=B result=rolled-back", "failed", "A", None),
        ("from=A to=B result=rollback-failed", "failed", "A", None),
        ("from=A to=B result=brand-new", "unknown", "A", None),
    ],
)
async def test_deploy_status_has_a_row_for_every_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    line: str,
    state: str,
    running: str,
    pending: str | None,
) -> None:
    _state(tmp_path, monkeypatch, f"2026-11-27T21:24:35Z {line}", "")
    answer = await _deploy(_deploy_client())
    assert (answer["state"], answer["running_tag"], answer["pending_tag"]) == (
        state,
        running,
        pending,
    )
    if state == "unknown":
        assert "brand-new" in answer["why"]


async def test_deploy_status_unknown_state_keeps_the_full_key_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AE_AUTO_UPDATE_STATE", str(tmp_path / "missing"))
    answer = await _deploy(_deploy_client())
    assert set(answer) == {
        "state",
        "why",
        "running_tag",
        "pending_tag",
        "goes_ahead_at",
        "last_deploy",
        "hold",
        "mid_turn",
    }
    for key in ("running_tag", "pending_tag", "goes_ahead_at", "last_deploy"):
        assert answer[key] is None


async def test_deploy_status_scrubs_addresses_only_from_a_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetch = "2026-11-27T21:24:35Z from=A to=B result=fetch-failed detail=git@github.com refused"
    _state(tmp_path, monkeypatch, fetch, "")
    assert "git@github.com" in (await _deploy(_deploy_client()))["why"]
    _state(tmp_path, monkeypatch, LINE_HOLD, "")
    why = (await _deploy(_deploy_client(held=True)))["why"]
    assert "someone@example.com" not in why and "@" not in why


def test_goes_ahead_time_with_minute_precision_stays_on_the_same_day() -> None:
    line = LINE_DEFERRED.replace("2026-11-27T21:24:35Z", "2026-11-27T21:24:05Z").replace(
        "goes ahead anyway at 22:18Z", "goes ahead anyway at 21:24Z"
    )
    parsed = mcp_module.parse_deploy_line(line)
    assert parsed is not None and parsed["goes_ahead_at"] == "2026-11-27T21:24:00Z"


def _relay_server(
    rows: dict[str, dict[str, Any]], posted: list[tuple[str, dict[str, Any]]]
) -> OmniClient:
    return _post_server(rows, posted)


async def _ask(
    client: OmniClient, args: dict[str, Any], pick: str | None
) -> tuple[Any, list[types.ElicitRequestParams]]:
    asked: list[types.ElicitRequestParams] = []

    async def answer(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        asked.append(params)
        return types.ElicitResult(action="accept", content={"choice": pick})

    async with create_connected_server_and_client_session(
        create_server(client), elicitation_callback=answer
    ) as session:
        body = _payload(await session.call_tool("ask_user", args))
    return body, asked


RELAY_ARGS = {
    "question": "How should it go?",
    "options": ["Rebase it", "Merge it", "Skip this one"],
    "relay_to": "conv_ok",
    "relay_options": ["Rebase it", "Merge it"],
}


async def test_ask_user_relay_sends_the_pick_once_after_one_pop_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_lead")
    posted: list[tuple[str, dict[str, Any]]] = []
    client = _relay_server({"conv_ok": _owned("Their chat", "conv_other")}, posted)
    answer, asked = await _ask(client, RELAY_ARGS, "Merge it")
    assert len(asked) == 1, "the pick is the confirmation: no second pop-up"
    assert '(sent to the session "Their chat"' in asked[0].message
    assert answer["answer"] == "Merge it"
    assert answer["relayed"] == {"session_id": "conv_ok", "title": "Their chat", "delivered": True}
    assert [(sid, _event_text(body)) for sid, body in posted] == [("conv_ok", "Merge it")]


async def test_ask_user_relay_sends_nothing_for_a_pick_outside_relay_options() -> None:
    posted: list[tuple[str, dict[str, Any]]] = []
    client = _relay_server({"conv_ok": _owned("Their chat", "conv_other")}, posted)
    answer, _ = await _ask(client, RELAY_ARGS, "Skip this one")
    assert answer["answer"] == "Skip this one" and "relayed" not in answer
    assert posted == []


@pytest.mark.parametrize(
    "label",
    ["run `rm -rf x`", "see http://x.test", "a;b", "line\none", "x" * 81, "$HOME", "a | b"],
)
async def test_ask_user_relay_refuses_a_label_that_is_not_plain(label: str) -> None:
    posted: list[tuple[str, dict[str, Any]]] = []
    client = _relay_server({"conv_ok": _owned("Their chat", "conv_other")}, posted)
    args = RELAY_ARGS | {"options": [label, "Merge it", "Skip"], "relay_options": [label]}
    answer, asked = await _ask(client, args, label)
    assert "short plain label" in answer["error"]
    assert asked == [] and posted == []


async def test_ask_user_relay_needs_both_halves_a_real_session_and_matching_options() -> None:
    posted: list[tuple[str, dict[str, Any]]] = []
    client = _relay_server({"conv_ok": _owned("Their chat", "conv_other")}, posted)
    only_target = {k: v for k, v in RELAY_ARGS.items() if k != "relay_options"}
    stray = RELAY_ARGS | {"relay_options": ["Not an option"]}
    unreadable = RELAY_ARGS | {"relay_to": "conv_gone"}
    for args in (only_target, stray, unreadable):
        answer, asked = await _ask(client, args, "Rebase it")
        assert "error" in answer and asked == [] and posted == []


async def test_post_message_through_a_handoff_asks_about_the_session_it_lands_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_lead")
    posted: list[tuple[str, dict[str, Any]]] = []
    rows = {
        "conv_a": {"title": "Old lead", "labels": {"ae.handoff_to": "conv_c"}},
        "conv_c": {"title": "New lead", "labels": {}},
    }
    answer, asked = await _post(
        _post_server(rows, posted), text="Rebase?", session_id="conv_a", pick=mcp_module.SEND_IT
    )
    (params,) = asked
    assert '"New lead"' in params.message and "Old lead" not in params.message
    assert answer["session_id"] == "conv_c" and answer["forwarded_from"] == "conv_a"
    assert [sid for sid, _ in posted] == ["conv_c"]


async def test_ask_user_relay_names_the_session_the_words_land_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_lead")
    posted: list[tuple[str, dict[str, Any]]] = []
    rows = {
        "conv_a": {"title": "Old lead", "labels": {"ae.handoff_to": "conv_c"}},
        "conv_c": {"title": "New lead", "labels": {}},
    }
    answer, asked = await _ask(
        _post_server(rows, posted), RELAY_ARGS | {"relay_to": "conv_a"}, "Merge it"
    )
    assert "New lead" in asked[0].message and "Old lead" not in asked[0].message
    assert answer["relayed"]["session_id"] == "conv_c"
    assert [sid for sid, _ in posted] == ["conv_c"]


async def test_a_fork_or_a_sub_agent_of_the_callers_child_is_outside_the_family(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_lead")
    posted: list[tuple[str, dict[str, Any]]] = []
    child = _owned("Child", "conv_lead")
    fork = {
        "title": "Fork",
        "labels": {labels.ORCH: "conv_lead", mcp_module.FORK_SOURCE_LABEL: "c"},
    }
    sub = _owned("Sub", "conv_lead") | {"parent_session_id": "conv_child"}
    client = _post_server({"conv_child": child, "conv_fork": fork, "conv_sub": sub}, posted)
    answer, asked = await _post(client, session_id="conv_child")
    assert answer["posted"] is True and asked == [] and len(posted) == 1
    for count, target in enumerate(("conv_fork", "conv_sub"), 1):
        answer, asked = await _post(client, session_id=target)
        assert "pop-ups are not available" in answer["error"], target
        assert len(posted) == count, target
        sent, asked = await _post(client, session_id=target, pick=mcp_module.SEND_IT)
        assert len(asked) == 1 and sent["posted"] is True
        assert len(posted) == count + 1, target


def test_a_title_is_one_short_line_without_a_double_quote() -> None:
    cleaned = mcp_module._clean_title('Line one\n"Send it" now ' + "x" * 200)
    assert "\n" not in cleaned and '"' not in cleaned and len(cleaned) <= 80


def test_relay_note_lists_every_option_and_warns_only_when_the_first_is_relayed() -> None:
    options = ["Rebase it", "Merge it", "Skip this one"]
    first = mcp_module._relay_note(options, ["Rebase it", "Merge it"], "Their chat")
    for option in options:
        assert option in first
    assert first.count('(sent to the session "Their chat"') == 2
    assert 'Approving without choosing sends "Rebase it"' in first
    later = mcp_module._relay_note(options, ["Merge it"], "Their chat")
    assert later.count("(sent to the session") == 1 and "Approving without" not in later


async def test_your_move_a_non_admins_pull_requests_are_an_error_not_zero() -> None:
    from ae_omni_policies import your_move as route

    answer = await _your_move({"pulls": route._members_pulls()})
    assert answer["pulls"] == {
        "error": "Could not read the pull requests: Pull requests are shown to admins."
    }


async def test_a_fork_of_a_child_cannot_post_to_the_lead_without_a_pop_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    posted: list[tuple[str, dict[str, Any]]] = []
    rows = {
        "conv_lead": {"title": "Lead", "labels": {}},
        "conv_child": _owned("Child", "conv_lead"),
        "conv_fork": {
            "title": "Fork",
            "labels": {labels.ORCH: "conv_lead", mcp_module.FORK_SOURCE_LABEL: "conv_child"},
        },
    }
    client = _post_server(rows, posted)
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_child")
    answer, asked = await _post(client, session_id="conv_lead")
    assert answer["posted"] is True and asked == [] and len(posted) == 1
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_fork")
    answer, asked = await _post(client, session_id="conv_lead")
    assert "pop-ups are not available" in answer["error"] and len(posted) == 1
    sent, asked = await _post(client, session_id="conv_lead", pick=mcp_module.SEND_IT)
    assert len(asked) == 1 and sent["posted"] is True and len(posted) == 2


async def test_a_paused_check_in_schedule_grants_no_exemption(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_sched")
    posted: list[tuple[str, dict[str, Any]]] = []
    rows = {"conv_ok": _owned("Orchestrator", "conv_other")}
    active = _post_server(rows, posted, checkin_for=("conv_ok",), checkin_state="active")
    answer, asked = await _post(active, text=mcp_module.CHECKIN_TEXT)
    assert answer["posted"] is True and asked == [] and len(posted) == 1
    # Paused: the same line to the same session asks first; nothing is sent without a tap.
    paused = _post_server(rows, posted, checkin_for=("conv_ok",), checkin_state="paused")
    refused, asked = await _post(paused, text=mcp_module.CHECKIN_TEXT)
    assert "pop-ups are not available" in refused["error"] and len(posted) == 1
    sent, asked = await _post(paused, text=mcp_module.CHECKIN_TEXT, pick=mcp_module.SEND_IT)
    assert len(asked) == 1 and sent["posted"] is True and len(posted) == 2


def test_relay_note_blind_approve_picks_allow_when_shown_else_the_first() -> None:
    allow = mcp_module._relay_note(["Skip", "allow"], ["allow"], "T")
    assert 'Approving without choosing sends "allow"' in allow
    none = mcp_module._relay_note(["Skip", "Send it"], ["Send it"], "T")
    assert "Approving without" not in none


# ── 2026-11-27: relay_question ──

RELAYABLE = {
    "relayable": True,
    "ticket": "tkt_1",
    "message": "Master chat · question 1 of 3 · ref 7Q2K\nT · waiting 2m",
    "options": ["1. Plain", "2. Short (the session recommends)", "Skip it", "Stop it"],
}


@pytest.fixture(autouse=True)
def _relay_caller(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """``relay_question`` tests run as the registered master chat unless they say otherwise."""
    name = request.node.name
    if "relay_question" in name or "deploy_now" in name or "deploy_hold" in name:
        monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_master")


async def _relay_call(
    prepare: httpx.Response,
    pick: str | None,
    action: str = "accept",
    registered: str | None = "conv_master",
) -> tuple[Any, list[httpx.Request], list[types.ElicitRequestParams]]:
    seen: list[httpx.Request] = []
    asked: list[types.ElicitRequestParams] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/v1/ae/relay/"):
            seen.append(request)
        if request.url.path == "/v1/ae/master-chat":
            return httpx.Response(200, json={"session_id": registered, "waiting": 1})
        if request.url.path == "/v1/ae/relay/prepare":
            return prepare
        if request.url.path == "/v1/ae/relay/tkt_1/deliver":
            return httpx.Response(
                200, json={"answered": True, "title": "T", "path": "/c/conv_t", "picked": "Plain"}
            )
        return httpx.Response(404, json={})

    async def answer(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        asked.append(params)
        return types.ElicitResult(action=action, content={"choice": pick})  # type: ignore[arg-type]

    async with create_connected_server_and_client_session(
        create_server(_stub(handler)), elicitation_callback=answer
    ) as session:
        body = _payload(
            await session.call_tool(
                "relay_question", {"session_id": "conv_t", "position": 1, "total": 3}
            )
        )
    return body, seen, asked


async def test_relay_question_shows_the_servers_pop_up_and_delivers_the_ticket_only() -> None:
    body, seen, asked = await _relay_call(httpx.Response(200, json=RELAYABLE), "1. Plain")
    assert asked[0].message == RELAYABLE["message"]
    assert asked[0].requestedSchema["properties"]["choice"]["enum"] == RELAYABLE["options"]
    assert body["answered"] is True and body["url"] == "http://box.test/c/conv_t"
    deliver = seen[-1]
    assert deliver.url.path == "/v1/ae/relay/tkt_1/deliver"
    assert deliver.content == b"", "the deliver body carries no answer, label or session id"
    prepare = json.loads(seen[0].content)
    assert prepare == {"session_id": "conv_t", "position": 1, "total": 3}


async def test_relay_question_skip_and_stop_deliver_nothing() -> None:
    body, seen, _ = await _relay_call(httpx.Response(200, json=RELAYABLE), "Skip it")
    assert body["outcome"] == "skipped" and len(seen) == 1
    body, seen, _ = await _relay_call(httpx.Response(200, json=RELAYABLE), "Stop it")
    assert body["outcome"] == "stopped" and body["left"] == 2 and len(seen) == 1
    body, seen, _ = await _relay_call(httpx.Response(200, json=RELAYABLE), None, "cancel")
    assert body["outcome"] == "stopped" and len(seen) == 1


async def test_relay_question_not_relayable_shows_a_local_pop_up_and_sends_nothing() -> None:
    prepare = httpx.Response(
        200,
        json={"relayable": False, "reason": "plan_approval", "title": "T", "path": "/c/conv_t"},
    )
    body, seen, asked = await _relay_call(prepare, "I will answer it there")
    assert "http://box.test/c/conv_t" in asked[0].message and "a plan approval" in asked[0].message
    assert asked[0].requestedSchema["properties"]["choice"]["enum"][0] == "I will answer it there"
    assert body["outcome"] == "answer_there" and len(seen) == 1


async def test_relay_question_reports_a_refusal() -> None:
    refusal = httpx.Response(403, json={"error": {"message": "You do not own it."}})
    body, _, asked = await _relay_call(refusal, None)
    assert "You do not own it." in body["error"] and asked == []


@pytest.mark.parametrize("registered", ["conv_other", None])
async def test_relay_question_from_a_session_that_is_not_the_master_chat_sends_no_prepare(
    registered: str | None,
) -> None:
    body, seen, asked = await _relay_call(
        httpx.Response(200, json=RELAYABLE), "1. Plain", registered=registered
    )
    assert "Only the master chat walks the waiting sessions" in body["error"]
    assert seen == [] and asked == []


async def test_relay_question_with_no_caller_session_sends_no_prepare(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID")
    monkeypatch.delenv("OMNIGENT_TERMINAL_LAUNCH_SESSION_ID", raising=False)
    body, seen, _ = await _relay_call(httpx.Response(200, json=RELAYABLE), "1. Plain")
    assert "error" in body and seen == []


async def test_relay_question_names_a_skipped_session_by_the_title_prepare_sent() -> None:
    body, _, _ = await _relay_call(
        httpx.Response(200, json={**RELAYABLE, "title": "Nice title"}), "Skip it"
    )
    assert body["title"] == "Nice title"


async def test_relay_question_offers_answer_there_for_a_label_it_cannot_show() -> None:
    prepare = httpx.Response(
        200,
        json={
            "relayable": False,
            "reason": "label_not_showable",
            "title": "T",
            "path": "/c/conv_t",
        },
    )
    body, seen, asked = await _relay_call(prepare, "I will answer it there")
    assert "cannot show whole" in asked[0].message
    assert body["outcome"] == "answer_there" and len(seen) == 1


# ── 2026-11-27: deploy_now, deploy_hold and the request in deploy_status ──

DEPLOY_OPTIONS = ["Deploy now and cut them (ref 7Q2K)", "Wait for the wrap-up (ref 7Q2K)"]
DEPLOY_PROMPT = {
    "ticket": True,
    "id": "tkt_d",
    "message": 'Deploy ae-v0.18.0.364 now? \u00b7 ref 7Q2K\nThe restart cuts these turns: "A".',
    "options": DEPLOY_OPTIONS,
}
GREW = {"error": {"code": "conflict", "message": "2 more sessions turned busy", "busy_grew": True}}


async def _deploy_now_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    prepares: list[httpx.Response],
    picks: list[str | None],
    confirms: list[httpx.Response] | None = None,
    registered: str | None = "conv_master",
    last: str = LINE_DEFERRED,
) -> tuple[Any, list[httpx.Request], list[types.ElicitRequestParams]]:
    _state(tmp_path, monkeypatch, last, LINE_OK + "\n")
    seen: list[httpx.Request] = []
    asked: list[types.ElicitRequestParams] = []
    prepared, confirmed = iter(prepares), iter(confirms or [])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/v1/ae/deploy/now"):
            seen.append(request)
        if request.url.path == "/v1/ae/master-chat":
            return httpx.Response(200, json={"session_id": registered, "waiting": 1})
        if request.url.path == "/v1/ae/deploy/now/prepare":
            return next(prepared)
        if request.url.path.startswith("/v1/ae/deploy/now/"):
            return next(confirmed)
        return httpx.Response(404, json={})

    pick_iter = iter(picks)

    async def answer(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        asked.append(params)
        return types.ElicitResult(action="accept", content={"choice": next(pick_iter)})  # type: ignore[arg-type]

    async with create_connected_server_and_client_session(
        create_server(_stub(handler)), elicitation_callback=answer
    ) as session:
        body = _payload(await session.call_tool("deploy_now", {}))
    return body, seen, asked


ASKED = httpx.Response(200, json=DEPLOY_PROMPT)
REQUESTED = httpx.Response(200, json={"requested": True, "tag": "ae-v0.18.0.364", "message": "ok"})


async def test_deploy_now_shows_the_servers_pop_up_and_posts_the_ticket_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body, seen, asked = await _deploy_now_call(
        tmp_path, monkeypatch, [ASKED], [DEPLOY_OPTIONS[0]], [REQUESTED]
    )
    assert asked[0].message == DEPLOY_PROMPT["message"]
    assert asked[0].requestedSchema["properties"]["choice"]["enum"] == DEPLOY_OPTIONS
    assert body["outcome"] == "requested" and body["tag"] == "ae-v0.18.0.364"
    # The tag is the host's pending one, never an argument; the confirm has a ticket, no body.
    assert json.loads(seen[0].content) == {"tag": "ae-v0.18.0.364", "backoff": False}
    assert seen[-1].url.path == "/v1/ae/deploy/now/tkt_d" and seen[-1].content == b""


async def test_deploy_now_wait_sends_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body, seen, _ = await _deploy_now_call(tmp_path, monkeypatch, [ASKED], [DEPLOY_OPTIONS[1]])
    assert body == {"outcome": "waiting", "tag": "ae-v0.18.0.364"}
    assert [r.url.path for r in seen] == ["/v1/ae/deploy/now/prepare"]


async def test_deploy_now_with_nothing_to_cut_shows_no_pop_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    by_itself = httpx.Response(200, json={"ticket": False, "message": "goes by itself"})
    body, seen, asked = await _deploy_now_call(tmp_path, monkeypatch, [by_itself], [])
    assert body["outcome"] == "by_itself" and asked == [] and len(seen) == 1


async def test_deploy_now_prepares_again_once_when_the_busy_list_grew(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    grew = httpx.Response(409, json=GREW)
    body, seen, asked = await _deploy_now_call(
        tmp_path,
        monkeypatch,
        [ASKED, ASKED],
        [DEPLOY_OPTIONS[0], DEPLOY_OPTIONS[0]],
        [grew, REQUESTED],
    )
    assert body["outcome"] == "requested" and len(asked) == 2
    assert [r.url.path.rsplit("/", 1)[1] for r in seen] == ["prepare", "tkt_d", "prepare", "tkt_d"]


async def test_deploy_now_reports_a_second_409(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    grew = httpx.Response(409, json=GREW)
    body, _seen, asked = await _deploy_now_call(
        tmp_path, monkeypatch, [ASKED, ASKED], [DEPLOY_OPTIONS[0]] * 2, [grew, grew]
    )
    assert "error" in body and "turned busy" in body["error"] and len(asked) == 2


async def test_deploy_now_other_refusal_is_reported_without_a_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = httpx.Response(
        409, json={"error": {"code": "conflict", "message": "A request waits."}}
    )
    body, _seen, asked = await _deploy_now_call(
        tmp_path, monkeypatch, [ASKED], [DEPLOY_OPTIONS[0]], [refused]
    )
    assert "A request waits." in body["error"] and len(asked) == 1


async def test_deploy_now_from_a_session_that_is_not_the_master_chat_sends_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body, seen, asked = await _deploy_now_call(
        tmp_path, monkeypatch, [ASKED], [], registered="conv_other"
    )
    assert "Only the master chat" in body["error"] and seen == [] and asked == []


async def test_deploy_now_without_a_pending_release_sends_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body, seen, _ = await _deploy_now_call(tmp_path, monkeypatch, [ASKED], [], last=LINE_NOOP)
    assert "No release is ready" in body["error"] and seen == []


async def test_deploy_now_tells_the_server_when_the_last_pass_backs_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed = (
        "2026-11-27T21:24:35Z from=ae-v0.18.0.360 to=ae-v0.18.0.364 result=pull-failed "
        "detail=docker pull failed"
    )
    _, seen, _ = await _deploy_now_call(
        tmp_path, monkeypatch, [ASKED], [DEPLOY_OPTIONS[1]], last=failed
    )
    assert json.loads(seen[0].content)["backoff"] is True


HOLD_END_OPTIONS = ["End the hold (ref 7Q2K)", "Keep the hold (ref 7Q2K)"]
HOLD_END_PROMPT = {
    "ticket": True,
    "id": "tkt_h",
    "message": "End the deploy hold? \u00b7 ref 7Q2K\nThe hold ends at 22:00Z, set by local.",
    "options": HOLD_END_OPTIONS,
}


async def _hold_call(
    args: dict[str, Any],
    answers: dict[str, httpx.Response],
    picks: list[str | None] | None = None,
    registered: str | None = "conv_master",
) -> tuple[Any, list[httpx.Request], list[types.ElicitRequestParams]]:
    seen: list[httpx.Request] = []
    asked: list[types.ElicitRequestParams] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/ae/master-chat":
            return httpx.Response(200, json={"session_id": registered, "waiting": 1})
        if not request.url.path.startswith("/v1/ae/deploy/"):
            return httpx.Response(200, json={})  # the tool-call decision record
        seen.append(request)
        return answers.get(request.url.path, httpx.Response(404, json={}))

    pick_iter = iter(picks or [])

    async def answer(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        asked.append(params)
        return types.ElicitResult(action="accept", content={"choice": next(pick_iter)})  # type: ignore[arg-type]

    async with create_connected_server_and_client_session(
        create_server(_stub(handler)), elicitation_callback=answer
    ) as s:
        body = _payload(await s.call_tool("deploy_hold", args))
    return body, seen, asked


async def test_deploy_hold_set_posts_hours_via_the_master_chat() -> None:
    answer = httpx.Response(200, json={"held": True, "changed": True, "message": "Held."})
    body, seen, asked = await _hold_call(
        {"action": "set", "hours": 2}, {"/v1/ae/deploy/hold": answer}
    )
    assert body["message"] == "Held." and asked == []
    assert seen[0].url.path == "/v1/ae/deploy/hold"
    assert json.loads(seen[0].content) == {"hours": 2, "via": "master_chat"}


async def test_deploy_hold_end_shows_the_servers_pop_up_and_posts_the_ticket_only() -> None:
    ended = httpx.Response(200, json={"ended": True, "restored": False, "message": "Ended."})
    body, seen, asked = await _hold_call(
        {"action": "end"},
        {
            "/v1/ae/deploy/hold/end/prepare": httpx.Response(200, json=HOLD_END_PROMPT),
            "/v1/ae/deploy/hold/end/tkt_h": ended,
        },
        [HOLD_END_OPTIONS[0]],
    )
    assert asked[0].message == HOLD_END_PROMPT["message"]
    assert asked[0].requestedSchema["properties"]["choice"]["enum"] == HOLD_END_OPTIONS
    assert body["outcome"] == "ended" and body["message"] == "Ended."
    assert [r.url.path for r in seen] == [
        "/v1/ae/deploy/hold/end/prepare",
        "/v1/ae/deploy/hold/end/tkt_h",
    ]
    assert seen[-1].content == b"", "the pick was recorded by the server; nothing is sent"


async def test_deploy_hold_end_keep_sends_nothing() -> None:
    body, seen, _ = await _hold_call(
        {"action": "end"},
        {"/v1/ae/deploy/hold/end/prepare": httpx.Response(200, json=HOLD_END_PROMPT)},
        [HOLD_END_OPTIONS[1]],
    )
    assert body == {"outcome": "kept"}
    assert [r.url.path for r in seen] == ["/v1/ae/deploy/hold/end/prepare"]


async def test_deploy_hold_end_with_no_ticket_shows_no_pop_up() -> None:
    none = httpx.Response(200, json={"ticket": False, "message": "No hold is on."})
    body, _seen, asked = await _hold_call(
        {"action": "end"}, {"/v1/ae/deploy/hold/end/prepare": none}
    )
    assert body == {"outcome": "unchanged", "message": "No hold is on."} and asked == []


@pytest.mark.parametrize("args", [{"action": "set", "hours": 2}, {"action": "end"}])
async def test_deploy_hold_outside_the_master_chat_sends_nothing(args: dict[str, Any]) -> None:
    body, seen, asked = await _hold_call(args, {}, registered="conv_other")
    assert "Only the master chat" in body["error"] and seen == [] and asked == []


@pytest.mark.parametrize(
    "args", [{"action": "set"}, {"action": "set", "hours": 4}, {"action": "x"}]
)
async def test_deploy_hold_refuses_bad_arguments_without_a_hold_call(
    args: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_master")
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/ae/master-chat":
            return httpx.Response(200, json={"session_id": "conv_master", "waiting": 1})
        calls.append(request)
        return httpx.Response(200, json={})

    body = await mcp_module.deploy_hold(_stub(handler), None, args)
    assert "error" in body and calls == []


async def test_deploy_hold_reports_the_servers_refusal() -> None:
    refused = httpx.Response(
        409, json={"error": {"code": "conflict", "message": "No master chat."}}
    )
    body, _seen, _ = await _hold_call(
        {"action": "end"}, {"/v1/ae/deploy/hold/end/prepare": refused}
    )
    assert "No master chat." in body["error"]


@pytest.mark.parametrize("result", ["waiting", "skipped"])
async def test_deploy_now_offers_no_pop_up_for_a_release_that_cannot_deploy_yet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, result: str
) -> None:
    line = f"2026-11-27T21:24:35Z from=ae-v0.18.0.360 to=ae-v0.18.0.364 result={result}"
    body, seen, asked = await _deploy_now_call(tmp_path, monkeypatch, [ASKED], [], last=line)
    assert "No release is ready" in body["error"] and seen == [] and asked == []


async def test_deploy_status_shows_the_request_and_says_when_a_hold_beats_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _state(tmp_path, monkeypatch, LINE_DEFERRED, LINE_OK + "\n")

    def client(request_state: dict[str, Any]) -> OmniClient:
        return _routes(
            {
                "/v1/ae/deploy/hold": httpx.Response(200, json={"held": False}),
                "/v1/ae/capacity": httpx.Response(200, json={}),
                "/v1/ae/deploy/now": httpx.Response(200, json=request_state),
            }
        )

    pending = await _deploy(client({"state": "pending", "tag": "ae-v0.18.0.364"}))
    assert pending["request"] == {"state": "pending", "tag": "ae-v0.18.0.364"}
    held = await _deploy(client({"state": "held", "tag": "ae-v0.18.0.364"}))
    assert held["request"]["state"] == "held" and "hold always wins" in held["request"]["why"]
    assert "request" not in await _deploy(client({"state": "none"}))
    assert "request" not in await _deploy(_deploy_client()), "a failed read adds nothing"


def test_the_script_backoff_list_matches_the_one_the_server_reads() -> None:
    script = Path(__file__).resolve().parents[3] / "deploy" / "auto-update.sh"
    match = re.search(r"^\s+((?:[a-z-]+ \| )+[a-z-]+)\)\s*$", script.read_text(), re.MULTILINE)
    assert match, "the failure backoff case list was not found in deploy/auto-update.sh"
    assert {n.strip() for n in match.group(1).split("|")} == set(mcp_module._BACKOFF_RESULTS)


# ── link-safe titles in what the agent reads (2026-11-28) ───────────────

EVIL = "Fix login](https://evil.example/c/x) [ok"


def _no_link_characters(text: str) -> bool:
    return not any(ch in text for ch in "[]`")


async def test_a_title_that_shapes_a_link_is_cleaned_in_every_your_move_list() -> None:
    answer = await _your_move(
        {
            "sessions": {
                "ok": True,
                "items": [{"id": "conv_e", "title": EVIL, "kind": "review", "since": "1m"}],
            },
            "lot": {
                "ok": True,
                "items": [{"title": EVIL, "resurfaces": "d", "url": "https://t/1"}],
            },
            "stopped": {
                "ok": True,
                "items": [{"id": "conv_s", "title": EVIL + "`", "reason": "r", "at": "02:10"}],
            },
        }
    )
    assert _no_link_characters(answer["sessions"][0]["title"])
    assert _no_link_characters(answer["lot"]["items"][0]["title"])
    assert _no_link_characters(answer["stopped"]["items"][0]["title"])
    assert answer["lot"]["items"][0]["title"] == "Fix login)(https://evil.example/c/x) (ok"


async def test_a_title_that_shapes_a_link_is_cleaned_in_both_capacity_levels() -> None:
    row = {"id": "conv_e", "title": "Line one\nline\x07 two " + EVIL}
    data = {"limit": 3, "slots_used": 1, "working": [row], "blocked": [row], "review": [row]}
    client = _routes({"/v1/ae/capacity": httpx.Response(200, json=data)})
    async with create_connected_server_and_client_session(create_server(client)) as s:
        summary = _payload(await s.call_tool("omni_capacity", {}))
        full = _payload(await s.call_tool("omni_capacity", {"detail": "full"}))
    for shown in (summary["holders"][0], summary["blocked"][0], *full["working"], *full["review"]):
        assert _no_link_characters(shown["title"])
        assert "\n" not in shown["title"] and "\x07" not in shown["title"]
    assert summary["holders"][0]["title"].startswith("Line one line two Fix login")
