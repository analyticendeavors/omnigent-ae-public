// The bars under the Needs you lines (2026-12-15, the q5-A and q4-A mockups): Reports hidden, Snoozed and Dismissed,
// one box each in one `.nt-fbars` stack, in that order. A bar's head is a button: its icon, bold name, count badge, a
// one-line summary and Show or Hide with a chevron. Open, it lists its rows (Reports hidden lists none here: its
// rows open inside the GitHub issues list, as before), five at first and "Show N more" for the rest. No bar when its
// count is 0. They replace the "N reports hidden" link, the Snoozed (N) fold and the "N dismissed" link and list.

import { type AttentionItem, describeError, wakeAttention } from "./api";
import { type Panel, dismissedList, originOf, reloadPanel } from "./attention";
import { el } from "./dom";
import { forgetHistory } from "./historyCache";
import { archiveIcon, chevronIcon, chevronRightIcon, clockIcon, restoreIcon } from "./icons";
import { sayInRow } from "./rowMessages";
import { backText, dismissedText } from "./snoozeChoices";

/** Rows a bar lists before "Show N more" (the lead's call on the plan's open question, 2026-12-15: one rule for all). */
export const BAR_PREVIEW = 5;

let barSeq = 0;

/** Bars showing every row (Show N more pressed), by key; a bar that closes goes back to five. */
const expanded = new Set<string>();

/** Tests only: every bar back to its first five rows. */
export function resetBars(): void {
  expanded.clear();
  snoozedOpen = false;
}

export interface FootBarSpec {
  /** "reports", "snoozed", "dismissed": the bar's key, its focus key and its rows' id. */
  key: string;
  icon: SVGElement;
  label: string;
  count: number;
  summary: string;
  /** The summary hides at phone width (the mockup's `hp`). */
  hideSummaryOnPhone?: boolean;
  /** The head's accessible name and tooltip. */
  name: string;
  title: string;
  open: boolean;
  onToggle: () => void;
  /** The rows the bar lists when open, each an element with `data-id`; none for a bar whose rows sit elsewhere. */
  rows?: HTMLElement[];
  /** The list element the rows go in (an existing list); a plain `ul` by default. */
  list?: HTMLElement;
  /** "snoozed items": what Show N more's tooltip calls the rest. */
  noun?: string;
  /** The list with no head, every row shown: it has a page of its own (the Ship tab, 2026-12-22). */
  alone?: boolean;
}

/** One bar: the head button, and while open its rows (five first) and Show N more. */
export function footBar(spec: FootBarSpec): HTMLElement {
  // Its own id each draw, so two tables drawn at once never share one.
  const listId = `nt-fbar-${spec.key}-${++barSeq}`;
  const rows = spec.rows ?? [];
  if (spec.alone && rows.length) {
    const list = spec.list ?? el("ul", {});
    list.classList.add("nt-fbar-list");
    list.hidden = false;
    for (const row of rows) {
      row.classList.add("nt-fbar-row");
      if (!row.parentElement) list.appendChild(row);
    }
    return el("div", { class: "nt-fbar is-alone", "data-bar": spec.key }, list);
  }
  // A count with no rows (the server cut every one): the count and a quiet "N not listed", no toggle to an empty body.
  if (spec.rows && !rows.length && spec.count > 0) {
    return el(
      "div",
      { class: "nt-fbar", "data-bar": spec.key },
      el(
        "div",
        { class: "nt-fbar-h nt-fbar-quiet", title: "The list was too long to send every row; open the item's own page to see them." },
        el("span", { class: "nt-fbar-ico" }, spec.icon),
        el("b", { class: "nt-fbar-name" }, spec.label),
        el("span", { class: "nt-fbar-cnt" }, String(spec.count)),
        el("span", { class: "nt-fbar-sum" }, `${spec.count} not listed`),
      ),
    );
  }
  const head = el(
    "button",
    {
      type: "button",
      class: "nt-fbar-h",
      "aria-expanded": String(spec.open),
      "aria-controls": rows.length ? listId : undefined,
      "aria-label": spec.name,
      title: spec.title,
      "data-focus": `bar:${spec.key}`,
    },
    el("span", { class: "nt-fbar-ico" }, spec.icon),
    el("b", { class: "nt-fbar-name" }, spec.label),
    el("span", { class: "nt-fbar-cnt" }, String(spec.count)),
    spec.summary ? el("span", { class: `nt-fbar-sum${spec.hideSummaryOnPhone ? " is-wide" : ""}` }, spec.summary) : null,
    el("span", { class: "nt-fbar-rt" }, el("span", { class: "nt-fbar-lbl" }, spec.open ? "Hide" : "Show"), spec.open ? chevronIcon() : chevronRightIcon(14)),
  );
  head.addEventListener("click", () => {
    if (spec.open) expanded.delete(spec.key);
    spec.onToggle();
  });
  const bar = el("div", { class: "nt-fbar", "data-bar": spec.key }, head);
  if (!spec.open || !rows.length) return bar;
  const all = expanded.has(spec.key);
  const list = spec.list ?? el("ul", { class: "nt-fbar-list" });
  list.id = listId;
  list.classList.add("nt-fbar-list");
  list.hidden = false;
  rows.forEach((row, at) => {
    row.classList.add("nt-fbar-row");
    if (!all && at >= BAR_PREVIEW) row.hidden = true;
    if (!row.parentElement) list.appendChild(row);
  });
  bar.appendChild(list);
  const rest = rows.length - BAR_PREVIEW;
  if (!all && rest > 0) {
    const more = el(
      "button",
      { type: "button", class: "nt-fbar-more", title: `Show the other ${rest} ${spec.noun ?? "items"}`, "data-focus": `bar:${spec.key}:more` },
      chevronIcon(),
      `Show ${rest} more`,
    );
    more.addEventListener("click", () => {
      expanded.add(spec.key);
      for (const row of rows) row.hidden = false;
      more.remove();
      // The first row that just appeared takes the focus, so the keyboard goes on from there.
      const first = rows[BAR_PREVIEW];
      first.tabIndex = -1;
      first.focus();
    });
    bar.appendChild(more);
  }
  return bar;
}

/**
 * The count a bar shows: the server's total for the whole list (rows its size budget cut included) only when nothing
 * narrows the view (no scope, source or assignee filter); a narrowed view counts the rows drawn, because the total is
 * the whole list's, not this tab's.
 */
export const barCount = (shown: number, total: number | undefined, narrowed: boolean): number => (narrowed ? shown : Math.max(total ?? 0, shown));

/** Sorts rows by a time, *dir* 1 soonest first or -1 latest first; a missing or unreadable time goes last. */
export function byTime<T>(rows: T[], iso: (row: T) => string | undefined, dir: 1 | -1): T[] {
  const at = (row: T): number => Date.parse(iso(row) ?? "");
  return [...rows].sort((a, b) => {
    const x = at(a);
    const y = at(b);
    if (Number.isNaN(x) || Number.isNaN(y)) return Number.isNaN(x) === Number.isNaN(y) ? 0 : Number.isNaN(x) ? 1 : -1;
    return dir * (x - y);
  });
}

const plural = (n: number, one: string, many: string): string => `${n} ${n === 1 ? one : many}`;

let snoozedOpen = false;

/** The Snoozed bar: soonest back first, each row with its "back ..." time and Wake now. */
export function snoozedBar(p: Panel, items: AttentionItem[], count: number, tz: string, redraw: () => void, now = Date.now(), alone = false): HTMLElement | null {
  if (!items.length && !count) return null;
  const sorted = byTime(items, (item) => item.snoozed?.until, 1);
  const next = sorted.length ? backText(sorted[0].snoozed?.until, tz, now) : "";
  const summary = next ? `next back ${next}` : "";
  const rows = sorted.map((item) => {
    const wake = el("button", {
      type: "button",
      class: "btn btn-quiet nt-fbar-btn",
      "data-focus": `${item.id}:wake`,
      title: "Put this item back in Needs you now",
      "aria-label": `Wake ${item.title} now`,
    });
    wake.append(restoreIcon(), el("span", {}, "Wake now"));
    const when = backText(item.snoozed?.until, tz, now);
    const row: HTMLElement = el(
      "li",
      { "data-id": item.id },
      el("div", { class: "nt-fbar-ft" }, el("b", {}, item.title), el("span", {}, originOf(item))),
      when ? el("span", { class: "nt-fbar-back" }, clockIcon(), `back ${when}`) : null,
      wake,
    );
    wake.addEventListener("click", async () => {
      if (wake.disabled) return;
      wake.disabled = true;
      try {
        await wakeAttention(p.context, item.id);
        forgetHistory(item.id);
        await reloadPanel(p);
      } catch (error) {
        sayInRow(p, item.id, `Could not wake (${describeError(error)}).`, "error", row);
      } finally {
        wake.disabled = false;
      }
    });
    return row;
  });
  const n = Math.max(count, items.length);
  return footBar({
    key: "snoozed",
    icon: clockIcon(),
    label: "Snoozed",
    count: n,
    summary,
    name: `${snoozedOpen ? "Hide" : "Show"} ${plural(n, "snoozed item", "snoozed items")}${summary ? `, ${summary}` : ""}`,
    title: "Items you snoozed. It comes back sooner if it gets worse.",
    open: snoozedOpen,
    onToggle: () => {
      snoozedOpen = !snoozedOpen;
      redraw();
    },
    rows,
    noun: "snoozed items",
    alone,
  });
}

/** The Dismissed bar: newest first, each row with when it was dismissed, Restore and its reason. */
export function dismissedBar(p: Panel, items: AttentionItem[], count: number, tz: string, redraw: () => void, now = Date.now(), alone = false): HTMLElement | null {
  if (!items.length && !count) return null;
  const sorted = byTime(items, (item) => item.dismissed?.at, -1);
  const last = sorted.length ? dismissedText(sorted[0].dismissed?.at, tz, now) : "";
  const summary = last ? `last one ${last}` : "";
  const list = dismissedList(p, sorted, "nt-fbar-dismissed-rows", false, (item) => {
    const when = dismissedText(item.dismissed?.at, tz, now);
    return when ? `dismissed ${when}` : "";
  });
  const rows = [...list.children] as HTMLElement[];
  const n = Math.max(count, items.length);
  return footBar({
    key: "dismissed",
    icon: archiveIcon(),
    label: "Dismissed",
    count: n,
    summary,
    hideSummaryOnPhone: true,
    name: `${p.dismissedOpen ? "Hide" : "Show"} ${plural(n, "dismissed item", "dismissed items")}${summary ? `, ${summary}` : ""}`,
    title: "Items you hid. Restore brings one back.",
    open: p.dismissedOpen,
    onToggle: () => {
      p.dismissedOpen = !p.dismissedOpen;
      redraw();
    },
    rows,
    list,
    noun: "dismissed items",
    alone,
  });
}
