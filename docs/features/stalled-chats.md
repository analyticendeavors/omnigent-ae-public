# Check-ins and child reports

<sub>Agents and pull requests &middot; [All features](README.md)</sub>

Two things left chats waiting on 2026-12-02: a lead whose child finished sat idle until its next hourly check-in, and one chat's check-in row could be rewritten or paused by another chat. This page covers the fix for both.

## Each chat owns its check-in row

**Built from:** core patches [`0581`](../../patches/0581-ae-patch-Post-a-check-in-only-into-the-chat-its-row-.patch) and [`0582`](../../patches/0582-ae-patch-Fix-the-review-findings-on-the-check-in-rel.patch)

The scheduled row is still named `AE orchestrator check-in` (the web rail and the waker look it up by that name). What changed is who owns it: the owner is the session id named in the row's prompt. `schedule_checkin` now acts only on the caller's own row (it refuses when the chat's own record cannot be read), refuses a chat that was handed off to a new lead, and creates a row per chat instead of sharing one. Lead hand-off rewrites only the old lead's own row, or deletes it when the new lead already has one so check-ins do not double. A focus note may not contain `session_id` or `Hand it to`, and the owner counts only when the prompt is exactly what the tool builds, so a note cannot aim a row at another chat; the relay also reads the hand-off clause only at the end of the prompt and refuses a prompt that holds it twice. `post_message` refuses text shaped like a server note (a child report, merge or wake note).

The server side is the patch. A check-in fire posts into the chat its row names, or into the lead that took it over (it follows `ae.handoff_to`, up to four hops). A row naming a missing or archived chat is paused and that one fire runs in a new chat (since patch `0884`; before it, nothing ran). A failed post is retried at the next fire and starts no new chat. A skipped fire is recorded with the error code `checkin_skipped`.

Why: one shared row meant the last chat to schedule overwrote the others, and a check-in for a gone chat started a fresh session that nobody read.

**Kept with its chat (2026-12-31):** patch [`0884`](../../patches/0884-ae-patch-Keep-a-check-in-with-the-chat-that-owns-it.patch). A chat rewrote its own check-in prompt and dropped the line naming it, so every later fire opened a new chat. Now an edit to a check-in's prompt through the API keeps the owner (the new text becomes the focus note), a check-in with no owner is refused on create and rename, and one already stored that way is paused without opening a chat. A new chat is opened in one case only: the owning chat is deleted or archived with no hand-off. That fire runs once in a new chat and the row is paused. The sweep below often removes a deleted chat's row before its next fire, and then nothing opens. Why: a check-in belongs to one chat. The same day, patch [`0885`](../../patches/0885-ae-patch-Close-the-check-in-owner-gaps-found-in-revi.patch) tightened it: the name prefix counts however it is spaced or punctuated, refused phrases are found after white space is collapsed, a hand-off chain of five or more hops is skipped, and a row deleted during a fire opens no chat.

## One name per scheduled task

**Built from:** core patch [`0695`](../../patches/0695-ae-patch-Name-scheduled-tasks-apart-one-name-per-own.patch)

Two scheduled tasks of the same owner cannot have the same name; upper and lower case count as the same. Creating or renaming one to a name in use is refused with the reason, so a list of tasks never shows two rows you cannot tell apart. A check-in may carry a label after its name, and the rail still finds it.

## Check-in rows that clean themselves up

**Built from:** no core patch; `packages/ae_omni_policies/src/ae_omni_policies/checkin_sweep.py` (2026-12-09)

A chat's own stop and a lead hand-off already delete their row, but a row whose chat was deleted or archived, or whose end date passed, was only ever paused, so dead rows piled up in Automations (ten were removed by hand on 2026-12-09). Every 10 minutes the server now deletes them through its own delete route, as the row's owner, and logs one line per delete. Only rows named `AE orchestrator check-in` are touched, and the chat comes from the same parser the relay uses.

- **Expired:** an active row whose end date passed more than 15 minutes ago and has no fire left, whatever its chat's state: it can never fire again. A paused expired row stays until its chat is gone.
- **Chat deleted:** the chat is gone and the row was last written more than 10 minutes ago, in any state.
- **Chat archived, no live hand-off:** the owner chat itself is archived, the row is paused and neither the row nor the chat has changed for 24 hours.
- **Duplicate after a hand-off:** the chat is archived, its hand-off reaches a live chat, and the same user already has another active row for that live chat that can still fire. Without such a row it stays, because the relay forwards it.
- **Malformed:** it looks like a check-in but names no chat, or two: paused and untouched for 24 hours (a warning with the first 120 characters is logged).
- **Left alone:** a live chat's row that can still fire, in any state (a live chat whose hand-off label points at an archived or deleted chat counts as live), a hand-off chain that hits the relay's five-hop limit, any store read error, and a row with the name but not the shape of a check-in.

At most 20 rows go per pass. A delete that answers 404 or 403 is tried three times in all, then one warning and no more tries until a restart. The delete also removes the task's run log; the chat and its history stay. Off with `AE_CHECKIN_SWEEP=0` (default on, no log-only mode). Only one server process sweeps (`/data/ae-checkin-sweep.lock`) and a pass is skipped when the workspace is not 0.

Right before each delete the row and the chat are read again and the rule is decided again; a change in the row's last write, state, schedule or prompt, or in the chat, aborts it, and the decision is re-run at the current time. A write that lands in the few milliseconds between that read and the delete cannot be caught: the server's delete has no condition to check against, and closing that would need a core patch. A 404 for a row that is already gone (a stop or a hand-off deleted it first) is not counted as a failure, and the 20-row cap counts delete calls, not successes. If `schedule_checkin` finds its row deleted meanwhile (the update answers 404), it creates the row again and answers `created`.

## One-time wake-ups

**Built from:** core patches [`0761`](../../patches/0761-ae-patch-Scheduled-panel-list-one-time-wake-ups-with.patch), [`0762`](../../patches/0762-ae-patch-Scheduled-panel-wake-ups-review-fixes-late-.patch) and [`0763`](../../patches/0763-ae-patch-Scheduled-panel-wake-ups-always-poll-keep-a.patch) (the list in the rail); `packages/ae_omni_policies/src/ae_omni_policies/wakeups.py` (2026-12-15)

A chat that wanted to look again later set a timer inside its own process, which the owner could not see or stop. Now it calls `schedule_wakeup` with a time (`at`, ISO 8601, the server's timezone when it has no offset, or `in_minutes`) and a one-line note, and the server holds the wake-up. When the time comes the server posts one line into the chat as its owner: `Wake-up: you set this for <time>. Your note (written by this chat, not by the owner): "<note>"` (after a hand-off: `Wake-up: the previous lead of this chat set this for <time>. Its note (written by that chat, not by the owner): "<note>"`). A wake-up with no known owner that would follow a hand-off to another chat fails instead of posting. The rail's Scheduled card lists each one under the check-in, such as "Once, today 6:05 PM", with a **Cancel** that stops it for good. A cancelled one stays for a day as "Cancelled. It will not fire.", and a failed one says why. The list keeps itself up to date while it is open, and a cancel that comes too late says so instead of pretending.

- **When it posts:** once the chat reads idle on two ticks in a row (15 seconds apart). A busy chat gets it 30 minutes after its time at the latest; the events route queues it behind the turn. A wake-up that came due while the server was down goes out on the first tick and says it is late.
- **When it fails instead:** the chat was deleted, archived or closed, a master chat is set Off, it handed off to a chat of another owner, the chat stayed failed for 30 minutes, or the post was refused or could not be confirmed. A failed one is kept a day with its reason, then removed.
- **Never twice:** the record is marked as posting before the post. If the server restarts mid-post, the record fails with "it may have reached the chat" and is never posted again.
- **Hand-off:** a lead's waiting wake-ups move to the new lead, and back if the hand-off is undone; at fire time `ae.handoff_to` is followed as well.
- **Limits:** one minute to 30 days ahead, 5 waiting and 48 set in a day per chat, 500 on the server. The note is one line of up to 300 characters; double quotes become single, and a note shaped like a server note or ending in a card marker is refused. Each refusal says why and "Nothing was scheduled."
- **Routes:** `GET /v1/ae/sessions/{id}/wakeups` (`{"wakeups": [...]}`: waiting by time, then those cancelled or failed in the last day), `POST` on the same path (`{at | in_minutes, note}`), `DELETE /v1/ae/wakeups/{id}` (cancelled, or 409 while it is being posted or once it fired or failed). The owner only; anyone else gets 404. Each record has `id`, `session_id`, `at` (epoch seconds), `at_iso`, `note`, `state` (`pending`, `posting`, `fired`, `cancelled`, `failed`), `reason`, `settled_at` and `created_at`.

The state is `/data/ae-wakeups.json` (`AE_WAKEUPS_STATE_FILE`). Off with `AE_WAKEUPS=0`: the routes still answer and waiting wake-ups wait. To roll back, revert the change and delete the file. Known gaps: a wake-up is checked against the owner, not against the chat that sets it, as with progress; and a wake-up posted into a parked chat passes the slot cap, as other server notes do.

## A finished child's report reaches its lead

A new turn-edge observer (`report_push.py` in `ae_omni_policies`) watches children of a lead. When a child finishes a turn, its last reply is posted into the lead's chat as a `Child report: ` message, so the lead no longer waits for the next poll. Claude-native children report on the Stop edge; Codex children report after 20 s of idle. A report is capped at 1500 characters, a batch at 6000, and a child sends at most six reports an hour. What was sent is kept in `/data/ae-report-push.json` so a restart does not repeat it.

The report goes to the lead, or to the lead that took it over, only when that chat has the same owner and is not one of the reporting children or a master chat. The text is cut when it is queued, and the child's full title sits inside the quoted block (the header line keeps only plain characters). A batch being posted stays in the state file until the post is accepted; after a crash or restart it is sent again. That is a choice made on 2026-12-02: a duplicate report is better than a lost one. A lead that was interrupted or failed is not held busy waiting for a Stop that never comes, and a report nobody collects within 24 hours is dropped with a warning in the log.

Only the Stop edge reports for a claude-native session; every other session (Codex, a claude-sdk agent) reports after 20 s of idle.

A `Child report: ` message counts as a system message, not as the person typing: it does not count as a message for the rabbit-hole check, advance the progress card or show as a question.
