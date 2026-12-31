// The Social tab's summary line (2026-12-11, Social tab round 2, the approved v4-a mockup): one slim line of
// chips at the top of the tab, above Needs you: This week, Promoted, Streak, Comments, Next stream, Shorts.
//
// Why: the Social card's four stat tiles took a tall band of the tab for four numbers, and the schedule and
// the Shorts card had no number on the tab's first screen. One line now carries all six, and the Social card
// drops its tiles on this tab (style.css; where the card shows elsewhere it keeps them).
//
// No read of its own: the Social card (social.ts), the schedule (livestreams/card.ts) and the Shorts card
// (shorts/card.ts) push what they already read into this module's store, and the line redraws from it. A
// source that failed, has not loaded or is not set up shows a dash, never its last number. Each chip is text,
// except Comments, which keeps the Social card's tile action: it opens the full view's Comments tab.

import type { SocialComments, SocialView } from "./api";
import type { StageHooks } from "./socialView";
import { cardHidden, cardOff, onCardState } from "./cardState";
import { el } from "./dom";
import { type LivestreamsAnswer, isOff as streamsOff, shortDate, shownGuest, type Slot } from "./livestreams/model";
import { isOff as shortsOff, type ShortsAnswer, type Tracker } from "./shorts/model";
import { commentsTileText } from "./socialComments";

export const DASH = "–";

export interface SocialSource {
  view: SocialView | null;
  error: unknown;
  comments: SocialComments | null;
  commentsError: unknown;
  /** Opens the full Social view's Comments tab; null while the card has no view to open. */
  openComments: ((opener: HTMLElement) => void) | null;
  /** Draws the full Social view inside the Social tab's stage (2026-12-21); missing until the posts are read. */
  mountStage?: ((stage: StageHooks) => void) | null;
  /** The card's last action note (a failed Posted, an Open that needs a look); a new object each time. */
  note?: { text: string; tone: "error" | "info" } | null;
  /** The card's "Did you post it?" follow-up after Open, built fresh for the Social tab's left list. */
  banner?: (() => HTMLElement | null) | null;
}

export interface StreamsSource {
  answer: LivestreamsAnswer | null;
  error: unknown;
}

export interface ShortsSource {
  answer: ShortsAnswer | Tracker | null;
  error: unknown;
}

export interface SummaryState {
  social: SocialSource;
  streams: StreamsSource;
  shorts: ShortsSource;
}

export type ChipTone = "ok" | "warn" | "hot" | "";

export interface Chip {
  id: "week" | "promoted" | "streak" | "comments" | "stream" | "shorts";
  label: string;
  value: string;
  note: string;
  tone: ChipTone;
  /** Why a chip shows a dash: the tooltip. */
  title?: string;
}

const EMPTY_SOCIAL: SocialSource = { view: null, error: null, comments: null, commentsError: null, openComments: null };

let state: SummaryState = { social: EMPTY_SOCIAL, streams: { answer: null, error: null }, shorts: { answer: null, error: null } };
const listeners = new Set<() => void>();

const changed = (): void => {
  for (const listener of [...listeners]) listener();
};

export function setSummarySocial(next: SocialSource): void {
  state = { ...state, social: next };
  changed();
}

export function setSummaryStreams(next: StreamsSource): void {
  state = { ...state, streams: next };
  changed();
}

export function setSummaryShorts(next: ShortsSource): void {
  state = { ...state, shorts: next };
  changed();
}

export const getSummary = (): SummaryState => state;

/** Call *listener* on every change to the store (the Social tab's calendar, 2026-12-19); returns the stop. */
export function onSummary(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Forget every source (a test, or the page going away). */
export function resetSummary(): void {
  state = { social: EMPTY_SOCIAL, streams: { answer: null, error: null }, shorts: { answer: null, error: null } };
  changed();
}

/** The card each chip reads from: a card hidden in the Cards panel never activates, so it never reports. */
const CHIP_CARD: Record<Chip["id"], string> = {
  week: "social",
  promoted: "social",
  streak: "social",
  comments: "social",
  stream: "livestreams",
  shorts: "shorts_related",
};

const dash = (id: Chip["id"], label: string, error: unknown, off = false): Chip => ({
  id,
  label,
  value: DASH,
  note: "",
  tone: "",
  title: cardHidden(CHIP_CARD[id]) ? "Card hidden" : off || cardOff(CHIP_CARD[id]) ? "Not set up" : error ? "Could not be read" : "Reading",
});

/**
 * A read that failed, or an answer that carries its own `error` (review round 1, 2026-12-11): the schedule
 * and Shorts routes answer 200 with the last good data and an error beside it, and a chip must not show
 * that cached number as current.
 */
function failed(source: { answer: object | null; error: unknown }): unknown {
  if (source.error) return source.error;
  const own = source.answer && "error" in source.answer ? source.answer.error : null;
  return typeof own === "string" && own.trim() ? own : null;
}

/** The next stream that is still on: the first slot from today on that is not skipped, by date. */
export function nextStream(slots: readonly Slot[]): Slot | null {
  const coming = slots.filter((slot) => slot.days >= 0 && slot.state !== "skipped" && slot.state !== "done");
  coming.sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
  return coming[0] ?? null;
}

/** The six chips for *s*, in the mockup's order. */
export function summaryChips(s: SummaryState): Chip[] {
  const out: Chip[] = [];
  const { view, error } = s.social;
  // A failed read keeps the card's last view on screen there; here it is a dash.
  const score = view && !error ? view.score : null;
  if (!score) {
    out.push(dash("week", "This week", error), dash("promoted", "Promoted", error), dash("streak", "Streak", error));
  } else {
    const paced = score.first_week || score.on_pace;
    out.push(
      {
        id: "week",
        label: "This week",
        value: `${score.week_posted} of ${score.week_target}`,
        note: score.first_week ? "first week" : score.on_pace ? "on pace" : "behind",
        tone: paced ? "ok" : "warn",
      },
      {
        id: "promoted",
        label: "Promoted",
        value: `${score.promoted} of ${score.promoted_of}`,
        note: "",
        tone: score.missed > 0 ? "warn" : "ok",
      },
      {
        id: "streak",
        label: "Streak",
        value: `${score.streak} wk`,
        note: "",
        tone: score.first_week || score.week_posted >= score.week_target ? "ok" : "warn",
      },
    );
  }
  const { comments, commentsError } = s.social;
  if (!comments || commentsError) out.push(dash("comments", "Comments", commentsError));
  else {
    const text = commentsTileText(comments, null);
    out.push({ id: "comments", label: "Comments", value: text.value, note: text.note, tone: text.hot ? "hot" : "" });
  }
  const streams = s.streams;
  const streamsFailed = failed(streams);
  if (!streams.answer || streamsFailed || streamsOff(streams.answer)) out.push(dash("stream", "Next stream", streamsFailed, streamsOff(streams.answer)));
  else {
    const next = nextStream(streams.answer.slots ?? []);
    out.push(
      next
        ? { id: "stream", label: "Next stream", value: `${next.weekday ? `${next.weekday} ` : ""}${shortDate(next.date)}`, note: shownGuest(next).text, tone: "" }
        : { id: "stream", label: "Next stream", value: "None", note: "planned", tone: "" },
    );
  }
  const shorts = s.shorts;
  const shortsFailed = failed(shorts);
  if (!shorts.answer || shortsFailed || shortsOff(shorts.answer as ShortsAnswer)) out.push(dash("shorts", "Shorts", shortsFailed, shortsOff(shorts.answer as ShortsAnswer)));
  else {
    const ready = (shorts.answer as Tracker).counts?.ready ?? 0;
    out.push({ id: "shorts", label: "Shorts", value: `${ready} ready`, note: "to link", tone: ready ? "warn" : "ok" });
  }
  return out;
}

function chipNode(chip: Chip, s: SummaryState): HTMLElement {
  const tone = chip.tone ? ` is-${chip.tone}` : "";
  const parts = [el("span", { class: "soc-sum-l" }, chip.label), el("b", { class: "soc-sum-v" }, chip.value), chip.note ? el("span", { class: "soc-sum-n" }, chip.note) : null];
  const open = s.social.openComments;
  if (chip.id === "comments" && open && chip.value !== DASH) {
    const node = el(
      "button",
      {
        type: "button",
        class: `soc-sum-k soc-sum-btn${tone}`,
        "data-chip": chip.id,
        title: "Open the YouTube comments waiting for a reply",
        "aria-label": `Comments: ${chip.value} ${chip.note}. Open the Comments tab`,
      },
      ...parts,
    );
    node.addEventListener("click", () => open(node));
    return node;
  }
  return el("span", { class: `soc-sum-k${tone}`, "data-chip": chip.id, title: chip.title }, ...parts);
}

/** Draw the line into *host* and keep it current; returns the stop. */
export function mountSummary(host: HTMLElement): () => void {
  host.classList.add("soc-sum");
  host.setAttribute("role", "group");
  host.setAttribute("aria-label", "Social summary");
  const draw = (): void => {
    const s = getSummary();
    // A redraw keeps the focus on the Comments chip when it had it.
    const focused = document.activeElement instanceof HTMLElement && host.contains(document.activeElement) ? document.activeElement.dataset.chip : undefined;
    host.replaceChildren(...summaryChips(s).map((chip) => chipNode(chip, s)));
    if (focused) host.querySelector<HTMLElement>(`button[data-chip="${focused}"]`)?.focus({ preventScroll: true });
  };
  draw();
  listeners.add(draw);
  // Hiding or turning off a card in the Cards panel changes a dash's tooltip.
  const stopCards = onCardState(draw);
  return () => {
    listeners.delete(draw);
    stopCards();
  };
}
