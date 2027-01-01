// The channel report's shapes and words (2026-12-31, the owner's vote 3C: numbers first). Pure functions, no DOM. A
// number the report does not have is left out, never made up.

import type { Filter } from "../social/model";
import { dayName } from "./details";

export interface Numbers {
  views?: number | null;
  hours?: number | null;
  subs?: number | null;
}
export interface ChannelReport extends Numbers {
  gained?: number | null;
  lost?: number | null;
  usual?: Numbers | null;
  ideas?: string[];
}
export interface Report {
  date: string;
  next?: string | null;
  channels: Partial<Record<"ae" | "hc", ChannelReport>>;
  text: string;
  part: number;
  parts: number;
}
export function reportOf(body: unknown): Report | null {
  const at = body as Report | null;
  return at && typeof at.date === "string" && !!at.channels && typeof at.channels === "object" ? at : null;
}

export interface Tile {
  value: string;
  label: string;
  note: string;
  tone: "up" | "down" | "";
}
const whole = (n: number): string => (Math.round(n) || 0).toLocaleString("en-US");
/** Within this many percent of the usual week is about as usual. */
const NEAR = 10;
function against(value: number, usual: number | null | undefined, tail: string): Pick<Tile, "note" | "tone"> {
  if (!usual || usual <= 0) return { note: "", tone: "" };
  const percent = Math.round(((value - usual) / usual) * 100);
  if (!percent) return { note: tail ? "as in the usual week" : "as usual", tone: "" };
  return { note: `${whole(Math.abs(percent))}% ${percent < 0 ? "under" : "over"}${tail}`, tone: Math.abs(percent) < NEAR ? "" : percent < 0 ? "down" : "up" };
}

export function tilesOf(at: ChannelReport): Tile[] {
  const out: Tile[] = [];
  const { views, hours, subs, gained, lost, usual } = at;
  if (typeof views === "number") out.push({ value: whole(views), label: "views", ...against(views, usual?.views, " the usual week") });
  if (typeof hours === "number") out.push({ value: `${whole(hours)} h`, label: "watched", ...against(hours, usual?.hours, out.length ? "" : " the usual week") });
  if (typeof subs === "number") {
    // Against the usual week only when it is far from it: the usual can be zero or less, where a percent says nothing.
    const off = typeof usual?.subs === "number" ? subs - usual.subs : 0;
    const big = Math.abs(off) >= Math.max(Math.abs(usual?.subs ?? 0) * (NEAR / 100), 2);
    const moved = typeof gained === "number" && typeof lost === "number";
    out.push({ value: whole(subs), label: "subscribers", note: big ? `${off > 0 ? "better than" : "under"} the usual ${whole(usual!.subs!)}` : moved ? `${whole(gained)} came, ${whole(lost)} left` : "", tone: big ? (off > 0 ? "up" : "down") : typeof usual?.subs !== "number" && subs < 0 ? "down" : "" });
  }
  return out;
}
export const reportWords = (at: Report): string => `Week to ${dayName(at.date)}${at.next ? `, next one ${dayName(at.next)}` : ""}`;
export const channelsOf = (at: Report, filter: Filter): ("ae" | "hc")[] => (["ae", "hc"] as const).filter((id) => (filter === "all" || filter === id) && at.channels[id]);
