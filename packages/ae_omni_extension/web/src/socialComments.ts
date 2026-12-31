// YouTube comments inbox (2026-12-09): the Social full view's Comments tab and the compact
// card's Comments tile. Data comes from `GET /v1/ae/social/comments` (social_comments.py); the
// box reads both channels every 15 minutes and writes up to three replies per comment. Nothing
// posts without a press here.
//
// Why: comments went unanswered for months because YouTube Studio never pings. The tab puts
// questions first (oldest first), the reply is one click, and after a send or Skip focus moves to
// the next comment by itself, since the volume grows with every upload.
//
// Answer cards (2026-12-09, Reid's vote, option C): every comment is a card with its reply and
// buttons in place, 3 columns on a wide pane, 2 in between, 1 on a phone (container queries on
// the pane, style.css), instead of a list beside one open reply. Clicking a row to open it was
// a step per comment; a card answers where it sits.
//
// Round 2 (2026-12-15, votes 1A, 2A, 3A): one box holds every ready reply and Tab swaps them
// (socialReplies.ts); Send now posts after a 5 second undo instead of on the next 15 minute
// check; Quick thanks sends every comment with no question from one list (socialQuickThanks.ts).
// The box's always-on worker does that at once. When it is not asking for work (`live` false) the
// card says the send or the new replies wait for the next check, because they do.
//
// Comment text, authors and titles come from YouTube viewers: every string reaches the page
// through textContent, never innerHTML. A read never rebuilds a card while what it shows is
// unchanged on the server, so typing in one card survives a read that changes another.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import {
  AeRequestError,
  cancelSocialComment,
  describeError,
  redraftSocialComment,
  saidNo, sendSocialComment,
  skipSocialComment,
  type SocialComment,
  type SocialCommentKind,
  type SocialComments,
} from "./api";
import { button, el, notice, replaceChildren } from "./dom";
import { chevronLeftIcon, chevronRightIcon, externalLinkIcon } from "./icons";
import { cancelLines, quickItems, quickThanks, type Landed, type QueuedLine, type SentLine } from "./socialQuickThanks";
import { commentUrl, hasEdits, newSet, openBlanks, putBack, repliesOf, secondsLeft, shownEdited, shownText, stepSet, typeInto, undoLeft, updateSet, videoUrl, writeLine, type Hold, type ReadySet } from "./socialReplies";
import { CHANNEL_FULL_NAMES, CHANNEL_NAMES, HELD_WORDS } from "./socialWords";

/** How often the box worker checks (its systemd timer). */
export const CHECK_EVERY_MS = 15 * 60_000;
/** A queued reply says when the worker last checked once its newest check is older than this. */
export const WORKER_LATE_MS = 45 * 60_000;
/** How often the pane reads again while a reply is posting or new ones are being written. */
export const POLL_MS = 3_000;
/** The same once that has gone on for POLL_LONG_MS, or while the box is not live. */
export const POLL_SLOW_MS = 20_000;
export const POLL_LONG_MS = 3 * 60_000;
/** How long a posted card says so before it leaves the list. */
export const POSTED_MS = 4_000;
/** A comment with a reply typed here leaves only once this many whole reads in a row lack it: the
 *  pages of one read are read at different moments, so one read can miss an open comment. */
const GONE_READS = 2;
/** The same for a list that was cut, which may lack a comment that is still open. It is not kept
 *  for good: a long inbox is always cut, and a comment answered elsewhere would never leave. */
const GONE_CUT_READS = 6;

/** An action's failure in words of its own, shown as they are. */
class Said extends Error {}

/** The order cards come in: questions (the server sends them oldest first), generic, thanks and
 *  remarks, the ones still waiting for a suggestion, then noise (shown only from its pill). */
const GROUPS: (SocialCommentKind | null)[][] = [["question"], ["generic"], ["thanks", "remark"], [null], ["noise"]];

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** "3 h", "10 d", "1 mo", "2 y": how long ago a comment was posted. */
export function age(iso: string, now = Date.now()): string {
  const ms = Math.max(0, now - Date.parse(iso));
  const hours = Math.floor(ms / 3_600_000);
  if (hours < 1) return "now";
  if (hours < 24) return `${hours} h`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days} d`;
  if (days < 365) return `${Math.floor(days / 30)} mo`;
  return `${Math.floor(days / 365)} y`;
}

function clock(iso: number, tz?: string): string {
  try {
    return new Date(iso).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone: tz });
  } catch {
    return new Date(iso).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  }
}

/** "Checked 4:15 PM, next check 4:30 PM." from the newest channel check, or why not. */
export function checkedLine(data: SocialComments, tz?: string): string {
  const times = [data.checked_at.ae, data.checked_at.hc].flatMap((t) => (t ? [Date.parse(t)] : []));
  if (!times.length) return "Not checked yet; the first check backfills six months.";
  const last = Math.max(...times);
  return `Checked ${clock(last, tz)}, next check ${clock(last + CHECK_EVERY_MS, tz)}.`;
}

/** False for a list that was cut: what it lacks may still be open. */
const whole = (data: SocialComments): boolean => !data.next && !data.more;

const hasSend = (item: SocialComment) => item.state === "queued" || item.state === "sending";

/** Comments waiting on Reid: a queued or posting reply is not (review round 1, 2026-12-09). */
export function toReply(data: SocialComments): number {
  return data.to_reply ?? data.items.filter((item) => !hasSend(item)).length + (data.more ?? 0);
}

/** Comments whose reply is queued or posting. */
export function sendingCount(data: SocialComments): number {
  return data.sending ?? data.items.filter(hasSend).length;
}

/** The compact card's fourth tile: the count to reply, or all caught up, and any sending. */
export function commentsTileText(data: SocialComments | null, error: unknown): { value: string; note: string; hot: boolean } {
  if (!data) return { value: error ? "?" : "...", note: error ? "could not be read" : "reading", hot: false };
  const n = toReply(data);
  const sending = sendingCount(data);
  const tail = sending ? `, ${sending} sending` : "";
  return n ? { value: String(n), note: `to reply${tail}`, hot: true } : { value: "0", note: `all caught up${tail}`, hot: false };
}

/** What a queued reply says while the box is not asking for work: the next check, or, when the
 *  newest check is over 45 minutes old, how long ago it was (so a stopped worker is not hidden). */
export function queuedLabel(data: SocialComments | null, now = Date.now()): string {
  const times = data ? [data.checked_at.ae, data.checked_at.hc].flatMap((t) => (t ? [Date.parse(t)] : [])) : [];
  const last = times.length ? Math.max(...times) : null;
  if (last !== null && now - last > WORKER_LATE_MS) {
    return `Waiting to post: the box last checked ${Math.floor((now - last) / 60_000)} min ago`;
  }
  return "Posts at the next check, within 15 minutes";
}

/** The items in the order the grid shows them: by group, each in the server's order. */
export function ordered(items: SocialComment[]): SocialComment[] {
  return GROUPS.flatMap((kinds) => items.filter((item) => kinds.includes(item.kind)));
}

/** The open items after *id* in grid order (wrapping), skipping *id* itself and any item
 *  *shown* leaves out (hidden noise). */
function followers(items: SocialComment[], id: string, shown: (item: SocialComment) => boolean = () => true): string[] {
  const list = ordered(items);
  const at = list.findIndex((item) => item.id === id);
  const rest = [...list.slice(at + 1), ...list.slice(0, Math.max(0, at))];
  return rest.filter((item) => item.id !== id && shown(item) && (item.state === "open" || item.state === "error")).map((item) => item.id);
}

/** The next open item after *id* in grid order (wrapping), skipping *id* itself and any item
 *  *shown* leaves out (hidden noise). */
export function nextAfter(items: SocialComment[], id: string, shown?: (item: SocialComment) => boolean): string | null {
  return followers(items, id, shown)[0] ?? null;
}

/** Where a reply on its way stands: inside its undo window, posting, waiting for the next check,
 *  or posted (the card says so for a moment, then leaves). */
type Phase = "hold" | "posting" | "waiting" | "posted";

/** A hashable view of what a card shows; the card is rebuilt only when it changes, so typing in
 *  one card survives a read that changes another. The age is left out: it is updated in place. */
const signature = (item: SocialComment, own: boolean, phase: string, label: string, name: string): string =>
  JSON.stringify([
    item.id,
    item.state,
    item.kind,
    item.channel,
    item.author,
    item.video,
    item.video_title,
    item.text,
    item.clipped,
    item.follow_up,
    repliesOf(item),
    item.needs,
    item.error,
    item.redrafting,
    item.reply,
    own,
    phase,
    label,
    name,
  ]);

export interface CommentsHost {
  context: ExtensionContext;
  /** Read the card again (the Social view and the comments); *fresh* waits out a read already in
   *  flight and starts a new one, so the answer reflects a change just made. */
  refresh: (fresh?: boolean) => Promise<void>;
  /** The channel's full name for "Send as ..." (the server's `channel_names`). */
  channelName: (channel: string) => string;
  /** The Social card's time zone, for the check times. */
  tz: () => string | undefined;
}

interface PaneState {
  data: SocialComments | null;
  error: unknown;
  phone: boolean;
  /** The last answer the host handed over, and how many different ones there were. */
  read: SocialComments | null;
  reads: number;
  /** Comments with a reply typed here that the last reads lacked, and how much those reads in a row count (GONE_CUT_READS: it leaves). */
  missing: Map<string, number>;
  /** Comments skipped here: these leave at once. */
  skipped: Set<string>;
  /** Each comment's ready replies with Reid's edits, by item id. An edited set outlives its
   *  comment, so a comment that comes back still has the words typed for it. */
  sets: Map<string, ReadySet>;
  /** Items with no reply yet where Write my own is open. */
  own: Set<string>;
  /** Undo windows by item id. A closed one stays, so a read never opens it again. */
  holds: Map<string, Hold>;
  /** The Quick thanks batch that can still be taken back. */
  batch: { lines: SentLine[]; hold: Hold } | null;
  /** Comments that just went out, shown as posted until *end*. */
  posted: Map<string, { item: SocialComment; end: number }>;
  /** The ids on screen at the last draw, in order. */
  order: string[];
  /** Items with a send, skip, cancel or redraft in flight; a second action on one is ignored. */
  acting: Set<string>;
  /** Items whose comment text is shown in full (Show all). */
  expanded: Set<string>;
  noiseOpen: boolean;
  note: { text: string; tone: "error" | "info" } | null;
  /** Each card's node and what it showed, by item id. */
  cards: Map<string, { sig: string; node: HTMLElement }>;
}

export interface CommentsPane {
  node: HTMLElement;
  /** The count pills (with the hidden-noise toggle), for the view's top row beside the tabs. */
  pills: HTMLElement;
  mark: (id: string) => boolean;
  draw: (data: SocialComments | null, error: unknown, phone: boolean) => void;
}

/** The grid's column breaks, by the pane's own width (container `ytc` in style.css). */
export const TWO_COLUMNS_PX = 640;
export const THREE_COLUMNS_PX = 1200;

function chip(channel: string): HTMLElement {
  return el("span", { class: `ytc-ch ytc-ch-${channel === "ae" ? "ae" : "hc"}`, title: CHANNEL_FULL_NAMES[channel] ?? channel }, CHANNEL_NAMES[channel] ?? channel.toUpperCase());
}

/** The count pills, then the "N hidden" toggle. The toggle is one node updated in place, so
 *  keyboard focus stays on it across the redraw its own click causes (review round 1). */
function drawPills(target: HTMLElement, counts: HTMLElement, toggle: HTMLButtonElement, quick: HTMLButtonElement, quickOpen: boolean, data: SocialComments | null, s: PaneState): void {
  target.hidden = !data || !data.items.length;
  if (!data || !data.items.length) {
    replaceChildren(counts, []);
    toggle.hidden = true;
    quick.hidden = true;
    return;
  }
  const ready = quickItems(data.items).length;
  quick.hidden = !ready || quickOpen;
  quick.textContent = `Quick thanks (${ready})`;
  const c = data.counts;
  const pills: HTMLElement[] = [];
  if (c.question) pills.push(el("span", { class: "ytc-pill is-q" }, plural(c.question, "question", "questions")));
  if (c.generic) pills.push(el("span", { class: "ytc-pill", title: "Reads like a paraphrase of the video or praise with no question" }, `${c.generic} generic`));
  if (c.thanks) pills.push(el("span", { class: "ytc-pill" }, `${c.thanks} thanks`));
  if (c.remark) pills.push(el("span", { class: "ytc-pill" }, plural(c.remark, "remark", "remarks")));
  if (c.unclassified) pills.push(el("span", { class: "ytc-pill", title: "Read on the last check; the replies follow on the next one" }, `${c.unclassified} new`));
  replaceChildren(counts, pills);
  toggle.hidden = !c.noise;
  toggle.textContent = `${c.noise} hidden`;
  toggle.setAttribute("aria-pressed", s.noiseOpen ? "true" : "false");
  toggle.title = s.noiseOpen ? "Hide the noise again (timestamps, emoji and spam)" : "Show the noise: timestamps, emoji and spam";
}

/** The video's title as a link to this comment on YouTube. The frame cannot open a page itself,
 *  so the press goes to *open* (the host); the address stays on the link for a copy. */
function videoLink(item: SocialComment, open: (item: SocialComment) => void): HTMLElement {
  const link = el(
    "a",
    {
      class: "ytc-video",
      href: commentUrl(item),
      target: "_blank",
      rel: "noopener noreferrer",
      title: `Open this comment on YouTube: ${item.video_title}`,
      "aria-label": `Open this comment on YouTube: ${item.video_title}`,
    },
    el("span", {}, item.video_title),
    externalLinkIcon(),
  );
  link.addEventListener("click", (event) => {
    event.preventDefault();
    open(item);
  });
  return link;
}

/** The card's meta line: channel, author, age, the video (cut with an ellipsis), any state. */
function metaLine(item: SocialComment, now: number, open: (item: SocialComment) => void): HTMLElement {
  return el(
    "div",
    { class: "ytc-meta" },
    chip(item.channel),
    el("b", { class: "ytc-author", title: item.author || undefined }, item.author || "(no name)"),
    el("span", { class: "ytc-age" }, age(item.published_at, now)),
    el("span", { "aria-hidden": "true" }, "·"),
    videoLink(item, open),
    item.follow_up ? el("span", { class: "social-chip", title: "A reply after the channel's own reply in this thread" }, "Follow-up") : "",
    item.state === "error" ? el("span", { class: "social-chip chip-warn", title: item.error ?? undefined, "aria-label": item.error ? `Failed: ${item.error}` : undefined }, "Failed") : "",
  );
}

/** The comment's words: clamped by height, with Show all to open the rest in place. */
function saidBlock(item: SocialComment, expanded: Set<string>): HTMLElement {
  const full = expanded.has(item.id);
  const text = el("div", { class: `ytc-text${full ? " is-full" : ""}` }, item.text);
  const more = el("button", { type: "button", class: "linkish ytc-more", "aria-expanded": full ? "true" : "false" }, full ? "Show less" : "Show all");
  more.hidden = !full;
  more.addEventListener("click", () => {
    const open = !text.classList.contains("is-full");
    text.classList.toggle("is-full", open);
    if (open) expanded.add(item.id);
    else expanded.delete(item.id);
    more.textContent = open ? "Show less" : "Show all";
    more.setAttribute("aria-expanded", open ? "true" : "false");
  });
  const clip = item.clipped ? el("p", { class: "meta ytc-clip" }, "This comment is too long to show whole here. Its video title opens all of it on YouTube.") : null;
  return el("div", { class: "ytc-said" }, text, more, clip);
}

/** Show all appears only where the clamp hides something. Every read of the layout comes before
 *  any write, so a long list is measured in one pass. */
function measureSaid(root: HTMLElement): void {
  const found = [...root.querySelectorAll<HTMLElement>(".ytc-said")].flatMap((said) => {
    const text = said.querySelector<HTMLElement>(".ytc-text");
    const more = said.querySelector<HTMLButtonElement>(".ytc-more");
    if (!text || !more || text.classList.contains("is-full") || !text.clientHeight) return [];
    return [{ more, fits: text.scrollHeight <= text.clientHeight + 1 }];
  });
  for (const { more, fits } of found) more.hidden = fits;
}

/** Disable a card's enabled controls while its action is in flight, marking the ones it changed. */
function holdControls(card: HTMLElement): void {
  for (const control of card.querySelectorAll<HTMLButtonElement | HTMLTextAreaElement>("button, textarea")) {
    if (control.disabled) continue;
    control.disabled = true;
    control.dataset.held = "1";
  }
}

/** Give back the controls holdControls took. */
function releaseControls(card: HTMLElement): void {
  for (const control of card.querySelectorAll<HTMLButtonElement | HTMLTextAreaElement>("[data-held]")) {
    control.disabled = false;
    delete control.dataset.held;
  }
}

/** What the owner still has to fill in before the reply shown can go, or "". A reply with no blank
 *  beside ones that have them needs nothing. */
function needsLine(item: SocialComment, set: ReadySet): string {
  const open = openBlanks(set);
  if (open.length) {
    // The worker's own "Fill in: [..]" only names the blanks again.
    const why = item.needs && !item.needs.startsWith("Fill in") ? `: ${item.needs}` : "";
    return `Fill in ${open.join(", ")} to send${why}`;
  }
  return item.needs && !set.blanks.length ? `Needs from you: ${item.needs}` : "";
}

/** A running sign beside words that say what is running. */
const spinner = () => el("span", { class: "ytc-spin", "aria-hidden": "true" });

/** One quiet line over an answer that a failed read left in place. */
export const heldLine = (retry: () => Promise<void>): HTMLElement =>
  el("div", { class: "notice sv-held", role: "status" }, el("span", {}, HELD_WORDS), button("Retry", { title: "Read it again", onClick: retry }));

export function commentsPane(host: CommentsHost): CommentsPane {
  const s: PaneState = {
    data: null,
    error: null,
    phone: false,
    read: null,
    reads: 0,
    missing: new Map(),
    skipped: new Set(),
    sets: new Map(),
    own: new Set(),
    holds: new Map(),
    batch: null,
    posted: new Map(),
    order: [],
    acting: new Set(),
    expanded: new Set(),
    noiseOpen: false,
    note: null,
    cards: new Map(),
  };
  const status = el("div", { class: "ytc-status" });
  const grid = el("div", { class: "ytc-grid", role: "list" });
  const foot = el("p", { class: "meta ytc-listfoot" });
  const message = el("div", { class: "ytc-message" });
  const live = el("div", { class: "sr-only ytc-live", role: "status", "aria-live": "polite" });
  const quick: ReturnType<typeof quickThanks> = quickThanks({
    get context() {
      return host.context;
    },
    meta: (item) => metaLine(item, Date.now(), openComment),
    said: (item) => saidBlock(item, s.expanded),
    typed: (id) => {
      const set = s.sets.get(id);
      return set && shownEdited(set) && shownText(set).trim() && !openBlanks(set).length ? shownText(set) : null;
    },
    keep: (id, was, text) => {
      const item = s.data?.items.find((i) => i.id === id);
      const set = s.sets.get(id) ?? newSet(item ? repliesOf(item) : []);
      writeLine(set, was, text);
      s.sets.set(id, set);
      s.cards.delete(id);
    },
    check: (ids) => landed(ids),
    sent: (lines, start) => batchSent(lines, start),
    closed: () => {
      redraw();
      const at = quickButton.hidden ? grid.querySelector<HTMLElement>(".ytc-card") : quickButton;
      if (!document.activeElement || document.activeElement === document.body) at?.focus();
    },
    say: (text) => {
      live.textContent = text;
    },
  });
  const scroll = el("div", { class: "ytc-scroll" }, quick.node, grid, message, foot);
  const node = el("div", { class: "ytc", "aria-label": "YouTube comments" }, status, scroll, live);
  const counts = el("span", { class: "ytc-counts-list" });
  const toggle = el("button", { type: "button", class: "ytc-pill ytc-pill-btn", "aria-pressed": "false" });
  toggle.hidden = true;
  const quickButton = el("button", { type: "button", class: "btn btn-primary ytq-open", title: "Answer every comment with no question from one list" });
  quickButton.hidden = true;
  const pills = el("div", { class: "ytc-counts" }, counts, toggle, quickButton);
  pills.hidden = true;

  const redraw = () => paint();
  toggle.addEventListener("click", () => {
    s.noiseOpen = !s.noiseOpen;
    redraw();
  });
  quickButton.addEventListener("click", () => {
    if (!s.data) return;
    quick.open(s.data.items);
    redraw();
    scroll.scrollTop = 0;
    quick.node.querySelector<HTMLElement>(".ytq-head b")?.focus();
  });

  // The card being answered: the last card focus went into. It changes colours only.
  node.addEventListener("focusin", (event) => {
    const card = (event.target as HTMLElement).closest<HTMLElement>(".ytc-card");
    if (!card) return;
    for (const other of grid.querySelectorAll<HTMLElement>(".ytc-card.is-edit")) if (other !== card) other.classList.remove("is-edit");
    card.classList.add("is-edit");
  });

  const measureAll = () => requestAnimationFrame(() => measureSaid(scroll));
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(measureAll).observe(scroll);

  /** Open *item* on YouTube. A host that only opens plain video addresses refuses the one that
   *  names a comment: then the video opens and the pane says so. */
  async function openComment(item: SocialComment): Promise<void> {
    s.note = null;
    try {
      await host.context.navigation.openExternal(commentUrl(item));
    } catch {
      try {
        await host.context.navigation.openExternal(videoUrl(item));
        s.note = { text: "YouTube opened at the video. This app cannot open a single comment yet.", tone: "info" };
      } catch (error) {
        s.note = { text: `YouTube could not be opened from here (${describeError(error)}). Copy this address: ${commentUrl(item)}`, tone: "error" };
      }
    }
    redraw();
  }

  /** Change one comment here at once, ahead of the read that confirms it. */
  const patch = (id: string, fields: Partial<SocialComment>) => {
    if (s.data) s.data = { ...s.data, items: s.data.items.map((item) => (item.id === id ? { ...item, ...fields } : item)) };
  };

  const phaseOf = (item: SocialComment): Phase | null => {
    if (s.posted.has(item.id)) return "posted";
    if (item.state === "sending") return "posting";
    if (item.state !== "queued") return null;
    const hold = s.holds.get(item.id);
    if (hold && undoLeft(hold) > 0) return "hold";
    return s.data?.live ? "posting" : "waiting";
  };

  // The undo clock: one timer while any window is open. It changes the seconds in place, and
  // draws again when a window closes.
  let ticker: ReturnType<typeof setInterval> | undefined;
  const tick = () => {
    let closed = false;
    for (const at of node.querySelectorAll<HTMLElement>("[data-undo]")) {
      const hold = at.dataset.undo ? s.holds.get(at.dataset.undo) : s.batch?.hold;
      const left = hold ? undoLeft(hold) : 0;
      if (left <= 0) closed = true;
      else if (at.textContent !== secondsLeft(left)) at.textContent = secondsLeft(left);
    }
    if (closed) redraw();
    if (!node.isConnected || !node.querySelector("[data-undo]")) {
      clearInterval(ticker);
      ticker = undefined;
    }
  };
  const startTicker = () => {
    if (!ticker && node.querySelector("[data-undo]")) ticker = setInterval(tick, 200);
  };

  /** Seconds that count down: *id*'s window, or the batch's with "". */
  const counting = (id: string, hold: Hold) => el("span", { "data-undo": id }, secondsLeft(undoLeft(hold)));

  // Read again while something is under way (a reply posting, new ones being written, or a comment
  // with typed words that one read lacked): every 3 seconds, more slowly once it drags on or
  // while the box is not live. It stops with the pane.
  let poller: ReturnType<typeof setTimeout> | undefined;
  let pollingSince: number | null = null;
  const schedulePoll = () => {
    const under = !!s.data?.items.some((item) => item.redrafting || hasSend(item)) || (s.missing.size > 0 && !!s.data && whole(s.data));
    if (!under) {
      pollingSince = null;
      clearTimeout(poller);
      poller = undefined;
      return;
    }
    if (poller !== undefined) return;
    pollingSince ??= Date.now();
    const slow = !s.data?.live || Date.now() - pollingSince > POLL_LONG_MS;
    poller = setTimeout(() => {
      poller = undefined;
      if (!node.isConnected) return;
      if (document.visibilityState === "hidden" || node.closest("[hidden]")) {
        schedulePoll();
        return;
      }
      void host.refresh().finally(schedulePoll);
    }, slow ? POLL_SLOW_MS : POLL_MS);
  };

  /** Focus *id*'s card (its reply box, its picked line, else its first button), or the first card. */
  const focusCard = (id: string | null) => {
    const cards = [...grid.querySelectorAll<HTMLElement>(".ytc-card")];
    const card = cards.find((c) => c.dataset.comment === id) ?? cards[0];
    if (!card) return;
    const target =
      card.querySelector<HTMLElement>(".ytc-text-in") ?? card.querySelector<HTMLElement>("button:not(:disabled):not([hidden])") ?? card;
    target.focus();
  };

  /** Run *task* (a send, skip, cancel or redraft) for *id*, read again, then focus the first of
   *  *next* still shown (else the first card), and say *done* in the live region. One action per
   *  card at a time: its controls are disabled meanwhile and a second action is ignored. Focus
   *  moves only when it is still on the acted card, or on nothing (the card went away): a press
   *  elsewhere in the meantime keeps its focus (review round 1). With *atOnce* (Send now, Undo)
   *  the task has already changed the card here, so it shows and focus moves before the read:
   *  an undo window is too short to spend on one. A *task* that answers with words has them said
   *  instead of *done*. */
  const act = async (from: HTMLButtonElement, id: string, done: string, task: () => Promise<unknown>, next: string[], atOnce = false, undo = false): Promise<void> => {
    if (s.acting.has(id)) return;
    s.acting.add(id);
    const first = s.cards.get(id)?.node ?? null;
    if (first) holdControls(first);
    // Controls back before any focus moves: a disabled control takes no focus (review round 2).
    const release = () => {
      s.acting.delete(id);
      for (const card of new Set([first, s.cards.get(id)?.node ?? null])) if (card) releaseControls(card);
      // The button helper re-enables the pressed button only after this returns.
      if (from.isConnected) from.disabled = false;
    };
    // Focus is still on this card, or on nothing: a press elsewhere meanwhile keeps its focus. An
    // undo always goes back to its card: Safari leaves focus where it was when a button is pressed.
    const stayed = (): boolean => {
      const now = document.activeElement as HTMLElement | null;
      return undo || !now || now === document.body || !now.isConnected || now.closest<HTMLElement>(".ytc-card")?.dataset.comment === id;
    };
    s.note = null;
    let said = done;
    try {
      const words = await task();
      if (typeof words === "string") said = words;
    } catch (error) {
      release();
      s.note = { text: error instanceof Said ? error.message : `That did not go through (${describeError(error)}).`, tone: "error" };
      redraw();
      // The card stays: focus goes back to the control that started it, or to the card when a
      // read rebuilt it, unless the user moved to another card meanwhile (fix check, round 2).
      if (stayed()) {
        if (from.isConnected) from.focus();
        else focusCard(id);
      }
      return;
    }
    live.textContent = said;
    const settle = () => {
      release();
      redraw();
      if (!stayed()) return;
      const shown = new Set([...grid.querySelectorAll<HTMLElement>(".ytc-card")].map((c) => c.dataset.comment));
      focusCard(next.find((n) => shown.has(n)) ?? null);
    };
    if (atOnce) {
      settle();
      await host.refresh(true);
      return;
    }
    try {
      await host.refresh(true);
    } finally {
      settle();
    }
  };

  /** Back in the box: *text* as the reply shown for *id*. */
  const restore = (id: string, text: string) => {
    const item = s.data?.items.find((i) => i.id === id);
    const set = s.sets.get(id) ?? newSet(item ? repliesOf(item) : []);
    putBack(set, text);
    s.sets.set(id, set);
    s.holds.delete(id);
    s.cards.delete(id);
    patch(id, { state: "open", reply: null, hold_until: null });
  };

  /** A reply went out from here in a request that left at *start* (the page's own clock): its
   *  card shows the undo window at once, or that it is posting when the window has closed. */
  const queued = (id: string, text: string, until: string | null | undefined, start: number) => {
    if (until) s.holds.set(id, { until, start, own: true });
    patch(id, { state: "queued", error: null, reply: text, hold_until: until ?? null });
  };

  /** The undo came too late: the card says it is posting, and offers nothing it cannot do. */
  const tooLate = (id: string) => {
    s.holds.delete(id);
    patch(id, { state: "sending", hold_until: null });
  };

  /** Read again after sends that gave no answer, and say which of *ids* went out: on their way
   *  now, or gone from the whole list. */
  async function landed(ids: string[]): Promise<Landed> {
    const before = s.reads;
    await host.refresh(true).catch(() => undefined);
    const data = s.reads > before && !s.error ? s.read : null;
    const byId = new Map(data?.items.map((item) => [item.id, item]));
    const out = new Map<string, string | null>();
    const unsure = new Set<string>();
    for (const id of ids) {
      const item = byId.get(id);
      if (item ? hasSend(item) : data && whole(data)) out.set(id, (item?.state === "queued" && item.hold_until) || null);
      else if (!item) unsure.add(id);
    }
    return { out, unsure };
  }

  /** Send now. When the answer is lost, the list says whether the reply went out. */
  async function sendOne(id: string, text: string, close: boolean): Promise<string | undefined> {
    const start = performance.now();
    try {
      const answered = await sendSocialComment(host.context, id, text, close);
      queued(id, text, answered.hold_until, start);
      return undefined;
    } catch (error) {
      if (saidNo(error)) {
        // Answered elsewhere, or gone: the words stay here and the list catches up.
        void host.refresh(true);
        throw error;
      }
      const { out, unsure } = await landed([id]);
      if (unsure.has(id)) {
        throw new Said(`No answer came back (${describeError(error)}), so this reply may have gone out. Sending it again is safe: a reply already on its way is refused.`);
      }
      if (!out.has(id)) throw error;
      const until = out.get(id);
      if (until) s.holds.set(id, { until, start, own: true });
      return "The reply went out";
    }
  }

  /** Undo, or Cancel send. */
  async function takeBack(item: SocialComment): Promise<void> {
    try {
      const back = await cancelSocialComment(host.context, item.id);
      restore(item.id, back.text ?? item.reply ?? "");
    } catch (error) {
      if (!(error instanceof AeRequestError) || (error.status !== 409 && error.status !== 404)) throw error;
      tooLate(item.id);
      void host.refresh(true);
      throw new Said("That reply is already going out, so it could not be taken back.");
    }
  }

  async function batchSent(lines: QueuedLine[], start: number): Promise<void> {
    if (!lines.length) return;
    // A line with no window left (its answer was lost, and the box has it) is the list's to show.
    const held = lines.flatMap((line) => (line.until ? [{ ...line, until: line.until }] : []));
    for (const line of held) queued(line.id, line.text, line.until, start);
    // The first window to close is the one Undo has to beat.
    const first = held.map((line) => line.until).sort((a, b) => Date.parse(a) - Date.parse(b))[0];
    const hold = first ? { until: first, start, own: true } : null;
    s.batch = hold && undoLeft(hold) > 0 ? { lines: held, hold } : null;
    live.textContent = s.batch
      ? `${plural(held.length, "reply posts", "replies post")} in ${secondsLeft(undoLeft(s.batch.hold))}. Undo is above the cards.`
      : `${plural(lines.length, "reply is", "replies are")} going out`;
    redraw();
    await host.refresh(true);
  }

  async function undoBatch(): Promise<void> {
    const batch = s.batch;
    if (!batch) return;
    s.batch = null;
    const answer = await cancelLines(host.context, batch.lines.map((line) => line.id));
    const back = new Set(answer.cancelled);
    const lines = batch.lines.filter((line) => back.has(line.id));
    for (const line of lines) restore(line.id, line.text);
    for (const { id } of answer.refused) tooLate(id);
    const words: string[] = [];
    const late = answer.refused.length;
    if (late) words.push(late === 1 ? "1 reply is already going out, so it could not be taken back." : `${late} replies are already going out, so they could not be taken back.`);
    if (answer.failed.length) words.push(`${plural(answer.failed.length, "reply was", "replies were")} not taken back (${answer.failed[0]!.error}).`);
    s.note = words.length ? { text: words.join(" "), tone: "error" } : null;
    live.textContent = `${plural(lines.length, "reply", "replies")} taken back`;
    if (s.data && !quick.isOpen()) quick.open(s.data.items, lines);
    redraw();
    await host.refresh(true);
  }
  const shownItem = (item: SocialComment) => s.noiseOpen || item.kind !== "noise";

  /** What a reply on its way says, under its words. */
  function onItsWay(item: SocialComment, phase: Phase): HTMLElement {
    const who = item.author || "(no name)";
    if (phase === "posted") return el("div", { class: "ytc-toast" }, el("span", { class: "ytc-done" }, "Posted on YouTube"));
    if (phase === "posting") return el("div", { class: "ytc-toast" }, spinner(), el("span", {}, "Posting to YouTube"));
    const take = (label: string, title: string) => {
      const undo = button(label, {
        title,
        onClick: (b) =>
          act(
            b,
            item.id,
            "Taken back",
            () => takeBack(item),
            [item.id],
            true,
            true,
          ),
      });
      undo.setAttribute("aria-label", `${label}: reply to ${who}`);
      return undo;
    };
    const hold = s.holds.get(item.id);
    if (phase === "hold" && hold) {
      return el(
        "div",
        { class: "ytc-toast" },
        el("span", {}, "Posting in ", counting(item.id, hold)),
        take("Undo", "Take the reply back; its text stays in the reply box"),
      );
    }
    return el("div", { class: "ytc-toast" }, el("span", {}, queuedLabel(s.data)), take("Cancel send", "Take the reply back before the box posts it; its text stays in the reply box"));
  }

  /** The reply box with every ready reply in it, and the line that steps through them. */
  function replyBox(item: SocialComment, set: ReadySet, changed: (text: string) => void): HTMLElement {
    const who = item.author || "(no name)";
    const hintId = `ytc-hint-${item.id}`;
    const area = el("textarea", { class: "ytc-text-in", rows: "1", maxlength: "2000", "aria-label": `Reply to ${who}`, placeholder: "Write the reply" });
    // The box is as tall as its words: style.css draws the same words behind it, so no script
    // measures anything and a window being resized never leaves a scrollbar.
    const grow = el("div", { class: "ytc-grow" }, area);
    const dots = el("span", { class: "ytc-dots", "aria-hidden": "true" });
    const word = el("span", { class: "ytc-step-n" });
    const tabs = el("span", {});
    const step = el("div", { class: "ytc-step", role: "group", tabindex: "-1" });
    // What only the owner can fill in, in one line. While a blank is in the box it names it.
    const needs = el("div", { class: "ytc-needs", role: "status" });
    const drawNeeds = () => {
      const text = needsLine(item, set);
      needs.hidden = !text;
      if (needs.textContent !== text) needs.textContent = text;
    };
    const many = () => set.slots.length > 1;
    // After Escape, Tab is the browser's again until the box is typed in, pressed or entered anew.
    let free = false;
    // The dialog closes on Escape unless something inside it marks itself as open (dialog.ts).
    const mark = () => area.toggleAttribute("data-menu-open", many() && !free && document.activeElement === area);
    const show = () => {
      const text = shownText(set);
      if (area.value !== text) area.value = text;
      grow.dataset.value = text;
      word.textContent = `Reply ${set.at + 1} of ${set.slots.length}`;
      step.setAttribute("aria-label", word.textContent);
      tabs.textContent = set.at === set.slots.length - 1 ? " leaves" : " next";
      replaceChildren(dots, set.slots.map((_, n) => el("i", { class: n === set.at ? "is-on" : undefined })));
      drawNeeds();
      changed(text);
    };
    const swap = (by: 1 | -1) => {
      if (s.acting.has(item.id)) return;
      stepSet(set, by);
      show();
      area.setSelectionRange(area.value.length, area.value.length);
      live.textContent = `Reply ${set.at + 1} of ${set.slots.length}: ${shownText(set)}`;
    };
    const chevron = (by: 1 | -1) => {
      const name = by === 1 ? "Next reply" : "Previous reply";
      const b = el("button", { type: "button", class: "ytc-nav-btn", title: name, "aria-label": name }, by === 1 ? chevronRightIcon(14) : chevronLeftIcon(14));
      b.addEventListener("click", () => swap(by));
      return b;
    };
    area.addEventListener("input", () => {
      free = false;
      mark();
      typeInto(set, area.value);
      grow.dataset.value = area.value;
      drawNeeds();
      changed(area.value);
    });
    area.addEventListener("pointerdown", () => {
      free = false;
    });
    area.addEventListener("focus", mark);
    area.addEventListener("blur", mark);
    area.addEventListener("keydown", (event) => {
      if (!many() || free || event.isComposing || event.ctrlKey || event.altKey || event.metaKey) return;
      if (event.key === "Tab") {
        // At either end Tab is the browser's: it goes on to the next control, so it never traps.
        if (event.shiftKey ? set.at === 0 : set.at === set.slots.length - 1) return;
        event.preventDefault();
        event.stopPropagation();
        swap(event.shiftKey ? -1 : 1);
      } else if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        free = true;
        step.focus();
        live.textContent = "Left the reply box. Tab moves on.";
      }
    });
    const box = el("div", { class: "ytc-draft" }, needs, grow);
    if (many()) {
      area.setAttribute("aria-describedby", hintId);
      step.append(
        dots,
        word,
        el("span", { class: "ytc-keys", "aria-hidden": "true" }, el("kbd", {}, "Tab"), tabs),
        el("span", { class: "ytc-taps", "aria-hidden": "true" }, "tap to step"),
        el("span", { class: "ytc-nav" }, chevron(-1), chevron(1)),
      );
      box.append(step, el("span", { class: "sr-only", id: hintId }, "Tab shows the next ready reply, and leaves the box after the last one. Shift and Tab go the other way. Escape leaves the box, then Tab moves on."));
      box.addEventListener("focusout", (event) => {
        if (!box.contains(event.relatedTarget as Node | null)) free = false;
      });
    }
    show();
    return box;
  }

  /** The answer part of a card: the reply box and the button row, or where its reply stands. */
  function answer(item: SocialComment): HTMLElement[] {
    const name = host.channelName(item.channel);
    const who = item.author || "(no name)";
    const after = () => (s.data ? followers(s.data.items, item.id, shownItem) : []);
    const phase = phaseOf(item);
    const set = s.sets.get(item.id) ?? newSet(repliesOf(item));
    s.sets.set(item.id, set);
    if (phase) {
      return [
        el("div", { class: "ytc-draft is-busy" }, el("div", { class: "ytc-body" }, item.reply ?? shownText(set))),
        onItsWay(item, phase),
      ];
    }
    const parts: HTMLElement[] = [];
    if (item.error) parts.push(notice(item.error, "error"));
    const skip = button("Skip", {
      title: "No reply: take it off the list (counted as skipped this month)",
      onClick: (b) => act(b, item.id, "Skipped", () => skipSocialComment(host.context, item.id).then(() => void s.skipped.add(item.id)), after()),
    });
    skip.classList.add("ytc-skip");

    // Said in words while new replies are on their way; true for a box that is asking for work
    // and for one that only wakes every 15 minutes.
    const writing =
      item.redrafting && s.data?.live
        ? el("p", { class: "ytc-writing", role: "status" }, spinner(), el("span", {}, "Writing new replies. They arrive in under a minute."))
        : item.redrafting
          ? el("p", { class: "ytc-writing", role: "status" }, spinner(), el("span", {}, "New replies asked for. The box picks this up at the next 15 minute check."))
          : item.kind === null
            ? el("p", { class: "ytc-writing" }, "No replies yet. The box writes them at the next 15 minute check.")
            : null;
    if (writing) parts.push(writing);
    if (writing && !set.slots.length && !s.own.has(item.id)) {
      const write = button("Write my own", {
        title: "Write the reply yourself instead of waiting",
        onClick: () => {
          if (s.acting.has(item.id)) return;
          s.own.add(item.id);
          s.cards.delete(item.id);
          redraw();
          focusCard(item.id);
        },
      });
      parts.push(el("div", { class: "ytc-acts" }, write, skip));
      return parts;
    }

    const close = item.kind === "generic";
    const send = button("Send now", {
      kind: "primary",
      title: `Post as ${name} after 5 seconds to undo${close ? ". It closes the thread: a later reply in it will not ping you" : ""}`,
      onClick: (b) => {
        const text = shownText(set).trim();
        if (!text || openBlanks(set).length) return;
        return act(
          b,
          item.id,
          "Posting in 5 seconds. Undo is on its card.",
          () => sendOne(item.id, text, close),
          after(),
          true,
        );
      },
    });
    const again = button("New replies", {
      title: item.redrafting ? "New replies are already on their way" : "Ask the box to write three more; a reply you typed stays",
      disabled: !!item.redrafting || item.kind === null,
      onClick: (b) => act(b, item.id, "New replies asked for", () => redraftSocialComment(host.context, item.id), [item.id]),
    });
    again.setAttribute("aria-label", `New replies to ${who}`);
    const box = replyBox(item, set, (text) => {
      // A card built while its own action runs is held by keptCard, which also gives Send back.
      send.disabled = !text.trim() || openBlanks(set).length > 0;
    });
    parts.push(box, el("div", { class: "ytc-acts" }, send, again, skip));
    return parts;
  }

  /** One answer card: meta, the comment (Show all for a long one), the reply and its buttons. */
  function buildCard(item: SocialComment, now: number): HTMLElement {
    return el(
      "article",
      {
        class: `ytc-card${item.kind === "question" ? " is-q" : ""}`,
        role: "listitem",
        tabindex: "-1",
        "data-comment": item.id,
        "aria-label": `Comment by ${item.author || "(no name)"} on ${item.video_title}`,
      },
      metaLine(item, now, openComment),
      saidBlock(item, s.expanded),
      ...answer(item),
    );
  }

  /** The card for *item*, kept when nothing it shows has changed (typing survives a read). */
  function keptCard(item: SocialComment, now: number): HTMLElement {
    const phase = phaseOf(item);
    const label = phase === "waiting" ? queuedLabel(s.data) : phase === "hold" ? (s.holds.get(item.id)?.until ?? "") : item.redrafting ? `live ${!!s.data?.live}` : "";
    const sig = signature(item, s.own.has(item.id), phase ?? "", label, host.channelName(item.channel));
    const kept = s.cards.get(item.id);
    if (kept && kept.sig === sig) {
      const at = kept.node.querySelector(".ytc-age");
      if (at) at.textContent = age(item.published_at, now);
      return kept.node;
    }
    const built = buildCard(item, now);
    // Rebuilt by a read while its action is in flight: nothing clickable that would do nothing.
    if (s.acting.has(item.id)) holdControls(built);
    s.cards.set(item.id, { sig, node: built });
    return built;
  }

  /** Put *cards* in the grid in order, moving only what is out of place (a focused card that does
   *  not move keeps its focus and caret). */
  function place(cards: HTMLElement[]): void {
    const keep = new Set(cards);
    // A card rebuilt under the keyboard gets its focus (and caret) back.
    const held = document.activeElement as HTMLElement | null;
    const id = held && grid.contains(held) ? held.closest<HTMLElement>(".ytc-card")?.dataset.comment : undefined;
    const caret = held instanceof HTMLTextAreaElement ? ([held.selectionStart, held.selectionEnd] as const) : null;
    for (const child of [...grid.children]) if (!keep.has(child as HTMLElement)) child.remove();
    cards.forEach((c, at) => {
      if (grid.children[at] !== c) grid.insertBefore(c, grid.children[at] ?? null);
    });
    const card = id && !held?.isConnected ? cards.find((c) => c.dataset.comment === id) : undefined;
    if (!card) return;
    const area = caret ? card.querySelector<HTMLTextAreaElement>(".ytc-text-in:not(:disabled)") : null;
    const twin = [...card.querySelectorAll<HTMLButtonElement>("button:not(:disabled):not([hidden])")].find((b) => b.textContent && b.textContent === held?.textContent);
    (area ?? twin ?? card).focus();
    if (area && caret) area.setSelectionRange(caret[0], caret[1]);
  }

  function caughtUp(data: SocialComments, month: string): HTMLElement {
    return el(
      "div",
      { class: "ytc-empty" },
      el("b", {}, "All caught up"),
      el("span", {}, "No comment on either channel is waiting for you."),
      el("span", {}, `${checkedLine(data, host.tz())} ${month}`),
    );
  }

  /** The host's *data*, with every comment back in its place that has a reply typed here and was
   *  missing from this read only. A cut list says less about what it lacks, so it counts less. */
  function withMissing(data: SocialComments): SocialComments {
    const byId = new Set(data.items.map((item) => item.id));
    for (const id of byId) {
      s.missing.delete(id);
      s.skipped.delete(id);
    }
    const items = [...data.items];
    (s.data?.items ?? []).forEach((item, at) => {
      if (byId.has(item.id)) return;
      const set = s.sets.get(item.id);
      const typed = (set && hasEdits(set)) || quick.edited(item.id);
      const reads = (s.missing.get(item.id) ?? 0) + (whole(data) ? GONE_CUT_READS / GONE_READS : 1);
      if (hasSend(item) || s.skipped.has(item.id) || !typed || reads >= GONE_CUT_READS) {
        s.missing.delete(item.id);
        return;
      }
      s.missing.set(item.id, reads);
      items.splice(Math.min(at, items.length), 0, item);
    });
    return items.length === data.items.length ? data : { ...data, items };
  }

  /** Bring what is kept by id up to *data*: undo windows, ready replies, and cards just posted. */
  function keepUp(data: SocialComments): void {
    const before = s.data;
    const now = Date.now();
    const byId = new Map(data.items.map((item) => [item.id, item]));
    if (before && before !== data) {
      // Gone from the list while posting, and this month's tally went up: it is on YouTube.
      const up = data.month.replied - before.month.replied;
      const left = before.items.filter((item) => hasSend(item) && !byId.has(item.id) && s.cards.has(item.id));
      for (const item of left.slice(0, Math.max(0, up))) {
        s.posted.set(item.id, { item, end: now + POSTED_MS });
        setTimeout(redraw, POSTED_MS + 20);
      }
    }
    for (const [id, gone] of s.posted) if (gone.end <= now || byId.has(id)) s.posted.delete(id);
    for (const item of data.items) {
      if (item.state === "queued" && item.hold_until) {
        const held = s.holds.get(item.id);
        if (!held || Date.parse(held.until) !== Date.parse(item.hold_until)) {
          // Sent from another page, or before this one was opened: there is no request of ours to
          // count from, so the server's time decides, and never more than 5 seconds from now.
          s.holds.set(item.id, { until: item.hold_until, start: performance.now() });
        }
      } else if (item.state !== "queued") s.holds.delete(item.id);
      const set = s.sets.get(item.id);
      if (!set) {
        const fresh = newSet(repliesOf(item));
        // A failed send keeps the words that failed.
        if (item.state === "error" && item.reply) putBack(fresh, item.reply);
        s.sets.set(item.id, fresh);
      } else if (updateSet(set, repliesOf(item)) && set.seen.length) {
        s.own.delete(item.id);
        live.textContent = `${plural(set.seen.length, "new reply", "new replies")} to ${item.author || "(no name)"} ready`;
      }
    }
    for (const [id, set] of s.sets) if (!byId.has(id) && !hasEdits(set)) s.sets.delete(id);
  }

  /** The Quick thanks batch's one Undo, while its window is open. */
  function batchToast(): HTMLElement | null {
    const batch = s.batch;
    if (!batch || undoLeft(batch.hold) <= 0) {
      s.batch = null;
      return null;
    }
    const undo = button("Undo", { title: "Take all of them back; the list opens again", onClick: () => undoBatch() });
    undo.setAttribute("aria-label", `Undo: ${plural(batch.lines.length, "reply", "replies")}`);
    return el(
      "div",
      { class: "ytc-toast ytq-toast" },
      el("span", {}, `Posting ${plural(batch.lines.length, "reply", "replies")} in `, counting("", batch.hold)),
      undo,
    );
  }

  /** The host's answer. The same answer again (a window resized, a read that failed) changes
   *  nothing here: what was done on the page since then stays. */
  function draw(data: SocialComments | null, error: unknown, phone: boolean): void {
    s.error = error;
    s.phone = phone;
    if (data !== s.read) {
      s.read = data;
      s.reads += 1;
      const next = data && withMissing(data);
      if (next) keepUp(next);
      s.data = next;
    }
    paint();
  }

  function paint(): void {
    if (s.data) keepUp(s.data);
    drawPane(s.data, s.error);
    startTicker();
    schedulePoll();
  }

  // The status line is rebuilt only when it changes, so a read never takes the batch's Undo from
  // under the keyboard.
  let statusSig = "";
  const held = (): Promise<void> => host.refresh();
  function drawStatus(data: SocialComments | null, error: unknown): void {
    const toast = batchToast();
    const sig = JSON.stringify([error ? describeError(error) : null, !!data, s.note, s.batch?.hold ?? null]);
    if (sig === statusSig) return;
    statusSig = sig;
    replaceChildren(status, [
      error ? (data ? heldLine(held) : notice(`The comments could not be read (${describeError(error)}).`, "error")) : null,
      s.note ? notice(s.note.text, s.note.tone) : null,
      toast,
    ]);
  }

  function drawPane(data: SocialComments | null, error: unknown): void {
    const now = Date.now();
    drawStatus(data, error);
    if (data) quick.sync(data.items);
    const listing = quick.isOpen();
    drawPills(pills, counts, toggle, quickButton, listing, data, s);
    if (!data) {
      grid.hidden = true;
      foot.hidden = true;
      message.hidden = false;
      s.cards.clear();
      place([]);
      replaceChildren(message, [error ? null : el("p", { class: "meta" }, "Reading")]);
      return;
    }
    const month = `This month: ${data.month.replied} replied, ${data.month.skipped} skipped.`;
    const visible = ordered(data.items).filter(shownItem);
    // A card just posted keeps its place until it has said so.
    const ghosts = [...s.posted.values()].map(({ item }) => item).sort((a, b) => s.order.indexOf(a.id) - s.order.indexOf(b.id));
    for (const item of ghosts) visible.splice(Math.min(Math.max(0, s.order.indexOf(item.id)), visible.length), 0, item);
    s.order = visible.map((item) => item.id);
    const ids = new Set(s.order);
    for (const id of [...s.cards.keys()]) if (!ids.has(id)) s.cards.delete(id);
    place(visible.map((item) => keptCard(item, now)));
    const hidden = data.counts.noise && !s.noiseOpen ? `Hidden: ${plural(data.counts.noise, "noise comment", "noise comments")} (timestamps, emoji and spam).` : "";
    const cut = data.next ? ` Showing the first ${data.items.length.toLocaleString("en-US")} comments.` : "";
    const more = data.more ? ` ${data.more} more not shown; reply to some to see them.` : "";
    const empty = !visible.length;
    grid.hidden = empty || listing;
    message.hidden = !empty || listing;
    foot.hidden = listing || (empty && !hidden && !cut);
    // Every open comment answered, or only hidden noise left: caught up, then the hidden count.
    replaceChildren(message, empty ? [caughtUp(data, month)] : []);
    foot.textContent = empty ? `${hidden}${cut}`.trim() : `${checkedLine(data, host.tz())} ${month}${cut}${more}${hidden ? ` ${hidden}` : ""}`;
    measureAll();
  }

  /** Scroll to one comment and mark it (the Social tab's left list); false when it is not on screen. */
  function mark(id: string): boolean {
    // Quick thanks lies over the cards; closing it keeps its changed lines in the cards' own boxes.
    if (quick.isOpen() && !quick.sending()) quick.close();
    for (const card of node.querySelectorAll(".ytc-card.is-marked")) card.classList.remove("is-marked");
    const card = [...grid.querySelectorAll<HTMLElement>(".ytc-card")].find((c) => c.dataset.comment === id);
    card?.classList.add("is-marked");
    card?.scrollIntoView?.({ block: "nearest" });
    return !!card;
  }

  return { node, pills, draw, mark };
}
