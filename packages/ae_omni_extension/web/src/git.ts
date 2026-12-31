// The Admin Center's Git repos card (2026-10-24): every repo across the GitHub accounts the box can
// read. Data comes from `GET /v1/ae/git` (ae_omni_policies/git.py, admins only).
//
// Why: the owner keeps repos under several accounts; the pull requests, stale branches and alerts
// GitHub has not cleared lived on four different pages, and a list of everything hid the two things
// that needed them. The rows that need the owner are listed once, in the Needs you panel (2026-11-03).
//
// Since 2026-12-22 the card is a repo list beside one open repo (repoList.ts and repoPane.ts, which
// share gitStore.ts and can mount anywhere). This file reads: on activate, on focus and when the page
// header's refresh button runs (the server caches the answer for five minutes). It hands the page its
// Git tile, and remembers the filter and the scope in `storage.user` (keys `git.view` and
// `git.scope`), the way vault.ts remembers its own.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { AeRequestError, describeError, fetchGit, type GitOverview, type GitScope } from "./api";
import { attentionCount, sourceRead, urgentCount } from "./attentionStore";
import { el } from "./dom";
import { type Chip, getGit, isChip, onGit, pickedRow, plural, publishGit, setGitReader, touchGit } from "./gitStore";
import { isScope, mountRepoList, type ShipHooks } from "./repoList";
import { mountRepoPane } from "./repoPane";
import { type Health, registerRefresh, setTile, staleTile, type Tile } from "./tiles";

const VIEW_KEY = "git.view";
/** The Company, Mine, All switch, remembered per viewer (2026-11-08). */
const SCOPE_KEY = "git.scope";

/** "8 need you, 0 alerts to fix": the header line; "Nothing needs you" when it is quiet. */
export function summaryWords(data: GitOverview): string {
  const n = attentionCount("git");
  const fix = plural(data.totals.alerts_fix, "alert");
  if (n === null) return `${fix} to fix`;
  if (n === 0) return "Nothing needs you";
  return `${n === 1 ? "1 needs you" : `${n} need you`}, ${fix} to fix`;
}

export function gitTile(data: GitOverview | null, error: unknown): Tile {
  if (!data) {
    const forbidden = error instanceof AeRequestError && error.status === 403;
    return {
      id: "git",
      value: forbidden ? "Admins" : error ? "Unknown" : "Reading...",
      note: forbidden ? "admins only" : error ? "could not be read" : "",
      health: error && !forbidden ? "attention" : "idle",
    };
  }
  // An empty personal list on a server whose company list is set up: the card stays set up
  // (2026-12-18). An older server sends no company_configured and keeps the old line.
  if (!data.configured && data.scope === "mine" && data.company_configured === true) {
    return { id: "git", value: "None yet", note: "no personal repos", health: "idle" };
  }
  if (!data.configured) {
    return { id: "git", value: "Not set up", note: "no repos listed", health: "idle", notSetUp: true, ...(error ? { failed: true as const } : {}) };
  }
  // The count is the panel's (the server's rules); before its first read the tile waits for it.
  const n = attentionCount("git");
  const urgent = urgentCount("git") ?? 0;
  const health: Health =
    urgent > 0
      ? "problem"
      : (n ?? 0) > 0 || data.error || data.sweep?.error
        ? "attention"
        : n === null
          ? "idle"
          : "ok";
  return {
    id: "git",
    value: n === null ? "Reading..." : n ? `${n} need you` : "All clear",
    summary: summaryWords(data),
    brief: n === null ? undefined : n ? (n === 1 ? "1 needs you" : `${n} need you`) : "Git clear",
    note: `${data.totals.alerts_fix} to fix, ${data.totals.alerts_waiting} waiting on GitHub`,
    health,
    ...(data.error || data.totals.repo_errors ? { also: data.error ? "part of it not read" : `${plural(data.totals.repo_errors, "repo")} not read` } : {}),
  };
}

// ── remembered view ─────────────────────────────────────────────────────────

interface Remembered {
  /** Whether Show all was open before 2026-12-22. Written back unchanged, so an older page still reads its own view. */
  open: boolean;
  chip: Chip;
  scope: GitScope;
}

/** Read the remembered view; the defaults without storage or with something odd in it. */
async function loadView(context: ExtensionContext): Promise<Remembered> {
  const view: Remembered = { open: false, chip: "active", scope: "all" };
  try {
    const found = await context.storage.user.get<unknown>(VIEW_KEY);
    if (found && typeof found === "object" && !Array.isArray(found)) {
      const { open, chip } = found as { open?: unknown; chip?: unknown };
      if (typeof open === "boolean") view.open = open;
      if (isChip(chip)) view.chip = chip;
    }
  } catch {
    // No storage: the defaults, kept in memory until the page closes.
  }
  try {
    const scope = await context.storage.user.get<unknown>(SCOPE_KEY);
    if (isScope(scope)) view.scope = scope;
  } catch {
    // The same: All, kept in memory until the page closes.
  }
  return view;
}

function save(context: ExtensionContext, key: string, value: unknown): void {
  try {
    context.storage.user.set(key, value).catch(() => {
      // storage.user unavailable: kept in memory until the page closes.
    });
  } catch {
    // Refused before a promise was made.
  }
}

// ── the card ────────────────────────────────────────────────────────────────

const clock = (at: number) => new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

/** The card's body; activateGit fills it. */
export function gitSection(): HTMLElement {
  return el(
    "div",
    { class: "admin-block admin-git" },
    el("p", { class: "meta refreshed git-refreshed" }),
    el("div", { class: "gr-host" }, el("div", { class: "gr-split" })),
  );
}

/** Where the Ship tab wants the card's pieces (ship/tab.ts, 2026-12-22); null: side by side in the card. */
export interface GitHosts extends ShipHooks {
  list: HTMLElement;
  pane: HTMLElement;
  /** Says when the answer landed: the card's header, which says it elsewhere, is not on that tab. */
  updated: HTMLElement;
}
let hosts: GitHosts | null = null;
let place: (() => void) | null = null;

export function setGitHosts(next: GitHosts | null): void {
  if (next === hosts) return;
  hosts = next;
  place?.();
}

/** What the running card holds: its two pieces, its listeners and its place in the store. */
let stops: Array<() => void> = [];
/** Bumped by every activate and deactivate, as in accounts.ts. */
let generation = 0;

/** Read and draw the card *root* (from gitSection, or a card holding it), again on every focus. */
export function activateGit(context: ExtensionContext, root: HTMLElement): void {
  deactivateGit();
  const split = root.querySelector<HTMLElement>(".gr-split");
  if (!split) throw new Error("Git repos card is missing .gr-split");
  // In the card the header carries the time, so this one may have moved.
  const refreshed = root.querySelector<HTMLElement>(".git-refreshed");
  const mine = generation;
  const current = () => generation === mine;
  let open = false;
  let reading: Promise<void> | null = null;
  let readSeq = 0;
  let drawn = "";

  const showTile = () => {
    const { data, error, at } = getGit();
    for (const node of [refreshed, hosts?.updated]) if (node) node.textContent = at ? `Updated ${clock(at)}` : "";
    const tile = gitTile(data, error);
    setTile(data ? staleTile(tile, error) : tile, at || undefined);
  };
  /** Another list: a read of the one before may still be on its way and must not land on this one. */
  const useScope = (scope: GitScope) => {
    readSeq++;
    reading = null;
    drawn = "";
    publishGit({ scope, data: null, error: null, at: 0, picked: null, quietOpen: false });
  };
  const refresh = (): Promise<void> => {
    if (reading) return reading;
    const seq = ++readSeq;
    const wanted = () => current() && seq === readSeq;
    let { data, error, at } = getGit();
    reading = fetchGit(context, getGit().scope)
      .then(
        (answer) => {
          data = answer;
          at = Date.now();
          error = null;
        },
        (failed: unknown) => {
          // The last good answer stays, with the failure said above it.
          error = failed ?? new Error("Request failed");
        },
      )
      .then(() => {
        if (!wanted()) return;
        // The Needs you list is built from this answer: read it again now (debounced).
        sourceRead();
        // An unchanged answer is not drawn again, so nothing moves under a finger. The quarter hour
        // is in the key because the stuck, old and late rules move with the clock.
        const next = JSON.stringify([data, error ? describeError(error) : null, Math.floor(Date.now() / (15 * 60_000))]);
        if (next !== drawn) {
          drawn = next;
          publishGit({ data, error, at });
        } else {
          // The same answer, but fresh: only its time is new.
          touchGit(at);
          showTile();
        }
      })
      .finally(() => {
        if (seq === readSeq) reading = null;
      });
    return reading;
  };

  setGitReader({
    readScope: (scope) => {
      useScope(scope);
      save(context, SCOPE_KEY, scope);
      void refresh();
    },
    saveChip: (chip) => save(context, VIEW_KEY, { open, chip }),
  });
  const onFocus = () => {
    if (document.visibilityState === "visible") void refresh();
  };
  window.addEventListener("focus", onFocus);
  document.addEventListener("visibilitychange", onFocus);
  let pieces: Array<() => void> = [];
  const unmount = () => {
    for (const stop of pieces) stop();
    pieces = [];
  };
  place = () => {
    unmount();
    pieces = [
      mountRepoList(context, hosts?.list ?? split, hosts ?? undefined),
      // A narrow card shows one of the two (repos.css): the open repo, or the list with In motion under it.
      onGit(() => {
        split.classList.toggle("is-picked", pickedRow() !== null);
        showTile();
      }),
      mountRepoPane(context, hosts?.pane ?? split, hosts ?? undefined),
    ];
    showTile();
  };
  place();
  stops = [
    unmount,
    () => (place = null),
    () => window.removeEventListener("focus", onFocus),
    () => document.removeEventListener("visibilitychange", onFocus),
    () => setGitReader(null),
  ];
  showTile();
  // The remembered scope decides what the first read asks for, so the view loads first.
  void loadView(context).then((view) => {
    if (!current()) return;
    open = view.open;
    // A read of the default scope may already be on its way (a focus event, a refresh button).
    if (view.scope !== getGit().scope) useScope(view.scope);
    publishGit({ chip: view.chip });
    void refresh();
  });
  registerRefresh("git", () => (current() ? refresh() : undefined));
}

export function deactivateGit(): void {
  generation++;
  for (const stop of stops) stop();
  stops = [];
}
