// The Box health band's tiles (2026-12-23, boxHealth.ts): Heat, CPU, GPU, Memory and Disk with the value
// now, a line of the last 24 hours and the day's lowest and highest value, then Leftovers with what a clean
// up would free and its button.
//
// CPU and GPU took the place of one Load tile on 2026-12-29 (the owner's pick from a vote page). A box
// without a GPU reading has no GPU tile, and without a CPU busy percent (an older relay, the first pass after
// a restart) the CPU tile is the Load tile it was.
//
// Why: the old tiles said one number each, so "is this normal for today?" needed the Details window. The
// owner picked the day line from a vote page (2026-12-23).
//
// Colours come from the server's areas, never from the numbers here; the GPU has no area and is green
// whenever it was read, because a busy GPU is work and not a fault. A tile that is amber or red gets an
// edge and a word, so its state never rests on colour alone. The server's own text for an area stands in
// when the details lack a field, and its full sentence is the tile's tooltip.
//
// The tiles are built once and filled again on every read: the Clean up button keeps the focus, and the
// dialog it opened can give the focus back to it.

import type { BoxActionOffer, BoxArea, BoxHealthView, BoxMount } from "./api";
import { el, replaceChildren } from "./dom";
import { chevronRightIcon } from "./icons";

const KB = 1024;

/** Bytes as short words: "482 MB", "13 GB". */
export function sizeText(bytes: number | null | undefined): string {
  if (bytes == null) return "n/a";
  for (const [unit, size] of [
    ["TB", KB ** 4],
    ["GB", KB ** 3],
    ["MB", KB ** 2],
    ["KB", KB],
  ] as const) {
    if (bytes >= size) {
      const amount = bytes / size;
      return `${amount >= 10 ? Math.round(amount) : amount.toFixed(1)} ${unit}`;
    }
  }
  return `${Math.round(bytes)} B`;
}

/** The cleanups the box offers now; none while cleanup is switched off on the box. */
const offersNow = (view: BoxHealthView): BoxActionOffer[] =>
  view.details.cleanup?.enabled === false ? [] : (view.actions ?? []);

/** The offers that can run now: what the Leftovers tile counts and its button opens. */
export const runnableOffers = (view: BoxHealthView): BoxActionOffer[] =>
  offersNow(view).filter((offer) => offer.can_run);

const OFFER_WORDS: Record<string, string> = {
  claude_scratch: "Claude temp folders",
  tmp_litter: "Old files in /tmp",
  review_checkouts: "Review checkouts",
  docker_prune: "Old Docker images",
};

/** One word for an area that is not fine; it has to fit amber and red alike. */
const WORDS: Record<BoxArea["id"], string> = {
  heat: "Hot",
  cpu: "Busy",
  memory: "Tight",
  storage: "Almost full",
  bloat: "Needs a look",
};

type TileId = BoxArea["id"] | "gpu";

const LABELS: Record<TileId, string> = {
  heat: "Heat",
  cpu: "CPU",
  gpu: "GPU",
  memory: "Memory",
  storage: "Disk",
  bloat: "Leftovers",
};

const ORDER: ReadonlyArray<TileId> = ["heat", "cpu", "gpu", "memory", "storage", "bloat"];

/** Whether the box has a GPU to show: read now, or in the last day (one missed reading keeps the tile). */
export const hasGpu = (view: BoxHealthView): boolean =>
  view.details.heat?.gpu_busy_pct != null || (view.history?.gpu_busy_pct ?? []).some((value) => value != null);

export interface TileView {
  id: TileId;
  label: string;
  tone: BoxArea["tone"];
  /** The value now; `plain` when it is the server's own text and not a number to set large. */
  value: string;
  plain: boolean;
  sub: string;
  /** Said when the tile is amber or red. */
  word: string | null;
  /** "24 h: 63 to 100C", "No history yet", or what a clean up would remove. */
  foot: string;
  title: string;
  /** The day line, or null when there is nothing to draw. */
  line: { values: Array<number | null>; low: number; high: number; limit: number | null } | null;
}

/** The fullest mount and whether its space or its inodes are, as the server words and records it. */
function fullest(mounts: BoxMount[]): { mount: BoxMount; pct: number; inodes: boolean } | null {
  let worst: { mount: BoxMount; pct: number; inodes: boolean } | null = null;
  for (const mount of mounts) {
    for (const [pct, inodes] of [[mount.space_pct, false], [mount.inodes_pct, true]] as const) {
      if (pct != null && (!worst || pct > worst.pct)) worst = { mount, pct, inodes };
    }
  }
  return worst;
}

function now(view: BoxHealthView, id: TileId): { value: string; sub: string } | null {
  const { heat, cpu, memory, mounts } = view.details;
  if (id === "heat" && heat?.cpu_c != null) {
    return { value: `${Math.round(heat.cpu_c)}C`, sub: heat.nvme_c == null ? "" : `SSD ${Math.round(heat.nvme_c)}C` };
  }
  if (id === "cpu" && cpu) {
    return cpu.busy_pct == null
      ? { value: String(Math.round(cpu.load1)), sub: `of ${cpu.threads}` }
      : { value: `${Math.round(cpu.busy_pct)}%`, sub: `load ${Math.round(cpu.load1)}` };
  }
  if (id === "gpu" && heat?.gpu_busy_pct != null) {
    return { value: `${Math.round(heat.gpu_busy_pct)}%`, sub: heat.gpu_c == null ? "" : `${Math.round(heat.gpu_c)}C` };
  }
  if (id === "memory" && memory?.used_pct != null) {
    // "30 of 132 GB": the unit once when both sizes share it.
    const [used, total] = [sizeText(memory.used_b), sizeText(memory.total_b)];
    const unit = total.slice(total.indexOf(" "));
    return { value: `${Math.round(memory.used_pct)}%`, sub: `${used.endsWith(unit) ? used.slice(0, -unit.length) : used} of ${total}` };
  }
  if (id === "storage") {
    const worst = fullest(mounts ?? []);
    if (!worst) return null;
    const { mount, inodes } = worst;
    const where = mount.path === "/" ? "" : `${mount.path} `;
    return {
      value: `${Math.round(worst.pct)}%`,
      sub: inodes ? `${where}inodes` : `${where}${sizeText(mount.size_b - mount.used_b)} free`,
    };
  }
  return null;
}

/** The CPU tile shows the load: the reading has no busy percent. */
const showsLoad = (view: BoxHealthView, id: TileId): boolean => id === "cpu" && view.details.cpu?.busy_pct == null;

function dayOf(view: BoxHealthView, id: TileId): { line: TileView["line"]; foot: string } {
  const { history, details } = view;
  const load = showsLoad(view, id);
  const [values, unit] = (
    {
      heat: [history?.cpu_c, "C"],
      cpu: [load ? history?.load1 : history?.cpu_busy_pct, load ? "" : "%"],
      gpu: [history?.gpu_busy_pct, "%"],
      memory: [history?.mem_pct, "%"],
      storage: [history?.disk_pct, "%"],
      bloat: [undefined, ""],
    } as const
  )[id];
  const seen = (values ?? []).filter((value): value is number => value != null);
  if (!values || !seen.length) return { line: null, foot: "No history yet" };
  const [low, high] = [Math.min(...seen), Math.max(...seen)];
  // Fixed scales, so a flat day looks flat; load has no top of its own and grows with the day.
  const limit = load ? (details.cpu?.threads ?? null) : null;
  const scale =
    id === "heat" ? { low: 30, high: 110 } : load ? { low: 0, high: Math.max((limit ?? 0) * 1.25, high, 1) } : { low: 0, high: 100 };
  const ends = [Math.round(low), Math.round(high)];
  return {
    line: { values, ...scale, limit },
    foot: `24 h: ${ends[0] === ends[1] ? ends[0] : ends.join(" to ")}${unit}`,
  };
}

/**
 * For the tooltip: the line holds the highest reading of each 15 minutes, so the day's low is the lowest of
 * those; and when the day's highest was, in the viewer's time.
 */
function dayNotes(view: BoxHealthView, line: TileView["line"]): string[] {
  if (!line) return [];
  const { values } = line;
  const high = Math.max(...values.filter((value): value is number => value != null));
  const { end, step_s } = view.history;
  const at = Date.parse(end ?? "") - (values.length - 1 - values.lastIndexOf(high)) * step_s * 1000;
  return [
    "Highest reading of every 15 minutes, last 24 hours",
    ...(Number.isNaN(at)
      ? []
      : [`Highest ${Math.round(high)} at about ${new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`]),
  ];
}

/** The server's own words for an area, in place of numbers. */
const serverSays = (area: BoxArea | undefined, foot = ""): Pick<TileView, "value" | "sub" | "foot" | "plain"> => ({
  value: area?.value ?? "not read",
  sub: "",
  foot,
  plain: true,
});

/** The size of *offers*, or their count where nothing has a size. */
const offered = (offers: BoxActionOffer[]): string => {
  const bytes = offers.reduce((sum, offer) => sum + offer.bytes, 0);
  return bytes ? sizeText(bytes) : offers.reduce((sum, offer) => sum + offer.count, 0).toLocaleString("en-US");
};

function leftovers(
  view: BoxHealthView,
  area: BoxArea | undefined,
): Pick<TileView, "value" | "sub" | "foot" | "plain"> & { title?: string } {
  // Not scanned yet: say that, never that there is nothing.
  if (!area || area.tone === "grey") return serverSays(area);
  if (view.details.cleanup?.enabled === false) return serverSays(area, "Clean up is off");
  const offers = runnableOffers(view);
  if (!offers.length) {
    const waiting = offersNow(view);
    if (waiting.length) {
      const why = waiting.find((offer) => offer.why_not)?.why_not;
      return { value: offered(waiting), sub: "", foot: "Can not run now", plain: false, ...(why ? { title: why } : {}) };
    }
    return area.tone === "green" ? { value: "0 GB", sub: "", foot: "Nothing to clear up", plain: false } : serverSays(area);
  }
  return {
    value: offered(offers),
    sub: "can go",
    foot: offers.length === 1 ? (OFFER_WORDS[offers[0]!.id] ?? offers[0]!.label) : `${offers.length} clean ups`,
    plain: false,
  };
}

/** The tiles of a view, in the page's order: six, or five without a GPU. */
export function tileViews(view: BoxHealthView): TileView[] {
  return ORDER.filter((id) => id !== "gpu" || hasGpu(view)).map((id) => {
    const area = view.areas.find((one) => one.id === id);
    const tone = area?.tone ?? (id === "gpu" && now(view, id) ? "green" : "grey");
    const base = {
      id,
      label: showsLoad(view, id) ? "Load" : LABELS[id],
      tone,
      title: area?.title ?? "",
      word: id !== "gpu" && (tone === "amber" || tone === "red") ? WORDS[id] : null,
    };
    if (id === "bloat") return { ...base, ...leftovers(view, area), line: null };
    // Grey means not read: partial details must not show as a reading.
    let read = tone === "grey" ? null : now(view, id);
    // The server grades more mounts than it sends: a fuller one may be off the list.
    if (read && id === "storage" && Number(/(\d+)%/.exec(area?.value ?? "")?.[1]) > Math.round(fullest(view.details.mounts ?? [])!.pct)) {
      read = null;
    }
    // A missed GPU reading keeps the day it has: its tile is there only because of that day.
    if (!read && id !== "gpu" && (tone === "grey" || id === "storage")) return { ...base, ...serverSays(area), line: null };
    const value = read ?? { value: area?.value ?? "not read", sub: "" };
    const day = dayOf(view, id);
    return { ...base, ...value, plain: !read, ...day, title: [base.title, ...dayNotes(view, day.line)].filter(Boolean).join("\n") };
  });
}

// ── drawing ─────────────────────────────────────────────────────────────────

const SVG_NS = "http://www.w3.org/2000/svg";
const [W, H] = [200, 40];

/** The day line in a 200 by 40 box that stretches with its tile; a missing point breaks it. */
function dayLine({ values, low, high, limit }: NonNullable<TileView["line"]>): SVGElement {
  const y = (value: number) => (H - 3 - ((Math.min(Math.max(value, low), high) - low) / (high - low)) * (H - 8)).toFixed(1);
  const x = (index: number) => ((index / Math.max(1, values.length - 1)) * (W - 6)).toFixed(1);
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "bt-line");
  const path = (cls: string, d: string) => {
    const node = document.createElementNS(SVG_NS, "path");
    node.setAttribute("class", cls);
    node.setAttribute("d", d);
    svg.append(node);
  };
  if (limit != null) path("bt-limit", `M0 ${y(limit)}H${W}`);
  let d = "";
  let drawing = false;
  values.forEach((value, index) => {
    if (value == null) {
      drawing = false;
      return;
    }
    // "h.01": a point between two gaps still shows, as a dot (round line ends).
    const alone = !drawing && values[index + 1] == null;
    d += `${drawing ? "L" : "M"}${x(index)} ${y(value)}${alone ? "h.01" : ""}`;
    drawing = true;
  });
  path("bt-day", d);
  return svg;
}

const tileNode = (id: TileId, middle: HTMLElement | null = null): HTMLElement =>
  el(
    "li",
    { class: "bt", "data-area": id },
    el("span", { class: "bt-top" }, el("span", { class: "band-dot", "aria-hidden": "true" }), el("span", { class: "bt-label" })),
    el("span", { class: "bt-now" }, el("span", { class: "bt-value" }), " ", el("span", { class: "bt-sub" })),
    el("span", { class: "bt-mid" }, middle),
    el(
      "span",
      { class: "bt-foot" },
      el("b", { class: "bt-word" }),
      el("span", { class: "bt-sep" }),
      el("span", { class: "bt-day-text" }),
    ),
  );

/** The tiles for *view*; *clean* makes the Clean up button (boxHealth.ts, which owns the confirm step). */
export function tilesNode(view: BoxHealthView, clean: HTMLButtonElement): HTMLElement {
  clean.append("Clean up", chevronRightIcon());
  const list = el(
    "ul",
    { class: "bt-tiles", "aria-label": "Readings" },
    ...tileViews(view).map(({ id }) => tileNode(id, id === "bloat" ? clean : null)),
  );
  fillTiles(list, view);
  return list;
}

const TONES: Record<BoxArea["tone"], string> = { green: "ok", amber: "warn", red: "err", grey: "idle" };

/** Write *view* into the tiles, in place. */
export function fillTiles(list: HTMLElement, view: BoxHealthView): void {
  // The GPU tile is the one that can come or go between two reads.
  const gpu = list.querySelector('[data-area="gpu"]');
  if (!hasGpu(view)) gpu?.remove();
  else if (!gpu) list.querySelector('[data-area="cpu"]')?.after(tileNode("gpu"));
  for (const tile of tileViews(view)) {
    const node = list.querySelector<HTMLElement>(`[data-area="${tile.id}"]`);
    if (!node) continue;
    const set = (selector: string, text: string) => {
      const part = node.querySelector(selector);
      if (part && part.textContent !== text) part.textContent = text;
    };
    node.dataset.tone = TONES[tile.tone];
    node.title = tile.title;
    node.classList.toggle("is-plain", tile.plain);
    set(".bt-label", tile.label);
    set(".bt-value", tile.value);
    set(".bt-sub", tile.sub);
    set(".bt-word", tile.word ?? "");
    set(".bt-sep", tile.word && tile.foot ? ", " : "");
    set(".bt-day-text", tile.foot);
    if (tile.id === "bloat") {
      const clean = node.querySelector<HTMLButtonElement>("button");
      if (clean) clean.hidden = !runnableOffers(view).length;
    } else {
      const middle = node.querySelector(".bt-mid");
      if (middle) replaceChildren(middle, [tile.line ? dayLine(tile.line) : null]);
    }
  }
}
