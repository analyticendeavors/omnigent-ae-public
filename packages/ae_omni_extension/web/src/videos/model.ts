// The Videos place and the blog post approval (2026-12-31): one row per video from `/v1/ae/videos`, what each row
// says, the left list's heading, and the words and times of one post. Pure functions, no DOM.
//
// Every time shown or typed here is Pacific, whatever clock the device has: the website goes out on Pacific time.

import type { Filter, RailGroup, RailItem } from "../social/model";
import { zonedParts } from "../socialWords";

export const PACIFIC = "America/Los_Angeles";
/** The farthest day the server takes. */
export const WHEN_DAYS = 400;
/** What a post says when nobody is named. */
export const NOBODY = "Analytic Endeavors";

export type PictureKind = "thumb" | "wide" | "phone";
export interface Picture {
  sha256: string;
  bytes: number;
  w: number;
  h: number;
}
/** "video": with the video. "now": as soon as the page is ready. Else an ISO time. */
export type When = "video" | "now" | string;
export interface Answer {
  id: string;
  answer: "publish" | "skip";
  credits: string[];
  ai_voice: boolean;
  when: When;
  by: string;
  by_name: string;
  at: string;
  state: "queued" | "sent" | "done" | "failed";
  note?: string | null;
  run_url?: string | null;
}
export interface VideoRow {
  slug: string;
  video: string;
  channel: string;
  title: string;
  kind: "video" | "livestream";
  status: "draft" | "live" | "skipped";
  date: string;
  publish_at: string | null;
  credits: string[];
  ai_voice: boolean;
  approvable: boolean;
  hold: null | "no_picture" | string;
  page_url: string | null;
  pictures: Partial<Record<PictureKind, Picture>>;
  rev: number;
  answer: Answer | null;
  waiting: boolean;
}
export interface VideosList {
  read_at?: string | null;
  stale?: boolean;
  /** The full names a post may credit: private, so the server holds them (AE_VIDEOS_CREDITS). */
  people?: string[];
  videos: VideoRow[];
}

/** Who can be picked: the server's names, else every name the rows already credit. */
export const peopleOf = (list: VideosList): string[] => (list.people?.length ? list.people : [...new Set(list.videos.flatMap((row) => row.credits))].sort());
export interface AnswerBody {
  rev: number;
  answer: "publish" | "skip";
  credits: string[];
  ai_voice: boolean;
  when: When;
  confirm?: true;
}

/** The list in an answer, or null while the card is off. */
export function listOf(body: unknown): VideosList | null {
  const list = body as (VideosList & { off?: unknown }) | null;
  return list && list.off !== true && Array.isArray(list.videos) ? list : null;
}

/** The current row that a 409 carries under `state`. */
export function conflictRow(body: unknown): VideoRow | null {
  const state = (body as { state?: unknown } | null)?.state;
  return state && typeof state === "object" && "slug" in state && "rev" in state ? (state as VideoRow) : null;
}

/** *row* in the place of the one it replaces, never of a newer one. */
export const withRow = (list: VideosList, row: VideoRow): VideosList => ({ ...list, videos: list.videos.map((one) => (one.slug === row.slug && row.rev >= one.rev ? row : one)) });

export const ofChannel = (rows: VideoRow[], filter: Filter): VideoRow[] => rows.filter((row) => filter === "all" || row.channel === filter);

// ── times ────────────────────────────────────────────────────────────────────

const hourOf = (time: string): string => time.replace(":00", "");
/** "Tue Jan 19, 6 AM"; with "PDT" for the first of the two hours that read the same in November. */
export function dayTime(ms: number): string {
  const at = zonedParts(ms, PACIFIC);
  return `${at.weekday} ${at.date}, ${hourOf(at.time)}${pacificInput(ms) === pacificInput(ms + 3_600_000) ? " PDT" : ""}`;
}

/** "Jan 19": the day it goes out, else its own date. */
export function dayOf(row: VideoRow): string {
  const ms = outAt(row);
  return zonedParts(ms ?? Date.parse(`${row.date}T20:00:00Z`), PACIFIC).date;
}

/** "2027-01-19T06:00" in Pacific time, for the date and time field. */
export function pacificInput(ms: number): string {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: PACIFIC, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }).formatToParts(ms);
  const of = (type: string) => parts.find((part) => part.type === type)?.value ?? "";
  return `${of("year")}-${of("month")}-${of("day")}T${of("hour")}:${of("minute")}`;
}

/** The time a Pacific wall clock reads *value*; null for no time, or for the hour that spring skips.
 *  Of the hour that comes twice in November, the first. */
export function pacificMs(value: string): number | null {
  const wall = Date.parse(`${value}:00Z`);
  if (!/^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(value) || Number.isNaN(wall)) return null;
  let ms = wall;
  // Twice: the first guess can stand on the other side of a clock change.
  for (let i = 0; i < 2; i++) ms = wall - (Date.parse(`${pacificInput(ms)}:00Z`) - ms);
  return pacificInput(ms) === value ? ms : null;
}

const timeOf = (iso: string | null | undefined): number | null => {
  const ms = iso ? Date.parse(iso) : Number.NaN;
  return Number.isNaN(ms) ? null : ms;
};

/** When the page goes out: the answer's own time while the website has not said, else the row's. */
export function outAt(row: VideoRow): number | null {
  const answer = row.answer;
  if (row.status === "draft" && answer?.answer === "publish" && answer.state !== "failed" && answer.when !== "video") return timeOf(answer.when === "now" ? answer.at : answer.when);
  return timeOf(row.publish_at);
}

// ── one row ──────────────────────────────────────────────────────────────────

export type Tone = "due" | "ok" | "late" | "muted";
export interface RowWords {
  word: string;
  tone: Tone;
  /** The blog post square; no colour (grey) when there is nothing to do or say. */
  square: "due" | "ok" | "late" | null;
}

export function rowWords(row: VideoRow, now: number): RowWords {
  const answer = row.answer;
  // Still on its way to the readers, whatever the website's list says already.
  if (answer?.state === "queued" || answer?.state === "sent") return { word: "Sending", tone: "muted", square: answer.answer === "skip" ? null : "ok" };
  if (row.status === "skipped") return { word: "Skipped", tone: "muted", square: null };
  if (row.status === "draft") {
    if (answer?.state === "failed") return { word: "Failed", tone: "late", square: "late" };
    if (answer?.answer === "skip") return { word: "Skipped", tone: "muted", square: null };
    if (!answer) {
      if (row.waiting) return { word: "Approve post", tone: "due", square: "due" };
      return row.hold ? { word: "No picture yet", tone: "muted", square: "due" } : { word: "Draft", tone: "muted", square: null };
    }
  }
  const out = outAt(row) ?? Date.parse(`${row.date}T08:00:00Z`);
  return { word: out > now ? "Ready" : "Out", tone: "ok", square: "ok" };
}

/** A row that waits, was answered or is on hold has something to show. */
export const canOpen = (row: VideoRow): boolean => row.waiting || !!row.answer || (row.status === "draft" && !!row.hold);

// ── the left list's heading ──────────────────────────────────────────────────

const channelOf = (row: VideoRow): "ae" | "hc" | null => (row.channel === "ae" || row.channel === "hc" ? row.channel : null);
export const videoItemId = (slug: string): string => `video:${slug}`;

/** The heading and its waiting posts; null while there is nothing to say (never read, or the card is off). *need*: how
 *  many videos need you by the video checks (checks.ts needSaid); null without them, and the waiting posts are the count. */
export function videosGroup(list: VideosList | null, failed: boolean, filter: Filter, max: number, heldWords: string, need: { count: number; words: string; sure: boolean } | null = null): RailGroup | null {
  if (!list) return failed ? { place: "videos", status: "not read", tone: "late", items: [], more: 0, error: "The videos could not be read." } : null;
  const rows = ofChannel(list.videos, filter);
  const waiting = rows.filter((row) => row.waiting);
  const held = rows.filter((row) => row.status === "draft" && row.hold && !row.answer).length;
  const items = waiting.map<RailItem>((row) => {
    const bad = row.answer?.state === "failed";
    return {
      id: videoItemId(row.slug),
      ref: { type: "video", slug: row.slug },
      channel: channelOf(row),
      title: row.title,
      when: dayOf(row),
      tone: bad ? "late" : "due",
      full: `Blog post to approve, ${dayOf(row)}${bad ? ", the last try failed" : ""}: ${row.title}`,
    };
  });
  const late = items.some((item) => item.tone === "late");
  const words = need
    ? { status: need.words, tone: need.count ? (late ? ("late" as const) : ("due" as const)) : need.sure ? ("ok" as const) : ("muted" as const) }
    : waiting.length
    ? { status: `${waiting.length} ${waiting.length === 1 ? "needs" : "need"} you`, tone: late ? ("late" as const) : ("due" as const) }
    : held
      ? { status: `${held} on hold`, tone: "muted" as const, title: "No picture of the page yet; it is tried again every hour" }
      : { status: "all approved", tone: "ok" as const };
  return { place: "videos", items: items.slice(0, max), more: Math.max(0, items.length - max), ...words, error: failed ? heldWords : null, held: failed || undefined };
}

// ── one post's choices ───────────────────────────────────────────────────────

export interface Choice {
  credits: string[];
  ai: boolean;
  when: "video" | "now" | "at";
  /** The date and time field, Pacific. */
  at: string;
}

/** Where the choices start: a failed answer's own (its picked time only while that is still to come), else what the row was drafted with. */
export function choiceOf(row: VideoRow, now: number): Choice {
  const last = row.answer?.answer === "publish" ? row.answer : null;
  const from = last ?? row;
  const picked = last && last.when !== "video" && last.when !== "now" ? timeOf(last.when) : null;
  const set = picked !== null && picked > now ? picked : null;
  const next = timeOf(row.publish_at);
  // With no time of its own yet: tomorrow at the same clock.
  const start = set ?? (next && next > now ? next : now + 86_400_000);
  return { credits: from.ai_voice ? [] : [...from.credits], ai: from.ai_voice, when: set !== null ? "at" : last?.when === "now" ? "now" : "video", at: pacificInput(start) };
}

/** Both people can be on; AI voice turns both off, and a name turns it off. */
export function toggleCredit(choice: Choice, who: string | "ai", people: string[]): Choice {
  if (who === "ai") return { ...choice, ai: !choice.ai, credits: [] };
  const on = choice.credits.includes(who);
  // Always in one order, whichever was pressed first.
  return { ...choice, ai: false, credits: people.filter((name) => (name === who ? !on : choice.credits.includes(name))) };
}

/** Why the picked time cannot be sent, or null. */
export function whenProblem(choice: Choice, now: number): string | null {
  if (choice.when !== "at") return null;
  const ms = pacificMs(choice.at);
  if (ms === null) return "Pick a date and a time.";
  if (ms <= now) return "Pick a time that is still to come.";
  return ms - now > WHEN_DAYS * 86_400_000 ? `Pick a day within ${WHEN_DAYS} days.` : null;
}

export const whenBody = (choice: Choice): When => (choice.when === "at" ? new Date(pacificMs(choice.at) ?? Number.NaN).toISOString() : choice.when);

/** "With the video, " and "Tue Jan 19, 6 AM" (which the page sets in bold). */
export function whenWords(when: When, row: VideoRow, now: number): { lead: string; time: string } {
  if (when === "now") return { lead: "Now, as soon as the page is ready", time: "" };
  if (when !== "video") return { lead: "On its own day, ", time: dayTime(Date.parse(when)) };
  const ms = timeOf(row.publish_at);
  if (ms === null) return { lead: "With the video", time: "" };
  return ms > now ? { lead: "With the video, ", time: dayTime(ms) } : { lead: "At once, the video is public already", time: "" };
}

export function choiceWhen(choice: Choice, row: VideoRow, now: number): { lead: string; time: string } {
  if (choice.when !== "at") return whenWords(choice.when, row, now);
  const ms = pacificMs(choice.at);
  return ms === null ? { lead: "On its own day", time: "" } : whenWords(new Date(ms).toISOString(), row, now);
}

/** The button names the day, and promises nothing for a time that it would refuse. */
export function approveLabel(choice: Choice, row: VideoRow, now: number): string {
  if (whenProblem(choice, now)) return "Approve";
  const ms = choice.when === "at" ? pacificMs(choice.at) : choice.when === "video" ? timeOf(row.publish_at) : now;
  if (ms === null) return "Approve";
  return ms > now ? `Approve for ${zonedParts(ms, PACIFIC).date}` : "Approve to go out now";
}

export const madeBy = (credits: string[], ai: boolean): string => (ai ? `AI voice, ${NOBODY}` : credits.length ? credits.join(" and ") : NOBODY);

/** "Steve approved it" */
export const whoAnswered = (answer: Answer): string => `${answer.by_name} ${answer.answer === "skip" ? "skipped" : "approved"} it`;
export const STATE_WORDS: Record<Answer["state"], string> = { queued: "Sending to the website", sent: "Sending to the website", done: "Done", failed: "Failed" };

// ── links ────────────────────────────────────────────────────────────────────

const PAGE_HOSTS = ["analyticendeavors.github.io", "analyticendeavors.com"];
export function pageUrl(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  try {
    const url = new URL(raw);
    return url.protocol === "https:" && !url.username && !url.port && PAGE_HOSTS.includes(url.hostname) ? url.href : null;
  } catch {
    return null;
  }
}
export const runUrl = (raw: unknown): string | null => (typeof raw === "string" && /^https:\/\/github\.com\/analyticendeavors\/website_content\/actions\/runs\/\d{1,20}$/.test(raw) ? raw : null);

/** The page picture for this width, or the nearest thing there is. */
export function pagePicture(row: VideoRow, narrow: boolean): PictureKind | null {
  const order: PictureKind[] = narrow ? ["phone", "wide", "thumb"] : ["wide", "phone", "thumb"];
  return order.find((kind) => row.pictures?.[kind]) ?? null;
}
