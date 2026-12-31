// The Admin Center's Box health monitor (2026-10-28): heat, CPU, memory,
// storage and bloat on the box, as the first block in the Box health card
// (above the host details and the secrets) and its own "Box health" tile.
//
// Why: on 2026-10-28 the box's /tmp (a 62 GB RAM tmpfs capped at 1,048,576
// inodes) ran out of inodes and every Claude Code Bash call failed for about 15
// minutes. The owner reaches the box only through OmniGent, so the page has to show
// it. A timer on the box measures every five minutes and posts to the server
// (`box_health_relay.py`); the server works out the colours and the Needs-you
// lines (`box_health.py`); this module draws them. It does no judging of its
// own, except the tile.
//
// Since 2026-12-23 it is a band (board.ts bandCard): the state in words beside the
// name ("The box is fine", "The disk is almost full"), the tiles with the day's
// line (boxTiles.ts), the cleanup request when there is one, and a foot with the
// host's line (host.ts), the way to Needs you and Details. Details opens a dialog
// (dialog.ts) with the full tables, a day of heat history and every setting
// with a one-line hint (hint.ts).
//
// The same day, two more of the owner's votes: the busiest hour under the state words (boxBusiest.ts), and the
// question of a Clean up in the page. The Clean up button of the Leftovers tile and the one on a Needs you card
// open a strip under the tiles, so the numbers it is about stay in sight. The cleanups listed in Details keep
// their question there. Both send the one request below (doRun).
//
// Privacy: the reading holds no folder, project, session, branch, worktree or
// file name, for any user; rows are per user label with counts, sizes and ages.
//
// Polling: on activate, every 60 s, and on focus, as host.ts does; a scheduled
// read is skipped while the tab is hidden. After every draw it hands the page
// its tile (tiles.ts): green OK, amber when something needs a look or the
// reading is stale, red when something is failing, grey before the first reading.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import {
  AeRequestError,
  type BoxActionOffer,
  type BoxClaudeRoot,
  type BoxHealthView,
  type BoxNeed,
  type BoxRenders,
  type BoxTone,
  type BoxUser,
  cancelBoxCleanup,
  describeError,
  fetchBoxHealth,
  requestBoxCleanup,
} from "./api";
import { attentionCount, needsButton, onAttention, sourceRead } from "./attentionStore";
import { type BandWords, notRefreshed, setBandState } from "./board";
import { busiestHour } from "./boxBusiest";
import { goToCard } from "./cardNav";
import { fillTiles, hasGpu, runnableOffers, sizeText, tilesNode } from "./boxTiles";
import { openDialog } from "./dialog";
import { boxOffline } from "./host";
import { el, focusedControl, notice, replaceChildren, restoreFocus } from "./dom";
import { HINT_MAX, hint } from "./hint";
import { chevronRightIcon, queuedClockIcon } from "./icons";
import { registerRefresh, serverOld, setTile, staleTile, type Health, type Tile } from "./tiles";

export { sizeText };

export const POLL_MS = 60_000;
/** The poll while a cleanup is queued, untaken or running (2026-10-28). */
export const FAST_POLL_MS = 10_000;

/** The hint for each control of the monitor's own (the settings' come from the server). */
export const BOX_HEALTH_HINTS = {
  details:
    "Opens the full tables: sensors, mounts, Claude temp, /tmp, Docker, worktrees and a day of history.",
  close: "Closes the details and returns to the card. Escape does the same.",
  claude:
    "Claude Code's session temp folders. Stale: nothing in one changed for the stale age and no live session holds it.",
  tmp: "Leftovers at the top of /tmp, counted without opening any folder. Old means the entry itself is older than the stale age.",
  worktrees:
    "Counted and sized, never listed, never removed. A container's ages are approximate: they use each folder's own change time.",
  cleanup:
    "Cleanups the box offers now. Each one asks you to confirm first, and the box skips anything a live session still holds.",
  autoClean:
    "The box's own six-hourly sweep of old test leftovers at the top of /tmp. Counts only; it never needs a click.",
  autoItems:
    "Old files in the scratchpad of a chat still in use, unread and unwritten for days. Git checkouts are never removed.",
  cleanAction:
    "Opens a confirm step with the exact numbers. Nothing is removed until you confirm there.",
  cleanUp: "Asks you first, under the tiles. Nothing is removed until you confirm.",
  cleanUpMany: "Opens Details with the list of cleanups. Each one asks you first.",
  stripCancel: "Closes the question without removing anything.",
  confirmRun: "Asks the box to run this within 5 minutes. It skips anything a live session still holds.",
  confirmBack: "Goes back to the details without removing anything.",
  cancelRequest: "Withdraws the request before the box starts it. Too late once the box has taken it.",
  tryAgain: "Opens the confirm step again so you can send the request again.",
} as const;

const OPEN_STATES = ["queued", "untaken", "running"];

// ── words ───────────────────────────────────────────────────────────────────

/** A count as short words: "1,204", "26k", "1.05M". */
export function countText(count: number | null | undefined): string {
  if (count == null) return "n/a";
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(2)}M`;
  if (count >= 10_000) return `${Math.round(count / 1000)}k`;
  return count.toLocaleString("en-US");
}

/** "just now", "3 m ago", "2 h ago", "4 d ago". */
export function agoText(seconds: number | null | undefined): string {
  if (seconds == null) return "never";
  if (seconds < 90) return seconds < 30 ? "just now" : `${Math.round(seconds)} s ago`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} m ago`;
  if (seconds < 172_800) return `${Math.round(seconds / 3600)} h ago`;
  return `${Math.round(seconds / 86_400)} d ago`;
}

/** The render lane's one Details line, or null when the box sent none (2026-12-17). */
export function rendersText(r: BoxRenders | null | undefined): string | null {
  if (!r) return null;
  const parts: string[] = [];
  // Whole hours, rounded down as the server's "A render has waited 2 h" line does.
  let wait = r.longest_wait_s;
  if (wait != null && wait >= 3600) wait -= wait % 3600;
  if (r.gpu_b != null) parts.push(`GPU memory ${sizeText(r.gpu_b)}`);
  if (r.running != null && r.waiting != null) {
    parts.push(
      `queue ${r.running} running, ${r.waiting} waiting` +
        (r.waiting > 0 && r.longest_wait_s != null
          ? `, longest wait ${agoText(wait).replace(/ ago$/, "")}`
          : ""),
    );
  }
  parts.push(`last kill ${r.last_kill_age_s == null ? "none in 7 d" : agoText(r.last_kill_age_s)}`);
  if (r.restart_services) {
    parts.push(r.restart_services === 1 ? "1 service needs a restart" : `${r.restart_services} services need a restart`);
  }
  return parts.join(" · ");
}

function upText(seconds: number | null | undefined): string {
  if (seconds == null) return "";
  const days = Math.floor(seconds / 86_400);
  return days >= 1 ? `up ${days} d` : `up ${Math.floor(seconds / 3600)} h`;
}

function clock(iso: string | null): string {
  return iso
    ? new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
    : "never";
}

/** A record time for a line that can go stale: time only when it is from today, with the date
 * ("Nov 26, 6:17 AM") when it is not, so an old record never looks recent. "unknown" when the
 * stamp does not parse. */
export function datedClock(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "never";
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "unknown";
  const time = { hour: "numeric", minute: "2-digit" } as const;
  return at.toDateString() === now.toDateString()
    ? at.toLocaleTimeString([], time)
    : at.toLocaleString([], { month: "short", day: "numeric", ...time });
}

const BAND_TONES: Record<BoxTone, BandWords["tone"]> = { green: "ok", amber: "warn", red: "err", grey: "idle" };

const HEALTH: Record<BoxTone, Health> = {
  green: "ok",
  amber: "attention",
  red: "problem",
  grey: "idle",
};

// ── what the summary shows ──────────────────────────────────────────────────

/** The Box health tile: "OK" or the worst need, and how fresh the reading is. */
export function tileOf(view: BoxHealthView | null, error: unknown): Tile {
  if (!view) {
    return {
      id: "boxhealth",
      value: error ? "Unknown" : "Reading...",
      note: error ? "could not be read" : "",
      health: error ? "attention" : "idle",
      dot: true,
    };
  }
  const worst = view.needs[0];
  const health = HEALTH[view.tone];
  const value = view.state === "missing" ? "No reading" : worst ? worst.text : "OK";
  const note =
    view.state === "missing"
      ? "the box timer has not run"
      : needCount(view) > 1
        ? `${needCount(view)} need you`
        : `Read ${agoText(view.age_s)}`;
  return {
    id: "boxhealth",
    value,
    summary: view.state === "missing" ? "Box not read" : worst ? worst.text : "Box OK",
    note,
    health,
    dot: true,
    title: worst?.detail || undefined,
  };
}

/**
 * How many things on this box need the owner. The panel's count (Needs you, source "box") once it
 * has been read, so the pill, the tile and the panel agree; the monitor's own list before that.
 */
export function needCount(view: BoxHealthView): number {
  return attentionCount("box") ?? view.needs.length;
}

/** What the band says when an area is the trouble; the short form goes on a phone's one line. */
const AREA_WORDS: Record<string, { text: string; short?: string }> = {
  heat: { text: "The box runs hot" },
  cpu: { text: "The box is busy" },
  memory: { text: "Memory is tight" },
  storage: { text: "The disk is almost full", short: "Disk almost full" },
  bloat: { text: "Leftovers need a look" },
};

/** The band's state: the worst area in words, in the server's tone, with when the box was read as its title. */
export function worstOf(view: BoxHealthView): BandWords {
  const tone = BAND_TONES[view.tone];
  if (view.state === "missing") return { text: "No reading yet", tone };
  const read = `Read ${agoText(view.age_s)}`;
  if (view.state === "stale") return { text: read, tone, title: "The box timer may have stopped. The values are from the last reading." };
  if (view.tone === "green") return { text: "The box is fine", tone, title: read };
  const n = needCount(view);
  // The monitor still has needs, but the panel counts none: say why it is not green.
  const dismissed =
    view.needs.length && !n
      ? "The monitor still lists problems, but each one is dismissed or a chat is working on it."
      : null;
  // Of the areas as bad as the box, one with a problem to solve goes before a busy one.
  const worst = view.areas.filter((area) => area.tone === view.tone && AREA_WORDS[area.id]);
  // An area speaks only for a need of its own: a failed service must not read "The box is busy".
  const area = worst.find((one) => view.needs.some((need) => need.area === one.id)) ?? (view.needs.length ? undefined : worst[0]);
  if (area) return { ...AREA_WORDS[area.id]!, tone, title: dismissed ?? read };
  return {
    text: n ? `${n} need${n === 1 ? "s" : ""} you` : "Nothing needs you",
    tone,
    title: dismissed ?? view.needs[0]?.text ?? read,
  };
}

// ── the summary section ─────────────────────────────────────────────────────

function dot(tone: BoxTone): HTMLElement {
  return el("span", { class: `bh-dot bh-${tone}`, "aria-hidden": "true" });
}

// ── cleanup (2026-10-28, Box health PR 2) ───────────────────────────────────
// The UI shows only what the server sends: counts, sizes, owner labels and the
// server's own sentences. It never builds or shows a folder, project or file name.

/** Put a hint on a button the way the card does: a tooltip and a `data-hint`, no added height. */
function tipped<T extends HTMLElement>(button: T, text: string, title?: string | null): T {
  button.setAttribute("data-hint", text);
  button.setAttribute("title", title || text);
  return button;
}

const plainHint = (text: string | null | undefined, fallback: string): string =>
  text && text.length <= HINT_MAX && !text.includes("—") && !text.includes("--") ? text : fallback;

const offersOf = (view: BoxHealthView): BoxActionOffer[] => view.actions ?? [];

/** Whether a line is about a box user's own folders or a mapped container's: its key ends in the kind. */
function kindOf(need: BoxNeed): "box" | "container" {
  return need.key.endsWith(":container") ? "container" : "box";
}

/** The offer a Needs-you line can be fixed with: same action and owner (any owner for Docker). */
export function offerForNeed(view: BoxHealthView, need: BoxNeed): BoxActionOffer | null {
  if (!need.action) return null;
  return (
    offersOf(view).find(
      (o) =>
        o.id === need.action &&
        (o.id === "docker_prune" || (o.owner === need.owner && (o.where ?? "box") === kindOf(need))),
    ) ?? null
  );
}

function offerForCleanup(view: BoxHealthView): BoxActionOffer | null {
  const c = view.cleanup;
  if (!c) return null;
  return offersOf(view).find((o) => o.id === c.action && o.owner === c.owner) ?? null;
}

const ACTION_NAMES: Record<string, string> = {
  claude_scratch: "Claude temp folders",
  tmp_litter: "/tmp leftovers",
  review_checkouts: "Review checkouts",
  docker_prune: "Docker",
};

const ownerText = (owner: string): string => (owner === "all" ? "Whole box" : owner);

/** Skip reasons that read badly as their fixed word. */
const REASON_WORDS: Record<string, string> = {
  over_confirmed: "Aged after you confirmed, kept for the next run",
};

/** "no_session_match" as "no session match". */
const reasonText = (reason: string): string =>
  REASON_WORDS[reason] ?? reason.replace(/[_-]+/g, " ");

const WHY_NOT_FALLBACK = "The box cannot run this one now.";

/**
 * The visible reason a locked button is locked (a disabled button gets no hover, and a
 * phone has none), or null when the offer can run. The button points at it.
 */
function whyNotNode(offer: BoxActionOffer, button: HTMLElement, scope: string): HTMLElement | null {
  if (offer.can_run) return null;
  const id = `bh-why-${scope}-${offer.id}-${offer.owner}`.replace(/[^A-Za-z0-9_-]+/g, "-");
  button.setAttribute("aria-describedby", id);
  return el("span", { class: "bh-line bh-dim bh-why", id }, offer.why_not || WHY_NOT_FALLBACK);
}

/**
 * The latest cleanup request: the server's sentence as is, then the buttons its state
 * allows. *full* (the dialog) also lists what was skipped.
 */
function cleanupStateNode(view: BoxHealthView, full: boolean): HTMLElement | null {
  const c = view.cleanup;
  if (!c) return null;
  const parts: Array<Node | null> = [queuedClockIcon(), el("span", { class: "bh-cleanup-msg" }, whenRun(c.message))];
  if (c.state === "queued" && c.can_cancel) {
    const cancel = tipped(
      el("button", { type: "button", class: "btn btn-quiet bh-act" }, "Cancel request"),
      BOX_HEALTH_HINTS.cancelRequest,
    );
    cancel.addEventListener("click", () => void doCancel());
    parts.push(cancel);
  }
  if (["failed", "expired", "lost"].includes(c.state) && c.can_retry !== false) {
    const offer = offerForCleanup(view);
    if (offer) {
      const again = tipped(
        el("button", { type: "button", class: "btn btn-quiet bh-act", "aria-haspopup": "dialog" }, "Try again"),
        BOX_HEALTH_HINTS.tryAgain,
      );
      again.addEventListener("click", () => {
        if (full && dlg) {
          problem = null;
          dlg.step = offer;
          drawDialog();
        } else {
          openDetails(view, again, offer);
        }
      });
      parts.push(again);
    }
  }
  const skipped = Object.entries(c.result?.skipped ?? {}).filter(([, n]) => n > 0);
  if (full && c.state === "done" && skipped.length) {
    parts.push(
      el(
        "ul",
        { class: "bh-skipped" },
        ...skipped.map(([reason, n]) => el("li", {}, `${reasonText(reason)}: ${countText(n)}`)),
      ),
    );
  }
  return el("div", { class: `bh-cleanup bh-c-${c.state}`, role: "status" }, ...parts);
}

const problemNode = (): HTMLElement | null =>
  problem ? notice(problem, "error") : null;

/** A refused "Cancel request", apart from the question's error: it shows while the strip is open too. */
const cancelProblemNode = (): HTMLElement | null =>
  cancelProblem ? notice(cancelProblem, "error") : null;

function cleanupSection(view: BoxHealthView): HTMLElement {
  const enabled = view.details.cleanup?.enabled !== false;
  const offers = enabled ? offersOf(view) : [];
  const aged = (view.details.cleanup?.auto_aged ?? []).filter((a) => a.count > 0);
  const nodes: Array<Node | null> = [problemNode(), cleanupStateNode(view, true), cancelProblemNode()];
  if (!enabled) {
    nodes.push(el("p", { class: "bh-line bh-dim" }, "Cleanup is switched off on the box"));
  } else if (!offers.length) {
    nodes.push(line("Nothing to clean up right now."));
  } else {
    nodes.push(
      el(
        "ul",
        { class: "bh-offers" },
        ...offers.map((offer) => {
          const run = tipped(
            el(
              "button",
              {
                type: "button",
                class: "btn bh-act bh-offer-btn",
                "aria-haspopup": "dialog",
                disabled: !offer.can_run,
              },
              offer.label,
            ),
            plainHint(offer.hint, BOX_HEALTH_HINTS.cleanAction),
            offer.can_run ? null : offer.why_not || WHY_NOT_FALLBACK,
          );
          run.addEventListener("click", () => {
            if (!dlg) return;
            problem = null;
            dlg.step = offer;
            drawDialog();
          });
          const why = whyNotNode(offer, run, "list");
          return el(
            "li",
            { class: "bh-offer" },
            el(
              "span",
              { class: "bh-offer-what" },
              el("span", { class: "bh-offer-name" }, ACTION_NAMES[offer.id] ?? offer.id),
              el(
                "span",
                { class: "bh-offer-meta" },
                [
                  ownerText(offer.owner),
                  offer.files ? `${countText(offer.files)} files` : null,
                  sizeText(offer.bytes),
                ]
                  .filter(Boolean)
                  .join(" · "),
              ),
              why,
            ),
            run,
          );
        }),
      ),
    );
  }
  if (aged.length) {
    nodes.push(
      el(
        "p",
        { class: "bh-line bh-dim" },
        "Aged automatically in the last hour: " +
          aged
            .map((a) => `${countText(a.count)} folder${a.count === 1 ? "" : "s"} in ${a.owner}'s container`)
            .join("; "),
      ),
    );
  }
  const items = view.details.cleanup?.auto_items;
  if (items && items.count > 0) {
    nodes.push(
      el(
        "p",
        { class: "bh-line bh-dim", title: BOX_HEALTH_HINTS.autoItems },
        `Aged automatically in the last hour: ${countText(items.count)} old scratch item${items.count === 1 ? "" : "s"} in kept chats, ${sizeText(items.bytes)}`,
      ),
    );
  }
  const sweep = view.details.cleanup?.last_sweep;
  if (sweep) {
    nodes.push(
      el(
        "p",
        { class: "bh-line bh-dim", title: BOX_HEALTH_HINTS.autoClean },
        `Auto-clean: last run ${datedClock(sweep.at)}, removed ${countText(sweep.removed)} item${sweep.removed === 1 ? "" : "s"}, ${sizeText(sweep.bytes)}` +
          (sweep.partial ? " (stopped early)" : "") +
          (sweep.failed ? `, ${countText(sweep.failed)} failed` : ""),
      ),
    );
  }
  return section("Cleanup", BOX_HEALTH_HINTS.cleanup, ...nodes);
}

/** The button that sends the request for *offer*, asked in *asked*: the dialog's step or the strip in the page. */
function runButton(offer: BoxActionOffer, asked: Asked | null): HTMLButtonElement {
  const run = tipped(
    el(
      "button",
      { type: "button", class: "btn btn-primary bh-act", disabled: !offer.can_run || !!asked?.busy || sending.has(offerKey(offer)) },
      offer.label,
    ),
    boxOffline() ? "Asks the box for this cleanup. The box runs it when it is connected again." : BOX_HEALTH_HINTS.confirmRun,
    offer.can_run ? null : offer.why_not || WHY_NOT_FALLBACK,
  );
  run.addEventListener("click", () => void doRun(offer, asked));
  return run;
}

/** The confirm step: the server's text as is, the offer's button, Cancel. */
function confirmNode(offer: BoxActionOffer): HTMLElement {
  const run = runButton(offer, dlg);
  const back = tipped(
    el("button", { type: "button", class: "btn btn-quiet bh-act", disabled: !!dlg?.busy }, "Cancel"),
    BOX_HEALTH_HINTS.confirmBack,
  );
  back.addEventListener("click", () => {
    if (!dlg) return;
    dropStrip(offer);
    problem = null;
    dlg.step = null;
    drawDialog();
  });
  queueMicrotask(() => (back.isConnected ? back.focus() : undefined));
  return el(
    "div",
    { class: "bh-confirm" },
    el("h4", { class: "bh-sec-h" }, `${ACTION_NAMES[offer.id] ?? offer.id} · ${ownerText(offer.owner)}`),
    problemNode(),
    el("p", { class: "bh-confirm-text" }, whenRun(offer.confirm)),
    whyNotNode(offer, run, "confirm"),
    el("div", { class: "bh-confirm-actions" }, run, back),
  );
}

/** Each drawn summary's newest view, for its Clean up button: the button outlives the reading it was made from. */
const drawn = new WeakMap<HTMLElement, BoxHealthView>();

/** The band's content: the tiles, the cleanup request, and the foot. *onDetails* opens the dialog from Details. */
export function summaryNode(
  view: BoxHealthView,
  onDetails: (opener: HTMLElement) => void,
): HTMLElement {
  const details = el(
    "button",
    { type: "button", class: "btn btn-quiet band-btn bh-details", "aria-haspopup": "dialog" },
    "Details",
    chevronRightIcon(),
  );
  details.addEventListener("click", () => onDetails(details));
  const clean = tipped(
    el("button", { type: "button", class: "btn btn-quiet band-btn bh-clean" }),
    BOX_HEALTH_HINTS.cleanUp,
  );
  const root = el(
    "div",
    { class: "bh" },
    el("div", { class: "bh-first" }),
    tilesNode(view, clean),
    el("div", { class: "bh-ask-slot", id: "bh-ask" }),
    el("div", { class: "bh-request" }),
    el(
      "div",
      { class: "band-acts" },
      el("span", { class: "bh-needs-slot" }),
      hint(BOX_HEALTH_HINTS.details, "Details"),
      details,
    ),
  );
  // The clean up can take the button away while its window is open; the focus then goes to Details.
  const after = () => {
    if (clean.hidden) details.focus({ preventScroll: true });
  };
  clean.addEventListener("click", () => {
    const latest = drawn.get(root) ?? view;
    const offers = runnableOffers(latest);
    // One cleanup asks in the page; several go to the list of them in Details.
    if (offers.length > 1) openDetails(latest, clean, null, after);
    else if (strip?.root === root && strip.opener === clean) closeStrip();
    else if (offers.length) openStrip(root, offers[0]!, clean);
  });
  updateSummary(root, view);
  summaryRoot = root;
  return root;
}

/**
 * Bring a drawn summary up to date in place. The buttons (Details and Clean up, which an open dialog returns
 * focus to) and the hint, which may be open, are kept; a poll must not rebuild what has focus.
 */
export function updateSummary(root: HTMLElement, view: BoxHealthView): void {
  const clean = root.querySelector<HTMLElement>(".bh-clean");
  const onClean = !!clean && document.activeElement === clean;
  drawn.set(root, view);
  root.classList.toggle("is-stale", view.state !== "ok");
  const fill = (selector: string, nodes: Array<Node | null>) => {
    const part = root.querySelector<HTMLElement>(selector);
    if (!part) return;
    const focused = focusedControl(part);
    replaceChildren(part, nodes);
    restoreFocus(part, focused);
  };
  const missing = view.state === "missing";
  fill(".bh-first", [
    missing ? el("p", { class: "bh-empty" }, "No reading from the box yet.") : null,
    missing && view.setup ? el("code", { class: "bh-setup" }, view.setup) : null,
  ]);
  const tiles = root.querySelector<HTMLElement>(".bt-tiles");
  if (tiles) fillTiles(tiles, view);
  syncStrip(root, view);
  if (clean) fitCleanButton(clean, runnableOffers(view).length > 1, strip?.root === root && strip.opener === clean);
  // 2026-11-03: the needs are listed once, in the Needs you panel (attention.ts); the band keeps a
  // button that opens the panel filtered to the box, and the cleanup request here.
  const cleanup = cleanupStateNode(view, false);
  fill(".bh-request", [
    cleanup ? el("div", { class: "bh-todo" }, el("p", { class: "bh-todo-h" }, "Cleanup request"), cleanup, cancelProblemNode(), strip ? null : problemNode()) : null,
    // A refusal with no request line, question or window to stand in.
    cleanup || strip || dlg ? null : problemNode(),
  ]);
  fill(".bh-needs-slot", [missing ? null : needsButton("box")]);
  // Nothing left to clean up: the button went, so the focus goes to Details and not to the page.
  if (onClean && clean.hidden) root.querySelector<HTMLElement>(".bh-details")?.focus({ preventScroll: true });
}

// ── the question in the page (2026-12-23) ───────────────────────────────────

/** Where a cleanup is asked: what doRun changes while its request is out. */
interface Asked {
  /** The cleanup asked about; null once it has run or its numbers changed. */
  step: BoxActionOffer | null;
  busy: boolean;
}

interface Strip extends Asked {
  /** The summary it stands in, and the button that opened it. */
  root: HTMLElement;
  opener: HTMLElement | null;
  onClose?: () => void;
  /** Whether the box was known to be gone when it was drawn: its words follow that. */
  offline?: boolean;
  /** Why the question can no longer be answered, in words. */
  over: string | null;
}

let strip: Strip | null = null;
/** The summary drawn last: where a Clean up of Needs you asks. */
let summaryRoot: HTMLElement | null = null;

const offerKey = (o: BoxActionOffer): string => `${o.id}|${o.owner}|${o.where ?? "box"}`;
const sameOffer = (a: BoxActionOffer, b: BoxActionOffer): boolean => offerKey(a) === offerKey(b);

/** The sentence rounds its sizes, so the numbers themselves are compared too: a changed offer asks again. */
const changedOffer = (was: BoxActionOffer, now: BoxActionOffer): boolean =>
  now.count !== was.count || now.files !== was.files || now.bytes !== was.bytes || now.confirm !== was.confirm;

/** Say on the tile's button what a press does: it opens the strip, or Details where there are several. */
function fitCleanButton(clean: HTMLElement, many: boolean, open: boolean): void {
  const text = many ? BOX_HEALTH_HINTS.cleanUpMany : BOX_HEALTH_HINTS.cleanUp;
  if (clean.title !== text) tipped(clean, text);
  const attrs: Record<string, string | null> = {
    "aria-haspopup": many ? "dialog" : null,
    "aria-expanded": many ? null : String(open),
    "aria-controls": many ? null : "bh-ask",
  };
  for (const [name, value] of Object.entries(attrs)) {
    if (value === null) clean.removeAttribute(name);
    else clean.setAttribute(name, value);
  }
}

function openStrip(root: HTMLElement, offer: BoxActionOffer, opener: HTMLElement | null, onClose?: () => void): void {
  // A question already open in the page gives way to the one that was pressed, but not while its request is out.
  if (strip?.busy) return;
  strip = { step: offer, busy: false, root, opener, onClose, over: null };
  problem = null;
  cancelProblem = null;
  drawStrip();
  const node = root.querySelector<HTMLElement>(".bh-ask");
  node?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  node?.querySelector<HTMLElement>(".bh-ask-close")?.focus({ preventScroll: true });
}

/** Close the strip; the focus goes back to the button that opened it, else to a neighbour that is still there. */
function closeStrip(): void {
  const mine = strip;
  if (!mine || mine.busy) return;
  const had = !!mine.root.querySelector(".bh-ask")?.contains(document.activeElement);
  strip = null;
  problem = null;
  drawStrip(mine.root);
  // The viewer may have gone on while the request was out: then the focus is theirs.
  if (!had && document.activeElement !== document.body) return;
  const gone = (node: HTMLElement | null): boolean => !node?.isConnected || !!node.closest("[hidden]");
  if (!gone(mine.opener)) mine.opener!.focus();
  else mine.onClose?.();
  if (document.activeElement === document.body) {
    const clean = mine.root.querySelector<HTMLElement>(".bh-clean");
    (gone(clean) ? mine.root.querySelector<HTMLElement>(".bh-details") : clean)?.focus({ preventScroll: true });
  }
}

/** Forget the page's question about *offer*: it was answered in Details. */
function dropStrip(offer: BoxActionOffer): void {
  if (!strip || strip.busy || !strip.step || !sameOffer(strip.step, offer)) return;
  const { root } = strip;
  strip = null;
  drawStrip(root);
}

/** While the box is not connected no question or hint promises a time (2026-12-23). The server's text is kept. */
const whenRun = (text: string): string =>
  boxOffline() ? text.replace(/(the box runs it) within 5 minutes/gi, "$1 when it is connected again") : text;

/** The question: the server's text, its first sentence larger when it is the question itself. */
function askText(text: string): HTMLElement {
  const [, first, rest] = /^([^?]*\?)(\s.*)$/s.exec(text) ?? [];
  return el("p", { class: "bh-ask-text" }, ...(first ? [el("b", {}, first), rest!] : [text]));
}

function drawStrip(root = strip?.root): void {
  const slot = root?.querySelector<HTMLElement>(".bh-ask-slot");
  if (!root || !slot) return;
  const mine = strip?.root === root ? strip : null;
  const clean = root.querySelector<HTMLElement>(".bh-clean");
  clean?.setAttribute("aria-expanded", String(!!mine && mine.opener === clean));
  if (clean?.getAttribute("aria-haspopup")) clean.removeAttribute("aria-expanded");
  const inside = slot.contains(document.activeElement);
  const focused = focusedControl(slot);
  if (!mine) {
    replaceChildren(slot, []);
    return;
  }
  const offer = mine.over === null ? mine.step : null;
  const close = tipped(
    el("button", { type: "button", class: "btn btn-quiet bh-act bh-ask-close", disabled: mine.busy, "data-focus-key": "ask:close" }, offer ? "Cancel" : "Close"),
    BOX_HEALTH_HINTS.stripCancel,
  );
  close.addEventListener("click", closeStrip);
  const run = offer ? runButton(offer, mine) : null;
  run?.setAttribute("data-focus-key", "ask:run");
  const node = el(
    "div",
    { class: "bh-ask", role: "group", "aria-label": "Clean up", tabindex: "-1", "aria-busy": mine.busy ? "true" : undefined },
    problemNode(),
    offer ? askText(whenRun(offer.confirm)) : null,
    mine.over ? notice(mine.over) : null,
    offer && run ? whyNotNode(offer, run, "strip") : null,
    el("span", { class: "bh-ask-acts" }, run, close),
  );
  node.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || event.defaultPrevented) return;
    event.stopPropagation();
    if (!mine.busy) closeStrip();
  });
  mine.offline = boxOffline();
  replaceChildren(slot, [node]);
  if (!inside) return;
  restoreFocus(slot, focused);
  if (!slot.contains(document.activeElement)) (close.disabled ? node : close).focus({ preventScroll: true });
}

const NUMBERS_CHANGED = "The numbers changed since you opened that. Check the new numbers and try again.";

/** A new reading arrived: the question stands only while the same offer with the same words is there. */
function syncStrip(root: HTMLElement, view: BoxHealthView): void {
  if (!strip || strip.root !== root || strip.busy || !strip.step || strip.over !== null) return;
  const step = strip.step;
  const now = offersOf(view).find((o) => sameOffer(o, step));
  if (!now || view.details.cleanup?.enabled === false) strip.over = "The box no longer offers this cleanup.";
  else if (changedOffer(step, now)) strip.over = NUMBERS_CHANGED;
  else if (JSON.stringify(now) === JSON.stringify(step) && strip.offline === boxOffline()) return;
  else strip.step = now;
  drawStrip();
}

// ── the Details dialog ──────────────────────────────────────────────────────

/**
 * The CPU temperature readings of the last day from the newest answer, or null before one
 * (the Admin Center rail draws its heat line from them, 2026-11-14).
 */
export function lastCpuHistory(): Array<number | null> | null {
  const readings = lastView?.history?.cpu_c;
  return readings && readings.some((value) => value != null) ? readings : null;
}

/** A sparkline: an inline SVG polyline (120 by 24); a missing point breaks the line. */
export function sparkline(values: Array<number | null>, label: string): SVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 120 24");
  svg.setAttribute("width", "120");
  svg.setAttribute("height", "24");
  svg.setAttribute("role", "img");
  svg.setAttribute("class", "bh-spark");
  const present = values.filter((v): v is number => v != null);
  const high = present.length ? Math.max(...present) : 0;
  const low = present.length ? Math.min(...present) : 0;
  const span = high - low || 1;
  svg.setAttribute(
    "aria-label",
    present.length ? `${label}, highest ${Math.round(high)}` : `${label}, no history yet`,
  );
  const step = values.length > 1 ? 120 / (values.length - 1) : 0;
  let run: string[] = [];
  const flush = () => {
    if (run.length > 1) {
      const line = document.createElementNS(ns, "polyline");
      line.setAttribute("points", run.join(" "));
      svg.appendChild(line);
    } else if (run.length === 1) {
      const [x, y] = run[0].split(",");
      const dotNode = document.createElementNS(ns, "circle");
      dotNode.setAttribute("cx", x);
      dotNode.setAttribute("cy", y);
      dotNode.setAttribute("r", "1");
      svg.appendChild(dotNode);
    }
    run = [];
  };
  values.forEach((value, index) => {
    if (value == null) return flush();
    const x = (index * step).toFixed(1);
    const y = (22 - ((value - low) / span) * 20).toFixed(1);
    run.push(`${x},${y}`);
  });
  flush();
  return svg;
}

type Cell = string | Node | null | undefined | false;

function table(headers: string[], rows: Cell[][]): HTMLElement {
  return el(
    "div",
    { class: "bh-scroll" },
    el(
      "table",
      { class: "bh-table" },
      el("thead", {}, el("tr", {}, ...headers.map((h) => el("th", { scope: "col" }, h)))),
      el(
        "tbody",
        {},
        ...rows.map((row) => el("tr", {}, ...row.map((cell) => el("td", {}, cell)))),
      ),
    ),
  );
}

function section(title: string, tip: string | null, ...body: Array<Node | null>): HTMLElement {
  return el(
    "section",
    { class: "bh-sec" },
    el("h4", { class: "bh-sec-h" }, title, tip ? hint(tip, title) : null),
    ...body,
  );
}

const line = (text: string): HTMLElement => el("p", { class: "bh-line" }, text);

function whereText(root: BoxClaudeRoot): string {
  return { tmp: "/tmp", cache: "cache", container: "container" }[root.where];
}

function claudeRows(users: BoxUser[]): Cell[][] {
  const rows: Cell[][] = [];
  for (const user of users) {
    for (const root of user.claude) {
      if (!root.readable) {
        const age = root.top_age_days == null ? "" : `, changed ${root.top_age_days.toFixed(1)} d ago`;
        rows.push([
          user.label,
          whereText(root),
          `not readable (aged by the box rule${age})`,
          "",
          "",
          "",
        ]);
      } else {
        rows.push([
          user.label,
          whereText(root),
          root.had_unreadable
            ? `${countText(root.sessions)} (some folders unreadable)`
            : countText(root.sessions),
          countText(root.stale_sessions),
          `${countText(root.files)}${root.partial ? "+" : ""}`,
          `${sizeText(root.bytes)}${root.partial ? "+" : ""}`,
        ]);
      }
    }
  }
  return rows;
}

function litterRows(users: BoxUser[]): Cell[][] {
  return users.flatMap((user) =>
    user.litter.map((group) => [
      user.label,
      group.group,
      countText(group.entries),
      countText(group.stale),
      group.bytes == null ? "n/a" : sizeText(group.bytes),
    ]),
  );
}

function worktreeText(user: BoxUser): string | null {
  const w = user.worktrees;
  if (!w) return null;
  const parts = [
    `${w.count} worktree${w.count === 1 ? "" : "s"}`,
    w.bytes == null ? null : sizeText(w.bytes),
    `${w.older_14d} older than 14 days`,
    w.with_changes == null ? null : `${w.with_changes}${w.partial ? "+" : ""} with changes`,
  ].filter(Boolean);
  return parts.join(", ");
}

/** The Details dialog's content. */
export function detailsBody(view: BoxHealthView): HTMLElement {
  const d = view.details;
  const users = d.users ?? [];
  const body = el("div", { class: "bh-details-body" });
  body.appendChild(
    line(
      [
        `Read ${clock(view.read_at)} (${agoText(view.age_s)})`,
        view.slow_read_at ? `slow scans ${clock(view.slow_read_at)}` : null,
        upText(d.system?.uptime_s),
        view.host,
      ]
        .filter(Boolean)
        .join(" · "),
    ),
  );

  body.appendChild(
    section(
      "Needs you",
      null,
      view.needs.length
        ? el(
            "ul",
            { class: "bh-needs bh-needs-full" },
            ...view.needs.map((need) =>
              el(
                "li",
                { class: `bh-need bh-t-${need.tone}` },
                dot(need.tone),
                el(
                  "span",
                  { class: "bh-need-text" },
                  need.text,
                  need.detail ? el("span", { class: "bh-need-detail" }, need.detail) : null,
                ),
              ),
            ),
          )
        : line("Nothing needs you."),
    ),
  );

  body.appendChild(cleanupSection(view));

  const heat = d.heat;
  const sensors = [
    heat?.cpu_c != null ? `CPU ${Math.round(heat.cpu_c)}C` : null,
    heat?.chassis_c != null ? `chassis ${Math.round(heat.chassis_c)}C` : null,
    heat?.nvme_c != null ? `SSD ${Math.round(heat.nvme_c)}C` : null,
    heat?.gpu_c != null
      ? `GPU ${Math.round(heat.gpu_c)}C${heat.gpu_power_w ? ` at ${Math.round(heat.gpu_power_w)} W` : ""}`
      : null,
  ].filter(Boolean);
  const top = (values: Array<number | null>) => {
    const present = values.filter((v): v is number => v != null);
    return present.length ? `highest ${Math.round(Math.max(...present))}` : "no history";
  };
  body.appendChild(
    section(
      "Heat",
      null,
      line(sensors.join(", ") || "No sensors read."),
      el(
        "div",
        { class: "bh-sparks" },
        el(
          "span",
          { class: "bh-spark-item" },
          el("span", { class: "bh-spark-name" }, "CPU 24 h"),
          sparkline(view.history.cpu_c, "CPU temperature over 24 hours"),
          el("span", { class: "bh-spark-top" }, top(view.history.cpu_c)),
        ),
        el(
          "span",
          { class: "bh-spark-item" },
          el("span", { class: "bh-spark-name" }, "SSD 24 h"),
          sparkline(view.history.nvme_c, "SSD temperature over 24 hours"),
          el("span", { class: "bh-spark-top" }, top(view.history.nvme_c)),
        ),
      ),
    ),
  );

  const cpu = d.cpu;
  const cpuBusy = view.history.cpu_busy_pct ?? [];
  const gpuBusy = view.history.gpu_busy_pct ?? [];
  body.appendChild(
    section(
      hasGpu(view) ? "CPU and GPU" : "CPU",
      null,
      line(
        cpu
          ? `Load ${cpu.load1.toFixed(1)}, ${cpu.load5.toFixed(1)}, ${cpu.load15.toFixed(1)} on ${cpu.threads} threads` +
              (cpu.busy_pct != null ? ` · busy ${Math.round(cpu.busy_pct)}%` : "") +
              (cpu.psi_some_avg60 != null ? ` · pressure ${Math.round(cpu.psi_some_avg60)}%` : "")
          : "Not read.",
      ),
      heat?.gpu_busy_pct != null ? line(`GPU busy ${Math.round(heat.gpu_busy_pct)}%`) : null,
      el(
        "div",
        { class: "bh-sparks" },
        el(
          "span",
          { class: "bh-spark-item" },
          el("span", { class: "bh-spark-name" }, "Load 24 h"),
          sparkline(view.history.load1, "Load over 24 hours"),
          el("span", { class: "bh-spark-top" }, top(view.history.load1)),
        ),
        el(
          "span",
          { class: "bh-spark-item" },
          el("span", { class: "bh-spark-name" }, "CPU busy 24 h"),
          sparkline(cpuBusy, "CPU busy percent over 24 hours"),
          el("span", { class: "bh-spark-top" }, top(cpuBusy)),
        ),
        hasGpu(view)
          ? el(
              "span",
              { class: "bh-spark-item" },
              el("span", { class: "bh-spark-name" }, "GPU busy 24 h"),
              sparkline(gpuBusy, "GPU busy percent over 24 hours"),
              el("span", { class: "bh-spark-top" }, top(gpuBusy)),
            )
          : null,
      ),
    ),
  );

  const mem = d.memory;
  body.appendChild(
    section(
      "Memory",
      null,
      line(
        mem
          ? `${sizeText(mem.used_b)} of ${sizeText(mem.total_b)} in use (${Math.round(mem.used_pct ?? 0)}%)` +
              ` · swap ${sizeText(mem.swap_total_b - mem.swap_free_b)} of ${sizeText(mem.swap_total_b)}`
          : "Not read.",
      ),
      mem?.tmpfs.length
        ? line(
            "tmpfs, counted in the use above: " +
              mem.tmpfs.map((t) => `${t.path} ${sizeText(t.used_b)}`).join(", "),
          )
        : null,
      d.renders ? line(rendersText(d.renders) ?? "") : null,
    ),
  );

  body.appendChild(
    section(
      "Storage",
      null,
      table(
        ["Mount", "Type", "Space", "Inodes"],
        (d.mounts ?? []).map((m) => [
          m.path,
          m.fstype,
          `${m.space_pct == null ? "n/a" : `${Math.round(m.space_pct)}%`} ${sizeText(m.used_b)}/${sizeText(m.size_b)}`,
          m.inodes ? `${Math.round(m.inodes_pct ?? 0)}% ${countText(m.inodes_used)}/${countText(m.inodes)}` : "n/a",
        ]),
      ),
    ),
  );

  const guard = d.guard;
  body.appendChild(
    section(
      "Claude temp",
      BOX_HEALTH_HINTS.claude,
      table(["User", "Where", "Sessions", "Stale", "Items", "Size"], claudeRows(users)),
      guard
        ? line(
            guard.running
              ? `${guard.locked} live session${guard.locked === 1 ? "" : "s"} protected` +
                  (guard.claude_remote ? ` · ${guard.claude_remote} Remote Control` : "") +
                  (guard.claude_unmatched
                    ? ` · ${guard.claude_unmatched} not matched to a folder`
                    : "")
              : "The temp guard is not running, so a long session can lose temp files.",
          )
        : null,
    ),
  );

  body.appendChild(
    section(
      "/tmp",
      BOX_HEALTH_HINTS.tmp,
      table(["User", "Group", "Entries", "Old", "Files size"], litterRows(users)),
    ),
  );

  const wt = users.flatMap((u) => {
    const text = worktreeText(u);
    return text ? [[u.label, u.kind === "container" ? "container" : "box", text]] : [];
  });
  body.appendChild(
    section(
      "Worktrees",
      BOX_HEALTH_HINTS.worktrees,
      wt.length ? table(["User", "Where", "Counts"], wt) : line("None counted."),
    ),
  );

  const containers = users.filter((u) => u.kind === "container");
  if (containers.length) {
    body.appendChild(
      section(
        "Containers",
        null,
        table(
          ["User", "State", "Writable layer", "Home volume"],
          containers.map((u) => [
            u.label,
            u.running === false ? "not running" : "running",
            sizeText(u.writable_b),
            sizeText(u.home_b),
          ]),
        ),
      ),
    );
  }

  const docker = d.docker;
  body.appendChild(
    section(
      "Other",
      null,
      docker
        ? line(
            `Docker: ${docker.images} images ${sizeText(docker.images_b)} ` +
              `(${sizeText(docker.images_reclaim_b)} can be freed), ${docker.volumes} volumes ` +
              `${sizeText(docker.volumes_b)}, build cache ${sizeText(docker.build_cache_b)}`,
          )
        : line("Docker: not read."),
      line(
        `journald ${sizeText(d.journal_b)}` +
          (d.dirs?.length
            ? ` · ${d.dirs.map((x) => `${x.label} ${sizeText(x.bytes)}${x.partial ? "+" : ""}`).join(" · ")} (Claude temp not counted)`
            : ""),
      ),
    ),
  );

  const failedUnits = [...(d.system?.failed_units ?? []), ...(d.system?.failed_user_units ?? [])];
  const otherUnits = (d.system?.failed_units_other ?? 0) + (d.system?.failed_user_units_other ?? 0);
  body.appendChild(
    section(
      "System",
      null,
      line(
        failedUnits.length || otherUnits
          ? `Failed units: ${[...failedUnits, ...(otherUnits ? [`${otherUnits} other (not named)`] : [])].join(", ")}`
          : "No failed units.",
      ),
    ),
  );

  body.appendChild(
    section(
      "Settings",
      null,
      el(
        "ul",
        { class: "bh-settings" },
        ...view.settings.map((s) =>
          el(
            "li",
            { class: "bh-setting" },
            el("span", { class: "bh-setting-name" }, s.name),
            el("span", { class: "bh-setting-value" }, s.value),
            hint(s.hint, s.name),
          ),
        ),
      ),
    ),
  );
  return body;
}

let dialog: { close: () => void } | null = null;

/** The open dialog's own state: the view it shows, the confirm step if one is open. */
interface DialogState extends Asked {
  view: BoxHealthView;
  wrap: HTMLElement;
  /** Changes when something the Cleanup section draws changes. */
  sig: string;
}

let dlg: DialogState | null = null;
/** The last cleanup failure, in the server's words; cleared when the next try starts. */
let problem: string | null = null;
/** How many cleanup requests were answered: tells an error that came while Details was open from an older one. */
let answered = 0;
let cancelProblem: string | null = null;
/** The cleanups asked for and not yet answered, by `offerKey`: never a second request for one of them. */
const sending = new Set<string>();
/** What the section hands the buttons: the context, a forced re-read and a summary redraw. */
let controller: { context: ExtensionContext; refreshNow: () => Promise<void>; draw: () => void } | null = null;

const cleanupSig = (view: BoxHealthView): string =>
  JSON.stringify([view.actions ?? null, view.cleanup ?? null, view.details.cleanup ?? null]);

function drawDialog(): void {
  if (!dlg) return;
  const scroller = dlg.wrap.closest<HTMLElement>(".ae-dialog-body");
  const top = scroller?.scrollTop ?? 0;
  const focused = focusedControl(dlg.wrap);
  replaceChildren(dlg.wrap, [dlg.step ? confirmNode(dlg.step) : detailsBody(dlg.view)]);
  if (scroller) scroller.scrollTop = top;
  restoreFocus(dlg.wrap, focused);
}

/** A fresh view reached the open dialog: redraw only if the Cleanup part changed. */
function syncDialog(view: BoxHealthView): void {
  if (!dlg) return;
  dlg.view = view;
  const sig = cleanupSig(view);
  if (sig === dlg.sig) return;
  dlg.sig = sig;
  if (dlg.step) {
    const step = dlg.step;
    const now = offersOf(view).find((o) => sameOffer(o, step));
    if (!now || changedOffer(step, now)) {
      dlg.step = null;
      problem = NUMBERS_CHANGED;
    }
  }
  drawDialog();
}

async function doRun(offer: BoxActionOffer, mine: Asked | null): Promise<void> {
  const key = offerKey(offer);
  if (!mine || !controller || mine.busy || sending.has(key)) return;
  const redraw = () => (mine === strip ? drawStrip() : mine === dlg ? drawDialog() : undefined);
  // Asked in Details: the same question still standing in the page behind it has been asked.
  if (mine === dlg) dropStrip(offer);
  problem = null;
  mine.busy = true;
  sending.add(key);
  redraw();
  try {
    await requestBoxCleanup(controller.context, {
      action: offer.id,
      owner: offer.owner,
      count: offer.count,
    });
    mine.step = null;
  } catch (error) {
    problem = describeError(error);
    // The numbers moved under the confirm: close it so the new ones are read first.
    if (error instanceof AeRequestError && error.code === "box_health_changed") mine.step = null;
  }
  mine.busy = false;
  answered += 1;
  sending.delete(key);
  // Details opened while the request was out: it stops asking what has now been asked, and shows the answer.
  const other = dlg && dlg !== mine ? dlg : null;
  if (other?.step && !problem && sameOffer(other.step, offer)) other.step = null;
  await controller?.refreshNow();
  if (other && other === dlg) drawDialog();
  // The strip has no list to fall back to: a request that went out closes it, a refusal stays to be read.
  if (mine === strip && !mine.step && !problem) closeStrip();
  else redraw();
  // A strip opened while the request was out (from the dialog) asks the same: it shows the answer too.
  if (strip && strip !== mine && strip.step && sameOffer(strip.step, offer)) {
    if (problem) drawStrip();
    else closeStrip();
  }
  controller?.draw();
}

async function doCancel(): Promise<void> {
  if (!controller) return;
  cancelProblem = null;
  try {
    await cancelBoxCleanup(controller.context);
  } catch (error) {
    cancelProblem = describeError(error);
  }
  await controller?.refreshNow();
  if (dlg) drawDialog();
  controller?.draw();
}

/**
 * Open the Details dialog for *view*, returning focus to *opener* when it closes. With
 * *offer*, it opens straight on that cleanup's confirm step.
 */
export function openDetails(
  view: BoxHealthView,
  opener: HTMLElement | null,
  offer?: BoxActionOffer | null,
  onClose?: () => void,
): void {
  dialog?.close();
  // A question open in the page stays behind the window as it was, error and all; it goes only when the same
  // cleanup is asked or cancelled in there (dropStrip).
  const kept = strip ? problem : null;
  const before = answered;
  if (!sending.size) problem = null;
  cancelProblem = null;
  const wrap = el("div", { class: "bh-dlg" });
  const state: DialogState = { view, step: offer ?? null, busy: false, wrap, sig: cleanupSig(view) };
  dlg = state;
  const open = openDialog({
    title: "Box health details",
    body: wrap,
    opener,
    id: "bh-dialog",
    closeLabel: "Close box health details",
    closeTitle: BOX_HEALTH_HINTS.close,
    className: "bh-dialog-card",
    onClose: () => {
      dialog = null;
      if (dlg === state) dlg = null;
      if (strip && !strip.busy) {
        // Closed on a request still out: its answer belongs in the band, not on another cleanup's question.
        if (state.busy && strip.step) dropStrip(strip.step);
        else {
          // A refusal that came while the window was open stays to be read.
          if (answered === before) problem = kept;
          drawStrip();
        }
      }
      onClose?.();
    },
  });
  dialog = open;
  drawDialog();
}

/** The latest view the section drew, for a Clean up button that lives in the Needs you panel. */
let lastView: BoxHealthView | null = null;

/**
 * Ask for a Clean up of the Needs you panel's row (2026-11-03) in the strip under the band's tiles, with
 * the same text and request path as the tile's own button. Where the band is not in sight (hidden for
 * this viewer) the Details dialog asks, as it did until 2026-12-23. The offer is matched to the
 * latest reading by action, owner and where; false when the card has no such offer (the
 * reading moved on), so the caller can say to look again. *onClose* gives the focus back when a redraw
 * replaced *opener*.
 */
export function openCleanup(
  offer: { id: string; owner: string; where?: string },
  opener: HTMLElement | null,
  onClose?: () => void,
): boolean {
  const view = lastView;
  if (!view) return false;
  const match = offersOf(view).find(
    (o) =>
      o.id === offer.id &&
      o.owner === offer.owner &&
      (o.id === "docker_prune" || (o.where ?? "box") === (offer.where ?? "box")),
  );
  if (!match) return false;
  // Shows the Box tab and opens a folded card first.
  goToCard("box");
  if (summaryRoot?.isConnected && !summaryRoot.closest("[hidden]")) openStrip(summaryRoot, match, opener, onClose);
  else openDetails(view, opener, match, onClose);
  return true;
}

// ── the section ─────────────────────────────────────────────────────────────

interface SectionState {
  view: BoxHealthView | null;
  at: number;
  error: unknown;
}

let timer: ReturnType<typeof setTimeout> | null = null;
/** The unsubscribe from the Needs you store: the card's link line follows the panel's reads. */
let stopAttention: (() => void) | null = null;
let onFocus: (() => void) | null = null;
/** Bumped by every activate and deactivate, as in host.ts. */
let generation = 0;

/** The monitor's block, for activateFabric to put first in the Box health card. */
export function boxHealthSection(): HTMLElement {
  return el(
    "div",
    { class: "admin-block admin-boxhealth" },
    el("p", { class: "meta refreshed bh-refreshed" }),
    el("div", { class: "bh-body", "aria-label": "Box health" }),
  );
}

/** Write the busiest hour under the band's state words; the line is there only when it has something to say. */
function setBusiest(words: HTMLElement | null, day: ReturnType<typeof busiestHour>): void {
  const top = words?.closest<HTMLElement>(".admin-card-top");
  if (!top) return;
  let line = top.querySelector<HTMLElement>(".band-day");
  if (!day) {
    line?.remove();
    return;
  }
  if (!line) {
    line = el("p", { class: "band-day" }, el("b", {}), el("span", {}));
    top.append(line);
  }
  const [head, facts] = [line.querySelector("b")!, line.querySelector("span")!];
  if (head.textContent !== day.head) head.textContent = day.head;
  if (facts.textContent !== day.facts) facts.textContent = day.facts;
}

function render(body: HTMLElement, refreshed: HTMLElement | null, words: HTMLElement | null, state: SectionState): void {
  const failure = (): HTMLElement =>
    notice(`The box health could not be read (${describeError(state.error)}).`, "error");
  setBandState(
    words,
    state.view ? (notRefreshed(state.at, state.error, POLL_MS) ?? worstOf(state.view)) : state.error ? { text: "Could not be read", short: "Not read", tone: "warn" } : { text: "Reading...", tone: "idle" },
  );
  // Nothing about the day while the reads fail: what shows then is an old answer.
  const day = state.view && !notRefreshed(state.at, state.error, POLL_MS) ? busiestHour(state.view) : null;
  setBusiest(words, day);
  if (!state.view) {
    replaceChildren(body, [
      state.error ? failure() : el("p", { class: "meta" }, "Reading..."),
    ]);
  } else {
    const summary = body.querySelector<HTMLElement>(".bh");
    let note = body.querySelector<HTMLElement>(".bh-note");
    if (summary && note) {
      // Update in place: a poll must not rebuild the Details button (focus returns to
      // it when the dialog closes) or close an open hint.
      updateSummary(summary, state.view);
    } else {
      note = el("div", { class: "bh-note" });
      replaceChildren(body, [
        summaryNode(state.view, (opener) => {
          if (state.view) openDetails(state.view, opener);
        }),
        note,
      ]);
    }
    replaceChildren(note, [state.error ? failure() : null]);
  }
  if (refreshed) {
    refreshed.textContent = state.at
      ? `Updated ${new Date(state.at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`
      : "";
  }
  const tile = tileOf(state.view, state.error);
  setTile(serverOld(state.view ? staleTile(tile, state.error) : tile, state.view?.state === "stale", state.view?.read_at), state.at || undefined);
}

/** Read and draw the section inside *root* (from boxHealthSection, or the card holding it). */
export function activateBoxHealth(context: ExtensionContext, root: HTMLElement): void {
  const body = root.querySelector<HTMLElement>(".bh-body");
  const refreshed = root.querySelector<HTMLElement>(".bh-refreshed");
  const words = root.querySelector<HTMLElement>(".band-st");
  if (!body) throw new Error("Box health section is missing");
  const mine = ++generation;
  const live = () => generation === mine;
  if (onFocus) {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
  }
  const state: SectionState = { view: null, at: 0, error: null };
  stopAttention?.();
  stopAttention = onAttention(() => {
    if (live() && state.view) draw();
  });
  let reading: Promise<void> | null = null;
  const draw = () => {
    if (!live()) return;
    lastView = state.view;
    render(body, refreshed, words, state);
    if (state.view) syncDialog(state.view);
  };
  const schedule = () => {
    if (!live()) return;
    if (timer) clearTimeout(timer);
    // While a cleanup is queued, untaken or running, look every 10 s to see it land.
    const fast = OPEN_STATES.includes(state.view?.cleanup?.state ?? "");
    timer = setTimeout(() => {
      if (live() && document.visibilityState === "visible") void refresh();
    }, fast ? FAST_POLL_MS : POLL_MS);
  };
  const refresh = (): Promise<void> => {
    if (reading) return reading;
    reading = fetchBoxHealth(context)
      .then(
        (answer) => {
          if (!live()) return;
          state.view = answer;
          state.at = Date.now();
          state.error = null;
        },
        (error: unknown) => {
          // The last good summary stays, with the failure said under it.
          if (live()) state.error = error ?? new Error("Request failed");
        },
      )
      .then(() => {
        draw();
        schedule();
        // The Needs you list is built from this reading: read it again now (debounced).
        sourceRead();
      })
      .finally(() => {
        reading = null;
      });
    return reading;
  };
  controller = {
    context,
    draw,
    refreshNow: async () => {
      if (reading) await reading;
      if (live()) await refresh();
    },
  };
  draw();
  void refresh();
  registerRefresh("boxhealth", () => (live() ? refresh() : undefined));
  onFocus = () => {
    if (document.visibilityState === "visible") void refresh();
  };
  window.addEventListener("focus", onFocus);
  document.addEventListener("visibilitychange", onFocus);
}

export function deactivateBoxHealth(): void {
  generation++;
  stopAttention?.();
  stopAttention = null;
  lastView = null;
  if (timer) clearTimeout(timer);
  timer = null;
  dialog?.close();
  dialog = null;
  dlg = null;
  controller = null;
  cancelProblem = null;
  sending.clear();
  strip = null;
  summaryRoot = null;
  problem = null;
  if (onFocus) {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
  }
  onFocus = null;
}
