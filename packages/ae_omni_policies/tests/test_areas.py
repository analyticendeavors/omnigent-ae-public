"""The area registry (``ae_omni_policies.areas``): the shared server with no area, with a made-up
"gadgets" area, and with areas that fail.

Each scenario runs in a process of its own (this file run as a script), since a registry and the
tables it fills are per process.
"""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

REPO = "contoso/widgets"
ROW = f"gadgets:{REPO}#1"
KEPT = f"sprockets:{REPO}#7"


@pytest.mark.parametrize(
    "scenario", ["none", "gadgets", "broken_import", "broken_visibility", "broken_hooks", "twice"]
)
def test_the_shared_server(scenario: str, tmp_path: Path) -> None:
    done = subprocess.run(
        [sys.executable, __file__, scenario, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-6000:]


def test_a_module_that_is_absent_is_skipped_without_a_word(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from ae_omni_policies import areas

    before = areas.ids()
    monkeypatch.setattr(areas, "MODULES", ("ae_omni_policies.no_such_area",))
    with caplog.at_level(logging.WARNING):
        areas.load()
    assert areas.ids() == before
    assert "no_such_area" not in caplog.text


# ── the child process ────────────────────────────────────────────────────────


def gadgets(**changes: Any) -> Any:
    """A made-up area over :data:`REPO`: every issue is a row, one kind, one card."""
    from ae_omni_policies import admin_cards, areas

    async def read(now: datetime, login: str | None = None) -> Any:
        from ae_omni_policies import attention, git_center

        held = (await git_center.cached(kick=False))[0]
        reading = attention.Reading("gadgets")
        reading.scopes.append(attention.Scope("gadgets:all", "gadgets", True))
        for row in held["repos"]:
            for issue in row["_facts"]["issues"]:
                item = {
                    "id": f"gadgets:{row['repo']}#{issue['number']}",
                    "kind": "gadget",
                    "tone": "review",
                    "title": issue["title"],
                    "url": issue["url"],
                    "state": {"repo": row["repo"], "number": issue["number"]},
                    "scope": "gadgets:all",
                    "serial": "never sent",
                }
                reading.items.append(attention._finish(item, "gadgets"))
        return reading

    def mount(router: Any, host: Any) -> None:
        @router.get("/attention/gadget")
        async def gadget() -> dict[str, bool]:
            return {"gadget": True}

    card = admin_cards.Card(
        "gadgets",
        "Gadgets",
        "gadgets",
        "Made up for a test.",
        sources=("gadgets",),
        fields=(
            admin_cards.Field_("Gadget name", "AE_GADGET_NAME", "text", "A name.", editable=True),
        ),
    )
    values: dict[str, Any] = {
        "id": "gadgets",
        "name": "Gadgets",
        "kinds": ("gadget",),
        "lines": {"gadget": ("Gadgets", ("gadget",))},
        "read": read,
        "hidden_keys": frozenset({"serial"}),
        "worse": lambda old, new: None,
        "back_if": "it changes",
        "changes_at": lambda item, at: None,
        "card": card,
        "card_before": "box",
        "configured": lambda environ: True,
        "rules": {"AE_GADGET_NAME": str.upper},
        "setting_refusal": lambda values, user: None,
        "owns": lambda repo: repo == REPO,
        "issue_query": "query {}",
        "facts": lambda node: {},
        "ship_view": lambda held, viewer: held,
        "private_ids": lambda held: set(),
        "own_scope": lambda repo: f"gadgets:own:{repo}",
        "may_log": lambda item_id, held: True,
        "forgettable": lambda item_id, held: False,
        "fresh_private": lambda labels, body: False,
        "offered": lambda item, action, step: None,
        "act": None,
        "acted": lambda action: True,
        "mount": mount,
        "reset": lambda: None,
    }
    return areas.Area(**{**values, **changes})


def boom(*_args: Any, **_kwargs: Any) -> Any:
    raise RuntimeError("secret words")


def held_read() -> dict[str, Any]:
    from ae_omni_policies import git_issues

    node = {
        "number": 1,
        "title": "Oil the hinge",
        "url": f"https://github.com/{REPO}/issues/1",
        "createdAt": "2026-12-07T10:00:00Z",
        "updatedAt": "2026-12-07T10:00:00Z",
        "author": {"__typename": "Bot", "login": "github-actions"},
        "assignees": {"nodes": []},
        "labels": {"nodes": []},
        "body": "text",
    }
    return {"repos": [{"repo": REPO, "_facts": {"issues": [git_issues.parse(node, REPO)]}}]}


async def child(scenario: str, tmp: Path) -> None:
    import os

    os.environ.update(
        AE_GIT_REPOS=REPO,
        AE_ATTENTION_DISMISSALS_FILE=str(tmp / "dismissals.json"),
        AE_ATTENTION_LOG_FILE=str(tmp / "log.json"),
    )
    from ae_omni_policies import areas

    if scenario in ("none", "gadgets", "broken_visibility", "broken_hooks", "twice"):
        areas.MODULES = ()
    if scenario == "broken_import":
        (tmp / "broken_area.py").write_text("raise RuntimeError('no')\n")
        sys.path.insert(0, str(tmp))
        areas.MODULES = ("broken_area",)

    import httpx
    from fastapi import FastAPI

    from ae_omni_policies import (
        admin_cards,
        attention,
        attention_dismissals,
        card_config,
        git_center,
        issue_reader,
    )
    from ae_omni_policies import router as router_module

    assert areas.ids() == ()

    held = held_read()

    async def cached(*, kick: bool = True, **_: Any) -> tuple[Any, Any, Any]:
        return held, 30.0, None

    async def due() -> bool:
        return False

    git_center.cached = cached  # type: ignore[assignment]
    git_center.refresh_due = due  # type: ignore[assignment]

    broken = {
        "broken_visibility": {
            "ship_view": boom,
            "private_ids": boom,
            "may_log": boom,
            "forgettable": boom,
            "fresh_private": boom,
            "owns": boom,
        },
        "broken_hooks": {"read": boom, "changes_at": boom, "configured": boom},
    }
    if scenario in ("gadgets", "broken_visibility", "broken_hooks", "twice"):
        # Late: every shared module is imported already.
        areas.register(gadgets(**broken.get(scenario, {})))
    if scenario == "twice":
        areas.register(gadgets(name="Gizmos"))

    async def nothing(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {}

    # No chats and no chat store: this app is the shared routes alone.
    router_module._attention_working = nothing  # type: ignore[assignment]
    router_module._attention_holders = nothing  # type: ignore[assignment]

    app = FastAPI()
    app.include_router(router_module.router, prefix="/v1/ae")
    who = {"Sec-Fetch-Site": "same-origin"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", headers=who
    ) as client:

        async def get(path: str, status: int = 200, **kw: Any) -> Any:
            answer = await client.get(f"/v1/ae{path}", **kw)
            assert answer.status_code == status, f"{path} {answer.status_code} {answer.text}"
            return answer.json()

        # A record of a source nobody here knows.
        record = {
            "id": KEPT,
            "source": "sprockets",
            "kind": "sprocket",
            "state": {},
            "scope": "sprockets:all",
            "at": attention_dismissals.iso(datetime.now(UTC)),
            "expires_at": "2099-01-01T00:00:00Z",
            "reason": "",
        }
        (tmp / "dismissals.json").write_text(
            json.dumps({"version": 1, "users": {"local": {KEPT: record}}})
        )

        listed = await get("/attention")
        for path in ("/attention/summary", "/attention/done", "/cards"):
            await get(path)
        answer = await client.get("/v1/ae/attention/history", params={"id": ROW})
        assert answer.status_code in (200, 404), answer.text
        ids = [i["id"] for i in listed["items"]]
        sources = [i["source"] for i in listed["items"]]
        await attention.tidy_once()
        assert KEPT in (tmp / "dismissals.json").read_text()
        act = {"id": ROW, "action": "filed", "fingerprint": "0" * 16}
        answer = await client.post("/v1/ae/attention/issue-act", json=act)
        assert answer.status_code == 404, answer.text

        if scenario in ("none", "broken_import"):
            assert areas.ids() == () and "gadgets" not in listed["sources"]
            assert "issues" in sources
            await get("/attention/gadget", 404)
        elif scenario in ("gadgets", "twice"):
            assert ROW in ids and listed["sources"][-1] == "gadgets"
            assert "never sent" not in json.dumps(listed)
            assert await get("/attention/gadget") == {"gadget": True}
            assert attention.LINES["gadgets"] == {"gadget": ("Gadgets", ("gadget",))}
            assert "gadget" in attention.NO_REVIEW
            assert attention_dismissals.BACK_IF["gadget"] == "it changes"
            assert card_config._RULES["AE_GADGET_NAME"] is str.upper
            assert admin_cards.EDITABLE["AE_GADGET_NAME"] == "gadgets"
            order = [c.id for c in admin_cards.CATALOG]
            assert order.index("gadgets") == order.index("box") - 1
            assert order.count("gadgets") == 1 and attention.SOURCES.count("gadgets") == 1
            paths = [r.path for r in router_module.router.routes]
            assert paths.count("/attention/gadget") == 1
            want = "Gizmos" if scenario == "twice" else "Gadgets"
            assert attention.SOURCE_NAMES["gadgets"] == want
        elif scenario == "broken_visibility":
            # Hidden from everyone, and nothing answers 500.
            assert "issues" not in sources and "community" not in sources
            assert await attention.loggable([ROW]) == set()
            assert KEPT in await attention.private_ids()
            url = held["repos"][0]["_facts"]["issues"][0]["url"]
            item = {"id": f"issues:{REPO}#1", "url": url}
            read = issue_reader.Read({}, (), True)

            async def fresh(_item: Any) -> Any:
                return read

            issue_reader.read = fresh  # type: ignore[assignment]
            assert await issue_reader.read_for(item, "local") is None
            await unread({"repo": REPO})
        else:
            # Its own source reads as unknown or off; the others still list.
            assert "issues" in sources and "gadgets" not in sources
            assert admin_cards.off_sources() >= {"gadgets"}
            item = {"kind": "gadget", "tone": "review"}
            at = datetime(2027, 1, 1, tzinfo=UTC)
            assert attention_dismissals.returns_at(item, at) == attention_dismissals.expiry_of(
                "review", at
            )
            reading = await attention.read_one("gadgets", at)
            assert reading.unknown and not reading.items
            # Its setting cannot be read, so what the log may show is unknown too.
            assert KEPT in await attention.private_ids()
            # The same when only its facts fail: the read lists no issue that could be private.
            areas.register(gadgets(facts=boom))
            assert KEPT not in await attention.private_ids()
            row = {"repo": REPO}
            await unread(row, asked=1)
            held["repos"].append(row)
            assert KEPT in await attention.private_ids()


async def unread(row: dict[str, Any], asked: int = 0) -> None:
    """The Git card's issue read for a repository whose area fails: it cannot say whether it owns
    it (GitHub is never asked), or what it keeps of an issue (asked once)."""
    import httpx

    from ae_omni_policies import git_center

    calls = []

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        nodes = [
            {"number": 1, "title": "Oil the hinge", "url": f"https://github.com/{REPO}/issues/1"}
        ]
        found = {"nameWithOwner": REPO, "issues": {"totalCount": 1, "nodes": nodes}}
        return httpx.Response(200, json={"data": {"repository": found}})

    row["_facts"] = {}
    data = {"repository": {"issues": {"totalCount": 1}, "nameWithOwner": REPO}}
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        await git_center._read_issues(
            client, git_center.Settings(), row, data["repository"], "token", "contoso"
        )
    assert row["_facts"]["issues"] == [] and row["_facts"]["issues_error"]
    assert row["_facts"]["area_failed"] and len(calls) == asked


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(child(sys.argv[1], Path(sys.argv[2])))
