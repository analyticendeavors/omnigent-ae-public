"""Made pictures for Social posts: store, routes, drafting list and relay (2026-11-15)."""

from __future__ import annotations

import base64
import io
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from ae_omni_policies import omni, social, social_made, social_relay, social_visual

TOOLS = [
    {
        "id": "diagram",
        "name": "Diagram tool",
        "url": "https://tools.example.com/diagram",
        "image": "https://tools.example.com/og-card-1200.jpg",
    }
]
OWNER = {"X-Forwarded-Email": "owner@example.com"}
OTHER_USER = {"X-Forwarded-Email": "user-b@example.com"}


def _jpeg(n: int, size: int = 50_000) -> bytes:
    return b"\xff\xd8\xff" + bytes([n]) * size


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


@pytest.fixture(autouse=True)
def _set_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    monkeypatch.setenv(social.TOOLS_ENV, json.dumps(TOOLS))
    monkeypatch.setenv(social.CHANNEL_IDS_ENV, json.dumps({"ae": "UCexample", "hc": "UCother"}))
    monkeypatch.setenv(social_visual.IMAGE_HOSTS_ENV, "tools.example.com")


@pytest.fixture()
def admin(ae_admins: set[str]) -> dict[str, str]:
    return OWNER


async def _seed(client: httpx.AsyncClient) -> dict[str, Any]:
    now = datetime.now(UTC)
    body = {
        "read_at": now.isoformat(),
        "channels": {
            "ae": {"ok": True, "error": None, "items": []},
            "hc": {"ok": True, "error": None, "items": []},
        },
    }
    got = await client.post("/v1/ae/social/uploads", json=body, headers=OWNER)
    assert got.status_code == 200, got.text
    return (await client.get("/v1/ae/social", headers=OWNER)).json()


def _first(page: dict[str, Any], kind: str, *, within_days: int = 7) -> str:
    end = datetime.now(UTC) + timedelta(days=within_days)
    return next(
        row["id"]
        for row in page["slots"]
        if row["kind"] == kind
        and row["state"] == "planned"
        and datetime.fromisoformat(row["due"]) <= end
    )


def _set(n: int = 4) -> list[dict[str, Any]]:
    kinds = ["diagram", "picture", "screenshot", "diagram", "picture"]
    return [
        {
            "kind": kinds[i],
            "label": f"Candidate {i + 1}",
            "full": _b64(_jpeg(i + 1)),
            "preview": _b64(_jpeg(i + 1, 2_000)),
        }
        for i in range(n)
    ]


async def _visual(client: httpx.AsyncClient, slot: str, query: str = "") -> httpx.Response:
    return await client.get(f"/v1/ae/social/visual/{slot}/0{query}", headers=OWNER)


async def _whole(client: httpx.AsyncClient, slot: str, query: str = "") -> bytes:
    head = (await _visual(client, slot, query)).json()
    parts = [head["data"]]
    for part in range(1, head["parts"]):
        got = await client.get(f"/v1/ae/social/visual/{slot}/{part}{query}", headers=OWNER)
        parts.append(got.json()["data"])
    return base64.b64decode("".join(parts))


# ── routes ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/v1/ae/social/visuals", {"id": "li-tool-2026w46", "candidates": _set(1)}),
        ("POST", "/v1/ae/social/visual-choice", {"id": "li-tool-2026w46", "choice": "c1"}),
        ("GET", "/v1/ae/social/visual/li-tool-2026w46/0?c=c1", None),
        (
            "POST",
            "/v1/ae/social/visual-motion",
            {"id": "li-tool-2026w46", "c": "c1", "sha": "0" * 16, "gif": "R0lGODlhAQ=="},
        ),
    ],
)
async def test_the_new_routes_are_admin_only(
    client: httpx.AsyncClient, admin: dict[str, str], method: str, path: str, body: Any
) -> None:
    refused = await client.request(method, path, json=body, headers=OTHER_USER)
    assert refused.status_code == 403, refused.text
    allowed = await client.request(method, path, json=body, headers=OWNER)
    assert allowed.status_code in (200, 404, 409, 422), allowed.text


async def test_an_upload_lists_the_set_best_first_and_shares_the_first(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    page = await _seed(client)
    tool = _first(page, "tool", within_days=35)
    got = await client.post(
        "/v1/ae/social/visuals", json={"id": tool, "candidates": _set(5)}, headers=OWNER
    )
    assert got.status_code == 200, got.text
    assert got.json() == {"ok": True, "id": tool, "candidates": 5}
    row = next(
        r
        for r in (await client.get("/v1/ae/social", headers=OWNER)).json()["slots"]
        if r["id"] == tool
    )
    assert [v["id"] for v in row["visuals"]] == ["c1", "c2", "c3", "c4", "c5"]
    assert [v["kind"] for v in row["visuals"]][:3] == ["diagram", "picture", "screenshot"]
    assert row["visual_choice"] == "c1" and row["visual_choice_by"] == "auto"
    # The made picture replaces the tool's site card.
    assert row["visual"] == {"kind": "made", "key": f"c1:{row['visuals'][0]['key']}"}
    assert await _whole(client, tool) == _jpeg(1)
    assert await _whole(client, tool, "?c=c3") == _jpeg(3)
    assert await _whole(client, tool, "?c=c2&preview=true") == _jpeg(2, 2_000)
    assert (await _visual(client, tool, "?c=c9")).status_code == 422  # off the id pattern
    # A second set for the same post is refused; the drafter treats that as done.
    again = await client.post(
        "/v1/ae/social/visuals", json={"id": tool, "candidates": _set(1)}, headers=OWNER
    )
    assert again.status_code == 409, again.text


async def test_reid_picks_another_or_none(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    page = await _seed(client)
    expert = _first(page, "expert", within_days=35)
    assert (
        await client.post(
            "/v1/ae/social/visuals", json={"id": expert, "candidates": _set(4)}, headers=OWNER
        )
    ).status_code == 200
    pick = await client.post(
        "/v1/ae/social/visual-choice", json={"id": expert, "choice": "c3"}, headers=OWNER
    )
    assert pick.status_code == 200, pick.text
    detail = (await client.post("/v1/ae/social/slot", json={"id": expert}, headers=OWNER)).json()
    assert detail["visual_choice"] == "c3" and detail["visual_choice_by"] == "reid"
    assert detail["visual"]["key"].startswith("c3:")
    assert await _whole(client, expert) == _jpeg(3)
    missing = await client.post(
        "/v1/ae/social/visual-choice", json={"id": expert, "choice": "c5"}, headers=OWNER
    )
    assert missing.status_code == 404, missing.text
    none = await client.post(
        "/v1/ae/social/visual-choice", json={"id": expert, "choice": "none"}, headers=OWNER
    )
    assert none.status_code == 200
    detail = (await client.post("/v1/ae/social/slot", json={"id": expert}, headers=OWNER)).json()
    assert "visual" not in detail and detail["visual_note"] == "No picture: you picked none."
    gone = await _visual(client, expert)
    assert gone.status_code == 404 and "picked none" in gone.json()["error"]["message"]
    # The others stay reachable for the picker.
    assert await _whole(client, expert, "?c=c1") == _jpeg(1)


async def test_uploads_are_checked(client: httpx.AsyncClient, admin: dict[str, str]) -> None:
    page = await _seed(client)
    tool = _first(page, "tool", within_days=35)

    async def post(candidates: list[dict[str, Any]], slot: str = tool) -> httpx.Response:
        return await client.post(
            "/v1/ae/social/visuals", json={"id": slot, "candidates": candidates}, headers=OWNER
        )

    png = [{**_set(1)[0], "full": _b64(b"\x89PNG\r\n" + b"0" * 100)}]
    assert (await post(png)).status_code == 400
    big = [{**_set(1)[0], "full": _b64(_jpeg(1, social_made.MAX_FULL_BYTES))}]
    assert (await post(big)).status_code in (400, 422)
    assert (await post([{**_set(1)[0], "full": "not base64!!"}])).status_code == 400
    assert (await post(_set(5) + _set(1))).status_code == 422  # six is too many
    assert (await post([{**_set(1)[0], "kind": "meme"}])).status_code == 422
    assert (await post(_set(1), "li-nothing-here")).status_code == 404
    # Nothing stuck: a good set still goes in after the refusals.
    assert (await post(_set(2))).status_code == 200


def test_only_open_tool_and_expert_linkedin_posts_take_pictures() -> None:
    now = datetime.now(UTC)
    state = social.State()
    state.slots["li-video-ae-aaaaaaaaaaa"] = social.Slot(
        id="li-video-ae-aaaaaaaaaaa", kind="video", platform="linkedin", due=now
    )
    state.slots["li-tool-2026w47"] = social.Slot(
        id="li-tool-2026w47", kind="tool", platform="linkedin", due=now, state="posted"
    )
    with pytest.raises(social.SocialError) as video:
        social.visuals_allowed(state, "li-video-ae-aaaaaaaaaaa")
    assert video.value.status == 422
    with pytest.raises(social.SocialError) as closed:
        social.visuals_allowed(state, "li-tool-2026w47")
    assert closed.value.status == 409


def test_the_set_goes_with_its_slot_when_history_is_pruned() -> None:
    now = datetime.now(UTC)
    state = social.State()
    state.slots["li-expert-2020w01-1"] = social.Slot(
        id="li-expert-2020w01-1", kind="expert", platform="linkedin", due=now
    )
    social.apply_visuals(state, "li-expert-2020w01-1", [("diagram", "D", "0" * 16, None)], now)
    state.slots["li-expert-2020w01-1"].due = now - timedelta(days=social.HISTORY_DAYS + 1)
    pruned = social.plan(state, now)
    assert pruned.visuals == {}
    assert social.kept_shas(pruned) == {}


# ── the drafting list ───────────────────────────────────────────────────────


async def test_the_week_lists_posts_that_need_pictures_with_their_text(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    page = await _seed(client)
    soon = [
        row
        for row in page["slots"]
        if row["kind"] in ("tool", "expert")
        and row["state"] == "planned"
        and datetime.fromisoformat(row["due"]) <= datetime.now(UTC) + timedelta(days=7)
    ]
    assert soon, "the seeded plan has a tool or expert post this week"
    target = soon[0]["id"]
    await client.post(
        "/v1/ae/social/draft", json={"id": target, "text": "The post text"}, headers=OWNER
    )
    week = (await client.get("/v1/ae/social/week", headers=OWNER)).json()
    wanted = {row["id"]: row for row in week["needs_visuals"]}
    assert set(wanted) == {row["id"] for row in soon}
    assert wanted[target]["text"] == "The post text"
    assert all("redraft" not in row for row in wanted.values())
    await client.post(
        "/v1/ae/social/visuals", json={"id": target, "candidates": _set(1)}, headers=OWNER
    )
    week = (await client.get("/v1/ae/social/week", headers=OWNER)).json()
    assert target not in {row["id"] for row in week["needs_visuals"]}
    assert len(json.dumps(week)) < social.RESPONSE_CAP
    assert week["needs_visuals_truncated"] is False


# ── the store on disk ───────────────────────────────────────────────────────


def test_the_disk_store_round_trips_and_sweeps_after_the_grace(tmp_path: Path) -> None:
    store = social_made.MadeStore(tmp_path)
    a = store.put("li-tool-2026w47", _jpeg(1), _jpeg(1, 100))
    b = store.put("li-tool-2026w47", _jpeg(2), _jpeg(2, 100))
    c = store.put("li-expert-2026w47-1", _jpeg(3), _jpeg(3, 100))
    assert store.read("li-tool-2026w47", a).size == len(_jpeg(1))
    assert base64.b64decode(store.read("li-tool-2026w47", b, preview=True).b64) == _jpeg(2, 100)
    # Inside the grace nothing goes, even unreferenced files.
    store.keep_only({"li-tool-2026w47"}, {"li-tool-2026w47": {a}})
    assert store.read("li-expert-2026w47-1", c).size > 0
    later = datetime.now(UTC).timestamp() + social_made.SWEEP_GRACE_S + 5
    store.keep_only({"li-tool-2026w47"}, {"li-tool-2026w47": {a}}, now=later)
    assert store.read("li-tool-2026w47", a).size > 0
    for slot, sha in (("li-tool-2026w47", b), ("li-expert-2026w47-1", c)):
        with pytest.raises(social_made.MadeError) as gone:
            store.read(slot, sha)
        assert gone.value.status == 404
    assert not (tmp_path / "li-expert-2026w47-1").exists()
    with pytest.raises(social_made.MadeError):
        store.read("../etc", a)
    with pytest.raises(social_made.MadeError):
        store.read("li-tool-2026w47", "../../x")


def test_the_sweep_touches_only_its_own_files(tmp_path: Path) -> None:
    store = social_made.MadeStore(tmp_path)
    store.put("li-tool-2026w47", _jpeg(1), _jpeg(1, 100))
    foreign = tmp_path / "postgres"
    foreign.mkdir()
    (foreign / "data.db").write_bytes(b"keep me")
    (foreign / "0123456789abcdef.jpg.bak").write_bytes(b"keep me too")
    (tmp_path / "li-tool-2026w47" / "notes.txt").write_text("not a picture")
    later = datetime.now(UTC).timestamp() + social_made.SWEEP_GRACE_S + 5
    store.keep_only(set(), {}, now=later)
    assert (foreign / "data.db").read_bytes() == b"keep me"
    assert (foreign / "0123456789abcdef.jpg.bak").exists()
    assert (tmp_path / "li-tool-2026w47" / "notes.txt").exists()
    assert not list((tmp_path / "li-tool-2026w47").glob("*.jpg"))


def test_the_memory_store_keeps_a_fresh_upload_through_another_sweep() -> None:
    store = social_made.MadeStore(None)
    sha = store.put("li-tool-2026w47", _jpeg(1), _jpeg(1, 100))
    store.keep_only(set(), {})  # another upload's sweep, before this set is recorded
    assert store.read("li-tool-2026w47", sha).size == len(_jpeg(1))
    later = datetime.now(UTC).timestamp() + social_made.SWEEP_GRACE_S + 5
    store.keep_only(set(), {}, now=later)
    with pytest.raises(social_made.MadeError):
        store.read("li-tool-2026w47", sha)


def test_a_read_is_encoded_once_and_a_new_picture_is_never_served_from_the_cache(
    tmp_path: Path,
) -> None:
    store = social_made.MadeStore(tmp_path)
    sha = store.put("li-tool-2026w47", _jpeg(1), _jpeg(1, 100))
    first = store.read("li-tool-2026w47", sha)
    (tmp_path / "li-tool-2026w47" / f"{sha}.jpg").unlink()
    assert store.read("li-tool-2026w47", sha) is first  # served from the cache
    other = store.put("li-tool-2026w47", _jpeg(2), _jpeg(2, 100))
    assert base64.b64decode(store.read("li-tool-2026w47", other).b64) == _jpeg(2)


def test_the_root_follows_the_env_then_the_state_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(social_made.VISUALS_DIR_ENV, raising=False)
    assert social_made.default_root(None) is None
    assert social_made.default_root(tmp_path / "ae-social.json") == tmp_path / "social-visuals"
    monkeypatch.setenv(social_made.VISUALS_DIR_ENV, str(tmp_path / "elsewhere"))
    assert social_made.default_root(tmp_path / "ae-social.json") == tmp_path / "elsewhere"


LINK = "https://analyticendeavors.com/diagram-tool?d=0123456789abcdef"


async def test_a_diagram_link_is_stored_listed_and_follows_the_choice(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    page = await _seed(client)
    tool = _first(page, "tool", within_days=35)
    first, second = _set(2)
    got = await client.post(
        "/v1/ae/social/visuals",
        json={"id": tool, "candidates": [{**first, "diagram_url": LINK}, second]},
        headers=OWNER,
    )
    assert got.status_code == 200, got.text

    async def detail() -> dict[str, Any]:
        return (await client.post("/v1/ae/social/slot", json={"id": tool}, headers=OWNER)).json()

    row = await detail()
    assert [v.get("diagram_url") for v in row["visuals"]] == [LINK, None]
    assert row["diagram_steps"] == {"url": LINK}
    assert "collab_steps" not in row
    for choice in ("c2", "none"):
        await client.post(
            "/v1/ae/social/visual-choice", json={"id": tool, "choice": choice}, headers=OWNER
        )
        assert "diagram_steps" not in await detail()


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/diagram-tool?d=0123456789abcdef",
        "https://analyticendeavors.com.example.com/diagram-tool?d=0123456789abcdef",
        "http://analyticendeavors.com/diagram-tool?d=0123456789abcdef",
        "https://analyticendeavors.com/diagram-tool/more?d=0123456789abcdef",
        f"{LINK}&x=1",
        f"{LINK}\n",
        "https://analyticendeavors.com/diagram-tool?d=0123456z",
        "https://analyticendeavors.com/diagram-tool?d=0123456",
        "https://analyticendeavors.com/diagram-tool?d=" + "a" * 65,
        "javascript:alert(1)",
        "",
    ],
)
async def test_a_bad_diagram_link_is_refused(
    client: httpx.AsyncClient, admin: dict[str, str], url: str
) -> None:
    page = await _seed(client)
    tool = _first(page, "tool", within_days=35)
    got = await client.post(
        "/v1/ae/social/visuals",
        json={"id": tool, "candidates": [{**_set(1)[0], "diagram_url": url}]},
        headers=OWNER,
    )
    assert got.status_code == 422, got.text
    with pytest.raises(ValueError, match="diagram_url"):
        social.MadeVisual(id="c1", kind="diagram", label="D", sha="0" * 16, diagram_url=url)


def test_a_candidate_saved_before_the_link_field_still_loads() -> None:
    old = {"id": "c1", "kind": "diagram", "label": "D", "sha": "0" * 16}
    assert social.MadeVisual.model_validate(old).diagram_url is None


# ── the relay ───────────────────────────────────────────────────────────────


async def test_the_relay_posts_a_visuals_file_and_a_409_is_not_a_failure(tmp_path: Path) -> None:
    (tmp_path / "c1.jpg").write_bytes(_jpeg(1))
    (tmp_path / "c1.prev.jpg").write_bytes(_jpeg(1, 100))
    spec = tmp_path / "visuals.json"
    spec.write_text(
        json.dumps(
            {
                "id": "li-tool-2026w47",
                "candidates": [
                    {
                        "kind": "diagram",
                        "label": "Steps",
                        "full": "c1.jpg",
                        "preview": "c1.prev.jpg",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    seen: list[dict[str, Any]] = []
    status = {"code": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        if status["code"] == 409:
            return httpx.Response(409, json={"error": {"message": "already has its pictures"}})
        return httpx.Response(200, json={"ok": True, "candidates": 1})

    settings = omni.Settings(server_url="https://omni.test", token="secret-token-2")
    out = io.StringIO()
    code = await social_relay.run_put_visuals(
        spec, settings, transport=httpx.MockTransport(handler), out=out
    )
    assert code == 0
    body = seen[0]
    assert body["id"] == "li-tool-2026w47"
    assert base64.b64decode(body["candidates"][0]["full"]) == _jpeg(1)
    assert "secret-token-2" not in out.getvalue()
    status["code"] = 409
    assert (
        await social_relay.run_put_visuals(
            spec, settings, transport=httpx.MockTransport(handler), out=io.StringIO()
        )
        == 0
    )
    os.remove(tmp_path / "c1.prev.jpg")
    bad = io.StringIO()
    assert (
        await social_relay.run_put_visuals(
            spec, settings, transport=httpx.MockTransport(handler), out=bad
        )
        == 1
    )
    assert "preview" in bad.getvalue()


def _spec(folder: Path, **extra: str) -> Path:
    (folder / "c1.jpg").write_bytes(_jpeg(1))
    candidate = {"kind": "diagram", "label": "Steps", "full": "c1.jpg", "preview": "c1.jpg"}
    spec = folder / "visuals.json"
    spec.write_text(
        json.dumps({"id": "li-tool-2026w47", "candidates": [candidate | extra]}), encoding="utf-8"
    )
    return spec


def test_the_relay_passes_a_diagram_link_and_refuses_an_unknown_key(tmp_path: Path) -> None:
    sent = social_relay.visuals_body(_spec(tmp_path, diagram_url=LINK))["candidates"][0]
    assert sent["diagram_url"] == LINK
    assert "diagram_url" not in social_relay.visuals_body(_spec(tmp_path))["candidates"][0]
    with pytest.raises(social_relay.RelayError, match=r"unknown key.*'spin'"):
        social_relay.visuals_body(_spec(tmp_path, spin="fast"))
    assert social_relay.main(["put-visuals", str(_spec(tmp_path, spin="fast"))]) == 1


def test_the_relay_says_what_it_can_send(capsys: pytest.CaptureFixture[str]) -> None:
    assert social_relay.main(["capabilities"]) == 0
    assert json.loads(capsys.readouterr().out) == {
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


# ── motion: an animated GIF beside a still (2026-12-01) ─────────────────────


def _gif(
    n: int = 1,
    size: int = 60_000,
    *,
    width: int = 1200,
    height: int = 627,
    magic: bytes = b"GIF89a",
    trailer: bytes = b";",
) -> bytes:
    head = magic + width.to_bytes(2, "little") + height.to_bytes(2, "little")
    return head + bytes([n]) * (size - len(head) - len(trailer)) + trailer


@pytest.mark.parametrize(
    ("data", "words"),
    [
        (_gif(magic=b"GIF88a"), "not a GIF"),
        (_jpeg(1), "not a GIF"),
        (b"GIF89a;", "not a GIF"),
        (_gif(trailer=b"\x00"), "trailer"),
        (_gif(size=social_made.MAX_GIF_BYTES + 1), "the limit is"),
        (_gif(width=1201), "each side"),
        (_gif(height=1201), "each side"),
        (_gif(width=0), "each side"),
    ],
    ids=["version", "jpeg", "short", "trailer", "big", "wide", "tall", "empty"],
)
def test_a_bad_gif_is_refused(data: bytes, words: str) -> None:
    with pytest.raises(social_made.MadeError, match=words) as refused:
        social_made.decode_gif(_b64(data))
    assert refused.value.status == 400


def test_a_good_gif_of_either_version_and_the_largest_size_decodes() -> None:
    for data in (_gif(magic=b"GIF87a"), _gif(size=social_made.MAX_GIF_BYTES, height=1200)):
        assert social_made.decode_gif(_b64(data)) == data
    with pytest.raises(social_made.MadeError, match="base64"):
        social_made.decode_gif("not base64!")


def test_a_gif_is_stored_beside_its_still_and_swept_with_it(tmp_path: Path) -> None:
    store = social_made.MadeStore(tmp_path)
    sha = store.put("li-tool-2026w47", _jpeg(1), _jpeg(1, 100))
    store.put_gif("li-tool-2026w47", sha, _gif())
    assert (tmp_path / "li-tool-2026w47" / f"{sha}.gif").read_bytes() == _gif()
    got = store.read("li-tool-2026w47", sha, motion=True)
    assert got.type == "image/gif" and base64.b64decode(got.b64) == _gif()
    assert store.read("li-tool-2026w47", sha).type == "image/jpeg"
    with pytest.raises(social_made.MadeError):
        store.put_gif("li-tool-2026w47", "../../x", _gif())
    later = datetime.now(UTC).timestamp() + social_made.SWEEP_GRACE_S + 5
    store.keep_only({"li-tool-2026w47"}, {"li-tool-2026w47": {sha}}, now=later)
    assert store.read("li-tool-2026w47", sha, motion=True).size == len(_gif())
    store.keep_only(set(), {}, now=later)
    assert not (tmp_path / "li-tool-2026w47").exists()


def test_the_read_cache_is_bounded_by_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(social_made, "READ_CACHE_BYTES", 150_000)
    store = social_made.MadeStore(None)
    shas = [store.put("li-tool-2026w47", _jpeg(n), _jpeg(n, 100)) for n in range(1, 5)]
    first = store.read("li-tool-2026w47", shas[0])
    assert store.read("li-tool-2026w47", shas[0]) is first
    for sha in shas[1:]:
        store.read("li-tool-2026w47", sha)
    assert sum(len(p.b64) for p in store._cache.values()) == store._cached_bytes <= 150_000
    assert store.read("li-tool-2026w47", shas[0]) is not first


async def _with_set(client: httpx.AsyncClient, n: int = 4) -> tuple[str, list[str]]:
    tool = _first(await _seed(client), "tool", within_days=35)
    got = await client.post(
        "/v1/ae/social/visuals", json={"id": tool, "candidates": _set(n)}, headers=OWNER
    )
    assert got.status_code == 200, got.text
    return tool, [social_made.sha_of(_jpeg(i + 1)) for i in range(n)]


async def _motion(
    client: httpx.AsyncClient, slot: str, c: str, sha: str, gif: bytes | None = None
) -> httpx.Response:
    body = {"id": slot, "c": c, "sha": sha, "gif": _b64(gif or _gif())}
    return await client.post("/v1/ae/social/visual-motion", json=body, headers=OWNER)


async def test_a_gif_is_stored_listed_and_served(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    slot, shas = await _with_set(client)
    got = await _motion(client, slot, "c2", shas[1])
    assert got.status_code == 200, got.text
    assert got.json() == {"ok": True, "id": slot, "c": "c2"}
    rows = (await client.get("/v1/ae/social", headers=OWNER)).json()["slots"]
    listed = next(r for r in rows if r["id"] == slot)["visuals"]
    assert [v.get("motion", False) for v in listed] == [False, True, False, False]
    query = f"?c=c2&motion=1&sha={shas[1]}"
    head = (await _visual(client, slot, query)).json()
    assert head["type"] == "image/gif" and head["parts"] > 1
    assert await _whole(client, slot, query) == _gif()
    assert await _whole(client, slot, "?c=c2") == _jpeg(2)
    for bad, status in (
        ("?motion=1", 400),
        ("?c=c2&motion=1", 400),
        (f"{query}&preview=true", 400),
        (f"?c=c2&motion=1&sha={shas[0]}", 404),
        (f"?c=c1&motion=1&sha={shas[0]}", 404),
    ):
        assert (await _visual(client, slot, bad)).status_code == status, bad


async def test_the_motion_route_refuses(client: httpx.AsyncClient, admin: dict[str, str]) -> None:
    page = await _seed(client)
    bare = _first(page, "tool", within_days=35)
    none = await _motion(client, bare, "c1", "0" * 16)
    assert none.status_code == 404 and "no made pictures" in none.text
    slot, shas = await _with_set(client)
    assert (await _motion(client, slot, "c5", shas[0])).status_code == 404  # unknown candidate
    wrong = await _motion(client, slot, "c1", shas[1])
    assert wrong.status_code == 409 and "another still" in wrong.text
    bad = await _motion(client, slot, "c1", shas[0], _gif(trailer=b"\x00"))
    assert bad.status_code == 400 and "trailer" in bad.text
    assert (await _motion(client, slot, "c1", shas[0])).status_code == 200
    again = await _motion(client, slot, "c1", shas[0], _gif(2))
    assert again.status_code == 409 and "already has its motion" in again.text
    # A refused upload never replaces the stored file.
    assert await _whole(client, slot, f"?c=c1&motion=1&sha={shas[0]}") == _gif()
    assert (await _motion(client, slot, "c2", shas[1])).status_code == 200
    third = await _motion(client, slot, "c3", shas[2])
    assert third.status_code == 409 and "2 GIFs" in third.text


@pytest.mark.parametrize(
    ("set_status", "motion_status", "code"),
    [
        (200, 200, 0),
        (200, 400, 1),
        (200, 404, 1),
        (200, 409, 1),
        (409, 200, 0),
        (409, 404, 0),
        (409, 409, 0),
        (409, 400, 1),
        (409, 500, 1),
        (409, 0, 1),  # a dropped connection
        (500, 200, 1),
    ],
)
async def test_the_relay_sends_each_gif_after_its_set(
    tmp_path: Path, set_status: int, motion_status: int, code: int
) -> None:
    (tmp_path / "c1.gif").write_bytes(_gif())
    spec = _spec(tmp_path, motion="c1.gif")
    seen: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)))
        status = motion_status if request.url.path.endswith("motion") else set_status
        if not status:
            raise httpx.ConnectError("dropped", request=request)
        return httpx.Response(status, json={"ok": status == 200})

    settings = omni.Settings(server_url="https://omni.test", token="secret-token-2")
    out = io.StringIO()
    got = await social_relay.run_put_visuals(
        spec, settings, transport=httpx.MockTransport(handler), out=out
    )
    assert got == code, out.getvalue()
    if set_status == 500:
        assert [path for path, _ in seen] == ["/v1/ae/social/visuals"]
        return
    assert [path for path, _ in seen] == [
        "/v1/ae/social/visuals",
        "/v1/ae/social/visual-motion",
    ]
    assert "motion" not in seen[0][1]["candidates"][0]
    sent = seen[1][1]
    assert (sent["c"], sent["sha"]) == ("c1", social_made.sha_of(_jpeg(1)))
    assert base64.b64decode(sent["gif"]) == _gif()
    already = set_status == 409 and motion_status in (404, 409)
    assert ("already there or a different set" in out.getvalue()) is already
    assert ("took no motion" in out.getvalue()) is (motion_status != 200 and not already)


async def test_the_relay_leaves_out_a_bad_gif_and_sends_the_rest(tmp_path: Path) -> None:
    (tmp_path / "c.jpg").write_bytes(_jpeg(1))
    (tmp_path / "bad.gif").write_bytes(_gif(width=1201))
    (tmp_path / "good.gif").write_bytes(_gif())
    still = {"kind": "diagram", "label": "Steps", "full": "c.jpg", "preview": "c.jpg"}
    spec = tmp_path / "visuals.json"
    candidates = [still | {"motion": "bad.gif"}, still | {"motion": "good.gif"}]
    spec.write_text(json.dumps({"id": "li-tool-2026w47", "candidates": candidates}))
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    settings = omni.Settings(server_url="https://omni.test", token="secret-token-2")
    out = io.StringIO()
    code = await social_relay.run_put_visuals(
        spec, settings, transport=httpx.MockTransport(handler), out=out
    )
    assert code == 1 and "c1 motion left out" in out.getvalue()
    assert len(seen) == 2 and seen[1]["c"] == "c2"


async def test_a_rerun_delivers_a_gif_that_failed(
    client: httpx.AsyncClient, admin: dict[str, str], tmp_path: Path
) -> None:
    tool = _first(await _seed(client), "tool", within_days=35)
    (tmp_path / "c1.gif").write_bytes(_gif())
    spec = _spec(tmp_path, motion="c1.gif")
    data = json.loads(spec.read_text())
    spec.write_text(json.dumps(data | {"id": tool}))
    drop = {"motion": True}

    async def through(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("motion") and drop["motion"]:
            raise httpx.ConnectError("dropped", request=request)
        got = await client.request(
            request.method,
            request.url.path,
            content=request.content,
            headers=OWNER | {"Content-Type": "application/json"},
        )
        return httpx.Response(got.status_code, content=got.content)

    settings = omni.Settings(server_url="https://omni.test", token="secret-token-2")

    async def run() -> tuple[int, str]:
        out = io.StringIO()
        code = await social_relay.run_put_visuals(
            spec, settings, transport=httpx.MockTransport(through), out=out
        )
        return code, out.getvalue()

    assert (await run())[0] == 1
    drop["motion"] = False
    code, said = await run()
    assert code == 0 and "took its motion" in said, said
    sha = social_made.sha_of(_jpeg(1))
    assert await _whole(client, tool, f"?c=c1&motion=1&sha={sha}") == _gif()
    code, said = await run()  # and once more: already there is not a failure
    assert code == 0 and "already there or a different set" in said, said


async def test_a_second_candidate_with_the_same_still_is_told_why(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    tool = _first(await _seed(client), "tool", within_days=35)
    twins = [_set(1)[0], _set(1)[0]]
    got = await client.post(
        "/v1/ae/social/visuals", json={"id": tool, "candidates": twins}, headers=OWNER
    )
    assert got.status_code == 200, got.text
    sha = social_made.sha_of(_jpeg(1))
    assert (await _motion(client, tool, "c1", sha)).status_code == 200
    second = await _motion(client, tool, "c2", sha)
    assert second.status_code == 409
    assert "another candidate with the same picture already has this GIF" in second.text


@pytest.mark.parametrize("rel", ["../outside.gif", "link.gif", "absolute", "missing.gif", ""])
async def test_the_relay_refuses_a_motion_path_outside_the_folder(
    tmp_path: Path, rel: str
) -> None:
    folder = tmp_path / "run"
    folder.mkdir()
    outside = tmp_path / "outside.gif"
    outside.write_bytes(_gif())
    (folder / "link.gif").symlink_to(outside)
    spec = _spec(folder, motion=str(outside) if rel == "absolute" else rel)
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"ok": True})

    settings = omni.Settings(server_url="https://omni.test", token="secret-token-2")
    out = io.StringIO()
    code = await social_relay.run_put_visuals(
        spec, settings, transport=httpx.MockTransport(handler), out=out
    )
    assert code == 1 and "motion" in out.getvalue()
    assert seen == []  # nothing is posted, so the run can be redone


async def test_the_largest_gif_goes_through_the_route(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    slot, shas = await _with_set(client, 1)
    big = _gif(size=social_made.MAX_GIF_BYTES)
    got = await _motion(client, slot, "c1", shas[0], big)
    assert got.status_code == 200, got.text
