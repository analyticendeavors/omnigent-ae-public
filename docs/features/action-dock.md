# Action dock

<sub>Inside a session &middot; [All features](README.md)</sub>

Stock Omnigent shows each question and pull request where it landed in the chat, so what waits on you scrolls away as the session goes on. The fork gathers it into the action dock: one strip inside the composer's workspace bar that leads with the most urgent item and opens to a list of everything waiting in this chat.

## One strip in the composer bar

<p align="center"><img src="../media/dock-overview.webp" alt="One strip in the composer bar"></p>

Collapsed, the dock is one line after the folder and pull request chips: the most urgent item with its button, then a tinted badge for each other kind (a question, a usage limit, pull requests to merge, drafts, pull requests not ready). Nothing waiting draws nothing. The picture shows a chat that also has a progress record, so its card has a second row ([One card, two trays](#one-card-two-trays)). A draft is left out while its chat is at work (running, or parked on its helpers), since marking it ready is then the chat's own next step; it comes back when the chat stops, and one with conflicts stays for its Fix conflicts (2026-12-23, patch [`0851`](../../patches/0851-ae-patch-Keep-a-look-card-quiet-until-Merge-can-be-p.patch)).

**Where:** The composer's workspace bar in any chat.<br>
**Built from:** core patches [`0137`](../../patches/0137-ae-patch-Add-an-action-dock-above-the-composer-for-q.patch), [`0141`](../../patches/0141-ae-patch-Put-the-action-dock-inside-the-composer-s-w.patch), [`0851`](../../patches/0851-ae-patch-Keep-a-look-card-quiet-until-Merge-can-be-p.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## The opened list

<p align="center"><img src="../media/dock-open.jpg" alt="The opened list"></p>

The caret at the end of the strip opens every waiting item as a tray above the bar: questions first, then a usage limit, pull requests ready to merge, drafts and the rest, oldest first within each kind. A badge opens the list at its kind, and Escape closes it. While the tray is open, a chat scrolled to the bottom lifts above it, so the last lines stay in view.

**Where:** The caret at the end of the strip, or any badge.<br>
**Built from:** core patches [`0137`](../../patches/0137-ae-patch-Add-an-action-dock-above-the-composer-for-q.patch), [`0141`](../../patches/0141-ae-patch-Put-the-action-dock-inside-the-composer-s-w.patch), [`0159`](../../patches/0159-ae-patch-Lift-the-chat-above-the-open-action-dock-tr.patch)

## One card, two trays

<p align="center"><img src="../media/dock-progress.webp" alt="The progress line on the first row of the card, the pull requests on the second"></p>

A chat with a [progress record](session-dashboard.md#a-chats-progress-with-a-measured-finish-time) has the progress line and the waiting items in one card: the progress line is the first row, and what waits on you is the second. Each row opens its own tray, so pressing Merge never drops the whole timeline over the chat.

- **The progress line** opens your questions and the timeline. With questions open, the timeline is folded to one line under them, and Show opens it.
- **The second row's caret or a badge** opens the list of waiting items. **Merge** on the closed strip opens only its confirm step.
- **The tray fits its content.** It takes at most 45% of the window on a desktop, never covers the chat's header, and scrolls up and down only. The message box and the end of the chat stay in view.
- **On a phone the open progress pane takes the whole chat** below its header. The message box is hidden until you press Close, and what you had typed is kept. Panes of a split view keep the desktop tray.
- **It closes by itself** when the last thing it lists has left the chat. Escape closes it and puts the focus back on what opened it.

A chat with no progress record gets the same card while something of its own waits on you, without the timeline. With nothing of its own waiting, it keeps the one-line strip.

**Where:** Above the message box, in a chat with a progress record or something waiting on you.<br>
**Built from:** core patches [`0507`](../../patches/0507-ae-patch-Fold-the-progress-row-into-the-action-bar-a.patch), [`0508`](../../patches/0508-ae-patch-Fix-the-review-findings-on-the-one-card-pro.patch), [`0512`](../../patches/0512-ae-patch-Keep-the-tray-inside-the-window-name-the-pr.patch), [`0515`](../../patches/0515-ae-patch-Open-the-merge-step-and-the-timeline-in-sep.patch), [`0517`](../../patches/0517-ae-patch-Match-the-mockup-s-confirm-tray-and-pressed.patch), [`0518`](../../patches/0518-ae-patch-Fix-the-tray-review-findings-keep-chats-wit.patch), [`0519`](../../patches/0519-ae-patch-Keep-the-action-dock-s-buttons-from-submitt.patch), [`0532`](../../patches/0532-ae-patch-Size-the-progress-track-s-dot-and-bar-limit.patch), [`0636`](../../patches/0636-ae-patch-Scroll-the-timeline-up-and-down-only-with-a.patch), [`0637`](../../patches/0637-ae-patch-Fix-the-review-findings-on-the-timeline-scr.patch), [`0658`](../../patches/0658-ae-patch-On-a-phone-the-open-progress-pane-fills-the.patch), [`0659`](../../patches/0659-ae-patch-Keep-split-panes-on-the-desktop-tray-re-mea.patch), [`0706`](../../patches/0706-ae-patch-Close-the-dock-s-tray-the-timeline-included.patch), [`0712`](../../patches/0712-ae-patch-Close-the-tray-only-when-the-last-thing-it-.patch), [`0724`](../../patches/0724-ae-patch-Keep-the-pills-200-px-leading-when-no-progr.patch), [`0732`](../../patches/0732-ae-patch-Keep-the-phone-dock-clear-of-the-chat-heade.patch), [`0733`](../../patches/0733-ae-patch-Keep-the-tray-s-minimum-height-from-reachin.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Your questions first, answered in place

<p align="center"><img src="../media/dock-question-pictures.jpg" alt="A question card in the open pane with a picture on each of its two choices, the first marked Recommended"></p>

The open pane starts with what this chat needs from you: the newest question as a full card, the others as rows, then the steps only you can do. You answer without scrolling back to the message that asked.

- **Choices as tiles.** Each choice is a tile with a line on what it does. Only the choice the agent recommends is filled, with a Recommended badge.
- **A picture per choice.** When a question comes with one picture for each choice, the picture sits on its tile. Tap it for full size, with previous, next and a Pick button.
- **Explain more** opens the reasoning the agent already wrote, or asks the chat for it.
- **Every kind of item has its own buttons.** A vote card opens its page and takes the vote line. A desktop card shows its prompt with Copy prompt and takes the results you paste. An item you do not want has an × that asks why.
- **Helpers ask here too.** A question from a chat this one started shows under that chat's name. A permission request from a helper offers Open chat and no Allow button, because the row cannot show the command it would approve.

**One count everywhere.** The strip, the pane, the sidebar and the master chat all take their number from one list on the server, so "2 on you" means the same two things on the desktop and the phone. A pop-up counts once, and a step whose question you already answered does not come back as a row of its own.

**Where:** The open pane above the message box, in any chat with a question open.<br>
**Built from:** core patches [`0654`](../../patches/0654-ae-patch-Keep-a-question-card-s-outcome-by-card-id-a.patch), [`0655`](../../patches/0655-ae-patch-Open-a-chat-s-progress-pane-on-its-own-ques.patch), [`0656`](../../patches/0656-ae-patch-Keep-a-chat-s-pane-and-tray-open-on-a-card-.patch), [`0657`](../../patches/0657-ae-patch-Release-a-chat-s-held-question-card-when-it.patch), [`0661`](../../patches/0661-ae-patch-Show-what-each-choice-does-add-Explain-more.patch), [`0662`](../../patches/0662-ae-patch-Queue-an-inbox-or-card-action-as-a-chat-lin.patch), [`0663`](../../patches/0663-ae-patch-Keep-a-retry-s-hold-past-an-earlier-send-s-.patch), [`0666`](../../patches/0666-ae-patch-Put-this-chat-s-questions-and-steps-in-one-.patch), [`0667`](../../patches/0667-ae-patch-Show-every-destructive-part-of-a-chain-make.patch), [`0668`](../../patches/0668-ae-patch-Open-the-Needs-response-marker-s-tooltip-on.patch), [`0700`](../../patches/0700-ae-patch-Read-every-waiting-count-from-the-server-s-.patch), [`0701`](../../patches/0701-ae-patch-Show-a-helper-s-pop-up-and-a-stuck-chat-fro.patch), [`0709`](../../patches/0709-ae-patch-Offer-Open-chat-never-Allow-or-Deny-on-a-he.patch), [`0711`](../../patches/0711-ae-patch-Count-a-chat-s-pop-up-once-on-every-surface.patch), [`0731`](../../patches/0731-ae-patch-Keep-a-step-hidden-while-its-card-s-answer-.patch), [`0753`](../../patches/0753-ae-patch-Read-the-progress-view-again-when-a-card-le.patch), [`0754`](../../patches/0754-ae-patch-Compare-healthy-waiting-lists-only-and-reus.patch), [`0755`](../../patches/0755-ae-patch-Make-the-read-after-a-card-leaves-a-fresh-o.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Queued answers, with Undo

<p align="center"><img src="../media/dock-queued.jpg" alt="The line saying one answer sends when the chat is free, with Show and Undo"></p>

Answer while the chat is busy and nothing is lost: the server records your answer at once and sends it when the chat can read it. Until then the dock says so in one line, with **Show** to list the waiting answers and **Undo** to take one back.

Several answers go to the chat as one message, so three answers cost one turn. The line shows the same on every device, and a closed tab loses nothing. An answer the server refuses comes back: the card opens again, or the words you typed return to the message box. A cleared item offers Undo for a few seconds, and closing the list in that time clears it for good.

**Where:** The line in the action dock after you answer, dismiss or mark a step done while the chat works.<br>
**Built from:** core patches [`0702`](../../patches/0702-ae-patch-Keep-a-queued-row-s-Edit-Send-now-and-Remov.patch), [`0704`](../../patches/0704-ae-patch-Record-Answer-Dismiss-and-Done-on-the-serve.patch), [`0707`](../../patches/0707-ae-patch-Give-the-queued-line-its-own-row-at-the-top.patch), [`0708`](../../patches/0708-ae-patch-Keep-the-held-answers-Undo-beside-the-track.patch), [`0710`](../../patches/0710-ae-patch-Show-a-card-answered-by-a-line-too-long-for.patch), [`0713`](../../patches/0713-ae-patch-Keep-a-step-the-owner-marked-done-or-droppe.patch), [`0714`](../../patches/0714-ae-patch-Post-a-clear-still-waiting-on-Undo-when-the.patch), [`0715`](../../patches/0715-ae-patch-Post-an-act-once-on-a-double-click-and-take.patch), [`0717`](../../patches/0717-ae-patch-Put-an-answer-typed-in-the-message-box-back.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## A waiting question

<p align="center"><img src="../media/dock-questions.webp" alt="A waiting question opens in full, with one button per choice"></p>

When an agent asks a question and you have scrolled away from its card, the question leads the strip with Jump to it, which scrolls the chat to the card. While the card is on screen the line steps aside, so the question never shows twice. A question card opens in the list itself, as pictured, with a small Jump link to its place in the chat.

In a long chat the old smooth scroll stopped short of the card, so it took several presses to arrive (a real chat moved about 10,000 of 650,000 px per press). Since 2026-12-06 (patch [`0625`](../../patches/0625-ae-patch-Land-the-action-dock-s-Jump-to-it-on-the-qu.patch)) Jump to it scrolls at once and keeps the card in view for up to 2 seconds while the rows above it finish loading; scrolling or pressing anything ends that hold.

**Where:** The strip, whenever an agent's question is off screen.<br>
**Built from:** core patches [`0137`](../../patches/0137-ae-patch-Add-an-action-dock-above-the-composer-for-q.patch), [`0144`](../../patches/0144-ae-patch-Keep-merges-and-deploys-in-the-action-dock-.patch)

## A chat paused on a pop-up

When a pop-up in this chat holds it until you answer, the strip shows a filled pink "N paused" pill before the amber "N on you" pill. On a narrow track, such as a phone's (131 to 155 px), the two pills become one pink pill with a pause icon and the total, "3 on you", the same number the sidebar shows (2026-12-13, patch [`0723`](../../patches/0723-ae-patch-Join-the-paused-and-on-you-pills-into-one-p.patch)); with a pop-up open the blocks also give way to the thin line under 270 px, so neither pill is cut off. Opened, the Waiting on you list starts with a pink band, "Paused until you answer", holding each pop-up's own card with its buttons, so you answer it there without closing the list (2026-12-16, patch [`0765`](../../patches/0765-ae-patch-Answer-a-pause-prompt-in-the-open-list-and-.patch)); answering it there answers the card in the chat too, and a Codex question shows as one line with a Jump to it link; the cards the chat keeps working past follow under "Waiting on you, chat keeps working".

**Where:** The strip and opened list above the composer, in a chat with a pending pop-up. The band shows with or without question cards, and stays while the pop-up waits.<br>
**Built from:** core patches [`0677`](../../patches/0677-ae-patch-Tell-a-paused-chat-from-one-with-questions-.patch), [`0679`](../../patches/0679-ae-patch-Show-the-paused-band-for-a-pop-up-without-c.patch)

## Questions from handoff chats

A chat that opened a handoff chat gave no sign that the handoff chat was waiting on you; you had to find it in the sidebar or the master chat. Since 2026-12-21 the opened list has a "Handed off · N questions" band under the chat's own waits and the folded Timeline line, and the strip has a grey "N handed off" pill. Each question is the same card its own chat shows, named for that chat, with its choices, reply box, Explain more and Jump, and you answer it there. A pop-up in a handoff chat shows as a row with Open chat ›, because what it would run shows only in its own chat.

The band and the pill are grey, not amber, because a handoff chat is its own work: its questions do not count in this chat's "on you", its finish line or its sidebar marker. The band lists question cards (decide, vote, run, task and look) and pop-ups, never merges, conflicts, steps or stopped chats, and a handoff chat's own helpers ask in that chat's dock. The list stays open while the band has a question or a reply you are typing, and an answer given there shows the usual "answered" line with Undo, which never takes back anything else you did in the handoff chat. Answering the last question in the band closes the list; when it is answered in its own chat instead, the list stays open, so a timeline you are reading does not close. On a narrow track the grey pill goes first; when it is the only pill it stays, so a phone shows it. An archived handoff chat is left out, and the master chat has no band because it already lists every chat's waits.

**Where:** The strip and opened list above the composer, in a chat that opened a handoff chat with an open question.<br>
**Built from:** core patches [`0820`](../../patches/0820-ae-patch-Show-handoff-chats-open-questions-in-the-op.patch), [`0821`](../../patches/0821-ae-patch-Fix-the-review-findings-on-the-handoff-chat.patch), [`0881`](../../patches/0881-ae-patch-Keep-typing-quick-as-a-chat-s-request-cache.patch)

## Merge conflicts and Fix conflicts

A pull request whose branch conflicts with its base shows the conflict in red wherever it is drawn: a "conflicts" word on the strip's pull request line, "Merge conflicts with its base" on a merge wait, and a red CONFLICT item in the opened list with the server's sentence naming the pull request. As soon as the conflict is seen, busy chat or not (2026-12-23, patch [`0848`](../../patches/0848-ae-patch-Take-an-answered-question-off-the-screen-at.patch); it used to wait for an idle chat and 10 minutes), a Fix conflicts button asks the chat that owns the branch to merge its base and push. Presses for the same chat within 5 seconds of each other, or while that chat is busy, go to it as one message, so several pull requests cost one turn; the button reads "Sending" until the message goes, or "Not sent" when it waits for Retry (2026-12-23, patches [`0855`](../../patches/0855-ae-patch-Send-Fix-conflicts-presses-as-one-message.patch) and [`0856`](../../patches/0856-ae-patch-Fix-the-review-findings-on-joined-Fix-press.patch)). After that it reads "Sent to" the chat with the time, or only "Sent 4:24 PM" in that chat itself, everywhere the conflict is drawn at once, and the conflict is the chat's, not the owner's: it leaves Your move and every count, and the Timeline lists it as "PR #954 conflict: fix sent 4:24 PM to" the chat, "working" or "idle, waiting for its push". If the conflict still stands at the same head 30 minutes later, it is the owner's again with "Fix sent 4:24 PM did not clear it" and Ask again (2026-12-17); the server's own refusal (busy, not allowed, too soon, or no longer conflicting) shows as a message. For its first 10 minutes, and while its chat works, a conflict is listed but not counted, since the chat has first turn at it. A conflict item has no × because it is not a card: it leaves when the conflict does. The Sent note never runs over its neighbours: a long chat name is cut, with the whole of it in the tooltip, and on a phone the one-line row says only "Sent" and the time, or "Sent" alone beside a badge on a narrow screen (2026-12-23, patch [`0858`](../../patches/0858-ae-patch-Keep-the-Sent-note-of-a-Fix-inside-its-row.patch)).

A conflict row in the chat's own pane counts in both the pane heading and the track's "on you", with or without a plan, and has no Open chat there.

**Where:** The strip, the opened list and the merge wait, for a pull request with a conflict. The button needs the server's `can_fix`.<br>
**Built from:** core patches [`0691`](../../patches/0691-ae-patch-Read-conflicts-and-replaced-cards-from-the-.patch), [`0692`](../../patches/0692-ae-patch-Group-the-master-inbox-by-chat-fill-the-mai.patch), [`0693`](../../patches/0693-ae-patch-Keep-answered-cards-hidden-through-reloads-.patch), [`0787`](../../patches/0787-ae-patch-Show-a-sent-conflict-fix-as-the-chat-s-unti.patch), [`0855`](../../patches/0855-ae-patch-Send-Fix-conflicts-presses-as-one-message.patch), [`0856`](../../patches/0856-ae-patch-Fix-the-review-findings-on-joined-Fix-press.patch), [`0857`](../../patches/0857-ae-patch-Keep-a-waiting-Fix-line-at-Sending.patch), [`0858`](../../patches/0858-ae-patch-Keep-the-Sent-note-of-a-Fix-inside-its-row.patch), [`0859`](../../patches/0859-ae-patch-Fix-the-review-findings-on-the-Sent-note.patch), [`0860`](../../patches/0860-ae-patch-Show-keyboard-focus-on-the-Sent-note.patch)

## A stopped chat, one row each

A chat that stopped (a helper whose model call failed, a runner that went away) shows in Your move as one row: a red dot, the chat's title on one line, the short cause in red ("model service error", "lost its runner", "ran out of context"), the time it stopped, then Retry, Fix it, Open › and ×. Below 560 px the row stacks: the title and the time, the cause, then the buttons at phone size.

- **Retry** is offered for the same errors as the chat's own error banner, and does what it would: a model service error, a rate limit or a dropped connection continues the turn in place ("Please continue from where you left off."), and a lost runner or a terminal that failed reconnects or relaunches the chat's runner. Retry first reads the chat: when it is no longer stopped (resumed in another tab, retried by its lead, archived, or asking something), nothing is posted, a short note says so and the list is read again. After a retry the row reads "Retry sent" with the time, keeping Open › and ×, and Fix it stays greyed once queued. Both hold for that chat until its stopped item leaves the list (it recovered or was dismissed) or for 90 seconds, so a chat that stops again later offers Retry and Fix it again. Any other error (ran out of context, hit its budget, an error with no known cause) has no Retry, and Fix it is the main button.
- **Fix it** queues one line in the chat you are looking at: the stopped chat's link `/c/<id>` and its cause as one of the server's fixed phrases, asking it to open the chat, find the root cause and fix it. The line never carries the stopped chat's title, because a chat can rename itself and the line is sent as you. It waits in that chat's queue like any other.
- **Open ›** opens the stopped chat; **×** dismisses it, as Dismiss did, until it stops again.

The server sends each stopped item's error `code` and its bare `reason` phrase beside the old `text` ("title: reason"), so the page no longer splits the text; the error's own message stays withheld. A 5xx from the model service now reads "model service error" instead of "stopped with an error". The row falls back to the text from an older server (2026-12-14).

A Codex chat that stopped on a model error or a rate limit offers the same Retry, in its banner and in this row, and on a stopped chat's own row Retry also covers a plain "stopped with an error" and continues the turn. Dismiss clears the row on the server, so it leaves every device, until that chat stops again.

**Where:** Your move in the opened list of a lead or any chat whose helpers stopped.<br>
**Built from:** core patches [`0705`](../../patches/0705-ae-patch-Give-a-stopped-chat-s-row-Open-chat-and-Dis.patch), [`0749`](../../patches/0749-ae-patch-Show-a-stopped-chat-in-Your-move-as-one-row.patch), [`0750`](../../patches/0750-ae-patch-Fix-the-review-findings-on-0749-a-safe-Fix-.patch), [`0751`](../../patches/0751-ae-patch-Hold-a-stopped-row-s-Retry-sent-and-Fix-it-.patch), [`0756`](../../patches/0756-ae-patch-Offer-Retry-for-a-Codex-turn-error-in-the-b.patch) and [`0760`](../../patches/0760-ae-patch-Stopped-row-classify-the-rate_limit-fallbac.patch); [`your_move.py`](../../packages/ae_omni_policies/src/ae_omni_policies/your_move.py) (`STOPPED_REASONS`), [`router.py`](../../packages/ae_omni_policies/src/ae_omni_policies/router.py) (`_stopped_items`)

## An answered card clears at once

A card answered from the opened list, or by typing exactly one of its choices into the composer, leaves the list the moment you answer, instead of when the chat next reads it. The server records the answer, so the card is gone in every tab and on every device, and a reload does not bring it back; see [Queued answers, with Undo](#queued-answers-with-undo). Composer text that matches a choice of more than one open card, or none, is sent as a plain message.

A card the agent closes itself (`close_card`) leaves the list when the close lands in the open chat. If you answered it before the close, your answer still goes out. A press that still reaches an answered or closed question does not bring the card back: the message says it was already answered or closed, and **Send it as a message** posts your answer as a normal chat line. **Undo** beside "N answered" opens the question again at once; when it is too late, the message says whether the answer was sent or is being sent now (2026-12-16, patch [`0766`](../../patches/0766-ae-patch-Let-a-settled-question-go-and-clear-Undo-at.patch)).

An answer too long for the server's queue goes as a chat line instead, and the card reads as queued everywhere until that line is sent or removed. A step linked to an answered card leaves the "on you" count with it. When the answer reaches the chat, the progress view is read again at once, so the step it settled does not come back as a task row until the next timer read.

**Where:** The opened list and the composer, in any chat with open cards.<br>
**Built from:** core patches [`0691`](../../patches/0691-ae-patch-Read-conflicts-and-replaced-cards-from-the-.patch), [`0692`](../../patches/0692-ae-patch-Group-the-master-inbox-by-chat-fill-the-mai.patch), [`0693`](../../patches/0693-ae-patch-Keep-answered-cards-hidden-through-reloads-.patch)

## A press on a look card

<p align="center"><img src="../media/dock-look-card.jpg" alt="A look card with its picture, the Looks good, merge for me button and the pull request it belongs to"></p>

A press on a look card for a pull request ("Looks good, merge for me", "Approve only", Take it back) could look dead: the card is drawn again whenever the list refreshes, and the press and its refusal went with the old one. Since 2026-12-21 they are kept per card. While the server has not answered, the card says "Sending your yes...", "Saving your approval..." or "Taking your yes back...", and the buttons wait. The list scrolls to that line when you press, and to the answer when it comes, so neither hides behind the reply row on a phone. A refusal's sentence stays in red until the next answer, a new commit, or the end of its cause (a draft marked ready, a closed pull request opened again), and it never shows on another commit or another pull request. After a minute with no answer the card says the press may or may not have been saved. When the card is not on screen, the refusal shows in a toast.

A draft, closed or merged pull request cannot take a yes, so "Looks good, merge for me" is off there and the line below says what to do; "Approve only" still works. A failed read of the pull request leaves the button on, because the server checks again. A look recorded earlier reads "Approved", and pressing it closes the card. A refusal is kept in the page, so a full reload clears it.

A Merge the server refuses can close its own confirm, because the pull request is no longer ready. The reason and the next step then show in a toast that stays until you close it, such as "#42 was not merged. CI is still running: 8 of 12 checks passed, 4 to go. Press Merge again when they finish." The same toast comes when you close the confirm before the answer. A confirm that stays open shows the reason itself.

**A card that is not ready yet is quiet (2026-12-23).** A look card that needs your own Merge press is one line under the others while its pull request cannot merge yet, and is not counted as on you. A card with "Looks good, merge for me" shows in full at once, because that press works before the checks pass; on a draft every card stays quiet. When a quiet card turns ready it opens as a full card and notifies you once, also when the page is hidden. A reply you had started to type stays through the change.

**Where:** A look card bound to a pull request, in the opened list, the chat's waiting pane and the master chat, and the Merge confirm in the dock.<br>
**Built from:** core patches [`0825`](../../patches/0825-ae-patch-Keep-a-look-card-s-press-and-its-refusal-in.patch), [`0826`](../../patches/0826-ae-patch-Tie-a-look-card-s-kept-answer-to-one-pull-r.patch), [`0827`](../../patches/0827-ae-patch-Read-a-refused-yes-s-pull-request-afresh-an.patch), [`0852`](../../patches/0852-ae-patch-Fix-the-review-findings-on-quiet-look-cards.patch), [`0853`](../../patches/0853-ae-patch-Tell-a-hidden-page-when-a-look-card-turns-r.patch) and [`0854`](../../patches/0854-ae-patch-Tell-of-a-look-card-that-turns-ready-in-a-l.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Replaced an older question

When an agent asks a question that replaces one it asked before, the new card says "Replaced an older question" with an Undo link. Undo brings the older card back (`POST /v1/ae/cards/{id}/restore`) and tells the agent you restored it; a failed restore shows a message.

**Where:** A question card that replaced an older one, for as long as the server lists the replaced card.<br>
**Built from:** core patches [`0691`](../../patches/0691-ae-patch-Read-conflicts-and-replaced-cards-from-the-.patch), [`0692`](../../patches/0692-ae-patch-Group-the-master-inbox-by-chat-fill-the-mai.patch), [`0693`](../../patches/0693-ae-patch-Keep-answered-cards-hidden-through-reloads-.patch)

## Buttons, Explain more and one-line rows

Every card draws its main action filled (Open page, Copy prompt, Send, Done, the recommended choice) and the rest outlined, so a secondary button has a visible edge in both themes. On a phone Explain more is a round "?" beside the kind label, with a 44 px tap area; wider panes keep the words at the end of the choice row, and Jump sits beside the reply box at every width. A step or task with nothing to choose is one line from a 600 px pane (label, title, buttons, time, × and Jump), wrapping to two lines below that; on a phone the time drops the word "since" so × and Jump stay on the button line. On a phone the pinned card band is opaque, so the chat no longer shows through it.

A question card's reply box takes pasted files: Ctrl+V of a screenshot, a CSV or any file the chat composer accepts attaches it under the box as the composer's chips, and a file the composer would refuse shows the same red line instead. Send, Enter, a choice tile or Done sends the files with the answer, and files alone send "see the attached file(s)". An answer with files goes into the chat's queue as its line, because the card answer route carries text only; once the line and its files send, the answer is recorded on the card, so every kind of card settles. A paste of a picture with text keeps the text in the box, and an answer over several lines puts its card marker on a line of its own. Each card keeps its files while another card is open, and a card answered elsewhere stays open under them until Dismiss (2026-12-14, patches [`0746`](../../patches/0746-ae-patch-Question-card-reply-takes-pasted-files-and-.patch), [`0747`](../../patches/0747-ae-patch-Fix-the-review-findings-on-0746-settle-ever.patch) and [`0748`](../../patches/0748-ae-patch-Fix-the-review-finding-on-0747-a-card-whose.patch)). If the answer's send fails, the card reads "Not sent, in your queue (Retry)" until the queued line is retried or deleted; deleting it opens the card again.

The dock's merge confirm sits on the card background every other card has, and the Recommended badge on a filled tile is an opaque pink chip that reads on every bundled palette.

**Where:** The opened list and question cards in every chat.<br>
**Built from:** core patches [`0691`](../../patches/0691-ae-patch-Read-conflicts-and-replaced-cards-from-the-.patch), [`0692`](../../patches/0692-ae-patch-Group-the-master-inbox-by-chat-fill-the-mai.patch), [`0693`](../../patches/0693-ae-patch-Keep-answered-cards-hidden-through-reloads-.patch)

## Questions from sessions this chat started

<p align="center"><img src="../media/dock-helper-question.webp" alt="A helper session's question in the dock, under that session's name"></p>

A lead that starts other sessions used to leave their questions and tool permission prompts in the child chats. They now show in the lead's dock, ranked right after its own questions: the bar reads the child's title and the question ("Lockfile audit: lockfile asks: Rewrite package-lock.json for the 14 bumped packages?"), or "2 child prompts" when another kind leads. Open the list and each prompt appears as its real card, with its own buttons, the child's title and an Open chat link. A question card from a child, as pictured, has the child's title and a Jump link instead. The answer goes to the child, not to the lead, and the card leaves the dock once it is answered. These prompts never appear in the lead's transcript, and they do not lock the lead's composer. Two switches in Settings > General > Sessions control this: "Child prompts in this chat" (on by default) shows them, and "Lead relays answers to child questions" (on by default) lets the lead pass your answer to a child's question with its `answer_child_question` tool. That tool refuses tool permissions, plan approvals, commands and MCP prompts, which stay yours to answer in the dock. A question from an MCP server (a Power BI model asking you to confirm a change, for one) now reaches the chat the same way, as a form with the server's own choices, instead of only the terminal. When you answer a child's prompt in the dock while the lead is idle, the lead gets one line in its chat naming the child and the choice you picked, so it carries on without you typing "continue". A lead that is mid-turn gets the line when its turn ends within 30 seconds, and none after that.

**Where:** The strip and its list in the lead's chat; Settings > General > Sessions.<br>
**Built from:** core patches [`0210`](../../patches/0210-ae-patch-Show-a-session-s-questions-and-prompts-in-i.patch), [`0211`](../../patches/0211-ae-patch-Park-an-MCP-server-s-own-question-as-a-pend.patch), [`0218`](../../patches/0218-ae-patch-Tell-registered-observers-when-the-server-a.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Compact a big chat

A chat that grows past 300,000 tokens of context re-reads all of it on every turn, and a chat on a 1M-context model does not compact before about 1M. The token audit of 2026-10-29 found eight leads past 300k (one at 863k) and put lead chats at 28% of the box's Claude spend. So a top-level Claude chat you opened (no parent, not a fork or side chat, with or without children, and working or blocked: a chat in review, parked or a reference is left alone) shows a card once its context passes the size in Settings > General > Sessions > "Suggest compacting at" (thousands of tokens, 300 by default, the switch turns it off). The card sits in the dock above the composer and says "370k tokens. Full context processed each reply."; the rail's Context section shows it on one line ("370k tokens, re-read on every reply."), with the full sentence in its tooltip. Nothing is posted into the chat. Compact asks twice ("Compact now?", or "Queue compact?" while the chat is running) and then hands the plan to the server, which waits for a real turn end instead of firing on the spot. The safe point is the end of a turn as Claude Code's Stop hook reports it (not two quiet seconds, which a long silent think looks like), with no message queued ahead of it. A background shell that is still running, such as a CI wait or a watcher, does not hold it back. The chat then gets one normal turn asking it to save anything worth keeping to memory or a handoff note and to start its reply with "ready" on its own line, or with "ready, resume" if work is still running (helpers, builders, open steps); when that turn ends, `/compact` goes out. Only the first line of the reply counts, so a status paragraph after it is fine, and so is a short note after a colon ("ready, resume: 2 jobs"), while a reply that only quotes the phrase inside a sentence does not count. After "ready, resume" the server posts one note once the compact finishes, telling the chat to carry on with the work that was in flight. The server learns that a turn has started from Claude Code's prompt hook, so a turn under way is never mistaken for a quiet chat. The button reads "Cancel compact" while it is queued and "Saving notes... Cancel" during that turn. The plan lives on the server (`/data/ae-compact-queue.json`), so it survives leaving the chat, a reload and closing the tab, and a queued plan resumes after a deploy. A deploy during the save-notes turn ends the plan with a note to click Compact again. When no turn starts within 30 seconds of the save-notes request (a turn already under way keeps it waiting), the save-notes stage passes 15 minutes, or the save-notes turn fails or is interrupted, nothing is compacted and the next page that shows the chat says why in a note. A Stop (or Esc) followed within 5 seconds by a new message is you redirecting the chat, not cancelling: the Compact goes back to queued, waits for that turn to end, and asks for the notes again. Only Claude Code chats queue; any other chat gets a line under the button telling you to send `/compact` from the composer. `AE_COMPACT_QUEUE=0` turns the queue off. The Compact button in the rail's Context section works the same way. Once the compact goes out, the server also snoozes the card when the click came from the dock's Compact. Not now snoozes it alone, and a snoozed chat (even one that went to review and came back) waits for the context to grow another 100,000 tokens before the card returns. On a phone the token label shortens first and the strip leaves Not now out (the opened tray keeps it), so Compact always shows whole. The card goes away when the context falls back under the size. The server shows or clears the card from the chat's last context reading, and only trusts that reading when it is under 30 minutes old; the number on the card is the latest reading. The number on the card follows the chat's latest context reading, so it keeps up as the chat grows instead of showing the size it first crossed at. A new chat is never suggested; the `hand_off` tool and `POST /v1/ae/sessions/{id}/handoff` stay for when you ask for one.

**Where:** The strip above the composer and the rail's Context section; Settings > General > Sessions, "Suggest compacting at".<br>
**Built from:** core patches [`0246`](../../patches/0246-ae-patch-Add-the-Hand-off-at-setting-the-context-siz.patch), [`0250`](../../patches/0250-ae-patch-Show-a-Compact-card-above-the-composer-and-.patch), [`0260`](../../patches/0260-ae-patch-Keep-the-rail-s-compact-warning-on-one-line.patch), [`0263`](../../patches/0263-ae-patch-Stop-the-dock-s-Compact-card-clipping-its-b.patch), [`0268`](../../patches/0268-ae-patch-Queue-Compact-for-a-safe-point-and-have-the.patch), [`0270`](../../patches/0270-ae-patch-Judge-the-prepare-turn-by-blocks-it-added-n.patch), [`0271`](../../patches/0271-ae-patch-Anchor-the-queued-Compact-s-failure-check-o.patch), [`0279`](../../patches/0279-ae-patch-Let-a-queued-Compact-run-while-background-s.patch), [`0293`](../../patches/0293-ae-patch-Fix-the-review-findings-on-the-queued-Compa.patch), [`0281`](../../patches/0281-ae-patch-Fix-the-fix-check-findings-on-the-queued-Co.patch), [`0292`](../../patches/0292-ae-patch-Run-the-queued-Compact-on-the-server-judged.patch), [`0293`](../../patches/0293-ae-patch-Fix-the-review-findings-on-the-queued-Compa.patch), [`0307`](../../patches/0307-ae-patch-Compact-card-shows-the-chat-s-latest-contex.patch), [`0308`](../../patches/0308-ae-patch-Fix-the-review-findings-on-the-Compact-card.patch), [`0367`](../../patches/0367-ae-patch-Forward-the-claude-native-UserPromptSubmit-.patch), [`0376`](../../patches/0376-ae-patch-Put-the-context-size-first-in-the-compact-s.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies) (`compact_queue.py` for the queued Compact and its four `/compact` routes in `router.py`, `lead_handoff.py` for the sweep and the finishing steps, the routes `POST /v1/ae/sessions/{id}/handoff` and `/handoff/snooze` in `router.py`, the `hand_off` tool in `mcp.py`)

## One button per choice

<p align="center"><img src="../media/dock-child-choice.jpg" alt="One button per choice"></p>

A prompt that asks for one choice from a short list, such as an MCP server asking you to confirm a change, shows one button per answer instead of a dropdown and Submit. The buttons drop the words every answer shares at the end, so "Continue the operation" and "Decline the operation" read Continue and Decline, and the full wording stays in the tooltip. A Reject button still shows unless one of the choices already declines (a value or label starting with no, decline, cancel, deny or reject). When an answer is a long sentence, its button shows the words before the first colon, or the start cut at a whole word, and the full answer stays in the tooltip; two answers that would then read the same keep their full labels. A form with more fields, an optional field or more than four values keeps its usual controls.

**Where:** Any approval card or dock prompt that asks for a single required choice.<br>
**Built from:** core patches [`0213`](../../patches/0213-ae-patch-Show-a-single-choice-form-prompt-as-one-but.patch), [`0234`](../../patches/0234-ae-patch-Show-a-long-approval-answer-as-its-first-cl.patch), [`0235`](../../patches/0235-ae-patch-Keep-distinct-approval-answers-distinct-whe.patch)

## Usage gate

<p align="center"><img src="../media/dock-usage-gate.webp" alt="Usage gate"></p>

When the account a chat runs on reaches 90% of its 5-hour or weekly limit, the dock says so ("Backup is at 93% of its 5-hour limit, resets 11:58 AM") and offers New chat, plus Switch model where the chat has a model menu and, on a Claude chat, Switch account and Copy to another login. Switch account restarts this chat on another login and resumes it (a menu when there is more than one to pick; the next reply re-reads the conversation, which uses extra tokens), and Copy to another login forks the chat, history included, onto the login you pick. Switch account shows only when another login exists, and Copy to another login only when the chat can be forked as well. It never blocks sending. A dismissal holds for that account until the window resets.

**Where:** The strip and the opened list, in a Claude Code or Codex chat near a plan limit.<br>
**Built from:** core patches [`0142`](../../patches/0142-ae-patch-Show-a-usage-limit-item-in-the-action-dock-.patch), [`0209`](../../patches/0209-ae-patch-Switch-a-Claude-chat-s-login-in-place-and-k.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Every usage window on hover

<p align="center"><img src="../media/dock-limit-hover.webp" alt="Every usage window on hover"></p>

Hover the limit icon at the start of the usage gate's line, or tap it on a phone, and a card lists every window of that login: the 5-hour limit, the weekly limit for all models and each per-model weekly limit, each with a bar, its percentage and when it resets. The window that raised the warning is tagged limit. A window whose reset time has already passed is left out, so the card never shows an old reading. A second tap closes it.

**Where:** The limit icon on the usage gate's line in the action dock.<br>
**Built from:** core patches [`0221`](../../patches/0221-ae-patch-Show-every-usage-window-in-a-hover-card-on-.patch), [`0222`](../../patches/0222-ae-patch-Make-the-limit-hover-card-readable-by-scree.patch), [`0223`](../../patches/0223-ae-patch-Fix-the-lint-error-in-the-limit-hover-card-.patch)

## Every open pull request with its state

<p align="center"><img src="../media/dock-pr-states.webp" alt="Every open pull request with its state"></p>

Each open pull request the session tracks has a line with the same status word as its receipt in the chat: checks running with the passed count, a failed check, behind main, conflicts or changes requested. Lines stay in the dock wherever the chat is scrolled, even while the pull request's own receipt is on screen, so the dock always reads as what is pending now. The list is every pull request the session tracks, attached by hand or opened by the session, whether or not its link is still in the part of the chat the page has loaded.

**Where:** The opened list (the caret at the end of the strip).<br>
**Built from:** core patches [`0144`](../../patches/0144-ae-patch-Keep-merges-and-deploys-in-the-action-dock-.patch), [`0152`](../../patches/0152-ae-patch-Show-every-open-pull-request-in-the-action-.patch), [`0563`](../../patches/0563-ae-patch-List-every-pull-request-the-session-tracks-.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Update branch

<p align="center"><img src="../media/dock-update-branch.webp" alt="Update branch"></p>

A pull request that is behind its base gets Update branch on its line, which merges the base into the branch without leaving the chat. The dock and the receipt share the request, so both read Updating until GitHub reports the new head and the checks start over.

**Where:** A behind line in the opened list.<br>
**Built from:** core patch [`0152`](../../patches/0152-ae-patch-Show-every-open-pull-request-in-the-action-.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Drafts with Mark ready

<p align="center"><img src="../media/dock-mark-ready.webp" alt="Drafts with Mark ready"></p>

An open draft gets a line with its checks and Mark ready, which marks it ready for review without merging it. Once GitHub calls it clean, the line turns into a Merge line.

**Where:** A draft line in the strip or the opened list.<br>
**Built from:** core patch [`0149`](../../patches/0149-ae-patch-Show-draft-pull-requests-in-the-action-dock.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Hover preview

<p align="center"><img src="../media/dock-hover-preview.webp" alt="Hover preview"></p>

Resting the pointer on a pull request number in the dock shows a preview: its state, repository, title, author, size and checks. It opens above the bar so it never covers the text box, and it reads data the dock already holds, so it appears with no extra request.

**Where:** Any `#n` in the strip or the opened list.<br>
**Built from:** core patches [`0145`](../../patches/0145-ae-patch-Preview-a-pull-request-on-hover-over-its-nu.patch), [`0147`](../../patches/0147-ae-patch-Open-the-action-dock-s-pull-request-preview.patch)

## Merge from the dock

<p align="center"><img src="../media/dock-merge.webp" alt="Merge from the dock"></p>

A pull request that is ready gets Merge. It asks once, inside the dock: the method the server recommends, preselected with the reason, the other method one click away, and a button that names the method and the base ("Squash into main"). The list grows while the confirm is open so it always shows whole. After the merge the line leaves and the receipt in the chat records it.

**Where:** A ready line in the strip or the opened list.<br>
**Built from:** core patches [`0137`](../../patches/0137-ae-patch-Add-an-action-dock-above-the-composer-for-q.patch), [`0138`](../../patches/0138-ae-patch-Lift-the-action-dock-list-s-height-cap-whil.patch), [`0141`](../../patches/0141-ae-patch-Put-the-action-dock-inside-the-composer-s-w.patch), [`0144`](../../patches/0144-ae-patch-Keep-merges-and-deploys-in-the-action-dock-.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## The confirm, shown whole

<p align="center"><img src="../media/dock-merge-confirm.jpg" alt="The confirm, shown whole"></p>

The confirm step sits in the pull request's own line and scrolls into view, with the recommended method, the reason, Cancel and the merge button all visible at once. Escape or Cancel closes it without merging.

When the repository allows one merge method, the confirm is one row: why Merge is ready on the left, Cancel and Merge on the right. A narrow pane stacks them.

**Where:** Merge on any ready line.<br>
**Built from:** core patches [`0138`](../../patches/0138-ae-patch-Lift-the-action-dock-list-s-height-cap-whil.patch), [`0141`](../../patches/0141-ae-patch-Put-the-action-dock-inside-the-composer-s-w.patch), [`0647`](../../patches/0647-ae-patch-Put-the-merge-confirm-s-reason-and-buttons-.patch)

## Deploy tracking

For the repository the server deploys from, a merge stays in the dock until it runs: the line reads how long ago it merged and what the deploy waits on (busy sessions, or a hold set in the Admin Center), then shows a green "live in" chip with the release for a minute. Pull requests in other repositories end at the merge.

**Where:** The strip after a merge in the repository the server deploys from.<br>
**Built from:** core patches [`0137`](../../patches/0137-ae-patch-Add-an-action-dock-above-the-composer-for-q.patch), [`0144`](../../patches/0144-ae-patch-Keep-merges-and-deploys-in-the-action-dock-.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

---

Previous: [Composer](composer.md) &middot; Next: [Background agents](background-agents.md)
