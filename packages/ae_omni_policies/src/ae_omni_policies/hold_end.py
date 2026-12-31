"""Ending a deploy hold from the master chat, behind the owner's own click (2026-11-28).

Ending a hold lets the next pass restart the box over working sessions, and the master chat
reads text other people wrote, so its agent's word is not enough. Same shape as
:mod:`ae_omni_policies.deploy_now`, both answered as ``(status, body)``:

- :func:`prepare`: for the caller's registered master chat (the relay's refusals), reports the
  cases that need no pop-up (no hold; a hold not set through this master chat by this caller,
  which is ended in Admin Center) and otherwise builds the frame and opens a ticket of kind
  ``hold_end``: the hold's end and setter, one fixed sentence that a waiting release then
  deploys by the usual rules, the hold it would put back, and the ticket's reference. Two
  choices carrying the reference; keeping the hold is a closing value.
- :func:`confirm`: takes only the ticket. It refuses (409) unless the ticket is the caller's
  open ``hold_end`` ticket with the recorded pick "end the hold", the master chat is still the
  caller's, and the hold in force is exactly the one named (same end, same setter, set via the
  master chat). Then it ends the hold as :meth:`DeployHoldStore.end_via_master` does, restoring a
  covered hold that still runs. A failure after the claim and before the change gives the
  ticket back, and so does an end that ended nothing because the hold changed in between:
  that one answers 409 and says nothing was ended.
"""

from __future__ import annotations

import time
from typing import Any

from ae_omni_policies import deploy_hold, owner_confirm, relay
from ae_omni_policies.deploy_now import NOTE, SETTER_CAP
from ae_omni_policies.question_shape import plain

KIND = "hold_end"
END = "End the hold"
KEEP = "Keep the hold"
FIXED = "A release that is waiting then deploys by the usual rules."

Result = tuple[int, dict[str, Any]]


def _no(status: int, message: str) -> Result:
    return status, {"message": message}


def _who(name: str) -> str:
    return plain(name)[:SETTER_CAP]


def _covers_line(hold: deploy_hold.Hold, now: int | None) -> str:
    covers = hold.covers
    if covers is None or covers.until <= (time.time() if now is None else now):
        return ""
    return (
        f"\nThe hold until {deploy_hold.clock(covers.until)} set by {_who(covers.by)} "
        "stays in force."
    )


def prepare(
    user_key: str, who: str | None, store: Any, caller: str, *, now: int | None = None
) -> Result:
    """Open a hold-end ticket for *caller*'s master chat, or say why none is needed."""
    master_id, refusal = relay.usable_master(user_key, who, store)
    if refusal is not None or master_id is None:
        return refusal or _no(409, "You have no master chat yet.")
    hold = deploy_hold.store().read(now=now).hold
    if hold is None:
        return 200, {"ticket": False, "message": "No hold is on."}
    if hold.via != deploy_hold.VIA_MASTER or hold.set_by != caller:
        return 200, {
            "ticket": False,
            "message": f"The hold until {deploy_hold.clock(hold.until)} was set by "
            f"{_who(hold.set_by)} and not through your master chat. End it in Admin Center, "
            "Deploys."
            + (
                " It is a chat hold and ends by itself when that chat goes idle."
                if hold.kind == deploy_hold.KIND_CHAT
                else ""
            ),
        }

    def build(nonce: str) -> tuple[str, list[str], list[str]]:
        end, keep = f"{END} (ref {nonce})", f"{KEEP} (ref {nonce})"
        message = (
            f"End the deploy hold? · ref {nonce}\n"
            f"The hold ends at {deploy_hold.clock(hold.until)}, set by {_who(hold.set_by)}.\n"
            f"{FIXED}{_covers_line(hold, now)}\n{NOTE}"
        )
        return message, [end, keep], [keep]

    try:
        ticket = owner_confirm.open_ticket(
            KIND, user_key, master_id, build, {"until": hold.until, "set_by": hold.set_by}
        )
    except owner_confirm.TicketError as exc:
        return _no(429, str(exc))
    return 200, {
        "ticket": True,
        "id": ticket.id,
        "message": ticket.message,
        "options": list(ticket.options),
    }


def confirm(
    user_key: str,
    who: str | None,
    store: Any,
    ticket_id: str,
    caller: str,
    *,
    now: int | None = None,
) -> Result:
    """End the named hold against the recorded pick (ticket only); see the module docstring."""
    ticket = owner_confirm.get(ticket_id, KIND, user_key)
    if ticket is None:
        return _no(404, "No such ticket. Ask to end the hold again.")
    # Observers run as background tasks: the pick may land a moment after the click.
    owner_confirm.wait_for_pick(ticket, relay.PICK_WAIT_S)
    state = ticket.state()
    if state != "open":
        return _no(409, f"That pop-up's ticket is {state}. Ask to end the hold again.")
    if why := owner_confirm.refuse_unclicked(ticket, "Nothing was ended."):
        return _no(409, why)
    picked = ticket.picked
    if picked is None or picked in ticket.closing or picked not in ticket.options:
        return _no(409, "No end-the-hold pick from the master chat pop-up was recorded.")
    master_id, refusal = relay.usable_master(user_key, who, store)
    if refusal is not None:
        owner_confirm.close(ticket)
        return refusal
    if master_id != ticket.master_id:
        owner_confirm.close(ticket)
        return _no(409, "The master chat changed since the pop-up was shown. Ask again.")
    hold = deploy_hold.store().read(now=now).hold
    if (
        hold is None
        or hold.until != ticket.data["until"]
        or hold.set_by != ticket.data["set_by"]
        or hold.via != deploy_hold.VIA_MASTER
        or hold.set_by != caller
    ):
        return _no(409, "The deploy hold changed since the pop-up was shown. Ask again.")
    if not owner_confirm.claim(ticket):
        return _no(409, "That pop-up's ticket was already used. Ask to end the hold again.")
    try:
        end = deploy_hold.store().end_via_master(caller, until=ticket.data["until"], now=now)
    except BaseException:
        owner_confirm.release(ticket)
        raise
    if end.kind not in ("ended", "restored"):
        owner_confirm.release(ticket)
        return _no(409, "The deploy hold changed since the pop-up was shown. Nothing was ended.")
    restored = end.kind == "restored" and end.now is not None
    message = (
        f"Your hold ended. The hold set by {_who(end.now.set_by)} stays until "
        f"{deploy_hold.clock(end.now.until)}."
        if restored and end.now is not None
        else "Your hold ended. Deploys are no longer held."
    )
    return 200, {"ended": True, "restored": restored, "message": message}


__all__ = ["KIND", "confirm", "prepare"]
