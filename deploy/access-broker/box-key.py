#!/usr/bin/env python3
"""Make the box's key for the access broker (2026-12-24).

Generates ``secrets.token_urlsafe(48)``, writes it to the vault named by ``AE_VAULT_NAME``
(the one ``deploy/pull-secrets.sh`` reads) as ``ae-access-broker-box-key`` with
``az keyvault secret set --file`` (the value goes through a 0600 temp file, never argv), and
prints only ``BROKER_BOX_KEY_SHA256=<hex>``, the broker's setting. The key itself is never
printed or logged.

Refuses to overwrite an existing secret unless ``--rotate`` is given. Needs ``az`` signed in
with write rights on the vault.

    python3 deploy/access-broker/box-key.py
    python3 deploy/access-broker/box-key.py --rotate
"""

from __future__ import annotations

import argparse
import hashlib
import os
import secrets
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence

VAULT = os.environ.get("AE_VAULT_NAME", "").strip()
NAME = "ae-access-broker-box-key"

Runner = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]


def _az(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 (fixed argv, no shell)
        list(argv), capture_output=True, text=True, timeout=60, check=False
    )


def _vault() -> str:
    if not VAULT:
        raise SystemExit(
            "set AE_VAULT_NAME to the vault deploy/pull-secrets.sh reads; nothing was stored"
        )
    return VAULT


def exists(run: Runner) -> bool:
    """Whether the secret is in the vault. Any answer other than found or not found stops."""
    got = run(
        [
            "az",
            "keyvault",
            "secret",
            "show",
            "--vault-name",
            _vault(),
            "--name",
            NAME,
            "--query",
            "id",
            "-o",
            "tsv",
        ]
    )
    if got.returncode == 0:
        return True
    if "SecretNotFound" in got.stderr or "was not found" in got.stderr:
        return False
    raise SystemExit(
        "could not tell whether the secret exists (is az signed in?); nothing written"
    )


def make(run: Runner, *, rotate: bool = False) -> str:
    """Write a new key and return its SHA-256 hex. Raises ``SystemExit`` on a refusal."""
    if exists(run) and not rotate:
        raise SystemExit(f"{NAME} already exists in {VAULT}; pass --rotate to replace it")
    key = secrets.token_urlsafe(48)
    fd, path = tempfile.mkstemp(prefix="box-key-")
    try:
        with os.fdopen(fd, "w", encoding="ascii") as handle:  # mkstemp makes it 0600
            handle.write(key)
        unknown = (
            f"the vault write did not succeed, but it may still have landed. Look at the versions "
            f"of {NAME} (az keyvault secret list-versions --vault-name {VAULT} --name {NAME}) "
            "before trying again"
        )
        done = run(
            [
                "az",
                "keyvault",
                "secret",
                "set",
                "--vault-name",
                _vault(),
                "--name",
                NAME,
                "--file",
                path,
                "--encoding",
                "utf-8",
                "--query",
                "id",
                "-o",
                "tsv",
            ]
        )
    except subprocess.TimeoutExpired:
        raise SystemExit(unknown) from None
    finally:
        os.unlink(path)
    if done.returncode != 0:
        raise SystemExit(unknown)
    return hashlib.sha256(key.encode("ascii")).hexdigest()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--rotate", action="store_true", help="replace an existing key")
    args = parser.parse_args(argv)
    digest = make(_az, rotate=args.rotate)
    print(f"BROKER_BOX_KEY_SHA256={digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
