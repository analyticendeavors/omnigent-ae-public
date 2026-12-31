"""What may be stored through a secret request: one set of rules for both sides (2026-12-16).

The server (:mod:`ae_omni_policies.secret_request`) and the host service
(:mod:`ae_omni_policies.secret_store_bridge`) both apply them, because the server is not the only
caller that can reach the host's socket. No message here quotes any part of a value.
"""

from __future__ import annotations

import re
import unicodedata

#: Key Vault's own rule, lower case only and at least 3 characters.
NAME_RE = re.compile(r"[0-9a-z-]{3,127}")

#: (kind, text, why): names an agent may never ask the owner to fill.
REFUSED_NAMES: tuple[tuple[str, str, str], ...] = (
    ("prefix", "admin-pass", "it belongs to the admin pass"),
    ("contains", "approver-token", "it approves pull requests"),
    ("suffix", "cosign-key", "it signs releases"),
    ("contains", "signing-key", "it is a signing key"),
)

VALUE_MIN = 8
VALUE_MAX = 4096

_SHAPES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"-----BEGIN"), "This looks like a private key or certificate (PEM)."),
    (re.compile(r"gh[pousr]_|github_pat_"), "This looks like a GitHub token."),
    (re.compile(r"sk-ant-admin"), "This looks like an Anthropic admin key."),
)


class Refused(ValueError):
    """A name or value that may not be stored; the message is safe to show."""


def check_name(name: object) -> str:
    """*name* when it may be asked for, else :class:`Refused`."""
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise Refused(
            "A secret name is 3 to 127 characters: lower case letters, digits and hyphens."
        )
    for kind, text, why in REFUSED_NAMES:
        hit = {
            "prefix": name.startswith(text),
            "suffix": name.endswith(text),
            "contains": text in name,
        }[kind]
        if hit:
            raise Refused(f"That name is not stored here: {why}.")
    return name


def clean_value(value: object) -> str:
    """*value* as it is stored, else :class:`Refused`.

    A browser may paste a trailing newline or spaces around a key, so one trailing newline and
    the surrounding spaces are stripped. Nothing else is changed. A line break inside, a control
    or format character, and the shapes of keys that must never be here are refused.
    """
    if not isinstance(value, str):
        raise Refused("The value must be text.")
    value = value.strip(" ")
    value = value.removesuffix("\n").removesuffix("\r").strip(" ")
    if len(value) < VALUE_MIN:
        raise Refused(f"The value is shorter than {VALUE_MIN} characters.")
    if len(value) > VALUE_MAX:
        raise Refused(f"The value is longer than {VALUE_MAX} characters.")
    for pattern, words in _SHAPES:
        if pattern.search(value):
            raise Refused(f"{words} Those are not stored here.")
    if any(unicodedata.category(c)[0] == "C" or c in "\u2028\u2029" for c in value):
        raise Refused("The value has a line break or a control character inside it.")
    return value
