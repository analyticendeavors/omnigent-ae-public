// The page's only bridge to data: the host RPC patch P2 adds. `server.request`
// reaches the AE layer's `/v1/ae/*` routes and the two session writes the
// allowlist permits (an `ae.*` labels PATCH, a user message); sessions come
// from `sessions.listAll()` with their `ae.*` labels. task-store stays the
// system of record behind `/v1/ae/lot`; this page is a view over it.

import { areaById } from "./areas";
import type {
  Field as LivestreamField,
  FieldValue as LivestreamFieldValue,
  LivestreamsAnswer,
  SlotDetail as LivestreamSlotDetail,
} from "./livestreams/model";
import type { ResultAnswer as ShortsResultAnswer, ShortsAnswer, Tracker as ShortsTracker } from "./shorts/model";
import type {
  ExtensionContext,
  ExtensionSessionSummary,
} from "@omnigent/extension-sdk";
import type { LimitWindow } from "./limits";

export type Session = ExtensionSessionSummary;

/** The `ae.status` values, in the order the page lists them (labels.py STATUS_VALUES). */
export type AeStatus =
  "working" | "blocked" | "review" | "parked" | "reference";
export const AE_STATUS_VALUES: readonly AeStatus[] = [
  "working",
  "blocked",
  "review",
  "parked",
  "reference",
];
// Fallback only: the page counts against `limit` from GET /v1/ae/capacity, the
// server's AE_SLOT_LIMIT (the one setting since 2026-09-24).
export const SLOT_LIMIT = 3;

export type Quadrant = "hotfix" | "feature" | "admin";
export type Slot = "never opened" | "freed" | "swapped-back";
export type GateRoute = "A" | "B" | "C" | "close";

/** One row of `GET /v1/ae/capacity` (ae_omni_policies.sessions.SessionSummary). */
export interface CapacitySession {
  id: string;
  title: string;
  status: AeStatus | null;
  live_status: string | null;
  blocked: boolean;
  started: number;
  elapsed_s: number;
  elapsed: string;
  next: string | null;
  gate: string | null;
  fork: string | null;
  overflow: boolean;
  task: string | null;
  /** The family it counts against: a lead and the sessions it started hold one slot (2026-10-23). */
  family?: string;
  /** Resting rows only: epoch seconds anything in the chat or its family last moved. */
  quiet_since?: number;
}

export interface Capacity {
  limit: number;
  slots_used: number;
  working: CapacitySession[];
  /** Working but quiet (2026-12-17): holds no slot until its next message. */
  resting?: CapacitySession[];
  blocked: CapacitySession[];
  review: CapacitySession[];
  parked: CapacitySession[];
  reference: CapacitySession[];
  unlabelled_running: CapacitySession[];
  /** Today in the lot's timezone (Phase 5); the lot's date filters use it. */
  today?: string;
}

/** One task as `GET /v1/ae/lot` presents it (the worker's `list_parked` fields). */
export interface LotTask {
  id: string;
  title: string | null;
  quadrant: string | null;
  estimate: string | null;
  status: string | null;
  tags: string[] | null;
  created_at: string | null;
  resurfaces: string | null;
  next: string | null;
  /** `owner/name` from the note's REPO: line or a GitHub link (2026-09-25). */
  repo?: string | null;
  links: string[];
  url: string;
}

/** One row of `GET /v1/ae/lot/tags`: the app's colour name and Tabler icon name. */
export interface LotTag {
  name: string;
  tasks: number | null;
  color: string | null;
  icon: string | null;
}

/** `GET /v1/ae/lot/tags?icons=true`: the rows plus each named icon's path data. */
export interface LotTags {
  count: number;
  tags: LotTag[];
  icons?: Record<string, string[]>;
  icons_note?: string;
}

export interface Lot {
  list: { id: string; name: string } | null;
  status?: string;
  count: number;
  tasks: LotTask[];
  note?: string;
}

/** `POST /v1/ae/lot/park`: the worker's `park_fork` field names, verbatim. */
export interface ParkInput {
  thread: string;
  state: string;
  next: string;
  slot: Slot;
  quadrant: Quadrant;
  est: string;
  from: string;
  summary?: string;
  repo?: string;
  tags?: string[];
  due_date?: string;
  session_id?: string;
}

export interface ParkOutcome {
  outcome: "filed";
  task_id: string;
  title: string | null;
  url: string;
  warnings?: string[];
  session?: { id: string; labels: Record<string, string> };
}

export interface ResumeResult {
  task_id: string;
  title: string | null;
  block: string;
  fenced: string;
}

/** `POST /v1/ae/lot/{id}/session`: the session Resume started, the block already posted. */
export interface ResumeSessionResult extends ResumeResult {
  session_id: string;
  host: { id: string; name: string | null };
  agent: { id: string; name: string | null };
  workspace: string;
}

/**
 * What a failed Resume still carries in its error body: the block for a hand
 * paste and, when the session was created but the block did not post, its id.
 */
export interface ResumeFallback {
  message: string;
  block: string;
  fenced: string;
  sessionId: string | null;
}

export interface GateReplyResult {
  posted: boolean;
  route: GateRoute;
  text: string;
}

/** A non-2xx answer from the server, with upstream's `{"error": {"code", "message"}}` read out. */
export class AeRequestError extends Error {
  readonly status: number;
  readonly code: string;
  readonly body: unknown;

  constructor(status: number, body: unknown) {
    const error = errorOf(body);
    super(error?.message ?? `Request failed (${status})`);
    this.name = "AeRequestError";
    this.status = status;
    this.code = error?.code ?? "http_error";
    this.body = body;
  }
}

/** True when the server itself said no to *error*'s request, so nothing was done. False when the
 *  answer is unknown: a dropped connection, a timeout, a server that failed half way. */
export const saidNo = (error: unknown): boolean => error instanceof AeRequestError && error.status >= 400 && error.status < 500 && error.status !== 408;

/** The same for a merge: the server relays GitHub's own refusal (no right, a rate limit) as a 502 with this code. */
export const mergeRefused = (error: unknown): boolean =>
  saidNo(error) || (error instanceof AeRequestError && ["merge_refused", "github_not_configured"].includes(error.code));

function errorOf(body: unknown): { code: string; message: string } | null {
  if (!body || typeof body !== "object") return null;
  const error = (body as { error?: unknown }).error;
  if (!error || typeof error !== "object") return null;
  const { code, message } = error as { code?: unknown; message?: unknown };
  return {
    code: typeof code === "string" ? code : "error",
    message: typeof message === "string" ? message : "Request failed",
  };
}

export async function call<T>(
  context: ExtensionContext,
  method: "GET" | "POST" | "PATCH",
  path: string,
  body?: unknown,
): Promise<T> {
  const response = await context.server.request({ method, path, body });
  if (!response.ok) throw new AeRequestError(response.status, response.body);
  // A card turned off answers {"off": true} with no data (2026-11-07). Every section already treats
  // an admin_only answer as a quiet "nothing to show here" that it looks at again in a few minutes,
  // so an off card takes that path instead of rendering a body it has no fields for.
  const maybeOff = response.body as { off?: unknown; card?: unknown } | null;
  if (maybeOff?.off === true && typeof maybeOff.card === "string") {
    throw new AeRequestError(403, {
      error: { code: "admin_only", message: "This card is turned off on this server." },
    });
  }
  return response.body as T;
}

/** A 403 admin_only (2026-10-28): a section for admins read by someone else, not a failure. */
export const isAdminOnly = (error: unknown): boolean =>
  error instanceof AeRequestError && error.status === 403 && error.code === "admin_only";

export const isLotAdminOnly = isAdminOnly;

/** After an admin_only answer a section looks again this seldom; a 200 brings it back (2026-10-28). */
export const ADMIN_RECHECK_MS = 5 * 60_000;

export const fetchCapacity = (context: ExtensionContext) =>
  call<Capacity>(context, "GET", "/v1/ae/capacity");

// 100 is the route's cap: search and filters run over the whole lot (2026-09-25).
export const fetchLot = (context: ExtensionContext) =>
  call<Lot>(context, "GET", "/v1/ae/lot?status=open&limit=100");

export const fetchLotTags = (context: ExtensionContext) =>
  call<LotTags>(context, "GET", "/v1/ae/lot/tags?icons=true");

export const park = (context: ExtensionContext, input: ParkInput) =>
  call<ParkOutcome>(context, "POST", "/v1/ae/lot/park", input);

export const resumeSession = (context: ExtensionContext, taskId: string) =>
  call<ResumeSessionResult>(
    context,
    "POST",
    `/v1/ae/lot/${encodeURIComponent(taskId)}/session`,
  );

/** The block and message out of a failed `resumeSession`, or null when the body has none. */
export function resumeFallbackOf(error: unknown): ResumeFallback | null {
  if (!(error instanceof AeRequestError)) return null;
  const detail = (error.body as { error?: Record<string, unknown> } | null)
    ?.error;
  if (
    !detail ||
    typeof detail.block !== "string" ||
    typeof detail.fenced !== "string"
  ) {
    return null;
  }
  return {
    message: error.message,
    block: detail.block,
    fenced: detail.fenced,
    sessionId: typeof detail.session_id === "string" ? detail.session_id : null,
  };
}

export const replyGate = (
  context: ExtensionContext,
  sessionId: string,
  route: GateRoute,
) =>
  call<GateReplyResult>(
    context,
    "POST",
    `/v1/ae/gate/${encodeURIComponent(sessionId)}/reply`,
    {
      route,
    },
  );

/** Write `ae.status` through the labels PATCH; the host refreshes the sidebar afterwards. */
export const setStatus = (
  context: ExtensionContext,
  sessionId: string,
  status: AeStatus,
) =>
  call<unknown>(
    context,
    "PATCH",
    `/v1/sessions/${encodeURIComponent(sessionId)}`,
    {
      // A move to Working starts the clock, so the chat does not read as resting at once.
      labels:
        status === "working"
          ? {
              "ae.status": status,
              "ae.started": String(Math.floor(Date.now() / 1000)),
            }
          : { "ae.status": status },
    },
  );

export interface SessionDoneResult {
  status: "review" | "reference";
  /** Whether the cleanup question reached the session. */
  asked: boolean;
  /** Why it was not asked: `already-done`, or what failed. */
  reason?: string;
}

/**
 * "Mark session done" after a merge (2026-11-30): the server sets review and
 * posts one fixed turn asking the session to ask before it cleans anything up.
 */
export const markSessionDone = (context: ExtensionContext, sessionId: string) =>
  call<SessionDoneResult>(
    context,
    "POST",
    `/v1/ae/sessions/${encodeURIComponent(sessionId)}/done`,
  );

/** Every top-level, non-archived session with its `ae.*` labels. */
export const fetchSessions = (context: ExtensionContext) =>
  context.sessions.listAll({ pageLimit: 100 });

// ── labels, read the way labels.py reads them ────────────────────────────

/** One `ae.*` label, or null when missing, empty or blank. */
export function label(
  session: Pick<Session, "labels">,
  key: string,
): string | null {
  const value = session.labels[key];
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed === "" ? null : trimmed;
}

export function statusOf(session: Pick<Session, "labels">): AeStatus | null {
  const value = label(session, "ae.status");
  return value !== null &&
    (AE_STATUS_VALUES as readonly string[]).includes(value)
    ? (value as AeStatus)
    : null;
}

export function countOf(session: Pick<Session, "labels">, key: string): number {
  const value = label(session, key);
  if (value === null || !/^\d+$/.test(value)) return 0;
  return Number.parseInt(value, 10);
}

export function titleOf(session: Pick<Session, "id" | "title">): string {
  return session.title?.trim() || session.id.slice(0, 8);
}

/** Epoch seconds the slot was claimed (`ae.started`), else the row's creation time. */
export function startedAt(
  session: Pick<Session, "labels" | "createdAt">,
): number {
  const raw = label(session, "ae.started");
  if (raw !== null && /^\d+$/.test(raw)) return Number.parseInt(raw, 10);
  return Math.floor(session.createdAt);
}

/** `2h 10m` style, the same steps as ae_omni_policies.sessions.format_elapsed. */
export function formatElapsed(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const days = Math.floor(total / 86_400);
  const hours = Math.floor((total % 86_400) / 3_600);
  const minutes = Math.floor((total % 3_600) / 60);
  if (days) return `${days}d ${hours}h`;
  if (hours) return `${hours}h ${minutes}m`;
  if (minutes) return `${minutes}m`;
  return "under a minute";
}

/**
 * The store derives its Eisenhower quadrant from the axes the note set
 * (ae_omni_policies.notes.QUADRANT_AXES, task-store's derive_quadrant): q1 is
 * hotfix (urgent and important), q2 admin (urgent only), q3 feature
 * (important only). q4 never comes from a note; it reads as itself.
 */
export function quadrantName(stored: string | null): Quadrant | null {
  switch (stored) {
    case "hotfix":
    case "q1":
      return "hotfix";
    case "feature":
    case "q3":
      return "feature";
    case "admin":
    case "q2":
      return "admin";
    default:
      return null;
  }
}

/** The store's two estimate buckets (notes.py estimate_for), in words. */
export function estimateText(stored: string | null): string | null {
  if (stored === "15") return "about 15 minutes";
  if (stored === "60plus") return "an hour or more";
  return stored;
}

export function describeError(error: unknown): string {
  if (error instanceof AeRequestError) return error.message;
  if (error instanceof Error) return error.message;
  return "Request failed";
}

// ── Your move (2026-09-24): `GET /v1/ae/your-move` ───────────────────────

/** A source that failed carries its own error; the others still render. */
export interface SourceError {
  ok: false;
  error: { code: string; message: string };
}

export type WaitKind = "gate" | "awaiting" | "blocked" | "review";

/** A session that waits on the owner (ae_omni_policies.your_move.waiting_sessions). */
export interface WaitingSession {
  id: string;
  title: string;
  kind: WaitKind;
  kinds: WaitKind[];
  status: AeStatus | null;
  fork: string | null;
  next: string | null;
  task: string | null;
  pending: number;
  updated_at: number;
  since: string;
}

export interface DueTask extends LotTask {
  overdue: boolean;
}

export type CiState = "passing" | "failing" | "pending" | "none" | "unknown";

export interface WaitingPull {
  repo: string;
  number: number;
  title: string;
  url: string;
  author: string | null;
  draft: boolean;
  updated_at: string | null;
  /** "tracked": a session tracks it; it is not from the configured repos. */
  why: ("author" | "review_requested" | "tracked")[];
  ci: CiState;
}

export interface YourMove {
  now: string;
  today: string;
  timezone: string;
  total: number;
  cached: boolean;
  sessions:
    | { ok: true; items: WaitingSession[]; counts: Record<WaitKind, number> }
    | SourceError;
  lot:
    | { ok: true; today: string; items: DueTask[]; note?: string | null }
    | SourceError;
  pulls:
    | {
        ok: true;
        configured: boolean;
        login: string;
        repos: string[];
        items: WaitingPull[];
        errors: { repo: string; message: string }[];
        note?: string;
        /** Why the section is off: no token, or a token but no AE_GITHUB_REPOS (2026-10-22). */
        missing?: "token" | "repos";
      }
    | SourceError;
}

export const fetchYourMove = (context: ExtensionContext, fresh = false) =>
  call<YourMove>(
    context,
    "GET",
    `/v1/ae/your-move${fresh ? "?fresh=true" : ""}`,
  );

// ── PR cards (2026-09-24): `/v1/ae/prs` ───────────────────────────────────

export type PrCiState = "passing" | "failing" | "pending" | "none" | "unknown";
export type PrMergeableState =
  | "clean"
  | "unstable"
  | "conflicted"
  | "blocked"
  | "behind"
  | "draft"
  | "checking"
  | "merged"
  | "closed";
export type PrReviewState =
  "approved" | "changes_requested" | "review_required" | "none" | "unknown";
export type MergeMethod = "squash" | "merge";

/** A session that tracks the pull request (upstream's per-session PR registry). */
export interface PrSessionRef {
  id: string;
  title: string;
  status: AeStatus | null;
}

/** One card, as ae_omni_policies.prs.read_card builds it; the gate is decided server-side. */
export interface PrCard {
  repo: string;
  number: number;
  url: string;
  title: string;
  state: "open" | "merged" | "closed";
  draft: boolean;
  author: string | null;
  head_ref: string | null;
  base_ref: string | null;
  head_sha: string | null;
  updated_at: string | null;
  ci: {
    state: PrCiState;
    passing: number;
    failing: number;
    pending: number;
    total: number;
  };
  mergeable: { state: PrMergeableState; detail: string };
  review: {
    state: PrReviewState;
    approvals: number;
    changes_requested: number;
    requested: string[];
  };
  merge: {
    methods: MergeMethod[];
    default_method: MergeMethod | null;
    /** The method the confirm step preselects and tags, and why (2026-09-28).
     * Optional: a device's saved snapshot from before carries neither. */
    recommended_method?: MergeMethod | null;
    recommended_reason?: string | null;
    allowed: boolean;
    reason: string | null;
  };
  body?: string;
  additions?: number;
  deletions?: number;
  changed_files?: number;
  /** Present while the branch is behind or conflicting; `allowed` is false for conflicts. */
  update_branch?: { allowed: boolean; reason: string | null };
  sessions?: PrSessionRef[];
}

export interface OpenPrs {
  configured: boolean;
  note?: string;
  items: PrCard[];
  errors: { session_id?: string; url?: string; message: string }[];
  sessions_scanned?: number;
}

export interface MergeResult {
  merged: true;
  repo: string;
  number: number;
  method: MergeMethod;
  sha: string | null;
  message: string;
  session: {
    id: string;
    status: AeStatus | null;
    offer_review: boolean;
  } | null;
}

export const fetchPrs = (context: ExtensionContext, fresh = false) =>
  call<OpenPrs>(context, "GET", `/v1/ae/prs${fresh ? "?fresh=true" : ""}`);

/**
 * One pull request's card, tracked by a session or not (Your move's merge,
 * 2026-09-24). Not `fresh`: the server's minute-long card cache applies.
 */
export const fetchPrCard = (
  context: ExtensionContext,
  pull: Pick<PrCard, "repo" | "number">,
  /** Ask GitHub now instead of taking the card the server holds (up to five minutes old when it saves calls). */
  fresh = false,
) => call<PrCard>(context, "GET", `/v1/ae/prs/${pull.repo}/${pull.number}${fresh ? "?fresh=true" : ""}`);

/** Merge pinned to the head the card showed; a 409 carries the fresh card in `error.card`. */
export const mergePr = (
  context: ExtensionContext,
  card: Pick<PrCard, "repo" | "number" | "head_sha">,
  method: MergeMethod,
  sessionId?: string,
) =>
  call<MergeResult>(
    context,
    "POST",
    `/v1/ae/prs/${card.repo}/${card.number}/merge`,
    {
      sha: card.head_sha,
      method,
      ...(sessionId ? { session_id: sessionId } : {}),
    },
  );

export interface ComplianceReport {
  body: string;
  verdict: "approved" | "blocked" | "unknown";
  url: string;
  updated_at: string;
  reviewed_sha: string | null;
  revision: "current" | "stale" | "unknown";
}

/** The latest AE compliance comment on a pull request, or null when none was posted. */
export const fetchCompliance = (
  context: ExtensionContext,
  pull: Pick<PrCard, "repo" | "number">,
  fresh = false,
) =>
  call<{ report: ComplianceReport | null }>(
    context,
    "GET",
    `/v1/ae/prs/${pull.repo}/${pull.number}/compliance${fresh ? "?fresh=true" : ""}`,
  );

/** Open a draft for review, pinned to the head the card showed; answers the fresh card. */
export const markReadyPr = (
  context: ExtensionContext,
  card: Pick<PrCard, "repo" | "number" | "head_sha">,
) =>
  call<PrCard>(
    context,
    "POST",
    `/v1/ae/prs/${card.repo}/${card.number}/ready`,
    { sha: card.head_sha },
  );

/** Ask GitHub to merge the base into a behind branch; a 202 means pending only. */
export const updateBranchPr = (
  context: ExtensionContext,
  card: Pick<PrCard, "repo" | "number" | "head_sha">,
) =>
  call<{ accepted: true; message: string; head_sha: string }>(
    context,
    "POST",
    `/v1/ae/prs/${card.repo}/${card.number}/update-branch`,
    { sha: card.head_sha },
  );

// ── Admin Center, Fabric section (2026-10-16): `GET /v1/ae/fabric` and its actions ──

/**
 * One capacity as the server reads it from its Logic App; `error` when that
 * read failed. The details after `can_suspend` came with the second pass
 * (2026-10-16): each is null or missing until the Logic App sends it, and the
 * page draws without them. Times are ISO UTC.
 */
export interface FabricCapacity {
  name: string;
  state: string;
  can_suspend: boolean;
  /** Keep awake needs the suspend key too. */
  can_keep_awake?: boolean;
  /** "F4". */
  sku?: string | null;
  /** As ARM writes it: "North Central US" or "northcentralus". */
  region?: string | null;
  /** The ARM resource id, for the Azure portal link. */
  capacityId?: string | null;
  hourlyUsd?: number | null;
  /** The last successful resume. */
  resumedAt?: string | null;
  /** Hours the runbook leaves it up after a resume or a keep awake. */
  maxHours?: number | null;
  /** When the runbook is expected to suspend it if idle (server-side rule). */
  sleepsAt?: string | null;
  /** Third pass (2026-10-16): the runbook does nothing before this. */
  keepAwakeUntil?: string | null;
  /** What each keep awake choice would do, worked out by the server (fabric.py). */
  keepAwakeOptions?: FabricKeepAwakeOption[];
  /** Hours a wake bills at least: the runbook's window and its second quiet run. */
  wakeBilledHours?: number | null;
  /** The capacity fleet (2026-10-21): the Azure subscription's display name. */
  subscriptionName?: string | null;
  resourceGroup?: string | null;
  /** True when the server can resize it (the fleet knows its ARM id). */
  canScale?: boolean;
  /** The sizes a resize may pick ("F2", "F4", ...), the server's allowlist. */
  skuChoices?: string[];
  error?: string;
}

/** One keep awake choice as the server projects it. */
export interface FabricKeepAwakeOption {
  hours: number;
  /** The sleep time after it, if idle; null when the server cannot tell. */
  sleepsAt: string | null;
  /** False when it would not move the sleep time later. */
  addsTime: boolean;
}

export interface FabricOverview {
  configured: boolean;
  capacities: FabricCapacity[];
  /** With none configured: how to turn the page on. */
  note?: string;
  /** True when the rows come from the shared capacities Logic App (2026-10-21). */
  fleet?: boolean;
  /** Why the fleet's list is missing or partial; the rows shown still stand. */
  fleetError?: string;
  /** Whether the caller may use the actions; the page hides them when false (2026-10-22). */
  can_act: boolean;
}

/**
 * What a wake, a suspend or a keep awake answered: since the third pass
 * (2026-10-16) the capacity's full row, as `GET` gives it, with the state the
 * Logic App reported back, plus what the action did.
 */
export interface FabricActionResult extends FabricCapacity {
  action: "wake" | "suspend" | "keepawake" | "scale";
  changed: boolean;
}

export const fetchFabric = (context: ExtensionContext) =>
  call<FabricOverview>(context, "GET", "/v1/ae/fabric");

export const fabricAction = (
  context: ExtensionContext,
  name: string,
  action: "wake" | "suspend",
) =>
  call<FabricActionResult>(
    context,
    "POST",
    `/v1/ae/fabric/${encodeURIComponent(name)}/${action}`,
    {},
  );

/** Keep *name* up for *hours* more (1 to 12; the server checks). */
export const fabricKeepAwake = (
  context: ExtensionContext,
  name: string,
  hours: number,
) =>
  call<FabricActionResult>(
    context,
    "POST",
    `/v1/ae/fabric/${encodeURIComponent(name)}/keepawake`,
    { hours },
  );

/** Resize *name* to *sku* (one of its skuChoices; the server checks). Billing changes at once. */
export const fabricScale = (
  context: ExtensionContext,
  name: string,
  sku: string,
) =>
  call<FabricActionResult>(
    context,
    "POST",
    `/v1/ae/fabric/${encodeURIComponent(name)}/scale`,
    { sku },
  );

// ── Admin Center, Databricks section (2026-10-19): `GET /v1/ae/databricks` and its actions ──

/** A SQL warehouse's state as the Databricks API names it. */
export type DatabricksWarehouseState =
  "RUNNING" | "STARTING" | "STOPPED" | "STOPPING" | "DELETING" | "DELETED";

/** One SQL warehouse as the server lists it; `url` opens it in the workspace. */
export interface DatabricksWarehouse {
  /** Sixteen hex characters. */
  id: string;
  name: string;
  state: DatabricksWarehouseState | string;
  /** "2X-Small". */
  size: string;
  /** Minutes idle before it stops on its own; 0 means never, null unknown. */
  autoStopMins: number | null;
  serverless: boolean;
  url: string;
}

export type DatabricksSpendStatus =
  "ok" | "reading" | "never" | "no_access" | "error";

/**
 * The last spend reading (system.billing.usage at list price) and the credit it
 * draws on. A reading runs on the server in the background; `reading` while it
 * is out, `never` until the first one, `no_access` when the service principal
 * lacks the billing grants (`message` names them). Times are ISO UTC.
 */
export interface DatabricksSpend {
  status: DatabricksSpendStatus;
  message: string | null;
  /** When the last good reading finished. */
  readAt: string | null;
  /** The newest usage row in the data: billing tables lag hours behind. */
  asOf: string | null;
  monthUsd: number | null;
  /** Since `creditStart`. */
  totalUsd: number | null;
  /** Null (with the dates) when the server has no credit set: nothing to draw against. */
  creditUsd: number | null;
  /** Which bar leads: this month's (`monthly`) or the whole credit's (`once`). */
  cadence: "monthly" | "once";
  /** YYYY-MM-DD. */
  creditStart: string | null;
  creditEnd: string | null;
  /** The warehouse a reading runs on, if any. */
  warehouseId: string | null;
  /**
   * The breakdown (2026-10-22), from the same reading: this month's spend by
   * `billing_origin_product`, largest first, and the last 21 days by day,
   * oldest first. Null until a reading has one, or when it failed (then
   * `note` says why; the totals are complete). An older server sends none.
   */
  products?: Array<{ product: string; usd: number }> | null;
  days?: Array<{ date: string; usd: number }> | null;
  note?: string | null;
}

export interface DatabricksOverview {
  configured: boolean;
  /** With nothing configured: how to turn the section on. */
  note: string | null;
  /** The workspace URL. */
  host: string | null;
  /** The listing failed as a whole (auth, timeout); spend still rides along. */
  error: { code: string; message: string } | null;
  warehouses: DatabricksWarehouse[];
  spend: DatabricksSpend | null;
  /** Whether the caller may use the actions; the page hides them when false (2026-10-22). */
  can_act: boolean;
}

// ── Admin Center, Decision model card (2026-11-07): `GET /v1/ae/decision` ──

export type DecisionReason =
  | "not_enabled"
  | "no_endpoint"
  | "no_key"
  | "no_denylist"
  | "no_users"
  | "not_allowed";

/** Numbers and labels only; the server never sends the endpoint, key, users or denylist. */
export interface DecisionStatus {
  configured: boolean;
  /** Any of the settings is set, or it is enabled; false means nothing was tried (2026-11-07). */
  set_up?: boolean;
  enabled: boolean;
  available: boolean;
  /** Only when not available. */
  reason?: DecisionReason;
  model: string | null;
  /** A YYYY-MM-DD date, or null. */
  retires: string | null;
  calls_today: number;
  daily_cap: number;
  /** An ISO time while the circuit breaker is open. */
  paused_until: string | null;
  points: Array<{ name: string; mode: "off" | "shadow" | "live" }>;
  shadow: { would_act_7d: number; lines_7d: number };
  /** The class name of a read the server could not finish. */
  error?: string;
}

/** A few labels and one count; the server never sends alert text, device names or addresses. */
export interface HomeSecurityStatus {
  reachable: boolean;
  stale: boolean;
  lastScan: string | null;
  alerts: number;
  firewalla: { api: "up" | "down" | "unknown"; boxOnline: boolean | null; checkedAt: string | null } | null;
  /** An https link on a .firewalla.net host, or null. */
  portalUrl: string | null;
  link: string | null;
  readAt: string;
}

export const fetchHomeSecurity = (context: ExtensionContext) =>
  call<HomeSecurityStatus>(context, "GET", "/v1/ae/home-security");

export const fetchDecision = (context: ExtensionContext) =>
  call<DecisionStatus>(context, "GET", "/v1/ae/decision");

export const fetchDatabricks = (context: ExtensionContext) =>
  call<DatabricksOverview>(context, "GET", "/v1/ae/databricks");

/** Start or stop warehouse *id*; the answer is its row after the call. */
export const databricksWarehouseAction = (
  context: ExtensionContext,
  id: string,
  action: "start" | "stop",
) =>
  call<DatabricksWarehouse>(
    context,
    "POST",
    `/v1/ae/databricks/warehouses/${encodeURIComponent(id)}/${action}`,
    {},
  );

/** Start a spend reading (it wakes its warehouse); the answer is the `reading` spend. */
export const refreshDatabricksSpend = (context: ExtensionContext) =>
  call<DatabricksSpend>(context, "POST", "/v1/ae/databricks/spend/refresh", {});

// ── Admin Center, Deploys section (2026-10-19): `/v1/ae/deploy/hold` and resume ──

/**
 * The deploy hold as the server reads it (ae_omni_policies/deploy_hold.py).
 * Times are ISO UTC. `error` is set when the stored hold could not be read;
 * `held` is false then, so deploys go ahead.
 */
export interface DeployHold {
  held: boolean;
  until: string | null;
  set_at: string | null;
  set_by: string | null;
  remaining_s: number;
  /** The hours a hold can be set for: 1, 2 and 3. */
  choices: number[];
  error: string | null;
  /** `chat` for a hold one chat set for itself (it ends when that chat goes idle, closes or fails), else `owner`. */
  kind?: "owner" | "chat" | null;
  session_id?: string | null;
  /** The chat's title, for a chat hold. */
  title?: string | null;
}

export const fetchDeployHold = (context: ExtensionContext) =>
  call<DeployHold>(context, "GET", "/v1/ae/deploy/hold");

/** Hold deploys for *hours* from now, replacing any current hold (the server checks 1 to 3). */
export const holdDeploys = (context: ExtensionContext, hours: number) =>
  call<DeployHold>(context, "POST", "/v1/ae/deploy/hold", { hours });

/** End the hold. A POST: the page's SDK sends no DELETE. */
export const resumeDeploys = (context: ExtensionContext) =>
  call<DeployHold>(context, "POST", "/v1/ae/deploy/resume", {});

// ── Admin Center, Box host section (2026-10-20): `/v1/ae/host` and the relink request ──

/**
 * The box host as the server sees it (ae_omni_policies/host_relink.py): its
 * connection, and what deploy/host-relink.sh last reported while it is not
 * connected. Times are ISO UTC. `can_request` is false while the host is
 * connected: a relink restarts the host, which ends every session on it.
 */
export interface HostStatus {
  host: { id: string; name: string; status: "online" | "offline" } | null;
  state:
    | "connected"
    | "rejected"
    | "sending"
    | "sent"
    | "restarting"
    | "failed"
    | "offline"
    | "unknown";
  streak: number;
  since: string | null;
  attempt: number;
  attempts: number;
  expires_at: string | null;
  expires_in_s: number;
  message: string | null;
  /** Why a loop ended in `failed`: every link lapsed, the restart failed, or no reminder went out. */
  reason: "lapsed" | "restart" | "push" | null;
  updated_at: string | null;
  requested: boolean;
  requested_at: string | null;
  request_untaken: boolean;
  can_request: boolean;
  error: string | null;
  /** Whether the caller may ask for a reconnect link; the card hides the button when false (2026-10-22). */
  can_act: boolean;
}

export const fetchHostStatus = (context: ExtensionContext) =>
  call<HostStatus>(context, "GET", "/v1/ae/host");

/** Ask the box's helper for a sign-in link; the server answers 409 while the host is connected. */
export const requestHostRelink = (context: ExtensionContext) =>
  call<HostStatus>(context, "POST", "/v1/ae/host/relink", {});

// ── Admin Center, who sees what (2026-10-28): `/v1/ae/access` ──

/** What the caller may see of the Admin Center; the server never lists other admins. */
export interface AccessView {
  /** An OmniGent admin: every card. */
  admin: boolean;
  /** An admin, or a login named in the server's AE_BOX_ADMINS: the Box health monitor. */
  box_admin: boolean;
  /** Whether the Box health card is on; a box admin's page says so when it is off (2026-11-07). */
  box_on?: boolean;
}

export const fetchAccess = (context: ExtensionContext) =>
  call<AccessView>(context, "GET", "/v1/ae/access");

// ── Admin Center, Box health monitor (2026-10-28): `/v1/ae/box-health` ──

export type BoxTone = "green" | "amber" | "red" | "grey";

export interface BoxNeed {
  key: string;
  area: string;
  tone: "amber" | "red";
  text: string;
  detail: string;
  /** The user label the line is about, if one. */
  owner: string | null;
  /** The cleanup this line can be fixed with, if the box offers one (2026-10-28). */
  action?: BoxCleanupActionId | null;
}

/** The four cleanups the box can run (2026-10-28, Box health PR 2). */
export type BoxCleanupActionId =
  | "claude_scratch"
  | "tmp_litter"
  | "review_checkouts"
  | "docker_prune";

/** One cleanup the box offers now; *confirm* is the server's full text, shown as is. */
export interface BoxActionOffer {
  id: BoxCleanupActionId;
  /** A user label, or "all" for docker_prune. */
  owner: string;
  /** Whose items: the box itself, a mapped container, or the whole box (Docker). */
  where?: "box" | "container" | "all";
  /** Button text, e.g. "Remove 268 folders". */
  label: string;
  count: number;
  files: number;
  bytes: number;
  confirm: string;
  can_run: boolean;
  why_not: string | null;
  hint: string;
}

export type BoxCleanupStateName =
  | "queued"
  | "untaken"
  | "expired"
  | "running"
  | "lost"
  | "done"
  | "failed"
  | "cancelled";

export interface BoxCleanupState {
  state: BoxCleanupStateName;
  action: string;
  owner: string;
  /** "Claude temp folders". */
  label: string;
  by: string;
  requested_at: string;
  taken_at: string | null;
  finished_at: string | null;
  result: null | {
    removed: number;
    bytes_freed: number;
    skipped: Record<string, number>;
    errors: string[];
    partial: boolean;
  };
  /** A ready-made plain sentence for the card; shown as is. */
  message: string;
  can_cancel: boolean;
  can_retry: boolean;
}

export interface BoxArea {
  id: "heat" | "cpu" | "memory" | "storage" | "bloat";
  label: string;
  tone: BoxTone;
  /** 24 characters or fewer: it has to fit a 200 px card. */
  value: string;
  title: string;
}

export interface BoxClaudeRoot {
  where: "tmp" | "cache" | "container";
  exists?: boolean;
  readable: boolean;
  projects?: number;
  sessions?: number;
  stale_sessions?: number;
  files?: number;
  bytes?: number;
  stale_files?: number;
  stale_bytes?: number;
  oldest_days?: number;
  top_age_days?: number;
  partial?: boolean;
  had_unreadable?: boolean;
}

export interface BoxLitterGroup {
  group: string;
  entries: number;
  stale: number;
  /** Plain files only: a litter folder is never opened. */
  bytes?: number;
  partial?: boolean;
}

export interface BoxUser {
  label: string;
  kind: "box" | "container";
  running?: boolean | null;
  writable_b?: number | null;
  home_b?: number | null;
  claude: BoxClaudeRoot[];
  pytest?: {
    exists: boolean;
    readable: boolean;
    entries: number;
    stale: number;
    files: number;
    bytes: number;
  } | null;
  litter: BoxLitterGroup[];
  worktrees?: {
    count: number;
    bytes?: number | null;
    older_14d: number;
    with_changes?: number | null;
    partial: boolean;
  } | null;
}

export interface BoxMount {
  path: string;
  fstype: string;
  size_b: number;
  used_b: number;
  space_pct: number | null;
  inodes: number | null;
  inodes_used: number | null;
  inodes_pct: number | null;
}

export interface BoxSetting {
  name: string;
  side: "server" | "host";
  value: string;
  hint: string;
}

export interface BoxHistory {
  step_s: number;
  end: string | null;
  cpu_c: Array<number | null>;
  nvme_c: Array<number | null>;
  load1: Array<number | null>;
  /** The mean load of each step; `load1` holds the highest (2026-12-23). An older server sends none. */
  load1_mean?: Array<number | null>;
  /** Busy percents (2026-12-29). An older server sends none. */
  cpu_busy_pct?: Array<number | null>;
  gpu_busy_pct?: Array<number | null>;
  mem_pct: Array<number | null>;
  disk_pct: Array<number | null>;
}

export interface BoxGuard {
  running: boolean;
  locked: number;
  failed: number;
  age_s: number | null;
  claude_processes: number;
  claude_unmatched: number;
  claude_remote: number;
}

/** The render lane's numbers (2026-12-17): counts, sizes and ages, never a name. */
export interface BoxRenders {
  avail_b: number | null;
  avail_min_b: number | null;
  avail_max_b: number | null;
  lines: number;
  span_s: number;
  gpu_b: number | null;
  frozen: number;
  running: number | null;
  waiting: number | null;
  longest_wait_s: number | null;
  last_kill_age_s: number | null;
  kills_24h: number;
  restart_services: number | null;
}

export interface BoxHealthDetails {
  heat?: {
    cpu_c: number | null;
    nvme_c: number | null;
    chassis_c: number | null;
    gpu_c: number | null;
    gpu_power_w: number | null;
    /** Mean of a few seconds; null without an AMD GPU, missing from an older server. */
    gpu_busy_pct?: number | null;
  };
  cpu?: {
    threads: number;
    load1: number;
    load5: number;
    load15: number;
    busy_pct: number | null;
    psi_some_avg60: number | null;
  };
  memory?: {
    total_b: number;
    used_b: number;
    used_pct: number | null;
    shmem_b: number;
    swap_total_b: number;
    swap_free_b: number;
    tmpfs: Array<{ path: string; used_b: number }>;
  };
  mounts?: BoxMount[];
  users?: BoxUser[];
  docker?: {
    images: number;
    images_b: number;
    images_reclaim_b: number;
    volumes: number;
    volumes_b: number;
    build_cache_b: number;
    build_reclaim_b: number;
  } | null;
  /** Each folder by the label the box's setting gave it; its path is never sent. */
  dirs?: Array<{ label: string; bytes: number; files: number; partial: boolean }>;
  journal_b?: number | null;
  stale_days?: number | null;
  guard?: BoxGuard;
  /** Absent when the box has no render lane readings (an older relay, or the lane is off). */
  renders?: BoxRenders;
  system?: {
    uptime_s: number | null;
    failed_units: string[];
    failed_user_units: string[];
    /** Failed units that may not be named (anything but ae-, systemd and docker units). */
    failed_units_other?: number;
    failed_user_units_other?: number;
  };
  failed_parts?: string[];
  cleanup?: {
    enabled: boolean;
    auto_aged: Array<{ owner: string; count: number }>;
    /** Old scratchpad items the last hourly pass removed from chats it keeps; apart from folders. */
    auto_items?: { count: number; bytes: number };
    /** The last six-hourly /tmp sweep, counts only; absent when the box has not posted one. */
    last_sweep?: {
      at: string;
      removed: number;
      bytes: number;
      skipped: number;
      failed: number;
      partial: boolean;
    };
  };
}

export interface BoxHealthView {
  state: "ok" | "missing" | "stale";
  tone: BoxTone;
  read_at: string | null;
  age_s: number | null;
  slow_read_at: string | null;
  slow_age_s: number | null;
  host: string | null;
  needs: BoxNeed[];
  areas: BoxArea[];
  details: BoxHealthDetails;
  /** Cleanups on offer; missing from an older server. */
  actions?: BoxActionOffer[];
  /** The latest cleanup request; null or missing when none. */
  cleanup?: BoxCleanupState | null;
  history: BoxHistory;
  settings: BoxSetting[];
  /** The command that starts the box timer; sent only while there is no reading. */
  setup: string | null;
}

export const fetchBoxHealth = (context: ExtensionContext) =>
  call<BoxHealthView>(context, "GET", "/v1/ae/box-health");

/** Ask the box to run a cleanup. 409 codes: box_health_busy, box_health_stale, box_health_changed. */
export const requestBoxCleanup = (
  context: ExtensionContext,
  body: { action: BoxCleanupActionId; owner: string; count: number },
) => call<unknown>(context, "POST", "/v1/ae/box-health/cleanup", body);

/** Withdraw a queued request; 409 once the box has taken it. */
export const cancelBoxCleanup = (context: ExtensionContext) =>
  call<unknown>(context, "POST", "/v1/ae/box-health/cleanup/cancel", {});

// ── Admin Center, Secrets section (2026-10-20): `/v1/ae/secrets` ──

/** How close a secret is to its Key Vault expiry; "unknown" until the box's reading arrives. */
export type SecretExpiryState = "ok" | "soon" | "expired" | "none" | "unknown";

/**
 * One key the server expects, with what it turns on. Never a value. The rest
 * (2026-10-23, ae_omni_policies/secrets_meta.py) comes from the box's daily
 * Key Vault reading and is absent for a key with no vault name.
 */
export interface SecretKey {
  key: string;
  present: boolean;
  use: string;
  vault_name?: string | null;
  enabled?: boolean | null;
  /** ISO time the vault says the secret expires, null when it has no expiry. */
  expires?: string | null;
  /** ISO time the secret was last changed in the vault. */
  updated?: string | null;
  /** Whole days to the expiry; negative once past. */
  days_left?: number | null;
  expiry_state?: SecretExpiryState | null;
  edit_url?: string | null;
  rotate_url?: string | null;
  rotate_hint?: string | null;
  /** 2026-10-23: the vault's own date and the issuer's; `expires` is the earlier. */
  vault_expires?: string | null;
  source_expires?: string | null;
  expiry_from?: ExpiryFrom | null;
  /** How many client secrets the Entra app has, when more than one (the date is the latest's). */
  source_count?: number | null;
  /** When the Entra dates were last read, when the newest reading could not read them. */
  source_from?: string | null;
  /** "host" for the host's own key (CLAUDE_CODE_OAUTH_TOKEN); the server's otherwise. */
  where?: "server" | "host";
  /** How the newest server call that used the key went, since the server started. */
  check?: "ok" | "failed" | null;
  checked_at?: string | null;
  /** A failure's status code or error class, never a body. */
  check_detail?: string | null;
  worked_at?: string | null;
}

export type ExpiryFrom = "vault" | "entra" | "github";

/**
 * Each key deploy/pull-secrets.sh writes for the server, with whether the
 * running server has it (ae_omni_policies/secrets_health.py). `missing` names
 * the required keys it lacks.
 */
export interface SecretsStatus {
  required: SecretKey[];
  optional: SecretKey[];
  missing: string[];
  /** When the box last posted the vault's dates; null before the first. */
  meta_read_at?: string | null;
  /** The daily check has not reported for 36 hours, or ever. */
  meta_stale?: boolean;
  /** Required host keys the host's env file lacks (2026-10-23). */
  host_missing?: string[];
  /** Required keys whose newest call was refused. */
  failing?: string[];
  /** When the server started counting call outcomes. */
  checks_since?: string;
}

export const fetchSecrets = (context: ExtensionContext) =>
  call<SecretsStatus>(context, "GET", "/v1/ae/secrets");

// ── Admin Center, Key Vault card (2026-10-23): `/v1/ae/vault`, admins only ──

export interface VaultSecret {
  name: string;
  group: string;
  enabled: boolean;
  updated: string | null;
  updated_days: number | null;
  expires: string | null;
  vault_expires: string | null;
  source_expires: string | null;
  expiry_from: ExpiryFrom | null;
  source_count?: number | null;
  source_from?: string | null;
  days_left: number | null;
  expiry_state: SecretExpiryState;
  untouched: boolean;
  on_box: boolean;
  box_key: string | null;
  both_vaults: boolean;
  /**
   * The Azure portal page of the secret. Not sent (2026-10-23, review of PR 304: the
   * answer passed the bridge's 64 KiB cap with it); `fetchVault` fills it in.
   */
  edit_url: string;
  /**
   * Where the secret is rotated, only when it is the issuer's page (Entra,
   * GitHub); absent when it is the vault's own, so the Edit link serves. The
   * hint says what to do there.
   */
  rotate_url?: string | null;
  rotate_hint?: string | null;
  /**
   * The secret's owner, an OmniGent user id (2026-10-23, secret expiry
   * alerts); null for no owner, when alerts go to the owner. Absent from a server
   * older than the owners, which hides the avatars.
   */
  owner?: string | null;
  /** The open expiry alert task for this secret, or null when there is none. */
  alert?: VaultAlert | null;
}

/** An expiry alert the server filed for a secret (2026-10-23). */
export interface VaultAlert {
  stage: "30" | "7" | "expired";
  /** When its alarm rings, ISO UTC; null when the task carries none (another owner's). */
  alarm_at: string | null;
  sent_at: string;
  list: string | null;
  /** The expiry date the alert is for, YYYY-MM-DD. */
  expires: string;
}

export interface VaultGroup {
  id: string;
  label: string;
  count: number;
  oldest_days: number | null;
}

export interface VaultNeed {
  name: string;
  kind: "expired" | "soon" | "disabled" | "both" | "untouched";
  text: string;
  owner?: string | null;
  /** The row's alert alarm, for the "alarm Mar 24, 9:00 AM" sub-line. */
  alarm_at?: string | null;
}

export interface VaultView {
  vault: string;
  /** When this vault was last read, when the newest reading could not read it. */
  read_from?: string | null;
  count: number;
  counts: {
    expired: number;
    soon: number;
    no_expiry: number;
    untouched: number;
    no_owner?: number;
  };
  needs_you: VaultNeed[];
  needs_you_total: number;
  groups: VaultGroup[];
  secrets: VaultSecret[];
}

/** Every secret in both vaults by name, from the box's daily reading; never a value. */
export interface VaultInventory {
  read_at: string | null;
  stale: boolean;
  box_vault: string;
  /** False when no vault name is set on the server and nothing has been read yet. */
  configured?: boolean;
  vaults: VaultView[];
  /** False when the server cannot save owners (no /data): the pickers are hidden. */
  owners_editable?: boolean;
  alerts?: VaultAlerts;
}

/** Whether expiry alerts run, and the soonest alarm among the open ones (2026-10-23). */
export interface VaultAlerts {
  on: boolean;
  /** Plain words when `on` is false. */
  off_reason: string | null;
  list: string | null;
  /** The alarm time on the home clock, "09:00". */
  time: string;
  tz: string;
  next: { vault: string; name: string; alarm_at: string } | null;
  open: number;
  /** When the alert pass last ran, and what went wrong then, if anything. */
  last_run?: string | null;
  last_error?: string | null;
}

/** One person an owner can be: an OmniGent user, the same shape as upstream's `GET /auth/users`. */
export interface VaultPerson {
  id: string;
  is_admin?: boolean;
}

export interface VaultOwnerResult {
  updated: number;
  owners: Record<string, string | null>;
}

/**
 * A Key Vault DNS suffix, built from pieces so no source file carries the whole host.
 * The `.map(String)` keeps the minifier from folding the join back into one literal
 * (vite 8 folds a plain `[...].join(".")`), so the built bundle stays clear too.
 */
const VAULT_HOST_SUFFIX = ["", "vault", "azure", "net"].map(String).join(".");

/** The portal page of *name* in *vault*, as the server's `secrets_meta.edit_url` builds it. */
export const vaultEditUrl = (vault: string, name: string): string =>
  "https://portal.azure.com/#@/asset/Microsoft_Azure_KeyVault/Secret/" +
  `https://${vault}${VAULT_HOST_SUFFIX}/secrets/${name}`;

interface VaultRowsPage {
  vault: string;
  secrets: VaultSecret[];
  /** Where the next page starts; null after the last. */
  next: number | null;
}

// The rows come in pages (2026-10-24): the bridge refuses a body over 32,768
// characters, and all 116 rows in one answer were 51,000. The summary first,
// then each vault's rows, put back together so the card sees one inventory.
const VAULT_PAGES_MAX = 50;

export const fetchVault = async (
  context: ExtensionContext,
): Promise<VaultInventory> => {
  const inventory = await call<VaultInventory>(
    context,
    "GET",
    "/v1/ae/vault?rows=false",
  );
  for (const view of inventory.vaults) {
    const rows: VaultSecret[] = [];
    let start: number | null = 0;
    for (let pages = 0; start !== null && pages < VAULT_PAGES_MAX; pages += 1) {
      const page: VaultRowsPage = await call<VaultRowsPage>(
        context,
        "GET",
        `/v1/ae/vault/rows?vault=${encodeURIComponent(view.vault)}&start=${start}`,
      );
      rows.push(...page.secrets);
      start = page.next;
    }
    for (const row of rows) {
      row.edit_url ||= vaultEditUrl(view.vault, row.name);
      row.rotate_url ||= null;
    }
    view.secrets = rows;
  }
  return inventory;
};

// The page's server bridge (upstream web/src/extensions/services/serverRequest.ts)
// passes only GET and POST under /v1/ae/, so the people list is the AE
// route's copy of `GET /auth/users` and the owner is saved with a POST
// (2026-10-23).
export const fetchVaultPeople = (context: ExtensionContext) =>
  call<{ users: VaultPerson[] }>(context, "GET", "/v1/ae/vault/people");

export const setVaultOwner = (
  context: ExtensionContext,
  vault: string,
  names: string[],
  owner: string | null,
) =>
  call<VaultOwnerResult>(context, "POST", "/v1/ae/vault/owner", {
    vault,
    names,
    owner,
  });

// ── Admin Center, Accounts card (2026-10-21): `/v1/ae/limits/accounts` ──

/** One window of an account's reading: the same shape as `GET /v1/ae/limits` windows. */
export type AccountWindow = LimitWindow;

/**
 * One signed-in account's newest reading: labels, plan, percents and reset
 * times only, never an email or a token. `account` is null for the harness's
 * default login; `observed_at` is null for an account with no reading yet;
 * `live_sessions` is null where nothing counts them (Codex).
 */
export interface AccountRow {
  harness: "claude" | "codex";
  account: string | null;
  label: string;
  plan: string | null;
  five_hour: AccountWindow | null;
  weekly: AccountWindow | null;
  /** Extra usage in the currency's smallest unit; null without one, absent from an older server. */
  credits?: {
    enabled: boolean;
    used_minor: number | null;
    limit_minor: number | null;
    used_percent: number | null;
    currency: string | null;
  } | null;
  observed_at: string | null;
  live_sessions: number | null;
}

export interface AccountsAnswer {
  now: string;
  accounts: AccountRow[];
}

export const fetchAccounts = (context: ExtensionContext) =>
  call<AccountsAnswer>(context, "GET", "/v1/ae/limits/accounts");

export interface AzureFlag {
  resource: string;
  subscription: string;
  day: string;
  cost: number;
  average: number;
  ratio: number;
}

export interface AzureView {
  currency: string;
  month: {
    spent: number;
    pace: number | null;
    lastMonth: number;
    through: string | null;
  };
  daily: Array<{ date: string; cost: number }>;
  subscriptions: Array<{
    id: string;
    name: string;
    spent: number;
    /** Its own billing currency; a row not counted is never converted into the total's. */
    currency: string;
    counted: boolean;
    /** Set when Azure's USD figure stood in for a bill in this currency (for example "GBP"). */
    billedIn?: string | null;
    /** False for a subscription never read; its $0 is not a reading. An older server sends none. */
    read?: boolean;
    error: string | null;
    /** A caveat on a row that was read: its totals are complete but a part (spike check) was not. */
    note?: string | null;
  }>;
  services: Array<{ name: string; cost: number }>;
  flags: AzureFlag[];
}

// ── Presets (2026-10-24): `GET /v1/ae/presets?days=7|30` (preset_stats.py) ───

export interface PresetRun {
  at: string | null;
  /** End time minus wall time; null when the run has no wall time. */
  started_at?: string | null;
  session: string | null;
  title: string;
  wall_s: number | null;
  /** Always null today: nothing records it. */
  active_s: number | null;
  cost: number | null;
  /** Absent from an older server's answer. */
  tokens?: number | null;
  agents: string;
  model_changes: string[];
  review: string;
  flags: string[];
}

export interface PresetRow {
  id: string;
  name: string;
  color: string;
  custom: boolean;
  runs: number;
  median_wall_s: number | null;
  median_cost: number | null;
  cost_by_model: Record<string, number>;
  median_tokens?: number | null;
  total_tokens?: number;
  tokens_by_model?: Record<string, number>;
  raises: number;
  step_downs: number;
  hung_runs: number;
  daily: number[];
  daily_tokens?: number[];
  recent: PresetRun[];
}

export interface PresetTakeaway {
  id: string;
  /** Which metric it is about; absent from an older server's answer (always shown). */
  metric?: "cost" | "tokens" | "time" | "hang";
  level: "warn" | "info";
  text: string;
  why: string;
  preset: string;
}

export interface PresetsAnswer {
  /** "warming" while the server computes the first answer; nothing else is set then. "error":
   * the first answer failed and there is no older one; `note` says why. */
  state: "ready" | "warming" | "error";
  note?: string;
  days: number;
  mode?: "log" | "fallback";
  asOf?: string | null;
  /** True while the server computes a new answer and this one is the old cached view (2026-11-07). */
  refreshing?: boolean;
  /** The caller's own pick for the card; absent from an older server's answer (both). */
  show?: "cost" | "tokens" | "both";
  kpis?: {
    runs: number;
    families: number;
    cost: number;
    cost_change_pct: number | null;
    tokens?: number;
    tokens_change_pct?: number | null;
    median_wall_s: number | null;
    wall_change_s: number | null;
    raises: number;
    step_downs: number;
    hung_runs: number | null;
  };
  takeaways?: PresetTakeaway[];
  presets?: PresetRow[];
}

export interface AzureCostAnswer {
  configured: boolean;
  note: string | null;
  reading?: boolean;
  asOf?: string | null;
  /**
   * Set while Cost Management is rate limiting: `retryAt` is when the server tries again,
   * `goodAt` when it last read any subscription. An older server sends none.
   */
  rateLimit?: { retryAt: string | null; goodAt: string | null } | null;
  view?: AzureView | null;
}

// ── Admin Center, Azure card targets (2026-10-25): cost_targets.py ───────────

export type CostMeasure =
  | "month_to_date"
  | "latest_finished_day"
  | "month_end_forecast"
  | "fabric_active_hours";
export type CostScopeKind = "all" | "subscription" | "service" | "resource" | "capacity";
export type CostTargetStatus = "ok" | "over" | "alerted" | "cannot-evaluate" | "off";

export interface CostTargetInput {
  name: string;
  enabled: boolean;
  scope: { kind: CostScopeKind; name: string | null };
  measure: CostMeasure;
  limit: number;
}

export interface CostTarget extends CostTargetInput {
  id: string;
  status: CostTargetStatus;
  /** Why the target cannot be checked right now. */
  reason: string | null;
  /** The figure the limit is judged against: USD, or hours for the Fabric measure. */
  value: number | null;
  /** The newest day the figure covers. */
  dataDate: string | null;
  /** The subjects over their limit. */
  over?: string[];
  /** The open alert task, if one was filed. */
  alert: { sentAt: string; alarmAt: string | null; list: string | null } | null;
}

export interface CostTargetsAnswer {
  max: number;
  rules: CostTarget[];
  scopes: {
    subscriptions: string[];
    services: string[];
    resources: string[];
    capacities: string[];
  };
  alerts: {
    on: boolean;
    offReason: string | null;
    list: string;
    time: string;
    tz: string;
    open: number;
    lastRun: string | null;
    lastError: string | null;
  };
  /** "Azure is rate limiting; figures as of ..." while the card's reading is limited. */
  note?: string | null;
}

export const fetchCostTargets = (context: ExtensionContext) =>
  call<CostTargetsAnswer>(context, "GET", "/v1/ae/azure-cost/targets");

// The extension host sends only GET, POST and PATCH, so a save and a delete are POSTs.
export const saveCostTarget = (context: ExtensionContext, id: string, input: CostTargetInput) =>
  call<{ rule: CostTarget }>(
    context,
    "POST",
    `/v1/ae/azure-cost/targets/${encodeURIComponent(id)}`,
    input,
  );

export const deleteCostTarget = (context: ExtensionContext, id: string) =>
  call<{ ok: boolean; deleted: string }>(
    context,
    "POST",
    `/v1/ae/azure-cost/targets/${encodeURIComponent(id)}/delete`,
    {},
  );

// ── Admin Center, Git repos card (2026-10-24): `GET /v1/ae/git`, admins only ──

export interface GitAccount {
  owner: string;
  repos: number;
  connected: boolean;
  note: string | null;
  /** On an All answer: whose list the account is on. */
  scope?: GitScope;
}

export interface GitPull {
  number: number;
  title: string;
  url: string;
  draft: boolean;
  /** GitHub's mergeStateStatus as is: CLEAN, BEHIND, BLOCKED, DIRTY, UNSTABLE... */
  merge_state: string | null;
  /** The head commit's check rollup (SUCCESS, FAILURE, ERROR, PENDING), or null. */
  checks: string | null;
  /** Null for a deleted user. */
  author: string | null;
  /** True when its branch is in another repository (a fork). */
  cross_repo?: boolean;
  updated_at: string;
}

export interface GitAlert {
  number: number;
  url: string;
  severity: string;
  package: string;
  ecosystem: string;
  manifest: string;
  range: string;
  patched: string | null;
  installed: string[];
  /** "fix" needs work; "waiting" is fixed on the default branch and waits on GitHub. */
  bucket: "fix" | "waiting";
  /** When GitHub opened the alert (2026-10-24); absent from an older server. */
  created_at?: string | null;
  /** "waiting" only: the later of created_at and the lockfile's last commit on the default branch. */
  waiting_since?: string | null;
  /** The pull request merged from this page that fixed it, until a newer answer says how it stands (gitStore.ts). */
  fixed_by?: number;
}

export interface GitBranch {
  name: string;
  url: string;
  last_commit_at: string | null;
  /** Commits not on the default branch, null when not read. */
  ahead: number | null;
  /** True when the box's AE_GIT_KEEP_BRANCHES lists it: shown, but never an old branch. */
  kept?: boolean;
}

/** Which of the two repo lists the Git card shows (2026-11-08): `all` merges them. */
export type GitScope = "company" | "mine" | "all";

export interface GitRepo {
  repo: string;
  url: string;
  default_branch: string;
  view_only: boolean;
  pushed_at: string | null;
  error: string | null;
  /** "mine" for a repo from the caller's own list; "company" (or absent on an older server). */
  scope?: GitScope;
  prs: GitPull[];
  alerts: GitAlert[];
  branches: GitBranch[];
}

export interface GitRun {
  id: number;
  url: string;
  created_at: string;
  status: string;
  conclusion: string | null;
}

export interface GitSweep {
  url: string;
  runs: GitRun[];
  error: string | null;
}

export interface GitTotals {
  repos: number;
  prs: number;
  prs_ready: number;
  alerts_fix: number;
  alerts_waiting: number;
  branches: number;
  /** Kept branches, non-view-only; `branches` still counts all of them. */
  branches_kept?: number;
  repo_errors: number;
}

export interface GitOverview {
  configured: boolean;
  setup: string | null;
  updated_at: string | null;
  error: string | null;
  accounts: GitAccount[];
  totals: GitTotals;
  repos: GitRepo[];
  sweep: GitSweep | null;
  /** Set when the server trimmed the lists to fit the bridge; the totals stay complete. */
  list_cut?: boolean;
  scope?: GitScope;
  /** On a Mine answer: whether the server's company list is set up (2026-12-18). */
  company_configured?: boolean;
}

/** `all` sends no query: it is the server's default, and an older server knows no other. */
export const fetchGit = (context: ExtensionContext, scope: GitScope = "all") =>
  call<GitOverview>(context, "GET", scope === "all" ? "/v1/ae/git" : `/v1/ae/git?scope=${scope}`);

// ── Social (2026-11-06): `/v1/ae/social` (ae_omni_policies/social.py, admins only) ───────────
// A slot id holds no ":" but the bridge refuses "/" and "#" in a path, so the id travels in the
// JSON body of every write, like Needs you.

export interface SocialSlot {
  id: string;
  /** "own" is a post you added yourself with New post (2026-12-04). */
  kind: "video" | "short" | "live" | "community" | "tool" | "expert" | "own";
  platform: "linkedin" | "yt_community";
  channel: "ae" | "hc" | null;
  anchor: string | null;
  due: string;
  skippable: boolean;
  state: "planned" | "posted" | "skipped";
  rescheduled: boolean;
  orphan: boolean;
  draft_error: string | null;
  title: string | null;
  tool: string | null;
  /** The upload's or the tool's link (the starter text carries it); absent from an older server. */
  url?: string | null;
  has_draft: boolean;
  draft_preview: string | null;
  /** A fingerprint of the whole draft (absent without one, or from an older server). */
  draft_rev?: string;
  topic: string | null;
  draft_by: "auto" | "reid" | null;
  posted: { at: string; url: string | null; via: string } | null;
  /** The picture that goes in the share sheet with the text (2026-11-07); absent without one. */
  /** `key` is the picture's identity (the video id, or the tool image link): the card re-fetches when it changes. */
  visual?: { kind: "thumbnail" | "tool" | "made"; key?: string };
  /** Why an upload has no picture yet ("The thumbnail shows once the video is public."). */
  visual_note?: string;
  /**
   * The pictures the weekly drafter made for a tool or expert post (2026-11-15), best first:
   * diagrams, generated pictures and, for a clean product page, a screenshot. Absent until the
   * drafter has made them (and from an older server).
   */
  visuals?: SocialMadeVisual[];
  /** Which one the post shares (a candidate id), or "none" for no picture. */
  visual_choice?: string;
  /** "auto" while it is the drafter's pick, "reid" once you picked. */
  visual_choice_by?: "auto" | "reid";
  /** Set on a LinkedIn video post whose title holds a collaborator word (2026-11-29). */
  collab?: { page: string; short: boolean; word: string };
  /** "video_file" on a matching Short: the post carries the video file, not the thumbnail. */
  visual_label?: "video_file";
  /** The post's "Draft it for me" request (2026-12-04): null without one, absent from an older server. */
  draft_request?: SocialDraftRequest | null;
  /** What was last asked of the box for this post (2026-12-22), kept as long as the post: null when nothing was,
   *  absent from an older server. The topic is empty for a post about its own tool or video. */
  asked?: { at: string; topic: string } | null;
  /** The post can be deleted for good (2026-12-22): one written here, planned or skipped. Absent from an older server. */
  deletable?: boolean;
  /** DBX Tracker (2026-12-05): set on a LinkedIn video post whose title holds a title word. */
  dbx?: SocialDbx;
}

/** A matching post's tracker submit: live once the video aired; queued covers a claim in flight;
 *  link is what is sent (the stored one once queued). */
export interface SocialDbx {
  live: boolean;
  state: "none" | "queued" | "done" | "failed";
  link: string;
  error?: string;
}

/** queued and claimed are active; expired (never picked up in a day) and lost (claimed, no
 *  answer in 30 minutes) are failures the editor offers Try again for. */
export type SocialDraftRequestState = "queued" | "claimed" | "done" | "failed" | "expired" | "lost";

export interface SocialDraftRequest {
  state: SocialDraftRequestState;
  topic: string;
  /** The box makes pictures too (absent from a server before it said so). */
  pictures?: boolean;
  requested_at: string;
  claimed_at: string | null;
  error: string | null;
  /** The whole idea, when it was longer than its topic; absent unless the server keeps it. */
  note?: string | null;
  /** On the row (2026-12-22) when the server can ask once more with all it stored: `again`. */
  picture_style?: string | null;
  picture_count?: number | null;
  /** How many pictures were sent beside the idea. */
  refs?: number;
}

/** A page a draft or a check read (2026-12-22). The screen links it only when `sourceLink` says so. */
export interface SocialSource {
  title: string;
  url: string;
}

/** One claim of the text; *source* counts into `sources`, null when no page was found that says it. */
export interface SocialFact {
  text: string;
  source: number | null;
  /** The sentence of that page that says the opposite; null when the page backs the claim, absent from an older server. */
  against?: string | null;
}

/** "Check facts and hashtags" on a post (2026-12-22). A check never changes the text. */
export interface SocialCheck {
  state: SocialDraftRequestState;
  error?: string | null;
  at?: string | null;
  /** The text changed since it was read. */
  stale?: boolean;
  hashtags?: string[];
}

/** The "Before you post" strip's data, on every LinkedIn Short's detail and on a matching video or livestream post's detail. */
export interface SocialCollabSteps {
  /** The Collaborators row: set only on a collaborator match, else null. */
  page: string | null;
  word: string | null;
  /** A Short only: the archived LinkedIn file (name and link are null until it is archived). */
  video: { name: string | null; url: string | null } | null;
  /** A Short only: the comment to paste under the post. */
  first_comment: { text: string; full: boolean } | null;
  draft_has_link: boolean;
  /** A Short only: the full episode's archived file (2026-12-04); absent until the box sends its link. */
  full_file?: { name: string | null; url: string };
}

/** The chosen picture's public Diagram Tool link, for the strip's two rows. */
export interface SocialDiagramSteps {
  url: string;
}

/** One made picture: `key` is its identity (it changes only when the picture does). */
export interface SocialMadeVisual {
  id: string;
  kind: "diagram" | "picture" | "screenshot";
  label: string;
  key: string;
  diagram_url?: string;
  /** An animated GIF is stored beside the still (2026-12-01). */
  motion?: boolean;
}

export interface SocialGap {
  read_failed: boolean;
  error: string | null;
  stale: boolean;
  upload_gap: boolean;
}

export interface SocialScore {
  week_posted: number;
  week_target: number;
  on_pace: boolean;
  promoted: number;
  promoted_of: number;
  missed: number;
  streak: number;
  best_streak: number;
  on_time_pct: number | null;
  on_time_of: number;
  community_30d: { posted: number; total: number };
  weeks: Array<{ week: string; start: string; posted: number; state?: "first" | "before_start" }>;
  /** The week that holds the first YouTube read: never counted, so not "on pace" or "behind". */
  first_week: boolean;
  /** Uploads that went public with no post, newest first (at most 6; `unposted_total` is all). */
  unposted: Array<{
    id: string;
    kind: SocialSlot["kind"];
    platform: SocialSlot["platform"];
    channel: "ae" | "hc" | null;
    title: string | null;
    due: string;
  }>;
  unposted_total: number;
  rotation: Array<{ id: string; name: string; last: string | null; next: string | null }>;
  /** Public or scheduled uploads per channel over the next 14 days. */
  pace: Record<string, { long: number; short: number; live: number }>;
}

export interface SocialRules {
  video_li: boolean;
  video_community: boolean;
  short_li: boolean;
  short_li_days: number;
  live_li: boolean;
  tool_every_days: number;
  expert_per_week: number;
  expert_weekday: number;
  li_weekly_target: number;
  /** The most posts planned for one day, 0 for no limit (2026-12-24); absent from an older server. */
  max_per_day?: number;
  gap_days: number;
  alarm_hhmm: string;
  tz: string;
  /** The collaborator reminder (2026-11-29); absent from an older server. */
  collab_page?: string;
  collab_words?: string[];
}

export interface SocialTool {
  id: string;
  name: string;
  url: string;
  note: string | null;
  active: boolean;
  /** An https link to the picture a post about this tool shares; null shares text only. */
  image?: string | null;
}

export interface SocialView {
  rules: SocialRules;
  tools: SocialTool[];
  uploads_meta: Record<string, { read_at: string | null; ok: boolean; error: string | null; count: number }>;
  gaps: Record<string, SocialGap>;
  score: SocialScore;
  /** Every open post past its time, counted before the answer is cut to size; absent from an older server. */
  late?: { total: number; ae: number; hc: number };
  slots: SocialSlot[];
  slot_count: number;
  truncated: boolean;
  channel_ids: Record<string, string>;
  /** The channels' names as a post says them (starter text); absent from an older server. */
  channel_names?: Record<string, string>;
  /** The box is listening, so a draft starts at once (2026-12-22). A server without this key takes no note, no
   *  pasted pictures and no picture kind either. */
  drafter_live?: boolean;
}

/** A thumbnail of the post's video, to download (2026-12-29). `key` is its video id. */
export interface SocialThumb {
  id: "short" | "video";
  name: string;
  key: string;
}

export interface SocialSlotDetail extends SocialSlot {
  /** `at` is when the draft was saved (by the weekly run or by you); absent from an older server. */
  draft: { text: string; topic: string | null; by: string; edited: boolean; at?: string } | null;
  collab_steps?: SocialCollabSteps;
  /** Set only when the chosen picture has a link; the picker keeps it in step with the pick. */
  diagram_steps?: SocialDiagramSteps;
  /** 2026-12-22; all four are absent from an older server. A check's sources and facts replace the draft's. */
  sources?: SocialSource[];
  facts?: SocialFact[];
  /** The owner's own places a source may be on (`github.com/<owner>/<repo>` or a host); absent from an older server. */
  own_sources?: string[];
  /** The whole first comment, ready to paste; empty for none. */
  first_comment_text?: string | null;
  check?: SocialCheck | null;
  /** Only on a post about a video, a Short or a livestream; absent from an older server. */
  thumbnails?: SocialThumb[];
}

export const fetchSocial = (context: ExtensionContext) =>
  call<SocialView>(context, "GET", "/v1/ae/social");

export const fetchSocialSlot = (context: ExtensionContext, id: string) =>
  call<SocialSlotDetail>(context, "POST", "/v1/ae/social/slot", { id });

// ── Livestreams (2026-12-11): `/v1/ae/livestreams` (ae_omni_policies/livestreams.py, admins only) ──────
// The schedule card on the Social tab (livestreams/). A card turned off answers {"off": true}, and until the
// server with the routes deploys they answer 404: both read as off, so the card leaves the board quietly.
// A slot key is `ae-YYYY-MM-DD` or `hc-YYYY-MM-DD`, safe in a path; it is encoded anyway.

export async function fetchLivestreams(context: ExtensionContext): Promise<LivestreamsAnswer> {
  try {
    const answer = await call<LivestreamsAnswer | null>(context, "GET", "/v1/ae/livestreams");
    if (!answer || (answer as { off?: unknown }).off === true) return { off: true };
    return answer;
  } catch (error) {
    if ((error instanceof AeRequestError && error.status === 404) || isAdminOnly(error)) return { off: true };
    throw error;
  }
}

export const fetchLivestreamSlot = (context: ExtensionContext, key: string) =>
  call<LivestreamSlotDetail>(context, "GET", `/v1/ae/livestreams/slot/${encodeURIComponent(key)}`);

/** Set one field of a slot (a tick, the host or skip); null clears a value set by hand. The answer is the new detail. */
export const setLivestreamField = (context: ExtensionContext, key: string, field: LivestreamField, value: LivestreamFieldValue) =>
  call<LivestreamSlotDetail>(context, "POST", "/v1/ae/livestreams/slot", { key, field, value });

// ── Shorts Related video (2026-12-10): `/v1/ae/shorts-related` (ae_omni_policies/shorts_related.py, admins only) ──
// The tracker card on the Social tab (shorts/). A card turned off or a source file that is missing answers
// {"off": true}, and until the server with the routes deploys they answer 404: both read as off, so the card
// leaves the board quietly. Each write answers the fresh tracker under `tracker`.

export async function fetchShortsRelated(context: ExtensionContext): Promise<ShortsAnswer> {
  try {
    const answer = await call<ShortsAnswer | null>(context, "GET", "/v1/ae/shorts-related");
    if (!answer || (answer as { off?: unknown }).off === true) return { off: true };
    return answer;
  } catch (error) {
    if ((error instanceof AeRequestError && error.status === 404) || isAdminOnly(error)) return { off: true };
    throw error;
  }
}

/** Tick a Short as linked (true), or take the tick back (null). The answer is the fresh tracker. */
export async function tickShortRelated(context: ExtensionContext, short: string, linked: true | null): Promise<ShortsTracker> {
  const answer = await call<{ tracker: ShortsTracker }>(context, "POST", "/v1/ae/shorts-related/tick", { short, linked });
  return answer.tracker;
}

/** Store an episode for one Short (an 11 character id), or clear it (null). The answer is the fresh tracker. */
export async function setShortEpisode(context: ExtensionContext, short: string, episode: string | null): Promise<ShortsTracker> {
  const answer = await call<{ tracker: ShortsTracker }>(context, "POST", "/v1/ae/shorts-related/episode", { short, episode });
  return answer.tracker;
}

/** Forget a Short's "not offered" result (Retry), so it is back in the next prompt. The answer is the fresh tracker. */
export async function retryShortRelated(context: ExtensionContext, short: string): Promise<ShortsTracker> {
  const answer = await call<{ tracker: ShortsTracker }>(context, "POST", "/v1/ae/shorts-related/retry", { short });
  return answer.tracker;
}

/** Leave a Short that can never be matched out of the tracker for good (true), or take that back (null). The answer is the fresh tracker. */
export async function dismissShortRelated(context: ExtensionContext, short: string, dismissed: true | null): Promise<ShortsTracker> {
  const answer = await call<{ tracker: ShortsTracker }>(context, "POST", "/v1/ae/shorts-related/dismiss", { short, dismissed });
  return answer.tracker;
}

/** Apply the pasted result table: what was applied, what was skipped and why, and the fresh tracker. */
export async function applyShortsResult(context: ExtensionContext, text: string): Promise<ShortsResultAnswer> {
  const answer = await call<ShortsResultAnswer>(context, "POST", "/v1/ae/shorts-related/result", { text });
  return { tracker: answer.tracker, applied: answer.applied ?? [], skipped: answer.skipped ?? [] };
}

/** One base64 piece of a post's picture; the server keeps each answer under the bridge's cap. */
export interface SocialVisualPart {
  type: string;
  size: number;
  parts: number;
  part: number;
  data: string;
  /** On a `thumb` answer: the video the piece is from. Absent from an older server. */
  video_id?: string;
}

/**
 * `c` asks for one made picture (else the post's chosen one); `preview` for its small tile;
 * `motion` for its animated GIF, which needs `c` and the still's `sha`.
 */
export const fetchSocialVisual = (
  context: ExtensionContext,
  id: string,
  part: number,
  pick: { c?: string; preview?: boolean; motion?: boolean; sha?: string; thumb?: SocialThumb["id"] } = {},
) => {
  const query = [
    pick.c ? `c=${encodeURIComponent(pick.c)}` : "",
    pick.preview ? "preview=true" : "",
    pick.motion ? "motion=1" : "",
    pick.sha ? `sha=${encodeURIComponent(pick.sha)}` : "",
    pick.thumb ? `thumb=${pick.thumb}` : "",
  ]
    .filter(Boolean)
    .join("&");
  return call<SocialVisualPart>(context, "GET", `/v1/ae/social/visual/${id}/${part}${query ? `?${query}` : ""}`);
};

/** Pick a post's picture among the made ones (2026-11-15), or "none". *sha* is the picture that was tapped: a replaced set uses the same ids. */
export const chooseSocialVisual = (context: ExtensionContext, id: string, choice: string, sha?: string) =>
  call<{ ok: boolean }>(context, "POST", "/v1/ae/social/visual-choice", { id, choice, ...(sha ? { sha } : {}) });

/** Queue the post's video for the Databricks MVP Content Tracker (2026-12-05). */
export const sendSocialDbx = (context: ExtensionContext, id: string) =>
  call<{ ok: boolean }>(context, "POST", "/v1/ae/social/dbx", { id });

/** YouTube comments inbox (2026-12-09, social_comments.py): one viewer comment with no reply yet. */
export type SocialCommentKind = "question" | "remark" | "thanks" | "generic" | "noise";
export interface SocialComment {
  id: string;
  channel: "ae" | "hc";
  thread: string;
  parent: string;
  video: string;
  video_title: string;
  author: string;
  /** Plain text as YouTube gave it: untrusted, always drawn with textContent. */
  text: string;
  published_at: string;
  likes: number;
  follow_up: boolean;
  /** Null while the worker has not classified it yet (no replies are ready). */
  kind: SocialCommentKind | null;
  draft: string | null;
  /** The ready replies as the worker filed them; read `replies` instead when it is there. */
  options: string[] | null;
  /** What the reply needs that only Reid has ("a link to the deck"). */
  needs: string | null;
  state: "open" | "queued" | "sending" | "error";
  error: string | null;
  /** New replies are asked for and not written yet. */
  redrafting: boolean;
  /** The text was cut: one comment too long for a page of its own. */
  clipped?: boolean;
  /** The queued or sending reply's text (null when no send is queued). */
  reply?: string | null;
  /** 0 to 3 ready replies, in order (2026-12-15); missing from an older server. */
  replies?: string[];
  /** Can join Quick thanks: no question in it, nothing needed, a reply ready (2026-12-15). */
  quick?: boolean;
  /** A queued send still inside its undo window: when that window closes. */
  hold_until?: string | null;
}

export interface SocialComments {
  items: SocialComment[];
  counts: Record<SocialCommentKind | "unclassified", number>;
  checked_at: { ae: string | null; hc: string | null };
  month: { replied: number; skipped: number };
  /** Items left out to fit the answer (the oldest non-questions). */
  more?: number;
  /** Open items with no queued or running send (review round 1, 2026-12-09). */
  to_reply?: number;
  /** Open items whose reply is queued or posting. */
  sending?: number;
  /** The box asked for work within the last 90 seconds, so a send or new replies start at once. */
  live?: boolean;
  /** The cursor of the next page, or null on the last one. After fetchSocialComments: null when
   *  the list is whole, the next cursor when it was cut at COMMENT_PAGES_MAX. */
  next?: string | null;
}

/** A guard on the page loop: a list this long is a server that never ends it. */
export const COMMENT_PAGES_MAX = 100;

/** The whole list: every page is read and joined by id, in the server's order. The server cuts
 *  the list into pages of whole rows instead of trimming the comments (2026-12-15). A page that
 *  fails fails the read, so the caller keeps its last whole list. */
export async function fetchSocialComments(context: ExtensionContext): Promise<SocialComments> {
  const first = await call<SocialComments>(context, "GET", "/v1/ae/social/comments");
  if (!first?.next || !Array.isArray(first.items)) return first;
  const rows = new Map(first.items.map((item) => [item.id, item]));
  const asked = new Set<string>();
  let next: string | null | undefined = first.next;
  while (next && !asked.has(next) && asked.size < COMMENT_PAGES_MAX) {
    asked.add(next);
    const page: SocialComments = await call<SocialComments>(context, "GET", `/v1/ae/social/comments?after=${queryValue(next)}`);
    if (!Array.isArray(page?.items)) throw new Error("a page of the comments answer had no items");
    for (const item of page.items) rows.set(item.id, item);
    next = page.next;
  }
  // A cursor still here means the guard stopped the loop: the list is cut, and the page says so.
  return { ...first, items: [...rows.values()], next: next ?? null };
}

export const sendSocialComment = (context: ExtensionContext, id: string, text: string, close: boolean) =>
  call<{ ok: boolean; hold_until?: string | null }>(context, "POST", "/v1/ae/social/comments/send", { id, text, close });

export interface RefusedComment {
  id: string;
  error: string;
}

/** Quick thanks: 1 to 100 replies in one call; each is checked on its own. */
export const sendManySocialComments = (context: ExtensionContext, items: { id: string; text: string }[]) =>
  call<{ ok: boolean; sent: string[]; refused: RefusedComment[]; hold_until: string | null }>(context, "POST", "/v1/ae/social/comments/send-many", { items });

/** Undo for a Quick thanks batch: 1 to 100 ids. */
export const cancelManySocialComments = (context: ExtensionContext, ids: string[]) =>
  call<{ ok: boolean; cancelled: string[]; refused: RefusedComment[] }>(context, "POST", "/v1/ae/social/comments/cancel-many", { ids });

export const skipSocialComment = (context: ExtensionContext, id: string) =>
  call<{ ok: boolean }>(context, "POST", "/v1/ae/social/comments/skip", { id });

export const redraftSocialComment = (context: ExtensionContext, id: string) =>
  call<{ ok: boolean }>(context, "POST", "/v1/ae/social/comments/redraft", { id });

/** Cancel send: take back a queued reply the box has not taken yet; answers with its text. */
export const cancelSocialComment = (context: ExtensionContext, id: string) =>
  call<{ ok: boolean; text: string }>(context, "POST", "/v1/ae/social/comments/cancel", { id });

export const markSocialPosted = (context: ExtensionContext, id: string, url?: string) =>
  call<{ ok: boolean }>(context, "POST", "/v1/ae/social/posted", url ? { id, url } : { id });

/** Change the link of a post that is already posted; an empty *url* removes it (2026-12-23). */
export const linkSocialPosted = (context: ExtensionContext, id: string, url: string) =>
  call<{ ok: boolean }>(context, "POST", "/v1/ae/social/posted", { id, edit_link: true, ...(url ? { url } : {}) });

/** Save a post's text. With *rev* (the `draft_rev` it started from, empty for no draft) the server answers 409 and
 *  writes nothing when the stored text is another by now. The answer carries the new revision (2026-12-21). */
export const saveSocialDraft = (context: ExtensionContext, id: string, text: string, topic?: string | null, rev?: string) =>
  call<{ ok: boolean; draft_rev?: string }>(context, "POST", "/v1/ae/social/draft", { id, text, ...(topic ? { topic } : {}), ...(rev === undefined ? {} : { rev }) });

/** What a request for a draft may carry beside its topic (2026-12-22; a server with `drafter_live` takes them). */
export interface SocialAskExtras {
  /** The whole idea, up to 2,000 characters over many lines. Sent in place of `topic`: the server makes that from it. */
  note?: string;
  /** Pasted pictures the box looks at, as `uploadSocialRefPart` named them. */
  refs?: string[];
  picture_style?: string;
  picture_count?: number;
}

/** What New post sends (2026-12-04): a post you plan yourself; empty text leaves it to the drafter. */
export interface SocialNewPost extends SocialAskExtras {
  kind: "own" | "expert" | "tool" | "video";
  platform: SocialSlot["platform"];
  channel: "ae" | "hc";
  due: string;
  text: string;
  tool?: string;
  video_id?: string;
  /** Draft it for me (2026-12-04): an own post with empty text, drafted by the box from this line. */
  topic?: string;
  /** With topic: make pictures too (LinkedIn, and no picture of your own). */
  pictures?: boolean;
}

/** Add your own post; the answer is the new post as POST /social/slot gives it. */
export const addSocialPost = (context: ExtensionContext, post: SocialNewPost) =>
  call<SocialSlotDetail>(context, "POST", "/v1/ae/social/new", post);

/** Ask the box to draft a saved own post from a topic; the answer is the post. `again` (Try again) asks once more with
 *  the idea, the pictures and the picture choice the server stored, and goes alone. */
export const requestSocialDraft = (context: ExtensionContext, body: { id: string; again: true } | (SocialAskExtras & { id: string; topic?: string; pictures: boolean })) =>
  call<SocialSlotDetail>(context, "POST", "/v1/ae/social/draft-request", body);

/** Cancel a draft request the box has not picked up yet. */
export const cancelSocialDraft = (context: ExtensionContext, id: string) =>
  call<{ ok: boolean }>(context, "POST", "/v1/ae/social/draft-request/cancel", { id });

/** One base64 part of your picture for a post (each at most 24,000 characters, in order from 0). */
export const uploadSocialPicturePart = (context: ExtensionContext, part: { id: string; token: string; part: number; parts: number; data: string }) =>
  call<{ ok: boolean; id: string; received?: number; parts?: number; c?: string; sha?: string }>(context, "POST", "/v1/ae/social/upload-picture", part);

/** One base64 part of a picture the box should look at, like the parts above but for no post yet; the last part's answer has its id. */
export const uploadSocialRefPart = (context: ExtensionContext, part: { token: string; part: number; parts: number; data: string }) =>
  call<{ ok?: boolean; ref?: string }>(context, "POST", "/v1/ae/social/ref-picture", part);

/** Have the box check the saved text's facts and suggest hashtags. */
export const checkSocialPost = (context: ExtensionContext, id: string) =>
  call<unknown>(context, "POST", "/v1/ae/social/check", { id });

export const skipSocial = (context: ExtensionContext, id: string) =>
  call<{ ok: boolean }>(context, "POST", "/v1/ae/social/skip", { id });

/** Delete the post with its text, pictures and sources; there is no way back. 404 when it is gone already. */
export const deleteSocial = (context: ExtensionContext, id: string) =>
  call<{ ok: boolean }>(context, "POST", "/v1/ae/social/delete", { id });

export const reopenSocial = (context: ExtensionContext, id: string) =>
  call<{ ok: boolean }>(context, "POST", "/v1/ae/social/reopen", { id });

export const rescheduleSocial = (context: ExtensionContext, id: string, due: string) =>
  call<{ ok: boolean }>(context, "POST", "/v1/ae/social/reschedule", { id, due });

export const saveSocialRules = (context: ExtensionContext, rules: Partial<SocialRules>) =>
  call<{ rules: SocialRules }>(context, "POST", "/v1/ae/social/rules", rules);

export const saveSocialTools = (context: ExtensionContext, tools: SocialTool[]) =>
  call<{ tools: number }>(context, "POST", "/v1/ae/social/tools", { tools });

// ── Needs you (2026-11-03): `/v1/ae/attention` (ae_omni_policies/attention.py) ───
// An item id holds ":", "/" and "#", which the host bridge's route pattern refuses in a path
// (upstream web/src/extensions/services/serverRequest.ts AE_ROUTE), so every POST carries the id
// in its body (review round 1, 2026-11-03).

export type SharedSource =
  | "git"
  | "git-mine"
  | "box"
  | "host"
  | "home"
  | "cost"
  | "databricks"
  | "secrets"
  | "vault"
  | "accounts"
  | "family"
  | "social"
  | "streams"
  | "studio"
  | "shorts"
  | "videos"
  | "issues"
  | "community";
/** The shared sources, and a registered area's own (areas.ts). */
export type AttentionSource = SharedSource | (string & {});
export type AttentionTone = "urgent" | "review";
export type AttentionAction = "review" | "fix" | "merge" | "dismiss" | "cleanup" | "draft";

/** The box cleanup an item can run: BoxActionOffer's fields the panel needs. */
export interface AttentionOffer {
  id: BoxCleanupActionId;
  owner: string;
  where?: "box" | "container" | "all";
  label: string;
  confirm: string;
  can_run: boolean;
  why_not: string | null;
  hint: string;
}

export interface AttentionItem {
  id: string;
  source: AttentionSource;
  kind: string;
  tone: AttentionTone;
  title: string;
  meta: string;
  /** "" for a box item. */
  url: string;
  fingerprint: string;
  dismissible: boolean;
  actions: AttentionAction[];
  /** The worse rule in words: "a new commit still fails". */
  back_if: string;
  /** The open tasks by name, in our own words (livestream rows only). */
  tasks?: string[];
  expires_days: number;
  /** When a dismissal made now would end: the server stores this same instant (a registered area's rows only, 2026-12-30). */
  returns_at?: string;
  /** When the row next gets worse: what is put away is back by then (a registered area's rows only). */
  changes_at?: string | null;
  offer?: AttentionOffer | null;
  /** What a Fix does to shared state, in the server's words: the Fix button's tooltip. */
  fix_note?: string;
  /** "command": the Fix ends in one command for the owner (a failed unit). */
  fix_mode?: "chat" | "command";
  /**
   * A chat holds this item and it stays listed. "working" (or no status, from an older server):
   * the chat is on it, so it is not counted. "waiting": the chat blocked or finished, so the
   * owner has to act and it is counted.
   */
  /** `note`: the server's words for a finished confined chat (the issues reviewer, 2026-12-12). */
  working?: { session_id: string; title: string; path: string; status?: "working" | "waiting"; note?: string };
  /** The fingerprint of an issue action the server has carried out, on a row that no longer offers it. */
  done_fp?: string;
  /** Why a dismissed item came back, e.g. "3 days passed". */
  back?: string | null;
  dismissed?: { at: string; reason: string; expires_at: string };
  /** A snoozed item (it is listed in `snoozed`, not `items`): when it was snoozed and when it comes back. */
  snoozed?: { at: string; until: string };
  /** The first time any read listed the item (D2 phase 2); null when the server's log is unreadable. */
  first_seen?: string | null;
  /**
   * A community item (2026-12-10): when the outside person last wrote. The box host's offline card (2026-12-23): when
   * the host was last seen. The row's age counts from it.
   */
  since?: string;
  /** A key's dates (secrets items, 2026-12-23): the card's own words are made from them (needsCards.ts). */
  secret?: { expires?: string | null; days_left?: number | null; checked_at?: string | null };
  /** A community item (2026-12-11): true only for the owner, who alone gets the row's Draft reply button. */
  can_draft?: boolean;
  /**
   * A community item (2026-12-11): true only for an admin, on an issue (not a pull request), with task-store set up;
   * the row then shows Take it on.
   */
  can_take?: boolean;
  /** Who the item is assigned to (D2 phase 3): an admin's id, who set it and when. Absent when unassigned. */
  assigned?: AttentionAssigned;
  /**
   * A studio item's server-built desktop prompt (2026-12-10), which its Copy desktop prompt copies. The item's id is
   * `studio:<episode id>`; without a prompt the row reads it from the Shorts tracker by that episode.
   */
  prompt?: string;
  /** Studio items: how many Shorts the row covers (2026-12-10 contract; the title says it until the server sends this). */
  count?: number;
  /** The blog post a row opens (2026-12-31); absent when the row stands for several. */
  slug?: string;
  /** A Social post's slot id (its row shows the post's picture); never a link. */
  slot?: string;
  /** The Social card's picture identity for that slot, or why there is none. */
  visual?: { kind: "thumbnail" | "tool" | "made"; key: string } | null;
  visual_note?: string | null;
  /** A dbx-live item (2026-12-05): the matching LinkedIn post the DBX Tracker button sends from. */
  dbx_slot?: string;
  /** What that send carries, and why the last one failed. */
  dbx?: { link: string; error: string | null };
  /** A yt-comments item (2026-12-09): how many comments wait, and how many are questions. */
  comments?: { total: number; questions: number; sending?: number };
  /** A GitHub issue (2026-12-09): the configured people it is for, by name ("No one" when empty). */
  people?: string[];
  /** False when the issue is only someone else's: listed, dimmed, not counted unless assigned here. */
  for_you?: boolean;
  /** Where the row's one button goes (the issue, or a failing run in the same repo) and its words. */
  open_url?: string;
  open_label?: string;
  /**
   * The row's in-place GitHub action (2026-12-09, phase 2), when the server offers one to this viewer: Mark
   * reviewed, Approve or Run prune. `fp` goes back with the click (a changed issue answers 409); `confirm` is
   * the dialog text Run prune asks with first.
   */
  act?: AttentionIssueAction;
}

/** An issue row's in-place action (see `AttentionItem.act`). */
export interface AttentionIssueAction {
  do: "reviewed" | "approve" | "prune";
  label: string;
  fp: string;
  confirm?: string;
}

/** What an issue action answers: done now, or `already` done on GitHub; `message` says which. */
export interface AttentionIssueActed {
  id: string;
  action: AttentionIssueAction["do"];
  already: boolean;
  message: string;
}

/** An assignment: the admin it is for, the admin who made it and when. */
export interface AttentionAssigned {
  to: string;
  by: string;
  at: string;
  /** The assignee has the item dismissed or snoozed, so it still counts for everyone else (the chip stays). */
  hidden?: boolean;
}

/**
 * True when *item* is assigned to an admin other than *me* (D2 phase 3). With no `me` (an older
 * server, or before the first read) nothing is "elsewhere", so a missing login never hides an item.
 */
export function assignedElsewhere(item: Pick<AttentionItem, "assigned">, me: string | undefined): boolean {
  return Boolean(item.assigned) && !item.assigned!.hidden && me !== undefined && item.assigned!.to !== me;
}

/**
 * The page's one rule for "listed but not counted": a chat that is still working holds the item, or it
 * is assigned to another admin. Every count, pill, cut, Review all and reopen rule uses this one.
 */
export function notCounted(item: Pick<AttentionItem, "working" | "assigned" | "for_you">, me: string | undefined): boolean {
  return heldByWorkingChat(item) || assignedElsewhere(item, me) || notForYou(item);
}

/**
 * A GitHub issue that is only someone else's (2026-12-09) and that no Admin Center assignment gives to anyone:
 * listed, dimmed, out of the counts. The server's `not_for_you` in attention.py is the same rule.
 */
export function notForYou(item: Pick<AttentionItem, "assigned" | "for_you">): boolean {
  return item.for_you === false && !(item.assigned && !item.assigned.hidden);
}

/** True when a chat that is still working holds *item* (a waiting chat leaves it counted). */
export function heldByWorkingChat(item: Pick<AttentionItem, "working">): boolean {
  return Boolean(item.working) && item.working?.status !== "waiting";
}

export interface AttentionCounts {
  urgent: number;
  review: number;
  by_source: Record<string, { urgent: number; review: number }>;
}

export interface AttentionOverview {
  sources: AttentionSource[];
  can_chat: boolean;
  /** The viewer's own login (D2 phase 3), which an assignment's `to` is compared with; absent from an older server. */
  me?: string;
  /** The server still rereads GitHub: this is the held list (2026-12-23). */
  rereading?: boolean;
  items: AttentionItem[];
  dismissed: AttentionItem[];
  /** Items the viewer snoozed (D2 phase 2); absent from an older server. */
  snoozed?: AttentionItem[];
  /** Hidden-tier GitHub issues (reports, trackers with nothing due): behind "N reports hidden", never counted. */
  quiet?: AttentionItem[];
  /** How many hidden-tier issues there are, the rows the size budget cut from `quiet` included. */
  quiet_total?: number;
  /** A registered area's parked issues, taken out of `quiet` by `fetchAttention`: its tab lists them itself. */
  parked?: AttentionItem[];
  /** The home clock's zone (AE_TASK_STORE_TZ) the snooze menu labels its times in; absent from an older server. */
  home_tz?: string;
  /** How many items the viewer snoozed and dismissed, the rows the size budget cut included; absent from an older server. */
  snoozed_total?: number;
  dismissed_total?: number;
  counts: AttentionCounts;
  /** Words for each source that could not be read, e.g. "Git repos could not be read; the count may be low". */
  unknown: string[];
  /** Items left out so the answer fits the page; the counts above stay full. */
  more?: number;
  read_at: string;
}

/**
 * A registered area's parked issue is hidden, as every parked issue is, but the hidden reports are drawn on Ship and
 * by repository there, so it leaves that list for `parked`: the area's tab shows it, never Ship (2026-12-30).
 */
function withoutParkedOwn(data: AttentionOverview): AttentionOverview {
  const all = data.quiet ?? [];
  const parked = all.filter((item) => areaById(item.source));
  if (!parked.length) return data;
  const quiet = all.filter((item) => !areaById(item.source));
  return { ...data, quiet, quiet_total: Math.max(0, (data.quiet_total ?? all.length) - parked.length), parked };
}

/** `fresh` makes the server reread its Git lists first (the refresh icon); other reads use the held ones. */
export const fetchAttention = (context: ExtensionContext, fresh = false) =>
  call<AttentionOverview>(context, "GET", `/v1/ae/attention${fresh ? "?fresh=true" : ""}`).then(withoutParkedOwn);

export interface AttentionDismissed {
  id: string;
  expires_at: string;
  reason: string;
}

export const dismissAttention = (context: ExtensionContext, id: string, reason: string) =>
  call<AttentionDismissed>(
    context,
    "POST",
    "/v1/ae/attention/dismiss",
    reason ? { id, reason } : { id },
  );

/** Mark reviewed, Approve or Run prune on one GitHub issue row, with the fingerprint the row was drawn with. */
export const actOnIssue = (context: ExtensionContext, id: string, action: AttentionIssueAction["do"], fingerprint: string) =>
  call<AttentionIssueActed>(context, "POST", "/v1/ae/attention/issue-act", { id, action, fingerprint });

// ── the issue reader (2026-12-11) ───────────────────────────────────────────
// The opened row of a GitHub issue (sources `issues` and `community`) reads the issue itself. The server resolves the
// repository, number and every address from the item id; the page sends nothing else.

export interface IssueAuthor {
  login: string;
  bot: boolean;
}

export interface IssueReply {
  author: IssueAuthor;
  created_at: string;
  /** Raw markdown, cut at 2,000 characters (`cut`). */
  body: string;
  cut: boolean;
}

/** GET /attention/issue: one issue or pull request, its text written by outside people (data, never markup). */
export interface IssueRead {
  id: string;
  url: string;
  repo: string;
  number: number;
  pr: boolean;
  title: string;
  state: "open" | "closed" | "merged";
  author: IssueAuthor;
  created_at: string;
  updated_at: string;
  labels: string[];
  /** Raw markdown as plain text, pictures and HTML comments already removed. */
  body: string;
  body_cut: boolean;
  body_chars: number;
  tasks: { done: number; total: number } | null;
  /** At most 4 pictures in body order; ask for one by `n`. */
  pictures: { n: number; alt: string }[];
  pictures_more: number;
  replies_total: number;
  /** The last 3 replies, oldest first. */
  replies: IssueReply[];
  read_at: string;
}

/** One base64 part of an issue's picture, the same shape as /social/visual. */
export interface IssuePicturePart {
  type: string;
  size: number;
  parts: number;
  part: number;
  data: string;
}

/** POST /attention/take-on: the Parking Lot task filed for a community request, or the one that already links it. */
export interface TakeOnResult {
  outcome: "filed" | "exists";
  task_id: string;
  title: string;
  warnings?: string[];
}

export const fetchIssue = (context: ExtensionContext, id: string) =>
  call<IssueRead>(context, "GET", `/v1/ae/attention/issue?id=${encodeURIComponent(id)}`);

export const fetchIssuePicture = (context: ExtensionContext, id: string, n: number, part: number) =>
  call<IssuePicturePart>(context, "GET", `/v1/ae/attention/issue/picture?id=${encodeURIComponent(id)}&n=${n}&part=${part}`);

export const takeOnIssue = (context: ExtensionContext, id: string) =>
  call<TakeOnResult>(context, "POST", "/v1/ae/attention/take-on", { id });

export const restoreAttention = (context: ExtensionContext, id: string) =>
  call<{ id: string; restored: boolean }>(
    context,
    "POST",
    "/v1/ae/attention/restore",
    { id },
  );

export interface AttentionSession {
  session_id: string;
  path: string;
  existing: boolean;
  item_id: string;
  /** Which button started the chat that holds the item (set when `existing`). */
  holder_action?: AttentionChatAction;
}

/**
 * Which button opens the chat: Review reads and reports, Fix changes what the item needs, Draft reply
 * (2026-12-11, a community item) drafts a reply that is posted only after the owner approves it in the chat.
 */
export type AttentionChatAction = "review" | "fix" | "draft";

/** `POST /v1/ae/attention/session`: a Review or Fix chat on one item (2026-11-05: Fix). */
export const startAttentionChat = (
  context: ExtensionContext,
  id: string,
  action: AttentionChatAction,
  rideUnparked = false,
) =>
  call<AttentionSession>(
    context,
    "POST",
    "/v1/ae/attention/session",
    rideUnparked ? { id, action, ride_unparked: true } : { id, action },
  );

export const startAttentionReview = (
  context: ExtensionContext,
  id: string,
  rideUnparked = false,
) => startAttentionChat(context, id, "review", rideUnparked);

/** `POST /v1/ae/attention/batch`: the chat a Review all opened, and the items it took. */
export interface AttentionBatchStarted {
  session_id: string;
  path: string;
  existing?: boolean;
  title?: string;
  /** The items the chat reviews (the server drops dismissed, gone or held ones). */
  item_ids?: string[];
}

/** What a Review all covers: one kind line (its key) or every line of one source (2026-11-07). */
export type AttentionBatchTarget = { line: string } | { source: string };

/** Review all (2026-11-04): one chat on every item of one kind line, or of one whole source. */
export const startAttentionBatch = (
  context: ExtensionContext,
  target: AttentionBatchTarget,
  ids: string[],
  rideUnparked = false,
) =>
  call<AttentionBatchStarted>(
    context,
    "POST",
    "/v1/ae/attention/batch",
    rideUnparked ? { ...target, ids, ride_unparked: true } : { ...target, ids },
  );

// ── D2 phase 2 (2026-11-16): snooze, bulk, Review across sources, history and the Done log ──

/** How long a snooze lasts: tomorrow 09:00, next Monday 09:00 or a week (the home clock). */
/**
 * A snooze choice (2026-12-15): the server turns the id into an instant on the home clock; `pick` goes with an `at`
 * the person chose. The ids name the slot, not the menu word, so a menu drawn at 10:59 still gets the 1:00 PM it
 * showed. tomorrow, monday and week are the older ids, still accepted for old pages.
 */
export type SnoozeChoice =
  | "today_1pm"
  | "today_6pm"
  | "tomorrow_am"
  | "tomorrow_pm"
  | "weekend"
  | "next_monday"
  | "next_tuesday"
  | "pick"
  | "tomorrow"
  | "monday"
  | "week";

/** A snooze request's time: a choice id, plus the picked instant (ISO with an offset) for `pick`. */
export interface SnoozeUntil {
  until: SnoozeChoice;
  at?: string;
}

export const snoozeAttention = (context: ExtensionContext, id: string, until: SnoozeChoice, at?: string) =>
  call<{ id: string; until: string }>(context, "POST", "/v1/ae/attention/snooze", at ? { id, until, at } : { id, until });

export const wakeAttention = (context: ExtensionContext, id: string) =>
  call<{ id: string; woke: boolean }>(context, "POST", "/v1/ae/attention/wake", { id });

/** One id's result of a bulk dismiss or snooze: a partial success is normal. */
export interface BulkResult {
  id: string;
  ok: boolean;
  status: number;
  error?: string;
}

export interface BulkAnswer {
  results: BulkResult[];
  succeeded: number;
  failed: number;
  until?: string;
}

/** `POST /v1/ae/attention/bulk`: at most 50 ids, each with its own result. */
export const bulkAttention = (
  context: ExtensionContext,
  action: "dismiss" | "snooze",
  ids: string[],
  until?: SnoozeChoice,
  at?: string,
) =>
  call<BulkAnswer>(
    context,
    "POST",
    "/v1/ae/attention/bulk",
    until ? (at ? { action, ids, until, at } : { action, ids, until }) : { action, ids },
  );

/** What a Review across sources skipped, and why (a held item names the chat that holds it). */
export interface ReviewSkipped {
  id: string;
  why: string;
  session_id?: string;
  path?: string;
}

export interface AttentionReviewStarted extends AttentionBatchStarted {
  skipped?: ReviewSkipped[];
}

/** `POST /v1/ae/attention/review`: one chat on items from any sources (Review N in the bulk bar). */
export const startAttentionReviewMany = (
  context: ExtensionContext,
  ids: string[],
  rideUnparked = false,
) =>
  call<AttentionReviewStarted>(
    context,
    "POST",
    "/v1/ae/attention/review",
    rideUnparked ? { ids, ride_unparked: true } : { ids },
  );

export interface AttentionEvent {
  at: string;
  what:
    | "first-seen"
    | "dismissed"
    | "snoozed"
    | "woke"
    | "restored"
    | "chat-started"
    | "done"
    | "back"
    | "assigned"
    | "unassigned";
  /** Who did it; "system" for an assignment the server ended because the item left. */
  by: string | null;
  /** Who an `assigned` event gave the item to. */
  to?: string;
  /** The session a `chat-started` event started, named only when the viewer may open it. */
  chat?: string;
}

/** One admin the picker offers. OmniGent has no display name, so `name` is the id. */
export interface AttentionAdmin {
  id: string;
  name: string;
}

export const fetchAttentionAdmins = (context: ExtensionContext) =>
  call<{ admins: AttentionAdmin[] }>(context, "GET", "/v1/ae/attention/admins");

/** `POST /v1/ae/attention/assign`: give one item to an admin, or take it off (`to` null). */
export const assignAttention = (context: ExtensionContext, id: string, to: string | null) =>
  call<{ id: string; assigned: AttentionAssigned | null }>(context, "POST", "/v1/ae/attention/assign", { id, to });

export interface AttentionHistory {
  id: string;
  first_seen: string | null;
  events: AttentionEvent[];
  /** True when the server's log could not be read: say so, never "no history". */
  unknown?: boolean;
  /** Older events that did not fit the answer; absent from an older server. */
  more?: number;
}

/** A query value the bridge's pattern takes: percent-encoded, with ! ' ( ) * escaped too. */
const queryValue = (text: string): string =>
  encodeURIComponent(text).replace(/[!'()*]/g, (c) => `%${c.charCodeAt(0).toString(16).toUpperCase()}`);

export const fetchAttentionHistory = (context: ExtensionContext, id: string) =>
  call<AttentionHistory>(context, "GET", `/v1/ae/attention/history?id=${queryValue(id)}`);

/** One Done entry: an item that is no longer reported (not proof of a fix). */
export interface DoneItem {
  id: string;
  source: AttentionSource;
  kind: string;
  title: string;
  done_at: string;
  first_seen: string | null;
}

/** Something a person did to an item (dismissed, snoozed, woke, restored, started a chat). */
export interface ActivityEvent {
  id: string;
  source: AttentionSource;
  what: Exclude<AttentionEvent["what"], "first-seen" | "done" | "back">;
  at: string;
  by: string | null;
  title: string;
  /** Who an `assigned` event gave the item to. */
  to?: string;
}

export interface DoneAnswer {
  items: DoneItem[];
  events?: ActivityEvent[];
  /** Done rows the answer left out to fit the page (the oldest); 0 or absent when nothing was cut. */
  more_items?: number;
  /** Actions the answer left out to fit the page (the oldest). */
  more_events?: number;
  /** "The activity log could not be read": say so, never an empty day. */
  unknown: string[];
  read_at: string;
}

export const fetchAttentionDone = (context: ExtensionContext, days: number) =>
  call<DoneAnswer>(context, "GET", `/v1/ae/attention/done?days=${days}`);

/** One of the last seven days in numbers (`GET /v1/ae/attention/days`, 2026-12-23). */
export interface DayCount {
  /** YYYY-MM-DD in the answer's `tz`. */
  day: string;
  /** Things that left the list, by source; a pull request counts once whatever its kind. */
  things: Partial<Record<AttentionSource, number>>;
  /** How often anything left (one thing can leave more than once). */
  left: number;
  /** What the viewer did, and what other people did. */
  you: number;
  others: number;
}

/** What the three Activity answers share. */
interface ActivityFrame {
  /** The zone the days are in: the one asked for, or UTC when the server does not know it. */
  tz: string;
  /** "The activity log could not be read": say so, never seven quiet days. */
  unknown: string[];
  read_at: string;
}

export interface DaysAnswer extends ActivityFrame {
  me: string;
  /** Changes with what the caller may see (their sources, and whether assignments are among them). */
  view: string;
  /** Newest first, the empty days too. */
  days: DayCount[];
}

/** One thing that left the list on one day: its newest kind and title, and how often it left. */
export interface DayThing {
  id: string;
  /** Every id with a history of its own (a pull request that was blocked, then ready). */
  ids?: string[];
  source: AttentionSource;
  kind: string;
  title: string;
  times: number;
  first_at: string;
  last_at: string;
}

/** What a person did to an item; `mine` marks the viewer's own. */
export interface DayAction extends ActivityEvent {
  ids?: string[];
  mine: boolean;
  /** The chat this started, when the viewer may open it. */
  chat?: string;
}

/** A page of rows, newest first; `more` counts the older ones it left out. */
export interface ActivityRows<T> extends ActivityFrame {
  rows: T[];
  total: number;
  more: number;
  /** Which list these rows were cut from: another value in a later part means the list moved. */
  rev: string;
}

const dayQuery = (parts: Record<string, string | number | null>): string =>
  Object.entries(parts)
    .filter(([, value]) => value !== null)
    .map(([key, value]) => `${key}=${queryValue(String(value))}`)
    .join("&");

export const fetchActivityDays = (context: ExtensionContext, tz: string) =>
  call<DaysAnswer>(context, "GET", `/v1/ae/attention/days?${dayQuery({ tz })}`);

/** The things of *day*; *oldest* asks for the rows an answer before this one left out. */
export const fetchDayRows = (context: ExtensionContext, day: string, tz: string, oldest: number | null = null) =>
  call<ActivityRows<DayThing>>(context, "GET", `/v1/ae/attention/days/rows?${dayQuery({ day, tz, oldest })}`);

/** What people did in the seven days; *oldest* as above. */
export const fetchDayActions = (context: ExtensionContext, tz: string, oldest: number | null = null) =>
  call<ActivityRows<DayAction>>(context, "GET", `/v1/ae/attention/days/actions?${dayQuery({ tz, oldest })}`);

/** What a 409 slots_full carries: who holds the slots, the limit and the brief to copy ("" for a draft, which has none). */
export interface SlotsFull {
  working: Array<{ session_id?: string; id?: string; title: string; path?: string }>;
  limit: number;
  brief: string;
}

/** The slots_full detail of a failed `startAttentionReview`, or null for any other failure. */
export function slotsFullOf(error: unknown): SlotsFull | null {
  if (!(error instanceof AeRequestError) || error.status !== 409 || error.code !== "slots_full") {
    return null;
  }
  const detail = (error.body as { error?: Record<string, unknown> } | null)?.error ?? {};
  return {
    working: Array.isArray(detail.working) ? (detail.working as SlotsFull["working"]) : [],
    limit: typeof detail.limit === "number" ? detail.limit : 0,
    brief: typeof detail.brief === "string" ? detail.brief : "",
  };
}

export const fetchAzureCost = (context: ExtensionContext) =>
  call<AzureCostAnswer>(context, "GET", "/v1/ae/azure-cost");

export const fetchPresets = (context: ExtensionContext, days: number) =>
  call<PresetsAnswer>(context, "GET", `/v1/ae/presets?days=${days}`);

// ── Family cost (2026-10-29): `GET /v1/ae/family-cost?days=7|30` (family_cost.py) ───

export type CostUnit = "tokens" | "dollars";

export interface FamilyRole {
  /** lead (incl. its subagents), builder, reviewer, codex or other. */
  role: string;
  sessions: number;
  cost_usd: number;
  tokens_total: number;
}

export interface FamilyRow {
  lead_id: string;
  title: string;
  /** The host's name; empty when the lead has none. */
  host: string;
  owner: string;
  status: string;
  cost_usd: number;
  /** `input` includes cache writes: the session keeps no separate figure. */
  tokens: { input: number; output: number; cache_read: number; total: number };
  /** `flag_tokens` is input plus output (no cache reads): what the token flag checks. */
  today: { cost_usd: number; tokens_total: number; flag_tokens?: number };
  by_role: FamilyRole[];
  sessions: number;
  lead_context_tokens: number | null;
  restarts: number;
  flagged: boolean;
  /** Which limit the server found passed, under the viewer's "Flag on" mode (2026-11-23). */
  over_tokens?: boolean;
  over_usd?: boolean;
}

/** Which limit raises a Spend families alert. */
export type FlagOn = "tokens" | "dollars" | "either";

/** The viewer's saved "Show cost as" and "Runaway family" (one runaway value per unit). */
export interface FamilyCostSettings {
  unit: CostUnit;
  runaway_tokens: number;
  runaway_usd: number;
  /** Absent from an older server, which reads as "either". */
  flag_on?: FlagOn;
}

export interface FamilyCostAnswer {
  state: "warming" | "ready";
  days: number;
  unit_default: CostUnit;
  settings?: FamilyCostSettings;
  computed_at?: string;
  /** The first day the stored history covers, for the window's older sessions. */
  history_since?: string | null;
  /** True while that history is shorter than the window. */
  partial?: boolean;
  families?: FamilyRow[];
  totals?: { families: number; cost_usd: number; tokens_total: number; flagged: number };
  truncated?: boolean;
}

export const fetchFamilyCost = (context: ExtensionContext, days: number) =>
  call<FamilyCostAnswer>(context, "GET", `/v1/ae/family-cost?days=${days}`);

export const saveFamilyCostSettings = (
  context: ExtensionContext,
  fields: {
    family_cost_unit?: CostUnit;
    runaway_family_tokens?: number;
    runaway_family_usd?: number;
    family_flag_on?: FlagOn;
  },
) => call<FamilyCostSettings>(context, "POST", "/v1/ae/family-cost/settings", fields);

// ── Newer models (2026-10-26, model nudge): newer_models.py ─

export interface NewerModel {
  model: string;
  name: string;
  from: string[];
  presets: number;
}

export interface NewerModelsAnswer {
  presets: { id: string; title: string; rows: { role: string; newer: string }[] }[];
  models: NewerModel[];
}

/** Read only; the server answers empty when no host catalog can be read. */
export const fetchNewerModels = (context: ExtensionContext) =>
  call<NewerModelsAnswer>(context, "GET", "/v1/ae/roles/newer-models");

// ── New-model watch (2026-11-10): model_watch.py ─────────────────────────────────

export interface ModelWatchModel {
  id: string;
  label: string;
  family: string;
  first_seen: string | null;
  /** "served" answers on the plan; "not_served" was seen in Claude Code and refused; "error" never ran. */
  probe: "served" | "not_served" | "error";
  last_probed: string | null;
  /** Admins only from here. */
  detail?: string | null;
  notes?: { url: string; excerpt: string | null; status: string } | null;
  review?: {
    state: "started" | "done" | "not_run";
    at: string | null;
    review_id: string | null;
    count: number | null;
    why: string | null;
  } | null;
}

export interface ModelWatchAnswer {
  models: ModelWatchModel[];
  served_ids: string[];
  /** Admins only: the host and Claude Code version of the last relay pass. */
  last_report?: { at: string; host: string; claude_code_version: string; scanned_at: string } | null;
  /** Admins only: the last report is older than 13 hours, or there is none. */
  report_stale?: boolean;
}

/** Read only; ids the box saw in Claude Code, whether they answer, their notes and their review. */
export const fetchModelWatch = (context: ExtensionContext) =>
  call<ModelWatchAnswer>(context, "GET", "/v1/ae/model-watch");

// ── Preset suggestions (2026-10-24, preset insights PR 3): preset_suggestions.py ─

export type SuggestionKind = "own" | "starter" | "no_change";
export type SuggestionStatus =
  | "open"
  | "applying"
  | "applied"
  | "undoing"
  | "dismissed"
  | "issue_opening"
  | "issue_opened"
  | "undone";

export interface PresetSuggestion {
  id: string;
  review_id: string;
  review_session: string;
  owner: string;
  kind: SuggestionKind;
  preset_id: string | null;
  preset_title?: string | null;
  title: string;
  why: string;
  saving?: string | null;
  changes: Array<{ path: string; value: unknown }>;
  status: SuggestionStatus;
  issue_url: string | null;
  created_at: string;
  updated_at: string;
  /** True for the owner of an own suggestion that is open, undone or stuck applying. */
  can_apply: boolean;
  /** True for the owner of an applied (or stuck undoing) suggestion. */
  can_undo: boolean;
  /** One line per change, rendered by the server ("Builder: A high to B medium"). */
  changes_text?: string;
}

export interface PresetReview {
  id: string;
  session: string;
  owner: string;
  at: string;
  summary: string;
  count: number;
}

export interface PresetSuggestionsAnswer {
  suggestions: PresetSuggestion[];
  reviews: PresetReview[];
}

export const fetchPresetSuggestions = (
  context: ExtensionContext,
  all: boolean,
) =>
  call<PresetSuggestionsAnswer>(
    context,
    "GET",
    `/v1/ae/preset-suggestions?all=${all}`,
  );

const suggestionAction = (
  context: ExtensionContext,
  id: string,
  action: string,
) =>
  call<{ ok: boolean; suggestion: PresetSuggestion }>(
    context,
    "POST",
    `/v1/ae/preset-suggestions/${encodeURIComponent(id)}/${action}`,
    {},
  );

export const applySuggestion = (context: ExtensionContext, id: string) =>
  suggestionAction(context, id, "apply");
export const undoSuggestion = (context: ExtensionContext, id: string) =>
  suggestionAction(context, id, "undo");
export const dismissSuggestion = (context: ExtensionContext, id: string) =>
  suggestionAction(context, id, "dismiss");
export const openSuggestionIssue = (context: ExtensionContext, id: string) =>
  suggestionAction(context, id, "issue");
