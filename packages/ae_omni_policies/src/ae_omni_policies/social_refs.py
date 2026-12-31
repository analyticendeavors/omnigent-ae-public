"""The pictures pasted into an idea for the box's drafter to look at (2026-12-22).

They are the owner's working material, such as a screenshot of a chart, and are never part of a
post: they live apart from the post pictures (:mod:`.social_made`), in ``social-refs`` beside the
state file, and no picture route reads that folder. Only a live claim of the request that owns
one gets it (``POST /social/requests/ref``).

A picture's name is a random id the server makes, never anything a client sent. The state's
``refs`` table says which exist; :meth:`RefStore.keep_only` deletes every other file. The Social
store calls it inside its own lock, so a file and its row never race.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
from pathlib import Path

from ae_omni_policies.social_made import MadeError, UploadParts

DIR_NAME = "social-refs"
REF_ID = r"^[0-9a-f]{16}$"
_REF = re.compile(REF_ID)
_OWN_FILE = re.compile(r"^([0-9a-f]{16})\.jpg$")
"""The only file names the sweep ever deletes."""


class RefStore:
    """Pasted pictures on disk, or in memory when *root* is None."""

    def __init__(self, root: Path | None) -> None:
        self._root = root
        self._memory: dict[str, bytes] = {}

    def _path(self, ref: str) -> Path:
        assert self._root is not None
        if _REF.fullmatch(ref) is None:
            raise MadeError(400, "that is not a pasted picture's id")
        return self._root / f"{ref}.jpg"

    def put(self, ref: str, data: bytes) -> None:
        """:raises MadeError: 500 when it cannot be written."""
        if self._root is None:
            self._memory[ref] = data
            return
        path = self._path(ref)
        tmp: str | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, tmp = tempfile.mkstemp(prefix=".ref-", dir=str(path.parent))
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(tmp, path)
        except OSError as exc:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
            raise MadeError(500, f"could not save the pasted picture: {exc}") from exc

    def read(self, ref: str) -> bytes:
        """:raises MadeError: 404 when it is gone."""
        if self._root is None:
            data = self._memory.get(ref)
        else:
            try:
                data = self._path(ref).read_bytes()
            except FileNotFoundError:
                data = None
            except OSError as exc:
                raise MadeError(500, f"could not read the pasted picture: {exc}") from exc
        if data is None:
            raise MadeError(404, "that pasted picture is gone")
        return data

    def keep_only(self, refs: set[str]) -> bool:
        """Delete every pasted picture not in *refs*; False when a file could not be deleted."""
        if self._root is None:
            self._memory = {ref: data for ref, data in self._memory.items() if ref in refs}
            return True
        clean = True
        try:
            files = list(self._root.iterdir()) if self._root.is_dir() else []
        except OSError:
            return False
        for file in files:
            name = _OWN_FILE.fullmatch(file.name)
            if name is None or name[1] in refs:
                continue
            try:
                file.unlink(missing_ok=True)
            except OSError:
                clean = False
        return clean


_parts = UploadParts()


def upload_parts() -> UploadParts:
    """The parts of pasted pictures on their way, keyed by the screen's token for each."""
    return _parts


def reset_parts() -> None:
    """Drop every held part (tests)."""
    global _parts
    _parts = UploadParts()
