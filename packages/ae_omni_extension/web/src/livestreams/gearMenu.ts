// The Livestream schedule card's gear menu (2026-12-11, Social tab round 2, the approved v3-a mockup).
//
// Why: the header's "Copy link for Steve" button moved into the gear, so the header keeps only the title and
// the cadence line. Every other card's gear opens the Cards panel at that card; this gear opens a small menu
// instead, with Copy link for Steve (its subline names the streams site) and Schedule settings, which does what
// the gear did before (the caller passes it in).
//
// The WAI-ARIA menu button pattern: the gear is a button with aria-haspopup="menu" and aria-expanded, the
// menu is role=menu with role=menuitem items. Enter, Space or ArrowDown on the gear opens it on the first
// item, ArrowUp on the last; the arrows, Home and End move inside it; Escape closes it and puts the focus back
// on the gear; Tab or a click outside closes it.

import { el } from "../dom";
import { settingsIcon } from "../icons";

export interface GearItem {
  label: string;
  /** A muted second line under the label. */
  sub?: string;
  run: () => void;
}

export interface GearMenu {
  /** The gear and its menu in one wrapper, to put where the card's gear was. */
  root: HTMLElement;
  button: HTMLButtonElement;
  isOpen(): boolean;
  open(focus?: "first" | "last"): void;
  close(focusButton?: boolean): void;
  stop(): void;
}

let seq = 0;

/** A gear button with a menu of *items* (read again each time it opens, so a hidden item can come back). */
export function createGearMenu(options: { label: string; items: () => GearItem[] }): GearMenu {
  const id = `ls-gear-menu-${++seq}`;
  const button = el("button", {
    type: "button",
    class: "admin-gear ls-gear",
    title: "Schedule menu",
    "aria-label": options.label,
    "aria-haspopup": "menu",
    "aria-expanded": "false",
    "aria-controls": id,
  });
  button.appendChild(settingsIcon(16));
  const menu = el("div", { class: "ls-menu", role: "menu", id, "aria-label": options.label, hidden: true });
  const root = el("span", { class: "ls-gearwrap" }, button, menu);

  const items = (): HTMLButtonElement[] => [...menu.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')];
  const isOpen = (): boolean => !menu.hidden;

  const onOutside = (event: Event): void => {
    if (!root.contains(event.target as Node)) close(false);
  };

  const close = (focusButton = false): void => {
    if (!isOpen()) return;
    // The focus leaves the menu before it hides (review round 1, 2026-12-11): hiding the focused item first
    // lets some browsers drop the focus to the page start.
    if (focusButton) button.focus();
    menu.hidden = true;
    button.setAttribute("aria-expanded", "false");
    document.removeEventListener("pointerdown", onOutside, true);
  };

  const open = (focus: "first" | "last" = "first"): void => {
    const nodes = options.items().map((item) => {
      const node = el(
        "button",
        { type: "button", role: "menuitem", class: "ls-menu-item", tabindex: "-1" },
        el("span", { class: "ls-menu-l" }, item.label),
        item.sub ? el("small", { class: "ls-menu-s" }, item.sub) : null,
      );
      node.addEventListener("click", () => {
        close(true);
        item.run();
      });
      return node;
    });
    menu.replaceChildren(...nodes);
    menu.hidden = false;
    button.setAttribute("aria-expanded", "true");
    document.addEventListener("pointerdown", onOutside, true);
    (focus === "last" ? nodes[nodes.length - 1] : nodes[0])?.focus();
  };

  button.addEventListener("click", () => (isOpen() ? close(true) : open("first")));
  button.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      open(event.key === "ArrowUp" ? "last" : "first");
    } else if (event.key === "Escape" && isOpen()) {
      event.preventDefault();
      close(true);
    }
  });
  menu.addEventListener("keydown", (event) => {
    const all = items();
    const at = all.indexOf(document.activeElement as HTMLButtonElement);
    let next: HTMLButtonElement | undefined;
    if (event.key === "ArrowDown") next = all[(at + 1) % all.length];
    else if (event.key === "ArrowUp") next = all[(at - 1 + all.length) % all.length];
    else if (event.key === "Home") next = all[0];
    else if (event.key === "End") next = all[all.length - 1];
    else if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close(true);
      return;
    } else if (event.key === "Tab") {
      // To the gear first, then the browser's own Tab carries on from there (no preventDefault).
      close(true);
      return;
    } else return;
    event.preventDefault();
    next?.focus();
  });

  return {
    root,
    button,
    isOpen,
    open,
    close,
    stop: () => close(false),
  };
}
