// The Social tab's left list (2026-12-21): New post, the channel switch, then the places with one status and
// their open items each. A heading opens its place, an item opens that item. It has no Copy, Open or Posted
// buttons and loads no drafts or pictures: it draws only what the cards already read.

import { el } from "../dom";
import { plusIcon, settingsIcon, socialIcon } from "../icons";
import type { Channel, Filter, Place, PlaceItem, RailGroup } from "./model";
import { headingId, PLACE_NAME } from "./shell";

export interface RailState {
  groups: RailGroup[];
  filter: Filter;
  place: Place;
  /** The [data-open] id of the item that is open, if any. */
  /** New post is open in the stage. */
  writing: boolean;
  openId: string | null;
  /** The Social card's "Did you post it?" follow-up. */
  banner: HTMLElement | null;
  /** New post needs the posts read once. */
  ready: boolean;
}

export interface RailHooks {
  newPost: (opener: HTMLElement) => void;
  setFilter: (filter: Filter) => void;
  openPlace: (place: Place, item?: PlaceItem, opener?: HTMLElement) => void;
  retry: (place: Place) => void;
}

export const chan = (channel: Channel | null): HTMLElement | null =>
  channel ? el("span", { class: `st-ch st-ch-${channel}` }, channel.toUpperCase()) : null;

/** The Both, AE and HC switch: in the list, and over the calendar while the list is hidden (one pane). */
export function channelSwitch(filter: Filter, setFilter: (filter: Filter) => void): HTMLElement {
  const seg = el("div", { class: "st-seg", role: "group", "aria-label": "Channel" });
  for (const [id, label] of [["all", "Both"], ["ae", "AE"], ["hc", "HC"]] as const) {
    const b = el("button", { type: "button", class: "st-seg-b", "data-open": `filter:${id}`, "aria-pressed": String(filter === id) }, label);
    b.addEventListener("click", () => setFilter(id));
    seg.append(b);
  }
  return seg;
}

export function drawRail(node: HTMLElement, state: RailState, hooks: RailHooks): void {
  const add = el("button", { type: "button", class: "btn btn-primary st-new", "data-open": "new", "aria-current": state.writing ? "page" : undefined, disabled: !state.ready }, plusIcon(), "New post");
  add.addEventListener("click", () => hooks.newPost(add));
  const settings = el(
    "button",
    { type: "button", class: "st-pl st-pl-set", "data-open": headingId("settings"), "aria-current": state.place === "settings" ? "page" : undefined },
    settingsIcon(19),
    el("span", { class: "st-pl-n" }, "Settings"),
  );
  settings.addEventListener("click", () => hooks.openPlace("settings", undefined, settings));
  const focused = document.activeElement as HTMLElement | null;
  // The first row stays where it is: "Your posts" may stand in it (shell.ts), with its list open.
  const row = node.querySelector(".st-new-r") ?? node.appendChild(el("div", { class: "st-new-r" }));
  row.querySelector(".st-new")?.remove();
  row.prepend(add);
  while (row.nextSibling) row.nextSibling.remove();
  node.append(
    channelSwitch(state.filter, hooks.setFilter),
    state.banner ? el("div", { class: "st-banner" }, state.banner) : "",
    ...state.groups.map((group) => groupNode(group, state, hooks)),
    settings,
  );
  // The banner is the same node as before (socialPosted.ts): a focus in it stays.
  if (focused && node.contains(focused)) focused.focus({ preventScroll: true });
}

function groupNode(group: RailGroup, state: RailState, hooks: RailHooks): HTMLElement {
  const name = PLACE_NAME[group.place];
  const on = group.place === state.place && !state.writing;
  const head = el(
    "button",
    { type: "button", class: "st-pl", "data-open": headingId(group.place), "aria-current": on ? "page" : undefined, title: group.title },
    socialIcon(group.place),
    el("span", { class: "st-pl-n" }, name),
    el("span", { class: `st-pl-s is-${group.tone}` }, group.status),
  );
  head.addEventListener("click", () => hooks.openPlace(group.place, undefined, head));
  const items = group.items.map((item) => {
    const b = el(
      "button",
      { type: "button", class: "st-it", "data-open": item.id, title: item.full, "aria-current": state.openId === item.id ? "true" : undefined },
      chan(item.channel),
      el("span", { class: "st-it-t" }, item.title),
      el("span", { class: `st-it-w is-${item.tone}` }, item.when),
    );
    b.addEventListener("click", () => hooks.openPlace(group.place, item.ref, b));
    return el("li", {}, b);
  });
  if (group.more > 0) {
    const more = el("button", { type: "button", class: "st-it st-it-more", "data-open": `more:${group.place}` }, `and ${group.more} more`);
    more.addEventListener("click", () => hooks.openPlace(group.place, undefined, more));
    items.push(el("li", {}, more));
  }
  let failed: HTMLElement | null = null;
  if (group.error) {
    const retry = el("button", { type: "button", class: "btn btn-quiet", "data-open": `retry:${group.place}` }, "Retry");
    retry.addEventListener("click", () => hooks.retry(group.place));
    failed = el("div", { class: `st-failed${group.held ? " is-held" : ""}`, role: group.held ? "status" : "alert" }, el("span", {}, group.error), retry);
  }
  return el("div", { class: "st-group", "data-group": group.place }, head, failed, items.length ? el("ul", { class: "st-its", "aria-label": `${name}, open items` }, ...items) : null);
}
