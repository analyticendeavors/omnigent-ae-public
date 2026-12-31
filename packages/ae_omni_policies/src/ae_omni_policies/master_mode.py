"""The master chat's modes, and the checks behind Steer and Away merges (2026-12-03).

Four modes: ``off`` (nothing wakes or posts into the master chat on its own; it answers only when
the owner writes), ``ask`` (nothing runs without the owner's yes), ``steer`` (the master chat may
resume, re-brief and close the sessions it started, with server-written texts only) and ``away``
(steer plus merges through ``ae-merge``, until an end time). Only the owner's own browser click
sets a mode (``POST /v1/ae/master-chat/mode`` depends on ``require_browser_caller``); the master
chat has no tool that sets or extends one, and the server caps Away at 24 hours. Away ends at its
end time or when the owner writes in the master chat, whichever comes first, and then returns to
the mode held before it (Ask first for a window stored before that was recorded). A tap on one of
a question card's own buttons is not the owner writing (2026-12-11): the master chat's card asking
"is Away on?" was answered 3 seconds after Away was set, and that answer ended the window, so
every overnight merge was refused. A free-text card answer still ends Away.

Off is enforced here, not in the prompt: every path that posts into the master chat by itself
asks :func:`off` first and skips (never queues) while it is on, so leaving Off floods nothing.

This module holds the decisions as plain functions so the routes stay thin and every refusal has
a test. Each returns ``(ok, reason)``; the reason is the sentence the tool shows the model.

Merge checks (all server-side, none from the model): mode is away and now is before the end
time; the pull request is open, its branch is in the base repository (a fork is refused); its
head SHA matches a review the server counted (``report_review`` with ``pr`` and ``head_sha``) with
at least :data:`MIN_REVIEWERS` reviewers; and fewer than ``MASTER_MERGE_CAP`` merges were made in
this window. ``ae-merge`` then runs its own gates.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Any

from ae_omni_policies import master_actions, master_chat, prs

_logger = logging.getLogger(__name__)

#: Most rows the "While you were away" card lists (the rest are counted).
SUMMARY_ROWS = 8
SUMMARY_FIELD_CAP = 120

#: Fewest reviewers a counted review needs before the server backs an Away merge (ae-merge asks
#: the same of the review record).
MIN_REVIEWERS = 2
#: ``ae-merge`` exit code that means "ask the owner".
EXIT_ASK = 2

#: The three outcomes ``merge_pr`` reports; the server accepts no other.
MERGE_RESULTS = ("merged", "asks the owner", "failed")
#: How the log names a merge whose merged head was not the head the server checked.
UNCHECKED_HEAD = "merged-unchecked-head"
_SESSION_ID = re.compile(r"[0-9a-f]{32}")
_FULL_SHA = re.compile(r"[0-9a-f]{40}")
_MD_SPECIAL = re.compile(r"([\\`*_\[\]()<>#|~!{}])")

STEER_ACTIONS = ("resume", "rebrief", "reference")
RESUME_TEXT = "Continue where you stopped. If you were waiting on something, say what."
REBRIEF_TEXTS = {
    "conflict": "Your pull request {pr} has a merge conflict with its base. Resolve it and push.",
    "ci": "Your pull request {pr} has failing checks. Read the failure, fix it and push.",
    "review": "Your pull request {pr} has review findings still open. Fix them and push.",
}


def canonical_pr(url: str | None) -> str | None:
    """``https://github.com/{owner/repo}/pull/{n}`` rebuilt from the parsed URL, or ``None``.

    Nothing the caller wrote beyond the repository and number survives: no query, fragment,
    trailing path or line break, so the logged, compared and posted URL is always this one.
    """
    raw = url or ""
    if not raw or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in raw):
        return None
    parsed = prs.parse_pull_url(raw)
    if parsed is None:
        return None
    repo, number = parsed
    return f"https://github.com/{repo}/pull/{number}"


def log_target(target: str) -> str:
    """A target fit for the log and the card: a canonical pull request URL or a session id."""
    if _SESSION_ID.fullmatch(target or ""):
        return target
    return canonical_pr(target) or "(invalid)"


def full_sha(sha: object) -> bool:
    return isinstance(sha, str) and _FULL_SHA.fullmatch(sha) is not None


def md_plain(text: object) -> str:
    """*text* on one line with markdown's marks escaped, so it draws as the characters it is."""
    flat = " ".join(str(text or "").split())
    return _MD_SPECIAL.sub(r"\\\1", flat)


def current(user: str, now: float | None = None) -> dict[str, Any]:
    """*user*'s mode now (Away past its end time reads as the mode held before it)."""
    return dict(master_chat.store().mode(user, now))


def off(user: str, now: float | None = None) -> bool:
    """Whether *user*'s master chat is Off: nothing may post into it or wake it on its own.
    *user* is the registry key (``router._master_key``). Blocking (reads the state file once)."""
    return current(user, now).get("mode") == "off"


def master_off(session_id: str | None) -> bool:
    """Whether *session_id* is a registered master chat whose owner set Off: the check for a
    path that knows only the session it posts into. Blocking (reads the state file once)."""
    if not session_id:
        return False
    keys = [k for k, v in master_chat.store().entries().items() if v == session_id]
    return any(off(k) for k in keys)


def away_active(user: str, now: float | None = None) -> bool:
    held = current(user, now)
    return held.get("mode") == "away" and float(held.get("until") or 0) > (now or time.time())


def _ago(seconds: float) -> str:
    minutes = max(0, int(seconds // 60))
    if minutes < 120:
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    return f"{minutes // 60} hours"


def away_refusal(user: str, now: float) -> str:
    """The refusal when Away is not on, naming how the last window ended when the store knows,
    so the model can tell the owner why (the store keeps it until the next click)."""
    base = "Merging is only allowed while the owner has Away on."
    ended = current(user, now).get("away_ended")
    if isinstance(ended, dict):
        ago = _ago(now - float(ended.get("at") or now))
        if ended.get("by") == master_chat.ENDED_BY_OWNER:
            base += (
                f" Away ended {ago} ago because the owner wrote in the master chat after "
                "turning it on."
            )
        elif ended.get("by") == master_chat.ENDED_BY_TIME:
            base += f" Away reached its end time {ago} ago."
    return f"{base} Put it on the morning list."


def steer_allowed(user: str, now: float | None = None) -> bool:
    return current(user, now).get("mode") in ("steer", "away")


def check_steer(
    user: str, action: str, target: str, pr: str | None, problem: str | None
) -> tuple[bool, str]:
    """Whether a Steer *action* on *target* may run, and the server-written text to send."""
    if action not in STEER_ACTIONS:
        return False, f"action must be one of {', '.join(STEER_ACTIONS)}."
    if not steer_allowed(user):
        return False, "Steer is off. The owner turns it on in the side panel; ask them instead."
    if not master_chat.store().is_started(user, target):
        return (
            False,
            "That session was not started by this master chat, so Steer does not reach it.",
        )
    if action == "resume":
        return True, RESUME_TEXT
    url = canonical_pr(pr)
    if action == "reference":
        if url is None:
            return False, "reference needs the session's pull request URL, merged."
        return True, ""
    if problem not in REBRIEF_TEXTS or url is None:
        return False, "rebrief needs a pull request URL and a problem: conflict, ci or review."
    return True, REBRIEF_TEXTS[problem].format(pr=url)


#: What a pull request's card must show for each re-brief problem.
def rebrief_matches(problem: str | None, card: dict[str, Any]) -> bool:
    """Whether *card* (``prs.read_card``) shows the *problem* a re-brief names."""
    if card.get("state") != "open":
        return False
    if problem == "ci":
        return (card.get("ci") or {}).get("state") == "failing"
    if problem == "conflict":
        return (card.get("mergeable") or {}).get("state") == "conflicted"
    if problem == "review":
        return (card.get("review") or {}).get("state") == "changes_requested"
    return False


def check_merge(
    user: str,
    url: str,
    pull: dict[str, Any],
    head_at: float | None,
    now: float | None = None,
) -> tuple[bool, str]:
    """Whether the server backs an Away merge of canonical *url*, whose GitHub record is *pull*
    and whose head commit is dated *head_at* (epoch seconds; ``None`` when unreadable)."""
    now = time.time() if now is None else now
    if not away_active(user, now):
        return False, away_refusal(user, now)
    if canonical_pr(url) != url:
        return False, "That is not a pull request URL."
    if str(pull.get("state") or "") != "open":
        return False, "That pull request is not open."
    head = pull.get("head") or {}
    base = pull.get("base") or {}
    head_repo = str((head.get("repo") or {}).get("full_name") or "").lower()
    base_repo = str((base.get("repo") or {}).get("full_name") or "").lower()
    if not head_repo or head_repo != base_repo:
        return (
            False,
            "That branch is not in the base repository (a fork), so it waits for the owner.",
        )
    sha = str(head.get("sha") or "")
    opened = _epoch(pull.get("created_at"))
    if not full_sha(sha) or opened is None or head_at is None:
        return False, "Could not read the pull request's head commit, so no review counts."
    after = max(opened, head_at)
    if master_chat.store().counted_review(user, url, sha, after) < MIN_REVIEWERS:
        return False, (
            f"No review the server counted covers head {sha[:9]} with {MIN_REVIEWERS} reviewer "
            "sessions started after that commit. Run the review and call report_review with "
            "pr, head_sha and reviewer_sessions."
        )
    if not master_chat.store().take_merge(user, now, url=url, sha=sha):
        return (
            False,
            f"{master_chat.AWAY_MERGE_CAP} merges were made in this Away window; the rest wait.",
        )
    return True, sha


def _epoch(stamp: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def reviewer_ok(
    row: Any, lead_id: str, owned: bool, role_label: str | None, parent: str | None
) -> bool:
    """Whether session *row* counts as a reviewer of *lead_id*'s review: it exists, the lead's
    owner owns it (shared is not enough), it is not the lead, it is labelled reviewer AND it is
    a family child the lead started."""
    if row is None or not owned or getattr(row, "id", None) == lead_id:
        return False
    return role_label == "reviewer" and parent == lead_id


def _not_owner(text: str) -> bool:
    """Whether *text* is a server-posted prompt, never the owner's own words."""
    from ae_omni_policies.continuation import (
        MORNING_BRIEF_TEXT,
        is_child_report,
        is_system_continuation,
    )
    from ae_omni_policies.progress import CHECKIN_TEXT, SCHEDULED_WAKE_TEXT

    head = text.strip()
    return (
        head.startswith((MORNING_BRIEF_TEXT, CHECKIN_TEXT))
        or head == SCHEDULED_WAKE_TEXT
        or is_child_report(head)
        or is_system_continuation(head)
    )


#: How a question card's answer line starts (:func:`cards.answer_text`).
_ANSWER_LEAD = "Answer to your question "


class _ButtonAnswers:
    """The answer lines of *session_id*'s cards answered with one of their own buttons, read
    from the card store once, on the first line that could be one.

    Only an exact line counts: the stored answer, the card's own quoted question, and the
    ``[card id]`` ending the page adds (the server-side answer path posts the line without it).
    A read that fails, or falls back to the copy in memory, leaves the set empty, so the message
    counts as the owner's and Away ends.
    """

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self._lines: set[str] | None = None

    def _read(self) -> set[str]:
        from ae_omni_policies import cards

        lines: set[str] = set()
        try:
            state = cards.shared_state()
            with state.locked() as data:
                if state.read_failed:  # memory's copy may be stale: fail closed
                    return set()
                cards.purge(data["cards"], time.time())
                for card_id, card in data["cards"].items():
                    answer = card.get("answer")
                    if (
                        card.get("session_id") != self.session_id
                        or card.get("answered_at") is None
                        or not isinstance(answer, str)
                        or answer not in (card.get("choices") or [])
                    ):
                        continue
                    line = cards.answer_text(card, answer)
                    lines.update((line, f"{line} [card {card_id}]"))
        except Exception:  # noqa: BLE001 (fail closed: the message counts as the owner's)
            _logger.warning("master mode: could not read the question cards", exc_info=True)
        return lines

    def __contains__(self, text: object) -> bool:
        if not isinstance(text, str) or not text.startswith(_ANSWER_LEAD):
            return False
        if self._lines is None:
            self._lines = self._read()
        return text in self._lines


def _owner_input(content: Any, buttons: _ButtonAnswers | None = None) -> bool:
    """Whether a message's content blocks are the owner's: any non-text block counts, and text
    counts unless it is a server-posted prompt or a tap on one of a card's own buttons."""
    blocks = [b for b in content or [] if isinstance(b, dict)]
    if any(b.get("type") not in ("input_text", "text") for b in blocks):
        return bool(blocks)
    text = "\n".join(str(b.get("text") or "") for b in blocks)
    if buttons is not None and text.strip() in buttons:
        return False
    return bool(text.strip()) and not _not_owner(text)


def owner_wrote_since(session_id: str, since: float) -> bool:
    """Whether the owner wrote in master chat *session_id* after *since* (blocking), a message
    still queued for the next turn included. Server-posted prompts (merge watcher, child wake,
    child reports, Compact, wrap-up, background resume, done cleanup, the morning brief and
    check-ins) are not the owner, and neither is a tap on one of a question card's own buttons
    (:class:`_ButtonAnswers`)."""
    from omnigent.runtime import get_conversation_store, pending_inputs

    from ae_omni_policies.progress import MESSAGE_PAGES
    from ae_omni_policies.router import _is_injected

    buttons = _ButtonAnswers(session_id)
    if any(
        _owner_input(p.get("content"), buttons) for p in pending_inputs.snapshot_for(session_id)
    ):
        return True
    store = get_conversation_store()
    after: str | None = None
    for _ in range(MESSAGE_PAGES):
        page = store.list_items(session_id, limit=100, after=after, order="desc", type="message")
        for item in page.data:
            if float(getattr(item, "created_at", 0) or 0) <= since:
                return False
            data = getattr(item, "data", None)
            if getattr(data, "role", None) != "user" or _is_injected(data):
                continue
            if _owner_input(getattr(data, "content", None), buttons):
                return True
        if not page.has_more or not page.last_id:
            return False
        after = page.last_id
    return False


def summary_card(
    user: str, since: float, until: float | None, at: str
) -> tuple[str, dict[str, Any]] | None:
    """The "While you were away" note: its text and its card, built only from *user*'s own
    action log lines in the window ``since..until``, posted at clock time *at* (``HH:MM``).
    ``None`` when nothing was done.

    :raises master_actions.LogUnreadable: When the log cannot be read.
    """
    rows, total, refused, done = master_actions.summarize(user, since, until)
    if total == 0:
        return None
    title = f"While you were away: {done} done"
    if refused:
        title += f", {refused} refused"

    def cap(value: object) -> str:
        return str(value or "")[:SUMMARY_FIELD_CAP]

    # A merge whose merged head was not the checked one is always shown.
    flagged = [r for r in rows if r.get("action") == UNCHECKED_HEAD][-SUMMARY_ROWS:]
    rest = [r for r in rows if r.get("action") != UNCHECKED_HEAD]
    room = SUMMARY_ROWS - len(flagged)
    newest = rest[max(0, len(rest) - room) :] if room > 0 else []
    keep = {id(r) for r in flagged + newest}
    shown = [
        {
            "action": cap(r.get("action")),
            "target": cap(log_target(str(r.get("target") or ""))),
            "result": cap(r.get("result")),
        }
        for r in rows
        if id(r) in keep
    ]
    lines = [f"**Server note · {title}**"]
    lines += [
        f"- {md_plain(r['action'])}: {md_plain(r['target'])} ({md_plain(r['result'])})"
        for r in shown
    ]
    if total > len(shown):
        lines.append(f"- and {total - len(shown)} more, in the action log")
    card = {
        "v": 1,
        "kind": "away",
        "at": at,
        "total": total,
        "done": done,
        "refused": refused,
        "rows": shown,
        "more": total - len(shown),
    }
    return "\n".join(lines), card


UNREADABLE_TEXT = (
    "**Server note · While you were away: the action history could not be read**\n"
    "- The Away window ended, but the action log (/data/ae-master-actions.jsonl on the server) "
    "could not be read. Check the server log; the actions themselves are not lost."
)


async def away_tick(
    key: str, session_id: str, now: float, path: Path | None, tz: tzinfo | None = None
) -> None:
    """One pass from the master notes loop: end Away at its end time or on the owner's own
    message, then post a due summary once (write before post, as the other notes do)."""
    from ae_omni_policies import master_alerts

    store = master_chat.store()
    held = store.mode(key, now)  # an expired window ends here
    if held.get("mode") == "away":
        since = float(held.get("since") or 0)  # type: ignore[arg-type]
        if await asyncio.to_thread(owner_wrote_since, session_id, since):
            store.end_away(key, now)
    due = store.due_summary(key)
    if due is None:
        return
    since = float(due.get("since") or 0)  # type: ignore[arg-type]
    if store.mode(key, now).get("mode") == "off":
        # Away returned to Off: the summary is recorded as skipped, never posted (the action
        # log keeps every line), so it does not wake the chat later either.
        store.mark_summary(key, since, posted=True, skipped="off")
        _logger.info("master mode: the away summary for %s was skipped (Off)", session_id)
        return
    until = due.get("ended_at")
    clock = datetime.fromtimestamp(now, tz).strftime("%H:%M")
    try:
        built = await asyncio.to_thread(
            summary_card, key, since, float(until) if until is not None else None, clock
        )
    except master_actions.LogUnreadable:
        tries = int(due.get("tries") or 0) + 1  # type: ignore[call-overload]
        if tries < master_chat.SUMMARY_TRIES:
            store.mark_summary(key, since, posted=False)  # unknown: try on a later tick
            return
        store.mark_summary(key, since, posted=True)
        kind, item = await master_alerts._post(session_id, UNREADABLE_TEXT)
        if kind != "posted":
            _logger.warning("master mode: the unreadable-history note was not posted: %s", item)
        return
    if built is None:
        store.mark_summary(key, since, posted=True)  # nothing was done: nothing to say
        return
    text, card = built
    store.mark_summary(key, since, posted=True)
    kind, item = await master_alerts._post(session_id, text)
    if kind == "refused":  # a definite refusal tries again on a later tick, at most 3 times
        _logger.info("master mode: the away summary was refused (%s)", item)
        store.mark_summary(key, since, posted=False)
        return
    if kind != "posted":  # no answer: it may be out, so it is never sent twice
        _logger.warning("master mode: no answer posting the away summary: %s", item)
        return
    note = master_alerts._Note(text=text, card=card, shown=set())
    await master_alerts._keep_card(key, session_id, item, note, now, path)


def log(user: str, action: str, target: str, result: str) -> None:
    """One action log line; the target is kept only as a canonical URL or a session id."""
    master_actions.append(user, action, log_target(target), result)
