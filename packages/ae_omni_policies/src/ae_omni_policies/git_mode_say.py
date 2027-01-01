"""Tell a chat at once that its pull request's branch was never claimed (2026-12-31).

A chat that opens a pull request from a branch it did not claim keeps the ``ask`` seed, and used
to find that out only at merge time. The background scan hands the ``created`` claims the creator
check refused to :func:`say_unclaimed`, which posts one note into the lead chat. It only reads
and marks its own record (:func:`git_mode.take_note`): no mode, floor or seed changes here.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable

from ae_omni_policies import git_mode, git_mode_created, git_mode_pulls, merge_watch
from ae_omni_policies.continuation import unclaimed_branch_text

_logger = logging.getLogger(__name__)


async def say_unclaimed(
    state: git_mode.GitModeState,
    refused: Iterable[tuple[str, str]],
    since: float,
    post: merge_watch.Post,
) -> None:
    """For each ``(session id, pull request URL)`` in *refused*, post the note once if it is
    owed (:func:`_owed`). *since*: :func:`git_mode.note_since`. Never raises."""
    for session_id, pr in refused:
        try:
            lead = await _owed(state, session_id, pr, since)
            if lead is None:
                continue
            outcome = await post(lead, unclaimed_branch_text(pr))
            if outcome != "posted":
                _logger.warning(
                    "git mode: the unclaimed branch note for %s did not reach %s (%s)",
                    pr,
                    lead,
                    outcome,
                )
        except Exception:  # noqa: BLE001 (a note never breaks the scan)
            _logger.warning(
                "git mode: could not tell %s about its branch for %s",
                session_id,
                pr,
                exc_info=True,
            )


async def _owed(
    state: git_mode.GitModeState, session_id: str, pr: str, since: float
) -> str | None:
    """The lead to post to, its record already taken; ``None`` for no note. A pull request
    GitHub cannot show now is left for the next pass."""
    from omnigent.runtime import get_conversation_store

    repos = git_mode.policy_repos()
    if repos is None:
        return None
    store = get_conversation_store()
    held = await asyncio.to_thread(git_mode.resolve, session_id, store, state)
    if held.mode == "ask":
        return None  # the merge asks anyway; a later looser mode makes the note matter
    lead = held.lead_id
    # Everything the store alone rules out, before GitHub is asked.
    if not await asyncio.to_thread(git_mode.note_due, state, pr, lead, since):
        return None
    read = await git_mode_pulls.read(pr, git_mode_created.github_pull, budget="scan")
    pull = read.pull
    if pull is None:
        return None
    base = git_mode_created._repo_of(pull.get("base"))
    head = git_mode_created._head_ref(pull)
    opened = git_mode_created._epoch(pull.get("created_at"))
    if base is None or head is None or opened is None:
        return None
    chain, claims = await asyncio.to_thread(git_mode.claims_of, state, session_id)
    # The branch evidence the creator check reads: with it, the check failed for another reason.
    branches = await asyncio.to_thread(git_mode_created._chain_branches, chain)
    conv = await asyncio.to_thread(git_mode_created._conversation, session_id)
    # A settled "no note" is recorded too, so GitHub is not asked about it every pass.
    silent = (
        pull.get("state") != "open"
        or opened < since
        or base not in repos
        or git_mode.claim_key(base, head) in claims
        or (head, base) in branches
        or git_mode_created.matches(conv, pull)
    )
    if not await asyncio.to_thread(git_mode.take_note, state, store, pr, lead) or silent:
        return None
    return lead


__all__ = ["say_unclaimed"]
