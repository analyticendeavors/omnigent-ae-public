"""Extra ``/tmp`` leftover shapes a box names in its own settings (2026-12-29).

The built-in tables (``box_cleanup.LITTER_PATTERNS`` and ``box_health_scan.LITTER_GROUPS``)
ship with the source. Scratch-folder prefixes that belong to one box's own tools do not: the
box lists them in ``AE_TMP_LITTER_EXTRA``, a comma-separated list of ``PREFIX:SHAPE``:

- ``suffix6``: the prefix, then mktemp's six characters (the tight rule; the cleanup also
  needs a random-looking suffix, ``box_cleanup._mixed``).
- ``tempfile8``: the prefix, then Python ``tempfile``'s eight characters (same extra rule).
- ``dbtest``: the prefix (no trailing dash), 1 to 3 digits, then the ``-db-test-`` tail.

A bad or repeated entry, or one a built-in group already counts, is skipped, never an error,
and only the number skipped is logged.
The relay, the sweep and the server must all see the same value, or the server refuses the
relay's counts for the labels it does not know.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Container, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

ENV_NAME = "AE_TMP_LITTER_EXTRA"
SUFFIX6_TIGHT = r"(?P<rand>[A-Za-z0-9]{6})"
TEMPFILE8 = r"(?P<rand>(?=[a-z0-9_]{0,7}[0-9])[a-z0-9_]{8})"
LABEL_MAX = 40
"""The longest group label the server accepts (``box_health.LitterGroup.group``)."""

_PREFIX = re.compile(r"[a-z][a-z0-9-]{1,40}")
_DBTEST_TAIL = r"[0-9]{1,3}-db-test-[0-9a-f]{1,10}-[0-9a-f]{10,24}-[0-9]{1,3}\Z"
_RANDOM_PARTS = {"suffix6": SUFFIX6_TIGHT, "tempfile8": TEMPFILE8}
# What follows the prefix in a sample full name of each shape, to test built-in patterns on.
_SAMPLE_TAILS = {
    "suffix6": "0AiAe9",
    "tempfile8": "a1b2c3d4",
    "dbtest": "1-db-test-1a-abcdef0123-0",
}

_logger = logging.getLogger("ae_omni_policies.tmp_litter_extra")


@dataclass(frozen=True)
class Extra:
    """One configured shape: its label and the pattern each table matches it with."""

    label: str
    cleanup: re.Pattern[str]
    """The strict shape: what the cleanup may remove."""
    scan: re.Pattern[str]
    """What the card counts: the prefix alone, or the full ``dbtest`` name."""
    names: tuple[str, str]
    """The prefix and a sample full name; a built-in pattern matching either shadows this."""


def _parse_entry(entry: str) -> Extra | None:
    prefix, _, shape = entry.partition(":")
    if not _PREFIX.fullmatch(prefix):
        return None
    if shape == "dbtest" and not prefix.endswith("-"):
        label = f"{prefix}<n>-db-test-*"
        cleanup = scan = re.compile(f"^{prefix}{_DBTEST_TAIL}")
    elif shape in _RANDOM_PARTS and prefix.endswith("-"):
        label = f"{prefix}*"
        cleanup = re.compile(rf"^{prefix}{_RANDOM_PARTS[shape]}\Z")
        scan = re.compile(f"^{prefix}")
    else:
        return None
    if len(label) > LABEL_MAX:
        return None
    return Extra(label, cleanup, scan, (prefix, prefix + _SAMPLE_TAILS[shape]))


def extra_shapes(
    builtin: Container[str],
    env: Mapping[str, str] | None = None,
    *,
    shadows: Iterable[re.Pattern[str]] = (),
) -> tuple[Extra, ...]:
    """The configured shapes in the setting's order, without any label in *builtin* and
    without any whose names one of the built-in *shadows* patterns already matches.

    Order matters: the first match wins, so a longer prefix goes before a shorter one.
    """
    value = (os.environ if env is None else env).get(ENV_NAME, "")
    patterns = tuple(shadows)
    found: dict[str, Extra] = {}
    skipped = 0
    for raw in value.split(","):
        if not (entry := raw.strip()):
            continue
        extra = _parse_entry(entry)
        if (
            extra is None
            or extra.label in builtin
            or extra.label in found
            or any(p.match(name) for p in patterns for name in extra.names)
        ):
            skipped += 1
            continue
        found[extra.label] = extra
    if skipped:
        _logger.warning("%s: skipped %d bad or repeated entries", ENV_NAME, skipped)
    return tuple(found.values())


def host_env_value(path: Path | None = None) -> str | None:
    """``AE_TMP_LITTER_EXTRA`` as the host's ``config/host.env`` sets it, else ``None``.

    For a run no systemd unit loaded that file for (a shell, a Fix chat). Only this one key
    is read; the default path is the one the ae-tmp-litter-sweep unit names.
    """
    path = path or Path.home() / "deploy" / "omnigent-ae" / "config" / "host.env"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    value = None
    for line in lines:
        key, sep, rest = line.strip().partition("=")
        if sep and key == ENV_NAME:
            value = rest.strip().strip("\"'")
    return value


__all__ = [
    "ENV_NAME",
    "LABEL_MAX",
    "SUFFIX6_TIGHT",
    "TEMPFILE8",
    "Extra",
    "extra_shapes",
    "host_env_value",
]
