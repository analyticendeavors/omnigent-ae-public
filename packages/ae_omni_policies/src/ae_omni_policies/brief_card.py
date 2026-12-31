"""The master chat's two server-drawn cards (2026-12-03): the live status card and the brief.

Both come from the fleet snapshot (:mod:`ae_omni_policies.fleet_state`) and nothing else, so
every title and link in them is server data: the model writes at most one opening line above the
brief and no word of either card. Neither builder touches the seen store, so drawing a card never
hides news from the model (the route also skips the re-brief prune for these views). A failed
source is named in both cards and their counts are marked unknown, never shown as zero.

- :func:`live_view` is the JSON the web's pinned card redraws every minute
  (``GET /v1/ae/fleet-state?view=card``). It is data only; the web renders each string as text
  and links only a pull request address or the box's own ``/c/<id>`` path.
- :func:`brief_pop_up` builds the decisions card the ``brief_card`` tool shows as a pop-up, the
  same path the queue card takes (:mod:`ae_omni_policies.queue_card`). It claims no check on
  the pick: Merge is the owner's click on the existing pull request merge route (the server's
  merge gate still decides), Open is a link, and Answer only tells the master chat which
  session to relay.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from ae_omni_policies.question_shape import clean_title

KIND = "brief"
FIELD = "choice"
DONE = "Done"
ANSWER_PREFIX = "Answer "
#: Rows kept in each list; the rest are counted.
LIVE_STOPPED = 5
LIVE_PRS = 6
LIVE_MERGED = 5
NEEDS_ROWS = 8
HANDLED_LINES = 6
LINE_CAP = 100
SOURCES_SHOWN = 5
WATCH_ROWS = 3
WATCH_CAP = 300
_PR_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([0-9]+)")
_ID = re.compile(r"[0-9a-f]{32}")
#: Fixed words for why a session waits, so no session text says it for itself.
WHY = {
    "merge": "has a green pull request to merge",
    "answer": "waits on a pop-up or an approval",
    "gate": "has an open gate",
    "blocked": "is blocked",
    "review": "is ready for your look",
    "failed": "stopped with an error",
}


def pr_ref(url: object) -> tuple[str, int] | None:
    """``("owner/repo", number)`` for a GitHub pull request address, else ``None``."""
    match = _PR_URL.fullmatch(str(url or ""))
    return (match.group(1), int(match.group(2))) if match else None


def _digest_prs(digest: Mapping[str, Any], *, merged: bool = False) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for row in digest.get("sessions") or []:
        for pull in row.get("pr") or []:
            url, ref = pull.get("url"), pr_ref(pull.get("url"))
            if not ref or url in seen or (pull.get("att") == "close_out") is not merged:
                continue
            seen.add(str(url))
            out.append({"url": url, "n": ref[1], "repo": ref[0], "ci": pull.get("ci"), "row": row})
    return sorted(out, key=lambda p: (p["repo"], p["n"]))


def _sources(digest: Mapping[str, Any]) -> list[str]:
    """The reads that failed, in the snapshot's own words, so a short count is not read as zero."""
    return [clean_title(str(x))[:LINE_CAP] for x in (digest.get("sources") or [])[:SOURCES_SHOWN]]


def _orphans(digest: Mapping[str, Any]) -> dict[str, Any]:
    """Open pull requests no session owns: ``{"n": count, "prs": [{url, n, repo, ci}]}``."""
    raw = digest.get("orphan_prs") or {}
    prs = []
    for url in raw.get("urls") or []:
        ref = pr_ref(url)
        if ref:
            prs.append({"url": url, "n": ref[1], "repo": ref[0], "ci": "unknown"})
    return {"n": max(int(raw.get("n") or 0), len(prs)), "prs": prs}


def live_view(digest: Mapping[str, Any]) -> dict[str, Any]:
    """The live card's JSON for *digest*: working, stopped, deploy, pull requests, waiting."""
    slots = digest.get("slots") or {}
    stopped = [
        {"id": s["id"], "t": str(s.get("t") or "")}
        for s in digest.get("stopped") or []
        if isinstance(s, Mapping) and _ID.fullmatch(str(s.get("id")))
    ]
    deploy = digest.get("deploy") or {}
    waiting = [u for u in deploy.get("merged_unreleased") or [] if pr_ref(u)]
    open_prs = _digest_prs(digest)
    orphans = _orphans(digest)
    until = deploy.get("hold_until")
    shown_prs = [
        {"url": p["url"], "n": p["n"], "ci": p["ci"] or "unknown"}
        for p in (open_prs + orphans["prs"])[:LIVE_PRS]
    ]
    return {
        "v": 1,
        "as_of": digest.get("as_of"),
        "working": {
            "n": int(slots.get("used") or 0),
            "limit": int(slots.get("limit") or 0),
            "over": bool(slots.get("over")),
        },
        "stopped": stopped[:LIVE_STOPPED],
        "stopped_more": max(len(stopped) - LIVE_STOPPED, 0),
        "deploy": {
            "held": bool(deploy.get("held")),
            "until": until if isinstance(until, str) else None,
            "running": str(deploy["running"]) if deploy.get("running") else None,
            "merged": [{"url": u, "n": pr_ref(u)[1]} for u in waiting[:LIVE_MERGED]],  # type: ignore[index]
            "merged_more": max(len(waiting) - LIVE_MERGED, 0),
        },
        "prs": shown_prs,
        "prs_more": max(len(open_prs) + orphans["n"] - len(shown_prs), 0),
        "waiting": int((digest.get("counts") or {}).get("waiting") or 0),
        "sources": _sources(digest),
    }


def _session(row: Mapping[str, Any]) -> dict[str, str]:
    return {"id": str(row["id"]), "title": clean_title(str(row.get("t") or row["id"]))}


def _needs(digest: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The decisions in order: merges, then answers, then everything that wants a look.

    A session can owe several: one Merge row per green pull request and each question or gate
    it holds (its own and its helpers'), each on its own. A helper's question belongs to its
    lead's row but Answer targets the helper.
    """
    asks: dict[str, list[Mapping[str, Any]]] = {}
    for a in digest.get("ask") or []:
        if isinstance(a, Mapping) and a.get("id"):
            asks.setdefault(str(a.get("lead") or a["id"]), []).append(a)
    merges: list[dict[str, Any]] = []
    answers: list[dict[str, Any]] = []
    looks: list[dict[str, Any]] = []
    for row in digest.get("sessions") or []:
        if row.get("move") != "user" or not _ID.fullmatch(str(row.get("id"))):
            continue
        base = {"session": _session(row), "age": str(row.get("age") or "") or "now"}
        closing = bool(row.get("closeout"))  # shown under "I handled", not here
        found = False
        if row.get("s") == "review" and not closing:
            for pull in row.get("pr") or []:
                ref = pr_ref(pull.get("url"))
                if pull.get("ci") == "pass" and not pull.get("att") and ref:
                    found = True
                    merges.append(
                        base
                        | {
                            "kind": "merge",
                            "why": WHY["merge"],
                            "pr": {"url": pull["url"], "repo": ref[0], "number": ref[1]},
                        }
                    )
        for ask in asks.get(str(row["id"]), []):
            if ask.get("kind") == "awaiting" and _ID.fullmatch(str(ask.get("id"))):
                found = True
                answers.append(
                    base | {"kind": "answer", "why": WHY["answer"], "answer_id": str(ask["id"])}
                )
            elif ask.get("kind") == "gate":
                found = True
                looks.append(base | {"kind": "open", "why": WHY["gate"]})
        if not found and not closing:
            why = (
                "failed"
                if row.get("failed")
                else "review"
                if row.get("s") == "review"
                else "blocked"
            )
            looks.append(base | {"kind": "open", "why": WHY[why]})
    return merges + answers + looks


def _handled(digest: Mapping[str, Any]) -> list[str]:
    """Housekeeping the master chat owns: merged pull requests to close out, re-briefs sent."""
    lines: list[str] = []
    for row in digest.get("sessions") or []:
        title = clean_title(str(row.get("t") or row.get("id")))
        pulls = row.get("pr") or []
        if row.get("closeout"):
            lines.append(f"{title}: merged, ready to close")
        elif any(p.get("rebriefed") for p in pulls):
            lines.append(f"{title}: sent back to fix its pull request")
    return lines


def _watching(digest: Mapping[str, Any]) -> str:
    slots, deploy = digest.get("slots") or {}, digest.get("deploy") or {}
    counts = digest.get("counts") or {}
    parts = [
        f"{int(slots.get('used') or 0)} working"
        + (f" (limit {int(slots['limit'])})" if slots.get("limit") else "")
    ]
    if deploy.get("held"):
        parts.append("deploy held")
    elif deploy.get("running"):
        parts.append(f"deploy {clean_title(str(deploy['running']))} running")
    if counts.get("lot_due"):
        parts.append(f"{int(counts['lot_due'])} Parking Lot items due")
    if counts.get("needs_look"):
        parts.append(f"{int(counts['needs_look'])} to look at")
    orphans = _orphans(digest)["n"]
    if orphans:
        parts.append(f"{orphans} pull request{'s' if orphans != 1 else ''} no session owns")
    if _sources(digest):
        parts.append("some reads failed, counts may be low")
    return "Watching: " + " · ".join(parts)


def _watch_detail(digest: Mapping[str, Any]) -> dict[str, Any]:
    """The rows behind the Watching counts: things to look at, due Parking Lot items, orphans."""
    look = [clean_title(str(x))[:LINE_CAP] for x in (digest.get("needs_look") or [])]
    lot = [
        clean_title(str(i.get("t") or ""))[:LINE_CAP]
        for i in digest.get("lot_due") or []
        if isinstance(i, Mapping)
    ]
    orphans = _orphans(digest)
    return {
        "look": look[:WATCH_ROWS],
        "lot": [t for t in lot if t][:WATCH_ROWS],
        "orphans": {
            "n": orphans["n"],
            "prs": [
                {"url": p["url"], "repo": p["repo"], "number": p["n"]}
                for p in orphans["prs"][:WATCH_ROWS]
            ],
        },
    }


def brief_pop_up(digest: Mapping[str, Any]) -> dict[str, Any]:
    """The decisions card as a pop-up: ``{"schema", "values", "card", "message"}``.

    Always built, even with nothing waiting (the card then says so in its own header), so the
    morning brief always shows what the server read.
    """
    needs = _needs(digest)
    shown = needs[:NEEDS_ROWS]
    rows: list[dict[str, Any]] = []
    values = [DONE]
    for i, need in enumerate(shown, start=1):
        row = {"key": f"r{i}", "n": i, **need}
        if need["kind"] == "answer":
            row["value"] = f"{ANSWER_PREFIX}{i}"
            values.append(row["value"])
        rows.append(row)
    handled = _handled(digest)
    card: dict[str, Any] = {
        "v": 1,
        "kind": KIND,
        "total": len(needs),
        "rows": rows,
        "more": max(len(needs) - len(shown), 0),
        "handled": {
            "count": len(handled),
            "lines": [line[:LINE_CAP] for line in handled[:HANDLED_LINES]],
        },
        "watching": _watching(digest)[:WATCH_CAP],
        "watch": _watch_detail(digest),
        "sources": _sources(digest),
        "done": {"value": DONE, "label": DONE},
    }
    unknown = bool(card["sources"])
    message = f"Master chat · {len(needs)}{'+' if unknown else ''} need you"
    schema = {
        "type": "object",
        "properties": {FIELD: {"type": "string", "title": message, "enum": values}},
        "required": [FIELD],
        "x-ae-card": card,
    }
    return {"schema": schema, "values": values, "card": card, "message": message}


__all__ = ["ANSWER_PREFIX", "DONE", "KIND", "WHY", "brief_pop_up", "live_view", "pr_ref"]
