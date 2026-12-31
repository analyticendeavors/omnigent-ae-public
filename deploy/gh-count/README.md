# Counting the box's gh commands

GitHub gives an account 5,000 REST and 5,000 GraphQL calls an hour, and the server, every chat and every script on the box share one account. On 2026-12-23 the GraphQL calls ran out and nobody could say who had used them, because `gh` leaves no trace. This wrapper sits in front of `gh`, leaves one line per command and then becomes `gh`, so the [GitHub limit badge](../../docs/features/pull-requests.md) can name the biggest callers. It counts and refuses nothing.

- **What is kept:** `~/.omnigent-ae-auto-update/gh-calls/<hour>` (UTC, mode 0600), one line per command: the time, the chat's id or `-`, and a kind from the list below. Never an argument, a repository, a text or a token. Files go after two days, and one hour stops at about 1 MB. The server container sees the folder read only, as it sees the deploy state beside it.
- **What gh notices:** the line is written first, in a subshell of its own, and then the wrapper replaces itself with `gh` (`exec`). No process stays in between, so arguments, input, output, terminal, signals and exit code are `gh`'s own. If the counting fails (no folder, a full disk, a pipe or a link in place of the file), `gh` runs uncounted. One difference: the shell drops environment variables whose names are not plain words, such as an exported bash function.
- **What it costs:** about 3 ms a command (2026-12-23, median of 60). A first version kept `gh` as a child process, to note whether it worked, and took up to 18 ms.
- **Putting it in:** [`install.sh`](install.sh), which [`deploy/install-host.sh`](../install-host.sh) runs with each host rebuild. It never moves or runs the real `gh`: it takes the place of a link to it, or goes in a folder that comes earlier on the host's `PATH`. It first has to pass a try with a stand-in. When another `gh` comes first on the `PATH` later, the next install takes the old wrapper out before it puts in the new one.
- **The way back:** `deploy/gh-count/install.sh --remove` puts the link back, deletes the counts and keeps later deploys from putting the wrapper in; `--on` undoes that. It also works after an install that was broken off. `AE_GH_COUNT=0` in front of one command skips the count for it.

## The kinds

Sorted by what `gh` 2.103.0 sent to a stand-in server on 2026-12-23.

| Kind | Counted as | Commands |
|---|---|---|
| `pr view`, `pr checks`, `pr other`, `issue` | GraphQL | `pr`, `co`, `issue` |
| `api graphql` | GraphQL | `api graphql` |
| `other graphql` | GraphQL | `org`, `project`, `discussion`, `status`; `list` of `gist`, `label`, `release` and `ruleset`; `repo view`, `list`, `clone`, `create`, `sync`, `archive`, `unarchive`; `search issues` and `search prs` (one GraphQL question before the search) |
| `api rest`, `other` | REST | `api`, and all the rest: `run`, `workflow`, `cache`, `secret`, `variable`, the other verbs of `repo`, `release`, `label`, `gist` |
| `local` | not counted | `version`, `help`, `config`, `alias`, `auth token` and the like, which ask nothing; the other searches, which have a limit of their own at GitHub |

## What stays a guess

- The numbers are estimates. One command is one line, however often it asks (`gh pr checks --watch`), and one that failed counts too.
- Commands that use both counters count once, for one of them: `release view`, `edit`, `upload`, `download` and `delete`, `run view`, `repo view`, `repo sync`, `status`, `pr diff`. `gh api` with a search or `rate_limit` address counts as REST. Aliases and extensions count as `other`; so does `agent-task`, which was not measured.
- Whose chat it was: the id of the chat a terminal was opened for, when there is one, else the id of the chat the runner was started for. A helper that works inside its parent's runner without a terminal of its own counts for the parent, and a terminal handed to another chat still counts for the first.
- Any process of the box's user can write lines of its own. The counts are for finding out who used the limit, never for deciding what somebody may do.
- `ae-merge` and anything else that names the real `gh` by its path is not counted.

Files: [`gh.sh`](gh.sh) is the wrapper. The tests are in [`tests/deploy/test_gh_count.py`](../../tests/deploy/test_gh_count.py).
