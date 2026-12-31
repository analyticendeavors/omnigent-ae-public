"""The deploy request's store and the CLI ``deploy/auto-update.sh`` asks (2026-11-27)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from ae_omni_policies import deploy_request
from ae_omni_policies.deploy_request import DeployRequestStore

NOW = 1_795_000_000
TAG = "ae-v0.18.0.371"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv(deploy_request.REQUEST_FILE_ENV, raising=False)
    monkeypatch.delenv(deploy_request.TAKEN_FILE_ENV, raising=False)
    monkeypatch.setattr(deploy_request, "DATA_DIR", Path("/nonexistent-ae-data"))
    deploy_request.reset_store()
    yield
    deploy_request.reset_store()


def _files(tmp_path: Path) -> DeployRequestStore:
    return DeployRequestStore(tmp_path / "request.json", tmp_path / "taken.json")


@pytest.mark.parametrize("persist", [False, True])
def test_take_answers_deploy_once_for_the_named_tag(tmp_path: Path, persist: bool) -> None:
    store = _files(tmp_path) if persist else DeployRequestStore()
    store.write(TAG, "owner", now=NOW)
    assert store.state(now=NOW + 5)[0] == "pending"
    assert store.take(TAG, now=NOW + 5) == "deploy"
    assert store.state(now=NOW + 6)[0] == "taken"
    assert store.take(TAG, now=NOW + 6) == "none", "one request, one answer"


def test_take_for_another_tag_drops_the_request(tmp_path: Path) -> None:
    store = _files(tmp_path)
    store.write(TAG, "owner", now=NOW)
    assert store.take("ae-v0.18.0.372", now=NOW + 5) == "stale"
    assert store.take(TAG, now=NOW + 6) == "none"


# ── the host rule a request carries (review fix 2026-12-04) ─────────────


@pytest.mark.parametrize(
    ("approved", "pass_rule", "answer"),
    [
        ("stays", "restart", "narrower"),
        ("stays", "stays", "deploy"),
        ("restart", "stays", "deploy"),
        ("restart", "restart", "deploy"),
    ],
)
def test_a_stays_request_is_not_taken_by_a_pass_that_restarts_the_host(
    tmp_path: Path, approved: str, pass_rule: str, answer: str
) -> None:
    store = _files(tmp_path)
    store.write(TAG, "owner", now=NOW, host=approved)
    assert store.read().host == approved  # type: ignore[union-attr]
    assert store.take(TAG, now=NOW + 5, host=pass_rule) == answer
    assert store.take(TAG, now=NOW + 6, host="stays") == "none", "a narrower one is dropped"


def test_an_old_request_file_without_the_rule_counts_as_restart(tmp_path: Path) -> None:
    store = _files(tmp_path)
    old = {"version": 1, "id": "abc", "tag": TAG, "at": NOW, "by": "owner"}
    (tmp_path / "request.json").write_text(json.dumps(old))
    assert store.read().host == "restart"  # type: ignore[union-attr]
    assert store.take(TAG, now=NOW + 5, host="restart") == "deploy"


def test_a_request_with_an_unknown_rule_is_no_request(tmp_path: Path) -> None:
    store = _files(tmp_path)
    bad = {"version": 1, "id": "abc", "tag": TAG, "at": NOW, "by": "owner", "host": "maybe"}
    (tmp_path / "request.json").write_text(json.dumps(bad))
    assert store.read() is None
    with pytest.raises(ValueError):
        store.write(TAG, "owner", now=NOW, host="maybe")


def test_the_cli_passes_the_pass_rule_and_defaults_to_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(deploy_request.REQUEST_FILE_ENV, str(tmp_path / "r.json"))
    monkeypatch.setenv(deploy_request.TAKEN_FILE_ENV, str(tmp_path / "t.json"))
    outputs = []
    for argv in (["take", TAG], ["take", TAG, "stays"], ["take", TAG, "bogus"]):
        deploy_request.store().write(TAG, "owner", host="stays")
        assert deploy_request.main(argv) == 0
        outputs.append(capsys.readouterr().out.strip())
    assert outputs == ["narrower", "deploy", "none"]


def test_a_request_older_than_fifteen_minutes_is_not_acted_on(tmp_path: Path) -> None:
    store = _files(tmp_path)
    store.write(TAG, "owner", now=NOW)
    assert store.state(now=NOW + deploy_request.MAX_AGE_S - 1)[0] == "pending"
    assert store.state(now=NOW + deploy_request.MAX_AGE_S)[0] == "expired"
    assert store.take(TAG, now=NOW + deploy_request.MAX_AGE_S) == "none"


def test_a_request_dated_in_the_future_is_not_acted_on(tmp_path: Path) -> None:
    store = _files(tmp_path)
    store.write(TAG, "owner", now=NOW + 3600)
    assert store.state(now=NOW)[0] == "expired"
    assert store.take(TAG, now=NOW) == "none"


def test_a_new_request_after_a_taken_one_is_pending_again(tmp_path: Path) -> None:
    store = _files(tmp_path)
    store.write(TAG, "owner", now=NOW)
    assert store.take(TAG, now=NOW) == "deploy"
    store.write(TAG, "owner", now=NOW + 60)
    assert store.take(TAG, now=NOW + 61) == "deploy"


def test_write_refuses_a_tag_that_is_not_a_release_tag() -> None:
    for bad in ["", "latest", "ae-v1; rm -rf /", "ae-v0.18.0.371\nx", "ae-v" + "1." * 40 + "1"]:
        with pytest.raises(ValueError, match="not a release tag"):
            DeployRequestStore().write(bad, "owner")


def test_a_failed_write_raises_and_keeps_the_earlier_request(tmp_path: Path) -> None:
    store = _files(tmp_path)
    first = store.write(TAG, "owner", now=NOW)
    blocker = tmp_path / "blocked"
    blocker.write_text("a file where a folder must be")
    broken = DeployRequestStore(blocker / "request.json", tmp_path / "taken.json")
    with pytest.raises(deploy_request.RequestSaveError, match="could not write"):
        broken.write(TAG, "owner")
    assert store.read() == first


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        "[]",
        '{"version": 2}',
        '{"version": 1, "id": "../x", "tag": "ae-v0.1", "at": 1, "by": "o"}',
        '{"version": 1, "id": "a", "tag": "$(reboot)", "at": 1, "by": "o"}',
        '{"version": 1, "id": "a", "tag": "ae-v0.1", "at": "now", "by": "o"}',
        '{"version": 1, "id": "a", "tag": "ae-v0.1", "at": true, "by": "o"}',
        '{"version": 1, "id": "a", "tag": "ae-v0.1", "at": 1, "by": " "}',
    ],
)
def test_a_broken_or_hostile_request_file_reads_as_none(tmp_path: Path, text: str) -> None:
    (tmp_path / "request.json").write_text(text, encoding="utf-8")
    store = _files(tmp_path)
    assert store.read() is None and store.state(now=NOW)[0] == "none"
    assert store.take(TAG, now=NOW) == "none"


def test_a_broken_taken_file_does_not_hide_a_pending_request(tmp_path: Path) -> None:
    store = _files(tmp_path)
    store.write(TAG, "owner", now=NOW)
    (tmp_path / "taken.json").write_text("{", encoding="utf-8")
    assert store.state(now=NOW)[0] == "pending"


def test_a_taken_file_that_cannot_be_written_means_no_deploy(tmp_path: Path) -> None:
    request = DeployRequestStore(tmp_path / "request.json", tmp_path / "x" / "taken.json")
    request.write(TAG, "owner", now=NOW)
    (tmp_path / "x").write_text("a file where a folder must be")
    assert request.take(TAG, now=NOW) == "none", "not recorded, so not acted on"


def test_the_cli_prints_one_word_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(deploy_request.REQUEST_FILE_ENV, str(tmp_path / "r.json"))
    monkeypatch.setenv(deploy_request.TAKEN_FILE_ENV, str(tmp_path / "t.json"))
    deploy_request.store().write(TAG, "owner")
    outputs = []
    for argv in (["peek"], ["peek"], ["take", "ae-v0.18.0.9"], ["take", TAG], ["bogus"], []):
        assert deploy_request.main(argv) == 0
        outputs.append(capsys.readouterr().out.strip())
    # peek changes nothing; the first take (another tag) drops the request.
    assert outputs == ["pending", "pending", "stale", "none", "none", "none"]


def test_the_cli_runs_as_a_module_and_a_hostile_tag_is_none(tmp_path: Path) -> None:
    env = {
        **os.environ,
        # The package under test, whichever checkout the installed one points at.
        "PYTHONPATH": str(Path(deploy_request.__file__).parent.parent),
        deploy_request.REQUEST_FILE_ENV: str(tmp_path / "r.json"),
        deploy_request.TAKEN_FILE_ENV: str(tmp_path / "t.json"),
    }

    def run(*args: str) -> str:
        done = subprocess.run(
            [sys.executable, "-m", "ae_omni_policies.deploy_request", *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert done.returncode == 0, done.stderr
        return done.stdout.strip().splitlines()[-1]

    (tmp_path / "r.json").write_text(
        json.dumps(
            {
                "version": 1,
                "id": "abc",
                "tag": TAG,
                "at": int(time.time()),
                "by": "o",
            }
        )
    )
    assert run("peek") == "pending"
    assert run("take", "x; reboot") == "none"
    assert run("take", TAG) == "deploy"
    assert run("peek") == "none"


def test_the_default_paths_follow_the_environment_then_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert deploy_request._path_from(deploy_request.REQUEST_FILE_ENV, "a.json") is None
    monkeypatch.setattr(deploy_request, "DATA_DIR", tmp_path)
    assert (
        deploy_request._path_from(deploy_request.REQUEST_FILE_ENV, "a.json") == tmp_path / "a.json"
    )
    monkeypatch.setenv(deploy_request.REQUEST_FILE_ENV, str(tmp_path / "other.json"))
    assert (
        deploy_request._path_from(deploy_request.REQUEST_FILE_ENV, "a.json")
        == tmp_path / "other.json"
    )


def test_peek_with_an_epoch_prints_pending_only_for_a_newer_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(deploy_request.REQUEST_FILE_ENV, str(tmp_path / "r.json"))
    monkeypatch.setenv(deploy_request.TAKEN_FILE_ENV, str(tmp_path / "t.json"))
    request = deploy_request.store().write(TAG, "owner")
    outputs = []
    for argv in (
        ["peek", str(request.at - 1)],
        ["peek", str(request.at)],
        ["peek", str(request.at + 5)],
        ["peek", "garbage"],
        ["peek", "-1"],
        ["peek", ""],
        ["peek", "1", "2"],
    ):
        assert deploy_request.main(argv) == 0
        outputs.append(capsys.readouterr().out.strip())
    # Older failure: pending. Same second or later failure: none. A bad argument behaves as a
    # bare peek (pending); too many arguments is not a verb at all.
    assert outputs == ["pending", "none", "none", "pending", "pending", "pending", "none"]


def test_a_request_for_the_running_release_is_served_and_not_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(deploy_request.RUNNING_ENV, TAG)
    store = _files(tmp_path)
    request = store.write(TAG, "owner", now=NOW)
    assert store.state(now=NOW) == ("served", request)
    monkeypatch.setenv(deploy_request.RUNNING_ENV, "ae-v0.18.0.1")
    assert store.state(now=NOW)[0] == "pending"
    monkeypatch.setenv(deploy_request.RUNNING_ENV, TAG)
    monkeypatch.setenv(deploy_request.REQUEST_FILE_ENV, str(tmp_path / "request.json"))
    monkeypatch.setenv(deploy_request.TAKEN_FILE_ENV, str(tmp_path / "taken.json"))
    deploy_request.reset_store()
    store = deploy_request.store()
    store.write(TAG, "owner")
    assert deploy_request.main(["peek"]) == 0
    assert capsys.readouterr().out.strip() == "none", "a served request is not asked for"


@pytest.mark.parametrize("which", ["request", "taken"])
def test_a_file_over_the_size_cap_reads_as_none(tmp_path: Path, which: str) -> None:
    store = _files(tmp_path)
    request = store.write(TAG, "owner", now=NOW)
    store._mark_taken(request.id)
    assert store.state(now=NOW)[0] == "taken"
    path = tmp_path / f"{which}.json"
    path.write_text(" " * (deploy_request.MAX_FILE_BYTES + 1) + path.read_text())
    if which == "request":
        assert store.read() is None and store.state(now=NOW)[0] == "none"
    else:
        assert store.taken() is None and store.state(now=NOW)[0] == "pending"
