// The parts of a two line card (needsCards.ts, 2026-12-22): needsTable.ts builds the row as before, and fitCard puts it
// in the card's shape. Every action the row had stays: one leads, the clock snoozes, the others move into More.

import type { AttentionItem } from "./api";
import type { Worked } from "./attention";
import { rowMenu } from "./cards";
import { button, el } from "./dom";
import { checkIcon, digestIcon, dotsIcon, externalLinkIcon, gitBranchIcon, issueIcon, layoutGridIcon, messageIcon, pullIcon, shieldAlertIcon } from "./icons";
import type { CardStatus } from "./needsCards";

/** The square at the left of a card: the kind's icon in the item's tone. */
export function kindIcon(item: AttentionItem, ofSource: () => SVGElement): HTMLElement {
  const of = (): SVGElement => {
    if (item.kind.startsWith("alerts-")) return shieldAlertIcon();
    if (item.kind.startsWith("pr-")) return pullIcon(false);
    if (item.kind === "branch") return gitBranchIcon(18);
    if (["issue-checklist", "issue-report", "issue-prune"].includes(item.kind)) return digestIcon();
    if (item.source === "issues" || item.source === "community") return issueIcon();
    return ofSource();
  };
  return el("span", { class: "nc-ic", "data-tone": item.tone, "aria-hidden": "true" }, of());
}

/** The card of a day with nothing pending. */
export const calmCard = (checked: string): HTMLElement =>
  el(
    "div",
    { class: "nc-calm" },
    el("span", { class: "nc-ic is-ok", "aria-hidden": "true" }, checkIcon()),
    el("div", {}, el("p", { class: "nc-calm-t attn-empty" }, "Nothing needs you"), checked ? el("p", { class: "nc-calm-m" }, `Checked ${checked}.`) : null),
  );

export interface CardFit {
  open: boolean;
  work: Worked | null;
  icon: HTMLElement;
  title: string;
  meta: string;
  status: (merged: boolean) => CardStatus;
  /** Open the item's own page on GitHub. */
  openLink: () => void;
  /** Show the card that owns the item's source; null when the page has none. */
  openCard: (() => void) | null;
}

const labelled = (label: string, title: string, icon: SVGElement, focus: string, onClick: () => void): HTMLButtonElement => {
  const node = button("", { title, onClick });
  node.classList.add("nt-labelled", "attn-btn");
  node.dataset.focus = focus;
  node.replaceChildren(icon, el("span", { class: "nt-label" }, label));
  return node;
};

/** How to put a fitted row's actions back as needsTable.ts built them, and a dressed row's words. */
const undoFit = new WeakMap<HTMLElement, () => void>();
const undoDress = new WeakMap<HTMLElement, () => void>();

/** Undo fitCard's layout of the actions: a merge in flight keeps its one row, which may open or close meanwhile. */
export function unfitCard(row: HTMLElement): void {
  undoFit.get(row)?.();
  undoFit.delete(row);
}

/** Give a card its plain row back: a merge in flight keeps its one row on the Overview too, whose rows are no cards. */
export function undressCard(row: HTMLElement): void {
  unfitCard(row);
  undoDress.get(row)?.();
  undoDress.delete(row);
}

export function fitCard(row: HTMLElement, item: AttentionItem, fit: CardFit): void {
  const text = row.querySelector<HTMLElement>(":scope > .attn-text");
  const cell = row.querySelector<HTMLElement>(":scope > .nt-cell");
  if (!text || !cell) return;
  const metaLine = text.querySelector<HTMLElement>(":scope > .attn-meta");
  // Who holds the item sits at the end of the grey line.
  const chip = text.querySelector<HTMLElement>(":scope > .nt-assignee");
  if (chip && metaLine) metaLine.append(chip);
  if (!row.classList.contains("nc")) dress(row, text, cell, metaLine, fit);
  if (!fit.open) fitActions(row, item, fit, text, cell, metaLine);
}

/** The icon, the words and the status, once per row: a merge in flight keeps its one node (prs.ts). */
function dress(row: HTMLElement, text: HTMLElement, cell: HTMLElement, metaLine: HTMLElement | null, fit: CardFit): void {
  row.classList.add("nc");
  const merged = metaLine?.getAttribute("role") === "status";
  const title = text.querySelector<HTMLElement>(":scope > .attn-title");
  const words = el("span", { class: "attn-title" }, fit.title);
  title?.replaceWith(words);
  const facts = [...(metaLine?.childNodes ?? [])];
  if (metaLine && !merged) {
    const who = [...metaLine.children];
    metaLine.replaceChildren(fit.meta, ...who);
  }
  text.before(fit.icon);
  const status = fit.status(merged);
  const said = el("span", { class: "nc-st", "data-tone": status.tone }, status.words);
  cell.before(said);
  undoDress.set(row, () => {
    row.classList.remove("nc");
    if (title) words.replaceWith(title);
    metaLine?.replaceChildren(...facts);
    metaLine?.removeAttribute("title");
    fit.icon.remove();
    said.remove();
  });
}

/** One action leads, the clock snoozes, the others go into More. */
function fitActions(row: HTMLElement, item: AttentionItem, fit: CardFit, text: HTMLElement, cell: HTMLElement, metaLine: HTMLElement | null): void {
  const actions = cell.querySelector<HTMLElement>(":scope > .attn-actions");
  if (!actions) return;
  // What the opened panel added, when this row was open before.
  for (const node of actions.querySelectorAll(":scope > :is([data-extra], .nt-assign, .nt-snooze-drop)")) node.remove();
  const undo: Array<() => void> = [];
  const built = [...actions.children];
  const clock = actions.querySelector<HTMLElement>(":scope > .nt-snooze-menu");
  const github = item.url.startsWith("https://github.com/");
  const link = (): HTMLButtonElement => labelled("Open on GitHub", "Open this on GitHub in a new tab", externalLinkIcon(), `${item.id}:github`, fit.openLink);
  const own = [...actions.querySelectorAll<HTMLButtonElement>(":scope > button[data-focus]")];

  // A chat holds or has finished the item: the way into it leads.
  const line = text.querySelector<HTMLElement>(":scope > .attn-working");
  const opener = line?.querySelector<HTMLButtonElement>(".attn-open-chat") ?? null;
  let chat: HTMLButtonElement | null = null;
  const working = !!fit.work && fit.work.status !== "waiting";
  if (line && opener && fit.work) {
    chat = labelled("Open chat", opener.title, messageIcon(), `${item.id}:chat`, () => opener.click());
    chat.classList.add("attn-open-chat");
    chat.classList.toggle("nt-primary", !working);
    const said = line.cloneNode(true) as HTMLElement;
    said.querySelector(".attn-open-chat")?.remove();
    const words =
      item.source === "community" || working
        ? (said.textContent ?? "").trim()
        : [`${fit.work.title} is waiting for you`, fit.work.note].filter(Boolean).join(" · ");
    line.remove();
    undo.push(() => text.append(line));
    if (metaLine) {
      const tail = el("span", { class: "nc-said" }, ` · ${words}`);
      const who = metaLine.querySelector(":scope > *");
      if (who) who.before(tail);
      else metaLine.append(tail);
      undo.push(() => tail.remove());
    }
  }
  if (metaLine) metaLine.title = metaLine.textContent ?? "";

  const lead =
    chat ??
    own.find((node) => node.hasAttribute("data-primary")) ??
    (github ? link() : fit.openCard ? labelled("Open card", "Show the card this item comes from", layoutGridIcon(16), `${item.id}:card`, fit.openCard) : null) ??
    own[0];
  const looks = own.map((node) => [node, node.className] as const);
  lead?.toggleAttribute("data-primary", true);
  lead?.classList.remove("btn-quiet");
  lead?.classList.add("nc-lead");

  // The community rows keep their closed line bare, and a chat at work leaves nothing to press but its own button
  // and Dismiss, which stays in the More menu so it never comes and goes as chats start and finish.
  const bare = item.source === "community" || working;
  const moved = bare
    ? working && item.source !== "community"
      ? own.filter((node) => node !== lead && node.dataset.focus === `${item.id}:dismiss`)
      : []
    : own.filter((node) => node !== lead);
  const goesToIssue = item.source === "issues" && item.open_url === item.url;
  if (!bare && github && !goesToIssue && lead?.dataset.focus !== `${item.id}:github`) moved.push(link());
  const more = moved.length
    ? rowMenu({ title: item.title }, moved, {
        icon: dotsIcon(),
        label: `More actions for ${item.title}`,
        title: `More actions: ${moved.map((node) => node.textContent).join(", ")}`,
        className: "btn-icon attn-btn",
      })
    : null;
  if (more) {
    more.classList.add("nc-menu");
    const trigger = more.querySelector<HTMLElement>(".btn-menu")!;
    trigger.dataset.menuKey = `${item.id}:overflow`;
    trigger.dataset.focus = `${item.id}:overflow`;
    for (const node of moved) {
      node.classList.remove("btn-icon", "nt-primary");
      // A dialog or a redraw hands the focus back to the action; in a closed menu it goes to the More button.
      const focus = node.focus.bind(node);
      node.focus = (options) => (node.closest<HTMLElement>(".menu")?.hidden ? trigger.focus(options) : focus(options));
    }
  }
  actions.replaceChildren(...[lead, more, bare ? null : clock].filter((node): node is HTMLElement => !!node));
  undoFit.set(row, () => {
    for (const step of undo) step();
    for (const [node, look] of looks) {
      node.className = look;
      node.removeAttribute("role");
      node.removeAttribute("tabindex");
      Reflect.deleteProperty(node, "focus");
    }
    actions.replaceChildren(...built);
  });
}
