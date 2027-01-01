"""When the owner's look approval carries to a new head (2026-12-31): the proof
(``look_carry``), the store's move and the four places that note a pull request's head."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import respx
from omnigent.runtime import get_conversation_store
from test_git_mode import (  # noqa: F401 (the fixtures run by name)
    BROWSER,
    SELF,
    URL,
    _Convs,
    _data,
    _env,
    _events,
    _filed,
    _look,
    _no_quiet_runs,
    _read,
    _scan,
    _session,
    gpull,
    no_labels,
    notes,
)
from test_prs import GH, NEW_SHA, REPO, SHA

from ae_omni_policies import (
    continuation,
    git_mode,
    git_mode_pulls,
    look_carry,
    merge_watch,
    prs,
)

THIRD = "c" * 40
SAME = {"repo": {"full_name": REPO}}
TEST_FILE = {"filename": "tests/test_a.py", "status": "modified"}
LABELLED = [{"name": "Needs-Look"}]
PACKAGES = Path(__file__).parents[2]


@pytest.fixture(autouse=True)
def _screens(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({"repos": {REPO: {"ui_paths": ["web/**", "**/*.css"]}}}))
    monkeypatch.setenv(git_mode.POLICY_FILE_ENV, str(path))
    git_mode.reset_shared()
    look_carry.reset()
    yield path
    look_carry.reset()


def at(head: str = NEW_SHA, /, **extra: Any) -> dict[str, Any]:
    """The pull request as GitHub answers it, at *head*, from a branch of the same repository."""
    return gpull(**{"head": {"ref": "b", "sha": head, **SAME}, "labels": [], **extra})


def ahead(*files: Any, **extra: Any) -> dict[str, Any]:
    return {"status": "ahead", "behind_by": 0, "files": list(files or [TEST_FILE]), **extra}


def approve(card: str = "card", sha: str = SHA, **kw: Any) -> git_mode.GitModeState:
    state = git_mode.shared_state()
    git_mode.approve_look(state, URL, sha, "o", card, session="s", **kw)
    return state


def held() -> dict[str, Any] | None:
    return _data(git_mode.shared_state())["approvals"].get(URL)


def compares(mock: respx.MockRouter, answer: Any, seen: str = SHA, head: str = NEW_SHA) -> Any:
    route = mock.get(f"{GH}/repos/{REPO}/compare/{seen}...{head}")
    if isinstance(answer, int):
        return route.respond(answer, json={"message": "no"})
    return route.respond(200, json=answer)


async def proof(pull: dict[str, Any], answer: Any = None, **kw: Any) -> git_mode.LookProof | None:
    with respx.mock(assert_all_called=False) as mock:
        compares(mock, ahead() if answer is None else answer)
        return await look_carry.prove(URL, pull, **kw)


# ── the proof ──────────────────────────────────────────────────────────────


async def test_a_push_that_touches_only_tests_is_proven_and_asked_once() -> None:
    approve()
    with respx.mock as mock:
        route = compares(mock, ahead())
        found = await look_carry.prove(URL, at())
        assert await look_carry.prove(URL, at()) == found
    assert found == (URL, SHA, NEW_SHA)
    assert route.call_count == 1  # remembered for the two commits


async def test_without_an_approval_of_another_head_github_is_not_asked() -> None:
    with respx.mock:  # any request fails the test's router, and a proof would need one
        assert await look_carry.prove(URL, at()) is None
        approve(sha=NEW_SHA)
        assert await look_carry.prove(URL, at()) is None
    assert not git_mode_pulls._misses


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(ahead({"filename": "web/new.ts", "status": "added"}), id="screen-added"),
        pytest.param(
            ahead(
                {
                    "filename": "packages/p/a.py",
                    "previous_filename": "web/a.py",
                    "status": "renamed",
                }
            ),
            id="screen-renamed-away",
        ),
        pytest.param(
            ahead(
                {
                    "filename": "WEB/a.py",
                    "previous_filename": "packages/p/x.py",
                    "status": "renamed",
                }
            ),
            id="screen-in-another-case",
        ),
        pytest.param(ahead(TEST_FILE, {"filename": "src/Site.CSS"}), id="glob-any-case"),
        pytest.param(ahead({"filename": "WEB/build.sh"}), id="glob-on-a-listed-kind"),
        pytest.param(ahead({"filename": "patches/0900-x.patch"}), id="core-patch"),
        pytest.param(
            ahead({"filename": "packages/p/x.py", "previous_filename": "patches/0900-x.patch"}),
            id="core-patch-gone",
        ),
        pytest.param(ahead({"filename": "upstream"}), id="submodule"),
        pytest.param(ahead({"filename": "upstream/server.sh"}), id="under-upstream"),
        pytest.param(ahead({"filename": "upstream.lock"}), id="upstream-lock"),
        pytest.param(ahead(*[TEST_FILE] * 300), id="300-files"),
        pytest.param(ahead(status="diverged", behind_by=1), id="diverged"),
        pytest.param(ahead(status="behind", behind_by=2), id="behind"),
        pytest.param(ahead(behind_by=1), id="ahead-but-behind-by-one"),
        pytest.param(ahead(behind_by=None), id="no-count"),
        pytest.param(ahead(behind_by=False), id="count-not-a-number"),
        pytest.param(ahead(status="new"), id="unknown-status"),
        pytest.param({"status": "ahead", "behind_by": 0}, id="no-file-list"),
        pytest.param(ahead({"status": "modified"}), id="no-name"),
        pytest.param(ahead({"filename": ""}), id="empty-name"),
        pytest.param(
            ahead({"filename": "packages/p/a.py", "previous_filename": None}), id="odd-old-name"
        ),
        pytest.param(
            ahead({"filename": "packages/p/a.py", "status": "renamed"}), id="no-old-name"
        ),
        pytest.param(ahead({"filename": "web/a\n.ts"}), id="line-break"),
        pytest.param(ahead("tests/a.py"), id="row-not-an-object"),
        pytest.param([], id="not-an-object"),
        pytest.param(404, id="404"),
        pytest.param(500, id="500"),
    ],
)
async def test_any_doubt_about_the_push_is_no_proof(answer: Any) -> None:
    approve()
    assert await proof(at(), answer) is None


@pytest.mark.parametrize(
    "name",
    [
        "packages/a/src/a/server.py",
        "packages/ae_omni_extension/tests/test_manifest.py",
        "packages/a/tests/fixtures/rows.json",
        "test/data.json",
        "src/__tests__/a.ts",
        "src/a.test.ts",
        "src/a.spec.mjs",
        "docs/features/a.md",
        "README.md",
        "deploy/run.sh",
        ".github/workflows/ci.yml",
    ],
)
async def test_a_file_that_is_no_screen_carries(name: str) -> None:
    approve()
    assert await proof(at(), ahead({"filename": name})) is not None


@pytest.mark.parametrize(
    "name",
    [
        "packages/ae_omni_policies/src/ae_omni_policies/streams_site.py",
        "packages/p/streams_site.py",
        "a.py",
        "scripts/gen-cards.py",
        "tools/shorts.py",
        "packages/ae_omni_extension/src/ae_omni_extension/plugin.py",
        "packages/ae_omni_extension/build.py",
        "packages/ae_omni_extension/streams/streams.js",
        "data/products.json",
        "data/products.spec.json",
        "package.json",
        "uv.lock",
        "scripts/build.mjs",
        "pages/a.md",
        "src/contest/a.ts",
        "src/tests",
        "a.pyc",
    ],
)
async def test_a_file_of_any_other_kind_is_no_proof(name: str) -> None:
    """Each of these matches no ``ui_paths`` glob and can still change a screen."""
    approve()
    assert await proof(at(), ahead({"filename": name})) is None
    moved = {"filename": "packages/p/a.py", "previous_filename": name, "status": "renamed"}
    look_carry.reset()
    assert await proof(at(), ahead(moved)) is None


def test_every_python_module_with_page_markup_is_named() -> None:
    """A new module that holds a page goes in ``look_carry.PAGE_PYTHON``. The extension package
    is left out whole."""
    markup = re.compile(r"<html|<!doctype", re.IGNORECASE)
    found = {
        path.name
        for path in PACKAGES.rglob("*.py")
        if not {"tests", "node_modules", ".venv", "ae_omni_extension"}
        & set(path.relative_to(PACKAGES).parts)
        and markup.search(path.read_text(encoding="utf-8"))
    }
    assert found == set(look_carry.PAGE_PYTHON)


async def test_299_files_still_prove_it() -> None:
    approve()
    assert await proof(at(), ahead(*[TEST_FILE] * 299)) is not None


@pytest.mark.parametrize(
    "extra",
    [
        {"labels": [{"name": "Needs-Look"}]},
        {"labels": None},
        {"labels": [{}]},
        {"state": "closed"},
        {"merged": True},
        {"base": {"ref": "main", "repo": {"full_name": "other/repo"}}},
        {"head": {"ref": "b", "sha": NEW_SHA, "repo": {"full_name": "fork/omnigent-ae"}}},
        {"head": {"ref": "b", "sha": NEW_SHA, "repo": None}},
        {"head": {"ref": "b", "sha": NEW_SHA[:12], **SAME}},
        {"head": None},
    ],
    ids=str,
)
async def test_any_doubt_about_the_pull_request_is_no_proof(extra: dict[str, Any]) -> None:
    approve()
    assert await proof(at(**extra)) is None


@pytest.mark.parametrize(
    "policy", ["not json", '{"repos": {}}', json.dumps({"repos": {REPO: {}}})]
)
async def test_no_list_of_screens_is_no_proof(_screens: Path, policy: str) -> None:
    _screens.write_text(policy)
    git_mode.reset_shared()
    approve()
    assert await proof(at()) is None


async def test_a_new_screen_rule_counts_for_a_remembered_compare(_screens: Path) -> None:
    approve()
    assert await proof(at()) is not None
    _screens.write_text(json.dumps({"repos": {REPO: {"ui_paths": ["tests/**"]}}}))
    git_mode.reset_shared()
    approve()
    assert await proof(at()) is None


async def test_a_merge_for_me_approval_a_spent_budget_and_a_held_read_are_no_proof(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ae_omni_policies import github

    approve(git_mode.MERGE_FOR_ME_CARD)
    assert await proof(at()) is None
    approve()
    with monkeypatch.context() as patched:
        patched.setattr(git_mode_pulls, "SCAN_BUDGET", 0)
        assert await proof(at()) is None

    async def held_back(*_a: Any, **_kw: Any) -> Any:
        raise github.HeldBack("kept for presses")

    with monkeypatch.context() as patched:
        patched.setattr(github.GitHubClient, "compare", held_back)
        assert await proof(at()) is None
    assert await proof(at()) is not None  # no failed read was remembered


async def test_an_app_read_is_proven_only_on_the_servers_own_read() -> None:
    """What the GitHub App read may refuse a merge, never allow one."""
    approve()
    for own, want in ((at(), True), (at(THIRD), False), (at(labels=[{"name": "needs-look"}]), 0)):
        with respx.mock(assert_all_called=False) as mock:
            compares(mock, ahead())
            route = mock.get(f"{GH}/repos/{REPO}/pulls/5").respond(200, json=own)
            assert bool(await look_carry.prove(URL, at(), by_app=True)) is bool(want)
            assert route.called


async def test_an_app_read_is_not_held_to_an_older_read_of_the_servers_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The answer the gate cached, or is waiting for, may show the head before the push."""
    monkeypatch.setattr(git_mode_pulls, "CACHE_S", 30.0)
    approve()
    release = asyncio.Event()

    async def slow(_url: str) -> dict[str, Any]:
        await release.wait()
        return at(SHA)

    waiting = asyncio.ensure_future(git_mode_pulls.read(URL, slow))
    await asyncio.sleep(0)
    with respx.mock as mock:
        compares(mock, ahead())
        mock.get(f"{GH}/repos/{REPO}/pulls/5").respond(200, json=at())
        first = asyncio.ensure_future(look_carry.prove(URL, at(), by_app=True))
        done, _ = await asyncio.wait({first}, timeout=5)
        release.set()
        await waiting
        assert done and first.result() is not None
        git_mode_pulls.remember(URL, at(SHA))
        assert await look_carry.prove(URL, at(), by_app=True) is not None


async def test_the_remembered_compares_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(look_carry, "REMEMBER_MAX", 1)
    approve()
    assert await proof(at()) is not None
    with respx.mock as mock:
        compares(mock, ahead(), head=THIRD)
        assert await look_carry.prove(URL, at(THIRD)) is not None
    assert list(look_carry._compares) == [(REPO, SHA, THIRD)]


# ── the store ──────────────────────────────────────────────────────────────


def see(head: str, when: float, proven: Any = None, state: str = "open") -> Any:
    """One read of GitHub made at *when*, noted in the store."""
    return git_mode.observe(
        git_mode.shared_state(), URL, head, state, observed_at=when, proof=proven
    )


def test_a_carry_moves_the_approval_and_keeps_the_head_the_owner_saw(
    caplog: pytest.LogCaptureFixture,
) -> None:
    approve(now=100.0)
    with caplog.at_level(logging.INFO, logger=git_mode.__name__):
        assert see(NEW_SHA, 200.0, git_mode.LookProof(URL, SHA, NEW_SHA)) is None
    assert held() == {
        "head": NEW_SHA,
        "seen": SHA,
        "carried_at": 200.0,
        "at": 100.0,
        "by_user": "o",
        "card": "card",
        "session": "s",
    }
    assert [r.getMessage() for r in caplog.records] == [
        f"git mode: the look approval of {URL} carries from {SHA[:9]} to {NEW_SHA[:9]}"
    ]
    # A read from before the carry still shows the old head: it voids nothing.
    assert see(SHA, 150.0) is None and held()["head"] == NEW_SHA
    # A second carry keeps the head the owner saw.
    assert see(THIRD, 300.0, git_mode.LookProof(URL, SHA, THIRD)) is None
    assert (held()["head"], held()["seen"], held()["carried_at"]) == (THIRD, SHA, 300.0)
    # A force-push back to the head the owner saw voids it, and it stays gone.
    assert see(SHA, 400.0)["card"] == "card" and held() is None
    assert see(THIRD, 500.0, git_mode.LookProof(URL, SHA, THIRD)) is None and held() is None


@pytest.mark.parametrize(
    ("proven", "state", "when"),
    [
        (None, "open", 200.0),
        (git_mode.LookProof(URL, SHA, THIRD), "open", 200.0),  # another head
        (git_mode.LookProof(URL, THIRD, NEW_SHA), "open", 200.0),  # another approval
        (git_mode.LookProof(URL + "0", SHA, NEW_SHA), "open", 200.0),  # another pull request
        (git_mode.LookProof(URL, SHA, NEW_SHA), "closed", 200.0),
        (git_mode.LookProof(URL, SHA, NEW_SHA), "open", None),  # a read of unknown age
    ],
)
def test_a_proof_that_does_not_fit_voids_as_before(proven: Any, state: str, when: Any) -> None:
    approve(now=100.0)
    assert see(NEW_SHA, when, proven, state)["head"] == SHA
    assert held() is None


def test_a_proof_from_the_carried_head_does_not_carry_further() -> None:
    approve(now=100.0)
    see(NEW_SHA, 200.0, git_mode.LookProof(URL, SHA, NEW_SHA))
    assert see(THIRD, 300.0, git_mode.LookProof(URL, NEW_SHA, THIRD)) is not None


def test_neither_the_yes_nor_the_approval_its_press_wrote_carries() -> None:
    state = git_mode.shared_state()
    proven = git_mode.LookProof(URL, SHA, NEW_SHA)
    git_mode.say_yes(state, URL, SHA, "o", "s", 100.0, covers_look=True)
    yes_out: dict[str, Any] = {}
    gone = git_mode.observe(
        state, URL, NEW_SHA, "open", observed_at=200.0, yes_out=yes_out, proof=proven
    )
    assert gone["card"] == git_mode.MERGE_FOR_ME_CARD and yes_out[URL]["head"] == SHA
    # A look card's approval carries while the yes beside it is voided.
    approve(now=300.0)
    git_mode.say_yes(state, URL, SHA, "o", "s", 300.0)
    see(NEW_SHA, 400.0, proven)
    assert held()["head"] == NEW_SHA and _data(state)["yeses"] == {}


def test_looks_good_merge_for_me_on_a_carried_head_is_the_owners_own_look() -> None:
    """A later label or card then leaves it alone, as it does any look given on that head."""
    state = approve(now=100.0)
    see(NEW_SHA, 200.0, git_mode.LookProof(URL, SHA, NEW_SHA))
    git_mode.say_yes(state, URL, NEW_SHA, "o", "s", 300.0, covers_look=True)
    assert held()["head"] == NEW_SHA and "seen" not in held()
    assert held()["card"] == git_mode.MERGE_FOR_ME_CARD


def test_a_new_press_forgets_the_carry() -> None:
    approve(now=100.0)
    see(NEW_SHA, 200.0, git_mode.LookProof(URL, SHA, NEW_SHA))
    approve(sha=NEW_SHA, now=300.0)
    assert "seen" not in held() and "carried_at" not in held()


def test_a_carried_approval_is_kept_in_a_form_older_servers_read(tmp_path: Path) -> None:
    """Older code refuses the whole store over an approval with a sixth key, and takes any
    ``migrations`` entry that is a number."""
    path = tmp_path / "modes.json"
    state = git_mode.GitModeState(path)
    git_mode.approve_look(state, URL, SHA, "o", "card", 100.0, session="s")
    proven = git_mode.LookProof(URL, SHA, NEW_SHA)
    git_mode.observe(state, URL, NEW_SHA, "open", observed_at=200.0, proof=proven)
    disk = json.loads(path.read_text())
    assert set(disk["approvals"][URL]) == {"head", "at", "by_user", "card", "session"}
    name = f"look-carried:{SHA}:{NEW_SHA}:{URL}"
    assert disk["migrations"] == {name: 200.0}
    fresh = git_mode.GitModeState(path)
    row = fresh.snapshot()["approvals"][URL]
    assert (row["head"], row["seen"], row["carried_at"]) == (NEW_SHA, SHA, 200.0)
    assert fresh.snapshot()["migrations"] == {}
    # An approval older code replaced or dropped meanwhile does not take the entry.
    disk["approvals"][URL]["head"] = THIRD
    assert "seen" not in git_mode.validate(disk)["approvals"][URL]
    # Nor does one it gave again at the same head, after the carry.
    disk["approvals"][URL].update(head=NEW_SHA, at=200.5)
    again = git_mode.validate(disk)
    assert again["approvals"][URL] == disk["approvals"][URL] and again["migrations"] == {}
    # A void takes the entry out of the file.
    git_mode.observe(fresh, URL, THIRD, "open", observed_at=300.0)
    gone = json.loads(path.read_text())
    assert gone["approvals"] == {} and gone["migrations"] == {}


def test_a_label_voids_a_carried_look_only() -> None:
    proven = git_mode.LookProof(URL, SHA, NEW_SHA)

    def labelled(when: float, head: str = NEW_SHA, proof: Any = None) -> Any:
        return git_mode.observe(
            git_mode.shared_state(),
            URL,
            head,
            "open",
            observed_at=when,
            proof=proof,
            needs_look=True,
        )

    approve(now=100.0)
    assert labelled(150.0, SHA) is None and held()["head"] == SHA  # the owner's own answer
    see(NEW_SHA, 200.0, proven)
    assert labelled(199.0) is None and held()["head"] == NEW_SHA  # read before the carry
    assert labelled(201.0)["card"] == "card" and held() is None
    approve(now=300.0)
    assert labelled(400.0, proof=proven) is not None and held() is None  # never carries


def test_a_damaged_carry_is_refused() -> None:
    row = {"head": NEW_SHA, "at": 1.0, "by_user": "o", "card": "c", "session": "s"}
    good = {**row, "seen": SHA, "carried_at": 2.0}
    assert git_mode.validate({"approvals": {URL: good}})["approvals"][URL] == good
    for bad in (
        {**good, "seen": "abc"},
        {**good, "seen": None},
        {**good, "carried_at": "2"},
        {**good, "more": 1},
        {**row, "seen": SHA},
        {**row, "carried_at": 2.0},
    ):
        with pytest.raises(git_mode.StoreUnreadable):
            git_mode.validate({"approvals": {URL: bad}})
    for name, when in (
        (f"look-carried:abc:{NEW_SHA}:{URL}", 2.0),
        (f"look-carried:{SHA}:{NEW_SHA}:nope", 2.0),
        (f"look-carried:{SHA}:{NEW_SHA}:{URL}", "2"),
    ):
        with pytest.raises(git_mode.StoreUnreadable):
            git_mode.validate({"approvals": {URL: row}, "migrations": {name: when}})


# ── the four places that note a head ───────────────────────────────────────


async def test_the_gates_read_carries_and_compares_the_next_push_from_the_seen_head(
    client: httpx.AsyncClient,
    notes: list[tuple[str, str]],  # noqa: F811
) -> None:
    sid = await _session(client, "Lead")
    _scan({sid: [URL]})
    card_id = await _filed(sid)

    async def read(head: str, *answers: tuple[str, Any], **extra: Any) -> dict[str, Any]:
        with respx.mock(assert_all_called=False) as mock:
            mock.get(f"{GH}/repos/{REPO}/pulls/5").respond(200, json=at(head, **extra))
            for seen, answer in answers:
                compares(mock, answer, seen, head)
            return await _read(client)

    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{GH}/repos/{REPO}/pulls/5").respond(200, json=at(SHA))
        _events(mock, sid)
        pressed = await client.post(
            f"/v1/ae/cards/{card_id}/approve-look", json={"sha": SHA}, headers=BROWSER
        )
    assert pressed.status_code == 200, pressed.text
    assert (await read(NEW_SHA, (SHA, ahead())))["look_approved"] is True
    assert (await read(THIRD, (SHA, ahead())))["look_approved"] is True
    # From the carried head this push looks harmless; from the head the owner saw it does not.
    screen = ahead({"filename": "web/a.ts"})
    fourth = await read("d" * 40, (THIRD, ahead()), (SHA, screen))
    assert fourth["look_approved"] is False and held() is None
    assert notes == [(sid, continuation.look_withdrawn_text(URL))]  # the carry posted none


async def test_the_merge_watcher_carries(
    no_labels: _Convs,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("omnigent.runtime.get_conversation_store", lambda: no_labels)
    approve()
    posted: list[str] = []

    async def post(_sid: str, text: str) -> str:
        posted.append(text)
        return "posted"

    record = SimpleNamespace(repo=REPO, number=5)
    with respx.mock as mock:
        compares(mock, ahead())
        mock.get(f"{GH}/repos/{REPO}/pulls/5").respond(200, json=at())
        await merge_watch._observe_git_mode(record, at(), post, time.time() + 1, True)
    assert held()["head"] == NEW_SHA and not posted
    closed = at(THIRD, state="closed")
    await merge_watch._observe_git_mode(record, closed, post, time.time() + 2)
    assert held() is None and len(posted) == 1


async def test_a_refused_press_on_an_older_head_carries(
    client: httpx.AsyncClient,
    notes: list[tuple[str, str]],  # noqa: F811
) -> None:
    sid = await _session(client, "Lead")
    _scan({sid: [URL]})
    card_id = await _filed(sid)
    yes = (f"/v1/ae/prs/{REPO}/5/yes", {"sha": SHA, "session_id": sid})
    for path, body in ((f"/v1/ae/cards/{card_id}/approve-look", {"sha": SHA}), yes):
        approve(now=time.time() - 60)
        with respx.mock(assert_all_called=False) as mock:
            mock.get(f"{GH}/repos/{REPO}/pulls/5").respond(200, json=at())
            compares(mock, ahead())
            moved = await client.post(path, json=body, headers=BROWSER)
        assert moved.status_code == 409, moved.text
        assert moved.json()["error"]["code"] == prs.CODE_HEAD_MOVED
        assert (held()["head"], held()["seen"]) == (NEW_SHA, SHA)
    assert notes == []
    assert get_conversation_store().get_conversation(sid) is not None


@pytest.fixture
async def gate(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    notes: list[tuple[str, str]],  # noqa: F811
) -> Any:
    """``(read, file_card)``: a chat that tracks the pull request, the gate's read with GitHub
    answering one pull request (a status code: GitHub fails), and a new look card filed."""
    monkeypatch.setattr(git_mode_pulls, "CACHE_S", 30.0)
    sid = await _session(client, "Lead")
    _scan({sid: [URL]})

    def github(mock: respx.MockRouter, answer: Any) -> Any:
        route = mock.get(f"{GH}/repos/{REPO}/pulls/5")
        compares(mock, ahead())
        return route.respond(answer if isinstance(answer, int) else 200, json=answer)

    async def read(answer: Any) -> tuple[bool, int]:
        with respx.mock(assert_all_called=False) as mock:
            route = github(mock, answer)
            return (await _read(client))["look_approved"], route.call_count

    async def file_card() -> None:
        tracked = {"url": URL, "relationship": "attached", "source": "user"}
        with respx.mock(assert_all_called=False) as mock:
            github(mock, at())
            mock.get(f"{SELF}/v1/sessions/{sid}/resources/github").respond(
                200,
                json={"object": "session.github.info", "tracking_available": True}
                | {"prs": [tracked]},
            )
            filed = await client.post(
                f"/v1/ae/sessions/{sid}/cards", json=_look(NEW_SHA), headers=BROWSER
            )
        assert filed.status_code == 200, filed.text

    return read, file_card


async def test_a_label_added_after_the_carry_reaches_the_gate_at_once(
    gate: Any,
    notes: list[tuple[str, str]],  # noqa: F811
) -> None:
    read, _file_card = gate
    approve()
    assert await read(at()) == (True, 1)
    # The cached read has no label yet, so the gate asks GitHub again and finds it.
    assert await read(at(labels=LABELLED)) == (False, 1)
    assert held() is None and notes == [("s", continuation.look_withdrawn_text(URL))]
    # The owner then approves that head with the label on it: this answers the label.
    approve(sha=NEW_SHA)
    git_mode_pulls.reset()
    assert await read(at(labels=LABELLED)) == (True, 1)


async def test_the_gate_reads_github_for_each_answer_on_a_carried_look_only(
    gate: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    read, _file_card = gate
    approve()
    assert await read(at(SHA)) == (True, 1)
    assert await read(at(SHA)) == (True, 0)  # the owner's own approval: the cached read will do
    git_mode_pulls.remember(URL, at())  # the watcher saw the push
    assert await read(at()) == (True, 1)
    assert await read(at()) == (True, 1)
    # Without a read of its own the gate says no and keeps the approval.
    with monkeypatch.context() as patched:
        patched.setattr(git_mode_pulls, "MISS_BUDGET", 0)
        assert await read(at()) == (False, 0)
    assert await read(at()) == (True, 1)
    assert (await read(500))[0] is False
    assert held()["seen"] == SHA


async def test_a_gate_read_older_than_the_request_or_the_carry_does_not_answer(
    no_labels: _Convs,  # noqa: F811
) -> None:
    approve(now=100.0)
    see(NEW_SHA, 200.0, git_mode.LookProof(URL, SHA, NEW_SHA))

    def answered(observed_at: float | None, **kw: Any) -> str | None:
        return git_mode.gate_read(
            git_mode.shared_state(),
            no_labels,
            URL,
            "open",
            NEW_SHA,
            now=300.0,
            observed_at=observed_at,
            **kw,
        ).approved_head

    assert answered(300.0, asked_at=300.0) == NEW_SHA
    assert answered(300.0, asked_at=301.0) is None
    assert answered(199.0, asked_at=198.0) is None
    assert answered(None, asked_at=198.0) is None
    assert answered(300.0) is None
    assert held()["head"] == NEW_SHA


async def test_a_new_look_card_ends_a_carried_look_at_the_same_head(
    gate: Any,
    notes: list[tuple[str, str]],  # noqa: F811
) -> None:
    read, file_card = gate
    approve()
    assert await read(at()) == (True, 1)
    await file_card()
    assert held() is None and notes == [("s", continuation.look_withdrawn_text(URL))]
    assert (await read(at()))[0] is False
    approve(sha=NEW_SHA)  # the owner's answer on that card
    assert (await read(at()))[0] is True
    await file_card()  # one they gave on this very head stays, as before
    assert held()["head"] == NEW_SHA


async def test_the_merge_watcher_voids_a_carried_look_on_a_label(
    no_labels: _Convs,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("omnigent.runtime.get_conversation_store", lambda: no_labels)
    posted: list[str] = []

    async def post(_sid: str, text: str) -> str:
        posted.append(text)
        return "posted"

    approve(now=100.0)
    see(NEW_SHA, 200.0, git_mode.LookProof(URL, SHA, NEW_SHA))
    record = SimpleNamespace(repo=REPO, number=5)
    await merge_watch._observe_git_mode(record, at(labels=LABELLED), post, 300.0, True)
    assert held() is None and posted == [continuation.look_withdrawn_text(URL)]
