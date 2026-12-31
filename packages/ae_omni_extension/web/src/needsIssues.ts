// GitHub issues in Needs you (2026-12-09, phase 1): the row's name chip, its one Open button, and the
// Reports hidden bar (the "N reports hidden" link under the GitHub issues list until 2026-12-15). needsTable.ts places them; the ranking is the
// server's (ae_omni_policies/git_issues.py).
//
// Phase 2 (2026-12-09): the in-place action a row offers instead of Open issue (Mark reviewed, Approve,
// Run prune; the server decides which, and for whom) and the "Mark all N reviewed" button, on the Your
// review box heading since 2026-12-12 (on the GitHub issues line before). Each click goes through
// POST /v1/ae/attention/issue-act, one issue at a time.

import { actOnIssue, describeError, fetchAttention, type AttentionItem } from "./api";
import { type Panel, reloadPanel } from "./attention";
import { confirmStart, holdWhileStarting, StartAbandoned, StartPending, STILL_STARTING, StartUnconfirmed, startVerdict } from "./startConfirm";
import { openDialog } from "./dialog";
import { button, el } from "./dom";
import { forgetHistory } from "./historyCache";
import { footBar } from "./footBars";
import { checkIcon, digestIcon, externalLinkIcon, eyeOffIcon } from "./icons";
import { toastLine } from "./needsMore";
import { sayInRow } from "./rowMessages";

/**
 * Who the issue is for on GitHub, by name: one name, "Both" for two, "No one". Null when the server has no
 * people configured (no `people` list), so a box without the setting shows no chip.
 */
export function issueChip(item: Pick<AttentionItem, "people" | "for_you">): HTMLElement | null {
  const people = item.people;
  if (!Array.isArray(people)) return null;
  const [word, tone] =
    people.length === 0
      ? ["No one", "is-none"]
      : people.length === 1
      ? [people[0]!, item.for_you ? "is-me" : "is-other"]
      : [people.length === 2 ? "Both" : `${people.length} people`, "is-both"];
  const title = people.length ? `On GitHub this is for ${people.join(" and ")}` : "No one is assigned on GitHub";
  return el("span", { class: `nt-gh-who ${tone}`, title, "aria-label": title, role: "img" }, word);
}

/** The row's one action: Open issue, or Open run on a failing workflow (the server checked the link). */
export function issueOpenButton(item: Pick<AttentionItem, "id" | "open_label" | "open_url">, onOpen: (url: string) => void): HTMLButtonElement {
  const label = item.open_label || "Open issue";
  const node = el("button", {
    type: "button",
    class: "btn btn-quiet nt-labelled attn-btn nt-issue-open",
    title: label === "Open run" ? "Open the failed run on GitHub in a new tab" : "Open the issue on GitHub in a new tab",
    "data-focus": `${item.id}:open`,
  });
  node.append(externalLinkIcon(), el("span", { class: "nt-label" }, label));
  node.addEventListener("click", () => onOpen(item.open_url ?? ""));
  return node;
}

let quietOpen = false;

/** Tests only: the hidden reports folded again. */
export function resetQuiet(): void {
  quietOpen = false;
}

/** Whether the hidden reports are shown (a page-long choice, like the Snoozed fold). */
export const quietShown = (): boolean => quietOpen;

/**
 * The Reports hidden bar under the lines (2026-12-15, q5-A; the "N reports hidden ... Show them" link before): Show
 * lists the hidden reports inside the GitHub issues list, as the link did. Null when none are hidden. With *rows* (a card
 * list, 2026-12-22) it is the Reports bar and lists them itself.
 */
export function quietBar(count: number, onToggle: () => void, rows?: HTMLElement[], alone = false): HTMLElement | null {
  if (count <= 0) return null;
  const kinds = "trackers, digests, parked notes, info reports";
  return footBar({
    key: "reports",
    icon: rows ? digestIcon() : eyeOffIcon(),
    label: rows ? "Reports" : "Reports hidden",
    rows,
    list: rows ? el("div", { role: "group", "aria-label": "Reports" }) : undefined,
    noun: "reports",
    alone,
    count,
    summary: kinds,
    hideSummaryOnPhone: true,
    name: `${quietOpen ? "Hide" : "Show"} ${count} hidden ${count === 1 ? "report" : "reports"}: ${kinds}`,
    title: quietOpen ? "Hide the reports again" : rows ? `Reports that ask nothing of you: ${kinds}` : `Reports hidden: ${kinds}. Show lists them under GitHub issues.`,
    open: quietOpen,
    onToggle: () => {
      quietOpen = !quietOpen;
      onToggle();
    },
  });
}

type Acting = Pick<AttentionItem, "id" | "title" | "act">;

/** What a failed action says, by action: what did not happen and what to do. */
const FAILED: Record<NonNullable<AttentionItem["act"]>["do"], string> = {
  reviewed: "Could not tick your review box",
  approve: "Could not post /publish",
  prune: "Could not start the pruning run",
};

/** What to do after a failure that may have reached GitHub (a write sent, then no clear answer). */
const CHECK: Record<NonNullable<AttentionItem["act"]>["do"], string> = {
  reviewed: "It may have been ticked: check the issue on GitHub before trying again.",
  approve: "It may have been posted: check the issue's comments on GitHub before trying again.",
  prune: "It may have started: check the workflow's runs on GitHub before trying again.",
};
const PRUNE_UNCONFIRMED = `The start is not confirmed. ${CHECK.prune}`;

/** Whether the server refused before writing anything ({@link startVerdict}'s table). A network failure is unsure. */
export const nothingWritten = (error: unknown): boolean => startVerdict(error) === "no";

function failedLine(action: NonNullable<AttentionItem["act"]>["do"], error: unknown): string {
  const after = nothingWritten(error) ? "Nothing changed on GitHub." : CHECK[action];
  return `${FAILED[action]} (${describeError(error)}). ${after}`;
}

/**
 * The row's in-place action (Mark reviewed, Approve, Run prune), shown in place of Open issue on the closed
 * row. Run prune asks first in a dialog that names what the run does and how many reviewed ids it acts on.
 * Null when the server offers none.
 */
export function issueActButton(p: Panel, item: Acting, row: HTMLElement): HTMLButtonElement | null {
  const act = item.act;
  if (!act) return null;
  const node = el("button", {
    type: "button",
    class: "btn btn-quiet nt-labelled attn-btn nt-issue-act",
    title: act.do === "prune" ? "Start the pruning workflow on this report's reviewed list (asks first)" : act.do === "approve" ? "Post /publish on the issue so the box publishes the approved Shorts" : "Tick your own review box on the issue",
    "data-focus": `${item.id}:act`,
  });
  node.append(checkIcon(), el("span", { class: "nt-label" }, act.label));
  // A redrawn row's button stays off while its run is still waiting for an answer.
  holdWhileStarting(node, item.id);
  const run = async (): Promise<void> => {
    node.disabled = true;
    try {
      // Run prune starts a job: a lost answer is waited out, not called a failure (2026-12-23).
      const got =
        act.do === "prune"
          ? await confirmStart({
              ids: [item.id],
              post: () => actOnIssue(p.context, item.id, act.do, act.fp),
              // Only the server's own mark on the row shows the run. A row that is just gone proves nothing.
              check: async () => (await fetchAttention(p.context)).items.some((entry) => entry.id === item.id && entry.done_fp === act.fp),
              waiting: () => sayInRow(p, item.id, STILL_STARTING, "info", row),
              alive: () => p.root.isConnected,
              refused: (error) => startVerdict(error) !== "unsure",
            })
          : { made: await actOnIssue(p.context, item.id, act.do, act.fp) };
      const answer = got ? got.made : { message: "The pruning run started." };
      // On success the button stays off until the reload replaces the row, so a second click cannot act again.
      forgetHistory(item.id);
      toastLine(p, answer.message, "ok");
    } catch (error) {
      if (error instanceof StartAbandoned) return;
      node.disabled = false;
      if (error instanceof StartPending) sayInRow(p, item.id, STILL_STARTING, "info", row);
      else if (error instanceof StartUnconfirmed) sayInRow(p, item.id, PRUNE_UNCONFIRMED, "info", row);
      else sayInRow(p, item.id, failedLine(act.do, error), "error", row);
      return;
    }
    // A reload that fails leaves this row in place: its button comes back (the server answers a repeat).
    await reloadPanel(p).catch(() => {
      node.disabled = false;
    });
  };
  node.addEventListener("click", () => {
    if (node.disabled) return;
    if (act.confirm) confirmRun(item.title, act.label, act.confirm, node, () => void run());
    else void run();
  });
  return node;
}

/** The Run prune dialog: what it does, then Run prune or Cancel (focus starts on Close, as every dialog's). */
function confirmRun(title: string, label: string, text: string, opener: HTMLElement, go: () => void): void {
  let close: () => void = () => undefined;
  const yes = button(label, {
    kind: "primary",
    title: "Start the run now",
    onClick: () => {
      close();
      go();
    },
  });
  const no = button("Cancel", { title: "Close without starting anything", onClick: () => close() });
  const body = el("div", { class: "attn-dlg" }, el("p", {}, text), el("div", { class: "attn-dlg-actions" }, yes, no));
  close = openDialog({ title: `${label}: ${title}`, body, opener, id: "nt-issue-confirm", className: "attn-dialog-card" }).close;
}

/** The "Mark all N reviewed" result: one line, with the reasons behind Details when some failed. */
export type MarkAllSay = (text: string, reasons: Array<{ error: string; count: number }>, tone: "ok" | "error") => void;

/**
 * "Mark all N reviewed" on the Your review box heading (2026-12-12; the GitHub issues line before): ticks the
 * viewer's own box on every listed review digest they have not ticked, one issue at a time through the same
 * action as the row's button (each with its own fingerprint and one-line check). Null when fewer than two are
 * left to tick (one digest's own Mark reviewed is enough), or the viewer cannot tick (the server offers the row
 * action only to the person the token is).
 */
export function markAllButton(p: Panel, items: Acting[], say: MarkAllSay): HTMLButtonElement | null {
  const todo = items.filter((item) => item.act?.do === "reviewed");
  if (todo.length < 2) return null;
  const words = `Mark all ${todo.length} reviewed`;
  const node = el("button", {
    type: "button",
    class: "btn btn-secondary nt-labelled attn-review-source nt-mark-all",
    title: "Tick your own review box on every review digest listed here",
    "aria-label": `${words} in GitHub issues`,
    "data-focus": "issues:mark-all",
  });
  node.append(checkIcon(), el("span", { class: "nt-label" }, words));
  node.addEventListener("click", (event) => {
    // Nothing around it acts on a click today; kept so a heading that folds later does not fold on this button.
    event.stopPropagation();
    // aria-disabled, not disabled, while it runs: a disabled button drops keyboard focus to the page before the
    // redraw could hand it on (review round 1, 2026-12-12; the same reason as attention.ts gives).
    if (node.getAttribute("aria-disabled") === "true") return;
    node.setAttribute("aria-disabled", "true");
    void (async () => {
      try {
        let done = 0;
        const reasons = new Map<string, number>();
        for (const item of todo) {
          try {
            await actOnIssue(p.context, item.id, "reviewed", item.act!.fp);
            forgetHistory(item.id);
            done += 1;
          } catch (error) {
            const why = nothingWritten(error) ? describeError(error) : `${describeError(error)}; check the issue`;
            reasons.set(why, (reasons.get(why) ?? 0) + 1);
          }
        }
        const failed = todo.length - done;
        const line = failed
          ? `Marked ${done} of ${todo.length} reviewed; ${failed} could not be ticked and stay listed`
          : `Marked ${done} reviewed`;
        say(line, [...reasons].map(([error, count]) => ({ error, count })), failed ? "error" : "ok");
        await reloadPanel(p).catch(() => undefined);
      } finally {
        // Cleared even when the result note throws, so the button never stays busy (review round 2).
        node.removeAttribute("aria-disabled");
      }
    })();
  });
  return node;
}
