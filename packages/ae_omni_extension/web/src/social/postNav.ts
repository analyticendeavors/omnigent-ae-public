// Previous and next for the open post (2026-12-21): over the late posts while it is late, else over the planned posts
// in the calendar's order; from a posted or skipped post, to the nearest planned one. Always for the channel chosen
// in the list.

import type { SocialSlot, SocialView } from "../api";
import { zonedParts } from "../socialWords";
import { type Filter, matchesChannel } from "./model";
import { longDue } from "./postSteps";

export interface PostNav {
  /** "2 of 3 late", or the post's day. */
  label: string;
  prev: string | null;
  next: string | null;
}

/** The calendar's own order: by time, and posts due together stay as the server sent them. */
const byDue = (a: SocialSlot, b: SocialSlot): number => Date.parse(a.due) - Date.parse(b.due);
const isLatePost = (slot: SocialSlot, now: number): boolean => slot.state === "planned" && Date.parse(slot.due) < now;
const ofChannel = (view: SocialView, filter: Filter): SocialSlot[] =>
  view.slots.filter((slot) => matchesChannel({ channel: slot.channel }, filter)).sort(byDue);

export function postNav(view: SocialView | null, filter: Filter, slotId: string, now: number): PostNav {
  const all = view ? ofChannel(view, filter) : [];
  const slot = view?.slots.find((s) => s.id === slotId);
  if (!view || !slot) return { label: "Post", prev: null, next: null };
  const late = isLatePost(slot, now);
  const list = all.filter((s) => s.id === slotId || (late ? isLatePost(s, now) : s.state === "planned"));
  const at = list.findIndex((s) => s.id === slotId);
  const label = late && at >= 0 ? `${at + 1} of ${list.length} late` : longDue(slot.due, view.rules.tz);
  return { label, prev: at > 0 ? list[at - 1].id : null, next: at >= 0 ? (list[at + 1]?.id ?? null) : null };
}

/** The post to open once *slotId* is posted, late or due today: the one after it, else the oldest; null when none is left. */
export function nextLate(view: SocialView | null, filter: Filter, slotId: string, now: number): string | null {
  if (!view) return null;
  const due = Date.parse(view.slots.find((s) => s.id === slotId)?.due ?? "");
  const day = (ms: number) => zonedParts(ms, view.rules.tz).day;
  const today = day(now);
  const waits = ofChannel(view, filter).filter((s) => s.id !== slotId && (isLatePost(s, now) || (s.state === "planned" && day(Date.parse(s.due)) === today)));
  return (waits.find((s) => Date.parse(s.due) >= due) ?? waits[0])?.id ?? null;
}
