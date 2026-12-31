"""``put-visuals --replace``: an open post's made pictures swapped for a new set (2026-12-24)."""

from __future__ import annotations

import base64
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_social_made import (
    OTHER_USER,
    OWNER,
    _b64,
    _first,
    _gif,
    _jpeg,
    _motion,
    _seed,
    _set,
    _set_up,  # noqa: F401 (fixture)
    _spec,
    _whole,
    admin,  # noqa: F401 (fixture)
)
from test_social_new import _parts, _picture, _post_new, _upload

from ae_omni_policies import omni, social, social_made, social_relay

URL = "/v1/ae/social/visuals"


def _new_set(n: int, start: int = 11) -> list[dict[str, Any]]:
    return [
        {
            "kind": "picture",
            "label": f"New {i}",
            "full": _b64(_jpeg(i)),
            "preview": _b64(_jpeg(i, 400)),
        }
        for i in range(start, start + n)
    ]


async def _send(
    client: httpx.AsyncClient, sid: str, candidates: list[dict[str, Any]], **extra: Any
) -> httpx.Response:
    body = {"id": sid, "candidates": candidates, **extra}
    return await client.post(URL, json=body, headers=OWNER)


async def _row(client: httpx.AsyncClient, sid: str) -> dict[str, Any]:
    got = await client.post("/v1/ae/social/slot", json={"id": sid}, headers=OWNER)
    assert got.status_code == 200, got.text
    return dict(got.json())


async def _post(client: httpx.AsyncClient, kind: str) -> str:
    """An open post of *kind*; the tool and expert ones with four made pictures."""
    page = await _seed(client)
    if kind == "own":
        return str((await _post_new(client)).json()["id"])
    sid = _first(page, kind, within_days=35)
    assert (await _send(client, sid, _set(4))).status_code == 200
    return sid


@pytest.mark.parametrize("kind", ["tool", "expert", "own"])
async def test_each_kind_takes_a_new_set(
    client: httpx.AsyncClient,
    admin: dict[str, str],  # noqa: F811
    kind: str,
) -> None:
    sid = await _post(client, kind)
    # The owner's own text and an earlier pick of a made picture are no obstacle.
    edit = {"id": sid, "text": "The owner's words"}
    assert (await client.post("/v1/ae/social/draft", json=edit, headers=OWNER)).is_success
    if kind != "own":
        pick = {"id": sid, "choice": "c3"}
        got = await client.post("/v1/ae/social/visual-choice", json=pick, headers=OWNER)
        assert got.status_code == 200, got.text
    refused = await _send(client, sid, _new_set(2))
    assert refused.status_code == 409, refused.text  # without the option nothing changes
    got = await _send(client, sid, _new_set(2), replace=True)
    assert got.status_code == 200, got.text
    assert got.json() == {"ok": True, "id": sid, "candidates": 2, "made": 2}
    row = await _row(client, sid)
    assert [(v["id"], v["label"]) for v in row["visuals"]] == [("c1", "New 11"), ("c2", "New 12")]
    assert row["visual_choice"] == "c1"
    assert row["draft"]["text"] == "The owner's words"
    assert await _whole(client, sid) == _jpeg(11)


async def test_the_owners_upload_stays_and_keeps_its_place(
    client: httpx.AsyncClient,
    admin: dict[str, str],  # noqa: F811
) -> None:
    sid = await _post(client, "tool")
    mine = (await _upload(client, sid, _parts(_picture(size=(40, 30))))).json()["sha"]
    shown = await _whole(client, sid)
    got = await _send(client, sid, _new_set(5), replace=True)
    assert got.json() == {"ok": True, "id": sid, "candidates": 5, "made": 4}
    row = await _row(client, sid)
    assert [v["label"] for v in row["visuals"]] == [
        *(f"New {n}" for n in range(11, 15)),
        "Your picture",
    ]
    assert row["visuals"][-1]["key"] == mine
    assert (row["visual_choice"], row["visual_choice_by"]) == ("c5", "reid")
    assert await _whole(client, sid) == shown
    # Fewer new ones: it moves up with them. Once a made one is picked, the new first is shown.
    assert (await _send(client, sid, _new_set(1, 21), replace=True)).json()["candidates"] == 2
    assert (await _row(client, sid))["visual_choice"] == "c2"
    pick = {"id": sid, "choice": "c1"}
    await client.post("/v1/ae/social/visual-choice", json=pick, headers=OWNER)
    await _send(client, sid, _new_set(2, 31), replace=True)
    row = await _row(client, sid)
    assert row["visual_choice"] == "c1" and row["visuals"][-1]["key"] == mine
    assert await _whole(client, sid) == _jpeg(31)


def test_no_picture_stays_no_picture() -> None:
    def visuals(**fields: Any) -> social.VisualSet:
        one = social.MadeVisual(id="c1", kind="diagram", label="D", sha="0" * 16)
        return social.VisualSet(candidates=[one], at=datetime.now(UTC), **fields)

    new = visuals(chosen="c1")
    assert social._replaced(visuals(chosen="none", by="reid"), new).chosen == "none"


async def test_what_a_replacement_refuses(
    client: httpx.AsyncClient,
    admin: dict[str, str],  # noqa: F811
) -> None:
    sid = await _post(client, "expert")
    before = (await _row(client, sid))["visuals"]
    body = {"id": sid, "candidates": _new_set(1), "replace": True}
    assert (await client.post(URL, json=body, headers=OTHER_USER)).status_code == 403
    assert (await _send(client, sid, _new_set(6), replace=True)).status_code == 422
    bad = [{**_new_set(1)[0], "full": _b64(b"no picture" * 9)}]
    assert (await _send(client, sid, bad, replace=True)).status_code == 400
    assert (await _send(client, "li-tool-1999w01", _new_set(1), replace=True)).status_code == 404
    community = await _post_new(client, platform="yt_community", channel="ae")
    assert community.status_code == 200, community.text
    wrong = await _send(client, community.json()["id"], _new_set(1), replace=True)
    assert wrong.status_code == 422 and "LinkedIn" in wrong.text
    skipped = await client.post("/v1/ae/social/skip", json={"id": sid}, headers=OWNER)
    assert skipped.status_code == 200, skipped.text
    closed = await _send(client, sid, _new_set(1), replace=True)
    assert closed.status_code == 409 and "closed" in closed.text
    assert (await _row(client, sid))["visuals"] == before


@pytest.mark.parametrize("where", ["store", "record"])
async def test_a_failed_upload_leaves_the_old_set(
    client: httpx.AsyncClient,
    admin: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    where: str,
) -> None:
    sid = await _post(client, "tool")
    before = await _row(client, sid)
    with monkeypatch.context() as patch:
        if where == "store":  # the second of three files cannot be written
            store = social_made.store(social.state_file())
            real, seen = store.put, []

            def put(slot: str, full: bytes, preview: bytes) -> str:
                seen.append(slot)
                if len(seen) == 2:
                    raise social_made.MadeError(500, "the disk is full")
                return real(slot, full, preview)

            patch.setattr(store, "put", put)
        else:

            def refuse(*_: Any, **__: Any) -> None:
                raise social.SocialError(409, "that post is closed; reopen it first")

            patch.setattr(social, "apply_visuals", refuse)
        got = await _send(client, sid, _new_set(3), replace=True)
        assert got.status_code == (500 if where == "store" else 409), got.text
    after = await _row(client, sid)
    assert (after["visuals"], after["visual_choice"]) == (
        before["visuals"],
        before["visual_choice"],
    )
    for n in range(1, 5):
        assert await _whole(client, sid, f"?c=c{n}") == _jpeg(n)


async def test_a_new_still_takes_its_gif_by_the_same_route(
    client: httpx.AsyncClient,
    admin: dict[str, str],  # noqa: F811
) -> None:
    sid = await _post(client, "tool")
    for n in (1, 2):  # the most a post may hold
        got = await _motion(client, sid, f"c{n}", social_made.sha_of(_jpeg(n)))
        assert got.status_code == 200, got.text
    await _send(client, sid, _new_set(2), replace=True)
    row = await _row(client, sid)
    assert not any(v.get("motion") for v in row["visuals"])
    sha = social_made.sha_of(_jpeg(11))
    assert (await _motion(client, sid, "c1", sha)).status_code == 200
    assert await _whole(client, sid, f"?c=c1&motion=1&sha={sha}") == _gif()


async def test_a_pick_from_an_old_card_is_refused_after_a_replacement(
    client: httpx.AsyncClient,
    admin: dict[str, str],  # noqa: F811
) -> None:
    sid = await _post(client, "tool")

    async def pick(**more: str) -> httpx.Response:
        body = {"id": sid, "choice": "c2", **more}
        return await client.post("/v1/ae/social/visual-choice", json=body, headers=OWNER)

    tapped = social_made.sha_of(_jpeg(2))
    assert (await pick(sha=tapped)).status_code == 200
    await _send(client, sid, _new_set(3), replace=True)
    stale = await pick(sha=tapped)
    assert stale.status_code == 409
    assert "the pictures changed; reload the card" in stale.text
    assert (await _row(client, sid))["visual_choice"] == "c1"
    assert (await pick(sha=social_made.sha_of(_jpeg(12)))).status_code == 200
    assert (await pick()).status_code == 200  # without it, as before


async def test_a_made_picture_may_not_carry_the_uploads_label(
    client: httpx.AsyncClient,
    admin: dict[str, str],  # noqa: F811
) -> None:
    sid = await _post(client, "tool")
    fake = [{**_new_set(1)[0], "label": social.UPLOAD_LABEL}]
    got = await _send(client, sid, fake, replace=True)
    assert got.status_code == 422 and "own upload" in got.text


# ── the relay ───────────────────────────────────────────────────────────────


async def _relay(
    spec: Path, answer: httpx.Response, *, replace: bool = True
) -> tuple[int, list[tuple[str, dict[str, Any]]], str]:
    seen: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)))
        return answer if request.url.path == URL else httpx.Response(200, json={"ok": True})

    out = io.StringIO()
    code = await social_relay.run_put_visuals(
        spec,
        omni.Settings(server_url="https://omni.test", token="secret-token-2"),
        replace=replace,
        transport=httpx.MockTransport(handler),
        out=out,
    )
    return code, seen, out.getvalue()


async def test_the_relay_names_the_option_only_when_asked(tmp_path: Path) -> None:
    ok = httpx.Response(200, json={"ok": True, "candidates": 1, "made": 1})
    code, seen, _ = await _relay(_spec(tmp_path), ok)
    assert code == 0 and seen[0][1]["replace"] is True
    code, seen, _ = await _relay(_spec(tmp_path), ok, replace=False)
    assert code == 0 and "replace" not in seen[0][1]


async def test_a_refused_replacement_is_a_failure_and_sends_no_gif(tmp_path: Path) -> None:
    (tmp_path / "c1.gif").write_bytes(_gif())
    spec = _spec(tmp_path, motion="c1.gif")
    closed = httpx.Response(409, json={"error": {"message": "that post is closed"}})
    code, seen, said = await _relay(spec, closed)
    assert code == 1 and "that post is closed" in said
    assert [path for path, _ in seen] == [URL]


@pytest.mark.parametrize(("room", "gifs"), [(1, 1), (0, 0)])
async def test_a_picture_that_found_no_room_sends_no_gif(
    tmp_path: Path, room: int, gifs: int
) -> None:
    (tmp_path / "c1.gif").write_bytes(_gif())
    spec = _spec(tmp_path, motion="c1.gif")
    ok = httpx.Response(200, json={"ok": True, "candidates": 5, "made": room})
    code, seen, _ = await _relay(spec, ok)
    assert code == 0 and len(seen) == 1 + gifs
    if gifs:
        assert base64.b64decode(seen[1][1]["gif"]) == _gif()


async def test_a_bad_gif_stops_a_replacement_before_anything_is_sent(tmp_path: Path) -> None:
    (tmp_path / "c1.gif").write_bytes(_gif(width=1201))
    spec = _spec(tmp_path, motion="c1.gif")
    ok = httpx.Response(200, json={"ok": True, "candidates": 1, "made": 1})
    code, seen, said = await _relay(spec, ok)
    assert code == 1 and seen == [] and "nothing was sent" in said
    code, seen, _ = await _relay(spec, ok, replace=False)
    assert code == 1 and len(seen) == 1  # without the option the stills still go


def test_the_command_line_takes_the_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    got: list[bool] = []

    async def run(_: Path, __: Any, *, replace: bool) -> int:
        got.append(replace)
        return 0

    monkeypatch.setattr(social_relay, "run_put_visuals", run)
    assert social_relay.main(["put-visuals", "a.json"]) == 0
    assert social_relay.main(["put-visuals", "a.json", "--replace"]) == 0
    assert got == [False, True]
