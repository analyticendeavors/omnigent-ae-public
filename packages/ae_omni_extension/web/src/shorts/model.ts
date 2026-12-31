// The Shorts "Related video" tracker's data and words (2026-12-10, the Social tab, option B grouped by episode).
//
// A plain module with no drawing: the shapes `GET /v1/ae/shorts-related` and its three writes answer
// (ae_omni_policies/shorts_related.py), how the page splits the episodes into the main list and its folds,
// the words a header or a row says, the episode id check behind Change episode, and the optimistic tick.
// view.ts draws from these; test/shortsRelated.test.ts covers them without a page.
//
// Why: Reid links each Short to its full episode by hand in YouTube Studio (the Related video field), from a
// desktop prompt the server builds. Studio offers only public videos, so a Short can be linked once its
// episode is public. The tracker shows which Shorts are ready, which wait, and which are linked: confirmed
// by a person, or seen on the Short's public YouTube page by the hourly job.
//
// Titles are third-party text (an episode on another channel can be renamed by its owner). This module never
// builds markup; the view sets every title as a text node. The prompt is the server's own text, copied as is.

export type Channel = "ae" | "hc";
/**
 * not_offered: the last pasted result said Studio's picker did not offer the episode; it is out of every prompt until
 * Retry. not_linkable: the episode is on our other channel, and Studio's picker lists only the Short's own channel's
 * videos (2026-12-11).
 */
export type ShortStatus = "linked" | "waiting" | "backlog" | "ready" | "not_offered" | "not_linkable";

/** Every status, worst first: the contract's order (STATUSES in shorts_related.py). */
export const STATUSES: readonly ShortStatus[] = ["ready", "backlog", "waiting", "not_offered", "not_linkable", "linked"];

export interface Short {
  id: string;
  title: string | null;
  publish_at: string | null;
  privacy: string | null;
  match: "link" | "guess" | "none";
  status: ShortStatus;
  /** Reid stored an episode for this Short by hand (Change episode); it wins over the job's match. */
  corrected: boolean;
  confirmed_at?: string;
  confirmed_by?: string;
  /** The hourly job saw this episode as the Short's related video on YouTube; no tick is needed or taken back. */
  detected?: boolean;
  /** The last pasted result that did not link ("not offered" or "failed"), and when. */
  tried?: string;
  tried_at?: string;
}

export interface Episode {
  id: string;
  /** "ae" or "hc"; an episode on another channel may carry anything else, and its title may be null. */
  channel: string;
  title: string | null;
  publish_at: string | null;
  public: boolean;
  /** The worst of its Shorts, in STATUSES order. */
  state: ShortStatus;
  /** Only when the episode has ready Shorts; covers just those. */
  prompt?: string;
  shorts: Short[];
}

/** A full video the job's file knows that no group shows (2026-12-29), for Change episode. */
export interface FullVideo {
  id: string;
  channel: string;
  title: string | null;
  publish_at: string | null;
  privacy: string | null;
}

export interface Tracker {
  read_at: string | null;
  generated_at: string | null;
  stale: boolean;
  error?: string | null;
  /** Episodes were dropped to fit the answer's size cap (2026-12-10). */
  truncated?: boolean;
  /** A server from before 2026-12-11 sends no not_offered or not_linkable. */
  counts: { waiting: number; ready: number; backlog: number; linked: number; not_offered?: number; not_linkable?: number };
  episodes: Episode[];
  /** Shorts with no episode. */
  unmatched: Short[];
  backlog: { count: number; prompt?: string };
  /** A server from before 2026-12-29 sends none. */
  full_videos?: FullVideo[];
}

/** The answer of a card that is off, not set up, or a server without the route yet (404). */
export interface ShortsOff {
  off: true;
}

export type ShortsAnswer = Tracker | ShortsOff;

export interface ResultApplied {
  short: string;
  result: string;
}

export interface ResultSkipped {
  line: number | string;
  reason: string;
}

export interface ResultAnswer {
  tracker: Tracker;
  applied: ResultApplied[];
  skipped: ResultSkipped[];
}

/** How the page reaches the server and the clipboard. Every call rejects on failure. */
export interface Adapter {
  list(): Promise<ShortsAnswer>;
  /** true ticks a Short as linked; null takes the tick back (a seeded Short answers 400). */
  tick(short: string, linked: true | null): Promise<Tracker>;
  /** An 11 character episode id stores a correction for this Short only; null clears it. */
  episode(short: string, episode: string | null): Promise<Tracker>;
  /** Forget the Short's "not offered" result, so it is back in the next prompt. */
  retry(short: string): Promise<Tracker>;
  /** true leaves the Short out of the tracker for good; null takes that back (Undo). */
  dismiss(short: string, dismissed: true | null): Promise<Tracker>;
  /** The pasted result table, as text. */
  result(text: string): Promise<ResultAnswer>;
  copy(text: string): Promise<boolean>;
  /** Open a YouTube address outside the page (the host's openExternal); rejects when the host refuses it. */
  open(url: string): Promise<void>;
  /** The viewer's own login, when the page already knows it. */
  me?(): string | undefined;
  /** A failure in a few words. */
  describe(error: unknown): string;
}

export const isOff = (answer: ShortsAnswer | null): answer is ShortsOff => !!answer && (answer as ShortsOff).off === true;

// ── ids ─────────────────────────────────────────────────────────────────────

const VIDEO_ID = /^[A-Za-z0-9_-]{11}$/;

export const isVideoId = (value: unknown): value is string => typeof value === "string" && VIDEO_ID.test(value);

/**
 * The 11 character video id in what a person pasted into Change episode: the bare id, or a YouTube address
 * (youtu.be/<id>, watch?v=<id>, live/<id>, shorts/<id>, embed/<id>, on youtube.com or studio.youtube.com's
 * video/<id>/edit). Null when there is none; nothing is sent then.
 */
export function episodeIdFrom(raw: string): string | null {
  const text = raw.trim();
  if (!text) return null;
  if (isVideoId(text)) return text;
  let url: URL;
  try {
    url = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(text) ? text : `https://${text}`);
  } catch {
    return null;
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") return null;
  const host = url.hostname.toLowerCase().replace(/^(www|m)\./, "");
  const path = url.pathname.split("/").filter(Boolean);
  let id: string | null = null;
  if (host === "youtu.be") id = path[0] ?? null;
  else if (host === "youtube.com") {
    if (path[0] === "watch") id = url.searchParams.get("v");
    else if (["live", "shorts", "embed"].includes(path[0] ?? "")) id = path[1] ?? null;
  } else if (host === "studio.youtube.com" && path[0] === "video") id = path[1] ?? null;
  return isVideoId(id) ? id : null;
}

// ── words ───────────────────────────────────────────────────────────────────

/** "AE", "HC", or "YT" for an episode on a channel that is not one of ours. */
export const channelWord = (channel: string): string => (channel === "ae" ? "AE" : channel === "hc" ? "HC" : "YT");

export const STATUS_WORDS: Record<ShortStatus, string> = {
  ready: "Ready to link",
  waiting: "Waiting for publish",
  linked: "Linked",
  backlog: "Backlog",
  not_offered: "Not offered",
  not_linkable: "Not linkable",
};

/** The guess chip's tooltip: the job matched the Short to an episode by date only. */
export const GUESS_TITLE = "Matched by date, not by a link in the description: check it before a run";

/** Why a not_linkable Short is out of every prompt. */
export const NOT_LINKABLE_REASON = "Episode is on the other channel; Studio only offers this channel's videos";

/** "tried Dec 12" under a Short Studio did not offer. */
export const triedText = (short: Short): string => {
  const day = dayText(short.tried_at);
  return day ? `tried ${day}` : "tried";
};

const statusWord = (status: string): string => STATUS_WORDS[status as ShortStatus] ?? "Waiting for publish";

export { statusWord };

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

const parse = (iso: string | null | undefined): Date | null => {
  const at = iso ? Date.parse(iso) : Number.NaN;
  return Number.isNaN(at) ? null : new Date(at);
};

/** "Tue Dec 15, 9:00 AM" in the viewer's time; empty when it does not parse. */
export function whenText(iso: string | null | undefined): string {
  const at = parse(iso);
  if (!at) return "";
  const clock = at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return `${DAYS[at.getDay()]} ${MONTHS[at.getMonth()]} ${at.getDate()}, ${clock}`;
}

/** "2026-12-15 17:00 UTC": the tooltip on a time. */
export function utcText(iso: string | null | undefined): string {
  const at = parse(iso);
  if (!at) return "";
  return `${at.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

/** "Dec 15" in the viewer's time. */
export function dayText(iso: string | null | undefined, utc = false): string {
  const at = parse(iso);
  if (!at) return "";
  return utc ? `${MONTHS[at.getUTCMonth()]} ${at.getUTCDate()}` : `${MONTHS[at.getMonth()]} ${at.getDate()}`;
}

/** Whole calendar days from *now* to *iso*, in the viewer's time. */
export function daysUntil(iso: string | null | undefined, now = new Date()): number | null {
  const at = parse(iso);
  if (!at) return null;
  const start = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  return Math.round((start(at) - start(now)) / 86_400_000);
}

/** "in 7 days", "tomorrow", "today": how long until a private episode goes public. */
export function countdownText(iso: string | null | undefined, now = new Date()): string {
  const days = daysUntil(iso, now);
  if (days === null) return "date not set";
  if (days <= 0) return "today";
  if (days === 1) return "tomorrow";
  return `in ${days} days`;
}

/** How many of the episode's Shorts are in each status. */
export function tally(shorts: readonly Short[]): Record<ShortStatus, number> {
  const out: Record<ShortStatus, number> = { ready: 0, waiting: 0, backlog: 0, linked: 0, not_offered: 0, not_linkable: 0 };
  for (const short of shorts) if (short.status in out) out[short.status]++;
  return out;
}

/** The worst status among *shorts*, in STATUSES order (the contract's); none at all reads as waiting. */
export function worstOf(shorts: readonly Short[]): ShortStatus {
  const n = tally(shorts);
  if (!shorts.length) return "waiting";
  return STATUSES.find((status) => n[status] > 0) ?? "linked";
}

/** The header's status pill: "4 ready", "3 waiting", "4 linked", "2 backlog". */
export function pillOf(episode: Episode): { text: string; tone: "amb" | "grey" | "grn" | "blu" } {
  const state = worstOf(episode.shorts);
  const n = tally(episode.shorts)[state];
  const tone = state === "ready" ? "amb" : state === "linked" ? "grn" : state === "backlog" ? "blu" : "grey";
  return { text: `${n} ${state}`, tone };
}

/** A Short the first Studio run linked: it has confirmed_at and no confirmed_by, and its tick cannot be taken back. */
export const isSeeded = (short: Short): boolean => short.status === "linked" && !short.confirmed_by && !short.detected;

/** "confirmed by Reid, Dec 15", with the confirmer as the server stored it. */
const confirmedBy = (who: string, at: string | undefined): string => {
  const day = dayText(at);
  return day ? `confirmed by ${who}, ${day}` : `confirmed by ${who}`;
};

/**
 * The line under a linked Short, kept short to stay in the status column: the name part of the confirmer's
 * address; "seen on YouTube" for a detected one; "linked in the first run" for a seeded one.
 */
export function confirmedText(short: Short): string {
  if (short.status !== "linked") return "";
  if (short.detected) return "seen on YouTube";
  if (isSeeded(short)) return "linked in the first run";
  return confirmedBy(short.confirmed_by!.split("@")[0]!, short.confirmed_at);
}

/** That line's tooltip: the full address and date, or what "seen on YouTube" means. */
export function confirmedTitle(short: Short): string {
  if (short.status !== "linked") return "";
  const person = short.confirmed_by ? confirmedBy(short.confirmed_by, short.confirmed_at) : "";
  if (short.detected) return `The Short's public YouTube page shows this episode as its related video${person ? `; also ${person}` : ""}`;
  return person || confirmedText(short);
}

/**
 * Why a Short is in "No full video yet", from what the tracker knows (2026-12-29). A date it does not have is left
 * out. *me* is the viewer's login: their own tick reads "You".
 */
export function noVideoReason(short: Short, me?: string, now = new Date()): string {
  if (short.status === "linked") {
    const by = short.confirmed_by;
    const mine = by === "you" || (!!by && by.toLowerCase() === me?.trim().toLowerCase());
    const who = isSeeded(short) ? "Linked in the first run" : `${mine ? "You" : by!.split("@")[0]} ticked it`;
    // The first run's stamp is a calendar date at midnight UTC, so it is read in UTC.
    const day = dayText(short.confirmed_at, isSeeded(short));
    return `${who}${day ? ` ${day}` : ""}. The tracker can't see which video it links to.`;
  }
  const day = dayText(short.publish_at);
  const ahead = (parse(short.publish_at)?.getTime() ?? 0) > now.getTime();
  const when = short.privacy === "public" ? `Public${day ? ` since ${day}` : " now"}. ` : day && ahead ? `Goes public ${day}. ` : "";
  return `${when}No full video found yet.`;
}

/** The Shorts with no full video: the ticked ones, which ask for a look, then the rest, each in the server's order. */
export const orderNoVideo = (shorts: readonly Short[]): Short[] => [
  ...shorts.filter((short) => short.status === "linked"),
  ...shorts.filter((short) => short.status !== "linked"),
];

// ── the page's groups ───────────────────────────────────────────────────────

/** Episodes shown open before "N more episodes" (the mockup shows three). */
export const SHOWN_EPISODES = 3;

export interface Layout {
  /** Episodes drawn open: every ready one, every one linked by a write on this page, then the next waiting ones. */
  shown: Episode[];
  /** The waiting episodes past the cut. */
  more: Episode[];
  backlog: Episode[];
  linked: Episode[];
  /** Shorts taken out of their episodes into their own folds (2026-12-11), each with its episode. */
  notOffered: Array<{ short: Short; episode: Episode }>;
  notLinkable: Array<{ short: Short; episode: Episode }>;
}

/**
 * Split the episodes for the page. *recent* holds the episodes a write on this page just linked: they stay in
 * the open list (marked "just applied") until the page reloads, so the change can be seen and taken back.
 */
export function layoutOf(tracker: Tracker, recent: ReadonlySet<string> = new Set()): Layout {
  const notOffered: Layout["notOffered"] = [];
  const notLinkable: Layout["notLinkable"] = [];
  // A Short Studio did not offer, or cannot offer, leaves its episode for its own fold; an episode with no Shorts,
  // or left with none, is not drawn.
  const ordered = orderEpisodes(tracker.episodes ?? []).flatMap((episode) => {
    const rest = episode.shorts.filter((short) => {
      if (short.status === "not_offered") notOffered.push({ short, episode });
      else if (short.status === "not_linkable") notLinkable.push({ short, episode });
      else return true;
      return false;
    });
    if (!rest.length) return [];
    return [rest.length === episode.shorts.length ? episode : { ...episode, shorts: rest }];
  });
  const open: Episode[] = [];
  const backlog: Episode[] = [];
  const linked: Episode[] = [];
  for (const episode of ordered) {
    const state = worstOf(episode.shorts);
    if (state === "backlog") backlog.push(episode);
    else if (state === "linked") (recent.has(episode.id) ? open : linked).push(episode);
    else open.push(episode);
  }
  const shown: Episode[] = [];
  const more: Episode[] = [];
  // Ready and just-linked episodes always show; the waiting ones fill the list up to SHOWN_EPISODES.
  const fixed = open.filter((episode) => worstOf(episode.shorts) !== "waiting").length;
  let room = Math.max(0, SHOWN_EPISODES - fixed);
  for (const episode of open) {
    if (worstOf(episode.shorts) !== "waiting") shown.push(episode);
    else if (room > 0) {
      shown.push(episode);
      room--;
    } else more.push(episode);
  }
  return { shown, more, backlog, linked, notOffered, notLinkable };
}

/** publish_at ascending; an episode with no date goes last. */
export function orderEpisodes(episodes: readonly Episode[]): Episode[] {
  return episodes
    .map((episode, index) => ({ episode, index, at: parse(episode.publish_at)?.getTime() ?? Number.POSITIVE_INFINITY }))
    .sort((a, b) => a.at - b.at || a.index - b.index)
    .map((entry) => ({ ...entry.episode, shorts: orderShorts(entry.episode.shorts ?? []) }));
}

/**
 * One choice in the video list: title, date, channel. The id stands in only for a title not read yet.
 */
export function choiceText(video: FullVideo, now = new Date()): string {
  const day = dayText(video.publish_at);
  const ahead = (parse(video.publish_at)?.getTime() ?? 0) > now.getTime();
  const when = day ? `${ahead ? "goes public" : "public"} ${day}` : "no date";
  return `${video.title ?? video.id} · ${when} · ${channelWord(video.channel)}`;
}

/**
 * The video list's choices: the episodes drawn and the full videos with no group, each once. Upcoming and newest
 * first, so what was just uploaded is at the top; a video with no date goes last.
 */
export function episodeChoices(tracker: Tracker | null): FullVideo[] {
  const episodes = tracker?.episodes ?? [];
  const drawn = new Set(episodes.map((episode) => episode.id));
  const spare = (tracker?.full_videos ?? []).filter((video) => !drawn.has(video.id));
  const at = (video: { publish_at: string | null }) => parse(video.publish_at)?.getTime() ?? 0;
  return [...episodes, ...spare]
    .map(({ id, channel, title, publish_at }) => ({ id, channel, title, publish_at, privacy: null }))
    .sort((a, b) => at(b) - at(a));
}

export function orderShorts(shorts: readonly Short[]): Short[] {
  return shorts
    .map((short, index) => ({ short, index, at: parse(short.publish_at)?.getTime() ?? Number.POSITIVE_INFINITY }))
    .sort((a, b) => a.at - b.at || a.index - b.index)
    .map((entry) => entry.short);
}

const plural = (n: number, one: string, many = `${one}s`): string => `${n} ${n === 1 ? one : many}`;

/** "9 Shorts waiting, Jan 5 to May 4" beside the "N more episodes" fold. */
export function moreText(more: readonly Episode[]): string {
  const shorts = more.reduce((sum, episode) => sum + episode.shorts.length, 0);
  const first = dayText(more[0]?.publish_at);
  const last = dayText(more[more.length - 1]?.publish_at);
  const span = first && last ? (first === last ? `, ${first}` : `, ${first} to ${last}`) : "";
  return `${plural(shorts, "Short")} waiting${span}`;
}

/** "1 episode, qXP8juPtqwg" or "2 episodes, newest JbVyzsiDaHc" beside the Linked fold. */
export function linkedText(linked: readonly Episode[]): string {
  if (!linked.length) return "none yet";
  const newest = linked[linked.length - 1]!;
  return linked.length === 1 ? `1 episode, ${newest.id}` : `${linked.length} episodes, newest ${newest.id}`;
}

/** "3 episodes, public before the first Studio run" beside the Backlog fold. */
export function backlogText(backlog: readonly Episode[]): string {
  return `${plural(backlog.length, "episode")}, public before the first Studio run`;
}

/** Ready Shorts the episode's prompt covers (the button says how many). */
export const readyCount = (episode: Episode): number => tally(episode.shorts).ready;

// ── writes ──────────────────────────────────────────────────────────────────

/** Recount the header's pills from the episodes and the unmatched Shorts (after an optimistic change). */
export function recount(tracker: Tracker): Tracker["counts"] {
  const counts = { waiting: 0, ready: 0, backlog: 0, linked: 0, not_offered: 0, not_linkable: 0 };
  for (const short of [...tracker.episodes.flatMap((episode) => episode.shorts), ...tracker.unmatched]) {
    if (short.status in counts) counts[short.status]++;
  }
  return counts;
}

/** The Social tab's AE and HC switch. */
export type ChannelFilter = "all" | "ae" | "hc";

/**
 * One channel's part of the tracker, counted as the Social tab's list counts it. An episode of neither channel, and
 * a Short with no episode, stay. The backlog's one prompt covers both channels, so it is only there under Both.
 */
export function forChannel(tracker: Tracker, filter: ChannelFilter): Tracker {
  if (filter === "all") return tracker;
  const episodes = tracker.episodes.filter((episode) => episode.channel === filter || channelWord(episode.channel) === "YT");
  // The Shorts with no episode show under either channel, so they count under it too.
  const counts = recount({ ...tracker, episodes, unmatched: tracker.unmatched ?? [] });
  return { ...tracker, episodes, counts, backlog: { count: counts.backlog } };
}

/**
 * The tracker as it would read after a tick, before the server answers (the optimistic draw). A tick makes the
 * Short linked; taking it back puts it where its episode says (ready, backlog or waiting are the server's call,
 * so the Short's last unlinked status is passed in as *back*).
 */
export function applyTick(tracker: Tracker, shortId: string, linked: true | null, back: ShortStatus, by = "you"): Tracker {
  const change = (short: Short): Short => {
    if (short.id !== shortId) return short;
    if (linked) return { ...short, status: "linked", confirmed_by: by, confirmed_at: new Date().toISOString() };
    const { confirmed_at: _at, confirmed_by: _by, ...rest } = short;
    return { ...rest, status: back };
  };
  const episodes = tracker.episodes.map((episode) => {
    if (!episode.shorts.some((short) => short.id === shortId)) return episode;
    const shorts = episode.shorts.map(change);
    return { ...episode, shorts, state: worstOf(shorts) };
  });
  const next = { ...tracker, episodes, unmatched: tracker.unmatched.map(change) };
  return { ...next, counts: recount(next) };
}

/** Find a Short and its episode (null for an unmatched one). */
export function findShort(tracker: Tracker, shortId: string): { short: Short; episode: Episode | null } | null {
  for (const episode of tracker.episodes) {
    const short = episode.shorts.find((entry) => entry.id === shortId);
    if (short) return { short, episode };
  }
  const short = tracker.unmatched.find((entry) => entry.id === shortId);
  return short ? { short, episode: null } : null;
}

/**
 * The server's default cutoff (AE_SHORTS_RELATED_CUTOFF): an episode public before it is backlog. Used only for
 * the optimistic draw of a tick taken back; the server's answer, a moment later, has the last word.
 */
export const CUTOFF = "2026-12-10T00:00:00Z";

/** The status a Short goes back to when its tick is taken back, from what its episode says. */
export function backStatus(episode: Episode | null): ShortStatus {
  if (!episode || !episode.public) return "waiting";
  const at = parse(episode.publish_at)?.getTime();
  return at !== undefined && at < Date.parse(CUTOFF) ? "backlog" : "ready";
}

/**
 * Whether a tick on this Short does anything: a waiting one cannot be linked in Studio yet, a not linkable one not at
 * all (its episode is on the other channel), and a seeded or detected one cannot be taken back. A not offered one
 * can: someone may have linked it by hand.
 */
export const canTick = (short: Short): boolean => short.status !== "waiting" && short.status !== "not_linkable" && !short.detected && !isSeeded(short);

/** The words a failed write says (the change is already back as it was). */
export function failText(what: string, reason: string): string {
  return `Could not save ${what}: ${reason}. Nothing changed; try again.`;
}

/** What Mark all linked says once every Short has been tried. */
export function markedText(total: number, failed: readonly string[], reason: string): string {
  if (!failed.length) return `Saved: ${plural(total, "Short")} marked linked.`;
  if (failed.length === total) return failText("the ticks", reason);
  return `Marked ${total - failed.length} of ${total} linked. Could not mark ${failed.join(", ")}: ${reason}. Tick to try again.`;
}

/** "Applied: 4 rows read, 4 linked." and, when there were any, "1 not offered, 1 failed." */
export function appliedText(answer: Pick<ResultAnswer, "applied" | "skipped">): string {
  const rows = answer.applied.length + answer.skipped.length;
  const by = new Map<string, number>();
  for (const row of answer.applied) by.set(row.result, (by.get(row.result) ?? 0) + 1);
  const linked = by.get("linked") ?? 0;
  const others = [...by.entries()].filter(([result]) => result !== "linked").map(([result, n]) => `${n} ${result}`);
  const tail = others.length ? ` ${others.join(", ")}.` : "";
  return `${plural(rows, "row")} read, ${linked} linked.${tail}`;
}

/** "Line 3: unknown Short id" for each skipped row. */
export const skippedLine = (row: ResultSkipped): string => `Line ${row.line}: ${row.reason}`;
