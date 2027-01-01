// The two line cards of Needs you on the Ship, Box, Cloud and Spend tabs (vote ship-tab-r1, 2B, 2026-12-22): which items
// go under which heading, and the words of one card. Pure, so a test reads it without a page; needsTable.ts draws.
//
// Why: the items sat behind source folds, so no action showed until a fold was opened. A short day (up to FLAT_MAX items)
// is one list, urgent first; a longer one gets a heading per kind with HEADING_ROWS items each. An urgent item is
// never cut.

import type { AttentionItem, AttentionOverview, AttentionSource } from "./api";
import { onArea } from "./areas";
import { SOURCE_NAMES } from "./attentionStore";
import { GROUPS } from "./attention";
import { AREA_OF, communityKind, kindName } from "./needsModel";
import { hasSiblings, serviceOfKey } from "./secretServices";
import type { DomainId } from "./tiles";

/** Up to this many items show as one list without headings. */
export const FLAT_MAX = 8;
/** Items under one heading before "Show N more". */
export const HEADING_ROWS = 5;

const CARD_AREAS: ReadonlySet<DomainId> = new Set<DomainId>(["ship", "box", "cloud", "money"]);

/** Whether an area tab draws its items as cards (Social and the Overview keep their own list). */
export const drawsCards = (area: DomainId | null): boolean => area !== null && CARD_AREAS.has(area);

export interface CardGroup {
  key: string;
  /** The heading's words; "" for rows that need none. */
  name: string;
  urgent: boolean;
  /** Every item of the group, and the ones drawn now. */
  all: AttentionItem[];
  shown: AttentionItem[];
  /** The heading carries Mark all N reviewed. */
  marks: boolean;
}

const kindKey = (item: AttentionItem): string => GROUPS[item.source]?.find((spec) => spec.kinds.includes(item.kind))?.key ?? item.kind;

/** One heading per kind; personal repos and community rows keep one heading each, named after their source. */
function headingOf(item: AttentionItem): { key: string; name: string } {
  if (item.source === "git-mine" || item.source === "community") return { key: item.source, name: SOURCE_NAMES[item.source] };
  if (item.kind === "issue-review") return { key: "issues:issue-review", name: SOURCE_NAMES.issues };
  return { key: `${item.source}:${kindKey(item)}`, name: kindName(item) || SOURCE_NAMES[item.source] };
}

const isDigest = (item: AttentionItem): boolean => item.kind === "issue-checklist";
const markable = (items: AttentionItem[]): boolean => items.filter((item) => item.act?.do === "reviewed").length >= 2;

/** The groups to draw, in order. *expanded* holds the keys of the headings that show every item. */
export function cardGroups(items: AttentionItem[], expanded: ReadonlySet<string>): CardGroup[] {
  const urgent = items.filter((item) => item.tone === "urgent");
  const rest = items.filter((item) => item.tone !== "urgent");
  const group = (key: string, name: string, all: AttentionItem[], cut: boolean, isUrgent = false): CardGroup => ({
    key,
    name,
    urgent: isUrgent,
    all,
    shown: cut && !expanded.has(key) ? all.slice(0, HEADING_ROWS) : all,
    marks: false,
  });
  if (items.length <= FLAT_MAX) {
    // Mark all N reviewed keeps its heading on a short day too, last so no other row reads as part of it.
    const digests = rest.filter(isDigest);
    const own = markable(digests);
    const plain = own ? rest.filter((item) => !isDigest(item)) : rest;
    const out = [group("cards:flat", "", [...urgent, ...plain], false)];
    if (own) out.push({ ...group("cards:issues:issue-checklist", kindName(digests[0]!), digests, false), marks: true });
    return out.filter((entry) => entry.all.length);
  }
  const byKind = new Map<string, { name: string; items: AttentionItem[] }>();
  for (const item of rest) {
    const { key, name } = headingOf(item);
    const entry = byKind.get(key) ?? { name, items: [] };
    entry.items.push(item);
    byKind.set(key, entry);
  }
  const out = urgent.length ? [group("cards:urgent", "Urgent", urgent, false, true)] : [];
  for (const [key, entry] of byKind) {
    out.push({ ...group(`cards:${key}`, entry.name, entry.items, true), marks: entry.items.some(isDigest) && markable(entry.items) });
  }
  return out;
}

// ── the box's own cards ─────────────────────────────────────────────────────
// 2026-12-23, the owner's vote: a key card says which service has trouble and what stops working, in place of the
// server's "PR cards, Merge, Deploys release check: refused (401)". The words belong to the page's services
// (secretServices.ts), so they are made here; the server's ids, kinds and states stay, and with them each snooze.

/** What stops working without a service's key. */
const STOPS: Record<string, string> = {
  Database: "The server cannot reach its data",
  "Parking lot": "The parking lot and Your move stop working",
  "Microsoft sign-in": "Signing in stops working",
  "Claude on host": "Claude chats stop working",
  GitHub: "PR cards and Merge stop working",
  "Fabric capacity": "The capacity list and resize stop working",
  Databricks: "The Databricks card stops updating",
  "Azure cost": "Azure spending stops updating",
  "Shared accounts": "The shared Claude accounts stop working",
  "Saved tokens": "Saved GitHub tokens cannot be read",
  "Preset advisor": "Preset advice stops",
  "Spoken replies": "Natural voices stop",
  Livestreams: "The Livestreams card stops working",
  "Draft posts": "Posting a draft reply stops working",
  "Fabric on and off": "Turning capacities on and off stops working",
};

/** The key a card of the Secrets band is about; null for any other item. */
export const keyOf = (item: Pick<AttentionItem, "id" | "source">): string | null =>
  item.source === "secrets" && item.id.startsWith("secrets:") ? item.id.slice("secrets:".length) : null;

const HOST_GONE = "host:offline";

/** Whether the grey line of *item* is this page's own, complete without the item's age. */
const ownLine = (item: Pick<AttentionItem, "id" | "source">): boolean =>
  item.id === HOST_GONE || !!serviceOfKey(keyOf(item) ?? "");

const dayWords = (at: Date): string => at.toLocaleDateString([], { month: "short", day: "numeric" });

/** "11:38 AM" for a time today, "Dec 21" for one before; "" for none or one that does not parse. */
function whenWords(iso: string | null | undefined, now: Date): string {
  const at = iso ? new Date(iso) : null;
  if (!at || Number.isNaN(at.getTime())) return "";
  return at.toDateString() === now.toDateString() ? at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : dayWords(at);
}

/** The server's date alone is a calendar day and not a moment: its midnight in this page's zone. */
function dateOf(date: string | null | undefined): Date | null {
  const [year, month, day] = (date ?? "").slice(0, 10).split("-").map(Number);
  return year && month && day ? new Date(year, month - 1, day) : null;
}

/** "Jan 1" for that day. */
function dateWords(date: string | null | undefined): string {
  const at = dateOf(date);
  return at ? dayWords(at) : "";
}

function inWords(item: AttentionItem, now: Date): AttentionItem {
  if (item.id === HOST_GONE) {
    const since = whenWords(item.since, now);
    return since ? { ...item, meta: `${item.meta} · since ${since}` } : item;
  }
  const key = keyOf(item);
  const service = key ? serviceOfKey(key) : undefined;
  if (!key || !service) return item;
  const { expires, checked_at } = item.secret ?? {};
  const date = dateWords(expires);
  const refused = whenWords(checked_at, now);
  const words: Record<string, [title: string, when: string]> = {
    "secret-refused": [`${service} refuses its key`, refused && `refused ${refused}`],
    "secret-soon": [`The ${service} key runs out`, date],
    "secret-expired": [`The ${service} key ran out`, date && `ran out ${date}`],
    "secret-missing": [`The ${service} key is missing`, ""],
  };
  const said = words[item.kind];
  if (!said) return item;
  // Two keys of one service have one title: the key's name tells them apart.
  return { ...item, title: said[0], meta: [STOPS[service], said[1], hasSiblings(key) ? key : ""].filter(Boolean).join(" · ") };
}

/** *data* with this page's words on the cards of the box: every list and every button's name then says the same. */
export function inPlainWords(data: AttentionOverview, now = new Date()): AttentionOverview {
  const list = (items: AttentionItem[]): AttentionItem[] => items.map((item) => inWords(item, now));
  return { ...data, items: list(data.items), dismissed: list(data.dismissed), ...(data.snoozed ? { snoozed: list(data.snoozed) } : {}) };
}

/**
 * The status of a key about to run out: "9 days left". Counted in calendar days of this page's zone, so it agrees
 * with the date beside it; the server's own count (whole days of 24 hours) only where it sends no date.
 */
function daysLeft(item: AttentionItem): string {
  if (item.kind !== "secret-soon") return "";
  const ends = dateOf(item.secret?.expires);
  // Rounded: a day the clocks change is 23 or 25 hours long.
  const days = ends ? Math.round((ends.getTime() - new Date().setHours(0, 0, 0, 0)) / 86_400_000) : item.secret?.days_left;
  if (days == null) return "";
  if (days < 1) return "Ends today";
  return days === 1 ? "Ends tomorrow" : `${days} days left`;
}

// ── the words of one card ───────────────────────────────────────────────────

/** The status at the right of a card, per kind. A kind that is missing here falls back to its group's or source's name. */
const STATUS: Record<string, string> = {
  account: "Account not read",
  "repo-error": "Repo not read",
  sweep: "Sweep",
  "alerts-fix": "Alert to fix",
  "pr-failing": "Checks failing",
  "pr-ready": "Ready to merge",
  "pr-update": "Behind or blocked",
  "alerts-stuck": "Open after fix",
  branch: "Old branch",
  heat: "Heat",
  cpu: "CPU",
  memory: "Memory",
  mount: "Storage",
  temp: "Temp folder",
  litter: "Leftovers",
  docker: "Docker",
  scan: "Cleanup scan",
  container: "Container",
  units: "Failed units",
  guard: "Monitor",
  unread: "Not read",
  stale: "Old reading",
  "host-failed": "Not connected",
  "home-alarm": "Firewalla alarm",
  "home-alert": "Sentinel alert",
  "cost-over": "Over target",
  "credit-over": "Credit used up",
  "secret-missing": "Missing",
  "secret-expired": "Expired",
  "secret-refused": "Refused",
  "secret-soon": "Expiring soon",
  "vault-expired": "Secret expired",
  "vault-soon": "Expiring soon",
  "vault-disabled": "Secret to check",
  "vault-apart": "Secret to check",
  "account-full": "Weekly window full",
  "family-over": "Over the flag",
  "issue-checklist": "To read",
  "issue-shorts": "To approve",
  "issue-prune": "To run",
  "issue-review": "To review",
  "issue-report": "Report",
  // Social and stream items show as cards on the Overview's bands only (overviewBand.ts, 2026-12-23).
  "post-overdue": "Not posted",
  "post-today": "Due today",
  "dbx-live": "Not in the tracker",
  "yt-comments": "To reply",
  "stream-empty": "No guest",
  "stream-tasks": "Tasks open",
  "studio-link": "To link",
  "shorts-review": "To review",
  "blog-post": "To approve",
};
onArea((area) => {
  for (const { kind, status } of area.kinds) STATUS[kind] = status;
});

/** The words a Social item's own facts choose; "" keeps its kind's word above. */
function socialStatus(item: AttentionItem): string {
  if (item.kind === "post-overdue") return /^\d+ days? late$/.test(item.meta) ? item.meta : "";
  if (item.kind === "dbx-live") return item.dbx?.error ? "Tracker send failed" : "";
  // The server sends a refused or failed publish as urgent, and no count once every Short is decided.
  if (item.kind === "shorts-review") return item.tone === "urgent" ? "To fix" : item.count === 0 ? "To publish" : "";
  return "";
}

const WORST = /^worst is ([a-z]+)$/i;

/** An alert's worst severity word, from its line ("worst is high"). */
const worstOf = (item: AttentionItem): string | undefined =>
  item.kind === "alerts-fix" ? parts(item.meta).map((part) => WORST.exec(part)?.[1]).find(Boolean) : undefined;

const SEVERITY: Record<string, number> = { critical: 0, high: 1, moderate: 2, medium: 2, low: 3 };
/** Smaller is worse; an alert without a known severity word comes after the ones that have one. */
const alertRank = (item: AttentionItem): number => SEVERITY[worstOf(item)?.toLowerCase() ?? ""] ?? 4;

/**
 * The urgent alerts of each source, worst first, in the places its urgent alerts already hold; equal ranks keep
 * their order, and no other item moves. The server sends every one of them as urgent, in no order of severity.
 */
export function worstFirst(items: AttentionItem[]): AttentionItem[] {
  const alert = (item: AttentionItem): boolean => item.tone === "urgent" && item.kind === "alerts-fix";
  const queues = new Map<AttentionSource, AttentionItem[]>();
  for (const item of items.filter(alert).sort((a, b) => alertRank(a) - alertRank(b))) {
    queues.set(item.source, [...(queues.get(item.source) ?? []), item]);
  }
  return items.map((item) => (alert(item) ? queues.get(item.source)!.shift()! : item));
}

export interface CardStatus {
  words: string;
  tone: "urgent" | "review" | "chat" | "done";
}

/** What the card says at the right. *chat* is a chat at work on the item; *merged* a pull request merged from here. */
export function statusOf(item: AttentionItem, now: { working?: boolean; merged?: boolean } = {}): CardStatus {
  if (now.merged) return { words: "Merged", tone: "done" };
  if (now.working) return { words: "Chat working", tone: "chat" };
  const tone = item.tone === "urgent" ? "urgent" : "review";
  if (item.source === "community") return { words: communityKind(item), tone };
  const worst = worstOf(item);
  if (worst) return { words: `${worst[0]!.toUpperCase()}${worst.slice(1).toLowerCase()} alert`, tone };
  // The server gives one kind to failing checks and to conflicts; its line says which.
  if (item.kind === "pr-failing" && parts(item.meta).slice(1).some((part) => part.toLowerCase() === "conflicts")) return { words: "Conflicts", tone };
  return { words: socialStatus(item) || daysLeft(item) || STATUS[item.kind] || kindName(item) || SOURCE_NAMES[item.source], tone };
}

/** A post without a title of its own is named after its platform's id ("linkedin expert post"). */
const PLATFORMS: Record<string, string> = { linkedin: "LinkedIn", yt_community: "YouTube community" };

/** The title without a leading "Fix" or "Merge" before a pull request's number (the button says it), platforms by name. */
export const titleOf = (item: Pick<AttentionItem, "title">): string =>
  item.title.replace(/^(?:Fix|Merge) (?=#\d)/, "").replace(/^(linkedin|yt_community)(?= \w+ post$)/, (id) => PLATFORMS[id] ?? id);

const parts = (meta: string): string[] => meta.split(" · ").map((part) => part.trim()).filter(Boolean);
/** "due 17:00", under "Due today", reads "5:00 PM". */
const dueTime = (fact: string): string =>
  fact.replace(/^due (\d\d):(\d\d)$/, (_, hour: string, minute: string) => `${Number(hour) % 12 || 12}:${minute} ${Number(hour) < 12 ? "AM" : "PM"}`);
const OPEN_FOR = /^Open (today|\d+ d)$/;

/** The grey line: where it is, how long it has been there, then every fact the *status* shown does not say already. */
export function metaOf(item: AttentionItem, age: string, status = statusOf(item).words): string {
  const back = !item.back ? "" : item.back === "the snooze ended" ? "back from snooze" : `back: ${item.back}`;
  if (ownLine(item)) return [item.meta, back].filter(Boolean).join(" · ");
  const said = status.toLowerCase();
  const repeats = (fact: string): boolean => {
    const worst = item.kind === "alerts-fix" ? WORST.exec(fact)?.[1] : undefined;
    return (worst ? `${worst} alert` : fact).toLowerCase() === said;
  };
  // "checks failing, conflicts" is one part with two facts.
  let facts = parts(item.meta)
    .map((part) => part.split(", ").filter((fact) => !repeats(fact)).map(dueTime).join(", "))
    .filter(Boolean);
  // Under a day reads "today"; a community row keeps the exact time since the outside person's last word.
  const listed = item.source !== "community" && /^(now|\d+ min|1?\d h|2[0-3] h)$/.test(age) ? "today" : age;
  // The Spend tab's rows stand beside money and resets, where "36 d" reads as one more figure.
  const inWords = AREA_OF[item.source] === "money" ? listed.replace(/^(\d+) d$/, "open $1 days") : listed;
  const open = facts.map((part) => OPEN_FOR.exec(part)?.[1]).find(Boolean);
  if (open) facts = facts.filter((part) => !OPEN_FOR.test(part));
  // An issue's line starts with its repo and number, which the server sends last.
  const at = item.source === "issues" ? facts.findIndex((part) => /#\d+$/.test(part)) : 0;
  const where = at >= 0 ? facts.splice(at, 1) : [];
  return [...where, open ?? inWords, ...facts, back].filter(Boolean).join(" · ");
}

/** The line of a card list with no card, when the calm card would not be true. */
export function emptyWords(now: {
  /** Assigned to me hides rows of this tab or source. */
  mine: boolean;
  /** The source the list is filtered to. */
  source: AttentionSource | null;
  /** Items of this tab or source the server left out. */
  cut: number;
  /** The one repo the source is narrowed to. */
  repo?: string | null;
  /** The clock of the last good read, when the newest one failed. */
  staleAt: string | null;
  /** Something about no known source could not be read. */
  unsure: boolean;
}): string {
  const where = now.source ? `from ${SOURCE_NAMES[now.source]}` : "on this tab";
  if (now.cut) return `${now.cut} ${now.cut === 1 ? "item" : "items"} ${where} did not fit in the list${now.mine ? ", so some of yours may be missing" : ""}.`;
  const stale = now.staleAt !== null;
  const says = now.mine ? `${stale ? "was" : "is"} assigned to you` : `${stale ? "needed" : "needs"} you`;
  const at = stale ? ` at the last good read${now.staleAt ? `, ${now.staleAt}` : ""}` : "";
  return `Nothing ${now.repo ? `from ${now.repo}` : where} ${says}${at}${now.unsure ? ", as far as could be read" : ""}.`;
}
