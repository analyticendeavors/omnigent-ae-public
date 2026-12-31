// The Shorts "Related video" tracker's drawing and controller (2026-12-10, the Social tab), as the approved
// option B mockup shows it: one group per episode, its Shorts beneath.
//
// Each episode's header carries its channel, id and title, when it goes public (or "public now"), its status
// pill, Copy desktop prompt (the server's prompt for its ready Shorts) and, with two or more ready, Mark all
// linked (a tick on each, one by one). Each Short row has the tick (linked, confirmed by a person; fixed when
// the job saw the episode on YouTube), its id and title, its status, and Change episode. Waiting episodes past the first three
// fold into "N more episodes"; episodes public before the first Studio run fold into Backlog (closed, with one
// prompt for the whole group); Shorts with no episode into "No full video yet"; fully linked ones into Linked.
// Paste result takes the table the desktop run answers with and shows what was applied and what was skipped.
//
// Round 3 (2026-12-17, vote 1A and 2A): the episode's title leads its group on a band in the channel's colour,
// marked "Full video", and its Shorts branch off beneath it. A Short no run can link (the Not offered, Not
// linkable and No full video yet folds) has Dismiss: the server leaves it out for good, and Undo stays in its fold
// until the page is left.
//
// 2026-12-29 (vote shorts-unmatched-r1, 1A): the fold was "Unmatched", and nothing said why a Short was in it. Each
// of its rows now says why, a ticked one asks for a look at its link and comes first, and Pick full video and
// Dismiss keep their columns whatever the row holds.
//
// There are no Open buttons: the OmniGent host does not admit Studio links, so the prompt carries them as
// text and this page offers Copy only. Every title is set as a text node. Round 2 (2026-12-11, v2-a): each
// Short id and episode id is a link to its YouTube page (idLink), opened through the adapter as the schedule's
// YouTube link is, since the Admin Center's frame cannot open a window itself.
//
// Writes: a tick changes at once and rolls back with a message on that Short if the server refuses. One write
// is out at a time. A list read started before the latest write began (or while one is out) is dropped, so a
// slow poll can never undo a newer write; the write's own answer carries the fresh tracker. An off answer
// drops everything and invalidates answers still out.
//
// Layout follows the container's width live (a ResizeObserver): below PHONE_PX the header and rows stack as on
// the phone mockup.

import { el } from "../dom";
import { clipboardIcon, clockIcon, closeIcon, copyIcon, pencilIcon, tallVideoIcon, wideVideoIcon } from "../icons";
import {
  type Adapter,
  appliedText,
  isVideoId,
  applyTick,
  backlogText,
  backStatus,
  canTick,
  type ChannelFilter,
  channelWord,
  choiceText,
  forChannel,
  confirmedText,
  confirmedTitle,
  countdownText,
  type Episode,
  episodeChoices,
  episodeIdFrom,
  failText,
  findShort,
  GUESS_TITLE,
  isOff,
  isSeeded,
  type Layout,
  layoutOf,
  linkedText,
  markedText,
  moreText,
  NOT_LINKABLE_REASON,
  noVideoReason,
  orderNoVideo,
  pillOf,
  readyCount,
  type ResultAnswer,
  type Short,
  type ShortsAnswer,
  skippedLine,
  statusWord,
  type Tracker,
  triedText,
  utcText,
  whenText,
  worstOf,
} from "./model";

/** Below this container width the header and the rows stack, as on the phone mockup. */
export const PHONE_PX = 860;

export type Mode = "wide" | "phone";
export const modeFor = (width: number): Mode => (width >= PHONE_PX ? "wide" : "phone");

/** The video list's choice that means "paste an id or link". */
const OTHER = "__other";
/** Why a waiting Short cannot be ticked. */
const NOT_YET = "Off until its episode is public: Studio offers it only then";

export const NOTE = "Studio offers only public videos, so a Short links once its episode is public. A tick is a person's confirmation; \"seen on YouTube\" means the Short's public page already shows its episode.";

type Fold = "more" | "backlog" | "unmatched" | "linked" | "offered" | "linkable";

export interface Tracking {
  /** The tracker's own element. */
  root: HTMLElement;
  /** The header's count pills and Paste result button, for the card to place beside its title. */
  counts: HTMLElement;
  pasteButton: HTMLButtonElement;
  /** A token for a list read about to start; pass it back to setList with the answer. */
  readToken(): number;
  /**
   * A new list answer (or the failure of a read, with the last good answer kept). Returns false when the
   * answer was dropped because a write began after the read did. An off answer clears everything.
   */
  setList(answer: ShortsAnswer | null, error: string | null, token?: number): boolean;
  /** The tracker as drawn (with any change still out), or null. */
  current(): Tracker | null;
  setWidth(width: number): void;
  /** One channel's episodes and counts, or all. */
  setFilter(filter: ChannelFilter): void;
  /** Scroll to one episode, mark it and focus its first control; "" clears the mark. */
  select(id: string): void;
  stop(): void;
}

export function createTracker(options: { adapter: Adapter; onChange?: () => void }): Tracking {
  const { adapter, onChange } = options;
  const root = el("div", { class: "sr", "data-mode": "wide" });
  const counts = el("span", { class: "sr-cnts" });
  const pasteButton = el("button", { type: "button", class: "btn sr-btn sr-paste-btn", "data-fk": "paste-open", hidden: true, "aria-expanded": "false" });
  pasteButton.append(clipboardIcon(), el("span", {}, "Paste result"));
  const live = el("p", { class: "sr-live", role: "status", "aria-live": "polite" });
  // Each draw replaces the body only; the live region is placed once and never moved, so it is never announced anew.
  const content = el("div", { class: "sr-body" });
  root.append(content, live);

  let tracker: Tracker | null = null;
  let listError: string | null = null;
  let mode: Mode = "wide";
  let filter: ChannelFilter = "all";
  let stopped = false;
  let busy = false;
  /** Bumped by every write: a read started under an older value is dropped. */
  let writeRev = 0;
  /** Bumped by an off answer: every answer started before it is dropped. */
  let epoch = 0;
  /** Episodes a write on this page just linked: they stay open, marked "just applied", until the page reloads. */
  const recent = new Set<string>();
  /** The episode picked in the Social tab's left list or calendar. */
  let marked = "";
  const folds: Record<Fold, boolean> = { more: false, backlog: false, unmatched: false, linked: false, offered: false, linkable: false };
  /** The Shorts dismissed on this page, each with the fold it left: its Undo stays there until the page is left. */
  let gone: Array<{ short: Short; fold: Fold }> = [];
  /** The open editor: *choice* is a video in the list, "" for none yet, or OTHER for a pasted id or link held in *value*. */
  let editing: { short: string; choice: string; value: string; error: string | null; saving: boolean; label?: string } | null = null;
  /**
   * The Paste result panel. *run* names the Apply or Undo that the panel's feedback belongs to; *newly* holds the
   * Shorts this paste linked that were not linked before it (Undo takes back only those).
   */
  let paste: { text: string; busy: boolean; error: string | null; result: ResultAnswer | null; undone: string | null; run: number; newly: string[] } | null = null;
  let pasteRun = 0;
  /** The episode a tick is being saved on: it stays in the open list, and its Copy waits, until the save settles. */
  let tickEpisode: string | null = null;
  /** The episode Mark all linked is saving. */
  let marking: string | null = null;
  /** The last message, and what it belongs to: `short:<id>`, `episode:<id>`, `backlog` or `paste`. */
  let message: { key: string; kind: "ok" | "error"; text: string } | null = null;
  let copyFallback: { key: string; text: string } | null = null;

  /**
   * A Short or episode id as a link to its YouTube page (an id that is not 11 YouTube characters stays text).
   * A Short opens its YouTube Studio edit page (owner rule 2026-12-19); if the host refuses that address it
   * opens the same video's watch page instead, while the href and title still name the Studio page.
   */
  const idLink = (id: string, kind: "short" | "episode", cls: string, title?: string): HTMLElement => {
    if (!isVideoId(id)) return el("span", { class: `sr-mono ${cls}`, title }, id);
    const watch = `https://www.youtube.com/watch?v=${id}`;
    const href = kind === "short" ? `https://studio.youtube.com/video/${id}/edit` : watch;
    const node = el(
      "a",
      {
        class: `sr-mono sr-idlink ${cls}`,
        href,
        target: "_blank",
        rel: "noopener noreferrer",
        title: title ? `${href}\n${title}` : href,
        "aria-label": kind === "short" ? `Open Short ${id} on YouTube` : `Open episode ${id} on YouTube`,
        "data-fk": `${kind}-link:${id}`,
      },
      id,
      el("span", { class: "sr-ne", "aria-hidden": "true" }, "\u2197"),
    );
    node.addEventListener("click", (event) => {
      event.preventDefault();
      const key = `${kind}:${id}`;
      void adapter
        .open(href)
        .catch(() => (href === watch ? Promise.reject(new Error("refused")) : adapter.open(watch)))
        .catch(() => {
          message = { key, kind: "error", text: `Could not open the link from here. Copy it: ${href}` };
          if (!stopped) draw();
        });
    });
    return node;
  };

  pasteButton.addEventListener("click", () => {
    if (paste) closePaste();
    else {
      paste = { text: "", busy: false, error: null, result: null, undone: null, run: 0, newly: [] };
      draw();
      root.querySelector<HTMLTextAreaElement>(".sr-pin")?.focus();
    }
  });

  const closePaste = (): void => {
    paste = null;
    draw();
    pasteButton.focus();
  };

  /** Say *text* once in the one polite live region; drawn messages carry no role, so a redraw says nothing again. */
  const say = (text: string): void => {
    live.textContent = "";
    live.textContent = text;
  };

  /** A write has settled: a read started while it was out is older than its answer, so it is dropped too. */
  const settle = (): void => {
    busy = false;
    writeRev++;
  };

  /** Mark the episodes holding *shorts* as just applied when every Short in them is now linked. */
  const markRecent = (next: Tracker, shorts: readonly string[]): void => {
    for (const episode of next.episodes) {
      if (episode.shorts.some((short) => shorts.includes(short.id)) && worstOf(episode.shorts) === "linked") recent.add(episode.id);
    }
  };

  const tick = (shortId: string): void => {
    if (!tracker || busy) return;
    const found = findShort(tracker, shortId);
    if (!found || !canTick(found.short)) return;
    const linked = found.short.status === "linked" ? null : true;
    const before = tracker;
    const started = epoch;
    busy = true;
    writeRev++;
    message = null;
    copyFallback = null;
    tickEpisode = found.episode?.id ?? null;
    tracker = applyTick(tracker, shortId, linked, backStatus(found.episode));
    draw();
    adapter
      .tick(shortId, linked)
      .then(
        (next) => {
          if (started !== epoch) return;
          tracker = next;
          if (linked) markRecent(next, [shortId]);
          message = { key: `short:${shortId}`, kind: "ok", text: linked ? "Saved: marked linked." : "Saved: tick taken back." };
        },
        (error: unknown) => {
          if (started !== epoch) return;
          tracker = before;
          message = { key: `short:${shortId}`, kind: "error", text: failText(linked ? "the tick" : "taking the tick back", adapter.describe(error)) };
        },
      )
      .finally(() => {
        const episodeId = tickEpisode;
        tickEpisode = null;
        settle();
        if (stopped) return;
        const active = document.activeElement;
        // Focus the user put on a live element outside the tracker stays there (2026-12-11 final review); only
        // focus lost to a redraw, or still on the tracker, comes back.
        const gone = (node: Element | null) => !node || node === document.body || !node.isConnected;
        const inside = !!active && root.contains(active);
        const lostBefore = gone(active);
        draw();
        if (message?.key === `short:${shortId}`) say(message.text);
        const now = document.activeElement;
        // The focus stays on the tick; when a redraw took the tick away (its episode moved to Linked), it goes to
        // that episode's head, else to the next tick that can still be pressed.
        if (lostBefore || (inside && gone(now)) || (now as HTMLElement | null)?.dataset.fk === `tick:${shortId}`) {
          const target =
            root.querySelector<HTMLElement>(`[data-fk="tick:${cssId(shortId)}"]`) ??
            (episodeId ? root.querySelector<HTMLElement>(`[data-episode="${cssId(episodeId)}"] .sr-eh button`) : null) ??
            root.querySelector<HTMLElement>(".sr-box:not([aria-disabled])");
          target?.focus();
        }
      });
  };

  /** Tick every ready Short of the episode, one by one through the tick route; a failure does not stop the rest. */
  const markAll = (episodeId: string): void => {
    if (!tracker || busy) return;
    const shorts = tracker.episodes.find((entry) => entry.id === episodeId)?.shorts.filter((short) => short.status === "ready").map((short) => short.id) ?? [];
    if (shorts.length < 2) return;
    const started = epoch;
    busy = true;
    writeRev++;
    message = null;
    copyFallback = null;
    // As for one tick: the episode stays open and its Copy waits until the saves settle.
    tickEpisode = marking = episodeId;
    draw();
    void (async () => {
      const failed: string[] = [];
      let reason = "";
      for (const short of shorts) {
        try {
          const next = await adapter.tick(short, true);
          if (started !== epoch) return;
          tracker = next;
          draw();
        } catch (error) {
          if (started !== epoch) return;
          failed.push(short);
          reason = adapter.describe(error);
        }
      }
      if (tracker) markRecent(tracker, shorts);
      message = { key: `episode:${episodeId}`, kind: failed.length ? "error" : "ok", text: markedText(shorts.length, failed, reason) };
    })().finally(() => {
      tickEpisode = marking = null;
      settle();
      if (stopped || started !== epoch) return;
      draw();
      if (message) say(message.text);
      // The button goes once fewer than two are ready; the focus then goes to the episode's first tick.
      if (document.activeElement === document.body) {
        const group = `[data-episode="${cssId(episodeId)}"]`;
        (root.querySelector<HTMLElement>(`[data-fk="mark:${cssId(episodeId)}"]`) ?? root.querySelector<HTMLElement>(`${group} .sr-box`))?.focus();
      }
    });
  };

  const saveEpisode = (shortId: string, episode: string | null): void => {
    if (!tracker || busy || !editing) return;
    const started = epoch;
    busy = true;
    writeRev++;
    editing = { ...editing, saving: true, error: null };
    message = null;
    draw();
    adapter
      .episode(shortId, episode)
      .then(
        (next) => {
          if (started !== epoch) return;
          tracker = next;
          editing = null;
          message = {
            key: `short:${shortId}`,
            kind: "ok",
            text: episode ? `Saved: episode ${episode}, stored for this Short only.` : "Saved: back to the job's match.",
          };
        },
        (error: unknown) => {
          if (started !== epoch || !editing) return;
          editing = { ...editing, saving: false, error: failText("the episode", adapter.describe(error)) };
        },
      )
      .finally(() => {
        settle();
        if (stopped) return;
        draw();
        if (message?.key === `short:${shortId}`) say(message.text);
        else if (editing?.error) say(editing.error);
        const back = editing ? (editing.choice === OTHER ? ".sr-inp" : ".sr-sel") : `[data-fk="edit:${cssId(shortId)}"]`;
        root.querySelector<HTMLElement>(back)?.focus();
      });
  };

  /** Retry on a Short Studio did not offer: the server forgets that result and the Short is back in the next prompt. */
  const retry = (shortId: string): void => {
    if (!tracker || busy) return;
    const started = epoch;
    busy = true;
    writeRev++;
    message = null;
    draw();
    adapter
      .retry(shortId)
      .then(
        (next) => {
          if (started !== epoch) return;
          tracker = next;
          message = { key: `short:${shortId}`, kind: "ok", text: "Saved: back in the next prompt." };
        },
        (error: unknown) => {
          if (started !== epoch) return;
          message = { key: `short:${shortId}`, kind: "error", text: failText("the retry", adapter.describe(error)) };
        },
      )
      .finally(() => {
        settle();
        if (stopped) return;
        draw();
        if (message?.key === `short:${shortId}`) say(message.text);
        (root.querySelector<HTMLElement>(`[data-fk="retry:${cssId(shortId)}"]`) ?? root.querySelector<HTMLElement>(`[data-fk="tick:${cssId(shortId)}"]`))?.focus();
      });
  };

  /** Leave a Short out for good (its Undo line takes its place in the fold), or, from Undo, bring it back. */
  const dismiss = (short: Short, fold: Fold, dismissed: true | null): void => {
    if (!tracker || busy) return;
    const started = epoch;
    busy = true;
    writeRev++;
    message = null;
    if (editing?.short === short.id) editing = null;
    draw();
    adapter
      .dismiss(short.id, dismissed)
      .then(
        (next) => {
          if (started !== epoch) return;
          tracker = next;
          gone = gone.filter((entry) => entry.short.id !== short.id);
          if (dismissed) gone.push({ short, fold });
          else message = { key: `short:${short.id}`, kind: "ok", text: "Saved: back in the list." };
        },
        (error: unknown) => {
          if (started !== epoch) return;
          message = { key: `short:${short.id}`, kind: "error", text: failText(dismissed ? "the dismissal" : "the undo", adapter.describe(error)) };
        },
      )
      .finally(() => {
        settle();
        if (stopped) return;
        draw();
        if (message?.key === `short:${short.id}`) say(message.text);
        else if (dismissed && started === epoch) say(goneText(short));
        // The pressed button went with its row: the focus goes to what took its place.
        const at = (fk: string) => root.querySelector<HTMLElement>(`[data-fk="${fk}:${cssId(short.id)}"]`);
        (at("undismiss") ?? at("dismiss") ?? at("edit"))?.focus();
      });
  };

  /** After a paste's result or error: say it, and put the focus on Undo when there is one, else on Close. */
  const pasteOutcome = (run: number): void => {
    if (!paste || paste.run !== run) return;
    const text = paste.error ?? paste.undone ?? (paste.result ? `Applied: ${appliedText(paste.result)}` : null);
    if (text) say(text);
    (root.querySelector<HTMLElement>('[data-fk="paste-undo"]') ?? root.querySelector<HTMLElement>('[data-fk="paste-close"]'))?.focus();
  };

  const applyPaste = (): void => {
    if (!paste || !tracker || busy || !paste.text.trim()) return;
    const text = paste.text;
    const started = epoch;
    const run = ++pasteRun;
    // What was linked before this paste: Undo never takes back an earlier tick or a first-run link.
    const linkedBefore = new Set([...tracker.episodes.flatMap((episode) => episode.shorts), ...(tracker.unmatched ?? [])].filter((short) => short.status === "linked").map((short) => short.id));
    busy = true;
    writeRev++;
    paste = { ...paste, busy: true, error: null, result: null, undone: null, run, newly: [] };
    draw();
    adapter
      .result(text)
      .then(
        (answer) => {
          if (started !== epoch) return;
          // The answer is the tracker after the write, kept even when the panel was closed meanwhile.
          tracker = answer.tracker;
          const applied = answer.applied ?? [];
          const newly = applied.filter((row) => row.result === "linked" && !linkedBefore.has(row.short)).map((row) => row.short);
          markRecent(answer.tracker, newly);
          if (paste?.run === run) paste = { ...paste, busy: false, newly, result: { tracker: answer.tracker, applied, skipped: answer.skipped ?? [] } };
        },
        (error: unknown) => {
          if (started !== epoch || paste?.run !== run) return;
          paste = { ...paste, busy: false, error: `Could not apply the result: ${adapter.describe(error)}. Nothing changed; try again.` };
        },
      )
      .finally(() => {
        settle();
        if (stopped) return;
        draw();
        pasteOutcome(run);
      });
  };

  /** Undo takes back, one by one, the ticks the pasted result set. */
  const undoPaste = (): void => {
    if (!paste || !paste.result || busy) return;
    const shorts = paste.newly;
    if (!shorts.length) return;
    const started = epoch;
    const run = ++pasteRun;
    busy = true;
    writeRev++;
    paste = { ...paste, busy: true, error: null, run };
    draw();
    void (async () => {
      const failed: string[] = [];
      // Each id leaves the undo set as its undo succeeds, so a retry touches only what is still pending, never a
      // Short undone here and then ticked again by hand (2026-12-11 final review).
      const left: string[] = [];
      const done: string[] = [];
      for (const short of shorts) {
        try {
          const next = await adapter.tick(short, null);
          if (started !== epoch) return;
          tracker = next;
          done.push(short);
        } catch (error) {
          left.push(short);
          failed.push(`${short} (${adapter.describe(error)})`);
        }
      }
      if (started !== epoch) return;
      for (const short of done) {
        const found = tracker ? findShort(tracker, short) : null;
        if (found?.episode) recent.delete(found.episode.id);
      }
      if (paste?.run !== run) return;
      paste = failed.length
        ? { ...paste, busy: false, newly: left, error: `Could not take back ${failed.join(", ")}. The others are back as they were.` }
        : { ...paste, busy: false, newly: left, undone: `Undone: ${shorts.length} tick${shorts.length === 1 ? "" : "s"} taken back.` };
    })().finally(() => {
      settle();
      if (stopped) return;
      draw();
      pasteOutcome(run);
    });
  };

  const copy = (key: string, text: string, what: string): void => {
    copyFallback = null;
    // A refused or failed copy shows the prompt to copy by hand and says so once (a rejection too, 2026-12-11).
    const refused = (): void => {
      message = { key, kind: "error", text: `Could not copy here. Select the prompt below and copy it.` };
      copyFallback = { key, text };
    };
    void adapter
      .copy(text)
      .then(
        (ok) => {
          if (ok) message = { key, kind: "ok", text: `${what} copied. Paste it into Claude Code on the desktop.` };
          else refused();
        },
        () => refused(),
      )
      .then(() => {
        if (stopped) return;
        draw();
        if (message) say(message.text);
      });
  };

  const openEdit = (short: Short, episode: Episode | null): void => {
    if (busy) return;
    const listed = tracker?.episodes.some((entry) => entry.id === episode?.id) ?? false;
    // A Short with no full video opens on "Choose a full video" (""), which saves nothing.
    editing = { short: short.id, choice: !episode ? "" : listed ? episode.id : OTHER, value: "", error: null, saving: false };
    message = null;
    draw();
    root.querySelector<HTMLElement>(".sr-sel")?.focus();
  };

  const closeEdit = (shortId: string): void => {
    editing = null;
    draw();
    root.querySelector<HTMLElement>(`[data-fk="edit:${cssId(shortId)}"]`)?.focus();
  };

  // ── nodes ─────────────────────────────────────────────────────────────────

  const messageNode = (key: string): HTMLElement | null => {
    if (!message || message.key !== key) return null;
    return el("p", { class: `sr-msg is-${message.kind}` }, message.text);
  };

  const fallbackNode = (key: string): HTMLElement | null => {
    if (!copyFallback || copyFallback.key !== key) return null;
    const area = el("textarea", { class: "sr-fallback", readonly: true, rows: "8", "aria-label": "The desktop prompt, to select and copy" });
    area.value = copyFallback.text;
    return area;
  };

  const copyButton = (key: string, text: string, n: number, fk: string, waiting = false): HTMLButtonElement => {
    // While a tick on the episode is being saved the prompt may be about to change, so Copy waits for the save.
    const node = el("button", {
      type: "button",
      class: "btn btn-primary sr-btn sr-copy",
      "data-fk": fk,
      "aria-disabled": waiting ? "true" : undefined,
      title: waiting ? "Waiting for the tick to save" : undefined,
    });
    node.append(copyIcon(), el("span", {}, n ? `Copy desktop prompt (${n})` : "Copy desktop prompt"));
    node.addEventListener("click", () => {
      if (!waiting) copy(key, text, "Prompt");
    });
    return node;
  };

  const chanNode = (channel: string): HTMLElement => {
    const word = channelWord(channel);
    return el("span", { class: `sr-chan sr-c-${word.toLowerCase()}`, title: word === "YT" ? "Another channel" : undefined }, word);
  };

  /** One Short's row. *fold* is set in the folds of Shorts no run can link, where a row can be dismissed. */
  const shortRow = (short: Short, episode: Episode, fold?: Fold): HTMLElement[] => {
    const on = short.status === "linked";
    const able = canTick(short) && !busy;
    const box = el("button", {
      type: "button",
      class: `sr-box${on ? " is-on" : canTick(short) ? "" : " is-off"}`,
      role: "checkbox",
      "aria-checked": String(on),
      "aria-label": `Linked in Studio: ${short.id}${on || canTick(short) ? "" : `. ${NOT_YET}`}`,
      title: short.detected
        ? "Seen on YouTube; change it in YouTube Studio, it cannot be unticked here"
        : isSeeded(short)
        ? "Linked in the first Studio run; it cannot be taken back here"
        : canTick(short)
          ? on
            ? "Take the tick back"
            : "Mark linked, confirmed by you"
          : NOT_YET,
      "aria-disabled": able ? undefined : "true",
      "data-fk": `tick:${short.id}`,
    });
    box.addEventListener("click", () => {
      if (able) tick(short.id);
    });
    const title = short.title
      ? el("span", { class: "sr-ert", title: short.title }, short.title)
      : el("span", { class: "sr-ert sr-nt" }, "Title not read yet");
    const confirmed = confirmedText(short);
    // The job's date guess is worth a look before a run; a link match, or an episode stored by hand, stays unmarked.
    const guess = short.match === "guess" && !short.corrected && !on ? el("span", { class: "sr-match", title: GUESS_TITLE }, "guess") : null;
    let retryNode: HTMLElement | null = null;
    if (short.status === "not_offered") {
      retryNode = el("button", { type: "button", class: "sr-erx sr-retry", "data-fk": `retry:${short.id}`, disabled: busy, title: "Put this Short back in the next prompt" }, "Retry");
      retryNode.addEventListener("click", () => retry(short.id));
    }
    const status = el(
      "span",
      { class: "sr-ers" },
      el("span", { class: "sr-chipline" }, el("span", { class: `sr-chip s-${short.status}` }, statusWord(short.status)), guess),
      confirmed ? el("span", { class: `sr-cfm${short.detected ? " sr-seen" : ""}`, title: confirmedTitle(short) }, confirmed) : null,
      short.status === "not_offered" ? el("span", { class: "sr-cfm sr-tried" }, triedText(short), " · ", retryNode) : null,
    );
    const change = changeButton(short, episode);
    // A date guess is marked by the status cell's guess chip (2026-12-11), so the id link stays plain.
    const idNode = idLink(short.id, "short", "sr-b");
    const last = fold ? el("span", { class: "sr-acts" }, change, dismissButton(short, fold)) : change;
    const row = el("div", { class: `sr-er${on ? " is-linked" : ""}`, "data-short": short.id }, box, fold ? null : tallVideoIcon(), idNode, title, status, last);
    const out: HTMLElement[] = [row];
    if (short.status === "not_linkable") out.push(el("div", { class: "sr-msgrow" }, el("p", { class: "sr-msg sr-why" }, NOT_LINKABLE_REASON)));
    return [...out, ...underRow(short, episode)];
  };

  /** Under a Short's row: the open episode editor and what the last write on it said. */
  const underRow = (short: Short, episode: Episode | null): HTMLElement[] => {
    const said = messageNode(`short:${short.id}`);
    return [...(editing?.short === short.id ? [editNode(short, episode)] : []), ...(said ? [el("div", { class: "sr-msgrow" }, said)] : [])];
  };

  /** Change episode, or Pick full video on a Short that has none. */
  const changeButton = (short: Short, episode: Episode | null): HTMLButtonElement => {
    const word = episode ? "Change episode" : "Pick full video";
    const node = el("button", {
      type: "button",
      class: "sr-erx",
      "data-fk": `edit:${short.id}`,
      "aria-label": `${word} for ${short.id}`,
      "aria-expanded": String(editing?.short === short.id),
      title: short.corrected ? "Episode stored by hand for this Short" : episode ? "Set the episode this Short belongs to" : "Set the full video this Short belongs to",
    });
    node.append(pencilIcon(), el("span", { class: "sr-erx-w" }, word));
    node.addEventListener("click", () => (editing?.short === short.id ? closeEdit(short.id) : openEdit(short, episode)));
    return node;
  };

  const dismissButton = (short: Short, fold: Fold): HTMLButtonElement => {
    const node = el("button", {
      type: "button",
      class: "sr-erx sr-dis",
      "data-fk": `dismiss:${short.id}`,
      "aria-label": `Dismiss ${short.id}`,
      "aria-disabled": busy ? "true" : undefined,
      title: "Leave this Short out of the tracker for good; nothing changes on YouTube",
    });
    node.append(closeIcon(), el("span", { class: "sr-erx-w" }, "Dismiss"));
    node.addEventListener("click", () => dismiss(short, fold, true));
    return node;
  };

  /** A Short with no full video: why it is here, and one column each for its chip and its two buttons. */
  const noVideoRow = (short: Short): HTMLElement[] => {
    const look = short.status === "linked";
    return [
      el(
        "div",
        { class: "sr-er sr-nv", "data-short": short.id },
        idLink(short.id, "short", "sr-b"),
        el("span", { class: "sr-nvt" }, short.title ? el("b", {}, short.title) : el("b", { class: "sr-nt" }, "Title not read yet"), el("small", {}, noVideoReason(short, adapter.me?.()))),
        el("span", { class: "sr-ers" }, el("span", { class: `sr-chip s-${look ? "ready" : "waiting"}` }, look ? "Check the link" : "Waiting")),
        changeButton(short, null),
        dismissButton(short, "unmatched"),
      ),
      ...underRow(short, null),
    ];
  };

  const editNode = (short: Short, episode: Episode | null): HTMLElement => {
    const state = editing!;
    const other = state.choice === OTHER;
    // A Short with no full video asks for a video; Change episode keeps its own words.
    const heading = episode ? "Episode for " : "Full video for ";
    // The listed videos, then a free id or link (2026-12-10 contract).
    const select = el("select", {
      class: "sr-sel",
      "aria-label": `${heading}${short.id}`,
      "aria-describedby": `sr-edh-${short.id}`,
      "data-fk": `edit-pick:${short.id}`,
      disabled: state.saving,
    });
    const choices = episodeChoices(tracker);
    if (!episode) select.append(el("option", { value: "" }, "Choose a full video"));
    const labels = choices.map((video) => choiceText(video));
    choices.forEach((video, index) => {
      // Two videos that would read the same are told apart by their ids.
      const twin = labels.indexOf(labels[index]!) !== labels.lastIndexOf(labels[index]!);
      select.append(el("option", { value: video.id }, twin ? `${labels[index]} · ${video.id}` : labels[index]!));
    });
    // A refresh can drop the chosen video from the list; it stays an option under its last label, so Save
    // never sends an id the person cannot see.
    const picked = Array.from(select.options).find((option) => option.value === state.choice);
    if (picked) state.label = picked.text;
    else if (!other) select.append(el("option", { value: state.choice }, state.label ?? state.choice));
    select.append(el("option", { value: OTHER }, `Another ${episode ? "episode" : "video"}: paste its id or link`));
    select.value = state.choice;
    select.addEventListener("change", () => {
      if (!editing) return;
      editing = { ...editing, choice: select.value, error: null };
      draw();
      root.querySelector<HTMLElement>(editing.choice === OTHER ? ".sr-inp" : ".sr-sel")?.focus();
    });
    // A linked Short stays linked, and a listed video has its title already. Another pasted id may be one the
    // job's file holds but this list left out, so nothing here promises a wait.
    const hintFor = (typed: string): string =>
      other && short.status !== "linked" && !choices.some((video) => video.id === episodeIdFrom(typed))
        ? "Stored for this Short only. Its title shows only if the hourly job lists the video."
        : "Stored for this Short only.";
    const input = other
      ? el("input", {
          type: "text",
          class: "sr-inp",
          value: state.value,
          spellcheck: "false",
          autocomplete: "off",
          placeholder: episode ? "Episode id or link" : "Video id or link",
          "aria-label": `${episode ? "Episode" : "Video"} id or link for ${short.id}`,
          "aria-invalid": state.error ? "true" : undefined,
          "aria-describedby": `sr-edh-${short.id}`,
          "data-fk": `edit-text:${short.id}`,
          disabled: state.saving,
        })
      : null;
    input?.addEventListener("input", () => {
      if (editing) editing = { ...editing, value: input.value, error: null };
      root.querySelector(".sr-ed-err")?.remove();
      const note = root.querySelector(".sr-edh");
      if (note) note.textContent = hintFor(input.value);
      input.removeAttribute("aria-invalid");
    });
    const save = (): void => {
      if (!editing) return;
      const typed = input?.value ?? editing.value;
      const id = editing.choice === OTHER ? episodeIdFrom(typed) : editing.choice;
      const error =
        editing.choice === ""
          ? "Choose a full video first, or paste its id or link."
          : !id
            ? `That is not ${episode ? "an episode" : "a video"}. Paste its 11 character id or a YouTube link.`
            : id === short.id
              ? `That is this Short's own id. Pick or paste the id of its full ${episode ? "episode" : "video"}.`
              : null;
      if (error || !id) {
        editing = { ...editing, value: typed, error };
        draw();
        if (error) say(error);
        root.querySelector<HTMLElement>(editing.choice === OTHER ? ".sr-inp" : ".sr-sel")?.focus();
        return;
      }
      // The episode it already has, on a Short with nothing stored by hand: nothing to save.
      if (!short.corrected && episode && id === episode.id) {
        closeEdit(short.id);
        return;
      }
      editing = { ...editing, value: typed };
      saveEpisode(short.id, id);
    };
    const keys = (event: KeyboardEvent): void => {
      if (event.key === "Enter" && event.target === input) {
        event.preventDefault();
        save();
      } else if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        closeEdit(short.id);
      }
    };
    select.addEventListener("keydown", keys);
    input?.addEventListener("keydown", keys);
    const cancel = el("button", { type: "button", class: "btn sr-btn", "data-fk": `edit-cancel:${short.id}`, disabled: state.saving }, "Cancel");
    cancel.addEventListener("click", () => closeEdit(short.id));
    const clear = short.corrected
      ? el("button", { type: "button", class: "btn sr-btn", "data-fk": `edit-clear:${short.id}`, disabled: state.saving, title: "Forget the episode stored by hand; the job's match applies again" }, "Clear")
      : null;
    clear?.addEventListener("click", () => saveEpisode(short.id, null));
    const saveBtn = el("button", { type: "button", class: "btn sr-btn", "data-fk": `edit-save:${short.id}`, disabled: state.saving }, state.saving ? "Saving..." : "Save");
    saveBtn.addEventListener("click", save);
    return el(
      "div",
      { class: "sr-edr" },
      el("label", { class: "sr-edl" }, heading, el("span", { class: "sr-mono" }, short.id)),
      select,
      input,
      el("span", { class: "sr-muted sr-edh", id: `sr-edh-${short.id}` }, hintFor(state.value)),
      state.error ? el("span", { class: "sr-ed-err" }, state.error) : null,
      el("span", { class: "sr-edb" }, cancel, clear, saveBtn),
    );
  };

  const episodeNode = (episode: Episode, inBacklog = false): HTMLElement => {
    const state = worstOf(episode.shorts);
    const pill = pillOf(episode);
    const ready = readyCount(episode);
    const title = episode.title
      ? el("span", { class: "sr-ett", title: episode.title }, episode.title)
      : el("span", { class: "sr-ett sr-nt" }, "Episode title not read yet");
    const when = whenText(episode.publish_at);
    const countdown = episode.public
      ? el("span", { class: "sr-pub" }, state === "ready" ? "public now" : "public")
      : el("span", { class: "sr-cdp" }, clockIcon(), countdownText(episode.publish_at));
    let action: HTMLElement | null = null;
    if (recent.has(episode.id) && state === "linked" && tickEpisode !== episode.id) action = el("span", { class: "sr-muted sr-just" }, "just applied");
    else if (episode.prompt && ready) action = copyButton(`episode:${episode.id}`, episode.prompt, ready, `copy:${episode.id}`, tickEpisode === episode.id);
    else if (!inBacklog && state !== "linked") {
      action = el("button", {
        type: "button",
        class: "btn sr-btn sr-copy is-off",
        "aria-disabled": "true",
        title: "Studio offers the episode once it is public; the prompt is ready then",
        "data-fk": `copy:${episode.id}`,
      });
      action.append(copyIcon(), el("span", {}, "Copy desktop prompt"));
    }
    let mark: HTMLButtonElement | null = null;
    if (marking === episode.id || (ready >= 2 && !inBacklog)) {
      mark = el(
        "button",
        {
          type: "button",
          class: "btn sr-btn sr-mark",
          "aria-disabled": busy ? "true" : undefined,
          title: "Records your confirmation that each ready Short here is linked; each can be unticked",
          "data-fk": `mark:${episode.id}`,
        },
        marking === episode.id ? "Marking..." : "Mark all linked",
      );
      mark.addEventListener("click", () => markAll(episode.id));
    }
    const header = el(
      "div",
      { class: "sr-eh" },
      chanNode(episode.channel),
      el(
        "span",
        { class: "sr-eid" },
        title,
        el("span", { class: "sr-esub" }, el("span", { class: "sr-kind" }, wideVideoIcon(), "Full video"), idLink(episode.id, "episode", "sr-b")),
      ),
      el("span", { class: "sr-etm" }, when ? el("span", { title: utcText(episode.publish_at) }, when) : el("span", { class: "sr-muted" }, "No date")),
      el("span", { class: "sr-ecd" }, countdown),
      el("span", { class: "sr-est" }, el("span", { class: `sr-pill p-${pill.tone}` }, pill.text)),
      el("span", { class: "sr-ebt" }, mark, action),
    );
    const rows = episode.shorts.flatMap((short) => shortRow(short, episode));
    const extra = [messageNode(`episode:${episode.id}`), fallbackNode(`episode:${episode.id}`)].filter((node): node is HTMLElement => node !== null);
    return el(
      "section",
      { class: `sr-eg sr-g-${channelWord(episode.channel).toLowerCase()}${state === "ready" ? " is-ready" : ""}${episode.id === marked ? " is-marked" : ""}`, "data-episode": episode.id, "aria-label": `Episode ${episode.id}` },
      header,
      extra.length ? el("div", { class: "sr-msgrow" }, ...extra) : null,
      el("div", { class: "sr-kids" }, ...rows),
    );
  };

  /** The "Dismissed: <title>, Undo" lines of one fold. */
  const goneNodes = (fold: Fold): HTMLElement[] =>
    goneIn(fold).map(({ short }) => {
      const undo = el("button", { type: "button", class: "sr-erx", "data-fk": `undismiss:${short.id}`, "aria-label": `Undo: bring back ${short.id}`, "aria-disabled": busy ? "true" : undefined }, "Undo");
      undo.addEventListener("click", () => dismiss(short, fold, null));
      return el("div", { class: "sr-gone" }, el("span", { class: "sr-msg is-ok" }, goneText(short)), undo, messageNode(`short:${short.id}`));
    });

  /** A Short that is back in the list (undone elsewhere) has no line. */
  const goneIn = (fold: Fold) => gone.filter((entry) => entry.fold === fold && !(tracker && findShort(tracker, entry.short.id)));

  const foldNode = (fold: Fold, label: string, count: number | null, note: string, tail: HTMLElement | null, body: HTMLElement[]): HTMLElement => {
    const open = folds[fold];
    const toggle = el("button", { type: "button", class: "sr-fold", "aria-expanded": String(open), "data-fk": `fold:${fold}` });
    toggle.append(
      el("span", { class: "sr-fold-cv", "aria-hidden": "true" }),
      el("b", {}, label),
      count !== null ? el("span", { class: `sr-pill ${fold === "linked" ? "p-grn" : fold === "backlog" ? "p-blu" : fold === "offered" ? "p-warn" : "p-grey"}` }, String(count)) : "",
      el("span", { class: "sr-muted sr-fold-n" }, note),
    );
    toggle.addEventListener("click", () => {
      folds[fold] = !folds[fold];
      draw();
    });
    return el(
      "div",
      { class: `sr-foldbox${open ? " is-open" : ""}`, "data-fold": fold },
      el("div", { class: "sr-foldrow" }, toggle, tail),
      open && body.length ? el("div", { class: "sr-foldbody" }, ...body) : null,
    );
  };

  const pasteNode = (): HTMLElement => {
    const state = paste!;
    const area = el("textarea", {
      class: "sr-pin",
      rows: "6",
      spellcheck: "false",
      placeholder: "| Short id | Episode id | Result |",
      "aria-label": "The result table from the desktop run",
      "data-fk": "paste-text",
      disabled: state.busy,
    });
    area.value = state.text;
    area.addEventListener("input", () => {
      if (!paste) return;
      const changed = paste.result !== null || paste.error !== null || paste.undone !== null;
      paste = { ...paste, text: area.value, result: null, error: null, undone: null };
      // Typing after a result brings Apply back; redraw only then, so the caret stays put while typing.
      if (changed) {
        draw();
        const next = root.querySelector<HTMLTextAreaElement>(".sr-pin");
        next?.focus();
        next?.setSelectionRange(next.value.length, next.value.length);
      } else {
        const apply = root.querySelector<HTMLButtonElement>('[data-fk="paste-apply"]');
        if (apply) apply.disabled = !area.value.trim();
      }
    });
    const status: Array<HTMLElement | null> = [];
    const buttons: HTMLElement[] = [];
    const result = state.result;
    if (state.error) status.push(el("span", { class: "sr-ed-err" }, state.error));
    if (state.undone) status.push(el("span", { class: "sr-okt" }, state.undone));
    else if (result) {
      const by = result.applied.map((row) => (tracker ? findShort(tracker, row.short)?.short.confirmed_by : undefined)).find(Boolean);
      status.push(
        el(
          "span",
          {},
          el("span", { class: "sr-okt" }, `Applied: ${appliedText(result)}`),
          result.applied.some((row) => row.result === "linked") ? ` Saved as confirmed${by ? ` by ${by}` : ""}.` : "",
        ),
      );
    }
    if (result && !state.undone && state.newly.length) {
      const undo = el("button", { type: "button", class: "btn sr-btn", "data-fk": "paste-undo", disabled: state.busy, title: "Take back the ticks this result set; earlier ticks stay" }, "Undo");
      undo.addEventListener("click", undoPaste);
      buttons.push(undo);
    }
    if (!result) {
      const apply = el("button", { type: "button", class: "btn btn-primary sr-btn", "data-fk": "paste-apply", disabled: state.busy || !state.text.trim() }, state.busy ? "Applying..." : "Apply");
      apply.addEventListener("click", applyPaste);
      buttons.push(apply);
    }
    const close = el("button", { type: "button", class: "btn sr-btn", "data-fk": "paste-close" }, "Close");
    close.addEventListener("click", closePaste);
    buttons.push(close);
    const skipped = result?.skipped.length
      ? el(
          "div",
          { class: "sr-skipped" },
          el("b", {}, `Skipped ${result.skipped.length}:`),
          el("ul", {}, ...result.skipped.map((row) => el("li", {}, skippedLine(row)))),
        )
      : null;
    const node = el(
      "section",
      { class: "sr-paste", "aria-label": "Paste result" },
      el("div", { class: "sr-pst-h" }, clipboardIcon(), el("b", {}, "Paste the result table from the desktop run")),
      area,
      skipped,
      el("div", { class: "sr-pst-f" }, el("span", { class: "sr-pst-s" }, ...status), el("span", { class: "sr-pst-b" }, ...buttons)),
    );
    node.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        closePaste();
      }
    });
    return node;
  };

  const drawCounts = (): void => {
    if (!tracker) {
      counts.replaceChildren();
      pasteButton.hidden = true;
      return;
    }
    const n = forChannel(tracker, filter).counts ?? { waiting: 0, ready: 0, backlog: 0, linked: 0 };
    counts.replaceChildren(
      el("span", { class: "sr-pill p-grey" }, `${n.waiting} waiting`),
      el("span", { class: `sr-pill ${n.ready ? "p-amb" : "p-dim"}` }, `${n.ready} ready`),
      el("span", { class: "sr-pill p-grn" }, `${n.linked} linked`),
      // Only when there are any (2026-12-11).
      ...(n.not_offered ? [el("span", { class: "sr-pill p-warn" }, `${n.not_offered} not offered`)] : []),
      ...(n.not_linkable ? [el("span", { class: "sr-pill p-grey" }, `${n.not_linkable} not linkable`)] : []),
    );
    pasteButton.hidden = false;
    pasteButton.setAttribute("aria-expanded", String(Boolean(paste)));
  };

  const draw = (): void => {
    if (stopped) return;
    const active = document.activeElement as HTMLElement | null;
    const fk = active && root.contains(active) ? active.dataset.fk ?? null : null;
    // A refresh while someone types keeps the caret and any selection where they were.
    const caret = fk && (active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement) ? ([active.selectionStart, active.selectionEnd, active.selectionDirection] as const) : null;
    root.dataset.mode = mode;
    drawCounts();
    const children: Array<Node | null> = [];
    if (listError && tracker) children.push(el("p", { class: "notice notice-error sr-banner" }, `Showing the last answer: ${listError}`));
    else if (tracker?.error) children.push(el("p", { class: "notice notice-error sr-banner" }, `The tracker could not be fully read: ${tracker.error}`));
    if (tracker?.stale && !listError) children.push(el("p", { class: "notice notice-info sr-banner" }, "This list is from an older read; the hourly job has not written a newer one."));
    if (!tracker) {
      children.push(el("p", { class: listError ? "notice notice-error" : "sr-muted" }, listError ? `Could not read the tracker: ${listError}` : "Reading the Shorts..."));
      content.replaceChildren(...children.filter((child): child is Node => child !== null));
      return;
    }
    children.push(el("p", { class: "sr-muted sr-note" }, NOTE));
    if (tracker.truncated) children.push(el("p", { class: "notice notice-info sr-banner" }, "Some later episodes are left out so the list fits the page."));
    if (paste) children.push(pasteNode());
    // An episode stays open while a tick on it saves, and while its failed tick's error shows (2026-12-11).
    const failedOn = message?.kind === "error" && message.key.startsWith("short:") ? findShort(tracker, message.key.slice(6))?.episode?.id : undefined;
    const keep = [tickEpisode, failedOn].filter((episodeId): episodeId is string => !!episodeId);
    const shown = forChannel(tracker, filter);
    const layout = layoutOf(shown, keep.length ? new Set([...recent, ...keep]) : recent);
    const groups: HTMLElement[] = layout.shown.map((episode) => episodeNode(episode));
    if (layout.more.length) {
      groups.push(foldNode("more", `${layout.more.length} more episode${layout.more.length === 1 ? "" : "s"}`, null, moreText(layout.more), null, layout.more.map((episode) => episodeNode(episode))));
    }
    if (layout.backlog.length || shown.backlog?.count) {
      const count = shown.backlog?.count ?? layout.backlog.reduce((sum, episode) => sum + episode.shorts.filter((short) => short.status === "backlog").length, 0);
      const prompt = shown.backlog?.prompt;
      const tail = prompt && count ? copyButton("backlog", prompt, count, "copy:backlog") : null;
      const body = layout.backlog.map((episode) => episodeNode(episode, true));
      const said = [messageNode("backlog"), fallbackNode("backlog")].filter((node): node is HTMLElement => node !== null);
      const fold = foldNode("backlog", "Backlog", count, `${backlogText(layout.backlog)}${filter !== "all" && tracker.backlog?.prompt ? "; its one prompt is under Both" : ""}`, tail, body);
      if (said.length) fold.append(el("div", { class: "sr-msgrow" }, ...said));
      groups.push(fold);
    }
    // Shorts out of every prompt (2026-12-11): each under its episode's id, with what to do about it.
    const aside = (rows: Layout["notOffered"], fold: Fold): HTMLElement[] =>
      rows.map(({ short, episode }) =>
        el(
          "section",
          { class: "sr-eg sr-unmatched", "aria-label": `Short ${short.id}` },
          ...shortRow(short, episode, fold),
          el("p", { class: "sr-muted sr-of" }, `${channelWord(episode.channel)} episode `, idLink(episode.id, "episode", ""), episode.title ? ` · ${episode.title}` : ""),
        ),
      );
    if (layout.notOffered.length || goneIn("offered").length) {
      groups.push(foldNode("offered", "Not offered in Studio", layout.notOffered.length, "out of every prompt; Retry puts one back", null, [...aside(layout.notOffered, "offered"), ...goneNodes("offered")]));
    }
    if (layout.notLinkable.length || goneIn("linkable").length) {
      groups.push(foldNode("linkable", "Not linkable in Studio", layout.notLinkable.length, "episode on the other channel; use Change episode", null, [...aside(layout.notLinkable, "linkable"), ...goneNodes("linkable")]));
    }
    if (tracker.unmatched?.length || goneIn("unmatched").length) {
      const unmatched = orderNoVideo(tracker.unmatched ?? []);
      const body = unmatched.map((short) => el("section", { class: "sr-eg sr-unmatched", "aria-label": `Short ${short.id}` }, ...noVideoRow(short)));
      groups.push(foldNode("unmatched", "No full video yet", unmatched.length, "the job looks again every hour", null, [...body, ...goneNodes("unmatched")]));
    }
    if (layout.linked.length) {
      const linkedShorts = layout.linked.reduce((sum, episode) => sum + episode.shorts.length, 0);
      groups.push(foldNode("linked", "Linked", linkedShorts, linkedText(layout.linked), null, layout.linked.map((episode) => episodeNode(episode))));
    }
    if (!groups.length) children.push(el("p", { class: "sr-muted" }, filter === "all" ? "No Shorts found yet. The hourly job lists them once they are uploaded." : `No ${channelWord(filter)} Shorts in the list.`));
    else children.push(el("div", { class: "sr-egs" }, ...groups));
    content.replaceChildren(...children.filter((child): child is Node => child !== null));
    const again = fk ? root.querySelector<HTMLElement>(`[data-fk="${cssId(fk)}"]`) : null;
    again?.focus({ preventScroll: true });
    if (caret && caret[0] !== null && (again instanceof HTMLInputElement || again instanceof HTMLTextAreaElement)) again.setSelectionRange(caret[0], caret[1], caret[2] ?? undefined);
    onChange?.();
  };

  let observer: ResizeObserver | null = null;
  const setWidth = (width: number): void => {
    if (!width) return;
    const next = modeFor(width);
    if (next === mode) return;
    mode = next;
    draw();
  };
  if (typeof ResizeObserver !== "undefined") {
    observer = new ResizeObserver((entries) => {
      for (const entry of entries) setWidth(entry.contentRect.width);
    });
    observer.observe(root);
  }

  return {
    root,
    counts,
    pasteButton,
    readToken: () => writeRev,
    setList: (answer, error, token) => {
      if (isOff(answer)) {
        // Off keeps nothing of the old tracker, and nothing still out may bring it back.
        epoch++;
        tracker = null;
        listError = error;
        recent.clear();
        gone = [];
        editing = null;
        paste = null;
        message = null;
        copyFallback = null;
        draw();
        return true;
      }
      // A read that started before the latest write began (or while one is out) is older than what is drawn.
      if (token !== undefined && (busy || token !== writeRev)) return false;
      const newError = error && error !== listError;
      listError = error;
      if (answer) {
        tracker = answer;
        if (editing && !findShort(answer, editing.short)) editing = null;
      }
      draw();
      if (newError) say(tracker ? `Showing the last answer: ${error}` : `Could not read the tracker: ${error}`);
      return true;
    },
    current: () => tracker,
    setWidth,
    setFilter: (next) => {
      if (next === filter) return;
      filter = next;
      draw();
    },
    select: (id) => {
      marked = id;
      const find = () => root.querySelector<HTMLElement>(`[data-episode="${cssId(id)}"]`);
      draw();
      if (!id) return;
      // An episode further down sits in a fold: open the one that holds it.
      for (const fold of ["more", "backlog", "linked"] as Fold[]) {
        if (find()) break;
        const was = folds[fold];
        folds[fold] = true;
        draw();
        if (!find()) folds[fold] = was;
      }
      if (!find()) draw();
      const at = find();
      at?.scrollIntoView?.({ block: "nearest" });
      at?.querySelector<HTMLElement>("button, a")?.focus({ preventScroll: true });
    },
    stop: () => {
      stopped = true;
      observer?.disconnect();
      observer = null;
    },
  };
}

const goneText = (short: Short): string => `Dismissed: ${short.title ?? short.id}`;

/** Escape a value for a CSS selector (an attribute value). */
function cssId(value: string): string {
  return typeof CSS !== "undefined" && typeof CSS.escape === "function" ? CSS.escape(value) : value.replace(/[^\w-]/g, "\\$&");
}
