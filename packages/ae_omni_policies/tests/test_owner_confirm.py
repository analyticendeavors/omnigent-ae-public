"""The server-side proof that a pick was a click in the owner's master chat (2026-11-27)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from ae_omni_policies import browser_click
from ae_omni_policies import owner_confirm as oc

SKIP = "Skip this one"
STOP = "Stop for now"
MASTER = "conv_master"


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    oc.reset()
    now = [1000.0]
    monkeypatch.setattr(oc, "_clock", lambda: now[0])
    yield now
    oc.reset()


def _open(user: str = "u", master: str = MASTER, kind: str = "relay") -> oc.Ticket:
    def build(nonce: str) -> tuple[str, list[str], list[str]]:
        return f"Header\nref {nonce}", ["1. A", "2. B", SKIP, STOP], [SKIP, STOP]

    return oc.open_ticket(kind, user, master, build, {"x": 1})


def _verdict(value: Any, action: str = "accept", field: str = "choice") -> dict[str, Any]:
    return {"action": action, "content": {field: value}}


def _pending(
    ticket: oc.Ticket, message: str | None = None, enum: list[str] | None = None
) -> dict[str, Any]:
    offered = list(ticket.options) if enum is None else enum
    return {
        "params": {
            "message": ticket.message if message is None else message,
            "requestedSchema": {"properties": {"choice": {"enum": offered}}},
        }
    }


def test_a_pick_on_the_masters_own_popup_is_recorded() -> None:
    ticket = _open()
    oc.record(MASTER, _verdict("2. B"), _pending(ticket))
    assert ticket.picked == "2. B" and ticket.state() == "open"


def test_a_resolve_on_another_session_records_nothing() -> None:
    ticket = _open()
    oc.record("conv_other", _verdict("1. A"), _pending(ticket))
    assert ticket.picked is None


def test_a_resolve_whose_message_differs_records_nothing() -> None:
    ticket = _open()
    oc.record(MASTER, _verdict("1. A"), _pending(ticket, ticket.message + " "))
    oc.record(MASTER, _verdict("1. A"), None)
    assert ticket.picked is None


def test_a_pick_outside_the_options_records_nothing() -> None:
    ticket = _open()
    for value in ("3. C", "A", "", 7):
        oc.record(MASTER, _verdict(value), _pending(ticket))
    oc.record(MASTER, _verdict("1. A", field="other"), _pending(ticket))
    oc.record(MASTER, _verdict("1. A", action="decline"), _pending(ticket))
    assert ticket.picked is None and ticket.state() == "closed"


def test_a_decline_whose_content_equals_an_option_records_no_pick() -> None:
    ticket = _open()
    oc.record(MASTER, _verdict("1. A", action="decline"), _pending(ticket))
    assert ticket.picked is None


def test_typed_words_book_nothing_on_a_ticket() -> None:
    ticket = _open()
    alone = {"action": "accept", "content": {"typed_answer": "1. A"}}
    # "1. A" is offered and would book on its own: only the extra field stops it.
    beside = [
        {"action": "accept", "content": {"choice": choice, "typed_answer": "1. A"}}
        for choice in ("3. C", "1. A")
    ]
    for verdict in (alone, *beside):
        oc.record(MASTER, verdict, _pending(ticket))
        assert ticket.picked is None and oc.claim(ticket) is False


def test_two_tickets_never_share_a_frame_and_a_pick_lands_on_its_own() -> None:
    first, second = _open(), _open()
    assert first.message != second.message and first.nonce != second.nonce
    assert f"ref {first.nonce}" in first.message
    oc.record(MASTER, _verdict("1. A"), _pending(second))
    assert first.picked is None and second.picked == "1. A"


def test_the_nonce_has_no_lookalikes() -> None:
    for _ in range(50):
        nonce = oc.new_nonce()
        assert len(nonce) == 4 and not set(nonce) & set("01ILO")


def test_a_frame_without_its_nonce_is_refused() -> None:
    with pytest.raises(oc.TicketError):
        oc.open_ticket("relay", "u", MASTER, lambda nonce: ("no ref", ["a"], []))


def test_kind_and_user_must_match_on_read() -> None:
    ticket = _open()
    assert oc.get(ticket.id, "relay", "u") is ticket
    assert oc.get(ticket.id, "deploy", "u") is None
    assert oc.get(ticket.id, "relay", "someone-else") is None
    assert oc.get("nope", "relay", "u") is None


def test_a_ticket_is_single_use() -> None:
    ticket = _open()
    assert oc.claim(ticket) is False, "no pick yet"
    oc.record(MASTER, _verdict("1. A"), _pending(ticket))
    assert oc.claim(ticket) is True
    assert oc.claim(ticket) is False and ticket.state() == "used"
    oc.release(ticket)
    assert oc.claim(ticket) is True


def test_a_ticket_expires_at_ten_minutes(_clean: list[float]) -> None:
    ticket = _open()
    _clean[0] += oc.TTL_S - 1
    assert ticket.state() == "open"
    _clean[0] += 1
    assert ticket.state() == "expired"
    oc.record(MASTER, _verdict("1. A"), _pending(ticket))
    assert ticket.picked is None and oc.claim(ticket) is False


def test_the_cap_is_five_open_and_opening_closes_none() -> None:
    tickets = [_open() for _ in range(oc.OPEN_CAP)]
    with pytest.raises(oc.TicketError, match="still unanswered"):
        _open()
    assert all(t.state() == "open" for t in tickets)
    _open(user="other")  # the cap is per user


def test_an_expired_ticket_frees_a_slot(_clean: list[float]) -> None:
    for _ in range(oc.OPEN_CAP):
        _open()
    _clean[0] += oc.TTL_S
    assert _open().state() == "open"


@pytest.mark.parametrize("value", [SKIP, STOP])
def test_skip_and_stop_close_the_ticket_and_free_the_cap(value: str) -> None:
    tickets = [_open() for _ in range(oc.OPEN_CAP)]
    oc.record(MASTER, _verdict(value), _pending(tickets[0]))
    assert tickets[0].state() == "closed"
    assert _open().state() == "open"


def test_the_first_pick_wins() -> None:
    ticket = _open()
    oc.record(MASTER, _verdict("1. A"), _pending(ticket))
    oc.record(MASTER, _verdict("2. B"), _pending(ticket))
    assert ticket.picked == "1. A"


async def test_the_observer_never_raises(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def boom(*_args: Any) -> None:
        raise RuntimeError("record broke")

    monkeypatch.setattr(oc, "record", boom)
    await oc.on_resolved(MASTER, "e", _verdict("1. A"), {"params": {}})
    assert "could not record a verdict" in caplog.text


@pytest.mark.parametrize("action", ["decline", "cancel"])
def test_a_dismissed_popup_closes_its_ticket_and_frees_a_slot(action: str) -> None:
    tickets = [_open() for _ in range(oc.OPEN_CAP)]
    oc.record(MASTER, {"action": action}, _pending(tickets[0]))
    assert tickets[0].state() == "closed" and tickets[0].picked is None
    assert _open().state() == "open"


def test_a_dismissal_elsewhere_or_with_another_message_closes_nothing() -> None:
    ticket = _open()
    oc.record("conv_other", {"action": "decline"}, _pending(ticket))
    oc.record(MASTER, {"action": "cancel"}, _pending(ticket, ticket.message + " "))
    assert ticket.state() == "open"


def test_a_ticket_with_a_pick_does_not_count_toward_the_cap() -> None:
    tickets = [_open() for _ in range(oc.OPEN_CAP)]
    oc.record(MASTER, _verdict("1. A"), _pending(tickets[0]))
    assert tickets[0].picked == "1. A" and tickets[0].state() == "open"
    assert _open().state() == "open"


def test_the_cap_sentence_says_what_is_true() -> None:
    for _ in range(oc.OPEN_CAP):
        _open()
    with pytest.raises(oc.TicketError) as raised:
        _open()
    text = str(raised.value)
    assert "5 master chat pop-ups (relays and deploys) were opened in the last 10 minutes" in text
    assert text.endswith("are still unanswered. One frees up within 10 minutes.")
    assert "dismiss" not in text


def test_the_same_message_with_a_different_enum_records_nothing() -> None:
    ticket = _open()
    oc.record(MASTER, _verdict("1. A"), _pending(ticket, enum=["1. A", "2. B", STOP, SKIP]))
    oc.record(MASTER, _verdict("1. A"), _pending(ticket, enum=["1. A"]))
    oc.record(MASTER, _verdict("1. A"), {"params": {"message": ticket.message}})
    assert ticket.picked is None
    oc.record(MASTER, _verdict("1. A"), _pending(ticket))
    assert ticket.picked == "1. A"


def test_a_server_prefix_in_front_of_the_frame_records_nothing() -> None:
    ticket = _open()
    oc.record(MASTER, _verdict("1. A"), _pending(ticket, "omnigent asks: " + ticket.message))
    assert ticket.picked is None


def test_close_ends_a_ticket() -> None:
    ticket = _open()
    oc.close(ticket)
    assert ticket.state() == "closed" and oc.claim(ticket) is False


def test_the_lifespan_router_is_mounted() -> None:
    from ae_omni_policies.router import DEBUG_ROUTERS

    assert any(entry[0] is oc.lifespan_router for entry in DEBUG_ROUTERS)


# ── 2026-11-29: a ticket with a schema compares the whole pop-up ──


def _card_schema(nonce: str, message: str, options: tuple[str, ...]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"choice": {"type": "string", "title": message, "enum": list(options)}},
        "required": ["choice"],
        "x-ae-card": {
            "v": 1,
            "ref": nonce,
            "position": 1,
            "total": 2,
            "session": {"id": "conv_t", "title": "T"},
            "choices": [{"value": "1. A", "n": 1, "label": "A", "means": "m"}],
            "quote": "q",
        },
    }


def _open_card() -> oc.Ticket:
    def build(nonce: str) -> tuple[str, list[str], list[str]]:
        return f"Header\nref {nonce}", ["1. A", "2. B", SKIP, STOP], [SKIP, STOP]

    return oc.open_ticket("relay", "u", MASTER, build, schema=_card_schema)


def _card_pending(ticket: oc.Ticket, schema: Any) -> dict[str, Any]:
    return {"params": {"message": ticket.message, "requestedSchema": schema}}


def test_a_schema_ticket_records_the_same_schema_with_keys_in_another_order() -> None:
    ticket = _open_card()
    assert ticket.schema is not None
    reordered = json.loads(
        json.dumps(ticket.schema), object_pairs_hook=lambda p: dict(reversed(p))
    )
    oc.record(MASTER, _verdict("2. B"), _card_pending(ticket, reordered))
    assert ticket.picked == "2. B"


def _tweak(path: list[Any], value: Any) -> Any:
    def apply(schema: dict[str, Any]) -> None:
        node: Any = schema
        for key in path[:-1]:
            node = node[key]
        if value is _DROP:
            del node[path[-1]]
        else:
            node[path[-1]] = value

    return apply


_DROP = object()


@pytest.mark.parametrize(
    "change",
    [
        _tweak(["x-ae-card", "choices", 0, "label"], "Other"),
        _tweak(["x-ae-card", "choices", 0, "means"], "other"),
        _tweak(["x-ae-card", "quote"], "other"),
        _tweak(["x-ae-card", "session", "id"], "conv_x"),
        _tweak(["x-ae-card", "position"], 2),
        _tweak(["x-ae-card", "extra"], "added"),
        _tweak(["x-ae-card"], _DROP),
    ],
)
def test_a_schema_ticket_records_nothing_when_one_thing_in_the_schema_differs(change: Any) -> None:
    ticket = _open_card()
    assert ticket.schema is not None
    pending = json.loads(json.dumps(ticket.schema))
    change(pending)
    oc.record(MASTER, _verdict("2. B"), _card_pending(ticket, pending))
    assert ticket.picked is None


def test_a_ticket_without_a_schema_ignores_a_pending_schema_that_carries_card_data() -> None:
    ticket = _open()
    pending = _pending(ticket)
    pending["params"]["requestedSchema"]["x-ae-card"] = {"v": 1}
    oc.record(MASTER, _verdict("2. B"), pending)
    assert ticket.picked is None


# ── 2026-11-29: a close ticket's pick carries one tick per list row ──

CLOSE = "Close ticked"
LEAVE = "Leave all open"


def _open_close() -> oc.Ticket:
    def build(nonce: str) -> tuple[str, list[str], list[str]]:
        return f"Master chat\nref {nonce}", [CLOSE, LEAVE, STOP], [LEAVE, STOP]

    def schema(nonce: str, message: str, options: tuple[str, ...]) -> dict[str, Any]:
        props: dict[str, Any] = {
            k: {"type": "boolean", "title": k, "default": True} for k in ("s1", "s2")
        }
        props["choice"] = {"type": "string", "title": message, "enum": list(options)}
        return {"type": "object", "properties": props, "required": ["choice"]}

    rows = {"s1": {"id": "a" * 32}, "s2": {"id": "b" * 32}}
    return oc.open_ticket(oc.CLOSE_KIND, "u", MASTER, build, {"rows": rows, "ticks": None}, schema)


def _close_answer(ticket: oc.Ticket, **content: Any) -> None:
    assert ticket.schema is not None
    data = {"action": "accept", "content": {"choice": CLOSE, **content}}
    oc.record(MASTER, data, _card_pending(ticket, ticket.schema))


def test_a_close_pick_stores_the_ticks_and_a_missing_key_is_not_ticked() -> None:
    ticket = _open_close()
    _close_answer(ticket, s1=True)
    assert ticket.picked == CLOSE
    assert ticket.data["ticks"] == {"s1": True, "s2": False}


@pytest.mark.parametrize(
    "extra",
    [{"s1": "true"}, {"s1": 1}, {"s1": None}, {"s9": True}, {"s1": True, "other": False}],
)
def test_a_close_pick_with_an_unknown_key_or_a_non_boolean_records_nothing(
    extra: dict[str, Any],
) -> None:
    ticket = _open_close()
    _close_answer(ticket, **extra)
    assert ticket.picked is None and ticket.data["ticks"] is None


def test_a_close_pick_whose_schema_differs_records_nothing() -> None:
    ticket = _open_close()
    schema = json.loads(json.dumps(ticket.schema))
    schema["properties"]["s1"]["default"] = False
    data = {"action": "accept", "content": {"choice": CLOSE, "s1": True}}
    oc.record(MASTER, data, _card_pending(ticket, schema))
    assert ticket.picked is None


def test_tick_keys_on_any_other_kind_still_record_nothing() -> None:
    ticket = _open()
    data = {"action": "accept", "content": {"choice": "2. B", "s1": True}}
    oc.record(MASTER, data, _pending(ticket))
    assert ticket.picked is None
    oc.record(MASTER, _verdict("2. B"), _pending(ticket))
    assert ticket.picked == "2. B"


# ── 2026-11-30: the finished list and the fix list never answer each other ──


@pytest.mark.parametrize("kind", [oc.CLOSE_KIND, oc.FIX_KIND])
def test_a_row_cards_answer_lands_only_on_its_own_kind(kind: str) -> None:
    other = oc.FIX_KIND if kind == oc.CLOSE_KIND else oc.CLOSE_KIND

    def build(nonce: str) -> tuple[str, list[str], list[str]]:
        return f"Rows\nref {nonce}", ["Do it", STOP], [STOP]

    def schema(prefix: str) -> Any:
        def made(nonce: str, message: str, options: tuple[str, ...]) -> dict[str, Any]:
            return {
                "type": "object",
                "properties": {
                    "choice": {"type": "string", "enum": list(options)},
                    f"{prefix}1": {"type": "boolean"},
                },
                "x-ae-card": {"kind": prefix, "ref": nonce},
            }

        return made

    mine = oc.open_ticket(kind, "u", MASTER, build, {"rows": {"s1": {}}}, schema=schema("s"))
    theirs = oc.open_ticket(other, "u", MASTER, build, {"rows": {"f1": {}}}, schema=schema("f"))
    pending = {"params": {"message": mine.message, "requestedSchema": mine.schema}}
    verdict = {"action": "accept", "content": {"choice": "Do it", "s1": True}}
    clicked = browser_click.came_from_browser.set(("u", MASTER, "e1"))
    try:
        oc.record(MASTER, verdict, pending, "e1")
    finally:
        browser_click.came_from_browser.reset(clicked)
    assert mine.picked == "Do it" and theirs.picked is None
    assert oc.get(mine.id, other, "u") is None and oc.get(mine.id, kind, "u") is mine


def test_an_unclicked_ticket_frees_its_slot_and_is_refused_by_name(browser_check: None) -> None:
    tickets = [_open() for _ in range(oc.OPEN_CAP)]
    for ticket in tickets:
        oc.record(MASTER, _verdict("1. A"), _pending(ticket))
        assert ticket.picked is None and ticket.state() == "open"
    assert _open().state() == "open"
    why = oc.refuse_unclicked(tickets[0], "Nothing was sent.")
    assert why is not None and "no browser click recorded (it did not come" in why
    assert "Nothing was sent." in why and tickets[0].state() == "closed"
    assert oc.refuse_unclicked(_open(), "x") is None


def test_flagged_and_closed_tickets_stay_bounded(_clean: list[float]) -> None:
    real = _open()
    oc.record(MASTER, _verdict("2. B"), _pending(real))
    waiting = _open()
    for i in range(oc.HELD_CAP * 2):
        _clean[0] += 1
        ticket = _open()
        ticket.data["unclicked"] = "forged"
        ticket.closed = i % 2 == 0
    held = [t for t in oc._tickets.values() if t.user == "u"]
    assert len(held) == oc.HELD_CAP
    assert oc.get(real.id, "relay", "u") is real and oc.get(waiting.id, "relay", "u") is waiting


def test_a_full_store_with_nothing_to_drop_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oc, "HELD_CAP", 2)
    first, second = _open(), _open()
    with pytest.raises(oc.TicketError, match="already held"):
        _open()
    assert set(oc._tickets) == {first.id, second.id}
    assert _open(user="other")


def test_a_full_store_keeps_a_leave_all_pick_for_its_apply(_clean: list[float]) -> None:
    def build(nonce: str) -> tuple[str, list[str], list[str]]:
        return f"Fix\nref {nonce}", [LEAVE, STOP], [LEAVE, STOP]

    fix = oc.open_ticket(oc.FIX_KIND, "u", MASTER, build, {"rows": {}, "ticks": None})
    token = browser_click.came_from_browser.set(("u", MASTER, "elicit_fix"))
    try:
        oc.record(MASTER, _verdict(LEAVE), _pending(fix), "elicit_fix")
    finally:
        browser_click.came_from_browser.reset(token)
    assert fix.picked == LEAVE and fix.state() == "closed"
    for _ in range(oc.HELD_CAP):
        _clean[0] += 1
        _open().data["unclicked"] = "forged"
    assert len(oc._tickets) == oc.HELD_CAP
    assert oc.get(fix.id, oc.FIX_KIND, "u") is fix and oc.claim_closing(fix, LEAVE)


def test_a_reply_ticket_books_nothing_without_a_browser_mark_even_when_the_check_is_off() -> None:
    # Draft reply (2026-12-11): like the fix list, a post books only the owner's own click, also
    # on a server where browser_click.install() never ran.
    assert not browser_click.installed()
    ticket = _open(kind=oc.REPLY_KIND)
    oc.record(MASTER, _verdict("1. A"), _pending(ticket))
    assert ticket.picked is None and ticket.data["unclicked"]
    assert oc.waiting(oc.REPLY_KIND, MASTER) == 0
    clicked = _open(kind=oc.REPLY_KIND)
    assert oc.waiting(oc.REPLY_KIND, MASTER) == 1
    token = browser_click.came_from_browser.set(("u", MASTER, "e9"))
    try:
        oc.record(MASTER, _verdict("1. A"), _pending(clicked), "e9")
    finally:
        browser_click.came_from_browser.reset(token)
    assert clicked.picked == "1. A"


@pytest.mark.parametrize("kind", [oc.ACT_KIND])
def test_an_act_ticket_books_only_the_owners_click(kind: str) -> None:
    # Issues Review proposals (2026-12-18): a write a chat that read outside text proposed.
    assert kind in oc.CLICK_ONLY_KINDS and not browser_click.installed()
    ticket = _open(kind=kind)
    oc.record(MASTER, _verdict("1. A"), _pending(ticket))
    assert ticket.picked is None and ticket.data["unclicked"]
    assert oc.waiting(kind, MASTER) == 0
    clicked = _open(kind=kind)
    token = browser_click.came_from_browser.set(("u", MASTER, "e9"))
    try:
        oc.record(MASTER, _verdict("1. A"), _pending(clicked), "e9")
    finally:
        browser_click.came_from_browser.reset(token)
    assert clicked.picked == "1. A"
