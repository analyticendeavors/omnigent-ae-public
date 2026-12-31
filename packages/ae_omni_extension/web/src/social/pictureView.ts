// A post's pictures at full size (2026-12-22): the whole picture over the page, the others as a small row under it.
//
// What it keeps to:
// - It loads the full picture, never the small tile, and a picture with motion plays here. Someone who asked their
//   system for less motion gets the still.
// - What it loaded stays until it closes, so stepping back is instant; one that failed is asked for again. The blob:
//   URLs it makes are its own and closing revokes them. A small picture's URL is the page's, and is left alone.
// - While a full picture is on its way the small one stands in, at the size the full one will have. Nothing in the
//   view moves when the full one takes over: what is said meanwhile goes beside the title, where there is room for it.
// - It picks nothing itself: "Use this one" goes through the picker's own `choose`, so a pick is saved once.
// - Its keys are heard on the window, before any dialog under it (the Overview card's pop-up holds a post too), so
//   Escape closes this alone.

import { el, replaceChildren } from "../dom";
import { checkIcon, chevronLeftIcon, chevronRightIcon, closeIcon, downloadIcon } from "../icons";
import { downloadPicture, type PixelSize } from "../socialVisual";

export interface ViewPicture {
  id: string;
  name: string;
  /** The full picture; null when it could not load. */
  load: () => Promise<Blob | null>;
  /** How large the picture being loaded will be, as soon as that is known. */
  size?: () => Promise<PixelSize | null>;
  /** What `load` gave cannot be shown: the next `load` must ask for it again. */
  broken?: (blob: Blob) => void;
  /** The small picture, for the row and to stand in for the full one. */
  small?: () => Promise<string | null>;
  /** Its animated GIF, when it has one. */
  motion?: (progress: (done: number, parts: number) => void) => Promise<Blob>;
}

export interface PictureViewHooks {
  pictures: ViewPicture[];
  /** The first one to show. */
  at: number;
  /** The post's own picture, by id, and picking another; without them there is nothing to pick. */
  pick?: { now: () => string | undefined; use: (id: string) => void };
  /** What a downloaded file is named for. */
  fileName: string;
  /** Where the focus goes on close. */
  back: () => HTMLElement | null;
  closed: () => void;
}

export interface PictureView {
  close: () => void;
  /** The pick changed, or went back: say which one the post has. */
  refresh: () => void;
  /** Something went wrong with a pick: said here, where the person looks. */
  say: (words: string) => void;
}

/** A picture that can be shown: its image has loaded. */
interface Drawn {
  blob: Blob;
  img: HTMLImageElement;
}
/** What the view has of one picture. */
interface Look {
  still?: Drawn;
  gif?: Drawn;
  /** The still, or the GIF, is on its way. */
  loading?: boolean;
  moving?: boolean;
  /** How far the GIF is. */
  progress?: string;
  /** Shown when the picture failed. */
  lost?: HTMLElement;
  small?: HTMLImageElement;
  size?: PixelSize;
}

const NO_MOTION = "Its motion could not load. This is the still picture.";
const less = (): boolean => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

export function openPictureView(hooks: PictureViewHooks): PictureView {
  const { pictures, pick } = hooks;
  const many = pictures.length > 1;
  let at = Math.min(Math.max(hooks.at, 0), pictures.length - 1);
  let closed = false;
  const looks: Look[] = pictures.map(() => ({}));
  /** The addresses made here. */
  const urls = new Set<string>();
  let shown: Blob | null = null;

  const title = el("h2", { class: "st-pv-t", id: "st-pv-title" });
  const about = el("span", { class: "st-pv-n" });
  const note = el("span", { class: "st-pv-n st-pv-note" });
  const waiting = el("p", { class: "st-pv-wait", role: "status" }, "Loading the picture...");
  const words = el("p", { class: "st-pv-say", role: "status" });
  const control = (label: string, title_: string, icon: SVGElement | null, onClick: () => void, extra = "") => {
    const b = el("button", { type: "button", class: `st-pv-b${extra}`, title: title_ }, icon, label ? el("span", {}, label) : null);
    b.addEventListener("click", onClick);
    return b;
  };
  const save = control("Download", "Save this picture as a file", downloadIcon(), () => {
    if (!shown || !downloadPicture(shown, hooks.fileName)) say("This page could not save the picture. Try again once it has loaded.");
  });
  const use = pick
    ? control("", "Put this picture in the post", null, () => {
        const { id } = pictures[at];
        if (pick.now() === id) return;
        say("");
        pick.use(id);
        refresh();
      }, " is-use")
    : null;
  const close_ = control("Close", "Close (Escape)", closeIcon(), () => close(), " is-close");
  close_.setAttribute("aria-label", "Close");
  const mid = el("div", { class: "st-pv-mid" });
  const step = (by: number) => show((at + by + pictures.length) % pictures.length);
  const arrow = (by: number, name: string) => {
    const b = el("button", { type: "button", class: `st-pv-go is-${by < 0 ? "prev" : "next"}`, "aria-label": name, title: name }, by < 0 ? chevronLeftIcon(22) : chevronRightIcon(22));
    b.addEventListener("click", () => step(by));
    return b;
  };
  const film = pictures.map((p, i) => {
    const b = el("button", { type: "button", class: "st-pv-f", "aria-label": `${i + 1} of ${pictures.length}: ${p.name}`, title: p.name });
    b.addEventListener("click", () => show(i));
    void p.small?.().then((src) => {
      if (!src || closed) return;
      const img = el("img", { src, alt: "" });
      img.addEventListener("error", () => img.remove()); // its name is on the button
      b.append(img);
      const stand = el("img", { class: "is-small", alt: `${p.name}, still loading` });
      stand.addEventListener("load", () => {
        looks[i].small = stand;
        paint(i);
      });
      stand.src = src;
    });
    return b;
  });
  const root = el(
    "div",
    { class: `st-pv${many ? "" : " is-one"}`, role: "dialog", "aria-modal": "true", "aria-labelledby": "st-pv-title" },
    el("div", { class: "st-pv-h", "aria-live": "polite" }, title, about, note),
    el("div", { class: "st-pv-do" }, save, use),
    close_,
    many ? arrow(-1, "Previous picture") : null,
    mid,
    many ? arrow(1, "Next picture") : null,
    words,
    many ? el("div", { class: "st-pv-film", role: "group", "aria-label": "All pictures" }, ...film) : null,
  );

  const say = (text: string) => {
    words.textContent = text;
  };
  const refresh = () => {
    if (!use || !pick) return;
    const on = pick.now() === pictures[at].id;
    replaceChildren(use, [on ? checkIcon() : null, el("span", {}, on ? "In the post" : "Use this one")]);
    // Not `disabled`: the button that was just pressed keeps the focus.
    use.setAttribute("aria-disabled", String(on));
    use.classList.toggle("is-on", on);
  };
  const count = (more = "") => {
    replaceChildren(about, [many ? `${at + 1} of ${pictures.length}` : "", more ? el("span", { class: "st-pv-more" }, `${many ? ", " : ""}${more}`) : null]);
  };
  /** The small picture in the box the full one will have: its own size, or what fits. */
  const standIn = ({ small, size }: Look): HTMLImageElement | undefined => {
    if (!small) return undefined;
    const ratio = small.naturalWidth / small.naturalHeight || 1;
    // Until the first piece says it: the width the pictures made for a post have.
    const width = size?.width ?? (ratio > 1.5 ? 1200 : 1080);
    small.style.setProperty("--w", String(width));
    small.style.setProperty("--h", String(size?.height ?? Math.round(width / ratio)));
    return small;
  };
  /** Show what there is of picture *i*, when it is the one on show. */
  const paint = (i: number) => {
    if (closed || i !== at) return;
    const look = looks[i];
    const drawn = look.gif ?? look.still;
    const small = drawn || look.lost ? undefined : standIn(look);
    shown = drawn?.blob ?? null;
    save.disabled = !drawn;
    const { naturalWidth: w = 0, naturalHeight: h = 0 } = drawn?.img ?? {};
    count(w ? `${w.toLocaleString("en-US")} by ${h.toLocaleString("en-US")}${look.gif ? ", motion" : ""}` : "");
    note.textContent = drawn ? (look.progress ?? "") : small ? waiting.textContent : "";
    const node = drawn?.img ?? look.lost ?? small ?? waiting;
    if (mid.firstChild !== node) replaceChildren(mid, [node]);
  };
  /** There is no picture to show: Retry, and nothing to download. */
  const lose = (i: number) => {
    const again = control("Retry", "Load the picture again", null, () => {
      show(i);
      close_.focus({ preventScroll: true });
    });
    looks[i].still = undefined;
    looks[i].loading = false;
    looks[i].lost = el("div", { class: "st-pv-wait", role: "alert" }, "The picture could not load.", again);
    paint(i);
  };
  /** Its GIF did not load, or cannot be shown: the still stays, and the next look asks for the GIF again. */
  const loseMotion = (i: number) => {
    Object.assign(looks[i], { gif: undefined, moving: false, progress: undefined });
    paint(i);
    if (!closed && i === at) say(NO_MOTION);
  };
  /** *blob* is picture *i*, or its GIF (*moving*): it is shown once its image has really loaded. */
  const draw = (i: number, blob: Blob, moving: boolean) => {
    if (closed) return;
    const look = looks[i];
    const url = URL.createObjectURL(blob);
    urls.add(url);
    const img = el("img", { alt: `${pictures[i].name}, at full size`, class: moving ? "is-motion" : undefined });
    img.addEventListener("load", () => {
      if (moving) Object.assign(look, { gif: { blob, img }, moving: false, progress: undefined });
      else Object.assign(look, { still: { blob, img }, loading: false });
      paint(i);
      if (i === at) move(i);
    });
    img.addEventListener("error", () => {
      URL.revokeObjectURL(url);
      urls.delete(url);
      if (moving) return loseMotion(i);
      pictures[i].broken?.(blob);
      lose(i);
    });
    img.src = url;
  };
  const move = (i: number) => {
    const look = looks[i];
    const { motion } = pictures[i];
    if (closed || !motion || !look.still || look.gif || look.moving || less()) return;
    look.moving = true;
    motion((done, parts) => {
      if (!look.moving) return; // it failed already; the other parts of the download still report
      look.progress = `Loading its motion... ${Math.round((done / parts) * 100)}%`;
      paint(i);
    }).then(
      (gif) => draw(i, gif, true),
      () => loseMotion(i),
    );
  };
  /** Ask for picture *i*, unless it is here or on its way. */
  const load = (i: number) => {
    const look = looks[i];
    if (look.still || look.loading) return;
    look.loading = true;
    look.lost = undefined;
    void pictures[i].load().then((blob) => (blob ? draw(i, blob, false) : lose(i)));
    void pictures[i].size?.().then((size) => {
      look.size = size ?? undefined;
      paint(i);
    });
  };
  const show = (next: number) => {
    at = next;
    // The row's focus goes along with the arrow keys.
    const inFilm = film.some((b) => b === document.activeElement);
    title.textContent = pictures[at].name;
    say("");
    refresh();
    for (const [i, b] of film.entries()) b.setAttribute("aria-current", String(i === at));
    if (inFilm) film[at].focus({ preventScroll: true });
    if (many) film[at].scrollIntoView?.({ block: "nearest", inline: "nearest" });
    load(at);
    paint(at);
    move(at);
  };

  const onKey = (event: KeyboardEvent) => {
    const { key } = event;
    if (key === "Escape") close();
    else if (many && !event.altKey && !event.ctrlKey && !event.metaKey && (key === "ArrowLeft" || key === "ArrowRight")) step(key === "ArrowLeft" ? -1 : 1);
    else if (key === "Tab") {
      const items = [...root.querySelectorAll<HTMLElement>("button:not(:disabled)")].filter((b) => getComputedStyle(b).display !== "none");
      const from = items.indexOf(document.activeElement as HTMLElement);
      const next = from < 0 ? 0 : (from + (event.shiftKey ? -1 : 1) + items.length) % items.length;
      items[next]?.focus();
    } else return event.stopPropagation(); // Enter and Space press the focused button; nothing behind hears a key
    event.preventDefault();
    event.stopImmediatePropagation();
  };
  function close(): void {
    if (closed) return;
    closed = true;
    window.removeEventListener("keydown", onKey, true);
    for (const url of urls) URL.revokeObjectURL(url);
    root.remove();
    document.documentElement.classList.remove("st-pv-on");
    hooks.closed();
    hooks.back()?.focus({ preventScroll: true });
  }
  window.addEventListener("keydown", onKey, true);
  document.documentElement.classList.add("st-pv-on"); // the page behind does not scroll
  document.body.append(root);
  show(at);
  close_.focus({ preventScroll: true });
  return { close, refresh, say };
}
