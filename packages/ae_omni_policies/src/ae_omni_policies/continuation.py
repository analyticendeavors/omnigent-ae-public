"""Notes the server posts into a session to continue its own work, and how policies spot them.

Added 2026-10-21 with the merge watcher (:mod:`ae_omni_policies.merge_watch`).
When a pull request a session tracks is merged or closed, the server posts one
line into that session so it carries on (deletes the branch, checks the
deploy) without the owner typing "merged". That note is a user message on
``POST /v1/sessions/{id}/events``, so the request-phase policies see it like a
typed prompt. Two of them would stop it:

- the slot cap holds a prompt for approval when the session is not
  ``ae.status=working`` and the slots are full, and a merge usually lands
  after the session went to ``review``;
- the rabbit hole asks once a session passes four hours or 60 prompts, which
  a session waiting on a merge often has.

The child wake (:mod:`ae_omni_policies.child_wake`, 2026-10-28) posts a second
kind: when the owner answers a family child's prompt in the lead's action dock and the
lead is idle, one line (``Child prompt answered: <title> (<id>...): the user picked
<choice>.``) tells the lead to carry on. It passes the same
three gates for the same reason. (A lead handoff note was a third kind on 2026-10-29; the
sweep no longer posts one, so it is no longer recognized: a prompt that starts with its
words is an ordinary prompt.)

The queued Compact (:mod:`ae_omni_policies.compact_queue`, 2026-11-06) posts a third kind: the
save-your-notes prompt (:data:`COMPACT_PREP_TEXT`) it sends before the compact, plus a resume
note (:data:`COMPACT_RESUME_TEXT`) after it and a cancelled note (:data:`COMPACT_CANCELLED_TEXT`)
when it gives up after the save prompt went in. Each is matched whole, so words added before
it make it an ordinary prompt.

Auto-resume (:mod:`ae_omni_policies.background_shells`, 2026-11-23) posts a fourth kind,
:data:`BACKGROUND_RESUME_TEXT`, into an idle chat whose background shell a host restart killed.
It is matched whole as well.

A merge note is neither a new task nor another turn of the owner's, so the slot cap
lets it through without claiming a slot, and the rabbit hole and the fork
classifier abstain on it (no turn counted, no model call).

The note is recognized by its text, because that is all every enforcement site
shares: the server's input gate passes ``{"user_content": ...}`` and the
native harness hooks pass the bare prompt string
(:func:`omnigent.policies.schema.request_user_text`). Anyone who can post into
a session can start a message with the same words; what that buys is one prompt
past the slot cap without a slot, the same reach as typing ``ride unparked``
and smaller (no overflow label), so the text is the marker rather than a
secret.
"""

from __future__ import annotations

import re

#: Every note the merge watcher posts starts with this.
MERGE_WATCH_PREFIX = "Merge watcher: "
_MERGE_WATCH = re.compile(r"^Merge watcher: PR #[1-9][0-9]* \(")
#: Every note the child wake posts starts with this (2026-10-28).
CHILD_WAKE_PREFIX = "Child prompt answered: "
#: Caps of the note's title and picked label; :mod:`ae_omni_policies.child_wake` cuts to them.
TITLE_CAP = 60
PICK_CAP = 80
_CHILD_WAKE = re.compile(
    rf"^Child prompt answered: [^\n]{{1,{TITLE_CAP}}} \([0-9A-Za-z_]{{4}}\.\.\.\): "
    rf"(?:the user|[A-Z][A-Za-z]*) picked [^\n.]{{1,{PICK_CAP}}}\.$"
)


#: The prompt the queued Compact posts so the chat saves its notes before compacting.
COMPACT_PREP_TEXT = (
    "Compaction runs right after this turn. Save anything worth keeping to memory or a handoff "
    "note now: decisions and why, open work, file paths, what to do next. Do not start new "
    "steps in this turn and do not compact yourself; your work resumes after the compact. "
    "Start your reply with 'ready' on its own line if nothing is in flight, or 'ready, resume' "
    "if work is still running (subagents, builders, open steps)."
)
#: Reply the chat gives to ask for the resume note.
COMPACT_RESUME_REPLY = "ready, resume"
#: Posted once after the compact, only when the chat answered :data:`COMPACT_RESUME_REPLY`.
COMPACT_RESUME_TEXT = (
    "Compaction finished. Carry on with the work that was in flight; "
    "your saved notes have the detail."
)
#: Posted when a compact is cancelled after the save prompt already reached the chat.
COMPACT_CANCELLED_TEXT = (
    "Compaction was cancelled and nothing was compacted; carry on with the work you had."
)
#: Posted by auto-resume into an idle chat whose background shell a host restart killed
#: (:mod:`ae_omni_policies.background_shells`, 2026-11-23).
BACKGROUND_RESUME_TEXT = (
    "The host restarted after your last turn and killed the background shell work it left "
    "running. Check what finished, rerun what did not, and carry on."
)
#: Posted by the deploy wrap-up loop (:mod:`ae_omni_policies.deploy_wrapup`, 2026-11-27) to a
#: session that stopped for a restart, once the deploy has finished.
WRAPUP_DONE_TEXT = (
    "The deploy you were warned about is finished and the box restarted. Carry on with the "
    "work you stopped; your saved notes have the detail."
)
#: The same, when the deploy did not finish cleanly: a failed health check that was rolled back,
#: or a failed host rebuild with the server healthy on the new tag. One text, true for both.
WRAPUP_FAILED_TEXT = (
    "The deploy you were warned about did not finish cleanly. Carry on with the work you "
    "stopped; your saved notes have the detail."
)
#: The same, when the deploy was postponed (a hold, or the wait ran out without a result).
WRAPUP_POSTPONED_TEXT = (
    "The deploy you were warned about was postponed and has not happened. Carry on with the "
    "work you stopped; your saved notes have the detail."
)
#: Posted on weekdays at the brief time into each owner's master chat
#: (:mod:`ae_omni_policies.master_notes`, 2026-11-28). One fixed sentence: nothing another
#: session wrote ever goes into it. ``agents/orchestrator/agent.yaml`` matches it whole.
MORNING_BRIEF_TEXT = "Morning brief: give me the morning brief."
_COMPACT_NOTES = frozenset(
    {
        MORNING_BRIEF_TEXT,
        COMPACT_PREP_TEXT,
        COMPACT_RESUME_TEXT,
        COMPACT_CANCELLED_TEXT,
        BACKGROUND_RESUME_TEXT,
        WRAPUP_DONE_TEXT,
        WRAPUP_FAILED_TEXT,
        WRAPUP_POSTPONED_TEXT,
    }
)


def is_system_continuation(text: str) -> bool:
    """Whether *text* is a note the server posted to continue existing work.

    :param text: The request's user text (``request_user_text``).
    :returns: ``True`` for a merge watcher note, a child wake note, one of the Compact notes,
        the background resume note, one of the three deploy wrap-up wake texts or the
        morning brief prompt.
    """
    head = text.strip()
    return (
        _MERGE_WATCH.match(head) is not None
        or _CHILD_WAKE.match(head) is not None
        or head in _COMPACT_NOTES
    )


__all__ = [
    "BACKGROUND_RESUME_TEXT",
    "CHILD_WAKE_PREFIX",
    "COMPACT_CANCELLED_TEXT",
    "COMPACT_PREP_TEXT",
    "COMPACT_RESUME_REPLY",
    "COMPACT_RESUME_TEXT",
    "MERGE_WATCH_PREFIX",
    "MORNING_BRIEF_TEXT",
    "PICK_CAP",
    "TITLE_CAP",
    "WRAPUP_DONE_TEXT",
    "WRAPUP_FAILED_TEXT",
    "WRAPUP_POSTPONED_TEXT",
    "is_system_continuation",
]
