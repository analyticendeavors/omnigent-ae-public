"""The extra hosts an extension page may open: ``AE_LINK_HOSTS``, environment only, comma
separated whole host names, none by default. The web app opens .gov pages and these, and
refuses the rest (``isAeOfficialSiteUrl`` in its ``aeExternalUrls.ts``)."""

from __future__ import annotations

import logging
import os
import re
from functools import lru_cache

_log = logging.getLogger(__name__)

ENV = "AE_LINK_HOSTS"
MAX_HOSTS = 32
# A whole host name of two or more labels; the last starts with a letter, so no IP address
# passes, and has at least two characters. The web app reads the list by the same rule.
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])")


@lru_cache(maxsize=8)
def parse(raw: str) -> tuple[str, ...]:
    """The well-formed names of *raw*. A malformed one is dropped with a log line, once."""
    hosts: list[str] = []
    for entry in (part.strip() for part in raw.split(",")):
        if not entry or entry in hosts:
            continue
        if (
            len(entry) > 253
            or not _HOST.fullmatch(entry)
            or any(label.startswith("xn--") for label in entry.split("."))
        ):
            _log.warning("%s: dropped the malformed entry %r", ENV, entry[:80])
        elif len(hosts) == MAX_HOSTS:
            _log.warning("%s: dropped %r, only %d hosts count", ENV, entry, MAX_HOSTS)
        else:
            hosts.append(entry)
    return tuple(hosts)


def listed() -> tuple[str, ...]:
    return parse(os.environ.get(ENV, ""))
