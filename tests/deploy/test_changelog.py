"""scripts/changelog.py: fragments, the PR check, show and fold (2026-12-15).

Every rule runs against a throwaway git repository built in tmp_path, through the
script's command line, the way CI and the justfile run it.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "changelog.py"

ENTRY = "Fix the thing (2026-12-14, patch 0757): the thing broke because of X, so Y now does Z."
ENTRY_2 = "Second thing (2026-12-15, no core patch): it was slow, the cause was W, now it is fast."
MARKER = "<!-- changelog-fold: new sections go below this line -->"
HEADER = f"# Changelog\n\nOld diary text stays.\n\n{MARKER}\n\n## Diary to 2026-12-15\n\nPhase 0 (2026-09-11): the first line.\n"


def run_git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


def write(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def fragment(feature: str = "sidebar", *entries: str) -> str:
    return f"feature: {feature}\n\n" + "\n\n".join(entries or (ENTRY,)) + "\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "r"
    r.mkdir()
    run_git(r, "init", "-q", "-b", "main")
    for page in ("sidebar", "composer"):
        write(r, f"docs/features/{page}.md", f"# {page}\n")
    write(r, "docs/features/README.md", "# Features\n")
    write(r, "docs/CHANGELOG.md", HEADER)
    write(r, "docs/changelog.d/README.md", "# Fragments\n")
    write(r, "scripts/tool.py", "print(1)\n")
    run_git(r, "add", "-A")
    run_git(r, "commit", "-q", "-m", "Base.")
    return r


def branch(repo: Path, name: str = "topic") -> None:
    run_git(repo, "checkout", "-q", "-b", name)


def commit(repo: Path, message: str = "Change.") -> None:
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", message)


def cli(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(repo), *args],
        capture_output=True,
        text=True,
    )


def check(repo: Path, author: str = "someone") -> subprocess.CompletedProcess[str]:
    return cli(repo, "check", "--base", "main", "--head", "HEAD", "--author", author)


def test_one_valid_fragment_passes(repo: Path) -> None:
    branch(repo)
    write(repo, "scripts/tool.py", "print(2)\n")
    write(repo, "docs/changelog.d/topic.md", fragment())
    commit(repo)
    assert check(repo).returncode == 0


def test_code_change_without_fragment_fails_with_the_fix(repo: Path) -> None:
    branch(repo)
    write(repo, "scripts/tool.py", "print(2)\n")
    commit(repo)
    result = check(repo)
    assert result.returncode == 1
    assert "docs/changelog.d/<branch>.md" in result.stderr
    assert "feature: none" in result.stderr


@pytest.mark.parametrize(
    "path",
    ["docs/notes.md", "tests/test_x.py", ".github/PULL_REQUEST_TEMPLATE.md", "README.md"],
)
def test_docs_tests_github_and_root_markdown_need_no_fragment(repo: Path, path: str) -> None:
    branch(repo)
    write(repo, path, "x\n")
    commit(repo)
    assert check(repo).returncode == 0


def test_nested_markdown_outside_docs_is_not_exempt(repo: Path) -> None:
    branch(repo)
    write(repo, "packages/p/NOTES.md", "x\n")
    commit(repo)
    assert check(repo).returncode == 1


def test_dependabot_needs_no_fragment(repo: Path) -> None:
    branch(repo)
    write(repo, "scripts/tool.py", "print(2)\n")
    commit(repo)
    assert check(repo, author="dependabot[bot]").returncode == 0


def test_feature_none_passes_with_a_reason(repo: Path) -> None:
    branch(repo)
    write(repo, "scripts/tool.py", "print(2)\n")
    write(repo, "docs/changelog.d/topic.md", "feature: none\n\nReformatted only.\n")
    commit(repo)
    assert check(repo).returncode == 0


def test_feature_none_without_a_reason_fails(repo: Path) -> None:
    branch(repo)
    write(repo, "scripts/tool.py", "print(2)\n")
    write(repo, "docs/changelog.d/topic.md", "feature: none\n")
    commit(repo)
    assert check(repo).returncode == 1


@pytest.mark.parametrize(
    "name", ["server", "runner", "deploy", "ci", "repo", "none", "sidebar", "composer"]
)
def test_fixed_feature_names_are_accepted(repo: Path, name: str) -> None:
    branch(repo)
    write(repo, "scripts/tool.py", "print(2)\n")
    write(repo, "docs/changelog.d/topic.md", fragment(name))
    commit(repo)
    assert check(repo).returncode == 0


def test_unknown_feature_fails_and_lists_the_names(repo: Path) -> None:
    branch(repo)
    write(repo, "docs/changelog.d/topic.md", fragment("sidebarr"))
    commit(repo)
    result = check(repo)
    assert result.returncode == 1
    assert "unknown feature" in result.stderr and "composer" in result.stderr


def test_a_new_feature_page_is_a_valid_name_with_no_list_edit(repo: Path) -> None:
    branch(repo)
    write(repo, "docs/features/new-page.md", "# New\n")
    write(repo, "docs/changelog.d/topic.md", fragment("new-page"))
    commit(repo)
    assert check(repo).returncode == 0


@pytest.mark.parametrize(
    "text, expect",
    [
        ("sidebar\n\n" + ENTRY + "\n", "first line"),
        ("feature: sidebar\n" + ENTRY + "\n", "second line must be blank"),
        ("feature: sidebar\n\n", "at least one entry"),
        ("feature: sidebar\n\nNo date here: the body.\n", "must read `Title"),
        ("feature: sidebar\n\n## Heading\n\n" + ENTRY + "\n", "Markdown heading"),
    ],
)
def test_malformed_fragments_fail(repo: Path, text: str, expect: str) -> None:
    branch(repo)
    write(repo, "docs/changelog.d/topic.md", text)
    commit(repo)
    result = check(repo)
    assert result.returncode == 1
    assert expect in result.stderr


def test_bad_file_name_fails(repo: Path) -> None:
    branch(repo)
    write(repo, "docs/changelog.d/Topic Name.md", fragment())
    commit(repo)
    result = check(repo)
    assert result.returncode == 1
    assert "file name" in result.stderr


def test_two_fragments_fail(repo: Path) -> None:
    branch(repo)
    write(repo, "docs/changelog.d/a.md", fragment())
    write(repo, "docs/changelog.d/b.md", fragment())
    commit(repo)
    result = check(repo)
    assert result.returncode == 1
    assert "exactly one" in result.stderr


def test_multi_paragraph_fragment_passes(repo: Path) -> None:
    branch(repo)
    write(repo, "docs/changelog.d/topic.md", fragment("sidebar", ENTRY, ENTRY_2))
    commit(repo)
    assert check(repo).returncode == 0


def test_a_pr_cannot_touch_another_fragment(repo: Path) -> None:
    write(repo, "docs/changelog.d/old.md", fragment())
    commit(repo, "Old fragment.")
    branch(repo)
    write(repo, "docs/changelog.d/old.md", fragment("sidebar", ENTRY, ENTRY_2))
    write(repo, "docs/changelog.d/topic.md", fragment())
    write(repo, "scripts/tool.py", "print(2)\n")
    commit(repo)
    result = check(repo)
    assert result.returncode == 1
    assert "earlier PR's fragment" in result.stderr
    assert "revert-" in result.stderr


def test_readme_in_the_fragment_folder_is_not_a_fragment(repo: Path) -> None:
    branch(repo)
    write(repo, "docs/changelog.d/README.md", "# Changed\n")
    write(repo, "scripts/tool.py", "print(2)\n")
    commit(repo)
    assert check(repo).returncode == 1  # still needs its own fragment


def test_changelog_edit_beside_code_fails(repo: Path) -> None:
    branch(repo)
    write(repo, "docs/CHANGELOG.md", HEADER + "\nA new line.\n")
    write(repo, "scripts/tool.py", "print(2)\n")
    commit(repo)
    result = check(repo)
    assert result.returncode == 1
    assert "git checkout origin/main -- docs/CHANGELOG.md" in result.stderr


def test_changelog_correction_alone_passes(repo: Path) -> None:
    branch(repo)
    write(repo, "docs/CHANGELOG.md", HEADER.replace("first line", "first line, corrected"))
    commit(repo)
    assert check(repo).returncode == 0


def test_a_fold_keeping_every_word_passes(repo: Path) -> None:
    write(repo, "docs/changelog.d/one.md", fragment("sidebar", ENTRY))
    write(repo, "docs/changelog.d/two.md", fragment("ci", ENTRY_2))
    write(repo, "docs/changelog.d/skip.md", "feature: none\n\nA reason.\n")
    commit(repo, "Fragments.")
    branch(repo, "fold")
    done = cli(repo, "fold", "--date", "2026-12-20")
    assert done.returncode == 0, done.stderr
    log = (repo / "docs/CHANGELOG.md").read_text()
    assert ENTRY in log and ENTRY_2 in log and "A reason." not in log
    assert "## 2026-12-20" in log and "### sidebar" in log and "### ci" in log
    assert log.index(MARKER) < log.index("## 2026-12-20") < log.index("## Diary to 2026-12-15")
    assert list((repo / "docs/changelog.d").glob("*.md")) == [repo / "docs/changelog.d/README.md"]
    commit(repo, "Fold.")
    assert check(repo).returncode == 0


def test_a_fold_that_loses_a_word_fails(repo: Path) -> None:
    write(repo, "docs/changelog.d/one.md", fragment("sidebar", ENTRY, ENTRY_2))
    commit(repo, "Fragment.")
    branch(repo, "fold")
    assert cli(repo, "fold", "--date", "2026-12-20").returncode == 0
    log = (repo / "docs/CHANGELOG.md").read_text()
    write(repo, "docs/CHANGELOG.md", log.replace("it was slow", "it lagged"))
    commit(repo, "Lossy fold.")
    result = check(repo)
    assert result.returncode == 1
    assert "entry 2" in result.stderr and "missing from" in result.stderr


def test_a_fold_may_not_edit_a_fragment(repo: Path) -> None:
    write(repo, "docs/changelog.d/one.md", fragment())
    commit(repo, "Fragment.")
    branch(repo, "fold")
    write(repo, "docs/CHANGELOG.md", HEADER + "\n" + ENTRY + "\n")
    write(repo, "docs/changelog.d/one.md", fragment("sidebar", ENTRY_2))
    commit(repo)
    assert check(repo).returncode == 1


def test_fold_without_the_marker_says_what_to_add(repo: Path) -> None:
    write(repo, "docs/changelog.d/one.md", fragment())
    write(repo, "docs/CHANGELOG.md", "# Changelog\n")
    commit(repo)
    result = cli(repo, "fold", "--date", "2026-12-20")
    assert result.returncode == 1
    assert "changelog-fold" in result.stderr
    assert (repo / "docs/changelog.d/one.md").exists()


def test_fold_with_no_fragments_changes_nothing(repo: Path) -> None:
    before = (repo / "docs/CHANGELOG.md").read_text()
    assert cli(repo, "fold", "--date", "2026-12-20").returncode == 0
    assert (repo / "docs/CHANGELOG.md").read_text() == before


def test_a_fragment_that_merges_while_a_fold_pr_is_open_survives(repo: Path) -> None:
    write(repo, "docs/changelog.d/one.md", fragment("sidebar", ENTRY))
    commit(repo, "Fragment one.")
    base = run_git(repo, "rev-parse", "HEAD").strip()
    # The fold PR is cut from here.
    branch(repo, "fold")
    assert cli(repo, "fold", "--date", "2026-12-20").returncode == 0
    commit(repo, "Fold.")
    # Meanwhile another PR merges a new fragment into main.
    run_git(repo, "checkout", "-q", "main")
    run_git(repo, "reset", "-q", "--hard", base)
    write(repo, "docs/changelog.d/late.md", fragment("composer", ENTRY_2))
    commit(repo, "Late fragment merged.")
    run_git(repo, "merge", "-q", "--no-ff", "-m", "Merge the fold.", "fold")
    names = sorted(p.name for p in (repo / "docs/changelog.d").glob("*.md"))
    assert names == ["README.md", "late.md"]
    log = (repo / "docs/CHANGELOG.md").read_text()
    assert ENTRY in log and ENTRY_2 not in log
    # The late fragment is still there to be folded next time.
    shown = cli(repo, "show")
    assert ENTRY_2 in shown.stdout and ENTRY not in shown.stdout


def test_show_lists_newest_first_and_empty_says_so(repo: Path) -> None:
    assert "No unfolded" in cli(repo, "show").stdout
    write(repo, "docs/changelog.d/a.md", fragment("sidebar", ENTRY))
    write(repo, "docs/changelog.d/b.md", fragment("composer", ENTRY_2))
    out = cli(repo, "show").stdout
    assert out.index(ENTRY_2) < out.index(ENTRY)
    assert "[composer] b.md 2026-12-15" in out


def test_check_runs_against_a_merge_commit_first_parent(repo: Path) -> None:
    branch(repo)
    write(repo, "scripts/tool.py", "print(2)\n")
    write(repo, "docs/changelog.d/topic.md", fragment())
    commit(repo)
    run_git(repo, "checkout", "-q", "main")
    write(repo, "docs/features/other.md", "# other\n")
    commit(repo, "Main moves on.")
    run_git(repo, "checkout", "-q", "-b", "merge-sim")
    run_git(repo, "merge", "-q", "--no-ff", "-m", "Merge.", "topic")
    result = cli(repo, "check", "--base", "HEAD^1", "--head", "HEAD", "--author", "x")
    assert result.returncode == 0, result.stderr


def test_this_repository_has_the_marker_free_readme_and_its_own_fragment() -> None:
    assert (ROOT / "docs/changelog.d/README.md").is_file()
    shown = subprocess.run([sys.executable, str(SCRIPT), "show"], capture_output=True, text=True)
    assert shown.returncode == 0, shown.stderr


def with_old_fragment(repo: Path, name: str = "topic") -> None:
    """main holds an unfolded fragment and the code it described; then branch off."""
    write(repo, "scripts/tool.py", "print(2)\n")
    write(repo, "docs/changelog.d/old.md", fragment())
    commit(repo, "Old fragment.")
    branch(repo, name)


def test_a_correction_of_a_fragment_passes_when_only_exempt_paths_change(repo: Path) -> None:
    with_old_fragment(repo)
    write(repo, "docs/changelog.d/old.md", fragment("sidebar", ENTRY_2))
    commit(repo)
    assert check(repo).returncode == 0


def test_an_exempt_pr_may_delete_a_fragment(repo: Path) -> None:
    with_old_fragment(repo)
    (repo / "docs/changelog.d/old.md").unlink()
    commit(repo)
    assert check(repo).returncode == 0


def test_a_correction_is_still_validated(repo: Path) -> None:
    with_old_fragment(repo)
    write(repo, "docs/changelog.d/old.md", fragment("sidebarr"))
    commit(repo)
    result = check(repo)
    assert result.returncode == 1
    assert "unknown feature" in result.stderr


@pytest.mark.parametrize("name, code", [("revert-12-topic", 0), ("topic", 1)])
def test_only_a_revert_branch_may_delete_a_fragment_beside_code(
    repo: Path, name: str, code: int
) -> None:
    with_old_fragment(repo, name)
    (repo / "docs/changelog.d/old.md").unlink()
    write(repo, "scripts/tool.py", "print(1)\n")
    commit(repo)
    result = cli(repo, "check", "--base", "main", "--head", "HEAD", "--branch", name)
    assert result.returncode == code, result.stderr


def test_a_revert_branch_may_not_edit_a_fragment_beside_code(repo: Path) -> None:
    with_old_fragment(repo, "revert-1-x")
    write(repo, "docs/changelog.d/old.md", fragment("sidebar", ENTRY_2))
    write(repo, "scripts/tool.py", "print(1)\n")
    commit(repo)
    result = cli(repo, "check", "--base", "main", "--head", "HEAD", "--branch", "revert-1-x")
    assert result.returncode == 1


def test_a_revert_branch_that_deletes_nothing_still_needs_a_fragment(repo: Path) -> None:
    branch(repo, "revert-2-y")
    write(repo, "scripts/tool.py", "print(3)\n")
    commit(repo)
    result = cli(repo, "check", "--base", "main", "--head", "HEAD", "--branch", "revert-2-y")
    assert result.returncode == 1


@pytest.mark.parametrize(
    "entry",
    [
        "T (2026-12-14, patch 0757, [the PR](https://example.invalid/1)): body.",
        "T (2026-12-14, patches 0742 (server) and 0743): body.",
        "T (2026-12-14, patch 0757):\nbody wrapped before it.",
        "A long title\n(2026-12-14, no core patch): body.",
        "T (2026-12-14, patches 0742 and\n0743): body.",
    ],
)
def test_valid_titles_with_nesting_and_wraps_pass(repo: Path, entry: str) -> None:
    branch(repo)
    write(repo, "docs/changelog.d/topic.md", fragment("sidebar", entry))
    commit(repo)
    result = check(repo)
    assert result.returncode == 0, result.stderr
    assert "topic.md 2026-12-14" in cli(repo, "show").stdout


def test_an_unclosed_title_parenthesis_fails(repo: Path) -> None:
    branch(repo)
    write(repo, "docs/changelog.d/topic.md", fragment("sidebar", "T (2026-12-14, (x): body."))
    commit(repo)
    assert check(repo).returncode == 1


@pytest.mark.parametrize("name", ["two words.md", "caf\u00e9.md", 'quo"te.md'])
def test_an_odd_file_name_cannot_slip_in_as_a_second_fragment(repo: Path, name: str) -> None:
    branch(repo)
    write(repo, "scripts/tool.py", "print(2)\n")
    write(repo, "docs/changelog.d/topic.md", fragment())
    write(repo, f"docs/changelog.d/{name}", fragment())
    commit(repo)
    result = check(repo)
    assert result.returncode == 1
    assert "file name" in result.stderr


def test_a_non_ascii_docs_file_is_still_exempt(repo: Path) -> None:
    branch(repo)
    write(repo, "docs/caf\u00e9.md", "x\n")
    commit(repo)
    result = check(repo)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "old, new",
    [("it was slow", "it  was slow"), ("now it is fast.", "now it is fast. And more.")],
)
def test_a_fold_that_changes_an_entry_at_all_fails(repo: Path, old: str, new: str) -> None:
    write(repo, "docs/changelog.d/one.md", fragment("sidebar", ENTRY_2))
    commit(repo, "Fragment.")
    branch(repo, "fold")
    assert cli(repo, "fold", "--date", "2026-12-20").returncode == 0
    log = (repo / "docs/CHANGELOG.md").read_text()
    write(repo, "docs/CHANGELOG.md", log.replace(old, new))
    commit(repo, "Altered fold.")
    result = check(repo)
    assert result.returncode == 1
    assert "missing from" in result.stderr


def test_a_nested_fragment_path_is_rejected(repo: Path) -> None:
    branch(repo)
    write(repo, "docs/changelog.d/sub/topic.md", fragment())
    commit(repo)
    result = check(repo)
    assert result.returncode == 1
    assert "sub/topic.md" in result.stderr


def test_show_and_fold_survive_a_renamed_feature_page(repo: Path) -> None:
    write(repo, "docs/changelog.d/one.md", fragment("composer", ENTRY))
    (repo / "docs/features/composer.md").rename(repo / "docs/features/writer.md")
    assert ENTRY in cli(repo, "show").stdout
    done = cli(repo, "fold", "--date", "2026-12-20")
    assert done.returncode == 0, done.stderr
    assert "### composer" in (repo / "docs/CHANGELOG.md").read_text()


@pytest.mark.skipif(shutil.which("just") is None, reason="just is not installed")
def test_just_changelog_check_covers_the_whole_branch(repo: Path) -> None:
    write(repo, "scripts/changelog.py", SCRIPT.read_text())
    commit(repo, "The script.")
    run_git(repo, "update-ref", "refs/remotes/origin/main", "main")
    branch(repo)
    write(repo, "docs/changelog.d/topic.md", fragment())
    commit(repo, "Fragment first.")
    write(repo, "scripts/tool.py", "print(2)\n")
    commit(repo, "Code second.")
    done = subprocess.run(
        [
            "just",
            "--justfile",
            str(ROOT / "justfile"),
            "--working-directory",
            str(repo),
            "changelog-check",
        ],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr


# ── the optional package public releases delete (2026-12-31) ─────────────────────────────────

PRIVATE_CODE = "packages/ae_private/src/ae_private/x.py"
PRIVATE_NOTE = "packages/ae_private/changelog.d/topic.md"
PUBLIC_NOTE = "docs/changelog.d/topic.md"


@pytest.mark.parametrize("note", [None, PRIVATE_NOTE])
def test_a_private_only_change_needs_no_fragment(repo: Path, note: str | None) -> None:
    branch(repo)
    write(repo, PRIVATE_CODE, "X = 1\n")
    if note:
        write(repo, note, fragment())
    commit(repo)
    assert check(repo).returncode == 0


@pytest.mark.parametrize("feature", ["sidebar", "none"])
def test_a_public_fragment_beside_only_private_files_is_refused(repo: Path, feature: str) -> None:
    branch(repo)
    write(repo, PRIVATE_CODE, "X = 1\n")
    write(repo, PUBLIC_NOTE, fragment(feature, ENTRY))
    commit(repo)
    got = check(repo)
    assert got.returncode == 1 and "packages/ae_private/changelog.d/" in got.stderr


def test_a_docs_edit_does_not_make_a_public_note_right(repo: Path) -> None:
    branch(repo)
    write(repo, PRIVATE_CODE, "X = 1\n")
    write(repo, "docs/other.md", "Text.\n")
    write(repo, PUBLIC_NOTE, fragment())
    commit(repo)
    got = check(repo)
    assert got.returncode == 1 and "packages/ae_private/changelog.d/" in got.stderr


@pytest.mark.parametrize("name", ["topic", "renamed"])
def test_a_private_note_never_moves_to_the_public_ones(repo: Path, name: str) -> None:
    write(repo, PRIVATE_NOTE, fragment())
    commit(repo)
    branch(repo)
    (repo / PRIVATE_NOTE).unlink()
    write(repo, PUBLIC_NOTE.replace("topic", name), fragment())
    write(repo, "scripts/tool.py", "print(4)\n")
    commit(repo)
    got = check(repo)
    assert got.returncode == 1 and "never moves here" in got.stderr


def test_a_private_note_is_not_added_to_an_older_public_one(repo: Path) -> None:
    write(repo, PRIVATE_NOTE, fragment("sidebar", ENTRY_2))
    with_old_fragment(repo, "old")
    (repo / PRIVATE_NOTE).unlink()
    write(repo, "docs/changelog.d/old.md", fragment("sidebar", ENTRY_2))
    commit(repo)
    got = check(repo)
    assert got.returncode == 1 and "never moves here" in got.stderr


def test_a_public_note_may_be_corrected_beside_a_private_edit(repo: Path) -> None:
    with_old_fragment(repo, "old")
    write(repo, "docs/changelog.d/old.md", fragment("sidebar", ENTRY_2))
    write(repo, PRIVATE_CODE, "X = 1\n")
    commit(repo)
    got = check(repo)
    assert got.returncode == 0, got.stderr


def test_private_and_public_code_together_still_need_the_fragment(repo: Path) -> None:
    branch(repo)
    write(repo, PRIVATE_CODE, "X = 1\n")
    write(repo, "scripts/tool.py", "print(2)\n")
    commit(repo)
    assert check(repo).returncode == 1
    write(repo, PUBLIC_NOTE, fragment())
    commit(repo)
    assert check(repo).returncode == 0


def test_a_fragment_may_move_into_the_private_notes_beside_code(repo: Path) -> None:
    with_old_fragment(repo, "old")
    write(repo, PRIVATE_NOTE.replace("topic", "old"), fragment())
    (repo / "docs/changelog.d/old.md").unlink()
    write(repo, "scripts/tool.py", "print(3)\n")
    commit(repo)
    got = check(repo)
    # The move is allowed, and the code beside it still needs its own fragment.
    assert got.returncode == 1 and "add one file" in got.stderr
    assert "not edited or deleted" not in got.stderr
    write(repo, PUBLIC_NOTE, fragment())
    commit(repo)
    assert check(repo).returncode == 0


def test_fold_leaves_the_private_notes_alone(repo: Path) -> None:
    write(repo, PRIVATE_NOTE, fragment("sidebar", ENTRY_2))
    write(repo, PUBLIC_NOTE, fragment())
    assert cli(repo, "fold", "--date", "2026-12-31").returncode == 0
    assert (repo / PRIVATE_NOTE).exists() and not (repo / PUBLIC_NOTE).exists()
    assert ENTRY_2 not in (repo / "docs/CHANGELOG.md").read_text()
