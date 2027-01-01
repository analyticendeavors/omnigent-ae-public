# Core patch series

The only changes ever made to OmniGent's own code live here, as `git format-patch`
output. `upstream/` is a submodule pointing at the fork branch
`analyticendeavors/omnigent@ae/vX.Y.Z`, which is the upstream release tag plus these
commits, one commit per patch. This directory is the reviewable form of that branch;
CI regenerates one from the other and fails on drift.

Conventions:

- File names come from `git format-patch`: `NNNN-<slug>.patch`, numbered in apply
  order. Never rename or hand-edit a `.patch`; change the commit on the fork branch and
  run `just patches-export`.
- One commit per patch. Commit subjects start with `[ae-patch]` so they stand out in
  the fork's history and in `git log upstream/`.
- Logic goes in new files; a patch touches an upstream file in as few lines as it can
  (the target is six or fewer for the churn-heavy files), so the series keeps
  applying across weekly upstream releases.
- Subjects are unnumbered: `scripts/export-patches.sh` runs `git format-patch
  --no-numbered`, so a Subject reads `[PATCH] [ae-patch] ...` and never `[PATCH 12/759]`.
  The total used to change with every new patch and rewrote every file in every patch PR
  (2026-12-15). File names keep their `NNNN-` prefix, which sets the apply order.
- `upstream.lock` records the pinned tag and the fork branch head. The patch count is
  not stored: every script counts `patches/*.patch` (`count_patches` in
  `scripts/_lib.sh`), so two patch PRs no longer collide on it. `scripts/check-lock.sh`
  refuses a lock whose `AE_BRANCH_SHA` is not the submodule's HEAD.

Planned series (the original plan, kept for the record):

1. `0001` web: `ae.status` icon on session rows and a "Slots n/3" pill.
2. `0002` extensions: a `server.request` capability plus `labels` on session summaries.
3. `0003` server: an item-observers registry so the AE observer can read assistant items.
4. `0004` web: a Status submenu on the sidebar session menu that sets `ae.status`
   (added 2026-09-24, after the first live deploy; not in the handoff's plan).
5. `0005` web: a split view that shows up to four sessions side by side (added
   2026-09-24; not in the handoff's plan).
6. `0006` web: a plan limits popover behind the composer's context ring (added
   2026-09-24; not in the handoff's plan).
7. `0007` web: the sidebar's slots row named Dashboard, and a slots chip in the
   session header (added 2026-09-24 after the dashboard review; not in the
   handoff's plan).
8. `0008` web: the slot count on the installed app's icon (added 2026-09-24; not in
   the handoff's plan).
9. `0009` web: the full usage panel in the plan limits popover (added 2026-09-24; not
   in the handoff's plan).
10. `0010` web: layout presets for the split view (added 2026-09-24; not in the
    handoff's plan).
11. `0011` web: a Run button on chat shell code blocks that pastes the block into the
    session's shell (added 2026-09-25; not in the handoff's plan).
12. `0012` web: a merge card per tracked pull request in the session's GitHub panel
    and under the chat message that names it (added 2026-09-24; not in the handoff's
    plan).
13. `0013` web: fixes to `0011` found in review after it merged (added 2026-09-25).
14. `0014` web: every slot count takes the limit from `GET /v1/ae/capacity` (the
    server's `AE_SLOT_LIMIT`) instead of a constant 3, so the cap is one setting in
    `config/server.env` (added 2026-09-24; AE files only, no upstream file touched).
15. `0015` web: project icons from Tabler Icons (tabler.io/icons) instead of emojis,
    stored as `tabler:<name>` (added 2026-09-24; not in the handoff's plan).
16. `0016` web: a Paste button on the web terminal for touch devices (added
    2026-09-24; not in the handoff's plan).
17. `0017` web: fixes to `0016` found in review (added 2026-09-24).
18. `0018` web: the context ring colored as the window fills, and a caption and
    colors on the popover's prompt cache bar (added 2026-09-24; not in the
    handoff's plan).
19. `0019` web: the Inbox card title truncates instead of overlapping on a phone
    (added 2026-09-25; a fix to upstream's own page, not in the handoff's plan).
20. `0020` web: a PR card offers Review after a merge only when no other tracked
    pull request of the session is still open (added 2026-09-25; a fix to `0012`).
21. `0021` web: the merge card restyled for phones, with the merge method as a
    segmented control (added 2026-09-25; a restyle of `0012`, no upstream file
    touched).
22. `0022` web: the merge confirm step on one row, and the review offer relabelled
    "Mark session done" (added 2026-09-26).
23. `0023` web: fixes to `0015`, `0021` and `0022` found in a post-merge review
    (added 2026-09-27).
24. `0024` web: fixes to `0023`'s icon loader from the review of its pull request
    (added 2026-09-27).
25. `0025` web: `navigation.openExternal` also opens a github.com pull request or
    issue URL, so the Dashboard's cards open GitHub instead of copying the link
    (added 2026-09-27; not in the handoff's plan).
26. `0026` web: a pull request card's chips, outcome and action on one wrapping row,
    without GitHub's merged echo (added 2026-09-27; a restyle of `0012`, no upstream
    file touched).
27. `0027` web: `navigation.openExternal` rejects with `PopupBlocked` when the browser
    blocked the new tab (added 2026-09-27; a fix to `0025` from the review of its pull
    request).
28. `0028` web: the merge confirm step opens on the method the server recommends and
    tags it, with the reason under the question (added 2026-09-28; a change to `0012`'s
    own files, no upstream file touched).

The series was empty through Phase 1; `0001` landed with Phase 2, `0002` with
Phase 3 and `0003` with Phase 4 (all 2026-09-23). Adding a patch: commit on `upstream/` (detached from the
tag, or on the fork branch), `just patches-export`, commit the new `.patch` and the
updated `upstream.lock` and submodule pointer together, and push the fork branch.
When another PR merges a patch first, `just patches-rebase` moves this branch's
commits onto main's series and renumbers its patches in the docs (2026-10-20).

`0002` touches upstream's extension seam in one line per file where it can
(`omnigent/extensions/api.py`, `web/src/extensions/services/registry.ts`) and keeps
the allowlist in a new file, `web/src/extensions/services/serverRequest.ts`; the
Parking Lot page (`packages/ae_omni_extension`) is the only caller. Two tests
upstream owns had to change with it: the exact-key assertion on the session
projection and the permission enumeration in `tests/extensions/test_registry.py`.

`0003` is one new file (`omnigent/server/item_observers.py`: `register_item_observer`,
`notify_items_persisted`, fire-and-forget with logged exceptions) and two lines in each
of its call sites, the import and the call: `orchestration.py` after the append in
`_persist_external_conversation_item` (native sessions) and `helpers.py` after the
assistant segment append in `_flush_relay_text` (relay harnesses). Its tests are
`tests/server/test_item_observers.py`, which `just upstream-smoke` runs. With no
observer registered the server behaves exactly as before, so the patch carries no
behaviour of its own; `packages/ae_omni_policies/src/ae_omni_policies/observer.py` is
the only registrant.

`git am` in `scripts/apply-patches.sh` drops the `[ae-patch]` subject prefix when it
re-applies a patch onto the pristine tag (it strips every leading bracket unless told
to keep them); CI compares trees, not commit ids, so this is cosmetic until a sync
rebuilds the fork branch from the series.

`0004` (2026-09-24) is one new file, `web/src/shell/AeStatusMenu.tsx`, and eight lines
in `web/src/shell/Sidebar.tsx`: the import and the owner-gated `<AeStatusMenu>` in
`ConversationMenuItems`, above the Stop / Archive / Delete group, so the kebab and the
right-click menu both carry it. The extension SDK offers only page and primary
navigation contributions, so a menu item cannot come from the Parking Lot extension.
Its tests are `web/src/shell/AeStatusMenu.test.tsx` and four cases added to `0001`'s
`Sidebar.aeStatus.test.tsx`; `just web-check` runs both.

`0005` (2026-09-24) is the split view: new files `web/src/lib/aeSplitLayout.ts` (the
layout, its URL and storage round trip), `web/src/pages/AeSplitPage.tsx` (the page)
and `web/src/shell/AeSplitMenuItem.tsx` (the menu item), and ten lines in three
upstream files: `App.tsx` (the import and a `/split` route outside `AppShell`, so the
page has no sidebar of its own), `Sidebar.tsx` (the import and the item after P4's
Status submenu) and `AppShell.tsx` (the import and one condition in
`initialSidebarOpen`, so a pane frame starts with its sidebar closed). Its tests are
`aeSplitLayout.test.ts`, `AeSplitPage.test.tsx` and three cases added to
`Sidebar.aeStatus.test.tsx`; `just web-check` runs all three. Upstream is building its
own split view (https://github.com/omnigent-ai/omnigent/pull/6758, a draft on
2026-09-24); when a tag ships it, drop this patch in that sync.

`0006` (2026-09-24) is one new file, `web/src/components/AePlanLimits.tsx` (with its
vitest suite, run by `just web-check`), and two lines in `web/src/pages/ChatPage.tsx`:
the import and `<AePlanLimitsPopover />` beside the composer's context ring. Through
v0.13.0 it was six lines wrapping the ring; v0.15.0 moved the ring into the workspace
bar as `ComposerContextRing`, its own button in a row whose layout upstream's tests
pin, so since the v0.15.0 sync (2026-09-24) the popover renders no element there: it
listens for clicks on `[data-testid="composer-context-ring"]` and anchors to the ring
clicked. Its suite renders upstream's real ring, so a renamed test id fails there. The popover reads `GET /v1/ae/limits`, which the
AE layer serves; the data path is out of tree (`docs/PLAN-LIMITS.md`). It is a patch
because the composer's status line has no extension contribution point. It keeps its
fetch in component state rather than react-query because upstream's ChatPage suites
render the composer without a QueryClient.

`0007` (2026-09-24) is one new file, `web/src/components/AeSessionChip.tsx` (with its
vitest suite), edits to P1's own files (`AeSlotsPill.tsx` becomes the "Dashboard n/3"
row, active on the Dashboard's routes; `aeLabels.ts` gains `AE_DASHBOARD_PREFIX`; P1's
two suites follow the new name), and two lines in `web/src/shell/ChatHeader.tsx`: the
import and `<AeSessionChip>` at the head of the header's right-hand cluster. The chip
reads the session's row and the slot count from the `["conversations"]` cache, like
the row. Why a patch: the extension SDK has no header slot and a nav contribution's
label is static, so neither the count on the nav row nor the chip can come from the
extension (`docs/design/dashboard-review.md`, section 5). P1's four-line icon edit to
`ExtensionPrimaryNavigation.tsx` (`circle-parking`, `gauge`) has no user left now that
the extension contributes no nav row; it was kept rather than rewrite P1 on a
published fork branch, and can be dropped at the next sync, which rebuilds the
branch anyway.

`0008` (2026-09-24) touches no upstream file: a new `web/src/lib/aeAppBadge.ts`
(`syncAeAppBadge`, feature-detected, never throws) and one effect in P1's
`AeSlotsPill.tsx` that calls it whenever the count changes, so a Home Screen install
shows the working-session count on its icon and clears it at zero. The sidebar is
mounted on every page, open or not, which is why the row carries it. On iOS the
Badging API needs notification permission; upstream's idle notifications already
request it on the first tap, and without it the call is refused and ignored.

`0009` (2026-09-24, second pass on the plan limits) touches only the two files `0006`
added, `web/src/components/AePlanLimits.tsx` and its suite: the context window row
(read from the chat store the ring reads, so `ChatPage.tsx` keeps its two lines), the
per-model weekly rows, usage credits, the plan beside the harness name, a one-line
hint, and a close on window blur for the split view's iframes. It is its own commit
rather than an amended `0006` because `ae/v0.15.0` is never force-pushed. It was
written in parallel with `0007` and `0008` and rebased onto them when they merged
first; the files do not overlap.

`0010` (2026-09-24) is layout presets for `0005`'s split view, and touches no upstream
file: it changes only `aeSplitLayout.ts`, `AeSplitPage.tsx`, `AeSplitMenuItem.tsx`
and their two suites, all created by `0005`. It is a patch of its own, not an amended
`0005`, so the commits after `0005` (`0006` to `0009`) keep their ids. When upstream
ships a split view and `0005` is dropped, this patch goes with it.

`0011` (2026-09-25) is Run on chat shell code blocks. Reid copied command blocks by
hand into a shell, often on the phone; now an assistant block tagged bash, sh, shell,
zsh, console or powershell (or an untagged block that reads as commands) carries a
Run button for the owner of a session whose agent declares shells. The logic is four
new files: `web/src/lib/aeRunCommand.ts` (which blocks, the exact text, the heredoc,
quote and continuation guard that withholds Enter, the sudo / rm -rf / curl | sh / dd
list, and hidden control and bidi characters stripped so the sheet shows exactly what
is sent), `web/src/lib/aeTerminalInput.ts` (a registry of writable terminal attaches and
the published run target), `web/src/shell/useAeRunInTerminal.ts` (pick or create the
shell, open it, wait for its socket, paste) and `web/src/components/AeRunCodeButton.tsx`
(the button and the confirm sheet). Upstream files change by a few lines each:
`TerminalSession.ts` gains `aeInputState` and `aePaste` (xterm's own `paste`, then
an Enter through `term.input`, so the bytes take the keyboard's `onData` path and
WebSocket), `TerminalView.tsx` registers writable attaches (three lines and the
import), `message.tsx` renders the button in `ChatCodeBlockPre` (the import and one
line), and `AppShell.tsx` calls the hook (the import and one call). No server route
is added: a missing shell is created through the existing `POST
.../resources/terminals`, the same call as "+ New shell". Its suites are
`aeRunCommand.test.ts`, `aeTerminalInput.test.ts` and `AeRunCodeButton.test.tsx`,
the last a page test through the real `TerminalView` and `TerminalSession` with only
the WebSocket faked; `just web-check` runs all three.

`0012` (2026-09-24) is three new files, `web/src/lib/aePrs.ts` (the card's types, the
reads and the merge over `/v1/ae/prs`), `web/src/components/AePrCards.tsx` and
`web/src/components/AeInlinePrCards.tsx` (each with its vitest suite), and two lines
in each of two upstream files: `web/src/shell/GithubPanel.tsx` (`<AePrCards>` between
the PR picker and the details) and `web/src/components/blocks/BlockRenderer.tsx`
(`<AeInlinePrCards>` under a finished assistant text block; added 2026-09-25 at
Reid's request, a compact card under the message that names a tracked PR). It builds on upstream's
per-session pull request tracking (https://github.com/omnigent-ai/omnigent/pull/6935)
rather than beside it: the cards are the panel's own `prs` list, and only CI counts,
mergeability, reviews and the Merge button come from the AE routes
(`packages/ae_omni_policies/src/ae_omni_policies/prs.py`). Why a patch: the GitHub
panel is upstream's and the extension SDK has no slot in a session page. If upstream
adds a merge action to the panel, this patch shrinks to the review offer or goes. It
was written in parallel with `0011` and rebased onto it when `0011` merged first; the
files do not overlap.
`0013` (2026-09-25) fixes six bugs in `0011`, found in review after it merged. A Run
pasted on the WebSocket's open, before xterm had parsed the shell's request for
bracketed paste, so each newline went as Enter (a block held back for an open heredoc
still ran its earlier lines; a password prompt could read the next line): a sink is
now ready only once the shell has drawn and gone quiet, and a multi-line block is never
pasted unbracketed. A powershell block went to bash; blocks now run only in a shell
of their kind, read from the terminal's spec name. A `$ ` line in a heredoc body made
a bash block a transcript, a prompted heredoc lost its body, and a console block
without prompts sent its output as commands. Run showed on a block still streaming
(read from Streamdown's own context, no upstream change). The terminal now gets the
focus when the sheet closes, and the sheet scrolls inside 85vh on a phone. The only
upstream file it touches is `TerminalSession.ts`, whose two Run methods become four
small hooks (`aeOnOutput`, `aeBracketedPaste`, `aeWrite`, with `aeInputState` kept).
It was rebased onto `0012`, which merged first; the files do not overlap.

`0015` (2026-09-24) swaps the project icon picker from emoji-mart to Tabler Icons,
because Reid wanted clean line icons for projects instead of emojis (he met the emoji
picker in the New project dialog on his iPhone). A pick is stored as `tabler:<name>`
(for example `tabler:rocket`) in the project's `config.icon`, which the server already
keeps as a free string (`SessionProjectSummary.icon`; nothing validates it), so no
server change. An emoji saved earlier still renders as text, no icon is still the
folder, and a name the set does not know falls back to the folder. The logic is three
new files: `web/src/lib/aeTablerIconData.ts` (two lazy loaders),
`web/src/lib/aeTablerIcon.tsx` (the value format, `AeTablerRowIcon` for
`ProjectRowIcon`, `AeProjectIconGlyph` for the icon tiles) and
`web/src/components/AeTablerIconPicker.tsx` (search over names, categories and tags;
an 8-column grid; arrow keys, Enter, Space, and Up from the top row back to the search
box; its height comes from the `--emoji-picker-height` the callers' popovers already
publish, so it fits a 390 px phone). Upstream files change by a few lines each:
`ProjectIconPicker.tsx` (`EmojiPicker` renders the Tabler picker, keeping its name and
`onSelect` contract so its callers need no change; the landing tile draws the glyph;
the landing popover gets the default card chrome the emoji-mart card used to supply),
`ProjectPicker.tsx` (one branch in `ProjectRowIcon`), `NewProjectButton.tsx` and
`Sidebar.tsx` (the glyph inside the icon tiles and the project folder header; the
import and one line each), `ProjectIconPicker.test.tsx` (the stubbed picker), and
`web/package.json` with `pnpm-lock.yaml` (`@tabler/icons` 3.46.0, the newest version
past the workspace's seven-day cooldown on 2026-09-24).

Lazy rather than curated: the whole outline set (5,130 icons) is one chunk of 1.2 MB
(231 KB gzipped), fetched the first time a `tabler:` icon renders, with a same-size
empty box until it arrives; the tags (1.1 MB, 183 KB gzipped) load only when the picker
opens. The main entry grew by 6.6 KB (2.2 KB gzipped) and emoji-mart's two lazy chunks
(506 KB, 110 KB gzipped) are no longer built. A curated list would have been smaller
but would have made search miss most of tabler.io. The data comes from `@tabler/icons`,
not `@tabler/icons-react`: the React package is one module per icon, its
dynamic-imports map points at `.ts` files missing from its `dist` in 3.46.0, and it
carries no tags. The two JSON files sit outside `@tabler/icons`' `exports` map, so
`aeTablerIconData.ts` reaches them with `import.meta.glob` on
`/node_modules/@tabler/icons/`; that also keeps `tsc` from typing 2 MB of JSON.
`aeTablerIconData.test.ts` loads the real files, so a package upgrade that moves or
renames them fails there instead of silently drawing folders. The emoji-mart
dependencies stay in `package.json`: `@lobehub/fluent-emoji` still depends on them.
Extensions see project icons through `extensions/services/projects.ts`, which cut the
string at 16 characters until `0023` raised the limit to 48, enough for every
`tabler:` value (41 characters at most in 3.46.0); no AE extension draws project icons
today. Suites:
`aeTablerIconData.test.ts`, `aeTablerIcon.test.tsx`, `AeTablerIconPicker.test.tsx`, and
upstream's `ProjectIconPicker`, `ProjectRowIcon` and `Sidebar` suites, all run by
`just web-check`. Screens: `docs/screenshots/tabler-icons/`.

`0016` (2026-09-24) adds a Paste button to the web terminal on touch devices, because
Reid could not paste commands into a shell from his iPhone: xterm.js draws on a canvas
and keeps its input in a hidden textarea, so a long press on the terminal offers no
Paste. The button sits in the terminal's top right corner while the primary pointer is
coarse (`useIsCoarsePointer`, upstream's own hook) and a writable attach is connected;
it is hidden on a fine pointer, on read-only attaches and while the bridge is
connecting or closed. A tap reads the clipboard inside the gesture and writes it
through `aeWrite` from `0011` (xterm's own paste, bracketed when the shell asked for
it, Enter never pressed), and focuses the terminal after (useful with a hardware
keyboard; iOS does not raise its on-screen keyboard from that call, see `0017`). When the Clipboard API is missing (plain HTTP) or refuses (iOS declined,
permission denied, an empty read), a sheet opens with a textarea where the native long
press Paste works; Send writes its text the same way and Cancel writes nothing. The
text is never logged or stored. The icon is Tabler `clipboard-text` from
`@tabler/icons` 3.46.0, inlined as four path strings in the new file rather than
loading the lazy chunk of every icon for one button, drawn through `AeTablerSvg` from
`0015`. The logic is the new `web/src/components/AeTerminalPaste.tsx`; the only
upstream file touched is `TerminalView.tsx` (four added lines: an import and one
render expression). Suite: `AeTerminalPaste.test.tsx`, run by `just web-check`.
Screens: the terminal-paste screenshot set (removed before publication).

`0017` (2026-09-24) fixes what the dual review of `0016` found in
https://github.com/analyticendeavors/omnigent-ae/pull/44, the way `0013` fixed `0011`.
A paste now goes through `pasteIntoAeTerminal`, the guards a Run gets: nothing is
written unless the socket is open, and multi-line text is refused unless the shell
turned on bracketed paste, because unbracketed every line would run as it arrived (a
heredoc body or a password prompt would take the next line). Exactly one trailing
newline, a common copy artifact, is dropped first. The terminal session is taken at
tap time, and after the clipboard read the text is written only if that same session
is still current and open, so a terminal that re-dialed during the read gets nothing;
a read that resolves after unmount is dropped. Every paste that does not go through
opens the sheet with the text kept and a message for its cause (clipboard unreadable,
clipboard empty, terminal not connected, terminal reconnected during the read, or
multi-line text the shell cannot take), and Send closes the sheet only on success.
`TerminalView.tsx` now keeps the control mounted whenever the attach is writable and
passes `connected`, which disables the button, so an iOS app switch that drops the
socket no longer destroys an open sheet and its draft (the diff there is still an
import and one render expression). The sheet's content renders unconditionally so it
animates closed like other dialogs. The focus call after a paste stays for hardware
keyboards; the docs no longer claim it brings back the phone's keyboard, since iOS
only raises it from a focus inside the user gesture, and the clipboard read is an
await. The multi-line message is the fork's own wording rather than the Run guard's,
whose advice ("copy the block into the terminal") is the thing a phone cannot do. The
suite grew to 16 tests, one of them mounting the real `TerminalView` to show the
control and its sheet outlive a dropped socket.

`0018` (2026-09-24) answers two things Reid asked from his phone. The context ring
under the composer now changes color as the session nears the end of its context
window, the cue Claude Code desktop gives: the used arc is grey below 60%, the theme's
warning color from 60% and its destructive color from 80%, decided on the rounded
percentage the tooltip prints. Those steps are earlier than the plan limit bars' 70
and 90 (`limitTone`) because a context fills inside one session and the harness
compacts before 100%, while a plan limit only stops work at 100%; `limitTone`'s own
comment already described the ring's steps as the earlier ones. The popover's Context
window bar uses the same function, so the ring and the bar always agree. Upstream draws
the ring grayscale on purpose ("a near-full context window is a neutral fact"), so the
AE build keeps the button and the track muted and colors only the arc; the ring has no
visible percentage label in v0.15.0 (upstream's tests keep text out of it), so the
tooltip and the aria label are unchanged. Second, Reid read the thin bar under the
Context window row (cached, cache write and new input in three greys) as a second
meter. Its parts now have their own chart colors (`chart-1` blue, `chart-3` green,
`chart-5` grey, never the warning or destructive colors that mean nearly full), the
legend keeps its dots, and a caption above the bar says what it is ("How those tokens
were billed (prompt cache)"). He expected a `/context`-style breakdown (system prompt,
tools, messages); the status line the relay reads carries only the three cache counts,
so that breakdown would need new data and is not attempted. The logic is the new
`web/src/lib/aeContextTone.ts` (`contextTone`, `aeContextRingClass`); the upstream
edits are `ComposerContextRing.tsx` (the import, one `className` on the used arc and
two doc comment lines) and the name and comment of one test in
`ComposerContextRing.test.tsx` whose assertions still hold (the button stays muted).
`AePlanLimits.tsx` and its suite belong to `0006` and `0009`. Suites:
`aeContextTone.test.tsx` (the steps, and upstream's real ring at 50, 65 and 85
percent), two new cases in `AePlanLimits.test.tsx`, and upstream's
`ComposerContextRing.test.tsx`, all run by `just web-check`.

`0019` (2026-09-25) fixes a layout bug in upstream's Inbox page that Reid hit on his
iPhone (375 px wide): an approval card titled "System information and personal memory"
ran over the timestamp and the "Open session" link, and the agent label ("Claude
Code") ran past the card's right edge. The title span in `web/src/pages/InboxPage.tsx`
had `min-w-0 shrink-0 truncate`; `shrink-0` kept it at full width, so `truncate` never
applied. The patch drops `shrink-0` (one line); the toggle button around it already
has `min-w-0 flex-1`, so the title now shrinks and ends in an ellipsis, with the agent
label inside the same span and cut first. The timestamp stays visible at every width:
`relativeTime` prints a short form ("2h", "3d"), so hiding it below `sm` would free
almost no room. One case in upstream's `InboxPage.test.tsx` pins the classes and fails
with `shrink-0` back; `just web-check` runs that suite. It is a candidate to offer
upstream, and to drop at the sync that ships a fix.

`0020` (2026-09-25) fixes when `0012`'s card offers "Set this session to review".
Review means the session is done and frees one of Reid's three slots, yet a session
that had opened four pull requests showed the offer after the first merge, while
three were still open: the card only asked the server whether the session was
already in review. The rule is now in a new file, `web/src/lib/aeReviewOffer.ts`:
after a merge, take the session's other tracked pull requests (upstream's
per-session list) and read their states from the same `["ae-pr", repo, number]`
queries the cards use; offer review only when none is open. While some are open the
card offers nothing and shows a muted line ("3 more open pull requests in this
session."); while a state is still unknown it shows nothing, so a slow or failed
read never offers review early (the Status submenu still sets review by hand). The
GitHub panel's cards pass the list they hold; a card under a chat message takes it
from the `github-info` cache or reads it once after the merge. The only files
touched are `0012`'s own: `AePrCards.tsx` (the import, the hook call, the muted
line, one condition and a `tracked` prop) and `AeInlinePrCards.tsx` (one line
passing that prop). Suites: `aeReviewOffer.test.ts` and new cases in
`AePrCards.test.tsx` and `AeInlinePrCards.test.tsx`, run by `just web-check`. The
Dashboard's Open PRs card gets the same rule out of tree, in
`packages/ae_omni_extension/web/src/reviewOffer.ts`.

`0021` (2026-09-25) restyles `0012`'s merge card after Reid's iPhone screenshots of
the chat's inline card. Collapsed, a small Merge button sat bottom left beside an
empty half row. On the confirm step the two methods ("Squash and merge", "Merge
commit") were boxed buttons with the same shape and weight as Confirm merge and
Cancel, so the step read as four actions in a 2x2 grid and the chosen method was
barely visible. Now the card is a container (`@container/aepr`), and in a card
under 30rem wide (a phone, or the narrow GitHub panel) Merge, Confirm merge and
Set this session to review span the card, and Cancel is a quiet text button under
Confirm; wider cards keep them side by side. The method is one segmented control:
a bordered track, the chosen segment filled and ticked with Tabler's `check`
(inlined as its one path through `AeTablerSvg`, so no icon set loads), still a
`radiogroup` of `radio` buttons named as before, and still hidden when the
repository allows one method. Behavior, test ids and accessible names are
unchanged. The only files touched are `0012`'s own: `AePrCards.tsx` and
`AePrCards.test.tsx` (a case that the chosen method is the checked radio of the
group, and one that a single method shows no group), run by `just web-check`. The
Dashboard's Open PRs and Your move cards get the same look out of tree
(`packages/ae_omni_extension/web/src/prs.ts` and `style.css`). Screenshots at
390x844 and 1440x900, dark and light: `docs/screenshots/merge-card-phone/`.

`0022` (2026-09-26) answers two screenshots Reid sent of a 1100 px card. The confirm
step put the method buttons on one row and Confirm merge and Cancel on a second; it is
now one wrapping row (`data-testid="ae-pr-confirm-row"`): the segmented toggle, only
when the repo allows both methods and with the short labels Squash and Merge commit
(the question line above keeps "Squash and merge #52 into main?"), then Confirm merge
and Cancel (outline again, replacing `0021`'s quiet text Cancel under Confirm). In a
card under 30rem the toggle takes the row's full width and the two buttons share the
next row. After a merge the offer read "Set this session to review" on a full black
primary button and Reid did not know what it meant;
it now reads "Mark session done", an outline button (it is optional) with a muted
"frees a slot" hint beside it, tied by `aria-describedby`, and a tooltip saying it
sets the status to Review; success reads "Session marked done. Its slot is free."
Merge logic, the head SHA pin, `0020`'s offer rule and every test id are unchanged.
The files touched are `0012`'s and `0020`'s own: `AePrCards.tsx` and its suite,
`AeInlinePrCards.test.tsx` (one assertion on the label) and the header comment of
`aeReviewOffer.ts`. The Dashboard's Open PRs and Your move cards get the same row and
label out of tree (`packages/ae_omni_extension/web/src/prs.ts` and `style.css`).

`0023` (2026-09-27) fixes the eight bugs a post-merge code review found in two merged
pull requests, https://github.com/analyticendeavors/omnigent-ae/pull/43 (`0015`, the
Tabler project icons) and https://github.com/analyticendeavors/omnigent-ae/pull/53
(`0021` and `0022`, the merge card's phone restyle). Upstream-side:

- Icon load recovery. `useAeTablerIcons` stopped at "error" for good: nothing told a
  row icon about a later successful load, so every row drew the folder until a reload
  even after the picker's Try again worked. `aeTablerIconData.ts` now keeps a small
  subscriber set (`subscribeAeTablerIcons`) and the hook subscribes while it has no
  set. The retry itself could never succeed on Safari, which caches a failed dynamic
  `import()` in its module map: the two JSON files are now fetched as assets (an eager
  `?url` glob puts only their URLs in the bundle, relative to `import.meta.url`) and a
  retry adds `retry=N` to the URL. The build emits them as
  `assets/tabler-nodes-outline-<hash>.json` (249 KB gzipped) and
  `assets/icons-<hash>.json` (204 KB gzipped).
- Prototype names. `set[name]` had no own-key check, so `tabler:constructor` found
  `Object.prototype.constructor` and `.map` threw, taking the Sidebar down. The lookup
  uses `Object.hasOwn` and such a name draws the folder.
- Truncated names to extensions. `PROJECT_ICON_MAX_LENGTH` in
  `extensions/services/projects.ts` goes from 16 to 48 (`tabler:` plus the longest
  outline name in `@tabler/icons` 3.46.0 is 41 characters); `tabler:brand-github`
  reached extensions as `tabler:brand-git`. A test reads the installed package and
  fails if an upgrade ships a longer name. This and its test are the only upstream
  files touched; the rest are `0015`'s and `0012`'s own.
- Enter on an empty search picked the first suggestion ("folder"), and the landing
  tile saves on select, so it overwrote the icon. Enter now picks only for a typed
  query.
- Focus in the rename popover. emoji-mart's `autoFocus` went with it, so Radix's open
  auto-focus landed on the Sidebar's "Remove icon" button and Space or Enter removed
  the icon. The picker focuses its own search box on mount, which runs before the
  popover's auto-focus, so Radix leaves it there; `Sidebar.tsx` is unchanged.
- Card shrinks in chat. The inline card is a size container, so its content does not
  size it, and the chat bubble (`MessageContent`, `w-fit`) shrank it to the message
  text; a one-line reply got a narrow card that switched to the phone layout on a
  desktop. `w-full` alone would not help (a percentage of a fit-content parent), so the
  card gets a set width, `w-xl max-w-full`: 36rem, capped at the bubble.
- Method changeable mid-merge. The segmented method buttons are disabled while the
  merge is pending.

Out of tree (`packages/ae_omni_extension/web`): the Dashboard's radios are disabled,
and a change is ignored, while that card's merge is in flight; `.card-pr` and
`.card-pull` are inline-size containers and the phone rules switch on
`@container (min-width: 30rem)` instead of a 480 px viewport, so in the two-column grid
(720 px up) a narrow card gets the phone layout. The extension's root font is 15 px,
so its 30rem is 450 px against the chat card's 480 px. Suites: the Tabler suites,
`AePrCards.test.tsx` and `projects.test.ts` (all in `just web-check`), and the
extension's `prs.test.ts` and `layout.test.ts`. Screens:
`docs/screenshots/review-fixes-43-53/`.

`0024` (2026-09-27) answers the review of `0023`'s own pull request,
https://github.com/analyticendeavors/omnigent-ae/pull/57. All changes are in files
`0015` and `0023` created, plus two lines at the end of upstream's `test-setup.ts`:

- The embed. Upstream's library-mode build (`vite.embed.config.ts`, `build:embed`)
  inlines every asset as a data: URL, so `0023`'s eager `?url` glob put both JSON files
  into `chunks/aeTablerIcon-*.js`, which the embed entry imports statically: 5.4 MB
  (694 KB gzipped). The glob now asks for `?url&no-inline`, which Vite honours before
  the library rule, so the embed emits `assets/tabler-nodes-outline.json` and
  `assets/icons.json` and the chunk is 4 KB; the entry's static graph went from
  12.2 MB (2.3 MB gzipped) to 6.9 MB (1.6 MB gzipped). This fork does not ship the
  embed (no Dockerfile, deploy script, workflow or recipe builds it; only upstream's
  `tests/e2e_ui/test_embed_service_worker.py` does), but the patch should not break
  it. A retry never adds its query to a data: or blob: URL (`aeTablerRetryUrl`).
- `Object.hasOwn` is missing on Safari and iOS 15.0 to 15.3, which upstream's
  `build.target` (`safari15`, `ios15`) still covers; the lookup uses
  `Object.prototype.hasOwnProperty.call`.
- Tests. The loader's one network call is `lib/aeTablerAssetFetch.ts`; `test-setup.ts`
  mocks it with `lib/aeTablerAssetFetch.disk.ts`, which reads the installed files, so
  the Sidebar, ProjectRowIcon and ProjectIconPicker suites draw icons as before and
  none of their fetch stubs or call counts sees the icon set. Test paths to
  `node_modules` resolve from the test file, not the working directory.
- Recovery. An icon that saw a failed load no longer waits for the picker: the loader
  retries on the window `online` event, and when a new icon subscribes after a
  failure once a backoff has passed (2 s, doubling to 30 s), so a hard failure does
  not loop. The picker's Try again loads at once.
- `useAeTablerIcons` is `useSyncExternalStore(subscribeAeTablerIcons,
  aeTablerIconsState)`; subscribing starts the load, and the hand-built store and its
  race check are gone.
- Listeners run outside the load's promise chain, each in a try/catch, so a
  throwing listener cannot leave the load rejected while the set is in.

Out of tree, from the same review: the Dashboard's Cancel is disabled while a merge
is in flight, and a card whose merge is in flight cannot open a second confirm step
(`confirmRow` returns early), so Cancel then Merge can no longer reopen live radios.

`0025` (2026-09-27) lets an extension open a GitHub pull request or issue page. Reid
works from an iPhone (Safari) and a Windows laptop (Firefox) and asked to stop copy
and paste: the Dashboard's Open PRs and Your move cards offered only Copy link,
because the page runs in an iframe with `sandbox="allow-scripts"`
(`ExtensionViewHost.tsx`) and cannot open a window itself, and the host's
`navigation.openExternal` (`web/src/extensions/services/useExtensionHostServices.ts`)
refused any URL it had not handed out ("URL was not provided by the host"); the
Dashboard's pull requests come from the AE routes, not from `sessions.pullRequest`.
The upstream edit is one condition in that handler (the import and the widened `if`,
six lines after prettier): a URL the host handed out still opens as before, and so
does one that `isAeGithubLinkUrl` accepts, from the new
`web/src/lib/aeExternalUrls.ts`. The rule is exactly
`https://github.com/<owner>/<repo>/pull/<n>` (optionally followed by `/files`,
`/commits` or `/checks`) or `https://github.com/<owner>/<repo>/issues/<n>`, with an
optional `#fragment` of `[A-Za-z0-9._~-]`; owner and repo from `[A-Za-z0-9._-]` and not
all dots; `<n>` a positive integer without a leading zero, at most ten digits; no
query, no userinfo, no port, lowercase host, and the string must equal the `href` the
URL parser gives it, so nothing encoded or normalised slips through. The three
suffixes are accepted on pull requests only; an issue has no such pages. Why this is
safe: the method still needs the `navigation` permission, the host still opens with
`window.open(url, "_blank", "noopener,noreferrer")`, and the worst a page holding the
permission can do with it is open a GitHub pull request or issue page in a new tab,
with no query string to carry parameters. Every other URL keeps upstream's rule.
Where the tab lands: a browser opens it in that browser; the desktop app's
`setWindowOpenHandler` (`web/electron/src/main.js`, unchanged) sends web links to
`shell.openExternal`, the OS default browser; the iPhone Home Screen app hands it to
Safari. One upstream test changed: the handed-out case in
`useExtensionHostServices.test.tsx` used a github.com URL, which is now always
allowed, so it uses `https://git.example.com/...` and still proves the handed-out
rule. Upstream's own docs (`docs/extending/browser_extensions.md`) still describe the
handed-out rule only; they are not patched. Suites: `aeExternalUrls.test.ts` (accept
and reject cases: `javascript:`, `http:`, other hosts, lookalikes such as
`github.com.evil.example`, userinfo, ports, queries, extra segments, encoded slashes)
and `useExtensionHostServices.aeGithub.test.tsx` (a GitHub pull request or issue URL
opens without being handed out, a non-GitHub URL is still refused, and an extension
without `navigation` gets no method), both run by `just web-check`. The Dashboard's
Open on GitHub button is out of tree (`packages/ae_omni_extension/web/src/openLink.ts`).

`0026` (2026-09-27) is Reid's second note that the pull request cards waste space. His
screenshot of `0012`'s compact card under a chat message, about 1200 px wide, showed
each piece on its own full-width row with the right two-thirds empty: title, chips,
"Merged #55 (squashed), b0413d6. Pull Request successfully merged", "1 more open pull
request in this session.", and on a conflicted card "Conflicts with the base branch."
above a tall disabled Merge. `AePrCards.tsx` now puts the chips, the outcome or the
reason, and the action on one status row (`data-testid="ae-pr-status-row"`,
`flex-wrap`): each part after the chips is `flex-auto` (1 1 auto), so it stays on the
chips' line when its content fits and takes a row of its own when it does not, and
Merge or Mark session done carries `ml-auto` to sit at the row's right end. The merged
line reads "Merged (squashed) b0413d6" (GitHub's `message` is dropped; it only
repeated the line, and the title row already carries the number) and the "N more open
pull requests" note is an inline muted span. Buttons use `h-8 pointer-coarse:h-10`,
32 px with a mouse and 40 px on a touch screen like the Dashboard's `.btn`, instead of
`h-11 md:h-8`; Merge no longer spans a phone card (`WIDE_ON_PHONE` is gone). The card
is `px-2 py-1.5` with `gap-1` (was `p-2`, `gap-1.5`). The confirm step, the merge
logic, the head SHA pin, `0020`'s offer rule and every existing test id are unchanged.
Only `0012`'s own files change: `AePrCards.tsx`, `AePrCards.test.tsx` (the status row
holds the chips, the reason and a compact Merge; the merged line has no echo and the
note sits on the row) and `AeInlinePrCards.test.tsx` (the merged text), run by
`just web-check`. The Dashboard's Open PRs and Your move cards get the same row out of
tree (`statusRow` in `packages/ae_omni_extension/web/src/prs.ts`, `.pr-status` in
`style.css`).

`0027` (2026-09-27) fixes the should-fix both reviewers (Claude and Codex) found in
https://github.com/analyticendeavors/omnigent-ae/pull/58, after it merged: a blocked
new tab looked like success. `0025` kept upstream's
`window.open(url, "_blank", "noopener,noreferrer")`, and with `noopener` the call
returns null even when a tab opened, so the handler could not tell; the open also
runs one MessagePort hop after the tap, where iOS Safari may block it, and the
Dashboard's fallback never ran. The new `aeOpenExternalWindow` in
`web/src/lib/aeExternalUrls.ts` opens with `window.open(url, "_blank")`, sets the new
window's `opener` to null at once (the protection `noopener` gave), and throws
`ExtensionHostServiceError("PopupBlocked", ...)` when the call returns null. In a
native shell (`isNativeShell()`) it keeps upstream's `noopener` call and throws
nothing, because those shells route the link to the system browser and report null
for every open (`followLinkWithPopupFallback` in `ChatMarkdown.tsx` says the same).
The handler's edit is the import and one line (`aeOpenExternalWindow(url)` in place of
the `window.open` call); the URL allowlist and `isAeGithubLinkUrl` are unchanged, and
the handed-out URLs take the same path. One consequence: without `noreferrer` the
browser sends GitHub the referrer its policy allows (by default only the OmniGent
server's origin). Tests: `useExtensionHostServices.aeGithub.test.tsx` (the GitHub URLs
get a window back and its `opener` is cleared, a null return rejects with
`PopupBlocked`, an Electron shell keeps the `noopener` call) and upstream's handed-out
case in `useExtensionHostServices.test.tsx` (a returned window, the two-argument
call), run by `just web-check`. The Dashboard's side (the Copy button and the URL in
the status line) is out of tree, in `packages/ae_omni_extension/web/src/openLink.ts`.

`0028` (2026-09-28) is Reid's ask, from a screenshot of the chat card's confirm step
("Squash and merge #60 into main?", Squash ticked), that the step say which method to
use, select it by default and keep the other one selectable. Squash was always
preselected, which is wrong when a pull request promotes one long-lived branch into
another: a squash puts a commit on the base that the head never gets, so the next
promotion of the same branch conflicts. The server decides
(`recommend_merge_method` in `packages/ae_omni_policies/src/ae_omni_policies/prs.py`)
and the card's `merge` block gains `recommended_method` and `recommended_reason`;
`default_method` now equals the recommendation. `ConfirmMerge` in `AePrCards.tsx`
opens on the recommended method; that segment carries a small muted "Recommended"
pill (`data-testid="ae-pr-recommended-tag"`) and the reason as its `title`, and the
reason is one muted line under the question (`ae-pr-recommended-why`), on every width.
The question still follows the selected method, picking the other method still
merges with it, and a card without the two fields (an older server) opens on
`default_method` as before. The merge logic, the head SHA pin and every existing test
id are unchanged. Only `0012`'s own files change: `AePrCards.tsx`, the card type in
`web/src/lib/aePrs.ts`, and `AePrCards.test.tsx` (the default, the tag, the reason
line, switching to the other method and merging with it, and a card without a
recommendation), run by `just web-check`. The Dashboard's Open PRs and Your move
cards do the same out of tree (`packages/ae_omni_extension/web/src/prs.ts`,
`.pr-confirm-why` and `.pr-method-tag` in `style.css`).

`0059` (2026-10-16) stops the sidebar's "Dashboard n/3" row lighting up on the Fabric
Admin page. The row was active for any path under the Dashboard extension's prefix
(`/extensions/analyticendeavors.parking-lot/`), and Fabric Admin is a third page of
that same extension. `isAeDashboardPath` in `web/src/lib/aeLabels.ts` now names the
Dashboard's two views (`lot` and `your-move`, the pages in `plugin.py`), and
`AeSlotsPill.tsx` calls it in place of the prefix test (two lines). Tests:
`aeLabels.test.ts` (the helper) and `AeSlotsPill.test.tsx` (no `aria-current` on
`/fabric`), run by `just web-check`. It sits on the fork branch
`analyticendeavors/omnigent@ae/fabric-admin-nav-3`, based on the commit `main` pinned
before it (`45dbee9`).

`0064` (2026-10-16) lets the Fabric Admin page open its two links. The page asks the
host to open "Open in Azure" and "Open in Fabric" through `navigation.openExternal`,
and `0025`'s allowlist (host-issued URLs and GitHub pull request or issue links)
refused both. The new `isAeFabricAdminLinkUrl` in `web/src/lib/aeExternalUrls.ts`
admits exactly two shapes: one capacity's overview in the Azure portal
(`https://portal.azure.com/#resource/subscriptions/<guid>/resourceGroups/<rg>/providers/Microsoft.Fabric/capacities/<name>/overview`,
a strict 8-4-4-4-12 hex guid, Azure's name characters and lengths for the group and
the capacity, the provider and type spelled exactly as written) and
`https://app.fabric.microsoft.com/admin-portal/capacities` with nothing after it. Both
are https with the exact host, no userinfo, port, query or extra path, and the URL
must round-trip through `new URL` unchanged. `useExtensionHostServices.ts` imports the
helper and adds one more `&&` term beside `isAeGithubLinkUrl`; the open path
(`aeOpenExternalWindow`, `PopupBlocked`) is unchanged. Tests: `aeExternalUrls.test.ts`
(both accepted; other hosts, http, userinfo, ports, queries, fragments, extra paths,
other blades and providers, bad guids and names, `javascript:` rejected) and
`useExtensionHostServices.aeGithub.test.tsx` (both open, a lookalike is refused), run
by `just web-check`. It sits on the fork branch
`analyticendeavors/omnigent@ae/fabric-admin-links-2`, based on the commit `main` pinned
before it (`b8bd78d`).

`0068` (2026-10-17) renders a pull request card's description as markdown. Review
details printed the PR body as plain pre-wrapped text, so GitHub markdown showed its
`##` headings, `**` bold and backticks literally. `AePrCards.tsx` now hands the body to
the chat's `MessageResponse` (GFM, the chat's sanitising rehype plugins and link
safety) in `mode="static"`, because a finished body needs no streaming repair of
unclosed marks, with `remark-breaks` added, because GitHub treats a single newline in
a PR body as a line break, and a class that keeps headings at body size inside the
card. The body renders only once Review details opens, so collapsed cards skip the
markdown pipeline, and a body past the chat's limits (50,000 characters or a 5,000
character unbroken run) falls back to the chat's plain text view; `ChatMarkdown.tsx`
exports `isPathologicalText` and `PlainTextFallback` for that, with no other change.
The workspace file-link layer the chat adds is left out: paths in a PR body name repo
files, not workspace files. Images stay blocked and relative links stay unresolved,
the chat's own hardening, left as is. An empty body still says "No description
provided." Tests: `AePrCards.test.tsx` (markdown rendered, nothing rendered while
collapsed, an unmatched `**` kept literally, a huge body shown as plain text), run by
`just web-check`. It sits on the fork branch
`analyticendeavors/omnigent@ae/pr-body-markdown-3`, based on the commit `main` pinned
before it (`84460f2`).

`0069` (2026-10-17) says how many checks passed while CI is still running. A pull
request card's CI chip read "1 of 8 checks running", which reads as one check done;
`aeCiText` in `web/src/lib/aePrs.ts` now says "7/8 passed, 1 running". The other
states keep their wording. The server's merge reason (`ae_omni_policies/prs.py`) and
the Dashboard's copy of the chip text (`ae_omni_extension/web/src/prs.ts`) change in
the same pull request, out of tree. Test: `AePrCards.test.tsx` (the running chip's
text and tone), run by `just web-check`. It sits on the fork branch
`analyticendeavors/omnigent@ae/pr-body-markdown-3`, after `0068`.

`0070` (2026-10-17) shows native Codex questions inline in Claude's question form.
`0062` had given Codex questions a modal dialog with its own buttons, unlike the inline
`AskUserQuestionForm` Claude's questions use, and `Transcript` kept every question
with no exact "Answer to Codex questions" reply pending, so a plain chat reply left
full-width "Answer Codex questions" buttons behind. `CodexQuestionCard.tsx` now
renders inline with `AskUserQuestionForm` (options as radios, a free-text row,
Prev, Next, Submit and Cancel), disabled through a `fieldset` while the answer
sends; Cancel folds the card to a "Show Codex's question" link that brings it back.
It still sends one normal user message, "Answer to Codex questions:" then a
"title: answer" line per question with line breaks folded to spaces, with the same
stable id and retry on failure. The new `web/src/components/chat/aeCodexQuestions.ts`
holds the mapping to Claude's question shape, the answer text, and
`aePendingCodexQuestions`: only the newest question set that no real user message
has followed is pending, so a plain reply or a newer question (with or without an
item id) retires older ones, and a system notice does not. `Transcript.tsx` calls it
from `pendingCodexQuestions`, treats a reply still sending as a reply, and drops the
auto-open flag. Tests: `CodexQuestionCard.test.tsx` (inline with no dialog, one
answer message that stays answered after reload, several questions with free text
and a line break, a failed send kept to retry, Cancel and the link back, disabled
while sending) and `Transcript.activeTurn.test.ts` (a plain reply retires, the newest
of several wins, a newer question with no item id supersedes, a system notice keeps
it), run by `just web-check`. It sits on the fork branch
`analyticendeavors/omnigent@ae/codex-question-form`, based on the commit `main`
pinned before it (`34e4fa1`).

`0071` (2026-10-17) adds the session rail: a right-hand column of folding sections
about the open session (Triage, Environment, Context, Agents, Scheduled, Usage,
Connectors, Sent files, Outputs, Changes) that reorder by drag, or by each section's
menu on a phone, with order, folds and the open state kept per device. The chat header
toggles it, and a phone opens it as a full-screen sheet from the session menu. The
usage popover keeps one context bar with its top categories, the agent lanes and the
session's own plan, and its "Show details in session rail" button replaces the detailed
breakdown toggle. The popover and the rail share one context snapshot cache; the runner
returns MCP server names and statuses with the snapshot, and a new route keeps a Codex
session's last MCP startup map. Tests: the rail store, container, header toggle and
every section, plus the popover, snapshot cache and runner suites, run by
`just web-check` and `just upstream-smoke`. It sits on the fork branch
`analyticendeavors/omnigent@ae/session-rail`, based on the commit `main` pinned before
it (`7ac022c`).

`0073` (2026-10-17) renames the sidebar's Dashboard row to Session Dashboard. The AE
Dashboard became the Session Dashboard that day, with a read-out header in place of
its section chips (`packages/ae_omni_extension`, both page titles); the primary
navigation row in `web/src/components/AeSlotsPill.tsx` follows and reads "Session
Dashboard n/3", and the session header's slots chip (`AeSessionChip.tsx`) tells a
screen reader "open the Session Dashboard", and the session rail's lot error
(`aeRail/AeRailTriage.tsx`, `0071`) names it too. The links, the count, the red at the
limit and the active state are unchanged. Tests: `AeSlotsPill.test.tsx`,
`Sidebar.aeStatus.test.tsx` and `AeSessionChip.test.tsx` (the accessible names), and
`Sidebar.rowActions.test.tsx`, whose session-row match (`/^Session/`) also caught the
renamed row and now asks for `/^Session [A-Z]\b/`; run by `just web-check`. It sits on the fork branch
`analyticendeavors/omnigent@ae/session-dashboard-4`, based on the commit `main` pinned
before it (`b198887`).

`0074` (2026-10-17) shows when a session is working, quiet, waiting or scheduled. Every
session list row and websocket update carries `background_task_count` and
`active_child_count`; the sidebar adds waiting (a pulsing hourglass with the count),
quiet (an amber spinner after five minutes without an update) and scheduled (an alarm
with the next check-in time) row states, and a status line above the composer shows the
elapsed time, current step and last activity while working, the agents and shells still
running while waiting, and when a check-in will wake the session. Tests:
`aeSessionActivity.test.ts`, `aeSessionActivityHooks.test.ts`,
`AeSessionActivity.test.tsx`, `aeLastEventAt.test.ts` and
`tests/server/routes/test_ae_session_activity.py`, run by `just web-check` and
`just upstream-smoke`. It sits on the fork branch
`analyticendeavors/omnigent@ae/session-activity`, based on the commit `main` pinned
before it (`4685063`).

`0077` (2026-10-17) shows a native Claude session's live progress line in the chat's
Working row. While Claude Code streams one long tool call (a Write of a long file,
minutes at a time) the terminal shows a spinner line, `✻ Crunching… (4m 42s · ↓ 24.5k
tokens)`, but the web chat showed only "Working": the forwarder relays the transcript,
the hooks and the message deltas, and Claude Code writes a tool call to the transcript
only once its input has finished streaming. And "last activity" counted any event,
usage and status posts included, so it read "just now" with nothing happening.
`harnesses/claude_native/ae_pane_progress.py` (new) parses the spinner line from the
pane capture the forwarder already takes every two seconds (`bridge.py`'s
`read_pane_signals` gains a `progress` field, and `_composer_row`'s input-box finding
moves into `_composer_opening_rule` so both use it; `forwarder.py` calls the relay),
with a strict pattern (a spinner glyph, a capitalized gerund with an ellipsis, a
parenthesized elapsed time, optional token count) so a reworded line yields nothing
rather than noise. An empty capture, a pane with no input box, or the `/btw` overlay
reads "unknown" and posts nothing. It posts `external_session_progress` when the step
or token count changes, otherwise at most every ten seconds (with `elapsed_s`, so the
web ticks the time itself), once more when the line goes, and a clear to the old
session on a `/clear` or `/fork` rotation. The type and field limits live in one
module, `util/ae_session_progress.py`, that the forwarder and the server share. The
server (`routes/_sessions/ae_session_progress.py`, new; the type in `common.py`,
`routes_events.py`, `schemas.py`, `openapi.json`) validates bounded fields and
publishes it as the transient SSE `session.progress`, never stored. The web
(`lib/aeSessionProgress.ts` and `lib/aeStreamObserver.ts`, new; small edits in
`events.ts`, `sse.ts`, `chatStore.ts`, `conversationState.ts`,
`aeSessionActivityHooks.ts`, `AeSessionActivity.tsx`) keeps the latest line per
conversation with when it arrived, drops it after 30 seconds without an update, clears
it when an item or tool row lands, when the session stops, is superseded or rebinds,
shows "Crunching · 4m 42s · 24.5k tokens" in the Working row, says "no output yet; a
long step may be writing" a minute after the later of the last content and the turn's
start, and stamps "last activity" from content events and the idle-to-running edge only. Tests: `tests/test_ae_pane_progress.py`,
`tests/server/integration/test_ae_session_progress.py`, and the web
`aeSessionProgress` (lib, store, component) and `aeLastEventAt` suites, run by `just
test` and `just web-check`. It sits on the fork branch
`analyticendeavors/omnigent@ae/live-progress-2`, based on the commit `main` pinned
before it (`e95ad6e`). A dual review before the PR found ten points, all fixed in it.

`0084` (2026-10-18) shows session names, never ids, in the split view's pane pickers.
Names came only from the first page of unarchived sessions, so a pane on any other
session (archived, older, shared, just created) showed its raw id in its picker. A pane
the list does not hold now fetches its own row (`fetchConversationById`, at most four,
refetched when the pane frame's title changes), and every picker label goes through
`aeSplitPaneName` in `lib/aeSplitLayout.ts`: the list title, the fetched title, the
frame's document title, "Loading..." while the fetch runs, then "Untitled session",
with the legacy status glyph dropped and archived sessions read "Name (archived)". AE
files only (`pages/AeSplitPage.tsx`, `lib/aeSplitLayout.ts`). Tests:
`aeSplitLayout.test.ts` and `AeSplitPage.test.tsx`, run by `just web-check`. It sits on
the fork branch `analyticendeavors/omnigent@ae/split-and-rail`, based on the commit
`main` pinned before it (`67b526b`).

`0085` (2026-10-18) gives the session rail toggle its own icon and opens the rail in
every session. The toggle and the phone menu's "Session rail" item draw Tabler
list-details for both states, so they no longer look like the workspace panel toggle
beside them. A session that restored its open workspace panel closed the rail on
windows up to about 1440 px; the rail store's new `openInEverySession` preference (on
by default, saved in `ae.sessionRail.v1`, older layouts load with it on) opens the
rail at every session switch on a desktop (`shell/AeSessionRail.tsx`); `0087` replaced
how it makes room. Settings >
Chat (`pages/settings/AeChatSettingsSection.tsx`, new) carries the switch. Upstream
hunks: `shell/settingsNav.tsx` (the `chat` id, one nav item, the nav icon type widened
to any component taking a class name) and `pages/SettingsPage.tsx` (one import, one
line), and `web/src/test-setup.ts` (the preference off by default in tests, since
upstream's shell tests do not mock the rail's sections; the rail's own tests turn it
on). Tests: `aeSessionRail.test.ts`, `AeSessionRail.test.tsx` and
`AeChatSettingsSection.test.tsx`, plus the existing `settingsNav` and `SettingsPage`
suites, run by `just web-check`. It sits on the fork branch
`analyticendeavors/omnigent@ae/split-and-rail`, after `0084`.

`0086` (2026-10-18) fixes the review findings on `0084`. A pane outside the list now
fetches its row once the list has loaded or failed, and reads "Loading..." only while
that fetch is pending, so a failed fetch or list falls back to the frame title or
"Untitled session". The frame-title watcher refetches only when a pane's name changes
from one name to another and forgets panes that left the layout. `aeFrameTitleName`
reuses `UNTITLED_CONVERSATION_LABEL` and `DEFAULT_APP_NAME`. AE files only. Tests:
`aeSplitLayout.test.ts` and `AeSplitPage.test.tsx`, run by `just web-check`. It sits on
the fork branch `analyticendeavors/omnigent@ae/split-and-rail`, after `0085`.

`0087` (2026-10-18) fixes the review findings on `0085`'s rail behavior by replacing its
claim on the room with a restore rule. The claim closed panels through the header
toggle until the user's first click, which blocked keyboard users, closed panels the
agent opened while the user typed, reopened the rail when a new chat's temp id became
real, and saved each automatic close as the user's choice and the app-wide default.
Now `aeRailRestoredPanelOpen` (`lib/aeSessionRail.ts`) decides at AppShell's two
workspace-panel restore points: with the setting on, on a desktop, with no file or
comment in the URL, a restored panel that would not fit beside the rail starts closed
for this view, and nothing is saved. The rail opens on a session switch but not on a
new chat's id swap, recognized by the pair `hydrateLocalConversation` records in
`lib/aeTempPromotions.ts` (new); every later panel open swaps with the rail as before. Settings >
Chat now sits in SettingsPage's own `Section` shell, which SettingsPage wraps around
the AE body (exporting `Section` to the AE file would have made an import cycle that
the lint rejects), and its nav icon moves to `pages/settings/AeChatSettingsIcon.tsx`.
Upstream hunks: `shell/AppShell.tsx` (one import, the two restore expressions and a
reset on the no-session route, 18 added and 2 removed lines), `store/chatStore.ts` (one
import and one line recording the temp id's server id), `pages/SettingsPage.tsx` (the section line becomes a
`Section` wrapper), `shell/settingsNav.tsx` (the icon's import path) and
`web/src/test-setup.ts` (the setting off by default in the store and in storage, for
upstream's shell tests, which do not mock the rail's sections). Tests:
`aeSessionRail.test.ts`, `AeSessionRail.test.tsx`, `AeChatSettingsSection.test.tsx` and
`AppShell.aeSessionRail.test.tsx` (a restored panel starts closed with nothing saved,
the header toggle opens it by mouse and by keyboard, the agent opening a panel swaps
with the rail, and the rail is back at the next switch), run by `just web-check`. It
sits on the fork branch `analyticendeavors/omnigent@ae/split-and-rail`, after `0086`.

`0088` (2026-10-18) shows every sidebar row's waiting state and agent count, not only
the open session's. A list row's `status` rolls up busy direct children
(`_session_status_with_child_rollup`), so a row whose own turn had ended with agents
still working read as running, and only the open chat's store could tell it was
waiting. `SessionListItem` gains `turn_active` (own status from the relay cache or
`live_status`, or a message still waiting on the runner) and `blocked_on` (the latest
status edge's dialog, cached in `common.py` by `_publish_status` and cleared by any
edge without one); `ae_session_activity.py` reads both, `orchestration.py`'s list
builder sets them, `openapi.json` is regenerated. The web (`useConversations.ts`,
`aeSessionActivityHooks.ts`) reads `turn_active === false` as the open chat's
turn-idle signal and the row's `blocked_on` when the chat store has none, for rows and
for a collapsed project's marker, which now reads waiting when every running row only
waits on agents. Tests: `tests/server/routes/test_ae_session_activity.py` and
`aeSessionActivityHooks.test.ts`, run by `just upstream-smoke` and `just web-check`.

`0089` (2026-10-18) fixes the review findings on `0088`. `blocked_on` is served only
while the session's cached status is running or waiting, and the paths that write that
status without `_publish_status` (handing the session to another replica, the
failed-to-idle reset, the runner status probe) clear it, so a row never reads parked on
a dialog that is gone. The list builder reads the session's own status and its
starting flag once and derives both `status` and `turn_active` from them
(`_session_status_with_child_rollup` and `_list_status_with_starting` take them as
optional keywords). The open row prefers the chat store's turn and dialog over the
list row's, which lag by a websocket tick, so a new turn no longer flashes the
hourglass. Known gap: `blocked_on` lives only in the replica that holds the runner
tunnel, so with several server replicas the others serve none; this deployment runs
one server.

`0090` (web) lights the turn rail's last tick when the chat is scrolled to its end. The
`activeTurnId` memo in `Transcript.tsx` picks the user turn at the viewport midpoint, so
at the bottom the turn before the last stayed lit. A two-line hunk there returns the last
user turn when `aeAtTranscriptEnd` (new `web/src/lib/aeActiveTurn.ts`, within 4 px of
`scrollHeight`) says the chat is at its end, and the memo now also depends on the scroll
offset. Tests: `aeActiveTurn` and `Transcript.activeTurn`, run by `just web-check`.

`0091` (2026-10-18) shows the session rail's Context and Connectors sections as loading
while Claude starts, and keeps Try again for a lost connection. A new session's first
`context_usage` request arrived 0.4 seconds before Claude's SessionStart hook; the
runner (`runner/ae_context_usage.py`) found no `context_raw.json`, no session id or no
live process, raised the same `ValueError` as a real failure, answered "Could not read
Claude context" and started its 30-second backoff, and the web cache
(`components/aeContextUsage.ts`) stored that answer as fresh for three minutes. The
runner now raises `ContextNotReady` for those three cases and answers `{"available":
false, "pending": true, "reason": "Claude is starting."}` with no failure recorded, and
it logs each real failure at info (class and a path-trimmed first line; requests inside
the backoff are not logged again). `routes_ae_context_usage.py` adds `"offline": true`
to its runner-offline or timeout answer; the route's response stays a free-form object,
so `openapi.json` is unchanged. In the web, only an available snapshot is fresh; a
pending answer, or an unavailable one that is not offline, schedules a quiet retry
(2, 4, 8, 16, then 30 seconds) for up to two minutes while the hook reports `pending`
and `loading`, a real snapshot already shown stays until a newer one replaces it, and
the retry timer stops with the last subscriber. An offline answer or an HTTP error shows
at once. The hook also reloads when the focused session's status goes from running or
waiting to idle or failed, and the refresh button starts a new retry window.
`AeRailContext.tsx` shows its loading line instead of Try again while pending;
`AeRailConnectors.tsx` shows "Checking connectors…" with no error. Tests: the runner's
`tests/runner/test_ae_context_usage.py` (three not-ready cases answer pending with no
backoff; a real failure answers the error, backs off and logs without the path), the
route's `tests/server/routes/test_ae_context_usage_routes.py` (no runner answer is
`offline`), and the web `aeContextUsage`, `AeRailContext` and `AeRailConnectors` suites
(retry, window end, offline, unmount, turn end), all in `just web-check`'s existing list.
It sits on the fork branch `ae/context-probe-pending` (since deleted from the fork; the commit is on the series branch), based
on the commit `main` pinned before it (`67b526b`).

`0092` (2026-10-18) shows a permanent context answer at once instead of retrying it.
With `0091` every unavailable answer that was not `offline` waited two minutes of quiet
retries, including ones retrying can never fix. The runner now adds `"final": true` to
the answer for a session whose runner reports another harness, and to a new
`ContextUnsupported` raised when the host has no `/proc` directory; a session whose
harness the runner has not loaded yet (no spec cached) answers `pending` instead of the
other-harness sentence. The web cache treats a final answer as settled (reused like a
snapshot, no retry), and `AeRailContext.tsx` shows its reason as a muted line with no Try
again. An answer without `final` from an older runner keeps `0091`'s rules. The other
unavailable paths stay as they were: not ready is `pending`, a lost runner is the
server's `offline`, and a real probe failure (unsupported Claude Code, malformed reply,
unsafe bridge root) is the plain error with backoff that the web retries within its
window. Tests: the runner suite (another harness is final, an unknown harness is
pending, a missing `/proc` raises `ContextUnsupported`) and the web `aeContextUsage`
and `AeRailContext` suites (a final answer shows at once and is never retried).

`0093` (2026-10-18) fixes the review findings on the rail's context loading. A turn-end
reload got the runner's cached pre-turn snapshot (its cache key does not change with a
turn) and stamped it fresh for three more minutes, so the route takes `?fresh=true`
(`openapi.json` regenerated), forwards `fresh` in the `context_usage` event, `app.py`'s
AE dispatch passes it to `handle_context_usage`, which then skips its cache; the web
sends it for a turn end, Refresh and Try again, and a fresh read asked for while another
is in flight runs right after it. The turn-end edge is handled once per shared entry
(the entry records the last status it acted on), so the Context and Connectors sections
together start one fresh probe per turn end, not two. Pending answers carry the real not-ready reason ("No
live Claude process for this session...", "The runner has not loaded this session
yet.") instead of a fixed "Claude is starting.", and the web shows it when the quiet
window ends. Once a window has run out, the three-minute reload no longer opens another;
a status change of the focused session, Refresh or Try again does. Only `pending`
answers retry quietly: a plain unavailable answer is a real failure inside the runner's
backoff, so it shows at once again. The last watcher leaving an entry clears `pending`
with the retry state, and an answer arriving with no watcher schedules no retry. Tests:
the runner suite (each pending reason, the unloaded-harness reason, a fresh read
skipping and replacing the cache), the route suite (`?fresh=true` reaches the runner),
and the web `aeContextUsage` and `AeRailContext` suites (fresh URLs, a queued fresh
read, no new window after it ran out, a refresh opening one, pending cleared on unwatch,
a plain failure shown at once, the runner's reason after the window).

`0094` (2026-10-18, server) lets `PATCH /v1/policies/{id}` change a global policy's
parameters, and checks parameters by building the factory. Reid asked to edit the
policies on Settings > Global Policies, and the route took only name, handler and
enabled. `UpdateDefaultPolicyRequest` gains `factory_params`: omitted leaves them, `null`
or `{}` clears them, anything else replaces them whole. The new
`omnigent/server/routes/ae_default_policy_params.py` checks them against the registry's
`params_schema` and then builds the factory once, because the schema covers key names
and JSON types only, and a stored policy whose factory raises breaks policy evaluation
for every session; a refusal answers 400 with the factory's own message and what to do.
The create route runs the same check, and a PATCH that changes only the handler checks
the stored parameters against the new one (both added after the dual review). Upstream
lines: 7 in `default_policies.py`, 3 in `schemas.py`, 7 and 8 in the policy store, and 13
in the regenerated `openapi.json`. A sync conflicts here only if upstream changes
`UpdateDefaultPolicyRequest`, `update_default`, the end of `update_policy` or the checks
in `create_policy`. Tests: `tests/server/routes/test_ae_default_policy_params.py` (replace
and read back, a value only the factory refuses, a wrong type, an unknown key, `{enabled}`
alone leaving the params, a missing id, a create the factory refuses, a handler change
the stored params do not fit, and one with the params cleared) and
`tests/stores/test_ae_update_default_factory_params.py`.

`0095` (2026-10-18, web) adds Edit to the Global Policies page. Each stored policy whose
registry entry is a factory with parameters gets a pencil (Tabler `pencil`, inlined)
beside its switch; it opens the add dialog in an edit mode, with no picker, the name
fixed, and every parameter prefilled from the stored `factory_params`, and Save sends
them through `0094`. The form's strings cannot carry every stored value back (an empty
list, numbers or objects in a list, an item with a comma; Codex's finding in the dual
review), so a field the admin did not change keeps its stored value exactly, as do stored
keys the form does not show; a changed field takes the dialog's value, and a cleared one
is left out, so the factory's default applies. The add, update and delete hooks throw
the server's reason through upstream's `apiErrorFromResponse`, so the dialog says why a
save or an add was refused. Policies from the server config's `policies:` block keep no
controls, as before. The logic is in `web/src/lib/aePolicyEdit.ts` (the form values, the
saved params and the editable rule) and `web/src/components/AePolicyEditButton.tsx`; the
page gains an optional `editing` prop on `AddDefaultPolicyDialog` (about 45 lines), and
`useUpdateDefaultPolicy` sends only the fields it is given, so the switch still sends
exactly `{enabled}`. Tests: `aePolicyEdit.test.ts`, `PoliciesPage.aeEdit.test.tsx` and
`useDefaultPolicies.aeEdit.test.ts`. Screenshots in `docs/screenshots/policy-edit/`.

`0096` (2026-10-18, web) slides the session rail in and out with the workspace panel, so
a swap under one pane at a time (`0083`) no longer shows both panes at full width for
300 ms. `AeSessionRailColumn` in `web/src/shell/AeSessionRail.tsx` takes the panel's
motion from upstream's `.workspace-panel-motion` in `index.css` (width, opacity and a
12 px translate over 300 ms, `ease-in-out`) as Tailwind classes: it grows from width 0
through `@starting-style`, and `useRailPresence` keeps it mounted for 300 ms after it
closes, with `data-state="closed"` and `aria-hidden`, its content held at 304 px so
nothing reflows. Making way for the workspace panel as it opens (`useOnePaneAtATime` now
returns whether the panel was closed the render before the clash), the rail stays docked
in its row; it unmounts at once when it floats even with no panel open, beside a files or
logs push panel (they snap to full width), and beside a panel already open. The closing
column gets the `inert` attribute (React 18 drops the prop), `RAIL_MOTION_MS` sets both
its `transition-duration` and the unmount, and `motion-reduce` drops the slide. Only that
AE file and its tests change, no upstream-owned file. If upstream changes the panel's
timing in `index.css`, `RAIL_MOTION_MS` must move with it.
Tests: the "AeSessionRail slide" block in `AeSessionRail.test.tsx`.

`0097` (2026-10-18) plays a token defrag in the composer tray while a conversation
compacts. The logic is in new files: `web/src/lib/aeTokenDefrag.ts` (the pill strip and
the cluster map as pure step functions, whether a compaction is on screen read from the
store's blocks, the finishes and failures the stream tap counts, the time estimate, the
per-device switch `ae.tokenDefrag`, the ring hold and pulse, and the before and after
counts) and `web/src/components/AeTokenDefrag.tsx` with
its `.css` (the strip, the Win98 window, the Settings > Chat switch, the marker's counts).
Upstream files change by a few lines each: `ChatPage.tsx` mounts the strip in the tray,
`ComposerContextRing.tsx` shows the held count and eases the arc, `StatusBlocks.tsx` and
`chatBubbleParts.tsx` pass the marker's item id and show its counts,
`settingsPortability.ts` lets the switch export, and `aeStreamObserver.ts` counts each
`compaction_completed` and `compaction_failed`, reading the ring's count on a finish
before the store replaces it. A run ends only on those events, because a reconnect swaps
the live blocks for history: a loading block that vanishes with neither stops the strip
quietly after 8 seconds, and a run that hears nothing for 15 minutes gives up and lets
the ring go. The completion and failure boxes in the open window wait for OK. A side
chat's markers show no counts, because its bubbles index a filtered copy of the child's
blocks. Tests: `aeTokenDefrag.test.ts`, `AeTokenDefrag.test.tsx` and a held-ring case
in `ComposerContextRing.test.tsx`, run by `just web-check`. The switch joins the AE
`AeChatSettingsSection.tsx` from `0085`. It sits on the fork branch
`analyticendeavors/omnigent@ae/token-defrag`, based on the commit `main` pinned before
it (`669ab44`). A dual review before the PR (Codex and Claude on the first version, then
Codex again on each round of fixes) raised 14 points: 12 are fixed here with tests, one is
accepted (a marker's counts last until a reload or reconnect brings it back from
history), and one is dismissed (the dated header comments match the fork's other AE
files).

`0098` (2026-10-18) puts the session rail's Absorbed and Unfiled counts side by side. The
Triage card gave each count a row of its own, which left the card taller than it needed
to be. The two counts now share one row (`AeTriageCounts` in
`components/aeRail/AeRailTriage.tsx`, a two-column grid); opening one shades it and lists
its lines full width below the row, one list at a time. AE files only. Tests:
`AeRailTriage.test.tsx`, run by `just web-check`.

`0099` (2026-10-18) picks the Claude account when forking a Claude session. Upstream
v0.17.0 retired the in-place agent switch that moved a running Claude session to another
of the host's Claude accounts, so the fork request takes `claude_account` (at most 64
characters, like the host's account names; an empty string is the default CLI login).
`routes/sessions/ae_fork_claude_account.py` (new) checks it before any row exists: a
Claude native target with no provider credentials bound to the agent or the session, the
source session's host owned by the caller, connected, not a sandbox and with no provider
credentials of its own, and the name among that host's detected Claude logins. The fork
then stamps `omnigent.claude_native.account` through its extra labels, which win over a
label copied from the source. An external fork binds its host after the fork request,
so the checks run against the source's host; binding elsewhere still needs the caller to
own that host, and a launch there fails when it lacks the account. In the web, the fork
dialog's run-config section shows a Claude account row (`shell/AeForkClaudeAccount.tsx`,
new) for a Claude native fork that stays on the source's host and not in a sandbox:
"Same as this session" (the default, nothing sent) or one of the host's logins. The row
hides on a host signed in with provider credentials, and a pick drops when its row hides
or the host stops listing it. Upstream hunks: `routes_core.py` (the check and the label
in the fork route), `schemas.py` (the field), `openapi.json` (regenerated),
`lib/sessionsApi.ts` (the request field) and `shell/ForkSessionDialog.tsx` (the row's
state and mount). Tests: `tests/server/routes/test_ae_fork_claude_account.py` (the
validator matrix, provider credentials, and the fork route with the real check: a
foreign host's 403, a switched target replacing the source's account, the name limit),
and the web `AeForkClaudeAccount`, `ForkSessionDialog` (a sandbox fork drops the row) and
`sessionsApi` suites, run by `just upstream-smoke` and `just web-check`.

`0100` (2026-10-19, web) lists the notes saved on the session in the rail's Triage card,
so an old Absorbed or Unfiled note stays readable. The card counted the lines from the
`ae.absorbed` and `ae.unfiled` labels but found their text only in the loaded messages,
so a note in an older message read "The lines are in older messages not loaded here."
The AE observer (`packages/ae_omni_policies/src/ae_omni_policies/observer.py`) now saves
each counted line as a label of its own, `ae.absorbed.<n>` or `ae.unfiled.<n>` (the
line's text after its token, clipped to 200 characters, the first 20 of each kind). The
card (`lib/aeRailTriage.ts` `aeTriageLinesWithNotes`, `components/aeRail/AeRailTriage.tsx`)
lists the saved notes in order, then each loaded line not saved yet, matching a loaded
line against the saved notes once, so two identical lines still list twice; it cuts a
loaded line the way Python's `labels.clip` does (code points, Python's whitespace) so a
saved note and its loaded line always match. AE files only. Tests: `aeRailTriage.test.ts` and `AeRailTriage.test.tsx`, run by `just
web-check`. It sits on the fork branch `analyticendeavors/omnigent@ae/absorbed-notes`,
based on the commit `main` pinned before it (`1843e4e`).

`0101` (2026-10-19, web) slides the session rail out only while the workspace panel slides
open. Since v0.18, upstream's `setRightPanelOpenAnimated` sets `rightPanelVisibilityAnimating`
(and with it `data-animate-visibility`, which carries `.workspace-panel-motion`'s transition)
for the header toggle, links and tabs, while a session restore goes through
`setRightPanelOpenImmediately` and snaps. `0096`'s rail slid out whenever the panel had been
closed the render before the clash, so a restore that snapped the panel open beside it showed
both panes and squeezed the chat (437 to 181 px for about 280 ms) when "Open the session rail
in every session" was off. AppShell now passes the flag as `workspace.animating` (one line in
the rail's props; the field is required on `AeRailWorkspace` in
`components/aeRail/aeRailActions.ts`, so a caller that builds the object without it fails to
compile), and `useOnePaneAtATime` records a make-way only while the panel is sliding open,
latched at the clash so the flag dropping at 350 ms does not cut the slide short. With no
`workspace` prop (stories) the rail leaves at once, which never squeezes. Tests: the
"AeSessionRail slide" block in `AeSessionRail.test.tsx` (a toggle open slides, a switch
restore leaves at once even when the switch render still carries the old motion flag, and a
slide finishes when the flag drops partway).

`0102` (2026-10-19) groups the sidebar's sessions by triage status and lets them be
ordered by hand. On 2026-10-18 Reid asked for sessions grouped by status with clear
separation, or sorted fully by hand. The patch builds on upstream's own view model
behind the `sidebar_grouping_ui` release flag (Grouping and Ordering in the Sessions
filter menu, kept per device), which the image now turns on (`ensure_features` in
`docker_entrypoint.py`). Grouping gains Triage: Blocked, Working, Review, No status,
Parked and Reference, each header with its status glyph, word and count
(`AeTriageTitle`, passed through a new optional `titleContent` on `SectionHeader`, so
every other header keeps its exact name), then a collapsed Archived group that loads
the newest archived sessions when opened, with Show more (`shell/AeArchivedGroup.tsx`,
fed by `useArchivedSessions`). Ordering gains Manual, which applies inside every list
(Sessions, Shared, each project folder, each group) and is off while searching and on
the Archived display. Ids the order does not hold come first in updated order, so new
sessions land on top, and a move changes only the moved row (`lib/aeSessionOrder.ts`).
A row moves by a drag onto a row of the same list or by the row menu's Move items
(`shell/AeSidebarRowOrder.tsx`; a submenu on desktop, flat items on a phone). Each row
is an `ae-order` drop target, and `aePointerWithin` drops targets from other lists, so
filing into a folder and pinning work as before and a drop across Triage groups does
nothing. `aeHandleOrderDrop` consumes every `ae-order` drop, because upstream's
`resolveSidebarDrop` turns an unknown target into "remove from project". The order is
one list per user from `GET` and `PUT /v1/ae/sidebar` (`hooks/useAeSidebarOrder.ts`):
refetched on focus, on reconnect and every 60 s while the page is visible; moves queue,
each saved on the latest order; a 409 replays the move once on the fresh order. A
zustand store (`shell/aeSidebarStore.ts`) holds it, and rows, folders and the drag
handlers read it through selectors. In Triage or Manual the list loads up to 100 rows,
the window the background refresh keeps current, so every session reaches its group.
Settings > Chat gains a Session list row with Reset manual order and Undo
(`pages/settings/AeSessionListSetting.tsx`, in `0085`'s section). Upstream hunks:
`lib/sidebarViewPreferences.ts` (the two unions and their arrays),
`pages/settings/AeChatSettingsSection.tsx` (the row), and about twenty small sites in
`shell/Sidebar.tsx`: the ProjectFolder memo, `groupOrder`, `allOrdered`, `groupTitles`,
the folder groups the session hotkeys walk, the hook calls, the drop check in
`handleDragEnd`, the collision filter, the group and Archived renders, `titleContent`
on `SectionHeader` and `ConversationSection`, the labels, the Move menu, and each row's
drop target and insertion line. Upstream main changed the same two unions after v0.18.0
(a Created grouping and ordering), so the next sync conflicts there. Tests:
`aeSessionOrder.test.ts`, `aeTriage.test.ts`, `useAeSidebarOrder.test.tsx`,
`aeSidebarStore.test.ts`, `Sidebar.aeSortModes.test.tsx` (a folder row dropped on a
sibling stays filed) and `AeSessionListSetting.test.tsx`, run by `just web-check`. A
dual review before the PR (Codex, and Claude `/code-review` at high effort) raised 10
points on this patch. Six are fixed here with tests: a just-created session's temporary
id no longer rides along with an order (the server refused every save until the id was
real), trimming past 500 ids keeps the moved row, Reset and Undo go through the
sidebar's save queue, a failed save's toast says every recent move was undone, and a
duplicated error helper and a dead branch are gone. Four are left: Move to bottom ranks
past the display window (scrolling reaches it), Triage counts cover every loaded row,
the dated header comments match the fork's other AE files, and a known limit: past 100
active sessions, an old session that loads late shows at the top of its list until it
is moved. The Archived header uses Tabler's `history` glyph, so it no longer looks like
Reference's, and the drop line (in the sidebar accent, with an end dot) is portaled one
layer above the drag preview, which sits on the pointer and covered it in the real app.

`0103` (2026-10-19) keeps the bulk-select bar inside a narrow sidebar. At the sidebar's
220 px minimum, "N selected" plus the four action icons ran past its edge. The pill is
now a container (`@container/bulk`). Below 13rem of content the label turns
screen-reader-only and a bare count shows in its place (`shell/AeBulkBarCount.tsx`), so
the label keeps its one text node, "N selected", for screen readers and tests. Measured
in the real app on 2026-10-19: nothing overflows from 220 px to 320 px, and the words
return at 250 px. Upstream hunk: two lines in `BulkActionBar` (`shell/Sidebar.tsx`).
Test: `Sidebar.aeBulkBar.test.tsx`, run by `just web-check`.

`0104` (2026-10-19) sizes the compact shortcut chips to their label. `CompactKbd` was a
fixed 16 px square (`size-4`), which fits a single glyph on macOS but not Ctrl or Alt on
Windows and Linux, so the New session row's hover chip read "CtrlAlt N". The chip now
keeps a 16 px minimum and grows with its label (`h-4 min-w-4`), which also fixes the
workspace menu's chips and tooltip shortcuts. At its real width the New session chip
covered the row's label in a narrow sidebar, so the row is a container
(`@container/new-session`) and the chip shows only from 13rem of content. Measured in the
real app on 2026-10-19: hidden from the 220 px minimum to 236 px, shown from 240 px with a
12 px gap to the label. Upstream hunks: one class in `components/ui/kbd.tsx`, two in
`shell/Sidebar.tsx`. Test: `Sidebar.test.tsx`, run by `just web-check`.

`0105` (2026-10-20) lets a drag or the row menu's Move items reorder sessions from any
Ordering, switching the sidebar to Manual. Right after `0102` went live, Reid picked
upstream's project sort ("Sort projects by: Manual order", in the Projects header's ⋯
menu) instead of the session ordering behind the filter icon, and session drag did
nothing, because rows took `ae-order` drops only in Manual. Rows now take them, and the
Move items show, wherever a list can hold an order: the `sidebar_grouping_ui` flag on, no
search, not the Archived display. Outside Manual, a move switches this device's Ordering
to Manual through upstream's `updateView` (passed to `useAeSidebarView` at its one call
site), reads the saved order fresh, then queues the move with the list as it was shown as
its seed, so only the moved row changes place; when another device already saved an order,
that order wins and the move lands on top of it. Moves made while the read is out chain
behind it and apply in the order they were made; leaving Manual first drops them, and a
failed read drops them with the usual error toast. A toast says where to switch back.
Sessions the order does not hold: one created after the newest ranked session goes on top,
as before; an older one goes below the ranked rows, so the older pages Manual loads after
the switch stay below what was arranged. That retires `0102`'s known limit (an old session
loading late showed at the top). The rule runs in both `aeApplyManualOrder` and the
materialize step of `aeMoveInOrder`, so a move still changes only the moved row. Past 500
loaded sessions, the saved order's cap, Move to bottom can leave older unranked rows below
the moved one; Manual loads 100 rows, so that takes a long scroll. A failed read also
drops every move queued behind it. Upstream hunk: the `useAeSidebarView` call's arguments
in `shell/Sidebar.tsx`. Tests: `aeSessionOrder.test.ts`, `useAeSidebarOrder.test.tsx`,
`aeSidebarStore.test.ts` and `Sidebar.aeSortModes.test.tsx` (flag off and the Archived
display show no reorder; a search hides it in the hook; a second move during a slow read
applies after the first; leaving Manual first fires nothing later; a failed read saves
nothing; older rows loading after the switch land below), run by `just web-check`.

`0106` (2026-10-19) lets an extension open a Databricks link through
`navigation.openExternal`. The Admin Center's Databricks section (PR
https://github.com/analyticendeavors/omnigent-ae/pull/138) offers "Open in Databricks" for
the workspace and each SQL warehouse, which the allowlist refused, so the page fell back to
Copy. `isAeDatabricksLinkUrl` in `lib/aeExternalUrls.ts` admits exactly two shapes on any
one-label `<workspace>.cloud.databricks.com` host (Databricks on AWS), https with no
userinfo, port, query or fragment: the workspace root, with or without its slash (the
server sends it without), and `/sql/warehouses/<16 lowercase hex>`. Any workspace means any
extension holding the navigation permission can open another tenant's workspace or the
account console, the same reach the GitHub allowlist (P25) has over any repository; pinning
it to the configured host would need the host to hand the URL out. A punycode label
(`xn--`) is refused so a lookalike name cannot show as Unicode, and Azure Databricks hosts
are not admitted. Upstream hunk: the allowlist test in
`navigation.openExternal` (`extensions/services/useExtensionHostServices.ts`). Tests:
`aeExternalUrls.test.ts` and `useExtensionHostServices.aeGithub.test.tsx`, run by
`just web-check`. Their fixtures use the placeholder host
`dbc-00000000-0000.cloud.databricks.com`. They first carried AE's real workspace host,
which a follow-up patch replaced on 2026-10-21 (pre-publication audit findings A4-codex-01
and A6-claude-18); since the old host still sat in this patch's text, the series was
rewritten the same day to fold that follow-up into this patch (finding RS-codex-01), and
every later patch moved down one number.

`0107` (2026-10-19) shows a bullet beside each note in the session rail's Triage card,
under Absorbed and Unfiled. Each saved note was already its own `<li>` (patches `0098` and
`0100`), but Tailwind's preflight strips list markers, so two notes in a row read as one
paragraph. `AeTriageLines` in `components/aeRail/AeRailTriage.tsx` adds `list-disc` with a
muted marker; the "more in older messages not loaded here" line is `list-none`, since it
describes the list rather than being a note. Test: `AeRailTriage.test.tsx`, run by
`just web-check`.

`0108` (2026-10-19) shows Claude model versions in both model pickers and lists the older
versions the subscription still serves under "Previous models". The host's catalog names
each family bare ("Opus", "Sonnet", "Haiku", "Fable"), so neither the New chat dialog nor an
open chat's model menu said which version a pick runs on, and nothing older than the latest
could be picked. `lib/aeClaudeModels.ts` holds the known ids (Opus 5.5, 5, 4.8, 4.7; Sonnet
5.5, 5, 4.6; Haiku 5.5, 4.5; Fable 5.1, 5; each checked with `claude -p --model <id>` on
2026-10-19). Per subscription row, it relabels a bare family label with its version (a `[1m]`
row reads "Fable 5.1 (1M context)"; a label that already says more is kept) and adds the
older ids of each family the subscription serves. Only the two pickers apply it: the shared
host catalog query in `useHosts.ts` still returns the raw rows, so harness defaults, project
settings, fork, scheduled tasks and the team control are unchanged. The New chat dialog (when
the Claude harness is selected) and `ChatPage` put the older rows in a "Previous models"
submenu (`components/composer/AePreviousModelsSub.tsx`, with an optional `trailing` slot on a
composer section in `ComposerConfigSections.tsx`), and both decide what is previous with
`aeSplitPreviousBy`. An open chat's model chip reads the versioned rows too ("Opus 5.5").
`ChatPage`'s `claudeVersion` now uses the shared parser, which also fixes a dated id such as
`claude-opus-4-20250514` reading its date as the minor version. When a new model ships, add
its id to the list. Tests: `aeClaudeModels.test.ts`, `useHosts.test.tsx`,
`ChatPage.composer.test.tsx` and `NewChatDialog.test.tsx`, run by `just web-check`.

`0109` (2026-10-20) sorts sessions by their status icon under Ordering: Status. Reid
picked Ordering: Status and found a session he had checked as Review between two Working
ones: upstream's Status ordering sorts by live activity (`statusBucket` in
`shell/sidebarNav.ts`: an approval waiting or a failure, unread, running, draft, idle), so
every idle session counted as done and fell by last update. The `ae.applyOrder` call now
wraps both branches of `allOrdered` in `shell/Sidebar.tsx`. Under Status it sorts the
upstream order by the shown status (`aeSortByTriage` in `lib/aeTriage.ts`, stable, in the
Triage groups' order), so the order is the icon first, then live activity, then newest
first, and rows without an icon keep upstream's order. Project folders take the icon order
through `useAeFolderOrder`, newest first within one, since the folder has no live-activity
buckets. The icon is held while the pointer is in the list, sharing Triage's frozen map,
which the store now publishes with the Status flag. Like Triage, Status ordering loads the
list's further pages up to the 100 rows the background refresh keeps current, so a blocked
session on a later page sorts to the top at once. Search results and the Archived display
keep upstream's order, as for Manual. Upstream hunk: the `allOrdered` expression and its
comment in `shell/Sidebar.tsx`. Tests: `aeTriage.test.ts` and
`Sidebar.aeSortModes.test.tsx` (Sessions by icon, then live activity, then newest; a
folder by icon; Updated unchanged), run by `just web-check`; upstream's own Status
ordering test still passes, since its sessions carry no icon.

`0110` (2026-10-19) reads a dead permission hook's approval-wait marker as stale before the
TTL. A deploy SIGTERMs the runner while a PreToolUse permission hook is parked (here the
policy relay answered 502 during the deploy and the hook failed closed to "ask"), and the
hook dies before its cleanup clears its marker. The next runner read that marker as a
pending Claude prompt for the whole `APPROVAL_WAIT_MARKER_TTL_S` (420 s) and refused every
send with "Answer the pending Claude question or permission request before sending a
message", then delivered the buffered messages when the TTL ran out (seen 2026-10-20
03:20Z). A live hook refreshes its marker every 60 s, so once a marker is older than
`APPROVAL_WAIT_ORPHAN_GRACE_S` (90 s), `approval_wait_is_fresh` in
`harnesses/claude_native/bridge.py` probes the pid in its `<digest>.<pid>.wait` name with
`omnigent.inner._proc.process_alive` (Windows-safe; a zombie counts as gone) and treats a
gone process as stale. Younger markers are never probed, so a hook whose pid reads
differently from the runner (a launcher's pid namespace) is never misjudged. The TTL stays
the backstop for a reused pid or a name with no pid. Tests:
`test_approval_wait_marker_of_a_dead_hook_reads_stale_before_the_ttl` and
`test_approval_wait_marker_without_a_pid_falls_back_to_the_ttl` in
`tests/harnesses/claude_native/test_claude_native_bridge.py`.

`0111` (2026-10-20) lists Claude Code's own subagents in the rail's Agents section, running
and finished, where it used to show one running count that dropped a subagent the moment it
finished. Reid asked to see running agents with a short note on what each is doing, and a
separate Finished group confirming that earlier ones ran and the list loaded. A running row
shows the name the Agents tab uses (`childPrimaryLabel`), its elapsed time and one line:
"Waiting on you" while it holds a prompt, else its newest tool call's own description, which
`components/aeRail/aeRailSubagentSteps.ts` reads from `GET /v1/sessions/{id}/items` every 15 s
for at most six running rows (a subagent's newest message is only its prompt, since its work
lands as tool calls). Finished rows sit under a Finished toggle, closed until opened and
remembered in localStorage `ae.rail.agents.finishedOpen`, newest first, eight shown. Rows
the Agents tab's Clear hid stay hidden (`readAeAgentsClearedAt`, now exported from
`shell/AeAgentsSections.tsx`), and the times tick every 10 s between polls.
`fetchAeSessionContexts` now also returns every subagent row (`subagentRows`). Tests:
`AeRailAgents.test.tsx` and `aeRailSubagentSteps.test.ts`, run by `just web-check`.

`0112` (2026-10-20) keeps a Claude Code subagent's child session running until its parent
records its return. The claude-native forwarder posts `subagent.status` idle after any 5 s
lull in a subagent's transcript (`_SUBAGENT_IDLE_THRESHOLD_S`), and the server's child
summary reads idle as `completed`, so a live subagent flipped between busy and finished every
few seconds (sampled 2026-10-20: about 50 of 60 seconds read finished during a 2.5-hour
build). The sidebar, the Agents tab and the rail's Agents section (0111) all misread it; Reid
saw the rail show no agents, then "1 running" a minute later. `omnigent/server/
ae_subagent_liveness.py` holds the logic. The `subagent.status` route holds a lull idle for a
`claude-code-native-ui-subagent` child that carries a native id label and whose parent has no
completion marker yet (`_recorded_completion_status`), republishing its busy status with the
lull's `blocked_on`, background count and response id so those still reach the indicator.
`record_subagent_activity` publishes the child's end on the "returned" edge (idle when
completed or stopped, failed only when it failed, since the forwarder never resends idle); a
replayed completion publishes only when the child has no cached status, so a resumed subagent
is not flipped. Each held lull (re)arms a per-child timer for `CLAUDE_SUBAGENT_STALE_AFTER_S`
(60 minutes) that publishes idle through `_publish_status` if the child is still running with
no completion and no transcript update, so the cache, the parent's rollup and open panels all
settle. Known limits (2026-10-20 dual review): a subagent resumed after its first return
flickers as before; one quiet for over an hour inside a single long command reads finished
until its next step; timers live in memory, so a host death with no held lull leaves the
child running until the next server restart (a deploy restarts the server). Tests:
`tests/server/routes/test_ae_subagent_liveness.py` and
`test_subagent_idle_waits_for_claude_completion` in `test_subagent_status.py`.

`0113` (2026-10-20) folds the session rail's context category rows (used categories, the
autocompact buffer and free space) under their own Categories toggle inside the Context
section, with a count at its right end like the tool, memory, skill and agent lists. Reid
asked for it shut by default in a new chat: the fold state lives in
`AeContextCategoryRows`' open set and `AeRailContext` keys `SnapshotBody` by session id, so
a session always opens folded and stays as set until it is left or reloaded. The
deferred tool rows and the lists stay outside the fold. The toggle markup is now one
`FoldToggle` shared with the lists. Tests: `AeContextCategories.test.tsx` and
`aeRail/AeRailContext.test.tsx`, run by `just web-check`.

`0114` (2026-10-20) finishes 0113 on Reid's review: no detail rows show until Categories is
opened. The deferred tool rows (MCP tools and System tools, muted with a dash since they cost
nothing in the window until Claude loads them) move inside the fold after free space, and
the fold's count includes them. The Compact session button is now "Compact" and sits on the
countdown's line; the countdown takes `basis-0` so the row truncates the text instead of
wrapping the button. Tests: `AeContextCategories.test.tsx` and `aeRail/AeRailContext.test.tsx`.

`0115` (2026-10-20) tidies 0113 and 0114 after Reid's look and the dual review. The Categories
fold adds its bottom margin only while open and with lists below it, so a shut fold sits in
the lists' column with no extra gap. The countdown carries its text as a `title`, since a
narrow rail can truncate it beside Compact. `AeRailContext.test.tsx` gains a test that moves
the rail to a second session and back to the first (cached, so it draws without a reload):
the fold opened in the second comes back shut, which fails without the `SnapshotBody` key.

`0116` (2026-10-20) adds a status block to the sidebar's session hover card, so a session's
current activity shows without opening it. `SessionTooltipContent` in `shell/Sidebar.tsx`
takes the row's `sessionState` (the one its icon shows) and renders
`components/AeSessionHoverStatus.tsx` under the title. The block mounts only while the card
is open and reads one page of the session's newest items through `lib/aeSessionPeek.ts`,
again every 5 s and at once when the row's state or update time changes: the current turn's
newest step, labelled as the rail's Agents section labels it (0111), shown as "Now" until
its result arrives and "Last step" after; the question of an AskUserQuestion only while it
is the newest call and unanswered, else "Approve:" with the step a permission prompt holds;
the turn's start (the user's own message, by `itemsToBlocks`' rule, so harness and agent
notices never restart it); and the last reply and last error as separate plain lines, the
error shown only for a failed row. Waiting rows instead list up to two running agents with
their newest steps; a scheduled row only reuses its existing "Paused; ... wakes it" text and
fetches nothing. When the turn's start lies past the 30 items read, the head reads
"Working" without a time (2026-10-20 dual review: accepted, since a deeper read costs every
hover). Tests: `AeSessionHoverStatus.test.tsx`, `aeSessionPeek.test.ts` and one hover
case in `Sidebar.test.tsx`, run by `just web-check`.

`0117` (2026-10-20) is the host and picker half of shared Claude accounts, so a second
AE user's host can use company-paid Claude accounts that the admin manages, without
copying tokens between hosts. The server half is out of tree
(`ae_omni_policies/shared_accounts.py` and `shared_accounts_routes.py`). A host knows a
shared account only by its id, `shared:<name>`; host account names cannot hold a
colon, so a host's own "Team" and the shared "Team" never clash. The logic is the new
`omnigent/onboarding/ae_shared_claude_accounts.py`: `is_shared`, the host's descriptor
for a selected shared id, and `shared_account_env`, which at launch asks
`GET /v1/ae/claude-accounts/shared/<name>/token` with the runner's own server
credential (`_make_auth_token_factory`, the bearer its host gave it, and
`RUNNER_SERVER_URL`) and returns the launch environment, the token held nowhere else.
Upstream files change by a few lines each: `claude_accounts.py` (selecting a shared id
stores only the id as the active account; `_read` accepts it; `account_descriptors`
reports it; `account_env` and `account_label` hand shared ids to the new file; add and
rename refuse them with "Shared accounts are managed in Admin Center."), `ambient.py`
(Claude login detection counts a shared pick without fetching its token), and `0099`'s
`ae_fork_claude_account.py` (a fork may pick a shared account the source host does not
list, checked through `known_on_server`, a resolver the AE package registers). Web: the
new `web/src/lib/aeSharedClaudeAccounts.tsx` fetches `GET /v1/ae/claude-accounts/shared`
(names and labels only) and merges it after the host's own rows;
`useDetectedCredentials` in `useHosts.ts` calls it (four lines), `ClaudeAccounts.tsx`
shows the Shared tag (Tabler `users-group`, inlined) and no Rename on a shared row, and
`0099`'s `AeForkClaudeAccount.tsx` shows the tag in the fork dialog. Tests:
`tests/onboarding/test_ae_shared_claude_accounts.py` and a case in
`test_ae_fork_claude_account.py` (both in `just upstream-smoke`), and
`aeSharedClaudeAccounts.test.tsx` with new cases in `ClaudeAccounts.test.tsx` and
`AeForkClaudeAccount.test.tsx` (in `just web-check`). It sits on the fork branch
`ae/shared-claude-accounts` (since deleted from the fork; the commit is on the series branch), based on the commit `main` pinned
before it (`87e867b`). The SDK executor reads the account env on a worker thread
(`claude_sdk_executor.py`, one line), because a shared account's token is a network fetch
and would otherwise stall the event loop each turn (2026-10-20 dual review).

`0118` (2026-10-20) previews a pull request when the pointer rests on a chat link to it.
`WorkspaceFileLink` in `components/blocks/ChatMarkdown.tsx` wraps a link that
`githubPullRequest` recognises in `components/AePrLinkHoverCard.tsx`, a Radix hover card
(300 ms open delay). Its body mounts only while open and reads `fetchAePrCard` under the
merge card's query key (`["ae-pr", repo, number]`) with the card's 30 s poll as its
`staleTime`, so a pull request whose card is on screen opens with no fetch. It shows the
state pill in the merge card's colors (an unknown state falls back to a plain pill), repo
and number, title, author, additions and deletions, files changed, and `aeCiText` while
open. A failed read gets one muted line naming the cause: no GitHub token, 404 (no such
pull request or the token cannot see it), 401 or 403, else GitHub not answering. The link
is matched on origin and path, so a comment anchor still previews. The state colors are
copied rather than imported from `AePrCards.tsx`, which imports `ChatMarkdown.tsx` itself.
The link keeps upstream's URL `title` (dual review, 2026-10-20: the native tooltip can show
beside the card, kept because upstream's test and links with anchors rely on it). Tests:
`AePrLinkHoverCard.test.tsx`.

`0119` (2026-10-20) shows the effort a Claude session runs at when none was picked.
`_auto_create_claude_terminal` in `runner/native/orchestration.py` calls
`runner/ae_launch_effort.py` inside the trust-seeding `try`, so a cancelled or failed call
still releases the launch's routers. Unless the launch args carry `--effort`, it reads
`effortLevel` in Claude's precedence (`/etc/claude-code/managed-settings.json`, the
workspace's `.claude/settings.local.json` and `.claude/settings.json`, then
`settings.json` in the pane env's `CLAUDE_CONFIG_DIR`, else `$HOME/.claude`) and PATCHes
the label `ae.claude_effort_default` (`none` when no file names a level); a failed PATCH
only logs. The dual review (Codex and Claude, 2026-10-20) moved it from `reasoning_effort`
to a label: writing the pick field pinned the default as `--effort` on every relaunch,
could overwrite a pick made during launch, and ignored workspace settings and pass-through
`--effort`. Two upstream tests in `test_app_sessions_native_terminals_autocreate.py` that
count the launch's session PATCHes now skip this one. In the web, `lib/aeEffortDefault.ts`
reads the label from the `["conversations"]` cache (as the session chip reads `ae.status`;
null with no query client), and `SessionHarnessPicker` in `pages/ChatPage.tsx` checks the
pick or else that level and labels the row "Effort: High (default)", or "Effort: Claude
default" with no level, for a Claude session outside smart routing. Claude Code's built-in
per-model default is not known to OmniGent and is not guessed. Tests:
`tests/runner/test_ae_launch_effort.py` and `aeEffortDefault.test.ts`.

`0120` (2026-10-20) puts the check before the model name in the composer menu's
two-column model grid (`CompactConfigChoice` in `pages/ChatPage.tsx`, from 0062). The
checkbox item draws its check `absolute right-2`, which in a grid cell lands beside the
next column's model. The grid's items take `pl-7!` and `pr-2!` and move the indicator to
`left-1.5`; the `!` is needed because `.composer-agent-menu` in `index.css` sets item
padding outside Tailwind's layers. Verified in the real app against the live server (a
session on Opus 5.5 shows the check before "Opus 5.5"). No unit test: jsdom has no layout.

`0121` (2026-10-20) folds the phone session menu's Status and Move items under one row each.
On a phone the menu listed every Status value and every Move item inline under headings,
about 20 rows, and ran off the bottom of the screen. The new `shell/AeMenuFold.tsx` row
shows the label, the current value (Status shows the stored one with its icon) and a
chevron; tapping it shows or hides the items in a tinted block under it and keeps the menu
open (`onSelect` calls `preventDefault`). `AeStatusMenu.tsx` and `AeSidebarRowOrder.tsx`
use it in their mobile branches only; desktop keeps its side flyouts. Tests: the mobile
cases in `AeStatusMenu.test.tsx`, `Sidebar.aeStatus.test.tsx` and
`Sidebar.aeSortModes.test.tsx`, run by `just web-check`.

`0122` (2026-10-20) is the dual review of 0121. Status and Move each kept their own open
state, so opening both brought back the 20-row menu; one module-wide value in
`AeMenuFold.tsx` now holds the open fold, so opening one shuts the other, and a closed menu
resets it. The opened group scrolls into view (the menu scrolls once it runs out of room),
and the row names its group with `aria-controls`. The phone Move test checks Move's items
alone, then that opening Status shuts Move. Left as is: the value reads word then icon, as
in the mockup Reid picked; arrow keys do not open a fold (Enter and Space do), since the
fold is phone only. Both sit on the fork branch
`ae/v0.18.0-mobile-menu-fold` (since deleted from the fork; the commit is on the series branch), based on the commit `main` pinned
before them (`4875f69`).

`0123` (2026-10-20) predicts the user's next prompt after each finished Claude turn and shows
it as ghost text in the composer (https://github.com/analyticendeavors/omnigent-ae/issues/45).
Claude Code's own prompt suggestions appear only in print/SDK mode
(`--prompt-suggestions`, behind `CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION`); the interactive TUI
neither draws nor records one, so `harnesses/claude_native/ae_prompt_suggest.py` (new) makes
a side call. `forwarder.py` gains a few lines: on the parent's `Stop` hook, once its idle edge
is posted, `schedule_prompt_suggestion` starts a background task (the hook pass never waits
on it); a parent `UserPromptSubmit` and a `/clear` or `/fork` rotation cancel it, and a new
`Stop` cancels the previous one. The task skips sub-agent sessions (one
`GET /v1/sessions/{id}`, cached), hooks older than two minutes, and turns whose transcript
tail still holds a tool call without a result (an AskUserQuestion or permission prompt), then
runs `claude -p --model haiku --safe-mode --setting-sources "" --settings
'{"disableAllHooks": true}' --strict-mcp-config --tools "" --disable-slash-commands
--no-session-persistence --output-format text --system-prompt ...` with the prompt on stdin,
an environment without `OMNIGENT_*`, `RUNNER_*` or Claude Code session variables, and
a per-call temporary dir as cwd and Claude config dir (see the review fixes below), killed after 15 s. Each flag was checked in
`claude --help` (2.1.305), and a manual run on the box (2026-10-20) with a project settings
file whose `Stop`, `SessionStart` and `UserPromptSubmit` hooks touch marker files proved the
isolation: plain `claude -p` fired all three and wrote a transcript under
`~/.claude/projects`; the side call's flags fired none and wrote nothing (`--safe-mode` alone
also stops the empty auto-memory folder `--setting-sources ""` leaves). `NONE` or a failure
posts nothing; an answer is cut to one line of 120 characters and posted as
`external_session_suggestion`. The server (`routes/_sessions/ae_session_suggestion.py` and
`util/ae_session_suggestion.py`, new; `common.py`, `routes_events.py`, `schemas.py`,
`openapi.json`) validates one non-empty line and publishes the transient
`session.suggestion`, never stored. The web keeps the latest per conversation
(`lib/aeSuggestion.ts`, new; `events.ts`, `sse.ts`, `aeStreamObserver.ts`, `chatStore.ts`,
`conversationState.ts`), drops one that lands while a turn runs, and clears it when a turn
starts or the session rotates. `ChatComposer.tsx` takes an `aeSuggestion` prop and draws
`components/composer/AeSuggestionGhost.tsx` over the empty textarea (the placeholder hidden,
the chip's space kept by a flex row); plain Tab fills it before the caller's key handler
runs, and Tab with no ghost shown reaches the caller as before. `ChatPage.tsx` passes the
store's suggestion only while no turn runs and the box takes input. Off unless
`AE_PROMPT_SUGGESTIONS=1` is in the runner's environment. Tests:
`tests/harnesses/claude_native/forwarder/test_ae_prompt_suggest.py` (a fake `claude` on PATH:
isolation flags and environment, timeout and kill, `NONE`, the skip rules, cancel on a newer
turn, the switch, the forwarder hook-up, a hanging call not blocking the hook pass) and
`tests/server/integration/test_ae_session_suggestion.py`, run by `just upstream-smoke`;
`aeSuggestion.test.ts`, `store/aeSuggestion.test.ts` and `ChatComposer.aeSuggestion.test.tsx`,
run by `just web-check`. It sits on the fork branch
`ae/v0.18.0-prompt-suggestions` (since deleted from the fork; the commit is on the series branch), after `0122`.

Review fixes folded into `0123` (2026-10-20 dual review, ten items, all approved). A
measured run of the side call's exact flags rewrote `~/.claude.json` and left a backup in
`~/.claude/backups`, a write race with every live session; each call now gets a fresh
`mkdtemp` dir (removed afterwards) holding its cwd and a private `CLAUDE_CONFIG_DIR`, which
receives only the `claudeAiOauth` entry of the credentials file (mode 0600, and only while
the token stays valid for ten more minutes, so the side call never refreshes and rotates
the token the live sessions hold) or nothing when `CLAUDE_CODE_OAUTH_TOKEN` is set; a real
call that way authenticated and left `~/.claude.json` byte for byte the same. The reply now
comes from the `Stop` payload's `last_assistant_message` (a new `ClaudeHookRecord` field in
`bridge.py`, three lines), since the hook can fire before the transcript holds the turn's
last lines; the transcript tail supplies the prompt, and the pending tool call skip applies
only without it. Both forwarder `CancelledError` exits (teardown and supervisor restart)
cancel the call, a post never follows a closed client, and cancel or timeout kills the whole
process group. A typed `UserPromptSubmit` posts the null clear when a suggestion was shown.
The call runs only on the default provider: no gateway, Bedrock, Vertex or Foundry variable
in the runner's environment, no `apiKeyHelper` or such `env` in the session's
`claude-settings.json`, and no host launch config or managed gateway. On the web the grey
text lets taps through (only the chip fills), Tab is ignored mid-composition, and Esc
dismisses it until the next suggestion. `external_session_suggestion` joined the audit's
transient set. A session on a named Claude account (2026-10-20, Reid's call) gets no call:
the account's token reaches only the terminal's environment, so a side call from the
forwarder would bill the host's default login. The check reads the bridge dir's
`claude_account`, which the terminal's statusLine shim rewrites from its own
`OMNIGENT_CLAUDE_ACCOUNT` before every render (empty for the default login); a missing file
also skips. The forwarder's environment cannot tell, since the launch blanks the inherited
name. No account token is ever copied into the call. Skipped: suggesting only while someone views the session, since presence
lives in the server's memory and reaches clients only on the session stream; the forwarder
would need its own stream subscription.

`0124` (2026-10-20) reads Claude Code's per-model effort levels for 0119's default effort.
Checked live after ae-v0.18.0.22: every relaunched session got `none`, because Claude Code
2.1.304 writes effort under `modelSettings[<model id>].effortLevel` and the box's
`~/.claude/settings.json` has no top-level `effortLevel`. `claude_settings_efforts` in
`runner/ae_launch_effort.py` returns a map: the top-level level under `"*"` and each model's
own level under its id, each key from the first source in 0119's precedence that sets it
(a model's own level in a lower file beats a top-level level in a higher one; Claude's
exact rule here is not documented, and the most specific setting wins). The label holds
that map as compact JSON, or `none`. In the web, `aeEffortDefaultFor` in
`lib/aeEffortDefault.ts` picks the level for `effectiveModel` (by id, by id without a
`[1m]` style suffix, or through the picker option whose id it is), else `"*"`; a plain
level from 0119's format still reads as `"*"`. The hook still returns the raw label string,
so `useSyncExternalStore` gets a stable value. After the dual review (Codex and Claude,
2026-10-20): both sides of the match go through `comparableModelId` (now exported from
`lib/codexNativeModels.ts`, one line) after mapping a picker alias to its wire model, so
`opus[1m]` and a stored `claude-opus-5-5` agree; before the session reports a model, the
picker's default model stands in; values that are not Claude efforts are ignored; and the
runner drops per-model entries (keeping `"*"`) until the JSON fits the server's 256
character label limit, which would otherwise cut it mid-object. Kept as is: Claude's
precedence between a higher file's top-level level and a lower file's per-model level is
not documented, so the more specific per-model level wins; upstream's
`read_user_effort_level` (CLI-created sessions only) still reads the top-level key. Verified with vite dev against the live
server and the new label injected into the session list response: "Effort: High
(default)" with High checked. Tests: `tests/runner/test_ae_launch_effort.py` and
`aeEffortDefault.test.ts`.

`0125` (2026-10-20) closes 0112's in-memory timer gap: a subagent that died before its first
quiet spell, or across a server restart, stayed Running in the rail forever, and its parent
read "Waiting on 1 agent". Seen live: child `c34092b1f6d44843979636f3a708e33e`
(`general-purpose:a20c86b13faa11d46`) died about a second after launch when a deploy
restarted the host at 20:28Z, and `GET /v1/sessions/{id}` still answered `running` hours
later. 0112 armed the 60-minute staleness timer only inside `hold_premature_lull_idle`, so a
child with no lull never got one, and the module-level `_stale_timers` dict empties on every
restart while the row's persisted `live_status` keeps saying running. Two hooks, the logic in
`omnigent/server/ae_subagent_liveness.py`: `note_claude_subagent_status` runs after the
`external_session_status` route's `_publish_status` (`routes/sessions/routes_events.py`, one
line) and arms the same timer on a Claude child's first running edge, leaving a pending one
alone; `start_stale_sweep` runs from the server lifespan (`server/app.py`, beside the metrics
task) as a background task. The sweep reads the sub-agent ids whose `live_status` is running
in one query on `omnigent_conversation_metadata` (capped at 500), loads them in one batched
`get_conversations`, and hands each Claude child to `settle_stale_claude_subagent`: quiet past
the cap with no recorded completion settles idle, the rest are re-armed for the time
remaining, a child with a completion is left alone. That check now takes the row it was given
and, with no cached status, reads the row's `live_status`, which is what readers see after a
restart. Best-effort: any failure logs a warning and startup carries on. It sweeps the default
workspace only (the box runs one). The query reaches the SQLAlchemy store's private `_session`
maker; a store without one sweeps nothing and logs a warning. After the dual review (Codex and
Claude, 2026-10-20): a child the status cache already knows when the sweep reaches it (a host
reconnect restored it first) only gets a timer, never a settle, so live evidence beats the
startup snapshot; the 500-row cap logs a warning when reached. Kept as is: a `waiting` child is
not swept (0112 never settled one either), and timers are not cancelled at shutdown (one event
loop per server process). Tests: `tests/server/routes/test_ae_subagent_liveness.py`
(first running edge arms the cap and settles a child that never lulls; a restart's leftovers
are settled, re-armed or left alone; a restored child is only re-armed; both warnings) and `test_running_status_arms_claude_subagent_cap` in
`test_subagent_status.py`.

`0126` (2026-10-20) fixes the flaky "applies the move on top of an order saved on another
device" case in `Sidebar.aeSortModes.test.tsx`, which failed CI on
https://github.com/analyticendeavors/omnigent-ae/pull/162 and
https://github.com/analyticendeavors/omnigent-ae/pull/168 and passed on a rerun. Root cause, in the test harness: a drop leaves dnd-kit's capture-phase `click`
listener on `document`, which stops every click, for 50 ms (it is removed with
`setTimeout(..., 50)`), and the suite's `afterEach` waits only 20 ms. The case clicks Move
to bottom right after the previous case's drag; a click inside that window never reached
React, so Radix never ran the item's select, the move never ran and the case waited for a
PUT that never came. Proof: with dnd-kit's 50 ms timer stretched to 2 s the case failed 4 of
4 with the listener live at the click (four other click cases failed with it), and before
the fix 8 of 10 drags returned with it still live, 0 of 10 after. The `drag` helper now
waits 50 ms after the drop, a timer that starts after dnd-kit's and so fires after it; no
product code changes. `Sidebar.dragOverlayPortal` and `Sidebar.pinReorder` drag the same
way and have not flaked; they are left as they are.

`0127` (2026-10-20) moves managing shared Claude accounts into Settings, Claude accounts,
beside the host's own logins. The new `web/src/shell/AeSharedClaudeAccountsGroup.tsx` draws
a Shared group: each shared account with its id and who added it, selectable for new chats
through the host's own `claude-oauth-select`, plus an admin's Rename, Remove (asking once)
and + Add. The Add form opens only from + Add and closes on Cancel or a successful add; the
token field is a password input cleared on submit. `aeSharedClaudeAccounts.tsx` gains the
full list read and the add, relabel and remove calls (`GET` and `POST
/v1/ae/claude-accounts/shared`, `POST .../{name}/label` and `.../{name}/delete`), each
refusal showing the server's own message. Admin is `getCurrentIsAdmin()` (the `/v1/me`
probe) or the list's `can_manage`. `ClaudeAccounts.tsx` changes by a few lines: the full
view skips shared rows in the host's list and renders the group last, refetching the host's
accounts after a change; the compact pickers are unchanged. Tests: new cases in
`ClaudeAccounts.test.tsx` (run by `just web-check`). It sits on the fork branch
`ae/settings-shared-accounts` (since deleted from the fork; the commit is on the series branch), after `0126`.

`0128` (2026-10-20) makes 0123's prompt suggestions work in every session: a Claude session
on a named account, and Codex sessions (Reid's call after
https://github.com/analyticendeavors/omnigent-ae/pull/164;
https://github.com/analyticendeavors/omnigent-ae/issues/45). The side call, its isolation,
login, provider check, sub-agent check, one-line trim, cancel, clear and event post moved
from `claude_native/ae_prompt_suggest.py` to `harnesses/ae_prompt_suggest_core.py` (new),
which both harnesses import: the call runs Claude whichever harness asked, so it belongs to
neither, and the Codex forwarder importing Claude's module would make the Claude file the
owner of shared code. The Claude module keeps the transcript reading, the bridge dir
account file and the `Stop` scheduling. Named accounts: 0123 skipped a session whose
`claude_account` named an account, since the forwarder's environment only has the default
login. Now `account_login_env` resolves the name with `claude_accounts.account_env`, the
function the terminal launch reaches through `account_env_for_launch` (`main.py`), and
passes the result (`CLAUDE_CODE_OAUTH_TOKEN`, with `ANTHROPIC_API_KEY` and
`ANTHROPIC_AUTH_TOKEN` blanked as the launch does) to `run_side_call` as `login_env`,
layered over the process environment; `copy_login` then sees the token and writes nothing.
An empty file keeps the default login; a missing file (no render yet) or a name this host
cannot resolve skips with a debug line that names the account and the error type, never
the token. Proven on the box: `account_login_env("AE Backup")` and one real
`claude -p --model haiku` with `CLAUDE_CODE_OAUTH_TOKEN` removed and `CLAUDE_CONFIG_DIR`
pointed at an empty dir answered; the same call without the account found no login. Codex:
`codex_native/ae_prompt_suggest.py` (new) notes each completed `userMessage` and
`agentMessage` per session and turn, and on a parent thread's live `turn/completed` whose
status edge is `idle` (posted by `_handle_terminal_turn_boundary_inner`, the same edge the
web reads as the turn's end) starts the shared call on the host's active Claude account,
resolved with `account_env_for_launch(account_name=None)` as a terminal started without a
choice would be. Codex sends a turn's `item/completed` events before its `turn/completed` on
one ordered stream, and the forwarder handles them one at a time, so the turn's text is
complete by then; a `turn.items` list in the notification fills in a missed item (the
app-server schema, generated from codex-cli 0.156.1, marks `items` as what the payload
currently holds). Skipped: child threads (their events reach the hook without forwarder
state), sub-agent sessions, interrupted or failed turns, a reply carrying `questions`, a
Plan turn whose implementation prompt is about to ask (checked before that prompt blocks
on the answer), a `completedAt` older than two minutes, and hosts whose Claude runs on a
gateway, Bedrock or Vertex. A `turn/started` cancels a call in flight (its `running` edge
already clears the composer, so no extra null post); a `/clear` rotation cancels it and
forgets the noted turns, and the forwarder's exit cancels it.
`forwarder.py` gains 29 lines: the import, one state field, and those five hook points.
Both forwarders run inside the runner, so `AE_PROMPT_SUGGESTIONS` reaches Codex through the
same `OMNIGENT_RUNNER_ENV_PASSTHROUGH` entry as Claude. Tests:
`tests/harnesses/claude_native/forwarder/test_ae_prompt_suggest.py` (a named account's
token reaches the fake `claude` by env with no login file in its config dir and never in the
logs, the default account keeps the default login, an unresolvable or unknown account
skips) and `tests/harnesses/codex_native/forwarder/test_ae_prompt_suggest.py` (new: one call
and one event per turn end, the `turn.items` fallback, each skip, a new prompt cancelling
the call and killing its process, the clear, the forwarder's exit, the switch), run by
`just upstream-smoke`. It sits on the fork branch
`ae/v0.18.0-prompt-suggestions-all` (since deleted from the fork; the commit is on the series branch), after `0127`.

Review fixes folded into `0128` (2026-10-21 dual review, Codex found nothing, eight Claude
items, all approved). Codex calls run on the host's active account rather than always the
CLI's credentials file. `ANTHROPIC_API_KEY` joined the provider keys, so a raw API key
skips the call. `state.shown` is set before the suggestion's POST, so a cancel mid-POST
still sends the null clear. Named accounts resolve through `account_env_for_launch`, which
keeps the launch's provider-conflict check (the duplicate `OMNIGENT_*` strip went, since
`side_call_env` drops those). The Codex prompt reader reuses the forwarder's
`_user_message_text` and `_is_codex_skill_wrapper`, so a skill block with typed text keeps
the text, and the hook takes the posted edge's `turn_id`. The Claude side reads the account
name and the provider verdict once per forwarder, again only when `claude_account` changes;
the token is still resolved per call and never cached. The Codex notes skip child
sessions, a rotation drops them, and only a reply's last 2,000 characters (a prompt's
first 600) are kept. Skipped: retiring the `__all__` re-exports in the Claude module (out
of scope).

`0129` (2026-10-20) folds merged and closed pull requests under a message. Reid's
screenshot of a finished session showed three full Merged cards (about 550 px) below a
TLDR that already linked all three. `AeInlinePrCards` now reads each card through the
cards' own `["ae-pr", repo, number]` query (`useQueries`) and splits the list: open, draft
and not-yet-read pull requests render `AePrCardView` as before; merged and closed ones go
to the new `AeMergedPrFold.tsx`, one row with the count and numbers (the repo too when the
fold spans two), opening to one titled line per pull request, each of which opens its full
`AePrCardView`. The card still does the fetching; the fold's observer is enabled only for a
folded closed pull request, polling it every 30 s so a reopened one comes back as a card.
A pull request merged from a card on this page stays a card, with its after-merge note:
`ConfirmMerge`'s mutation now has the key `["ae-pr-merge", repo, number]` and
`gcTime: Infinity`, and the chat reads the successful ones with `useMutationState`, which
survives the transcript's virtualized remounts. One merged anywhere else folds on the next
poll. The GitHub panel's cards are otherwise unchanged. Tests: six cases in
`AeInlinePrCards.test.tsx`.

`0130` (2026-10-20) shows a failed Claude Code subagent as Failed instead of finished, and
makes the rail's Agents section and the Agents tab read the same rows. Seen live in session
`1b35117685d64c6794969f1d9db317de`: child `a1e6cf550ae04561a823282fc1b587dc`
(`general-purpose:aaaf60903a50f23e5`) stopped at 23:49:07Z with three image reads that never
returned, the parent recorded `session.subagent.returned` with status `failed` at 23:50:54Z,
and after the deploy restarted the server at 00:15:26Z the rail read "3 finished". Three
causes. Server: `_child_session_summary_from_conversation` (`routes/_sessions/helpers.py`)
read only `_session_status_cache`, which a restart empties, so the row's persisted
`live_status` of `failed` was lost and the child read idle; a cache miss now keeps a
persisted `failed` (two lines). Web: `splitAgentSections` (`shell/aeAgentsPaneModel.ts`)
filed failed rows under Finished; it now returns them as `failed` (`isChildFailed`), and
`AeAgentsSections.tsx` and `AeRailAgents.tsx` show them in an always-open Failed group with
Tabler's alert-triangle icon. The rail's summary is `aeRailAgentsSummary`, "1 running · 1
failed · 2 finished" with zero parts left out. The tab's Clear also clears failed rows. Web:
the rail read subagents from its own 60 s `fetchAeSessionContexts` poll while the tab reads
`useChildSessions`, which the session stream patches live, so after a resume the tab showed
Running a minute before the rail; the rail now reads `useChildSessions(sessionId)` filtered
by `isNativeSubagent` (now exported from `aeSessionContext.ts`). Left as is: elapsed time
still counts from `created_at`, since a SendMessage resume is not mirrored into the child's
items and the summary carries no run start; showing run time needs a new summary field.
Tests: `test_child_summary_keeps_a_persisted_failure_after_a_restart` in
`tests/server/routes/test_ae_subagent_liveness.py`, and failed-row cases in
`AeRailAgents.test.tsx`, `AeAgentsSections.test.tsx` and `aeAgentsPaneModel.test.ts`, run by
`just web-check`.

`0131` (2026-10-20) makes the merged pull request row from `0129` easier to read. Reid's
screenshots: the row's "#173 #172 #175" were plain text, and the opened list's lines did not
look like they opened. Each number is now a link (`target="_blank"`, like the line's
open-external icon) wrapped in `AePrLinkHoverCard` from `0118`, so hover or focus shows the
same preview as the chat's inline pull request links and reads the same `["ae-pr", repo,
number]` query. A link cannot sit inside a button, so `AeMergedPrFold`'s header is now a div:
the toggle button holds the caret, icon and count, and its `::after` covers the row, so a
click anywhere but a number still opens the fold; the numbers sit above it and stop
propagation. Each opened line's button now starts with the header's `Chevron` (Tabler
chevron-right at `size-4`, turned a quarter while that line's card is open). Tests: two cases
in `AeInlinePrCards.test.tsx`, with the existing row text checks now read from the fold.

`0132` (2026-10-20) lets the prompt suggestions from `0123` and `0128` offer alternatives. Reid
asked how to pick between two or three good guesses and chose, from three mockups, cycling in
place with Copilot's Alt+] and Alt+[, plus a Settings field to rebind them. The side call's
system prompt now asks for up to three clearly different guesses, best first, one per line, in
the same single Haiku call. `clean_suggestions` (replacing `clean_suggestion`) strips list
markers and quotes, stops at a `NONE` line, drops bracketed asides and near duplicates
(difflib ratio 0.85 or more, unless the differing words carry a digit or an identifier, so
"Merge PR 121" and "Merge PR 122" both stay), and keeps three at most. The event carries
`data.suggestions` and still sets `data.suggestion` to the top guess, so a page loaded before
the deploy keeps working; the route accepts either, validates 1 to 3 lines of 120 characters,
and `SessionSuggestionEvent` gains `suggestions`. On the web the store holds the list
(`aeSuggestion: readonly string[] | null`), `useAeSuggestionCycle` holds the shown index, and
the composer's key handler steps it with the chord from `lib/aeSuggestionKeys.ts`, matched on
`event.code` because Option on a Mac turns the brackets into quote characters; the step calls
`stopPropagation` so no window hotkey on the same keys fires too. The chip reads
"Tab to use | 1/3 >", a tap on the counter steps forward (the phone path), and the grey text
wraps instead of truncating, with the textarea held at least as tall as the wrapped text and
never below its own `min-height`. Settings > Chat gains Suggestion keys: Change records the
next combo from a window capture listener (Safari does not focus a clicked button), refuses a
bare key, Tab, Esc and Enter, the other action's combo and every app hotkey in
`hooks/use*Hotkey.ts` plus Cmd/Ctrl+A, C, V, X, Y and Z, and saves per browser in
`omnigent:ae-suggestion-keys`; Reset puts the other action back too when it holds this one's
default. Review fixes folded in (2026-10-20 dual review: Codex two, Claude ten, all ten
applied): the `NONE` stop and asides, the identifier rule for duplicates, the textarea floor,
the window listener for recording, the reserved list (Ctrl+Alt+V had toggled dictation), the
Reset collision, one shared storage listener, and an in-memory hold when storage is blocked.
Tests: new cases in `test_ae_prompt_suggest.py`, `test_ae_session_suggestion.py`,
`ChatComposer.aeSuggestion.test.tsx`, `aeSuggestion.test.ts` and `store/aeSuggestion.test.ts`,
and new `aeSuggestionKeys.test.ts` and `AeSuggestionKeysSetting.test.tsx`.

`0133` (2026-10-20) stops a closed subagent from counting toward its parent's hourglass badge
(`active_child_count`, `0074`). Seen live: parent `a2e393e9f4ad4f6caac2e2b3f7ae3b1e` read
`active_child_count: 2` for hours; its children `2cfcded225104966a7fffa1e915b385b` and
`ee95b92ff2444b1eba7a458485d05d58` had been closed with `sys_session_close`, whose REST path
PATCHes `archived: true`, while `_session_status_cache` still read running, and with their
runners gone no idle edge ever came. A deploy emptied the cache and the count, but the stored
`live_status` still read running. Root cause: archiving a session left its busy mark in
place, and `session_active_child_count` did not skip archived children (the child ids come
from `list_child_conversation_ids_by_parent`, which includes them). Two parts. The session
list and the updates stream (`routes_core.py`, three call sites) now pass
`include_archived=False` to that query, a new keyword (default `True`, so child recovery and
the stop sweep still see every child) on the store and its interface; the `archived` flag is
on the `conversations` row the query already reads, so the badge needs no extra query and is
right on every replica and after a restart. A first version kept an in-memory set of
archived ids instead; the dual review (Codex and Claude both) showed it drifts across
replicas, misses a cross-replica Undo and only grows, so the stored flag won. The status
roll-up reads the same filtered ids, so a closed child no longer makes its parent's row read
running either. `settle_archived_session` in `routes/_sessions/ae_session_activity.py`, one
call in `_archive_stop` (`orchestration.py`, after the best-effort stop, past the Undo
grace), publishes idle for a session still marked running or waiting, reading the stored
`live_status` when the cache has no entry; `_publish_status` also persists the stored
status, and the helper cancels `0125`'s staleness timer. `0125`'s settle helpers are
Claude-subagent-only (they wait for a completion marker), so this reuses their publish and
timer pieces rather than them. `failed` is left alone. Left as is: a scheduled run cut off
by an archive is recorded succeeded, as upstream's own intentional stop records it; a
restart inside the 8 s Undo grace loses the teardown, so that child's stored status keeps
reading running (it no longer counts); the two rows seen live keep their stored `running`
for the same reason. Tests: five cases in `tests/server/routes/test_ae_session_activity.py`
(a closed child leaves the count while an open running sibling stays, and Undo restores it;
an archived child with an approval does not count; the query keeps archived children unless
asked; the settle only moves running and waiting; `_archive_stop` settles a closed running
child).

`0134` (2026-10-20) shows the effort a Claude session actually runs at and lays the chat
composer's model menu out as one column. Reid: the menu said "Effort: Claude default" and he
needed the level; the chip under the composer should carry it beside the model as desktop
Claude Code's "Opus 5.5 Extra" does; and the whole popover felt clunky next to desktop's
list. He picked the desktop-list layout from three mockups. `lib/aeEffortDefault.ts` gains
`CLAUDE_CODE_DEFAULT_EFFORT`, Claude Code's own per-model default read from the model
catalog inside its binary (2.1.306; Opus 5.5 medium, Fable 5.1 high, Sonnet 5.5 medium,
Haiku 5.5 medium, Opus 5 and Sonnet 5 high, Opus 4.7 xhigh), `aeEffortResolved` (the
runner's settings-file level from `0119`/`0124` first, tagged `settings`, else the table,
tagged `claude`), `aeClaudeEffortLabel` (Claude Code's words: Low, Medium, High, Extra, Max;
Pi and Codex keep `normalizeEffortLabel`'s xHigh) and `aeEffortSourceTag`;
`aeEffortDefaultSuffix` and "Claude default" are gone. `ChatPage.tsx`: the Effort row reads
"Effort" with the level right-aligned, the submenu checks the resolved level and tags it
"default" or "settings", the chip's effort slot takes the resolved level when nothing is
pinned, and the hover summary's Effort row shows it with its source. `CompactSessionChoices`
drops the Models header and the two-column grid: primary models are rows with the check on
the left and a muted digit on the right, the digit picks the row while the menu is open
(a keydown handler on the list; no row's text starts with a digit, so Radix typeahead never
competes), and Previous models sits under Effort. New `shell/AeClaudeAccountSubmenu.tsx`
replaces the compact `ClaudeAccounts` grid in the menu: one "Account  AE Default ›" row whose
submenu lists the host's logins and the shared ones (Shared tag), selecting through the same
`claude-oauth-select` write; `ClaudeAccounts`' compact branch stays for `NewChatDialog`.
`AeFastMode.tsx`: the "Choose a supported Opus model" sentence becomes the disabled row's
tooltip so the row is one line; pending, failed and unknown states keep their second line.
Out of tree, `scripts/claude-effort-defaults.py` prints the table from the installed Claude
Code binary, so a Claude Code bump is one command and a diff. Review fixes folded in
(2026-10-20 dual review: Codex two, Claude ten, eight applied): the digit handler sits on
the whole menu (`lib/aeModelShortcut.ts`), skips portaled submenus and the row already
checked, and so works from the Account or Effort row too; the Account row says it sets the
login for new chats (tooltip and a first line in its submenu); a host whose read returns no
Claude login reads "Unavailable" with the alert, not "Loading…"; the hover summary words a
pinned effort the same way as the chip; the Fast mode row's reason stays in its
screen-reader text; the row class is shared from `lib/aeMenuRow.ts`; and the built-in
default reuses the settings path's alias resolution. Left as is: the Models header and
separator (the approved desktop-list design), null `env_var` keys (upstream's own keying),
and the `CompactSessionChoices` rewrite staying in `ChatPage.tsx` (it is the layout change).
Tests: `aeEffortDefault.test.ts` (table, resolution order, words, tags), new
`AeClaudeAccountSubmenu.test.tsx`, new cases in `ChatPage.composer.test.tsx` (resolved
level and tag, settings tag, pinned pick winning, digit pick from the Effort row and not
from a submenu or the current row, numbered rows) and `AeFastMode.test.tsx` (tooltip). It
sits on the fork branch `ae/picker-effort` (since deleted from the fork; the commit is on the series branch), after `0132`.

`0135` (2026-10-20) removes a personal Claude login from Settings. Reid could rename his
extra "AE Backup" login but not delete it: upstream had no delete at any layer. A new
credential kind, `claude-oauth-delete`, runs through the same four seams as rename, one
line each: the server's kind allowlist (`routes/hosts.py`), the host's frame handler
(`host/connect.py`), the web's `StoreCredentialInput["kind"]` (`hooks/useHosts.ts`), and a
branch in `_change_account` (`onboarding/claude_accounts.py`) that refuses `""` ("The
default CLI login cannot be removed."; shared ids are already refused by `0117`'s guard),
deletes the token (`secrets.delete_secret`, a no-op when absent), drops the name and its
label, and resets `active` to `""` when the removed login was the one new chats used; the
active-pointer write skips delete as it skips rename. The state file is written to its
temp first and the token deleted after; the record is replaced only once `load_secret`
confirms the token is gone (a locked keyring makes `delete_secret` fall back to the file
and leave it), else the temp goes and the login stays with "Could not remove the token on
this host" (2026-10-20 dual review: Codex one, Claude eight, five applied). The web side is
the new `shell/AeClaudeAccountRemove.tsx` (the Remove button and the one-line confirm, which
names the host, says running chats keep their token until they restart, and, for the
selected login, that new chats use the Default CLI account); `shell/ClaudeAccounts.tsx`
changes by the import, one state and two JSX calls, shows it on every personal login in the
full view (not the default CLI login, not shared rows, not the compact picker), and closes
the confirm when Rename opens. Left as is: the `elif` chain and the repeated message
handlers (upstream's shape). Tests: `tests/onboarding/test_claude_accounts.py` (removes the
name, label and token and keeps the rest; the active login falls back to the default; `""`,
unknown and shared refused; the login stays when the token cannot be removed; the frame
round-trip parametrized over rename and delete), now in `just upstream-smoke`, and new cases
in `ClaudeAccounts.test.tsx` (Remove shown only where it should be, one confirm then the
delete kind, Cancel sends nothing, a refusal keeps the confirm open, Rename closes it and the
selected login's confirm names the fallback). It sits on the fork branch
`ae/account-delete` (since deleted from the fork; the commit is on the series branch), after `0134`.

`0136` (2026-10-20) makes assistant text fill the chat column so replies, user bubbles,
merged PR rows, inline PR cards and the composer share one right edge. `index.css` sets
`--chat-prose-width: 100%` on `.is-assistant` (was `80ch`; the 120ch rule at the 64rem
container tier stays), `AePrCards.tsx` and `AeMergedPrFold.tsx` use `w-full` instead of
`w-xl max-w-full`, and `chatLayout.ts` drops the `min-[1921px]` tier so the column holds
48rem until the 2561px tier. Checked by eye at 2020px and 1440px on a real session. No test
asserted the old values: the composer test builds its classes from `CHAT_COLUMN_WIDTH`.

`0137` (2026-10-20) adds the action dock: one line above the composer's workspace bar that
gathers what waits on Reid in a chat (designs E1 collapsed, D3b opened, D4 deploy tracking,
approved by Reid the same day). Questions come first, then pull requests ready to merge, then
omnigent-ae merges not yet on the box; oldest first within a kind. Collapsed, the most urgent
item has its button ("Jump to it", Merge, or the Admin Center link and a dismiss) and every
other kind gets a tinted badge that opens the list at that kind; on a phone the badges are an
icon and a count. Opened, it is a "N waiting" header and a 30 px line per item, four before it
scrolls; open or closed is kept per session in localStorage. Merge opens the PR card's own
`ConfirmMerge` (method choice, then Confirm) inside the dock, never a one-click merge. An item
hides while its own card is on screen: the inline PR card and the merged row's numbers carry
`data-ae-pr="owner/repo#n"`, the floated question cards `data-ae-question`, and an
IntersectionObserver (re-scanned by a MutationObserver, since the feed is virtualized) reports
which are visible. Nothing waiting draws nothing.

The logic is in new files: `lib/aeActionDock.ts` (the pure model: items, order, badges, deploy
lifecycle and text), `lib/aePrDeploy.ts` (the deploy query both readers share),
`hooks/useAeActionDockItems.ts` (data and the on-screen hook), `components/AeActionDock.tsx`
and `components/AePrDeployStatus.tsx`, plus `lib/aeActionDockIcons.ts` (Tabler paths). Pull
requests come from every finished reply in the transcript (`aePrUrlsIn`, cached per block),
only those the session tracks (unlike the inline cards, an unknown tracked list gives no
items, so a link quoted from another session never offers Merge), one per pull request
however its URL is cased, and read through the cards' own `["ae-pr", repo, n]` query and
fetcher; the dock polls a card only while no feed card
observes it. Pending questions are the ones `Transcript.tsx` floats to the bottom
(`collectPendingElicitations` and the Codex path), published per session by
`useAePublishDockQuestions`. A deploy item needs this page to have seen the pull request
waiting (kept per session in localStorage with the time, dropped after four hours, so a
reload mid-deploy keeps it and an old one is not announced as new); it then shows "live in
ae-vX" for 60 s and clears. The on-screen scan reruns only when a mutation adds or removes a
card, not on every streamed token. Outside a query client (the composer's isolated tests)
the dock renders nothing. Deploy state polls every 60 s only while waiting.
Upstream files change by little: `ChatPage.tsx` the import and the mount, `Transcript.tsx`
the import, the publish call and two data attributes, `AePrCards.tsx` the `ConfirmMerge`
export and the inline card's attribute, and `AeMergedPrFold.tsx` the deploy status before the
repo name ("waiting for deploy" or "live in ae-vX", omnigent-ae only) and the chips'
attribute. The server side is out of tree: `GET /v1/ae/prs/{owner}/{repo}/{n}/deploy`
(`ae_omni_policies/pr_deploy.py`, `github.compare_status`): a compare cache and lock per
(tag, merge commit), the release read skipped for another repo or no token, and `unknown`
for a pull request merged into a branch other than the default (stacked), whose merge commit
never reaches a tag. Review before the first push (2026-10-20, Claude code review, ten
findings, eight applied; left as is: sharing the tracked-list filter with
`AeInlinePrCards.tsx`, since the dock now deliberately differs, and the docs pointer, which
this entry answers). Tests: `aeActionDock.test.ts`,
`AeActionDock.test.tsx` (collapsed and opened rendering, badges, the merge confirm and
Cancel, the deploy line and dismiss, hiding while a card is on screen),
`AePrDeployStatus.test.tsx`, and `tests/test_pr_deploy.py` in the policies package. It sits
on the fork branch `ae/action-dock` (since deleted from the fork; the commit is on the series branch), after `0135`.

`0138` (2026-10-21) shows the action dock's merge confirm whole when it opens from a line in
the opened list. The list keeps four 30 px lines in a 120 px scroll area, and `ConfirmMerge`
opened inside it was clipped: the method choice and the confirm button sat below the fold of
that small area (the screenshots of the built dock, 2026-10-20). In
`components/AeActionDock.tsx` the list now drops `max-h-[120px]` and its inner scroll while a
confirm is open for one of its items, and a layout effect scrolls the confirm into view
(`block: "nearest"`); Cancel or a finished merge restores the cap. The collapsed lead line was
never affected. Test: a new case in `AeActionDock.test.tsx` (cap lifted while the confirm is
open, back after Cancel). It sits on the fork branch
`ae/dock-confirm-clip` (since deleted from the fork; the commit is on the series branch), after `0137`.

`0139` (2026-10-21) shows the session title in the chat header of the iOS and Android
apps. Reid's phone screenshot: the header held only the sidebar button, the slots chip and
the menu. Upstream's `index.css` hid every breadcrumb segment but the parent-session link in
`[data-ios-native]` and `[data-android-native]`, on the view that the native chrome names the
session; it only switches servers. The plain title span in `ConversationBreadcrumb.tsx` and
the click-to-rename button in `HeaderTitle.tsx` (used at md and wider, so iPads) now carry
`breadcrumb-title`, the hide rule skips that class, and the rule that hid the empty nav is
gone. Folder, separators and the sub-agent segment stay hidden; a sub-agent still shows only
its Back link. The `min-w-0` chain from the header row to the span lets a long title
truncate instead of pushing the slots chip and menu off a 390 px screen (checked in review).
Unchecked: whether Android still floats a server pill over the header band (`index.css`
mentions one); look once on an Android phone. Tests: new
`ConversationBreadcrumb.aeNativeTitle.test.tsx`, which loads the native rules from
`index.css` (jsdom applies no app stylesheet) and fails on the old rule.

`0140` (2026-10-21) sizes the session menu and its submenus to their rows and gives New
Chat the same menu. Reid's screenshot: the chat's session menu (fixed `w-[19rem]` from
`0062`'s compact controls) left a gap between each model name and its shortcut digit, the
harness row menu above it kept upstream's fixed `w-[17.5rem]`, and the Account submenu took
its 334 px width from the scope hint. `AE_MENU_WIDTH_CLASS` in `web/src/lib/aeMenuRow.ts`
(`w-max`, a `min-w-40` floor, the viewport cap) now goes on all five; `AE_MENU_NOTE_CLASS`
(`w-0 min-w-full whitespace-normal`) keeps the hint and the error lines out of the
submenu's max-content width so they wrap under the rows. The Previous models chevron takes
`ml-auto!` because upstream's `.composer-agent-menu [role="menuitem"] > svg:last-child`
rule zeroes the margin. Reid then asked for all associated menus to match: New Chat's
Claude Code and Codex picker still drew upstream's sectioned list (account chips, inline
effort, checks on the right). The chat's compact list moves out of `ChatPage.tsx` into
`web/src/components/composer/AeCompactSessionChoices.tsx` (a `testIdPrefix` keeps each
page's test ids), and `NewChatDialog.tsx` renders it with `AeClaudeAccountSubmenu` and the
digit shortcuts for codex-native, and for claude-native when every model row comes from the
subscription; a mixed-source Claude catalog keeps the sectioned list, since the compact list
merges rows of one version and splits Previous models across sources. Pi keeps its model
search, and Devin and sandbox catalogs keep the sectioned list. The Account submenu's scope
line is a prop (New Chat says "For new chats."), digits work from any row of the config
menu, and model status lines wrap like the scope line.
`HarnessPickerEntry` gains a `configClassName` prop so New Chat's config submenu takes the
same width rule. Tests: class assertions in `AeClaudeAccountSubmenu.test.tsx`; the New Chat
suites open the Effort and Previous models submenus before picking. Checked with before and
after screenshots of the real app against the live server. It sits on the fork branch
`ae/picker-menu-width` (since deleted from the fork; the commit is on the series branch), after `0139`.

`0141` (2026-10-21) moves the action dock into the composer's workspace bar, one strip in
place of two. Before it the dock (`0137`) was a row of its own above the bar, 69 px together
with anything waiting; Reid asked for one strip, approved the mockups and said build. The dock
root is now `display: contents` and is mounted inside `ComposerWorkspaceBar`, after the token
defrag control, so each part is one of the bar's flex items: a hairline, the lead item (flex
1, so it takes the free space and truncates last, with its full text as a tooltip), the
badges, then the bar's own right cluster, and the caret (`order-last`) at the end. Opened, the
strip shows "N waiting" and the list is a tray positioned above the bar (`bottom-full`), the
bar squaring its top corners while it is open (`has-[[data-ae-dock-open]]`, top-left and
top-right). Merge pressed in
the strip opens the list with the confirm in that line, since the strip has no room for it,
and while a confirm is open the list may grow to half the screen (`0138` had removed the
cap outright) and scrolls the confirm into view. A live deploy
alone is a green chip with its dismiss and no caret. Badges drop to icon and count before the
lead truncates: `useAeBadgeCompaction` watches the lead with a ResizeObserver, compacts when
the lead's text overflows, and restores the labels once the lead's unused width covers what
they need. The dock root carries `data-ae-dock-items`, which the bar reads with
`group-has`: `COMPOSER_WORKSPACE_COLLAPSED_LABEL_CLASS` (`ChatComposer.tsx`) hides the
directory and branch labels, and `ComposerPrLink.tsx` hides its label and shows the count as
the button's `::after` (`data-ae-count`), so the chip reads "7", never "7 P…" or "#194", and
its text content and accessible name do not change. Upstream files change by one class
string each (`ChatComposer.tsx`, `ComposerControls.tsx`), two classes and an attribute
(`ComposerPrLink.tsx`), and a moved mount line (`ChatPage.tsx`). Tests: `AeActionDock.test.tsx`
now renders the dock inside a real `ComposerWorkspaceBar` with a `ComposerPrLink`, with new
cases for the mount inside the bar, the chip's count, the bar unchanged when nothing waits,
badge compaction (measured widths stubbed), Merge from the strip opening the list, and the
live chip, plus Cancel after a Merge from the strip returning to the strip without saving
the list open. Review before the first push (2026-10-21, Claude code review, ten findings):
applied the open state that a Merge from the strip saved (now a transient open, closed again
when the confirm ends), compaction going stale (it restarts from full labels when the lead or
badge set changes, and re-measures when the lead's text changes), and the dated history in
the file header. Left as is: the tray overlays what sits above the bar (the queued-messages
tray, the newest lines) while open, as a popover would, since an in-flow tray needs a second
mount in `ChatPage.tsx`; the caret's `order-last` puts it after the right cluster visually
but before it in tab order; a single PR reads "1", not "#180", as Reid's brief asked; and a
phone narrower than 390 px can run the strip's fixed items past the bar's edge. The dual
review of the PR (2026-10-21, Reid approved six fixes) added: the dock its own React key
(`ae-dock:<id>`, it had shared the token defrag's), the caret dropping any open confirm and a
Merge on the strip always opening its confirm, a confirm whose item leaves the dock (merged
elsewhere, or its card on screen) closing with the tray opened for it, the bar raised
(`has-[[data-ae-dock-open]]:z-20`) so feed controls cannot paint over the tray, the
half-screen cap above, and the tray starting closed on every load (the saved open state is
gone) and closing on Escape. It sits on
the fork branch `ae/dock-single-strip` (since deleted from the fork; the commit is on the series branch), after `0140`.

`0142` (2026-10-21) adds a usage gate to the action dock (plan "Accounts card and usage
gate", PR 2, decisions by Reid the same day). When the account a chat runs on reaches
`AE_LIMIT_GATE_PERCENT` (90) of its 5-hour or weekly window, the dock shows a `limit` item
ranked after questions and before merges: "AE Default is at 92% of its weekly limit, resets
Thu 9:00 AM" (on a phone "92% weekly", the buttons icon only and the dismiss only in the
opened list), with three buttons and a dismiss. The strip labels them Model, Account and New
chat so the line keeps its room; the opened list and the accessible names say Switch model
and Switch account.
Switch model bumps the composer's picker nonce, the same path as bare `/model` and
Ctrl+Shift+M, so the model menu opens on its config page; it is absent under the hotkey's own
conditions (no model rows, read-only, runner unreachable), where the nonce would do nothing. Switch account opens the fork
dialog as a full clone (history included) for this session, where `0099`'s Claude account
row picks the login; it is hidden on Codex, when the session cannot be forked or carries a
fork restriction (the opener returns early then), and when the
host offers no Claude login other than the session's own (none on provider credentials,
as the fork row decides). New chat is `navigate("/")`. The item never blocks sending.
A dismissal is the account's, not the chat's: one localStorage list for every chat (eight
entries at most), each entry a window (harness, account, window id) and the reset it was
dismissed for. A reading whose reset is within an hour of that one is the same window
(readings differ by seconds; the next window resets at least five hours later), so the item
returns in the next window. Each window keeps its own dismissal, and a dismissed fuller window
never hides the other one past 90%.

The logic is in new files: `lib/aeLimitGate.ts` (pure: the headline windows picked as the
server's `headline_windows` picks them, so a per-model weekly row never gates; the fullest
window not dismissed wins and a tie goes to the later reset; a window whose reset has passed
waits for a new reading; the percent rounded as the popover rounds it; the text and the
dismissals) and `hooks/useAeLimitGate.ts` (the session's
`GET /v1/ae/limits?session_id=` answer through `useAeLimits`, one shared query per session
refetched each minute, read only for a Claude or Codex session; the host's detected logins
and the session snapshot read only while a Claude gate shows). AE files of `0137` change by
little: `lib/aeActionDock.ts` the kind and its badge ("92% weekly"),
`hooks/useAeActionDockItems.ts` the item and its dismiss, `components/AeActionDock.tsx` the
line, the buttons and an `onSwitchModel` prop, and `lib/aeActionDockIcons.ts` four Tabler
icons. The one upstream file, `ChatPage.tsx`, passes `onSwitchModel` to the dock's mount (nine
lines).
Tests: `aeLimitGate.test.ts` (below, at and above 90 for each window, the fullest window,
no windows, Codex windows by length, dismiss until the reset changes, one window's dismissal
never hiding or undoing the other's) and new cases in
`AeActionDock.test.tsx` (the item and its three buttons, nothing below 90, each button's
handler, Switch account hidden with one login, on Codex, without fork access and with a fork
restriction, Switch model absent without a menu to open, a dismissal holding across a remount
until the window resets). Review before the first push (2026-10-21, Codex and a Claude code
review, eleven findings): applied the dismissal fixes (one entry per window, the reset
compared within an hour instead of rounded, the dismissed window skipped before the fullest
is picked, kept per account across chats), Switch account hidden under a fork restriction,
Switch model gated like the hotkey, and the popover's rounding. Left as is: New chat and Switch
model stay on the same account, as Reid's three buttons decided; the minute refetch per open
Claude or Codex chat, which `useAeLimits` already does for the popover; the reset text kept
apart from `formatResetShort` and the 90 apart from `limitTone`, since a lib file cannot
import from a component file and the gate is its own decision. It sits on the fork branch
`ae/limit-gate` (since deleted from the fork; the commit is on the series branch), after `0141`.

`0143` (2026-10-21) infers bracketed paste for a shell prompt on tmux older than 3.7, so
the Run button on a chat code block pastes a multi-line block again. Reid's screenshot: Run
on an eight-line bash block showed "This shell has not turned on bracketed paste ... Nothing
was sent". bash had enabled bracketed paste when it drew its prompt, before the browser
attached, and the attach seed replays that mode from `#{bracket_paste_flag}`, which tmux
only has from 3.7. The box runs tmux 3.6a (Ubuntu 26.04 ships no 3.7), so the flag expanded
empty, the seed never sent `?2004h`, and the Run guard in `web/src/lib/aeTerminalInput.ts`
refused the block. `_capture_pane_metadata` in `omnigent/terminals/control_bridge.py` now
also reads `#{pane_tty}` and `#{pane_current_command}`, and
`omnigent/terminals/_ae_bracket_paste.py` decides: a reported flag wins; an empty one means on
when bash, zsh or fish is the foreground command on the primary screen and the pane's tty is
out of canonical mode, which a line editor at its prompt sets and a script or the `read`
builtin does not (both still report `bash`; Codex reproduced the `read` case in review). The
command name is decoded with replacement so an odd name cannot cost the cursor and
alt-screen seed. On tmux 3.7 the inference goes dormant. Left as is: a shell whose user
turned bracketed paste off still gets it inferred until its next prompt resets the mode.
Tests: `tests/terminals/test_ae_bracket_paste.py` (the decision table and the tty check on a
real pty) and `test_ae_seed_infers_bracketed_paste_at_a_bash_prompt_only` in
`test_control_bridge.py` (a real tmux 3.6 bash pane seeds `?2004h` at its prompt and not
inside `read`); checked against the live bash pane on the box. It sits on the fork branch
`ae/run-bracket-paste` (since deleted from the fork; the commit is on the series branch), after `0142`.

`0144` (2026-10-21) keeps merges, deploys and the usage item in the action dock while their
card is on screen. `0137` hid any item while part of its own card was visible, so a chat with
three pull requests ready showed one at a time and the lead changed as Reid scrolled; he
reads the dock as what is pending now. `aeDockArrange` (`web/src/lib/aeActionDock.ts`) now
drops only questions whose card is on screen (`questionsOnScreen`), since a pending question
card floats just above the dock and would otherwise show twice; Reid picked that from
mockups. The observer hook becomes `useAeQuestionsOnScreen` and watches `[data-ae-question]`
only, and `data-ae-pr` goes from the inline card and the merged row's chips, since nothing
reads it now. A ready pull request whose card is in view shows Merge in both places, so
`ConfirmMerge` (`AePrCards.tsx`) disables Confirm while any merge of that pull request is in
flight (`useIsMutating` on the shared `ae-pr-merge` key). Tests: the arrange suite checks a
visible question hides and a visible pull request does not; the dock suite stubs an
IntersectionObserver that reports the question card visible and expects the merge to lead,
and the confirm-closing case now merges the pull request through its query instead of
scrolling its card into view. Review before the first push (2026-10-21, Codex and Claude
code review): applied the merge guard, a test that fails without the change, the dead
attribute and two comments. It sits on the fork branch
`ae/dock-show-all` (since deleted from the fork; the commit is on the series branch), after `0143`.

`0145` (2026-10-21) previews a pull request when the pointer rests on its number in the
action dock. Reid asked for the chat links' hover preview (`AePrLinkHoverCard`, `0118`) on
the dock's `#n` too, before the click that opens GitHub. `AeActionDock.tsx` wraps the number's
link in `AePrLinkHoverCard`, in the strip and the opened list alike; the preview reads the
`["ae-pr", repo, number]` query the dock already holds, so it opens with no fetch. The link's
`title` becomes `aria-label`, since a native tooltip would show over the preview. Test: the
dock suite focuses the number and expects the preview with the pull request's title (it fails
without the wrap). It sits on the fork branch `ae/dock-pr-hover` (since deleted from the fork; the commit is on the series branch),
after `0144`.

`0146` (2026-10-21) keeps the merged pull request row's numbers on one line on a phone. In
`AeMergedPrFold.tsx` the chip row was `flex-wrap`, so at 390 px three numbers beside "3
merged" and "waiting for deploy" took two lines. The row is now `overflow-x-auto` with the
scrollbar hidden (`[scrollbar-width:none]`), and each chip `shrink-0 whitespace-nowrap`, so
the numbers stay on one line and scroll sideways when they do not fit; the label's count and
the opened fold still list every one. Test: `AeInlinePrCards.test.tsx` asserts the row's and
chips' classes. Checked with a before and after rendering of the row's classes at 390 px. It
sits on the fork branch `analyticendeavors/omnigent@ae/fold-chips-one-line`, after `0145`.

`0147` (2026-10-21) opens the action dock's pull request preview above the bar. With `0145`
it opened below the number, over the composer's text box. `AePrLinkHoverCard` takes an
optional `side` ("top" or "bottom", passed to `HoverCardContent`), and `AeActionDock.tsx`
passes "top", the direction the dock's tray opens; chat links pass nothing and keep Radix's
default. Radix still flips the preview when there is no room above. Test: the dock suite
expects the preview's `data-side="top"` (it fails without the prop). It sits on the fork
branch `analyticendeavors/omnigent@ae/dock-preview-up`, after `0146`.

`0148` (2026-10-21) caches the `gh auth status --json hosts` answer for 60 seconds across
the host's processes. On the box, every read of a session's GitHub resource ran it through
`_list_accounts` (`omnigent/runner/github_resource.py`), in the session's own runner or in
the host service, and the server's merge watcher reads every recent session each 120
seconds: 39 of 135 `gh` processes in ten minutes, four to seven in the same second at each
watcher burst. Runners are one process per session, so a per-process cache would rarely
hit; `omnigent/runner/_ae_gh_auth_cache.py` keeps one small file per user under
`$XDG_CACHE_HOME/omnigent` (default `~/.cache/omnigent`), keyed by the gh config dir, the
size and mtime of its `hosts.yml` (a login, logout or switch misses at once), the sandbox
flag and a hash of the `GH_*` token variables; the config dir comes from gh's own
platform-aware order (`omnigent/git_providers/github.py`). Only an authenticated answer is
cached. A `gh` call on the ambient login that fails with an authentication error marks the
entry invalidated, and a fill that started before the mark does not overwrite it; a call
run with a selected account's token is ignored. Concurrent misses share one `gh` run
through an advisory file lock that a waiter gives up on after 3 seconds or at the title
lookup's deadline, whichever is first, and a filesystem without `flock` runs unlocked at
once. A write removes other keys' entries and locks idle for an hour, since the broker's
`hosts.yml` refresh makes a new key every 30 minutes. The cached accounts carry login,
active, state and host, never a token.
`OMNIGENT_GH_AUTH_CACHE_SECONDS` sets the TTL (`0` turns it off), and an autouse fixture
in upstream's `tests/conftest.py` turns it off so stubbed `gh` answers never outlive a
test. The upstream edit is the import, a one-line `_list_accounts` wrapper and one
`note_gh_result` line in `_gh`. Tests: `tests/runner/test_ae_gh_auth_cache.py` (hit, TTL
expiry, failures never cached, login and token changes miss, auth failure invalidates,
a selected account's failure does not, an invalidation during a fill wins, one `gh` run for
concurrent misses, capped lock wait, pruning), in `just upstream-smoke`. Review before the
first push (2026-10-21, Codex and Claude code review): applied the Windows config dir,
`posix_only` on the lock tests, the deadline, the token guard, the fill race, pruning, the
`flock` error case and a shorter module docstring; left as is: other processes' keys are
not invalidated (a different env is a different identity), and the 3 second wait stays
below the 15 second `gh` timeout so a slow holder costs a waiter at most 3 seconds. It
sits on the fork branch `analyticendeavors/omnigent@ae/gh-auth-cache`, after `0147`.

`0149` (2026-10-21) shows open draft pull requests in the action dock. The dock took only
cards where `aeReadyToMerge` holds, which needs `mergeable.state === "clean"`; a draft's
state is `"draft"`, so every draft was dropped. `lib/aeActionDock.ts` adds the `draft`
kind (`aeDockDrafts`, ranked after `merge` and before `deploy`, badge "#n draft" or
"n drafts", line "draft · x/y checks"), and `aeDockMerges` now skips drafts so one pull
request never yields both lines. The line's Mark ready button runs the card's own mutation,
moved to `hooks/useAeMarkReady.ts` with a `mutationKey`, so the card, the strip and the
tray share one in-flight state and none sends `/ready` twice; a failure turns the label to
"Failed, retry" and puts the error in the title, since a phone shows no tooltip. Open
pull requests that are not drafts and not ready (checks pending or failing, conflicts) stay
out of the dock, as before. Tests: `lib/aeActionDock.test.ts` (drafts kept whatever their
checks, ordering, badges, no merge line for a draft) and `components/AeActionDock.test.tsx`
(Mark ready posts `/ready` and the line becomes Merge; a refused call shows on the button).
Review before the first push (2026-10-21, Codex and Claude code review): applied the
mutation key, the visible failure, "draft" in the tray line and the draft guard on merges;
left as is: a draft outranks a held deploy (a draft waits on a click, a deploy on time), a
line marked ready can vanish until GitHub reports it clean on the next poll, and drafts
count as waiting (Reid chose the Mark ready line). It sits on the fork branch
`analyticendeavors/omnigent@ae/dock-drafts`, after `0148`.

`0150` (2026-10-21) turns the PR card under a chat message into a one-line receipt. The
thread's card carried its own Merge while the action dock showed the same pull request's
Merge, so two Merge buttons sat on one screen. The `inline` variant of `AePrCardView` is now
one row, a button with `aria-expanded` (`data-testid="ae-pr-receipt"`): a state icon, `#n`,
the title truncated, a status word and a chevron. Clicking it opens the old card's detail in
place, minus Merge and the confirm step: the Ready line or chips, Update branch, Review
details, AE compliance review, the merged note, and a muted line saying where to act ("Merge
from the action bar", "Mark ready from the action bar" for a draft, "Merge from the GitHub
panel" for one GitHub allows but does not call clean, which the dock does not list) beside
the `repo #n` link. The word, its tone and the icon come from one pure function,
`lib/aePrReceipt.ts`, so the color and the word cannot disagree. Precedence, first match
wins: merged, closed, then draft, conflicts, failed checks, changes requested, checks
running, behind the base with Update branch live, ready, and a waiting word. Colors: gray for
draft (dashed ring) and closed (title dimmed), amber while checks run or a review asks for
changes, red for conflicts or failed checks, blue when behind the base, green when ready,
a purple ring once merged with the merge time, a solid purple check with a quiet "live" once
the release runs it (the deploy query the dock already reads). Two decisions: "live" names
no release, since the server cannot tell which one first shipped the merge; outside the
release repo there is no deploy state, so the receipt ends at a solid "merged HH:MM". A merge
made from the dock on this page shows in the receipt with its note and "Mark session done"
offer, and the receipt opens on its own when it lands; a merge another session made of the
same pull request is ignored. The merged fold's opened line uses the new `fold` variant (the
detail only, no second row or link). The GitHub panel's card is unchanged. `AePrCard` gains
the `merged_at` the server already sent. Tests: `lib/aePrReceipt.test.ts` (every word and
tone, precedence, clock, hints), `components/AePrCards.test.tsx` (merged, live, non-release
repo, colors, draft) and `components/AeInlinePrCards.test.tsx` (collapsed by default, opens
in place with no Merge, a dock merge with the offer, another session's merge ignored).
Review before the first push (2026-10-21, Codex and Claude code review): Codex found
nothing; applied from the Claude leg: the hint names only a control that exists, blue only
when Update branch is live, a failed draft says so, another session's merge is ignored, the
receipt opens when a merge lands, and the fold shows no second link; left as is: the 24-hour
"HH:MM" clock (the approved spec; the dock's deploy line uses the locale's clock), the
collapsed row has no GitHub link (the spec puts it in the opened receipt), and the dated
header comments (this repo's docs carry the why with dates). It sits on the fork branch
`ae/pr-receipt` (since deleted from the fork; the commit is on the series branch), after `0149`.

`0151` (2026-10-22) lets an extension open the Azure cost analysis page through
`navigation.openExternal`. The Admin Center's Azure spend card (PR
https://github.com/analyticendeavors/omnigent-ae/pull/223) offers "Open Cost Management",
which the allowlist refused, so the card would only have shown the URL to copy.
`isAeAzureCostLinkUrl` in `lib/aeExternalUrls.ts` admits exactly one URL, compared as a
whole string: `https://portal.azure.com/#view/Microsoft_Azure_CostManagement/Menu/~/costanalysis`.
It names no subscription, so the link reveals nothing and the portal asks the signed-in
user which scope to show. Any other portal page, host, port, query or trailing character
stays refused. Upstream hunk: the allowlist test in `navigation.openExternal`
(`extensions/services/useExtensionHostServices.ts`, one more `&&` line). Tests:
`aeExternalUrls.test.ts` and `useExtensionHostServices.aeGithub.test.tsx`, run by
`just web-check`. It sits on the fork branch `analyticendeavors/omnigent@ae/azure-cost-link`,
after `0150`.

`0152` (2026-10-22) shows every open pull request of the session in the action dock. Until
then the dock listed only drafts (`0149`) and pull requests ready to merge, so one still
running checks, with conflicts or failed checks, waiting on a review, or behind its base
had no line, and "merge when ready" left nothing to watch (Reid's report on
https://github.com/analyticendeavors/omnigent-ae/pull/228, 2026-10-21, at "checks 11/12").
A new dock kind, `waiting`, ranks after drafts and before deploys: `aeDockWaiting` in
`lib/aeActionDock.ts` takes each open, non-draft pull request that `aeReadyToMerge` rejects
and carries `aePrReceipt`'s word and tone, so the dock and the thread receipt always agree;
the line's icon takes that tone and its badge reads "#228 checks 11/12" or "n not ready".
The only button is Update branch, when `update_branch.allowed`: `hooks/useAeUpdateBranch.ts`
uses the card's mutation key and `["ae-pr-branch-update", repo, number]` entry, so either
button shows "Updating" in both. With no card mounted to clear that entry, it could outlive
the update, so `aeBranchUpdatePending` counts it only while the head is unmoved and inside
60 seconds; the dock's own card query fetches fresh and polls every 2 seconds in that
window, and the dock's Confirm ignores a stale entry. Clicking the line does not open the
GitHub panel (the panel's tab is AppShell state with no outside opener; the `#n` link keeps
its hover preview and GitHub link). Tests: `lib/aeActionDock.test.ts` (every state, no
overlap with merges or drafts, order, badges, the pending window) and
`components/AeActionDock.test.tsx` (checks running turns into Merge, Update branch posts
the head it saw, a stale entry leaves Confirm enabled, a closed pull request draws nothing).
Review before the first push (2026-10-22, Codex and Claude code review): Codex found
nothing; applied from the Claude leg: the stale entry no longer blocks Confirm, the fresh
fetch and 2-second poll without a card, a timer frees the button when the window lapses,
and the line's word is built from the card rather than cut from the receipt's text; left as
is: no dismiss on a waiting line (every open pull request shows by request), the card keeps
its own copy of the update mutation (moving it onto the hook is a separate refactor), Update
branch shows beside a failure word, the badge stays amber for the group, and a refused
update replaces the button with the card's new state. It sits on the fork branch
`analyticendeavors/omnigent@ae/dock-waiting-prs`, after `0151`.

`0153` (2026-10-22) blurs what is behind the slash command menu and the `@` file mention menu.
Reid reported the Skills list hard to read: the dark theme's `--popover` is `#1a2129cc` (80%
opaque) and the menu in `components/SlashCommandMenu.tsx` had no backdrop blur, so the chat text
behind it showed through the rows (measured on the live page: background `rgba(26, 33, 41, 0.8)`,
`backdrop-filter: none`; light themes are solid). The menu now carries `backdrop-blur-xl
backdrop-saturate-150`, the frosted surface `shell/CodeViewer.tsx` and
`shell/useMonacoCommentLayer.tsx` already give their popovers; injecting the same classes into
the live menu left the text behind it unreadable and the rows clean. Reid asked for the `@` menu
the same day, and `components/FileMentionMenu.tsx` has the same single `bg-popover` surface, so
it gets the same classes. One class string each, no new token. The other 35 `bg-popover`
surfaces have the same translucency and are left as they are. Tests:
`components/SlashCommandMenu.test.tsx` and the new `components/FileMentionMenu.test.tsx` (each
surface keeps the classes), run by `just web-check`. It sits on the fork branch
`analyticendeavors/omnigent@ae/skills-menu-blur`, after `0152`.

`0154` (2026-10-22) keeps a waiting line's state word on a phone. The live check of `0152`
(https://github.com/analyticendeavors/omnigent-ae/pull/240, in ae-v0.18.0.67) found that at
390 px the line showed only "#240" and its amber icon: `ItemBody` in
`components/AeActionDock.tsx` hides the detail below `md` for every pull request line,
which suits merge and draft lines (their Merge and Mark ready buttons say the state) but
leaves a waiting line, which mostly has no button, with nothing. The class now skips the
`waiting` kind. Test: `components/AeActionDock.test.tsx` (the checks-running line's word is
not hidden), run by `just web-check`. No review run (a one-condition change). It sits on
the fork branch `analyticendeavors/omnigent@ae/dock-waiting-phone-word`, after `0153`.

`0155` (2026-10-22) lets Settings > Chat choose what a session shows when it opens, with
the session rail as the default. Reid wanted the rail, not the files panel, when a session
opens: with "Open the session rail in every session" on, `aeRailRestoredPanelOpen` closed a
restored workspace panel only when it and the rail would not fit, so on a wide window, or
at the first restore (which passes no panel width and measures the 240 px minimum), the
panel came back and the rail made way for it. The rail store's `openInEverySession` boolean
becomes `sessionOpenView` in `lib/aeSessionRail.ts`: `rail` (Session rail, the new default)
starts a restored panel closed on a desktop whether or not the two fit, `both` (Both when
they fit) is the old switch on, `panel` (Workspace panel) is the old switch off. A file,
agents or comment link still opens the panel under all three (the shell's existing URL
signal), a new chat's `temp:` id (which draws no rail) keeps the `both` rule, and phones
are unchanged. `readPersisted` reads a saved `openInEverySession:
false` as `panel` and anything else without a saved choice as `rail`, and writes only the
new field. Settings > Chat draws the choice as three cards with upstream's
`CardRadioGroup`, the control Appearance uses for its Workspace panel default
(`pages/settings/AeChatSettingsSection.tsx`). No upstream file changes but
`test-setup.ts`, which seeds `panel` so upstream suites keep upstream's behavior. Tests:
`lib/aeSessionRail.test.ts` (the three choices, the migration, the URL signal under
`rail`), `shell/AeSessionRail.test.tsx`, `shell/AppShell.aeSessionRail.test.tsx` (a wide
window under each choice, and a `?file=` link under `rail`) and
`pages/settings/AeChatSettingsSection.test.tsx` (each card writes the store and storage),
run by `just web-check`. It sits on the fork branch
`analyticendeavors/omnigent@ae/rail-default-choice`, after `0154`.

`0156` (2026-10-22) folds a request-phase approval card's code under Show details. Reid,
on cards such as the rabbit-hole check: he reads the friendly sentence at the top, and the
JSON under it is noise most of the time; he asked for it folded by default and opened only
when needed. A request-phase ask (the rabbit-hole check, the slot cap) gates the message
the person just sent, so its preview repeats that message:
`components/blocks/AeApprovalPreview.tsx` puts it behind a Show details toggle, closed by
default, linked by `aria-controls` (`aeFoldsApprovalPreview`: `phase === "request"`).
Every other phase shows what the agent is about to do (a tool call's command, a
response), so its preview stays in view whoever wrote the policy; the first version
folded any written policy's code, and the review caught that a "confirm before git push"
policy would then hide the command it asks about. `components/blocks/ApprovalCard.tsx`
changes in the one place the pending card drew the preview. Tests:
`components/blocks/AeApprovalPreview.test.tsx` (the toggle, the phase rule, a rabbit-hole
card folded, a written tool-call policy and a Bash prompt left open), run by
`just web-check` with the card's own suite. It sits on the fork branch
`analyticendeavors/omnigent@ae/approval-preview-fold`, after `0155`.

`0157` (2026-10-22) shows the insertion line when a sidebar row moves to another list.
Reid, dragging a session out of a project folder into Sessions: the blue line that shows
where a row lands within its own list was missing between lists, and he wanted it there
for projects and for Triage groups. A row of another list is now a drop target when the
drop means something (`shell/aeSidebarStore.ts`, `aeCrossMove`): another project folder,
or Sessions to unfile it, in the default view; another Triage group under Triage, which
sets that group's status (No status clears it). Shared rows and the other groupings (by
status activity, by date) keep upstream's drops, since nothing a drop can write moves a
row between those groups. The line follows the pointer's half of the row under it
(`aeTrackDragMove`, wired to `onDragMove` and `onDragOver`), and the drop lands on that
side: the row is filed (upstream's `useMoveToProject`) or its status written
(`applyAeStatus`, which now takes `null`), then placed in the manual order as a
same-list drag is, switching the device to Manual outside it. A row landing in another
list is always ranked (`keep` on `aeMoveInOrder`), even where the order before the move
already puts it at the line; without that, the review found, nothing saved and the filed
row showed by recency. A status drop chains behind any move still waiting and holds the
new group under the pointer from the start. A refused status (Working at the slot limit,
a failed write) leaves the row where it was with the usual toast; a row Blocked by an
open question that drops on Working changes nothing. No status sends an empty
`ae.status`, and the server's PATCH (`server/routes/sessions/routes_core.py`) now
deletes an empty `ae.status` the way it deletes an empty project or pin, instead of
storing it. A drop on a folder
header or the empty part of a list works as before, with no line. Row targets now
outrank the folder or Sessions target beneath them, so the drop goes where the line
shows. `shell/Sidebar.tsx` changes in a few lines. Tests: `shell/aeSidebarStore.test.ts`
(which lists a row can move between, the filing and the placement, the status write and
its refusal, the tracked side, a cross-list drop that looks unchanged),
`lib/aeSessionOrder.test.ts` (`keep`), `shell/Sidebar.aeSortModes.test.tsx` (a folder
row dropped on a Sessions row, a row moved across Triage groups, a failed status write),
run by `just web-check`, and `tests/server/routes/test_sessions_crud.py` (an empty
`ae.status` deletes the label). It sits on the fork branch
`analyticendeavors/omnigent@ae/sidebar-cross-list-drop`, after `0156`.

`0158` (2026-10-22) fixes three findings from the public-release audit of that day.
The session-open choice on Settings > Chat (`0155`) read a layout saved under the old
"Open the session rail in every session" switch, on or never set, as `rail`; that switch
had closed a restored workspace panel only when the two did not fit, which is `both`, so
upgraded devices lost their open panels. `readSessionOpenView` in `lib/aeSessionRail.ts`
now reads it as `both`. Devices that already ran `0155` had saved that misreading as an
explicit `rail`, so every write now adds `openViewSettled: true`, and a `rail` saved without
it loads as `both` (a `rail` someone picked on Settings under `0155` moves to `both` once;
picking it again sticks). A device with nothing saved still starts on `rail`, as `0155`
chose. A global policy save (add, edit, delete in `hooks/useDefaultPolicies.ts`) now calls
`refreshAeSlotLimit` (`lib/aeSlotLimit.ts`), so a new slot cap `limit` reaches this tab at
once, and the query's stale time drops from five minutes to one for other tabs and devices.
And the PR card's Update branch mutation was a second copy of the action dock's
(`hooks/useAeUpdateBranch.ts`); both now use `useAeUpdateBranchMutation(repo, number)`, which
takes the card at `mutate` so the card can hold it before its own query answers; the dock's
`useAeUpdateBranch` returns only what it reads, with `mutate` bound to its card. Tests:
`lib/aeSessionRail.test.ts` (the old switch on and unset, a `0155` rail repaired, a settled
rail kept, a fresh device across a save), `hooks/useDefaultPolicies.test.ts` (each save
refreshes the slot limit),
with `components/AePrCards*.test.tsx` and `components/AeActionDock.test.tsx` unchanged and
passing, run by `just web-check`. It sits on the fork branch
`analyticendeavors/omnigent@ae/web-audit-findings`, after `0157`.

`0159` (2026-10-22) keeps the last chat lines visible above the open action dock tray. The
tray floats over the transcript (`absolute bottom-full`), so opening it covered the bottom
lines. `hooks/useAeDockLift.ts` takes the tray element (a callback ref, so a tray that
unmounts and returns is watched again) and, while the transcript scroller
(`[data-virtualized-transcript]`) is pinned to the bottom, within 8 px, adds the tray's
height as bottom padding and scrolls to the new end. It re-checks on a tray resize (a merge
confirm) and on scroll, so a reader scrolled up is left alone and reaching the bottom again
lifts. Removing the tray restores the padding. `lib/aeDockLift.ts` holds the pinned check and
the scroller lookup; `components/AeActionDock.tsx` changes in four lines. Tests:
`hooks/useAeDockLift.test.tsx` (pinned open and restore, scrolled up through a resize, scroll
to the bottom, remount), with `components/AeActionDock.test.tsx` unchanged and passing, run
by `just web-check`. It sits on the fork branch `analyticendeavors/omnigent@ae/dock-lift`,
after `0158`.

`0160` (2026-10-23) makes an image, video or PDF read answer again. Starlette 1.9 decides at the start
message whether to compress, so `skip_gzip`'s opt-out left the buffered start unsent and the body
reached the client first: the metrics middleware asserted and every binary file read in the web UI
returned 500 while text files loaded. `_StateAwareGZipResponder` in `routes/_gzip_route.py` now sends
the start itself, unless Starlette already passes the response through (then it would repeat the start), which Starlette 1.3 and 1.9 both accept. Test:
`test_skip_gzip_sends_the_response_start_before_the_body` in `tests/server/routes/test_session_resources.py`,
which drive the responder and check the message order (a second test covers an already excluded content type). It sits on the fork branch
`analyticendeavors/omnigent@ae/gzip-binary-start-first`, after `0159`.

`0161` (2026-10-23) marks session families in the sidebar and counts each family as one
slot. A family is a session plus the sessions it started through the orchestrator's
`create_session`, which records the starting session's id as `ae.orch` (`1` names none); in
the sidebar a fork (`omnigent.fork.source_id`) joins its source's family too. Reid asked for a
way to see which sessions belong together, in any order, and decided a family holds one slot,
since the slot limit counts pieces of work and a family reports through its lead.
`lib/aeFamily.ts` finds the families among the loaded rows (`aeFamilies`, two members at
least), follows the `ae.orch` chain for a row's slot (`familySlotKey`, mirroring
`ae_omni_policies.sessions.family_key`, forks left out because a fork is often new work) and
gives each family a color from eight that it keeps across list updates (`assignFamilyColors`,
stored per device). `lib/aeFamilyView.ts` holds the context the rows read, `useAeFamilies`
(families only while something shows them, and the same object until a family, member,
color or title changes, so a list update that only bumps a time re-renders no dot) and
`aeFamilyGroups`. `shell/AeFamilyDot.tsx` holds the row's dot (after the status icon; a
click narrows the list to its family and a second click widens it, without opening the
session, and a double-click never reaches the row's rename), the bar shown while narrowed,
and the group header. The narrowing ends when its family leaves the list or the display
changes. `lib/sidebarViewPreferences.ts`
adds the `family` grouping and a `familyDots` switch, on unless turned off, under Show.
`shell/Sidebar.tsx` carries the families to every row through `SidebarRowDataProvider`,
filters the list while narrowed (folders give way then, so the family's filed sessions list
with the rest and the filter menu moves to the Sessions header), and splits the Family grouping
with `aeFamilyGroups` (one group per family named after its lead, lead first, then Sessions); `shell/aeSidebarStore.ts`
loads every page for it. `lib/aeLabels.ts` `countAeSlots` and `shell/AeStatusMenu.tsx`
`checkAeSlotRoom` count one slot per family, the latter from the `family` key
`/v1/ae/capacity` now puts on each working row, matched against every session above the row
on its `ae.orch` chain (`familySlotChain`), since the server may key a family by a top the
cache has not loaded. A fork reads "Forked from" even though it copies its source's
`ae.orch`. Tests: `lib/aeFamily.test.ts`, `shell/Sidebar.aeFamilies.test.tsx` (dots, the
narrowing and its clear, a double-click, a family leaving the list, the switch, the
grouping), `lib/aeLabels.test.ts` (one slot per family, forks apart),
`shell/AeStatusMenu.test.tsx` (a family member with its top unloaded), with the rest of
`shell/Sidebar*.test.tsx` unchanged and passing, run by
`just web-check`. It sits on the fork branch `analyticendeavors/omnigent@ae/session-families`,
after `0160`.

`0162` (2026-10-23) tells the lead, every turn and in every collaboration mode (Auto, Solo,
Team), which model and effort each role gets: lead, planner, reviewer, builder and helper.
Reid asked for token-aware routing: the lead runs on one model and starts helpers on cheaper
ones by the job, instead of every helper inheriting the lead's model (a 51-hour build had
run all 277 of its subagents on Opus). The block names tier aliases for Claude's `Agent` tool
and catalog ids for sessions, plus the preset's model change rules, in under 12 lines. The
preset is the one the session's `ae.team` label names in its `roles` field (`{"preset": id}`,
optionally with a `custom` table checked by `role_prefs.validate_custom`; `lead-picks` lists
up to 8 presets with their "when to use" notes and model change rules, and has the lead pick
one), else the session
owner's default from `ae_omni_policies.role_prefs` (`/v1/ae/roles`). The owner comes from
`get_session_owner(..., owner_only=True)` on the session, then its root, then `local`, so a
user the session is shared with never decides it. All of it lives in the new
`omnigent/inner/ae_roles.py`; `ae_team.py` only wraps `team_notice` (adds `ae_roles` to the
metadata) and `render_team_notice` (appends the block). Upstream never hard-depends on the AE
package: the import is guarded and falls back to the Balanced starter written with tier
aliases (upstream's no-hardcoded-models lint). A malformed `ae.team` label now yields the
roles block alone instead of no notice. A child session (a `parent_conversation_id`, or an `ae.orch`
holding a session id) gets no block: it is a helper, and telling it "Lead: you" would let it
start helpers of its own. Tested by `tests/inner/test_ae_roles.py` and the
updated `tests/inner/test_ae_team.py`. It sits on the fork branch
`analyticendeavors/omnigent@ae/role-presets`, after `0161`.

`0163` (2026-10-23) adds Settings > Roles, where presets set each role's model and effort
and the model change rules (raise a stuck child or lower the lead: Off, Tell me after, Ask
first; lead steps down for mechanical work; automatic raises per child, 0 to 3). It follows
the mockups Reid approved on 2026-10-23. Presets sit collapsed in one row (the open one by
name, the default with a teal dot, pinned ones as icons, then `+N`); "All presets" opens the
list grouped Pinned and Others, with drag or arrow-key order and a search past 8. Each preset
has a title, a Tabler icon (`AeTablerIconPicker`) and one of eight colors, a card description
and a "when to use" note the lead reads under "Lead picks"; list order is the Alt 1 to 9 order
the composer will use. Starters are ordinary presets (edit, duplicate, delete, "Restore
starters"). A preset with the top model at max on every role shows a cost warning; the host
catalog has no cost tier, so the top model is judged by family and then version. Logic lives
in new files: `lib/aeRoles.ts` (types, parser, list edits), `hooks/useAeRoles.ts` (`GET` and
`PUT /v1/ae/roles`, written like `useAeSidebarOrder`: a 409 loads the server's state and keeps
the edits, a 422 shows the first message) and `pages/settings/AeRoles*.tsx`; `settingsNav.tsx`
and `SettingsPage.tsx` gain the section in a few lines. The session picker and composer pill
come with the next PR. Tested by `lib/aeRoles.test.ts` and
`pages/settings/AeRolesSettingsSection.test.tsx`, run by `just web-check`. It sits on the fork
branch `analyticendeavors/omnigent@ae/role-presets`, after `0162`.

`0164` (2026-10-23) lets each session pick its own roles preset. Settings > Roles keeps the
defaults (patches 0162 and 0163); Reid asked that a running or new session can switch without
changing them. The choice is the `roles` field of the session's `ae.team` label, which the
lead's notice already reads; choosing the default writes no field, so a later change of
default still applies. Four ways in: a "Roles preset" row under the lead in "Who works on
this?" (chips, "Lead picks", Customize for this session's role table, "Save as preset"); a
pill after the team button in the composer (search, recent per device, "Lead picks", every
preset with its digit); Alt+1 to 9 in that composer, in list order, skipped when it equals the
user's suggestion chord; and a `START ON:` line in a session's first message, which sets the
preset, or the model and effort through `PATCH /v1/sessions/{id}`, before the message is sent
and shows "Started on X" with Undo. Settings > Roles gains the "Apply START ON lines" switch
(the store's `apply_start_on`, on by default) and a preset row that shows every preset that
fits, with "+N" only for the rest (Reid, 2026-10-23: "+1" showed with the bar mostly empty).
`aeTeam.ts`'s writers now keep `roles` when the mode changes. Logic lives in new files:
`lib/aeSessionRoles.ts` (label read and write, recent, digit match), `lib/aeStartOn.ts` (the
parser), `lib/aeStartOnApply.ts` (queue, apply, Undo), `hooks/useAeSessionPreset.ts`,
`hooks/useAeRoleModels.ts`, `components/AeSessionPresetRow.tsx` and
`components/composer/AeSessionPresetPill.tsx`. `ChatPage.tsx` gains one call that queues a
first message's line, `NewChatDialog.tsx` does the same for the first prompt of a new session
(under the real session id), `chatStore.ts` applies it once the session exists and drops it if
the send ends first, and `KeyboardShortcutsDialog.tsx` lists the shortcut. Tested by
`lib/aeSessionRoles.test.ts`, `lib/aeStartOn.test.ts`, `lib/aeStartOnApply.test.ts` and the
updated `AeTeamControl`, `aeTeam` and `AeRolesSettingsSection` suites, run by `just web-check`.
It sits on the fork branch `analyticendeavors/omnigent@ae/role-presets-session`, after `0163`.

`0165` (2026-10-23) folds the composer's Auto / Solo / Team button into the roles preset pill,
so the composer has one "who works on this" control (Reid picked concept A of the team-merge
mockup on 2026-10-23). Auto went away because a preset already lets the lead decide; Solo
became a Helpers rule on every preset (`rules.helpers`, "Any agent or session" or "Own
subagents only", absent read as any), set in Settings > Roles under "Model changes in this
preset" and per session beside Customize; Team became the chat's list of added sessions. The
pill's menu gains "Sessions for this chat" (up to 6, one per agent, each tick saving at once
and creating an idle child for a new agent, as the dialog does), "New session from an
agent..." and a "Who works on this?" row that opens the dialog; the pill shows a count when
sessions are added, and on a phone the menu is a bottom sheet. The dialog drops the mode
tiles and keeps the lead, the preset row with a Helpers line, and the sessions list, which
greys out with a hint on a preset whose Helpers rule is "Own subagents only" (presets with
that rule carry an "In house" tag). The label writers derive the mode: "team" while the
label lists sessions, else "auto", keeping every other field and the raw roles. A chat saved
as Solo reads as the Solo starter (or the default customized to own subagents when the user
has none, shown greyed whatever its roles say) and is written in the new shape only when the
user changes the roles row, never as a frozen copy just for opening the dialog; nothing is
rewritten in bulk. When presets cannot load, the pill becomes a "Roles" or "Retry" button
that still opens the dialog.
The lead notice's mode follows from the preset and label in `omnigent/inner/ae_roles.py`:
Solo when the Helpers rule is own (added sessions wait unused, matching the greyed list),
else Team when the label's sessions still resolve, else Solo for a label still saved as
Solo, else Auto; the Solo and Team openings now name the preset or the added sessions, and
"Lead picks" lines show each preset's Helpers rule. Logic lives in the new
`lib/aeTeamPresets.ts` and `components/composer/AePresetSessionsSection.tsx`. Tested by
`tests/inner/test_ae_roles.py`, `tests/inner/test_ae_team.py`, `lib/aeTeamPresets.test.ts`
and the updated `AeTeamControl`, `aeTeam`, `aeSessionRoles`, `aeStartOnApply` and
`AeRolesSettingsSection` suites. It sits on the fork branch
`analyticendeavors/omnigent@ae/team-into-presets`, after `0164`.

`0166` (2026-10-24) fixes what the role routing review of 2026-10-23 found wrong in the
lead notice, and the runner bug that kept the notice from most turns. The executor adapter's
`_normalize_message_content` flattened every text-only message to a string and dropped every
non-text block, including the `_omnigent_framework_notice` block the server attaches to
every user message; a notice survived only when the message also carried an image,
file or audio block. So plain-text native turns have never received the team or roles text
since the composer-teams patch (`0030`, 2026-10-13). Text-only content that carries a
notice now normalizes to one `input_text` block plus the notice blocks (new
`omnigent/inner/ae_notice_content.py`), and `scope_framework_notices` keeps that only for
the current user turn and only for the Claude and Codex native executors, which read visible
text from text blocks and the notice through `framework_notices` (Claude native writes it
to the UserPromptSubmit context file, Codex native sends it as `omnigent.team` context).
Every other executor (Claude SDK, Codex app-server, Databricks, openai-agents, Pi and the
rest) gets the plain string it always did, since several stringify a list into the visible
prompt; replayed prior turns lose their notice blocks, so a notice never repeats or carries
an old preset forward; mid-turn steering, which reaches non-native executors only, still
sends plain text. A child session (a parent, or an `ae.orch` label holding a session id)
now gets one helper line instead of the lead's Auto or Team text; a fork
(`omnigent.fork.source_id`, no parent) copies `ae.orch` but stays a lead. The lead line
names the session's own model and effort, and the preset's model when it differs ("you, on
opus, high (the preset asks for fable, max)"). Only a Claude lead hears about Claude's
Agent tool and tier aliases; a Codex or other lead gets the roles by model and effort. A
role fixed to an older model version keeps its full id, since a bare alias resolves to the
newest (the current id per tier comes from `ae_omni_policies.role_prefs`). The roles block
names tier aliases and effort for native subagents only ("opus, high"), says a separate
session gets its role in the brief (`create_session` has no model field yet), and drops
"past that, ask first" when model changes are off. Picking a preset whose lead role is
fixed (pill, Alt digit, a different preset in the dialog, START ON) now also sets the
session's model and effort, resolved against the session's own catalog or the host's cached
options for the session's harness only, with a "Lead switched to X" toast and an Undo that
restores only what is still as the switch left it. The same model in its 1M variant stays,
with only the effort changed; the result is read from the switched session's own row (the
user may have moved to another chat), and a switch that did not take says so. When the host
does not offer the model, only the label changes and the toast says so (new
`lib/aeLeadModel.ts` and `lib/aeLeadModelChat.ts`; START ON folds it into its own toast and
Undo). Settings names the Helpers rule "Own subagents only" or "Any agent or session"
everywhere (the "In house" tag and the "keeps work in this chat" hint are gone) and tags the
three model change rules "Coming later", since nothing acts on them until the lead gets a
tool to change models. The YOLO starter's description now matches its rules (in
`ae_omni_policies.role_prefs`). Tested by `tests/runtime/harnesses/test_executor_adapter.py`,
`tests/inner/test_ae_roles.py`, `tests/inner/test_ae_team.py`,
`tests/server/integration/test_ae_team.py`, `lib/aeLeadModel.test.ts`,
`lib/aeLeadModelChat.test.ts` and the updated `aeStartOnApply`, `aeTeamPresets`,
`AeTeamControl` and `AeRolesSettingsSection` suites. It sits on the fork branch
`analyticendeavors/omnigent@ae/role-notice-delivery`, after `0165`.

`0167` (2026-10-23) opens the roles preset picker on a phone showing its list, not its
search box. The phone picker is a bottom sheet (a Radix `Dialog`), and Radix moves focus
to the first field when it opens, which was "Search presets"; the keyboard then covered
the list. The sheet now cancels that open focus and focuses itself instead (so the focus
trap and screen readers still work), and the keyboard appears only when the search box is
tapped. The desktop popover is unchanged. In
`components/composer/AeSessionPresetPill.tsx` only; the "Who works on this?" dialog opens
on a button, not a text field, so it needed no change. Tested by two new cases in the
`AeTeamControl` suite (phone: the search box is not the active element; desktop: it still
is). It sits on the fork branch `analyticendeavors/omnigent@ae/phone-preset-focus`, after
`0166`.

`0168` (2026-10-24) shows Grouping > Family as tree rows. Reid asked that families come first
as parent and child hierarchies and that sessions in no family sit apart, and picked concept B
from the mockups. The Families section lists each family under its lead, which is the parent
row; its sessions (and theirs) hang under it on a thin line in the family's color, which
replaces the dot on child rows. A count pill on the lead folds the family, remembered per
device, and still shows a folded child that needs a response or is running; the family of the
open session unfolds for that visit. "Not in a family" follows, with a count, in the current
sort. A lead that is pinned or filtered out shows as its real row; an archived or unloaded lead
gets a stand-in row (clickable dot, opens the lead, closes the phone drawer), and only
`ae.orch` links make such a family, so a fork of an unloaded source stays in the rest. Members
of an `ae.orch` cycle resolve to the lowest id in the cycle, so each session shows once. Each
family is its own drop list (`family:<root>`), so Manual drag and Move up or down stay inside
the family. The tree keeps one object until its shape, folds or pills change, so a timestamp
update re-renders no row. Triage, Status and the other groupings are unchanged. Logic lives in
new `lib/aeFamilyTree.ts` and `shell/AeFamilyTree.tsx`; `lib/aeFamily.ts`,
`lib/aeFamilyView.ts`, `shell/AeFamilyDot.tsx`, `shell/aeSidebarStore.ts` and `Sidebar.tsx`
change in a few lines. Tested by `lib/aeFamilyTree.test.ts`, `lib/aeFamily.test.ts`,
`shell/aeSidebarStore.test.ts` and `shell/Sidebar.aeFamilies.test.tsx`, run by
`just web-check`. It sits on the fork branch `analyticendeavors/omnigent@ae/family-tree-view`,
after `0167`.

`0169` (2026-10-24) lets a roles preset name up to three reviewers. Reid uses Codex as a second
reviewer on every build and asked that a preset run both reviews on its own, picking concept A
from the mockups. A preset's Reviewer role is still one setting, or now a stack of one to three
slots (`{"mode": "multi", "reviewers": [...]}`): a Claude model and effort run as a native
subagent, `auto` (slot 1 only), or another agent such as Codex, run as a fresh child session
each review so it carries nothing from the last round. With two or more reviewers the lead
notice tells the lead to run them all at the final review without asking, on the same diff,
without showing one reviewer's findings to another, and to merge them into one verdict; this
replaces the separate /dual-review offer in chats on such a preset, and Reid's global rule stays
as the fallback. Fix checks and verifying a single finding stay with reviewer 1. Two preset
rules come with it: how results are shown (`review_merge`: one merged verdict, or each list then
the verdict) and what happens when a reviewer cannot start (`reviewer_unavailable`: run the rest
and say so, or ask). A preset whose Helpers rule is "own" names its agent slots as skipped.
Settings > Roles, Customize and "Who works on this?" show the reviewers as stacked rows with
Add reviewer and remove; Codex is found by its registered agent name, and each slot offers the
efforts its harness supports. Notice text lives in new `omnigent/inner/ae_reviewers.py` and
`ae_text.py`, called from `ae_roles.py`; the web side in new `lib/aeReviewers.ts`,
`lib/aeRoleBase.ts`, `hooks/useAeReviewerAgents.ts` and `pages/settings/AeReviewerRows.tsx`.
The store side (`ae_omni_policies/role_prefs.py`, not a patch) accepts the stacked shape,
keeps default rules out of the saved file, and starts Balanced and YOLO with Codex as
Reviewer 2. Tested by `tests/inner/test_ae_roles.py`, `lib/aeReviewers.test.ts`,
`hooks/useAeReviewerAgents.test.tsx`, `pages/settings/AeReviewerRows.test.tsx`,
`components/AeTeamControl.test.tsx` and the package's `test_role_prefs.py`. It sits on the
fork branch `analyticendeavors/omnigent@ae/multi-reviewer`, after `0168`.

`0170` (2026-10-24) keeps the composer's preset menu short as starters grow, and restyles the
preset pill. Reid asked for more starter presets without a taller picker and picked
layout B ("pinned first, the rest behind More") from the mockups. With the search box empty
the menu shows Lead picks, then the pinned presets in saved order (plus the active preset when
it is unpinned, so the current choice always shows), then a "More presets" button with the
hidden count and up to five small icons that expands the rest in place and folds again when
the menu closes, then this chat's sessions. With nothing pinned it is one flat list; search is
one flat list of matches. The Recent section and the duplicate "All presets" list are gone from
the menu (the recent-preset store stays). Alt 1 to 9 stay tied to each preset's place in the
full list, hidden or not. The pill now looks like the model picker beside it, on desktop and
phone: a ghost button with square corners, the preset icon bare in its color, and a chevron
(the phone shows only icon and chevron). Reid flagged the square tile inside a round outline
and picked "twin of the model button" from the mockups. Grouping lives in new `lib/aePresetMenu.ts`; `AeSessionPresetPill.tsx`
changes in a few lines, and `AeRolePresetTile` in `pages/settings/AeRolesControls.tsx` gains an
`xs` size for the More row's icons. The three new starters themselves (Think it through, Deep
debug, Quick fix) and the pins on the original four live in `ae_omni_policies/role_prefs.py`,
not a patch: a saved list with no pins gets its presets pinned the first time a new starter is
appended, and never again once any of the three has been offered. Tested by
`lib/aePresetMenu.test.ts`, `components/AeTeamControl.test.tsx` and the package's
`test_role_prefs.py`. It sits on the fork branch `analyticendeavors/omnigent@ae/more-starters`,
after `0169`.

`0171` (2026-10-24) renames the Grouping > Family section for sessions in no family from "Not in
a family" to "Standalone". Reid asked for a shorter name; "Orphans" was turned down because the
real orphans (children whose lead is archived) already show under a "Lead not loaded" row in
Families, and "Solo" would clash with the Solo preset. One constant in `lib/aeFamilyTree.ts`
(`AE_FAMILY_REST_SECTION`); the section's drop-list key follows it and lives only in memory, so no
saved order is lost. Tested by `lib/aeFamilyTree.test.ts`, `shell/aeSidebarStore.test.ts` and
`shell/Sidebar.aeFamilies.test.tsx`. It sits on the fork branch
`analyticendeavors/omnigent@ae/family-standalone`, after `0170`.

`0172` (2026-10-24) shows who works on what, on which model, at what cost. It is PR 3 of the
role routing plan; Reid approved the mockups (`pr3-spawn-by-role.html`) with the defaults. The
rail Agents card and the Agents tab show, per agent, a small role chip, the model with its
colored dot, the effort, and its tokens, then a total line "This chat and its agents" with a
thin bar split by model family. The total is the lead's subtree usage (upstream already sums a
session's parent_id spawn tree, native subagents included), floored at the children's sum when
the lead's read is stale. Only the rows a surface shows are read; finished rows are read once
and never polled, and running rows refresh every 30 s. A native subagent's model and effort come
from the lead's Agent tool call (matched by `omnigent.claude_native.tool_use_id`), so they show
while the lead's chat is open. A role comes from the `ae.role` label, or from a description that
starts with a role word, an optional one or two character tag and a colon ("Builder A: ...",
"Reviewer 2: ..."). The sidebar hover gains a third line: role, model, effort, tokens and the
parent for a child; preset, sessions led and the family total for a lead. In Grouping > Family
the lead row shows a token pill (own component, at most 25 members read, 60 s stale) and child
rows a role chip. Preset picks from the composer pill, Alt digits and "Who works on this?" call
the new `PUT /v1/ae/sessions/{id}/preset`. The roles notice now tells the lead to pass `role` on
`create_session` and to start native subagent descriptions with the role. New
`lib/aeAgentRole.ts`, `lib/aeAgentUsage.ts`, `lib/aeNativeAgentInput.ts` and
`shell/AeAgentMeta.tsx`; `AeAgentsSections.tsx`, `aeRail/AeRailAgents.tsx`,
`AeSessionHoverStatus.tsx`, `AeFamilyTree.tsx`, `aeSessionRoles.ts`, `sessionsApi.ts` and
`omnigent/inner/ae_roles.py` change. The store side (`ae_omni_policies`, not a patch): `create_session`
takes `role`, `model`, `effort` and `preset` and resolves the role through the parent's preset,
stamps `ae.role` and `ae.preset`, fills `ae.orch` from the runner's session, and logs preset
switches to `/data/ae-preset-log.jsonl`. Tested by the new `lib/aeAgentRole.test.ts`,
`lib/aeNativeAgentInput.test.ts`, `shell/AeAgentsUsage.test.tsx` and
`hooks/useAeSessionPreset.record.test.tsx`, additions to `AeAgentsSections`,
`AeSessionHoverStatus`, `Sidebar.aeFamilies` and `sessionsApi` tests, and
`tests/inner/test_ae_roles.py`. It sits on the
fork branch `analyticendeavors/omnigent@ae/spawn-by-role`, after `0171`.

`0173` (2026-10-24) shows each agent's spend as estimated cost. The live check of `0172` found
that Claude native sessions report only `total_cost_usd` in each `usage_by_model` row, with no
token counts (Codex rows carry both), so a chat whose lead spent $71 on Opus read "200.9k tokens"
(the Codex tokens alone) and a Haiku helper read "0 tokens". Cost is now the measure on the
Agents card and tab, the total line ("Estimated at API rates", split bar by cost), the Family lead
pill and the sidebar hover; tokens show as a muted detail only when every model row reports them,
and "0 tokens" never prints. When no row reports a cost the surfaces fall back to tokens, and they
hide only when both are unknown. `aeFormatCost` decides its branch on rounded cents ("$0",
"<$0.01", "$71.25", "$1,234"). In `lib/aeAgentUsage.ts` (`aeUsageCost`, `aeCostByFamily`,
`aeSpendOf`), `lib/aeAgentRole.ts`, `shell/AeAgentMeta.tsx`, `shell/AeFamilyTree.tsx` and
`components/AeSessionHoverStatus.tsx`. Tested by `shell/AeAgentsUsage.test.tsx`,
`components/AeSessionHoverStatus.test.tsx`, `shell/Sidebar.aeFamilies.test.tsx` and
`lib/aeAgentRole.test.ts`. It sits on the fork branch `analyticendeavors/omnigent@ae/agent-cost`,
after `0172`.

`0174` (2026-10-24) lets the lead raise a stuck helper or step itself down, under the preset's
rules. It is PR 4 of the role routing plan; Reid approved the mockups (`pr4-escalation.html`)
with the defaults: Undo on every "Tell me after" change, the lead may climb back to the model it
started on without asking, and Codex helpers are raised in effort only. When the lead calls the
new `set_session_model` tool, the chat shows the call as one row: an up or down arrow, "Raised the
builder ... from Sonnet medium to Opus high" (or "Lowered", "Lead raised itself", "Lead stepped
down"), the reason, "raise n of cap automatic" or "approved by you", and Undo (which reads "Could
not undo" unless the server confirms) plus Open helper. A declined, refused or waiting change is
one muted line. The Agents card marks a helper running above its starting model with an amber
arrow (title: times raised and from what) and shows "cap reached" once its automatic raises are
spent. The roles notice names the tool and its rule, tells the lead to treat restarting a native
subagent a tier up like a raise, and to switch itself when a START ON line was not applied.
Settings drops the "later" tag on all three model change rows. New `lib/aeModelChange.ts` and
`components/blocks/AeModelChangeRow.tsx`; `BlockRenderer.tsx`, `shell/AeAgentMeta.tsx`,
`pages/settings/AeRolesEditor.tsx` and `omnigent/inner/ae_roles.py` change. The store side
(`ae_omni_policies`, not a patch): `POST /v1/ae/sessions/{id}/model` and the MCP tool, with the
rules in `escalation.py`, a per-session lock, labels `ae.model_start`, `ae.raises`,
`ae.raise_cap`, and `/data/ae-model-log.jsonl`. Tested by `AeModelChangeRow.test.tsx`,
`lib/aeModelChange.test.ts`, `BlockRenderer.test.tsx`, `shell/AeAgentsUsage.test.tsx`,
`tests/inner/test_ae_roles.py`, and the package's `test_escalation.py`. It sits on the fork branch
`analyticendeavors/omnigent@ae/escalation`, after `0173`.

`0175` (2026-10-24) folds a family's closed sessions into one row. Reid asked that finished
helpers stop growing the list without hiding them in the archive, with a summary of how many
sessions a lead ran; he picked the defaults from the mockup (`family-closed.html`). In Grouping >
Family, a member whose `ae.status` is `reference`, and any archived child of a shown lead, is
closed: it leaves the tree and the family gets one "N closed" row after its open rows, folded by
default and remembered per family on the device (`omnigent:ae-family-closed-open`). Opened, it
lists the closed sessions newest first, muted, five then "Show N more"; archived ones keep their
box icon. Done (review) sessions stay visible. The lead's count pill reads "N · M open", titled
with the breakdown ("15 sessions: 2 working, 1 done waiting for your read, 12 closed (9
archived)"). Archived children come from one read of the archived list (pages of 200 by cursor, at
most 5, with a note in the title when more remain), under its own query key so it never shares a
cache entry with the Settings archive list; the key carries the listed members, so archiving a
child refetches at once, and the old rows stay shown meanwhile. Closed and synthetic rows sit
outside the drop lists, hotkeys and selection. Standalone is unchanged. New
`lib/aeFamilyClosed.ts`; `lib/aeFamilyTree.ts`, `shell/AeFamilyTree.tsx`, `shell/aeSidebarStore.ts`
and `Sidebar.tsx` change in a few lines each. Tested by `lib/aeFamilyClosed.test.ts`,
`lib/aeFamilyTree.test.ts`, `shell/aeSidebarStore.test.ts` and `shell/Sidebar.aeFamilies.test.tsx`.
It sits on the fork branch `analyticendeavors/omnigent@ae/closed-rows`, after `0174`.

`0176` (2026-10-24) adds a "Create project" row at the foot of the Add to project lists. Reid
asked for a visible create button there; before, a project could only be made by typing a new
name into the search box, which then offered "+ Create <name>". While the search box is empty,
the row shows; picking it keeps the menu open and turns the row into its own name box (focused;
a box rather than the search field, so Radix's hover focus on menu items cannot pull focus away
while the pointer rests where the row was). Enter files the session into the named project, made
on demand as before; a name matching an existing project (any case) files into that one, and an
Enter that confirms an IME composition is ignored. The search box is unchanged. One new
`shell/AeCreateProjectRow.tsx`, used by `shell/ProjectPicker.tsx` (chat header menu and project
tag) and `ProjectPickerMenu` in `Sidebar.tsx` (kebab and right-click menus). Tested by
`shell/HeaderConversationMenu.test.tsx` and `shell/Sidebar.rowActions.test.tsx`. It sits on the
fork branch `analyticendeavors/omnigent@ae/create-project-row`, after `0175`.

`0177` (2026-10-24) makes the lead's model changes visible where Reid works. The live check of
`0174` found its transcript row never renders in Claude chats (a terminal pane, which nothing
can draw into without starting a turn) and its Agents card arrow never covers the helpers
`set_session_model` can change (those started by `create_session` sit in Grouping > Family, not
on the card). Reid picked the defaults from the mockup (`escalation-gaps.html`). A band beside
the connection banner, in both the terminal and the chat view, lists each change of the last 24
hours newest first ("Raised the builder ... from Sonnet medium to Opus high · reason · 2 min
ago"), with Undo (reads "Undone" after), Open helper and Dismiss (remembered per device by an
exact signature); two lines show and the rest fold. The `set_session_model` call itself is a
normal tool card again. In Grouping > Family a helper running above the model it started on
carries a muted line ("↑ Opus high · from Sonnet medium") and a "cap reached" chip, with the last
change and its reason on hover; the Agents card shares the same rule. The band reads the new
`GET /v1/ae/sessions/{lead}/model-changes` every 60 s while visible (stops on 403 or 404, backs
off on errors), which lists the lead's and its own helpers' `ae.model_last` labels (store side,
compact keys under the 256 character cap). New `components/AeModelChangeBand.tsx`;
`lib/aeModelChange.ts`, `shell/AeFamilyTree.tsx`, `shell/AeAgentMeta.tsx`, `BlockRenderer.tsx`,
`pages/ChatPage.tsx` (two lines) and `Sidebar.tsx` (one line) change; `AeModelChangeRow.tsx` is
removed. Tested by `components/AeModelChangeBand.test.tsx`, `lib/aeModelChange.test.ts`,
`shell/Sidebar.aeFamilies.test.tsx`, `BlockRenderer.test.tsx` and the package's
`test_escalation.py`. It sits on the fork branch `analyticendeavors/omnigent@ae/model-change-band`,
after `0176`.

`0178` (2026-10-24) puts the roles preset pill on the new-chat screen. Reid found that a new chat
showed no pill until its first message had created the session, so a chat could not start on a
chosen preset. The pill reads and writes the session's `ae.team` label, so it rendered only once
a session existed. In `shell/NewChatDialog.tsx` the pill now sits left of the model picker with no
session behind it: it shows the default preset, and a pick (menu, search, More presets, Alt 1 to
9, the phone sheet) is held in `lib/aeDraftPreset.ts`. When the dialog creates the session it binds
the pick, with the composer's model options, to that session id (dropped after 120 s), and
`lib/aeDraftPresetApply.ts` applies it from the chat store's first send through the START ON path
(`aeApplyPlan`, now exported from `aeStartOnApply.ts`) before the message posts, so the first turn
runs on it; a preset with a fixed lead switches the model too. The pill pick beats a START ON
line in the same message and is not gated by "Apply START ON lines". A default pick writes
nothing; leaving the new-chat screen clears the pick. Any failure (roles read, PATCH, lead switch)
gives one toast and never blocks the send; past the 8 s budget a toast says it may apply after
the first turn. `NewChatDialog.tsx`, `store/chatStore.ts`, `AeSessionPresetPill.tsx` and
`hooks/useAeSessionPreset.ts` change by a few lines each. Tested by `lib/aeDraftPresetApply.test.ts`,
`components/composer/AeSessionPresetPill.draft.test.tsx` and `shell/NewChatDialog.test.tsx` (the
other `NewChatDialog.*` suites mock the roles read, which they count fetches against). It sits on
the fork branch `analyticendeavors/omnigent@ae/new-chat-preset-pill`, after `0177`.

`0179` (2026-10-24) lets Reid choose what the spend pills show. He uses a subscription Claude
account, so the estimated dollar cost added by `0173` is not what he pays. Settings > Chat gains
"Spend shows" (Tokens, the default; Cost; Off), stored per device in
`omnigent:ae-spend-display` (`lib/aeSpendDisplay.ts`, `pages/settings/AeSpendDisplaySetting.tsx`).
Claude sessions reported cost only: the forwarder posted the statusLine's dollars and dropped the
transcript's token counts. New `harnesses/claude_native/ae_transcript_tokens.py` tallies each
transcript and its sub-agent transcripts incrementally (1 MiB chunks, one map keyed by
`requestId` across every file and resumed path, last record wins, sidechains skipped), and
`forwarder.py` posts the totals as `cumulative_*_tokens` with every token post also carrying the
cost (never lower than the last posted), so the server's per-model usage gains tokens without its
cost changing. Tokens mode shows new input plus output ("212k tok"), with input, output and cache
reads in the hover (Claude's cache writes sit inside input); a total that leaves out sessions
without counts ends in "+" and says how many; with no counts the pill hides. Off removes the
Family pill, the Agents card spend and the hover's spend. Family tree rows reserve `pr-7` instead
of `pr-8` for the right-edge marker, closing the dead space Reid saw beside the pills and role
chips. Known limits: tokens land in the statusLine's current model bucket, so a sub-agent on
another model counts under the parent's; cost mode now also shows Claude token counts where Codex
rows already did. `AeFamilyTree.tsx`, `AeAgentMeta.tsx`, `AeSessionHoverStatus.tsx`,
`aeAgentUsage.ts`, `Sidebar.tsx` (one line) and `AeChatSettingsSection.tsx` (two lines) change.
Tested by `tests/harnesses/claude_native/test_ae_transcript_tokens.py`, the forwarder's
`test_usage.py`, `lib/aeSpendDisplay.test.ts` and the Family, Agents card, hover and Sidebar
suites. It sits on the fork branch `analyticendeavors/omnigent@ae/spend-display`, after `0178`.

`0180` (2026-10-24) tells the lead to start a Codex reviewer with `create_session` instead of
`sys_session_create`. The role-routing release smoke on ae-v0.18.0.109 found that Codex reviewers
started with `sys_session_create` were plain child sessions: no `ae.orch`, `ae.role` or
`ae.status`, so they never joined the lead's family, were not capped, did not show in the Family
view and could not be raised by `set_session_model`. In `omnigent/inner/ae_reviewers.py` a Codex
slot (agent `16a06503889b0c3034496821afd41b9e` or `codex-native-ui`) now reads `create_session
with role "reviewer", harness "codex", effort <slot effort>, a title naming the review round,
and workspace the repo under review`; the fresh title keeps `create_session`'s idempotent key from handing back the previous
round's reviewer. Any other agent slot keeps the `sys_session_create` text. "Never hand a review
to an existing child session" now says "existing session". The server half (`spawn_role.py`
picks the Codex slot for `role="reviewer"` with `harness="codex"`) lives in
`packages/ae_omni_policies`. Tested by `tests/inner/test_ae_roles.py`. It sits on the fork branch
`analyticendeavors/omnigent@ae/smoke-gaps-0180`, after `0179`.

`0181` (2026-10-24) tells the lead to report its final review, and lets the Roles editor carry
the preset-insights setting. In `omnigent/inner/ae_roles.py` the Agent tool sentence of the roles
notice (`_tools`, used by the single-preset and the lead-picks block alike) now ends with one
line: after the final review, call `report_review` with the reviewers run, findings returned and
findings fixed. The tool and its route are the fork's (`packages/ae_omni_policies`, `mcp.py` and
`router.py`); the line only feeds the preset run log (`preset_runs.py`). In `web/src/lib/aeRoles.ts`
the roles state gains an optional `insights` object (`enabled`, `weeks`, `scope`) that the parse
keeps and `aeRolesDoc` sends back, so a save from Settings > Roles does not drop the server's
setting; there is no control for it yet. Tested by `tests/inner/test_ae_roles.py` and
`web/src/lib/aeRoles.test.ts`. It sits on the fork branch
`analyticendeavors/omnigent@ae/preset-runs-notice`, after `0180`.

`0182` (2026-10-24) adds the Preset insights block to Settings > Roles. New files:
`web/src/hooks/useAePresetReview.ts` (the review status `GET /v1/ae/preset-review`, the user's
own suggestions, and Run now, Apply, Undo and Dismiss) and
`web/src/pages/settings/AePresetInsightsBlock.tsx` (a switch titled "Collect run logs and review
presets" that saves the roles `insights` setting, the reviewer, the All or Own scope for admins,
the last and next review with a Run now button, and the user's own suggestions; a "Presets card
shows" Cost, Tokens or Both control that saves `insights.show`). Upstream files
touched: `AeRolesSettingsSection.tsx` renders the block as its last block (2 lines),
`web/src/hooks/useAeRoles.ts` hands the PUT answer's `insights_task` back so the block can show
its error, and `web/src/lib/aeRoles.ts` gains `aeWithInsights` and the optional `show` field. The server half is in
`packages/ae_omni_policies` (`router.py`, `preset_review.py`, `preset_suggestions.py`). Tested by
`AePresetInsightsBlock.test.tsx` and `aeRoles.test.ts`. It sits on the fork branch
`analyticendeavors/omnigent@ae/preset-review-block`, after `0181`.

`0183` (2026-10-25) keeps the composer's prompt suggestion until the next prompt. The
suggestion used to vanish on a reload or a second tab because `session.suggestion` was
transient. `omnigent/server/routes/_sessions/ae_session_suggestion.py` now holds the latest
event per session in server memory (6 hours, 1000 sessions, oldest evicted) and exposes
`forget` and `snapshot_for`; a null post clears it, and `_publish_status` in `helpers.py` forgets
it on every `running` status (Codex never posts a clear). `_stream_live_events` replays it
through `pre_ready_snapshot` after the ready heartbeat, so the replay and the live tail never
cross. In `web/src/store/chatStore.ts` `bindStream` keeps an `aeSuggestion` that arrived during
the snapshot fetch instead of nulling it. Single replica only, like the in-flight text replay.
Tested by `test_ae_session_suggestion.py`, `test_stream_live_events.py` and a case in
`chatStore.test.ts`. It sits on the fork branch `analyticendeavors/omnigent@ae/suggestion-replay`,
after `0182`.

`0184` (2026-10-25) shows only the name on a family's lead row and archives a lead's sessions
with it. In Grouping > Family the lead's cost pill and "N · M open" pill covered the name on a
narrow panel and sat under the pin on hover. `web/src/shell/AeFamilyTree.tsx` now draws a bare
fold chevron there (its title keeps the counts), and the family's session and open counts move
to the hover card's lead line in `AeSessionHoverStatus.tsx`, next to the family total that
already follows Spend shows; under Family grouping the counts include archived children, as the
"N closed" row does. The new `web/src/shell/AeFamilyArchive.tsx` makes archiving a lead (menu or
quick button) archive every session under it, read fresh from the session list (up to five
pages of 200) so children past the loaded pages or outside a search count too: at once when all
are in the family's closed group, else after a confirm that reads "Are you sure you would like to archive this? There are
still open sessions.", where Cancel archives nothing. `Sidebar.tsx` gains five lines. Tested by
`Sidebar.aeFamilies.test.tsx` and `AeSessionHoverStatus.test.tsx`. It sits on the fork branch
`analyticendeavors/omnigent@ae/family-row-hover`, after `0183`.

`0185` (2026-10-25) makes the chat header's Archive cascade like the sidebar's (`0184`). The
header still archived a family's lead alone, leaving its sessions running with no lead. In
`web/src/shell/AeFamilyArchive.tsx` the hook takes a `gate`: `"tree"` for a sidebar row (only a
lead in Grouping > Family's tree cascades, as before) and `"read"` for the header, which has no
tree, so it reads the session list to learn whether the session leads a family. Once a read is
done the archive runs in the hook, so it leaves the open chat only when that chat is one of the
archived sessions, even if the user switched chats during the read. The read now also takes the
archived list, in parallel, so an open session started by an archived helper still traces back to
its lead (this also fixes `0184`'s sidebar cascade). `archiveFamily` now takes the single-session archive as its fallback
instead of returning a flag. `HeaderConversationMenu.tsx` and `Sidebar.tsx` change a few lines
each. Bulk select still archives only the rows ticked. Tested by
`HeaderConversationMenu.test.tsx` (now in the `web-test` list) and `Sidebar.aeFamilies.test.tsx`.
It sits on the fork branch `analyticendeavors/omnigent@ae/family-archive-header`, after `0184`.

`0186` (2026-10-25) makes the model change band's actions look clickable without making the row
taller. In `AeModelChangeBand.tsx`, Undo and Open helper are 18 px filled chips on an 18 px line
(Undo in the emerald accent, Open helper in the neutral soft fill the role chip uses), each with
an invisible `::after` that widens the tap area to 28 px. The Dismiss text becomes an 18 px close
box with a Tabler X, `aria-label` and `title` "Dismiss", pinned to the row's right edge so it
stays at the top right when the chips wrap under the text on a phone. The ids and test ids are
unchanged. Tested by `AeModelChangeBand.test.tsx` (now in the `web-test` list). It sits on the
fork branch `analyticendeavors/omnigent@ae/band-actions-chips`, after `0185`.

`0188` (2026-10-26) adds Settings > Chat > "Pin a lead's family" (Yes or No, saved on this
device in `omnigent:ae-pin-family`, No by default; `web/src/lib/aePinFamily.ts` and
`web/src/pages/settings/AePinFamilySetting.tsx`). With Yes, pinning a session that leads a
family also pins its open sessions, lead first so the family lists together in Pinned;
reference and archived sessions stay unpinned, and a family that needs more pin spots than are
free pins nothing and says so. Unpinning the lead unpins every pinned session of the family,
with one Undo that re-pins them at their old values. Pin writes run one after another, since
the app refuses overlapping ones, and the cascade stops at the first that fails and says how many
saved. The cap is counted as the pin toggle counts it (without shared pins, only the viewer's own
sessions count, and another person's session in the family is not pinned), and a member past the
sidebar's loaded pages is seeded into the `conversation-backfill` cache so its Pinned row has a
title at once. A session whose cached labels show it was started by another toggles alone,
with no read. The cascade is
`web/src/shell/aePinFamily.ts`; the sidebar's pin toggle and the chat header's Pin call it with
the old single toggle as the fallback, a few lines each in `Sidebar.tsx` and
`HeaderConversationMenu.tsx`. The family read `0185` added moves to
`web/src/lib/aeFamilyRead.ts`, shared by archive and pin. Tested by `aePinFamily.test.ts`
(now in the `web-test` list) and `AeChatSettingsSection.test.tsx`. It sits on the fork branch
`analyticendeavors/omnigent@ae/family-pin`, after `0187`.

`0189` (2026-10-26) shows a lead's family as labelled rows at the top of the sidebar hover card.
Since `0184` the lead row shows only its name, and the family's counts and total sat on one
small grey line under the status, easy to miss. In `web/src/components/AeSessionHoverStatus.tsx`
the new `AeFamilyBlock` renders above the status block: a FAMILY heading, then Preset (when the
lead has one), Sessions ("7, 6 open", archived children counted under Grouping > Family as the
"N closed" row counts them) and the family total as Spend shows sets it (Tokens or Cost; no row
when Off). It replaces the grey lead line; `AeRoleLine` keeps a started session's role line. The
block's body is its own component, so a session that leads nothing reads no roles or usage.
Reid picked the layout from four mockups (2026-10-26). Tested by `AeSessionHoverStatus.test.tsx`
and `Sidebar.aeFamilies.test.tsx`. It sits on the fork branch `analyticendeavors/omnigent@ae/family-pin`,
after `0188`.

`0192` (2026-10-26) adds Both to Settings > Chat > Spend shows. It offered Tokens, Cost or Off;
Both shows the two together ("1.98M tok · $9.80"). In `web/src/lib/aeSpendDisplay.ts` the mode
list becomes tokens, cost, both, off (tokens stays the default), and every label now carries
`parts` (its tokens and cost labels) so a card can show them as separate rows; Tokens, Cost and
Off produce what they did. `AeSpendDisplaySetting.tsx` gets the fourth card. The Agents card
(`AeAgentMeta.tsx`) shows both on each session's line, and its total uses cost only when every
session reports one, else tokens. Under Both a cost that leaves out a session with no cost
(a subscription one) ends in "+", as an incomplete token total does. Tested by `aeSpendDisplay.test.ts` and
`AeSpendDisplaySetting.test.tsx` (both now in the `web-test` list). It sits on the fork branch
`analyticendeavors/omnigent@ae/family-details`, after `0191`.

`0193` (2026-10-26) fills a family lead's row and the hover cards, from Reid's picks on a
mockup round the same day. Lead rows held 16px for a thinking spinner even when idle, so the name
stopped about 28px short (`0191`'s slots). In `web/src/lib/aeLeadRowSlots.ts` the spinner now
takes the time slot when nothing else is there and sits left of a marker only when one is, so an
idle lead's reserve drops from 90px to 70px and nothing shifts when thinking starts. A folded
lead's chevron (`AeFamilyTree.tsx`) carries its open count as a badge on its corner, pink when a
hidden session waits on you; the badge overlaps the chevron, so the time column never moves.
In `web/src/components/AeSessionHoverStatus.tsx` the FAMILY block reads "3 open · 6 closed",
shows Tokens and Cost rows under Both, and names up to 4 open sessions (waiting first, then
working, then idle, each with its role letter, and an arrow when raised), then "+N more"; a child
that started sessions of its own gets the same block as "Its sessions". A raised helper's card
adds "Raised from Haiku low · 17h ago · cap reached" and the reason (two lines, full text on
hover), from the new `aeRaiseDetail` in `web/src/lib/aeModelChange.ts`; an undone raise is read
from the labels, not the possibly stale usage. Rows under "N closed" get the same hover card as
open rows (a failed one says it stopped with an error): `AeFamilyTreeSlot` takes a `closedHover` render prop and
`Sidebar.tsx` passes its card. Tested by `aeLeadRowSlots.test.ts`, `Sidebar.aeLeadSlots.test.tsx`,
`Sidebar.aeFamilies.test.tsx`, `AeSessionHoverStatus.test.tsx` and `aeModelChange.test.ts` (now
in the `web-test` list). It sits on the fork branch `analyticendeavors/omnigent@ae/family-details`,
after `0192`.


`0195` (2026-10-26) adds a review frequency to Settings > Roles > Preset insights. The block
showed a fixed "Every 2 weeks"; `AePresetInsightsBlock.tsx` now offers Weekly, Every 2 weeks and
Monthly, saved with the insights setting through the same path as Scope and Show (`frequency` on
`AeInsights` in `web/src/lib/aeRoles.ts`, which also holds the option list; absent reads as Every
2 weeks). The server side is out of tree (`ae_omni_policies.preset_review`): the frequency picks
the scheduled task's rule and the skip (6, 13 or 27 days), and the hint says Monthly runs on the
first Monday and, only while Monthly is selected, that Run now in mid-month can push the next
review out by up to 8 weeks. The buttons use `aria-disabled` while saving, and the hint is tied to
the group with `aria-describedby`.
Tested by `AePresetInsightsBlock.test.tsx` and `aeRoles.test.ts` (both already in the `web-test`
list). It sits on the fork branch `analyticendeavors/omnigent@ae/preset-review-frequency`, after
`0194`.


`0197` (2026-10-26) truncates a family lead's title at its hover actions, as a standalone row
does. `0191` kept a lead's right padding fixed on hover and laid a fade under the pin, archive and
kebab buttons, but the title stayed readable behind them (Reid, 2026-10-26). On hover, focus
inside the actions or an open menu, the lead row's link now takes 106px of right padding (28px
chevron slot, 2px wrapper padding, three 24px buttons and two 2px gaps), from
`AE_LEAD_ACTIONS_RESERVE` and `AE_LEAD_ACTIONS_RESERVE_MENU` in `web/src/lib/aeLeadRowSlots.ts`;
the classes carry `!` to beat the row's inline resting padding. The fade constants are gone. The
chevron, time and spinner slots still never move. Measured in the real app: the hovered lead's
title ends at the pin's left edge, as the standalone row's does. Tested by `aeLeadRowSlots.test.ts`
and `Sidebar.aeLeadSlots.test.tsx` (both already in the `web-test` list). It sits on the fork
branch `analyticendeavors/omnigent@ae/family-row-hover-truncate`, after `0196`.


`0200` (2026-10-26) puts the Planner, Builder and Helper rows on the Reviewer slot's model picker,
so each can run as a Claude subagent or a Codex child session. The picker moved out of
`AeReviewerRows.tsx` into `web/src/pages/settings/AeRoleModelPicker.tsx` (`aeRoleModelPick`:
Auto and, for the Lead, Session model on top; then Claude and Codex groups, each with its older
models in a fold; "Other agents" only on Reviewer rows via `groups: "all"`). `AeFoldPicker` takes
`top` options instead of one `auto`. `AeRoleRow` uses it, so the Lead gets the fold picker with
Claude models only. `aeRoles.ts` types those three roles as `AeWorkerSetting` (an agent slot is
allowed, parsed with the new `aeParseAgentSlot`) and `aeRoleAgents` lists every agent a table names
(pinned in Settings and the per-session dialog). In the lead notice, `ae_reviewers.worker_text`
renders a Codex worker with its own `role` ("create_session role builder, harness codex") and names
it as skipped under Helpers Own subagents only; `resolve_agents` settles the live Codex id for
worker slots too. The server side is out of tree: `role_prefs.py` accepts only a Codex agent slot
for those roles (other agents run outside the family, with no slot cap or role label) and
`newer_models.py` offers update chips for a Codex worker. The hints on the three roles say Claude
or Codex and the skip rule. Tested by `AeModelUpdates.test.tsx`, `AeRolesSettingsSection.test.tsx`,
`AeTeamControl.test.tsx`, `AeFoldPicker.test.tsx`, `aeRoles.test.ts` and `tests/inner/test_ae_roles.py`
(all already in the test lists); `AeReviewerRows.test.tsx` passes unchanged. It sits on the fork
branch `analyticendeavors/omnigent@ae/role-model-picker`, after `0199`.


`0201` (2026-10-26) stops `drain_item_observers` from spinning forever on Python 3.12. When every
task left in `_pending` had already finished but its `_pending.discard` done-callback was still
queued, `asyncio.gather` completed without yielding, so the `while _pending:` loop starved the
callback it was waiting for. This hung a CI run of `test_item_observers.py` twice
(https://github.com/analyticendeavors/omnigent-ae/issues/359). The drain now drops finished tasks
from `_pending` itself at the top of each pass, returns when none are left, and only then gathers;
no call site changes, and `test_triage_fixtures.py` shares the fix. Tested by
`test_drain_returns_when_a_finished_task_is_still_pending` in `tests/server/test_item_observers.py`
(already in `upstream-smoke`), which runs the stuck state on its own loop in a thread and fails in
5 seconds without the fix. The file also carries `pytest.mark.timeout(30)`. Only tests call the
drain; production shutdown does not. It sits on the fork branch
`analyticendeavors/omnigent@ae/item-observer-flake`, after `0200`.


`0202` (2026-10-26) names a Claude session's account before its first reply. The statusLine shim
wrote `claude_account` into the bridge directory on Claude Code's first render, so a new chat on a
backup login had no account on record and Usage showed the default login's numbers until the
limits relay's next tick. New `harnesses/claude_native/ae_launch_account.py` writes the file at
launch (temp file, then rename) from the env `_auto_create_claude_terminal` builds, now held in a
variable so the writer and the launch read the same one (4 lines in `orchestration.py`). On the
web, `fetchAeLimits(sessionId, account?)` and `useAeLimits(active, sessionId, account?)` in
`AePlanLimits.tsx` send `account=` and key the query on it, with a module-level map that freezes
the first hint seen per session; the new hook `useAePickedClaudeAccount` reads the account picker's
selected login (`claude-oauth-active`, via the new `aePickedClaudeAccount` in `aeLimitGate.ts`) and
holds the request until the host's logins have answered afresh (never from stale cached rows while a refetch runs). `AeRailUsage`, `useAeLimitGate` and the Usage
popover use it. The server side is out of tree: `limits.session_view` answers from the session's
account, `router.limits_view` takes `account=` only with a `session_id`, trusts the fork label as it is,
and uses the hint only for a session created in the last 10 minutes, since the pick is today's and
not the session's (`docs/PLAN-LIMITS.md`, "A new chat before its first reply"). Tested by
`tests/harnesses/claude_native/test_ae_launch_account.py` and
`test_auto_create_claude_terminal_records_the_account_before_the_first_render` in
`tests/runner/test_app_claude_native_launch_args.py` (both added to `upstream-smoke`),
`useAePickedClaudeAccount.test.tsx` (added to `web-test`), and `AePlanLimits.test.tsx`,
`AeRailUsage.test.tsx` and `aeLimitGate.test.ts` (already listed). It sits on the fork branch
`analyticendeavors/omnigent@ae/usage-session-account`, after `0201`.


`0203` (2026-10-27) shows a session's title for a bare session link in chat. A link to another
session (`/c/<id>`) whose text is the URL itself (a pasted or autolinked URL) now reads as that
session's title instead of four wrapped lines of address. New `web/src/lib/aeSessionTitles.ts`
looks the title up once per id through `getSessionSlim` and keeps it for the page; the link reads
`session <first 8 chars>` while the lookup runs and when it fails or the session has no title.
`SessionRouteLink` in `AeSessionLink.tsx` applies it only when its text is itself a session URL, so
an explicit `[text](url)` keeps its text, and the href, click behaviour and a URL tooltip stay as
before. Tested by `AeSessionLink.title.test.tsx` (added to `web-test`); the bare-URL cases in
`ChatMarkdown.sessionLinks.test.tsx` now look for the short label. It sits on the fork branch
`analyticendeavors/omnigent@ae/session-link-titles`, after `0202`.

`0204` (2026-10-27) restores a copied note that an iPhone clipboard encoded as a URL. Text that
opens with `WORD: ` (a handoff note's `THREAD:` line) came back from Reid's phone as
`thread:%20session-link-titles%0ASTATE:%20...`, lowercased with every space and newline escaped.
New `web/src/lib/aePasteRepair.ts` recognises that exact shape (a scheme, then an escaped space or
newline, no raw whitespace) and `useComposerAttachments`'s `onPaste` inserts the decoded text with
`insertText`; real URLs and ordinary text paste as before. The scheme's capitals are lost in the
encoding and stay lowercase. The cause (the phone's clipboard, not the copy button, which hands
over the exact text) was inferred from the stored message, not reproduced on a phone. The two
composer paste tests' fake clipboards gained `getData`. Tested by `aePasteRepair.test.ts` and
`useComposerAttachments.test.tsx` (both added to `web-test`). Same fork branch, after `0203`.

`0205` (2026-10-27) fixes the review findings on `0203` and `0204`. The title hook keys its state by
session id, so a link reused for another session never shows the first one's title; a link counts as
bare only when its text is the session the href points at; a title is cached for 5 minutes and a
failed lookup is not retried for 30 seconds; pasted files win over the paste repair; a throwing
`execCommand` falls back to the range insert; and the repair needs at least three escaped spaces or
newlines, so a one-space custom URL such as `obsidian:%20Note` pastes as written. Reviewed by a
Claude subagent and a Codex session (6 and 4 findings, all fixed). Same fork branch, after `0204`.

`0206` (2026-10-27) finishes `0204` for the iPhone. A diagnostic page on Reid's phone (iOS 18.7) showed the clipboard carries the note twice: `text/plain` holds it exactly, with capitals and real line breaks, and `text/uri-list` holds the lowercased, percent-encoded copy, which the browser's own paste inserts. `0204` only read `text/plain`, so it never fired. `repairEncodedNote(plain, uriList)` in `aePasteRepair.ts` now inserts the exact `text/plain` whenever the URI list is the encoded note, and still decodes an encoded `text/plain` when that is all there is. `useComposerAttachments`'s `onPaste` passes both formats. Tested by `aePasteRepair.test.ts` and `useComposerAttachments.test.tsx` (both already in `web-test`). It sits on the fork branch `analyticendeavors/omnigent@ae/paste-uri-list`, after `0205`.

`0207` (2026-10-27) fixes `0206` for a note copied from a code block. The copy ends in a newline, so the URL form on the iPhone clipboard ends in a literal `%0A` while `0206` compared it with the trimmed plain text, never matched, and let the encoded text paste. Reproduced on the live build with the exact clipboard pair from Reid's phone (the replay pasted nothing repaired), then fixed: `decodesTo` in `aePasteRepair.ts` trims both sides. Tested by "repairs the note copied from a code block, trailing newline and all" in `aePasteRepair.test.ts`, with the full note checked once by hand. Same lesson as `0204`: the earlier tests had no trailing newline, so they passed while the phone failed. It sits on the fork branch `analyticendeavors/omnigent@ae/paste-trailing-newline`, after `0206`.

`0208` (2026-10-27) makes the Usage card name the Claude login a chat actually runs on. A chat on AE Backup showed AE Default's numbers because the server learned an unforked chat's login only from the host relay's 5-minute post of live terminals, and the new-chat page (a `temp:` id) sent no account at all, so both fell back to the host reading. The runner now writes the session label `ae.claude_account` (empty for the default login) once the Claude terminal has started, on every launch and relaunch; `ae_live_account_label.py` refuses that label on session create and accepts a PATCH of it only with the bound runner's tunnel-token proof, the `cost_control.*` model, so an editor cannot point a chat at another login. `GET /v1/ae/limits` prefers it over the relay entry, the fork label and the picked-account hint, ignores a relay entry on another login, and answers `?account=X` alone (the new-chat page, the switcher) with X's newest reading or an empty answer naming X. The card header becomes a menu of every signed-in Claude subscription (`AeLimitsAccountMenu.tsx`), opening on the chat's own login, with "This session" only on that one. Tested by `test_ae_live_account_label.py`, `test_ae_launch_account.py`, `AePlanLimits.test.tsx`, `AeRailUsage.test.tsx`, `useAePickedClaudeAccount.test.tsx` and the packages' `test_limits.py`. It sits on the fork branch `analyticendeavors/omnigent@ae/usage-active-account`, after `0207`.

`0209` (2026-10-27) moves a running Claude chat to another login without copying it, at Reid's ask: when one subscription runs out mid-chat, the same conversation continues on another. A chat now stays on the login it launched with: a relaunch (deploy, idle close) reads `ae.claude_account` when the chat has no server label, instead of taking whatever new chats use. `PUT /v1/ae/sessions/{id}/claude-account` (packages `claude_account.py`, owner only, checked by `validate_fork_claude_account`) sets the server label and asks the runner (`ae_claude_account.py`) to close the idle Claude pane and relaunch it with `--resume` on the new login; a turn that arrives meanwhile waits for the relaunch, and a chat that is mid-reply or waiting on an approval is refused with the reason and its old labels restored. A login that disappears fails the launch with its error and never falls back to another subscription; the menu shows it as unavailable. The composer's Account menu has a This chat group and a New chats group; changing the default for new chats asks whether to move every open chat too (`POST /v1/ae/claude-account/move-all`, four at a time, idle chats only, with a caution about the extra tokens a resumed chat costs), and the limit dock's Switch account moves the chat in place, with Copy to another login (the fork) second. Tested by `test_ae_claude_account.py`, `test_ae_launch_account.py`, `AeSessionClaudeAccountGroup.test.tsx`, `AeMoveAllChatsDialog.test.tsx`, `aeClaudeAccount.test.ts`, `AeActionDock.test.tsx` and the packages' `test_claude_account.py`. It sits on the fork branch `analyticendeavors/omnigent@ae/usage-active-account`, after `0208`.

`0210` (2026-10-27) shows the questions and permission prompts of sessions a lead started in the lead's own action dock. A family child is a top-level session whose `ae.orch` label holds its lead's id, and upstream's sub-agent mirror walks only `parent_conversation_id`, so nothing reached the lead and Reid had to open each child chat. New `omnigent/server/ae_family_prompts.py` holds the logic: `lead_id_of` (the label names a session id, not `""` or `"1"`; never a fork, never a session with a parent), `publish_request` and `publish_resolved` (one call line each from `_publish_elicitation_request_to_ancestors` and `_publish_elicitation_resolved_to_ancestors`), and `pending_for` (one call line in `_pending_elicitation_snapshot_for_session`, walking only the sessions with a prompt pending in the in-memory index, so no label query). The mirrored event carries `params.ae_family_child` and `params.ae_requester_title`. One hop only: a child's prompts go to its own lead. The setting "Child prompts in this chat" (default on) is read from the owner's roles (`child_prompts`, a top-level field beside `insights`, `family_flags()` in `role_prefs.py`), so switching it off mirrors nothing. On the web the marker rides `familyChild` from the stream event to the block; the lead's transcript drops those blocks (`aeWithoutFamilyPrompts`) and the dock gets a `childPrompt` kind, ranked right after a question, whose tray line renders the real `ApprovalCard` with the child's title and an Open chat link (`AeDockChildPrompt.tsx`). The verdict goes to the child's existing resolve route through `chatStore.submitApproval`, which reads the block's `targetSessionId`; a sub-agent mirror and the lead's composer lock are unchanged. Settings > General > Sessions gets the two rows (`AeChildPromptSettings.tsx`, hints in `aeSettingHints.ts`); the second, "Lead relays answers to child questions" (`child_relay`), is read by the out-of-tree `answer_child_question` tool. Tested by `test_ae_family_prompts.py` and `test_ae_family_resolve.py` (the resolve ownership check passes for the child id and refuses the lead id), and by `aeFamilyPrompts.test.ts`, `aeActionDock.test.ts`, `AeActionDock.test.tsx`, `AeChildPromptSettings.test.tsx` and `aeSettingHints.test.ts` (the last two added to `web-test`). The lead must exist and have the child's owner, since `ae.orch` is not a reserved label; the resolved mirror is sent even after the setting is switched off, so a pending card always clears. The approve hotkey and the working shimmer ignore these mirrored prompts. It sits on the fork branch `analyticendeavors/omnigent@ae/child-prompts-in-parent`, after `0209`.

`0211` (2026-10-27) parks a Claude MCP server's own question as a pending elicitation. Claude Code 2.1.312 runs an `Elicitation` hook when an MCP server asks the user something (powerbi-modeling-sp started with `--require-confirmation` sends a "Confirm the operation" Yes/No form), and the wrapper registered nothing for it, so the question reached only the terminal dialog and a web or family-dock user never saw it. `build_hook_settings` now registers `Elicitation` beside `PermissionRequest` (a command hook, `"timeout": 86400`, only when the Omnigent server URL is known). The new `mcp-elicitation` subcommand (`ae_mcp_elicitation_hook.py`, one dispatch line in `hook.py`) forwards the payload through the permission hook's re-attach path to `POST /v1/sessions/{id}/hooks/ae-mcp-elicitation` (`routes_ae_mcp_elicitation.py`, registered next to the MCP status routes), which parks it as a normal permission-type card: policy `claude_native_permission`, the server's `requested_schema` as a form, and never an `ask_user_question` payload, so the lead's `answer_child_question` tool refuses it. The reply is `{"hookSpecificOutput":{"hookEventName":"Elicitation","action":...,"content":...}}`, with `content` only on accept. Every failure path (no session, no server URL, an unreachable server, a timeout, a `url`-mode elicitation, any exception) exits 0 with empty stdout so Claude opens its own dialog; exit 2 is never used because Claude reads it as a decline. Not proven: that the per-hook timeout overrides Claude's 600 s default for this event, and how Claude's MCP tool-call timeout behaves over a long wait. While the card is parked the terminal shows no dialog. The child chat, Inbox and the family dock (`0210`) render it with no web change. Tested by `test_ae_mcp_elicitation.py`, `test_claude_native_bridge.py`, `test_claude_native_hook.py`, `AeActionDock.test.tsx` (the real payload) and the packages' `test_mcp.py`. The route needs edit access on the session (the runner's own token, which already posts events at that level), and a bad hook argument exits 0 rather than argparse's 2. Same fork branch, after `0210`.

`0212` (2026-10-27) keeps the composer's Send and Interrupt button inside the composer in a narrow split pane. A pane is an iframe about 340 to 360 px wide, so at the phone layout the action row's two groups needed 318 px against 266 px of room even with the text labels collapsed, and the button sat 39 px past the border on a 340 px pane. After the labels collapse, `useCollapsedComposerLabels` checks the icons-only groups against the row's real column gap (not the 24 px label gap) and applies up to three tiers, re-measuring after each (classes in new `web/src/lib/aeComposerTight.ts`). `data-snug` squeezes the gaps (the row's 8 px to 0, each group's 4 px to 2 px), which saves 18 px and keeps every control; this is what iPhone widths of 375 and 390 px get. If that is not enough, `data-tight` hides the voice dictation button and the host badge, and if a control that must stay visible still leaves an overflow, `data-tighter` also hides the roles preset control. **Trade-off: a pane under about 372 px (a 340 to 360 px split pane) drops the mic and the host badge**, because the primary button must stay reachable and these two are the least needed. Nothing needed is hidden: the host badge stays while the host is not online (it carries Reconnect), the mic stays while a take is starting or recording (it is the stop button), and the dictation hotkey keeps working because the mic stays mounted. Measured in the real app: 340 to 370 px snug and tight; 373, 375 and 390 px snug only (mic and badge shown); 392 px and wider unchanged from before the patch. `ComposerHostTrigger` gained a `data-host-status` attribute the hide rule reads. Tested by `ChatComposer.test.tsx` (the three tiers, with a stub that shrinks the trailing group per tier) and `aeComposerTight.test.tsx` (Tailwind compiles the real classes and the assertions read each control's computed display: hidden when tight, healthy and idle; shown when the host is offline, while recording or starting, and when not tight); both are in `web-test`. `ChatPage.composer.test.tsx` now finds the picker's div by `:scope > div`, since the team control sits in a wrapper span. Same fork branch, after `0211`.

`0213` (2026-10-27) shows a form prompt with one small choice as one button per choice. An MCP server's "Confirm the operation" (a required string enum Yes / No with enumNames "Continue the operation" / "Decline the operation") rendered a dropdown plus Submit and Reject, and Reid asked for a single button for either answer. New `web/src/lib/aeChoiceButtons.ts` detects the shape (exactly one property that is required and whose schema lists 2 to 4 string values in `enum`; `oneOf` and `const` forms, an optional field and an AskUserQuestion keep the form or dropdown) and builds the labels: the enumNames, else the enum values, minus a trailing run of whole words every label shares when at least one word stays on each ("Continue the operation" and "Decline the operation" become "Continue" and "Decline"; the full label is the button's `title` and `aria-label`). New `AeChoiceButtons.tsx` draws them above the field's title and description: the first button is primary only when its value is "Yes" (case-insensitive), a "No" gets the outline style the card's Reject uses, the rest are secondary. A tap submits `accept` with `{<field>: <value>}` through the form's own submit path; there is no Reject button when a choice already declines (a value or label starting with no, decline, cancel, deny or reject); otherwise a ghost Reject button submits `decline`. The buttons and the group sit in a fieldset with the title as legend and disable after the first tap; a trimmed label loses a dangling `,;:.` ("Yes, proceed" becomes "Yes"). `ApprovalCard.tsx` gains six lines (the import, the detection and one branch before the schema form), so the session chat, the Inbox and the lead's action dock all show it with no dock code. A lone `answer` enum is still the option-button card, a fifth value or a second field still gets the form. Tested by `aeChoiceButtons.test.ts` (added to `web-test`), `ApprovalCard.test.tsx` (the real payload: two buttons, no select, Continue posts `{"Confirm the operation": "Yes"}`) and `AeActionDock.test.tsx` (the `0211` test now answers the same payload with a button). It sits on the fork branch `analyticendeavors/omnigent@ae/choice-buttons`, after `0212`.

`0214` (2026-10-27) tells an open tab that the server was redeployed. A tab keeps running the page it loaded, so a live fix looked unfixed until a manual reload (twice on 2026-10-27). New `web/src/lib/aeBuildCheck.ts` reads the page's own entry script name from the DOM (the built index.html references `./assets/index-HASH.js` as a module script; the dev server's `/src/main.tsx` has no such name, so a dev tab never checks), then every 2 minutes and on window focus or a tab becoming visible (at most once per 30 seconds) fetches the start page `/` with `cache: "no-store"` and extracts the same name. A different name fires the callback once per name (remembered across remounts, so Later sticks), a hidden tab skips its tick, ticks and focus share one throttle with an in-flight guard, and nothing starts when the page runs embedded or a host fetcher is installed; a failed or non-200 fetch or a page without a name never fires. New `AeReloadNotice.tsx` shows one persistent toast "OmniGent was updated." with Reload and Later, under a stable id so it never stacks; Later keeps that build quiet and a later, different build shows it again. It never reloads on its own. `AppShell.tsx` gains the import and one mounted line beside the Toaster. No setting. Tested by `aeBuildCheck.test.ts` and `AeReloadNotice.test.tsx` (both added to `web-test`). It sits on the fork branch `analyticendeavors/omnigent@ae/reload-notice`, after `0213`.


`0215` (2026-10-27) spells the Reload toast's product name the usual way. Patch `0214` shipped the toast text as "OmniGent was updated."; Reid writes the name "Omnigent". `AeReloadNotice.tsx` changes the toast title and its doc comment, and `AeReloadNotice.test.tsx` changes the expected title. No behavior change, no setting. It sits on the fork branch `analyticendeavors/omnigent@ae/reload-notice`, after `0214`.


`0216` (2026-10-27) makes the agent's browser tools work on pop-ups and on a pane that is not on screen. Found while an agent drove StreamYard in the pane: `browser_snapshot` left out the open "Create live stream" dialog, and `browser_screenshot` timed out while snapshot and click worked. Snapshot: `SNAPSHOT_JS` in `useBrowserAgentRelay.ts` returned at the first element that failed its visibility check, so a dialog in a zero-size or `display:contents` portal root never appeared; now only `display:none`, opacity 0 or a zero-area box that clips its overflow hide a subtree, an element is listed when it is itself visible, and the walk enters open shadow roots and same-origin iframes (`SNAPSHOT_JS` is exported for `useBrowserAgentRelay.snapshot.test.ts`). Screenshot: the registry keeps only the active chat's view attached, and on Electron 42 `capturePage()` on a detached view never resolves while a never-attached one returns an empty image (both reproduced on Electron 42.3.2 under Xvfb). New `web/electron/src/aeBrowserCapture.js` stages a detached view at the bottom of the window's child views with one pixel inside the window, captures (retrying up to 1 s while the image is empty, about 50 ms for a view that never painted), and puts it back unless the user switched to that chat meanwhile; every capture is capped at 10 s with an error that says to open the chat's browser pane. `browserIpc.js`'s screenshot handler calls it and takes a `getHostWindowForEvent` dep, which `main.js` passes in one line. Tested by `useBrowserAgentRelay.snapshot.test.ts` (added to `web-test`) and `web/electron/test/aeBrowserCapture.test.js` (`node --test`, run by hand; CI runs no Electron tests). It sits on the fork branch `analyticendeavors/omnigent@ae/browser-pane-capture`, after `0215`.


`0217` (2026-10-27) fixes the review findings on `0216` (a Claude reviewer and a Codex session, reviewing independently). `aeBrowserCapture.js` checks that the registry still holds the same entry before staging and again when cleaning up, so a chat closed, or closed and reopened, during a queued or staged capture is never staged dead or left attached. If the chat becomes active mid-capture, the saved bounds are restored before `resync()`, which applies nothing until the pane has sent bounds. The retry loop runs on one clock, so slow empty paints share the 10 s budget instead of looping for minutes. `SNAPSHOT_JS` no longer enters a `visibility:hidden` frame's document (a frame's document does not inherit the frame's visibility). It enters at most 3 nested frames, and stops at 2000 lines or 50000 visited elements with a truncation note. Tested by new cases in `useBrowserAgentRelay.snapshot.test.ts` and `aeBrowserCapture.test.js`. It sits on the fork branch `analyticendeavors/omnigent@ae/browser-pane-capture`, after `0216`.

`0218` (2026-10-28) tells an idle lead when Reid answers its child's prompt. A family child's MCP prompt, tool permission or question shows in the lead's action dock; Reid answered one there at 01:55Z, the child resumed, and the lead (its turn already over) slept until Reid typed "continue". New upstream file `omnigent/server/elicitation_observers.py` is a registry shaped like `item_observers.py` (`register_elicitation_observer`, fire-and-forget, a raising observer is logged and dropped, `drain_elicitation_observers` for tests). `_resolve_elicitation` in `orchestration.py` gains three lines (the import and one call at its top, before the pending index clears), so the `approval` event on `POST /v1/sessions/{id}/events` and `POST /v1/sessions/{id}/elicitations/{eid}/resolve` both notify; the observer gets the verdict and the prompt that was pending on that session, or `None` for a repeat or invented id. The logic is out of tree: `ae_omni_policies/child_wake.py` registers from the app lifespan and, for a family child, posts one note into its lead through `merge_watch.post_live` as the lead's owner. "Family child" is `ae_family_prompts.valid_lead_id`: `ae.orch` names an existing session of the same owner (the label is not reserved, so without the owner check one user could wake another user's lead), no `omnigent.fork.source_id`, no `parent_session_id`, not self; the lead must also be unarchived and not failed (auto-resume owns a failed lead). The lead must be idle: its relay status cache is not running or waiting and the active-response cache has no entry (the persisted `live_status` on a cache miss; a native lead that published no status edge reads idle, no stronger signal exists). A busy lead is re-read every 5 seconds for up to 30 seconds in the background task, and read again right before every post attempt, so a turn that is just ending still gets the note and a lead that turned busy gets none. The note is `Child prompt answered: <title, 60 chars> (<first 4 of id>...): Reid picked <label, 80 chars>.` with no claim that the child resumed, since the hook fires before the verdict is validated; the label is the accepted value's `enumNames` or `oneOf` title, else the value, else Accept, Decline or Cancel, with periods dropped. An `action` other than accept, decline or cancel posts nothing. One note per (session, elicitation id, hash of the prompt's params), so a later, different question re-parked under the same id still posts; a dropped or exhausted post gives the key back. `continuation.py` recognizes the whole note (anchored regex with the title and label caps, ending at the period) so the slot cap, the rabbit hole and the fork classifier let it through and a lookalike with text after it does not pass. Tested by `tests/server/test_elicitation_observers.py` (both routes, pending and not, raising observer; added to `upstream-smoke`) and `packages/ae_omni_policies/tests/test_child_wake.py` (owners, busy windows with a patched sleep, dedupe, failed lead, the regex). It sits on the fork branch `analyticendeavors/omnigent@ae/child-wake`, after `0217` (same base, `ae/v0.18.0-public`).

`0224` (2026-10-28) starts an extension page below the native shell's header band on a phone. The Session Dashboard's Flow / Brief switch did nothing on Reid's iPhone: a native shell floats the header at the safe-area top minus 0.5rem (51 px on a 59 px inset) and 56 px tall, while `ExtensionViewHost` padded the page a fixed 56 px, so the header (pointer events on, z-index 30) lay over the top 51 px of the page and took the tap. Measured at 390 px with a 59 px inset: before, `elementFromPoint` at the switch returned `HEADER.chat-header` and a click left Flow pressed; after, it returns the frame and a click turns Brief on. New rule in `web/src/index.css`, phone width and native shells only, `padding-top: calc(var(--omnigent-header-height) + max(0px, var(--omnigent-safe-top) - 0.5rem))`; desktop and the browser are unchanged. Tested by `web/src/lib/aeExtensionInset.test.ts` (jsdom has no layout, so it pins the rule).

`0225` (2026-10-28) lets a long choice button wrap inside the card. A pending question drawn by `AeChoiceButtons` (patch `0213`) put each full sentence on one `whitespace-nowrap`, non-shrinking button, so on a phone the buttons ran 714 px wide inside a 390 px screen and the whole chat column scrolled sideways. The buttons now take `h-auto min-w-0 max-w-full whitespace-normal text-left` and the row `min-w-0`; measured at 390 px the page width went from 743 to 390 and the buttons from 714 to 332 px wide, and at 1280 px they stay 28 px tall. Tested by `web/src/components/blocks/AeChoiceButtons.test.tsx`.

`0226` (2026-10-28) keeps a menu's sub-flyout inside the phone screen. On Reid's iPhone the composer model menu's Account submenu opened off the left edge and could not be read, and Effort and Previous models did the same. Radix flips a sub-menu to the side with more room but only shifts it along the other axis, so when neither side of the parent menu is wide enough the flyout runs past the screen. Measured with the real menu at 440 px: before, Account spanned x -73 to 119, Effort -51 to 119, Previous models -41 to 119; at 390 px Account spanned 282 to 474; after, every flyout lies inside 8 to the screen width minus 8 (440 px: 8 to 200; 390 px: 190 to 382). New `web/src/lib/aeKeepOnScreen.ts` moves the flyout sideways after Radix places it (the shift is 0 where it already fits, so desktop boxes are identical before and after) and `DropdownMenuSubContent` also gets `max-w-[calc(100vw-1rem)]`. It applies to every sub-menu, not only the model menu. Tested by `web/src/lib/aeKeepOnScreen.test.ts`.

`0227` (2026-10-28) fixes the review findings on `0224` to `0226` (two independent reviewers). The header inset from `0224` was gated to phone width, but the native-shell header shift applies at every width, so on a native iPad (or any native window 48rem or wider) with the sidebar closed the header still covered the top of an extension page. `index.css` now sets one `--ae-extension-top` for native shells (3.5rem plus the shift on a phone, 3rem plus the shift from md up, matching the header's own `h-14 md:h-12`) and uses it for both `.extension-view-host` padding and the `.extension-view-status` loading overlay's top. Measured with a 59 px inset: at 820 px the header band was y 51 to 99, the frame started at y 48, a hit test at the Flow / Brief switch returned `HEADER.chat-header` and a click did nothing; after, the frame starts at y 99, the hit test returns the frame and the click turns Brief on. `aeKeepOnScreen` now clamps to `visualViewport.width` (pinch-zoom on iOS) and also re-fits on a visual-viewport resize. Tests added: the hook with a function ref, an object ref and null (and cleanup on a ref change), the wrapper style (MutationObserver) path, the visual viewport clamp, the `max-w-[calc(100vw-1rem)]` class on sub-content, and both widths of the inset rule. jsdom has no layout, so the real check is the measured hit test and flyout boxes in the PR body.

`0228` (2026-10-28) keeps a submenu inside the visible area of a zoomed phone screen. `0227` clamped a flyout to the visual viewport's width but compared it with `getBoundingClientRect().left`, which is in layout-viewport coordinates, so a pinch-zoomed screen panned right clamped the flyout off the part the user could see. `aeScreenShift` now takes the visible band's origin and clamps to `[offsetLeft + 8, offsetLeft + width - 8]`, and the flyout also re-fits on the visual viewport's `scroll` event as well as `resize` (both listeners are removed on cleanup). Tested in `aeKeepOnScreen.test.tsx` with a panned band (offset 200, width 390) and a scroll that moves the band back; jsdom has no pinch-zoom, so the check is the stubbed band, not a device.

`0229` (2026-10-28) makes the Usage card's account switcher a chip and shows each login's weekly use in its menu. The switcher was only the account name and a chevron inside the header title's single `truncate` span, so in the 262 px rail the title could clip to "Claude Code · Max · ..." and cut off the one clickable part, and the trigger had no button styling, so nobody could tell a switcher existed. `SectionHeader` gets a `control` prop that renders outside the truncating span; the account trigger is now a bordered chip (`rounded-md border bg-muted/40`, hover `bg-muted`, chevron always visible, `max-w-full`) placed after the title and the "This session" tag. The title truncates first (down to a 7ch floor), the tag and chip stay whole, and the chip name truncates only as a last resort. The chip's title reads "<name>. View another subscription's usage. This chat stays on its own login." Each menu row gets a second muted line, "Weekly NN%", from that login's all-models weekly window in the window's tone colour (one `useAeLimits` fetch per row, only while the menu is open); it is left out while loading, on an error, with no such window, or once the window has passed its reset. Codex blocks and blocks without a session render as before. Measured in the real app at 1280 px, rail 262 px wide: header row 20.7 px tall before and after, Claude block 196.3 px before and after; before, the title held the name and clipped (scroll width 182 over 178); after, the title is "Claude Code · Max" (scroll 102 over 83), the chip is 91 x 24.7 with the name 59 of 59 px and the chevron inside the card, and the menu is 220 px wide. With a 28 character name the chip grows to 201 px, the chevron stays inside the card and the name still fits. Tested in `AePlanLimits.test.tsx`: the chip sits outside the truncating span, each row shows its weekly percentage, no line on a missing window, a failed fetch or a passed reset, and Codex and sessionless blocks keep the name in the title.

`0230` (2026-10-28) asks whether a Claude login switch should move the chat's child chats too, at Reid's ask. A family child keeps the login it started on, so after the lead moved to another subscription its helpers stayed on the one that ran out. New `lib/aeSwitchFamily.ts` is a small store, like `aeMoveAllChats.ts`, plus `aeSwitchOrAsk`: it reads the session list (`aeReadFamilySessions`), counts the chat's children with the new `aeFamilyChildren` in `lib/aeFamily.ts` (`ae.orch` only, nearest first, depth 8, never a fork, never an archived row), and either asks or, with no children or a failed read, runs the plain one-chat switch. New `shell/AeSwitchFamilyDialog.tsx`, mounted in `AppShell.tsx` beside the move-all dialog, is titled "Switch the child chats too?" with "Parent and children" first and focused and "Parent only" second, each with a tooltip; it calls `putAeClaudeAccount` directly (the mutation hook reads its session id from the request, which is gone once the dialog closes) with `include_children` only for the first. `lib/aeClaudeAccount.ts` gains the `children` answer type and `aeSwitchSummary` ("This chat now runs on X; 2 child chats moved; 1 skipped: Reviewer is mid-reply"); a toast with a skipped or slow child stays until dismissed. `useAeSwitchClaudeAccount` now takes `{account, includeChildren}`. `AeActionDock.tsx` and `AeSessionClaudeAccountGroup.tsx` each call `aeSwitchOrAsk` where they called the mutation. The server half is plain commits: `PUT /v1/ae/sessions/{id}/claude-account` takes `include_children` (`claude_account.py`, with `children_of` in `sessions.py`) and a new Claude child starts on its lead's current login (`router.py`). Tested in `AeSwitchFamilyDialog.test.tsx`, `aeClaudeAccount.test.ts`, `aeFamily.test.ts`, `AeActionDock.test.tsx` and `AeSessionClaudeAccountGroup.test.tsx`; the dialog and the account lib are added to `web-test`.

`0231` (2026-10-28) fixes three review findings on `0230`. `aeFamilyChildren` now skips rows with `parent_session_id` (sub-agents), so the dialog does not count them. `AeSwitchFamilyDialog.tsx` keeps the last question in a ref, so the login name and child count stay in the text while the dialog fades out. When the server answers `children.error` (the cascade failed after the chat itself switched), `aeSwitchSummary` says "This chat now runs on X; its child chats were not switched" and the toast stays until dismissed. Tested in `aeFamily.test.ts`, `aeClaudeAccount.test.ts` and `AeSwitchFamilyDialog.test.tsx`.

`0232` (2026-10-28) makes a scheduled orchestrator check-in post its message straight into the session it names instead of opening a throwaway relay session every hour. The `schedule_checkin` tool writes a prompt that tells a fresh session to call `post_message` on the orchestrator session and stop; every fire left one archived relay session in the sidebar. New `omnigent/server/scheduled/checkin_relay.py` reads that prompt (the session id, and the focus note when there is one, so the check-in already on the box keeps working unchanged), checks the session exists and is not archived, and posts "Check-in: run your check-in now." through the server's own `POST /v1/sessions/{id}/events` route over an in-process ASGI client, as the task's owner, so a session that is mid-turn queues the message exactly as a typed one does. `fire.py` calls it first in `_run_fire_for_task` (4 lines) and records the run as `succeeded` with no session; `FireDeps` gains `post_session_message` and `app.py` wires it (2 lines). A prompt with no session id, a missing or archived session, or a failed post falls back to today's fresh-session fire. Tested by `tests/server/scheduled/test_checkin_relay.py`. It sits on the fork branch `analyticendeavors/omnigent@ae/checkin-direct-post`, after `0231`.

`0233` (2026-10-28) moves the plan into the Usage card's login pill and turns the "This session" tag into a dot. The header row read "Claude Code · Max [This session] [AE Backup (shared) v]" and the title clipped to "Claud...". The plan belongs to the login, so the Claude title is now just "Claude Code" (`shrink-0`, never truncates) and `AeLimitsAccountMenu` shows "<login> · <plan>" in the pill, with `ae-limits-plan` kept on the plan text; only the login name inside the pill truncates. A `shared:` login gets a Tabler `users` icon and loses its trailing " (shared)" in the pill (the title tooltip keeps the full name and the accessible name still says shared). While the card shows a login other than the chat's own, the pill takes an amber border and text and a `data-viewing-other` attribute. The "This session" tag is a 6 px emerald dot with `title="This session"` and an sr-only label, on every block including Codex; the testid `ae-limits-in-use` is unchanged. Codex and sessionless blocks keep "Codex · Plus" in the title. Tested in `AePlanLimits.test.tsx`: plan inside the pill and not the title, the dot and its accessible text, the shared icon and trimmed label, and the amber attribute while viewing another login.

`0236` (2026-10-29) lets the composer's permission picker switch a running Claude chat into Bypass permissions. Claude's shift+tab cycle reaches bypass only on a pane launched into it, and a pane launched with bypass available prints "plan mode won't ask before most edits or commands" in Plan and passes through bypass when it cycles, so no session is launched with `--allow-dangerously-skip-permissions`. Picking Bypass restarts Claude in the same chat (Claude `--resume`, same Claude session id) with `--permission-mode bypassPermissions`, the way a login switch restarts it; leaving bypass for any other mode restarts it again with the target mode, so Plan prompts as usual. Stop the reply or answer a pending approval first: a restart during a reply or approval is refused with a 409 and nothing is closed. The server pins the target mode in the session's launch args before it forwards the change (90 s budget) and puts the old args back when the runner refuses. If a managed setting on the host strips bypass, the label shows the mode Claude actually reached and the composer says so. `omnigent/runner/ae_claude_account.py` gains `relaunch_claude_terminal` and `Refusals`, which the login switch and the new `ae_bypass_relaunch.py` share. `ae_bypass_switch.py` holds the server half. `bridge.py` is unchanged. Tested in `tests/runner/test_ae_bypass_relaunch.py` (already in the mode, into and out of bypass, a policy that strips bypass, busy and approval refusals, a turn arriving mid-restart waits), `test_app_sessions_native_events_options.py` (bypass never reaches the shift+tab cycler), `test_sessions_endpoints.py` (pin before forward, 90 s, restore on refusal), and the vitest suites for the picker list, the Bypass hint and the mismatch notice.

`0237` (2026-10-29) fixes the review findings on `0236`. The server no longer guesses from the stored label whether a Claude permission change restarts the pane (a stale or missing label with the pane really in bypass pinned bypass for a Plan request): every claude-native change pins the target in the launch args first and gets the 90 s budget, and the runner also restarts the pane when it cannot read the pane's mode instead of falling to the shift+tab path. The runner bounds the whole restart at 70 s (it polls the prompt itself, because the bridge's prompt gate stretches a short budget to 180 s), reads the new pane's mode inside the switching lock so no turn is injected before the read, and answers 504 `claude_bypass_timeout` when the deadline passes. The server puts the old args back only after a non-2xx answer or a runner it never reached; after a read timeout, a 504 or a cancelled request it keeps whichever of the old and pinned args does not ask for bypass (never an unconfirmed bypass pin, never a bypass pin restored when leaving bypass), leaves the label alone and says the switch may still be finishing. A restart whose mode could not be read keeps the pin and stamps no label; the forwarder corrects it. `wait_while_switching` now waits through queued restarts (the switching mark lasts until the last one ends, and the wait loops under one deadline). The composer shows "Claude restarted but is in <mode>, not <mode>." whenever a Claude switch lands elsewhere; the managed-setting hint stays for a bypass request. A cold launch that starts between the pin and the runner's answer also starts in the new mode; that window is accepted. The server half moved to `switch_claude_permission_mode` in `ae_bypass_switch.py` and `server_needs_relaunch` is gone. Tested in `tests/server/test_ae_bypass_switch.py`, `test_ae_bypass_relaunch.py`, `test_sessions_endpoints.py` and the composer vitest suite.

`0238` (2026-10-29) tightens `0237`. The runner's 70 s restart deadline now starts once the session's lock is held, so a switch queued behind a slow one is no longer timed out without restarting anything; a switch that waits more than 15 s for the lock answers 409 busy and touches nothing, which the server treats as a refusal and restores the args. The server now treats any 504 from the runner path (the runner's own deadline, or a gateway or tunnel giving up) as an unknown outcome and keeps its safe pin instead of rolling back. The PATCH response of a Claude permission change carries `permission_switch`: `switched` (shift+tab or already in the mode), `restarted`, or `unconfirmed` (restarted but the mode was not read, label unchanged). The composer says "restarted" only after a restart, shows "Claude restarted; its mode will show once it is read." for the unconfirmed case instead of a false mismatch, and "Claude is in X, not Y." for a plain switch that landed elsewhere. Tested in `test_ae_bypass_relaunch.py` (lock wait, deadline counted from the lock), `test_sessions_endpoints.py` (gateway 504, `permission_switch` values) and the composer and `claudePermissionMode` vitest suites.

`0241` (2026-10-28) replaces real people's names and the box's host names in fork-added files with neutral words, so the leak scan's private denylist can stay empty of them in the tree. Comments in 17 files say "the owner"; 13 test files use example addresses, `/home/demo`, `C:\Users\demo`, `box-host` and `box.tailnet.ts.net` (the home-prefix sibling cases in `aeRailModel.test.ts` are built from parts at run time); `aeSettingHints.test.ts` drops the person names from its banned-word pattern. Two changes are behaviour: the scheduled check-in prompt in `checkin_relay.py` now says "the session the person talks to", and the model-change approval value is `owner` (`aeModelChange.ts` reads the short code `r`, `owner` and the old value as the owner; the old value is built from parts). `aeRailStoryData.ts` uses a neutral demo host for the stories. The server side of the wire value is in `packages/ae_omni_policies` (`escalation.py`, `mcp.py`, `model_log.py`).

`0242` (2026-10-28) fixes a review finding on `0241`: the check-in relay's prompt pattern in `checkin_relay.py` matched only the new wording ("the session the person talks to"), so every check-in task already stored with the older wording, and the prompt `schedules.checkin_prompt` still wrote, fell back to a plain run. The pattern now accepts either wording (`session (?:the person|\w+) talks to`), `schedules.py` writes the new one, and the relay tests cover both.

`0243` (2026-10-29) keeps a Claude session's transcript on a cold relaunch when it already covers the server history. Every cold relaunch (a deploy, a host restart, an idle chat woken, a relaunch after an account or model switch) overwrote `~/.claude/projects/<dir>/<sid>.jsonl` with a transcript rebuilt from server items; the rebuilt bytes differ from what Claude sent before, so the next call wrote the whole history (150k to 800k tokens) to the prompt cache at the write price, about 6% of the box's Claude spend. New `omnigent/harnesses/claude_native/ae_resume_keep.py` decides first: the file on disk is kept when it can be resumed and every `toolu_*` call id of the server items and the last server user text appear in it; when the file is missing under the current workspace dir it is found under any project dir with `_find_claude_transcript` and copied with `_copy_transcript_with_cwd`; otherwise the transcript is rebuilt exactly as before. The file can be ahead of the server when the forwarder lagged at a crash, and `start_at_end` would then skip those rows in the UI, so `orchestration.py` reads the forwarder cursor before `reset_transcript_forward_state` wipes it (the way `_pre_wipe_claude_sid` is read) and the forwarder starts at the offset the cursor had reached; with no cursor that still matches the file, the file must match the server exactly (same `toolu_*` ids, same last user text) or it is rebuilt. The upstream files gain a few lines each: `main.py` (the hook in `_ensure_local_claude_resume_transcript` and one import; a kept transcript still runs the record conversion so the attachment files it points at are re-materialized, and a file carrying the old duplicated-image record is rebuilt so that repair still happens) and `orchestration.py` (the cursor read and one call that labels the session and picks the offset). The path taken is written to the session as the labels `ae.claude_native.resume` (`kept`, `copied` or `rebuilt`) and `ae.claude_native.resume_count`. Tested by `tests/harnesses/claude_native/test_ae_resume_keep.py`: kept, rebuilt on a missing tool id or last user text or an unresumable file, copied from an old workspace dir, the file-ahead cases with and without a cursor, and the labels. It sits on the fork branch `ae/resume-keep-patch` (since deleted from the fork; the commit is on the series branch), after `0242`.

`0244` (2026-10-29) fixes the review findings on `0243` by replacing how a cold relaunch decides to keep the Claude transcript. `0243` kept the file when every `toolu_*` call id of the server items and the last server user text appeared in it. Both reviewers showed that test accepts a file that disagrees with the server: an edited or retried turn, changed tool output, a compaction, a short last message such as "yes" that matches an earlier one, a chat with no tools, and "deploy prod" passing for "deploy". Content matching is gone. The forwarder now records the server frontier it has seen, the number of items the conversation holds and the id of the last one, in a new `ae_transcript_frontier.json` in the bridge dir, with the transcript path, byte offset and fingerprint of the cursor it describes. `_post_external_conversation_item` returns the `item_id` the server answered with (it returned nothing before), and at the end of `_forward_available_items`, after the cursor is written, `ae_resume_keep.record_frontier` advances the record by the items created since, only when every one of them is an item the forwarder itself posted; any other item leaves the record behind, so the next cold relaunch rebuilds. A session with no record (started before this patch) rebuilds once, and that rebuild writes the first record. A cold relaunch keeps the file only when the final cursor exists and its fingerprint still matches the file, the frontier record describes that same cursor, the server's item count and last item id equal the record, the file ends in a newline with every line after the cursor valid JSON, and the repair a rebuild makes to image and `toolUseResult` records (`_sanitize_cloned_tool_result_record`, run on a copy of each record) has nothing to change anywhere in the file. The forwarder then starts at the cursor offset: by that test the rows after it are absent from the server. A file under an old workspace dir is copied under the same test, the offset mapped by line count and the record rewritten for the copy. Everything else rebuilds as before; the no-cursor mode of `0243` is removed. In `orchestration.py` the old forwarder is now cancelled and awaited first (`_cancel_auto_forwarder_task` returns whether it stopped; a forwarder that did not stop means a rebuild), then its final cursor and frontier are read, then the state is reset; `0243` read the cursor before the cancel, so the old task could advance in between. The cursor, the frontier and the outcome travel in a `ResumeContext` passed to `_ensure_local_claude_resume_transcript` (new `ae_resume` parameter; without one it always rebuilds) instead of module-level dicts keyed by session id, so nothing is left behind on the "server history unavailable" return. The running count in `ae.claude_native.resume_count` is still a read-modify-write on the session snapshot and can lag by one when two relaunches race. The frontier record is deleted when the launch reads its context and written back only by `settle_resume` (the same record for a keep, the remapped one for a copy, a first one for a rebuild), so a launch that returns early (history unavailable, no transcript, an exception) leaves none for a fresh cursor to inherit, and `record_frontier` never creates a record from nothing. The keep checks run in `asyncio.to_thread` and count lines in chunks, and the forwarder's own-post ids are dropped when its task is cancelled or finished. Tested by `tests/harnesses/claude_native/test_ae_resume_keep.py`, which drives the real `_forward_available_items` against a fake conversation store and asserts the store's item count. It sits on the fork branch `ae/resume-keep-patch` (since deleted from the fork; the commit is on the series branch), after `0243`.

`0245` (2026-10-29) lets the transcript keep ignore the server's own resource and error items. Live on ae-v0.18.0.179 every frontier record went stale right after it was written, so every cold relaunch rebuilt and the keep of `0243` and `0244` never fired. `record_frontier` treated any server item the forwarder had not posted as foreign, and the server adds a `resource_event` item right after each relaunch, so the record stayed behind for good; the keep also demanded an exact item count, so even an idle session that only gained such an item rebuilt. `ae_resume_keep.py` now names the item types the transcript rebuild skips (`_OUTSIDE_TRANSCRIPT`: `reasoning`, `error`, `native_tool`, `resource_event`, `routing_decision`, `slash_command`, `terminal_command`, by wire name). `_items_after` returns `(id, type)` pairs; `record_frontier` refuses to advance only when an item outside that set is not one of the forwarder's own posts, and a missing, non-string or unknown type counts as part of the transcript. A cold relaunch keeps the file when the server holds at least the recorded count, the item at the recorded position is the recorded last item, and every later item is of a skipped type; fewer items than recorded, a shifted last item or any other trailing item rebuilds. A kept or copied transcript now writes its pending record as the server's end (item count and last id), since the trailing items were just checked. What stays stale by design: a message the server wrote itself (a terminal failure, an undelivered input), and a compaction the forwarder did not post. A skill started from the UI writes a `slash_command` item plus an `is_meta` user message the forwarder did not post, so it rebuilds. The change is inside `ae_resume_keep.py` only. Tested by `tests/harnesses/claude_native/test_ae_resume_keep.py`: the live sequence (a resource event, a mirrored user note with `created_by` set, own posts) is kept with nothing posted twice; each skipped type advances the record and is kept; an idle session with only resource events is kept; a server-written message rebuilds in either order against an error item; a missing or unknown type rebuilds in the trailing region and stays stale in the delta; a shifted tail and a short server rebuild; a skipped-type row posted before the cursor was saved is kept and its repost adds no server item (the fake store now dedupes on `source_id` as the real server does); and a guard that the skipped set plus message, function call, function call output and compaction equals `ITEM_TYPE`, each skipped type rebuilding to nothing, so a new item type has to be placed on purpose. It sits on the fork branch `analyticendeavors/omnigent@ae/v0.18.0-public`, after `0244`.

`0247` (2026-10-29) gives a stand-in family lead a right-click Archive family. In Grouping > Family a family whose lead is archived or not loaded shows a stand-in row, and that row had no context menu, so the leftover family could not be closed. The row now offers Archive family, which reads the session list fresh and archives every session under the family's top session id that is not archived yet (an unknown lead id is never sent). It asks first while one of them is open, runs the worktree prompt, and offers Undo, all through the same bulk archive lead rows use (`useArchiveAll` in `AeFamilyArchive.tsx`, now shared). Touches `AeFamilyArchive.tsx` and `AeFamilyTree.tsx` and the `Sidebar.aeFamilies` suite.

`0248` (2026-10-29) fixes a review finding on `0247`. The sidebar's tree is built from the loaded pages, so a stand-in's family root can be a session that is merely missing from them; the fresh read then finds that session's own lead, re-roots the family there, and Archive family found nothing (the "Nothing left to archive" toast) while the stand-in and its closed sessions stayed. The targets are now the union of the fresh read's family under the root and the fresh rows for the root and the sessions the sidebar shows under the stand-in, de-duplicated and not yet archived; the re-rooted lead's wider family is never added. Touches `AeFamilyArchive.tsx`, one line of `AeFamilyTree.tsx` and the `Sidebar.aeFamilies` suite.

`0249` (2026-10-29) makes the transcript keep recognise the forwarder's own posts. After `0245` the keep still never fired live: each relaunch seeded `ae_transcript_frontier.json` correctly, then the record never advanced, so every later relaunch rebuilt. A single `external_conversation_item` with a `source_id` goes over the runner's WebSocket event tunnel, and `TunnelEventClient` answers with a synthetic `202 {"queued": false}` that carries no `item_id` (the server's tunnel ack carries only counts), so `_post_external_conversation_item` returned `None`, `note_posted` ignored it, `_own_ids` stayed empty, and every message and function call after the seed looked foreign. `ae_resume_keep.py` gains `derived_item_id(session_id, source_id)`, the server's own formula (`uuid5(NAMESPACE_URL, "omnigent-external-item:<session>:<source_id.strip()>").hex`, `server/routes/_sessions/orchestration.py`), and `note_posted` takes the post's `source_id`: the id the post returned wins, otherwise the derived one is noted. A source id that is empty after strip or longer than 256 characters is never derived (the server rejects both), and `forwarder.py` notes only after a post succeeded, so a post that raised or was rejected never counts. This is safe because `_own_ids` only whitelists ids that also appear in the server's item list, and the id derived from a source id this forwarder posted can only be the item the server stored for that post (it keys that item's stable id by the same formula and dedupes on it); a server-created item cannot collide with it. The forwarder also records the kind of each item it posts (wire type, plus role for a message) next to the id, and `record_frontier` counts an id as own only for a server row of that same kind, so a row that reuses an own id under another type or role still holds the record. A batch acked as applied while the runner was not bound leaves no row, so its id never appears in a delta, and a later store under the same source id is the same item. Rows the server adds itself after a drain (skipped user and error rows, subagent completion markers) stay foreign on purpose, so the record holds after them. `record_frontier` logs at INFO, once per change of the delta's count or last id, why it is held (`frontier for <id> held at <count>: item <id> (<type>) not posted by this forwarder; own_ids=<n> delta=<n>`; ids and counts only, 1024 sessions at most, cleared in `forget_session`), and `note_posted` warns once per session about a post with neither an id nor a usable source id. Tested by `tests/harnesses/claude_native/test_ae_resume_keep.py`: the live path through a real `TunnelEventClient` with a stubbed dispatcher advances the record to the new count and last id and the next cold launch is kept; the derived id equals the server's `stable_id` for plain, padded and inner-whitespace source ids; a post that raised, a tunnel 422 and an HTTP 503 note nothing; a retry that hits the server's dedupe moves the record once, by one; a server-written row after an own post holds the record; a real returned id wins; a row that reuses an own id under another type or role holds the record and is named in the log; the real server's drain and dedupe paths store a user message under the derived id; one foreign row is logged once however many own posts follow it, keyed on its id and type. It sits on the fork branch `analyticendeavors/omnigent@ae/v0.18.0-public`, after `0246`.

`0250` (2026-10-29) shows a Compact card past the "Suggest compacting at" size. The server sweep (`lead_handoff.py`) labels a long top-level Claude chat `ae.handoff=suggest`; `useAeCompactSuggestion` reads the label from the rail's live session cache, so every tab agrees. The action dock gets a `context` kind (`aeActionDock.ts`), ranked right after `limit`, shown only for the chat open in the store, with Compact and Not now; the rail's Context section shows the same line and hides its own Compact button while the card shows. `CompactButton` moves to `components/aeRail/AeCompactButton.tsx` (the vitest suites mock whole component modules), takes the session it must compact, checks it is the open chat, posts `compact` through the store, then `POST /v1/ae/sessions/{id}/handoff/snooze`, and is disabled while the chat runs. The `family.handoff` setting is renamed "Suggest compacting at" with a new hint; the stored key `lead_handoff_tokens` is unchanged. The card shows only for the chats the server may label: `aeCompactEligible` checks the cached row (no parent, not archived, no `ae.orch` family parent, no fork or side chat, role absent or lead, the Claude native wrapper, working or blocked), read through the new `useAeRailSessionRow`. Tests: `aeCompactSuggestion.test.ts`, `AeActionDock.test.tsx`, `AeRailContext.test.tsx`, `AeChildPromptSettings.test.tsx`.

`0251` (2026-10-30) lets the transcript keep survive an image read, and says why a keep is refused. After `0249` the record followed the server, yet sessions that had viewed an image still rebuilt on every cold relaunch: Claude Code writes each native image read with a `toolUseResult` dict holding the image's base64 (`{"type": "image", "file": {"base64": ...}}`), `_sanitize_cloned_tool_result_record` collapses that to a short string while leaving `message` as it was, and `_try_keep` refused any file that function would change. Of 23 transcripts touched in six hours, the 3 holding an image read failed the check and every one without passed. The check (`_first_message_change`, was `_sanitizer_changes_nothing`) now refuses only for a change the model would see. A record whose sanitized copy differs passes only when its `message` is identical and its `toolUseResult` is Claude's native shape (a dict with `type == "image"` and a `file` dict holding a string `base64`); a different `message`, a string or list `toolUseResult` carrying a payload (the legacy rebuild duplication the sanitizer was written for) and a native image result whose `message.content` is not a list (the image would then live only in `toolUseResult`) still refuse. The kept file is not rewritten. `_try_keep` also logs one INFO line per refused launch naming the first check that failed: no cursor, no record, no server items, frontier does not hold (record count, server count, and the first server item past the record as a known wire type name, else `other`), record and cursor differ, path mismatch, not resumable, cursor fingerprint mismatch, tail incomplete, copied cursor fingerprint unavailable, an unreadable line (a line that is not JSON, by number only), or sanitizer would change a message (with the line number); ids, counts, types and line numbers only, never item text, exception text or paths. Unproven until a live check: whether Claude Code sends `toolUseResult` to the model on `--resume`; native sessions resume with this shape on every ordinary `--resume`, so the keep is very likely safe, but if the first call after a keep of a file with an image read shows a cache write far above a normal turn, revert the native-shape exemption in a follow-up. Touches `ae_resume_keep.py` and `tests/harnesses/claude_native/test_ae_resume_keep.py` (the native-shape record is kept before and after the cursor; legacy string, list, non-native dict, MCP list, truncated and message-changing records rebuild with the line number logged; a copied launch collapses only the copy; each refusal reason is logged once without transcript text). It sits on the fork branch `analyticendeavors/omnigent@ae/v0.18.0-public`, after `0250`.

`0252` (2026-10-29) lays the slot cap's "slots full" approval card out as a decision. The warn-mode ask was one run-on paragraph with Approve and Reject below it, so on a 390 px phone the buttons fell off the screen. `web/src/lib/aeSlotsFull.ts` parses the server text from `reason_text` (single-space joined, split on its known sentences and row numbers, never on line breaks) into the headline, the holder rows, the park line and the tail lines; it returns null for anything that does not start with the warn headline "Slots full: N of M taken. Run this as the Kth?", so block-mode text and every other ask render as before. `AeSlotsFullBody.tsx` shows the headline, then "Run as overflow" (accept) and "Decline" under it, then the park line, then a folded "Show the N holding slots" toggle that opens the rows and the remaining lines. `ApprovalCard.tsx` uses it in its fallback branch when the phase is `request` and the parser matches (about a dozen lines); the code preview fold stays. No server change: `reason_text` carries a comment pointing at the parser, and `test_slot_cap.py` pins the exact warn text shape. Tested by `aeSlotsFull.test.ts` (real `reason_text` output for 1, 3 and 6 holders, titles with parentheses and sentences, the Plus and pending lines, a Parking Lot link, block-mode and unrelated text), `AeSlotsFullBody.test.tsx` and two cases in `ApprovalCard.test.tsx`. It sits on the fork branch `analyticendeavors/omnigent@ae/v0.18.0-public`, after `0251`.

`0253` (2026-10-29) fixes the review findings on `0252`. A title such as "Deploy (phase) 2. rollout" split its row at the row-number lookalike; the parser now takes the expected row count from the headline ("N of M taken" minus the "P more claimed a slot a moment ago" count) and tries each boundary until the text splits into exactly that many rows, each ending in a real "(elapsed ...)" or "(next: ...)" detail, else returns null so the card renders as before. The detail is the last trailing one of the row, so "Deploy (next: phase 2) (next: finish)" keeps its title. `ApprovalCard.tsx` shows the slots-full body only for the policy named `slot_cap` or `ae_slot_cap` (the name in `config/server.yaml`), and only where the card would show plain Approve and Reject (no external URL, choice buttons, option list or schema form). `AeSlotsFullBody.tsx` hides the holder toggle when no session holds a slot (a pending claim only) and shows the tail lines directly. Known limit: a headline that claims fewer holders than the text lists cannot be told from a title holding a lookalike, so the last row takes the rest. Tested in `aeSlotsFull.test.ts`, `AeSlotsFullBody.test.tsx` and `ApprovalCard.test.tsx`. It sits on the fork branch `analyticendeavors/omnigent@ae/v0.18.0-public`, after `0252`.
`0254` (2026-10-30) marks a Claude Code subagent disconnected when only re-sent items follow its last real activity. A runner restart makes the claude-native forwarder re-send a dead subagent's old items and report it running (`desired_status="running"` on any delivered item); the server dedupes the items but `hold_premature_lull_idle` and `note_claude_subagent_status` then armed the full 60-minute settle (`0112`, `0125`) from that moment, so a subagent killed mid-tool-call kept reading Running for an hour after every restart or deploy (seen live: last record 23:20:59Z, runner re-posted at 23:21:20Z and again at 01:05:50Z, each arming a fresh hour). `omnigent/server/ae_subagent_liveness.py` now measures quiet from the child's newest stored item (`created_at`, one `list_items(limit=1, order="desc")`; the row's `updated_at` only when it has no items), so re-sent duplicates change nothing, and arms the settle for the time left, not a full cap; `note_claude_subagent_status` becomes async for that read (one `await` in `routes_events.py`). A running edge that brings only old items settles at once. The settle writes `last_task_error` with code `runner_disconnected` through `_persist_session_status_error_labels` before publishing idle, so the rail and Agents tab show the existing grey Disconnected state under Finished instead of Done; a real resume's running edge clears those labels as before. A child cached as `waiting` is timed out too (it was skipped and never re-armed), unless it is blocked on a user prompt or approval (see `0255`). The cap reads `OMNIGENT_AE_CLAUDE_SUBAGENT_STALE_AFTER_S` (seconds, default 3600; a non-numeric or negative value is ignored with a warning). Known limit: a live subagent inside one tool call longer than the cap reads Disconnected until its next record arrives. Tested by `tests/server/routes/test_ae_subagent_liveness.py` (re-sent items do not extend the settle, a lull hold keeps the original deadline and settles at once past the cap, the settle labels the child disconnected for running and waiting and a resume clears it, the env override), `tests/server/routes/test_subagent_status.py` (a running edge with old items settles through the route) and `AeRailAgents.test.tsx` (a disconnected subagent lands under Finished with no running count). It sits on the fork branch `analyticendeavors/omnigent@ae/v0.18.0-public`, after `0253`.
`0255` (2026-10-30) keeps the settle added by `0254` from overwriting a resume, and leaves a subagent waiting on a prompt alone. `settle_stale_claude_subagent` awaited (the label write and others) between reading the child's activity and publishing idle, so a real running edge or new item landing in between was overwritten by Disconnected. `ae_subagent_liveness.py` keeps a per-child generation, bumped by every status note and lull hold; the settle captures it before its first await and re-checks it, the cached status and the blocked-on cache after every await, aborts if any changed, and clears the Disconnected labels if it had already written them. A child whose status is `waiting` because it is blocked on a user prompt or approval (an entry in `_session_blocked_on_cache`) is never settled. The startup sweep now reads persisted `waiting` rows as well as `running` ones, so a child a restart left waiting is swept too (still skipped when blocked). `OMNIGENT_AE_CLAUDE_SUBAGENT_STALE_AFTER_S` must now be a finite number >= 0; `inf` and `nan` are ignored with a warning like a negative one. Not changed: a lull from a restarted runner does not re-arm a full cap, and a restart still shows one brief running frame. Tested by `tests/server/routes/test_ae_subagent_liveness.py` (a child with a stored older item settles through the settle decision, a running edge during the label write aborts the settle and leaves no Disconnected label, a child blocked on a prompt is never settled, a persisted waiting row is swept, `inf` and `nan` fall back) and `tests/server/routes/test_subagent_status.py` (a running edge through the events route clears the Disconnected labels). It sits on the fork branch `analyticendeavors/omnigent@ae/v0.18.0-public`, after `0254`.

`0256` (2026-10-29) adds a Child chats part to the rail's Agents card. The model is `web/src/lib/aeRailChildChats.ts` (direct children by `ae.orch`, forks left out, open split from closed, needs-you then working then the rest) and the card part is `web/src/components/aeRail/AeRailChildChats.tsx`: a pinned block per child that waits on you (its question from the session peek, an Answer button and an Open chat link), rows with a role badge, step, last reply or error and a time, and one "N closed" fold whose state is kept in `ae.rail.agents.childClosedOpen`. Answer calls `aeRevealDock("childPrompt")` (`web/src/lib/aeDockReveal.ts`); `AeActionDock.tsx` listens and opens its tray at the child-prompt line, and without that prompt in the open chat's blocks Answer is a link to the child. `AeRailAgents.tsx` renders the part first, counts children in the header summary and hides the empty state while any exist. `AeAgentMeta.tsx` relabels the total line "This chat and its helpers" and adds the child chats' usage on top of the lead's (family children are standalone, so the lead's usage never includes them; a child that is also in the spawn tree is not counted twice). The dock marks each child-prompt line with `data-child`, so `aeRevealDock("childPrompt", childId)` scrolls to that child's own prompt. Archived children come from one shared read (`visibility=archived`, up to 600 rows, kept a minute, read again when a child leaves the open list; the list endpoint cannot filter by label) and fold under "N closed"; a live row beats the archived read, and a muted line says when the read hit its cap or failed. Known limits: the capped note is global, not per chat (the archived read is shared, so any chat with a child chat shows it once the read hits its cap); there is no pull request chip on a row; peeks poll every 15 s, one per working or waiting child, only while the section is open.
`0257` (2026-10-29) keeps a claude-native bridge dir for 7 days after its runner dies, so a cold relaunch after a host restart still finds the forwarder cursor and the frontier record. The host's startup orphan sweep (`native_bridge_common.prune_orphaned_dirs`, called with no `should_prune`) removed the whole dir whenever the relaunch lagged it by a few seconds, and the keep then logged "no forwarder cursor" and rebuilt the transcript. The new `ae_bridge_retention.py` mirrors codex-native's window: a dead-owner dir is pruned only when `owner.pid` and whichever of `transcript_forwarder.json` and `ae_transcript_frontier.json` exist are all older than 7 days; a missing cursor or record does not hold the dir, a stat error keeps it, and a dir with no `owner.pid` or a live owner is untouched as before. `prune_orphaned_dirs` gains an `on_keep` hook, and the claude-native sweep uses it to unlink the six runtime files a re-prep unlinks (`server.json`, `state.json`, `hooks.jsonl`, `observer_hook.stderr`, `tool_relay.json`, `tmux.json`) plus `tool_relay.env`, which holds a token, from a kept dir, so a pane that outlived the restart cannot read a stale server URL. Archiving a session (the PATCH the UI and the auto-archive sweep both send) used to stop the pane and the host runner but never asked the runner to delete the bridge dir; `_archive_stop` now calls the new `ae_archive_cleanup.request_runner_resource_cleanup` (`DELETE /v1/sessions/{id}/resources`, best effort) before it stops the host runner, so an archived chat's dir and attachment cache go at once. `ae_resume_keep.read_context` takes the session id and logs one INFO line at the cold launch saying whether the cursor and the record exist, with sizes and mtimes. An explicit session delete or archive still removes the dir at once. Tested by `tests/harnesses/claude_native/test_ae_bridge_retention.py` (a prepared dir survives the sweep and its re-prep with cursor and record readable, an idle dir is pruned, a recent cursor or record holds it, a missing file counts as expired, no marker and a live or reused pid are untouched, the keep path unlinks exactly the seven runtime files, exactly seven days old is expired and a future mtime keeps the dir, a held cleanup lock skips the dir, an explicit delete removes a kept dir, the log line carries no path) and `tests/server/integration/test_ae_archive_bridge_cleanup.py` (archiving through the server's PATCH against a real runner app deletes the bridge dir and attachment cache; a failing runner cleanup still archives); the two existing sweep tests now age `owner.pid` past the window. It sits on the fork branch `analyticendeavors/omnigent@ae/v0.18.0-public`, after `0256`.

`0258` (2026-10-29) lets a long unbroken string in an AskUserQuestion pop-up wrap instead of running past the card edge. The `fieldset` around the question gets `min-w-0` and the question and option descriptions get `overflow-wrap: anywhere` (`AskUserQuestionForm.tsx`, one regression test in the `ApprovalCard` suite).

`0259` (2026-10-30) lets a long option label in an AskUserQuestion pop-up wrap too: the wrapper around an option label and its description gets `min-w-0` and `overflow-wrap: anywhere` (`AskUserQuestionForm.tsx`, assertions added to the 0258 regression test).

`0260` (2026-10-30) keeps the rail Context card's compact warning on one line. The rail shows a shorter line ("405k tokens, re-read on every reply."), truncates it as a backstop on a narrow rail, and keeps the full sentence as its tooltip; the dock's Compact card keeps the full sentence (`aeCompactSuggestion.ts`, `AeRailContext.tsx`, their tests).

`0261` (2026-10-30) fixes a flaky test, not product code. `test_timeout_kills_the_whole_process_group` probed the grandchild with `os.kill` and then read `/proc/<pid>/stat`; when the process was reaped between the two calls the read raised `FileNotFoundError` (CI runs 41134508422 and 40993283064). A missing `/proc` entry now counts as dead (`tests/harnesses/claude_native/forwarder/test_ae_prompt_suggest.py`).

`0262` (2026-10-30) is the review fix to `0261`: reading `/proc/<pid>/stat` can also raise `ProcessLookupError` when the process is reaped after the open succeeds, so the test catches it with `FileNotFoundError` and treats both as dead (`tests/harnesses/claude_native/forwarder/test_ae_prompt_suggest.py`). A reused pid can only fail the test falsely, never pass it, and is left open.
`0265` (2026-10-30) keeps the rail Usage card in step with a login switch made in the composer. The server answers the card from the runner's launch-time label (`ae.claude_account`), which outranks the stored pick and is written only after the terminal relaunches, so the single re-read right after the switch still saw the old login and the next one came with the 60 s refresh. `aeRefreshChatAccountSoon` (`aeClaudeAccount.ts`) re-reads the chat's Usage numbers again at a few delays (`0266` fixes the schedule), and `useAeSwitchClaudeAccount` and the switch-family and move-all dialogs use it. Tests in `aeClaudeAccount.test.ts`.

`0266` (2026-10-30) fixes the review findings on `0265`. The re-reads now live in a per-chat schedule in `aeClaudeAccount.ts` (a repeat call for the same chat replaces the old one), not in the hook's effect: the composer's account menu unmounts when it closes, which cancelled the re-reads and left the original bug in place. They run only after a switch that went through (a refused or failed switch still re-reads once, straight away), at 2, 5, 12, 30 and 60 s, the 60 s tail covering a slow relaunch. New tests in `useAeSwitchClaudeAccount.test.tsx` (success, rejection, unmount, repeat, two chats) and `AeSwitchFamilyDialog.test.tsx` (a failed switch schedules none); the hook and move-all suites join the `web-test` recipe.

`0267` (2026-10-30) is tests only, no behavior change, for `0265` and `0266`: a successful switch through the switch-family dialog re-reads the chat and each moved child on the 2, 5, 12, 30 and 60 s schedule; the move-all dialog schedules it per moved chat on success and none on failure; the action dock and the composer's account menu schedule it for their own chat; and a real `useQuery` on the card's `["ae-limits", id, null]` key refetches on the immediate re-read and at each delay (`aeClaudeAccount.refetch.test.tsx`).

`0272` (2026-10-31) asks whether to pin a family's lead alone or with its whole family, and keeps the tree in Pinned. Pinning or unpinning a session that leads a family (and has open sessions to pin, or pinned ones to unpin) opens a dialog, `web/src/shell/AePinFamilyChoice.tsx` (one host, mounted in `AppShell.tsx`; Radix dialog, so focus is trapped and returned and Escape cancels): "Pin only the parent, or the parent and its whole family?" with Pin only the parent, Pin the whole family and Cancel, and the same for unpinning. The question is a promise from `web/src/lib/aePinFamilyChoice.ts`, which both call sites reach through the `0188` cascade (`aePinFamily.ts`); the family is read before the dialog, and a lead with no family or nothing to bring along skips it. The setting in `lib/aePinFamily.ts` now has three values in the same `omnigent:ae-pin-family` key: `ask` (the new default), `family` and `parent`; a stored `on` reads as `family` and `off` as `ask`. When asking, a failed family read falls back to the single pin or unpin, so the default never blocks a pin. `AePinFamilySetting.tsx` has three cards and the hints are rewritten. In Pinned, `aePinnedTree` (`lib/aeFamilyTree.ts`, built on `aeFamilyTree`) draws each family whose lead is pinned as the lead with its pinned open sessions under it, at the lead's pin slot whatever the children's own pin values; a session pinned without its lead, a reference session and a lead with nothing pinned under it stay flat rows. `Sidebar.tsx` gives the Pinned section its own `AeFamilyContext` and `AeFamilyTreeSlot` marks its rows as tree rows (`AE_PINNED_SECTION`). Drag-to-reorder works on the lead and flat rows only (`pinOrderWrites` runs over `top`), so dragging a lead moves its family, and a child is neither draggable nor a drop target. The lead's chevron folds its pinned sessions and shares the fold Grouping > Family keeps. A family with every session pinned leaves Families on its own, since Families already skips pinned rows. `families` is now read whenever something is pinned, so Pinned can group them. Tested by `aePinFamily.test.ts`, `AePinFamilyChoice.test.tsx` (now in the `web-test` list), `Sidebar.aePinnedFamilies.test.tsx`, `aeFamilyTree.test.ts` and `AeChatSettingsSection.test.tsx`; `HeaderConversationMenu.test.tsx` and `Sidebar.rowActions.test.tsx` now wait a tick for the pin, which follows the family read. It sits on the fork branch `analyticendeavors/omnigent@ae/pin-family-dialog`, after `0271`.

`0273` (2026-10-31) fixes the review findings on `0272`. A drag now asks like the pin button: dropping an unpinned lead on a pinned row, and dragging a pinned lead into a project or to Chats, go through `aeTogglePinFamily` (`Sidebar.tsx` `familyPin`), and a family pinned by a drop takes the new `place` option, which writes the lead at the drop value and its sessions at values between it and the next top-level row (`aeKidPinValues`, `aeNextPinValue` in the new `web/src/lib/aePinnedOrder.ts`). Each click takes a sequence number and a family read that is not the newest click's is dropped, so two leads clicked in a row cannot show the older one's question. Reordering a pinned family goes through `aePinWritesWithKids`, which rewrites a lead's pinned sessions (now returned by `aePinnedTree` as `kids`) to sit right after the lead and below the next top-level row, in the plain move and in the renumber branch. The pin spots are counted before the dialog opens; a family that does not fit shows "Needs N pin spots, M free" and a disabled family button, while Pin only the parent stays enabled. The dialog draws the last question while Radix closes it (kept in an effect, since a state update during render stopped the store from re-rendering the host). A pinned family session is fixed through its own `PinFixedContext`, which no longer depends on `PinOrderContext`. Tested by `aePinnedOrder.test.ts`, and new cases in `aePinFamily.test.ts`, `AePinFamilyChoice.test.tsx` and `Sidebar.aePinnedFamilies.test.tsx`. It sits on the fork branch `analyticendeavors/omnigent@ae/pin-family-dialog`, after `0272`.

`0274` (2026-10-31) fixes two follow-ups to `0273`. Dragging a pinned lead into a project, or to Chats, filed the session before the family dialog opened, so Cancel left it pinned but filed. The filing now runs inside the cascade (`web/src/shell/aePinFamily.ts` takes `onFamily`, run just before a whole-family unpin, and `alone` for the parent-only and no-family cases), in the project-drop and the ungroup branches of `Sidebar.tsx`; Cancel does neither the move nor the unpin. A family unpin started by a drop passes `quiet`, which skips the Undo pill, as the single unpin does there, since re-pinning would leave the session filed. The dialog's blocked reason reads "Needs 1 pin spot" in the singular. Tested by new cases in `aePinFamily.test.ts` (the cascade level; the drop branches themselves have no Sidebar test). It sits on the fork branch `analyticendeavors/omnigent@ae/pin-family-dialog`, after `0273`.

`0275` (2026-10-31) fixes a flaky web test, `Sidebar.aePinnedFamilies.test.tsx` "folds a pinned lead's sessions away from its chevron", which failed once on a docs-only PR (`expected [lead, kid] to deeply equal [lead, solo]`). It runs right after the drag test, and dnd-kit keeps a document click guard for 50 ms after a drag ends, so under CI load the chevron click was swallowed and nothing folded. The `drag` helper now waits that window out (60 ms inside `act`). Test only, no product change; 11 of 72 looped runs under CPU load failed before, 0 of 72 after. It sits on the fork branch `analyticendeavors/omnigent@ae/pinned-fold-flake`, after `0274`.

`0276` (2026-11-01) adds a conditional security reviewer to roles presets. A reviewer slot (Claude or another agent) may carry `when: "risky"` and `focus: "security"`; the shape and the rule that Reviewer 1 never runs conditionally live in `packages/ae_omni_policies/src/ae_omni_policies/role_prefs.py`, and every starter now ends with one (Opus high, or Sonnet medium on Save tokens). The lead notice (`omnigent/inner/ae_reviewers.py`) lists such a slot in its numbered position as security only, with the explicit trigger list (authentication or OAuth, secrets or key vaults, MCP servers, HTTP endpoints or Workers, parsing of outside input, permissions or policies, anything bound for the public repo) and a brief from the security-audit skill's focused-review mode, and says to skip it, say so and merge the rest as usual when the diff is not risky; slots without the fields render byte for byte as before. The Reviewer rows in Settings > Roles (`AeReviewerRows.tsx`, `aeReviewers.ts`) gain a runs select (not on Reviewer 1) and a focus select, each with a hint in `aeSettingHints.ts`. Tested by new cases in `test_ae_roles.py`, `aeReviewers.test.ts`, `aeSettingHints.test.ts` and `AeReviewerRows.test.tsx`. It sits on the fork branch `analyticendeavors/omnigent@ae/security-reviewer-slot`, after `0275`.

`0277` (2026-11-01) turns the security reviewer slot of `0276` into reviewer personas, and removes the slot's `when` and `focus` fields, which never shipped. A reviewer slot names a persona by id (`persona`); a persona (`packages/ae_omni_policies/src/ae_omni_policies/personas.py`) is a name, a purpose, an optional model and effort, a `when` of `always` or `risky`, an optional trigger and up to 1000 characters of instructions. Five are built in, read-only and sent as `builtin_personas`; a user's own (at most 20) sit in `personas` in the saved roles. The slot's own model and effort override the persona's, a persona's model applies to Claude slots only, reviewer 1 cannot use a risky persona, and a persona that no longer exists reads as a plain reviewer with a note. The lead notice (`omnigent/inner/ae_reviewers.py`) puts the persona's name, purpose and trigger on the slot's line and lists the instructions of only the personas the preset uses, each line quoted with `> ` so it cannot pass for a notice line; `ae_roles.py` changes by eight lines (the lookup and three pass-throughs). Settings > Roles (`AePersonasSection.tsx`, `aePersonas.ts`, `AeReviewerRows.tsx`) gains a Personas section and a persona select on each reviewer, each field with a hint in `aeSettingHints.ts`. Tested by new cases in `test_ae_roles.py`, `aePersonas.test.ts`, `aeReviewers.test.ts`, `aeSettingHints.test.ts`, `AeReviewerRows.test.tsx` and `AePersonasSection.test.tsx`. It sits on the fork branch `analyticendeavors/omnigent@ae/security-reviewer-slot`, after `0276`.

`0278` (2026-11-01) fixes the review round 1 findings on the reviewer personas of `0277`. Fork side, `omnigent/inner/ae_reviewers.py`: the lead-picks line carries a risky persona's trigger; quoted instructions keep indentation and blank lines (a blank line is a lone `>`); a persona's name, purpose and trigger are quoted and stripped of bidi-override, zero-width and other invisible characters. Web: `AeSessionPresetRow.tsx` passes the persona catalog to the reviewer rows; `AeReviewerRows.tsx` drops a risky persona from the reviewer that moves into slot 1 when reviewer 1 is removed (with a status note) and ties the missing-persona note to its select; `aePersonas.ts` gains `aeRetirePersona` (deleting a persona writes its model and effort into the slots that named it, in saved presets and unsaved drafts, so no preset is left invalid), `aeBadCharacter` (a tab is allowed in instructions; every refused character is named) and a drafts-aware `aePersonaUsers`, and `aeParsePersonas` skips one malformed entry instead of dropping the list; `AePersonasSection.tsx` and `AeRolesSettingsSection.tsx` carry the delete flow, the visible cap note and the live problems region. The out-of-tree side (`personas.py`, `role_prefs.py`, `spawn_role.py`, `router.py`, `preset_suggestions.py`) turns a save that fails only against the stored personas into a 422 and keeps the spawn's default effort (medium) equal to the notice's. Tested by new cases in `test_ae_roles.py`, `aePersonas.test.ts`, `AeReviewerRows.test.tsx`, `AePersonasSection.test.tsx`, `AeRolesSettingsSection.test.tsx` and the new `AeSessionPresetRow.test.tsx`. It sits on the fork branch `analyticendeavors/omnigent@ae/security-reviewer-slot`, after `0277`.

`0279` (2026-11-01) lets a queued Compact run while background shells are still running. The plan of `0268` to `0271` (`web/src/lib/aeCompactPlan.ts`) advanced only when `sessionStatus` was `idle` and no background shell was counted, but the server reports a turn that ends with a shell still running as `idle` with a shell count that stays sticky until the next Stop hook, so a lead chat with a CI wait or watcher running kept its Compact queued forever. `safeNow()` no longer reads `backgroundTaskCount` or `backgroundTasks`, and accepts `waiting` like `idle` for parity with `maybeFlushQueuedHead` in `chatStore.ts`: shells outlive turns, survive `/compact`, and the TUI accepts `/compact` while they run. A streaming turn, any other session status and a queued message for the chat still hold the plan back. In `aeCompactPlan.test.ts` the rows that pinned the old rule now assert safe points, and a regression test drives `handleSessionEvent` through a claude-native turn end with a shell still running to the prepare message and the compact. It sits on the fork branch `analyticendeavors/omnigent@ae/compact-safe-point`, after `0278`.

`0280` (2026-11-01) fixes the review findings on `0279`. With shells no longer holding a plan back, an unrelated turn (a shell's task notification, a scheduled prompt, a sub-agent hand-back) that ran while the prepare message was still in flight or buffered by the runner counted as the prepare turn, and the plan compacted before the notes were saved. The prepare turn is now the session running while this plan's prepare message is in the transcript (its committed `user_message` block, which lands on `session_input_consumed`); a prepare message already there at send time, an earlier compact's, is skipped by object and server item id. Failure is judged only on the blocks after that message, and the send-time snapshot fallback is gone. Any `running` edge still keeps the 30 s start timer from failing the plan, since the prepare message may wait behind another turn; the 15 minute limit ends a plan whose message never lands. The reducer-driven tests now end turns as `idle` with a shell count, which is what the server sends on this pin (it rewrites a non-codex `waiting` with shells to `idle`), with one `waiting` case kept for SDK orchestrators and codex-native children, plus tests for a turn that runs before the prepare message lands, a prepare message left from an earlier compact, and one that never lands. The comments and the `0279` entries no longer say claude-native turns end as `waiting`.

`0281` (2026-11-01) fixes the fix-check findings on `0280`. A `user_message` block without `content` made `isPrepareMessage` throw inside `advance()` after the phase was set to preparing but before any timer was armed, which left a plan stuck and made the web test run exit 1 ("still sees a failure when the transcript is replaced by a shorter one mid-turn" had passed vacuously). A block with no content is now simply not a prepare message, both timers are armed before anything else in the prepare step, and the quiet timer catches a rejected `advance()` and fails the plan with a toast. The anchor must also follow the newest block at send time (matched by object or by server item id, so a rehydrate keeps it), so an older compact's prepare message loaded by scrolling back is never taken for this plan's. And a prepare message that lands only after its own turn's idle edge (a late consumed event or snapshot merge) counts once a turn ran and a completed `response_end` follows it, instead of waiting out the 15 minute limit. New tests cover a contentless user message, the scrolled-back prepare message, the late landing, and a prepare message landing while its turn already runs. It sits on the same fork branch, after `0280`.

`0282` (2026-11-01) restyles the reviewer slots and the personas list on Settings > Roles (mockup option A, picked by the owner). Web only, no data, validation or save change. `AeReviewerRows.tsx`: every slot is a grid with a header line (number badge, persona picker, "when" chip, remove button) and the model and effort under it on a narrow container and on the same line from the `@lg/roles` breakpoint; the persona picker is the model picker's `AeFoldPicker` (new optional `describedBy`), with No persona on top, Built-in and Yours groups, and a risky persona on reviewer 1 as a disabled row noted "runs only if risky"; a slot whose model comes from its persona says "from persona" (a caption under the row between `@lg/roles` and `@3xl/roles`, where the model name needs the room); the missing-persona and promotion notes sit under the header; the full list reads "3 of 3 reviewers." with the remove-one hint in its title. The "reviewer 1 always runs" sentence moved into the `reviewer.persona` tip (`aeSettingHints.ts`), shown once beside the Reviewers label. `AePersonasSection.tsx`: model and when are chips and Duplicate is an icon button below the `@lg/personas` breakpoint. The shared chip classes are the new `web/src/lib/aeWhenChip.ts`. Tested by updated cases in `AeReviewerRows.test.tsx`, `AePersonasSection.test.tsx` and `aeSettingHints.test.ts`. It sits on the fork branch `analyticendeavors/omnigent@ae/persona-ui-polish`, after `0281`.

`0283` (2026-11-01) fixes the review round 1 findings on `0282`. `AeReviewerRows.tsx`: the slot grid is placed with explicit rows and columns instead of `order-*`, and Remove is last in the DOM, so focus order equals visual order (narrow: Remove sits beside the effort bar); the one-line layout starts at a `@[40rem]/roles` container instead of `@lg/roles`; the full-list footer reads "3 of 3 reviewers. Remove one to add another." as visible text; "from persona" is in flow beside the model picker on a narrow row and a caption under it on a wide one; the missing-persona note is `text-amber-700` in the light theme. `aeWhenChip.ts`: amber-800 and teal-800 chip text in the light theme. `AeFoldPicker.tsx`: the trigger's `title` is the full current label. `aeSettingHints.ts`: the `reviewer.persona` tip is removed and its sentence joins `roles.reviewer` (which drops the Codex-skipped sentence to stay within the 140 character limit). Tested by new cases (Tab order, the persona tooltip) and updated hint and footer cases in `AeReviewerRows.test.tsx` and `aeSettingHints.test.ts`. It sits on the same fork branch, after `0282`.

`0284` (2026-11-01) fixes the fix-check findings on `0283`. `AeReviewerRows.tsx`: "from persona" is a caption row under the model picker at every width (it ran past the row's edge when beside the picker); the grid rows are computed per slot (`modelRow`, `captionRow`, `effortRow`, `extrasRow`) so no empty row adds a row gap; the missing-persona note sits right after the persona picker in the DOM. Tested by the updated caption case and a new page-order case in `AeReviewerRows.test.tsx`. It sits on the same fork branch, after `0283`.

`0285` (2026-11-01) keeps queued notes through a page reload. A message sent while the chat is busy waits in `queuedMessages` in `chatStore.ts` (an in-memory, app-global array) until the turn ends, so a reload, a phone tab discard, the chunk-error auto-reload (`chunkLoadRecovery.ts`) or the `AeReloadNotice` reload during a long turn lost it silently; one went this way on 2026-11-01 during a 28-minute turn. New `web/src/lib/aeQueuePersist.ts` subscribes to the store and writes the queue synchronously to sessionStorage (`omnigent:ae-queued-messages:v1`) on every `queuedMessages` change: every `QueuedMessage` field but `files` (mapped to `fileNames`), plus a `firstSeenAt` stamped once per stable id, skipping `temp:` conversations, and past 50 notes new ones stay in memory only while the stored ones stay (one `console.warn`). It restores once per page: storage is read before the write subscription exists and every write keeps those entries until the restore ends, so a second reload in that window cannot wipe them. Ownership is a Web Lock named after a per-tab id kept in sessionStorage (`navigator.locks`, as `streamSlots.ts` uses it), held for the page's lifetime: a reload waits up to 1 s for the dying page to free it; a duplicated tab that finds it held takes a fresh id, restores nothing, clears its own copy and shows a toast (changed in 0286: they come back waiting for Retry); without `navigator.locks` every entry comes back as `requiresRetry`. Owned entries are re-keyed `q_ae_<stableId>`, keep their stored order and go ahead of anything already queued (deduped by stable id). A text-only entry under 60 minutes old that was not already `requiresRetry` flushes through the existing paths only (`maybeFlushQueuedHead` from ChatPage's level-triggered effect, `flushBackgroundQueues`); every other entry comes back `requiresRetry`, with one toast naming why, and one `console.info` line counts each restore. A document written for another signed-in user (`/v1/me`) is dropped. `QueueFlushProvider.tsx` installs it in one effect, which covers `main.tsx` and `embed.tsx`; `aeQueuePersist.test.ts` stubs `navigator.locks` and drives the real store. Not covered: a note the flush already dequeued is lost if the page dies before its POST leaves, attachments are not kept, a closed tab never reopened loses its notes, nothing crosses devices, and a restored note held back as `requiresRetry` blocks later notes in that chat until Retry or remove (the existing behavior of a `requiresRetry` head). It sits on the fork branch `analyticendeavors/omnigent@ae/queue-persist`, after `0284`.

`0286` (2026-11-01) fixes the review findings on `0285`. Split view (`AeSplitPage.tsx`) runs each pane as a same-origin `<iframe>` in one tab, and those frames share one sessionStorage, so every pane wrote the same document and tab id: panes overwrote each other's notes, and a pane reload found the lock held by a sibling and deleted every pane's notes with a false "other tab" toast. When `isAeSplitPane()` is true, the storage key and the tab-id key (and so the lock name) get `:<window.name>`, the `ae-split-pane-<key>` name `AeSplitPage` gives the frame, which survives a reload inside it; the `/split` parent keeps the plain keys. Ownership is now per entry: each entry stores the `userId` it was queued under (`getCurrentUserId()` of that page, null when not known yet) and the document-level `userId` is gone. At restore an entry of the verified current user is owned, an entry of another user is dropped (counted as `otherUser` in the `console.info` line), an entry with a user while the current identity cannot be verified is carried untouched through every write and never restored, and an entry with no user while the current user is known comes back `requiresRetry`; both unknown restores under the normal rules. A restored entry keeps its stored owner on every write, so nothing is relabelled. Attachment names of restored entries are kept in module memory by stable id and merged back in `toStored()`, so they and the attachment reason survive a second reload. `holdTabLock` now reports another tab only when its own wait timed out (an `AbortError` after its controller aborted); any other lock error takes the no-Web-Locks path. A tab whose lock another tab holds no longer deletes the entries: they come back `requiresRetry` with a toast that is true either way ("may also be waiting in a tab this one was copied from; use Retry only for ones that never arrived"). `firstSeen` drops the keys of notes that left the queue. Two residuals added: a note typed during the restore window (up to about 1 s) can POST ahead of older restored notes, and a restored note whose conversation is off screen with no idle row in the sidebar cache stays queued and unseen, as the in-memory queue already did. Two more stay open: after a `/split` page reload the pane frame names restart at 0, so a note queued in a pane that was later switched to another session can be adopted by a later pane with that name, where it auto-sends to its own conversation through `flushBackgroundQueues` (no double send) but never shows in that pane's strip; and a note queued before the signed-in user was known comes back as `requiresRetry` to whoever signs in next in that tab, so its text is visible to them. New tests cover two panes and a pane reload, another user's entry, a delayed identity with a note queued meanwhile, a second reload during that wait, an unverifiable identity, identity unknown both ways, two reloads with attachments and a lock error. It sits on the same fork branch, after `0285`.

`0287` (2026-11-01) fixes the fix-check findings on `0286`. Entries carried because the current identity could not be verified were held with no toast (only the `console.info` line said `carried=N`), and the restore awaited `resolveIdentity()` with no cap, so a `/v1/me` call that hung right after a deploy held them silently for the page's life, and retyping them meant a later reload sent both. `currentIdentity()` now races the probe against `AE_QUEUE_IDENTITY_WAIT_MS` (10 s) and treats a timeout as unverifiable, and when any entries are carried one toast says "N queued notes from before the reload are waiting until your sign-in is confirmed. Reload the page to bring them back; don't retype them." It counts only the carried entries. New tests cover a hanging probe hitting the cap, a failed probe with stored owned entries, and the count. It sits on the same fork branch, after `0286`.

`0288` (2026-11-02) pins a scheduled task to one Claude account. Every fired session signed in with the host-wide active account (`~/.omnigent/claude-accounts.json` `active`), so the Weekly design rulebook sync, which publishes to a claude.ai artifact only the main account owns, ran on AE Backup on 2026-11-02 and failed its artifact check. New `omnigent/server/scheduled/task_account.py` keeps the pin in its own table, `ae_scheduled_task_account` (created on first use, like `task_project.py`, so no Alembic revision): no row means no pin and the fire path is unchanged, and `""` is a real pin, the default login. `fire.py` `_create_session` calls `pin_fired_session`, which writes `omnigent.claude_native.account`, the label a fork's account pick already sets and the runner already reads at Claude launch (`locked_launch_account`). A pinned account the host lacks fails the run at launch with "The selected Claude account is unavailable on this host."; it never falls back to another account. `routes/scheduled_tasks.py` takes `claude_account` on create and update (null on update clears it, `max_length=64`) and returns it from list, get and the writes; `validate_account` rejects a name the task's host does not report, only when that host is pinned and connected (shared `shared:` accounts held by the server always pass; an offline or unpinned host skips the check and the fire-time error covers it). `ScheduledTask` gains `claude_account`; `sys_scheduled_task_create` and `sys_scheduled_task_update` gain the parameter (and `tool_dispatch.py` forwards it). Web: `AeTaskClaudeAccountField.tsx` on the automation dialog ("Follow the active account", the host's logins, the server's shared accounts; hidden for sandbox runs), its constants and wire mapping in `web/src/lib/aeTaskClaudeAccount.ts`, and `claudeAccount` in `scheduledTasksApi.ts`. Not covered: a task whose agent uses provider credentials is not rejected at save, so its run fails at launch ("Claude account selection conflicts with provider authentication."). Tested by `tests/server/scheduled/test_task_account.py`, new cases in `test_scheduled_tasks_routes.py` and `AeTaskClaudeAccountField.test.tsx` (the dialog test's `useHosts` mock gains `useDetectedCredentials`). It sits on the fork branch `analyticendeavors/omnigent@ae/scheduled-task-account-pin`, after `0287`.

`0289` (2026-11-02) fixes the review findings on `0288` (Sonnet, Opus security and Codex reviewers). `routes/scheduled_tasks.py`: the update route settles the pin after the host's ownership check and before the agent copy is bound (`_settle_account`), so a PATCH naming another user's `host_id` with a `claude_account` no longer makes the server ask that host which accounts it holds; a pin is dropped when the task moves to a managed sandbox or to another agent unless the request sets one, is re-checked when the host changes, and a managed-sandbox task cannot be pinned (400, create and update); a create whose pin write fails deletes the task rather than leave one that fires on the active account. `task_account.py`: `validate_agent_supports_account` rejects a pin on an agent that is not claude-native, since only that harness reads the label (a Claude SDK task ran on the active account while showing a pin); it skips when the harness cannot be resolved, like the permission-mode gate. `MAX_ACCOUNT_LENGTH` is 80 for the request fields and the column (`shared:` plus a 64-character name is 71). The update tool's `claude_account` accepts null. `AeTaskClaudeAccountField.tsx` shows "Default login (not listed)" instead of a blank trigger for a default-login pin the host does not list. Tested by new cases in `test_task_account.py`, `test_scheduled_tasks_routes.py` and `AeTaskClaudeAccountField.test.tsx`. Same fork branch, after `0288`.

`0290` (2026-11-03) shows the Needs you count on the Admin Center's sidebar row. A pill on the row: the urgent count in red when anything is urgent, else the review count in neutral, `N ?` when a source could not be read, a lone `?` when the route itself fails, and nothing at zero, with an `aria-label` that spells out the split and what is unreadable. New `web/src/lib/aeAttention.ts` (react-query on `GET /v1/ae/attention/summary`, every 60 s while the tab is visible and on focus, plus the pure `aeAttentionView` that decides the pill) and `web/src/components/AeAttentionBadge.tsx` (the pill, and a compact filled dot or hollow ring for a narrow rail). The only upstream edit is three lines in `web/src/extensions/ExtensionPrimaryNavigation.tsx`: it passes the badge as `PrimaryNavLink`'s `trailing` for the nav id `analyticendeavors.parking-lot.fabric-nav` (the constant `AE_ATTENTION_NAV_ID`, which must match `FABRIC_NAV_ID` in `plugin.py`). The red pill's text is white on the light theme and the theme's `background` colour on the dark theme's lighter red, because white on it is under AA contrast. A sync that reworks `PrimaryNavLink`'s `trailing` slot is where it conflicts. Tested by `aeAttention.test.ts`, `AeAttentionBadge.test.tsx` and `ExtensionPrimaryNavigation.attention.test.tsx` (all in the `web-test` list). The server half is `ae_omni_policies/attention.py`, not a patch. It sits on the fork branch `analyticendeavors/omnigent@ae/admin-needs-you`, after `0289`.

`0291` (2026-11-03) fixes the review findings on `0290`'s badge. `useAeAttention` renders the lone `?` on any query error: react-query keeps the last data through a failed refetch, so the old count would have read as current through an outage (`aeAttentionView(isError ? null : data, isError)`). The neutral pill gains `ring-1 ring-border`, because it paints the same `--sidebar-active` wash as the active row and vanished there. Both edits are in files `0290` created, so it cannot conflict with a sync. Tested by a new case in `AeAttentionBadge.test.tsx` (a good read, a failed refetch, a recovery). Same fork branch, after `0290`.

`0292` (2026-11-06) runs the queued Compact on the server. The queued Compact (`0268` onward) lived in the open page, so leaving the chat cancelled it and a long silent think read as a turn end. The server needs the claude-native Stop hook's `turn_completed` idle to know a turn really ended, and it never stored that flag, so the patch adds `omnigent/server/ae_turn_edges.py`: a process-local registry (shaped like `item_observers.py`) that hands every `_publish_status` call, every interrupt and the completed idle to observers, each run inline and fenced. The hooks are one line each: two in `_sessions/helpers.py` (`_publish_status`, before its sticky-failed return, and `_publish_interrupted`) and two in `routes_events.py` (after the `external_session_status` publish, only for an `idle` carrying `turn_completed is True`, and in the stop-session branch). The web side becomes a thin client of the new `/v1/ae/sessions/{id}/compact` routes: `aeCompactPlan.ts` drops the chat-store driver and its timers for a poller, and `AeCompactButton.tsx` drops the open-chat check and the page-side snooze. The driver itself, the routes and the state file are out of tree (`ae_omni_policies/compact_queue.py`, `router.py`). A sync that reworks `_publish_status`'s head or the `external_session_status` branch is where it conflicts. Tested by `tests/server/test_ae_turn_edges.py` (in `upstream-smoke`), a rewritten `aeCompactPlan.test.ts`, and the caller tests in `AeActionDock.test.tsx` and `AeRailContext.test.tsx`. Fork branch `analyticendeavors/omnigent@ae/queued-compact-server`, after `0291`.

`0293` (2026-11-06) fixes a review finding on `0292`'s page side. `aeCompactPlan.ts` marked a stored failure as toasted before `POST .../compact/seen` had succeeded and never retried it, so a reload after a failed `/seen` toasted the same failure again. It now remembers toasted failure ids in `localStorage` (the key `ae.compact.toasted`, the last 20, every read and write in `try`/`catch` so the page works without it), and the poll stays on while the server still holds a failure for the chat, retrying `/seen` on each poll until the server has none. Both edits are in a file `0292` rewrote, so it cannot conflict with a sync. Tested by a new case in `aeCompactPlan.test.ts` (a failing `/seen`, a remount, no second toast, the retry). Same fork branch, after `0292`.

`0297` (2026-11-06) lets the Social card open two more links. The host opens only allowlisted URLs (`web/src/lib/aeExternalUrls.ts`, read by `navigation.openExternal` in `useExtensionHostServices.ts`), so the card's Open buttons fell back to "paste it yourself". The file gains two exact shapes: LinkedIn's share box, `https://www.linkedin.com/feed/?shareActive=true`, optionally followed by a single `&text=` parameter (percent-encoded the way `encodeURIComponent` writes it with the apostrophe as `%27`, decoding to valid text of at most 3,000 characters), and one channel's Posts tab, `https://www.youtube.com/channel/UC<22 characters>/posts`. Both use a strict regex and the `new URL(url).href === url` round trip, with no userinfo, port, fragment or other parameter; the header comment says why that is safe (the LinkedIn link only pre-fills the composer, and Reid still presses Post). One import list and one `&&` clause in `useExtensionHostServices.ts` call the two predicates, so a sync that reworks the `openExternal` condition is where it conflicts. Tested next to the file (`aeExternalUrls.test.ts`) and in `useExtensionHostServices.aeGithub.test.tsx`. Fork branch `analyticendeavors/omnigent@ae/social-popout-links-v2`, after `0296`.

`0300` (2026-11-07) sends `navigation.openPage` params only when the extension passes them. The SDK posted `{ pageId, params }` with `params: undefined` for `openPage(id)`, and the host's `isPayloadWithinBudget` rejects any undefined value and drops the message without replying, so the call always timed out after 10 s ("Host method navigation.openPage timed out"). That is why the Admin Center's "N chats waiting on you" link never opened the Dashboard. `sdks/web-extension/src/index.ts` now builds `{ pageId }` when params is undefined and `{ pageId, params }` otherwise, the way `server.request` already leaves out an absent body. Tested in `web/src/extensions/sdkNavigation.test.ts` (no `params` key without params; params still sent when given). One changed expression, so only a sync that reworks `openPage` conflicts. Fork branch `analyticendeavors/omnigent@fix/needs-you-openpage`, after `0299`.

`0301` (2026-11-07) fixes the lint findings on `0300`'s test. oxlint (`--deny-warnings`) forbids `Array<T>`, so `web/src/extensions/sdkNavigation.test.ts` uses `Record<string, unknown>[]` in two places. Tests only, no product change. Fork branch `analyticendeavors/omnigent@fix/needs-you-openpage`, after `0300`.

`0302` (2026-11-07) makes the SDK's `ExtensionApiError` plain TypeScript. Web's `tsc -b` runs with `erasableSyntaxOnly`, which rejects the constructor parameter property `readonly code: string`; `0300`'s test imports the SDK's `index.ts`, which pulled it into that program (`sdkSessions.test.ts` imports only `sessions.ts`, so it never hit this). `code` is now a class field assigned in the constructor, with the same runtime behavior. Fork branch `analyticendeavors/omnigent@fix/needs-you-openpage`, after `0301`.

`0303` (2026-11-07) adds `navigation.share`, the host service that opens the device's share sheet with text and one image. The Social card's Open button on an iPhone Home Screen app opened LinkedIn in Safari's in-app view, which iOS never hands to the LinkedIn app, so a post could not be started in the app. The sandboxed frame cannot call `navigator.share` itself (and its sandbox and CSP stay as they are), so the host does it from the same tap, the way `navigation.openExternal` calls `window.open`. New `web/src/extensions/services/aeShare.ts` takes `{text, title, files}` (text at most 3,000 code points, title 200, at most one jpeg or png File or Blob of 5 MB); when `navigator.canShare({files})` is false it shares the text only and answers `{shared: true, files_dropped: true}`. Failures are `ShareUnavailable` (no `navigator.share`), `ShareCancelled` (an AbortError) and `ShareFailed`. `registry.ts` gives it the `navigation` permission, `useExtensionHostServices.ts` gains a five-line method, and `sdks/web-extension/src/index.ts` types `context.navigation.share`. The RPC budget walk refuses a Blob and any message over 64 KB, so `rpc/validation.ts` takes one Blob out of a `navigation.share` request's `files` before the walk (a second file, a non-Blob and a Blob on any other method are still refused, and the rest of the request keeps the budget). A sync that reworks `isExtensionInboundMessage` or the host-service method table is where it conflicts. Tested by `useExtensionHostServices.aeShare.test.tsx` (in the `src/extensions/services` entry of `web-test`) and `rpc/validation.aeShare.test.ts` (added to the `web-test` list). Fork branch `analyticendeavors/omnigent@ae/social-share-sheet-v2`, after `0302`.

`0304` (2026-11-07) fixes the review findings on `0303`. (1) Every host call timed out at 10 s (`REQUEST_TIMEOUT_MS` in `ExtensionViewHost.tsx` and the SDK's own timer), but `navigation.share` stays pending while the sheet is open, so a share that took longer ended as a timeout though it went through; both sides now give `navigation.share` 10 minutes. (2) `navigation.share({probe: true})` answers `{available}` and shares nothing, so the card can choose the sheet or a link inside the tap instead of falling back after a failed share. (3) `rpc/validation.ts` now rejects a share Blob over 5 MB or of a type other than image/jpeg or image/png, and `aeShare.ts` always wraps it in a new File named `image.jpg` or `image.png`, so an extension cannot choose the file name. Tested by new cases in `useExtensionHostServices.aeShare.test.tsx`, `rpc/validation.aeShare.test.ts` and `ExtensionViewHost.test.tsx` (a share is not timed out at 10 s and is at 10 minutes). Fork branch `analyticendeavors/omnigent@ae/social-share-sheet-v2`, after `0303`.

`0305` (2026-11-07) types the probe overload of `context.navigation.share` in the extension SDK (`sdks/web-extension/src/index.ts`): the implementation returns `request<never>` because one method answers two typed shapes. A type-only fix to the file `0303` edited, so it cannot conflict with a sync. Same fork branch, after `0304`.

`0306` (2026-11-07) renames the `navigator.share` stand-in parameter in `useExtensionHostServices.aeShare.test.tsx` from `share` to `shareFn`, because CI's `oxlint --deny-warnings` flagged it under no-shadow. Test file only. Same fork branch, after `0305`.

`0307` (2026-11-07) makes the Compact card show the chat's latest context reading. The card took its number from `ae.handoff_at`, which the server sweep writes once when the chat first crosses the threshold and never updates, so a chat that kept growing still read "307k tokens" while the context popover said 726k. `aeCompactSuggestion()` in `web/src/lib/aeCompactSuggestion.ts` now prefers `omnigent.last_context_tokens` and falls back to `ae.handoff_at`, then to 0; the server still uses `ae.handoff_at` as the snooze base. Tested by `aeCompactSuggestion.test.ts` (the live label wins; the fallback applies when it is missing or "0"). Fork branch `analyticendeavors/omnigent@ae/compact-card-live-tokens`, after `0306`.

`0308` (2026-11-07) fixes the review findings on `0307`: a new case in `aeCompactSuggestion.test.ts` where the live context label is not a number ("abc") and the card falls back to `ae.handoff_at`. Test file only; the parser is unchanged because the server writes both labels as integer strings. Same fork branch, after `0307`.

`0311` (2026-11-07) makes chat switching cheaper on slow machines: the Session Dashboard count, session header chip, rail labels and row, and effort default hooks wake only for their own query keys (`lib/aeQueryCacheSubscribe.ts`), and the OpenTelemetry setup (with zone.js) loads on demand from `lib/telemetryOtel.ts` instead of on every page. No visible change. Same fork branch, after `0310`.

`0312` (2026-11-07) fixes the review findings on `0311`: `initBrowserTelemetry` returns a promise that `main.tsx` awaits before the first boot request, so boot requests are traced when tracing is on, and a failed start warns and resolves instead of leaving an unhandled rejection. The telemetry test now counts loads of the on-demand module. Same fork branch, after `0311`.

`0313` (2026-11-08) adds Speak replies: a speaker button beside the mic in the composer action row (`AeSpeakRepliesButton`) turns on reading each reply aloud in that chat. Speech is browser side, through `window.speechSynthesis`, and starts at the first finished sentence while the reply streams; code blocks, markdown marks and the TLDR recap are skipped. The button's menu holds Fast answers (low effort while replies are spoken, restored afterwards), a Voice picker and a Speed choice kept per browser, Read last reply and Stop speaking. The text rules are in `lib/aeSpeechText.ts`, the speaker in `lib/aeSpeakReplies.ts`, the store watcher in `hooks/useAeSpeakReplies.ts`; `ChatPage.tsx` only mounts the button. Same fork branch, after `0312`.

`0314` (2026-11-08) fixes the review findings on `0313`: the hook tracks spoken sentences and per-source offsets so a final never repeats its preview and a second message in one response is spoken; an end mark at the very end of the text is no longer a sentence boundary; a send is a new user message, not a status flip; the speaker keeps queued utterances referenced until they end; Fast answers changes the effort first, stores the old one only on success and leaves an effort changed by hand; read-only chats hide Fast answers; the menu hints wrap and the Voice row names the default voice; link reference definitions, spaced pipes and asterisks inside words are handled in the spoken text. Same fork branch, after `0313`.

`0315` (2026-11-08) fixes the fix-check findings on `0314`: a code block phrase is keyed by the sentence before it, so a streamed message and its final say it once; the spoken set holds only the current turn's sentences, so a repeated short reply such as "Done." is still spoken; Fast answers never writes an effort after the chat on screen changed or in a read-only chat; a rebuilt pending queue is not counted as a send, and stale source offsets are dropped. Same fork branch, after `0314`.

`0316` (2026-11-09) cleans up the Speak replies menu and adds natural cloud voices: Speak replies and Fast answers are switch rows, their helper text sits behind the small "i" instead of under each row, and Voice and Speed are matching sub-menus. Voice lists the server's natural voices (Azure Speech, through `POST /v1/ae/tts`) above the device's own, with no "best here" tag; a sentence the server cannot make is read by the device voice instead. Adds `lib/aeCloudVoice.ts`, changes `AeSpeakRepliesButton.tsx`, `useAeSpeakReplies.ts`, `lib/aeSpeakReplies.ts` and the `voice.*` hints, with tests. The stored voice is now `cloud:<id>` or `device:<voiceURI>`; an older bare value reads as a device voice.

`0317` (2026-11-09) fixes the review findings on `0316`: one engine speaks a whole response, so a voice change mid-reply (the cloud list arriving, or a menu pick) applies from the next response; a stopped cloud playback's late completion no longer touches the next one; a failed voice list is retried, not cached; a bare stored voice from before the prefixes counts as no choice once the server has cloud voices, while an explicit device choice wins; the Voice hint names the real default. Same fork branch, after `0316`. The server side (outside the patch) strips characters XML forbids, accepts only a plain region name, bounds the per-user rate buckets and adds a daily character budget per user.

`0318` (2026-11-09) stamps whether the turn wrote reply text before a pop-up: a native Claude chat asked a question card in a turn with no text block, so the user saw a card about a message that was never shown. A new `ae_reply_text.py` reads the tail of the Claude transcript and `hook_payload_to_evaluation_request` (used by the relay and the direct hook) sets `ae_reply_text_before` on a copy of the arguments of an `AskUserQuestion` or `mcp__ae__ask_user` call; the arguments carry it because the server rebuilds the policy event from only the tool name and arguments. The out-of-tree policy `popup_needs_text` reads it. Nothing changes for any other tool, harness or unreadable transcript.

`0319` (2026-11-09) fixes the review findings on `0318`: the transcript is split on newline only (JSON writes U+2028 raw, and `splitlines` cut a real line there); a user line holding any tool result is never a typed prompt; an assistant reply given as a plain string counts as text; an earlier, already answered pop-up is also a boundary, so text from before it does not excuse a later pop-up (the call being checked is skipped by its `tool_use_id`); the walk reads backward in chunks up to 16 MiB instead of a fixed 2 MiB tail and answers unknown past that; any failure in the check is dropped instead of raised; a flag the model put in its own pop-up arguments is removed before stamping; and a no-text answer is read again after 0.3 s in case the transcript flush lands just after PreToolUse.

`0320` (2026-11-09) adds Voice mode, one switch for hands-free talking, to the Speak replies button. New files: `web/src/lib/aeVoiceMode.ts` (the per-chat switch and phase, the 0.6 s send grace and 0.3 s resume constants, the spoken option matcher and the call that writes the `ae.voice` label) and `web/src/hooks/useAeVoiceMode.ts` (the loop: start the mic when idle, send after a finished sentence plus the grace, mute from send until the reply is spoken, read and answer a pending question card). Touched files: `ComposerMicButton.tsx` (a `controller` handle and `onListeningChange`, about 30 lines), `AeSpeakRepliesButton.tsx` (the speaker tap toggles Voice mode, a caret opens the menu, the Voice mode row, the phase word and ring), `useAeSpeakReplies.ts` (returns `speak`), `ChatPage.tsx` (about 20 lines in the composer), `aeSettingHints.ts` (the `voice.mode` hint). Same fork branch, after `0319`. The server side (outside the patch) adds the `ae.voice` label, `POST /v1/ae/sessions/{id}/voice` and the `voice_style` policy.

`0321` (2026-11-09) fixes the review findings on `0320`: leaving a chat inside the 0.6 s grace no longer sends the new chat's draft; a mic start still connecting is cancelled when the mic is no longer wanted, a failed start is retried once and then shown as "Mic unavailable", and "Listening" shows only while the mic really listens; sound heard while the chat is busy or the voice is talking never reaches the draft; the mic stays muted from a send until the turn is over, by the chat's own status, and a send the composer would refuse mutes nothing; a card that takes no answer of its own is never answered with the person's words; a number only picks an option from a short answer made of number words, "not" or "don't" before a label stops it picking, and "ok done" or "I'm done" end a multi-select card cleanly; the browser switch is compared with the session's `ae.voice` label when a chat opens, and a failed label write is retried once; a tap on the speaker while it talks is a barge-in that silences the rest of the reply. Same fork branch, after `0320`. The server side (outside the patch) keeps the shape of a plain-string or content-block request, and seeds the `voice_style` policy last in `config/server.yaml`.

`0322` (2026-11-09) fixes the fix-check findings on `0321`: a Voice mode mic start that a guard turned away (a take still finishing) is now reported as failed instead of leaving the request stuck, and the hook treats a start silent for 5 s as failed (one retry, then "Mic unavailable") and makes the start again when the mic is wanted before its own stop has finished; a withdraw left by a start that failed no longer cancels the next manual click; a multi-select answer is tried whole before filler words are trimmed, so "merge it done" picks "Merge it"; the stray reformat of the effort picker line in `ChatPage.tsx` is reverted. Same fork branch, after `0321`.

`0323` (2026-11-09) fixes the second fix-check findings on `0322`: the backstop for a mic start that reports nothing is now 60 s (the first server take cold-loads the speech model for about 40 s, which is not a failure), so a slow first start keeps saying "Starting the mic" instead of ending on "Mic unavailable"; a multi-select sentence such as "one and three, I'm done" tries the whole remainder and the trimmed one and keeps whichever holds more picks (the whole one on a tie); a controller start that takes the Web Speech path no longer leaves a stale flag. Same fork branch, after `0322`.

`0324` (2026-11-09) removes the pop-up reply text stamp added by `0318` and `0319`: `reply_text_since_last_prompt` and the stamp in `hook_payload_to_evaluation_request` are gone, and `native_policy_hook.py` is back to its pre-`0318` content. Measured on the box, interactive Claude Code writes the turn's text and tool_use to the transcript, and fires MessageDisplay, only after PreToolUse returns, so the check could never see reply text and always read False, and it slept 0.3 s on every pop-up. The out-of-tree policy `popup_needs_text` is removed with it.

`0325` (2026-11-09) adds a microphone and speaker picker to the Speak replies menu: a new store `web/src/lib/aeAudioDevices.ts` (device list, two saved ids, `getMicStream` with one retry on the default), the two rows in `AeSpeakRepliesButton.tsx`, the saved microphone in `dictation.ts` and `ComposerMicButton.tsx`, the saved speaker as `setSinkId` before each cloud sentence in `aeCloudVoice.ts`, and hints `voice.microphone` and `voice.speaker`. Same fork branch, after `0324`.

`0326` (2026-11-09) tightens the Speak replies menu layout in `AeSpeakRepliesButton.tsx`: the menu is `w-61`, each of the seven setting rows holds its label and hint icon in one `flex-1` group with the switch or value at the right edge, and Read last reply and Stop speaking sit side by side in `ae-speak-actions`. Same fork branch, after `0325`.

`0327` (2026-11-09) fixes the review findings on `0325` and `0326`: devices with empty ids (listed before microphone permission) are dropped and the kind marked not known, so the saved microphone is still trusted and the menu says "Use the mic once to list devices."; value rows keep the label group fixed and truncate the value; the devicechange listener is removed with the last subscriber; a stale device listing is dropped; the saved ids come from a shared `useSavedAudioDevices` hook; the two hints say when a change applies. Same fork branch, after `0326`.

`0328` (2026-11-09) polishes `0325` to `0327`: `shortDeviceName` shortens the value on the Microphone and Speaker rows, a saved device ticks no radio while the kind is not known, saved-choice subscribers get their own set so they do not keep the `devicechange` listener, and `ensureListed` starts at most one first listing. Same fork branch, after `0327`.

`0329` (2026-11-09) types the device lists in `AeSpeakRepliesButton.test.tsx` so `tsc -b` passes in `just web-lint`. Test only. Same fork branch, after `0328`.

`0330` (2026-11-09) makes the web read a chat's running Claude login (`ae.claude_account`) before its stored pick (`omnigent.claude_native.account`), the order the server's `current_account` uses. A switch on a chat with no running terminal only stores the pick, and the old order made the dock's Switch account button offer the login the chat already ran on, so each tap flipped the stored pick without restarting anything (a family of chats, 2026-11-09). The Account menu sends a switch unless the login is both running and stored, and a switch the server answers with `queued` toasts "This chat starts on X at its next message". Same fork branch, after `0329`.

`0331` (2026-11-09) fixes the review findings on `0330`: the family dialog and Move all toasts name the chats the server now lists as `queued` (no terminal was running, so only the stored login changed) apart from the moved ones, as "N child chats start on X at their next message" and "N chats not running start on X at their next message", and queued chats re-read their labels like moved ones. The server half of the fixes (resetting a child that runs on the login with another stored, stamping the running login after a restart) is in `packages/ae_omni_policies`. Same fork branch, after `0330`.

`0332` (2026-11-09) fixes the fix-check finding on `0331`: `moveAllAeClaudeChats` rebuilt the server's answer from `moved`, `skipped` and `pending` only, so the Move all toast never counted the queued chats and they were not re-read. It keeps `queued` now. Same fork branch, after `0331`.

`0333` (2026-11-09) opens the chat's PR receipt in the same render that marks it merged. The receipt opened from a `useEffect`, whose `setOpen` React renders at default priority in a later task, so the DOM showed one frame with the word "merged" and the receipt still collapsed. `AeInlinePrCards.test.tsx` (the squash-merge case) read the receipt in that frame now and then on CI and failed on two PRs that touched no web code (runs 42699227611 and 42725885218). The open is now set while rendering, keyed on the merge result, and the test asserts the receipt is open the moment it first says merged, which fails on the old effect every run. Same fork branch, after `0332`.

`0334` (2026-11-10) adds Send snips to the speaker menu. With Voice mode on and the Send snips switch on (per device, saved in `omnigent:ae-voice-snips`), a picture attached by paste anywhere in the window, the paperclip, drag and drop or the photo picker is acknowledged by a spoken "Got it." and goes out with the next spoken sentence, or alone as "Note this." after 10 s of quiet. New files `lib/aeVoiceSnips.ts` and `hooks/useAeVoiceSnips.ts`; a row in `AeSpeakRepliesButton.tsx`, a hint in `aeSettingHints.ts`, and one hook call in `ChatPage.tsx`. No server change. Same fork branch, after `0333`.

`0335` (2026-11-10) fixes the review findings on `0334`: a picture restored into the composer (chat switch, failed send, recalled queued message) was taken for a new snip and got "Got it." and a "Note this." send, so the acknowledgement now hangs off the attachments hook's `onAccepted`, which only `addFiles` calls; the zero-tick submit timer is cancelled with the clock and re-checks every condition; a "Note this." the hook wrote and could not send is cleared, and typed text is never touched. Same fork branch, after `0334`.
`0336` (2026-11-10) makes the native UserPromptSubmit hook return text a policy appended to the prompt as `additionalContext` (both native hooks pass the prompt through), and fits the speaker menu to a phone: "Default" instead of "System default" in its row values. Same fork branch, after `0335`.
`0337` (2026-11-10) fixes the review findings on `0336`: a message typed in the web composer is evaluated at ingest, which used to drop the policy's rewrite, and the hook route answered the native hook with a bare ALLOW; the ingest now keeps the appended part for the session (`pending_inputs.set_request_context`) and the hook route hands it back as the rewritten message. The menu caret gets a real 44 pixel box on coarse pointers instead of an overlapping pseudo-element, and an empty prompt never injects context. Same fork branch, after `0336`.
`0338` (2026-11-10) closes two edge cases in the `0337` request-context slot: it is now a queue of up to 8 entries per session (each expiring after 10 minutes), so back-to-back web messages each get their line, and an ALLOW that appends nothing clears the queue, so a line left behind cannot ride on a later message. Same fork branch, after `0337`.

`0339` (2026-11-10) makes Fable 5.2 the main Fable row in the Claude model menus. `AE_CLAUDE_KNOWN_MODELS` gains `claude-fable-5-2`, and a new `aeMergeKnownClaudeModels(catalog, extraKnown)` (`aeWithClaudeVersions` calls it with no extras) rewrites a family's newest subscription row, and its `[1m]` sibling, to a known id that is newer, keeping the suffix and relabeling a bare label ("Fable 5.2 (1M context)"), so the replaced 5.1 comes out as an older row under Previous models; other families, other sources and a catalog already on the newest version are unchanged. `aeEffortDefault.ts` gains a `fable 5.2` row (assumed high; Claude Code 2.1.322's catalog does not list it) and cites 2.1.322. Tests in `aeClaudeModels.test.ts`.

`0340` (2026-11-10) lets the Claude model pickers learn new models at run time: `aeSetWatchedModels`, `aeKnownModels` and `useAeWatchedModels` hold the ids the box's new-model watch saw answer on the plan, the promotion and Previous-models steps and the three picker callers (`useAeClaudeVersions`, `useAeRoleModels`, the new-chat dialog) read them, `mythos` counts as a Claude family, and `useAeModelWatch` (mounted once in `AppShell`) reads `GET /v1/ae/model-watch` hourly. A failed read leaves the built-in list in place. Same fork branch, after `0339`.

`0342` (2026-11-10) makes the Claude native bridge's in-process relay (`_handle_hook_evaluate` in `claude_native/bridge.py`) pass the submitted prompt to `evaluation_response_to_hook_output` for a UserPromptSubmit event, as the Python hook already did, so the spoken-style line comes back as `additionalContext` instead of an empty answer. The Kimi and Devin hooks get the same one-line change. Tests in `test_claude_native_bridge.py`, `test_kimi_native_hook.py` and `test_devin_native.py`. Same fork branch, after `0341`.

`0343` (2026-11-10) reads an unlisted `claude-` model id as its version label ("Fable 5.2", "Opus 5.5 (1M context)") in `formatStatusModelLabel` and `useSessionModelLabel`'s host fallback, so the composer chip and the menu's "(current)" row stop showing the raw id. Tests in `composerModelLabel.test.ts`. Same fork branch, after `0342`.

`0344` (2026-11-10) fixes the review findings on `0343`: only a canonical id (`claude-<family>-<major>[-<minor>]`, optionally `[1m]`) gets the version label, so a dated (`claude-haiku-4-5-20251001`) or otherwise suffixed id keeps its raw text and stays distinct from the base model; an empty host display name now reads as the version label instead of blank. Tests in `composerModelLabel.test.ts` and `useSessionModelLabel.test.tsx`. Same fork branch, after `0343`.

`0345` (2026-11-10) makes the Context section's Try again wake a sleeping runner. `GET /v1/sessions/{id}/context-usage` takes `wake=true` and, with no runner client, restores the session through `_wake_runner_for_model_change` (which gains an `action` keyword for its offline message; default text unchanged) before reading; only a native terminal session on a host is woken (others read as before), the wake is bounded at 45 s and answers `pending` past it so the quiet retry reads once the runner is up, a wake failure answers with the helper's own message, and a host refusal (harness not configured, workspace missing) answers with its reason and keeps Try again; a wake in flight is kept per session, so the quiet retry and a second Try again join it instead of starting another, and a request that woke reads with a timeout that fits a 75 s whole-request budget, and a wake still running after 120 s is given up as an offline answer so a hung launch never pins the panel. The web sends `wake=true` only from the user's own refresh, never from first loads, TTL or turn-end reloads, or quiet retries. Tests in `test_ae_context_usage_routes.py`, `aeContextUsage.test.tsx` and `AeRailContext.test.tsx`. Same fork branch, after `0344`.

`0346` (2026-11-10) regenerates `openapi.json` for `0345`'s new `wake` query parameter on `GET /v1/sessions/{id}/context-usage`, which `test_openapi_drift.py` caught in CI. Same fork branch, after `0345`.

`0347` (2026-11-10) makes Voice mode show its state. A new `AeVoicePanel` sits above the input as a bar on the desktop and replaces the input as a full sheet (a flat disc that follows the mic level, a "Type instead" key and End) on a phone, with the words Starting the mic, Listening (what was heard), Mic stopped, Mic unavailable, Working on it, Speaking (the sentence being said) and Tap to hear the reply, and the composer border takes the state colour; the inline phase word beside the speaker button goes, its menu caret narrows on touch screens, and the Voice button no longer hides in a tight row. Playback is primed inside the tap that turns Voice mode on (`primeVoicePlayback`: a silent clip on the cloud audio element, a silent utterance on the device), and a reply the browser still refuses (`NotAllowedError`, or a device `not-allowed`) no longer falls back silently: the item stays current, the mic stays muted, and the panel offers a tap that plays it (`aeVoicePlayback`). New `aeMicLevel` carries the mic level from `ComposerMicButton`'s analyser loop, and the voice snapshot gains `caption` and `blocked` plus `stopVoice(chatId)`. Upstream files get mount lines only (`ChatPage.tsx`, `ChatComposer.tsx`, `ComposerMicButton.tsx`). Tests in `AeVoicePanel.test.tsx`, `aeMicLevel.test.ts`, `aeVoicePlayback.test.ts`, `useAeVoiceTyping.test.ts`, `aeVoiceMode.test.ts`, `aeCloudVoice.test.ts`, `aeSpeakReplies.test.ts`, `useAeSpeakReplies.test.ts`, `AeSpeakRepliesButton.test.tsx`, `aeComposerTight.test.tsx`, `ComposerMicButton.test.tsx` and `ChatComposer.test.tsx`. Same fork branch, after `0346`.

`0348` (2026-11-10) adds a Voice button to the new-chat page. A new `AeVoiceStartButton` sits before the mic; a tap primes playback, arms the next chat (`armVoiceForNextChat` in `aeVoiceMode.ts`) and starts the mic, a panel shows the state above the message box, and `useAeVoiceStart` submits 600 ms (`GRACE_MS`) after the first finished sentence the way the Start session button does. At both places `NewChatDialog.tsx` learns the new session id, `takeVoiceArm()` turns Voice mode on for it, so the chat opens speaking. A second tap, leaving the page, or unmounting clears the flag. New hint `voice.start`. Upstream gets mount lines only (`NewChatDialog.tsx`). Tests in `useAeVoiceStart.test.ts`, `AeVoiceStartButton.test.tsx` and `aeVoiceMode.test.ts`. Same fork branch, after `0347`.

`0349` (2026-11-10) adds a voice log for diagnosing a phone's voice session. The new `web/src/lib/aeVoiceLog.ts` keeps a 300-entry ring buffer (`logVoice`, never throws, no-op without a window); `formatVoiceLog()` prints a header (start time and user agent) and one `+12.34s event detail` line per entry from the last two minutes, details cut at 80 characters. A new row "Add voice log to message" in the speaker menu (`ae-voice-log`, hint `voice.log`) calls `requestVoiceLogInsert()`, which fires the window event `ae-voice-log-insert`; `useVoiceLogInsert(value, setValue)` in `ChatPage.tsx` appends the text to the draft. One-line `logVoice` calls sit in `useAeVoiceMode`, `ComposerMicButton`, `aeCloudVoice`, `aeSpeakReplies`, `aeVoiceMode`, `useAeVoiceSnips` and `AeSpeakRepliesButton`; a final is logged as its first 60 characters only. Nothing leaves the device until the user sends the message. Upstream gets mount and call lines only. Tests in `aeVoiceLog.test.ts` and `AeSpeakRepliesButton.test.tsx`. Same fork branch, after `0348`.

`0350` (2026-11-10) is the review fixes to `0347` to `0349`. `NewChatDialog.tsx` reads `takeVoiceArm()` at the start of `handleCreate`, before any await, so the flag survives the landing unmounting when the temp chat opens and a failed create cannot leave it set for a later plain Start. `AeVoicePanel` takes `onRestartMic`: in the paused and unavailable states the sheet disc and the bar button read "Listen again" and restart the mic (`ChatPage.tsx` passes the mic controller's `start()`, the landing passes the new `restart()` from `useAeVoiceStart`). `ChatComposer.tsx` no longer hides the actions row in sheet mode, so Interrupt, attach and the speaker menu stay reachable. `setVoiceOn(chatId, false)` calls the registered stop, which clears a refused reply. `useVoiceLogInsert` puts the log before a draft that is a slash command. `aeCloudVoice.ts` ignores a late `NotAllowedError` after `stop()`. `useAeVoiceStart` reports listening when the mic was already listening. Tests in `AeVoicePanel.test.tsx`, `useAeVoiceStart.test.ts`, `aeVoiceMode.test.ts`, `aeVoiceLog.test.ts`, `aeCloudVoice.test.ts`, `useAeSpeakReplies.test.ts`, `ChatComposer.test.tsx` and `aeComposerTight.test.tsx`. Same fork branch, after `0349`.

`0351` (2026-11-10) fixes a newer model starting the old one next to an alias row. In `promoteKnown` (`aeClaudeModels.ts`), a known or watched id newer than a family's newest subscription row used to rewrite an alias row (`opus`, `fable`) to the new model and label while its id stayed the alias, so the picker said "Opus 6" and started whatever `opus` resolves to. An alias row is now left as it is (the relabel step names it with its own version, "Opus 5.5"), and one new subscription row for the newer id (`[1m]` only when the alias row had it, same source) goes directly before it. Rows with a full versioned id are still rewritten in place, and no row is added when one already carries the id. The Previous-models step skips the alias row's own version, so nothing is listed twice. Tests in `aeClaudeModels.test.ts`: the opus alias, its `[1m]` sibling and the Fable 5.2 cases. Same fork branch, after `0350`.

`0352` (2026-11-10) fixes the review findings on `0351`. The row inserted before an alias row is now a copy of it with only the id, model and label replaced, so it carries the alias row's effort options, but not `isDefault` (the composer sends no model override for a default row, which would start the alias, and two default rows would exist). The check for an existing row with the new id looks at subscription rows only, so an API row with the same id no longer stops the insert. Tests in `aeClaudeModels.test.ts`. Same fork branch, after `0351`.

`0353` (2026-11-10) shows a green check on the Admin Center's Needs you badge at a true zero. `aeAttentionView` (`aeAttention.ts`) gains kind `clear`, returned when a summary was read, at least one source exists and none is unreadable (label "Nothing needs you"); `none` stays for no answer yet and for no sources, and every "?" path is unchanged. `AeAttentionBadge` draws a lucide `Check` in `text-success` (size-4, size-3 in the compact rail form) with `role="img"`, the label and tooltip, and `data-kind="clear"`. Tests in `aeAttention.test.ts` and `AeAttentionBadge.test.tsx`: the check, the compact check, "?" with an unreadable source and no check, and nothing while loading. Same fork branch, after `0352`.

`0354` (2026-11-10) makes Voice mode listen longer and while it speaks. `GRACE_MS` in `aeVoiceMode.ts` goes from 600 to 2000 (it also times a spoken card answer; a partial or final cancels or restarts the send timer in `useAeVoiceMode.ts`, pinned by tests). A per-device `Mic while speaking` switch (`aeVoiceMic.ts`, localStorage `omnigent:ae-voice-mic-while-speaking`, `wait` or `always`) sits beside Send snips in `AeSpeakRepliesButton.tsx` with the hint `voice.mic_while_speaking`; in `useAeVoiceMode.ts` the mic is muted while speaking in `wait`, and in `always` until audio really plays (a new `playing` flag on the voice snapshot, set from the audio element's `playing` event in `aeCloudVoice.ts` and the utterance's `onstart` in `aeSpeakReplies.ts` through `setPlaybackHandler`); thinking stays muted in both. The pure `aeVoiceEcho.ts` keeps the sentences spoken since audio started (a fresh window per reply) plus a 1500 ms tail; `splitEcho` treats only a contiguous run of 3 or more heard words that matches the spoken text as echo (one or two heard words only when they are such a run whole). `filterHeard` in `useAeVoiceMode.ts` takes the result kind: while audio plays with the mic open it holds heard words until a final, or two interims in a row, carry two or more new words, then barges in (`setVoiceBarged`, then the registered stop); an utterance whose first interim arrived in the window stays filtered when its final lands late; the guard is reset on a chat change and when the speaker button unmounts. `ChatPage.tsx` passes only the filtered words on to `onPartial` and the draft. `useVoiceDictationHotkey` takes a `beforeToggle` that `ComposerMicButton` fills with `bargeIn` (which also clears a pending send): Ctrl+Alt+V (Cmd+Opt+V on a Mac) while Voice mode is on and a reply plays stops it and leaves the mic on, else it toggles as before. New suite `aeVoiceEcho.test.ts` (added to the justfile `web-test` list) plus additions to the voice mode, speak replies, cloud voice, hotkey and speaker button suites. Same fork branch, after `0353`.

`0355` (2026-11-11) adds Voice mode's Fast model. `aeVoiceModel.ts` holds the per-device pick (`omnigent:ae-voice-fast-model`, a model id or `off`), the default (`defaultFastModel`, the newest Sonnet row), and the per-chat remembered model (`omnigent:ae-voice-model-state:<chat>`: the prior request, the reported fallback and the fast model). `AeSpeakRepliesButton.tsx` applies it when the Voice snapshot turns on (state saved first, then `setModel`, refused switch forgets it) and reverts when it turns off or after a reload that lost Voice mode: only when the chat's override is still the fast model, so a hand pick stays; a chat that followed the default goes back to a null pick, or to the reported row when `canResetModel` is false. `ChatPage.tsx` passes `modelOptions`, `canSetModel` (Claude picker, models shown, cost routing not on) and `canResetModel`. New hint `voice.fast_model` (140 characters). Read last reply calls `primeCloudPlayback()` (new in `aeSpeakReplies.ts`, the cloud audio element only) inside the menu tap and `useAeSpeakReplies.readLast` logs `read last <voice> x<rate>` to the voice log. Tests: `aeVoiceModel.test.ts`, the Fast model block in `AeSpeakRepliesButton.test.tsx`, and Read last reply voice and speed in both the button and hook tests.

`0356` (2026-11-11) fixes the review findings on `0355`. Read last reply played the device voice with Rocky selected: `SpeakRepliesControl` resolved a stored cloud voice to the device default while the cloud voice list was empty (before `fetchCloudVoices()` resolved, or after a failed fetch). A stored cloud choice now stays cloud while the list is empty (the server knows the id and the cloud speaker falls back to the device per sentence), the list fetch retries up to three times on an empty answer, and a `cloud voice replaced` voice-log line is written if a cloud choice ever resolves to a device voice. `readLast` now calls `primeCloudPlayback()` itself, after `getSpeaker().stop()` (which pauses and clears a primed element) and before `say`, still synchronous in the tap; the menu item no longer primes. The Fast model restore: a refused revert is retried once when the turn goes idle and shows a toast if it fails again; turning Voice mode off and on during an in-flight revert switches again after the revert completes; after a reload the saved state is cleared only when the override is a known model that differs from both the fast and the previous model (an empty, previous or unlisted override keeps it, and an abandoned state older than 6 hours counts as hand-picked); a new Fast model pick while Voice mode runs switches to it and updates `fast`; the state records an owner tab id (`sessionStorage`) and a timestamp, and a tab that did not apply the switch leaves another live tab's state alone unless it is older than 6 hours or Voice mode is persisted off for the chat; and a restore with no previous model on a session that cannot reset logs and clears the state instead of calling `setModel(null)`. Tests in `aeVoiceModel.test.ts`, `AeSpeakRepliesButton.test.tsx` and `useAeSpeakReplies.test.ts`. Same fork branch, after `0355`.

`0357` (2026-11-11) stops Voice mode sticking on Starting the mic on an iPhone with Bluetooth audio (Web Speech path). `ComposerMicButton` now treats a recognizer `end` with no `start` as a failed start (clears the requested and click guards, writes `mic ended before start`, tells Voice mode at once so it retries instead of waiting for its 60 s backstop). A Voice mode start that fires no start, end or error within 4 s is aborted the same way (browser path only; the server dictation path keeps its own allowance). `AeMicController` gains `restart()` (withdraw the pending start, then start inside the tap), and `AeVoicePanel` shows Tap to start the mic after 3 s of Starting the mic, wired to it from `ChatPage`. The level meter resumes its `AudioContext` after creating it and on a `suspended` or `interrupted` state change, takes a fresh stream when a track ends, and logs the context state, track events and a failed `getMicStream`. The cloud speaker pauses, clears and reloads its audio element after the queue drains (the element is kept, so `primeCloudPlayback` still works). Tests in `ComposerMicButton.test.tsx`, `AeVoicePanel.test.tsx` and `aeCloudVoice.test.ts`. Same fork branch, after `0356`.

`0358` (2026-11-11) fixes the review findings on `0357`. `ComposerMicButton` builds each `SpeechRecognition` as its own generation: a discarded one (restart, watchdog) has its listeners detached and `recognitionRef` moved on, and every handler returns at once when its recognizer is no longer current, so a stale `end` or `error(aborted)` no longer clears the next start's watchdog or flags (the `expectEndRef` flag is gone). `restart()` and the watchdog abort the old recognizer and create a new one, so `start()` runs inside the tap on WebKit, which stays in Aborting until `end`. A failed start reports `onListeningChange(false)` once per take (`failPendingStart`, guarded by `requestedRef`), and `handleError` reports only a start still waiting. The watchdog waits 8 s for the first take on the page (`startedOnceRef`) and 4 s after, and does not abort while `navigator.permissions` says the microphone is not granted (an unsupported query counts as granted only after a take has started; a grant re-arms the window). `AeMicController` gains `startPath()`; `AeVoicePanel` takes `micStartPath` and shows Tap to start the mic for the `browser` path only, and `restart()` returns at once while a server start is connecting or live, so it never sets `withdrawRef`. The meter's reacquire count resets after 30 s with a live track and a failed `getMicStream` is retried once after 1 s. Tests in `ComposerMicButton.test.tsx` and `AeVoicePanel.test.tsx`; the controller fakes in `useAeVoiceMode.test.tsx` and `useAeVoiceStart.test.ts` gain `startPath`. Same fork branch, after `0357`.

`0359` (2026-11-11) fixes the new-chat screen's Tap to start the mic. `useAeVoiceStart.restart` called the controller's `start()`, which a stuck iOS start ignores; it now calls `restart()` (a fresh recognizer inside the tap) and falls back to `start()` when a controller has no `restart`. `useAeVoiceStart.test.ts` pins that the tap calls `restart`.

`0360` (2026-11-11) makes Voice mode handle an approval card and a deaf mic. `lib/aeVoiceMode.ts` adds `approvalOf` (a pending elicitation with no question payload, plan, codex command, link or form fields), `approvalSpeech`, `matchApprovalReply` and the phases `approval`, `preparing` and `stalled`. `useAeVoiceMode` sets phase `approval` ahead of `thinking`, keeps the mic open, speaks one line per card, maps run it, yes and ok to `submitApproval(id, "accept")` and decline, no and cancel to `"decline"`, logs `approval pending` and `send refused`, and treats `onListening(false, "deaf")` as a failed take (one retry, then `micFailed` with the detail Mic went quiet, tap to restart; heard words reset the count). `ChatPage` keeps the mic enabled for an approval card. `useAeVoiceStart` re-checks `canSubmit` every 500 ms for 10 s after the grace and shows `preparing`, then `stalled`. `ComposerMicButton` adds a 1.5 s stop watchdog (replace the recognizer, clear the transition guard), a liveness check for takes Voice mode started (no audiostart in 3 s, meter track muted 2 s, meter context not running 6 s, all-zero analyser 6 s; not armed while permission is not granted; skipped once the recognizer itself heard sound), reports a deaf take through the failed-start path with reason `deaf`, logs audiostart, soundstart, speechstart, audioend, meter mute and unmute, `mic stop` and `mic stop refused`, and lets `restart()` replace a take that is listening. Tests: `useAeVoiceMode.test.tsx`, `useAeVoiceStart.test.ts`, `ComposerMicButton.test.tsx`.

`0361` (2026-11-11) fixes the review findings on `0360`. `approvalOf` now takes only the session-limit card (policy name `slot_cap`); a tool-permission card is never answered by voice and keeps its on-screen buttons, and `useAeVoiceMode` reads the newest pending card as `useApproveHotkey` does. `matchApprovalReply` accepts only a whole utterance of run it, yes, yeah, okay, ok, approve or go ahead, and declines only decline, no, cancel, don't run it, do not run it or stop; negations, two phrases ("run it or decline") and substrings match nothing. An approval final is ignored while any voice plays, for `APPROVAL_TAIL_MS` (2.5 s) after playback ends, and when its recognition began inside that tail (first interim time, else the final's time), and each card id submits once. The `ComposerMicButton` meter reasons (track muted 2 s, context not running 6 s, analyser zeros 6 s) count only when the recognizer showed no audiostart, soundstart, speechstart or result for 6 s (`lastRecognizerActivityRef` replaces the one-way `heardSoundRef` latch); no-audiostart needs 5 s and no sound or result. The stop watchdog is 4 s, waits one more window when a result arrived since `stop()`, and after a replace keeps a one-shot result listener on the old recognizer for 1 s so a late final is delivered. `useAeVoiceMode` resets `deafStreak` on any heard interim or final and adds `restartMic` (fresh retry budget, then `controller.restart()`); `micFailed` now outranks the `approval` phase, and `AeVoicePanel` gets `approvalActive` so the unavailable state names the waiting approval and keeps Listen again. `useAeVoiceStart` takes `onListening(listening, reason)`, retries a deaf take once after 1 s, then shows Mic went quiet, tap to restart (`micDetail`), never overwrites `preparing` or `stalled` with listening or paused, and a `stalled` message checks every 2 s and goes as soon as `canSubmit` is true. Tests: `aeVoiceMode.test.ts`, `useAeVoiceMode.test.tsx`, `useAeVoiceStart.test.ts`, `ComposerMicButton.test.tsx`, `AeVoicePanel.test.tsx`.

`0362` (2026-11-11) tells agents when to call `ask_judge`. `resolve_roles` sets a `judge` flag from `decision_status.reason(owner) is None` (the answer `GET /v1/ae/decision` gives, so the line and the tool appear together), and `_tools` appends one line to the roles line when the flag is true, so `render_roles` stays under its line budget. The host only reads the flag. Tests: `tests/inner/test_ae_roles.py`.

`0363` (2026-11-12) speeds up speech. `splitForSpeech` takes `shortFirst`, which keeps the first chunk of a reply as one short phrase (`splitFirstPhrase`: a sentence of 10 words or fewer whole, longer cut at the first comma, semicolon, colon or dash after 6 words, whole when none); `useAeSpeakReplies` passes it on the first `speakNew` of each response, so streaming text is only split at sentences already received. The Working on it. cue goes to the device speaker when the selected voice is a cloud voice, and `speakNew` stops the device speaker if the cue is still playing. `lib/aeVoiceChatVoice.ts` holds the per-device Voice chat voice pick (`same`, `cloud:id` or `device:uri`; default the first cloud voice whose `provider` is not `rocky`, else the device voice), and `AeSpeakRepliesButton` passes it to the hook only while Voice mode is on. `aeSpeakReplies.ts` adds `RATE_FASTEST` (1.5) to the stored speeds; an unknown stored speed reads as 1. Outside the patch, `tts.RATES` and the Rocky bridge accept 1.5, `ssml` maps it to +50%, and `/v1/ae/tts/voices` adds `provider`. Tests: `aeSpeechText.test.ts`, `useAeSpeakReplies.test.ts`, `aeVoiceChatVoice.test.ts`, `AeSpeakRepliesButton.test.tsx`, `test_tts.py`.

`0364` (2026-11-12) fixes the review findings on `0363`. `CLAUSE_BOUNDARY` splits only on a dash with whitespace on both sides. `useAeSpeakReplies` takes `voiceMode` and drops a per-response (and cue) voice lock made in the other Voice mode state. `fetchCloudVoiceList` resolves null for a list not loaded and an array (possibly empty) for one the server sent; `resolveVoiceChatVoice` takes null for not loaded, drops a saved cloud id absent from a loaded list, drops a saved device voice absent from a non-empty installed list, and treats a missing provider with the id `rocky-xtts` as Rocky. The Working on it. cue subscribes to the device speaker and clears `cueActive` when it goes idle. The Rocky bridge test pins rate 1.5 to an `apply_speed` factor of 2.25.

`0365` (2026-11-12) adds the Voice ring. `AeVoiceRing` draws on a canvas behind the Voice sheet circle: `aeVoiceRing.ts` holds the pure step and draw functions (48 mirrored teal bars from the mic bins while listening, two amber liquid layers from a synthetic reply envelope while speaking, dim for other phases, a still circle under reduced motion). `aeVoiceLevel.ts` is a small bins store that `ComposerMicButton`'s meter writes each frame through `publishVoiceBins` and the ring reads in its own animation frame, so there is one mic stream. The loop stops on unmount and while the page is hidden. `index.css` gains `--ae-voice-teal` and `--ae-voice-amber` with dark values; the sheet shows amber instead of blue while speaking. Tests cover the store, the step and draw maths, the canvas mode by phase, reduced motion and frame cancel.

`0366` (2026-11-12) fixes the review findings on `0365`. The reduced-motion ring no longer subscribes to mic frames: it draws once per mode change, theme change (a `MutationObserver` on the root element's class and `data-theme`, plus the `prefers-color-scheme` listener) and device-pixel-ratio change (`resize` and a `(resolution: Ndppx)` media query that is re-armed after each change), with colours cached between theme changes. `drawStaticRing` loses its level argument and uses fixed brightness per mode. Both draw functions scale their geometry by `RING_SCALE` (0.9) so the outermost pixel stays inside the 24 px margin around the 96 px circle; the canvas is `-z-10` inside an `isolate` button and the sheet label and caption are raised above it. The sheet's speaking label, disc and ring use `--ae-voice-amber`, now `#b45309` in light and `#fbbf24` in dark. Tests cover the still path not redrawing per bin publish, a live reduced-motion toggle, a theme change, a pixel-ratio change, and `ComposerMicButton` publishing and clearing the bins.

`0367` (2026-11-13) forwards the claude-native `UserPromptSubmit` hook as a turn-open edge. New `omnigent/harnesses/claude_native/ae_prompt_edge.py` (`post_prompt_edge`, best effort) is called from the forwarder's `UserPromptSubmit` branch for the main session only, never a subagent. It posts `external_session_status` with `status: running` and `ae_prompt_edge: true`; `routes_events.py` answers it early with `ae_turn_edges.notify_turn_edge(sid, "prompt")` and publishes no status, so the UI badge, the runner and the stored state are unchanged. `TurnEdge` documents the new `prompt` status. The queued Compact reads it to know a turn is running when the status file reports no change. Tests: the forwarder posts one prompt edge for the main session and none for a subagent, and the route notifies `prompt` without a status publish.

`0368` (2026-11-13) restarts a stalled Voice mode mic in place. New `web/src/lib/aeVoiceStall.ts` holds a clock-free stall detector (speech energy from the mic meter's voice bins, adaptive threshold between 0.12 and 0.35) and `isWebKitSpeech()` (iOS, iPadOS, desktop Safari). In `ComposerMicButton.tsx` the meter feeds the detector; the liveness tick treats about 0.6 s of speech, then 2.5 s of quiet with no recognizer result, as a stall, logs `mic stalled`, and swaps in a fresh recognizer while the take stays listening (no `onListeningChange(false)`, no second `onVoiceStart` snapshot); a 4th stall inside a minute goes the existing deaf route. On WebKit a final result also recycles the recognizer at once (`mic recycle after final`). Results are logged as `mic result final|interim <chars>`. Tests: new `ComposerMicButton.stall.test.tsx` and `aeVoiceStall.test.ts`.

`0369` (2026-11-13) fixes the review findings on 0368. `aeVoiceStall.ts`: quiet window 3.5 s counted from the later of the last speech frame and a new `speechEnd` (recognizer audioend or speechend); a slow minimum-follower floor that rises toward steady noise held for about 5 s (and forgets the speech it counted); `MAX_FRAME_MS`, `MIN_THRESHOLD` and `MAX_THRESHOLD` exported for tests. `ComposerMicButton.tsx`: a stall restart stops the old recognizer and keeps its late final (`replace(true)`); the detector is neither fed nor evaluated while the assistant is audible and for 1.5 s after (new optional `AeMicController.setAssistantAudible`, set from `useAeVoiceMode`), reset at both edges, on a hidden tab and after a stale meter gap; `stallTimesRef` resets on each Voice mode take and on restart; a swapped-in recognizer that ends or errors before it starts calls `reportDeaf("stall restart failed")`; `silentStartRef` is cleared in `reportDeaf`, `handleEnd` and `handleError`; the redundant permission gate in the liveness tick is dropped (armLiveness refuses "other"). Tests: added to `ComposerMicButton.stall.test.tsx` and `aeVoiceStall.test.ts` (steady noise, blip, clamp, MAX_FRAME_MS, speechEnd, seven user agents).

`0370` (2026-11-13) lets a policy add one line of context after a native tool result. `evaluation_response_to_hook_output` (`native_policy_hook.py`, called by the Claude native hook and relay, the Codex hook and the other native hooks) now answers a `PostToolUse` ALLOW whose `data` is `{"ae_note": <line>}` with `hookSpecificOutput.additionalContext` set to that line; an empty or non-string note, a rewrite shaped any other way and every `PreToolUse` or DENY verdict behave as before, and the tool output is never rewritten. Tests: `tests/test_native_policy_hook.py` (the note, ignored shapes, DENY and `PreToolUse` unchanged), `tests/harnesses/claude_native/test_claude_native_bridge.py` (the relay endpoint) and `tests/harnesses/codex_native/test_codex_native_hook.py`. The `ae_decision_nudge` policy is the user (`docs/features/decision-advisor.md`).

`0371` (2026-11-13) rewrites the `ask_judge` line in the roles text and gives it to helpers. `_JUDGE_LINE` in `ae_roles.py` now lists the small choices, tells the agent to ask up to five in one call with a neutral context line, to load the tool once at the start and to decide itself on `low_confidence`, an error or a missing tool. `with_roles` puts `ae_helper_judge: true` next to `ae_helper` in a child session's notice when `decision_status.reason(owner)` says the judge is available (never raising), and `append_roles` renders the helper text followed by the same line when the flag is true. Tests: `tests/inner/test_ae_roles.py` (new wording, the helper flag on, off, wrong type and a broken judge).


`0372` (2026-11-13) shows claude-native chats as running when a turn starts while background helpers keep Claude's status file at busy. New `omnigent/server/ae_prompt_running.py` holds a bounded, thread-safe per-session flag set by the prompt edge; `routes_events.py` publishes `running` on the first assistant message or tool call after it (per-event and batched item paths) and clears the flag on a Stop, a failure or an interrupt. Tests: `tests/server/test_ae_prompt_running.py`.

`0373` (2026-11-13) fixes the review findings on 0372. `forwarder.py` gains `_prescan_prompt_edges`, which posts a poll's main-session prompt edges before its transcript items and records the cursors on `_ForwardDedupeState.prompt_edge_cursors` so the hook phase never posts one twice. The running flip moved from `routes_events.py` into `_publish_persisted_external_item` and `_persist_external_assistant_message`, so replayed items never flip it. `_publish_interrupted` clears the open prompt, covering every interrupt route. `ae_prompt_running` entries carry a monotonic time and expire after `OPEN_PROMPT_TTL_S` (600 s). Tests: `test_ae_prompt_running.py` (replay, both interrupt routes, expiry on an injected clock) and `test_status.py` (edge before same-poll items, posted once).

`0374` (2026-11-13) makes switching the default Claude login move every chat, with no question, at Reid's ask: the pick used to ask "Move all open chats?" and Only new chats, archived chats were never listed, and a mid-reply chat was skipped for good, so chats kept billing the old login. `aePickDefaultClaudeAccount` now takes the query client, calls `POST /v1/ae/claude-account/move-all` right after the `claude-oauth-select` write and shows one toast from `aeMoveAllSummary` ("Moved N chats to X; M move when their reply ends"). `AeMoveAllChatsDialog.tsx`, `lib/aeMoveAllChats.ts`, the dialog's test, its mount in `AppShell.tsx` and `AE_MOVE_ALL_CAUTION` are removed; the three pickers pass `useQueryClient()`. The server half is in `packages/ae_omni_policies`: `sessions.list_top_level` gains `include_archived`, move-all and the family cascade use it (an archived chat is stored and listed queued, with both labels), and a busy chat is stored for its next launch, listed pending ("moves when its reply ends") and retried every 30 s for up to 30 min by a background task that stops when the chat's stored login changes. Tests: `aeClaudeAccount.test.ts`, `AeSessionClaudeAccountGroup.test.tsx` and the packages' `test_claude_account.py`. Same fork branch, after `0373`.

`0375` (2026-11-13) fixes the review findings on `0374`. Web: `aeMoveAllSummary` words chats the server was still switching apart from chats waiting on their reply, counts skipped chats by reason past three (a pinned task can have many run chats), and says when the server stopped at its row cap (`AeMoveAllAnswer.truncated`). Server half in `packages/ae_omni_policies`: `sessions.list_every_top_level` pages to the end (hard cap 20,000, reported as `truncated`); `claude_account.switch` takes a claim number (`_claim`) and does nothing under the chat's lock when a newer request exists, keeps a busy chat's new login inside that lock (`hold_busy`), stamps the live label whenever it answers queued, and checks a chat with no terminal with `validate_stored_claude_account` (owner and host-owner checks, one host probe per host and login, none for a `shared:` login); `_retry_busy` keeps going on an unanswered runner and transient errors until its deadline and ends on a relaunch, a newer claim, lost write access or a permanent refusal; run chats of a scheduled task pinned to a login (read from the task's run history) are skipped as "pinned by its scheduled task"; a `shared:` login ignores `host_id`. Tests: `aeClaudeAccount.test.ts` and the packages' `test_claude_account.py`. Same fork branch, after `0374`.

`0377` (2026-11-16) adds a voice log upload and a Voice menu on the new-chat page. Web: `aeVoiceLog.ts` gains `uploadVoiceLog(reason, chatId?)` (best effort, never throws, keepalive, at most once per 20 s per reason, trimmed under 60 KB); `useAeVoiceMode` and `useAeVoiceStart` call it on a failed or deaf mic, a start that never answers, a mic stopped on its own and when Voice mode ends. The menu rows move from `AeSpeakRepliesButton.tsx` into `AeVoiceMenuRows.tsx` (row pieces, `useVoiceChoices`, `VoiceChoiceRows`, `MicWhileSpeakingRow`, `SendVoiceLogRow`), and `AeVoiceStartButton.tsx` gets a caret menu built from them, with the old `voice.start` hint on its Voice mode row. New hint `voice.log_send`. Server half in `packages/ae_omni_policies`: `voice_log.py` and `POST /v1/ae/voice-log` in `router.py` (same signed-in, JSON and trusted-origin gates as `/v1/ae/tts`; reason allowlist, 500 lines, 64 KB, 12 per user per 10 minutes; one JSON line per upload in `/data/ae-voice-logs`, rotated at 2 MB, 5 files kept). Tests: `aeVoiceLog.test.ts`, `AeVoiceStartButton.test.tsx`, `AeSpeakRepliesButton.test.tsx`, `useAeVoiceMode.test.tsx`, `useAeVoiceStart.test.ts` and the packages' `test_voice_log.py`. Same fork branch, after `0376`.

`0378` (2026-11-16) fixes the review findings on `0377`. `useAeVoiceMode` forgets the on state when the chat id changes (no `voice_end` on a chat switch) and uploads `voice_end` with the chat id captured when Voice came on; a mic stopped from outside is no longer uploaded in a chat. `aeVoiceLog.ts` sends only the last two minutes (`VOICE_LOG_WINDOW_MS`, shared with `formatVoiceLog`), measures the 60 000-byte cap with `TextEncoder`, keeps one budget across the automatic reasons (`UPLOAD_MIN_GAP_MS`, 60 s, spent only after `response.ok`, one in flight at a time) and lets `manual` skip it. `AeVoiceMenuRows.tsx` toasts "Voice log sent" only on `sent`; `AeVoiceStartButton.tsx` shows the `voice.start` `AeHint` beside the button again. Server half, outside the fork: `voice_log.py` takes a strict finite `t`, writes with `allow_nan=False` and applies `AE_VOICE_LOG_OWNER` (chown, directory 0700, files 0600); `router.py` charges the rate limit after validation; `deploy/docker-compose.override.yml` mounts `/data/ae-voice-logs` from `AE_VOICE_LOG_HOST_DIR` (`config/server.env.example` documents both). Tests: `aeVoiceLog.test.ts`, `useAeVoiceMode.test.tsx`, `AeVoiceStartButton.test.tsx`, the packages' `test_voice_log.py` and `tests/deploy/test_deploy.py`. Same fork branch, after `0377`.

`0379` (2026-11-16) fixes a regression from `0378`. In `useAeVoiceMode` the chat-id effect no longer clears `wasOn`; it only marks the switch, so a move from a Voice-on chat to a Voice-off chat still stops the mic and logs `voice end`, and only the `voice_end` upload is skipped. Test: `useAeVoiceMode.test.tsx`. Server half, outside the fork: `voice_log.py` range-checks `AE_VOICE_LOG_OWNER` (0 to 2**32-2, else ignored), suppresses `OverflowError` as well as `OSError` in `_own`, skips chown and chmod on a symlink (`follow_symlinks=False`) and opens the log with `O_NOFOLLOW`; `test_voice_log.py` covers both. Same fork branch, after `0378`.

`0380` (2026-11-16) fixes three voice problems found on a phone. Upload: `uploadVoiceLog` makes plain requests from an open page (no `keepalive`, which iOS WebKit drops) with an `AbortController` 10 s timeout so the automatic-upload claim always clears; `useVoiceLogOnHide` sends one keepalive upload on pagehide or visibilitychange to hidden while Voice is on, and a rejected keepalive request is retried once without it; each result is logged as `log upload <reason> <result> <error>` and a `voice_end` result is toasted. `useAeVoiceStart` ignores `onListening` after `release()`, so a synchronous stop no longer uploads `mic_failed`. Meter: `lib/aeVoiceMeter.ts` holds the per-device Level meter setting (default off on WebKit through `isWebKitSpeech`, on elsewhere), shown in `AeVoiceMenuRows` (`VoiceMeterRow`, hint `voice.meter`) in both Voice menus; with it off `ComposerMicButton` opens no second `getUserMedia` or `AudioContext`, drives the bars and `publishVoiceBins` (`syntheticVoiceBins`) from recognizer events, skips the meter deaf reasons, stalls through `createEventStallDetector` (sound heard, then 3.5 s with no result after it ends) and logs `meter on` or `meter off` at take start. Approval: `AeVoicePanel` takes `onApproval` and shows Run it and Decline whenever `approvalActive`, in every phase; `useAeVoiceMode.answerApproval` resolves the card once. Every `submitApproval` caller passes `_meta.source` (`card`, `voice`, `voice_panel`, `hotkey`, `inbox`, `approve_page`; `lib/aeApprovalSource.ts`), and `routes_elicitations.py` logs one INFO line per resolve with the session id, elicitation id, action and the allowlisted source (anything else is `unknown`). Tests: `aeVoiceLog`, `aeVoiceMeter`, `aeVoiceStall`, `aeVoiceLevel`, `ComposerMicButton.meterOff`, `useAeVoiceStart`, `useAeVoiceMode`, `AeVoicePanel`, `AeSpeakRepliesButton`, `AeVoiceStartButton`, the caller tests, and `test_sessions_elicitation_resolve_url.py`. Same fork branch, after `0379`.

`0381` (2026-11-16) fixes the review findings on `0380`. `ComposerMicButton` with the Level meter off recycles a recognizer that shows no soundstart, speechstart or result for 10 s after `audiostart` (`MIC_IDLE_RECYCLE_MS`; `silentRestart`, no `onListeningChange`, log `mic idle recycle`, never `reportDeaf`), at most 6 a minute, then logs `mic idle recycle capped` and stops until the next result; the Level meter setting (`useVoiceMeter`) is a dependency of the meter effect, so a change mid-take opens or closes the second stream. `createEventStallDetector` (`aeVoiceStall.ts`) counts heard only on `speechStart` or a `soundStart` that lasted `EVENT_HEARD_MIN_SOUND_MS` (600 ms) before `soundEnd`, also fires `EVENT_NO_END_STALL_MS` (6 s) after the last sound or speech event with no end event, and its stalls restart silently without the `stalled repeatedly` escalation (the meter path is unchanged). `useAeVoiceMode.sendApproval` marks an approval id answered only after `submitApproval` resolves; a card pending again (the store's rollback) or a rejection forgets the id and logs `approval answer failed`; `approvalOf` matches `AE_SLOT_CAP_POLICY` (`ae_slot_cap`) exactly. `aeVoiceLog.ts`: a throttled `voice_end` upload shows no toast, `useVoiceLogOnHide` uploads with the new reason `page_hidden` against its own 60 s budget, and a keepalive request is retried without keepalive only after a non-abort failure while the page is visible. `routes_elicitations.py` logs the resolve line after `_resolve_elicitation` succeeds, ids as `%.120r`. Server half, outside the fork: `voice_log.py` accepts `page_hidden`. Tests: `aeVoiceLog`, `aeVoiceStall`, `aeVoiceMode`, `ComposerMicButton.meterOff`, `useAeVoiceMode`, `test_voice_log.py` and `test_sessions_elicitation_resolve_url.py`. Same fork branch, after `0380`.

`0382` (2026-11-16) fixes two `AeActionDock.test.tsx` assertions that still expected the resolve body without `_meta.source` (a child prompt answered from the dock sends `source: card` since `0380`). Tests only. Same fork branch, after `0381`.

`0383` (2026-11-16) fixes three voice mic stall findings in `ComposerMicButton` and `aeVoiceStall`. `createEventStallDetector` tracks an open speech (a `speechstart` with no `speechend`, `soundend` or `audioend` since) and gives it `EVENT_OPEN_SPEECH_STALL_MS` (20 s) before the hung-recognizer rule fires, instead of `EVENT_NO_END_STALL_MS` (6 s), because browser takes run with `interimResults` off; `speechOpen()` also holds back the idle recycle. Event-detector restarts are capped at `MIC_EVENT_RESTART_MAX_PER_MIN` (4) a minute, logging `mic stall restart capped` and skipping further event restarts (never `reportDeaf`) until the next result or a new take. `silentRestart` sets `takeStartRef`, so a fresh recognizer after any silent restart has its whole no-audiostart window. Tests cover 12 s versus 21 s of continuous speech, the cap and its reset, and a 4 s audiostart after an event-stall restart. Same fork branch, after `0382`.

`0384` (2026-11-16) lets the desktop app open Dependabot alert pages. `isAeGithubLinkUrl` in `web/src/lib/aeExternalUrls.ts` admits `https://github.com/<owner>/<repo>/security/dependabot` and `.../security/dependabot/<n>` as one more option inside the existing pattern (same owner and repo rules, no query, the same optional fragment, lower case only); nothing else under `/security/` opens. Why: the Admin Center's "Alerts to fix" row offers Open on GitHub for these pages and the host refused them with "URL was not provided by the host". Tests: `aeExternalUrls.test.ts`, `useExtensionHostServices.aeGithub.test.tsx`.

`0385` (2026-11-17) gives child Claude sessions a smaller auto-compact window. The new `omnigent/runner/ae_child_compact_window.py` holds `CHILD_AUTO_COMPACT_WINDOW` (`250000`) and `apply_child_auto_compact_window`, which `_auto_create_claude_terminal` calls on the launch env right after it is built: a session whose init snapshot has a `parent_session_id` gets `CLAUDE_CODE_AUTO_COMPACT_WINDOW=250000`, a parent or standalone session gets nothing and keeps the user's `autoCompactWindow` setting (the variable would outrank it), and a value already in the launch env or the runner env is never replaced. Why: children do short jobs and run best compacting earlier than the lead. Tests: `tests/runner/test_ae_child_compact_window.py`.

`0386` (2026-11-17) fixes the review finding on `0385`: `_auto_create_claude_terminal` read the parent only from the init envelope, but the explicit ensure route (first turn, idle-pane recovery, resume, account relaunch) passes none, so those launches got no cap. `_ClaudeSessionLaunchMetadata` now carries `parent_session_id`, read from the envelope or, with no envelope, from the session snapshot the legacy loader already fetches, and the launch uses it. A parent or standalone session still gets nothing. Tests: `tests/runner/test_app_claude_native_launch_args.py` (`caps_only_a_child_sessions_compact_window`: envelope parent, ensure path with snapshot parent, no parent).

`0387` (2026-11-17) archives a session's side chats with it. The new `omnigent/server/routes/sessions/ae_side_chat_archive.py` finds side chats by their `omnigent.side_chat.source_id` label (one query on the label table) and, from the session PATCH route, archives each one breadth first (nested side chats included, depth capped at 8, each step best effort), marks it with `ae.side_chat.archived_with` naming the archived session, and defers its runner teardown through the same `_spawn_archive_stop` the parent uses (the worktree stays the parent's). Unarchiving the session restores only the side chats carrying that marker and cancels their pending stops, so a side chat archived by hand stays archived; unarchiving a side chat directly clears its own marker. `routes_core.py` gains the call sites. Why: side chats are hidden from the session list, so a side chat of an archived lead kept running unseen and held a working slot (the capacity route and slot cap in `packages/ae_omni_policies` now also skip an orphan side chat through `sessions.drop_orphan_side_chats`, with no patch). Tests: `tests/server/routes/test_side_chat_archive.py` (archive, Undo, hand-archived, nested, cross-replica Undo, unrelated sessions).

`0388` (2026-11-18) fixes the review findings on `0387`. `ae_side_chat_archive.py` now acts on a side chat only when the caller owns it (`make_owner_check` applies the same `LEVEL_OWNER` test as the PATCH route and is `None` when permissions are off), because a reader of a shared session can fork a side chat only they own, and pruning an unowned node skips its subtree. The `ae.side_chat.archived_with` label joins the server-internal labels in `_reject_server_reserved_label_seed` (create and PATCH). `_archive_one` writes the marker before the flag and removes it if the flag write fails. The cascade re-reads the root before each archive and once after, and reverts what it archived when an Undo landed mid-run. Both cascades walk every side chat whatever its state (depth 8, cycle safe): archive any unarchived owned descendant even below a chat archived by hand, restore only chats that are archived and marked with the root, and keep descending through the rest. `side_chat_ids` logs a warning once when the store has no label table. Tests: `tests/server/routes/test_side_chat_archive.py` (ownership with two users, reserved label, Undo race, failed flag write, walk-through, direct unarchive, stops keep the worktree).

`0389` (2026-11-18) closes two follow-ups from the `0387` review. The archive and restore walks in `ae_side_chat_archive.py` now descend through a side chat whose own write raised (each child is still checked on its own), so one store error no longer leaves its nested side chats running. The fork route calls `refuse_side_chat_of_archived`, which answers 400 with "This chat is archived. Unarchive it to open a side chat." when `side_chat` is asked of an archived source, because the archive cascade runs only at archive time and a side chat opened later would run unseen with nothing to stop it.

`0390` (2026-11-18) fixes the review findings on `0389`. A failed read or ownership check on a side chat now prunes its subtree (`_load_owned`), and only a write failure after ownership was established walks on, so a permission-store error never carries the walk past an unknown owner. A failed re-read of the archived root stops the walk. The fork route now calls `archive_side_chat_if_source_archived` after a side chat is committed: the cascade reads side chats only after the archive commits, so either it sees the fork or this re-read sees the source archived, and then the new side chat is archived under the same root, stopped and refused. The archived-source refusal now runs before the agent-binding check.

`0391` (2026-11-18) keeps the new chat composer's Start button inside the card on a phone. The in-session composer already sheds controls in tiers when its action row cannot fit (`data-tight` hides the mic, `data-tighter` hides the roles preset, from `0212`), but the new chat landing in `web/src/shell/NewChatDialog.tsx` never carried those classes, so at 390 px the voice start button with its menu, the mic and the roles preset needed 406 px of a 340 px row and the Start button sat 66 px past the card's right edge. The landing now wraps the roles preset in `COMPOSER_TIGHTER_WRAPPER_CLASS` and gives the mic `COMPOSER_TIGHT_MIC_CLASS`; the existing measure picks the tiers. At 390 and 430 px the row now ends inside the card.

`0392` (2026-11-18) keeps an iPhone or Safari voice take alive while the user is talking. With `interimResults` off, WebKit sends no `soundstart` or `speechstart` before the final, so `ComposerMicButton`'s 10 s idle recycle (Level meter off) saw no activity, `eventStallRef.speechOpen()` was never true, and `silentRestart()` aborted the old recognizer and discarded the utterance. `build()` now sets `interimResults = isWebKitSpeech()`; `handleResult` already treats interim results as recognizer activity and appends and recycles on finals only. The idle recycle calls `silentRestart(true)` (stop, then the late-final window). `logVoice` records `speechSynthesis` speaking and pending at `mic start browser` and `mic idle recycle`, and `mic old end` and `mic old error` for replaced recognizers. Tests: `ComposerMicButton.meterOff.test.tsx` (stop not abort with no events, interims with the final at 12 s, Chrome keeps interim off).

`0393` (2026-11-18) fixes the review findings on `0392`. The late-final window that `replace(true)` gives a stopped recognizer (stop watchdog and idle recycle) is now `MIC_STOP_WATCHDOG_MS` (4 s) instead of 1 s, so an iPhone that flushes the final 2 to 4 s after `stop()` still delivers it once. `replace()` removes both the `end` and `error` logging listeners when either fires. Tests: the meter-off fake recognizer reports interim results only when `interimResults` is true (as WebKit does), a new test recycles mid-utterance and delivers the old recognizer's final 2 s later exactly once, and the late-window tests in `ComposerMicButton.test.tsx` use 4 s.

`0394` (2026-11-18) fixes a restart race in `ComposerMicButton`. WebKit's speech server aborts a recognizer started while the old one is still stopping, and the old one's error handler then aborts whatever recognizer is current, killing the new one at once (audiostart and audioend in the same millisecond, then error `aborted`), which paused Voice mode. On WebKit (`isWebKitSpeech`), `silentRestart` now starts the new recognizer only after the old one fires `end`, capped at `MIC_OLD_END_WAIT_MS` (1500 ms, log `mic old end wait capped`); the late-final window is unchanged, a stopped or disabled take starts nothing, and other browsers start at once. An `aborted` error within `MIC_RESTART_ABORT_WINDOW_MS` (500 ms) of a restart's start retries once (log `mic restart aborted`), then calls the take deaf, never a user pause. `handleError` and the old-recognizer error log carry the event message (120 chars). Tests: `ComposerMicButton.meterOff` (end ordering, cap, abort retry, message, Chrome immediate) and `ComposerMicButton.stall` (recycle after a final waits for end). Same fork branch, after `0393`.

`0395` (2026-11-18) fixes the review findings on `0394`. `ComposerMicButton` gets a `userStop` hook (set by the recognizer effect) that toggle, Esc, the disable effect and `controller.stop` call first: while a restart waits for the old recognizer's end it cancels the pending start, clears `silentStartRef` and ends the take (listening false, no 4 s stop watchdog), and `go()` also bails on discarding, transition or a dropped Voice take. A restart that replaces a never-started recognizer waits on the real previous one (`neverStarted`/`waitingOn`), and a detached recognizer's end is recorded in `endedRecognizers`. The abort retry now needs WebKit, `listeningRef`, not disabled and not discarding, is limited to once per take (reset by a new take's start, not by every silent restart), and `silentRestartAt` is cleared by a result or a user stop. Tests in `ComposerMicButton.meterOff.test.tsx`.

`0396` (2026-11-18) stops the Voice mode prime from holding the iPhone's audio session. On WebKit, `primeVoicePlayback` (`lib/aeSpeakReplies.ts`) no longer speaks its zero-volume utterance when the reply voice is the cloud voice, because that utterance stayed `speaking` for about 10 s and the recognizer started meanwhile heard nothing ("No speech detected"). The cloud speaker's `prime()` releases its audio element after the silent clip. For a device voice, `ComposerMicButton` starts the recognizer through the new `whenSynthIdle` helper, which polls every 100 ms and after 1.5 s cancels the synthesizer and starts anyway. Other browsers are unchanged. The Voice panel's sheet also shows Run it, Decline, the keyboard button and End in one row.

`0397` (2026-11-18) fixes the review findings on `0396`. `ComposerMicButton` now ends the take when a stop (toggle, controller stop, Esc, disabled) arrives while the WebKit mic start waits in `whenSynthIdle`, so the mic no longer starts afterwards. Restart, the start watchdog and `replace` drop a pending wait first, a stale wait callback bails if its recognizer was replaced, and a start that ran at once leaves no cancel behind. `whenSynthIdle` (`lib/aeSpeakReplies.ts`) waits only while the silent prime is speaking (a module flag set in `primeVoicePlayback`, cleared on its end, error, cancel or after 12 s) and never cancels a real reply. Tests cover stop, restart and unmount during the wait, a real reply speaking, and the Voice panel sheet controls.

`0398` (2026-11-18) makes the child auto-compact window reach family children. `0385` and `0386` keyed on `parent_session_id`, but chats made by the ae `create_session` tool never set it; their lead lives only in the `ae.orch` label, so a live child launched without `CLAUDE_CODE_AUTO_COMPACT_WINDOW`. `ae_roles.is_family_child(labels, parent_session_id)` now holds the rule once (a parent id is a child; else a fork label `omnigent.fork.source_id` is not; else `ae.orch` that is neither empty nor `1` is), `_is_child` calls it, and `_ClaudeSessionLaunchMetadata.is_family_child` carries it from both the init envelope and the legacy snapshot loader into `apply_child_auto_compact_window(is_family_child=...)`. Leads, standalone chats (`ae.orch` `1`) and forks keep the setting; a value already in the launch or runner env still wins. Tests: `tests/runner/test_ae_child_compact_window.py` (the six launch cases), `tests/runner/test_app_claude_native_launch_args.py` (envelope and ensure paths with labels, plus the legacy projection).

`0399` (2026-11-18) releases the cloud voice's audio element before Voice mode starts the microphone again on WebKit. After a reply played through the shared `<audio>` element, the element was only paused with its source still loaded, so iOS kept the audio session and every later recognizer got no audio ("No speech detected") until Voice ended; the same hit a spoken "run it" on the approval card. `createCloudSpeaker` (`lib/aeCloudVoice.ts`) now fully releases the element (pause, remove `src`, `load()`) on a stop, a barge-in and a play error, as well as when the queue drains, and gains `releaseForMic()`, which releases it unless a reply is still speaking and returns the settle time left. `whenSynthIdle` (`lib/aeSpeakReplies.ts`), the one place every mic start passes through (the approval phase included), calls it through the new `registerCloudReleaser` hook (registered in `hooks/useAeSpeakReplies.ts`) and waits `MIC_AUDIO_SETTLE_MS` (150 ms) before the recognizer starts; a cancelled wait never starts it. The element instance is kept, so the tap-unlock stays, and the next sentence sets `src` again. The release is logged as "audio released before mic". Chrome and other non-WebKit browsers are unchanged.

`0400` (2026-11-18) fixes the review findings on `0399`. `releaseForMic` (`lib/aeCloudVoice.ts`) no longer returns 0 until something was released: it releases whatever clip the element holds whenever no real reply is speaking, so the prime's silent clip is freed at the first mic start, and the prime's own later release goes through `releaseElement()` and records the release time, so the settle applies; a prime still mid-play at mic start gets the full settle. The "audio released before mic" log line prints only when a release ran. `whenSynthIdle` (`lib/aeSpeakReplies.ts`) re-checks when the settle timer fires: if a real reply is now speaking (the speaking probe is the new optional second argument of `registerCloudReleaser`), the mic start waits, polling every `MIC_SYNTH_POLL_MS`, until the reply ends, then releases and settles again, and a cancel at any point stops it. Tests now assert the `load()` count at the moment the mic callback runs through the real registered releaser, the prime then release path, a reply during the settle, the settle remainder under fake timers and a desktop Safari case.

`0401` (2026-11-18) fixes a flaky test from the CI run on `0399` and `0400`. In `AeSpeakRepliesButton.test.tsx`, "Read last reply uses the picked cloud voice and the picked speed" recorded every request except the voice list and then expected exactly one, so any other request that landed while the test ran (a late voice-log upload from an earlier test in the same file) made it fail with two. The fake now records only the speech request (`/v1/ae/tts`), and the assertions on its body (text, voice, rate) are unchanged. No app code changed: neither the cloud audio release nor the releaser registration makes a request.

`0402` (2026-11-18) keeps a harness compaction's spinner through turn ends. Claude Code can run an automatic compaction in the background: the PreCompact hook posted `external_compaction_status` `in_progress`, the turn's Stop came seconds later, and `withoutSettledCompactionSpinners` (`web/src/store/chatStore.ts`) deleted the spinner because the settled turn owned it, so the token-defrag strip hid after `QUIET_STOP_MS` while the compaction ran for minutes more. `_publish_compaction_in_progress(session_id, *, background=False)` now adds `"background": True` when `routes_events.py` republishes the harness edge (server-run compaction payloads are unchanged), `CompactionInProgressEvent` documents the field, and the page threads it through `events.ts`, `sse.ts`, `blocks.ts` and `blockStream.ts` onto the `compaction_loading` block. `withoutSettledCompactionSpinners(blocks, responseId, { includeBackground })` skips background blocks on a turn settle; the explicit Stop path passes `includeBackground: true`; `compaction_completed` (marker) and `compaction_failed` already clear every loading block. `AE_DEFRAG_STALE_MS` was already 15 minutes and the estimate eases to 97%, so the strip holds near the top. Tests: `tests/server/integration/test_sessions_compact.py` (background flag on the harness edge, none on a server-run publish), `web/src/store/chatStore.test.ts` (the spinner survives a turn end plus a mid-compaction user message and becomes the marker on completed; Stop removes it; a non-background spinner is still removed on settle), `web/src/lib/sse.test.ts`.

`0403` (2026-11-18) fixes the review findings on `0402`. A background spinner could stay forever when the harness never reported completed or failed (Esc during a Claude Code auto-compaction, a crash, a failed OpenCode compaction), so `withoutSettledCompactionSpinners(blocks, responseId, nowMs)` now also drops a background spinner whose `startedAtS` is older than `AE_BACKGROUND_COMPACTION_STALE_MS` (15 minutes, defined in `web/src/lib/aeTokenDefrag.ts`, with `AE_DEFRAG_STALE_MS` now equal to it) on any turn settle; a spinner with no `startedAtS` counts as fresh. `withoutEndedBackgroundSpinners` removes background spinners that a persisted `compaction` marker proves ended (a completion missed in a stream gap) on the cold bind, the reconnect and the gap-recovery paths. The explicit Stop path now removes every `compaction_loading` block (a reloaded spinner has no owning `responseId`), so the `includeBackground` option is gone. The `routes_events.py` comment no longer claims the harness always brackets the compaction. Tests: `web/src/store/chatStore.test.ts` (stale cap, snapshot path keeps a fresh spinner, `compaction_failed`, reconnect marker, Stop with a mismatched or null `activeResponse`).

`0404` (2026-11-18) fixes the fix-check finding on `0403`. `_publish_compaction_in_progress` kept a compaction's `started_at` until completed or failed, so after a harness lost its end edge (Esc, a crash) the next compaction published the old start and the page's 15-minute cap dropped its spinner while it ran. A recorded start older than `_COMPACTION_START_STALE_S` (900 s, the page's cap) is now replaced with the current time. Tests: `tests/server/integration/test_sessions_compact.py` (`test_stale_compaction_start_is_not_inherited`; the anchor-reuse test seeds a start a minute back instead of 123).

`0405` (2026-11-18) regenerates `openapi.json` for the `background` field `0402` added to `CompactionInProgressEvent`, so `tests/server/test_openapi_drift.py` passes.

`0406` (2026-11-18) pins the iOS audio session to `play-and-record` while Voice mode is on, because after the first cloud reply WebKit speech recognition heard "No speech detected" on every later start. New `web/src/lib/aeAudioSession.ts` (WebKit and `navigator.audioSession` only, feature-detected, no-op elsewhere) is entered by `setVoiceOn` and the new-chat arm in `aeVoiceMode.ts`, re-asserted before each mic start in `ComposerMicButton.tsx` and when the cloud speaker goes idle in `aeCloudVoice.ts`, and restored when Voice mode ends. The Voice panel (`AeVoicePanel.tsx`) no longer shows the heard text under the ring, since the composer draft holds it.

`0407` (2026-11-18) fixes the review findings on `0406`: the audio session was released when the new-chat start page unmounted, one module flag covered every chat, and a plain `getVoiceSnapshot` read pinned the session. `aeAudioSession.ts` is now a reference count: `useAeVoiceMode` enters when a mounted chat's Voice is on and leaves in its cleanup, so two Voice chats or a remount never restore early and leaving a Voice chat restores. `aeVoiceMode.ts` no longer enters or leaves (`getVoiceSnapshot`, `setVoiceOn` are side-effect free). The start tap (`armVoiceForNextChat`, and the Voice switch in `AeSpeakRepliesButton.tsx`) takes a pending hold inside the tap; the chat's hook releases it after it has entered, and it expires after 30 seconds if no chat adopts it. The Voice panel needed no change: the new-chat composer still holds the draft in `preparing`.

`0408` (2026-11-18) reactivates the iOS audio session before a WebKit recognizer starts: WebKit (iOS 18, `MediaSessionManagerCocoa::sessionWillEndPlayback`) sets the session inactive when an `<audio>` clip longer than 0.95 s ends, and speech recognition never reactivates it, so later takes heard "No speech detected". `aeCloudVoice.ts` marks the session on a long clip's `ended` (not on stop); `reactivateAudioSessionForMic` in `aeAudioSession.ts` opens a throwaway `getUserMedia` stream (every resolved one calls `tryToSetActive(true)`), stops its tracks, clears the mark and logs, with a 1500 ms cap. `ComposerMicButton.tsx` awaits it before each WebKit `recognition.start()` (the toggle path and `silentRestart`), re-checking the replaced, stopped, disabled and discarding guards after the await. The approval row's keyboard button in `AeVoicePanel.tsx` takes the `icon-sm` size so it matches the `h-7` text buttons.

`0409` (2026-11-18) fixes the review findings on 0408. The `silentRestart` reactivation await in `ComposerMicButton.tsx` now registers a `cancelPendingStart`, so Esc, a controller stop or a disabled composer during the 0 to 1.5 s window ends the take through `userStop` instead of leaving it listening with no recognizer. The not-live branch resets `silentStartRef` only when its recognizer is still current, so a newer restart keeps its own flag. `reactivateAudioSessionForMic` snapshots a mark counter and clears the mark only when no newer mark arrived during the call. The stall clocks and the no-audiostart allowance restart at the real `start()`, after the await. The 1.5 s soft timeout now only logs; the start keeps waiting for the throwaway `getUserMedia` to settle up to `REACTIVATE_HARD_CAP_MS` (5 s), because a stream that arrives after the recognizer started becomes the newest capture on iOS and steals its input. Past the hard cap the start goes ahead, and a stream that then arrives has its tracks stopped and signals `onLateReactivationStream`; the mic button does one silent restart unless the take was stopped, disabled or discarded, and the log says `reactivate late stream, restarting mic`. The voice log field `reactivated=` is now `reactivatePending=`.

`0410` (2026-11-18) moves Voice mode on iOS off `webkitSpeechRecognition` onto the existing server dictation path. New `web/src/lib/aeVoiceServerStt.ts` holds `isIosDevice()` (the iPhone, iPad and iPod user agents, or a Macintosh that reports more than one touch point; not desktop Safari), the per-device `omnigent:ae-voice-server-stt` setting (default on for iOS, hidden and off elsewhere) and the shared AudioContext a Voice tap unlocks (`unlockVoiceAudioContext`, called next to `primeVoicePlayback` in `useAeVoiceStart.ts`, `AeSpeakRepliesButton.tsx` and the restart taps in `useAeVoiceStart.ts` and `useAeVoiceMode.ts`). In `ComposerMicButton.tsx` the toggle takes the server path when `voiceServerRef` is set and the start came from the Voice controller (`controllerStartRef`), so manual taps keep the browser path; `startPath()` and `restart()` agree. `dictation.ts` skips the 16 kHz hint on iOS, awaits `resume()` for at most 500 ms, reuses the shared context (disconnecting and suspending it between takes), exposes `stream`, reports a per-chunk `onLevel`, logs mic and socket timings, first sound, track mute and unmute and the take's counts, and has an opt-in deaf check (`DEAF_SILENT_MS`, 4 s of all-zero audio or a muted track) that reports `onDeaf`. The component restarts such a take once without telling Voice mode, then reports `onListeningChange(false, "deaf")`. The meter on a Voice server take drives its bars from `onLevel` and never calls `getMicStream`. `AeVoiceMenuRows.tsx` gets the `VoiceServerSttRow` switch (hint `voice.server_stt`), and the Voice sheet's keyboard button uses `icon-sm` with a centered row so it matches End. No server change.

`0411` (2026-11-19) fixes the review findings on 0410. In `web/src/lib/dictation.ts` the deaf check now fires only while no non-zero Int16 sample has ever arrived in the take (after `DEAF_SILENT_MS` from the take's start; a context whose state is not `running` at that check is logged as `dictation deaf ctx`), or when the track has stayed muted; once any non-zero sample arrives the take is never deaf, because iOS voice processing can send exact zeros in a quiet room. `lastSoundAt` is gone. With no tap-made shared context on iOS (an auto-arm or chat switch), `DictationSession.start` logs `dictation ctx not unlocked` and, when the context it made or resumed is still not running, logs that state; `resumeVoiceAudioContext()` in `aeVoiceServerStt.ts` resumes an existing shared context without making one, and `useAeVoiceMode` `startMic` calls it. In `ComposerMicButton.tsx` `voiceServerRef` also holds while `useServerInfo()` is still `"loading"` on iOS (setting on), so a Voice tap then uses the server, not the deaf `webkitSpeechRecognition`; `toggle()` checks `voiceServerRef` for a Voice start, so `startPath()` and `restart()` agree. A controller stop during a quiet deaf restart now clears `listeningRef` and the listening state, and a start right after it revives the connecting restart as the new take (clearing the withdraw flag) instead of being swallowed. Tests: stop, then stop and start, during the quiet restart; a failed restart; `serverDeafRestartsRef` reset on the next controller start; loading server info on iOS; a take that never heard a sample is deaf, a take with one tiny sample then long zeros is not, and a suspended context is deaf; a punctuated "Run it." final approves. Unmounting `ComposerMicButton` while a server take (or a quiet deaf restart) is still connecting now marks the take abandoned (`mountedRef`): when `DictationSession.start()` resolves it is cancelled (tracks stopped, socket closed) and `dictation start after unmount, cancelled` is logged; tests cover both cases. The three browser-path iOS test files set the Transcribe on the box setting off, since an unset server info now routes iOS Voice starts to the server.

`0416` (2026-11-19) stops Claude Code's background auto precompute from showing the compaction strip. Claude Code fires the PreCompact hook with `trigger=auto` when it starts precomputing a summary at about 85% of `autoCompactWindow`, and applies it only when context reaches the window (`SessionStart source=compact`), possibly never; the forwarder treated every PreCompact as `in_progress` and patch `0402` kept it as a background strip, so the strip eased to about 97% and hung. `ClaudeHookRecord` now carries `trigger` (parsed from the hook payload), `_compaction_status_for_record` returns `in_progress` for PreCompact only when the trigger is not `auto` (manual `/compact` is synchronous and keeps the strip), and the pending-token mint is keyed on the PreCompact event itself so an auto PreCompact still mints the token and the boundary persists exactly once on completion. Tradeoff: if the precompute is not ready at the threshold and Claude compacts synchronously, the strip does not show for those seconds; the marker and ring still land. Tests in `test_compaction_hooks.py` cover auto (no status, token minted, one boundary on completion) and manual (still `in_progress`).

`0417` (2026-11-19) fixes the review findings on 0416. `_PendingCompaction` carries the `trigger` of the PreCompact it was minted from (persisted in `compaction_forwarder.json`; `_note_precompact` takes it from `record.trigger` in both the prescan and the hook phase). A refused manual `/compact` ("Not enough messages to compact.") no longer arms `pending_compaction_dismiss_seq` when the pending token is an `auto` one: that token is Claude's background precompute, which raised no spinner and may sit unused for hours, so the dismissal would post a spurious `failed`. `ClaudeHookRecord.trigger` keeps only `auto` and `manual` (empty, missing, non-string and unknown values parse to `None`; the status mapping is unchanged). The stale `PreCompact` comment in `bridge.py` now says only a non-auto PreCompact drives the spinner. Tests: auto token then a transcript `isCompactSummary` (no SessionStart hook) persists once; auto PreCompact plus `SessionStart source=compact` in one poll persists once; an auto token then a manual `/compact` gives one `in_progress`, one `completed` and one boundary; trigger parsing for `auto`, `manual`, empty, missing, non-string and unknown; the pending trigger round-trips through the state file; the "no status posted" auto test now waits for a late post before asserting.

`0418` (2026-11-19) adds the forwarder-level test for the 0417 refusal path. `test_refused_compact_arms_dismissal_only_for_manual_token` (`test_compaction_hooks.py`) runs `_forward_available_items` on a refused `/compact` transcript: with a pending `auto` token `pending_compaction_dismiss_seq` stays `None` and no compaction status is posted; with a `manual` token it is armed to seq 1. Reverting the `refused.trigger != "auto"` condition fails the auto case. The long comment line above the `PreCompact` hook in `bridge.py` is wrapped. No behaviour change.

`0421` (2026-11-19) speeds up Voice mode turns. `SERVER_STT_GRACE_MS = 1000` in `web/src/lib/aeVoiceMode.ts` is the send pause when `controller.startPath()` is `"server"` (the box transcription path, which already waited 1.6 s of silence); `useAeVoiceMode` reads it for both grace timers (the normal send and the question-card custom answer), and the browser path keeps `GRACE_MS` 2000. `DictationSession.start` opens the WebSocket and the mic together (`Promise.allSettled`); when either half fails the other is closed (mic tracks stopped, socket closed) and the mic's error surfaces first. `RESUME_MS` goes 300 to 100: it only delays the mic after the chat unmutes, and the echo guard (`ECHO_TAIL_MS`) separately covers the tail of the reply. `useAeSpeakReplies` logs `reply first text` once per turn. The matching out-of-tree change in `tts.py` keeps one lazily made `httpx.AsyncClient` (keepalive 60 s) for Azure; `reset()` drops it and closes it. Tests: server path sends at 1 s and browser at 2 s; the three start failure paths; two `synthesize` calls share one client and `reset()` closes it.

`0422` (2026-11-19) fixes the review findings on 0421. `useAeSpeakReplies` logs `reply first text` with its own `replyTextLogged` flag (reset at each send), so a turn whose Working on it cue spoke first still logs it, once. `AeMicController` gains an optional `takePath()` (`ComposerMicButton`: `server` only while a server take is connecting or live); `useAeVoiceMode` picks the 1 s grace from it instead of `startPath()`, so a browser take on an iPhone with the server setting on (a manual tap, a fallback) keeps 2 s. `DictationSession.start` fails fast: a mic failure closes the socket and rejects at once, a socket failure rejects at once and stops the mic stream whenever it later resolves, and the mic error wins when both fail. Out of tree, `tts.py` rebuilds the shared client when the running loop differs from the one that made it, retries once with a fresh client on a non-timeout `httpx.TransportError`, never retries a status refusal, maps `RuntimeError` to `TtsUnavailable`, uses explicit `httpx.Limits` (100 / 20 / 60 s), and `reset()` keeps its close task in `_closing` (handed to the client's loop from another thread; dropped when that loop is gone, which is safe because the sockets die with it). Tests cover each case.

`0423` (2026-11-19) stops telling agents to call `ask_judge`. `_JUDGE_LINE` in `ae_roles.py` is removed, with the `judge` flag `resolve_roles` set from `decision_status`, the helper marker `ae_helper_judge` (`HELPER_JUDGE_KEY`) and `_judge_available`; the lead's roles block and the helper notice no longer mention the judge, and `_tools` and `append_roles` render without it. A replay of real calls showed the per-choice call costs about 146 output tokens plus an extra step, against about 28 for an inline decision, with no better quality. Tests: `tests/inner/test_ae_roles.py` (the helper notice and the roles block never carry the judge line, with or without the old flags). The `ask_judge` tool, `agent_judge.py`, the route, `decision_status` and the shadow log are untouched (`docs/features/decision-advisor.md`).

`0424` (2026-11-19) polishes the Voice mode looks. The phone sheet in `AeVoicePanel.tsx` becomes car mode: the orb is gone from the sheet (`AeVoiceRing.tsx` stays), the sheet takes the state tint with a 3 px top border in the state colour, and it shows the level bars (listening only) with the keyboard and End buttons on one top row, a 30 px state word (`SHEET_LABEL` shortens Working on it to Working and Speaking, tap to stop to Speaking), the sub line (two lines, fixed height) and one 56 px button per phase (`data-testid="ae-voice-action"`): Send now (listening, disabled until something is heard), Stop (disabled while thinking or preparing, solid while speaking), Play the reply, Listen again or Start the mic; the Run it and Decline pair takes its place while an approval is pending. `useAeVoiceMode` gains `sendNow()`, which clears the grace timer and sends a non-empty draft at once (nothing while the voice is muted); `ChatPage` passes it as `onSendNow`. The desktop bar wraps its sub line to two lines (heard words and the spoken caption in the foreground colour), and shows key hints before End in a group that appears only in a container 560 px or wider (`barHints`, `micChordKeys` for the Mac label): listening shows `Enter` send and `Esc` end, speaking shows the mic chord stop (the existing hotkey barge-in, patch 0354) and `Esc` end, other phases show none. New `web/src/lib/aeVoiceKeys.ts` decides the keys: on desktop Enter sends the heard draft while listening (it used to end the take and leave the draft unsent), and Esc ends Voice mode (the draft stays) while listening or speaking, never while the chat is working, a dialog, menu, listbox, slash or mention menu or the /btw overlay is open, with Voice mode off (the dictation discard stays) or on the phone sheet. `ComposerMicButton` gains `onTakeKey`, called first on Enter and Esc during a take; `ChatPage` also listens in the capture phase so Esc works while the mic is not listening. Tests: the big button per phase, `sendNow` (draft, no draft, muted), the hints per phase and the Mac chord, `voiceKeyAction` for every phase and guard.

`0425` (2026-11-19) fixes the review findings on 0424. `lib/aeVoiceKeys.ts` gates Enter like Escape (not while the chat works, nor with a dialog, menu or listbox open) and adds `isComposerKeyTarget`, so both keys act only from the composer text box or the page, never from a button, link, other field, terminal or editor. `ChatPage` returns `handled`, `skip` or null to the take key hook; Esc ending Voice mode is fully consumed, Enter on a focused control is left to it, and Enter that cannot send (no draft, a card pending) falls through to the old end-the-take behavior. `useAeVoiceMode.sendNow()` returns a boolean, checks `canSend` before clearing the grace, stops the take first, sends the settled draft once its last final arrives (or after `SEND_NOW_CAP_MS`, 1.5 s), and a synchronous `sendLock` in `send()` stops a double send. `AeVoicePanel.tsx`: outline buttons and the 30 px state word use dark and light safe shades, the narrow desktop bar moves Run it and Decline to their own row, the Enter hint hides while a card waits (`cardPending`), and the disabled Stop is `aria-disabled`, named "Stop (nothing playing yet)" and out of the tab order. Tests cover the key scoping end to end in `ChatPage.composer.test.tsx`.

`0426` (2026-11-19) fixes the fix-check findings on 0425. `useAeVoiceMode` ends the Send now settle (`endFlush`, `sentNowTake` reset) when the chat changes or the hook unmounts, and `finishFlush` sends only in the chat it started in (`flushChat`) and only while Voice mode is on, so a switch mid-settle no longer sends the new chat's draft or swallows Enter for 1.5 s. `ChatPage` returns `skip` for Esc from a terminal, editor or button, or with an overlay open, so `ComposerMicButton` no longer discards the take and reverts the draft there.
`0427` (2026-11-20) three Voice mode polish fixes from a phone test. `AeVoicePanel.tsx`: the sheet takes the composer card's top-corner radius (`rounded-t-[calc(1rem-1px)]`) so its coloured top border follows the curve in a chat and on the new-chat screen; the disabled working-phase Stop keeps its `aria-disabled` state, name and tab order but uses the speaking Stop's shape with a dimmed state-colour fill (`SHEET_DIM`), so it no longer looks like plain text and does not change size when speaking starts. `lib/dictation.ts`: on iOS with a shared tap context, `DictationSession.start` begins `resumeCapped` at t0 alongside the mic and the socket and awaits it afterwards, logging `dictation ctx resume <n> ms`; other paths are unchanged. `dictation.ios.test.ts` asserts the resume is called before the mic resolves.
`0428` (2026-11-20) fixes the review findings on 0427. `AeVoicePanel.tsx`: the sheet radius is `rounded-t-[calc(var(--radius-2xl)-1px)]` so it tracks the composer card's token (0.9rem here, not 1rem); the speaking Stop uses `dark:text-amber-950` so it reads on the bright dark-mode amber. `AeVoicePanel.test.tsx` asserts the working-phase Stop's dimmed fill, text, size and no outline classes, and the speaking Stop's dark-mode text. Declined: suspending the shared iOS context when a start fails after the early resume, because a context suspended outside a tap may not resume, and the retry and playback rely on it.

`0429` (2026-11-20) sends the team and roles notice once per Claude session instead of with every prompt. The server still attaches it to every user message, and a prompt typed or woken mid-turn went through `enqueue_session_message` and got it a second time (47 of 456 turns in one week). The `framework-context` hook in `hook.py` now hashes the notice without its per-turn `- Lead:` line and keeps `{hash, session_id, prompts_since_full}` in `framework_context_state.json` in the bridge dir. It sends the full block (also written to `framework_context_last.txt`) on the first prompt, when the hash or the Claude session id changes, and on every 20th prompt as a drift refresh that never lands in the same turn as another full send (the Stop hook closes the turn). Every other prompt gets one line: `Omnigent notice v<hash8> still in force; preset <X>; Lead: you, on <model>.` A new `framework-context-session-start` hook in `bridge.py` clears the state on every SessionStart source and, on compact or resume, re-emits the last full block as context. `render_team_notice` opens the block with "Replaces any earlier notice." (`NOTICE_PREFIX` in `ae_roles.py`, which is how the hook finds it in a joined context file), `claude_native_executor.py` writes it after any other notice, and the auto paragraph in `ae_team.py` is shorter (768 to 598 characters) and says "this chat". No rule was removed: `tests/inner/test_ae_notice_golden.py` pins every rule substring in each mode (auto, solo, team, lead picks, helper, reviewers with the Security instructions), and `test_framework_context_gate.py` covers the hook.

`0430` (2026-11-20) fixes the review findings on 0429. A rewind or fork fires no `SessionStart`, so `hook.py` records the transcript's line count and last message uuid at each full send and sends in full again when the transcript is shorter or no longer holds that uuid. When auto collaboration is switched off after a full send, the model gets one `Omnigent notice withdrawn: auto collaboration is off for this chat.` line and the state resets, so switching it back on sends the full block; `claude_native_executor.py` now writes an empty `pending_framework_context.txt` when a message carries no notice, so the hook can tell that from a prompt typed into the pane (no file). `ae_team.py` keeps "routine work does not need a team" in the auto paragraph. An Esc interrupt fires no `Stop`, so the hook clears `full_in_turn` when the transcript shows `[Request interrupted by user` after the send, or the send is older than 30 minutes (`FRAMEWORK_TURN_STALE_SECONDS`); the Claude hook payload carries no prompt id to key it to. State is read, decided and written under an `fcntl.flock` on `framework_context.lock`, and a lock error sends in full. The marker drops its `preset` clause when the notice names none. `test_ae_notice_golden.py` now checks a preserved baseline (the old auto paragraph kept whole, each phrase with its listed equivalents) and fails if "routine work does not need a team" is dropped; `test_framework_context_gate.py` adds tests for rewind, withdrawal and re-enable, interrupt, stale flag, locking, corrupt state and the marker format. Both files now run in `upstream-smoke`. Limit: a rewind is seen only when the transcript file shrinks or loses the recorded uuid; Claude Code appends to the file on a rewind, so a rewind to a point whose later messages stay in the file is not detected until the refresh on the 20th prompt.

`0431` (2026-11-20) fixes the check findings on 0430. `hook.py`: the every 20th prompt refresh uses the computed `in_turn` (cleared by an interrupt line or a stale send), not the saved flag. The withdrawal line now needs a positive signal: `orchestration.py` attaches `framework_notice_off_block()` (`source_metadata` `ae_notice_off`) in both user-message paths when `team_notice` is `None`, `claude_native_executor.py` writes `CLAUDE_NOTICE_OFF_MARKER` into the context file for it, and the hook withdraws a sent notice only on that marker; an empty or missing file (pane-typed, queued or system prompt) leaves the gate alone. The executor again writes no context file when there is nothing to add. New tests cover the interrupt just before the boundary, the pane-typed and empty-file cases, and the marker helper.

`0432` (2026-11-20) adds `allow-downloads` to the sandbox of the frame an extension page runs in (`ExtensionViewHost.tsx`). The Admin Center's Download button on a social post picture clicks a blob link with `download`; the `allow-scripts`-only sandbox dropped that save with no message, so the button said "Downloaded" and no file was written. The frame stays opaque (no `allow-same-origin`, no popups).

`0433` (2026-11-20) folds a long approval message to about three lines. The generic approval card printed the whole policy message (often 15 lines), which pushed Approve and Reject off a phone screen. `AeClampedMessage.tsx` now wraps the message in `ApprovalCard.tsx`: over 200 characters or more than 3 lines it shows three lines (`line-clamp-3`) with a Show more and Show less toggle, and Approve and Reject stay directly under it; a short message renders as before. The same patch fixes the slot cap ask falling back to plain text: the policy engine joins each ask reason as `<policy name>: <reason>` (`engine.py`), so `parseAeSlotsFull` saw `ae_slot_cap: Slots full: ...` and failed its headline match; it now drops that prefix. Tests: `AeClampedMessage.test.tsx`, `aeSlotsFull.test.ts` and `ApprovalCard.test.tsx`.

`0434` (2026-11-20) fixes the review findings on 0433. `AeClampedMessage.tsx` no longer guesses from character and line counts: the message always carries `line-clamp-3` while collapsed, and the Show more toggle appears only when the clamped text overflows (`scrollHeight` above `clientHeight`, measured in a layout effect and on resize), so a wide screen or a short message shows none. Whitespace handling is the same open and closed and trailing newlines are trimmed. The toggle is 24px tall with a focus ring. It carries no `aria-expanded` or `aria-controls` because the fold is visual and the full text stays in the accessibility tree; it is not `aria-hidden`, which must not sit on a focusable element. A new message folds again. Tests: `AeClampedMessage.test.tsx` fakes the measured sizes for the overflow and no-overflow cases.

`0435` (2026-11-20) folds a long approval message on two more surfaces. `AeClampedMessage` (0433 and 0434) wrapped only the pending chat card; the responded chat card in `ApprovalCard.tsx` and the standalone `ApprovePage.tsx` still printed the whole policy message, so both now use it: three lines with a Show more toggle when the text overflows, unchanged when it fits. `ApprovePage` joins the `web-test` list in the `justfile`. Tests: `AeClampedMessage.test.tsx` (responded card) and `ApprovePage.test.tsx` fake the measured sizes for the overflow and fits cases.

`0436` (2026-11-21) keeps a prompt suggestion to the offered phrase. When the reply offered a phrase (`Say "draft it" and I'll ...`), the Haiku side call sometimes echoed the whole sentence; its prompt now asks for the phrase alone, and `_clean_line` in `ae_prompt_suggest_core.py` keeps only the quoted phrase when the rest of the line is empty or speaks as the assistant.

`0437` (2026-11-21) sends the agent's browser snapshot, click and type through the desktop shell's typed bridge. An agent on this server got "Unsupported legacy browser action; update the server UI" from `browser_snapshot` with the 0.21.0 desktop app, and `browser_screenshot` returned `data:image/png;base64,` with nothing after the comma. Shells from 0.21 build every page script in the main process; their legacy `browserExecute` path still runs a v0.18 relay's script only when it matches the shell's built-in template byte for byte (`web/electron/src/browserLegacyAction.js` at upstream `v0.21.0`). The stock v0.18 `SNAPSHOT_JS` matches it, but `0216` changed ours, so every snapshot was refused. New `web/src/lib/aeBrowserTypedAction.ts` calls `browserPerformAction(conversationId, action, params)` when the shell has it, with only `ref`, `snapshot_id`, `selector` and `text` and no null values (the shell refuses any other key and a null `selector`); `useBrowserAgentRelay.ts` falls back to `browserExecute` and the `0216` walk on shells without it (0.18, and this tree's own desktop build). This is the relay half of upstream `ce8066dd7` (#10178), not the later tool rewrite (#13753). On a 0.21 shell the snapshot is the shell's own walk, so `0216`'s portal, shadow root and frame handling does not apply there. Screenshot: the 0.21 shell captures a view that was never on screen (an agent navigate sends no bounds) as an empty image, and `0216`'s staging fix lives only in this tree's desktop build; an empty payload is now an error that says to open the Browser pane on that chat. Tested by four cases in `useBrowserAgentRelay.test.tsx`, and by hand against the `v0.21.0` shell's `browserActionScript.mjs` and `browserLegacyAction.js` under node: the old snapshot is refused with that exact error and every typed call is accepted.

`0438` (2026-11-21) fixes the review findings on `0437` (a Claude reviewer, a Codex session and a security pass; security found nothing). `aeTypedActionParams` now follows the legacy `findElJs` rules: a numeric `ref` wins and carries its `snapshot_id`, any other `ref` falls back to `selector`, and `type` always sends `text`, defaulting to "" (all shapes checked against the `v0.21.0` shell's `buildBrowserActionScript` under node). Known limitation, checked in `v0.21.0`'s `browserActionScript.mjs`: the desktop's own walk stops at the first hidden element and reads only `children`, so it has none of `0216`'s portal root, shadow root, iframe or size cap handling; a snapshot taken by it now carries `walk_note` saying so, which the agent reads in the tool result. The typed result is always a string (`browserIpc.js` stringifies anything else), so the parse is unchanged. New `web/src/lib/aeBrowserTypedAction.test.ts` (added to `web-test`) covers the param builder and `aeIsBlankCapture`; `useBrowserAgentRelay.test.tsx` pins which path a 0.18 and a 0.21 desktop take, the real 0.21 payload, a throwing bridge, `ref` plus `selector`, a string `ref` and a `type` with no text.

`0439` (2026-11-23) carries a Claude-native session's cost across Claude restarts. Claude Code's statusLine total `S` restarts near zero in every new process, and the server keeps `max(old, posted)`, so each relaunch's spend was lost until its own `S` passed the old peak (one session sat at $460.36 across about 52 cold resumes). New `ae_cost_carry.py` keeps `{offset, last, proc}` in `ae_cost_carry.json` in the bridge directory and posts `offset + last`. `proc` is `<pid>-<start time>` of the Claude process, written by the statusLine shim to `ae_claude_pid` (three lines in `bridge.py`). The offset grows only when `proc` changes; a lower `S` inside one process is ignored. With no carry file the offset is seeded as `max(0, server total_cost_usd - S)` from `GET /v1/sessions/{id}` (a subtree figure; the server has no own-only one, so a session whose sub-agent children carry priced cost seeds a little high, once). After a `/clear` or `/fork` rotation the cost post is held until the capture changes. `forwarder.py` changes by a dedupe field and the display-cost line in `_forward_session_cost`; the policy figure is unchanged. Server code untouched; past frozen spend is not recovered. Tested by `test_ae_cost_carry.py` and five `test_usage.py` cases seeded with a carry.

`0440` (2026-11-23) seeds the `0439` cost carry from the session's OWN total. `GET /v1/sessions/{id}` returns a subtree sum, so a lead with priced child sessions (builders, Codex reviewers) would have carried its children's cost into its own total once, and the family cost card, which sums the lead and its children, would count it twice for good. `_own_total` in `ae_cost_carry.py` now reads the session's total and subtracts the total of each direct child from `GET /v1/sessions/{id}/child_sessions` (a child's total already covers its descendants), floored at 0; the seed is still `max(0, own - S)`. Any failed read, a child's included, posts nothing and is retried on the next poll. The `0439` note above that calls the seed a subtree figure is superseded. Tested by four new cases in `test_ae_cost_carry.py`.

`0441` (2026-11-23) fixes the review findings on `0439` and `0440`. The Claude process identity is now the first line of the statusLine shim's single atomic capture (`<pid>-<starttime>`, starttime being field 22 of `/proc/<pid>/stat` read after the last `)` so a command name with spaces or parentheses parses; pid only where `/proc` is missing); `sync_raw_status_context` copies it into `context.json` as `ae_proc`, so identity and `S` come from one read and a poll can never pair a new pid with an old cost. This replaces the `ae_claude_pid` sidecar and the `/proc` mtime of `0439`. A carry with no identity yet folds when the first identity arrives with `S` below `last`. `policy_cost_usd` is `max(raw policy figure, carried total)`. A held or failed seed no longer blocks token posts (tokens go without a cost), backs off 1 s doubling to 30 s, and every seed read has a 5 s timeout inside a 15 s cap. The seed reads the children's totals before the parent's, and a child list past 20 pages of 1000 fails the seed instead of subtracting a partial list; `sub_agent` is the only kind with a parent, so the child list is every direct child. Load, modify and save of `ae_cost_carry.json` run under an `flock` on `ae_cost_carry.lock`, and a writer adopts what another stored first. Known limits: macOS identity is the pid alone; a stale render right after `/clear` can end the rotation hold early. Tested in `test_ae_cost_carry.py` (24 cases) and the updated shim test in `test_claude_native_bridge.py`.

`0442` (2026-11-23) fixes the second review round on `0441`. `context_raw.json` is Claude's JSON only again, byte for byte, because `ae_context_usage.py` and `limits_relay.py` read it with `json.loads` and the identity first line of `0441` broke them. The shim now also writes `ae_context_proc` (`<pid>-<starttime>` on the first line, the same raw JSON after it) in its own temp-then-rename write, and `sync_raw_status_context` reads identity and `S` from that file, falling back to the raw file without an identity when it is missing. Tokens post only together with a known cost again, as before `0441`; they wait while the seed fails or is held, and the seed backoff and read timeouts stay. `_adopt_stored` adopts another writer's figures only when stored `offset + last` is at least the in-memory total, so the carry never steps back. Tested in `test_ae_cost_carry.py` (26 cases) and the shim test in `test_claude_native_bridge.py`, which now pins the raw file to the exact stdin.

`0443` (2026-11-23) hands the Stop hook's background shell count to turn-edge observers: `TurnEdge` gains `background_task_count` (an int on the Stop hook's completed idle edge, `None` on every other edge) and the `external_session_status` route passes the count it already parses. Before, the count lived only in the server's in-memory status cache, which the server restart at the start of a deploy empties, so an idle chat waiting on a background shell looked finished to auto-resume. `packages/ae_omni_policies/background_shells.py` stores it as the `ae.bg_shells` label. Tested in `tests/server/test_ae_turn_edges.py` (one new route case).

`0444` (2026-11-25) steadies two flaky web tests from the CI runs of 2026-11-11 to 2026-11-25. `AeSpeakRepliesButton.test.tsx`: "keeps a stored cloud voice while the voice list is empty" recorded every request but the voice list, so an unrelated request (a body of `{"on":false}`) made its count wrong; the fake now records only `/v1/ae/tts`, as `0401` did for the sibling test. `Sidebar.pinReorder.test.tsx`: the unpin `afterEach` called `toast.dismiss()`, which leaves sonner's removal timer pending, and the cleanup waited only 50 ms, so the timer fired after jsdom teardown ("window is not defined", an error line that fails the run even when every test passes); the hook is now async and waits until `unpin-undo-toast-item` is gone. Test files only, no app code. The same PR sets `--testTimeout=15000` in `just web-test`, clears stale git lock files before checkout in the self-hosted jobs of `ci.yml`, and keys `leak-pr.yml` runs on the head sha so a draft PR marked ready is not cancelled (see `docs/CHANGELOG.md`, 2026-11-25).

`0445` (2026-11-26) makes the app icon badge count working sessions on every client, with a device setting. The native shells sent the count of unread sessions (child sessions included) and the Home Screen web app sent the Session Dashboard slot count, so one phone showed 15 on the icon and 5 in the app. Settings > Chat > "App icon badge counts" picks "Top-level sessions" (default, the Dashboard row's number) or "All sessions" (working helper and child sessions too), saved on the device. The count function and the setting live in new files (`web/src/lib/aeBadgeScope.ts`, `web/src/pages/settings/AeBadgeScopeSetting.tsx`); the edit to upstream's `useIdleNotifications.ts` only swaps the number passed to `setBadgeCount`, so the Android tap target and text still describe unread sessions. `AeSlotsPill.tsx` passes the scoped count to `syncAeAppBadge`, and its `n/limit` text is unchanged.

`0446` (2026-11-26) fixes the first review round on `0445`. The native badge counted only the loaded sidebar rows while the Dashboard row counted every cached conversation list, and it read the helpers-count policy without subscribing, so the two could differ and a late policy never reached the icon. Both now call one reader and one subscription in `web/src/lib/aeBadgeScope.ts` (`useAeBadgeCount`), so the native badge, the Home Screen badge and the default Dashboard number always agree. The storage listener also wakes when another tab clears localStorage, the hint and the "All sessions" card say "working child and helper sessions", and `useIdleNotifications` tests join the CI vitest list (they were in no CI job).

`0447` (2026-11-27) leads an approval card with a plain-English line and sizes it by risk. New `web/src/lib/aeApprovalSummary.ts` builds the summary (the Bash `description`, a line derived from an edit's input, or Codex's reason, with a `source` of `agent` or `derived`) and a deterministic `classifyRisk` (read, write or destructive, rounding up when unsure); the new `AeApprovalSummary.tsx` renders a read-only command as one row, a write as the standard card with folded code, and a destructive command with a red border, a danger tag, the code open and no remember option, reusing `ApprovalCard`'s handlers and button row. `ApprovalCard.tsx` takes it in one early return, `AeApprovalPreview.tsx` folds `pre_tool_use` and takes a label, `InboxPage.tsx` previews the summary line, and `useIdleNotifications.ts` uses it for the new-approval toast through `aeApprovalToast.ts`, which reads the Inbox's cached snapshot and never fetches. No AI call.

`0448` (2026-11-27) fixes the review findings on `0447`. The read-only check now requires every token to be plain (no quotes, backslashes, globs, expansions or redirects), allow-lists `find` and `git` flags, reads `sed` only as `sed -n <lines>p`, and treats `>&2024-report.md` as a write; the destructive list gains any `rm`, `find -delete`, `git checkout .`, `git restore`, `git stash drop`, deleting pushes, `reset --keep` and `--merge`, `shred`, `truncate` and `kill -KILL`, matched after git's global options are dropped. A cut-off command is tagged and offers Approve once or Reject only; a read row keeps the remember and auto-mode options behind a More button; read and write cards show the command's first line; the summary card yields to a form, a question, a choice or a plan on the same prompt; the global `pre_tool_use` fold is reverted so an unsummarized prompt renders as before; a cut-off edit says so and a cut-off MultiEdit shows no diff; the toast line is cut to 120 characters.

`0449` (2026-11-27) fixes the fix-check findings on `0448`. The destructive list is also matched with quotes and backslashes stripped, so `\rm`, `r\m` and `r''m` are caught; a push refspec starting with `+` counts as a force push; the peek line of a multi-line command ends with how many more lines follow; a revision suffix such as `HEAD~1` stays a plain token while `~user` does not; and the read row's More options panel holds only the extra options.

`0450` (2026-11-27) gives every approval card a summary line, from any harness and any tool. New `web/src/lib/aeApprovalSummaryTools.ts` builds a line from the tool name and its main argument for Claude built-ins, MCP tools, Codex file-change, apply-patch, permissions and MCP asks, Antigravity permission asks, SDK `tool_call` asks and AE policy asks; the agent's own text comes first when present and a generic line comes last. Questions, plans, forms, choices, the slot cap and external links still render as before.

`0451` (2026-11-27) fixes the review findings on `0450`. A tool is read only when its name starts with a read verb and no other word writes or destroys; network tools, non-local URLs, non-GET methods and bodies are write, with the registrable domain always shown; the tool line always leads and an agent's reason shows under it as "Agent says"; one scrub removes URL userinfo and secret-looking values from every line, the Inbox row and the toast; an MCP server's ask is never parsed as a tool call; Codex MCP takes the worse of tool name and title; Antigravity previews carry the action and target.

`0452` (2026-11-27) fixes the fix-check findings on `0451`: "request" no longer marks a tool as network, so `get_pull_request` stays read; MCP-origin asks are recognised from the stamped `mcp:<server>` tool name as well as a looser message marker; an Antigravity ask with no action falls back to the command path; non-MCP card titles are scrubbed.

`0453` (2026-11-27) keeps long generic and policy messages clamped on the summary card: the summary stays one line and the full message renders under it through `AeClampedMessage`.

`0454` (2026-11-27) shows an AI plain-English line on an approval card whose summary no agent wrote (source `derived` or `generic`). New `web/src/hooks/useAeAiSummary.ts` posts the scrubbed tool name, derived line and argument preview (capped at 120, 300 and 2000 characters) to `POST /v1/ae/approval-summary` once per distinct card through react-query (no retry, 20 s timeout, quiet on any failure, a disabled query when there is no `QueryClientProvider`); it never runs for source `agent`. `AeApprovalSummary.tsx` leads with the scrubbed AI sentence and a muted "AI summary" label and keeps the derived line directly under it in muted text; risk class, sizing and buttons do not change, and the Inbox row and toast keep the derived line. The model runs out of tree, in a host service behind a Unix socket (`approval_summary_bridge.py`), so the patch touches one upstream file.

`0455` (2026-11-27) fixes the review findings on `0454`. On a destructive card the derived line stays the main line and the AI sentence sits under it, muted and still labelled "AI summary" (read and write cards keep the AI line first). `useAeAiSummary` sets `retryOnMount: false`, so a failed ask is not repeated when a card remounts. The other fixes of this round (the model's flags and environment, the per-user limit, the prompt fence, the reply clean-up, single-flight and the 24 KiB body cap) are out of tree.

`0456` (2026-11-27) folds the waiting row's shell chips. The "Waiting on" row shows at most three shell chips plus a "+N more" toggle, and merges identical wait loops into one chip with a ×N badge. Grouping lives in `web/src/lib/aeShellChipGroups.ts`, the chip list in `web/src/components/AeShellChips.tsx`; `AeSessionActivity.tsx` gains a few lines.

`0457` (2026-11-27) fixes the review findings on `0456`. A wait loop merges only when its body is a bare `sleep <n>`; description and command keys use separate namespaces; the `+N more` expansion resets on a session switch or when no group is hidden; a merged chip is labelled with the shared condition and its popover shows each member's status.

`0460` (2026-11-27) adds the **Master chat** row as the first row of the sidebar's primary navigation (`AeMasterChatRow`, built on `PrimaryNavLink`): a link to the owner's master chat that creates it on the first click through `POST /v1/ae/master-chat`, with a pill counting the sessions waiting on the owner from `GET /v1/ae/master-chat`. New files `web/src/components/AeMasterChatRow.tsx` and `web/src/lib/aeMasterChat.ts` (the label, the query and `useAeMasterChat`); `Sidebar.tsx` gains an import and one line, and `isAeSlot` in `aeLabels.ts` mirrors the server's slot rule (first by the `ae.master` label, which `0461` replaces with the registry id). See `docs/features/master-chat.md`.

`0461` (2026-11-27) fixes the review findings on `0460`. The master chat is the session id the server's registry holds (`GET /v1/ae/master-chat`), not a label: `isAeMasterChat(row, masterId)` compares ids, and `isAeSlot`, `countAeSlots` and the badge count take the id from the query cache (`readAeMasterChatId`), so the `ae.master` constant is gone. `useAeMasterChat` no longer subscribes to the conversation cache (it reads every 60 seconds, on focus and after a click creates it), and `fetchAeMasterChat` throws on any failure but a 404 so a failed read keeps the earlier id. `Sidebar.tsx` filters the master chat out of the Default and Families lists and the Projects folders. See `docs/features/master-chat.md`.

`0462` (2026-11-27) fixes the second review round on `0460`. New `useAeMasterChatId()` in `web/src/lib/aeMasterChat.ts` is a `useQuery` on the row's query key with `enabled: false` and a `select` that returns the session id, so the two list sites in `Sidebar.tsx` follow the row's cache and stop adding a 60 second refetch timer each (the row's `useAeMasterChat` keeps the one timer). `isAeMasterChat` answers false for a row with `archived === true`, so an archived master chat shows in the archived list at once. New test `web/src/lib/aeMasterChat.test.tsx`. See `docs/features/master-chat.md`.

`0463` (2026-11-27) fixes the third review round on `0460`. `useAeMasterChat` and `useAeMasterChatId` spread one module-level options object (key, `queryFn`, `retry: false`, `staleTime`), because react-query keeps the options of the observer that rendered last and the id reader had overwritten the row's `retry: false`, so a failing reread after a click retried three times. Tests: one in `web/src/lib/aeMasterChat.test.tsx` for the single attempt, and one in `Sidebar.aeMasterChat.test.tsx` that renders the real `Sidebar` under fake timers and counts the master chat reads and live 60 second timers. See `docs/features/master-chat.md`.

`0464` (2026-11-27) makes the sidebar test from `0463` sturdy. It counted every live 60 second interval in the process, so any other poll under the sidebar (the hosts read already runs one) would have failed it for an unrelated reason. It now asks the master chat query itself: at least two observers, and exactly one with a refetch interval. The retry test in `web/src/lib/aeMasterChat.test.tsx` advances the fake clock before it awaits the reread, so a returning retry fails by its count of reads, not by a timeout. Tests only; no product code changes. See `docs/features/master-chat.md`.

`0465` (2026-11-28) adds a red dot to the Master chat row while a server note is unseen. `GET /v1/ae/master-chat` now carries `unseen`; `web/src/lib/aeMasterChat.ts` reads it (an older server without the field shows no dot) and gains `markAeMasterChatSeen` and `useAeMasterChatSeen`, which post `POST /v1/ae/master-chat/seen` once while the master chat is the open chat and the page is visible, then read again, and leave the dot when the post fails. `AeMasterChatRow.tsx` draws a 9 px dot named "New server note" left of the count pill. Tests in `AeMasterChatRow.test.tsx` and `aeMasterChat.test.tsx`. See `docs/features/master-chat.md`.

`0466` (2026-11-28) adds a Master chat group to Settings, General, right after Sessions. `web/src/pages/settings/AeMasterChatSettings.tsx` (new) holds the morning brief time select (Off, then every quarter hour from 05:00 to 21:45) and the Urgent notes switch, each with its hint behind `AeHint`; they save `master_brief_at` and `master_alerts` through `useAeRolesSave`. `lib/aeRoles.ts` parses and writes both fields, so the card can show them and its own save can send the new value (the server keeps any field a save leaves out), `lib/aeSettingHints.ts` gains `master.brief` and `master.alerts`, and `SettingsPage.tsx` gets one import and one line. The hash `#master-chat` scrolls to the card and focuses the select. Tests in `AeMasterChatSettings.test.tsx` and `aeRoles.test.ts`. See `docs/features/master-chat.md`.

`0467` (2026-11-28) fixes the review findings on the Master chat card. The card switches to two columns on its own width (a container query, 640 px) instead of the window width, so the select is not clipped in a narrow desktop window with the sidebar open. A stored time that is not on the list shows as one extra checked option after Off. The time list is private to the component, and the tests read the rendered options. Tests in `AeMasterChatSettings.test.tsx`. See `docs/features/master-chat.md`.

`0468` (2026-11-28) makes the Master chat card's list test assert the exact list again (Off, then the 68 quarter hours from 05:00 to 21:45, built inside the test) and corrects one test title that said the opposite of what it checks. Test only, no component change. See `docs/features/master-chat.md`.

`0469` (2026-11-28) stops a cancelled snapshot fetch from showing as a failed chat load. Opening a chat fetched its session snapshot through the shared `["session", id]` query; a `removeQueries`, `resetQueries` or cancelling `invalidateQueries` on that key while the fetch was in flight rejected it with TanStack's CancelledError, and `bindStream` stored that as `conversationLoadError`, so the chat showed "Couldn't load <id>: CancelledError". New `web/src/lib/aeBindSnapshot.ts` (`aeFetchBindSnapshot`) runs the same `fetchQuery` and, on a CancelledError only, fetches the snapshot directly and seeds the cache; a 404 or server error still reaches the error screen. `chatStore.ts` gains an import and calls it in place of its inline `fetchQuery`. Test `web/src/store/aeBindSnapshot.test.ts` covers a removal and an invalidation mid-fetch, plus a 404.

`0470` (2026-11-28) fixes the review findings on `0469`. `aeFetchBindSnapshot` takes an `isLive` callback (`chatStore.ts` passes `!isConversationDisposed(id)`). The first CancelledError retries `fetchQuery`, which joins the refetch an invalidation starts, so no duplicate GET goes out; only a second cancel falls back to a direct fetch, whose result is written to the cache only when the same entry still exists, its `dataUpdateCount` has not moved and the bind is live. A cancel after dispose propagates. The store test in `web/src/store/aeBindSnapshot.test.ts` waits for the bind's `fetchQuery` instead of a timer and asserts the retry joined the refetch; new `web/src/lib/aeBindSnapshot.test.ts` covers the fallback with a removal, newer data and a dispose while it is pending.

`0471` (2026-11-29) shows every single-choice pop-up as a titled question. The card title reads "Question", a choice button keeps its whole label (the 40 character cut is gone, since the label is what is delivered), up to six enum values become buttons, the form's own title is screen reader only when the message already ends with it, and a chosen answer replaces the gating message. It changes what the tests for `0234` and `0235` assert (whole labels, six values); those patches stay as they are. New `AeChoiceButtons` props and `aeChoiceRepeatsMessage` in `web/src/lib/aeChoiceButtons.ts`.

`0472` (2026-11-29) draws the master chat's relayed pop-up as a question card. New `web/src/lib/aeMasterCard.ts` (strict parser, `useAeMasterCard`) and `web/src/components/blocks/AeQuestionCard.tsx`; `ApprovalCard` takes a `conversationId` and `InboxPage` passes it; `AeClampedMessage` gains `lines` and `plain`. The card draws only in the cached master chat's own prompt, and a block that fails the parser draws the ordinary pop-up.

`0473` (2026-11-29) fixes the review findings on `0471` and `0472`. An ordinary single choice button shows its label whole: `aeChoiceField` no longer trims a tail the labels share (the trim helper stays, unused on this path). The question card wraps every string that comes from a session inside the card (`[overflow-wrap:anywhere]`, a topic that may wrap, footer buttons that wrap), puts the meaning under the label, ends the link with `ExternalLinkIcon`, and folds an answered card to what happened (`aeAnsweredLine`: a pick, Skipped, Stopped here, Dismissed, Expired, not answered, or Closed elsewhere; a check mark only for a pick). An ordinary answered card names the pick's display name. Test asserts that pinned the old behavior changed: the Continue and Decline button text in `ApprovalCard.test.tsx`, the whole-label list in `aeChoiceButtons.test.ts`, and `aeMasterCard.test.ts` (`Cancelled` became `Dismissed`, `aeAnsweredPick` became `aeAnsweredLine`). The fixture's strings are neutral examples.

`0474` (2026-11-29) fixes the last review notes on `0471` to `0473`. The test that two labels sharing a tail stay whole now reads each button's text, because the button's name is its `aria-label`, which was whole even while the text was trimmed; with the old trim put back it fails, and it passes without it. In `AeQuestionCard.tsx` the wait text and the ref chip are cut with an ellipsis inside their row (`truncate`, `min-w-0`, `max-w-full`) instead of `whitespace-nowrap`, so no string from the data can widen the card, and the card's test pins those classes. No new screen or setting.

`0475` (2026-11-29) draws the master chat's finished sessions as one list card. `web/src/lib/aeMasterCard.ts` gains a strict parser for the finished list (one to twelve rows numbered from 1, keys `s<n>`, schema properties exactly `choice` plus one boolean per row whose default is the row's tick, Close, Leave and Stop as the enum in that order), an answered line and `useAeFinishedCard`; new `web/src/components/blocks/AeFinishedListCard.tsx` draws it (a box, link, pull request chip and summary per row, a status tag when a session is not in review, `Close N ticked` disabled at zero); `ApprovalCard.tsx` takes it in one hook, one answered branch and one pending branch, and a card that fails the parser draws the ordinary form. Tests: `aeFinishedCard.test.ts`, `AeFinishedListCard.test.tsx` and three cases in `ApprovalCard.test.tsx`, all in the `web-test` list. No new setting.

`0476` (2026-11-29) fixes the review notes on `0475`. The Close button no longer carries an `aria-label`, so its accessible name is the visible `Close N ticked` with the live count, and the test reads the name. The card data takes an optional `mode` (only the value `only`, anything else refuses the card) and the card is then headed `Session to close` instead of `1 finished session`. A row may carry `pr_unknown: true` (only the value `true`, never with a chip and never ticked); the card shows a quiet `state unavailable` chip for it. Tests in `aeFinishedCard.test.ts` and `AeFinishedListCard.test.tsx`. No new setting.

`0477` (2026-11-29) draws the master chat's own questions as an ask card. `web/src/lib/aeMasterCard.ts` gains `aeAskCardOf`, a strict parser for kind `ask` (exact keys, so never a `ref`, a place in the walk or a topic; values equal the label or the label plus ` (Recommended)`, at most one recommended and only the first; `relay` and `waited` only with a session and `waited` only in a walk; Skip and Stop together, or the one fixed Not now button; the enum equal to the choices then the footers), `aeAskAnsweredLine` (never says sent) and `useAeAskCard`; `web/src/components/blocks/AeQuestionCard.tsx` gains `AeAskCard` (header `Master chat asks`, a fixed not-checked line, unnumbered tiles, a plain Recommended tag, a relay line that reads `Sends exactly "<label>" to <title>`, no Reject) and `AeAnsweredAsk`; `ApprovalCard.tsx` takes it in one hook and two returns, beside the question and finished cards. Tests: `aeAskCard.test.ts`, `AeAskCard.test.tsx` and four cases in `ApprovalCard.test.tsx`, all in the `web-test` list. No new setting.

`0478` (2026-11-30) draws the master chat's queue card and sets one new switch. `web/src/lib/aeMasterCard.ts` gains `aeQueueCardOf`, a strict parser for kind `queue` (exact keys, so never a `ref`, a ticket or a Reject; three groups whose counts, names and `more` add up to the total; at most three names a row, each a 32-character id; reasons only from a fixed word list; start buttons only from the two fixed words and `first`, plus the one fixed `Not now`; the enum equal to the buttons), `aeQueueAnsweredLine` (never says sent or started) and `useAeQueueCard`; `web/src/components/blocks/AeQueueCard.tsx` is new (header `What waits on you`, a fixed not-checked line, name links that wrap or truncate at 390 px and in a 220 px pane, a one-tap guard) with `AeAnsweredQueue`; `ApprovalCard.tsx` takes it in one hook and two returns and draws it only in the registered master chat, never on a mirrored child prompt. `web/src/lib/aeRoles.ts`, `aeSettingHints.ts` and `pages/settings/AeMasterChatSettings.tsx` carry the new `Card by card` switch (`master_cards_per_call`, 1 or cleared, with a tooltip hint). Tests: `aeQueueCard.test.ts`, `AeQueueCard.test.tsx` and a case in `AeMasterChatSettings.test.tsx`, the first two added to the `web-test` list. New setting: `master_cards_per_call`, off by default.

`0479` (2026-11-30) fixes the review notes on `0478`. In `aeMasterCard.ts` a session id in the question, finished, ask and queue parsers must now match `^[0-9a-f]{32}$` (the old path check cut at `?` or `#`, so `<id>?x` parsed and the link carried the query). In `AeMasterChatSettings.tsx` the `Card by card` switch shares a row with `Urgent notes` below 640 px and the cells use tighter padding there, so the section is exactly as tall as before at 760 px (83) and 390 px (132). Tests: one refusal each in `aeMasterCard.test.ts`, `aeFinishedCard.test.ts` and `aeQueueCard.test.ts` (all three seen failing against the old parser), and two cases in `ApprovalCard.test.tsx` showing the queue card draws only in the registered master chat. No new setting.

`0480` (2026-11-30) is fix round 2 for `0478`. The Card by card cell in `AeMasterChatSettings.tsx` lets its label wrap (`min-w-0`), pads its switch cells so the switch's hit area stays inside, and starts sharing a row at 300 px, so cells and section fit their width at 360, 390 and 760 px windows with the section height unchanged. `AeQueueCard.tsx` words the first group "N questions to answer here" (the mockup's words). `aeAskCard.test.ts` gains a refusal row for a session id that carries a query.

`0481` (2026-11-29) lets the Social card open a SharePoint video file. The collaborator reminder's "Get the file" button asks the host to open a Short's archived LinkedIn cut, a link the server only stores for a `sharepoint.com` https address, and the host's allowlist (`web/src/lib/aeExternalUrls.ts`, read by `navigation.openExternal`) refused it, so the button fell back to "Copy link". The file gains `isAeSharepointFileUrl`, which admits one shape: `https://<label>.sharepoint.com/<path>` or `https://<label>-my.sharepoint.com/<path>` with one lower-case DNS label (not starting `xn--`), no userinfo, port, query or fragment, and a path of 1 to 1,500 characters made only of letters, digits, ``. _ ~ - ! $ & ' ( ) * + , = : @ /`` and `%XX` escapes, ending in `.mp4` in any letter case, and the `new URL(url).href === url` round trip. Any other SharePoint page stays refused, so the button can only open a video file. One import line and one `&&` clause in `useExtensionHostServices.ts` call it, beside the other `isAe...Url` checks, so a sync that reworks the `openExternal` condition is where it conflicts. Tested in `aeExternalUrls.test.ts` and `useExtensionHostServices.aeGithub.test.tsx`.

`0482` (2026-11-29) tightens `0481`. The path refuses a `%` without two hex digits, an escape for a control character, `/`, `\`, `?`, `#`, `;` or `%`, any `;` or `//`, and path-info (a segment before the last ending in `.aspx`, `.ashx`, `.asmx` or `.svc`), and counts 1 to 1,500 characters after the slash like the server. A SharePoint sharing link with a query (such as `?e=...`) is refused by design, and the button falls back to "Copy link". Tested in `aeExternalUrls.test.ts` and `useExtensionHostServices.aeGithub.test.tsx`.

`0483` (2026-11-29) closes two gaps in `0481` and `0482`. A page segment followed by trailing dots or spaces (Windows trims them, so `h.aspx./x.mp4` could reach the page) now counts as path-info and is refused, and the last segment must have a name before `.mp4`, so `/.mp4` is refused. Tested in `aeExternalUrls.test.ts`.

`0484` (2026-11-30) goes with the server change that counts session families in the queue. `QUEUE_REASONS` in `aeMasterCard.ts` gains `a helper waits on you` and `a helper stopped`: the strict parser drops a whole queue card that carries a reason it does not know. Two lines in a fixed set, so a conflict is unlikely. Tested in `aeQueueCard.test.ts`.

`0485` (2026-11-30) fixes the queue card's reason words. The card draws each row as `waits on <reason>`, so `a helper waits on you` read twice over. `QUEUE_REASONS` adds `a helper`, `a stopped helper` and `a blocker`, which the server now sends, and keeps every old string so cards already in a chat's history still parse. Three more lines in the same fixed set. Tested in `aeQueueCard.test.ts`.

`0486` (2026-11-30) lets a role slot on any registered agent start a family session. In `ae_reviewers.py` every agent slot that stores a registered name, worker or reviewer, tells the lead to call `create_session` with `agent "<name>"` (Codex keeps its wording; a slot with only an agent id keeps `sys_session_create`, since `create_session` names an agent). The Planner, Builder and Helper rows now offer Other agents, with one hint line on that group (`AeFoldGroup.note`, read as the group's description). The server half is in `packages/ae_omni_policies`.

`0487` (2026-11-30) draws a server note in the registered master chat as a card. `BlockRenderer.tsx` wraps the text section's markdown in `AeServerNoteText` (one import and one wrapper, so a conflict there is small); the rest is new files: `lib/aeServerNote.ts` (strict parser, the `GET /v1/ae/master-chat/notes` read and its hook), `lib/aeServerNoteFixture.ts` and `blocks/AeServerNoteCard.tsx`. The card draws only when the master chat is the open chat and the server lists the message's item id; the text's first words only decide whether to ask. A listed note not found yet is asked for at once, after 3 s and after 10 s, then stays text. Tested in `aeServerNote.test.ts` and `AeServerNoteCard.test.tsx`, which drives a live message event into `BlockRenderer`.

`0488` (2026-11-30) stops a React warning, an update to one component while another renders, that the note card path of `0487` set off in the master chat. `useAeMasterChatIdIfCached` (`lib/aeMasterCard.ts`, shared by the question, finished, ask and queue cards too) listened to every query cache event, and a query is added during the render that creates it; it now listens through `subscribeToQueryKeys` for the master chat query alone. Tested in `AeServerNoteCard.test.tsx`, with the master chat id arriving after the message is drawn.

`0489` (2026-11-30) gives a claude.ai connector that needs sign-in something to click on the session rail. New `web/src/lib/aeClaudeConnectors.ts` holds the fixed `CLAUDE_AI_CONNECTORS_URL` and `isClaudeAiConnector` (the exact `claude.ai ` name prefix, since the rail holds only name and status); it is in `lib/` so a later Settings list can share it. In `AeRailConnectors.tsx` such a row with status `needs-auth` draws a Sign in link (the status word stays for screen readers) and one help line, and the summary counts the waiting connectors in amber when nothing failed (worded in `0490`). `aeRailConnectorCounts` gains `needsAuth`, and `aeRailIcons.ts` gains Tabler's `arrow-up-right`. Tests: `aeClaudeConnectors.test.ts` (added to the `web-test` list), `AeRailConnectors.test.tsx` and `aeRailModel.test.ts`. No new setting.

`0490` (2026-11-30) fixes the review notes on `0489`. In `AeRailConnectors.tsx` the Sign in link, the help line and the amber summary apply only when the section's source is Claude Code, so a Codex report with a server named like an account connector reads as before. The summary reads `1 needs sign-in` or `2 need sign-in`. The link's accessible name is `Sign in to <connector name>, opens in your browser` (it said claude.ai twice), and its unused `relative` class is gone. `AeRailConnectors.test.tsx` adds the Codex case, checks the help line is the element directly under its row, and checks a failed `claude.ai` row gets no link. No new setting.

`0491` (2026-11-30) lets the server ask a host which connectors Claude chats there can reach, with no chat open. New `omnigent/host/ae_claude_connectors.py` starts a throwaway `claude` with a fixed argv, hooks disabled, in a folder of its own, asks it `initialize` and then `mcp_status` over the stream-json control protocol, never sends a user turn, and keeps only each server's name, source (Claude account or this machine) and status, plus a label for the host's active account. New frames in `host/frames.py` carry the question and the answer, a host capability says it can answer, and the new `server/routes/ae_claude_connectors.py` serves `GET /v1/hosts/{host_id}/claude-connectors` (owner only, `refresh=true` optional, 501 for a host too old, 502 when the host or Claude failed, 504 on a timeout). One read runs at a time per host and a good answer is kept 5 minutes. No new setting.

`0492` (2026-11-30) fixes the review findings on `0491`, all in the probe, the route and their tests.

`0493` (2026-11-30) adds two tests the fix check asked for, with no production change: a probe folder that cannot be emptied sends only the fixed failed result with no exception text, and the chosen account's variables win over ambient ones.

`0494` (2026-11-30) is the web half. Settings > AI accounts gets a card of its own for Claude Code, "Connectors on <host>", directly after the Claude Code card: new `web/src/pages/settings/AeClaudeConnectorsCard.tsx` and `web/src/hooks/useAeClaudeConnectors.ts`, mounted by one line (and its import) in `SettingsHarnessAccount.tsx`, outside the gate on host writes because it only reads. Rows that need sign-in come first, then failed, then connected; five show before "Show N more", and the card folds to one line when everything is connected and there is nothing else to say. Only a Claude account connector that needs sign-in gets a Sign in link, to the fixed `CLAUDE_AI_CONNECTORS_URL`. The link is drawn again in the card, because moving the side panel's copy to a shared file would have rewritten far more of `AeRailConnectors.tsx`. An offline host or one without Claude Code sends no request. Tests: `useAeClaudeConnectors.test.tsx`, `AeClaudeConnectorsCard.test.tsx` (both added to the `web-test` list) and a mount case in `SettingsAiAccountsSection.test.tsx`. No new setting.

`0495` (2026-11-30) fixes the review findings on `0494`, web only. The list belongs to the host's active account but its query is keyed by host, so an account write now drops a read still under way and reads again: two lines in `useHosts.ts`, one in `useStoreCredential` (this host) and one in `useInvalidateDetectedCredentials` (every host, for the shared pool), plus the import. An answer whose state is not `ok` goes stale after 30 seconds, and a window focus asks for a fresh read when the answer shows something needing attention and is over 30 seconds old. A new answer with nothing to report folds the card again, a retry with no rows says "Checking connectors…", the row key includes the index, the last column has a screen-reader heading, and the show and hide controls are underlined.

`0496` (2026-11-30) fixes a review finding on `0495`, web only. The window-focus re-read in `useAeClaudeConnectors` now returns early when the hook is not enabled, so a host that went offline (or lost Claude Code) after a not-ok answer is no longer asked on the next focus; one test covers it.

`0501` (2026-11-30) makes the connectors read sign in the way a chat does. With no account chosen and no provider key, the throwaway `claude` is now started without the host service's own `CLAUDE_CODE_OAUTH_TOKEN`, so it uses the default Claude Code login and lists the Claude account connectors; the host's value is used for one second read only when the default login is signed out, and the answer then says its account signs in with a token. All in `omnigent/host/ae_claude_connectors.py` (`_Snapshot.fallback`, `_child_env(..., ambient_token=)`, `_read_once`); tests extend `tests/host/test_ae_claude_connectors.py`.

`0502` (2026-11-30) fixes the review findings on `0501`: the two connectors reads share one time limit, so a slow second read cannot push the answer past the server's wait; an answer read with the host's own value is kept 30 seconds instead of 5 minutes; tests cover both. All in `omnigent/host/ae_claude_connectors.py` and `tests/host/test_ae_claude_connectors.py`.

`0497` (2026-11-30) draws a chat's progress as a one-row track above the message box, opening a timeline grouped by the user's asks. `ChatPage.tsx` takes one import, one comment and one line; the rest is new files: `lib/aeProgress.ts` (types, tolerant parser, the words), `hooks/useAeProgress.ts` (the `GET /v1/ae/sessions/{id}/progress` read) and `components/aeProgress/` (track, sheet, marks, sample data and story). Tested in `aeProgress.test.ts`, `useAeProgress.test.tsx` and `AeProgressTrack.test.tsx`, all in `just web-test`.

`0498` (2026-11-30) holds the review fixes to `0497`, all in its new files. Only 401, 403 and 404 read as "no view" (and stop the timer); any other failed read keeps the last view. A `remaining_min` under 1 reads as 1 minute and only a missing one as unknown. Rows too narrow for the dots draw the bar, a time that is not today names its weekday, the no-plan row is spaced like the record row, and empty ids no longer share a row key.

`0499` (2026-11-30) holds a second round of fixes to `0497`, all in its new files. A 401 or 403 still draws no track but is now asked again every 5 minutes, so a sign-in hiccup heals by itself; only a 404 stops the timer (this replaces what `0498` says about 401 and 403). The track's read-out text has a space before each dot. A row too narrow for a 48px bar hides the bar and keeps the count, finish and caret; the cutoff is a container query that moves with a finish carrying a weekday and with a two-digit count.

`0500` (2026-11-30) fixes what a browser smoke test of `0497` to `0499` found, all in their new files. While the step that waits on the user is more than 30 seconds ahead, the track, its accessible name and the sheet header tell the clock time; they read "needs you" once it is reached or has no time. One 30-second clock in the track feeds all three. A coming `wait` step owned by the user or a pull request reads "clock stops here". Amber words use `text-amber-700 dark:text-amber-400` because `warning` text is too pale on a light card (borders and dots keep `warning`), and the read-out text has a space before the finish.

`0503` (2026-11-30) is the progress record reminder. In `ae_roles.py` one standing sentence (`_PROGRESS_RECORD`) joins the tools line, `with_roles` adds `progress_unplaced` for a lead through a guarded import of `ae_omni_policies.progress`, and `render_roles` prints one `- Progress:` line, never as the block's last line. In `harnesses/claude_native/hook.py` that line is left out of the notice hash and carried on the unchanged-notice marker.

`0504` (2026-11-30) fixes review findings on `0503`: `harnesses/claude_native/hook.py` strips the `- Progress:` line from the block it saves for the resend after a compaction or resume, and the `render_roles` docstring states the 12-line limit.

`0505` (2026-11-30) draws the watcher's fix list and its urgent notes in the master chat. New `web/src/lib/aeFixCard.ts` reads the pop-up's card data strictly (kind `fixes`, one boolean per row with a fix, the three choices) and new `AeFixListCard.tsx` draws it: a box only on a row with a fix, one `Fix N ticked` button, `Leave all` and `Stop`. `ApprovalCard.tsx` mounts it beside the finished list, only in the registered master chat and never on a mirrored pop-up; anything that does not check out stays the ordinary form. `aeServerNote.ts` and `AeServerNoteCard.tsx` also read the disk, unit and host notes, with a link to the Admin Center. `aeMasterCard.ts` exports its small readers for the new parser. No new setting.

`0506` (2026-11-30) is the web half of the fix card's review round. Both recommendation pills in `AeQuestionCard.tsx` lay `--card` over `--background`, because `--card` is see-through in some dark palettes. `AeServerNoteCard.tsx` keys the watcher note's rows by place, since two rows may read the same. `AeFixListCard.tsx` says to answer from the desktop app or a browser.

`0507` (2026-11-30) folds the progress row into the action bar as one card with two rows. `AeActionDock.tsx` reads the progress view, draws `AeProgressTrack` (now a bare button) first in the workspace bar, moves what waits into a second row along the bar's bottom, and renders `AeProgressSheet` (now inline, no popover) under the list in its one tray. `aeProgressShows` now means the view has a record. Upstream files: one class-list line in `ComposerControls.tsx` and the removed mount in `ChatPage.tsx`.

`0508` (2026-11-30) fixes review findings on `0507`. In `AeActionDock.tsx` the tray's scroll area is also capped to the room above the bar (`aeTrayMaxHeight` in `lib/aeActionDock.ts`, measured on open and on window resize), a press on the progress button closes an open tray, Escape falls back to the caret for focus, the caret carries `aria-controls`, and the tray's section labels are `h2` headings, with the sheet's own headings now `h3` and `h4`.

`0509` (2026-11-30) makes Mark session done on a merged pull request's card ask about cleanup. New `web/src/lib/aeSessionDone.ts` calls omnigent-ae's `POST /v1/ae/sessions/{id}/done` (the server sets `ae.status` to review and posts one fixed cleanup question) and words the three answers. `AePrCards.tsx` calls it in place of `patchAeStatus`, with a new hint and tooltip, and `AeStatusMenu.tsx` only exports `describeFailure` for it. The Status menu itself is unchanged.

`0510` (2026-11-30) goes with the slot rule change in omnigent-ae: `continuation.py` now passes the cleanup question, so the session stays at review and the card's "frees a slot" holds. In the fork it edits only `AePrCards.tsx`: while the merged card is narrower than 30rem the hint sits under Mark session done, because beside it the phrase broke in two at 390 px. The text is unchanged.

`0511` (2026-11-30) is a review fix on 0509. The done route answers errors as `{"error": {"code", "message"}}`, which the shared `describeFailure` helper does not read, so the card showed a bare `502 Bad Gateway`. `lib/aeSessionDone.ts` now reads the body once and adds `error.message` to the status line, falling back to the status line alone. Nothing else needs the `describeFailure` export, so `AeStatusMenu.tsx` is back to what it was.

`0512` (2026-11-30) fixes four things around the action bar and the approval card, and makes a plan's wait on the user neutral. The tray's scroll cap has a 96 px floor and is measured again when the bar or the message box changes size; the progress button's name says Close while the tray is open; the approval card's long-label buttons wrap inside the card (`ApprovalCard.tsx`, upstream's file; the shared `Button` is unchanged). The progress button and timeline no longer say "needs you" or use the warning colour for a step that waits on the user: it reads "your step" and is drawn like a next step.

`0513` (2026-11-30) lets a question string carry text to read first: what stands above its last line starting with `Question:` is drawn as markdown in a "Read first" box over the question (`aeSplitReading`, `AeReadFirst`), and a later question with none shows the first question's. The choices become tiles that fill the card, with a "Recommended" tag for a label ending in `(Recommended)` (`AeOptionTile`), and the footer wraps. One-line titles, the answered summary, the session hover line, the Codex answer message and Voice mode's speech use the question part. Answer keys and values stay the original strings.

`0514` (2026-11-30) fixes review findings on `0513`. Both splitters treat only space, tab, newline, carriage return, form feed and vertical tab as whitespace. The master chat card draws a fixed sentence when the relay sends `has_reading` (only the boolean `true` counts), and Voice mode says there is text to read first; neither carries the reading. Five or six choices go two across on a wide card and six go three across on a wider one. Only a checked tile gets the primary border and tint, the "Recommended" tag shares the label's line, and the question stories sit under `StoryQueryRouter` so their markdown renders.

`0515` (2026-11-30) gives each row of the action bar its own tray, because pressing Merge on the second row also opened the whole timeline over the chat. The progress button and row 1's caret open only the timeline; row 2's new caret, its badges and the rail's Answer open only the dock's list; Merge on a closed strip opens only the confirm step. The timeline's right column is now one right-aligned column of clock times with only the running step in colour, and each ask's count is a pill reading "15 / 17". Only files of our own change.

`0516` (2026-11-30) updates the progress stories for the two trays of `0515` and adds one for the merge step.

`0517` (2026-11-30) fixes what the screenshots showed: the Merge button on the strip now looks pressed, the lone confirm step has no stray line above it, a line parts the list tray from the progress row, and the time column is 80 px, wide enough for "running over" on a phone.

`0518` (2026-12-01) fixes review findings on `0515` to `0517`. A chat with no progress record behaves as before: Merge on the strip opens the list with the confirm in its line. With a record, the second row's caret reads closed over the confirm tray and swaps in the list. Escape returns focus to what opened the tray, a timeline or list state no longer outlives what it showed, no empty tray paints when the confirmed item goes away, and a done step with no end time shows nothing beside its check mark.

`0519` (2026-12-01) keeps the action dock from submitting the message box. The dock is inside that box's form and the shared button sets no `type`, so pressing Merge or a limit button also interrupted a working chat, or sent the typed text in an idle one. Every button the dock and the merge confirm step own is now `type="button"`. The shared cards in the tray keep their untyped buttons: the dock cancels the form's default action for a submit button clicked inside it, and for Enter in one of its input fields.

`0520` (2026-12-01) adds an "Explain more" button left of Cancel on Claude's question pop-up. It declines the prompt with a fixed feedback sentence (`web/src/lib/aeExplainMore.ts`), which the PermissionRequest hook route already hands Claude as the denial reason, and the answered card reads "Asked for more detail". The button shows only for `claude_native_permission` prompts: Cursor, Antigravity and Codex declines do not carry the feedback.

`0521` (2026-12-01) fixes review findings on `0520`. The "Asked for more detail" pill shows only on Claude's own question card, a declined question card that carries content no longer reads "Submitted", and Explain more and Cancel wrap together at the right edge of a narrow card.

`0522` (2026-12-01) closes the `Sidebar.pinReorder.test.tsx` flake that `0444` meant to fix and made rarer instead. Clicking Undo already starts sonner's removal timer for the toast; the `afterEach` from `0444` then called `toast.dismiss()` while that toast still counted as active, which started a second removal timer, and its `waitFor` passed as soon as the first timer removed the pill. The second timer could fire after jsdom teardown ("window is not defined", which fails the run with every test passing; CI run 46693718372). Each test now waits for `unpin-undo-toast-item` to go after Undo, by which point sonner has marked the toast dismissed, and the `afterEach` only dismisses a toast a failed test left. Test file only, no app code.

`0523` (2026-12-01) stops merged pull request receipts in the thread from opening when they offer nothing. `AePrCardView`'s inline receipt opened itself whenever a merge from the page was in the mutation cache, which kept it open on every revisit and stacked open receipts that only said how many pull requests were left. It now opens on its own only when it shows Mark session done, and `web/src/lib/aeLastOpenReceipt.ts` keeps that to the lowest such receipt mounted on the page. A tap still toggles any receipt; the toggle resets when the offer appears. `useAeReviewOffer` takes a null merge so the receipt can call it unconditionally without fetching.

`0524` (2026-12-01) folds the code on destructive approval cards too. `AeApprovalSummary` passed `fold={risk !== "destructive"}` to `AeApprovalPreview` and hid the first-line peek on a red card, so a long one-line shell command opened in full and filled most of a phone screen above Approve once. The red card now folds behind "Show command" like a write card and shows the peek above the danger tag; the red border, the tag and the approve-once buttons are unchanged. Adds the `DestructiveLongCommand` story; the `0447` feature page is updated.

`0525` (2026-12-01) fixes the security review finding on `0524`. A folded red card showed only the agent's own description, the first 79 characters of line 1 and the first matching danger tag, so a padded `rm -rf ./build/tmp ... ~/.ssh` labelled "Clear the build caches" hid its real target. Red cards start open again (`startOpen` for destructive) and keep the Hide command toggle; the red card drops the peek again since the full command is in view. Adds a regression test that a target past 80 characters is visible without a click.

`0526` (2026-12-01) gives choice cards and the plan card the question pop-up's frame: who asks, a capped "Read first" box, the question, tiles and at most one quiet Dismiss. The plan sits in a taller capped box with three tiles, an answered card is one line with a "Show what you read" toggle, a plain decline reads "Dismissed, no answer given", and a tall pending card opens at its top. New files: `AeActionTile.tsx`, `AeAnsweredLine.tsx`, `lib/aeChoiceCard.ts`, `lib/aeRevealTop.ts`, `lib/aeTile.ts`, `hooks/useAeRevealTop.ts`.

`0527` (2026-12-01) fixes review findings on `0526`: long question lines and descriptions stay in the capped box, only AE's own server's `Question:` line is believed, a tall card reveals its top after the chat settles, and answered lines keep who asked, cut a long answer and map question ids back to their text.

`0528` (2026-12-01) fixes round 2 on `0526`: the tall-card reveal finds its card through a marker inside it, it stops 1.5 seconds after mount or at a touch, a title over 240 characters goes in the reading box, and a long policy tag is cut.

`0529` (2026-12-01) lets the answered line wrap, so a short answer is never cut on a phone and a long answer or policy tag is cut only at the full row width.

`0534` (2026-12-01) has the server flag a Claude, Kimi or Devin permission preview it cut (`content_truncated`) and makes the card treat every cut preview as approve once only, with a "preview cut off" tag on edit and tool cards.

`0535` (2026-12-01) tests the cut flag on the transcript, Inbox and dock cards, reads only top-level keys of a cut preview, and pins the cap boundary at 1,023 / 1,024 / 1,025.

`0536` (2026-12-01) makes the cut-flag card tests depend on the flag, skips escaped-quote keys when reading a cut body, and keeps a test helper private.

`0540` (2026-12-01) gives write and destructive permission cards the read-first frame with tiles and one quiet Reject, raises the Claude, Kimi and Devin permission preview cut to 16,384 characters, flags a cut Antigravity preview, and counts the space under a card when deciding to open it at its top.

`0541` (2026-12-01) folds the read row's code again, opens a cut card's code, stops a remember host drawing the Recommended pill, announces tile descriptions, wraps a long policy label, and flags a Cursor or generic native permission preview that reaches its 1,024 character cap.
`0557` (2026-12-01) shows a question's reading in the master chat's relay card (plain text, labelled as the session's own) and `ask_user` card (markdown), with a jump button, an answered-card toggle and the card opening at its top on a phone.
`0558` (2026-12-01) makes a question's reading refuse a narrow space between two letters and an emoji selector that does not follow a symbol, with the shared cases both suites run.
`0559` (2026-12-01) renames a shadowed variable in `aeReadingShowable` so the web lint passes.
`0560` (2026-12-01) runs the narrow-space and emoji-selector patterns of `aeReadingShowable` on the text as written.

`0530` (2026-12-01) adds a "Refresh usage" icon button right of the "Updated ..." age on a Claude plan reading, in the composer popover and the session rail's Usage card (new `AeLimitsRefresh.tsx`; `AePlanLimits.tsx` and `AeRailUsage.tsx` change a few lines). A click `POST`s `/v1/ae/limits/refresh`, spins while the host runs the relay, then invalidates the `["ae-limits"]` and `["ae-limit-accounts"]` queries; a failure shows the server's short reason on one muted line. The button shows only when the limits answer carries `can_refresh` (an admin), and never on a Codex block.

`0531` (2026-12-01) fixes the review findings on `0530`: `AeLimitsRefresh.tsx` clears its line when a newer reading arrives (the hook takes the shown `observed_at`) or on the next click, maps a network failure to "Could not reach the server; try again.", and adds one muted line when the answer's `counts.skipped` is above zero. `AePlanLimits.tsx` shows the button for an admin even with no reading yet, in the popover and the rail. Test files change with them (`AePlanLimits.test.tsx`, `AeRailUsage.test.tsx`).

`0532` (2026-12-01) sizes the progress track's dot and bar limits to the action bar's row. The container-query limits that hide the dots (`@max-[340px]` and `@max-[380px]`) and the narrow bar (`@max-[230px]` to `@max-[276px]`) came from `0498` and `0499`, measured on the full-width progress row, which had its own padding and room for the running step. Since `0507` the container is the track's flex-1 button in the action bar: 239 px on a 440 px phone and 189 px at 390 px, so twelve steps hid both the dots and the bar and the strip read only "9 of 12". Each limit is now the row's own content at its widest per size class (marks, count, finish and 8 px gaps, plus a few px) and also keys on whether a finish shows. A Storybook sweep from 320 to 700 px found no mark overflow wherever dots show; twelve steps with no finish draw dots from 186 px. Adds the `TwelveStepsNoFinish` story and a test for the chosen rule.

`0533` (2026-12-01) lets a question's Read first reading flow at full height and makes its tables readable at both widths. `AeReadFirst` takes a `question` flag, set only by `AskUserQuestionForm`: the box drops its height cap and inner scroll, gets the `ae-read-first` class (rules in the new `AeReadFirst.css`) and draws its markdown with `controls={{ table: false }}`, so tables lose the toolbar and boxed surface and wrap their cells. Under a 32rem `askq` container each row is a card labelled from `data-ae-label`, which `lib/aeReadingLayout.ts` sets with explicit ARIA table roles; a two-column table (`data-ae-pairs`) shows its header row as the first pair, and any other header row is hidden visually only. A sticky pill jumps to the question while an IntersectionObserver reports it below the screen. Plan and choice cards are unchanged; the card's top reveal stays with `useAeRevealTop` from `0526` to `0528`.

`0537` (2026-12-01) puts the phrases a reply offers first in the prompt suggestions from `0123`, `0128`, `0132` and `0436`. A reply that offers a phrase in its own words (`Say "ship it" to have the bot open the PR`) was shown as the whole sentence whenever the side call echoed the line: `0436`'s unwrap fired only when the rest of the line spoke as "I". `ae_prompt_suggest_core.py` gains `reply_offers`, which reads every `say`, `reply` or `answer` plus a quoted phrase (60 characters at most, not negated) from the reply's last 2,000 characters. `clean_suggestions` ranks those phrases first and cuts a model line that echoes one to the phrase, and `suggest_and_post` posts them even when the side call fails, times out or answers `NONE`. The side call prompt no longer invites `NONE` and asks for at least two lines, so a turn with no offer still gets options. Measured on 2026-12-01 against Haiku: the echo case returned the whole sentence in 1 of 3 runs before and the bare phrase first in 4 of 4 after; 16 recent real turns all got three options. Sits on the fork topic branch `analyticendeavors/omnigent@fix/prompt-suggest-offers`, after `0536`.

`0538` (2026-12-01) fixes the review findings on `0537` (a Sonnet and a Codex review). The offer harvest now blanks fenced code and skips an offer whose verb sits inside inline code, and the verb must open a line, list item or clause (after `.`, `:`, a list marker, `or`, `and`, `you can` and the like), so prose that only describes a reply (`the reviewer may reply "x"`, `I wouldn't say "x"`, `the answer "42"`) offers nothing; that also covers every negation, so `0537`'s narrow negation check is gone. A phrase may sit in backticks or bold, with emphasis around the verb, and `Say "a" or "b"` or `Reply "1", "2"` gives every phrase. The fallback after a failed side call goes through `clean_suggestions`, so it dedupes. A session the harness skips before the call (no login, another provider) still gets no offers. Sits on the fork topic branch `analyticendeavors/omnigent@fix/prompt-suggest-offers`, after `0537`.

`0539` (2026-12-01) fixes the fix-check findings on `0538`. The words an offer's verb may follow gain `so`, `otherwise`, `free to`, `remember to`, `need to` and `you should`. An inline code span that starts with the verb (`` `Say "go"` ``) is the offer itself; a command span after other words (``Run `reply "go"` ``) stays skipped. `Reply: "go"` and `Say "go" (or "hold")` are read. A conditional clause that runs into the verb with no comma (`If it looks good say "go"`) still offers nothing: it cannot be told apart from `If the docs say "required"`, and a wrong offer would rank first. Sits on the fork topic branch `analyticendeavors/omnigent@fix/prompt-suggest-offers`, after `0538`.
`0542` (2026-12-01) keeps a tall pending card's top in view on a phone when the chat view resizes just after it opens: the reveal finds the scroller late and re-applies for 1.5 seconds (`useAeRevealTop.ts`, `aeRevealTop.ts`).
`0543` (2026-12-01) fixes the review findings on `0542`: one anchoring timer cleared on stop, no layout reads while the chat is not at the bottom, no writes once the top cannot move, hook tests (`useAeRevealTop.ts`, `aeRevealTop.test.ts`, `useAeRevealTop.test.tsx`).
`0544` (2026-12-01) fixes the lint and type errors in `useAeRevealTop.test.tsx` found by `just web-lint`; test only.
`0545` (2026-12-01) lets only a re-apply settle the tall card hold and a resize reopen it, with stronger hook tests (`useAeRevealTop.ts`, `useAeRevealTop.test.tsx`).

`0546` (2026-12-02) makes the Jump to the question pill a pure function of geometry: new `web/src/lib/aeJumpPill.ts` (`aeQuestionBelowView`) and its test, `JumpToQuestion` in `AeReadFirst.tsx` re-measures on scroll, resize and the observer callback, and `scrollParent` is exported from `hooks/useAeRevealTop.ts`. Sits on the fork topic branch `analyticendeavors/omnigent@ae/popup-jump-pill`, after `0545`.

`0547` (2026-12-02) fixes the review findings on `0546`: `JumpToQuestion` finds a late scroller, measures against the scroller's bottom minus the 32 px chat fade (`AE_CHAT_FADE_PX` in `web/src/lib/aeJumpPill.ts`), and the tests cover cleanup, the window fallback, mount and a stale observer batch. Sits on the fork topic branch `analyticendeavors/omnigent@ae/popup-jump-pill`, after `0546`.

`0548` (2026-12-02) types the jump pill's target inside its measure function so `tsc -b` passes after `0547`. Sits on the fork topic branch `analyticendeavors/omnigent@ae/popup-jump-pill`, after `0547`.

`0549` (2026-12-02) skips `scrollParent` in the jump pill's `bind()` while a connected scroller is bound, and adds the tests. Sits on the fork topic branch `analyticendeavors/omnigent@ae/popup-jump-pill`, after `0548`.

`0550` (2026-12-02) changes one condition in `web/src/components/blocks/AeApprovalSummary.tsx` so a card's code starts folded unless the command is destructive or the preview was cut off, drops the now unused `requestPhase` prop from `AeApprovalSummary` and `ApprovalCard`, and updates the `AeApprovalSummary` and `AeApprovalPreview` tests.

`0551` (2026-12-02) draws the existing `peekLine` in the write card's Read first box above the code in `web/src/components/blocks/AeApprovalSummary.tsx`, and adds tests to `AeApprovalSummary.test.tsx`.

`0552` (2026-12-02) shows a choice's details inside its tile under a Details button: new `web/src/components/blocks/AeOptionDetails.tsx`, `aeSplitDescription` in `web/src/lib/aeReadFirst.ts`, the tile restructure in `AeOptionTile.tsx`, the form wiring in `AskUserQuestionForm.tsx`, three stories and tests. Sits on the fork topic branch `analyticendeavors/omnigent@ae/popup-tile-details`.

`0553` (2026-12-02) fixes the review findings on `0552`: a generated panel id, blank-line trimming in one pass, the Details button beside the name row only, an `aria-describedby` on the input, full-width stories and a three-column table story. Same fork topic branch, after `0552`.

`0554` (2026-12-02) lays a read-only approval row out on two lines (`AeApprovalSummary.tsx`, `AeApprovalPreview.tsx` gains an optional `controlled` prop). Sits on the fork topic branch `analyticendeavors/omnigent@ae/popup-row-r3`, after `0553`.

`0555` (2026-12-02) adds `AeApprovalSummaryRow.stories.tsx`, four stories for the two-line read row. Sits on the fork topic branch `analyticendeavors/omnigent@ae/popup-row-r3`, after `0554`.

`0556` (2026-12-02) fixes the review findings on the two-line read row: a cut-off read row starts its code open, the button row wraps by card width, long values wrap, and the stories and tests are steadier. Sits on the fork topic branch `analyticendeavors/omnigent@ae/popup-row-r3`, after `0555`.

`0563` (2026-12-02) builds the action dock's pull request items from the session's tracked list instead of the links in the chat's loaded replies. The page loads only the newest 100 transcript items, so on 2026-12-02 seven ready pull requests of one busy session, each attached and each last linked 159 to 1,492 items back, had no Merge item. A merged pull request is asked about its deploy only within four hours of the merge, so a session that tracks many merged ones adds no deploy reads. Sits on the fork topic branch `analyticendeavors/omnigent@ae/dock-tracked-prs`, after `0562`.

`0564` (2026-12-02) fixes the review findings on `0563`: a deploy the page saw waiting is asked about until it lands, even when the merge is more than four hours old (a three-hour hold followed by a busy-session deferral outlasts the window), and the hook's header comment is three lines again. Sits on the same topic branch, after `0563`.

`0565` (2026-12-02) fixes the fix check's finding on `0564`: a deploy seen waiting keeps its query through its one-minute live line, not only until it turns live. Sits on the same topic branch, after `0564`.

`0581` (2026-12-02) makes a scheduled check-in post only into the chat its row names, or the lead that took it over, and pause the row when that chat is gone, instead of starting a fresh session. Sits on the fork topic branch `analyticendeavors/omnigent@ae/stall-checkins`, after `0580`.

`0582` (2026-12-02) fixes the review findings on `0581`: the relay reads the hand-off clause only at the end of the prompt, so a Focus note cannot supply one, and refuses (posts nothing, pauses the row) a prompt that holds the clause twice; a failing pause is logged instead of raised. Sits on the same topic branch, after `0581`.

`0592` (2026-12-03) makes the hourly check-in ask the server before it posts: `omnigent/server/scheduled/checkin_relay.py` calls `GET /v1/ae/fleet-state/gate?session_id=<target>` through the same in-process transport, and a `wake` of false means no post and no model turn for that fire. Any error, a non-200 answer or `wake` true posts as before. The server only ever answers false for the master chat, and wakes it anyway after six quiet hours. Sits on the fork topic branch `analyticendeavors/omnigent@ae/fleet-state-gate-2`, after `0591`.

`0594` (2026-12-03) pins the master chat's live card. `web/src/lib/aeMasterLive.ts` (new) parses `GET /v1/ae/fleet-state?view=card` (version 1 only, strings capped, links only for a GitHub pull request address or a 32-hex `/c/<id>`) and holds the 60-second query, the cached-master-id gate and the per-device collapsed flag; `components/AeMasterLiveCard.tsx` (new) draws it as text; `Transcript.tsx` gets one import and one line beside the plan accordion. Tests in `AeMasterLiveCard.test.tsx`. Sits on the fork topic branch `analyticendeavors/omnigent@ae-master-chat-cards`.

`0595` (2026-12-03) draws the decisions card and renames the setting. `lib/aeBriefCard.ts` and `components/blocks/AeBriefCard.tsx` (new) parse the server's `x-ae-card` of kind `brief` and draw Merge (existing merge route), Answer and Open rows with folded handled and watching lines; `ApprovalCard.tsx` registers it for the master chat only. `lib/aeSettingHints.ts` relabels `master.alerts` as Live card with a new hint (140 characters or fewer). Tests in `AeBriefCard.test.tsx`. Sits on the same topic branch, after `0594`.

`0596` (2026-12-03) fixes the lint findings on `0594` and `0595` (array-index keys, a type import, `any` in a test helper, promise executors in a test). No behavior change. Sits on the same topic branch, after `0595`.

`0597` (2026-12-03) fixes the review of `0594`. `useAeLiveCard` returns no data unless the open chat is the master chat and the Live card switch (`master_alerts`) is on, and stops polling otherwise, so a cached card no longer shows in another chat; the card also checks the master id. Session titles are one line with the full title in a tooltip, the collapsed line is whole fields in priority order (a field that does not fit wraps out of sight instead of being cut), Resume reads the card again and says "N of M resumed" on a partial failure, and failed reads show as a row. The `master.alerts` hint says what the switch does. Tests in `AeMasterLiveCard.test.tsx`. Sits on the same topic branch, after `0596`.

`0598` (2026-12-03) fixes the review of `0595`. The decisions card draws only for the `ae` tool (`useAeBriefCard` takes `toolName`), parses and draws the new `watch` rows inside the Watching fold, the failed-read line and a `answer_id`, shows `owner/repo#N` in each Merge row and names each Merge button with it. Tests in `AeBriefCard.test.tsx`. Sits on the same topic branch, after `0597`.

`0599` (2026-12-03) fixes the type errors in the `AeBriefCard` test (`web-lint` runs `tsc -b`), narrows a session title on a phone to 5.5rem so a two-title stopped row plus a failed-read row stays under a third of a 390 by 844 screen (280 px measured), and shortens the live card's failed-read row to one line. No behavior change. Sits on the same topic branch, after `0598`.

`0600` (2026-12-03) adds the master chat's mode switch and slim side panel. `lib/aeMasterMode.ts` (new) reads and sets `/v1/ae/master-chat/mode` and holds the helper texts and the rail filter (`aeRailSectionsFor`: only the `master` section beside the master chat, never beside another); `components/aeRail/AeRailMaster.tsx` (new) draws the mode switch with the Away hand-over, the deploy line, wake-ups and the running cost. `lib/aeAwayNote.ts` and `components/blocks/AeAwayNoteCard.tsx` (new) parse and draw the server's `away` card. Upstream files touched: `lib/aeSessionRail.ts` and `components/aeRail/registry.ts` (one id each), `shell/AeSessionRail.tsx` (the filter), `lib/aeServerNote.ts` and `components/blocks/AeServerNoteCard.tsx` (the away card beside the notes). Tests in `AeRailMaster.test.tsx`, `aeMasterMode.test.ts`, `aeAwayNote.test.ts`, `aeServerNote.test.ts` and `AeSessionRail.test.tsx`. Sits on the fork topic branch `analyticendeavors/omnigent@ae/master-chat-modes`.

`0601` (2026-12-03) is a follow-up to `0600`: the rail test mocks the master chat id without an `import()` type (oxlint), the Steer hint says Steer also sets merged work to reference, the deploy line reads "Reading…" while it loads, and each part of a panel line stays whole when it wraps. Same files as `0600`. Sits on the fork topic branch `analyticendeavors/omnigent@ae/master-chat-modes`, after `0600`.

`0602` (2026-12-03) widens the Away end-time box in `AeRailMaster.tsx` so a 12-hour clock (08:00 AM) fits at 390 px. Sits on the fork topic branch `analyticendeavors/omnigent@ae/master-chat-modes`, after `0601`.

`0603` (2026-12-03) fixes the master panel's first review round. The roles notice (`ae_roles.py`, with its golden test) asks the lead to pass `pr`, the full `head_sha` and `reviewer_sessions` to `report_review`. In `AeRailMaster.tsx` the deploy line shows the hold or merged work as unknown when the snapshot's read failed, the wake-ups group becomes Check-ins and wraps, unselected mode labels use the foreground color, the mode switch is a radio group with arrow keys and one Tab stop, raw fetch errors become sentences, and the Away end shows today, tomorrow or the weekday. The mode query key moves to `["ae","master-mode"]` so it no longer re-renders the rail list mid-render. `aeAwayNote.ts` and `AeAwayNoteCard.tsx` take the summary's `refused` count and flag `merged-unchecked-head`. `AeMasterLiveCard.tsx` lets the stopped-session link wrap on a phone and puts the failed-read warning first. Sits on the fork topic branch `analyticendeavors/omnigent@ae/master-chat-modes`, after `0602`.

`0604` (2026-12-03) makes the Away card read the server's `done` count (`aeAwayNote.ts`): the card's `total` counts every action log line in the window, failed merges and starts with no result included, so the title no longer reads total minus refused as done, and the parser checks that `done` plus `refused` stays within `total`. Sits on the fork topic branch `analyticendeavors/omnigent@ae/master-chat-modes`, after `0603`.

`0605` (2026-12-03) adds the master chat's Off mode to the slim panel and says where Away returns (`aeMasterMode.ts`, `AeRailMaster.tsx`): the mode switch reads Off | Ask first | Steer | Away in four columns, Off first with its helper text (nothing runs by itself; the cards at the top still update; the chat answers only when you write), the parser reads the server's `previous` field (anything but off, ask or steer reads as Ask first), and the Away hand-over line names the mode Away returns to. Sits on the fork topic branch `analyticendeavors/omnigent@ae/master-chat-off`, after `0604`.

`0606` (2026-12-03) fixes the slim panel review findings on `0605` (`AeRailMaster.tsx`): while the Away confirm is open, the selected pill stays on the mode the server holds and the pending Away segment is only outlined (`data-ae-pending`); a click on Away while already in Away says "Change the end time to" with a Change button instead of handing over again; the bare question mark beside the time field is gone; and the Away hint ends with "Then back to <mode>." from the server's `previous` (anything else reads as Ask first). Sits on the fork topic branch `analyticendeavors/omnigent@ae/master-chat-off`, after `0605`.

`0607` (2026-12-03) draws server notes in a lead chat as one muted, centered row each, like the System rows, instead of a user bubble. `lib/aeLeadNote.ts` (new) parses a user message into child reports, report-pause notices, merge-watcher notes (merged or closed) and check-in lines, in the formats `report_push.py`, `merge_watch.py` and `schedules.py` write, and returns null unless every line parses, so typed look-alikes stay bubbles. `components/blocks/AeLeadNote.tsx` (new) draws the rows: a child report reads "Builder finished: title" (or "paused" with its running background job count) and opens on click to its markdown body and an "Open Builder chat" link; merge, notice and check-in rows have no body. Upstream file touched: `components/chat/chatBubbleParts.tsx` (the check beside `parseSystemMessage`). The text the model receives is unchanged. Tests in `aeLeadNote.test.ts` and `AeLeadNote.test.tsx`. Sits on the fork topic branch `analyticendeavors/omnigent@helper-quiet-line`.

`0608` (2026-12-03) fixes the review of `0607`. Only a user message with no author becomes a quiet row: the server stamps `createdBy` on every human-typed message (a collaborator's in a shared session included), so typed look-alike text stays a bubble with its author badge (`chatBubbleParts.tsx`). In `aeLeadNote.ts` the report body keeps a first line's indentation, a child's literal `(empty)` text shows as written, and the text before a title's first `: ` names the role only when it starts with a known role word (Builder, Reviewer, Helper, Planner, Security, Judge, Lead), which also reads a header whose parentheses the server stripped ("Reviewer Codex : x"); anything else reads "Helper finished: <whole title>". The row's toggle names its body with `aria-controls`. Tests in `aeLeadNote.test.ts` and `AeLeadNote.test.tsx` (BubbleView cases for a child report, `createdBy`, a shell command, an image and a file chip). Sits on the fork topic branch `analyticendeavors/omnigent@helper-quiet-line`, after `0607`.

`0609` (2026-12-03) fixes the question card (`components/blocks/AskUserQuestionForm.tsx`) on a card with several questions. The tile grid and the preview block were siblings sharing `key={currentKey}`, so Next and Prev left the other question's tile rows stacked and two tiles looked picked; each keyed element (legend, grid, previews, custom input) now has its own suffix, keeping the remount per question from `a74b169a1`. A picked option's `preview` now sits behind a "Show preview" toggle (`aria-expanded`, `aria-controls`, chevron like the System rows), closed by default and closed again when the question changes. Tests in `AskUserQuestionForm.test.tsx`. Sits on the fork topic branch `analyticendeavors/omnigent@askq-card-fix`.

`0610` (2026-12-03) fixes the review of `0609`: any pick change (a radio, a checkbox tick or untick, or the custom row) closes the preview, so returning to an earlier pick no longer shows it open. Tests in `AskUserQuestionForm.test.tsx`. Sits on the fork topic branch `analyticendeavors/omnigent@askq-card-fix`, after `0609`.

`0611` (2026-12-03) updates `ApprovalCard.test.tsx` for `0609` and `0610`: the AskUserQuestion preview test presses "Show preview" after each pick before reading the preview. Sits on the fork topic branch `analyticendeavors/omnigent@askq-card-fix`, after `0610`.

`0612` (2026-12-03) fixes `0607` and `0608` in Claude-native sessions, which store every user item, server notes included, with `created_by` set to the session owner, so no note rendered as a row there. `chatBubbleParts.tsx` now draws the quiet row when `createdBy` is unset or equals the viewer (`getCurrentAuthorId()`); a message attributed to another participant stays a bubble. Tests in `AeLeadNote.test.tsx`, including the null viewer. Sits on the fork topic branch `analyticendeavors/omnigent@lead-note-owner-gate`, after `0611`.

`0613` (2026-12-03) shows images inline in chat markdown, from sources that cannot leak data. Chat had stripped every markdown image (`allowedImagePrefixes: []`), so an agent could only send a link to a picture. In the chat plugin list (`FILE_LINK_STREAMDOWN_REHYPE_PLUGINS`, used by every assistant and user bubble), sanitize now lets `data:` image srcs through and a new pass, `filterChatImages` in `aeChatImages.ts`, runs before harden: a local path with a png, jpg, jpeg, gif or webp extension is parked on `data-omnigent-image`, a `data:image/{png,jpeg,gif,webp};base64,` URL is kept, and every other src (any http or https URL, protocol-relative URLs, other schemes, svg in either form, paths with a query, fragment or `..`) is removed, so harden blocks it as before. The new `AeChatWorkspaceImage.tsx` loads a parked path through the same workspace filesystem route the FileViewer uses (`workspaceFileUrl`, now exported from `useFileContent.ts`, with `download=true`; the managed embed and the phone shells fetch it with their auth headers), fits the message column, and opens the file in the FileViewer on click. Reasoning blocks and `AeSafeMarkdown.tsx` still show no images. Tests in `aeChatImages.test.ts` and `ChatMarkdown.inlineImages.test.tsx`. Sits on the fork topic branch `analyticendeavors/omnigent@chat-inline-images`, after `0612`.

`0614` (2026-12-03) fixes the review of `0613`. `AeChatWorkspaceImage.tsx` no longer loads the `download=true` route, which wakes a sleeping managed sandbox or reconnects the host runner for a caller with edit access, so drawing an old transcript started compute. It now reads the file through the FileViewer's JSON route (`fetchFileContent`), which never wakes or reconnects anything, and shows the bytes as a blob URL typed from the file extension; `workspaceFileUrl` is private again. A missing file, an asleep runner, a failed read, or no or a temporary conversation shows the alt text; a file the read truncates or over 10 MB shows the alt text as a link that opens it in the FileViewer. `filterChatImages` now matches `data:image/` case-sensitively (as harden does) with no whitespace in the base64, refuses any src holding a colon, whitespace, control character, backslash, `?`, `#`, or a `%` left after decoding (so `%252e` and `%5C` are refused), and deletes a planted marker under its hast name `dataOmnigentImage` as well. Embedded data URLs only work for very small images: past about 3.7 KB the existing pathological-text guard in `ChatMarkdown.tsx` renders the whole message as plain text, so screenshots and renders should be named by file path. Tests in `aeChatImages.test.ts` and `ChatMarkdown.inlineImages.test.tsx`, including one proving the image load never calls the download route. Sits on the fork topic branch `analyticendeavors/omnigent@chat-inline-images`, after `0613`.

`0615` (2026-12-03) fixes the fix check of `0614`: every inline chat image read its file as soon as it mounted, so an old transcript with many images sent all its reads at once, and the same file shown twice was read twice. `AeChatWorkspaceImage.tsx` now shows a fixed-height placeholder holding the alt text and starts the read only when an `IntersectionObserver` (400px root margin) sees it near the viewport, or at once where there is no observer. The new `src/lib/aeChatImageCache.ts` shares in-flight reads and finished blob URLs per conversation and resolved path, counts each entry's mounted users, keeps at most 50 idle entries (least recently used evicted first), revokes a blob URL only when its entry is evicted with no users, and drops a failed read so a later mount tries again. Tests in `aeChatImageCache.test.ts` and `ChatMarkdown.inlineImages.test.tsx` (no read before the placeholder intersects, one read for two mounts of the same path). Sits on the fork topic branch `analyticendeavors/omnigent@chat-inline-images`, after `0614`.

`0616` (2026-12-03) keeps question card readings image-free. `AeReadFirst` draws a question's reading through the shared file-link plugin list, so after `0613` a local or data image in a reading rendered as an `<img>`; the ask card test that a reading fetches no image failed. `streamdown-security.ts` now also builds a file-link list without the image pass (`FILE_LINK_NO_IMAGE_STREAMDOWN_REHYPE_PLUGINS`), `MessageResponse` takes an `images` prop (default true) and picks the list through `messageRehypePlugins`, and `AeReadFirst` passes `images={false}`, so a reading keeps its file links and every image stays blocked as before `0613`. The ask card test now also covers a local path. Sits on the fork topic branch `analyticendeavors/omnigent@chat-inline-images`, after `0615`.

`0617` (2026-12-04) stops the question card from opening a choice's Details panel when the choice is picked. `AeOptionTile.tsx` drops the `openOnPick` prop and `AskUserQuestionForm.tsx` stops passing it, so only the Details toggle opens the panel. Tests in `AeOptionTile.test.tsx`, `AskUserQuestionForm.test.tsx` and `AeCardKeys.cards.test.tsx`. Sits on the fork topic branch `analyticendeavors/omnigent@option-details-no-autoopen`, after `0616`.
`0618` (2026-12-04) draws every permission card's choices as one row of short buttons. `AeApprovalSummary.tsx` puts Reject first, then the remember choices as small outline buttons (reversed, so the strongest sits farthest from Approve), then Approve last as the primary button; a one-choice card is Reject and Approve on one row with the description under the question. `aePermissionActions.ts` gains an optional `shortLabel` per action ("This session", "Always allow", "Auto mode", "All edits", "Remember", and "Don't ask again" for the Claude remember choice); the full label and description move into each button's `title` and `aria-describedby` text, so no agent text reaches a label. Below a 30rem container the buttons form a two-column grid, and Approve spans both columns only when the button count is odd. With no plain approve key nothing is primary and the order stays as given. Every componentId and testId is kept.
`0619` (2026-12-04) sizes stacked question tiles to their own text. `aeTileGridClass` turns on `auto-rows-fr` only at the breakpoint that opens a second column (`@md` for 2 or 4+ choices, `@xl` for 3, never for 1), and `AeOptionTile` drops `h-full`, so a single column of tiles no longer takes the tallest tile's height while tiles side by side still match. The Recommended pill and the Details toggle move onto the title line (toggle `top-0`, its 44px box ending where the summary starts). A long description with no line break is clamped to two lines, and Details shows only when `useAeSummaryClamp` (ResizeObserver plus a `document.fonts.ready` re-measure) finds the text cut. `AeActionTile` gets the same clamp, with its toggle a sibling of the send button and its `tagBelow` footer removed.

`0620` (2026-12-04) makes the choice tile toggle a bare chevron in the bottom-right corner. `AeOptionTile` wraps its label and toggle in a relative box, places the toggle `bottom-0` (still 44px), drops the Details text and the number `kbd` (keeping `aria-keyshortcuts`), clamps every closed summary to two lines, and shows an `aria-hidden` ellipsis in the toggle when details exist but the summary is not cut. The title line loses its right padding; the summary holds `min-h-[34px]` (action tile `min-h-[38px]`) so the 44px hit box ends below the title line. `AeActionTile` gets the same corner chevron and loses its chip. `aeTileGridClass` adds `has-[[aria-expanded=true]]:items-start`, so an open tile no longer stretches its row neighbours.
`0621` (2026-12-05) shows a permission card tile's hover tip as a narrow card. `AeApprovalSummary.tsx` drops the native `title` on the one-row buttons and wraps each button that has a tip in a Radix `Tooltip` (its own `TooltipProvider`, so cards rendered outside the app shell still work): 16rem wide, the full label on top and the description under it in muted text, with long tool names allowed to break. The sr-only `aria-describedby` text is unchanged. The "Don't ask again" tile now carries the same check icon as Approve. Tests in `AeApprovalSummary.test.tsx` and `ApprovalCard.test.tsx`.
`0622` (2026-12-05) review fix for `0621`: `AeApprovalSummary.tsx` puts one `TooltipProvider` around the whole button row instead of one per tile, so moving the pointer between tiles skips the open delay after the first tip. `AeApprovalSummary.test.tsx` checks that a tile whose short label is its whole label opens no tip and shows no check.
`0623` (2026-12-05) test fix for `0622`: the two-action row test in `AeApprovalSummary.test.tsx` now checks a tile with no description and an unchanged label (Approve) opens no tip, and a non-remember tile with a description (This session) opens the narrow tip.
`0624` (2026-12-06) centres a label-only choice tile: `AeActionTile.tsx` adds `items-center` when the tile has no description (the 44 px `min-h-11` box pinned a one-line label to its top), and `AeActionTile.test.tsx` checks both alignments.
`0625` (2026-12-06) makes the action dock's Jump to it land in one press: new `web/src/lib/aeJumpToCard.ts` releases the bottom-lock, calls `scrollIntoView({ block: "center", behavior: "instant" })`, and re-pins the card each frame until it holds still for 400 ms, the reader scrolls or presses (a held key's auto-repeat does not count), or 2 s pass; a second press ends the first hold. `AeActionDock.tsx` `jumpTo` calls it. `aeJumpToCard.test.ts` covers the re-pin, the quiet window, the reader stop, key repeat, a second press, the budget, and that every stop removes its four listeners.

`0626` (2026-12-07) clears the native status bar under the master chat's Now card: `Transcript.tsx` gives `<AeMasterLiveCard>` the `chat-plan-accordion` class, so the existing native-shell rule in `index.css` adds the safe-area offset the header already has. One class on one line; no new files.

`0627` (2026-12-08) shows the server's reason when changing the master chat mode is refused. `lib/aeMasterMode.ts` `errorText` also reads a guard's `{"detail": ...}` body (a browser-only 403 sends that shape), so the panel no longer says only "Reload the page and try again" for a refusal that needs a new sign-in. `errorText` is now exported; tests in `aeMasterMode.test.ts`.

`0632` (2026-12-09) reads the follow-up progress contract: `lib/aeProgress.ts` drops `onYouNow` from `AeProgressPlan` and adds `machineUnknown` (null from an older server, which then takes `on_you_now` as on you and counts the rest as waiting). The pill, the card header and the Your move strip use `onYou`; the strip title is `Your move · N` (`aeYourMoveTitle(count)`). `aeMachineFinishText` keeps the measured finish and reads unknown only when `machine_unknown` is above 0 with no finish; new `aeMachineUnknownText` gives the muted `+N steps with no time yet` line in `AeProgressSheet.tsx`'s machine block. The plan sample names the user steps as actions, counts 2 on you and 8 waiting, and gains `AE_PROGRESS_PLAN_UNMEASURED_SAMPLE` with a `PlanUnmeasuredOpen` story. Tests in `aeProgress.test.ts` and `AeProgressTrack.test.tsx`.

`0633` (2026-12-09) review fix for `0632`: `AeProgressPlan` gains `onYouAfter` (the server's `on_you_after`, else an older server's `on_you`), and `AeProgressSheet.tsx`'s "Then N wait on you" line and its show rule read it. `aeTrackFinish` adds a "+" to the slim bar's machine finish when `machineUnknown` is above 0, and `aeTrackLabel` adds "plus N steps with no time yet". A user step not reachable yet (`aeReachable`) gets no YOU tag or dashed amber icon in its `StepRow`, a muted "you, later" in its sub line, and a waiting segment in `aeAskLine`'s mini bar. Tests in `aeProgress.test.ts` and `AeProgressTrack.test.tsx`.

`0634` (2026-12-09) reorders the slim bar's width tiers in `AeProgressTrack.tsx`: beside the "N on you" pill the bar goes at 200 px (`BAR_GONE_BESIDE_PILL`) and the pill only at 128 px (raised to 140 px by `0635`), so on a phone, where the row had 144 px, the pill stays in view; with no pill the bar keeps its 110 px tier. Tests in `AeProgressTrack.test.tsx`.

`0635` (2026-12-09) review fix for `0634`: `PILL_GONE` in `AeProgressTrack.tsx` moves from 128 px to 140 px, because the widest pair, "120 left" beside "12 on you", measures 135 px and the row's `overflow-hidden` clipped the pill between 128 and 135 px. Test in `AeProgressTrack.test.tsx`.

`0636` (2026-12-09) makes the timeline tray scroll up and down only: `AeActionDock.tsx`'s timeline scroller gains an 8 px gutter (`-mx-2 px-2`) that holds an open ask's tinted row, `overflow-x-hidden`, and the sidebar's thin scrollbar on a transparent track (`[scrollbar-width:thin]`, `[scrollbar-color:var(--muted-foreground)_transparent]` and the WebKit equivalents). Test in `AeActionDock.test.tsx`.

`0637` (2026-12-09) review fix for `0636`: the `AeActionDock.test.tsx` scroller test also pins `-mx-2` and `px-2`, the gutter that keeps an open ask's tint unclipped, and the code comment says the thin bar is always shown. The timeline's bottom line now runs through the gutter, 8 px longer each side than in list mode; left as is.

`0638` (2026-12-09) adds the wait-on-you strip, the web side of question cards. New `components/aeAttention/AeAttentionStrip.tsx` sits above the composer in `ChatPage.tsx` (one import, one line) and reads `GET /v1/ae/cards/waiting` through new `lib/aeWaitingCards.ts` (named so because `lib/aeAttention.ts` is the Admin Center badge) on the dock's 30 s cadence, paused while the tab is hidden. Closed, it says "N wait on you", the first three names and "+K"; open, a panel over the transcript shows the oldest question in full (kind, chat, time, words, pictures read through `fetchFileContent`, choices, a reply box, Jump) and one row per other item: Answer opens another card in full, Merge runs the dock's own `ConfirmMerge`, Open goes to a step's or a stopped chat's url. An answer posts `POST /v1/ae/cards/{id}/answer` once (a ref guards a double tap), then refetches; 409 says "Already answered" and 404 "This question is gone". `aeProgress.ts` reads a step's `card_id`, and `AeProgressSheet.tsx`'s Your move rows open their own item in the panel; `AeActionDock.tsx` folds its tray when the panel opens. Tests in `AeAttentionStrip.test.tsx`, `aeWaitingCards.test.ts` and `AeProgressTrack.test.tsx`.

`0639` (2026-12-09) makes notifications say the open question: `useIdleNotifications.ts` looks up the stopped chat's oldest open card (one cached read of the waiting list beside the existing preview fetch) and, when there is one, uses its words cut to 120 characters as the body and its url as the click target; a chat that keeps running stays quiet as before. `aeApprovalToast.ts` gives a pop-up question its own words when the Inbox snapshot is already cached, through `aeDockQuestionText` and its fallback constant, new `AE_DOCK_NO_QUESTION_TEXT` in `aeActionDock.ts`. Tests in `useIdleNotifications.test.tsx` and `aeApprovalToast.test.ts`.

`0640` (2026-12-09) review fix for `0638` and `0639`. The open card is pinned when the panel opens, so a poll that brings a higher-ranked card no longer swaps it; typed replies are kept per card in the strip, and a card answered elsewhere under a typed reply stays read-only with "Answered elsewhere" (with nothing typed, the panel moves to the next card). One answer per card is out at a time through a module-wide guard in `aeWaitingCards.ts` (`answerAeCardOnce`), so closing and reopening or switching cards cannot post twice. A 409 says "Already answered" only for a settled card; an archived or parked chat shows the server's own sentence (nothing was posted), keeps the reply and refetches. Choices wrap (`max-w-full`, `h-auto`, `min-h-[26px]`, `whitespace-normal`). The panel follows the strip in the DOM, so Tab from the toggle enters it. The reply box is bounded at 2000 characters, `cards.ANSWER_MAX` on the server (`AE_CARD_ANSWER_MAX`). Picture keys count repeats of a path. The closed strip cuts each of the first three names at 28 characters. In `useIdleNotifications.ts` a turn-end uses a card only when it was asked at or after the chat last started running, and the cue is dropped if the chat resumed or is being viewed when the fetches come back, clearing its mark so the next finish notifies. Tests in `AeAttentionStrip.test.tsx`, `aeWaitingCards.test.ts` and `useIdleNotifications.test.tsx`.

`0641` (2026-12-09) second review fix for `0638` to `0640`. A parked or archived chat's refusal stays on its card after the refetch drops it (the strip keeps the card, the server's words win over "Answered elsewhere"), for a typed reply and a tapped choice alike. A gone card's reply box is read-only, not disabled, so the text can be copied. A turn-end cue still fetching when the chat runs again is dropped, and that newer finish notifies on its own; the card lookup allows 30 s of server clock slack. The closed strip's names are cut by CSS alone (`truncate`, `max-w-[28ch]`), so a name shows one ellipsis; `aeStripNames` became `aeStripParts`. A test covers the module answer guard directly.

`0642` (2026-12-09) third review fix for `0638` to `0641`. The strip keeps a refused card on screen only for a refusal that stands (a 409 or 404 that is not "already answered"); a server or network error leaves it free to move on. A kept card is forgotten whenever the panel closes and when a timeline row opens the panel, so an old refusal never comes back. Each closed-strip name keeps at least 5ch, and the names clip in their own box so "+K" always shows at 320 px.

`0643` (2026-12-09) fourth review fix for `0638` to `0642`. The closed strip's names box is a container: below 168px it shows two names and below 120px one (three names at 5ch need about 157px, two about 110px, measured at 390 and 320 px windows), and the "+K" for each step counts the names that step hides, so the count always adds up to the total.

`0644` (2026-12-09) takes the wait-on-you strip out: `ChatPage.tsx` no longer mounts `AeAttentionStrip`, and `components/aeAttention/` (the strip and its test) is deleted. `AeProgressSheet.tsx`'s Your move rows, `AeActionDock.tsx` (the `useAeOpenWaitingItem` tray fold) and `aeProgress.ts` (a step's `cardId`) return to their state before `0638`, as does `AeProgressTrack.test.tsx`. `lib/aeWaitingCards.ts` keeps only what notifications use (`fetchAeWaiting`, `aeWaitingIsCard`, `aeWaitingOrder`, `aeWaitingCardFor`, `aeNotifyText` and the query key and cadence); the answer, picture, strip-line and open-item helpers go with their tests. New test in `ChatPage.composer.test.tsx`: no strip above the composer with a card waiting.

`0645` (2026-12-09) marks a chat with an open question card in the sidebar like a pending pop-up. `aeWaitingCards.ts` adds `aeOpenCardCounts` (cards of kind `decide`, `task` or `look` whose id has no `step:`, `merge:` or `stopped:` prefix, by chat), `useAeOpenCardCounts` and `useAeOpenCards` (one shared query on the 30 s cadence, paused while hidden, counted once per read). `getSessionState` (`hooks/useSessionState.ts`) takes an optional open-card count and returns `awaiting` with a new optional `cards` field; new `lib/aeAwaiting.ts` builds that state and the tooltip, which `SessionStateBadge.tsx` uses. In `Sidebar.tsx` the row, the collapsed project marker (`projectMarkerState`), the status grouping (`statusBucket` in `sidebarNav.ts`, new optional `openCards`) and the family trees (`aeFamilyTree` and `aePinnedTree` in `aeFamilyTree.ts`, new `openCards` option for a folded lead's waiting dot) read the counts. Tests in `Sidebar.aeStatus.test.tsx`, `sidebarNav.test.ts`, `aeFamilyTree.test.ts`, `SessionStateBadge.test.tsx` and `aeWaitingCards.test.ts`.

`0646` (2026-12-09) review fix for `0644` and `0645`. One poller: only `useAeOpenCardCounts({ poll: true })` in the sidebar's `ConversationList` polls the waiting list (30 s, never while hidden); every other `useAeOpenCardCounts()` and `useAeOpenCards()` reader is a disabled cache follower, so staggered row mounts, a folded rail and canvas cards cost no request. New `aeCardsShown` in `lib/aeAwaiting.ts`: a running chat keeps its spinner with an open card and is marked once it stops, in `getSessionState`, `statusBucket` and `aeFamilyTree`; a pending pop-up still outranks running. New `aeWaitingRefresher` in `aeWaitingCards.ts`, called from `SessionUpdatesProvider.tsx` on `changed` frames: a change to a chat with an open card invalidates the list at once, then at most once per 5 s (a held change is read at the gap's end only if its chat is still marked). The same counts reach `AeSessionHoverStatus.tsx` (family list state, and "Asks: a question card" in place of "a permission request"), `canvas/SessionCard.tsx` and `aeRailChildChats.ts` (through `AeRailChildChats.tsx`). `InboxPage.tsx`'s empty states say what the Inbox lists. The `ChatPage.composer.test.tsx` strip test (it rendered `Composer`, not the chat page) is removed. Tests in `aeWaitingPoll.test.tsx`, `SessionUpdatesProvider.aeCards.test.tsx`, `useSessionState.test.ts`, `sidebarNav.test.ts`, `aeFamilyTree.test.ts`, `AeSessionHoverStatus.test.tsx`, `SessionCard.test.tsx`, `aeRailChildChats.test.ts` and `InboxPage.test.tsx`.

`0647` (2026-12-09) puts the merge confirm's reason and buttons on one row when the pull request allows one merge method. In `AePrCards.tsx`'s `ConfirmMerge`, with `methods.length === 1` and a reason, from `@[30rem]/aepr` the group becomes a wrapping row: the reason `flex-1 min-w-0` on the left, the confirm row `flex-none` with Cancel and the merge button at the right end, centred; the error line takes a full row below. Two or more methods, or under 30rem, keep the stacked layout. Tests in `AePrCards.test.tsx`.

`0648` (2026-12-09) review follow-ups for `0646` and `0647`. `AePrCards.tsx`: the one-row merge reason takes `@[30rem]/aepr:min-w-[12rem]` in place of `min-w-0`, so a long base branch in the merge button's label wraps the buttons below the reason instead of squeezing it. `SessionUpdatesProvider.tsx` passes `aeWaitingRefresher` only the ids of `changed` items whose status is not `running` (a running chat's cards are hidden by `aeCardsShown`); an item with no status still passes, since frames carry partial rows. Tests in `AePrCards.test.tsx` and `SessionUpdatesProvider.aeCards.test.tsx`.

`0661` (2026-12-10) what each choice does, Explain more, and one row for everything waiting. `AeQuestionCards.tsx` draws choices as tiles with `choice_details` under each (`@container/card`, one column under 440 px), an outline Explain more that opens `more` at once or posts `/v1/ae/cards/{id}/explain`, vote cards' Open page and vote line box, and run cards' Copy prompt and Paste results. `AeWaitingInbox.tsx` is the row and inbox in the tray's Your move box (replacing `AeProgressSheet.tsx`'s `YourMove`): kind tag, kind buttons, reason chips, an 8 s Undo toast, grouped by chat with stopped chats first. `AeYourMovePill.tsx` is the dock's pill for a chat with nothing of its own. Lines for a chat go through the new `chatStore.enqueueFor`; `flushBackgroundQueues` also drains `waiting` and `failed` chats and reads a missing chat's status (`aeQueueFlushStatus.ts`). `QueuedMessagesStrip.tsx` shows `AeQueuedAnswerChip.tsx`'s "answers: <name>". Logic in `aeWaitingActions.ts`, `aeWaitingInbox.ts`, `aeWaitingKindTone.ts`. Tests beside each file and in `chatStore.test.ts`, `AeActionDock.test.tsx`, `AeProgressTrack.test.tsx`.

`0662` (2026-12-10) review round 1 on `0661`: queue first, write on send. A row or card action builds its chat line on the client (`aeWaitingActions.ts`, the server's words and marker) and queues it with `chatStore.enqueueFor(id, line, aeAction)`; `aeQueuedActions.ts` posts the matching write (answer with `deliver: "client"`, explain, dismiss, `steps/dismiss`) only when the foreground send is accepted (`SendOptions.onPosted`) or the background post lands, and holds the item until the waiting list is read again. `aeQueuePersist.ts` keeps `aeAction` through a reload. Ticks come only from an eligible queued line or `answered_pending`; the row marks store is gone. The Undo clear is React state, dropped on pagehide and unmount. `aeQueueFlushStatus.ts` adds `aeForgetFetchedStatus`, called when the background flush takes a head. Run cards show their prompt (`AePromptBlock`, Cf characters stripped) before Copy prompt. Focus goes to Undo after a reason pick and back to the row's x after Undo, Keep or Escape.

`0663` (2026-12-10) review round 2 on `0662`. `aeQueuedActions.ts` gives each send a token, so an earlier send's 120 s lapse cannot end a later retry's hold. `AeWaitingInbox.tsx` copies the trimmed prompt its block shows, and when the Undo toast times out with the focus on Undo it moves the focus to the next row's x or the inbox heading. Removed as dead: `answerAeCard`, `AeCardAnswerError`, `answerAeCardOnce`, `aeCardAnswerPending`, the card outcome cache and the card's `kept` state; `AeCardHold` keeps only `item`.

`0664` (2026-12-10) shows the awaiting state as a 20 px speech-bubble marker and sizes the row's resting slot to what it holds. `AeAwaitingMarker.tsx` is the marker; `SessionStateBadge.tsx` renders it for `awaiting`, keeps `aeAwaitingTooltip` as tooltip and aria-label, and opens that tooltip on top. `web/src/lib/aeLeadRowSlots.ts` drops `TIME_W`, `TIME_END` and `WIDE_WIDTH.pill`: `aeLeadRowGeometry` takes a `slotWidth` (`aeSlotMarkerWidth` gives spinner 14, dot 7, marker 20, icon 14; the time slot passes its measured width, 34 when unmeasured), and new constants move the marker to 110 px (lead) or 80 px (standalone) from the edge on hover, focus or an open menu, with the reserve grown to 130 px or 104 px on those rows only. `aeElementWidth.ts` measures the time text with a ResizeObserver; standalone rows read it through the `--ae-time-w` variable. The phone sidebar's 16 px glyph rule is overridden so the bubble stays 12 px. Tested by `aeLeadRowSlots.test.ts`, `Sidebar.aeLeadSlots.test.tsx`, `Sidebar.test.tsx`, `Sidebar.aeStatus.test.tsx` and `SessionStateBadge.test.tsx`.

`0665` (2026-12-10) review round 1 on `0664`. `useAeElementWidth` (`aeElementWidth.ts`) keeps the element in state from its ref and creates and disconnects the ResizeObserver in one effect keyed on it, so StrictMode's mount, unmount and remount leaves a live observer (the split ref and cleanup left it disconnected). `SessionStateBadge.tsx` gives the awaiting badge `tabIndex` 0 and a `focus-visible` ring, so Tab reaches it and opens its tooltip. In `aeLeadRowSlots.ts` `AE_LEAD_ACTIONS_RESERVE_AWAITING` and its menu variant go to 138 px, `AE_ROW_AWAITING_ACTIONS_RESERVE` and its menu variant to 110 px (both the 8 px title gap), and `AE_ROW_TIME_RESERVE_SHARED` to the width plus 36 px. Tested by a StrictMode case in `Sidebar.aeLeadSlots.test.tsx`, a real Tab in `SessionStateBadge.test.tsx`, and `aeLeadRowSlots.test.ts` and `Sidebar.test.tsx`.

`0666` (2026-12-10) waiting cards round 2. `AeProgressSheet.tsx` passes this chat's own Your move items to `AeQuestionCards` as `steps` and folds the timeline under the list (`ae-timeline-fold`). `AeQuestionCards.tsx` draws `choice_pictures` on tiles (`AeChoicePictures.tsx`: `AePictureButton`, `AePictureStrip`, `AePictureViewer`), rings only `recommended`, keeps one reply box (a textarea on run cards), pins the answer row on a phone, and gives an Also waiting row Done, Open page, Open or Answer by kind. `web/src/lib/aeChoiceLook.ts` holds `aeRecommendedIndex`, `aeChoicePictures` and `aeTileColumns` (container query columns at 300, 440 and 600 px card width). `AeWaitingInbox.tsx` renders each row as a mini card with every choice. `AeActionDock.tsx` drops the phone full pane and caps the timeline tray by `aeTrayShare` (`aeTrayFit.ts`: 0.45 desktop, 0.62 phone) through `aeTrayMaxHeight`; the merge confirm's title clamps to two lines. `aeApprovalSummary.ts` adds `aeDestructiveParts` and `aeCommandParts`; `AeApprovalSummary.tsx` peeks the destructive parts first and shows a tag per kind. `aeFullPane.ts` is left in place, now unused by the dock. Tested by `AeQuestionCards.test.tsx`, `AeWaitingInbox.test.tsx`, `AeProgressTrack.test.tsx`, `AeActionDock.test.tsx`, `aeActionDock.test.ts`, `AeApprovalSummary.test.tsx` and `aeChoiceLook.test.ts`.

`0667` (2026-12-10) review round 1 on `0666`. `aeCommandParts` (`aeApprovalSummary.ts`) splits on `&&`, `||`, `;`, a lone `&` and new lines outside quotes and drops only whole lines starting with `#`; `aeDangerAt` gives where a part's destructive match starts, and `AeApprovalSummary.tsx` cuts each part to 48 characters around it with no line clamp on the peek. `AePictureViewer` (`AeChoicePictures.tsx`) reads Escape, the arrows and Tab in a window capture listener, makes the other `body` children inert while open, and takes `tabIndex={-1}`. `AeWaitingInbox` gains `embedded` (rows and toast only); `AeQuestionCards.tsx` renders this chat's steps through it, gives an older vote row Answer beside Open page (`ae-q-open-page`), shows misaligned `choice_pictures` in the strip (`aeStripPictures` in `aeChoiceLook.ts`) and unpins the answer row through `useAePinRoom` (`aePinRoom.ts`, twice the row height). `aeFullPane.ts` keeps only `aeChatColumn`; `ChatPage.tsx` and `ComposerControls.tsx` return to their upstream lines. Tested by `AeQuestionCards.test.tsx`, `AeApprovalSummary.test.tsx`, `aeApprovalSummary.test.ts`, `aeChoiceLook.test.ts`, `aePinRoom.test.ts`, `AeProgressTrack.test.tsx` and `AeActionDock.test.tsx`.

`0668` (2026-12-10) review round 1 on `0666`, from a smoke test of the live site. `Sidebar.tsx` sets `disableHoverableContent={awaiting}` on the two row tooltips and `SessionStateBadge.tsx` sets `disableHoverableContent` on its own, so a pointer moving from the row onto the marker is not held in the row tooltip's grace area and the marker's tooltip opens. The `JUMP` class in `AeWaitingInbox.tsx` and `AeQuestionCards.tsx` gives Jump a 44 px minimum square below 768 px. Tested by `Sidebar.aeStatus.test.tsx` (a userEvent pointer hover from the row to the marker and back).

`0669` (2026-12-10) a chat's own waits, and Open page in the same chat. `AeProgressSheet.tsx` filters `aeInboxItems` to this chat when the chat has a record or questions, and takes `othersOnly` for the pill's tray. `AeActionDock.tsx` shows `AeYourMovePill` beside the track (`besideTrack`) when the chat has nothing on the user. The new `useAeOpenPage.ts` calls the file viewer for the focused chat and navigates for any other; `AeQuestionCards.tsx` and `AeWaitingInbox.tsx` use it. `aeInboxItems` and `AppShell.tsx` are unchanged.

`0670` (2026-12-10) the all-chats list in the master chat only. `AeActionDock.tsx` and `AeProgressSheet.tsx` compare the chat with `useAeMasterChatIdIfCached()`: only the master chat gets other chats' items and the `Your move` pill. The `besideTrack` pill and `othersOnly` tray of `0669` are removed.

`0671` (2026-12-10) review round 2 on `0670`. `AeActionDock.tsx` counts this chat's own `aeInboxItems` when it has no record, question or held card, and shows the track and tray for them in a chat that is not the master chat.

`0673` (2026-12-10) a family chat's waits in the dock of the chat that started it. The new `lib/aeFamilyWaiting.ts` reads the child ids with `aeChildChatsOf` from the cached conversation lists, reading the rail's list when another chat is waiting. `aeChatQuestions`, `aeOnYouCount`, `aeWaitingForStep` and `aeInboxItems` take that set, `AeActionDock.tsx` and `AeProgressSheet.tsx` pass it (none in the master chat), and `AeQuestionCards.tsx` names the child on its card and row.

`0674` (2026-12-10) the progress pane. `aeMovesWithoutCard` leaves out `pr:` owners, as the server's waiting list does, while `aeOnYouCount` is unchanged. `useAeProgress.ts` invalidates on a new answered `set_progress` call near the end of the chat's blocks and sets `refetchOnWindowFocus: "always"`. `aeUnplacedText` reads "Not in the plan yet" and `AeProgressSheet.tsx` drops the amber, overdue look.

`0675` (2026-12-10) review fixes to `0673` and `0674`. `aeFamilyWaiting.ts` reads each unlisted waiting chat with `getSessionSlim`, cached for good (a 403 or 404 counts as read), instead of reloading the list. `AeActionDock.tsx` adds the family's step, stopped and merge rows to "N on you"; with a plan, this chat's own stay the server's count. `aeInboxItems` drops listed rows for this chat's `pr:` steps.

`0672` (2026-12-10) the Go to bottom button as a filled circle. `conversation.tsx`'s `ConversationScrollButton` is a 38 px `bg-foreground text-background` circle with an 18 px arrow, a shadow, a brightness hover and a ring offset, at `bottom-8` to clear the 32 px `chat-scroll-fade` mask, and carries `aria-label` and `title` "Go to bottom". New `conversation.test.tsx`.

`0676` (2026-12-10) a long choice question shown once. `aeChoiceCardParts` (`aeChoiceCard.ts`) returns `titleShown` (a title over 240 characters, or one equal to the message after the `<server> asks: ` prefix) and no longer appends a title equal to the message to the reading; `ApprovalCard.tsx` passes `AeChoiceButtons` the card's question as the field title when `titleShown`, so the legend is screen-reader only and Dismiss takes its own row. New cases in `aeChoiceCard.test.ts` and `ApprovalCard.test.tsx`.

`0677` (2026-12-10) two levels for the awaiting state (needs-levels vote 1A, 2A, 3A). `aeAwaiting.ts` gives `AeAwaiting` a level (`paused` when `pending_elicitations_count` is above 0, else `waiting` for open cards), the tooltip titles, the shared marker colours and `aeFamilyAwaiting`, the folded lead's roll-up with a count. `useSessionState.ts` keeps a running chat's open cards (`aeCardsShown` used to return 0 for it) and marks the state `running`; `Sidebar.tsx` then draws a 14 px spinner beside the marker on standalone and lead rows, and `aeLeadRowSlots.ts` reserves 16 px for a family's count. `AeAwaitingMarker.tsx` draws the solid pink or outline amber bubble, `SessionStateBadge.tsx` the count and two-line tooltip, and `AeFamilyTree.tsx` adds `useAeFamilyWaiting`. In the tray, new `AePausedBand.tsx` heads `AeQuestionCards.tsx` with a band per pending pop-up (`useAeChatPopups` in `useAeActionDockItems.ts`, `aeJumpToQuestion` in `aeJumpToCard.ts`), and `AeProgressTrack.tsx` adds the "N paused" pill (`aeTrackLabel` in `aeProgress.ts` names it).

`0678` (2026-12-10) wide sidebar badges keep only their own width. `Sidebar.tsx` measures a scheduled clock or idle badge with the time's `useAeElementWidth` ref; `aeWideMarkerReserve` and the new `aeWideMarkerSharedRight` (`AeSessionActivity.tsx`) size a standalone row's reserve and shared icon from `--ae-time-w`, and `aeLeadRowGeometry` takes the measured width for a lead's badge, so the spinner sits 4 px left of it. The old 68 px and 44 px stand in until measured.

`0679` (2026-12-10) review round 1 on `0677`. `AeQuestionCards.tsx` draws `AePausedBand` with no cards when the chat has a pending pop-up, `AeProgressSheet.tsx` opens the list for a pop-up alone, and `AeActionDock.tsx` shows the track and tray for it, so the band and its Jump link stay while the pop-up holds. `AeFamilyTree.tsx`'s `StandIn` draws the folded family's marker (`aeFamilyAwaiting` over its hidden sessions) left of the chevron. `aeFamilyAwaiting` (`aeAwaiting.ts`) sets `family` only when a hidden session waits. New `aeAwaiting.test.ts`.

`0680` (2026-12-11) livestream video links. `aeExternalUrls.ts` adds `isAeYoutubeVideoUrl`, true for exactly `https://www.youtube.com/watch?v=<id>`, `https://www.youtube.com/live/<id>` and `https://youtu.be/<id>` with an 11 character id of letters, digits, `_` and `-`: no userinfo, port, fragment, trailing slash or parameter other than `v`, and an exact `new URL` round trip. `useExtensionHostServices.ts` checks it in `navigation.openExternal`, so the Admin Center's livestream schedule (Social tab plan PR 4) opens a stream's YouTube page instead of falling back to Copy. New cases in `aeExternalUrls.test.ts` and `useExtensionHostServices.aeGithub.test.tsx`.

`0681` (2026-12-10) a Sign in button for a server installed on the machine. New `omnigent/host/ae_mcp_login.py` runs `claude mcp login --no-browser -- <raw name>` in a PTY with the probe's cwd and child env, one run per host, 10 minutes at most; it maps the sanitized name back to exactly one `this_machine` server that needs sign-in, keeps only an https link with no userinfo, takes the port and state from its last `redirect_uri` and `state`, refuses a paste with any control character or whitespace, checks `code` (VSCHAR, 2 KB) and `state`, and writes a rebuilt `http://localhost:<port>/callback?code=&state=` line. Status comes from the exit code alone; no terminal text leaves the host. The PTY modules load only in the spawn path, so a Windows host imports the module and answers `unavailable`; a start cancelled during the link wait ends its child, and an ineligible start leaves an open sign-in running. The query is split by hand (`unquote`, not `unquote_plus`), so a `+` in the code survives. `frames.py` adds `CAP_AE_MCP_LOGIN` and the `host.ae_mcp_login` frame pair, `connect.py` dispatches start, finish and cancel and closes the run on shutdown, and `host_registry.py` and `host_tunnel.py` carry `pending_ae_mcp_login`. `routes/ae_claude_connectors.py` adds POST `.../claude-connectors/sign-in`, `/sign-in/finish` and `/sign-in/cancel` with `require_json_content_type` and `require_trusted_origin`, a run id on finish and cancel, and a 422 that echoes nothing. The web side is `web/src/lib/aeBoxSignIn.ts` and `web/src/components/aeConnectors/AeBoxSignIn.tsx` (button, steps panel, hook), used by `AeRailConnectors.tsx` and `AeClaudeConnectorsCard.tsx`, which show a signed-in row as connected only until the next read lands. A host or server change, or the row going away, drops pending replies and cancels an open run; Cancel waits while Finish runs. The card's connector names truncate with a title instead of breaking mid-word. Tested by `tests/host/test_ae_mcp_login.py` (a fake CLI in a real PTY), `tests/server/routes/test_ae_claude_connectors.py`, `AeBoxSignIn.test.tsx`, `AeRailConnectors.test.tsx` and `AeClaudeConnectorsCard.test.tsx`.

`0682` (2026-12-10) review fix on `0681`: the rail keeps its signed-in note. A chat's Claude loads its connectors at start and reports needs-auth until a new chat, so `AeRailConnectors.tsx` keeps a server it signed in shown as connected, with "Signed in. Start a new chat to use it.", while this session's reads still say needs-auth, and clears it once a read gives any other status. `useAeBoxSignIn`'s last argument is now `stale` (the rail passes "not connected", the card "needs sign-in"), so a failed read ends the connected phase too. The Settings card is unchanged. Tested by `AeRailConnectors.test.tsx` (success, a needs-auth read keeps the note, a failed read clears it) and `AeBoxSignIn.test.tsx`.

`0683` (2026-12-10) regenerates `openapi.json` with `scripts/dump_openapi.py` for the three routes `0681` added (`/v1/hosts/{host_id}/claude-connectors/sign-in`, `/sign-in/finish`, `/sign-in/cancel`), so `tests/server/test_openapi_drift.py` matches.

`0684` (2026-12-10) no reserved space under the last turn. `Transcript.tsx` stops rendering `LatestTurnSpacer`, which kept up to a third of the viewport blank so the latest turn could sit near the top. The component and its tests stay (`ChatPage.tsx` re-exports it) and `spacerMeasureRef` stays in `TranscriptProps`; with nothing mounted the optional call in `pinScrollOnComposerGrowth` does nothing. `useAeDockLift` (`0159`) is unchanged. Tests: `Transcript.noSpacer` and two cases in `ChatPage.historyLoad`.

`0685` (2026-12-10) review fixes to `0684`. The conversation column gets `min-h-full justify-end` when the chat has messages, so a short chat rests on the composer; the empty state is unchanged. `VirtualBubbleList`'s ResizeObserver also watches the list, whose offset moves as it grows while a bottom-aligned column keeps its height. Spacer comments in `Transcript.tsx` are updated and the test cases that passed either way are dropped. Real layout: `tests/e2e_ui/chat/test_short_chat_rests_on_composer.py` (not run by this repo's CI).

`0686` (2026-12-11) the Settings connectors card keeps each row's Comes from and Status on one line. `AeClaudeConnectorsCard.tsx` adds `whitespace-nowrap` to the shared row cell class; the name cell keeps `w-full max-w-0` and its truncating span, so long names still end in an ellipsis with the full name in `title`. No test: a class change with no logic.

`0687` (2026-12-11) gives the large-value cases of `tests/host/test_skill_content.py::test_content_byte_cap` (ids of 262 KB, 524 KB and 1.5 MB) and `tests/inner/test_ae_team.py::test_malformed_rosters_do_not_break_messages` (20 KB) explicit short ids. Pytest spells a string parameter out in full in the test id, and on 2026-12-11 a 2 MB id in the AE suite's output kept a CI box runner busy for 30 minutes and more after pytest had finished (https://github.com/analyticendeavors/omnigent-ae/pull/845).

`0688` (2026-12-10) closing a terminal kills what its pane started. New `omnigent/inner/_pane_cgroup.py` finds the pane's systemd `tmux-spawn-<uuid>.scope` (validated: under this uid's `user@<uid>.service`, owned by this uid, never this process's own cgroup or an ancestor) and kills it with SIGTERM, then `cgroup.kill`. `terminal.py` records the scope in `pane.cgroup` at launch, kills it in `close()` after `kill-server` (or the pane's descendants by pid and creation time when there is no scope), and the startup sweep `reap_orphaned_terminals()` kills a dead owner's recorded scope. The runner's idle-pane busy check (`runner/app.py`) counts a scope that holds processes outside the pane's own tree as busy. New `tests/inner/test_pane_cgroup.py`.

`0689` (2026-12-10) review fixes for `0688`. `close()` kills only the scope recorded at launch; with none recorded it makes one tmux probe (`#{pane_pid} #{pane_dead}`, 1 s timeout), skips a dead pane, refuses a scope another terminal recorded, and falls back to descendants only while the pane pid's creation time matches the launch value. The record moves out of the pane-writable private dir to a host-only `omnigent-pane-scopes/<entry>/` folder (0700, owner claim plus `scope.json` with the scope's cgroup inode); every kill re-checks the inode and fails closed, and a relaunch with no scope removes the record. The kill runs whether or not tmux is still alive, with a 0.5 s SIGTERM grace, and the rest of the teardown runs in a `finally`. Background work keeps a pane busy for at most `BACKGROUND_BUSY_CAP_S` (6 hours); the settle flag clears once a pane is seen in a scope again.

`0690` (2026-12-10) `close()`'s `kill-server` is bounded at `KILL_SERVER_TIMEOUT_S` (1.5 s) through `_pane_cgroup.bounded`, and `_tmux` kills its client when cancelled. The recorded scope is killed in a `finally` around `kill-server`, and `prepare_close()` sits inside the teardown `try`, so a hung tmux or a cancel during the probe skips neither the scope kill nor the teardown. New test: a hung `kill-server` still ends with the scope killed and `private_dir` removed.

`0691` (2026-12-10) round 3 data layer (plan Phase 2; built against the server contract of the conflicts PR). `aeWaitingCards.ts` reads `GET /v1/ae/cards/waiting?conflicts=1`, adds the `conflict` kind and the `replaced` rows, and gives `useAeWaitingShown` and `aeReplacedBy`. New `aeAnsweredHere.ts` hides a card in this tab the moment `aeAnswerItem` queues its answer and shows it again with a failed mark when the queue gives up (`aeQueuedActions.ts`, `chatStore.ts` `dequeueMessage`); `test-setup.ts` resets it before each test. New `aeComposerAnswer.ts` answers the one open card whose choice equals the composer text. `aeWaitingInbox.ts` adds `aeChatSummary`, `aeFixConflicts` (`POST /v1/ae/prs/fix-conflicts`), `aeRestoreCard` and `aeConflictItemFor`. `aeWaitingActions.ts` counts a `[card|vote|step id]` marker only at a line end, outside quotes and fenced code, and treats the Still needed and restored leads as other lines. `aePrs.ts` reads `conflict`. New `aeButtonLook.ts` holds the filled and outlined button classes. New `aeAnsweredHere.test.ts`, `aeComposerAnswer.test.tsx`, `aeWaitingRound3.test.ts`; marker cases in `aeWaitingActions.test.ts`.

`0692` (2026-12-10) round 3 cards (votes 1B, 2A, 3B, 4B, 5A). `AeWaitingInbox.tsx` groups the master chat's list by chat (`byChat`, two columns from a 720 px pane, an accordion below), fills each kind's main button, adds the phone "?" for Explain more, the one-line step and task row with its phone fit, the conflict row with new `AeFixConflicts.tsx` and Open chat, and the merge wait's conflict line. `AeQuestionCards.tsx` uses the shared button classes, puts the "?" beside the kind on a phone and Explain more at the end of the choice row, makes the pinned band opaque on a phone, and adds the "Replaced an older question · Undo" line. `AeActionDock.tsx` and `AePrCards.tsx` show conflicts in red with Fix conflicts; `AeProgressSheet.tsx` passes `byChat` in the master chat; `ChatPage.tsx` sends composer text through `useAeComposerAnswer` first. Tests: `AeWaitingInbox.test.tsx`, `AeQuestionCards.test.tsx`, `AeProgressTrack.test.tsx`.

`0693` (2026-12-10) round 3 review round 1. `aeWaitingCards.ts` counts a step whose card was answered here as covered; `aeWaitingInbox.ts` gives an answer over 2000 characters a line-only action (`lineOnly` in `aeQueuedActions.ts`, nothing posted) so a failed send brings the card back, skips `answered_pending` cards in the composer match, and adds `aeOwnRowsOnYou` (own-chat conflict rows count in the heading and the track, plan or not). `aeAnsweredHere.ts` keeps ids only, rebuilds them from the stored queue at load (`aeQueuePersist.ts`), prunes only on a read with no degraded list and restores only on a dequeued answer action. Nits: the recommended text tile keeps `AE_TILE`, Undo stays disabled after a restore and invalidates the waiting list, `ByChat` is one tree with container query classes, no Open chat on a row in its own chat, `AeFixConflicts` re-renders when its cooldown ends, `AE_BADGE_ON_FILL` is an opaque chip (4.5:1 on every palette), and the dock merge confirm gets the card background.

`0694` (2026-12-10) a `skills: none` claude-sdk launch with no private context, for the Draft reply chat. The new `ae_skills_none_env.py` sets `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` and `ENABLE_CLAUDEAI_MCP_SERVERS=false` in the CLI environment when `setting_sources == []` (never over a value already present) and passes `--strict-mcp-config`; when `AE_SKILLS_NONE_CHECK_FILE` is set, the launch is refused unless that file reads `ok` with `cli=` and `sdk=` equal to the versions about to run (`deploy/drafter-context-check.py` writes it). `claude_sdk_executor.py` calls it in `run_turn` (five lines and one import). `ae_team.py` `team_notice` returns `None` for a session labelled `ae.notice=off`, so the Draft reply chat gets no framework notice and no role preset. New `test_ae_skills_none_env.py` and a case in `test_ae_team.py`.

`0695` (2026-12-11) one name per owner for scheduled tasks. The new `omnigent/server/routes/scheduled_task_names.py` holds `refuse_duplicate_name`; `scheduled_tasks.py` calls it in `create_scheduled_task` and in `update_scheduled_task` (only when the name changes), so a name another task of the same owner already has (trimmed, case-insensitive) answers 409 naming the clash. Rows that already share a name are not touched, and other owners may reuse a name. `aeRailScheduled.ts` `isAeCheckin` matches the bare check-in name or `AE orchestrator check-in: <label>`. Tests in `test_scheduled_tasks_routes.py` and `aeRailScheduled.test.ts`, `aeSessionActivity.test.ts`.

`0696` (2026-12-11) Git mode in the chat. New `web/src/lib/aeGitMode.ts` holds the mode labels, hints, footer and the read and write hooks (cookie credentials, no bearer); new `AeGitModeChip.tsx` wraps the permission picker in `ChatPage.tsx` as one split chip, the picker gaining `chipText`, `chipClassName` and `hideTitle` props in `ComposerControls.tsx`. New `aeLookApprove.ts` and `AeLookApprove.tsx` put an Approve button and the server-bound pull request on look cards in `AeQuestionCards.tsx`. `ae_roles.py` adds the `Git mode: <mode>` line to a lead's notice and `claude_native/hook.py` strips it from the notice hash and carries it on the marker; `tests/inner/conftest.py` stubs the line so existing notice tests stay exact.

`0697` (2026-12-11) review round 1 on 0696. `aeGitMode.ts` sends the chat id in the write's mutation variables, so a reply that lands after the owner moved to another chat updates the chat it was sent for, and marks every other chat's Git mode stale after a write, so a helper's inherited mode does not lag its lead; `AeGitModeChip.tsx` reads the mode again when the menu opens and keys the Git half by chat. `AeLookApprove.tsx` takes `answered`, and `AeQuestionCards.tsx` passes it, so an answered look card shows a disabled Answered in place of Approve. `ae_roles.py` adds a Git mode line only for the three known labels, the ones `claude_native/hook.py` strips from the notice hash.

`0698` (2026-12-11) Merge for me on the waiting list. New `web/src/lib/aeMergeForMe.ts` holds every label and help line, the parser for the server's `pr` facts, the idle, armed and moved states, and the POST and DELETE calls to `/v1/ae/prs/{owner}/{repo}/{number}/yes` (cookie credentials, no bearer); new `AeMergeForMe.tsx` draws the facts line, the Merge for me button with its help line, the armed box with Take it back, and the server's refusal sentence. `AeWaitingInbox.tsx` draws it on a row whose item carries `pr` and marks the step text as the chat's words. `aeWaitingCards.ts` adds `prstep:` to the non-card prefixes and `aeIsStepId`, which `aeWaitingActions.ts`, `aeWaitingInbox.ts`, `AeQuestionCards.tsx` and `AeWaitingInbox.tsx` use, so a merge wait is a step, not a question card.

`0699` (2026-12-11) review round 1 on 0698. New `AeChatYeses.tsx`, mounted in `AeGitModeChip.tsx`'s Git mode menu, lists the stored Merge for me yeses on the chat's first 10 tracked pull requests (read through `GET /v1/ae/git-mode?pr=` each time the menu opens) with Take it back, so a yes stays reachable after its merge-wait row is gone. `aeMergeForMe.ts` returns the stored yes from the POST, counts a lost answer (network error, 20 second timeout, 5xx) as unsure rather than refused, keeps Take it back whenever a yes was seen or may exist, and adds the checking state for a yes whose head is not read; `AeMergeForMe.tsx` arms from the POST answer until the waiting list reads it and guards the press with a ref against a double click.

`0720` (2026-12-12) brings the next question card into view after an answer. The tall card reveal (`0542`) releases the chat's bottom follow, so the next pending card opened under the composer. `useAeRevealTop.ts` now leaves a handoff mark (time and scroller) when a pending card that was in view is answered or leaves the pending stack; a new pending card in the same chat within `AE_ANSWER_HANDOFF_MS` (5 s, rule `aeFollowsAnswer` in `lib/aeRevealTop.ts`) opens at its top when taller than the view, or re-engages the bottom follow when it fits (`scrollToBottom` added, optional, to `ConversationScrollLock` in `conversation.tsx`). A wheel, touchmove or keydown on the scroller after the mark cancels it; the tap on the answer does not. One rule in `AeReadFirst.css` hides the round Go to bottom arrow while the Jump to the question pill shows in the main chat.

`0721` (2026-12-12) fixes review round 1 on `0720`. Every pending card registers with `useAeRevealTop` while pending, and a mark wakes them one frame after the commit, in order (the next card below the answered one, else the first pending card), so a card whose 1.5 s watch ended before the answer still takes the handoff. The mark needs a press inside the card (click or keyup) and the card in view when it leaves the pending stack, carries the conversation id (new optional fourth argument, passed by `ApprovalCard.tsx`) and the card's id, cancels on a `transcript-scrollbar-drag` or a Jump to the question pill press as well, and clears with its listeners when the 5 s window ends. A handed-over card counts as following the bottom for the rest of its watch. The drag event name is `AE_SCROLLBAR_DRAG_EVENT` in `lib/aeRevealTop.ts`.

`0722` (2026-12-12) fixes the fix check on `0721`. A woken card always takes the mark, so the wake stops at the first card in order even when the view is at the bottom. Only an answer the card sends counts: `ApprovalCard.tsx` wraps its submit with `aeAnswerVia` (exported by `useAeRevealTop.ts`), in place of any click or keyup inside the card. The mark comes from a second effect keyed only to `pending`, so a re-run for a new scroll lock or conversation id never marks, and a card revealed before registers as a waiter without moving on mount. `AeAnswerHandoff.test.tsx` covers the answer paths on real cards.

`0723` (2026-12-13) joins the paused and on-you pills on a narrow track. `AeProgressTrack.tsx` sized its width steps for "N left" and one pill; the paused pill (76 px, never shrinking) came later, so on a phone's 131 to 155 px track "2 on you" was cut to "2...". While a pop-up is open the blocks give way to the line under 270 px (not 200), and under 215 px the paused and on-you pills hide and a pink `JoinedPill` shows a pause icon and their total. With only a paused pill, the row is unchanged.

`0724` (2026-12-13) fixes review round 1 on `0723`: the paused pill took the 270 px leading even with no progress record, where no line is drawn under the row. `Pills` now passes the 270 px leading only to a row above the line, else the 200 px one as before.

`0725` (2026-12-13) closes the last item of [issue 272](https://github.com/analyticendeavors/omnigent-ae/issues/272): the web no longer hard-codes `analyticendeavors/omnigent-ae` as the one repo with a deploy state. `aePrDeploy.ts` drops `AE_RELEASE_REPO` and `aeHasDeployState`; the merged-PR card, the deploy status line and the action dock ask the server for every merged PR they show, and `pr_deploy.status` answers `unknown` for any repo that is not `AE_RELEASE_REPO` before any GitHub call. `aePrReceipt` ends a merged PR at "merged" when the deploy state is `unknown` (it also does so when GitHub is off, which used to stay purple).

`0726` (2026-12-13) fixes review round 1 on `0725`. An `unknown` deploy state also means GitHub failed or no token on AE's own release repo, so ending the receipt at "merged" on every `unknown` hid a pending deploy for good (the query stops polling on `unknown`). `pr_deploy.status` now adds `release` to its answer: false only when the repo is not the release repository (or none is set), true otherwise. `AePrDeploy` gains `release?: boolean`; `aePrReceipt` ends at "merged" only for `unknown` with `release === false`, and a missing field (an older server) keeps the purple look. `AePrDeployStatus.tsx` ignores `release === false` entries, so one merged PR of another repo in a fold no longer hides "live in ...". `AePrDeployStatus.test.tsx` now expects the one `/deploy` request for another repo (it still asserted none) and covers the mixed fold; `AePrCards.test.tsx` asserts exactly one `/deploy` request.

`0727` (2026-12-13) makes the runner's ordered-ingest gate cancel-safe. A message handler takes a ticket and waits for `now_serving` to reach it; when the runner tunnel dropped, `_cancel_dispatch_tasks` cancelled handlers parked in that wait, their tickets were never consumed, and every later message for the conversation waited forever. `omnigent/runner/ingest_gate.py` adds `ordered_ingest`, an async context manager now used by `post_session_events`, `_check_and_start_next_turn` and the `/compact` handler: a ticket cancelled before it is served is recorded as abandoned and skipped when serving advances, and a cancelled ticket that is currently being served advances as the old `finally` did. Order for live tickets is unchanged. Tests: `tests/runner/test_ingest_gate.py` and `test_cancelled_waiting_message_does_not_block_later_messages` in `tests/runner/test_app_sessions_native_workflow_messages.py`.

`0728` (2026-12-13) fixes review round 1 on `0727`. Session teardown pops the per-session ingest counters and condition while a handler can still hold a ticket; on exit that handler wrote its serving counter back into the popped state, so a recreated session with the same id waited forever on ticket 0. `ordered_ingest` now touches the counter or the abandoned set only while its condition still owns the key, and otherwise just wakes its own waiters. Tests add the teardown case (served and cancelled holder), a waiter woken and then cancelled, several consecutive abandoned tickets, and an empty abandoned set after each ordering test.

`0729` (2026-12-13) closes the last teardown gap in the ordered-ingest gate (follow-up to `0727` and `0728`). A handler waiting on a session's old ingest condition at teardown re-checked the new generation's `now_serving`: it slept forever on a condition nobody notified, or, once a recreated same-id session reached its number, ran concurrently with that session's ticket. `ordered_ingest` now raises `IngestGateClosed` when the condition no longer owns the key, and session teardown calls `close_ingest_gate` on the popped condition after the pops so orphaned waiters wake and raise. `post_session_events` and the `/compact` handler return 409 `session_closed`; `_check_and_start_next_turn` logs at info and returns. A closed waiter touches no counters. Tests in `tests/runner/test_ingest_gate.py` cover the teardown wake and the new generation reaching the old waiter's number first.

`0730` (2026-12-13) fixes review round 1 on `0729`. In `delete_session` teardown the `await close_ingest_gate(...)` sat in the middle of the run of synchronous pops, so a yield there could let a recreated same-id session create terminal locks or interrupt entries that the later pops then deleted, and a cancel there would skip the remaining pops. It now runs after the last synchronous pop; the three ingest dict pops stay back to back with no await.

`0731` (2026-12-13) keeps a step hidden while its card's answer waits in the answer queue. `aeInboxItems` in `aeWaitingInbox.ts` passes `[...questions, ...(queued ?? [])]` to `aeMovesWithoutCard`, so a queued card covers the step that names it by `card_id` (still only for this chat and its family). Tests in `aeWaitingCards.test.ts`: queued own, family, other-chat and unrelated cards.

`0732` (2026-12-13) keeps the phone dock clear of the chat header and fits Fix conflicts in its row. `AeFixConflicts.tsx` small variant sets `max-md:min-h-0` (was `max-md:h-auto`, which left the 44 px phone minimum inside the 28 px row). `aeTrayMaxHeight` in `aeActionDock.ts` takes an optional `top` (the chat header's bottom) and `useAeTrayCap` in `AeActionDock.tsx` passes it. Tests in `AeFixConflicts.test.tsx`, `aeActionDock.test.ts`, `AeActionDock.test.tsx`.

`0733` (2026-12-13) review round 1 on `0732`: in `aeTrayMaxHeight` the 96 px floor is capped at the room between the header and the bar when `top > 0`, so a short visible viewport cannot push the tray over the header. Test in `aeActionDock.test.ts`.

`0734` (2026-12-13) colors the sidebar's scheduled badge (the alarm and next run time a check-in puts on an idle row) with `text-info` instead of `text-muted-foreground` in `AeSessionActivity.tsx`, so a chat waiting on a check-in stands out from a plain review row. Test in `AeSessionActivity.test.tsx`.

`0735` (2026-12-14) browser pane screenshot and tab note (issue https://github.com/analyticendeavors/omnigent-ae/issues/370). The desktop app captures the chat's agent view, which does not paint while the pane shows another browser tab, so `browser_screenshot` failed with `UnknownVizError`. New `web/src/lib/aeBrowserRevealAgentTab.ts`: for a screenshot of the chat on screen whose pane has another tab selected, it selects the agent tab (`useBrowserTabs.ts` subscribes), waits two animation frames, captures, retries once after 300 ms, and turns a rejected capture into an error that says the pane shows another tab and to retry or open the Agent tab; a chat that is not on screen gets a clear error and no tab switch. `useBrowserAgentRelay.ts` routes the screenshot case through it (the test that expected a background chat's screenshot to succeed now expects the error). In `omnigent/tools/builtins/browser.py`, the navigate, snapshot and screenshot descriptions say the tools act only on the Agent tab, the owner's other tabs share its sign-in, and browser_navigate reloads the Agent tab after a sign-in elsewhere. The snapshot walk (`browserActionScript.mjs` in the desktop app) stays out of scope. Tests in `aeBrowserRevealAgentTab.test.ts`, `useBrowserAgentRelay.test.tsx`, `useBrowserTabs.test.tsx` and `test_browser_agent_tab_note.py`.

`0736` (2026-12-14) review round 1 on `0735`. A screenshot of a chat that is not on screen is captured directly again (patch `0216`'s staged capture handles it), so the other-chat error is gone and the relay test that expects a background chat's screenshot to succeed is restored. `aeCaptureAgentTab` takes a `view` with `mounted()` and `alive()` getters read fresh after every wait: it skips the reveal when the user switched chats, re-selects the agent tab before the retry, and stops when the relay unmounted. Each frame wait is raced with a 100 ms timer so a minimised window cannot stall the capture. A blank data URL counts as a failed capture and is retried once; when both attempts fail the error keeps the underlying text and adds the agent-tab hint. A screenshot on the viewed chat leaves the pane on the Agent tab (intended). Tests in `aeBrowserRevealAgentTab.test.ts`, `useBrowserAgentRelay.test.tsx` and `useBrowserTabs.test.tsx`.

`0739` (2026-12-14) diagnose and retry blank browser screenshots (issue 905). The desktop app can return an empty image for the Agent tab even while it is showing. `aeCaptureAgentTab` retries a blank capture up to 3 attempts in all (gaps 300 and 700 ms) on both the reveal and the non-reveal path, checking `view.alive()` before each wait. When every attempt is blank the error ends in one line, `[diag attempts= len= attached= hasView= url= vis= focus= reattach=]`, built by feature-detecting the desktop bridge (`browserHasView`, `browserSetActive`, and the last `onBrowserHostActiveChanged` payload that `useBrowserAgentRelay.ts` records through `aeTrackBrowserHostActive`); a missing method shows `n/a`, and no conversation id, url or title is included. Only a chat that is on screen with the last attached id equal to its own gets one detach and re-attach and a final capture; a good one is returned as success. `AE_BLANK_CAPTURE_ERROR` no longer says the page is not on screen as fact. Tests in `aeBrowserRevealAgentTab.test.ts` and `useBrowserAgentRelay.test.tsx`.

`0740` (2026-12-14) review round 1 on `0739`. In `aeDiagnoseBlank`, the relay being alive, the chat being on screen, the pane still selecting the Agent tab, the last attached id and the time budget are re-read right before the detach and again before the attach; after the detach only an empty or own attach state allows the attach, otherwise the result is `reattach=skipped` and the newly shown chat's pane attaches its own view. A rejected or `{ok:false}` attach is retried once while ownership holds and reports `reattach=failed`; a failed detach stops the recovery. `aeCaptureAgentTab` has one overall budget (`AE_CAPTURE_BUDGET_MS`, 20 s) that ends the retries and the re-attach, and passes `deadlineAt` to each `browserScreenshot` call (an older shell ignores it, so only the between-attempt budget applies). `useBrowserAgentRelay.ts` starts the attach-event tracking when the hook mounts. Tests in `aeBrowserRevealAgentTab.test.ts` and `useBrowserAgentRelay.test.tsx`.

`0741` (2026-12-14) review round 2 on `0739`/`0740`. In `aeDiagnoseBlank`, `onScreen()` no longer includes the time budget; only the detach decision and the follow-up capture check it. After a successful detach both attach attempts depend on ownership alone, so a slow `browserHasView` plus detach cannot leave the view detached. If the budget is spent after the attach, the capture is skipped and the diag says `reattach=nocapture`. Test in `aeBrowserRevealAgentTab.test.ts` with fake timers.

`0744` (2026-12-14) attach the agent view before a screenshot and fail fast when no pane shows it (issue 905). Live evidence on the 0.25 desktop shell: the Browser pane showed the page, but the action's view was detached (a snapshot reported the 1280x800 size of a detached view) and every capture was empty. `aeCaptureAgentTab` reads the pane marker (`[data-browser-pane-conversation]`) and, when this chat is the one mounted, the pane is this chat's and its Agent tab is selected, calls `browserSetActive(id)` once (feature-detected, never throws; a no-op resync in 0.25 when already active), waits two frames and then captures. When no pane in this window shows this chat's view, a blank first capture returns at once with an error saying so, with no retries and no attach; a non-blank capture of an off-screen chat is still returned. The blank recovery also attaches directly, with no detach first, when the attached chat is unknown or none and the pane is this chat's. The diag line gains `pane=same|other|none set=ok|err|skipped mounted=same|other|none`, still without ids, urls or titles. Tests in `aeBrowserRevealAgentTab.test.ts` and `useBrowserAgentRelay.test.tsx`; the 0739 to 0741 tests now mount a pane marker and skip the new first attach call.

`0745` (2026-12-14) review round 1 on `0744`. A pane counts only when it is active, visible and not in a closed or aria-hidden rail: `BrowserPane` renders `data-browser-pane-active="true"` only while `active` and it has a view, and `aePaneRel` also needs non-zero client rects and no `[aria-hidden="true"]` or `[data-state="closed"]` ancestor, so a pane kept mounted behind a closed rail can no longer win over a visible pane of another chat or draw a view over the chat. The pane and the mounted chat are re-read right before the pre-capture attach and before every recovery bridge call; if ownership is lost after the pre-capture attach and this chat is still the attached one, the view is detached. The "no pane" fail-fast re-reads the pane after the first capture, so a pane opened during the capture takes the normal attach and retry path. The direct recovery attach (no detach first) now respects the 20 s budget; only a re-attach after our own detach ignores it. Tests cover every case, and `BrowserPane.test.tsx` joins the `web-test` list.

`0757` (2026-12-15) end a screenshot that never finishes and keep the real error (issue 905). On the 0.25 desktop shell the first capture of an attached, visible view rejects with `UnknownVizError` and the next `capturePage()` calls never settle. Each ran to the whole 20 s budget (`AE_CAPTURE_BUDGET_MS`, under the server's 30 s `_BROWSER_ACTION_AWAIT_S`) and came back as the shell's generic "page didn't respond" text; after a tab reveal, that text also replaced the first attempt's real error. In `aeBrowserRevealAgentTab.ts`, `aeCaptureOnce` ends one capture call after `AE_CAPTURE_ATTEMPT_MS` (5 s), passes that time to the shell as `deadlineAt` and also races it in the page, because a shell older than that option ignores it. A capture that hung is not retried, and its error names the last error a capture gave in the same chat (cleared by a good capture). The capture fault itself is upstream's: https://github.com/omnigent-ai/omnigent/issues/17758. Tests in `aeBrowserRevealAgentTab.test.ts` with fake timers.

`0758` (2026-12-15) review round 1 on `0757`. The remembered capture error is kept per chat for `AE_CAPTURE_ERROR_KEEP_MS` (10 minutes, renewed by each hang that names it), so another chat's capture no longer clears it. `aeDiagnoseBlank` returns the error of a re-attach capture that hung or was rejected (`reattach=hung` or `reattach=error`) instead of calling it blank. A hang after a tab switch comes back without the agent tab hint. `SHELL_TIMEOUT` recognises the desktop app's own timeout texts as a hang by wording, not by the clock. In `web/electron/src/aeBrowserCapture.js` the default `timeoutMs` is 4500 (was 10000), under the page's 5 s: captures queue per view there, so a hung one used up the next request's time. The official 0.25 shell has no such queue. Tests in `aeBrowserRevealAgentTab.test.ts` and `web/electron/test/aeBrowserCapture.test.js`.

`0746` (2026-12-14) pasted files on a question card. `QuestionCard` in `AeQuestionCards.tsx` uses `useComposerAttachments`: `onPaste` sits on the reply input and on a run card's textarea, and the card renders `ComposerAttachments` and the composer's error row (`ComposerFeedbackRow`) inside the pinned answer row. `onPaste` now accepts an `<input>` as well as a `<textarea>` (the range-insert fallback appends when the selection reads null). `aeAnswerItem` takes `files`: with files it skips the `/v1/ae/cards/{id}/answer` route (text only) and delivers through the `lineOnly` queue path long answers take, so the line keeps its `[card id]` marker; files with no words send "see the attached file(s)". `aeDeliver` and `chatStore.enqueueFor` pass the files onto the `QueuedMessage`, whose send paths already upload them. Send, Enter, a choice tile and Done all carry the files, which clear only after the answer queues. `Section` keeps an `attached` map by card id beside `drafts`, so files survive a card switch, count as a held reply for a card answered elsewhere, and clear on Dismiss.

`0747` (2026-12-14) review round 1 on `0746`. With files, `aeAnswerItem` queues a card's line with an `answer` action (not `lineOnly`) while the answer fits `AE_CARD_ANSWER_MAX`, so `aeQueuedSent` posts `/v1/ae/cards/{id}/answer` with `deliver: "client"` after the line and its files send; `settle_from_message` settles only `SETTLE_KINDS` (vote, run, decide), so task and look cards stayed open before. Steps, and a card answer over the limit, keep `lineOnly`. `aeAnswerLine` puts `[card id]` on its own line when the answer spans lines: a marker ending a quoted (`>`) line counts for neither `aeMarkersIn` nor the server's `card_markers`, so the card never showed queued and `queuedRef` blocked a resend. `useComposerAttachments` gains `keepText` (off by default, so the composer is unchanged): the card's paste of files and text attaches the files and leaves the text to the plain-paste path. `aeQueuePersist` counts a restored entry with `fileNames` whose text ends a line in a `[card ...]` or `[vote ...]` marker apart, and its notice says to delete the queued line and answer the card again instead of attaching the files again.

`0748` (2026-12-14) review round 2 on `0746`/`0747`. A card answer whose send fails (an upload refused) is requeued by `queuedSendOptions.onError` with `requiresRetry`, its files and its `[card id]` marker; `eligible()` leaves such a line out, so `aeQueuedPosition` missed it and `QuestionCard` read open with its box cleared while `queuedRef` stayed set. New `aeQueuedRetry` (in `aeWaitingActions.ts`) finds a `requiresRetry` answer line carrying the item's marker; only `QuestionCard` uses it, counting it as done and showing "Not sent, in your queue (Retry)" in the amber tone. Deleting the line clears `done`, which resets `queuedRef`. `aeQueuedPosition`, the "Also waiting" rows and the holds are unchanged, and the background flush, which requeues without `requiresRetry`, still reads as queued.

`0749` (2026-12-14) a stopped chat in Your move is one row (vote A, "One row each"). New `AeStoppedRow.tsx` replaces the nested card (the "stopped on you" heading, the STOPPED badge, the title repeated with ": stopped with an error", Open chat, Dismiss, Jump): a red dot, the title truncated on one line, the red cause, the time, then Retry (filled), Fix it, Open › and ×; below a 560 px row width it stacks into title and time, cause, buttons. `AeWaitingRow` in `AeWaitingInbox.tsx` hands `stopped` items to it, `StoppedActions` is gone, and a chat whose only items are stopped rows draws no group heading. New `lib/aeStoppedRow.ts`: `aeStoppedParts` reads the server's new `reason` (else the part of `text` after "title: "), `aeStoppedRetry` picks `continueFailedTurn` for the codes in `CONTINUE_TURN_ERROR_CODES` (kept equal by a test), nothing for `context_length_exceeded` and `budget_exhausted` (Fix it becomes the filled button), and `retrySession` otherwise, as the in-chat error banner does; after Retry the row shows "Retry sent" with the time until that failure leaves the list. Fix it queues `aeStoppedFixLine` into the chat that draws the list with `aeDeliver`, the way Fix conflicts does. `AeWaitingItem` gains `code` and `reason`. Tests in `AeWaitingInbox.test.tsx` and `aeStoppedRow.test.ts` (added to the `web-test` list). The server side (`_stopped_items` adds `code` and `reason`; `STOPPED_REASONS` gains "model service error" for `transient_upstream_error`) is out of tree.

`0750` (2026-12-14) review round 1 on `0749`. `aeStoppedFixLine` carries only `/c/<sid>` and the cause as one of the server's fixed phrases (`aeStoppedFixedCause`; any other words read as "stopped with an error"), never the chat's title: a chat can rename itself, and the line reaches the lead as the owner's. Retry sent and Fix it queued are kept per failure (`id@asked_at`, `aeStoppedSentAt` and `aeStoppedFixed`) and read on every draw, so a mounted row whose chat fails again shows both buttons again. `aeRetryStopped` reads the chat with `getSession` first and returns "stale", posting nothing, when it is archived, not `failed`, or has a pending elicitation; the row then toasts and reads the waiting list again. `aeStoppedRetry` offers Retry only for the error banner's `RETRYABLE_ERROR_CODES` (now exported from `StatusBlocks.tsx`; `AE_RETRYABLE_CODES` is the copy a test pins) and the "lost its runner" phrase; every other code, and no code, gets Fix it as the main button. An older server's text splits on the fixed phrases, so a blank `session_title` still yields the cause. Tests in `aeStoppedRow.test.ts` and `AeWaitingInbox.test.tsx`.

`0751` (2026-12-14) review round 2 on `0749`/`0750`. The held Retry sent and Fix it state was keyed on `id@asked_at`, but `asked_at` is the chat's `updated_at` and a Retry moves it, so a poll that still showed the chat failed brought Retry and Fix it back and a second tap posted again. New `web/src/lib/aeStoppedSent.ts` (no imports) holds both by session id: `aeStoppedPrune` in `fetchAeWaiting` drops every chat whose stopped item is not in a fresh list (a list with `stopped` in `degraded` clears nothing), and an entry ends 90 seconds after the tap (`AE_STOPPED_HOLD_MS`), deleted when read; `AeStoppedRow` sets a timer to draw itself again when the hold ends. Tests in `aeStoppedSent.test.ts` (added to the `web-test` list) and `AeWaitingInbox.test.tsx`: a poll with a newer time keeps Retry sent with no second post, Fix it stays queued, the item leaving the list and coming back offers Retry, and the hold ends after 90 seconds with fake timers.

`0752` (2026-12-14) test change only, after CI on `0749` to `0751`. Three `AeProgressTrack.test.tsx` tests found a stopped chat by its raw item text ("<title>, stopped on you"), which the old nested card drew and the one row does not (it draws `session_title` and the cause apart). Their fixtures now use the server's shape (`"<title>: <reason>"` with `code` and `reason`; the other chat's title is "H1 notes builder" so the tests that check it is absent still see the row's title) and the positive checks read `ae-stopped-title` and `ae-stopped-cause`.

`0753` (2026-12-15) reads the progress view again when a card leaves the waiting list. After the owner answered a card whose answer was queued, the card left both `items` and `queued` once the answer sent, but the progress view (read on a 60 second timer when the chat is idle) still said the step and its card were open, so Your move rebuilt the step as a task row until the next read (`0731` only covers a card that is still queued). New `web/src/lib/aeSettledCards.ts` (`aeListedIds`, `aeCardSettled`); `useAeProgress` subscribes to the waiting list's cache and invalidates the progress query when a card the previous list showed, open or queued, is gone. A card that is only added or moves between open and queued reads nothing. Tests in `useAeProgress.test.tsx` and `AeActionDock.test.tsx` (the step linked to a queued card has no task row).

`0754` (2026-12-15) fix round 1 on `0753`. A degraded waiting list (non-empty `degraded`, or no body) now neither triggers a progress read nor moves the baseline (`aeHealthyIds` in `aeSettledCards.ts`), so a card that settles before the next healthy list is still seen leaving; only healthy lists are compared. The invalidation passes `cancelRefetch: false`, so the several mounted `useAeProgress` callers (dock, sheet, review offer) share one in-flight read instead of restarting it: one departure is one request. Tests in `useAeProgress.test.tsx` (degraded then healthy list; three subscribers, one request; the not-read-again checks wait 150 ms) and `AeActionDock.test.tsx` (a queued card leaves while the progress mock still says open, the view is read again and no task row shows; the older queued test is named for `0731`).

`0755` (2026-12-15) fix round 2 on `0753`. `0754` kept an in-flight progress read (`cancelRefetch: false`), but a poll that started before the server settled the card could return the old view and win. One departure is now acted on by the first mounted caller only: `aeFirstToAct` in `aeSettledCards.ts` is a guard keyed by the waiting-list read (a `WeakMap`, so two reads in the same millisecond stay apart) and the chat. That one invalidation uses the default `cancelRefetch: true`, so an in-flight read is cancelled and a fresh one runs. Tests in `useAeProgress.test.tsx`: three subscribers still make one request, and a poll in flight when the card leaves is replaced by a fresh read that wins.

`0759` (2026-12-15) one comment on a YouTube video. The comment cards' video title links to the comment, and `isAeYoutubeVideoUrl` (`0680`) refused that address, so the page could only open the video. It now also admits `https://www.youtube.com/watch?v=<id>&lc=<comment id>`: `lc` once, after `v`, on the watch page only. A comment id is letters, digits, `_` and `-`, a reply's id is two such parts with one `.` between them, and the whole id is at most 120 characters, the limit of the server's `COMMENT_ID` (which admits dots anywhere, so this is the stricter of the two). Any other parameter, a second `lc`, an empty one, a fragment and another host stay refused, and the URL must still read back unchanged through `new URL`. The page keeps its fallback to the plain video for a host without this patch. Tests in `aeExternalUrls.test.ts` and `useExtensionHostServices.aeGithub.test.tsx`.

`0764` (2026-12-16) scheduled task settings for stores without a database (test fakes) end with their store. `task_project.py`, `retention.py` and `task_account.py` kept them in module dicts keyed by `id(store)`; CPython reuses a freed address, so a later test could read an earlier one's project. The settings now sit on the store object (new `store_memory.py`). The database path is unchanged. Test: `test_store_memory.py`.

`0770` (2026-12-16) fix rounds go back to the same builder and first reviewer. The role preset text now says, in the one-reviewer and many-reviewer lines alike (one constant, `REVIEW_ROUTING` in `ae_reviewers.py`): a first review starts fresh, every builder and reviewer description names "PR N", each fix round goes to the PR's builder and each fix check to reviewer 1 with SendMessage (post_message for a child session) with the diff since the head it saw, a fresh start only when that helper is unreachable, past 150k context or the fix diff is over about 200 lines, and at most 2 fix rounds per PR. Measured over 28 days: 93% of fix rounds and fix checks started a fresh agent at about 45k tokens before any work. The one-reviewer line used to carry the old "never an existing session" rule for an agent slot only; it now carries the new text for every slot. The warn-only notes that back it are in `spawn_watch.py`, not in this patch.

`0771` (2026-12-16) review fix of `0770`. Other lines of the same notice still said an agent reviewer is "a fresh session each review" and "never an existing one", which contradicted sending a fix check back to reviewer 1. They now say "for each first review", the lead-picks line says fix checks go back to reviewer 1, and the module docstring matches.

`0772` (2026-12-16) the vault card for `request_secret`. `AeSecretCard` draws one card per open request at the end of the chat, outside the virtualized list so that scrolling cannot drop a half-typed value. The field is uncontrolled: React copies a controlled input's value into its `value` attribute, where a page snapshot would carry it, so only the length is state. Saving calls `authenticatedFetch` directly, since a React Query mutation keeps its variables. The field stops its own paste event, because the voice snips listener on the window moves a pasted image into the composer. The waiting kind `secret` gets a label, a track word, a place in the chat's summary and a row whose one button opens the card; its `secret:` prefix keeps it off every answer path. Tests in `AeSecretCard.test.tsx`, `aeSecretRequest.test.ts` and `Transcript.secret.test.tsx`, and beside the lists.

`0775` (2026-12-16) a scheduled-task table's ready mark ends with its database engine. `retention.py`, `task_project.py` and `task_account.py` remembered which engines already had their table by `id(engine)`; CPython reuses a freed address, so a new engine could be taken for a freed one and its table was never created. The engines are now held in a `weakref.WeakSet`. The server keeps one engine for its whole life, so this was seen only in tests. Test: three cases in `test_store_memory.py`.

`0776` (2026-12-17) one count of chats at work. The sidebar row, the header chip, the app icon (top-level scope) and the status menu show the server's `slots_used` from `GET /v1/ae/capacity` through `lib/aeSlotsUsed.ts`: asked again when a chat enters or leaves working in the conversation list (at most once in 5 seconds), every 60 seconds, never while hidden; the browser's own count only until the first answer. The status menu no longer refuses Working for a blocked, review or parked chat. Tests: `AeSlotsPill.test.tsx`, `AeStatusMenu.test.tsx`.

`0777` (2026-12-17) a message the session limit asks about can be saved instead of waiting inside its own request. `omnigent/server/ae_input_hold.py` is a registry of two hooks the AE layer fills (`held_messages.py`); with none registered nothing changes. `_evaluate_input_policy` calls `before` ahead of the policies (a chat with a saved message takes the next one behind it; an id already sent is answered, not sent again) and `on_ask` ahead of the approval gate, and takes the event as the client sent it (`original_body`), because a slash line is evaluated as text. Both branches of `POST /events` answer `{"queued": false, "held": true}` with an `idle` edge when no turn runs, or 409 when a save failed. In the web client `lib/aeHeldMessages.ts` and `AeHeldMessages.tsx` put a returned message back in the box beside what is typed, remember its id in this browser so a lost acknowledgement never inserts it twice, and show a line that may have arrived with Copy. The box's insert listener now adds a second insert to the first when both land before a render. Tests: `aeHeldMessages.test.tsx`, and `test_held_messages.py` in `ae_omni_policies`.

`0778` (2026-12-17) review fix of `0777`: the server, not the browser, owns the record of what went back. `lib/aeHeldMessages.ts` claims a returned message (`take` answers a `take_id`), reads its pictures, renews the claim, and inserts only when that succeeds, so a slow download cannot insert what another device already has. The note that an acknowledgement is owed moved from `localStorage` to `sessionStorage`, where the draft lives: another tab took it for its own and deleted words that had gone with a closed tab. A line that may have arrived is shown from the server's list, with its pictures or files, until Dismiss; the browser keeps no copy. `AeHeldMessages.tsx` keeps asking while a message is waiting or being released and the page is visible (every 2 seconds at first, then every 15), with no end time, where it used to give up after a few minutes. In `ae_input_hold.py` the answers for a saved message and for a repeated id send the chat's present status to its pages instead of `idle`, which hid a running turn. Tests: `aeHeldMessages.test.tsx`, `test_held_messages.py`.

`0779` (2026-12-17) a saved message is shown as the sender's own bubble, and every send path knows the `held` answer. `store/aeHeldBubbles.ts` (pure) merges what `GET /v1/ae/held` lists into `pendingUserMessages`, matched by `stable_id`: saved entries carry `aeHeld`, sit at the end, and are left alone by the rules that clear or promote sent bubbles (idle, stop, first in first out receipts, reconnect). `AeHeldMessages.tsx` still makes the only request; it also names the saved ids it no longer sees, and the answer's `delivered` tells a message that went in from one that was taken back. `send`, `sendSlashCommand` and the background flush treat `held` as saved (box empty, not working, no retry, a card's line counts as not sent) and `duplicate` as already there. Receipts name the sender's id in `cleared_stable_id`, and pending inputs in the snapshot carry `stable_id`, because a native chat gives the message a new item id and the page never saw the pending id of a message the server sent. The wording and the button's name live in `lib/aeHeldNote.ts`. Tests: `aeHeldBubbles.test.tsx`.

`0780` (2026-12-17) review fix of `0779`: ids decide whether a saved message went in, not its words, its place in the list or an idle chat. A line the server still lists as waiting keeps its bubble unless this page knows its own id to be in the chat, from the item or from a receipt; the store keeps the last 256 receipts of a chat in `aeReceipts`, so an answer that arrives after the receipt adds nothing. A line that went in without a receipt has the state `delivered`: it looks like any sent message, idle does not clear it, and it leaves when its receipt or its item arrives, or when a full read of the chat shows that it is not there. Words are compared only where an item has an id of its own (a native chat, a command line), and then whole, with the same files and the same author, never older than the save, each item for one line; the `[Attached: ...]` marks a native harness adds are removed by name. After a reconnect the recovered items are matched to saved lines first, and only the rest clear ordinary bubbles from the front. In a chat with no saved line the upstream rule runs on the upstream list, unchanged. Tests: `aeHeldBubbles.test.tsx`, and `test_held_messages.py` for the id the server gives to an event that had none.

`0783` (2026-12-17) a new agent tool, `browser_press_key`, for the desktop app's Browser pane. The app's own page walk (0.21 and later) leaves out dialogs in zero-size wrappers, shadow roots and frames ([issue 370](https://github.com/analyticendeavors/omnigent-ae/issues/370)); an open dialog holds the keyboard focus, so Tab, Enter, Space and Escape reach it. The runner refuses a call without `key`; the relay sends the app's typed `press_key` action with only `key`, `ref`, `snapshot_id` and `selector`, never a page script.

`0784` (2026-12-17) review fix of `0783`: the tool text and the desktop snapshot note say that a page can draw a false focus ring while the key goes into a frame from another site, so nothing is confirmed this way on an untrusted page. A check of the focused element belongs in the desktop app.

`0785` (2026-12-17) the rabbit hole check's card. `AeRabbitCard` sits flush on the composer's workspace bar while the waiting list holds a `rabbit` item for the chat: the worked time, the asks of the progress record with a state and a bar each (five at most), and Keep going, Hand off what is left (with a second step) and Park it. The words are built in `lib/aeRabbitCard.ts`. Park it paints the new status on the cached rows with `overlayAeStatusIntoCaches`, which moves from `AeStatusMenu.tsx` to `lib/aeStatusOverlay.ts` so both can use it. The waiting list draws the item as a CHECK row with Keep going and Open chat, and no x, since it is no question card. Tests: `AeRabbitCard.test.tsx` and two cases in `AeWaitingInbox.test.tsx`.

`0787` (2026-12-17) a sent conflict fix and a moved look card. Fix conflicts marks the shared waiting list at once (`lib/aeConflictFix.ts`, with a 30 second hold so an older read in flight cannot bring the conflict back), shows "Sent to" the chat with the time, and after the server's 30 minute wait "Fix sent ... did not clear it" with Ask again. `AeFixingRow` lists a sent fix in the Timeline's machine finish. The inbox, the counts and the refresher leave out `fixing` items. A look card reads `live_head` and `merge_pr.filed_sha` (`lib/aeLookHead.ts`): it names both commits when they differ, its buttons act on and name the live one, and a `merge_head_moved` refusal rereads the list and the gate and says to press again. Tests: `AeFixConflicts.test.tsx`, `AeLookApprove.test.tsx`, `AeWaitingInbox.test.tsx`, `aeWaitingRound3.test.ts`, `aeWaitingRefresher.test.ts`.

`0788` (2026-12-17) review fix of `0787`. Approve on a look card sends the head it shows (`{"sha": ...}`), so a card the merge watcher moved since approves nothing the owner did not see named. The click's own Sent chip ends when the list shows another send or after `AE_FIX_HOLD_MS`. The dock's track skips a sent fix when it names the owner's first wait, and a Timeline with no plan lists the sent fix as `AeFixingRow` too. Tests: `AeFixConflicts.test.tsx`, `AeLookApprove.test.tsx`, `AeProgressTrack.test.tsx`.

`0789` (2026-12-18) the swap card and the moon (session limit step 6). `AeStartCard` sits above the message box while this chat has an open limit card (`elicit_hold_`) and the server answers `GET /v1/ae/start-card` with `on`: the server's count as the question, Start it, Not now, and a tile per chat at work with Park it; each press posts once to `POST /v1/ae/held/{id}/start` (`lib/aeStartCard.ts`), and Park it paints the parked status with `overlayAeStatusIntoCaches`. `AeStartCardView` draws from props, for the starter chat's card later. While the card is on, `Transcript.tsx` leaves the limit card out of the chat and the dock, and `ChatPage.tsx` keeps the message box open with its own placeholder; off or unanswered, the approval card shows as before. `AeHeldNote` says "press Start" while the card is on (`AE_HELD_NOTE_START`). `fetchAeSlotRules` reads the resting rows when `moon` is set and `lib/aeResting.ts` keeps them; `AeStatusIcon` draws a muted moon named Resting, and the sidebar row greys through `has-[[data-ae-resting]]`. Three review findings of the saved bubbles (`store/aeHeldBubbles.ts`): a duplicate's bubble, whose `savedAt` is 0, is bounded by its own time; a command alike takes no saved line while the limit's card is open; past 256 receipts the ordinary ones go first, and those about saved messages (`saved`) stay. Tests: `AeStartCard.test.tsx`, `AeStatusIcon.test.tsx`, `aeSlotLimit.test.tsx`, `aeHeldBubbles.test.tsx`.

`0790` (2026-12-18) the review findings on `0789`. `aeRestingIdsOf` and `fetchAeSlotRules` read the top-level `resting` that `GET /v1/ae/capacity` answers (it spreads each status group to the top level; there is no `by_status`), so the moon now shows; the test fixture is a real capacity answer. `aePressStart` counts only a 409 with `same: true` (the card was answered that way already) as done and returns the chat the server parked; any other refusal throws the server's words, and `AeStartCard` shows them, frees the buttons and asks for the facts again. The buttons are freed too when the facts come back new, so a card asked again under the same id can be pressed. Tests: `AeStartCard.test.tsx`, `aeSlotLimit.test.tsx`.

`0791` (2026-12-18) the start card from a chat (session limit step 7). `AeStartRequestCard` sits above the message box while the waiting list holds a `start` item for this chat (the oldest one): it fetches `GET /v1/ae/start-requests/{id}` and draws `AeStartCardView` with the new chat's title ("Start 'Fabric cost page' as the 5th?", `lib/aeStartRequest.ts`) and its own hint and park line, which `AeStartCardView` now takes as props; each press posts once to `POST /v1/ae/start-requests/{id}/press` and rereads the waiting list. `start` is a waiting kind (label START, wait word "start", never a question card); the dock leaves this chat's own start item to the card, and another chat's row offers Open chat. `aeOrdinal` is exported from `lib/aeStartCard.ts`. `AeStartCard` keeps a press busy through a refetch with the same facts (`lib/aeStartFactsKey.ts`), where it freed the buttons on every refetch. Tests: `AeStartRequestCard.test.tsx`, `aeStartRequest.test.ts`, `AeStartCard.test.tsx`.

`0792` (2026-12-18) `AeStartRequestCard` draws nothing, and runs no query hook, outside a query client (`useContext(QueryClientContext)`, as the Master chat settings group does). The chat page tests render `ChatPage` without a `QueryClientProvider`, and the card's waiting-list read threw there; the limit card beside it already runs no query until the chat store holds an open hold. Tests: `AeStartRequestCard.test.tsx`.

`0793` (2026-12-18) remembered-tool markers. When the server answers a permission request with a session-scoped `addRules` allow rule (the "Approve and don't ask again" button), `_main_permission_request` now also writes one empty marker file per granted tool, `<dir>/<claude_session_id>/<tool_name>`, through the new `ae_remembered_tools.py` (dir from `AE_REMEMBERED_TOOLS_DIR`, else `~/.local/state/ae-remembered-tools`; session dirs older than 7 days are pruned). Claude keeps that rule only in memory, and a PreToolUse guard hook that answers "ask" outranks it, so the card kept coming back; the guard hook reads the marker. Rules with a `ruleContent` are skipped. The hook's stdout and exit code never change when the write fails. Tests: `tests/harnesses/claude_native/test_ae_remembered_tools.py`, `test_claude_native_hook.py`.

`0794` (2026-12-18) the review findings on `0793`. OmniGent cold-resumes a chat with `claude --resume <same uuid>`, so a marker outlived Claude's in-memory allow rule for up to 7 days. The default hook now deletes `<dir>/<session_id>/` (`clear_remembered_tools`) on a SessionStart whose source is `startup` or `resume`, before anything is recorded; `compact` and `clear` leave markers alone. It checks the id, never follows a symlinked session folder, removes only regular files, and a failure goes to stderr without changing the hook's output or exit code. An `AE_REMEMBERED_TOOLS_DIR` or `XDG_STATE_HOME` that is not an absolute path is ignored. Tests: `test_ae_remembered_tools.py`, `test_claude_native_hook.py`.

`0795` (2026-12-17) the credential approval card. `lib/aeCredentialRequest.ts` reads `GET /v1/ae/sessions/{id}/credential-requests` (nothing when it answers `on: false`), keeps only the candidates the server named, and posts `approve` with `{credential_id}` or `decline`; no route takes a value and the card never calls `import`. `components/aeCredential/AeCredentialCard.tsx` draws service, account and action, the matched key with Approve once, a radio group when several keys fit (no preselection), and Approve off for a missing match or a key whose service is not set up. A second press before the answer sends nothing. `Transcript.tsx` mounts it beside the vault card (two lines). Tests: `AeCredentialCard.test.tsx`.

`0796` (2026-12-17) review fix of `0795`: the card's list is read again every 15 seconds while the server answers `on: true` and nothing is open (every 5 while a request is open or running), so a request filed after the chat opened, empty or with only ended requests, appears without a reload; with the feature off the chat is read once and never polled. A failed approve or decline shows the server's words for any 4xx and for the codes it sends before anything runs (`credentials_off`, `import_off`, in `aeCredentialRefusedBeforeRun`); any other 5xx keeps the conservative "not sure it ran". Tests: `AeCredentialCard.test.tsx`.

`0797` (2026-12-17) review fix of `0796`: a first read of the list that fails (no answer yet, so nothing is known about the feature) is tried again every 15 seconds while the page is visible, so a request appears once the server answers; an explicit `on: false` still stops reading. `admin_unknown`, the 503 the admin check answers when it cannot ask `/v1/me` before the request is read, joins the refusals shown in the server's words; any other 5xx stays "not sure it ran". Tests: `AeCredentialCard.test.tsx`.

`0798` (2026-12-18) stale approval-wait markers. A host restart kills a chat's Claude terminal and the parked permission hook inside it before the hook clears its marker (`<bridge root>/approval-waits/<digest>.<pid>.wait`). The marker survives the runner restart, `approval_wait_is_fresh` trusts any marker younger than 90 s without probing its pid, and the resume message sent 31 s after the fresh Claude launched was refused as undelivered with "Answer the pending Claude question or permission request before sending a message." There was no prompt to answer. New `clear_session_approval_wait_markers` in `bridge.py` removes every marker of one session; `_auto_create_claude_terminal` calls it with the session's bridge dir just before it launches the fresh Claude, the only branch that starts a new process (it always runs `prepare_bridge_dir` first and never adopts a live pane). The hook's periodic refresh now uses `os.utime` and stops on `FileNotFoundError`, so a removed marker is never re-created. Tests: `test_claude_native_pending_prompt.py`, `test_claude_native_bridge.py`.

`0799` (2026-12-18) the review findings on `0798`. The first cut stopped the hook's 60 s marker refresh once its marker was gone, but `approval_wait_is_fresh` also deletes the marker of a still-live hook (age past the 420 s TTL after a host suspend, or a pid the runner cannot see), so that stop made the loss permanent for the whole prompt. The refresh again re-creates a missing marker, as before `0798`; the launch-time clear is unchanged. New test in `test_app_sessions_native_terminals_autocreate.py` pins the call site: `_auto_create_claude_terminal` clears with the session id and the launch's own bridge dir before the terminal starts. Tests: `test_app_sessions_native_terminals_autocreate.py`, `test_claude_native_bridge.py`.

`0800` (2026-12-18) question cards that take several answers. A card filed with `multi_select` (stored by the server since the same PR) renders `AeMultiChoice.tsx` in place of its choice buttons or tiles: one tile per choice with a checkbox (`role="checkbox"`, `aria-checked`), the detail line and the Recommended badge as on a plain tile, a polite count line ("Tick any, then Send", "2 of 4 picked") and a filled "Send N" that hands `aeMultiAnswer` (the picks joined by ", " in the asker's order) to the card's own `send`, so the answer goes through the same queue, marker and double-tap guard as a one-click choice. A card with choice pictures, or fewer than two choices, keeps today's look. `AeWaitingInbox.tsx`: a multi card's row shows Answer (opens the card) instead of one-click choices. `aeWaitingCards.ts` gains `multi_select?: boolean`. Tests: `AeMultiChoice.test.tsx`, `AeQuestionCards.test.tsx`, `AeWaitingInbox.test.tsx`.

`0801` (2026-12-18) the review findings on `0800`. The server does not dedupe choice labels, and `AeMultiChoice.tsx` keyed its tiles by label, so two choices with the same label let React reuse the wrong tile and a tick could show on the other one. Tiles are keyed by their position in the asker's order, as the inbox row does. The server side of the same round refuses `multi_select` with `choice_pictures` (the card ticks plain tiles only). Tests: `AeMultiChoice.test.tsx`.

`0802` (2026-12-19) a Short's Studio edit page opens from the Admin Center. The host's link allowlist (`aeExternalUrls.ts`, `isAeYoutubeVideoUrl`) refused `studio.youtube.com`, so the Shorts review page's Short link (owner rule: every Short link opens `https://studio.youtube.com/video/<id>/edit`) always fell back to the watch page. Exactly `https://studio.youtube.com/video/<11 character id>/edit` is admitted: a query, a fragment, a trailing slash, another Studio path, userinfo, a port, http and ids of 10 or 12 characters are refused. Tests: `aeExternalUrls.test.ts`.

`0803` (2026-12-19) an extension frame may play a `blob:` video. The frame's CSP (`host.ts`, `buildExtensionDocument`) had `default-src 'none'` and no `media-src`, so the Shorts review's preview, assembled into a `blob:` URL from the base64 parts it reads through the bridge, was blocked. `media-src blob:` is added and nothing else in the policy changes. Tests: `host.test.ts`.

`0804` (2026-12-19) the credential card with no link (Stage 4d), a rewrite of the card `0795` to `0797` added. `lib/aeCredentialRequest.ts` reads the same `GET /v1/ae/sessions/{id}/credential-requests` with the same 5 and 15 second polls and the same first-read retry, now for `{on, requests: [{request_id, ref, title, reason, state, expires_at}]}`: `request_id` must be `req-` and 16 hex, `ref` 6 hex, and `state` one of waiting, running, done, failed, unknown, declined, expired or void, or the record is dropped; `on` false or a malformed body draws nothing. Any web address in the title or reason is replaced with "(address removed)" (`aeCredentialPlain`). The approve and decline calls, `aeCredentialRefusedBeforeRun` and the credential option types are removed. `components/aeCredential/AeCredentialCard.tsx` draws the vault card's frame with "Waiting for you on the broker" (or "Running on the broker"), a countdown from `expires_at`, the title, the Ref chip, "Filed by this chat", the reason under "From the agent, not checked", the fixed bookmark line and one Hide button that stores the request id in `localStorage` (`ae.credentialHidden`, newest 200) and calls nothing. An ended request is one row (`AeCredentialEndedRow`). `AeCredential.css` is rewritten for these parts in both themes, with 44 px Hide below 520 px of card width or on a phone. `Transcript.tsx` is unchanged. Tests: `AeCredentialCard.test.tsx` (no `<a>`, `href`, `http`, `azurewebsites` or button but Hide in any state).

`0805` (2026-12-19) the review findings on `0804`. The box route sends `expires_at` as epoch seconds and the card parsed only an ISO string, so no countdown was drawn; a finite number is now read as seconds (`expiresMs`) and an ISO string still parses. The address scrub ran on raw text: a zero-width or bidi character inside a host, an ideographic or fullwidth dot, `hxxp`, a bracketed IPv6 literal, a bare `host:port` or an `xn--` label got through, while `.sh`, `.me` or `.dev` endings wrecked file names. `aeCredentialText` now folds the text (NFKC, ideographic stops and defanged `[.]` and `[:]` restored, Cf characters removed, whitespace collapsed), then `aeCredentialPlain` matches those forms and decides a dotted word by port, path, or a letters-only last label not in a file-extension list; title and reason are cut to 120 and 500 characters with "…". `useNow` reads the clock as soon as the countdown starts. Tests: `AeCredentialCard.test.tsx`.

`0806` (2026-12-19) a handoff chat shows under the chat that opened it. The server writes `ae.opened_by` on a standalone chat opened from a listed chat (not from the master chat, and not with `separate`); the lead handoff copies the label unchanged to the new lead, nothing else on the server reads it, and `ae.orch` stays `1`. `lib/aeFamily.ts` adds `AE_OPENED_BY_KEY`, `aeOpenedBy` and `aeOpenerOf`; `aeFamilies` links a row with no starter or fork source to its opener only when the opener is listed, not archived, not the row itself and has the same owner when both are set, and `AeFamilyRole` gains `opened` and `viaOpener`. The tree view (`aeFamilyTree.ts`) places the chat under its opener and the dot hint reads "Opened by X". Fix round 1 replaced the cascade helper `aeCascadeMembers` with the two groupings of `0807`; read the next paragraph for what the code does now. Tests: `aeFamily.test.ts`, `aeFamilyTree.test.ts`.
`0807` (2026-12-19) keep opener links out of every family action. `0806` put the opener link in `aeFamilies`, the one grouping that both draws the sidebar and decides what an action touches, so archiving, pinning and the helper count of a handoff chat's own helpers went wrong. `aeFamilies(rows, orphans, openers)` now takes `openers` (default false): the plain grouping (starter and fork source only, exactly as before `0806`) still decides every action (`aeFamilyOf`, `aeFamilyArchiveTargets`, the archive shortcut in `AeFamilyArchive.tsx`, the stand-in archive, `aePinFamily`, the Pinned section and its drag writes, the closed group and the hover card's Family members, open count and spend). The display grouping (`openers` true, held in `AeFamilyContext.display`) adds the opener link and is read only by the Family tree, the family dots, the dot hint and the filter. A link is kept only when the opener is listed, not archived, not the row itself, has the same owner when both are set, and the whole chain stays within eight hops; a longer chain or a loop draws its row at the top level, and no row id is drawn twice. The tree keeps one closed group per display family, built from its members' archived helpers, and `AeTreeLead.own` counts only the opener's own sessions for the hover card. The Pinned section does not nest by opener: a pinned handoff chat is its own row and keeps only its own pinned helpers. The hover line reads "Opened by X" for a row drawn under its opener. Archiving a handoff chat takes its own helpers; archiving its opener never touches it. A forged `ae.opened_by` label changes only where a row is drawn. Tests: `aeFamily.test.ts`, `aeFamilyTree.test.ts`, `AeFamilyArchive.targets.test.ts`, `aePinFamily.test.ts`, `Sidebar.aeFamilies.test.tsx`, `Sidebar.aePinnedFamilies.test.tsx`, `AeSessionHoverStatus.test.tsx`.
`0808` (2026-12-19) the archive shortcut in `AeFamilyArchive.tsx` goes back to the pre-`0806` rule: with no Family tree drawn, or a row that is not a tree lead, the row archives alone. The one exception is a handoff chat drawn nested under its opener (the display grouping marks it `opened`) that leads helpers of its own in the plain grouping; it reads the family so its helpers close with it, as at the top level. The result never depends on an `ae.opened_by` value except through where the row is drawn. Not done: the hover card's Family count for such a nested chat still leaves out its archived helpers (the display tree has no lead entry for it). Tests: `Sidebar.aeFamilies.test.tsx`.

`0809` (2026-12-20) the hover card's Family count for a nested handoff chat includes its archived helpers, closing the gap `0808` records as not done. `aeFamilyTree` takes the plain grouping (`plain`, passed by `Sidebar.tsx`) and returns `tree.nested`: for each plain family whose lead is listed but has no entry in `tree.leads`, the same `own` count and open count a top-level lead gets (listed helpers plus archived children not listed). `FamilyBlockBody` falls back to it when `tree.leads` has no entry; `tree.leads` itself is unchanged, so no row, slot, pin, archive or closed-group code sees a new entry. The result never depends on an `ae.opened_by` value except through where the row is drawn. Tests: `aeFamilyTree.test.ts`, `AeSessionHoverStatus.test.tsx`.

`0810` (2026-12-20) review fixes on `0809`. `tree.nested` counted every member of the plain grouping, which includes pinned rows that `ordered` leaves out and member objects the signature in `aeFamilyView.ts` keeps stale (it ignores status). The loop in `aeFamilyTree.ts` now walks `ordered` once, groups its rows by the plain family root, and counts those rows plus the root's archived children that are not listed, as a top-level lead's `own` is counted. `treeSignature` adds each `nested` entry (id, count, open), so `useAeStableTree` no longer keeps an old tree when only a nested count changes. `aeFamilyView.ts` is unchanged. Tests: `aeFamilyTree.test.ts`.

`0811` (2026-12-21) the composer's grey prompt suggestion survives a server restart and is kept seven days, not six hours. The latest guess per session was held only in process memory in `ae_session_suggestion.py`, so every deploy wiped it and a chat opened the next morning showed none. When `OMNIGENT_ADMIN_CREDENTIALS_PATH` anchors the data directory, each held entry is also written as one small file, `ae-session-suggestions/<session id>.json`, with a wall-clock `stored_at` (a monotonic stamp means nothing after a restart). The files load lazily, once per process, under the existing lock; a corrupt, mismatched, malformed, expired or stray temp file is deleted, and a disk error never fails the route or the stream replay (the store carries on in memory and logs one warning per kind). Unset, the store stays memory-only, so tests and laptop runs write nothing. `forget`, a `running` edge, expiry and cap eviction remove the file. Accepted gaps, not built for: more than one server replica sharing the directory; a guess posted while the server is down; and a turn that starts and ends while the server is down, since its `running` edge never reaches `forget` and the earlier turn's guess can replay until the next turn.

`0812` (2026-12-21) review fixes on `0811`. `forget` now removes the session's file even when memory holds no entry, since a failed write, delete or directory listing can leave memory and disk disagreeing and a skipped file would replay after the next restart. The load no longer deletes a file it could not open or read (an `OSError` skips it for this process with one warning); only content that was read and is invalid or expired is deleted. The load reads regular files only (`os.lstat` and `stat.S_ISREG`), so a named pipe cannot block it while it holds the lock, and a symlink is neither followed nor deleted. A future `stored_at` clamped to now is written back so its age counts from this load. Not changed: an invalid `<id>.json` placed in `ae-session-suggestions/` by something else is still deleted, because the directory belongs to this module.

`0813` (2026-12-21) a choice pop-up takes the owner's own words. New `web/src/lib/aeTypedAnswer.ts` holds the rule: the field name `typed_answer` (the same name `ae_omni_policies/mcp.py` declares in `ask_user`), the 2,000 character cut, the two kinds (`answer` when the tool declared the optional typed field beside its one choice, `decline` otherwise), the chat message after a decline and the answered line. New `AeTypedAnswerRow.tsx` is the reply box. `aeChoiceField` in `lib/aeChoiceButtons.ts` accepts a choice with the typed field beside it (then the choice need not be required) and reports the kind as `typed`; `AeChoiceButtons.tsx` draws the row under the tiles and shares the tiles' send-once guard; `ApprovalCard.tsx` sends `accept` with only the typed field, or calls `aeTypedDecline` (decline first, then `enqueueFor` in the same chat; a refused decline puts the words back through `aeComposerInsert`). The decline box is offered only when the card has no `onSubmit`, no requester and no side-chat scope. The message after a decline names the server from `mcp:<server>` and never the pop-up's text. Tests: `aeTypedAnswer.test.ts`, `aeChoiceButtons.test.ts`, `AeChoiceButtons.test.tsx`, `ApprovalCard.test.tsx`.

`0814` (2026-12-21) review fixes on `0813`, from three reviewers. A helper's pop-up drawn in its lead's action dock (`AeDockChildPrompt.tsx` passes no requester) offered the decline box, and the words would have been queued for the lead: `useAeTypedOwnChat` now reads the store block and offers the box only when its `targetSessionId` is unset or the chat in view, and `aeTypedDecline` checks again. `chatStore.submitApproval` returns `true` once the server took the verdict and `false` when it refused it (or no chat is open); `aeTypedDecline` queues the words only on `true`, for the chat the pop-up was in, so a refusal after a chat switch sends nothing. `aeTypedFor` keeps the sent words per pop-up id (fifty at most) and hands them back as `draft`, so a refused answer or decline shows its words in the reply box again; the message box is no longer used for that. `aeTypedLine` drops the server name. `aeChoiceField` keeps the form when the choice is required beside the typed field. `aeTypedAnswered` takes the detected mode, so a required enum that is itself named `typed_answer` folds to its tile's label. Not changed: the `answer`-enum choice card of the in-process harnesses is a permission prompt whose decline cancels the turn, so it gets no reply box. Tests: `aeTypedAnswer.test.ts`, `aeChoiceButtons.test.ts`, `AeChoiceButtons.test.tsx`, `ApprovalCard.test.tsx`, `chatStore.test.ts`.

`0815` (2026-12-21) the master chat's own question card takes the owner's own words. `aeAskCardOf` in `lib/aeMasterCard.ts` returns `typed`: true when the schema's properties are exactly `choice` and the typed field, the typed field passes `aeIsTypedProp` with no listed values and no default, and nothing is required; false for the choice alone. Any other extra property makes it return null, so the plain pop-up draws the form. `AeAskCard` in `AeQuestionCard.tsx` takes the typed sender and draws `AeTypedAnswerRow` under its tiles, sharing the tiles' send-once flag; `aeAskAnsweredLine` uses `aeTypedAnswered` for the answered line. The one upstream file is `ApprovalCard.tsx`: two lines pick the mode for the ask card and one passes the sender. The other half is out of tree: `ask_card.build(typed=True)` and the answer rules in `mcp.py`. Tests: `aeAskCard.test.ts`, `AeAskCard.test.tsx`, `ApprovalCard.test.tsx`.

`0816` (2026-12-21) review fixes on `0815`, from three reviewers. `askTakesWords` in `lib/aeMasterCard.ts` accepts the typed field only when its keys are exactly `type`, `title` and `maxLength` and its cap equals `AE_TYPED_MAX`, the constant the reply box cuts at; it used to pass a field with a shorter cap, a `oneOf` or a pattern, whose rules the box does not hold words to. `aeAskAnsweredLine` reads "Closed elsewhere" for an accepted answer with both a pick and typed words, which `mcp.py` refuses, and names the recommended choice when the answer was its bare label, which `mcp.py` accepts. Tests: `aeAskCard.test.ts`. Drops with `0815`.

`0817` (2026-12-21) Apply all for preset suggestions, and the server's stale flag on each row. New `web/src/lib/aePresetApplyAll.ts` holds the logic: the latest review (the open own suggestion with the newest `created_at`), the ids Apply all counts (open, not stale, from that review), the read of the `POST /v1/ae/preset-suggestions/apply-all` answer and the summary line (applied counts by preset, skipped count, or the failure). `useAePresetReview.ts` gains `applyAll(reviewId)` and the `stale` and `stale_message` fields; `aeSettingHints.ts` adds `insights.apply_all`. `AePresetInsightsBlock.tsx` draws "Apply all N" before Run now when two or more suggestions count, a `role="status"` summary row under the review row, an amber skip line on each skipped row, and a stale row's `stale_message` in red; the next action on the card clears the summary and skip lines. The server side (per-field apply and undo, the stale flag, the new route) is in `ae_omni_policies/preset_suggestions.py` and `router.py`. Tests: `aePresetApplyAll.test.ts`, `AePresetInsightsBlock.test.tsx`, `AeRolesSettingsSection.test.tsx`.

`0818` (2026-12-21) review fixes on `0817`, from three reviewers. `aeApplyAllTarget` takes every listed suggestion and names the latest review from the newest one of any kind or status, so once that review's suggestions are applied or dismissed an older review's open ones no longer bring Apply all back (it targets nothing). `AePresetInsightsBlock.tsx` clears a row's earlier Apply failure when Apply all applies it, and the "N suggestions waiting" count now counts what can still be applied (open or undone, not stale). Tests: `aePresetApplyAll.test.ts`, `AePresetInsightsBlock.test.tsx`.

`0819` (2026-12-21) a nested handoff chat's open helpers fold behind a "+N" chip in the Family tree. New `web/src/lib/aeFamilyNested.ts` holds the rules (which helpers fold, what the folded ones still say, the `nested:<id>` key in the family fold store, whose presence means shown), `aeFamilySidebarFolds.ts` the hook that opens the fold of the chat on screen for the visit (its own file, since the import cycle rule refuses it beside the rules), and `web/src/shell/AeNestedFoldChip.tsx` the chip. `aeFamilyTree.ts` leaves the folded rows out and puts the folds in the tree and its signature; `AeFamilyTree.tsx` draws the chip in the fold slot and adds the hidden helpers' waits to the row's marker; `Sidebar.tsx` calls the hook and shifts a running row's spinner by `AE_ROW_AWAITING_COUNTED_SHIFT` (`aeLeadRowSlots.ts`) when the marker carries a count. The chip has no `aria-expanded`: inside a row it would keep the hover controls showing. Tests: `aeFamilyNested.test.ts`, `aeFamilyTree.test.ts`, `Sidebar.aeFamilies.test.tsx`.

`0820` (2026-12-21) the open questions of the handoff chats a chat opened show in that chat's dock, in a grey "Handed off" band answered in place, with a grey "N handed off" pill on the strip. New `web/src/lib/aeFamilyHandedOff.ts` picks the chats (`ae.opened_by`, open, same owner, no starter or fork source) and their items (question cards and pop-ups); `AeHandedOffBand.tsx` draws one `QuestionCard` per question with its own drafts and card hold, `AeHandedOffPill.tsx` the pill. `aeFamilyWaiting.ts` splits its read into `useAeRelatedIds`, used by both lists. `AeActionDock.tsx`, `AeProgressSheet.tsx` and `AeProgressTrack.tsx` take the band and the count, `AeQuestionCards.tsx` a `neutral` look (`AE_NEUTRAL_CARD` in `aeButtonLook.ts`). The questions stay out of "on you" and the finish line; the master chat has no band. No server change. Tests: `aeFamilyHandedOff.test.tsx`, `AeHandedOffBand.test.tsx`, `AeProgressTrack.test.tsx`, `AeActionDock.test.tsx`.

`0821` (2026-12-21) review fixes on `0819` and `0820`, from two reviewers. `aeFamilyNested.ts` folds nothing for a closed handoff chat, whose helpers would vanish with it into the closed group. `aeFamilyWaiting.ts` lets a list's row replace the never refreshed single read of the same chat, so an archived or another owner's chat leaves the band. `aeHandedOffQueued` (`aeFamilyHandedOff.ts`) limits the opener's answered line and its Undo to answers to the band's cards. `AeActionDock.tsx` closes the tray behind the band's last card only when it was answered in the band (`onAnswered` on `AeHandedOffBand` and `QuestionCard`). A `neutral` card's asked status and "More from the chat" block are grey. Tests: `aeFamilyNested.test.ts`, `aeFamilyHandedOff.test.tsx`, `AeHandedOffBand.test.tsx`, `AeActionDock.test.tsx`, `Sidebar.aeFamilies.test.tsx`, `Sidebar.aePinnedFamilies.test.tsx`.

`0822` (2026-12-21) moves the "+N" chip of `0819` before the title and closes the tray behind a look card. On hover the row's title shortens for Pin, Archive and the menu, so a chip after it slid about 60 px left and Pin landed where it had been. `AeNestedFamilyFold` (`AeFamilyTree.tsx`) now draws the chip between the role letter and the title, and `AeFamilyFold` draws only a lead's chevron. The 16px the chip kept for the count left of the speech bubble is now `AE_ROW_AWAITING_COUNTED_RESERVE` (`aeLeadRowSlots.ts`) on the title's line, so it adds to every reserve, at rest and on hover. `AeLookApprove.tsx` calls `onAnswered` after a stored Approve or merge yes, so the tray closes when that was the band's last card. Tests: `Sidebar.aeFamilies.test.tsx`, `AeActionDock.test.tsx`.

`0823` (2026-12-21) History for preset suggestions and the end of Undo. New `web/src/lib/aePresetHistory.ts` decides what folds away (the user's own suggestions that are dismissed, or applied with Undo over: `can_undo` false or `undo_until` passed), groups them by preset with the newest change first, and words the "Undo until" line. New `AePresetHistory.tsx` is the History section at the bottom of Preset insights: a closed disclosure ("History N earlier changes") with one list per preset, each line the day, the server's `history_text` and an Applied or Dismissed tag, no buttons. `AePresetInsightsBlock.tsx` leaves history out of the main list, shows "Undo until" on applied rows and renders the section; `useAePresetReview.ts` gains `undo_until`, `done_at` and `history_text`. Tests: `aePresetHistory.test.ts`, `AePresetInsightsBlock.test.tsx`.

`0824` (2026-12-21) review fixes on `0823`, from two reviewers. `aeIsPresetHistory` follows the server's `can_undo` only (the browser clock no longer folds a row), and `aeNextUndoEnd` gives the card the time to read the list again when the nearest `undo_until` passes. A row that is mid-action or showing an error stays in the main list, so a late Undo's `undo_expired` message is seen rather than the row folding away. History groups by `preset_id` (two presets may share a title; a renamed one keeps one group), titled by its newest suggestion; `useAePresetReview.ts` gains `preset_id`. Tests: `aePresetHistory.test.ts`, `AePresetInsightsBlock.test.tsx`.

`0825` (2026-12-21) keeps a look card's press and its refusal in words on screen. The press lived in `AeLookApprove.tsx`, which the dock mounts again on every list refresh, so a late answer had no card to land on. `aeProgressLookPress.ts` keeps one press per card in the query cache (`["ae-look-press", cardId]`): the press on its way, the last refusal with the heads it speaks about, a stored yes and an approved head. A second press while one is out does nothing, one without an answer for 60 s ends with a sentence (a yes keeps Take it back, since it may be stored), and an answer with no card mounted shows as a toast. `aeLookBlocked` (`aeLookApprove.ts`) says why a draft, closed or merged pull request takes no yes, from the `["ae-pr", repo, number]` read the pull request cards share; a refused yes reads it afresh. An Approve the server calls `settled` drops the card from the list. A gate read with `look_approved` for the shown head reads "Approved". `ConfirmMerge` (`AePrCards.tsx`) takes an optional `onRefused`, which the dock and `AeLookOwnMerge.tsx` pass so `aeProgressMergeRefusal.ts` can say the reason in a toast when the fresh card closes the confirm. Tests: `AeLookApprove.test.tsx`, `AeActionDock.test.tsx`, `aeProgressMergeRefusal.test.ts`.

`0826` (2026-12-21) holds what the review of `0825` found. `aeProgressLookPress.ts` scopes every stored outcome to `owner/repo#number@head` (`aeLookScope`); `useAeLookPress` deletes the outcomes of another scope when the card moves on, keeps the press in flight, and carries a moved head's refusal to the head it names. `aeRunLookPress` runs what a success does on the page (`onTaken`) only after the answer won against the 60 s limit and the scope still matches. A refusal stores its cause (a draft, not open, a lost answer), and `aeLookRefusalOver` plus `aeDropLookRefusal` delete it after a newer read says the cause ended; a lost Take it back waits for a gate read past the gate's 30 s cache. `AeLookApprove.tsx` reads `["ae-pr", repo, number]` through `useQueries` with an empty list while it offers no yes, because even a disabled observer made the dock stop polling, and it follows the 2 s pace after Update branch. `ConfirmMerge` passes `onRefused` every refusal and whether it is still mounted. `AE_PR_POLL_MS` moved to `lib/aePrs.ts`. Tests: `AeLookApprove.test.tsx`, `AeActionDock.test.tsx`, `AePrCards.test.tsx`, `aeProgressMergeRefusal.test.ts`.

`0827` (2026-12-21) closes three gaps found while checking `0826`. The `fetchQuery` after a refused yes in `AeLookApprove.tsx` sets `staleTime: 0`: the app's client keeps a read for 30 s, so the card got its old read back and left the yes on. `aeRunLookPress` shows `AE_LOOK_OVERTAKEN` for a yes that succeeds after the card moved to another head, as it did for a refusal. `useAeLookInView` (new `aeProgressLookInView.ts`) centres the pending line when a press made in the mounted card starts, and the refusal or the "yes is in" box when it ends; centred because "nearest" counts a line behind the pinned reply row as in view. A first draw, a poll or a redraw moves nothing. Tests: `AeLookApprove.test.tsx`, one of them on a client with the app's `staleTime`.

`0828` (2026-12-22) a model Update and its Undo save at once on the Roles page (vote roles-update-save-r1). `useAeModelUpdates.ts` takes an `onSave` (`AeSaveRows`) instead of `onRoles`: Update, Update all, Undo and Undo all hand it a change to a role table and a toast line, and keep their Undo records only once it resolves true. The records are kept per preset id, so switching presets and back keeps the "Was ... Undo" chips, and Undo leaves a row that is no longer on the model Update moved it to. `AeRolesSettingsSection.tsx` adds `saveRows`: it applies the change to the saved preset, saves it through the page's own commit, then applies it to any unsaved draft and drops a draft that now matches. `AeRolesEditor.tsx` passes it through; the chips were already off while a save runs, so a quick second click cannot land on the new Undo. `aeSettingHints.ts` rewords `nudge.update` and `nudge.update_all`. Tests: `AeModelUpdates.test.tsx`, `AeRolesSettingsSection.test.tsx`.

`0829` (2026-12-22) review fixes for `0828`. `AeSaveRows` now takes `AeRowChange[]` (each row's key, the row as the screen showed it, and the new row) and answers `"saved"`, `"draft"` or false. `saveRows` in `AeRolesSettingsSection.tsx` saves only when every changed row is also what is saved and the reviewer list has the same length; otherwise the change goes into the draft only, with a toast saying to press Save. This keeps an Update from saving an unsaved effort, saving another reviewer slot or claiming a save that did not happen, and makes an Undo of a row edited since its Update change the draft only. `useAeModelUpdates.ts` moves Undo records with their reviewer on any change in the list's length (by object, then by content), drops the records of a preset no longer in `presetIds`, and skips a row Undo would not change. `AeModelUpdates.tsx` ignores an Undo or Undo all click that is part of a multi-click. Tests: `useAeModelUpdates.test.ts` (new), `AeModelUpdates.test.tsx`, `AeRolesSettingsSection.test.tsx`.

`0830` (2026-12-22) fix-check fixes for `0829`. `saveRows` treats an Update whose new rows are already what is saved (a draft row picked back to an older model) as a return to the saved preset: the draft is dropped when it now matches, the toast says it is what is saved, and it answers false, so no Undo is recorded. `useAeModelUpdates.ts` moves reviewer Undo records whenever the reviewer list changes, trying the same object, then the same content in place, then the same content elsewhere, then the same place when the length is unchanged. `AeModelUpdates.tsx` also ignores a multi-click on Update and Update all. Tests in `AeRolesSettingsSection.test.tsx` (already saved, a mixed Update all, a reviewer list with unsaved changes) and `AeModelUpdates.test.tsx` (Discard after a removal and an addition).

`0831` (2026-12-22) follow-up to `0828` to `0830`, from the second fix check of PR 1024. In `useAeModelUpdates.ts` a reviewer row that is the same object as before is untouched and matched to its own slot by identity only; the content and same-place tries consider only new rows. An edit to an updated reviewer, its Undo or its removal therefore no longer moves the Undo record to an identical neighbour. `AeSaveRows` now answers `AeSaveResult` (`how`: saved or draft, and `already`: the rows whose new value is what is saved), and the hook records no Undo for `already` rows, so a mixed Update all that returns a draft row to the saved model cannot later save the older model through Undo. Tests in `AeModelUpdates.test.tsx` and `AeRolesSettingsSection.test.tsx`.

`0832` (2026-12-22) review fixes for `0831`. `saveRows` lists a row in `already` by comparing it with the saved row directly, without the reviewer-list length gate, since a false match only drops an Undo. The hook also removes any older Undo record for an `already` row, which would otherwise show again, and after Update all focuses the first row that shows an Undo, or nothing. Tests in `AeRolesSettingsSection.test.tsx`.

`0833` (2026-12-22) fix-check fix for `0832`. When every changed row is already what is saved, `saveRows` now answers `{ how: "saved", already: <every key> }` instead of false, so the hook drops any older Undo for those rows after a single Update too, not only after Update all. Test in `AeRolesSettingsSection.test.tsx`.

`0834` (2026-12-22) the lead notice names a fixed row by its tier alias when the row is on the tier's newest served model. `_current_ids` in `omnigent/inner/ae_roles.py` now prefers `role_prefs.current_ids()` (each tier's newest id that the model watch has seen answer, or the known list holds) over the package's constants (`OPUS` and the rest), and keeps the constants as the fallback. Before, a row that Update moved to Opus 5.6, or a built-in persona that now follows its family, read as `claude-opus-5-6` although a native subagent takes `opus`. Tests in `tests/inner/test_ae_roles.py`.

`0835` (2026-12-22) web links in waiting cards. New `lib/aeLinkLabel.ts` cuts a card's plain words into text and http(s) links (`aeLinkParts`: bare addresses without the sentence's punctuation, and `[words](url)`) and names each one (`aeLinkLabel`: "repo - page" on github.com, "site - page" elsewhere). New `aeProgress/AeLinkedText.tsx` draws them with `SessionAwareAnchor`, so a link opens in a new tab (the default browser from the desktop app) and a chat's address switches to the chat. Used for the question, detail and extra words of `AeQuestionCards.tsx`, its Also waiting rows, and both card shapes of `AeWaitingInbox.tsx`. The words sent back with an answer and the aria labels keep the full address. Tests in `AeLinkedText.test.tsx` and `AeQuestionCards.test.tsx`.

`0836` (2026-12-22) review fixes for `0835`. In `aeLinkLabel.ts` a `[words](url)` link reads "words (site)", because words alone could name a site the link does not open; a long page is cut from its end and a long site from its start, so the real domain always shows; the hover (`aeLinkTitle`) drops a user name. Smart quotes and an ellipsis end an address, `]` is kept when it opened in the address (`http://[::1]`), a markdown address may hold one level of brackets, and a chat's own `/c/<id>` path is linked. A github.com label leaves the owner out on purpose ("repo - page"); the hover has it. `aeQuestionParts` in `aeWaitingCards.ts` skips a "? " inside link words. Tests in `AeLinkedText.test.tsx`, `AeQuestionCards.test.tsx` and `AeWaitingInbox.test.tsx`.

`0837` (2026-12-22) removes the credential request card that `0795`, `0796`, `0797`, `0804` and `0805` added: `components/aeCredential/`, `lib/aeCredentialRequest.ts` and its two lines in `Transcript.tsx`. The off-box broker it reported on was shut down, and its box route goes in the same release. A window opened before the release reads that route when it opens a chat, gets a 404, does not poll it, and draws nothing. The secret card (`aeSecret`) is separate and stays.

`0838` (2026-12-22) a merge that is not ready is a quiet line, and a press held through GitHub's hourly limit shows. New `aeProgress/AeGettingReadyRow.tsx` draws a waiting item marked `getting_ready` as one line with Merge when green (or "still a draft"), and new `aeProgress/AeKeptPresses.tsx` draws a held press (`pr.kept`) as a box with the reset time and Take it back; `AeProgressSheet.tsx` lists both. New `lib/aeWaitsOnOwner.ts` is the one rule for items that are listed and on no one (`merging`, `getting_ready`, `fixing`), used by every count. `lib/aeMergeForMe.ts` reads `kept` and `kept_ended`, says that a 502 `github_unavailable` saved nothing, and never shows a held press as a yes; `AeMergeForMe.tsx` shares its press as `useAeMergePress`. `AeLookApprove.tsx` says why a held press came back. An older server sends none of the new fields, and the page then draws as before.

`0839` (2026-12-22) review fixes for `0838`. A held press now shows in its chat, its lead and the master chat (`aeKeptRows` in `lib/aeWaitingInbox.ts`), under folded questions too, and with no timeline: `AeActionDock.tsx` opens for it and `AeProgressTrack.tsx` names it ("1 merge press kept"). `lib/aeMergeForMe.ts` reads the answer to a press inside the 20 s limit, takes an answer it cannot read as unknown instead of a yes, and sends `X-AE-Keep-Press: 1`, without which the server holds nothing.

`0840` (2026-12-22) review round 2 on `0838`. In the master chat a press held in another chat had no way in when it was the only row: `AeActionDock.tsx` now opens for it, and the Your move pill still opens the list while other rows wait.

`0841` (2026-12-22) GitHub's hourly limit in the session header. New `lib/aeGithubLimit.ts` reads `GET /v1/ae/github-limit` once a minute and holds a state only while the server says `warn`; new `components/AeGithubLimitChip.tsx` draws it as an amber chip before `AeSessionChip` (red when the limit is empty), with the numbers in a popover, because a tooltip never shows on a phone. In `ChatHeader.tsx` the three Share buttons (live, disabled with a reason, pending) lose the word and keep `aria-label="Share session"`; the live one gains `title="Share"`. Tests in `AeGithubLimitChip.test.tsx` and `ChatHeader.test.tsx`.

`0842` (2026-12-22) review fixes for `0841`. `aeGithubLimit.ts` reads again one second after the refill instead of up to a minute later, so a red badge does not outlive the empty limit; the popover keeps 8 px from the screen edge on a phone.

`0843` (2026-12-22) an old merged card leaves out the checks line. The server reads neither checks nor reviews for a pull request merged over an hour ago, so `ReviewDetails` in `AePrCards.tsx` skips the "Checks unknown · Reviews unknown" line when a merged card has `ci.state` `unknown`; one merged just now keeps its counts. Test in `AePrCards.test.tsx`.

`0844` (2026-12-22) review fix for `0843`: the line is left out only when both the checks and the review are unknown, so a review that was read still shows when the checks were not.

`0845` (2026-12-23) a policy check waits out a server restart. In `native_policy_hook.py` the retry budget goes from 30 to 120 s and a torn connection is retried; the relay in `claude_native/bridge.py` treats 502, 503, 504 and a torn connection as it does a refused one, instead of asking after three tries. A Claude prompt keeps 30 s. The policy hook in Claude's settings gets `timeout: 86400`, as the permission hook has. Without a verdict the call still asks. Tests in `test_native_policy_hook.py` and `test_claude_native_bridge.py`.

`0846` (2026-12-23) Next and Prev in a pop-up keep the question on screen. New `hooks/useAeStepIntoView.ts`, one line in `AskUserQuestionForm.tsx`; `lib/aeJumpToCard.ts` takes a `pin` and waits for a card that is hidden while its text loads. Tests in `useAeStepIntoView.test.tsx` and `aeJumpToCard.test.ts`.

`0847` (2026-12-23) a live row beats an older list read. New `lib/aeRowsSeen.ts` keeps what the live stream said about each chat for two minutes and applies it again to a chat, project or pinned list whose read began earlier; `SessionUpdatesProvider.tsx` feeds it. It never asks for a read. Test in `aeRowsSeen.test.ts`.

`0848` (2026-12-23) an answered question leaves at once. `aeHoldActs` in `lib/aeServerQueue.ts` applies posted answers again to a waiting list read from before them; new `lib/aeReadingAnswer.ts` and `components/aeProgress/AeReadingAnswer.tsx` draw an answered card as one line; `aeComposerAnswer` takes a pasted line that carries one open card's marker; `aeWaitsOnOwner.ts` leaves out answered items and a conflict marked `with_chat`. Tests in `aeWaitingHold.test.ts`, `aeWaitingRound3.test.ts` and `AeQuestionCards.test.tsx`.

`0849` (2026-12-23) review fixes for `0845`, `0847` and `0848`. The waits inside Claude's policy hook are ordered (server 24 h, relay, curl, Python fallback, hook 25 h; constants in `native_policy_hook.py`), a prompt's budget is 20 s and a cut approval restarts it, and a response with no verdict fails closed in `hook.py` as in the relay. `aeRowsSeen.ts` remembers deleted chats; `aeServerQueue.ts` changes a count only for an item that was in it; `aeFamilyHandedOff.ts` leaves answered cards out of its count; `aeComposerAnswer.ts` puts refused words back only in their own chat's box.

`0850` (2026-12-23) fix check on `0849`: a restarted budget could outlast Claude's 30 s prompt limit in a chat started before `0845`. The hook command now sends `X-Omnigent-Long-Hook`; without it the relay keeps a prompt to 20 s with no restart, and with it a prompt gets the same 120 s as a tool call. `hook.py` reads the same from `OMNIGENT_HOOK_STARTED`.

`0851` (2026-12-23) a look card with nothing to press yet is a quiet line. `aeChatQuestions` leaves out a card marked `getting_ready` unless a reply is being typed for it; `AeGettingReadyRow` draws it with See the pictures, which opens `QuestionCard` in grey, and a small store carries a begun reply to the full card; `aeGettingReadyText` gives GitHub's reason once every check passed; the track names it in a chat with no plan. `AeLookOwnMerge` reads the pull request again as it comes up, so Merge is not off from an older read. `aeDockDrafts` leaves a draft out while its chat works. The server half is `look_merge.look_waits` in `ae_omni_policies`. Tests in `aeWaitingCards.test.ts`, `aeActionDock.test.ts`, `AeActionDock.test.tsx`, `AeLookApprove.test.tsx` and `AeProgressTrack.test.tsx`.

`0852` (2026-12-23) review fixes for `0851`. A look card's typed reply and files live in one store, `aeLookReplies`, that its full card and its quiet line both use; the handed-off band keeps a card a push made unready answerable while its reply is typed; every quiet look card has its own line; `useIdleNotifications` notifies when a card that could not be pressed turns ready, since its chat has no turn then; a draft with conflicts shows no Mark ready while its chat works.

`0853` (2026-12-23) fix check on `0852`. While a look card is getting ready, `useIdleNotifications` reads the waiting list once a minute on a hidden page, where the sidebar's poll stops, so the ready notification arrives there; it comes once per card, and not while the chat is at work. The handed-off band keeps an unready card whose reply was emptied to be rewritten.

`0854` (2026-12-23) follow-up to `0853`. A look card that turns ready while its chat runs a later turn notifies at once, since the end of that turn leaves out cards filed before it; only a card filed in the running turn waits for the turn's own notification. The handed-off band no longer holds an unready card whose reply was emptied, sent or dismissed while the card was ready.

`0855` (2026-12-23) Fix conflicts presses go as one message. `lib/aeFixJoin.ts` puts a fix line in the chat's queue with a 5 second hold (`aeHoldUntil` on `QueuedMessage`), where later ones for the same chat join it; both queue flushes pass over a held line. The button names no chat in the chat it wrote to. Two sends that commit in the other order were drawn with one message's words twice: a receipt now takes the bubble whose stable id it names, and a user bubble's markdown is keyed by its text, because Streamdown keeps a paragraph whose new words sit at the same positions.

`0856` (2026-12-23) review fixes for `0855`. A fix line that was tried before, or came back with a reload, is never joined, since the server may hold it under its own id; the wait lasts while the server still looks up another press for that chat; a line that waits for Retry reads "Not sent", and the Timeline's line says when a fix still waits.

`0857` (2026-12-23) keeps a fix button at "Sending" while its line waits for a busy chat, however long; after 30 minutes it offered Ask again.

`0858` (2026-12-23) keeps the Sent note of a Fix inside its row. `AeFixConflicts` cuts the chat's name instead of letting it run over its neighbours; in the dock's one-line row a phone leaves the name out, and a time without room wraps to a hidden second line. In `AeActionDock` the pull request's title gives way before the button does.

`0859` (2026-12-23) review fixes for `0858`. In a very narrow pane the note's time is cut too, instead of running out of the button; the dock's note is never narrower than "Sent" and can shrink on a desktop with side panels open; on a phone the chat's name stays for screen readers, with its link.

`0860` (2026-12-23) shows keyboard focus on the Sent note itself, since the link inside it is cut, or on a phone not drawn.

`0861` (2026-12-23) a chat's tracked pull requests without calling GitHub. `GET /v1/sessions/{id}/resources/github` takes `tracked_only` and hands it to the runner and the host; new `runner/ae_tracked_prs.py` then answers with the registry's list alone, marked `tracked_only: true`: no `gh`, no `git`, no discovery, no title lookup. An unreadable registry and a missing workspace fail as in the full read. An older runner or host ignores the flag. `openapi.json` is regenerated. Tests in `tests/runner/test_ae_tracked_prs.py` and `test_session_resources.py`.

`0862` (2026-12-23) fewer repeated questions to GitHub. New `runner/_ae_pr_cache.py` shares pull request titles per login and host in one `0600` file, and stops every panel lookup after a rate limit refusal until one test gets an answer. A lookup that could not ask, or a workspace with no remote, says so in the payload. `OMNIGENT_GH_PR_CACHE=0` turns titles and stop off. Tests in `tests/runner/test_ae_pr_cache.py`.

`0863` (2026-12-23) the GitHub limit badge for both of GitHub's counters. `parseAeGithubLimit` reads the new `graphql` and `callers` fields of `GET /v1/ae/github-limit`, shows the counter that runs out first (an empty one before all) and says which it is and who used it most. With only a refusal and no numbers it reads as used up. The badge has no new element and no new colour. An older server sends neither field and the badge warns for REST alone, as before. Tests in `AeGithubLimitChip.test.tsx`.

`0864` (2026-12-23) keeps a queued message until the server has it. `lib/aeQueueSending.ts` lists the lines taken off the queue whose send has no answer, and `aeQueuePersist` stores them with `sending`; a reload brings such a line back as a Retry, never sent by itself, since a native chat forgets a message's stable id once the transcript mirrored it. The background flush marks a line whose POST ended without an answer (`aeMayHaveArrived`), as a reload's abort does, and puts a line a policy denied back for Retry with a toast.

`0865` (2026-12-23), from the reviews of `0864`: `onError` says why a send failed ("denied", "unanswered"), so Send now, send all and the foreground flush mark a line that may have arrived too, and the mark survives further reloads. `aeQueueWithSending` puts a line on its way back in its place in the stored copy. The denial toast also shows when the user left the chat during a foreground send; it and the "may have arrived" toast stay until closed.

`0866` (2026-12-23), from the fix check of `0865`: a line sent while an earlier one has no answer yet is stored behind it.

`0867` (2026-12-24), from the last fix check of `0864` to `0866`: the place of a line on its way counts the other lines on their way in their own places (`aeQueueWithSending`), not all of them as ahead.

`0868` (2026-12-24), from the reviews of `0867`: a line on its way goes in front of the first line of its own chat that was not ahead of it, so other chats and reordering cannot pull it back. `aeQueueSending.test.ts` runs every send order of a mixed queue.

`0869` (2026-12-24) the access card, the yes for one listed job outside the box (store a key, change a limit, open a restart window). `AeAccessCard` draws one lime ticket per open request at the end of the chat, in its own files `components/aeAccess/` and `lib/aeAccessRequest.ts`; `Transcript.tsx` gets two lines. The ring counts the window down for the eye only, since a clock read aloud each second would drown the card. The agent's reason is plain text, cut at 280 characters with the rest behind Show all. A row that cannot say what the yes is for (no secret, no setting, no new value) is dropped, and `on: false`, a 404 or a malformed body draws nothing. The light edge is a darker lime than the approved mockup, whose edge was under 3:1. The waiting kind `access` gets a label, an `access:` prefix that keeps it off every answer path, its notification, and the vault row's one button, which leads to the card. Tests in `AeAccessCard.test.tsx` and `Transcript.access.test.tsx`, and beside the lists.

`0870` (2026-12-24), from the reviews of `0869`: a press that worked, followed by a list that could not be read, dropped the good answer and drew the old buttons again without a word. The press answers with the request's own row, so that row goes through the list's own check and into the query cache at once, before the list is read. An answer without a valid row of the same request leaves it to the list, as before. The card's title also balances its two lines, since a phone left the word "day" alone on the second. The row of a declined setting names it once: the title carries the label already.

`0871` (2026-12-24): two texts of an ended access row, seen in the browser try. A failed row ran the key's name into the server's sentence with no full stop, and an `unknown` row said "not sure, check first" twice, once from the card and once from the server; the card's own words name the confirmed steps already. Tests in `AeAccessCard.test.tsx`.

`0872` (2026-12-24) keeps a runner status query from freezing the host. The query waits while the runner's launch is pending, and a finished launch leaves that list one event loop pass later. A query in that gap waited on futures that had all ended; `asyncio.gather` and `asyncio.shield` then return without yielding, so the loop in `_handle_runner_status` (`omnigent/host/connect.py`, from an upstream change of 2026-09-23) never let the cleanup run and spun forever. It now yields once per pass. Found in the review of https://github.com/analyticendeavors/omnigent-ae/pull/1081; no freeze on the box was traced to it.

`0873` (2026-12-31) an extension page opens an official site. `isAeOfficialSiteUrl` in `aeExternalUrls.ts` admits https on a .gov host, or on a whole host name the server lists, with a plain path of at most 200 characters or none; no userinfo, port, query, fragment, percent escape, dot segment or punycode label. New `lib/aeLinkHosts.ts` reads the list from `GET /v1/ae/link-hosts` (the server's `AE_LINK_HOSTS`) from `ExtensionPageHost.tsx`, so while an extension page is open, and it is empty until that read succeeds. `useExtensionHostServices.ts` gets the imports and the check. `aeOfficialSiteCases.json` is the shared list of what opens and what does not, run by the web tests and by the server tests in `packages/`. Fork topic branch `official-site-links`.

`0874` (2026-12-30) stops two runners from spinning near 90% CPU for over an hour. While a subagent meta file waited for its spawn record, every poll re-parsed the root transcript and each subagent transcript in full, and some run to 100 MB. The scan now remembers how far it read in each file and parses only the new complete lines; a half-written last line is read again on the next poll, and a shrunk or replaced file is scanned from the start

`0875` (2026-12-30), from the review of `0874`: the scan cache now sits behind a lock, eviction drops the least recently used entry, and a file rewritten in place under the same inode is scanned again from the start when its first 256 bytes differ from the ones remembered

`0876` (2026-12-30), from the Codex review of `0874`: the transcript scan cache holds 4096 files so a busy session with hundreds of subagents stays incremental, a file that vanishes drops its cached ids, and a bare carriage return splits records as the old scan did

`0877` (2026-12-30), from the second Codex review of `0874`: a file rewritten in place is caught by comparing the 256 bytes just before the saved offset, not only its first 256, and a slow worker no longer overwrites a newer cache entry for the same file

`0878` (2026-12-30), the two gaps left open by the reviews of `0874`: the transcript scan now reads a file in full every 10 minutes, so an in-place edit that keeps the 256 bytes before the saved offset lives in the cache at most that long, and a full cache (4096 files) keeps its entries and leaves new files uncached instead of evicting each one just before its next use

`0879` (2026-12-30), from the review of `0878`: a full transcript scan cache drops entries past the rescan interval before it refuses a new file, so files nobody polls any more cannot fill it for good

`0880` (2026-12-30), from the Codex review of `0878`: a read error in the transcript scan drops only the cache entry that call saw, so it cannot remove a newer entry another worker published. Two other points from that review are left as they are: a child registered from a rewritten file before the 10 minute rescan is the same rare in-place edit, and a U+2028 inside a record now parses where the old scan dropped the record

`0881` (2026-12-30): the action dock's two related-chat hooks wake only for the chat lists and the chats read on their own, not for every request-cache event; each key press fires about 50 of those, and each one rescanned the whole cache, so typing slowed as a chat stayed open and the cache grew

`0882` (2026-12-31): the folder strip of the New session screen holds a three-way Git mode switch (Ask me, When ready, Through to main), so a chat can start on the mode the owner wants. It starts on Ask on every visit. A pick other than Ask is written after the create answers and before the first message, waiting at most three seconds; a refusal or no answer shows a toast and the chat starts anyway. The switch, its fit on a narrow strip and the write live in new files; `NewChatDialog.tsx` gains 16 lines

`0883` (2026-12-31), from the review of `0882`: a change of project drops the New session screen's pick for good, and a pick handed back by a failed create shows only on the page that create went to. The mode write is aborted at three seconds and a late answer never reaches the Git chip, which reads the server again instead; an answer in time, and the chip's own write, first cancel reads already in flight. Only a 4xx answer says the chat is on Ask me to merge. The mode is written before the saved draft is cleared

`0884` (2026-12-31): a check-in stays with the chat that owns it. An API edit of a check-in prompt keeps the owner, a check-in with no owner opens no chat, and a gone owner gets one new chat before the row is paused

`0885` (2026-12-31): review fixes on `0884` (name prefix, white space before the refusal, hop limit, deleted row, rename writes no prompt)

`0886` (2027-01-01): the Send card's third choice, "Send it, and always allow these two", is a full-width tile of its own, for our own server's card only (Codex pop-ups now name that server too). A note that came without asking links its sending chat and, while the pair is on, shows "Sent without asking" with Stop

`0887` (2027-01-01): an extension page learns which item its address asks for. `?open=<id>` (at most 200 characters of letters, digits and `: _ . -`) is sent to the frame as the host event `navigation.open`, after `activate` and on each later change, then removed by a replace. New `services/useAeOpenTarget.ts` holds it; `ExtensionPageHost.tsx` passes its events on, `ExtensionViewHost.tsx` gains one callback after the events are sent, and the SDK gains `navigation.onOpen`. The sign-in redirect keeps the whole address, so it keeps this too

`0888` (2027-01-01): `aeExternalUrls.ts` admits two more shapes, `https://studio.youtube.com/channel/<channel id>/comments` and `https://github.com/analyticendeavors/<repo>/actions/runs/<digits>`, both exact, with no query, fragment or trailing slash. The desktop app has no list of its own: it hands what the page opens to the system browser
