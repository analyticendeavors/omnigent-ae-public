// The drafts of a recorded video's chapters, captions and first comment (2026-12-31, the owner's votes 1A, 2B and 3A):
// their shapes, what a row says of them, and what must be right before one is sent. Pure functions, no DOM; the open
// draft is in draftOpen.ts. Transcript and draft text is data: it is only ever set as text.

import { type CheckDetail, sentence } from "./checks";

export const PARTS = ["chapters", "captions", "comment"] as const;
export type Part = (typeof PARTS)[number];
export interface ChapterRow {
  start: number;
  title: string;
}
export interface Draft {
  sha256: string;
  /** Chapters. */
  rows?: ChapterRow[];
  duration_s?: number;
  /** Captions: each distinct change once, how many lines changed, and how many changes are not listed. */
  words?: { before: string; after: string; n: number }[];
  lines?: number;
  total?: number;
  more?: number;
  /** First comment. */
  text?: string;
}
export type DraftContent = ChapterRow[] | string;
export interface DraftAnswer {
  id: string;
  answer: "publish" | "skip";
  content?: DraftContent | null;
  sha256: string;
  at: string;
  state: "queued" | "sent" | "done" | "failed" | "skipped";
  note?: string | null;
}
export interface PartDraft {
  rev: number;
  draft: Draft | null;
  answer: DraftAnswer | null;
  /** Why there is no draft to show here, in the server's words. */
  left_out?: string | null;
  /** The last press failed, for the draft before this one. */
  failed_note?: string | null;
}

export const isPart = (key: string): key is Part => (PARTS as readonly string[]).includes(key);

function readyWords(part: Part, draft: Draft): string {
  if (part === "chapters") return `A draft of ${draft.rows?.length ?? 0} is ready.`;
  if (part === "captions" && draft.lines) return `${draft.lines} ${draft.lines === 1 ? "line" : "lines"} changed.`;
  return "A draft is ready.";
}
/** What became of the last press, when it failed; for this draft or the one before it. */
export function failedWords({ answer, failed_note }: PartDraft): string | null {
  const note = answer?.state === "failed" ? (answer.note ?? "") : answer ? null : failed_note;
  return note === null || note === undefined ? null : note.trim() ? `It did not work: ${sentence(note)}` : "It did not work the last time.";
}

export type DraftSaid = { is: "ready" | "failed" | "going" | "left_out"; why: string } | { is: "skipped" };
/** What the draft adds to an open check; null when the check alone says it. A "done" answer leaves the word to the check. */
export function draftSaid(at: CheckDetail, part: Part, out: boolean): DraftSaid | null {
  const has = at.drafts?.[part];
  if (!has || (part === "comment" && !out)) return null;
  const state = has.answer?.state;
  if (state === "queued" || state === "sent") return { is: "going", why: "Going on the video." };
  if (state === "skipped") return { is: "skipped" };
  if (state === "done") return null;
  const failed = failedWords(has);
  if (has.left_out) return { is: "left_out", why: [failed, has.left_out].filter(Boolean).join(" ") };
  if (!has.draft) return null;
  return failed ? { is: "failed", why: failed } : { is: "ready", why: readyWords(part, has.draft) };
}

// ── chapters as he types them ────────────────────────────────────────────────

/** One row as it stands in its two boxes. *added*: a new one that has not found its place yet. */
export interface RowEdit {
  time: string;
  title: string;
  added?: boolean;
}

/** "4:24", "1:04:24". */
export function clock(seconds: number): string {
  const two = (n: number): string => String(n).padStart(2, "0");
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  return `${h ? `${h}:${two(m)}` : m}:${two(seconds % 60)}`;
}
/** The seconds of m:ss or h:mm:ss; null for anything else. */
export function secondsOf(text: string): number | null {
  const at = /^(?:(\d{1,2}):([0-5]\d)|(\d{1,3})):([0-5]\d)$/.exec(text.trim());
  return at ? Number(at[1] ?? 0) * 3600 + Number(at[2] ?? at[3]) * 60 + Number(at[4]) : null;
}

const APART = 10;
export interface RowProblem {
  row: number;
  field: "time" | "title";
  text: string;
}
/** What the server would refuse, each at its row; *all* is about the list as a whole. */
export function chapterProblems(rows: RowEdit[], duration = 0): { rows: RowProblem[]; all: string | null } {
  const found: RowProblem[] = [];
  let before: number | null = null;
  rows.forEach(({ time, title }, row) => {
    const start = secondsOf(time);
    const say = (field: RowProblem["field"], text: string): void => void found.push({ row, field, text });
    if (start === null) say("time", "Write the time as 4:24 or 1:04:24.");
    else if (row === 0 && start !== 0) say("time", "The first chapter starts at 0:00.");
    else if (before !== null && start <= before) say("time", "This time is not after the one above it.");
    else if (before !== null && start < before + APART) say("time", `At least ${APART} seconds after the one above it.`);
    else if (duration && start > duration - APART) say("time", `At least ${APART} seconds before the end, which is at ${clock(duration)}.`);
    before = start ?? before;
    const length = [...title.trim()].length;
    if (!length) say("title", "It needs a title.");
    else if (/[\x00-\x1f\x7f\u2028\u2029]/.test(title)) say("title", "No line break, tab or other control character in a title.");
    else if (length > 100) say("title", `At most 100 characters. This one has ${length}.`);
    else if (/[<>@#]/.test(title)) say("title", "No < > @ or # in a title.");
  });
  return { rows: found, all: rows.length < 3 ? "YouTube needs at least 3 chapters." : rows.length > 30 ? `At most 30 chapters. These are ${rows.length}.` : null };
}

/** The server knows the comment's other rules (its three lines and its links) and names the one that is broken. */
export function commentProblem(text: string): string | null {
  if (!text.trim()) return "The comment is empty.";
  if (text.length > 2000) return `At most 2,000 characters. This one has ${text.length.toLocaleString("en-US")}.`;
  return /[<>`#@]/.test(text) ? "No < > ` # or @ in the comment: YouTube would change them." : null;
}

// ── what he typed ────────────────────────────────────────────────────────────

/** A draft as it is on screen. *from* is the one he reads: a newer one never takes its place by itself. */
export interface Edit {
  from: Draft;
  rows: RowEdit[];
  text: string;
  typed: boolean;
}
/** Per video and part. Outside the view: the Admin Center draws its tabs again, and typed text outlives that too. */
const edits = new Map<string, Edit>();
export const forgetEdits = (): void => edits.clear();

/** What is in the boxes now, to tell later whether he typed since. */
export function editText(video: string, part: Part): string {
  const edit = edits.get(`${video}/${part}`);
  return edit ? JSON.stringify([edit.rows.map((row) => [row.time, row.title]), edit.text]) : "";
}
/** His publish or skip of *draft* was taken: what went, *sent*, is let go. Words of his own that he published stay:
 *  the job can still fail, and the server does not always keep them then. So does what he typed after the press, and
 *  the draft he answered is no newer one to him any more. */
export function answeredWith(video: string, part: Part, draft: Draft, sent: string, published: boolean): void {
  const edit = edits.get(`${video}/${part}`);
  if (!edit) return;
  if (editText(video, part) === sent && !(published && edit.typed)) edits.delete(`${video}/${part}`);
  else edit.from = draft;
}

/** After a lost answer: does the server hold what was sent? The content counts where the view carries it. */
export function landedAs(got: DraftAnswer | null | undefined, answer: DraftAnswer["answer"], sha256: string, content?: DraftContent): boolean {
  if (got?.answer !== answer || got.state === "failed" || got.sha256 !== sha256) return false;
  if (answer !== "publish" || content === undefined || got.content === undefined || got.content === null) return true;
  const plain = (of: DraftContent): string => (typeof of === "string" ? of : JSON.stringify(of.map((row) => [row.start, row.title])));
  return plain(got.content) === plain(content);
}

export function freshEdit(video: string, part: Part, has: PartDraft): Edit {
  const from = has.draft!;
  // After a failed answer: what he sent, not what the box had written.
  const sent = has.answer?.state === "failed" && has.answer.sha256 === from.sha256 ? has.answer.content : null;
  const rows = part === "chapters" && Array.isArray(sent) ? sent : (from.rows ?? []);
  const edit: Edit = { from, rows: rows.map((row) => ({ time: clock(row.start), title: row.title })), text: part === "comment" && typeof sent === "string" ? sent : (from.text ?? ""), typed: !!sent };
  edits.set(`${video}/${part}`, edit);
  return edit;
}
/** What he typed before, else the draft that is there now. */
export function editOf(video: string, part: Part, has: PartDraft): Edit {
  const old = edits.get(`${video}/${part}`);
  return old && (old.typed || old.from.sha256 === has.draft!.sha256) ? old : freshEdit(video, part, has);
}
