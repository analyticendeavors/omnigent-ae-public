// The AI work band (2026-12-23, the owner's vote for the Spend tab): what the work was worth, how many runs, a
// usual run; under it the five biggest chats beside the presets. The full lists stay what they were: "All
// chats" opens the Families panel (familyCost.ts) and "Presets" the preset page (presets.ts) under the boxes.
//
// Why a store here and not in either panel: the two answers come from two reads. Both panels hand over what
// they hold after every draw, and the band changes only when both have answered for the same window, so it
// never shows one box in 7 days and the other in 30. Until then the old boxes stay, with "Reading" beside the
// switch. The band sends no request of its own.

import {
  type CostUnit,
  type FamilyCostAnswer,
  type FamilyCostSettings,
  type FamilyRow,
  type ModelWatchAnswer,
  type PresetRow,
  type PresetsAnswer,
  type PresetSuggestionsAnswer,
} from "./api";
import { liveNeedsLink } from "./attentionStore";
import { money } from "./azure";
import { type BandWords, notRefreshed, setBandState } from "./board";
import { type Child, el, replaceIfChanged } from "./dom";
import * as families from "./familyCost";
import { chevronRightIcon } from "./icons";
import { servedModels } from "./modelWatch";
import * as presets from "./presets";
import { spendDays } from "./spend";
import { refreshOne } from "./tiles";

export const TOP_CHATS = 5;

export interface PresetSide {
  days: number;
  answer: PresetsAnswer | null;
  error: unknown;
  adminOnly: boolean;
  suggestions: PresetSuggestionsAnswer | null;
  watch: ModelWatchAnswer | null;
  /** When this page last read it well. */
  at: number;
}

export interface FamilySide {
  days: number;
  answer: FamilyCostAnswer | null;
  error: unknown;
  settings: FamilyCostSettings;
  at: number;
}

export type AiPart = "families" | "presets";
type Fold = "insights" | "suggestions" | "models";

interface Shown {
  presets: PresetSide | null;
  families: FamilySide | null;
}

const latest: Shown = { presets: null, families: null };
let shown: Shown | null = null;
let root: HTMLElement | null = null;
/** The side a press on "Try again" is reading now. */
let again: AiPart | null = null;
let openChat: ((lead: string) => void) | null = null;
let openFold: ((id: Fold) => void) | null = null;

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const windowText = (days: number) => (days === 7 ? "this week" : `in ${days} days`);
const whole = (usd: number) => `$${Math.round(usd).toLocaleString("en-US")}`;

const presetsReady = (side: PresetSide | null) => side?.answer?.state === "ready" && !!side.answer.kpis;
const familiesReady = (side: FamilySide | null) => side?.answer?.state === "ready";

/** The side has said something about the window now chosen: an answer, a failure, or "admins only". */
const settledPresets = (side: PresetSide | null) =>
  !!side && side.days === spendDays() && (side.adminOnly || !!side.error || (!!side.answer && side.answer.state !== "warming"));
const settledFamilies = (side: FamilySide | null) =>
  !!side && side.days === spendDays() && (!!side.error || familiesReady(side));

/** Null, or the words for a side whose numbers are old: the page's last read failed, or the server's answer is
 *  old. One failed read is enough: these numbers are money, and the next good read takes the words away. */
function staleWords(at: number, error: unknown, serverStale: boolean, serverAt: number, now: number): BandWords | null {
  if (serverStale) return notRefreshed(serverAt, true, 0, now);
  return notRefreshed(at, error, 0, now);
}

/** An old answer is old here also while the server works on the next one ("refreshing"). */
const presetsStale = (side: PresetSide, now: number) => {
  const read = presets.answerTime(side.answer);
  return staleWords(side.at, side.error, read > 0 && now - read > presets.STALE_MS, read, now);
};
const familiesStale = (side: FamilySide, now: number) =>
  staleWords(side.at, side.error, families.answerIsStale(side.answer, now), families.answerTime(side.answer), now);

/** The band's state: a chat over its limit, else what could not be read, else what the work was worth. */
export function aiWords(view: Shown, now: number): BandWords {
  const over = view.families ? families.flaggedTotal(view.families.answer, view.families.settings) : 0;
  if (over) {
    const title = view.families ? families.needsYou(view.families.answer, view.families.settings) : null;
    return { text: `${plural(over, "chat")} over ${over === 1 ? "its" : "their"} limit`, short: `${over} over the limit`, tone: "err", title: title ?? undefined };
  }
  const lost = [
    view.presets && !presetsReady(view.presets) && (view.presets.error || view.presets.answer?.state === "error") ? "Presets" : "",
    view.families && !familiesReady(view.families) && view.families.error ? "Chats" : "",
  ].filter(Boolean);
  if (lost.length) return { text: lost.length > 1 ? "Could not be read" : `${lost[0]} could not be read`, short: "Not read", tone: "warn" };
  const stale = (view.presets && presetsStale(view.presets, now)) || (view.families && familiesStale(view.families, now));
  if (stale) return stale;
  if (view.families && familiesReady(view.families)) {
    const { totals } = view.families.answer!;
    if (totals) return { text: `${whole(totals.cost_usd)} ${windowText(view.families.days)}`, tone: "ok" };
  }
  return { text: "Reading", tone: "idle" };
}

function timeChange(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "nothing to compare with";
  const minutes = Math.round(seconds / 60);
  return minutes === 0 ? "same as before" : `${Math.abs(minutes)} min ${minutes > 0 ? "longer" : "shorter"} than before`;
}

const figure = (label: string, value: string, sub: string): HTMLElement =>
  el(
    "div",
    { class: "sp-box ai-fig" },
    el("span", { class: "sp-lab" }, label),
    el("span", { class: "sp-big" }, value),
    el("span", { class: "sp-mu" }, sub),
  );

/** A figure whose read failed: the words and a way on, in the figure's place. */
const lostFigure = (label: string, side: AiPart): HTMLElement =>
  el(
    "div",
    { class: "sp-box ai-fig" },
    el("span", { class: "sp-lab" }, label),
    el("span", { class: "sp-mu sp-warn" }, "Could not be read"),
    el("button", { type: "button", class: "btn band-btn ai-again", "data-again": side, "data-focus-key": `again:${side}`, "aria-label": `Try again to read ${label.toLowerCase()}` }, "Try again"),
  );

/** What the work was worth. The total comes from the same answer as the chats beside it, never from the preset
 *  runs: those are fewer chats and leave out cache reads, so a chat could show more than the total. That answer has
 *  no earlier window, so there is no "up" or "down". Always dollars, with the tokens small. */
function worth(side: FamilySide | null, when: string): HTMLElement {
  const label = `Worth${when}`;
  const totals = familiesReady(side) ? side!.answer!.totals : undefined;
  if (!totals) return side?.error ? lostFigure(label, "families") : figure(label, familiesReady(side) ? "Not known" : "Reading", "at list prices");
  const { partial, history_since: since } = side!.answer!;
  return figure(label, whole(totals.cost_usd), `at list prices, ${families.tokensText(totals.tokens_total)} tokens${partial && since ? `, counted since ${since}` : ""}`);
}

function figures(view: Shown, chatsWhen: string, when: string): HTMLElement[] {
  const side = view.presets;
  const first = worth(view.families, chatsWhen);
  // The preset runs are for admins; the chats' total is not.
  if (side?.adminOnly) return [first];
  const k = presetsReady(side) ? side!.answer!.kpis! : null;
  if (!k) {
    if (side?.error || side?.answer?.state === "error") return [first, lostFigure(`Runs${when}`, "presets")];
    return [first, figure(`Runs${when}`, "Reading", ""), figure(`A usual run${when}`, "Reading", "")];
  }
  const stuck = k.hung_runs === null || k.hung_runs === undefined ? "stuck runs not recorded" : k.hung_runs ? `${k.hung_runs} got stuck` : "none got stuck";
  return [
    first,
    figure(`Runs${when}`, k.runs.toLocaleString("en-US"), stuck),
    figure(`A usual run${when}`, presets.minutesText(k.median_wall_s), timeChange(k.wall_change_s)),
  ];
}

const bar = (percent: number): HTMLElement => {
  const fill = el("i");
  fill.style.width = `${Math.min(100, Math.max(0, percent))}%`;
  return el("span", { class: "sp-bar", "aria-hidden": "true" }, fill);
};

const line = (text: string): HTMLElement => el("p", { class: "sp-mu ai-line" }, text);

function chatRow(row: FamilyRow, rows: readonly FamilyRow[], unit: CostUnit, side: FamilySide): HTMLElement {
  const over = families.isFlagged(row, side.settings, side.answer);
  const totals = side.answer?.totals;
  const sum = totals ? (unit === "dollars" ? totals.cost_usd : totals.tokens_total) : 0;
  const share = sum > 0 ? `${Math.round((families.spendOf(row, unit) / sum) * 100)}%` : "";
  const name = row.title || row.lead_id.slice(0, 8);
  return el(
    "li",
    {},
    el(
      "button",
      { type: "button", class: "ai-row", "data-focus-key": `chat:${row.lead_id}`, "data-lead": row.lead_id, ...(over ? { "data-tone": "err" } : {}) },
      el("b", { title: name }, name),
      el(
        "span",
        { class: "ai-amount", title: families.hoverText(unit, row) },
        unit === "dollars" ? whole(row.cost_usd) : families.figureText(unit, row.cost_usd, row.tokens.total),
        " ",
        el("small", {}, over ? "over the limit" : share),
      ),
      bar(families.sharePct(row, rows, unit)),
    ),
  );
}

function chatsBox(side: FamilySide | null, now: number, when: string): Child[] {
  const head = el("h4", { class: "sp-lab" }, `Biggest chats${when}`);
  if (!side || !familiesReady(side)) return [head, side?.error ? el("p", { class: "sp-mu ai-line sp-warn" }, "The chats could not be read.") : line("Reading the chats...")];
  const unit = side.settings.unit;
  const all = families.rankFamilies(side.answer!.families ?? [], unit);
  const stale = familiesStale(side, now);
  return [
    head,
    stale ? el("p", { class: "sp-mu ai-line sp-warn" }, stale.text) : null,
    all.length
      ? el("ul", { class: "ai-rows" }, ...all.slice(0, TOP_CHATS).map((row) => chatRow(row, all, unit, side)))
      : line(`No chat spent anything in the last ${side.days} days.`),
  ];
}

/** "A usual run costs $10.65 with Solo, $5.92 with Balanced.": the medians of the two presets with the most runs, the dearer
 *  one first. "Usual", since a few long runs make the mean, and so the total beside it, much higher. */
export function runCostText(rows: readonly PresetRow[], tokens: boolean): string {
  const cost = (row: PresetRow) => (tokens ? row.median_tokens : row.median_cost);
  const two = [...rows]
    .filter((row) => row.runs > 0 && cost(row) !== null && cost(row) !== undefined)
    .sort((a, b) => b.runs - a.runs)
    .slice(0, 2)
    .sort((a, b) => (cost(b) ?? 0) - (cost(a) ?? 0));
  if (!two.length) return "";
  const text = (row: PresetRow) => (tokens ? `${presets.tokensText(cost(row))} tokens` : money(cost(row)!));
  const [first, second] = two;
  return `A usual run ${tokens ? "uses" : "costs"} ${text(first!)} with ${first!.name}${second ? `, ${text(second)} with ${second.name}` : ""}.`;
}

function partRow(id: Fold, text: string, warn: boolean): HTMLElement {
  return el(
    "button",
    { type: "button", class: "ai-part", "data-fold-part": id, "data-focus-key": `part:${id}`, "data-tone": warn ? "warn" : "ok" },
    el("span", { class: "band-dot", "aria-hidden": "true" }),
    el("span", {}, text),
    chevronRightIcon(),
  );
}

function presetsBox(side: PresetSide | null, now: number, when: string): Child[] {
  const head = el("h4", { class: "sp-lab" }, `Presets${when}`);
  if (side?.adminOnly) return [head, line("Preset insights are for admins.")];
  const view = side?.answer ?? null;
  if (!side || !view || view.state !== "ready") {
    const bad = side?.error || view?.state === "error";
    return [head, bad ? el("p", { class: "sp-mu ai-line sp-warn" }, view?.note || "The presets could not be read.") : line("Reading the presets...")];
  }
  const tokens = presets.showOf(view) === "tokens";
  const spent = (row: PresetRow) => (tokens ? (row.total_tokens ?? 0) : row.daily.reduce((sum, day) => sum + (day ?? 0), 0));
  const rows = [...(view.presets ?? [])].sort((a, b) => spent(b) - spent(a));
  const top = Math.max(...rows.map(spent), 0);
  const stale = presetsStale(side, now);
  const compare = runCostText(rows, tokens);
  const takes = presets.shownTakeaways(view);
  const warns = takes.filter((take) => take.level === "warn").length;
  const open = presets.visibleSuggestions(side.suggestions).open;
  const models = servedModels(side.watch).length;
  const quiet = side.watch?.report_stale === true;
  const parts = [
    takes.length ? partRow("insights", `${plural(takes.length, "insight")}${warns ? `, ${plural(warns, "warning")}` : ""}`, warns > 0) : null,
    open ? partRow("suggestions", `${plural(open, "suggestion")} from the review`, false) : null,
    models ? partRow("models", `${plural(models, "new model")} on your plan${quiet ? ", check is late" : ""}`, quiet) : null,
  ].filter((node): node is HTMLElement => node !== null);
  return [
    head,
    stale ? el("p", { class: "sp-mu ai-line sp-warn" }, stale.text) : null,
    rows.length
      ? el(
          "ul",
          { class: "ai-rows" },
          ...rows.slice(0, TOP_CHATS).map((row) =>
            el(
              "li",
              { class: "ai-row" },
              el("b", { title: row.name }, row.name),
              el(
                "span",
                { class: "ai-amount" },
                tokens ? presets.tokensText(spent(row)) : whole(spent(row)),
                " ",
                el("small", {}, plural(row.runs, "run")),
              ),
              bar(top > 0 ? (spent(row) / top) * 100 : 0),
            ),
          ),
        )
      : line(`No runs in the last ${side.days} days.`),
    compare ? line(`${compare}${tokens ? " Runs are counted without cache reads, chats with them." : ""}`) : null,
    parts.length ? el("div", { class: "ai-parts" }, ...parts) : null,
  ];
}

const place = (selector: string): HTMLElement | null => root?.querySelector<HTMLElement>(selector) ?? null;

function draw(): void {
  if (!root) return;
  const settled = settledPresets(latest.presets) && settledFamilies(latest.families);
  if (settled) shown = { ...latest };
  // Before the first full answer each side shows as it lands: both are of the same window then.
  const view = shown ?? latest;
  const now = Date.now();
  const figs = place(".ai-figs");
  const chats = place(".ai-chats");
  const box = place(".ai-presets");
  if (!figs || !chats || !box) return;
  // The full list under the boxes draws its own answer as it lands, so while these wait for the other one they
  // carry the days they are of: two periods never stand on the screen without a word.
  const waits = !settled && shown !== null;
  // Before the first full answer that holds for each side that has figures.
  const days = (side: { days: number } | null, ready: boolean): string =>
    !settled && side && (waits || ready) && side.days !== spendDays() ? `, ${side.days} days` : "";
  const chatsWhen = days(view.families, familiesReady(view.families));
  const when = days(view.presets, presetsReady(view.presets));
  replaceIfChanged(figs, figures(view, chatsWhen, when));
  replaceIfChanged(chats, chatsBox(view.families, now, chatsWhen));
  replaceIfChanged(box, presetsBox(view.presets, now, when));
  const note = place(".ai-reading");
  const text = waits || again || chatsWhen || when ? `Reading ${spendDays()} days...` : "";
  if (note && note.textContent !== text) note.textContent = text;
  setBandState(root.closest(".admin-card")?.querySelector<HTMLElement>(".band-st") ?? null, aiWords(view, now));
}

export function publishPresets(side: PresetSide): void {
  if (again === "presets") again = null;
  latest.presets = side;
  draw();
}

export function publishFamilies(side: FamilySide): void {
  if (again === "families") again = null;
  latest.families = side;
  draw();
}

/** What a press on a chat or on one of the three rows does; each panel hands in its own. */
export function onOpenChat(open: (lead: string) => void): void {
  openChat = open;
}
export function onOpenFold(open: (id: Fold) => void): void {
  openFold = open;
}

/** Draw into the band that holds *section* (from aiWorkSection) from now on. */
export function startAiWork(section: HTMLElement): void {
  root = section.querySelector<HTMLElement>(".ai-work") ?? section;
  latest.presets = null;
  shown = null;
}

export function stopAiWork(): void {
  root = null;
  shown = null;
  again = null;
  latest.presets = null;
  latest.families = null;
  openChat = null;
  openFold = null;
}

/** The band's body: the figures, the two boxes, the foot, and the two full lists closed under it. */
export function aiWorkSection(lists: Record<AiPart, HTMLElement>, toggle: HTMLElement, ...top: HTMLElement[]): HTMLElement {
  const names: Record<AiPart, string> = { families: "All chats", presets: "Presets" };
  const buttons = {} as Record<AiPart, HTMLButtonElement>;
  const more = el("div", { class: "sp-more", hidden: true }, el("div", { class: "ai-top" }, ...top), lists.families, lists.presets);
  const setPart = (part: AiPart | null) => {
    more.hidden = part === null;
    for (const id of Object.keys(names) as AiPart[]) {
      lists[id].hidden = id !== part;
      buttons[id].setAttribute("aria-expanded", String(id === part));
    }
  };
  for (const id of Object.keys(names) as AiPart[]) {
    const node = el(
      "button",
      { type: "button", class: "btn band-btn sp-open", "data-part": id, "aria-expanded": "false", "aria-controls": lists[id].id },
      names[id],
      chevronRightIcon(),
    );
    node.addEventListener("click", () => setPart(node.getAttribute("aria-expanded") === "true" ? null : id));
    buttons[id] = node;
  }
  const figs = el("div", { class: "ai-figs" });
  figs.addEventListener("click", (event) => {
    const side = (event.target as HTMLElement).closest<HTMLElement>("[data-again]")?.dataset.again;
    if (!side || again) return;
    again = side as AiPart;
    draw();
    // The panels' own reads, as the page's "Read everything again" sends them (tiles.ts).
    refreshOne(side === "families" ? "family" : "presets");
  });
  const chats = el("div", { class: "sp-box sp-list ai-chats" });
  const box = el("div", { class: "sp-box sp-list ai-presets" });
  // One listener each: the rows inside are redrawn, these places are not.
  chats.addEventListener("click", (event) => {
    const lead = (event.target as HTMLElement).closest<HTMLElement>("[data-lead]")?.dataset.lead;
    if (!lead) return;
    setPart("families");
    openChat?.(lead);
  });
  box.addEventListener("click", (event) => {
    const id = (event.target as HTMLElement).closest<HTMLElement>("[data-fold-part]")?.dataset.foldPart;
    if (!id) return;
    setPart("presets");
    openFold?.(id as Fold);
  });
  setPart(null);
  return el(
    "div",
    { class: "admin-block admin-presets ai-work band-body" },
    figs,
    el("div", { class: "ai-two" }, chats, box),
    el(
      "div",
      { class: "band-foot" },
      toggle,
      el("span", { class: "sp-mu ai-reading", role: "status" }),
      liveNeedsLink("family"),
      el("span", { class: "band-acts" }, buttons.families, buttons.presets),
    ),
    more,
  );
}
