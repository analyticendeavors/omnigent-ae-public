// A livestream's YouTube details (2026-12-31, the owner's votes 1D and 2A): the shapes of `/v1/ae/videos/streams`, what
// he typed, and what must be right before it goes on YouTube, counted as the server counts it (stream_details.py). Pure
// functions, no DOM; the box is in detailsBox.ts. Text from the guest's mail is data: it is only ever set as text.

import { zonedParts } from "../socialWords";
import { PACIFIC } from "./model";

export type StreamState = "none" | "asked" | "drafting" | "ready" | "failed" | "queued" | "sent" | "done";
export const FIELDS = ["description", "title", "tags", "playlists", "settings", "blog"] as const;
export type FieldKey = (typeof FIELDS)[number];
export const FIELD_NAME: Record<FieldKey, string> = { description: "Description", title: "Title", tags: "Tags", playlists: "Playlists", settings: "Stream settings", blog: "Blog announcement" };
export type BlogHost = "reid" | "steve" | "both";
export const BLOG_HOST: Record<BlogHost, string> = { reid: "Reid", steve: "Steve", both: "Both" };
export interface Blog {
  date: string | null;
  host: BlogHost;
}
export interface Content {
  title: string;
  description: string;
  tags: string[];
  playlists: string[];
  blog: Blog | null;
}
export interface StreamDraft extends Content {
  made_at: string;
  mail: { from: string; at: string };
  /** The first one of `playlists` is the channel's own and always stays. */
  playlist_choices: string[];
  settings: { label: string; now: string; then: string }[];
  notes: { field: FieldKey; text: string }[];
  sha256: string;
}
export interface StreamView {
  video: string;
  channel: "ae" | "hc";
  state: StreamState;
  rev: number;
  draft: StreamDraft | null;
  /** "Not now" was pressed: the draft can be opened again. */
  kept: boolean;
  note: string;
  done: { settings: string[]; playlists: string[]; blog: boolean; warnings: string[] } | null;
  done_at: string | null;
  can_draft: { ok: boolean; why: string };
}
export function streamOf(body: unknown): StreamView | null {
  const view = body as StreamView | null;
  return view && typeof view === "object" && typeof view.video === "string" && typeof view.state === "string" && typeof view.rev === "number" ? view : null;
}
/** The video of an address that livestreams/model.ts youtubeHref made: it ends in the id. */
export const videoOf = (href: string | null): string | null => /[=/]([A-Za-z0-9_-]{11})$/.exec(href ?? "")?.[1] ?? null;

export const isGoing = (state: StreamState): boolean => state === "queued" || state === "sent";
export const isWriting = (state: StreamState): boolean => state === "asked" || state === "drafting";
/** The server's own sentence: from the stream's start on it refuses every press, days before the page's count says so. */
export const airedAlready = (view: StreamView): boolean => view.can_draft.why === "This stream has already aired.";

// ── limits, as the server has them ───────────────────────────────────────────

export const MAX_TITLE = 100;
export const MAX_DESCRIPTION = 5000;
export const MAX_TAGS = 500;
const MAX_TAG_COUNT = 60;
const MAX_PLAYLISTS = 10;
export const bytesOf = (text: string): number => new TextEncoder().encode(text).length;
/** Every character, one comma between two tags, and two more for a tag with a space. */
export const tagsSize = (tags: string[]): number => tags.map((tag) => tag.trim()).reduce((sum, tag) => sum + tag.length + (/\s/.test(tag) ? 2 : 0), 0) + Math.max(tags.length - 1, 0);
/** Today in the server's time zone, YYYY-MM-DD. */
export const todayOf = (now: number): string => new Intl.DateTimeFormat("en-CA", { timeZone: PACIFIC, year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
/** "Jan 5" */
export const dayName = (day: string): string => zonedParts(Date.parse(`${day}T12:00:00Z`), "UTC").date;
const many = (n: number): string => n.toLocaleString("en-US");

/** What is wrong with each part; nothing for one that is right. *day* is the stream's own. */
export function problemsOf(at: Content, today: string, day: string): Partial<Record<FieldKey, string>> {
  const out: Partial<Record<FieldKey, string>> = {};
  const title = at.title.trim();
  if (!title) out.title = "It needs a title.";
  else if (title.length > MAX_TITLE) out.title = `At most ${MAX_TITLE} characters. This one has ${title.length}.`;
  else if (/[<>]/.test(title)) out.title = "No < or > in the title.";
  const size = bytesOf(at.description);
  if (size > MAX_DESCRIPTION) out.description = `At most ${many(MAX_DESCRIPTION)} characters. This one has ${many(size)}, as YouTube counts them: an accent counts as 2, an emoji as 4.`;
  else if (/[<>]/.test(at.description)) out.description = "No < or > in the description.";
  const tags = tagsSize(at.tags);
  if (at.tags.some((tag) => !tag.trim() || tag.includes(","))) out.tags = "A tag is empty or has a comma.";
  else if (at.tags.some((tag) => /[<>]/.test(tag))) out.tags = "No < or > in a tag.";
  else if (tags > MAX_TAGS) out.tags = `At most ${MAX_TAGS} characters in all. These have ${tags}, as YouTube counts them.`;
  else if (at.tags.length > MAX_TAG_COUNT) out.tags = `At most ${MAX_TAG_COUNT} tags. These are ${at.tags.length}.`;
  if (at.playlists.length > MAX_PLAYLISTS) out.playlists = `At most ${MAX_PLAYLISTS} playlists. These are ${at.playlists.length}.`;
  const date = at.blog?.date;
  if (date && (date < today || date > day)) out.blog = `Pick a day from today to ${dayName(day)}, the day of the stream.`;
  return out;
}

// ── what he typed ────────────────────────────────────────────────────────────

/** A draft as it is on screen. *from* is the one he reads: a newer one never takes its place by itself. */
export interface DetailsEdit extends Content {
  from: StreamDraft;
  /** A tag that is typed and not added yet. */
  tag: string;
  open: Set<FieldKey>;
  typed: boolean;
  /** Counts every change, so an answer knows whether he went on typing after the press. */
  turn: number;
}
/** Per video. Outside the view: the Admin Center draws its tabs again, and typed text outlives that too. */
const edits = new Map<string, DetailsEdit>();
export const forgetDetailEdits = (): void => edits.clear();
export const dropDetails = (video: string): void => void edits.delete(video);
export const heldEdit = (video: string): DetailsEdit | undefined => edits.get(video);

export const contentOf = ({ title, description, tags, playlists, blog }: Content): Content => ({ title, description, tags: [...tags], playlists: [...playlists], blog: blog && { date: blog.date, host: blog.host } });
export const sameContent = (a: Content, b: Content): boolean => JSON.stringify(contentOf(a)) === JSON.stringify(contentOf(b));
/** The same draft with the same words: a failed press keeps the draft's hash over what was sent. */
export const sameDraft = (a: StreamDraft, b: StreamDraft | null): boolean => !!b && a.sha256 === b.sha256 && sameContent(a, b);

export function freshDetails(video: string, from: StreamDraft): DetailsEdit {
  const seen = new Set<string>();
  const tags = from.tags.filter((tag) => !seen.has(tag.trim().toLowerCase()) && !!seen.add(tag.trim().toLowerCase()));
  const edit: DetailsEdit = { ...contentOf(from), tags, from, tag: "", open: new Set(from.notes.map((note) => note.field)), typed: false, turn: 0 };
  edits.set(video, edit);
  return edit;
}
/** What he typed before, else the draft that is there now. */
export function detailsEdit(video: string, draft: StreamDraft): DetailsEdit {
  const old = edits.get(video);
  return old && (old.typed || sameDraft(old.from, draft)) ? old : freshDetails(video, draft);
}

/** What goes to the server: the tag he had not added yet counts too. */
export function sendable(edit: DetailsEdit): Content {
  return contentOf({ ...edit, title: edit.title.trim(), tags: withTags(edit.tags, edit.tag) });
}
/** *tags* with every one of *typed*, which are split at commas; no tag twice. */
export function withTags(tags: string[], typed: string): string[] {
  const have = new Set(tags.map((tag) => tag.toLowerCase()));
  const more = typed.split(/[,\n]/).map((tag) => tag.trim().replace(/\s+/g, " ")).filter((tag) => tag && !have.has(tag.toLowerCase()) && have.add(tag.toLowerCase()));
  return [...tags, ...more];
}

// ── words ────────────────────────────────────────────────────────────────────

export const fieldsOf = (draft: StreamDraft): FieldKey[] => FIELDS.filter((field) => field !== "blog" || draft.blog);
export function headWords(draft: StreamDraft): string {
  const all = fieldsOf(draft);
  const need = all.filter((field) => draft.notes.some((note) => note.field === field)).length;
  if (!need) return `All ${all.length} look fine`;
  return need === all.length ? `All ${need} need you` : `${all.length - need} of ${all.length} look fine, ${need} ${need === 1 ? "needs" : "need"} you`;
}
/** A closed part's one line. */
export function lineOf(field: FieldKey, at: Content, draft: StreamDraft): string {
  if (field === "title") return at.title.trim() || "No title";
  if (field === "description") return at.description.split("\n").find((line) => line.trim())?.trim() ?? "Empty";
  if (field === "tags") return at.tags.length ? `${at.tags.length} of them` : "None";
  if (field === "playlists") return at.playlists.join(", ") || "None";
  if (field === "settings") {
    const n = draft.settings.filter((one) => one.now !== one.then).length;
    const usual = !draft.notes.some((note) => note.field === "settings");
    return n ? `${n} ${n === 1 ? `changes${usual ? ", a usual one" : ""}` : `change${usual ? ", the usual ones" : ""}`}` : "Nothing changes";
  }
  const { date, host } = at.blog!;
  return date ? `${dayName(date)}, ${host === "both" ? "Reid and Steve" : BLOG_HOST[host]}` : "No date, so none is made";
}
