// The open post (2026-12-21): the post as LinkedIn shows it, edited in place with its picture under it, and beside
// it the numbered steps that get it posted. It replaced the old editor, in the Social tab's stage and in the
// Overview card's pop-up alike.
//
// What it keeps to:
// - One read when it opens (POST /social/slot) and the picture, no more.
// - The text is saved by the post's saver alone (postSave.ts), which outlives every drawing here: a saved edit
//   stops the weekly run from drafting the post, so only typing saves.
// - A visit is one opening of a post. What it holds outlives a redraw, and an answer that comes after the visit
//   ended touches nothing, also when the same post was opened again since.
// - A check on a step is taken back when what the step used has changed (`print`).
// - Every clipboard write, share and openExternal starts inside the tap, before any await (iOS drops later ones).
// - Opening LinkedIn never copies the text over a picture that was just copied: the link carries the text.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import {
  deleteSocial,
  describeError,
  linkSocialPosted,
  markSocialPosted,
  reopenSocial,
  requestSocialDraft,
  rescheduleSocial,
  sendSocialDbx,
  skipSocial,
  type SocialSlotDetail,
  type SocialThumb,
  type SocialView,
} from "../api";
import { button, el, notice, replaceChildren } from "../dom";
import { calendarEventIcon, checkIcon, chevronLeftIcon, copyIcon, dotsIcon, downloadIcon, externalLinkIcon, pencilIcon, photoIcon, skipIcon, socialIcon, trashIcon } from "../icons";
import { copyText } from "../lot";
import { maybeDone, RequestTimeout, withTimeout } from "../requestTimeout";
import { ADD_CLOSING_HINT, CLOSING_LINE, CLOSING_TOO_LONG, DRAFT_HAS_LINK, LINK_CANNOT_OPEN, LINK_COPIED, LINK_OPENED, NOT_ARCHIVED, STRIP_HEADING, VISUAL_HINT, withClosingLine } from "../socialCollab";
import { pictureProblem, uploadPicture } from "../socialComposer";
import { dbxButton, dbxChip, dbxWanted } from "../socialDbx";
import { longWhen, pictureDetail, postFiles } from "../socialPanes";
import { buildPicker, openPicture, pictureBar, rowShown } from "../socialPicker";
import { forgetPost, rememberPost } from "../socialPosted";
import { probeShare, shareAvailable, shareToLinkedin, usesShareSheet } from "../socialShare";
import { copyPicture, downloadPicture, dropMotion, isOwnVisual, loadedThumb, loadedVisual, loadGif, loadPreview, loadThumb, loadVisual, lookAtVisual, measure, spoilThumb, spoilVisual, thumbState, visualSize, visualState, visualUrl } from "../socialVisual";
import { boldFirstLine, draftHtml, ideaOf, isFirstLineBold, isPhone, openUrl, slotTitle, unboldFirstLine, watchPhone, zonedParts } from "../socialWords";
import { cardHead, dueLine, firstLook, mirrorText } from "./postCard";
import { type Asker, savedFirst, wayOut } from "./postLeave";
import { isBusy, onBusy, once, runningChange } from "./postLock";
import { buildFacts } from "./facts";
import { noteDeleted } from "./gone";
import { loadPictureKind, pictureFields } from "./pictureKind";
import { Picks } from "./picks";
import { openPictureView, type PictureView, type ViewPicture } from "./pictureView";
import { buildRequest } from "./postRequest";
import { forgetSaver, type PostSaver, saverFor } from "./postSave";
import { canUpload, draftAsk, fileOnly, firstComment, nextStep, pictureLater, postSteps, shortDue, type Step, type StepId, weeklyRun } from "./postSteps";
import {
  again,
  askedWhole,
  cancelledDraft,
  activeRequest,
  countChars,
  IMAGE_WAIT_MS,
  initialStarter,
  isGone,
  LIMIT,
  localInput,
  moveDefault,
  postUrlProblem,
  requestLine,
  retryNote,
  RESCHEDULE_AHEAD_DAYS,
  RESCHEDULE_BACK_DAYS,
  rescheduleRange,
} from "./postText";

const DAY = 86_400_000;
/** The buttons (`data-k`) that change the post itself: one at a time. */
const LOCKED = new Set(["step-posted", "bar-posted", "skip-now", "move-now", "reopen", "top-reopen", "link-save", "delete-now", "delete-keep"]);
const GONE = "This post was deleted.";
const GONE_UNSAVED = "This post was deleted, so its text cannot be saved. Copy the text if you still need it, then go back.";

export interface PostHooks {
  context: ExtensionContext;
  /** The newest view, for the channel ids and the time zone. */
  view: () => SocialView | null;
  /** Read the card again after a change (the calendar and the list follow). */
  changed: () => Promise<void>;
  /** The post closed (or went away): the view clears its selection. */
  closed: () => void;
  /** The post does not exist any more, and its page is closed: *words* say so. *out* is the way out that was pressed
   *  while it was being deleted, if any; else the view goes back to where the post was opened from. */
  deleted: (words: string, out: (() => void) | null) => void;
  /** The pop-up only: its own way back, "Week" or "Month". The stage's head has the back button there. */
  backLabel?: () => string;
  /** The stage only: New post with its idea line for this expert post's topic. */
  pickTopic?: () => void;
  /** The stage only: where Posted leads, and going there. *undo* reopens the post. */
  posted?: { leadsTo: () => "late" | "calendar"; go: (undo: () => Promise<void>) => void };
}

/** What this visit to a post holds across redraws. */
interface Visit extends Asker {
  /** Posted or Skip is on its way: nothing can be typed that would have no post to go to. */
  frozen: boolean;
  /** Discard was pressed and its wait is not over: what is typed now would be thrown away with the rest. */
  discarding: boolean;
  /** The last message, under the card. */
  status: HTMLElement;
  /** The steps that are done, each with what it used. */
  done: Map<StepId, string>;
  /** The text box is open on a post with no draft yet. */
  writing: boolean;
  /** The picture is what the clipboard holds now. */
  copied: boolean;
  /** A copy of the picture is on its way to the clipboard. */
  copying: Promise<void> | null;
  /** The picture was downloaded, because the browser would not copy it. */
  downloaded: boolean;
  panel: "move" | "skip" | "picture" | "delete" | null;
  /** The link typed so far, the box for it, and the Move panel's time. */
  postUrl: HTMLInputElement;
  linkOpen: boolean;
  when: HTMLInputElement | null;
  moreOpen: boolean;
  /** The pictures at full size, while they are open; a redraw with the same pictures (`zoomed`) leaves them open. */
  zoom: PictureView | null;
  zoomed: string;
  /** Draw the open post's picture again. */
  redrawPicture: () => void;
  /** Its picks: the one that waits, the last one saved, and the save on its way. */
  picks: Picks;
  /** What the open post's picture is, and picking another one. */
  picking: { now: () => string | undefined; choose: (choice: string) => void } | null;
  /** The file links that were opened, or refused: their buttons copy the link now. */
  opened: Set<string>;
  changed: () => Promise<void>;
  /** Mark this post posted, as its own step does. */
  posted?: () => Promise<void>;
}

/** Make the text box of *visit* read-only, or not, as the visit says; also after a redraw. */
function lockText(host: HTMLElement, visit: Visit): void {
  if (visits.get(host) !== visit) return;
  for (const box of host.querySelectorAll<HTMLTextAreaElement>(".st-post-text:not(.is-closed) .sv-ed-text")) box.readOnly = visit.frozen || visit.discarding;
}

const visits = new WeakMap<HTMLElement, Visit>();
const stops = new WeakMap<HTMLElement, () => void>();

/** Leave the post in *host*: a running change ends first, then its text is saved, or asked about when it cannot be. */
export function leavePost(host: HTMLElement, go: () => void): void {
  const visit = visits.get(host);
  // A post that is not read yet has nowhere to ask: its text is kept.
  if (!visit?.ask.isConnected) return go();
  wayOut(visit, () => visits.get(host) === visit, go);
}

/** "Did you post it?" about the open post: the same action as its own Posted; null when it is not open. */
export const markOpenPosted = (host: HTMLElement, slotId: string): Promise<void> | null => (host.dataset.slot === slotId ? (visits.get(host)?.posted?.() ?? null) : null);

export function openPost(host: HTMLElement, slotId: string, hooks: PostHooks): void {
  if (visits.has(host)) endVisit(host);
  const saver = saverFor(hooks.context, slotId);
  const visit: Visit = {
    saver,
    ask: el("div", { class: "st-post-ask" }),
    leaving: 0,
    out: null,
    led: false,
    frozen: false,
    discarding: false,
    still: (on) => {
      visit.discarding = on;
      lockText(host, visit);
    },
    status: el("div", { class: "sv-ed-status", "aria-live": "polite" }),
    done: new Map(),
    writing: false,
    copied: false,
    copying: null,
    downloaded: false,
    panel: null,
    postUrl: el("input", { type: "url", class: "sv-ed-url", placeholder: "Post link (optional)", "aria-label": "Link to the finished post (optional)", maxlength: "490", "data-k": "post-url" }),
    linkOpen: false,
    when: null,
    moreOpen: false,
    zoom: null,
    zoomed: "",
    redrawPicture: () => undefined,
    picks: new Picks(),
    picking: null,
    opened: new Set(),
    changed: hooks.changed,
  };
  visits.set(host, visit);
  host.classList.add("st-post-host");
  // The calendar's row is shown at once; its buttons and its text wait for the post itself.
  const known = hooks.view()?.slots.find((s) => s.id === slotId);
  host.classList.toggle("is-phone", isPhone(host));
  replaceChildren(host, known ? [backButton(host, hooks), firstLook(known, hooks.view())] : [el("p", { class: "meta", role: "status" }, "Loading the post...")]);
  host.dataset.slot = slotId;
  void saver.read().then(
    (detail) => {
      if (visits.get(host) !== visit) return;
      draw(host, detail, hooks);
      if (saver.unsaved) replaceChildren(visit.status, [notice("Unsaved edits restored.", "info")]);
    },
    (error: unknown) => {
      if (visits.get(host) !== visit) return;
      const gone = () => goneNow(host, slotId, hooks, GONE);
      if (isGone(error)) return saver.idle ? gone() : keptText(host, saver, gone);
      delete host.dataset.slot; // a later click on the same post tries again
      const retry = button("Retry", { kind: "primary", title: "Read the post again", onClick: () => openPost(host, slotId, hooks) });
      const leave = button(hooks.posted ? "Calendar" : "Close", {
        title: "Close this post",
        onClick: () => {
          closePost(host);
          hooks.closed();
        },
      });
      if (hooks.posted) leave.prepend(chevronLeftIcon());
      replaceChildren(host, [notice(`This post could not be read (${describeError(error)}).`, "error"), el("div", { class: "st-post-btns" }, retry, leave)]);
    },
  );
}

/** The post was deleted while its text, kept here from an earlier look, was never saved: the text alone, to be copied. *leave* gives it up. */
function keptText(host: HTMLElement, saver: PostSaver, leave: () => void): void {
  const area = el("textarea", { class: "sv-ed-text", readonly: true, rows: "8", "aria-label": "Text that was not saved" });
  area.value = saver.box;
  const said = el("div", { "aria-live": "polite" });
  const copy = button("Copy the text", {
    kind: "primary",
    title: "Copy the text that was not saved",
    onClick: async () => {
      const ok = await copyText(area.value, draftHtml(area.value));
      replaceChildren(said, [ok ? notice("Copied the text.", "ok") : notice("The clipboard refused the copy. Select the text and copy it by hand.", "error")]);
    },
  });
  const back = button("Go back", { title: "Leave this post and give the text up", onClick: leave });
  replaceChildren(host, [notice(GONE_UNSAVED, "error"), area, el("div", { class: "st-post-btns" }, copy, back), said]);
}

/** Post *slotId* does not exist any more: nothing of it is kept, and its page closes when it is still open in *host*. */
function goneNow(host: HTMLElement, slotId: string, hooks: PostHooks, words: string): void {
  forgetSaver(slotId);
  forgetPost(slotId); // "Did you post it?" has nothing to ask about
  noteDeleted(slotId, hooks.view());
  const visit = visits.get(host);
  if (visit?.saver.id !== slotId) return void hooks.changed();
  closePost(host);
  hooks.deleted(words, visit.out);
}

/** The visit is over: typed text goes out, and the card is read once if anything was saved (its preview words changed). */
function endVisit(host: HTMLElement): void {
  const { saver, changed, zoom } = visits.get(host) as Visit;
  visits.delete(host);
  zoom?.close();
  stops.get(host)?.();
  stops.delete(host);
  dropMotion(saver.id);
  saver.onchange = null;
  saver.leave();
  void saver.settled().then(() => {
    if (saver.wrote) void changed();
    saver.wrote = false;
  });
}

export function closePost(host: HTMLElement): void {
  if (!visits.has(host)) return;
  endVisit(host);
  delete host.dataset.slot;
  host.classList.remove("is-phone", "st-post-host");
  replaceChildren(host, []);
}

/** The pop-up's way back on a phone (the stage has its own in its head). */
function backButton(host: HTMLElement, hooks: PostHooks): HTMLElement | null {
  if (hooks.posted) return null;
  const back = button(hooks.backLabel?.() ?? "Week", {
    title: "Back to the list",
    onClick: () =>
      leavePost(host, () => {
        closePost(host);
        hooks.closed();
      }),
  });
  back.classList.add("st-post-back");
  back.dataset.k = "back";
  back.prepend(chevronLeftIcon());
  return back;
}

/** The first of the controls *keys* (`data-k`) that the post as drawn now has; without any, the next step. */
function focusTarget(host: HTMLElement, ...keys: (string | undefined)[]): HTMLElement | null {
  const there = [...host.querySelectorAll<HTMLElement>("[data-k]")].filter((n) => !n.closest("[hidden]") && !(n as HTMLButtonElement).disabled);
  for (const key of keys) {
    const wanted = there.find((n) => n.dataset.k === key);
    if (wanted) return wanted;
  }
  return host.querySelector<HTMLElement>('.st-step.is-next button, [data-k="reopen"]');
}

/** Run *redraw*, then put the focus back on the control with the same `data-k`. */
function keepFocus(host: HTMLElement, redraw: () => void): void {
  const had = document.activeElement instanceof HTMLElement && host.contains(document.activeElement) ? document.activeElement : null;
  const key = had?.dataset.k;
  const range = had instanceof HTMLTextAreaElement ? [had.selectionStart, had.selectionEnd] : null;
  redraw();
  if (!key || document.activeElement === had) return; // a control that moved in the page lost the focus too
  const next = focusTarget(host, key);
  next?.focus({ preventScroll: true });
  if (range && next instanceof HTMLTextAreaElement) next.setSelectionRange(range[0], range[1]);
}

function draw(host: HTMLElement, detail: SocialSlotDetail, hooks: PostHooks): void {
  keepFocus(host, () => drawNow(host, detail, hooks));
}

function drawNow(host: HTMLElement, detail: SocialSlotDetail, hooks: PostHooks): void {
  void probeShare(hooks.context).then(() => renderSide?.()); // cached after the first ask; the tap reads the answer
  stops.get(host)?.();
  const { context } = hooks;
  const view = hooks.view();
  const tz = view?.rules.tz ?? "UTC";
  const slot = detail;
  const visit = visits.get(host) as Visit;
  const { saver, status, postUrl } = visit;
  const linkedin = slot.platform === "linkedin";
  const site = linkedin ? "LinkedIn" : "YouTube";
  const closed = slot.state !== "planned";
  const starter = slot.draft ? "" : initialStarter(slot, view?.channel_names);
  if (slot.draft || slot.kind === "expert" || saver.unsaved) visit.writing = true;
  if (visit.writing) saver.begin(starter);

  /** style.css shows the bottom bar where the steps scroll away. */
  const hasBar = () => !closed && getComputedStyle(bar).display === "grid";
  /** Where the bottom bar shows, the answer stands right above it: under the card it would be out of sight. */
  const placeStatus = () => {
    if (closed) return;
    const barred = hasBar();
    if (barred && status.parentElement !== foot) foot.prepend(status);
    else if (!barred && foot.contains(status)) visit.ask.after(status);
  };
  const say = (words: string, tone: "error" | "info" | "ok", ...more: Node[]) => {
    placeStatus();
    replaceChildren(status, [notice(words, tone), ...more]);
  };
  const clear = () => replaceChildren(status, []);

  clear();

  // ── the text ──
  const area = el("textarea", { class: "sv-ed-text", rows: "1", "aria-label": "Post text", placeholder: slot.kind === "expert" ? `Write it here, or in ${site}.` : "Write the post here.", spellcheck: "true", "data-k": "text" });
  if (closed) visit.frozen = false;
  area.readOnly = closed || visit.frozen || visit.discarding;
  area.value = closed ? (slot.draft?.text ?? "") : saver.box;
  const mirror = el("div", { class: "st-post-mirror", "aria-hidden": "true" });
  const textBox = el("div", { class: `st-post-text${closed ? " is-closed" : ""}` }, mirror, area);
  const text = () => area.value;
  const over = () => countChars(text()) > LIMIT;
  const hasText = () => visit.writing && text().trim() !== "";
  /** This drawing is still the one in *host*: a late answer may touch only its own nodes. */
  const live = () => host.contains(area);
  /** The visit is still on, also after a redraw. */
  const open = () => visits.get(host) === visit;

  // ── saving ──
  const unsaved = () => !closed && saver.unsaved;
  /** The saver moved on: a write began or ended. */
  const saverMoved = () => {
    const first = saver.wrote && !slot.draft;
    saver.stamp(slot); // in place, so the picture picker (which holds this object) keeps editing the same post
    facts.saved();
    sync();
    if (!first) return;
    saver.wrote = false;
    void hooks.changed();
  };
  saver.onchange = saverMoved;
  area.addEventListener("input", () => {
    saver.type(text());
    sync();
  });
  const setText = (value: string) => {
    if (area.readOnly) return;
    area.value = value;
    area.dispatchEvent(new Event("input"));
  };

  // ── the quiet line under the card ──
  const lead = el("span", {});
  const count = el("span", { class: "sv-ed-count" });
  const state = el("span", { class: "sv-ed-dirty", role: "status" });
  const retrySave = button("Save now", { title: "Save the text as it is on screen", onClick: () => saver.flush().then(() => undefined) });
  const copyAll = button("Copy the text", {
    title: "Copy the text above, as it is now",
    onClick: async () => {
      clear();
      visit.copied = false;
      const ok = await copyText(text(), draftHtml(text()));
      if (ok) say("Copied the text.", "ok");
      else say("The clipboard refused the copy. Select the text and copy it by hand.", "error");
    },
  });
  copyAll.dataset.k = "copy-text";
  copyAll.prepend(copyIcon());
  for (const b of [retrySave, copyAll]) b.classList.add("st-post-link");
  const quiet = el("div", { class: "st-post-quiet" }, el("p", {}, lead, count, " ", state), retrySave, copyAll);
  /** Why the text is not on the server, with the ways on. */
  const trouble = el("div", { class: "st-post-trouble", "aria-live": "polite" });
  let told = "";
  const drawTrouble = () => {
    const { theirs } = saver;
    const why = closed ? "" : theirs ? (theirs.auto ? "draft" : "changed") : saver.trouble ? `${saver.trouble.kind}: ${saver.trouble.message}` : "";
    if (why === told) return;
    told = why;
    if (!theirs || !why) {
      const words = saver.trouble?.kind === "unanswered" ? `The save got no answer (${saver.trouble.message}). The text is still here.` : `The text did not save (${saver.trouble?.message}). It is still here.`;
      return replaceChildren(trouble, [why ? notice(words, "error") : null]);
    }
    const load = press("load-draft", theirs.auto ? "Load it" : "Load the other", "Replace the text here with the one on the server", null, async () => {
      try {
        const other = await saver.loadTheirs();
        if (other && open()) draw(host, other, hooks);
      } catch (error) {
        say(`The other text could not be read (${describeError(error)}). Try again.`, "error");
      }
    });
    const mine = press("keep-mine", theirs.auto ? "Keep mine" : "Use mine", "Save the text here over the one on the server", null, () => saver.useMine().then(() => undefined));
    const words = theirs.auto ? "The draft is ready. Your own text is not saved." : "This post's text was changed elsewhere. Your own text is not saved.";
    replaceChildren(trouble, [el("p", { class: "sv-ed-req", role: "alert" }, el("span", {}, words), load, mine)]);
  };
  const linkWarn = el("p", { class: "st-post-warn", role: "status", hidden: true }, DRAFT_HAS_LINK);

  const sync = () => {
    if (!live()) return;
    const n = countChars(text());
    replaceChildren(mirror, mirrorText(text() || area.placeholder));
    mirror.classList.toggle("is-empty", !text());
    drawTrouble();
    textBox.hidden = !visit.writing;
    empty.hidden = visit.writing;
    topicRow.hidden = !topicButton || text().trim() !== "";
    quiet.hidden = !visit.writing;
    lead.textContent = closed ? "" : "Click the text to edit it. ";
    count.textContent = `${n.toLocaleString("en-US")} of ${LIMIT.toLocaleString("en-US")}.`;
    count.classList.toggle("is-over", over());
    state.textContent = closed
      ? ""
      : saver.saving
      ? "Saving..."
      : !unsaved()
        ? slot.draft
          ? "Saved."
          : starter && text() === starter
            ? "Starter text: edit it before you post."
            : ""
        : over()
          ? "Not saved: shorten it first."
          : text().trim() === ""
            ? "Not saved: it is empty."
            : "Not saved yet.";
    const drafted = slot.draft?.at ? `, ${longWhen(Date.parse(slot.draft.at), tz)}` : "";
    state.title = slot.draft && !unsaved() ? `Draft by ${slot.draft.by === "reid" || slot.draft.edited ? "you" : "the weekly run"}${drafted}` : "";
    retrySave.hidden = closed || saver.saving || saver.pausing || !saver.savable;
    copyAll.disabled = text().trim() === "" || over();
    linkWarn.hidden = closed || !slot.collab_steps?.video || !/https?:\/\//i.test(text());
    renderSide();
  };

  // ── no text yet ──
  const write = (focus = true) => {
    visit.writing = true;
    saver.begin(starter);
    area.value = saver.box;
    sync();
    if (!focus) return;
    area.focus();
    area.select();
  };
  /** The box makes the kind and the number of pictures that New post used last, on a server that takes them. */
  void loadPictureKind(context);
  const rich = () => typeof hooks.view()?.drafter_live === "boolean";
  const askDraft = async (topic: string, pictures: boolean, failed: string) => {
    clear();
    try {
      await withTimeout(requestSocialDraft(context, askedWhole(slot) ? { id: slot.id, again: true } : { id: slot.id, ...(rich() ? again(slot, topic) : { topic }), ...(rich() ? pictureFields(pictures) : { pictures }) }));
      await hooks.changed();
      await reload();
    } catch (error) {
      say(`${failed} (${describeError(error)}).`, "error");
    }
  };
  const ask = draftAsk(slot);
  const draftIt = () => askDraft(ask?.topic ?? "", ask?.pictures ?? false, "Could not ask for a draft");
  const writeButton = button("Write it myself", { kind: ask || activeRequest(slot) ? "quiet" : "primary", title: "Open the text box", onClick: () => write() });
  writeButton.dataset.k = "write";
  const draftButton = ask ? button("Draft it for me", { kind: "primary", title: ask.topic ? "Ask the box to draft this post from its topic" : "Ask the box to draft this post now", onClick: draftIt }) : null;
  if (draftButton) {
    draftButton.dataset.k = "draft";
    draftButton.prepend(socialIcon("draft", 16));
  }
  // An expert post opens as an empty text box: its way to a draft stands under that. A request that failed or ran out
  // has its own Try again above; a cancelled one may want another topic too.
  const topicButton = ask && slot.kind === "expert" && !slot.draft && (!requestLine(slot, tz) || cancelledDraft(slot)) ? button("Draft it for me", { kind: "primary", title: hooks.pickTopic ? "Type its topic in New post, and the box drafts it" : "Ask the box to draft this post now", onClick: hooks.pickTopic ?? draftIt }) : null;
  if (topicButton) {
    topicButton.dataset.k = "draft";
    topicButton.prepend(socialIcon("draft", 16));
  }
  const topicRow = el("div", { class: "st-post-btns st-post-topic" }, topicButton);
  const empty = el(
    "div",
    { class: "st-post-empty" },
    el("b", {}, "No text yet"),
    // The whole idea stands under Try again, above.
    retryNote(slot) ? null : el("p", {}, ideaOf(slot) || (slot.kind === "own" ? "" : slot.title) || slotTitle(slot)),
    closed ? null : el("div", { class: "st-post-btns" }, draftButton, writeButton),
    closed || activeRequest(slot) || slot.kind === "own" ? null : el("small", {}, weeklyRun(slot, Date.now(), tz)),
  );

  // ── the picture ──
  const pictureBox = el("div", { class: "st-post-pic" });
  let size: { width: number; height: number } | null = null;
  let imageWaiting = false;
  let waitRound = 0;
  const pictureName = () => slot.title ?? slot.tool ?? slot.id;
  const picState = () => (fileOnly(slot) || !slot.visual ? "none" : loadedVisual(slot) ? "ready" : visualState(slot) === "failed" ? "failed" : "loading");
  const fileInput = el("input", { type: "file", accept: "image/png,image/jpeg", hidden: true, "aria-label": "Choose a picture" });
  let uploading = false;
  /** Another picture goes with the post now: what was done with the old one no longer counts. */
  const forgetPicture = () => {
    visit.done.delete("picture");
    visit.done.delete("share");
    visit.copied = visit.downloaded = false;
  };
  const upload = async (file: File | null | undefined): Promise<void> => {
    if (!file || uploading || !canUpload(slot)) return;
    clear();
    uploading = true;
    try {
      const bytes = new Uint8Array(await file.arrayBuffer());
      const problem = pictureProblem(bytes);
      if (problem) return say(problem, "error");
      await uploadPicture(context, slot.id, bytes, (done, total) => {
        if (live()) say(`Uploading the picture: ${done} of ${total}`, "info");
      });
      forgetPicture();
      await hooks.changed();
      await reload();
    } catch (error) {
      if (live()) say(`The picture did not upload (${describeError(error)}). Try again.`, "error");
    } finally {
      uploading = false;
    }
  };
  fileInput.addEventListener("change", () => {
    void upload(fileInput.files?.[0]);
    fileInput.value = "";
  });
  const uploadButton = () => {
    const b = button("Upload", { title: "Choose a JPEG or PNG, at most 3 MB", onClick: () => fileInput.click() });
    b.dataset.k = "upload";
    b.prepend(photoIcon());
    return b;
  };
  /** The picture's state changed: its size, the steps, the files. */
  const pictureMoved = () => {
    if (!live()) return;
    const blob = loadedVisual(slot);
    size = null;
    if (blob)
      void measure(blob).then((s) => {
        if (!s || !live() || loadedVisual(slot) !== blob) return;
        size = s;
        renderSide();
      });
    renderSide();
  };
  // The share waits for the picture (at most IMAGE_WAIT_MS), so it never goes out as text only by accident.
  const waitForPicture = () => {
    const round = ++waitRound;
    const waits = usesShareSheet(slot) && picState() === "loading";
    imageWaiting = waits;
    pictureMoved();
    if (!slot.visual || picState() !== "loading") return;
    const settle = () => {
      if (round !== waitRound || !live()) return;
      imageWaiting = false;
      renderSide();
    };
    void loadVisual(context, slot).then(() => {
      settle();
      if (round === waitRound) pictureMoved();
    });
    if (waits) setTimeout(settle, IMAGE_WAIT_MS);
  };
  const plain = (words: string, ...more: (Node | null)[]) => replaceChildren(pictureBox, [el("div", { class: "st-post-nopic" }, photoIcon(), el("span", {}, words), ...more)]);
  /** The pictures there are to see at full size: every one to pick from, or the one a closed post has. */
  const viewed = () => (slot.visuals ?? []).filter((m) => !closed || m.id === slot.visual_choice);
  /** What full size shows, as one string: it closes when a redraw changes this. */
  const viewKey = () => {
    const made = viewed();
    return JSON.stringify([closed, made.length ? made.map((m) => [m.id, m.key, m.label, !!m.motion]) : slot.visual]);
  };
  /** Load *of* for full size. The post's own picture is kept; when it had failed on the card, the card shows it now. */
  const lookAt = async (of: SocialSlotDetail, own: boolean): Promise<Blob | null> => {
    if (!own) return lookAtVisual(context, of);
    const failed = visualState(of) === "failed";
    const blob = await loadVisual(context, of);
    if (blob && failed && open()) visit.redrawPicture();
    return blob;
  };
  /** The pictures at full size, from *id* on. */
  const zoomIn = (id?: string) => {
    const made = viewed();
    const madeSlot = (m: (typeof made)[number]): SocialSlotDetail => ({ ...slot, visual: { kind: "made", key: `${m.id}:${m.key}` } });
    const pictures: ViewPicture[] = made.length
      ? made.map((m) => ({
          id: m.id,
          name: m.label,
          load: () => lookAt(madeSlot(m), visit.picking?.now() === m.id),
          size: () => visualSize(madeSlot(m)),
          broken: (blob) => spoilVisual(madeSlot(m), blob),
          small: async () => {
            const blob = await loadPreview(context, slot.id, m);
            return blob && visualUrl(blob);
          },
          motion: m.motion ? (progress) => loadGif(context, slot.id, m, progress) : undefined,
        }))
      : [{ id: "", name: fileOnly(slot) ? "The video's thumbnail" : "The picture", load: () => lookAt(slot, true), broken: (blob) => spoilVisual(slot, blob) }];
    const back = document.activeElement as HTMLElement | null;
    const key = back?.dataset.k;
    visit.zoom?.close();
    visit.zoomed = viewKey();
    visit.zoom = openPictureView({
      pictures,
      at: made.findIndex((m) => m.id === (id ?? slot.visual_choice)),
      pick: made.length && !closed ? { now: () => visit.picking?.now(), use: (wanted) => visit.picking?.choose(wanted) } : undefined,
      fileName: pictureName(),
      back: () => (back?.isConnected ? back : focusTarget(host, key, "full-size")),
      closed: () => {
        visit.zoom = null;
      },
    });
  };
  const drawPicture = () => {
    visit.picking = null;
    if (slot.visuals?.length) {
      const picker = buildPicker({
          context,
          slot,
          sheet: usesShareSheet(slot),
          closed,
          picks: visit.picks,
          retry: () => retryPicture(),
          broken: () => pictureMoved(),
          full: zoomIn,
          picked: () => {
            forgetPicture();
            waitForPicture();
            sync();
            visit.zoom?.refresh();
          },
          settling: () => {
            waitRound += 1; // an earlier wait's timer must not end this one
            imageWaiting = true;
            pictureMoved(); // a link that belongs to the old picture never stays on show
          },
          saved: () => {
            void hooks.changed();
            void facts.refresh(); // the first comment has another diagram's link, or none
          },
          failed: (message) => {
            say(message, "error");
            visit.zoom?.say(message);
          },
      });
      visit.picking = { now: () => slot.visual_choice, choose: picker.choose };
      replaceChildren(pictureBox, [picker.node]);
      return;
    }
    if (slot.visual) {
      const blob = loadedVisual(slot);
      const url = blob ? visualUrl(blob) : null;
      if (url) {
        const alt = fileOnly(slot) ? "The video's thumbnail. It is not attached to this post." : "The picture that goes with this post";
        const img = el("img", { src: url, alt });
        img.addEventListener("error", () => {
          if (!pictureBox.contains(img)) return;
          spoilVisual(slot, blob as Blob);
          keepFocus(host, drawPicture);
          pictureMoved();
        });
        replaceChildren(pictureBox, [openPicture(img, () => zoomIn()), pictureBar(fileOnly(slot) ? VISUAL_HINT : "The picture", () => zoomIn())]);
      } else if (blob) plain("The picture is ready, but cannot show here.");
      else if (visualState(slot) === "failed") {
        const again = button("Retry", { title: "Load the picture again", onClick: retryPicture });
        again.dataset.k = "retry-picture";
        plain("The picture could not load.", again);
      } else plain("Loading the picture...");
      return;
    }
    if (fileOnly(slot)) return plain(VISUAL_HINT);
    if (pictureLater(slot)) return plain(`The picture shows once the video is public, ${shortDue(slot.due, tz)}`);
    if (canUpload(slot)) return plain(slot.visual_note ?? "No picture yet. Drop or paste one", uploadButton());
    replaceChildren(pictureBox, []);
  };
  const loadPicture = (again = false) => {
    if (slot.visual && !loadedVisual(slot))
      void loadVisual(context, slot).then(() => {
        if (live() && (again || !slot.visuals?.length)) keepFocus(host, drawPicture);
      });
    waitForPicture();
  };
  visit.redrawPicture = () => {
    loadPicture(true);
    keepFocus(host, drawPicture);
  };
  const retryPicture = () => {
    clear();
    visit.redrawPicture();
  };

  // ── the thumbnails under Files ──
  const thumbSizes = new Map<Blob, { width: number; height: number } | null>();
  const thumbSize = (thumb: SocialThumb) => {
    const blob = loadedThumb(slot, thumb);
    if (blob && !thumbSizes.has(blob)) {
      thumbSizes.set(blob, null);
      void measure(blob).then((s) => {
        thumbSizes.set(blob, s);
        renderSide();
      });
    }
    return (blob && thumbSizes.get(blob)) ?? null;
  };
  const bringThumb = (thumb: SocialThumb) => void loadThumb(context, slot, thumb).then(() => renderSide());
  const retryThumb = (thumb: SocialThumb) => {
    // The card shows the same picture: it loads again with it.
    if (isOwnVisual(slot, thumb)) return retryPicture();
    clear();
    bringThumb(thumb);
    renderSide();
  };
  // Its name comes first: a long title is cut at the end.
  const saveThumb = (thumb: SocialThumb, blob: Blob): boolean => downloadPicture(blob, `${thumb.name} ${pictureName()}`);

  // ── the steps' actions ──
  /** What step *id* uses, as one string: a check stands only while it is the same. */
  const print = (id: StepId): string => {
    const picture = () => `${slot.visual?.key ?? slot.visual?.kind ?? ""}`;
    if (id === "open") return text();
    if (id === "share") return `${text()}\n${picture()}`;
    if (id === "comment") return firstComment(slot)?.text ?? "";
    return id === "picture" ? picture() : "";
  };
  const did = (id: StepId, used = print(id)) => {
    visit.done.set(id, used);
    renderSide();
  };
  const savePicture = (): boolean => {
    const blob = loadedVisual(slot);
    const ok = !!blob && downloadPicture(blob, pictureName());
    if (!ok) say("Could not download the picture. Try again once it has loaded.", "error");
    return ok;
  };
  const takePicture = async (copy: boolean) => {
    clear();
    if (picState() === "failed") return retryPicture();
    const blob = loadedVisual(slot);
    if (!blob) return;
    if (!copy) {
      if (savePicture()) did("picture");
      return;
    }
    const used = print("picture");
    const copying = copyPicture(blob);
    const settled = copying.then((failure) => {
      if (print("picture") !== used) return "changed"; // another picture was picked meanwhile
      visit.copied = failure === null;
      return failure;
    });
    const mine = settled.then(() => undefined);
    visit.copying = mine;
    const failure = await settled;
    if (visit.copying === mine) visit.copying = null;
    if (failure === "changed" || !open()) return;
    if (failure !== null) {
      // Never the browser's own error: it names code, and Safari's holds a link.
      if (!downloadPicture(blob, pictureName())) return say("This browser would not copy or download the picture. Open it at full size and save it from there.", "error");
      visit.downloaded = true;
      say("This browser would not copy the picture, so it was downloaded instead. Add the file to the post.", "info");
    }
    did("picture", used);
  };
  const share = async () => {
    clear();
    const used = print("share");
    const sharing = shareToLinkedin({ context, slot, text: text() });
    void saver.flush();
    const outcome = await sharing;
    const got = "copied" in outcome && outcome.copied ? "Draft copied" : "Could not copy";
    if (outcome.kind === "unavailable") say(`${got}. This browser has no share sheet; paste it at linkedin.com/feed.`, "info");
    else if (outcome.kind === "failed") say(`${got}. Could not open the share sheet from here (${describeError(outcome.error)}); paste it at linkedin.com/feed.`, "info");
    else if (outcome.kind === "shared") {
      if (outcome.filesDropped) say("Shared the text. This phone's share sheet could not take the image; long-press it above to save it.", "info");
      did("share", used);
    }
    renderSide();
  };
  const openSite = async () => {
    clear();
    const value = text();
    const used = print("open");
    // A picture that is copied, or on its way to the clipboard, stays there: the link carries the text.
    const keepPicture = linkedin && value !== "" && (visit.copied || visit.copying !== null);
    // An empty text (an expert post) copies nothing.
    const copying = value && !keepPicture ? copyText(value, draftHtml(value)) : Promise.resolve(false);
    if (value && !keepPicture) visit.copied = false;
    const url = view ? openUrl(slot, view, value) : null;
    if (!url) {
      say(`${(await copying) ? "Draft copied. " : ""}No channel link for this post; open YouTube Studio's Posts tab by hand.`, "info");
      return;
    }
    // Armed before the host call: on iOS the app switch happens while openExternal is still pending.
    const armed = Date.now();
    rememberPost(slot.id, slot.platform, armed);
    const opening = context.navigation.openExternal(url);
    void saver.flush();
    try {
      await opening;
    } catch (error) {
      forgetPost(slot.id, armed);
      const copied = await copying;
      const why = `Could not open the site from here (${describeError(error)})`;
      const where = linkedin ? "linkedin.com/feed" : "the channel's Posts tab";
      say(keepPicture ? `${why}. The picture is still copied: paste it at ${where}, then copy the text.` : `${copied ? "Draft copied" : "Could not copy"}. ${why}; paste it at ${where}.`, "info");
      return;
    }
    const copied = await copying;
    if (keepPicture) {
      await visit.copying;
      say(visit.copied ? "LinkedIn opened with the text. Paste the picture, then press Post there." : "LinkedIn opened with the text. Add the downloaded picture there, then press Post.", "ok");
    } else if (value && !copied) {
      say(`${site} opened. The clipboard refused the copy.`, "info", copyAgain(used));
      if (!linkedin) return; // Community opens empty: the step is the copied text
    } else say(!value ? `${site} opened.` : linkedin ? "Draft copied and LinkedIn opened. Press Post there." : "YouTube opened and the text is copied. Paste it there, then press Post.", "ok");
    did("open", used);
  };
  /** After a refused copy: the copy again, from its own tap. */
  const copyAgain = (used: string) =>
    press("copy-again", "Copy the text", "Copy the text to paste it there", copyIcon(), async () => {
      const value = text();
      visit.copied = false;
      if (!(await copyText(value, draftHtml(value)))) return say("The clipboard refused the copy. Select the text and copy it by hand.", "error");
      say("Copied the text. Paste it there, then press Post.", "ok");
      did("open", used === value ? used : value);
    });
  const copyComment = async () => {
    const comment = firstComment(slot);
    if (!comment) return;
    clear();
    visit.copied = false;
    if (await copyText(comment.text)) {
      did("comment");
      if (closed || hasBar()) say("Copied the first comment.", "ok"); // no step in sight to check off
    } else say(`The clipboard refused the copy. The comment is: ${comment.text}`, "error");
  };
  /** The server has no such post any more. Text that is not saved, or still being saved, stays on screen: it can still be copied. */
  const missing = () => {
    if (!open()) return;
    // A save on its way will not land either, and the box is the only place its text still is.
    if (!saver.idle) say(GONE_UNSAVED, "error");
    else goneNow(host, slot.id, hooks, GONE);
  };
  /** A 404 to an action may only mean a server without that route: a read of the post says whether it is gone. */
  const isMissing = async (error: unknown): Promise<boolean> => isGone(error) && (await saver.read().then(() => false, isGone));
  /** One change to the post, then the card and this post are read again. False when it failed. */
  const change = async (act: () => Promise<unknown>, what: string, after: () => Promise<void> | void): Promise<boolean> => {
    try {
      await act();
    } catch (error) {
      if (await isMissing(error)) {
        missing();
        return false;
      }
      const lost = error instanceof RequestTimeout;
      say(lost ? maybeDone(what) : `Could not ${what} (${describeError(error)}). Nothing changed; try again.`, "error");
      return false;
    }
    await withTimeout(hooks.changed()).catch(() => undefined); // it is done, also when the calendar cannot be read now
    if (open()) await after();
    return true;
  };
  const freeze = (on: boolean) => {
    visit.frozen = on;
    lockText(host, visit);
  };
  /** A change that takes the post out of its place: its text is saved first, and one runs at a time. *closes*: no text can be saved after it. */
  const settle = (act: () => Promise<unknown>, what: string, after: () => Promise<void> | void, closes = false): Promise<void> => {
    const run = async (discard: boolean) => {
      if (closes) freeze(true);
      const done = await change(
        async () => {
          await act();
          if (discard) saver.drop();
        },
        what,
        () => {
          visit.panel = null;
          visit.moreOpen = false;
          return after();
        },
      );
      if (done) return;
      visit.out = null; // the person stays with the reason and the text
      if (closes) freeze(false);
    };
    return once(slot.id, () => savedFirst(visit, open, (discard) => (discard ? once(slot.id, () => run(true)) : run(false))));
  };
  const reopenNow = async () => {
    await withTimeout(reopenSocial(context, slot.id));
    closeLink();
  };
  const reopen = () => settle(reopenNow, "reopen it", () => reload());
  /** The link field is done with; words left in it would go out with a later Posted. */
  const closeLink = () => {
    visit.linkOpen = false;
    postUrl.value = "";
  };
  const focusLink = () => focusTarget(host, "add-link")?.focus({ preventScroll: true });
  /** Cancel and Escape: the stored link stays as it is. */
  const cancelLink = () => {
    if (postUrl.readOnly) return; // it is being saved
    clear();
    closeLink();
    renderSide();
    focusLink();
  };
  /** The finished post, in a new tab: the page's frame may not open one by itself, the host does. */
  const postLink = (url: string) => {
    const a = el("a", { href: url, target: "_blank", rel: "noopener noreferrer", title: "Open the finished post in a new tab", "data-k": "posted-link" }, url);
    a.addEventListener("click", (event) => {
      event.preventDefault();
      clear();
      context.navigation.openExternal(url).catch((error: unknown) => say(`Could not open the post (${describeError(error)}). Its address: ${url}`, "error"));
    });
    return a;
  };
  /** Send what the link field holds. Nothing can be typed there until the answer; a refusal leaves it as it was. */
  const sendLink = async (send: (url: string) => Promise<unknown>): Promise<void> => {
    postUrl.readOnly = true;
    try {
      await withTimeout(send(postUrl.value.trim()));
      closeLink();
    } finally {
      postUrl.readOnly = false;
    }
  };
  /** A posted post's link: added, changed, or removed by saving it empty. A refusal keeps the field as it was typed. */
  const saveLink = async (): Promise<void> => {
    clear();
    const url = postUrl.value.trim();
    const problem = postUrlProblem(url);
    if (problem) {
      say(problem, "error");
      return postUrl.focus();
    }
    if (url === (slot.posted?.url ?? "")) {
      closeLink();
      renderSide();
      return focusLink();
    }
    await settle(
      () => sendLink((typed) => linkSocialPosted(context, slot.id, typed)),
      "save the link",
      async () => {
        await reload();
        focusLink();
      },
    );
  };
  // On a post still to be posted Enter does nothing: Posted is its own button.
  postUrl.onkeydown = (event) => {
    if (!closed || event.isComposing || (event.key !== "Enter" && event.key !== "Escape")) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.key === "Enter") void saveLink();
    else cancelLink();
  };
  const markPosted = async (): Promise<void> => {
    clear();
    const problem = postUrlProblem(postUrl.value);
    if (problem) return say(problem, "error");
    await settle(
      async () => {
        await sendLink((typed) => markSocialPosted(context, slot.id, typed || undefined));
        saver.finish();
        forgetPost(slot.id); // "Did you post it?" is answered
      },
      "mark it posted",
      async () => {
        if (!hooks.posted) return reload();
        visit.led = true;
        hooks.posted.go(async () => {
          await runningChange(slot.id)?.catch(() => undefined); // a link save under way is no reopening
          await once(slot.id, async () => {
            await reopenNow();
            await withTimeout(hooks.changed()).catch(() => undefined); // it is open again, also when the calendar cannot be read now
          });
        });
        visit.led = false;
      },
      true,
    );
  };
  visit.posted = markPosted;
  const skipPost = () => {
    clear();
    return settle(
      async () => {
        await withTimeout(skipSocial(context, slot.id));
        saver.finish();
      },
      "skip it",
      reload,
      true,
    );
  };
  /** Delete for good. Its text is not saved first: the saver stops before the request, so a save can neither follow the
   *  delete nor fail because of it. */
  const deletePost = async (): Promise<void> => {
    clear();
    visit.leaving += 1; // a question about unsaved text is answered by this
    replaceChildren(visit.ask, []);
    await once(slot.id, async () => {
      freeze(true);
      try {
        await saver.stop();
        await withTimeout(deleteSocial(context, slot.id));
      } catch (error) {
        if (!(await isMissing(error))) {
          visit.out = null; // the person stays with the reason and the text
          freeze(false);
          saver.resume();
          saver.onchange?.(); // the state line, and what a read found
          say(error instanceof RequestTimeout ? maybeDone("delete it") : `Could not delete it (${describeError(error)}). It was not deleted; try again.`, "error");
          return;
        }
      }
      goneNow(host, slot.id, hooks, "Post deleted.");
    });
    if (open() && document.activeElement === document.body) side.querySelector<HTMLElement>('[data-k="delete-now"]')?.focus({ preventScroll: true });
  };
  const range = rescheduleRange(Date.now());
  const when = (visit.when ??= el("input", { type: "datetime-local", class: "sv-ed-when", min: range.min, max: range.max, value: localInput(moveDefault(Date.parse(slot.due), Date.now())), "aria-label": "New date and time (your device's clock)", "data-k": "when" }));
  const movePost = async (): Promise<void> => {
    clear();
    const ms = new Date(when.value).getTime();
    if (!when.value || Number.isNaN(ms)) return say("Pick a date and time first.", "error");
    const now = Date.now();
    if (ms < now - RESCHEDULE_BACK_DAYS * DAY || ms > now + RESCHEDULE_AHEAD_DAYS * DAY) return say("Pick a time from a day ago to 120 days ahead.", "error");
    await settle(
      () => withTimeout(rescheduleSocial(context, slot.id, new Date(ms).toISOString())),
      "move it",
      async () => {
        visit.when = null; // the next Move starts from the new time
        await reload();
        const at = zonedParts(ms, tz);
        if (!status.hasChildNodes()) say(`Moved to ${at.weekday}, ${at.date}, ${at.time.replace(":00", "")}.`, "ok");
      },
    );
  };
  /** The closing line that names the diagram's link: into the text, then saved. */
  const addClosingLine = async () => {
    clear();
    const next = withClosingLine(text());
    if (countChars(next) > LIMIT) return say(CLOSING_TOO_LONG, "error");
    setText(next);
    if (text() === next && (await saver.flush())) say("Added the closing line.", "ok");
  };

  /** Open a file's link in a new tab. A phone's second tap copies: a copy after a refusal falls outside the tap. */
  const { opened } = visit;
  const openFile = async (url: string) => {
    clear();
    const step = () => {
      if (url === slot.collab_steps?.video?.url) visit.done.set("video", "");
      renderSide();
    };
    if (opened.has(url)) {
      visit.copied = false;
      const ok = await copyText(url);
      if (ok) step();
      return say(ok ? LINK_COPIED : `The clipboard refused the copy. The link is ${url}`, ok ? "info" : "error");
    }
    try {
      await context.navigation.openExternal(url);
      say(LINK_OPENED, "info");
      opened.add(url);
      step();
    } catch {
      say(LINK_CANNOT_OPEN, "info");
      opened.add(url);
      renderSide();
    }
  };

  const act = async (id: StepId): Promise<void> => {
    if (id === "draft") return ask ? draftIt() : write();
    if (id === "share") return share();
    if (id === "picture") return takePicture(linkedin);
    if (id === "video") return openFile(slot.collab_steps?.video?.url ?? "");
    if (id === "open") return openSite();
    if (id === "comment") return copyComment();
    return markPosted();
  };

  // ── the panel beside the card, and the bar pinned under one column ──
  const side = el("div", { class: "st-post-side" });
  const bar = el("div", { class: "st-post-bar", role: "group", "aria-label": "Post it" });
  const foot = el("div", { class: "st-post-foot" }, bar);
  let drawn = "";
  const ICONS: Record<StepId, () => SVGElement> = {
    draft: () => (ask ? socialIcon("draft", 16) : pencilIcon()),
    share: () => externalLinkIcon(),
    picture: () => (linkedin ? copyIcon() : downloadIcon()),
    video: () => downloadIcon(),
    open: () => externalLinkIcon(),
    comment: () => copyIcon(),
    posted: () => checkIcon(),
  };
  const press = (key: string, label: string, title: string, icon: Element | null, onClick: () => void | Promise<void>, options: { kind?: "primary" | "quiet" | "danger"; disabled?: boolean } = {}) => {
    const b = button(label, { title, onClick, ...options });
    b.dataset.k = key;
    if (icon) b.prepend(icon);
    if (LOCKED.has(key)) setBusy(b);
    return b;
  };
  /** Posted, Skip, Move and Reopen wait while one of them runs. */
  const setBusy = (b: HTMLButtonElement) => {
    b.disabled = isBusy(slot.id);
    b.toggleAttribute("aria-busy", b.disabled);
    if (b.dataset.k === "delete-now") b.textContent = b.disabled ? "Deleting..." : "Delete post";
  };
  const row = (name: string, sub: string | Node, action: Node | null) => el("div", { class: "st-post-row" }, el("span", {}, el("b", {}, name), el("small", {}, sub)), action);
  const label = (words: string) => el("h3", { class: "st-post-lab" }, words);

  const renderSide = () => {
    if (!live()) return;
    // A sheet with no text would empty the clipboard: an expert post still to be written is copied and opened instead.
    const sheet = usesShareSheet(slot) && shareAvailable() !== false && (hasText() || slot.kind !== "expert");
    for (const [id, used] of visit.done) if (print(id) !== used) visit.done.delete(id);
    const done = new Set(visit.done.keys());
    const { heading, steps } = postSteps({ slot, tz, hasText: hasText(), over: over(), picture: picState(), size: size ? `${size.width.toLocaleString("en-US")} by ${size.height.toLocaleString("en-US")}` : "", downloaded: visit.downloaded, linkTried: opened.has(slot.collab_steps?.video?.url ?? ""), sheet, waiting: imageWaiting, leadsTo: hooks.posted?.leadsTo() ?? null });
    const next = nextStep(steps, done);
    const needsText = steps[0]?.id === "draft";
    const bold = isFirstLineBold(text());
    const hasClosing = text().includes(CLOSING_LINE);
    const key = JSON.stringify([heading, steps, [...done], size, visualState(slot), next, bold, hasClosing, visit.panel, visit.linkOpen, visit.moreOpen, [...opened], slot.visual, (slot.thumbnails ?? []).map((t) => [thumbState(slot, t), thumbSize(t)]), slot.diagram_steps, postUrl.isConnected, facts.key()]);
    if (key === drawn) return;
    drawn = key;
    keepFocus(host, () => {
      drawSide(heading, steps, next, needsText, bold, hasClosing, sheet);
      drawBar(steps, needsText);
    });
  };

  const drawStep = (step: Step, i: number, next: StepId | null, needsText: boolean): HTMLElement => {
    const done = visit.done.has(step.id);
    const isNext = step.id === next;
    // While the box drafts, writing it by hand is not the thing to do next.
    const kind = isNext && !(step.id === "draft" && activeRequest(slot)) ? "primary" : "quiet";
    const names: Partial<Record<StepId, string>> = { picture: step.title, video: step.title, comment: "Copy the first comment", open: step.title, posted: step.title };
    const b = press(`step-${step.id}`, step.label, names[step.id] ?? step.title, ICONS[step.id](), () => act(step.id), { kind, disabled: step.off });
    if (names[step.id]) b.setAttribute("aria-label", `${step.label}: ${step.title}`);
    // Dimmed, with no button, while the post still needs its text: these steps come later.
    const later = needsText && step.id !== "draft" && step.id !== "video";
    const link =
      step.id === "posted" && !later && !visit.linkOpen
        ? press("add-link", "Add its link", "Keep the finished post's link with it (optional)", null, () => {
            visit.linkOpen = true;
            renderSide();
            postUrl.focus();
          })
        : null;
    link?.classList.add("st-post-link");
    return el(
      "li",
      { class: `st-step${isNext ? " is-next" : ""}${done ? " is-done" : ""}${later ? " is-later" : ""}`, "data-step": step.id, "aria-current": isNext ? "step" : undefined },
      el("span", { class: "st-step-n" }, done ? checkIcon() : String(i + 1), done ? el("span", { class: "sr-only" }, "Done") : null),
      el("span", { class: "st-step-t" }, el("b", {}, step.title), step.sub || link ? el("small", {}, step.sub, link ? ". " : "", link) : null, step.id === "posted" && visit.linkOpen ? postUrl : null),
      later && step.id !== "posted" ? null : b,
    );
  };

  const drawSide = (heading: string, steps: Step[], next: StepId | null, needsText: boolean, bold: boolean, hasClosing: boolean, sheet: boolean) => {
    const dbx = slot.dbx ?? hooks.view()?.slots.find((s) => s.id === slot.id)?.dbx;
    const dbxState = dbxChip(dbx);
    const dbxSend = dbxWanted(dbx) ? dbxButton(async () => void (await change(() => withTimeout(sendSocialDbx(context, slot.id)), "send it to the tracker", reload))) : null;
    const tracker = dbxState || dbxSend ? el("div", { class: "sv-ed-dbx" }, dbxState, dbxSend) : null;

    // Files: the picture, the video's thumbnails, the Short's video file (or that it is not archived yet) and the full episode.
    const files = postFiles(slot, (thumb) => thumbState(slot, thumb) === "missing");
    const blob = loadedVisual(slot);
    const thumbRow = (thumb: SocialThumb) => {
      const picture = loadedThumb(slot, thumb);
      const failed = thumbState(slot, thumb) === "failed";
      const key = `file-thumb-${thumb.id}`;
      const b = failed
        ? press(key, "Retry", `Load again: ${thumb.name}`, null, () => retryThumb(thumb))
        : press(key, "Download", `Save as a file: ${thumb.name}`, downloadIcon(), () => {
            clear();
            if (picture && !saveThumb(thumb, picture)) say(`Could not download: ${thumb.name}.`, "error");
          }, { disabled: !picture });
      b.setAttribute("aria-label", `${b.textContent}: ${thumb.name}`);
      const size = thumbSize(thumb);
      const r = row(thumb.name, picture ? pictureDetail(picture.type, size?.width ?? 0, size?.height ?? 0) : failed ? "It could not load" : "Loading...", b);
      const url = picture && visualUrl(picture);
      const img = url ? el("img", { class: "st-file-pic", src: url, alt: "" }) : null;
      img?.addEventListener("error", () => {
        if (!picture || !r.isConnected) return;
        spoilThumb(slot, thumb, picture);
        renderSide();
      });
      r.classList.add("has-pic");
      r.prepend(img ?? el("div", { class: "st-file-pic" }));
      return r;
    };
    const fileRow = (f: (typeof files)[number]) => {
      if (f.thumb) return thumbRow(f.thumb);
      if (f.kind === "picture") {
        const failed = !blob && visualState(slot) === "failed";
        const b = failed
          ? press("file-picture", "Retry", "Load the picture again", null, retryPicture)
          : press("file-picture", "Download", "Save the picture as a file", downloadIcon(), () => void (clear(), savePicture()), { disabled: !blob });
        b.setAttribute("aria-label", `${b.textContent}: the picture`);
        return row(f.name, blob ? pictureDetail(blob.type, size?.width ?? 0, size?.height ?? 0) : failed ? "It could not load" : "Loading...", b);
      }
      const again = opened.has(f.url as string);
      const name = f.full ? "the full episode" : "the Short's video file";
      const b = press(f.full ? "file-full" : "file-video", again ? "Copy link" : "Get file", again ? `Copy the link to: ${name}` : `Open in a new tab: ${name}`, again ? copyIcon() : downloadIcon(), () => openFile(f.url as string));
      b.setAttribute("aria-label", `${b.textContent}: ${name}`);
      return row(f.full ? "Full episode" : "Short video", f.detail, b);
    };
    const fileRows: HTMLElement[] = files.map(fileRow);
    const video = slot.collab_steps?.video;
    if (video && !video.url && !needsText) fileRows.push(row("Short video", NOT_ARCHIVED, null));
    if (files.length > 1)
      fileRows.push(
        press("files-all", `Get all ${files.length}`, "Download each picture and open each video file", downloadIcon(), async () => {
          clear();
          const lost: string[] = [];
          for (const f of files) {
            if (!open()) return;
            if (f.thumb) {
              const picture = await loadThumb(context, slot, f.thumb); // at once when it is here
              if (picture ? !saveThumb(f.thumb, picture) : thumbState(slot, f.thumb) !== "missing") lost.push(f.name);
              continue;
            }
            if (!f.url) {
              const picture = await loadVisual(context, slot); // waits; a failed one is asked for again
              if (!open()) return;
              if (!picture || !downloadPicture(picture, pictureName())) lost.push(f.name);
              if (picture && !blob) visit.redrawPicture();
              continue;
            }
            opened.delete(f.url); // this button opens, it never copies
            await openFile(f.url);
          }
          if (lost.length && open()) say(`Could not download: ${lost.join(", ")}.`, "error");
          renderSide();
        }),
      );
    const filesPart = fileRows.length ? [label("Files"), ...fileRows] : [];

    const toggle = (which: NonNullable<Visit["panel"]>, words: string, title: string, icon: SVGElement) => {
      const b = press(which, words, title, icon, () => {
        visit.panel = visit.panel === which ? null : which;
        visit.moreOpen = false;
        renderSide();
        // Clear of the bar at the bottom (its height is the panel's scroll margin).
        const pictures = visit.panel === "picture" && rowShown(slot) ? pictureBox.querySelector<HTMLElement>(".sv-pick-strip") : null;
        (pictures ?? side.querySelector<HTMLElement>(".st-post-panel"))?.scrollIntoView?.({ block: "nearest" });
      });
      b.setAttribute("aria-expanded", String(visit.panel === which));
      return b;
    };
    const deleteChip = slot.deletable ? toggle("delete", "Delete", "Delete this post for good", trashIcon()) : null;
    deleteChip?.classList.add("st-post-del");
    const deleteAsk = () => {
      const keep = press("delete-keep", "Keep it", "Do not delete this post", null, () => {
        visit.panel = null;
        renderSide();
        side.querySelector<HTMLElement>('[data-k="delete"]')?.focus({ preventScroll: true });
      });
      const words = "Delete this post? Its text, pictures and sources go too. This cannot be undone.";
      return el("div", { class: "st-post-panel st-post-ask-del", role: "group", "aria-label": "Delete this post?" }, el("p", {}, words), press("delete-now", "Delete post", "Delete this post for good", null, deletePost, { kind: "danger" }), keep);
    };

    if (closed) {
      side.classList.add("is-closed");
      const back = press("reopen", "Reopen", "Put this post back in the plan", null, reopen, { kind: "primary" });
      const words = slot.state === "posted" ? "This post is posted" : "This post is skipped";
      const link = slot.posted?.url;
      postUrl.placeholder = link ? "Leave empty to remove the link" : "Post link (optional)";
      const posted = row(words, link ? postLink(link) : "Reopen puts it back in the plan", back);
      if (slot.state === "posted" && visit.linkOpen) posted.append(el("div", { class: "st-post-linkrow" }, postUrl, press("link-save", "Save", "Save the finished post's link", null, saveLink), press("link-cancel", "Cancel", "Close this and keep the link as it is", null, cancelLink)), status); // a refusal is read beside the field
      else if (slot.state === "posted") {
        const edit = press("add-link", link ? "Change" : "Add its link", link ? "Change or remove the finished post's link" : "Keep the finished post's link with it (optional)", null, () => {
          visit.linkOpen = true;
          postUrl.value = link ?? "";
          renderSide();
          postUrl.focus();
        });
        edit.classList.add("st-post-link");
        if (link) edit.setAttribute("aria-label", "Change the finished post's link");
        posted.querySelector("small")?.append(link ? " " : ". ", edit); // no period that reads as part of the address
      }
      if (!visit.linkOpen && side.contains(status)) visit.ask.after(status);
      const comment = slot.state === "posted" && firstComment(slot) ? el("div", { class: "st-post-btns" }, press("step-comment", "Copy the first comment", "Copy the comment to paste under the post", copyIcon(), copyComment)) : null;
      replaceChildren(side, [dueLine(slot, tz), tracker, posted, comment, ...facts.nodes(), ...(deleteChip ? [label("Change it"), el("div", { class: "st-post-btns" }, deleteChip), visit.panel === "delete" ? deleteAsk() : null] : []), ...filesPart]);
      return;
    }

    const before: HTMLElement[] = [];
    const page = slot.collab_steps?.page;
    if (page)
      before.push(
        row(
          "Add the collaborator",
          page,
          press("copy-page", "Copy name", "Copy the collaborator page's name", copyIcon(), async () => {
            clear();
            visit.copied = false;
            const ok = await copyText(page);
            say(ok ? `Copied ${page}.` : "The clipboard refused the copy. Select the name and copy it.", ok ? "ok" : "error");
          }),
        ),
      );
    if (slot.diagram_steps && !needsText) before.push(row("Closing line", CLOSING_LINE, press("closing", hasClosing ? "Added" : "Add to post", ADD_CLOSING_HINT, hasClosing ? checkIcon() : null, addClosingLine, { disabled: hasClosing })));

    const noPicture = () => {
      const b = press("pick-none", "None", "Post the text with no picture", null, () => visit.picking?.choose("none"));
      b.setAttribute("aria-pressed", String(slot.visual_choice === "none"));
      return b;
    };
    const hasPicture = !!(slot.visual || slot.visuals?.length);
    const boldChip = linkedin && !needsText ? press("bold", "Bold line 1", "Set the first line in bold letters (LinkedIn shows it bold in the feed)", el("b", { "aria-hidden": "true" }, "B"), () => setText(isFirstLineBold(text()) ? unboldFirstLine(text()) : boldFirstLine(text()))) : null;
    boldChip?.classList.add("sv-bold");
    boldChip?.setAttribute("aria-pressed", String(bold));
    const pictureChip = hasPicture || (canUpload(slot) && !needsText) ? toggle("picture", "Change picture", "Pick, upload or download the picture", photoIcon()) : null;
    // A narrow panel shows it as "Picture", so the five stay on one line (style.css).
    pictureChip?.lastChild?.replaceWith(el("span", {}, el("span", { class: "st-post-wide" }, "Change "), "picture"));
    const chips = el(
      "div",
      { class: "st-post-btns is-change" },
      toggle("move", "Move", "Move this post to another date and time", calendarEventIcon(16)),
      toggle("skip", "Skip", slot.skippable ? "Skip this optional post" : "Skip this post: it stops counting toward your week", skipIcon()),
      pictureChip,
      boldChip,
      deleteChip,
    );
    pictureBox.classList.toggle("is-picking", visit.panel === "picture");
    const panel =
      visit.panel === "move"
        ? el("div", { class: "st-post-panel" }, when, press("move-now", "Move it", "Move this post to that date and time", null, movePost, { kind: "primary" }))
        : visit.panel === "skip"
          ? el("div", { class: "st-post-panel" }, el("p", {}, slot.skippable ? "Skip this optional post?" : "Skip this post? It stops counting toward your week."), press("skip-now", "Skip post", "Skip this post", null, skipPost, { kind: "danger" }))
          : visit.panel === "picture"
            ? el(
                "div",
                { class: "st-post-panel" },
                rowShown(slot) ? el("p", {}, "Pick one under the picture, or None.") : null,
                slot.visuals?.length ? noPicture() : null,
                canUpload(slot) ? uploadButton() : null,
                slot.visual && visualState(slot) === "failed" ? press("retry-picture-panel", "Retry", "Load the picture again", null, retryPicture) : null,
                slot.visual ? press("save-picture", "Download", "Save the picture as a file", downloadIcon(), () => void (clear(), savePicture()), { disabled: !loadedVisual(slot) }) : null,
                slot.visual && sheet && !fileOnly(slot) ? press("copy-picture", "Copy picture", "Copy the picture to the clipboard", copyIcon(), () => takePicture(true), { disabled: !blob }) : null,
              )
            : visit.panel === "delete" && slot.deletable
              ? deleteAsk()
              : null;
    replaceChildren(side, [
      dueLine(slot, tz),
      tracker,
      label(heading),
      el("ol", { class: "st-steps" }, ...steps.map((s, i) => drawStep(s, i, next, needsText))),
      ...facts.nodes(),
      ...(before.length ? [label(STRIP_HEADING), ...before] : []),
      label("Change it"),
      chips,
      panel,
      ...filesPart,
    ]);
  };

  const barIcon = (id: StepId, besideComment: boolean): SVGElement => {
    if (id === "comment" && visit.done.has(id)) return checkIcon();
    if (id === "open" && linkedin) return socialIcon("linkedin", 16);
    // As icons alone, two equal copy marks side by side would tell nothing apart: a speech bubble and a picture do.
    if (id === "comment") return socialIcon("comments", 16);
    return id === "picture" && besideComment ? photoIcon() : ICONS[id]();
  };

  /** One column (style.css shows it there): the steps' buttons under the thumb, the rest behind the dots. */
  const drawBar = (steps: Step[], needsText: boolean) => {
    bar.hidden = closed;
    if (bar.hidden) return replaceChildren(bar, []);
    const names: Partial<Record<StepId, string>> = { open: site, picture: linkedin ? "Copy picture" : "Download picture", comment: "Comment" };
    // A post with no text here leaves its comment in the menu.
    const comment = needsText || !text().trim() ? undefined : steps.find((s) => s.id === "comment");
    // With no text the way to one leads, and nothing does while the box is drafting it.
    const first: StepId | null = !needsText ? "posted" : activeRequest(slot) ? null : "draft";
    const main = steps
      .filter((s) => (needsText ? s.id === "draft" || s.id === "posted" : s.id !== "comment" || comment))
      .map((s) => {
        const b = press(`bar-${s.id}`, s.label === "Retry" ? "Retry" : (names[s.id] ?? s.label), s.title, barIcon(s.id, !!comment), () => act(s.id), { kind: s.id === first ? "primary" : "quiet", disabled: s.off });
        const words = b.textContent ?? "";
        b.setAttribute("aria-label", s.id === "picture" && words !== "Retry" ? words : `${s.id === "comment" ? s.label : words}: ${s.title}`);
        // Where the bar is narrow, style.css leaves out the second word.
        const shown = words.endsWith(" picture") ? [words.slice(0, -8), el("span", { class: "st-post-bar-more" }, " picture")] : [words];
        b.lastChild?.replaceWith(el("span", { class: "st-post-bar-w" }, ...shown));
        b.classList.toggle("is-linkedin", linkedin && (s.id === "open" || s.id === "share"));
        // Beside the comment these two stand as icons where the bar is narrow (style.css); Retry keeps its word.
        b.classList.toggle("is-short", !!comment && (s.id === "comment" || s.id === "video" || (s.id === "picture" && words !== "Retry")));
        return b;
      });
    const more = press("bar-more", "", "More actions", dotsIcon(), () => {
      visit.moreOpen = !visit.moreOpen;
      if (visit.moreOpen && visit.panel === "delete") visit.panel = null; // the menu would lie over its question
      renderSide();
    });
    more.setAttribute("aria-label", "More actions");
    more.setAttribute("aria-expanded", String(visit.moreOpen));
    more.classList.add("st-post-dots");
    const go = (which: "move" | "skip" | "delete") => () => {
      visit.panel = which;
      visit.moreOpen = false;
      renderSide();
      const open = side.querySelector<HTMLElement>(".st-post-panel");
      open?.scrollIntoView?.({ block: "center" });
      // Delete starts on the way back, never on the red button.
      (open?.querySelector<HTMLElement>('[data-k="delete-keep"]') ?? open?.querySelector<HTMLElement>("input, button"))?.focus({ preventScroll: true });
    };
    const moreDelete = slot.deletable ? press("more-delete", "Delete", "Delete this post for good", trashIcon(), go("delete")) : null;
    moreDelete?.classList.add("st-post-del");
    const inMenu = comment ? undefined : steps.find((s) => s.id === "comment");
    // A button that is off has no hint to touch, so its reason stands above it.
    const off = needsText ? [] : steps.filter((s) => s.off && ((s.id === "picture" && !s.soon) || s === comment));
    const why = off.map((s) => el("small", { class: "st-post-bar-why" }, `${s.id === "comment" ? "Comment" : "Picture"}: ${s.sub[0].toLowerCase()}${s.sub.slice(1)}`));
    const extra = visit.moreOpen
      ? el(
          "div",
          { class: "st-post-btns" },
          !needsText && inMenu ? press("more-comment", "Copy the first comment", inMenu.off ? inMenu.sub : "Copy the comment to paste under the post", copyIcon(), copyComment, { disabled: inMenu.off }) : null,
          needsText ? null : press("more-text", "Copy the text", "Copy the text above", copyIcon(), () => copyAll.click()),
          press("more-move", "Move", "Move this post", calendarEventIcon(16), go("move")),
          press("more-skip", "Skip", "Skip this post", skipIcon(), go("skip")),
          moreDelete,
        )
      : null;
    replaceChildren(bar, [extra, ...why, el("div", { class: `st-post-bar-row${needsText ? " is-untexted" : ""}${comment ? " has-comment" : ""}` }, ...main, more)]);
  };

  /** Read the post again after an action: the state and the due time may have changed. */
  async function reload(): Promise<void> {
    try {
      const next = await saver.read();
      if (open()) draw(host, next, hooks);
    } catch (error) {
      if (isGone(error)) missing();
      else if (open()) say(`Saved, but this post could not be read again (${describeError(error)}). Reload the page to see it.`, "info");
    }
  }

  /** One column (style.css shows it there): what became of a closed post and the way back, above the card. */
  const closedTop = closed ? el("div", { class: "st-post-top" }, dueLine(slot, tz), press("top-reopen", "Reopen", "Put this post back in the plan", null, reopen, { kind: "primary" })) : null;

  const facts = buildFacts({ context, slot, saver, tz, text, setText, live, say, clear, press, label, atOnce: () => hooks.view()?.drafter_live === true, moved: () => renderSide(), gone: missing });
  const request = buildRequest({
    context,
    slot,
    saver,
    tz,
    atOnce: () => hooks.view()?.drafter_live === true,
    live,
    again: (wanted, pictures) => askDraft(wanted, pictures, "Could not ask again"),
    cancelled: async () => {
      await hooks.changed();
      await reload();
    },
    failed: (message) => say(message, "error"),
    moved: (next, redraw) => {
      if (redraw) {
        draw(host, next, hooks);
        void hooks.changed();
      } else sync();
    },
    gone: missing,
    press: (key, words, title, onClick) => press(key, words, title, null, onClick),
  });

  // ── the card ──
  const card = el(
    "article",
    { class: "st-post-card", "aria-label": `The post as ${site} shows it` },
    cardHead(slot, view, tz),
    textBox,
    topicRow,
    empty,
    pictureBox,
  );
  const hasFiles = (event: DragEvent) => [...(event.dataTransfer?.types ?? [])].includes("Files");
  card.addEventListener("dragover", (event) => {
    if (!hasFiles(event) || !canUpload(slot)) return;
    event.preventDefault();
    card.classList.add("is-over");
  });
  card.addEventListener("dragleave", () => card.classList.remove("is-over"));
  card.addEventListener("drop", (event) => {
    card.classList.remove("is-over");
    if (!hasFiles(event)) return;
    event.preventDefault(); // else the frame opens the file
    void upload(event.dataTransfer?.files?.[0]);
  });
  // A copied picture goes in as the picture; text pastes into the box as plain text, as a textarea does.
  const onPaste = (event: ClipboardEvent) => {
    const file = [...(event.clipboardData?.files ?? [])].find((f) => f.type.startsWith("image/"));
    if (!file || !canUpload(slot) || !live() || !host.isConnected || host.closest("[hidden]") || event.clipboardData?.getData("text/plain")) return;
    event.preventDefault();
    void upload(file);
  };
  document.addEventListener("paste", onPaste);

  replaceChildren(host, [
    backButton(host, hooks),
    el(
      "div",
      { class: "st-post" },
      el(
        "div",
        { class: "st-post-grid" },
        el("div", { class: "st-post-left" }, slot.draft_error && !slot.draft ? notice(`The weekly run could not draft this: ${slot.draft_error}`, "error") : null, trouble, closedTop, request.node, card, linkWarn, quiet, visit.ask, status, fileInput),
        side,
      ),
      foot,
    ),
  ]);
  const place = () => {
    host.classList.toggle("is-phone", isPhone(host));
    placeStatus();
  };
  place();
  const unwatchPhone = watchPhone(place, host);
  // Closing the post, opening another or drawing this one again stops its timers and listeners.
  const unwatchBusy = onBusy((id) => {
    if (id === slot.id) for (const b of host.querySelectorAll<HTMLButtonElement>("button[data-k]")) if (LOCKED.has(b.dataset.k as string)) setBusy(b);
  });
  stops.set(host, () => {
    unwatchPhone();
    unwatchBusy();
    request.stop();
    facts.stop();
    document.removeEventListener("paste", onPaste);
  });
  drawPicture();
  sync();
  loadPicture();
  for (const thumb of slot.thumbnails ?? []) bringThumb(thumb);
  if (visit.zoom && visit.zoomed !== viewKey()) {
    visit.zoom.close();
    say("The pictures of this post changed, so the full size view was closed.", "info");
  }
}
