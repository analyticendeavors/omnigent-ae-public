#!/usr/bin/env python3
"""Changelog fragments (A1, 2026-12-15): check, show and fold. Standard library only.

Every pull request adds one file, docs/changelog.d/<branch>.md, instead of editing
docs/CHANGELOG.md, so two open PRs never collide on the changelog (a PR that changes only
packages/ae_private adds none there). The format is in
docs/changelog.d/README.md. A fold PR made before a public release moves the fragments
into docs/CHANGELOG.md and deletes them.

    changelog.py check [--base HEAD^1] [--head HEAD] [--author LOGIN] [--branch NAME]
    changelog.py show
    changelog.py fold [--date YYYY-MM-DD]

All three take --repo DIR (default: the repository this script lives in).
"""

from __future__ import annotations

import argparse
import datetime
import os
import re
import subprocess
import sys
from pathlib import Path

FRAGMENT_DIR = "docs/changelog.d"
CHANGELOG = "docs/CHANGELOG.md"
FEATURE_DIR = "docs/features"
FOLD_MARKER = "<!-- changelog-fold: new sections go below this line -->"

# Names that are not a docs/features page. The page names are read from the folder.
EXTRA_FEATURES = ("server", "runner", "deploy", "ci", "repo", "none")

ENTRY_SHAPE = (
    "Title (YYYY-MM-DD, patch NNNN or no core patch): what was wrong, the cause, what changed"
)
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*\.md$")
FEATURE_RE = re.compile(r"^feature: *(\S+) *$")
# Title (YYYY-MM-DD, patch part[, scope][, issue N]): body. This finds the date that opens
# the part; title_date() then matches its closing parenthesis, which may hold nested ones.
DATE_RE = re.compile(r" \((\d{4}-\d{2}-\d{2})(?=[,)])")

# A PR touching only these needs no fragment (adding one is still allowed).
EXEMPT_PREFIXES = ("docs/", "tests/", ".github/")

# The optional package that public releases delete. Its notes go to its own changelog.d, which
# fold never reads; a change made only there must not leave a public fragment behind.
PRIVATE_DIR = "packages/ae_private/"
PRIVATE_FRAGMENT_DIR = PRIVATE_DIR + "changelog.d/"


class Problem(Exception):
    """A rule failed; the message says what and how to fix it."""


def git(repo: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        encoding="utf-8",
        errors="surrogateescape",
    )
    if check and done.returncode != 0:
        raise Problem(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def feature_names(repo: Path) -> list[str]:
    folder = repo / FEATURE_DIR
    pages = sorted(p.stem for p in folder.glob("*.md") if p.name != "README.md")
    return pages + list(EXTRA_FEATURES)


def is_fragment_path(path: str) -> bool:
    return (
        path.startswith(FRAGMENT_DIR + "/")
        and path.count("/") == FRAGMENT_DIR.count("/") + 1
        and path != FRAGMENT_DIR + "/README.md"
    )


def split_paragraphs(text: str) -> list[str]:
    return [p.strip("\n") for p in re.split(r"\n[ \t]*\n", text.strip("\n")) if p.strip()]


def title_date(paragraph: str) -> str:
    """The date of a well-formed entry title, else "". Hard wraps do not matter."""
    text = " ".join(paragraph.split())
    for match in DATE_RE.finditer(text):
        depth = 0
        for index in range(match.start() + 1, len(text)):
            depth += {"(": 1, ")": -1}.get(text[index], 0)
            if depth == 0:
                if re.match(r": \S", text[index + 1 :]):
                    return match.group(1)
                break
    return ""


def parse_fragment(text: str, features: list[str] | None) -> tuple[str, list[str], list[str]]:
    """Return (feature, paragraphs, errors). features=None accepts any name (show and fold)."""
    errors: list[str] = []
    lines = text.split("\n")
    feature = ""
    match = FEATURE_RE.match(lines[0]) if lines else None
    if not match:
        errors.append("the first line must be `feature: <name>`")
    else:
        feature = match.group(1)
        if features is not None and feature not in features:
            errors.append(f"unknown feature `{feature}`; use one of: {', '.join(features)}")
    if len(lines) > 1 and lines[1].strip():
        errors.append("the second line must be blank")
    paragraphs = split_paragraphs("\n".join(lines[1:]))
    if not paragraphs:
        errors.append("add at least one entry paragraph after the blank line")
    for number, para in enumerate(paragraphs, 1):
        if para.lstrip().startswith("#"):
            errors.append(
                f"entry {number} starts with a Markdown heading; an entry is one plain paragraph"
            )
        elif feature != "none" and not title_date(para):
            errors.append(f"entry {number} must read `{ENTRY_SHAPE}`")
    return feature, paragraphs, errors


def changed_files(repo: Path, base: str, head: str) -> dict[str, str]:
    # -z: without it git quotes odd names, and a quoted path matches no rule.
    out = git(repo, "diff", "--name-status", "--no-renames", "-z", base, head)
    fields = out.split("\0")
    return {path: status[0] for status, path in zip(fields[::2], fields[1::2], strict=False)}


def check(repo: Path, base: str, head: str, author: str, branch: str = "") -> list[str]:
    features = feature_names(repo)
    files = changed_files(repo, base, head)
    problems: list[str] = []
    fragments = {p: s for p, s in files.items() if is_fragment_path(p)}

    for path, status in files.items():
        nested = (
            path.startswith(FRAGMENT_DIR + "/") and path.count("/") > FRAGMENT_DIR.count("/") + 1
        )
        if nested and status != "D":
            problems.append(
                f"{path}: fragments sit directly in {FRAGMENT_DIR}/; one in a subfolder "
                "is never shown or folded"
            )

    for path in fragments:
        if not NAME_RE.fullmatch(Path(path).name):
            problems.append(
                f"{path}: the file name must be the branch name with `/` turned into `-`, "
                "lower case, ending .md"
            )

    if CHANGELOG in files:
        # Rule 4: a fold or a correction touches nothing else.
        others = [p for p in files if p != CHANGELOG and not p.startswith(FRAGMENT_DIR + "/")]
        if others:
            problems.append(
                f"{CHANGELOG} may change only in a PR that changes nothing outside it "
                f"and {FRAGMENT_DIR}/ (this one also changes {', '.join(sorted(others))}). "
                f"Put your entry in {FRAGMENT_DIR}/<branch>.md and restore the file: "
                f"`git checkout origin/main -- {CHANGELOG}`."
            )
        new_log = set(split_paragraphs(git(repo, "show", f"{head}:{CHANGELOG}")))
        for path, status in sorted(fragments.items()):
            if status == "M":
                problems.append(f"{path}: a fold PR deletes fragments; it never edits one")
            elif status == "D":
                old = git(repo, "show", f"{base}:{path}")
                feature, paragraphs, _ = parse_fragment(old, features)
                if feature == "none":
                    continue
                for number, para in enumerate(paragraphs, 1):
                    if para not in new_log:
                        problems.append(
                            f"{path}: entry {number} was deleted but is missing from {CHANGELOG}"
                        )
            else:
                problems.extend(validate_added(repo, head, path, features))
        return problems

    # Rules 1 to 3.
    exempt_paths = all(
        p.startswith((*EXEMPT_PREFIXES, PRIVATE_DIR)) or ("/" not in p and p.endswith(".md"))
        for p in files
    )
    private = [p for p in files if p.startswith(PRIVATE_DIR)]
    public = [p for p, s in fragments.items() if s == "A"]
    # Files that need no note (docs, tests) do not make a public one right.
    if private and public and exempt_paths:
        problems.append(
            f"{', '.join(sorted(public))}: no code outside {PRIVATE_DIR} changes here, "
            f"and a fragment in {FRAGMENT_DIR}/ is published. Move the note to "
            f"{PRIVATE_FRAGMENT_DIR}."
        )
    # Any name, and an edit of an older public note too: the text is what must not move.
    changed = sorted(p for p, s in fragments.items() if s != "D")
    dropped = [p for p in private if p.startswith(PRIVATE_FRAGMENT_DIR) and files[p] == "D"]
    if changed and dropped:
        problems.append(
            f"{', '.join(changed)}: a note from {PRIVATE_FRAGMENT_DIR} never moves here. "
            f"To delete {', '.join(sorted(dropped))}, open its own PR."
        )
    revert = branch.startswith("revert-")
    added = [p for p, s in fragments.items() if s == "A"]
    reverted = []
    # A fragment moved into the optional package's own notes is not a removal of a note.
    moved = {
        p
        for p, s in fragments.items()
        if s == "D" and files.get(PRIVATE_FRAGMENT_DIR + Path(p).name) == "A"
    }
    for path, status in sorted(fragments.items()):
        if status == "A" or path in moved:
            continue
        if exempt_paths:
            # A correction or a removal on its own; an edit is still validated.
            if status != "D":
                problems.extend(validate_added(repo, head, path, features))
        elif status == "D" and revert:
            reverted.append(path)
        else:
            problems.append(
                f"{path}: an earlier PR's fragment is not edited or deleted beside code. "
                "To revert a PR, use a branch named revert-... (GitHub's Revert button does) "
                "and let the revert delete the fragment. To correct a fragment, open a PR "
                "that changes only docs/, tests/, .github/ or root Markdown files."
            )
    touched = any(s != "A" for p, s in fragments.items() if p not in moved)
    exempt = exempt_paths or author == "dependabot[bot]" or bool(reverted)
    if len(added) > 1:
        problems.append(
            f"this PR adds {len(added)} fragments ({', '.join(sorted(added))}); "
            "add exactly one and put every entry in it"
        )
    elif not added and not exempt and not touched:
        problems.append(
            f"add one file, {FRAGMENT_DIR}/<branch>.md: a `feature:` line, a blank line, then "
            f"`{ENTRY_SHAPE}`. A change with nothing to say uses `feature: none` and "
            f"one line of reason. See {FRAGMENT_DIR}/README.md."
        )
    for path in added:
        problems.extend(validate_added(repo, head, path, features))
    return problems


def validate_added(repo: Path, head: str, path: str, features: list[str]) -> list[str]:
    text = git(repo, "show", f"{head}:{path}")
    _, _, errors = parse_fragment(text, features)
    return [f"{path}: {e}" for e in errors]


def read_fragments(repo: Path) -> list[tuple[Path, str, list[str]]]:
    """Every fragment, for show and fold. An unknown feature name is only check's business:
    a renamed docs/features page must not stop either."""
    found = []
    for path in sorted((repo / FRAGMENT_DIR).glob("*.md")):
        if path.name == "README.md":
            continue
        feature, paragraphs, errors = parse_fragment(path.read_text(encoding="utf-8"), None)
        if errors:
            raise Problem(f"{path.relative_to(repo)}: " + "; ".join(errors))
        found.append((path, feature, paragraphs))
    return found


def cmd_show(repo: Path) -> int:
    rows = []
    for path, feature, paragraphs in read_fragments(repo):
        for para in paragraphs:
            rows.append((title_date(para), path.name, feature, para))
    rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
    if not rows:
        print("No unfolded changelog entries.")
        return 0
    for date, name, feature, para in rows:
        print(f"[{feature}] {name} {date}\n{para}\n")
    return 0


def cmd_fold(repo: Path, date: str) -> int:
    fragments = read_fragments(repo)
    if not fragments:
        print("Nothing to fold: docs/changelog.d has no fragments.")
        return 0
    log_path = repo / CHANGELOG
    log = log_path.read_text(encoding="utf-8")
    if log.count(FOLD_MARKER) != 1:
        raise Problem(
            f"{CHANGELOG} must contain the line `{FOLD_MARKER}` exactly once; "
            "add it above the first folded section."
        )
    groups: dict[str, list[tuple[str, str, str]]] = {}
    for path, feature, paragraphs in fragments:
        if feature == "none":
            continue
        for para in paragraphs:
            groups.setdefault(feature, []).append((title_date(para), path.name, para))
    section = [f"## {date}", ""]
    for feature in sorted(groups):
        section += [f"### {feature}", ""]
        for _, _, para in sorted(groups[feature], key=lambda r: (r[0], r[1]), reverse=True):
            section += [para, ""]
    head, _, tail = log.partition(FOLD_MARKER)
    log_path.write_text(
        head + FOLD_MARKER + "\n\n" + "\n".join(section).rstrip("\n") + "\n" + tail,
        encoding="utf-8",
    )
    for path, _, _ in fragments:
        path.unlink()
    folded = sum(len(p) for _, f, p in fragments if f != "none")
    print(
        f"Folded {folded} entries from {len(fragments)} fragments into {CHANGELOG} under {date}."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    sub = parser.add_subparsers(dest="command", required=True)
    p_check = sub.add_parser("check", help="what a pull request must carry")
    p_check.add_argument("--base", default="HEAD^1")
    p_check.add_argument("--head", default="HEAD")
    p_check.add_argument("--author", default="")
    p_check.add_argument("--branch", default="", help="the PR's head branch")
    sub.add_parser("show", help="print the unfolded entries, newest first")
    p_fold = sub.add_parser("fold", help="move the fragments into docs/CHANGELOG.md")
    p_fold.add_argument(
        "--date", default=datetime.datetime.now(tz=datetime.UTC).date().isoformat()
    )
    args = parser.parse_args(argv)
    repo = Path(args.repo)
    try:
        if args.command == "show":
            return cmd_show(repo)
        if args.command == "fold":
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
                raise Problem("--date must be YYYY-MM-DD")
            return cmd_fold(repo, args.date)
        problems = check(repo, args.base, args.head, args.author, args.branch)
    except Problem as error:
        problems = [str(error)]
    if not problems:
        print("Changelog check passed.")
        return 0
    annotate = os.environ.get("GITHUB_ACTIONS") == "true"
    for problem in problems:
        print(f"::error::{problem}" if annotate else f"error: {problem}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
