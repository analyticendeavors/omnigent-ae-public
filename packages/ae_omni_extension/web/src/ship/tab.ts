// The Ship tab (2026-12-22, the owner's vote for page C). This file is the wiring: shell.ts is the frame and its
// widths; the deploy line, the Needs you table and the Git repos card's two pieces are drawn by their own files and
// only placed here. It reads nothing itself: what those three read, and nothing more, feeds the side list.
//
// Every way in (the Overview, "N in Needs you", a card link) chooses the place first, then scrolls and focuses,
// so nothing lands on a pane that is not showing. The place is kept for the visit, never past a reload.

import { areaCounts, sourcesOfArea, unreadSources } from "../needsModel";
import type { AttentionSource } from "../api";
import { attentionView } from "../attentionView";
import { getAttention, getFilter, onAttention, setFilter } from "../attentionStore";
import { CARD_SETTINGS_EVENT, type CardId, type CardSet, cardNotSetUp, footerNote, groupOf } from "../board";
import { cardGone, cardHidden, onCardState } from "../cardState";
import { el } from "../dom";
import { type GitHosts, setGitHosts } from "../git";
import { FILTERS, getGit, onGit, pickedRow, pickRepo, repoOfUrl, repoRows, setGitScope } from "../gitStore";
import type { NeedsTable } from "../needsTable";
import { scrollerOf } from "../repoList";
import { onTiles } from "../tiles";
import { createShipShell, type Place } from "./shell";

export interface ShipTabOptions {
  /** The Needs you table's slot (the shell moves the table in and out). */
  needs: HTMLElement;
  /** The tab's board: the deploy line, and the Git repos card, which only reads here. */
  board: HTMLElement;
  cards: CardSet;
  table: Pick<NeedsTable, "setPlace" | "openSource" | "closeSheet">;
}

export interface ShipTab {
  /** Show Needs you, at its heading (the Overview's Ship band). */
  openNeeds: () => void;
  /** Show the place that holds *source*, and focus the item *id* there, or its first one. */
  openSource: (source: AttentionSource, id?: string) => void;
  /** Open the repo that *url* belongs to in the Repos stage, as a press on its row does; false when it is not known. */
  openRepo: (url: string) => boolean;
  /** A link goes to card *id*, and this tab shows now: bring the place that holds the card. */
  reveal: (id: CardId) => void;
  stop: () => void;
}

const SOURCES = sourcesOfArea("ship");
const there = (id: CardId): boolean => !cardHidden(id) && !cardGone(id) && !cardNotSetUp(id);

/** The chosen place, for the visit: it outlives a tab that the Admin Center draws again. */
let place: Place = "needs";
/** Tests only. */
export function resetShipPlace(): void {
  place = "needs";
}

/** The page itself closes the repo on its way to another place. */
let leaving = false;
/** Whether a repo that an answer drops is this file's to close: the stage has it alone, or another tab is open. */
let takesDrop = (): boolean => false;
/** Where the page was when the open repo was opened, read by the first piece to hear of it: the next ones hide the list. */
let openedAt: { scroller: Element; top: number } | null = null;
/** The Git repos pieces, one set for the page's life: a tab drawn again takes them over, typed search and all. */
const gitHosts: GitHosts = {
  list: el("div", { class: "ship-list" }),
  pane: el("div", { class: "ship-repo" }),
  updated: el("p", { class: "meta ship-updated" }),
  leaving: () => leaving || (getGit().dropped && takesDrop()),
  openedAt: () => {
    if (openedAt) return openedAt;
    const scroller = scrollerOf(gitHosts.list);
    return (openedAt = { scroller, top: scroller.scrollTop });
  },
};
let mounts = 0;

export function mountShipTab(host: HTMLElement, options: ShipTabOptions): ShipTab {
  const { table, board, cards } = options;
  const mine = ++mounts;
  const shipCards: CardSet = Object.fromEntries(Object.entries(cards).filter(([id]) => groupOf(id as CardId) === "ship"));
  /** One repo is open, where the Git repos card shows at all. */
  const opened = (): boolean => pickedRow() !== null && there("git");
  let repo = opened();
  let { picked } = getGit();
  let filter = getFilter();
  host.classList.add("ship-host");
  board.classList.add("ship-line");
  const note = el("div", { class: "ship-note" });

  const shell = createShipShell(host, {
    line: board,
    needs: options.needs,
    list: gitHosts.list,
    pane: gitHosts.pane,
    updated: gitHosts.updated,
    note,
    open: (to, opener) => go(to, opener),
    back: () => {
      const from = showing();
      place = "needs";
      draw();
      shell.backHome(from);
    },
    settings: (opener) => opener.dispatchEvent(new CustomEvent(CARD_SETTINGS_EVENT, { bubbles: true, detail: null })),
    changed: () => draw(),
  });

  /** The place that shows: beside the stage, Repos with none open is Needs you, and so is a place that went away. */
  /** A link's repo that has still to take the focus (after a change of scope it draws only with the next answer). */
  let landing: { switched: boolean } | null = null;
  const landOnRepo = (): void => {
    if (!landing || pickedRow() === null) return;
    const { switched } = landing;
    landing = null;
    // After every piece has drawn. In one pane the pane itself focuses Back, unless the repo drew late.
    queueMicrotask(() => {
      if (switched || !shell.onePane()) land(gitHosts.pane.querySelector(".gr-pane-head .gr-h"));
    });
  };

  const showing = (): Place => (place === "repos" && (!there("git") || (!shell.onePane() && !repo)) ? "needs" : place);

  /** Close an open repo without the list and the pane going back to where it was opened. */
  function closeRepo(): void {
    if (!repo) return;
    leaving = true;
    pickRepo(null);
    leaving = false;
  }

  /** Bring *title* into view with the focus on it. */
  function land(title: HTMLElement | null): void {
    if (!title) return;
    title.tabIndex = -1;
    title.scrollIntoView?.({ block: "nearest" });
    title.focus({ preventScroll: true });
  }

  /** Every way to a place. *opener*: the entry pressed; none for a link from elsewhere. */
  function go(to: Place, opener?: HTMLElement): void {
    shell.measure();
    landing = null;
    // A phone's opened item lies over the whole page, so it closes before anything else shows.
    table.closeSheet();
    if (showing() === "needs" && !repo && to !== "needs") shell.leaveHome(to);
    // The filter belongs to the list it was set on; its chip shows nowhere else.
    if (to !== "needs") setFilter(null);
    // Chosen before the repo closes, so what that draws is already the new place.
    place = to;
    closeRepo();
    draw();
    if (opener) shell.arrive();
  }

  function draw(): void {
    const { data, error } = getAttention();
    const at = showing();
    const git = there("git");
    // A card switched off takes its open repo with it.
    repo = opened();
    table.setPlace(at === "repos" ? "needs" : at);

    const counts = data ? areaCounts("ship") : null;
    const urgent = counts?.urgent ?? 0;
    const review = counts?.review ?? 0;
    const unread = data ? unreadSources(data) : null;
    const unsure = unread && SOURCES.some((source) => unread.has(source)) ? "?" : "";
    shell.setEntry(
      "needs",
      !data
        ? { words: error ? "Not read" : "", tone: "err" }
        : urgent
          ? { words: `${urgent} urgent${unsure}`, tone: "err" }
          : { words: `${review}${unsure}`, tone: review || unsure ? "warn" : "muted" },
    );
    const here = (items: Array<{ source: AttentionSource }>): number => items.filter((item) => SOURCES.includes(item.source)).length;
    const count = (n: number): string => (data ? String(n) : "");
    shell.setEntry("reports", { words: count(Math.max(data?.quiet_total ?? 0, data?.quiet?.length ?? 0)) });
    const snoozed = here(data?.snoozed ?? []);
    // An entry never goes from under the page it opened.
    shell.setEntry("snoozed", { words: count(snoozed), hidden: !snoozed && at !== "snoozed" });
    shell.setEntry("dismissed", { words: count(data ? here(attentionView(data).dismissed) : 0) });
    const store = getGit();
    const active = FILTERS.find(({ id }) => id === "active")!;
    shell.setEntry("repos", {
      words: store.data?.configured ? `${repoRows().filter(active.has).length} active` : store.error ? "Not read" : "",
      tone: store.error ? "err" : "muted",
      hidden: !git || !shell.onePane(),
    });

    board.hidden = !there("deploys");
    shell.layout(at, repo, git);
  }

  /** This tab's cards that are off, hidden or not set up, said as the board says it. Settings is right under it. */
  function drawNote(): void {
    const words = footerNote(shipCards);
    words.querySelector("button")?.remove();
    note.textContent = (words.textContent ?? "").trim();
    note.hidden = words.hidden;
    draw();
  }

  const stops = [
    onAttention(() => {
      const next = getFilter();
      const asked = next !== null && next !== filter && SOURCES.includes(next);
      filter = next;
      // "N in Needs you", pressed in the list, the pane or a note: its panel shows first, then it scrolls there.
      if (asked && (place !== "needs" || repo)) {
        go("needs");
        queueMicrotask(() => options.needs.querySelector<HTMLElement>('[data-focus="filter:clear"]')?.focus({ preventScroll: true }));
        return;
      }
      draw();
    }),
    onGit(() => {
      const was = repo;
      repo = opened();
      if (repo && !was) {
        gitHosts.openedAt();
        table.closeSheet();
        // From a row of the side list or the pane: the stage, or the Repos screen, holds it.
        if (showing() === "needs") shell.leaveHome("repos");
        place = "repos";
        // The source filter belongs to the list that has just gone.
        setFilter(null);
      }
      const before = picked;
      ({ picked } = getGit());
      if (getGit().dropped) landing = null;
      if (!picked) openedAt = null;
      // Beside the list the repo opens at the stage's top: bring it into view.
      if (picked && picked !== before) queueMicrotask(() => !shell.onePane() && shell.arrive());
      // From what the store held, not from `repo`: an answer that also changes Needs you may have drawn already.
      if (before && !picked && !leaving && place === "repos") {
        // Back in one pane goes to the repos it came from. Beside the stage there is no such place, and a repo that
        // an answer dropped was closed by no one.
        const { dropped } = getGit();
        if (dropped || !shell.onePane()) place = "needs";
        if (dropped && shell.onePane() && !host.closest("[hidden]")) {
          const held = !document.activeElement || document.activeElement === document.body || host.contains(document.activeElement);
          draw();
          if (held) shell.backHome("repos");
          return;
        }
      }
      draw();
      landOnRepo();
    }),
    onCardState(drawNote),
    onTiles(drawNote),
  ];

  takesDrop = () => shell.onePane() || host.closest("[hidden]") !== null;
  setGitHosts(gitHosts);
  drawNote();

  return {
    openNeeds: () => {
      go("needs");
      shell.arrive();
      land(options.needs.querySelector(".attn-h"));
    },
    openRepo: (url) => {
      const name = repoOfUrl(url);
      if (!there("git")) return false;
      const find = (rows: ReturnType<typeof repoRows>) => rows.find(({ repo: found }) => found.repo.toLowerCase() === name);
      let row = find(repoRows());
      // Left out by the scope: All shows it, marked.
      const switched = !row && getGit().scope !== "all";
      if (switched) row = find(repoRows({ ...getGit(), scope: "all" }));
      if (!row) return false;
      // Opened from the Overview, the tab has only now got a width.
      shell.measure();
      if (switched) setGitScope("all");
      landing = { switched };
      pickRepo(row.repo.repo);
      return true;
    },
    openSource: (source, id) => {
      const { data } = getAttention();
      const listed = data?.items.some((item) => item.source === source);
      if (source === "issues" && !listed && data?.quiet?.length) {
        go("reports");
        const title = options.needs.querySelector<HTMLElement>(".attn-h");
        if (title) title.tabIndex = -1;
        title?.focus({ preventScroll: true });
        shell.arrive();
        return;
      }
      go("needs");
      table.openSource(source, id);
    },
    reveal: (id) => {
      shell.measure();
      if (id === "git") {
        if (shell.onePane()) go("repos");
        // After the link's own jump: the card itself is not drawn here, so the list takes it.
        queueMicrotask(() => (shell.onePane() ? shell.arrive() : land(gitHosts.list.querySelector(".gr-h"))));
      } else if (shell.onePane()) go("needs"); // The deploy line stands over Needs you there.
    },
    stop: () => {
      for (const stop of stops) stop();
      shell.destroy();
      // A tab drawn again in this same turn takes the pieces over; with none, the card has them back.
      queueMicrotask(() => {
        if (mine !== mounts) return;
        setGitHosts(null);
        takesDrop = () => false;
        openedAt = null;
        table.setPlace(null);
      });
    },
  };
}
