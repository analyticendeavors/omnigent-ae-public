// The Admin Center's Decision model card (2026-11-07): whether the outside judge model is on,
// how many calls it has used today, and the mode of each decision point.
//
// Why: the judge model is optional and off unless several server settings line up. The owner
// wanted to see its state next to the other Cloud cards, and to know which setting is missing
// without reading the server's logs. The card reads `GET /v1/ae/decision`
// (ae_omni_policies/decision_status.py), which carries numbers and labels only: never the
// endpoint, the key, the user list or the denylist.
//
// States: On when the model would answer the caller; Off when AE_DECISION_ENABLED is not set
// (the rows are muted and a visible line names the switch); amber when it is enabled but
// something is missing, with the reason in plain words; amber "Error" while the circuit breaker
// is open. When nothing is configured and it is not enabled the tile is `notSetUp`, so the card
// leaves the board and the footer names "Decision model" (board.ts). The switch hint is a
// tooltip in every state (hint.ts) and also a visible line only when Off.
//
// 2026-12-23 (the Cloud tab as three bands, the owner's vote): the card is a band (board.ts bandCard) and its rows
// are a picture of the path: who asks, the model with today's calls, what comes out. Why: "is it answering for me
// right now?" took reading four rows. The lines are green only while an answer goes through; yellow and broken
// while it is paused or out of calls for today; grey when it is off, set up wrong or not freshly read. The shadow
// results moved to the band's hint.
//
// Polling: every 60 s and on focus; a scheduled read is skipped while the tab is hidden.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { type DecisionReason, type DecisionStatus, describeError, fetchDecision } from "./api";
import { type BandTone, type BandWords, notRefreshed, setBandState } from "./board";
import { say } from "./computeTiles";
import { dayText } from "./databricks";
import { el } from "./dom";
import { closeOpenHint, hint } from "./hint";
import { circleCheckIcon, messageIcon, pauseCircleIcon, scaleIcon, slidersIcon } from "./icons";
import { type Health, registerRefresh, setTile, staleTile, type Tile } from "./tiles";

export const POLL_MS = 60_000;
export const SWITCH_LINE = "Switch: AE_DECISION_ENABLED in server.env. Per point: AE_DECISION_POINTS.";
const POINT_LABELS: Record<string, string> = {
  step_down: "Lead step-down",
  review_stop: "Review loop stop",
  agent_ask: "Agent questions",
  advisor: "Preset advisor",
};

/** A point's plain label; a point the card does not know shows its raw name. */
export function pointLabel(name: string): string {
  return POINT_LABELS[name] ?? name;
}

const REASON_TEXT: Record<Exclude<DecisionReason, "not_enabled">, string> = {
  no_endpoint: "On, but no endpoint is set (AE_DECISION_ENDPOINT)",
  no_key: "On, but no key is set (AE_DECISION_API_KEY)",
  no_denylist:
    "On, but the denylist file is missing or empty, so it refuses every call (AE_DECISION_DENYLIST_FILE)",
  no_users:
    "On, but no users are allowed: set AE_DECISION_USERS (on a single-user server, local)",
  not_allowed: "On, but you are not on the allowed list (AE_DECISION_USERS)",
};

/** The reason in plain words, naming the setting to fix. */
export function reasonText(reason: DecisionReason | undefined): string {
  if (!reason || reason === "not_enabled") return "Off";
  return REASON_TEXT[reason] ?? "On, but not available";
}

/** A clock time in the viewer's own clock: `1:00 PM`. */
function clockTime(ms: number): string {
  return new Date(ms).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

export type StateKind = "on" | "off" | "setup" | "paused" | "unset";

/** The card's state from the server's answer. */
export function stateOf(data: DecisionStatus): StateKind {
  // Not enabled and nothing set: the card leaves the board. A partly set up server shows Off.
  if (!data.enabled && !(data.set_up ?? data.configured)) return "unset";
  if (!data.enabled) return "off";
  // The reason comes first; a pause is said under it.
  if (!data.available) return "setup";
  return data.paused_until ? "paused" : "on";
}

/** "Decision-1" from the deployment name, as the model row says it. */
export function modelText(model: string | null): string {
  if (!model) return "Unknown";
  return model
    .split("-")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join("-");
}

/** "retires Feb 4, 2027" for a valid date, else null. */
export function retiresText(retires: string | null): string | null {
  return retires && /^\d{4}-\d{2}-\d{2}$/.test(retires) ? `retires ${dayText(retires)}` : null;
}

/** The line under the pill for the amber states, null when there is nothing to say. */
export function stateLines(data: DecisionStatus, now = Date.now()): string[] {
  const kind = stateOf(data);
  const lines: string[] = [];
  if (kind === "setup") {
    // No reason with an error: the server could not finish reading its own setup.
    lines.push(!data.reason && data.error ? "Status could not be read" : reasonText(data.reason));
  }
  if ((kind === "paused" || kind === "setup") && data.paused_until) {
    const until = Date.parse(data.paused_until);
    const when = Number.isNaN(until) ? "a few minutes" : clockTime(Math.max(until, now));
    lines.push(`Paused until ${when} after errors in a row; points use their normal rules.`);
  }
  return lines;
}

/** The first of the state lines, or null. */
export function stateLine(data: DecisionStatus, now = Date.now()): string | null {
  return stateLines(data, now)[0] ?? null;
}

export function decisionTile(data: DecisionStatus | null, error: unknown): Tile {
  if (!data) {
    return {
      id: "decision",
      value: error ? "Unknown" : "Reading...",
      note: error ? "could not be read" : "",
      health: error ? "attention" : "idle",
    };
  }
  const kind = stateOf(data);
  const calls = `${data.calls_today ?? 0} of ${data.daily_cap ?? 0} calls today`;
  if (kind === "unset") {
    return { id: "decision", value: "Not set up", note: "", health: "idle", notSetUp: true };
  }
  const health: Health = kind === "on" ? "ok" : kind === "off" ? "idle" : "attention";
  const value = { on: "On", off: "Off", setup: "Needs setup", paused: "Paused" }[kind];
  const brief = {
    on: "Decision model on",
    off: "Decision model off",
    setup: "Decision model needs setup",
    paused: "Decision model paused",
  }[kind];
  return {
    id: "decision",
    value,
    summary: brief,
    brief,
    note: kind === "off" ? "" : calls,
    health,
    title: stateLine(data) ?? undefined,
    ...(data.error ? { also: "part of it not read" } : {}),
  };
}

// ── the card ────────────────────────────────────────────────────────────────

/** The band's hint, in its header; activateDecision fills it. */
export function decisionHint(): HTMLElement {
  return el("span", { class: "decision-hint" });
}

/** The card's body; activateDecision fills it. */
export function decisionSection(): HTMLElement {
  return el("div", { class: "admin-block admin-decision" }, el("div", { class: "decision-body" }));
}

/** What it does, what it would have done, and the two switches (hint.ts HINT_MAX). */
export function hintText(data: DecisionStatus): string {
  const shadow = data.shadow?.would_act_7d ?? 0;
  const times = `${shadow.toLocaleString("en-US")} ${shadow === 1 ? "time" : "times"}`;
  return `Answers routine questions so you see fewer. Watch only: would act ${times} in 7 days. Switches: AE_DECISION_ENABLED, AE_DECISION_POINTS.`;
}

/** The band's state in words. */
export function stateWords(data: DecisionStatus | null, error: unknown): BandWords {
  if (!data) return error ? { text: "Could not be read", short: "Not read", tone: "warn" } : { text: "Reading...", tone: "idle" };
  switch (stateOf(data)) {
    case "unset":
      return { text: "Not set up", tone: "idle" };
    case "off":
      return { text: "Off", tone: "idle" };
    case "setup":
      return { text: "Check setup", tone: "warn" };
    case "paused":
      return { text: "Paused after errors", short: "Paused", tone: "warn" };
    default:
      return data.error ? { text: "On, partly read", tone: "warn" } : { text: "On", tone: "ok" };
  }
}

export interface Path {
  points: Array<{ name: string; label: string; mode: string }>;
  /** The lines and the model: green, yellow and broken, or grey. */
  tone: BandTone;
  calls: string;
  out: { name: string; words: string; tone: BandTone };
}

/** Who asks, the model, what comes out. *fresh* is false once the reads have failed for a while. */
export function pathOf(data: DecisionStatus, fresh = true): Path {
  const kind = stateOf(data);
  const points = (data.points ?? []).map(({ name, mode }) => ({ name, label: pointLabel(name), mode }));
  const count = (n: number | undefined) => (n ?? 0).toLocaleString("en-US");
  const base = { points, calls: `${count(data.calls_today)} of ${count(data.daily_cap)} today` };
  const rules = (words: string, tone: BandTone): Path => ({ ...base, tone, out: { name: "Normal rules", words, tone } });
  if (kind === "paused") {
    const until = Date.parse(data.paused_until ?? "");
    const when = Number.isNaN(until) ? "for a few minutes" : `until ${clockTime(until)}`;
    return rules(`after errors, ${when}`, fresh ? "warn" : "idle");
  }
  if (kind !== "on") return rules(kind === "setup" ? "until it is set up" : "while it is off", "idle");
  if (!points.some((point) => point.mode === "live")) return rules("no point is live", "idle");
  const tone = fresh && !data.error ? "ok" : "idle";
  return { ...base, tone, out: { name: "Answered", words: "without a card for you", tone } };
}

const POINT_ICONS: Record<string, () => SVGElement> = { agent_ask: () => messageIcon(18), advisor: () => slidersIcon(18) };

function pathNode(data: DecisionStatus, path: Path): HTMLElement {
  const model = modelText(data.model);
  const retires = retiresText(data.retires);
  const node = (icon: SVGElement, name: string, words: string, tone: BandTone, title = `${name}, ${words}`) =>
    el(
      "li",
      { class: "hs-node", "data-tone": tone, title },
      icon,
      el("b", {}, name),
      el("span", { class: "hs-words" }, words),
    );
  const line = () => el("li", { class: "hs-line", "data-tone": path.tone, "aria-hidden": "true" });
  return el(
    "ul",
    { class: "hs-path decision-path", "aria-label": "The way of a question" },
    el(
      "li",
      { class: "decision-asks" },
      el(
        "ul",
        { "aria-label": "Who asks" },
        ...(path.points.length ? path.points : [{ name: "", label: "No points listed", mode: "live" }]).map(({ name, label, mode }) =>
          el(
            "li",
            { class: "decision-pt", "data-point": name, "data-mode": mode },
            POINT_ICONS[name]?.() ?? null,
            el("span", { class: "decision-pt-name" }, label),
            mode === "live" ? null : el("span", { class: "decision-pt-mode" }, mode),
          ),
        ),
      ),
    ),
    line(),
    node(scaleIcon(32), model, path.calls, path.tone, [`${model}, ${path.calls}`, retires].filter(Boolean).join(", ")),
    line(),
    node(path.out.tone === "ok" ? circleCheckIcon(30) : pauseCircleIcon(30), path.out.name, path.out.words, path.out.tone),
  );
}

/** Draw the band from a good answer, or from a failed read. *at* is when *data* was read. */
export function renderDecision(
  card: HTMLElement,
  data: DecisionStatus | null,
  error: unknown,
  now = Date.now(),
  at = now,
): void {
  const body = card.querySelector<HTMLElement>(".decision-body")!;
  const about = card.querySelector<HTMLElement>(".decision-hint");
  const old = data ? notRefreshed(at, error, POLL_MS, now) : null;
  setBandState(card.querySelector<HTMLElement>(".band-st"), old ?? stateWords(data, error));
  const text = data ? hintText(data) : null;
  const button = about?.querySelector<HTMLElement>(".ae-hint-btn");
  if (text && button) {
    // In place: an open hint stays open and keeps the focus.
    if (button.dataset.hint !== text) {
      button.dataset.hint = text;
      about!.querySelector(".ae-hint-tip")!.textContent = text;
    }
  } else if (about) {
    // An open hint listens on the document; close it before its button goes.
    if (button?.getAttribute("aria-expanded") === "true") closeOpenHint();
    say(about, text, () => [text ? hint(text, "Decision model") : null]);
  }
  if (!data) {
    const words = error ? `Could not read the Decision model: ${describeError(error)}` : "Reading...";
    say(body, words, () => [el("p", { class: error ? "decision-note" : "meta" }, words)]);
    return;
  }
  const kind = stateOf(data);
  const path = pathOf(data, !old);
  const notes = [
    // The picture says a pause by itself; set up wrong, the pause is said under the reason.
    ...(kind === "setup" ? stateLines(data, now) : []),
    ...(error ? [`Showing the last answer: ${describeError(error)}`] : []),
    ...(data.error ? [`Part of the status could not be read (${data.error}).`] : []),
  ];
  const off = kind === "off" || kind === "setup";
  // A poll mostly brings the same answer: the page is left alone then.
  say(body, [path, notes, off, data.model, data.retires], () => [
    pathNode(data, path),
    ...notes.map((note) => el("p", { class: "decision-note" }, note)),
    off ? el("p", { class: "meta decision-switch" }, SWITCH_LINE) : null,
  ]);
}

let timer: ReturnType<typeof setTimeout> | null = null;
let onFocus: (() => void) | null = null;
let generation = 0;

/** Read and draw the band *root* (holding decisionSection and its state line) and keep it fresh. */
export function activateDecision(context: ExtensionContext, root: HTMLElement): void {
  if (!root.querySelector(".decision-body")) throw new Error("Decision model section is missing");
  // A change of state is said; the same words are never written twice (setBandState).
  root.querySelector(".band-st")?.setAttribute("aria-live", "polite");
  const mine = ++generation;
  const live = () => generation === mine;
  if (onFocus) {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
  }
  let data: DecisionStatus | null = null;
  let at = 0;
  let error: unknown = null;
  let reading: Promise<void> | null = null;
  const draw = () => {
    if (!live()) return;
    renderDecision(root, data, error, Date.now(), at);
    const tile = decisionTile(data, error);
    setTile(error && data ? staleTile(tile, error) : tile, at || undefined);
  };
  const refresh = (): Promise<void> => {
    if (reading) return reading;
    reading = fetchDecision(context)
      .then(
        (next) => {
          data = next;
          at = Date.now();
          error = null;
        },
        (failure: unknown) => {
          error = failure;
        },
      )
      .then(() => {
        if (!live()) return;
        draw();
        if (timer) clearTimeout(timer);
        timer = setTimeout(() => {
          if (live() && document.visibilityState === "visible") void refresh();
        }, POLL_MS);
      })
      .finally(() => {
        reading = null;
      });
    return reading;
  };
  draw();
  void refresh();
  registerRefresh("decision", () => (live() ? refresh() : undefined));
  onFocus = () => {
    if (document.visibilityState === "visible") void refresh();
  };
  window.addEventListener("focus", onFocus);
  document.addEventListener("visibilitychange", onFocus);
}

export function deactivateDecision(): void {
  generation++;
  if (timer) clearTimeout(timer);
  timer = null;
  if (onFocus) {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
  }
  onFocus = null;
}
