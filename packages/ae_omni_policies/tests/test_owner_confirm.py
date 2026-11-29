"""The server-side proof that a pick was a click in the owner's master chat (2026-11-27)."""

from __future__ import annotations

from typing import Any

import pytest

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
