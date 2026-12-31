// The Shorts review's data and words (2026-12-19, levels 3 and 4 of the voted Social tab design).
//
// A plain module with no drawing: the shapes the review routes answer (ae_omni_policies/shorts_review.py, PR
// https://github.com/analyticendeavors/omnigent-ae/pull/982), what each Short and each stream step needs, which
// Short the Review Shorts button lands on, the publish gate's reasons, the day plan and the links. view.ts draws
// from these; test/shortsReviewModel.test.ts covers them without a page.
//
// Why the gate is repeated here: Publish stays dimmed with its reason beside it until the rules pass, so the
// owner sees why before he clicks. The words are the server's own (publish_problems), so the page and a refusal
// say the same thing; the server stays the backstop and its reply is shown when it refuses.
//
// Everything in a packet is box text (titles, hook, rows, the reply). This module never builds markup; the view
// sets every string as a text node.

export type Channel = "ae" | "hc";
export type Host = "reid" | "steve";
export type StreamState = "reviewing" | "queued" | "publishing" | "published" | "refused" | "failed";
export type MediaKind = "preview" | "stills";

export interface Row {
  row: number;
  t: string;
  line: string;
  speaker: string | null;
  confidence: string;
  low: boolean;
}

export interface CastMember {
  key: string;
  name: string;
  confidence?: string;
}

export interface FileRef {
  file: string;
  sha256: string;
}

export interface Clip {
  cid: string;
  rank: number;
  score?: number;
  start_s?: number;
  length_s: number;
  hook: string;
  description: string;
  tags: string[];
  hashtags: string[];
  titles: string[];
  qa_line: string;
  qa_pass: boolean;
  banner: { a: string; b: string } | null;
  cast: CastMember[];
  rows: Row[];
  rows_total: number;
  preview: FileRef | null;
  stills: FileRef | null;
  youtube_id: string | null;
  fixes_used: number;
  not_drawn: string | null;
}

export interface Packet {
  version: number;
  video: string;
  channel: Channel;
  title: string;
  stream_url: string | null;
  made_at: string;
  usage_line?: string;
  host_default: Host | null;
  clips: Clip[];
  not_shown: { cid: string; reason: string }[];
  chapters: { status: string; reason: string | null; text: string | null };
  corrections: { status: string; count: number; changes: { start: string; before: string; after: string }[]; too_many: boolean };
  takeaways: { status: string; reason: string | null; text: string | null };
}

export interface ClipDecision {
  approved: boolean;
  title: string | null;
  speakers_ok: boolean;
}

export interface Decisions {
  host: Host | null;
  clips: Record<string, ClipDecision>;
  chapters: { approved: boolean; text: string };
  captions: { approved: boolean };
  comment: { approved: boolean; text: string };
}

export type FixSpec =
  | { cid: string; op: "row"; row: number; name: string }
  | { cid: string; op: "swap"; a: string; b: string }
  | { cid: string; op: "banner"; a: string; b: string };

export interface Job {
  id: string;
  kind: "publish" | "fix";
  by: string;
  at: string;
  state: "queued" | "claimed" | "done" | "failed" | "cancelled" | string;
  date: string | null;
  retry: string[];
  fix: FixSpec | null;
  reply: string | null;
  error: string | null;
  done: boolean;
  clips: Record<string, { youtube_id?: string; publish_at?: string; title?: string }>;
  finished_at: string | null;
}

export interface StreamSummary {
  video: string;
  channel: Channel;
  title: string;
  made_at: string;
  clips: number;
  approved: number;
  state: StreamState;
  last_reply: string | null;
  note: string | null;
}

export interface StreamView extends Omit<StreamSummary, "note"> {
  rev: number;
  packet: Packet;
  decisions: Decisions;
  uploaded: string[];
  media: Record<string, Partial<Record<MediaKind, { sha256: string; size: number }>>>;
  media_deleted: boolean;
  fixes: Record<string, number>;
  jobs: Job[];
  history: { by: string; at: string; what: string }[];
  note: { text: string; at?: string } | string | null;
}

export type ListAnswer = { off: true } | { streams: StreamSummary[] };
export type ReadAnswer = { off: true } | StreamView;

/** One `set` of the decide route (contract section 3). */
export type Choice =
  | { host: Host | null }
  | { clip: string; approved: boolean }
  | { clip: string; title: string }
  | { clip: string; speakers_ok: boolean }
  | { chapters: { approved?: boolean; text?: string } }
  | { captions: { approved: boolean } }
  | { comment: { approved?: boolean; text?: string } };

export const isOff = (answer: unknown): answer is { off: true } =>
  !!answer && typeof answer === "object" && (answer as { off?: unknown }).off === true;

export const MAX_APPROVED = 6;
export const MAX_TITLE = 69;
export const MAX_FIXES = 3;

// ── links (owner rule 2026-12-19) ────────────────────────────────────────────────────────────

const ID = /^[A-Za-z0-9_-]{6,20}$/;

/** A Short already on YouTube opens in Studio's editor, never on its watch page. */
export const studioLink = (id: string): string | null => (ID.test(id) ? `https://studio.youtube.com/video/${id}/edit` : null);

/** The livestream itself keeps its watch page. */
export const watchLink = (id: string): string | null => (ID.test(id) ? `https://youtube.com/watch?v=${id}` : null);

// ── Title Case (a copy of shorts_review.title_case_problems, itself the box's rule) ─────────

const SMALL = new Set(["a", "an", "the", "and", "but", "or", "nor", "for", "so", "yet", "as", "at", "by", "in", "of", "off", "on", "per", "to", "up", "via", "vs", "vs.", "v", "from", "into", "onto", "over", "with", "than"]);
const BAD_TITLE_CHARS = /[<>[\]`]/;
const LINK = /https?:\/\/\S+|www\.\S+|\b[\w-]+\.(?:com|net|org|io|ai|co|ly|me|app|dev|link|xyz|gg|tv|info|biz|site|online|us|uk|ca|de)\b(?:\/\S*)?/i;
const NOT_LOWER_WORD = /[0-9A-Z]/;
const STRIP = "\"'()[]?!.,;:";

function strip(word: string): string {
  let start = 0;
  let end = word.length;
  while (start < end && STRIP.includes(word[start]!)) start++;
  while (end > start && STRIP.includes(word[end - 1]!)) end--;
  return word.slice(start, end);
}

const isLowerLetter = (ch: string): boolean => ch.toLowerCase() === ch && ch.toUpperCase() !== ch;
const isLetter = (ch: string): boolean => ch.toLowerCase() !== ch.toUpperCase();

/** Words that break Title Case, by the box's rule (empty when the title passes). */
export function titleCaseProblems(title: string): string[] {
  const words = title.split(/\s+/).filter(Boolean);
  const bad: string[] = [];
  words.forEach((word, i) => {
    const force = i === 0 || i === words.length - 1 || (words[i - 1]?.endsWith(":") ?? false);
    strip(word)
      .split("-")
      .forEach((part, j) => {
        const first = part[0] ?? "";
        if (!part || !isLetter(first) || !isLowerLetter(first) || NOT_LOWER_WORD.test(part)) return;
        if (SMALL.has(part.toLowerCase()) && !(force && j === 0)) return;
        bad.push(part);
      });
  });
  return bad;
}

/** Everything the publish check says about one title, in the server's words. */
export function titleProblems(title: string | null | undefined): string[] {
  if (!title || !title.trim()) return ["has no title"];
  const found: string[] = [];
  const length = [...title].length; // code points, as the server's len() counts
  if (length > MAX_TITLE) found.push(`is ${length} characters; at most ${MAX_TITLE}`);
  if (BAD_TITLE_CHARS.test(title)) found.push("has one of < > [ ] or a backtick");
  if (LINK.test(title)) found.push("has a link");
  const words = titleCaseProblems(title);
  if (words.length) found.push(`is not Title Case (${words.slice(0, 3).join(", ")})`);
  return found;
}

// ── a Short's state ───────────────────────────────────────────────────────────────────────────

export const decisionOf = (view: StreamView, cid: string): ClipDecision =>
  view.decisions.clips[cid] ?? { approved: false, title: null, speakers_ok: false };

export const lowRows = (clip: Clip): Row[] => clip.rows.filter((row) => row.low);

/** On YouTube already: done, and no Approve. */
export const isUploaded = (view: StreamView, clip: Clip): boolean => !!clip.youtube_id || view.uploaded.includes(clip.cid);

export type ShortState = "uploaded" | "plain" | "approved" | "needs" | "skipped" | "open";

export interface ShortStatus {
  state: ShortState;
  /** The tag beside the name: Approved, Needs you, Not reviewed, On YouTube, Plain only, Skipped. */
  tag: string;
  /** The row's line under the title: what is left, in words. */
  line: string;
  done: boolean;
  /** The low row the owner must check (the Fix row N button), when there is one. */
  low: Row | null;
}

/** What one Short needs. `skipped` holds the Shorts the owner passed over in this visit (not saved). */
export function shortStatus(view: StreamView, clip: Clip, skipped: ReadonlySet<string> = new Set()): ShortStatus {
  const mine = decisionOf(view, clip.cid);
  const low = lowRows(clip)[0] ?? null;
  if (isUploaded(view, clip)) return { state: "uploaded", tag: "On YouTube", line: "Uploaded", done: true, low: null };
  if (clip.not_drawn) return { state: "plain", tag: "Plain only", line: clip.not_drawn, done: true, low: null };
  const lowOpen = !!low && !mine.speakers_ok;
  if (mine.approved) {
    const missing: string[] = [];
    if (lowOpen) missing.push(`Row ${low.row} is a low guess.`);
    if (!mine.title) missing.push("No title picked.");
    else if (titleProblems(mine.title).length) missing.push(`Title ${titleProblems(mine.title)[0]}.`);
    if (!mine.speakers_ok) missing.push("Who speaks is not ticked.");
    if (!missing.length) return { state: "approved", tag: "Approved", line: "title picked · Who speaks ticked", done: true, low: null };
    return { state: "needs", tag: "Needs you", line: missing.join(" "), done: false, low: lowOpen ? low : null };
  }
  if (skipped.has(clip.cid)) return { state: "skipped", tag: "Skipped", line: "Not approved; it stays off YouTube", done: true, low: null };
  if (lowOpen) return { state: "needs", tag: "Needs you", line: `Row ${low.row} is a low guess.`, done: false, low };
  const count = clip.titles.length;
  return {
    state: "open",
    tag: "Not reviewed",
    line: mine.title ? "Title picked" : `${count} ${count === 1 ? "title" : "titles"} to choose from`,
    done: false,
    low: null,
  };
}

/** "50 s · QA pass · no low rows" */
export function clipFacts(clip: Clip): string {
  const lows = lowRows(clip).length;
  return [
    `${Math.round(clip.length_s)} s`,
    clip.qa_pass ? "QA pass" : "QA check failed",
    lows ? `${lows} low ${lows === 1 ? "row" : "rows"}` : "no low rows",
  ].join(" · ");
}

/** The name the Short goes by on the page: "c07 · Workflow Recipe" (the banner's first line), else the cid. */
export const clipName = (clip: Clip): string => (clip.banner?.a ? `${clip.cid} · ${clip.banner.a}` : clip.cid);

/** Shorts the review walks through: everything in the packet, in its order. */
export const reviewClips = (view: StreamView): Clip[] => view.packet.clips;

/**
 * Where Review Shorts and Continue land: the first Short with a low who-speaks row not yet ticked or no title
 * picked, else the first one still open, else null (the hub itself).
 */
export function firstTarget(view: StreamView, skipped: ReadonlySet<string> = new Set()): string | null {
  const open = reviewClips(view).filter((clip) => !shortStatus(view, clip, skipped).done);
  const urgent = open.find((clip) => {
    const mine = decisionOf(view, clip.cid);
    return (lowRows(clip).length > 0 && !mine.speakers_ok) || !mine.title;
  });
  return (urgent ?? open[0])?.cid ?? null;
}

/** The Short after *cid* that is not done (wrapping), else the next in order, else null. */
export function nextClip(view: StreamView, cid: string, skipped: ReadonlySet<string> = new Set()): string | null {
  const clips = reviewClips(view);
  const at = clips.findIndex((clip) => clip.cid === cid);
  for (let step = 1; step < clips.length; step++) {
    const clip = clips[(at + step) % clips.length]!;
    if (!shortStatus(view, clip, skipped).done) return clip.cid;
  }
  return null;
}

// ── the stream's steps ────────────────────────────────────────────────────────────────────────

export type StepId = "host" | "chapters" | "captions" | "comment";

export interface Step {
  id: StepId;
  name: string;
  /** The number in the square: lines, changes; "?" for an unset host. */
  count: string;
  tag: string;
  tone: "need" | "todo" | "done";
  line: string;
  sub: string;
  done: boolean;
  /** Nothing to decide: ticked for the owner, never saved. */
  auto: boolean;
}

const lines = (text: string | null | undefined): number => (text ? text.split("\n").filter((line) => line.trim()).length : 0);

function chapterSpan(text: string): string {
  const all = text.split("\n").filter((line) => line.trim());
  const short = (stamp: string | undefined): string | undefined => stamp?.replace(/^(?:0+:)+(?=\d+:\d\d)/, "").replace(/^0(?=\d:)/, "");
  const first = short(all[0]?.match(/^\s*(\d[\d:]*)/)?.[1]);
  const last = short(all[all.length - 1]?.match(/^\s*(\d[\d:]*)/)?.[1]);
  return first && last ? `${all.length} lines, ${first} to ${last}` : `${all.length} lines`;
}

export const HOST_NAMES: Record<Host, string> = { reid: "Reid", steve: "Steve" };

/** Host, Chapters, Transcript corrections and Takeaways comment, each with its state. */
export function streamSteps(view: StreamView): Step[] {
  const { decisions: d, packet: p } = view;
  const steps: Step[] = [];
  const anyApproved = reviewClips(view).some((clip) => decisionOf(view, clip.cid).approved && !isUploaded(view, clip));
  steps.push(
    d.host
      ? { id: "host", name: "Host", count: HOST_NAMES[d.host][0]!, tag: "Set", tone: "done", line: HOST_NAMES[d.host], sub: "Change it here", done: true, auto: false }
      : {
          id: "host",
          name: "Host",
          count: "?",
          tag: anyApproved ? "Needs you" : "To pick",
          tone: anyApproved ? "need" : "todo",
          line: "Not picked yet",
          sub: "Publish needs a Host",
          done: false,
          auto: false,
        },
  );
  const chapterText = d.chapters.text || p.chapters.text || "";
  if (p.chapters.status !== "ok" || !chapterText.trim())
    steps.push({ id: "chapters", name: "Chapters", count: "0", tag: "Nothing to do", tone: "done", line: p.chapters.reason || "None made", sub: "Ticked for you", done: true, auto: true });
  else
    steps.push({
      id: "chapters",
      name: "Chapters",
      count: String(lines(chapterText)),
      tag: d.chapters.approved ? "Approved" : "To approve",
      tone: d.chapters.approved ? "done" : "todo",
      line: chapterSpan(chapterText),
      sub: d.chapters.approved ? "Goes on the stream's description" : "Read, edit a line if needed, approve",
      done: d.chapters.approved,
      auto: false,
    });
  const fixes = p.corrections.changes.length;
  if (p.corrections.status !== "ok" || fixes === 0)
    steps.push({ id: "captions", name: "Transcript corrections", count: "0", tag: "Nothing to do", tone: "done", line: "None suggested", sub: "Ticked for you", done: true, auto: true });
  else
    steps.push({
      id: "captions",
      name: "Transcript corrections",
      count: String(fixes),
      tag: d.captions.approved ? "Approved" : "To approve",
      tone: d.captions.approved ? "done" : "todo",
      line: `${fixes} ${fixes === 1 ? "change" : "changes"}${p.corrections.too_many ? ", more than shown" : ""}`,
      sub: d.captions.approved ? "The captions get these fixes" : "Read the changes, approve",
      done: d.captions.approved,
      auto: false,
    });
  const comment = d.comment.text || p.takeaways.text || "";
  if (p.takeaways.status !== "ok" || !comment.trim())
    steps.push({ id: "comment", name: "Takeaways comment", count: "0", tag: "Nothing to do", tone: "done", line: p.takeaways.reason || "None made", sub: "Ticked for you", done: true, auto: true });
  else
    steps.push({
      id: "comment",
      name: "Takeaways comment",
      count: String(lines(comment)),
      tag: d.comment.approved ? "Approved" : "To approve",
      tone: d.comment.approved ? "done" : "todo",
      line: `${lines(comment)} lines`,
      sub: d.comment.approved ? "Posted as the pinned comment" : "Read, edit the text if needed, approve",
      done: d.comment.approved,
      auto: false,
    });
  return steps;
}

/** "2 of 8 done", as the hub's meter counts it. */
export function progress(view: StreamView, skipped: ReadonlySet<string> = new Set()): { done: number; total: number } {
  const shorts = reviewClips(view).map((clip) => shortStatus(view, clip, skipped).done);
  const steps = streamSteps(view).map((step) => step.done);
  const all = [...shorts, ...steps];
  return { done: all.filter(Boolean).length, total: all.length };
}

/** The hub's "Next up" line for the target Short. */
export function nextUpLine(view: StreamView, cid: string | null): string {
  if (!cid) return "Everything is decided";
  const clip = reviewClips(view).find((entry) => entry.cid === cid);
  if (!clip) return "";
  const mine = decisionOf(view, cid);
  const low = lowRows(clip)[0];
  if (low && !mine.speakers_ok) return `Next up: ${cid}, row ${low.row} is a low guess`;
  if (!mine.title) return `Next up: ${cid}, pick a title`;
  return `Next up: ${cid}`;
}

// ── the publish gate (a copy of shorts_review.publish_problems) ──────────────────────────────

/** Approved Shorts still to publish: approved and not on YouTube. */
export const approvedIds = (view: StreamView): string[] =>
  reviewClips(view)
    .filter((clip) => decisionOf(view, clip.cid).approved && !isUploaded(view, clip))
    .map((clip) => clip.cid)
    .sort();

/** Tomorrow in Pacific time, as YYYY-MM-DD. */
export function tomorrowPacific(now: Date = new Date()): string {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "America/Los_Angeles", year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
  const [y, m, d] = today.split("-").map(Number) as [number, number, number];
  const next = new Date(Date.UTC(y, m - 1, d + 1));
  return next.toISOString().slice(0, 10);
}

/** The server's reasons Publish would refuse, in its words; empty when it would queue. */
export function publishProblems(view: StreamView, date: string | null = null, now: Date = new Date()): string[] {
  const problems: string[] = [];
  const d = view.decisions;
  const clips = new Map(reviewClips(view).map((clip) => [clip.cid, clip]));
  const approved = approvedIds(view);
  if (approved.length > MAX_APPROVED) problems.push(`${approved.length} clips are approved; at most ${MAX_APPROVED}`);
  if (approved.length && !d.host) problems.push("set the host before approving a clip");
  for (const cid of approved) {
    const mine = decisionOf(view, cid);
    if (clips.get(cid)?.not_drawn) problems.push(`${cid} was not drawn, so it cannot be approved`);
    for (const problem of titleProblems(mine.title)) problems.push(`${cid} title ${problem}`);
    if (!mine.speakers_ok) problems.push(`${cid}: tick Who speaks`);
  }
  if (d.chapters.approved && !d.chapters.text.trim()) problems.push("chapters are approved but empty");
  if (d.comment.approved && !d.comment.text.trim()) problems.push("the comment is approved but empty");
  if (!(approved.length || d.chapters.approved || d.captions.approved || d.comment.approved))
    problems.push("nothing is approved, so there is nothing to publish");
  if (date !== null && date < tomorrowPacific(now)) problems.push("the date must be tomorrow or later, Pacific time");
  return problems;
}

/** The open job (queued or taken by the box), if any: one per stream. */
export const openJob = (view: StreamView): Job | null => view.jobs.find((job) => job.state === "queued" || job.state === "claimed") ?? null;

/** The last publish job, for the footer's Refused or Published tag. */
export const lastPublish = (view: StreamView): Job | null => [...view.jobs].reverse().find((job) => job.kind === "publish") ?? null;

/** "Publish 2 Shorts", or "Publish" when only stream extras are approved. */
export function publishLabel(view: StreamView): string {
  const n = approvedIds(view).length;
  return n ? `Publish ${n} ${n === 1 ? "Short" : "Shorts"}` : "Publish";
}

// ── the day plan (one a day from the start date) ─────────────────────────────────────────────

export interface Slot {
  date: string;
  /** "Sun Dec 20" */
  day: string;
  cid: string;
  /** "ready", "needs tick", "if approved" */
  note: string;
  tone: "ready" | "blocked" | "maybe";
}

export function dayLabel(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number) as [number, number, number];
  const at = new Date(Date.UTC(y, m - 1, d));
  return at.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" }).replace(",", "");
}

const addDays = (iso: string, days: number): string => {
  const [y, m, d] = iso.split("-").map(Number) as [number, number, number];
  return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10);
};

/** Approved Shorts first, one a day from *start*, then the open ones as "if approved". */
export function dayPlan(view: StreamView, start: string, skipped: ReadonlySet<string> = new Set()): Slot[] {
  const clips = reviewClips(view).filter((clip) => !isUploaded(view, clip) && !clip.not_drawn && !skipped.has(clip.cid));
  const approved = clips.filter((clip) => decisionOf(view, clip.cid).approved);
  const rest = clips.filter((clip) => !decisionOf(view, clip.cid).approved);
  return [...approved, ...rest].map((clip, i) => {
    const date = addDays(start, i);
    const status = shortStatus(view, clip, skipped);
    const mine = decisionOf(view, clip.cid);
    const note = !mine.approved ? "if approved" : status.done ? "ready" : !mine.speakers_ok ? "needs tick" : "needs title";
    return { date, day: dayLabel(date), cid: clip.cid, note, tone: !mine.approved ? "maybe" : status.done ? "ready" : "blocked" };
  });
}

// ── times and words ───────────────────────────────────────────────────────────────────────────

/** "10:12 AM" in Pacific time. */
export function clock(iso: string | null | undefined): string {
  if (!iso) return "";
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  return at.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone: "America/Los_Angeles" });
}

/** "Thu Dec 17" in Pacific time, from an ISO moment. */
export function streamDay(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  return at.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "America/Los_Angeles" }).replace(",", "");
}

/** The stream's short name for the breadcrumb: "Beyond Chat" out of "Beyond Chat: Repeatable ...". */
export function streamShortName(title: string): string {
  const head = title.split(/[:(]/)[0]!.trim();
  return head.length > 40 ? `${head.slice(0, 39)}…` : head || title.slice(0, 40);
}

/** The open job and the last reply, as one line for the footer. */
export function jobLine(job: Job | null): string {
  if (!job) return "";
  const when = clock(job.at);
  if (job.state === "queued") return `${job.kind === "publish" ? "Publish" : "Fix"} queued at ${when}; waiting for the box`;
  if (job.state === "claimed") return `The box is working on the ${job.kind === "publish" ? "publish" : "fix"} (queued ${when})`;
  if (job.state === "failed") return `Failed: ${job.error ?? "the box gave no reason"}`;
  if (job.state === "cancelled") return "Cancelled";
  if (job.kind === "publish") return job.done ? `Published (${clock(job.finished_at) || when})` : `Refused at ${clock(job.finished_at) || when}`;
  return `Fix done (${clock(job.finished_at) || when})`;
}

/** The fix job wording: "row 4 to Sam Rivera", for the history line. */
export function fixWords(fix: FixSpec): string {
  if (fix.op === "row") return `${fix.cid} row ${fix.row} to ${fix.name}`;
  if (fix.op === "swap") return `${fix.cid} swap ${fix.a} and ${fix.b}`;
  return `${fix.cid} banner ${fix.a} / ${fix.b}`;
}

/** The speaker's display name from the clip's cast (the key when it is not cast). */
export const speakerName = (clip: Clip, key: string | null): string => (key ? clip.cast.find((member) => member.key === key)?.name ?? key : "Nobody");

/** Apply one choice to a copy of the decisions (the optimistic draw). */
export function applyChoice(decisions: Decisions, choice: Choice): Decisions {
  const next: Decisions = structuredClone(decisions);
  if ("host" in choice) next.host = choice.host;
  else if ("clip" in choice) {
    const mine = (next.clips[choice.clip] ??= { approved: false, title: null, speakers_ok: false });
    if ("approved" in choice) mine.approved = choice.approved;
    if ("title" in choice) mine.title = choice.title.trim();
    if ("speakers_ok" in choice) mine.speakers_ok = choice.speakers_ok;
  } else if ("chapters" in choice) Object.assign(next.chapters, choice.chapters);
  else if ("captions" in choice) Object.assign(next.captions, choice.captions);
  else if ("comment" in choice) Object.assign(next.comment, choice.comment);
  return next;
}

/** A save that came back 409 with the current stream: true when the reply carries one. */
export function staleState(body: unknown): StreamView | null {
  const state = (body as { state?: unknown } | null)?.state;
  return state && typeof state === "object" && "rev" in state && "packet" in state ? (state as StreamView) : null;
}

// ── times inside a Short ─────────────────────────────────────────────────────────────────────

/** "1:02:05", "37:55" or "0:12" as seconds; NaN when it is not a time. */
export function parseClock(text: string): number {
  const parts = text.trim().split(":");
  if (!parts.length || parts.some((part) => !/^\d+(\.\d+)?$/.test(part))) return Number.NaN;
  return parts.reduce((total, part) => total * 60 + Number(part), 0);
}

/**
 * Where a who-speaks row starts inside the Short, in seconds. The box writes the row's time on the stream's clock
 * (the issue showed "37:55"), so a time at or past the clip's start is taken from it; a smaller one is already
 * inside the Short. NaN when the row has no time.
 */
export function rowSeconds(clip: Clip, row: Row): number {
  const at = parseClock(row.t);
  if (Number.isNaN(at)) return at;
  const start = clip.start_s ?? 0;
  const inside = start > 0 && at >= start - 1 ? at - start : at;
  return Math.max(0, Math.min(inside, clip.length_s || inside));
}

/** "0:12" */
export function mmss(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const whole = Math.floor(seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}
