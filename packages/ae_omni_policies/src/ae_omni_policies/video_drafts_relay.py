"""The box relay for the video drafts (2026-12-31).

Run as ``python -m ae_omni_policies.video_drafts_relay``.

Authenticates like :mod:`.videos_relay` and speaks the box routes of :mod:`.video_drafts`. Exit 0
on success, 1 with one line on stderr saying what failed, 2 for a bad argument, 3 when the server
answers 409.

* ``put``: posts the packet JSON on stdin; prints ``{"ok": true}``.
* ``take``: prints the oldest queued answer as one JSON line, ``{}`` when none.
* ``finish ID RUN --ok|--error TEXT``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections.abc import Sequence
from typing import Any

import httpx

from ae_omni_policies import omni, shorts_review, video_drafts, videos
from ae_omni_policies.videos_relay import _send

_PATH = "/v1/ae/videos/drafts"


def _fail(why: str, code: int = 1) -> int:
    print(f"video drafts: {' '.join(why.split())}", file=sys.stderr)
    return code


async def _post(
    path: str,
    body: dict[str, Any] | bytes,
    settings: omni.Settings,
    transport: httpx.AsyncBaseTransport | None,
    out: Any,
) -> int:
    """Send one call and print its answer."""
    calls = [(f"{_PATH}/{path}", body)]
    answer, code = await _send(settings, calls, transport, fail=_fail)
    if code == 0:
        print(json.dumps(answer), file=out or sys.stdout)
    return code


async def run_put(
    raw: bytes,
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    return await _post("packet", raw, settings, transport, out)


async def run_take(
    settings: omni.Settings, *, transport: httpx.AsyncBaseTransport | None = None, out: Any = None
) -> int:
    return await _post("take", {}, settings, transport, out)


async def run_finish(
    answer_id: str,
    run_token: str,
    settings: omni.Settings,
    *,
    error: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    if not re.match(video_drafts.ANSWER_ID, answer_id) or not re.match(
        shorts_review.RUN_TOKEN, run_token
    ):
        return _fail("give the id and run that take printed", 2)
    body: dict[str, Any] = {"id": answer_id, "run": run_token, "ok": error is None}
    if error is not None:
        body["note"] = error.strip()[: videos.MAX_NOTE]
    return await _post("finish", body, settings, transport, out)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ae_omni_policies.video_drafts_relay",
        description="Send video drafts and their results to the OmniGent server.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("put", help="post the packet JSON on stdin")
    sub.add_parser("take", help="print the oldest queued answer, or {}")
    done = sub.add_parser("finish", help="report how a taken answer ended")
    done.add_argument("id")
    done.add_argument("run")
    ended = done.add_mutually_exclusive_group(required=True)
    ended.add_argument("--ok", action="store_true")
    ended.add_argument("--error", default=None, help=f"what failed ({videos.MAX_NOTE} kept)")
    args = parser.parse_args(argv)
    settings = omni.Settings.from_env()
    if args.command == "put":
        limit = video_drafts.MAX_PACKET_BYTES
        raw = sys.stdin.buffer.read(limit + 1)
        if len(raw) > limit:
            return _fail(f"the packet is over {limit // 1024} KB")
        return asyncio.run(run_put(raw, settings))
    if args.command == "take":
        return asyncio.run(run_take(settings))
    return asyncio.run(run_finish(args.id, args.run, settings, error=args.error))


if __name__ == "__main__":
    raise SystemExit(main())
