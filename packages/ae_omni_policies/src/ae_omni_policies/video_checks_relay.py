"""The box relay for the video checks (2026-12-31).

Run as ``python -m ae_omni_policies.video_checks_relay``.

Authenticates like :mod:`.videos_relay` and speaks the box routes of :mod:`.video_checks`. Exit 0
on success, 1 with one line on stderr saying what failed, 2 for a bad argument, 3 when the server
answers 409.

* ``put``: posts the packet JSON on stdin; prints ``{"ok": true, "need": [...]}``.
* ``put-picture VIDEO FILE``: sends one webp thumbnail the answer to ``put`` asked for.
* ``take-blog``: prints the oldest HC blog request as one JSON line, ``{}`` when none.
* ``finish-blog ID RUN --ok|--error TEXT [--run-url URL]``.
* ``progress-blog ID RUN --run-url URL [--note TEXT]``.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

from ae_omni_policies import omni, shorts_review, video_checks, videos
from ae_omni_policies.videos_relay import _send

_PATH = "/v1/ae/videos/checks"


def _fail(why: str, code: int = 1) -> int:
    print(f"video checks: {' '.join(why.split())}", file=sys.stderr)
    return code


async def _post(
    calls: list[tuple[str, dict[str, Any] | bytes]],
    settings: omni.Settings,
    transport: httpx.AsyncBaseTransport | None,
) -> tuple[dict[str, Any], int]:
    return await _send(settings, calls, transport, fail=_fail)


async def run_put(
    raw: bytes,
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    answer, code = await _post([(f"{_PATH}/packet", raw)], settings, transport)
    if code == 0:
        print(json.dumps({"ok": True, "need": answer.get("need", [])}), file=out or sys.stdout)
    return code


async def run_put_picture(
    video: str,
    path: Path,
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    if not re.match(video_checks.VIDEO_ID, video):
        return _fail("give an 11 character video id", 2)
    try:
        data = path.read_bytes()
    except OSError as exc:
        return _fail(str(exc))
    if not data or len(data) > video_checks.THUMB_LIMIT:
        return _fail(f"{path.name} is empty or over {video_checks.THUMB_LIMIT // 1024} KB")
    size = shorts_review.PART_BYTES
    parts = -(-len(data) // size)
    sha = hashlib.sha256(data).hexdigest()
    calls: list[tuple[str, dict[str, Any] | bytes]] = [
        (
            f"{_PATH}/picture",
            {
                "video": video,
                "sha256": sha,
                "part": n,
                "parts": parts,
                "data": base64.b64encode(data[n * size : (n + 1) * size]).decode("ascii"),
            },
        )
        for n in range(parts)
    ]
    answer, code = await _post(calls, settings, transport)
    if code == 0:
        print(json.dumps(answer), file=out or sys.stdout)
    return code


async def run_take(
    settings: omni.Settings, *, transport: httpx.AsyncBaseTransport | None = None, out: Any = None
) -> int:
    answer, code = await _post([(f"{_PATH}/blog/take", {})], settings, transport)
    if code == 0:
        print(json.dumps(answer), file=out or sys.stdout)
    return code


async def run_finish(
    blog_id: str,
    run_token: str,
    settings: omni.Settings,
    *,
    error: str | None = None,
    run_url: str | None = None,
    progress: bool = False,
    note: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Both ``finish-blog`` (*error* set means it failed) and ``progress-blog``."""
    if not re.match(video_checks.BLOG_ID, blog_id) or not re.match(
        shorts_review.RUN_TOKEN, run_token
    ):
        return _fail("give the id and run that take-blog printed", 2)
    if run_url is not None and not re.match(videos.RUN_URL, run_url):
        return _fail("the run URL is a website_content Actions run", 2)
    body: dict[str, Any] = {"id": blog_id, "run": run_token, "ok": error is None}
    if progress:
        body["progress"] = True
    text = error if error is not None else note
    if text is not None:
        body["note"] = text.strip()[: videos.MAX_NOTE]
    if run_url is not None:
        body["run_url"] = run_url
    _answer, code = await _post([(f"{_PATH}/blog/finish", body)], settings, transport)
    if code == 0:
        print(json.dumps({"ok": True}), file=out or sys.stdout)
    return code


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ae_omni_policies.video_checks_relay",
        description="Send video checks, thumbnails and blog results to the OmniGent server.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("put", help="post the packet JSON on stdin")
    pic = sub.add_parser("put-picture", help="send one webp thumbnail")
    pic.add_argument("video")
    pic.add_argument("file")
    sub.add_parser("take-blog", help="print the oldest blog request, or {}")
    done = sub.add_parser("finish-blog", help="report how a taken request ended")
    ended = done.add_mutually_exclusive_group(required=True)
    ended.add_argument("--ok", action="store_true")
    ended.add_argument("--error", default=None, help=f"what failed ({videos.MAX_NOTE} kept)")
    going = sub.add_parser("progress-blog", help="say which run is working on a taken request")
    going.add_argument("--note", default=None)
    for one in (done, going):
        one.add_argument("id")
        one.add_argument("run")
    done.add_argument("--run-url", default=None)
    going.add_argument("--run-url", required=True)
    args = parser.parse_args(argv)
    settings = omni.Settings.from_env()
    if args.command == "put":
        limit = video_checks.MAX_PACKET_BYTES
        raw = sys.stdin.buffer.read(limit + 1)
        if len(raw) > limit:
            return _fail(f"the packet is over {limit // 1024} KB")
        return asyncio.run(run_put(raw, settings))
    if args.command == "put-picture":
        return asyncio.run(run_put_picture(args.video, Path(args.file), settings))
    if args.command == "take-blog":
        return asyncio.run(run_take(settings))
    progress = args.command == "progress-blog"
    return asyncio.run(
        run_finish(
            args.id,
            args.run,
            settings,
            error=None if progress else args.error,
            run_url=args.run_url,
            progress=progress,
            note=args.note if progress else None,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
