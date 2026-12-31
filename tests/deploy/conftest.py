"""Markers for tests/deploy.

``docker``: the test runs the docker CLI against a daemon (or needs the docker
compose plugin) at runtime. The CI box runner user has no docker access on
purpose, so the python job deselects these there (``-m "not docker"``) and the
image job runs them on a GitHub-hosted runner
(``-m docker``). On a GitHub-hosted runner nothing is deselected.
"""

from __future__ import annotations

import pytest

# Fixtures in test_host_config_sync.py that start a throwaway container: any test
# using one needs docker too. (test_auto_update.py has an unrelated fixture named box.)
_DOCKER_FIXTURES = frozenset({"host_image", "box", "box_real_claude", "box_no_jq"})
_TEST_TIMEOUT_S = 300


# A parametrize value longer than this gets a short id instead of its spelled-out
# text. On 2026-12-11 a 2 MB string parameter gave one test a 2 MB id; the
# end-of-run "Top tests by peak-RSS delta" table printed it, and the box runner's
# Runner.Worker spent 30 to 60 minutes on that one output line after pytest had
# exited (https://github.com/analyticendeavors/omnigent-ae/pull/845). The same hook
# is in packages/ae_omni_policies/tests/conftest.py; keep the two in step.
_MAX_PARAM_ID_CHARS = 200


def pytest_make_parametrize_id(config: pytest.Config, val: object, argname: str) -> str | None:
    """Name a long ``str`` or ``bytes`` parameter by its length, not its text."""
    if isinstance(val, (str, bytes)) and len(val) > _MAX_PARAM_ID_CHARS:
        return f"{argname}-{len(val)}-chars"
    return None


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "docker: runs docker (or docker compose) at runtime; see tests/deploy/conftest.py",
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        in_sync_tests = item.path.name == "test_host_config_sync.py"
        if in_sync_tests and _DOCKER_FIXTURES & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.docker)
        # No pytest config reaches tests/deploy, so the packages' 300 s cap does not either:
        # a hung test fails here instead of holding a CI runner. Docker tests build images
        # and keep no cap.
        elif item.get_closest_marker("docker") is None:
            item.add_marker(pytest.mark.timeout(_TEST_TIMEOUT_S, method="thread"))


@pytest.fixture(autouse=True)
def _no_installed_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """The deploy scripts use /usr/local/sbin/ae-gate when it exists; tests run the direct path
    unless one points AE_GATE at a fake."""
    monkeypatch.setenv("AE_GATE", "/nonexistent/ae-gate")
