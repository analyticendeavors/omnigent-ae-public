"""When the owner's look approval carries to a new head (2026-12-31).

Any push used to void the approval, also one that only touched tests or server code, so the owner
was asked to look at the same screens again. They approved this rule: it carries only when the new
head is plainly the head they saw plus commits that touch no screen, and any doubt voids it as
before. The worst outcome is a carried approval for a screen they did not see.

:func:`prove` is the whole rule. It compares from the head the owner saw, never from one the
approval was carried to, and answers a proof only when all of these hold:

1. The pull request is open, its base and head repository are the one in its URL, and no label
   on it is named ``needs-look`` (any case).
2. GitHub's compare says ``ahead``, behind by none, and lists fewer than :data:`FILES_CAP` files
   (its limit, where a longer list is cut off).
3. Every file's name and previous name is of a kind that is not a screen
   (:data:`_NOT_A_SCREEN`), matches none of the repository's ``ui_paths`` in the ``ae-merge``
   policy (:func:`git_mode.look_policy`), and is no core patch or upstream pin (:data:`_CORE`).

An approval that carried is weaker than one the owner gave on that head: a ``needs-look`` label
(:func:`asks_look`) or a look card filed for the pull request voids it at any time, and the
gate's read answers it only from a read of GitHub made for that answer. A new base branch alone
voids no look, carried or not, because the look is of the branch's own build.

An approval a Merge for me press wrote never carries: that press covers one commit. An answer
GitHub could not give, an odd field or a spent budget is no proof. The store checks the proof
against the approval it holds (:func:`git_mode._void_stale`).

The compare is read as the server's own account, on the created checks' budget
(:data:`git_mode_pulls.SCAN_BUDGET`). A pull request the GitHub App read may only refuse a merge,
so it is read again as that account, never from the cache or a read already in flight, before
it can prove anything.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Mapping
from typing import Any

from ae_omni_policies import git_mode, git_mode_created, git_mode_pulls, github, prs

_logger = logging.getLogger(__name__)

#: GitHub's compare lists at most this many files, so a list this long may be cut off.
FILES_CAP = 300
#: The most compares remembered. What lies between two commits never changes.
REMEMBER_MAX = 128

_SHA = re.compile(r"[0-9a-f]{40}")
_CORE = re.compile(r"patches/.*\.patch|upstream(/.*)?|upstream\.lock", re.IGNORECASE)
#: Python modules that hold page markup; a test finds any other one under ``packages/``.
PAGE_PYTHON = ("streams_site.py",)
#: The only kinds of file a carry may change, by whole path: tests, notes, this repository's
#: server code (``packages/``; elsewhere Python also builds pages), shell scripts and workflows.
#: Screens also live in files no ``ui_paths`` glob names (page data, package files, builders), so
#: a kind missing here voids. Python that draws is no such kind: :data:`PAGE_PYTHON`, and the
#: whole extension package (its navigation labels and icons).
_NOT_A_SCREEN = re.compile(
    r"(.*/)?(tests?|__tests__)/.+"
    r"|(.*/)?[^/]+\.(test|spec)\.[cm]?[jt]sx?"
    r"|(docs/(.*/)?)?[^/]+\.md"
    r"|packages/(?!ae_omni_extension/)(.*/)?"
    rf"(?!({'|'.join(map(re.escape, PAGE_PYTHON))})$)[^/]+\.py"
    r"|.+\.sh"
    r"|\.github/.+"
)
_NOT_AHEAD = ("behind", "diverged", "identical")

# (repository, seen, head) -> every file name between them; None when it is not plainly ahead or
# the list may be cut off. The screens are matched on every ask, so a policy change counts.
_compares: dict[tuple[str, str, str], tuple[str, ...] | None] = {}


def reset() -> None:
    """Forget every remembered compare (tests)."""
    _compares.clear()


class _Odd(ValueError):
    """An answer without the shape the rule needs: nothing is proven and nothing remembered."""


def _names(found: Mapping[str, Any]) -> tuple[str, ...] | None:
    """Every name and previous name in the compare *found*, or ``None`` for a plain no.

    :raises _Odd: A field is missing or not what GitHub documents.
    """
    status, behind, files = (found.get(key) for key in ("status", "behind_by", "files"))
    if status in _NOT_AHEAD:
        return None
    if status != "ahead" or type(behind) is not int or behind != 0 or not isinstance(files, list):
        raise _Odd("the compare has no readable status, count or file list")
    if len(files) >= FILES_CAP:
        return None
    names: list[str] = []
    for row in files:
        if not isinstance(row, Mapping):
            raise _Odd("a file row is not an object")
        named = [row.get("filename")]
        if "previous_filename" in row or row.get("status") == "renamed":
            named.append(row.get("previous_filename"))
        for name in named:
            # A line break in a name would slip past the globs, whose ``.`` stops at one.
            if not isinstance(name, str) or not name or not name.isprintable():
                raise _Odd("a file row has no readable name")
            names.append(name)
    return tuple(names)


async def _changed(repo: str, seen: str, head: str) -> tuple[str, ...] | None:
    """:func:`_names` of *seen*...*head*, remembered; ``None`` too when it cannot be read now."""
    key = (repo, seen, head)
    if key in _compares:
        return _compares[key]

    async def fetch(_key: str) -> dict[str, Any] | None:
        settings = github.GitHubSettings.from_env()
        if not settings.configured:
            return None
        async with github.GitHubClient(settings, app_reads=False) as client:
            return {"names": _names(await client.compare(repo, seen, head))}

    read = await git_mode_pulls.read(f"carry:{repo}:{seen}:{head}", fetch, budget="scan")
    if read.pull is None:
        return None  # failed, odd or over budget: not remembered
    while len(_compares) >= REMEMBER_MAX:
        del _compares[next(iter(_compares))]
    _compares[key] = read.pull["names"]
    return _compares[key]


def asks_look(pull: Mapping[str, Any]) -> bool:
    """Whether *pull*, GitHub's record, has a label named ``needs-look`` (any case), or labels
    that cannot be read: a look approval that carried does not outlive either."""
    try:
        return prs.needs_look_of([row["name"] for row in pull["labels"]], (), ())
    except (AttributeError, KeyError, TypeError):
        return True


def _head_of(pull: Mapping[str, Any]) -> str:
    return str((pull.get("head") or {}).get("sha") or "").lower()


async def prove(
    url: str, pull: Mapping[str, Any], *, by_app: bool = False
) -> git_mode.LookProof | None:
    """The proof that the look approval stored for canonical *url* still covers the head of
    *pull*, GitHub's record as just read (*by_app*: by the GitHub App), else ``None``. Reads the
    store once, and GitHub only when an approval of another head is stored. Never raises."""
    try:
        return await _prove(url, pull, by_app)
    except Exception as exc:  # noqa: BLE001 (any failure is no proof, and the approval is voided)
        _logger.warning(
            "git mode: could not check whether the look approval of %s carries: %s",
            url,
            type(exc).__name__,
        )
        return None


async def _prove(url: str, pull: Mapping[str, Any], by_app: bool) -> git_mode.LookProof | None:
    state = git_mode.shared_state()
    approval = (await asyncio.to_thread(state.snapshot))["approvals"].get(url)
    head = _head_of(pull)
    if approval is None or head == approval["head"] or prs.pull_state(dict(pull)) != "open":
        return None
    seen = approval.get("seen", approval["head"])
    parsed = prs.parse_pull_url(url)
    if (
        parsed is None
        or approval["card"] == git_mode.MERGE_FOR_ME_CARD
        or head == seen  # a force-push back after a carry, or a read from before it
        or not (_SHA.fullmatch(seen) and _SHA.fullmatch(head))
    ):
        return None
    repo = parsed[0].lower()
    screens = git_mode.look_policy(repo)
    if not screens:
        return None  # unreadable, or no list of screens to hold the files against
    if by_app:
        fresh = await git_mode_pulls.read(
            url, git_mode_created.github_pull, budget="scan", fresh=True
        )
        pull = fresh.pull or {}
    if (
        prs.pull_state(dict(pull)) != "open"
        or _head_of(pull) != head
        or git_mode_created._repo_of(pull.get("base")) != repo
        or git_mode_created._repo_of(pull.get("head")) != repo
        or asks_look(pull)
    ):
        return None
    names = await _changed(repo, seen, head)
    if names is None or prs.needs_look_of((), names, screens):
        return None
    if any(_CORE.fullmatch(name) or not _NOT_A_SCREEN.fullmatch(name) for name in names):
        return None
    return git_mode.LookProof(url, seen, head)


__all__ = ["FILES_CAP", "PAGE_PYTHON", "REMEMBER_MAX", "asks_look", "prove", "reset"]
