// The Social tab's frame (2026-12-21): the left list beside one stage. The stage shows one place at a time;
// every place's body stays mounted, so the cards inside keep reading while another place is open.
//
// The layout follows the tab's own width, not the window's (a ResizeObserver): 1180 px and over, a 340 px
// list beside the stage; 940 to 1179 px, a 280 px list beside it; under 940 px, one pane at a time, where
// the list is the home screen and a place is its own screen with a back button. Under 600 px the calendar is
// an agenda. Measured in a browser: at 912 px beside a 280 px list, today's
// "Dec 21" and "Today" no longer fit on one line.

import { el } from "../dom";
import { chevronLeftIcon, chevronRightIcon } from "../icons";
import type { Place } from "./model";
import type { PostNav } from "./postNav";

export const WIDE_PX = 1180;
export const PAIR_PX = 940;
export const PHONE_PX = 600;
export type Mode = "wide" | "mid" | "narrow" | "phone";
export const modeFor = (width: number): Mode => (width >= WIDE_PX ? "wide" : width >= PAIR_PX ? "mid" : width >= PHONE_PX ? "narrow" : "phone");

export const PLACES: Place[] = ["posts", "videos", "streams", "shorts", "comments", "stats", "settings"];
export const PLACE_NAME: Record<Place, string> = {
  posts: "Posts",
  videos: "Videos",
  streams: "Streams",
  shorts: "Shorts",
  comments: "Comments",
  stats: "Stats",
  settings: "Settings",
};

export type Sub = "post" | "new";
export interface ShowOptions {
  opener?: string;
  quiet?: boolean;
  sub?: Sub;
  fromList?: boolean;
  backTo?: string;
  /** The head's words, when the place shows one item of its own (a video's blog post). */
  title?: string;
}
const VIEW_PLACES: Place[] = ["comments", "stats", "settings"];

export interface Shell {
  /** The frame: the list, the stage, and the toast over them. */
  root: HTMLElement;
  rail: HTMLElement;
  stage: HTMLElement;
  /** The box for "Your posts": the stage's top right corner on every place and over an open post, and beside
   *  New post while the list is the page (one pane). */
  corner: HTMLElement;
  /** The place's own box in the stage. It stays mounted; only the open place's box shows. */
  body: (place: Place) => HTMLElement;
  place: () => Place;
  mode: () => Mode;
  /** One pane at a time (under 940 px)? */
  onePane: () => boolean;
  /** Holds today's Social view (socialView.ts): one post, New post, Comments, Stats and Settings. */
  view: HTMLElement;
  /** A post or New post is open over the calendar. */
  sub: () => Sub | null;
  /** The open post's place among the others, for the head: "2 of 3 late" and the two arrows. */
  setPost: (nav: PostNav) => void;
  /** Show *place* in the stage and focus its title. *opener* is a [data-open] id that gets the focus on
   *  back (default: the place's heading). *quiet* leaves the focus alone. *sub*: a post or New post.
   *  *fromList*: opened from the left list (true) or the calendar; not given, a post keeps what New post had.
   *  *backTo*: the name of the page the back button leads to, when that is not the calendar or the list. */
  show: (place: Place, options?: ShowOptions) => void;
  /** What *show* needs to come back to the page that is open now; *list*: the list is that page (one pane). */
  here: () => { place: Place; list: boolean; options: ShowOptions };
  /** One pane: back to the list, with the focus on what opened the place; *quiet* leaves the focus alone. */
  back: (quiet?: boolean) => void;
  /** What the head's back button does. */
  goBack: () => void;
  destroy: () => void;
}

export interface ShellHooks {
  /** The stage head's back button, with the pane it leads to; the tab asks about unsaved text first. */
  goBack: (to: "list" | "calendar" | "page") => void;
  /** An arrow beside the open post's title. */
  openPost: (slotId: string) => void;
  /** The place or the layout changed: draw again. */
  changed: () => void;
}

/** The [data-open] id of a place's heading in the list. */
export const headingId = (place: Place): string => `place:${place}`;

export function createShell(host: HTMLElement, hooks: ShellHooks): Shell {
  let place: Place = "posts";
  let mode: Mode = host.clientWidth ? modeFor(host.clientWidth) : "wide";
  /** A place was opened by hand: one pane then shows the stage, else the list. */
  let opened = false;
  let opener: string | null = null;
  let sub: Sub | null = null;
  let fromList = true;
  let backTo: string | undefined;
  let itemTitle: string | undefined;

  const rail = el("nav", { class: "st-rail", "aria-label": "Social" });
  const backText = el("span", {});
  const back = el("button", { type: "button", class: "btn btn-quiet st-back" }, chevronLeftIcon(), backText);
  const title = el("h2", { class: "st-stage-t", tabindex: "-1", "data-stage-title": "" });
  let nav: PostNav = { label: "Post", prev: null, next: null };
  const arrow = (which: "prev" | "next", name: string) => {
    const b = el("button", { type: "button", class: "btn btn-quiet st-nav", "aria-label": name, title: name }, which === "prev" ? chevronLeftIcon() : chevronRightIcon());
    b.addEventListener("click", () => {
      const id = nav[which];
      if (id) hooks.openPost(id);
    });
    return b;
  };
  const prev = arrow("prev", "Previous post");
  const next = arrow("next", "Next post");
  const arrows = el("div", { class: "st-stage-nav" }, prev, next);
  const head = el("div", { class: "st-stage-h" }, back, title, arrows);
  const view = el("div", { class: "st-view", hidden: true });
  const bodies = new Map<Place, HTMLElement>(PLACES.map((p) => [p, el("div", { class: "st-place", "data-place": p })]));
  const corner = el("div", { class: "st-yp" });
  /** The list's first row: New post, and "Your posts" beside it while the list is the page. */
  const top = el("div", { class: "st-new-r" });
  rail.append(top);
  const stage = el("section", { class: "st-stage" }, corner, head, ...bodies.values(), view);
  const root = el("div", { class: "st" }, rail, stage);
  // A post opened from the calendar goes back to it; one opened from the list, one pane at a time, to the list.
  const toCalendar = (): boolean => !!sub && !(onePane() && fromList);
  const goBack = (): void => hooks.goBack(backTo ? "page" : toCalendar() ? "calendar" : "list");
  back.addEventListener("click", goBack);

  const onePane = (): boolean => mode === "narrow" || mode === "phone";
  const layout = (): void => {
    root.dataset.mode = mode;
    root.dataset.place = place;
    rail.hidden = onePane() && opened;
    stage.hidden = onePane() && !opened;
    if (corner.parentElement !== (stage.hidden ? top : stage)) {
      const at = document.activeElement;
      if (stage.hidden) top.append(corner);
      else stage.prepend(corner);
      // Moved with the window's width: a focus in it stays.
      if (at instanceof HTMLElement && corner.contains(at)) at.focus({ preventScroll: true });
    }
    back.hidden = !onePane() && !sub && !backTo;
    // The page it leads to: the list is "Social" from every place.
    backText.textContent = backTo ? backTo : toCalendar() ? "Calendar" : "Social";
    // The calendar's date range is its own title when there is no back button to stand beside, the schedule needs none, and Videos has its own.
    head.hidden = (place === "posts" || place === "streams" || place === "videos") && !onePane() && !sub && !backTo;
    const name = sub === "new" ? "New post" : sub ? "Post" : (itemTitle ?? PLACE_NAME[place]);
    const post = sub === "post";
    // A phone's head also holds the arrows and "Your posts": the day is short there, and read out in full.
    title.textContent = !post ? name : mode === "phone" ? nav.label.replace(/^([A-Z][a-z]{2})[a-z]*day,/, "$1,") : nav.label;
    if (post) title.setAttribute("aria-label", `Post, ${nav.label}`);
    else title.removeAttribute("aria-label");
    head.classList.toggle("is-post", post);
    stage.classList.toggle("is-post", post);
    stage.classList.toggle("is-new", sub === "new");
    arrows.hidden = !post;
    prev.disabled = !nav.prev;
    next.disabled = !nav.next;
    stage.setAttribute("aria-label", name);
    view.hidden = !sub && !VIEW_PLACES.includes(place);
    for (const [p, node] of bodies) node.hidden = p !== place || !!sub;
  };

  let observer: ResizeObserver | null = null;
  if (typeof ResizeObserver !== "undefined") {
    observer = new ResizeObserver(() => {
      // Hidden (a review open, another Admin tab chosen) reads as 0 px: keep the last layout, not the phone one.
      if (!host.clientWidth) return;
      const next = modeFor(host.clientWidth);
      if (next === mode) return;
      mode = next;
      layout();
      hooks.changed();
    });
    observer.observe(host);
  }

  const api: Shell = {
    root,
    rail,
    stage,
    corner,
    view,
    here: () => ({ place, list: !!stage.hidden, options: { opener: opener ?? undefined, sub: sub ?? undefined, fromList, backTo, title: itemTitle } }),
    setPost: (to) => {
      const at = document.activeElement;
      nav = to;
      layout();
      // The arrow just used may have reached the end of the list.
      if ((at === prev && prev.disabled) || (at === next && next.disabled)) (at === prev && nav.next ? next : at === next && nav.prev ? prev : title).focus({ preventScroll: true });
    },
    sub: () => sub,
    body: (p) => bodies.get(p) as HTMLElement,
    place: () => place,
    mode: () => mode,
    onePane,
    show: (next, options = {}) => {
      place = next;
      opened = true;
      opener = options.opener ?? headingId(next);
      sub = options.sub ?? null;
      fromList = options.fromList ?? (sub ? fromList : true);
      backTo = options.backTo;
      itemTitle = options.title;
      layout();
      hooks.changed();
      if (options.quiet) return;
      if (onePane()) host.scrollIntoView?.({ block: "start" });
      [...stage.querySelectorAll<HTMLElement>("[data-stage-title]")].find((node) => !node.closest("[hidden]"))?.focus({ preventScroll: true });
    },
    back: (quiet = false) => {
      const id = opener;
      opened = false;
      opener = null;
      sub = null;
      backTo = itemTitle = undefined;
      layout();
      hooks.changed();
      if (quiet) return;
      const target = (id && rail.querySelector<HTMLElement>(`[data-open="${CSS.escape(id)}"]`)) || rail.querySelector<HTMLElement>(`[data-open="${headingId(place)}"]`);
      target?.focus({ preventScroll: true });
      target?.scrollIntoView?.({ block: "nearest" });
    },
    goBack,
    destroy: () => observer?.disconnect(),
  };
  layout();
  return api;
}
