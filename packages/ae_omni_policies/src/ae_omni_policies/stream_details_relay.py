"""The box relay for the stream details and the channel report (2026-12-31).

Run as ``python -m ae_omni_policies.stream_details_relay``.

Authenticates like :mod:`.videos_relay` and speaks the box routes of :mod:`.stream_details`. Exit
0 on success, 1 with one line on stderr saying what failed, 2 for a bad argument, 3 when the
server answers 409.

* ``take``: prints the oldest waiting job as one JSON line, ``{}`` when none.
* ``finish ID RUN --ok|--error TEXT``: with ``--ok``, stdin holds the draft of a draft job or the
  result of a publish job (the bare object, or ``{"draft": ...}`` / ``{"done": ...}``).
* ``report``: posts the report JSON on stdin; prints ``{"ok": true}``.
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

from ae_omni_policies import omni, shorts_review, stream_details, videos
from ae_omni_policies.videos_relay import _send

_PATH = "/v1/ae/videos"


def _fail(why: str, code: int = 1) -> int:
    print(f"stream details: {' '.join(why.split())}", file=sys.stderr)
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


async def run_take(
    settings: omni.Settings, *, transport: httpx.AsyncBaseTransport | None = None, out: Any = None
) -> int:
    return await _post("streams/take", {}, settings, transport, out)


async def run_report(
    raw: bytes,
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    return await _post("report", raw, settings, transport, out)


async def run_finish(
    job_id: str,
    run_token: str,
    settings: omni.Settings,
    *,
    error: str | None = None,
    result: bytes = b"",
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    if not re.match(stream_details.JOB_ID, job_id) or not re.match(
        shorts_review.RUN_TOKEN, run_token
    ):
        return _fail("give the id and run that take printed", 2)
    body: dict[str, Any] = {"id": job_id, "run": run_token, "ok": error is None}
    if error is not None:
        body["note"] = error.strip()[: videos.MAX_NOTE]
    elif result.strip():
        try:
            data = json.loads(result)
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict):
            return _fail("stdin is not a JSON object", 2)
        if not data.keys() & {"draft", "done"}:
            data = {"draft" if "sha256" in data else "done": data}
        body |= {k: data[k] for k in ("draft", "done") if k in data}
    return await _post("streams/finish", body, settings, transport, out)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ae_omni_policies.stream_details_relay",
        description="Take stream jobs and send their results and the channel report.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("take", help="print the oldest waiting job, or {}")
    sub.add_parser("report", help="post the report JSON on stdin")
    done = sub.add_parser("finish", help="report how a taken job ended")
    done.add_argument("id")
    done.add_argument("run")
    ended = done.add_mutually_exclusive_group(required=True)
    ended.add_argument("--ok", action="store_true", help="the draft or result comes on stdin")
    ended.add_argument("--error", default=None, help=f"what failed ({videos.MAX_NOTE} kept)")
    args = parser.parse_args(argv)
    settings = omni.Settings.from_env()
    if args.command == "take":
        return asyncio.run(run_take(settings))
    limit = stream_details.MAX_REPORT_BYTES
    if args.command == "report":
        raw = sys.stdin.buffer.read(limit + 1)
        if len(raw) > limit:
            return _fail(f"the report is over {limit // 1024} KB")
        return asyncio.run(run_report(raw, settings))
    result = sys.stdin.buffer.read(limit + 1) if args.ok else b""
    if len(result) > limit:
        return _fail(f"the result is over {limit // 1024} KB")
    return asyncio.run(run_finish(args.id, args.run, settings, error=args.error, result=result))


if __name__ == "__main__":
    raise SystemExit(main())
