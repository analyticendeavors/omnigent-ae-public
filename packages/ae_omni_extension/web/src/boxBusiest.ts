// The busiest hour of the last day, under the state words of the Box health band (2026-12-23, the owner's vote).
//
// Why: the tiles say how high each reading went, not when the box had the most to do. Load is what says that; the
// heat beside it is that hour's highest. It ranks by each step's mean load (`load1_mean`), not by the chart's peaks:
// an average of peaks can name the wrong hour.
//
// The times come from the history's own end and step and never from this page's clock: the box and the page may be
// minutes apart. Only the word "yesterday" is this page's, from the day the line is drawn on. Nothing is said without enough history, and an hour with a missing reading does not count.

import type { BoxHealthView } from "./api";

const HOUR_MS = 3_600_000;
const QUARTER_MS = HOUR_MS / 4;
/** Less history than this names no busiest hour of a day. */
const MIN_HOURS = 4;

export interface Busiest {
  /** "Busiest 6:45 PM to 7:45 PM", or "Calm all day". */
  head: string;
  /** "Load 41 on average, 99C"; "" on a calm day. */
  facts: string;
}

export function busiestHour(view: BoxHealthView, now: Date = new Date()): Busiest | null {
  const { history, details } = view;
  const end = Date.parse(history?.end ?? "");
  const step = (history?.step_s ?? 0) * 1000;
  if (view.state !== "ok" || Number.isNaN(end) || step <= 0 || !history.load1_mean) return null;
  const per = Math.max(1, Math.round(HOUR_MS / step));
  const load = history.load1_mean;
  const from = Math.max(0, load.length - 24 * per);
  if (load.slice(from).filter((value) => value != null).length < MIN_HOURS * per) return null;
  let best: { at: number; load: number } | null = null;
  for (let at = from; at + per <= load.length; at++) {
    const hour = load.slice(at, at + per).filter((value): value is number => value != null);
    if (hour.length < per) continue;
    const average = hour.reduce((sum, value) => sum + value, 0) / per;
    if (!best || average > best.load) best = { at, load: average };
  }
  if (!best) return null;
  const threads = details.cpu?.threads;
  if (threads && best.load < threads / 4) return { head: "Calm all day", facts: "" };
  // A reading stands for the step that ends at its time; the last one ends at `end`.
  const start = new Date(Math.round((end - (load.length - best.at) * step) / QUARTER_MS) * QUARTER_MS);
  const clock = (at: Date) => at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const yesterday = start.getTime() < new Date(now).setHours(0, 0, 0, 0) ? " yesterday" : "";
  const heat = (history.cpu_c ?? []).slice(best.at, best.at + per).filter((value): value is number => value != null);
  return {
    head: `Busiest ${clock(start)} to ${clock(new Date(start.getTime() + HOUR_MS))}${yesterday}`,
    facts: `Load ${Math.round(best.load)} on average${heat.length ? `, ${Math.round(Math.max(...heat))}C` : ""}`,
  };
}
