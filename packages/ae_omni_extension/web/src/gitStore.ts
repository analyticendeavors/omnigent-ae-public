// The Git repos store (2026-12-22): one answer of `GET /v1/ae/git`, the viewer's scope, filter and
// picked repo, and the rules that turn them into rows. git.ts reads and publishes; repoList.ts and
// repoPane.ts draw from here, so each can mount alone in any host and still agree with the other.
// Nothing here reads the server: the waiting items come from the Needs you store.

import type { AttentionItem, AttentionSource, GitAlert, GitOverview, GitPull, GitRepo, GitRun, GitScope, GitTotals, PrCard } from "./api";
import { attentionCount, getAttention, onAttention, uncounted } from "./attentionStore";
import { closes } from "./bumps";

/** A waiting alert older than this is stuck: GitHub's alerts normally lag a fix by hours, and
 *  on 2026-10-22 its dependency graph dropped a push and kept 22 fixed alerts open for days. */
export const STUCK_HOURS = 24;
/** A branch with no PR, not kept, whose last commit is older than this is an old branch (2026-10-24). */
export const OLD_BRANCH_DAYS = 14;
/** The Dependency Sweep runs every 6 hours; no run started for 8 is late (2026-10-24). */
export const SWEEP_LATE_HOURS = 8;

const HOUR = 3_600_000;
const DAY = 86_400_000;

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

// ── words and numbers ───────────────────────────────────────────────────────

export type Tone = "ok" | "warn" | "err" | "muted";

/** The state pill of a pull request: its words and colour. */
export function pullPill(pr: Pick<GitPull, "draft" | "merge_state" | "checks">): {
  label: string;
  tone: Tone;
} {
  // A draft is nobody's to merge yet, but its conflicts grow while it waits, so it says so.
  if (pr.draft) return pr.merge_state === "DIRTY" ? { label: "Draft, conflicts", tone: "warn" } : { label: "Draft", tone: "muted" };
  if (pr.merge_state === "CLEAN") return { label: "Ready", tone: "ok" };
  if (pr.merge_state === "BEHIND") return { label: "Behind", tone: "warn" };
  if (pr.merge_state === "DIRTY") return { label: "Conflicts", tone: "err" };
  if (pr.checks === "FAILURE" || pr.checks === "ERROR") {
    return { label: "Checks failing", tone: "err" };
  }
  if (pr.merge_state === "UNSTABLE" || pr.checks === "PENDING") {
    return { label: "Checks running", tone: "warn" };
  }
  if (pr.merge_state === "BLOCKED") return { label: "Blocked", tone: "warn" };
  return { label: (pr.merge_state ?? "UNKNOWN").toLowerCase(), tone: "muted" };
}

/** The head commit's checks as a muted phrase. */
export function checksText(checks: string | null): string {
  if (checks === "SUCCESS") return "checks passed";
  if (checks === "FAILURE" || checks === "ERROR") return "checks failing";
  if (checks === "PENDING" || checks === "EXPECTED") return "checks running";
  return checks === null ? "no checks" : "checks not known";
}

/** `1:54 PM` today, else `Oct 18`, in the viewer's clock. */
export function whenShort(iso: string, now = Date.now()): string {
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return "";
  if (new Date(ms).toDateString() === new Date(now).toDateString()) {
    return new Date(ms).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  }
  return new Date(ms).toLocaleDateString([], { month: "short", day: "numeric" });
}

/** An age: `today`, `3 days`, `5 weeks`, `4 months`, `2 years`. */
export function ageText(iso: string | null | undefined, now = Date.now()): string {
  const at = iso ? Date.parse(iso) : Number.NaN;
  if (Number.isNaN(at)) return "";
  const days = Math.max(0, Math.floor((now - at) / DAY));
  if (days === 0) return "today";
  if (days < 14) return plural(days, "day");
  if (days < 60) return plural(Math.floor(days / 7), "week");
  if (days < 730) return plural(Math.floor(days / 30), "month");
  return plural(Math.floor(days / 365), "year");
}

/** `2 days ago`, but `today` stays `today`. */
export const ago = (iso: string | null | undefined, now: number) => {
  const age = ageText(iso, now);
  return age === "today" || age === "" ? age : `${age} ago`;
};

/** `4 drafts`; `4+ drafts` when the server cut its lists to fit, so there may be more. */
export const counted = (n: number, cut: boolean | undefined, one: string, many = `${one}s`): string =>
  cut ? `${n}+ ${many}` : plural(n, one, many);

export const shortName = (repo: string) => repo.slice(repo.indexOf("/") + 1);
export const dependabotUrl = (repo: string) => `https://github.com/${repo}/security/dependabot`;
export const isDependabot = (pr: GitPull) => (pr.author ?? "").toLowerCase().startsWith("dependabot");
export const stamp = (iso: string | null | undefined) => (iso ? Date.parse(iso) : Number.NaN);

/** A run's outcome in words: its conclusion, else where it is. */
export function runWords(run: GitRun): string {
  return (run.conclusion ?? run.status).replace(/_/g, " ");
}

export function runTone(run: GitRun): Tone {
  if (run.conclusion === "success") return "ok";
  if (run.conclusion === "failure" || run.conclusion === "timed_out") return "err";
  return "muted";
}

/** Repos the card acts on: view-only ones are listed on their own and left out of totals. */
export const live = (data: GitOverview): GitRepo[] => data.repos.filter((repo) => !repo.view_only);

// ── what is in motion, and what is quiet ────────────────────────────────────

const failing = (pr: GitPull) => pr.checks === "FAILURE" || pr.checks === "ERROR";
const running = (pr: GitPull) => pr.merge_state === "UNSTABLE" || pr.checks === "PENDING";
/** The sweep rebases and re-reads these on its own; BLOCKED is a review it will not give. */
const sweeps = (pr: GitPull) => isDependabot(pr) && (pr.merge_state === "BEHIND" || pr.merge_state === "UNKNOWN");

/** A branch with no readable date is not called old: nothing says it is. */
export function isOldBranch(branch: { last_commit_at: string | null; kept?: boolean }, now: number): boolean {
  const at = stamp(branch.last_commit_at);
  return !branch.kept && !Number.isNaN(at) && now - at > OLD_BRANCH_DAYS * DAY;
}

/** Since when the fix of *alerts* is on the default branch: the oldest one's; null when the server does not say it for each. */
export const fixedSince = (alerts: GitAlert[]): string | null =>
  alerts.every((alert) => alert.waiting_since) ? (alerts.map((alert) => alert.waiting_since!).sort((a, b) => stamp(a) - stamp(b))[0] ?? null) : null;

export interface MotionRow {
  icon: "pull" | "alert";
  title: string;
  word: string;
  tone: Tone;
  /** More facts, as the row's tooltip. */
  hint: string;
  /** The same facts, one by one, in grey on the row. */
  note?: string[];
  url?: string;
}

export interface Analysis {
  oldBranches: number;
  recentBranches: number;
  keptBranches: number;
  /** Not the owner's to move: drafts, then checks running, then what waits on GitHub or the sweep. */
  motion: MotionRow[];
}

/** A pull request's facts: `checks passed`, `updated 2 days ago`. */
export function pullFacts(pr: GitPull, now: number): string[] {
  const updated = ago(pr.updated_at, now);
  return [checksText(pr.checks), updated ? `updated ${updated}` : ""].filter(Boolean);
}

/** Sort what is not the owner's to move into rows, and count the branches by age. */
export function analyze(data: GitOverview, now = Date.now()): Analysis {
  const drafts: MotionRow[] = [];
  const checks: MotionRow[] = [];
  const waiting: MotionRow[] = [];
  let recent = 0;
  let old = 0;
  let kept = 0;
  let sweepPrs = 0;
  const sweepRepos = new Set<string>();

  for (const repo of live(data)) {
    const lagging = repo.alerts.filter((alert) => {
      if (alert.bucket !== "waiting") return false;
      const since = stamp(alert.waiting_since ?? alert.created_at);
      return Number.isNaN(since) || now - since <= STUCK_HOURS * HOUR;
    });
    if (lagging.length) {
      const when = ago(fixedSince(lagging), now);
      waiting.push({
        icon: "alert",
        title: `${counted(lagging.length, data.list_cut, "alert")} in ${shortName(repo.repo)}, fixed on ${repo.default_branch}`,
        word: "Waiting on GitHub",
        tone: "muted",
        hint: when ? `Fixed ${when}` : "",
        note: when ? [`fixed ${when}`] : undefined,
        url: dependabotUrl(repo.repo),
      });
    }
    for (const pr of repo.prs) {
      const facts = [shortName(repo.repo), ...pullFacts(pr, now)];
      const row = { icon: "pull" as const, title: `#${pr.number} ${pr.title}`, hint: facts.join(", "), note: facts, url: pr.url };
      if (pr.draft) {
        const { label, tone } = pullPill(pr);
        drafts.push({ ...row, word: label, tone });
      } else if (failing(pr) || ["DIRTY", "CLEAN"].includes(pr.merge_state ?? "")) {
        // The owner's to move: the Needs you panel lists it.
      } else if (running(pr)) {
        checks.push({ ...row, word: "Checks running", tone: "warn" });
      } else if (sweeps(pr)) {
        sweepPrs += 1;
        sweepRepos.add(repo.repo);
      } else if (pr.merge_state !== "BEHIND" && pr.merge_state !== "BLOCKED") {
        // UNKNOWN, HAS_HOOKS or no state yet: GitHub is still working it out.
        waiting.push({ ...row, word: "Waiting on GitHub", tone: "muted" });
      }
    }
    for (const branch of repo.branches) {
      if (branch.kept) kept += 1;
      else if (isOldBranch(branch, now)) old += 1;
      else recent += 1;
    }
  }
  if (sweepPrs) {
    waiting.push({
      icon: "pull",
      title: `${counted(sweepPrs, data.list_cut, "Dependabot pull request")} in ${counted(sweepRepos.size, data.list_cut, "repo")}`,
      word: "Sweep updates them",
      tone: "muted",
      hint: "The Dependency Sweep brings these up to date on its next run",
    });
  }
  return {
    oldBranches: old,
    recentBranches: recent,
    // The lists may be shortened to fit; the total never is.
    keptBranches: data.totals.branches_kept ?? kept,
    motion: [...drafts, ...checks, ...waiting],
  };
}

// ── the waiting items of each repo ──────────────────────────────────────────

/** The Needs you sources whose rows are about a GitHub repo. */
const REPO_SOURCES: AttentionSource[] = ["git", "git-mine", "issues", "community"];

/** `owner/repo` from a github.com link, lower case; null for anything else (an account's own page too). */
export function repoOfUrl(url: string): string | null {
  const found = /^https:\/\/github\.com\/([^/?#]+)\/([^/?#]+)/.exec(url);
  return found ? `${found[1]}/${found[2]}`.toLowerCase() : null;
}

export function itemsByRepo(items: AttentionItem[], scope: GitScope): Map<string, AttentionItem[]> {
  const out = new Map<string, AttentionItem[]>();
  const seen = new Set<string>();
  // A repo on both lists has each item twice. The company's copy stays, as its repo row does.
  const ordered = [...items].sort((a, b) => Number(a.source === "git-mine") - Number(b.source === "git-mine"));
  for (const item of ordered) {
    // Personal items belong to the viewer's own list, everything else to the company's.
    if (!REPO_SOURCES.includes(item.source) || (scope !== "all" && (item.source === "git-mine") !== (scope === "mine"))) continue;
    const repo = repoOfUrl(item.url);
    const key = `${item.kind} ${item.url.toLowerCase()}`;
    if (!repo || seen.has(key)) continue;
    seen.add(key);
    out.set(repo, [...(out.get(repo) ?? []), item]);
  }
  return out;
}

// ── one status word per repo ────────────────────────────────────────────────

export interface RepoState {
  word: string;
  tone: Tone;
  /** Worst first: 0 is the worst. */
  rank: number;
}

/**
 * True when the repo's own rows show what *item* is about. The server cuts its Git answer to fit (the
 * longest lists, then whole repos) while Needs you keeps the item, so the row can be missing.
 */
export function hasRow(repo: GitRepo, { kind, url }: AttentionItem): boolean {
  if (kind === "pr-failing" || kind === "pr-ready" || kind === "pr-update") return repo.prs.some((pr) => pr.url === url);
  if (kind === "alerts-fix") return repo.alerts.some((alert) => alert.bucket === "fix");
  if (kind === "alerts-stuck") return repo.alerts.some((alert) => alert.bucket === "waiting");
  if (kind === "branch") return repo.branches.some((branch) => branch.url === url);
  return kind === "repo-error" && Boolean(repo.error);
}

/** The one word a repo says in the list, worst first. *items* are its counted Needs you rows. */
export function repoState(repo: GitRepo, items: AttentionItem[], now = Date.now()): RepoState {
  const open = repo.prs.filter((pr) => !pr.draft);
  const drafts = repo.prs.length - open.length;
  // These have a word of their own below, from the repo's own row when the answer still holds it.
  const said = ["pr-failing", "pr-ready", "alerts-fix", "repo-error"];
  const rest = items.filter((item) => !said.includes(item.kind) || !hasRow(repo, item));
  const urgent = rest.filter((item) => item.tone === "urgent").length;
  const conflicts = open.filter((pr) => pr.merge_state === "DIRTY").length;
  const words: Array<[number, (n: number) => string, Tone]> = [
    [repo.error ? 1 : 0, () => "Not read", "err"],
    [repo.view_only ? 0 : open.filter(failing).length, (n) => `${n} failing`, "err"],
    [repo.view_only ? 0 : repo.alerts.filter((alert) => alert.bucket === "fix").length, (n) => plural(n, "alert"), "err"],
    [urgent, (n) => `${n} urgent`, "err"],
    [repo.view_only ? 0 : conflicts, (n) => (n === 1 ? "Conflicts" : `${n} conflicts`), "err"],
    [rest.length - urgent, (n) => `${n} to review`, "warn"],
    [repo.view_only ? 1 : 0, () => "View only", "muted"],
    [repo.prs.filter((pr) => pr.draft && pr.merge_state === "DIRTY").length, (n) => (n === 1 ? "Conflicts" : `${n} conflicts`), "warn"],
    [open.filter((pr) => pr.merge_state === "CLEAN").length, (n) => `${n} ready`, "ok"],
    [open.filter(running).length, (n) => `${n} running`, "muted"],
    [repo.alerts.length, (n) => `${n} waiting`, "muted"],
    [drafts, (n) => plural(n, "draft"), "muted"],
    [open.length, (n) => `${n} open`, "muted"],
    [repo.branches.filter((branch) => isOldBranch(branch, now)).length, (n) => `${n} old`, "muted"],
    [repo.branches.length, (n) => plural(n, "branch", "branches"), "muted"],
  ];
  const rank = words.findIndex(([n]) => n > 0);
  const hit = words[rank];
  return hit ? { word: hit[1](hit[0]), tone: hit[2], rank } : { word: "Quiet", tone: "muted", rank: words.length };
}

export interface RepoRow {
  repo: GitRepo;
  state: RepoState;
  /** The counted Needs you rows about this repo. */
  items: AttentionItem[];
  /** The report issues Needs you keeps folded away. */
  reports: AttentionItem[];
  /** Something is open or waiting here; the rest fold under "N quiet repos". */
  active: boolean;
}

/** A repo Needs you names that the Git answer does not list: only its waiting rows are known. */
const unlisted = (item: AttentionItem): GitRepo => {
  const [, , , owner, name] = item.url.split("/");
  return {
    repo: `${owner}/${name}`,
    url: `https://github.com/${owner}/${name}`,
    default_branch: "main",
    view_only: false,
    pushed_at: null,
    error: null,
    prs: [],
    alerts: [],
    branches: [],
  };
};

/** Every repo of the answer, and every repo with a waiting item, worst first. */
export function repoRows(state: Readonly<GitState> = store, now = Date.now()): RepoRow[] {
  const data = state.data;
  if (!data?.configured) return [];
  const needs = getAttention().data;
  const items = itemsByRepo((needs?.items ?? []).filter((item) => !uncounted(item)), state.scope);
  const reports = itemsByRepo(needs?.quiet ?? [], state.scope);
  const known = new Set(data.repos.map((repo) => repo.repo.toLowerCase()));
  const extra = [...items].filter(([name]) => !known.has(name)).map(([, found]) => unlisted(found[0]!));
  return [...data.repos, ...extra]
    .map((repo) => {
      // Every alert to fix was fixed by a merge from this page: the item about them is behind.
      const done = !data.list_cut && repo.alerts.some((alert) => alert.fixed_by) && !repo.alerts.some((alert) => alert.bucket === "fix");
      const mine = (items.get(repo.repo.toLowerCase()) ?? []).filter((item) => !(done && item.kind === "alerts-fix"));
      const some = repo.prs.length + repo.alerts.length + repo.branches.length > 0;
      return {
        repo,
        items: mine,
        reports: reports.get(repo.repo.toLowerCase()) ?? [],
        state: repoState(repo, mine, now),
        active: mine.length > 0 || Boolean(repo.error) || (some && !repo.view_only),
      };
    })
    .sort((a, b) => a.state.rank - b.state.rank);
}

// ── the filters ─────────────────────────────────────────────────────────────

export type Chip = "active" | "prs" | "alerts" | "branches" | "viewonly" | "all";

export interface Filter {
  id: Chip;
  label: string;
  /** Whether the list shows *row* under this filter. */
  has: (row: RepoRow) => boolean;
  /** The number beside it: repos, or for the three kinds the rows themselves. "6+" when the answer was cut. */
  count: (data: GitOverview, rows: RepoRow[]) => string;
  /** What part of the number matters, "" when none does. */
  note: (data: GitOverview, now: number) => string;
}

/** Counted from the server's totals, which stay full when it cuts the lists. */
const kind = (list: "prs" | "alerts" | "branches", total: (totals: GitTotals) => number) => ({
  has: ({ repo }: RepoRow) => !repo.view_only && repo[list].length > 0,
  count: (data: GitOverview) => String(total(data.totals)),
});
/** Counted from the rows: a cut answer may have dropped some, so it says "at least". */
const matching = (has: (row: RepoRow) => boolean) => ({
  has,
  count: (data: GitOverview, rows: RepoRow[]) => `${rows.filter(has).length}${data.list_cut ? "+" : ""}`,
});
const some = (parts: Array<[number, string]>) => parts.filter(([n]) => n > 0).map(([n, word]) => `${n} ${word}`).join(", ");

export const FILTERS: Filter[] = [
  {
    id: "active",
    label: "Active",
    ...matching((row) => row.active),
    note: () => {
      // The issues are the company's, so the viewer's own list has none.
      const n = store.scope === "mine" ? 0 : attentionCount("issues");
      return n ? `${plural(n, "issue")} for you` : "";
    },
  },
  { id: "prs", label: "Pull requests", ...kind("prs", (totals) => totals.prs), note: (data) => some([[data.totals.prs_ready, "ready to merge"]]) },
  {
    id: "alerts",
    label: "Alerts",
    ...kind("alerts", (totals) => totals.alerts_fix + totals.alerts_waiting),
    note: (data) => some([[data.totals.alerts_fix, "to fix"], [data.totals.alerts_waiting, "waiting on GitHub"]]),
  },
  {
    id: "branches",
    label: "Branches",
    ...kind("branches", (totals) => totals.branches),
    note: (data, now) => {
      const old = analyze(data, now).oldBranches;
      return old ? `${old}${data.list_cut ? "+" : ""} old` : "";
    },
  },
  { id: "viewonly", label: "View only", ...matching(({ repo }) => repo.view_only), note: () => "" },
  { id: "all", label: "All", ...matching(() => true), note: () => "" },
];

export const isChip = (value: unknown): value is Chip => FILTERS.some((filter) => filter.id === value);

/** True when *query* is in the repo's name, or in anything open there. */
export function matches({ repo, items }: RepoRow, query: string): boolean {
  const q = query.trim().toLowerCase();
  return (
    q === "" ||
    [
      repo.repo,
      ...repo.prs.map((pr) => `#${pr.number} ${pr.title}`),
      ...repo.alerts.map((alert) => alert.package),
      ...repo.branches.map((branch) => branch.name),
      ...items.map((item) => item.title),
    ].some((text) => text.toLowerCase().includes(q))
  );
}

// ── the store ───────────────────────────────────────────────────────────────

export interface GitState {
  data: GitOverview | null;
  error: unknown;
  /** When the last good answer landed; 0 before it. */
  at: number;
  /** Which list is read (Company, Mine, All). */
  scope: GitScope;
  chip: Chip;
  query: string;
  /** `owner/repo` of the opened repo; null shows In motion and Quiet. */
  picked: string | null;
  /** The last change closed the open repo because no answer names it any more; no one pressed Back. */
  dropped: boolean;
  /** "N quiet repos" is open. */
  quietOpen: boolean;
  /** Bumped when the pane sets the filter, so the list can come into view. */
  reveal: number;
}

const fresh = (): GitState => ({
  data: null,
  error: null,
  at: 0,
  scope: "all",
  chip: "active",
  query: "",
  picked: null,
  dropped: false,
  quietOpen: false,
  reveal: 0,
});

/** What only the reader (git.ts) can do: ask for another list, and remember the filter. */
export interface GitReader {
  readScope: (scope: GitScope) => void;
  saveChip: (chip: Chip) => void;
}

let store = fresh();
let reader: GitReader | null = null;
const listeners = new Set<() => void>();
let stopAttention: () => void = () => undefined;

export const getGit = (): Readonly<GitState> => store;

/** Hear every change: of this store, and of Needs you, whose items the rows are built from. */
export function onGit(listener: () => void): () => void {
  if (!listeners.size) stopAttention = onAttention(() => publishGit({}));
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (!listeners.size) stopAttention();
  };
}

/** Alerts whose fix was merged from this page: by which pull request, when, and what the repo's Needs you item
 * said then. By the alert's link. */
const fixedHere = new Map<string, { by: number; at: number; said: string | undefined }>();
/** How long an alert stays "fixed by" while the list still has it to fix. An answer's time is when it was
 * composed, not when GitHub was read, so it cannot end this. */
const HOLD_MS = 30 * 60_000;

/** *data* with the alerts fixed from this page waiting on GitHub, until an answer read later says how they stand. */
function withFixed(data: GitOverview): GitOverview {
  let moved = 0;
  const repos = data.repos.map((repo) => {
    if (!repo.alerts.some(({ url, bucket }) => bucket === "fix" && fixedHere.has(url))) return repo;
    const alerts = repo.alerts.map((alert): GitAlert => {
      const fixed = alert.bucket === "fix" ? fixedHere.get(alert.url) : undefined;
      if (!fixed || Date.now() - fixed.at > HOLD_MS) return alert;
      moved += 1;
      return { ...alert, bucket: "waiting", waiting_since: new Date(fixed.at).toISOString(), fixed_by: fixed.by };
    });
    return { ...repo, alerts };
  });
  if (!moved) return data;
  const { alerts_fix, alerts_waiting } = data.totals;
  return { ...data, repos, totals: { ...data.totals, alerts_fix: Math.max(0, alerts_fix - moved), alerts_waiting: alerts_waiting + moved } };
}

/** *card* was merged from this page: the alerts it closes wait on GitHub from now on. */
export function noteMerged(card: PrCard): void {
  const repo = store.data?.repos.find((found) => found.repo.toLowerCase() === card.repo.toLowerCase());
  const pr = repo?.prs.find((found) => found.number === card.number);
  const fixed = pr ? repo!.alerts.filter((alert) => alert.bucket === "fix" && closes(pr, alert, card, repo!.default_branch)) : [];
  const said = getAttention().data?.items.find((item) => item.kind === "alerts-fix" && repoOfUrl(item.url) === card.repo.toLowerCase())?.title;
  for (const alert of fixed) fixedHere.set(alert.url, { by: card.number, at: Date.now(), said });
  if (fixed.length) publishGit({});
}

/** How many alerts of *repo* a merge from this page fixed that *item* still counts: one read since says otherwise. */
export const fixedCount = (repo: GitRepo, item: { title: string }): number =>
  repo.alerts.filter((alert) => alert.fixed_by && fixedHere.get(alert.url)?.said === item.title).length;

/** What the list says about the pull request at *url* now; a details read is old once this changes. */
export function listedPull(url: string): string {
  const key = url.toLowerCase();
  const pr = store.data?.repos.flatMap((repo) => repo.prs).find((found) => found.url.toLowerCase() === key);
  return JSON.stringify(pr ? [pr.checks, pr.merge_state, pr.draft, pr.updated_at] : null);
}

/**
 * Change the store and tell every piece. An open repo the answers no longer name is closed here, before
 * anyone draws, so the list, the pane and the narrow layout always agree on what is open.
 */
export function publishGit(patch: Partial<GitState>): void {
  store = { ...store, ...patch, dropped: false };
  if (store.data) store = { ...store, data: withFixed(store.data) };
  if (store.picked && store.data?.configured && !pickedRow()) store = { ...store, picked: null, dropped: true };
  for (const listener of [...listeners]) listener();
}

/** The same answer read again: its time moves, and nothing is drawn. */
export function touchGit(at: number): void {
  store = { ...store, at };
}

/** A new reader starts from an empty store; null when the page leaves. */
export function setGitReader(next: GitReader | null): void {
  reader = next;
  publishGit(fresh());
}

export function setGitScope(scope: GitScope): void {
  if (scope !== store.scope) reader?.readScope(scope);
}

export function setGitChip(chip: Chip, reveal = false): void {
  publishGit({ chip, quietOpen: false, ...(reveal ? { query: "", reveal: store.reveal + 1 } : {}) });
  reader?.saveChip(chip);
}

export const pickRepo = (repo: string | null): void => publishGit({ picked: repo });

/** The opened repo's row; null when none is picked or the last answer no longer lists it. */
export function pickedRow(rows: RepoRow[] = repoRows()): RepoRow | null {
  const name = store.picked?.toLowerCase();
  return rows.find((row) => row.repo.repo.toLowerCase() === name) ?? null;
}
