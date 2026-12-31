// The list's Review all as a split button (2026-12-17): the main part is Review all, the arrow beside it opens a
// two-row menu (Urgent only, Everything). Both rows start through the same reviewEverything path as the button.
import type { AttentionItem } from "./api";
import { BATCH_MAX, type Block, type Panel, plural, reviewEverything, reviewGroups, reviewingSource, reviewSource, sourceReviewable } from "./attention";
import { SOURCE_NAMES } from "./attentionStore";
import { el } from "./dom";
import { chevronIcon } from "./icons";
import { attachPopover, type Popover } from "./socialMenu";

export interface ReviewSplit {
  node: HTMLElement;
  popover: Popover;
}

const countOf = (groups: AttentionItem[][]): number => groups.reduce((sum, group) => sum + group.length, 0);

/**
 * Wrap *main* (the Review all button over *items*, the reviewable ones) with the menu arrow. Null when there is
 * nothing to choose: no urgent item among them, or every one of them urgent. *blocks* (a card list, 2026-12-22) adds one
 * line per source, which starts that source's own Review; two sources are a choice too, and so is one source when its own
 * Review (one chat, BATCH_MAX items) is not what Review all does.
 */
export function reviewSplit(p: Panel, main: HTMLButtonElement, items: AttentionItem[], blocks: Block[] = []): ReviewSplit | null {
  const urgent = items.filter((item) => item.tone === "urgent");
  const sources = blocks.filter((block) => sourceReviewable(p, block).length > 0);
  const mixed = urgent.length > 0 && urgent.length < items.length;
  const everything = reviewGroups(items);
  const same = everything.length === 1 && sources.length === 1 && everything[0]!.length === sourceReviewable(p, sources[0]!).length;
  if (!mixed && (!sources.length || same)) return null;
  const trigger = el("button", {
    type: "button",
    class: "btn btn-primary nt-split-arrow",
    title: "Choose what to review: urgent only, or everything",
    "aria-label": "Choose what to review",
    "aria-haspopup": "menu",
    "aria-controls": "nt-review-menu",
    "data-focus": "tool:review-menu",
  }, chevronIcon());
  const menu = el("div", { class: "sv-pop nt-split-menu", id: "nt-review-menu", role: "menu", "aria-label": "What to review" });
  const node = el("span", { class: "nt-split" }, main, trigger, menu);
  const popover = attachPopover(trigger, menu, undefined, true);
  const rows = (
    [
      ...(mixed ? [{ key: "urgent", label: "Urgent only", tone: "urgent", pool: urgent }] as const : []),
      { key: "every", label: "Everything", tone: "review", pool: items },
    ] as const
  ).map((choice) => {
    const groups = reviewGroups(choice.pool);
    const total = countOf(groups);
    const sub = `${plural(total, "item")}, ${plural(groups.length, "chat")}`;
    const row = el(
      "button",
      {
        type: "button",
        class: "sv-menu-item nt-split-item",
        role: "menuitem",
        tabindex: "-1",
        title: `${groups.length === 1 ? "Opens 1 chat" : `Opens ${groups.length} chats`} that read ${choice.key === "urgent" ? "only the urgent items" : "every listed item"}. It changes nothing.`,
        "data-focus": `tool:review-${choice.key}`,
      },
      el("span", { class: "nt-split-words" }, choice.label, el("small", {}, sub)),
      el("span", { class: `nt-pill nt-pill-${choice.tone}`, "aria-hidden": "true" }, String(total)),
    );
    row.addEventListener("click", () => {
      popover.close(true);
      void reviewEverything(p, groups, trigger, node.closest<HTMLElement>(".attn-tools") ?? node);
    });
    return row;
  });
  for (const block of sources) {
    const count = sourceReviewable(p, block).length;
    const row = el(
      "button",
      {
        type: "button",
        class: "sv-menu-item nt-split-item",
        role: "menuitem",
        tabindex: "-1",
        title: `Opens one chat that reads ${count > BATCH_MAX ? `the first ${BATCH_MAX} items` : "every item"} of ${SOURCE_NAMES[block.source]} and reports one root cause per item. It changes nothing.`,
        "data-focus": `tool:review-source:${block.source}`,
        "aria-disabled": String(reviewingSource(block.source)),
      },
      el("span", { class: "nt-split-words" }, SOURCE_NAMES[block.source]),
      el("span", { class: "nt-pill nt-split-n" }, count > BATCH_MAX ? `${BATCH_MAX} of ${count}` : String(count)),
    );
    row.addEventListener("click", () => {
      if (reviewingSource(block.source)) return;
      popover.close(true);
      void reviewSource(p, block, trigger, node.closest<HTMLElement>(".attn-tools") ?? node);
    });
    rows.push(row);
  }
  menu.append(...rows);
  // The popover's own click listener ran first: on opening, the focus moves to the first row.
  trigger.addEventListener("click", () => {
    if (popover.isOpen()) rows[0].focus({ preventScroll: true });
  });
  main.addEventListener("click", () => popover.close());
  menu.addEventListener("keydown", (event) => {
    if (event.key === "Tab") return popover.close(true);
    const at = rows.indexOf(document.activeElement as HTMLButtonElement);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: rows.length - 1 }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    rows[(to + rows.length) % rows.length].focus();
  });
  return { node, popover };
}
