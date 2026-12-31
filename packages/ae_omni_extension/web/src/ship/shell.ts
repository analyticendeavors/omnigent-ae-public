// The Ship tab's frame (2026-12-22, the owner's vote for page C): the deploy line on top, and under it a side
// list beside one stage. Every piece stays mounted, so what reads keeps reading while another place shows.
//
// The layout follows the tab's own width, not the window's (a ResizeObserver): 1180 px and over, a 340 px side
// list; 940 to 1179 px, 280 px; under 940 px one pane at a time, where home is the deploy line, Needs you and
// the side list's entries as rows, and each other place is a screen of its own with Back.

import { type Child, el } from "../dom";
import { archiveIcon, chevronLeftIcon, chevronRightIcon, clockIcon, digestIcon, inboxIcon, pullIcon, settingsIcon } from "../icons";
import { type NeedsPlace, PLACE_NAMES } from "../needsTable";
import { scrollerOf } from "../repoList";
import { type Mode, modeFor } from "../social/shell";

/** "repos" is a screen only where one pane shows; beside the stage the repos stand in the side list. */
export type Place = NeedsPlace | "repos";
export const PLACES: Place[] = ["needs", "repos", "reports", "snoozed", "dismissed"];
const NAMES: Record<Place, string> = { ...PLACE_NAMES, repos: "Repos" };

export interface Entry {
  /** The words at the right; empty for none. */
  words: string;
  tone?: "err" | "warn" | "muted";
  hidden?: boolean;
}

export interface ShipShell {
  root: HTMLElement;
  mode: () => Mode;
  onePane: () => boolean;
  /** Read the width now. A tab that has just been shown was last measured before it was hidden, or never. */
  measure: () => void;
  /** Draw the frame for *place*; *repo*: one repo is open in it. *git*: the Git repos card is there. */
  layout: (place: Place, repo: boolean, git: boolean) => void;
  setEntry: (place: Place, entry: Entry) => void;
  /** Remember where home is now, for the way back to it. */
  leaveHome: (opener: Place) => void;
  /** Home again from *from*: the same scroll place, and the focus on the row that led away. */
  backHome: (from: Place) => void;
  /** After a place opened: its top in view, and in one pane the focus on Back. */
  arrive: () => void;
  destroy: () => void;
}

export interface ShipShellParts {
  /** The board with the deploy line. */
  line: HTMLElement;
  /** The Needs you table's slot. */
  needs: HTMLElement;
  /** The Git repos card's two pieces, and the "Updated" time of its answer. */
  list: HTMLElement;
  pane: HTMLElement;
  updated: HTMLElement;
  /** Which cards are off, hidden or not set up. */
  note: HTMLElement;
  open: (place: Place, opener: HTMLElement) => void;
  back: () => void;
  settings: (opener: HTMLElement) => void;
  /** The width band changed. */
  changed: () => void;
}

const ICONS: Record<Place, () => SVGElement> = {
  needs: () => inboxIcon(18),
  // The icon says "open pull request" where it marks one; here the row's word names it.
  repos: () => {
    const icon = pullIcon(false);
    icon.querySelector("title")?.remove();
    icon.removeAttribute("role");
    icon.removeAttribute("aria-label");
    icon.setAttribute("aria-hidden", "true");
    return icon;
  },
  reports: () => digestIcon(),
  snoozed: () => clockIcon(),
  dismissed: () => archiveIcon(),
};

export function createShipShell(host: HTMLElement, parts: ShipShellParts): ShipShell {
  let mode: Mode = host.clientWidth ? modeFor(host.clientWidth) : "wide";
  let home: { scroller: Element; top: number; opener: Place } | null = null;
  const onePane = (): boolean => mode === "narrow" || mode === "phone";

  const row = (id: string, icon: SVGElement, name: string, ...rest: Child[]): HTMLButtonElement =>
    el("button", { type: "button", class: "ship-entry", "data-entry": id }, icon, el("span", { class: "ship-entry-t" }, name), ...rest);
  const entries = new Map(
    PLACES.map((place) => {
      const words = el("span", { class: "ship-entry-n" });
      const node = row(place, ICONS[place](), NAMES[place], words, chevronRightIcon(16));
      node.addEventListener("click", () => parts.open(place, node));
      return [place, { node, words }];
    }),
  );
  const settings = row("settings", settingsIcon(18), "Settings", chevronRightIcon(16));
  settings.title = "Turn cards on or off, and set up what they read";
  settings.addEventListener("click", () => parts.settings(settings));

  // The repos stand between the places and Settings, or on their own screen in one pane.
  const repos = el("div", { class: "ship-repos gr-host" }, parts.list, parts.updated);
  const places = el("div", { class: "ship-entries" }, ...[...entries.values()].map(({ node }) => node));
  const nav = el("nav", { class: "ship-side", "aria-label": "Ship" }, places, repos, parts.note, settings);
  const back = el("button", { type: "button", class: "btn btn-quiet ship-back" }, chevronLeftIcon(), "Ship");
  back.addEventListener("click", parts.back);
  const pane = el("div", { class: "ship-pane gr-host" }, parts.pane);
  const stage = el("div", { class: "ship-stage" }, back, parts.needs, pane);
  const root = el("div", { class: "ship" }, parts.line, el("div", { class: "ship-body" }, nav, stage));
  host.replaceChildren(root);

  /** Move *node*, keeping a focus and a scroll place inside it. */
  const move = (node: HTMLElement, put: () => void): void => {
    const at = document.activeElement;
    put();
    if (at instanceof HTMLElement && node.contains(at)) at.focus({ preventScroll: true });
  };

  const measure = (): void => {
    // Hidden (another tab is open) reads as 0 px: keep the last layout.
    if (!host.clientWidth) return;
    const next = modeFor(host.clientWidth);
    if (next === mode) return;
    mode = next;
    parts.changed();
  };
  let observer: ResizeObserver | null = null;
  if (typeof ResizeObserver !== "undefined") {
    observer = new ResizeObserver(measure);
    observer.observe(host);
  }

  return {
    root,
    mode: () => mode,
    onePane,
    measure,
    layout: (place, repo, git) => {
      const one = onePane();
      const atHome = place === "needs" && !repo;
      const screen = one && !atHome;
      root.dataset.mode = mode;
      root.dataset.at = repo ? "repo" : place;
      parts.line.classList.toggle("ship-off", screen);
      // One pane reads downwards: Needs you, then the rows. So the tab order does too.
      if (one !== (nav.previousElementSibling === stage)) move(nav, () => (one ? stage.after(nav) : stage.before(nav)));
      if (one !== (repos.parentElement === stage)) move(repos, () => (one ? pane.before(repos) : places.after(repos)));
      nav.hidden = screen;
      // An open repo has its own Back, to the repos.
      back.hidden = !screen || repo;
      parts.needs.hidden = repo || place === "repos";
      repos.hidden = !git || (one && (place !== "repos" || repo));
      // In motion and Quiet: under Needs you, or in one pane under the repos.
      pane.hidden = !git || !(repo || place === (one ? "repos" : "needs"));
      entries.get("needs")!.node.hidden = one;
      for (const [id, { node }] of entries) {
        // The filled entry: nothing is one while a repo is open, as its own row is.
        if (!one && !repo && id === place) node.setAttribute("aria-current", "true");
        else node.removeAttribute("aria-current");
      }
    },
    setEntry: (place, { words, tone = "muted", hidden = false }) => {
      const entry = entries.get(place)!;
      if (place !== "needs") entry.node.hidden = hidden;
      if (entry.words.textContent !== words) entry.words.textContent = words;
      entry.words.className = `ship-entry-n is-${tone}`;
    },
    leaveHome: (opener) => {
      const scroller = scrollerOf(root);
      home = { scroller, top: scroller.scrollTop, opener };
    },
    backHome: (from) => {
      const was = home;
      home = null;
      if (was) was.scroller.scrollTop = was.top;
      // A page dragged narrow never left home: then the row of the place that was open.
      const target = entries.get(was?.opener ?? from)!.node;
      (target.hidden ? settings : target).focus({ preventScroll: true });
    },
    arrive: () => {
      // In one pane the page starts at the tab's top; beside the side list only the stage has changed.
      const top = onePane() ? root : stage;
      if (top.getBoundingClientRect().top < 0) top.scrollIntoView?.({ block: "start" });
      if (!back.hidden) back.focus({ preventScroll: true });
    },
    destroy: () => observer?.disconnect(),
  };
}
