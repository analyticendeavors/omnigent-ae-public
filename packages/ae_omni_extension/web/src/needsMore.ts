// What the opened Needs you row and the table's folds gained in D2 phase 2 (2026-11-16):
// Snooze (in the opened row and the closed row's menu; the list itself is snoozeMenu.ts since 2026-12-15, and the
// Snoozed fold became the Snoozed bar in footBars.ts), the history box, a
// Social post's picture and the Age column's text. Drawing only; needsSelect.ts holds the words
// and the server decides everything (snooze, wake and history are routes, not browser state).

import type { ExtensionContext } from "@omnigent/extension-sdk";
import {
  type AttentionEvent,
  type AttentionHistory,
  type AttentionItem,
  describeError,
  fetchAttentionHistory,
  snoozeAttention,
  type SnoozeUntil,
  wakeAttention,
} from "./api";
import { type Panel, part, reloadPanel } from "./attention";
import { rowMenu, type RowMenuTrigger } from "./cards";
import { button, el, notice, replaceChildren } from "./dom";
import { sayInRow } from "./rowMessages";
import { chevronIcon, clockIcon } from "./icons";
import { askHistory, forgetHistory, HISTORY_TTL_MS, histories, keepHistory, resetHistories } from "./historyCache";
import { sinceText } from "./needsModel";
import { snoozable, snoozedLine } from "./needsSelect";
import { clearSnoozeDraft, homeTz, snoozeList } from "./snoozeMenu";
import { loadVisual, visualState, loadedVisual, showPictureUrl } from "./socialVisual";
import type { SocialSlot } from "./api";

// ── Age ─────────────────────────────────────────────────────────────────────

/** "3 d": how long the item has been on the list, from the server's first-seen time; "" when unknown. */
/** How long the row has waited: since the outside person's last word for a community item, else on the list. */
export function ageText(item: Pick<AttentionItem, "first_seen" | "since">, now = Date.now()): string {
  const when = item.since ?? item.first_seen;
  const at = when ? Date.parse(when) : Number.NaN;
  return Number.isNaN(at) ? "" : sinceText(at, now);
}

// ── Snooze ──────────────────────────────────────────────────────────────────

let toastTimer: ReturnType<typeof setTimeout> | null = null;

/** A line in the panel's toast area, with an optional Undo. It stays *ms* (8 seconds unless said). */
export function toast(p: Panel, text: string, undo?: () => Promise<void>, ms = 8_000): void {
  const host = part(p, ".attn-toast");
  const clear = (): void => host.replaceChildren();
  if (toastTimer) clearTimeout(toastTimer);
  const children: HTMLElement[] = [el("span", { class: "attn-undo-text" }, text)];
  if (undo) {
    children.push(
      button("Undo", {
        title: "Bring this item back now",
        onClick: async () => {
          try {
            await undo();
            clear();
            await reloadPanel(p);
          } catch (error) {
            replaceChildren(host, [notice(`Could not undo (${describeError(error)}).`, "error")]);
          }
        },
      }),
    );
  }
  replaceChildren(host, [el("div", { class: "attn-undo", role: "status" }, ...children)]);
  toastTimer = setTimeout(clear, ms);
}

/** A plain result line (an error or a note) in the page's message area, which stays when a row leaves. It stays *ms*. */
export function toastLine(p: Panel, text: string, tone: "error" | "info" | "ok", ms = 8_000): void {
  const host = part(p, ".attn-toast");
  if (toastTimer) clearTimeout(toastTimer);
  replaceChildren(host, [notice(text, tone)]);
  toastTimer = setTimeout(() => host.replaceChildren(), ms);
}

/** Snooze one item and say until when (the server's answer, on the home clock); Undo wakes it. */
export async function snoozeItem(p: Panel, item: AttentionItem, choice: SnoozeUntil, anchor: HTMLElement): Promise<void> {
  try {
    const made = await snoozeAttention(p.context, item.id, choice.until, choice.at);
    forgetHistory(item.id);
    toast(p, `${snoozedLine(made.until, homeTz())}: ${item.title}`, async () => {
      await wakeAttention(p.context, item.id);
      forgetHistory(item.id);
    });
    clearSnoozeDraft(item.id);
    await reloadPanel(p);
  } catch (error) {
    sayInRow(p, item.id, `Could not snooze (${describeError(error)}).`, "error", anchor.closest<HTMLElement>(".nt-panel-main, .nt-sheet-msg, .attn-row") ?? p.root);
  }
}

/**
 * The opened row's Snooze (q1-A-grp, 2026-12-15): the snooze list as one labelled group of buttons, each its label
 * and muted time ("Later today 1:00 PM"), Pick a date opening its panel under them. Null when it cannot be snoozed.
 */
export function snoozeBlock(p: Panel, item: AttentionItem): HTMLElement | null {
  if (!snoozable(item)) return null;
  const group = el("div", { class: "nt-snooze", role: "group", "aria-label": `Snooze ${item.title}` });
  const { items, panel, refresh } = snoozeList(item.title, (choice) => void snoozeItem(p, item, choice, group), `${item.id}:snooze`, Date.now(), item.id);
  for (const b of items) b.classList.add("btn");
  group.append(el("span", { class: "nt-snooze-k" }, clockIcon(), "Snooze"), ...items, panel);
  // The rows were made when the table drew; a hover or a focus on the group draws them again for the time it is now,
  // when the offered rows or times changed (a row drawn at 10:59:59 and pressed at 11:00:01).
  const again = (): void => {
    const current = [...group.querySelectorAll<HTMLButtonElement>(".snz-mi")];
    const next = refresh();
    const same = (b: HTMLButtonElement, c: HTMLButtonElement): boolean => b.dataset.choice === c.dataset.choice && b.title === c.title;
    if (next.length === current.length && next.every((b, at) => same(b, current[at]))) return;
    for (const b of next) b.classList.add("btn");
    const open = panel.hidden ? null : panel.querySelector("input");
    const had = document.activeElement === open;
    const choice = (document.activeElement as HTMLElement | null)?.dataset?.choice;
    for (const b of current) b.remove();
    panel.before(...next);
    if (had) open?.focus();
    else if (choice) next.find((b) => b.dataset.choice === choice)?.focus({ preventScroll: true });
  };
  group.addEventListener("pointerover", again);
  group.addEventListener("focusin", again);
  return group;
}

/** The snooze list in a WAI-ARIA menu button (rowMenu): the items, their dividers and the Pick a date panel. */
function snoozeRowMenu(p: Panel, item: AttentionItem, look: RowMenuTrigger): HTMLElement {
  let menu: HTMLElement | null = null;
  const { items, panel, refresh } = snoozeList(item.title, (choice) => {
    // Pick a date keeps the menu open; its confirm closes it before the request, focus back on the button.
    if (menu && choice.until === "pick") menu.querySelector<HTMLElement>(".btn-menu")?.click();
    return void snoozeItem(p, item, choice, p.root);
  }, undefined, Date.now(), item.id);
  menu = rowMenu({ title: item.title }, items, look, panel, refresh);
  menu.classList.add("snz-menu");
  return menu;
}

/** The closed row's Snooze menu (the opened row hides it and shows `snoozeBlock`). Null when it cannot be snoozed. */
export function snoozeMenu(p: Panel, item: AttentionItem): HTMLElement | null {
  if (!snoozable(item)) return null;
  const menu = snoozeRowMenu(p, item, {
    // The word is a real label in the DOM; style.css shows it on a phone and keeps the icon alone elsewhere.
    icon: el("span", { class: "nt-snooze-face" }, clockIcon(), el("span", { class: "nt-label nt-snooze-word" }, "Snooze")),
    label: `Snooze ${item.title}`,
    title: "Snooze: hide it for a while. It comes back sooner if it gets worse.",
    className: "btn-icon attn-btn",
  });
  menu.classList.add("nt-snooze-menu");
  menu.querySelector<HTMLElement>(".btn-menu")!.dataset.menuKey = `${item.id}:snooze-menu`;
  return menu;
}

/**
 * The opened row's Snooze as a dropdown button in the toolbar (layout B, 2026-11-16): the word
 * "Snooze" and a caret, opening the snooze list in a WAI-ARIA menu button (`rowMenu`:
 * Enter, Space or the arrows open it, the arrows move, Escape closes and returns the focus to the
 * button). Null when the item cannot be snoozed.
 */
export function snoozeDropdown(p: Panel, item: AttentionItem): HTMLElement | null {
  if (!snoozable(item)) return null;
  const face = el("span", { class: "nt-snooze-face" }, clockIcon(), el("span", { class: "nt-label" }, "Snooze"), chevronIcon());
  const menu = snoozeRowMenu(p, item, {
    icon: face,
    label: `Snooze ${item.title}`,
    title: "Snooze: hide it for a while. It comes back sooner if it gets worse.",
    className: "nt-labelled nt-snooze-btn",
  });
  menu.classList.add("nt-snooze-drop");
  const trigger = menu.querySelector<HTMLElement>(".btn-menu")!;
  trigger.dataset.focus = trigger.dataset.menuKey = `${item.id}:snooze`;
  return menu;
}

// ── the history box ─────────────────────────────────────────────────────────

export { resetHistories };

const EVENT_WORDS: Record<AttentionEvent["what"], string> = {
  "first-seen": "First seen",
  dismissed: "Dismissed",
  snoozed: "Snoozed",
  woke: "Woke",
  restored: "Restored",
  "chat-started": "Chat started",
  done: "No longer reported",
  back: "Reported again",
  assigned: "Assigned",
  unassigned: "Unassigned",
};

/** "alice": a login without its mail domain. */
const nameOf = (login: string): string => login.split("@")[0] || login;

/** One history row's words before "by <who>": "Assigned to bob", "Unassigned", "Unassigned (the item left the list)". */
export function eventWords(event: Pick<AttentionEvent, "what" | "by" | "to">): string {
  if (event.what === "assigned") return event.to ? `Assigned to ${nameOf(event.to)}` : "Assigned";
  if (event.what === "unassigned" && event.by === "system") return "Unassigned (the item left the list)";
  return EVENT_WORDS[event.what];
}

/** "Mon, Nov 16, 9:04 AM": a time in the viewer's own clock. */
export const whenText = (iso: string): string => {
  const at = new Date(iso);
  return Number.isNaN(at.getTime())
    ? ""
    : at.toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
};

function drawHistory(box: HTMLElement, value: AttentionHistory | { error: unknown } | null): void {
  const list = box.querySelector<HTMLElement>(".nt-hist-body");
  if (!list) return;
  if (!value) {
    list.replaceChildren(el("p", { class: "meta" }, "Loading history..."));
    return;
  }
  if ("error" in value) {
    list.replaceChildren(el("p", { class: "meta nt-hist-bad" }, `History could not be read (${describeError(value.error)}).`));
    return;
  }
  if (value.unknown) {
    list.replaceChildren(el("p", { class: "meta nt-hist-bad" }, "History could not be read: the server's activity log is unreadable, so this is not an empty history."));
    return;
  }
  const rows = value.events.map((event) =>
    el(
      "li",
      { class: "nt-hist-row", "data-what": event.what },
      el("span", { class: "nt-hist-what" }, eventWords(event)),
      event.by && event.by !== "system" ? el("span", { class: "nt-hist-by" }, ` by ${nameOf(event.by)}`) : null,
      el("span", { class: "nt-hist-when meta" }, whenText(event.at)),
    ),
  );
  list.replaceChildren(
    ...(value.more ? [el("p", { class: "meta" }, `${value.more.toLocaleString()} older steps are not shown.`)] : []),
    rows.length ? el("ol", { class: "nt-hist-list" }, ...rows) : el("p", { class: "meta" }, "Nothing recorded for this item yet."),
  );
}

/** The history box of the opened row: loaded from the server when the row opens, redrawn in place. */
export function historyBox(context: ExtensionContext, item: Pick<AttentionItem, "id" | "title">, now = Date.now()): HTMLElement {
  const heading = `nt-hist-h-${item.id.replace(/[^A-Za-z0-9_-]+/g, "-")}`;
  const box = el(
    "aside",
    { class: "nt-panel-side nt-hist", "aria-labelledby": heading },
    el("h3", { class: "nt-hist-h", id: heading }, "History"),
    el("div", { class: "nt-hist-body", "aria-live": "polite" }),
  );
  const held = histories.get(item.id);
  drawHistory(box, held?.value ?? null);
  if (held && now - held.at < HISTORY_TTL_MS) return box;
  const ask = askHistory();
  fetchAttentionHistory(context, item.id).then(
    (value) => {
      const newest = keepHistory(item.id, ask, value) ? value : (histories.get(item.id)?.value ?? value);
      if (box.isConnected || !held) drawHistory(box, newest);
    },
    (error: unknown) => {
      drawHistory(box, keepHistory(item.id, ask, { error }) ? { error } : (histories.get(item.id)?.value ?? { error }));
    },
  );
  return box;
}

// ── a Social post's picture ─────────────────────────────────────────────────

/**
 * The picture of a Social row, from the card's own route (`socialVisual.ts`): only the data: and
 * blob: path the card uses, never a link or an image source built from item text. A post with no
 * picture says so.
 */
export function socialPicture(context: ExtensionContext, item: AttentionItem, onSize?: (width: number, height: number) => void): HTMLElement | null {
  return socialPictureFor(context, item, () => ({ id: item.slot as string, visual: item.visual ?? undefined }) as unknown as SocialSlot, onSize)?.frame ?? null;
}

/**
 * The same picture for a slot that *getSlot* names each time it paints: the picture's identity can be only on the
 * slot's own detail (the row's item has none), so the row hands over the detail's slot once it has loaded and calls
 * `repaint`. It loads the picture whenever the slot has one that is not loaded yet.
 */
export function socialPictureFor(
  context: ExtensionContext,
  item: AttentionItem,
  getSlot: () => SocialSlot,
  onSize?: (width: number, height: number) => void,
  /** Called after every paint of the frame, so what sits beside it (the picture buttons) follows its state. */
  onPaint?: () => void,
): { frame: HTMLElement; repaint: () => void } | null {
  if (item.source !== "social" || !item.slot) return null;
  const frame = el("figure", { class: "nt-pic", "data-state": "loading" });
  let shownBlob: Blob | null = null;
  let shownUrl: string | null = null;
  let asked = "";
  const paint = (): void => {
    paintFrame();
    onPaint?.();
  };
  const paintFrame = (): void => {
    const slot = getSlot();
    const state = visualState(slot);
    frame.dataset.state = state;
    // The frame is a fixed-height stage in style.css (the cap plus padding and borders) while it loads, once the
    // picture shows and if it fails (until the "No picture yet" line replaces it), so nothing moves when the
    // picture lands. The picture is contained and centred in it, never cropped.
    if (state === "none") {
      replaceChildren(frame, [el("p", { class: "nt-pic-note meta" }, item.visual_note || "No picture yet")]);
      return;
    }
    if (state === "failed") {
      replaceChildren(frame, [el("p", { class: "nt-pic-note meta" }, "The picture could not be loaded. Open the post to try again.")]);
      return;
    }
    const blob = loadedVisual(slot);
    if (state === "ready" && blob) {
      // One display URL per picture shown here; a replaced picture revokes the one before it.
      if (blob !== shownBlob || !shownUrl) {
        shownUrl = showPictureUrl(item.slot as string, blob);
        shownBlob = blob;
      }
    }
    if (state === "ready" && shownUrl) {
      const img = el("img", { class: "nt-pic-img", alt: `Picture for ${item.title}`, src: shownUrl });
      // The picture's own pixel size, once it has decoded.
      const report = (): void => {
        if (onSize && img.naturalWidth > 0 && img.naturalHeight > 0) onSize(img.naturalWidth, img.naturalHeight);
      };
      img.addEventListener("load", report);
      if (img.complete) report();
      replaceChildren(frame, [img]);
      return;
    }
    replaceChildren(frame, [el("p", { class: "nt-pic-note meta" }, state === "ready" ? "The picture is ready but this page cannot show it here." : "Loading picture...")]);
    // Loading: start it once per picture identity, and paint again when it lands.
    const key = `${slot.id}|${slot.visual?.key ?? ""}`;
    if (asked !== key) {
      asked = key;
      void loadVisual(context, slot).then(paint);
    }
  };
  paint();
  return { frame, repaint: paint };
}

/** Scroll to and focus a post on the Social card once it is on the page (the card draws its posts after it loads). */
/** YouTube comments (2026-12-09): once the Social card has drawn, its Comments tile opens the
 *  full view on the Comments tab; tried again while the card is still drawing. */
export function showComments(tries = 20): void {
  const tile = document.querySelector<HTMLButtonElement>(".social-stat-comments");
  if (tile) {
    tile.click();
    return;
  }
  if (tries > 0) setTimeout(() => showComments(tries - 1), 150);
}

export function showPost(slot: string, tries = 20): void {
  const found = [...document.querySelectorAll<HTMLElement>("[data-slot]")].find((n) => n.dataset.slot === slot);
  if (found) {
    found.scrollIntoView?.({ block: "center", behavior: "smooth" });
    found.focus?.({ preventScroll: true });
    return;
  }
  if (tries > 0) setTimeout(() => showPost(slot, tries - 1), 150);
}
