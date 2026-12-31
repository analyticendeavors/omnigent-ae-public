// The Accounts band's tiles (2026-12-23, the owner's vote for the Spend tab): one tile per signed-in account,
// in the server's order, with what is left this week, where the week is now, and whether it lasts at this pace.
//
// Why: the rows of bars said how much was used, not whether that is a lot for this day of the week. A fifth used
// on the first day runs out before the reset; the same fifth on the last day is nothing.
//
// The pace is a guess: used so far divided by the time since the window began, carried on in a straight line.
// Under a day into the window it says "Too early to say". A reading older than OLD_READING_MS, or one whose
// window has reset since, says when it was read and nothing about pace: an old number is never shown as fine.

import type { AccountRow, AccountWindow } from "./api";
import type { BandTone, BandWords } from "./board";
import { el } from "./dom";

const HOUR = 3_600_000;
const DAY = 24 * HOUR;
/** The relay posts every five minutes while an account works; past two hours a reading is old. */
export const OLD_READING_MS = 2 * HOUR;
const FULL = 100;
const NEARLY = 90;

const KINDS: Record<AccountRow["harness"], string> = { claude: "Claude", codex: "Codex" };

const timeOf = (iso: string | null | undefined): number | null => {
  const at = iso ? Date.parse(iso) : Number.NaN;
  return Number.isFinite(at) ? at : null;
};

/** "9:12 AM" today, else "Dec 21, 9:12 AM", in the viewer's clock. */
export function clockText(at: number, now: number): string {
  const then = new Date(at);
  const time = then.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (then.toDateString() === new Date(now).toDateString()) return time;
  return `${then.toLocaleDateString([], { month: "short", day: "numeric" })}, ${time}`;
}

export type Pace = { kind: "unknown" | "early" | "lasts" | "over" } | { kind: "out"; at: number };

/** Whether *used* percent of a window that ends at *reset* lasts, carried on in a straight line from its start. */
export function paceOf(used: number, reset: number | null, windowMinutes: number | null, now: number): Pace {
  if (used >= FULL) return { kind: "over" };
  if (reset === null || !windowMinutes || reset <= now) return { kind: "unknown" };
  const start = reset - windowMinutes * 60_000;
  const gone = now - start;
  if (used <= 0 || gone < DAY) return { kind: "early" };
  const end = start + (gone * FULL) / used;
  return end < reset ? { kind: "out", at: end } : { kind: "lasts" };
}

export interface AccountTile {
  name: string;
  kind: string;
  tone: BandTone;
  /** The word at the top right. */
  word: string;
  /** Percent left, or null when nothing says so. */
  left: number | null;
  /** What *left* is left of. */
  of: string;
  used: number;
  /** Where the window is now, 0 to 100, or null. */
  mark: number | null;
  pace: string;
  reset: string;
  /** *label* in words, *text* the amount after it when one is known; null from a server that sends neither. */
  extra: { label: string; text: string; near: boolean } | null;
  /** The quiet line: the plan, the five hour window, the running chats. */
  more: string[];
}

/** The account's money in its own currency: the server counts in the currency's smallest unit. */
function moneyText(minor: number, currency: string): string {
  try {
    new Intl.NumberFormat("en-US", { style: "currency", currency });
  } catch {
    // Not a currency code ("US$"): the amount with the text as it came, in the usual hundredths.
    return `${currency} ${Math.round(minor / 100).toLocaleString("en-US")}`;
  }
  const digits = new Intl.NumberFormat("en-US", { style: "currency", currency }).resolvedOptions().maximumFractionDigits ?? 2;
  const amount = minor / 10 ** digits;
  return new Intl.NumberFormat("en-US", { style: "currency", currency, maximumFractionDigits: 0 }).format(amount);
}

function extraOf(row: AccountRow): AccountTile["extra"] {
  const credits = row.credits;
  if (credits === undefined) return null;
  if (credits === null) return { label: "Extra usage not known", text: "", near: false };
  if (!credits.enabled) return { label: "No extra usage", text: "", near: false };
  const currency = credits.currency || "USD";
  if (credits.used_minor === null || credits.used_minor === undefined) {
    return { label: "Extra usage on, amount not known", text: "", near: (credits.used_percent ?? 0) >= NEARLY };
  }
  const used = moneyText(credits.used_minor, currency);
  const limit = credits.limit_minor ? ` of ${moneyText(credits.limit_minor, currency)}` : "";
  const share = credits.used_percent ?? (credits.limit_minor ? (credits.used_minor / credits.limit_minor) * 100 : 0);
  return { label: "Extra usage", text: `${used}${limit}`, near: share >= NEARLY };
}

const chatsText = (count: number): string => (count ? `${count} running ${count === 1 ? "chat" : "chats"}` : "No running chat");

function fiveHours(window: AccountWindow, now: number): { text: string; full: string; past?: boolean } {
  const reset = timeOf(window.resets_at);
  if (reset !== null && reset <= now) return { text: "5 hours: reset since this reading", full: "", past: true };
  const used = Math.round(window.used_percent);
  const text = `5 hours: ${Math.max(0, FULL - used)}% left${reset === null ? "" : `, resets ${clockText(reset, now)}`}`;
  return { text, full: used >= FULL ? "5 hours used up" : used >= NEARLY ? "5 hours almost used up" : "" };
}

/**
 * What the tile of *row* says at *now*. After a failed refresh *goodAt* is when this page last read the accounts
 * well: the numbers stay, the tile says since when, and none is green.
 */
export function readAccount(row: AccountRow, now: number, goodAt: number | null = null): AccountTile {
  const tile = readFresh(row, now);
  // Without a weekly figure the five hours can still have made it green.
  const says = tile.left !== null || tile.tone !== "idle";
  if (goodAt === null || !says || tile.word === "Old reading") return tile;
  const pace = `Not refreshed since ${clockText(goodAt, now)}`;
  return tile.tone === "ok" ? { ...tile, tone: "idle", word: "Not refreshed", pace } : { ...tile, pace };
}

function readFresh(row: AccountRow, now: number): AccountTile {
  const shared = / \(shared\)$/.test(row.label);
  const window = row.weekly;
  const read = timeOf(row.observed_at);
  const five = row.five_hour ? fiveHours(row.five_hour, now) : null;
  const tile: AccountTile = {
    name: row.label.replace(/ \(shared\)$/, ""),
    kind: KINDS[row.harness] ?? row.harness,
    tone: "idle",
    word: "No reading",
    left: null,
    of: "left this week",
    used: 0,
    mark: null,
    pace: read === null ? "Not read yet" : "This plan sent no weekly limit",
    reset: "",
    extra: extraOf(row),
    more: [
      row.plan ? `Plan ${row.plan}${shared ? ", shared" : ""}` : shared ? "Shared" : "",
      five?.text ?? "",
      row.live_sessions === null ? "" : chatsText(row.live_sessions),
    ].filter(Boolean),
  };
  const old = read !== null && now - read > OLD_READING_MS;
  const since = read === null ? "Not read yet" : `Not read since ${clockText(read, now)}`;
  if (read === null || !window) {
    if (old || five?.past) return { ...tile, word: "Old reading", pace: since };
    if (five && read !== null) return { ...tile, tone: five.full ? "warn" : "ok", word: five.full || "No weekly limit" };
    return tile;
  }
  const reset = timeOf(window.resets_at);
  if (reset !== null && reset <= now) {
    return { ...tile, word: "Old reading", pace: since, reset: `Reset ${clockText(reset, now)}` };
  }
  // Rounded once, so the words, the bar and the state never disagree about 90%.
  const used = Math.min(FULL, Math.max(0, Math.round(window.used_percent)));
  const left = FULL - used;
  const span = window.window_minutes ? window.window_minutes * 60_000 : 0;
  Object.assign(tile, {
    used,
    left,
    mark: reset !== null && span ? Math.min(100, Math.max(0, ((now - (reset - span)) / span) * 100)) : null,
    reset:
      reset === null
        ? ""
        : `Resets ${new Date(reset).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })}`,
  });
  // An old reading is old at any number: a reset handed out early, or a bigger plan, empties a full window.
  if (old) return { ...tile, word: "Old reading", pace: since };
  if (used >= FULL) return { ...tile, tone: "err", word: "Used up", pace: "No room until the reset" };
  if (used >= NEARLY) {
    return { ...tile, tone: "err", word: "Almost used up", pace: `${left}% left until the reset` };
  }
  const pace = paceOf(window.used_percent, reset, window.window_minutes, now);
  const words =
    pace.kind === "out"
      ? `At this pace it runs out ${new Date(pace.at).toLocaleString([], { weekday: "short", hour: "numeric" }).replace(",", "")}`
      : pace.kind === "lasts"
        ? "Lasts until the reset at this pace"
        : pace.kind === "unknown"
          ? "The reset time is not known"
          : "Too early to say";
  if (five?.full) return { ...tile, tone: "warn", word: five.full, pace: words };
  return { ...tile, tone: pace.kind === "out" ? "warn" : "ok", word: pace.kind === "out" ? "Fast week" : "Room left", pace: words };
}

/** The band's state, worst first: no room, then a fast week, then an old reading. The Overview says the same. */
export function accountsWords(rows: AccountRow[], now: number): BandWords {
  if (!rows.length) return { text: "No account yet", tone: "idle" };
  const tiles = rows.map((row) => readAccount(row, now));
  const err = tiles.filter((tile) => tile.tone === "err");
  if (err.length === 1) {
    const word = err[0]!.word.toLowerCase();
    return { text: `${err[0]!.name} ${word}`, short: `1 ${word}`, tone: "err" };
  }
  if (err.length) {
    const nearly = err.filter((tile) => tile.left).length;
    const out = err.length - nearly;
    if (out && nearly) return { text: `${out} out of room, ${nearly} almost used up`, short: `${out} out, ${nearly} nearly`, tone: "err" };
    return { text: nearly ? `${nearly} almost used up` : `${out} out of room`, tone: "err" };
  }
  const five = tiles.filter((tile) => tile.word.startsWith("5 hours"));
  if (five.length) return { text: `${five.length} short of room for now`, short: `${five.length} short now`, tone: "warn" };
  const fast = tiles.filter((tile) => tile.tone === "warn");
  if (fast.length) {
    const text = fast.length === 1 ? `${fast[0]!.name} runs out early` : `${fast.length} run out early`;
    return { text, short: `${fast.length} ${fast.length === 1 ? "runs" : "run"} out early`, tone: "warn" };
  }
  const old = tiles.filter((tile) => tile.tone === "idle").length;
  if (old) return { text: `${old} without a fresh reading`, short: `${old} not fresh`, tone: "warn" };
  return { text: "Room on every account", tone: "ok" };
}

function tileNode(row: AccountRow, now: number, goodAt: number | null): HTMLElement {
  const tile = readAccount(row, now, goodAt);
  const fill = el("i");
  fill.style.width = `${tile.used}%`;
  const mark = tile.mark === null ? null : el("u");
  if (mark) mark.style.left = `${tile.mark}%`;
  const meter =
    tile.left === null
      ? { "aria-hidden": "true" }
      : {
          role: "meter",
          "aria-label": `${tile.name}: used this week`,
          "aria-valuemin": "0",
          "aria-valuemax": "100",
          "aria-valuenow": String(tile.used),
          "aria-valuetext": `${tile.used}% used${tile.mark === null ? "" : `, ${Math.round(tile.mark)}% of the week is over`}`,
        };
  return el(
    "li",
    { class: "sp-box at", "data-tone": tile.tone, "data-harness": row.harness, "data-account": row.account ?? "" },
    el(
      "span",
      { class: "sp-top" },
      el("span", { class: "band-dot", "aria-hidden": "true" }),
      el("span", { class: "sp-lab" }, tile.kind),
      el("span", { class: "sp-lab at-word" }, tile.word),
    ),
    el("b", { class: "at-name" }, tile.name),
    el(
      "span",
      { class: "sp-big" },
      tile.left === null ? "Not known" : `${tile.left}%`,
      " ",
      el("small", {}, tile.of),
    ),
    el("span", { class: "at-week", ...meter }, fill, mark),
    el("span", { class: "sp-mu" }, tile.pace),
    tile.reset ? el("span", { class: "sp-mu" }, tile.reset) : null,
    el(
      "span",
      { class: "at-foot sp-mu" },
      tile.extra
        ? el(
            "span",
            {},
            tile.extra.text ? `${tile.extra.label} ` : tile.extra.near ? el("b", { class: "sp-warn" }, tile.extra.label) : tile.extra.label,
            tile.extra.text ? el("b", { class: tile.extra.near ? "sp-warn" : "" }, tile.extra.text) : null,
          )
        : null,
      tile.more.length ? el("span", { class: "at-more" }, tile.more.join(" \u00b7 ")) : null,
    ),
  );
}

/** The tiles, in the server's order; *goodAt* as in readAccount. */
export function accountTiles(rows: AccountRow[], now: number, goodAt: number | null = null): HTMLElement[] {
  const marked = rows.some((row) => readAccount(row, now).mark !== null);
  return [
    el("ul", { class: "at-tiles", "aria-label": "Accounts" }, ...rows.map((row) => tileNode(row, now, goodAt))),
    ...(marked ? [el("p", { class: "sp-mu at-note" }, "The mark on each bar is today in its week.")] : []),
  ];
}
