// New post (2026-12-22): an idea for the box to draft (ideaBox.ts), the kind of pictures (pictureKind.ts), "Write it myself", and under them the planned
// posts that still need a text (newPostCards.ts). Kind, page, day, time, picture and text sit in one fold, whose
// line says what will be used. What a new post may be, its body and the upload are in socialComposer.ts, where this
// was drawn until now. The Overview card's pop-up shows it too, without the cards: its list stands beside it.
//
// While it saves, every control is disabled, so a second click never adds a second post; a picture that fails after
// the post is saved keeps the screen open with Retry picture and Done.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { addSocialPost, AeRequestError, describeError, type SocialAskExtras, type SocialSlot, type SocialSlotDetail, type SocialView } from "../api";
import { button, el, replaceChildren } from "../dom";
import { calendarEventIcon, checkIcon, chevronLeftIcon, chevronRightIcon, closeIcon, linkedinIcon, photoIcon, sparkIcon, youtubeIcon } from "../icons";
import { copyText } from "../lot";
import { RequestTimeout, withTimeout } from "../requestTimeout";
import {
  type ComposerState,
  draftsPictures,
  ideaFields,
  KINDS,
  MAX_PICTURE_BYTES,
  NEW_POST_DAYS,
  newPostBody,
  nextFreeDay,
  pictureProblem,
  pictureType,
  topicProblem,
  uploadPicture,
  videoChoices,
  type Where,
  whereLabel,
  whereOf,
  wheresFor,
} from "../socialComposer";
import { rememberPost } from "../socialPosted";
import { askedIdea, CHANNEL_NAMES, draftHtml, isPhone, openUrl, watchPhone, zonedParts } from "../socialWords";
import { type CardHooks, newPostCards } from "./newPostCards";
import { buildIdeaBox } from "./ideaBox";
import { loadPictureKind, pictureFields, pictureRow } from "./pictureKind";
import { canPicture, draftAsk, longDue } from "./postSteps";
import { countChars, guard, leftBehind, LIMIT, localInput } from "./postText";
import { RefPictures } from "./refPictures";

/** Post now saves the post due this far ahead: the server wants a time after now. */
const POST_NOW_LEAD_MS = 2 * 60_000;
const DAY = 86_400_000;

export interface ComposerHooks {
  context: ExtensionContext;
  /** The channel whose page the post starts on (Fill the gap); AE when not given. */
  channel?: "ae" | "hc";
  view: () => SocialView;
  /** The When or Where changed: the list moves the dashed row (and its week) along. */
  moved: (due: number, meta: string) => void;
  /** Saved: read the card again and open the new post in the editor. */
  saved: (detail: SocialSlotDetail) => Promise<void>;
  /** Cancelled (after the guard): the view clears the composer. */
  closed: () => void;
  /** Read the card again so the list shows a saved post: the composer was taken down after its
   *  post was saved but before the post opened (*closing*: a failed picture, then another post),
   *  or a save timed out and may have made the post (the composer stays open). */
  refresh: (closing: boolean) => Promise<void>;
  backLabel: () => string;
  /** In the Social tab's stage: the planned posts that need a text, as cards under the idea line. */
  cards?: Pick<CardHooks, "filter" | "openPost">;
  /** Start with the idea line for this expert post ("Draft it for me" on its own screen). */
  pick?: string;
}

const stops = new WeakMap<HTMLElement, () => void>();

/** What was typed when the view went away under the composer (the card went off, the pop-up's X): the next
 *  New post starts with it, as the editor does with a post's unsaved text. Cancel, then Discard, keeps nothing. */
let kept: Kept | null = null;
interface Kept {
  text: string;
  /** The text is only the copy of the idea. */
  copy: boolean;
  topic: string;
  /** The pictures pasted beside the idea, and whether its box was grown. */
  refs: RefPictures;
  grown: boolean;
  /** Where and when the text was to go; *due* only when it was chosen by hand. */
  choice: Pick<ComposerState, "kind" | "where" | "tool" | "video"> & { due: number | null };
  picture: Picture | null;
  /** The fold was open. */
  open: boolean;
  touched: boolean;
  whereChosen: boolean;
  /** The expert post a topic was being picked for. */
  pick: string | null;
  /** The save that was running when it was put away has made the post: a New post that took the text up drops it. */
  landed?: () => void;
}
interface Picture {
  bytes: Uint8Array;
  url: string;
  name: string;
}
/** Topics typed for expert posts and not sent yet, by slot id: each stays until it is sent or discarded, whichever
 *  post the idea line is for meanwhile (2026-12-22). */
const unsent = new Map<string, { topic: string; due: string; refs: RefPictures }>();
const typed = new WeakMap<HTMLElement, () => Kept | null>();
/** *text* is in the plan now: the next New post, or the one that holds it already, must not offer it again. */
const dropKept = (text: Kept | null): void => {
  if (text && kept === text) {
    kept = null;
    text.refs.clear();
    if (text.picture) URL.revokeObjectURL(text.picture.url);
  } else text?.landed?.();
};
export const resetComposerKept = (): void => {
  kept = null;
  unsent.clear();
};

/** Another post or place opens, or the view closes: take the composer down, but keep everything in it. */
export function putAwayComposer(host: HTMLElement): void {
  if (composing(host)) kept = typed.get(host)?.() ?? kept;
  closeComposer(host);
}

/** True while *host* shows the composer. */
export const composing = (host: HTMLElement): boolean => host.dataset.composer === "1";

/** True while the composer in *host* saves its post or sends its picture: the view around it
 *  then ignores clicks, so nothing takes the composer down mid-save. */
export const composerBusy = (host: HTMLElement): boolean => host.dataset.busy === "1";

const redraws = new WeakMap<HTMLElement, () => void>();
/** The posts were read again, or the channel switch moved: draw New post's cards again. What is typed stays. */
export const redrawComposer = (host: HTMLElement): void => redraws.get(host)?.();

const follows = new WeakMap<HTMLElement, (channel: "ae" | "hc") => void>();
/** The switch went to *channel*: a new post whose page was not chosen by hand goes there too. */
export const followChannel = (host: HTMLElement, channel: "ae" | "hc"): void => follows.get(host)?.(channel);

/** Give the focus to what is being written: the text box while the fold shows it, else the idea line. */
export const focusComposer = (host: HTMLElement): void => (host.querySelector<HTMLElement>(".st-np-fold:not([hidden]) .sv-ed-text") ?? host.querySelector<HTMLElement>(".sv-nc-topic"))?.focus();

/** Take the composer down and drop what is in it (cancelled); see putAwayComposer. */
export function closeComposer(host: HTMLElement): void {
  stops.get(host)?.();
  stops.delete(host);
  redraws.delete(host);
  follows.delete(host);
  delete host.dataset.composer;
  delete host.dataset.dirty;
  delete host.dataset.busy;
  host.classList.remove("is-phone", "is-composer", "is-busy");
  replaceChildren(host, []);
}

function seg<T extends string>(items: Array<[T, string, SVGElement?]>, active: T, label: string, pick: (value: T) => void, disabled: (value: T) => boolean = () => false): HTMLElement {
  const group = el("div", { class: "sv-nc-seg", role: "radiogroup", "aria-label": label });
  for (const [value, text, icon] of items) {
    const b = el(
      "button",
      { type: "button", role: "radio", class: `sv-nc-opt${value === active ? " is-on" : ""}`, "aria-checked": value === active ? "true" : "false", disabled: disabled(value), "data-value": value },
      icon ?? null,
      text,
    );
    b.addEventListener("click", () => pick(value));
    group.appendChild(b);
  }
  return group;
}

/** Open the composer in *host* (the editor's panes). */
export function openComposer(host: HTMLElement, hooks: ComposerHooks): void {
  closeComposer(host);
  const view = hooks.view();
  const tz = view.rules.tz;
  const videos = videoChoices(view.slots);
  const tools = view.tools.filter((t) => t.active);
  const state: ComposerState = { kind: "own", where: hooks.channel === "hc" ? "hc-li" : "ae-li", due: nextFreeDay(view.slots, tz, Date.now()), text: "", tool: tools[0]?.id ?? null, video: videos[0] ?? null, topic: "", ownPicture: false };
  /** Pick a topic: the expert post the idea line is for, with what is typed for it. Null: a new post. */
  let forSlot: { slot: SocialSlot; topic: string; refs: RefPictures } | null = null;
  /** The new post's own pasted pictures; an expert post's are its own (`unsent`). */
  let ownRefs = new RefPictures(hooks.context);
  /** The new post's box was grown when the idea went to an expert post. */
  let grownWas = false;
  /** A server with `drafter_live` takes the longer idea, its pictures and the picture kind; an older one the line alone. */
  const rich = (): boolean => typeof hooks.view().drafter_live === "boolean";
  const refsNow = (): RefPictures => forSlot?.refs ?? ownRefs;
  let picture: Picture | null = null;
  let suggested = true;
  /** The page was chosen by hand: the Both, AE, HC switch leaves it alone. */
  let whereChosen = false;
  /** The fold was open when the idea line went to an expert post. */
  let foldWas = false;
  /** A field was changed by hand (Kind, Where, When, the tool or the video). */
  let touched = false;
  /** The idea as "Write it myself" put it in the text box; null once the person typed there. */
  let carried: string | null = null;
  /** The text is only that copy: nothing was written there, and it follows the idea. */
  const isCopy = () => carried !== null && state.text === carried;
  /** A save or an upload is in flight: every control is disabled. */
  let busy = false;
  /** The composer was taken down: an answer that lands later does nothing. */
  let alive = true;
  /** The saved post was handed to hooks.saved (it opens in the composer's place). */
  let finished = false;
  /** What was kept of this composer when the view closed over it. */
  let away: Kept | null = null;
  const flag = (on: boolean) => {
    busy = on;
    if (on) host.dataset.busy = "1";
    else delete host.dataset.busy;
  };
  /** The post exists, and only its picture is left (it failed to upload). */
  let savedDetail: SocialSlotDetail | null = null;
  const dirty = () => {
    if ((!savedDetail && (state.text.trim() || state.topic?.trim() || ownRefs.list.length || picture || touched)) || (hooks.cards && unsent.size)) host.dataset.dirty = "1";
    else delete host.dataset.dirty;
  };
  const touch = () => {
    touched = true;
    dirty();
  };
  host.dataset.composer = "1";
  host.classList.add("is-composer");
  delete host.dataset.slot;
  delete host.dataset.dirty;

  const status = el("div", { class: "sv-ed-status", "aria-live": "polite" });
  const say = (text: string, tone: "error" | "info" | "ok" = "info") => replaceChildren(status, [el("p", { class: `sv-nc-say is-${tone}` }, text)]);

  // ── the text ──
  const area = el("textarea", { class: "sv-ed-text", rows: "8", "aria-label": "Post text" });
  const placeholder = () => {
    area.placeholder = state.kind === "own" ? "Type the post here." : "Type the post, or leave it empty for the weekly drafter to write.";
  };
  const count = el("span", { class: "sv-ed-count", "aria-live": "polite" });
  const sync = () => {
    state.text = area.value;
    const n = countChars(area.value);
    count.textContent = `${n.toLocaleString("en-US")} / ${LIMIT.toLocaleString("en-US")}`;
    count.classList.toggle("is-over", n > LIMIT);
    dirty();
    syncDraft();
  };
  area.addEventListener("input", () => {
    carried = null;
    sync();
  });
  const copyIdea = () => {
    area.value = state.topic ?? "";
    carried = area.value;
    sync();
  };

  // ── When ──
  const when = el("input", { type: "datetime-local", class: "sv-nc-when-in", "aria-label": "When to post" });
  const whenHint = el("span", { class: "sv-nc-hint" });
  const setWhenRange = () => {
    const now = Date.now();
    when.min = localInput(now);
    when.max = localInput(now + NEW_POST_DAYS * DAY);
    when.value = localInput(state.due);
    whenHint.textContent = suggested ? "Suggested: the next day with no post, 9:00 AM." : "";
  };
  when.addEventListener("change", () => {
    const picked = Date.parse(when.value);
    if (Number.isNaN(picked)) return;
    state.due = new Date(when.value).getTime();
    suggested = false;
    whenHint.textContent = "";
    touch();
    moved();
  });
  const moved = () => {
    syncLine();
    hooks.moved(state.due, whereLabel(state.where));
  };

  // ── Kind, Where and their pickers ──
  const kindBox = el("div", { class: "sv-nc-field" });
  const whereBox = el("div", { class: "sv-nc-field" });
  const pickBox = el("div", { class: "sv-nc-field" });
  const fixWhere = () => {
    const allowed = wheresFor(state.kind, state.kind === "video" ? (state.video?.channel ?? null) : null);
    if (!allowed.includes(state.where)) state.where = allowed[0];
  };
  const drawChoices = () => {
    fixWhere();
    replaceChildren(kindBox, [
      el("span", { class: "sv-pane-h" }, "Kind"),
      seg(KINDS, state.kind, "Kind", (kind) => {
        state.kind = kind;
        touch();
        placeholder();
        syncDraft();
        drawChoices();
        drawRight();
        moved();
      }),
    ]);
    const allowed = wheresFor(state.kind, state.kind === "video" ? (state.video?.channel ?? null) : null);
    replaceChildren(whereBox, [
      el("span", { class: "sv-pane-h" }, "Where"),
      seg(
        (["ae-li", "hc-li", "ae-yt", "hc-yt"] as Where[]).map((w) => [w, whereLabel(w), w.endsWith("li") ? linkedinIcon(14) : youtubeIcon(14)] as [Where, string, SVGElement]),
        state.where,
        "Where",
        (where) => {
          state.where = where;
          whereChosen = true;
          touch();
          drawChoices();
          syncNow();
          syncDraft();
          moved();
        },
        (where) => !allowed.includes(where),
      ),
    ]);
    if (state.kind === "tool") {
      const select = el("select", { class: "sv-nc-select", "aria-label": "Tool to promote" });
      for (const tool of tools) select.appendChild(el("option", { value: tool.id, selected: tool.id === state.tool }, tool.name));
      select.addEventListener("change", () => {
        state.tool = select.value;
        touch();
        syncLine();
      });
      replaceChildren(pickBox, [el("span", { class: "sv-pane-h" }, "Tool"), tools.length ? select : el("p", { class: "meta" }, "No active tools. Add one in Settings, Tools.")]);
    } else if (state.kind === "video") {
      const select = el("select", { class: "sv-nc-select", "aria-label": "Video to promote" });
      for (const video of videos) {
        select.appendChild(el("option", { value: video.id, selected: video.id === state.video?.id }, `${video.title} (${CHANNEL_NAMES[video.channel] ?? video.channel})`));
      }
      select.addEventListener("change", () => {
        state.video = videos.find((v) => v.id === select.value) ?? null;
        touch();
        drawChoices();
        moved();
      });
      replaceChildren(pickBox, [el("span", { class: "sv-pane-h" }, "Video"), videos.length ? select : el("p", { class: "meta" }, "No uploads in the plan to promote yet.")]);
    } else {
      replaceChildren(pickBox, []);
    }
    pickBox.hidden = !pickBox.firstChild;
  };

  // ── the picture (right pane) ──
  const fileInput = el("input", { type: "file", accept: "image/jpeg,image/png", class: "sv-nc-file", "aria-label": "Choose a picture", tabindex: "-1" });
  const bar = el("div", { class: "sv-nc-prog", role: "progressbar", "aria-label": "Picture upload", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": "0" }, el("i", {}));
  bar.hidden = true;
  const progress = (done: number, total: number) => {
    const pct = total ? Math.round((100 * done) / total) : 0;
    bar.hidden = false;
    bar.setAttribute("aria-valuenow", String(pct));
    (bar.firstChild as HTMLElement).style.width = `${pct}%`;
  };
  const right = el("div", { class: "sv-right sv-nc-right" });
  const choose = async (file: File | undefined | null) => {
    if (!file || busy || savedDetail) return;
    // The size first: a huge file is never read into memory.
    if (file.size > MAX_PICTURE_BYTES) {
      say(`That picture is ${(file.size / 1048576).toFixed(1)} MB; the limit is 3 MB.`, "error");
      return;
    }
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (!alive) return;
    const problem = pictureProblem(bytes);
    if (problem) {
      say(problem, "error");
      return;
    }
    if (picture) URL.revokeObjectURL(picture.url);
    picture = { bytes, url: URL.createObjectURL(new Blob([bytes as BlobPart], { type: pictureType(bytes) ?? "image/jpeg" })), name: file.name };
    replaceChildren(status, []);
    dirty();
    drawRight();
  };
  fileInput.addEventListener("change", () => void choose(fileInput.files?.[0]));
  const drawRight = () => {
    state.ownPicture = !!picture;
    syncDraft();
    const upload = button("Upload", { title: "Choose a JPEG or PNG, at most 3 MB", onClick: () => fileInput.click() });
    upload.classList.add("btn-sm");
    const thumb =
      state.kind === "video"
        ? button("Use a video thumbnail", {
            title: "Share the promoted video's own thumbnail, not a picture of yours",
            onClick: () => {
              if (picture) URL.revokeObjectURL(picture.url);
              picture = null;
              dirty();
              drawRight();
            },
          })
        : null;
    thumb?.classList.add("btn-sm");
    const drop = el(
      "div",
      { class: "sv-nc-drop", role: "button", tabindex: "0", "aria-label": "Drop a picture here or press Enter to choose one" },
      photoIcon(),
      el("span", {}, "Drop a picture here"),
      el("div", { class: "sv-nc-drop-row" }, upload, thumb),
      el("small", { class: "meta" }, "JPEG or PNG, at most 3 MB."),
    );
    drop.addEventListener("click", (event) => {
      if (busy || savedDetail || (event.target as HTMLElement).closest("button")) return;
      fileInput.click();
    });
    drop.addEventListener("keydown", (event) => {
      if (busy || savedDetail) return;
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        fileInput.click();
      }
    });
    drop.addEventListener("dragover", (event) => {
      event.preventDefault();
      drop.classList.add("is-over");
    });
    drop.addEventListener("dragleave", () => drop.classList.remove("is-over"));
    drop.addEventListener("drop", (event) => {
      event.preventDefault();
      drop.classList.remove("is-over");
      void choose(event.dataTransfer?.files?.[0]);
    });
    const remove = picture
      ? button("Remove", {
          title: "Post without this picture",
          onClick: () => {
            if (picture) URL.revokeObjectURL(picture.url);
            picture = null;
            dirty();
            drawRight();
          },
        })
      : null;
    remove?.classList.add("btn-sm");
    const chosen = picture
      ? el(
          "div",
          { class: "sv-nc-chosen" },
          el("div", { class: "sv-pic" }, el("img", { src: picture.url, alt: "The picture you chose for this post" })),
          el("div", { class: "sv-nc-drop-row" }, el("small", { class: "meta sv-nc-name" }, picture.name), remove),
        )
      : state.kind === "video"
        ? el("p", { class: "meta sv-nc-note" }, "The video's thumbnail goes with this post unless you choose a picture.")
        : null;
    replaceChildren(right, [el("h5", { class: "sv-pane-h" }, "Picture"), chosen, drop, bar, fileInput]);
    if (busy || savedDetail) lock(right);
  };

  // ── the idea line: an idea, and the box drafts the post ──
  const idea = buildIdeaBox({
    rich,
    refs: refsNow,
    locked: () => busy || !!savedDetail,
    typed: (value) => {
      if (forSlot) {
        forSlot.topic = value;
        keepUnsent();
      } else {
        state.topic = value;
        if (isCopy()) copyIdea();
      }
      dirty();
    },
    go: () => {
      if (!draftBtn.disabled) void draftIt();
    },
  });
  const topicIn = idea.input;
  /** What is typed and pasted for the picked expert post, kept until it is sent. */
  function keepUnsent(): void {
    if (!forSlot) return;
    const { slot, topic, refs } = forSlot;
    // The topic of the post's last request is not typed here, so it is not unsaved either.
    if (refs.list.length || (topic.trim() && topic.trim() !== askedIdea(slot, draftAsk(slot)?.topic ?? ""))) unsent.set(slot.id, { topic, due: slot.due, refs });
    else unsent.delete(slot.id);
  }
  /** The pictures on screen moved on: an upload, a new one, one taken away. */
  const watchRefs = () => {
    refsNow().onchange = () => {
      if (!alive) return;
      keepUnsent();
      idea.draw();
      dirty();
      syncDraft();
      if (busy) lock(form);
    };
  };
  const onPaste = (event: ClipboardEvent) => {
    const files = [...(event.clipboardData?.files ?? [])].filter((f) => f.type.startsWith("image/"));
    // Copied from a document, words come with a picture of them: the words are meant.
    if (!files.length || event.clipboardData?.getData("text/plain")) return;
    if (!rich() || busy || savedDetail || !host.isConnected || host.closest("[hidden]")) return;
    // Only into the idea, or with nothing chosen on the page.
    const at = event.target as Node | null;
    if (at !== topicIn && at !== document.body && !idea.node.contains(at)) return;
    event.preventDefault();
    idea.take(files);
  };
  document.addEventListener("paste", onPaste);
  const pics = pictureRow(() => {
    syncDraft();
    cards?.draw();
  }, () => busy || !!savedDetail);
  void loadPictureKind(hooks.context).then(() => {
    if (alive) pics.draw();
  });
  /** What the request says of its pictures, on a server that takes a kind and a count. */
  const extras = (words: Exclude<ReturnType<typeof ideaFields>, string>, can: boolean): SocialAskExtras & { pictures: boolean } => ({ ...words, ...(refsNow().ids.length ? { refs: refsNow().ids } : {}), ...pictureFields(can, true) });
  // Plain buttons: the composer's busy and saved states decide when they are enabled.
  const plain = (cls: string, title: string, onClick: () => void, ...inside: Array<Node | string>) => {
    const b = el("button", { type: "button", class: `btn ${cls}`, title }, ...inside);
    b.addEventListener("click", onClick);
    return b;
  };
  const draftBtn = plain("btn-primary sv-nc-draft", "", () => void draftIt(), sparkIcon(16), "Draft it for me");
  const writeBtn = plain("btn-quiet st-np-write", "", () => writeIt(), "Write it myself");
  const forText = el("span", {});
  /** What the post's last request holds that a new one does not bring along. */
  const forLeft = el("small", { class: "st-np-left" });
  const forLine = el("p", { class: "st-np-for" }, forText, plain("btn-quiet btn-sm st-np-plain", "The idea line is for a new post again", () => pickFor(null, true), chevronLeftIcon(14), "Back to a new post"), forLeft);
  /** Topics typed for expert posts that take none any more: shown until discarded, so they can be copied. */
  const lostBox = el("div", { class: "st-np-lost", role: "status" });
  const takesTopic = (id: string): SocialSlot | null => {
    const slot = hooks.view().slots.find((s) => s.id === id);
    return slot && !slot.has_draft && draftAsk(slot) ? slot : null;
  };
  function drawLost(): void {
    if (!hooks.cards || busy) return;
    const lost = [...unsent].filter(([id]) => !takesTopic(id));
    // What the lines say, never the pictures themselves: they are megabytes.
    const key = JSON.stringify(lost.map(([id, { topic, due, refs }]) => [id, topic, due, refs.list.length]));
    if (lostBox.dataset.key === key) return; // a poll must not take a selection away
    lostBox.dataset.key = key;
    lostBox.hidden = !lost.length;
    replaceChildren(
      lostBox,
      lost.map(([id, { topic, due, refs }]) => {
        const words = el("span", {}, `The expert post planned for ${longDue(due, tz)} takes no topic any more. ${topic.trim() ? "You typed: " : ""}`, el("b", {}, topic.trim()), refs.list.length ? ` Its pictures: ${refs.list.length}.` : null);
        const drop = plain("btn-quiet btn-sm", "Throw this topic away", () => {
          refs.clear();
          unsent.delete(id);
          drawLost();
          dirty();
          topicIn.focus({ preventScroll: true });
        }, "Discard");
        return el("p", {}, words, drop);
      }),
    );
  }
  // The fold holds every other choice. Its line says what will be used, so nothing is hidden while it is closed.
  const lineText = el("span", { class: "st-np-line-t" });
  const line = plain("btn-quiet st-np-line", "Change the page, the day, the time or the picture", () => unfold(!!fold.hidden), el("span", { class: "st-np-line-h" }, "Where and when"), lineText, chevronRightIcon(16));
  const draftHint = el("p", { class: "sv-nc-hint sv-nc-draft-hint" });
  const fold = el("div", { class: "st-np-fold", id: "st-np-fold" });
  line.setAttribute("aria-controls", fold.id);
  /** An expert post's request just went out: the new post's "Where and when" would read as where that went. */
  let justSent = false;
  function unfold(on: boolean): void {
    fold.hidden = !on;
    line.setAttribute("aria-expanded", String(on));
  }
  function writeIt(): void {
    if (forSlot) return hooks.cards?.openPost(forSlot.slot.id);
    // The idea is the start of the text. It stays in its own box too, and the copy follows it until something is written here.
    if (!area.value.trim() && state.topic?.trim()) copyIdea();
    unfold(true);
    area.focus();
    area.setSelectionRange(area.value.length, area.value.length);
  }
  function syncLine(): void {
    const { channel, platform } = whereOf(state.where);
    const what =
      state.kind === "own"
        ? "your own post"
        : state.kind === "expert"
          ? "an expert post"
          : `a post for ${(state.kind === "tool" ? tools.find((t) => t.id === state.tool)?.name : videos.find((v) => v.id === state.video?.id)?.title) ?? (state.kind === "tool" ? "a tool" : "a video")}`;
    const at = zonedParts(state.due, tz);
    lineText.textContent = `${CHANNEL_NAMES[channel]} ${platform === "linkedin" ? "LinkedIn" : "YouTube Community"}, ${what}, ${at.weekday} ${at.date}, ${at.time}`;
  }
  function syncDraft(): void {
    const written = !forSlot && !!state.text.trim() && !isCopy();
    const { sending } = refsNow();
    const can = forSlot ? canPicture(forSlot.slot) : draftsPictures(state);
    const pictures = rich() ? can && pictureFields(can, true).pictures : forSlot ? draftAsk(forSlot.slot)?.pictures : can;
    draftBtn.disabled = busy || !!savedDetail || written || sending;
    draftBtn.title = written ? "Clear the text first: the box drafts only an empty post" : sending ? "It waits until the pictures are sent" : forSlot ? "Have the box draft this expert post" : "Save the post and have the box draft it";
    writeBtn.title = forSlot ? "Open this post and write it there" : "Open the text box";
    const start = `Drafting starts ${hooks.view().drafter_live ? "at once" : "within 5 minutes"}.`;
    draftHint.textContent = written ? "Clear the text to have the box draft it." : sending ? "Sending the pictures. You can draft once they are there." : `${start} Text takes about a minute${pictures ? ", pictures about two" : ""}. You can leave this page meanwhile.`;
    pics.node.hidden = !rich() || !can;
    idea.draw();
    forLine.hidden = !forSlot;
    line.hidden = !!forSlot || (justSent && !!fold.hidden);
    topicIn.placeholder = forSlot ? "Type its topic, or leave it empty" : rich() ? "Type an idea" : "Type an idea in one line";
    topicIn.setAttribute("aria-label", forSlot ? "Topic of the expert post" : rich() ? "Your idea" : "Your idea, in one line");
    if (forSlot) forText.textContent = `For the expert post planned for ${longDue(forSlot.slot.due, tz)}.`;
    forLeft.textContent = forSlot ? leftBehind(forSlot.slot) : "";
    forLeft.hidden = !forLeft.textContent;
  }
  /** Give the idea line to an expert post, or back to a new post; what was typed for each stays its own. */
  function pickFor(slot: SocialSlot | null, focus: boolean): void {
    if (busy || savedDetail) return;
    if (!forSlot) {
      foldWas = !fold.hidden;
      grownWas = idea.isOpen();
    }
    refsNow().onchange = null;
    const had = slot && unsent.get(slot.id);
    forSlot = slot ? { slot, topic: had?.topic ?? askedIdea(slot, draftAsk(slot)?.topic ?? ""), refs: had?.refs ?? new RefPictures(hooks.context) } : null;
    watchRefs();
    if (forSlot) idea.show(forSlot.topic);
    else idea.show(state.topic ?? "", grownWas);
    unfold(!forSlot && foldWas);
    replaceChildren(status, []);
    dirty();
    syncDraft();
    drawLost();
    cards?.draw();
    if (!focus) return;
    topicIn.focus({ preventScroll: true });
    form.scrollIntoView?.({ block: "nearest" });
  }
  /** The post the idea line was for takes no topic any more. Its topic goes to an empty idea line, else to drawLost. */
  function pickGone(id: string): void {
    const was = unsent.get(id);
    if (was && !state.topic?.trim() && !ownRefs.list.length) {
      state.topic = was.topic;
      if (isCopy()) copyIdea();
      ownRefs = was.refs;
      grownWas = grownWas || idea.isOpen();
      unsent.delete(id);
    }
    pickFor(null, false);
    // Else drawLost says it, with the topic.
    if (!unsent.has(id)) say("That expert post needs no topic any more, so the line is for a new post again.");
  }
  async function draftIt(): Promise<void> {
    if (busy || savedDetail) return;
    if (forSlot) return draftPicked(forSlot);
    if (state.kind !== "own") {
      unfold(true);
      return say("The box drafts an idea only as your own post. Choose Own post under Kind, or press Add to plan.", "error");
    }
    if (!(state.topic ?? "").trim()) {
      say(rich() ? "Type your idea first. The box drafts the post from it." : "Type your idea first, in one line. The box drafts the post from it.", "error");
      return topicIn.focus();
    }
    if (!refsReady()) return;
    await addToPlan(true);
  }
  /** Every pasted picture is on the server: a failed one is never left out without a word. */
  function refsReady(): boolean {
    const refs = refsNow();
    if (!rich()) {
      // A server that went back to an older version takes no pictures; they stay here.
      if (refs.list.length) say("This server takes no pictures beside an idea yet. Take them away, or try again later.", "error");
      return !refs.list.length;
    }
    if (refs.failed) {
      const why = refs.list.find((p) => p.state === "failed")?.why ?? "";
      idea.open(true);
      idea.tell(`${why} Send it again, or take it away.`);
      return false;
    }
    idea.tell(null);
    if (refs.renew()) say("The pictures were here for a day, so they are sent again. Press Draft it for me once they are there.");
    return !refs.sending;
  }
  /** The server refused a request that had pictures: it may know them no more (each is good once, for a day). */
  function refsRefused(error: unknown): string {
    return error instanceof AeRequestError && error.status === 422 && rich() && refsNow().renew(true) ? " The pictures are sent again, in case they were the reason." : "";
  }
  /** The picked expert post: its request goes out from the idea line, and its card shows the wait. */
  async function draftPicked(picked: { slot: SocialSlot; topic: string; refs: RefPictures }): Promise<void> {
    const typed = picked.topic.trim();
    // An expert post may go without a topic: the box picks one, unless there are pictures to go by.
    if (!typed && picked.refs.list.length) return say("Type its topic first: the pictures alone do not say what to write.", "error");
    const words = rich() && typed ? ideaFields(picked.topic) : (topicProblem(typed) ?? { topic: typed });
    if (typeof words === "string") return say(words, "error");
    if (!refsReady()) return;
    const refs = picked.refs.ids;
    setBusy(true);
    say("Asking the box...");
    let refused: unknown;
    const failed = await cards?.ask(picked.slot, { ...words, ...(refs.length ? { refs } : {}) }, (error) => (refused = error));
    if (!failed) {
      picked.refs.clear(); // its screen keeps what is typed at every change, so the topic goes after it
      if (unsent.get(picked.slot.id)?.topic === picked.topic) unsent.delete(picked.slot.id);
    }
    if (!alive) return;
    setBusy(false);
    if (failed) return say(`${failed}${refsRefused(refused)} Your idea stays here.`, "error");
    pickFor(null, false);
    justSent = true;
    syncDraft();
    say("The box has it: the card below shows how it goes.", "ok");
    cards?.focus(picked.slot.id);
  }

  // ── saving ──
  /** Disable every control in *root* (a save is in flight, or the post is saved). */
  const lock = (root: HTMLElement) => {
    for (const node of root.querySelectorAll<HTMLButtonElement | HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>("button, input, textarea, select")) {
      if (node.closest(".sv-ed-status")) continue; // Retry picture and Done stay usable
      node.disabled = true;
    }
    for (const node of root.querySelectorAll<HTMLElement>(".sv-nc-drop")) {
      node.setAttribute("aria-disabled", "true");
      node.tabIndex = -1;
    }
  };
  /** Busy on: disable everything. Busy off: draw the fields again as they were (their own rules
   *  for what is disabled), unless the post is saved, which keeps them locked. */
  const setBusy = (on: boolean) => {
    flag(on);
    host.classList.toggle("is-busy", on);
    host.setAttribute("aria-busy", on ? "true" : "false");
    if (on) replaceChildren(asking, []);
    if (on || savedDetail) {
      lock(form);
      return;
    }
    for (const node of [add, now, cancel, back, area, when, topicIn, draftBtn, writeBtn, line, ...form.querySelectorAll<HTMLButtonElement>(".st-np-for button, .st-np-lost button, .st-np-box button, .st-np-box input, .st-np-pics button")]) node.disabled = false;
    pics.draw();
    drawChoices();
    drawRight();
  };
  /** The picture failed after the post was saved: say so, with Retry picture and Done. */
  const pictureFailed = (detail: SocialSlotDetail, error: unknown) => {
    // Plain buttons, one click each: dom.ts button() would enable them again when the click's
    // handler settles, and a second Done would open the post twice.
    const retry = el("button", { type: "button", class: "btn btn-primary", title: "Send the picture again; the post is already saved" }, "Retry picture");
    const done = el("button", { type: "button", class: "btn btn-quiet", title: "Close New post and open the saved post" }, "Done");
    retry.addEventListener("click", async () => {
      if (retry.disabled || busy || finished) return;
      retry.disabled = done.disabled = true;
      if (await sendPicture(detail)) await finish(detail);
    });
    done.addEventListener("click", () => {
      if (done.disabled || busy || finished) return;
      retry.disabled = done.disabled = true;
      void finish(detail);
    });
    replaceChildren(status, [
      el("p", { class: "sv-nc-say is-error" }, `Post saved. The picture did not upload (${describeError(error)}).`),
      el("div", { class: "sv-nc-drop-row sv-nc-retry" }, retry, done),
    ]);
    retry.focus?.();
  };
  /** Upload the chosen picture for the saved post; true when it landed. The composer stays
   *  busy after a success, until the saved post opens in its place. */
  const sendPicture = async (detail: SocialSlotDetail): Promise<boolean> => {
    if (busy) return false;
    savedDetail = detail;
    dirty();
    if (!picture) return true;
    setBusy(true);
    for (const node of status.querySelectorAll("button")) node.disabled = true;
    try {
      await uploadPicture(hooks.context, detail.id, picture.bytes, progress);
    } catch (error) {
      if (!alive) return false;
      setBusy(false); // the post is saved: the fields stay locked
      pictureFailed(detail, error);
      return false;
    }
    return alive;
  };
  /** The post is saved with its pictures: the copies kept for the screen are given back. */
  const letGo = () => {
    ownRefs.onchange = null;
    ownRefs.clear();
    if (picture) URL.revokeObjectURL(picture.url);
  };
  const finish = async (detail: SocialSlotDetail) => {
    if (!alive || finished) return;
    finished = true;
    letGo();
    await hooks.saved(detail);
  };
  /** Save the post, then its picture. The post, or null when it was not saved; *ok* is false
   *  when the picture failed (the composer then shows Retry picture and Done). */
  const save = async (draft = false): Promise<{ detail: SocialSlotDetail; ok: boolean } | null> => {
    if (busy || savedDetail) return null;
    const words = draft && rich() ? ideaFields(state.topic ?? "") : null;
    const body = typeof words === "string" ? words : newPostBody(draft && isCopy() ? { ...state, text: "" } : state, Date.now(), draft, words ? extras(words, draftsPictures(state)) : undefined);
    if (typeof body === "string") {
      say(body, "error");
      return null;
    }
    setBusy(true);
    replaceChildren(status, [el("p", { class: "sv-nc-say is-info" }, "Saving...")]);
    let detail: SocialSlotDetail;
    try {
      detail = await withTimeout(addSocialPost(hooks.context, body));
      if (!alive) {
        // Taken down mid-save (the view closed): the text is in the plan now, so it is not offered again.
        dropKept(away);
        void hooks.refresh(true); // list the post
      }
    } catch (error) {
      if (!alive) return null;
      if (error instanceof RequestTimeout) {
        // The server may have made the post after all: list it before a second save is possible.
        replaceChildren(status, [el("p", { class: "sv-nc-say is-info" }, "No answer yet; reading the list again...")]);
        try {
          await withTimeout(hooks.refresh(false));
        } catch {
          /* the message below still says to check the list */
        }
        if (!alive) return null;
        setBusy(false);
        say(`${describeError(error)} Check the list before saving again; your text is still here.`, "error");
        return null;
      }
      setBusy(false);
      say(`Could not add the post (${describeError(error)}). Your text is still here; try again.${draft ? refsRefused(error) : ""}`, "error");
      return null;
    }
    if (!alive) return null;
    flag(false); // the post exists; sendPicture keeps everything locked from here
    const ok = await sendPicture(detail);
    if (!alive) return null;
    if (ok) {
      flag(true); // stays locked until the saved post opens
      replaceChildren(status, []);
    }
    return { detail, ok };
  };
  const addToPlan = async (draft = false) => {
    const result = await save(draft);
    if (result?.ok) await finish(result.detail);
  };
  // Plain buttons, not dom.ts button(): that helper re-enables its button when the click's
  // handler settles, and here the composer's busy and saved states decide that.
  const add = el("button", { type: "button", class: "btn btn-primary", title: "Save the post in the plan" }, "Add to plan");
  add.addEventListener("click", () => void addToPlan());
  add.prepend(checkIcon());
  const nowLabel = el("span", { class: "sv-tool-l" }, "Post now");
  const now = el("button", { type: "button", class: "btn btn-quiet", title: "Save the post, copy the text and open the site to post it" });
  now.addEventListener("click", () => void postNow());
  async function postNow(): Promise<void> {
    if (busy || savedDetail) return;
    // The clipboard write starts inside the tap, before any await (iOS drops a later one).
    const value = area.value;
    const copying = value ? copyText(value, draftHtml(value)) : Promise.resolve(false);
    const due = state.due;
    state.due = Math.max(Date.now() + POST_NOW_LEAD_MS, Math.min(due, Date.now() + POST_NOW_LEAD_MS));
    const result = await save();
    if (!result) {
      state.due = due;
      return;
    }
    const { detail } = result;
    const url = openUrl(detail, hooks.view(), value);
    if (url) {
      const armed = Date.now();
      rememberPost(detail.id, detail.platform, armed);
      try {
        await hooks.context.navigation.openExternal(url);
      } catch {
        /* the editor that opens next has Post on it */
      }
    }
    await copying;
    if (result.ok) await finish(detail);
  }
  now.classList.add("sv-nc-now");
  const syncNow = () => {
    const linkedin = whereOf(state.where).platform === "linkedin";
    now.replaceChildren(linkedin ? linkedinIcon(16) : youtubeIcon(16), nowLabel);
    now.setAttribute("aria-label", "Post now");
  };
  const leave = () => {
    if (busy) return;
    const used = touched || !!picture || (!!state.text.trim() && !isCopy());
    if (!savedDetail && !used && (hooks.cards || state.topic?.trim() || ownRefs.list.length)) {
      // Nothing was done in the form, so only the form closes: the idea stays as it is.
      if (area.value) {
        area.value = "";
        carried = null;
        sync();
      }
      unfold(false);
      replaceChildren(asking, []);
      return topicIn.focus({ preventScroll: true });
    }
    guard(host, asking, () => {
      closeComposer(host);
      const gone = hooks.cards ? [...unsent.values()].map((u) => u.refs) : [];
      if (hooks.cards) unsent.clear();
      for (const refs of [ownRefs, ...gone]) refs.clear();
      hooks.closed();
    });
  };
  const goBack = () => {
    if (busy) return;
    putAwayComposer(host);
    hooks.closed();
  };
  const cancel = button("Cancel", { title: "Close this form", onClick: leave });
  cancel.classList.add("sv-nc-cancel");
  cancel.prepend(closeIcon());
  const back = button(hooks.backLabel(), { title: "Back to the list; what you typed is kept", onClick: goBack });
  back.classList.add("sv-ed-back", "sv-nc-back");
  back.prepend(chevronLeftIcon());

  /** Cancel's question, right under it. */
  const asking = el("div", { class: "sv-nc-ask" });
  const toolbar = el("div", { class: "sv-ed-tool" }, add, now, el("span", { class: "sv-sp" }), cancel);
  const whenBox = el(
    "div",
    { class: "sv-nc-field" },
    el("span", { class: "sv-pane-h" }, "When"),
    el("label", { class: "sv-nc-when" }, calendarEventIcon(16), when),
    whenHint,
  );
  const mid = el(
    "div",
    { class: "sv-mid" },
    toolbar,
    asking,
    el(
      "div",
      { class: "sv-mid-body" },
      kindBox,
      el("div", { class: "sv-nc-two" }, whereBox, whenBox),
      pickBox,
      area,
      el("div", { class: "sv-ed-meta sv-ed-textrow" }, count),
    ),
  );
  replaceChildren(fold, [mid, right]);
  const form = el(
    "div",
    { class: "st-np-form" },
    back,
    el("h3", { class: "st-np-q" }, "What do you want to post about?"),
    forLine,
    el("div", { class: "st-np-idea" }, idea.node, el("div", { class: "st-np-go" }, draftBtn, writeBtn)),
    pics.node,
    line,
    draftHint,
    status,
    lostBox,
    fold,
  );
  lostBox.hidden = true;
  form.addEventListener("focusin", () => {
    if (!justSent || busy) return;
    justSent = false;
    syncDraft();
  });
  const cards = hooks.cards ? newPostCards({ ...hooks.cards, context: hooks.context, view: hooks.view, refresh: () => hooks.refresh(false), rich, picking: () => forSlot?.slot.id ?? null, pick: (slot) => pickFor(slot, true) }) : null;
  const place = () => host.classList.toggle("is-phone", isPhone(host));
  const unwatch = watchPhone(place, host);
  typed.set(host, () => {
    const open = forSlot ? foldWas : !fold.hidden;
    if (savedDetail || !(state.text.trim() || state.topic?.trim() || ownRefs.list.length || picture || touched || forSlot || open)) return (away = null);
    const { kind, where, tool, video } = state;
    return (away = { text: state.text, copy: isCopy(), topic: state.topic ?? "", refs: ownRefs, grown: forSlot ? grownWas : idea.isOpen(), picture, open, touched, whereChosen, pick: forSlot?.slot.id ?? null, choice: { kind, where, tool, video, due: suggested ? null : state.due } });
  });
  follows.set(host, (channel) => {
    if (whereChosen || busy || savedDetail) return;
    const next = `${channel}-${state.where.slice(3)}` as Where;
    if (next === state.where || !wheresFor(state.kind, state.kind === "video" ? (state.video?.channel ?? null) : null).includes(next)) return;
    state.where = next;
    drawChoices();
    syncNow();
    syncDraft();
    moved();
  });
  stops.set(host, () => {
    alive = false;
    document.removeEventListener("paste", onPaste);
    ownRefs.onchange = null;
    if (forSlot) forSlot.refs.onchange = null;
    idea.stop();
    cards?.stop();
    if (savedDetail && !finished) {
      letGo();
      void hooks.refresh(true);
    }
    unwatch();
  });
  place();
  const restored = kept;
  kept = null;
  if (restored) {
    area.value = restored.text;
    state.topic = restored.topic;
    if (restored.copy) carried = restored.text;
    ownRefs = restored.refs;
    idea.show(restored.topic, restored.grown);
    ({ picture, touched, whereChosen } = restored);
    // The text goes where it was written for, also when New post was opened for another channel (2026-12-21).
    // With nothing written or chosen yet, the page is that of the channel it is opened for now.
    const opened = state.where;
    const blank = !restored.text.trim() && !restored.topic.trim() && !ownRefs.list.length && !picture && !touched && !whereChosen;
    const { due, ...choice } = restored.choice;
    Object.assign(state, choice, blank ? { where: opened } : {});
    if (due !== null && due > Date.now()) {
      state.due = due;
      suggested = false;
    }
    fixWhere();
    // A channel, kind or time chosen after the restore makes it another post.
    const start = { kind: state.kind, where: state.where, due: state.due };
    restored.landed = () => {
      // A channel, kind or time chosen since then makes it another post, open or closed.
      if (state.kind !== start.kind || state.where !== start.where || state.due !== start.due) return;
      // Text that was changed since then is the user's own again.
      if (!alive) return away?.text === restored.text && away.topic === restored.topic ? dropKept(away) : undefined;
      if (busy || savedDetail || state.text !== restored.text || (state.topic ?? "") !== restored.topic) return;
      area.value = state.topic = "";
      carried = null;
      ownRefs.clear();
      if (!forSlot) idea.show("");
      if (picture && picture === restored.picture) {
        URL.revokeObjectURL(picture.url);
        picture = null;
      }
      drawRight();
      sync();
      say("That post was saved after all, so its text was taken out here.");
    };
  }
  watchRefs();
  placeholder();
  drawChoices();
  drawRight();
  setWhenRange();
  syncNow();
  sync();
  syncDraft();
  unfold(restored?.open ?? false);
  replaceChildren(host, [form, cards?.node]);
  redraws.set(host, () => {
    // The picked post got its text or was closed meanwhile: the line is for a new post again.
    if (forSlot && !busy) {
      const fresh = takesTopic(forSlot.slot.id);
      if (fresh) {
        forSlot.slot = fresh; // its day may have moved
      } else pickGone(forSlot.slot.id);
    }
    if (!busy && !savedDetail) syncDraft(); // the box may listen now, or no more
    drawLost();
    cards?.draw();
  });
  idea.draw();
  dirty();
  moved();
  drawLost();
  cards?.draw();
  if (restored && (state.text.trim() || state.topic?.trim())) say(`Unsaved text restored, for ${whereLabel(state.where)}.`);
  else if (restored && (picture || ownRefs.list.length || touched)) say(`What you chose is back, for ${whereLabel(state.where)}.`);
  const pick = hooks.cards && (hooks.pick ?? restored?.pick);
  const slot = pick ? takesTopic(pick) : null;
  if (slot) {
    pickFor(slot, false);
    if (unsent.has(slot.id)) say("Unsaved text restored, for the expert post.");
  } else if (pick) pickGone(pick);
  if (state.text.trim() || forSlot) focusComposer(host);
  else topicIn.focus();
}

