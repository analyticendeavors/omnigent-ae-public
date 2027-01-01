// The channel report above the scorecard in Stats (2026-12-31, the owner's vote 3C): each channel's three numbers and
// three ideas, and the whole report as text, which is read only when it is opened.

import { type Child, el, replaceIfChanged } from "../dom";
import { chevronRightIcon } from "../icons";
import { renderMarkdown } from "../issueReader";
import { oneRead } from "../oneRead";
import { PACIFIC } from "./model";
import type { Filter } from "../social/model";
import { chan } from "../social/rail";
import { CHANNEL_FULL_NAMES, zonedParts } from "../socialWords";
import type { DetailsAdapter } from "./detailsAdmin";
import { channelsOf, type Report, reportWords, tilesOf } from "./reportModel";

export interface ReportView {
  root: HTMLElement;
  /** On screen or not; turned on, it reads. *hcName*: the channel's full name, which the server holds. */
  show(on: boolean, filter: Filter, hcName?: string): void;
  poll(): void;
  stop(): void;
}

export function createReport(adapter: DetailsAdapter, open: (url: string) => void): ReportView {
  let report: Report | null = null;
  let on = false;
  let filter: Filter = "all";
  let hcName: string | undefined;
  let unfolded = false;
  /** The whole text, by the head of its report (all but the text); "failed" when a part did not come. */
  let whole: { date: string; head: string; text: string | null; failed: boolean } | null = null;
  const headOf = ({ text: _text, part: _part, ...head }: Report): string => JSON.stringify(head);
  /** When the last good read landed, and whether a later one failed. */
  let readAt = 0;
  let old = false;

  const words = el("span", {});
  const top = el("div", { class: "cr-cs" });
  const fold = el("button", { type: "button", class: "vc-fold", "aria-expanded": "false", "aria-controls": "cr-whole" }, chevronRightIcon(16), el("b", {}, "The whole report"), el("span", {}, "What worked, what did not, search words, playlists"));
  const text = el("div", { class: "cr-w", id: "cr-whole", hidden: true });
  const stale = el("p", { class: "vp-nt", role: "status", hidden: true });
  const root = el("section", { class: "ls cr", hidden: true, "aria-label": "Channel report" }, el("div", { class: "cr-h" }, el("h3", {}, "Channel report"), words), stale, top, fold, text);
  const reader = oneRead(
    () => adapter.report(),
    (next) => {
      report = next;
      readAt = Date.now();
      old = false;
      draw();
    },
    () => {
      old = true;
      draw();
    },
  );
  fold.addEventListener("click", () => {
    unfolded = !unfolded;
    if (!unfolded) whole = null; // opened again, it is read again
    draw();
  });

  async function readWhole(date: string, head: string): Promise<void> {
    const mine = { date, head, text: null as string | null, failed: false };
    whole = mine;
    drawWhole();
    try {
      let all = "";
      for (let part = 1, parts = 1; part <= parts; part++) {
        const got = await adapter.report(date, part);
        if (!got) throw new Error("gone");
        parts = got.parts;
        all += got.text;
      }
      mine.text = all;
    } catch {
      mine.failed = true;
    }
    if (whole === mine) drawWhole();
  }
  function drawWhole(): void {
    if (whole?.text != null) return text.replaceChildren(el("div", { class: "ir-body" }, renderMarkdown(whole.text, { open })));
    if (!whole?.failed) return text.replaceChildren(el("p", { class: "vp-nt", role: "status" }, "Reading the report..."));
    const again = el("button", { type: "button", class: "vp-lnk" }, "Try again");
    again.addEventListener("click", () => {
      fold.focus({ preventScroll: true });
      if (whole) void readWhole(whole.date, whole.head);
    });
    text.replaceChildren(el("p", { class: "vp-nt", role: "alert" }, "The whole report could not be read. "), again);
  }

  function channel(at: Report, id: "ae" | "hc"): HTMLElement {
    const { ideas = [] } = at.channels[id]!;
    const tiles = tilesOf(at.channels[id]!);
    return el(
      "section",
      { class: "cr-c", "data-channel": id },
      el("h4", {}, chan(id), id === "hc" ? (hcName ?? CHANNEL_FULL_NAMES.hc) : CHANNEL_FULL_NAMES.ae),
      tiles.length ? el("ul", { class: "cr-ns" }, ...tiles.map((tile) => el("li", { class: tile.tone && `is-${tile.tone}` }, el("b", {}, tile.value), el("span", {}, tile.label), tile.note ? el("small", {}, tile.note) : null))) : null,
      ideas.length ? el("ol", {}, ...ideas.map((idea) => el("li", {}, idea))) : null,
    );
  }

  function draw(): void {
    root.hidden = !on || !report;
    if (!report || root.hidden) return;
    const at = report;
    words.textContent = reportWords(at);
    const from = zonedParts(readAt, PACIFIC);
    stale.hidden = !old;
    const staleWords = old ? `Could not read it again, this is from ${from.date}, ${from.time}.` : "";
    if (stale.textContent !== staleWords) stale.textContent = staleWords;
    const ids = channelsOf(at, filter);
    const nodes: Child[] = ids.length ? ids.map((id) => channel(at, id)) : [el("p", { class: "vp-nt" }, "Nothing on this channel in this report.")];
    replaceIfChanged(top, nodes);
    fold.setAttribute("aria-expanded", String(unfolded));
    fold.classList.toggle("is-open", unfolded);
    text.hidden = !unfolded;
    if (unfolded && whole?.head !== headOf(at)) void readWhole(at.date, headOf(at));
  }

  return {
    root,
    show: (next, channels, name) => {
      if (next && !on) reader.poll();
      on = next;
      filter = channels;
      hcName = name;
      draw();
    },
    poll: () => {
      if (on) reader.poll();
    },
    stop: reader.stop,
  };
}
