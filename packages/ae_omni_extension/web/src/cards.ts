// One session row for every section that lists sessions (2026-10-14, the owner's
// design pass on the Dashboard): Working and Blocked (capacity.ts) and
// Review, Needs a note and Unsorted (sessions.ts) each drew their own card,
// and the status buttons (Working, Review, Reference, ...) sat beside Open at
// the same weight, so every card read as three or four equal actions.
//
// Second pass (2026-10-14, the owner's approved spec): a row is the status icon,
// the title, tags and age on one line, then NEXT. The title is the Open
// control (a button styled as the title); the Open button went. Park and the
// status moves sit in a "..." menu at the line's right end; a button the
// section adds (File a note) stays in view under NEXT. The menu is a menu
// button: aria-haspopup and aria-expanded, menuitem buttons, arrow keys,
// Escape and a click outside close it and focus returns to the button. It
// opens up or to the right when the frame has no room, and the 20 s refresh
// reopens it on the redrawn row, as an open merge confirm step comes back
// (prs.ts keepConfirm).
//
// Review (2026-10-14): that reopening is one explicit step at the end of
// main.ts render (holdMenus), not a microtask each drawn menu queued. It
// moves the focus only when the focus was in the menu, and a menu button or
// item that loses its row to the redraw hands the focus on, never to body.
//
// 2026-10-16 (Fabric Admin review): the Admin Center's Fabric section links
// menu is this menu too, with its own icon and name (RowMenuTrigger), so it gets the same
// viewport flip and redraw handling. While a menu is open its card carries
// `menu-open`, which lifts the card over the cards after it: a card that is
// its own stacking context (Fabric's container-type) would otherwise paint
// the next card over the menu.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { type AeStatus, describeError, setStatus } from "./api";
import { announce, append, button, type Child, el, flash } from "./dom";
import { dotsIcon } from "./icons";

interface Deps {
  context: ExtensionContext;
  refresh: () => Promise<void>;
}

export interface SessionRow {
  id: string;
  title: string;
  /** The row's colour accent: a status, or "unsorted". */
  kind: AeStatus | "unsorted";
  icon: Child;
  /** Chips after the title (gate open, n unfiled). */
  tags?: Child[];
  /** Right-aligned on the line: elapsed time, or why the row is listed. */
  meta?: string;
  next?: string | null;
  /** Lines under NEXT ("riding unparked"). */
  notes?: Child[];
  /** Buttons that stay in view under NEXT (File a note). */
  actions?: HTMLButtonElement[];
  /** Park and the status moves: the items of the row's "..." menu. */
  moves?: HTMLButtonElement[];
}

export function sessionRow(deps: Deps, row: SessionRow): HTMLElement {
  const card = el("article", { class: `card card-${row.kind} card-session`, "data-session": row.id });
  const open = el(
    "button",
    { type: "button", class: "card-open", title: `Open ${row.title}` },
    row.title,
  );
  open.addEventListener("click", () => void deps.context.navigation.openSession(row.id));
  const moves = row.moves ?? [];
  card.appendChild(
    el(
      "div",
      { class: "card-head" },
      row.icon,
      el("h3", { class: "card-title" }, open),
      ...(row.tags ?? []),
      row.meta ? el("span", { class: "meta" }, row.meta) : null,
      moves.length > 0 ? rowMenu(row, moves) : null,
    ),
  );
  if (row.next)
    card.appendChild(el("p", { class: "next" }, el("span", { class: "k" }, "NEXT "), row.next));
  append(card, row.notes ?? []);
  const actions = row.actions ?? [];
  if (actions.length > 0) card.appendChild(el("div", { class: "actions" }, ...actions));
  return card;
}

/**
 * A "Move to" item that writes `ae.status` and refreshes; a failure flashes
 * on the row holding the pressed item.
 */
export function moveButton(
  deps: Deps,
  session: { id: string; title: string },
  text: string,
  status: AeStatus,
  title: string,
): HTMLButtonElement {
  const node = button(text, {
    title,
    onClick: async (pressed) => {
      try {
        await setStatus(deps.context, session.id, status);
        announce(`${session.title}: marked ${status}.`);
        await deps.refresh();
      } catch (error) {
        const card = pressed.closest<HTMLElement>("article.card, li");
        if (card) flash(card, describeError(error), "error");
      }
    },
  });
  node.classList.add("btn-move");
  return node;
}

// ── the "..." menu ──────────────────────────────────────────────────────────

/** A row's section and its data-session, data-task, data-pr or data-capacity: how a redraw finds it again. */
interface Where {
  section: string;
  key: (typeof ROW_KEYS)[number];
  value: string;
}

interface OpenMenu {
  /** The row the menu was opened on. */
  where: Where | null;
  trigger: HTMLButtonElement;
  /** The item that last had focus, put back after a redraw. */
  focused: number | null;
  close: (returnFocus: boolean) => void;
}

/** Each drawn menu's open step, by its button, for holdMenus to reopen it. */
const openers = new WeakMap<HTMLButtonElement, (focus: number | null) => void>();

let current: OpenMenu | null = null;
let listening = false;
let pressListening = false;
let menus = 0;

/** For tests: forget the open menu. */
export function resetMenuState(): void {
  current = null;
  endPress(false);
}

const ROW_KEYS = ["session", "task", "pr", "capacity", "warehouse"] as const;

function whereOf(row: HTMLElement | null): Where | null {
  const section = row?.closest("section")?.id;
  if (!row || !section) return null;
  for (const key of ROW_KEYS) {
    const value = row.dataset[key];
    if (value !== undefined) return { section, key, value };
  }
  return null;
}

/** The row at *where* on the page as it is now. */
function rowAt(where: Where | null): HTMLElement | null {
  if (!where) return null;
  const section = document.getElementById(where.section);
  const rows = [...(section?.querySelectorAll<HTMLElement>("article.card") ?? [])];
  return rows.find((row) => row.dataset[where.key] === where.value) ?? null;
}

/** On the page, not turned off, and inside nothing hidden: it can take the focus. */
function usable(node: HTMLElement | null | undefined): node is HTMLElement {
  return (
    !!node && node.isConnected && !(node as HTMLButtonElement).disabled && !node.closest("[hidden]")
  );
}

/** The first control in *row* that can take the focus, by *selectors* in order. */
function controlOf(row: HTMLElement | null, selectors: string[]): HTMLElement | null {
  for (const selector of selectors) {
    const found = [...(row?.querySelectorAll<HTMLElement>(selector) ?? [])].find(usable);
    if (found) return found;
  }
  return null;
}

/** A row's own controls, the quiet ones first: its menu button, title, chevron, then any. */
const ROW_CONTROLS = [".btn-menu", ".card-open", ".card-toggle", "button"];

/** Where each row after *row* on the page sits, in page order. */
function rowsAfter(row: HTMLElement): (Where | null)[] {
  const rows = [...document.querySelectorAll<HTMLElement>("section article.card")];
  return rows.slice(rows.indexOf(row) + 1).map(whereOf);
}

function toggleOf(section: string): HTMLElement | null {
  const toggle = document.getElementById(section)?.querySelector<HTMLElement>(".section-toggle");
  return usable(toggle) ? toggle : null;
}

/**
 * Call before a redraw takes the open menu, and what it returns once the new one is open and focused: a capped menu
 * goes back to where it was scrolled, and moves on to the focused control only if that showed before the redraw.
 */
function holdScroll(open: OpenMenu | null): (trigger: HTMLElement) => void {
  const menu = open?.trigger.parentElement?.querySelector<HTMLElement>(".menu");
  const top = menu?.scrollTop ?? 0;
  const active = document.activeElement;
  let showed = false;
  if (menu && active instanceof HTMLElement && menu.contains(active)) {
    const view = menu.getBoundingClientRect();
    const box = active.getBoundingClientRect();
    showed = box.top >= view.top && box.bottom <= view.bottom;
  }
  return (trigger) => {
    const next = trigger.parentElement?.querySelector<HTMLElement>(".menu");
    if (!next?.style.maxHeight) return;
    next.scrollTop = top;
    const now = document.activeElement;
    if (showed && now instanceof HTMLElement && next.contains(now)) reveal(now);
  };
}

/**
 * Call before the page redraws and call what it returns once the redraw is
 * done (main.ts render; 2026-10-14, review of the second pass). An open menu
 * reopens on its row's new button; the focus goes back to the same item
 * only when it was in the menu, and never scrolls the page. When a menu
 * button or item had the focus and the redraw took it, the focus moves to
 * the row's new button, else to the heading of the section the row was in,
 * else to the next row: never to the page itself. A frame without the focus
 * is left without it.
 */
export function holdMenus(): () => void {
  const open = current?.trigger.isConnected ? current : null;
  const active = document.hasFocus() ? document.activeElement : null;
  const wrap = active instanceof HTMLElement ? active.closest<HTMLElement>(".menu-wrap") : null;
  const row = wrap?.closest<HTMLElement>("article.card") ?? null;
  const where = whereOf(row);
  const after = row && where ? rowsAfter(row) : [];
  const scroll = holdScroll(open);
  return () => {
    if (open && current === open && !open.trigger.isConnected) {
      current = null;
      const trigger = rowAt(open.where)?.querySelector<HTMLButtonElement>(".btn-menu");
      const reopen = usable(trigger) ? openers.get(trigger) : undefined;
      const inside = wrap === open.trigger.parentElement && open.focused !== null;
      if (reopen) {
        reopen(inside ? open.focused : null);
        scroll(trigger as HTMLElement);
        if (inside) return;
      }
    }
    if (!wrap || !where || wrap.isConnected) return;
    if (document.activeElement && document.activeElement !== document.body) return;
    const targets = [
      () => controlOf(rowAt(where), [".btn-menu"]),
      () => toggleOf(where.section),
      ...after.map((next) => () => controlOf(rowAt(next), ROW_CONTROLS)),
      () => [...document.querySelectorAll<HTMLElement>(".section-toggle")].find(usable) ?? null,
    ];
    for (const find of targets) {
      const target = find();
      if (target) {
        target.focus({ preventScroll: true });
        return;
      }
    }
  };
}

// ── menus in a table that rebuilds (Needs you) ──────────────────────────────

/** True from a press inside a menu (or on its button) until its click has run. */
let pressing = false;
/** The redraws held for after the press, one for each place that draws menus. */
const afterPress = new Map<string, () => void>();
let pressTimer: ReturnType<typeof setTimeout> | undefined;

/** A touch screen can send the click well after pointerup; a press dragged off sends none, so stop waiting here. */
const CLICK_WAIT_MS = 400;

function stopWatching(): void {
  clearTimeout(pressTimer);
  document.removeEventListener("pointerup", released, true);
  document.removeEventListener("pointercancel", clicked, true);
  document.removeEventListener("click", clicked, true);
  window.removeEventListener("blur", blurred);
}

/** The press is over: run the held redraw, or drop it when *redraw* is false (the panel is going). */
export function endPress(redraw = true): void {
  stopWatching();
  pressing = false;
  const held = [...afterPress.values()];
  afterPress.clear();
  if (redraw) for (const run of held) run();
}

function endPressAfter(ms: number): void {
  clearTimeout(pressTimer);
  pressTimer = setTimeout(() => endPress(), ms);
}

function released(): void {
  document.addEventListener("click", clicked, true);
  endPressAfter(CLICK_WAIT_MS);
}

/** The click (or a cancel, which has none): one turn later, after the click's own handlers. */
function clicked(): void {
  endPressAfter(0);
}

/** A context menu or another window can eat the pointerup. */
function blurred(): void {
  endPress();
}

function trackPress(event: Event): void {
  // Only the primary button clicks: the others can open a context menu, which eats the pointerup.
  if ((event as PointerEvent).button > 0) return;
  if (!(event.target instanceof Element) || !event.target.closest(".menu-wrap, [data-hold-press]")) return;
  stopWatching();
  pressing = true;
  document.addEventListener("pointerup", released, true);
  document.addEventListener("pointercancel", clicked, true);
  window.addEventListener("blur", blurred);
}

function listenForPresses(): void {
  if (pressListening) return;
  document.addEventListener("pointerdown", trackPress, true);
  pressListening = true;
}

/** A press on *node* holds the redraws as a press in a menu does. */
export function holdPress<T extends HTMLElement>(node: T): T {
  node.dataset.holdPress = "";
  listenForPresses();
  return node;
}

/** While a menu is pressed, keep *redraw* for after the click (rebuilding the pressed node loses it). */
export function deferForMenuPress(redraw: () => void, place = ""): boolean {
  if (pressing) afterPress.set(place, redraw);
  return pressing;
}

/**
 * Call before a rebuild and call what it returns after it: an open menu whose button carries a `data-menu-key`
 * reopens on the new button with that key, and the control that had the focus (in it or on its button) gets it back.
 */
export function holdRowMenu(): () => void {
  const open = current?.trigger.isConnected ? current : null;
  const key = open?.trigger.dataset.menuKey;
  if (!open || !key) return () => {};
  const triggers = () =>
    [...document.querySelectorAll<HTMLButtonElement>(".btn-menu")].filter((n) => n.dataset.menuKey === key);
  // One item can be drawn twice (the Urgent block and its source), and either copy can leave or appear.
  const inUrgent = (node: Element) => !!node.closest(".nt-urgent");
  const urgent = inUrgent(open.trigger);
  const nameOf = (node: Element) => node.getAttribute("aria-label") ?? node.textContent;
  const active = document.hasFocus() ? document.activeElement : null;
  const had = active && open.trigger.parentElement?.contains(active) ? nameOf(active) : null;
  const scroll = holdScroll(open);
  return () => {
    if (current !== open || open.trigger.isConnected) return;
    current = null;
    const copies = triggers().filter(usable);
    const trigger = copies.find((node) => inUrgent(node) === urgent) ?? copies[0];
    if (!trigger) return;
    openers.get(trigger)?.(null);
    const controls = [...(trigger.parentElement?.querySelectorAll<HTMLElement>("button, input") ?? [])];
    if (had !== null) controls.find((n) => nameOf(n) === had)?.focus({ preventScroll: true });
    scroll(trigger);
  };
}

/** A press anywhere outside the open menu and its button closes it. */
function onPointerDown(event: Event): void {
  if (!current) return;
  if (!current.trigger.isConnected) {
    current = null;
    return;
  }
  const wrap = current.trigger.parentElement;
  if (wrap && event.target instanceof Node && wrap.contains(event.target)) return;
  current.close(false);
}

/** Space kept between a menu that had to be capped and the window's edge, in px. */
const EDGE = 8;

/** Take a cap off, so the menu is measured, and next opened, at its full height. */
function uncap(menu: HTMLElement): void {
  menu.style.maxHeight = "";
  menu.style.overflowY = "";
}

/** Scroll a capped menu, and only it, so *node* shows: a focus with `preventScroll` leaves it where it was. */
function reveal(node: HTMLElement): void {
  const menu = node.closest<HTMLElement>(".menu");
  if (!menu?.style.maxHeight) return;
  const view = menu.getBoundingClientRect();
  const box = node.getBoundingClientRect();
  if (box.top < view.top) menu.scrollTop -= view.top - box.top;
  else if (box.bottom > view.bottom) menu.scrollTop += box.bottom - view.bottom;
}

/**
 * Open under the button, right-aligned; up when the frame has no room below and there is room above. When it fits
 * neither way, on the side with more room, capped to it and scrolling inside. To the right when the left edge would
 * cut it. The gap to the button is the stylesheet's, so it is read from the boxes, not assumed.
 */
function place(menu: HTMLElement): void {
  const scrolled = menu.scrollTop;
  uncap(menu);
  menu.classList.remove("menu-up", "menu-right");
  const down = menu.getBoundingClientRect();
  if (down.bottom > window.innerHeight) {
    menu.classList.add("menu-up");
    const up = menu.getBoundingClientRect();
    if (up.top < 0) {
      const below = window.innerHeight - EDGE - down.top;
      const above = up.bottom - EDGE;
      if (below >= above) menu.classList.remove("menu-up");
      menu.style.maxHeight = `${Math.max(below, above)}px`;
      menu.style.overflowY = "auto";
      menu.scrollTop = scrolled;
    }
  }
  if (menu.getBoundingClientRect().left < 0) menu.classList.add("menu-right");
}

/** How a menu's button looks and is named, when not the "..." of a session row. */
export interface RowMenuTrigger {
  /** What the button shows: an icon, or a small span of icon, word and caret (the opened row's Snooze). */
  icon?: SVGElement | HTMLElement;
  /** The button's accessible name; the menu takes it too. */
  label?: string;
  /** The tooltip; the items' names by default. */
  title?: string;
  /** More classes on the button; `btn-menu` always stays, holdMenus finds it by that. */
  className?: string;
}

/**
 * A row's "..." button and its menu of *items*: session rows (sessionRow),
 * since the review of 2026-10-14 Your move's session cards, and since
 * 2026-10-16 a Fabric capacity's links (fabric.ts), with *look*'s icon and name.
 */
export function rowMenu(
  row: { title: string },
  items: HTMLButtonElement[],
  look: RowMenuTrigger = {},
  /**
   * A node under the items (the snooze list's Pick a date panel, 2026-12-15). Keys pressed inside it reach its own
   * controls (a date input's arrows), except Escape, which closes the menu.
   */
  extra?: HTMLElement,
  /**
   * Called each time the menu opens; returns fresh items that replace the current ones (the snooze list, whose rows
   * depend on the time of day, 2026-12-15). Other menus pass nothing and keep their items.
   */
  onOpen?: () => HTMLButtonElement[],
): HTMLElement {
  const menuId = `row-menu-${++menus}`;
  const trigger = el(
    "button",
    {
      type: "button",
      class: `btn btn-quiet btn-menu${look.className ? ` ${look.className}` : ""}`,
      "aria-haspopup": "menu",
      "aria-expanded": "false",
      "aria-controls": menuId,
      "aria-label": look.label ?? `More actions for ${row.title}`,
      title: look.title ?? items.map((item) => item.textContent).join(", "),
    },
    look.icon ?? dotsIcon(),
  );
  const menu = el("div", {
    class: "menu",
    id: menuId,
    role: "menu",
    "aria-label": look.label ?? `Actions for ${row.title}`,
    hidden: true,
  });
  const fill = (): void => {
    menu.replaceChildren();
    for (const item of items) {
      item.setAttribute("role", "menuitem");
      item.tabIndex = -1;
      item.classList.add("menu-item");
      // `data-sep` puts a divider above the item; `data-keep` keeps the menu open when it is pressed (2026-12-15).
      if (item.dataset.sep) menu.appendChild(el("div", { class: "menu-sep", role: "separator" }));
      menu.appendChild(item);
    }
    if (extra) menu.appendChild(extra);
  };
  fill();
  listenForPresses();
  const state: OpenMenu = { where: null, trigger, focused: null, close };
  // A disabled item cannot take the focus, so a move goes on past it, in the direction it was going.
  const focusItem = (index: number, quiet = false, step = 1) => {
    const count = items.length;
    let at = ((index % count) + count) % count;
    for (let tries = 1; tries < count && items[at].disabled; tries += 1) at = (at + step + count) % count;
    state.focused = at;
    items[state.focused].focus(quiet ? { preventScroll: true } : undefined);
    reveal(items[state.focused]);
  };
  function close(returnFocus: boolean): void {
    menu.hidden = true;
    menu.classList.remove("menu-up", "menu-right");
    uncap(menu);
    trigger.closest("article.card")?.classList.remove("menu-open");
    trigger.setAttribute("aria-expanded", "false");
    if (current === state) current = null;
    if (returnFocus) trigger.focus();
  }
  function open(focus: number | null, quiet = false, step = 1): void {
    if (current && current !== state) current.close(false);
    if (!listening) {
      document.addEventListener("pointerdown", onPointerDown, true);
      listening = true;
    }
    if (onOpen && menu.hidden) {
      items.splice(0, items.length, ...onOpen());
      fill();
    }
    menu.hidden = false;
    trigger.setAttribute("aria-expanded", "true");
    const card = trigger.closest<HTMLElement>("article.card");
    // Over the cards after it (module note, 2026-10-16).
    card?.classList.add("menu-open");
    state.where = whereOf(card);
    state.focused = focus;
    current = state;
    place(menu);
    if (focus !== null) focusItem(focus, quiet, step);
  }
  // holdMenus reopens a redrawn row's menu through this, without scrolling.
  openers.set(trigger, (focus) =>
    open(focus === null ? null : Math.min(focus, items.length - 1), true),
  );
  trigger.addEventListener("click", () => {
    if (menu.hidden) open(0);
    else close(true);
  });
  trigger.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (event.key === "ArrowDown") open(0);
      else open(items.length - 1, false, -1);
    } else if (event.key === "Escape" && !menu.hidden) {
      event.preventDefault();
      close(true);
    }
  });
  menu.addEventListener("keydown", (event) => {
    if (extra && event.key !== "Escape" && event.target instanceof Node && extra.contains(event.target)) return;
    const at = items.indexOf(document.activeElement as HTMLButtonElement);
    if (event.key === "ArrowDown") focusItem(at < 0 ? 0 : at + 1);
    else if (event.key === "ArrowUp") focusItem(at < 0 ? items.length - 1 : at - 1, false, -1);
    else if (event.key === "Home") focusItem(0);
    else if (event.key === "End") focusItem(items.length - 1, false, -1);
    else if (event.key === "Escape") close(true);
    else if (event.key === "Tab") {
      // Back on the button, so the key's own move goes on from there.
      close(true);
      return;
    } else return;
    event.preventDefault();
    event.stopPropagation();
  });
  menu.addEventListener("focusin", (event) => {
    const at = items.indexOf(event.target as HTMLButtonElement);
    if (at >= 0) state.focused = at;
  });
  // Closed before the item acts (capture), so an item that moves focus on
  // (Park opens the park form) keeps it there.
  menu.addEventListener(
    "click",
    (event) => {
      const item = (event.target as Element | null)?.closest?.<HTMLButtonElement>(".menu-item") ?? null;
      if (item && items.includes(item) && !item.dataset.keep) close(true);
    },
    true,
  );
  // An item that opens or closes the panel changes the menu's height, so it is placed again (2026-12-30).
  menu.addEventListener("click", (event) => {
    const item = (event.target as Element | null)?.closest?.<HTMLButtonElement>(".menu-item");
    if (!extra || !item?.dataset.keep || menu.hidden) return;
    place(menu);
    if (!extra.hidden) extra.scrollIntoView?.({ block: "nearest" });
  });
  return el("div", { class: "menu-wrap" }, trigger, menu);
}
