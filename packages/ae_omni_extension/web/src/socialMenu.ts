// A small popover for the Social view (2026-11-06, phone redesign): the filter menu and the
// editor's More panel. The trigger and the panel share a wrapper that is `position: relative`.
//
// It closes on Escape (focus goes back to the trigger) and on a click or tap outside. While it
// is open the wrapper carries `data-menu-open`, which the dialog reads so the same Escape closes
// the popover first and the dialog on the next press.
//
// A floating panel (`float`, the desktop toolbar's menus, 2026-12-03) sits in the browser's top
// layer, placed from its trigger's rect and kept inside the dialog, so no scrolling pane clips it.

export interface Popover {
  open: () => void;
  close: (restoreFocus?: boolean) => void;
  isOpen: () => boolean;
}

/** The margin a floating panel keeps from the dialog's edges, in px. */
export const FLOAT_MARGIN = 8;

/**
 * Put a floating panel under its trigger, right edges lined up; where that runs out of the
 * dialog, line the left edges up instead, then clamp it inside the dialog (and the window).
 * Below the trigger first; above it when only above has the room.
 */
export function placeFloating(trigger: HTMLElement, panel: HTMLElement): void {
  const t = trigger.getBoundingClientRect();
  const card = trigger.closest(".ae-dialog-card")?.getBoundingClientRect();
  const m = FLOAT_MARGIN;
  const box = {
    left: Math.max(card?.left ?? 0, 0) + m,
    top: Math.max(card?.top ?? 0, 0) + m,
    right: Math.min(card?.right ?? window.innerWidth, window.innerWidth) - m,
    bottom: Math.min(card?.bottom ?? window.innerHeight, window.innerHeight) - m,
  };
  const w = panel.offsetWidth;
  const h = panel.offsetHeight;
  let left = t.right - w;
  if (left < box.left) left = t.left;
  left = Math.max(box.left, Math.min(left, box.right - w));
  let top = t.bottom + 4;
  if (top + h > box.bottom && t.top - 4 - h >= box.top) top = t.top - 4 - h;
  top = Math.max(box.top, Math.min(top, box.bottom - h));
  panel.style.left = `${Math.round(left)}px`;
  panel.style.top = `${Math.round(top)}px`;
}

export function attachPopover(trigger: HTMLButtonElement, panel: HTMLElement, onOpen?: () => void, float = false): Popover {
  const wrap = trigger.parentElement as HTMLElement;
  // The top layer where the browser has it (jsdom does not): position: fixed alone would still
  // be clipped where an ancestor holds containment.
  const layer = float && typeof (panel as { showPopover?: unknown }).showPopover === "function";
  if (float) panel.classList.add("sv-float");
  if (layer) panel.setAttribute("popover", "manual");
  const reposition = () => placeFloating(trigger, panel);
  panel.hidden = true;
  trigger.setAttribute("aria-expanded", "false");
  let isOpen = false;

  const onClick = (event: Event) => {
    if (!wrap.contains(event.target as Node)) close(false);
  };
  const onKey = (event: KeyboardEvent) => {
    if (event.key !== "Escape") return;
    event.preventDefault();
    event.stopPropagation();
    close(true);
  };

  function open(): void {
    if (isOpen) return;
    isOpen = true;
    panel.hidden = false;
    if (layer && panel.isConnected) panel.showPopover();
    if (float) {
      reposition();
      window.addEventListener("resize", reposition);
      document.addEventListener("scroll", reposition, true);
    }
    trigger.setAttribute("aria-expanded", "true");
    wrap.dataset.menuOpen = "1";
    document.addEventListener("click", onClick, true);
    document.addEventListener("keydown", onKey, true);
    onOpen?.();
  }

  function close(restoreFocus = false): void {
    if (!isOpen) return;
    isOpen = false;
    panel.hidden = true;
    if (layer && panel.matches(":popover-open")) panel.hidePopover();
    if (float) {
      window.removeEventListener("resize", reposition);
      document.removeEventListener("scroll", reposition, true);
    }
    trigger.setAttribute("aria-expanded", "false");
    delete wrap.dataset.menuOpen;
    document.removeEventListener("click", onClick, true);
    document.removeEventListener("keydown", onKey, true);
    if (restoreFocus) trigger.focus();
  }

  trigger.addEventListener("click", () => (isOpen ? close(true) : open()));
  return { open, close, isOpen: () => isOpen };
}
