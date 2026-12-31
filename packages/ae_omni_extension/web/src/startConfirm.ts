// One start, however long it takes (2026-12-23). The app holding the page gives a request 10 seconds and
// then answers it with an error, while the server goes on and opens the chat. So only a refusal from the
// server is a failure; anything else is waited out by reading until the start shows, for at most a minute.

import { AeRequestError } from "./api";

export const START_POLL_MS = 3_000;
export const START_WAIT_MS = 60_000;

export const STILL_STARTING = "Still starting. This can take a minute.";
export const NOT_CONFIRMED = "The start is not confirmed. Look for the chat in the list on the left before you press again.";

export class StartUnconfirmed extends Error {
  constructor() {
    super(NOT_CONFIRMED);
  }
}
/** The page was left while a start was waiting: say nothing. */
export class StartAbandoned extends Error {}
/** These items already have a start waiting for its answer: nothing was posted. */
export class StartPending extends Error {
  constructor() {
    super(STILL_STARTING);
  }
}

/**
 * What a start route's error answer says about the chat or the run (the codes of /attention/session,
 * /batch, /review, /take-on and /issue-act, listed 2026-12-23):
 * "no": nothing was started. Every 4xx (not_found, attention_no_such_action, admin_only, forbidden,
 *   attention_batch_empty, slots_full, family_full, invalid_input), any answer flagged nothing_written
 *   (issue actions; a create the server saw refused), and these 503s: session_no_target,
 *   task_store_not_configured, draft_reply_off, issues_review_off, admin_unknown,
 *   attention_dismissals_unreadable.
 * "made": the chat exists and its brief was not posted (session_brief_not_posted, 500 or 502).
 * "unsure": everything else: the host's timeout, a lost connection, session_not_created without the
 *   flag (the create's answer was lost), issue_github_failed flagged false, any 5xx without a code.
 */
export function startVerdict(error: unknown): "no" | "made" | "unsure" {
  if (!(error instanceof AeRequestError)) return "unsure";
  if (error.code === "session_brief_not_posted") return "made";
  const flag = (error.body as { error?: { nothing_written?: unknown } } | null)?.error?.nothing_written;
  if (typeof flag === "boolean") return flag ? "no" : "unsure";
  if (error.status >= 400 && error.status < 500) return error.status === 408 ? "unsure" : "no";
  return NOTHING_STARTED.has(error.code) ? "no" : "unsure";
}

const NOTHING_STARTED: ReadonlySet<string> = new Set([
  "session_no_target",
  "task_store_not_configured",
  "draft_reply_off",
  "issues_review_off",
  "admin_unknown",
  "attention_dismissals_unreadable",
]);

/** Each waiting id and the wait that holds it: an old, left wait never drops a newer one's guard. */
const pending = new Map<string, object>();

/** Whether a start on item *id* is waiting; a redrawn start button for it stays off. */
export const isStarting = (id: string): boolean => pending.has(id);
/** The page was left: its waits end by themselves, and a new page starts with every button on. */
export const resetStarts = (): void => pending.clear();

/** Draw a start button off while item *id* has a start waiting; it comes back if that start fails. */
export function holdWhileStarting(node: HTMLButtonElement, id: string): void {
  if (!isStarting(id)) return;
  node.disabled = true;
  node.dataset.starting = id;
}

/** The buttons on screen now (not the ones pressed, which a redraw may have replaced) come back on. */
function release(ids: string[]): void {
  for (const node of document.querySelectorAll<HTMLButtonElement>("button[data-starting]")) {
    const id = node.dataset.starting!;
    if (!ids.includes(id) || isStarting(id)) continue;
    node.disabled = false;
    delete node.dataset.starting;
  }
}

export interface Start<T> {
  ids: string[];
  post: () => Promise<T>;
  /** Read whether the start shows. A read that fails is tried again. */
  check: () => Promise<boolean>;
  /** Called when the answer is late, and after every read that did not show it. */
  waiting: () => void;
  /** False once the page that asked is gone. */
  alive?: () => boolean;
  /** True when the server's answer settles it, so there is nothing to wait for. */
  refused?: (error: unknown) => boolean;
}

/** Post a start. Answers `{made}`, or null when the answer was lost and `check` showed the start. */
export async function confirmStart<T>({ ids, post, check, waiting, alive = () => true, refused = (error) => startVerdict(error) !== "unsure" }: Start<T>): Promise<{ made: T } | null> {
  if (ids.some(isStarting)) throw new StartPending();
  const token = {};
  for (const id of ids) pending.set(id, token);
  let started = false;
  try {
    try {
      const made = await post();
      started = true;
      return { made };
    } catch (error) {
      if (refused(error)) throw error;
    }
    const until = Date.now() + START_WAIT_MS;
    while (Date.now() < until) {
      if (!alive()) throw new StartAbandoned();
      waiting();
      await new Promise((resolve) => setTimeout(resolve, START_POLL_MS));
      if (!alive()) throw new StartAbandoned();
      // A hidden tab's timers run late: past the deadline nothing more is asked.
      if (Date.now() > until) break;
      const shown = await check().catch(() => false);
      if (!alive()) throw new StartAbandoned();
      if (shown) {
        started = true;
        return null;
      }
    }
    throw new StartUnconfirmed();
  } finally {
    for (const id of ids) if (pending.get(id) === token) pending.delete(id);
    if (!started) release(ids);
  }
}
