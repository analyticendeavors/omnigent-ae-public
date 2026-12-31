// New post's cards (2026-12-22): the planned posts that still have no text, soonest first. Each has one button that
// asks the box for its draft, and says how that request goes. The picture and the title open the post itself.
// Pictures are read only for the cards on screen.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { cancelSocialDraft, describeError, requestSocialDraft, type SocialAskExtras, type SocialSlot, type SocialView } from "../api";
import { dayKeyOf } from "../calendar";
import { el, replaceChildren } from "../dom";
import { chevronRightIcon, linkedinIcon, sparkIcon, tallVideoIcon, wideVideoIcon, youtubeIcon } from "../icons";
import { withTimeout } from "../requestTimeout";
import { loadVisual, visualUrl } from "../socialVisual";
import { MAX_TOPIC } from "../socialComposer";
import { askedIdea, CHANNEL_NAMES, zonedParts } from "../socialWords";
import { type Filter, matchesChannel } from "./model";
import { pictureFields } from "./pictureKind";
import { canPicture, draftAsk, longDue } from "./postSteps";
import { activeRequest, again, askedWhole, cancelFailed, cancelRow, DRAFT_POLL_MS, requestLine, wasAnswered } from "./postText";

/** Cards before "Show more" on a grid of *columns*: full rows only, up to nine; six on a phone. */
export const firstCards = (columns: number): number => (columns < 2 ? 6 : Math.max(1, Math.floor(9 / columns)) * columns);
/** The grid's columns as style.css starts them, until it has been measured. */
const COLUMNS = 4;
/** A post due within this many days is amber. */
const SOON_DAYS = 10;

export interface CardHooks {
  context: ExtensionContext;
  view: () => SocialView;
  /** The Both, AE, HC switch. */
  filter: () => Filter;
  /** Read the posts again, with a read that starts after this call. */
  refresh: () => Promise<void>;
  openPost: (slotId: string) => void;
  /** The server takes a picture kind and a count: the row above the cards counts for them too. */
  rich?: () => boolean;
  /** The expert post the idea line is for now. */
  picking: () => string | null;
  /** Pick a topic: give the idea line to this post. */
  pick: (slot: SocialSlot) => void;
}

/** The idea typed for an expert post. */
type AskIdea = Pick<SocialAskExtras, "note" | "refs"> & { topic?: string };

export interface NewPostCards {
  node: HTMLElement;
  draw: () => void;
  /** Ask the box for this post's draft; why it could not, or null. *refused* gets the server's error. */
  ask: (slot: SocialSlot, idea?: AskIdea, refused?: (error: unknown) => void) => Promise<string | null>;
  focus: (slotId: string) => void;
  stop: () => void;
}

const untexted = (slot: SocialSlot): boolean => slot.state === "planned" && !slot.has_draft;

/** Which request a slot has, and how far it is: a message about one says nothing about the next. */
const requestKey = (slot: SocialSlot | undefined): string => {
  const req = slot?.draft_request;
  return req ? `${req.state} ${req.requested_at}` : "";
};

/** The planned posts without a text, and those in *asked* that got theirs, by due time. */
export const cardSlots = (slots: SocialSlot[], filter: Filter, asked: ReadonlySet<string> = new Set()): SocialSlot[] =>
  slots.filter((s) => (untexted(s) || (s.state === "planned" && asked.has(s.id))) && matchesChannel(s, filter)).sort((a, b) => Date.parse(a.due) - Date.parse(b.due));

export function cardTitle(slot: SocialSlot): string {
  if (slot.kind === "tool") return slot.tool ?? "Tool post";
  if (slot.kind === "expert") return slot.draft_request?.topic || slot.topic || "Expert post, no topic yet";
  if (slot.kind === "own") return slot.draft_request?.topic || slot.topic || "Your own post";
  return slot.title ?? "Untitled video";
}

/** The card's line: which post it is, when it goes out, and that it has no text while that is so. *nextTool*: the first of the tool rotation. */
export function cardLine(slot: SocialSlot, now: number, tz: string, nextTool = false): { text: string; tone: "late" | "due" | "muted" } {
  const due = Date.parse(slot.due);
  const { date } = zonedParts(due, tz);
  const days = (Date.parse(`${dayKeyOf(due, tz)}T12:00:00Z`) - Date.parse(`${dayKeyOf(now, tz)}T12:00:00Z`)) / 86_400_000;
  const late = due < now;
  const tone = late ? "late" : days <= SOON_DAYS ? "due" : "muted";
  const channel = slot.channel ? `${CHANNEL_NAMES[slot.channel] ?? slot.channel.toUpperCase()} ` : "";
  const page = channel.trim() || "LinkedIn";
  const untold = slot.has_draft ? "" : " No text yet.";
  if (late) {
    const what = slot.kind === "tool" ? "Tool rotation" : slot.kind === "expert" ? "Expert post" : slot.kind === "own" ? `${channel}post` : slot.kind === "short" ? `${channel}Short` : page;
    return { text: `${what}${slot.platform === "yt_community" ? " Community" : ""}, late since ${date}.${untold}`, tone };
  }
  if (slot.kind === "tool") return { text: nextTool ? `Next in the tool rotation, ${date}.` : `Tool rotation, ${date}.`, tone };
  if (slot.kind === "expert") return { text: `Planned for ${longDue(slot.due, tz)}.`, tone };
  // A video has a LinkedIn post and a Community post with one title: the line tells them apart.
  const community = slot.platform === "yt_community" ? "Community" : "";
  if (slot.kind === "own") return { text: `${channel}${community || "post"}, ${date}.${untold}`, tone };
  if (slot.kind === "short") return { text: `${channel}Short${community && ` ${community}`}, ${date}.${untold}`, tone };
  if (slot.kind === "live") return { text: `${channel}stream${community && ` ${community}`}, ${date}.${untold}`, tone };
  return { text: `${page}${community && ` ${community}`}, public ${date}.${untold}`, tone };
}

function kindIcon(slot: SocialSlot): SVGElement {
  if (slot.kind === "short") return tallVideoIcon(20);
  if (slot.kind === "video" || slot.kind === "live") return wideVideoIcon(20);
  return slot.platform === "yt_community" ? youtubeIcon(20) : linkedinIcon(20);
}

/** One line of plain text; without format characters (a joined emoji's glue), which the server takes out of a topic. */
const flat = (text: string): string => text.replace(/\p{Cf}/gu, "").replace(/\s+/g, " ").trim();
/** A first line as the server cuts it (`topic_from_note`): at a word, under the topic's limit, counted in whole characters. */
const cutTopic = (first: string): string => {
  const all = [...first];
  if (all.length <= MAX_TOPIC) return first;
  const head = all.slice(0, MAX_TOPIC - 1).join("");
  return all[MAX_TOPIC - 1] === " " || !head.includes(" ") ? head : head.slice(0, head.lastIndexOf(" "));
};
/** The request on *slot* carries *mine*. A full list leaves the longer ideas out (null): then its topic, the first line, has to do. */
const sameIdea = (slot: SocialSlot, mine: AskIdea): boolean => {
  const idea = ("note" in mine ? mine.note : mine.topic) ?? "";
  const topic = slot.draft_request?.topic ?? "";
  if (slot.draft_request?.note !== null) return flat(askedIdea(slot, topic)) === flat(idea);
  const first = flat(idea.split("\n").find((line) => line.trim()) ?? "");
  return flat(topic) === first || flat(topic) === cutTopic(first);
};

/** Picture boxes that show the kind's icon until the post's picture is read, which waits until they are on screen. */
export function lazyPictures(context: ExtensionContext | null): { box: (slot: SocialSlot, cls: string) => HTMLElement; forget: (card: HTMLElement | undefined) => void; stop: () => void } {
  let alive = true;
  const waiting = new Map<Element, SocialSlot>();
  const paint = async (box: HTMLElement, slot: SocialSlot): Promise<void> => {
    const blob = context && (await loadVisual(context, slot).catch(() => null));
    const url = blob && visualUrl(blob);
    if (alive && url) replaceChildren(box, [el("img", { src: url, alt: "" })]);
  };
  const observer =
    typeof IntersectionObserver === "undefined"
      ? null
      : new IntersectionObserver((entries) => {
          for (const entry of entries) {
            const slot = waiting.get(entry.target);
            if (!entry.isIntersecting || !slot) continue;
            observer?.unobserve(entry.target);
            waiting.delete(entry.target);
            void paint(entry.target as HTMLElement, slot);
          }
        });
  return {
    box: (slot, cls) => {
      const box = el("span", { class: cls }, kindIcon(slot));
      if (slot.visual && observer) {
        waiting.set(box, slot);
        observer.observe(box);
      } else if (slot.visual) void paint(box, slot);
      return box;
    },
    /** A card goes away or is drawn anew: its picture is not waited for any more. */
    forget: (card) => {
      for (const box of waiting.keys())
        if (card?.contains(box)) {
          observer?.unobserve(box);
          waiting.delete(box);
        }
    },
    stop: () => {
      alive = false;
      observer?.disconnect();
    },
  };
}

export function newPostCards(hooks: CardHooks): NewPostCards {
  const heading = el("h3", { class: "st-np-h" }, "Or start from something that needs a post");
  const grid = el("div", { class: "st-np-cards" });
  const none = el("p", { class: "st-np-none" });
  const more = el("button", { type: "button", class: "btn btn-quiet st-np-more" });
  const node = el("section", { class: "st-np-needs", "aria-label": "Planned posts that need a text" }, heading, grid, more, none);
  /** Posts whose request was running while this New post is open: one that got its text stays, and says so. */
  const asked = new Set<string>();
  const pending = new Set<string>();
  /** Why the last press did not work, and the request it was about: once that moves on, the message goes. */
  const failed = new Map<string, { why: string; about: string }>();
  const nodes = new Map<string, { key: string; node: HTMLElement }>();
  const pictures = lazyPictures(hooks.context);
  let all = false;
  let columns = COLUMNS;
  let alive = true;
  let timer: ReturnType<typeof setTimeout> | null = null;

  const slotNow = (id: string): SocialSlot | undefined => hooks.view().slots.find((s) => s.id === id);

  const act = async (slot: SocialSlot, go: () => Promise<string | null>): Promise<string | null> => {
    if (pending.has(slot.id)) return null;
    pending.add(slot.id);
    failed.delete(slot.id);
    draw();
    const why = await go();
    pending.delete(slot.id);
    if (why) failed.set(slot.id, { why, about: requestKey(slotNow(slot.id)) });
    if (!alive) return why;
    draw();
    // The button was off for that moment and the title held the focus: give it back.
    const card = nodes.get(slot.id)?.node;
    if (card?.contains(document.activeElement)) focus(slot.id);
    return why;
  };

  const ask = (slot: SocialSlot, idea?: AskIdea, refused?: (error: unknown) => void): Promise<string | null> =>
    act(slot, async () => {
      const body = draftAsk(slot);
      if (!body) return "The box cannot draft this post. Open it and write it there.";
      let why: string | null = null;
      let silent = false;
      try {
        const detail = await withTimeout(requestSocialDraft(hooks.context, !idea && askedWhole(slot) ? { id: slot.id, again: true } : { id: slot.id, ...(idea ?? again(slot, body.topic)), ...(hooks.rich?.() ? pictureFields(canPicture(slot), true) : { pictures: body.pictures }) }));
        asked.add(slot.id);
        // Shown at once, also when the read after it fails.
        const now = hooks.view().slots.find((s) => s.id === slot.id);
        if (now) {
          now.draft_request = detail.draft_request;
          now.asked = detail.asked;
        }
      } catch (error) {
        silent = !wasAnswered(error);
        if (silent) asked.add(slot.id);
        refused?.(error);
        why = `Could not ask for a draft (${describeError(error)}).`;
      }
      if (alive) await hooks.refresh().catch(() => undefined);
      const after = hooks.view().slots.find((s) => s.id === slot.id);
      if (!why || !after || !activeRequest(after)) return why;
      // No answer in time, but the box has it after all: the card shows the request instead. A request that was
      // refused, or that carries another idea, is somebody else's.
      if (silent && (!idea || sameIdea(after, idea))) return null;
      return "Another window already asked for a draft of this post, so yours was not sent.";
    });

  const cancel = (slot: SocialSlot): Promise<string | null> =>
    act(slot, async () => {
      let why: string | null = null;
      try {
        await withTimeout(cancelSocialDraft(hooks.context, slot.id));
        const now = hooks.view().slots.find((s) => s.id === slot.id);
        if (now) cancelRow(now);
        asked.delete(slot.id);
      } catch (error) {
        why = cancelFailed(error);
      }
      if (alive) await hooks.refresh().catch(() => undefined);
      return why;
    });

  const build = (slot: SocialSlot, nextTool: boolean): { key: string; make: () => HTMLElement } => {
    const { tz } = hooks.view().rules;
    const title = cardTitle(slot);
    const line = cardLine(slot, Date.now(), tz, nextTool);
    const landed = slot.has_draft;
    const request = landed ? null : requestLine(slot, tz, hooks.view().drafter_live);
    const picking = hooks.picking() === slot.id;
    const waiting = pending.has(slot.id);
    const problem = landed ? undefined : failed.get(slot.id)?.why;
    const body = draftAsk(slot);
    type Act = [key: string, label: string, title: string, onClick: () => unknown, icon: SVGElement | null];
    const act: Act | null = landed
      ? ["open", "Open", "Open this post with its draft", () => hooks.openPost(slot.id), chevronRightIcon(16)]
      : request?.action === "cancel"
        ? ["cancel", "Cancel", "Stop this request; the post stays planned with no text", () => cancel(slot), null]
        : activeRequest(slot)
          ? null
          : !body
            ? ["open", "Write it", "Open this post and write it there", () => hooks.openPost(slot.id), chevronRightIcon(16)]
            : request?.action === "retry" || (problem && slot.kind !== "expert")
              ? ["ask", "Try again", "Ask the box to draft this post again", () => ask(slot), sparkIcon(16)]
              : slot.kind === "expert"
                ? ["ask", "Pick a topic", "Type this post's topic in the box above", () => hooks.pick(slot), chevronRightIcon(16)]
                : ["ask", "Draft it", "Ask the box to draft this post now", () => ask(slot), sparkIcon(16)];
    // The idea line's own Draft it for me is this post's button while its topic is picked.
    const off = waiting || picking;
    const label = waiting ? "One moment..." : picking ? "Type its topic above" : act?.[1];
    const say = problem ?? (landed ? "The draft is here." : request?.text);
    const tone = problem || request?.tone === "error" ? "error" : landed ? "ok" : "info";
    const key = JSON.stringify([title, line, act?.[0], label, off, picking, say, tone, slot.kind, slot.platform, slot.visual ?? null, slot.draft_rev ?? "", body]);
    const make = () => {
      const box = pictures.box(slot, "st-np-pic");
      const open = el("button", { type: "button", class: "st-np-open", "data-k": "title", title: "Open this post" }, box, el("span", { class: "st-np-t" }, title), el("span", { class: `st-np-w is-${line.tone}` }, line.text));
      open.addEventListener("click", () => hooks.openPost(slot.id));
      let go: HTMLButtonElement | null = null;
      if (act && label) {
        // Not dom.ts button(): that one turns itself off on a click, and the focus would be lost before draw() reads it.
        go = el("button", { type: "button", class: "btn btn-quiet st-np-act", "data-k": "act", title: picking ? "Its topic goes in the box above" : act[2], disabled: off, "aria-label": `${label}: ${title}` }, off ? null : act[4], label);
        go.addEventListener("click", () => void act[3]());
      }
      return el("article", { class: `st-np-card${picking ? " is-on" : ""}`, "data-slot": slot.id }, open, el("p", { class: `st-np-say is-${tone}`, role: "status", hidden: !say }, say ?? ""), go);
    };
    return { key, make };
  };

  function draw(): void {
    if (!alive) return;
    for (const s of hooks.view().slots) if (untexted(s) && activeRequest(s)) asked.add(s.id);
    for (const [id, { about }] of failed) if (requestKey(slotNow(id)) !== about) failed.delete(id);
    const slots = cardSlots(hooks.view().slots, hooks.filter(), asked);
    const nextTool = slots.find((s) => s.kind === "tool" && Date.parse(s.due) >= Date.now())?.id;
    const shown = all ? slots : slots.slice(0, firstCards((columns = measure())));
    const at = document.activeElement as HTMLElement | null;
    const focused = at && grid.contains(at) ? { slot: at.closest<HTMLElement>(".st-np-card")?.dataset.slot, k: at.dataset.k } : null;
    const list = shown.map((slot) => {
      const next = build(slot, slot.id === nextTool);
      const have = nodes.get(slot.id);
      // A card that says the same keeps its node, and with it its picture and the focus.
      if (have?.key === next.key) return have.node;
      pictures.forget(have?.node);
      const made = next.make();
      nodes.set(slot.id, { key: next.key, node: made });
      return made;
    });
    const ids = new Set(shown.map((s) => s.id));
    for (const [id, { node: gone }] of nodes) {
      if (ids.has(id)) continue;
      pictures.forget(gone);
      nodes.delete(id);
    }
    if (list.length !== grid.children.length || list.some((n, i) => n !== grid.children[i])) replaceChildren(grid, list);
    more.hidden = shown.length === slots.length;
    more.textContent = `Show ${slots.length - shown.length} more`;
    heading.hidden = grid.hidden = !slots.length;
    none.hidden = !!slots.length;
    const filter = hooks.filter();
    none.textContent = `No planned ${filter === "all" ? "" : `${CHANNEL_NAMES[filter]} `}post is waiting for a text.`;
    if (focused?.slot && document.activeElement !== at) {
      if (nodes.has(focused.slot)) focus(focused.slot, focused.k);
      else (more.hidden ? grid.querySelector<HTMLElement>(".st-np-open") : more)?.focus({ preventScroll: true });
    }
    poll();
  }

  function focus(slotId: string, k = "act"): void {
    const card = nodes.get(slotId)?.node;
    const spot = card?.querySelector<HTMLButtonElement>(`[data-k="${k}"]:not(:disabled)`) ?? card?.querySelector<HTMLButtonElement>('[data-k="title"]');
    spot?.focus({ preventScroll: k !== "act" });
  }

  /** While the box has a request, read the posts again now and then: the draft shows without a press. */
  function poll(): void {
    if (!cardSlots(hooks.view().slots, "all").some(activeRequest)) {
      // Another read said so: "Your posts" may go on reading, and one timer is enough.
      if (timer !== null) clearTimeout(timer);
      timer = null;
      return;
    }
    if (timer !== null) return;
    const mine = (timer = setTimeout(async () => {
      await hooks.refresh().catch(() => undefined);
      if (timer === mine) timer = null;
      if (alive) draw();
    }, DRAFT_POLL_MS));
  }

  /** The grid's columns now; what they were while it is not on the page. */
  function measure(): number {
    const tracks = getComputedStyle(grid).gridTemplateColumns;
    return /^[\d.]+px( [\d.]+px)*$/.test(tracks) ? tracks.split(" ").length : columns;
  }
  // A window made wider or narrower: the rows stay full. "Show more", once pressed, stays open.
  const resized = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => {
    if (!all && measure() !== columns) draw();
  });
  resized?.observe(node);

  more.addEventListener("click", () => {
    const before = grid.children.length;
    all = true;
    draw();
    (grid.children[before]?.querySelector<HTMLElement>(".st-np-open") ?? null)?.focus({ preventScroll: true });
  });

  return {
    node,
    draw,
    ask,
    focus: (slotId) => focus(slotId),
    stop: () => {
      alive = false;
      if (timer !== null) clearTimeout(timer);
      pictures.stop();
      resized?.disconnect();
    },
  };
}
