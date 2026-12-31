// The rules behind the YouTube comment cards' ready replies, Send now and Quick thanks
// (2026-12-15), with no DOM in them: socialComments.ts and socialQuickThanks.ts draw from these.
//
// Why ready replies are kept as a set: the box writes up to three replies per comment and a read
// can bring new ones at any moment. A reply somebody has typed into is theirs, so it stays in the
// set (and stays the one shown) when the box's own replies around it change.

import type { SocialComment } from "./api";

/** The undo window after Send now; the server holds a send back this long (`hold_until`). */
export const UNDO_MS = 5_000;
/** The most replies one send-many or cancel-many call takes. */
export const BATCH_MAX = 100;

/** The ready replies of *item*. A server from before 2026-12-15 sends no `replies`: its options
 *  (a generic comment) or its one draft stand in. */
export function repliesOf(item: SocialComment): string[] {
  const list = item.replies ?? (item.options?.length ? item.options : [item.draft]);
  return list.filter((text): text is string => typeof text === "string" && text.trim() !== "");
}

export const videoUrl = (item: SocialComment): string => `https://www.youtube.com/watch?v=${encodeURIComponent(item.video)}`;

/** The comment itself on YouTube: the video's page with this comment on top. */
export const commentUrl = (item: SocialComment): string => `${videoUrl(item)}&lc=${encodeURIComponent(item.id)}`;

// The worker's own shape for a blank (ae-claude-skills, yt-comments worker.py).
const BLANK = /\[[^\]\n]{2,60}\]/g;

/** The blanks in *text*, such as "[link to the deck]": a fact the box did not have. */
export const blanksIn = (text: string): string[] => [...new Set(text.match(BLANK) ?? [])];

/** One reply in a set: its words now, and the box's words it started from (null: typed here). */
interface Slot {
  text: string;
  from: string | null;
}

export interface ReadySet {
  slots: Slot[];
  at: number;
  /** The server's list this set was built from, to notice new ones. */
  seen: string[];
  /** Every blank an offered reply has carried, so brackets typed here are never taken for one. */
  blanks: string[];
}

const same = (a: string[], b: string[]) => a.length === b.length && a.every((text, n) => text === b[n]);
const edited = (slot: Slot): boolean => (slot.from === null ? slot.text.trim() !== "" : slot.text !== slot.from);

export function newSet(replies: string[]): ReadySet {
  return { slots: replies.map((text) => ({ text, from: text })), at: 0, seen: replies, blanks: replies.flatMap(blanksIn) };
}

/** Bring *set* up to the server's *replies*. Edited replies stay, first; the one shown stays shown
 *  when it was edited, else the first new reply shows. True when the replies changed. */
export function updateSet(set: ReadySet, replies: string[]): boolean {
  if (same(set.seen, replies)) return false;
  const shown = set.slots[set.at];
  const kept = set.slots.filter(edited);
  const fresh = replies.filter((text) => !kept.some((slot) => slot.text === text)).map((text) => ({ text, from: text }));
  set.slots = [...kept, ...fresh];
  set.seen = replies;
  // The old ones too: an edited reply that stayed can still hold one.
  set.blanks = [...new Set([...set.blanks, ...replies.flatMap(blanksIn)])];
  set.at = shown && edited(shown) ? kept.indexOf(shown) : fresh.length ? kept.length : 0;
  return true;
}

export const shownText = (set: ReadySet): string => set.slots[set.at]?.text ?? "";
export const shownEdited = (set: ReadySet): boolean => !!set.slots[set.at] && edited(set.slots[set.at]!);

/** The offered blanks still in the reply shown: it cannot be sent before they are filled in. */
export const openBlanks = (set: ReadySet): string[] => {
  const found = blanksIn(shownText(set));
  return found.filter((blank) => set.blanks.includes(blank));
};

/** True when any reply in the set holds words typed here. */
export const hasEdits = (set: ReadySet): boolean => set.slots.some(edited);

/** Typing edits the reply shown. */
export function typeInto(set: ReadySet, text: string): void {
  const slot = set.slots[set.at];
  if (slot) slot.text = text;
  else {
    set.slots = [{ text, from: null }];
    set.at = 0;
  }
}

/** The next (or previous) reply, round again at either end. */
export function stepSet(set: ReadySet, by: 1 | -1): void {
  const n = set.slots.length;
  if (n > 1) set.at = (set.at + by + n) % n;
}

/** Put a taken-back reply in the box: the slot that holds it, else a slot of its own. */
export function putBack(set: ReadySet, text: string): void {
  const at = set.slots.findIndex((slot) => slot.text === text);
  if (at >= 0) {
    set.at = at;
    return;
  }
  if (!text.trim()) return;
  set.slots = [{ text, from: null }, ...set.slots];
  set.at = 0;
}

/** A line changed in Quick thanks, put in the comment's own box: it replaces the reply it started
 *  from (*was*), as typing on the card would, and is the one shown. */
export function writeLine(set: ReadySet, was: string, text: string): void {
  const at = set.slots.findIndex((slot) => slot.text === was);
  if (at < 0) {
    putBack(set, text);
    return;
  }
  set.at = at;
  if (text !== was) typeInto(set, text);
}

const plain = (text: string) => text.trim().toLowerCase().replace(/\s+/g, " ");

/** One line per comment for Quick thanks: each comment's shortest reply, with no line used twice
 *  while any other choice of lines would avoid it (a comment that holds the only copy of a line
 *  gets it, and the others move to their next one). */
export function pickLines(items: { id: string; replies: string[] }[]): Map<string, string> {
  const choices = new Map(items.map((item) => [item.id, [...item.replies].sort((a, b) => a.length - b.length)]));
  const owner = new Map<string, string>();
  const picked = new Map<string, string>();
  const claim = (id: string, tried: Set<string>): boolean => {
    for (const text of choices.get(id) ?? []) {
      const key = plain(text);
      if (tried.has(key)) continue;
      tried.add(key);
      const other = owner.get(key);
      if (other !== undefined && !claim(other, tried)) continue;
      owner.set(key, id);
      picked.set(id, text);
      return true;
    }
    return false;
  };
  for (const item of items) if (!claim(item.id, new Set())) picked.set(item.id, choices.get(item.id)?.[0] ?? "");
  return picked;
}

/** True when two of *lines* say the same thing. */
export const linesRepeat = (lines: string[]): boolean => new Set(lines.map(plain)).size < lines.length;

export function batches<T>(list: T[], size = BATCH_MAX): T[][] {
  const out: T[][] = [];
  for (let at = 0; at < list.length; at += size) out.push(list.slice(at, at + size));
  return out;
}

/** One undo window: when the server says it closes, and when its send began here, on the page's
 *  own clock (`performance.now()`), which no clock change moves. */
export interface Hold {
  until: string;
  start: number;
  /** Sent from this page: *start* is when the request left, and the server's 5 seconds can only
   *  begin later, so they count from there and this machine's clock has no say. */
  own?: boolean;
}

/** Milliseconds left to undo *hold*: 0 once it has closed. The server holds a send 5 seconds from
 *  when the request reached it, so 5 seconds from the moment the request left is never too late,
 *  whatever this machine's clock says. A send first seen in a read has no such moment, so the
 *  earlier of the two wins there: an Undo shown after the box may have taken the reply is a
 *  promise nobody can keep. */
export function undoLeft(hold: Hold, wall = Date.now(), page = performance.now()): number {
  const server = Date.parse(hold.until) - wall;
  if (Number.isNaN(server)) return 0;
  const counted = hold.start + UNDO_MS - page;
  return Math.max(0, hold.own ? counted : Math.min(server, counted));
}

/** "5 seconds", "1 second": *ms* of an undo window in words. */
export function secondsLeft(ms: number): string {
  const n = Math.max(1, Math.ceil(ms / 1000));
  return `${n} ${n === 1 ? "second" : "seconds"}`;
}
