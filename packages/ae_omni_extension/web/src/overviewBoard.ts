// The Admin Center's Overview as a summary board (2026-12-11; replaces the list, the Done list and the card wall
// on a server with area tabs).
//
// Why: the Overview had grown into a long list beside a wall of every card, and the owner had to read all of it to
// learn where to go. The board says which tab to open and what waits there: one band per area that has anything in
// Needs you (overviewBand.ts, 2026-12-23; a card with a row per source before), and a chip per quiet area.
//
// It reads the stores the list and the tab badges read (attentionStore.ts, needsModel.ts, tiles.ts) and adds no
// request, so its numbers always equal the badges. The master Review all comes from the list (needsTable.ts
// reviewAll), built from every item whatever the list's hidden "Assigned to me" and source filters say.
//
// Layout is container queries on the board itself (style.css, .ob). Nothing here measures a width.

import { describeError } from "./api";
import { onAttention, getAttention, uncounted } from "./attentionStore";
import { attentionView } from "./attentionView";
import { onCardState } from "./cardState";
import { button, el, replaceChildren } from "./dom";
import { areaCounts, areaLabel, buildAreas, sourcesOfArea, unreadSources } from "./needsModel";
import type { MasterReview } from "./needsTable";
import { areaBand, type BandOptions, countWords } from "./overviewBand";
import { areaChip } from "./rail";
import { DOMAINS, onTiles } from "./tiles";

export interface BoardOptions extends BandOptions {
  /** The list's master Review all as it last drew it (null: none to offer). */
  review: () => MasterReview | null;
  /** Call *listener* after every draw of the list; returns the function that stops it. */
  onReview: (listener: () => void) => () => void;
}

export function mountOverviewBoard(host: HTMLElement, options: BoardOptions): () => void {
  const summary = el("span", { class: "meta ob-sum" });
  const note = el("div", { class: "ob-note", role: "status", "aria-live": "polite" });
  const review = button("Review all", {
    kind: "primary",
    title: "",
    onClick: async (node) => {
      const master = options.review();
      if (master) await master.run(node, note);
    },
  });
  review.classList.add("ob-review");
  review.dataset.obFocus = "review";
  const heading = el("h2", { class: "ob-h", id: "ob-h", tabindex: "-1" }, "Needs you");
  const top = el("div", { class: "ob-top" }, heading, summary, note, review);
  const grid = el("div", { class: "ob-grid" });
  const quiet = el("div", { class: "ob-quiet", role: "group", "aria-labelledby": "ob-quiet-lab" });
  const root = el("section", { class: "ob", "aria-labelledby": "ob-h", "data-state": "loading" }, top, grid, quiet);
  host.replaceChildren(root);

  const drawReview = (): void => {
    const master = getAttention().data ? options.review() : null;
    review.hidden = !master;
    if (!master) return;
    const words = `Review all ${master.total}`;
    if (review.textContent !== words) review.textContent = words;
    review.title = master.title;
  };

  const draw = (): void => {
    const { data, error } = getAttention();
    // A redraw replaces the bands and the chips: a focused button or chip gets its focus back on the new node
    // (fix round 1, 2026-12-11: chips too).
    const active = document.activeElement as HTMLElement | null;
    const focused = active && (grid.contains(active) || quiet.contains(active)) ? active.closest<HTMLElement>("[data-ob-focus]") : null;
    const focusArea = focused?.closest<HTMLElement>("[data-area]")?.dataset.area ?? "";
    drawReview();
    if (!data) {
      // Before the first read: the list's quiet "Reading..." in the summary's place; nothing below it yet. A first
      // read that failed says so in the list's words (fix round 1, 2026-12-11), never "Reading..." for ever.
      root.dataset.state = error ? "error" : "loading";
      summary.textContent = error ? `Needs you could not be read (${describeError(error)}). Reload the page to try again.` : "Reading...";
      replaceChildren(grid, []);
      replaceChildren(quiet, []);
      if (focused) heading.focus({ preventScroll: true });
      return;
    }
    const unread = unreadSources(data);
    const view = attentionView(data);
    const areas = new Map(buildAreas(view.items).map((area) => [area.id, area.items.filter((item) => !uncounted(item))]));
    const bands: HTMLElement[] = [];
    const chips: HTMLElement[] = [];
    for (const domain of DOMAINS) {
      const counts = areaCounts(domain.id);
      const busy = !!counts && counts.urgent + counts.review > 0;
      const missed = sourcesOfArea(domain.id).filter((source) => unread.has(source));
      if (busy || missed.length) {
        bands.push(areaBand(domain, areas.get(domain.id) ?? [], missed, options));
        continue;
      }
      const chip = areaChip(domain, { openTab: options.openTab, tabs: options.hasTab });
      if (!chip) continue;
      if (chip.matches("button")) {
        chip.setAttribute("aria-label", `Open the ${areaLabel(domain.id)} tab: nothing needs you`);
        chip.dataset.obFocus = `chip:${domain.id}`;
      }
      chips.push(chip);
    }
    const total = bands.length + chips.length;
    if (bands.length) {
      root.dataset.state = "busy";
      const words = countWords(view.urgent, view.review) || "Nothing counted";
      summary.textContent = `${words}, in ${bands.length} of ${total} ${total === 1 ? "area" : "areas"}`;
    } else {
      root.dataset.state = "calm";
      summary.textContent = total ? `Every area is quiet` : "Nothing to show yet";
    }
    replaceChildren(grid, bands);
    replaceChildren(quiet, chips.length ? [el("span", { class: "ob-quiet-lab", id: "ob-quiet-lab" }, "Nothing needs you"), ...chips] : []);
    if (focused) refocus(focused.dataset.obFocus ?? "", focusArea);
  };

  /**
   * Focus the node that now stands for *key*: the same node; when it left, or is a third cell that a phone hides, its
   * area's head, or its chip once the area turned quiet; anything gone gives the board's heading.
   */
  const refocus = (key: string, area: string): void => {
    for (const id of [key, `head:${area}`, `chip:${area}`]) {
      const node = root.querySelector<HTMLElement>(`[data-ob-focus="${CSS.escape(id)}"]`);
      node?.focus({ preventScroll: true });
      if (node && document.activeElement === node) return;
    }
    heading.focus({ preventScroll: true });
  };

  draw();
  const stops = [onAttention(draw), onTiles(draw), onCardState(draw), options.onReview(drawReview)];
  return () => {
    for (const stop of stops) stop();
  };
}
