// The Deploys card's line (2026-12-22, the Ship tab redesign, vote "Deploys B"): the running release,
// a line, then the next release. A hold is a gate on the line.
//
// Why: the owner holds deploys before a demo or a long run and wants to read in one look what runs, what
// waits and what stops it. The half width card said it in up to five lines beside a ring.
//
// `lineState` is pure: the two answers and their errors in, the words and tones out. `lineNodes` builds the
// track once and `drawLine` updates it in place, so a redraw never restarts the gate's motion. deploys.ts
// keeps the reads, the actions and the tiles.

import type { DeployHold } from "./api";
import { describeError } from "./api";
import { whenText } from "./databricks";
import { el, replaceChildren } from "./dom";
import type { Release } from "./header";
import { pauseIcon } from "./icons";

// ── words ───────────────────────────────────────────────────────────────────

/** "pat.lee" for "pat.lee@example.com"; a value with no "@" stays whole. */
export function holderName(setBy: string): string {
  const at = setBy.indexOf("@");
  return at > 0 ? setBy.slice(0, at) : setBy;
}

/** The release line's sentence when the newest release cannot be told, with the reason when there is one. */
export function unknownText(reason: string | null): string {
  return reason ? `The newest release is unknown (${reason}).` : "The newest release is unknown.";
}

/**
 * "The server lacks 1 setting config/server.env.example sets: AE_X.", or null
 * when none is missing (2026-10-20: a missed AE_LIMITS_STATE_FILE blanked the
 * Usage card after every deploy, and nothing said so).
 */
export function envText(missing: string[] | null | undefined): string | null {
  if (!missing?.length) return null;
  const what = missing.length === 1 ? "setting" : "settings";
  return `The server lacks ${missing.length} ${what} config/server.env.example sets: ${missing.join(", ")}.`;
}

/** "1 h 12 min left", rounded up to the minute. */
export function leftText(seconds: number): string {
  const minutes = Math.max(1, Math.ceil(seconds / 60));
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours === 0) return `${rest} min left`;
  return rest === 0 ? `${hours} h left` : `${hours} h ${rest} min left`;
}

/** "1:50" for 1 h 50 min left, rounded up to the minute. */
export function clockLeft(seconds: number): string {
  const minutes = Math.max(1, Math.ceil(seconds / 60));
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
}

/** Seconds left on *hold*, counted down from when its answer arrived (`at`). */
export function secondsLeft(hold: DeployHold, at: number, now: number): number {
  return Math.max(0, hold.remaining_s - (now - at) / 1000);
}

/**
 * Its time has passed and no read has said it is over: the reads failed, or the check is still out. The
 * page then claims neither a hold nor its end.
 */
export function holdOverdue(hold: DeployHold | null, at: number, now: number): boolean {
  return hold !== null && hold.held && !hold.error && secondsLeft(hold, at, now) <= 0;
}

/** "4 busy chats", "1 busy chat". */
const busyChats = (count: number): string => `${count} busy ${count === 1 ? "chat" : "chats"}`;

/** "v0.18.0.6" for "ae-v0.18.0.6". */
export const releaseName = (tag: string): string => tag.replace(/^ae-/, "");

// ── the state ───────────────────────────────────────────────────────────────

/** One end of the line. `ok` runs, `wait` waits, `idle` is a dashed point with muted words. */
export interface LineEnd {
  name: string;
  word: string;
  tone: "ok" | "wait" | "idle";
  /** The whole release tag, for a tooltip. */
  full?: string;
}

/** One sentence under the line; `wrong` is drawn red. */
export interface LineNote {
  text: string;
  wrong: boolean;
  /** The holder inside *text*: the words before the name, the name, and the whole address for a tooltip. */
  by?: { lead: string; name: string; full: string };
}

export interface LineState {
  from: LineEnd;
  to: LineEnd;
  /** The gate's clock ("1:23") and the same in words, or null with no hold on. */
  gate: { clock: string; left: string } | null;
  /** Null until a first answer about the hold: the gate drops and lifts only between two known states. */
  held: boolean | null;
  /** `flow` green, `held` green to amber then grey past the gate, `wait` amber, `none` grey. */
  wire: "flow" | "held" | "wait" | "none";
  notes: LineNote[];
}

/** What the page read last. An error leaves the last good answer beside it. */
export interface LineInput {
  release: Release | null;
  releaseError: unknown;
  hold: DeployHold | null;
  holdError: unknown;
  /** When the hold's answer arrived, for counting its time down. */
  holdAt: number;
  now: number;
  /** The viewer's own login, when the page already knows it. */
  me?: string;
}

const sameLogin = (a: string, b: string | undefined): boolean =>
  !!b && a.trim().toLowerCase() === b.trim().toLowerCase();

/**
 * "Held until 11:28 PM by you."; a chat's hold names its chat and says "at the latest", since it ends early
 * when that chat goes idle, closes or fails.
 */
function heldNote(hold: DeployHold, now: number, me: string | undefined): LineNote {
  const until = hold.until ? Date.parse(hold.until) : Number.NaN;
  const chat = hold.kind === "chat";
  const forChat = chat ? ` for the chat "${hold.title || hold.session_id || "untitled"}"` : "";
  const end = Number.isNaN(until) ? "" : ` until ${whenText(until, now)}${chat ? " at the latest" : ""}`;
  const lead = `Held${forChat}${end}`;
  if (!hold.set_by) return { text: `${lead}.`, wrong: false };
  const name = sameLogin(hold.set_by, me) ? "you" : holderName(hold.set_by);
  const by = chat && end ? `${lead}, by ` : `${lead} by `;
  return { text: `${by}${name}.`, wrong: false, by: { lead: by, name, full: hold.set_by } };
}

/** "The hold should have ended at 11:28 PM; not confirmed yet." */
function overdueText(hold: DeployHold, now: number): string {
  const until = hold.until ? Date.parse(hold.until) : Number.NaN;
  return `The hold should have ended${Number.isNaN(until) ? "" : ` at ${whenText(until, now)}`}; not confirmed yet.`;
}

export function lineState(input: LineInput): LineState {
  const { release, releaseError, hold, holdError, now } = input;
  const overdue = holdOverdue(hold, input.holdAt, now);
  const on = hold !== null && hold.held && !hold.error && !overdue ? hold : null;
  /** No hold is on, as far as an answer says. */
  const free = hold !== null && !on && !overdue;
  /** The hold's first answer is still out, so nothing says yet what a release waits for. */
  const holdOut = !hold && !holdError;
  const waiting = release?.state === "waiting";
  const reading = !release && !releaseError;

  const unread = reading ? "Reading..." : "Unknown";
  const from: LineEnd = release?.running
    ? { name: releaseName(release.running), word: "Running", tone: "ok", full: release.running }
    : { name: "Release", word: unread, tone: "idle" };

  let to: LineEnd;
  if (release && waiting) {
    to = {
      name: release.latest ? releaseName(release.latest) : "Newer release",
      word: "Waiting",
      tone: "wait",
      full: release.latest ?? undefined,
    };
  } else {
    let word = unread;
    // A hold nobody could read says nothing about what happens next, so the word claims nothing.
    if (release?.state === "current") word = free ? "Goes out by itself" : holdOut ? "Reading..." : "None waiting";
    to = { name: "Next release", word, tone: "idle" };
  }

  const wrong: string[] = [];
  if (holdError) wrong.push(`The hold could not be read (${describeError(holdError)}).`);
  if (hold?.error) wrong.push(`The hold could not be read (${hold.error}), so deploys go ahead.`);
  if (releaseError) wrong.push(`The release could not be read (${describeError(releaseError)}).`);
  else if (release?.error) wrong.push(unknownText(release.error));
  const drift = envText(release?.env_missing);
  if (drift) wrong.push(drift);
  const notes: LineNote[] = wrong.map((text) => ({ text, wrong: true }));

  const say = (text: string) => notes.push({ text, wrong: false });
  if ((holdError && hold && !overdue) || (releaseError && release)) say("Showing the last answer.");
  if (hold && overdue) say(overdueText(hold, now));
  if (release?.state === "unknown" && !release.error) say(unknownText(null));
  const busy = release?.mid_turn ?? 0;
  if (on) {
    notes.push(heldNote(on, now, input.me));
    if (waiting) say(busy > 0 ? `After that it waits for ${busyChats(busy)}.` : "After that it goes out by itself.");
    else if (release?.state === "current") say("After that the next release goes out by itself.");
  } else if (waiting && !holdOut) {
    if (busy > 0) say(`Waits for ${busyChats(busy)}.`);
    else if (free) say("It goes out by itself soon.");
  }

  const left = on ? secondsLeft(on, input.holdAt, now) : 0;
  return {
    from,
    to,
    gate: on ? { clock: clockLeft(left), left: leftText(left) } : null,
    held: hold ? on !== null : null,
    // Not confirmed over: neither green nor amber, which both say that no hold is on.
    wire: on ? "held" : overdue ? "none" : waiting ? "wait" : from.tone === "ok" && release?.state === "current" ? "flow" : "none",
    notes,
  };
}

// ── drawing ─────────────────────────────────────────────────────────────────

/** How long the gate takes to drop and to lift; dl-drop and dl-lift in deployLine.css run as long. */
export const DROP_MS = 260;
export const LIFT_MS = 220;

/** Each gate's one motion timer, so a new move or a closed page ends the move before it. */
const moves = new WeakMap<HTMLElement, ReturnType<typeof setTimeout>>();

/** End the gate's motion now, in the place it was going to. */
export function settleGate(track: HTMLElement): void {
  const gate = track.querySelector<HTMLElement>(".dl-gate");
  if (!gate) return;
  clearTimeout(moves.get(gate));
  moves.delete(gate);
  if (gate.classList.contains("is-lifting")) gate.hidden = true;
  // A class left on would play the drop again each time the tab is shown.
  gate.classList.remove("is-dropping", "is-lifting");
}

function moveGate(track: HTMLElement, gate: HTMLElement, name: "is-dropping" | "is-lifting", ms: number): void {
  gate.classList.add(name);
  moves.set(gate, setTimeout(() => settleGate(track), ms));
}

const endNode = (side: "from" | "to"): HTMLElement =>
  el(
    "div",
    { class: `dl-end dl-${side}` },
    el("span", { class: "dl-point", "aria-hidden": "true" }),
    el("div", { class: "dl-text" }, el("div", { class: "dl-name" }), el("div", { class: "dl-word" })),
  );

/** The track: two ends, the gate between two lengths of line. `drawLine` fills it. */
export function lineNodes(): HTMLElement {
  return el(
    "div",
    { class: "dl-track" },
    endNode("from"),
    el("span", { class: "dl-wire", "aria-hidden": "true" }),
    el("span", { class: "dl-gate", role: "img", hidden: true }, pauseIcon(), el("span", { class: "dl-clock" }, el("span", { class: "dl-less" }, "Held "), el("span"))),
    el("span", { class: "dl-wire dl-past", "aria-hidden": "true" }),
    endNode("to"),
  );
}

/** "Next release" and "None waiting" read "Next" and "None" beside a gate on the smallest cards (deployLine.css). */
function shorter(words: string): Array<Node | string> {
  const [, first, rest] = /^(Next|None)( .+)$/.exec(words) ?? [];
  return first && rest ? [first, el("span", { class: "dl-less" }, rest)] : [words];
}

function drawEnd(node: HTMLElement, end: LineEnd): void {
  node.dataset.tone = end.tone;
  const name = node.querySelector<HTMLElement>(".dl-name")!;
  // "v0.18.0.6" reads ".6" on a narrow card; the front stays there for a screen reader.
  const [, front, build] = /^(v\d+\.\d+\.\d+)(\.\d+)$/.exec(end.name) ?? [];
  replaceChildren(name, build ? [el("span", { class: "dl-front" }, front), build] : shorter(end.name));
  if (end.full) name.title = end.full;
  else name.removeAttribute("title");
  replaceChildren(node.querySelector<HTMLElement>(".dl-word")!, shorter(end.word));
}

const mayMove = (): boolean =>
  typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: no-preference)").matches;

function drawGate(track: HTMLElement, state: LineState): void {
  const gate = track.querySelector<HTMLElement>(".dl-gate")!;
  const was = track.dataset.held;
  if (state.held === null) delete track.dataset.held;
  else track.dataset.held = String(state.held);
  if (state.gate) {
    const label = `Held, ${state.gate.left}`;
    gate.querySelector(".dl-clock")!.lastElementChild!.textContent = state.gate.clock;
    gate.setAttribute("aria-label", label);
    gate.title = label;
    // A redraw during the drop lets it go on.
    if (was === "true") return;
    settleGate(track);
    gate.removeAttribute("aria-hidden");
    gate.hidden = false;
    if (was === "false" && mayMove()) moveGate(track, gate, "is-dropping", DROP_MS);
    return;
  }
  // And a redraw during the lift.
  if (gate.classList.contains("is-lifting")) return;
  settleGate(track);
  if (was === "true" && mayMove()) {
    gate.setAttribute("aria-hidden", "true");
    moveGate(track, gate, "is-lifting", LIFT_MS);
  } else {
    gate.hidden = true;
  }
}

/** Update the track and the line of words under it (*note*, hidden when there is nothing to say). */
export function drawLine(track: HTMLElement, note: HTMLElement, state: LineState): void {
  drawEnd(track.querySelector<HTMLElement>(".dl-from")!, state.from);
  drawEnd(track.querySelector<HTMLElement>(".dl-to")!, state.to);
  track.dataset.wire = state.wire;
  drawGate(track, state);
  note.hidden = state.notes.length === 0;
  replaceChildren(
    note,
    state.notes.flatMap((line, i) => [
      i ? " " : null,
      el(
        "span",
        { class: line.wrong ? "dl-say dl-wrong" : "dl-say" },
        // The name never breaks mid-word; the full address is its tooltip.
        ...(line.by
          ? [line.by.lead, el("span", { class: "dl-holder", title: line.by.full }, line.by.name), "."]
          : [line.text]),
      ),
    ]),
  );
}
