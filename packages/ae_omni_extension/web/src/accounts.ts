// The Admin Center's Accounts card (2026-10-21): every signed-in Claude login
// (the default, personal ones, shared ones) and the Codex login, each with its
// 5-hour and weekly use, from `GET /v1/ae/limits/accounts`
// (ae_omni_policies/limits.py, "Per account").
//
// Why: the owner runs several Claude logins and one Codex login, and usage was
// visible only per session (the rail's Usage card), so the account nearest its
// limit was found by opening sessions one by one. This card is the one place
// that says which account has room.
//
// 2026-12-23: the rows became a band of tiles (accountTiles.ts): what is left this week, the pace and the
// reset, one tile per account in the server's order.
//
// Read on activate, on focus and every minute while visible (the relay posts every five). After every draw it
// sets the band's state words and hands the page its Accounts tile (tiles.ts), which says the same.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { accountTiles, accountsWords, readAccount } from "./accountTiles";
import { type AccountRow, describeError, fetchAccounts } from "./api";
import { liveNeedsLink } from "./attentionStore";
import { type BandTone, notRefreshed, setBandState } from "./board";
import { el, notice, replaceChildren, replaceIfChanged } from "./dom";
import { type Health, registerRefresh, setTile, staleTile, type Tile } from "./tiles";

export const POLL_MS = 60_000;

const HEALTH: Record<BandTone, Health> = { ok: "ok", warn: "attention", err: "problem", idle: "idle" };

/** What the Services row adds when the band's words leave it out: how many accounts have an old reading or none. */
function notFresh(rows: AccountRow[], now: number, said: string): string {
  const count = rows.filter((row) => readAccount(row, now).tone === "idle").length;
  const words = `${count} without a fresh reading`;
  return count && said !== words ? words : "";
}

export const SETTINGS_TITLE = "Claude accounts are managed in OmniGent Settings > Claude accounts.";

/**
 * The Accounts tile: how many accounts, and the band's own words and tone (accountTiles.ts), so the Overview
 * never says something else than the tab.
 */
export function accountsTile(rows: AccountRow[] | null, now: number, error: unknown = null): Tile {
  if (!rows) {
    return {
      id: "accounts",
      value: error ? "Unknown" : "Reading...",
      note: error ? "could not be read" : "Manage in Settings",
      health: error ? "attention" : "idle",
      title: SETTINGS_TITLE,
    };
  }
  const words = accountsWords(rows, now);
  const also = notFresh(rows, now, words.text);
  return {
    id: "accounts",
    value: String(rows.length),
    note: "Manage in Settings",
    health: HEALTH[words.tone],
    summary: words.text,
    ...(also ? { also } : {}),
    title: SETTINGS_TITLE,
  };
}

// ── the section ─────────────────────────────────────────────────────────────

interface SectionState {
  rows: AccountRow[] | null;
  at: number;
  error: unknown;
  /** The failure the status line last said, so an unchanged one is not announced again. */
  said: string;
}

function render(root: Parts, state: SectionState): void {
  const now = Date.now();
  const said = state.error ? describeError(state.error) : "";
  // The rows redraw every read for their ages; the failure notice only when it
  // changes, or a screen reader would announce its role="alert" each minute.
  if (said !== state.said) {
    state.said = said;
    replaceChildren(root.status, [
      said ? notice(`The accounts could not be read (${said}).`, "error") : null,
    ]);
  }
  if (!state.rows) {
    replaceIfChanged(root.list, [state.error ? null : el("p", { class: "meta" }, "Reading...")]);
  } else if (!state.rows.length) {
    replaceIfChanged(root.list, [el("p", { class: "meta" }, "No account has signed in yet.")]);
  } else {
    // The last good rows stay, with the failure said above them.
    replaceIfChanged(root.list, accountTiles(state.rows, now, state.error ? state.at : null));
  }
  setBandState(
    root.state,
    !state.rows
      ? state.error
        ? { text: "Could not be read", short: "Not read", tone: "warn" }
        : { text: "Reading", tone: "idle" }
      : (notRefreshed(state.at, state.error, 0, now) ?? accountsWords(state.rows, now)),
  );
  const tile = accountsTile(state.rows, now, state.error);
  setTile(state.rows ? staleTile(tile, state.error) : tile, state.at || undefined);
}

interface Parts {
  status: HTMLElement;
  list: HTMLElement;
  /** The band's state line, when the section is in its band. */
  state: HTMLElement | null;
}

/** The Accounts card's body; activateAccounts fills it. */
export function accountsSection(): HTMLElement {
  return el(
    "div",
    { class: "admin-block admin-accounts band-body" },
    el("div", { class: "page-status accounts-status" }),
    el("div", { class: "accounts-list" }),
    liveNeedsLink("accounts"),
  );
}

let timer: ReturnType<typeof setTimeout> | null = null;
let onFocus: (() => void) | null = null;
/** Bumped by every activate and deactivate, as in host.ts. */
let generation = 0;

function stop(): void {
  if (timer) clearTimeout(timer);
  timer = null;
  if (!onFocus) return;
  window.removeEventListener("focus", onFocus);
  document.removeEventListener("visibilitychange", onFocus);
  onFocus = null;
}

/** Read and draw the section *root* (from accountsSection), again on focus and every minute. */
export function activateAccounts(context: ExtensionContext, root: HTMLElement): void {
  const list = root.querySelector<HTMLElement>(".accounts-list");
  const status = root.querySelector<HTMLElement>(".accounts-status");
  if (!list || !status) throw new Error("Accounts section is missing");
  const parts: Parts = {
    status,
    list,
    state: root.closest(".admin-card")?.querySelector<HTMLElement>(".band-st") ?? null,
  };
  const mine = ++generation;
  const live = () => generation === mine;
  stop();
  const state: SectionState = { rows: null, at: 0, error: null, said: "" };
  let reading: Promise<void> | null = null;
  const schedule = () => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      // A hidden tab does not poll; visibilitychange reads on return.
      if (document.visibilityState === "visible") void refresh();
      else schedule();
    }, POLL_MS);
  };
  const refresh = (): Promise<void> => {
    if (reading) return reading;
    reading = fetchAccounts(context)
      .then(
        (answer) => {
          if (!live()) return;
          state.rows = answer.accounts;
          state.at = Date.now();
          state.error = null;
        },
        (error: unknown) => {
          if (live()) state.error = error ?? new Error("Request failed");
        },
      )
      .then(() => {
        if (!live()) return;
        render(parts, state);
        schedule();
      })
      .finally(() => {
        reading = null;
      });
    return reading;
  };
  render(parts, state);
  void refresh();
  registerRefresh("accounts", () => (live() ? refresh() : undefined));
  onFocus = () => {
    if (document.visibilityState === "visible") void refresh();
  };
  window.addEventListener("focus", onFocus);
  document.addEventListener("visibilitychange", onFocus);
}

export function deactivateAccounts(): void {
  generation++;
  stop();
}
