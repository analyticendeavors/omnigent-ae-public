// The livestream schedule's data and words (2026-12-11, the Social tab, PR 4 of the Social tab plan).
//
// A plain module with no drawing: the shapes `GET /v1/ae/livestreams` and `GET /v1/ae/livestreams/slot/{key}`
// answer (ae_omni_policies/livestreams.py), the words a row says, the colour of each step square, the
// link allow-list, and what a tick sends. view.ts and detail.ts draw from these; test/livestreams.test.ts
// covers them without a page.
//
// Why a module of its own: the schedule is drawn twice, in the Admin Center's Social tab and on the
// streams site (PR 5), each with its own way to reach the server (the Adapter below). Nothing here knows
// which page it is on.
//
// Guest text is third-party text (names, mail subjects and previews, a summary written from mail). It is
// only ever set as text: this module never builds markup, and summaryBlocks splits a summary into
// paragraphs and "- " bullets for the page to build as nodes. Links come only from `web_link` and
// `youtube_url`, and only when safeHref passes them (https on a short list of hosts the server already
// checked; checked again here).

export type Channel = "ae" | "hc";
// "placeholder" is a calendar event with no guest; "no_guest" is no event at all. "done" is a past stream
// whose wrap-up was ticked by hand: it stays listed, dimmed, so the tick can be taken back. A canceled
// stream is the skip tick and arrives as "skipped" (the server dropped "canceled" on 2026-12-11); any
// state word this list does not know draws as an empty, muted slot.
export type SlotState = "booked" | "no_guest" | "placeholder" | "skipped" | "wrapup" | "done";
export type StepId = "guest" | "content" | "test" | "event" | "host" | "promo" | "wrapup";
export type StepStatus = "done" | "due" | "late" | "todo" | "na";
export type Host = "reid" | "steve" | "joint";

/** A task a person does (the server's livestreams.TASKS). */
export type TaskId = "content-request" | "content" | "test" | "event" | "host" | "promo-reid" | "promo-steve" | "paid-promotion";

export interface Step {
  id: StepId;
  label: string;
  status: StepStatus;
}

export interface Slot {
  key: string;
  channel: Channel;
  date: string;
  weekday: string;
  start: string | null;
  /** Days from today; negative is past. */
  days: number;
  guest: string | null;
  title: string | null;
  state: SlotState;
  dim: boolean;
  steps: Step[];
  /** The tasks due or late now, by id: what the row counts and the detail's Open now lists. A page newer than its server gets none. */
  open?: TaskId[];
  next: string;
}

export interface LivestreamList {
  /** Null when the schedule was never read. */
  read_at: string | null;
  stale: boolean;
  error: string | null;
  site_url: string | null;
  slots: Slot[];
}

/** The answer of a card that is off, not set up, or a server without the route yet (404). */
export interface LivestreamsOff {
  off: true;
}

export type LivestreamsAnswer = LivestreamList | LivestreamsOff;

export interface FieldState {
  value: unknown;
  source: "override" | "pipeline";
  by?: string;
  at?: string;
}

export interface EmailMessage {
  at: string;
  direction: "in" | "out";
  subject: string;
  preview: string;
  web_link: string | null;
}

export interface SlotDetail extends Slot {
  guest_email: string | null;
  youtube_url: string | null;
  host: Host | null;
  fields: Record<string, FieldState>;
  equipment_test_date: string | null;
  event_found: boolean;
  streamyard_found: boolean;
  drafts: { reid: string | null; steve: string | null };
  content_request_template: string | null;
  equipment_test_template: string | null;
  content_deadline: string | null;
  email: {
    summary: string | null;
    last_reply_at: string | null;
    messages: EmailMessage[];
    clipped: number;
  };
}

/** The nine fields a tick or the host control may set (the server refuses any other with a 400). */
export type Field =
  | "host"
  | "skip"
  | "contentRequestSent"
  | "contentReceived"
  | "equipmentTest"
  | "linkedinReidPosted"
  | "linkedinStevePosted"
  | "adRun"
  | "blogPublished";

export type FieldValue = boolean | Host | null;

/**
 * How a page reaches the server and the device. The Admin Center's goes through the extension
 * bridge (card.ts); the streams site (PR 5) brings its own. Every call rejects on failure.
 */
export interface Adapter {
  list(): Promise<LivestreamsAnswer>;
  slot(key: string): Promise<SlotDetail | LivestreamsOff>;
  set(key: string, field: Field, value: FieldValue): Promise<SlotDetail | LivestreamsOff>;
  /** *html* goes on the clipboard beside the text: LinkedIn drops the blank lines of plain text. */
  copy(text: string, html?: string): Promise<boolean>;
  /** Open an allowed link outside the page; rejects when the host refuses. */
  open(url: string): Promise<void>;
  /** A failure in a few words. */
  describe(error: unknown): string;
}

export const isOff = (answer: unknown): answer is LivestreamsOff => !!answer && (answer as LivestreamsOff).off === true;

// ── rows ────────────────────────────────────────────────────────────────────

export const STEP_IDS: readonly StepId[] = ["guest", "content", "test", "event", "host", "promo", "wrapup"];

/** The square's class for a step's status: green done, amber due, red late, outline not needed, grey to do. */
export function squareClass(status: StepStatus): "ok" | "due" | "late" | "na" | "" {
  switch (status) {
    case "done":
      return "ok";
    case "due":
      return "due";
    case "late":
      return "late";
    case "na":
      return "na";
    default:
      return "";
  }
}

const STATUS_WORDS: Record<StepStatus, string> = {
  done: "done",
  due: "due",
  late: "late",
  todo: "to do",
  na: "not needed",
};

/** A square's accessible name and tooltip: "Content received: due". */
export const stepName = (step: Step): string => `${step.label}: ${STATUS_WORDS[step.status] ?? step.status}`;

/** The open count's colour: red when a step is late, else amber. */
export const openTone = (slot: Slot): "late" | "due" => (slot.steps?.some((step) => step.status === "late") ? "late" : "due");

/** Exactly seven steps in the contract's order; a missing one reads "not needed". */
export function sevenSteps(steps: readonly Step[] | undefined): Step[] {
  return STEP_IDS.map((id) => steps?.find((step) => step.id === id) ?? { id, label: id, status: "na" as const });
}

const EMOJI = /[\p{Extended_Pictographic}\u{1F1E6}-\u{1F1FF}\u{1F3FB}-\u{1F3FF}\u{200D}\u{FE0F}]/gu;

/**
 * A guest's name out of what the schedule holds, which can be a whole calendar title: without "Canceled:", emoji, a
 * channel mark (AE or HC with its colon or dash) at either end, or words in parentheses at the end. "" when none is left.
 */
export function guestName(raw: string): string {
  let name = raw.replace(EMOJI, " ");
  for (let before = ""; before !== name; ) {
    before = name;
    name = name
      .trim()
      .replace(/^cancell?ed\s*:/i, "")
      .replace(/^(?:AE|HC)(?:\s*:|\s*[-\u2013\u2014]\s+|$)/, "")
      .replace(/(?:\s*:\s*|\s+[-\u2013\u2014]\s*)(?:AE|HC)$/, "")
      .replace(/\([^()]*\)$/, "")
      .replace(/^[\s:]+|[\s:]+$/g, "");
  }
  return name.replace(/\s+/g, " ");
}

/**
 * The guest as every place shows them (the rows, the stream's head, the left list, the calendar), or why there is
 * none; *full* is for the hover: the schedule's own words when the name leaves some of them out.
 */
export function shownGuest(slot: Slot): { text: string; full: string } {
  if (slot.guest) {
    const text = guestName(slot.guest) || "Guest not named";
    return { text, full: slot.guest };
  }
  if (slot.state === "placeholder") return { text: "No guest", full: "No guest, only a placeholder on the calendar" };
  const booked = slot.state === "booked" || slot.state === "wrapup" || (slot.state === "done" && slot.steps?.find((step) => step.id === "guest")?.status === "done");
  const text = booked ? "Guest not named" : "No guest";
  return { text, full: text };
}

/**
 * The guest column: the guest's name, or why there is none. *tone* colours an empty slot by how urgent booking is
 * (its guest step late or due); a past, skipped or placeholder slot is muted. A booked stream whose guest has no
 * name in the schedule says so: it is not an empty slot.
 */
export function guestCell(slot: Slot): { text: string; full: string; tone: "" | "late" | "due" | "muted" } {
  const guest = shownGuest(slot);
  if (guest.text !== "No guest") return { ...guest, tone: isPast(slot) ? "muted" : "" };
  const step = slot.steps?.find((entry) => entry.id === "guest")?.status;
  return { ...guest, tone: !isPast(slot) && (step === "late" || step === "due") ? step : "muted" };
}

/** The stream's day has passed, so its wrap-up has started. */
export const hasAired = (slot: Slot): boolean => slot.days < 0;

/** Streams that wait under "past or skipped": all but the coming ones and one that still owes its wrap-up. */
export const isPast = (slot: Slot): boolean => slot.state !== "wrapup" && (slot.dim || slot.days < 0 || ["done", "skipped", "canceled"].includes(slot.state));

/** A state the schedule has no rule for ("canceled") as a word; empty for the known ones that need none. */
export function stateWord(slot: Slot): string {
  if (["booked", "no_guest", "placeholder", "wrapup"].includes(slot.state)) return "";
  const word = String(slot.state).replace(/_/g, " ");
  return word.charAt(0).toUpperCase() + word.slice(1);
}

/** The one word at a row's end: "3 open", "Book", "Later", "On track", "Wrap up", "Done" or "Skipped". */
export function rowWord(slot: Slot): { text: string; tone: "late" | "due" | "muted" } {
  if (slot.open?.length) return { text: `${slot.open.length} open`, tone: openTone(slot) };
  if (slot.state === "wrapup") return { text: "Wrap up", tone: "muted" };
  if (stateWord(slot)) return { text: stateWord(slot), tone: "muted" };
  if (slot.days < 0) return { text: "Past", tone: "muted" };
  if (slot.state === "booked") return { text: "On track", tone: "muted" };
  const guest = slot.steps?.find((step) => step.id === "guest")?.status;
  return guest === "late" || guest === "due" ? { text: "Book", tone: guest } : { text: "Later", tone: "muted" };
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function dateParts(date: string): { year: number; month: number; day: number } | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  if (!match) return null;
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (month < 1 || month > 12 || day < 1 || day > 31) return null;
  return { year: Number(match[1]), month, day };
}

/** "Dec 17" from "2026-12-17"; the raw text when it does not parse. */
export function shortDate(date: string): string {
  const parts = dateParts(date);
  return parts ? `${MONTHS[parts.month - 1]} ${parts.day}` : date;
}

/** "Thu, Dec 17, 9:30 AM PT": the open stream's day and time. */
export function longDate(slot: Pick<Slot, "weekday" | "date" | "start">): string {
  const day = `${slot.weekday ? `${slot.weekday}, ` : ""}${shortDate(slot.date)}`;
  return slot.start ? `${day}, ${slot.start}` : day;
}

/** "in 8 days", "tomorrow", "today", "yesterday", "3 days ago". */
export function daysText(days: number): string {
  if (!Number.isFinite(days)) return "";
  if (days === 0) return "today";
  if (days === 1) return "tomorrow";
  if (days === -1) return "yesterday";
  return days > 0 ? `in ${days} days` : `${-days} days ago`;
}

/** Wrap-up slots first, then date order (the server sends date order; this keeps it if it ever does not). */
export function orderSlots(slots: readonly Slot[]): Slot[] {
  return slots
    .map((slot, index) => ({ slot, index }))
    .sort((a, b) => {
      const wrap = Number(b.slot.state === "wrapup") - Number(a.slot.state === "wrapup");
      if (wrap) return wrap;
      if (a.slot.date !== b.slot.date) return a.slot.date < b.slot.date ? -1 : 1;
      return a.index - b.index;
    })
    .map((entry) => entry.slot);
}

/** The row selected when nothing else is: the first upcoming booked slot, else the first upcoming, else the first. */
export function defaultKey(slots: readonly Slot[]): string | null {
  const upcoming = slots.filter((slot) => slot.days >= 0);
  return (
    upcoming.find((slot) => slot.state === "booked")?.key ??
    upcoming.find((slot) => !slot.dim)?.key ??
    slots[0]?.key ??
    null
  );
}

/** "8:15 AM" for an ISO time; empty when it does not parse. */
export function clockText(iso: string | null | undefined): string {
  const at = iso ? Date.parse(iso) : Number.NaN;
  if (Number.isNaN(at)) return "";
  return new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

/** "Dec 7, 2026" style date for an ISO time or a YYYY-MM-DD date; empty when it does not parse. */
export function dayText(iso: string | null | undefined): string {
  if (!iso) return "";
  const plain = dateParts(iso);
  if (plain) return `${MONTHS[plain.month - 1]} ${plain.day}`;
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return "";
  return new Date(at).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** "Wed, Dec 16" for an email's time; the time as sent when it does not parse. */
export function longDayText(iso: string): string {
  const at = Date.parse(iso);
  return Number.isNaN(at) ? iso : new Date(at).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
}

/** The schedule's health for the rail: red when a coming slot has a late step, amber when one is due. */
export function scheduleHealth(slots: readonly Slot[]): { late: number; due: number } {
  let late = 0;
  let due = 0;
  for (const slot of slots) {
    if (slot.dim) continue;
    const steps = slot.steps ?? [];
    if (steps.some((step) => step.status === "late")) late++;
    else if (steps.some((step) => step.status === "due")) due++;
  }
  return { late, due };
}

// ── links ───────────────────────────────────────────────────────────────────

/** The hosts a link may go to (the server's own list; checked again here). */
export const LINK_HOSTS: ReadonlySet<string> = new Set([
  "outlook.office.com",
  "outlook.office365.com",
  "outlook.live.com",
  "youtube.com",
  "www.youtube.com",
  "youtu.be",
  "app.hubspot.com",
  "studio.youtube.com",
]);

/** An https link on an allowed host, as the browser reads it, with no userinfo or port; else null. */
export function safeHref(raw: unknown): string | null {
  if (typeof raw !== "string" || !raw || raw.length > 2000 || raw.includes("\\")) return null;
  for (const ch of raw) {
    const code = ch.charCodeAt(0);
    if (code <= 0x20 || code === 0x7f) return null;
  }
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  if (url.protocol !== "https:" || url.username || url.password || url.port) return null;
  return LINK_HOSTS.has(url.hostname.toLowerCase()) ? url.href : null;
}

const YOUTUBE_ID = /^[A-Za-z0-9_-]{11}$/;

/**
 * A Studio edit address counts too, and becomes the watch page. The host opens only three YouTube shapes (aeExternalUrls.ts, isAeYoutubeVideoUrl): watch?v=<id>,
 * live/<id> and youtu.be/<id>, with nothing else in the address. A live page stays a live page; every
 * other video address the server sends (youtube.com or youtu.be, with or without a time,
 * a playlist or a tracking parameter) becomes the bare watch page. Anything without an 11 character
 * video id gets no button.
 */
export function youtubeHref(raw: unknown): string | null {
  const href = safeHref(raw);
  if (!href) return null;
  const url = new URL(href);
  const host = url.hostname.toLowerCase();
  const path = url.pathname.split("/").filter(Boolean);
  let id: string | null = null;
  let live = false;
  if (host === "youtu.be") id = path.length === 1 ? path[0] ?? null : null;
  else if (host === "youtube.com" || host === "www.youtube.com") {
    if (path.length === 1 && path[0] === "watch") id = url.searchParams.get("v");
    else if (path.length === 2 && path[0] === "live") {
      id = path[1] ?? null;
      live = true;
    }
  } else if (host === "studio.youtube.com" && path.length === 3 && path[0] === "video" && path[2] === "edit") id = path[1] ?? null;
  if (!id || !YOUTUBE_ID.test(id)) return null;
  return live ? `https://www.youtube.com/live/${id}` : `https://www.youtube.com/watch?v=${id}`;
}

// ── the summary as blocks ───────────────────────────────────────────────────

export type SummaryBlock = { kind: "p"; text: string } | { kind: "ul"; items: string[] };

/**
 * A summary split into paragraphs (blank lines) and "- " bullet lists, as plain strings. No markdown
 * is read: "**", "[x](y)" and tags stay as the characters they are.
 */
export function summaryBlocks(text: string | null | undefined): SummaryBlock[] {
  if (!text) return [];
  const blocks: SummaryBlock[] = [];
  let para: string[] = [];
  let list: string[] | null = null;
  const flushPara = () => {
    if (para.length) blocks.push({ kind: "p", text: para.join(" ") });
    para = [];
  };
  const flushList = () => {
    if (list?.length) blocks.push({ kind: "ul", items: list });
    list = null;
  };
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) {
      flushPara();
      flushList();
      continue;
    }
    const bullet = /^[-*•]\s+(.*)$/.exec(line);
    if (bullet) {
      flushPara();
      (list ??= []).push(bullet[1]!);
      continue;
    }
    flushList();
    para.push(line);
  }
  flushPara();
  flushList();
  return blocks;
}

// ── ticks ───────────────────────────────────────────────────────────────────

/** A field's state, or a pipeline false when the answer does not carry it. */
export function fieldOf(detail: SlotDetail, field: Field): FieldState {
  return detail.fields?.[field] ?? { value: field === "host" ? detail.host : false, source: "pipeline" };
}

export const isOn = (state: FieldState): boolean => state.value === true;

/**
 * Whether a tick can be changed by hand. A pipeline-detected true stays (Reid's call: pipeline trues
 * are sticky); everything else can be ticked or taken back.
 */
export const canToggle = (state: FieldState): boolean => !(state.source === "pipeline" && state.value === true);

/**
 * What a click on a tick sends. Ticking sends true. Taking back a tick set by hand sends null, which
 * clears the override and restores the pipeline's own value (false, since a pipeline true never
 * reaches here); a false that was set by hand also goes back to the pipeline with null.
 */
export function toggleValue(state: FieldState): FieldValue {
  if (state.source === "override") return null;
  return !isOn(state);
}

/** The host after a click on *host*: the same host as the pipeline's own goes back with null. */
export function hostValue(detail: SlotDetail, host: Host): FieldValue {
  const state = fieldOf(detail, "host");
  if (state.source === "override" && state.value === host) return null;
  return host;
}

/**
 * The detail as it would read after a write, before the server answers (the optimistic draw). null
 * clears the override; the pipeline's value is unknown here, so a cleared boolean reads false.
 */
export function applyLocal(detail: SlotDetail, field: Field, value: FieldValue, by = "you"): SlotDetail {
  const fields = { ...(detail.fields ?? {}) };
  if (value === null) {
    fields[field] = { value: field === "host" ? detail.host : false, source: "pipeline" };
  } else {
    fields[field] = { value, source: "override", by, at: new Date().toISOString() };
  }
  const next: SlotDetail = { ...detail, fields };
  if (field === "host" && value !== null) next.host = value as Host;
  return next;
}

/** "set by pat" under a tick a person set (an address without its @ part; *whole* gives all of it, for the hover); empty for the pipeline's own. */
export function setByText(state: FieldState, whole = false): string {
  if (state.source !== "override") return "";
  return state.by ? `set by ${whole ? state.by : state.by.split("@")[0] || state.by}` : "set by hand";
}

/** The words a failed write says (the tick is already back as it was). */
export function failText(label: string, reason: string): string {
  return `Could not save "${label}": ${reason}. Nothing changed; try again.`;
}

/** The list's slot after a detail answer: the row-level fields of the detail. */
export function rowOf(detail: SlotDetail): Slot {
  const { key, channel, date, weekday, start, days, guest, title, state, dim, steps, open, next } = detail;
  return { key, channel, date, weekday, start, days, guest, title, state, dim, steps, open, next };
}

/** A slot key the server accepts: `ae-2026-12-17` or `hc-2026-12-11`. */
export const isSlotKey = (key: unknown): key is string => typeof key === "string" && /^(ae|hc)-\d{4}-\d{2}-\d{2}$/.test(key);
