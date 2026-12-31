# Background agents

<sub>Agents and pull requests &middot; [All features](README.md)</sub>

Stock Omnigent lists a session's subagents in the Agents tab of the right panel. The fork lays that tab out like Claude Desktop's background tasks, keeps each helper's state honest while it runs, fails or is closed, and shows each one's role, model, effort and spend.

## An Agents pane like Claude Desktop's

<p align="center"><img src="../media/agents-pane.webp" alt="An Agents pane like Claude Desktop's"></p>

The lead sits on top, then Running helpers with a live timer and the last line each one printed, then a counted Finished group you can open or clear. You can see at a glance what is still working and for how long. The graph view lays out left to right so a tall pane stays readable.

**Where:** The Agents tab in the session's right panel.<br>
**Built from:** core patch [`0055`](../../patches/0055-ae-patch-Lay-the-Agents-pane-out-like-Claude-Desktop.patch)

## The model each agent ran on

<p align="center"><img src="../media/agents-overview.jpg" alt="The model each agent ran on"></p>

Every row has a Model column with the model the helper actually ran on, written as a name (Haiku 5.5, Sonnet 5.5), including Claude Code's own subagents and Codex collaborators.

**Where:** The Model column in the Agents tab.<br>
**Built from:** core patch [`0063`](../../patches/0063-ae-patch-Show-the-model-each-agent-ran-on-in-the-Age.patch)

## Running until the lead records its return

<p align="center"><img src="../media/agents-running.webp" alt="Running until the lead records its return"></p>

A Claude Code subagent goes quiet between steps, and stock Omnigent read each pause as finished, so rows flickered between Running and Finished. The fork keeps a subagent under Running until its parent records the return. A subagent that died before its first pause, or across a server restart, still settles instead of reading Running forever. After a runner restart or a deploy, a subagent that died mid-step no longer reads Running for another hour: its quiet time counts from its last real activity, not from the old items the restart sent again, and once that passes the limit (an hour by default, `OMNIGENT_AE_CLAUDE_SUBAGENT_STALE_AFTER_S` in seconds) it moves under Finished as Disconnected. A real resume clears that. A subagent waiting on your answer to a prompt is never settled this way.

**Where:** The Agents tab and the rail's Agents card, and the sidebar's waiting count.<br>
**Built from:** core patches [`0112`](../../patches/0112-ae-patch-Keep-a-Claude-Code-subagent-running-until-i.patch), [`0125`](../../patches/0125-ae-patch-Settle-a-Claude-subagent-that-died-before-i.patch), [`0254`](../../patches/0254-ae-patch-Mark-a-Claude-Code-subagent-disconnected-wh.patch), [`0255`](../../patches/0255-ae-patch-Keep-a-subagent-s-settle-from-overwriting-a.patch)

## Failed helpers

<p align="center"><img src="../media/agents-failed.webp" alt="Failed helpers"></p>

A helper whose run failed moves under its own Failed heading, with a warning icon and its error line, instead of hiding among the finished ones. The state survives a server restart.

**Where:** The Failed group in the Agents tab.<br>
**Built from:** core patch [`0130`](../../patches/0130-ae-patch-Show-a-failed-subagent-under-its-own-Failed.patch)

## Waiting on agents

<p align="center"><img src="../media/agents-waiting.webp" alt="Waiting on agents"></p>

When the lead's own turn ends while helpers still run, the session reads as waiting: the sidebar row shows a pulsing hourglass with the number of agents, and a status line above the composer says "Waiting on 2 agents" with a chip per helper.

**Where:** The session's row in the sidebar, and the status line above the composer.<br>
**Built from:** core patch [`0074`](../../patches/0074-ae-patch-Show-when-a-session-is-working-quiet-waitin.patch)

## Shell chips fold to three

<p align="center"><img src="../media/shell-chips.webp" alt="Shell chips fold to three"></p>

As of 2026-11-27 the waiting line above the composer shows at most three background-shell chips, with a "+N more" button for the rest, and merges identical wait loops into one chip with a ×N count, labelled with the condition they share (its popover lists every member with its status). A session that had stacked 15 wait loops filled the screen with near-identical chips; the headline count still counts every shell. A follow-up the same day shows a status line under a chip only for a single shell, and keeps wait loops apart when a quoted string contains `; do `.

**Where:** The status line above the composer, while the session waits on agents or background shells.<br>
**Built from:** core patches [`0456`](../../patches/0456-ae-patch-Fold-the-waiting-row-s-shell-chips-to-three.patch), [`0457`](../../patches/0457-ae-patch-Fix-the-review-findings-on-0456-waiting-row.patch), [`0458`](../../patches/0458-ae-patch-Hide-the-status-line-on-merged-shell-chips-.patch)

## Closed helpers stop counting

<p align="center"><img src="../media/agents-closed.webp" alt="Closed helpers stop counting"></p>

A helper session that is closed drops out of its parent's count at once, so the hourglass only counts work that is still running. Before, a closed helper could keep its parent waiting for hours.

**Where:** The hourglass on the session's sidebar row.<br>
**Built from:** core patch [`0133`](../../patches/0133-ae-patch-Stop-counting-a-closed-subagent-toward-its-.patch)

## Closing a terminal ends what it started

Closing a chat's terminal also ends every process it started, a server left in the background included. Before, such a process could go on for days with nobody watching. Only the closed terminal's own processes are touched.

**Where:** Any chat's terminal on a Linux host with systemd.<br>
**Built from:** core patches [`0688`](../../patches/0688-ae-patch-Kill-every-process-a-terminal-pane-started-.patch), [`0689`](../../patches/0689-ae-patch-Kill-only-a-terminal-s-own-recorded-pane-sc.patch), [`0690`](../../patches/0690-ae-patch-Bound-close-s-kill-server-and-kill-the-reco.patch)

## Role, model, effort and spend per agent

<p align="center"><img src="../media/agents-roles-spend.jpg" alt="Role, model, effort and spend per agent"></p>

Each agent on the rail's Agents card and in the Agents tab shows its role, its model with a colored dot, its effort and what it spent, then a total line, "This chat and its helpers" (which also adds the spend of the chat's family child chats on the rail card), with a thin bar split by model family. A helper the lead raised carries an amber arrow. The role comes from the start of the agent's description ("Builder A: ..."), and the lead is told to name one on every helper it starts. Sessions the lead starts with `create_session` show in Grouping > Family instead (see [Roles presets](roles-presets.md)).

**Where:** The Agents card in the session rail, and the Agents tab.<br>
**Built from:** core patches [`0172`](../../patches/0172-ae-patch-Show-each-agent-s-role-model-effort-and-tok.patch), [`0173`](../../patches/0173-ae-patch-Show-each-agent-s-spend-as-estimated-cost-w.patch)

## Spend in tokens, cost or both

<p align="center"><img src="../media/settings-spend-shows.jpg" alt="Spend in tokens, cost or both"></p>

Settings > Chat's "Spend shows" picks what every spend figure shows: Tokens (new input plus output, the default, which suits a subscription account), Cost (an estimate at API prices), Both ("1.98M tok · $9.80") or Off. Under Both, a cost that leaves out a session with no cost, such as a subscription one, ends in "+". Claude sessions report real token counts, read from their transcripts, so they no longer read as zero.

**Where:** Settings > Chat > Spend shows.<br>
**Built from:** core patches [`0179`](../../patches/0179-ae-patch-Add-a-Spend-shows-setting-tokens-cost-or-of.patch), [`0192`](../../patches/0192-ae-patch-Add-Both-to-Settings-Chat-Spend-shows-token.patch)

---

Previous: [Action dock](action-dock.md) &middot; Next: [Pull requests](pull-requests.md)
