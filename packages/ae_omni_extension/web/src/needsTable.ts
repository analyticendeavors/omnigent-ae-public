// The Admin Center's Needs you table (2026-11-14, concept D2; replaces the tree attention.ts drew).
//
// Why: the tree gave every source its own box and every kind its own fold, so a busy page was a
// stack of small panels. One table groups the same items by area, then source, then rows, with
// the columns What, Checked and Action, and a row opens in place under itself. This file
// only draws; attention.ts still loads, counts and acts (Review, Fix, Merge, Dismiss, Clean up and
// their dialogs), and the rows' buttons are the ones it builds. needsModel.ts holds the grouping
// and the words, so a test can read them without a page.
//
// The group rows are disclosure buttons (aria-expanded, aria-controls), not a listbox. On first
// sight only paths that hold an urgent item are open; a closed area row lists its sources with
// counts and a closed source row names its first item "and N more". At most three rows show under
// an open source, then "Show N more". The open or closed state is remembered per person with
// fold.ts, as before, and a line that gains an urgent item it has not shown before opens again.
//
// An opened row stays the header. Its own action button gives way to a Close control, and under
// it one panel holds: the evidence line, the item's facts in one row of equal boxes, one row of
// actions (the primary first, Dismiss at the far right) and one hint line. The panel is built as
// a main column so phase 2 can add a history box beside it without moving anything.

import { notCounted, notForYou, type AttentionItem, type AttentionOverview, type AttentionSource } from "./api";
import {
  REREADING_WORDS,
  type Block,
  type Panel,
  type TableHooks,
  comesBackOn,
  countsText,
  draw as redrawPanel,
  emptyText,
  isPhone,
  fixWord,
  mergeFacts,
  openLotPage,
  part,
  readCardOf,
  markNewUrgent,
  reviewAllNode,
  reviewEverything,
  reviewGroups,
  reviewable,
  rowNode,
  slug,
  toolButton,
  trackRowOrder,
  workingOf,
} from "./attention";
import { type ReviewSplit, reviewSplit } from "./needsReviewSplit";
import { attentionView } from "./attentionView";
import { getFilterRepo, setFilter, SOURCE_NAMES, uncounted } from "./attentionStore";
import { getGit, itemsByRepo } from "./gitStore";
import { mergingNode } from "./prs";
import { cardGone, getCards } from "./cardState";
import { button, el, notice, replaceChildren } from "./dom";
import { describeError } from "./api";
import { rememberedFold, saveFold } from "./fold";
import { checkIcon, chevronIcon, chevronsDownIcon, chevronsUpIcon, closeIcon, externalLinkIcon, layoutGridIcon, listCheckIcon } from "./icons";
import { calendarEventIcon, circleDashedIcon, coinIcon, databaseIcon, gaugeIcon, gitBranchIcon, issueIcon, keyIcon, lockIcon, serverIcon, sharedIcon, shieldCheckIcon, socialIcon, tallVideoIcon, usersIcon, youtubeIcon } from "./icons";
import {
  type AreaGroup,
  type Fact,
  AREA_OF,
  agoText,
  areaCounts,
  areaCut,
  sourceCut,
  areaFoldId,
  areaPreview,
  buildAreas,
  assignColumns,
  placeLines,
  columnCount,
  defaultOpenIds,
  evidenceText,
  factsOf,
  hasSeveralKinds,
  communityKind,
  copyOldest,
  groupUrgent,
  kindName,
  kindSections,
  rowsShown,
  type UrgentSource,
  URGENT_ROWS,
  urgentFoldId,
  urgentShown,
  urgentSummary,
  sourcePreview,
  sourceCounts,
  sourceList,
  sourcesOfArea,
  unknownLines,
  unreadSources,
} from "./needsModel";
import { createBulkBar, groupPickBox, pickBox, syncPicks } from "./needsBulk";
import { closedCopyButton, dbxRow, markStale, skipButton, socialRow } from "./needsPost";
import { ageText, historyBox, showComments, showPost, snoozeBlock, snoozeDropdown, snoozeMenu, socialPicture } from "./needsMore";
import { barCount, dismissedBar, snoozedBar } from "./footBars";
import { homeTz, pruneSnoozeDrafts } from "./snoozeMenu";
import { assignBlock, assignedElsewhere, assignedOnly, assignedSegment, assignedToMe, assigneeChip, saveAssignedOnly } from "./needsAssign";
import { keepOnly } from "./needsSelect";
import { issueActButton, issueChip, issueOpenButton, markAllButton, quietBar, quietShown } from "./needsIssues";
import { shortsReviewButton } from "./needsShorts";
import { blogReviewButton } from "./needsVideos";
import { studioCopyButton, studioPreview } from "./needsStudio";
import { openOrShow } from "./openLink";
import { readerFor, resultSlot, setReaderTail, sweepReaders } from "./issueReader";
import { createRowMessages, sayInRow, type RowMessage, type RowMessages } from "./rowMessages";
import { type CardGroup, cardGroups, drawsCards, emptyWords, HEADING_ROWS, keyOf, metaOf, statusOf, titleOf, worstFirst } from "./needsCards";
import { calmCard, fitCard, kindIcon, undressCard, unfitCard } from "./needsCardNodes";
import { DOMAINS, type DomainId } from "./tiles";
import type { SharedSource } from "./api";
import { onArea } from "./areas";

/** An item with the kind to name before its title, set when its source has several kinds. */
type TableItem = AttentionItem & { kindPrefix?: string };

/** A row's kind words. A community row (2026-12-10) names itself ("New issue", "No reply for 9 days") on every tab. */
const rowKind = (item: AttentionItem): string => (item.source === "community" ? communityKind(item) : kindName(item));

/** Where a row is drawn: the list under its line, or the Overview's urgent block (2026-12-09). */
type RowPlace = "list" | "urgent";

/** Each source's icon on its heading in the grouped Urgent now (2026-12-10), the same icons its card uses. */
const URGENT_ICONS: Record<AttentionSource, () => SVGElement> = {
  git: () => gitBranchIcon(15),
  "git-mine": () => gitBranchIcon(15),
  box: () => gaugeIcon(),
  host: serverIcon,
  home: () => shieldCheckIcon(),
  secrets: keyIcon,
  cost: coinIcon,
  databricks: databaseIcon,
  vault: () => lockIcon(),
  accounts: sharedIcon,
  family: usersIcon,
  social: calendarEventIcon,
  // 2026-12-11: the livestream schedule card's own icon (Social tab plan PR 4).
  streams: () => youtubeIcon(),
  studio: () => youtubeIcon(),
  shorts: () => tallVideoIcon(),
  videos: () => socialIcon("videos", 16),
  issues: () => issueIcon(),
  community: circleDashedIcon,
} satisfies Record<SharedSource, () => SVGElement>;
onArea((area) => {
  URGENT_ICONS[area.id] = area.icon;
});

/** The urgent block's prefix on its rows' focus keys and panel ids: the same item also has a row in the list. */
const URGENT_PREFIX = "u:";

/** Give every focus key under *root* the urgent block's prefix (once), so a redraw hands the focus back to this copy of the row. */
function prefixFocus(root: HTMLElement | null): void {
  if (!root) return;
  for (const node of root.querySelectorAll<HTMLElement>("[data-focus]")) {
    const key = node.dataset.focus ?? "";
    if (!key.startsWith(URGENT_PREFIX)) node.dataset.focus = `${URGENT_PREFIX}${key}`;
  }
}

export type NeedsPlace = "needs" | "reports" | "snoozed" | "dismissed";
export const PLACE_NAMES: Record<NeedsPlace, string> = { needs: "Needs you", reports: "Reports", snoozed: "Snoozed", dismissed: "Dismissed" };
const NONE_IN: Record<NeedsPlace, string> = { needs: "", reports: "No reports.", snoozed: "Nothing is snoozed.", dismissed: "Nothing is dismissed." };

export interface NeedsTableOptions {
  /** Open an area's tab (the quiet link at the end of an area row). */
  openTab: (area: DomainId) => void;
  /** True when *area* has a tab of its own (a box admin's page, or a server with four cards or fewer, has none). */
  hasTab: (area: DomainId) => boolean;
  /** Open the card that owns a source (the opened row's "Open card"). */
  openCard: (card: string, area: DomainId, url?: string) => void;
  /** Open *item* on the Social tab; false when the page has no such tab. */
  openSocial?: (item: AttentionItem) => boolean;
  /** The table container's width in px (tests give one; the page measures the element). */
  measure?: (host: HTMLElement) => number;
}

export interface NeedsTable {
  hooks: TableHooks;
  /**
   * The Ship tab's place (2026-12-22, ship/tab.ts): the list alone ("needs"), or one of what the other tabs keep as
   * bars under it, whole. It holds on the Ship tab only; null (the start) draws the bars there too.
   */
  setPlace: (place: NeedsPlace | null) => void;
  /** Limit the table to one area (an area tab), or null for all of them. */
  setArea: (area: DomainId | null) => void;
  /** Draw again (the tabs changed, so the area rows' links to them did too). */
  redraw: () => void;
  /** Close the phone's opened item, a sheet over the whole page, before the page goes somewhere else. */
  closeSheet: () => void;
  /** Remove what the table put outside its own element (the phone's sheet). */
  dispose: () => void;
  /**
   * On an area tab: open *source*'s line and close the area's other lines, scroll the line into view and focus it
   * (the Overview board's rows, 2026-12-11). On a card tab: focus the item *id* (the board's cells, 2026-12-23), or the
   * source's first item when none is asked for or it has left. Call it after the tab shows; false when not drawn here.
   */
  openSource: (source: AttentionSource, id?: string) => boolean;
  /** The master Review all as the list's last draw built it (null when the list shows none): the board's button. */
  reviewAll: () => MasterReview | null;
  /** Call *listener* after every draw of the list; returns the function that stops it. */
  onDraw: (listener: () => void) => () => void;
}

/** The master Review all (2026-12-11): what the list's toolbar button does, for the Overview board to offer as well. */
export interface MasterReview {
  total: number;
  /** The button's title: how many chats it opens and what they do. */
  title: string;
  /** Start the reviews; a result or failure note goes into *host* when it is not inside the list. */
  run: (opener: HTMLElement, host: HTMLElement) => Promise<void>;
}

// ── small parts ─────────────────────────────────────────────────────────────

let tableSeq = 0;

const clock = (iso: string): string => {
  const at = Date.parse(iso);
  return Number.isNaN(at) ? "" : new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
};

/** Give a control the mark a redraw uses to hand the focus back to it. */
function marked<T extends HTMLElement>(node: T, mark: string): T {
  node.setAttribute("data-focus", mark);
  return node;
}

/** The small dot on a closed line's head: an urgent item arrived since the person last opened it. An overlay, so it never moves the line. */
function newMarker(): HTMLElement {
  return el("span", { class: "nt-new", role: "img", "aria-label": "new urgent item", title: "New urgent item since you last opened this" });
}

/** A line's count pills. *hideUrgent* (the Overview's lines, 2026-12-09) drops the urgent pill from sight, as the
 * urgent block above the lines names every urgent item; the accessible name still counts it. */
function pills(urgent: number, review: number, working: number, hideUrgent = false): HTMLElement {
  return el(
    "span",
    { class: "nt-pills", "aria-label": countsText(urgent, review, working) || "Nothing counted", role: "img" },
    urgent && !hideUrgent ? el("span", { class: "nt-pill nt-pill-urgent" }, `${urgent} urgent`) : null,
    review ? el("span", { class: "nt-pill nt-pill-review" }, `${review} to review`) : null,
    working ? el("span", { class: "nt-pill nt-pill-chat" }, `${working} with a chat`) : null,
  );
}

/** A source's counts by the page's one rule (the server's by_source), the rows' own when it has none. */
function sourcePills(block: Pick<Block, "source" | "urgent" | "review" | "working">): [number, number, number] {
  const counts = sourceCounts(block.source);
  return counts ? [counts.urgent, counts.review, block.working] : [block.urgent, block.review, block.working];
}

/** An area's counts by the page's one rule (the server's by_area), the rows' own when it has none. */
function areaPills(area: Pick<AreaGroup, "id" | "urgent" | "review" | "working">): [number, number, number] {
  const counts = areaCounts(area.id);
  return counts ? [counts.urgent, counts.review, area.working] : [area.urgent, area.review, area.working];
}

const PRIMARY_ORDER = [":draft", ":merge", ":update", ":cleanup", ":fix", ":review"];
const LABELS: Record<string, string> = {
  draft: "Draft reply",
  merge: "Merge",
  update: "Update",
  fix: "Fix",
  review: "Review",
  dismiss: "Dismiss",
  skip: "Skip post",
  take: "Take it on",
};

function cardOf(source: AttentionSource): string | null {
  const id = getCards()?.cards.find((card) => card.sources.includes(source))?.id ?? null;
  // Secrets is a band of its own inside the box card (cardNav.ts).
  return id === "box" && source === "secrets" ? "secrets" : id;
}

/**
 * Where a card of the box is put right (2026-12-23): Renew opens the key's service on the Secrets band, Look goes to
 * the Box health band. Null for every other item, and when the box card is off or hidden for this viewer.
 */
function boxPlace(item: AttentionItem): { word: string; focus: string; name: string; title: string; card: string } | null {
  if (cardGone("box")) return null;
  const key = keyOf(item);
  if (key) return { word: "Renew", focus: `${item.id}:renew`, name: `Renew ${key}: ${item.title}`, title: "Show this key on the Box tab, with its Rotate page", card: `secrets:${key}` };
  if (item.kind === "host-failed") return { word: "Look", focus: `${item.id}:look`, name: `Look at Box health: ${item.title}`, title: "Show the Box health band", card: "box" };
  return null;
}

/** A row whose opened panel reads its GitHub issue (issueReader.ts, 2026-12-11). */
const readsIssue = (item: AttentionItem): boolean =>
  (item.source === "community" || item.source === "issues") && item.url.startsWith("https://github.com/");

/**
 * The one grey line an issue row keeps of its facts (2026-12-11 mockups): when it comes back, how long a dismiss
 * lasts, and when it was first seen.
 */
function aboutLine(item: AttentionItem): HTMLElement | null {
  const sentence = (text: string): string => (/[.?!]$/.test(text.trim()) ? text.trim() : `${text.trim()}.`);
  const seen = item.first_seen ? Date.parse(item.first_seen) : Number.NaN;
  const days = item.expires_days;
  const words = [
    item.dismissible && item.back_if ? sentence(`Comes back if ${item.back_if}`) : "",
    item.dismissible && days > 0 ? `Dismiss hides it for ${days} ${days === 1 ? "day" : "days"} (to ${comesBackOn(days)}).` : "",
    item.back ? sentence(`Came back: ${item.back}`) : "",
    Number.isNaN(seen) ? "" : `First seen ${new Date(seen).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" })}.`,
  ].filter(Boolean);
  return words.length ? el("p", { class: "ir-about" }, words.join(" ")) : null;
}

// ── the table ───────────────────────────────────────────────────────────────

export function createNeedsTable(options: NeedsTableOptions): NeedsTable {
  let scope: DomainId | null = null;
  let place: NeedsPlace | null = null;
  let current: Panel | null = null;
  // Sources whose every row the last draw's "Assigned to me" filter hid (openSource points at the switch for them).
  let hiddenByMine = new Set<AttentionSource>();
  // The source filter of the last draw (openSource points at its Show all when it hides the source).
  let lastFilter: AttentionSource | null = null;
  let lastData: AttentionOverview | null = null;

  // The phone's opened item (2026-11-15): a fixed sheet on document.body, outside the page's container
  // (a container is the containing block of a fixed descendant) and not a modal <dialog>, which would
  // make the rest of the page inert and leave the confirmations attention.ts opens (Dismiss, Fix, Review,
  // "no free slot") unreachable behind it. Its z-index sits below those dialogs and the toasts. One node
  // lives while the same row stays open; a redraw updates its content in place.
  interface SheetSpec {
    id: string;
    tone: string;
    title: string;
    close: HTMLElement;
    main: HTMLElement;
    /** The row's text, where attention.ts flashes its messages (null when the row has none). */
    rowText: HTMLElement | null;
    /** Which copy of the row opened it (the list's, or the urgent block's). */
    place: RowPlace;
  }
  interface SheetLive {
    id: string;
    place: RowPlace;
    node: HTMLElement;
    msg: HTMLElement;
    title: HTMLElement;
    scroller: HTMLElement;
  }
  let rowObserver: MutationObserver | null = null;
  let pending: SheetSpec | null = null;
  let sheet: SheetLive | null = null;
  let drawing = false;
  // The Overview's columns (2026-11-15): the width the page last drew for, and what watches it.
  let drawnCols = 1;
  /** Lines closed with an urgent item not seen open yet (set each draw). */
  let newMarks = new Set<string>();
  let widthWatch: ResizeObserver | null = null;
  // The list's Review all with its menu; a redraw replaces it and reopens a menu that was open.
  let reviewMenu: ReviewSplit | null = null;
  // An area tab's source lines (2026-12-11): every line starts closed on each page load, whatever was saved before, and
  // what the viewer opens or closes lasts for the visit (redraws, the re-read, tab switches), never past a reload.
  const visitOpen = new Map<string, boolean>();
  let master: MasterReview | null = null;
  const drawListeners = new Set<() => void>();
  const drawn = (): void => {
    for (const listener of [...drawListeners]) listener();
  };
  // Which column each area sits in, kept per scope while the areas and the column count stay the same
  // (2026-11-16: nothing moves while the owner works); it is made again only when an area appears or leaves,
  // or the column count changes.
  const placements = new Map<string, { key: string; split: number; of: Map<DomainId, number> }>();
  // The bulk bar (needsBulk.ts) keeps one node for the page's life: it is built with the first panel.
  let bulk: ReturnType<typeof createBulkBar> | null = null;
  const dismissedId = `nt-dismissed-${++tableSeq}`;
  /** The hidden reports this draw found under the GitHub issues line, for the Reports hidden bar. */
  let quietHere: { total: number; lines: string[] } | null = null;
  const measure = options.measure ?? ((host: HTMLElement) => host.getBoundingClientRect().width);
  /** Issue rows whose phone More fold is open, so a redraw keeps it open. */
  const moreOpen = new Set<string>();
  // The Overview's urgent block (2026-12-09): its own opened row (the same item also has a row in the list), and a
  // flag that says its rows are being built.
  let urgentOpen: string | null = null;
  let urgentBuild = false;
  /** The row opened in one place. */
  const openIn = (p: Panel, place: RowPlace): string | null => (place === "urgent" ? urgentOpen : p.openRow);
  /** Where the row being built goes. */
  const building = (): RowPlace => (urgentBuild ? "urgent" : "list");
  /** Whether row *id* draws open in *place*. */
  const rowOpen = (p: Panel, place: RowPlace, id: string): boolean => openIn(p, place) === id;

  // The row message (rowMessages.ts): the opened row's own message line, or the page's when no row is open.
  /** Whether the user's last click in a row was in the urgent block's copy (where a row message goes). */
  let actedInUrgent = false;
  /** Every title drawn so far: a message about a row that has gone still names its item. */
  const titles = new Map<string, string>();
  const failed = (held: RowMessage): boolean => held.line.classList.contains("notice-error");
  /** A copy of the held line for a place that belongs to row *id* (null: no row's): elsewhere it names its item. */
  const lineFor = (held: RowMessage, id: string | null): HTMLElement => {
    const copy = held.line.cloneNode(true) as HTMLElement;
    const name = held.id === id ? undefined : titles.get(held.id);
    if (name) copy.prepend(`${name}: `);
    return copy;
  };
  const sheetLine = (held: RowMessage, id: string): HTMLElement => {
    const copy = lineFor(held, id);
    copy.classList.add("nt-held");
    return copy;
  };
  const paintMessage = (p: Panel, now: RowMessage | null, left: string | null): void => {
    p.root.querySelectorAll<HTMLElement>(".nt-panel-msg, .nt-page-msg").forEach((node) => node.replaceChildren());
    p.root.querySelectorAll(".nt-row-msg").forEach((node) => node.remove());
    // A phone's sheet shows the message of its own row, and (rather than dropping it) of a row behind it.
    if (sheet) {
      if (now) sheet.msg.replaceChildren(sheetLine(now, sheet.id));
      else if (left === sheet.id) sheet.msg.replaceChildren();
      else sheet.msg.querySelectorAll(".nt-held").forEach((node) => node.remove());
    }
    if (!now) return;
    if (sheet) return;
    // The opened copy of the row holds the line (an item may have a row in the urgent block and one in the list).
    // With both copies open, the line goes to the copy the user last acted in, else to the list's (fix round 1).
    const open = [...p.root.querySelectorAll<HTMLElement>(".nt-panel-msg")].filter((node) => node.dataset.row === now.id);
    const best = (nodes: HTMLElement[]): HTMLElement | undefined =>
      nodes.find((node) => !!node.closest(".nt-urgent") === actedInUrgent) ??
      nodes.find((node) => !node.closest(".nt-urgent")) ??
      nodes[0];
    const panel = best(open);
    if (panel) {
      panel.replaceChildren(now.line.cloneNode(true));
      return;
    }
    // A closed row says it inside its own card: the top of a long list is off screen.
    const row = best(
      [...p.root.querySelectorAll<HTMLElement>(".nt-row")].filter((node) => node.dataset.id === now.id && !node.closest("[hidden]")),
    );
    if (row) {
      const copy = lineFor(now, now.id);
      copy.classList.add("flash", "nt-row-msg");
      row.append(copy);
      return;
    }
    // No row to hold it: the top line, naming the item.
    p.root.querySelector<HTMLElement>(".nt-page-msg")?.replaceChildren(lineFor(now, null));
  };
  const messages: RowMessages = createRowMessages(paintMessage);

  const clearOnAction = (p: Panel, id: string, event: Event): void => {
    actedInUrgent = !!(event.target as HTMLElement | null)?.closest?.(".nt-urgent");
    if (messages.current()?.id !== id) return;
    const target = event.target as HTMLElement | null;
    // The row's own toggle is not an action: closing the open row keeps its message (it moves to the page line).
    if (target?.closest(".nt-toggle, .nt-row-msg")) return;
    if (target?.closest("button, [role='menuitem']")) messages.set(p, id, null);
  };

  const visibleIds = (list: AreaGroup[]): Set<string> => new Set(list.flatMap((area) => area.items.map((item) => item.id)));

  const stopObserving = (): void => {
    rowObserver?.disconnect();
    rowObserver = null;
  };

  const removeSheet = (): void => {
    stopObserving();
    sheet?.node.remove();
    sheet = null;
  };

  /** A flash (an inline error under an action) appeared in a row: while that row's sheet is open it shows there too. */
  const showSheetMessage = (id: string, flash: HTMLElement): void => {
    if (sheet && sheet.id === id) sheet.msg.replaceChildren(flash.cloneNode(true));
  };

  const syncSheet = (p: Panel): void => {
    const want = pending;
    pending = null;
    if (!want || openIn(p, want.place) !== want.id) {
      removeSheet();
      return;
    }
    if (sheet && sheet.id === want.id && sheet.place === want.place) {
      // The same row stays open: update in place, keep the node, its scroll and its focus.
      const active = document.activeElement as HTMLElement | null;
      const mark = active && sheet.node.contains(active) ? (active.dataset.focus ?? null) : null;
      sheet.node.dataset.tone = want.tone;
      sheet.title.textContent = want.title;
      // Only what the row shows now: an old error or note goes, and a flash the new row already
      // carries comes back (the observer fills it again for later ones).
      sheet.msg.replaceChildren();
      const current = want.rowText?.querySelector<HTMLElement>(":scope > .flash");
      if (current) sheet.msg.append(current.cloneNode(true));
      const held = messages.current();
      if (held) sheet.msg.append(sheetLine(held, want.id));
      sheet.scroller.replaceChildren(...want.main.childNodes);
      if (mark && !sheet.node.contains(document.activeElement)) {
        [...sheet.node.querySelectorAll<HTMLElement>("[data-focus]")].find((n) => n.dataset.focus === mark)?.focus({ preventScroll: true });
      }
      return;
    }
    // A sheet of another row goes; the observer finish just set for this row stays.
    sheet?.node.remove();
    sheet = null;
    const id = want.id;
    const titleId = "nt-sheet-title";
    // Where a Fix, Review or Merge error shows while the sheet is open (showSheetMessage).
    const msg = el("div", { class: "nt-sheet-msg", role: "status", "aria-live": "polite" });
    const heldNow = messages.current();
    if (heldNow) msg.append(sheetLine(heldNow, id));
    const title = el("h2", { class: "nt-sheet-title", id: titleId }, want.title);
    const node = el(
      "div",
      { class: "nt-sheet", role: "dialog", "aria-modal": "true", "aria-labelledby": titleId, "data-tone": want.tone },
      // .attn brings the panel's button and row styles; display: contents (style.css) keeps its frame out.
      el("div", { class: "attn nt-sheet-in" }, el("header", { class: "nt-sheet-top" }, title, want.close), msg, want.main),
    );
    // The handler is on the sheet itself, never on document: focus inside a confirmation opened from
    // the sheet (a separate .ae-dialog on body) is not pulled back into the sheet.
    // Any action in the sheet starts a new result: the row's old message goes first (capture, before the action runs).
    node.addEventListener("click", (event) => clearOnAction(p, id, event), true);
    node.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        if (openIn(p, want.place) !== id) return;
        event.preventDefault();
        event.stopPropagation();
        toggleRow(p, id, want.place);
        return;
      }
      if (event.key !== "Tab") return;
      const items = [...node.querySelectorAll<HTMLElement>("button, [href], input, select, textarea, [tabindex]")].filter(
        (n) => !n.hasAttribute("disabled") && n.getAttribute("tabindex") !== "-1" && !n.closest("[hidden]"),
      );
      const first = items[0];
      const last = items[items.length - 1];
      if (!first || !last) return;
      if (event.shiftKey && (document.activeElement === first || !node.contains(document.activeElement))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (document.activeElement === last || !node.contains(document.activeElement))) {
        event.preventDefault();
        first.focus();
      }
    });
    document.body.append(node);
    sheet = { id, place: want.place, node, msg, title, scroller: want.main };
    // A different row opened: focus moves to Close, and only now.
    want.close.focus({ preventScroll: true });
  };

  const toggleRow = (p: Panel, id: string, place: RowPlace = "list"): void => {
    const closing = openIn(p, place) === id;
    // Opening a different row clears the message; the same row keeps it, opened or closed by its toggle (it moves between the page line and the panel).
    const held = messages.current();
    // A failure whose row has gone stays for its own time: it is all that is left of it.
    const gone = !!held && failed(held) && !p.root.querySelector(`.nt-row[data-id="${CSS.escape(held.id)}"]`);
    if (held && held.id !== id && !closing && !gone) messages.set(p, held.id, null);
    if (place === "urgent") urgentOpen = closing ? null : id;
    else p.openRow = closing ? null : id;
    redrawPanel(p, true);
    const find = (root: HTMLElement, key: string): HTMLElement | undefined =>
      [...root.querySelectorAll<HTMLElement>("[data-focus]")].find((n) => n.dataset.focus === key);
    // Closing hands the focus back to the row that was open (a sheet's Close is gone by now): its toggle, which an
    // urgent row keeps focusable though it is not seen.
    if (closing && place === "urgent") {
      find(p.root, `${URGENT_PREFIX}${id}:toggle`)?.focus({ preventScroll: true });
    } else if (closing) {
      find(p.root, `${id}:toggle`)?.focus({ preventScroll: true });
    } else if (place === "urgent" && !isPhone()) {
      // Opening an urgent row in place moves the focus to its Close.
      find(p.root, `${URGENT_PREFIX}${id}:close`)?.focus({ preventScroll: true });
    } else {
      // Opening a phone's sheet moves the focus into it, to Close.
      document.querySelector<HTMLElement>(".nt-sheet .nt-close")?.focus({ preventScroll: true });
    }
  };

  // ── a row ─────────────────────────────────────────────────────────────────

  const shell: TableHooks["shell"] = (p, item, meta) => {
    const tone = item.tone === "urgent" ? "red" : "amber";
    const place = building();
    const open = rowOpen(p, place, item.id);
    // The panel exists only while the row is open, so aria-controls is set then (finish) and not here.
    // The button's name is the item's own title, so the name holds the words a sighted person reads.
    const toggle = el(
      "button",
      {
        type: "button",
        class: "nt-toggle",
        "aria-expanded": String(open),
        title: open ? "Close this item" : "Open this item",
        "data-focus": `${place === "urgent" ? URGENT_PREFIX : ""}${item.id}:toggle`,
      },
      chevronIcon(),
      el("span", { class: "sr-only" }, meta ? `${item.title}, ${meta}` : item.title),
    );
    const text = el("div", { class: "attn-text" });
    const readAt = lastData?.read_at ?? "";
    const checked = agoText(readAt);
    const actions = el("div", { class: "attn-actions" });
    const cell = el("div", { class: "nt-cell" }, actions);
    const age = ageText(item);
    const row = el(
      "div",
      {
        class: `bh-need attn-row nt-row bh-t-${tone}${open ? " is-open" : ""}`,
        "data-key": `${place === "urgent" ? "urgent" : "row"}:${item.id}`,
        "data-id": item.id,
        "data-kind": item.kind,
        "data-tone": item.tone,
      },
      // The urgent block's rows have no checkbox at all: the selection is the list's, keyed by item id.
      place === "urgent" ? null : pickBox(item),
      toggle,
      text,
      el(
        "span",
        { class: "nt-age", title: item.first_seen ? `On the list since ${clock(item.first_seen)}` : "How long it has been on the list" },
        el("span", { class: "sr-only" }, "Age: "),
        age,
      ),
      el(
        "span",
        { class: "nt-checked", title: readAt ? `The list was read at ${clock(readAt)}` : undefined },
        el("span", { class: "sr-only" }, "Checked: "),
        checked,
      ),
      cell,
    );
    text.append(el("span", { class: `bh-dot bh-${tone}`, "aria-hidden": "true" }));
    const prefix = (item as TableItem).kindPrefix;
    if (prefix) text.append(el("span", { class: "nt-kind" }, `${prefix} · `));
    const openRow = (): void => toggleRow(p, item.id, place);
    toggle.addEventListener("click", openRow);
    // Any action on the row, opened or closed (header buttons, the panel's buttons), starts a new result: the old
    // message goes first (capture, before the action runs).
    row.addEventListener("click", (event) => clearOnAction(p, item.id, event), true);
    row.addEventListener("click", (event) => {
      // The path as dispatched: a button that redraws itself on click (the issue reader's Show the whole issue)
      // has left the page by now, and a closest() on its old node would miss the panel and fold the row.
      const inside = event
        .composedPath()
        .some((node) => node instanceof Element && node.matches("a, button, input, label, select, textarea, .menu, .pr-confirm, .nt-panel, .attn-working"));
      if (inside) return;
      openRow();
    });
    // Age and checked again on the second line when their columns are folded (a narrow page).
    if (checked) text.dataset.checked = checked;
    const fold = [age ? `Age ${age}` : "", checked ? `Checked ${checked}` : ""].filter(Boolean).join(" · ");
    if (fold) text.dataset.fold = fold;
    return { row, text, actions };
  };

  const finish: TableHooks["finish"] = (p, row, item, data) => {
    if (drawsCards(scope)) unfitCard(row);
    else undressCard(row);
    finishRow(p, row, item, data);
    if (!drawsCards(scope)) return;
    const work = workingOf(p, item);
    const status = (merged: boolean) => statusOf(item, { working: !!work && work.status !== "waiting", merged });
    fitCard(row, item, {
      open: rowOpen(p, building(), item.id),
      work,
      icon: kindIcon(item, URGENT_ICONS[item.source]),
      title: titleOf(item),
      meta: metaOf(item, ageText(item), status(false).words),
      status,
      openLink: () => void openOrShow(p.context, item.url, row, (line) => messages.set(p, item.id, line)),
      openCard: cardOf(item.source) ? () => options.openCard(cardOf(item.source)!, AREA_OF[item.source], item.url) : null,
    });
  };

  const finishRow: TableHooks["finish"] = (p, row, item, data) => {
    const place = building();
    const urgent = place === "urgent";
    const open = rowOpen(p, place, item.id);
    const cell = row.querySelector<HTMLElement>(":scope > .nt-cell");
    const actions = row.querySelector<HTMLElement>(".attn-actions");
    const toggle = row.querySelector<HTMLButtonElement>(":scope > .nt-toggle");
    if (!cell || !actions || !toggle) return;
    row.classList.toggle("is-open", open);
    toggle.setAttribute("aria-expanded", String(open));
    // The urgent block's panel id carries a prefix so no id can collide with a list row's (a row may be in two places).
    const pid = `${urgent ? "urgent-" : ""}nt-p-${slug(item.id)}`;
    if (open) toggle.setAttribute("aria-controls", pid);
    else toggle.removeAttribute("aria-controls");
    toggle.title = open ? "Close this item" : "Open this item";
    row.querySelector(":scope > .nt-panel")?.remove();
    row.querySelector(":scope > .nt-cell > .nt-close")?.remove();

    // The assignee's initials next to the title, and a row that is another admin's, dimmed a little
    // (it stays in place; the counts are the server's).
    row.querySelector(":scope > .attn-text .nt-assignee")?.remove();
    const chip = assigneeChip(item, data.me);
    if (chip) row.querySelector(":scope > .attn-text .attn-title")?.after(chip);
    row.classList.toggle("is-elsewhere", assignedElsewhere(item, data.me) || notForYou(item));
    // A GitHub issue (2026-12-09): who it is for on GitHub, at the end of the meta line, and its one Open button.
    row.querySelector(":scope > .attn-text .nt-gh-who")?.remove();
    const who = item.source === "issues" ? issueChip(item) : null;
    if (who) (row.querySelector(":scope > .attn-text .attn-meta") ?? row.querySelector(":scope > .attn-text .attn-title"))?.append(who);
    // A row a chat is working on shows the chip only (2026-12-12); Open issue stays in the opened row, and the in-place
    // action comes back with the finished line.
    const working = Boolean(actions.querySelector(".attn-status-working"));
    if (item.source === "issues" && item.open_url && !(working && !open) && !actions.querySelector('[data-focus$=":open"]')) {
      actions.insertBefore(
        issueOpenButton(item, (url) => void openOrShow(p.context, url, row, (line) => messages.set(p, item.id, line))),
        actions.firstChild,
      );
    }
    // Phase 2: the in-place action (Mark reviewed, Approve, Run prune) goes first and is the closed row's
    // button; Open issue then waits in the opened row.
    if (item.source === "issues" && item.act && !working && !actions.querySelector('[data-focus$=":act"]')) {
      const act = issueActButton(p, item, row);
      if (act) actions.insertBefore(act, actions.firstChild);
    }
    // YouTube Studio (2026-12-10): Copy desktop prompt is the row's action, closed and open.
    const studio = item.source === "studio";
    if (studio && !actions.querySelector('[data-focus$=":copy"]')) {
      actions.insertBefore(studioCopyButton(p, item), actions.firstChild);
    }

    // Shorts review (2026-12-19): Review Shorts is the row's one action, closed and open.
    const shorts = item.source === "shorts";
    if (shorts && !actions.querySelector('[data-focus$=":review-shorts"]')) {
      actions.insertBefore(shortsReviewButton(p, item), actions.firstChild);
    }

    // Blog posts (2026-12-31): Review is the row's one action, closed and open.
    const blog = item.source === "videos";
    if (blog && !actions.querySelector('[data-focus$=":review-blog"]')) {
      actions.insertBefore(blogReviewButton(p, item, options.openSocial), actions.firstChild);
    }

    // A card of the box leads to the place on the Box tab where it is put right.
    const spot = working ? null : boxPlace(item);
    if (spot && !actions.querySelector('[data-focus$=":renew"], [data-focus$=":look"]')) {
      const go = el(
        "button",
        { type: "button", class: "btn btn-quiet nt-labelled attn-btn", title: spot.title, "aria-label": spot.name, "data-focus": spot.focus },
        el("span", { class: "nt-label" }, spot.word),
      );
      go.addEventListener("click", () => options.openCard(spot.card, "box"));
      actions.insertBefore(go, actions.firstChild);
    }

    // The primary action is the first of Draft reply (a community row, 2026-12-11), Merge, a cleanup, Fix, Review that
    // the row offers.
    // A Social row has no generic Dismiss: it only hides the row, while the Social card counts the post
    // from the plan. The opened row's Skip post (the card's own skip) takes its place; the closed row shows
    // Copy text instead and never Skip post or Posted. Snooze stays on both.
    const social = item.source === "social" && Boolean(item.slot);
    if (social && !actions.querySelector('[data-focus$=":skip"], [data-focus$=":copy"]')) {
      const generic = [...actions.querySelectorAll<HTMLButtonElement>("button[data-focus]")].find((node) => node.dataset.focus?.endsWith(":dismiss"));
      if (generic) {
        generic.replaceWith(open ? skipButton(p, item) : closedCopyButton(p, item));
        // A closed row marks its post old, so the next opening reads it again; not while another copy of the row
        // (the urgent block's or the list's) has it open and shows it.
        const openSomewhere = [p.openRow, urgentOpen].includes(item.id);
        if (!open && !openSomewhere) markStale(item.slot as string);
      }
    }
    const buttons = [...actions.querySelectorAll<HTMLButtonElement>("button[data-focus]")];
    const kindOf = (node: HTMLElement) => node.dataset.focus?.slice(node.dataset.focus.lastIndexOf(":")) ?? "";
    const go = buttons.find((node) => [":renew", ":look"].includes(kindOf(node)));
    const primary = go ?? PRIMARY_ORDER.map((suffix) => buttons.find((node) => kindOf(node) === suffix)).find(Boolean);
    for (const node of buttons) {
      const kind = kindOf(node).slice(1);
      node.toggleAttribute("data-primary", node === primary);
      if (!node.querySelector(".nt-label") && !node.classList.contains("attn-clean")) {
        const word = item.source === "home" && kind === "review" ? "Investigate" : kind === "fix" ? fixWord(item) : LABELS[kind];
        if (word) {
          node.append(el("span", { class: "nt-label" }, word));
          node.classList.remove("btn-icon");
          node.classList.add("nt-labelled");
        }
      }
    }
    const issueOpen = buttons.find((node) => kindOf(node) === ":act") ?? buttons.find((node) => kindOf(node) === ":open");
    // Renew and Look only lead somewhere: they keep the quiet style of the vote's drawing.
    if (primary) primary.classList.toggle("nt-primary", primary !== go);
    // An issue's action (or else its Open button) is the closed row's button; Dismiss waits in the opened row.
    // It keeps the quiet outline style, as in the 2026-12-09 mockups.
    else issueOpen?.toggleAttribute("data-primary", true);
    // A row with no Merge, Clean up, Fix or Review (a box admin's, where chats are off) still has
    // something to do: its Dismiss is the closed row's action, labelled like the others.
    // A community row (2026-12-10) has no other button: Draft reply is its primary for the owner (2026-12-11); for anyone
    // else its title link is the action, and Dismiss waits in the panel.
    if (!primary && !issueOpen && item.source !== "community") {
      const only =
        (studio ? buttons.find((node) => kindOf(node) === ":copy") : undefined) ??
        (shorts ? buttons.find((node) => kindOf(node) === ":review-shorts") : undefined) ??
        (blog ? buttons.find((node) => kindOf(node) === ":review-blog") : undefined) ??
        buttons.find((node) => kindOf(node) === ":dismiss" || (social && kindOf(node) === ":copy"));
      only?.toggleAttribute("data-primary", true);
      // A studio row's Copy desktop prompt is its one action, drawn as the primary (2026-12-10 mockup).
      if (studio || shorts || blog) only?.classList.add("nt-primary");
    }

    // Snooze sits in the row's own menu (the opened panel shows its three choices instead, and
    // style.css hides the menu then). Only an item the server can snooze gets one. It always goes
    // last, so the clock sits at the far right on every row, also where Dismiss is the row's action.
    // A community row keeps its closed line bare (2026-12-10): its three Snooze choices are in the opened panel only.
    if (!actions.querySelector(".nt-snooze-menu") && item.source !== "community") {
      const menu = snoozeMenu(p, item);
      if (menu) actions.append(menu);
    }

    if (!open) {
      // A closed urgent row shows only its one action: the primary (or the issue's Open, or the only Dismiss), no menus.
      if (urgent) {
        // A status chip or a control busy with an action in flight stays; with no primary the row's toggle (kept
        // focusable, style.css) is its way in (fix round 1).
        const lead = actions.querySelector<HTMLElement>(":scope > [data-primary]");
        const keep = (node: Element): boolean => node === lead || node.matches('.attn-status, [role="status"], [aria-busy="true"]');
        for (const node of [...actions.children]) if (!keep(node)) node.remove();
        prefixFocus(row);
      }
      cell.replaceChildren(actions);
      return;
    }

    // Open: the actions move into the panel, and the cell holds Close.
    const close = button("", { title: "Close this item", onClick: () => toggleRow(p, item.id, place) });
    close.classList.add("nt-close", "btn-quiet");
    // On a phone the panel is a sheet with its own Close, which is no disclosure of the row; on a
    // desktop the row's Close is the disclosure's control while the panel exists.
    const phone = isPhone();
    if (!phone) {
      close.setAttribute("aria-expanded", "true");
      close.setAttribute("aria-controls", pid);
    }
    close.setAttribute("aria-label", `Close ${item.title}`);
    close.replaceChildren(closeIcon(), el("span", {}, "Close"));
    close.dataset.focus = `${item.id}:close`;
    cell.replaceChildren(...(phone ? [] : [close]));

    const dismiss = buttons.find((node) => kindOf(node) === ":dismiss" || kindOf(node) === ":skip");
    const extras: HTMLElement[] = [];
    // An issue whose Open button already goes to the issue needs no second link to it.
    const sameAsOpen = item.source === "issues" && item.open_url === item.url;
    if (item.url.startsWith("https://github.com/") && !sameAsOpen && !actions.querySelector('[data-extra="github"]')) {
      const github = button("", { title: "Open this on GitHub in a new tab", onClick: () => void openOrShow(p.context, item.url, row, (line) => messages.set(p, item.id, line)) });
      github.classList.add("nt-labelled");
      github.dataset.extra = "github";
      github.dataset.focus = `${item.id}:github`;
      github.replaceChildren(externalLinkIcon(), el("span", { class: "nt-label" }, "Open on GitHub"));
      extras.push(github);
    }
    const card = item.source === "social" ? null : cardOf(item.source);
    if (card && !go && !actions.querySelector('[data-extra="card"]')) {
      const open = button("", {
        title: `Show the ${SOURCE_NAMES[item.source]} card`,
        onClick: () => options.openCard(card, AREA_OF[item.source], item.url),
      });
      open.classList.add("nt-labelled");
      open.dataset.extra = "card";
      open.dataset.focus = `${item.id}:card`;
      open.replaceChildren(layoutGridIcon(16), el("span", { class: "nt-label" }, "Open card"));
      extras.push(open);
    }
    if (item.source === "social" && item.slot && !actions.querySelector('[data-extra="post"]')) {
      const slot = item.slot;
      const post = button("", {
        title: "Open the Social card and go to this post",
        onClick: () => {
          options.openCard("social", AREA_OF.social);
          showPost(slot);
        },
      });
      post.classList.add("nt-labelled");
      post.dataset.extra = "post";
      post.dataset.focus = `${item.id}:post`;
      post.replaceChildren(layoutGridIcon(16), el("span", { class: "nt-label" }, "Open the post"));
      extras.push(post);
    }
    if (item.kind === "yt-comments" && !actions.querySelector('[data-extra="comments"]')) {
      const go = button("", {
        title: "Open the Social view on its Comments tab",
        onClick: () => {
          options.openCard("social", AREA_OF.social);
          showComments();
        },
      });
      go.classList.add("nt-labelled", "nt-primary");
      go.toggleAttribute("data-primary", true);
      go.dataset.extra = "comments";
      go.dataset.focus = `${item.id}:comments`;
      go.replaceChildren(layoutGridIcon(16), el("span", { class: "nt-label" }, "Open comments"));
      extras.push(go);
    }
    // Social: Copy text, Open on LinkedIn, Posted, Copy picture, Download picture lead the toolbar (the card's
    // own actions), then Open the post, Assign, Snooze, and Skip post last on the right.
    const sr = social ? socialRow(p, item) : null;
    // An aired Databricks-topic video (2026-12-05): DBX Tracker leads, then Open video.
    const dr = item.kind === "dbx-live" && item.dbx_slot ? dbxRow(p, item) : null;
    for (const node of dr?.buttons ?? []) extras.push(node);
    if (dr) {
      dr.buttons[0]?.toggleAttribute("data-primary", true);
      dr.buttons[0]?.classList.add("nt-primary");
    }
    if (sr) {
      for (const node of sr.buttons) {
        if (dismiss) actions.insertBefore(node, dismiss);
        else actions.appendChild(node);
      }
      sr.buttons[0]?.toggleAttribute("data-primary", true);
      sr.buttons[0]?.classList.add("nt-primary");
    }
    for (const node of extras) {
      if (dismiss) actions.insertBefore(node, dismiss);
      else actions.appendChild(node);
    }
    if (dismiss) dismiss.classList.add("nt-dismiss");
    // The primary action leads the row of actions.
    if (primary && actions.firstElementChild !== primary) actions.insertBefore(primary, actions.firstChild);

    const read = readCardOf(item);
    const mergeExtra: Fact[] = read
      ? [
          { label: "Checks", value: `${read.card.ci.passing} of ${read.card.ci.total} passing` },
          { label: "Approvals", value: String(read.card.review.approvals) },
          { label: "Mergeable", value: read.card.mergeable.detail || read.card.mergeable.state },
        ]
      : [];
    const facts = factsOf(item, mergeExtra, (days) => comesBackOn(days));
    const hint = sr
      ? sr.hint
      : item.dismissible
      ? `Dismiss hides this until ${item.back_if || "it gets worse"}, or until ${comesBackOn(item.expires_days)}.`
      : "";
    const panelId = pid;
    const acts = el("div", { class: "nt-acts" }, actions);
    const picture = sr ? null : socialPicture(p.context, item);
    const evidence = el("p", { class: "nt-evidence" }, evidenceText(item, clock(data.read_at), read ? mergeFacts(read.card) : null));
    const factsNode = el(
      "div",
      { class: "nt-facts" },
      ...facts.map((fact) =>
        el("div", { class: "nt-fact" }, el("span", { class: "nt-fact-k" }, fact.label), el("span", { class: "nt-fact-v" }, fact.value)),
      ),
    );
    const hintNode = hint ? el("p", { class: "nt-hint meta" }, hint) : null;
    const history = historyBox(p.context, item);
    // An issue row (2026-12-11, option A): the issue itself under the toolbar, the facts down to one grey line.
    const reads = readsIssue(item);
    const reader = reads
      ? readerFor(p.context, item, place, (url) => void openOrShow(p.context, url, row, (line) => messages.set(p, item.id, line)))
      : null;
    const result = reads && item.source === "community" ? resultSlot(item.id, () => openLotPage(p, item.id, row)) : null;
    let mainBody: HTMLElement;
    if (phone && reader) {
      // The sheet: the result line, the issue stacked, then Assign, Snooze, Open card and the history under one More
      // fold (closed by default, its state kept per row), and the actions pinned at the bottom.
      const card = actions.querySelector<HTMLElement>(':scope > [data-extra="card"]');
      const fold = el(
        "details",
        { class: "ir-fold-more", "data-ir-more": item.id },
        el("summary", { title: "Assign, snooze, open the card or read the history" }, el("b", {}, "More"), el("span", {}, " · assign, snooze, open card, history"), chevronIcon()),
        el("div", { class: "ir-fold-more-in" }, assignBlock(p, item, data.can_chat, data.me), snoozeBlock(p, item), card, aboutLine(item), history),
      );
      fold.open = moreOpen.has(item.id);
      fold.addEventListener("toggle", () => {
        if (fold.open) moreOpen.add(item.id);
        else moreOpen.delete(item.id);
      });
      setReaderTail(reader, []);
      mainBody = el("div", { class: "nt-panel-main nt-panel-ir" }, result, reader, fold, acts);
    } else if (phone) {
      // The sheet keeps its one column: evidence, facts, the pinned actions, then Assign and Snooze in their own boxes.
      mainBody = el(
        "div",
        { class: "nt-panel-main" },
        evidence,
        studio ? studioPreview(item) : null,
        sr?.post,
        sr?.picture,
        dr?.body,
        factsNode,
        acts,
        assignBlock(p, item, data.can_chat, data.me),
        snoozeBlock(p, item),
        picture,
        hintNode,
      );
    } else {
      // Layout B (2026-11-16, the owner's pick): one toolbar across the top holds every action, the primary
      // first, the secondary ones after it, then Snooze as a dropdown and Dismiss last on the right. Below it
      // two columns: the evidence, facts, hint and (Social) picture on the left, the history on the right.
      actions.querySelectorAll(":scope > .nt-assign, :scope > .nt-snooze-drop").forEach((node) => node.remove());
      const assign = assignBlock(p, item, data.can_chat, data.me, true);
      const drop = snoozeDropdown(p, item);
      for (const node of [assign, drop]) {
        if (!node) continue;
        if (dismiss) actions.insertBefore(node, dismiss);
        else actions.appendChild(node);
      }
      const bar = el("div", { class: "nt-toolbar" }, acts);
      if (reader) {
        setReaderTail(reader, [aboutLine(item), history]);
        mainBody = el("div", { class: "nt-panel-main nt-panel-ir" }, bar, result, reader);
      } else if (sr) {
        // A Social row (the owner's pick, 2026-11-16): the evidence across the full width, then three columns,
        // the post text, the picture with its buttons, and the facts over the history. Each piece is its own
        // element (nt-post, nt-picbox, nt-facts, nt-hist), so a layout moves them without touching the code.
        const cols = el(
          "div",
          { class: "nt-b3" },
          el("div", { class: "nt-b3-ev" }, evidence),
          el("div", { class: "nt-b3-col nt-b3-post" }, sr.post, hintNode),
          el("div", { class: "nt-b3-col nt-b3-pic" }, sr.picture),
          el("div", { class: "nt-b3-col nt-b3-side" }, factsNode),
        );
        mainBody = el("div", { class: "nt-panel-main" }, bar, cols);
      } else {
        const left = el("div", { class: "nt-left" }, evidence, studio ? studioPreview(item) : null, dr?.body, factsNode, hintNode, picture);
        mainBody = el("div", { class: "nt-panel-main" }, bar, el("div", { class: "nt-body" }, left));
      }
    }
    let panel: HTMLElement | null = null;
    if (phone) {
      // The Merge confirm is built into the row; on a phone it belongs in the sheet, above the actions.
      const confirm = row.querySelector<HTMLElement>(":scope > .pr-confirm");
      if (confirm) mainBody.insertBefore(confirm, acts);
      const rowText = row.querySelector<HTMLElement>(":scope > .attn-text");
      if (!reader) mainBody.append(history);
      if (urgent) prefixFocus(mainBody);
      pending = { id: item.id, tone: item.tone, title: item.title, close, main: mainBody, rowText, place };
      // attention.ts flashes errors into the row's text, which is behind the sheet: mirror them. One
      // observer at a time; a rebuilt row replaces the one of the row it replaced.
      stopObserving();
      if (rowText && typeof MutationObserver !== "undefined") {
        rowObserver = new MutationObserver(() => {
          const found = rowText.querySelector<HTMLElement>(":scope > .flash");
          if (found) showSheetMessage(item.id, found);
          else if (sheet && sheet.id === item.id) sheet.msg.replaceChildren();
        });
        rowObserver.observe(rowText, { childList: true });
      }
      // A rebuild outside a table draw (the Merge flow) updates the sheet at once.
      if (!drawing) syncSheet(p);
    } else {
      (mainBody.querySelector(".nt-b3-side") ?? mainBody.querySelector(".nt-body"))?.append(history);
      // The row's message line: full width under the toolbar, drawn from state so a redraw keeps it.
      const msgLine = el("div", { class: "nt-panel-msg", role: "status", "aria-live": "polite", "data-row": item.id });
      const held = messages.current();
      if (held && held.id === item.id) msgLine.append(held.line.cloneNode(true));
      mainBody.insertBefore(msgLine, mainBody.querySelector(".nt-toolbar")?.nextSibling ?? null);
      panel = el("div", { class: `nt-panel nt-b${sr ? " nt-panel-social" : ""}`, id: panelId, role: "group", "aria-label": `${item.title}, details` }, mainBody);
    }
    if (panel) row.appendChild(panel);
    if (urgent) prefixFocus(row);
  };

  // ── groups ────────────────────────────────────────────────────────────────

  /** Set a line's open state: for the visit on an area tab, saved per viewer on the Overview. */
  const setOpen = (id: string, open: boolean): void => {
    if (scope) visitOpen.set(id, open);
    else saveFold(id, open);
  };
  const fold = (p: Panel, id: string, next: boolean): void => {
    setOpen(id, next);
    redrawPanel(p, true);
  };

  /**
   * The hidden GitHub issues' rows while the Reports hidden bar is open (2026-12-09; the bar under the lines replaced
   * the link under the rows on 2026-12-15). Hidden are reports, a review digest the viewer already ticked and a
   * guest-slot tracker with no slot due (`git_issues.py`), so the rows mix kinds. It notes the count and the lines
   * the rows sit in, so the bar can open them.
   */
  function appendQuiet(rows: HTMLElement, data: AttentionOverview, lines: string[], build: (item: AttentionItem) => HTMLElement): void {
    const quiet = data.quiet ?? [];
    // `quiet_total` counts the rows the size budget cut too.
    const total = Math.max(data.quiet_total ?? 0, quiet.length);
    if (total <= 0) return;
    quietHere = { total, lines };
    if (quietShown()) {
      // Shown, they sit under one Hidden heading (review rounds 1 to 3, 2026-12-12), not under the last kind's rows:
      // its count is the bar's, as "12 of 15" when the size budget cut rows. It covers several kinds, so rows keep their kind words.
      rows.appendChild(kindHeading("hidden", "Hidden", total, null, quiet.length));
      for (const item of quiet) rows.appendChild(build(item));
    }
  }

  /** The Reports hidden bar, when this draw listed the GitHub issues line and it has hidden reports. */
  function reportsBar(p: Panel): HTMLElement | null {
    const here = quietHere;
    if (!here) return null;
    return quietBar(here.total, () => {
      // Shown, the rows sit in the GitHub issues line: the line (and its area) open so they can be seen.
      if (quietShown()) for (const id of here.lines) setOpen(id, true);
      redrawPanel(p, true);
    });
  }

  /** Put each row's kind icon before it. */
  function addIcons(bars: HTMLElement[], items: AttentionItem[]): void {
    const byId = new Map(items.map((item) => [item.id, item]));
    for (const row of bars.flatMap((bar) => [...bar.querySelectorAll<HTMLElement>("li[data-id]")])) {
      const item = byId.get(row.dataset.id ?? "");
      if (item) row.prepend(kindIcon(item, URGENT_ICONS[item.source]));
    }
  }

  /** The Reports bar of a card list: it lists the hidden reports itself, as cards. *alone*: the list with no bar. */
  function reportCards(p: Panel, data: AttentionOverview, alone = false): HTMLElement | null {
    const quiet = data.quiet ?? [];
    const total = Math.max(data.quiet_total ?? 0, quiet.length);
    const rows = quiet.map((item) => rowNode(p, item, data));
    // No bulk action takes a report, so its card has nothing to tick.
    for (const row of rows) row.querySelector(":scope > .nt-pick")?.remove();
    const bar = quietBar(total, () => redrawPanel(p, true), rows, alone);
    if (bar && (alone || quietShown()) && rows.length && rows.length < total) {
      bar.append(el("p", { class: "attn-more meta" }, `${total - rows.length} more not shown`));
    }
    return bar;
  }

  /** One group of cards (2026-12-22): its heading when it has one, its cards, and Show N more. */
  function cardGroupNode(p: Panel, group: CardGroup, data: AttentionOverview): HTMLElement {
    const mark = group.marks ? markAllButton(p, group.all, (text, reasons, tone) => bulk?.say(text, reasons, tone)) : null;
    const expanded = p.more.has(group.key);
    const rest = group.all.length - group.shown.length;
    let more: HTMLElement | null = null;
    if (rest > 0 || (expanded && group.all.length > HEADING_ROWS)) {
      more = el(
        "button",
        {
          type: "button",
          class: "nc-more",
          "aria-expanded": String(expanded),
          title: expanded ? "Show only the first items again" : `Show every item under ${group.name}`,
          "data-focus": `${group.key}:more`,
        },
        expanded ? "Show fewer" : `Show ${rest} more`,
        chevronIcon(),
      );
      more.addEventListener("click", () => {
        if (expanded) {
          p.more.delete(group.key);
          // An open item would keep its group whole, so folding the group closes it.
          if (group.all.slice(HEADING_ROWS).some((item) => item.id === p.openRow)) p.openRow = null;
        } else p.more.add(group.key);
        redrawPanel(p, true);
      });
    }
    const heading = group.name ? kindHeading(group.key, group.name, group.all.length, mark) : null;
    if (group.urgent) heading?.classList.add("is-urgent");
    return el("div", { class: "nc-group", "data-group": group.key }, heading, ...group.shown.map((item) => rowNode(p, item, data)), more);
  }

  /** "Show N more" under a source's rows. */
  function moreNode(p: Panel, block: Block, rest: number, expanded: boolean): HTMLElement {
    const more = el(
      "button",
      {
        type: "button",
        class: "linkish attn-more nt-more",
        "aria-expanded": String(expanded),
        title: expanded ? "Show only the first rows again" : "Show every row in this source",
        "data-focus": `${block.id}:more`,
      },
      expanded ? "Show fewer" : `Show ${rest} more`,
    );
    more.addEventListener("click", () => {
      if (p.more.has(block.id)) p.more.delete(block.id);
      else p.more.add(block.id);
      redrawPanel(p, true);
    });
    return more;
  }

  /**
   * The GitHub issues rows under a heading per kind (2026-12-12, the approved v2-b mockup): the kind's name and its
   * row count, then its drawn rows, which drop their kind words (the heading says them). "Mark all N reviewed" sits
   * on the Your review box heading; its result goes to the bulk result note, as it did on the group line.
   */
  function issueSections(p: Panel, block: Block, shown: AttentionItem[], data: AttentionOverview): HTMLElement[] {
    const out: HTMLElement[] = [];
    for (const section of kindSections(shown, block.items)) {
      const mark = section.key === "issue-checklist" ? markAllButton(p, block.items, (text, reasons, tone) => bulk?.say(text, reasons, tone)) : null;
      // A kind with no name (none today) is headed by the source's name, as the urgent block does.
      const name = section.name || SOURCE_NAMES[block.source];
      out.push(kindHeading(section.key, name, section.count, mark));
      for (const item of section.items) out.push(headed(rowNode(p, item, data)));
    }
    return out;
  }

  /** One kind's heading in the GitHub issues rows: its name, its count and, on Your review box, Mark all N reviewed. */
  function kindHeading(key: string, name: string, count: number, mark: HTMLElement | null, drawn = count): HTMLElement {
    // "12 of 15" when fewer rows are drawn under it than the count (the size budget cut the hidden rows, review round 3).
    const cut = drawn < count;
    const words = cut ? `${drawn} of ${count} items` : `${count} ${count === 1 ? "item" : "items"}`;
    return el(
      "div",
      { class: "nt-kh", "data-kind": key },
      el("h3", { class: "nt-kh-hx" }, el("span", { class: "nt-kh-name" }, name), el("span", { class: "nt-kh-n", "aria-label": words, role: "img" }, cut ? `${drawn} of ${count}` : String(count))),
      mark,
    );
  }

  /** A row under a kind heading: it drops its kind words (the heading carries them) and, on a phone, floats its dot. */
  function headed(row: HTMLElement): HTMLElement {
    row.classList.add("is-headed");
    return row;
  }

  function sourceNode(
    p: Panel,
    area: AreaGroup,
    entry: AreaGroup["sources"][number],
    open: boolean,
    data: AttentionOverview,
    unread: boolean,
  ): HTMLElement {
    const block: Block = entry.block;
    const bodyId = `nt-b-${slug(block.id)}`;
    const expanded = p.more.has(block.id);
    const { shown, rest } = rowsShown(block.items, expanded);
    const several = hasSeveralKinds(block.items);
    const head = el(
      "button",
      {
        type: "button",
        class: "nt-grp-btn",
        "aria-expanded": String(open),
        "aria-controls": bodyId,
        "data-focus": `${block.id}:fold`,
      },
      el("span", { class: "nt-chev", "aria-hidden": "true" }, chevronIcon()),
      el("span", { class: "nt-grp-name" }, SOURCE_NAMES[block.source]),
      pills(...sourcePills(block), !scope),
      unread ? el("span", { class: "nt-unread", title: `${SOURCE_NAMES[block.source]} could not be read on the last refresh, so its rows may be out of date. It tries again on the next refresh.` }, "?") : null,
      !open && newMarks.has(block.id) ? newMarker() : null,
      open ? null : el("span", { class: "nt-preview" }, sourcePreview(block)),
    );
    head.addEventListener("click", () => fold(p, block.id, !open));
    const real = block.groups.filter((group) => group.key !== "other");
    const review = reviewAllNode(p, block, { source: block.source }, real.flatMap((group) => group.items), data, "source");
    const rows = el(
      "div",
      { class: "nt-rows", id: bodyId, hidden: !open },
      ...(block.source === "issues"
        ? issueSections(p, block, shown, data)
        : shown.map((item) => {
            // The kind prefix is set on a copy, so the shared item stays as the server sent it.
            const withKind: TableItem = several || item.source === "community" ? { ...item, kindPrefix: rowKind(item) } : item;
            return rowNode(p, withKind, data);
          })),
    );
    if (block.items.length > shown.length || expanded) rows.appendChild(moreNode(p, block, rest, expanded));
    if (block.source === "issues") appendQuiet(rows, data, [areaFoldId(area.id), block.id], (item) => rowNode(p, { ...item, kindPrefix: kindName(item) } as TableItem, data));
    return el(
      "div",
      { class: "nt-grp nt-source", "data-line": block.id, "data-source": block.source, "data-area": area.id },
      el(
        "div",
        { class: "nt-grp-head" },
        groupPickBox(block.items.map((i) => i.id), SOURCE_NAMES[block.source]),
        head,
        review,
      ),
      rows,
    );
  }

  function areaNode(
    p: Panel,
    area: AreaGroup,
    open: boolean,
    openOf: (id: string) => boolean,
    data: AttentionOverview,
    unread: Set<AttentionSource>,
  ): HTMLElement {
    const id = areaFoldId(area.id);
    const bodyId = `nt-b-${slug(id)}`;
    const domain = DOMAINS.find((d) => d.id === area.id)!;
    // The line folds too, so it keeps `aria-expanded` and `aria-controls` beside the chevron's (2026-11-18, review).
    const head = el(
      "button",
      {
        type: "button",
        class: "nt-grp-btn",
        "aria-expanded": String(open),
        "aria-controls": bodyId,
        "data-focus": `${id}:fold`,
      },
      el("span", { class: "nt-grp-icon", "aria-hidden": "true" }, domain.icon()),
      el("span", { class: "nt-grp-name" }, area.label),
      pills(...areaPills(area), !scope),
      !open && newMarks.has(id) ? newMarker() : null,
      open ? null : el("span", { class: "nt-preview" }, areaPreview(area)),
    );
    head.addEventListener("click", () => fold(p, id, !open));
    // The chevron is its own button (2026-11-18): it folds the area in place, and so does the rest of the line.
    const chev = el(
      "button",
      {
        type: "button",
        class: "nt-fold",
        "aria-expanded": String(open),
        "aria-controls": bodyId,
        "aria-label": `${open ? "Fold" : "Unfold"} ${area.label}`,
        title: `${open ? "Fold" : "Unfold"} ${area.label}`,
        "data-focus": `${id}:chev`,
      },
      chevronIcon(),
    );
    chev.addEventListener("click", () => fold(p, id, !open));
    // The area lines are the Overview's only (an area tab draws its sources flat). Since 2026-12-09 they carry no
    // "<area> tab" button: the line's arrow and the tab bar already open the area.
    return el(
      "div",
      { class: "nt-grp nt-area", "data-line": id, "data-area": area.id },
      el(
        "div",
        { class: "nt-grp-head" },
        groupPickBox(
          area.sources.flatMap((entry) => entry.block.items.map((i) => i.id)),
          area.label,
        ),
        chev,
        head,
      ),
      el(
        "div",
        { class: "nt-grp-body", id: bodyId, hidden: !open },
        ...area.sources.map((entry) => sourceNode(p, area, entry, openOf(entry.block.id), data, unread.has(entry.source))),
      ),
    );
  }

  // ── the urgent block (the Overview, 2026-12-09) ───────────────────────────

  /**
   * A source in the grouped Urgent now (2026-12-10, the r2 mockup): a heading that folds (icon, name, count, a
   * one-line summary while folded, and Copy oldest when every row's action is Copy text), then its rows, or a
   * heading per kind when the level 2 rule says so (groupUrgent). Folds are remembered per heading in fold.ts.
   */
  function urgentSource(p: Panel, data: AttentionOverview, group: UrgentSource, build: (item: AttentionItem, prefix?: boolean) => HTMLElement): HTMLElement {
    const id = urgentFoldId(group.source);
    const open = rememberedFold(id) ?? true;
    const bodyId = `${dismissedId}-ug-${slug(group.source)}`;
    const name = SOURCE_NAMES[group.source];
    const head = el(
      "button",
      { type: "button", class: "nt-ug-btn", "aria-expanded": String(open), "aria-controls": bodyId, "data-focus": `${URGENT_PREFIX}${id}:fold` },
      el("span", { class: "nt-chev", "aria-hidden": "true" }, chevronIcon()),
      el("span", { class: "nt-ug-icon", "aria-hidden": "true" }, URGENT_ICONS[group.source]()),
      el("span", { class: "nt-ug-name" }, name),
      el("span", { class: "nt-ug-count", "aria-label": `${group.items.length} urgent`, role: "img" }, String(group.items.length)),
      open ? null : el("span", { class: "nt-ug-sum" }, urgentSummary(group)),
    );
    head.addEventListener("click", () => fold(p, id, !open));
    const oldest = copyOldest(group, data.can_chat);
    let copy: HTMLButtonElement | null = null;
    if (oldest) {
      // The oldest row's own Copy text, with its words: it loads and copies that post's draft and says the result in that row.
      // With the oldest row drawn its message line says the result; with it folded away the button says it (review
      // round 1): a short label, and the whole sentence as its title.
      const sayHere = (text: string, kind: "error" | "info"): void => {
        const drawn = p.root.querySelector(`.nt-urgent .nt-row[data-id="${CSS.escape(oldest.id)}"]`);
        if (drawn) {
          sayInRow(p, oldest.id, text, kind, p.root);
          return;
        }
        const words = copy?.querySelector(".nt-label");
        if (words) words.textContent = kind === "error" ? "Copy failed" : "No draft yet";
        if (copy) copy.title = text;
      };
      copy = closedCopyButton(p, oldest, sayHere);
      copy.dataset.focus = `${URGENT_PREFIX}${id}:copy`;
      copy.title = `Copy the draft of the oldest post: ${oldest.title}`;
      const label = copy.querySelector(".nt-label");
      if (label) label.textContent = "Copy oldest";
      copy.classList.add("nt-ug-copy");
    }
    const body = el("div", { class: "nt-ug-body", id: bodyId, hidden: !open });
    // Show more keys of the layout not drawn now (kind headings came or went) are stale: drop them (review round 1).
    for (const key of [...p.more]) {
      if (group.headings ? key === id : key.startsWith(`${id}:`)) p.more.delete(key);
    }
    if (open) {
      if (group.headings) {
        for (const kind of group.kinds) {
          const kid = urgentFoldId(group.source, kind.key);
          const kindOpen = rememberedFold(kid) ?? true;
          const kindBody = `${bodyId}-${slug(kind.key)}`;
          const kindHead = el(
            "button",
            { type: "button", class: "nt-ug-btn", "aria-expanded": String(kindOpen), "aria-controls": kindBody, "data-focus": `${URGENT_PREFIX}${kid}:fold` },
            el("span", { class: "nt-chev", "aria-hidden": "true" }, chevronIcon()),
            el("span", { class: "nt-ug-name" }, kind.name || name),
            el("span", { class: "nt-ug-count is-kind", "aria-label": `${kind.items.length} urgent`, role: "img" }, String(kind.items.length)),
          );
          kindHead.addEventListener("click", () => fold(p, kid, !kindOpen));
          const rows = el("div", { class: "nt-ug-rows", id: kindBody, hidden: !kindOpen });
          // A kind with no name in GROUPS keeps each row's own kind words.
          if (kindOpen) urgentRows(p, rows, kind.items, kid, (item) => build(item, !kind.name));
          body.append(el("div", { class: "nt-ug-kind", "data-kind": kind.key }, el("div", { class: "nt-ug-h nt-ug-h2" }, el("h4", { class: "nt-ug-hx" }, kindHead)), rows));
        }
      } else urgentRows(p, body, group.items, id, (item) => build(item));
    }
    return el(
      "div",
      { class: `nt-ug-src${open ? "" : " is-folded"}`, "data-source": group.source },
      // The disclosure sits in a real heading (review round 1): level 3 under the card's h2, Copy oldest outside it.
      el("div", { class: "nt-ug-h" }, el("h3", { class: "nt-ug-hx" }, head), copy),
      body,
    );
  }

  /** An urgent group's first rows, then "Show N more" naming the next titles (or "Show fewer"), keyed by *key* in p.more. */
  function urgentRows(p: Panel, host: HTMLElement, items: AttentionItem[], key: string, build: (item: AttentionItem) => HTMLElement): void {
    // A group that shrank back to URGENT_ROWS or fewer forgets it was expanded, so no "Show fewer" is left over (review round 1).
    if (items.length <= URGENT_ROWS) p.more.delete(key);
    const expanded = p.more.has(key);
    const { shown, rest, next } = urgentShown(items, expanded);
    host.append(...shown.map(build));
    if (items.length <= URGENT_ROWS) return;
    const more = el(
      "button",
      {
        type: "button",
        class: "nt-ug-more",
        "aria-expanded": String(expanded),
        title: expanded ? "Show only the oldest rows again" : "Show every row in this group",
        "data-focus": `${URGENT_PREFIX}${key}:more`,
      },
      el("span", { class: "nt-ug-more-go" }, expanded ? "Show fewer" : `Show ${rest} more`),
      !expanded && next.length ? el("span", { class: "nt-ug-next" }, ` · ${next.join(", ")}`) : null,
    );
    more.addEventListener("click", () => {
      if (p.more.has(key)) p.more.delete(key);
      else p.more.add(key);
      redrawPanel(p, true);
    });
    host.append(more);
  }


  /**
   * "Urgent now": one compact row per listed urgent item, each with its one action, above the area lines. The rows
   * are this file's own (shell and finish through rowNode), built with the urgent block's place so their panel ids
   * and focus keys never collide with the same item's row in the list. *hidden* is how many urgent items
   * the server counted but did not list (its listing was cut to fit).
   *
   * "From the community" (2026-12-10) is the same block with its own heading and class, drawn above it: its rows
   * build in the same urgent place (no checkbox, "u:" focus keys) and their kind words come from communityKind.
   */
  function urgentBlock(
    p: Panel,
    data: AttentionOverview,
    items: AttentionItem[],
    hidden: number,
    block: { heading: string; cls: string; hid: string; grouped?: boolean } = { heading: "Urgent now", cls: "", hid: "urgent-h", grouped: true },
  ): HTMLElement | null {
    if (!items.length && hidden <= 0) return null;
    // *prefix* false: the row sits under its kind's heading, so it does not name the kind again (2026-12-10).
    const build = (item: AttentionItem, prefix = true): HTMLElement => {
      // A studio title already says its kind ("4 Shorts ready to link"), so it is not named twice (2026-12-10 mockup).
      const withKind: TableItem = prefix && !["studio", "shorts", "videos"].includes(item.source) ? { ...item, kindPrefix: rowKind(item) } : item;
      // A merge in flight keeps its one node in the list (prs.ts re-inserts it there): here the row is a plain line.
      if (item.url && mergingNode(item.url)) {
        return el(
          "div",
          { class: "bh-need attn-row nt-row bh-t-red is-merging", "data-key": `urgent:${item.id}`, "data-id": item.id, "data-tone": item.tone },
          el(
            "div",
            { class: "attn-text" },
            el("span", { class: "bh-dot bh-red", "aria-hidden": "true" }),
            withKind.kindPrefix ? el("span", { class: "nt-kind" }, `${withKind.kindPrefix} · `) : null,
            el("span", { class: "attn-title" }, item.title),
            el("span", { class: "attn-meta" }, "Merging..."),
          ),
          el("div", { class: "nt-cell" }),
        );
      }
      const row = rowNode(p, withKind, data);
      row.querySelectorAll<HTMLElement>(":scope > .attn-text a:not([data-focus])").forEach((link, i) => (link.dataset.focus = `${URGENT_PREFIX}${item.id}:link${i}`));
      // A grouped row (2026-12-10) shows its age at the end of its one meta line, as the mockup does, instead of the
      // Age and Checked line; a post's meta already says how late it is.
      const age = ageText(item);
      const meta = row.querySelector<HTMLElement>(":scope > .attn-text > .attn-meta");
      if (block.grouped && age && meta && item.source !== "social") meta.append(` · ${age}`);
      return row;
    };
    urgentBuild = true;
    try {
      return el(
        "div",
        { class: `nt-urgent${block.cls}${block.grouped ? " nt-ug" : ""} nt-table`, role: "group", "aria-labelledby": `${dismissedId}-${block.hid}` },
        el(
          "div",
          { class: "nt-sub nt-urgent-h", id: `${dismissedId}-${block.hid}` },
          block.heading,
          block.grouped ? el("span", { class: "nt-ug-order" }, " · oldest first") : null,
        ),
        ...(block.grouped ? groupUrgent(items).map((group) => urgentSource(p, data, group, build)) : items.map((item) => build(item))),
        hidden > 0 ? el("p", { class: "meta nt-urgent-more" }, `${hidden} urgent not shown`) : null,
      );
    } finally {
      urgentBuild = false;
    }
  }

  /**
   * The header of a card with nothing pending: one row with the title, "Nothing needs you." (with the Checked time)
   * no tools and no body (the Snoozed and Dismissed bars stay under it, 2026-12-15). It reads nothing of the scope: the
   * Overview uses it when nothing is pending, and an area tab when it is quiet (2026-12-10, see drawTable).
   */
  function emptyHeader(p: Panel, words: string): void {
    const counts = part(p, ".attn-counts");
    counts.textContent = "";
    replaceChildren(part(p, ".attn-tools"), []);
    const top = p.root.querySelector(":scope > .attn-top");
    top?.querySelector(":scope > .nt-empty-line")?.remove();
    const line = el("p", { class: "attn-empty nt-empty-line" }, words);
    top?.insertBefore(line, part(p, ".attn-tools"));
    p.root.classList.add("is-empty");
  }

  // ── the composition bar ───────────────────────────────────────────────────

  function compositionBar(areas: AreaGroup[], data: AttentionOverview, filter: AttentionSource | null): HTMLElement | null {
    const unread = unreadSources(data);
    const segs: HTMLElement[] = [];
    const sources = new Map<AttentionSource, Block>();
    for (const area of areas) for (const entry of area.sources) sources.set(entry.source, entry.block);
    // A source that could not be read still gets a (dashed) segment, even with no rows.
    for (const source of unread) {
      if (!sources.has(source) && (!scope || AREA_OF[source] === scope)) sources.set(source, null as unknown as Block);
    }
    for (const [source, block] of sources) {
      // The same counts as the pills (by_source, with held-by-chat items added), not the listed rows.
      const [u, r, w] = sourcePills(block ?? { source, urgent: 0, review: 0, working: 0 });
      const n = u + r + w;
      const parts: HTMLElement[] = [];
      const bar = (cls: string, count: number) => {
        if (count > 0) parts.push(el("i", { class: cls, style: `flex-grow:${count}` }));
      };
      bar("nt-bar-urgent", u);
      bar("nt-bar-review", r);
      bar("nt-bar-chat", w);
      if (unread.has(source)) bar("nt-bar-unread", Math.max(1, Math.ceil(n / 4)));
      const seg = el(
        "button",
        {
          type: "button",
          class: `nt-seg${filter === source ? " is-on" : ""}${filter && filter !== source ? " is-off" : ""}`,
          style: `flex-grow:${Math.max(n, 1)}`,
          "aria-pressed": String(filter === source),
          "data-focus": `seg:${source}`,
          title: `Show only ${SOURCE_NAMES[source]}`,
          "aria-label": `${SOURCE_NAMES[source]}, ${unread.has(source) && n === 0 ? "not read" : `${n} ${n === 1 ? "item" : "items"}`}${unread.has(source) && n > 0 ? ", could not be read" : ""}. Show only this source`,
        },
        el("span", { class: "nt-seg-lab" }, el("b", {}, SOURCE_NAMES[source]), unread.has(source) && n === 0 ? " not read" : ` ${n}`),
        el("span", { class: "nt-bar" }, ...parts),
      );
      seg.addEventListener("click", () => setFilter(filter === source ? null : source));
      segs.push(seg);
    }
    return segs.length ? el("div", { class: "nt-comp", role: "group", "aria-label": "Needs you by source" }, ...segs) : null;
  }

  // ── the whole table ───────────────────────────────────────────────────────

  const drawTable: TableHooks["draw"] = (p, { data, error, filter, phone }) => {
    current = p;
    // A phone's opened item is a sheet over the page, so a list that does not show has none (Social's own page keeps
    // its item: its post opens over the sheet).
    if (phone && scope !== "social" && p.root.closest("[hidden]")) p.openRow = urgentOpen = null;
    lastData = data;
    pending = null;
    drawing = true;
    quietHere = null;
    const counts = part(p, ".attn-counts");
    const tools = part(p, ".attn-tools");
    const menuWasOpen = reviewMenu?.popover.isOpen() ?? false;
    reviewMenu?.popover.close();
    reviewMenu = null;
    const notes = part(p, ".attn-notes");
    const body = part(p, ".attn-body");
    p.root.classList.add("nt");
    const cards = drawsCards(scope);
    p.root.classList.toggle("nt-cards", cards);
    const at = scope === "ship" ? place : null;
    if (at) p.root.dataset.place = at;
    else delete p.root.dataset.place;
    part(p, ".attn-h").textContent = PLACE_NAMES[at ?? "needs"];
    // The control in hand in Reports, Snoozed or Dismissed: Restore and Wake take their own row away.
    // (A pressed button is off while the server answers, and a browser takes the focus from it then.)
    const active = document.activeElement;
    const inHandHere =
      !at || at === "needs"
        ? null
        : active && active !== document.body
          ? p.root.contains(active) ? (active as HTMLElement) : null
          : p.root.querySelector<HTMLElement>(".nt-fbar-list button:disabled");
    // The one-row empty header (emptyHeader) is drawn again only while nothing is pending.
    p.root.classList.remove("is-empty", "is-quiet");
    p.root.querySelector(":scope > .attn-top > .nt-empty-line")?.remove();
    // A quiet tab lends the "N chats waiting on you" line to its one row; it goes back under the header after.
    const lent = p.root.querySelector<HTMLElement>(":scope > .attn-top > .attn-wait");
    if (lent) p.root.querySelector(":scope > .attn-top")?.after(lent);
    let comp = p.root.querySelector<HTMLElement>(":scope > .nt-comp-slot");
    if (!comp) {
      comp = el("div", { class: "nt-comp-slot" });
      notes.before(comp);
    }
    if (!bulk) bulk = createBulkBar(p);
    // The selection bar lives in the header, in the toolbar's row (2026-11-19): while rows are picked it takes the
    // tools' place (style.css), so nothing below moves when a selection starts or ends.
    const top = p.root.querySelector(":scope > .attn-top");
    for (const mount of [bulk.node, bulk.note, bulk.status]) if (!mount.isConnected) top?.appendChild(mount);
    // The dismissed list's id is this table's own, so two tables drawn at once never share one.
    const hadDismissed = p.root.querySelector<HTMLElement>('.nt-fbar[data-bar="dismissed"]');
    const focusWasInDismissed = !!hadDismissed && hadDismissed.contains(document.activeElement);
    const notesList: Array<Node | null> = [];
    if (error) {
      notesList.push(
        notice(
          data
            ? `Needs you shows the last answer; the refresh failed (${describeError(error)}).`
            : `Needs you could not be read (${describeError(error)}).`,
          "error",
        ),
      );
    }
    if (!data) {
      counts.textContent = "";
      replaceChildren(tools, []);
      replaceChildren(comp, []);
      replaceChildren(notes, notesList);
      replaceChildren(body, [error ? null : el("p", { class: "meta" }, "Reading...")]);
      drawing = false;
      removeSheet();
      master = null;
      // No data: no source is hidden by a filter this draw (fix round 2), so openSource never points at a stale one.
      hiddenByMine = new Set();
      lastFilter = null;
      drawn();
      return;
    }
    if (p.stopReread) notesList.push(el("p", { class: "attn-rereading meta" }, REREADING_WORDS));
    // An unreadable source keeps today's behavior (its rows keep their last answer and say so);
    // here it is one banner at the top of the table.
    // An area tab shows only the lines about sources in that area; a line about no known source
    // (Assignments could not be read, Dismissals could not be read) shows on every tab, so a tab never hides it.
    for (const line of unknownLines(data)) {
      if (scope && line.source && AREA_OF[line.source] !== scope) continue;
      notesList.push(
        line.words.startsWith("Assignments")
          ? el("p", { class: "nt-banner attn-unknown" }, `${line.words}, so every item counts for you until it can. Reload the page to try again.`)
          : line.source
          ? el("p", { class: "nt-banner attn-unknown", "data-source": line.source }, `${line.words} on the last refresh, so its rows may be out of date. It tries again on the next refresh.`)
          : el("p", { class: "nt-banner attn-unknown" }, line.words, ". Its rows keep their last answer."),
      );
    }
    // "N in Needs you" of one repo narrows the source to exactly what it counted (repoPane.ts).
    const repo = filter ? getFilterRepo() : null;
    // The pane's own rule (scope, held items, one copy of an item both lists hold), over the whole answer.
    const counted = repo ? itemsByRepo(attentionView(data).items.filter((item) => !uncounted(item)), getGit().scope) : null;
    const inPane = new Set(counted?.get(repo?.toLowerCase() ?? "")?.map((item) => item.id));
    const inRepo = <T extends AttentionItem>(rows: T[]): T[] => (repo ? rows.filter((item) => inPane.has(item.id)) : rows);
    const repoName = repo ? (repo.split("/")[1] ?? repo) : null;
    if (filter) {
      // The total is this tab's own, as its badge and Review all count.
      const listed = attentionView(data).items.filter((item) => !scope || AREA_OF[item.source] === scope);
      const matching = inRepo(listed.filter((item) => item.source === filter));
      const shownCount = matching.length;
      const what = repo ? `${SOURCE_NAMES[filter]} in ${repoName}` : SOURCE_NAMES[filter];
      // Two filters at once (a source and Assigned to me): one line says what is shown, one Show all clears both.
      const both = !!data.can_chat && assignedOnly(data.me);
      const mineHere = both ? matching.filter((item) => assignedToMe(item, data.me)).length : 0;
      const words = both ? `Assigned to you in ${what}: ${mineHere || "nothing"}` : `Showing ${shownCount} of ${listed.length}`;
      const clear = el(
        "button",
        {
          type: "button",
          class: "attn-chip",
          "data-focus": "filter:clear",
          title: both ? "Show every source and every assignee again" : "Show every source again",
          "aria-label": both ? `${words}. Show all` : `${words}, only ${what}. Show all`,
        },
        both ? `${words} · Show all` : `${words} · ${what} · Show all`,
      );
      clear.addEventListener("click", () => {
        if (both) saveAssignedOnly(data.me, false);
        setFilter(null);
      });
      notesList.push(el("div", { class: "attn-filter" }, clear));
    }
    replaceChildren(notes, notesList);

    // Rows keep their place while the page is open: number the whole answer, drop what left.
    // Alerts seen for the first time are numbered worst first; one numbered already never moves.
    trackRowOrder(worstFirst(attentionView(data).items));
    for (const item of attentionView(data).items) titles.set(item.id, item.title);
    // "Assigned to me" narrows the table to what is the viewer's; the counts stay the server's.
    const mineOnly = data.can_chat && assignedOnly(data.me);
    const mineOf = <T extends AttentionItem>(rows: T[]): T[] => (mineOnly ? rows.filter((item) => assignedToMe(item, data.me)) : rows);
    lastFilter = filter;
    const inScope = attentionView(data).items.filter((item) => !scope || AREA_OF[item.source] === scope);
    const scoped = mineOf(inScope);
    hiddenByMine = new Set(inScope.filter((item) => !scoped.some((mine) => mine.source === item.source)).map((item) => item.source));
    // From the community (2026-12-10): on the Overview its rows are a block of their own above "Urgent now", never an
    // area line; on the Ship tab they are an ordinary source line.
    const community = scope ? [] : inRepo(scoped.filter((item) => item.source === "community" && (!filter || filter === "community")));
    const items = scope ? scoped : scoped.filter((item) => item.source !== "community");
    // Hidden reports keep the GitHub issues line even when no counted issue is left (2026-12-09, review).
    const keep: AttentionSource[] = data.quiet?.length && (!scope || AREA_OF.issues === scope) ? ["issues"] : [];
    const everyArea = buildAreas(items, { keep });
    const areas = filter ? buildAreas(inRepo(items), { only: filter, keep: repo ? [] : keep }) : everyArea;
    // Report rows shown under "Show them" are listed too: one of them may be the opened row.
    const revealed = new Set(
      at || (quietShown() && areas.some((area) => area.sources.some((entry) => entry.source === "issues"))) ? (data.quiet ?? []).map((item) => item.id) : [],
    );
    for (const item of community) revealed.add(item.id);
    const listed = (id: string): boolean => revealed.has(id) || areas.some((area) => area.items.some((item) => item.id === id));
    // The selection follows what is listed here: an item that left, or that this tab or filter does
    // not show, drops out of it, so a bulk action never reaches what the person cannot see.
    // The selection is reconciled against the whole answer, before the tab and filter: switching
    // tab or filtering never unselects an item that still exists, only leaving the list does.
    keepOnly(attentionView(data).items.map((item) => item.id));
    const visible = areas.flatMap((area) => area.items);
    // The open item and the one that holds the focus never go behind Show more: their group opens.
    const focused = document.activeElement?.closest<HTMLElement>(".nc[data-id]");
    const inHand = [p.openRow, focused && p.root.contains(focused) ? focused.dataset.id : null];
    if (cards) for (const group of cardGroups(visible, p.more)) if (group.all.some((item) => inHand.includes(item.id) && !group.shown.includes(item))) p.more.add(group.key);
    const cardList = cards ? cardGroups(visible, p.more) : null;
    const drawnIds = new Set((cardList?.flatMap((group) => group.shown) ?? visible).map((item) => item.id));
    const folded = new Set(visible.filter((item) => !drawnIds.has(item.id)).map((item) => item.id));
    bulk.update(attentionView(data).items, data.can_chat, drawnIds, folded);
    // A message about a row that is no longer listed goes, unless it says something failed: that one moves to the
    // page line, naming the item, until its own time is up.
    const heldMsg = messages.current();
    if (heldMsg && !failed(heldMsg) && !visibleIds(areas).has(heldMsg.id) && !revealed.has(heldMsg.id)) messages.drop();
    // An opened row whose item left the list (or the tab's filter) closes.
    if (p.openRow && !listed(p.openRow)) p.openRow = null;
    if (urgentOpen && !listed(urgentOpen)) urgentOpen = null;
    // A phone sheet's More fold starts closed each time its row opens: a row closed by any path forgets its fold.
    for (const id of [...moreOpen]) if (![p.openRow, urgentOpen].includes(id)) moreOpen.delete(id);
    // Open: every area and source, in the fixed order; the last ones fold only when the list would run
    // past the screen. A person's own open or closed choice always wins.
    // The Overview of a wide page splits its areas into columns; an area tab holds one area, so it never does.
    const wanted = scope ? 1 : columnCount(measure(body), drawnCols);
    drawnCols = wanted;
    if (!widthWatch && typeof ResizeObserver !== "undefined") {
      widthWatch = new ResizeObserver(() => {
        if (current && !scope && columnCount(measure(body), drawnCols) !== drawnCols) redrawPanel(current, true);
      });
      widthWatch.observe(body);
    }
    const scopeKey = scope ?? "overview";
    const flat = scope !== null;
    // Areas are placed across every column the width allows (so a filter that hides areas never changes the
    // placement); the table draws as many columns as the placement uses.
    const placeSplit = flat ? 1 : wanted;
    const areaKey = areas.map((area) => area.id).join(",");
    let placed = placements.get(scopeKey);
    if (!placed || placed.split !== placeSplit) {
      // The column count changed (or this is the first draw): place everything.
      const cols = assignColumns(
        areas.map((area) => placeLines(area)),
        placeSplit,
      );
      placed = { key: areaKey, split: placeSplit, of: new Map(areas.map((area, i) => [area.id, cols[i] ?? 0])) };
      placements.set(scopeKey, placed);
    } else if (placed.key !== areaKey) {
      // An area appeared or left: every area still present keeps its column, a gap stays where one left,
      // and a new area goes in the column with the fewest lines (the same rule).
      const kept = new Map<DomainId, number>();
      const lines = Array.from({ length: placeSplit }, () => 0);
      for (const area of areas) {
        const col = placed.of.get(area.id);
        if (col !== undefined) {
          kept.set(area.id, col);
          lines[col] = (lines[col] ?? 0) + placeLines(area);
        }
      }
      for (const area of areas) {
        if (kept.has(area.id)) continue;
        const col = lines.indexOf(Math.min(...lines));
        kept.set(area.id, col);
        lines[col] = (lines[col] ?? 0) + placeLines(area);
      }
      placed = { key: areaKey, split: placeSplit, of: kept };
      placements.set(scopeKey, placed);
    }
    const columnOf = (id: DomainId): number => placed.of.get(id) ?? 0;
    const split = areas.length <= 1 ? 1 : Math.max(1, ...areas.map((area) => columnOf(area.id) + 1));
    // The Overview opens every area and no source, and a viewer's saved choice wins. An area tab starts every source
    // closed and keeps only this visit's opens and closes (2026-12-11: the owner starts from the parent rows).
    const defaults = scope ? null : defaultOpenIds(areas);
    const openOf = cards
      ? () => true
      : scope
      ? (id: string) => visitOpen.get(id) ?? false
      : (id: string) => rememberedFold(id) ?? defaults?.get(id) ?? false;
    // A closed line with an urgent item not seen open yet gets a "new" marker; nothing reopens.
    newMarks = markNewUrgent(
      [
        ...everyArea.map((area) => ({ id: areaFoldId(area.id), items: area.items })),
        ...everyArea.flatMap((area) => area.sources.map((entry) => ({ id: entry.block.id, items: entry.block.items }))),
      ],
      openOf,
    );
    const view = attentionView(data);
    const dismissed = mineOf(view.dismissed).filter(
      (item) => (!filter || item.source === filter) && (!scope || AREA_OF[item.source] === scope),
    );
    const unread = unreadSources(data);
    const unreadHere = (filter ? [filter] : scope ? sourcesOfArea(scope) : [...unread]).filter((source) => unread.has(source));

    // Today's counts: by the server's rule (by_source) for the whole list and for an area tab, never
    // from the rows, which the server may have cut to fit the page.
    if (scope) {
      const area = areaCounts(scope);
      const working = everyArea.reduce((sum, a) => sum + a.working, 0);
      const urgent = area?.urgent ?? everyArea.reduce((sum, a) => sum + a.urgent, 0);
      const review = area?.review ?? everyArea.reduce((sum, a) => sum + a.review, 0);
      counts.textContent = urgent + review + working ? countsText(urgent, review, working) : "";
    } else {
      // The Overview's card no longer repeats the total (2026-12-09): the page header carries it.
      counts.textContent = "";
    }
    // The dismissed items are the Dismissed bar under the lines (2026-12-15; a "N dismissed" link before), closed on
    // every page load, absent when nothing is dismissed.
    if (!dismissed.length && p.dismissedOpen) {
      // The last dismissed item was restored with the bar open: the bar is gone, so the open state resets and
      // focus (which sat on the Restore button) goes to the card heading.
      p.dismissedOpen = false;
      const heading = part(p, ".attn-h");
      heading.tabIndex = -1;
      if (focusWasInDismissed || !document.activeElement || document.activeElement === document.body) heading.focus();
    }
    const cut = filter ? sourceCut(filter) : scope ? areaCut(scope) : (data.more ?? 0);
    // Expand urgent and Collapse all act on what is listed (the filtered areas), never on a hidden area or source.
    const allIds = (): void => {
      // The grouped Urgent now's headings that are drawn (review round 1): read from their marks, "u:<key>:fold".
      for (const node of p.root.querySelectorAll<HTMLElement>(".nt-ug .nt-ug-btn[data-focus]")) {
        const key = (node.dataset.focus ?? "").replace(URGENT_PREFIX, "").replace(/:fold$/, "");
        if (key.startsWith("urgent:")) saveFold(key, false);
      }
      for (const area of areas) {
        saveFold(areaFoldId(area.id), false);
        for (const entry of area.sources) setOpen(entry.block.id, false);
      }
    };
    // The master Review all: every reviewable item now listed (the Assigned to me and source filters already applied),
    // one chat per safe group (home alone, units alone beside outside text, the rest together).
    const listedReviewable = data.can_chat ? reviewable(p, areas.flatMap((area) => area.items)) : [];
    const reviewGroupsNow = reviewGroups(listedReviewable);
    const reviewTotal = reviewGroupsNow.reduce((sum, group) => sum + group.length, 0);
    const masterReview = reviewTotal
      ? marked(
          toolButton(`Review all ${reviewTotal}`, listCheckIcon(), {
            kind: "primary",
            title:
              `${reviewGroupsNow.length === 1 ? "Opens 1 chat" : `Opens ${reviewGroupsNow.length} chats`} that read ${reviewTotal} ${reviewTotal === 1 ? "item" : "items"} and report one root cause per item. ` +
              `One chat per safe group: home security items always get their own. It changes nothing.`,
            onClick: (node) => reviewEverything(p, reviewGroupsNow, node, node.closest<HTMLElement>(".attn-tools") ?? node),
          }),
          "tool:review-all",
        )
      : null;
    const blocks = cards && data.can_chat ? areas.flatMap((area) => area.sources.map((entry) => entry.block)) : [];
    reviewMenu = masterReview ? reviewSplit(p, masterReview, listedReviewable, blocks) : null;
    // The Overview board's Review all (fix round 1, 2026-12-11): the board counts every item, and the list's
    // "Assigned to me" switch and source filter sit in its hidden holder, so the board's offer is built from the
    // unfiltered items. The list's own button above keeps following both filters.
    const boardItems = mineOnly || filter
      ? buildAreas(scope ? inScope : inScope.filter((item) => item.source !== "community"), { keep }).flatMap((area) => area.items)
      : areas.flatMap((area) => area.items);
    const boardGroups = data.can_chat ? reviewGroups(reviewable(p, boardItems)) : [];
    const boardTotal = boardGroups.reduce((sum, group) => sum + group.length, 0);
    master = boardTotal
      ? {
          total: boardTotal,
          title:
            `${boardGroups.length === 1 ? "Opens 1 chat" : `Opens ${boardGroups.length} chats`} that read ${boardTotal} ${boardTotal === 1 ? "item" : "items"} and report one root cause per item. ` +
            `One chat per safe group: home security items always get their own. It changes nothing.`,
          run: (opener, host) => reviewEverything(p, boardGroups, opener, host),
        }
      : null;
    const collapseTool = marked(toolButton("Collapse all", chevronsUpIcon(), {
      title: "Close every area and source",
      onClick: () => {
        allIds();
        redrawPanel(p, true);
      },
    }), "tool:collapse");
    // The Overview's Collapse all is an icon button (same title and name); style.css hides its words there.
    if (!scope) collapseTool.classList.add("nt-ico");
    // A card list counts its own tab's items, and offers the filter only when it has some or the filter is on.
    const offersMine = !cards || assignedOnly(data.me) || inScope.some((item) => assignedToMe(item, data.me));
    const mine = offersMine ? assignedSegment(cards ? inScope : attentionView(data).items, data.me, data.can_chat, () => redrawPanel(p, true)) : null;
    if (cards) replaceChildren(tools, [mine, masterReview ? (reviewMenu?.node ?? masterReview) : null]);
    else replaceChildren(tools, [
      ...(masterReview ? [reviewMenu?.node ?? masterReview] : []),
      mine,
      // The same buttons in both modes (2026-11-18): with nothing listed they stay, disabled, so the toolbar never moves.
      // The Overview has no Expand urgent (2026-12-09): its urgent block already names every urgent item.
      scope ? marked(toolButton("Expand urgent", chevronsDownIcon(), {
            title: "Open every area that has an urgent item and leave the others as they are",
            onClick: () => {
              // An area tab (the only place with this tool since 2026-12-09): in an area with an
              // urgent item its urgent sources open and the others close (2026-11-18).
              for (const area of areas) {
                if (area.urgent <= 0) continue;
                saveFold(areaFoldId(area.id), true);
                for (const entry of area.sources) setOpen(entry.block.id, entry.block.urgent > 0);
              }
              redrawPanel(p, true);
            },
          }), "tool:expand") : null,
      collapseTool,
    ]);
    // Opened after it is in the page, so it can sit in the top layer under its arrow.
    if (menuWasOpen) reviewMenu?.popover.open();
    if (!cards && !areas.length) for (const b of tools.querySelectorAll<HTMLButtonElement>(".btn")) b.disabled = true;
    // The strip keeps every source while Assigned to me is on: it counts the server's way, not the narrowed rows.
    const stripAreas = mineOnly ? buildAreas(attentionView(data).items.filter((item) => !scope || AREA_OF[item.source] === scope), {}) : everyArea;
    replaceChildren(comp, [cards ? null : compositionBar(stripAreas, data, filter)]);

    let table: HTMLElement | null = null;
    if (cardList) {
      if (visible.length) table = el("div", { class: "nt-table nc-list", role: "group", "aria-label": "Needs you" }, ...cardList.map((group) => cardGroupNode(p, group, data)));
    } else if (areas.length) {
      const head = el(
        "div",
        { class: "nt-head", "aria-hidden": "true" },
        el("span", {}),
        el("span", {}),
        el("span", {}, "What"),
        el("span", {}, "Age"),
        el("span", {}, "Checked"),
        el("span", {}, "Action"),
      );
      const groups = flat
        ? areas.flatMap((area) =>
            area.sources.map((entry) => sourceNode(p, area, entry, openOf(entry.block.id), data, unread.has(entry.source))),
          )
        : areas.map((area) => areaNode(p, area, openOf(areaFoldId(area.id)), openOf, data, unread));
      if (split > 1) {
        // Each area keeps the column it was placed in (the fewest lines so far when it was placed); every
        // column is its own table section with its own header row, in DOM order column by column.
        const columns = Array.from({ length: split }, (_, col) => {
          const mine = areas.flatMap((area) => (columnOf(area.id) === col ? [area] : []));
          // A column whose areas all left stays as a blank spacer of the same width (nothing else moves):
          // no header row, and nothing for assistive technology.
          if (!mine.length) return el("div", { class: "nt-col is-empty", "aria-hidden": "true", "data-col": String(col) });
          return el(
            "div",
            {
              class: "nt-col",
              role: "group",
              "aria-label": `Needs you, column ${col + 1} of ${split}: ${mine.map((area) => area.label).join(", ")}`,
              "data-col": String(col),
            },
            head.cloneNode(true),
            ...groups.filter((_, i) => columnOf(areas[i]!.id) === col),
          );
        });
        table = el(
          "div",
          { class: "nt-table is-cols", role: "group", "aria-label": "Needs you", style: `--nt-n:${split}` },
          ...columns,
        );
      } else {
        table = el("div", { class: `nt-table${flat ? " is-flat" : ""}`, role: "group", "aria-label": "Needs you" }, head, ...groups);
      }
    }
    const empty = (): HTMLElement | null => {
      if (unreadHere.length) {
        // An unread source is not an empty one: say what could not be read, never "Nothing needs you".
        const names = sourceList(unreadHere);
        return el(
          "p",
          { class: "attn-empty attn-empty-unread" },
          filter || scope
            ? `Could not read ${names}.`
            : `Nothing else needs you, but ${names} could not be read, so ${unreadHere.length > 1 ? "they" : "it"} may be missing items.`,
        );
      }
      if (cards) {
        const words = emptyWords({
          mine: mineOnly && inRepo(inScope).some((item) => !filter || item.source === filter),
          source: filter,
          repo: repoName,
          cut,
          staleAt: error ? clock(data.read_at) : null,
          unsure: unknownLines(data).some((line) => !line.source),
        });
        return el("p", { class: "attn-empty" }, words);
      }
      if (mineOnly && !areas.length) return filter ? null : el("p", { class: "attn-empty" }, "Nothing is assigned to you.");
      if (!(view.empty || filter || scope)) return null;
      return el(
        "p",
        { class: "attn-empty" },
        ...(view.empty && !filter && !scope && data.unknown.length === 0
          ? [checkIcon(), emptyText(data.read_at)]
          : [repoName ? `Nothing from ${repoName} needs you.` : "Nothing needs you."]),
      );
    };
    // The Overview (2026-12-09): the urgent block on top, then the area lines under their own label, and one footer
    // row with "N more not shown" and the dismissed link.
    // Only what counts for the viewer: an item another admin has, or one a chat is working on, stays in the list below.
    // A late community row is urgent but sits in its own block, so it is neither repeated nor counted as hidden here.
    const urgentHere = (item: AttentionItem): boolean => item.tone === "urgent" && item.source !== "community" && !notCounted(item, data.me);
    const shownUrgent = scope ? [] : visible.filter(urgentHere);
    const listedUrgent = attentionView(data).items.filter(urgentHere).length;
    // An older answer has no by_source.
    const communityUrgent = data.counts.by_source?.community?.urgent ?? 0;
    const urgentHidden =
      !scope && !filter && !mineOnly && (data.more ?? 0) > 0 ? Math.max(0, view.urgent - listedUrgent - communityUrgent) : 0;
    const urgentNode = scope ? null : urgentBlock(p, data, shownUrgent, urgentHidden);
    const communityNode = community.length
      ? urgentBlock(p, data, community, 0, { heading: "From the community", cls: " nt-comm", hid: "comm-h", grouped: false })
      : null;
    // With no card at all, the empty line itself says how many were left out.
    const moreLine = cut && !(cards && !visible.length && !unreadHere.length) ? el("p", { class: "attn-more meta" }, `${cut} more not shown`) : null;
    const foot = !scope && moreLine ? el("div", { class: "nt-foot" }, moreLine) : moreLine;
    const nothing = !scope && view.empty && !areas.length && !filter && !mineOnly && !unreadHere.length && data.unknown.length === 0;
    // A quiet area tab (2026-12-10) is one row too, only when nothing could be hiding there: no refresh error, no source
    // filter, no row of the area even with Assigned to me off (so the row never hides that toggle while it hides rows,
    // and a row held by a working chat counts as a row), no hidden reports line, no unread source and no unknown-lines
    // banner for the area, and nothing cut. Otherwise the tab keeps its full card.
    const quiet =
      !cards &&
      !!scope &&
      !error &&
      !filter &&
      !keep.length &&
      cut === 0 &&
      !unreadHere.length &&
      !unknownLines(data).some((line) => !line.source || AREA_OF[line.source] === scope) &&
      !attentionView(data).items.some((item) => AREA_OF[item.source] === scope);
    if (nothing || quiet) {
      emptyHeader(p, nothing ? emptyText(data.read_at) : "Nothing needs you.");
      if (quiet) {
        p.root.classList.add("is-quiet");
        // The chats-waiting line sits in the one row after the words, never on a row of its own.
        const wait = p.root.querySelector<HTMLElement>(":scope > .attn-wait");
        if (wait && top) top.insertBefore(wait, part(p, ".attn-tools"));
      }
      replaceChildren(comp, []);
    }
    // The focus on a grouped urgent control (a kind heading, a Show more line) whose group this answer no longer draws
    // goes to its source's heading instead of the page body (review round 1).
    const ugFocus = (document.activeElement as HTMLElement | null)?.closest?.<HTMLElement>(".nt-ug [data-focus]")?.dataset.focus ?? "";
    // The same for "Mark all N reviewed", which this answer may no longer draw (fewer than two digests left to tick):
    // the first digest row's own Mark reviewed, else the GitHub issues group button (review round 1, 2026-12-12).
    const markAllFocus = (document.activeElement as HTMLElement | null)?.dataset?.focus === "issues:mark-all";
    // The bars under the lines (2026-12-15, q5-A): Reports hidden, Snoozed, Dismissed. A quiet tab or an empty
    // Overview still draws Snoozed and Dismissed, so Wake and Restore never vanish. The counts are the server's totals
    // (rows the size budget cut included) when nothing here narrows the list, else the rows drawn.
    const tz = homeTz();
    pruneSnoozeDrafts(data.items.map((item) => item.id));
    const redraw = (): void => redrawPanel(p, true);
    const allSnoozed = data.snoozed ?? [];
    const snoozed = mineOf(allSnoozed).filter((item) => (!filter || item.source === filter) && (!scope || AREA_OF[item.source] === scope));
    const narrowed = !!scope || !!filter || mineOnly;
    // A card list with nothing pending and nothing that could hide an item: the calm card, and over it only
    // Assigned to me while it is on.
    const calm = cards && !visible.length && !error && !filter && cut === 0 && !unreadHere.length && !inScope.length && !unknownLines(data).some((line) => !line.source || AREA_OF[line.source] === scope);
    if (calm) replaceChildren(tools, [mine]);
    if (at && at !== "needs") {
      // Whole lists: neither the source filter nor Assigned to me narrows them, as neither control shows here.
      const ship = (rows: AttentionItem[]): AttentionItem[] => rows.filter((item) => AREA_OF[item.source] === scope);
      const rows = at === "reports" ? (data.quiet ?? []) : ship(at === "snoozed" ? allSnoozed : view.dismissed);
      const list =
        at === "reports"
          ? reportCards(p, data, true)
          : at === "snoozed"
            ? snoozedBar(p, rows, rows.length, tz, redraw, Date.now(), true)
            : dismissedBar(p, rows, rows.length, tz, redraw, Date.now(), true);
      if (list && at !== "reports") addIcons([list], rows);
      counts.textContent = "";
      replaceChildren(tools, []);
      replaceChildren(body, [el("div", { class: "nt-page-msg", role: "status", "aria-live": "polite" }), list ?? el("p", { class: "attn-empty" }, NONE_IN[at])]);
      bulk.settle();
      drawing = false;
      syncSheet(p);
      sweepReaders();
      const held = messages.current();
      if (held && !p.root.querySelector(".nt-panel-msg:not(:empty)") && !sheet) paintMessage(p, held, null);
      if (inHandHere)
        queueMicrotask(() => {
          if (document.activeElement && document.activeElement !== document.body) return;
          // Its own row's button again, else the heading: never another row's, which Enter would press.
          const key = inHandHere.dataset.focus;
          const again = key ? body.querySelector<HTMLElement>(`[data-focus="${CSS.escape(key)}"]`) : null;
          const heading = part(p, ".attn-h");
          heading.tabIndex = -1;
          (again ?? heading).focus({ preventScroll: true });
        });
      drawn();
      return;
    }
    const reports = cards && AREA_OF.issues === scope && !repo && (!filter || filter === "issues");
    const barNodes = at ? [] : [
      nothing || quiet ? null : reports ? reportCards(p, data) : cards ? null : reportsBar(p),
      snoozedBar(p, snoozed, barCount(snoozed.length, data.snoozed_total, narrowed), tz, redraw),
      dismissedBar(p, dismissed, barCount(dismissed.length, data.dismissed_total, narrowed), tz, redraw),
    ].filter((node): node is HTMLElement => !!node);
    if (cards) {
      // The snoozed and dismissed rows wear the card's icon too.
      addIcons(barNodes, [...snoozed, ...dismissed]);
    }
    const bars = barNodes.length ? el("div", { class: "nt-fbars" }, ...barNodes) : null;
    replaceChildren(body, [
      el("div", { class: "nt-page-msg", role: "status", "aria-live": "polite" }),
      communityNode,
      urgentNode,
      (communityNode || urgentNode) && table ? el("div", { class: "nt-sub nt-lines-h" }, "To review, by area") : null,
      // The community block alone is not an empty page: no "Nothing needs you" under it, unless a source was unread.
      nothing || quiet ? null : calm ? calmCard(clock(data.read_at)) : (table ?? (communityNode && !unreadHere.length ? null : empty())),
      nothing || quiet ? null : foot,
      bars,
    ]);
    const ugSource = /^u:urgent:([^:]+):/.exec(ugFocus)?.[1];
    if (ugSource && !p.root.querySelector(`[data-focus="${CSS.escape(ugFocus)}"]`)) {
      p.root.querySelector<HTMLElement>(`[data-focus="${CSS.escape(`${URGENT_PREFIX}${urgentFoldId(ugSource as AttentionSource)}:fold`)}"]`)?.focus({ preventScroll: true });
    }
    if (markAllFocus && !p.root.querySelector('[data-focus="issues:mark-all"]')) {
      // The Ship tab has no bars, so the heading takes a focus with no card left to go to.
      const heading = at ? p.root.querySelector<HTMLElement>(".attn-h") : null;
      if (heading) heading.tabIndex = -1;
      const issues = p.root.querySelector<HTMLElement>(cards ? ".nc-list" : '.nt-source[data-source="issues"]');
      (
        issues?.querySelector<HTMLElement>('.nt-row[data-kind="issue-checklist"] [data-focus$=":act"]') ??
        issues?.querySelector<HTMLElement>(cards ? ".nt-toggle" : ":scope > .nt-grp-head > .nt-grp-btn") ??
        (cards ? p.root.querySelector<HTMLElement>('[data-focus="bar:reports"]') : null) ??
        heading
      )?.focus({ preventScroll: true });
    }
    syncPicks(p.root);
    bulk.settle();
    drawing = false;
    syncSheet(p);
    // Readers and Take it on result lines of rows that closed or left the list let go (issueReader.ts).
    sweepReaders();
    // A closed row's message shows in the page's line (an opened row's was drawn with its panel).
    const held = messages.current();
    if (held && !p.root.querySelector(".nt-panel-msg:not(:empty)") && !sheet) paintMessage(p, held, null);
    void phone;
    drawn();
  };

  return {
    hooks: { draw: drawTable, shell, finish, message: (p, id, line) => messages.set(p, id, line) },
    redraw: () => {
      if (current) redrawPanel(current, true);
    },
    closeSheet: () => {
      if (!sheet || !current) return;
      removeSheet();
      current.openRow = urgentOpen = null;
      redrawPanel(current, true);
    },
    dispose: () => {
      messages.stop();
      widthWatch?.disconnect();
      widthWatch = null;
      reviewMenu?.popover.close();
      reviewMenu = null;
      bulk?.stop();
      bulk?.node.remove();
      bulk = null;
      removeSheet();
    },
    openSource: (source, id) => {
      if (!scope || AREA_OF[source] !== scope) return false;
      // No item asked for and the source was not read in full (the Overview's unread cell): the banner explains it.
      const unread = id === undefined ? current?.root.querySelector<HTMLElement>(`.attn-unknown[data-source="${source}"]`) : null;
      if (unread) {
        unread.tabIndex = -1;
        unread.scrollIntoView?.({ block: "start" });
        unread.focus({ preventScroll: true });
        return false;
      }
      let asked = false;
      if (drawsCards(scope) && current) {
        const host = current.root;
        const here = (lastData ? attentionView(lastData).items : []).filter((item) => AREA_OF[item.source] === scope);
        asked = here.some((item) => item.id === id);
        const items = here.filter((item) => (asked ? item.id === id : item.source === source));
        const find = (): HTMLElement | undefined =>
          [...host.querySelectorAll<HTMLElement>(".nc-list .nt-row")].find((row) => items.some((item) => item.id === row.dataset.id));
        // An asked item behind its heading's "Show N more" opens that heading; one in sight changes nothing.
        const key = asked
          ? !find() && cardGroups(here, current.more).find((group) => group.all.some((item) => item.id === id))?.key
          : find()?.closest<HTMLElement>(".nc-group")?.dataset.group;
        if (key) {
          current.more.add(key);
          redrawPanel(current, true);
        }
        const row = find();
        const target = row?.querySelector<HTMLElement>(".nt-toggle") ?? (source === "issues" && !asked ? host.querySelector<HTMLElement>('[data-focus="bar:reports"]') : null);
        if (target) {
          (row ?? target).scrollIntoView?.({ block: asked ? "center" : "start" });
          // Pressed with a mouse or a finger too, the row shows its focus ring: it says which item was asked for.
          target.focus({ preventScroll: true, ...(asked ? { focusVisible: true } : {}) });
          return true;
        }
      }
      for (const other of sourcesOfArea(scope)) visitOpen.set(`attn.${other}`, other === source);
      if (current) redrawPanel(current, true);
      const root = current?.root;
      const line = root?.querySelector<HTMLElement>(`.nt-source[data-source="${source}"]`);
      const head = line?.querySelector<HTMLElement>(".nt-grp-btn");
      if (line && head) {
        line.scrollIntoView?.({ block: "start" });
        head.focus({ preventScroll: true });
        return true;
      }
      // No line for the source (fix round 1, 2026-12-11): point at what explains it, never leave the focus behind.
      // "Assigned to me" hiding every row of it (or the asked item), else a source filter showing another source, else its unread
      // banner, else the list's heading. Nothing here changes a filter.
      const why =
        (asked || hiddenByMine.has(source) ? root?.querySelector<HTMLElement>('[data-focus="view:mine"]') : null) ??
        (lastFilter && lastFilter !== source ? root?.querySelector<HTMLElement>('[data-focus="filter:clear"]') : null) ??
        root?.querySelector<HTMLElement>(`.attn-unknown[data-source="${source}"]`) ??
        root?.querySelector<HTMLElement>("#needs-you-h, .attn-h");
      if (why) {
        if (!why.matches("button, a, [tabindex]")) why.tabIndex = -1;
        why.scrollIntoView?.({ block: "start" });
        why.focus({ preventScroll: true });
      }
      return false;
    },
    reviewAll: () => master,
    onDraw: (listener) => {
      drawListeners.add(listener);
      return () => drawListeners.delete(listener);
    },
    setPlace: (next) => {
      if (place === next) return;
      place = next;
      if (current && scope === "ship") redrawPanel(current, true);
    },
    setArea: (area) => {
      if (scope === area) return;
      scope = area;
      if (current) redrawPanel(current, true);
    },
  };
}
