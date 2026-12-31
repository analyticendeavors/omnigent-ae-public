"""The box relay for Shorts review (2026-12-19): ``python -m ae_omni_policies.shorts_relay``.

Authenticates like :mod:`.social_relay` (the admin's stored login; no token is ever printed) and
speaks the routes of :mod:`.shorts_review`. Exit 0 on success, 1 with one line saying what
failed, 2 for a bad argument, 3 when the server answers 409 (a stale run or a conflict).

* ``put-packet DIR``: posts ``DIR/review-packet.json``, then each preview mp4 and stills png the
  packet names that the server does not hold, in base64 parts of at most 512 KB. Prints
  ``{"ok": true, "sent": N, "skipped": M}``.
* ``take``: prints the oldest queued job as one JSON line, ``{}`` when none.
* ``finish ID RUN --ok|--error TEXT``: optional stdin JSON ``{"reply", "done", "clips"}``.
* ``status VIDEO --text TEXT``: a later note on the stream, at most 2,000 characters.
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

from ae_omni_policies import omni, shorts_review
from ae_omni_policies.social_relay import RelayError, _call, _stdin_json

PACKET_NAME = "review-packet.json"
_VIDEO = re.compile(shorts_review.VIDEO_ID)
_JOB = re.compile(shorts_review.JOB_ID)
_RUN = re.compile(shorts_review.RUN_TOKEN)
_PATH = "/v1/ae/shorts-review"


def _exit_for(exc: RelayError) -> int:
    return 3 if " answered 409" in str(exc) else 1


def media_files(folder: Path, packet: dict[str, Any]) -> list[tuple[str, str, Path, str]]:
    """``(cid, kind, path, sha256)`` for each file the packet names, checked against the folder.

    :raises RelayError: When a file is missing, outside the folder, over its limit or not the
        sha256 the packet says.
    """
    root = folder.resolve()
    found: list[tuple[str, str, Path, str]] = []
    for clip in packet.get("clips", []):
        for kind in ("preview", "stills"):
            ref = clip.get(kind)
            if not ref:
                continue
            path = (root / str(ref.get("file", ""))).resolve()
            if path.parent != root or not path.is_file():
                raise RelayError(f"{clip.get('cid')} {kind}: {ref.get('file')} is not in {folder}")
            if path.stat().st_size > shorts_review.MEDIA_LIMITS[kind]:
                limit = shorts_review.MEDIA_LIMITS[kind] // (1024 * 1024)
                raise RelayError(f"{path.name} is over {limit} MB")
            found.append((clip["cid"], kind, path, str(ref.get("sha256", ""))))
    return found


async def run_put_packet(
    folder: Path,
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    out = out or sys.stdout
    try:
        raw = (folder / PACKET_NAME).read_bytes()
        packet = json.loads(raw)
        if not isinstance(packet, dict):
            raise RelayError(f"{PACKET_NAME} is not a JSON object")
        files = media_files(folder, packet)
    except (OSError, ValueError, RelayError) as exc:
        print(f"shorts: {exc}", file=out)
        return 1
    if not settings.configured:
        print(settings.problem, file=out)
        return 1
    sent = skipped = 0
    async with omni.http_client(settings, transport=transport) as client:
        try:
            response = await client.post(
                f"{_PATH}/packet", content=raw, headers={"Content-Type": "application/json"}
            )
            if response.status_code >= 300:
                raise RelayError(
                    f"POST {_PATH}/packet answered {response.status_code}: {response.text[:200]}"
                )
            need = {(n["cid"], n["kind"]) for n in response.json().get("need", [])}
            for cid, kind, path, sha in files:
                if (cid, kind) not in need:
                    skipped += 1
                    continue
                await _send_file(client, packet["video"], cid, kind, path, sha)
                sent += 1
        except (RelayError, httpx.HTTPError, ValueError) as exc:
            print(f"shorts: {exc}", file=out)
            return _exit_for(exc) if isinstance(exc, RelayError) else 1
    print(json.dumps({"ok": True, "sent": sent, "skipped": skipped}), file=out)
    return 0


async def _send_file(
    client: httpx.AsyncClient, video: str, cid: str, kind: str, path: Path, sha: str
) -> None:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise RelayError(f"{path.name} is not the sha256 its packet names; build the packet again")
    size = shorts_review.PART_BYTES
    parts = max(1, -(-len(data) // size))
    for number in range(parts):
        body = {
            "video": video,
            "cid": cid,
            "kind": kind,
            "sha256": sha,
            "part": number,
            "parts": parts,
            "data": base64.b64encode(data[number * size : (number + 1) * size]).decode("ascii"),
        }
        await _call(client, "POST", f"{_PATH}/media", body)


async def _post_one(
    settings: omni.Settings,
    path: str,
    body: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None,
    out: Any,
) -> tuple[dict[str, Any] | None, int]:
    """``(answer, exit code)``: the answer, or None with why it failed already printed."""
    if not settings.configured:
        print(settings.problem, file=out)
        return None, 1
    async with omni.http_client(settings, transport=transport) as client:
        try:
            return await _call(client, "POST", path, body), 0
        except RelayError as exc:
            print(f"shorts: {exc}", file=out)
            return None, _exit_for(exc)


async def run_take(
    settings: omni.Settings, *, transport: httpx.AsyncBaseTransport | None = None, out: Any = None
) -> int:
    out = out or sys.stdout
    answer, code = await _post_one(settings, f"{_PATH}/take", {}, transport=transport, out=out)
    if answer is None:
        return code
    print(json.dumps(answer), file=out)
    return 0


async def run_finish(
    job_id: str,
    run_token: str,
    error: str | None,
    settings: omni.Settings,
    *,
    stdin: Any = None,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    out = out or sys.stdout
    if not _JOB.match(job_id) or not _RUN.match(run_token):
        print("shorts: give the job id and run token that take printed", file=out)
        return 2
    extra = _stdin_json(stdin if stdin is not None else sys.stdin, required=False)
    if isinstance(extra, str):
        print(f"shorts: finish stdin: {extra}", file=out)
        return 2
    body: dict[str, Any] = {"id": job_id, "run": run_token, "ok": error is None}
    body |= {k: v for k, v in extra.items() if k in ("reply", "done", "clips")}
    if error is not None:
        body["error"] = error.strip()[: shorts_review.MAX_STATUS] or "failed"
    answer, code = await _post_one(settings, f"{_PATH}/finish", body, transport=transport, out=out)
    if answer is None:
        return code
    print(json.dumps({"ok": True}), file=out)
    return 0


async def run_status(
    video: str,
    text: str,
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    out = out or sys.stdout
    if not _VIDEO.match(video):
        print("shorts: give the video id", file=out)
        return 2
    if not text.strip() or len(text) > shorts_review.MAX_STATUS:
        print(f"shorts: the note is 1 to {shorts_review.MAX_STATUS} characters", file=out)
        return 2
    body = {"video": video, "text": text}
    answer, code = await _post_one(settings, f"{_PATH}/status", body, transport=transport, out=out)
    if answer is None:
        return code
    print(json.dumps({"ok": True}), file=out)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ae_omni_policies.shorts_relay",
        description="Send livestream Shorts review packets and jobs to the OmniGent server.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    put = sub.add_parser("put-packet", help="post DIR/review-packet.json and its media")
    put.add_argument("dir")
    sub.add_parser("take", help="print the oldest queued job, or {}")
    done = sub.add_parser("finish", help="report how a taken job ended")
    done.add_argument("id")
    done.add_argument("run")
    ended = done.add_mutually_exclusive_group(required=True)
    ended.add_argument("--ok", action="store_true")
    ended.add_argument("--error", default=None, help="what failed (2,000 characters kept)")
    note = sub.add_parser("status", help="a later note on a stream")
    note.add_argument("video")
    note.add_argument("--text", required=True)
    args = parser.parse_args(argv)
    settings = omni.Settings.from_env()
    if args.command == "put-packet":
        return asyncio.run(run_put_packet(Path(args.dir), settings))
    if args.command == "take":
        return asyncio.run(run_take(settings))
    if args.command == "finish":
        return asyncio.run(
            run_finish(args.id, args.run, None if args.ok else args.error, settings)
        )
    return asyncio.run(run_status(args.video, args.text, settings))


if __name__ == "__main__":
    raise SystemExit(main())
