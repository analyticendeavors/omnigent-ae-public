// The Admin Center's Needs you panel (2026-11-03, Admin Center v1.5 phase 1).
//
// Why: what needs the owner was split over cards. Git's list was built in the browser, Box
// health's on the server, and nothing could add them up. The server now does (`GET
// /v1/ae/attention`, ae_omni_policies/attention.py); this panel lists every item once, at the
// top of the page, and each card keeps its numbers and a line that opens the panel filtered to
// it (attentionStore.ts).
//
// Two levels of folding keep the panel from growing to a screenful of rows: one line per
// source (Git repos, Box health), then one per kind inside it (Failing PRs, Alerts to fix,
// Storage, ...), with at most three rows under a kind (one on a phone) and a "Show N more"
// button. On open only a source with an urgent item opens, and inside it only the urgent
// kinds; on a phone only the first urgent source. Open or closed is remembered per line with
// fold.ts (browser storage, a convenience only), and a line that gains an urgent item it has
// not shown before opens again by itself, so a remembered "closed" never hides something new.
//
// 2026-11-14 (concept D2): the Admin Center page draws this list as a table (needsTable.ts) instead of
// the tree below. This file still loads, counts and acts (Review, Fix, Merge, Dismiss, Clean up and their
// dialogs); when `activateAttention` is given `table` hooks it hands the drawing to them and builds each
// row with the table's frame, so the buttons and the Merge confirm are the same ones. Called without
// hooks (the tests, and any older caller) it draws the tree as before. Hide for me no longer removes a
// hidden card's items from the list (attentionView.ts, buildBlocks): hiding hides only the card.
//
// The groups are a WAI-ARIA tree: role="tree", each source and kind a treeitem with
// aria-expanded, each kind's rows a group, one roving tab stop, and the arrow keys.
//
// Rows are the flat `.bh-need` rows of the Box health card inside one `.bh-todo` surface per
// kind. Review opens a chat briefed on the item (a 409 slots_full asks first), Fix (2026-11-05)
// opens a chat that changes what the item needs after a confirm that states the approval it
// will meet, a ready pull request gets a Merge button that opens the Your move confirm
// (prs.ts) under its row, Dismiss takes a reason and says when the item comes back, and a Box
// item keeps the card's own Clean up confirm.
//
// The panel has no timer. It reads when it opens, when the page gets focus, when the page's
// refresh button runs and once after the Git and Box cards finish a read; each changed answer
// redraws the tree. An open Merge confirm survives those redraws: its card is read again once
// it is 60 seconds old, never dropped, and a confirm that cannot stay open says so.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { insertBefore, onArea } from "./areas";
import {
  type AttentionChatAction,
  type AttentionItem,
  type AttentionOverview,
  type AttentionSource,
  type SharedSource,
  type AttentionBatchTarget,
  type ComplianceReport,
  type PrCard,
  type SlotsFull,
  describeError,
  dismissAttention,
  assignedElsewhere,
  notForYou,
  heldByWorkingChat,
  fetchAttention,
  fetchCompliance,
  fetchPrCard,
  fetchYourMove,
  restoreAttention,
  slotsFullOf,
  startAttentionBatch,
  startAttentionChat,
  startAttentionReviewMany,
  updateBranchPr,
} from "./api";
import {
  getAttention,
  getFilter,
  attentionChanged,
  type HomeInvestigator,
  onAttention,
  resetAttention,
  setAttention,
  setFilter,
  setHomeInvestigator,
  setRereader,
  SOURCE_NAMES,
  uncounted,
  viewerLogin,
} from "./attentionStore";
import { openCleanup } from "./boxHealth";
import { deferForMenuPress, endPress, holdRowMenu, rowMenu } from "./cards";
import { openDialog } from "./dialog";
import { announce, button, el, flash, notice, replaceChildren } from "./dom";
import { sayInRow } from "./rowMessages";
import { attentionView } from "./attentionView";
import { onCardState } from "./cardState";
import { inPlainWords } from "./needsCards";
import { rememberedFold, saveFold } from "./fold";
import {
  checkIcon,
  chevronIcon,
  chevronsDownIcon,
  chevronsUpIcon,
  dotsIcon,
  eyeOffIcon,
  gitMergeIcon,
  listCheckIcon,
  messageIcon,
  pencilIcon,
  inboxIcon,
  refreshIcon,
  restoreIcon,
  skipIcon,
  terminalIcon,
  toolIcon,
} from "./icons";
import { forgetHistory } from "./historyCache";
import { isTaking, takeOn } from "./issueReader";
import { changePlan, registerPlanButton, resetPosts } from "./needsPost";
import { copyText } from "./lot";
import { type MessageSink, openOrShow } from "./openLink";
import {
  type MergeHooks,
  claimUpdate,
  confirmIsOpen,
  dropConfirm,
  isUpdating,
  keepConfirm,
  mergingNode,
  openConfirm,
  releaseUpdate,
  urlKey,
} from "./prs";
import { confirmStart, holdWhileStarting, NOT_CONFIRMED, resetStarts, StartAbandoned, StartPending, startVerdict, STILL_STARTING, StartUnconfirmed } from "./startConfirm";
import { fixedCount, getGit, listedPull, repoOfUrl } from "./gitStore";
import { registerRefresh } from "./tiles";
import { counts as yourMoveCounts } from "./yourMove";

/** Most items one Review all takes (the server's BATCH_MAX in labels.py). */
export const BATCH_MAX = 20;
/** Rows shown under a kind before "Show N more": three, one on a phone. */
export const ROWS_SHOWN = 3;
export const ROWS_SHOWN_PHONE = 1;
/** How long the Undo toast stays after a dismissal. */
export const UNDO_MS = 8_000;

/** The Investigate button's note on a home security row: read-only, nothing is changed. */
export const INVESTIGATE_HINT =
  "Open a chat that checks this alert and posts a verdict. It archives, mutes and blocks nothing.";
/** The page's phone breakpoint (style.css `@media (pointer: coarse), (max-width: 520px)`). */
const PHONE_QUERY = "(max-width: 520px)";
const DAY = 86_400_000;
const SEEN_KEY = "attn.seen.";

// ── the groups ──────────────────────────────────────────────────────────────

export interface GroupSpec {
  key: string;
  name: string;
  kinds: string[];
}

/** The kinds inside each source, in the order they show when equally urgent. */
export const GROUPS: Record<AttentionSource, GroupSpec[]> = {
  git: [
    { key: "accounts", name: "Accounts and repos that could not be read", kinds: ["account", "repo-error"] },
    { key: "sweep", name: "Sweep", kinds: ["sweep"] },
    { key: "alerts-fix", name: "Alerts to fix", kinds: ["alerts-fix"] },
    { key: "pr-failing", name: "Failing PRs", kinds: ["pr-failing"] },
    { key: "pr-ready", name: "Ready to merge", kinds: ["pr-ready"] },
    { key: "pr-update", name: "Behind or blocked", kinds: ["pr-update"] },
    { key: "alerts-stuck", name: "Alerts open after fix", kinds: ["alerts-stuck"] },
    { key: "branch", name: "Old branches", kinds: ["branch"] },
  ],
  "git-mine": [
    { key: "accounts", name: "Accounts and repos that could not be read", kinds: ["account", "repo-error"] },
    { key: "sweep", name: "Sweep", kinds: ["sweep"] },
    { key: "alerts-fix", name: "Alerts to fix", kinds: ["alerts-fix"] },
    { key: "pr-failing", name: "Failing PRs", kinds: ["pr-failing"] },
    { key: "pr-ready", name: "Ready to merge", kinds: ["pr-ready"] },
    { key: "pr-update", name: "Behind or blocked", kinds: ["pr-update"] },
    { key: "alerts-stuck", name: "Alerts open after fix", kinds: ["alerts-stuck"] },
    { key: "branch", name: "Old branches", kinds: ["branch"] },
  ],
  box: [
    { key: "heat-cpu-memory", name: "Heat, CPU and memory", kinds: ["heat", "cpu", "memory"] },
    { key: "storage", name: "Storage", kinds: ["mount"] },
    { key: "temp", name: "Temp folders and leftovers", kinds: ["temp", "litter", "docker"] },
    { key: "scan", name: "Cleanup scan", kinds: ["scan"] },
    { key: "container", name: "Containers", kinds: ["container"] },
    { key: "units", name: "Failed units", kinds: ["units"] },
    { key: "readings", name: "Monitor and readings", kinds: ["guard", "unread", "stale"] },
  ],
  host: [{ key: "host", name: "Not connected", kinds: ["host-failed"] }],
  home: [
    { key: "home-alarms", name: "Firewalla alarms", kinds: ["home-alarm"] },
    { key: "home-alerts", name: "Sentinel alerts", kinds: ["home-alert"] },
  ],
  cost: [{ key: "cost-over", name: "Over target", kinds: ["cost-over"] }],
  databricks: [{ key: "credit", name: "Credit used up", kinds: ["credit-over"] }],
  secrets: [
    {
      key: "secrets-broken",
      name: "Missing, expired or refused keys",
      kinds: ["secret-missing", "secret-expired", "secret-refused"],
    },
    { key: "secrets-soon", name: "Keys expiring soon", kinds: ["secret-soon"] },
  ],
  vault: [
    { key: "vault-expiry", name: "Expired or expiring secrets", kinds: ["vault-expired", "vault-soon"] },
    { key: "vault-check", name: "Secrets to check", kinds: ["vault-disabled", "vault-apart"] },
  ],
  accounts: [{ key: "accounts-full", name: "Weekly window full", kinds: ["account-full"] }],
  family: [{ key: "family-over", name: "Over the runaway flag today", kinds: ["family-over"] }],
  social: [
    { key: "post-overdue", name: "Posts past their slot", kinds: ["post-overdue"] },
    { key: "post-today", name: "Posts due today", kinds: ["post-today"] },
    { key: "dbx-live", name: "Add to DBX Tracker", kinds: ["dbx-live"] },
    { key: "yt-comments", name: "YouTube comments", kinds: ["yt-comments"] },
  ],
  streams: [
    { key: "stream-empty", name: "Guest slot empty", kinds: ["stream-empty"] },
    { key: "stream-tasks", name: "Stream tasks open", kinds: ["stream-tasks"] },
  ],
  studio: [{ key: "studio-link", name: "Shorts ready to link", kinds: ["studio-link"] }],
  shorts: [{ key: "shorts-review", name: "Shorts to review", kinds: ["shorts-review"] }],
  videos: [{ key: "blog-post", name: "Blog posts to approve", kinds: ["blog-post"] }],
  issues: [
    { key: "issue-hold", name: "Uploads paused", kinds: ["issue-hold"] },
    { key: "issue-sentinel", name: "Workflow failing", kinds: ["issue-sentinel"] },
    { key: "issue-stream", name: "Guest slot empty", kinds: ["issue-stream"] },
    { key: "issue-shorts", name: "Shorts to approve", kinds: ["issue-shorts"] },
    { key: "issue-checklist", name: "Your review box", kinds: ["issue-checklist"] },
    { key: "issue-prune", name: "Pruning to run", kinds: ["issue-prune"] },
    { key: "issue-review", name: "To review", kinds: ["issue-review"] },
    { key: "issue-report", name: "Reports", kinds: ["issue-report"] },
  ],
  community: [
    { key: "community-late", name: "No reply for a week", kinds: ["community-late"] },
    { key: "community-reply", name: "They replied", kinds: ["community-reply"] },
    { key: "community-new", name: "New issues and pull requests", kinds: ["community-new"] },
  ],
} satisfies Record<SharedSource, GroupSpec[]>;

/** The panel's parent order: the same as `SOURCES` in attention.py. */
export const SOURCE_ORDER: AttentionSource[] = [
  "git",
  "git-mine",
  "box",
  "host",
  "home",
  "cost",
  "databricks",
  "secrets",
  "vault",
  "accounts",
  "family",
  "social",
  "streams",
  "studio",
  "shorts",
  "videos",
  "issues",
  "community",
];
onArea((area) => {
  GROUPS[area.id] = area.kinds.map(({ kind, name }) => ({ key: kind, name, kinds: [kind] }));
  insertBefore(SOURCE_ORDER, area.id, (source) => source === area.sourceBefore);
});

export interface Line {
  /** The fold id, and the roving key. */
  id: string;
  name: string;
  items: AttentionItem[];
  urgent: number;
  review: number;
  /** Items in the line that a working chat holds (listed, not counted); one assigned to another admin is neither. */
  working: number;
  /** The item to name when the line is closed: the worst one not held by a chat. */
  worst: AttentionItem | null;
}

export interface Group extends Line {
  key: string;
  source: AttentionSource;
}

export interface Block extends Line {
  source: AttentionSource;
  groups: Group[];
}

/** A chat that is still working holds the item: it stays listed but does not count. A waiting
 * chat (blocked or finished) does not hold it in this sense, because the owner has to act. */
export const held = (item: AttentionItem) => heldByWorkingChat(item);

/**
 * A personal Git item (source "git-mine") takes Dismiss and Open on GitHub only (2026-11-08).
 * Fix, Review and Merge act as the box's own GitHub login, so the page never offers them for a
 * personal item, whatever the answer lists; the server refuses them too (attention.py).
 */
export const isPersonal = (item: AttentionItem) => item.source === "git-mine";
export const actionsOf = (item: AttentionItem): AttentionItem["actions"] =>
  isPersonal(item) ? item.actions.filter((action) => action === "dismiss") : item.actions;

function lineOf(id: string, name: string, items: AttentionItem[]): Line {
  const counted = items.filter((item) => !uncounted(item));
  const urgent = counted.filter((item) => item.tone === "urgent");
  return {
    id,
    name,
    items,
    urgent: urgent.length,
    review: counted.length - urgent.length,
    working: items.filter(held).length,
    worst: urgent[0] ?? counted[0] ?? items[0] ?? null,
  };
}

/**
 * Rows keep their place while the page is open (2026-11-16, Reid's fixed-order pick). Each item id gets a
 * sequence number the first time it is seen, in the server's order, and a source lists its rows by it: a
 * row that stays keeps its spot through every redraw (a poll, an action, a tone change), a new row joins
 * at the end, and a reload starts fresh. Kept in memory per page, never in storage.
 */
const rowSeq = new Map<string, number>();
let nextSeq = 0;

/**
 * Track the whole answer: number new rows in the order given and forget the ones that left the list.
 * Only the table calls this, with the full answer, so the map is pruned wherever it is numbered. An item
 * that is dismissed or snoozed leaves the list, so one that is restored or woken joins the end of its source.
 */
export function trackRowOrder(items: AttentionItem[]): void {
  for (const item of items) {
    if (!rowSeq.has(item.id)) rowSeq.set(item.id, nextSeq++);
  }
  const live = new Set(items.map((item) => item.id));
  for (const id of [...rowSeq.keys()]) {
    if (!live.has(id)) rowSeq.delete(id);
  }
}

/** For tests: start the order fresh, as a reload does. */
export function resetRowOrder(): void {
  rowSeq.clear();
  nextSeq = 0;
}

/** Numbered rows by their number; a row not numbered yet follows them in the order given (the sort is stable). */
const inFixedOrder = (items: AttentionItem[]) =>
  [...items].sort((a, b) => (rowSeq.get(a.id) ?? Infinity) - (rowSeq.get(b.id) ?? Infinity));

/**
 * Blocks per source in the fixed order. A source in *keep* gets a block even with no items: the GitHub
 * issues line stays when every issue is a hidden report, so its "N reports hidden" link still shows.
 */
export function buildBlocks(items: AttentionItem[], only: AttentionSource | null = null, keep: readonly AttentionSource[] = []): Block[] {
  const blocks: Block[] = [];
  for (const source of SOURCE_ORDER) {
    if (only && only !== source) continue;
    // 2026-11-14: a source whose card this viewer hid stays in the list. Hiding hides the card
    // only (Reid's D2 pick); a card turned off for everyone is already absent from the answer.
    const mine = inFixedOrder(items.filter((item) => item.source === source));
    if (!mine.length && !keep.includes(source)) continue;
    const specs = GROUPS[source];
    const known = new Set(specs.flatMap((spec) => spec.kinds));
    const groups: Group[] = [];
    for (const spec of specs) {
      const inGroup = mine.filter((item) => spec.kinds.includes(item.kind));
      if (inGroup.length) {
        groups.push({ key: spec.key, source, ...lineOf(`attn.${source}.${spec.key}`, spec.name, inGroup) });
      }
    }
    const other = mine.filter((item) => !known.has(item.kind));
    if (other.length) groups.push({ key: "other", source, ...lineOf(`attn.${source}.other`, "Other", other) });
    // Kinds stay in the order GROUPS lists them: one fixed order, so "Review N" sends items the way the table shows them.
    blocks.push({ source, groups, ...lineOf(`attn.${source}`, SOURCE_NAMES[source], mine) });
  }
  return blocks;
}

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export function countsText(urgent: number, review: number, working = 0): string {
  const parts = [urgent ? `${urgent} urgent` : "", review ? `${review} to review` : ""].filter(Boolean);
  if (parts.length) return parts.join(", ");
  // Nothing counts: say how many chats are on the rest instead of a bare "held by chats".
  return working ? `0 to review, ${plural(working, "chat")} working` : "";
}

// ── folding ─────────────────────────────────────────────────────────────────

export function isPhone(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia(PHONE_QUERY).matches;
}

/** What each line shows when the viewer has not opened or closed it. */
export function defaultOpen(blocks: Block[], phone: boolean): Map<string, boolean> {
  const open = new Map<string, boolean>();
  const first = blocks.find((block) => block.urgent > 0);
  for (const block of blocks) {
    open.set(block.id, block.urgent > 0 && (!phone || block === first));
    for (const group of block.groups) open.set(group.id, group.urgent > 0);
  }
  return open;
}

const seenMemory = new Map<string, string[]>();
const SEEDED_KEY = `${SEEN_KEY}__seeded`;
let seededMemory = false;

/** True once this browser has drawn any line: after that a line it never saw starts with nothing seen. */
function isSeeded(): boolean {
  if (seededMemory) return true;
  try {
    return window.localStorage.getItem(SEEDED_KEY) === "1";
  } catch {
    return false;
  }
}

function markSeeded(): void {
  seededMemory = true;
  try {
    window.localStorage.setItem(SEEDED_KEY, "1");
  } catch {
    // Kept in memory until the page closes.
  }
}

/** The urgent ids a line last showed open, or null when this browser never drew the line. */
function loadSeen(id: string): Set<string> | null {
  try {
    const raw = window.localStorage.getItem(SEEN_KEY + id);
    if (raw) {
      const parsed: unknown = JSON.parse(raw);
      if (Array.isArray(parsed)) return new Set(parsed.filter((v): v is string => typeof v === "string"));
    }
  } catch {
    // No storage in this frame: the list kept in memory.
  }
  const kept = seenMemory.get(id);
  return kept ? new Set(kept) : null;
}

function saveSeen(id: string, ids: string[]): void {
  seenMemory.set(id, ids);
  try {
    window.localStorage.setItem(SEEN_KEY + id, JSON.stringify(ids));
  } catch {
    // Kept in memory until the page closes.
  }
}

/**
 * A closed line that holds an urgent item it has not shown open since the person last opened it gets a
 * small "new" marker; it never reopens the line (2026-11-17, the owner wants the page to stay collapsed).
 * Each line remembers the urgent ids it last showed open. The first draw in a browser counts the current
 * ids as seen, so a first visit shows no markers. Returns the ids of the lines to mark.
 */
export function markNewUrgent(lines: Pick<Line, "id" | "items">[], isOpen: (id: string) => boolean): Set<string> {
  const marked = new Set<string>();
  // First draw in this browser (once per browser, not per line): every current id counts as seen. A line
  // that first appears later starts with nothing seen, so its first urgent item shows the dot.
  const seeded = isSeeded() || lines.some((line) => loadSeen(line.id) !== null);
  for (const line of lines) {
    const ids = line.items.filter((item) => item.tone === "urgent" && !uncounted(item)).map((item) => item.id);
    const stored = loadSeen(line.id);
    if (stored === null && seeded && !isOpen(line.id)) {
      if (ids.length) marked.add(line.id);
      saveSeen(line.id, []);
      continue;
    }
    const seen = stored;
    if (seen === null || isOpen(line.id)) {
      // First draw, or the line is open: the person sees every current id.
      saveSeen(line.id, ids);
      continue;
    }
    if (ids.some((id) => !seen.has(id))) marked.add(line.id);
    // Only ids still present are kept: one that goes away and returns is new again.
    const kept = ids.filter((id) => seen.has(id));
    if (kept.length !== seen.size) saveSeen(line.id, kept);
  }
  if (lines.length) markSeeded();
  return marked;
}

/** For tests: forget the urgent ids each line has shown. */
export function resetAttentionSeen(): void {
  seenMemory.clear();
  seededMemory = false;
  resetRowOrder();
  readCards.clear();
  mergedRows.clear();
}

// ── words ───────────────────────────────────────────────────────────────────

/** "Nov 6": the day *days* days from *now*, in the viewer's locale. */
export function comesBackOn(days: number, now = Date.now()): string {
  return new Date(now + days * DAY).toLocaleDateString([], { month: "short", day: "numeric" });
}

export const dateOf = (iso: string | undefined): string => {
  const ms = iso ? Date.parse(iso) : Number.NaN;
  return Number.isNaN(ms) ? "" : new Date(ms).toLocaleDateString([], { month: "short", day: "numeric" });
};

/** The reasons a Box item may carry; a Git item takes free text. */
export const BOX_REASONS = ["Known", "Fix planned", "Not a problem"];
export const REASON_MAX = 200;

// ── the panel ───────────────────────────────────────────────────────────────

export interface Worked {
  session_id: string;
  title: string;
  path: string;
  /** "waiting": the chat blocked or finished, so the owner acts. Missing means working. */
  status?: "working" | "waiting";
  /** The server's words for a finished confined chat (the issues reviewer); never the chat's own text. */
  note?: string;
  /** Just started from this page (false: the server said a chat already holds it). */
  started: boolean;
}

/** The Session Dashboard's page id (plugin.py PAGE_ID), where Your move lives. */
export const DASHBOARD_PAGE_ID = "analyticendeavors.parking-lot.lot";

/** Open the Session Dashboard, where the Parking Lot is (Take it on's result line); a refusal shows in the row. */
export function openLotPage(p: Panel, id: string, fallback: HTMLElement): void {
  Promise.resolve(p.context.navigation.openPage(DASHBOARD_PAGE_ID)).catch((error: unknown) =>
    sayInRow(p, id, `Could not open the Parking Lot (${describeError(error)}).`, "error", fallback),
  );
}

/** "2 chats waiting on you", from the Your move reader's own count of sessions that wait on the owner. */
export function waitingText(n: number): string {
  return `${n} ${n === 1 ? "chat" : "chats"} waiting on you`;
}

/** The empty card's line: "Nothing needs you. Checked 11:57 AM." (no time when the read had none). */
export function emptyText(readAt: string): string {
  const at = Date.parse(readAt);
  if (Number.isNaN(at)) return "Nothing needs you.";
  return `Nothing needs you. Checked ${new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}.`;
}

/** What the table view (needsTable.ts) plugs into the panel: its own drawing and its row frame. */
export interface TableHooks {
  /** Draws the whole panel for one read; the panel has already checked the signature. */
  draw: (p: Panel, input: { data: AttentionOverview | null; error: unknown; filter: AttentionSource | null; phone: boolean }) => void;
  /** A row-level message (null clears it): the table shows it in the opened row's own message line, not in the row grid. */
  message: (p: Panel, id: string, line: HTMLElement | null) => void;
  /** The row's frame in the table: the same three parts as `rowShell`, with the table's cells. */
  shell: (p: Panel, item: AttentionItem, meta: string) => { row: HTMLElement; text: HTMLElement; actions: HTMLElement };
  /** Called on every finished row (a rebuilt one too): the opened panel, the primary button. */
  finish: (p: Panel, row: HTMLElement, item: AttentionItem, data: AttentionOverview) => void;
}

export interface Panel {
  context: ExtensionContext;
  root: HTMLElement;
  /** Set when the panel draws the table (needsTable.ts) instead of the tree. */
  table: TableHooks | null;
  /** The id of the row opened in place, if any (table only). */
  openRow: string | null;
  /** Rows past the limit shown for these kinds. */
  more: Set<string>;
  /** Chats started from this page, until the server lists the item as held. */
  worked: Map<string, Worked>;
  dismissedOpen: boolean;
  /** The roving tab stop's key. */
  current: string | null;
  undo: ReturnType<typeof setTimeout> | null;
  drawn: string;
  lastFilter: AttentionSource | null;
  /** The newest Your move read; an older answer that arrives late is dropped. */
  waitSeq: number;
  /** Set for a second place that draws rows of this list (guestPanel): how it draws itself again. */
  guest?: () => void;
  /** Set while the list is read again until the server's reread ends; calling it stops that. */
  stopReread: (() => void) | null;
}

let panel: Panel | null = null;
/** The second places on the page now (an opened repo's rows, repoRows.ts, 2026-12-23). */
const guests = new Set<Panel>();
/** Whether *p* is on the page: the list itself, or a second place. */
const onPage = (p: Panel | undefined): boolean => p !== undefined && (panel === p || guests.has(p));
let generation = 0;
let onFocus: (() => void) | null = null;
let stopStore: (() => void) | null = null;
let stopCards: (() => void) | null = null;
let phoneQuery: MediaQueryList | null = null;
let onPhone: (() => void) | null = null;

/** The panel's empty shell; activateAttention fills it. */
export function attentionSection(): HTMLElement {
  return el(
    "section",
    { class: "attn", id: "needs-you", "aria-labelledby": "needs-you-h" },
    el(
      "header",
      { class: "attn-top" },
      el("h2", { class: "attn-h", id: "needs-you-h" }, "Needs you"),
      el("span", { class: "attn-counts meta" }),
      el("div", { class: "attn-tools" }),
    ),
    el("p", { class: "attn-wait", hidden: true }),
    el("div", { class: "attn-notes" }),
    el("div", { class: "attn-body" }),
    el("div", { class: "attn-toast", "aria-live": "polite" }),
  );
}

export function part(p: Panel, selector: string): HTMLElement {
  const found = p.root.querySelector<HTMLElement>(selector);
  if (!found) throw new Error(`Needs you panel is missing ${selector}`);
  return found;
}

/** How often the list is read again while the server rereads GitHub, and how many times. */
export const REREAD_MS = 4_000;
export const REREAD_TRIES = 6;
export const REREADING_WORDS = "Reading GitHub again.";

/** The page header's refresh icon looks busy, but stays usable, while a reread is followed. */
function markRereading(p: Panel, on: boolean): void {
  p.root.closest("main")?.querySelector(".admin-refresh")?.toggleAttribute("aria-busy", on);
}

/** List reads are numbered: an answer older than the newest one drawn is dropped. */
let listAsked = 0;
let listDrawn = 0;

function readList(p: Panel, fresh = false): { answer: Promise<AttentionOverview>; newest: () => boolean } {
  const seq = ++listAsked;
  const newest = (): boolean => {
    if (seq < listDrawn) return false;
    listDrawn = seq;
    return true;
  };
  return { answer: fetchAttention(p.context, fresh).then((data) => inPlainWords(data)), newest };
}

/**
 * The server answered from its held lists while it still rereads GitHub: read the plain list again until
 * the mark is gone. Stops when the tab is hidden, the page is left or a newer refresh starts.
 */
function followReread(p: Panel): void {
  if (document.visibilityState === "hidden") return;
  let timer: ReturnType<typeof setTimeout>;
  let tries = 0;
  const stop = (): void => {
    if (p.stopReread !== stop) return;
    p.stopReread = null;
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", hidden);
    markRereading(p, false);
    if (panel === p) draw(p, true);
  };
  const hidden = (): void => {
    if (document.visibilityState === "hidden") stop();
  };
  const next = (): void => {
    timer = setTimeout(() => {
      tries++;
      const { answer, newest } = readList(p);
      answer.then(
        (data) => {
          if (p.stopReread !== stop || panel !== p) return;
          const drawn = newest();
          if (drawn) setAttention(data);
          if ((drawn && !data.rereading) || tries >= REREAD_TRIES) stop();
          else next();
        },
        // The list on screen still stands; try again.
        () => {
          if (p.stopReread !== stop) return;
          if (tries >= REREAD_TRIES) stop();
          else next();
        },
      );
    }, REREAD_MS);
  };
  p.stopReread = stop;
  document.addEventListener("visibilitychange", hidden);
  markRereading(p, true);
  draw(p, true);
  next();
}

function refresh(p: Panel, fresh = false): Promise<void> {
  if (fresh && panel === p) p.stopReread?.();
  const { answer, newest } = readList(p, fresh);
  // A second place (guestPanel) may have been left meanwhile: its answer is still the list's.
  const wanted = (): boolean => onPage(p) || Boolean(p.guest && panel);
  return answer.then(
    (data) => {
      if (!wanted()) return;
      if (newest()) setAttention(data);
      // What is on screen decides, so a dropped answer never starts the polling again. The list on the page
      // follows it, also when a second place asked; only now is its own older follow done with.
      if (!fresh || !panel || !getAttention().data?.rereading) return;
      if (p.guest) panel.stopReread?.();
      if (!panel.stopReread) followReread(panel);
    },
    (error: unknown) => {
      if (wanted() && newest()) setAttention(null, error ?? new Error("Request failed"));
    },
  );
}

/**
 * A header tool: the words on a desktop, a 44 px icon on a phone (style.css swaps them). The
 * label also sits on aria-label, so a screen reader hears the same on both.
 */
export function toolButton(
  label: string,
  icon: SVGElement,
  options: { title: string; onClick: (button: HTMLButtonElement) => void | Promise<void>; kind?: "primary" | "quiet" },
): HTMLButtonElement {
  const node = button("", options);
  node.setAttribute("aria-label", label);
  node.append(el("span", { class: "attn-tool-icon" }, icon), el("span", { class: "attn-tool-text" }, label));
  return node;
}

/** Read Your move once and show the "N chats waiting on you" link, or nothing at 0 or on a failure. */
export function readWaiting(p: Panel): Promise<void> {
  const line = p.root.querySelector<HTMLElement>(".attn-wait");
  const seq = ++p.waitSeq;
  const hide = () => {
    if (!line || panel !== p || seq !== p.waitSeq) return;
    line.hidden = true;
    line.replaceChildren();
  };
  return fetchYourMove(p.context).then((data) => {
    if (!line || panel !== p || seq !== p.waitSeq) return;
    const n = yourMoveCounts(data).sessions;
    if (!n) return hide();
    const link = el(
      "button",
      { type: "button", class: "linkish attn-wait-link", title: "Open the Session Dashboard" },
      waitingText(n),
    );
    link.addEventListener("click", () => {
      Promise.resolve(p.context.navigation.openPage(DASHBOARD_PAGE_ID)).catch((error: unknown) =>
        flash(line, `Could not open the Dashboard (${describeError(error)}).`, "error"),
      );
    });
    line.replaceChildren(link);
    line.hidden = false;
  }).catch(hide);
}

export const slug = (text: string) => text.replace(/[^A-Za-z0-9_-]+/g, "-");

// ── rows ────────────────────────────────────────────────────────────────────

function iconButton(
  label: string,
  title: string,
  icon: SVGElement,
  focus: string,
  onClick: (self: HTMLButtonElement) => void | Promise<void>,
): HTMLButtonElement {
  const node = button("", { title, onClick });
  node.classList.add("btn-icon", "attn-btn");
  node.setAttribute("aria-label", label);
  node.dataset.focus = focus;
  node.replaceChildren(icon);
  return node;
}

/** Where a row's own messages go: the table's message line, or (the tree) the row itself. */
function rowSink(p: Panel, row: HTMLElement): MessageSink | undefined {
  const table = p.table;
  return table ? (line) => table.message(p, row.dataset.id ?? "", line) : undefined;
}

function titleNode(p: Panel, item: AttentionItem, row: HTMLElement): HTMLElement {
  if (!item.url.startsWith("https://github.com/")) {
    return el("span", { class: "attn-title" }, item.title);
  }
  const link = el(
    "a",
    { class: "attn-title git-link", href: item.url, target: "_blank", rel: "noopener noreferrer" },
    item.title,
  );
  link.addEventListener("click", (event) => {
    event.preventDefault();
    void openOrShow(p.context, item.url, row, rowSink(p, row));
  });
  return link;
}

export function workingOf(p: Panel, item: AttentionItem): Worked | null {
  if (item.working) {
    return { ...item.working, started: false };
  }
  return p.worked.get(item.id) ?? null;
}

function workingNode(p: Panel, work: Worked, text: HTMLElement, item: AttentionItem): HTMLElement {
  const id = item.id;
  const open = el(
    "button",
    {
      type: "button",
      class: "linkish attn-open-chat",
      title: work.path ? `Open this chat (${work.path})` : "Open this chat",
    },
    "Open chat",
  );
  open.addEventListener("click", () => {
    Promise.resolve(p.context.navigation.openSession(work.session_id)).catch((error: unknown) =>
      sayInRow(p, id, `Could not open the chat (${describeError(error)}). It is at ${work.path}.`, "error", text),
    );
  });
  // A community row's chat drafts a reply (2026-12-11): its two lines say so, and that nothing is posted yet.
  if (item.source === "community") {
    const words = work.status === "waiting" ? "Draft ready. Nothing posted yet." : "Claude is drafting a reply.";
    return el("span", { class: `attn-working${work.status === "waiting" ? " attn-waiting" : ""}` }, words, " ", open);
  }
  if (work.status === "waiting") {
    // The server's own words for a confined chat's report (2026-12-12): never text the chat wrote.
    return el(
      "span",
      { class: "attn-working attn-waiting" },
      work.note ? `${work.title} finished. ${work.note}` : `${work.title} finished. Its answer, and any command to run, is in the chat.`,
      " ",
      open,
    );
  }
  return el(
    "span",
    { class: "attn-working" },
    work.started ? "Chat started. " : "",
    `Claude is on it: ${work.title}`,
    " ",
    open,
  );
}

/** The word on the right of a row: who has the next move. */
type RowStatus = "working" | "waiting";
const STATUS_WORDS: Record<RowStatus, string> = {
  working: "Chat working",
  waiting: "Waiting on you",
};

function statusChip(status: RowStatus): HTMLElement {
  return el("span", { class: `attn-status attn-status-${status}` }, STATUS_WORDS[status]);
}

/** "Box health · Failed units": the source and group an item comes from. */
export function originOf(item: Pick<AttentionItem, "source" | "kind">): string {
  const group = GROUPS[item.source]?.find((spec) => spec.kinds.includes(item.kind));
  return [SOURCE_NAMES[item.source], group?.name].filter(Boolean).join(" · ");
}

/** The place each row was built for: a row whose merge runs stays with it. */
const rowPlaces = new WeakMap<HTMLElement, Panel>();
/** Keep *row* with *p* while its merge runs, for a row built outside `rowNode`. */
export const keepRowWith = (p: Panel, row: HTMLElement): void => void rowPlaces.set(row, p);

/** The row's frame: dot, text column and the empty actions column. */
function rowShell(p: Panel, item: AttentionItem, meta: string) {
  if (p.table) {
    const made = p.table.shell(p, item, meta);
    keepRowWith(p, made.row);
    made.text.append(titleNode(p, item, made.row));
    return made;
  }
  const tone = item.tone === "urgent" ? "red" : "amber";
  const text = el("div", { class: "attn-text" });
  const actions = el("div", { class: "attn-actions" });
  const key = `row:${item.id}`;
  const row = el(
    "div",
    {
      class: `bh-need attn-row bh-t-${tone}`,
      role: "treeitem",
      "aria-level": "3",
      "aria-label": `${item.title}${meta ? `, ${meta}` : ""}`,
      "data-key": key,
      "data-id": item.id,
      "data-kind": item.kind,
      "data-tone": item.tone,
      tabindex: "-1",
    },
    el("span", { class: `bh-dot bh-${tone}`, "aria-hidden": "true" }),
    text,
    actions,
  );
  text.append(titleNode(p, item, row));
  return { row, text, actions };
}

export function rowNode(p: Panel, item: AttentionItem, data: AttentionOverview): HTMLElement {
  const row = rowNodeBuilt(p, item, data);
  // The table fits the opened state and the primary button to the finished row, a rebuilt one included.
  if (p.table && (p.guest || row.classList.contains("nt-row"))) p.table.finish(p, row, item, data);
  return row;
}

function rowNodeBuilt(p: Panel, item: AttentionItem, data: AttentionOverview): HTMLElement {
  // A merge in flight is not drawn again: its result lands on the node that asked for it.
  // One that runs in the page's other place stays there: this place draws its own row, with Merge off.
  const live = item.url ? mergingNode(item.url) : undefined;
  if (live && !elsewhere(p, rowPlaces.get(live))) return live;
  const merged = item.url ? mergedRows.get(urlKey(item.url)) : undefined;
  if (merged) return mergedRowNode(p, item, merged);
  // The table's group rows already name the source and the group, so its rows leave them out.
  const meta = [p.table ? "" : originOf(item), item.meta, item.back ? `back: ${item.back}` : ""]
    .filter(Boolean)
    .join(" · ");
  const tasks = item.tasks ?? [];
  const { row, text, actions } = rowShell(p, item, [...tasks, meta].filter(Boolean).join(", "));
  let keepMerge: (() => void) | null = null;
  // What is open, by name (2026-12-15): a bare count sent the reader to the card to find out which.
  if (tasks.length) text.append(el("span", { class: "attn-tasks" }, ...tasks.map((name) => el("span", { class: "attn-task" }, name))));
  text.append(el("span", { class: "attn-meta" }, meta));
  const work = workingOf(p, item);
  // A community row with a draft chat, working or waiting (2026-12-11): the line and its Open chat only, no chip and no
  // button, so a second chat cannot be started from the row.
  if (work && item.source === "community") {
    text.append(workingNode(p, work, text, item));
    return row;
  }
  const waiting = !work || work.status === "waiting";
  // The table says "waiting on you" by being in the list; only a chat at work gets a chip there.
  if (!p.table || !waiting) actions.appendChild(statusChip(waiting ? "waiting" : "working"));
  if (work) text.append(workingNode(p, work, text, item));
  // Dismiss never depends on a chat: the icon shows whether or not one holds the row, so it cannot come and go as chats start and finish.
  const dismissIcon = () =>
    iconButton(
      `Dismiss ${item.title}`,
      "Hide this until it gets worse or the dismissal runs out",
      eyeOffIcon(),
      `${item.id}:dismiss`,
      (self) => openDismiss(p, item, self),
    );
  const canDismiss = item.dismissible && item.actions.includes("dismiss");
  // A chat still working keeps the row; one that finished hands it back with every action.
  if (!waiting) {
    if (canDismiss) actions.appendChild(dismissIcon());
    return row;
  }
  // Draft reply (2026-12-11): only the owner gets it (`can_draft`). It starts at once, with no confirm: drafting posts
  // nothing, and the chat asks before any post.
  if (item.can_draft && actionsOf(item).includes("draft")) {
    actions.appendChild(
      iconButton(
        `Draft reply to ${item.title}`,
        "Open a chat that drafts a reply. Nothing is posted until you approve it in the chat.",
        pencilIcon(16),
        `${item.id}:draft`,
        (self) => startChat(p, item, "draft", self, text),
      ),
    );
  }
  // Take it on (2026-12-11): a community issue goes into the Parking Lot as a feature note with the issue linked; the
  // server answers `can_take` only for an admin, an issue (not a pull request) and a configured task-store. One click
  // sends one request; the answer shows in the opened row's result line (issueReader.ts).
  if (item.source === "community" && item.can_take) {
    const take = iconButton(
      `Take it on: ${item.title}`,
      "File this request in the Parking Lot with the issue linked. It takes no slot and replies to nobody.",
      inboxIcon(16),
      `${item.id}:take`,
      () =>
        takeOn(
          p.context,
          item.id,
          // An empty message takes the waiting line away.
          (message, kind) => (message ? sayInRow(p, item.id, message, kind, text) : unsayStarting(p, item.id, p.root)),
          () => panel === p,
        ),
    );
    if (isTaking(item.id)) {
      take.disabled = true;
      take.setAttribute("aria-busy", "true");
    }
    actions.appendChild(take);
  }
  const offer = item.offer;
  if (offer && offer.can_run) {
    const clean = el(
      "button",
      {
        type: "button",
        class: "btn btn-quiet bh-act attn-clean",
        title: offer.hint || offer.label,
        "data-hint": offer.hint || offer.label,
        "data-focus": `${item.id}:cleanup`,
      },
      offer.label,
    );
    clean.addEventListener("click", () => {
      if (!openCleanup(offer, clean, focusBack(p, clean))) {
        sayInRow(p, item.id, "Box health has not listed that cleanup now. Read again and try once more.", "error", text);
      }
    });
    actions.appendChild(clean);
  }
  // A GitHub issue row keeps its own button (2026-12-12): issues are reviewed from the group line's Review N and Review
  // all, in a confined chat of their own; no per-row Review, closed or opened.
  if (data.can_chat && item.source !== "issues" && actionsOf(item).includes("review")) {
    const investigate = item.source === "home";
    actions.appendChild(
      iconButton(
        investigate ? `Investigate ${item.title}` : `Review ${item.title}`,
        investigate ? INVESTIGATE_HINT : "Open a chat that reviews this item and reports back",
        investigate ? toolIcon() : messageIcon(),
        `${item.id}:review`,
        (self) => startChat(p, item, "review", self, text),
      ),
    );
  }
  // A pull request that is only behind is updated from here, in the Merge slot, with no chat (2026-12-30).
  const direct = data.can_chat && actionsOf(item).includes("fix") && fixWord(item) === "Update" ? pullOf(item) : null;
  if (data.can_chat && actionsOf(item).includes("fix") && !direct) {
    const command = item.fix_mode === "command";
    actions.appendChild(
      iconButton(
        // "Update #21 ..." already names the action.
        fixWord(item) === "Update" ? item.title : `Fix ${item.title}`,
        item.fix_note || "Open a chat that fixes this item",
        command ? terminalIcon() : toolIcon(),
        `${item.id}:fix`,
        (self) => openFix(p, item, self, text),
      ),
    );
  }
  for (const node of actions.querySelectorAll<HTMLButtonElement>("button[data-focus]")) {
    if (/:(review|fix|draft)$/.test(node.dataset.focus ?? "")) holdWhileStarting(node, item.id);
  }
  const pull = data.can_chat && actionsOf(item).includes("merge") ? pullOf(item) : null;
  if (pull) keepMerge = mergeControls(p, item, data, row, text, actions, pull);
  if (direct) updateControl(p, item, text, actions, direct);
  if (canDismiss) actions.appendChild(dismissIcon());
  if ((item.source === "git" || isPersonal(item)) && item.url.startsWith("https://github.com/")) {
    const more = rowMenu(
      { title: item.title },
      [button("Open on GitHub", { onClick: () => openOrShow(p.context, item.url, row, rowSink(p, row)) })],
      {
        icon: dotsIcon(),
        label: `More actions for ${item.title}`,
        title: "More actions: Open on GitHub",
        className: "btn-icon attn-btn",
      },
    );
    more.querySelector<HTMLElement>(".btn-menu")!.dataset.menuKey = `${item.id}:overflow`;
    actions.appendChild(more);
  }
  if (keepMerge) keepMerge();
  return row;
}

// ── Merge ──────────────────────────────────────────────────────────────────

/** How long a read card is trusted for the button's state (the server's card cache, 60 s). */
const CARD_TTL_MS = 60_000;

/** What the review record read says; shown under a Merge row, never a gate. */
export type Record_ = { report: ComplianceReport | null } | { error: string };

/** A pull request card read by a Merge click, with its review record and what the lists said when the read began. */
interface ReadCard {
  card: PrCard;
  at: number;
  /** Absent when only the card was read. */
  record?: Record_;
  of: string;
}
/** Pull request cards read by a Merge click, until they age out or the lists say something else. */
const readCards = new Map<string, ReadCard>();
/** What the lists say about *item*'s pull request now. */
export const listedNow = (item: Pick<AttentionItem, "id" | "url">): string =>
  `${getAttention().data?.items.find(({ id }) => id === item.id)?.fingerprint ?? ""} ${listedPull(item.url)}`;
/** Merge presses still reading their card, by the place that pressed: leaving it drops the press. */
const pressing = new Map<string, Panel>();
/** Cards being read again behind an open confirm, so a redraw starts only one read. */
const rereading = new Set<string>();
/** Rows merged from this panel: the note that replaces the row until the list drops it. */
const mergedRows = new Map<string, string>();

/** The place that asked each merge question (the list, or an opened repo): the other one does not draw it too. */
const askedIn = new Map<string, Panel>();
/** Say that *p* asks about *url*, on *card* it has just read, so the question goes on if its row becomes an item. */
export function askIn(p: Panel, url: string, card: PrCard, of: string): void {
  askedIn.set(urlKey(url), p);
  readCards.set(urlKey(url), { card, at: Date.now(), of });
}
/** What a row merged from the list or from an opened repo says. */
export const mergedNoteOf = (url: string): string | undefined => mergedRows.get(urlKey(url));
/** Whether *place* is a place of the page other than *p*. */
const elsewhere = (p: Panel, place: Panel | undefined): boolean => place !== p && onPage(place);

/** Forget the merge question of *url* when *p* asked it (its row closed, or its repo). */
export function dropAsked(p: Panel, url: string): void {
  if (pressing.get(urlKey(url)) === p) pressing.delete(urlKey(url));
  if (askedIn.get(urlKey(url)) !== p || mergingNode(url)) return;
  askedIn.delete(urlKey(url));
  dropConfirm(url, "needs-you");
}
/** Whether *p* shows the merge question of *url*, or another place of the page does. */
export const askedHere = (p: Panel, url: string): boolean => confirmIsOpen(url, "needs-you") && !elsewhere(p, askedIn.get(urlKey(url)));
export const askedElsewhere = (p: Panel, url: string): boolean => confirmIsOpen(url, "needs-you") && elsewhere(p, askedIn.get(urlKey(url)));

/** A newer card of *url* was read outside a Merge press: a question standing on an older one is held against it. */
export function noteCard(p: Panel, url: string, card: PrCard, of: string): void {
  const kept = readCards.get(urlKey(url));
  if (!kept) return;
  readCards.set(urlKey(url), { ...kept, card, at: Date.now(), of });
  if (confirmIsOpen(url, "needs-you")) draw(p, true);
}

/** The pull request card a Merge click last read for *item*, while it is fresh enough to show. */
export function readCardOf(item: AttentionItem): ReadCard | null {
  const read = item.url ? readCards.get(urlKey(item.url)) : undefined;
  return read && Date.now() - read.at < CARD_TTL_MS && read.of === listedNow(item) ? read : null;
}

/** The repo and number of a pull request item's GitHub link, or null. */
function pullOf(item: AttentionItem): { repo: string; number: number } | null {
  const found = /^https:\/\/github\.com\/([^/]+\/[^/]+)\/pull\/(\d+)/.exec(item.url);
  return found ? { repo: found[1]!, number: Number(found[2]) } : null;
}

const plural_ = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/** What the merge gate rests on, as words under the row. Display only: the server decides. */
export function mergeFacts(card: PrCard): string {
  const { approvals, state } = card.review;
  const none = card.merge.allowed ? "No approvals, and it can merge without" : state === "review_required" ? "It needs an approval first" : "No approvals";
  const parts = [`${card.ci.passing} of ${card.ci.total} checks passing`, approvals ? plural_(approvals, "approval") : none];
  if (card.review.changes_requested) {
    parts.push(`${plural_(card.review.changes_requested, "review")} asking for changes`);
  }
  parts.push(card.mergeable.detail || card.mergeable.state);
  return parts.join(" · ");
}

/** Reads the fresh card and its review record; the record's failure never blocks the card. */
async function readPull(
  p: Panel,
  item: AttentionItem,
  pull: { repo: string; number: number },
): Promise<PrCard> {
  // Stamped with what the lists said when the read began: a change while it ran makes the answer old.
  const of = listedNow(item);
  const [card, record] = await Promise.all([
    fetchPrCard(p.context, pull),
    fetchCompliance(p.context, pull).then(
      (found): Record_ => ({ report: found.report }),
      (error: unknown): Record_ => ({ error: describeError(error) }),
    ),
  ]);
  readCards.set(urlKey(item.url), { card, at: Date.now(), record, of });
  return card;
}

/** The review record as one line: its verdict and whether it covers the newest commit. It never stands in the way. */
export function recordText(record: Record_, can = true): string {
  const still = can ? " It can still be merged." : "";
  if ("error" in record) return `Review record not read (${record.error}).${still}`;
  const report = record.report;
  if (!report) return `No review record.${still}`;
  const covers =
    report.revision === "current"
      ? "current with the head commit"
      : report.revision === "stale"
        ? "stale: the head commit changed since"
        : "head commit not compared";
  return `Review record: ${report.verdict}, ${covers}`;
}

function mergedRowNode(p: Panel, item: AttentionItem, note: string): HTMLElement {
  const { row, text } = rowShell(p, item, note);
  text.append(el("span", { class: "attn-meta", role: "status" }, note));
  return row;
}

/**
 * The Update button of a behind pull request, in the Merge slot. One press reads the fresh card, and when the
 * server's gate is open asks GitHub to merge the base into the branch at that head, as the Update branch button
 * on the GitHub page does. No chat opens. The gate and the head pin are the server's (`update-branch`).
 */
function updateControl(p: Panel, item: AttentionItem, text: HTMLElement, actions: HTMLElement, pull: { repo: string; number: number }): void {
  const update = iconButton(
    /^update\b/i.test(item.title) ? item.title : `Update ${item.title}`,
    "Update branch: merge the base into this branch on GitHub, no chat",
    refreshIcon(),
    `${item.id}:update`,
    async (self) => {
      if (!claimUpdate(item.url)) return;
      let sent = false;
      let say: (() => void) | null = null;
      self.disabled = true;
      self.setAttribute("aria-busy", "true");
      try {
        const card = await fetchPrCard(p.context, pull, true);
        if (!card.update_branch?.allowed) {
          const why = card.update_branch?.reason ?? "GitHub will not update this branch from here.";
          say = () => sayInRow(p, item.id, why, "error", text);
          return;
        }
        await updateBranchPr(p.context, card);
        announce(`Branch update for ${card.repo}#${card.number} is waiting for GitHub.`);
        sayInRow(p, item.id, "Update sent to GitHub. The row clears once the branch is current.", "ok", text);
        // GitHub finishes the update on its own time (202): the button stays off until the row leaves the list.
        sent = true;
        await refresh(p, true).catch(() => undefined);
      } catch (error) {
        const why = `Branch not updated (${describeError(error)}).`;
        say = () => sayInRow(p, item.id, why, "error", text);
      } finally {
        // After a send the key stays for 60 s so a redraw cannot offer a second press for the same head.
        if (sent) setTimeout(() => (releaseUpdate(item.url), draw(p, true)), 60_000);
        else releaseUpdate(item.url);
        // Still on the page: turn it back on. A redraw meanwhile drew a disabled copy of it: draw again from the guard's state.
        if (!sent && self.isConnected) {
          self.disabled = false;
          self.removeAttribute("aria-busy");
        } else if (!sent) draw(p, true);
        say?.();
      }
    },
  );
  update.disabled = isUpdating(item.url);
  actions.appendChild(update);
}

/**
 * The Merge button of a ready pull request, and the confirm under its row. A click reads the
 * fresh card and opens the Your move confirm (prs.ts) when the server's gate is open; if it is
 * shut the button stays off with the card's reason. The merge itself is prs.ts's `mergePr`,
 * which the server gates again (green, no conflicts, head pinned, admin); nothing here merges.
 * Returns what to run once the row is fully built: reopen a confirm a redraw closed.
 */
function mergeControls(
  p: Panel,
  item: AttentionItem,
  data: AttentionOverview,
  row: HTMLElement,
  text: HTMLElement,
  actions: HTMLElement,
  pull: { repo: string; number: number },
): () => void {
  const key = urlKey(item.url);
  const read = readCards.get(key);
  // A card ages out after 60 s, except while its confirm is open: that one is read again (once)
  // and kept, so a redraw never closes a confirm the owner is looking at.
  const theirs = elsewhere(p, askedIn.get(key));
  const confirmOpen = askedHere(p, item.url);
  // The same when the lists changed since: until the new read ends, nothing is merged on the old card.
  const changed = read !== undefined && read.of !== listedNow(item);
  const aged = read !== undefined && (changed || Date.now() - read.at >= CARD_TTL_MS);
  const card = read && (!aged || confirmOpen) ? read.card : null;
  if (read && aged && confirmOpen && !rereading.has(key)) {
    rereading.add(key);
    void readPull(p, item, pull)
      .catch((error: unknown) => {
        // The question stands on what is no longer known, so it goes, and says why.
        dropConfirm(item.url, "needs-you");
        readCards.delete(key);
        draw(p, true);
        sayInRow(p, item.id, `The pull request could not be read again (${describeError(error)}), so the merge question closed. Press Merge again.`, "error", text);
      })
      .finally(() => {
        rereading.delete(key);
        draw(p, true);
      });
  } else if (read && aged && !confirmIsOpen(item.url, "needs-you")) {
    readCards.delete(key);
  }
  /** Why the question closed by itself (another commit, a draft, a closed pull request, a shut gate). */
  let lost: string | null = null;
  const deps = {
    context: p.context,
    // Fresh: this runs after a merge, and the held Git list still has the merged pull request.
    refresh: async () => {
      await refresh(p, true);
    },
  };
  // The place that asked, or the one mounted in its stead: a merge can outlast a visit to another page.
  const now = (): Panel => (onPage(p) ? p : p.guest ? ([...guests].at(-1) ?? panel ?? p) : (panel ?? p));
  const hooks: MergeHooks = {
    origin: "needs-you",
    place: () => [...now().root.querySelectorAll<HTMLElement>(".attn-row")].find((node) => node.dataset.id === item.id) ?? null,
    rebuild: (fresh) => {
      const kept = readCards.get(key);
      readCards.set(key, { card: fresh, at: Date.now(), record: kept?.record, of: kept?.of ?? listedNow(item) });
      return rowNode(now(), item, data);
    },
    started: () => queueMicrotask(() => drawOthers(p)),
    again: () => {
      const here = now();
      here.guest?.();
      // The other place turned its Merge off when this one began.
      queueMicrotask(() => drawOthers(here));
    },
    closed: (words) => void (lost = words),
    waiting: changed,
    merged: (done, result) => {
      readCards.delete(key);
      const how = result.method === "squash" ? "squashed" : "merge commit";
      const note = `Merged #${done.number} (${how})${result.sha ? ` ${result.sha.slice(0, 7)}` : ""}`;
      mergedRows.set(key, note);
      askedIn.delete(key);
      // The page's other place stops offering Merge now, not with the next answer.
      queueMicrotask(() => drawOthers(p));
      // A card list shows the merged item in its card's shape at once, not only after the refresh.
      return p.guest || p.root.classList.contains("nt-cards") ? rowNode(p, item, data) : mergedRowNode(p, item, note);
    },
  };
  const shut = card !== null && !card.merge.allowed;
  const merge = iconButton(
    // A ready pull request's title already begins "Merge".
    /^merge\b/i.test(item.title) ? item.title : `Merge ${item.title}`,
    shut ? (card.merge.reason ?? "Merge is off") : "Merge (asks to confirm first)",
    gitMergeIcon(),
    `${item.id}:merge`,
    async (self) => {
      if (pressing.has(key)) return;
      pressing.set(key, p);
      self.disabled = true;
      // The place was left, or the row went, while the card was read: nothing is asked any more.
      const stands = (): boolean => {
        const still = pressing.get(key) === p;
        if (still) pressing.delete(key);
        return still && onPage(p);
      };
      try {
        const fresh = await readPull(p, item, pull);
        if (!stands()) return;
        if (fresh.merge.allowed) {
          askedIn.set(key, p);
          openConfirm(fresh, "needs-you");
        }
      } catch (error) {
        if (!stands()) return;
        // A redraw meanwhile drew the button off again.
        if (self.isConnected) self.disabled = false;
        else draw(p, true);
        sayInRow(p, item.id, `Could not check whether it can merge (${describeError(error)}).`, "error", text);
        return;
      }
      draw(p, true);
    },
  );
  merge.disabled = shut || pressing.has(key) || mergingNode(item.url) !== undefined;
  actions.appendChild(merge);
  if (card && read) {
    text.append(el("span", { class: "attn-meta attn-merge-facts" }, mergeFacts(card)));
    if (read.record) text.append(el("span", { class: "attn-meta attn-merge-record" }, recordText(read.record, card.merge.allowed)));
    if (shut && card.merge.reason) text.append(el("span", { class: "pr-why" }, card.merge.reason));
  }
  return () => {
    if (card && !theirs) keepConfirm(deps, card, row, actions, hooks);
    if (confirmOpen && !confirmIsOpen(item.url, "needs-you")) sayInRow(p, item.id, lost ?? "The merge confirm closed; press Merge again.", "info", text);
  };
}

/**
 * A card's dialog closed after a redraw replaced the button that opened it: the focus goes to the button in its place
 * (for an action inside a closed More, the More button takes it, needsCardNodes.ts).
 */
const focusBack = (p: Panel, opener: HTMLElement) => (): void => {
  const key = opener.dataset.focus;
  if (opener.isConnected || !key) return;
  [...p.root.querySelectorAll<HTMLElement>(p.guest ? "[data-focus]" : ".nc [data-focus]")].find((node) => node.dataset.focus === key)?.focus();
};

// ── Fix ─────────────────────────────────────────────────────────────────────

/** What a Fix chat does, per kind, with the approval it will meet (2026-12-23: the server's note said the same again). */
export const FIX_JOBS: Record<string, string> = {
  "pr-failing": "Works on a fresh copy of the pull request's branch, fixes what stops it (failing checks or conflicts) and pushes the fix. It does not merge.",
  "pr-update": "Brings the pull request up to date with the branch it merges into, or names who has to approve it. It does not merge.",
  "alerts-fix": "Raises these packages to their fixed versions on a new branch and opens a draft pull request.",
  "alerts-stuck": "Finds the commit that fixed each alert, then asks you before dismissing it.",
  branch: "Lists the branch's own commits, then asks you before deleting it.",
  sweep: "Finds the root cause in the latest run's log and fixes it on a branch with a draft pull request. It asks you before it runs the workflow again.",
  account: "Names the token and the Key Vault secret behind it, and writes you the prompt that rotates it.",
  "repo-error": "Names the token and the Key Vault secret behind it, and writes you the prompt that rotates it.",
  mount: "Lists the biggest folders under the mount and asks before deleting anything.",
  units: "Reads the unit's journal and ends with one command for you to run in PowerShell.",
};

/** A pr-update that is blocked, not behind: the chat's brief changes nothing when a review is all it waits on. */
const FIX_BLOCKED = "If it waits on a review, names who has to give it and changes nothing; otherwise brings the pull request up to date. It does not merge.";

/** What the button of *item*'s Fix chat is called: a pull request that is only behind is updated. */
export const fixWord = (item: Pick<AttentionItem, "kind" | "title">): "Fix" | "Update" =>
  item.kind === "pr-update" && /^update\b/i.test(item.title) ? "Update" : "Fix";

/** How many alerts an alerts-fix item is about, from its title; 0 when it does not say. */
export const alertsOf = (item: AttentionItem | null): number => Number(/^(\d+) Dependabot alert/.exec(item?.title ?? "")?.[1] ?? 0);

/** The packages an alerts-fix chat takes on, each with its alerts; the shortened list may hold fewer than the item counts. */
function alertList(item: AttentionItem): HTMLElement | null {
  const repo = item.kind === "alerts-fix" ? getGit().data?.repos.find((found) => found.repo.toLowerCase() === repoOfUrl(item.url)) : undefined;
  if (!repo) return null;
  const counts = new Map<string, number>();
  for (const alert of repo.alerts) if (alert.bucket === "fix") counts.set(alert.package, (counts.get(alert.package) ?? 0) + 1);
  if (!counts.size) return null;
  const known = [...counts.values()].reduce((sum, n) => sum + n, 0);
  const rest = alertsOf(item) - fixedCount(repo, item) - known;
  return el(
    "ul",
    { class: "attn-fix-list" },
    ...[...counts].map(([name, n]) => el("li", {}, `${name}, ${plural_(n, "alert")}`)),
    rest > 0 ? el("li", {}, `${plural_(rest, "more alert")} the shortened list does not name`) : null,
  );
}

/** The confirm before a Fix chat: what it does and what it takes on, then Start or Cancel. */
function openFix(p: Panel, item: AttentionItem, opener: HTMLElement, text: HTMLElement): void {
  let close: () => void = () => undefined;
  const word = fixWord(item);
  const start = button(`Start ${word} chat`, {
    kind: "primary",
    title: "Open the chat now. It still asks you before every write that needs approval.",
    onClick: () => {
      close();
      void startChat(p, item, "fix", opener, text);
    },
  });
  const cancel = button("Cancel", { title: "Start nothing", onClick: () => close() });
  const body = el(
    "div",
    { class: "attn-dlg" },
    el("p", { class: "attn-dlg-item" }, item.title),
    alertList(item),
    el("p", { class: "attn-fix-job" }, (item.kind === "pr-update" && word === "Fix" ? FIX_BLOCKED : FIX_JOBS[item.kind]) ?? item.fix_note ?? "Opens a chat that fixes this item. It asks you before any write that needs approval."),
    el("div", { class: "attn-dlg-actions" }, start, cancel),
  );
  const dialog = openDialog({
    title: word === "Update" ? "Start an Update chat" : "Start a Fix chat",
    body,
    opener,
    id: "attn-fix",
    closeLabel: "Close",
    className: "attn-dialog-card",
    onClose: focusBack(p, opener),
  });
  close = dialog.close;
}

// ── Review ──────────────────────────────────────────────────────────────────

/** Starts a chat (the argument says to ride over the slot limit) or throws; marks what it took. *waiting* is told when the answer is late. */
type Starter = (rideUnparked: boolean, waiting: () => void) => Promise<string | void>;

/**
 * Whether a wait *p* asked for goes on. An opened repo is mounted again when the window changes width: its start
 * is still waited for while the page is there, or a second press would open a second chat (2026-12-23).
 */
const stillWaits = (p: Panel): boolean => onPage(p) || Boolean(p.guest && panel);

/**
 * Post a start on *ids*; null when the answer was lost and the list then showed it: one working chat that
 * was not on any of them before the post holds every one of them. An item still on the chat it was on before
 * says nothing either way: the server leaves an item of a blocked chat out of a batch.
 */
function startOr<T>(p: Panel, ids: string[], post: () => Promise<T>, waiting: () => void): Promise<{ made: T } | null> {
  const listed = getAttention().data?.items ?? [];
  const before = new Set<string>();
  for (const id of ids) {
    for (const holder of [listed.find((entry) => entry.id === id)?.working, p.worked.get(id)]) if (holder) before.add(holder.session_id);
  }
  const check = async (): Promise<boolean> => {
    const { answer, newest } = readList(p);
    const data = await answer;
    const holders = new Set<string | null>();
    for (const id of ids) {
      const found = data.items.find((entry) => entry.id === id);
      const chat = found?.working?.session_id;
      if (chat && before.has(chat)) continue;
      holders.add(chat && heldByWorkingChat(found) ? chat : null);
    }
    if (holders.size !== 1 || holders.has(null)) return false;
    if (stillWaits(p) && newest()) setAttention(data);
    return true;
  };
  return confirmStart({ ids, post, check, waiting, alive: () => stillWaits(p) });
}

const CHAT_NAMES: Record<AttentionChatAction, string> = { review: "A Review", fix: "A Fix", draft: "A Draft reply" };
const CHAT_WORDS: Record<AttentionChatAction, string> = { review: "Review", fix: "Fix", draft: "Draft reply" };

function chatStarter(p: Panel, item: AttentionItem, action: AttentionChatAction): Starter {
  return async (rideUnparked, waiting) => {
    const got = await startOr(p, [item.id], () => startAttentionChat(p.context, item.id, action, rideUnparked), waiting);
    if (!got) return undefined;
    const made = got.made;
    p.worked.set(item.id, {
      session_id: made.session_id,
      title: item.title,
      path: made.path,
      started: !made.existing,
    });
    attentionChanged();
    // The item was already held by another kind of chat: say so, never show a started Fix.
    const holder = made.holder_action;
    if (made.existing && holder && holder !== action) {
      // An action name this page does not know reads as "Another", never "undefined".
      return `${CHAT_NAMES[holder] ?? "Another"} chat already holds this item; open it, or wait for it to finish before ${CHAT_WORDS[action]}.`;
    }
    return undefined;
  };
}

function batchStarter(
  p: Panel,
  target: AttentionBatchTarget,
  name: string,
  items: AttentionItem[],
): Starter {
  return async (rideUnparked, waiting) => {
    const ids = items.map((item) => item.id);
    const got = await startOr(p, ids, () => startAttentionBatch(p.context, target, ids, rideUnparked), waiting);
    if (!got) return;
    const made = got.made;
    // The server leaves out items another chat holds; those show as held on the refresh.
    const took = made.item_ids ?? items.map((item) => item.id);
    for (const item of items) {
      if (!took.includes(item.id)) continue;
      p.worked.set(item.id, {
        session_id: made.session_id,
        title: made.title || `Review ${plural(took.length, "item")}: ${name}`,
        path: made.path,
        started: !made.existing,
      });
    }
    attentionChanged();
  };
}

/** Post one Review N and mark the items it took as worked; returns what the server left out. */
async function postMany(p: Panel, items: AttentionItem[], rideUnparked: boolean, waiting: () => void) {
  const ids = items.map((item) => item.id);
  const got = await startOr(p, ids, () => startAttentionReviewMany(p.context, ids, rideUnparked), waiting);
  if (!got) return [];
  const made = got.made;
  const took = made.item_ids ?? items.map((item) => item.id);
  for (const item of items) {
    if (!took.includes(item.id)) continue;
    p.worked.set(item.id, {
      session_id: made.session_id,
      title: made.title || `Review ${plural(took.length, "item")}`,
      path: made.path,
      started: !made.existing,
    });
  }
  attentionChanged();
  return made.skipped ?? [];
}

/**
 * Review N (2026-11-16): one chat on the selected items from any sources. The server leaves out
 * what is gone, dismissed, snoozed, personal or held by another chat and names them; the note
 * says how many.
 */
function manyStarter(p: Panel, items: AttentionItem[]): Starter {
  return async (rideUnparked, waiting) => {
    const skipped = await postMany(p, items, rideUnparked, waiting);
    if (!skipped.length) return undefined;
    // Say which were left out and why (a home item or a failed unit is kept apart on purpose).
    const titles = new Map(items.map((item) => [item.id, item.title]));
    const named = skipped.slice(0, 3).map((s) => `${titles.get(s.id) ?? "An item"} (${s.why})`);
    const more = skipped.length > 3 ? ` and ${skipped.length - 3} more` : "";
    return `Left out of the review: ${named.join("; ")}${more}.`;
  };
}

/** Start a Review N over *items* (already filtered to the ones Review can take). */
export function reviewMany(p: Panel, items: AttentionItem[], opener: HTMLElement, host: HTMLElement): Promise<void> {
  return runStart(p, manyStarter(p, items.slice(0, BATCH_MAX)), opener, host);
}

/**
 * Sources whose items never carry fenced outside text. Mirrors `_facts_lines` in
 * ae_omni_policies/attention.py: its fenced list is filled for git items (title, detail, check
 * names, branch), for `cost-over` facts (rule and subject names), for `family-over` (title) and
 * for social posts (post title); box, host, databricks, secrets and vault items state only ids,
 * numbers and counts. A source not listed here counts as fenced (the safe side).
 */
const UNFENCED_SOURCES: ReadonlySet<string> = new Set([
  "box",
  "host",
  "databricks",
  "secrets",
  "vault",
  "accounts",
  "cost",
]);
const FENCED_KINDS: ReadonlySet<string> = new Set(["cost-over"]);

/** True when `_facts_lines(item)[1]` would be non-empty on the server. */
const carriesOutsideText = (item: AttentionItem): boolean =>
  !UNFENCED_SOURCES.has(item.source) || FENCED_KINDS.has(item.kind);

/**
 * Split items into the groups the server's `review_conflicts` lets share a chat: home items alone,
 * units alone when another item has fenced outside text, the rest together; each group at most
 * BATCH_MAX. The server still checks.
 */
export function reviewGroups(items: AttentionItem[]): AttentionItem[][] {
  const home = items.filter((item) => item.source === "home");
  // GitHub issue text goes only to the confined reviewer (2026-12-12): never in a group with other sources.
  const issues = items.filter((item) => item.source === "issues");
  const left = items.filter((item) => item.source !== "home" && item.source !== "issues");
  const units = left.filter((item) => item.kind === "units");
  const others = left.filter((item) => item.kind !== "units");
  const unitsAlone = units.length > 0 && others.some(carriesOutsideText);
  const together = unitsAlone ? others : left;
  const groups: AttentionItem[][] = [];
  const add = (pool: AttentionItem[]) => {
    for (let at = 0; at < pool.length; at += BATCH_MAX) groups.push(pool.slice(at, at + BATCH_MAX));
  };
  add(together);
  if (unitsAlone) add(units);
  add(home);
  add(issues);
  return groups.filter((group) => group.length);
}

/** A second master click is ignored until the first run settles (a redraw replaces the button). */
let everythingBusy = false;

/**
 * One click, one review per safe group (the toolbar's Review all). Each finished group is kept: a
 * retry after slots-full skips items already worked, and a later group's failure reports the chats
 * that did start instead of failing the whole run.
 */
export async function reviewEverything(
  p: Panel,
  groups: AttentionItem[][],
  opener: HTMLElement,
  host: HTMLElement,
): Promise<void> {
  if (everythingBusy) return;
  everythingBusy = true;
  // Ids of every group that started in this run (the server may have left some out; those are not worked).
  const startedIds = new Set<string>();
  const start: Starter = async (rideUnparked, waiting) => {
    let started = 0;
    let left = 0;
    let failed = "";
    for (const [at, group] of groups.entries()) {
      const todo = group.filter((item) => !p.worked.has(item.id) && !startedIds.has(item.id));
      if (!todo.length) continue;
      try {
        left += (await postMany(p, todo, rideUnparked, waiting)).length;
        for (const item of todo) startedIds.add(item.id);
        started += 1;
      } catch (error) {
        if (!started || error instanceof StartAbandoned) throw error;
        // Chats exist already: show them. Slots-full still opens its dialog, and its retry resumes here.
        if (slotsFullOf(error)) {
          draw(p, true);
          throw error;
        }
        const group_ = `group ${at + 1} of ${groups.length} (${plural(todo.length, "item")})`;
        // A lost answer is not a failure.
        failed =
          error instanceof StartUnconfirmed || error instanceof StartPending
            ? `${group_} is not confirmed; look for its chat in the list on the left`
            : startVerdict(error) === "made"
              ? `${group_}: ${describeError(error).replace(/\.$/, "")}`
              : `${group_} failed (${describeError(error)})`;
        break;
      }
    }
    const parts: string[] = [];
    if (failed) parts.push(`${plural(started, "chat")} started; ${failed}.`);
    else if (started > 1 && groups.some((group) => group[0]?.source === "issues"))
      parts.push(`${started} chats started: GitHub issues are reviewed in a chat of their own that can only read.`);
    if (left) parts.push(`${left} left out of the review.`);
    return parts.join(" ") || undefined;
  };
  // Stays set through a slots-full dialog until it is answered or closed (runStart's onSettled).
  await runStart(p, start, opener, host, "review", null, () => {
    everythingBusy = false;
  });
}

/** Read the list again and draw it (the table's actions call this after a change). */
export const reloadPanel = (p: Panel, fresh = false): Promise<void> => refresh(p, fresh);

/** Take the "Still starting" line away, from the row's message line and from *scope*. */
function unsayStarting(p: Panel, rowId: string | null, scope: HTMLElement): void {
  if (rowId) p.table?.message(p, rowId, null);
  for (const node of scope.querySelectorAll(".flash")) if (node.textContent === STILL_STARTING) node.remove();
}

async function runStart(
  p: Panel,
  start: Starter,
  opener: HTMLElement,
  host: HTMLElement,
  what = "review",
  rowId: string | null = null,
  onSettled?: () => void,
): Promise<void> {
  let dialogOpen = false;
  // A start from outside the list (the Overview board's Review all, 2026-12-11) gets its note beside its button. Read
  // before the start: the redraw that follows replaces the list's own buttons.
  const outside = !p.root.contains(opener);
  // An item can show twice (the Overview's urgent block and its list row, 2026-12-09): the note goes to the copy the
  // user acted on, read before the redraw replaces it, and to the list row when that is unknown.
  const fromUrgent = !!(opener.closest(".nt-urgent") ?? host.closest(".nt-urgent"));
  const actedId = rowId ?? host.closest<HTMLElement>(".attn-row")?.dataset.id;
  // The place that asked, or the one mounted in its stead.
  const at = (): Panel => (onPage(p) || !p.guest ? p : ([...guests].at(-1) ?? panel ?? p));
  // Where a note goes now: a redraw replaces the row the click came from.
  const spot = (): HTMLElement => {
    const rows = [...at().root.querySelectorAll<HTMLElement>(".attn-row")].filter((r) => r.dataset.id === actedId);
    const row = rows.find((r) => !!r.closest(".nt-urgent") === fromUrgent) ?? rows.find((r) => !r.closest(".nt-urgent")) ?? rows[0];
    return row?.querySelector<HTMLElement>(".attn-text") ?? (outside && host.isConnected ? host : at().root);
  };
  const say = (words: string, kind: "info" | "error"): void => {
    if (rowId) sayInRow(at(), rowId, words, kind, spot());
    else flash(spot(), words, kind);
  };
  let held: HTMLButtonElement | null = null;
  let late = false;
  const waiting = (): void => {
    late = true;
    if (opener instanceof HTMLButtonElement) {
      held = opener;
      held.disabled = true;
    }
    if (!(outside ? host : at().root).textContent?.includes(STILL_STARTING)) say(STILL_STARTING, "info");
  };
  // The waiting line leaves and the button comes back.
  const settle = (): void => {
    if (!late) return;
    if (held) held.disabled = false;
    unsayStarting(at(), rowId, outside ? host : at().root);
  };
  try {
    const note = await start(false, waiting);
    settle();
    draw(at(), true);
    void refresh(at());
    if (note) say(note, "info");
  } catch (error) {
    const full = slotsFullOf(error);
    if (error instanceof StartAbandoned) return;
    if (error instanceof StartPending) {
      say(STILL_STARTING, "info");
      return;
    }
    // A wait that ends here, in slots full too, takes its line and its button's hold with it.
    settle();
    if (full) {
      dialogOpen = true;
      openSlotsFull(p, full, opener, start, what, onSettled);
    } else if (error instanceof StartUnconfirmed) {
      draw(at(), true);
      say(NOT_CONFIRMED, "info");
    } else if (startVerdict(error) === "made") {
      // The chat is there without its brief: the server's own sentence says what to do about it.
      draw(at(), true);
      say(describeError(error), "error");
      // The read shows the chat on its row; without the table that redraws the line away, so it is said again.
      await refresh(at());
      say(describeError(error), "error");
    } else if (rowId) sayInRow(p, rowId, `Could not start the ${what} (${describeError(error)}).`, "error", host);
    else flash(host, `Could not start the ${what} (${describeError(error)}).`, "error");
  } finally {
    // The slots-full dialog settles the run when it closes; every other path settles here.
    if (!dialogOpen) onSettled?.();
  }
}

function startChat(
  p: Panel,
  item: AttentionItem,
  action: AttentionChatAction,
  opener: HTMLElement,
  text: HTMLElement,
) {
  const what = action === "fix" ? `${fixWord(item)} chat` : action === "draft" ? "draft chat" : "review";
  return runStart(p, chatStarter(p, item, action), opener, text, what, item.id);
}

/** The items a line's Review all would take: Review offered, not held, not assigned elsewhere, not another person's issue, not just started. */
export function reviewable(p: { worked: Map<string, unknown> }, items: AttentionItem[]): AttentionItem[] {
  return items.filter(
    (item) =>
      actionsOf(item).includes("review") && !held(item) && !assignedElsewhere(item, viewerLogin()) && !notForYou(item) && !p.worked.has(item.id),
  );
}

/**
 * A Review all button over `pool` (a line's items, or a source's items across its lines). The
 * source form posts `{source}` and reads "Review N" (the line form says "Review all N").
 */
export function reviewAllNode(
  p: Panel,
  line: Line,
  target: AttentionBatchTarget,
  pool: AttentionItem[],
  data: AttentionOverview,
  scope: "line" | "source" = "line",
): HTMLButtonElement | null {
  if (!data.can_chat) return null;
  const all = reviewable(p, pool);
  // A source's Review shows at one item (Box health with one failed unit reads "Review 1"); a line's Review all needs two.
  if (all.length < (scope === "source" ? 1 : 2)) return null;
  const take = all.slice(0, BATCH_MAX);
  const noun = scope === "source" ? "Review" : "Review all";
  const words =
    all.length > BATCH_MAX ? `Review ${BATCH_MAX} of ${all.length}` : `${noun} ${all.length}`;
  const node = el("button", {
    type: "button",
    class: scope === "source" ? "btn btn-secondary attn-review-all attn-review-source" : "btn btn-secondary attn-review-all",
    title: `Opens one chat that reads every item in this ${scope === "source" ? "source" : "line"} and reports one root cause per item. It changes nothing.`,
    "aria-label": `${words} in ${line.name}`,
    "data-focus": `${line.id}:review-all`,
  });
  node.append(listCheckIcon(), el("span", {}, words));
  node.addEventListener("click", (event) => {
    // The line folds on a click; this button is not the fold.
    event.stopPropagation();
    if (node.disabled) return;
    node.disabled = true;
    const host = node.closest<HTMLElement>("[data-line]") ?? node;
    void runStart(p, batchStarter(p, target, line.name, take), node, host).finally(() => {
      node.disabled = false;
    });
  });
  return node;
}

/** Start one source's own Review (what its line's Review N does), from the Review all menu of a card list (2026-12-22). */
export async function reviewSource(p: Panel, block: Block, opener: HTMLElement, host: HTMLElement): Promise<void> {
  if (sourcesBusy.has(block.source)) return;
  // Out until its answer, or until its slots-full dialog closes. The menu may be redrawn meanwhile, so its line is found again.
  const busy = (on: boolean): void => {
    if (on) sourcesBusy.add(block.source);
    else sourcesBusy.delete(block.source);
    p.root.querySelector(`[data-focus="tool:review-source:${block.source}"]`)?.setAttribute("aria-disabled", String(on));
  };
  busy(true);
  const start = batchStarter(p, { source: block.source }, block.name, sourceReviewable(p, block).slice(0, BATCH_MAX));
  await runStart(p, start, opener, host, "review", null, () => busy(false));
}

const sourcesBusy = new Set<AttentionSource>();

/** Whether *source*'s Review from the menu is on its way. */
export const reviewingSource = (source: AttentionSource): boolean => sourcesBusy.has(source);

/** The items of *block* its Review may take: reviewable, and of a kind this page knows. */
export const sourceReviewable = (p: Panel, block: Block): AttentionItem[] =>
  reviewable(p, block.groups.filter((group) => group.key !== "other").flatMap((group) => group.items));

/**
 * The Overview's Home security button (2026-12-10): Investigate starts the same chat as the Home security
 * source's Review in this panel (the source batch, `{source: "home"}`), on every open home alert it may take;
 * once a chat holds them the button opens it. Same rules as the panel's own button: only a viewer who can
 * start chats, never an item held, assigned elsewhere or just started.
 */
export function homeInvestigatorFor(p: Panel): HomeInvestigator {
  const look = (): { take: AttentionItem[]; work: Worked | null } => {
    const data = getAttention().data;
    if (!data?.can_chat) return { take: [], work: null };
    const items = data.items.filter((item) => item.source === "home");
    const take = reviewable(p, items).slice(0, BATCH_MAX);
    const work = take.length ? null : (items.map((item) => workingOf(p, item)).find((w) => w !== null) ?? null);
    return { take, work };
  };
  return {
    action: () => {
      const { take, work } = look();
      return take.length ? "investigate" : work ? "chat" : "open";
    },
    run: async (opener, host) => {
      const { take, work } = look();
      if (take.length) {
        // aria-disabled, not disabled: a disabled button drops keyboard focus to the page (review round 1).
        if (opener.getAttribute("aria-disabled") === "true") return;
        opener.setAttribute("aria-disabled", "true");
        try {
          await runStart(p, batchStarter(p, { source: "home" }, SOURCE_NAMES.home, take), opener, host, "investigation");
        } finally {
          opener.removeAttribute("aria-disabled");
        }
      } else if (work) {
        try {
          await p.context.navigation.openSession(work.session_id);
        } catch (error) {
          flash(host, `Could not open the chat (${describeError(error)}). It is at ${work.path}.`, "error");
        }
      }
    },
  };
}

function openSlotsFull(
  p: Panel,
  full: SlotsFull,
  opener: HTMLElement,
  start: Starter,
  what = "review",
  onClosed?: () => void,
): void {
  const status = el("div", { class: "attn-dlg-status", "aria-live": "polite" });
  let close: () => void = () => undefined;
  const copy = button("Copy brief", {
    title: "Copy the brief to start the chat yourself once a slot is free",
    onClick: async () => {
      replaceChildren(status, []);
      if (full.brief && (await copyText(full.brief))) {
        replaceChildren(status, [notice("Copied the brief.", "ok")]);
      } else {
        replaceChildren(status, [
          notice("The clipboard is unavailable here. Select the brief below and copy it.", "info"),
          el("pre", { class: "attn-brief" }, full.brief || "The server sent no brief."),
        ]);
      }
    },
  });
  const anyway = button("Start anyway (over the slot limit)", {
    kind: "primary",
    title: "Start the chat now, over the slot limit. Nothing is started until you press this.",
    onClick: async () => {
      replaceChildren(status, []);
      const waiting = (): void => {
        if (!status.textContent) replaceChildren(status, [notice(STILL_STARTING, "info")]);
      };
      try {
        await start(true, waiting);
        close();
        draw(p, true);
        void refresh(p);
      } catch (error) {
        if (error instanceof StartAbandoned) return;
        const late = error instanceof StartUnconfirmed || error instanceof StartPending;
        const made = startVerdict(error) === "made";
        if (made) void refresh(p);
        const words = late ? (error as Error).message : made ? describeError(error) : `Could not start the ${what} (${describeError(error)}).`;
        // The dialog may have been closed during the wait: then the page says it.
        if (status.isConnected) replaceChildren(status, [notice(words, late ? "info" : "error")]);
        else flash(p.root, words, late ? "info" : "error");
      }
    },
  });
  const holders = full.working.map((holder) => el("li", {}, holder.title));
  const body = el(
    "div",
    { class: "attn-dlg" },
    el(
      "p",
      {},
      full.limit
        ? `All ${plural(full.limit, "slot")} are taken, so a new chat would go over the limit.`
        : "All slots are taken, so a new chat would go over the limit.",
    ),
    holders.length ? el("p", { class: "meta" }, "Chats holding them:") : null,
    holders.length ? el("ul", { class: "attn-holders" }, ...holders) : null,
    // A draft's 409 carries no brief (2026-12-11), so there is nothing to copy.
    el("div", { class: "attn-dlg-actions" }, full.brief ? copy : null, anyway),
    status,
  );
  const dialog = openDialog({
    title: `No free slot for a ${what === "review" ? "review" : what === "draft chat" ? "draft" : "Fix"} chat`,
    body,
    opener,
    id: "attn-slots",
    closeLabel: "Close",
    className: "attn-dialog-card",
    onClose: () => {
      focusBack(p, opener)();
      onClosed?.();
    },
  });
  close = dialog.close;
}

// ── Dismiss ─────────────────────────────────────────────────────────────────

function openDismiss(p: Panel, item: AttentionItem, opener: HTMLElement): void {
  const box = item.source === "box";
  const id = `attn-reason-${slug(item.id)}`;
  const field: HTMLInputElement | HTMLSelectElement = box
    ? el(
        "select",
        { id, class: "attn-reason" },
        el("option", { value: "" }, "No reason"),
        ...BOX_REASONS.map((reason) => el("option", { value: reason }, reason)),
      )
    : el("input", {
        id,
        class: "attn-reason",
        type: "text",
        maxlength: String(REASON_MAX),
        placeholder: "Why (optional)",
        autocomplete: "off",
      });
  const status = el("div", { class: "attn-dlg-status", "aria-live": "polite" });
  let close: () => void = () => undefined;
  const dismiss = button("Dismiss", {
    kind: "primary",
    title: "Hide this item until it gets worse or the dismissal runs out",
    onClick: async () => {
      replaceChildren(status, []);
      try {
        await dismissAttention(p.context, item.id, field.value.trim().slice(0, REASON_MAX));
        forgetHistory(item.id);
      } catch (error) {
        replaceChildren(status, [notice(`Could not dismiss (${describeError(error)}).`, "error")]);
        return;
      }
      close();
      showUndo(p, item);
      await refresh(p);
    },
  });
  const cancel = button("Cancel", { title: "Leave the item as it is", onClick: () => close() });
  const body = el(
    "div",
    { class: "attn-dlg" },
    el("p", { class: "attn-dlg-item" }, item.title),
    item.meta ? el("p", { class: "meta" }, item.meta) : null,
    el("label", { class: "attn-dlg-label", for: id }, box ? "Reason" : "Reason (optional)"),
    field,
    el(
      "p",
      { class: "attn-comes-back" },
      `Comes back if ${item.back_if}, or on ${comesBackOn(item.expires_days)}`,
    ),
    el("div", { class: "attn-dlg-actions" }, dismiss, cancel),
    status,
  );
  const dialog = openDialog({
    title: "Dismiss this item",
    body,
    opener,
    id: "attn-dismiss",
    closeLabel: "Close",
    className: "attn-dialog-card",
    onClose: focusBack(p, opener),
  });
  close = dialog.close;
}

function showUndo(p: Panel, item: AttentionItem): void {
  if (p.undo) clearTimeout(p.undo);
  const host = part(p, ".attn-toast");
  const clear = () => {
    host.replaceChildren();
    p.undo = null;
  };
  const undo = button("Undo", {
    title: "Bring this item back",
    onClick: async () => {
      if (p.undo) clearTimeout(p.undo);
      try {
        await restoreAttention(p.context, item.id);
        forgetHistory(item.id);
        clear();
        await refresh(p);
      } catch (error) {
        replaceChildren(host, [notice(`Could not undo (${describeError(error)}).`, "error")]);
      }
    },
  });
  replaceChildren(host, [
    el("div", { class: "attn-undo", role: "status" }, el("span", { class: "attn-undo-text" }, `Dismissed: ${item.title}`), undo),
  ]);
  p.undo = setTimeout(clear, UNDO_MS);
}

function skipFromFold(p: Panel, item: AttentionItem): HTMLButtonElement {
  const skip = el("button", {
    type: "button",
    class: "attn-review-all attn-restore attn-skip",
    title: "Skip this post: it leaves the Social plan and stops counting toward the week",
    "aria-label": `Skip post ${item.title}`,
  });
  skip.append(skipIcon(), el("span", {}, "Skip post"));
  registerPlanButton(item.slot as string, skip);
  skip.addEventListener("click", () => {
    if (skip.disabled) return;
    void changePlan(p, item, "skip");
  });
  return skip;
}

/** The dismissed items as a list with their Restore actions (the old fold and the Needs you table share it). */
export function dismissedList(
  p: Panel,
  items: AttentionItem[],
  listId: string,
  hidden: boolean,
  /** The Dismissed bar's rows (2026-12-15): title over origin, then this "dismissed ..." time, Restore, the reason. */
  dismissedWhen?: (item: AttentionItem) => string,
): HTMLElement {
  return el(
    "ul",
    { class: "attn-dismissed-list", id: listId, hidden },
    ...items.map((item) => {
      const reason = item.dismissed?.reason ?? "";
      const until = dateOf(item.dismissed?.expires_at);
      // Quiet rows (2026-11-08): no "Dismissed" pill (the fold says it), a compact Restore styled
      // like Review all and level with the title, one detail line, and the reason on one line that
      // opens to its full text on a click or tap.
      let row: HTMLElement;
      const restore = el("button", {
        type: "button",
        class: "attn-review-all attn-restore",
        "data-focus": `${item.id}:restore`,
        title: "Put this item back in Needs you",
        "aria-label": `Restore ${item.title}`,
      });
      restore.append(restoreIcon(), el("span", {}, "Restore"));
      restore.addEventListener("click", async () => {
        if (restore.disabled) return;
        restore.disabled = true;
        try {
          await restoreAttention(p.context, item.id);
          forgetHistory(item.id);
          await refresh(p);
        } catch (error) {
          sayInRow(p, item.id, `Could not restore (${describeError(error)}).`, "error", row);
        } finally {
          restore.disabled = false;
        }
      });
      // A Social post hidden before Skip existed: Skip post turns the old hide into a real skip (the plan changes).
      const skip: HTMLElement | null = item.source === "social" && item.slot ? skipFromFold(p, item) : null;
      const why: HTMLElement | null = reason
        ? el(
            "button",
            { type: "button", class: "attn-dismissed-reason", title: reason, "aria-expanded": "false", "data-focus": `${item.id}:reason` },
            reason,
          )
        : null;
      why?.addEventListener("click", () => {
        const open = why.getAttribute("aria-expanded") !== "true";
        why.setAttribute("aria-expanded", String(open));
      });
      if (dismissedWhen) {
        const when = dismissedWhen(item);
        const barRow: HTMLElement = el(
          "li",
          { "data-id": item.id },
          el("div", { class: "nt-fbar-ft" }, el("b", {}, item.title), el("span", {}, originOf(item))),
          when ? el("span", { class: "nt-fbar-back is-muted" }, when) : null,
          skip,
          restore,
          why,
        );
        restore.classList.replace("attn-review-all", "btn");
        restore.classList.add("btn-quiet", "nt-fbar-btn");
        row = barRow;
        return row;
      }
      row = el(
        "li",
        { class: "attn-dismissed-row", "data-id": item.id },
        el("span", { class: "attn-title" }, item.title),
        // Skip post and Restore side by side in the button column (a row with no Skip keeps Restore alone).
        skip ? el("span", { class: "attn-fold-acts" }, skip, restore) : restore,
        el(
          "span",
          { class: "attn-meta" },
          [originOf(item), until ? `back ${until}` : ""].filter(Boolean).join(" · "),
        ),
        why,
      );
      return row;
    }),
  );
}

export function dismissedNode(p: Panel, items: AttentionItem[]): HTMLElement | null {
  if (!items.length) return null;
  const listId = "attn-dismissed-list";
  const head = el(
    "button",
    {
      type: "button",
      class: "attn-dismissed-head",
      "aria-expanded": String(p.dismissedOpen),
      "aria-controls": listId,
      title: "Items you hid. Restore brings one back.",
    },
    chevronIcon(),
    `Dismissed (${items.length})`,
  );
  const list = dismissedList(p, items, listId, !p.dismissedOpen);
  head.addEventListener("click", () => {
    p.dismissedOpen = !p.dismissedOpen;
    head.setAttribute("aria-expanded", String(p.dismissedOpen));
    list.hidden = !p.dismissedOpen;
  });
  return el("div", { class: "attn-dismissed" }, head, list);
}

// ── lines ───────────────────────────────────────────────────────────────────

function lineHead(
  p: Panel,
  line: Line,
  open: boolean,
  className: string,
  labelId: string,
  redraw: () => void,
  extra: HTMLElement | null = null,
): HTMLElement {
  const worst = !open && line.worst ? line.worst.title : "";
  const head = el(
    "div",
    { class: `attn-line ${className}` },
    el("span", { class: "attn-chev", "aria-hidden": "true" }, chevronIcon()),
    el(
      "span",
      { class: "attn-label", id: labelId },
      el("span", { class: "attn-name" }, line.name),
      " ",
      el(
        "span",
        {
          class: line.urgent ? "attn-n attn-n-urgent" : "attn-n",
          // A phone shows this as a number badge (style.css); the words stay for a screen reader.
          role: "img",
          "aria-label": countsText(line.urgent, line.review, line.working),
          "data-total": String(line.urgent + line.review),
        },
        countsText(line.urgent, line.review, line.working),
      ),
      worst ? " " : null,
      worst ? el("span", { class: "attn-worst" }, worst) : null,
    ),
    extra,
  );
  head.addEventListener("click", () => {
    saveFold(line.id, !open);
    p.current = `line:${line.id}`;
    redraw();
  });
  return head;
}

function groupNode(
  p: Panel,
  group: Group,
  open: boolean,
  data: AttentionOverview,
  phone: boolean,
  redraw: () => void,
  single = false,
): HTMLElement {
  const limit = phone ? ROWS_SHOWN_PHONE : ROWS_SHOWN;
  const expanded = p.more.has(group.id);
  const shown = expanded ? group.items : group.items.slice(0, limit);
  const rest = group.items.length - shown.length;
  const labelId = `attn-l-${slug(group.id)}`;
  const rows = el(
    "div",
    {
      class: "attn-rows",
      role: "group",
      "aria-label": `${group.name}, ${plural(group.items.length, "item")}`,
      hidden: !open,
    },
    ...shown.map((item) => rowNode(p, item, data)),
  );
  if (group.items.length > limit) {
    const more = el(
      "button",
      {
        type: "button",
        class: "linkish attn-more",
        "aria-expanded": String(expanded),
        title: expanded ? "Show only the first rows again" : "Show every row in this group",
      },
      expanded ? "Show fewer" : `Show ${rest} more`,
    );
    more.addEventListener("click", () => {
      if (p.more.has(group.id)) p.more.delete(group.id);
      else p.more.add(group.id);
      redraw();
    });
    rows.appendChild(more);
  }
  return el(
    "li",
    {
      class: "attn-child bh-todo",
      role: "treeitem",
      "aria-level": "2",
      "aria-expanded": String(open),
      "aria-labelledby": labelId,
      "data-key": `line:${group.id}`,
      "data-line": group.id,
      tabindex: "-1",
    },
    lineHead(
      p,
      group,
      open,
      "bh-todo-h",
      labelId,
      redraw,
      // A source with one group shows only the source button; this one would repeat it.
      group.key === "other" || single
        ? null
        : reviewAllNode(p, group, { line: group.key }, group.items, data),
    ),
    rows,
  );
}

function blockNode(
  p: Panel,
  block: Block,
  open: boolean,
  openOf: (id: string) => boolean,
  data: AttentionOverview,
  phone: boolean,
  redraw: () => void,
): HTMLElement {
  const labelId = `attn-l-${slug(block.id)}`;
  const real = block.groups.filter((group) => group.key !== "other");
  const sourceButton = reviewAllNode(
    p,
    block,
    { source: block.source },
    real.flatMap((group) => group.items),
    data,
    "source",
  );
  return el(
    "li",
    {
      class: "attn-parent",
      role: "treeitem",
      "aria-level": "1",
      "aria-expanded": String(open),
      "aria-labelledby": labelId,
      "data-key": `line:${block.id}`,
      "data-line": block.id,
      tabindex: "-1",
    },
    lineHead(p, block, open, "attn-parent-line", labelId, redraw, sourceButton),
    el(
      "ul",
      { class: "attn-children", role: "group", "aria-label": `${block.name} groups`, hidden: !open },
      ...block.groups.map((group) =>
        groupNode(p, group, openOf(group.id), data, phone, redraw, real.length === 1),
      ),
    ),
  );
}

// ── the tree's keyboard ─────────────────────────────────────────────────────

function visibleItems(tree: HTMLElement): HTMLElement[] {
  return [...tree.querySelectorAll<HTMLElement>('[role="treeitem"]')].filter(
    (item) => !item.parentElement?.closest("[hidden]"),
  );
}

function setCurrent(p: Panel, tree: HTMLElement, key: string | null): void {
  p.current = key;
  for (const item of tree.querySelectorAll<HTMLElement>('[role="treeitem"]')) {
    item.tabIndex = item.dataset.key === key ? 0 : -1;
  }
}

function onTreeKey(p: Panel, tree: HTMLElement, event: KeyboardEvent): void {
  const item = event.target as HTMLElement;
  if (item.getAttribute("role") !== "treeitem") return;
  const items = visibleItems(tree);
  const at = items.indexOf(item);
  const expandable = item.hasAttribute("aria-expanded");
  const open = item.getAttribute("aria-expanded") === "true";
  const go = (target: HTMLElement | undefined) => {
    if (!target) return;
    event.preventDefault();
    setCurrent(p, tree, target.dataset.key ?? null);
    target.focus();
  };
  const toggle = (next: boolean) => {
    event.preventDefault();
    const id = item.dataset.line;
    if (!id) return;
    saveFold(id, next);
    p.current = item.dataset.key ?? null;
    draw(p, true);
  };
  switch (event.key) {
    case "ArrowDown":
      return go(items[at + 1]);
    case "ArrowUp":
      return go(items[at - 1]);
    case "Home":
      return go(items[0]);
    case "End":
      return go(items[items.length - 1]);
    case "ArrowRight":
      if (expandable && !open) return toggle(true);
      if (expandable && open) {
        return go(items[at + 1] && item.contains(items[at + 1]) ? items[at + 1] : undefined);
      }
      return;
    case "ArrowLeft":
      if (expandable && open) return toggle(false);
      return go(item.parentElement?.closest<HTMLElement>('[role="treeitem"]') ?? undefined);
    case "Enter":
    case " ":
      if (expandable) return toggle(!open);
      return;
    default:
  }
}

// ── drawing ─────────────────────────────────────────────────────────────────

/** Expand the urgent lines and close the rest, or close every line (the header's buttons). */
function setAll(p: Panel, blocks: Block[], mode: "urgent" | "none"): void {
  for (const block of blocks) {
    saveFold(block.id, mode === "urgent" && block.urgent > 0);
    for (const group of block.groups) saveFold(group.id, mode === "urgent" && group.urgent > 0);
  }
  draw(p, true);
}

function focusMark(p: Panel): string | null {
  const active = document.activeElement;
  if (!(active instanceof HTMLElement) || !p.root.contains(active)) return null;
  const control = active.closest<HTMLElement>("[data-focus]");
  if (control?.dataset.focus) return `focus:${control.dataset.focus}`;
  const keyed = active.closest<HTMLElement>("[data-key]");
  return keyed?.dataset.key ? `key:${keyed.dataset.key}` : null;
}

function restoreMark(p: Panel, mark: string | null): void {
  if (!mark) return;
  const [kind, ...rest] = mark.split(":");
  const value = rest.join(":");
  const target =
    kind === "focus"
      ? [...p.root.querySelectorAll<HTMLElement>("[data-focus]")].find((n) => n.dataset.focus === value)
      : [...p.root.querySelectorAll<HTMLElement>("[data-key]")].find((n) => n.dataset.key === value);
  // The split button's arrow and menu leave when nothing is left to choose: the focus lands on Review all.
  const survivor = !target && value.startsWith("tool:review-") ? p.root.querySelector<HTMLElement>('[data-focus="tool:review-all"]') : null;
  (target ?? survivor)?.focus({ preventScroll: true });
}

/** A confirm for a pull request the list no longer has must not wait for Your move to open it. */
function forgetUnlisted(data: AttentionOverview): void {
  const listed = new Set([...data.items, ...(data.snoozed ?? [])].map((entry) => urlKey(entry.url)));
  // A question asked in an opened repo goes with its row there (repoRows.ts), not with this list.
  const guestHolds = (key: string): boolean => elsewhere(panel!, askedIn.get(key) ?? pressing.get(key));
  for (const key of [...pressing.keys()]) if (!listed.has(key) && !guestHolds(key)) pressing.delete(key);
  for (const key of [...readCards.keys()]) {
    if (!listed.has(key) && !mergingNode(key) && !mergedRows.has(key) && !guestHolds(key)) {
      dropConfirm(key, "needs-you");
      readCards.delete(key);
    }
  }
}

/**
 * Draw *p* again; *force* redraws even when the data is unchanged. An action's redraw also draws the page's other
 * places, so a started chat or an open merge question shows the same in both.
 */
export function draw(p: Panel, force = false): void {
  if (p.guest) p.guest();
  else drawPanel(p, force);
  if (force) drawOthers(p);
}

/** Draw the page's places other than *p*. */
function drawOthers(p: Panel): void {
  if (panel && panel !== p) drawPanel(panel, true);
  for (const guest of guests) if (guest !== p) guest.guest?.();
}

/** Draw the whole panel from the store. */
function drawPanel(p: Panel, force: boolean): void {
  const { data, error } = getAttention();
  const filter = getFilter();
  const phone = isPhone();
  const signature = JSON.stringify([data, error ? describeError(error) : null, filter, phone, p.stopReread !== null]);
  if (!force && signature === p.drawn) return;
  // A rebuild between a menu press and its click would lose the click.
  if (p.table && deferForMenuPress(() => void (panel === p && draw(p, true)))) return;
  p.drawn = signature;
  const mark = focusMark(p);
  if (p.table) {
    // A confirm for a pull request the list no longer has must not wait for Your move to open it.
    if (data) forgetUnlisted(data);
    const reopenMenu = holdRowMenu();
    p.table.draw(p, { data, error, filter, phone });
    restoreMark(p, mark);
    reopenMenu();
    return;
  }
  const counts = part(p, ".attn-counts");
  const tools = part(p, ".attn-tools");
  const notes = part(p, ".attn-notes");
  const body = part(p, ".attn-body");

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
    replaceChildren(notes, notesList);
    replaceChildren(body, [error ? null : el("p", { class: "meta" }, "Reading...")]);
    return;
  }
  if (p.stopReread) notesList.push(el("p", { class: "attn-rereading meta" }, REREADING_WORDS));
  for (const words of data.unknown) notesList.push(el("p", { class: "attn-unknown meta" }, words));
  if (filter) {
    const listed = attentionView(data).items;
    const shown = listed.filter((item) => item.source === filter).length;
    const words = `Showing ${shown} of ${listed.length}`;
    const clear = el(
      "button",
      {
        type: "button",
        class: "attn-chip",
        title: "Show every source again",
        "aria-label": `${words}, only ${SOURCE_NAMES[filter]}. Show all`,
      },
      `${words} · ${SOURCE_NAMES[filter]} · Show all`,
    );
    clear.addEventListener("click", () => setFilter(null));
    notesList.push(el("div", { class: "attn-filter" }, clear));
  }
  replaceChildren(notes, notesList);

  forgetUnlisted(data);
  const all = buildBlocks(data.items);
  const blocks = filter ? all.filter((block) => block.source === filter) : all;
  const defaults = defaultOpen(blocks, phone);
  const openOf = (id: string) => rememberedFold(id) ?? defaults.get(id) ?? false;
  // This older list view shows no marker; it only keeps the seen ids and never reopens a line.
  markNewUrgent(all.flatMap((block) => [block, ...block.groups]), openOf);
  const view = attentionView(data);
  const dismissed = view.dismissed.filter((item) => !filter || item.source === filter);
  const redraw = () => draw(p, true);

  counts.textContent = !view.empty
    ? countsText(view.urgent, view.review, view.working)
    : "";
  replaceChildren(tools, [
    blocks.length
      ? toolButton("Expand urgent", chevronsDownIcon(), {
          title: "Open the sources and groups that have an urgent item, and close the rest",
          onClick: () => setAll(p, all, "urgent"),
        })
      : null,
    blocks.length
      ? toolButton("Collapse all", chevronsUpIcon(), {
          title: "Close every source and group",
          onClick: () => setAll(p, all, "none"),
        })
      : null,
  ]);

  let tree: HTMLElement | null = null;
  if (blocks.length) {
    tree = el(
      "ul",
      { class: "attn-tree", role: "tree", "aria-label": "Needs you" },
      ...blocks.map((block) => blockNode(p, block, openOf(block.id), openOf, data, phone, redraw)),
    );
    const treeNode = tree;
    treeNode.addEventListener("keydown", (event) => onTreeKey(p, treeNode, event));
    treeNode.addEventListener("focusin", (event) => {
      const item = (event.target as HTMLElement).closest<HTMLElement>('[role="treeitem"]');
      if (item && event.target === item) setCurrent(p, treeNode, item.dataset.key ?? null);
    });
    const items = visibleItems(treeNode);
    const stop = items.find((item) => item.dataset.key === p.current) ?? items[0];
    setCurrent(p, treeNode, stop?.dataset.key ?? null);
  }
  replaceChildren(body, [
    tree ??
      (view.empty || filter
        ? el(
            "p",
            { class: "attn-empty" },
            ...(view.empty && !filter && data.unknown.length === 0
              ? [checkIcon(), emptyText(data.read_at)]
              : ["Nothing needs you."]),
          )
        : null),
    data.more ? el("p", { class: "attn-more meta" }, `${data.more} more not shown`) : null,
    dismissedNode(p, dismissed),
  ]);
  restoreMark(p, mark);
}

// ── activate ────────────────────────────────────────────────────────────────

function stopListening(): void {
  panel?.stopReread?.();
  // A new page starts with every start button on; a wait left behind ends by itself.
  resetStarts();
  stopStore?.();
  stopStore = null;
  stopCards?.();
  stopCards = null;
  if (onFocus) {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
    onFocus = null;
  }
  if (phoneQuery && onPhone) phoneQuery.removeEventListener?.("change", onPhone);
  phoneQuery = null;
  onPhone = null;
}

/** Read and draw the panel *root* (from attentionSection), again on every focus and refresh; *options.waiting* false skips the Dashboard link's read. */
export function activateAttention(
  context: ExtensionContext,
  root: HTMLElement,
  options: { waiting?: boolean; table?: TableHooks } = {},
): void {
  // A box admin who is not an OmniGent admin is not sent to the Dashboard's Your move read.
  const waiting = options.waiting !== false;
  stopListening();
  const mine = ++generation;
  const p: Panel = {
    context,
    root,
    table: options.table ?? null,
    openRow: null,
    more: new Set(),
    worked: new Map(),
    dismissedOpen: false,
    current: null,
    undo: null,
    drawn: "",
    lastFilter: getFilter(),
    waitSeq: 0,
    stopReread: null,
  };
  panel = p;
  stopStore = onAttention(() => {
    if (panel !== p) return;
    const filter = getFilter();
    // Filtering to a source opens its line, so the card's link lands on something visible.
    if (filter && filter !== p.lastFilter) saveFold(`attn.${filter}`, true);
    const filtered = filter !== p.lastFilter;
    p.lastFilter = filter;
    // A chat started from here stays marked until the server lists the item as held or gone.
    const items = getAttention().data?.items;
    if (items) {
      let dropped = false;
      for (const id of [...p.worked.keys()]) {
        const found = items.find((item) => item.id === id);
        if (!found || found.working) dropped = p.worked.delete(id) || dropped;
      }
      if (dropped) attentionChanged();
    }
    draw(p, filtered);
  });
  stopCards = onCardState(() => {
    if (panel === p) draw(p, true);
  });
  setHomeInvestigator(homeInvestigatorFor(p));
  draw(p, true);
  void refresh(p);
  if (waiting) void readWaiting(p);
  setRereader(() => {
    if (panel !== p) return;
    void refresh(p);
    if (waiting) void readWaiting(p);
  });
  registerRefresh("attention", () => {
    if (generation !== mine) return undefined;
    if (waiting) void readWaiting(p);
    return refresh(p, true);
  });
  onFocus = () => {
    if (document.visibilityState !== "visible") return;
    void refresh(p);
    if (waiting) void readWaiting(p);
  };
  window.addEventListener("focus", onFocus);
  document.addEventListener("visibilitychange", onFocus);
  if (typeof window.matchMedia === "function") {
    phoneQuery = window.matchMedia(PHONE_QUERY);
    onPhone = () => draw(p);
    phoneQuery.addEventListener?.("change", onPhone);
  }
}

/**
 * A second place on the page that draws rows of this list (an opened repo's pull requests and alerts, 2026-12-23).
 * Its rows come from `rowNode`, so the buttons, the questions before a merge or a fix, the double press guards and
 * the error sentences are the list's own; *table* gives the frame and *redraw* draws the place again.
 */
export function guestPanel(
  context: ExtensionContext,
  root: HTMLElement,
  table: Omit<TableHooks, "draw">,
  redraw: () => void,
): { panel: Panel; stop: () => void } {
  const alone = new Map<string, Worked>();
  const p: Panel = {
    context,
    root,
    table: { ...table, draw: redraw },
    openRow: null,
    more: new Set(),
    // The chats started from the list and from here are one record.
    get worked() {
      return panel?.worked ?? alone;
    },
    dismissedOpen: false,
    current: null,
    undo: null,
    drawn: "",
    lastFilter: null,
    waitSeq: 0,
    stopReread: null,
    guest: redraw,
  };
  guests.add(p);
  return { panel: p, stop: () => void guests.delete(p) };
}

export function deactivateAttention(): void {
  generation++;
  setRereader(null);
  stopListening();
  if (panel?.undo) clearTimeout(panel.undo);
  endPress(false);
  panel = null;
  resetAttention();
  // A Social row's loaded posts and picture URLs go with the page.
  resetPosts();
}
