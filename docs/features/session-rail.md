# Session rail

<sub>Inside a session &middot; [All features](README.md)</sub>

Stock Omnigent spreads a session's details across separate panels, each holding one kind of detail. The fork adds the session rail: one column of folding sections beside the chat for the session's triage, environment, context, agents, schedules, plan limits, connectors and files. Sections reorder by drag, and the order, folds and open state are kept per device.

## A rail beside the chat

<p align="center"><img src="../media/rail-overview.jpg" alt="A rail beside the chat"></p>

The rail docks as a 304 px column whenever the chat keeps at least 480 px, and floats over the chat's right edge on a narrower window instead of squeezing it. On a phone it opens as a full-screen sheet. Every section folds, and its grip drags it into the order you like.

**Where:** The chat header's session rail icon; on a phone, Session rail in the session menu.<br>
**Built from:** core patches [`0071`](../../patches/0071-ae-patch-Add-a-session-rail-beside-the-chat-and-slim.patch), [`0075`](../../patches/0075-ae-patch-Dock-the-session-rail-whenever-the-chat-kee.patch)

## Its own toggle

<p align="center"><img src="../media/rail-open.webp" alt="Its own toggle"></p>

The rail has its own icon in the chat header, so it never looks like the workspace panel toggle beside it. It slides in and out with the same motion as the workspace panel, and by default it opens on its own each time you switch sessions.

**Where:** The session rail icon at the right of the chat header.<br>
**Built from:** core patches [`0085`](../../patches/0085-ae-patch-Give-the-session-rail-toggle-its-own-icon-a.patch), [`0087`](../../patches/0087-ae-patch-Fix-the-review-findings-on-the-rail-s-open-.patch), [`0096`](../../patches/0096-ae-patch-Slide-the-session-rail-in-and-out-with-the-.patch), [`0101`](../../patches/0101-ae-patch-Slide-the-session-rail-out-only-while-the-w.patch)

## Choose what a session shows when it opens

<p align="center"><img src="../media/settings-open-view.webp" alt="Choose what a session shows when it opens"></p>

Settings > Chat asks what a session shows when it opens on a desktop window: the session rail (the default, and a workspace panel you left open starts closed), both when the window fits them, or the workspace panel as you left it. A link to a file, an agent or a comment still opens the workspace panel, and phones keep the rail in the session menu.

**Where:** Settings > Chat > When a session opens, show.<br>
**Built from:** core patch [`0155`](../../patches/0155-ae-patch-Let-Settings-Chat-choose-what-a-session-sho.patch)

## Triage card

<p align="center"><img src="../media/rail-triage-notes.webp" alt="Triage card"></p>

Triage comes first: the session's status as a switch (Working, Blocked, Review, Parked), when it started and how many turns it has had, an open fork question with the Session Dashboard's four answers (Do it now, Write a note, Save for later, Drop it), and the Absorbed and Unfiled counts side by side. Opening a count lists its saved notes with a bullet each, even when the message they came from is too old to be loaded.

**Where:** The Triage section at the top of the session rail.<br>
**Built from:** core patches [`0071`](../../patches/0071-ae-patch-Add-a-session-rail-beside-the-chat-and-slim.patch), [`0098`](../../patches/0098-ae-patch-Put-the-rail-s-Absorbed-and-Unfiled-counts-.patch), [`0100`](../../patches/0100-ae-patch-List-the-notes-saved-on-the-session-in-the-.patch), [`0107`](../../patches/0107-ae-patch-Show-a-bullet-beside-each-note-in-the-rail-.patch)

## Context that waits for Claude

<p align="center"><img src="../media/rail-context-retry.webp" alt="Context that waits for Claude"></p>

While Claude Code is still starting, Context shows a loading line and retries quietly instead of an error. If the runner is out of reach, it says so at once and offers Try again. Try again (and the refresh button) wakes a sleeping runner before it reads; the automatic reloads never do. An answer that retrying can never fix shows its reason straight away, with no Try again.

**Where:** The Context section of the session rail.<br>
**Built from:** core patches [`0091`](../../patches/0091-ae-patch-Show-the-rail-s-context-and-connectors-as-l.patch), [`0092`](../../patches/0092-ae-patch-Show-a-permanent-context-answer-at-once-ins.patch), [`0093`](../../patches/0093-ae-patch-Fix-the-review-findings-on-the-rail-s-conte.patch), [`0345`](../../patches/0345-ae-patch-Context-breakdown-Try-again-wakes-a-sleepin.patch)

## Context categories

<p align="center"><img src="../media/rail-context-fold.webp" alt="Context categories"></p>

Context reads Claude Code's own breakdown of the window: how much each category uses, and how much room is left before auto-compact, with a Compact button beside it, which queues the compact for a safe point and has the chat save its notes first (see [Action dock](action-dock.md)). The category rows fold under Categories, shut by default with a count at its end. Opened, each row carries the same color as its part of the bar, and deferred tools sit inside the fold, marked as costing nothing until Claude loads them.

**Where:** Categories in the Context section of the session rail.<br>
**Built from:** core patches [`0064`](../../patches/0064-ae-patch-Label-context-window-colors-directly-beneat.patch), [`0065`](../../patches/0065-ae-patch-Match-context-legend-colors-to-detailed-cat.patch), [`0071`](../../patches/0071-ae-patch-Add-a-session-rail-beside-the-chat-and-slim.patch), [`0113`](../../patches/0113-ae-patch-Fold-the-rail-s-context-category-rows-under.patch), [`0114`](../../patches/0114-ae-patch-Move-deferred-tools-inside-the-rail-s-Categ.patch), [`0115`](../../patches/0115-ae-patch-Tidy-the-rail-s-Categories-fold-no-gap-whil.patch)

## Connectors

<p align="center"><img src="../media/rail-connectors.jpg" alt="Connectors"></p>

Connectors lists every MCP server the session loaded with its status (connected, needs sign-in, failed), and its folded summary counts the failures, so a broken server shows before a tool call trips on it. It says Checking connectors while Claude starts.

A claude.ai account connector that needs sign-in (a name that starts `claude.ai `, which is how Claude Code names them; the rail holds only each server's name and status) shows a **Sign in** link in place of the words, with the line "Opens claude.ai. Start a new chat after." under it, so there is something to click and the next step is said. The link always opens `https://claude.ai/customize/connectors`; the address is never built from server data. Any other server that needs sign-in keeps the words alone in a Codex session; a Claude Code session gives it the button below. When nothing has failed, the summary reads "1 needs sign-in" (or "2 need sign-in") in amber in place of the connected count, so a folded section still shows the problem. The link, the help line and this summary apply to Claude Code sessions only; Codex sessions read as before.

Any other server in the list that needs sign-in shows its own **Sign in** button, with "Signs in on this machine, for servers added here." under it. The host signs in only a server that is installed on this machine and listed once there (any scope except a claude.ai account connector); for a server the host cannot find, or finds under two names, it says "This server cannot be signed in from here." A click opens the steps under the row: the sign-in page's host name, an Open sign-in page button that opens it in a new tab, and a box for the address the tab ends on after you approve (it starts with `localhost`). Finish hands that address to the machine, which ends the sign-in; the row turns green with "Signed in. Start a new chat to use it." and the header count drops. The chat's Claude loaded its connectors when it started and keeps saying needs sign-in until a new chat, so the note stays while it does; as soon as a read says anything else (connected or failed), the row shows that. An address from another sign-in is marked in red and Finish waits for new text; a sign-in that could not start says why with Try again, and after 10 minutes the link expires with Start again. Cancel closes the steps and stops the sign-in on the machine. Behind the button the host runs `claude mcp login --no-browser` for that server: the browser only ever sees the https sign-in link and a status word, and the host writes a callback line it builds itself from the pasted address's code and state, never the paste.

**Where:** The Connectors section of the session rail (folded by default).<br>
**Built from:** core patches [`0071`](../../patches/0071-ae-patch-Add-a-session-rail-beside-the-chat-and-slim.patch), [`0091`](../../patches/0091-ae-patch-Show-the-rail-s-context-and-connectors-as-l.patch), [`0489`](../../patches/0489-ae-patch-Give-a-claude.ai-connector-that-needs-sign-.patch), [`0490`](../../patches/0490-ae-patch-Fix-the-review-findings-on-the-connector-Si.patch), [`0681`](../../patches/0681-ae-patch-Give-a-box-connector-that-needs-sign-in-a-S.patch), [`0682`](../../patches/0682-ae-patch-Keep-the-rail-s-signed-in-note-until-the-ch.patch)

## Agents

<p align="center"><img src="../media/rail-agents.webp" alt="Agents"></p>

Agents shows each collaborator's own context reading, then Claude Code's own subagents. A running subagent shows how long it has run and its newest step, a failed one sits in an always-open Failed group, and finished ones fold under Finished. The rail reads the same live list as the Agents tab, so the two always agree.

**Where:** The Agents section of the session rail; Open the Agents tab at its end.<br>
**Built from:** core patches [`0071`](../../patches/0071-ae-patch-Add-a-session-rail-beside-the-chat-and-slim.patch), [`0111`](../../patches/0111-ae-patch-List-running-and-finished-Claude-Code-subag.patch), [`0130`](../../patches/0130-ae-patch-Show-a-failed-subagent-under-its-own-Failed.patch)

## Child chats

<p align="center"><img src="../media/rail-child-chats.webp" alt="Child chats"></p>

A chat that started other chats lists them first on the Agents card, under Child chats. A child that waits on you is pinned at the top with its question, an Answer button and Open chat; Answer opens the action dock at that child's prompt, so you reply without leaving the lead; when the lead's dock does not hold that prompt, Answer opens the child chat instead. Every other child is a row with its role badge, what it is doing or its last reply, and how long ago, and closed ones fold under "N closed". The card's total line, "This chat and its helpers", adds the child chats' spend to the lead's.

**Where:** The Agents card in the session rail, in a chat that started other chats.<br>
**Built from:** core patch [`0256`](../../patches/0256-ae-patch-Show-the-chat-s-child-chats-in-the-rail-Age.patch)

## Schedules and wake-ups

The Scheduled card lists what will wake this chat: its check-in, other scheduled tasks, and the one-time wake-ups an agent sets for itself with `schedule_wakeup`, such as "Once, today 6:05 PM" with the note it left. **Cancel** stops a wake-up for good. A cancelled one reads "Cancelled. It will not fire.", and one that failed says why. Pause and Resume work on the repeating tasks.

Two scheduled tasks of yours cannot share a name, so the card never mixes them up. What the server does when a wake-up is due is in [Check-ins and child reports](stalled-chats.md#one-time-wake-ups).

**Where:** The Scheduled card in the session rail.<br>
**Built from:** core patches [`0695`](../../patches/0695-ae-patch-Name-scheduled-tasks-apart-one-name-per-own.patch), [`0761`](../../patches/0761-ae-patch-Scheduled-panel-list-one-time-wake-ups-with.patch), [`0762`](../../patches/0762-ae-patch-Scheduled-panel-wake-ups-review-fixes-late-.patch) and [`0763`](../../patches/0763-ae-patch-Scheduled-panel-wake-ups-always-poll-keep-a.patch); `packages/ae_omni_policies/src/ae_omni_policies/wakeups.py`

## Usage for this session's account

<p align="center"><img src="../media/rail-usage.jpg" alt="Usage for this session's account"></p>

Usage shows the plan limits of both harnesses, with the plan this session runs on first and tagged This session. For a Claude session it reads the limits of the Claude account the session runs on, named beside the plan, so sessions on different accounts never share a reading. The account name is a menu of the host's Claude logins: pick one to read its limits while the chat stays on its own. A new chat on another account shows that account's usage before its first reply.

**Where:** The Usage section of the session rail; the account name beside the plan opens the menu.<br>
**Built from:** core patches [`0071`](../../patches/0071-ae-patch-Add-a-session-rail-beside-the-chat-and-slim.patch), [`0078`](../../patches/0078-ae-patch-Record-each-Claude-session-s-account-beside.patch), [`0202`](../../patches/0202-ae-patch-Name-a-Claude-session-s-account-at-launch-a.patch), [`0208`](../../patches/0208-ae-patch-Show-a-chat-s-live-Claude-login-in-the-Usag.patch)

---

Previous: [Split view](split-view.md) &middot; Next: [Composer](composer.md)
