// The Cloud bill band (2026-12-23, the owner's vote for the Spend tab): this month's running total in Azure
// against last month's, and beside it the Databricks credit. The full lists (targets, subscriptions, services,
// Databricks products) open under the band with "Targets".
//
// Why one band for two cards: both are money for the cloud, and side by side they read in one look. The cards
// "azure" and "credit" stay two cards to switch off or hide (board.ts), so either side can be missing: the band
// then shows the other one, and one line for a side that failed.
//
// The daily list covers fewer days than the month. The part before it starts is the month's total minus the
// sum of the days, drawn as one straight piece; no day is ever made up. azure.ts, azureTargets.ts and
// databricks.ts hand over what they hold after every draw; nothing here sends a request.

import type { AzureCostAnswer, AzureView, CostTarget, DatabricksSpend } from "./api";
import { dayText as azureDay, missingSubscriptions, money, noneRead, rateLimitText, unreadSubscriptions } from "./azure";
import { isOver } from "./azureTargets";
import { type BandWords, notRefreshed, setBandState } from "./board";
import { cardGone, onCardState } from "./cardState";
import { creditHealth, dayText, dollars, hasCredit, readingIsStale, spendBars, spendDays, topProducts } from "./databricks";
import { type Child, el, replaceIfChanged } from "./dom";

const SVG_NS = "http://www.w3.org/2000/svg";
const DAY = 86_400_000;
/** The server reads Azure every hour; a day without a good reading is old. */
const AZURE_OLD_MS = DAY;

export interface AzureSide {
  view: AzureView | null;
  configured: boolean;
  adminOnly: boolean;
  note: string | null;
  error: unknown;
  /** The server's own reading time. */
  asOf: number;
  /** Azure turned the last reading away: the totals are from the one before. */
  rateLimit?: AzureCostAnswer["rateLimit"];
}
export interface TargetSide {
  rules: CostTarget[] | null;
  error: unknown;
}
export interface CreditSide {
  spend: DatabricksSpend | null;
  configured: boolean;
  adminOnly: boolean;
  error: unknown;
  /** When this page last read it well. */
  at: number;
}

// ── the chart ───────────────────────────────────────────────────────────────

export interface MonthLine {
  /** "2026-12". */
  month: string;
  days: number;
  /** [day of the month, total so far]: the first is [0, 0]. Empty with nothing posted yet. */
  points: Array<[number, number]>;
  /** The days before this one have no daily figure; 1 when the list covers the month. */
  from: number;
  /** The day the total passed last month's; "before" when that was in the part without days. */
  passed: number | "before" | null;
}

/** The month's running total from *view*, at *now*. */
export function monthLine(view: AzureView, now: number): MonthLine {
  const { spent, lastMonth, through } = view.month;
  const month = (through ?? new Date(now).toISOString()).slice(0, 7);
  const [year, number] = month.split("-").map(Number);
  const days = new Date(year!, number!, 0).getDate();
  // The list is the last weeks, so early in a month it still holds days of the one before.
  const daily = view.daily
    .filter((day) => day.date.startsWith(month) && (!through || day.date <= through.slice(0, 10)))
    .sort((a, b) => a.date.localeCompare(b.date));
  const line: MonthLine = { month, days, points: [], from: 1, passed: null };
  // On the first days the server sends the days of the month at $0: that is nothing posted, not a line at zero.
  if (spent <= 0 && daily.every((day) => day.cost <= 0)) return line;
  line.points.push([0, 0]);
  const sum = daily.reduce((total, day) => total + day.cost, 0);
  const first = daily.length ? Number(daily[0]!.date.slice(8, 10)) : Number((through ?? "").slice(8, 10)) || new Date(now).getDate();
  // With no daily figure at all the whole month so far is the one straight piece.
  const before = daily.length ? first - 1 : first;
  let total = daily.length ? Math.max(0, spent - sum) : spent;
  if (before > 0) {
    line.points.push([before, total]);
    line.from = before + 1;
    if (lastMonth > 0 && total > lastMonth) line.passed = "before";
  } else {
    total = 0;
  }
  for (const day of daily) {
    total += day.cost;
    const at = Number(day.date.slice(8, 10));
    line.points.push([at, total]);
    if (line.passed === null && lastMonth > 0 && total > lastMonth) line.passed = at;
  }
  return line;
}

const monthDay = (month: string, day: number): string => azureDay(`${month}-${String(day).padStart(2, "0")}`);

/** Whole units from ten up, so a sentence and a headline read at a glance; cents under it. */
const rounded = (amount: number, currency: string): string =>
  Math.abs(amount) < 10
    ? money(amount, currency)
    : new Intl.NumberFormat("en-US", { style: "currency", currency, maximumFractionDigits: 0 }).format(amount);

/** The sentence under the chart: when it passed last month, and the two biggest services. A *short* total (a
 *  subscription is missing) is compared with nothing. */
export function monthSentence(view: AzureView, line: MonthLine, short = false): string {
  const { currency } = view;
  const { lastMonth } = view.month;
  const parts: string[] = [];
  if (!line.points.length) parts.push("No cost posted yet this month.");
  else if (short) parts.push("Without every subscription there is no pace and no comparison.");
  else if (lastMonth <= 0) parts.push("No last month to compare with.");
  else if (line.passed === "before") parts.push(`Passed last month's total before ${monthDay(line.month, line.from)}.`);
  else if (line.passed) parts.push(`Passed last month's total on ${monthDay(line.month, line.passed)}.`);
  else parts.push("Has not passed last month's total.");
  const [first, second] = view.services;
  const top = view.services.slice(0, 2).map((service) => `${service.name} ${rounded(service.cost, currency)}`);
  // A month above the last one says what most of it is. The answer has no services of last month, so it does not
  // say which one grew.
  const higher = !short && lastMonth > 0 && (line.passed !== null || (view.month.pace ?? 0) > lastMonth);
  if (higher && line.points.length && first && first.cost >= view.month.spent / 2) {
    parts.push(`Most of it is ${first.name}, ${rounded(first.cost, currency)} of ${rounded(view.month.spent, currency)}${second ? `; next ${top[1]}` : ""}.`);
  } else if (top.length && line.points.length) parts.push(`Biggest: ${top.join(", ")}.`);
  return parts.join(" ");
}

function svg(tag: string, attrs: Record<string, string>, text = ""): SVGElement {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (text) node.textContent = text;
  return node;
}

interface Box {
  left: number;
  right: number;
  top: number;
  bottom: number;
}
const TEXT = 11.5;
const widthOf = (text: string) => text.length * 6.6;

/** Whether the line through *points* (in pixels) crosses *box*. */
export function crosses(points: ReadonlyArray<readonly [number, number]>, box: Box): boolean {
  for (let i = 1; i < points.length; i++) {
    const [ax, ay] = points[i - 1]!;
    const [bx, by] = points[i]!;
    for (let step = 0; step <= 24; step++) {
      const x = ax + ((bx - ax) * step) / 24;
      const y = ay + ((by - ay) * step) / 24;
      if (x > box.left && x < box.right && y > box.top && y < box.bottom) return true;
    }
  }
  return false;
}

/** The month as a picture *width* px wide, one unit a pixel, so its words keep their size on a phone. */
export function monthChart(view: AzureView, line: MonthLine, width: number): SVGElement {
  const { currency } = view;
  const { pace, lastMonth, spent } = view.month;
  const height = width < 480 ? 170 : 200;
  const top = Math.max(pace ?? 0, lastMonth, spent, ...line.points.map((point) => point[1]), 1) * 1.12;
  const x = (day: number) => 6 + (day / line.days) * (width - 12);
  const y = (amount: number) => height - 22 - (Math.max(0, amount) / top) * (height - 40);
  const px = line.points.map(([day, amount]) => [x(day), y(amount)] as const);
  const end = px[px.length - 1];
  const showPace = pace !== null && !!end && line.points[line.points.length - 1]![0] < line.days;
  const label = [
    `Running total in Azure, ${monthDay(line.month, 1)} to ${monthDay(line.month, line.days)}.`,
    `${rounded(spent, currency)} so far.`,
    showPace ? `At this pace ${rounded(pace!, currency)} by the end.` : "",
    lastMonth > 0 ? `Last month ${rounded(lastMonth, currency)}.` : "",
  ]
    .filter(Boolean)
    .join(" ");
  const node = svg("svg", { class: "cb-chart", viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": label });
  const path = px.map(([a, b], i) => `${i ? "L" : "M"}${a.toFixed(1)} ${b.toFixed(1)}`).join("");
  if (end) node.append(svg("path", { class: "cb-area", d: `${path}L${end[0].toFixed(1)} ${y(0)}L${x(0)} ${y(0)}Z` }));
  node.append(svg("path", { class: "cb-base", d: `M${x(0)} ${y(0)}H${x(line.days)}` }));
  if (lastMonth > 0) node.append(svg("path", { class: "cb-last", d: `M${x(0)} ${y(lastMonth)}H${x(line.days)}` }));
  if (end) node.append(svg("path", { class: "cb-line", d: path }));
  const taken: Box[] = [];
  const ahead = showPace && end ? [end, [x(line.days), y(pace!)] as const] : [];
  if (showPace && end) {
    node.append(svg("path", { class: "cb-pace", d: `M${end[0].toFixed(1)} ${end[1].toFixed(1)}L${x(line.days)} ${y(pace!).toFixed(1)}` }));
    const text = rounded(pace!, currency);
    const at = y(pace!) - 8;
    taken.push({ left: x(line.days) - widthOf(text), right: x(line.days), top: at - TEXT, bottom: at + 3 });
    node.append(svg("text", { class: "cb-strong", x: String(x(line.days)), y: at.toFixed(1), "text-anchor": "end" }, text));
  }
  if (end) node.append(svg("circle", { class: "cb-dot", cx: end[0].toFixed(1), cy: end[1].toFixed(1), r: "4.5" }));
  if (lastMonth > 0) {
    const text = `Last month ${rounded(lastMonth, currency)}`;
    const wide = widthOf(text);
    // The first place along the dashed line, over or under it, where neither the month's line nor the pace's words are.
    const spots = [0, 0.25, 0.5, 0.75, 1].flatMap((share) =>
      [-7, 15].map((shift) => ({ at: x(0) + share * (width - 12 - wide), base: y(lastMonth) + shift })),
    );
    const free = spots.find(({ at, base }) => {
      const box = { left: at - 2, right: at + wide + 2, top: base - TEXT, bottom: base + 4 };
      if (box.top < 0 || box.bottom > y(0)) return false;
      return !crosses(px, box) && !crosses(ahead, box) && !taken.some((b) => b.left < box.right && b.right > box.left && b.top < box.bottom && b.bottom > box.top);
    }) ?? spots[0]!;
    node.append(svg("text", { x: free.at.toFixed(1), y: free.base.toFixed(1) }, text));
  }
  for (const day of [1, 8, 15, 22, line.days]) {
    const anchor = day === 1 ? "start" : day === line.days ? "end" : "middle";
    node.append(
      svg("text", { x: x(day === 1 ? 0 : day).toFixed(1), y: String(height - 5), "text-anchor": anchor }, day === 1 ? monthDay(line.month, 1) : String(day)),
    );
  }
  return node;
}

// ── the band's words ────────────────────────────────────────────────────────

/** "Read today" by the calendar, not by 24 hours: a reading of 11 PM is yesterday's at 9 AM. */
export const agoText = (at: number, now: number): string => {
  const midnight = (ms: number) => new Date(ms).setHours(0, 0, 0, 0);
  // Rounded, since a day with a clock change has 23 or 25 hours.
  const days = Math.round((midnight(now) - midnight(at)) / DAY);
  return days <= 0 ? "Read today" : `Read ${new Date(at).toLocaleDateString([], { month: "short", day: "numeric" })}, ${days} ${days === 1 ? "day" : "days"} ago`;
};

/** The month without the parts that a missing subscription makes wrong: a pace and a comparison need every one. */
const partialView = (view: AzureView): AzureView => ({ ...view, month: { ...view.month, pace: null, lastMonth: 0 } });

const activeRules = (targets: TargetSide): CostTarget[] => (targets.rules ?? []).filter((rule) => rule.enabled);

/** The foot's line about the targets. */
export function targetWords(targets: TargetSide): BandWords {
  const rules = activeRules(targets);
  if (!targets.rules) return targets.error ? { text: "Targets could not be read", tone: "warn" } : { text: "Reading the targets", tone: "idle" };
  if (!rules.length) return { text: "No target is on", tone: "idle" };
  const over = rules.filter(isOver).length;
  const unknown = rules.filter((rule) => rule.status === "cannot-evaluate").length;
  const count = `${rules.length} ${rules.length === 1 ? "target" : "targets"}`;
  if (over) return { text: `${over} of ${count} over`, tone: "err" };
  if (unknown) return { text: `${unknown} of ${count} not checked`, tone: "warn" };
  if (targets.error) return { text: `${count}, not checked again`, tone: "warn" };
  return { text: `${count}, all under`, tone: "ok" };
}

/** Whether the answer holds a figure to judge the credit by. */
const creditKnown = (spend: DatabricksSpend | null): boolean => !!spend && (spendBars(spend)[0]?.usd ?? null) !== null;

/** The band's state: a passed target by name, else the credit, else an old reading, else every target is fine. */
export function billWords(azure: AzureSide | null, targets: TargetSide, credit: CreditSide | null, now: number): BandWords {
  const over = azure?.configured ? activeRules(targets).filter(isOver) : [];
  if (over.length) {
    const name = over[0]!.scope.name || over[0]!.name;
    return over.length === 1
      ? { text: `${name} over its target`, short: "1 over its target", tone: "err", title: over[0]!.name }
      : { text: `${over.length} targets over`, tone: "err", title: over.map((rule) => rule.name).join(", ") };
  }
  const spend = credit?.spend ?? null;
  const health = creditHealth(spend);
  if (health === "problem") return { text: "Databricks credit used up", short: "Credit spent", tone: "err" };
  const readable = spend && spend.status !== "error" && spend.status !== "no_access";
  if (health === "attention" && readable) return { text: "Databricks credit runs low", short: "Credit is low", tone: "warn" };
  if (azure?.configured && !azure.view && azure.error) return { text: "Azure could not be read", short: "Not read", tone: "warn" };
  if (azure?.view) {
    const stale = notRefreshed(azure.asOf, azure.error || now - azure.asOf > AZURE_OLD_MS, 0, now);
    if (stale) return { ...stale, short: "1 old reading" };
    const missing = missingSubscriptions(azure.view);
    if (missing) return { text: `${missing} ${missing === 1 ? "subscription" : "subscriptions"} not read`, short: `${missing} not read`, tone: "warn" };
    const failed = unreadSubscriptions(azure.view);
    if (failed) return { text: `${failed} ${failed === 1 ? "subscription" : "subscriptions"} not refreshed`, short: `${failed} not refreshed`, tone: "warn" };
    if (azure.rateLimit) return { text: "Azure is rate limiting", short: "Rate limited", tone: "warn", title: rateLimitText(azure.rateLimit, now) };
  }
  if (credit && ((!spend && credit.error) || health === "attention")) return { text: "Databricks could not be read", short: "Not read", tone: "warn" };
  if (spend && readingIsStale(spend, now)) return { text: "Databricks reading is old", short: "1 old reading", tone: "warn" };
  if (credit && notRefreshed(credit.at, credit.error, 0, now)) return { text: "Databricks not refreshed", short: "1 old reading", tone: "warn" };
  if (azure?.view?.flags.length) {
    const count = azure.view.flags.length;
    return { text: `${count} cost ${count === 1 ? "jump" : "jumps"} to check`, short: `${count} to check`, tone: "warn" };
  }
  // No figure for the credit is not a good one: never read, no spend in the answer, or no rights to it.
  const noCredit = !!credit && credit.configured && !creditKnown(spend);
  const unread = { short: "Credit not read", tone: credit?.at ? ("warn" as const) : ("idle" as const) };
  if (azure?.view) {
    const words = targetWords(targets);
    if (words.tone !== "ok") return words;
    return noCredit ? { text: "Targets fine, credit not read", ...unread } : { text: "Every target is fine", tone: "ok" };
  }
  if (azure && !azure.adminOnly && azure.configured) return { text: "Reading", tone: "idle" };
  if (spend && health === "ok") return { text: "Credit is fine", tone: "ok" };
  if (credit?.at && !credit.adminOnly) {
    if (noCredit) return { text: "Credit not read", ...unread };
    return { text: `${dollars(spend!.monthUsd ?? 0)} in Databricks this month`, tone: "ok" };
  }
  return { text: credit?.adminOnly || azure?.adminOnly ? "Admins only" : "Reading", tone: "idle" };
}

// ── the two boxes ───────────────────────────────────────────────────────────

const line = (text: string, warn = false): HTMLElement => el("p", { class: warn ? "sp-mu sp-warn" : "sp-mu" }, text);

/** One in another currency is outside the total, so for that one the total holds nothing. */
const keptText = (kept: AzureView["subscriptions"], all: number): string =>
  `${kept.length} of ${all} ${all === 1 ? "subscription" : "subscriptions"} not refreshed` +
  (kept.every((sub) => sub.counted) ? `, the total holds ${kept.length === 1 ? "its" : "their"} last reading.` : ".");

function azureBox(side: AzureSide, width: number, now: number): Child[] {
  const { view } = side;
  if (!side.configured) return [line(side.note ?? "Azure spend is not set up on this server.")];
  if (!view) return [line(side.error ? "Azure spend could not be read." : "Reading Azure spend...", !!side.error)];
  const stale = notRefreshed(side.asOf, side.error || now - side.asOf > AZURE_OLD_MS, 0, now);
  const all = view.subscriptions.length;
  const unread = missingSubscriptions(view);
  const kept = view.subscriptions.filter((sub) => sub.error && sub.read !== false);
  const late = [stale ? line(`${stale.text}.`, true) : null, side.rateLimit ? line(rateLimitText(side.rateLimit, now), true) : null];
  if (noneRead(view)) {
    return [
      el("p", { class: "sp-head" }, el("span", { class: "sp-big" }, "Not read"), " ", el("span", { class: "sp-mu" }, "in Azure this month")),
      line(all === 1 ? "The subscription could not be read." : `None of the ${all} subscriptions could be read.`, true),
      ...late,
    ];
  }
  const shown = unread ? partialView(view) : view;
  const month = monthLine(shown, now);
  const { pace, spent } = shown.month;
  // The first days of a month: "$0.00" over "No cost posted yet" says the same thing twice, and the first half as a figure.
  const none = !month.points.length;
  return [
    el(
      "p",
      { class: "sp-head" },
      el("span", { class: "sp-big" }, none ? "Nothing yet" : rounded(spent, view.currency)),
      " ",
      el("span", { class: "sp-mu" }, `in Azure this month${pace === null ? "" : `, on the way to ${rounded(pace, view.currency)}`}`),
    ),
    unread ? line(`${all - unread} of ${all} subscriptions read, the total is short.`, true) : null,
    kept.length ? line(keptText(kept, all), true) : null,
    monthChart(shown, month, width),
    none ? null : line(monthSentence(shown, month, unread > 0)),
    ...view.flags.slice(0, 1).map((flag) => line(`Check this: ${flag.resource} cost ${money(flag.cost, view.currency)} on ${azureDay(flag.day)}${view.flags.length > 1 ? `, and ${view.flags.length - 1} more under Targets` : ""}.`, true)),
    ...late,
  ];
}

/** The credit's box without its button: databricks.ts puts "Read again" and what went wrong under it. */
export function creditBox(spend: DatabricksSpend, now: number, failed = false): Child[] {
  const credit = hasCredit(spend) ? spend.creditUsd : null;
  const used = spendBars(spend)[0]?.usd ?? null;
  const health = creditHealth(spend);
  const old = readingIsStale(spend, now);
  const low = used !== null && !!credit && used >= credit * 0.75;
  const tone = health === "problem" ? "err" : low || old || failed || health === "attention" ? "warn" : used === null ? "idle" : "ok";
  const left = credit !== null && used !== null ? Math.max(0, credit - used) : null;
  const share = left !== null && credit ? (left / credit) * 100 : 0;
  const fill = el("i", low ? { "data-tone": health === "problem" ? "err" : "warn" } : {});
  fill.style.width = `${share}%`;
  const days = spendDays(spend);
  const top = Math.max(...(days ?? []).map((day) => day.usd), 0.01);
  const most = topProducts(spend)[0];
  const month = spend.monthUsd === null ? "" : `This month ${dollars(spend.monthUsd)}${most ? `, mostly ${most.name}` : ""}.`;
  const runs = !hasCredit(spend) ? "" : `${spend.cadence === "monthly" ? "A new credit every month until" : "Runs until"} ${dayText(spend.creditEnd)}.`;
  const readAt = spend.readAt ? Date.parse(spend.readAt) : Number.NaN;
  return [
    el(
      "span",
      { class: "sp-top", "data-tone": tone },
      el("span", { class: "band-dot", "aria-hidden": "true" }),
      el("span", { class: "sp-lab" }, "Databricks credit"),
      low ? el("span", { class: "sp-lab at-word" }, health === "problem" ? "Used up" : "Runs low") : null,
    ),
    el(
      "span",
      { class: "sp-big" },
      left !== null ? dollars(left) : used !== null ? dollars(used) : "Not known",
      " ",
      el("small", {}, left !== null ? `of ${dollars(credit!)} left` : used !== null ? "used this month" : credit !== null ? `of ${dollars(credit)} left` : ""),
    ),
    left === null
      ? null
      : el(
          "span",
          { class: "sp-bar cb-credit", role: "meter", "aria-label": "Databricks credit left", "aria-valuemin": "0", "aria-valuemax": String(credit), "aria-valuenow": String(left), "aria-valuetext": `${dollars(left)} of ${dollars(credit!)} left` },
          fill,
        ),
    days
      ? el(
          "span",
          { class: "cb-days", role: "img", "aria-label": `Daily spend for the last ${days.length} days, highest ${dollars(top)}` },
          ...days.map((day) => {
            const one = el("i");
            one.style.height = `${Math.max((day.usd / top) * 100, 2)}%`;
            return one;
          }),
        )
      : null,
    runs || month ? line([runs, month].filter(Boolean).join(" ")) : null,
    Number.isNaN(readAt) ? null : el("p", { class: old ? "sp-mu sp-warn" : "sp-mu", title: "Billing data lags a few hours." }, agoText(readAt, now)),
  ];
}

// ── the store and the band ──────────────────────────────────────────────────

let root: HTMLElement | null = null;
let azure: AzureSide | null = null;
let targets: TargetSide = { rules: null, error: null };
let credit: CreditSide | null = null;
let stopCards: (() => void) | null = null;
let observer: ResizeObserver | null = null;
let width = 640;

export const azureShown = (side: AzureSide | null): boolean => !cardGone("azure") && (side?.configured !== false || side.adminOnly || !!side.error);
export const creditShown = (side: CreditSide | null): boolean => !cardGone("credit") && (side?.configured !== false || !!side.error);

export function drawBill(): void {
  if (!root) return;
  const now = Date.now();
  const left = root.querySelector<HTMLElement>(".cb-azure");
  const right = root.querySelector<HTMLElement>(".cb-dbx");
  const both = root.querySelector<HTMLElement>(".cb-two");
  if (!left || !right || !both) return;
  const showAzure = azureShown(azure);
  const showCredit = creditShown(credit);
  left.hidden = !showAzure;
  right.hidden = !showCredit;
  both.classList.toggle("is-one", showAzure !== showCredit);
  for (const node of root.querySelectorAll<HTMLElement>("[data-side='azure']")) node.hidden = !showAzure;
  for (const node of root.querySelectorAll<HTMLElement>("[data-side='credit']")) node.hidden = !showCredit;
  // The band's gear opens the card that shows; with both, the credit's box has its own.
  const gear = root.closest(".admin-card")?.querySelector<HTMLElement>(".admin-card-top .admin-gear");
  if (gear) {
    gear.dataset.settings = showAzure || !showCredit ? "azure" : "credit";
    gear.setAttribute("aria-label", `Settings for ${gear.dataset.settings === "azure" ? "Azure spend" : "Databricks credit"}`);
  }
  right.querySelector<HTMLElement>(".admin-gear")?.toggleAttribute("hidden", !showAzure);
  if (showAzure) replaceIfChanged(left, azureBox(azure ?? { view: null, configured: true, adminOnly: false, note: null, error: null, asOf: 0 }, width, now));
  const foot = root.querySelector<HTMLElement>(".cb-targets");
  const words = targetWords(targets);
  if (foot) {
    foot.hidden = !showAzure || !azure?.view;
    foot.dataset.tone = words.tone;
    replaceIfChanged(foot, [el("span", { class: "band-dot", "aria-hidden": "true" }), el("span", {}, words.text)]);
  }
  setBandState(
    root.closest(".admin-card")?.querySelector<HTMLElement>(".band-st") ?? null,
    billWords(showAzure ? azure : null, targets, showCredit ? credit : null, now),
  );
}

export function publishAzure(side: AzureSide): void {
  azure = side;
  drawBill();
}
export function publishTargets(side: TargetSide): void {
  targets = side;
  drawBill();
}
export function publishCredit(side: CreditSide): void {
  credit = side;
  drawBill();
}

/** Draw into the band that holds *section* from now on; the chart follows the width of its box. */
export function startBill(section: HTMLElement): void {
  stopBill();
  root = section.matches(".cb") ? section : section.querySelector<HTMLElement>(".cb");
  stopCards = onCardState(drawBill);
  const box = root?.querySelector<HTMLElement>(".cb-azure");
  if (!box || typeof ResizeObserver === "undefined") return;
  observer = new ResizeObserver((entries) => {
    const next = Math.round(entries[entries.length - 1]?.contentRect.width ?? 0);
    if (next < 120 || next === width) return;
    width = next;
    drawBill();
  });
  observer.observe(box);
}

export function stopBill(): void {
  observer?.disconnect();
  observer = null;
  stopCards?.();
  stopCards = null;
  root = null;
  azure = null;
  credit = null;
  targets = { rules: null, error: null };
  width = 640;
}
