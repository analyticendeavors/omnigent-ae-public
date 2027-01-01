// The snooze menu's rows and the words for a snooze's times (2026-12-15, My Task parity). Pure: no drawing,
// covered by test/snoozeChoices.test.ts without a page.
//
// The server decides every preset instant from a choice id on its own clock and the home zone; the page decides
// only which rows show and their labels, when the menu opens, from Date.now() and the answer's `home_tz` (an older
// server has none, so the browser's zone stands in). The rules mirror task-store's menu.js snoozeItems():
// slots at 13:00 and 18:00 that are at least two hours away, Tomorrow AM and PM, This weekend from Monday to
// Thursday, Next Monday (a week on when that is tomorrow) and Next Tuesday the day after it, then Pick a date.

import type { SnoozeChoice } from "./api";
import { addDays, type DayKey, dayKeyOf } from "./calendar";
import { zonedMs } from "./socialComposer";

/** One row of the snooze list: the id the server takes, the words, the muted time on the right and the tooltip. */
export interface SnoozeRow {
  id: SnoozeChoice;
  label: string;
  /** "1:00 PM", "Wed 9:00 AM", "Dec 21, 9:00 AM"; empty for Pick a date. */
  hint: string;
  title: string;
  /** A divider goes above this row. */
  sepBefore: boolean;
}

const HOUR = 3_600_000;
const DAY = 24 * HOUR;
/** A today slot shows only when it is at least this far away (menu.js GAP). */
const GAP_MS = 2 * HOUR;
const WORSE = "It comes back sooner if it gets worse.";
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** *tz* when the browser knows it, else the browser's own zone. */
export function homeZone(tz?: string | null): string {
  if (tz) {
    try {
      new Intl.DateTimeFormat("en-US", { timeZone: tz });
      return tz;
    } catch {
      // An unknown zone name falls through to the browser's.
    }
  }
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

/** 0 for Sunday: the weekday of a calendar day, which does not depend on any zone. */
const weekdayOf = (day: DayKey): number => {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).getUTCDay();
};

/** Whole days from *from* to *to* (both calendar days). */
const daysBetween = (from: DayKey, to: DayKey): number => {
  const ms = (day: DayKey) => {
    const [y, m, d] = day.split("-").map(Number);
    return Date.UTC(y, m - 1, d);
  };
  return Math.round((ms(to) - ms(from)) / DAY);
};

/** "1:00 PM" on *tz*'s clock (a plain space before AM and PM, never the narrow one newer ICU uses). */
export function timeText(ms: number, tz: string): string {
  return new Intl.DateTimeFormat("en-US", { timeZone: homeZone(tz), hour: "numeric", minute: "2-digit" })
    .format(ms)
    .replace(/[  ]/g, " ");
}

/** "Wed", "Dec", "21" of *ms* on *tz*'s calendar. */
function dayWords(ms: number, tz: string): { weekday: string; month: string; date: number } {
  const day = dayKeyOf(ms, homeZone(tz));
  const [, m, d] = day.split("-").map(Number);
  return { weekday: WEEKDAYS[weekdayOf(day)], month: MONTHS[m - 1], date: d };
}

/** "Wed 9:00 AM". */
const weekdayTime = (ms: number, tz: string): string => `${dayWords(ms, tz).weekday} ${timeText(ms, tz)}`;
/** "Dec 21, 9:00 AM". */
const dateTime = (ms: number, tz: string): string => {
  const w = dayWords(ms, tz);
  return `${w.month} ${w.date}, ${timeText(ms, tz)}`;
};
/** "Thu Dec 31, 9:00 AM". */
export const fullText = (ms: number, tz: string): string => `${dayWords(ms, tz).weekday} ${dateTime(ms, tz)}`;

/** "Jan 18", or with its weekday "Mon Jan 18": the day *iso* falls on, on the home clock; "" for no time. */
export function dayText(iso: string | undefined, tz: string, weekday = false): string {
  const at = Date.parse(iso ?? "");
  if (Number.isNaN(at)) return "";
  const w = dayWords(at, tz);
  return `${weekday ? `${w.weekday} ` : ""}${w.month} ${w.date}`;
}

/** The rows the snooze list shows at *now*, labelled on the home clock *tz*. */
export function snoozeOptions(now: number, tz: string): SnoozeRow[] {
  const zone = homeZone(tz);
  const today = dayKeyOf(now, zone);
  const dow = weekdayOf(today);
  const row = (id: SnoozeChoice, label: string, hint: string, sepBefore = false): SnoozeRow => ({
    id,
    label,
    hint,
    title: `Snooze until ${hint}. ${WORSE}`,
    sepBefore,
  });
  const rows: SnoozeRow[] = [];
  const slots = [13, 18].filter((hour) => zonedMs(today, hour, 0, zone) >= now + GAP_MS);
  if (slots.length) {
    const first = zonedMs(today, slots[0], 0, zone);
    rows.push(row(slots[0] === 13 ? "today_1pm" : "today_6pm", "Later today", timeText(first, zone)));
  }
  if (slots.length === 2) {
    const evening = zonedMs(today, 18, 0, zone);
    rows.push(row("today_6pm", "Tonight", timeText(evening, zone)));
  }
  const tomorrow = addDays(today, 1);
  const am = zonedMs(tomorrow, 9, 0, zone);
  const pm = zonedMs(tomorrow, 13, 0, zone);
  rows.push(row("tomorrow_am", "Tomorrow AM", weekdayTime(am, zone), rows.length > 0));
  rows.push(row("tomorrow_pm", "Tomorrow PM", weekdayTime(pm, zone)));
  if (dow >= 1 && dow <= 4) {
    const sat = zonedMs(addDays(today, 6 - dow), 9, 0, zone);
    rows.push(row("weekend", "This weekend", weekdayTime(sat, zone)));
  }
  let toMonday = (8 - dow) % 7 || 7;
  // On a Sunday the coming Monday is tomorrow, which Tomorrow AM already covers.
  if (toMonday === 1) toMonday += 7;
  const monday = zonedMs(addDays(today, toMonday), 9, 0, zone);
  const tuesday = zonedMs(addDays(today, toMonday + 1), 9, 0, zone);
  rows.push(row("next_monday", "Next Monday", dateTime(monday, zone)));
  rows.push(row("next_tuesday", "Next Tuesday", dateTime(tuesday, zone)));
  rows.push({ id: "pick", label: "Pick a date...", hint: "", title: `Choose any date and time. ${WORSE}`, sepBefore: true });
  return rows;
}

/**
 * When a snooze ends, on the home clock: "today 1:00 PM", "Wed 9:00 AM" within the next five days, else
 * "Mon Dec 21, 9:00 AM" (q4-A mockup). Empty for a missing or unreadable time.
 */
export function backText(iso: string | undefined, tz: string, now = Date.now()): string {
  const at = iso ? Date.parse(iso) : Number.NaN;
  if (Number.isNaN(at)) return "";
  const zone = homeZone(tz);
  const days = daysBetween(dayKeyOf(now, zone), dayKeyOf(at, zone));
  if (days === 0) return `today ${timeText(at, zone)}`;
  if (days > 0 && days < 6) return weekdayTime(at, zone);
  return fullText(at, zone);
}

/** When an item was dismissed, on the home clock: "today 8:40 AM", "yesterday", "Sun" within a week, else "Dec 3". */
export function dismissedText(iso: string | undefined, tz: string, now = Date.now()): string {
  const at = iso ? Date.parse(iso) : Number.NaN;
  if (Number.isNaN(at)) return "";
  const zone = homeZone(tz);
  const days = daysBetween(dayKeyOf(at, zone), dayKeyOf(now, zone));
  if (days <= 0) return `today ${timeText(at, zone)}`;
  if (days === 1) return "yesterday";
  const w = dayWords(at, zone);
  return days < 7 ? w.weekday : `${w.month} ${w.date}`;
}

/** Today's calendar day on the home clock, the date input's `min`. */
export const todayKey = (now: number, tz: string): DayKey => dayKeyOf(now, homeZone(tz));

/**
 * The instant a Pick a date choice names: *date* ("2026-12-31") and *time* ("09:00") on the home clock *tz*, as ISO
 * UTC for the server and as words for the confirm button. A time in a DST gap moves by the hour the clock skips and
 * an overlap takes one of its two instants; the words are drawn from the instant, so the button says what is sent.
 * The bounds are the server's: at least a minute away (the page asks for two, so a slow click still passes), at most a year.
 */
export function pickInstant(date: string, time: string, tz: string, now = Date.now()): { iso: string; label: string } | { error: string } {
  const d = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  const t = /^(\d{2}):(\d{2})$/.exec(time);
  if (!d) return { error: "Choose a date." };
  if (!t || +t[1] > 23 || +t[2] > 59) return { error: "Choose a time." };
  const zone = homeZone(tz);
  const ms = zonedMs(date, +t[1], +t[2], zone);
  if (Number.isNaN(ms)) return { error: "Choose a date." };
  if (ms < now + 120_000) return { error: "Pick a time at least two minutes from now." };
  if (ms > now + 366 * DAY) return { error: "Pick a time within a year." };
  return { iso: new Date(ms).toISOString().replace(/\.\d{3}Z$/, "Z"), label: fullText(ms, zone) };
}
