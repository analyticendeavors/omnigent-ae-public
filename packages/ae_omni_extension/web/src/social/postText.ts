// What the post screen (post.ts) and New post (socialComposer.ts) share about a post's text and its date: the
// limit, the count, the starter text, New post's "Discard unsaved edits?" question and the Move range. Moved out of the old editor on 2026-12-21.

import { AeRequestError, describeError, type SocialCheck, type SocialSlot } from "../api";
import { button, el, replaceChildren } from "../dom";
import { boldFirstLine, starterText } from "../socialWords";

/** LinkedIn's limit, and the server's. */
export const LIMIT = 3000;
/** The server moves a post only inside this range around now. */
export const RESCHEDULE_BACK_DAYS = 1;
export const RESCHEDULE_AHEAD_DAYS = 120;
const DAY = 86_400_000;
/** The Share button waits this long for the picture before it shares the text only. */
export const IMAGE_WAIT_MS = 8_000;
/** How often an open post with a queued or drafting request is read again (Draft it for me). */
export const DRAFT_POLL_MS = 20_000;

/** The box has a fact check of the post to do, or is doing it. */
export const checking = (check: SocialCheck | null | undefined): boolean => !!check && !["done", "failed", "expired", "lost"].includes(check.state);

export const activeRequest = (slot: SocialSlot): boolean => slot.draft_request?.state === "queued" || slot.draft_request?.state === "claimed";

/** The server itself said no. A timeout, a dropped connection or a gateway's 502 leaves open whether the write went through. */
/** The server knows no such post: it was deleted. */
export const isGone = (error: unknown): boolean => error instanceof AeRequestError && error.status === 404;

export const wasAnswered = (error: unknown): error is AeRequestError => error instanceof AeRequestError && error.status < 502;

/** The idea to ask again with: the whole of it where the server kept it, else its topic. */
export const again = (slot: SocialSlot, topic: string): { topic: string } | { note: string } => {
  const note = slot.draft_request?.note?.trim();
  return note ? { note } : { topic };
};

/** A request that ended without a draft, on a server that asks once more with everything it stored for it. */
export const askedWhole = (slot: SocialSlot): boolean => {
  const req = slot.draft_request;
  return !!req?.picture_style && (req.state === "failed" || req.state === "lost" || req.state === "expired");
};

/** The longer idea that Try again asks with, or "" when the topic was all of it. */
export const retryNote = (slot: SocialSlot): string => {
  const note = slot.draft_request?.note?.trim() ?? "";
  return slot.state === "planned" && requestLine(slot, "UTC")?.action === "retry" && note !== slot.draft_request?.topic ? note : "";
};

/** The owner ended this request: a choice, not a failure. The server keeps it as failed with this reason. */
export const cancelledDraft = (slot: SocialSlot): boolean => slot.draft_request?.state === "failed" && /^you cancelled this draft\b/i.test(slot.draft_request.error ?? "");

/** Why a cancel did not go through. The server says itself when the box has started (409). */
export const cancelFailed = (error: unknown): string => `Could not cancel (${describeError(error)}).${error instanceof AeRequestError && error.status === 409 ? "" : " The box may have started it already."}`;

const CANCELLED = "You cancelled this draft";
/** The row once its request was cancelled, before it is read again: kept for Try again, or gone from an older server. */
export const cancelRow = (slot: SocialSlot): void => {
  const req = slot.draft_request;
  slot.draft_request = req?.picture_style ? { ...req, state: "failed", error: CANCELLED } : null;
  // The server's rule for a post without a text: it is not asked for any more, only an own post keeps its name.
  if (slot.asked && slot.kind !== "own") slot.asked = null;
};

/** What a new request for this post would leave behind of its last one, or "" when that is nothing. */
export const leftBehind = (slot: SocialSlot): string => {
  const req = slot.draft_request;
  if (!req || !askedWhole(slot)) return "";
  // A full list leaves the longer ideas out (null), so only the first line can be shown.
  const rest = req.note === null ? "If your idea was longer than this line, the rest stays only with Try again." : "";
  const refs = req.refs ? `Your ${req.refs === 1 ? "picture stays" : `${req.refs} pictures stay`} only with Try again.` : "";
  return [refs, rest].filter(Boolean).join(" ");
};

/** The editor's line for a draft request, or null when there is nothing to say. *atOnce*: the box is listening now. */
export function requestLine(slot: SocialSlot, tz: string, atOnce = false): { text: string; tone: "info" | "error"; action: "cancel" | "retry" | null } | null {
  const req = slot.draft_request;
  if (!req) return null;
  const what = req.pictures ? "text and pictures" : "text";
  switch (req.state) {
    case "queued":
      return { text: atOnce ? "Queued: drafting starts at once" : "Queued: the box picks this up within 5 minutes", tone: "info", action: "cancel" };
    case "claimed": {
      const started = req.claimed_at ? new Date(req.claimed_at).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone: tz }) : "";
      return { text: `Drafting ${what}${started ? `, started ${started}` : ""}`, tone: "info", action: null };
    }
    case "failed":
      if (cancelledDraft(slot)) return { text: CANCELLED, tone: "info", action: "retry" };
      return { text: `Could not draft: ${req.error ?? "the box gave no reason"}`, tone: "error", action: "retry" };
    case "lost":
      return { text: "Could not draft: the box stopped answering", tone: "error", action: "retry" };
    case "expired":
      return { text: "Expired: the box did not pick this up in a day", tone: "error", action: "retry" };
    default:
      return null;
  }
}

/** Characters the way LinkedIn and the server count them: code points, not UTF-16 units. */
export const countChars = (text: string): number => [...text].length;

/**
 * The text a post with no draft starts with: the starter text, with line 1 in bold for a
 * LinkedIn post (2026-11-07; the "Bold line 1" chip undoes it). A Community post stays plain.
 */
export function initialStarter(slot: SocialSlot, names?: Record<string, string>): string {
  const text = starterText(slot, names);
  return slot.platform === "linkedin" ? boldFirstLine(text) : text;
}

/** "2026-11-10T09:00" in the browser's zone, for a datetime-local input. */
export function localInput(ms: number): string {
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/**
 * Where the Move picker starts: the post's own time, or the next whole hour from *now* when the
 * post is overdue (its old time is outside what the server accepts), kept inside the range.
 */
export function moveDefault(dueMs: number, now: number): number {
  const range = { min: now - RESCHEDULE_BACK_DAYS * DAY, max: now + RESCHEDULE_AHEAD_DAYS * DAY };
  const wanted = dueMs < now ? (Math.floor(now / 3_600_000) + 1) * 3_600_000 : dueMs;
  return Math.min(Math.max(wanted, range.min), range.max);
}

/** The picker's range for *now*. */
export const rescheduleRange = (now: number) => ({
  min: localInput(now - RESCHEDULE_BACK_DAYS * DAY),
  max: localInput(now + RESCHEDULE_AHEAD_DAYS * DAY),
});

/** Why a post link cannot be saved, or null when it is empty or fine. */
export function postUrlProblem(value: string): string | null {
  const url = value.trim();
  if (!url) return null;
  if (!/^https:\/\/\S{1,490}$/.test(url)) return "The post link must start with https:// and have no spaces.";
  return null;
}

/** True while New post holds text that was not saved. */
const isDirty = (host: HTMLElement): boolean => host.dataset.dirty === "1";

/**
 * Run *proceed* at once when nothing is unsaved; otherwise ask first, in *place* beside the button that was
 * pressed. The page is sandboxed with allow-scripts only, so window.confirm is not available.
 */
export function guard(host: HTMLElement, place: HTMLElement, proceed: () => void): void {
  if (!isDirty(host)) {
    proceed();
    return;
  }
  const discard = button("Discard", {
    kind: "danger",
    title: "Throw away the edits you have not saved",
    // The flag stays until the action has worked: a failed Mark posted or Skip keeps the text
    // and the flag (the redraw after a success, or the editor closing, clears them).
    onClick: () => proceed(),
  });
  const keep = button("Keep editing", { title: "Go back to the text", onClick: () => replaceChildren(place, []) });
  replaceChildren(place, [
    el("div", { class: "sv-ed-guard", role: "alert" }, el("span", {}, "Discard unsaved edits?"), discard, keep),
  ]);
}
