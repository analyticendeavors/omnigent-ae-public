"""Test plumbing for the AE layer.

The suite runs from ``upstream/`` (``just test``), so upstream's own server
fixtures are reused rather than copied: ``tests.conftest`` (``db_uri``, the
environment guardrails) and ``tests.server.conftest`` (``runtime_init``,
``mock_llm``, ``client``, the elicitation resets). Only ``app`` is overridden,
to build the FastAPI app with the AE layer loaded the way ``config/server.yaml``
loads it: ``policy_modules`` and ``debug_router_modules``.

This directory has no ``__init__.py`` on purpose: upstream's fixtures live in a
package named ``tests`` and a second package of that name would shadow it.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

pytest_plugins = ["tests.conftest", "tests.server.conftest"]


# A parametrize value longer than this gets a short id instead of its spelled-out
# text. On 2026-12-11 a 2 MB string parameter gave one test a 2 MB id; the
# end-of-run "Top tests by peak-RSS delta" table printed it, and the box runner's
# Runner.Worker spent 30 to 60 minutes on that one output line after pytest had
# exited (https://github.com/analyticendeavors/omnigent-ae/pull/845). The same hook
# is in tests/deploy/conftest.py; keep the two in step.
_MAX_PARAM_ID_CHARS = 200


def pytest_make_parametrize_id(config: pytest.Config, val: object, argname: str) -> str | None:
    """Name a long ``str`` or ``bytes`` parameter by its length, not its text."""
    if isinstance(val, (str, bytes)) and len(val) > _MAX_PARAM_ID_CHARS:
        return f"{argname}-{len(val)}-chars"
    return None


@pytest.fixture(autouse=True)
def _no_browser_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """``browser_click.install`` sets a process flag; no test's server inherits another's."""
    from ae_omni_policies import browser_click

    monkeypatch.setattr(browser_click, "_installed", False)


@pytest.fixture
def browser_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """A server with the browser check: only a marked answer books a pick."""
    from ae_omni_policies import browser_click

    monkeypatch.setattr(browser_click, "_installed", True)


@pytest.fixture(autouse=True)
def _ae_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Pin the env the AE layer reads, and reset its per-process caches.

    Header auth on a single-user runtime is what ``omnigent server`` sets up on
    a loopback bind: every request without an identity header is ``local``.
    The task-store settings point at a host only respx answers.
    """
    monkeypatch.delenv("AE_AGENT_NAME", raising=False)
    monkeypatch.setenv("OMNIGENT_AUTH_PROVIDER", "header")
    monkeypatch.setenv("OMNIGENT_LOCAL_SINGLE_USER", "1")
    monkeypatch.setenv("AE_TASK_STORE_URL", "https://tasks.test")
    monkeypatch.setenv("AE_CF_ACCESS_CLIENT_ID", "test-client-id.access")
    monkeypatch.setenv("AE_CF_ACCESS_CLIENT_SECRET", "test-client-secret")
    monkeypatch.delenv("AE_SELF_URL", raising=False)
    monkeypatch.setenv("AE_VAULT_NAME", "kv-example-box")
    # create_session reads the calling session from these; a test that wants one sets it.
    monkeypatch.delenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", raising=False)
    monkeypatch.delenv("OMNIGENT_TERMINAL_LAUNCH_SESSION_ID", raising=False)
    # The merge watcher polls GitHub from the app's lifespan; only its own tests run it.
    monkeypatch.setenv("AE_MERGE_WATCH", "0")
    # The auto-archive sweep likewise; only its own tests run it.
    monkeypatch.setenv("AE_AUTO_ARCHIVE", "0")
    # The family cost sweep likewise; its tests build a Sweeper and call it directly.
    monkeypatch.setenv("AE_FAMILY_COST", "0")
    monkeypatch.setenv("AE_DECISION_CALLS_FILE", "")  # memory only: never write a real /data
    monkeypatch.setenv("AE_FAMILY_COST_FILE", "")
    # Expiry alerts run after every vault reading; only their own tests run them.
    monkeypatch.setenv("AE_SECRET_ALERTS", "off")
    monkeypatch.setenv("AE_SECRET_OWNERS_FILE", "")
    monkeypatch.setenv("AE_SECRET_ALERTS_FILE", "")
    # Cost targets keep their rules and alert state in memory; only their own tests use files.
    monkeypatch.setenv("AE_BOX_HEALTH_FILE", "")
    monkeypatch.setenv("AE_BOX_HEALTH_CLEANUP_FILE", "")
    monkeypatch.delenv("AE_BOX_USER_LABELS", raising=False)
    monkeypatch.delenv("AE_BOX_ADMINS", raising=False)
    monkeypatch.setenv("AE_COST_TARGETS_FILE", "")
    # Needs you dismissals stay in memory and the five-minute cleanup loop is off; only
    # test_attention.py runs either.
    monkeypatch.setenv("AE_ATTENTION_DISMISSALS_FILE", "")
    monkeypatch.setenv("AE_ATTENTION_TIDY", "0")
    # Reminders are off and in memory; only test_reminders.py runs them.
    monkeypatch.delenv("AE_REMINDERS", raising=False)
    monkeypatch.setenv("AE_REMINDERS_LOOP", "0")
    monkeypatch.setenv("AE_REMINDERS_FILE", "")
    monkeypatch.setenv("AE_COST_ALERT_STATE_FILE", "")
    # The Social card keeps its state in memory unless a test points the file somewhere.
    monkeypatch.setenv("AE_SOCIAL_FILE", "")
    # The card switches stay in memory, and no private card is opted in (2026-11-07).
    monkeypatch.setenv("AE_ADMIN_CARDS_FILE", "")
    monkeypatch.setenv("AE_GIT_MODE_STATE_FILE", "")  # memory only: never write a real /data
    monkeypatch.setenv("AE_CHAT_PAIRS_FILE", "")
    monkeypatch.delenv("AE_PRIVATE_CARDS", raising=False)
    # One-time wake-ups stay in memory and their loop is off; only test_wakeups.py runs it.
    monkeypatch.setenv("AE_WAKEUPS_STATE_FILE", "")
    monkeypatch.setenv("AE_WAKEUPS", "0")
    # The work clock stays in memory (test_work_check.py).
    monkeypatch.setenv("AE_WORK_STATE_FILE", "")
    # Secret requests are off and in memory unless test_secret_request.py sets them up.
    monkeypatch.setenv("AE_SECRET_REQUESTS_STATE_FILE", "")
    monkeypatch.setenv("AE_SECRET_STORE_SOCKET", str(tmp_path / "no-secret-store" / "s.sock"))
    # Saved GitHub tokens and personal Git lists stay in memory; no key is set unless a test does.
    # The deploy state and the gh counts are this box's own files: never read by a test.
    monkeypatch.setenv("AE_AUTO_UPDATE_STATE", str(tmp_path / "auto-update"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    from ae_omni_policies import gh_calls as _gh_calls
    from ae_omni_policies import github_callers as _github_callers

    _gh_calls.reset()
    _github_callers.reset()
    # The /rate_limit read never reaches GitHub, nor a test's own fake; its tests set their own.
    from ae_omni_policies import github as _github

    monkeypatch.setattr(
        _github, "RATE_TRANSPORT", httpx.MockTransport(lambda _: httpx.Response(404))
    )
    _github._rate_reads.clear()
    monkeypatch.setenv("AE_CARD_SECRETS_FILE", "")
    monkeypatch.setenv("AE_GIT_PERSONAL_FILE", "")
    # No Run prune dispatch log (Run prune is refused without one; its tests point it at
    # tmp_path), no token owner unless a test names one, and the token's login is asked afresh.
    monkeypatch.setenv("AE_ISSUE_ACTIONS_FILE", "")
    monkeypatch.delenv("AE_GITHUB_TOKEN_OWNER", raising=False)
    for name in ("AE_SHORTS_HOSTS", "AE_SHORTS_CHANNELS", "AE_SHORTS_MAX_APPROVED"):
        monkeypatch.delenv(name, raising=False)
    from ae_omni_policies import areas as _areas
    from ae_omni_policies import git_issue_actions as _issue_actions

    _areas.load()
    _issue_actions.reset()
    # An area's own GitHub reads never reach GitHub.
    for area in _areas.registered():
        for module in area.transports:
            monkeypatch.setattr(
                module, "TRANSPORT", httpx.MockTransport(lambda _: httpx.Response(404))
            )
    # The issues Review records live in memory only, a fresh store per test.
    monkeypatch.setenv("AE_ISSUES_REVIEW_FILE", "")
    from ae_omni_policies import issues_review as _issues_review

    _issues_review.reset_store()
    monkeypatch.setattr(_issue_actions, "TRANSPORT", None)
    monkeypatch.setattr(_issue_actions, "READ_BACK_WAIT_S", 0.0)
    monkeypatch.delenv("AE_CARD_SECRETS_KEY", raising=False)
    # Recorded desktop sign-ins stay in memory; test_desktop_signin.py points the file at tmp_path.
    monkeypatch.setenv("AE_DESKTOP_SIGNINS_FILE", "")
    monkeypatch.delenv("AE_DESKTOP_SIGNIN_REAUTH", raising=False)
    # The master chat registry stays in memory: no file env, and no /data folder to find.
    monkeypatch.delenv("AE_MASTER_CHAT_STATE_FILE", raising=False)
    from ae_omni_policies import master_chat as _master_chat

    monkeypatch.setattr(_master_chat, "DATA_DIR", tmp_path / "no-data-folder")
    # The urgent notes' state and the owner's last open stay in memory, and nothing carries over.
    monkeypatch.delenv("AE_MASTER_NOTES_FILE", raising=False)
    monkeypatch.delenv("AE_MASTER_SEEN_FILE", raising=False)
    from ae_omni_policies import master_alerts as _master_alerts
    from ae_omni_policies import master_notes as _master_notes
    from ae_omni_policies import master_seen as _master_seen

    monkeypatch.setattr(_master_notes, "DATA_DIR", tmp_path / "no-data-folder")
    monkeypatch.setattr(_master_seen, "DATA_DIR", tmp_path / "no-data-folder")
    _master_notes._memory.clear()
    _master_seen.reset_store()
    _master_alerts.reset()
    from ae_omni_policies import (
        admin_cards,
        attention_dismissals,
        attention_log,
        auth,
        box_health,
        box_health_cleanup,
        card_secrets,
        chat_pairs,
        cost_targets,
        decision_status,
        desktop_signin,
        git_center,
        git_mode,
        git_personal,
        livestreams,
        look_merge,
        prs,
        router,
        secret_alerts,
        secret_owners,
        secret_request,
        secrets_meta,
        shorts_related,
        slot_cap,
        social,
        social_made,
        taskstore,
        wakeups,
        work_check,
    )

    async def accepted(_request: Any, _user: str) -> bool:
        return True

    # The app-provider check (GET /v1/me) has its own tests in test_auth_gates.py.
    monkeypatch.setattr(auth, "session_check", accepted)
    auth.reset_provider_cache()
    slot_cap.reset_pending_claims()
    taskstore.reset_icon_set()
    taskstore.reset_task_lists()
    # The lot, tag and pull request caches outlive a request (2026-09-26).
    router.reset_lot_cache()
    prs.reset_cache()
    look_merge._head_since.clear()  # a head seen by an earlier test is new to this one
    decision_status.reset()
    secrets_meta.reset_store()
    box_health.reset_store()
    box_health_cleanup.reset_store()
    secret_owners.reset_store()
    secret_alerts.reset_store()
    cost_targets.reset_stores()
    attention_dismissals.reset_store()
    attention_log.reset_store()
    git_center.reset_cache()
    social.reset_store()
    social_made.reset_store()
    for name in (livestreams.TOKEN_ENV, livestreams.GIST_ENV, livestreams.SITE_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(livestreams.FILE_ENV, "")
    livestreams.reset_service()
    # Never the box's real Shorts file: off unless a test names one (2026-12-10).
    monkeypatch.setenv(shorts_related.FILE_ENV, "")
    monkeypatch.setenv(shorts_related.STORE_ENV, "")
    monkeypatch.delenv(shorts_related.CUTOFF_ENV, raising=False)
    shorts_related.reset_service()
    admin_cards.reset_store()
    card_secrets.reset_store()
    git_personal.reset_store()
    desktop_signin.reset_store()
    wakeups.reset_shared()
    work_check.reset()
    secret_request.reset()
    git_mode.reset_shared()
    chat_pairs.reset_shared()
    monkeypatch.setenv(git_mode.POLICY_FILE_ENV, "")  # never the box's installed policy
    # The test pulls' author (test_prs.pull); rule 6's own tests unset or change it.
    monkeypatch.setenv("AE_GIT_MODE_AGENT_LOGINS", "ae-owner")
    router.reset_gate_pull_cache()
    _master_chat.reset_store()
    router.reset_master_chat_view()
    yield
    auth.reset_provider_cache()
    slot_cap.reset_pending_claims()
    taskstore.reset_icon_set()
    taskstore.reset_task_lists()
    router.reset_lot_cache()
    prs.reset_cache()
    secrets_meta.reset_store()
    box_health.reset_store()
    box_health_cleanup.reset_store()
    secret_owners.reset_store()
    secret_alerts.reset_store()
    cost_targets.reset_stores()
    attention_dismissals.reset_store()
    attention_log.reset_store()
    git_center.reset_cache()
    admin_cards.reset_store()
    card_secrets.reset_store()
    git_personal.reset_store()
    desktop_signin.reset_store()
    wakeups.reset_shared()
    work_check.reset()
    secret_request.reset()
    git_mode.reset_shared()
    chat_pairs.reset_shared()
    router.reset_gate_pull_cache()
    _master_chat.reset_store()
    router.reset_master_chat_view()


@pytest.fixture(autouse=True)
def _fresh_press_tasks() -> None:
    """A log write whose loop closed first stays in the set, finished; a later drain spins."""
    from ae_omni_policies import router

    router._PRESS_TASKS.clear()


@pytest.fixture(autouse=True)
def _fresh_permission_store() -> None:
    """The router keeps the first permission store it opens, on that test's database."""
    from ae_omni_policies import router

    router._owner_identity._permissions = None


@pytest.fixture(autouse=True)
def _fresh_admin_answers() -> None:
    """No confirmed admin answer outlives its test (``shared_accounts_routes.admin_state``)."""
    from ae_omni_policies import shared_accounts_routes

    shared_accounts_routes.reset_admin_cache()


@pytest.fixture(autouse=True)
def _fresh_host_presence() -> None:
    """What one test's server saw of the box host is not the next test's (``read_host`` asks)."""
    from ae_omni_policies import host_presence

    host_presence.reset()


@pytest.fixture()
def ae_admins(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """Multi-user header auth with owner@example.com the only admin.

    The admin question is answered from the returned set instead of ``GET /v1/me``
    (``shared_accounts_routes.admin_probe``, which the admin-only routes ask).
    Name the caller with an ``X-Forwarded-Email`` request header.
    """
    from ae_omni_policies import auth, shared_accounts_routes

    monkeypatch.delenv("OMNIGENT_LOCAL_SINGLE_USER")
    auth.reset_provider_cache()
    allowed = {"owner@example.com"}

    shared_accounts_routes.reset_admin_cache()

    async def probe(_request: Any, user: str | None) -> bool:
        return user in allowed

    monkeypatch.setattr(shared_accounts_routes, "admin_probe", probe)
    return allowed


@pytest.fixture()
def ae_stores(runtime_init: None, db_uri: str, tmp_path: Path) -> dict[str, Any]:
    """The stores ``create_app`` takes, built once per test so a test can reach them.

    A copy of what ``tests/server/conftest.py`` ``app`` builds at v0.13.0,
    unchanged through v0.18.0 (re-check when the pin moves), plus the two config keys the AE layer
    needs. ``test_agents.py`` seeds built-in agents through the same stores
    the app serves; ``test_schedules.py`` adds a scheduled-task store.

    :param runtime_init: Upstream fixture: stores initialized, mock LLM patched.
    :param db_uri: SQLite database URI.
    :param tmp_path: Pytest temp directory for artifacts and cache.
    """
    from omnigent.runtime.agent_cache import AgentCache
    from omnigent.stores.agent_store.sqlalchemy_store import SqlAlchemyAgentStore
    from omnigent.stores.artifact_store.local import LocalArtifactStore
    from omnigent.stores.comment_store.sqlalchemy_store import SqlAlchemyCommentStore
    from omnigent.stores.conversation_store.sqlalchemy_store import (
        SqlAlchemyConversationStore,
    )
    from omnigent.stores.file_store.sqlalchemy_store import SqlAlchemyFileStore

    artifact_store = LocalArtifactStore(str(tmp_path / "artifacts"))
    return {
        "agent_store": SqlAlchemyAgentStore(db_uri),
        "file_store": SqlAlchemyFileStore(db_uri),
        "conversation_store": SqlAlchemyConversationStore(db_uri),
        "artifact_store": artifact_store,
        "agent_cache": AgentCache(artifact_store=artifact_store, cache_dir=tmp_path / "cache"),
        "comment_store": SqlAlchemyCommentStore(db_uri),
        "policy_modules": ["ae_omni_policies"],
        "debug_router_modules": ["ae_omni_policies.router"],
    }


@pytest.fixture()
def ae_permissions(ae_admins: set[str]) -> set[str]:
    """Multi-user (:func:`ae_admins`) with upstream's session permissions on.

    A session belongs to the user who created it, so ``GET /v1/sessions/{id}``
    and the ``accessible_by`` listing answer per user, as on a multi-user server.
    """
    return ae_admins


@pytest.fixture()
def app(
    ae_stores: dict[str, Any],
    db_uri: str,
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> FastAPI:
    """The app upstream's ``client`` fixture drives, with the AE layer loaded.

    A test that asks for :func:`ae_permissions` gets the permission store and the
    header auth provider upstream's ``auth_app`` fixture adds.
    """
    from omnigent.server.app import create_app

    from ae_omni_policies import router as router_module

    # The router keeps the first permission store and owners it looks up for the
    # life of the process; each app here has its own database.
    monkeypatch.setattr(router_module._owner_identity, "_permissions", None)
    monkeypatch.setattr(router_module._owner_identity, "_owners", {})
    if "ae_permissions" not in request.fixturenames:
        return create_app(**ae_stores)
    from omnigent.server.auth import UnifiedAuthProvider
    from omnigent.stores.permission_store.sqlalchemy_store import SqlAlchemyPermissionStore

    return create_app(
        **ae_stores,
        permission_store=SqlAlchemyPermissionStore(db_uri),
        auth_provider=UnifiedAuthProvider(source="header"),
    )
