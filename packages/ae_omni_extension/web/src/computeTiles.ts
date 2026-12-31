// The Compute band's tiles (2026-12-23, fabric.ts and databricks.ts): one tile for a machine, a Fabric capacity
// or a Databricks warehouse alike, and the band's words for all of them.
//
// Why: the two lists were rows of different shapes, so "what costs money right now?" took reading every meta
// line. The owner picked one tile per machine from a vote page (2026-12-23): on or off, the size with its price
// an hour, one line on what a start costs or what the running time cost so far, and Start or Pause at the
// bottom. A green edge marks what costs money now, a red one a failed start. The order is the server's, never
// the state's, so a machine keeps its place.
//
// A read every minute must not disturb the page: a tile whose facts are the same is the same element after it
// (its open menu, tooltip, focus and "Copied" stay); only its line of running time and its bar are written again.

import { type BandWords, setBandState } from "./board";
import { type Child, el, replaceChildren } from "./dom";
import type { FabricTone } from "./icons";

/** Dollars to the cent: `$1.60`. */
export function money(usd: number): string {
  return `$${(Math.round(usd * 100) / 100).toFixed(2)}`;
}

// ── the band's words ────────────────────────────────────────────────────────

export interface Machine {
  tone: FabricTone;
  /** The state word on the tile: "On", "Did not start". */
  word: string;
  hourlyUsd: number | null;
  /** A row the server kept from before a failed probe: what it says was so, not what is. */
  stale?: boolean;
  /** A start with no known outcome: it may be starting, and billing. */
  unsure?: boolean;
}

export type Source = "fabric" | "databricks";

/** What one of the two reads knows now. */
export interface Report {
  /** "none": not set up here. "admins": this viewer was answered admin_only. */
  state: "reading" | "none" | "admins" | "failed" | "ok";
  machines: Machine[];
  /** The server could list only some of them. */
  partial?: boolean;
  /** The words for a read that has been failing for a while (board.ts notRefreshed). */
  old?: BandWords | null;
}

const NAMES: Record<Source, string> = { fabric: "Fabric", databricks: "Databricks" };

/** "1 on, $0.72 an hour", "All off", "1 did not start, 2 on": the troubles first, worst first. */
export function computeWords(reports: ReadonlyMap<Source, Report>): BandWords {
  const listed = (Object.keys(NAMES) as Source[]).flatMap((source) => {
    const report = reports.get(source);
    return report && report.state !== "none" ? [{ source, ...report }] : [];
  });
  const all = listed.filter((report) => report.state !== "admins");
  if (!all.length) return { text: listed.length ? "Admins only" : "Not set up", tone: "idle" };
  // What an old answer or a kept row calls "on" is what was on: counted apart, its price in no sum.
  const machines = all.flatMap((report) => report.machines.map((machine) => ({ ...machine, was: !!report.old || !!machine.stale })));
  const of = (tone: FabricTone) => machines.filter((machine) => machine.tone === tone && !machine.unsure);
  const [failed, busy, unknown] = [of("failed"), of("busy"), of("unknown")];
  const on = of("on").filter((machine) => !machine.was);
  const wasOn = of("on").filter((machine) => machine.was);
  const unsure = machines.filter((machine) => machine.unsure);
  const grouped = (list: Machine[]) =>
    [...new Set(list.map(({ word }) => word))].map((word) => `${list.filter((one) => one.word === word).length} ${word.toLowerCase()}`);
  const unread = all.filter((report) => report.state === "failed");
  if (unread.length === all.length) return { text: "Could not be read", short: "Not read", tone: "warn" };
  const old = all.find((report) => report.old)?.old;
  // A kept "Not known" row says enough already.
  const kept = machines.filter((machine) => machine.stale && machine.tone !== "on" && machine.tone !== "unknown").length;
  const warns = [
    ...(old ? [old.text] : []),
    ...unread.map((report) => `${NAMES[report.source]} not read`),
    ...(all.some((report) => report.partial) ? ["list not complete"] : []),
    ...(kept ? [`${kept} not refreshed`] : []),
  ];
  const troubles = [...grouped(failed), ...grouped(unsure), ...warns, ...grouped(unknown)];
  const running = [...(on.length ? [`${on.length} on`] : []), ...(wasOn.length ? [`${wasOn.length} was on`] : [])];
  const sentence = (parts: string[]) => {
    const text = parts.join(", ");
    return text[0]!.toUpperCase() + text.slice(1);
  };
  if (troubles.length) {
    return {
      text: sentence([...troubles, ...running, ...grouped(busy)]),
      tone: failed.length ? "err" : warns.length || unsure.length || wasOn.length ? "warn" : "idle",
      title: old?.title,
    };
  }
  if (running.length) {
    // A price that is not known leaves the sum out, never a sum that is too low.
    const known = on.length > 0 && on.every((machine) => machine.hourlyUsd !== null);
    if (known) running[0] += `, ${money(on.reduce((total, machine) => total + machine.hourlyUsd!, 0))} an hour`;
    return { text: sentence([...running, ...grouped(busy)]), tone: wasOn.length ? "warn" : "ok" };
  }
  if (busy.length) return { text: grouped(busy).join(", "), tone: "ok" };
  if (all.some((report) => report.state === "reading")) return { text: "Reading...", tone: "idle" };
  return { text: machines.length ? "All off" : "No machines", tone: "idle" };
}

const reports = new Map<Source, Report>();

/** One read's news; the band's words come from both. */
export function reportMachines(words: HTMLElement | null, source: Source, report: Report): void {
  reports.set(source, report);
  setBandState(words, computeWords(reports));
  fillRow(words?.closest(".band")?.querySelectorAll<HTMLElement>(".ct") ?? []);
}

/**
 * The last tile of both lists takes what is left of its row, of four or of two (cloudBands.css): no hole. Every
 * other tile keeps its column, step open or not: a tile that moves puts another machine's button under the pointer.
 */
export function fillRow(tiles: ArrayLike<HTMLElement>): void {
  const all = Array.from(tiles);
  all.forEach((tile, index) => {
    if (index === all.length - 1) {
      tile.style.setProperty("--span2", String(all.length % 2 ? 2 : 1));
      tile.style.setProperty("--span4", String(4 - (index % 4)));
    } else {
      tile.style.removeProperty("--span2");
      tile.style.removeProperty("--span4");
    }
  });
}

/** A call about one machine that failed here. */
export interface Failure<Row> {
  text: string;
  /** It was a Start. */
  start: boolean;
  /** A Start with no known outcome: the server did not say no. */
  unsure: boolean;
  /** A good read that began after the call failed showed the machine, not yet as asked. */
  seen: boolean;
  /** The page's clock when it failed: a read with a later tick began after it. */
  at: number;
  /** The wall clock when it failed, for UNSURE_HOLD_MS. */
  failedAt: number;
  /** Whether *row* shows that what was asked has happened. */
  done: (row: Row) => boolean;
}

/**
 * How long after a start with no known outcome a read must begin before its "off" is believed:
 * the server may answer from what it held before the press (fabric.py's held status).
 */
export const UNSURE_HOLD_MS = 60_000;

/**
 * A good read that began at tick *begin* (wall clock *beganAt*) landed: drop what has happened
 * after all, mark the rest as looked at. An unsure start is looked at only past UNSURE_HOLD_MS.
 */
export function settle<Row>(
  failures: Map<string, Failure<Row>>,
  find: (key: string) => Row | undefined,
  begin: number,
  beganAt: number,
): void {
  for (const [key, failure] of failures) {
    const row = failure.at < begin ? find(key) : undefined;
    if (!row) continue;
    if (failure.done(row)) failures.delete(key);
    else if (!failure.unsure || beganAt - failure.failedAt >= UNSURE_HOLD_MS) failure.seen = true;
  }
}

/** Forget what a read said (deactivate). */
export function forgetMachines(source: Source): void {
  reports.delete(source);
}

// ── a tile ──────────────────────────────────────────────────────────────────

export interface TileParts {
  kind: string;
  name: string;
  /** The attribute that names the machine: `data-capacity` or `data-warehouse`. */
  attr: string;
  id: string;
  tone: FabricTone;
  word: string;
  /** The size as text, or the picker. */
  size: HTMLElement | string | null;
  hourlyUsd: number | null;
  /** Under the size, written again on every read; null while a failure is said in *under* instead. */
  line: string | null;
  /** The bar toward the sleep time, 0 to 100. */
  up: number | null;
  acts: Child[];
  /** "old": a kept row, no green edge. "unsure": a start with no known outcome, a yellow edge. */
  mark?: "old" | "unsure" | null;
  /** Notices, then the open step. */
  under: Child[];
  tip: string;
}

function tileNode(parts: TileParts): HTMLElement {
  const { size, hourlyUsd } = parts;
  return el(
    "article",
    { class: `card card-fabric ct fabric-${parts.tone}${parts.mark ? ` is-${parts.mark}` : ""}`, [parts.attr]: parts.id, title: parts.tip },
    // Two grid rows (cloudBands.css): the tile itself, then the open step, so a step leaves the others' buttons.
    el(
      "div",
      { class: "ct-body" },
      el(
        "div",
        { class: "ct-top" },
        el("span", { class: "fabric-dot", "aria-hidden": "true" }),
        el("span", { class: "ct-kind" }, parts.kind),
        el("span", { class: "fabric-state" }, parts.word),
      ),
      el("b", { class: "fabric-name" }, parts.name),
      el(
        "div",
        { class: "ct-size" },
        typeof size === "string" ? el("span", { class: "ct-sku" }, size) : size,
        hourlyUsd === null
          ? el("span", { class: "ct-unit" }, size ? "no price given" : "No price given")
          : el("span", { class: "ct-price" }, money(hourlyUsd), el("span", { class: "ct-unit" }, " an hour")),
      ),
      parts.line === null ? null : el("p", { class: "ct-line" }, parts.line),
      parts.up === null ? null : el("div", { class: "fabric-upbar", "aria-hidden": "true" }, el("i")),
      ...parts.under.slice(0, -1),
      parts.acts.some(Boolean) ? el("div", { class: "fabric-acts" }, ...parts.acts) : null,
    ),
    parts.under.at(-1),
  );
}

export interface Tile {
  /** The machine, for finding its tile and its controls (`data-focus-key` starts with it) again. */
  key: string;
  /** Everything the tile shows but its running time; the same text keeps the element. */
  sig: string;
  line: string | null;
  up: number | null;
  /** The element to keep as it is while a call is out. */
  held?: HTMLElement | null;
  parts: () => TileParts;
}

/** The control that last had the focus in a list: a disabled button loses it before the call answers. */
const lastFocus = new WeakMap<HTMLElement, HTMLElement>();

const usable = (node: HTMLElement | null | undefined): node is HTMLElement =>
  !!node && !(node as HTMLButtonElement).disabled;

/** Bring *list* to *tiles*, touching only what changed, with the focus kept or handed to a neighbour. */
export function drawTiles(list: HTMLElement, tiles: Tile[]): void {
  if (!lastFocus.has(list)) {
    list.addEventListener("focusin", (event) => lastFocus.set(list, event.target as HTMLElement));
    lastFocus.set(list, list);
  }
  const active = document.activeElement as HTMLElement | null;
  const last = lastFocus.get(list)!;
  const lost = active === document.body && last.isConnected && !usable(last) ? last : null;
  const focused = active && list.contains(active) ? active : lost;
  const tile = focused?.closest<HTMLElement>("[data-tile]")?.dataset.tile;
  const key = focused?.dataset.focusKey;
  // An open menu puts its own focus back (cards.ts holdMenus).
  const inMenu = !!focused?.closest(".menu-wrap");

  const now = [...list.children] as HTMLElement[];
  const nodes = tiles.map((want) => {
    if (want.held) return want.held;
    const sig = JSON.stringify([want.sig, want.line === null, want.up === null]);
    const same = now.find((node) => node.dataset.tile === want.key && node.dataset.sig === sig);
    const node = same ?? tileNode(want.parts());
    node.dataset.tile = want.key;
    node.dataset.sig = sig;
    const line = node.querySelector(".ct-line");
    if (line && line.textContent !== want.line) line.textContent = want.line;
    const bar = node.querySelector<HTMLElement>(".fabric-upbar > i");
    if (bar) bar.style.width = `${want.up}%`;
    return node;
  });
  delete list.dataset.said;
  for (const node of now) if (!nodes.includes(node)) node.remove();
  nodes.forEach((node, index) => {
    if (list.children[index] !== node) list.insertBefore(node, list.children[index] ?? null);
  });

  if (!focused || inMenu || (focused.isConnected && usable(focused))) return;
  const home = nodes.find((node) => node.dataset.tile === tile) ?? nodes[0];
  const controls = [...(home?.querySelectorAll<HTMLElement>("[data-focus-key]") ?? [])].filter(usable);
  const next = controls.find((node) => node.dataset.focusKey === key) ?? controls.find((node) => node.matches("button")) ?? home;
  if (next && next === home) next.tabIndex = -1;
  next?.focus({ preventScroll: true });
}

/** Fill *place* only when what it says changed: a notice drawn again would be read out again. */
export function say(place: HTMLElement, what: unknown, nodes: () => Child[]): void {
  const sig = JSON.stringify(what);
  if (place.dataset.said === sig) return;
  place.dataset.said = sig;
  replaceChildren(place, nodes());
}
