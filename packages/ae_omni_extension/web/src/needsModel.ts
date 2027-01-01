// What the Admin Center's table, tabs and rail work out from the stores (2026-11-14, concept D2).
//
// A plain module with no drawing: the grouping of Needs you by area, the words a folded row says,
// the tab rule, and the area counts. needsTable.ts, rail.ts and adminShell.ts draw from these, and
// test/needsModel.test.ts covers them without a page. Counts come from attentionStore.ts (the one
// counting rule: open, not dismissed, not held by a chat that is still working), so the table,
// the tab badges, the rail and the verdict can never disagree.

import type { AttentionItem, AttentionOverview, AttentionSource, SharedSource } from "./api";
import { areaById, onArea, registeredAreas } from "./areas";
import { type Block, buildBlocks, GROUPS, held } from "./attention";
import { attentionCount, getAttention, listedAreas, SOURCE_NAMES, uncounted, urgentCount } from "./attentionStore";
import { CARD_TILES, cardGone, getCards } from "./cardState";
import { DOMAINS, type DomainId, getTile } from "./tiles";

/** The area each Needs you source belongs to (Reid's D2 plan, 2026-11-14). */
export const AREA_OF: Record<AttentionSource, DomainId> = {
  git: "ship",
  "git-mine": "ship",
  box: "box",
  host: "box",
  home: "box",
  secrets: "box",
  cost: "money",
  databricks: "money",
  vault: "cloud",
  accounts: "money",
  family: "money",
  // 2026-12-11: social posts and the livestream tasks moved to the Social area with their cards.
  social: "social",
  streams: "social",
  studio: "social",
  shorts: "social",
  videos: "social",
  issues: "ship",
  community: "ship",
} satisfies Record<SharedSource, DomainId>;
onArea((area) => {
  AREA_OF[area.id] = area.id;
});

/** Rows shown under an open source before "Show N more" (2026-11-15: five, since the page has the room). */
export const ROWS_OPEN = 5;
/** A server with this many connected cards or fewer gets no area tabs. */
export const AREA_TAB_MIN_CARDS = 4;

export const areaLabel = (id: DomainId): string => DOMAINS.find((domain) => domain.id === id)?.label ?? id;

export const sourcesOfArea = (area: DomainId): AttentionSource[] =>
  (Object.keys(AREA_OF) as AttentionSource[]).filter((source) => AREA_OF[source] === area);

/** The fold id of an area row; a source row keeps attention.ts's own `attn.<source>`. */
export const areaFoldId = (area: DomainId): string => `nt.area.${area}`;

export interface SourceGroup {
  source: AttentionSource;
  block: Block;
}

export interface AreaGroup {
  id: DomainId;
  label: string;
  sources: SourceGroup[];
  items: AttentionItem[];
  urgent: number;
  review: number;
  working: number;
}

/** Items counted for the owner: not held by a chat that is still working and not assigned to another admin. */
const counted = (items: AttentionItem[]): AttentionItem[] => items.filter((item) => !uncounted(item));

/** Area groups in the page's order, each with the source blocks that have items. */
export function buildAreas(
  items: AttentionItem[],
  options: { only?: AttentionSource | null; area?: DomainId | null; keep?: readonly AttentionSource[] } = {},
): AreaGroup[] {
  const blocks = buildBlocks(items, options.only ?? null, options.keep ?? []);
  const areas: AreaGroup[] = [];
  for (const domain of DOMAINS) {
    if (options.area && options.area !== domain.id) continue;
    const sources = blocks.filter((block) => AREA_OF[block.source] === domain.id).map((block) => ({ source: block.source, block }));
    // From the community leads its area: outside people waiting come before our own lines (review round 1,
    // 2026-12-10). The Overview draws it in its own block above Urgent, so only the Ship tab sees this order.
    sources.sort((a, b) => Number(b.source === "community") - Number(a.source === "community"));
    if (!sources.length) continue;
    const all = sources.flatMap((entry) => entry.block.items);
    const live = counted(all);
    const urgent = live.filter((item) => item.tone === "urgent").length;
    areas.push({
      id: domain.id,
      label: domain.label,
      sources,
      items: all,
      urgent,
      review: live.length - urgent,
      working: all.filter(held).length,
    });
  }
  // One fixed order (2026-11-16): the page's areas, and each area's sources in the server's order (community first).
  // Urgency shows through the badges, the rail and Expand urgent, never through the position.
  return areas;
}

/** "Git repos 4 · Box host 1": what a closed area row lists. */
export function areaPreview(area: AreaGroup): string {
  return area.sources
    .map((entry) => `${SOURCE_NAMES[entry.source]} ${entry.block.items.length}`)
    .join(" · ");
}

/** What a closed source row says: its first item's title, "and N more" when there are others. */
export function sourcePreview(block: Pick<Block, "items">): string {
  const first = block.items[0];
  if (!first) return "";
  const rest = block.items.length - 1;
  return rest > 0 ? `${first.title} and ${rest} more` : first.title;
}

/** The rows an open source shows, and how many wait behind "Show N more". */
export function rowsShown(
  items: AttentionItem[],
  expanded: boolean,
  limit = ROWS_OPEN,
): { shown: AttentionItem[]; rest: number } {
  const shown = expanded ? items : items.slice(0, limit);
  return { shown, rest: items.length - shown.length };
}

/** The name of the group (kind) an item is in, for the muted prefix. */
export function kindName(item: Pick<AttentionItem, "source" | "kind">): string {
  return GROUPS[item.source]?.find((spec) => spec.kinds.includes(item.kind))?.name ?? "";
}

/** One kind heading in a source's list: its drawn rows, and its count over every row of the kind in the source. */
export interface KindSection {
  key: string;
  name: string;
  count: number;
  items: AttentionItem[];
}

/**
 * The GitHub issues headings (2026-12-12): each kind of the drawn rows once, at its first drawn row, with every
 * drawn row of that kind under it. The count is over *all* the source's rows, so "Show more" never changes it.
 */
export function kindSections(shown: AttentionItem[], all: AttentionItem[]): KindSection[] {
  const keyOf = (item: AttentionItem): string => GROUPS[item.source]?.find((spec) => spec.kinds.includes(item.kind))?.key ?? item.kind;
  const sections = new Map<string, KindSection>();
  for (const item of shown) {
    const key = keyOf(item);
    const section = sections.get(key) ?? { key, name: kindName(item), count: 0, items: [] };
    sections.set(key, section);
    section.items.push(item);
  }
  for (const item of all) {
    const section = sections.get(keyOf(item));
    if (section) section.count += 1;
  }
  return [...sections.values()];
}

/**
 * A community row's kind words (2026-12-10): "No reply for N days" once it is late, "They replied", or "New issue"
 * or "New pull request". Read from the server's kind, url and `since`; the title never changes them.
 */
export function communityKind(item: Pick<AttentionItem, "kind" | "url" | "since">, now = Date.now()): string {
  if (item.kind === "community-late") {
    const at = item.since ? Date.parse(item.since) : Number.NaN;
    const days = Number.isNaN(at) ? 7 : Math.max(7, Math.floor((now - at) / 86_400_000));
    return `No reply for ${days} days`;
  }
  if (item.kind === "community-reply") return "They replied";
  return /^https:\/\/github\.com\/[^/]+\/[^/]+\/pull\/\d+$/.test(item.url ?? "") ? "New pull request" : "New issue";
}

/** True when a source's items span more than one kind, so each row names its own. */
export function hasSeveralKinds(items: Pick<AttentionItem, "kind">[]): boolean {
  return new Set(items.map((item) => item.kind)).size > 1;
}

/** Narrowest page (container px) that splits the Overview into columns, and the width each column needs. */
export const SPLIT_MIN = 1800;
export const COL_MIN = 900;
export const MAX_COLS = 3;

/** The column count the width before this one had; a drop from it waits for this many px below its threshold. */
export const COL_HYSTERESIS = 40;

/**
 * How many area columns a table of *width* px holds: clamp(floor(width / 900), 1, 3), one under 1,800.
 * *from* is the count already drawn: it is kept until the width falls COL_HYSTERESIS px below that
 * count's threshold, so a scrollbar appearing at the edge does not flip the layout back and forth.
 */
export function columnCount(width: number, from = 1): number {
  const at = (w: number) => (w >= SPLIT_MIN ? Math.min(MAX_COLS, Math.max(1, Math.floor(w / COL_MIN))) : 1);
  const n = at(width);
  if (from > n && from > 1 && width >= from * COL_MIN - COL_HYSTERESIS) return from;
  return n;
}

/** The lines a source takes in the placement: its heading, up to five rows and a "Show N more" line. */
export function sourcePlaceLines(count: number): number {
  return 1 + Math.min(count, ROWS_OPEN) + (count > ROWS_OPEN ? 1 : 0);
}

/**
 * The lines an area takes when it is placed in a column (2026-11-15): its heading and every source as if
 * all were open. Folds, "Show N more" and an opened row never change it, so they never move an area.
 */
export function placeLines(area: AreaGroup): number {
  return 1 + area.sources.reduce((sum, entry) => sum + sourcePlaceLines(entry.block.items.length), 0);
}

/**
 * Which column each area goes in (2026-11-15, option B): areas in today's order, each in the column with
 * the fewest lines so far (the lowest column on a tie). It takes the fold-independent counts of
 * placeLines, so only a change in the areas, their rows or the column count re-plans.
 */
export function assignColumns(lines: number[], columns: number): number[] {
  const total = Array.from({ length: Math.max(1, columns) }, () => 0);
  return lines.map((count) => {
    const col = total.indexOf(Math.min(...total));
    total[col] = (total[col] ?? 0) + count;
    return col;
  });
}

/**
 * What is open on first sight of the Overview (2026-11-17, the owner asked for the top-level items first): every
 * area, no source. A viewer's own saved choice wins over it (needsTable.ts). An area tab no longer plans at all
 * (2026-12-11): every source line starts closed on each page load and only the viewer opens one.
 */
export function defaultOpenIds(areas: AreaGroup[]): Map<string, boolean> {
  const open = new Map<string, boolean>();
  for (const area of areas) {
    open.set(areaFoldId(area.id), true);
    for (const entry of area.sources) open.set(entry.block.id, false);
  }
  return open;
}

/** The sources the newest answer says it could not read ("Git repos could not be read ..."). */
export function unreadSources(data: Pick<AttentionOverview, "unknown"> | null): Set<AttentionSource> {
  const out = new Set<AttentionSource>();
  for (const words of data?.unknown ?? []) {
    for (const source of Object.keys(SOURCE_NAMES) as AttentionSource[]) {
      if (words.startsWith(SOURCE_NAMES[source])) out.add(source);
    }
  }
  return out;
}

/** The words of each "could not be read" line, with the source each is about (null: none matched). */
export function unknownLines(
  data: Pick<AttentionOverview, "unknown"> | null,
): Array<{ words: string; source: AttentionSource | null }> {
  return (data?.unknown ?? []).map((words) => ({
    words,
    source: (Object.keys(SOURCE_NAMES) as AttentionSource[]).find((source) => words.startsWith(SOURCE_NAMES[source])) ?? null,
  }));
}

/** An unread line as a sentence. A source whose card is off is not waiting for a refresh: its own words say what to do. */
export const unreadSentence = (words: string): string =>
  words.includes("which is off") ? `${words}.` : `${words}. Rows may be out of date until a refresh succeeds.`;

/** The areas that hold a source the newest answer could not read, from the attention store. */
export function unreadAreas(): Set<DomainId> {
  const out = new Set<DomainId>();
  for (const source of unreadSources(getAttention().data)) out.add(AREA_OF[source]);
  return out;
}

/** The sources of one area that could not be read. */
export function unreadIn(area: DomainId): AttentionSource[] {
  return [...unreadSources(getAttention().data)].filter((source) => AREA_OF[source] === area);
}

/** "Git repos and Box host": names for a sentence. */
export function sourceList(sources: AttentionSource[]): string {
  const names = sources.map((source) => SOURCE_NAMES[source]);
  return names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : (names[0] ?? "");
}

/** Needs you counts for one area, by the store's one rule (null before the first read). */
export function areaCounts(area: DomainId): { urgent: number; review: number } | null {
  let urgent = 0;
  let total = 0;
  for (const source of sourcesOfArea(area)) {
    const all = attentionCount(source);
    if (all === null) return null;
    total += all;
    urgent += urgentCount(source) ?? 0;
  }
  return { urgent, review: total - urgent };
}

/**
 * One source's counts by the page's one rule (the server's by_source), or null before the first read.
 * The list's source line and the wall's card header both count with this (2026-11-17).
 */
export function sourceCounts(source: AttentionSource): { urgent: number; review: number } | null {
  const urgent = urgentCount(source);
  const all = attentionCount(source);
  return urgent !== null && all !== null ? { urgent, review: all - urgent } : null;
}

/** The Needs you sources a card owns (the server's answer), or none before it came. */
export function cardSources(card: string): AttentionSource[] {
  return (getCards()?.cards.find((row) => row.id === card)?.sources ?? []) as AttentionSource[];
}

/** The counts for the source or sources a card owns, summed by sourceCounts; null when it owns none or none has read. */
export function cardCounts(card: string): { urgent: number; review: number } | null {
  let urgent = 0;
  let review = 0;
  let any = false;
  for (const source of cardSources(card)) {
    const counts = sourceCounts(source);
    if (!counts) continue;
    any = true;
    urgent += counts.urgent;
    review += counts.review;
  }
  return any ? { urgent, review } : null;
}

/** How many of an area's counted items the answer left out to fit the page (by_source against the rows). */
export function areaCut(area: DomainId): number {
  const { data } = getAttention();
  const counts = data ? areaCounts(area) : null;
  if (!data || !counts) return 0;
  const listed = data.items.filter((item) => AREA_OF[item.source] === area && !uncounted(item)).length;
  return Math.max(0, counts.urgent + counts.review - listed);
}

/** How many of one source's counted items the answer left out (its by_source total against its listed rows). */
export function sourceCut(source: AttentionSource): number {
  const { data } = getAttention();
  const total = data ? attentionCount(source) : null;
  if (!data || total === null) return 0;
  const listed = data.items.filter((item) => item.source === source && !uncounted(item)).length;
  return Math.max(0, total - listed);
}

/**
 * The cards of an area that are connected: on, not hidden, and not "not set up". *present* names
 * the cards the page was built with (a page that never had a card has nothing to connect).
 */
export function connectedCards(area: DomainId, present?: ReadonlySet<string>): string[] {
  const domain = DOMAINS.find((d) => d.id === area);
  if (!domain) return [];
  // No tile and no board card: the area is there while the server lists its source (its setting names a repository).
  if (areaById(area)) {
    const { data } = getAttention();
    if (data) listedAreas.set(area, data.sources?.includes(area) ?? false);
    return listedAreas.get(area) ? domain.cards : [];
  }
  return domain.cards.filter((id) => {
    if (present && !present.has(id)) return false;
    const tiles = CARD_TILES[id as keyof typeof CARD_TILES] ?? [];
    const notSetUp = tiles.length > 0 && tiles.every((tile) => getTile(tile)?.notSetUp === true);
    return !cardGone(id) && !notSetUp;
  });
}

export interface TabSpec {
  id: "overview" | DomainId | "activity" | "services";
  label: string;
}

/**
 * The tabs: Overview, one per area that has a connected card, Activity (when the server has the
 * Done route), Services. A server with four or
 * fewer connected cards gets no area tabs (its cards sit on the Overview under the table), unless it
 * lists a registered area: its items have their page in that tab and nowhere else.
 */
export function tabsFor(connected: Record<DomainId, string[]>, withActivity = false): TabSpec[] {
  const total = DOMAINS.reduce((sum, domain) => sum + connected[domain.id].length, 0);
  const tabs: TabSpec[] = [{ id: "overview", label: "Overview" }];
  if (total > AREA_TAB_MIN_CARDS || registeredAreas().some((area) => connected[area.id]?.length)) {
    for (const domain of DOMAINS) {
      if (connected[domain.id].length) tabs.push({ id: domain.id, label: domain.label });
    }
  }
  // Activity (D2 phase 2) sits after the area tabs and only when the server's Done route answered.
  if (withActivity) tabs.push({ id: "activity", label: "Activity" });
  tabs.push({ id: "services", label: "Services" });
  return tabs;
}

export function currentConnected(present?: ReadonlySet<string>): Record<DomainId, string[]> {
  return Object.fromEntries(DOMAINS.map((domain) => [domain.id, connectedCards(domain.id, present)])) as Record<DomainId, string[]>;
}

// ── age and checked ─────────────────────────────────────────────────────────

/** "12 min", "5 h", "3 d": how long ago, in the shortest words. */
export function sinceText(ms: number, now = Date.now()): string {
  const gap = Math.max(0, now - ms);
  const minutes = Math.floor(gap / 60_000);
  if (minutes < 1) return "now";
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} h`;
  return `${Math.floor(hours / 24)} d`;
}

/** "2 min ago", or "just now". */
export function agoText(iso: string | undefined, now = Date.now()): string {
  const at = iso ? Date.parse(iso) : Number.NaN;
  if (Number.isNaN(at)) return "";
  const text = sinceText(at, now);
  return text === "now" ? "just now" : `${text} ago`;
}

// ── the opened row's facts ──────────────────────────────────────────────────

export interface Fact {
  label: string;
  value: string;
}

/** Only facts the item carries today, in one row of equal boxes. */
export function factsOf(
  item: AttentionItem,
  extra: Fact[] = [],
  backOn: (days: number) => string,
): Fact[] {
  const facts: Fact[] = [{ label: "Source", value: SOURCE_NAMES[item.source] }];
  const kind = kindName(item);
  if (kind) facts.push({ label: "Group", value: kind });
  facts.push(...extra);
  if (item.dismissible && item.back_if) facts.push({ label: "Comes back if", value: item.back_if });
  if (item.dismissible && item.expires_days > 0) {
    facts.push({ label: "Dismiss lasts", value: `${item.expires_days} ${item.expires_days === 1 ? "day" : "days"} (to ${backOn(item.expires_days)})` });
  }
  if (item.back) facts.push({ label: "Came back", value: item.back });
  return facts;
}

/**
 * The opened row's evidence line: what the source reports and when it was read. *mergeLine* is
 * what a Merge click last read from GitHub for a pull request, when there is one.
 */
export function evidenceText(item: AttentionItem, readClock: string, mergeLine: string | null): string {
  const said = mergeLine ?? (item.meta || item.title);
  // The period goes on only when the text does not already end a sentence (2026-11-18: "failed.." came out twice).
  const stop = /[.?!]$/.test(said.trimEnd()) ? "" : ".";
  return `${SOURCE_NAMES[item.source]} reports: ${said}${stop}${readClock ? ` Read at ${readClock}.` : ""}`;
}

// ── the Overview's grouped Urgent now (2026-12-10) ─────────────────────────
//
// Why: a flat urgent list of seven rows made five posts past their slot read as five separate fires, and the
// one alert and the one failing workflow drowned among them. The block now groups by source, then by kind, oldest
// first, so each source is one line with its count and the posts fold into one heading. Pure, so
// test/needsModel.test.ts reads the order, the level 2 rule and the show more counts without a page.

/** Rows an urgent group shows before its "Show N more" line. */
export const URGENT_ROWS = 3;

/** One kind under a source in the urgent block ("Posts past their slot"), oldest item first. */
export interface UrgentKind {
  /** The GROUPS key the kind's items fall under (the item's own kind when no group lists it). */
  key: string;
  /** Its words, from GROUPS ("" when no group lists it). */
  name: string;
  items: AttentionItem[];
}

/** One source in the urgent block: its kinds (oldest first) and every item, oldest first. */
export interface UrgentSource {
  source: AttentionSource;
  items: AttentionItem[];
  kinds: UrgentKind[];
  /** True when each kind gets its own heading (the level 2 rule, see kindHeadings). */
  headings: boolean;
}

/** When an item first needed the owner, in ms: a community item's `since`, else `first_seen`; Infinity when unknown. */
export function urgentAge(item: Pick<AttentionItem, "since" | "first_seen">): number {
  const when = item.since ?? item.first_seen;
  const at = when ? Date.parse(when) : Number.NaN;
  return Number.isNaN(at) ? Number.POSITIVE_INFINITY : at;
}

/** Oldest first; an item with no known time goes after the timed ones, and ties keep the server's order. */
const byAge = <T>(list: T[], at: (entry: T) => number): T[] =>
  list
    .map((entry, index) => ({ entry, index, at: at(entry) }))
    .sort((a, b) => (a.at === b.at ? a.index - b.index : a.at < b.at ? -1 : 1))
    .map((row) => row.entry);

/** The level 2 rule: kind headings when a source has more than one kind, or its one kind has more than URGENT_ROWS items. */
export function kindHeadings(kinds: Pick<UrgentKind, "items">[]): boolean {
  return kinds.length > 1 || (kinds[0]?.items.length ?? 0) > URGENT_ROWS;
}

/** The urgent items grouped by source, then kind; sources and kinds by their oldest item, items oldest first. */
export function groupUrgent(items: AttentionItem[]): UrgentSource[] {
  const sources = new Map<AttentionSource, Map<string, UrgentKind>>();
  for (const item of items) {
    const spec = GROUPS[item.source]?.find((group) => group.kinds.includes(item.kind));
    const key = spec?.key ?? item.kind;
    const kinds = sources.get(item.source) ?? new Map<string, UrgentKind>();
    sources.set(item.source, kinds);
    const kind = kinds.get(key) ?? { key, name: spec?.name ?? "", items: [] };
    kinds.set(key, kind);
    kind.items.push(item);
  }
  const oldest = (list: AttentionItem[]): number => Math.min(...list.map(urgentAge));
  const out = [...sources].map(([source, map]): UrgentSource => {
    const kinds = byAge([...map.values()], (kind) => oldest(kind.items)).map((kind) => ({ ...kind, items: byAge(kind.items, urgentAge) }));
    return { source, kinds, items: byAge(kinds.flatMap((kind) => kind.items), urgentAge), headings: kindHeadings(kinds) };
  });
  return byAge(out, (group) => oldest(group.items));
}

/** The fold key of a source heading in the urgent block. */
export const urgentFoldId = (source: AttentionSource, kind?: string): string => (kind ? `urgent:${source}:${kind}` : `urgent:${source}`);

/** A title cut for the "Show N more" line, as the mockup names them: before a colon or dash, then at a word inside *max* characters. */
export function shortTitle(title: string, max = 30): string {
  const head = title.split(/:\s| [-–] /)[0]?.trim() || title.trim();
  if (head.length <= max) return head;
  const cut = head.slice(0, max + 1);
  const space = cut.lastIndexOf(" ");
  return (space > 0 ? cut.slice(0, space) : head.slice(0, max)).trimEnd();
}

/** The rows an urgent group shows, how many wait behind "Show N more", and the next titles that line names (up to three). */
export function urgentShown(
  items: AttentionItem[],
  expanded: boolean,
): { shown: AttentionItem[]; rest: number; next: string[] } {
  const shown = expanded ? items : items.slice(0, URGENT_ROWS);
  const hidden = items.slice(shown.length);
  return { shown, rest: hidden.length, next: hidden.slice(0, 3).map((item) => shortTitle(item.title)) };
}

/** A folded source heading's one line: its oldest item's kind, title and age ("Workflow failing · build.yml · 3 d"). */
export function urgentSummary(group: Pick<UrgentSource, "items">, now = Date.now()): string {
  const first = group.items[0];
  if (!first) return "";
  const at = urgentAge(first);
  return [kindName(first), first.title, Number.isFinite(at) ? sinceText(at, now) : ""].filter(Boolean).join(" · ");
}

/**
 * True when Copy text is the row's one closed action (needsTable.ts finish): a Social post with a slot whose
 * Dismiss gives way to Copy text, and no cleanup, Review, Fix or Merge before it, and no chat at work holding it.
 */
export function copyIsPrimary(item: AttentionItem, canChat: boolean): boolean {
  if (item.source !== "social" || !item.slot || !item.dismissible || !item.actions.includes("dismiss")) return false;
  if (held(item) || item.offer?.can_run) return false;
  return !canChat || !item.actions.some((action) => action === "review" || action === "fix" || action === "merge");
}

/** "Copy oldest" on a source heading: only when every one of its rows has Copy text as its action. */
export function copyOldest(group: Pick<UrgentSource, "items">, canChat: boolean): AttentionItem | null {
  return group.items.length && group.items.every((item) => copyIsPrimary(item, canChat)) ? (group.items[0] ?? null) : null;
}
