# Usage and accounts

<sub>Accounts and admin &middot; [All features](README.md)</sub>

Stock Omnigent draws a context ring under the composer and lets a host sign in to Claude Code with one account. The fork turns the ring into a usage readout for the session and its plan, keeps several Claude logins per host, adds company accounts an admin shares with every user, and lets you choose the account when you fork a session.

## A context ring that changes color

<p align="center"><img src="../media/usage-ring.webp" alt="A context ring that changes color"></p>

The ring under the composer turns amber when the session's context window is sixty percent full and red at eighty, the same cue Claude Code desktop gives. You see which sessions are close to compacting without opening any of them.

**Where:** The context ring at the right of the composer's workspace bar.<br>
**Built from:** core patch [`0018`](../../patches/0018-ae-patch-Color-the-context-ring-near-a-full-window-a.patch)

## The usage popover

<p align="center"><img src="../media/usage-popover.webp" alt="The usage popover"></p>

Click the ring to open the usage popover. A bar shows what fills the context window by category (messages, tools, memory files and the rest), with a color legend under it, and below that the plan's 5-hour and weekly windows with their reset times and the usage credits spent. A Codex session shows the Codex plan instead.

**Refresh usage.** A small button beside "Updated ..." reads the limits again now, in this popover and in the rail's Usage card. If the read fails, one line says why. Only an admin sees the button.

**Where:** Click the context ring under the composer. Show details in session rail opens the full breakdown.<br>
**Built from:** core patches [`0006`](../../patches/0006-ae-patch-Open-a-plan-limits-popover-from-the-compose.patch), [`0009`](../../patches/0009-ae-patch-Show-the-session-s-context-and-every-usage-.patch), [`0040`](../../patches/0040-ae-patch-Shorten-the-Usage-popover-in-Claude-Desktop.patch), [`0064`](../../patches/0064-ae-patch-Label-context-window-colors-directly-beneat.patch), [`0065`](../../patches/0065-ae-patch-Match-context-legend-colors-to-detailed-cat.patch), [`0071`](../../patches/0071-ae-patch-Add-a-session-rail-beside-the-chat-and-slim.patch), [`0530`](../../patches/0530-ae-patch-Add-a-Refresh-usage-button-beside-the-plan-.patch), [`0531`](../../patches/0531-ae-patch-Fix-the-review-findings-on-0530-clear-the-r.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Limits for the session's own account

<p align="center"><img src="../media/usage-popover-account.jpg" alt="Limits for the session's own account"></p>

Each Claude session records which account it runs on, and the popover reads the limits for that account, so a session on a backup login shows the backup's windows and not the default login's. The runner labels the session with its login at every launch, so a restart on another login shows the right numbers at once. A chat switched in place to a shared login shows that login's usage at once too, in the usage popover, the action dock's usage item and the rail's Usage card, instead of the login it left for up to five minutes. The account's label appears beside the plan name.

**Where:** The usage popover, on the line that names Claude Code, the plan and the account.<br>
**Built from:** core patches [`0078`](../../patches/0078-ae-patch-Record-each-Claude-session-s-account-beside.patch), [`0208`](../../patches/0208-ae-patch-Show-a-chat-s-live-Claude-login-in-the-Usag.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Check any login's limits

<p align="center"><img src="../media/usage-account-switcher.webp" alt="Check any login's limits"></p>

The account name in the usage popover and in the session rail's Usage card is a menu of every Claude login on the host, each with its plan, and the one this chat runs on is marked This chat. Pick another and the card shows that login's windows and credits; the chat itself stays on its own login. The choice lasts while you look at that chat. Codex cards stay plain. In the Usage card the title reads just Claude Code, and the plan sits in the login pill beside it ("Backup · Max"), with a people icon for a shared login. A small green dot marks the login this session runs on, and the pill turns amber while the card shows a login other than the chat's own.

**Where:** The account name on the plan line of the usage popover or the rail's Usage card.<br>
**Built from:** core patches [`0208`](../../patches/0208-ae-patch-Show-a-chat-s-live-Claude-login-in-the-Usag.patch), [`0233`](../../patches/0233-ae-patch-Move-the-plan-into-the-Usage-card-s-login-p.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Several Claude logins per host

<p align="center"><img src="../media/accounts-settings-page.jpg" alt="Several Claude logins per host"></p>

A host keeps more than one Claude subscription login, each with a label you can rename, and you pick which one new chats use. Add Claude account signs a new login in through the browser, so no token is ever pasted; pasting an existing OAuth token stays available under Advanced.

**Where:** Settings > AI accounts, under Claude subscription account.<br>
**Built from:** core patches [`0046`](../../patches/0046-ae-patch-Add-Claude-backup-accounts-and-repair-chat-.patch), [`0048`](../../patches/0048-ae-patch-Make-Claude-account-setup-readable-and-avai.patch), [`0049`](../../patches/0049-ae-patch-Add-browser-Claude-sign-in-and-provider-set.patch), [`0060`](../../patches/0060-ae-patch-Add-editable-account-labels-and-responsive-.patch)

## Remove a personal login

<p align="center"><img src="../media/accounts-remove.webp" alt="Remove a personal login"></p>

Remove deletes a login and its token from the host after one confirm, which names the host and says running chats keep their token until they restart. The default CLI login cannot be removed, and removing the selected login hands new chats back to the default.

**Where:** Settings > AI accounts: Remove beside a login.<br>
**Built from:** core patch [`0135`](../../patches/0135-ae-patch-Remove-a-personal-Claude-login-from-Setting.patch)

## Shared Claude accounts

<p align="center"><img src="../media/accounts-shared.webp" alt="Shared Claude accounts"></p>

An admin adds company Claude accounts once on the server, and every user's host can select them without copying a token; the host fetches the token at launch. The Shared group lists each account with who added it and when, and an admin can add, rename or remove one. They also appear in every account picker with a Shared tag. The server needs `AE_SHARED_ACCOUNTS_KEY`; without it the group says shared accounts cannot be added or used.

**Where:** Settings > AI accounts, in the Shared group below the host's own logins.<br>
**Built from:** core patches [`0117`](../../patches/0117-ae-patch-List-the-admin-s-shared-Claude-accounts-in-.patch), [`0127`](../../patches/0127-ae-patch-Manage-shared-Claude-accounts-from-Settings.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## A host's connectors

A card in Settings lists every connector (MCP server) that Claude chats on a host can reach, with no chat open: its name, whether it comes from the Claude account or from the machine, and whether it is connected, needs sign-in or failed. A Claude account connector that needs sign-in has a Sign in link to the claude.ai connectors page. Rows that need attention come first, and when everything is connected the card folds to one line. A server installed on the machine that needs sign-in has a Sign in button whose steps open in a full-width row under it, the same steps as the session rail's Connectors section; nothing is added or removed from here.

To answer, the host starts a short-lived `claude` for its active account, asks it for its server list and stops it. No message is sent to the model. The host keeps a good answer for 5 minutes and a signed-out or unusable account for 30 seconds, runs one read at a time, and the refresh button gets a new read at most every 30 seconds. The page keeps an answer for 5 minutes and bad news (an answer that is not ok) for 30 seconds; it reads again after an account change, and when you come back to the window after signing in while something still needs attention. A read also briefly starts the servers installed on the machine. Only each server's name, source and status, and a label for the account, leave the host; the account's email and organisation, server settings, error text and any token stay on the machine. Only the host's owner can ask.

With no account chosen, the host reads with the default Claude Code login, as a chat does, even when the host service carries a token of its own; it falls back to that token only when the default login is signed out. A chat's first launch on such a host can still run on the host's token until it restarts, so the card shows what a restarted chat reaches. The two reads share one 25 second limit, and an answer read with the host's token is kept 30 seconds, so signing in to the default login shows up on the next look.

Limits: the card shows the host's active account only, and servers set up for one project folder are not listed. An account that signs in with a token may list no Claude account connectors; when none come back, the card says so.

**Where:** Settings > AI accounts, with Claude Code selected: the Connectors card under the Claude Code card.<br>
**Built from:** core patches [`0491`](../../patches/0491-ae-patch-Read-a-host-s-Claude-connectors-with-a-host.patch), [`0492`](../../patches/0492-ae-patch-Fix-the-review-findings-on-the-Claude-conne.patch), [`0494`](../../patches/0494-ae-patch-List-a-host-s-connectors-in-Settings-AI-acc.patch), [`0495`](../../patches/0495-ae-patch-Fix-the-review-findings-on-the-connectors-c.patch), [`0496`](../../patches/0496-ae-patch-Skip-the-connectors-re-read-on-focus-when-t.patch), [`0501`](../../patches/0501-ae-patch-Read-connectors-with-the-default-Claude-log.patch), [`0502`](../../patches/0502-ae-patch-Fix-the-review-findings-on-the-default-logi.patch), [`0681`](../../patches/0681-ae-patch-Give-a-box-connector-that-needs-sign-in-a-S.patch) and [`0686`](../../patches/0686-ae-patch-Keep-the-Settings-connectors-card-s-source-.patch); tests only, [`0493`](../../patches/0493-ae-patch-Test-the-connectors-probe-s-clean-up-failur.patch)

## Move a chat to another login

<p align="center"><img src="../media/accounts-move-chat.webp" alt="Move a chat to another login"></p>

The composer's Account menu now has two groups. Under This chat, the login the chat runs on is ticked, and picking another restarts the chat's Claude terminal on it and resumes the same conversation; its next reply re-reads the conversation, which uses extra tokens on that subscription. A chat in the middle of a reply is refused, with the reason under the rows. Under New chats, the pick sets the login for chats you start later and moves every chat to it at once, with no question (2026-11-13): open, closed and archived chats, four at a time. A chat that is mid-reply or waiting on an approval keeps the new login stored for its next start and is retried every 30 seconds for up to 30 minutes, so its terminal moves once the reply ends; only a real failure is skipped. One toast reports it, such as "Moved 12 chats to AE Backup; 2 move when their reply ends". Every chat is reached however many there are (the server pages to the end and says if it hit a hard cap). A closed or archived chat is written without a restart: the owner and host-owner checks still run, a `shared:` login needs no probe, and a host login on an offline host is skipped with that reason. A "This chat" switch made afterwards stays (an older move never overwrites a newer pick), and a scheduled task pinned to a login keeps its pin, so that task's run chats are skipped ("pinned by its scheduled task"). A `shared:` login moves chats on every host; a host login only that host's chats. A restart never moves a chat to the new-chat default. A chat with no running terminal (after a deploy or an idle close) has nothing to restart: the switch stores the login, the tick stays on the login it last ran on, and a note says it starts on the new one at its next message. Moving a family or every open chat lists such chats the same way, apart from the ones that restarted.

**Where:** The composer's model menu > Account, in a Claude Code chat.<br>
**Built from:** core patches [`0209`](../../patches/0209-ae-patch-Switch-a-Claude-chat-s-login-in-place-and-k.patch), [`0330`](../../patches/0330-ae-patch-Read-a-chat-s-running-Claude-login-before-i.patch), [`0331`](../../patches/0331-ae-patch-Fix-the-review-findings-on-0330-name-the-ch.patch), [`0332`](../../patches/0332-ae-patch-Fix-the-fix-check-finding-on-0331-keep-the-.patch), [`0374`](../../patches/0374-ae-patch-Switching-the-default-Claude-login-moves-ev.patch), [`0375`](../../patches/0375-ae-patch-Fix-the-review-findings-on-0374-say-when-th.patch); [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

## Copy a chat to another login

<p align="center"><img src="../media/accounts-fork-picker.webp" alt="Copy a chat to another login"></p>

Omnigent switches a running session to another harness or model by forking it. The fork dialog adds a Claude account row, so the copy can run on another login or a shared account while the original keeps its own. It defaults to Same as this session and names that account. The usage gate in the action dock offers it as Copy to another login, next to Switch account, which moves the chat in place.

**Where:** The composer's model menu > Claude Code > Switch harness, then Claude account.<br>
**Built from:** core patches [`0099`](../../patches/0099-ae-patch-Pick-the-Claude-account-when-forking-a-Clau.patch), [`0209`](../../patches/0209-ae-patch-Switch-a-Claude-chat-s-login-in-place-and-k.patch)

## A relaunch keeps Claude's transcript

A Claude Code chat restarts its terminal cold after a deploy, a host restart, a wake from idle, or a login or model switch. Stock Omnigent then rebuilt Claude's transcript file from the server's history, and since the rebuilt file never matches what Claude sent before, the next reply wrote the whole conversation to the prompt cache again at the cache-write price. The fork keeps the file Claude already has when it still matches the server: the host records how far the server's history reached when it last wrote to the transcript, and a relaunch keeps the file when the server has added nothing since, apart from items the transcript never holds, such as its own resource and error events. The host keeps that record for seven days after it last changed, even once the chat's runner has stopped, so a relaunch after a host restart can still use it. When a keep is refused, the host log says why and the transcript is rebuilt as before.

**Where:** Nothing to turn on: it applies on every cold relaunch of a Claude Code chat. The reason for a refused keep is in the host's log.<br>
**Built from:** core patches [`0243`](../../patches/0243-ae-patch-Keep-a-Claude-session-s-transcript-on-a-col.patch), [`0244`](../../patches/0244-ae-patch-Fix-the-review-findings-on-the-transcript-k.patch), [`0245`](../../patches/0245-ae-patch-Let-the-transcript-keep-ignore-the-server-s.patch), [`0249`](../../patches/0249-ae-patch-Recognise-the-forwarder-s-own-posts-when-th.patch), [`0251`](../../patches/0251-ae-patch-Keep-a-transcript-with-a-native-image-read-.patch), [`0257`](../../patches/0257-ae-patch-Keep-a-claude-native-bridge-dir-for-7-days-.patch)

## Spend keeps counting across relaunches

Claude Code's own cost total starts again near zero in every new process, so after a relaunch a chat's spend used to stand still until the new process passed the old total. Since 2026-11-23 the fork carries the total across restarts: it notices when the Claude process behind a chat changes and adds the new process's spend on top of what the chat had already spent, so the total only rises. The carry starts from the chat's own spend, never its child sessions', so a family's cost, which adds the lead and its children, counts nothing twice. Token counts post only together with a known cost, and the total never steps back.

**Where:** Every place a Claude Code chat's cost shows; there is no setting.<br>
**Built from:** core patches [`0439`](../../patches/0439-ae-patch-Carry-a-Claude-native-session-s-cost-across.patch), [`0440`](../../patches/0440-ae-patch-Seed-the-Claude-native-cost-carry-from-the-.patch), [`0441`](../../patches/0441-ae-patch-Fix-the-review-findings-on-the-cost-carry-o.patch), [`0442`](../../patches/0442-ae-patch-Keep-context_raw.json-as-Claude-s-own-JSON-.patch)

## Pin a scheduled task to one login

An automation can name the Claude account every run signs in with, so a job that publishes somewhere only one account can reach does not run on whichever login the host has active when it fires. The automation dialog's Claude account field offers "Follow the active account" (the default, which stores no pin), the host's logins and the server's shared accounts. Saving checks that the host holds the login when the host is connected; a run whose pinned account the host no longer has fails at launch with "The selected Claude account is unavailable on this host." and never falls back to another account. A pinned login the host no longer reports shows in the field with "(not listed)" after its name ("Default login (not listed)" for the default login). Only Claude-native automations take a pin, and a pin on any other agent is refused at save; the field is hidden for runs in a managed sandbox, and moving a task to a sandbox or another agent drops the pin. The task tools `sys_scheduled_task_create` and `sys_scheduled_task_update` take it as `claude_account`.

**Where:** Scheduled tasks, then New automation or Edit automation: the Claude account field.<br>
**Built from:** core patches [`0288`](../../patches/0288-ae-patch-Pin-a-scheduled-task-to-one-Claude-account.patch), [`0289`](../../patches/0289-ae-patch-Fix-the-review-findings-on-the-scheduled-ta.patch)

## Azure OpenAI as a backup

A server can have one or more Azure OpenAI resources as backup providers for Codex chats. A chat uses one only when you select it, as long as the host keeps its own default providers for OpenAI and Pi; the installer refuses to run without them. When Azure lists a newer model than the one set up, the server files a reminder and changes nothing by itself.

**Where:** Set up on the host; the steps are in [deploy/README.md](../../deploy/README.md#optional-azure-openai-backup).<br>
**Built from:** [`packages/ae_omni_policies`](../../packages/ae_omni_policies)

---

Previous: [Pull requests](pull-requests.md) &middot; Next: [Admin Center](admin-center.md)
