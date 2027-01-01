// The Livestreams card on the Admin Center's Social tab (2026-12-11, PR 4 of the Social tab plan): the
// livestream schedule (view.ts, detail.ts) inside the page's card frame, its tile for the rail, and its
// reads.
//
// Why: the schedule lived in a GitHub issue with checkboxes. The box now reads the pipeline's state and
// keeps the ticks a person sets (ae_omni_policies/livestreams.py), so the schedule moves beside the Social
// card, where the posts that promote each stream already are.
//
// Off or not set up: the server answers {"off": true} for a card turned off or never set up, and 404 until
// the server with the routes deploys. Both make a "Not set up" tile, so the card leaves the board and the
// Social tab shows the Social card alone; the board's footer and the Cards panel carry the setup hint, as
// for every private card. Polling: every 60 s and on focus; a scheduled read is skipped while the tab is
// hidden; after an off answer it looks again every ADMIN_RECHECK_MS only.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import {
  ADMIN_RECHECK_MS,
  describeError,
  fetchLivestreamSlot,
  fetchLivestreams,
  setLivestreamField,
} from "../api";
import { CARD_SETTINGS_EVENT } from "../board";
import { el } from "../dom";
import { copyText } from "../lot";
import { setSummaryStreams } from "../socialSummary";
import { registerRefresh, serverOld, setTile, staleTile, type Tile } from "../tiles";
import { type Adapter, isOff, type LivestreamsAnswer, scheduleHealth } from "./model";
import { createGearMenu, type GearMenu } from "./gearMenu";
import { createSchedule, type Schedule, type ScheduleOptions, type SkipResult, type StreamFilter } from "./view";

export const POLL_MS = 60_000;
export const CARD_TITLE = "Livestream schedule";

/** The adapter for the Admin Center: the extension bridge, the frame's clipboard, the host's openExternal. */
export function adminAdapter(context: ExtensionContext): Adapter {
  return {
    list: () => fetchLivestreams(context),
    slot: (key) => fetchLivestreamSlot(context, key),
    set: (key, field, value) => setLivestreamField(context, key, field, value),
    copy: copyText,
    open: (url) => Promise.resolve(context.navigation.openExternal(url)).then(() => undefined),
    describe: describeError,
  };
}

/** The rail's tile: late and due steps on coming streams, "Not set up" when off. */
export function livestreamsTile(answer: LivestreamsAnswer | null, error: unknown): Tile {
  if (isOff(answer)) return { id: "livestreams", value: "Not set up", note: "", health: "idle", notSetUp: true };
  if (!answer) {
    return {
      id: "livestreams",
      value: error ? "Unknown" : "Reading...",
      note: error ? "could not be read" : "",
      health: error ? "attention" : "idle",
    };
  }
  const { late, due } = scheduleHealth(answer.slots ?? []);
  const text = late ? `Streams: ${late} late` : due ? `Streams: ${due} due` : "Streams on track";
  return {
    id: "livestreams",
    value: text,
    summary: text,
    brief: text,
    note: answer.stale ? "older read" : "",
    health: late ? "problem" : due || answer.stale || answer.error ? "attention" : "ok",
    dot: true,
  };
}

/** The card's body: the schedule's own element. activateLivestreams fills it. */
export function livestreamsSection(): HTMLElement {
  return el("div", { class: "admin-block admin-livestreams" });
}

/** The header's muted line, placed beside the card's title. */
export function livestreamsExtras(): HTMLElement[] {
  return [el("span", { class: "ls-head-sub" })];
}

/** "streams.example.com, signed in": the Copy link item's subline, from the site's address. */
export function siteSubline(url: string): string {
  try {
    return `${new URL(url).host}, signed in`;
  } catch {
    return "";
  }
}

/**
 * Put the schedule's gear menu where the card's gear is (round 2, 2026-12-11): Copy link for Steve, when the
 * answer carries the site's address, and Schedule settings, which opens the Cards panel at this card as every
 * gear does. Null when the card has no gear (a test's bare root).
 */
export function installGearMenu(root: HTMLElement, view: Pick<Schedule, "siteUrl" | "copySite">): GearMenu | null {
  const old = root.querySelector<HTMLElement>(".admin-card-top .ls-gearwrap") ?? root.querySelector<HTMLElement>(".admin-card-top .admin-gear");
  if (!old) return null;
  const menu = createGearMenu({
    label: `Menu for ${CARD_TITLE}`,
    items: () => {
      const site = view.siteUrl();
      return [
        ...(site ? [{ label: "Copy link for Steve", sub: siteSubline(site), run: () => void view.copySite() }] : []),
        {
          label: "Schedule settings",
          run: () => menu.button.dispatchEvent(new CustomEvent(CARD_SETTINGS_EVENT, { bubbles: true, detail: "livestreams" })),
        },
      ];
    },
  });
  old.replaceWith(menu.root);
  return menu;
}

let timer: ReturnType<typeof setTimeout> | null = null;
let onFocus: (() => void) | null = null;
let generation = 0;
let schedule: Schedule | null = null;
let gear: GearMenu | null = null;
let streamFilter: StreamFilter = "all";
let skipListener: ((result: SkipResult) => void) | null = null;

/** The Social tab's toast follows every Skip and its Undo; null stops it. */
export function onStreamSkip(listener: ((result: SkipResult) => void) | null): void {
  skipListener = listener;
}

let selectListener: ((key: string | null) => void) | null = null;

/** The Social tab marks the open stream in its list and on its calendar; null stops it. */
export function onStreamSelect(listener: ((key: string | null) => void) | null): void {
  selectListener = listener;
}

type Above = NonNullable<ScheduleOptions["above"]>;
let above: Above | null = null;

/** The Social tab's own box above the open stream's tasks; null takes it away. Called again, the stream is drawn again. */
export function setStreamAbove(next: Above | null): void {
  above = next;
  schedule?.redraw();
}

/** Open one stream and focus its heading (the Social tab's left list and calendar). */
export const selectStream = (key: string): void => schedule?.select(key, true);

/** One screen at a time: show the schedule, not the stream opened last (the Streams heading was pressed). */
export const showStreamList = (): void => schedule?.showList();

/** The Social tab's AE and HC switch: one channel's streams, or all. Kept when the card is drawn again. */
export function filterStreams(filter: StreamFilter): void {
  streamFilter = filter;
  schedule?.setFilter(filter);
}

/** The stream on screen, or null. */
export const selectedStream = (): string | null => schedule?.selected() ?? null;

/** Read and draw the card *root* and keep it fresh. */
export function activateLivestreams(context: ExtensionContext, root: HTMLElement, adapter: Adapter = adminAdapter(context)): void {
  const body = root.querySelector<HTMLElement>(".admin-livestreams");
  if (!body) throw new Error("Livestreams section is missing");
  const mine = ++generation;
  const live = () => generation === mine;
  if (onFocus) {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
  }
  schedule?.stop();
  let answer: LivestreamsAnswer | null = null;
  let error: unknown = null;
  /** When the last good answer arrived. */
  let at = 0;
  const report = () => {
    const tile = livestreamsTile(answer, error);
    const old = !!answer && !isOff(answer) && (answer.stale || !!answer.error);
    setTile(serverOld(error && answer && !isOff(answer) ? staleTile(tile, error) : tile, old, answer && !isOff(answer) ? answer.read_at : null), at || undefined);
    setSummaryStreams({ answer, error });
  };
  const view = createSchedule({
    adapter,
    onSkip: (result) => skipListener?.(result),
    onSelect: (key) => {
      if (live()) selectListener?.(key);
    },
    above: (detail, busy) => above?.(detail, busy) ?? null,
    onRetry: () => void refresh(),
    onSettings: (from) => from.dispatchEvent(new CustomEvent(CARD_SETTINGS_EVENT, { bubbles: true, detail: "livestreams" })),
    // A save or detail read that changed a row, or that found the card off: the tile and the summary follow at once.
    onList: (next) => {
      if (!live()) return;
      answer = next;
      at = Date.now();
      if (isOff(next)) {
        offSince = Date.now();
        error = null;
        again();
      }
      report();
    },
  });
  view.setFilter(streamFilter);
  schedule = view;
  body.replaceChildren(view.root);
  root.querySelector(".ls-head-sub")?.replaceChildren(view.sub);
  gear?.stop();
  gear = installGearMenu(root, view);
  let reading: Promise<void> | null = null;
  let offSince = 0;
  /** The next scheduled read. */
  const again = (): void => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(
      () => {
        if (live() && document.visibilityState === "visible") void refresh();
      },
      isOff(answer) ? ADMIN_RECHECK_MS : POLL_MS,
    );
  };
  const draw = () => {
    if (!live()) return;
    view.setList(answer, error ? describeError(error) : null);
    report();
  };
  const refresh = (): Promise<void> => {
    if (reading) return reading;
    if (isOff(answer) && Date.now() - offSince < ADMIN_RECHECK_MS) return Promise.resolve();
    reading = adapter
      .list()
      .then(
        (next) => {
          // An off answer after a good one keeps nothing of the old schedule.
          answer = next;
          at = Date.now();
          error = null;
          if (isOff(next)) offSince = Date.now();
        },
        (failure: unknown) => {
          error = failure;
        },
      )
      .then(() => {
        if (!live()) return;
        draw();
        again();
      })
      .finally(() => {
        reading = null;
      });
    return reading;
  };
  draw();
  void refresh();
  registerRefresh("livestreams", () => (live() ? refresh() : undefined));
  onFocus = () => {
    if (document.visibilityState === "visible") void refresh();
  };
  window.addEventListener("focus", onFocus);
  document.addEventListener("visibilitychange", onFocus);
}

export function deactivateLivestreams(): void {
  generation++;
  setSummaryStreams({ answer: null, error: null });
  schedule?.stop();
  schedule = null;
  gear?.stop();
  gear = null;
  if (timer) clearTimeout(timer);
  timer = null;
  if (onFocus) {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
  }
  onFocus = null;
}
