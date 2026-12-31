// The picture picker for a tool or expert post (2026-11-15). The weekly drafter makes 4 or 5
// candidates per post (branded diagrams, generated pictures and, for a clean product page, a
// screenshot), ranks them, and the server preselects the first. The open post shows the chosen one
// whole, in its own shape, and under it every candidate with its name, in rank order (2026-12-22).
// One tap picks; the pick is saved at once and the share sheet takes it. "No picture" stands under
// Picture in Change it, and the picture opens at full size (social/pictureView.ts), which picks
// through the same `choose` as the tiles.
//
// The tiles are a WAI-ARIA radio group: one tab stop (the checked tile), arrow keys move the
// pick, Space and Enter pick the focused tile. A pick shows at once; the full picture and the
// save follow once the picks stop for SETTLE_MS, so arrowing past tiles loads and writes nothing.
// The wait and the saves are kept by the visit (social/picks.ts), so a redraw loses no pick.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { chooseSocialVisual, type SocialMadeVisual, type SocialSlot, type SocialSlotDetail } from "./api";
import { button, el, replaceChildren } from "./dom";
import { arrowsMaximizeIcon } from "./icons";
import { withTimeout } from "./requestTimeout";
import { type Pick, type Picks, SETTLE_MS } from "./social/picks";
import { relinkComment } from "./social/postSteps";
import {
  downloadPicture,
  forgetPreview,
  loadMotion,
  loadPreview,
  loadVisual,
  motionCandidate,
  motionOn,
  revokeMotionUrl,
  setMotion,
  sharedVisual,
  showPictureUrl,
  spoilVisual,
  visualUrl,
} from "./socialVisual";

export { SETTLE_MS };

/** Where the picture goes, said under it (the editor's single-picture row says the same). */
export const HINT_SHEET = "Goes into the share sheet with the text. Long-press to save it.";

/** Under the Still | Motion switch; the second line shows while Motion is on. */
export const HINT_MOTION = "Motion is this picture animated: a looping GIF file to upload to LinkedIn.";
export const HINT_MOTION_ON = "Copy picture still copies the still, not the GIF.";
export const MOTION_FAILED = "The motion could not load, so this is back on Still. Tap Motion to try again.";

export const MOTION_BROKEN = "This GIF could not be shown. Still is selected.";
export const MOTION_REFRESHED = "The post refreshed while the motion was loading, so this is on Still. Tap Motion again.";

export interface PickerHooks {
  context: ExtensionContext;
  /** The post; its `visual`, `visual_choice` and `visual_choice_by` follow the pick. */
  slot: SocialSlot;
  /** The visit's picks, which outlive this drawing. */
  picks: Picks;
  /** The share sheet is the way out on this device (the hint says long-press, not right-click). */
  sheet: boolean;
  /** The pick changed and settled (or went back): the editor waits for the new picture before Share. */
  picked: () => void;
  /** A pick is showing but not settled yet: the editor holds Share until it is. */
  settling: () => void;
  /** The server saved a pick: the card reads again so its other views share the same picture. */
  saved: () => void;
  /** The server refused the pick; it has gone back already. */
  failed: (message: string) => void;
  /** Load the picture again after it failed. */
  retry: () => void;
  /** The picture came, but cannot be shown: it counts as failed now. */
  broken: () => void;
  /** Open a picture at full size: *id*, else the one the post has, else the first. */
  full: (id?: string) => void;
  /** The post is posted or skipped: its picture shows, and nothing can be picked. */
  closed: boolean;
}

export interface Picker {
  node: HTMLElement;
  /** Pick a candidate by its id, or "none". */
  choose: (choice: string) => void;
}

const KIND: Record<SocialMadeVisual["kind"], string> = {
  diagram: "Diagram",
  picture: "Picture",
  screenshot: "Screenshot",
};

/** The words for the current pick: "1 of 5 · Screenshot: A real skin · the drafter's pick". */
export function pickLabel(slot: SocialSlot): string {
  const made = slot.visuals ?? [];
  if (slot.visual_choice === "none") return "No picture: this post shares the text only.";
  const at = made.findIndex((m) => m.id === slot.visual_choice);
  if (at < 0) return "";
  const who = slot.visual_choice_by === "reid" ? "your pick" : "the drafter's pick";
  return `${at + 1} of ${made.length} · ${KIND[made[at].kind]}: ${made[at].label} · ${who}`;
}

/** The picture as a button that opens it at full size. */
export function openPicture(img: HTMLImageElement, full: () => void): HTMLElement {
  const open = el("button", { type: "button", class: "st-pic-open", title: "See it at full size", "aria-label": `${img.alt.replace(/\.$/, "")}. See it at full size`, "data-k": "open-picture" }, img);
  open.addEventListener("click", full);
  return open;
}

/** The bar under a picture: what it is, and Full size. */
export function pictureBar(words: string, full: () => void): HTMLElement {
  const open = el("button", { type: "button", class: "st-pic-full", title: "See it at full size", "data-k": "full-size" }, arrowsMaximizeIcon(16), "Full size");
  open.addEventListener("click", full);
  return el("div", { class: "st-pic-bar" }, el("b", {}, words), open);
}

function apply(slot: SocialSlot, choice: string, by: SocialSlot["visual_choice_by"] = "reid"): void {
  slot.visual_choice = choice;
  slot.visual_choice_by = by;
  const made = (slot.visuals ?? []).find((m) => m.id === choice);
  // The editor's slot is the post's detail: its diagram link follows the pick.
  const detail = slot as SocialSlotDetail;
  if (made?.diagram_url) detail.diagram_steps = { url: made.diagram_url };
  else delete detail.diagram_steps;
  relinkComment(detail);
  if (made) {
    slot.visual = { kind: "made", key: `${made.id}:${made.key}` };
    delete slot.visual_note;
  } else {
    delete slot.visual;
    slot.visual_note = "No picture: you picked none.";
  }
}

/** The row is there to pick from: one picture needs none, unless the post has none now; a closed post has nothing to pick. */
export const rowShown = (slot: SocialSlot): boolean => slot.state === "planned" && ((slot.visuals?.length ?? 0) > 1 || (!!slot.visuals?.length && !slot.visual));

export function buildPicker(hooks: PickerHooks): Picker {
  const { context, slot } = hooks;
  const made = slot.visuals ?? [];
  const main = el("div", { class: "sv-pick-main" });
  const label = el("p", { class: "sr-only sv-pick-label", "aria-live": "polite" });
  const strip = el("div", { class: "sv-pick-strip", role: "radiogroup", "aria-label": "Picture for this post" });
  // Copy picture and Download sit right under the picker, so only the share sheet needs a hint.
  const hint = hooks.sheet ? el("p", { class: "meta sv-pick-hint" }, HINT_SHEET) : null;

  const tiles: HTMLButtonElement[] = [];
  const said: HTMLElement[] = [];
  const bar = pictureBar("", () => hooks.full());
  const words = bar.firstElementChild as HTMLElement;

  const still = el("button", { type: "button", class: "sv-pick-mode" }, "Still");
  const moving = el("button", { type: "button", class: "sv-pick-mode" }, "Motion");
  const getFile = el("button", { type: "button", class: "sv-pick-get", "aria-label": "Get the file: the animated GIF" }, "Get the file");
  const motionHint = el("p", { class: "meta sv-pick-motion-hint" });
  const motionNote = el("p", { class: "meta sv-pick-motion-note", "aria-live": "polite" });
  const motionRow = el(
    "div",
    { class: "sv-pick-motion" },
    el("div", { class: "sv-pick-modes", role: "group", "aria-label": "Still picture or motion" }, still, moving),
    getFile,
    motionHint,
    motionNote,
  );

  const showSwitch = () => {
    const on = motionOn(slot);
    motionRow.hidden = hooks.closed || motionCandidate(slot) === null;
    still.setAttribute("aria-pressed", on ? "false" : "true");
    moving.setAttribute("aria-pressed", on ? "true" : "false");
    still.classList.toggle("is-on", !on);
    moving.classList.toggle("is-on", on);
    getFile.hidden = !on || !sharedVisual(slot);
    motionHint.textContent = on ? `${HINT_MOTION} ${HINT_MOTION_ON}` : HINT_MOTION;
  };

  /** Motion cannot go on: back to Still, say why, and let Share go again. */
  const backToStill = (why: string) => {
    setMotion(slot, false);
    motionNote.textContent = why;
    showMain();
    hooks.picked();
  };

  /** The large preview with Motion on: progress while the GIF loads, then the GIF in an <img>. */
  const showMoving = () => {
    const key = slot.visual?.key;
    const progress = el("div", { class: "sv-pick-img is-loading" }, "Loading motion...");
    // Still wanted: the same picture, still on Motion, and nothing redrew the preview since.
    const current = () => slot.visual?.key === key && motionOn(slot) && progress.parentNode === main;
    replaceChildren(main, [progress]);
    void loadMotion(context, slot, (done, parts) => {
      progress.textContent = `Loading motion... ${Math.round((done / parts) * 100)}%`;
    }).then(
      (blob) => {
        if (!current()) return;
        const url = showPictureUrl(`motion|${slot.id}`, blob);
        const img = url
          ? el("img", { class: "sv-pick-img is-motion", src: url, alt: `The animated picture for this post: ${pickLabel(slot)}` })
          : null;
        img?.addEventListener("error", () => {
          if (main.contains(img)) backToStill(MOTION_BROKEN);
        });
        replaceChildren(main, [img ? openPicture(img, () => hooks.full()) : el("div", { class: "sv-pick-img is-failed" }, "Motion is ready but cannot show here")]);
        showSwitch();
        hooks.picked();
      },
      () => {
        if (current()) backToStill(MOTION_FAILED);
      },
    );
  };

  const switchTo = (on: boolean) => {
    if (on === motionOn(slot)) return;
    setMotion(slot, on);
    motionNote.textContent = "";
    const wait = on && !sharedVisual(slot);
    if (wait) hooks.settling(); // Share waits for the GIF
    showMain();
    if (!wait) hooks.picked();
  };
  still.addEventListener("click", () => switchTo(false));
  moving.addEventListener("click", () => switchTo(true));
  getFile.addEventListener("click", () => {
    const blob = sharedVisual(slot);
    if (!blob || !downloadPicture(blob, slot.title ?? slot.tool ?? slot.id)) {
      motionNote.textContent = "This page cannot save the file here. Long-press or right-click the picture to save it.";
    }
  });

  const showMain = () => {
    revokeMotionUrl(slot.id);
    showSwitch();
    if (motionOn(slot)) {
      showMoving();
      return;
    }
    if (!slot.visual) {
      replaceChildren(main, [el("div", { class: "sv-pick-img is-none" }, "No picture")]);
      return;
    }
    const key = slot.visual.key;
    replaceChildren(main, [el("div", { class: "sv-pick-img is-loading" }, "Loading image...")]);
    void loadVisual(context, slot).then((blob) => {
      if (slot.visual?.key !== key || motionOn(slot)) return; // picked again, or on Motion now
      const url = blob ? visualUrl(blob) : null;
      const lost = () => {
        const again = button("Retry", { title: "Load the picture again", onClick: hooks.retry });
        again.dataset.k = "retry-picture";
        replaceChildren(main, [el("div", { class: "sv-pick-img is-failed" }, "The picture could not load.", again)]);
      };
      if (!blob) return lost();
      if (!url) return replaceChildren(main, [el("div", { class: "sv-pick-img is-failed" }, "The picture is ready, but cannot show here.")]);
      const img = el("img", { class: "sv-pick-img", src: url, alt: `The picture shared with this post: ${pickLabel(slot)}` });
      img.addEventListener("error", () => {
        if (!main.contains(img)) return;
        spoilVisual(slot, blob);
        lost();
        hooks.broken();
      });
      replaceChildren(main, [openPicture(img, () => hooks.full())]);
    });
  };

  const showChecked = () => {
    for (const [i, tile] of tiles.entries()) {
      const on = made[i].id === slot.visual_choice;
      tile.setAttribute("aria-checked", on ? "true" : "false");
      tile.tabIndex = on ? 0 : -1;
      tile.classList.toggle("is-on", on);
      said[i].textContent = on ? "In the post" : "Use this one";
    }
    if (!tiles.some((t) => t.tabIndex === 0) && tiles[0]) tiles[0].tabIndex = 0;
    label.textContent = pickLabel(slot);
    strip.hidden = !rowShown(slot);
    words.textContent = strip.hidden ? (made.find((m) => m.id === slot.visual_choice) ?? made[0]).label : `${made.length} ${made.length > 1 ? "pictures" : "picture"} to pick from`;
  };

  const choose = (choice: string) => {
    if (choice === slot.visual_choice) return;
    setMotion(slot, false); // every pick starts on Still
    apply(slot, choice);
    showChecked();
    motionNote.textContent = "";
    motionRow.hidden = true; // back once the pick settles
    hooks.settling();
    // The post's own picture (c0) is no made one: its key is not a sha.
    hooks.picks.pick(choice, choice === "c0" ? undefined : made.find((m) => m.id === choice)?.key);
  };

  made.forEach((entry, i) => {
    const name = `${i + 1} of ${made.length}: ${KIND[entry.kind]}, ${entry.label}`;
    const frame = el("span", { class: "st-pic-frame" });
    const state = el("span", { class: "st-pic-state" });
    const tile = el(
      "button",
      { type: "button", role: "radio", class: "sv-pick-tile", "aria-label": name, title: name, "data-k": `pick-${entry.id}` }, // a redraw gives the focus back to this choice
      frame,
      el("b", {}, entry.label),
      state,
    );
    const retry = button("Retry", {
      title: "Load this small picture again",
      onClick: () => {
        if (document.activeElement === retry) tile.focus({ preventScroll: true }); // the button goes away; focus picks nothing
        fill();
      },
    });
    retry.classList.add("st-pic-again");
    retry.setAttribute("aria-label", `Retry: ${entry.label}`);
    retry.dataset.k = `retry-${entry.id}`;
    const fill = () => {
      retry.hidden = true;
      replaceChildren(frame, []);
      const lost = () => {
        replaceChildren(frame, [el("span", { class: "st-pic-lost" }, "Could not load")]);
        retry.hidden = false;
      };
      void loadPreview(context, slot.id, entry).then((blob) => {
        if (!blob) return lost();
        const url = visualUrl(blob);
        if (!url) return;
        const img = el("img", { src: url, alt: "" });
        img.addEventListener("error", () => {
          forgetPreview(slot.id, entry);
          lost();
        });
        replaceChildren(frame, [img]);
      });
    };
    fill();
    tile.addEventListener("click", () => choose(entry.id));
    tile.addEventListener("keydown", (event) => {
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
      if (step === undefined) return;
      event.preventDefault();
      const next = (i + step + tiles.length) % tiles.length;
      tiles[next].focus();
      choose(made[next].id);
    });
    tiles.push(tile);
    said.push(state);
    const zoom = el("button", { type: "button", class: "st-pic-zoom", "aria-label": `See at full size: ${entry.label}`, title: "See it at full size", "data-k": `zoom-${entry.id}` }, arrowsMaximizeIcon(14));
    zoom.addEventListener("click", () => hooks.full(entry.id));
    strip.append(el("div", { class: "st-pic-tile", role: "presentation" }, tile, retry, zoom));
  });
  const pick: Pick | null = hooks.picks.bind(slot, {
    send: (choice, sha) => withTimeout(chooseSocialVisual(context, slot.id, choice, sha)),
    settled: () => {
      showMain();
      hooks.picked();
    },
    saved: hooks.saved,
    refused: (back, why) => {
      apply(slot, back.choice, back.by);
      showChecked();
      showMain();
      hooks.picked();
      hooks.failed(why);
    },
  });
  if (pick) apply(slot, pick.choice, pick.by);
  // A redraw keeps a loaded GIF on show. One still loading goes back to Still and says so; the
  // new Share button is not waiting for it, and the old load must not touch the new editor.
  if (motionOn(slot) && !sharedVisual(slot)) {
    setMotion(slot, false);
    motionNote.textContent = MOTION_REFRESHED;
  }
  showChecked();
  showMain();
  bar.hidden = hooks.closed && !slot.visual;
  return { node: el("div", { class: "sv-pick" }, main, motionRow, bar, strip, label, hint), choose };
}
