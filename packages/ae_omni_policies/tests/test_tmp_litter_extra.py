"""The box's own /tmp shapes from AE_TMP_LITTER_EXTRA (2026-12-29)."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ae_omni_policies import box_cleanup, box_health_scan
from ae_omni_policies import tmp_litter_extra as extra


def parse(value: str, builtin: tuple[str, ...] = ()) -> list[str]:
    return [e.label for e in extra.extra_shapes(set(builtin), {extra.ENV_NAME: value})]


def test_a_good_list_keeps_its_order_and_labels() -> None:
    value = " acme-kit-bad-:suffix6, acme-kit-:suffix6 ,acme-test-:tempfile8,demo:dbtest,"
    assert parse(value) == ["acme-kit-bad-*", "acme-kit-*", "acme-test-*", "demo<n>-db-test-*"]


def test_each_shape_matches_its_names_only() -> None:
    six, eight, db = extra.extra_shapes(
        set(), {extra.ENV_NAME: "acme-kit-:suffix6,acme-test-:tempfile8,demo:dbtest"}
    )
    assert six.cleanup.match("acme-kit-0AiAe9") and not six.cleanup.match("acme-kit-0AiAe9x")
    assert six.scan.match("acme-kit-photos") and not six.cleanup.match("acme-kit-0AiAe9\n")
    assert eight.cleanup.match("acme-test-a1b2c3d4")
    assert not eight.cleanup.match("acme-test-baseline")
    name = "demo2-db-test-1111787-1795831870065595273-0"
    assert db.cleanup.match(name) and db.scan.match(name)
    assert not db.scan.match("demo2-db-test-notes")


@pytest.mark.parametrize(
    "entry",
    [
        "acme-kit-",
        "acme-kit-:",
        "acme-kit-:other",
        "acme-kit:suffix6",
        "acme-kit:tempfile8",
        "demo-:dbtest",
        "a:dbtest",
        "Acme-:suffix6",
        "1acme-:suffix6",
        "acme.*-:suffix6",
        "acme-:suffix6:extra",
        "a" * 40 + "-:suffix6",
        "a" * 28 + ":dbtest",
    ],
)
def test_a_bad_entry_is_skipped_and_only_counted(
    entry: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        assert parse(f"{entry},good-:suffix6") == ["good-*"]
    assert "skipped 1 " in caplog.text and entry not in caplog.text


def test_a_repeated_or_built_in_label_is_skipped() -> None:
    value = "sec-:suffix6,acme-:suffix6,acme-:tempfile8"
    assert parse(value, builtin=("sec-*",)) == ["acme-*"]


@pytest.mark.parametrize(
    "entry", ["media-kit-:suffix6", "sec-x-:tempfile8", "dfs-:dbtest", "wdbg-prof-:suffix6"]
)
def test_a_prefix_a_built_in_group_counts_is_skipped_in_both_tables(
    entry: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(extra.ENV_NAME, f"{entry},acme-:suffix6")
    with caplog.at_level(logging.WARNING):
        assert [e.label for e in box_health_scan.box_extras()] == ["acme-*"]
    assert "skipped 1 " in caplog.text
    monkeypatch.setattr(box_cleanup, "LITTER_PATTERNS", box_cleanup.litter_patterns())
    monkeypatch.setattr(box_health_scan, "LITTER_GROUPS", box_health_scan.litter_groups())
    cleanup = [label for label, _ in box_cleanup.LITTER_PATTERNS]
    assert cleanup == [label for label, _ in box_health_scan.LITTER_GROUPS][:-1]


def test_a_shadowed_name_counts_and_cleans_under_one_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(extra.ENV_NAME, "media-kit-:suffix6")
    monkeypatch.setattr(box_cleanup, "LITTER_PATTERNS", box_cleanup.litter_patterns())
    monkeypatch.setattr(box_health_scan, "LITTER_GROUPS", box_health_scan.litter_groups())
    assert box_health_scan.group_of("media-kit-0AiAe9") == "media-*"
    assert box_cleanup.litter_group("media-kit-0AiAe9") is None


@pytest.mark.parametrize("preset", [None, "demo-:suffix6"])
def test_a_dry_run_by_hand_reads_the_key_from_host_env(
    preset: str | None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    host_env = tmp_path / "deploy" / "omnigent-ae" / "config" / "host.env"
    host_env.parent.mkdir(parents=True)
    host_env.write_text(
        f'OTHER=1\n# {extra.ENV_NAME}=no-:suffix6\n{extra.ENV_NAME}="acme-:suffix6"\n'
    )
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv(extra.ENV_NAME, preset or "x")  # so the value main sets is undone
    if preset is None:
        monkeypatch.delenv(extra.ENV_NAME)
    monkeypatch.setattr(box_cleanup, "LITTER_PATTERNS", box_cleanup.litter_patterns())
    monkeypatch.setattr(box_health_scan, "LITTER_GROUPS", box_health_scan.litter_groups())
    seen: list[str] = []

    def counts(**_: object) -> dict[str, int]:  # the real one walks /tmp
        seen.extend(label for label, _pattern in box_cleanup.LITTER_PATTERNS)
        return {}

    monkeypatch.setattr(box_cleanup, "dry_run_counts", counts)
    assert box_cleanup.main(["--dry-run"]) == 0
    assert ("acme-*" in seen) is (preset is None)
    assert "acme" not in capsys.readouterr().out


def test_unset_or_empty_means_no_extras(caplog: pytest.LogCaptureFixture) -> None:
    assert extra.extra_shapes(set(), {}) == ()
    assert parse("") == [] and parse(" , ") == []
    assert not caplog.text


def test_the_setting_reaches_all_three_tables_at_import() -> None:
    """A fresh process, as the relay, the sweep and the server start."""
    code = (
        "from ae_omni_policies import box_cleanup, box_health, box_health_scan\n"
        "name = 'acme-kit-0AiAe9'\n"
        "assert box_cleanup.litter_group(name)[0] == 'acme-kit-*'\n"
        "assert box_health_scan.group_of(name) == 'acme-kit-*'\n"
        "assert box_health_scan.group_of('acme-kit-a-review.x') == 'acme-kit-*'\n"
        "assert box_health_scan.LITTER_GROUPS[-1][0] == '*-review.*'\n"
        "assert 'acme-kit-*' in box_health.LITTER_GROUP_NAMES\n"
        "assert 'other-kit-*' not in box_health.LITTER_GROUP_NAMES\n"
    )
    env = {
        **os.environ,
        extra.ENV_NAME: "acme-kit-:suffix6",
        "PYTHONPATH": os.pathsep.join(sys.path),
    }
    subprocess.run([sys.executable, "-c", code], env=env, check=True, timeout=60)
