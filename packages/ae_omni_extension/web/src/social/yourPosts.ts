// "Your posts" (2026-12-22): the button at the top right of the stage, on every place and over an open post, and
// beside New post while a phone shows the list (shell.ts moves it), and its list of the posts the owner asked for: being drafted, ready, failed and posted, the newest ask first.
//
// What was asked stays on the server as long as the post (`asked` on a row); an older server leaves the key out,
// and then the row's request names it for the day that lives. While the box drafts one, the posts are read again
// on New post's interval, also with the panel closed; while New post does that itself, this timer waits.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import type { SocialSlot, SocialView } from "../api";
import { el, replaceChildren } from "../dom";
import { chevronDownIcon, chevronRightIcon, chevronUpIcon, listCheckIcon } from "../icons";
import { attachPopover } from "../socialMenu";
import { unboldFirstLine, zonedParts } from "../socialWords";
import { type Filter, matchesChannel } from "./model";
import { cardSlots, cardTitle, lazyPictures } from "./newPostCards";
import { activeRequest, cancelledDraft, DRAFT_POLL_MS } from "./postText";

/** Rows before "See all". */
export const FIRST_ROWS = 3;
const PANEL_PX = 440;
/** What the panel keeps free under it, and the least it is high when the window ends right under the button. */
const EDGE_PX = 12;
const LEAST_PX = 220;

export type YourStatus = "drafting" | "failed" | "none" | "ready" | "posted";
export interface YourPost {
  slot: SocialSlot;
  status: YourStatus;
  name: string;
}

/** What the owner asked for on this post, or null. A request taken back is no ask. */
function askOf(slot: SocialSlot): { at: string; topic: string } | null {
  if (slot.asked !== undefined) return slot.asked;
  const req = slot.draft_request;
  return req && !cancelledDraft(slot) ? { at: req.requested_at, topic: req.topic } : null;
}

export function yourStatus(slot: SocialSlot): YourStatus {
  if (activeRequest(slot)) return "drafting";
  if (slot.state === "posted") return "posted";
  if (slot.has_draft) return "ready";
  return slot.draft_request && slot.draft_request.state !== "done" && !cancelledDraft(slot) ? "failed" : "none";
}

function nameOf(slot: SocialSlot): string {
  const asked = askOf(slot)?.topic;
  if (asked) return asked;
  if (slot.kind !== "own" && slot.kind !== "expert") return cardTitle(slot);
  const first = unboldFirstLine(slot.draft_preview ?? "").split("\n").find((line) => line.trim());
  return slot.topic || first?.trim() || cardTitle(slot);
}

/** The posts the owner asked for or added, the newest ask first; those never asked for follow, by due time. */
export function yourPosts(slots: SocialSlot[], filter: Filter): YourPost[] {
  const at = (slot: SocialSlot): number => Date.parse(askOf(slot)?.at ?? "") || 0;
  return slots
    .filter((s) => s.state !== "skipped" && (s.kind === "own" || askOf(s)) && matchesChannel(s, filter))
    .sort((a, b) => at(b) - at(a) || Date.parse(a.due) - Date.parse(b.due))
    .map((slot) => ({ slot, status: yourStatus(slot), name: nameOf(slot) }));
}

/** The number on the button: what is on its way, failed or ready to post. */
export const yourCount = (posts: YourPost[]): number => posts.filter((p) => p.status !== "posted" && p.status !== "none").length;

const WORD: Record<YourStatus, string> = { drafting: "Drafting now", failed: "Failed", none: "No text yet", ready: "Ready", posted: "Posted" };
const GROUPS: [string, YourStatus[]][] = [
  ["Being drafted", ["drafting", "failed", "none"]],
  ["Ready to post", ["ready"]],
  ["Posted", ["posted"]],
];

function when({ slot, status }: YourPost, tz: string): string {
  const at = (iso: string) => zonedParts(Date.parse(iso), tz);
  const req = slot.draft_request;
  if (status === "drafting" && req) return req.claimed_at ? `started ${at(req.claimed_at).time}` : `asked ${at(req.requested_at).time}`;
  const { weekday, date, time } = at(status === "posted" && slot.posted ? slot.posted.at : slot.due);
  return status === "posted" ? `${weekday} ${date}` : `${weekday} ${date}, ${time}`;
}

export interface YourPostsHooks {
  context: ExtensionContext | null;
  /** Open the post; the panel is closed by then. */
  open: (slotId: string) => void;
  /** Read the posts again. */
  refresh: () => void;
}
export interface YourPostsState {
  view: SocialView | null;
  filter: Filter;
  /** New post is open: it reads the posts again itself while a planned post without a text is being drafted. */
  composing: boolean;
}
export interface YourPosts {
  draw: (state: YourPostsState) => void;
  focus: () => void;
  destroy: () => void;
}

export function mountYourPosts(host: HTMLElement, hooks: YourPostsHooks): YourPosts {
  const count = el("span", { class: "st-yp-n", "aria-hidden": "true" });
  const trigger = el("button", { type: "button", class: "btn btn-quiet st-yp-b" }, listCheckIcon(), el("span", { class: "st-yp-l" }, "Your posts"), count, chevronDownIcon());
  const panel = el("div", { class: "st-yp-pop", role: "group", "aria-label": "Your posts" });
  host.replaceChildren(trigger, panel);

  const pictures = lazyPictures(hooks.context);
  const rows = new Map<string, { key: string; node: HTMLElement }>();
  let state: YourPostsState = { view: null, filter: "all", composing: false };
  let home = host.parentElement;
  let all = false;
  let timer: ReturnType<typeof setTimeout> | null = null;

  const popover = attachPopover(trigger, panel, () => {
    all = false;
    drawPanel();
    fit();
    panel.scrollTop = 0;
  });

  /** As wide as the stage or the list at most, and no lower than the window's end: the list scrolls inside the panel. */
  function fit(): void {
    if (!popover.isOpen()) return;
    const box = host.parentElement as HTMLElement;
    const left = box.getBoundingClientRect().left + box.clientLeft + (parseFloat(getComputedStyle(box).paddingLeft) || 0);
    panel.style.width = `${Math.min(PANEL_PX, Math.floor(host.getBoundingClientRect().right - left))}px`;
    panel.style.maxHeight = `${Math.max(LEAST_PX, Math.floor(window.innerHeight - panel.getBoundingClientRect().top - EDGE_PX))}px`;
  }
  window.addEventListener("resize", fit);

  function row(post: YourPost, tz: string): HTMLElement {
    const { slot, status, name } = post;
    const about = when(post, tz);
    const key = JSON.stringify([name, status, about, slot.kind, slot.platform, slot.visual ?? null]);
    const have = rows.get(slot.id);
    if (have?.key === key) return have.node;
    pictures.forget(have?.node);
    const node = el(
      "button",
      { type: "button", class: "st-yp-c", "data-slot": slot.id, title: name },
      pictures.box(slot, `st-yp-p${status === "drafting" ? " is-wait" : ""}`),
      el("span", { class: "st-yp-t" }, name),
      el("span", { class: `st-yp-s is-${status}` }, WORD[status], el("i", {}, ` ${about.replace(/ (?=[AP]M$)/, "\u00a0")}`)),
      chevronRightIcon(16),
    );
    node.addEventListener("click", () => {
      popover.close(true);
      hooks.open(slot.id);
    });
    rows.set(slot.id, { key, node });
    return node;
  }

  const more = el("button", { type: "button", class: "st-yp-all" });
  more.addEventListener("click", () => {
    all = !all;
    drawPanel();
    panel.scrollTop = 0;
    // The way back is under the last row, out of sight: the focus goes to the first one.
    (all ? panel.querySelector<HTMLElement>(".st-yp-c") : more)?.focus({ preventScroll: all });
  });

  function drawPanel(): void {
    const { view } = state;
    const posts = view ? yourPosts(view.slots, state.filter) : [];
    const tz = view?.rules.tz ?? "UTC";
    const at = document.activeElement as HTMLElement | null;
    const inside = !!at && panel.contains(at);
    const focused = at?.dataset.slot;
    const nodes: HTMLElement[] = [];
    if (all && posts.length > FIRST_ROWS) {
      for (const [title, statuses] of GROUPS) {
        const list = posts.filter((p) => statuses.includes(p.status));
        if (list.length) nodes.push(el("h3", { class: "st-np-h" }, title), ...list.map((p) => row(p, tz)));
      }
    } else nodes.push(...posts.slice(0, FIRST_ROWS).map((p) => row(p, tz)));
    if (!posts.length) nodes.push(el("p", { class: "st-yp-none" }, view ? "Nothing yet. A post you ask for shows here." : "Reading the posts..."));
    // The server sends these posts first: a cut reached them only when nothing else is in the answer.
    if (view?.truncated && yourPosts(view.slots, "all").length === view.slots.length) nodes.push(el("p", { class: "st-yp-cut" }, "This list is not complete: there are more posts than fit in one read."));
    if (posts.length > FIRST_ROWS) {
      more.setAttribute("aria-expanded", String(all));
      replaceChildren(more, [all ? "Show fewer" : "See all", all ? chevronUpIcon(16) : chevronRightIcon(16)]);
      nodes.push(more);
    }
    const ids = new Set(posts.map((p) => p.slot.id));
    for (const [id, { node }] of rows)
      if (!ids.has(id)) {
        pictures.forget(node);
        rows.delete(id);
      }
    const top = panel.scrollTop;
    replaceChildren(panel, nodes);
    panel.scrollTop = top;
    if (!inside) return;
    const row_ = focused ? panel.querySelector<HTMLElement>(`[data-slot="${CSS.escape(focused)}"]`) : more.isConnected ? more : null;
    (row_ ?? panel.querySelector<HTMLElement>("button") ?? trigger).focus({ preventScroll: true });
  }

  /** While the box drafts any of these, on either channel, read the posts again now and then. */
  function poll(): void {
    const slots = state.view?.slots ?? [];
    const wanted = yourPosts(slots, "all").some((p) => p.status === "drafting") && !(state.composing && cardSlots(slots, "all").some(activeRequest));
    if (!wanted && timer !== null) {
      clearTimeout(timer);
      timer = null;
    } else if (wanted && timer === null)
      timer = setTimeout(() => {
        timer = null;
        hooks.refresh();
        poll();
      }, DRAFT_POLL_MS);
  }

  return {
    draw: (next) => {
      state = next;
      const n = yourCount(next.view ? yourPosts(next.view.slots, next.filter) : []);
      count.textContent = String(n);
      count.hidden = !n;
      trigger.setAttribute("aria-label", n ? `Your posts, ${n} being drafted, failed or ready` : "Your posts");
      // It moved to the other pane: its list is not carried along.
      if (host.parentElement !== home) popover.close(host.contains(document.activeElement));
      home = host.parentElement;
      if (popover.isOpen()) {
        drawPanel();
        fit();
      }
      poll();
    },
    focus: () => trigger.focus({ preventScroll: true }),
    destroy: () => {
      popover.close(false);
      if (timer !== null) clearTimeout(timer);
      timer = null;
      window.removeEventListener("resize", fit);
      pictures.stop();
    },
  };
}
