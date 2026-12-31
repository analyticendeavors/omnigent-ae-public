// New post's idea box (2026-12-22): one line until it needs more, then the same box grown in place, with the pasted
// pictures under the text. It is one textarea in both, so growing or folding it never moves the cursor or the text.

import { el, replaceChildren } from "../dom";
import { chevronDownIcon, chevronUpIcon, closeIcon, photoIcon } from "../icons";
import { MAX_NOTE, MAX_TOPIC } from "../socialComposer";
import { countChars } from "./postText";
import { MAX_REFS, type RefPicture, type RefPictures } from "./refPictures";

/** The box grows with its text up to this, then scrolls. */
const MAX_HEIGHT = 420;
/** The count shows from here on. */
const COUNT_FROM = MAX_NOTE - 300;

const pasteKeys = (): string => (/mac/i.test(navigator.platform) ? "Cmd+V" : "Ctrl+V");

export interface IdeaHooks {
  /** The server takes a longer idea and pictures; else this is the plain line it was. */
  rich: () => boolean;
  refs: () => RefPictures;
  /** The idea is on its way or saved: nothing more goes in. */
  locked: () => boolean;
  typed: (value: string) => void;
  /** Enter on the line, or Ctrl and Enter in the grown box. */
  go: () => void;
}

export interface IdeaBox {
  node: HTMLElement;
  input: HTMLTextAreaElement;
  isOpen: () => boolean;
  open: (on: boolean) => void;
  /** Put another idea in, grown when it has more than one line or pictures (or as *open* says). */
  show: (value: string, open?: boolean) => void;
  draw: () => void;
  /** Take the picture files of a paste or a drop. */
  take: (files: File[]) => void;
  /** Say in the box what is wrong with its pictures; null clears it. */
  tell: (words: string | null) => void;
  stop: () => void;
}

const pictures = (n: number): string => `${n} ${n === 1 ? "picture" : "pictures"}`;

export function buildIdeaBox(hooks: IdeaHooks): IdeaBox {
  let open = false;
  const input = el("textarea", { class: "sv-nc-topic", rows: "1", id: "st-np-idea-text" });
  const file = el("input", { type: "file", accept: "image/*", multiple: true, hidden: true, tabindex: "-1", "aria-label": "Choose pictures for the box to look at" });
  file.addEventListener("change", () => {
    take([...(file.files ?? [])]);
    file.value = "";
  });
  const act = (cls: string, onClick: () => void, ...inside: Array<Node | string>) => {
    const b = el("button", { type: "button", class: cls }, ...inside);
    b.addEventListener("click", onClick);
    return b;
  };
  const quick = act("st-np-ico st-np-quick", () => file.click(), photoIcon());
  const grow = act("st-np-ico st-np-grow", () => {
    setOpen(!open);
    input.focus({ preventScroll: true });
  });
  /** What the folded box hides. */
  const more = el("span", { class: "st-np-hid" });
  const thumbs = el("div", { class: "st-np-thumbs" });
  const add = act("btn btn-quiet st-np-add", () => file.click(), photoIcon(), "Add a picture");
  const hint = el("span", { class: "st-np-paste" });
  const count = el("span", { class: "st-np-chars" });
  const foot = el("div", { class: "st-np-refs", id: "st-np-refs" }, thumbs, add, hint, count);
  grow.setAttribute("aria-controls", foot.id);
  const told = el("p", { class: "st-np-told", role: "alert" });
  const tell = (words: string | null) => {
    told.textContent = words ?? "";
  };
  const node = el("div", { class: "st-np-box" }, el("div", { class: "st-np-box-top" }, input, more, quick, grow), foot, told, file, el("div", { class: "st-np-over", "aria-hidden": "true" }, "Drop to add"));

  /** The grown box is as tall as its text. */
  const fit = () => {
    input.style.height = "";
    if (!open) return;
    const need = input.scrollHeight;
    if (need) input.style.height = `${Math.min(need, MAX_HEIGHT)}px`;
  };
  function setOpen(on: boolean): void {
    open = on && hooks.rich();
    node.classList.toggle("is-open", open);
    input.wrap = open ? "soft" : "off";
    fit();
    if (!open) input.scrollTop = input.scrollLeft = 0;
    draw();
  }

  /** A thumbnail keeps its node while its picture is there: its button keeps the focus while the upload goes on. */
  const nodes = new Map<RefPicture, { node: HTMLElement; draw: () => void }>();
  const thumb = (picture: RefPicture) => {
    const x = act("st-np-thumb-x", () => {
      const at = hooks.refs().list.indexOf(picture);
      hooks.refs().remove(picture);
      tell(null);
      const left = thumbs.querySelectorAll<HTMLElement>(".st-np-thumb-x");
      (left[Math.min(at, left.length - 1)] ?? add).focus();
    }, closeIcon());
    x.title = "Take this picture away";
    x.setAttribute("aria-label", `Take away: ${picture.name}`);
    const pic = el("span", { class: "st-np-thumb-p" });
    const words = el("small", {});
    const again = act("st-np-thumb-r", () => {
      tell(null);
      hooks.refs().retry(picture);
    }, "Retry");
    again.title = "Send this picture again";
    const box = el("figure", { class: "st-np-thumb" }, pic, words, again, x);
    const paint = () => {
      if (picture.url && !pic.firstChild) replaceChildren(pic, [el("img", { src: picture.url, alt: picture.name })]);
      box.classList.toggle("is-failed", picture.state === "failed");
      words.hidden = picture.state === "ready";
      words.textContent = picture.state === "failed" ? "Not sent" : picture.bytes ? `Sending ${picture.pct}%` : "Reading...";
      box.title = picture.state === "failed" ? picture.why : picture.name;
      again.hidden = picture.state !== "failed" || !picture.bytes;
    };
    return { node: box, draw: paint };
  };

  function draw(): void {
    const rich = hooks.rich();
    const { list } = hooks.refs();
    const full = list.length >= MAX_REFS;
    if (open && !rich) return setOpen(false);
    if (rich) input.removeAttribute("maxlength");
    else input.maxLength = MAX_TOPIC;
    for (const p of [...nodes.keys()]) if (!list.includes(p)) nodes.delete(p);
    const shown = list.map((p) => {
      const have = nodes.get(p) ?? thumb(p);
      nodes.set(p, have);
      have.draw();
      return have.node;
    });
    if (shown.length !== thumbs.children.length || shown.some((n, i) => n !== thumbs.children[i])) replaceChildren(thumbs, shown);
    thumbs.hidden = !list.length;
    foot.hidden = !open;
    quick.hidden = open || !rich;
    grow.hidden = !rich;
    if (grow.getAttribute("aria-expanded") !== String(open)) replaceChildren(grow, [open ? chevronUpIcon(18) : chevronDownIcon(18)]);
    grow.setAttribute("aria-expanded", String(open));
    grow.title = open ? "Fold it to one line; the text and the pictures stay" : "More room: write more lines and add pictures";
    grow.setAttribute("aria-label", open ? "Fold the idea to one line" : "More room for the idea");
    const why = full ? `At most ${MAX_REFS} pictures: take one away first` : "Add a picture for the box to look at. It does not go in the post";
    for (const b of [quick, add]) {
      b.title = why;
      b.classList.toggle("is-full", full);
      b.setAttribute("aria-disabled", String(full));
    }
    quick.setAttribute("aria-label", "Add a picture");
    hint.classList.toggle("is-how", !full);
    hint.textContent = full ? `${MAX_REFS} of ${MAX_REFS}` : `or paste one with ${pasteKeys()}`;
    const n = countChars(input.value);
    count.hidden = n < COUNT_FROM;
    count.textContent = `${n.toLocaleString("en-US")} of ${MAX_NOTE.toLocaleString("en-US")}`;
    count.classList.toggle("is-over", n > MAX_NOTE);
    const lines = input.value.trim().split("\n").length;
    more.textContent = [lines > 1 ? `${lines} lines` : "", list.length ? pictures(list.length) : ""].filter(Boolean).join(", ");
    more.hidden = open || !more.textContent;
  }

  function take(files: File[]): void {
    if (!files.length || !hooks.rich()) return;
    if (hooks.locked()) return tell("Not added: the idea was already being sent.");
    const why = hooks.refs().add(files);
    if (hooks.refs().list.length) setOpen(true);
    tell(why);
  }

  for (const b of [quick, add]) {
    b.addEventListener("click", (event) => {
      if (b.getAttribute("aria-disabled") !== "true") return;
      event.stopImmediatePropagation();
      tell(`At most ${MAX_REFS} pictures. Take one away first.`);
    }, { capture: true });
  }
  input.addEventListener("input", () => {
    if (!hooks.rich() && /[\r\n]/.test(input.value)) input.value = input.value.replace(/\s*[\r\n]+\s*/g, " ");
    hooks.typed(input.value);
    if (!open && hooks.rich() && (input.value.includes("\n") || input.scrollWidth > input.clientWidth + 1)) setOpen(true);
    else {
      fit();
      draw();
    }
  });
  input.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.isComposing) return;
    // A new line belongs to the grown box; Shift and Enter on the one line grows it (its input event does that).
    if (hooks.rich() && !event.ctrlKey && !event.metaKey && (open || event.shiftKey)) return;
    event.preventDefault();
    hooks.go();
  });
  node.addEventListener("dragover", (event) => {
    if (!hooks.rich() || ![...(event.dataTransfer?.types ?? [])].includes("Files")) return;
    event.preventDefault(); // also while locked: else the frame would open the file
    if (hooks.locked()) {
      if (event.dataTransfer) event.dataTransfer.dropEffect = "none";
      return;
    }
    node.classList.add("is-over");
  });
  node.addEventListener("dragleave", () => node.classList.remove("is-over"));
  node.addEventListener("drop", (event) => {
    node.classList.remove("is-over");
    const files = [...(event.dataTransfer?.files ?? [])];
    if (!files.length || !hooks.rich()) return;
    event.preventDefault();
    take(files);
  });
  let width = 0;
  const resized = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => {
    if (input.clientWidth === width) return;
    width = input.clientWidth;
    fit();
  });
  resized?.observe(node);
  setOpen(false);
  return {
    node,
    input,
    isOpen: () => open,
    open: setOpen,
    show: (value, on) => {
      input.value = value;
      tell(null);
      setOpen(on ?? (value.trim().includes("\n") || hooks.refs().list.length > 0));
    },
    draw,
    take,
    tell,
    stop: () => resized?.disconnect(),
  };
}
