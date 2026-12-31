"""Box health: the colour rules, the store, the view's size and the /v1/ae routes (2026-10-28)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from ae_omni_policies import box_health, box_health_cleanup
from ae_omni_policies.box_health import (
    BoxHealthPost,
    BoxHealthStore,
    ClaudeRoot,
    Cpu,
    Docker,
    Guard,
    LitterGroup,
    Memory,
    Mount,
    Sensor,
    SlowScan,
    UserHealth,
    Worktrees,
)

NOW = datetime(2026, 10, 28, 17, 30, tzinfo=UTC)
GIB = 1024**3
OWNER = {"X-Forwarded-Email": "owner@example.com"}
MEMBER = {"X-Forwarded-Email": "member@example.com"}


def sensors(cpu: float = 70, nvme: float = 45) -> list[Sensor]:
    return [
        Sensor(chip="k10temp", label="Tctl", c=cpu),
        Sensor(chip="nvme", label="Composite", c=nvme),
        Sensor(chip="acpitz_0", label="temp1", c=60),
        Sensor(chip="amdgpu", label="edge", c=55),
    ]


def mount(path: str = "/", used_pct: float = 20, inode_pct: float | None = 3) -> Mount:
    size = 1000 * GIB
    used = int(size * used_pct / 100)
    return Mount(
        path=path,
        fstype="ext4",
        size_b=size,
        used_b=used,
        avail_b=size - used,
        inodes=1_000_000 if inode_pct is not None else None,
        inodes_used=int(1_000_000 * inode_pct / 100) if inode_pct is not None else None,
    )


def slow(users: list[UserHealth] | None = None, docker: Docker | None = None) -> SlowScan:
    return SlowScan(
        read_at=NOW,
        stale_days=2,
        slow_minutes=60,
        users=users or [],
        docker=docker or Docker(),
        journal_b=500_000_000,
    )


def make_post(
    *,
    at: datetime = NOW,
    cpu_c: float = 70,
    nvme_c: float = 45,
    load15: float = 5.0,
    load1: float | None = None,
    used_pct: float = 40,
    mounts: list[Mount] | None = None,
    users: list[UserHealth] | None = None,
    docker: Docker | None = None,
    failed: list[str] | None = None,
    units: list[str] | None = None,
    guard: Guard | None = None,
    other_units: int = 0,
) -> BoxHealthPost:
    total = 128 * GIB
    return BoxHealthPost(
        host="box-host",
        read_at=at,
        uptime_s=5000,
        failed=failed or [],
        sensors=sensors(cpu_c, nvme_c),
        gpu_power_w=100,
        cpu=Cpu(threads=32, load1=load15 if load1 is None else load1, load5=load15, load15=load15),
        memory=Memory(total_b=total, available_b=int(total * (1 - used_pct / 100))),
        mounts=mounts if mounts is not None else [mount()],
        failed_units=units or [],
        failed_units_other=other_units,
        guard=guard or Guard(running=True, locked=3, failed=0, age_s=20),
        slow=slow(users, docker),
    )


def stored(
    post: BoxHealthPost,
    history_c: list[float | None] | None = None,
    received_at: datetime | None = None,
    loads: list[float | None] | None = None,
) -> box_health.Stored:
    """A stored reading whose history is *history_c*, five minutes apart, ending at the post."""
    samples = []
    default_load = post.cpu.load1 if post.cpu else None
    for step, temp in enumerate(reversed(history_c or [])):
        load = default_load if loads is None else list(reversed(loads))[step]
        samples.append(
            box_health.Sample(
                t=(post.read_at - timedelta(minutes=5 * step)).timestamp(),
                cpu_c=temp,
                load1=load,
            )
        )
    samples.reverse()
    return box_health.Stored(
        reading=post, received_at=received_at or post.read_at, history=samples
    )


def tone_of(view: box_health.BoxHealthView, area: str) -> str:
    return next(a.tone for a in view.areas if a.id == area)


def view_of(
    post: BoxHealthPost,
    history: list[float | None] | None = None,
    now: datetime = NOW,
    loads: list[float | None] | None = None,
):
    return box_health.view(stored(post, history, loads=loads), now, box_health.config({}))


# ── the colour rules ────────────────────────────────────────────────────────


def test_a_clean_box_is_green_with_five_areas() -> None:
    view = view_of(make_post())
    assert (view.state, view.tone, view.needs) == ("ok", "green", [])
    assert [a.id for a in view.areas] == ["heat", "cpu", "memory", "storage", "bloat"]
    assert all(len(a.value) <= 24 for a in view.areas)


def test_no_reading_is_grey_with_the_setup_command() -> None:
    view = box_health.view(None, NOW, box_health.config({}))
    assert (view.state, view.tone) == ("missing", "grey")
    assert "ae-omnigent-box-health.timer" in (view.setup or "")


def test_a_reading_older_than_fifteen_minutes_is_amber() -> None:
    fresh = view_of(make_post(at=NOW - timedelta(minutes=15)))
    old = view_of(make_post(at=NOW - timedelta(minutes=16)))
    assert fresh.state == "ok"
    assert (old.state, old.tone) == ("stale", "amber")
    assert old.needs[0].key == "stale"


def test_one_hot_cpu_reading_stays_green() -> None:
    view = view_of(make_post(cpu_c=91, load15=98), [70, 72, 91])
    assert tone_of(view, "heat") == "green"
    assert "hot under load, normal for this chip" in next(
        a.title for a in view.areas if a.id == "heat"
    )


def test_a_hot_reading_at_light_load_not_yet_sustained_says_so() -> None:
    view = view_of(make_post(cpu_c=95, load15=1), [95, 95])
    assert tone_of(view, "heat") == "green"
    title = next(a.title for a in view.areas if a.id == "heat")
    assert "hot at light load, not yet sustained" in title
    assert "normal for this chip" not in title


def test_a_hot_reading_with_no_load_read_does_not_claim_heavy_load() -> None:
    post = make_post(cpu_c=95).model_copy(update={"cpu": None})
    title = next(a.title for a in view_of(post, [95]).areas if a.id == "heat")
    assert "hot, load not read" in title


def test_a_failed_cpu_read_does_not_block_the_light_load_alert() -> None:
    # One sample with no CPU reading and no load; three valid hot readings at light load remain.
    view = view_of(make_post(cpu_c=92, load15=5), [92, None, 92, 92], loads=[5, None, 5, 5])
    assert tone_of(view, "heat") == "amber"


def _needs(view: box_health.BoxHealthView, key: str):
    return [n for n in view.needs if n.key == key]


def test_cpu_is_amber_only_when_hot_at_light_load_for_the_whole_window() -> None:
    amber = view_of(make_post(cpu_c=92, load15=5), [92, 92, 92, 92])
    assert tone_of(amber, "heat") == "amber"
    need = _needs(amber, "heat:cpu")[0]
    assert need.text == "CPU 92C at light load"
    assert need.detail == (
        "Every reading in the last 15 minutes was 90C or more while load stayed under half "
        "the 32 threads; check the fan and vents."
    )
    assert tone_of(view_of(make_post(cpu_c=90), [90, 89.9, 90, 90]), "heat") == "green"
    # Fewer than three readings never alerts.
    assert _needs(view_of(make_post(cpu_c=92), [92, 92]), "heat:cpu") == []
    # One sample at or over half the threads (16) breaks the light-load signature.
    busy = stored(make_post(cpu_c=92), [92, 92, 92, 92], loads=[1, 16, 1, 1])
    assert _needs(box_health.view(busy, NOW, box_health.config({})), "heat:cpu") == []


def test_hot_under_heavy_load_is_green_with_a_note_and_no_alert() -> None:
    view = view_of(make_post(cpu_c=99, load1=98, load15=98), [98, 99, 99, 100])
    assert tone_of(view, "heat") == "green"
    assert _needs(view, "heat:cpu") == []
    heat = next(a for a in view.areas if a.id == "heat")
    assert heat.title.endswith("; hot under load, normal for this chip")


def test_a_none_load_sample_does_not_count_as_light() -> None:
    post = make_post(cpu_c=92)
    st = stored(post, [92, 92, 92, 92], loads=[1, None, 1, 1])
    view = box_health.view(st, NOW, box_health.config({}))
    assert _needs(view, "heat:cpu") == []
    assert tone_of(view, "heat") == "green"


def test_cpu_is_red_when_every_reading_is_past_100c_at_any_load() -> None:
    for load in (2.0, 98.0):
        view = view_of(make_post(cpu_c=101, load1=load, load15=load), [101, 102, 101, 101])
        assert tone_of(view, "heat") == "red"
        need = _needs(view, "heat:cpu")[0]
        assert need.tone == "red"
        assert "normally holds itself at 100C" in need.detail
    # Exactly 100C is the chip's own limit, not a fault.
    assert _needs(view_of(make_post(cpu_c=100, load1=98, load15=98), [100] * 4), "heat:cpu") == []
    assert _needs(view_of(make_post(cpu_c=101), [101, 101]), "heat:cpu") == []


def test_ssd_edges() -> None:
    assert tone_of(view_of(make_post(nvme_c=57)), "heat") == "green"
    assert tone_of(view_of(make_post(nvme_c=74)), "heat") == "green"
    assert _needs(view_of(make_post(nvme_c=74)), "heat:nvme") == []
    assert tone_of(view_of(make_post(nvme_c=75)), "heat") == "amber"
    assert tone_of(view_of(make_post(nvme_c=82.9)), "heat") == "amber"
    red = view_of(make_post(nvme_c=83))
    assert tone_of(red, "heat") == "red"
    assert "near 83C" in _needs(red, "heat:nvme")[0].detail


@pytest.mark.parametrize(
    ("load15", "tone"), [(31.9, "green"), (32, "amber"), (63.9, "amber"), (64, "red")]
)
def test_load_edges(load15: float, tone: str) -> None:
    assert tone_of(view_of(make_post(load15=load15)), "cpu") == tone


def test_load_stays_off_red_once_the_one_minute_load_has_fallen() -> None:
    """2026-11-23: a 15-minute load of 85 kept the card red after real load fell to 25."""
    assert tone_of(view_of(make_post(load1=25, load15=85)), "cpu") == "green"
    assert tone_of(view_of(make_post(load1=40, load15=85)), "cpu") == "amber"
    assert tone_of(view_of(make_post(load1=70, load15=85)), "cpu") == "red"
    # A burst of load1 alone, over a calm 15 minutes, is not an alert either.
    assert tone_of(view_of(make_post(load1=70, load15=25)), "cpu") == "green"
    view = view_of(make_post(load1=100, load15=40))
    assert _needs(view, "cpu:load") == []
    heavy = view_of(make_post(load1=98, load15=98))
    assert tone_of(heavy, "cpu") == "red"
    assert _needs(heavy, "cpu:load") == []
    cpu_area = next(a for a in view.areas if a.id == "cpu")
    assert cpu_area.title == "Load 100.0, 40.0, 40.0 on 32 threads"


@pytest.mark.parametrize(
    ("used", "tone"), [(89.9, "green"), (90, "amber"), (96.9, "amber"), (97, "red")]
)
def test_memory_edges(used: float, tone: str) -> None:
    assert tone_of(view_of(make_post(used_pct=used)), "memory") == tone


def test_a_mount_takes_the_worse_of_space_and_inodes() -> None:
    view = view_of(make_post(mounts=[mount("/tmp", 25, 96)]))
    assert tone_of(view, "storage") == "red"
    need = view.needs[0]
    assert (need.tone, need.key) == ("red", "mount:/tmp:inodes")
    assert "960,000 of 1,000,000 inodes" in need.detail
    assert tone_of(view_of(make_post(mounts=[mount("/", 85, 3)])), "storage") == "amber"
    assert tone_of(view_of(make_post(mounts=[mount("/", 84.9, 3)])), "storage") == "green"


def test_a_filesystem_without_inodes_has_no_inode_percentage() -> None:
    view = view_of(make_post(mounts=[mount("/boot/efi", 6, None)]))
    row = view.details["mounts"][0]
    assert row["inodes_pct"] is None
    assert tone_of(view, "storage") == "green"


def user(label: str = "Owner", stale: int = 0, where: str = "tmp", **kw: Any) -> UserHealth:
    return UserHealth(
        label=label,
        uid=1000,
        claude=[
            ClaudeRoot(
                where=where,
                sessions=10,
                stale_sessions=stale,
                files=1000,
                bytes=10**9,
                oldest_days=4,
            )
        ],
        **kw,
    )


def test_stale_claude_sessions_name_their_owner() -> None:
    view = view_of(make_post(users=[user("Owner", 268), user("Member", 0)]))
    assert tone_of(view, "bloat") == "amber"
    need = view.needs[0]
    assert need.owner == "Owner" and need.text.startswith("Owner: 268 Claude temp folders")


def test_litter_needs_five_thousand_stale_entries_for_one_user() -> None:
    def litter(n: int) -> UserHealth:
        return user(litter=[LitterGroup(group="sec-appr-*", entries=n, stale=n)])

    assert tone_of(view_of(make_post(users=[litter(4999)])), "bloat") == "green"
    assert tone_of(view_of(make_post(users=[litter(5000)])), "bloat") == "amber"


def _litter_offer() -> box_health.OfferItem:
    return box_health.OfferItem(
        action="tmp_litter", owner="Owner", where="box", count=1, files=1, bytes=1
    )


def test_litter_amber_counts_only_unswept_bytes_at_the_mb_line() -> None:
    mb = 1024**2

    def other(nbytes: int, group: str = "other", entries: int = 3) -> UserHealth:
        return user(litter=[LitterGroup(group=group, entries=entries, stale=0, bytes=nbytes)])

    assert tone_of(view_of(make_post(users=[other(500 * mb - 1)])), "bloat") == "green"
    over = view_of(make_post(users=[other(500 * mb)]))
    assert tone_of(over, "bloat") == "amber"
    assert "the sweep leaves alone" in over.needs[0].text
    # The size line has its own key shape so no Clean up button maps to it.
    assert over.needs[0].key.startswith("litter-size:")
    assert box_health_cleanup._need_action(over.needs[0].key, [_litter_offer()]) is None
    both = user(
        litter=[
            LitterGroup(group="sec-appr-*", entries=9000, stale=9000),
            LitterGroup(group="other", entries=3, stale=0, bytes=900 * mb),
        ]
    )
    keys = [n.key for n in view_of(make_post(users=[both])).needs]
    assert len([k for k in keys if k.startswith("litter")]) == 1
    assert keys[0].startswith("litter:")
    assert box_health_cleanup._need_action(keys[0], [_litter_offer()]) == "tmp_litter"
    # Bytes in a group the sweep does remove never trip the size rule.
    assert tone_of(view_of(make_post(users=[other(900 * mb, "media-*")])), "bloat") == "green"


def test_the_litter_mb_line_is_an_env_setting_and_the_count_rule_stays() -> None:
    mb = 1024**2
    big = user(litter=[LitterGroup(group="other", entries=1, stale=0, bytes=60 * mb)])
    cfg = box_health.config({"AE_BOX_HEALTH_LITTER_WARN_MB": "50"})
    assert cfg.litter_warn_mb == 50 and box_health.config({}).litter_warn_mb == 500
    post = make_post(users=[big])
    assert box_health.view(stored(post, None), NOW, cfg).areas
    amber = box_health.view(stored(post, None), NOW, cfg)
    assert next(a.tone for a in amber.areas if a.id == "bloat") == "amber"
    count = user(litter=[LitterGroup(group="sec-appr-*", entries=5000, stale=5000, bytes=0)])
    both = view_of(make_post(users=[count]))
    assert both.needs[0].text.endswith("old /tmp entries")


def test_docker_reclaim_edge() -> None:
    small = Docker(images_reclaim_b=19 * GIB)
    big = Docker(images_reclaim_b=15 * GIB, build_reclaim_b=5 * GIB)
    assert tone_of(view_of(make_post(docker=small)), "bloat") == "green"
    assert tone_of(view_of(make_post(docker=big)), "bloat") == "amber"


def test_a_stopped_container_and_a_fat_layer_are_amber_lines_for_their_owner() -> None:
    down = UserHealth(label="Member", kind="container", running=False)
    fat = UserHealth(label="Member", kind="container", running=True, writable_b=5 * GIB)
    view = view_of(make_post(users=[down]))
    assert view.needs[0].text == "Member's container is not running"
    view = view_of(make_post(users=[fat]))
    assert "writable layer" in view.needs[0].text
    ok = UserHealth(label="Member", kind="container", running=True, writable_b=5 * GIB - 1)
    assert view_of(make_post(users=[ok])).needs == []


def test_failed_units_and_unread_parts() -> None:
    view = view_of(
        make_post(
            units=["ae-a.service", "ae-b.service", "ae-c.service", "ae-d.service"], other_units=2
        )
    )
    assert view.needs[0].text == (
        "6 failed units: ae-a.service, ae-b.service, ae-c.service +1 and 2 other"
    )
    assert view_of(make_post(other_units=1)).needs[0].text == "1 failed unit: 1 other"
    view = view_of(make_post(failed=["docker", "sensors"]))
    assert tone_of(view, "heat") == "grey"
    assert any(n.text.startswith("The box could not read: docker") for n in view.needs)


def test_user_units_are_tagged_and_a_name_in_both_managers_stays_system() -> None:
    post = make_post(units=["ae-both.service"]).model_copy(
        update={"failed_user_units": ["ae-both.service", "ae-watch-pr1.service"]}
    )
    need = next(n for n in view_of(post).needs if n.key == "units")
    assert need.facts["user_units"] == ["ae-watch-pr1.service"]


def test_the_guard_not_running_is_an_amber_line_and_running_is_counted() -> None:
    down = view_of(make_post(guard=Guard(running=False)))
    assert down.needs[0].key == "guard" and tone_of(down, "bloat") == "amber"
    up = view_of(make_post(guard=Guard(running=True, locked=7, age_s=10)))
    assert "7 live sessions protected" in next(a.title for a in up.areas if a.id == "bloat")
    assert up.details["guard"]["locked"] == 7


def test_needs_sort_red_first_then_furthest_past_the_threshold() -> None:
    post = make_post(
        mounts=[mount("/", 86), mount("/tmp", 99), mount("/var", 91)], units=["ae-x.service"]
    )
    keys = [n.key for n in view_of(post).needs]
    assert keys[0] == "mount:/tmp:space"
    assert keys.index("mount:/var:space") < keys.index("mount:/:space")


def test_history_downsamples_to_ninety_six_points_keeping_the_highest() -> None:
    history = [
        box_health.Sample(t=(NOW - timedelta(minutes=5 * i)).timestamp(), cpu_c=float(i % 40))
        for i in range(287, -1, -1)
    ]
    post = make_post()
    view = box_health.view(box_health.Stored(reading=post, received_at=NOW, history=history), NOW)
    assert len(view.history.cpu_c) == 96
    assert view.history.cpu_c[-1] is not None
    assert max(v for v in view.history.cpu_c if v is not None) == 39.0


def test_history_sends_each_buckets_mean_load_beside_its_peak() -> None:
    # Three posts in the last quarter hour: one spike among quiet readings.
    history = [
        box_health.Sample(t=(NOW - timedelta(minutes=5 * i)).timestamp(), load1=load)
        for i, load in ((2, 2.0), (1, 40.0), (0, 3.0))
    ]
    post = make_post()
    view = box_health.view(box_health.Stored(reading=post, received_at=NOW, history=history), NOW)
    assert view.history.load1[-1] == 40.0
    assert view.history.load1_mean[-1] == 15.0
    assert view.history.load1_mean[0] is None and len(view.history.load1_mean) == 96


def test_the_busy_percents_reach_the_history_and_the_details() -> None:
    store = box_health.BoxHealthStore()
    for minutes, cpu_busy, gpu_busy in ((10, 40.0, 15.0), (5, 95.26, 81.0), (0, 60.0, 21.04)):
        post = make_post(at=NOW - timedelta(minutes=minutes))
        assert post.cpu is not None
        post.cpu.busy_pct, post.gpu_busy_pct = cpu_busy, gpu_busy
        store.put(post, now=NOW)
    kept = store.read()
    assert kept is not None
    view = box_health.view(kept, NOW)
    # The highest of the quarter hour, as every other line; the details say the value now.
    assert (view.history.cpu_busy_pct[-1], view.history.gpu_busy_pct[-1]) == (95.3, 81.0)
    assert view.details["heat"]["gpu_busy_pct"] == 21.0
    assert "gpu" not in {area.id for area in view.areas}


def test_samples_from_before_the_busy_percents_still_load(tmp_path: Path) -> None:
    path = tmp_path / "box.json"
    old = stored(make_post(), [70, 71]).model_dump(mode="json")
    del old["reading"]["gpu_busy_pct"]
    for sample in old["history"]:
        del sample["cpu_busy_pct"], sample["gpu_busy_pct"]
    path.write_text(json.dumps(old))
    kept = box_health.BoxHealthStore(path).read()
    assert kept is not None
    view = box_health.view(kept, NOW)
    assert view.history.cpu_c[-1] == 71 and view.details["heat"]["gpu_busy_pct"] is None
    assert view.history.cpu_busy_pct == view.history.gpu_busy_pct == [None] * 96


def test_settings_rows_carry_hints_and_never_the_admin_logins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AE_BOX_ADMINS", "Member@Example.com, other@example.com")
    view = view_of(make_post())
    row = next(r for r in view.settings if r.name == "AE_BOX_ADMINS")
    assert row.value == "2 logins"
    assert "example.com" not in view.model_dump_json()


@pytest.mark.parametrize("setting", box_health.SETTINGS, ids=lambda s: s.name)
def test_every_hint_is_short_plain_and_documented(setting: box_health.Setting) -> None:
    assert 0 < len(setting.hint) <= box_health.HINT_MAX
    assert "—" not in setting.hint and "--" not in setting.hint
    root = Path(__file__).resolve().parents[3] / "config"
    name = "server.env.example" if setting.side == "server" else "host.env.example"
    assert setting.name in (root / name).read_text(encoding="utf-8")


# ── the store ───────────────────────────────────────────────────────────────


def test_a_post_under_four_minutes_after_the_last_replaces_the_sample(tmp_path: Path) -> None:
    store = BoxHealthStore(tmp_path / "bh.json")
    assert store.put(make_post(at=NOW)) == 1
    assert store.put(make_post(at=NOW + timedelta(minutes=3, seconds=59))) == 1
    assert store.put(make_post(at=NOW + timedelta(minutes=8))) == 2


def test_history_stops_at_288_samples(tmp_path: Path) -> None:
    store = BoxHealthStore(tmp_path / "bh.json")
    for i in range(300):
        store.put(make_post(at=NOW + timedelta(minutes=5 * i)))
    read = store.read()
    assert read is not None and len(read.history) == box_health.HISTORY_MAX


def test_the_store_survives_a_corrupt_file_and_keeps_memory_without_a_path(tmp_path: Path) -> None:
    path = tmp_path / "bh.json"
    path.write_text("{not json")
    store = BoxHealthStore(path)
    assert store.read() is None
    assert store.put(make_post()) == 1
    assert BoxHealthStore(None).put(make_post()) == 1


# ── the routes ──────────────────────────────────────────────────────────────


def body() -> dict[str, Any]:
    return json.loads(make_post().model_dump_json())


async def test_access_tells_each_caller_what_they_may_see(
    client: httpx.AsyncClient, ae_admins: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (await client.get("/v1/ae/access", headers=OWNER)).json() == {
        "admin": True,
        "box_admin": True,
        "box_on": True,
    }
    assert (await client.get("/v1/ae/access", headers=MEMBER)).json() == {
        "admin": False,
        "box_admin": False,
        "box_on": True,
    }
    monkeypatch.setenv("AE_BOX_ADMINS", "MEMBER@example.com")
    assert (await client.get("/v1/ae/access", headers=MEMBER)).json() == {
        "admin": False,
        "box_admin": True,
        "box_on": True,
    }


async def test_a_box_admin_reads_but_cannot_post(
    client: httpx.AsyncClient, ae_admins: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (await client.get("/v1/ae/box-health", headers=MEMBER)).status_code == 403
    monkeypatch.setenv("AE_BOX_ADMINS", "member@example.com")
    assert (await client.get("/v1/ae/box-health", headers=MEMBER)).status_code == 200
    assert (await client.post("/v1/ae/box-health", json=body(), headers=MEMBER)).status_code == 403
    ok = await client.post("/v1/ae/box-health", json=body(), headers=OWNER)
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"kept": True, "samples": 1}
    seen = (await client.get("/v1/ae/box-health", headers=MEMBER)).json()
    assert seen["state"] in ("ok", "stale") and seen["host"] == "box-host"
    assert "member@example.com" not in json.dumps(seen)


async def test_post_checks_the_origin_and_the_limits(client: httpx.AsyncClient) -> None:
    foreign = await client.post(
        "/v1/ae/box-health", json=body(), headers={"Origin": "https://evil.example"}
    )
    assert foreign.status_code == 403, foreign.text
    too_many = {**body(), "failed_units": ["a.service"] * 11}
    assert (await client.post("/v1/ae/box-health", json=too_many)).status_code == 422
    bad_path = {
        **body(),
        "mounts": [{"path": "rel", "fstype": "ext4", "size_b": 1, "used_b": 0, "avail_b": 1}],
    }
    assert (await client.post("/v1/ae/box-health", json=bad_path)).status_code == 422
    nested = body()
    nested["slow"]["users"][0:0] = [{"label": "../etc", "kind": "box"}]
    assert (await client.post("/v1/ae/box-health", json=nested)).status_code == 422


async def test_a_single_user_runtime_is_everything(client: httpx.AsyncClient) -> None:
    assert (await client.get("/v1/ae/access")).json() == {
        "admin": True,
        "box_admin": True,
        "box_on": True,
    }
    assert (await client.post("/v1/ae/box-health", json=body())).status_code == 200


# ── the size cap ────────────────────────────────────────────────────────────


def test_the_worst_case_view_stays_under_the_bridge_cap() -> None:
    """The extension bridge refuses an answer over 32,768 characters; stay under 32,300.

    (Raised from 30,000 on 2026-11-06, when the group share setting added a row,
    from 31,000 on 2026-12-10 for the browser root setting's row, and from 31,500 on
    2026-12-17 for four render memory settings and the renders block. Since 2026-12-23 the size
    is the compact JSON the server sends, which the history's mean load needed room in.)

    Every posted string is at its longest the model allows (48 characters, 32 for labels),
    and every list is full."""
    longest = sorted(box_health.LITTER_GROUP_NAMES, key=len, reverse=True)[:10]
    groups = [
        LitterGroup(group=name, entries=99999, stale=99999, bytes=10**11) for name in longest
    ]
    roots = [
        ClaudeRoot(
            where=w,
            sessions=99999,
            stale_sessions=99999,
            projects=999,
            files=10**9,
            bytes=10**12,
            stale_files=10**9,
            stale_bytes=10**12,
            oldest_days=123.45,
            partial=True,
        )
        for w in ("tmp", "cache", "container")
    ]
    users = [
        UserHealth(
            label=f"{i}" + "U" * 31,
            kind="container" if i % 2 else "box",
            uid=1000 + i,
            running=True,
            writable_b=10**11,
            home_b=10**12,
            claude=roots,
            litter=groups,
            worktrees=Worktrees(count=60, bytes=10**12, older_14d=60, with_changes=60),
        )
        for i in range(5)
    ]
    safe = sorted(box_health.SAFE_MOUNTS)
    names = safe + [f"other mount {i}" for i in range(1, 12)]
    unit = "ae-" + "u" * 37 + ".service"
    assert len(unit) == box_health.MAX_STRING
    post = make_post(
        mounts=[mount(name, 96, 96) for name in names[:20]],
        users=users,
        units=[unit] * 10,
        other_units=99999,
        failed=[f"container {chr(65 + i) * 23} volume" for i in range(20)],
        docker=Docker(images_reclaim_b=10**12),
    )
    post.failed_user_units = [unit] * 10
    post.renders = box_health.Renders(
        avail_b=10**10,
        avail_min_b=10**10,
        avail_max_b=10**10,
        lines=5,
        span_s=299,
        gpu_b=10**11,
        frozen=999,
        running=999,
        waiting=999,
        longest_wait_s=10**6,
        last_kill_age_s=80000,
        kills_24h=999,
        restart_services=999,
    )
    post.sensors = [Sensor(chip="c" * 32, label="L" * 32, c=99) for _ in range(24)]
    assert post.slow is not None
    post.slow.dirs = [
        box_health.DirSize(label="D" * 32, bytes=10**12, files=10**9, partial=True)
        for _ in range(6)
    ]
    history = [
        box_health.Sample(
            t=(NOW - timedelta(minutes=5 * i)).timestamp(),
            cpu_c=99.5,
            nvme_c=99.5,
            load1=999.5,
            mem_pct=99.5,
            disk_pct=99.5,
        )
        for i in range(287, -1, -1)
    ]
    view = box_health.view(box_health.Stored(reading=post, received_at=NOW, history=history), NOW)
    dump = view.model_dump(mode="json")

    def chars(value: object) -> int:  # compact, as the server sends it and the bridge counts it
        return len(json.dumps(value, separators=(",", ":")))

    size = chars(dump)
    parts = {key: chars(value) for key, value in dump.items()}
    parts.update({f"details.{k}": chars(v) for k, v in dump["details"].items()})
    assert size < 32_300, (size, parts)


@pytest.mark.parametrize(
    "bad",
    [
        {
            "mounts": [
                {"path": "/mnt/client", "fstype": "ext4", "size_b": 1, "used_b": 0, "avail_b": 1}
            ]
        },
        {
            "mounts": [
                {"path": "/caf\u00e9", "fstype": "ext4", "size_b": 1, "used_b": 0, "avail_b": 1}
            ]
        },
        {"failed_units": ["acme-client.service"]},
        {"failed_units": ["ae-caf\u00e9.service"]},
        {"failed_units": ["ae-" + "x" * 60 + ".service"]},
        {"sensors": [{"chip": "k10temp", "label": "T\u00e9", "c": 1}]},
        {"sensors": [{"chip": "k10temp", "label": "T" * 33, "c": 1}]},
        {"failed": ["x" * 49]},
        {"failed": ["caf\u00e9"]},
        {"host": "h" * 49},
    ],
)
def test_a_name_outside_the_allowlist_or_over_48_characters_is_refused(
    bad: dict[str, object],
) -> None:
    good = json.loads(make_post().model_dump_json())
    BoxHealthPost.model_validate(good)
    with pytest.raises(ValueError):
        BoxHealthPost.model_validate({**good, **bad})


def test_slow_labels_and_folders_are_plain_and_short() -> None:
    for label in ("caf\u00e9", "x" * 33, "../etc", ""):
        with pytest.raises(ValueError):
            box_health.DirSize(label=label, bytes=1)
        with pytest.raises(ValueError):
            UserHealth(label=label)
    box_health.DirSize(label="cache", bytes=1)


def test_unrelated_failed_parts_do_not_grey_the_bloat_area() -> None:
    view = view_of(
        make_post(failed=["journal", "docker", "worktrees", "users", "container Member"])
    )
    assert tone_of(view, "bloat") == "green"
    assert any(n.text.startswith("The box could not read") for n in view.needs)
    missing = make_post(failed=["sensors"])
    missing.slow = None
    assert tone_of(view_of(missing), "bloat") == "grey"
    assert tone_of(view_of(missing), "heat") == "grey"


def test_the_stale_rule_uses_the_smaller_of_the_two_clocks() -> None:
    old_box_clock = make_post(at=NOW - timedelta(minutes=40))
    fresh_on_server = stored(old_box_clock, received_at=NOW - timedelta(minutes=2))
    assert box_health.view(fresh_on_server, NOW, box_health.config({})).state == "ok"
    live_box_dead_server_copy = stored(
        make_post(at=NOW - timedelta(minutes=1)), received_at=NOW - timedelta(minutes=40)
    )
    assert box_health.view(live_box_dead_server_copy, NOW, box_health.config({})).state == "ok"
    both_old = stored(
        make_post(at=NOW - timedelta(minutes=40)), received_at=NOW - timedelta(minutes=30)
    )
    assert box_health.view(both_old, NOW, box_health.config({})).state == "stale"
    future = stored(
        make_post(at=NOW + timedelta(hours=3)), received_at=NOW - timedelta(minutes=30)
    )
    seen = box_health.view(future, NOW, box_health.config({}))
    assert seen.state == "stale" and seen.age_s == 30 * 60


def test_the_unit_allowlist_drops_instances_and_names_only_known_families() -> None:
    assert box_health.safe_unit("ae-omnigent-host-container@member.service") == (
        "ae-omnigent-host-container@.service"
    )
    assert box_health.safe_unit("systemd-resolved.service") == "systemd-resolved.service"
    assert box_health.safe_unit("docker.socket") == "docker.socket"
    for name in ("acme.service", "dockerfoo.service", "ae-.service", "ae-x.exe", "x" * 60):
        assert box_health.safe_unit(name) is None, name


@pytest.mark.parametrize(
    "part",
    [
        *sorted(box_health.FIXED_PARTS),
        "user Owner",
        "container Member",
        "container Member scan",
        "container Member volume",
    ],
)
def test_every_part_the_relay_can_name_is_accepted(part: str) -> None:
    BoxHealthPost.model_validate({**json.loads(make_post().model_dump_json()), "failed": [part]})


@pytest.mark.parametrize(
    "part", ["acme-client", "worktree acme", "container", "user ", "docker acme", "slow scans x"]
)
def test_a_failed_part_outside_the_fixed_set_is_refused(part: str) -> None:
    with pytest.raises(ValueError):
        BoxHealthPost.model_validate(
            {**json.loads(make_post().model_dump_json()), "failed": [part]}
        )


def test_a_tmp_group_outside_the_fixed_set_is_refused() -> None:
    for name in ("sec-appr-*", "tmp*", "other", "*-review.*", "dotnet-diagnostic-*"):
        LitterGroup(group=name, entries=1)
    for name in ("acme-*", "client", "sec-appr-acme", "ok"):
        with pytest.raises(ValueError):
            LitterGroup(group=name, entries=1)


# ── one rule for scan certainty (2026-11-06) ────────────────────────────────


def _capped_user() -> UserHealth:
    return UserHealth(
        label="Owner",
        uid=1000,
        claude=[ClaudeRoot(where="cache", sessions=3, files=500_000, partial=True)],
    )


def test_scan_certainty_has_five_answers() -> None:
    def certainty(post: BoxHealthPost, at: datetime = NOW) -> str:
        return box_health.scan_certainty(stored(post), at)

    assert certainty(make_post()) == "ok"
    assert certainty(make_post(users=[_capped_user()])) == "capped"
    assert certainty(make_post(), NOW + timedelta(hours=4)) == "late"
    assert certainty(make_post(failed=["slow scans cut short"])) == "cut"
    assert certainty(make_post(failed=["units"])) == "ok"  # a fast part
    missing = make_post()
    missing.slow = None
    assert certainty(missing) == "missing"
    # Precedence: cut beats late beats capped.
    both = make_post(users=[_capped_user()], failed=["docker"])
    assert certainty(both, NOW + timedelta(hours=4)) == "cut"
    assert certainty(make_post(users=[_capped_user()]), NOW + timedelta(hours=4)) == "late"


def test_a_capped_scan_adds_one_named_amber_need() -> None:
    view = view_of(make_post(users=[_capped_user()]))
    assert tone_of(view, "bloat") == "amber"
    needs = [n for n in view.all_needs if n.key.startswith("scan:")]
    assert [n.key for n in needs] == ["scan:capped"]
    assert needs[0].text == "Temp folder count stopped early"
    assert needs[0].area == "bloat" and needs[0].tone == "amber"
    assert "metric" not in needs[0].facts


def test_a_late_scan_adds_one_named_amber_need() -> None:
    # A fresh fast reading beside an old slow scan, so this is a late scan, not a stale reading.
    post = make_post()
    assert post.slow is not None
    post.slow.read_at = NOW - timedelta(hours=4)
    view = view_of(post)
    assert view.state == "ok"
    keys = [n.key for n in view.all_needs if n.key.startswith("scan:")]
    assert keys == ["scan:late"]
    late = next(n for n in view.all_needs if n.key == "scan:late")
    assert late.text == "Cleanup scan is late" and "ago" in late.detail
    assert "below" not in late.detail
    assert tone_of(view, "bloat") == "amber"


def test_an_unreadable_row_is_not_a_read_failure_or_a_need() -> None:
    post = make_post(
        users=[
            box_health.UserHealth(
                label="alice",
                claude=[box_health.ClaudeRoot(where="cache", sessions=3, had_unreadable=True)],
            )
        ]
    )
    assert post.slow is not None
    assert box_health.scan_unreadable(post.slow)
    assert box_health.scan_certainty(stored(post), NOW) == "ok"
    assert not [n for n in view_of(post).all_needs if n.key.startswith("scan:")]
    assert not box_health.scan_unreadable(make_post().slow)


def test_a_clean_scan_adds_no_scan_need() -> None:
    view = view_of(make_post())
    assert not [n for n in view.all_needs if n.key.startswith("scan:")]


def test_the_scan_needs_name_no_folder_or_person() -> None:
    capped = view_of(make_post(users=[_capped_user()]))
    late = view_of(make_post(), now=NOW + timedelta(hours=4))
    for need in (*capped.all_needs, *late.all_needs):
        if need.key.startswith("scan:"):
            text = f"{need.key} {need.text} {need.detail} {need.facts}"
            assert "Owner" not in text and "cache" not in text


# ── the render lane's lines (2026-12-17) ────────────────────────────────────


def renders_post(
    *,
    lowest: float = 30,
    highest: float = 30,
    now: float | None = None,
    span: int = 290,
    **kw: Any,
) -> BoxHealthPost:
    """A post with a ``renders`` block; sizes are in GiB."""
    block = box_health.Renders(
        avail_b=int((highest if now is None else now) * GIB),
        avail_min_b=int(lowest * GIB),
        avail_max_b=int(highest * GIB),
        lines=5,
        span_s=span,
        **kw,
    )
    return make_post().model_copy(update={"renders": block})


def keys_of(post: BoxHealthPost, at: datetime = NOW) -> list[str]:
    return [n.key for n in view_of(post, now=at).needs]


def test_available_memory_under_24_gib_the_whole_5_minutes_is_amber_not_with_one_good_minute() -> (
    None
):
    low = renders_post(lowest=10, highest=24 * GIB / GIB - 1 / GIB)  # one byte under 24 GiB
    view = view_of(low)
    assert [n.key for n in view.needs] == ["memory:low"] and view.needs[0].tone == "amber"
    assert tone_of(view, "memory") == "amber"
    assert keys_of(renders_post(lowest=10, highest=24)) == []  # one minute at exactly 24 GiB
    assert keys_of(renders_post(lowest=10, highest=30, now=15)) == []  # one good minute
    assert keys_of(renders_post(lowest=10, highest=20, span=239)) == []  # too short a look back
    assert keys_of(renders_post(lowest=10, highest=20, span=240)) == ["memory:low"]


def test_under_12_gib_at_the_newest_reading_is_red_with_one_line() -> None:
    view = view_of(renders_post(lowest=8, highest=20, now=12 - 1 / GIB))
    assert [(n.key, n.tone) for n in view.needs] == [("memory:low", "red")]
    assert tone_of(view, "memory") == "red"
    amber = view_of(renders_post(lowest=8, highest=20, now=12))
    assert [(n.key, n.tone) for n in amber.needs] == [("memory:low", "amber")]


def test_memory_gone_since_the_lanes_last_line_is_red() -> None:
    """A chat can eat the memory between two minute lines: the relay's own reading counts too."""
    post = renders_post(lowest=30, highest=30)
    assert post.memory is not None
    gone = post.memory.model_copy(update={"available_b": GIB})
    view = view_of(post.model_copy(update={"memory": gone}))
    assert [(n.key, n.tone) for n in view.needs] == [("memory:low", "red")]
    assert tone_of(view, "memory") == "red"


def test_a_kill_is_still_told_when_the_lane_stopped_writing() -> None:
    block = box_health.Renders(kills_24h=1, last_kill_age_s=600)
    post = make_post(used_pct=95).model_copy(update={"renders": block})
    # No fresh minute line, so the percentage rule is back beside it.
    assert sorted(keys_of(post)) == ["kill:render", "memory"]


def test_the_percentage_rule_stays_only_without_render_data() -> None:
    old = make_post(used_pct=95)
    assert old.memory is not None
    # 95 percent in use, 30 GiB left
    big = old.memory.model_copy(update={"total_b": 600 * GIB, "available_b": 30 * GIB})
    old = old.model_copy(update={"memory": big})
    assert keys_of(old) == ["memory"]
    new = old.model_copy(update={"renders": renders_post().renders})
    assert keys_of(new) == [] and tone_of(view_of(new), "memory") == "green"


def test_tmp_queue_wait_and_a_frozen_render_are_amber_at_their_lines() -> None:
    def tmp(gib_b: int) -> Mount:
        return Mount(
            path="/tmp", fstype="tmpfs", size_b=62 * GIB, used_b=gib_b, avail_b=62 * GIB - gib_b
        )

    over = renders_post().model_copy(update={"mounts": [tmp(16 * GIB + 1)]})
    assert keys_of(over) == ["memory:tmp"]
    assert keys_of(renders_post().model_copy(update={"mounts": [tmp(16 * GIB)]})) == []
    assert keys_of(renders_post(waiting=1, longest_wait_s=7201)) == ["queue:wait"]
    assert keys_of(renders_post(waiting=1, longest_wait_s=7200)) == []
    frozen = view_of(renders_post(frozen=1))
    assert [(n.key, n.tone) for n in frozen.needs] == [("frozen:render", "amber")]
    assert tone_of(frozen, "memory") == "amber"


def test_a_kill_at_23_hours_is_red_and_at_25_hours_is_only_in_details() -> None:
    recent = view_of(renders_post(kills_24h=1, last_kill_age_s=23 * 3600))
    assert [(n.key, n.tone) for n in recent.needs] == [("kill:render", "red")]
    assert recent.needs[0].text == "Render stopped to save memory, 23 h ago"
    assert tone_of(recent, "memory") == "red"
    old = view_of(renders_post(kills_24h=0, last_kill_age_s=25 * 3600))
    assert old.needs == [] and old.details["renders"]["last_kill_age_s"] == 25 * 3600
    two = view_of(renders_post(kills_24h=2, last_kill_age_s=7200))
    assert two.needs[0].text == "2 renders stopped to save memory, last 2 h ago"


def test_services_needing_a_restart_are_details_only() -> None:
    view = view_of(renders_post(restart_services=3))
    assert view.needs == [] and view.tone == "green"
    assert view.details["renders"]["restart_services"] == 3


def test_a_dismissed_kill_stays_gone_between_readings_and_a_new_kill_is_a_new_line() -> None:
    from ae_omni_policies import attention, attention_dismissals

    def state(at: datetime, age: int, count: int = 1) -> dict[str, Any]:
        post = renders_post(kills_24h=count, last_kill_age_s=age).model_copy(
            update={"read_at": at}
        )
        need = view_of(post, now=at).needs[0]
        assert need.key == "kill:render"
        return attention.box_state(need, attention.box_kind(need.key))

    first = state(NOW, 7200)
    # Five minutes later, the same kill is 300 s older: same line, still hidden.
    again = state(NOW + timedelta(minutes=5), 7500)
    assert attention_dismissals.worse("kill", first, again) is None
    # A kill a minute ago, with the earlier one still in the 24 h count: a new line.
    newer = state(NOW + timedelta(minutes=5), 60, count=2)
    assert attention_dismissals.worse("kill", first, newer) == "another render was stopped"
    # A second kill 20 s after the dismissed one is a new line too.
    soon = state(NOW + timedelta(minutes=5), 7480, count=2)
    assert attention_dismissals.worse("kill", first, soon) == "another render was stopped"
    assert attention.box_kind("kill:render") == "kill" and attention_dismissals.dismissible("kill")


def test_the_new_settings_have_hints_and_defaults() -> None:
    names = {
        "AE_BOX_HEALTH_MEM_LOW_GB": ("24", "server"),
        "AE_BOX_HEALTH_MEM_CRIT_GB": ("12", "server"),
        "AE_BOX_HEALTH_TMP_WARN_GB": ("16", "server"),
        "AE_BOX_HEALTH_QUEUE_WAIT_HOURS": ("2", "server"),
    }
    by_name = {s.name: s for s in box_health.SETTINGS}
    for name, (default, side) in names.items():
        assert (by_name[name].default, by_name[name].side) == (default, side)
        assert 0 < len(by_name[name].hint) <= box_health.HINT_MAX
    cfg = box_health.config({"AE_BOX_HEALTH_MEM_LOW_GB": "32"})
    assert cfg.mem_low_gb == 32 and cfg.mem_crit_gb == 12


def test_an_old_post_reaches_a_new_server_and_a_new_post_reaches_an_old_one() -> None:
    old = json.loads(make_post().model_dump_json(exclude={"renders"}))
    assert "renders" not in old
    assert BoxHealthPost.model_validate(old).renders is None  # old relay, new server
    new = json.loads(renders_post(frozen=1).model_dump_json())
    assert "renders" in new
    # An old server's model has no such field and pydantic's default drops unknown ones.
    assert box_health.BoxHealthPost.model_config.get("extra") in (None, "ignore")
    assert BoxHealthPost.model_validate({**new, "future_field": 1}).renders is not None


def test_the_renders_block_holds_numbers_only() -> None:
    for name, field in box_health.Renders.model_fields.items():
        assert field.annotation in (int, int | None) or "int" in str(field.annotation), name
        assert not any(w in name for w in ("name", "unit", "command", "folder", "job")), name
