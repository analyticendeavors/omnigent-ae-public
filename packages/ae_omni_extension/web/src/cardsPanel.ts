// The Services tab (2026-12-23, vote services-r1: a band for each area, one switch with the rest inside the row,
// Setup in two halves, one list on a phone). Until then it was the Cards panel of 2026-11-07 drawn as a page: six
// columns, an eye in every row, any number of open rows and Setup as one long column; its drawer had had no caller
// since 2026-11-14 and is gone.
//
// One band per area (tiles.ts DOMAINS): its name and how many cards are on at the left, one row per card beside it.
// A row says what the card does now, carries a tag when it needs setup, is hidden for this viewer or holds unsaved
// typing, and has the switch, which is the admin's and turns the card on or off for everyone on this server. A row
// opens below itself, one at a time, with "Hide for me only" (the viewer's own, cardPrefs.ts), what Off does, and
// Setup (cardSetup.ts). After a card is turned off a line on top says so with an Undo.
//
// The rows live as long as the page: every read and every tile only changes the words that changed, so nothing a
// person is on (an open row, the focus, typing, a tip) goes away by itself.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { describeError, isAdminOnly, saidNo } from "./api";
import { timeWords } from "./board";
import { setCardHidden } from "./cardPrefs";
import { createCardSetup, type CardSetup, dayOf, missingWords, setText, syncChildren } from "./cardSetup";
import { askCards, type CardRow, cardHidden, cardsAt, getCards, goodCards, onCardState, setCards } from "./cardState";
import { conflictAnswer, fetchCards, setCardState } from "./cardsApi";
import { el } from "./dom";
import { createGitSetup, type GitSetup } from "./gitSetup";
import { closeOpenHint, hasOpenHint } from "./hint";
import {
  alertTriangleIcon,
  boltIcon,
  calendarEventIcon,
  chartBarIcon,
  chevronDownIcon,
  circleCheckIcon,
  cloudIcon,
  coinIcon,
  databaseIcon,
  eyeIcon,
  gaugeIcon,
  gitBranchIcon,
  houseIcon,
  keyIcon,
  rocketIcon,
  scaleIcon,
  sendIcon,
  serverIcon,
  settingsIcon,
  sharedIcon,
  tallVideoIcon,
  wideVideoIcon,
} from "./icons";
import { withTimeout } from "./requestTimeout";
import { onArea } from "./areas";
import { DOMAINS, type DomainId, onTiles, registerRefresh, type SharedDomainId } from "./tiles";
import "./cardsPanel.css";

export { DOCS_PATH } from "./cardSetup";
export const INTRO = "The switch turns a card on or off for everyone. Open a card to hide it for you only, or to set it up.";
export const FROZEN = "The server cannot read its saved card file, so switches and saving are paused. The cards show their defaults.";

/** While it is not known whether a card is on, the page reads again after these pauses, then once a minute (ms). */
export const CHECK_AFTER_MS = [5_000, 15_000, 30_000, 60_000];

export interface CardsPanelOptions {
  /** The element the list is drawn in (the Admin Center's Services tab). */
  into: HTMLElement;
  /** Open with this card's row open and scrolled into view. */
  focus?: string;
  /** True when the board shows the card as not set up on this server (the "Needs setup" tag). */
  notSetUp?: (id: string) => boolean;
  /** What a card is doing now, in a few words; "" when nothing was read yet. */
  doing?: (id: string) => string;
}

export interface OpenCardsPanel {
  close: () => void;
  node: HTMLElement;
  /** Open a card's row with its Setup and scroll to it (the gear on a card). */
  show: (id: string) => void;
  /** The tab is showing again: read the cards again. */
  enter: () => void;
  /** Another tab opened: the "off for everyone" line goes. */
  leave: () => void;
}

/**
 * What Off does beyond hiding the card, checked against the server on 2026-12-23: [before, after]. The server's
 * routes for Deploys, Accounts, Spend, Decision model and Box health keep answering, because scripts and sessions
 * depend on them. The cost targets loop reads Azure and Fabric by itself, the box reads the vault and the uploads by
 * itself, and Compute and Databricks credit share one Databricks read. Only Git and Home security simply stop.
 */
const SCRIPTS: [string, string] = ["; scripts and chats that use it keep working", "Scripts and chats that use it keep working."];
const READS_STOP: [string, string] = [" and stops its background reads", "Its background reads have stopped."];
const OFF_DOES: Record<string, [string, string]> = {
  deploys: SCRIPTS,
  accounts: SCRIPTS,
  presets: SCRIPTS,
  decision: SCRIPTS,
  box: SCRIPTS,
  livestreams: [" and turns off the co-host's schedule page too", "The co-host's schedule page is off too."],
  shorts_related: ["; the hourly job on the box keeps running", "The hourly job on the box keeps running."],
  social: [" and pauses its drafts and comments; new uploads are still read", "Its drafts and comments wait; new uploads are still read."],
  compute: ["; Fabric is still read while cost targets run, and Databricks while Databricks credit is on", "Fabric is still read while cost targets run, and Databricks while Databricks credit is on."],
  credit: ["; Databricks is still read while Compute is on", "Databricks is still read while Compute is on."],
  vault: ["; the box still reads the vault every day", "The box still reads the vault every day."],
  azure: ["; Azure is still read for cost targets", "Azure is still read for cost targets."],
};
const offDoes = (id: string): [string, string] => OFF_DOES[id] ?? READS_STOP;

const CARD_ICONS: Record<string, () => SVGElement> = {
  deploys: rocketIcon,
  git: () => gitBranchIcon(18),
  livestreams: () => wideVideoIcon(18),
  shorts_related: () => tallVideoIcon(18),
  social: () => calendarEventIcon(18),
  box: () => serverIcon(18),
  "home-security": () => houseIcon(18),
  compute: () => boltIcon(18),
  vault: () => keyIcon(18),
  decision: () => scaleIcon(18),
  accounts: () => sharedIcon(18),
  presets: () => chartBarIcon(18),
  azure: cloudIcon,
  credit: coinIcon,
};
const AREA_ICONS: Record<DomainId, () => SVGElement> = {
  ship: () => gitBranchIcon(17),
  social: sendIcon,
  box: () => gaugeIcon(17),
  cloud: databaseIcon,
  money: coinIcon,
} satisfies Record<SharedDomainId, () => SVGElement>;
onArea((area) => {
  CARD_ICONS[area.id] = area.cardIcon;
  AREA_ICONS[area.id] = area.areaIcon;
});

/** "Both on", "All 3 on", "2 of 3 on". */
export function onWords(on: number, all: number): string {
  if (on < all) return all === 1 ? "Off" : `${on} of ${all} on`;
  return all === 1 ? "On" : all === 2 ? "Both on" : `All ${all} on`;
}

/** What Off does for this card, in one sentence. */
export function offWords(row: CardRow): string {
  const [before, after] = offDoes(row.id);
  return row.on ? `Turning it off for everyone hides the card${before}.` : `It is off for everyone. ${after}`;
}

function turnedOff(row: CardRow): string {
  const day = dayOf(row.changed_at);
  const who = row.changed_by ? ` by ${row.changed_by.split("@")[0] || row.changed_by}` : " for everyone";
  return `Turned off${who}${day ? ` on ${day}` : ""}`;
}

interface RowView {
  node: HTMLElement;
  head: HTMLButtonElement;
  toggle: HTMLButtonElement;
  setup: CardSetup;
  update: (row: CardRow, open: boolean) => void;
  /** Open the phone's Setup part too. */
  openSetup: () => void;
}

/**
 * What went wrong with a card's switch. It says something about the card, so it goes when a newer answer (its
 * request began after *from*) shows another state than *on*. *on* null: whether the card is on is not known, so any
 * newer answer ends it.
 */
interface Notice {
  words: string;
  from: number;
  on: boolean | null;
}

export function openCardsPanel(context: ExtensionContext, options: CardsPanelOptions): OpenCardsPanel {
  let openId: string | null = null;
  /** A card to scroll to once its row exists. */
  let wanted: string | null = options.focus ?? null;
  let busy = false;
  /** The card whose switch waits for the server. */
  let flipping: string | null = null;
  let closed = false;
  /** The newest read that failed, by when it began (askCards). */
  let failed: { from: number; words: string } | null = null;
  /** Up by one each time the tab is left: a switch that answers after that draws no line. */
  let visit = 0;
  /** The card the line on top is about, with what went wrong with its Undo. */
  let off: { id: string; name: string; problem?: { lead: string; rest: string } } | null = null;
  const notices = new Map<string, Notice>();
  /** The next read while a state is not known: one timer, none while another tab shows. */
  let check: ReturnType<typeof setTimeout> | null = null;
  let checks = 0;
  let away = false;
  /** The card whose switch was just pressed: its row stays where it is on the screen. */
  let pressed: string | null = null;
  const rows = new Map<string, RowView>();
  const bands = new Map<DomainId, { node: HTMLElement; count: HTMLElement; list: HTMLElement }>();

  const note = el("p", { class: "ae-cards-note", role: "status", hidden: true });
  const offText = el("span", { class: "cs-off-text", role: "status" });
  const undo = el("button", { type: "button", class: "btn cs-undo", hidden: true }, "Undo");
  const offIcon = el("span", { class: "cs-off-icon", "aria-hidden": "true" }, circleCheckIcon(18));
  const offLine = el("div", { class: "cs-off" }, offIcon, offText, undo);
  const list = el("div", { class: "cs-list" });
  const node = el("div", { class: "ae-cards-page", role: "region", "aria-label": "Services" }, offLine, note, el("p", { class: "ae-cards-intro" }, INTRO), list);
  undo.addEventListener("click", () => void undoOff());

  let git: GitSetup | null = null;

  // ── the one write at a time ────────────────────────────────────────────────

  const begin = (): boolean => {
    if (busy) return false;
    busy = true;
    draw();
    return true;
  };
  const end = (): void => {
    busy = false;
    if (!closed) draw();
  };

  // ── a row ──────────────────────────────────────────────────────────────────

  function toggleRow(id: string): void {
    const before = openId;
    openId = openId === id ? null : id;
    if (before && before !== openId) rows.get(before)?.setup.say("");
    closeOpenHint();
    draw();
    const head = rows.get(id)?.head;
    head?.focus({ preventScroll: true });
    // A row above that folded moved this one up, maybe out of sight.
    head?.scrollIntoView?.({ block: "nearest" });
    if (head) uncover(head);
  }

  function makeRow(id: string): RowView {
    const setupId = `ae-card-setup-${id}`;
    const nameNode = el("span", { class: "cs-name" });
    const doing = el("span", { class: "cs-doing", id: `ae-card-doing-${id}` });
    const tags = el("span", { class: "cs-tags", id: `ae-card-tags-${id}` });
    const head = el("button", { type: "button", class: "ae-card-row-head", "aria-controls": setupId, "aria-describedby": `${doing.id} ${tags.id}` }, nameNode);
    const toggle = el(
      "button",
      { type: "button", class: "ae-card-switch", role: "switch", "aria-describedby": tags.id },
      el("span", { class: "ae-card-switch-track", "aria-hidden": "true" }, el("span", { class: "ae-card-switch-knob" })),
    );
    const message = el("p", { class: "ae-card-error cs-row-msg", role: "alert", hidden: true });
    const about = el("p", { class: "cs-about" });
    const eye = el("button", { type: "button", class: "btn cs-eye" });
    const setupButton = el("button", { type: "button", class: "btn cs-setup-btn", "aria-expanded": "false", "aria-controls": `cs-setup-${id}` }, settingsIcon(16), "Setup");
    const hiddenNote = el("span", { class: "ae-card-field-status cs-hidden-note" });
    const offMeans = el("p", { class: "ae-card-field-status cs-offmeans" });
    if (id === "git") {
      git = createGitSetup(context, {
        say: (text) => setup.say(text ?? ""),
        refreshCards: async () => {
          const from = askCards();
          setCards(await fetchCards(context), from);
        },
      });
    }
    const setup: CardSetup = createCardSetup(context, id, { begin, end, onEdit: () => draw(), extra: id === "git" ? git!.node : undefined });
    setup.node.id = `cs-setup-${id}`;
    // At the end of a long card on a phone the row it belongs to is far above (cardsPanel.css shows it only there).
    const closeButton = el("button", { type: "button", class: "btn btn-quiet cs-close" }, "Close");
    const panel = el(
      "div",
      { class: "ae-card-setup", id: setupId, role: "group", hidden: true },
      about,
      el("div", { class: "cs-acts" }, eye, setupButton, hiddenNote),
      offMeans,
      setup.node,
      closeButton,
    );
    const icon = el("span", { class: "cs-icon", "aria-hidden": "true" }, (CARD_ICONS[id] ?? (() => settingsIcon(18)))());
    const line = el("div", { class: "cs-line" }, icon, head, doing, tags, toggle, el("span", { class: "cs-chev", "aria-hidden": "true" }, chevronDownIcon(16)));
    const article = el("article", { class: "cs-row", "data-card": id }, line, message, panel);

    const now = (): CardRow | undefined => getCards()?.cards.find((row) => row.id === id);
    head.addEventListener("click", () => toggleRow(id));
    closeButton.addEventListener("click", () => toggleRow(id));
    toggle.addEventListener("click", () => {
      // Safari does not focus a pressed button; the focus belongs here while the change runs.
      if (document.activeElement !== toggle) toggle.focus({ preventScroll: true });
      const row = now();
      if (row) void flip(id, !row.on);
    });
    eye.addEventListener("click", () => setCardHidden(context, id, !cardHidden(id)));
    const openSetup = (open = true): void => {
      panel.toggleAttribute("data-setup-open", open);
      setupButton.setAttribute("aria-expanded", String(open));
    };
    setupButton.addEventListener("click", () => openSetup(!panel.hasAttribute("data-setup-open")));
    // On a phone Setup sits behind its button; a window made narrower must not hide the field a person is in.
    setup.node.addEventListener("focusin", () => openSetup());

    let wasHidden: boolean | null = null;
    let wasOpen = false;
    const update = (row: CardRow, open: boolean): void => {
      const frozen = !getCards()?.state_ok;
      const hiddenNow = cardHidden(id);
      const needs = row.on && options.notSetUp?.(id) === true;
      const unknown = notKnown(id);
      const said = unknown ? "Not known whether it is on or off" : !row.on ? turnedOff(row) : needs ? missingWords(row) : options.doing ? options.doing(id) || "Not read yet" : row.description;
      setText(nameNode, row.name);
      setText(doing, said);
      article.toggleAttribute("data-open", open);
      article.toggleAttribute("data-off", !row.on && !unknown);
      head.setAttribute("aria-expanded", String(open));
      // The row's button lies over the words, so their tooltip is the button's (they can be cut on a narrow page).
      const who = !row.on && !unknown && row.changed_by ? `${said} (${row.changed_by})` : said;
      if (head.title !== who) head.title = who;

      article.toggleAttribute("data-unknown", unknown);
      const problem = notices.get(id)?.words ?? "";
      setText(message, problem);
      message.hidden = !problem;

      const wantedTags = [
        unknown ? ["unknown", "Not known"] : null,
        needs ? ["setup", "Needs setup"] : null,
        hiddenNow ? ["hidden", "Hidden for you"] : null,
        setup.unsaved() ? ["unsaved", `${setup.unsaved()} not saved`] : null,
      ].filter((tag): tag is [string, string] => tag !== null);
      const sig = JSON.stringify(wantedTags);
      if (tags.dataset.sig !== sig) {
        tags.dataset.sig = sig;
        tags.replaceChildren(...wantedTags.map(([key, text]) => el("span", { class: "ae-card-chip", "data-chip": key }, text)));
        article.toggleAttribute("data-tagged", wantedTags.length > 0);
      }

      toggle.setAttribute("aria-checked", String(row.on));
      // A switch has no third state for a screen reader, so its name says it.
      toggle.setAttribute("aria-label", `${row.name} for everyone${unknown ? ", not known whether on or off" : ""}`);
      const why = frozen
        ? "The saved card state cannot be read, so switching is paused until the server's file is fixed"
        : unknown
          ? `Not known whether ${row.name} is on or off. The page checks again by itself`
          : `Turn ${row.name} ${row.on ? "off" : "on"} for everyone on this server`;
      if (toggle.title !== why) toggle.title = why;
      const had = document.activeElement === toggle;
      toggle.disabled = frozen;
      if (frozen && had) head.focus({ preventScroll: true });
      // Not "disabled" while a change runs: that would drop the focus. flip() ignores the press.
      if (busy) toggle.setAttribute("aria-disabled", "true");
      else toggle.removeAttribute("aria-disabled");
      if (flipping === id) toggle.setAttribute("aria-busy", "true");
      else toggle.removeAttribute("aria-busy");

      panel.hidden = !open;
      panel.setAttribute("aria-label", `More about ${row.name}`);
      closeButton.setAttribute("aria-label", `Close ${row.name}`);
      setText(about, row.description);
      if (wasHidden !== hiddenNow) {
        wasHidden = hiddenNow;
        eye.replaceChildren(eyeIcon(16), hiddenNow ? "Show it to me again" : "Hide for me only");
        eye.title = hiddenNow ? "Put the card back on your own page" : "Take the card off your own page; its items stay in Needs you";
      }
      eye.setAttribute("aria-label", hiddenNow ? `Show it to me again: ${row.name}` : `Hide for me only: ${row.name}`);
      setupButton.setAttribute("aria-label", `Setup: ${row.name}`);
      setText(hiddenNote, !hiddenNow ? "" : unknown ? "Hidden for you." : row.on ? "Hidden for you only. Everyone else still sees it." : "Hidden for you. It is off for everyone too.");
      setText(offMeans, unknown ? "It is not known yet whether it is on or off for everyone." : offWords(row));
      if (id === "git") {
        git!.update(row, frozen);
        // On opening only: a failed read is tried again when the row opens or on Refresh, not at every redraw.
        if (open && !wasOpen) git!.load();
      }
      wasOpen = open;
      setup.update(row, { frozen, notSetUp: options.notSetUp?.(id) === true });
    };
    return { node: article, head, toggle, setup, update, openSetup };
  }

  // ── the page ───────────────────────────────────────────────────────────────

  function band(id: DomainId, label: string): { node: HTMLElement; count: HTMLElement; list: HTMLElement } {
    const held = bands.get(id);
    if (held) return held;
    const count = el("span", { class: "band-st cs-count" });
    const rowsNode = el("div", { class: "cs-rows" });
    const made = {
      count,
      list: rowsNode,
      node: el(
        "section",
        { class: "band cs-band", "data-area": id, "aria-labelledby": `cs-area-${id}` },
        el(
          "header",
          { class: "admin-card-top" },
          el("h3", { class: "admin-card-h", id: `cs-area-${id}` }, el("span", { class: "admin-badge", "aria-hidden": "true" }, AREA_ICONS[id]()), label),
          count,
        ),
        rowsNode,
      ),
    };
    bands.set(id, made);
    return made;
  }

  function drawNote(): void {
    const answer = getCards();
    const at = cardsAt();
    if (failed && failed.from < goodCards()) failed = null;
    const parts = [
      failed && answer ? `Could not refresh the cards: ${failed.words} The list shows what was saved at ${timeWords(at)}.` : "",
      answer && !answer.state_ok ? FROZEN : "",
    ].filter(Boolean);
    setText(note, parts.join(" "));
    note.hidden = !parts.length;
    // Old or unreadable: the switches keep their place but lose the green (cardsPanel.css).
    node.toggleAttribute("data-stale", parts.length > 0);
  }

  /** Drop what a newer answer has made untrue. */
  function settle(): void {
    for (const [id, notice] of notices) {
      if (goodCards() <= notice.from || (notice.on !== null && notice.on === stateOf(id))) continue;
      notices.delete(id);
      if (notice.on === null && off?.id === id) off.problem = undefined;
    }
    // While Undo runs its own answer decides. The line is gone with its button: the switch shows the same thing.
    if (!off || busy || stateOf(off.id) !== true) return;
    const { id } = off;
    off = null;
    if (document.activeElement === undo) rows.get(id)?.toggle.focus({ preventScroll: true });
  }

  function drawOff(): void {
    offLine.toggleAttribute("data-on", off !== null);
    undo.hidden = off === null;
    if (!off) {
      setText(offText, "");
      return;
    }
    // A check mark only for what worked: an Undo that failed, or is not known, gets the warning sign.
    const failedUndo = off.problem !== undefined;
    if (offLine.hasAttribute("data-problem") !== failedUndo) {
      offLine.toggleAttribute("data-problem", failedUndo);
      offIcon.replaceChildren(failedUndo ? alertTriangleIcon() : circleCheckIcon(18));
    }
    const { lead, rest } = off.problem ?? { lead: `${off.name} is off for everyone.`, rest: offDoes(off.id)[1] };
    if (offText.textContent !== `${lead} ${rest}`.trim()) offText.replaceChildren(el("b", {}, lead), ...(rest ? [` ${rest}`] : []));
    undo.title = `Turn ${off.name} on again for everyone`;
    undo.setAttribute("aria-label", `Undo: turn ${off.name} on again`);
    if (busy) undo.setAttribute("aria-disabled", "true");
    else undo.removeAttribute("aria-disabled");
  }

  /** Bring *node* out from under the line on top, which stays in sight while the page scrolls. */
  function uncover(item: HTMLElement): void {
    if (!off || offLine.contains(item)) return;
    const at = (item.closest<HTMLElement>(".cs-line") ?? item).getBoundingClientRect();
    const covered = offLine.getBoundingClientRect().bottom - at.top;
    // Only what lies under it: what is out of sight above is the browser's to bring in.
    if (covered > 0 && at.bottom >= 0) window.scrollBy(0, -(covered + 6));
  }

  /**
   * Before a redraw: remember where what the reader looks at stands. The function it returns scrolls the page by as
   * much as that moved. It is the row that was pressed, else the control with the focus, else the first line in sight,
   * so what comes, goes or wraps above it does not shift it. At its very top the page stays there and new lines come
   * in on top (only a pressed row is held there too), and a tab that is being left leaves the scroll alone.
   */
  function hold(): () => void {
    const nothing = (): void => {};
    if (away || (!pressed && window.scrollY < 1)) return nothing;
    const box = (item: Element): DOMRect => item.getBoundingClientRect();
    const inSight = (item: Element | null | undefined): boolean => !!item && box(item).height > 0 && box(item).bottom > 0 && box(item).top < window.innerHeight;
    const row = pressed ? rows.get(pressed)?.node : null;
    // The line on top covers what is under it.
    const edge = Math.max(0, box(offLine).bottom);
    const active = list.contains(document.activeElement) ? document.activeElement : null;
    const focused = active && box(active).bottom > edge ? active : null;
    const lines = ".cs-line, .cs-row[data-open] :is(.cs-about, .cs-acts, .cs-offmeans, .ae-card-field, .cs-srv)";
    const mark = [row, focused].find(inSight) ?? [...list.querySelectorAll(lines)].find((item) => box(item).top >= edge && inSight(item)) ?? list;
    // A redraw can replace or hide the line itself; then its row counts.
    const marks = [mark, mark.closest(".cs-row") ?? list].map((item) => ({ item, before: box(item).top }));
    return () => {
      const held = marks.find(({ item }) => item.isConnected && box(item).height > 0);
      const moved = held ? box(held.item).top - held.before : 0;
      if (Math.abs(moved) >= 1) window.scrollBy(0, moved);
    };
  }

  /** Draw what changed, with what the reader looks at in its place on the screen (hold). */
  function draw(): void {
    if (closed) return;
    const settleScroll = hold();
    drawAll();
    settleScroll();
    if (pressed && rows.has(pressed)) uncover(rows.get(pressed)!.head);
    watch();
    if (!wanted || !rows.has(wanted)) return;
    const view = rows.get(wanted)!;
    openId = wanted;
    wanted = null;
    view.openSetup();
    draw();
    view.head.focus({ preventScroll: true });
    view.head.scrollIntoView?.({ block: "center" });
  }

  function drawAll(): void {
    const answer = getCards();
    settle();
    drawNote();
    drawOff();
    if (!answer) return;
    const shown: Node[] = [];
    for (const domain of DOMAINS) {
      const here = domain.cards
        .map((id) => answer.cards.find((row) => row.id === id))
        .filter((row): row is CardRow => row !== undefined);
      if (!here.length) continue;
      const area = band(domain.id, domain.label);
      const unknown = here.filter((row) => notKnown(row.id)).length;
      const on = here.filter((row) => row.on && !notKnown(row.id)).length;
      setText(area.count, unknown ? `${on} of ${here.length} on, ${unknown} not known` : onWords(on, here.length));
      syncChildren(
        area.list,
        here.map((row) => {
          let view = rows.get(row.id);
          if (!view) rows.set(row.id, (view = makeRow(row.id)));
          view.update(row, openId === row.id);
          return view.node;
        }),
      );
      shown.push(area.node);
    }
    syncChildren(list, shown);
  }

  // ── not known ──────────────────────────────────────────────────────────────

  /** Whether neither a switch nor a read since has said if the card is on. */
  function notKnown(id: string): boolean {
    const notice = notices.get(id);
    return notice?.on === null && goodCards() <= notice.from;
  }

  const unknownWords = (id: string, why = ""): string =>
    `It is not known whether ${nameOf(id)} is on or off now${why ? `: ${why.replace(/[.\s]+$/, "")}` : ""}. The page checks again by itself.`;

  function stopChecks(): void {
    if (check !== null) clearTimeout(check);
    check = null;
    checks = 0;
  }

  /** Read again by itself while a switch or a Save is not known, until a read says it, the tab is left or the page closes. */
  function watch(): void {
    const open = [...notices.keys()].some(notKnown) || [...rows.values()].some((view) => view.setup.waiting());
    if (closed || away || !open) {
      stopChecks();
      return;
    }
    if (check !== null) return;
    const wait = CHECK_AFTER_MS[Math.min(checks, CHECK_AFTER_MS.length - 1)];
    checks += 1;
    const timer = setTimeout(() => {
      // A window in the background does not read; the next check does.
      void (document.visibilityState === "visible" ? read() : Promise.resolve()).then(() => {
        if (check !== timer) return;
        check = null;
        watch();
      });
    }, wait);
    check = timer;
  }

  // ── the switch ─────────────────────────────────────────────────────────────

  /**
   * Turn a card on or off with the revision held now. "done" when the server holds what was asked, "changed" on a
   * 409 (the list shows what is saved now), "unknown" when neither the switch nor the check after it was answered,
   * else the words for what went wrong ("failed" is a refusal, or the check after it says the old state).
   */
  async function send(id: string, on: boolean): Promise<{ state: "done" | "changed" } | { state: "failed" | "unknown"; words: string }> {
    const answer = getCards();
    if (!answer) return { state: "failed", words: "The cards were not read yet." };
    const from = askCards();
    try {
      setCards(await withTimeout(setCardState(context, { id, on, revision: answer.revision })), from);
      return { state: "done" };
    } catch (error) {
      const current = conflictAnswer(error);
      if (current) {
        setCards(current, from);
        return { state: "changed" };
      }
      if (saidNo(error)) return { state: "failed", words: describeError(error) };
      // No clear answer: the change may have landed, so ask what the server holds.
      const again = askCards();
      try {
        setCards(await withTimeout(fetchCards(context)), again);
      } catch {
        return { state: "unknown", words: unknownWords(id, describeError(error)) };
      }
      return stateOf(id) === on ? { state: "done" } : { state: "failed", words: `${describeError(error)} ${nameOf(id)} is still ${on ? "off" : "on"}.` };
    }
  }
  const rowOf = (id: string): CardRow | undefined => getCards()?.cards.find((row) => row.id === id);
  const warn = (id: string, words: string, on: boolean | null): void => {
    // The pauses start again with each new "not known".
    if (on === null) stopChecks();
    notices.set(id, { words, from: askCards(), on });
  };
  const stateOf = (id: string): boolean | undefined => rowOf(id)?.on;
  const nameOf = (id: string): string => rowOf(id)?.name ?? id;

  async function flip(id: string, on: boolean): Promise<void> {
    if (busy || closed || !getCards()?.state_ok) return;
    const at = visit;
    off = null;
    // A state that is not known stays so until it is read, whatever else is pressed.
    for (const [key, notice] of notices) if (notice.on !== null) notices.delete(key);
    flipping = pressed = id;
    begin();
    const result = await send(id, on);
    flipping = null;
    if (closed) return;
    const now = stateOf(id) === true;
    if (result.state === "unknown") warn(id, result.words, null);
    // Refused, and nothing was read since: still not known.
    else if (result.state === "failed" && notKnown(id)) notices.get(id)!.words = `${result.words} ${unknownWords(id)}`;
    // Left meanwhile (at !== visit): the switch alone shows how it ended.
    else if (at === visit && result.state === "changed") warn(id, `This changed elsewhere, so nothing was switched. ${nameOf(id)} is ${now ? "on" : "off"}; the list shows what is saved now.`, now);
    else if (at === visit && result.state === "failed") warn(id, result.words, now);
    else if (at === visit && now !== on) warn(id, `This changed elsewhere meanwhile: ${nameOf(id)} is ${now ? "on" : "off"}.`, now);
    else if (at === visit && !on) off = { id, name: nameOf(id) };
    end();
    pressed = null;
  }

  async function undoOff(): Promise<void> {
    if (busy || !off || !getCards()?.state_ok) return;
    const { id, name } = off;
    const at = visit;
    if (!notKnown(id)) notices.delete(id);
    flipping = id;
    begin();
    const result = await send(id, true);
    flipping = null;
    if (closed) return;
    // Said once: on the line while it is there, else in the row. The switch shows "Not known" either way.
    if (result.state === "unknown") warn(id, at === visit && off ? "" : result.words, null);
    // The line went with its tab: what this one did shows in the row.
    if (at === visit && off) {
      const on = stateOf(id) === true;
      if (result.state === "unknown") off.problem = { lead: result.words, rest: "" };
      else if (result.state === "failed" && notKnown(id)) off.problem = { lead: unknownWords(id), rest: result.words };
      else if (result.state === "failed") off.problem = { lead: `${name} was not turned on again.`, rest: result.words };
      else if (result.state === "changed" && on) warn(id, `This changed elsewhere: ${name} is on already. The list shows what is saved now.`, true);
      else if (!on) off.problem = { lead: `${name} is still off.`, rest: "The cards changed elsewhere, and the list shows what is saved now. Undo tries again." };
    }
    // A card that is on takes the line away, and the focus from Undo to its switch (settle).
    end();
  }

  // ── reading ────────────────────────────────────────────────────────────────

  async function read(): Promise<void> {
    const from = askCards();
    if (openId === "git") git?.load();
    try {
      const answer = await withTimeout(fetchCards(context));
      if (closed) return;
      setCards(answer, from);
      draw();
      // A card this server does not have is not waited for.
      wanted = null;
    } catch (error) {
      if (closed) return;
      const words = describeError(error);
      // The newest failure is the one that counts; drawNote drops it when a newer request was answered.
      if (from > (failed?.from ?? 0)) failed = { from, words: /[.!?]$/.test(words) ? words : `${words}.` };
      if (getCards()) draw();
      else
        list.replaceChildren(
          el(
            "p",
            { class: "ae-cards-note", role: "alert" },
            isAdminOnly(error) ? "Only an OmniGent admin can open the card settings." : `Could not read the cards: ${words}`,
          ),
        );
    }
  }

  const onKey = (event: KeyboardEvent): void => {
    if (event.key !== "Escape" || event.defaultPrevented || !openId || node.closest("[hidden]")) return;
    // An open tip or dialog takes this Escape first.
    if (hasOpenHint() || document.querySelector(".ae-dialog")) return;
    if (event.target !== document.body && !node.contains(event.target as Node)) return;
    event.preventDefault();
    toggleRow(openId);
  };

  function close(): void {
    if (closed) return;
    closed = true;
    stopChecks();
    git?.dispose();
    closeOpenHint();
    document.removeEventListener("keydown", onKey);
    document.removeEventListener("keydown", onInput, true);
    document.removeEventListener("pointerdown", onInput, true);
    for (const stop of stops) stop();
    node.remove();
  }

  // Whether the last input was a key. ":focus-visible" alone does not tell: it matches a text box that was clicked too.
  let byKey = true;
  const onInput = (event: Event): void => void (byKey = event.type === "keydown");

  options.into.replaceChildren(node);
  document.addEventListener("keydown", onKey);
  document.addEventListener("keydown", onInput, true);
  document.addEventListener("pointerdown", onInput, true);
  // Keys only: moving the page under a mouse between its press and its release would lose the click.
  node.addEventListener("focusin", (event) => {
    const item = event.target as HTMLElement;
    if (off && byKey && item.matches(":focus-visible")) setTimeout(() => (document.activeElement === item && !closed ? uncover(item) : undefined), 0);
  });
  const stops = [onCardState(draw), onTiles(draw)];
  registerRefresh("cards", () => (closed ? undefined : read()));
  if (getCards()) draw();
  else list.append(el("p", { class: "ae-card-field-status" }, "Reading the cards..."));
  void read();

  return {
    close,
    node,
    show: (id) => {
      wanted = id;
      draw();
    },
    enter: () => {
      away = false;
      void read();
      watch();
    },
    leave: () => {
      away = true;
      visit += 1;
      off = null;
      // What went wrong with a press is over with the visit; a state that is not known stays so until it is read.
      for (const [id, notice] of notices) if (notice.on !== null) notices.delete(id);
      for (const view of rows.values()) view.setup.leave();
      draw();
    },
  };
}
