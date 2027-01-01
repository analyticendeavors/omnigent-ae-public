"""Deploy now from the master chat: the server builds the pop-up and acts only on its own record.

Added 2026-11-27. A forced deploy restarts the server and the host and cuts every turn in
flight, and the master chat reads text other sessions wrote, so nothing its agent says proves
the owner wanted one. Two steps, both answered as ``(status, body)``:

- :func:`prepare`: for the caller's registered master chat (same refusals as the relay), builds
  the frame itself and opens a ticket of kind ``deploy`` (:mod:`ae_omni_policies.owner_confirm`):
  the tag, the sessions the restart cuts by cleaned title (every conversation row, sub-agents
  and archived rows included and uncapped, by the rule ``busy_count`` in
  ``deploy/auto-update.sh`` applies; a sub-agent is named by its parent), plus sessions with a
  background shell (the script counts those only when the host restarts, so the pop-up may
  name more than is cut), the hold it would end, and the ticket's reference. When the release
  leaves the host up (added 2026-12-04; the connector reads the script's ``host-verdict`` and
  sends ``host_restart``, true when unsure), only the server restarts and running turns keep
  going, so the list is only the sessions waiting on an approval, and the ticket stores which
  rule it used for :func:`confirm`. Two choices whose
  values carry the reference, so they never equal a relay ticket's values. When nothing but this
  chat is mid-turn, no hold is on and no failure backoff may apply, no ticket opens: the
  deploy goes by itself on the next pass.
- :func:`confirm`: takes only the ticket. It refuses (409) unless the ticket is a deploy ticket
  of the caller with the recorded pick "deploy now", the master chat is still the caller's, no
  session outside the named list is mid-turn now, the hold is exactly the one named (or none
  was named and none is on) and no request is pending. Then it ends the named hold and writes
  the request (:mod:`ae_omni_policies.deploy_request`). Any failure after the claim and before
  the request is written gives the ticket back.

This chat is counted like any other session by both steps, since the script counts it too:
its own pop-up is a turn waiting on the owner.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from ae_omni_policies import (
    background_shells,
    deploy_hold,
    deploy_request,
    owner_confirm,
    relay,
    release,
    sessions,
)
from ae_omni_policies.question_shape import clean_title, plain

_logger = logging.getLogger(__name__)

KIND = "deploy"
NAMES_CAP = 8
THIS_CHAT = "this master chat"
SETTER_CAP = 40
NOTE = "Session names are the sessions' own words."
DEPLOY_NOW = "Deploy now and cut them"
WAIT = "Wait for the wrap-up"

Result = tuple[int, dict[str, Any]]


def _no(status: int, message: str, **extra: Any) -> Result:
    return status, {"message": message, **extra}


def _cut_rows(
    *, now: float | None = None, host_restart: bool = True
) -> tuple[list[Any], dict[str, Any]]:
    """``(busy rows, every row by id)``: mid-turn by the script's rule, or a background shell.

    Every conversation row counts, sub-agent rows included, as ``busy_count`` does. With
    *host_restart* false (only the server restarts), only rows waiting on an approval count.
    """
    rows = sessions.list_every_row()
    if host_restart:
        busy = [
            row
            for row in rows
            if release.is_mid_turn(row, now=now) or background_shells.pending(row)
        ]
    else:
        busy = [row for row in rows if release.is_waiting_on_approval(row, now=now)]
    return busy, {row.id: row for row in rows}


def _root(row: Any, by_id: dict[str, Any]) -> Any:
    """The top-level row a sub-agent row hangs under (itself when it has no known parent)."""
    for _ in range(8):
        parent = by_id.get(getattr(row, "parent_conversation_id", None) or "")
        if parent is None:
            break
        row = parent
    return row


def _title(text: str) -> str:
    """A cleaned title that cannot close the frame's quote or the list's separator."""
    return clean_title(text).translate(relay.QUOTES).replace(";", ",")


def _names(rows: list[Any], master_id: str, by_id: dict[str, Any]) -> str:
    """The cleaned titles (this chat first, at most :data:`NAMES_CAP`), then ``and N more``.

    A busy sub-agent row is named by its parent's title and `` (sub-agent)``; a parent that
    is busy too is named once.
    """
    named: dict[str, str] = {}
    for row in rows:  # a row's own entry first, so a busy parent is named once
        if not getattr(row, "parent_conversation_id", None):
            own = f'"{_title(sessions.display_title(row))}"'
            named[row.id] = THIS_CHAT if row.id == master_id else own
    for row in rows:
        if not getattr(row, "parent_conversation_id", None):
            continue
        root = _root(row, by_id)  # the row itself when its parent row cannot be found
        label = THIS_CHAT if root.id == master_id else f'"{_title(sessions.display_title(root))}"'
        named.setdefault(root.id if root is not row else row.id, f"{label} (sub-agent)")
    ordered = sorted(named.items(), key=lambda item: item[0] != master_id)
    shown = [label for _, label in ordered[:NAMES_CAP]]
    more = len(ordered) - len(shown)
    return "; ".join(shown) + (f" and {more} more" if more > 0 else "")


def _hold_line(hold: deploy_hold.Hold | None, now: float | None = None) -> str:
    if hold is None:
        return ""
    who = plain(hold.set_by)[:SETTER_CAP]
    line = f"\nIt also ends the hold until {deploy_hold.clock(hold.until)} set by {who}"
    if hold.kind == deploy_hold.KIND_CHAT:
        line += f" for the chat {plain(hold.title or hold.session_id or '')[:SETTER_CAP]}"
    covers = hold.covers
    if covers is not None and covers.until > (time.time() if now is None else now):
        line += (
            f", and the hold it covers until {deploy_hold.clock(covers.until)} "
            f"set by {plain(covers.by)[:SETTER_CAP]}"
        )
    return line + "."


def prepare(
    user_key: str,
    who: str | None,
    store: Any,
    tag: str,
    backoff: bool = True,
    host_restart: bool = True,
    *,
    now: float | None = None,
) -> Result:
    """Check the caller and open a deploy ticket; see the module docstring.

    :param backoff: Whether the last pass failed in a way that backs off (the connector reads
        it on the host; the server cannot). ``True`` is the safe default: it opens a ticket.
    :param host_restart: Whether the release restarts the host (the connector reads the
        script's verdict on the host). ``True`` is the safe default: it names every running
        turn.
    :returns: ``(200, {"ticket": false, "message"})`` when the deploy needs no pick,
        ``(200, {"ticket": true, "id", "message", "options"})``, or a refusal.
    """
    if not deploy_request.valid_tag(tag):
        return _no(400, "tag is not a release tag (ae-v followed by dotted numbers).")
    master_id, refusal = relay.usable_master(user_key, who, store)
    if refusal is not None or master_id is None:
        return refusal or _no(409, "You have no master chat yet.")
    rows, by_id = _cut_rows(now=now, host_restart=host_restart)
    hold = deploy_hold.store().read().hold
    others = [row for row in rows if row.id != master_id]
    if not others and hold is None and not backoff:
        busy = "mid-turn" if host_restart else "waiting on an approval"
        return 200, {
            "ticket": False,
            "message": f"Nothing else is {busy} and no hold is on, so {tag} goes by itself "
            "on the next pass, a minute away at most, once this chat's turn ends.",
        }
    cut = _names(rows, master_id, by_id) if rows else "none right now"
    scope = (
        "The restart cuts these turns"
        if host_restart
        else "Only the server restarts, so running turns keep going. "
        "It cuts these turns waiting on an approval"
    )

    def build(nonce: str) -> tuple[str, list[str], list[str]]:
        deploy, wait = f"{DEPLOY_NOW} (ref {nonce})", f"{WAIT} (ref {nonce})"
        message = (
            f"Deploy {tag} now? · ref {nonce}\n{scope}: {cut}.{_hold_line(hold, now)}\n{NOTE}"
        )
        return message, [deploy, wait], [wait]

    try:
        ticket = owner_confirm.open_ticket(
            KIND,
            user_key,
            master_id,
            build,
            {
                "tag": tag,
                "ids": sorted(row.id for row in rows),
                "hold_until": hold.until if hold is not None else None,
                "host_restart": host_restart,
            },
        )
    except owner_confirm.TicketError as exc:
        return _no(429, str(exc))
    return 200, {
        "ticket": True,
        "id": ticket.id,
        "message": ticket.message,
        "options": list(ticket.options),
    }


def _checks(
    user_key: str, who: str | None, store: Any, ticket_id: str, *, now: float | None
) -> tuple[owner_confirm.Ticket, deploy_hold.Hold | None] | Result:
    """Every check before the claim; the ticket and the hold to end, or the refusal."""
    ticket = owner_confirm.get(ticket_id, KIND, user_key)
    if ticket is None:
        return _no(404, "No such ticket. Ask for the deploy again.")
    state = ticket.state()
    if state != "open":
        return _no(409, f"That pop-up's ticket is {state}. Ask for the deploy again.")
    if why := owner_confirm.refuse_unclicked(ticket, "Nothing was deployed."):
        return _no(409, why)
    picked = ticket.picked
    if picked is None or picked in ticket.closing or picked not in ticket.options:
        return _no(
            409,
            "No deploy-now pick from the master chat pop-up was recorded, so nothing was done.",
        )
    master_id, refusal = relay.usable_master(user_key, who, store)
    if refusal is not None:
        owner_confirm.close(ticket)
        return refusal
    if master_id != ticket.master_id:
        owner_confirm.close(ticket)
        return _no(409, "The master chat changed since the pop-up was shown. Ask again.")
    named = set(ticket.data["ids"])
    rule = ticket.data.get("host_restart", True) is not False
    extra = [row for row in _cut_rows(now=now, host_restart=rule)[0] if row.id not in named]
    if extra:
        return _no(
            409,
            f"{len(extra)} more session(s) turned busy since the pop-up, so the restart would "
            "cut turns you were not shown. Ask for the deploy again.",
            busy_grew=True,
        )
    hold = deploy_hold.store().read().hold
    wanted = ticket.data["hold_until"]
    if (hold.until if hold is not None else None) != wanted:
        return _no(409, "The deploy hold changed since the pop-up was shown. Ask again.")
    if deploy_request.store().state()[0] == "pending":
        return _no(409, "A deploy request is already waiting for the next pass.")
    return ticket, hold


def confirm(
    user_key: str,
    who: str | None,
    store: Any,
    ticket_id: str,
    setter: str,
    *,
    now: float | None = None,
) -> Result:
    """End the named hold and write the request when every check holds (ticket only).

    Answers ``(200, {"requested": true, "tag", "message"})`` or a refusal. A ticket whose
    pick was not recorded, or that is used, expired or closed, is a 409; a grown busy list is
    a 409 with ``busy_grew`` (the connector asks once more).
    """
    # Observers run as background tasks: the pick may land a moment after the click.
    owner_confirm.wait_for_pick(owner_confirm.get(ticket_id, KIND, user_key), relay.PICK_WAIT_S)
    outcome = _checks(user_key, who, store, ticket_id, now=now)
    if isinstance(outcome[0], int):
        return outcome  # type: ignore[return-value]
    ticket, hold = outcome  # type: ignore[misc]
    if not owner_confirm.claim(ticket):
        return _no(409, "That pop-up's ticket was already used. Ask for the deploy again.")
    # The request first, the hold second: a request under a hold is harmless (the hold wins and
    # the view says `held`), while a hold cleared before a failed write would leave neither.
    try:
        rule = ticket.data.get("host_restart", True) is not False
        request = deploy_request.store().write(
            ticket.data["tag"],
            setter,
            host=deploy_request.RESTART if rule else deploy_request.STAYS,
        )
    except (OSError, ValueError) as exc:
        owner_confirm.release(ticket)
        return _no(502, f"The deploy request was not saved: {exc}")
    except BaseException:
        owner_confirm.release(ticket)
        raise
    if hold is not None:
        try:
            ended = deploy_hold.store().clear_if_until(hold.until)
        except deploy_hold.DeployHoldSaveError as exc:
            _logger.warning("deploy hold not ended for the request %s: %s", request.tag, exc)
            ended, why = False, "the hold could not be saved (the server log has the details)"
        else:
            why = "the hold changed just now"
        if not ended:
            return _no(
                409,
                f"The deploy request for {request.tag} was saved, but {why}, so the hold still "
                "wins: the deploy goes ahead when the hold ends. End the hold in Admin Center, "
                "or ask again.",
            )
    ended_note = (
        f" The hold set by {plain(hold.set_by)[:SETTER_CAP]} ended." if hold is not None else ""
    )
    return 200, {
        "requested": True,
        "tag": request.tag,
        "message": f"Deploy of {request.tag} requested.{ended_note} The next pass, a minute "
        "away at most, deploys it even with turns running.",
    }


def view(*, now: int | None = None) -> dict[str, Any]:
    """The request's state for ``deploy_status``: none, pending, taken, expired, served or held.

    ``served`` is a request for the release the server already runs (an idle pass deployed it
    without asking), so it no longer waits.

    ``held`` is a pending request while a hold is in force: the hold wins, so the script
    leaves the pass alone until it ends.
    """
    at = int(time.time()) if now is None else now
    state, request = deploy_request.store().state(now=at)
    if request is None:
        return {"state": "none"}
    if state == "pending" and deploy_hold.store().read(now=at).hold is not None:
        state = "held"
    return {
        "state": state,
        "tag": request.tag,
        "age_s": max(0, at - request.at),
        "by": plain(request.by)[:SETTER_CAP],
    }


__all__ = ["KIND", "confirm", "prepare", "view"]
