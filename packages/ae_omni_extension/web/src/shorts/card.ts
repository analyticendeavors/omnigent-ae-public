// The Shorts "Related video" card on the Admin Center's Social tab (2026-12-10), under the livestream schedule:
// the tracker (view.ts) inside the page's card frame, its tile for the rail, and its reads.
//
// Why: Reid links each Short to its full episode by hand in YouTube Studio, from a desktop prompt the server
// builds (ae_omni_policies/shorts_related.py). The card shows which Shorts are ready to link, copies the
// prompt, and takes back the result table the desktop run answers with.
//
// Off or not set up: the server answers {"off": true} when the source file is missing or the card is turned
// off, and 404 until the server with the routes deploys. Both make a "Not set up" tile, so the card leaves the
// board. Polling: every 60 s and on focus; a scheduled read is skipped while the tab is hidden; after an off
// answer it looks again every ADMIN_RECHECK_MS only. A read that started before a write is dropped by the
// tracker (readToken), so a slow poll never undoes a tick.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import {
  ADMIN_RECHECK_MS,
  applyShortsResult,
  describeError,
  dismissShortRelated,
  fetchShortsRelated,
  retryShortRelated,
  setShortEpisode,
  tickShortRelated,
} from "../api";
import { viewerLogin } from "../attentionStore";
import { el } from "../dom";
import { copyText } from "../lot";
import { setSummaryShorts } from "../socialSummary";
import { registerRefresh, serverOld, setTile, staleTile, type Tile } from "../tiles";
import { type Adapter, type ChannelFilter, isOff, type ShortsAnswer, type Tracker } from "./model";
import { createTracker, type Tracking } from "./view";

export const POLL_MS = 60_000;
export const CARD_TITLE = "Shorts: Related video";

/** The adapter for the Admin Center: the extension bridge, the frame's clipboard (with its textarea fallback) and the host's openExternal. */
export function adminAdapter(context: ExtensionContext): Adapter {
  return {
    list: () => fetchShortsRelated(context),
    tick: (short, linked) => tickShortRelated(context, short, linked),
    episode: (short, episode) => setShortEpisode(context, short, episode),
    retry: (short) => retryShortRelated(context, short),
    dismiss: (short, dismissed) => dismissShortRelated(context, short, dismissed),
    result: (text) => applyShortsResult(context, text),
    copy: (text) => copyText(text),
    open: (url) => Promise.resolve(context.navigation.openExternal(url)).then(() => undefined),
    me: viewerLogin,
    describe: describeError,
  };
}

/** The rail's tile: Shorts ready to link, "Not set up" when off. */
export function shortsTile(answer: ShortsAnswer | Tracker | null, error: unknown): Tile {
  if (isOff(answer)) return { id: "shorts", value: "Not set up", note: "", health: "idle", notSetUp: true };
  if (!answer) {
    return {
      id: "shorts",
      value: error ? "Unknown" : "Reading...",
      note: error ? "could not be read" : "",
      health: error ? "attention" : "idle",
    };
  }
  const ready = answer.counts?.ready ?? 0;
  const text = ready ? `Shorts: ${ready} ready to link` : "Shorts linked";
  return {
    id: "shorts",
    value: text,
    summary: text,
    brief: text,
    note: answer.stale ? "older read" : "",
    health: ready || answer.stale || answer.error ? "attention" : "ok",
    dot: true,
  };
}

/** The card's body: the tracker's own element. activateShorts fills it. */
export function shortsSection(): HTMLElement {
  return el("div", { class: "admin-block admin-shorts" });
}

/** The header's count pills and Paste result button, placed beside the card's title. */
export function shortsExtras(): HTMLElement[] {
  return [el("span", { class: "sr-head-cnts" }), el("span", { class: "sr-head-sp" }), el("span", { class: "sr-head-paste" })];
}

let timer: ReturnType<typeof setTimeout> | null = null;
let onFocus: (() => void) | null = null;
let generation = 0;
let tracking: Tracking | null = null;
let channel: ChannelFilter = "all";

/** Read and draw the card *root* and keep it fresh. */
export function activateShorts(context: ExtensionContext, root: HTMLElement, adapter: Adapter = adminAdapter(context)): void {
  const body = root.querySelector<HTMLElement>(".admin-shorts");
  if (!body) throw new Error("Shorts section is missing");
  const mine = ++generation;
  const live = () => generation === mine;
  if (onFocus) {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
  }
  tracking?.stop();
  // The rail's tile follows every change, a tick included, not only the next read.
  const view: Tracking = createTracker({ adapter, onChange: () => tile() });
  view.setFilter(channel);
  tracking = view;
  body.replaceChildren(view.root);
  root.querySelector(".sr-head-cnts")?.replaceChildren(view.counts);
  root.querySelector(".sr-head-paste")?.replaceChildren(view.pasteButton);
  let off = false;
  let error: unknown = null;
  /** When the last good answer arrived. */
  let at = 0;
  let reading: Promise<void> | null = null;
  let offSince = 0;
  function tile(): void {
    if (!live() || !view) return;
    const current = off ? ({ off: true } as const) : view.current();
    const next = shortsTile(current, error);
    const list = off ? null : view.current();
    setTile(serverOld(error && list ? staleTile(next, error) : next, !!list && (list.stale || !!list.error), list?.read_at), at || undefined);
    setSummaryShorts({ answer: current, error });
  }
  const refresh = (): Promise<void> => {
    if (reading) return reading;
    if (off && Date.now() - offSince < ADMIN_RECHECK_MS) return Promise.resolve();
    const token = view.readToken();
    reading = adapter
      .list()
      .then(
        (next) => {
          if (!live()) return;
          // A read the tracker dropped (older than a write) changes nothing, the tile's error included.
          if (!view.setList(next, null, token)) return;
          error = null;
          at = Date.now();
          off = isOff(next);
          if (off) offSince = Date.now();
        },
        (failure: unknown) => {
          if (!live()) return;
          if (view.setList(null, describeError(failure), token)) error = failure;
        },
      )
      .then(() => {
        if (!live()) return;
        tile();
        if (timer) clearTimeout(timer);
        timer = setTimeout(
          () => {
            if (live() && document.visibilityState === "visible") void refresh();
          },
          off ? ADMIN_RECHECK_MS : POLL_MS,
        );
      })
      .finally(() => {
        reading = null;
      });
    return reading;
  };
  view.setList(null, null);
  tile();
  void refresh();
  registerRefresh("shorts", () => (live() ? refresh() : undefined));
  onFocus = () => {
    if (document.visibilityState === "visible") void refresh();
  };
  window.addEventListener("focus", onFocus);
  document.addEventListener("visibilitychange", onFocus);
}

/** Show one episode's Shorts (the Social tab's left list and calendar). */
export const selectEpisode = (id: string): void => tracking?.select(id);

/** The Social tab's AE and HC switch: one channel's episodes, or all. Kept when the card is drawn again. */
export function filterShorts(filter: ChannelFilter): void {
  channel = filter;
  tracking?.setFilter(filter);
}

export function deactivateShorts(): void {
  generation++;
  setSummaryShorts({ answer: null, error: null });
  tracking?.stop();
  tracking = null;
  if (timer) clearTimeout(timer);
  timer = null;
  if (onFocus) {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
  }
  onFocus = null;
}
