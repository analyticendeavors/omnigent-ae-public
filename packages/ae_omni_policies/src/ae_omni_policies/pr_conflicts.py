"""A pull request that conflicts with its base branch (2026-12-10).

The merge watcher already reads GitHub's mergeability every 10 seconds; this is what it keeps of
that read and the one fixed line the Fix conflicts button sends. The ETag of
``GET /repos/{repo}/pulls/{n}`` changes on any push to the repository (the body carries the
repository's ``pushed_at``), for drafts too, so a base branch that moves is read again and no
second, slower poll is needed.

The entries are kept under their own key of the watcher's state file, not on its records, so a
rollback to a release without them still loads every watched pull request.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

#: How long one head of one pull request is not asked about again.
COOLDOWN_S = 5 * 60
#: How long a conflict waits before it counts as the user's, so the chat can act first. The Fix
#: conflicts button does not wait for it (2026-12-23).
GRACE_S = 10 * 60
#: How long a sent Fix conflicts counts as the chat's to finish at one head: the card leaves Your
#: move for this long, then comes back asking again (2026-12-17).
FIX_WAIT_S = 30 * 60


def reading(pull: Mapping[str, Any]) -> bool | None:
    """Whether *pull* conflicts; ``None`` while GitHub has not worked it out.

    ``mergeable`` is what counts: GitHub's ``mergeable_state`` says ``draft`` for every draft.
    """
    if pull.get("mergeable") is False or pull.get("mergeable_state") == "dirty":
        return True
    return False if pull.get("mergeable") is True else None


def entry(before: Mapping[str, Any], pull: Mapping[str, Any], now: float) -> dict[str, Any]:
    """What to keep of an open *pull*; an unknown read keeps the last value at the same head.

    A new head that GitHub has not worked out yet is unknown (``None``), not the old head's
    conflict: right after a fix is pushed the card would come back for 10 to 20 seconds. Its
    ``since`` is kept meanwhile, so a new head that still conflicts keeps the earlier start and
    no second grace period.
    """
    head, base = pull.get("head") or {}, pull.get("base") or {}
    value = reading(pull)
    if value is not None:
        conflict = value
    elif not head.get("sha") or head.get("sha") == before.get("head"):
        conflict = before.get("conflict")
    else:
        conflict = None
    if conflict:
        since = before.get("since") or now
    elif value is None:
        since = before.get("since")  # unknown: neither a start nor an end
    else:
        since = None
    return {
        **before,
        "conflict": conflict,
        "since": since,
        "head": head.get("sha") or before.get("head"),
        "base": base.get("ref") or before.get("base"),
        "author": (pull.get("user") or {}).get("login"),
        # A deleted fork has no head repository, so it counts as one.
        "fork": (head.get("repo") or {}).get("full_name")
        != (base.get("repo") or {}).get("full_name"),
    }


def fixing(held: Mapping[str, Any], now: float) -> bool:
    """Whether a Fix conflicts sent for the current head is still the chat's to finish."""
    sent = held.get("sent_at")
    return bool(
        held.get("conflict")
        and sent
        and held.get("sent_head")
        and held.get("sent_head") == held.get("head")
        and now - sent < FIX_WAIT_S
    )


def ours(held: Mapping[str, Any], authors: Collection[str]) -> bool:
    """Whether the branch is one a chat may push to: this repository, an author of ours."""
    author = str(held.get("author") or "").lower()
    return not held.get("fork") and author in {login.lower() for login in authors}


def fix_text(repo: str, number: int, base: str, url: str) -> str:
    """The line Fix conflicts sends; :mod:`ae_omni_policies.continuation` knows its start."""
    return (
        f"Fix conflicts: PR #{number} ({repo}) conflicts with {base}. {url} Merge {base} into "
        "its branch (no force push), run the gate again, push, then report."
    )
