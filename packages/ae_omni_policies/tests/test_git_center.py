"""Admin Center Git repos card (2026-10-24): ``/v1/ae/git`` with GitHub mocked.

Nothing here reaches GitHub: every call goes through ``httpx.MockTransport``.
Owners are made up (contoso, fabrikam, northwind).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
import pytest

from ae_omni_policies import community_issues, git_center, git_issues
from ae_omni_policies.git_center import Settings, in_range, load

TOKEN = "github_pat_never_logged_0123456789"
NOW_ENV = {
    "AE_GIT_REPOS": "contoso/web, Contoso/WEB, fabrikam/api",
    "AE_GITHUB_TOKEN": TOKEN,
}


@pytest.fixture(autouse=True)
def _fresh() -> Any:
    git_center.reset_cache()
    yield
    git_center.reset_cache()


def repo_data(
    *,
    default: str = "main",
    prs: list[dict[str, Any]] | None = None,
    refs: list[dict[str, Any]] | None = None,
    alerts: list[dict[str, Any]] | None = None,
    archived: bool = False,
) -> dict[str, Any]:
    return {
        "defaultBranchRef": {"name": default, "target": {"oid": "abc123"}},
        "pushedAt": "2026-10-24T23:10:00Z",
        "isArchived": archived,
        "pullRequests": {"nodes": prs or []},
        "refs": {"nodes": refs or []},
        "vulnerabilityAlerts": {"nodes": alerts or []},
    }


def pr(
    number: int, title: str = "Bump x", updated: str = "2026-10-24T22:00:00Z"
) -> dict[str, Any]:
    return {
        "number": number,
        "title": title,
        "url": f"https://github.com/contoso/web/pull/{number}",
        "isDraft": False,
        "mergeStateStatus": "CLEAN",
        "author": {"login": "dependabot[bot]"},
        "updatedAt": updated,
        "headRefName": "dependabot/x",
        "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS"}}}]},
    }


def ref(name: str, prs: int = 0, date: str = "2026-07-20T16:10:50Z") -> dict[str, Any]:
    return {
        "name": name,
        "target": {"committedDate": date},
        "associatedPullRequests": {"totalCount": prs},
    }


def alert(
    number: int,
    package: str = "undici",
    *,
    created: str = "2026-10-20T10:00:00Z",
    eco: str = "NPM",
    manifest: str = "worker/package.json",
    rng: str = ">= 7.0.0, < 7.30.1",
    severity: str = "HIGH",
) -> dict[str, Any]:
    return {
        "number": number,
        "createdAt": created,
        "vulnerableManifestPath": manifest,
        "securityVulnerability": {
            "severity": severity,
            "vulnerableVersionRange": rng,
            "firstPatchedVersion": {"identifier": "7.30.1"},
            "package": {"name": package, "ecosystem": eco},
        },
    }


def npm_lock(**versions: str | list[str]) -> str:
    packages: dict[str, Any] = {"": {"name": "root"}}
    for name, value in versions.items():
        name = name.replace("__", "/")
        for i, v in enumerate([value] if isinstance(value, str) else value):
            key = f"node_modules/{name}" if i == 0 else f"node_modules/zz/node_modules/{name}"
            packages[key] = {"version": v}
    return json.dumps({"lockfileVersion": 3, "packages": packages})


class Fake:
    """A tiny GitHub: repos by name, files by (repo, path), compare counts."""

    def __init__(self) -> None:
        self.repos: dict[str, dict[str, Any] | int] = {}
        self.files: dict[tuple[str, str], str | int] = {}
        self.ahead: dict[str, int] = {}
        self.commits: dict[tuple[str, str], str | int] = {}
        self.runs: list[dict[str, Any]] | int = []
        self.calls: list[str] = []
        self.auth: list[str] = []
        self.graphql_errors: dict[str, list[dict[str, Any]]] = {}
        self.graphql_null: set[str] = set()
        # Renamed between the two reads: the name only the issues query is answered with.
        self.renamed: dict[str, str] = {}
        self.compare_queries: list[str] = []
        self.runs_body: Any = None
        # Community searches (2026-12-10): search string to a body, an HTTP status, or absent
        # for an empty answer. Each search is logged as "POST /graphql search <q>".
        self.searches: dict[str, dict[str, Any] | int] = {}
        self.search_variables: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        path = unquote(url.path)
        self.auth.append(request.headers.get("authorization", ""))
        if request.method == "POST" and path == "/graphql":
            payload = json.loads(request.content)
            if payload["query"] == community_issues.SEARCH_QUERY:
                return self.search(payload["variables"])
        self.calls.append(f"{request.method} {path}")
        if request.method == "POST" and path == "/graphql":
            variables = json.loads(request.content)["variables"]
            name = f"{variables['owner']}/{variables['name']}"
            value = self.repos.get(name)
            if isinstance(value, int):
                return httpx.Response(value, json={"message": "nope"})
            query = json.loads(request.content)["query"]
            if value is not None and name in self.renamed and query == git_issues.ISSUES_QUERY:
                value = {**value, "nameWithOwner": self.renamed[name]}
            if value is not None and "nameWithOwner" not in query:
                value = {k: v for k, v in value.items() if k != "nameWithOwner"}
            body: dict[str, Any] = {"data": {"repository": value}}
            if name in self.graphql_null:
                body = {"data": None}
            if name in self.graphql_errors:
                body["errors"] = self.graphql_errors[name]
            return httpx.Response(200, json=body)
        parts = path.split("/")
        if "/contents/" in path:
            repo = "/".join(parts[2:4])
            file_path = path.split("/contents/", 1)[1]
            content = self.files.get((repo, file_path))
            if content is None:
                return httpx.Response(404, json={"message": "Not Found"})
            if isinstance(content, int):
                return httpx.Response(content, json={"message": "no"})
            return httpx.Response(200, text=content)
        if path.endswith("/commits"):
            repo = "/".join(parts[2:4])
            wanted = url.params.get("path", "")
            found = self.commits.get((repo, wanted))
            if found is None:
                return httpx.Response(200, json=[])
            if isinstance(found, int):
                return httpx.Response(found, json={"message": "no"})
            return httpx.Response(200, json=[{"commit": {"committer": {"date": found}}}])
        if "/compare/" in path:
            self.compare_queries.append(url.query.decode())
            spec = path.split("/compare/", 1)[1]
            branch = spec.split("...", 1)[1]
            if branch not in self.ahead:
                return httpx.Response(500, json={"message": "boom"})
            return httpx.Response(200, json={"ahead_by": self.ahead[branch]})
        if "/actions/workflows/" in path:
            if self.runs_body is not None:
                return httpx.Response(200, json=self.runs_body)
            if isinstance(self.runs, int):
                return httpx.Response(self.runs, json={"message": "no"})
            return httpx.Response(200, json={"workflow_runs": self.runs})
        return httpx.Response(404, json={"message": "unexpected"})

    def search(self, variables: dict[str, Any]) -> httpx.Response:
        self.calls.append(f"POST /graphql search {variables['q']}")
        self.search_variables.append(variables)
        found = self.searches.get(variables["q"])
        if isinstance(found, int):
            return httpx.Response(found, json={"message": "nope"})
        if found is None:
            found = search_body([])
        return httpx.Response(200, json=found)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def search_body(
    nodes: list[dict[str, Any]],
    *,
    total: int | None = None,
    repo_open: int | None = None,
    more: bool = False,
) -> dict[str, Any]:
    """A community search answer; the repos' open counts match the search unless told."""
    count = len(nodes) if total is None else total
    opened = count if repo_open is None else repo_open
    repos = {
        "pageInfo": {"hasNextPage": False},
        "nodes": [{"issues": {"totalCount": opened}, "pullRequests": {"totalCount": 0}}],
    }
    return {
        "data": {
            "search": {
                "issueCount": count,
                "pageInfo": {"hasNextPage": more, "endCursor": "c1" if more else None},
                "nodes": nodes,
            },
            "repositoryOwner": {"repositories": repos},
        }
    }


async def run(fake: Fake, env: dict[str, str]) -> dict[str, Any]:
    return await load(Settings(env), transport=fake.transport)


# ── ranges ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("eco", "version", "rng", "expected"),
    [
        ("NPM", "7.30.1", ">= 7.0.0, < 7.30.1", False),
        ("NPM", "7.30.0", ">= 7.0.0, < 7.30.1", True),
        ("NPM", "5.0.0-beta.1", ">= 5.0.0-beta.0, < 7.1.0", True),
        ("NPM", "5.0.0-alpha.9", ">= 5.0.0-beta.0, < 7.1.0", False),
        ("NPM", "7.1.0-rc.1", "< 7.1.0", True),
        ("NPM", "1.2.3", "= 1.2.3", True),
        ("NPM", "2.0.1", "<= 2.0", False),
        ("NPM", "2.0.0", "<= 2.0", True),
        ("NPM", "1.2.10", "> 1.2.9", True),
        ("PIP", "2026.10.19", "< 2026.10.20", True),
        ("PIP", "2026.10.20", "< 2026.10.20", False),
        ("PIP", "2.0.0rc1", "< 2.0.0", True),
        ("NPM", "not-a-version", "< 1.0.0", None),
        ("NPM", "1.0.0", "", None),
    ],
)
def test_in_range(eco: str, version: str, rng: str, expected: bool | None) -> None:
    assert in_range(eco, version, rng) is expected


# ── buckets ───────────────────────────────────────────────────────────────────


async def test_npm_waiting_when_installed_is_patched() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(alerts=[alert(216)])
    fake.files[("contoso/web", "worker/package-lock.json")] = npm_lock(undici="7.30.1")
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    a = out["repos"][0]["alerts"][0]
    assert a["bucket"] == "waiting" and a["installed"] == ["7.30.1"]
    assert a["url"] == "https://github.com/contoso/web/security/dependabot/216"
    assert out["totals"]["alerts_waiting"] == 1 and out["totals"]["alerts_fix"] == 0


async def test_npm_two_copies_one_vulnerable_is_fix() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(alerts=[alert(1)])
    fake.files[("contoso/web", "worker/package-lock.json")] = npm_lock(undici=["7.30.1", "7.10.0"])
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    a = out["repos"][0]["alerts"][0]
    assert a["bucket"] == "fix" and a["installed"] == ["7.10.0", "7.30.1"]


async def test_npm_scoped_package_and_missing_package() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(
        alerts=[alert(1, "@scope/pkg", rng="< 2.0.0"), alert(2, "ghost")]
    )
    fake.files[("contoso/web", "worker/package-lock.json")] = npm_lock(**{"@scope__pkg": "2.1.0"})
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    by = {a["number"]: a for a in out["repos"][0]["alerts"]}
    assert by[1]["bucket"] == "waiting"
    assert by[2]["bucket"] == "fix" and by[2]["installed"] == []


async def test_lockfile_is_read_once_per_path_and_cached_across_loads() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(alerts=[alert(1), alert(2, "other")])
    fake.files[("contoso/web", "worker/package-lock.json")] = npm_lock(
        undici="7.30.1", other="1.0.0"
    )
    env = {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN}
    await run(fake, env)
    await run(fake, env)
    assert sum("/contents/" in c for c in fake.calls) == 1


async def test_pip_pin_and_normalised_name() -> None:
    fake = Fake()
    fake.repos["contoso/svc"] = repo_data(
        alerts=[alert(5, "Some_Pkg", eco="PIP", manifest="requirements.txt", rng="< 2026.10.20")]
    )
    fake.files[("contoso/svc", "requirements.txt")] = (
        "# pins\nsome-pkg[extra]==2026.10.19 ; python_version > '3.8'\nother==1.0\n"
    )
    out = await run(fake, {"AE_GIT_REPOS": "contoso/svc", "AE_GITHUB_TOKEN": TOKEN})
    a = out["repos"][0]["alerts"][0]
    assert a["bucket"] == "fix" and a["installed"] == ["2026.10.19"]


@pytest.mark.parametrize(
    ("eco", "manifest"),
    [
        ("NPM", "yarn.lock"),
        ("NPM", "pnpm-lock.yaml"),
        ("PIP", "Pipfile.lock"),
        ("RUBYGEMS", "Gemfile.lock"),
    ],
)
async def test_unknown_lockfile_is_fix(eco: str, manifest: str) -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(alerts=[alert(1, eco=eco, manifest=manifest)])
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    a = out["repos"][0]["alerts"][0]
    assert a["bucket"] == "fix" and a["installed"] == []
    assert not any("/contents/" in c for c in fake.calls)


@pytest.mark.parametrize("content", ["{not json", json.dumps({"lockfileVersion": 1}), 500, None])
async def test_unreadable_lockfile_is_fix(content: str | int | None) -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(alerts=[alert(1)])
    if content is not None:
        fake.files[("contoso/web", "worker/package-lock.json")] = content
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    assert out["repos"][0]["alerts"][0]["bucket"] == "fix"
    assert out["repos"][0]["error"] is None


async def test_oversize_lockfile_is_fix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(git_center, "MAX_LOCKFILE_BYTES", 10)
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(alerts=[alert(1)])
    fake.files[("contoso/web", "worker/package-lock.json")] = npm_lock(undici="7.30.1")
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    assert out["repos"][0]["alerts"][0]["bucket"] == "fix"


async def test_alerts_sorted_by_severity_then_package() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(
        alerts=[
            alert(1, "zeta", severity="LOW", manifest="yarn.lock"),
            alert(2, "beta", severity="CRITICAL", manifest="yarn.lock"),
            alert(3, "alpha", severity="HIGH", manifest="yarn.lock"),
            alert(4, "aardvark", severity="HIGH", manifest="yarn.lock"),
        ]
    )
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    assert [a["number"] for a in out["repos"][0]["alerts"]] == [2, 4, 3, 1]


# ── branches ──────────────────────────────────────────────────────────────────


async def test_branch_filtering_and_ahead() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(
        refs=[
            ref("main"),
            ref("dev"),
            ref("merged-already", prs=1),
            ref("closed-unmerged", prs=0, date="2026-07-01T00:00:00Z"),
            ref("feat/x", date="2026-08-01T00:00:00Z"),
            ref("nocompare", date="2026-09-01T00:00:00Z"),
        ]
    )
    fake.ahead = {"feat/x": 61, "closed-unmerged": 2}
    fake.files[("contoso/automation", "sweep.json")] = json.dumps(
        {"repos": ["contoso/web"], "catchUpBranches": ["dev"]}
    )
    fake.runs = []
    env = {"AE_GIT_SWEEP_CONFIG": "contoso/automation:sweep.json", "AE_GITHUB_TOKEN": TOKEN}
    out = await run(fake, env)
    branches = out["repos"][0]["branches"]
    assert [b["name"] for b in branches] == ["closed-unmerged", "feat/x", "nocompare"]
    assert [b["ahead"] for b in branches] == [2, 61, None]
    assert branches[1]["url"] == "https://github.com/contoso/web/tree/feat/x"
    assert out["totals"]["branches"] == 3


async def test_long_branch_name_is_cut_only_for_display() -> None:
    long = "feature/" + "b" * 142
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(refs=[ref(long)])
    fake.ahead = {long: 7}
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    branch = out["repos"][0]["branches"][0]
    assert len(branch["name"]) == 120 and branch["name"].endswith("…")
    assert branch["url"] == f"https://github.com/contoso/web/tree/{long}"
    assert branch["ahead"] == 7
    assert "_full_name" not in branch


async def test_null_merge_state_becomes_unknown() -> None:
    fake = Fake()
    node = pr(1)
    node["mergeStateStatus"] = None
    fake.repos["contoso/web"] = repo_data(prs=[node])
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    assert out["repos"][0]["prs"][0]["merge_state"] == "UNKNOWN"


async def test_transient_lockfile_error_is_not_cached() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(alerts=[alert(1)])
    env = {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN}
    fake.files[("contoso/web", "worker/package-lock.json")] = 403
    first = await run(fake, env)
    assert first["repos"][0]["alerts"][0]["bucket"] == "fix"
    fake.files[("contoso/web", "worker/package-lock.json")] = npm_lock(undici="7.30.1")
    second = await run(fake, env)
    assert second["repos"][0]["alerts"][0]["bucket"] == "waiting"
    assert sum("/contents/" in c for c in fake.calls) == 2


async def test_not_found_lockfile_is_cached() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(alerts=[alert(1)])
    env = {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN}
    await run(fake, env)
    await run(fake, env)
    assert sum("/contents/" in c for c in fake.calls) == 1


# ── repos, accounts, tokens ───────────────────────────────────────────────────


async def test_view_only_is_shown_but_not_counted() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(prs=[pr(1)])
    fake.repos["northwind/lib"] = repo_data(prs=[pr(2), pr(3)], refs=[ref("old")])
    fake.ahead = {"old": 1}
    env = {
        "AE_GIT_REPOS": "contoso/web",
        "AE_GIT_VIEW_ONLY": "northwind/lib",
        "AE_GITHUB_TOKEN": TOKEN,
    }
    out = await run(fake, env)
    assert [r["repo"] for r in out["repos"]] == ["contoso/web", "northwind/lib"]
    assert out["repos"][1]["view_only"] is True
    assert out["totals"] == {
        "repos": 1,
        "prs": 1,
        "prs_ready": 1,
        "alerts_fix": 0,
        "alerts_waiting": 0,
        "branches": 0,
        "branches_kept": 0,
        "repo_errors": 0,
    }


async def test_dedupe_case_insensitive_and_archived_skipped() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    fake.repos["fabrikam/api"] = repo_data(archived=True)
    out = await run(fake, NOW_ENV)
    assert [r["repo"] for r in out["repos"]] == ["contoso/web"]
    # One repo query per repo, then one community search per watched account (2026-12-10).
    assert sum(c == "POST /graphql" for c in fake.calls) == 2
    assert sum(c.startswith("POST /graphql search ") for c in fake.calls) == 2


async def test_missing_token_means_not_connected_and_no_calls() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(prs=[pr(1)])
    env = {"AE_GIT_REPOS": "contoso/web,fabrikam-labs/api", "AE_GIT_TOKEN_CONTOSO": TOKEN}
    out = await run(fake, env)
    accounts = {a["owner"]: a for a in out["accounts"]}
    assert accounts["contoso"]["connected"] is True and accounts["contoso"]["repos"] == 1
    fab = accounts["fabrikam-labs"]
    assert fab["connected"] is False and "AE_GIT_TOKEN_FABRIKAM_LABS" in fab["note"]
    bad = next(r for r in out["repos"] if r["repo"] == "fabrikam-labs/api")
    assert bad["error"] == fab["note"] and bad["prs"] == []
    assert all("fabrikam" not in c for c in fake.calls)
    assert out["totals"]["repo_errors"] == 1


async def test_owner_token_wins_over_fallback() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    await run(
        fake,
        {"AE_GIT_REPOS": "contoso/web", "AE_GIT_TOKEN_CONTOSO": "own", "AE_GITHUB_TOKEN": "fb"},
    )
    assert set(fake.auth) == {"Bearer own"}


async def test_one_repo_failing_leaves_the_others() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(prs=[pr(1)])
    fake.repos["fabrikam/api"] = 401
    out = await run(fake, NOW_ENV)
    web = next(r for r in out["repos"] if r["repo"] == "contoso/web")
    api = next(r for r in out["repos"] if r["repo"] == "fabrikam/api")
    assert len(web["prs"]) == 1 and web["error"] is None
    assert "401" in api["error"] and "AE_GIT_TOKEN_FABRIKAM" in api["error"]
    assert out["totals"]["repo_errors"] == 1
    assert TOKEN not in json.dumps(git_center.wire(out))


async def test_alert_permission_error_names_the_fix() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    fake.graphql_errors["contoso/web"] = [
        {"type": "FORBIDDEN", "path": ["repository", "vulnerabilityAlerts"], "message": "x"}
    ]
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    assert "Dependabot alerts" in out["repos"][0]["error"]


async def test_repo_sort_order() -> None:
    fake = Fake()
    fake.repos["contoso/quiet"] = repo_data()
    fake.repos["contoso/busy"] = repo_data(prs=[pr(1), pr(2)])
    fake.repos["contoso/mid"] = repo_data(prs=[pr(3)])
    fake.repos["contoso/viewonly"] = repo_data(prs=[pr(4)])
    env = {
        "AE_GIT_REPOS": "contoso/quiet,contoso/busy,contoso/mid",
        "AE_GIT_VIEW_ONLY": "contoso/viewonly",
        "AE_GITHUB_TOKEN": TOKEN,
    }
    out = await run(fake, env)
    assert [r["repo"] for r in out["repos"]] == [
        "contoso/busy",
        "contoso/mid",
        "contoso/quiet",
        "contoso/viewonly",
    ]


# ── sweep and configuration ───────────────────────────────────────────────────


async def test_sweep_runs_and_config_repos() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    fake.files[("contoso/automation", "cfg/sweep.json")] = json.dumps({"repos": ["contoso/web"]})
    fake.runs = [
        {
            "id": 9,
            "html_url": "https://github.com/contoso/automation/actions/runs/9",
            "created_at": "2026-10-24T20:54:00Z",
            "status": "completed",
            "conclusion": "success",
        }
    ]
    env = {"AE_GIT_SWEEP_CONFIG": "contoso/automation:cfg/sweep.json", "AE_GITHUB_TOKEN": TOKEN}
    out = await run(fake, env)
    assert out["configured"] is True and out["error"] is None
    assert out["sweep"]["url"].endswith(
        "/contoso/automation/actions/workflows/dependency-sweep.yml"
    )
    assert out["sweep"]["runs"][0]["conclusion"] == "success" and out["sweep"]["error"] is None
    assert [r["repo"] for r in out["repos"]] == ["contoso/web"]


async def test_sweep_runs_unreadable_sets_error() -> None:
    fake = Fake()
    fake.files[("contoso/automation", "s.json")] = json.dumps({"repos": []})
    fake.runs = 403
    env = {"AE_GIT_SWEEP_CONFIG": "contoso/automation:s.json", "AE_GITHUB_TOKEN": TOKEN}
    out = await run(fake, env)
    assert out["sweep"]["runs"] == [] and "403" in out["sweep"]["error"]


async def test_bad_sweep_config_still_loads_listed_repos() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    env = {
        "AE_GIT_SWEEP_CONFIG": "contoso/automation:missing.json",
        "AE_GIT_REPOS": "contoso/web",
        "AE_GITHUB_TOKEN": TOKEN,
    }
    out = await run(fake, env)
    assert "404" in out["error"] and len(out["repos"]) == 1


async def test_not_configured_gives_setup_sentence() -> None:
    out = await load(Settings({}))
    assert out["configured"] is False and out["sweep"] is None
    assert out["accounts"] == [] and out["repos"] == []
    assert "AE_GIT_SWEEP_CONFIG" in out["setup"] and "AE_GIT_REPOS" in out["setup"]


def test_enterprise_graphql_url() -> None:
    assert Settings({}).graphql_url == "https://api.github.com/graphql"
    ghe = Settings({"AE_GITHUB_API_URL": "https://git.contoso.test/api/v3/"})
    assert ghe.graphql_url == "https://git.contoso.test/api/graphql"


# ── size ──────────────────────────────────────────────────────────────────────


async def test_worst_case_stays_under_the_bridge_limit() -> None:
    fake = Fake()
    names = [f"contoso/service-{i:02d}" for i in range(40)]
    long = "T" * 400
    for n, name in enumerate(names):
        fake.repos[name] = repo_data(
            prs=[pr(i + 1, long) for i in range(10)],
            refs=[
                ref(f"feature/{'b' * 60}-{i}", date=f"2026-0{1 + i % 9}-01T00:00:00Z")
                for i in range(20)
            ],
            alerts=[
                alert(
                    i + 1,
                    "p" * 100 + str(i),
                    manifest="m/" * 80 + "yarn.lock",
                    rng=">= 1.0.0, < 2.0.0 " * 20,
                )
                for i in range(30)
            ],
        )
    fake.ahead = {f"feature/{'b' * 60}-{i}": i for i in range(20)}
    full = await run(fake, {"AE_GIT_REPOS": ",".join(names), "AE_GITHUB_TOKEN": TOKEN})
    assert "list_cut" not in full  # the held answer is whole
    out = git_center.page(full)
    text = json.dumps(git_center.wire(out), ensure_ascii=False, separators=(",", ":"))
    assert len(text) < 30_000
    assert out["totals"]["prs"] == 400 and out["totals"]["alerts_fix"] == 1200
    assert out["list_cut"] is True
    assert all(len(p["title"]) <= 120 for r in out["repos"] for p in r["prs"])
    # Default JSONResponse (spaced separators) is still under the 32,768 limit.
    assert len(json.dumps(git_center.wire(out), ensure_ascii=False)) < 32_768


async def _big_answer(branches: int = 60) -> dict[str, Any]:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(
        prs=[pr(i + 1, "T" * 300) for i in range(60)],
        refs=[
            ref(f"feature/{'b' * 60}-{i}", date=f"2026-0{1 + i % 9}-01T00:00:00Z")
            for i in range(branches)
        ],
        alerts=[
            alert(i + 1, "p" * 80 + str(i), manifest="m/" * 60 + "yarn.lock") for i in range(130)
        ],
    )
    return await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})


async def test_the_held_answer_is_whole_and_the_needs_list_reads_all_of_it() -> None:
    full = await _big_answer()
    assert "list_cut" not in full
    repo = full["repos"][0]
    assert (len(repo["prs"]), len(repo["alerts"]), len(repo["branches"])) == (60, 130, 60)
    items = git_center.needs(full, 1_800_000_000.0)
    fix = next(i for i in items if i["kind"] == "alerts-fix")
    assert fix["title"].startswith("130 Dependabot alerts: ")
    assert any(i["kind"] == "branch" for i in items)
    assert all(s["ok"] for s in git_center.scope_ids(full))
    assert not any("_full_" in k for a in repo["alerts"] for k in a)


async def test_page_cuts_a_copy_and_leaves_the_held_answer_alone() -> None:
    full = await _big_answer()
    before = json.dumps(full, sort_keys=True)
    paged = git_center.page(full)
    assert json.dumps(full, sort_keys=True) == before
    assert paged["list_cut"] is True and paged["totals"] == full["totals"]
    assert git_center._size(paged) <= git_center.SIZE_BUDGET
    assert len(paged["repos"][0]["alerts"]) < 130
    assert "_facts" not in paged["repos"][0]
    assert git_center.page(full) is paged  # memoized on the same read
    # A last-good copy (new dict, same repos) hits the memo; a new read does not.
    assert git_center.page({**full, "error": None}) is paged
    other = await _big_answer()
    assert git_center.page(other) is not paged
    # A paged answer, if one ever reached the Needs you list, stays unclean.
    repo_scopes = [s["ok"] for s in git_center.scope_ids(paged) if s["id"].startswith("git:repo:")]
    assert repo_scopes == [False]


async def test_page_matches_the_old_cut_for_a_plain_load() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(prs=[pr(i + 1) for i in range(60)])
    full = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    paged = git_center.page(full)
    assert paged["list_cut"] is True
    assert [p["number"] for p in paged["repos"][0]["prs"]] == [
        p["number"] for p in full["repos"][0]["prs"]
    ][: git_center.MAX_PRS]
    assert paged["totals"]["prs"] == 60
    small = git_center.page(await run(Fake(), {"AE_GIT_REPOS": "", "AE_GITHUB_TOKEN": TOKEN}))
    assert "list_cut" not in small


async def test_branch_comparisons_are_bounded_and_the_repo_goes_unclean() -> None:
    fake = Fake()
    count = git_center.MAX_FILL_AHEAD + 20
    fake.repos["contoso/web"] = repo_data(
        refs=[
            ref(f"old/{i:03d}", date=f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z")
            for i in range(count)
        ]
    )
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    assert sum("/compare/" in c for c in fake.calls) == git_center.MAX_FILL_AHEAD
    assert len(out["repos"][0]["branches"]) == count
    repo_scopes = [s["ok"] for s in git_center.scope_ids(out) if s["id"].startswith("git:repo:")]
    assert repo_scopes == [False]


def _old_refs(prefix: str, n: int, date: str = "2026-01-01T00:00:00Z") -> list[dict[str, Any]]:
    return [ref(f"{prefix}/{i:03d}", date=date) for i in range(n)]


async def test_the_compare_budget_is_spent_across_repos_and_the_tail_goes_unclean() -> None:
    fake = Fake()
    for name in ("contoso/a", "contoso/b", "contoso/c"):
        fake.repos[name] = repo_data(refs=_old_refs("old", 60))
    env = {"AE_GIT_REPOS": "contoso/a,contoso/b,contoso/c", "AE_GITHUB_TOKEN": TOKEN}
    out = await run(fake, env)
    per_repo = {
        r: sum(f"/repos/{r}/compare/" in c for c in fake.calls)
        for r in ("contoso/a", "contoso/b", "contoso/c")
    }
    assert sum(per_repo.values()) == git_center.MAX_FILL_AHEAD
    assert sorted(per_repo.values()) == [0, 40, 60]
    marked = {r["repo"]: bool(r["_facts"].get("truncated")) for r in out["repos"]}
    assert sum(marked.values()) == 2  # the repo that got 40 and the one that got 0
    assert all(marked[name] for name in per_repo if per_repo[name] < 60)


async def test_a_counted_repo_gets_its_compares_before_a_view_only_repo_gets_any() -> None:
    """Rows sort view-only last and the budget loop walks that order (2026-11-04, Part B1)."""
    fake = Fake()
    fake.repos["contoso/a"] = repo_data(refs=_old_refs("old", 70))
    fake.repos["northwind/lib"] = repo_data(refs=_old_refs("view", 60))
    env = {
        "AE_GIT_REPOS": "contoso/a",
        "AE_GIT_VIEW_ONLY": "northwind/lib",
        "AE_GITHUB_TOKEN": TOKEN,
    }
    await run(fake, env)
    counted = sum("/repos/contoso/a/compare/" in c for c in fake.calls)
    viewing = sum("/repos/northwind/lib/compare/" in c for c in fake.calls)
    assert (counted, viewing) == (70, git_center.MAX_FILL_AHEAD - 70)
    # A counted repo that wants more than the whole budget leaves a view-only repo none.
    fake = Fake()
    fake.repos["contoso/a"] = repo_data(refs=_old_refs("old", git_center.MAX_FILL_AHEAD + 5))
    fake.repos["northwind/lib"] = repo_data(refs=_old_refs("view", 60))
    await run(fake, env)
    assert sum("/repos/contoso/a/compare/" in c for c in fake.calls) == git_center.MAX_FILL_AHEAD
    assert not any("/repos/northwind/lib/compare/" in c for c in fake.calls)


async def test_a_failed_compare_changes_only_the_branch_title_not_its_id_or_fingerprint() -> None:
    """``ahead`` is ``None`` after a failed compare; the item keeps its id and state (Part B2)."""
    env = {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN}
    when = datetime(2026, 11, 3, tzinfo=UTC)
    answers = []
    for ahead in ({}, {"old/000": 4}):
        fake = Fake()
        fake.repos["contoso/web"] = repo_data(refs=_old_refs("old", 1))
        fake.ahead = ahead
        out = await load(Settings(env), transport=fake.transport, now=when)
        answers.append(out)
    failed, counted = (
        next(r for r in git_center.needs(out, when.timestamp()) if r["kind"] == "branch")
        for out in answers
    )
    assert answers[0]["repos"][0]["branches"][0]["ahead"] is None
    assert answers[1]["repos"][0]["branches"][0]["ahead"] == 4
    assert failed["id"] == counted["id"] == "git:branch:contoso/web:old/000"
    assert failed["state"] == counted["state"]
    assert set(failed["state"]) == {"repo", "branch", "sha"}
    assert failed["title"] == "old/000, no PR"
    assert counted["title"] == "old/000 has 4 commits and no PR"


async def test_young_and_kept_branches_cost_no_compare() -> None:
    fake = Fake()
    young = _old_refs("young", 5, date="2026-11-03T00:00:00Z")
    fake.repos["contoso/web"] = repo_data(refs=[*young, *_old_refs("keep", 5)])
    env = {
        "AE_GIT_REPOS": "contoso/web",
        "AE_GITHUB_TOKEN": TOKEN,
        "AE_GIT_KEEP_BRANCHES": ",".join(f"contoso/web:keep/{i:03d}" for i in range(5)),
    }
    out = await load(
        Settings(env), transport=fake.transport, now=datetime(2026, 11, 4, tzinfo=UTC)
    )
    assert not any("/compare/" in c for c in fake.calls)
    assert not out["repos"][0]["_facts"].get("truncated")
    # With the keep list gone, only the old ones are compared; the young ones still are not.
    fake.calls.clear()
    git_center.reset_cache()
    env.pop("AE_GIT_KEEP_BRANCHES")
    await load(Settings(env), transport=fake.transport, now=datetime(2026, 11, 4, tzinfo=UTC))
    assert sum("/compare/" in c for c in fake.calls) == 5


def test_size_counts_utf16_units() -> None:
    assert git_center._size({"t": "\U0001f600"}) == len('{"t":"xx"}')
    assert git_center._size({"t": "abc"}) == len('{"t":"abc"}')


async def test_emoji_titles_are_fitted_by_utf16_units() -> None:
    fake = Fake()
    names = [f"contoso/service-{i:02d}" for i in range(20)]
    for name in names:
        fake.repos[name] = repo_data(
            prs=[pr(i + 1, "\U0001f600" * 120) for i in range(10)],
            alerts=[
                alert(i + 1, "\U0001f600" * 100 + str(i), manifest="yarn.lock") for i in range(10)
            ],
        )
    out = git_center.page(
        await run(fake, {"AE_GIT_REPOS": ",".join(names), "AE_GITHUB_TOKEN": TOKEN})
    )
    text = json.dumps(git_center.wire(out), ensure_ascii=False, separators=(",", ":"))
    assert len(text.encode("utf-16-le")) // 2 < 30_000
    assert out["list_cut"] is True


# ── route ─────────────────────────────────────────────────────────────────────


async def test_git_route_is_admin_only(client: httpx.AsyncClient, ae_admins: set[str]) -> None:
    refused = await client.get(
        "/v1/ae/git", headers={"X-Forwarded-Email": "nobody@contoso.example"}
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["code"] == "admin_only"
    allowed = await client.get("/v1/ae/git", headers={"X-Forwarded-Email": "owner@example.com"})
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["configured"] is False


async def test_git_route_serves_cached_and_fresh(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AE_GIT_REPOS", "contoso/web")
    monkeypatch.setenv("AE_GITHUB_TOKEN", TOKEN)
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(prs=[pr(1)])
    real: Callable[..., Any] = git_center.load

    async def with_fake(settings: Settings | None = None, **kw: Any) -> dict[str, Any]:
        return await real(settings, transport=fake.transport, **kw)

    monkeypatch.setattr(git_center, "load", with_fake)
    first = (await client.get("/v1/ae/git")).json()
    assert first["totals"]["prs"] == 1
    fake.repos["contoso/web"] = repo_data(prs=[pr(1), pr(2)])
    assert (await client.get("/v1/ae/git")).json()["totals"]["prs"] == 1
    assert (await client.get("/v1/ae/git?fresh=true")).json()["totals"]["prs"] == 2


# ── the cached read keeps the last good answer ────────────────────────────────


def _wire(monkeypatch: pytest.MonkeyPatch, fake: Fake) -> None:
    monkeypatch.setenv("AE_GIT_REPOS", "contoso/web, fabrikam/api")
    monkeypatch.setenv("AE_GITHUB_TOKEN", TOKEN)
    real: Callable[..., Any] = git_center.load

    async def with_fake(settings: Settings | None = None, **kw: Any) -> dict[str, Any]:
        return await real(settings, transport=fake.transport, **kw)

    monkeypatch.setattr(git_center, "load", with_fake)


async def test_all_repos_failing_keeps_the_last_good_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(prs=[pr(1)])
    fake.repos["fabrikam/api"] = repo_data()
    _wire(monkeypatch, fake)
    good = await git_center.overview()
    assert good["error"] is None and len(good["repos"]) == 2
    fake.repos["contoso/web"] = 500
    fake.repos["fabrikam/api"] = 500
    again = await git_center.overview(fresh=True)
    assert [r["repo"] for r in again["repos"]] == ["contoso/web", "fabrikam/api"]
    assert again["totals"]["prs"] == 1
    assert again["error"].startswith("Showing the last good read from ")
    assert "failed for every repo" in again["error"]
    # The cached copy is not edited: a later good load clears the note.
    fake.repos["contoso/web"] = repo_data(prs=[pr(1), pr(2)])
    fake.repos["fabrikam/api"] = repo_data()
    healed = await git_center.overview(fresh=True)
    assert healed["error"] is None and healed["totals"]["prs"] == 2


async def test_partial_failure_still_returns_normally(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(prs=[pr(1)])
    fake.repos["fabrikam/api"] = 500
    _wire(monkeypatch, fake)
    out = await git_center.overview()
    assert out["error"] is None
    assert out["totals"]["repo_errors"] == 1 and out["totals"]["prs"] == 1


async def test_first_load_all_failing_returns_the_repo_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = Fake()
    fake.repos["contoso/web"] = 500
    fake.repos["fabrikam/api"] = 500
    _wire(monkeypatch, fake)
    out = await git_center.overview()
    assert out["error"] and all(r["error"] for r in out["repos"])


# ── waiting_since, kept branches, failed-answer memory (round 2, 2026-10-24) ──


async def _waiting(created: str, committed: str | int | None) -> dict[str, Any]:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(alerts=[alert(1, created=created)])
    fake.files[("contoso/web", "worker/package-lock.json")] = npm_lock(undici="7.30.1")
    if committed is not None:
        fake.commits[("contoso/web", "worker/package-lock.json")] = committed
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    return out["repos"][0]["alerts"][0]


async def test_waiting_since_is_the_later_lockfile_commit() -> None:
    a = await _waiting("2026-10-20T10:00:00Z", "2026-10-22T08:00:00Z")
    assert a["created_at"] == "2026-10-20T10:00:00Z"
    assert a["waiting_since"] == "2026-10-22T08:00:00Z"


async def test_waiting_since_is_the_alert_date_when_newer_than_the_commit() -> None:
    a = await _waiting("2026-10-23T10:00:00Z", "2026-10-22T08:00:00Z")
    assert a["waiting_since"] == "2026-10-23T10:00:00Z"


@pytest.mark.parametrize("committed", [None, 500])
async def test_waiting_since_is_null_when_the_commit_is_unreadable(committed: int | None) -> None:
    a = await _waiting("2026-10-20T10:00:00Z", committed)
    assert a["bucket"] == "waiting" and a["waiting_since"] is None
    assert a["created_at"] == "2026-10-20T10:00:00Z"


async def test_fix_alerts_have_no_waiting_since_and_commits_read_once_per_lockfile() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(
        alerts=[alert(1), alert(2, "x"), alert(3, "undici", manifest="api/package.json")]
    )
    fake.files[("contoso/web", "worker/package-lock.json")] = npm_lock(undici="7.30.1", x="1.0.0")
    fake.files[("contoso/web", "api/package-lock.json")] = npm_lock(undici="7.0.0")
    fake.commits[("contoso/web", "worker/package-lock.json")] = "2026-10-22T08:00:00Z"
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    by = {a["number"]: a for a in out["repos"][0]["alerts"]}
    assert by[3]["bucket"] == "fix" and by[3]["waiting_since"] is None
    assert by[1]["waiting_since"] == by[2]["waiting_since"] == "2026-10-22T08:00:00Z"
    assert sum(1 for c in fake.calls if c.endswith("/commits")) == 1


async def test_kept_branches_match_repo_case_insensitively_and_branch_exactly() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(refs=[ref("keep-me"), ref("Keep-Me"), ref("other")])
    fake.repos["fabrikam/api"] = repo_data(refs=[ref("keep-me")])
    fake.ahead.update({"keep-me": 1, "Keep-Me": 1, "other": 1})
    env = {
        "AE_GIT_REPOS": "contoso/web, fabrikam/api",
        "AE_GIT_VIEW_ONLY": "fabrikam/api",
        "AE_GIT_KEEP_BRANCHES": "Contoso/WEB:keep-me, fabrikam/api:keep-me, bad entry",
        "AE_GITHUB_TOKEN": TOKEN,
    }
    out = await run(fake, env)
    web = next(r for r in out["repos"] if r["repo"] == "contoso/web")
    kept = {b["name"]: b["kept"] for b in web["branches"]}
    assert kept == {"keep-me": True, "Keep-Me": False, "other": False}
    # Kept branches stay in `branches`; `branches_kept` skips the view-only repo.
    assert out["totals"]["branches"] == 3 and out["totals"]["branches_kept"] == 1


async def test_failed_first_load_is_remembered_for_60_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = Fake()
    fake.repos["contoso/web"] = 500
    fake.repos["fabrikam/api"] = 500
    _wire(monkeypatch, fake)
    clock = [1000.0]
    monkeypatch.setattr(git_center.time, "monotonic", lambda: clock[0])
    first = await git_center.overview()
    reads = len(fake.calls)
    assert reads and first["error"]
    clock[0] += 59
    assert await git_center.overview() == first
    assert len(fake.calls) == reads
    # A forced refresh still reads, and a read after 60 s starts over.
    await git_center.overview(fresh=True)
    assert len(fake.calls) > reads
    reads = len(fake.calls)
    clock[0] += 61
    await git_center.overview()
    assert len(fake.calls) > reads
    # A good read clears the memory.
    fake.repos["contoso/web"] = repo_data(prs=[pr(1)])
    fake.repos["fabrikam/api"] = repo_data()
    healed = await git_center.overview(fresh=True)
    assert healed["error"] is None and (await git_center.overview()) == healed


# ── final-review fixes (2026-10-24) ───────────────────────────────────────────

ONE = {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN}


async def test_fix_alerts_survive_the_alert_cap_and_list_cut_is_set() -> None:
    fake = Fake()
    # The busier repo sorts first and holds only waiting alerts; the other holds one fix alert.
    fake.repos["contoso/web"] = repo_data(alerts=[alert(i, f"p{i}") for i in range(1, 121)])
    fake.repos["fabrikam/api"] = repo_data(alerts=[alert(1, "needsfix", manifest="yarn.lock")])
    for i in range(1, 121):
        fake.files[("contoso/web", "worker/package-lock.json")] = npm_lock(
            **{f"p{k}": "7.30.1" for k in range(1, 121)}
        )
    env = {"AE_GIT_REPOS": "contoso/web,fabrikam/api", "AE_GITHUB_TOKEN": TOKEN}
    out = git_center.page(await run(fake, env))
    shown = [a for r in out["repos"] for a in r["alerts"]]
    assert len(shown) <= 100
    assert out["totals"]["alerts_fix"] == 1 and any(a["bucket"] == "fix" for a in shown)
    assert out["list_cut"] is True


async def test_ready_prs_survive_the_pr_cap_before_drafts() -> None:
    fake = Fake()
    drafts = [{**pr(i), "isDraft": True} for i in range(1, 61)]
    fake.repos["contoso/web"] = repo_data(prs=drafts)
    fake.repos["fabrikam/api"] = repo_data(prs=[pr(500)])
    out = git_center.page(
        await run(fake, {"AE_GIT_REPOS": "contoso/web,fabrikam/api", "AE_GITHUB_TOKEN": TOKEN})
    )
    shown = [p for r in out["repos"] for p in r["prs"]]
    assert len(shown) == 50 and any(not p["draft"] for p in shown)
    assert out["list_cut"] is True


async def test_list_cut_absent_when_nothing_trimmed() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(prs=[pr(1)])
    out = await run(fake, ONE)
    assert not out.get("list_cut")


async def test_not_found_lockfile_is_retried_after_an_hour(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(alerts=[alert(1)])
    clock = [1000.0]
    monkeypatch.setattr(git_center.time, "monotonic", lambda: clock[0])
    await run(fake, ONE)
    clock[0] += 3500
    await run(fake, ONE)
    assert sum("/contents/" in c for c in fake.calls) == 1
    clock[0] += 200
    await run(fake, ONE)
    assert sum("/contents/" in c for c in fake.calls) == 2


async def test_compare_asks_for_one_commit() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(refs=[ref("feat/x")])
    fake.ahead = {"feat/x": 3}
    await run(fake, ONE)
    assert fake.compare_queries == ["per_page=1"]


@pytest.mark.parametrize(
    "config", [{"repos": 5}, ["a"], {"repos": [3, None], "catchUpBranches": 4}]
)
async def test_sweep_config_of_the_wrong_shape_is_an_error_sentence(config: Any) -> None:
    fake = Fake()
    fake.files[("contoso/automation", "s.json")] = json.dumps(config)
    env = {"AE_GIT_SWEEP_CONFIG": "contoso/automation:s.json", "AE_GITHUB_TOKEN": TOKEN}
    out = await run(fake, env)
    assert out["configured"] is True
    if not (isinstance(config, dict) and config.get("repos") == [3, None]):
        assert "not readable JSON" in out["error"]


@pytest.mark.parametrize("body", [["x"], {"workflow_runs": 5}, {"workflow_runs": [1]}])
async def test_sweep_runs_of_the_wrong_shape_set_the_sweep_error(body: Any) -> None:
    fake = Fake()
    fake.files[("contoso/automation", "s.json")] = json.dumps({"repos": []})
    fake.runs_body = body
    env = {"AE_GIT_SWEEP_CONFIG": "contoso/automation:s.json", "AE_GITHUB_TOKEN": TOKEN}
    out = await run(fake, env)
    assert out["sweep"]["runs"] == [] and "cannot read" in out["sweep"]["error"]


@pytest.mark.parametrize("kind", ["RATE_LIMITED", "RATE_LIMIT"])
async def test_rate_limited_graphql_reads_as_rate_limited(kind: str) -> None:
    # RATE_LIMIT is what an empty hourly budget answers (2026-12-17); it read as a 404 before.
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    fake.graphql_null.add("contoso/web")
    fake.graphql_errors["contoso/web"] = [{"type": kind, "message": "API rate limit"}]
    out = await run(fake, ONE)
    error = out["repos"][0]["error"]
    assert "ate limited" in error and "404" not in error


async def test_archived_repos_are_not_counted_in_accounts() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    fake.repos["fabrikam/api"] = repo_data(archived=True)
    out = await run(fake, NOW_ENV)
    counts = {a["owner"]: a["repos"] for a in out["accounts"]}
    assert counts["contoso"] == 1 and counts["fabrikam"] == 0


# ── Needs you: the port of analyze() and the facts the query now reads (2026-11-03) ─────────

GOLDEN = Path(__file__).parents[2] / "ae_omni_extension/web/test/fixtures/git-parity.json"


def test_needs_gives_the_same_ids_and_tones_as_the_old_typescript_rules() -> None:
    """One golden file, two ports: ``gitParity.test.ts`` pins the old rules to it."""
    golden = json.loads(GOLDEN.read_text())
    assert golden["expected"].keys() == golden["scenarios"].keys()
    for name, scenario in golden["scenarios"].items():
        got = git_center.needs(scenario["overview"], golden["now"] / 1000)
        assert [{"id": n["id"], "tone": n["tone"]} for n in got] == golden["expected"][name], name


async def test_the_query_reads_head_commits_failing_check_names_and_branch_heads() -> None:
    fake = Fake()
    failing = pr(5)
    failing["commits"] = {
        "nodes": [
            {
                "commit": {
                    "oid": "abc123",
                    "statusCheckRollup": {
                        "state": "FAILURE",
                        "contexts": {
                            "totalCount": 4,
                            "nodes": [
                                {
                                    "__typename": "CheckRun",
                                    "name": "unit",
                                    "conclusion": "FAILURE",
                                },
                                {
                                    "__typename": "CheckRun",
                                    "name": "lint",
                                    "conclusion": "SUCCESS",
                                },
                                {
                                    "__typename": "StatusContext",
                                    "context": "ci/legacy",
                                    "state": "ERROR",
                                },
                                {
                                    "__typename": "CheckRun",
                                    "name": "e2e",
                                    "conclusion": "TIMED_OUT",
                                },
                            ],
                        },
                    },
                }
            }
        ]
    }
    many = pr(6)
    many["commits"] = {
        "nodes": [
            {
                "commit": {
                    "oid": "def456",
                    "statusCheckRollup": {
                        "state": "FAILURE",
                        "contexts": {
                            "totalCount": 25,
                            "nodes": [
                                {"__typename": "CheckRun", "name": "a", "conclusion": "FAILURE"}
                            ],
                        },
                    },
                }
            }
        ]
    }
    old_ref = ref("feature/x", date="2026-01-01T00:00:00Z")
    old_ref["target"]["oid"] = "headsha"
    fake.repos["contoso/web"] = repo_data(prs=[failing, many], refs=[old_ref])
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    facts = out["repos"][0]["_facts"]
    assert facts["prs"]["5"] == {
        "sha": "abc123",
        "failing": ["ci/legacy", "e2e", "unit"],
        "head": "dependabot/x",
        "author_type": "",
    }
    # More than the 20 checks the query reads: the names are unknowable, never a short list.
    assert facts["prs"]["6"] == {
        "sha": "def456",
        "failing": None,
        "head": "dependabot/x",
        "author_type": "",
    }
    assert facts["branches"] == {"feature/x": "headsha"}
    assert "_facts" not in json.dumps(git_center.wire(out))
    assert "abc123" not in json.dumps(git_center.wire(out))


def _run(
    name: str, conclusion: str | None, at: str | None = None, workflow: str = "CI"
) -> dict[str, Any]:
    return {
        "__typename": "CheckRun",
        "name": name,
        "conclusion": conclusion,
        "status": "COMPLETED" if conclusion else "IN_PROGRESS",
        "completedAt": at,
        "checkSuite": {
            "app": {"slug": "github-actions"},
            "workflowRun": {"workflow": {"name": workflow}},
        },
    }


def _rollup_pr(number: int, state: str, runs: list[dict[str, Any]]) -> dict[str, Any]:
    node = pr(number)
    node["commits"] = {
        "nodes": [
            {
                "commit": {
                    "oid": f"sha{number}",
                    "statusCheckRollup": {
                        "state": state,
                        "contexts": {"totalCount": len(runs), "nodes": runs},
                    },
                }
            }
        ]
    }
    return node


async def test_a_cancelled_duplicate_of_a_passed_check_is_not_a_failing_pr() -> None:
    # 2026-11-06: one push started three leaks scans, the concurrency group cancelled two,
    # the third passed, and GitHub's rollup read FAILURE with every check green.
    t1, t2, t3 = "2026-11-06T04:10:18Z", "2026-11-06T04:10:26Z", "2026-11-06T04:10:48Z"
    fake = Fake()
    fake.repos["contoso/web"] = repo_data(
        prs=[
            _rollup_pr(
                1,
                "FAILURE",
                [
                    _run("leaks", "CANCELLED", t1),
                    _run("leaks", "SUCCESS", t3),
                    _run("leaks", "CANCELLED", t2),
                    _run("unit", "SKIPPED", t1),
                ],
            ),
            # A cancel with no passed run of its check still fails.
            _rollup_pr(2, "FAILURE", [_run("leaks", "CANCELLED", t1), _run("unit", None)]),
            # Superseded cancel with a run still going: pending, not green.
            _rollup_pr(
                3,
                "FAILURE",
                [_run("leaks", "CANCELLED", t1), _run("leaks", "SUCCESS", t2), _run("unit", None)],
            ),
            _rollup_pr(
                4, "FAILURE", [_run("leaks", "CANCELLED", t1), _run("unit", "FAILURE", t1)]
            ),
            # Same job name in another workflow never stands in for the cancelled one.
            _rollup_pr(
                5,
                "FAILURE",
                [_run("build", "CANCELLED", t1, "Release"), _run("build", "SUCCESS", t3, "CI")],
            ),
            # A person cancelled the newest run after an older one passed: still failing.
            _rollup_pr(
                6, "FAILURE", [_run("leaks", "SUCCESS", t1), _run("leaks", "CANCELLED", t3)]
            ),
            # A conclusion the code does not classify keeps GitHub's own state.
            _rollup_pr(
                7,
                "FAILURE",
                [
                    _run("leaks", "CANCELLED", t1),
                    _run("leaks", "SUCCESS", t2),
                    _run("old", "STALE", t1),
                ],
            ),
        ]
    )
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    repo = out["repos"][0]
    assert {n: f["failing"] for n, f in repo["_facts"]["prs"].items()} == {
        "1": [],
        "2": ["leaks"],
        "3": [],
        "4": ["leaks", "unit"],
        "5": ["build"],
        "6": ["leaks"],
        "7": [],
    }
    assert {p["number"]: p["checks"] for p in repo["prs"]} == {
        1: "SUCCESS",
        2: "FAILURE",
        3: "PENDING",
        4: "FAILURE",
        5: "FAILURE",
        6: "FAILURE",
        7: "FAILURE",
    }
    flagged = {
        i["state"]["number"]
        for i in git_center.needs(out, 1_800_000_000.0)
        if i["kind"] == "pr-failing"
    }
    assert flagged == {2, 4, 5, 6, 7}


def test_a_failure_with_no_checks_to_account_for_keeps_githubs_state() -> None:
    assert (
        git_center._checks_state({"state": "FAILURE", "contexts": {"nodes": []}}, []) == "FAILURE"
    )


def test_error_codes_are_short_and_carry_no_sentence() -> None:
    assert git_center.error_code("No token: set AE_GIT_TOKEN_X") == "no_token"
    assert (
        git_center.error_code("Rate limited by GitHub for a/b; try again later.") == "rate_limited"
    )
    assert git_center.error_code("GitHub did not answer for a/b (X); try again.") == "no_answer"
    assert git_center.error_code("something else") == "error"


def test_alerts_title_counts_alerts_and_other_packages_once_each() -> None:
    mixed = [
        {"package": "Pillow"},
        {"package": "pillow"},
        {"package": "lodash"},
        {"package": "ws"},
    ]
    assert git_center._alerts_title(mixed) == "4 Dependabot alerts: Pillow and 2 more packages"
    assert git_center._alerts_title([{"package": "Pillow"}]) == "1 Dependabot alert: Pillow"
    same = [{"package": "Pillow"}, {"package": "pillow"}]
    assert git_center._alerts_title(same) == "2 Dependabot alerts: Pillow"
    two = [{"package": "a"}, {"package": "b"}]
    assert git_center._alerts_title(two) == "2 Dependabot alerts: a and 1 more package"
    assert git_center._alerts_title([{"package": ""}]) == "1 Dependabot alert: unknown package"
    odd = [{}, {"package": "a"}, {"package": " "}]
    assert git_center._alerts_title(odd) == "3 Dependabot alerts: a"
    blanks = [{"package": ""}, {"package": "a"}, {"package": "b"}, {}]
    assert git_center._alerts_title(blanks) == "4 Dependabot alerts: a and 1 more package"


async def test_refresh_now_rereads_both_scopes_fresh_and_never_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Needs you refresh icon and a finished merge reread past the 300 s cache."""
    calls: list[tuple[str, str | None, bool]] = []

    async def fake_overview(
        *, fresh: bool = False, scope: str = "company", login: str | None = None, **_: Any
    ) -> dict[str, Any]:
        calls.append((scope, login, fresh))
        if scope == git_center.SCOPE_MINE:
            raise RuntimeError("boom")
        return {}

    monkeypatch.setattr(git_center, "overview", fake_overview)
    monkeypatch.setattr(git_center.Settings, "configured", property(lambda _self: True))
    monkeypatch.setattr(
        git_center, "_settings_for", lambda *_a, **_k: type("S", (), {"configured": True})()
    )

    await git_center.refresh_now("reid")
    assert sorted(calls) == [("company", None, True), ("mine", "reid", True)]

    calls.clear()
    await git_center.refresh_now("reid", company=False, mine=False)
    assert calls == []


async def test_refresh_now_rereads_again_when_a_load_was_already_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A load that began before a merge may still list the merged pull request."""
    calls: list[bool] = []

    async def fake_overview(**_: Any) -> dict[str, Any]:
        calls.append(True)
        return {}

    monkeypatch.setattr(git_center, "overview", fake_overview)
    monkeypatch.setattr(git_center.Settings, "configured", property(lambda _self: True))
    monkeypatch.setattr(git_center._cache, "refreshing", lambda _key: True)
    await git_center.refresh_now(None, mine=False)
    assert len(calls) == 2


async def test_refresh_now_reads_nothing_with_the_git_card_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[bool] = []

    async def fake_overview(**_: Any) -> dict[str, Any]:
        calls.append(True)
        return {}

    monkeypatch.setattr(git_center, "overview", fake_overview)
    monkeypatch.setattr(git_center.Settings, "configured", property(lambda _self: True))
    monkeypatch.setattr(git_center.admin_cards, "all_off", lambda _card: True)
    await git_center.refresh_now("reid")
    assert calls == []


def _slow_reread(monkeypatch: pytest.MonkeyPatch) -> tuple[asyncio.Event, list[str]]:
    gate = asyncio.Event()
    calls: list[str] = []

    async def fake_overview(*, scope: str = "company", **_: Any) -> dict[str, Any]:
        calls.append(scope)
        await gate.wait()
        return {}

    monkeypatch.setattr(git_center, "overview", fake_overview)
    monkeypatch.setattr(git_center.Settings, "configured", property(lambda _self: True))
    return gate, calls


async def test_a_slow_reread_is_not_waited_out_and_a_second_press_joins_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, calls = _slow_reread(monkeypatch)
    await git_center.refresh_within(None, mine=False, wait_s=0.01)
    assert git_center.rereading(None, mine=False)
    await git_center.refresh_within(None, mine=False, wait_s=0.01)
    await git_center.refresh_within(None, mine=False, wait_s=0.01)
    assert calls == ["company"]  # joined, no read beside the running one
    task = next(iter(git_center._pressed.values()))
    assert not task.cancelled()
    gate.set()
    await task
    assert calls == ["company", "company"]  # one more for both later presses
    assert not git_center.rereading(None, mine=False)
    assert git_center._pressed == {}
    assert git_center._owed == set()


async def test_the_mark_stays_until_the_owed_read_is_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gates = [asyncio.Event(), asyncio.Event()]
    calls: list[int] = []

    async def fake_overview(**_: Any) -> dict[str, Any]:
        calls.append(len(calls))
        await gates[calls[-1]].wait()
        return {}

    monkeypatch.setattr(git_center, "overview", fake_overview)
    monkeypatch.setattr(git_center.Settings, "configured", property(lambda _self: True))
    await git_center.refresh_within(None, mine=False, wait_s=0.01)
    await git_center.refresh_within(None, mine=False, wait_s=0.01)
    task = next(iter(git_center._pressed.values()))
    gates[0].set()
    await asyncio.sleep(0.01)
    assert len(calls) == 2
    assert git_center.rereading(None, mine=False)
    gates[1].set()
    await task
    assert not git_center.rereading(None, mine=False)


async def test_a_failed_background_reread_is_logged_and_clears_the_mark(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def broken(**_: Any) -> dict[str, Any]:
        await asyncio.sleep(0.02)
        raise RuntimeError("boom")

    monkeypatch.setattr(git_center, "overview", broken)
    monkeypatch.setattr(git_center.Settings, "configured", property(lambda _self: True))
    await git_center.refresh_within(None, mine=False, wait_s=0.001)
    await next(iter(git_center._pressed.values()))
    assert "fresh read failed (RuntimeError)" in caplog.text
    assert not git_center.rereading(None, mine=False)


async def test_a_fast_reread_is_over_when_the_wait_returns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, calls = _slow_reread(monkeypatch)
    gate.set()
    await git_center.refresh_within(None, mine=False)
    assert calls == ["company"]
    assert not git_center.rereading(None, mine=False)


# ── GitHub issues (2026-12-09) ────────────────────────────────────────────────────


def _issues(total: int, *, more: bool = False) -> dict[str, Any]:
    nodes = [
        {
            "number": n,
            "title": f"Issue {n}",
            "url": f"https://github.com/contoso/web/issues/{n}",
            "createdAt": "2026-12-01T00:00:00Z",
            "author": {"__typename": "Bot", "login": "github-actions"},
            "assignees": {"nodes": []},
            "labels": {"nodes": [{"name": "needs-review"}]},
            "body": "contact: someone@example.com",
        }
        for n in range(1, total + 1)
    ]
    return {"totalCount": total, "nodes": nodes, "pageInfo": {"hasNextPage": more}}


def _graphql_calls(fake: Fake) -> int:
    return sum(call == "POST /graphql" for call in fake.calls)


async def test_no_open_issues_costs_no_second_call() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = {**repo_data(), "issues": _issues(0)}
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    assert _graphql_calls(fake) == 1
    assert out["repos"][0]["_facts"]["issues"] == []


async def test_open_issues_are_read_parsed_and_never_reach_the_page() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = {**repo_data(), "issues": _issues(2)}
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    assert _graphql_calls(fake) == 2
    held = out["repos"][0]["_facts"]["issues"]
    assert [i["number"] for i in held] == [1, 2] and "body" not in held[0]
    assert "example.com" not in json.dumps(out)  # the body (and its contact data) is dropped
    assert "_facts" not in json.dumps(git_center.wire(out))
    assert not out["repos"][0]["_facts"].get("issues_truncated")


async def test_a_cut_issue_list_is_marked_truncated() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = {**repo_data(), "issues": _issues(3, more=True)}
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    assert out["repos"][0]["_facts"]["issues_truncated"] is True


async def test_an_issues_permission_error_leaves_the_repo_readable() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = {**repo_data(prs=[pr(7)]), "issues": None}
    fake.graphql_errors["contoso/web"] = [
        {
            "type": "FORBIDDEN",
            "path": ["repository", "issues"],
            "message": "Resource not accessible",
        }
    ]
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    row = out["repos"][0]
    assert not row.get("error") and [p["number"] for p in row["prs"]] == [7]
    assert "Issues (read)" in row["_facts"]["issues_error"] and _graphql_calls(fake) == 1


class _IssuesFail(Fake):
    """GitHub answers the repo query, then fails the issue list with a 502."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if (
            request.method == "POST"
            and json.loads(request.content)["query"] == git_issues.ISSUES_QUERY
        ):
            self.calls.append("POST /graphql")
            return httpx.Response(502, json={"message": "bad gateway"})
        return super().__call__(request)


async def test_a_failed_issue_read_is_an_issue_error_only() -> None:
    fake = _IssuesFail()
    fake.repos["contoso/web"] = {**repo_data(), "issues": _issues(2)}
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    row = out["repos"][0]
    assert not row.get("error") and row["_facts"]["issues"] == []
    assert "did not answer" in row["_facts"]["issues_error"]


class _IssuesRateLimited(Fake):
    """GitHub answers the repo query, then throttles the issue list (2026-12-17)."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if (
            request.method == "POST"
            and json.loads(request.content)["query"] == git_issues.ISSUES_QUERY
        ):
            self.calls.append("POST /graphql")
            body = {"errors": [{"type": "RATE_LIMIT", "message": "API rate limit"}]}
            return httpx.Response(200, json=body)
        return super().__call__(request)


async def test_a_rate_limited_issue_read_says_so() -> None:
    fake = _IssuesRateLimited()
    fake.repos["contoso/web"] = {**repo_data(), "issues": _issues(2)}
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    row = out["repos"][0]
    assert not row.get("error") and row["_facts"]["issues"] == []
    assert "Rate limited by GitHub" in row["_facts"]["issues_error"]


# ── From the community (2026-12-10) ─────────────────────────────────────────────


def _outside_issue(number: int, repo: str = "contoso/skins") -> dict[str, Any]:
    return {
        "__typename": "Issue",
        "number": number,
        "title": "Add a dark skin",
        "createdAt": "2026-12-08T10:00:00Z",
        "author": {"__typename": "User", "login": "outside-user"},
        "repository": {"nameWithOwner": repo, "isPrivate": False, "isArchived": False},
        "timelineItems": {"filteredCount": 0, "nodes": []},
    }


COMMUNITY_ENV = {
    "AE_GIT_REPOS": "contoso/web, fabrikam/api, contoso/product-feedback",
    "AE_GIT_VIEW_ONLY": "northwind/shared",
    "AE_GITHUB_TOKEN": TOKEN,
}


def _searches(fake: Fake) -> list[str]:
    return [c.removeprefix("POST /graphql search ") for c in fake.calls if " search " in c]


async def test_the_company_load_keeps_community_facts_off_the_page() -> None:
    fake = Fake()
    for repo in ("contoso/web", "fabrikam/api", "contoso/product-feedback"):
        fake.repos[repo] = repo_data()
    fake.repos["northwind/shared"] = repo_data()
    fake.searches[community_issues.account_query("contoso")] = search_body([_outside_issue(1)])
    out = await run(fake, COMMUNITY_ENV)
    facts = out["_facts"]["community"]
    assert [t["number"] for t in facts["threads"]] == [1]
    assert facts["scopes"]["community:account:contoso"]["ok"] is True
    assert "outside-user" not in json.dumps(git_center.wire(out))
    assert "_facts" not in json.dumps(git_center.page(out))
    # One search per watched account and one for the form repo; a view-only owner is never
    # searched and never trusted.
    assert sorted(_searches(fake)) == sorted(
        [
            community_issues.account_query("contoso"),
            community_issues.account_query("fabrikam"),
            community_issues.form_query("contoso/product-feedback", "[diagram]"),
        ]
    )
    assert facts["accounts"] == ["contoso", "fabrikam"]


async def test_a_personal_load_makes_no_community_search() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    settings = git_center.PersonalSettings("owner@example.com", [{"repo": "contoso/web"}])
    out = await load(settings, transport=fake.transport)
    assert not _searches(fake) and "_facts" not in out


async def test_a_missing_token_carries_that_accounts_rows_and_reads_the_other() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    fake.repos["fabrikam/api"] = repo_data()
    env = {"AE_GIT_REPOS": "contoso/web, fabrikam/api", "AE_GIT_TOKEN_FABRIKAM": TOKEN}
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    before = {
        "accounts": ["contoso", "fabrikam"],
        "scopes": {"community:account:contoso": {"ok": True, "read_at": now.timestamp() - 600}},
        "threads": [
            community_issues.parse(_outside_issue(4), "community:account:contoso"),
        ],
    }
    git_center._cache._entries["git"] = (0.0, {"repos": [], "_facts": {"community": before}})
    out = await load(Settings(env), transport=fake.transport, now=now)
    facts = out["_facts"]["community"]
    contoso = facts["scopes"]["community:account:contoso"]
    assert contoso["ok"] is False and "AE_GIT_TOKEN_CONTOSO" in contoso["error"]
    assert facts["scopes"]["community:account:fabrikam"]["ok"] is True
    assert [t["number"] for t in facts["threads"]] == [4]
    assert _searches(fake) == [community_issues.account_query("fabrikam")]


async def test_a_rate_limited_search_is_unread_and_carries_rows_forward() -> None:
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    fake.searches[community_issues.account_query("contoso")] = {
        "data": None,
        "errors": [{"type": "RATE_LIMITED", "message": "API rate limit"}],
    }
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    before = {
        "accounts": ["contoso"],
        "scopes": {"community:account:contoso": {"ok": True, "read_at": now.timestamp() - 600}},
        "threads": [community_issues.parse(_outside_issue(2), "community:account:contoso")],
    }
    git_center._cache._entries["git"] = (0.0, {"repos": [], "_facts": {"community": before}})
    out = await load(
        Settings({"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN}),
        transport=fake.transport,
        now=now,
    )
    facts = out["_facts"]["community"]
    scope = facts["scopes"]["community:account:contoso"]
    assert scope["ok"] is False and "RATE_LIMITED" in scope["error"]
    assert [t["number"] for t in facts["threads"]] == [2]
    assert TOKEN not in json.dumps(facts)


# ── the GitHub App (2026-12-18) ───────────────────────────────────────────────


def _app_answers(monkeypatch: pytest.MonkeyPatch, answers: dict[str, str]) -> list[str]:
    from ae_omni_policies import github_app

    asked: list[str] = []

    async def fake_token(owner: str, **_kw: Any) -> tuple[str | None, str]:
        asked.append(owner)
        if owner in answers:
            return answers[owner], ""
        return None, f"the GitHub App is not installed on {owner}"

    monkeypatch.setattr(github_app, "token_for_owner", fake_token)
    return asked


async def test_the_app_token_is_used_for_an_owner_with_no_own_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = _app_answers(monkeypatch, {"contoso": "ghs_app", "fabrikam": "ghs_app2"})
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    fake.repos["fabrikam/api"] = repo_data()
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web,fabrikam/api", "AE_GITHUB_TOKEN": "srv"})
    assert set(fake.auth) == {"Bearer ghs_app", "Bearer ghs_app2"}
    assert {a["owner"]: a["token_source"] for a in out["accounts"]} == {
        "contoso": "app",
        "fabrikam": "app",
    }
    assert sorted(asked) == ["contoso", "fabrikam"]


async def test_an_owner_token_still_wins_over_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _app_answers(monkeypatch, {"contoso": "ghs_app"})
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    out = await run(
        fake,
        {"AE_GIT_REPOS": "contoso/web", "AE_GIT_TOKEN_CONTOSO": "own", "AE_GITHUB_TOKEN": "fb"},
    )
    assert set(fake.auth) == {"Bearer own"} and asked == []
    assert out["accounts"][0]["token_source"] == "env"


async def test_not_installed_falls_back_to_the_server_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _app_answers(monkeypatch, {})
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    out = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": "srv"})
    assert set(fake.auth) == {"Bearer srv"}
    assert out["accounts"][0]["token_source"] == "server"


async def test_a_personal_load_never_uses_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _app_answers(monkeypatch, {"contoso": "ghs_app"})
    settings = git_center.PersonalSettings(
        "me@example.com", [{"repo": "contoso/web", "account": "contoso"}]
    )
    monkeypatch.setattr(git_center.git_personal, "token_for", lambda _login, _owner: "mine")
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    out = await load(settings, transport=fake.transport)
    assert set(fake.auth) == {"Bearer mine"} and asked == []
    assert out["accounts"][0]["token_source"] == "personal"


async def test_the_load_records_what_each_account_was_really_read_with(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ae_omni_policies import github_app

    _app_answers(monkeypatch, {"contoso": "ghs_app"})
    seen: list[tuple[str, bool, str]] = []
    monkeypatch.setattr(
        github_app,
        "record_use",
        lambda owner, ok, reason="", **_kw: seen.append((owner, ok, reason)),
    )
    fake = Fake()
    fake.repos["contoso/web"] = repo_data()
    fake.repos["fabrikam/api"] = repo_data()
    await run(fake, {"AE_GIT_REPOS": "contoso/web,fabrikam/api", "AE_GITHUB_TOKEN": "srv"})
    assert sorted(seen) == [
        ("contoso", True, ""),
        ("fabrikam", False, "the GitHub App is not installed on fabrikam"),
    ]


# ── an open Dependabot pull request that already fixes an alerts-fix item ─────


def _fix_overview(
    *,
    prs: list[tuple[int, str, str]],
    truncated: bool = False,
    package: str = "Pillow",
    eco: str = "PIP",
    manifest: str = "skills/desktop-recorder/requirements.txt",
    cross_repo: bool = False,
    author_type: str = "Bot",
    checks: str = "SUCCESS",
    alerts: int = 3,
) -> dict[str, Any]:
    """A held answer with *alerts* alerts for one package, then (number, head, author) PRs."""
    return {
        "repos": [
            {
                "repo": "contoso/web",
                "default_branch": "main",
                "prs": [
                    {
                        "number": n,
                        "title": f"Bump {n}`x",
                        "url": f"https://example.invalid/{n}",
                        "draft": False,
                        "merge_state": "BEHIND",
                        "checks": checks,
                        "author": author,
                        "cross_repo": cross_repo,
                        "updated_at": "2026-12-20T00:00:00Z",
                    }
                    for n, _head, author in prs
                ],
                "alerts": [
                    {
                        "number": i,
                        "severity": "HIGH",
                        "package": package,
                        "ecosystem": eco,
                        "manifest": manifest,
                        "bucket": "fix",
                        "created_at": "2026-12-01T00:00:00Z",
                    }
                    for i in range(1, alerts + 1)
                ],
                "branches": [],
                "_facts": {
                    "prs": {
                        str(n): {
                            "sha": "a",
                            "failing": [],
                            "head": head,
                            "author_type": author_type,
                        }
                        for n, head, _ in prs
                    },
                    "branches": {},
                    **({"prs_truncated": True} if truncated else {}),
                },
            }
        ],
        "sweep": None,
    }


def _fix(overview: dict[str, Any]) -> dict[str, Any]:
    items = git_center.needs(overview, 1_800_000_000.0)
    return next(i for i in items if i["kind"] == "alerts-fix")


_PILLOW = "dependabot/pip/skills/desktop-recorder/pillow-13.0.0"


@pytest.mark.parametrize("package", ["Pillow", "pillow"])
def test_a_matching_dependabot_pr_adds_the_fix_pull_request_line(package: str) -> None:
    item = _fix(_fix_overview(prs=[(683, _PILLOW, "dependabot")], package=package))
    assert item["facts"]["lines"] == [
        "Open fix pull request: https://github.com/contoso/web/pull/683, checks passing, "
        "covers 3 of 3 alerts"
    ]
    assert item["facts"]["fenced"] == ["fix pull request #683 title: Bump 683`x"]
    assert item["facts"]["fix_prs"] == [
        {"number": 683, "covers": 3, "total": 3, "checks": "passing"}
    ]


def test_the_fix_pr_line_leaves_state_and_the_item_id_alone() -> None:
    plain = _fix(_fix_overview(prs=[]))
    linked = _fix(_fix_overview(prs=[(683, _PILLOW, "dependabot")]))
    assert "facts" not in plain
    assert linked["state"] == plain["state"] and linked["id"] == plain["id"]
    assert linked["kind"] == "alerts-fix"


@pytest.mark.parametrize(
    "head",
    [
        "dependabot/pip/skills/other/pillow-13.0.0",  # another directory
        "dependabot/pip/skills/Desktop-Recorder/pillow-13.0.0",  # directories keep their case
        "dependabot/pip/skills/desktop-recorder/requests-2.0.0",  # another package
        "dependabot/pip/skills/desktop-recorder/pillow-heif-0.18.0",  # a longer package name
        "dependabot/pip/skills/desktop-recorder/pillow-minor-and-patch-abc123",  # a group
        "dependabot/npm_and_yarn/skills/desktop-recorder/pillow-13.0.0",  # another ecosystem
        "feature/pillow-13.0.0",
    ],
)
def test_only_an_exact_package_branch_is_the_fix(head: str) -> None:
    assert "facts" not in _fix(_fix_overview(prs=[(9, head, "dependabot")])), head


@pytest.mark.parametrize(
    ("kwargs", "why"),
    [
        ({"author_type": "User"}, "not a bot"),
        ({"cross_repo": True}, "a fork pull request"),
    ],
)
def test_a_lookalike_author_or_a_fork_pr_is_not_the_fix(kwargs: dict[str, Any], why: str) -> None:
    overview = _fix_overview(prs=[(5, _PILLOW, "dependabot")], **kwargs)
    assert "facts" not in _fix(overview), why
    for login in ("octocat", "dependabot-bot", "dependabot-helper", "Dependabot[bot]"):
        assert "facts" not in _fix(_fix_overview(prs=[(5, _PILLOW, login)])), login
    assert "facts" in _fix(_fix_overview(prs=[(5, _PILLOW, "dependabot")]))


def test_a_scoped_npm_package_matches_with_the_scope_kept_as_a_path() -> None:
    kw = {"package": "@types/node", "eco": "NPM", "manifest": "app/package.json"}
    head = "dependabot/npm_and_yarn/app/types/node-26.6.12"
    item = _fix(_fix_overview(prs=[(3, head, "dependabot")], **kw))
    assert item["facts"]["fix_prs"][0]["covers"] == 3
    for wrong in (
        "dependabot/npm_and_yarn/App/types/node-26.6.12",
        "dependabot/npm_and_yarn/app/types/node-types-1.0.0",
        "dependabot/pip/app/types/node-26.6.12",
    ):
        assert "facts" not in _fix(_fix_overview(prs=[(3, wrong, "dependabot")], **kw)), wrong


def test_the_whole_manifest_folder_is_compared_not_the_cut_display_path() -> None:
    deep = "/".join(f"d{n}" for n in range(60))
    overview = _fix_overview(
        prs=[(4, f"dependabot/pip/{deep}/pillow-1.0.0", "dependabot")],
        manifest="…" + deep[-100:] + "/requirements.txt",
    )
    overview["repos"][0]["_facts"]["manifests"] = {
        str(i): f"{deep}/requirements.txt" for i in (1, 2, 3)
    }
    assert _fix(overview)["facts"]["fix_prs"][0]["covers"] == 3


def test_a_pr_covering_some_alerts_and_failing_checks_say_so() -> None:
    overview = _fix_overview(prs=[(7, _PILLOW, "dependabot")], checks="FAILURE")
    overview["repos"][0]["alerts"][2]["package"] = "Other"
    item = _fix(overview)
    assert item["facts"]["lines"] == [
        "Open fix pull request: https://github.com/contoso/web/pull/7, checks failing, "
        "covers 2 of 3 alerts"
    ]


def test_a_cut_off_pr_list_says_it_was_not_fully_read_only_when_nothing_matched() -> None:
    item = _fix(_fix_overview(prs=[], truncated=True))
    assert item["facts"]["lines"] == ["open pull requests not fully read"]
    assert "fix_prs" in item["facts"] and item["facts"]["fix_prs"] == []
    found = _fix(_fix_overview(prs=[(683, _PILLOW, "dependabot")], truncated=True))
    assert found["facts"]["lines"][0].startswith("Open fix pull request: ")
    # Other cuts (refs, alerts, branch comparisons) do not claim the PR list was cut.
    other = _fix_overview(prs=[])
    other["repos"][0]["_facts"]["truncated"] = True
    assert "facts" not in _fix(other)


async def test_the_load_keeps_head_author_type_and_the_full_manifest_in_facts() -> None:
    fake = Fake()
    row = pr(4)
    row["headRefName"] = _PILLOW
    row["author"] = {"login": "dependabot", "__typename": "Bot"}
    fake.repos["contoso/web"] = repo_data(
        prs=[row], alerts=[alert(1, "Pillow", eco="PIP", manifest="skills/x/requirements.txt")]
    )
    full = await run(fake, {"AE_GIT_REPOS": "contoso/web", "AE_GITHUB_TOKEN": TOKEN})
    facts = full["repos"][0]["_facts"]
    assert facts["prs"]["4"]["head"] == _PILLOW and facts["prs"]["4"]["author_type"] == "Bot"
    assert facts["manifests"] == {"1": "skills/x/requirements.txt"}
    assert "prs_truncated" not in facts
    assert "head" not in json.dumps(git_center.page(full)["repos"][0])


@pytest.mark.parametrize(
    ("eco", "branch_eco"),
    [
        ("GO", "go_modules"),
        ("ERLANG", "hex"),
        ("RUBYGEMS", "bundler"),
        ("RUST", "cargo"),
        ("NUGET", "nuget"),
        ("MAVEN", "maven"),
        ("ACTIONS", "github_actions"),
    ],
)
def test_each_confirmed_ecosystem_matches_dependabots_own_branch_name(
    eco: str, branch_eco: str
) -> None:
    kw = {"package": "lib", "eco": eco, "manifest": "svc/manifest"}
    head = f"dependabot/{branch_eco}/svc/lib-1.2.3"
    assert _fix(_fix_overview(prs=[(2, head, "dependabot")], **kw))["facts"]["fix_prs"]
    for old in ("gomod", "mix"):
        wrong = f"dependabot/{old}/svc/lib-1.2.3"
        assert "facts" not in _fix(_fix_overview(prs=[(2, wrong, "dependabot")], **kw))


@pytest.mark.parametrize("eco", ["COMPOSER", "PUB", "SWIFT"])
def test_an_unconfirmed_ecosystem_never_links_a_pr(eco: str) -> None:
    kw = {"package": "lib", "eco": eco, "manifest": "svc/manifest"}
    for name in ("composer", "pub", "swift"):
        head = f"dependabot/{name}/svc/lib-1.2.3"
        assert "facts" not in _fix(_fix_overview(prs=[(2, head, "dependabot")], **kw))
