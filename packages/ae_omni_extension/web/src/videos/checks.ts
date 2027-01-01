// The video checks (2026-12-31, the owner's votes 1B, 2A, 3D and 4B): what the server's answers under
// `/v1/ae/videos/checks` hold, and the words that a row, an open video, a job and the AE blog button show. Pure
// functions, no DOM. Text from YouTube is other people's: it is only ever set as text.

import type { Filter } from "../social/model";
import { CHANNEL_FULL_NAMES, zonedParts } from "../socialWords";
import { type Part, type PartDraft, draftSaid, failedWords, isPart } from "./drafts";
import { dayTime, PACIFIC, type Picture, rowWords, type VideoRow } from "./model";

export type State = "ok" | "open" | "later" | "none" | "unknown";
export const SQUARES = ["blog", "chapters", "captions", "comment", "studio"] as const;
export type Square = (typeof SQUARES)[number];
export const SQUARE_NAME: Record<Square, string> = { blog: "Blog post", chapters: "Chapters", captions: "Captions", comment: "First comment", studio: "Studio" };
export const STATE_NAME: Record<State, string> = { ok: "done", open: "open", later: "comes later", none: "not needed", unknown: "not known" };

export const TICKS = ["pinned", "thumbnail", "endscreen"] as const;
export type Tick = (typeof TICKS)[number];
export type CheckName = "lead" | "chapters" | "captions" | "comment" | "links" | "playlist";
export interface Check {
  /** "none": its draft was skipped. */
  state: "ok" | "open" | "unknown" | "later" | "none";
  note: string;
  n: number | null;
}
export interface CheckRow {
  video: string;
  channel: "ae" | "hc";
  title: string;
  public_at: string;
  squares: Record<Square, State>;
  open: number;
  blog_slug: string | null;
  blog_waits: boolean;
  /** One of the six checks is not known; only two of them have no square of their own. */
  unknown?: boolean;
}
export interface BlogAsk {
  id: string;
  state: "queued" | "sent" | "done" | "failed";
  at: string;
  note?: string | null;
  run_url?: string | null;
}
export interface CheckDetail extends CheckRow {
  /** "long": a recorded video. Only those get drafts. */
  kind?: "long" | "live";
  thumb?: Picture | null;
  checks: Record<CheckName, Check>;
  ticks?: Partial<Record<Tick, { at: string } | null>>;
  blog?: BlogAsk | null;
  drafts?: Partial<Record<Part, PartDraft | null>> | null;
  /** The channel could not be read lately: these rows are from then. */
  kept_from?: string | null;
}
export interface Job {
  id: string;
  label: string;
  effect: string;
  state: "ok" | "late" | "failed" | "unknown";
  last_ok: string | null;
  url: string | null;
}
type ByChannel<T> = Partial<Record<"ae" | "hc", T>>;
export interface ChecksList {
  read_at: string | null;
  stale: boolean;
  need: number;
  /** Per channel; an answer without it is counted from its rows. */
  need_by?: ByChannel<number>;
  held?: ByChannel<number | null>;
  /** Only the late and the failed ones. */
  jobs?: Job[];
  coming: CheckRow[];
  recent: CheckRow[];
  older?: { count: number; missing: number; by?: ByChannel<number> };
  kept_from?: ByChannel<string | null>;
}
export interface OlderPage {
  videos: CheckRow[];
  page?: number;
  pages?: number;
}

/** The checks in an answer; null while the card is off, or nothing was read yet. */
export function checksOf(body: unknown): ChecksList | null {
  const list = body as (ChecksList & { off?: unknown }) | null;
  return list && list.off !== true && list.read_at && Array.isArray(list.coming) && Array.isArray(list.recent) ? list : null;
}

/** One video in an answer, under `video` or as the answer itself. */
export function detailOf(body: unknown): CheckDetail | null {
  const from = body as { video?: unknown; checks?: unknown } | null;
  const at = (from?.video && typeof from.video === "object" ? from.video : from) as CheckDetail | null;
  return at && typeof at.video === "string" && at.checks ? at : null;
}

const of = <T extends { channel: string }>(rows: T[], filter: Filter): T[] => rows.filter((row) => filter === "all" || row.channel === filter);
export const checkRows = of;

/** The blog post of a checked video. The posts and the checks are two reads: null while they do not agree, so no other
 *  video's post is ever offered here. */
export const postFor = (row: Pick<CheckRow, "video" | "blog_slug">, posts: VideoRow[]): VideoRow | null =>
  posts.find((post) => (post.video ? post.video === row.video : !!row.blog_slug) && (!row.blog_slug || post.slug === row.blog_slug)) ?? null;

/** Waiting posts whose video has no row here (an older one): they keep a line of their own. */
export function strayPosts(list: ChecksList, posts: VideoRow[], filter: Filter): VideoRow[] {
  const has = new Set([...list.coming, ...list.recent].flatMap((row) => [row.blog_slug, postFor(row, posts)?.slug]));
  return of(posts, filter).filter((post) => post.waiting && !has.has(post.slug));
}

/** How many videos need you on this channel. */
export function needOf(list: ChecksList, filter: Filter, posts: VideoRow[]): number {
  const rows = filter === "all" ? list.need : (list.need_by?.[filter] ?? of([...list.coming, ...list.recent], filter).filter((row) => row.open > 0).length);
  return rows + strayPosts(list, posts, filter).length;
}

export const isOut = (row: Pick<CheckRow, "public_at">, now: number): boolean => Date.parse(row.public_at) <= now;

const notKnown = (row: CheckRow): boolean => !!row.unknown || SQUARES.some((name) => row.squares[name] === "unknown");
/** There is a draft, and it cannot be approved yet. */
const draftWaits = (row: CheckRow, now: number): boolean => row.squares.blog === "later" && (isOut(row, now) || !!row.blog_slug);

/** What the head and the left list say. "All done" only when that is known of every row. */
export interface Need {
  count: number;
  words: string;
  sure: boolean;
}
export function needSaid(list: ChecksList, filter: Filter, posts: VideoRow[], now: number): Need {
  const count = needOf(list, filter, posts);
  const sure = !of([...list.coming, ...list.recent], filter).some((row) => notKnown(row) || draftWaits(row, now));
  return { count, sure, words: count ? `${count} ${count === 1 ? "needs" : "need"} you` : sure ? "all done" : "nothing open" };
}
export const dayWords = (iso: string): string => zonedParts(Date.parse(iso), PACIFIC).date;

export function checkWords(row: CheckRow, now: number): { word: string; tone: "due" | "ok" | "muted" } {
  if (row.blog_waits) return { word: "Approve post", tone: "due" };
  if (row.open > 0) return { word: `${row.open} open`, tone: "due" };
  // Nothing open among what could be read is no promise about the rest.
  if (notKnown(row)) return { word: "Not known", tone: "muted" };
  if (draftWaits(row, now)) return { word: "Draft waits", tone: "muted" };
  return { word: isOut(row, now) ? "Done" : "Ready", tone: "ok" };
}

const videos = (n: number): string => `${n} ${n === 1 ? "video" : "videos"}`;
export const comingWords = (rows: CheckRow[]): string => videos(rows.length);
export function recentWords(rows: CheckRow[]): string {
  const open = rows.filter((row) => row.open > 0).length;
  return open ? `${open} of ${rows.length} still open` : `${videos(rows.length)}, nothing open`;
}
/** The older ones that miss something; null where the server gave no number for this channel. */
export const olderMissing = (list: ChecksList, filter: Filter): number | null => (filter === "all" ? (list.older?.missing ?? null) : (list.older?.by?.[filter] ?? null));
export function olderWords(missing: number | null): string {
  if (missing === 0) return "Nothing is missing.";
  return `${missing === null ? "" : `${missing} ${missing === 1 ? "misses" : "miss"} something. `}Never a reminder.`;
}

/** "6 AM" today, "Tue Dec 29, 6 AM" before. */
export function sinceWords(iso: string, now: number): string {
  const ms = Date.parse(iso);
  const words = dayTime(ms);
  return zonedParts(ms, PACIFIC).date === zonedParts(now, PACIFIC).date && now - ms < 86_400_000 ? words.slice(words.indexOf(", ") + 2) : words;
}

/** The box reads every 6 hours: past this, two reads are missing. */
const STALE_MS = 14 * 3_600_000;
/** From when the checks are, when that is not lately or they could not be read again (*failed*). */
export function ageWords(list: ChecksList, filter: Filter, now: number, failed = false): string | null {
  const from = list.read_at ? `These checks are from ${sinceWords(list.read_at, now)}.` : "";
  if (!failed && list.read_at && (list.stale || now - Date.parse(list.read_at) > STALE_MS)) return `${from} Nothing newer came since.`;
  const kept = (["ae", "hc"] as const).filter((id) => (filter === "all" || filter === id) && list.kept_from?.[id]);
  const words = kept.map((id) => `${id.toUpperCase()} could not be read lately: its rows are from ${sinceWords(list.kept_from![id]!, now)}.`);
  if (failed) words.unshift(`The checks could not be read again. ${from}`);
  return words.length ? words.join(" ") : null;
}

export function outWords(row: CheckRow, now: number): string {
  const at = Date.parse(row.public_at);
  if (at > now) return `Goes out ${dayTime(at)}`;
  const days = Math.floor((now - at) / 86_400_000);
  return `Out since ${dayWords(row.public_at)}${days ? `, ${days} ${days === 1 ? "day" : "days"}` : ""}`;
}

// ── one video ────────────────────────────────────────────────────────────────

export type ItemKey = "blog" | CheckName | Tick;
export interface Todo {
  key: ItemKey;
  title: string;
  why: string;
  /** "blog": to the post. "studio": to the video's edit page. A tick: Reid's own word. "read": open its draft. Null: it cannot be done yet. */
  act: "blog" | "studio" | "read" | Tick | null;
  /** *why* says what went wrong. */
  tone?: "err";
}
export interface Done {
  key: ItemKey;
  text: string;
  /** Its draft was skipped: that can be taken back. */
  skipped?: true;
}
export interface Sorted {
  todo: Todo[];
  done: Done[];
  /** What the last read could not tell. */
  unknown: { key: ItemKey; text: string }[];
  /** What belongs after the video is out. */
  later: string[];
}

export const TICK_LABEL: Record<Tick, string> = { pinned: "I pinned it", endscreen: "I set the end screen", thumbnail: "I checked the thumbnail" };
const NAMES: Record<ItemKey, string> = {
  blog: "Blog post", lead: "First line", links: "Links", chapters: "Chapters", captions: "Captions", playlist: "Playlist",
  comment: "First comment", pinned: "Pinned comment", thumbnail: "Thumbnail", endscreen: "End screen",
};
const OPEN: Record<CheckName, [title: string, why: string]> = {
  lead: ["The first line does not answer the topic", "People see that line first, in the search results too."],
  links: ["A link in the description is broken", "Put the right address in the description."],
  chapters: ["Chapters are missing", "They go in the description, one time and title a line."],
  captions: ["The captions are not corrected", "YouTube's own captions get names wrong."],
  playlist: ["The video is in no playlist", "Add it to one that people can see."],
  comment: ["First comment is missing", "Nothing from you under the video yet."],
};
const OK: Record<CheckName, (n: number | null) => string> = {
  lead: () => "First line answers the topic",
  links: (n) => (n ? (n === 1 ? "Its one link works" : `All ${n} links work`) : "Links work"),
  chapters: (n) => (n ? `Chapters, ${n} of them` : "Chapters are there"),
  captions: () => "Corrected captions",
  playlist: () => "In its playlist",
  comment: () => "First comment is there",
};
const TICK_TODO: Record<Tick, [title: string, why: string]> = {
  pinned: ["Pin that comment", "Only you can, in YouTube Studio. Then tick it here."],
  thumbnail: ["Check the thumbnail", "Look at it in YouTube Studio. Then tick it here."],
  endscreen: ["Set the end screen", "Only you can, in YouTube Studio. Then tick it here."],
};
/** The order on the page. */
const ORDER: CheckName[] = ["lead", "links", "chapters", "captions", "playlist"];

function blogDone(post: VideoRow | null, now: number): string {
  const answer = post?.answer?.state === "failed" ? null : post?.answer?.answer;
  if (post?.status === "skipped" || answer === "skip") return "Blog post was skipped";
  if (post?.status === "live") return rowWords(post, now).word === "Out" ? "Blog post is out" : "Blog post is approved";
  return answer === "publish" ? "Blog post is approved" : "Blog post, settled";
}

export function sortOut(at: CheckDetail, post: VideoRow | null, now: number): Sorted {
  const out: Sorted = { todo: [], done: [], unknown: [], later: [] };
  const blog = at.squares.blog;
  if (at.blog_waits) {
    const why = post?.answer?.state === "failed" ? "The last answer failed." : isOut(at, now) ? "The video is out already." : "It goes out with the video.";
    out.todo.push(post ? { key: "blog", title: "Approve the blog post", why, act: "blog" } : { key: "blog", title: "Approve the blog post", why: "Its page is not here yet. It comes with the next read.", act: null });
  } else if (blog === "unknown") out.unknown.push({ key: "blog", text: NAMES.blog });
  else if (draftWaits(at, now)) out.unknown.push({ key: "blog", text: `Blog post: the draft ${post?.hold === "no_picture" ? "waits for its page picture" : "cannot be approved yet"}` });
  else if (blog === "later") out.later.push(NAMES.blog);
  const add = (name: CheckName): void => {
    const check = at.checks[name];
    const open = check?.state === "open";
    const said = isPart(name) && check?.state !== "ok" && check?.state !== "later" ? draftSaid(at, name, isOut(at, now)) : null;
    // A draft is offered only for a recorded video whose check reads open; an answer that was given is said as it is.
    const offer = !!said && (said.is === "ready" || (said.is === "left_out" && !failedWords(at.drafts![name as Part]!)));
    const draft = offer && !(open && at.kind === "long") ? null : said;
    if (draft?.is === "skipped") out.done.push({ key: name, text: `${NAMES[name]}, skipped by you`, skipped: true });
    else if (draft) out.todo.push({ key: name, title: open ? OPEN[name][0] : NAMES[name], why: draft.why, act: draft.is === "going" ? null : draft.is === "left_out" || !(open && at.kind === "long") ? (open ? "studio" : null) : "read", tone: draft.is === "failed" ? "err" : undefined });
    else if (check?.state === "ok") out.done.push({ key: name, text: OK[name](check.n) });
    else if (open) out.todo.push({ key: name, title: OPEN[name][0], why: check.note || OPEN[name][1], act: "studio" });
    else if (check?.state === "later") out.later.push(NAMES[name]);
    else out.unknown.push({ key: name, text: check?.note ? `${NAMES[name]}: ${check.note}` : NAMES[name] });
  };
  ORDER.forEach(add);
  if (blog === "ok" && !at.blog_waits) {
    out.done.push({ key: "blog", text: blogDone(post, now) });
  }
  add("comment");
  for (const tick of TICKS) {
    if (at.ticks?.[tick]) out.done.push({ key: tick, text: `${NAMES[tick]}, confirmed by you` });
    // He skipped the comment: there is nothing to pin, and the server counts it nowhere.
    else if (tick === "pinned" && at.checks.comment?.state === "none") continue;
    else if (!isOut(at, now)) out.later.push(NAMES[tick]);
    // Nothing to pin before there is a comment; the server refuses that tick too.
    else if (tick === "pinned" && at.checks.comment?.state !== "ok") out.todo.push({ key: tick, title: "Pin the first comment", why: at.checks.comment?.state === "open" ? "Once it is there." : "Once the first comment could be read.", act: null });
    else out.todo.push({ key: tick, title: TICK_TODO[tick][0], why: TICK_TODO[tick][1], act: tick });
  }
  return out;
}

// ── an HC video on the AE blog ───────────────────────────────────────────────

export interface Foot {
  text: string;
  tone?: "err";
  /** The button's words, or null for none. */
  ask: string | null;
  off?: boolean;
  /** A link to the post that waits. */
  link?: boolean;
  run?: string | null;
}

/** The line under an HC video; null for an AE one, and once its post is a normal one that was answered.
 *  *hcName*: the channel's full name, which the server holds. */
export function footOf(at: CheckDetail, post: VideoRow | null, now: number, hcName: string = CHANNEL_FULL_NAMES.hc ?? "HC"): Foot | null {
  if (at.channel !== "hc") return null;
  const blog = at.blog;
  if (at.blog_slug || post) return at.blog_waits && blog?.state === "done" ? { text: "The draft is ready to approve.", ask: null, link: !!post } : null;
  if (blog?.state === "queued") return { text: "The AE blog post is asked for. Making it starts within minutes.", ask: null };
  if (blog?.state === "sent") return { text: "The AE blog post is being made.", ask: null };
  if (blog?.state === "done") return { text: "The draft is made. It shows here to approve soon.", ask: null };
  if (blog?.state === "failed") return { text: `The AE blog post could not be made${blog.note ? `: ${sentence(blog.note)}` : "."}`, tone: "err", ask: "Try again", run: blog.run_url };
  const text = `${hcName} videos stay off the AE blog.`;
  return isOut(at, now) ? { text, ask: "Make an AE blog post" } : { text: `${text} The button can be used once the video is out.`, ask: "Make an AE blog post", off: true };
}

// ── jobs and links ───────────────────────────────────────────────────────────

export const sentence = (text: string): string => (/[.!?]$/.test(text.trim()) ? text.trim() : `${text.trim()}.`);

export function jobWords(job: Job, now: number): string {
  const last = job.last_ok && !Number.isNaN(Date.parse(job.last_ok)) ? sinceWords(job.last_ok, now) : null;
  if (job.state === "failed") return `${job.label}: ${last ? `failing since ${last}` : "the last run failed"}`;
  return `${job.label}: ${last ? `no run since ${last}` : "no good run yet"}`;
}

/** A run's page on GitHub, in one of our own repositories. */
export const jobUrl = (raw: unknown): string | null => (typeof raw === "string" && /^https:\/\/github\.com\/analyticendeavors\/[A-Za-z0-9._-]{1,100}\/actions\/runs\/\d{1,20}$/.test(raw) ? raw : null);
/** A channel's comments in Studio, where the held ones are. */
export const heldUrl = (id: unknown): string | null => (typeof id === "string" && /^UC[A-Za-z0-9_-]{22}$/.test(id) ? `https://studio.youtube.com/channel/${id}/comments` : null);
