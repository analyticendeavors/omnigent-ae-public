"""The Needs you card of a box host that is gone (2026-12-23, ``host_presence.py``): the five
minutes are this process's own, "not known" raises and clears nothing, and a snooze holds."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ae_omni_policies import attention, attention_dismissals, host_presence, host_relink

T0 = datetime(2026, 12, 23, 20, 0, tzinfo=UTC)
NOW = int(T0.timestamp())
SEEN = NOW - 400


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


class Hosts:
    """A host store: rows per owner, or an error to raise."""

    def __init__(self, *rows: Any) -> None:
        self.rows = list(rows)
        self.error: Exception | None = None

    def list_hosts(self, owner: str) -> list[Any]:
        if self.error:
            raise self.error
        return [row for row in self.rows if row.user_id == owner]


def host(name: str = "example-box", *, online: bool = False, **over: Any) -> SimpleNamespace:
    seen = NOW if online else SEEN
    row = {
        "host_id": f"id-{name}",
        "name": name,
        "user_id": "admin",
        "status": "online" if online else "offline",
        "updated_at": seen,
        "sandbox_provider": None,
    }
    return SimpleNamespace(**{**row, **over})


@pytest.fixture()
def clock(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    clock = Clock()
    monkeypatch.setenv("AE_RESUME_HOST", "example-box")
    host_presence.reset(host_presence.Watches(clock))
    host_relink.reset_store(host_relink.HostRelinkStore(tmp_path / "host"))
    yield clock
    host_presence.reset()
    host_relink.reset_store()


def look(store: Any) -> None:
    host_presence.look(store, lambda: ["admin"], now=NOW)


def pass_time(clock: Clock, store: Any, seconds: float) -> None:
    """*seconds* of looks, one every 30 s."""
    end = clock.now + seconds
    while clock.now < end:
        clock.now = min(end, clock.now + host_presence.LOOK_EVERY_S)
        look(store)


async def read() -> attention.Reading:
    return await attention.read_host(T0)


def scope(reading: attention.Reading) -> bool:
    return next(s.ok for s in reading.scopes if s.id == "host:presence")


async def test_a_host_gone_for_five_minutes_is_one_urgent_card(clock: Clock) -> None:
    gone = Hosts(host())
    look(gone)
    pass_time(clock, gone, 299)
    early = await read()
    # Not yet a card, and not fine either: the absence is not evidence.
    assert early.items == [] and not scope(early) and not early.unknown
    clock.now += 1
    look(gone)
    reading = await read()
    [card] = reading.items
    assert (card["id"], card["kind"], card["tone"]) == ("host:offline", "host-failed", "urgent")
    assert card["title"] == "The box is not connected"
    assert card["meta"] == "No chat can start until it is back"
    assert card["since"] == datetime.fromtimestamp(SEEN, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert card["dismissible"] and "review" not in card["actions"]
    assert "example-box" not in str(card)
    # Back online: gone at once, and the absence counts.
    look(Hosts(host(online=True)))
    back = await read()
    assert back.items == [] and scope(back)


async def test_a_restart_starts_the_five_minutes_again(clock: Clock) -> None:
    gone = Hosts(host(updated_at=NOW - 86_400))
    look(gone)
    pass_time(clock, gone, 600)
    assert len((await read()).items) == 1
    host_presence.reset(host_presence.Watches(clock))
    before = await read()
    assert before.items == [] and not scope(before)
    look(gone)
    after = await read()
    # The snooze of a card that was up waits out the five minutes: the scope is not believed.
    assert after.items == [] and not scope(after)


async def test_a_short_drop_and_a_stale_online_row(clock: Clock) -> None:
    gone, here = Hosts(host()), Hosts(host(online=True))
    look(gone)
    pass_time(clock, gone, 240)
    look(here)
    pass_time(clock, gone, 240)
    assert (await read()).items == []
    # A host that died without a goodbye still says "online" in its row.
    died = Hosts(host(status="online"))
    look(died)
    pass_time(clock, died, 300)
    assert [i["id"] for i in (await read()).items] == ["host:offline"]


async def test_not_known_raises_nothing_and_keeps_a_card_for_a_missed_read(clock: Clock) -> None:
    gone = Hosts(host())
    broken = Hosts()
    broken.error = RuntimeError("no database")
    look(gone)
    pass_time(clock, gone, 240)
    pass_time(clock, broken, 240)
    reading = await read()
    assert reading.items == [] and reading.unknown and not scope(reading)
    look(gone)
    assert len((await read()).items) == 1
    clock.now += 30
    look(broken)
    missed = await read()
    assert [i["id"] for i in missed.items] == ["host:offline"]
    assert missed.unknown and not scope(missed)
    # Nothing known for five minutes: the old answer goes, the page says it could not be read,
    # and the count starts again.
    pass_time(clock, broken, 300)
    long = await read()
    assert long.items == [] and long.unknown and not scope(long)
    look(gone)
    assert (await read()).items == []


async def test_a_loop_that_stopped_is_not_known(clock: Clock) -> None:
    look(Hosts(host(online=True)))
    clock.now += host_presence.STALE_S + 1
    reading = await read()
    assert reading.unknown and not scope(reading)


@pytest.mark.parametrize(
    ("rows", "wanted"),
    [
        ([], "example-box"),
        ([host("another-box")], "example-box"),
        ([host(), host("another-box")], ""),
        ([host(), host("another-box", online=True)], ""),
        ([host(user_id="someone")], "example-box"),
        ([host(sandbox_provider="demo")], ""),
    ],
)
async def test_no_host_or_more_than_one_is_not_known(
    clock: Clock, monkeypatch: pytest.MonkeyPatch, rows: list[Any], wanted: str
) -> None:
    monkeypatch.setenv("AE_RESUME_HOST", wanted)
    look(Hosts(*rows))
    pass_time(clock, Hosts(*rows), 600)
    reading = await read()
    assert reading.items == [] and not scope(reading) and not reading.unknown
    # A server without a host store is the same.
    host_presence.look(None, lambda: ["admin"], now=NOW)
    assert (await read()).items == []


def test_pick_takes_the_name_the_only_one_and_the_living_twin(clock: Clock) -> None:
    del clock
    box = host()
    assert host_presence.pick(Hosts(box), "admin", None, NOW) is box
    pair = Hosts(box, host("another-box"))
    assert host_presence.pick(pair, "admin", "example-box", NOW) is box
    twin = host(host_id="id-new", online=True)
    assert host_presence.pick(Hosts(box, twin), "admin", "example-box", NOW) is twin


async def test_a_reconnect_between_two_looks_starts_the_five_minutes_again(clock: Clock) -> None:
    gone = Hosts(host())
    look(gone)
    pass_time(clock, gone, 270)
    # Back and gone again between two looks: only the newer last-seen time tells.
    again = Hosts(host(updated_at=SEEN + 200))
    pass_time(clock, again, 270)
    assert (await read()).items == []
    pass_time(clock, again, 60)
    assert [i["id"] for i in (await read()).items] == ["host:offline"]


async def test_one_admins_online_twin_hides_nothing_of_anothers_outage(clock: Clock) -> None:
    both = Hosts(host(), host(host_id="id-two", user_id="other", online=True))
    for _ in range(11):
        host_presence.look(both, lambda: ["admin", "other"], now=NOW)
        clock.now += host_presence.LOOK_EVERY_S
    mine = await attention.read_host(T0, "admin")
    theirs = await attention.read_host(T0, "other")
    assert [i["id"] for i in mine.items] == ["host:offline"]
    assert theirs.items == [] and scope(theirs)
    # The cleanup, which is nobody's view, keeps the card too.
    assert [i["id"] for i in (await read()).items] == ["host:offline"]
    # Someone with no box of their own is told nothing either way.
    other = await attention.read_host(T0, "third")
    assert other.items == [] and not scope(other) and not other.unknown


async def test_a_watcher_that_never_got_an_answer_could_not_read(clock: Clock) -> None:
    early = await read()
    assert not early.unknown
    clock.now += host_presence.STALE_S + 1
    late = await read()
    assert late.unknown and not scope(late) and late.items == []


async def test_a_good_read_that_picks_no_host_is_not_a_failed_read(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    look(Hosts(host(online=True)))
    monkeypatch.setenv("AE_RESUME_HOST", "")
    pass_time(clock, Hosts(host(), host("another-box")), 600)
    for login in (None, "admin"):
        reading = await attention.read_host(T0, login)
        assert not reading.unknown and not scope(reading) and reading.items == []


def relink(phase: str, **over: Any) -> None:
    host_relink.store().write_status(
        host_relink.Status(phase=phase, updated_at=NOW - 10, since=NOW - 600, **over)
    )


async def test_one_host_card_at_a_time(clock: Clock) -> None:
    gone = Hosts(host())
    look(gone)
    pass_time(clock, gone, 600)
    relink("rejected", streak=30)
    rejected = await read()
    [card] = rejected.items
    # Today's card, unchanged; the other's absence is not believed meanwhile.
    assert card["id"] == "host:relink" and card["title"] == "Box host rejected"
    assert card["state"] == {"state": "rejected", "since": NOW - 600}
    assert not scope(rejected)
    relink("failed", reason="lapsed")
    [failed] = (await read()).items
    assert failed["id"] == "host:relink" and failed["title"] == "Box host did not reconnect"
    # While a reconnect runs the card stays and says so; its state does not move.
    states = []
    for phase, over in (
        ("sending", {}),
        ("sent", {"expires_at": NOW + 200}),
        ("restarting", {}),
    ):
        relink(phase, **over)
        [busy] = (await read()).items
        assert busy["id"] == "host:offline" and busy["meta"] == "A reconnect is under way"
        states.append(busy["state"])
    assert states == [{"state": "offline", "since": SEEN}] * 3


async def test_a_corrupt_status_file_does_not_hide_the_card(clock: Clock) -> None:
    folder = host_relink.store().folder
    assert folder is not None
    folder.mkdir()
    (folder / host_relink.STATUS_FILE_NAME).write_text("{not json")
    gone = Hosts(host())
    look(gone)
    pass_time(clock, gone, 300)
    reading = await read()
    assert reading.unknown and [i["id"] for i in reading.items] == ["host:offline"]


async def test_a_snooze_holds_for_the_whole_outage(clock: Clock) -> None:
    gone = Hosts(host())
    look(gone)
    pass_time(clock, gone, 300)
    [card] = (await read()).items
    record = attention_dismissals.snooze_record(
        "host", card["scope"], card["tone"], card["state"], T0 + timedelta(hours=20), T0
    )
    later = T0 + timedelta(hours=8)
    for phase in ("sending", "restarting"):
        relink(phase)
        [now] = (await read()).items
        hidden, _ = attention_dismissals.judge_snooze(record, now["kind"], now["state"], later)
        assert hidden and now["fingerprint"] == card["fingerprint"]


async def test_a_later_outage_is_newer_than_a_dismissed_one(clock: Clock) -> None:
    gone = Hosts(host())
    look(gone)
    pass_time(clock, gone, 300)
    [card] = (await read()).items
    record = {"state": card["state"]}
    later = T0 + timedelta(hours=1)
    # The same outage seen by a restarted server is the same card.
    host_presence.reset(host_presence.Watches(clock))
    look(gone)
    pass_time(clock, gone, 300)
    [same] = (await read()).items
    assert attention_dismissals.judge(record, same["kind"], same["state"], later)[0]
    look(Hosts(host(online=True)))
    again = Hosts(host(updated_at=SEEN + 900))
    look(again)
    pass_time(clock, again, 300)
    [new] = (await read()).items
    assert not attention_dismissals.judge(record, new["kind"], new["state"], later)[0]


async def test_the_loop_runs_beside_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from ae_omni_policies.router import DEBUG_ROUTERS

    assert any(entry[0] is host_presence.lifespan_router for entry in DEBUG_ROUTERS)
    monkeypatch.setenv("AE_RESUME_HOST", "example-box")
    monkeypatch.setattr(host_presence, "_owners", lambda: ["admin"])
    seen: list[Any] = []
    monkeypatch.setattr(host_presence, "look", lambda store: seen.append(store))
    store = Hosts(host())
    app = SimpleNamespace(state=SimpleNamespace(host_store=store))
    async with host_presence.lifespan(app):  # type: ignore[arg-type]
        for _ in range(100):
            if seen:
                break
            await asyncio.sleep(0.01)
    assert seen == [store]


async def test_a_key_card_carries_its_dates_outside_its_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ae_omni_policies import secrets_health

    row = secrets_health.SecretKey(
        key="AE_GITHUB_TOKEN",
        present=True,
        use="PR cards",
        check="failed",
        check_detail="401",
        checked_at="2026-12-23T19:38:00+00:00",
    )
    monkeypatch.setattr(
        secrets_health,
        "view",
        lambda: secrets_health.SecretsView(required=[], optional=[row], missing=[]),
    )
    [item] = (await attention.read_secrets(T0)).items
    assert item["secret"] == {"expires": None, "days_left": None, "checked_at": row.checked_at}
    # The state a snooze is judged by is what it was before.
    assert item["state"] == {
        "key": "AE_GITHUB_TOKEN",
        "trouble": "refused",
        "expires": None,
        "where": "server",
    }
    assert attention._public(item)["secret"]["checked_at"] == row.checked_at
