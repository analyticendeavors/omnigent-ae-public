"""The Git card's GitHub App tokens (2026-12-18): JWT, installation lookup, token cache.

GitHub is a ``httpx.MockTransport``; the RSA key is made fresh for each run. Names are made up.
"""

from __future__ import annotations

import asyncio
import itertools
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from ae_omni_policies import github_app

NOW = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)


def _pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    ).decode()


PEM = _pem()
ENV = {"AE_GITHUB_APP_ID": "123456", "AE_GITHUB_APP_PRIVATE_KEY": PEM}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Any:
    github_app.clear_caches()
    state = {"now": NOW.timestamp()}
    monkeypatch.setattr(github_app, "_clock", lambda: state["now"])
    yield state
    github_app.clear_caches()


class Fake:
    def __init__(self) -> None:
        self.installs: dict[str, int] = {"example-org": 77}
        self.status: int | None = None
        self.calls: list[tuple[str, str]] = []
        self.minted = 0
        self.lifetime = 3600
        self.headers: list[dict[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.method, path))
        self.headers.append(dict(request.headers))
        if self.status is not None:
            return httpx.Response(self.status, json={"message": "no"})
        if path == "/app":
            return httpx.Response(200, json={"slug": "ae-reader", "name": "AE Reader"})
        if path.startswith("/users/") and path.endswith("/installation"):
            owner = path.split("/")[2]
            if owner not in self.installs:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json={"id": self.installs[owner]})
        if path.startswith("/app/installations/") and path.endswith("/access_tokens"):
            self.minted += 1
            expires = NOW + timedelta(seconds=self.lifetime)
            return httpx.Response(
                201,
                json={
                    "token": f"ghs_install_token_{self.minted}",
                    "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
            )
        return httpx.Response(404)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


async def token(fake: Fake, owner: str = "example-org", env: dict[str, str] | None = None):
    return await github_app.token_for_owner(
        owner, environ=ENV if env is None else env, transport=fake.transport
    )


def test_the_jwt_has_the_rs256_header_and_the_expected_claims() -> None:
    signed = github_app.make_jwt("123456", PEM)
    header = jwt.get_unverified_header(signed)
    assert header["alg"] == "RS256"
    public = serialization.load_pem_private_key(PEM.encode(), None).public_key()
    claims = jwt.decode(
        signed, public, algorithms=["RS256"], options={"verify_iat": False, "verify_exp": False}
    )
    now = int(NOW.timestamp())
    assert claims == {"iat": now - 60, "exp": now + 540, "iss": "123456"}


# The pattern the linear search replaced (2026-12-31); it is the reference for what is found.
_OLD_PEM = re.compile(r"-----BEGIN ((?:RSA )?PRIVATE KEY)-----(.*?)-----END \1-----", re.DOTALL)


def _mark(edge: str, label: str) -> str:
    return "-----" + f"{edge} {label}-----"


_B = _mark("BEGIN", "PRIVATE KEY")
_E = _mark("END", "PRIVATE KEY")
_RB = _mark("BEGIN", "RSA PRIVATE KEY")
_RE = _mark("END", "RSA PRIVATE KEY")


def test_the_linear_search_finds_what_the_old_pattern_found() -> None:
    table = [
        "",
        "hello",
        _B,
        _E + _B,
        f"{_B}\nAAAA\n{_E}\n",
        f"{_RB}\nAAAA\n{_RE}\n",
        f"before {_B} AAAA BBBB {_E} after",
        " ".join(PEM.split("\n")),
        f"{_B}AAAA{_RE}",
        f"{_B}AAAA{_RE}BBBB{_E}",
        f"{_B} no end {_RB}CCCC{_RE}",
        f"{_RB} no end {_B}CCCC{_E}",
        f"{_B}one{_E}{_RB}two{_RE}",
        f"{_RB}one{_RE}{_B}two{_E}",
        f"{_B}one{_B}two{_E}three{_E}",
        f"{_B}{_RB}x{_RE}{_E}",
        f"-----{_B}x{_E}-----",
        f"{_B[:-5]}{_E}",
    ]
    pieces = [_B, _E, _RB, _RE, "x", "-----", "\n"]
    table += ["".join(c) for n in range(1, 5) for c in itertools.product(pieces, repeat=n)]
    for text in table:
        old = _OLD_PEM.search(text)
        assert github_app._find_pem(text) == (old.groups() if old else None), repr(text)


@pytest.mark.parametrize("unit", [_B, _RB, _B + _RE, _RB + _E])
def test_a_large_key_with_no_matching_end_is_refused_quickly(unit: str) -> None:
    hostile = unit * (1_000_000 // len(unit))
    started = time.process_time()  # a busy machine's waits do not count
    with pytest.raises(ValueError, match="PEM"):
        github_app.normalize_pem(hostile)
    assert time.process_time() - started < 0.5


def test_a_pem_with_its_newlines_turned_into_spaces_is_rebuilt() -> None:
    flat = " ".join(PEM.split("\n"))
    assert github_app.normalize_pem(flat) == github_app.normalize_pem(PEM)
    with pytest.raises(ValueError, match="PEM"):
        github_app.normalize_pem("hello")
    with pytest.raises(ValueError, match="could not be read"):
        github_app.normalize_pem(
            "-----" + "BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----"
        )


async def test_an_installed_account_gets_a_token_and_the_jwt_goes_as_bearer() -> None:
    fake = Fake()
    got, reason = await token(fake)
    assert (got, reason) == ("ghs_install_token_1", "")
    bearer = fake.headers[0]["authorization"].removeprefix("Bearer ")
    assert jwt.get_unverified_header(bearer)["alg"] == "RS256"


async def test_not_configured_says_so_and_calls_nothing() -> None:
    fake = Fake()
    got, reason = await token(fake, env={})
    assert got is None and "not set up" in reason and fake.calls == []


async def test_not_installed_is_plain_and_remembered_for_fifteen_minutes(_fresh: Any) -> None:
    fake = Fake()
    got, reason = await token(fake, "elsewhere")
    assert got is None and reason == "the GitHub App is not installed on elsewhere"
    await token(fake, "elsewhere")
    assert len(fake.calls) == 1
    _fresh["now"] += 16 * 60
    fake.installs["elsewhere"] = 5
    assert (await token(fake, "elsewhere"))[0] == "ghs_install_token_1"


@pytest.mark.parametrize(
    ("status", "words"), [(401, "rejected"), (500, "did not answer"), (502, "did not answer")]
)
async def test_a_refusal_or_an_outage_has_a_plain_reason(status: int, words: str) -> None:
    fake = Fake()
    fake.status = status
    got, reason = await token(fake)
    assert got is None and words in reason
    assert "BEGIN" not in reason and "Bearer" not in reason


async def test_a_network_failure_never_raises() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    got, reason = await github_app.token_for_owner(
        "example-org", environ=ENV, transport=httpx.MockTransport(boom)
    )
    assert got is None and "did not answer" in reason


async def test_the_token_is_reused_until_ten_minutes_before_expiry(_fresh: Any) -> None:
    fake = Fake()
    assert (await token(fake))[0] == "ghs_install_token_1"
    _fresh["now"] += 3600 - 11 * 60
    assert (await token(fake))[0] == "ghs_install_token_1"
    assert fake.minted == 1
    _fresh["now"] += 2 * 60
    assert (await token(fake))[0] == "ghs_install_token_2"


async def test_many_callers_at_once_mint_one_token() -> None:
    fake = Fake()
    results = await asyncio.gather(*(token(fake) for _ in range(8)))
    assert {r[0] for r in results} == {"ghs_install_token_1"}
    assert fake.minted == 1


async def test_verify_returns_the_slug_and_a_refusal_says_nothing_was_saved() -> None:
    fake = Fake()
    assert await github_app.verify("123456", PEM, transport=fake.transport) == "ae-reader"
    fake.status = 401
    with pytest.raises(ValueError, match="Nothing was saved"):
        await github_app.verify("123456", PEM, transport=fake.transport)
    fake.status = 503
    with pytest.raises(ValueError, match="did not answer"):
        await github_app.verify("123456", PEM, transport=fake.transport)


def test_the_pair_comes_from_the_environment_or_from_the_records_never_one_of_each(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ae_omni_policies import card_secrets

    monkeypatch.setattr(
        card_secrets, "get_token", lambda record: "999" if record.endswith("/id") else PEM
    )
    monkeypatch.setenv("AE_GITHUB_APP_ID", "111")
    monkeypatch.delenv("AE_GITHUB_APP_PRIVATE_KEY", raising=False)
    # Only the ID is in the environment: the saved pair is used whole, not mixed.
    cfg = github_app.config()
    assert cfg is not None and cfg[0] == "999"
    monkeypatch.setenv("AE_GITHUB_APP_PRIVATE_KEY", PEM)
    cfg = github_app.config()
    assert cfg is not None and cfg[0] == "111"
    monkeypatch.delenv("AE_GITHUB_APP_ID")
    monkeypatch.delenv("AE_GITHUB_APP_PRIVATE_KEY")
    cfg = github_app.config()
    assert cfg is not None and cfg[0] == "999"


def test_the_key_is_parsed_once_not_on_every_call(monkeypatch: pytest.MonkeyPatch) -> None:
    real = github_app.normalize_pem
    seen: list[int] = []
    monkeypatch.setattr(github_app, "normalize_pem", lambda raw: (seen.append(1), real(raw))[1])
    for _ in range(5):
        assert github_app.config(ENV) is not None
    assert len(seen) == 1


@pytest.mark.parametrize("slow_config", [False, True])
async def test_replace_never_serves_the_old_apps_token_to_a_read_in_flight(
    monkeypatch: pytest.MonkeyPatch, slow_config: bool
) -> None:
    if slow_config:
        import time

        original = github_app.config

        def delayed(environ=None):
            time.sleep(0.10 if environ["AE_GITHUB_APP_ID"] == "123456" else 0.20)
            return original(environ)

        monkeypatch.setattr(github_app, "config", delayed)
    old_env = ENV
    new_env = {"AE_GITHUB_APP_ID": "654321", "AE_GITHUB_APP_PRIVATE_KEY": _pem()}
    fake = Fake()
    gate = asyncio.Event()
    started = asyncio.Event()

    async def slow_old(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_tokens"):
            started.set()
            await gate.wait()
        return fake(request)

    old_read = asyncio.ensure_future(
        github_app.token_for_owner(
            "example-org", environ=old_env, transport=httpx.MockTransport(slow_old)
        )
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        # The save finishes while the old read waits: caches are cleared, the new App reads.
        github_app.clear_caches()
        new_token, _ = await asyncio.wait_for(
            github_app.token_for_owner("example-org", environ=new_env, transport=fake.transport),
            timeout=5,
        )
    finally:
        gate.set()
        old_token, _ = await asyncio.wait_for(old_read, timeout=5)
    assert old_token != new_token  # minted separately; the old one is never the new App's
    # The old read finished after the clear; the new App still gets its own token from cache.
    again, _ = await github_app.token_for_owner(
        "example-org", environ=new_env, transport=fake.transport
    )
    assert again == new_token
    assert github_app.status(["example-org"], environ=new_env)["installed"]["example-org"] is True


async def test_a_waiting_read_for_one_app_never_holds_up_another_apps_read() -> None:
    # The per-account lock is keyed by the App (2026-12-18). Before, a read for the old App
    # waiting on GitHub held the lock the new App's read needed; with the caches not cleared
    # in between (the order a slow runner produced), the new read hung until the old answered.
    new_env = {"AE_GITHUB_APP_ID": "654321", "AE_GITHUB_APP_PRIVATE_KEY": _pem()}
    fake = Fake()
    gate = asyncio.Event()
    at_gate = asyncio.Event()

    async def slow_old(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_tokens"):
            at_gate.set()
            await gate.wait()
        return fake(request)

    old_read = asyncio.ensure_future(
        github_app.token_for_owner(
            "example-org", environ=ENV, transport=httpx.MockTransport(slow_old)
        )
    )
    await asyncio.wait_for(at_gate.wait(), 10)
    try:
        new_token, reason = await asyncio.wait_for(
            github_app.token_for_owner("example-org", environ=new_env, transport=fake.transport),
            5,
        )
        assert new_token and reason == ""
    finally:
        gate.set()
        await old_read


async def test_verify_changes_no_cache_and_the_names_arrive_with_remember_info() -> None:
    fake = Fake()
    await github_app.verify("123456", PEM, transport=fake.transport)
    assert github_app.status(["a"], environ=ENV)["app_slug"] is None
    github_app.remember_info("123456", github_app.normalize_pem(PEM), "ae-reader", "AE Reader")
    got = github_app.status(["a"], environ=ENV)
    assert (got["app_slug"], got["app_name"]) == ("ae-reader", "AE Reader")
    other = {"AE_GITHUB_APP_ID": "654321", "AE_GITHUB_APP_PRIVATE_KEY": _pem()}
    assert github_app.status(["a"], environ=other)["app_slug"] is None


def test_the_setup_tag_follows_what_the_last_load_really_used() -> None:
    owners = ["example-org", "other-org"]
    assert github_app.status(owners, environ=ENV)["used"] == {
        "example-org": None,
        "other-org": None,
    }
    github_app.record_use("example-org", True, environ=ENV)
    github_app.record_use("other-org", False, "GitHub rejected the App key", environ=ENV)
    used = github_app.status(owners, environ=ENV)["used"]
    assert used["example-org"] == {"source": "app", "reason": ""}
    assert used["other-org"] == {"source": "server", "reason": "GitHub rejected the App key"}
    # A different App starts unproven again.
    other = {"AE_GITHUB_APP_ID": "654321", "AE_GITHUB_APP_PRIVATE_KEY": _pem()}
    assert github_app.status(owners, environ=other)["used"] == {
        "example-org": None,
        "other-org": None,
    }


async def test_a_failed_lookup_is_remembered_for_two_minutes(_fresh: Any) -> None:
    fake = Fake()
    fake.status = 503
    assert "did not answer" in (await token(fake))[1]
    await token(fake)
    await token(fake)
    assert len(fake.calls) == 1
    _fresh["now"] += github_app.FAILURE_TTL + 1
    await token(fake)
    assert len(fake.calls) == 2


async def test_a_rejected_key_is_remembered_for_two_minutes(_fresh: Any) -> None:
    fake = Fake()
    fake.status = 401
    await token(fake)
    await token(fake)
    assert len(fake.calls) == 1


async def test_concurrent_setup_answers_share_one_app_lookup() -> None:
    fake = Fake()
    await asyncio.gather(
        *(
            github_app.warm(["example-org"], environ=ENV, transport=fake.transport)
            for _ in range(5)
        )
    )
    assert [c for c in fake.calls if c[1] == "/app"] == [("GET", "/app")]


async def test_a_previously_installed_owner_keeps_its_installation_through_an_outage(
    _fresh: Any,
) -> None:
    fake = Fake()
    assert (await token(fake))[0] == "ghs_install_token_1"
    _fresh["now"] += github_app.INSTALL_TTL + 1  # the cached installation and token expire

    def lookup_down(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/installation"):
            return httpx.Response(503)
        return fake(request)

    down = httpx.MockTransport(lookup_down)
    got, reason = await github_app.token_for_owner("example-org", environ=ENV, transport=down)
    assert got == "ghs_install_token_2" and reason == ""
    # A never-installed owner is not kept: it reads as an outage.
    got, reason = await github_app.token_for_owner("never-seen", environ=ENV, transport=down)
    assert got is None and "did not answer" in reason


async def test_the_warm_task_is_held_until_it_finishes() -> None:
    fake = Fake()
    gate = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        await gate.wait()
        return fake(request)

    await github_app.warm(
        ["example-org"], environ=ENV, transport=httpx.MockTransport(slow), wait=0.02
    )
    assert len(github_app._tasks) == 1
    gate.set()
    for _ in range(50):
        await asyncio.sleep(0.01)
        if not github_app._tasks:
            break
    assert github_app._tasks == set()


async def test_warm_fills_the_status_caches_once_and_status_shows_no_secret(_fresh: Any) -> None:
    fake = Fake()
    owners = ["Example-Org", "other-org"]
    before = github_app.status(owners, environ=ENV)
    assert before["installed"] == {"Example-Org": None, "other-org": None}
    await github_app.warm(owners, environ=ENV, transport=fake.transport)
    after = github_app.status(owners, environ=ENV)
    assert after["installed"] == {"Example-Org": True, "other-org": False}
    assert after["installed_on"] == ["Example-Org"]
    assert (after["app_slug"], after["app_name"], after["app_id"]) == (
        "ae-reader",
        "AE Reader",
        "123456",
    )
    assert after["configured"] is True and after["source"] == "env"
    assert "PRIVATE KEY" not in repr(after) and fake.minted == 0
    # Cached: a second probe within fifteen minutes asks GitHub nothing.
    calls = len(fake.calls)
    await github_app.warm(owners, environ=ENV, transport=fake.transport)
    assert len(fake.calls) == calls
    # Past fifteen minutes "not installed" is asked again, so a new install is picked up.
    fake.installs["other-org"] = 88
    _fresh["now"] += github_app.NOT_INSTALLED_TTL + 1
    await github_app.warm(owners, environ=ENV, transport=fake.transport)
    assert github_app.status(owners, environ=ENV)["installed"]["other-org"] is True


async def test_warm_never_raises_and_does_nothing_when_not_configured() -> None:
    fake = Fake()
    await github_app.warm(["example-org"], environ={}, transport=fake.transport)
    assert fake.calls == []
    assert github_app.status(["example-org"], environ={})["configured"] is False

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    await github_app.warm(["example-org"], environ=ENV, transport=httpx.MockTransport(boom))
    assert github_app.status(["example-org"], environ=ENV)["installed"]["example-org"] is None


async def test_warm_stops_waiting_after_its_bound_and_the_cache_fills_later() -> None:
    fake = Fake()
    gate = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        await gate.wait()
        return fake(request)

    await github_app.warm(
        ["example-org"], environ=ENV, transport=httpx.MockTransport(slow), wait=0.05
    )
    assert github_app.status(["example-org"], environ=ENV)["installed"]["example-org"] is None
    gate.set()
    for _ in range(50):
        await asyncio.sleep(0.01)
        if github_app.status(["example-org"], environ=ENV)["installed"]["example-org"]:
            break
    assert github_app.status(["example-org"], environ=ENV)["installed"]["example-org"] is True
