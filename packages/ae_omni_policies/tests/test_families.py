"""``families.py``: the resolver, the fold, and ``GET /v1/ae/your-move/families``."""

from __future__ import annotations

import random
import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from omnigent.runtime import get_conversation_store, pending_elicitations
from omnigent.server import ae_family_prompts
from tests.server.helpers import create_test_session

from ae_omni_policies import families, labels, sessions, your_move
from ae_omni_policies.families import CHILD, ORPHAN, SOLO, FamilyOutcome, Resolver

OWNER = {"X-Forwarded-Email": "owner@example.com"}
MEMBER = {"X-Forwarded-Email": "member@example.com"}


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    your_move.reset_cache()
    pending_elicitations.reset_for_tests()
    yield
    pending_elicitations.reset_for_tests()


async def _new(client: httpx.AsyncClient, title: str, lead: str | None = None, **seed: str) -> str:
    """A session with ``ae.status`` and friends from *seed* (``status=``, ``gate=``)."""
    wanted = {f"ae.{key}": value for key, value in seed.items()}
    if lead is not None:
        wanted[labels.ORCH] = lead
    return (await create_test_session(client, title=title, labels=wanted))["id"]


def _resolve(*ids: str, viewer: str | None = None, permissions: Any = None) -> dict[str, Any]:
    store = get_conversation_store()
    rows = [store.get_conversation(i) for i in ids]
    resolver = Resolver(rows, store, viewer, permissions)
    return {row.id: resolver.lead_of(row) for row in rows}


def _fail(session_id: str) -> None:
    get_conversation_store().set_session_live_status(session_id, "failed")


async def _read(client: httpx.AsyncClient, **headers: str) -> dict[str, Any]:
    response = await client.get("/v1/ae/your-move/families", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def _folded(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    body = await _read(client)
    return families.fold_waiting(body["sessions"]["items"], body["families"])


def _prompt(session_id: str, elicitation_id: str = "elicit_1") -> None:
    """A pop-up on *session_id*, published and mirrored the way upstream does it."""
    from omnigent.runtime import session_stream

    event = {
        "type": "response.elicitation_request",
        "elicitation_id": elicitation_id,
        "params": {"message": "Which one?"},
    }
    session_stream.publish(session_id, event)
    mirrored = {**event, "params": {**event["params"], "target_session_id": session_id}}
    ae_family_prompts.publish_request(get_conversation_store(), session_id, mirrored)
    store = get_conversation_store()
    for sid in (session_id, *pending_elicitations.pending_session_ids()):
        store.set_pending_elicitation_count(sid, pending_elicitations.count_for(sid))


# ── the resolver ────────────────────────────────────────────────────────


async def test_children_and_grandchildren_fold_to_the_top(client: httpx.AsyncClient) -> None:
    lead = await _new(client, "Lead")
    child = await _new(client, "Child", lead)
    grand = await _new(client, "Grandchild", child)
    found = _resolve(lead, child, grand)
    assert found[lead] == FamilyOutcome(SOLO, lead)
    assert found[child] == found[grand] == FamilyOutcome(CHILD, lead)


async def test_a_conv_prefixed_label_names_the_same_family(client: httpx.AsyncClient) -> None:
    lead = await _new(client, "Lead")
    child = await _new(client, "Child", f"conv_{lead}")
    assert _resolve(lead, child)[child] == FamilyOutcome(CHILD, lead)


async def test_a_conv_prefix_does_not_hide_the_master_chat_or_a_self_name(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _new(client, "Master")
    started = await _new(client, "Started by the master", f"conv_{master}")
    selfish = await _new(client, "Names itself")
    get_conversation_store().set_labels(selfish, {labels.ORCH: f"conv_{selfish}"})
    monkeypatch.setattr("ae_omni_policies.master_chat.is_master", lambda sid: sid == master)
    found = _resolve(started, selfish)
    assert found[started] == FamilyOutcome(SOLO, started)
    assert found[selfish] == FamilyOutcome(SOLO, selfish)


async def test_a_lead_outside_the_listing_is_read_from_the_store(
    client: httpx.AsyncClient,
) -> None:
    lead = await _new(client, "Lead")
    child = await _new(client, "Child", lead)
    assert _resolve(child)[child] == FamilyOutcome(CHILD, lead)


async def test_a_missing_lead_leaves_an_orphan(client: httpx.AsyncClient) -> None:
    child = await _new(client, "Child", "0" * 32)
    grand = await _new(client, "Grandchild", child)
    found = _resolve(child, grand)
    assert found[child] == FamilyOutcome(ORPHAN, child, "missing")
    assert found[grand] == FamilyOutcome(ORPHAN, grand, "missing"), "never under an orphan"


async def test_an_archived_lead_leaves_orphans(client: httpx.AsyncClient) -> None:
    lead = await _new(client, "Lead")
    child = await _new(client, "Child", lead)
    grand = await _new(client, "Grandchild", child)
    get_conversation_store().update_conversation(lead, archived=True)
    found = _resolve(child, grand)
    assert found[child] == FamilyOutcome(ORPHAN, child, "archived")
    assert found[grand] == FamilyOutcome(ORPHAN, grand, "archived")


async def test_the_master_chat_leads_no_family_and_a_fork_stays_solo(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _new(client, "Master")
    started = await _new(client, "Started by the master", master)
    under = await _new(client, "Its helper", started)
    fork = await _new(client, "Fork", started)
    get_conversation_store().set_labels(fork, {"omnigent.fork.source_id": under})
    monkeypatch.setattr("ae_omni_policies.master_chat.is_master", lambda sid: sid == master)
    found = _resolve(started, under, fork)
    assert found[started] == FamilyOutcome(SOLO, started)
    assert found[under] == FamilyOutcome(CHILD, started)
    assert found[fork] == FamilyOutcome(SOLO, fork)


async def test_another_owners_lead_is_missing_and_so_is_one_the_viewer_cannot_read(
    client: httpx.AsyncClient, ae_permissions: set[str]
) -> None:
    client.headers.update(MEMBER)
    theirs = await _new(client, "Theirs")
    client.headers.update(OWNER)
    mine = await _new(client, "Mine, naming theirs", theirs)
    lead = await _new(client, "My lead")
    child = await _new(client, "My child", lead)
    assert _resolve(mine, theirs)[mine] == FamilyOutcome(ORPHAN, mine, "missing")
    # Unlisted and not owned by the viewer: unreadable, whoever owns the pair.
    assert _resolve(child, viewer="member@example.com")[child].kind == ORPHAN


# ── properties ──────────────────────────────────────────────────────────


def _fake(count: int, seed: int) -> tuple[list[Any], Any]:
    """Random ``ae.orch`` graphs: loops, self names, dead ids, archived rows, two owners."""
    rng = random.Random(seed)
    ids = [f"{n:032x}" for n in range(count)]
    rows = []
    for i in ids:
        target = rng.choice([None, None, "1", "f" * 32, *ids])
        rows.append(
            SimpleNamespace(
                id=i,
                labels={labels.ORCH: target} if target else {},
                parent_conversation_id=None,
                root_conversation_id=i,
                archived=rng.random() < 0.1,
            )
        )
    owners = {i: "other" if rng.random() < 0.1 else "me" for i in ids}
    by_id = {row.id: row for row in rows}
    store = SimpleNamespace(
        get_conversation=by_id.get, get_session_owner=lambda sid, owner_only: owners[sid]
    )
    return rows, store


def _chain(length: int) -> tuple[list[Any], Any]:
    rows, store = _fake(length, 0)
    for n, row in enumerate(rows):
        row.archived = False
        row.labels = {labels.ORCH: rows[n - 1].id} if n else {}
    store.get_session_owner = lambda sid, owner_only: "me"
    return rows, store


@pytest.mark.parametrize("seed", range(150))
def test_a_lead_leads_itself_and_every_row_is_in_exactly_one_family(seed: int) -> None:
    rows, store = _fake(24, seed)
    listed = [row for row in rows if not row.archived]
    resolver = Resolver(listed, store)
    keys = {}
    for row in listed:
        found = resolver.lead_of(row)
        lead = resolver.row(found.lead)
        assert resolver.lead_of(lead).lead == found.lead
        if found.kind == CHILD:
            assert resolver.lead_of(lead).kind == SOLO and not lead.archived
        else:
            assert found.lead == row.id
        keys[row.id] = found.lead
    items = [{"id": i, "lead": k, "outcome": CHILD if i != k else SOLO} for i, k in keys.items()]
    grouped = [m["id"] for group in families._grouped(items).values() for m in group]
    assert sorted(grouped) == sorted(keys)


def test_a_loop_makes_every_member_and_hanger_on_an_orphan() -> None:
    rows, store = _chain(4)
    rows[0].labels = {labels.ORCH: rows[1].id}  # 0 and 1 name each other; 2 and 3 hang on
    resolver = Resolver(rows, store)
    assert [resolver.lead_of(row) for row in rows] == [
        FamilyOutcome(ORPHAN, row.id, "missing") for row in rows
    ]


def test_a_chain_past_the_depth_cap_folds_nothing() -> None:
    at_cap, store = _chain(sessions.FAMILY_DEPTH + 1)
    resolver = Resolver(at_cap, store)
    assert {resolver.lead_of(row).lead for row in at_cap} == {at_cap[0].id}
    past, store = _chain(sessions.FAMILY_DEPTH + 3)
    for order in (past, past[::-1]):
        resolver = Resolver(order, store)
        for row in past:
            assert resolver.lead_of(row) == FamilyOutcome(ORPHAN, row.id, "missing")


def test_the_scan_past_the_cap_stops_at_another_owners_session() -> None:
    chain, store = _chain(sessions.FAMILY_DEPTH + 4)
    theirs, their_helper = chain[1], chain[0]
    # theirs is the next ancestor the scan past the cap reaches from the tail's walk.
    theirs.labels = {}
    their_helper.labels = {labels.ORCH: theirs.id}
    mine = chain[2:]
    store.get_session_owner = lambda sid, owner_only: (
        "other" if sid in (theirs.id, their_helper.id) else "me"
    )
    resolver = Resolver([*mine[::-1], theirs, their_helper], store)
    assert resolver.lead_of(mine[-1]) == FamilyOutcome(ORPHAN, mine[-1].id, "missing")
    assert resolver.lead_of(theirs) == FamilyOutcome(SOLO, theirs.id)
    assert resolver.lead_of(their_helper) == FamilyOutcome(CHILD, theirs.id)


def test_the_scan_past_the_cap_stops_at_a_session_the_viewer_cannot_read() -> None:
    chain, store = _chain(sessions.FAMILY_DEPTH + 4)
    hidden = chain[1]
    # The viewer is granted nothing, so only listed rows are readable.
    permissions = SimpleNamespace(get=lambda user, sid: None)
    listed = chain[2:]
    resolver = Resolver(listed[::-1], store, "me", permissions)
    assert resolver.lead_of(listed[-1]).kind == ORPHAN
    assert hidden.id not in resolver._broken


# ── the route and the fold ──────────────────────────────────────────────


async def test_a_helper_popup_makes_one_family_row_that_links_its_dock(
    client: httpx.AsyncClient,
) -> None:
    lead = await _new(client, "Lead", status="working")
    helper = await _new(client, "Fix CSS", lead, status="working")
    await _new(client, "Done one", lead, status="review")
    _prompt(helper)
    store = get_conversation_store()
    assert store.get_conversation(lead).pending_elicitation_count == 1, "upstream mirrors it"
    body = await _read(client)
    assert lead not in [row["id"] for row in body["sessions"]["items"]], "not the lead's own"
    (row,) = await _folded(client)
    assert (row["id"], row["title"], row["kind"]) == (lead, "Lead", "awaiting")
    assert row["helpers"] == {
        "count": 2,
        "finished": "1 helper finished",
        "named": {"title": "Fix CSS", "why": "a helper waits on you"},
    }


async def test_a_leads_own_popup_beside_a_helpers_still_counts_as_the_leads(
    client: httpx.AsyncClient,
) -> None:
    lead = await _new(client, "Lead", status="working")
    helper = await _new(client, "Helper", lead, status="working")
    _prompt(helper)
    _prompt(lead, "elicit_lead")
    body = await _read(client)
    own = next(row for row in body["sessions"]["items"] if row["id"] == lead)
    assert own["kinds"] == ["awaiting"] and own["pending"] == 1


async def test_a_grandchilds_popup_routes_to_its_direct_parent(
    client: httpx.AsyncClient,
) -> None:
    lead = await _new(client, "Lead", status="working")
    child = await _new(client, "Child", lead, status="working")
    grand = await _new(client, "Grandchild", child, status="working")
    _prompt(grand)
    (row,) = await _folded(client)
    assert (row["id"], row["title"]) == (child, "Lead")
    assert row["helpers"]["named"] == {"title": "Grandchild", "why": "a helper waits on you"}
    # With the lead waiting too, the row links the lead and the helper keeps its dock.
    get_conversation_store().set_labels(lead, {labels.STATUS: "review"})
    (row,) = await _folded(client)
    assert (row["id"], row["kind"]) == (lead, "awaiting")
    assert row["helpers"]["named"]["dock"] == child


async def test_a_conv_prefixed_helper_popup_is_in_no_dock_so_it_links_itself(
    client: httpx.AsyncClient,
) -> None:
    lead = await _new(client, "Lead", status="working")
    helper = await _new(client, "Prefixed", f"conv_{lead}", status="working")
    _prompt(helper)
    assert (
        ae_family_prompts.pending_for(
            get_conversation_store(), get_conversation_store().get_conversation(lead), []
        )
        == []
    ), "upstream's own rule"
    (row,) = await _folded(client)
    assert (row["id"], row["title"]) == (helper, "Lead")


async def test_a_gate_or_blocked_helper_names_itself_and_review_alone_waits_for_nothing(
    client: httpx.AsyncClient,
) -> None:
    gated = await _new(client, "Gated family", status="working")
    await _new(client, "Gate helper", gated, status="working", gate="open")
    await _new(client, "Blocked helper", gated, status="blocked")
    quiet = await _new(client, "Quiet family", status="working")
    await _new(client, "Finished", quiet, status="review")
    (row,) = await _folded(client)
    assert (row["id"], row["kind"]) == (gated, "gate")
    assert row["helpers"] == {
        "count": 2,
        "named": {"title": "Gate helper", "why": "has an open gate"},
        "more": 1,
    }


async def test_orphans_are_shown_tagged_and_linked_to_themselves(
    client: httpx.AsyncClient,
) -> None:
    lost = await _new(client, "Lost", "0" * 32, status="review")
    lead = await _new(client, "Old lead")
    left = await _new(client, "Left behind", lead, status="blocked")
    get_conversation_store().update_conversation(lead, archived=True)
    rows = {row["id"]: row for row in await _folded(client)}
    assert rows[lost]["orphan"] == "its lead is missing"
    assert rows[left]["orphan"] == "its lead is archived"
    assert set(rows) == {lost, left}


async def test_a_label_that_is_no_session_id_leaves_an_orphan_not_a_404(
    client: httpx.AsyncClient,
) -> None:
    normal = await _new(client, "Normal", status="review")
    lead = await _new(client, "Real lead")
    dashed = str(uuid.UUID(lead))
    bad = await _new(client, "Bad label", "not-a-uuid", status="blocked")
    spelled = await _new(client, "Dashed label", dashed, status="blocked")
    deeper = await _new(client, "Under a bad label", bad, status="blocked")
    rows = {row["id"]: row for row in await _folded(client)}
    assert set(rows) == {normal, bad, spelled, deeper}
    for sid in (bad, spelled):
        assert rows[sid]["orphan"] == "its lead is missing"


@pytest.mark.parametrize("length", [1, 3])
def test_the_resolver_never_hands_the_store_an_id_it_would_refuse(length: int) -> None:
    chain, store = _chain(sessions.FAMILY_DEPTH + length)
    chain[0].labels = {labels.ORCH: "not-a-uuid"}
    read = store.get_conversation

    def strict(sid: str) -> Any:
        uuid.UUID(hex=sid)  # raises ValueError, as the store does
        assert len(sid) == 32
        return read(sid)

    store.get_conversation = strict
    resolver = Resolver(chain, store)
    assert resolver.row("not-a-uuid") is None
    assert resolver.lead_of(chain[-1]).kind == ORPHAN


# 4: a family row takes its most urgent kind
@pytest.mark.parametrize(
    ("own", "helpers", "kind", "since"),
    [
        ("review", [["blocked"]], "blocked", "h0"),
        ("review", [["awaiting"], ["gate", "blocked"]], "gate", "h1"),
        ("gate", [["awaiting"]], "gate", "own"),
        ("blocked", [["awaiting", "blocked"]], "awaiting", "h0"),
        (None, [["awaiting"], ["gate"]], "awaiting", "h0"),
    ],
)
def test_a_family_rows_kind_is_the_most_urgent_wait(
    own: str | None, helpers: list[list[str]], kind: str, since: str
) -> None:
    items = [
        {"id": f"h{n}", "title": f"H{n}", "kind": kinds[0], "kinds": kinds, "since": f"h{n}",
         "updated_at": 10 + n, "lead": "lead", "outcome": CHILD}
        for n, kinds in enumerate(helpers)
    ]  # fmt: skip
    if own is not None:
        items.append(
            {"id": "lead", "title": "Lead", "kind": own, "kinds": [own], "since": "own",
             "updated_at": 1, "lead": "lead", "outcome": SOLO}
        )  # fmt: skip
    other = {"id": "solo", "title": "Solo", "kind": "review", "kinds": ["review"],
             "lead": "solo", "outcome": SOLO, "updated_at": 0}  # fmt: skip
    first, last = families.fold_waiting([other, *items], {})
    assert (first["kind"], first["since"], last["id"]) == (kind, since, "solo")


async def test_stopped_folds_every_row_before_any_cut(client: httpx.AsyncClient) -> None:
    other = await _new(client, "Solo stopped", status="working")
    _fail(other)
    lead = await _new(client, "Lead", status="working")
    for n in range(7):
        _fail(await _new(client, f"Helper {n}", lead, status="working"))
    body = await _read(client)
    assert len(body["stopped"]["items"]) == 8, "no cut here"
    rows = {r["id"]: r for r in families.fold_stopped(body["stopped"]["items"], body["families"])}
    assert set(rows) == {lead, other}
    assert (rows[lead]["title"], rows[lead]["reason"]) == ("Lead", "a helper stopped")
    helpers = rows[lead]["helpers"]
    assert (helpers["count"], helpers["more"]) == (7, 6)
    assert helpers["named"]["why"] == "stopped with an error"
    _fail(lead)
    body = await _read(client)
    rows = {r["id"]: r for r in families.fold_stopped(body["stopped"]["items"], body["families"])}
    assert rows[lead]["reason"] == "stopped with an error"


async def test_the_your_move_route_answer_keeps_its_shape(client: httpx.AsyncClient) -> None:
    """The dashboard extension reads it and posts gate answers into ``row.id``."""
    lead = await _new(client, "Lead", status="working")
    helper = await _new(client, "Gate helper", lead, status="working", gate="open")
    _fail(await _new(client, "Stopped helper", lead, status="working"))
    body = (await client.get("/v1/ae/your-move")).json()
    assert set(body) == {
        "now",
        "today",
        "timezone",
        "total",
        "sessions",
        "lot",
        "stopped",
        "pulls",
        "cached",
        "owner",
    }
    assert set(body["sessions"]) == {"ok", "items", "counts"}
    (row,) = body["sessions"]["items"]
    assert row["id"] == helper, "unfolded: a gate reply goes to the session that holds the gate"
    assert set(row) == {
        "id", "title", "kind", "kinds", "status", "fork", "next", "task", "pending",
        "updated_at", "since",
    }  # fmt: skip
    assert set(body["stopped"]) == {"ok", "items", "more"}
    assert set(body["stopped"]["items"][0]) == {"id", "title", "reason", "at"}


async def test_the_families_route_shows_a_member_only_their_own(
    client: httpx.AsyncClient, ae_permissions: set[str]
) -> None:
    client.headers.update(OWNER)
    lead = await _new(client, "Owner lead", status="review")
    client.headers.update(MEMBER)
    intruder = await _new(client, "Names the owner's lead", lead, status="blocked")
    del client.headers["X-Forwarded-Email"]
    for_member = await _read(client, **MEMBER)
    assert [row["id"] for row in for_member["sessions"]["items"]] == [intruder]
    assert "Owner lead" not in str(for_member)
    for_owner = await _read(client, **OWNER)
    assert [row["id"] for row in for_owner["sessions"]["items"]] == [lead]
    assert for_owner["families"][lead]["helpers"] == 0


async def test_one_resolver_asks_for_each_shared_parent_once(client: httpx.AsyncClient) -> None:
    top = await _new(client, "Top")
    middle = await _new(client, "Middle", top)
    helpers = [await _new(client, f"Helper {n}", middle) for n in range(3)]
    asked: list[str] = []

    class Grants:
        def get(self, user: str, session_id: str) -> Any:
            asked.append(session_id)
            return type("Grant", (), {"level": 99})()

    store = get_conversation_store()
    rows = [store.get_conversation(i) for i in helpers]
    resolver = Resolver(rows, store, "someone@example.com", Grants())
    for row in rows:
        assert resolver.ancestors(row) == [middle, top]
    assert sorted(asked) == sorted([middle, top])
