"""Families, not helpers, in what the master chat reads (2026-11-30).

A session family is a lead plus the sessions it started (``ae.orch`` names the parent).
Helpers are top-level rows, so the master chat's brief listed one family as several waits
and linked the user into helpers. This module is the one resolver that says which family
a session belongs to, and the pure fold that turns unfolded rows into one row per family.

**Outcomes** (:class:`FamilyOutcome`):

* ``solo``: no ``ae.orch`` parent (upstream's ``lead_id_of`` rules: never a fork, a
  sub-agent, ``"1"`` or itself), or the first hop names the master chat, which leads no
  family. A chain that reaches the master chat stops below it.
* ``child``: the topmost ancestor, up to :data:`sessions.FAMILY_DEPTH` hops. Every hop
  needs a parent that exists, has the row's owner (``ae.orch`` is not reserved) and that
  the viewer may read. The lead is valid only when its own outcome is ``solo``.
* ``orphan``: its own row, linked to itself, never hidden. ``why`` is ``archived`` (the
  lead is archived) or ``missing`` (a rejected hop, a loop, or a chain past the cap). A
  loop or an overlong chain makes every member an orphan that nothing folds under.

A ``conv_`` prefix is stripped when the family is walked, because the writer accepts
either spelling (the store resolves both). The **dock rule** for a helper's pop-up is
upstream's own and takes the raw label (:func:`ae_omni_policies.families.dock_of`).

:func:`source` is the server half (``GET /v1/ae/your-move/families``). :func:`fold_waiting`
and :func:`fold_stopped` are pure and run in :mod:`ae_omni_policies.mcp`. The
``/v1/ae/your-move`` answer is unchanged. The server imports are inside the functions, so
the MCP process on a runner host loads only the pure half.
"""

from __future__ import annotations

import asyncio
import dataclasses
import re
from collections.abc import Iterable, Mapping
from typing import Any

from ae_omni_policies import labels

SOLO = "solo"
CHILD = "child"
ORPHAN = "orphan"
WHY_ARCHIVED = "archived"
WHY_MISSING = "missing"

#: The tag an orphan row carries.
ORPHAN_TAGS = {
    WHY_ARCHIVED: "its lead is archived",
    WHY_MISSING: "its lead is missing",
}
#: Kinds that make a family wait through a helper; a helper in review has only finished.
HELPER_WAITING = ("gate", "awaiting", "blocked")
WAITS_ON_YOU = "a helper waits on you"
HELPER_STOPPED = "a helper stopped"
#: Why a lead is held back from the finished list (the queue's reason codes).
HOLD_WAITS = "helper_waits"
HOLD_STOPPED = "helper_stopped"
_HELPER_WHY = {"gate": "has an open gate", "blocked": "is blocked"}
_KIND_ORDER = ("gate", "awaiting", "blocked", "review")
# The only parent id looked up: the store raises on anything it cannot parse.
_SESSION_ID = re.compile(r"[0-9a-f]{32}")
# A chain is followed this far to name every member of an overlong one.
_CHAIN_SCAN = 500


def _bare(session_id: str) -> str:
    return session_id.removeprefix("conv_")


@dataclasses.dataclass(frozen=True)
class FamilyOutcome:
    """Where a session sits: ``lead`` is the family's key (its own id for solo and orphan)."""

    kind: str
    lead: str
    why: str | None = None


class Resolver:
    """Resolves the family of each of *rows*, reading unlisted parents once each.

    :param rows: The listed sessions. Every one is walked here, so a loop or an overlong
        chain is known to all its members before any answer is given.
    :param store: The conversation store, for parents that are not listed.
    :param viewer: The user whose view this is; ``None`` on a single-user runtime.
    :param permissions: The permission store, asked whether *viewer* owns a parent that
        is not in *rows*.
    """

    def __init__(
        self,
        rows: Iterable[Any],
        store: Any,
        viewer: str | None = None,
        permissions: Any = None,
    ) -> None:
        listed = list(rows)
        self._store = store
        self._viewer = viewer
        self._permissions = permissions
        self._listed = {row.id: row for row in listed}
        self._read: dict[str, Any] = {}
        self._owners: dict[str, str] = {}
        self._broken: set[str] = set()
        self._walked: dict[str, FamilyOutcome] = {}
        self._readable: dict[str, bool] = {}
        self._above: dict[str, list[str]] = {}
        for row in listed:
            self._outcome(row)

    def row(self, session_id: str) -> Any | None:
        """The conversation *session_id* names, from the listing or one cached store read.

        ``None`` too for an id that is not 32 hex characters: any session can write any
        label, and one the store refuses must not fail the whole read.
        """
        key = _bare(session_id)
        if key in self._listed:
            return self._listed[key]
        if not _SESSION_ID.fullmatch(key):
            return None
        if key not in self._read:
            self._read[key] = self._store.get_conversation(key)
        return self._read[key]

    def _owner(self, conv: Any) -> str:
        if conv.id not in self._owners:
            from omnigent.inner import ae_roles

            self._owners[conv.id] = ae_roles._owner(conv, self._store)
        return self._owners[conv.id]

    def readable(self, conv: Any) -> bool:
        """Whether the viewer may read *conv*: it is listed, or they own it."""
        if self._viewer is None or conv.id in self._listed:
            return True
        if conv.id not in self._readable:
            from ae_omni_policies import relay

            self._readable[conv.id] = relay.check_owner(self._permissions, self._viewer, conv.id)
        return self._readable[conv.id]

    def _parent_id(self, conv: Any) -> str | None:
        """The bare parent id the walk follows from *conv*, ``None`` where it ends."""
        from omnigent.server.ae_family_prompts import lead_id_of

        from ae_omni_policies import master_chat

        raw = lead_id_of(conv)
        if raw is None:
            return None
        parent = _bare(raw)
        if parent == conv.id or master_chat.is_master(parent):
            return None
        return parent

    def _accepted(self, parent_id: str, owner: str) -> Any | None:
        """The session *parent_id* names, if it exists, is *owner*'s and may be read."""
        parent = self.row(parent_id)
        if parent is None or self._owner(parent) != owner or not self.readable(parent):
            return None
        return parent

    def _walk(self, conv: Any) -> FamilyOutcome:
        from ae_omni_policies import sessions

        orphan = FamilyOutcome(ORPHAN, conv.id, WHY_MISSING)
        path = [conv.id]
        top = conv
        while (parent_id := self._parent_id(top)) is not None:
            if parent_id in path:
                return orphan  # a loop: every walk into it ends here, so none of it leads
            parent = self._accepted(parent_id, self._owner(conv))
            if parent is None:
                return orphan
            path.append(parent.id)
            top = parent
            if len(path) - 1 > sessions.FAMILY_DEPTH:
                self._broken.update(self._chain(path, top))
                return orphan
        if top is conv:
            return FamilyOutcome(SOLO, conv.id)
        if top.archived:
            return FamilyOutcome(ORPHAN, conv.id, WHY_ARCHIVED)
        return FamilyOutcome(CHILD, top.id)

    def _chain(self, path: list[str], top: Any) -> set[str]:
        """Every id of an overlong chain: *path* plus what lies above *top*.

        It stops below the first ancestor :meth:`_walk` would refuse, so a label cannot
        break another owner's family.
        """
        found = set(path)
        owner = self._owner(top)
        while len(found) < _CHAIN_SCAN:
            parent_id = self._parent_id(top)
            if parent_id is None or parent_id in found:
                break
            top = self._accepted(parent_id, owner)
            if top is None:
                break
            found.add(top.id)
        return found

    def _step(self, conv: Any) -> list[str]:
        """The accepted parent of *conv*, as a list of none or one, read once per resolver."""
        if conv.id not in self._above:
            parent_id = self._parent_id(conv)
            parent = None if parent_id is None else self._accepted(parent_id, self._owner(conv))
            self._above[conv.id] = [] if parent is None else [parent.id]
        return self._above[conv.id]

    def ancestors(self, conv: Any) -> list[str]:
        """Every session above *conv* by accepted hops, nearest first, loop safe.

        Unlike :meth:`lead_of` it goes on through a broken or overlong chain.
        """
        seen = [conv.id]
        while len(seen) < _CHAIN_SCAN:
            step = self._step(conv)
            if not step or step[0] in seen:
                break
            seen.append(step[0])
            conv = self.row(step[0])
        return seen[1:]

    def _outcome(self, conv: Any) -> FamilyOutcome:
        if conv.id not in self._walked:
            self._walked[conv.id] = self._walk(conv)
        return self._walked[conv.id]

    def lead_of(self, conv: Any) -> FamilyOutcome:
        """*conv*'s family. A lead is returned only when its own outcome is solo.

        The walk ends only at a solo session, so what is left to refuse is a member of an
        overlong chain, the solo top included.
        """
        found = self._outcome(conv)
        if conv.id in self._broken or found.lead in self._broken:
            return FamilyOutcome(ORPHAN, conv.id, WHY_MISSING)
        return found


def dock_of(conv: Any, resolver: Resolver, store: Any) -> str:
    """The session whose action dock shows *conv*'s own pop-up, else *conv* itself.

    Upstream's rule (``ae_family_prompts.pending_for`` and ``valid_lead_id``): one hop,
    the raw label id, the same owner. So a grandchild's pop-up is in its direct parent,
    and a ``conv_``-spelled label reaches no dock. An archived or unreadable parent is
    never linked.
    """
    from omnigent.server.ae_family_prompts import valid_lead_id

    raw = valid_lead_id(conv, store)
    parent = resolver.row(raw) if raw is not None else None
    if parent is None or parent.id != raw or parent.archived or not resolver.readable(parent):
        return conv.id
    return parent.id


def mirrored_from(params: Mapping[str, Any], session_id: str) -> str | None:
    """The bare id of the helper whose pop-up *params* mirrors into *session_id*, else ``None``.

    The one test for "this prompt is not the session's own", shared with
    :func:`ae_omni_policies.relay._pending`.
    """
    from omnigent.server.ae_family_prompts import FAMILY_CHILD_PARAM

    target = str(params.get("target_session_id") or "").removeprefix("conv_")
    if params.get(FAMILY_CHILD_PARAM) and target and target != session_id:
        return target
    return None


def _own_prompts(conv: Any, listed: Mapping[str, Any]) -> Any:
    """*conv* with the helpers' pop-ups mirrored into it taken off its pending count.

    Upstream publishes a helper's pop-up into its lead's stream, which counts it against
    the lead too (under the ``conv_`` spelling when the label has it, and still on the
    lead's row). Only a copy whose helper is listed is taken off, so a wait is never
    dropped without the helper's own row to carry it. With nothing in the in-memory
    index (after a restart) the stored count stands.
    """
    from omnigent.runtime import pending_elicitations

    if not conv.pending_elicitation_count:
        return conv
    own = mirrored = 0
    for key in (conv.id, f"conv_{conv.id}"):
        for event in pending_elicitations.snapshot_for(key):
            params = event.get("params")
            params = params if isinstance(params, dict) else {}
            if mirrored_from(params, conv.id) in listed:
                mirrored += 1
            else:
                own += 1
    return dataclasses.replace(conv, pending_elicitation_count=own) if mirrored else conv


def _place(
    items: Iterable[dict[str, Any]], listed: Mapping[str, Any], resolver: Resolver, store: Any
) -> None:
    """Write each item's family onto it, and the dock of a helper's own pop-up."""
    for item in items:
        conv = listed[item["id"]]
        found = resolver.lead_of(conv)
        item |= {"lead": found.lead, "outcome": found.kind, "why": found.why}
        if found.kind == CHILD and "awaiting" in item.get("kinds", ()):
            item["dock"] = dock_of(conv, resolver, store)


def view(
    rows: list[Any], now: float, viewer: str | None = None, permissions: Any = None
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """What the counts the owner sees are folded from: the sidebar, the queue, the finished list.

    *rows* is the full session listing. Only the sessions *viewer* owns are folded; one shared
    with them serves the parent lookup alone, so every count agrees. Answers the waiting items,
    each placed in its family and with its helpers' mirrored pop-ups taken off, and the sessions
    that must not be closed as finished: ``{id: HOLD_WAITS | HOLD_STOPPED}``, every session
    above a helper that waits or stopped, because closing it lets the archive sweep take that
    helper unseen.
    """
    from omnigent.runtime import get_conversation_store

    from ae_omni_policies import sessions, your_move

    store = get_conversation_store()
    mine = rows if viewer is None else sessions.list_top_level(store, owned_by=viewer)
    listed = {row.id: row for row in mine}
    resolver = Resolver({r.id: r for r in [*rows, *mine]}.values(), store, viewer, permissions)
    items = your_move.waiting_sessions([_own_prompts(r, listed) for r in mine], now=now)
    _place(items, listed, resolver, store)
    below = [(i["id"], HOLD_WAITS) for i in items if set(i["kinds"]) & set(HELPER_WAITING)]
    below += [(c.id, HOLD_STOPPED) for c in your_move.stopped_conversations(mine)]
    held: dict[str, str] = {}
    for session_id, why in below:
        for above in resolver.ancestors(listed[session_id]):
            held.setdefault(above, why)
    for item in items:
        item["family_title"] = sessions.display_title(resolver.row(item["lead"]))
    return items, held


def _gather(now: float, user: str | None, tz_name: str, permissions: Any) -> dict[str, Any]:
    from zoneinfo import ZoneInfo

    from omnigent.runtime import get_conversation_store

    from ae_omni_policies import master_chat, question_shape, sessions, your_move

    store = get_conversation_store()
    rows = sessions.list_top_level(store, accessible_by=user)
    owned = rows if user is None else sessions.list_top_level(store, owned_by=user)
    resolver = Resolver({r.id: r for r in [*rows, *owned]}.values(), store, user, permissions)
    listed = {row.id: row for row in owned}
    waiting = your_move.waiting_sessions([_own_prompts(r, listed) for r in owned], now=now)
    tz = ZoneInfo(tz_name)
    stopped = [
        {
            "id": conv.id,
            "title": question_shape.clean_title(sessions.display_title(conv)),
            "reason": your_move.stopped_reason(conv),
            "at": your_move.stopped_at(conv, tz=tz),
        }
        for conv in your_move.stopped_conversations(owned)
    ]
    _place([*waiting, *stopped], listed, resolver, store)
    waits = {item["id"] for item in waiting if set(item["kinds"]) & set(HELPER_WAITING)}
    waits |= {item["id"] for item in stopped}
    families: dict[str, dict[str, Any]] = {}
    for item in [*waiting, *stopped]:
        lead = resolver.row(item["lead"])
        families.setdefault(
            lead.id, {"title": sessions.display_title(lead), "helpers": 0, "finished": 0}
        )
    for conv in owned:
        if master_chat.is_master(conv.id):
            continue
        found = resolver.lead_of(conv)
        if found.kind != CHILD or found.lead not in families:
            continue
        families[found.lead]["helpers"] += 1
        finished = labels.status_of(conv.labels) in (labels.REVIEW, labels.REFERENCE)
        if finished and conv.id not in waits:
            families[found.lead]["finished"] += 1
    return {
        "sessions": {"ok": True, "items": waiting},
        "stopped": {"ok": True, "items": stopped},
        "families": families,
    }


async def source(
    now: float, user: str | None, tz_name: str, permissions: Any = None
) -> dict[str, Any]:
    """The caller's own waiting and stopped sessions, unfolded, each with its family, no cap."""
    return await asyncio.to_thread(_gather, now, user, tz_name, permissions)


def _grouped(items: Iterable[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    """*items* by family, in the order each family first appears."""
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for item in items:
        groups.setdefault(item.get("lead") or item.get("id"), []).append(item)
    return groups


def _is_helper_row(item: Mapping[str, Any]) -> bool:
    return item.get("outcome") == CHILD


def _extras(
    row: dict[str, Any],
    family: Mapping[str, Any],
    named: Mapping[str, Any] | None,
    rest: int,
    orphan: str | None,
) -> dict[str, Any]:
    """*row* with its ``helpers`` block and orphan tag, each left out when it says nothing."""
    helpers: dict[str, Any] = {}
    if count := family.get("helpers"):
        helpers["count"] = count
    if finished := family.get("finished"):
        helpers["finished"] = f"{finished} helper{'' if finished == 1 else 's'} finished"
    if named is not None:
        helpers["named"] = dict(named)
    if rest:
        helpers["more"] = rest
    if helpers:
        row["helpers"] = helpers
    if orphan:
        row["orphan"] = ORPHAN_TAGS[orphan]
    return row


def _urgency(item: Mapping[str, Any]) -> tuple[int, int]:
    """A pop-up first (it can be answered now), then a gate, then blocked; oldest first."""
    kinds = item.get("kinds") or []
    order = ("awaiting", "gate", "blocked")
    return (min(order.index(k) for k in kinds if k in order), item.get("updated_at") or 0)


def _rank(kind: Any) -> int:
    return _KIND_ORDER.index(kind) if kind in _KIND_ORDER else len(_KIND_ORDER)


def fold_waiting(
    items: Iterable[Mapping[str, Any]], families: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """One row per family that waits, by kind and then oldest wait (:func:`waiting_rows`)."""
    return [row for _, _, row in waiting_rows(items, families)]


def waiting_rows(
    items: Iterable[Mapping[str, Any]], families: Mapping[str, Mapping[str, Any]]
) -> list[tuple[str, Mapping[str, Any] | None, dict[str, Any]]]:
    """``(family id, the lead's own item or None, row)`` per family that waits.

    When the lead waits, the row's kind is the most urgent of its own and its waiting
    helpers' kinds, and ``since`` is the wait of the member that kind comes from. When only
    helpers wait, kind, ``since``, the named helper and the link all come from one helper:
    a pop-up first, then a gate, then blocked, the oldest first.

    A family waits when its lead does (any kind) or a helper has a gate, a pop-up or is
    blocked. A row's ``id`` is the session its link opens: the lead, or, when only a
    helper's pop-up waits, the session whose dock shows it. A named helper whose dock is
    another session carries that id as ``dock``.
    """
    rows: list[tuple[tuple[int, int], str, Mapping[str, Any] | None, dict[str, Any]]] = []
    for key, members in _grouped(items).items():
        own = next((m for m in members if not _is_helper_row(m)), None)
        waiting = sorted(
            (
                m
                for m in members
                if _is_helper_row(m) and set(m.get("kinds") or []) & set(HELPER_WAITING)
            ),
            key=_urgency,
        )
        if own is None and not waiting:
            continue
        family = families.get(key) or {}
        named = None
        dock = None
        kind = None
        if waiting:
            first = waiting[0]
            prompt = "awaiting" in first["kinds"]
            dock = first.get("dock") if prompt else None
            kind = "awaiting" if prompt else first["kind"]
            named = {
                "title": first.get("title"),
                "why": WAITS_ON_YOU if prompt else _HELPER_WHY[first["kind"]],
            }
        if own is None:
            top_kind, source_row = kind, waiting[0]
        else:
            # (rank, the lead first on a tie, position, kind, the member it comes from)
            ranked = [
                (_rank(k), 1, n, k, m)
                for n, m in enumerate(waiting)
                for k in m["kinds"]
                if k in HELPER_WAITING
            ]
            ranked.append((_rank(own.get("kind")), 0, 0, own.get("kind"), own))
            *_, top_kind, source_row = min(ranked, key=lambda entry: entry[:3])
        if own is not None:
            row = {"id": own.get("id"), "title": own.get("title"), "next": own.get("next")}
            if named is not None and dock and dock != row["id"]:
                named["dock"] = dock
        else:
            row = {"id": dock or key, "title": family.get("title"), "next": None}
        row |= {"kind": top_kind, "since": source_row.get("since")}
        since = source_row.get("updated_at") or 0
        _extras(row, family, named, max(0, len(waiting) - 1), (own or {}).get("why"))
        rows.append(((_rank(row["kind"]), since), key, own, row))
    rows.sort(key=lambda entry: entry[0])
    return [(key, own, row) for _, key, own, row in rows]


def fold_busy(items: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One row per family with a busy member, in the order the families first appear:
    ``{id: the lead, own: whether the lead itself is busy, helpers: how many are, orphan: why}``.
    """
    rows: list[dict[str, Any]] = []
    for key, members in _grouped(items).items():
        own = next((m for m in members if not _is_helper_row(m)), None)
        rows.append(
            {
                "id": key,
                "own": own is not None,
                "helpers": sum(1 for m in members if _is_helper_row(m)),
                "orphan": (own or {}).get("why"),
            }
        )
    return rows


def fold_stopped(
    items: Iterable[Mapping[str, Any]], families: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """One row per family with a stopped member; *items* newest first, and so is the answer.

    The row links the lead. The newest stopped helper is named, the others are counted.
    """
    rows: list[dict[str, Any]] = []
    for key, members in _grouped(items).items():
        own = next((m for m in members if not _is_helper_row(m)), None)
        helpers = [m for m in members if _is_helper_row(m)]
        family = families.get(key) or {}
        named = None
        if helpers:
            named = {
                "title": helpers[0].get("title"),
                "why": helpers[0].get("reason"),
                "at": helpers[0].get("at"),
            }
        if own is not None:
            row = {k: own.get(k) for k in ("id", "title", "reason", "at")}
        else:
            row = {
                "id": key,
                "title": family.get("title"),
                "reason": HELPER_STOPPED,
                "at": helpers[0].get("at"),
            }
        rows.append(_extras(row, family, named, max(0, len(helpers) - 1), (own or {}).get("why")))
    return rows


__all__ = [
    "CHILD",
    "ORPHAN",
    "SOLO",
    "FamilyOutcome",
    "Resolver",
    "dock_of",
    "fold_busy",
    "fold_stopped",
    "fold_waiting",
    "mirrored_from",
    "source",
    "view",
    "waiting_rows",
]
