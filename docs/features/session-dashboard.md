# Session Dashboard

<sub>Many sessions &middot; [All features](README.md)</sub>

Stock Omnigent lists sessions in the sidebar and collects their questions in the Inbox. The fork adds a Session Dashboard: one page with everything waiting on you, the pull requests your sessions opened, and the work you parked, built around a limit of three working sessions at a time.

The limit asks about new work only (2026-12-17). A chat that is already open (blocked, in review or parked) takes your next line at any count and goes back to working, and an answer to one of its question cards always arrives. Setting `AE_LIMIT_OPEN_CHATS=0` on the server restores the old count for open chats.

## A Session Dashboard row with the slot count

<p align="center"><img src="../media/dashboard-overview.jpg" alt="A Session Dashboard row with the slot count"></p>

The sidebar gets a Session Dashboard row that shows how many working slots are in use, such as 3/3, and turns red at the limit. The same count rides on the installed app's icon, on every client. Settings > Chat > "App icon badge counts" picks Top-level sessions (default, the number in the row) or All sessions (working helper sessions too); it is saved on the device. The row opens the Dashboard, and lights up only while you are on it.

**Quiet chats rest (2026-12-17):** a working chat with nothing happening for an hour in it, its helpers or its background jobs keeps its status and stops holding a slot. Its next message makes it count again, with no question. The Dashboard lists it in Working, tagged "resting", with the same menu. A running turn, a background shell or a busy sub-agent keeps a chat counted, as does an hourly check-in; a timer that has not fired or a remote job does not. Nothing rests for the first 10 minutes after a server start. A move to Working from the Dashboard or `omni_set_status` starts the quiet hour; the sidebar status menu does not yet (it needs a core patch). `AE_SLOT_QUIET_MINUTES` sets the hour (`0` turns resting off). Known gaps: a forgotten dev server or a hung turn keeps its slot, Codex background work is not seen, and several chats can wake at once, so the count can read one over.

**One count, from the server (2026-12-17):** the row, the chat header chip, the app icon (Top-level sessions) and the status menu's "all slots are working" check show `slots_used` from `GET /v1/ae/capacity`. The page asks again when a chat enters or leaves working in the list (at most once in 5 seconds), every minute, and never while hidden. Until the first answer it counts the loaded rows itself, and a failed refetch keeps the last number. From the menu, a blocked, review or parked chat goes back to working at a full count; only a chat with no status or a reference chat is refused. The server still asks on that chat's next message.

**Held messages are saved (2026-12-17):** a message the limit asks about is kept on the server until you answer, through a closed page or a restart, and the chat shows it as your own bubble marked as saved. `AE_HELD_MESSAGES=0` turns this off. See [Approval cards](approval-cards.md).

**The limit log (2026-12-17):** every message to a top-level chat adds a record of what the slot cap decided, what the planned new rules would decide, and the count. No message text, titles or reasons. Admins read totals and the newest 200 at `GET /v1/ae/limit-log?days=14`. It is kept in `/data/ae-limit-log.jsonl` (5,000 records or 60 days); `AE_LIMIT_LOG=0` turns it off.

**Where:** The Session Dashboard row in the sidebar, below Inbox and Admin Center.<br>
**Built from:** core patches [`0002`](../../patches/0002-ae-patch-Add-a-server.request-host-method-and-ae.-la.patch), [`0007`](../../patches/0007-ae-patch-Name-the-slots-row-Dashboard-and-show-the-s.patch), [`0008`](../../patches/0008-ae-patch-Show-the-slot-count-on-the-installed-app-s-.patch), [`0014`](../../patches/0014-ae-patch-Take-the-slot-limit-from-the-server-s-capac.patch), [`0059`](../../patches/0059-ae-patch-Light-the-Dashboard-row-only-on-the-Dashboa.patch), [`0073`](../../patches/0073-ae-patch-Rename-the-sidebar-s-Dashboard-row-to-Sessi.patch), [`0445`](../../patches/0445-ae-patch-Let-the-app-icon-badge-count-top-level-or-a.patch), [`0776`](../../patches/0776-ae-patch-Show-the-server-s-count-of-chats-at-work-an.patch); [`packages/ae_omni_extension`](../../packages/ae_omni_extension); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## A header in Flow or Brief

<p align="center"><img src="../media/dashboard-header-brief.webp" alt="A header in Flow or Brief"></p>

The header sums up the morning. Flow shows each slot with how long it has run, one pip per check on every open pull request, the release, Your move and the lot, plus weekly usage bars for Claude and Codex. Brief turns the same read-out into one sentence, worst news first, with the usage windows and release on a line below.

**Where:** The top of the Session Dashboard; Flow and Brief are the toggle at its right. Your choice is remembered.<br>
**Built from:** [`packages/ae_omni_extension`](../../packages/ae_omni_extension); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Your move

<p align="center"><img src="../media/dashboard-your-move.webp" alt="Your move"></p>

Everything that waits on you comes first: an open fork gate, a question or approval, a blocked session, a session ready for review. A gate card shows the work the agent found and its four answers as buttons, so you can decide without opening the chat. The morning brief is no longer a card here; the master chat gives it.

**Where:** Your move, the first section of the Session Dashboard.<br>
**Built from:** core patches [`0002`](../../patches/0002-ae-patch-Add-a-server.request-host-method-and-ae.-la.patch), [`0025`](../../patches/0025-ae-patch-Let-navigation.openExternal-open-GitHub-pul.patch); [`packages/ae_omni_extension`](../../packages/ae_omni_extension); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## A chat's progress, with a measured finish time

<p align="center"><img src="../media/progress-track.jpg" alt="The progress line above the message box: one block for each open step, how many are left and the finish time"></p>

A chat that works through several asks shows how far it is, in one line above the message box: a block for every open step (pink for running, amber for on you, grey for waiting), "14 left", a "3 on you" pill and the time the machine's work should be done, such as "~3:24 PM". On a phone the blocks become a thin line under the words, and the time gives way first.

Press the line and the timeline opens. It leads with what is left and what is done today, then when the machine's work is done, then your own questions, then one line for each open ask that unfolds into its steps, each with who does it and how long it has left. A finished step stays for 48 hours. What changed since you last looked gets its own band.

<p align="center"><img src="../media/progress-timeline.jpg" alt="The open timeline: what is left, when the machine work is done, and each ask with its steps"></p>

**Where the time comes from.** Nobody types it in. The server sizes a step from how long finished steps of the same kind really took, this chat's own first, and lines the open steps up by how many can run at once.

- **No guess when it cannot tell.** When no open machine step has a measured size, the line reads "finish unknown". When only some have none, the time carries a "+" and the timeline says how many steps have no time yet.
- **Late says so.** A step that has run far past its usual length reads "running over", and a helper that has gone quiet for 20 minutes is marked as idle. Neither keeps the finish time a few minutes away forever.
- **Your part is apart.** The time is for the machine's work. What waits behind an answer or a merge of yours is counted beside it, never hidden.
- **On you means a real question.** A step counts as yours only while a question card or pop-up is open for it, or a pull request offers you its Merge button.
- **Steps close themselves.** A step tied to a pull request is done when that pull request merges, and one tied to a question card is done when you answer it.

The agent that leads the chat keeps the list of asks and steps with `set_progress`, and the server reminds it when a message of yours is not in the plan yet. A chat with no such list draws no line. How the line shares its card with everything that waits on you is in [Action dock](action-dock.md#one-card-two-trays).

**Where:** Above the message box in any chat whose agent keeps a progress record.<br>
**Built from:** core patches [`0497`](../../patches/0497-ae-patch-Draw-a-chat-s-progress-as-a-one-row-track-a.patch), [`0498`](../../patches/0498-ae-patch-Keep-the-progress-track-through-a-failed-re.patch), [`0499`](../../patches/0499-ae-patch-Keep-asking-about-progress-after-a-refusal-.patch), [`0500`](../../patches/0500-ae-patch-Keep-the-progress-finish-a-clock-time-until.patch), [`0503`](../../patches/0503-ae-patch-Remind-leads-to-keep-the-progress-record-an.patch), [`0504`](../../patches/0504-ae-patch-Keep-the-progress-count-out-of-the-notice-r.patch), [`0628`](../../patches/0628-ae-patch-Rework-the-progress-timeline-around-what-is.patch), [`0629`](../../patches/0629-ae-patch-Head-the-since-you-looked-band-with-the-pre.patch), [`0630`](../../patches/0630-ae-patch-Fix-the-review-findings-on-the-progress-tim.patch), [`0632`](../../patches/0632-ae-patch-Count-only-the-user-s-reachable-steps-as-on.patch), [`0633`](../../patches/0633-ae-patch-Forecast-the-waits-after-the-machine-finish.patch), [`0634`](../../patches/0634-ae-patch-Keep-the-on-you-pill-in-a-narrow-progress-b.patch), [`0635`](../../patches/0635-ae-patch-Fix-the-review-findings-on-the-narrow-progr.patch), [`0652`](../../patches/0652-ae-patch-Show-the-closed-progress-bar-as-blocks-of-w.patch), [`0653`](../../patches/0653-ae-patch-Cap-the-progress-blocks-and-line-so-a-long-.patch), [`0660`](../../patches/0660-ae-patch-Draw-a-step-the-user-holds-with-no-open-que.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Answer a gate from the Dashboard

<p align="center"><img src="../media/dashboard-save-for-later.webp" alt="Answer a gate from the Dashboard"></p>

Each gate button posts the answer to the session as its next message. Save for later files the new work to the Parking Lot, the card leaves Your move, and the session goes back to its own task.

**Where:** Do it now, Write a note, Save for later and Drop it on a gate card in Your move.<br>
**Built from:** [`packages/ae_omni_extension`](../../packages/ae_omni_extension); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Open PRs, each with the reason it waits

<p align="center"><img src="../media/dashboard-prs.webp" alt="Open PRs, each with the reason it waits"></p>

Every open pull request your sessions opened gets a card with its checks, conflicts and review, and one line that says why it cannot merge yet: checks still running, a failing check, changes requested, or a branch behind its base. Merge stays off until that line clears, and Open on GitHub opens the pull request in a new tab. A draft's card offers Mark ready for review and a branch behind its base offers Update branch, as the action dock does, and Review details opens the size, the description and the compliance review without starting a merge.

**Where:** Open PRs on the Session Dashboard.<br>
**Built from:** core patch [`0025`](../../patches/0025-ae-patch-Let-navigation.openExternal-open-GitHub-pul.patch); [`packages/ae_omni_extension`](../../packages/ae_omni_extension); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## The Parking Lot with Resume

<p align="center"><img src="../media/dashboard-lot.webp" alt="The Parking Lot with Resume"></p>

Parked work is listed by urgency, return date and tag, with search and filters. Open a task to see its repository, tags and next step, and Resume starts a session from its note. Only admins can open it.

**Where:** Parking Lot, the right-hand column of the Session Dashboard. It needs a task service (`AE_TASK_STORE_URL`).<br>
**Built from:** [`packages/ae_omni_extension`](../../packages/ae_omni_extension); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Reopen a closed session

Each session in the Dashboard's Reference list has a menu that moves it back to Working or Review, so a session closed too early comes back without opening it.

**Where:** The menu on a line in Reference on the Session Dashboard.<br>
**Built from:** [`packages/ae_omni_extension`](../../packages/ae_omni_extension)

---

Previous: [Triage and policies](triage-and-policies.md) &middot; Next: [Sidebar](sidebar.md)
