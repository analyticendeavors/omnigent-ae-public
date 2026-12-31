// Needs you rows from the Shorts review source (2026-12-19, the Social tab's Shorts review).
//
// One row per stream with a review open. The server builds every string (the title "2 Shorts need you", the meta
// "AE · <stream title>"); the row's one action is Review Shorts, which opens the review of that stream on the
// Social tab through the nav seam. The server sends the row with Dismiss; this file adds the button as the primary.

import type { AttentionItem } from "./api";
import type { Panel } from "./attention";
import { el } from "./dom";
import { chevronRightIcon } from "./icons";
import { openShortsReview, reviewVideoOf } from "./shortsReview/nav";
import { sayInRow } from "./rowMessages";

/** The row's Review Shorts button. *say* puts the line in the row (the table's message line, held 30 s). */
export function shortsReviewButton(
  p: Panel,
  item: AttentionItem,
  say: (text: string, kind: "error" | "info" | "ok") => void = (text, kind) => sayInRow(p, item.id, text, kind, p.root),
): HTMLButtonElement {
  const node = el("button", {
    type: "button",
    class: "btn btn-quiet nt-labelled attn-btn nt-shorts-review",
    title: "Open the review of this stream's Shorts",
    "data-focus": `${item.id}:review-shorts`,
  });
  node.append(el("span", { class: "nt-label" }, "Review Shorts"), chevronRightIcon());
  node.addEventListener("click", () => {
    const video = reviewVideoOf(item.id);
    if (!video || !openShortsReview(video)) say("Open the Social tab to review these Shorts.", "info");
  });
  return node;
}
