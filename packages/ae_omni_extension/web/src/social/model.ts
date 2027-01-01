// What the Social tab shows (2026-12-19; the left list since 2026-12-21), from the answers the Social card,
// the Livestream schedule and the Shorts card already read (socialSummary.ts keeps them): the calendar's
// items, and the left list's five headings with a status and their open items. Pure functions, no DOM.
//
// Text is never trusted to fit: the view cuts every line and puts the full text in `full` for the tooltip.

import type { SocialComments, SocialSlot, SocialView } from "../api";
import { addDays, type DayKey, dayKeyOf, mondayOf } from "../calendar";
import { isOff as streamsOff, type LivestreamsAnswer, shownGuest, type Slot, type TaskId } from "../livestreams/model";
import { isOff as shortsOff, type ShortsAnswer, type Tracker } from "../shorts/model";
import { toReply } from "../socialComments";
import { DAY, HELD_WORDS, overdueCount, slotTitle, zonedParts } from "../socialWords";
import { videosGroup, type VideosList } from "../videos/model";

export type Channel = "ae" | "hc";
export type Tone = "late" | "due" | "ok" | "muted" | "short" | "public" | "plain";

/** What a calendar chip opens. */
export type ItemRef =
  | { type: "post"; slotId: string }
  | { type: "stream"; key: string }
  | { type: "episode"; id: string };

export interface CalItem {
  id: string;
  ref: ItemRef;
  channel: Channel | null;
  day: DayKey;
  /** Sort key within a day (ms; streams without a time sort first). */
  at: number;
  /** Its kind, for the chip's colour class. */
  kind: "post" | "community" | "stream" | "short" | "public";
  /** A time or a state word ("6:00", "3 open", "book", "skipped"): the phone agenda's right side. */
  state: string;
  tone: Tone;
  /** The chip's one line. */
  title: string;
  /** Everything the chip says, for the tooltip and the accessible name. */
  full: string;
  done: boolean;
}

/** One Shorts review stream (`GET /v1/ae/shorts-review`, summary()). */
export interface ReviewRow {
  video: string;
  channel: string;
  title: string;
  made_at: string;
  clips: number;
  approved: number;
  state: "reviewing" | "queued" | "publishing" | "published" | "refused" | "failed" | string;
  last_reply: string | null;
  note: string | null;
}

export interface Sources {
  view: SocialView | null;
  streams: LivestreamsAnswer | null;
  shorts: ShortsAnswer | Tracker | null;
  reviews: ReviewRow[] | null;
}

export const TASK_WORDS: Record<TaskId, string> = {
  "content-request": "Content request",
  content: "Content in",
  test: "Equipment test",
  event: "YouTube event",
  host: "Pick host",
  "promo-reid": "Reid's post",
  "promo-steve": "Steve's post",
  "paid-promotion": "Paid promotion",
};

const TZ_FALLBACK = "America/Los_Angeles";
export const tzOf = (s: Sources): string => s.view?.rules.tz ?? TZ_FALLBACK;

/** "6:00" from "6:00 AM": the chip has room for the clock only. */
const clock = (ms: number, tz: string): string => zonedParts(ms, tz).time.replace(/\s?[AP]M$/i, "");

const streamList = (s: Sources): Slot[] => (s.streams && !streamsOff(s.streams) ? (s.streams.slots ?? []) : []);
const tracker = (s: Sources): Tracker | null => (s.shorts && !shortsOff(s.shorts as ShortsAnswer) ? (s.shorts as Tracker) : null);

const isChannel = (value: unknown): value is Channel => value === "ae" || value === "hc";

/** What a post is called on a calendar chip: the lead words would leave no room for the rest. */
export const chipTitle = (slot: SocialSlot): string => (slot.title || slotTitle(slot)).replace(/^(Short|Your post):\s*/, "");

export function postItem(slot: SocialSlot, now: number, tz: string): CalItem {
  const ms = Date.parse(slot.due);
  const late = slot.state === "planned" && ms < now;
  const state = slot.state === "posted" ? "posted" : slot.state === "skipped" ? "skipped" : late ? "late" : clock(ms, tz);
  const label = slot.platform === "yt_community" ? "Community post" : "LinkedIn post";
  return {
    id: `post:${slot.id}`,
    ref: { type: "post", slotId: slot.id },
    channel: isChannel(slot.channel) ? slot.channel : null,
    day: dayKeyOf(ms, tz),
    at: ms,
    kind: slot.platform === "yt_community" ? "community" : "post",
    state,
    tone: late ? "late" : slot.state === "planned" ? "plain" : "muted",
    title: chipTitle(slot),
    full: `${label}, ${state}: ${slotTitle(slot)}`,
    done: slot.state !== "planned",
  };
}

/** A stream's words: the state on the right, the guest (as the schedule holds them, for the hover) or the gap underneath. */
export function streamWords(slot: Slot): { state: string; tone: Tone; title: string } {
  const guest = shownGuest(slot).full;
  const open = slot.open?.length ?? 0;
  const late = slot.steps?.some((step) => step.status === "late");
  const when = slot.start ? `, ${slot.start.replace(/\s?[AP]M$/i, "")}` : "";
  switch (slot.state) {
    case "no_guest":
      return { state: "book", tone: slot.days >= 0 ? "late" : "muted", title: "No guest booked" };
    case "placeholder":
      return { state: "book", tone: slot.days >= 0 ? "due" : "muted", title: guest };
    case "skipped":
      return { state: "skipped", tone: "muted", title: slot.guest ? guest : (slot.title ?? guest) };
    case "done":
      return { state: "done", tone: "muted", title: `${guest}${when}` };
    default:
      return open
        ? { state: `${open} open`, tone: late ? "late" : "due", title: `${guest}${when}` }
        : { state: slot.state === "wrapup" ? "wrap-up" : "on track", tone: "ok", title: `${guest}${when}` };
  }
}

export function streamItem(slot: Slot): CalItem {
  const words = streamWords(slot);
  const guest = shownGuest(slot).text;
  return {
    id: `stream:${slot.key}`,
    ref: { type: "stream", key: slot.key },
    channel: slot.channel,
    day: slot.date,
    at: Date.parse(`${slot.date}T12:00:00Z`) - 1,
    kind: "stream",
    state: words.state,
    tone: words.tone,
    title: slot.state !== "no_guest" && slot.state !== "placeholder" && (words.tone === "late" || words.tone === "due") ? `${guest}, ${words.state}` : guest,
    full: `Stream ${slot.channel.toUpperCase()}, ${words.state}: ${words.title}`,
    done: words.tone === "muted",
  };
}

/** Shorts going out, and episodes going public with Shorts still to link. */
export function shortsItems(t: Tracker, tz: string): CalItem[] {
  const out: CalItem[] = [];
  for (const episode of t.episodes ?? []) {
    const channel = isChannel(episode.channel) ? episode.channel : null;
    const toLink = (episode.shorts ?? []).filter((short) => short.status !== "linked" && short.status !== "not_linkable").length;
    if (episode.publish_at && !episode.public && toLink) {
      const ms = Date.parse(episode.publish_at);
      const title = episode.title ?? "Episode";
      out.push({
        id: `episode:${episode.id}`,
        ref: { type: "episode", id: episode.id },
        channel,
        day: dayKeyOf(ms, tz),
        at: ms,
        kind: "public",
        state: `link ${toLink}`,
        tone: "public",
        title,
        full: `Goes public, ${toLink} Shorts to link: ${title}`,
        done: false,
      });
    }
    for (const short of episode.shorts ?? []) {
      if (!short.publish_at || short.privacy === "public") continue;
      const ms = Date.parse(short.publish_at);
      const title = short.title ?? short.id;
      out.push({
        id: `short:${short.id}`,
        ref: { type: "episode", id: episode.id },
        channel,
        day: dayKeyOf(ms, tz),
        at: ms,
        kind: "short",
        state: clock(ms, tz),
        tone: "short",
        title,
        full: `Short, ${clock(ms, tz)}: ${title}`,
        done: false,
      });
    }
  }
  return out;
}

export function calendarItems(s: Sources, now: number): CalItem[] {
  const tz = tzOf(s);
  const items = [
    ...(s.view?.slots ?? []).map((slot) => postItem(slot, now, tz)),
    ...streamList(s).map(streamItem),
    ...(tracker(s) ? shortsItems(tracker(s) as Tracker, tz) : []),
  ];
  return items.sort((a, b) => a.at - b.at);
}

/** How far ahead a stream with no guest, or with open work, is listed. */
export const RAIL_DAYS = 21;

const weekdayOf = (key: DayKey): string => new Date(`${key}T12:00:00Z`).toLocaleDateString("en-US", { weekday: "short", timeZone: "UTC" });
export const dateOf = (key: DayKey): string => new Date(`${key}T12:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });

/** The places the left list opens in the stage. */
export type Place = "posts" | "videos" | "streams" | "shorts" | "comments" | "stats" | "settings";
export type Filter = "all" | Channel;

/** Items a heading shows before "and n more". */
export const RAIL_MAX = 5;

export interface RailItem {
  id: string;
  ref: PlaceItem;
  channel: Channel | null;
  title: string;
  /** The word on the right ("Sun", "6 AM", "no guest", "link"). */
  when: string;
  tone: "late" | "due";
  full: string;
}

/** What an item opens: a calendar item, a Shorts review (by its stream's video), a comment, a video's blog post
 *  (*from*: over that open video) or a video's checks. */
export type PlaceItem = ItemRef | { type: "review"; video: string } | { type: "comment"; id: string } | { type: "video"; slug: string; from?: string } | { type: "check"; video: string; title: string };

export interface RailGroup {
  place: Exclude<Place, "settings">;
  status: string;
  tone: "late" | "due" | "ok" | "muted";
  /** The status in full, for the tooltip. */
  title?: string;
  items: RailItem[];
  /** Open items past the ones listed. */
  more: number;
  /** What could not be read; the heading then offers Retry. */
  error: string | null;
  /** The read failed, but the last answer is still here: its rows and status stay. */
  held?: boolean;
}

export interface RailSources extends Sources {
  comments: SocialComments | null;
  /** The videos (videos/model.ts); not given or null, the list has no such heading. */
  videos?: VideosList | null;
  videosFailed?: boolean;
  /** How many videos need you by the video checks; null without them. */
  videosNeed?: { count: number; words: string; sure: boolean } | null;
  errors: { social: unknown; streams: unknown; shorts: unknown; comments: unknown };
}

const hour = (ms: number, tz: string): string => zonedParts(ms, tz).time.replace(":00", "");
/** Late first, then due; the order inside each stays. */
const lateFirst = (items: RailItem[]): RailItem[] => [...items.filter((i) => i.tone === "late"), ...items.filter((i) => i.tone !== "late")];

function group(place: RailGroup["place"], all: RailItem[], total: number, words: Pick<RailGroup, "status" | "tone" | "title">, error: string | null = null, held = false): RailGroup {
  // A Shorts review opens from its own line only, so none is ever left out; the cap counts the other items.
  let others = 0;
  const items = lateFirst(all).filter((item) => item.ref.type === "review" || ++others <= RAIL_MAX);
  const failed = error ? (held ? { error: HELD_WORDS, held } : { error, status: "not read", tone: "late" as const }) : { error };
  return { place, items, more: Math.max(total, all.length) - items.length, ...words, ...failed };
}
const READING = { status: "reading", tone: "muted" } as const;

function postsGroup(s: RailSources, now: number, filter: Filter): RailGroup {
  const error = s.errors.social ? "The posts could not be read." : null;
  if (!s.view) return group("posts", [], 0, READING, error);
  const tz = tzOf(s);
  const items: RailItem[] = [];
  const open = s.view.slots.filter((slot) => slot.state === "planned" && (filter === "all" || !isChannel(slot.channel) || slot.channel === filter));
  for (const slot of open.sort((a, b) => Date.parse(a.due) - Date.parse(b.due))) {
    const ms = Date.parse(slot.due);
    const late = ms < now;
    const at = zonedParts(ms, tz);
    const today = at.day === zonedParts(now, tz).day;
    if (!late && !today) continue;
    const when = today ? hour(ms, tz) : now - ms < 6 * DAY ? at.weekday : at.date;
    const title = chipTitle(slot);
    items.push({
      id: `post:${slot.id}`,
      ref: { type: "post", slotId: slot.id },
      channel: isChannel(slot.channel) ? slot.channel : null,
      title,
      when,
      tone: late ? "late" : "due",
      full: `${slotTitle(slot)}, ${late ? "late since" : "due today"} ${when}`,
    });
  }
  const late = overdueCount(s.view, now, filter);
  const today = items.filter((i) => i.tone === "due").length;
  return group(
    "posts",
    items,
    late + today,
    late ? { status: `${late} late`, tone: "late" } : today ? { status: `${today} today`, tone: "due" } : { status: "none late", tone: "ok" },
    error,
    true,
  );
}

function streamsGroup(s: RailSources, filter: Filter): RailGroup {
  const error = s.errors.streams ? "The livestream schedule could not be read." : null;
  if (!s.streams) return group("streams", [], 0, READING, error);
  if (streamsOff(s.streams)) return group("streams", [], 0, { status: "off", tone: "muted" }, error, true);
  const items: RailItem[] = [];
  const coming = streamList(s).filter((slot) => slot.days >= 0 && (filter === "all" || slot.channel === filter));
  for (const slot of coming) {
    if (slot.days > RAIL_DAYS) continue;
    const open = slot.open?.length ?? 0;
    const empty = slot.state === "no_guest" || slot.state === "placeholder";
    if (!empty && !(slot.state === "booked" && open)) continue;
    const words = streamWords(slot);
    const title = empty ? dateOf(slot.date) : `${dateOf(slot.date)}, ${shownGuest(slot).text}`;
    const when = empty ? "no guest" : `${open} open`;
    const tasks = empty ? words.title : (slot.open ?? []).map((task) => TASK_WORDS[task] ?? task).join(", ");
    items.push({
      id: `stream:${slot.key}`,
      ref: { type: "stream", key: slot.key },
      channel: slot.channel,
      title,
      when,
      tone: words.tone === "late" ? "late" : "due",
      full: `Stream ${empty ? title : `${dateOf(slot.date)}, ${shownGuest(slot).full}`}, ${when}: ${tasks}`,
    });
  }
  const next = coming.find((slot) => slot.state !== "skipped" && slot.state !== "done");
  const words: Pick<RailGroup, "status" | "tone"> = items.length
    ? { status: `${items.length} ${items.length === 1 ? "needs" : "need"} you`, tone: items.some((i) => i.tone === "late") ? "late" : "due" }
    : next
      ? { status: `next ${dateOf(next.date)}`, tone: "ok" }
      : { status: "none planned", tone: "muted" };
  return group("streams", items, items.length, words, error, true);
}

function shortsGroup(s: RailSources, filter: Filter): RailGroup {
  const error = s.errors.shorts ? "The Shorts tracker could not be read." : null;
  const items: RailItem[] = [];
  for (const row of s.reviews ?? []) {
    if (row.state === "published" || row.state === "publishing" || row.state === "queued") continue;
    const left = row.clips - row.approved;
    if (row.state === "reviewing" && left <= 0) continue;
    if (filter !== "all" && isChannel(row.channel) && row.channel !== filter) continue;
    const refused = row.state === "refused" || row.state === "failed";
    const when = row.state === "failed" ? "failed" : refused ? "refused" : `review ${left}`;
    items.push({
      id: `review:${row.video}`,
      ref: { type: "review", video: row.video },
      channel: isChannel(row.channel) ? row.channel : null,
      title: row.title,
      when,
      tone: refused ? "late" : "due",
      full: [`Shorts review, ${when}: ${row.title}.`, `${row.approved} of ${row.clips} approved.`, (refused ? row.last_reply : null) ?? row.note].filter(Boolean).join(" "),
    });
  }
  const reviews = items.length;
  const t = tracker(s);
  let waiting = 0;
  for (const episode of t?.episodes ?? []) {
    if (filter !== "all" && isChannel(episode.channel) && episode.channel !== filter) continue;
    for (const short of episode.shorts ?? []) {
      if (short.status === "waiting") waiting++;
      if (short.status !== "ready") continue;
      const title = short.title ?? short.id;
      items.push({ id: `link:${short.id}`, ref: { type: "episode", id: episode.id }, channel: isChannel(episode.channel) ? episode.channel : null, title, when: "link", tone: "due", full: `Short ready to link to its episode: ${title}` });
    }
  }
  // The tracker's own count covers episodes cut from a long answer; it has no count per channel.
  const ready = Math.max(items.length - reviews, filter === "all" ? (t?.counts?.ready ?? 0) : 0);
  if (filter === "all") waiting = Math.max(waiting, t?.counts?.waiting ?? 0);
  const total = reviews + ready;
  const words: Pick<RailGroup, "status" | "tone" | "title"> = reviews
    ? { status: `${total} ${total === 1 ? "needs" : "need"} you`, tone: items.some((i) => i.tone === "late") ? "late" : "due" }
    : ready
      ? { status: `${ready} ready`, tone: "due" }
      : !s.shorts
        ? READING
        : shortsOff(s.shorts as ShortsAnswer)
          ? { status: "off", tone: "muted" }
          : waiting
            ? { status: `${waiting} waiting`, tone: "muted", title: "Their episodes are not public yet, so there is nothing to link" }
            : { status: "all linked", tone: "ok" };
  return group("shorts", items, total, words, error, !!s.shorts);
}

function commentsGroup(s: RailSources, filter: Filter): RailGroup {
  const error = s.errors.comments ? "The comments could not be read." : null;
  if (!s.comments) return group("comments", [], 0, READING, error);
  // Comments hides noise (timestamps, emoji, spam), so the list neither lists nor counts it.
  const waiting = s.comments.items.filter((c) => c.state === "open" || c.state === "error");
  const items: RailItem[] = waiting
    .filter((c) => c.kind !== "noise" && (filter === "all" || c.channel === filter))
    .map((c) => ({
      id: `comment:${c.id}`,
      ref: { type: "comment", id: c.id },
      channel: c.channel,
      title: c.text,
      when: c.state === "error" ? "failed" : "reply",
      tone: c.state === "error" ? "late" : "due",
      full: `${c.author} on ${c.video_title}: ${c.text}`,
    }));
  const out = s.comments.items.filter((c) => c.state === "queued" || c.state === "sending");
  // The server's counts cover comments cut from a long answer; its noise count includes noise being answered.
  const noise = Math.max((s.comments.counts.noise ?? 0) - out.filter((c) => c.kind === "noise").length, waiting.filter((c) => c.kind === "noise").length);
  const total = filter === "all" ? Math.max(toReply(s.comments) - noise, items.length) : items.length;
  const sending = out.filter((c) => filter === "all" || c.channel === filter).length;
  return group(
    "comments",
    items,
    total,
    total ? { status: `${total} to reply`, tone: "due" } : sending ? { status: `${sending} sending`, tone: "muted" } : { status: "all answered", tone: "ok" },
    error,
    true,
  );
}

function statsGroup(s: RailSources): RailGroup {
  // The same read as the Posts, whose heading says when it failed.
  if (!s.view) return group("stats", [], 0, s.errors.social ? { status: "not read", tone: "muted" } : READING);
  const { on_time_pct: pct, unposted_total: unposted } = s.view.score;
  const onTime = pct === null ? "no posts yet" : `on time ${pct}%`;
  return group("stats", [], 0, unposted ? { status: `${unposted} to post late`, tone: "due", title: `${unposted} went public with no post; ${onTime}` } : { status: onTime, tone: "muted" });
}

/** The left list's headings, each with one status and its open items; Videos only once its card is on. */
export const railGroups = (s: RailSources, now: number, filter: Filter): RailGroup[] => [
  postsGroup(s, now, filter),
  ...[videosGroup(s.videos ?? null, !!s.videosFailed, filter, RAIL_MAX, HELD_WORDS, s.videosNeed ?? null)].filter((group) => group !== null),
  streamsGroup(s, filter),
  shortsGroup(s, filter),
  commentsGroup(s, filter),
  statsGroup(s),
];

export interface Gap {
  channel: Channel;
  /** "HC has nothing Dec 22 to 28" */
  text: string;
  title: string;
}

/** The channels with nothing public or scheduled in the days ahead (the server's own check). */
export function gapsAhead(s: Sources, today: DayKey, filter: Filter): Gap[] {
  const view = s.view;
  if (!view) return [];
  const from = dateOf(addDays(today, 1));
  const last = dateOf(addDays(today, view.rules.gap_days));
  const to = last.split(" ")[0] === from.split(" ")[0] ? last.split(" ")[1] : last;
  const span = view.rules.gap_days > 1 ? `${from} to ${to}` : from;
  return Object.entries(view.gaps).flatMap(([channel, gap]) =>
    gap.upload_gap && isChannel(channel) && (filter === "all" || channel === filter)
      ? [{ channel, text: `${channel.toUpperCase()} has nothing ${span}`, title: `The ${channel.toUpperCase()} YouTube channel has nothing public or scheduled in the next ${view.rules.gap_days} days` }]
      : [],
  );
}

export interface Week {
  start: DayKey;
  days: DayKey[];
}

/** The four weeks the grid shows, starting at the Monday of *from* (shifted by *offset* weeks). */
export function weeksFrom(today: DayKey, offset: number, count = 4): Week[] {
  const first = addDays(mondayOf(today), offset * 7);
  return Array.from({ length: count }, (_, w) => {
    const start = addDays(first, w * 7);
    return { start, days: Array.from({ length: 7 }, (_, d) => addDays(start, d)) };
  });
}

export const todayKey = (s: Sources, now: number): DayKey => dayKeyOf(now, tzOf(s));

/** "Dec 14 to Jan 10" */
export const rangeText = (weeks: Week[]): string => {
  const last = weeks[weeks.length - 1]?.days[6] ?? weeks[0]?.start ?? "";
  return `${dateOf(weeks[0]?.start ?? last)} to ${dateOf(last)}`;
};

export const dayNumber = (key: DayKey, first: boolean): string => (first || key.endsWith("-01") ? dateOf(key) : String(Number(key.slice(8, 10))));

export const agendaDay = (key: DayKey): string =>
  new Date(`${key}T12:00:00Z`).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" }).replace(",", "");

export const shortDay = (key: DayKey): string => `${weekdayOf(key)} ${dateOf(key)}`;

export const matchesChannel = (item: { channel: Channel | null }, filter: Filter): boolean =>
  filter === "all" || item.channel === null || item.channel === filter;
