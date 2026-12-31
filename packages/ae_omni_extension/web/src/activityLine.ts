// The Activity tab as one line of time (2026-12-23, the owner's vote C): the last seven days, newest
// first, with what the viewer did in the same line.
//
// Today and yesterday stand open and every earlier day is one line that opens on a press. One thing is
// one row a day ("12 times"); a pull request is one thing whether it was behind, failing or ready. The
// buttons on top show one area, or what the viewer did. A press on a row shows that thing's history and
// the ways on: GitHub, the tab it belongs to, the chat it was given to.
//
// The numbers and the rows are activityStore.ts's (`getLine`); this file only draws. A read never
// rebuilds the page: every node is kept by its key and changed in place, so an open row, the focus and
// the place on the screen survive it. What the reader chose (the button, the open days, the open row)
// is kept while the page is open, also when the tabs are drawn again, and is not saved.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { actionText, dayBefore, dayIn, eventText, getLine, type Held, type LineState, loadLine, onLine, thingOf, wantDays } from "./activityStore";
import { type AttentionEvent, type AttentionHistory, type AttentionSource, AeRequestError, type DayAction, type DayCount, type DayThing, describeError, fetchAttentionHistory } from "./api";
import { GROUPS } from "./attention";
import { getAttention, onAttention, SOURCE_NAMES } from "./attentionStore";
import { type Child, el, focusedControl, replaceChildren, restoreFocus } from "./dom";
import { askHistory, forgetHistory, HISTORY_TTL_MS, histories, keepHistory } from "./historyCache";
import { chevronDownIcon, chevronRightIcon, externalLinkIcon, pulseIcon } from "./icons";
import { AREA_OF, areaLabel, sinceText } from "./needsModel";
import { OPEN_LABEL, openOrShow } from "./openLink";
import { type DomainId, registerRefresh } from "./tiles";

export interface LineHooks {
  context: ExtensionContext;
  openTab: (area: DomainId) => void;
  hasTab: (area: DomainId) => boolean;
}

/** An area on the line. Home security has its own, as in the drawing; its card is on the Box tab. */
type AreaKey = DomainId | "home";
type Filter = "all" | "you" | AreaKey;

const AREAS: readonly AreaKey[] = ["ship", "social", "box", "home", "cloud", "money"];
const areaName = (area: AreaKey): string => (area === "home" ? "Home" : areaLabel(area));
const areaOf = (source: AttentionSource): AreaKey | null => (source === "home" ? "home" : (AREA_OF[source] ?? null));

/** Rows of a day before its "more" button: wide, and on a phone. */
const FIRST = { today: [12, 9], before: [7, 4] } as const;
/** A page this narrow is a phone (activity.css has the same number). */
const PHONE = 460;
/** Numbers older than this say so, even when no read failed (a sleeping laptop, a hung server). */
export const LINE_STALE_MS = 10 * 60_000;
/** A history of more lines than this shows its newest ones and a button for every step. */
const STEPS_MAX = 10;
/** This many times listed and left in a row are one line. */
const FOLD_MIN = 3;
const TICK_MS = 30_000;
/** While the tab shows, the numbers are read every second tick (a little less, so none is missed by a hair);
 *  rows only when their day's numbers moved. */
const READ_MS = 2 * TICK_MS - 5_000;
/** A read this young may still answer: old numbers are not called old yet. */
const READING_MS = 15_000;

const plural = (n: number): string => n.toLocaleString();

// ── what the reader chose ───────────────────────────────────────────────────

const blankUi = () => ({ filter: "all" as Filter, opened: new Set<string>(), whole: new Set<string>(), open: null as string | null, steps: false });
let ui = blankUi();

/** Forget what the reader chose (the tests start clean). */
export const resetActivityLine = (): void => void (ui = blankUi());

// ── words ───────────────────────────────────────────────────────────────────

/** What a thing was when it left, in the drawing's words; any other kind takes its Needs you line's name. */
const WAS: Record<string, string> = {
  "pr-ready": "was ready to merge",
  "pr-failing": "had a failed check",
  "pr-update": "was behind or blocked",
  "alerts-fix": "alert",
  "alerts-stuck": "alert, still open after a fix",
  "issue-report": "report",
  "issue-review": "issue",
  units: "a service had stopped",
  heat: "over its limit",
  cpu: "over its limit",
  memory: "over its limit",
  mount: "was filling up",
  guard: "a reading was missing",
  unread: "a reading was missing",
  stale: "a reading was old",
  "home-alarm": "Firewalla alarm",
  "home-alert": "Sentinel alert",
};
const LISTED: Record<string, string> = { "pr-ready": "ready to merge", "pr-failing": "a failed check", "pr-update": "behind or blocked" };

const kindOf = (id: string): string => /^(?:git|git-mine:[^:]+):([a-z-]+):/.exec(id)?.[1] ?? "";
/** "blocked" or "behind", when the title says which (the server's own words). */
const stuckAs = (title: string): string | null => / is (blocked|behind)$/.exec(title)?.[1] ?? null;

/** The title without the order in front ("Merge #7") and the state behind it: the grey words say both. */
export function plainTitle(title: string, kind: string): string {
  const text = title.replace(/^(?:Merge|Fix|Update) (?=#\d)/, "").replace(/^Box (?:health|host): /, "");
  return kind === "pr-update" ? text.replace(/ is (?:blocked|behind)$/, "") : text;
}

const REPO = "[\\w.-]+/[\\w.-]+";
const PULL = new RegExp(`^(?:git|git-mine:[^:]+):pr-(?:ready|failing|update):(${REPO})#(\\d+)$`);
const ISSUE = new RegExp(`^(?:issues|community):(${REPO})#(\\d+)$`);
const ALERTS = new RegExp(`^(?:git|git-mine:[^:]+):alerts-(?:fix|stuck):(${REPO})$`);
const IN_REPO = new RegExp(`^(?:(?:git|git-mine:[^:]+):[a-z-]+|issues|community):[\\w.-]+/([\\w.-]+)`);

/** The page on GitHub an id names, or null. */
export function githubUrl(id: string): string | null {
  const pull = PULL.exec(id);
  if (pull) return `https://github.com/${pull[1]}/pull/${pull[2]}`;
  const issue = ISSUE.exec(id);
  if (issue) return `https://github.com/${issue[1]}/issues/${issue[2]}`;
  const alerts = ALERTS.exec(id);
  return alerts ? `https://github.com/${alerts[1]}/security/dependabot` : null;
}

function wasText(row: DayThing, title: string): string {
  const stuck = row.kind === "pr-update" ? stuckAs(row.title) : null;
  const group = GROUPS[row.source]?.find((g) => g.kinds.includes(row.kind))?.name;
  // A Box row's title is already its line's name; saying it twice tells nothing.
  const fallback = group && group !== title ? group.charAt(0).toLowerCase() + group.slice(1) : (SOURCE_NAMES[row.source] ?? row.source);
  return [IN_REPO.exec(row.id)?.[1], stuck ? `was ${stuck}` : (WAS[row.kind] ?? fallback)].filter(Boolean).join(", ");
}

const zoned = new Map<string, Intl.DateTimeFormat>();
function format(iso: string | number, tz: string, parts: Intl.DateTimeFormatOptions, name: string): string {
  const key = `${tz} ${name}`;
  let made = zoned.get(key);
  if (!made) zoned.set(key, (made = new Intl.DateTimeFormat([], { ...parts, timeZone: tz })));
  const at = new Date(iso);
  return Number.isNaN(at.getTime()) ? "" : made.format(at);
}
const HOUR = { hour: "numeric", minute: "2-digit" } as const;
const clock = (iso: string | number, tz: string): string => format(iso, tz, HOUR, "clock");
const dayAndClock = (iso: string | number, tz: string): string => format(iso, tz, { month: "short", day: "numeric", ...HOUR }, "day");

/** "Today", "Yesterday" or "Mon, Dec 21". */
function dayName(day: string, today: string): string {
  if (day === today) return "Today";
  if (day === dayBefore(today)) return "Yesterday";
  return format(`${day}T12:00:00Z`, "UTC", { weekday: "short", month: "short", day: "numeric" }, "name");
}

// ── the rows ────────────────────────────────────────────────────────────────

interface Entry {
  key: string;
  at: string;
  id: string;
  ids: string[];
  source: AttentionSource;
  title: string;
  /** The grey words; empty for what somebody did. */
  was: string;
  times: number;
  first: string;
  /** A thing that left, something the viewer did, or something somebody else did. */
  who: "thing" | "you" | "other";
  chat?: string;
}

function thingEntry(day: string, row: DayThing): Entry {
  const title = plainTitle(row.title, row.kind) || SOURCE_NAMES[row.source] || row.source;
  return {
    key: `${day} ${thingOf(row.id)}`,
    at: row.last_at,
    id: row.id,
    ids: row.ids ?? [row.id],
    source: row.source,
    title,
    was: wasText(row, title),
    times: row.times,
    first: row.first_at,
    who: "thing",
  };
}

function actionEntry(day: string, row: DayAction): Entry {
  const source = SOURCE_NAMES[row.source] ?? row.source;
  const event = { ...row, title: plainTitle(row.title, stuckAs(row.title) ? "pr-update" : kindOf(row.id)) };
  return {
    // Two in one second on one item differ in whom it was given to; entriesOf numbers what is left the same.
    key: `${day} ${row.what} ${row.at} ${row.by} ${row.to ?? ""} ${row.id}`,
    at: row.at,
    id: row.id,
    ids: row.ids ?? [row.id],
    source: row.source,
    title: row.mine ? `You: ${actionText(event, source)}` : eventText(event, source),
    was: "",
    times: 1,
    first: row.at,
    who: row.mine ? "you" : "other",
    chat: row.chat,
  };
}

let sorted: { from: Held<DayAction> | null; tz: string; days: Map<string, DayAction[]> } = { from: null, tz: "", days: new Map() };
/** The week's actions by day, worked out once per read. */
function actionsOn(day: string, line: Readonly<LineState>): DayAction[] {
  if (sorted.from !== line.actions || sorted.tz !== line.tz) {
    const days = new Map<string, DayAction[]>();
    for (const row of line.actions?.rows ?? []) {
      const key = dayIn(row.at, line.tz);
      days.set(key, [...(days.get(key) ?? []), row]);
    }
    sorted = { from: line.actions, tz: line.tz, days };
  }
  return sorted.days.get(day) ?? [];
}

/** The rows of *day* under the pressed button, newest first; null while they are still being read. */
function entriesOf(day: string, line: Readonly<LineState>): Entry[] | null {
  const held = line.rows.get(day);
  const things = ui.filter !== "you";
  const people = ui.filter === "all" || ui.filter === "you";
  if (things && !held) return null;
  if (people && !line.actions) return null;
  const out: Entry[] = [];
  if (things) for (const row of held!.rows) if (ui.filter === "all" || areaOf(row.source) === ui.filter) out.push(thingEntry(day, row));
  if (people) for (const row of actionsOn(day, line)) if (ui.filter === "all" || row.mine) out.push(actionEntry(day, row));
  // One row for each action the numbers count, also for two that are the same in every word.
  const seen = new Map<string, number>();
  for (const entry of out) {
    const n = (seen.get(entry.key) ?? 0) + 1;
    seen.set(entry.key, n);
    if (n > 1) entry.key += ` ${n}`;
  }
  return out.sort((a, b) => (a.at === b.at ? 0 : a.at < b.at ? 1 : -1));
}

const thingsIn = (day: DayCount, area?: AreaKey): number =>
  Object.entries(day.things).reduce((sum, [source, n]) => sum + (area && areaOf(source as AttentionSource) !== area ? 0 : (n ?? 0)), 0);

/** How many rows *day* has under *filter*, from the numbers alone. */
function countOf(day: DayCount, filter: Filter): number {
  if (filter === "all") return thingsIn(day) + day.you + day.others;
  return filter === "you" ? day.you : thingsIn(day, filter);
}

/** "31 left the list, you did 4". */
function dayWords(day: DayCount): string {
  const filter = ui.filter;
  if (filter === "you") return day.you ? `you did ${plural(day.you)}` : "you did nothing";
  const things = thingsIn(day, filter === "all" ? undefined : filter);
  if (filter !== "all") return things ? `${plural(things)} left the list` : `nothing of ${areaName(filter)} left the list`;
  if (!countOf(day, "all")) return "nothing left the list, and nobody did anything";
  return [things ? `${plural(things)} left the list` : "nothing left the list", day.you ? `you did ${plural(day.you)}` : "", day.others ? `others did ${plural(day.others)}` : ""]
    .filter(Boolean)
    .join(", ");
}

// ── keeping nodes ───────────────────────────────────────────────────────────

/** Put *nodes* in *parent* in this order; one that already stands right is not moved, so it keeps its focus. */
function place(parent: HTMLElement, nodes: HTMLElement[]): void {
  const keep = new Set<Node>(nodes);
  for (const child of [...parent.childNodes]) if (!keep.has(child)) child.remove();
  nodes.forEach((node, i) => {
    if (parent.children[i] !== node) parent.insertBefore(node, parent.children[i] ?? null);
  });
}

/** Draw *children* into *node* when *sig* is new. A control in it that had the focus gets it back. */
function fill(node: HTMLElement, sig: string, children: () => Child[]): void {
  if (node.dataset.sig === sig) return;
  const mark = focusedControl(node);
  node.dataset.sig = sig;
  replaceChildren(node, children());
  restoreFocus(node, mark);
}

/** What scrolls *node*. An overflow on the body or the root belongs to the page, whose element is another. */
const scrollerOf = (node: HTMLElement): Element | null => {
  for (let up = node.parentElement; up && up !== document.body; up = up.parentElement) {
    if (up.scrollHeight > up.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(up).overflowY)) return up;
  }
  return document.scrollingElement;
};

// ── the opened row ──────────────────────────────────────────────────────────

/** The server answered, but its log cannot be read: no history, and no empty one either. */
class HistoryUnknown extends Error {}

/** The newest history kept for *id*, and when it was read; null for none and for a failed read. */
function keptHistory(id: string): { at: number; value: AttentionHistory } | null {
  const held = histories.get(id);
  return held && !("error" in held.value) && !held.value.unknown ? { at: held.at, value: held.value } : null;
}

const isGone = (error: unknown): boolean => error instanceof AeRequestError && error.status === 404;

interface Step extends AttentionEvent {
  id: string;
}

const nameOf = (login: string): string => login.split("@")[0] || login;

function stepText(step: Step, me: string, many: boolean, title: string): string {
  const kind = kindOf(step.id);
  const state = kind === "pr-update" ? (stuckAs(title) ?? LISTED[kind]) : LISTED[kind];
  const who = step.by === me ? "You" : step.by ? nameOf(step.by) : "Someone";
  switch (step.what) {
    case "first-seen":
      return state ? `Listed: ${state}` : "Listed";
    case "back":
      return state ? `Listed again: ${state}` : "Listed again";
    case "done":
      return many && state ? `Left the list: ${state}` : "Left the list";
    case "chat-started":
      return `${who} started a chat`;
    case "assigned":
      return `${who} assigned it${step.to ? ` to ${step.to === me ? "you" : nameOf(step.to)}` : ""}`;
    case "unassigned":
      return step.by === "system" ? "Unassigned, because it left the list" : `${who} unassigned it`;
    default:
      return `${who} ${step.what} it`;
  }
}

const MOVES: ReadonlySet<string> = new Set(["first-seen", "back", "done"]);

/** Where a run of listed and left again starts in *steps* at *from*: its end and how often it left. */
function runAt(steps: readonly Step[], from: number): { end: number; left: number } {
  let end = from;
  let left = 0;
  for (let i = from; i < steps.length && MOVES.has(steps[i]!.what); i++) {
    if (steps[i]!.what !== "done") continue;
    end = i + 1;
    left++;
  }
  return { end, left };
}

/** One sentence of what is known about *entry* now; null while that is still being read. */
function nowText(entry: Entry, steps: readonly Step[], read: boolean, tz: string, me: string, now: number): string | null {
  const { data, error } = getAttention();
  const thing = thingOf(entry.id);
  const same = (item: { id: string }): boolean => thingOf(item.id) === thing;
  const when = (iso: string): string => (dayIn(iso, tz) === dayIn(now, tz) ? clock(iso, tz) : dayAndClock(iso, tz));
  const last = [...steps].reverse().find((step) => MOVES.has(step.what));
  // After a failed read the list in hand is an old one: it says where the thing was, as of then.
  const asOf = (words: string): string =>
    error ? `It was ${words} at ${when(data!.read_at)}, when that list was last read.` : `It is ${words} now.`;
  if (data?.items.some(same)) {
    if (error) return asOf("in Needs you");
    const since = last && last.what !== "done" ? ` since ${when(last.at)}` : "";
    return `${last && last.what !== "first-seen" ? "On the list again" : "On the list"}${since}. ${asOf("in Needs you")}`;
  }
  // The reports Needs you keeps under Hidden are still on it.
  if (data?.quiet?.some(same)) return asOf("among the hidden reports in Needs you");
  if (!read) return null;
  // Missing from a list that is old, cut or partly unread proves nothing.
  const mine = SOURCE_NAMES[entry.source];
  const unread = data?.unknown.some((words) => words.startsWith(mine) || !Object.values(SOURCE_NAMES).some((name) => words.startsWith(name)));
  const cut = entry.source === "issues" && (data?.quiet_total ?? 0) > (data?.quiet?.length ?? 0);
  const sure = !!data && !error && !data.more && !unread && !cut;
  const hidden = data ? [...data.dismissed, ...(data.snoozed ?? [])].some(same) : false;
  if (hidden) {
    const by = [...steps].reverse().find((step) => step.what === "dismissed" || step.what === "snoozed");
    return by?.by === me ? `Hidden from Needs you: you ${by.what} it at ${when(by.at)}.` : "Hidden from Needs you: it is dismissed or snoozed.";
  }
  // A thing row knows when it left too, and may know a later leave than a history read before it.
  const done = last?.what === "done" ? last.at : null;
  const own = entry.who === "thing" ? entry.at : null;
  const left = done && own ? (Date.parse(own) > Date.parse(done) ? own : done) : (done ?? own);
  if (!left) return sure ? "Not in Needs you now. The log does not say since when." : "Whether it is still on the list is not known: Needs you could not be read in full.";
  if (last && last.what !== "done" && last.at > left) return `Listed at ${when(last.at)}. ${sure ? "It is not in Needs you now, and the log does not say why." : "Whether it still is, is not known."}`;
  if (!sure) return `Left the list at ${when(left)}. Whether it is back is not known: Needs you could not be read in full.`;
  // The log knows that a pull request or an issue left, not whether it was merged or closed.
  if (githubUrl(entry.id) || kindOf(entry.id)) return `Left the list at ${when(left)}. The log does not say why.`;
  const ago = sinceText(Date.parse(left), now);
  return `Quiet since ${when(left)}${ago === "now" ? "" : `, ${ago} ago`}.`;
}

interface Panel {
  key: string;
  /** What the row said when its history was read: another time means there is more to read. */
  at: string;
  /** Whose rows these are: another viewer, or other sources, starts over. */
  view: string;
  /** Each id's newest good history, kept here too, so a dropped or failed read does not empty the panel. */
  good: Map<string, { at: number; value: AttentionHistory }>;
  bad: Map<string, unknown>;
  state: HTMLElement;
  node: HTMLElement;
  body: HTMLElement;
  say: HTMLElement;
  busy: boolean;
}

// ── the page ────────────────────────────────────────────────────────────────

interface RowView {
  node: HTMLElement;
  button: HTMLButtonElement;
}
interface DayView {
  node: HTMLElement;
  head: HTMLElement;
  note: HTMLElement;
  list: HTMLElement;
  more: HTMLButtonElement;
  rows: Map<string, RowView>;
}

let mounted = 0;

/** Mount the line in *host*: `shown` reads again when the tab opens, `stop` ends it. */
export function mountActivityLine(host: HTMLElement, hooks: LineHooks): { shown: () => void; stop: () => void; draw: (now?: number) => void } {
  const { context } = hooks;
  const uid = `al${++mounted}`;
  const chips = el("div", { class: "al-chips", role: "group", "aria-label": "Show" });
  // Two parts: the sentence is read out once, the age beside it moves every minute and is not.
  const noteSay = el("span", { role: "status" });
  const noteAge = el("span", {});
  const note = el("p", { class: "al-warn", hidden: true }, noteSay, noteAge);
  const zone = el("p", { class: "al-mu", hidden: true });
  const days = el("div", { class: "al-days" });
  const message = el("p", { class: "al-say", role: "status", hidden: true });
  const box = el("div", { class: "al-box" }, message, days);
  const band = el(
    "div",
    { class: "band", "data-tone": "ok" },
    el(
      "header",
      { class: "admin-card-top" },
      el("h2", { class: "admin-card-h", id: `${uid}-h` }, el("span", { class: "admin-badge", "aria-hidden": "true" }, pulseIcon(16)), "Activity"),
      el("p", { class: "al-mu" }, "Everything of the last 7 days on one line, newest first. Gone from the list is not proof that it was fixed."),
    ),
    el("div", { class: "al-col" }, chips, note, zone, box),
  );
  const root = el("section", { class: "al", "aria-labelledby": `${uid}-h` }, band);
  host.append(root);

  const chipViews = new Map<Filter, HTMLButtonElement>();
  const dayViews = new Map<string, DayView>();
  let panel: Panel | null = null;
  let asked = "";
  let stopped = false;

  /** When the numbers were last asked for. */
  let askedAt = 0;
  const read = (): void => {
    askedAt = Date.now();
    void loadLine(context);
  };

  // *host* itself is hidden on a server without these reads; the tab around it says whether it shows.
  const visible = (): boolean => root.isConnected && !(host.parentElement ?? host).closest("[hidden]");
  const narrow = (): boolean => root.clientWidth > 0 && root.clientWidth <= PHONE;

  // ── the buttons on top ──

  const drawChips = (all: DayCount[]): void => {
    const sum = (filter: Filter): number => all.reduce((n, day) => n + countOf(day, filter), 0);
    // An area with nothing is left out, but never the pressed one from under the reader.
    const shown: Filter[] = ["all", ...AREAS.filter((area) => sum(area) || ui.filter === area), "you"];
    const nodes = shown.map((filter) => {
      let node = chipViews.get(filter);
      if (!node) {
        const name = filter === "all" ? "Everything" : filter === "you" ? "What you did" : areaName(filter);
        const dot = filter === "all" || filter === "you" ? null : el("i", { class: "al-key", "data-area": filter, "aria-hidden": "true" });
        node = el("button", { type: "button", class: "al-chip", "data-filter": filter }, dot, `${name} `, el("span", {}));
        node.addEventListener("click", () => choose(filter));
        chipViews.set(filter, node);
      }
      const count = node.querySelector("span")!;
      const text = plural(sum(filter));
      if (count.textContent !== text) count.textContent = text;
      node.setAttribute("aria-pressed", String(ui.filter === filter));
      return node;
    });
    place(chips, nodes);
  };

  const choose = (filter: Filter): void => {
    if (ui.filter === filter) return;
    ui.filter = filter;
    ui.open = null;
    // Nothing of it in the days that stand open: open the newest day that has some.
    const all = getLine().days ?? [];
    const match = all.filter((day) => countOf(day, filter));
    if (match.length && !match.some((day) => ui.opened.has(day.day))) ui.opened.add(match[0]!.day);
    draw();
  };

  // ── one row and its panel ──

  const toggleRow = (key: string): void => {
    ui.open = ui.open === key ? null : key;
    ui.steps = false;
    draw();
    rowButton(key)?.focus({ preventScroll: true }); // Safari leaves a pressed button without the focus
  };
  const rowButton = (key: string): HTMLButtonElement | undefined => {
    for (const view of dayViews.values()) if (view.rows.has(key)) return view.rows.get(key)!.button;
    return undefined;
  };

  const drawRow = (view: DayView, entry: Entry, tz: string): RowView => {
    let row = view.rows.get(entry.key);
    if (!row) {
      const button = el("button", { type: "button", class: "al-row" });
      button.addEventListener("click", () => toggleRow(entry.key));
      row = { node: el("li", { class: "al-item" }, button), button };
      view.rows.set(entry.key, row);
    }
    const { button } = row;
    const area = areaOf(entry.source);
    const open = ui.open === entry.key;
    button.setAttribute("aria-expanded", String(open));
    if (open) button.setAttribute("aria-controls", `${uid}-op`);
    else button.removeAttribute("aria-controls");
    fill(button, JSON.stringify([entry.at, entry.title, entry.was, entry.times, tz]), () => [
      el("span", { class: "al-t", title: dayAndClock(entry.at, tz) }, clock(entry.at, tz)),
      el("span", { class: "al-pt", "data-who": entry.who, title: area ? areaName(area) : undefined }, el("i", { "data-area": area ?? undefined })),
      el(
        "span",
        { class: "al-x" },
        area ? el("span", { class: "sr-only" }, `${areaName(area)}: `) : null,
        el("b", { title: entry.title }, entry.title),
        entry.was ? " " : null,
        entry.was ? el("span", { class: "al-mu", title: entry.was }, entry.was) : null,
      ),
      entry.times > 1 ? el("span", { class: "al-n" }, `${plural(entry.times)} times`) : null,
      chevronRightIcon(16),
    ]);
    if (open) {
      const made = drawPanel(entry, tz);
      if (made.parentElement !== row.node) row.node.append(made);
    } else if (row.node.children.length > 1) row.node.lastElementChild!.remove();
    return row;
  };

  /** Read what is not kept or no longer fresh, one id after the other. */
  const loadPanel = (made: Panel, entry: Entry): void => {
    made.busy = true;
    made.bad.clear();
    void (async () => {
      for (const id of entry.ids) {
        const held = keptHistory(id);
        if (held && Date.now() - held.at < HISTORY_TTL_MS) continue;
        const ask = askHistory();
        try {
          const value = await fetchAttentionHistory(context, id);
          if (value.unknown) throw new HistoryUnknown();
          keepHistory(id, ask, value);
        } catch (error) {
          made.bad.set(id, error);
        }
      }
      made.busy = false;
      if (panel === made && !stopped) draw();
    })();
  };

  const drawPanel = (entry: Entry, tz: string): HTMLElement => {
    const { me, view } = getLine();
    const whose = `${me} ${view}`;
    if (panel?.key !== entry.key || panel.view !== whose) {
      const state = el("p", { class: "al-now", hidden: true });
      const body = el("div", { class: "al-op-body" });
      const say = el("div", { class: "al-op-say" });
      const node = el("div", { class: "al-op", id: `${uid}-op`, role: "group", "aria-label": `History of ${entry.title}` }, state, body, say);
      panel = { key: entry.key, at: entry.at, view: whose, good: new Map(), bad: new Map(), state, node, body, say, busy: false };
      loadPanel(panel, entry);
    } else if (panel.at !== entry.at) {
      // It left again while it stood open.
      panel.at = entry.at;
      forgetHistory(...entry.ids);
      loadPanel(panel, entry);
    } else if (!panel.busy && entry.ids.some((id) => !keptHistory(id) && !panel!.bad.has(id))) {
      loadPanel(panel, entry); // something was done to it in Needs you, which drops what was read
    }
    fillPanel(panel, entry, tz);
    return panel.node;
  };

  const fillPanel = (made: Panel, entry: Entry, tz: string): void => {
    for (const id of entry.ids) {
      const held = keptHistory(id);
      if (held) made.good.set(id, held);
    }
    const line = getLine();
    const good = entry.ids.flatMap((id) => (made.good.has(id) ? [{ id, ...made.good.get(id)! }] : []));
    const gone = entry.ids.filter((id) => isGone(made.bad.get(id)) || made.good.get(id)?.value.events.length === 0);
    const failed = entry.ids.flatMap((id) => (made.bad.has(id) && !isGone(made.bad.get(id)) ? [{ id, error: made.bad.get(id) }] : []));
    const steps: Step[] = good
      .filter(({ id }) => !isGone(made.bad.get(id)))
      .flatMap(({ id, value }) => value.events.map((event) => ({ ...event, id })))
      .sort((a, b) => (a.at === b.at ? 0 : a.at < b.at ? -1 : 1));
    const older = good.reduce((sum, { value }) => sum + (value.more ?? 0), 0);
    const day = entry.key.slice(0, 10);
    const many = entry.ids.length > 1;
    const waiting = made.busy && !good.length;
    const when = (iso: string): string => (dayIn(iso, tz) === day ? clock(iso, tz) : dayAndClock(iso, tz));
    // "listed and left" twelve times is one line; what people did always has its own.
    const pairs: Array<[string, string]> = [];
    let folded = false;
    for (let i = 0; i < steps.length; i++) {
      const step = steps[i]!;
      const run = ui.steps ? { end: 0, left: 0 } : runAt(steps, i);
      if (run.left >= FOLD_MIN) {
        const end = steps[run.end - 1]!;
        pairs.push([when(step.at), `Listed and left ${plural(run.left)} times, until ${when(end.at)}`]);
        folded = true;
        i = run.end - 1;
      } else pairs.push([when(step.at), stepText(step, line.me, many, step.id === entry.id ? titleOf(entry, line) : "")]);
    }
    const cut = !ui.steps && pairs.length > STEPS_MAX;
    const shown = cut ? pairs.slice(-STEPS_MAX) : pairs;
    const chat = entry.chat ?? [...steps].reverse().find((step) => step.chat)?.chat;
    const url = githubUrl(entry.id);
    const area = AREA_OF[entry.source];
    const tab = !url && area && hooks.hasTab(area) ? area : null;

    const said = nowText(entry, steps, good.length > 0 || (!made.busy && (!failed.length || entry.who === "thing")), tz, line.me, Date.now()) ?? "";
    made.state.hidden = !said;
    if (made.state.textContent !== said) made.state.textContent = said;

    const old = failed.map(({ id }) => made.good.get(id)?.at).filter((at): at is number => at !== undefined);
    const reason = failed.length ? (failed[0]!.error instanceof HistoryUnknown ? "the activity log on the server is unreadable" : describeError(failed[0]!.error)) : "";
    const bad = !failed.length
      ? null
      : old.length === failed.length
        ? `Not refreshed since ${when(new Date(Math.min(...old)).toISOString())} (${reason}).`
        : `${good.length ? "Part of the history" : "The history"} could not be read (${reason}). This is not an empty history.`;
    // "Keeps no history" only when the server said so, and for one of several ids by its name.
    const none = waiting || bad || !gone.length
      ? null
      : gone.length === entry.ids.length
        ? "The log keeps no history of this one any more."
        : `The log keeps no history of it as ${gone.map((id) => LISTED[kindOf(id)] ?? kindOf(id)).join(" or ")} any more.`;
    const button = cut || folded ? `Show all ${plural(steps.length)} steps` : ui.steps ? "Show fewer steps" : null;
    fill(made.body, JSON.stringify([shown, older, waiting, bad, none, button, chat, url, tab]), () => [
      waiting ? el("p", { class: "al-mu" }, "Reading its history...") : null,
      older ? el("p", { class: "al-mu" }, `${plural(older)} older steps are not shown.`) : null,
      shown.length ? el("dl", { class: "al-steps" }, ...shown.flatMap(([time, text]) => [el("dt", {}, time), el("dd", {}, text)])) : null,
      none ? el("p", { class: "al-mu" }, none) : null,
      bad ? el("p", { class: "al-bad", role: "status" }, bad) : null,
      el(
        "div",
        { class: "al-acts" },
        button ? act(button, null, () => {
          ui.steps = !ui.steps;
          draw();
          made.body.querySelector<HTMLElement>("button")?.focus({ preventScroll: true });
        }) : null,
        failed.length ? act("Try again", null, () => {
          forgetHistory(...failed.map(({ id }) => id));
          loadPanel(made, entry);
          draw();
          rowButton(entry.key)?.focus({ preventScroll: true });
        }) : null,
        url ? act(OPEN_LABEL, "out", () => void openOrShow(context, url, made.node, (note) => replaceChildren(made.say, [note]))) : null,
        tab ? act(`Open the ${areaLabel(tab)} tab`, "in", () => hooks.openTab(tab)) : null,
        chat ? act("Open the chat", "in", () => {
          replaceChildren(made.say, []);
          Promise.resolve(context.navigation.openSession(chat)).catch((error: unknown) =>
            replaceChildren(made.say, [el("p", { class: "al-bad", role: "alert" }, `The chat could not be opened (${describeError(error)}).`)]),
          );
        }) : null,
      ),
    ]);
  };

  const act = (label: string, way: "out" | "in" | null, press: () => void): HTMLButtonElement => {
    const node = el("button", { type: "button", class: "btn al-btn" }, way === "out" ? externalLinkIcon() : null, label, way === "in" ? chevronRightIcon(16) : null);
    node.addEventListener("click", press);
    return node;
  };

  // ── one day ──

  const makeDay = (key: string): DayView => {
    const head = el("div", { class: "al-dh" });
    const dayNote = el("p", { class: "al-note", hidden: true });
    const list = el("ul", { class: "al-list" });
    const more = el("button", { type: "button", class: "al-more", hidden: true });
    more.addEventListener("click", () => {
      if (ui.whole.has(key)) return fewer(key);
      ui.whole.add(key);
      draw();
      more.focus({ preventScroll: true });
    });
    return { node: el("section", { class: "al-day", "data-day": key }, head, dayNote, list, more), head, note: dayNote, list, more, rows: new Map() };
  };

  /** How many rows a day shows before its "more" button. */
  const firstOf = (key: string): number => (key === dayIn(Date.now(), getLine().tz) ? FIRST.today : FIRST.before)[narrow() ? 1 : 0];

  /** Back to the first rows, as before "N more": a row that was opened among the rest closes with them. */
  const fewer = (key: string): void => {
    const view = dayViews.get(key);
    ui.whole.delete(key);
    const shown = view ? [...view.list.children].map((node) => keyOf(node as HTMLElement)) : [];
    if (ui.open && shown.indexOf(ui.open) >= firstOf(key)) ui.open = null;
    view?.more.focus({ preventScroll: true }); // first: a row with the focus stays in sight, and so would all above it
    draw();
    view?.more.focus({ preventScroll: true });
    view?.more.scrollIntoView?.({ block: "nearest" });
  };

  const drawDay = (day: DayCount, today: string, line: Readonly<LineState>, focused: string | null): HTMLElement => {
    const key = day.day;
    let view = dayViews.get(key);
    if (!view) dayViews.set(key, (view = makeDay(key)));
    const name = dayName(key, today);
    const standing = key === today || key === dayBefore(today);
    const open = ui.opened.has(key);
    const some = countOf(day, ui.filter) > 0;
    const words = dayWords(day);
    view.node.setAttribute("aria-label", name);
    // Today and yesterday always stand open; a day with nothing has nothing to open.
    const button = !standing && (some || open);
    // The head stays in sight while a long day scrolls by, with the way back to its first rows.
    const long = open && some && ui.whole.has(key);
    fill(view.head, JSON.stringify([name, words, button, long]), () => {
      const text = [el("span", { class: "al-dn" }, button || !standing ? `${name}: ` : `${name} `), el("span", { class: "al-mu" }, words)];
      const back = long ? el("button", { type: "button", class: "al-back", "aria-label": `Show fewer of ${name}` }, "Show fewer") : null;
      back?.addEventListener("click", () => fewer(key));
      if (!button) return [el("h3", {}, ...text), back];
      const toggle = el("button", { type: "button", class: "al-dt" }, el("span", {}, ...text), chevronRightIcon(16));
      toggle.addEventListener("click", () => {
        if (ui.opened.has(key)) ui.opened.delete(key);
        else ui.opened.add(key);
        draw();
        view.head.querySelector<HTMLElement>(".al-dt")?.focus({ preventScroll: true });
        // Closed from its head far down the day: the line it became is above the screen.
        if (!ui.opened.has(key)) view.node.scrollIntoView?.({ block: "nearest" });
      });
      return [el("h3", {}, toggle), back];
    });
    view.head.querySelector(".al-dt")?.setAttribute("aria-expanded", String(open));
    view.node.classList.toggle("is-open", open && some);

    const held = ui.filter === "you" ? undefined : line.rows.get(key);
    const entries = open && some ? entriesOf(key, line) : [];
    // The day's own note: reading, failed, or older than its numbers.
    let say = "";
    if (open && some) {
      if (!entries) say = "Reading this day...";
      else if (held?.error && !held.at) say = "What left the list on this day could not be read. It is tried again in a minute.";
      else if (held?.error) say = `The newest read of this day failed. These rows are from ${clock(held.at, line.tz)}.`;
      else if (held?.more) say = `${plural(held.more)} older rows of this day are not shown.`;
    }
    view.note.hidden = !say;
    view.note.classList.toggle("al-bad", !!held?.error);
    if (view.note.textContent !== say) view.note.textContent = say;

    const rows = entries ?? [];
    const first = firstOf(key);
    // What the reader has open or in focus stays, also when newer rows push it past the first ones.
    const reach = (at: string | null): number => (at ? rows.findIndex((entry) => entry.key === at) + 1 : 0);
    const whole = ui.whole.has(key);
    const shown = whole ? rows : rows.slice(0, Math.max(first, reach(ui.open), reach(focused)));
    const nodes = shown.map((entry) => drawRow(view, entry, line.tz).node);
    for (const old of [...view.rows.keys()]) if (!shown.some((entry) => entry.key === old)) view.rows.delete(old);
    place(view.list, nodes);
    view.list.hidden = !nodes.length;
    const left = rows.length - shown.length;
    view.more.hidden = !left && !(whole && rows.length > first);
    const label = whole ? "Show fewer" : key === today ? `${plural(left)} more today` : `All of ${name === "Yesterday" ? "yesterday" : name}`;
    fill(view.more, label, () => [label, chevronDownIcon(16)]);
    view.more.setAttribute("aria-expanded", String(whole));
    return view.node;
  };

  // ── the whole ──

  const tell = (now: number, line: Readonly<LineState>): void => {
    const people = ui.filter === "all" || ui.filter === "you" ? line.actions : null;
    const stale = now - line.at > LINE_STALE_MS && now - askedAt > READING_MS;
    let say = "";
    let from = line.at;
    if (line.unknown) say = "The activity log on the server cannot be read just now. This is the last answer";
    else if (line.error) say = "The newest read failed. This is the last answer";
    else if (stale) say = "This has not been read again for a while. It is the last answer";
    else if (people?.error && people.at) {
      say = "The newest read of what people did failed. Those rows are the last answer";
      from = people.at;
    } else if (people?.error) {
      say = "What people did could not be read, so it is missing below. It is tried again in a minute.";
      from = 0;
    } else if (people?.more) {
      say = `${plural(people.more)} older actions are not shown.`;
      from = 0;
    }
    if (noteSay.textContent !== say) noteSay.textContent = say;
    const age = say && from ? `, from ${dayIn(from, line.tz) === dayIn(now, line.tz) ? clock(from, line.tz) : dayAndClock(from, line.tz)}${now - from >= 60_000 ? ` (${sinceText(from, now)} ago)` : ""}.` : "";
    if (noteAge.textContent !== age) noteAge.textContent = age;
    note.hidden = !say;
    // A day that stands open and could not be read takes the green too; its own note says which.
    const dayFailed = ui.filter !== "you" && [...line.rows].some(([key, held]) => held.error && ui.opened.has(key));
    band.dataset.tone = say || dayFailed ? "warn" : line.days ? "ok" : "idle";
    zone.hidden = !line.refusedTz || !line.days;
    const zoneSay = "The server does not know this device's time zone, so days and times here are in UTC.";
    if (!zone.hidden && zone.textContent !== zoneSay) zone.textContent = zoneSay;
  };

  const draw = (now = Date.now()): void => {
    if (stopped) return;
    const line = getLine();
    const active = document.activeElement as HTMLElement | null;
    const inside = !!active && root.contains(active);
    const focused = inside ? (active.closest<HTMLElement>(".al-item") ?? null) : null;
    const focusKey = focused ? keyOf(focused) : null;
    const order = focused ? [...days.querySelectorAll<HTMLElement>(".al-item")].map(keyOf) : [];
    const held = anchor(focused);

    const all = line.days;
    const empty = !!all && !all.some((day) => countOf(day, "all"));
    const words = all
      ? empty
        ? "Nothing left the list in the last 7 days, and nobody did anything on it."
        : ui.filter !== "all" && !all.some((day) => countOf(day, ui.filter))
          ? ui.filter === "you"
            ? "You did nothing on the list in the last 7 days."
            : `Nothing of ${areaName(ui.filter)} left the list in the last 7 days.`
          : ""
      : line.unknown
        ? "The activity log could not be read. This is not an empty week; the log file on the server needs fixing."
        : line.error
          ? `Activity could not be read (${describeError(line.error)}). It is tried again in a minute.`
          : "Reading activity...";
    if (message.textContent !== words) message.textContent = words;
    message.hidden = !words;
    message.classList.toggle("al-bad", !all && (line.unknown || !!line.error));
    chips.hidden = !all || empty;
    if (all) {
      drawChips(all);
      const today = dayIn(now, line.tz);
      // Today and yesterday stand open; a day that was open stays so when it grows older.
      for (const day of all) if (day.day === today || day.day === dayBefore(today)) ui.opened.add(day.day);
      if (ui.open && !all.some((day) => ui.open!.startsWith(day.day))) ui.open = null;
      const shown = words ? [] : all;
      place(days, shown.map((day) => drawDay(day, today, line, focusKey)));
      for (const key of [...dayViews.keys()]) if (!shown.some((day) => day.day === key)) dayViews.delete(key);
      if (ui.open && !rowButton(ui.open)) forget(line);
      if (!ui.open) panel = null;
      ask(all);
    }
    days.hidden = !days.childElementCount;
    if (all) tell(now, line);
    else {
      note.hidden = true;
      zone.hidden = true;
      band.dataset.tone = line.unknown || line.error ? "warn" : "idle";
    }

    if (inside && document.activeElement !== active) {
      if (active.isConnected && !active.closest("[hidden]")) active.focus({ preventScroll: true });
      else if (!root.contains(document.activeElement)) refocus(focusKey, order);
    }
    held?.();
  };

  /** An open row that is in no day any more is closed, unless its day is only being read. */
  const forget = (line: Readonly<LineState>): void => {
    if (entriesOf(ui.open!.slice(0, 10), line) !== null) ui.open = null;
  };

  const keyOf = (item: HTMLElement): string => {
    for (const view of dayViews.values()) for (const [key, row] of view.rows) if (row.node === item) return key;
    return "";
  };

  /** The focused control went away: its row, else the nearest row that stayed, else the pressed button. */
  const refocus = (key: string | null, order: string[]): void => {
    const at = key ? order.indexOf(key) : -1;
    const near = at < 0 ? [] : [key!, ...order.slice(at + 1), ...order.slice(0, at).reverse()];
    const target = near.map(rowButton).find(Boolean) ?? chips.querySelector<HTMLElement>('[aria-pressed="true"]');
    target?.focus({ preventScroll: true });
  };

  /**
   * Hold what the reader looks at in its place: the focused row, the open one, else the first row in
   * sight once the page is scrolled into the line. With the top of the line in sight and nothing open,
   * new rows simply come in on top.
   */
  const anchor = (focused: HTMLElement | null): (() => void) | null => {
    if (!visible() || !days.childElementCount) return null;
    const inSight = (node: Element): boolean => node.getBoundingClientRect().bottom > 0 && node.getBoundingClientRect().top < window.innerHeight;
    const open = ui.open ? rowButton(ui.open) : undefined;
    // A day's head that stands at the top while its day scrolls by does not move with the rows, so it marks nothing.
    const stuck = (node: Element): boolean => node.classList.contains("al-dh") && node.getBoundingClientRect().top - node.parentElement!.getBoundingClientRect().top > 2;
    const mark =
      [focused, open].find((node) => !!node && inSight(node)) ??
      (days.getBoundingClientRect().top < 0 ? [...days.querySelectorAll(".al-row, .al-dh")].find((node) => node.getBoundingClientRect().top >= 0 && !stuck(node)) : undefined);
    if (!mark) return null;
    const before = mark.getBoundingClientRect().top;
    return () => {
      if (!mark.isConnected) return;
      const by = mark.getBoundingClientRect().top - before;
      if (Math.abs(by) >= 1) scrollerOf(root)?.scrollBy?.({ top: by, behavior: "instant" });
    };
  };

  /** Tell the store which days stand open, when that changed. */
  const ask = (all: DayCount[]): void => {
    const open = all.filter((day) => ui.opened.has(day.day) && countOf(day, "all")).map((day) => day.day);
    if (open.join() === asked) return;
    asked = open.join();
    wantDays(context, open);
  };

  root.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !ui.open) return;
    event.preventDefault();
    event.stopPropagation();
    toggleRow(ui.open);
  });

  // The words that depend on the clock ("Yesterday", "12 min ago") turn by themselves, and a new day is read.
  let day = "";
  const tick = (): void => {
    if (!visible()) return;
    const today = dayIn(Date.now(), getLine().tz);
    if ((day && day !== today) || Date.now() - askedAt >= READ_MS) read();
    day = today;
    draw();
  };
  const timer = setInterval(tick, TICK_MS);
  const stopLine = onLine(() => draw());
  // Whether an opened thing is on the list now is the Needs you list's to say.
  const stopNeeds = onAttention(() => {
    if (ui.open && visible()) draw();
  });
  let wasNarrow = narrow();
  const observer =
    typeof ResizeObserver === "undefined"
      ? null
      : new ResizeObserver(() => {
          if (narrow() === wasNarrow) return;
          wasNarrow = narrow();
          draw();
        });
  observer?.observe(root);
  // The page header's "Read everything again".
  registerRefresh("activity-line", () => {
    if (!stopped && visible()) read();
  });
  draw();
  return {
    shown: () => {
      if (!visible()) return;
      day = dayIn(Date.now(), getLine().tz);
      read();
      draw();
    },
    draw,
    stop: () => {
      stopped = true;
      clearInterval(timer);
      observer?.disconnect();
      stopLine();
      stopNeeds();
    },
  };
}

/** The server's own title of the thing in *entry*'s row, for "blocked" or "behind". */
function titleOf(entry: Entry, line: Readonly<LineState>): string {
  return line.rows.get(entry.key.slice(0, 10))?.rows.find((row) => row.id === entry.id)?.title ?? "";
}
