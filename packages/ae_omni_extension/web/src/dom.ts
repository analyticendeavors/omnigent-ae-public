// A few element builders. The page is plain DOM (no framework inside the
// sandboxed frame keeps the bundle small); everything user-facing is built
// through these so text is always set as text, never as markup.

import { chevronIcon } from "./icons";
import { isOpen, setOpen } from "./sections";

export type Child = Node | string | null | undefined | false;

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, string | boolean | undefined> = {},
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (value === undefined || value === false) continue;
    if (value === true) node.setAttribute(name, "");
    else node.setAttribute(name, value);
  }
  append(node, children);
  return node;
}

export function append(parent: Node, children: Child[]): void {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    parent.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  }
}

export function replaceChildren(parent: Element, children: Child[]): void {
  parent.replaceChildren();
  append(parent, children);
}

/**
 * Put *children* in *parent* only when they draw something new, so a poll with the same answer keeps the
 * focus, a tooltip and a live region as they are. When it does redraw, the focus goes to the same control
 * (`data-focus-key`), else to the first one left in *parent*, else to *parent* itself.
 */
export function replaceIfChanged(parent: HTMLElement, children: Child[]): void {
  const next = document.createElement("div");
  append(next, children);
  if (next.innerHTML === parent.innerHTML) return;
  const active = document.activeElement;
  const held = active instanceof HTMLElement && parent.contains(active) ? active : null;
  parent.replaceChildren(...next.childNodes);
  if (!held) return;
  const keys = [...parent.querySelectorAll<HTMLElement>("[data-focus-key]")];
  const target = keys.find((node) => node.dataset.focusKey === held.dataset.focusKey) ?? parent.querySelector<HTMLElement>("button, a[href]");
  if (!target) parent.tabIndex = -1;
  (target ?? parent).focus({ preventScroll: true });
}

/**
 * Put *next* in *parent* around *kept.box*, which takes the place of *kept.slot* and is not moved when it stands as deep
 * as before: a node that moves loses its cursor and an unfinished word. Where it has to move, it gets the focus back.
 */
export function replaceAround(parent: Element, next: Element[], kept: { box: HTMLElement; slot: HTMLElement } | null): void {
  if (!kept) return parent.replaceChildren(...next);
  const { box, slot } = kept;
  const depth = (node: Element | null, top: (at: Element) => boolean): number => {
    let n = 0;
    for (; node && !top(node); node = node.parentElement) n++;
    return node ? n : -1;
  };
  if (depth(box, (at) => at === parent) !== depth(slot, (at) => next.includes(at)) + 1) {
    const active = document.activeElement;
    slot.replaceWith(box);
    parent.replaceChildren(...next);
    if (active instanceof HTMLElement && box.contains(active)) active.focus({ preventScroll: true });
    return;
  }
  let from = parent;
  for (;;) {
    const old = [...from.children].find((node) => node.contains(box))!;
    const at = next.findIndex((node) => node.contains(slot));
    for (const node of [...from.childNodes]) if (node !== old) node.remove();
    old.before(...next.slice(0, at));
    old.after(...next.slice(at + 1));
    if (old === box) return;
    const like = next[at]!;
    for (const { name } of [...old.attributes]) if (!like.hasAttribute(name)) old.removeAttribute(name);
    for (const { name, value } of like.attributes) if (old.getAttribute(name) !== value) old.setAttribute(name, value);
    from = old;
    next = [...like.children];
  }
}

export interface FocusMark {
  tag: string;
  label: string;
  nth: number;
  /** The control's `data-focus-key`, for one whose words or place change between draws. */
  key?: string;
}

/** The control that has focus inside *wrap*, by what it says and which of its twins it is. */
export function focusedControl(wrap: HTMLElement): FocusMark | null {
  const active = document.activeElement;
  if (!(active instanceof HTMLElement) || !wrap.contains(active)) return null;
  const label = (active.textContent ?? "").trim();
  const twins = [...wrap.querySelectorAll<HTMLElement>(active.tagName)].filter(
    (e) => (e.textContent ?? "").trim() === label,
  );
  return { tag: active.tagName, label, nth: Math.max(0, twins.indexOf(active)), key: active.dataset.focusKey };
}

/** After a redraw put focus back on the matching control, else on the dialog title, never on the body. */
export function restoreFocus(wrap: HTMLElement, mark: FocusMark | null): void {
  if (!mark) return;
  const twins = [...wrap.querySelectorAll<HTMLElement>(mark.tag)].filter(
    (e) =>
      (mark.key ? e.dataset.focusKey === mark.key : (e.textContent ?? "").trim() === mark.label) &&
      !(e as HTMLButtonElement).disabled,
  );
  const target = mark.key ? twins[0] : (twins[mark.nth] ?? twins[0]);
  if (target) {
    target.focus({ preventScroll: true });
    return;
  }
  const title = wrap.closest<HTMLElement>("[role=dialog]")?.querySelector<HTMLElement>("h2, h3");
  if (title) {
    title.tabIndex = -1;
    title.focus();
  }
}

export interface ButtonOptions {
  kind?: "primary" | "quiet" | "danger";
  title?: string;
  disabled?: boolean;
  onClick: (button: HTMLButtonElement) => void | Promise<void>;
}

/**
 * A button (32 px tall with a mouse, 40 px on a touch screen, style.css .btn)
 * that disables itself while its handler runs, so a double
 * tap on the phone never posts twice.
 */
export function button(label: string, options: ButtonOptions): HTMLButtonElement {
  const node = el(
    "button",
    {
      type: "button",
      class: `btn btn-${options.kind ?? "quiet"}`,
      title: options.title,
      disabled: options.disabled,
    },
    label,
  );
  node.addEventListener("click", () => {
    if (node.disabled) return;
    node.disabled = true;
    Promise.resolve(options.onClick(node)).finally(() => {
      node.disabled = false;
    });
  });
  return node;
}

/**
 * A section with a heading, a count pill and a body the caller fills. The
 * heading is a toggle (2026-09-24): open or closed is remembered per section
 * id (sections.ts). A section whose count is zero shows its heading alone,
 * dimmed and not expandable, so an empty day fits on one phone screen.
 * *note* is a muted word after the count ("1 in Your move", 2026-10-14).
 */
export function section(
  id: string,
  heading: string,
  count?: number | string,
  note?: string,
): HTMLElement {
  const isEmpty = count === 0;
  const open = !isEmpty && isOpen(id);
  const node = el("section", {
    class: `section${isEmpty ? " is-empty" : ""}${open ? "" : " is-closed"}`,
    id,
    "aria-labelledby": `${id}-h`,
  });
  const toggle = el(
    "button",
    {
      type: "button",
      class: "section-toggle",
      "aria-expanded": String(open),
      "aria-controls": `${id}-body`,
      disabled: isEmpty,
    },
    chevronIcon(),
    el("span", { class: "section-name" }, heading),
    count === undefined ? null : el("span", { class: "count" }, String(count)),
    note ? el("span", { class: "section-note" }, note) : null,
  );
  toggle.addEventListener("click", () =>
    setSectionOpen(node, node.classList.contains("is-closed")),
  );
  node.appendChild(el("h2", { id: `${id}-h`, class: "section-h" }, toggle));
  node.appendChild(el("div", { class: "section-body", id: `${id}-body`, hidden: !open }));
  return node;
}

/**
 * The heading note of a section that leaves *skipped* of its *total* items to
 * Your move (2026-10-14): "2 in Your move", or "In Your move" when that is
 * all of them (no empty state then); none when it left nothing there.
 */
export function inYourMoveNote(skipped: number, total: number): string | undefined {
  if (skipped === 0) return undefined;
  return skipped === total ? "In Your move" : `${skipped} in Your move`;
}

/**
 * Set or clear the note of a section already drawn: the lot's follows its
 * search and filters, which redraw the rows alone (2026-10-14, review).
 */
export function setSectionNote(node: HTMLElement, note: string | undefined): void {
  const toggle = node.querySelector(":scope > .section-h > .section-toggle");
  if (!toggle) return;
  const span = toggle.querySelector(".section-note");
  if (!note) span?.remove();
  else if (span) span.textContent = note;
  else toggle.appendChild(el("span", { class: "section-note" }, note));
}

/** Open or close a rendered section and remember it. */
export function setSectionOpen(node: HTMLElement, open: boolean): void {
  if (node.classList.contains("is-empty")) return;
  node.classList.toggle("is-closed", !open);
  node.querySelector(".section-toggle")?.setAttribute("aria-expanded", String(open));
  const content = node.querySelector<HTMLElement>(".section-body");
  if (content) content.hidden = !open;
  setOpen(node.id, open);
}

export function body(sectionNode: HTMLElement): HTMLElement {
  return sectionNode.querySelector<HTMLElement>(".section-body")!;
}

export function empty(text: string): HTMLElement {
  return el("p", { class: "empty" }, text);
}

export function notice(text: string, kind: "error" | "info" | "ok" = "info"): HTMLElement {
  return el(
    "p",
    { class: `notice notice-${kind}`, role: kind === "error" ? "alert" : "status" },
    text,
  );
}

let toastTimer: ReturnType<typeof setTimeout> | null = null;

/**
 * A page-level confirmation that survives the re-render an action triggers
 * (a card that just moved sections takes its own flash with it). Lives in
 * the element with id `toast`, which the layout creates once; clears itself
 * after a few seconds.
 */
export function announce(text: string, kind: "error" | "info" | "ok" = "ok"): void {
  const host = document.getElementById("toast");
  if (!host) return;
  replaceChildren(host, [notice(text, kind)]);
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => host.replaceChildren(), 6_000);
}

/** Show a transient message under an action; cleared by the next one. */
export function flash(target: HTMLElement, text: string, kind: "error" | "info" | "ok"): void {
  target.querySelector(".flash")?.remove();
  const node = notice(text, kind);
  node.classList.add("flash");
  target.appendChild(node);
}
