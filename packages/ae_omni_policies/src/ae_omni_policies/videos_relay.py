"""The box relay for Videos (2026-12-31): ``python -m ae_omni_policies.videos_relay``.

Authenticates like :mod:`.shorts_relay` (the admin's stored login; no token is ever printed) and
speaks the box routes of :mod:`.videos`. Exit 0 on success, 1 with one line on stderr saying what
failed, 2 for a bad argument, 3 when the server answers 409.

* ``put``: posts the packet JSON on stdin; prints ``{"ok": true, "need": [...]}``.
* ``put-picture SLUG KIND FILE``: sends one webp picture the answer to ``put`` asked for.
* ``take``: prints the oldest queued answer as one JSON line, ``{}`` when none.
* ``finish ID RUN --ok|--error TEXT [--run-url URL]``.
* ``progress ID RUN --run-url URL [--note TEXT]``.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import re
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx

from ae_omni_policies import omni, shorts_review, videos
from ae_omni_policies.shorts_relay import _exit_for
from ae_omni_policies.social_relay import RelayError, _call

_PATH = "/v1/ae/videos"


def _fail(why: str, code: int = 1) -> int:
    print(f"videos: {' '.join(why.split())}", file=sys.stderr)
    return code


async def _send(
    settings: omni.Settings,
    calls: list[tuple[str, dict[str, Any] | bytes]],
    transport: httpx.AsyncBaseTransport | None,
    fail: Callable[..., int] | None = None,
) -> tuple[dict[str, Any], int]:
    """POST each call in turn; the last answer and 0, or the exit code once one fails."""
    fail = fail or _fail
    if not settings.configured:
        return {}, fail(settings.problem)
    answer: dict[str, Any] = {}
    async with omni.http_client(settings, transport=transport) as client:
        try:
            for path, body in calls:
                if isinstance(body, bytes):  # the packet goes as the bytes the job wrote
                    response = await client.post(
                        path, content=body, headers={"Content-Type": "application/json"}
                    )
                    if response.status_code >= 300:
                        raise RelayError(
                            f"POST {path} answered {response.status_code}: {response.text[:200]}"
                        )
                    answer = dict(response.json())
                else:
                    answer = await _call(client, "POST", path, body)
        except RelayError as exc:
            return {}, fail(str(exc), _exit_for(exc))
        except (httpx.HTTPError, ValueError) as exc:
            return {}, fail(str(exc))
    return answer, 0


async def run_put(
    raw: bytes,
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    answer, code = await _send(settings, [(f"{_PATH}/packet", raw)], transport)
    if code == 0:
        print(json.dumps({"ok": True, "need": answer.get("need", [])}), file=out or sys.stdout)
    return code


async def run_put_picture(
    slug: str,
    kind: str,
    path: Path,
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    if not re.match(videos.SLUG, slug) or kind not in videos.KINDS:
        return _fail("give a slug and thumb, wide or phone", 2)
    try:
        data = path.read_bytes()
    except OSError as exc:
        return _fail(str(exc))
    if not data or len(data) > videos.LIMITS[kind]:
        return _fail(f"{path.name} is empty or over {videos.LIMITS[kind] // 1024} KB")
    size = shorts_review.PART_BYTES
    parts = -(-len(data) // size)
    sha = hashlib.sha256(data).hexdigest()
    calls: list[tuple[str, dict[str, Any] | bytes]] = [
        (
            f"{_PATH}/picture",
            {
                "slug": slug,
                "kind": kind,
                "sha256": sha,
                "part": n,
                "parts": parts,
                "data": base64.b64encode(data[n * size : (n + 1) * size]).decode("ascii"),
            },
        )
        for n in range(parts)
    ]
    answer, code = await _send(settings, calls, transport)
    if code == 0:
        print(json.dumps(answer), file=out or sys.stdout)
    return code


async def run_take(
    settings: omni.Settings, *, transport: httpx.AsyncBaseTransport | None = None, out: Any = None
) -> int:
    answer, code = await _send(settings, [(f"{_PATH}/take", {})], transport)
    if code == 0:
        print(json.dumps(answer), file=out or sys.stdout)
    return code


async def run_finish(
    answer_id: str,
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
    """Both ``finish`` (*error* set means it failed) and ``progress``."""
    if not re.match(videos.ANSWER_ID, answer_id) or not re.match(
        shorts_review.RUN_TOKEN, run_token
    ):
        return _fail("give the id and run that take printed", 2)
    if run_url is not None and not re.match(videos.RUN_URL, run_url):
        return _fail("the run URL is a website_content Actions run", 2)
    body: dict[str, Any] = {"id": answer_id, "run": run_token, "ok": error is None}
    if progress:
        body["progress"] = True
    text = error if error is not None else note
    if text is not None:
        body["note"] = text.strip()[: videos.MAX_NOTE]
    if run_url is not None:
        body["run_url"] = run_url
    _answer, code = await _send(settings, [(f"{_PATH}/finish", body)], transport)
    if code == 0:
        print(json.dumps({"ok": True}), file=out or sys.stdout)
    return code


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ae_omni_policies.videos_relay",
        description="Send video rows, pictures and publish results to the OmniGent server.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("put", help="post the packet JSON on stdin")
    pic = sub.add_parser("put-picture", help="send one webp picture")
    pic.add_argument("slug")
    pic.add_argument("kind", choices=videos.KINDS)
    pic.add_argument("file")
    sub.add_parser("take", help="print the oldest queued answer, or {}")
    done = sub.add_parser("finish", help="report how a taken answer ended")
    ended = done.add_mutually_exclusive_group(required=True)
    ended.add_argument("--ok", action="store_true")
    ended.add_argument("--error", default=None, help=f"what failed ({videos.MAX_NOTE} kept)")
    going = sub.add_parser("progress", help="say which run is working on a taken answer")
    going.add_argument("--note", default=None)
    for one in (done, going):
        one.add_argument("id")
        one.add_argument("run")
    done.add_argument("--run-url", default=None)
    going.add_argument("--run-url", required=True)
    args = parser.parse_args(argv)
    settings = omni.Settings.from_env()
    if args.command == "put":
        raw = sys.stdin.buffer.read(videos.MAX_PACKET_BYTES + 1)
        if len(raw) > videos.MAX_PACKET_BYTES:
            return _fail(f"the packet is over {videos.MAX_PACKET_BYTES // 1024} KB")
        return asyncio.run(run_put(raw, settings))
    if args.command == "put-picture":
        return asyncio.run(run_put_picture(args.slug, args.kind, Path(args.file), settings))
    if args.command == "take":
        return asyncio.run(run_take(settings))
    progress = args.command == "progress"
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
