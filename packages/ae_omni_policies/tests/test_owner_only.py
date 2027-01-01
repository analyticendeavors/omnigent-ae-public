"""Owner-only repositories (``owner_only.py``): with no area claiming a listed repository, its
issues reach no one. The Git load is real, over a fake GitHub; every name is made up."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_community_issues import node
from test_git_center import Fake, pr, repo_data, search_body
from test_git_issue_actions import OTHER, OWNER

from ae_omni_policies import (
    attention,
    attention_dismissals,
    attention_log,
    community_draft,
    community_issues,
    git_center,
    git_issues,
    github,
    labels,
    owner_only,
)
from ae_omni_policies import router as router_module
from ae_omni_policies.attention_dismissals import DismissalStore
from ae_omni_policies.attention_log import LogStore

REPO = "contoso/alpha"
LIST = "/v1/ae/attention"
BATCH = 409
SECRETS = ("Plain maple chore", "Plain zebra chore", "Outside heron question")
NUMBERS = (41, 42, 43)  # two issues and the community thread
PULL = 57
IDS = (f"issues:{REPO}#41", f"issues:{REPO}#42", f"community:{REPO}#43")
HISTORY = dict.fromkeys(IDS, 404)


def _boom(_name: str) -> bool:
    raise RuntimeError("Plain maple chore")


#: Every way of not claiming the repository.
UNCLAIMED: dict[str, list[Callable[[str], Any]]] = {
    "no area": [],
    "raises": [_boom],
    "another repository": [lambda name: name == "contoso/other"],
    "not exactly true": [lambda _name: 1],
}


def _issue(number: int, title: str) -> dict[str, Any]:
    return {
        "number": number,
        "title": title,
        "url": f"https://github.com/{REPO}/issues/{number}",
        "createdAt": "2026-12-01T00:00:00Z",
        "author": {"login": "github-actions", "__typename": "Bot"},
        "labels": {"nodes": []},
        "assignees": {"nodes": []},
        "body": "Body.",
    }


@pytest.fixture(autouse=True)
def _stores(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    git_center.reset_cache()
    attention_dismissals.reset_store(DismissalStore(tmp_path / "dismissals.json"))
    attention_log.reset_store(LogStore(tmp_path / "log.json"))
    monkeypatch.setattr(owner_only, "_claims", {})
    monkeypatch.setattr(owner_only, "_pulls", frozenset())
    monkeypatch.setattr(owner_only, "_logged", set())
    monkeypatch.setenv(owner_only.ENV, "Contoso/Alpha")
    yield
    git_center.reset_cache()


def _claim(monkeypatch: pytest.MonkeyPatch, *predicates: Callable[[str], Any]) -> None:
    monkeypatch.setattr(owner_only, "_claims", {str(n): p for n, p in enumerate(predicates)})


@pytest.fixture()
def fake(monkeypatch: pytest.MonkeyPatch, ae_admins: set[str]) -> Fake:
    ae_admins.add("other@example.com")
    monkeypatch.setenv("AE_GIT_REPOS", REPO)
    monkeypatch.setenv("AE_GITHUB_TOKEN", "t")
    monkeypatch.setenv("AE_GITHUB_TOKEN_OWNER", "owner@example.com")
    out = Fake()
    out.repos[REPO] = {
        **repo_data(prs=[pr(PULL)]),
        "nameWithOwner": REPO,
        "issues": {
            "totalCount": 2,
            "pageInfo": {"hasNextPage": False},
            "nodes": [_issue(41, SECRETS[0]), _issue(42, SECRETS[1])],
        },
    }
    opened = time.time() - 86400
    out.searches[community_issues.account_query("contoso")] = search_body(
        [node(43, repo=REPO, title=SECRETS[2], opened=opened)]
    )
    real = git_center.load

    async def with_fake(settings: Any = None, **kw: Any) -> dict[str, Any]:
        return await real(settings, transport=out.transport, **kw)

    async def no_refresh(*_a: Any, **_k: Any) -> bool:
        return False

    monkeypatch.setattr(git_center, "load", with_fake)
    monkeypatch.setattr(git_center, "refresh_due", no_refresh)
    return out


def _no_trace(text: str) -> None:
    for secret in SECRETS:
        assert secret not in text
    for number in NUMBERS:
        assert f"alpha#{number}" not in text.lower() and f"/issues/{number}" not in text


async def _answers(client: httpx.AsyncClient, who: dict[str, str]) -> list[bytes]:
    paths = (LIST, f"{LIST}/summary", f"{LIST}/done", f"{LIST}/days", f"{LIST}/days/actions")
    out = [await client.get(p, headers=who) for p in paths]
    assert {a.status_code for a in out} == {200}, [a.text for a in out]
    return [a.content for a in out]


async def _check_hidden(client: httpx.AsyncClient) -> None:
    for who in (OWNER, OTHER):
        for body in await _answers(client, who):
            _no_trace(body.decode())
        seen = (await client.get(LIST, headers=who)).json()
        unknown = json.dumps(seen["unknown"]).lower()
        assert "issues" in unknown and "community" in unknown, unknown
        assert f"/pull/{PULL}" in json.dumps(seen["items"])  # pull requests as before
        for item in IDS:
            for path in ("issue", "history"):
                answer = await client.get(f"{LIST}/{path}", params={"id": item}, headers=who)
                if path == "issue":
                    assert answer.status_code == 404, answer.text
                else:
                    assert answer.status_code == HISTORY[item], answer.text
                assert not any(s in answer.text for s in SECRETS)
            source = item.split(":")[0]
            batch = await client.post(
                f"{LIST}/batch", json={"ids": [item], "source": source}, headers=who
            )
            assert batch.status_code == BATCH, batch.text
            assert not any(s in batch.text for s in SECRETS)
            act = {"id": item, "action": "reviewed", "fingerprint": "0" * 16}
            pressed = await client.post(f"{LIST}/issue-act", json=act, headers=who)
            assert pressed.status_code in (403, 404), pressed.text


async def _claimed_with_saved_rows(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _claim(monkeypatch, lambda name: name == REPO)
    await git_center.overview(fresh=True)
    seen = (await client.get(LIST, headers=OWNER)).text
    assert all(secret in seen for secret in SECRETS)
    snooze = {"id": IDS[1], "until": "tomorrow"}
    assert (await client.post(f"{LIST}/snooze", json=snooze, headers=OWNER)).status_code == 200
    gone = {"id": IDS[2]}
    assert (await client.post(f"{LIST}/dismiss", json=gone, headers=OWNER)).status_code == 200
    await attention.tidy_once(datetime.now(UTC))


@pytest.mark.parametrize("how", UNCLAIMED)
async def test_an_unclaimed_repository_shows_no_issue_anywhere(
    client: httpx.AsyncClient,
    fake: Fake,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    how: str,
) -> None:
    _claim(monkeypatch, *UNCLAIMED[how])
    held = await git_center.overview(fresh=True)
    _no_trace(json.dumps(held))
    assert held["repos"][0]["_facts"]["issues_error"] == git_center.HIDDEN_ISSUES
    assert held["_facts"]["community"]["threads"] == []
    for hours in (0, 1, 2, 3):
        await attention.tidy_once(datetime.now(UTC) + timedelta(hours=hours))
    await _check_hidden(client)
    _no_trace((tmp_path / "log.json").read_text())


@pytest.mark.parametrize("how", UNCLAIMED)
async def test_a_held_answer_is_filtered_and_saved_rows_survive(
    client: httpx.AsyncClient,
    fake: Fake,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    how: str,
) -> None:
    await _claimed_with_saved_rows(client, monkeypatch)
    calls = len(fake.calls)
    _claim(monkeypatch, *UNCLAIMED[how])
    await _check_hidden(client)
    for hours in (1, 30, 60):
        await attention.tidy_once(datetime.now(UTC) + timedelta(hours=hours))
    assert len(fake.calls) == calls  # all of it from the held answer
    saved = (tmp_path / "dismissals.json").read_text()
    assert IDS[1] in saved and IDS[2] in saved
    log = (tmp_path / "log.json").read_text()
    assert IDS[0] in log  # nothing erased, only not shown


async def test_with_the_claim_the_setting_changes_nothing(
    client: httpx.AsyncClient, fake: Fake, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    moment = datetime.now(UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return moment

    monkeypatch.setattr(router_module, "datetime", Clock)
    monkeypatch.setattr(attention, "datetime", Clock)
    monkeypatch.setattr(git_center._cache, "age_s", lambda _key: 30.0)
    _claim(monkeypatch, lambda name: name == REPO)

    async def load(name: str) -> list[list[bytes]]:
        git_center.reset_cache()
        attention_dismissals.reset_store(DismissalStore(tmp_path / f"{name}-dismissals.json"))
        attention_log.reset_store(LogStore(tmp_path / f"{name}-log.json"))
        await git_center.overview(fresh=True)
        return [await _answers(client, who) for who in (OWNER, OTHER)]

    with_it = await load("with")
    assert SECRETS[0] in b"".join(with_it[0]).decode()
    held = (await git_center.cached(kick=False))[0]
    assert (await git_center.cached(kick=False))[0] is held
    monkeypatch.delenv(owner_only.ENV)
    assert await load("without") == with_it


async def test_a_draft_chat_of_a_hidden_issue_names_no_item(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = {labels.ATTENTION_ACTION: "draft", labels.ATTENTION: f"community:{REPO}#43"}
    held = await git_center.overview(fresh=True)
    with pytest.raises(community_draft.DraftError):
        community_draft.session_item(chat, held)
    monkeypatch.delenv(owner_only.ENV)
    held = await git_center.overview(fresh=True)
    assert community_draft.session_item(chat, held).number == 43


def test_the_setting(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv(owner_only.ENV, " Contoso/Alpha, nonsense ,, a/b/c,contoso/ops")
    for _ in range(2):
        assert owner_only.listed() == {"contoso/alpha", "contoso/ops"}
    assert caplog.text.count("'nonsense'") == 1
    assert owner_only.hidden("CONTOSO/alpha") and not owner_only.hidden("contoso/web")
    assert owner_only.hides_id("community:contoso/alpha#1")
    assert not owner_only.hides_id("git:pr:contoso/alpha#57")
    _claim(monkeypatch, _boom)
    for _ in range(2):
        assert owner_only.hidden(REPO)
    assert caplog.text.count("check failed") == 1 and "maple" not in caplog.text
    _claim(monkeypatch, _boom, lambda _name: True)
    assert not owner_only.hidden(REPO)
    monkeypatch.setenv(owner_only.ENV, "")
    assert owner_only.hidden_now() == frozenset()


OLD = "contoso/former"


@pytest.mark.parametrize("answered", [REPO, None])
async def test_a_former_or_unnamed_repository_is_hidden_whatever_is_claimed(
    fake: Fake, monkeypatch: pytest.MonkeyPatch, answered: str | None
) -> None:
    monkeypatch.setenv("AE_GIT_REPOS", OLD)
    fake.repos[OLD] = {**fake.repos[REPO], "nameWithOwner": answered}
    _claim(monkeypatch, lambda _name: True)
    held = await git_center.overview(fresh=True)
    assert not any(s in json.dumps(held["repos"]) for s in SECRETS)
    assert not any(s["ok"] for s in git_issues.scope_ids(held))
    assert held["repos"][0]["_facts"]["issues_hidden"]
    monkeypatch.setenv(owner_only.ENV, "")
    held = await git_center.overview(fresh=True)
    assert SECRETS[0] in json.dumps(held["repos"])


async def test_a_repository_renamed_between_the_two_reads_is_hidden(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AE_GIT_REPOS", OLD)
    fake.repos[OLD] = {**fake.repos[REPO], "nameWithOwner": OLD}
    fake.renamed[OLD] = REPO
    _claim(monkeypatch, lambda _name: True)
    held = await git_center.overview(fresh=True)
    assert not any(s in json.dumps(held["repos"]) for s in SECRETS)
    assert held["repos"][0]["_facts"]["issues_hidden"]


def test_a_hidden_row_without_issue_fields_is_not_read_as_clean() -> None:
    answer = {"repos": [{"repo": REPO, "archived": True}]}
    (scope,) = git_issues.scope_ids(git_center._hide(answer))
    assert scope["ok"] is False


async def test_a_sibling_repository_is_still_tidied_and_hidden_records_are_kept(
    client: httpx.AsyncClient, fake: Fake, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    opened = time.time() - 86400
    sibling = node(7, repo="contoso/other", title="Sibling question", opened=opened)
    hidden = node(43, repo=REPO, title=SECRETS[2], opened=opened)
    search = community_issues.account_query("contoso")
    fake.searches[search] = search_body([hidden, sibling])
    _claim(monkeypatch, lambda name: name == REPO)
    await git_center.overview(fresh=True)
    other = "community:contoso/other#7"
    for item in (other, IDS[2]):
        answer = await client.post(f"{LIST}/dismiss", json={"id": item}, headers=OWNER)
        assert answer.status_code == 200, answer.text
    await attention.tidy_once(datetime.now(UTC))
    fake.searches[search] = search_body([hidden])
    _claim(monkeypatch)
    await git_center.overview(fresh=True)
    for hours in (1, 3, 5):
        await attention.tidy_once(datetime.now(UTC) + timedelta(hours=hours))
    saved = (tmp_path / "dismissals.json").read_text()
    assert other not in saved and IDS[2] in saved


async def test_a_hidden_tracked_item_is_not_logged_as_done(tmp_path: Path) -> None:
    store = LogStore(tmp_path / "track.json")
    info = {"source": "community", "kind": "community-new", "title": "t", "scope": "s"}
    now = datetime.now(UTC)
    for present in ({IDS[2]: info}, {}, {}, {}):
        await store.track(now, present, {"s"}, blocked=lambda _i: False, off_sources=set())
    assert (await store.snapshot()).done == []


async def test_a_community_pull_request_keeps_its_history(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = time.time() - 86400
    pull = node(44, repo=REPO, title="Outside pull", opened=opened)
    pull["__typename"] = "PullRequest"
    fake.searches[community_issues.account_query("contoso")] = search_body([pull])
    await git_center.overview(fresh=True)
    pid = f"community:{REPO}#44"
    assert await attention.loggable([pid, IDS[2]]) == {pid}
    snap = attention_log.Snapshot(True, {pid: {}, IDS[2]: {}}, [{"id": pid}], {}, {})
    seen = snap.without(set())
    assert list(seen.items) == [pid] and seen.done == [{"id": pid}]


def test_a_later_claim_of_an_area_replaces_its_earlier_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_only.claim("area", lambda _name: True)
    owner_only.claim("area", lambda _name: False)
    assert owner_only.hidden(REPO)


@pytest.mark.parametrize("name", ["_a/b", "a_b/c", "a.b/c", "a/_b", "a/.b", "-a/b", "a/b c"])
def test_the_setting_accepts_what_the_git_list_reader_accepts(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    assert owner_only._REPO.pattern == github._REPO.pattern
    monkeypatch.setenv(owner_only.ENV, name)
    assert bool(owner_only.listed()) is bool(github._REPO.match(name))
