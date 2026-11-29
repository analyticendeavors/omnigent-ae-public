# Approval cards

<sub>Inside a session &middot; [All features](README.md)</sub>

Stock Omnigent shows an approval as the raw tool call: a title, the gating sentence and the tool's JSON. For a Bash call the plain-English line Claude already writes (its `description`) sat inside that JSON, and a `git status` took as much room as a file deletion. The fork leads the card with one plain line, folds the code behind a click and sizes the card by how risky the command is.

## One line first, sized by risk

The card, the Inbox row and the notification toast share one summary. For a Claude Bash call it is the call's own description. For an Edit, MultiEdit, Write or NotebookEdit it is built from the input, such as "Edit ApprovalCard.tsx: replace 4 lines with 9". For a Codex command it is Codex's stated reason, or "Codex wants to run a command". A summary carries a `source` (`agent` for the agent's own words, `derived` for a line built here), which is the seam a later AI-written summary will use. No model is called.

The risk class is computed from the command by fixed rules, never by a model, and it rounds up when unsure:

- **Read-only** (every part of the command is a plain read-only invocation such as `git status`, `ls` or `grep -r foo .`: no quotes, globs, expansions or redirects, only whitelisted flags, and `sed` only as `sed -n 1,5p file`): one row with Approve and Reject inline. Any remember or auto-mode option the server offers sits behind a More button on the row.
- **Write** (everything else, and every file edit): the standard card with the summary, the folder chip, the code folded behind Show command (an edit's diff starts open) and the usual buttons. Read and write cards always show the command's first line (about 80 characters) under the summary, so the agent's own words are never the only thing visible.
- **Destructive** (any `rm`, `find -delete`, `git reset --hard`, `git checkout .`, `git restore`, a forced or deleting push, `sudo`, `kill -9` and the like): a red border, a tag naming the danger such as "discards work", the code open, and only Approve once or Reject. The remember and auto-mode options are not offered.

A preview the server cut off is never read as read-only, because the missing tail could be anything: it carries a "command cut off" tag and offers only Approve once or Reject. A tool the summary does not cover keeps today's card.

**Where:** The approval card in the chat and in the Inbox, the Inbox row, and the toast for a session that newly needs approval.<br>
**Built from:** core patches [`0447`](../../patches/0447-ae-patch-Lead-approval-cards-with-a-plain-English-su.patch), [`0448`](../../patches/0448-ae-patch-Fix-the-review-findings-on-0447-approval-ca.patch), [`0449`](../../patches/0449-ae-patch-Fix-the-fix-check-findings-on-0448-approval.patch)

## The toast

A new-approval toast shows the summary line (cut to 120 characters) instead of "Agent is asking for your input." when the Inbox already holds that session's pending prompts for the same row state. It never fetches, so a session the Inbox has not loaded keeps the generic text.

Added 2026-11-27.

## Fix-check fixes (2026-11-27, patch 0449)

Fixes the five findings of the fix check on 0448: quote and backslash obfuscation (`\rm`, `r''m`) no longer hides a delete, `git push origin +main` counts as a force push, a multi-line command's peek line says how many more lines follow, `HEAD~1` stays a plain token while `~user` does not, and the read row's More options panel holds only the extra options instead of repeating Approve and Reject.

## Every approval, any harness (2026-11-27, patch 0450)

Every approval card, in any harness, carries a summary line. Before this, only Bash, file edits and Codex commands did; an MCP call, a WebFetch, a Codex patch or permission grant, an Antigravity command and an SDK tool call still showed raw JSON, so the card's first line told the owner nothing. The line comes from, in order: the agent's own reason when one was written (`reason`, `justification`, `rationale`, `explanation`), a line built from the tool name and its main arguments (`Fetch github.com/a/b`, `Send email via m365 (to: ana)`, `Change 2 files: a.ts, b.ts`, `Grant network access for /repo`), then "<who> wants approval". `source` says which (`agent`, `derived`, `generic`).

- **Risk by tool name:** delete, remove, drop, purge and force are red; send, post, publish, merge, pay and transfer are write; get, list, search, read, fetch and view are read; anything else is write. Fixed rules, never a model.
- **Secrets:** a value under a key containing token, secret, password, key, auth or cookie never appears in the line. Show details still prints the arguments the agent sent, because that is what the owner is approving.
- **Not approvals:** AskUserQuestion, ExitPlanMode, Codex and Antigravity questions, schema forms, choices, the slot cap and external links keep their own cards.
- **Changed:** a policy ask's card no longer prints its internal phase; the policy name stays in the header.

**Built from:** core patch [`0450`](../../patches/0450-ae-patch-Give-every-approval-card-a-summary-line-fro.patch)

## Review fixes on 0450 (2026-11-27, patch 0451)

Three reviewers read 0450 with a prompt-injected agent or a malicious MCP server in mind. The quiet "read" row is the dangerous class, so every fix leans toward write when unsure.

- **Risk by words:** a tool is read only when its first word is a read verb (get, list, search, read, view, show, find, describe, count, query, lookup, inspect, status) and no other word is a write or destructive verb. `search_and_replace` and `get_and_destroy` are no longer read. Destructive beats write beats read; unknown is write.
- **Network:** fetch, http, url, web, request and curl tools, any non-local URL, a non-GET method or a body key are write. The host always shows, shortened from the left so the registrable domain stays. A URL with a query, fragment or userinfo adds "(sends query data)". WebSearch stays read.
- **Agent text apart:** a tool card's main line is always built from the tool. The agent's reason or description sits on a second line, "Agent says: ...", and the card title names the tool. Inbox and toast use the built line.
- **Scrubbing:** one scrub removes URL userinfo, redacts `key=value` pairs with secret-looking keys and token-shaped strings in every line, the Agent says line, the Inbox row and the toast. Show details still prints the raw arguments, because that is what the owner approves.
- **Codex MCP and MCP asks:** Codex MCP takes the worse risk of tool name and title. An MCP server's own ask ("<server> asks: ...") is never parsed as a tool call.
- **Antigravity:** the permission preview now carries the action and target, so a command, a file write and a fetch read differently.

**Built from:** core patches [`0450`](../../patches/0450-ae-patch-Give-every-approval-card-a-summary-line-fro.patch), [`0451`](../../patches/0451-ae-patch-Fix-the-review-findings-on-0450-universal-a.patch)

## Fix-check fixes (2026-11-27, patch 0452)

Four small findings from the check on 0451. `get_pull_request` and its siblings read quietly again, because "request" no longer counts as a network word (a real remote URL or request body still makes a tool write). A relayed MCP server's ask is now recognised by its server-stamped tool name (`mcp:<server>`) as well as by the "asks" wording, which also tolerates a colon, a newline or a long name in the server name, so its preview is never read as a built-in tool call. An Antigravity ask whose preview has no action keeps its command line from the message. The card title for a non-MCP tool is scrubbed like every other line.

## Long messages stay clamped (2026-11-27, patch 0453)

The summary card replaced the old card for long generic and policy messages, so the three-line fold with Show more was gone. A generic or policy ask whose message runs past one line now keeps the summary line (first line, truncated) and shows the full message under it through the same clamp component, with Approve and Reject right below.

**Built from:** core patches [`0450`](../../patches/0450-ae-patch-Give-every-approval-card-a-summary-line-fro.patch), [`0451`](../../patches/0451-ae-patch-Fix-the-review-findings-on-0450-universal-a.patch), [`0452`](../../patches/0452-ae-patch-Fix-the-fix-check-findings-on-0451-universa.patch), [`0453`](../../patches/0453-ae-patch-Keep-long-approval-messages-clamped-on-the-.patch)

## An AI summary line (2026-11-27, patches 0454 and 0455)

A card whose line no agent wrote (source `derived` or `generic`) now shows one plain-English sentence from Haiku above the derived line, with a small muted "AI summary" label. The derived line stays visible directly under it, never replaced, so a sentence steered by crafted arguments is never the only description. A summary the agent wrote itself never calls the model, and neither does a responded card, a question or a form.

<p align="center"><img src="../media/approval-ai-summary.jpg" alt="An approval card led by its AI summary line, the derived line under it and the code folded"></p>

- **Where the model runs:** the server container has no `claude` binary, so a host service (`ae-approval-summary`, a user unit) runs `claude -p --model claude-haiku-5-5` with no tools, MCP servers, settings or saved session. The server proxies `POST /v1/ae/approval-summary` to it over a Unix socket the container mounts read-only, the way it reaches the Rocky voice. Install steps are in `deploy/README.md` ("AI approval summaries").
- **What it sees:** the tool name, the derived line and the argument preview, all already scrubbed in the browser, in delimited data blocks the prompt tells it to treat as untrusted. At most 2 calls run at once, each up to 15 s, and 500 answers are cached. The service never logs a request body.
- **Destructive cards:** on a red card the derived line stays the main line and the AI sentence sits under it, muted and still labelled "AI summary", so the fixed-rule description of a delete always leads. Read and write cards keep the AI line first. A failed ask is not repeated when the card remounts.
- **Fails quiet:** with the socket unset, the service down or a slow answer, the card is exactly today's card. Risk class, sizing and buttons never change, and the Inbox row and toast keep the derived line.

<p align="center"><img src="../media/approval-destructive.jpg" alt="A red card for a delete: the derived line leads and the muted AI summary sits under it"></p>

**Built from:** core patches [`0454`](../../patches/0454-ae-patch-Show-an-AI-plain-English-summary-line-above.patch), [`0455`](../../patches/0455-ae-patch-Fix-the-review-findings-on-0454-AI-approval.patch)
