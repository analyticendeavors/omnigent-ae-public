// The Needs you row for blog posts that wait for approval (2026-12-31, the Social tab's Videos place).
//
// The server sends one row for all of them and builds its words; this file adds the button as the primary. It opens
// the post, or the Videos place when several wait, through the Overview board's own way there (overviewBand.ts).

import type { AttentionItem } from "./api";
import type { Panel } from "./attention";
import { el } from "./dom";
import { chevronRightIcon } from "./icons";
import { sayInRow } from "./rowMessages";

/** The row's Review button. *open* answers false when the page has no Social tab; the row then says so. */
export function blogReviewButton(p: Panel, item: AttentionItem, open?: (item: AttentionItem) => boolean): HTMLButtonElement {
  const many = (item.count ?? 1) > 1;
  const node = el("button", {
    type: "button",
    class: "btn btn-quiet nt-labelled attn-btn",
    title: many ? "Open the videos on the Social tab" : "Open this blog post on the Social tab",
    "data-focus": `${item.id}:review-blog`,
  });
  node.append(el("span", { class: "nt-label" }, many ? "Review posts" : "Review post"), chevronRightIcon());
  node.addEventListener("click", () => {
    if (!open?.(item)) sayInRow(p, item.id, `Open the Social tab to review ${many ? "these posts" : "this post"}.`, "info", p.root);
  });
  return node;
}
