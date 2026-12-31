// The Admin Center's Deploys section (2026-10-19): the release the box runs,
// whether a newer one is waiting, and a hold that pauses the box's automatic
// deploys for 1, 2 or 3 hours.
//
// Why: a deploy restarts the server, and the owner kept stopping the auto-update
// timer by hand before a demo or a long run, then had to remember to start it
// again. A hold set here ends on its own. The server keeps it
// (`/v1/ae/deploy/hold`, ae_omni_policies/deploy_hold.py) and
// deploy/auto-update.sh reads it before each pass; a hold that cannot be read
// never blocks a release, and the page says so.
//
// The section is first under the page's heading, above Fabric capacity, so
// the phone shows it without a scroll. One card: the release line (from the
// header's `GET /v1/ae/release`), the hold line, then a button per choice the
// server offers ("Hold 1 h", "Hold 2 h", "Hold 3 h"; each sets the hold to
// that many hours from now, replacing any current one) and Resume while held.
// There is no confirm step: a hold is harmless and ends on its own. While a
// call is out every button is off and the pressed one says so; the outcome
// goes to the section's own status line. Resume is a POST, not a DELETE: the
// page's SDK sends only GET, POST and PATCH.
//
// Polling: both reads on activate, every 60 s (sooner when a hold is about to
// end) and on focus, as databricks.ts does; a scheduled read is skipped while
// the tab is hidden. After an action the card shows the hold the action
// answered and the release is read again. A hold read that began before an
// action cannot put the old hold back.
//
// 2026-10-20, the dashboard redesign: the section is the page's Deploys card
// (board.ts), first in the first column. A ring counts the hold's time down
// (the hold's own length when the server says when it was set, else the
// longest choice), beside the release line ("ae-v0.18.0.22 -> ae-v0.18.0.23
// queued", with the arrow drawn), "Held until 6:09 PM by pat.lee", the
// hold choices as one segmented control (1 h, 2 h, 3 h) and Resume. The card
// header carries an "On hold" pill. Calls, polling and the status line are
// unchanged. It also hands the page its Release and Deploy hold tiles
// (tiles.ts) after every draw, and its reads to the header's refresh button.
//
// 2026-12-22, the Ship tab redesign: the card is one full width line with a gate (deployLine.ts, where the
// words and the drawing live now). The ring, the "On hold" pill, the release and hold lines, the card's
// heading row and its fold are gone; calls, polling, the status line and the tiles are unchanged. "by you"
// needs the viewer's login, which the page takes from what Needs you already read. While a hold is on, the
// card redraws as each minute of it ends, with no request: the clock is never a minute behind, and a choice the
// server would refuse (it ends before the hold in force does) is free again on time.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { type DeployHold, describeError, fetchDeployHold, holdDeploys, resumeDeploys } from "./api";
import { onAttention, viewerLogin } from "./attentionStore";
import { cardGear } from "./board";
import { whenText } from "./databricks";
import { drawLine, envText, holderName, holdOverdue, lineNodes, lineState, releaseName, secondsLeft, settleGate } from "./deployLine";
import { button, el, notice, replaceChildren } from "./dom";
import { fetchRelease, type Release } from "./header";
import { startIcon } from "./icons";
import { registerRefresh, serverOld, setTile, shortLeft, type Tile } from "./tiles";

export const POLL_MS = 60_000;
/** The hold choices until the server's first answer names its own. */
export const DEFAULT_CHOICES: readonly number[] = [1, 2, 3];

type Pending = { kind: "hold"; hours: number } | { kind: "resume" };

// ── words ───────────────────────────────────────────────────────────────────

/** What a hold does, as the hold buttons' label says it on hover. */
export function idleText(choices: readonly number[]): string {
  const most = Math.max(...choices);
  return (
    "Deploys run automatically. " +
    `A hold pauses them for up to ${most} ${most === 1 ? "hour" : "hours"} and ends on its own.`
  );
}

/** How much of the hold is left, 0 to 1: of its own length when known, else of the longest choice. */
export function holdFraction(hold: DeployHold, at: number, now: number): number {
  const set = hold.set_at ? Date.parse(hold.set_at) : Number.NaN;
  const until = hold.until ? Date.parse(hold.until) : Number.NaN;
  const whole =
    !Number.isNaN(set) && !Number.isNaN(until) && until > set
      ? (until - set) / 1000
      : Math.max(...choicesOf(hold)) * 3600;
  return Math.min(1, secondsLeft(hold, at, now) / whole);
}

/** The Release tile: what runs, and a newer release waiting. */
export function releaseTile(release: Release | null, error: unknown, held = false): Tile {
  if (error || !release || !release.running) {
    return {
      id: "release",
      value: release?.running ?? "Unknown",
      note: error ? "could not be read" : release ? "newest unknown" : "Reading...",
      health: error ? "attention" : "idle",
    };
  }
  const running = releaseName(release.running);
  if (release.state === "waiting") {
    const latest = release.latest ? releaseName(release.latest) : "a newer release";
    return {
      id: "release",
      value: running,
      note: `${latest} waiting${held ? " for the hold" : ""}`,
      health: "attention",
    };
  }
  if (envText(release.env_missing)) {
    return { id: "release", value: running, note: "server lacks a setting", health: "attention" };
  }
  const note = release.state === "unknown" ? "newest unknown" : "up to date";
  return { id: "release", value: running, note, health: "ok" };
}

/** The Deploy hold tile: the time left and a bar, or No hold ("Off" read as deploys being off). */
export function holdTile(hold: DeployHold | null, error: unknown, at: number, now: number): Tile {
  if (!hold || hold.error) {
    return {
      id: "hold",
      value: hold || error ? "Unknown" : "Reading...",
      note: hold?.error || error ? "deploys go ahead" : "",
      health: hold?.error || error ? "attention" : "idle",
    };
  }
  if (!hold.held) return { id: "hold", value: "No hold", note: "deploys run automatically", health: "idle" };
  if (holdOverdue(hold, at, now)) {
    return { id: "hold", value: "Unknown", note: "should have ended", health: "attention" };
  }
  const left = secondsLeft(hold, at, now);
  return {
    id: "hold",
    value: shortLeft(left),
    brief: `Held ${shortLeft(left)}`,
    note: hold.set_by ? `held by ${holderName(hold.set_by)}` : "on hold",
    health: "attention",
    title: hold.set_by && holderName(hold.set_by) !== hold.set_by ? `Held by ${hold.set_by}` : undefined,
    bar: Math.round(holdFraction(hold, at, now) * 100),
  };
}

function choicesOf(hold: DeployHold | null): readonly number[] {
  return hold?.choices?.length ? hold.choices : DEFAULT_CHOICES;
}

/** The status line after an action answered. */
export function doneText(pending: Pending, hold: DeployHold, now: number): string {
  if (pending.kind === "resume") return "Deploys resumed. They run automatically again.";
  const until = hold.until ? Date.parse(hold.until) : Number.NaN;
  if (!hold.held || Number.isNaN(until)) return `Deploys are on hold for ${pending.hours} h.`;
  return `Deploys are on hold until ${whenText(until, now)}.`;
}

/** The status line after an action failed. */
export function failedText(pending: Pending, error: unknown): string {
  const what = pending.kind === "hold" ? "hold deploys" : "resume deploys";
  return `Could not ${what}: ${describeError(error)}`;
}

/**
 * The wait before the next read: 60 s, or just past the end of a hold that ends sooner. An end that passed
 * while a slow release read was still out has had no check yet: 1 s. Once a check has *failed*, or the
 * server's own answer had no time left, the usual 60 s.
 */
export function nextDelay(hold: DeployHold | null, at: number, now: number, failed = false): number {
  if (!hold?.held) return POLL_MS;
  const left = secondsLeft(hold, at, now);
  if (left > 0) return Math.min(POLL_MS, left * 1000 + 1000);
  return failed || hold.remaining_s <= 0 ? POLL_MS : 1000;
}

/** The wait until the hold's clock shows the next minute, or null with no time left to count. */
export function nextTick(hold: DeployHold | null, at: number, now: number): number | null {
  const left = hold?.held && !hold.error ? secondsLeft(hold, at, now) : 0;
  // A little past the minute: a timer may fire a millisecond early.
  return left > 0 ? (left % 60 || 60) * 1000 + 50 : null;
}

/** True for a choice that ends before the hold in force does: the server refuses it (deploy_hold.py, set_no_shorter). */
export function tooShort(hours: number, hold: DeployHold | null, at: number, now: number): boolean {
  return hold !== null && hold.held && !hold.error && secondsLeft(hold, at, now) > hours * 3600;
}

// ── the section ─────────────────────────────────────────────────────────────

interface SectionState {
  release: Release | null;
  /** When the release's answer arrived (0 before one did). */
  releaseAt: number;
  releaseError: unknown;
  hold: DeployHold | null;
  /** When the hold's answer arrived, for counting its time down. */
  holdAt: number;
  holdError: unknown;
  /** The action whose call is out, if any. */
  pending: Pending | null;
  /** The button to put the focus back on once the call answers. */
  focusKey: string | null;
  /**
   * The hold (held or not, and its `until`) the status notice describes, or
   * null when it describes none; a later read that differs in either clears it.
   * `done` marks an action that worked: "on hold until" goes once that time has passed.
   */
  notice: { held: boolean; until: string | null; done: boolean } | null;
  /** When the latest action started or ended (see `clock`). */
  lastAction: number;
  /** When the last action failed, while its notice stands. */
  failedAt: number | null;
  /** A counter, not a time: orders reads against actions without clock skew. */
  clock: number;
}

interface Section {
  context: ExtensionContext;
  state: SectionState;
  root: HTMLElement;
  /** The line with its gate, and the words under it (deployLine.ts). */
  track: HTMLElement;
  note: HTMLElement;
  acts: HTMLElement;
  status: HTMLElement;
  live: () => boolean;
  render: () => void;
  readRelease: () => Promise<void>;
  /** Both reads, after any read already out (which began before the latest action). */
  readAll: () => Promise<void>;
  schedule: () => void;
}

function keyOf(pending: Pending): string {
  return pending.kind === "hold" ? `deploy:hold:${pending.hours}` : "deploy:resume";
}

function actionButton(
  section: Section,
  pending: Pending,
  label: string,
  busyLabel: string,
  title: string,
): HTMLButtonElement {
  const { state } = section;
  const pressed = state.pending !== null && keyOf(state.pending) === keyOf(pending);
  const node: HTMLButtonElement = button(pressed ? busyLabel : label, {
    title,
    disabled: state.pending !== null,
    kind: pending.kind === "resume" ? "primary" : "quiet",
    onClick: () => (node.getAttribute("aria-disabled") === "true" ? undefined : act(section, pending)),
  });
  node.classList.add("deploy-btn");
  node.dataset.focusKey = keyOf(pending);
  if (pending.kind === "hold") {
    // One segment of the hold control: "1 h", named in full for a screen reader.
    node.classList.add("deploy-seg-btn");
    node.setAttribute("aria-label", pressed ? busyLabel : `Hold ${pending.hours} h`);
    if (!pressed) node.textContent = `${pending.hours} h`;
  } else {
    node.prepend(startIcon());
  }
  return node;
}

function actionButtons(section: Section, now: number): HTMLElement[] {
  const { hold, holdAt } = section.state;
  const choices = choicesOf(hold);
  const segments = choices.map((hours) => {
    const short = tooShort(hours, hold, holdAt, now);
    const title = short ? "The hold already runs longer. Resume first." : `Pause deploys for ${hours} h from now`;
    const node = actionButton(section, { kind: "hold", hours }, `Hold ${hours} h`, "Holding...", title);
    // aria-disabled, not disabled: the keyboard still reaches it, and its title says why.
    if (short) node.setAttribute("aria-disabled", "true");
    return node;
  });
  const nodes: HTMLElement[] = [
    el(
      "div",
      { class: "deploy-hold", role: "group", "aria-labelledby": "deploy-hold-label", "aria-describedby": "deploy-hold-help" },
      el("span", { class: "deploy-label", id: "deploy-hold-label", title: idleText(choices) }, hold?.held ? "Change hold" : "Hold deploys"),
      // The label's title for a screen reader and the keyboard, which never reach the label.
      el("span", { class: "sr-only", id: "deploy-hold-help" }, idleText(choices)),
      el("div", { class: "deploy-seg" }, ...segments),
    ),
  ];
  if (hold?.held) {
    nodes.push(actionButton(section, { kind: "resume" }, "Resume", "Resuming...", "End the hold so deploys run again"));
  }
  return nodes;
}

function render(section: Section): void {
  const { state } = section;
  const now = Date.now();
  const active = document.activeElement as HTMLElement | null;
  const focusKey =
    state.focusKey ?? (section.root.contains(active) ? active?.dataset.focusKey : undefined);
  drawLine(
    section.track,
    section.note,
    lineState({
      release: state.release,
      releaseError: state.releaseError,
      hold: state.hold,
      holdError: state.holdError,
      holdAt: state.holdAt,
      now,
      me: viewerLogin(),
    }),
  );
  // The buttons stay when nothing about them changed: a redraw each minute must not take a press or the focus.
  const nodes = actionButtons(section, now);
  const same = nodes.length === section.acts.children.length && nodes.every((node, i) => node.isEqualNode(section.acts.children[i]!));
  if (!same) replaceChildren(section.acts, nodes);
  const overdue = holdOverdue(state.hold, state.holdAt, now);
  if (overdue && state.notice?.done) {
    state.notice = null;
    replaceChildren(section.status, []);
  }
  const held = state.hold?.held === true && !state.hold.error && !overdue;
  // The last good answer stays on the tiles; a failed read marks it old and does not move its time (2026-12-23).
  setTile(serverOld(releaseTile(state.release, state.releaseError, held), !!state.releaseError && !!state.release, null), state.releaseAt || undefined);
  setTile(serverOld(holdTile(state.hold, state.holdError, state.holdAt, now), !!state.holdError && !!state.hold, null), state.holdAt || undefined);
  // Only a focus the redraw dropped (body, nothing, or the removed button) is put back;
  // a control the user moved to meanwhile keeps it.
  const here = document.activeElement;
  const dropped = !here || here === document.body || !here.isConnected;
  if (focusKey && !state.pending && dropped) {
    const keyed = [...section.acts.querySelectorAll<HTMLElement>("[data-focus-key]")];
    // Resume is gone after a resume: the first Hold button takes the focus.
    const next =
      keyed.find((node) => node.dataset.focusKey === focusKey) ??
      keyed.find((node) => node.dataset.focusKey?.startsWith("deploy:hold:"));
    next?.focus({ preventScroll: true });
  }
}

/** Hold or resume, then show the hold the server answered and read the release again. */
async function act(section: Section, pending: Pending): Promise<void> {
  const { state, context } = section;
  if (state.pending) return;
  state.pending = pending;
  state.focusKey = keyOf(pending);
  state.notice = null;
  state.failedAt = null;
  state.lastAction = ++state.clock;
  replaceChildren(section.status, []);
  section.render();
  let outcome: HTMLElement;
  let failedAction = false;
  try {
    const hold =
      pending.kind === "hold"
        ? await holdDeploys(context, pending.hours)
        : await resumeDeploys(context);
    // A late answer after the page closed touches nothing.
    if (!section.live()) return;
    state.hold = hold;
    state.holdAt = Date.now();
    state.holdError = null;
    outcome = notice(doneText(pending, hold, state.holdAt), "ok");
    state.notice = { held: hold.held, until: hold.until, done: true };
  } catch (error) {
    if (!section.live()) return;
    outcome = notice(failedText(pending, error), "error");
    failedAction = true;
    state.failedAt = Date.now();
    // A read that shows another hold (the server applied it after all) clears this.
    state.notice = state.hold ? { held: state.hold.held, until: state.hold.until, done: false } : null;
  }
  state.pending = null;
  state.lastAction = ++state.clock;
  section.render();
  state.focusKey = null;
  replaceChildren(section.status, [outcome]);
  section.schedule();
  // A failed call may still have been applied, so read the hold too.
  await (failedAction ? section.readAll() : section.readRelease());
}

/**
 * The Deploys card (board.ts), for activateFabric to put first on the Ship
 * tab; activateDeploys fills it. It has no heading row and so no fold: board.ts
 * folds only a card with a toggle. The hidden title names it for a screen reader
 * and for the board's "Turned off" line.
 */
export function deploysSection(): HTMLElement {
  return el(
    "section",
    { class: "admin-card admin-card-deploys", "data-card": "deploys", "data-group": "ship", "aria-labelledby": "admin-deploys-h" },
    el("h3", { class: "admin-card-title sr-only", id: "admin-deploys-h" }, "Deploys"),
    el(
      "div",
      { class: "deploy-main" },
      lineNodes(),
      el("div", { class: "deploy-side" }, el("div", { class: "deploy-acts" }), cardGear("deploys", "Deploys")),
    ),
    el("p", { class: "deploy-note", hidden: true }),
    el("div", { class: "page-status deploy-status", "aria-live": "polite" }),
  );
}

let timer: ReturnType<typeof setTimeout> | null = null;
/** Redraws the card as each minute of a hold ends. */
let ticker: ReturnType<typeof setTimeout> | null = null;
let stopGate: (() => void) | null = null;
/** Takes a failed action's message away. */
let dropFailure: (() => void) | null = null;
/** How long a failed action's message stays before a good status read may clear it. */
const FAILED_MS = 30_000;

/** The person left the Ship tab: a failure they have seen is not there when they come back. */
export function leaveDeploys(): void {
  dropFailure?.();
}
let onFocus: (() => void) | null = null;
let stopViewer: (() => void) | null = null;
/**
 * Bumped by every activate and deactivate, as in databricks.ts: a read or an
 * action still out from an earlier activation finds its number stale, so it
 * neither draws into a detached section nor touches the timer.
 */
let generation = 0;

/** Read and draw the section *root* (from deploysSection) and keep it fresh. */
export function activateDeploys(context: ExtensionContext, root: HTMLElement): void {
  const track = root.querySelector<HTMLElement>(".dl-track");
  const note = root.querySelector<HTMLElement>(".deploy-note");
  const acts = root.querySelector<HTMLElement>(".deploy-acts");
  const status = root.querySelector<HTMLElement>(".deploy-status");
  if (!track || !note || !acts || !status) throw new Error("Deploys section is missing");
  const mine = ++generation;
  const live = () => generation === mine;
  if (onFocus) {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
  }
  const state: SectionState = {
    release: null,
    releaseAt: 0,
    releaseError: null,
    hold: null,
    holdAt: 0,
    holdError: null,
    pending: null,
    focusKey: null,
    notice: null,
    failedAt: null,
    lastAction: 0,
    clock: 0,
  };
  const readRelease = async (): Promise<void> => {
    const [result] = await Promise.allSettled([fetchRelease(context)]);
    if (!live()) return;
    if (result.status === "fulfilled") {
      state.release = result.value;
      state.releaseAt = Date.now();
      state.releaseError = null;
    } else {
      state.releaseError = result.reason ?? new Error("Request failed");
    }
    section.render();
  };
  const readHold = async (begin: number): Promise<void> => {
    const [result] = await Promise.allSettled([fetchDeployHold(context)]);
    // A read that began before an action, or answers during one, would put the old hold back.
    if (!live() || state.pending || state.lastAction > begin) return;
    if (result.status === "fulfilled") {
      state.hold = result.value;
      state.holdAt = Date.now();
      state.holdError = null;
      // The notice describes a state that no longer holds, or a failure that is old news by now.
      const { notice, failedAt } = state;
      const stale = failedAt !== null && Date.now() - failedAt >= FAILED_MS;
      if (stale || (notice && (notice.held !== state.hold.held || notice.until !== state.hold.until))) {
        state.notice = null;
        state.failedAt = null;
        replaceChildren(status, []);
      }
    } else {
      state.holdError = result.reason ?? new Error("Request failed");
    }
    section.render();
  };
  let reading: Promise<void> | null = null;
  const refresh = (): Promise<void> => {
    if (reading) return reading;
    const begin = ++state.clock;
    // Each answer is drawn as it lands: a slow release must not delay the hold's clock.
    reading = Promise.all([readRelease(), readHold(begin)])
      .then(() => section.schedule())
      .finally(() => {
        reading = null;
      });
    return reading;
  };
  const section: Section = {
    context,
    state,
    root,
    track,
    note,
    acts,
    status,
    live,
    render: () => {
      if (!live()) return;
      render(section);
      if (ticker) clearTimeout(ticker);
      const wait = nextTick(state.hold, state.holdAt, Date.now());
      ticker = wait === null ? null : setTimeout(section.render, wait);
    },
    readRelease,
    readAll: () => {
      const again = (): Promise<void> => (reading ? reading.then(again) : refresh());
      return again();
    },
    schedule: () => {
      if (!live()) return;
      if (timer) clearTimeout(timer);
      timer = setTimeout(
        () => {
          // A hidden tab does not poll; visibilitychange reads on return.
          if (live() && document.visibilityState === "visible") void refresh();
        },
        nextDelay(state.hold, state.holdAt, Date.now(), state.holdError !== null),
      );
    },
  };
  stopGate?.();
  stopGate = () => settleGate(track);
  dropFailure = () => {
    if (state.failedAt === null) return;
    state.notice = null;
    state.failedAt = null;
    replaceChildren(status, []);
  };
  section.render();
  void refresh();
  registerRefresh("deploys", () => (live() ? refresh() : undefined));
  onFocus = () => {
    if (document.visibilityState === "visible") void refresh();
  };
  window.addEventListener("focus", onFocus);
  document.addEventListener("visibilitychange", onFocus);
  // Needs you may name the viewer after the hold was drawn: "by pat.lee" turns into "by you" then.
  let me = viewerLogin();
  stopViewer?.();
  stopViewer = onAttention(() => {
    if (viewerLogin() === me) return;
    me = viewerLogin();
    section.render();
  });
}

export function deactivateDeploys(): void {
  generation++;
  if (timer) clearTimeout(timer);
  timer = null;
  if (ticker) clearTimeout(ticker);
  ticker = null;
  stopGate?.();
  stopGate = null;
  dropFailure = null;
  stopViewer?.();
  stopViewer = null;
  if (onFocus) {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
  }
  onFocus = null;
}
