"""The Social planner's daily limit: which posts move off a full day, and which never do
(2026-12-24)."""

from __future__ import annotations

import random
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from ae_omni_policies import social

# Monday 2026-11-09, 08:00 in Los Angeles: nothing of the week is late yet.
NOW = datetime(2026, 11, 9, 16, 0, tzinfo=UTC)
MON, TUE, WED, THU, FRI = (date(2026, 11, 9 + n) for n in range(5))


def _at(day: date, hour: int = 18) -> datetime:
    """*day* at *hour* UTC, the same local day in Los Angeles."""
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


def _upload(vid: str, kind: str, when: datetime) -> social.Item:
    return social.Item(
        video_id=vid.ljust(11, "x"),
        title="A title",
        kind=kind,  # type: ignore[arg-type]
        privacy="public",
        public_at=when,
        url=f"https://youtu.be/{vid.ljust(11, 'x')}",
    )


def _state(*items: social.Item, **rules: Any) -> social.State:
    """A state with those uploads; no tool, expert or fill posts unless *rules* ask for them."""
    state = social.State(tools=[])
    state.start_at = NOW - timedelta(days=100)
    state.uploads["ae"] = social.ChannelReading(read_at=NOW, ok=True, items=list(items))
    state.rules = social.Rules(**{"expert_per_week": 0, "li_weekly_target": 0, **rules})
    return state


def _day(state: social.State, sid: str) -> date:
    return social._local_date(state.slots[sid].due, state.rules)


def _short(vid: str) -> str:
    return f"li-short-ae-{vid.ljust(11, 'x')}"


def _plan(state: social.State, now: datetime = NOW) -> social.State:
    """The planned state, after checking that planning it again changes nothing."""
    once = social.plan(state, now)
    assert social.plan(once, now) == once
    return once


def _own(state: social.State, sid: str, due: datetime) -> None:
    state.slots[sid] = social.Slot(id=sid, kind="own", platform="linkedin", due=due, manual=True)


# ── the rule ────────────────────────────────────────────────────────────────


def test_the_limit_is_two_also_for_an_older_file() -> None:
    old = social.State().model_dump(mode="json")
    del old["rules"]["max_per_day"]
    assert social.State.model_validate(old).rules.max_per_day == 2
    state = social.State()
    social.apply_rules(state, social.RulesPatch(max_per_day=0))
    assert state.rules.max_per_day == 0
    for wrong in (-1, 11):
        with pytest.raises(ValueError, match="max_per_day"):
            social.apply_rules(state, social.RulesPatch(max_per_day=wrong))


def test_a_short_goes_to_the_emptiest_weekday_after_it() -> None:
    # Tuesday holds the long video's two posts and the Short's; Wednesday has one already.
    items = [
        _upload("long", "long", _at(TUE)),
        _upload("s1", "short", _at(TUE, 20)),
        _upload("s2", "short", _at(WED)),
    ]
    planned = _plan(_state(*items))
    moved = planned.slots[_short("s1")]
    assert _day(planned, _short("s1")) == THU  # the first of the empty ones
    assert moved.due == _at(THU, 20)  # at its own time of day
    assert moved.spread_from == _at(TUE, 20)
    assert not moved.rescheduled
    assert _day(planned, "li-video-ae-longxxxxxxx") == TUE
    assert _day(planned, "yc-video-ae-longxxxxxxx") == TUE
    assert max(social._per_day(planned).values()) == 2


def test_no_limit_moves_nothing_and_puts_a_moved_post_back() -> None:
    items = [_upload("long", "long", _at(TUE)), _upload("s1", "short", _at(TUE))]
    planned = _plan(_state(*items))
    assert _day(planned, _short("s1")) != TUE
    planned.rules.max_per_day = 0
    back = _plan(planned)
    assert _day(back, _short("s1")) == TUE and back.slots[_short("s1")].spread_from is None


def test_a_short_never_lands_on_a_weekend_or_before_it_is_public() -> None:
    items = [_upload("long", "long", _at(FRI)), _upload("s1", "short", _at(FRI))]
    planned = _plan(_state(*items))
    assert _day(planned, _short("s1")) == MON + timedelta(days=7)
    # The seven days after it are full: it stays, though the days before it are empty.
    full = _state(*items, max_per_day=1, video_community=False)
    for n in range(1, 8):
        _own(full, f"new-own-{n}", _at(FRI + timedelta(days=n)))
    assert _day(_plan(full), _short("s1")) == FRI


def test_expert_goes_before_tool_and_both_stay_in_their_week() -> None:
    state = _state(expert_per_week=1, expert_weekday=4, max_per_day=2)
    state.tools = [social.Tool(id="t1", name="T", url="https://tools.example.com/t")]
    _own(state, "new-own-a", _at(FRI))  # with the tool and the expert post: three on Friday
    planned = _plan(state)
    assert _day(planned, "li-tool-2026w46") == FRI
    assert _day(planned, "li-expert-2026w46-1") == MON  # empty, and 09:00 is still ahead
    _own(planned, "new-own-b", _at(FRI))
    both = _plan(planned)
    # Monday took the expert post, so the tool post goes to the next empty day.
    assert _day(both, "li-expert-2026w46-1") == MON and _day(both, "li-tool-2026w46") == TUE
    # On Friday itself no weekday is left: they stay, though next week is empty.
    late = _plan(state, _at(FRI, 15))
    assert _day(late, "li-tool-2026w46") == _day(late, "li-expert-2026w46-1") == FRI


def test_a_short_goes_before_an_expert_post() -> None:
    state = _state(_upload("s1", "short", _at(WED)), expert_per_week=1, expert_weekday=2)
    _own(state, "new-own-a", _at(WED))
    planned = _plan(state)
    assert _day(planned, "li-expert-2026w46-1") == WED
    assert _day(planned, _short("s1")) == THU


# ── what never moves ────────────────────────────────────────────────────────


def test_a_day_full_of_fixed_posts_stays_over_the_limit() -> None:
    state = _state(
        _upload("long", "long", _at(WED)),
        _upload("live", "live", _at(THU)),  # announced on Wednesday
    )
    _own(state, "new-own-a", _at(WED))
    planned = _plan(state)
    assert social._per_day(planned)[WED] == 4
    assert not any(slot.spread_from for slot in planned.slots.values())


@pytest.mark.parametrize("why", ["rescheduled", "manual", "posted", "request", "late"])
def test_a_short_that_is_not_the_planners_to_move_stays(why: str) -> None:
    state = _state(_upload("s1", "short", _at(TUE)))
    state = _plan(state)
    slot = state.slots[_short("s1")]
    now = NOW
    if why == "rescheduled":
        social.reschedule(state, slot.id, _at(TUE), now)
    elif why == "manual":
        slot.manual = True
    elif why == "posted":
        social.mark_posted(state, slot.id, None, now)
    elif why == "request":
        social.queue_request(state, slot.id, "", False, now)
    else:
        now = _at(TUE, 19)
    for n in "ab":
        _own(state, f"new-own-{n}", _at(TUE, 22))
    planned = _plan(state, now)
    assert planned.slots[slot.id].due == _at(TUE)
    assert social._per_day(planned)[TUE] == 3


def test_a_drafted_expert_or_tool_post_stays_and_a_skipped_post_is_not_counted() -> None:
    state = _state(expert_per_week=1, expert_weekday=2)
    for n in "ab":
        _own(state, f"new-own-{n}", _at(WED))
    planned = _plan(state)
    sid = "li-expert-2026w46-1"
    assert _day(planned, sid) != WED
    social.skip(planned, "new-own-a", NOW)
    room = _plan(planned)
    assert _day(room, sid) == WED  # two posts to make, and the skipped one
    social.edit_draft(room, sid, "Words", None, NOW)
    social.reopen(room, "new-own-a")
    assert _day(_plan(room), sid) == WED


# ── later runs ──────────────────────────────────────────────────────────────


def test_a_drafted_short_may_move_once_and_then_keeps_its_day() -> None:
    state = _plan(_state(_upload("long", "long", _at(WED)), _upload("s1", "short", _at(TUE))))
    sid = _short("s1")
    social.edit_draft(state, sid, "The owner's words", None, NOW)
    for n in "ab":
        _own(state, f"new-own-{n}", _at(TUE))
    moved = _plan(state)
    assert _day(moved, sid) == THU
    assert moved.drafts[sid].text == "The owner's words"
    # Its old day has room again, days pass, and it is due: it stays, and is no orphan.
    for n in "ab":
        social.skip(moved, f"new-own-{n}", NOW)
    for hours in (0, 30, 60, 90, 24 * 60):
        moved = _plan(moved, NOW + timedelta(hours=hours))
        assert _day(moved, sid) == THU and not moved.slots[sid].orphan


def test_writing_a_text_does_not_move_the_post_it_is_for() -> None:
    items = [_upload(f"s{n}", "short", _at(TUE, 18 + n)) for n in range(3)]
    planned = _plan(_state(*items))
    days = {sid: _day(planned, sid) for sid in planned.slots}
    assert Counter(days.values())[TUE] == 2
    for sid in planned.slots:
        one = planned.model_copy(deep=True)
        social.edit_draft(one, sid, "Words", None, NOW)
        after = _plan(one)
        assert {sid: _day(after, sid) for sid in after.slots} == days


def test_a_moved_post_keeps_its_day_once_its_planned_day_is_past() -> None:
    state = _state(
        _upload("s1", "short", _at(TUE)), expert_per_week=1, expert_weekday=1, max_per_day=1
    )
    _own(state, "new-own-a", _at(TUE))
    planned = _plan(state)
    days = {sid: _day(planned, sid) for sid in planned.slots}
    assert days[_short("s1")] == WED and days["li-expert-2026w46-1"] == MON
    # Monday 10:00 local: the expert post is late, so it is not moved again. On Wednesday the
    # Short's own day is past: back there it would turn late before its new day.
    for now in (NOW + timedelta(hours=2), _at(TUE, 23), _at(WED, 1), _at(WED, 23), _at(FRI)):
        later = _plan(planned, now)
        assert {sid: _day(later, sid) for sid in planned.slots} == days


def test_a_moved_short_follows_its_upload_to_a_new_day() -> None:
    planned = _plan(_state(_upload("long", "long", _at(TUE)), _upload("s1", "short", _at(TUE))))
    assert _day(planned, _short("s1")) == WED
    item = next(i for i in planned.uploads["ae"].items if i.kind == "short")
    item.public_at = _at(FRI)
    assert _day(_plan(planned), _short("s1")) == FRI


def test_a_moved_short_is_not_listed_as_missed_before_its_new_day() -> None:
    planned = _plan(
        _state(
            _upload("long", "long", _at(TUE)), _upload("s1", "short", _at(TUE)), short_li_days=0
        )
    )
    sid = _short("s1")
    assert _day(planned, sid) == WED

    def missed(now: datetime) -> bool:
        return sid in [row["id"] for row in social.score(planned, now)["unposted"]]

    assert not missed(_at(TUE, 23)) and missed(_at(WED, 23))


# ── the weekly fill ─────────────────────────────────────────────────────────


def test_the_fill_runs_last_and_skips_a_full_day() -> None:
    state = _state(li_weekly_target=4, max_per_day=2)
    for n in "ab":  # Community posts: the fill's own check looks at LinkedIn posts only
        sid = f"new-video-{n}"
        state.slots[sid] = social.Slot(
            id=sid, kind="video", platform="yt_community", due=_at(TUE), manual=True
        )
    planned = _plan(state)
    fills = [_day(planned, s) for s in planned.slots if s.startswith("li-expert-2026w46")]
    assert sorted(fills) == [MON, THU, FRI]
    planned.rules.max_per_day = 0
    free = _plan(planned)
    fills = [_day(free, s) for s in free.slots if s.startswith("li-expert-2026w46")]
    assert sorted(fills) == [MON, TUE, THU, FRI]


# ── time zones ──────────────────────────────────────────────────────────────


def test_a_day_is_the_local_one_and_the_clock_time_survives_the_time_change() -> None:
    # Friday 30 October, 23:30 in Los Angeles, is Saturday in UTC. Summer time ends on Sunday.
    now = datetime(2026, 10, 30, 12, 0, tzinfo=UTC)
    night = datetime(2026, 10, 31, 6, 30, tzinfo=UTC)
    state = _state(_upload("s1", "short", night))
    for n in "ab":
        _own(state, f"new-own-{n}", datetime(2026, 10, 30, 20, 0, tzinfo=UTC))
    planned = _plan(state, now)
    # Monday 2 November, 23:30 local: an hour later in UTC than before the change.
    assert planned.slots[_short("s1")].due == datetime(2026, 11, 3, 7, 30, tzinfo=UTC)
    # In UTC the Short is alone on Saturday, so nothing moves.
    state.rules.tz = "UTC"
    assert _plan(state, now).slots[_short("s1")].due == night


def test_planning_again_changes_nothing_after_any_change() -> None:
    """Random plans and changes; :func:`_plan` checks each one."""
    for seed in range(40):
        rng = random.Random(seed)
        now = NOW + timedelta(hours=rng.randint(0, 200))
        items = [
            _upload(
                f"v{n}",
                rng.choice(["short", "short", "long", "live"]),
                now + timedelta(hours=rng.randint(-60, 400)),
            )
            for n in range(12)
        ]
        state = _state(
            *items,
            max_per_day=rng.randint(1, 3),
            expert_per_week=rng.randint(0, 3),
            li_weekly_target=rng.randint(0, 5),
            expert_weekday=rng.randint(0, 6),
        )
        for _ in range(6):
            state = _plan(state, now)
            count = social._per_day(state)
            limit = state.rules.max_per_day
            for slot in state.slots.values():
                if social._spreadable(state, slot, now) and count[_day(state, slot.id)] > limit:
                    times = social._spread_times(state, slot, now)
                    assert all(count[social._local_date(t, state.rules)] >= limit for t in times)
            sid = rng.choice(sorted(state.slots))
            change = rng.choice(["draft", "skip", "post", "add", "wait"])
            if change == "draft":
                social.edit_draft(state, sid, "Words", None, now)
            elif change == "skip" and state.slots[sid].state != "posted":
                social.skip(state, sid, now)
            elif change == "post":
                social.mark_posted(state, sid, None, now)
            elif change == "add":
                _own(state, f"new-own-{len(state.slots)}", state.slots[sid].due)
            else:
                now += timedelta(hours=rng.randint(1, 40))


# ── review round 1 (2026-12-24) ─────────────────────────────────────────────


def test_a_moved_drafted_short_is_placed_again_when_its_video_is_postponed() -> None:
    state = _plan(_state(_upload("long", "long", _at(TUE)), _upload("s1", "short", _at(TUE))))
    sid = _short("s1")
    social.edit_draft(state, sid, "The owner's words", None, NOW)
    assert _day(state, sid) == WED
    item = next(i for i in state.uploads["ae"].items if i.kind == "short")
    item.public_at = _at(THU, 20)
    later = _plan(state)
    assert (later.slots[sid].due, later.slots[sid].spread_from) == (_at(THU, 20), None)
    assert later.drafts[sid].text == "The owner's words"
    for n in "ab":  # the new day is full too: the limit runs as usual
        _own(state, f"new-own-{n}", _at(THU))
    assert _day(_plan(state), sid) == FRI


def test_a_late_fill_post_stays_and_counts_toward_the_week() -> None:
    planned = _plan(_state(li_weekly_target=1))
    (sid,) = [s for s in planned.slots if s.startswith("li-expert-2026w46")]
    assert _day(planned, sid) == TUE  # 09:00 in Los Angeles is 17:00 UTC
    for n in "ab":  # its day fills up, with posts that do not count toward the LinkedIn target
        planned.slots[f"new-video-{n}"] = social.Slot(
            id=f"new-video-{n}", kind="video", platform="yt_community", due=_at(TUE), manual=True
        )
    late = _plan(planned, _at(TUE, 19))
    week = [s for s in late.slots if s.startswith("li-expert-2026w46")]
    assert week == [sid] and late.slots[sid].due == planned.slots[sid].due


def test_a_moved_short_keeps_its_history_across_the_clock_change() -> None:
    # Seven local days with the end of summer time in them are an hour longer than seven days.
    public = datetime(2026, 10, 30, 19, 0, tzinfo=UTC)
    due = datetime(2026, 11, 6, 20, 0, tzinfo=UTC)
    sid = _short("s1")
    state = _state(_upload("s1", "short", public))
    state.slots[sid] = social.Slot(
        id=sid, kind="short", platform="linkedin", channel="ae", anchor="s1".ljust(11, "x"),
        due=due, spread_from=public,
    )  # fmt: skip
    state.drafts[sid] = social.Draft(text="Words", at=public, by="reid")
    last = due + timedelta(days=social.HISTORY_DAYS) - timedelta(minutes=30)
    assert not _plan(state, last).slots[sid].orphan
