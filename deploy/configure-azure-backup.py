#!/usr/bin/env python3
"""Preview or install a non-default Azure OpenAI provider on one host.

One provider per deployment; providers on the same Azure resource share its key
(``--key-env``). The defaults install ``azure-backup`` with today's key name.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from omnigent.config import load_global_config, save_global_config
from omnigent.errors import OmnigentError
from omnigent.onboarding.configure_models import build_gateway_provider_entry
from omnigent.onboarding.provider_config import load_providers, surface_default_provider

PROVIDER = "azure-backup"
KEY_ENV = "AE_AZURE_OPENAI_BACKUP_KEY"
NAME_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# Only AE_AZURE_* names: the model-watch relay reads and sends no other variable, so a
# provider can never point it at another host secret.
KEY_ENV_RE = re.compile(r"AE_AZURE_[A-Z0-9_]+")


def provider_entry(endpoint: str, deployment: str, key_env: str = KEY_ENV) -> dict[str, object]:
    url = urlsplit(endpoint)
    if (
        url.scheme != "https"
        or not url.hostname
        or not url.hostname.endswith(".openai.azure.com")
        or url.username
        or url.password
        or url.port not in (None, 443)
        or url.query
        or url.fragment
        or url.path.rstrip("/") not in ("", "/openai/v1")
    ):
        raise ValueError(
            "Use an HTTPS Azure OpenAI resource URL without credentials or query parameters"
        )
    if not deployment.strip() or any(c.isspace() for c in deployment):
        raise ValueError("Supply a deployment name without whitespace")
    if not KEY_ENV_RE.fullmatch(key_env):
        raise ValueError("Supply a key variable named AE_AZURE_ and capitals, digits, underscores")
    entry = build_gateway_provider_entry(
        f"https://{url.hostname}/openai/v1/",
        f"env:{key_env}",
        families=["openai"],
        wire_api="responses",
        models={"openai": deployment},
    )
    entry["default"] = False
    return entry


def configure(path: Path, entry: dict[str, object], *, apply: bool, name: str = PROVIDER) -> None:
    if not NAME_RE.fullmatch(name):
        raise ValueError("Supply a provider name of lowercase letters, digits and dashes")
    config = load_global_config(path)
    if not isinstance(config, dict) or not isinstance(config.get("providers", {}), dict):
        raise ValueError("Existing config and providers must be mappings; nothing was changed")
    providers = config.get("providers", {})
    if name in providers and providers[name] != entry:
        raise ValueError(f"{name} already has different settings; inspect it before changing it")
    # A non-default gateway is still a launch fallback when no default exists.
    # Do not introduce a billable fallback for either surface this gateway serves.
    for surface in ("openai", "pi"):
        primary = surface_default_provider(config, surface)
        if primary is None or primary.name == name:
            raise ValueError(
                f"Set an explicit non-backup {surface} default before installing Azure"
            )
    merged = {**config, "providers": {**providers, name: entry}}
    load_providers(merged)
    if apply:
        temporary = path.with_name(path.name + ".tmp")
        if temporary.exists() or temporary.is_symlink():
            raise ValueError("Config temporary file already exists; inspect it before retrying")
        # The shared writer atomically replaces config. Keep both its temporary
        # file and final file private, including any pre-existing credentials.
        old_umask = os.umask(0o077)
        try:
            save_global_config(
                {"providers": {name: entry}}, deep_merge_keys=("providers",), path=path
            )
        finally:
            os.umask(old_umask)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--deployment", default="gpt-5.4-mini")
    parser.add_argument(
        "--name", default=PROVIDER, help="Provider name: lowercase letters, digits, dashes"
    )
    parser.add_argument(
        "--key-env",
        default=KEY_ENV,
        help="Variable holding this Azure resource's key (one per resource)",
    )
    parser.add_argument(
        "--config", type=Path, required=True, help="Host's existing OmniGent config.yaml"
    )
    parser.add_argument(
        "--apply", action="store_true", help="Write provider; otherwise preview only"
    )
    args = parser.parse_args()
    try:
        entry = provider_entry(args.endpoint, args.deployment, args.key_env)
        configure(args.config, entry, apply=args.apply, name=args.name)
    except (ValueError, OSError, yaml.YAMLError, OmnigentError) as exc:
        # Existing config can contain credentials; do not print parser errors or its contents.
        parser.exit(
            1,
            f"Azure backup configuration failed ({type(exc).__name__}); "
            "inspect config and arguments.\n",
        )
    print(json.dumps({"providers": {args.name: entry}}, indent=2))
    print(
        "Provider installed; existing defaults unchanged."
        if args.apply
        else "Preview only; nothing changed."
    )


if __name__ == "__main__":
    main()
