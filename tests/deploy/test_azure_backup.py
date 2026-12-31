"""Exercise opt-in provider setup through the installed OmniGent parser."""

import grp
import importlib.util
import os
import pwd
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from omnigent.onboarding.provider_config import load_providers, provider_credential_env_vars

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "azure_backup", ROOT / "deploy/configure-azure-backup.py"
)
assert SPEC and SPEC.loader
setup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup)


def test_preview_apply_and_repeat_preserve_defaults(tmp_path):
    path = tmp_path / "config.yaml"
    existing = {
        "server": "https://example.com",
        "providers": {
            "primary": {"kind": "subscription", "cli": "codex", "default": True},
            "pi-login": {"kind": "subscription", "cli": "pi", "default": ["pi"]},
        },
    }
    path.write_text(yaml.safe_dump(existing))
    before = path.read_bytes()
    entry = setup.provider_entry("https://example.openai.azure.com/", "gpt-5.4-mini")
    setup.configure(path, entry, apply=False)
    assert path.read_bytes() == before
    setup.configure(path, entry, apply=True)
    after = path.read_bytes()
    setup.configure(path, entry, apply=True)
    assert path.read_bytes() == after
    assert path.stat().st_mode & 0o777 == 0o600
    config = yaml.safe_load(after)
    assert config["server"] == existing["server"]
    assert config["providers"]["primary"] == existing["providers"]["primary"]
    provider = load_providers(config)["azure-backup"]
    assert not provider.default_families
    family = provider.families["openai"]
    assert family.base_url == "https://example.openai.azure.com/openai/v1/"
    assert family.wire_api == "responses"
    assert family.default_model == "gpt-5.4-mini"
    assert "AE_AZURE_OPENAI_BACKUP_KEY" in provider_credential_env_vars(config)
    assert family.api_key_ref == "env:AE_AZURE_OPENAI_BACKUP_KEY"


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://example.openai.azure.com",
        "https://example.com",
        "https://example.openai.azure.com.evil.example",
        # leak-scan: allow=email reason="Synthetic URL credentials test, not a real account"
        "https://user:secret@example.openai.azure.com",
        "https://example.openai.azure.com/?api-key=secret",
        "https://example.openai.azure.com/wrong",
    ],
)
def test_reject_unsafe_endpoints(endpoint):
    with pytest.raises(ValueError):
        setup.provider_entry(endpoint, "gpt-5.4-mini")


@pytest.mark.parametrize(
    "content", ["providers: []\n", "- wrong\n", "providers:\n  azure-backup: {}\n"]
)
def test_refuse_conflicts_without_changing_file(tmp_path, content):
    path = tmp_path / "config.yaml"
    path.write_text(content)
    with pytest.raises(ValueError):
        setup.configure(
            path,
            setup.provider_entry("https://example.openai.azure.com/openai/v1/", "mini"),
            apply=True,
        )
    assert path.read_text() == content


@pytest.mark.parametrize("missing", [False, True])
def test_host_secret_fetch_without_privileged_paths(tmp_path, missing):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake_az = bindir / "az"
    fake_az.write_text(
        "#!/bin/bash\n"
        'if [ "$1 $2" = "account show" ]; then exit 0; fi\n'
        'for a; do case "$prev" in --name) name="$a";; esac; prev="$a"; done\n'
        'case "$name" in azure-openai-backup-*) [ "$FAKE_MISSING" = 1 ] && exit 3;; esac\n'
        'echo "fake-$name"\n'
    )
    fake_az.chmod(0o755)
    # No elevation: install operates on this user's temporary files as this user.
    sudo = bindir / "sudo"
    sudo.write_text('#!/bin/sh\nexec "$@"\n')
    sudo.chmod(0o755)
    envdir = tmp_path / "env"
    envdir.mkdir()
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "AE_SECURE_ENV_DIR": str(envdir),
        "AE_VAULT_NAME": "test-vault",
        "AE_ENV_OWNER": pwd.getpwuid(os.getuid()).pw_name,
        "AE_ENV_GROUP": grp.getgrgid(os.getgid()).gr_name,
        "FAKE_MISSING": "1" if missing else "0",
    }
    script = str(ROOT / "deploy/pull-secrets.sh")
    result = subprocess.run([script], env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    host = (envdir / "omnigent-host.env").read_text()
    assert ("AE_AZURE_OPENAI_BACKUP_KEY=fake-azure-openai-backup-key" in host) is not missing
    assert "AE_AZURE_OPENAI_BACKUP_KEY" not in (envdir / "omnigent-ae.env").read_text()
    assert "fake-azure-openai-backup-key" not in result.stdout + result.stderr
    check = subprocess.run(
        [script, "--check"], env=env, capture_output=True, text=True, timeout=15
    )
    assert check.returncode == 0, check.stdout
    assert "AE_AZURE_OPENAI_BACKUP_KEY (optional)" in check.stdout
    # The second resource's key (2026-12-02) follows the same rules.
    sc_line = "AE_AZURE_OPENAI_BACKUP_SC_KEY=fake-azure-openai-backup-sc-key"
    assert (sc_line in host) is not missing
    assert "AE_AZURE_OPENAI_BACKUP_SC_KEY" not in (envdir / "omnigent-ae.env").read_text()
    assert "fake-azure-openai-backup-sc-key" not in result.stdout + result.stderr
    assert "AE_AZURE_OPENAI_BACKUP_SC_KEY (optional)" in check.stdout


@pytest.mark.parametrize(
    "providers", [{}, {"primary": {"kind": "subscription", "cli": "codex", "default": True}}]
)
def test_refuse_implicit_billable_fallback(tmp_path, providers):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"providers": providers}))
    before = path.read_bytes()
    with pytest.raises(ValueError):
        setup.configure(
            path, setup.provider_entry("https://example.openai.azure.com", "mini"), apply=True
        )
    assert path.read_bytes() == before


SC_KEY = "AE_AZURE_OPENAI_BACKUP_SC_KEY"
BASE = {
    "primary": {"kind": "subscription", "cli": "codex", "default": True},
    "pi-login": {"kind": "subscription", "cli": "pi", "default": ["pi"]},
}


def test_defaults_are_unchanged_by_the_new_flags():
    endpoint = "https://example.openai.azure.com/"
    assert setup.provider_entry(endpoint, "gpt-5.4-mini") == setup.provider_entry(
        endpoint, "gpt-5.4-mini", "AE_AZURE_OPENAI_BACKUP_KEY"
    )
    assert setup.PROVIDER == "azure-backup"


def test_several_providers_share_one_key_beside_the_first(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"providers": BASE}))
    first = setup.provider_entry("https://one.openai.azure.com/", "gpt-5.4-mini")
    setup.configure(path, first, apply=True)
    for name, deployment in (
        ("azure-sol", "gpt-6.1-sol"),
        ("azure-astra", "gpt-6-astra"),
        ("azure-codex", "gpt-5.3-codex"),
    ):
        entry = setup.provider_entry("https://two.openai.azure.com", deployment, SC_KEY)
        setup.configure(path, entry, apply=True, name=name)
        after = path.read_bytes()
        setup.configure(path, entry, apply=True, name=name)
        assert path.read_bytes() == after
    config = yaml.safe_load(path.read_text())
    providers = load_providers(config)
    assert providers["azure-backup"].families["openai"].api_key_ref == (
        "env:AE_AZURE_OPENAI_BACKUP_KEY"
    )
    for name, deployment in (("azure-sol", "gpt-6.1-sol"), ("azure-codex", "gpt-5.3-codex")):
        family = providers[name].families["openai"]
        assert not providers[name].default_families
        assert family.api_key_ref == f"env:{SC_KEY}"
        assert family.default_model == deployment
        assert family.base_url == "https://two.openai.azure.com/openai/v1/"
    assert SC_KEY in provider_credential_env_vars(config)
    assert config["providers"]["primary"] == BASE["primary"]


@pytest.mark.parametrize("name", ["Azure-Sol", "azure_sol", "-sol", "sol-", "a--b", "", "a b"])
def test_refuse_a_bad_provider_name(tmp_path, name):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"providers": BASE}))
    before = path.read_bytes()
    entry = setup.provider_entry("https://example.openai.azure.com", "gpt-6.1-sol", SC_KEY)
    with pytest.raises(ValueError):
        setup.configure(path, entry, apply=True, name=name)
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "key_env",
    [
        "ae_key",
        "1KEY",
        "KEY-X",
        "",
        "KEY X",
        "env:KEY",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "AE_GITHUB_TOKEN",
        "AE_AZURE_",
        "AE_AZURE_key",
    ],
)
def test_refuse_a_bad_key_env(key_env):
    with pytest.raises(ValueError):
        setup.provider_entry("https://example.openai.azure.com", "gpt-6.1-sol", key_env)


def test_refuse_a_custom_name_that_collides(tmp_path):
    path = tmp_path / "config.yaml"
    other = setup.provider_entry("https://example.openai.azure.com", "gpt-6-astra", SC_KEY)
    path.write_text(yaml.safe_dump({"providers": {**BASE, "azure-sol": other}}))
    before = path.read_bytes()
    entry = setup.provider_entry("https://example.openai.azure.com", "gpt-6.1-sol", SC_KEY)
    with pytest.raises(ValueError, match="azure-sol already has different settings"):
        setup.configure(path, entry, apply=True, name="azure-sol")
    assert path.read_bytes() == before


@pytest.mark.parametrize("with_itself", [False, True])
@pytest.mark.parametrize(
    "providers", [{}, {"primary": {"kind": "subscription", "cli": "codex", "default": True}}]
)
def test_refuse_implicit_fallback_for_a_custom_name(tmp_path, providers, with_itself):
    entry = setup.provider_entry("https://example.openai.azure.com", "gpt-6.1-sol", SC_KEY)
    if with_itself:
        # Already installed and nothing else serves openai: it would be the fallback.
        providers = {**providers, "azure-sol": entry}
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"providers": providers}))
    before = path.read_bytes()
    with pytest.raises(ValueError, match="non-backup"):
        setup.configure(path, entry, apply=True, name="azure-sol")
    assert path.read_bytes() == before


def test_cli_writes_the_custom_name_and_key_env(tmp_path, monkeypatch, capsys):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"providers": BASE}))
    argv = [
        "configure-azure-backup.py",
        "--endpoint",
        "https://two.openai.azure.com",
        "--deployment",
        "gpt-6.1-sol",
        "--name",
        "azure-sol",
        "--key-env",
        SC_KEY,
        "--config",
        str(path),
        "--apply",
    ]
    monkeypatch.setattr(sys, "argv", argv)
    setup.main()
    printed = capsys.readouterr().out
    assert '"azure-sol"' in printed and f"env:{SC_KEY}" in printed
    entry = yaml.safe_load(path.read_text())["providers"]["azure-sol"]
    assert entry["default"] is False
    monkeypatch.setattr(sys, "argv", [*argv[:-3], "--name", "Bad_Name", "--config", str(path)])
    with pytest.raises(SystemExit) as stopped:
        setup.main()
    assert stopped.value.code == 1
    refused = capsys.readouterr()
    # Nothing from the existing config is echoed on a refusal.
    assert "codex" not in refused.out + refused.err
