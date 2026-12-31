// Open PRs (2026-09-24): every open pull request a session tracks, as a card
// with CI, mergeability, reviews and a Merge button. The owner merged every pull
// request by hand on github.com from their phone; this puts the merge next to the
// sessions that opened them.
//
// Which pull requests: upstream's per-session tracking
// (https://github.com/omnigent-ai/omnigent/pull/6935), read by
// `GET /v1/ae/prs` (ae_omni_policies.prs). The server decides whether the
// button is live and why not, so this card and the session's own card (patch
// P11, AePrCards.tsx) never disagree. Merge asks once (method, then Confirm),
// posts the head SHA the card showed, and afterwards offers "Mark session
// done" for each session on the card that is not already in review or reference
// and has no other open pull request (reviewOffer.ts, 2026-09-25). Since
// 2026-11-30 the click calls the done route: it sets ae.status to review, which
// frees a slot, and asks the session, in one fixed turn, to check for running
// work and ask the owner before it cleans anything up.
//
// 2026-09-26, from the owner's screenshots: the confirm step is one row (a
// segmented method toggle, Confirm merge, Cancel) that wraps to two only on a
// narrow card, and the offer reads "Mark session done" with a "frees a slot"
// hint, because "Set session to review" did not say what it does (the hint also
// names the cleanup question since 2026-11-30).
//
// A merged card stays in the section, with its result, until the page is
// closed or Dismiss is tapped, so the Mark session done button survives the
// refresh that drops the pull request from the open list.
//
// Open on GitHub (2026-09-27, openLink.ts) replaced Copy link on every card:
// since core patch P25 the host opens a github.com pull request URL for the
// page, in the device's default browser.
//
// Recommended method (2026-09-28): the owner asked the confirm step to say which
// method to use. The server decides (recommend_merge_method in
// ae_omni_policies.prs: a merge commit when the head is a long-lived branch
// such as dev or release/x, else squash); the toggle opens on that method, its
// segment carries a small "Recommended" tag, and the reason is one muted line
// under the question. The other method stays one tap away.
//
// One status row (2026-09-27, with core patch P26 for the chat's card): the
// chips, then the outcome or the reason Merge is off, then the buttons at the
// row's right end (`statusRow`), wrapping only when the card is too narrow. A
// merged card reads "Merged #9 (squashed) b0413d6" without GitHub's "Pull
// Request successfully merged" echo, and its notes and buttons share that row.
//
// Shared with Your move (2026-09-24): a pull request no session tracks (one a
// subagent or another session opened) is listed only under Your move, which
// had Copy link and nothing else, so the owner could see a green pull request on
// their phone and not merge it. The Merge button, its confirm step and the
// merged card are exported here (mergeButton, keepConfirm, mergeWhy,
// mergedCards) so both sections merge the same way; each merged card stays in
// the section it was merged from.
//
// Calmer cards (2026-10-14, the owner: "make this prettier", with the chat's card in
// core patch P37): the outlined chips read as buttons and the confirm step was
// a box inside the card. The head's icon names the state (merged is purple);
// a card whose Merge is live and clean says "Ready to merge" in one line, and
// the chips (an icon and muted text, a red tint only on what blocks) come back
// only when something is off. The confirm step is a divided part of the card:
// the reason led by "Recommended", the method toggle, then Cancel and a button
// that names the branch it lands on ("Squash into main"), since no other line
// on the card says it.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import {
  AeRequestError,
  type ComplianceReport,
  describeError,
  fetchCompliance,
  fetchPrCard,
  type MergeMethod,
  type MergeResult,
  markReadyPr,
  markSessionDone,
  mergePr,
  type OpenPrs,
  type PrCard,
  type PrSessionRef,
  mergeRefused,
  type SessionDoneResult,
  updateBranchPr,
  type YourMove,
} from "./api";
import { announce, body, button, el, empty, flash, notice, replaceChildren, section } from "./dom";
import { type ChipTone, checkIcon, closeIcon, pullIcon, toneIcon } from "./icons";
import { linkButtons } from "./openLink";
import { noteMerged } from "./gitStore";
import { START_POLL_MS, START_WAIT_MS } from "./startConfirm";
import { moreOpenText, noteOpenPrs, resetReviewOffer, splitReviewOffer } from "./reviewOffer";

export interface PrsView {
  data: OpenPrs | null;
  error: unknown;
}

interface Deps {
  context: ExtensionContext;
  refresh: (fresh?: boolean) => Promise<void>;
}

export const SECTION_ID = "prs";

const MERGEABLE_TEXT: Record<PrCard["mergeable"]["state"], string> = {
  clean: "No conflicts",
  unstable: "Mergeable",
  conflicted: "Conflicts",
  blocked: "Blocked",
  behind: "Behind base",
  draft: "Draft",
  checking: "Checking conflicts",
  merged: "Merged",
  closed: "Closed",
};

const REVIEW_TEXT: Record<PrCard["review"]["state"], string> = {
  approved: "Approved",
  changes_requested: "Changes requested",
  review_required: "Review requested",
  none: "No review",
  unknown: "Reviews unknown",
};

const CI_TONE: Record<PrCard["ci"]["state"], ChipTone> = {
  passing: "ok",
  failing: "err",
  pending: "wait",
  none: "muted",
  unknown: "muted",
};

const MERGEABLE_TONE: Record<PrCard["mergeable"]["state"], ChipTone> = {
  clean: "ok",
  unstable: "warn",
  conflicted: "err",
  blocked: "warn",
  behind: "warn",
  draft: "muted",
  checking: "wait",
  merged: "ok",
  closed: "muted",
};

const REVIEW_TONE: Record<PrCard["review"]["state"], ChipTone> = {
  approved: "ok",
  changes_requested: "err",
  review_required: "warn",
  none: "muted",
  unknown: "muted",
};

/** The method toggle's labels; the confirm button names the method and the branch. */
const METHOD_SHORT: Record<MergeMethod, string> = {
  squash: "Squash",
  merge: "Merge commit",
};

/** "Merge as one commit into main": each method starts with what the button does (2026-12-23). */
export function confirmLabel(method: MergeMethod, base: string | null): string {
  return `Merge${method === "squash" ? " as one commit" : ""}${base ? ` into ${base}` : ""}`;
}

/** The section a merge started in; its merged card stays there. */
export type MergeOrigin = "prs" | "your-move" | "needs-you";

/** What a card needs from its section to merge: where it sits, and how to redraw it. */
export interface MergeHooks {
  origin: MergeOrigin;
  /** The card to show after a refused merge, from the fresh card the 409 carried. */
  rebuild: (fresh: PrCard) => HTMLElement;
  /** Called once the merge went through, before the merged card replaces the open one. */
  onMerged?: () => void;
  /**
   * What replaces the open node once the merge went through, when a section is not a list of
   * cards (the Needs you row, 2026-11-05). Without it the node becomes a merged card.
   */
  merged?: (card: PrCard, result: MergeResult) => HTMLElement;
  /** The merge was sent: the page's other places stop offering it. */
  started?: () => void;
  /** Draw the place again: a merge or a branch update has ended, and what went wrong is said. */
  again?: () => void;
  /** Why the merge question closed by itself, in words; without it they stand on the card. */
  closed?: (words: string) => void;
  /** The card is being read again: the question stands, and its last button waits for the answer. */
  waiting?: boolean;
  /** The node that shows this pull request now, when it is not an `article[data-pr]`. */
  place?: () => HTMLElement | null;
}

/**
 * How long a merged pull request stays out of the open lists after Dismiss:
 * the server's 60-second pull request and card caches plus one 20-second poll,
 * so a cached answer that still lists it open cannot bring the card back.
 */
const TOMBSTONE_MS = 80_000;

/** Every map below is keyed by urlKey(url): GitHub's URL, lowercased. */
export const urlKey = (url: string) => url.toLowerCase();

/** Cards merged from this page, kept with their result until dismissed. */
const merged = new Map<string, { card: PrCard; result: MergeResult; origin: MergeOrigin }>();
/** When each pull request was merged from this page; Dismiss leaves these. */
const tombstones = new Map<string, number>();
/** Cards with the confirm step open: a refresh re-renders the section every 20 seconds and on focus, and
 * must not close it. It holds the method chosen, the commit the question was asked on (2026-12-23: only that
 * commit is ever merged by its answer) and the section that asked, the only one that draws or drops it. */
const confirming = new Map<string, { method: MergeMethod; sha: string | null; origin: MergeOrigin }>();
/** Branch updates on their way: one per pull request, however often its button is drawn again. */
const updating = new Set<string>();
/** The live node of each card whose merge POST is in flight: a re-render reuses
 * it rather than drawing a second card, so the result lands where it was asked. */
const inFlight = new Map<string, HTMLElement>();
/** What each Mark session done click answered, by merged card and session. The
 * click is followed by a refresh that redraws the card, and without this the
 * sentence went with it, "The cleanup question did not send." included
 * (2026-11-30). Dropped with the card on Dismiss. */
const doneNotes = new Map<string, string>();
const doneKey = (url: string, sessionId: string) => `${urlKey(url)} ${sessionId}`;
/** The notes belong to one receipt: a new one, or its Dismiss, starts clean. */
function forgetDoneNotes(card: PrCard): void {
  for (const ref of card.sessions ?? []) doneNotes.delete(doneKey(card.url, ref.id));
}

/** Whether a branch update for *url* is on its way. */
export const isUpdating = (url: string): boolean => updating.has(urlKey(url));

/** Claim the branch update of *url* for another page (Needs you rows share the card's one-per-pull-request guard); false when one is on its way. */
export function claimUpdate(url: string): boolean {
  const key = urlKey(url);
  if (updating.has(key)) return false;
  updating.add(key);
  return true;
}

/** Let go of a claim made with claimUpdate. */
export const releaseUpdate = (url: string): void => void updating.delete(urlKey(url));

/** Whether this page merged the pull request at *url* in the last TOMBSTONE_MS, or still shows it merged. */
export function wasMerged(url: string): boolean {
  const key = urlKey(url);
  if (merged.has(key)) return true;
  const at = tombstones.get(key);
  if (at === undefined) return false;
  if (Date.now() - at < TOMBSTONE_MS) return true;
  tombstones.delete(key);
  return false;
}

/** The card node whose merge is in flight for *url*, to re-insert as it is. */
export function mergingNode(url: string): HTMLElement | undefined {
  return inFlight.get(urlKey(url));
}

/** Whether *origin*'s confirm step for *url* is open (a redraw reopens it from this). */
export function confirmIsOpen(url: string, origin: MergeOrigin): boolean {
  return confirming.get(urlKey(url))?.origin === origin;
}

/** Forget *origin*'s open confirm for *url*. */
export function dropConfirm(url: string, origin: MergeOrigin): void {
  if (confirmIsOpen(url, origin)) confirming.delete(urlKey(url));
}

/** Ask on *card* as it is now, on *origin*'s next render (a tap read the card first). */
export function openConfirm(card: PrCard, origin: MergeOrigin): void {
  confirming.set(urlKey(card.url), { method: startMethod(card), sha: card.head_sha, origin });
}

/** Why a question asked on commit *sha* no longer holds for *card*, or null while it does. */
function closedWords(card: PrCard, sha: string | null): string | null {
  if (card.state === "merged") return "It is merged now, so there is nothing to merge.";
  if (card.state === "closed") return "It is closed now, so there is nothing to merge.";
  if (card.draft) return "It is a draft now, so it cannot merge.";
  if (card.head_sha === sha) return null;
  return `New commits arrived. ${card.merge.allowed ? "Press Merge again to merge them." : (card.merge.reason ?? "They cannot merge yet.")}`;
}

/** The method the confirm step opens on: the server's recommendation, else its default. */
function startMethod(card: PrCard): MergeMethod {
  const { methods, recommended_method, default_method } = card.merge;
  if (recommended_method && methods.includes(recommended_method)) return recommended_method;
  return default_method ?? methods[0];
}

/** For tests: forget merged cards. */
export function resetPrsState(): void {
  detailsOpen.clear();
  complianceHeld.clear();
  complianceReading.clear();
  merged.clear();
  tombstones.clear();
  confirming.clear();
  updating.clear();
  inFlight.clear();
  doneNotes.clear();
  resetReviewOffer();
}

/** "6/6 checks", "1 of 6 checks failing", "4/6 passed, 2 running", "No checks". */
export function ciText(ci: PrCard["ci"]): string {
  switch (ci.state) {
    case "passing":
      return `${ci.passing}/${ci.total} checks`;
    case "failing":
      return `${ci.failing} of ${ci.total} checks failing`;
    case "pending":
      return `${ci.passing}/${ci.total} passed, ${ci.pending} running`;
    case "none":
      return "No checks";
    default:
      return "Checks unknown";
  }
}

/** The count the heading shows: open cards, "off" without a token. */
export function prCount(view: PrsView): number | string | undefined {
  if (!view.data) return undefined;
  if (!view.data.configured) return "off";
  return view.data.items.length;
}

/**
 * Your move's pull requests minus the ones Open PRs already shows as cards,
 * so a pull request appears once on the Dashboard.
 */
export function withoutCarded(yourMove: YourMove, prs: OpenPrs | null): YourMove {
  if (!prs?.configured || !yourMove.pulls.ok) return yourMove;
  const carded = new Set(prs.items.map((card) => card.url.toLowerCase()));
  const items = yourMove.pulls.items.filter((pull) => !carded.has(pull.url.toLowerCase()));
  if (items.length === yourMove.pulls.items.length) return yourMove;
  const removed = yourMove.pulls.items.length - items.length;
  return {
    ...yourMove,
    total: Math.max(0, yourMove.total - removed),
    pulls: { ...yourMove.pulls, items },
  };
}

function chip(text: string, tone: ChipTone, title?: string): HTMLElement {
  return el("span", { class: `pr-chip pr-${tone}`, title }, toneIcon(tone), text);
}

/** Merge is live and nothing needs a look: one Ready line stands in for the chips. */
export function isReady(card: PrCard): boolean {
  return (
    card.state === "open" &&
    card.merge.allowed &&
    card.mergeable.state === "clean" &&
    (card.ci.state === "passing" || card.ci.state === "none")
  );
}

/** "Ready to merge · 6/6 checks", plus the review when there is one to name. */
function readyLine(card: PrCard): HTMLElement {
  const parts = [ciText(card.ci)];
  if (card.review.state === "approved") parts.push(REVIEW_TEXT.approved);
  if (card.review.state === "review_required") parts.push(REVIEW_TEXT.review_required);
  return el(
    "p",
    { class: "pr-ready" },
    toneIcon("ok"),
    el(
      "span",
      {},
      el("span", { class: "pr-ready-text" }, "Ready to merge"),
      el("span", { class: "pr-ready-meta" }, ` · ${parts.join(" · ")}`),
    ),
  );
}

/** What leads the status row: the outcome of a closed card, the Ready line, or the chips. */
function statusLead(card: PrCard): HTMLElement {
  if (card.state === "merged") return el("p", { class: "pr-merged-text" }, "Merged");
  if (card.state === "closed") return el("p", { class: "pr-closed" }, "Closed without merging");
  if (isReady(card)) return readyLine(card);
  return el(
    "p",
    { class: "pr-chips" },
    chip(ciText(card.ci), CI_TONE[card.ci.state]),
    chip(
      MERGEABLE_TEXT[card.mergeable.state],
      MERGEABLE_TONE[card.mergeable.state],
      card.mergeable.detail,
    ),
    chip(REVIEW_TEXT[card.review.state], REVIEW_TONE[card.review.state]),
  );
}

function sessionLinks(deps: Deps, refs: PrSessionRef[]): HTMLElement | null {
  if (refs.length === 0) return null;
  const line = el("p", { class: "meta pr-sessions" }, "from ");
  refs.forEach((ref, index) => {
    const link = el("button", { type: "button", class: "linkish" }, ref.title);
    link.addEventListener("click", () => void deps.context.navigation.openSession(ref.id));
    if (index > 0) line.append(", ");
    line.append(link);
  });
  return line;
}

/** What the card says once Mark session done went through, naming the session. */
function doneText(title: string, { asked, reason }: SessionDoneResult): string {
  const done = `"${title}" marked done. Its slot is free.`;
  if (asked) return `${done} It will ask before cleaning up.`;
  return reason === "already-done" ? done : `${done} The cleanup question did not send.`;
}

function reviewOffers(
  deps: Deps,
  refs: PrSessionRef[],
  target: HTMLElement,
  url: string,
): HTMLElement[] {
  const { offer: offered, waiting } = splitReviewOffer(refs, url);
  const notes = waiting.map((wait) =>
    el("span", { class: "meta pr-sessions pr-more-open" }, moreOpenText(wait, refs.length > 1)),
  );
  // A session marked done from this card keeps its sentence, never a button again.
  const said = refs.filter((ref) => doneNotes.has(doneKey(url, ref.id)));
  const offer = offered.filter((ref) => !said.includes(ref));
  if (offer.length === 0 && said.length === 0) return notes;
  // Optional, so a quiet (outline) button, with the hint on screen for the
  // phone, where the title never shows (2026-09-26).
  const row = el("div", { class: "actions pr-done" });
  for (const ref of said) {
    row.appendChild(
      el("span", { class: "meta pr-done-note" }, doneNotes.get(doneKey(url, ref.id)) ?? ""),
    );
  }
  const hint = el(
    "span",
    { class: "meta pr-done-hint" },
    offer.length === 1 ? "frees a slot, asks to clean up" : "each frees a slot, asks to clean up",
  );
  for (const ref of offer) {
    row.appendChild(
      // Counted with the sessions already marked done, so the label on a card
      // with several sessions is the same before and after the redraw.
      button(offer.length + said.length === 1 ? "Mark session done" : `Mark "${ref.title}" done`, {
        title: `Set "${ref.title}" to Review (done), which frees one of your slots, and ask it whether to clean up its temporary files`,
        onClick: async (node) => {
          try {
            const result = await markSessionDone(deps.context, ref.id);
            ref.status = result.status;
            const text = doneText(ref.title, result);
            doneNotes.set(doneKey(url, ref.id), text);
            node.replaceWith(el("span", { class: "meta pr-done-note" }, text));
            // The hint describes the button, so it goes with the last one.
            if (!row.querySelector("button")) hint.remove();
            await deps.refresh(true);
          } catch (error) {
            flash(target, describeError(error), "error");
          }
        },
      }),
    );
  }
  if (offer.length > 0) row.appendChild(hint);
  return [...notes, row];
}

function mergedCard(deps: Deps, card: PrCard, result: MergeResult): HTMLElement {
  const node = el("article", { class: "card card-pr card-pr-merged", "data-pr": card.url });
  // Dismiss is an icon in the head's corner (2026-10-15). As a third group on
  // the status row it dropped to a line of its own beside Mark session done.
  const dismiss = button("Dismiss", {
    title: "Dismiss",
    onClick: () => {
      merged.delete(urlKey(card.url));
      forgetDoneNotes(card);
      node.remove();
    },
  });
  dismiss.classList.add("btn-dismiss");
  dismiss.setAttribute("aria-label", "Dismiss");
  dismiss.replaceChildren(closeIcon());
  node.appendChild(
    el(
      "div",
      { class: "card-head" },
      pullIcon(false, "merged"),
      el("h3", { class: "card-title pull-title", title: card.title }, card.title),
      dismiss,
    ),
  );
  // GitHub's own message ("Pull Request successfully merged") only repeats
  // this line, so it is not shown (2026-09-27).
  const how = result.method === "squash" ? "squashed" : "merge commit";
  const said = el(
    "span",
    { class: "pr-merged-text", role: "status" },
    `Merged #${card.number} (${how})${result.sha ? ` ${result.sha.slice(0, 7)}` : ""}`,
  );
  node.appendChild(statusRow(said, ...reviewOffers(deps, card.sessions ?? [], node, card.url)));
  return node;
}

/** Merged cards that started in *origin*, oldest first. */
export function mergedCards(deps: Deps, origin: MergeOrigin): HTMLElement[] {
  return [...merged.values()]
    .filter((entry) => entry.origin === origin)
    .map(({ card, result }) => mergedCard(deps, card, result));
}

export const CHECKING = "No answer yet. Checking GitHub.";
/** Nothing could be read for this long: the row says so, and is read slowly from then on. Merge stays off meanwhile. */
export const UNREAD_MS = 10 * 60_000;
export const SLOW_POLL_MS = 5 * 60_000;
export const UNREAD = "No answer, and GitHub could not be read for 10 minutes. It may be merged: look at it on GitHub. This row checks again every 5 minutes.";

/**
 * The merge's answer was lost (2026-12-23): GitHub may have merged, so the card is read until it says. Merged,
 * closed and another commit settle it at once; one still open at *sha* only after the wait, on a read that asks
 * GitHub itself. No read that answers, no verdict: UNREAD after UNREAD_MS, and slow reads until one does. *node*
 * stays in flight all along, so no second merge goes out; null when that was dropped.
 */
async function askGitHub(context: ExtensionContext, card: PrCard, sha: string | null, node: HTMLElement): Promise<PrCard | null> {
  const key = urlKey(card.url);
  flash(node, CHECKING, "info");
  const from = Date.now();
  const until = from + START_WAIT_MS;
  while (inFlight.get(key) === node) {
    const left = from + UNREAD_MS - Date.now();
    const pause = left <= 0 ? SLOW_POLL_MS : Math.min(Date.now() < until ? START_POLL_MS : START_WAIT_MS, left);
    await new Promise((resolve) => setTimeout(resolve, pause));
    const late = Date.now() >= until;
    const found = await fetchPrCard(context, card, late).catch(() => null);
    if (inFlight.get(key) !== node) return null;
    if (found && (late || found.state !== "open" || found.head_sha !== sha)) return found;
    if (left > 0 && Date.now() - from >= UNREAD_MS) flash(node, UNREAD, "error");
  }
  return null;
}

function confirmRow(
  deps: Deps,
  card: PrCard,
  node: HTMLElement,
  actions: HTMLElement,
  hooks: MergeHooks,
): void {
  const methods = card.merge.methods;
  const key = urlKey(card.url);
  // One confirm step per card while its merge is in flight (2026-09-27).
  if (inFlight.has(key)) return;
  const held = confirming.get(key);
  const chosen = {
    method: held && methods.includes(held.method) ? held.method : startMethod(card),
  };
  const sha = held ? held.sha : card.head_sha;
  const recommended = card.merge.recommended_method;
  const why = card.merge.recommended_reason;
  const keep = () => void confirming.set(key, { method: chosen.method, sha, origin: hooks.origin });
  keep();
  const box = el("div", { class: "pr-confirm", role: "group", "aria-label": "Confirm merge" });
  // The reason leads with "Recommended" only when there is a choice to make.
  if (why) {
    const choice = methods.length > 1 && !!recommended && methods.includes(recommended);
    box.appendChild(
      el(
        "p",
        { class: "pr-confirm-why" },
        choice ? el("span", { class: "pr-confirm-rec" }, "Recommended") : null,
        choice ? " · " : null,
        why,
      ),
    );
  }
  // One row: the method toggle (only when the repo allows both), then Cancel
  // and the confirm button at its right end; the stylesheet wraps it to two
  // rows on a phone. The buttons come first, so the toggle's handler only
  // ever calls what is already declared (review, 2026-10-14).
  let picker: HTMLElement | null = null;
  const cancel = () => {
    if (inFlight.has(key)) return;
    const focused = box.contains(document.activeElement);
    const place = box.parentElement;
    confirming.delete(key);
    box.remove();
    actions.hidden = false;
    // The question had the focus: the button that asked it takes it back.
    if (!focused) return;
    const asked = '[data-merge], [data-focus$=":merge"]';
    for (const near of [actions, node, place]) {
      const ask = [...(near?.querySelectorAll<HTMLElement>(asked) ?? [])].find((found) => !found.closest("[hidden]"));
      if (ask) return ask.focus({ preventScroll: true });
    }
  };
  box.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || inFlight.has(key)) return;
    event.preventDefault();
    event.stopPropagation();
    cancelButton.click();
  });
  const cancelButton = button("Cancel", { onClick: cancel });
  const go = button("", {
    kind: "primary",
    onClick: async () => {
      // One POST per card: the button is off while it runs, and a confirm
      // step drawn by a re-render meanwhile cannot send a second.
      if (inFlight.has(key)) return;
      inFlight.set(key, node);
      // The method is sent: changing it or cancelling now would relabel the
      // button or reopen Merge under a merge already on its way.
      for (const input of picker?.querySelectorAll("input") ?? []) input.disabled = true;
      cancelButton.disabled = true;
      hooks.started?.();
      let result: MergeResult;
      /** The merge did not happen: Merge comes back on *fresh*, with *words* on it. */
      const failed = (words: string, fresh?: PrCard) => {
        inFlight.delete(key);
        cancel();
        node.querySelector(":scope > .flash")?.remove();
        let target = node.isConnected ? node : (hooks.place?.() ?? node);
        if (fresh) {
          const rebuilt = hooks.rebuild(fresh);
          target.replaceWith(rebuilt);
          target = rebuilt;
        }
        flash(target, words, "error");
        hooks.again?.();
      };
      try {
        result = await mergePr(deps.context, { ...card, head_sha: sha }, chosen.method);
      } catch (error) {
        // A refused merge (gate shut, head moved) carries the fresh card.
        if (mergeRefused(error)) return failed(`Not merged: ${describeError(error)}`, freshOf(error));
        const found = await askGitHub(deps.context, card, sha, node);
        if (!found) return;
        if (found.state !== "merged") {
          failed(found.state === "open" && found.head_sha === sha ? "Not merged: GitHub still shows it open." : `Not merged. ${closedWords(found, sha)}`, found);
          await deps.refresh(true).catch(() => undefined);
          return;
        }
        node.querySelector(":scope > .flash")?.remove();
        result = { merged: true, repo: card.repo, number: card.number, method: chosen.method, sha: null, message: "", session: null };
      }
      // From here on it is merged: nothing below may say otherwise, and the lists are read again whatever happens.
      inFlight.delete(key);
      confirming.delete(key);
      forgetDoneNotes(card);
      merged.set(key, { card, result, origin: hooks.origin });
      tombstones.set(key, Date.now());
      announce(`Merged ${card.repo}#${card.number}.`);
      try {
        hooks.onMerged?.();
        node.replaceWith(hooks.merged?.(card, result) ?? mergedCard(deps, card, result));
        noteMerged(card);
      } finally {
        await deps.refresh(true).catch(() => undefined);
      }
    },
  });
  go.disabled = hooks.waiting ?? false;
  if (hooks.waiting) go.setAttribute("aria-busy", "true");
  // The button follows the chosen method and `say` is its label's one writer;
  // a long branch name is cut by the stylesheet, so the title keeps it whole.
  const say = () => {
    const label = confirmLabel(chosen.method, card.base_ref);
    go.textContent = label;
    go.title = label;
  };
  say();
  if (methods.length > 1) {
    picker = el("div", { class: "pr-methods", role: "radiogroup", "aria-label": "Method" });
    for (const method of methods) {
      // The label wraps its input, so no id and no `for`: two cards with the
      // same number in different repos cannot check each other's radio.
      const input = el("input", {
        type: "radio",
        name: `method-${card.repo}-${card.number}`,
        value: method,
        checked: method === chosen.method,
      });
      input.addEventListener("change", () => {
        if (inFlight.has(key)) return;
        chosen.method = method;
        keep();
        say();
      });
      picker.appendChild(
        el(
          "label",
          { class: "pr-method", title: method === recommended && why ? why : undefined },
          input,
          checkIcon(),
          el("span", { class: "pr-method-text" }, METHOD_SHORT[method]),
        ),
      );
    }
  }
  box.appendChild(el("div", { class: "actions pr-confirm-row" }, picker, cancelButton, go));
  actions.hidden = true;
  node.appendChild(box);
}

/**
 * The card's one status row: chips or the outcome, the reason, then the
 * `.actions` at the right end (style.css `.pr-status`). It wraps only when the
 * card is too narrow; the confirm step still opens under it.
 */
export function statusRow(...parts: (HTMLElement | null)[]): HTMLElement {
  const row = el("div", { class: "pr-status" });
  for (const part of parts) if (part) row.appendChild(part);
  return row;
}

/** The line that says why Merge is off, or null when it is live. */
export function mergeWhy(card: PrCard): HTMLElement | null {
  if (card.merge.allowed || !card.merge.reason) return null;
  return el("p", { class: "pr-why" }, card.merge.reason);
}

/**
 * The Merge button: live when the server's gate is open, else disabled with the
 * reason as its title. A tap opens the confirm step under *actions* in *node*.
 */
export function mergeButton(
  deps: Deps,
  card: PrCard,
  node: HTMLElement,
  actions: HTMLElement,
  hooks: MergeHooks,
): HTMLButtonElement {
  const ask = button("Merge", {
    kind: "primary",
    disabled: !card.merge.allowed,
    title: card.merge.allowed
      ? `Merge #${card.number} (asks to confirm first)`
      : (card.merge.reason ?? "Merge is off"),
    onClick: () => {
      if (inFlight.has(urlKey(card.url))) return;
      openConfirm(card, hooks.origin);
      confirmRow(deps, card, node, actions, hooks);
    },
  });
  ask.dataset.merge = "";
  return ask;
}

/**
 * Reopen a confirm step the 20-second re-render closed. One asked on another commit, or on a pull request that
 * is a draft or closed now, closes and says so; one whose gate shut is forgotten. Another section's question is
 * left alone. Call once *actions* is the last child of *node*.
 */
export function keepConfirm(
  deps: Deps,
  card: PrCard,
  node: HTMLElement,
  actions: HTMLElement,
  hooks: MergeHooks,
): void {
  const key = urlKey(card.url);
  const held = confirming.get(key);
  if (held?.origin !== hooks.origin) return;
  const words = closedWords(card, held.sha);
  if (!words && card.merge.allowed) return confirmRow(deps, card, node, actions, hooks);
  confirming.delete(key);
  if (!words) return;
  if (hooks.closed) hooks.closed(words);
  else flash(node, words, "info");
}

/**
 * Review details (2026-10-23), the receipt's opened view on the dashboard card:
 * the size of the change, the description as text, and the AE compliance report
 * with its verdict and whether it covers the current head. The report is read
 * only when the section is opened, and a failed read says so with Retry. Open
 * state survives the 20-second redraw by the card's URL.
 */
const detailsOpen = new Set<string>();
/** The last compliance answer per card, so a redraw does not read it again. */
const complianceHeld = new Map<string, ComplianceReport | null>();
const complianceReading = new Set<string>();

/** Open a card's Review details from outside, before its next draw. */
export function markDetailsOpen(url: string): void {
  detailsOpen.add(urlKey(url));
}

export function detailsRow(deps: Deps, card: PrCard): HTMLElement | null {
  if (card.state !== "open") return null;
  const key = urlKey(card.url);
  const box = el("details", { class: "pr-details" }) as HTMLDetailsElement;
  box.open = detailsOpen.has(key);
  const content = el("div", { class: "pr-details-body" });
  box.append(el("summary", {}, "Review details"), content);
  const size = [
    card.changed_files !== undefined ? `${card.changed_files} files` : null,
    card.additions !== undefined ? `+${card.additions}` : null,
    card.deletions !== undefined ? `-${card.deletions}` : null,
  ].filter((part) => part !== null);
  if (size.length > 0) content.appendChild(el("p", { class: "meta" }, size.join(" · ")));
  content.appendChild(
    card.body
      ? el("pre", { class: "pr-description" }, card.body)
      : el("p", { class: "meta" }, "No description."),
  );
  const report = el("div", { class: "pr-compliance" });
  const show = (found: ComplianceReport | null) => {
    if (!found) {
      report.replaceChildren(el("p", { class: "meta" }, "No compliance review posted."));
      return;
    }
    const covers =
      found.revision === "current"
        ? "covers the current head"
        : found.revision === "stale"
          ? "is for an older head"
          : "head not stated";
    report.replaceChildren(
      el(
        "p",
        { class: `pr-verdict pr-verdict-${found.verdict}` },
        `Compliance: ${found.verdict}, ${covers}`,
      ),
      el("pre", { class: "pr-description" }, found.body),
    );
  };
  content.appendChild(report);
  const load = async (fresh: boolean) => {
    // One read per card at a time; the 20-second redraw reuses the last answer.
    if (complianceReading.has(key)) return;
    complianceReading.add(key);
    report.replaceChildren(el("p", { class: "meta" }, "Reading the compliance review."));
    try {
      const { report: found } = await fetchCompliance(deps.context, card, fresh);
      complianceHeld.set(key, found);
      show(found);
    } catch (error) {
      report.replaceChildren(
        el("p", { class: "pr-why" }, `Compliance review not read: ${describeError(error)}`),
        button("Retry", { onClick: () => void load(true) }),
      );
    } finally {
      complianceReading.delete(key);
    }
  };
  const ensure = () => {
    if (complianceHeld.has(key)) show(complianceHeld.get(key) ?? null);
    else void load(false);
  };
  box.addEventListener("toggle", () => {
    if (box.open) {
      detailsOpen.add(key);
      ensure();
    } else detailsOpen.delete(key);
  });
  if (box.open) ensure();
  return box;
}

/** The drawn card for *url*, after a redraw replaced the node a request started from. */
function cardFor(url: string): HTMLElement | null {
  return (
    [...document.querySelectorAll<HTMLElement>("article[data-pr]")].find(
      (node) => node.dataset.pr === url,
    ) ?? null
  );
}

/** The refusal's fresh card, when the server sent one. */
function freshOf(error: unknown): PrCard | undefined {
  return error instanceof AeRequestError
    ? (error.body as { error?: { card?: PrCard } } | null)?.error?.card
    : undefined;
}

/**
 * Mark ready (a draft) and Update branch (behind its base), the dock's two
 * pull request actions, on the dashboard's cards too (2026-10-23). Each posts
 * the head the card showed; a refusal that carries a fresh card redraws the
 * card from it. Empty for a merged, closed or already-ready card.
 */
export function stateButtons(
  deps: Deps,
  card: PrCard,
  node: HTMLElement,
  hooks: MergeHooks,
): HTMLButtonElement[] {
  if (card.state !== "open") return [];
  const out: HTMLButtonElement[] = [];
  const failWith = (error: unknown, label: string) => {
    const fresh = freshOf(error);
    // A redraw may have replaced the card while the request ran.
    let target = node.isConnected ? node : (hooks.place?.() ?? cardFor(card.url) ?? node);
    if (fresh) {
      const rebuilt = hooks.rebuild(fresh);
      target.replaceWith(rebuilt);
      target = rebuilt;
    }
    flash(target, `${label}: ${describeError(error)}`, "error");
    hooks.again?.();
  };
  if (card.draft) {
    out.push(
      button("Mark ready for review", {
        title: "Open this draft for review; it does not merge",
        onClick: async (pressed) => {
          pressed.disabled = true;
          try {
            const fresh = await markReadyPr(deps.context, card);
            announce(`${card.repo}#${card.number} is ready for review.`);
            node.replaceWith(hooks.rebuild(fresh));
          } catch (error) {
            pressed.disabled = false;
            failWith(error, "Not marked ready");
          }
        },
      }),
    );
  }
  if (card.update_branch?.allowed) {
    const key = urlKey(card.url);
    const title = "Merge the base into this branch at the head the card showed";
    // Every drawn copy of the button follows the one request.
    const mark = (nodes: Iterable<HTMLButtonElement>) => {
      for (const update of nodes) {
        const on = updating.has(key);
        update.disabled = on;
        update.title = on ? "The branch update is on its way" : title;
        update.setAttribute("aria-busy", String(on));
      }
    };
    const update = button("Update branch", {
      onClick: async () => {
        if (updating.has(key)) return;
        updating.add(key);
        const all = () => [...document.querySelectorAll<HTMLButtonElement>("button[data-update]")].filter((found) => found.dataset.update === key);
        mark([update, ...all()]);
        try {
          await updateBranchPr(deps.context, card);
          // Accepted: the toast survives the redraw; a failed refresh is not a failed update.
          announce(`Branch update for ${card.repo}#${card.number} is waiting for GitHub.`);
          await deps.refresh(true).catch(() => undefined);
          updating.delete(key);
          hooks.again?.();
        } catch (error) {
          updating.delete(key);
          failWith(error, "Branch not updated");
        }
        mark([update, ...all()]);
      },
    });
    update.dataset.update = key;
    mark([update]);
    out.push(update);
  }
  return out;
}

/** One pull request's card; the Dashboard and its tests build it the same way. */
export function prCard(deps: Deps, card: PrCard): HTMLElement {
  const live = mergingNode(card.url);
  if (live) return live;
  const hooks: MergeHooks = {
    origin: "prs",
    rebuild: (fresh) => prCard(deps, { ...fresh, sessions: card.sessions }),
  };
  // The left border follows the state: purple once merged, the plain border
  // when closed, and the CI colour only while the pull request is open.
  const border =
    card.state === "merged"
      ? " card-pr-merged"
      : card.state === "open"
        ? ` card-ci-${card.ci.state}`
        : "";
  const node = el("article", { class: `card card-pr${border}`, "data-pr": card.url });
  node.appendChild(
    el(
      "div",
      { class: "card-head" },
      pullIcon(card.draft, card.state),
      el("h3", { class: "card-title pull-title", title: card.title }, card.title),
    ),
  );
  node.appendChild(
    el(
      "p",
      { class: "card-sub" },
      el("span", { class: "repo" }, `${card.repo}#${card.number}`),
      card.head_ref ? el("code", { class: "pr-branch" }, card.head_ref) : null,
    ),
  );
  const sessions = sessionLinks(deps, card.sessions ?? []);
  if (sessions) node.appendChild(sessions);
  // A merged or closed card (a refused merge's fresh card) says so and has
  // no Merge to offer.
  const open = card.state === "open";
  const actions = el("div", { class: "actions" });
  if (open) actions.append(...stateButtons(deps, card, node, hooks));
  if (open) actions.appendChild(mergeButton(deps, card, node, actions, hooks));
  actions.append(...linkButtons(deps.context, card.url, node));
  node.appendChild(statusRow(statusLead(card), open ? mergeWhy(card) : null, actions));
  const details = detailsRow(deps, card);
  if (details) node.appendChild(details);
  keepConfirm(deps, card, node, actions, hooks);
  return node;
}

/** The Open PRs section: merged cards first, then open ones newest first. */
export function renderPrsSection(host: HTMLElement, view: PrsView, deps: Deps): void {
  // A pull request merged from this page (either section) is not open, even
  // while the server's 60-second cache still lists it, so it cannot hold back
  // the review offer on its session's last merge (2026-09-25).
  noteOpenPrs(
    view.data?.configured
      ? { ...view.data, items: view.data.items.filter((card) => !wasMerged(card.url)) }
      : view.data,
  );
  const data = view.data;
  const done = mergedCards(deps, "prs");
  if (!data) {
    const node = section(SECTION_ID, "Open PRs");
    body(node).append(
      ...done,
      view.error
        ? notice(`Pull requests could not be read: ${describeError(view.error)}`, "error")
        : empty("Loading."),
    );
    replaceChildren(host, [node]);
    return;
  }
  if (!data.configured) {
    const node = section(SECTION_ID, "Open PRs", "off");
    body(node).appendChild(
      el(
        "p",
        { class: "meta ym-off" },
        'Off: the server has no GitHub token (deploy/README.md, "The GitHub token").',
      ),
    );
    replaceChildren(host, [node]);
    return;
  }
  const open = data.items.filter((card) => !wasMerged(card.url));
  const count =
    open.length === 0 && (done.length > 0 || data.errors.length > 0) ? "0" : open.length;
  const node = section(SECTION_ID, "Open PRs", count);
  const target = body(node);
  if (view.error) {
    target.appendChild(
      notice(`Showing the last answer; the refresh failed: ${describeError(view.error)}`, "error"),
    );
  }
  if (done.length > 0 || open.length > 0) {
    const cards = el("div", { class: "cards" });
    cards.append(...done, ...open.map((card) => prCard(deps, card)));
    target.appendChild(cards);
  } else {
    target.appendChild(empty("No open pull requests in any session."));
  }
  // Pull requests GitHub would not show are worth a line each; a session whose
  // runner and host are both asleep is not (it is most of them, most days).
  for (const error of data.errors) {
    if (error.url) target.appendChild(notice(`${error.url}: ${error.message}`, "error"));
  }
  replaceChildren(host, [node]);
}
