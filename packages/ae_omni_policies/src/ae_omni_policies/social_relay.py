"""The box relay for the Social card: reads the YouTube uploads and posts them (2026-11-06).

``python -m ae_omni_policies.social_relay`` runs the ae-claude-skills lister
(``skills/youtube-video-publish/scripts/list-uploads.js``, ``AE_SOCIAL_LISTER`` overrides the
path), keeps only the contract's fields and posts them to ``/v1/ae/social/uploads`` with the
admin's stored login, the way :mod:`.secrets_relay` posts the vault reading. The server never
holds the YouTube login; the box does, so the box reads.

``--dry-run`` prints what it would post; ``--from-file FILE`` reads a saved lister output
instead of running node, and with ``--dry-run`` also plans and scores it locally. ``week``
prints ``GET /social/week`` (the open posts that still need a draft) and ``put-drafts FILE``
posts a drafts file to ``/social/drafts``, both for the weekly drafting run. ``recent-posts``
prints ``GET /social/recent-posts`` (the posts a new draft must not repeat). ``put-media FILE``
posts ``{"items": [{"video_id", "full_video_id", "li_file_name", "li_file_url"}]}`` to
``/social/media`` (2026-11-29): the Shorts' LinkedIn files and full episode ids, null keeps.
An entry may also carry ``full_file_name`` and ``full_file_url``, the full episode's archived
file (2026-12-04); the file is checked against the contract (:func:`media_body`) before it goes.
``put-visuals FILE`` posts one post's made pictures to ``/social/visuals`` (2026-11-15): FILE is
``{"id": slot, "candidates": [{"kind", "label", "full", "preview"}]}``, best first, where
``full`` and ``preview`` are JPEG paths relative to FILE's folder. A candidate may also carry
``motion``, an animated GIF's path (2026-12-01): after the set is accepted, or was already there
(so a rerun can send a GIF that failed), each is posted to ``/social/visual-motion``. A GIF the
server would refuse is reported and left out. No token is ever printed. ``--replace``
(2026-12-24, capability ``visuals_replace``) swaps the set a tool, expert or own post has: a
refusal then exits 1, the old set stays, and no GIF is sent. A GIF the server would refuse
stops it before anything is sent; one that fails after the swap also exits 1, but the new stills
are in by then.

Draft it for me (2026-12-04): ``take-request`` prints the oldest queued draft request as one
JSON line (``{}`` when none) and ``finish-request ID RUN --ok`` or ``--error TEXT`` reports how
it ended. A drafts file's items and a visuals file may carry ``request``, the run token
``take-request`` printed; it is sent only when given.

Since 2026-12-22 ``wait-request`` holds one request open for up to 25 seconds and prints
``{"ready": true}`` the moment a request can be taken, as ``yt-wait`` does for comments.
``ref-picture --id ID --run RUN --ref REF --out FILE`` writes one pasted picture of the claimed
request as a JPEG. A drafts item may carry ``sources`` and ``facts``, a candidate ``style``.
``take-request --checks`` may also print a check of a post's text (``"kind": "check"``), and
``wait-request --checks`` counts one as ready; ``put-check FILE`` sends what it found (``{"id",
"run", "sources", "facts", "hashtags"}``) and ``finish-request ID RUN --error TEXT`` ends one
that failed. Without ``--checks`` a check is never named. A fact of either may carry ``against``,
the sentence of its source that says the opposite (capability ``fact_against``).

DBX Tracker (2026-12-05), for the box's tracker worker: ``dbx-take`` prints the oldest queued
submit as one JSON line (``{"id", "run", "link", "title"}``, ``{}`` when none); ``dbx-finish
VIDEO_ID RUN --ok [--confirm TEXT]`` or ``--error TEXT`` reports how it ended; ``dbx-known
VIDEO_ID [VIDEO_ID ...]`` marks videos already in the tracker done (idempotent).

YouTube comments inbox (2026-12-09), for the box's ``yt-comments`` worker: ``yt-sync`` posts one
channel's read from stdin (``{"channel", "checked_at", "items", "answered", "seen_ok"}``) and
prints the counts; ``yt-take`` prints the next send or redraft job (``{}`` when none);
``yt-finish ID RUN --ok`` or ``--error TEXT`` reports how it ended, with optional stdin JSON
(``{"reply_id"}`` for a send, ``{"kind", "draft", "options", "needs"}`` for a redraft), exit 3 on
409 (the run is stale); ``yt-sent`` prints the last generic lines Reid sent.

``yt-wait`` (2026-12-15) holds one request open for up to 25 seconds and prints one JSON line,
``{"ready": true}`` the moment a job can be taken (a queued send whose undo window ended, or a
new suggestion asked for) and ``{"ready": false}`` when the time ran out. It takes nothing: the
always-on worker runs ``yt-take`` after a ``ready``. Exit 0, or 1 with a line saying why (the
client allows 40 seconds, so the server's 25 never races it).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

from ae_omni_policies import omni, social, social_comments, social_made

LISTER_ENV = "AE_SOCIAL_LISTER"
DEFAULT_LISTER = (
    Path.home() / "src/ae-claude-skills/skills/youtube-video-publish/scripts/list-uploads.js"
)
LISTER_TIMEOUT_S = 120


class RelayError(Exception):
    """A step the relay could not finish; the message says what to do."""


def run_lister(script: Path, *, runner: Any = subprocess.run) -> dict[str, Any]:
    """The lister's JSON. Exit 0 (some channel read) and 1 (all failed) both count.

    :raises RelayError: When node or the script is missing, it times out, or prints no JSON.
    """
    node = shutil.which("node")
    if node is None:
        raise RelayError("no node on PATH; the box keeps it in ~/.local/node/bin")
    if not script.is_file():
        raise RelayError(f"the lister {script} is missing; pull ae-claude-skills on the box")
    skill_dir = script.resolve().parent.parent
    try:
        done = runner(
            [node, str(script)],
            cwd=str(skill_dir),
            capture_output=True,
            text=True,
            timeout=LISTER_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RelayError(f"the lister took over {LISTER_TIMEOUT_S} s and was stopped") from exc
    except OSError as exc:
        raise RelayError(f"could not run the lister: {exc}") from exc
    if done.returncode not in (0, 1):
        raise RelayError(f"the lister exited {done.returncode}: {(done.stderr or '')[:200]}")
    return _parse(done.stdout, "the lister")


def _parse(text: str, what: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise RelayError(f"{what} did not print JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise RelayError(f"{what} printed something other than a JSON object")
    return data


def build_body(data: dict[str, Any]) -> social.UploadsPost:
    """Keep only the contract's fields, validated the way the server will validate them."""
    try:
        return social.UploadsPost.model_validate(data)
    except ValueError as exc:
        raise RelayError(f"the lister's output is not in the contract's shape: {exc}") from exc


def media_body(data: dict[str, Any]) -> dict[str, Any]:
    """The media file as the server takes it: checked against the contract, absent fields left
    out (a field the box has not filled yet, such as ``full_file_url``, keeps what is stored).

    :raises RelayError: When an entry has a key or value the server would refuse.
    """
    try:
        body = social.MediaPost.model_validate(data)
    except ValueError as exc:
        raise RelayError(f"the media file is not in the contract's shape: {exc}") from exc
    return body.model_dump(mode="json", exclude_none=True)


def dry_report(body: social.UploadsPost, now: Any = None) -> dict[str, Any]:
    """Plan and score the reading locally on an empty state: counts the lead checks by eye."""
    now = now or social.utcnow()
    state = social.State()
    social.apply_uploads(state, body, now)
    planned = social.plan(state, now)
    scored = social.score(planned, now)
    by_kind: dict[str, int] = {}
    for slot in planned.slots.values():
        by_kind[slot.kind] = by_kind.get(slot.kind, 0) + 1
    return {
        "items": {ch: len(reading.items) for ch, reading in planned.uploads.items()},
        "slots": len(planned.slots),
        "slots_by_kind": by_kind,
        "gaps": social.gaps(planned, now),
        "score": {k: v for k, v in scored.items() if k != "weeks"},
    }


async def _call(
    client: httpx.AsyncClient, method: str, path: str, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    try:
        response = await client.request(method, path, json=body)
    except httpx.HTTPError as exc:
        raise RelayError(f"{method} {path} failed: {exc}") from exc
    if response.status_code == 401:
        raise RelayError(
            f"{method} {path} answered 401: the stored login expired; run `omnigent login "
            f"{client.base_url}` as this user"
        )
    if response.status_code >= 300:
        raise RelayError(f"{method} {path} answered {response.status_code}: {response.text[:200]}")
    try:
        return dict(response.json())
    except ValueError as exc:
        raise RelayError(f"{method} {path} answered something that is not JSON") from exc


async def post_uploads(client: httpx.AsyncClient, body: social.UploadsPost) -> dict[str, Any]:
    return await _call(client, "POST", "/v1/ae/social/uploads", body.model_dump(mode="json"))


async def run(
    *,
    script: Path,
    from_file: Path | None,
    settings: omni.Settings,
    dry_run: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
    runner: Any = subprocess.run,
) -> int:
    """Read, then print (dry run) or post; the exit status (1 when every channel failed)."""
    out = out or sys.stdout
    try:
        if from_file is not None:
            data = _parse(from_file.read_text(encoding="utf-8"), str(from_file))
        else:
            data = await asyncio.to_thread(run_lister, script, runner=runner)
        body = build_body(data)
    except (RelayError, OSError) as exc:
        print(f"social: {exc}", file=out)
        return 1
    failed = [ch for ch, post in body.channels.items() if not post.ok]
    for ch in failed:
        print(f"social: {ch} read failed: {body.channels[ch].error}", file=out)
    if dry_run:
        print(json.dumps(body.model_dump(mode="json"), indent=2), file=out)
        print(json.dumps(dry_report(body), indent=2), file=out)
        return 1 if body.channels and len(failed) == len(body.channels) else 0
    if not settings.configured:
        print(settings.problem, file=out)
        return 1
    async with omni.http_client(settings, transport=transport) as client:
        try:
            kept = await post_uploads(client, body)
        except RelayError as exc:
            print(f"social: {exc}", file=out)
            return 1
    sent = sum(len(post.items) for post in body.channels.values())
    print(
        f"social: posted {sent} uploads; the server now plans {kept.get('slots', 0)} posts",
        file=out,
    )
    return 1 if body.channels and len(failed) == len(body.channels) else 0


async def run_week(
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
    redraft: bool = False,
) -> int:
    out = out or sys.stdout
    if not settings.configured:
        print(settings.problem, file=out)
        return 1
    async with omni.http_client(settings, transport=transport) as client:
        try:
            path = "/v1/ae/social/week-redraft" if redraft else "/v1/ae/social/week"
            answer = await _call(client, "GET", path)
        except RelayError as exc:
            print(f"social: {exc}", file=out)
            return 1
    print(json.dumps(answer, indent=2), file=out)
    return 0


async def run_recent_posts(
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    out = out or sys.stdout
    if not settings.configured:
        print(settings.problem, file=out)
        return 1
    async with omni.http_client(settings, transport=transport) as client:
        try:
            answer = await _call(client, "GET", "/v1/ae/social/recent-posts")
        except RelayError as exc:
            print(f"social: {exc}", file=out)
            return 1
    print(json.dumps(answer, indent=2), file=out)
    return 0


async def run_put_drafts(
    path: Path,
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
    route: str = "/v1/ae/social/drafts",
    shape: Any = None,
) -> int:
    out = out or sys.stdout
    try:
        payload = _parse(path.read_text(encoding="utf-8"), str(path))
        if shape is not None:
            payload = shape(payload)
    except (RelayError, OSError) as exc:
        print(f"social: {exc}", file=out)
        return 1
    if not settings.configured:
        print(settings.problem, file=out)
        return 1
    async with omni.http_client(settings, transport=transport) as client:
        try:
            answer = await _call(client, "POST", route, payload)
        except RelayError as exc:
            print(f"social: {exc}", file=out)
            return 1
    print(json.dumps(answer, indent=2), file=out)
    return 0


async def run_put_media(
    path: Path,
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Post the media file to ``/social/media``; same errors and exit codes as put-drafts."""
    return await run_put_drafts(
        path,
        settings,
        transport=transport,
        out=out,
        route="/v1/ae/social/media",
        shape=media_body,
    )


VISUAL_KEYS = frozenset({"kind", "label", "full", "preview", "diagram_url", "motion", "style"})
"""Every key a candidate in the visuals file may carry."""
CAPABILITIES = {
    "visuals_fields": ["diagram_url", "motion", "style"],
    "visuals_replace": True,
    "draft_requests": True,
    "wait_request": True,
    "request_refs": True,
    "draft_sources": True,
    "fact_against": True,
    "post_checks": True,
    "yt_comments": True,
    "own_sources": True,
}
"""What this relay can send beyond the first four keys; the drafter asks with ``capabilities``."""


def _read_inside(folder: Path, rel: str) -> bytes:
    """The bytes of *rel*, a path under *folder*; a path or link that leaves it is refused."""
    target = (folder / rel).resolve()
    if not target.is_relative_to(folder.resolve()):
        raise RelayError(f"{rel} is outside {folder}; keep the files beside the visuals file")
    return target.read_bytes()


def visuals_body(path: Path) -> dict[str, Any]:
    """The ``POST /social/visuals`` body for the visuals file at *path* (pictures in base64).

    :raises RelayError: When the file is not the expected shape or a picture cannot be read.
    """
    data = _parse(path.read_text(encoding="utf-8"), str(path))
    slot = data.get("id")
    items = data.get("candidates")
    if not isinstance(slot, str) or not isinstance(items, list) or not items:
        raise RelayError(f"{path} needs an id and a non-empty candidates list")
    folder = path.parent
    candidates: list[dict[str, Any]] = []
    for n, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise RelayError(f"{path}: candidate {n} is not an object")
        if unknown := sorted(set(item) - VISUAL_KEYS):
            raise RelayError(
                f"{path}: candidate {n} has unknown key(s) {', '.join(map(repr, unknown))}; "
                "remove them or update this relay"
            )
        entry: dict[str, Any] = {"kind": item.get("kind"), "label": item.get("label")}
        if item.get("diagram_url") is not None:
            entry["diagram_url"] = item["diagram_url"]  # the server validates it
        if item.get("style") is not None:
            entry["style"] = item["style"]  # and this one
        for field in ("full", "preview"):
            rel = item.get(field)
            if not isinstance(rel, str) or not rel:
                raise RelayError(f"{path}: candidate {n} has no {field} picture")
            try:
                entry[field] = base64.b64encode(_read_inside(folder, rel)).decode("ascii")
            except (RelayError, OSError, ValueError) as exc:
                raise RelayError(f"{path}: candidate {n} {field}: {exc}") from exc
        candidates.append(entry)
    body: dict[str, Any] = {"id": slot, "candidates": candidates}
    run = data.get("request")
    if run is not None:
        if not isinstance(run, str) or not run:
            raise RelayError(f"{path}: request is not a run token")
        body["request"] = run
    return body


def motion_bodies(path: Path, body: dict[str, Any]) -> tuple[list[dict[str, str]], list[str]]:
    """The ``POST /social/visual-motion`` bodies for the file at *path*, whose set is *body*.

    Read before anything is posted, so a bad path stops the run while it can still be redone.

    The second list says which GIFs fail the server's own checks; those are left out.

    :raises RelayError: When a ``motion`` path is not a file inside the visuals file's folder.
    """
    items = _parse(path.read_text(encoding="utf-8"), str(path))["candidates"]
    found: list[dict[str, str]] = []
    bad: list[str] = []
    for n, (item, sent) in enumerate(zip(items, body["candidates"], strict=True), 1):
        rel = item.get("motion")
        if rel is None:
            continue
        if not isinstance(rel, str) or not rel:
            raise RelayError(f"{path}: candidate {n} motion is not a file path")
        try:
            gif = _read_inside(path.parent, rel)
        except (RelayError, OSError, ValueError) as exc:
            raise RelayError(f"{path}: candidate {n} motion: {exc}") from exc
        encoded = base64.b64encode(gif).decode("ascii")
        try:
            social_made.decode_gif(encoded, what=rel)
        except social_made.MadeError as exc:
            bad.append(f"{body['id']} c{n} motion left out: {exc.message}")
            continue
        found.append(
            {
                "id": body["id"],
                "c": f"c{n}",  # the server numbers the set in this order
                "sha": social_made.sha_of(base64.b64decode(sent["full"])),
                "gif": encoded,
            }
        )
    return found, bad


async def run_put_visuals(
    path: Path,
    settings: omni.Settings,
    *,
    replace: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Post one post's pictures, then their GIFs. A set that is already there (409) is not a
    failure, and its GIFs are still sent: the motion route's own guard decides, and its 409 or
    404 is then no failure either. A bad or refused GIF otherwise makes the exit status 1.

    With *replace* the set takes the place of the post's own, and any refusal is a failure. A bad
    GIF then stops the run before anything is sent. A GIF that fails after the swap still makes
    the exit status 1, but the new stills are in by then."""
    out = out or sys.stdout
    try:
        body = visuals_body(path)
        motions, bad = motion_bodies(path, body)
    except (RelayError, OSError) as exc:
        print(f"social: {exc}", file=out)
        return 1
    if replace:  # only then: an older server refuses a key it does not know
        body["replace"] = True
    if not settings.configured:
        print(settings.problem, file=out)
        return 1
    for line in bad:
        print(f"social: {line}", file=out)
    if replace and bad:
        print("social: nothing was sent; the post keeps its pictures", file=out)
        return 1
    failed = bool(bad)
    async with omni.http_client(settings, transport=transport) as client:
        had_set = False
        try:
            answer = await _call(client, "POST", "/v1/ae/social/visuals", body)
        except RelayError as exc:
            if replace or "answered 409" not in str(exc):
                print(f"social: {exc}", file=out)
                return 1
            # Not a failure of the run: the post already has its set, or was closed meanwhile.
            had_set = True
            print(f"social: {body['id']} took no pictures: {exc}", file=out)
        else:
            print(json.dumps(answer, indent=2), file=out)
            if replace and isinstance(room := answer.get("made"), int):
                # The owner's upload took the last place, so that picture's GIF has no still.
                motions = [m for m in motions if int(m["c"][1:]) <= room]
        for motion in motions:
            who = f"{motion['id']} {motion['c']}"
            try:
                await _call(client, "POST", "/v1/ae/social/visual-motion", motion)
            except RelayError as exc:
                if had_set and re.search(r" answered (404|409):", str(exc)):
                    print(
                        f"social: {who} motion already there or a different set: {exc}", file=out
                    )
                else:
                    failed = True
                    print(f"social: {who} took no motion: {exc}", file=out)
            else:
                print(f"social: {who} took its motion", file=out)
    return 1 if failed else 0


def _checks(checks: bool) -> dict[str, Any]:
    """The body of take and wait: empty without *checks*, as a server before them expects."""
    return {"checks": True} if checks else {}


async def run_take_request(
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
    checks: bool = False,
) -> int:
    """Print the oldest queued draft request, or with *checks* the oldest check when there is
    none, as one JSON line, ``{}`` when neither; exit 0."""
    out = out or sys.stdout
    if not settings.configured:
        print(settings.problem, file=out)
        return 1
    async with omni.http_client(settings, transport=transport) as client:
        try:
            answer = await _call(client, "POST", "/v1/ae/social/requests/take", _checks(checks))
        except RelayError as exc:
            print(f"social: {exc}", file=out)
            return 1
    print(json.dumps(answer), file=out)
    return 0


async def run_finish_request(
    slot_id: str,
    run_token: str,
    error: str | None,
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Report a claimed request as ok (*error* None) or failed; nonzero with the server's
    message when it refuses (409: the run is stale)."""
    out = out or sys.stdout
    if not settings.configured:
        print(settings.problem, file=out)
        return 1
    text = error.strip()[: social.MAX_REQUEST_ERROR] if error is not None else None
    body = {"id": slot_id, "run": run_token, "ok": error is None, "error": text or None}
    async with omni.http_client(settings, transport=transport) as client:
        try:
            await _call(client, "POST", "/v1/ae/social/requests/done", body)
        except RelayError as exc:
            print(f"social: {exc}", file=out)
            return 1
    print(f"social: {slot_id} request finished ({'ok' if error is None else 'failed'})", file=out)
    return 0


_VIDEO_ID = re.compile(social.VIDEO_ID)
_RUN = re.compile(r"^\S{1,64}$")


async def _post_one(
    settings: omni.Settings,
    path: str,
    body: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None,
    out: Any,
) -> dict[str, Any] | None:
    """POST *body* to *path*; the answer, or None after printing why it failed."""
    if not settings.configured:
        print(settings.problem, file=out)
        return None
    async with omni.http_client(settings, transport=transport) as client:
        try:
            return await _call(client, "POST", path, body)
        except RelayError as exc:
            print(f"social: {exc}", file=out)
            return None


async def run_dbx_take(
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Print the oldest queued DBX Tracker submit as one JSON line, ``{}`` when none; exit 0."""
    out = out or sys.stdout
    answer = await _post_one(settings, "/v1/ae/social/dbx/take", {}, transport=transport, out=out)
    if answer is None:
        return 1
    print(json.dumps(answer), file=out)
    return 0


async def run_dbx_finish(
    video_id: str,
    run_token: str,
    error: str | None,
    settings: omni.Settings,
    *,
    confirm: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Report a claimed submit as ok (*error* None) or failed; nonzero with the server's
    message when it refuses (409: the run is stale)."""
    out = out or sys.stdout
    if not _VIDEO_ID.match(video_id) or not _RUN.match(run_token):
        print("social: give the video id and run token that dbx-take printed", file=out)
        return 2
    clip = social.MAX_DBX_TEXT
    body: dict[str, Any] = {"id": video_id, "run": run_token, "ok": error is None}
    if error is None:
        body["confirm"] = (confirm or "").strip()[:clip] or None
    else:
        body["error"] = error.strip()[:clip] or "failed"
    if (
        await _post_one(settings, "/v1/ae/social/dbx/done", body, transport=transport, out=out)
        is None
    ):
        return 1
    print(
        f"social: {video_id} tracker submit finished ({'ok' if error is None else 'failed'})",
        file=out,
    )
    return 0


async def run_dbx_known(
    video_ids: Sequence[str],
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Mark videos already in the tracker done; nonzero, sending nothing, on a bad id."""
    out = out or sys.stdout
    bad = [vid for vid in video_ids if not _VIDEO_ID.match(vid)]
    if bad or not video_ids:
        print(f"social: not YouTube video ids: {', '.join(bad) or '(none given)'}", file=out)
        return 2
    ids = list(dict.fromkeys(video_ids))
    if len(ids) > social.MAX_DBX_KNOWN:
        print(f"social: at most {social.MAX_DBX_KNOWN} ids per call", file=out)
        return 2
    answer = await _post_one(
        settings, "/v1/ae/social/dbx/known", {"ids": ids}, transport=transport, out=out
    )
    if answer is None:
        return 1
    print(f"social: {answer.get('marked', 0)} of {len(ids)} marked in the DBX Tracker", file=out)
    return 0


_COMMENT_ID = re.compile(social_comments.COMMENT_ID)
_FINISH_KEYS = frozenset({"reply_id", "kind", "draft", "options", "needs"})


def _stdin_json(stdin: Any, *, required: bool) -> dict[str, Any] | str:
    """The JSON object on stdin ({} when optional and empty or a terminal), or why not."""
    if stdin is None or (not required and stdin.isatty()):
        return "nothing on stdin" if required else {}
    text = stdin.read()
    if not text.strip():
        return "nothing on stdin" if required else {}
    try:
        data = json.loads(text)
    except ValueError as exc:
        return f"stdin is not JSON ({exc})"
    return data if isinstance(data, dict) else "stdin is not a JSON object"


async def run_yt_sync(
    settings: omni.Settings,
    *,
    stdin: Any = None,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Post one channel's read (stdin JSON) and print the server's counts as one JSON line."""
    out = out or sys.stdout
    data = _stdin_json(stdin if stdin is not None else sys.stdin, required=True)
    if isinstance(data, str):
        print(f"social: yt-sync needs the sync JSON on stdin: {data}", file=out)
        return 2
    answer = await _post_one(
        settings, "/v1/ae/social/comments/sync", data, transport=transport, out=out
    )
    if answer is None:
        return 1
    print(json.dumps(answer), file=out)
    return 0


async def run_yt_take(
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Print the next comment job (send or redraft) as one JSON line, ``{}`` when none."""
    out = out or sys.stdout
    answer = await _post_one(
        settings, "/v1/ae/social/comments/take", {}, transport=transport, out=out
    )
    if answer is None:
        return 1
    print(json.dumps(answer), file=out)
    return 0


YT_WAIT_CLIENT_TIMEOUT_S = 40.0
"""The server holds ``wait`` for 25 seconds; this client gives it 15 more before giving up."""


async def _run_wait(
    settings: omni.Settings,
    path: str,
    body: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None,
    out: Any,
) -> int:
    """Print ``{"ready": true|false}`` once the server answers its long poll at *path*."""
    out = out or sys.stdout
    if not settings.configured:
        print(settings.problem, file=out)
        return 1
    async with omni.http_client(settings, transport=transport) as client:
        client.timeout = httpx.Timeout(YT_WAIT_CLIENT_TIMEOUT_S)
        try:
            answer = await _call(client, "POST", path, body)
        except RelayError as exc:
            print(f"social: {exc}", file=out)
            return 1
    print(json.dumps({"ready": answer.get("ready") is True}), file=out)
    return 0


async def run_yt_wait(
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Wait for a comment job."""
    return await _run_wait(
        settings, "/v1/ae/social/comments/wait", {}, transport=transport, out=out
    )


async def run_wait_request(
    settings: omni.Settings,
    *,
    checks: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Wait for a draft request, or with *checks* also for a check of a post's text."""
    return await _run_wait(
        settings, "/v1/ae/social/requests/wait", _checks(checks), transport=transport, out=out
    )


async def run_put_check(
    path: Path,
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Post what a claimed check found; same errors and exit codes as put-drafts."""
    return await run_put_drafts(
        path,
        settings,
        transport=transport,
        out=out,
        route="/v1/ae/social/requests/check-done",
    )


async def run_ref_picture(
    slot_id: str,
    run_token: str,
    ref: str,
    target: Path,
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Write one pasted picture of a claimed request to *target* as a JPEG."""
    out = out or sys.stdout
    body = {"id": slot_id, "run": run_token, "ref": ref}
    answer = await _post_one(
        settings, "/v1/ae/social/requests/ref", body, transport=transport, out=out
    )
    if answer is None:
        return 1
    try:
        data = social_made.decode_jpeg(
            str(answer.get("data", "")), limit=social_made.MAX_FULL_BYTES, what="the picture"
        )
        target.write_bytes(data)
    except (social_made.MadeError, OSError) as exc:
        print(f"social: {ref} was not written: {exc}", file=out)
        return 1
    print(f"social: {ref} written to {target}", file=out)
    return 0


async def run_yt_finish(
    item_id: str,
    run_token: str,
    error: str | None,
    settings: omni.Settings,
    *,
    stdin: Any = None,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Report a taken job as ok (*error* None) or failed; 3 when the server answers 409 (the
    run is stale), 1 on any other failure."""
    out = out or sys.stdout
    if not _COMMENT_ID.match(item_id) or not _RUN.match(run_token):
        print("social: give the comment id and run token that yt-take printed", file=out)
        return 2
    extra = _stdin_json(stdin if stdin is not None else sys.stdin, required=False)
    if isinstance(extra, str):
        print(f"social: yt-finish stdin: {extra}", file=out)
        return 2
    body: dict[str, Any] = {"id": item_id, "run": run_token, "ok": error is None}
    body |= {k: v for k, v in extra.items() if k in _FINISH_KEYS}
    if error is not None:
        body["error"] = error.strip()[: social_comments.MAX_ERROR] or "failed"
    if not settings.configured:
        print(settings.problem, file=out)
        return 1
    async with omni.http_client(settings, transport=transport) as client:
        try:
            await _call(client, "POST", "/v1/ae/social/comments/done", body)
        except RelayError as exc:
            print(f"social: {exc}", file=out)
            return 3 if " answered 409" in str(exc) else 1
    print(json.dumps({"ok": True}), file=out)
    return 0


async def run_yt_sent(
    settings: omni.Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    out: Any = None,
) -> int:
    """Print the last generic lines Reid sent, newest first, as one JSON line."""
    out = out or sys.stdout
    answer = await _post_one(
        settings, "/v1/ae/social/comments/sent", {}, transport=transport, out=out
    )
    if answer is None:
        return 1
    print(json.dumps(answer), file=out)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ae_omni_policies.social_relay",
        description="Post the YouTube uploads to the OmniGent server's Social card.",
    )
    parser.add_argument("--dry-run", action="store_true", help="print, do not post")
    parser.add_argument(
        "--from-file", default=None, help="a saved lister output to use instead of running node"
    )
    parser.add_argument(
        "--lister",
        default=None,
        help=f"the lister script (default: ${LISTER_ENV}, else the box path)",
    )
    sub = parser.add_subparsers(dest="command")
    week = sub.add_parser("week", help="print the open posts that still need a draft")
    week.add_argument(
        "--redraft",
        action="store_true",
        help="also list open posts whose draft is the drafter's own and unedited",
    )
    sub.add_parser("recent-posts", help="print the posts already out or planned")
    put = sub.add_parser("put-drafts", help="post a drafts JSON file to the server")
    put.add_argument("file")
    media = sub.add_parser("put-media", help="post the Shorts' LinkedIn files and ids")
    media.add_argument("file")
    vis = sub.add_parser("put-visuals", help="post one post's made pictures to the server")
    vis.add_argument("file")
    vis.add_argument(
        "--replace",
        action="store_true",
        help="swap the pictures the post has; the owner's own upload stays. A bad GIF stops it "
        "before anything is sent; if one fails after the swap it exits 1 with the new stills in",
    )
    sub.add_parser("capabilities", help="print what this relay can send, as one JSON line")
    with_checks = "also checks of a post's text, for a drafter that knows them"
    take = sub.add_parser("take-request", help="print the oldest queued draft request, or {}")
    take.add_argument("--checks", action="store_true", help=with_checks)
    wait = sub.add_parser(
        "wait-request", help='hold up to 25 s; print {"ready": true} when a request can be taken'
    )
    wait.add_argument("--checks", action="store_true", help=with_checks)
    check = sub.add_parser("put-check", help="post what a claimed check found (a JSON file)")
    check.add_argument("file")
    ref = sub.add_parser("ref-picture", help="write a pasted picture of a claimed request")
    for name, what in (
        ("--id", "the post id take-request printed"),
        ("--run", "the run token take-request printed"),
        ("--ref", "one of the refs take-request printed"),
        ("--out", "the JPEG file to write"),
    ):
        ref.add_argument(name, required=True, help=what)
    finish = sub.add_parser("finish-request", help="report how a claimed draft request ended")
    finish.add_argument("id")
    finish.add_argument("run")
    ended = finish.add_mutually_exclusive_group(required=True)
    ended.add_argument("--ok", action="store_true", help="the draft landed")
    ended.add_argument("--error", default=None, help="what failed (300 characters kept)")
    sub.add_parser("dbx-take", help="print the oldest queued DBX Tracker submit, or {}")
    dbx_finish = sub.add_parser("dbx-finish", help="report how a claimed tracker submit ended")
    dbx_finish.add_argument("id", help="the YouTube video id dbx-take printed")
    dbx_finish.add_argument("run", help="the run token dbx-take printed")
    dbx_ended = dbx_finish.add_mutually_exclusive_group(required=True)
    dbx_ended.add_argument("--ok", action="store_true", help="the tracker took it")
    dbx_ended.add_argument("--error", default=None, help="what failed (300 characters kept)")
    dbx_finish.add_argument(
        "--confirm", default=None, help="with --ok: the tracker's confirmation (300 kept)"
    )
    dbx_known = sub.add_parser("dbx-known", help="mark videos already in the tracker done")
    dbx_known.add_argument("ids", nargs="+", help="YouTube video ids")
    sub.add_parser("yt-sync", help="post one channel's YouTube comments read (JSON on stdin)")
    sub.add_parser("yt-take", help="print the next YouTube comment send or redraft job, or {}")
    sub.add_parser(
        "yt-wait", help='hold up to 25 s; print {"ready": true} when a job can be taken'
    )
    yt_finish = sub.add_parser("yt-finish", help="report how a taken comment job ended")
    yt_finish.add_argument("id", help="the comment id yt-take printed")
    yt_finish.add_argument("run", help="the run token yt-take printed")
    yt_ended = yt_finish.add_mutually_exclusive_group(required=True)
    yt_ended.add_argument("--ok", action="store_true", help="the job finished")
    yt_ended.add_argument("--error", default=None, help="what failed (300 characters kept)")
    sub.add_parser("yt-sent", help="print the last generic replies sent, newest first")
    args = parser.parse_args(argv)
    if args.command == "capabilities":
        print(json.dumps(CAPABILITIES))
        return 0
    settings = omni.Settings.from_env()
    if args.command == "week":
        return asyncio.run(run_week(settings, redraft=args.redraft))
    if args.command == "recent-posts":
        return asyncio.run(run_recent_posts(settings))
    if args.command == "put-drafts":
        return asyncio.run(run_put_drafts(Path(args.file), settings))
    if args.command == "put-media":
        return asyncio.run(run_put_media(Path(args.file), settings))
    if args.command == "put-visuals":
        return asyncio.run(run_put_visuals(Path(args.file), settings, replace=args.replace))
    if args.command == "take-request":
        return asyncio.run(run_take_request(settings, checks=args.checks))
    if args.command == "wait-request":
        return asyncio.run(run_wait_request(settings, checks=args.checks))
    if args.command == "put-check":
        return asyncio.run(run_put_check(Path(args.file), settings))
    if args.command == "ref-picture":
        return asyncio.run(run_ref_picture(args.id, args.run, args.ref, Path(args.out), settings))
    if args.command == "finish-request":
        return asyncio.run(
            run_finish_request(args.id, args.run, None if args.ok else args.error, settings)
        )
    if args.command == "dbx-take":
        return asyncio.run(run_dbx_take(settings))
    if args.command == "dbx-finish":
        if args.confirm is not None and not args.ok:
            parser.error("--confirm goes with --ok")
        return asyncio.run(
            run_dbx_finish(
                args.id, args.run, None if args.ok else args.error, settings, confirm=args.confirm
            )
        )
    if args.command == "dbx-known":
        return asyncio.run(run_dbx_known(args.ids, settings))
    if args.command == "yt-sync":
        return asyncio.run(run_yt_sync(settings))
    if args.command == "yt-take":
        return asyncio.run(run_yt_take(settings))
    if args.command == "yt-wait":
        return asyncio.run(run_yt_wait(settings))
    if args.command == "yt-finish":
        return asyncio.run(
            run_yt_finish(args.id, args.run, None if args.ok else args.error, settings)
        )
    if args.command == "yt-sent":
        return asyncio.run(run_yt_sent(settings))
    script = Path(args.lister or os.environ.get(LISTER_ENV) or DEFAULT_LISTER)
    return asyncio.run(
        run(
            script=script,
            from_file=Path(args.from_file) if args.from_file else None,
            settings=settings,
            dry_run=args.dry_run,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
