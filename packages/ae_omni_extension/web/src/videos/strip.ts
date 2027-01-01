// The strip above the co-host's schedule (2026-12-31, the owner's vote 3B): one line per blog post that waits, and
// nothing when none does. A post answered while the page was open keeps its line for the visit and says who answered.

import { el, replaceIfChanged } from "../dom";
import type { VideosAdapter } from "./adapter";
import { STATE_WORDS, type VideoRow, type VideosList, whenWords, whoAnswered } from "./model";

export interface Strip {
  root: HTMLElement;
  draw(list: VideosList | null): void;
}

export function createStrip(adapter: VideosAdapter, now: () => number = () => Date.now()): Strip {
  const root = el("div", { class: "vp-strips", hidden: true });
  /** Posts that waited at some time in this visit. */
  const seen = new Set<string>();
  let drawn = "";

  function line(row: VideoRow): HTMLElement {
    const picture = el("span", { class: "vp-sb-p" });
    if (row.pictures?.thumb) {
      const img = el("img", { alt: "", "data-thumb": row.pictures.thumb.sha256 });
      void adapter.picture(row, "thumb").then((src) => (img.src = src), () => undefined);
      picture.append(img);
    }
    const answer = row.answer;
    if (!row.waiting && answer) {
      const said = `${whoAnswered(answer)}. ${answer.state === "done" ? (answer.answer === "skip" ? "Its draft page is deleted" : "It is on the website") : STATE_WORDS[answer.state]}.`;
      return el("div", { class: "vp-sb" }, picture, el("div", {}, el("b", {}, `Blog post: ${row.title}`), el("p", { role: "status" }, said)));
    }
    const when = whenWords("video", row, now());
    const goes = answer?.state === "failed" ? "The last answer failed." : when.time ? `Goes out with the video, ${when.time}.` : `${when.lead.replace(/^With/, "Goes out with")}.`;
    return el(
      "div",
      { class: "vp-sb" },
      picture,
      el("div", {}, el("b", {}, `Blog post to approve: ${row.title}`), el("p", {}, `${goes} You or ${adapter.other} can answer${answer?.state === "failed" ? " again" : ""}.`)),
      el("a", { class: "btn btn-primary", href: `#blog/${row.slug}`, "aria-label": `Review: ${row.title}`, "data-focus-key": row.slug }, "Review"),
    );
  }

  return {
    root,
    draw: (list) => {
      const rows = list?.videos ?? [];
      for (const row of rows) if (row.waiting) seen.add(row.slug);
      const shown = rows.filter((row) => row.waiting || (row.answer && seen.has(row.slug)));
      const key = JSON.stringify(shown);
      if (key === drawn) return;
      drawn = key;
      root.hidden = !shown.length;
      replaceIfChanged(root, shown.map(line));
    },
  };
}
