# Sidebar

<sub>Many sessions &middot; [All features](README.md)</sub>

Stock Omnigent's sidebar marks a session as running, or as waiting on you. In the fork, every row says what its session is doing, whether you have opened it or not. You can also set each session's triage status from the row and group, sort or drag the list by that status.

## Every row shows what its session is doing

<p align="center"><img src="../media/sidebar-activity.webp" alt="Every row shows what its session is doing"></p>

A spinner means working. An hourglass with a count means the session's own turn is over and it waits on that many helper agents, and the count drops live as they report back. An amber spinner means no new output for five minutes or more, and an alarm shows when a scheduled check-in will wake a paused session. Every row shows this, not only the one you have open. A Claude Code chat shows the spinner as soon as a new turn starts, even while background helpers keep Claude's own status at busy; a stop, a failure or an interrupt clears it.

The clock of a chat with a check-in is blue, so a chat that will wake by itself stands out from one that is only idle.

**Where:** Every session row in the sidebar.<br>
**Built from:** core patches [`0074`](../../patches/0074-ae-patch-Show-when-a-session-is-working-quiet-waitin.patch), [`0088`](../../patches/0088-ae-patch-Show-every-sidebar-row-s-waiting-state-and-.patch), [`0089`](../../patches/0089-ae-patch-Fix-the-review-findings-on-the-sidebar-rows.patch), [`0372`](../../patches/0372-ae-patch-Show-claude-native-chats-running-when-a-tur.patch), [`0373`](../../patches/0373-ae-patch-Fix-the-review-findings-on-0372-prompt-edge.patch), [`0734`](../../patches/0734-ae-patch-Color-the-sidebar-s-check-in-clock-badge-bl.patch)

## Paused or waiting on you

A chat that needs you shows one of two speech-bubble markers at the right of its row. A solid pink bubble with "!" means the chat is paused until you answer a pop-up, approval or input prompt. An outline amber bubble means a question card waits for you while the chat keeps working. A running chat keeps its spinner beside the marker, so you can see both at once. Paused outranks waiting. The tooltips read "Paused until you answer" and "Waiting on you, chat keeps working", with what is waiting on the second line. A folded family lead shows the strongest marker among the lead and its children, with how many questions wait; open, it shows only its own. A lead that is archived or not loaded shows the same marker on its stand-in row while folded. A handoff chat nested under the chat that opened it does the same for the helpers behind its "+N" chip, and the chip carries a small spinner while one of them is running (2026-12-21).

A clock for a scheduled check-in or the amber idle spinner takes only the width it needs at the right edge, so the title runs up to it, and a folded family's spinner sits right beside it.

The marker is a small bubble in place of the words "Needs response", so a long title keeps its room. Hover or Tab to it to read what waits.

**Where:** Every session row in the sidebar.<br>
**Built from:** core patches [`0677`](../../patches/0677-ae-patch-Tell-a-paused-chat-from-one-with-questions-.patch), [`0678`](../../patches/0678-ae-patch-Give-sidebar-titles-the-room-a-clock-or-idl.patch), [`0679`](../../patches/0679-ae-patch-Show-the-paused-band-for-a-pop-up-without-c.patch), [`0819`](../../patches/0819-ae-patch-Fold-a-nested-handoff-chat-s-open-helpers-b.patch), [`0664`](../../patches/0664-ae-patch-Show-Needs-response-as-a-small-speech-bubbl.patch), [`0665`](../../patches/0665-ae-patch-Keep-the-measured-time-width-current-under-.patch)

## A hover card that says what is happening now

<p align="center"><img src="../media/sidebar-hover-status.webp" alt="A hover card that says what is happening now"></p>

Hover a row and its card shows a status block under the title: how long the turn has run and its newest step, the question waiting on you, or, for a session waiting on agents, each running agent with its latest step. It refreshes while open, so you can check a session without leaving the one you are in.

**Where:** Hover any session row in the sidebar. It needs upstream's `sidebar_grouping_ui` release flag, which the fork's image turns on; without it the stock hover card shows.<br>
**Built from:** core patch [`0116`](../../patches/0116-ae-patch-Show-what-a-session-is-doing-now-in-its-sid.patch)

## Status icons and the Status menu

<p align="center"><img src="../media/sidebar-status-menu.webp" alt="Status icons and the Status menu"></p>

Each session carries a triage status (Working, Blocked, Review, Parked or Reference) as its `ae.status` label, shown as an icon at the start of its row. The row menu's Status item sets it. When every slot is taken, Working is refused with a note that names the sessions holding them.

A status icon follows the chat without a reload (2026-12-23, patch [`0847`](../../patches/0847-ae-patch-Keep-a-chat-s-live-status-when-an-older-lis.patch)): a chat list read that began before a live update used to land after it and put the old icon back, and the pinned list kept it until the window was refreshed. The live update now wins over any list read that began before it.

**Where:** The ... menu on a session row, or a right-click on the row, then Status.<br>
**Built from:** core patches [`0001`](../../patches/0001-ae-patch-Show-the-ae.status-label-on-session-rows-an.patch), [`0004`](../../patches/0004-ae-patch-Add-a-Status-submenu-to-the-sidebar-session.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Resting chats show a moon (2026-12-18)

A working chat where nothing has moved for an hour rests: it holds no slot, but it keeps its status and its place in the list. Its row turns grey and its status icon becomes a moon, named Resting, so the count in the Session Dashboard row matches what the list shows. The resting chats come from the same server answer as the count. `AE_RESTING_MOON=0` turns the moon off; `AE_SLOT_QUIET_MINUTES` sets the hour.

**Built from:** core patches [`0789`](../../patches/0789-ae-patch-Ask-about-a-chat-over-the-session-limit-in-.patch) and [`0790`](../../patches/0790-ae-patch-Fix-the-review-findings-on-0789-read-the-re.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Group and order sessions by status

<p align="center"><img src="../media/sidebar-group-by-status.webp" alt="Group and order sessions by status"></p>

Grouping: Triage splits the list into Blocked, Working, Review, No status, Parked and Reference, each with its icon and count, then a collapsed Archived group. Ordering: Status keeps your grouping and sorts each list by status icon, then by activity. Grouping: Family, a tree of each lead's sessions, is on the [Roles presets](roles-presets.md) page. When an agent opens a chat of its own for you (`create_session` with `standalone`), a pop-up asks whether it is a child of that chat or a standalone session (2026-12-24). A child is drawn under the chat that opened it while that chat is listed, and the two can message each other; a standalone session is at the top level. A child carries the hint "Opened by ..."; it stays its own lead with its own slot, archiving or pinning its opener never touches it, the Pinned section lists it as its own row, and it shows at the top level when the opener is archived, gone or another user's (core patch [`0806`](../../patches/0806-ae-patch-Show-a-handoff-chat-under-the-chat-that-ope.patch)). Since 2026-12-21 that handoff chat shows on one level, because its own helpers used to push the list a level deeper and one handoff could fill half of it: its open helpers fold behind a "+N" chip before its title, right after the role letter, where the buttons that show under the pointer never move it; a click shows them (the chip then reads "-N") and hides them again without opening the chat, and the choice is kept per chat in the browser. A forked chat and another handoff chat under it stay in view, the family of the chat you have open always shows, and a search shows every match with no chip. A closed handoff chat folds nothing, because it has no row of its own to carry the chip: its open helpers stay in view. A handoff chat at the top level and the Pinned section are unchanged (core patches [`0819`](../../patches/0819-ae-patch-Fold-a-nested-handoff-chat-s-open-helpers-b.patch), [`0821`](../../patches/0821-ae-patch-Fix-the-review-findings-on-the-handoff-chat.patch), [`0822`](../../patches/0822-ae-patch-Put-the-nested-chip-before-the-title-and-cl.patch)).

**Where:** The filter icon on the Projects or Sessions header, then Grouping or Ordering. The menu needs upstream's `sidebar_grouping_ui` release flag, which the fork's image turns on; without it the filter menu offers only Display.<br>
**Built from:** core patches [`0102`](../../patches/0102-ae-patch-Group-sidebar-sessions-by-triage-status-and.patch), [`0109`](../../patches/0109-ae-patch-Sort-sessions-by-status-icon-under-Ordering.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Drag to reorder

<p align="center"><img src="../media/sidebar-drag-reorder.webp" alt="Drag to reorder"></p>

Drag a row where it belongs, or use Move on its menu, and the sidebar switches to Manual order. A toast says where to switch back. The order is saved for your account, so other devices see it too, and Settings > Chat can reset it.

**Where:** Drag a session row, or use its ... menu, then Move.<br>
**Built from:** core patches [`0102`](../../patches/0102-ae-patch-Group-sidebar-sessions-by-triage-status-and.patch), [`0105`](../../patches/0105-ae-patch-Reorder-sessions-by-drag-in-any-Ordering-sw.patch), [`0126`](../../patches/0126-ae-patch-Wait-out-dnd-kit-s-click-blocker-after-each.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Bulk select in a narrow sidebar

<p align="center"><img src="../media/sidebar-bulk-select.jpg" alt="Bulk select in a narrow sidebar"></p>

Select puts a checkbox on every row and a bar with the count and its actions, such as archive, move to a project and delete. In a narrow sidebar the bar keeps its icons inside the edge and shows a bare count.

**Where:** Select sessions on the Projects or Sessions header.<br>
**Built from:** core patch [`0103`](../../patches/0103-ae-patch-Keep-the-bulk-select-bar-inside-a-narrow-si.patch)

## Create a project from Add to project

<p align="center"><img src="../media/project-create-row.jpg" alt="Create a project from Add to project"></p>

The Add to project lists end in a Create project row. Picking it turns the row into its own name box, and Enter files the session into the new project; a name that matches an existing project, in any case, files into that one.

**Where:** Add to project in a session's menu, its right-click menu, or the chat header's project tag.<br>
**Built from:** core patch [`0176`](../../patches/0176-ae-patch-Add-a-Create-project-row-at-the-foot-of-the.patch)

## Archiving a session archives its side chats

A side chat is a fork you open from a session; the list hides it and it shows as a tab beside its session. Archiving the session now archives its side chats too (nested ones included), and each one's runner is stopped after the same Undo window as the session's. Undo on the session restores exactly the side chats that archive took; one you archived by hand stays archived. Each side chat archived this way carries the `ae.side_chat.archived_with` label while it is archived, naming the session. Before this, a side chat of an archived session kept running unseen and still counted as a working slot; the capacity route and the slot cap now also leave out any side chat whose session is archived or gone.

**Where:** Archive on a session row, or Undo in the pill that follows.<br>
**Built from:** core patches [`0387`](../../patches/0387-ae-patch-Archiving-a-session-archives-its-side-chats.patch), [`0388`](../../patches/0388-ae-patch-Fix-the-review-findings-on-0387-side-chat-a.patch), [`0389`](../../patches/0389-ae-patch-Side-chats-a-failed-write-mid-cascade-still.patch), [`0390`](../../patches/0390-ae-patch-Fix-the-review-findings-on-0389-prune-on-a-.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

---

Previous: [Session Dashboard](session-dashboard.md) &middot; Next: [Split view](split-view.md)
