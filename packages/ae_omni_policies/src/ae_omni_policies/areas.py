"""Admin Center areas that plug into the shared server, and the registry that holds them.

An area is a module outside the shared code. It builds one :class:`Area` and calls
:func:`register`; shared code reads the registry at call time, or fills its tables with
:func:`on_area`, so it names no area and import order does not matter. :data:`MODULES` and
:func:`load` are the only place that names an area's module.

**Visibility fails closed.** A hook that says who may see something and raises means hidden. An
area that did not load claims no repository, so ``AE_OWNER_ONLY_REPOS`` (``owner_only.py``) keeps
its issues hidden. A hook that is not about visibility and raises leaves its own source unknown.

No imports from this package at runtime, so anything may import it.
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from types import ModuleType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fastapi import APIRouter

    from ae_omni_policies.admin_cards import Card

_logger = logging.getLogger(__name__)

#: The modules that each register one area when imported. A missing one is skipped.
MODULES: tuple[str, ...] = ("ae_private.area",)

#: The most checklist lines an area's ``step`` action addresses (the request body's bound).
STEPS_MAX = 40


@dataclass(frozen=True)
class Host:
    """The router's own helpers, for the routes an area mounts."""

    admin_only: Callable[..., Awaitable[Any]]
    viewer: Callable[..., Awaitable[tuple[str | None, tuple[str, ...], Any]]]
    missing: Callable[[str], Any]
    error: Callable[..., Any]
    not_found: Callable[[str], Any]
    #: Starts a background read of the Git card for one login.
    reread: Callable[[str | None], Any]
    #: ``start_chat(request, user, **fields)`` opens a chat of its own for the caller, with the
    #: fields of the router's ``SessionRequest``; one live chat per ``key``.
    start_chat: Callable[..., Awaitable[Any]]


@dataclass(frozen=True, kw_only=True)
class Area:
    """Everything shared code needs from one area. ``id`` names its source, card and row ids."""

    id: str
    name: str

    # ── Needs you ──
    kinds: tuple[str, ...]
    #: Line key to (name, kinds), as ``attention.LINES[source]``.
    lines: Mapping[str, tuple[str, tuple[str, ...]]]
    #: ``read(now, login)`` gives an ``attention.Reading``.
    read: Callable[[datetime, str | None], Awaitable[Any]]
    #: Item keys the page never gets.
    hidden_keys: frozenset[str] = frozenset()

    # ── dismissals ──
    worse: Callable[[Mapping[str, Any], Mapping[str, Any]], str | None]
    back_if: str
    #: When an item changes with no edit, so it comes back then at the latest.
    changes_at: Callable[[Mapping[str, Any], datetime], datetime | None]

    # ── the card and its setting ──
    card: Card
    #: The card the area's card is listed before.
    card_before: str
    #: Whether its setting is saved. Without it the source is off.
    configured: Callable[[Mapping[str, str] | None], bool]
    #: Editable variable to the rule that checks a typed value.
    rules: Mapping[str, Callable[[str], str]]
    #: Why a login may not change these values (a field name to value map), or ``None``.
    setting_refusal: Callable[[Mapping[str, Any], str | None], str | None]
    #: The Git card's read covers this area, so saving its card drops that read.
    reads_git: bool = False

    # ── the Git card's issue read ──
    #: Whether ``owner/repo`` is one the area shows.
    owns: Callable[[str], bool]
    #: The GraphQL query for an owned repository's issues.
    issue_query: str
    #: What is kept of one issue node, under the area's id.
    facts: Callable[[Mapping[str, Any]], Mapping[str, Any]]

    # ── visibility ──
    #: The held Git answer as shared issue lists may show it to a login.
    ship_view: Callable[[Mapping[str, Any], str | None], Mapping[str, Any]]
    #: Item ids only the owner may meet, in the held Git answer.
    private_ids: Callable[[Mapping[str, Any] | None], set[str]]
    #: The scope of a private row listed outside the area.
    own_scope: Callable[[str], str]
    may_log: Callable[[str, Mapping[str, Any] | None], bool]
    forgettable: Callable[[str, Mapping[str, Any] | None], bool]
    #: Whether an issue just read from GitHub (label names, text) is private.
    fresh_private: Callable[[Sequence[Any], str], bool]

    # ── actions on the shared issue action route ──
    actions: tuple[str, ...] = ()
    action_labels: Mapping[str, str] = field(default_factory=dict)
    #: The fingerprint an action was drawn with on a cached item, or ``None``.
    offered: Callable[[Mapping[str, Any], str, int | None], str | None]
    #: ``act(gh, item, action, repo, number, viewer, reference=..., step=...)``.
    act: Callable[..., Awaitable[dict[str, Any]]]
    #: Told that an action went through; ``True`` when the held Git read is now behind.
    acted: Callable[[str], bool]

    # ── routes and tests ──
    mount: Callable[[APIRouter, Host], None]
    reset: Callable[[], None]
    #: Modules with a ``TRANSPORT`` of their own, which a test suite keeps off the network.
    transports: tuple[ModuleType, ...] = ()


_areas: dict[str, Area] = {}
_listeners: list[Callable[[Area], None]] = []


def _tell(listener: Callable[[Area], None], area: Area) -> None:
    try:
        listener(area)
    except Exception:  # noqa: BLE001 (one area must not stop the server)
        _logger.warning("areas: %s was not wired in full", area.id, exc_info=True)


def register(area: Area) -> None:
    """Add *area*; the same id registered again replaces it."""
    _areas[area.id] = area
    for listener in list(_listeners):
        _tell(listener, area)


def on_area(listener: Callable[[Area], None]) -> None:
    """Call *listener* for every area registered already and for each one registered later."""
    _listeners.append(listener)
    for area in list(_areas.values()):
        _tell(listener, area)


def load() -> None:
    """Import every module of :data:`MODULES`. Safe to call again."""
    for name in MODULES:
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as exc:
            # Absent means the module or a parent package of it is not there, as in a
            # tree without that folder. Anything else missing is a fault inside it.
            if exc.name != name and not name.startswith(f"{exc.name}."):
                _logger.warning("areas: %s was not loaded", name, exc_info=True)
        except Exception:  # noqa: BLE001 (the server starts without it)
            _logger.warning("areas: %s was not loaded", name, exc_info=True)


def registered() -> tuple[Area, ...]:
    return tuple(_areas.values())


def by_id(area_id: object) -> Area | None:
    return _areas.get(str(area_id))


def ids() -> tuple[str, ...]:
    return tuple(_areas)


def for_action(action: str) -> Area | None:
    return next((a for a in registered() if action in a.actions), None)


def owning(repo: str) -> Area | None:
    """The area that shows *repo*. Raises when an area cannot say."""
    return next((a for a in registered() if a.owns(repo)), None)


def configured(area: Area, environ: Mapping[str, str] | None = None) -> bool:
    """Whether *area*'s setting is saved; one that cannot say is not, so its source is off."""
    try:
        return area.configured(environ) is True
    except Exception as exc:  # noqa: BLE001
        _logger.warning("areas: %s could not read its setting (%s)", area.id, type(exc).__name__)
        return False


def hidden_keys() -> frozenset[str]:
    return frozenset().union(*(a.hidden_keys for a in registered()))


# ── visibility ───────────────────────────────────────────────────────────────


class Everything(set):
    """Every id: what is private when an area cannot say."""

    def __contains__(self, item: object) -> bool:
        return True

    def __bool__(self) -> bool:
        return True


def ship_view(held: Mapping[str, Any], viewer: str | None) -> Mapping[str, Any]:
    """*held* as shared issue lists may show it. Raises, so the list shows nothing."""
    for area in registered():
        held = area.ship_view(held, viewer)
    return held


def private_ids(held: Mapping[str, Any] | None) -> set[str]:
    """Every area's private ids. Raises when one cannot say."""
    return set().union(*(a.private_ids(held) for a in registered()))


def may_log(item_id: str, held: Mapping[str, Any] | None) -> bool:
    try:
        return all(a.may_log(item_id, held) is True for a in registered())
    except Exception as exc:  # noqa: BLE001 (not logged when an area cannot say)
        _logger.warning("areas: a log check failed (%s)", type(exc).__name__)
        return False


def forgettable(item_id: str, held: Mapping[str, Any] | None) -> bool:
    """Whether the log must erase *item_id*. Raises rather than guess: erasing is for good."""
    return any(a.forgettable(item_id, held) for a in registered())


def fresh_private(labels: Sequence[Any], body: str) -> bool:
    """Whether an issue just read from GitHub is private; an area that cannot say means yes."""
    try:
        return any(a.fresh_private(labels, body) for a in registered())
    except Exception as exc:  # noqa: BLE001
        _logger.warning("areas: a privacy check failed (%s)", type(exc).__name__)
        return True


def shows(repo: str) -> bool:
    """Whether an area shows *repo*; one that cannot say counts as yes (the private rule holds)."""
    try:
        return owning(repo) is not None
    except Exception as exc:  # noqa: BLE001
        _logger.warning("areas: an ownership check failed (%s)", type(exc).__name__)
        return True


def setting_refusal(values: Mapping[str, Any], user: str | None) -> str | None:
    """Why *user* may not save *values*, or ``None``."""
    try:
        return next((why for a in registered() if (why := a.setting_refusal(values, user))), None)
    except Exception as exc:  # noqa: BLE001 (refused when an area cannot say)
        _logger.warning("areas: a setting check failed (%s)", type(exc).__name__)
        return "Who may change this setting could not be checked, so it was not saved."
