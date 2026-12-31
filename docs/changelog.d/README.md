# Changelog fragments

Every pull request adds one file here, named for its branch with `/` turned into `-`
(`docs/changelog.d/a1-changelog-fragments.md`), and never edits `docs/CHANGELOG.md`. Two open
PRs therefore never collide on the changelog. Chosen 2026-12-15 after 89 of the last 100
commits edited that one file. A branch name used again takes a suffix (`<branch>-2.md`).

## Format

A `feature:` line, a blank line, then one paragraph per entry:

```
feature: pull-requests

A Merge for me press leaves Your move at once (2026-12-14, patches `0742` and `0743`): after a successful press ...
```

- `feature:` is the name of a page in `docs/features/` (such as `sidebar`, `composer`,
  `admin-center`), or `server`, `runner`, `deploy`, `ci`, `repo` or `none`. The check reads the
  page names from the folder, so a new page needs no list edit.
- An entry is one plain paragraph, no Markdown heading: `Title (YYYY-MM-DD, patch NNNN or no
  core patch[, scope][, issue N]): what was wrong, the cause, what changed`. A PR with three
  patches writes three paragraphs in its one file. Review rounds go in the same file.
- Pull requests and issues carry their full URL.
- `feature: none` plus one line of reason is for a PR with nothing to say. The fold drops it, so
  the reason must be real.
- A PR that changes only `docs/`, `tests/`, `.github/` or root Markdown files needs no fragment.
  Such a PR may also correct or delete an earlier, unfolded fragment; an edit is checked.
- To revert a PR, use a branch named `revert-...` (GitHub's Revert button does). It may delete
  the reverted PR's fragment and then needs no new one. It may not edit one.

## What CI checks

`just changelog-check` runs the same check as the `patches` job (`scripts/changelog.py check`)
over the branch's commits since it left `origin/main`. A PR adds exactly one valid fragment,
directly in this folder, and touches no other (except as above); `docs/CHANGELOG.md` changes
only in a fold PR that changes nothing else. Every entry of a deleted fragment must then appear
in the changelog exactly, spacing and line breaks included.

## Folding

Once per public release, before the release tag, `just changelog-fold` writes one dated section
into `docs/CHANGELOG.md`, grouped by feature with the entry text unchanged, and deletes the
fragments it used. It goes in as a normal PR. Between folds, `just changelog` prints the
unfolded entries, newest first. A fragment that merges while a fold PR is open survives: the
fold deletes only the files it listed.
