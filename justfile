# omnigent-ae task runner. Recipes mirror upstream's uv and pnpm conventions
# (upstream/justfile, upstream/CONTRIBUTING.md). CI calls these same recipes,
# so every command lives in exactly one place.

set shell := ["bash", "-euo", "pipefail", "-c"]

default:
    @just --list

# OMNIGENT_SKIP_WEB_UI: upstream's setup.py builds the web SPA during uv sync
# unless told not to, and nothing here serves the bundle. The AE package goes
# into that same venv, editable (packages/ae_private too, when the folder is there); `uv sync` prunes anything outside upstream's
# lock, so the install always follows it and setup is re-run after a sync.
#
# The lint group carries ruff (upstream runs it as .venv/bin/python -m ruff), so
# `just lint` uses upstream's own pinned ruff rather than whatever is on PATH.
#
# Submodule, upstream's locked test and lint environment, then the AE packages (editable).
setup:
    git submodule update --init
    cd upstream && OMNIGENT_SKIP_WEB_UI=true uv sync --locked --extra all --group test --group lint
    cd upstream && uv pip install -e ../packages/ae_omni_policies -e ../packages/ae_omni_extension $(if [ -d ../packages/ae_private ]; then echo "-e ../packages/ae_private"; fi)

# upstream.lock, .gitmodules, the checked-out submodule and patches/ must agree.
lock-check:
    scripts/check-lock.sh

# Apply patches/ onto the pinned tag in upstream/ (no-op when already applied).
patches-apply:
    scripts/apply-patches.sh

# Regenerate patches/ and upstream.lock from the commits in upstream/.
patches-export:
    scripts/export-patches.sh

# Fail if patches/ or upstream.lock drifted from upstream/ (what CI runs).
patches-check:
    scripts/export-patches.sh --check

# When another PR merges a patch first, an open PR's patch number goes stale. The
# fix was a hand rebuild: PR 129 went through it four times on 2026-10-18 and 19
# (0084 to 0097). This rebases the branch's fork commits onto the base's
# AE_BRANCH_SHA, re-exports, and rewrites the old number to the new one (0NNN and
# P<n>) only in lines the branch added to README.md, patches/README.md,
# docs/UPSTREAM-SYNC.md and this file, so the base's own references stay put.
# Rerun after resolving a rebase conflict in upstream/. Added 2026-10-20
# (https://github.com/analyticendeavors/omnigent-ae/issues/135).
#
# Rebase this branch's fork commits onto base's series, re-export, renumber the docs.
patches-rebase base="origin/main":
    scripts/rebase-patches.sh {{base}}

# Runs from upstream/ so the suite can reuse upstream's server fixtures
# (packages/ae_omni_policies/tests/conftest.py explains how).
#
# The AE packages' own suites, on upstream's venv and fixtures. Two invocations,
# not one: each package carries its own pytest config (rootdir and pythonpath).
#
# tests/deploy (Phase 6, 2026-09-23) holds deploy/ still without a Docker
# daemon or systemd: the compose override parsed and merged with upstream's
# file (`docker compose config` when the CLI is present), the four units
# through configparser, the scripts through `bash -n` and shellcheck, the
# publishing workflow against the repo's standards and actionlint. shellcheck
# and actionlint skip with a warning when absent; CI installs both.
#
# The policies and deploy suites run under pytest-xdist (2026-11-09):
# serially they were the whole critical path of CI (policies 510 s, deploy 79 s,
# about 46 s and 18 s on the 32-core box). The extension suite is 4 tests and
# stays serial; starting the workers would cost more than it saves.
# Deploy adds `-p no:playwright_visual_snapshot`: that plugin's session fixture
# deletes and recreates one shared folder in every worker, and under xdist the
# workers race on it (FileExistsError on every test of a worker). The policies
# suite loads upstream's tests/conftest.py, whose override gives each worker its
# own folder; tests/deploy does not load it and has no visual snapshots.
#
# Workers by runner (2026-12-24). RUNNER_ENVIRONMENT is set by GitHub Actions
# (`self-hosted`, which the box runners report, or `github-hosted`) and unset locally.
# - Box: 8. `auto` started 16 (the physical cores), and one policies suite then held
#   6.7 GB, against 5.3 GB with 12 and 4.1 GB with 8. Five runners share 32 GB, and
#   the kernel killed test processes at 7 moments from 2026-12-22 to 24.
# - GitHub: 2. Timed once on 2026-12-24 (run 51644990158): the policies suite took 37 m 55 s
#   and the whole step 42 m, all passed, against 45 to 51 m for that suite serially on
#   2026-12-21 to 24 and a 55-minute step limit. xdist was slower there with `auto` on
#   2026-11-09, likely because `auto` gave one worker on that 2-core machine; not confirmed.
# - Anywhere else: `auto`.
xdist_workers := if env_var_or_default("RUNNER_ENVIRONMENT", "") == "self-hosted" { "8" } else if env_var_or_default("RUNNER_ENVIRONMENT", "") == "github-hosted" { "2" } else { "auto" }

# The AE packages' suites, on upstream's venv and fixtures, then the deploy checks.
test:
    cd upstream && uv run --no-sync pytest ../packages/ae_omni_policies/tests -q -p no:cacheprovider -n {{xdist_workers}}
    cd upstream && if [ -d ../packages/ae_private/tests ]; then uv run --no-sync pytest ../packages/ae_private/tests -q -p no:cacheprovider -n {{xdist_workers}}; fi
    cd upstream && uv run --no-sync pytest ../packages/ae_omni_extension/tests -q -p no:cacheprovider
    cd upstream && uv run --no-sync pytest ../tests/deploy -q -p no:cacheprovider -p no:playwright_visual_snapshot -n {{xdist_workers}} ${DEPLOY_MARKER:+-m "$DEPLOY_MARKER"}

# Access broker (2026-12-24): the small Azure Function that runs listed jobs for a box with no
# rights of its own. Its own venv and hashed lock, apart from upstream's. Compile commands:
#   cd packages/ae_access_broker && uv pip compile --python-platform x86_64-manylinux_2_28 \
#     --generate-hashes --python-version 3.12 --only-binary :all: requirements.in -o requirements.lock
#   then the same with `-c requirements.lock requirements-runtime.in -o requirements-runtime.lock`
# pip-audit is advisory: it prints advisories and never fails the recipe.
#
# Install the access broker's locked environment and run its tests (nothing deploys it).
access-broker-test:
    cd packages/ae_access_broker && uv venv --python 3.12 --clear .venv
    cd packages/ae_access_broker && uv pip install --python .venv/bin/python --require-hashes --only-binary :all: -r requirements.lock
    cd packages/ae_access_broker && .venv/bin/python -m pytest -q -p no:cacheprovider
    -cd packages/ae_access_broker && .venv/bin/pip-audit --disable-pip -r requirements.lock --require-hashes || echo "pip-audit reported advisories or could not run (advisory only)"

# ruff.toml at the repo root carries the same rule set for tests/ and the
# scripts named here; each package keeps its own [tool.ruff].
#
# Ruff over the AE packages, tests/ and the Python scripts with upstream's ruff.
lint:
    cd upstream && uv run --no-sync ruff check ../packages ../tests ../scripts/ae-health.py ../scripts/docs-coverage.py ../scripts/leak-scan.py ../scripts/changelog.py
    cd upstream && uv run --no-sync ruff format --check ../packages ../tests ../scripts/ae-health.py ../scripts/docs-coverage.py ../scripts/leak-scan.py ../scripts/changelog.py

# Changelog fragments (2026-12-15, docs/changelog.d/README.md). `just changelog` prints the
# unfolded entries newest first; `just changelog-check` runs CI's check on every commit of this
# branch since it left origin/main; `just changelog-fold` is the once-per-public-release
# fold PR's one command: it moves every fragment into docs/CHANGELOG.md and deletes the files.
#
# Unfolded changelog entries, newest first.
changelog:
    python3 scripts/changelog.py show

# The pull request check from ci.yml, run over this branch's commits since origin/main.
changelog-check:
    python3 scripts/changelog.py check --base "$(git merge-base origin/main HEAD)" --head HEAD --branch "$(git branch --show-current)"

# Fold every fragment into docs/CHANGELOG.md under a dated section (`just changelog-fold 2026-12-20`).
changelog-fold date=`date +%F`:
    python3 scripts/changelog.py fold --date {{date}}

# Added 2026-10-28 (docs/LEAK-SCAN.md). `just leak-scan tree --ref HEAD` scans the committed
# tree; `just leak-scan diff --base origin/main --head HEAD` scans what a PR would add.
# Set AE_LEAK_DENYLIST_FILE (or pass --denylist-bundle FILE) to include the private
# denylist; without it only the generic classes run.
#
# Scan for internal identifiers: IPs, hosts, e-mail, home paths, ids, secrets, image metadata.
leak-scan *args:
    python3 scripts/leak-scan.py {{args}}

# Drops EXIF, XMP, IPTC, comments, PNG text chunks, unknown chunks and the colour profile;
# the pixels stay byte-identical.
#
# Strip metadata from images in place (lossless).
leak-strip *files:
    python3 scripts/leak-scan.py media --strip --ocr off {{files}}

# The hook is skipped by --no-verify and by a clone that never ran hooks-install; this
# recipe scans the push itself and refuses before anything leaves the box.
#
# Push a topic branch of upstream/ to the public fork, leak scan first.
fork-push branch *args:
    cd upstream && ../scripts/fork-push.sh {{branch}} {{args}}

# core.hooksPath is shared by every worktree of a clone, so run this in the clone you push
# from. upstream/ is its own repository, and its pushes are the ones that reach the public
# fork, so it gets the hook too.
#
# Point git's pre-push hook at scripts/hooks for this repository and for upstream/.
hooks-install:
    git config core.hooksPath "$(pwd)/scripts/hooks"
    git -C upstream config core.hooksPath "$(pwd)/scripts/hooks"

# Maintainer-only: needs node 22.6 or newer and a checkout of analyticendeavors/ae-claude-skills (private).
#
# Rebuild the golden note fixture from the task-store worker's own TypeScript.
golden-note skills:
    scripts/regen-golden-note.sh {{skills}}

# The nine triage-gate scenarios are the observer's fixtures; the harness
# owns the transcripts and the token expectations, this repo owns the
# canonical reply and the labels (Phase 4, 2026-09-23).
#
# Re-port the triage-gate scenarios from a checkout of ae-claude-skills.
triage-fixtures skills:
    scripts/port-triage-fixtures.py {{skills}}

# Needs node 22 and pnpm 11.15 (upstream's packageManager pin; `corepack enable`
# or `npm i -g pnpm@11.15.1`). Installs the web workspace from upstream's
# lockfile, then runs upstream's own lint and type-check over the whole SPA and
# vitest over the suites the patch series adds or touches. P1 (Phase 2,
# 2026-09-23): the AE helpers and components, every Sidebar suite (the patched
# file is upstream's most conflict-prone) and the extension navigation map.
# P2 (Phase 3, 2026-09-23): the extension host services (the server.request
# allowlist, the session projection with ae.* labels) and the SDK page drain.
# P4 (2026-09-24): the sidebar's Status submenu (AeStatusMenu).
# P5 (2026-09-24): the split view (AeSplitPage, its layout helpers) and the
# sidebar item that opens it (covered by the Sidebar suites).
# P6 (2026-09-24): the context ring's plan limits popover (AePlanLimits).
# P9 (2026-09-24): the same suite covers the full usage panel.
# P10 (2026-09-24): the split view's layout presets (the same two P5 suites).
# P11 (2026-09-25): Run on chat shell code blocks (block detection, the
# heredoc and quote guard, the danger list, the input registry, and a page
# test that a Run sends the exact bytes through TerminalView's WebSocket).
# P12 (2026-09-24): the PR cards in the session's GitHub panel and under chat
# messages (AePrCards, AeInlinePrCards, lib/aePrs.ts; the PullRequestPanel and
# BlockRenderer suites cover the two-line insertions; GithubPanel until v0.18.0).
# P11 fixes (patch 0013, 2026-09-25) ride the same three suites.
# P20 (2026-09-25): the review offer after a merge waits for the session's
# last open tracked pull request (lib/aeReviewOffer, and cases in the two
# card suites above).
# P21 (2026-09-25): the merge card's phone restyle and its segmented method
# control ride the AePrCards suite.
# P22 (2026-09-26): the one-row confirm step and the "Mark session done" label
# ride the AePrCards and AeInlinePrCards suites.
# P15 (2026-09-24): Tabler project icons (the lazy loaders against the real
# installed package, the renderer, the picker) and the upstream suites whose
# files it touches (ProjectIconPicker, ProjectRowIcon; Sidebar is above).
# P16 (2026-09-24): the terminal's touch Paste button (AeTerminalPaste; the
# TerminalView insertion is one render expression). P17 (2026-09-24), its
# review fixes, rides the same suite, which also mounts TerminalView.
# P23 (2026-09-27): the review fixes for P15 and P21/P22 ride the Tabler
# suites, AePrCards and the extension services suite (projects.test.ts).
# P24 (2026-09-27): the second review round rides the same Tabler suites; the
# test setup serves the icon set from disk (lib/aeTablerAssetFetch.disk.ts).
# P25 (2026-09-27): navigation.openExternal opens GitHub pull request and
# issue URLs (lib/aeExternalUrls, and a host services case that a GitHub URL
# opens and any other URL the host did not hand out is still refused).
# P26 (2026-09-27): the PR card's one status row rides the AePrCards and
# AeInlinePrCards suites.
# P27 (2026-09-27): openExternal's PopupBlocked rejection rides the
# extension services suite (useExtensionHostServices.aeGithub.test.tsx).
# P28 (2026-09-28): the recommended merge method on the confirm step rides the
# AePrCards suite.
# P30 (2026-10-13): team selection, per-model context and agent-switch refresh.
# P32 (2026-10-13): Auto mode and ready-agent recommendations exercise the same suites.
# P97 (2026-10-18): the token defrag tray (lib/aeTokenDefrag, components/AeTokenDefrag)
# and the held-ring case in the ComposerContextRing suite.
# P99 (2026-10-18): the fork dialog's Claude account row (AeForkClaudeAccount and the
# ForkSessionDialog suite); since v0.18.0 Switch harness and Change lead open that dialog.
# P100 (2026-10-19): the Triage card lists the notes saved on the session (the aeRail
# and aeRailTriage suites, already in the list).
# P117 (2026-10-20): shared Claude accounts in the picker (lib/aeSharedClaudeAccounts and
# the ClaudeAccounts suite; the AeForkClaudeAccount suite is already in the list).
# P123 (2026-10-20): prompt suggestions (lib/aeSuggestion, the store's aeSuggestion
# suite, and the composer's ghost text in ChatComposer.aeSuggestion).
# P212 (2026-10-27): the composer's action row marks itself tight in a narrow split
# pane (ChatComposer.test, which also holds the label collapse tests, and the
# aeComposerTight suite that reads the hide rules' real computed display).
# vitest is called through `pnpm exec`, not `pnpm run test -- paths`: the `--`
# reaches vitest as a literal argument, the filters are ignored and the whole
# SPA suite runs.
#
# CI runs both halves in one `web` job (`just web-lint`, then `just web-test`).
# It ran the suites as four parallel shards from 2026-10-20 to 2026-11-01; each
# shard repeated the install, so it cost more billed minutes than it saved.
# `shard` stays for local use (`just web-test 2/4`).
# The run sets --testTimeout=45000: Sidebar.test.tsx renders 110 rows and passed in 5s only on
# an idle machine; on a loaded box runner it timed out (2026-11-25). 15 s was still too short
# for a 2100 button page snapshot (2026-12-31).
#
# Lint, type-check and the vitest suites the patch series adds or touches (the list is the web-test recipe) in upstream's web workspace.
web-check: web-lint web-test

# tsc needs a little over 2 GB, which is Node's default limit on GitHub's small runners, where
# a failed box job is rerun: there it ran out of memory (2026-12-16). The box defaults to 4 GB.
#
# Upstream's lint and type-check over the whole web workspace.
web-lint:
    cd upstream && pnpm install --frozen-lockfile --filter web
    cd upstream && pnpm --filter web run lint
    cd upstream && NODE_OPTIONS=--max-old-space-size=4096 pnpm --filter web run type-check

# The vitest suites in the web-check list; `shard` is vitest's `--shard` (index/count).
web-test shard="1/1":
    cd upstream && pnpm install --frozen-lockfile --filter web
    cd upstream && pnpm --filter web exec vitest run --testTimeout=45000 --shard={{shard}} src/lib/aeLabels src/lib/aeSlotLimit src/lib/aeHeldMessages src/store/aeHeldBubbles src/lib/aeAppBadge src/lib/aeBadgeScope src/pages/settings/AeBadgeScopeSetting src/components/AeStatusIcon src/components/AeSlotsPill src/components/AeSessionChip src/shell/ChatHeader src/shell/HeaderConversationMenu src/shell/aePinFamily src/shell/AePinFamilyChoice src/lib/aePinnedOrder src/shell/Sidebar src/shell/AeStatusMenu src/extensions/ExtensionPrimaryNavigation src/lib/aeAttention src/components/AeAttentionBadge src/extensions/services src/extensions/rpc/validation.aeShare src/extensions/sdkSessions src/lib/aeSplitLayout src/lib/aeReadingFold src/pages/AeSplitPage src/components/AePlanLimits src/components/AeContextCategories src/components/aeContextUsage src/components/aeSessionContext src/components/AeTeamControl src/lib/aeTeam src/lib/aeTeamPresets src/store/chatStore.test src/lib/sessionsApi.test src/lib/aeRunCommand src/lib/aeTerminalInput src/components/AeRunCodeButton src/components/AePrCards src/components/AeInlinePrCards src/lib/aePrReceipt src/lib/aeReviewOffer src/shell/PullRequestPanel src/shell/ForkSessionDialog src/shell/AeForkClaudeAccount src/shell/ClaudeAccounts src/shell/AeClaudeAccountSubmenu src/lib/aeSharedClaudeAccounts src/lib/aeClaudeAccount src/shell/AeSwitchFamilyDialog src/shell/AeSessionClaudeAccountGroup src/components/blocks/BlockRenderer src/components/blocks/ApprovalCard src/components/blocks/AeApprovalPreview src/components/blocks/AeClampedMessage src/pages/ApprovePage src/lib/aeSlotsFull src/components/blocks/AeSlotsFullBody src/lib/aeTablerIcon src/components/AeTablerIconPicker src/components/ProjectIconPicker src/shell/ProjectRowIcon src/components/AeTerminalPaste src/lib/aeContextTone src/components/composer/ComposerContextRing src/pages/InboxPage src/lib/aeExternalUrls src/pages/ChatPage.composer src/pages/ChatPage.mention src/pages/ChatPage.statusLine src/components/AeFastMode src/lib/aeFastMode src/components/KeyboardShortcut src/shell/aeAgentsPaneModel src/shell/aeAgentsGraphLayout src/shell/AeAgentsSections src/shell/SubagentsPanel src/shell/SubagentsGraphView src/lib/aeSessionRail src/shell/AeSessionRail src/components/aeRail src/lib/aeRailTriage src/lib/aeRailScheduled src/lib/aeRailSentFiles src/lib/aeSessionActivity src/hooks/aeSessionActivityHooks src/components/AeSessionActivity src/components/AeSessionHoverStatus src/components/AePrLinkHoverCard src/lib/aeEffortDefault src/lib/aeSessionPeek src/lib/aeSuggestion src/store/aeSuggestion src/components/composer/ChatComposer.aeSuggestion src/components/composer/ChatComposer.test src/components/composer/AeGitModeChip src/components/composer/AeStartGitModeSwitch src/lib/aeGitMode src/lib/aeComposerTight src/lib/aeSpeechText src/lib/aeSpeakReplies src/hooks/useAeSpeakReplies src/components/AeSpeakRepliesButton src/lib/aeCloudVoice src/lib/aeAudioDevices src/lib/aeVoiceMode src/lib/aeVoiceEcho src/hooks/useVoiceDictationHotkey src/hooks/useAeVoiceMode src/lib/aeVoiceSnips src/hooks/useAeVoiceSnips src/lib/aeMicLevel src/lib/aeVoicePlayback src/lib/aeVoiceLog src/components/AeVoicePanel src/components/AeVoiceStartButton src/hooks/useAeVoiceTyping src/hooks/useAeVoiceStart src/components/ComposerMicButton src/store/aeLastEventAt src/components/SessionStateBadge src/pages/settings/AeChatSettingsSection src/shell/settingsNav src/pages/SettingsPage.test src/shell/AppShell.aeSessionRail src/lib/aeActiveTurn src/components/chat/Transcript.activeTurn src/components/chat/Transcript.noSpacer src/components/chat/Transcript.secret src/components/aeSecret src/lib/aeSecretRequest src/components/chat/Transcript.access src/components/aeAccess src/pages/ChatPage.historyLoad src/lib/aePolicyEdit src/components/AePolicyEditButton src/pages/PoliciesPage src/hooks/useDefaultPolicies src/lib/aeTokenDefrag src/components/AeTokenDefrag src/lib/aeSessionOrder src/lib/aeTriage src/lib/aeFamily src/lib/sidebarViewPreferences src/hooks/useAeSidebarOrder src/shell/aeSidebarStore src/pages/settings/AeSessionListSetting src/lib/aeClaudeConnectors src/lib/aeBoxSignIn src/components/aeConnectors src/hooks/useAeClaudeConnectors src/pages/settings/AeClaudeConnectorsCard src/pages/settings/SettingsAiAccountsSection src/lib/aeClaudeModels src/hooks/useAeModelWatch src/shell/NewChatDialog.test src/shell/NewChatDialog.flow src/hooks/useHosts src/hooks/useAePickedClaudeAccount src/hooks/useAeSwitchClaudeAccount src/lib/aeActionDock src/components/AeActionDock src/lib/aeCompactPlan src/lib/aeQueuePersist src/lib/aeLimitGate src/lib/aeRoles src/pages/settings/AeRolesSettingsSection src/lib/aeStartOn src/lib/aeSessionRoles src/hooks/useAeSessionPreset src/hooks/useIdleNotifications src/lib/aeLeadModel src/lib/aeReviewers src/pages/settings/AeReviewerRows src/hooks/useAeReviewerAgents src/pages/settings/AePresetInsightsBlock src/lib/aeSettingHints src/components/AeHint src/lib/aeCodexModels src/lib/aeModelFold src/pages/settings/AeFoldPicker src/lib/aeModelUpdates src/pages/settings/AeModelUpdates src/components/AeModelChangeBand src/lib/aeLeadRowSlots src/lib/aeSpendDisplay src/pages/settings/AeSpendDisplaySetting src/lib/aeModelChange src/lib/aeSessionLinks src/components/blocks/ChatMarkdown src/components/blocks/AeChatWorkspaceImage src/components/ai-elements/aeChatImages src/lib/aeChatImageCache src/components/blocks/AeSessionLink src/components/blocks/AeChatFileActions src/lib/aePasteRepair src/hooks/useComposerAttachments src/lib/aeFamilyPrompts src/lib/aeChoiceButtons src/lib/aeTypedAnswer src/components/blocks/AeChoiceButtons src/lib/aeMasterCard src/lib/aeSafeReading src/lib/aeAskCard src/components/blocks/AeQuestionCard src/components/blocks/AeAskCard src/lib/aeFixCard src/components/blocks/AeFixListCard src/lib/aeFinishedCard src/components/blocks/AeFinishedListCard src/lib/aeQueueCard src/lib/aeServerNote src/components/blocks/AeServerNoteCard src/components/blocks/AeQueueCard src/pages/settings/AeChildPromptSettings src/lib/aeBuildCheck src/components/AeReloadNotice src/hooks/useBrowserAgentRelay src/components/BrowserPane/BrowserPane.test src/hooks/useBrowserTabs src/lib/aeBrowserRevealAgentTab src/lib/aeBrowserTypedAction src/lib/aeProgress src/hooks/useAeProgress src/components/aeProgress src/lib/aeWaitingCards src/lib/aeWaitingPoll src/lib/aeWaitingRefresher src/lib/aeWaitingRefused src/lib/aeOneList src/lib/aePromptItem src/lib/aeStoppedDismiss src/lib/aeStoppedRow src/lib/aeStoppedSent src/lib/aeComposerAnswer src/lib/aeWaitingRound3 src/lib/aeQueuedActions src/pages/QueuedMessagesStrip src/hooks/SessionUpdatesProvider.aeCards src/hooks/useAeClosedCards src/hooks/useSessionState src/lib/aeRailChildChats src/canvas/SessionCard src/lib/aeChoiceCard src/lib/aeRevealTop src/hooks/useAeRevealTop src/hooks/useAeArmed src/components/blocks/AeActionTile src/components/blocks/AeAnsweredLine src/lib/aeReadFirst src/lib/aeJumpPill src/lib/aeJumpToCard src/lib/aeWaitingHold src/lib/aeRowsSeen src/hooks/useAeStepIntoView src/components/blocks/AeReadFirst src/lib/aeExplainMore src/components/blocks/AskUserQuestionForm src/components/chat/CodexQuestionCard src/components/blocks/AeOptionTile src/components/blocks/AeApprovalSummary src/lib/aeApprovalSummary src/lib/aePermissionActions src/components/blocks/AePermissionClicks src/lib/aeApprovalToast src/hooks/useAeAiSummary src/hooks/useApproveHotkey src/lib/sse src/components/AeDockChildPrompt src/lib/blockStream src/lib/renderItems src/lib/aeCardKeys src/hooks/useAeCardKeys src/components/blocks/AeCardKeys.cards src/lib/aePairAllow src/lib/aePairNote src/components/blocks/AePairAllowTile src/components/chat/AePairNote

# The page's bundle is committed (upstream's asset resolver reads it from the
# installed package, and the image needs no Node), so the build must be
# reproducible: install from the lockfile, build, and fail on any difference
# from what is in git. The SDK is upstream's private workspace package,
# reached by the path alias in web/vite.config.ts. Added 2026-09-23 (Phase 3).
# The page's vitest suite (web/test, jsdom: the lot's Resume flow and card
# toggle) runs before the build, so CI's web job covers it (2026-09-24).
#
# The streams site's page (2026-12-11) is a second build into streams/; the check covers both folders, and an
# untracked built file fails it too.
#
# packages/ae_private/web, when there, is type-checked, tested and built the same way into its own complete
# bundle (packages/ae_private/dist), with the shared web folder's node_modules (2026-12-31).
#
# Type-check and test the Parking Lot page, rebuild its bundle, fail if the committed dist drifted.
ext-build:
    cd packages/ae_omni_extension/web && pnpm install --frozen-lockfile
    cd packages/ae_omni_extension/web && pnpm run type-check
    cd packages/ae_omni_extension/web && pnpm run test
    cd packages/ae_omni_extension/web && pnpm run build
    if [ -d packages/ae_private/web ]; then cd packages/ae_omni_extension/web && pnpm exec tsc --noEmit -p ../../ae_private/web/tsconfig.json && pnpm exec vitest run -c ../../ae_private/web/vitest.config.mts && pnpm exec vite build -c ../../ae_private/web/vite.config.mts && node scripts/ensure-newline.mjs; fi
    git diff --exit-code -- packages/ae_omni_extension/src/ae_omni_extension/dist packages/ae_omni_extension/src/ae_omni_extension/streams
    test -z "$(git status --porcelain -- packages/ae_omni_extension/src/ae_omni_extension/dist packages/ae_omni_extension/src/ae_omni_extension/streams)"
    if [ -d packages/ae_private/web ]; then git diff --exit-code -- packages/ae_private/dist && test -z "$(git status --porcelain -- packages/ae_private/dist)"; fi

# upstream's own diagnostic for the installed extension: manifest accepted,
# bundle resolved from the package (`setup` installs it editable).
#
# `omni extensions doctor` for the Parking Lot page, in upstream's venv.
ext-doctor:
    cd upstream && uv run --no-sync omni extensions list
    cd upstream && uv run --no-sync omni extensions doctor analyticendeavors.parking-lot

# The upstream suites the AE layer leans on, run inside our pinned tree, plus
# the suite patch P3 adds (tests/server/test_item_observers.py, Phase 4,
# 2026-09-23): the registry the AE observer hooks is upstream code, so its
# tests ride with upstream's, not with the AE packages'.
#
# tests/inner runs in a second pytest process (2026-10-19). Importing
# tests/inner/conftest.py arms faulthandler.dump_traceback_later(90,
# repeat=True), and that dump walks every thread's frames without the GIL, so
# when it lands mid-test it can segfault the run (exit 139, no traceback). The
# combined run passed 90 seconds on GitHub runners and crashed about one run in
# six; the inner files alone finish well inside the first 90 seconds. New
# tests/inner files go on the second line.
upstream-smoke:
    cd upstream && uv run --no-sync pytest tests/policies tests/extensions tests/server/test_item_observers.py tests/server/test_ae_turn_edges.py tests/server/test_ae_prompt_running.py tests/server/test_elicitation_observers.py tests/server/scheduled/test_retention.py tests/server/scheduled/test_task_project.py tests/server/test_host_connect_observers.py tests/server/test_identity_migration.py tests/server/test_identity_migration_extra.py tests/server/integration/test_ae_team.py tests/runner/test_ae_fast_mode.py tests/runner/test_ae_context_usage.py tests/runner/test_ae_launch_effort.py tests/server/routes/test_ae_context_usage_routes.py tests/server/routes/test_ae_mcp_status_routes.py tests/server/routes/test_ae_session_activity.py tests/server/routes/test_ae_fast_mode_routes.py tests/server/test_openapi_drift.py tests/server/routes/test_ae_fork_claude_account.py tests/onboarding/test_ae_shared_claude_accounts.py tests/onboarding/test_claude_accounts.py tests/server/test_ae_child_model.py tests/harnesses/claude_native/forwarder/test_ae_subagent_model.py tests/harnesses/claude_native/test_framework_context_gate.py tests/harnesses/claude_native/forwarder/test_status.py tests/server/routes/test_ae_default_policy_params.py tests/server/routes/test_default_policies.py tests/server/integration/test_default_policy_routes.py tests/stores/test_ae_update_default_factory_params.py tests/harnesses/claude_native/test_ae_launch_account.py tests/runner/test_app_claude_native_launch_args.py tests/harnesses/claude_native/forwarder/test_ae_prompt_suggest.py tests/harnesses/codex_native/forwarder/test_ae_prompt_suggest.py tests/server/integration/test_ae_session_suggestion.py tests/runner/test_ae_gh_auth_cache.py tests/server/integration/test_ae_permission_preview_cap.py tests/server/integration/test_sessions_permission_request_hook.py tests/server/test_antigravity_elicitation.py tests/server/integration/test_sessions_ae_explain_more.py -q -m "not databricks"
    cd upstream && uv run --no-sync pytest tests/inner/test_ae_team.py tests/inner/test_ae_notice_golden.py tests/inner/test_native_attachments.py tests/inner/test_codex_native_executor.py -q -m "not databricks"

# OMNIGENT_EXTENSION_DEV_BUNDLES points the server at the extension's package
# root on disk, so a `just ext-build` is picked up on the next start without a
# reinstall (upstream/docs/extending/browser_extensions.md, "Development
# override"). The value is read once at startup and logs a warning; it is a
# local convenience, never a deployment setting.
#
# Run the server locally with the AE layer and the Parking Lot page loaded.
dev:
    cd upstream && OMNIGENT_EXTENSION_DEV_BUNDLES="{\"analyticendeavors.parking-lot\": \"$(pwd)/../packages/$(if [ -d ../packages/ae_private/dist ]; then echo ae_private; else echo ae_omni_extension/src/ae_omni_extension; fi)\"}" uv run --no-sync omnigent server --config ../config/server.yaml

# Two-stage image: upstream's server image from the patched tree, then the AE layer.
image:
    docker build -f upstream/deploy/docker/Dockerfile -t omnigent-ae-base:local upstream
    docker build -f deploy/Dockerfile --build-arg BASE=omnigent-ae-base:local -t omnigent-ae:local .

# The image must run the pinned version, list the Parking Lot extension with its
# bundle resolved, and import the AE packages.
image-smoke:
    docker run --rm omnigent-ae:local omni --version
    docker run --rm omnigent-ae:local omni extensions list | grep -F analyticendeavors.parking-lot
    docker run --rm omnigent-ae:local omni extensions doctor analyticendeavors.parking-lot
    docker run --rm omnigent-ae:local python -c "import ae_omni_policies; print('ae_omni_policies', ae_omni_policies.__version__)"
    docker run --rm omnigent-ae:local python -c "import ae_omni_extension; print('ae_omni_extension', ae_omni_extension.__version__)"

# Move the pin to a newer upstream release tag (procedure: docs/UPSTREAM-SYNC.md).
sync tag:
    scripts/sync-upstream.sh {{tag}}

# Scheduled tasks are rows created through POST /v1/scheduled-tasks, not
# config, so the shutdown note is seeded by name (create or patch, never a
# duplicate; a paused task stays paused) and the retired "AE steward" is deleted. Identity is the token
# `omnigent login <url>` stored, or OMNIGENT_TOKEN. The agent must be
# registered first (OMNIGENT_BUILTIN_AGENT_DIRS, config/server.yaml), or the
# seed stops and says so. Phase 5, 2026-09-23.
#
# Create or update the "AE shutdown note" scheduled task; delete the retired "AE steward".
schedules-seed url:
    cd upstream && uv run --no-sync python ../scripts/seed-schedules.py {{url}}

# Save the Triage card's note for every Absorbed: and UNFILED line a session counted
# before the observer saved notes (2026-10-19). Run once after that deploy; it writes
# only missing notes, so a second run writes nothing. Identity as schedules-seed.
triage-notes-backfill url:
    cd upstream && uv run --no-sync python ../scripts/backfill-triage-notes.py {{url}}

# /v1/ae/health sits behind the login like every /v1/ae route, so a bare curl
# answers 401 in accounts mode; this sends the token `omnigent login` stored
# for the URL (or OMNIGENT_TOKEN). The runbook's last step (deploy/README.md).
# Phase 6, 2026-09-23.
#
# GET /v1/ae/health on the server at U with the stored login; exit 1 unless ok.
ae-health url:
    cd upstream && uv run --no-sync python ../scripts/ae-health.py {{url}}

# The feature docs keep up once per public release, never on every merge (2026-10-22):
# the public release's prepare step runs this check on the tag it publishes.
#
# Core patches since the release tag T that no page under docs/features covers; exit 1 if any.
docs-coverage since:
    cd upstream && uv run --no-sync python ../scripts/docs-coverage.py --since {{since}}
