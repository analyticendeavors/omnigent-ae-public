"""Repositories whose issues only the owner of the server's GitHub token may see.

``AE_OWNER_ONLY_REPOS`` (environment only, comma separated ``owner/repo``, any case, none by
default) lists them. Their issues are shown only while an area that knows who may see them has
claimed them with :func:`claim`; otherwise they reach no one. Fail closed: a predicate that
raises, or answers anything but ``True``, claims nothing. Pull requests are not affected.

No imports from this package, so anything may import it.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable

ENV = "AE_OWNER_ONLY_REPOS"
# The same pattern the Git list's reader accepts (github._REPO), so no readable entry is dropped.
_REPO = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*$")
_logger = logging.getLogger(__name__)
_claims: dict[str, Callable[[str], bool]] = {}
_pulls: frozenset[str] = frozenset()
_logged: set[object] = set()


def claim(area: str, predicate: Callable[[str], bool]) -> None:
    """*area* says which repositories it shows: *predicate* takes ``owner/repo``. The area's
    last claim replaces its earlier one, so a reloaded module cannot be outvoted by itself."""
    _claims[area] = predicate


def note_pulls(item_ids: frozenset[str]) -> None:
    """The ids the current held answer lists as pull request threads, which are never hidden."""
    global _pulls
    _pulls = item_ids


def aliased(typed: str, real: object) -> bool:
    """Whether the repository read as *typed*, which GitHub says is named *real*, must be hidden
    whatever is claimed: a listed one under another name, or one GitHub gave no name for."""
    names = listed()
    if not names:
        return False
    name = str(real or "").lower()
    return not name or (name != typed.lower() and name in names)


def listed() -> frozenset[str]:
    """The repositories of the setting, in lower case. A malformed entry is dropped."""
    out = set()
    for entry in (os.environ.get(ENV) or "").split(","):
        name = entry.strip()
        if _REPO.fullmatch(name):
            out.add(name.lower())
        elif name and name not in _logged:
            _logged.add(name)
            _logger.warning("%s: %r is not owner/repo; ignored", ENV, name)
    return frozenset(out)


def _claimed(name: str) -> bool:
    for predicate in list(_claims.values()):
        try:
            if predicate(name) is True:
                return True
        except Exception as exc:  # noqa: BLE001 (a failing area claims nothing)
            if predicate not in _logged:
                _logged.add(predicate)
                # The class only: a message could carry what must stay hidden.
                _logger.warning("%s: an area's check failed (%s)", ENV, type(exc).__name__)
    return False


def hidden_now() -> frozenset[str]:
    """The listed repositories no area claims: their issues must be hidden."""
    return frozenset(name for name in listed() if not _claimed(name))


def hidden(name: object) -> bool:
    """Whether the issues of repository *name* must be hidden now."""
    repo = str(name or "").lower()
    return repo in listed() and not _claimed(repo)


def hides_id(item_id: str) -> bool:
    """Whether *item_id*, as ``<source>:<owner/repo>#<n>``, is about a hidden repository.

    That shape is an issue or a community thread; a pull request of the Git card's own list has
    another and is never matched. A community pull request has it too, so one named by
    :func:`note_pulls` passes.
    """
    if item_id in _pulls:
        return False
    return hidden(item_id.partition(":")[2].rpartition("#")[0])
