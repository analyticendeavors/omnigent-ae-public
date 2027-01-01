# Triage and policies

<sub>Triage and policies &middot; [All features](README.md)</sub>

Stock Omnigent has policies: small functions that see each prompt and tool call and can allow it, ask first, or deny it. The fork uses that seam for a way of working, so the rules live in the product instead of in every prompt. Each one below is a global policy, switched and edited on Settings > Global Policies.

## A cap on working sessions

<p align="center"><img src="../media/dashboard-overview.jpg" alt="A cap on working sessions"></p>

Every session carries a status (working, blocked, review, parked or reference) as its `ae.status` label. The first prompt in a session claims a working slot. Once the limit is reached (three by default, set with `AE_SLOT_LIMIT` in the server's environment, or with the slot cap's `limit` on Settings > Global Policies; with several enabled caps the lowest limit wins), the next prompt is held with a warning or blocked, and the reply names the sessions holding the slots (a family counts as its lead). With a warning, the held prompt is a card that asks "Slots full: 3 of 3 taken. Run this as the 4th?" with Run as overflow and Decline right under it, then names the longest-running session or two to park, and folds the full list under Show the 3 holding slots; typing `ride unparked` runs one more anyway. A blocked or failed session holds no slot. A family of sessions holds one slot through its lead; the slot cap's `helpers_count` parameter (off by default) makes each working helper hold a slot of its own as well. Without it, a helper holds no slot, even when its lead is parked, archived or gone. Every slot count in the UI follows the same number.

**Where:** The slots strip on the Session Dashboard, and Status on any session's menu.<br>
**Built from:** core patches [`0001`](../../patches/0001-ae-patch-Show-the-ae.status-label-on-session-rows-an.patch), [`0004`](../../patches/0004-ae-patch-Add-a-Status-submenu-to-the-sidebar-session.patch), [`0035`](../../patches/0035-ae-patch-Count-only-unblocked-unfailed-working-sessi.patch), [`0190`](../../patches/0190-ae-patch-Count-working-helper-sessions-toward-the-sl.patch), [`0252`](../../patches/0252-ae-patch-Lay-the-slots-full-approval-card-out-as-a-d.patch), [`0253`](../../patches/0253-ae-patch-Fix-the-review-findings-on-the-slots-full-c.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Long approval messages fold

A policy's approval message can run to 15 lines, which pushed Approve and Reject off a phone screen. Since 2026-11-20 an approval card shows the first three lines with a Show more toggle when the message is longer, and Approve and Reject sit right under it; a message that fits shows no toggle. The answered card and the standalone approve page fold the same way. The slot cap's ask shows as its own card again instead of plain text.

**Where:** Any approval card in a chat, and the approve page a notification opens.<br>
**Built from:** core patches [`0433`](../../patches/0433-ae-patch-Fold-a-long-approval-message-to-three-lines.patch), [`0434`](../../patches/0434-ae-patch-Fix-the-review-findings-on-0433-show-the-ap.patch), [`0435`](../../patches/0435-ae-patch-Fold-a-long-approval-message-on-the-approve.patch)

## The fork gate

<p align="center"><img src="../media/dashboard-your-move.webp" alt="The fork gate"></p>

When a second piece of work shows up mid-task, an agent whose instructions include triage rules stops and asks in a message that starts with `FORK:`, with four answers: do it now, write a handoff note, save it to the parking lot, or drop it. The fork reads each saved assistant turn, records the open gate on the session, and the Dashboard and the rail answer it with one click. An optional second model can flag a user message that starts a second deliverable.

**Where:** Your move on the Session Dashboard and the Triage card in the session rail. The rules that teach an agent to write the gate are not in this repository (Analytic Endeavors keeps its own), so add yours to the agent's instructions; the tokens the fork reads are listed in [observer.py](../../packages/ae_omni_policies/src/ae_omni_policies/observer.py).<br>
**Built from:** core patch [`0003`](../../patches/0003-ae-patch-Add-an-item-observers-registry-the-server-c.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies); [`packages/ae_omni_extension`](../../packages/ae_omni_extension)

## Absorbed and Unfiled notes

<p align="center"><img src="../media/rail-triage-notes.webp" alt="Absorbed and Unfiled notes"></p>

Small things the agent folds into the current task are marked with an `Absorbed:` line, and work it could not file is marked `UNFILED`. The fork counts both on the session and keeps every note, so you can see how much scope crept in and what still needs a home.

**Where:** The Triage card in the session rail.<br>
**Built from:** core patches [`0098`](../../patches/0098-ae-patch-Put-the-rail-s-Absorbed-and-Unfiled-counts-.patch), [`0100`](../../patches/0100-ae-patch-List-the-notes-saved-on-the-session-in-the-.patch), [`0107`](../../patches/0107-ae-patch-Show-a-bullet-beside-each-note-in-the-rail-.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## The parking lot

<p align="center"><img src="../media/dashboard-lot.webp" alt="The parking lot"></p>

Parked work becomes a task with a note a fresh session can resume from: the thread, where it stands, the next physical step, and how urgent it is. The Dashboard lists the lot by urgency, date and tag, and Resume starts a session with the note.

Agents can also file, change and finish a task: `create_task`, `update_task` (title, notes, due date, tags, size) and `complete_task`, which finishes any task or marks it dropped. Each change is read back and answered with what the task said before and after.

**Where:** The Parking Lot on the Session Dashboard. It needs a task service (`AE_TASK_STORE_URL`); without one the section says how to add it.<br>
**Built from:** [`packages/ae_omni_policies`](../../packages/ae_omni_policies); [`packages/ae_omni_extension`](../../packages/ae_omni_extension)

## Handoffs that open their own chat

A lead can hand work off by starting a new chat itself: `create_session` with `standalone: true`, the handoff note as the brief and the preset the note names. The new chat holds its own slot, joins no family, and you get its link, which opens the new chat inside Omnigent rather than a browser tab, as any chat link to another session (`/c/<id>`) does. When every slot is taken, the lead gives you the note to paste instead.

Before such a chat opens, a pop-up asks "Are we opening a child or a standalone session?" (2026-12-24). The agent does not choose. **Child of this chat** shows the new chat under the one that opened it and lets the two message each other with `post_message` without the Send card: up to 8 notes an hour and 30 a day between them, each with a first line naming the sending chat and saying it is not from you, with no 2,000 character limit. **Standalone session** is top level and every message to or from it asks as before. Dismiss the pop-up and nothing opens; the same when the runner cannot show it, because it answers that as a dismissal, and the agent is told to tell you. Where the client has no pop-ups at all, the chat opens standalone. Siblings (two chats opened by the same one) still ask, archived, parked and reference chats still refuse, and clearing the child's `ae.opened_by` label ends the pair. Known limit: this guards against a forgetful agent, not a deliberate workaround, and the older family exemption is not a hard boundary either.

Two other chats can be allowed the same way (2027-01-01). The Send card has a third button, **Send it, and always allow these two**: the note goes, and later notes between the two go without asking, both ways, under the same caps (8 an hour and 30 a day per pair of chats, one count even when one is also the other's child), each still naming the sending chat. Only your own press turns it on: the server builds the card, and writes the pair only when the answer came from your own browser or desktop app, the waiting pop-up names our own MCP server (`ae`), the app confirms the card on your screen held that pop-up's words, and both chats are still open, yours, not handed off and neither is the master chat. No request an agent can send turns it on. The card has two buttons when the free notes of a pair are used up, on a server that cannot tell your click from an agent's answer, while the same card is already open in the chat, and in any chat other than a Claude Code or Codex one (a claude-sdk pop-up does not say which server asks). It ends when you press **Stop** under a note that came without asking (which also ends a child pair's free notes, and ends every card for the two chats that is still open, so a late press books nothing), or when either chat is archived. When the server has not recorded your press after about 5 seconds, the sending chat is told it is not known yet, not that it is off. An allowed pair ends when either chat hands off: the new chat asks again. What stays open: two chats with the same title look the same on the card; archiving and unarchiving within one sweep (5 minutes) keeps the pair; a note already counted when Stop lands still goes out; and the answered card shows the third button even when the pair could not be turned on (the chat then says why). The pair is made for careless or misled agents using normal tools, not for deliberate tricks.

**Where:** Ask the lead for a handoff; the new chat appears in the sidebar.<br>
**Built from:** core patch [`0194`](../../patches/0194-ae-patch-Switch-to-another-session-inside-the-app-wh.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Closed chats leave the list

A chat that has sat idle in reference for ten minutes, with nothing running and no approval or gate open, is archived the same way the Archive button does it. A failed chat (its runner gone, nothing running) is archived like an idle one, unless its runner only just dropped and Omnigent may still resume it, and the helpers of a lead you archived by hand follow once nothing in them runs. A helper with no owner of its own (a built-in sub-agent, whose access comes from its lead) cannot be archived this way and is left quietly. A chat someone unarchives is left alone until its status changes, and chats shared with anyone else are never archived this way. Neither is your master chat: it sits in reference so it holds no slot, and it is meant to stay open. `AE_AUTO_ARCHIVE=0` turns it off and `AE_AUTO_ARCHIVE_MINUTES` sets the wait. Typing into an archived chat brings it back: a line you send from the app (typed, a picture, a card answer or a vote) into an archived chat you own unarchives it and sets it to working, so it shows in your list and counts again, and the line goes in with no question, also when the limit is full. Background notes, check-ins, scheduled runs and posts by a lead, a helper or an agent do not bring it back, nor does a line from a person with edit rights; a master chat comes back with no status. If the unarchive fails or takes over two seconds, the line goes in anyway. It works with `AE_HELD_MESSAGES=0` too. The sweep archives it again ten minutes after you next close it.

**Where:** On its own, on the server; the archived chats are under Archived in the sidebar.<br>
**Built from:** [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## The rabbit-hole check

A chat that has worked four hours, or taken sixty messages the owner typed, asks once whether it is still one task. The clock counts only the time the chat's own turns ran (since 2026-12-17): a night idle, a wait for an answer and an open pop-up add nothing. Nothing is held meanwhile. Messages go in, the turn finishes, and at its end a card appears above the composer, with a CHECK row in the waiting list. Chats started by another chat are not asked.

The card names the worked time and how many asks the chat's progress record holds, with each ask's state and a bar (five at most). A chat with no record gets the number of messages instead. The card has three answers:

- **Keep going** closes the card. A chat is asked once, so the card does not come back.
- **Hand off what is left** asks once more, then tells the chat to write up what is left and start a new chat. It is missing where the chat cannot do that.
- **Park it** sets the chat's status to parked.

The waiting list's row has Keep going and Open chat. The card stays until one of the three is pressed.

**Where:** Above the composer, and in Your move; the hours and messages are parameters on Settings > Global Policies. `AE_RABBIT_CARD=0` turns the card off.<br>
**Built from:** core patches [`0156`](../../patches/0156-ae-patch-Fold-a-request-phase-approval-card-s-code-u.patch), [`0785`](../../patches/0785-ae-patch-Ask-whether-a-long-chat-is-still-one-task-o.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Hurry modes

Typing `triage off`, `triage capture` or `triage on` sets the session's `ae.triage` label, and the second-model flag stays quiet while it is set. What each mode does is up to the agent's instructions: in Analytic Endeavors' rules, `off` absorbs each new piece of work with a one-line note and `capture` files every one to the parking lot without asking. The mode is a label on the session, so it never leaks into the next one.

**Where:** Any chat.<br>
**Built from:** [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Spawn Watch

A lead that starts helpers faster than it can follow them, or starts a helper on Opus where its preset runs that role on a smaller model, gets a one-line note on the result of that start (2026-12-16). The rate note fires when one lead has started more than 15 helpers in a rolling hour (7,519 starts over 51 days put the 95th percentile of a lead's busiest hour at 13), once per lead per hour, and tells it to send follow-ups to a running helper instead of starting a new one. The model note fires once per role per hour when a helper names Opus and the lead's preset runs that role on Sonnet or Haiku; a role the preset leaves open, runs on the lead's own model or runs on another model (Fable, say) never warns. A reviewer is judged by its own persona's slot (the persona is read from the description, as the preset log does), and a role set to follow the lead is judged by the lead's model. It only warns: a start is never blocked or delayed, and any error lets it through. It stays quiet while a deploy wrap-up note is waiting, so the restart notice is not hidden. Every start is one line in `/data/ae-spawn-log.jsonl` (time, lead, tool, role, model; never the description or prompt), which is also the counter, so the count survives a restart. `per_hour` (0 turns the rate note off) and `opus_check` are parameters on Settings > Global Policies. A box that already has its policies seeded needs "AE Spawn Watch" added once there. A note is marked as told only once it is delivered, and a queued note waits up to an hour for its own start to answer (a foreground helper answers only when it ends), or 5 minutes where the result carries nothing to match it by, so a start that is denied or fails, or a note lost to a restart, never uses up the hour. What stays open: a note is held in the server process that saw the start, so with more than one server worker it can be lost, and a nested helper's result can in rare cases carry its lead's note. It does not see a `claude -p` run from a shell, a start made through a child session, or `sys_session_create` (the native hook skips `mcp__omnigent__*` tools), and a slow all-day fleet stays under an hourly count.

Two more notes keep fix rounds on the helper that already has the context (2026-12-16; core patches [`0770`](../../patches/0770-ae-patch-Fix-rounds-go-back-to-the-PR-s-builder-and-.patch) and [`0771`](../../patches/0771-ae-patch-Fix-the-review-findings-on-the-fix-round-pr.patch) hold the preset wording). Over 28 days 93% of fix rounds and fix checks started a fresh agent, about 45k tokens each before any work. The first note goes on a fresh fix start when this lead started or continued the same role for that PR in the last 6 hours (once per lead, role and PR per 24 hours). The second goes on a builder's fix round past `fix_rounds` (2 by default) on one PR, counting fresh starts and follow-ups (once per lead and PR per 24 hours), and also arrives on the result of a SendMessage or post_message. `fix_rounds` set to 0 turns both off. A note for a foreground helper arrives with its result.

A follow-up is judged by who receives it: each start's result records the helper's id, role and PR number, and a message to an unknown id or to a role other than builder or reviewer counts for nothing. Only explicit phrases count, on the first line: "fix round", "round N fixes", or fix, apply or address followed within a few words by "findings" (a builder's round), and "fix check", "re-review" or "verify the fix" (a check). A message to a reviewer is never a builder's round. The log keeps ids, roles, numbers and flags, never text. What stays open: a description that names no PR (about 30%), a builder start before the PR exists, wording without one of the phrases, the same PR number in two repositories, a fix start through `create_session` or a shell, and a new PR opened to dodge the cap. `report` also prints builder fix rounds per PR for the last 24 hours.

**Where:** The lead's context, and the log; `python -m ae_omni_policies.spawn_watch report` prints it. Settings > Global Policies, "AE Spawn Watch".<br>
**Built from:** [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## A pop-up guard that was removed

Patches 0318 and 0319 refused a question card that arrived with no reply text above it, by reading the Claude transcript when the tool call started. On 2026-11-09 patch 0324 removed them: interactive Claude Code writes the reply text to the transcript, and fires its MessageDisplay hook, only after the tool-call check has returned, so the check could never see the text and always read "none". The rule now lives as an agent instruction: write the answer or proposal as reply text before asking.

**Where:** Nothing to find; the policy and the transcript check are gone.<br>
**Built from:** core patches [`0318`](../../patches/0318-ae-patch-Stamp-whether-reply-text-came-before-a-pop-.patch), [`0319`](../../patches/0319-ae-patch-Fix-the-review-findings-on-the-pop-up-reply.patch), [`0324`](../../patches/0324-ae-patch-Remove-the-pop-up-reply-text-stamp-interact.patch)

## Pop-ups need something to read

A Claude question pop-up that holds only a question can be stopped. A pop-up like that asks you to decide with nothing in front of you, and agents that have never heard of the reading format keep sending them. With the policy on, the call is denied when none of its questions carries text above a last line that starts with `Question:`, and the reason tells the agent how to write one and ask again, and where each choice's details go: above the `Question:` line only what applies to every choice, and what each choice does in that choice's own description, as one short summary line (not wrapped), a line break, then the details (2026-12-02, wording only; nothing new is denied); the chat also shows a "Blocked by policy" notice carrying that reason, example included. It is off until added on Settings > Global Policies (adding it there switches it on). It checks only the pop-up's own text, never what was written in the chat before it, and only Claude's `AskUserQuestion` pop-ups are blocked: Codex questions, plan reviews and `mcp__ae__ask_user` go through as before.

Added 2026-12.

**Where:** Settings > Global Policies, "AE Pop-up Needs Reading".<br>
**Built from:** [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## A server restart no longer asks for approval

Why: every tool call of a Claude chat is checked by the server's policies first. A deploy leaves the server answering 502 for up to about 50 seconds. The check gave up after about one second and turned the call into a "Run this command?" card, so each deploy stopped every working chat until someone approved.

The check now keeps trying for up to 120 seconds, and the same rules then decide. Nothing is approved by the wait itself: with no verdict after 120 seconds the call still asks, and a deny after the restart is a deny. A prompt in a chat whose Claude started before this change gets 20 seconds (patch [`0850`](../../patches/0850-ae-patch-Keep-a-prompt-s-wait-inside-the-hook-limit-.patch)), because Claude's own 30 second limit applies to that check there; past it the prompt is blocked, as before.

The hook now also carries its own timeout of 25 hours. It had none, so Claude's default of 10 minutes for a tool call could end a check that was still waiting for an approval, and Claude then runs the call. Every wait inside the hook ends before it does (patch [`0849`](../../patches/0849-ae-patch-Fix-the-review-findings-on-answered-cards-a.patch)): the server denies an approval nobody answered after a day, and an approval cut by a restart on the way ends in a question, never in silence. A chat takes both changes when its Claude process next starts.

**Built from:** core patch [`0845`](../../patches/0845-ae-patch-Wait-out-a-server-restart-before-a-policy-c.patch)

## Agents that ship with it

Five agent specs come with the fork, each a single `agent.yaml` with a short list of tools, and none of them merges anything. Two run on a schedule: a shutdown agent writes a resume note for each working session at the end of the day, and `preset-reviewer` is fired on Mondays by the "Preset review check" task once a user switches preset insights on. `steward` stays registered, but its scheduled run and its Dashboard card are retired. The orchestrator starts and briefs sessions when you talk to it, from the phone for example, and checks in on them hourly. `reviewer-codex` reviews on request and is off by default.

**Where:** The orchestrator from New session, which also gives the weekday morning brief in your master chat (see [Master chat](master-chat.md)). The README's agents table lists each one's schedule and tools.<br>
**Built from:** core patches [`0029`](../../patches/0029-ae-patch-Add-keep_runs-to-scheduled-tasks-and-a-post.patch), [`0033`](../../patches/0033-ae-patch-File-each-scheduled-task-run-into-the-task-.patch); [`agents`](../../agents)

## Policies you can edit

<p align="center"><img src="../media/policies-page.jpg" alt="Policies you can edit"></p>

A new server seeds the fork's policies into Settings > Global Policies. From there an admin switches them on or off, deletes them or edits their parameters (warn or block for the slot cap, the rabbit-hole hours), and each change is checked by building the policy before it saves.

**Where:** Settings > Global Policies.<br>
**Built from:** core patches [`0094`](../../patches/0094-ae-patch-Check-a-global-policy-s-factory_params-by-b.patch), [`0095`](../../patches/0095-ae-patch-Edit-a-global-policy-s-parameters-on-the-Gl.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

---

Previous: [Roles presets](roles-presets.md) &middot; Next: [Session Dashboard](session-dashboard.md)
