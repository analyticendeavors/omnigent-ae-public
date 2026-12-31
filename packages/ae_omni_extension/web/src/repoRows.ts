// The pull requests and alerts of an opened repo (2026-12-23, the owner's vote 5C): a press on a row opens it
// below, and its main button (Merge, Fix or Update) stands on the row itself. repoPane.ts places the rows.
//
// The buttons are not made here. A row whose thing is an item of Needs you is built by that list's own `rowNode`
// (attention.ts, guestPanel), so the merge question, the Fix dialog, the double press guards and the error words
// are the same ones. An open pull request with no item gets what its card allows, through the card's own buttons
// (prs.ts). This file only gives them their place, and says what is known about the thing.
//
// The card is read when a row opens, again after an action, and again when the list says something else about an
// open row; never on a timer. Until it answers, and when it fails, the facts of the list stand there.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { type AttentionItem, describeError, fetchPrCard, type GitAlert, type GitPull, type GitRepo, type PrCard } from "./api";
import { alertsOf, askedElsewhere, askedHere, askIn, dropAsked, fixWord, guestPanel, keepRowWith, listedNow, mergedNoteOf, noteCard, readCardOf, reloadPanel, rowNode, slug, type TableHooks, workingOf } from "./attention";
import { getAttention } from "./attentionStore";
import { bumpOf, closes, raises, step } from "./bumps";
import { button, el, notice } from "./dom";
import { ago, fixedCount, fixedSince, getGit, plural, repoOfUrl, type Tone } from "./gitStore";
import { chevronDownIcon, chevronRightIcon, externalLinkIcon, gitMergeIcon } from "./icons";
import { OPEN_LABEL, openOrShow } from "./openLink";
import { ciText, isUpdating, keepConfirm, mergeButton, type MergeHooks, mergingNode, stateButtons, urlKey, wasMerged } from "./prs";
import { snoozedUntil } from "./needsSelect";

/** How a row looks closed: what repoPane.ts says about it. */
export interface Face {
  icon: () => SVGElement;
  title: string;
  word: string;
  tone: Tone;
  note: string[];
  /** An alert's severity in one word, shown at every width. */
  severity?: string;
}

interface Base {
  /** The row's own key, and its focus key. */
  key: string;
  repo: GitRepo;
  url: string;
  /** The Needs you item about it, or null. */
  item: AttentionItem | null;
}
export interface PullThing extends Base {
  kind: "pull";
  number: number;
  /** Null when the shortened list no longer holds it and only Needs you names it. */
  pr: GitPull | null;
  /** When the viewer's snooze of it ends, in words; null when it is not snoozed. */
  snoozed: string | null;
}
export interface AlertThing extends Base {
  kind: "alert";
  /** The open alerts of one package in one state. */
  alerts: GitAlert[];
}
export type Thing = PullThing | AlertThing;

const PULL_KINDS = ["pr-ready", "pr-failing", "pr-update"];

/** The Needs you item about a pull request (*url*) or, without one, about the repo's alerts to fix. */
export function itemFor(repo: GitRepo, url?: string): AttentionItem | null {
  if (repo.view_only) return null;
  const source = repo.scope === "mine" ? "git-mine" : "git";
  return (
    getAttention().data?.items.find(
      (item) =>
        item.source === source &&
        (url === undefined
          ? item.kind === "alerts-fix" && repoOfUrl(item.url) === repo.repo.toLowerCase()
          : PULL_KINDS.includes(item.kind) && urlKey(item.url) === urlKey(url)),
    ) ?? null
  );
}

/** What Needs you holds about the pull request at *url*. A snoozed one that is ready still merges from its row. */
export function pullItem(repo: GitRepo, url: string): Pick<PullThing, "item" | "snoozed"> {
  const item = itemFor(repo, url);
  const data = getAttention().data;
  const asleep = item || repo.view_only ? undefined : data?.snoozed?.find((found) => PULL_KINDS.includes(found.kind) && urlKey(found.url) === urlKey(url));
  return { item: item ?? (asleep?.kind === "pr-ready" ? asleep : null), snoozed: asleep ? snoozedUntil(asleep.snoozed?.until, data?.home_tz) : null };
}

// ── words ───────────────────────────────────────────────────────────────────

interface Fact {
  label: string;
  value: string;
  tone?: Tone;
}
const NOT_KNOWN = "Not known";
const clock = (at: number): string => new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

/** The checks tile: the card's counts, else the list's one word. */
function checksFact(pr: GitPull | null, card: PrCard | null): Fact {
  const label = "Checks";
  if (card) {
    const { state, passing, failing, total } = card.ci;
    if (state === "passing") return { label, value: `${passing} of ${total} passed` };
    if (state === "failing") return { label, value: `${failing} of ${total} failed`, tone: "err" };
    if (state === "none") return { label, value: "No checks" };
    return state === "pending" ? { label, value: ciText(card.ci), tone: "warn" } : { label, value: NOT_KNOWN, tone: "warn" };
  }
  if (!pr) return { label, value: NOT_KNOWN };
  if (pr.checks === "SUCCESS") return { label, value: "Passed" };
  if (pr.checks === "FAILURE" || pr.checks === "ERROR") return { label, value: "Failing", tone: "err" };
  if (pr.checks === "PENDING" || pr.checks === "EXPECTED") return { label, value: "Running", tone: "warn" };
  // The list's empty value may be "none" or "not known": only the card tells them apart.
  return { label, value: NOT_KNOWN };
}

type Conflict = "yes" | "no" | "behind" | "unknown";
/** A draft's card says only "draft", so the list answers for it. */
function conflictOf(pr: GitPull | null, card: PrCard | null): Conflict {
  const state = card?.mergeable.state;
  if (state === "conflicted") return "yes";
  if (state === "behind") return "behind";
  if (state === "clean" || state === "unstable") return "no";
  if (state === "checking") return "unknown";
  const listed = pr?.merge_state;
  if (listed === "DIRTY") return "yes";
  if (listed === "BEHIND") return "behind";
  return ["CLEAN", "UNSTABLE", "BLOCKED", "HAS_HOOKS"].includes(listed ?? "") ? "no" : "unknown";
}

const CONFLICTS: Record<Conflict, (base: string) => Omit<Fact, "label">> = {
  yes: (base) => ({ value: `With ${base}`, tone: "err" }),
  no: () => ({ value: "None" }),
  behind: (base) => ({ value: `None, but behind ${base}`, tone: "warn" }),
  unknown: () => ({ value: NOT_KNOWN, tone: "warn" }),
};

function pullFactsOf({ pr, repo }: PullThing, card: PrCard | null, reading: boolean, now: number): Fact[] {
  const base = card?.base_ref ?? repo.default_branch;
  const files = card?.changed_files;
  const lines = card?.additions === undefined || card.deletions === undefined ? null : card.additions + card.deletions;
  return [
    checksFact(pr, card),
    { label: "Conflicts", ...CONFLICTS[conflictOf(pr, card)](base) },
    { label: "Changes", value: files === undefined || lines === null ? (reading ? "Reading..." : NOT_KNOWN) : `${plural(files, "file")}, ${plural(lines, "line")}` },
    // The list's own time, which the closed row says too: one row, one age.
    { label: "Updated", value: ago(pr?.updated_at ?? card?.updated_at, now) || NOT_KNOWN },
  ];
}

const UNKNOWN_CHECKS = "Checks not known.";

/**
 * What stands in the way, or that nothing does; from the card when it is read, else from the list. *failed*: the card
 * could not be read, so the list's word alone never says that nothing stands in the way.
 */
function wayWords(pr: GitPull | null, card: PrCard | null, base: string, failed: boolean, who: string): string {
  if (card?.state === "merged") return "It is merged; the list says so with its next read.";
  if (card?.state === "closed") return "It is closed without merging; the list says so with its next read.";
  const conflict = conflictOf(pr, card);
  if (card?.draft || pr?.draft) {
    if (conflict !== "yes") return "It is a draft, so it cannot merge yet.";
    return `It is a draft and conflicts with ${base}, so it cannot merge yet. ${who} has to bring it up to date and mark it ready first.`;
  }
  if (conflict === "yes") return `It conflicts with ${base}, so it cannot merge yet.`;
  const shut = card !== null && !card.merge.allowed;
  const failing = card ? card.ci.state === "failing" : pr?.checks === "FAILURE" || pr?.checks === "ERROR";
  if (failing) return `${card ? `${card.ci.failing} of ${plural(card.ci.total, "check")} failed` : "Its checks fail"}${shut ? ", so it cannot merge yet" : ""}.`;
  if (card ? card.ci.state === "pending" : pr?.checks === "PENDING" || pr?.checks === "EXPECTED") return "Its checks are still running.";
  if (conflict === "behind") return `It is behind ${base} and needs the newest commits first.`;
  if (shut) return `It cannot merge yet. ${card.merge.reason ?? ""}`.trim();
  if (!card && pr?.merge_state === "BLOCKED") return "It waits on a review or a required check.";
  if (!card && pr?.merge_state !== "CLEAN") return "GitHub has not said yet whether it can merge.";
  if (!card) return pr?.checks !== "SUCCESS" ? UNKNOWN_CHECKS : failed ? "Its checks passed when the list was read." : "Its checks passed and nothing stands in the way.";
  if (card.ci.state === "none") return "It has no checks, and nothing stands in the way.";
  return card.ci.state === "passing" ? "Its checks passed and nothing stands in the way." : UNKNOWN_CHECKS;
}

export function pullSentence({ pr, repo, item }: PullThing, card: PrCard | null, failed = false): string {
  const bump = bumpOf(pr);
  const ends = pr ? repo.alerts.filter((alert) => alert.bucket === "fix" && closes(pr, alert, card, repo.default_branch)).length : 0;
  const author = card?.author ?? pr?.author;
  const who = author && (/^dependabot(\[bot\])?$/i.test(author) ? "Dependabot" : author);
  const what = bump
    ? `Dependabot raises ${bump.name} ${step(bump)}.${ends ? ` That closes ${ends === 1 ? "the alert" : `${ends} alerts`} below.` : ""}`
    : who
      ? `Opened by ${who}.`
      : "";
  // Only Needs you holds it: until the card answers, nothing but that is known.
  const way = !pr && !card ? `The shortened list does not hold it. Needs you says: ${item?.meta ?? ""}.` : wayWords(pr, card, card?.base_ref ?? repo.default_branch, failed, who || "Its author");
  return [what, way].filter(Boolean).join(" ");
}

const all = (values: Array<string | null>): string => [...new Set(values.filter((value): value is string => Boolean(value)))].join(", ");
const SEVERITIES = ["CRITICAL", "HIGH", "MODERATE", "LOW"];
/** The worst severity of *alerts* in one word, "" when none is known. */
export function worstOf(alerts: GitAlert[]): string {
  const worst = SEVERITIES.find((level) => alerts.some((alert) => alert.severity.toUpperCase() === level)) ?? alerts[0]?.severity ?? "";
  return worst && `${worst[0]!.toUpperCase()}${worst.slice(1).toLowerCase()}`;
}

function alertFacts({ alerts }: AlertThing, now: number): Fact[] {
  const first = alerts[0]!;
  const worst = worstOf(alerts);
  const since = ago(alerts.map((alert) => alert.created_at ?? null).sort((a, b) => Date.parse(a ?? "") - Date.parse(b ?? ""))[0], now);
  return [
    { label: "Package", value: first.ecosystem ? `${first.package} (${first.ecosystem.toLowerCase().replace(/_/g, " ")})` : first.package },
    { label: "Installed", value: all(alerts.flatMap((alert) => alert.installed)) || NOT_KNOWN },
    { label: "Fixed in", value: all(alerts.map((alert) => alert.patched)) || "No fix yet" },
    { label: "Where", value: all(alerts.map((alert) => alert.manifest)) || NOT_KNOWN },
    {
      label: alerts.length > 1 ? "Worst severity" : "Severity",
      value: worst || NOT_KNOWN,
      tone: ["Critical", "High"].includes(worst) ? "err" : undefined,
    },
    { label: "Opened", value: since || NOT_KNOWN },
  ];
}

function alertSentence({ alerts, repo }: AlertThing, now: number): string {
  const first = alerts[0]!;
  const many = alerts.length > 1;
  const known = `${first.package} has ${many ? `${alerts.length} known faults` : "a known fault"}.`;
  if (first.bucket === "waiting") {
    const since = ago(fixedSince(alerts), now);
    const by = fixedBy(alerts);
    const how = by ? `Pull request #${by} fixed it on ${repo.default_branch}` : `The fix ${since ? `reached ${repo.default_branch} ${since}` : `is on ${repo.default_branch}`}`;
    return `${known} ${how}; GitHub still has to close the ${many ? "alerts" : "alert"}.`;
  }
  const fixed = all(alerts.map((alert) => alert.patched));
  if (!fixed) return `${known} No fixed version is out yet.`;
  const open = alerts.filter((alert) => !alert.patched).length;
  const what = open ? `${alerts.length - open} of them; the other ${open} ${open === 1 ? "has" : "have"} no fix yet` : many ? "them" : "it";
  return `${known} Raising it to ${fixed.includes(", ") ? "the versions below" : fixed} fixes ${what}.`;
}

/** The pull request merged from this page that fixed every one of *alerts*, or null. */
export const fixedBy = (alerts: GitAlert[]): number | null => (alerts.every((alert) => alert.fixed_by && alert.fixed_by === alerts[0]!.fixed_by) ? (alerts[0]!.fixed_by ?? null) : null);

/** The open pull request whose title raises the package far enough for the most alerts of a row. */
function fixingPull({ alerts, repo }: AlertThing): GitPull | null {
  const found = repo.prs.map((pr) => ({ pr, covers: alerts.filter((alert) => alert.bucket === "fix" && raises(pr, alert)).length }));
  return found.filter(({ covers }) => covers > 0).sort((a, b) => b.covers - a.covers)[0]?.pr ?? null;
}

/** *text* with a place to break after each slash, so a path never breaks inside a word that fits a line. */
const breakable = (text: string): Array<string | HTMLElement> => text.split(/(?<=\/)/).flatMap((part, i) => (i ? [el("wbr"), part] : [part]));

export const pullKey = (url: string): string => `pull:${urlKey(url)}`;

// ── the rows ────────────────────────────────────────────────────────────────

/** One read of a pull request's card. *of* is what the list said when the read began: once that changes, the card is old. */
interface CardRead {
  card: PrCard | null;
  /** Why the last try failed; it stands while the next one runs. */
  error: string | null;
  reading: boolean;
  /** When it was read, or last tried. */
  at: number;
  of: string;
}

interface Built {
  thing: Thing;
  face: Face;
  section: string;
}

export interface RepoRows {
  /** The rows of the next draw, in their order; empty when no repo is open. Says what left, too. */
  begin: (built: Built[], force: boolean) => void;
  /** Build one row's `li`. */
  node: (key: string) => HTMLElement;
  /** Put the messages and the focus back, once the new rows are on the page. */
  end: () => void;
  /** Finds the row to hold still over a draw: the one last pressed, or else the first in view; null with none. */
  mark: () => (() => HTMLElement | undefined) | null;
  /** Everything the rows show that is not in the Git answer. */
  signature: () => unknown;
  /** The line that says why an open row left, under *section*'s heading. */
  gone: (section: string) => HTMLElement | null;
  goneFrom: () => string | null;
  /** *section*'s heading with the one button that takes on all of it; null for a plain heading. */
  heading: (section: string) => HTMLElement | null;
  /** Another repo opens, or none. */
  leave: () => void;
  stop: () => void;
}

const ROW = "[data-row]";
/** The key of the Alerts heading that holds the repo's one Fix, when it takes on more than one row. */
const FIX_ALL = "fix-all";
const FOCUSABLE = "button, input, a[href]";

export function createRepoRows(context: ExtensionContext, root: HTMLElement, redraw: (force: boolean) => void): RepoRows {
  let open: string | null = null;
  /** The open row's thing as last drawn: what to say when it has gone. */
  let shown: Built | null = null;
  let gone: { section: string; text: string } | null = null;
  let rows = new Map<string, Built>();
  /** The order of the draw before, for the neighbour of a row that left. */
  let before: Built[] = [];
  let old = new Map<string, HTMLElement>();
  /** Whether a read asked for this draw, and no press. */
  let polled = false;
  /** The row being built (an item of several alert rows is built once for each). */
  let building: string | null = null;
  /** The row last pressed in: where a message about its item goes. */
  let acted: string | null = null;
  /** Where the focus is, or was before its control went off or away. */
  let last: { row: string; focus: string } | null = null;
  const cards = new Map<string, CardRead>();
  const mergedNotes = new Map<string, string>();

  const rowOf = (key: string): HTMLElement | undefined => [...root.querySelectorAll<HTMLElement>(ROW)].find((node) => node.dataset.row === key);
  const pull = (key: string): PullThing | null => {
    const thing = rows.get(key)?.thing;
    return thing?.kind === "pull" ? thing : null;
  };
  /** What the lists say about it now. */
  const stampOf = (thing: PullThing): string => listedNow({ id: thing.item?.id ?? "", url: thing.url });
  /** The same, for each row as last drawn. */
  let stamps = new Map<string, string>();
  /** The time of the Git answer when the newest read failed: nothing here reads as fine then. */
  const staleAt = (): number | null => (getGit().error ? getGit().at : null);

  // ── the card ──

  function read(thing: PullThing): void {
    const key = urlKey(thing.url);
    const held = cards.get(key);
    if (held?.reading) return;
    const of = stampOf(thing);
    const mine: CardRead = { card: held?.card ?? null, error: held?.error ?? null, reading: true, at: held?.at ?? 0, of: held?.of ?? of };
    cards.set(key, mine);
    const [, , , owner, name] = thing.url.split("/");
    fetchPrCard(context, { repo: `${owner}/${name}`, number: thing.number }).then(
      (card) => {
        if (cards.get(key) !== mine) return;
        cards.set(key, { card, error: null, reading: false, at: Date.now(), of });
        noteCard(panel, thing.url, card, of);
        redraw(false);
      },
      (error: unknown) => {
        if (cards.get(key) !== mine) return;
        cards.set(key, { card: null, error: describeError(error), reading: false, at: Date.now(), of });
        redraw(false);
      },
    );
  }
  /** Read it again and show that it runs. */
  function readAgain(thing: PullThing): void {
    read(thing);
    redraw(false);
  }
  /** The newest card known, unless the list has changed since it was read. */
  function cardOf(thing: PullThing): { card: PrCard | null; reading: boolean; error: string | null; old: boolean } {
    const held = cards.get(urlKey(thing.url));
    const pressed = thing.item ? readCardOf(thing.item) : null;
    if (pressed && pressed.at >= (held?.at ?? 0)) return { card: pressed.card, reading: false, error: null, old: false };
    const old = Boolean(held && held.of !== stampOf(thing));
    return { card: old ? null : (held?.card ?? null), reading: held?.reading ?? false, error: held?.error ?? null, old };
  }

  // ── open and close ──

  function show(key: string | null): void {
    if (open !== null && open !== key) closeQuestion(open);
    open = key;
    gone = null;
    shown = null;
    const thing = key ? pull(key) : null;
    if (thing) read(thing);
    redraw(true);
  }
  /** The merge question of a row without an item belongs to its opened details, and goes with them. */
  function closeQuestion(key: string): void {
    const thing = pull(key);
    if (!thing || thing.item || mergingNode(thing.url)) return;
    dropAsked(panel, thing.url);
    rowOf(key)?.querySelector(":scope > .pr-confirm")?.remove();
  }
  const toggle = (key: string): void => {
    const thing = pull(key);
    // A row whose merge runs stays as it is until the answer lands on it.
    if (thing && mergingNode(thing.url)) return;
    show(open === key ? null : key);
  };

  // ── one row ──

  /** The row's word: what its newest card says when the list is behind it, and that a chat works on it. */
  function stateOf({ thing, face }: Built): { word: string; tone: Tone; off: boolean } {
    const card = thing.kind === "pull" ? cardOf(thing).card : null;
    if (card && card.state !== "open") return { word: card.state === "merged" ? "Merged" : "Closed", tone: "muted", off: true };
    const draft = thing.kind === "pull" && Boolean(thing.pr?.draft || card?.draft);
    if (draft && !(thing.kind === "pull" && thing.pr?.draft)) return { word: "Draft", tone: "muted", off: true };
    const working = thing.item && workingOf(panel, thing.item);
    return { word: working && working.status !== "waiting" ? `${face.word}, in a chat` : face.word, tone: face.tone, off: draft };
  }

  /** Where a press lands, for the message that answers it. */
  function heed(row: HTMLElement, key: string, line?: HTMLElement): void {
    row.addEventListener(
      "click",
      (event) => {
        const pressed = (event.target as Element).closest("button");
        if (!pressed) return;
        acted = key;
        // An action starts a new result; opening and closing the row keeps the old one.
        if (pressed !== line) row.querySelector(":scope > .flash")?.remove();
      },
      true,
    );
  }

  function frame(built: Built): { row: HTMLElement; said: HTMLElement; actions: HTMLElement } {
    const { thing, face } = built;
    const { key } = thing;
    const isOpen = open === key;
    const { word, tone } = stateOf(built);
    const hint = [face.title, face.severity ? `${face.severity} severity` : "", ...face.note].filter(Boolean).join(", ");
    const severity = (where: string) => (face.severity ? el("span", { class: `rr-sev ${where}` }, face.severity) : null);
    const line = el(
      "button",
      { type: "button", class: "gr-line", title: hint, "aria-expanded": String(isOpen), "aria-controls": isOpen ? `rr-${slug(key)}` : undefined, "data-focus": key },
      face.icon(),
      el(
        "span",
        { class: "gr-text" },
        el("span", { class: "gr-title" }, face.title),
        // On a phone the word stands here; a main button that says the same leaves it to a screen reader.
        el("span", { class: `rr-word${word === "Ready" ? " rr-word-said" : ""} gr-${tone}` }, word),
        severity("rr-sev-in"),
        face.note.length ? el("span", { class: "gr-note" }, face.note.join(", ")) : null,
      ),
      severity("rr-sev-out"),
      el("span", { class: `gr-state gr-${tone}` }, word),
    );
    line.addEventListener("click", () => toggle(key));
    const actions = el("div", { class: "rr-main" });
    const said = el("div", { class: "rr-said" });
    const row = el(
      "li",
      { class: `rr${isOpen ? " is-open" : ""}`, "data-row": key, "data-id": thing.item?.id },
      el("div", { class: "rr-head" }, line, actions, el("span", { class: "rr-chev", "aria-hidden": "true" }, isOpen ? chevronDownIcon() : chevronRightIcon())),
      said,
    );
    heed(row, key, line);
    // After Cancel has done its own work, the row draws again without the question and what stood with it.
    row.addEventListener("click", (event) => {
      if (!(event.target as Element).closest(".pr-confirm-row > .btn-quiet")) return;
      last = { row: key, focus: `${key}|main` };
      redraw(true);
    });
    row.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      const cancel = row.querySelector<HTMLButtonElement>(".pr-confirm-row > .btn-quiet");
      if (!cancel && open !== key) return;
      event.stopPropagation();
      if (cancel) return cancel.click();
      show(null);
      rowOf(key)?.querySelector<HTMLElement>(".gr-line")?.focus({ preventScroll: true });
    });
    return { row, said, actions };
  }

  /** Words on a control the list draws as an icon, and a focus key of this row's own. */
  function dress(node: HTMLElement, key: string, kind: string, label: string): void {
    node.classList.remove("btn-icon");
    node.classList.add("rr-btn");
    node.dataset.focus = `${key}|${kind}`;
    if (!node.querySelector(".rr-label")) node.append(el("span", { class: "rr-label" }, label));
  }

  function lead(node: HTMLElement, { thing }: Built, kind: string): void {
    let label = "Merge";
    if (kind === "fix" || kind === "update") {
      label = kind === "update" ? "Update" : thing.item ? fixWord(thing.item) : "Fix";
      if (thing.kind === "pull") node.setAttribute("aria-label", `${label} #${thing.number}`);
    }
    dress(node, thing.key, "main", label);
    node.classList.replace("btn-quiet", "btn-primary");
  }

  /** A pull request merged from this page: it says so until the list drops it. */
  function mergedRow({ thing, face }: Built): HTMLElement {
    const note = mergedNotes.get(urlKey(thing.url)) ?? mergedNoteOf(thing.url);
    if (open === thing.key) open = null;
    return el(
      "li",
      { class: "rr", "data-row": thing.key, "data-merged": "" },
      el(
        "div",
        { class: "rr-head" },
        el(
          "div",
          { class: "gr-line", title: face.title },
          face.icon(),
          el("span", { class: "gr-text" }, el("span", { class: "gr-title" }, face.title), note ? el("span", { class: "gr-note" }, note) : null),
          el("span", { class: "gr-state gr-muted" }, "Merged"),
        ),
      ),
    );
  }

  function details(built: Built, row: HTMLElement, buttons: HTMLElement[], work: HTMLElement | null): HTMLElement {
    const { thing, face } = built;
    const now = Date.now();
    const github = button("", { title: "Open this on GitHub in a new tab", onClick: () => openOrShow(context, thing.url, row, (line) => say(thing.key, line)) });
    github.replaceChildren(externalLinkIcon());
    dress(github, thing.key, "github", OPEN_LABEL);
    github.setAttribute("aria-label", `${OPEN_LABEL}: ${face.title}`);
    const words: HTMLElement[] = [];
    const again = (text: string, running: boolean): void => {
      const node = button(running ? "Reading..." : "Read again", { title: "Read this pull request from GitHub again", onClick: () => readAgain(thing as PullThing) });
      node.classList.add("rr-again");
      node.dataset.focus = `${thing.key}|again`;
      // Not `disabled`: that would drop the focus. A press while it runs sends nothing (read).
      if (running) node.setAttribute("aria-disabled", "true");
      words.push(el("p", { class: "rr-note" }, text), node);
    };
    let facts: Fact[];
    if (thing.kind === "pull") {
      const { card, reading, error } = cardOf(thing);
      words.push(el("p", { class: "rr-say" }, pullSentence(thing, card, error !== null)));
      if (thing.snoozed) words.push(el("p", { class: "rr-note" }, `${thing.snoozed}. It comes back to Needs you then, or sooner if it gets worse.`));
      facts = pullFactsOf(thing, card, reading && error === null, now);
      if (isUpdating(thing.url)) words.push(el("p", { class: "rr-note", role: "status" }, "The branch update is on its way."));
      const tried = cards.get(urlKey(thing.url))?.at;
      if (error) again(`The details could not be read (${error.replace(/\.$/, "")}). The list knows only this much. Last tried at ${clock(tried ?? now)}.`, reading);
    } else {
      words.push(el("p", { class: "rr-say" }, alertSentence(thing, now)));
      facts = alertFacts(thing, now);
      const by = fixingPull(thing);
      if (by) {
        // Which alerts its merge closes is known once its own answer was read.
        const card = cards.get(urlKey(by.url))?.card ?? null;
        const ends = thing.alerts.filter((alert) => closes(by, alert, card, thing.repo.default_branch)).length;
        const some = ends && ends < thing.alerts.length ? `, which fixes ${ends} of the ${thing.alerts.length}` : "";
        const go = el(
          "button",
          { type: "button", class: "linkish rr-go", title: `Open #${by.number} in this list`, "data-focus": `${thing.key}|by` },
          `Pull request #${by.number} raises ${thing.alerts[0]!.package} to ${bumpOf(by)!.to}${some}`,
        );
        go.addEventListener("click", () => {
          const key = pullKey(by.url);
          show(key);
          const line = rowOf(key)?.querySelector<HTMLElement>(".gr-line");
          line?.focus({ preventScroll: true });
          line?.scrollIntoView?.({ block: "nearest" });
        });
        words.push(go);
      }
    }
    const stale = staleAt();
    if (stale !== null) words.push(el("p", { class: "rr-note" }, stale ? `The list was last read at ${clock(stale)}, so this may be old.` : "The list could not be read, so this may be old."));
    return el(
      "div",
      { class: "rr-panel", id: `rr-${slug(thing.key)}`, role: "group", "aria-label": `${face.title}, details` },
      el("div", { class: "rr-acts" }, ...buttons, github),
      work,
      ...words,
      el(
        "dl",
        { class: "rr-facts", "data-n": String(facts.length) },
        ...facts.map(({ label, value, tone }) => el("div", { class: "rr-fact" }, el("dt", {}, label), el("dd", { class: tone ? `gr-${tone}` : undefined }, ...breakable(value)))),
      ),
    );
  }

  // ── rows Needs you builds ──

  const builtFor = (item: AttentionItem): Built | undefined =>
    (building ? rows.get(building) : undefined) ?? [...rows.values()].find(({ thing }) => thing.item?.id === item.id);

  const table: Omit<TableHooks, "draw"> = {
    message: (_p, id, line) => {
      const at = acted !== null && (acted === FIX_ALL ? head?.item.id : rows.get(acted)?.thing.item?.id) === id ? acted : [...rows.values()].find(({ thing }) => thing.item?.id === id)?.thing.key;
      if (at) say(at, line);
    },
    shell: (_p, item) => {
      const built = builtFor(item);
      // The heading's button, or a row that has left the page while its merge ran: nothing to frame.
      if (building === FIX_ALL || !built) {
        const [text, actions] = [el("div"), el("div")];
        return { row: el("div", {}, text, actions), text, actions };
      }
      const { row, said, actions } = frame(built);
      return { row, text: said, actions };
    },
    finish: (_p, row, item) => {
      // A merge that runs keeps its row as it is.
      if (item.url && mergingNode(item.url) === row) return;
      const built = builtFor(item);
      if (building === FIX_ALL || !built) return;
      const { key } = built.thing;
      const said = row.querySelector<HTMLElement>(":scope > .rr-said")!;
      const actions = row.querySelector<HTMLElement>(":scope > .rr-head > .rr-main")!;
      const note = said.querySelector('.attn-meta[role="status"]')?.textContent;
      if (note) {
        mergedNotes.set(urlKey(item.url), note);
        const merged = mergedRow(built);
        row.replaceChildren(...merged.childNodes);
        row.classList.remove("is-open");
        row.dataset.merged = "";
        queueMicrotask(settle);
        return;
      }
      const asking = row.querySelector<HTMLElement>(":scope > .pr-confirm");
      const work = said.querySelector<HTMLElement>(":scope > .attn-working");
      // The line's own words say the title and the facts; what the merge rests on stands with its question.
      for (const node of [...said.children]) if (!node.matches(".pr-why") && !(asking && node.matches(".attn-merge-facts, .attn-merge-record"))) node.remove();
      const buttons = [...actions.querySelectorAll<HTMLButtonElement>("button[data-focus]")];
      const of = (kind: string): HTMLButtonElement | undefined => buttons.find((node) => node.dataset.focus === `${item.id}:${kind}`);
      // A draft or a closed one offers nothing. A chat starts only on an item that is open in the list, not on a
      // snoozed one. A Fix that takes on more than this row stands beside the heading.
      const { off } = stateOf(built);
      const asleep = built.thing.kind === "pull" && built.thing.snoozed !== null;
      const review = off || asleep ? undefined : of("review");
      const merge = off ? undefined : of("merge");
      const fix = off || asleep || (built.thing.kind === "alert" && head) ? undefined : of("fix");
      // A behind pull request is updated on GitHub from this button, in the Merge slot, with no chat.
      const update = off || asleep ? undefined : of("update");
      const main = merge ?? update ?? fix;
      if (main) lead(main, built, main === merge ? "merge" : main === update ? "update" : "fix");
      if (review) dress(review, key, "review", "Review");
      actions.replaceChildren(...(main ? [main] : []));
      if (open === key) row.append(details(built, row, review ? [review] : [], work));
    },
  };
  const { panel, stop: leavePage } = guestPanel(context, root, table, () => redraw(true));

  // ── rows without an item ──

  function plainRow(built: Built): HTMLElement {
    const { thing } = built;
    const running = mergingNode(thing.url);
    if (running?.matches("li.rr")) return running;
    const { row } = frame(built);
    if (open !== thing.key) {
      if (thing.kind === "pull" && askedHere(panel, thing.url)) shut(thing, row, "It left the Needs you list, so the merge question closed.");
      return row;
    }
    keepRowWith(panel, row);
    if (thing.kind !== "pull") {
      row.append(details(built, row, [], null));
      return row;
    }
    const { card: known, reading, error, old: behind } = cardOf(thing);
    // A question that stands keeps the card it was asked on while the changed pull request is read again.
    const waiting = !known && (reading || behind) && askedHere(panel, thing.url);
    const card = known ?? (waiting ? (cards.get(urlKey(thing.url))?.card ?? null) : null);
    // A repo to look at only, the viewer's own list and a draft offer nothing, as in Needs you.
    const may = getAttention().data?.can_chat && !thing.repo.view_only && thing.repo.scope !== "mine" && card?.state === "open" && !card.draft;
    if (!may || !card) {
      row.append(details(built, row, [], null));
      if (askedHere(panel, thing.url)) {
        const why = card?.state === "merged" || card?.state === "closed" ? `It is ${card.state} now` : card?.draft ? "It is a draft now" : error ? "It could not be read again" : "It can no longer merge from here";
        shut(thing, row, `${why}, so the merge question closed.`);
      }
      return row;
    }
    const of = stampOf(thing);
    const hooks: MergeHooks = {
      origin: "needs-you",
      rebuild: (fresh) => {
        cards.set(urlKey(thing.url), { card: fresh, error: null, reading: false, at: Date.now(), of });
        return plainRow(rows.get(thing.key) ?? built);
      },
      again: () => redraw(true),
      closed: (words) => shut(thing, row, words),
      waiting,
      place: () => rowOf(thing.key) ?? null,
      merged: (done, result) => {
        mergedNotes.set(urlKey(thing.url), `Merged #${done.number} (${result.method === "squash" ? "squashed" : "merge commit"})${result.sha ? ` ${result.sha.slice(0, 7)}` : ""}`);
        queueMicrotask(settle);
        return mergedRow(built);
      },
    };
    const deps = {
      context,
      refresh: async () => {
        if (!wasMerged(thing.url)) read(thing);
        await reloadPanel(panel, true);
      },
    };
    const offers = el("div", { class: "rr-offers" });
    const merge = card.merge.allowed ? mergeButton(deps, card, row, offers, hooks) : null;
    offers.append(...(merge ? [merge] : []), ...stateButtons(deps, card, row, hooks));
    merge?.prepend(gitMergeIcon());
    for (const node of offers.querySelectorAll<HTMLElement>("button")) {
      node.classList.add("rr-btn");
      node.dataset.focus = `${thing.key}|${node === merge ? "main" : "update"}`;
    }
    merge?.addEventListener("click", () => {
      askIn(panel, thing.url, card, of);
      redraw(true);
    });
    offers.querySelector("[data-update]")?.addEventListener("click", () => redraw(true));
    row.append(details(built, row, offers.childElementCount ? [offers] : [], null));
    keepConfirm(deps, card, row, offers, hooks);
    // Under the row's head, where the question of a row with an item stands.
    const asking = row.querySelector(":scope > .pr-confirm");
    if (asking) row.querySelector(":scope > .rr-panel")!.before(asking);
    return row;
  }

  /** The merge question of *thing* is over, and *words* on its new row say why. */
  function shut(thing: PullThing, row: HTMLElement, words: string): void {
    dropAsked(panel, thing.url);
    row.append(Object.assign(notice(words, "info"), { className: "notice notice-info flash" }));
  }

  // ── the heading's Fix ──

  /** The repo's one Fix, when it takes on more than one row: it stands beside the Alerts heading. */
  let head: { item: AttentionItem; section: string; count: number; names: string } | null = null;

  function headOf(built: Built[]): typeof head {
    const fixing = built.filter(({ thing }) => thing.kind === "alert" && thing.item);
    const { thing, section } = fixing[0] ?? {};
    if (thing?.kind !== "alert" || !section) return null;
    const every = thing.repo.alerts.filter((alert) => alert.bucket === "fix");
    // The item counts what its chat takes on; the list may be shortened. Never fewer than the list shows to fix.
    const count = Math.max(alertsOf(thing.item) - fixedCount(thing.repo, thing.item!), every.length);
    if (fixing.length < 2 && count <= thing.alerts.length) return null;
    return { item: thing.item!, section, count, names: [...new Set(every.map((alert) => alert.package))].join(", ") };
  }

  function heading(section: string): HTMLElement | null {
    const { data } = getAttention();
    if (head?.section !== section || !data) return null;
    building = FIX_ALL;
    let made: HTMLElement;
    const actions = el("div", { class: "rr-main" });
    try {
      made = rowNode(panel, head.item, data);
    } finally {
      building = null;
    }
    const fix = [...made.querySelectorAll<HTMLButtonElement>("button[data-focus]")].find((node) => node.dataset.focus === `${head!.item.id}:fix`);
    if (fix) {
      dress(fix, FIX_ALL, "main", `Fix all ${head.count}`);
      fix.setAttribute("aria-label", `Fix all ${head.count} alerts of this repo: ${head.names}`);
      fix.title = `Takes on all ${head.count} alerts of this repo: ${head.names}`;
      fix.classList.replace("btn-quiet", "btn-primary");
      actions.append(fix);
    }
    const row = el("div", { class: "rr rr-lab", "data-row": FIX_ALL }, el("div", { class: "rr-lab-line" }, el("h4", { class: "gr-lab" }, section), actions));
    heed(row, FIX_ALL);
    carry(row, old.get(FIX_ALL));
    return row;
  }

  /** The message that stood on the row before stands on the new one. */
  function carry(row: HTMLElement, was: HTMLElement | undefined): void {
    const line = was?.querySelector<HTMLElement>(":scope > .flash");
    if (!line || row.querySelector(":scope > .flash")) return;
    // Said once: after a poll the same words on the new row are not news.
    if (polled) line.removeAttribute("role");
    row.append(line);
  }

  // ── messages and the focus ──

  function say(key: string, line: HTMLElement | null): void {
    const row = rowOf(key);
    row?.querySelector(":scope > .flash")?.remove();
    if (!line) return;
    line.classList.add("flash");
    row?.append(line);
  }

  const focusIn = (event: Event): void => {
    const node = event.target as HTMLElement;
    const row = node.closest?.<HTMLElement>(ROW);
    if (!row) return void (last = null);
    const question = node.closest<HTMLElement>(".pr-confirm");
    const at = question ? [...question.querySelectorAll(FOCUSABLE)].indexOf(node) : -1;
    const control = node.closest<HTMLElement>("[data-focus]");
    last = { row: row.dataset.row!, focus: at >= 0 ? `ask:${at}` : (control?.dataset.focus ?? row.dataset.row!) };
  };
  const pressed = (): void => void (last = null);
  root.addEventListener("focusin", focusIn);
  root.addEventListener("click", focusIn, true);
  document.addEventListener("pointerdown", pressed, true);

  /** The focus had a place in the rows and lost it (its control went off, or its row went): give it the nearest one. */
  function settle(): void {
    const active = document.activeElement;
    if (!last || (active && active !== document.body && active.isConnected)) return;
    const { row: key, focus } = last;
    const row = rowOf(key);
    const to = (node: HTMLElement | null | undefined): boolean => {
      node?.focus({ preventScroll: true });
      return node !== null && node !== undefined && document.activeElement === node;
    };
    if (row && !("merged" in row.dataset)) {
      const question = [...row.querySelectorAll<HTMLElement>(":scope > .pr-confirm :is(button, input, a[href])")];
      // A question that has just been asked starts on Cancel, so a second Enter merges nothing.
      if (question.length && to(question[focus.startsWith("ask:") ? Number(focus.slice(4)) : question.findIndex((node) => node.matches(".btn-quiet"))])) return;
      const wanted = focus.startsWith("ask:") ? `${key}|main` : focus;
      if (to([...row.querySelectorAll<HTMLElement>("[data-focus]")].find((node) => node.dataset.focus === wanted))) return;
      if (to(row.querySelector<HTMLElement>(".gr-line"))) return;
    }
    const order = before.some(({ thing }) => thing.key === key) ? before : [...rows.values()];
    const at = order.findIndex(({ thing }) => thing.key === key);
    const section = key === FIX_ALL ? head?.section : order[at]?.section;
    for (const next of order.slice(at + 1)) {
      if (next.section === section && to(rowOf(next.thing.key)?.querySelector<HTMLElement>("button.gr-line"))) return;
    }
    const heading = [...root.querySelectorAll<HTMLElement>("h4")].find((node) => node.textContent === section) ?? root.querySelector<HTMLElement>("h3");
    if (!heading) return;
    heading.tabIndex = -1;
    to(heading);
  }

  // ── a draw ──

  /** Why the open row left, in one line. */
  function goneWords({ thing }: Built, now: Built[]): string {
    const name = thing.kind === "pull" ? `#${thing.number}` : thing.alerts[0]!.package;
    if (thing.kind === "alert" && now.some((next) => next.thing.kind === "alert" && next.thing.alerts[0]!.package === name)) {
      const by = now.map((next) => next.thing.kind === "alert" && next.thing.alerts[0]!.package === name && fixedBy(next.thing.alerts)).find(Boolean);
      if (by) return `${name} is fixed by #${by} and waits on GitHub.`;
      return thing.alerts[0]!.bucket === "fix" ? `${name} is fixed on ${thing.repo.default_branch} now and waits on GitHub.` : `${name} needs a fix again.`;
    }
    if (getGit().data?.repos.find((found) => found.repo === thing.repo.repo)?.error) return `${name} is not known now: the repo could not be read.`;
    if (getGit().data?.list_cut) return `${name} is not in the shortened list any more. GitHub may still have it open.`;
    if (thing.kind === "alert") return `${name} has no open alert any more.`;
    return wasMerged(thing.url) ? `${name} is merged.` : `${name} is no longer open: it was merged or closed.`;
  }

  return {
    begin: (built, force) => {
      polled = !force;
      before = [...rows.values()];
      old = new Map([...root.querySelectorAll<HTMLElement>(ROW)].map((node) => [node.dataset.row!, node]));
      rows = new Map(built.map((next) => [next.thing.key, next]));
      head = headOf(built);
      // A row that went takes its question, and a press still reading for one, with it.
      for (const { thing } of before) if (!rows.has(thing.key) && thing.kind === "pull") dropAsked(panel, thing.url);
      const now = open ? rows.get(open) : undefined;
      if (open && !now && shown) {
        gone = { section: shown.section, text: goneWords(shown, built) };
        open = null;
        shown = null;
      } else if (now) shown = now;
      // The list says something else than when the open row's details were read: read them again, once.
      if (now?.thing.kind === "pull" && !wasMerged(now.thing.url)) {
        const { old: behind, reading } = cardOf(now.thing);
        const thing = now.thing;
        if (behind && !reading) queueMicrotask(() => open === thing.key && readAgain(pull(thing.key) ?? thing));
      }
    },
    node: (key) => {
      const built = rows.get(key)!;
      const { thing } = built;
      const { data } = getAttention();
      let row: HTMLElement;
      building = key;
      try {
        // Merged from this page: an older answer that still lists it does not open it again.
        const done = thing.kind === "pull" && wasMerged(thing.url) && !mergingNode(thing.url);
        row = done ? mergedRow(built) : thing.item && data ? rowNode(panel, thing.item, data) : plainRow(built);
      } finally {
        building = null;
      }
      const was = old.get(key);
      if (!was || was === row) return row;
      carry(row, was);
      if (thing.kind !== "pull") return row;
      const stamp = stampOf(thing);
      const changed = stamps.has(key) && stamps.get(key) !== stamp;
      stamps.set(key, stamp);
      const asks = (node: HTMLElement): boolean => node.querySelector(":scope > .pr-confirm") !== null;
      if (asks(row) || "merged" in row.dataset || mergingNode(thing.url)) return row;
      // A question this row no longer draws is over: it never comes back by itself. One asked in Needs you meanwhile is not this row's.
      const moved = askedElsewhere(panel, thing.url);
      if (askedHere(panel, thing.url)) dropAsked(panel, thing.url);
      if (asks(was) && !moved && !row.querySelector(":scope > .flash")) {
        shut(thing, row, thing.pr?.draft ? "It is a draft now, so the merge question closed." : changed ? "The merge question closed, because the pull request changed." : "The merge question closed. Press Merge again.");
      }
      return row;
    },
    end: () => {
      old.clear();
      settle();
    },
    mark: () => {
      const seen = (node: HTMLElement | undefined): boolean => {
        const at = node?.getBoundingClientRect();
        return at !== undefined && at.bottom > 0 && at.top < window.innerHeight;
      };
      const pressed = last?.row ?? acted;
      const key = pressed && seen(rowOf(pressed)) ? pressed : [...root.querySelectorAll<HTMLElement>(ROW)].find(seen)?.dataset.row;
      return key ? () => rowOf(key) : null;
    },
    signature: () => {
      const work = getAttention().data;
      return [
        open,
        gone,
        work?.can_chat,
        getGit().error ? [describeError(getGit().error), getGit().at] : null,
        head?.count,
        [...rows.values()].map(({ thing }) => [
          thing.item && workingOf(panel, thing.item),
          thing.kind === "pull" && [wasMerged(thing.url), askedHere(panel, thing.url), isUpdating(thing.url), mergingNode(thing.url) !== undefined, cards.get(urlKey(thing.url))?.reading, cards.get(urlKey(thing.url))?.at, cards.get(urlKey(thing.url))?.error],
        ]),
      ];
    },
    gone: (section) => (gone?.section === section ? el("p", { class: "rr-gone", role: "status" }, gone.text) : null),
    goneFrom: () => gone?.section ?? null,
    heading,
    leave,
    stop: () => {
      leave();
      leavePage();
      document.removeEventListener("pointerdown", pressed, true);
    },
  };

  function leave(): void {
    for (const { thing } of rows.values()) {
      if (thing.kind === "pull") dropAsked(panel, thing.url);
    }
    head = null;
    stamps = new Map();
    open = null;
    shown = null;
    gone = null;
    last = null;
    acted = null;
    rows = new Map();
    before = [];
  }
}
