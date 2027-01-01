// The streams screen and its controller (2026-12-21, the owner's vote; the rules under it are from 2026-12-11): the
// schedule, one quiet row per stream (rows.ts), beside one whole stream, its tasks (detail.ts) and its emails
// (mail.ts). The Admin Center's Social tab and the public streams page both draw it.
//
// The layout follows this element's own width, live (a ResizeObserver, not the window's): from WIDE_PX the schedule,
// the tasks and the emails side by side; from MID_PX the schedule beside the stream, with the emails under the tasks;
// below that one screen at a time, the schedule or the stream, with "Streams" as the way back to the same place in
// the schedule. Under PHONE_PX the rows are taller and fewer emails show. The page scrolls; no pane scrolls alone.
//
// The selection lives in memory and survives each poll; it is not kept in the URL, because the Admin Center runs in
// a sandboxed srcdoc frame whose location the host does not show or keep (review round 1, 2026-12-11).
//
// Writes are optimistic: a tick changes at once, the POST goes out, and a refusal puts the tick back and says so on
// that stream only. Only one write is out at a time; the ticks wait for it. What is held of each stream, and which
// answer counts, is detailStore.ts's. An off answer, to any request, drops the list, every stream and the selection.
//
// The view reaches the server only through an Adapter (model.ts), so each page brings its own.

import { el, replaceAround } from "../dom";
import { chevronLeftIcon } from "../icons";
import { copyBox, detailId, type DetailState, headingId, renderDetail } from "./detail";
import { createDetailStore } from "./detailStore";
import { MAIL_ROWS, MAIL_ROWS_PHONE } from "./mail";
import {
  type Adapter,
  type Channel,
  clockText,
  defaultKey,
  failText,
  type Field,
  type FieldValue,
  isOff,
  isPast,
  type LivestreamList,
  type LivestreamsAnswer,
  type LivestreamsOff,
  orderSlots,
  rowOf,
  type Slot,
  type SlotDetail,
} from "./model";
import { foldNode, rowNode } from "./rows";

/** Three columns, as drawn: the schedule, the tasks and the emails. */
export const WIDE_PX = 1120;
/** The schedule beside the stream; below this, one screen at a time. */
export const MID_PX = 760;
/** The phone's taller rows and shorter email list. */
export const PHONE_PX = 600;
export const CADENCE = "HC Fridays, AE Thursdays, every other week";

export type Mode = "wide" | "mid" | "one" | "phone";
/** Every stream, or one channel's. */
export type StreamFilter = "all" | Channel;

export const modeFor = (width: number): Mode => (width >= WIDE_PX ? "wide" : width >= MID_PX ? "mid" : width >= PHONE_PX ? "one" : "phone");

export interface ScheduleOptions {
  adapter: Adapter;
  /**
   * Called when the schedule changes its own list: a save (a tick, the host, Skip) or a detail read answers
   * with the stream's new row (review round 1, 2026-12-11), or that the card is off. The page keeps it as its last
   * answer, so a refresh that fails does not bring the older one back; the Admin Center's card also passes it on to
   * its tile and the Social summary.
   */
  onList?(answer: LivestreamList | LivestreamsOff): void;
  /** A Skip, its Undo, or a failed Undo (the Social tab's toast, 2026-12-21). */
  onSkip?(result: SkipResult): void;
  /** Another stream is on screen, or none (what `selected` answers). */
  onSelect?(key: string | null): void;
  /** Read the schedule again (Retry on a failed read). */
  onRetry?(): void;
  /** A box above the open stream's tasks, the same node for as long as it shows: the Admin Center's YouTube details. */
  above?(detail: SlotDetail, busy: boolean): HTMLElement | null;
  /** The card's settings: the quiet line under the schedule offers them, with the cadence and Copy link for Steve. */
  onSettings?(from: HTMLElement): void;
}

export interface SkipResult {
  slot: Slot;
  skipped: boolean;
  /** Puts the stream back; only after a Skip. */
  undo?: () => void;
  /** The Undo failed: why. */
  error?: string;
}

export interface Schedule {
  /** The view's own element: the schedule and the stream. */
  root: HTMLElement;
  /** The header's muted line, for the page to place beside its title. */
  sub: HTMLElement;
  /** The streams site's https address from the newest answer, or null (the gear menu offers Copy link for Steve). */
  siteUrl(): string | null;
  /** Copy the streams site's address; the result is said in the schedule's live line. */
  copySite(): Promise<boolean>;
  /** A new list answer (or the failure of a read, with the last good answer kept). An off answer clears all. */
  setList(answer: LivestreamsAnswer | null, error: string | null): void;
  /** Lay out for a container *width* px wide (the ResizeObserver calls this; tests call it). */
  setWidth(width: number): void;
  /** Open a stream; one screen at a time shows it in place of the schedule. */
  select(key: string, focus?: boolean): void;
  /** One screen at a time: back to the schedule. */
  showList(): void;
  /** Show one channel's streams, or all. */
  setFilter(filter: StreamFilter): void;
  /** Draw again: what `above` gives has changed. */
  redraw(): void;
  /** The stream on screen, or null while one screen at a time shows the schedule. */
  selected(): string | null;
  stop(): void;
}

export function createSchedule(options: ScheduleOptions): Schedule {
  const { adapter } = options;
  const root = el("div", { class: "ls", "data-mode": "wide", "data-screen": "list" });
  const sub = el("span", { class: "ls-sub-line" });
  const live = el("p", { class: "ls-live", role: "status", "aria-live": "polite" });
  /** The screen's name, read out only: what the Social tab focuses when Streams opens beside its list. */
  const title = el("h2", { class: "ls-live", tabindex: "-1", "data-stage-title": "", "data-fk": "title" }, "Streams");

  let list: LivestreamList | null = null;
  let listError: string | null = null;
  /** The server says the card is off or not set up. */
  let off = false;
  let mode: Mode = "wide";
  let selectedKey: string | null = null;
  /** The person opened that stream; else it is only the one shown when nothing is chosen. */
  let chosen = false;
  /** One screen at a time shows the stream (a person opened it), not the schedule. */
  let opened = false;
  let filter: StreamFilter = "all";
  /** The past and skipped rows show. */
  let unfolded = false;
  /** The open stream was among them at the last draw: the fold opens once when it gets there, for whatever reason. */
  let foldedKey: string | null = null;
  /** The stream the page was last told is open. */
  let toldKey: string | null = null;
  /** Where every scroller stood when a stream took the schedule's screen, for the way back. */
  let place: Array<[Element, number]> = [];
  /** What the last press of Copy link for Steve did, said in the quiet line. */
  let linkNote = "";
  let retrying = false;
  let stopped = false;
  /** The open email and whether every email shows; both reset when another stream is selected. */
  let openMsg: string | null = null;
  let mailAll = false;
  let sumOpen = false;
  /** The last Saved, Could not save or copy message, and the slot it belongs to. */
  let message: { key: string; kind: "ok" | "error"; text: string } | null = null;
  /** The box with the text a copy could not take: one element, so a redraw keeps what is selected in it. */
  let copyFallback: { key: string; box: HTMLTextAreaElement } | null = null;
  const store = createDetailStore(adapter, {
    changed: () => draw(),
    row: (detail) => {
      if (!list) return;
      list = { ...list, slots: list.slots.map((slot) => (slot.key === detail.key ? rowOf(detail) : slot)) };
      options.onList?.(list);
    },
    off: () => {
      turnOff();
      options.onList?.({ off: true });
    },
  });

  const siteUrl = (): string | null => (safeSite(list?.site_url) ? (list?.site_url as string) : null);
  const copySite = (): Promise<boolean> => {
    const url = siteUrl();
    if (!url) return Promise.resolve(false);
    return adapter.copy(url).then((ok) => {
      linkNote = ok ? "Link copied." : `Could not copy. The link is ${url}`;
      live.textContent = linkNote;
      if (!stopped) draw();
      return ok;
    });
  };

  const slots = (): Slot[] => (list ? orderSlots(list.slots ?? []) : []);
  const shownBy = (slot: Slot): boolean => filter === "all" || slot.channel === filter;
  const onePane = (): boolean => mode === "one" || mode === "phone";
  const selected = (): string | null => (onePane() && !opened ? null : selectedKey);

  /** Off keeps nothing of the old schedule, and nothing still out may bring it back. */
  const turnOff = (): void => {
    store.clear();
    off = true;
    list = null;
    listError = null;
    selectedKey = null;
    opened = false;
    unfolded = false;
    message = null;
    copyFallback = null;
    openMsg = null;
    mailAll = false;
    sumOpen = false;
  };

  const write = (field: Field, value: FieldValue, label: string, key = selectedKey, undoing = false): void => {
    if (!key) return;
    const sent = store.write(key, field, value);
    if (!sent) return;
    message = null;
    copyFallback = null;
    // A task pressed beside the schedule stays on screen when the window narrows; the toast's Undo moves nothing.
    if (!undoing) opened = true;
    draw();
    void sent.then((result) => {
      if (result.kind === "saved") {
        const next = result.detail;
        message = { key, kind: "ok", text: `Saved: ${label}.` };
        if (field === "skip") {
          // An Undo pressed while another save runs waits for it.
          const undo = (): void => {
            if (stopped) return;
            if (store.busy()) setTimeout(undo, 200);
            else write("skip", null, "Stream back on the schedule", key, true);
          };
          options.onSkip?.({ slot: next, skipped: !!value, undo: value ? undo : undefined });
        }
      } else if (result.kind === "failed") {
        message = { key, kind: "error", text: failText(label, result.error) };
        const slot = store.detail(key) ?? slots().find((entry) => entry.key === key);
        if (undoing && slot) options.onSkip?.({ slot, skipped: true, error: result.error });
      }
      draw();
    });
  };

  const hooks = {
    write,
    copy: (text: string, what: string, html?: string) => {
      const key = selectedKey;
      if (!key) return;
      copyFallback = null;
      void adapter.copy(text, html).then((ok) => {
        if (ok) message = { key, kind: "ok", text: `${what} copied.` };
        else {
          message = { key, kind: "error", text: `Could not copy ${what.toLowerCase()} here. Select the text below and copy it.` };
          copyFallback = { key, box: copyBox(text) };
        }
        if (!stopped) draw();
      });
    },
    open: (url: string) => {
      const key = selectedKey;
      if (!key) return;
      void adapter.open(url).catch(() => {
        message = { key, kind: "error", text: `Could not open the link from here. Copy it: ${url}` };
        if (!stopped) draw();
      });
    },
    retry: () => {
      if (selectedKey) store.read(selectedKey);
    },
    toggleMsg: (id: string) => {
      openMsg = openMsg === id ? null : id;
      // An email open beside the schedule stays on screen when the window narrows to one screen.
      opened = true;
      draw();
    },
    showOlder: () => {
      mailAll = true;
      draw();
    },
    toggleSummary: () => {
      sumOpen = !sumOpen;
      draw();
    },
  };

  const byFk = (name: string): HTMLElement | null => root.querySelector<HTMLElement>(`[data-fk="${cssId(name)}"]`);

  const select = (key: string, focus = false): void => {
    const covers = onePane() && !opened;
    if (covers) {
      // Zero counts too: a scroller at its top has to go back there. The page's own scroller may be outside the chain.
      const scrollers = new Set<Element>(document.scrollingElement ? [document.scrollingElement] : []);
      for (let node: Element | null = root; node; node = node.parentElement) scrollers.add(node);
      place = [...scrollers].map((node) => [node, node.scrollTop]);
    }
    opened = chosen = true;
    if (key !== selectedKey) {
      selectedKey = key;
      // The last message stays with its own stream (keyed by slot), so a late answer shows when it is back.
      openMsg = null;
      mailAll = false;
      sumOpen = false;
      store.need(key);
    }
    draw();
    if (focus) root.querySelector<HTMLElement>(`#${cssId(headingId(key))}`)?.focus({ preventScroll: onePane() });
    if (covers) root.scrollIntoView?.({ block: "start" });
  };

  const showList = (): void => {
    if (!opened) return;
    opened = false;
    draw();
    if (!onePane()) return;
    for (const [node, top] of place) node.scrollTop = top;
    place = [];
    (byFk(`row:${selectedKey ?? ""}`) ?? title).focus({ preventScroll: true });
  };

  /** The box of `above` that is drawn, and what stands for it in the new page until it is put there. */
  let kept: { box: HTMLElement; slot: HTMLElement } | null = null;
  const detailNode = (slot: Slot): HTMLElement => {
    const pane = el("section", { class: "ls-det ls-panel", id: detailId(slot.key), "aria-labelledby": headingId(slot.key) });
    const state: DetailState = {
      slot,
      detail: store.detail(slot.key),
      readError: store.error(slot.key),
      busy: store.busy(),
      message: message && message.key === slot.key ? { kind: message.kind, text: message.text } : null,
      copyFallback: copyFallback && copyFallback.key === slot.key ? copyFallback.box : null,
      mail: { openMsg, sumOpen, all: mailAll, limit: mode === "phone" ? MAIL_ROWS_PHONE : MAIL_ROWS },
    };
    const box = state.detail ? (options.above?.(state.detail, state.busy) ?? null) : null;
    kept = box && { box, slot: el("div") };
    state.above = kept?.slot;
    renderDetail(pane, state, hooks);
    return pane;
  };

  const banner = (text: string, tone: "error" | "info"): HTMLElement => {
    const node = el("div", { class: `notice notice-${tone} ls-banner`, role: tone === "error" ? "alert" : "status" }, el("span", {}, text));
    if (tone === "error" && options.onRetry) {
      const again = el("button", { type: "button", class: "btn btn-quiet ls-btn", "data-fk": "retry", disabled: retrying }, retrying ? "Reading..." : "Retry");
      again.addEventListener("click", () => {
        retrying = true;
        draw();
        options.onRetry?.();
      });
      node.append(again);
    }
    return node;
  };

  /** The quiet line under the schedule: the cadence, the read time, and the card's own two buttons. */
  const footNode = (): HTMLElement | null => {
    const settings = options.onSettings;
    if (!settings) return null;
    const link = (text: string, fk: string, name: string, run: (from: HTMLElement) => void): HTMLElement => {
      const node = el("button", { type: "button", class: "ls-link", "data-fk": fk, title: name }, text);
      node.addEventListener("click", () => run(node));
      return node;
    };
    return el(
      "div",
      { class: "ls-foot" },
      el("p", {}, sub.textContent ?? ""),
      el(
        "p",
        { class: "ls-foot-a" },
        siteUrl() ? link("Copy link for Steve", "steve", "Copy the streams page's link, to send to Steve", () => void copySite()) : null,
        link("Schedule settings", "settings", "Open this card's settings", settings),
        linkNote ? el("span", {}, linkNote) : null,
      ),
    );
  };

  const listNode = (all: Slot[]): HTMLElement => {
    const node = el("section", { class: "ls-list ls-panel", "aria-label": "Schedule" });
    const row = (slot: Slot): HTMLElement => {
      const isSelected = slot.key === selectedKey;
      return rowNode(slot, { selected: isSelected, controls: isSelected && !onePane() ? detailId(slot.key) : undefined, open: () => select(slot.key, true) });
    };
    const coming = all.filter((slot) => !isPast(slot));
    const past = all.filter(isPast);
    const open = unfolded || !coming.length;
    if (!all.length) node.append(el("p", { class: "ls-none" }, filter === "all" ? "No streams in the schedule yet." : `No ${filter.toUpperCase()} streams in the schedule.`));
    node.append(el("div", { class: "ls-rows" }, ...coming.map(row)));
    if (past.length) {
      const id = "ls-past";
      node.append(
        // With no stream to come there is nothing to fold away: the rows show, with no button.
        coming.length
          ? foldNode(past.length, open, id, () => {
              unfolded = !open;
              draw();
            })
          : "",
        el("div", { class: "ls-rows", id, hidden: !open }, ...(open ? past.map(row) : [])),
      );
    }
    const foot = footNode();
    if (foot) node.append(foot);
    node.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      const rows = [...node.querySelectorAll<HTMLElement>(".ls-row")];
      const at = rows.indexOf(event.target as HTMLElement);
      const next = at < 0 ? undefined : rows[at + (event.key === "ArrowDown" ? 1 : -1)];
      if (!next) return;
      event.preventDefault();
      next.focus();
    });
    return node;
  };

  root.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !onePane() || !opened) return;
    event.stopPropagation();
    showList();
  });

  const draw = (): void => {
    if (stopped) return;
    const box = copyFallback?.box;
    const marked = box ? [box.selectionStart, box.selectionEnd, box.scrollTop] : null;
    // A redraw puts the focus back on the same control (every control carries a data-fk).
    const active = document.activeElement as HTMLElement | null;
    const fk = active && root.contains(active) ? active.dataset.fk ?? (active.id ? `#${active.id}` : null) : null;
    root.dataset.mode = mode;
    const read = clockText(list?.read_at);
    sub.textContent = off ? "" : `${CADENCE}${read ? `, read ${read}` : ""}`;
    const children: HTMLElement[] = [title];
    kept = null;
    if (listError) children.push(banner(list ? `Showing the last answer: ${listError}` : `Could not read the schedule: ${listError}`, "error"));
    else if (list?.error) children.push(banner(`The schedule could not be fully read: ${list.error}`, "error"));
    if (list?.stale && !listError) children.push(banner("This schedule is from an older read; the pipeline has not written a newer one.", "info"));
    const every = slots();
    const all = every.filter(shownBy);
    if (!selectedKey || !every.some((slot) => slot.key === selectedKey)) {
      selectedKey = defaultKey(all);
      chosen = false;
      opened = false;
      if (selectedKey) store.need(selectedKey);
    }
    const slot = every.find((entry) => entry.key === selectedKey);
    const nowFolded = slot && isPast(slot) ? slot.key : null;
    if (nowFolded && nowFolded !== foldedKey) unfolded = true;
    foldedKey = nowFolded;
    const streamOnly = onePane() && opened && !!slot;
    root.dataset.screen = streamOnly ? "stream" : "list";
    if (off) children.push(el("p", { class: "ls-panel ls-none", role: "status" }, "The schedule is not set up on the box yet."));
    else if (!list) {
      if (!listError) children.push(el("p", { class: "ls-panel ls-none", role: "status" }, "Reading the schedule..."));
    } else if (streamOnly) {
      const back = el("button", { type: "button", class: "btn btn-quiet ls-btn ls-back", "data-fk": "back" }, chevronLeftIcon(), "Streams");
      back.addEventListener("click", showList);
      children.push(back, detailNode(slot));
    } else children.push(el("div", { class: "ls-grid" }, listNode(all), slot && !onePane() ? detailNode(slot) : null));
    replaceAround(root, [...children, live], kept);
    // A control that is gone (Bring back, Retry, a row) hands its focus to the stream's heading, never to the page.
    const fallback = (): HTMLElement => root.querySelector<HTMLElement>(".ls-det-title") ?? title;
    if (fk) ((fk.startsWith("#") ? root.querySelector<HTMLElement>(`#${cssId(fk.slice(1))}`) : byFk(fk)) ?? fallback())?.focus({ preventScroll: true });
    if (box && marked && document.activeElement === box) {
      box.setSelectionRange(marked[0]!, marked[1]!);
      box.scrollTop = marked[2]!;
    }
    const key = selected();
    if (key === toldKey) return;
    toldKey = key;
    options.onSelect?.(key);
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
    sub,
    siteUrl,
    copySite,
    setList: (answer, error) => {
      listError = error;
      retrying = false;
      if (isOff(answer)) turnOff();
      else if (answer) {
        off = false;
        list = answer;
        store.rows(answer.slots ?? []);
        // The open stream's ticks may have changed on the server too (another admin, the pipeline).
        if (selectedKey) store.read(selectedKey);
      }
      draw();
    },
    setWidth,
    select,
    showList,
    setFilter: (next) => {
      if (next === filter) return;
      filter = next;
      // The open stream stays when the person chose it and the filter keeps it; else the next draw picks this channel's own.
      const slot = slots().find((entry) => entry.key === selectedKey);
      if (slot && (!shownBy(slot) || (!chosen && slot.key !== defaultKey(slots().filter(shownBy))))) {
        selectedKey = null;
        openMsg = null;
        mailAll = false;
        sumOpen = false;
      }
      draw();
    },
    redraw: () => draw(),
    selected,
    stop: () => {
      stopped = true;
      observer?.disconnect();
      observer = null;
    },
  };
}

/** The site's address is only offered when it is an https URL. */
export function safeSite(raw: string | null | undefined): boolean {
  if (!raw) return false;
  try {
    return new URL(raw).protocol === "https:";
  } catch {
    return false;
  }
}

/** Escape a value for a CSS selector (an id or an attribute value). */
function cssId(value: string): string {
  return typeof CSS !== "undefined" && typeof CSS.escape === "function" ? CSS.escape(value) : value.replace(/[^\w-]/g, "\\$&");
}
