// The Needs you activity log as the page reads it (2026-11-16, D2 phase 2): the Done entries and
// the people's actions of the last seven days, from `GET /v1/ae/attention/done`.
//
// A plain module with no drawing. The Activity tab and the rail's "Done today" both read this one
// store, so they can never disagree, and adminShell.ts decides when to read again. "Done" means
// "no longer reported": the server cannot tell a fix from a card that went quiet, and the page
// says so wherever it lists Done entries. An unreadable log is `unreadable`, never an empty day.
//
// 2026-12-23: the Activity tab reads its own three answers (`getLine`), because the one answer above
// is cut to the bridge's size and stopped after three days of a busy week. The numbers of all seven
// days come first, then what people did, then the rows of the days that stand open, one read at a
// time. What was read is kept and read again only when that day's numbers moved.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import {
  type ActivityEvent,
  type ActivityRows,
  AeRequestError,
  type DayAction,
  type DayCount,
  type DayThing,
  type DoneAnswer,
  type DoneItem,
  fetchActivityDays,
  fetchAttentionDone,
  fetchDayActions,
  fetchDayRows,
} from "./api";
import { resetHistories } from "./historyCache";

/** How many days of Done entries the page reads (the route's largest). */
export const ACTIVITY_DAYS = 7;
/** A read this old or younger is not repeated by `loadActivity` unless forced. */
export const ACTIVITY_FRESH_MS = 30_000;

export interface ActivityState {
  /** The newest good answer, or null before any read. */
  data: DoneAnswer | null;
  /** True once the route answered (even with an unreadable log): the page offers the Activity tab. */
  loaded: boolean;
  /** The last read failed; the older answer (if any) stays. */
  error: unknown;
  at: number;
}

let state: ActivityState = { data: null, loaded: false, error: null, at: 0 };
const listeners = new Set<() => void>();
let inflight: Promise<void> | null = null;

const emit = (): void => {
  for (const listener of [...listeners]) listener();
};

export const getActivity = (): Readonly<ActivityState> => state;

export function onActivity(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function resetActivity(): void {
  state = { data: null, loaded: false, error: null, at: 0 };
  listeners.clear();
  inflight = null;
  line = blankLine();
  lineListeners.clear();
  linePump = null;
  again = false;
  wanted = [];
}

/** True when the log could not be read on the server: say so, never "nothing". */
export const unreadable = (data: DoneAnswer | null = state.data): boolean => !!data && data.unknown.length > 0;

/** Read the log (not again within ACTIVITY_FRESH_MS unless *force*); one read at a time. */
export function loadActivity(context: ExtensionContext, force = false, now = Date.now()): Promise<void> {
  if (inflight) return inflight;
  if (!force && state.data && now - state.at < ACTIVITY_FRESH_MS) return Promise.resolve();
  inflight = fetchAttentionDone(context, ACTIVITY_DAYS).then(
    (data) => {
      state = { data, loaded: true, error: null, at: now };
      inflight = null;
      emit();
    },
    (error: unknown) => {
      // A server without the route (or a viewer who may not read it) keeps `loaded` false.
      state = { ...state, error };
      inflight = null;
      emit();
    },
  );
  return inflight;
}

/** The local calendar day of an instant, as YYYY-MM-DD. */
export function dayKey(iso: string | number): string {
  const at = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}`;
}

/** The Done entries that left today (the viewer's local day), newest first. */
export function doneToday(data: DoneAnswer | null, now = Date.now()): DoneItem[] {
  const today = dayKey(now);
  return (data?.items ?? []).filter((item) => dayKey(item.done_at) === today);
}

export interface ActivityDay {
  /** YYYY-MM-DD, local. */
  key: string;
  done: DoneItem[];
  events: ActivityEvent[];
}

/** The last seven days that have anything, newest first, each with its Done entries and events. */
export function activityDays(data: DoneAnswer | null): ActivityDay[] {
  const days = new Map<string, ActivityDay>();
  const day = (iso: string): ActivityDay => {
    const key = dayKey(iso);
    let found = days.get(key);
    if (!found) {
      found = { key, done: [], events: [] };
      days.set(key, found);
    }
    return found;
  };
  for (const item of data?.items ?? []) day(item.done_at).done.push(item);
  for (const event of data?.events ?? []) day(event.at).events.push(event);
  return [...days.values()].sort((a, b) => (a.key < b.key ? 1 : -1));
}

/** "Today", "Yesterday" or "Mon, Nov 16" for a day key. */
export function dayLabel(key: string, now = Date.now()): string {
  if (key === dayKey(now)) return "Today";
  if (key === dayKey(now - 86_400_000)) return "Yesterday";
  const [y, m, d] = key.split("-").map(Number);
  return new Date(y!, (m ?? 1) - 1, d).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
}

const EVENT_WORDS: Record<ActivityEvent["what"], string> = {
  dismissed: "dismissed",
  snoozed: "snoozed",
  woke: "woke",
  restored: "restored",
  "chat-started": "started a chat on",
  assigned: "assigned",
  unassigned: "unassigned",
};

/** "dismissed Bump y": what was done to which item (the item's title when the log has one). */
export function actionText(event: ActivityEvent, sourceName: string): string {
  const what = event.title || `an item in ${sourceName}`;
  if (event.what === "assigned") return `assigned ${what}${event.to ? ` to ${event.to.split("@")[0]}` : ""}`;
  return `${EVENT_WORDS[event.what]} ${what}`;
}

/** "alice dismissed Bump y": the same with who did it. */
export function eventText(event: ActivityEvent, sourceName: string): string {
  if (event.what === "unassigned" && event.by === "system") {
    return `${event.title || `an item in ${sourceName}`} was unassigned because it left the list`;
  }
  return `${event.by ? event.by.split("@")[0] : "Someone"} ${actionText(event, sourceName)}`;
}

// ── the line of time (2026-12-23) ───────────────────────────────────────────

/** Rows of one day, or the actions of the week, as last read. */
export interface Held<T> {
  /** The numbers they were read for: other numbers mean a new read. */
  sig: string;
  rows: T[];
  /** Older rows the server still has and the page did not get (0 unless a read ran away). */
  more: number;
  /** When they were read. */
  at: number;
  /** The newest read failed; `rows` are the ones before it (none when `at` is 0). */
  error: unknown;
}

export interface LineState {
  /** The seven days in numbers, newest first; null before the first good read. */
  days: DayCount[] | null;
  /** The zone the days are in. */
  tz: string;
  /** The zone asked for, when the server did not know it and counted in UTC. */
  refusedTz: string | null;
  me: string;
  /** What this viewer may see, as the server names it. */
  view: string;
  /** When `days` was read (0 before). */
  at: number;
  /** The newest read of the numbers failed; the older ones stay. */
  error: unknown;
  /** The newest read said the server's log is unreadable; the older numbers stay. */
  unknown: boolean;
  /** This server has no such reads (it is older than the page): the tab lists `getActivity()`. */
  missing: boolean;
  actions: Held<DayAction> | null;
  rows: ReadonlyMap<string, Held<DayThing>>;
}

/** The viewer's zone as the browser names it; empty when it names none. */
const localZone = (): string => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  } catch {
    return "";
  }
};

const blankLine = (): LineState => ({
  days: null,
  tz: localZone() || "UTC",
  refusedTz: null,
  me: "",
  view: "",
  at: 0,
  error: null,
  unknown: false,
  missing: false,
  actions: null,
  rows: new Map(),
});

let line: LineState = blankLine();
const lineListeners = new Set<() => void>();
let linePump: Promise<void> | null = null;
/** Something asked for the numbers while a read was on its way. */
let again = false;
/** The days that stand open, in the order they are read. */
let wanted: string[] = [];
/** Most pages one list is read in: the log's own limit fits in fewer. */
const MAX_PAGES = 30;

export const getLine = (): Readonly<LineState> => line;

export function onLine(listener: () => void): () => void {
  lineListeners.add(listener);
  return () => lineListeners.delete(listener);
}

function setLine(next: Partial<LineState>): void {
  line = { ...line, ...next };
  for (const listener of [...lineListeners]) listener();
}

const actionSig = (days: readonly DayCount[]): string => days.map((d) => `${d.day}:${d.you}:${d.others}`).join(" ");
const daySig = (day: DayCount): string => `${day.left} ${JSON.stringify(day.things)}`;

/** A pull request is one thing whatever its kind (the server's attention_days.thing_of). */
export const thingOf = (id: string): string => id.replace(/^(git|git-mine:[^:]+):pr-(?:ready|failing|update):(?=.+(?:#\d+|~[0-9a-f]{8})$)/, "$1:pr:");

class LogUnreadable extends Error {}

/** How often a list that moved while its parts were read is started again, before that is a failed read. */
const MAX_STARTS = 4;

/**
 * Every part of one list, newest first. The parts fit together only while the list stays the same: a thing
 * that leaves again between two of them moves from the old end to the top, and would be in neither. So a
 * list that moved is read from its top again.
 */
async function readAll<T>(read: (oldest: number | null) => Promise<ActivityRows<T>>): Promise<{ rows: T[]; more: number }> {
  let rows: T[] = [];
  let more: number | null = null;
  let rev = "";
  let starts = 1;
  for (let page = 0; page < MAX_PAGES && more !== 0; page++) {
    const answer: ActivityRows<T> = await read(more);
    if (answer.unknown.length) throw new LogUnreadable(answer.unknown.join(". "));
    if (more !== null && answer.rev !== rev) {
      if (++starts > MAX_STARTS) throw new Error("The list kept changing while it was read");
      rows = [];
      more = null;
      page = -1;
      continue;
    }
    rev = answer.rev;
    rows = [...rows, ...answer.rows];
    if (!answer.rows.length) return { rows, more: answer.more };
    more = answer.more;
  }
  return { rows, more: more ?? 0 };
}

async function readNumbers(context: ExtensionContext): Promise<void> {
  const asked = localZone();
  try {
    const answer = await fetchActivityDays(context, asked);
    if (answer.unknown.length) {
      setLine({ unknown: true, error: null, missing: false });
      return;
    }
    const moved = answer.tz !== line.tz;
    // Another viewer, or other sources: what was read before is not theirs to see, whatever the totals say.
    const other = line.at > 0 && (answer.me !== line.me || answer.view !== line.view);
    if (other) resetHistories();
    setLine({
      ...(other ? { actions: null } : {}),
      days: answer.days,
      tz: answer.tz,
      refusedTz: answer.tz === asked ? null : asked || "none",
      me: answer.me,
      view: answer.view,
      at: Date.now(),
      error: null,
      unknown: false,
      missing: false,
      // Another zone cuts the days elsewhere; a day that is out of the window is not kept.
      rows: new Map([...line.rows].filter(([day]) => !moved && !other && answer.days.some((d) => d.day === day))),
    });
  } catch (error) {
    // 404: a server from before these reads. Any other failure keeps what was read.
    if (error instanceof AeRequestError && error.status === 404) setLine({ missing: true, error: null });
    else setLine({ error });
  }
}

async function readActions(context: ExtensionContext, sig: string): Promise<void> {
  try {
    const { rows, more } = await readAll((oldest) => fetchDayActions(context, line.tz, oldest));
    setLine({ actions: { sig, rows, more, at: Date.now(), error: null } });
  } catch (error) {
    setLine({ actions: { rows: [], more: 0, at: 0, ...line.actions, sig, error } });
  }
}

async function readDay(context: ExtensionContext, day: string, sig: string): Promise<void> {
  const put = (held: Held<DayThing>): void => setLine({ rows: new Map(line.rows).set(day, held) });
  try {
    const { rows, more } = await readAll((oldest) => fetchDayRows(context, day, line.tz, oldest));
    put({ sig, rows, more, at: Date.now(), error: null });
  } catch (error) {
    put({ rows: [], more: 0, at: 0, ...line.rows.get(day), sig, error });
  }
}

/** The next read that is due, or null. A read that failed waits for the next `loadLine`. */
function nextRead(context: ExtensionContext): (() => Promise<void>) | null {
  if (again) {
    again = false;
    return () => readNumbers(context);
  }
  const { days, missing, unknown, error } = line;
  if (!days || missing || unknown || error) return null;
  const actions = actionSig(days);
  if (line.actions?.sig !== actions) return () => readActions(context, actions);
  for (const key of wanted) {
    const day = days.find((d) => d.day === key);
    if (day && line.rows.get(key)?.sig !== daySig(day)) return () => readDay(context, key, daySig(day));
  }
  return null;
}

function pumpLine(context: ExtensionContext): Promise<void> {
  if (linePump) return linePump;
  const first = nextRead(context);
  if (!first) return Promise.resolve();
  linePump = (async () => {
    try {
      for (let read: (() => Promise<void>) | null = first; read; read = nextRead(context)) await read();
    } finally {
      linePump = null;
    }
  })();
  return linePump;
}

/** Read the numbers again, then whatever they or an earlier failure make due. One read at a time. */
export function loadLine(context: ExtensionContext): Promise<void> {
  again = true;
  // What failed is due again: its numbers alone would not say so.
  if (line.actions?.error) line = { ...line, actions: { ...line.actions, sig: "" } };
  if ([...line.rows.values()].some((held) => held.error)) {
    line = { ...line, rows: new Map([...line.rows].map(([day, held]) => [day, held.error ? { ...held, sig: "" } : held])) };
  }
  return pumpLine(context);
}

/** The days that stand open: their rows are read one after the other, and kept current. */
export function wantDays(context: ExtensionContext, days: readonly string[]): void {
  wanted = [...days];
  void pumpLine(context);
}

/** The calendar day of an instant in *tz*, as YYYY-MM-DD. */
export function dayIn(at: string | number, tz: string): string {
  const parts = new Intl.DateTimeFormat("en-US", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date(at));
  const part = (type: string): string => parts.find((p) => p.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")}`;
}

/** The day before *day*, whatever the clocks did in between. */
export const dayBefore = (day: string): string => new Date(Date.parse(`${day}T12:00:00Z`) - 86_400_000).toISOString().slice(0, 10);
