"""The owner's "Merge for me" yes in the Git mode store (2026-12-11): one record per pull
request, bound to one head, by one user, gone after a day or on any void."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from ae_omni_policies import continuation, git_mode

URL = "https://github.com/acme/widgets/pull/5"
SHA = "a" * 40
NEW_SHA = "b" * 40


@pytest.fixture()
def state(tmp_path: Path) -> git_mode.GitModeState:
    return git_mode.GitModeState(tmp_path / "modes.json")


def test_a_yes_is_stored_and_a_new_press_replaces_it(state: git_mode.GitModeState) -> None:
    git_mode.say_yes(state, URL, SHA, "owner", "s1", now=100.0)
    git_mode.say_yes(state, URL, NEW_SHA, "owner", "s2", now=200.0)
    held = git_mode.yes_of(state, URL, now=300.0)
    assert held is not None
    assert (held["head"], held["session"], held["at"]) == (NEW_SHA, "s2", 200.0)


def test_a_yes_lapses_after_a_day(state: git_mode.GitModeState) -> None:
    git_mode.say_yes(state, URL, SHA, "owner", "s1", now=100.0)
    assert git_mode.yes_of(state, URL, now=100.0 + git_mode.YES_KEEP_S - 1) is not None
    assert git_mode.yes_of(state, URL, now=100.0 + git_mode.YES_KEEP_S + 1) is None


def test_only_the_user_who_said_yes_can_take_it_back(state: git_mode.GitModeState) -> None:
    git_mode.say_yes(state, URL, SHA, "owner", "s1")
    with pytest.raises(PermissionError):
        git_mode.take_back(state, URL, "someone-else")
    assert git_mode.yes_of(state, URL) is not None
    assert git_mode.take_back(state, URL, "owner") is not None
    assert git_mode.yes_of(state, URL) is None
    assert git_mode.take_back(state, URL, "owner") is None  # safe to repeat


def test_covers_look_writes_the_look_approval_and_taking_back_removes_it(
    state: git_mode.GitModeState,
) -> None:
    git_mode.say_yes(state, URL, SHA, "owner", "s1", covers_look=True)
    with state.locked() as data:
        assert data["approvals"][URL]["card"] == git_mode.MERGE_FOR_ME_CARD
        assert data["approvals"][URL]["head"] == SHA
    git_mode.take_back(state, URL, "owner")
    with state.locked() as data:
        assert URL not in data["approvals"]


def test_taking_back_leaves_a_look_cards_own_approval(state: git_mode.GitModeState) -> None:
    git_mode.approve_look(state, URL, SHA, "owner", "card-1", session="s1")
    git_mode.say_yes(state, URL, SHA, "owner", "s1", covers_look=True)
    git_mode.take_back(state, URL, "owner")
    with state.locked() as data:
        assert data["approvals"][URL]["card"] == "card-1"


def test_another_head_voids_the_yes_for_good(state: git_mode.GitModeState) -> None:
    git_mode.say_yes(state, URL, SHA, "owner", "s1", now=100.0, covers_look=True)
    gone: dict[str, dict] = {}
    git_mode.observe(state, URL, NEW_SHA, "open", observed_at=200.0, yes_out=gone)
    assert gone[URL]["head"] == SHA
    # A force-push back to the same head does not revive it.
    git_mode.observe(state, URL, SHA, "open", observed_at=300.0)
    assert git_mode.yes_of(state, URL) is None
    with state.locked() as data:
        assert URL not in data["approvals"]


def test_a_read_older_than_the_press_does_not_void_it(state: git_mode.GitModeState) -> None:
    git_mode.say_yes(state, URL, SHA, "owner", "s1", now=200.0)
    git_mode.observe(state, URL, NEW_SHA, "open", observed_at=100.0)
    assert git_mode.yes_of(state, URL, now=300.0) is not None


@pytest.mark.parametrize("pull_state", ["closed", "merged"])
def test_a_closed_or_merged_pull_request_drops_the_yes(
    state: git_mode.GitModeState, pull_state: str
) -> None:
    git_mode.say_yes(state, URL, SHA, "owner", "s1", now=100.0)
    git_mode.observe(state, URL, SHA, pull_state, observed_at=200.0)
    assert git_mode.yes_of(state, URL) is None


def test_void_yes_leaves_a_newer_press(state: git_mode.GitModeState) -> None:
    git_mode.say_yes(state, URL, SHA, "owner", "s1", now=200.0)
    assert git_mode.void_yes(state, URL, 100.0) is None
    assert git_mode.yes_of(state, URL, now=300.0) is not None
    assert git_mode.void_yes(state, URL, 200.0) is not None
    assert git_mode.yes_of(state, URL, now=300.0) is None


def test_the_yes_notes_are_server_notes_an_agent_cannot_send() -> None:
    for text in (
        continuation.owner_yes_text(URL, SHA),
        continuation.owner_yes_taken_back_text(URL),
        continuation.owner_yes_withdrawn_text(URL),
    ):
        assert text.startswith(continuation.SERVER_NOTE_PREFIX)
        assert continuation.is_system_continuation(text)


@pytest.mark.parametrize(
    "label", ["Merge for me", "merge  FOR me please", "Looks good, merge for me"]
)
def test_an_agents_card_cannot_offer_the_merge_for_me_button(label: str) -> None:
    from ae_omni_policies import cards

    with pytest.raises(cards.CardInvalid, match="Merge for me"):
        cards._clean_card(
            kind="decide", text="Ship it?", choices=["Wait", label], pictures=None, message_id=None
        )


def _view(*steps: dict) -> dict:
    return {"asks": [{"id": "a1", "at": 10.0, "checkpoints": list(steps)}]}


def _step(cid: str, **extra: object) -> dict:
    return {
        "id": cid,
        "ask": "a1",
        "name": f"step {cid}",
        "kind": "wait",
        "owner": "pr:acme/widgets#5",
        "state": "waiting",
    } | extra


def test_pr_merge_steps_lists_open_reachable_pull_request_waits_only() -> None:
    from ae_omni_policies import progress

    view = _view(
        _step("open", waiting_since=30.0),
        _step("done", state="done"),
        _step("blocked", after=["first"]),
        {
            "id": "first",
            "ask": "a1",
            "name": "x",
            "kind": "task",
            "owner": "lead",
            "state": "doing",
        },
        _step("user", owner="user"),
        _step("task", kind="task"),
        _step("unasked", unasked=True),
    )
    found = progress.pr_merge_steps(view)
    assert [(s["id"], s["pr"], s["at"]) for s in found] == [("open", "acme/widgets#5", 30.0)]


@pytest.fixture()
def facts_world(
    monkeypatch: pytest.MonkeyPatch, state: git_mode.GitModeState
) -> Iterator[dict[str, object]]:
    from ae_omni_policies import github, prs
    from ae_omni_policies import router as router_module

    world: dict[str, object] = {"floor": ({"lead": "ask"}, {})}
    monkeypatch.setattr(git_mode, "shared_state", lambda: state)
    monkeypatch.setattr(git_mode, "policy_covers", lambda url: "acme/" in url)
    monkeypatch.setattr(git_mode, "floor_of", lambda _s, _st, _u: world["floor"])
    # No chat of these names: neither is busy.
    store = type("Store", (), {"get_conversation": staticmethod(lambda _sid: None)})()
    monkeypatch.setattr(router_module, "get_conversation_store", lambda: store)
    monkeypatch.setattr(prs, "review_recorded_head", lambda *_a: world.get("reviewed"))
    monkeypatch.setattr(git_mode, "look_policy", lambda _repo: world.get("policy"))
    monkeypatch.setattr(
        prs, "needs_look", lambda _s, _r, _n, _h, policy: world.get("look") if policy else None
    )
    prs.reset_cache()
    card = {
        "title": "Server title",
        "head_sha": SHA,
        "state": "open",
        "draft": False,
        "ci": {"passing": 5, "total": 5},
    }
    prs._cards[("acme/widgets", 5)] = (time.monotonic(), card)
    world["settings"] = github.GitHubSettings(token="t")
    yield world
    prs.reset_cache()


async def test_the_step_facts_come_from_the_server_and_need_ask_and_tracking(
    facts_world: dict, state: git_mode.GitModeState
) -> None:
    from ae_omni_policies import router as router_module

    facts = router_module._pr_step_facts
    settings = facts_world["settings"]
    got = await facts(settings, "acme/widgets#5", {"chat", "lead"})
    assert got is not None
    assert (got["title"], got["head"], got["checks_passed"], got["checks_total"]) == (
        "Server title",
        SHA,
        5,
        5,
    )
    assert got["yes"] is None and got["look_approved"] is False
    assert got["review_recorded"] is False
    assert got["needs_look"] is None  # no readable policy: the button offers only the plain press
    facts_world["policy"], facts_world["look"] = ("web/**",), True
    assert (await facts(settings, "acme/widgets#5", {"chat", "lead"}))["needs_look"] is True
    facts_world["reviewed"] = SHA
    git_mode.say_yes(state, URL, SHA, "owner", "chat", covers_look=True)
    got = await facts(settings, "acme/widgets#5", {"chat", "lead"})
    assert got["yes"]["head"] == SHA and got["yes"]["covers_look"] is True
    assert got["look_approved"] is True and got["review_recorded"] is True
    # Not this chat's pull request, not Ask, outside the policy, or not a pull request: no item.
    assert await facts(settings, "acme/widgets#5", {"other"}) is None
    facts_world["floor"] = ({"lead": "ready"}, {})
    assert await facts(settings, "acme/widgets#5", {"lead"}) is None
    assert await facts(settings, "elsewhere/widgets#5", {"lead"}) is None
    assert await facts(settings, "not a pull request", {"lead"}) is None


def _record(head: str, reviewers: int = 2, high: int = 0, medium: int = 0) -> str:
    return (
        f"<!-- ae-review head={head} reviewers={reviewers} open_high={high} "
        f"open_medium={medium} -->"
    )


def test_the_review_fact_follows_ae_merges_own_rule() -> None:
    """Review rounds 1 and 2: ae-merge's gate 7. Only the accepted account's comments that
    start with the marker, the newest by created_at, its first line matched whole."""
    from ae_omni_policies import prs

    owner = {"login": "Gatekeeper"}
    author = "gatekeeper"

    def row(body: str, at: str = "2026-12-11T10:00:00Z", who: dict = owner) -> dict:
        return {"user": who, "body": body, "created_at": at}

    passing = row(_record(SHA) + "\nTwo reviewers, nothing open.")
    assert prs.passing_review_head([passing], author) == SHA
    assert prs.passing_review_head([passing], "") is None
    assert prs.passing_review_head([row(_record(SHA), who={"login": "agent"})], author) is None
    assert prs.passing_review_head([row(_record(SHA, reviewers=1))], author) is None
    assert prs.passing_review_head([row(_record(SHA, high=1))], author) is None
    assert prs.passing_review_head([row(_record(SHA, medium=2))], author) is None
    later = "2026-12-11T11:00:00Z"
    # The newest record decides, whatever the list order: a newer failing one refuses.
    assert prs.passing_review_head([row(_record(SHA, high=1), later), passing], author) is None
    # A newer malformed record refuses too (the gate would not read the older one).
    malformed = row("<!-- ae-review head=" + SHA + " reviewers=two -->", later)
    assert prs.passing_review_head([passing, malformed], author) is None
    # A marker quoted inside another comment, or past the first line, is not a record.
    quoted = row("As the gate reads it: " + _record(NEW_SHA), later)
    assert prs.passing_review_head([passing, quoted], author) == SHA
    second_line = row("Summary\n" + _record(NEW_SHA), later)
    assert prs.passing_review_head([second_line], author) is None


async def test_a_failed_review_read_is_not_retried_until_the_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review round 1: a failing GitHub read waits the TTL instead of running on every poll."""
    import asyncio

    from ae_omni_policies import github, prs

    prs.reset_cache()
    tries = 0

    class Broken:
        def __init__(self, _settings: object) -> None:
            pass

        async def __aenter__(self) -> Broken:
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def issue_comments(self, _repo: str, _n: int) -> list:
            nonlocal tries
            tries += 1
            raise github.GitHubError("boom")

    monkeypatch.setattr(github, "GitHubClient", Broken)
    settings = github.GitHubSettings(token="t")
    for _ in range(3):
        assert prs.review_recorded_head(settings, "acme/widgets", 5) is None
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    assert tries == 1
    prs.reset_cache()


async def test_the_progress_count_and_the_waiting_list_agree_on_each_git_mode(
    facts_world: dict, state: git_mode.GitModeState, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import progress
    from ae_omni_policies import router as router_module

    settings = facts_world["settings"]
    chats = {"chat", "lead"}
    body = progress.ProgressPost.model_validate(
        {
            "asks": [{"id": "a1", "title": "T"}],
            "checkpoints": [
                {
                    "id": "m",
                    "ask": "a1",
                    "name": "Merge",
                    "kind": "wait",
                    "owner": "pr:acme/widgets#5",
                    "state": "next",
                    "after": [],
                }
            ],
        }
    )

    async def both() -> tuple[int, list[str]]:
        url = await router_module._merge_on_owner("acme/widgets#5", chats)
        merges = frozenset({"acme/widgets#5"}) if url else frozenset()
        facts = progress.Facts(questions=progress.Questions(merges=merges))
        record = progress.write_record(progress.shared_state(), "chat", body, facts, 1_000_000.0)
        view = progress.reconcile(record, facts, 1_000_000.0)
        listed = await router_module._pr_step_facts(settings, "acme/widgets#5", chats)
        steps = [s["pr"] for s in progress.pr_merge_steps(view)]
        return view["counts"]["on_you"], steps if listed else []

    assert await both() == (1, ["acme/widgets#5"])  # Ask me to merge
    facts_world["floor"] = ({"lead": "ready"}, {})  # Merge when ready
    assert await both() == (0, [])
    facts_world["floor"] = ({"lead": "ask"}, {})

    def down(*_a: object) -> None:
        raise git_mode.StoreError("unreadable")

    monkeypatch.setattr(git_mode, "floor_of", down)
    with pytest.raises(git_mode.StoreError):
        await router_module._merge_on_owner("acme/widgets#5", chats)
    assert await router_module._pr_step_facts(settings, "acme/widgets#5", chats) is None


async def test_live_facts_leave_merges_unset_when_the_store_fails(
    facts_world: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import progress
    from ae_omni_policies import router as router_module

    body = progress.ProgressPost.model_validate(
        {
            "asks": [{"id": "a1", "title": "T"}],
            "checkpoints": [
                {
                    "id": "m",
                    "ask": "a1",
                    "name": "Merge",
                    "kind": "wait",
                    "owner": "pr:acme/widgets#5",
                    "state": "next",
                    "after": [],
                }
            ],
        }
    )
    progress.write_record(progress.shared_state(), "chat", body, progress.Facts(), 1.0)

    async def no_sizes(_user: object) -> dict[str, int]:
        return {}

    async def mode(_sid: str) -> object:
        return type("R", (), {"lead_id": "lead"})()

    monkeypatch.setattr(router_module, "_learned_sizes", no_sizes)
    monkeypatch.setattr(router_module, "_git_mode_of", mode)
    monkeypatch.setattr(progress, "open_questions", lambda _sid: progress.Questions())
    got = await router_module._live_facts(
        progress.Facts(), "chat", None, progress.read_record(progress.shared_state(), "chat")
    )
    assert got.questions is not None and got.questions.merges == frozenset({"acme/widgets#5"})
    facts_world["floor"] = ({"lead": "ready"}, {})
    got = await router_module._live_facts(
        progress.Facts(), "chat", None, progress.read_record(progress.shared_state(), "chat")
    )
    assert got.questions.merges == frozenset()

    def down(*_a: object) -> None:
        raise git_mode.StoreError("unreadable")

    monkeypatch.setattr(git_mode, "floor_of", down)
    got = await router_module._live_facts(
        progress.Facts(), "chat", None, progress.read_record(progress.shared_state(), "chat")
    )
    assert got.questions.merges is None


def _merge_body(*owners: tuple[str, str, str]) -> object:
    from ae_omni_policies import progress

    return progress.ProgressPost.model_validate(
        {
            "asks": [{"id": "a1", "title": "T"}],
            "checkpoints": [
                {
                    "id": cid,
                    "ask": "a1",
                    "name": cid,
                    "kind": kind,
                    "owner": owner,
                    "state": state,
                    "after": [],
                }
                for cid, owner, kind, state in (
                    (f"s{i}", o, k, s) for i, (o, k, s) in enumerate(owners)
                )
            ],
        }
    )


@pytest.fixture()
def reads(facts_world: dict, monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    from ae_omni_policies import progress
    from ae_omni_policies import router as router_module

    count = {"mode": 0, "floor": 0}

    async def no_sizes(_user: object) -> dict[str, int]:
        return {}

    async def mode(_sid: str) -> object:
        count["mode"] += 1
        return type("R", (), {"lead_id": "lead"})()

    real_floor = git_mode.floor_of

    def floor(*a: object) -> object:
        count["floor"] += 1
        return real_floor(*a)

    monkeypatch.setattr(router_module, "_learned_sizes", no_sizes)
    monkeypatch.setattr(router_module, "_git_mode_of", mode)
    monkeypatch.setattr(git_mode, "floor_of", floor)
    monkeypatch.setattr(progress, "open_questions", lambda _sid: progress.Questions())
    return count


async def test_only_open_pull_request_waits_are_read(reads: dict[str, int]) -> None:
    from ae_omni_policies import progress
    from ae_omni_policies import router as router_module

    done = _merge_body(*[(f"pr:acme/widgets#{n}", "wait", "done") for n in range(1, 61)])
    dropped_and_builds = _merge_body(
        ("pr:acme/widgets#7", "wait", "dropped"), ("pr:acme/widgets#8", "build", "next")
    )
    for body in (done, dropped_and_builds):
        record = progress.write_record(
            progress.shared_state(), "chat", body, progress.Facts(), 1.0
        )
        got = await router_module._live_facts(progress.Facts(), "chat", None, record)
        assert got.questions.merges == frozenset()
    assert reads == {"mode": 0, "floor": 0}
    three = _merge_body(*[(f"pr:acme/widgets#{n}", "wait", "next") for n in (5, 6, 7)])
    record = progress.write_record(progress.shared_state(), "chat", three, progress.Facts(), 1.0)
    got = await router_module._live_facts(progress.Facts(), "chat", None, record)
    assert got.questions.merges == frozenset({f"acme/widgets#{n}" for n in (5, 6, 7)})
    assert reads["mode"] == 1 and reads["floor"] == 3


async def test_live_facts_count_the_steps_of_the_write_itself(
    reads: dict[str, int], facts_world: dict
) -> None:
    from ae_omni_policies import progress
    from ae_omni_policies import router as router_module

    got = await router_module._live_facts(
        progress.Facts(), "chat", None, None, ["pr:acme/widgets#5", "pr:elsewhere/x#1"]
    )
    assert got.questions.merges == frozenset({"acme/widgets#5"})


async def test_post_progress_passes_the_owners_it_writes(
    reads: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import progress
    from ae_omni_policies import router as router_module

    async def conv(_sid: str) -> object:
        return object()

    async def yes(*_a: object) -> bool:
        return True

    async def owner(*_a: object) -> str:
        return "me"

    monkeypatch.setattr(router_module, "_conversation", conv)
    monkeypatch.setattr(router_module, "_may_write_session", yes)
    monkeypatch.setattr(router_module, "_progress_owner", owner)
    monkeypatch.setattr(router_module, "_gather_progress", lambda *_a, **_k: progress.Facts())
    body = _merge_body(("pr:acme/widgets#5", "wait", "next"), ("pr:elsewhere/x#1", "wait", "next"))
    view = await router_module.post_progress("chat", body, None)
    assert view["counts"]["on_you"] == 1  # acme asks, elsewhere is outside the policy: quiet


async def test_the_strictest_of_two_leads_applies_in_the_list_and_the_count(
    reads: dict[str, int], facts_world: dict
) -> None:
    from ae_omni_policies import router as router_module

    settings = facts_world["settings"]
    facts_world["floor"] = ({"lead": "ask"}, {"other": "ready"})
    chats = {"chat", "lead"}
    assert await router_module._pr_step_facts(settings, "acme/widgets#5", chats) is not None
    assert await router_module._merge_on_owner("acme/widgets#5", chats) is not None
    facts_world["floor"] = ({"lead": "ready"}, {"other": "ask"})
    assert await router_module._pr_step_facts(settings, "acme/widgets#5", {"other"}) is not None
    facts_world["floor"] = ({"lead": "ready"}, {"other": "main"})
    assert await router_module._pr_step_facts(settings, "acme/widgets#5", chats) is None
    assert await router_module._merge_on_owner("acme/widgets#5", chats) is None


async def test_a_draft_pull_requests_wait_is_listed_but_on_no_one(merging_world: dict) -> None:
    from ae_omni_policies import progress, prs
    from ae_omni_policies import router as router_module

    prs._cards[("acme/widgets", 5)][1]["draft"] = True
    record = progress.write_record(
        progress.shared_state(),
        "chat",
        _merge_body(("pr:acme/widgets#5", "wait", "next")),
        progress.Facts(),
        1.0,
    )
    got = await router_module._live_facts(progress.Facts(), "chat", None, record)
    view = progress.reconcile(record, got, 1.0)
    assert view["counts"]["on_you"] == 0  # nobody can press on a draft (2026-12-22)
    assert [s["getting_ready"] for s in progress.pr_merge_steps(view)] == [True]
    listed = await router_module._pr_step_facts(
        merging_world["settings"], "acme/widgets#5", {"chat", "lead"}
    )
    assert listed is not None and listed["draft"] is True


async def test_any_failure_reading_the_merges_counts_every_wait(
    reads: dict[str, int], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from ae_omni_policies import progress
    from ae_omni_policies import router as router_module

    def boom(*_a: object) -> None:
        raise ValueError("not a store error")

    monkeypatch.setattr(git_mode, "floor_of", boom)
    record = progress.write_record(
        progress.shared_state(),
        "chat",
        _merge_body(("pr:acme/widgets#5", "wait", "next")),
        progress.Facts(),
        1.0,
    )
    got = await router_module._live_facts(progress.Facts(), "chat", None, record)
    assert got.questions.merges is None
    assert sum("merge waits" in r.getMessage() for r in caplog.records) == 1


# ── a yes at the head merges on its own: off the owner (2026-12-14) ─────────


@pytest.fixture()
def merging_world(
    reads: dict[str, int], facts_world: dict, monkeypatch: pytest.MonkeyPatch
) -> dict[str, object]:
    from ae_omni_policies import github

    monkeypatch.setattr(github.GitHubSettings, "from_env", lambda: facts_world["settings"])
    return facts_world


async def _merge_view(now: float = 1.0) -> tuple[object, dict]:
    from ae_omni_policies import progress
    from ae_omni_policies import router as router_module

    record = progress.write_record(
        progress.shared_state(),
        "chat",
        _merge_body(("pr:acme/widgets#5", "wait", "next")),
        progress.Facts(),
        now,
    )
    got = await router_module._live_facts(progress.Facts(), "chat", None, record)
    return got, progress.reconcile(record, got, now)


async def test_a_yes_at_the_head_takes_the_merge_wait_off_the_owner(
    merging_world: dict, state: git_mode.GitModeState
) -> None:
    from ae_omni_policies import progress, prs

    # The card's head in capitals: the compare ignores case.
    prs._cards[("acme/widgets", 5)][1]["head_sha"] = SHA.upper()
    git_mode.say_yes(state, URL, SHA, "owner", "chat")
    got, view = await _merge_view()
    assert got.questions.merges == frozenset()
    assert got.questions.merging == frozenset({"acme/widgets#5"})
    counts = view["counts"]
    assert (counts["on_you"], counts["merging"], counts["waiting"], counts["left"]) == (0, 1, 0, 1)
    assert view["on_you_after"] == 0
    [step] = view["asks"][0]["checkpoints"]
    assert step["merging"] is True and step["waiting_since"] is None
    assert not view["asks"][0]["waits_on_you"]
    # Still listed for the timeline's row, marked merging.
    [listed] = progress.pr_merge_steps(view)
    assert listed["merging"] is True and listed["pr"] == "acme/widgets#5"


@pytest.mark.parametrize("case", ["no yes", "old head", "unknown head", "no card"])
async def test_a_yes_not_at_the_head_still_counts_on_the_owner(
    merging_world: dict,
    state: git_mode.GitModeState,
    case: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ae_omni_policies import look_merge, progress, prs

    monkeypatch.setattr(look_merge, "SETTLE_S", 0.0)  # past a push's settling time
    if case != "no yes":
        git_mode.say_yes(state, URL, SHA, "owner", "chat")
    if case == "old head":
        prs._cards[("acme/widgets", 5)][1]["head_sha"] = NEW_SHA
    elif case == "unknown head":
        prs._cards[("acme/widgets", 5)][1]["head_sha"] = None
    elif case == "no card":
        prs._cards.pop(("acme/widgets", 5))
    got, view = await _merge_view()
    assert got.questions.merges == frozenset({"acme/widgets#5"})
    assert got.questions.merging == frozenset()
    assert (view["counts"]["on_you"], view["counts"]["merging"]) == (1, 0)
    [step] = view["asks"][0]["checkpoints"]
    assert "merging" not in step
    assert [s["merging"] for s in progress.pr_merge_steps(view)] == [False]


async def test_a_store_failure_reading_the_yes_counts_the_wait(
    merging_world: dict, state: git_mode.GitModeState, monkeypatch: pytest.MonkeyPatch
) -> None:
    git_mode.say_yes(state, URL, SHA, "owner", "chat")

    def down(*_a: object, **_k: object) -> None:
        raise git_mode.StoreError("unreadable")

    monkeypatch.setattr(git_mode, "yes_of", down)
    got, view = await _merge_view()
    assert got.questions.merges is None and got.questions.merging == frozenset()
    assert (view["counts"]["on_you"], view["counts"]["merging"]) == (1, 0)


async def test_a_yes_at_the_head_is_merging_with_an_open_card_linked(
    merging_world: dict, state: git_mode.GitModeState
) -> None:
    """A merge wait the lead filed a card for still merges on its own once the yes is in."""
    from dataclasses import replace

    from ae_omni_policies import progress
    from ae_omni_policies import router as router_module

    git_mode.say_yes(state, URL, SHA, "owner", "chat")
    body = _merge_body(("pr:acme/widgets#5", "wait", "next"))
    body.checkpoints[0].card_id = "card_merge"
    record = progress.write_record(progress.shared_state(), "chat", body, progress.Facts(), 1.0)
    got = await router_module._live_facts(progress.Facts(), "chat", None, record)
    got = replace(got, questions=replace(got.questions, cards={"card_merge": 1.0}))
    view = progress.reconcile(record, got, 1.0)
    counts = view["counts"]
    assert (counts["on_you"], counts["merging"], counts["waiting"]) == (0, 1, 0)
    [step] = view["asks"][0]["checkpoints"]
    assert step["merging"] is True


@pytest.mark.parametrize("with_build", [True, False], ids=["with a build", "deploy only"])
async def test_machine_work_behind_a_merging_wait_is_unknown_not_behind_the_owner(
    merging_world: dict, state: git_mode.GitModeState, with_build: bool
) -> None:
    """Steps after a merge that merges on its own are no one's to act on, but they have no end
    before the merge: they count as unknown, never as behind the owner, and the finish is a
    lower bound, so the page never says the machine work is done while they wait."""
    from ae_omni_policies import progress
    from ae_omni_policies import router as router_module

    def step(cid: str, name: str, kind: str, owner: str, **more: object) -> dict:
        return {
            "id": cid,
            "ask": "a1",
            "name": name,
            "kind": kind,
            "owner": owner,
            "state": "next",
            **more,
        }

    git_mode.say_yes(state, URL, SHA, "owner", "chat")
    steps = [
        step("m", "Merge", "wait", "pr:acme/widgets#5", after=[]),
        step("d", "Deploy", "build", "lead", size_min=10, after=["m"]),
    ]
    if with_build:
        steps.append(step("b", "Build", "build", "lead", size_min=20, after=[]))
    body = progress.ProgressPost.model_validate(
        {"asks": [{"id": "a1", "title": "T"}], "checkpoints": steps}
    )
    record = progress.write_record(progress.shared_state(), "chat", body, progress.Facts(), 1.0)
    got = await router_module._live_facts(progress.Facts(), "chat", None, record)
    view = progress.reconcile(record, got, 1.0)
    assert view["counts"]["merging"] == 1
    assert view["counts"]["on_you"] == 0 and view["on_you_after"] == 0
    assert view["behind_you"] == 0
    assert view["machine_unknown"] == 1
    assert view["finish_basis"] == "lower_bound"
    assert view["machine_finish_at"] is None
    assert view["unknown_reason"] == "behind_merge"
    # Deploy has a size: it is never named as the step with no time.
    assert view["unknown_step"] is None


@pytest.mark.parametrize(("change", "on_you"), [({"draft": True}, 0), ({"state": "closed"}, 1)])
async def test_a_yes_on_a_draft_or_closed_pull_request_is_not_merging(
    merging_world: dict, state: git_mode.GitModeState, change: dict, on_you: int
) -> None:
    from ae_omni_policies import prs

    git_mode.say_yes(state, URL, SHA, "owner", "chat")
    prs._cards[("acme/widgets", 5)][1].update(change)
    got, view = await _merge_view()
    assert got.questions.merging == frozenset()
    assert (view["counts"]["on_you"], view["counts"]["merging"]) == (on_you, 0)


def test_the_listed_yes_ignores_case_in_the_head() -> None:
    from ae_omni_policies import router as router_module

    assert router_module._same_head(SHA.upper(), SHA)
    assert not router_module._same_head(SHA, NEW_SHA)
    assert not router_module._same_head("", "")
    assert not router_module._same_head(None, SHA)
