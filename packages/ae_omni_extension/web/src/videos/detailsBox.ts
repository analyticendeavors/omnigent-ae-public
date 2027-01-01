// "YouTube details" on an open stream (2026-12-31, the owner's votes 1D and 2A): the draft made from the guest's mail,
// where only a part with a note is open, each note under its part. The box is one node that the schedule draws around
// (livestreams/view.ts), so the cursor and the typed text stay where they are. What is saved and what became of it is
// kept per page load, not per box: the Admin Center draws its tabs again, and an answer may land after that.

import "./videos.css";
import "./details.css";
import { type Child, el, replaceIfChanged } from "../dom";
import { chevronRightIcon, externalLinkIcon, videoCheckIcon } from "../icons";
import { hasAired, type SlotDetail, youtubeHref } from "../livestreams/model";
import { oneRead, type OneRead } from "../oneRead";
import { maybeDone } from "../requestTimeout";
import { studioLink } from "../shortsReview/model";
import { dayWords, sentence } from "./checks";
import { airedAlready, type Content, dropDetails, forgetDetailEdits, heldEdit, isGoing, isWriting, sameContent, sendable, type StreamDraft, type StreamView, videoOf } from "./details";
import type { DetailsAdapter, StreamClick } from "./detailsAdmin";
import { createDetailsForm, type DetailsForm } from "./detailsForm";

type Press = StreamClick | "publish";
interface Note {
  text: string;
  tone: "err" | "info";
  /** Nobody knows whether the save landed, until the next read tells. */
  maybe?: true;
}
/** One stream, for as long as the page is loaded. */
interface Held {
  view: StreamView | null;
  /** The server knows no such stream; or the last read failed. */
  trouble: "none" | "failed" | null;
  saving: Press | null;
  note: Note | null;
  /** "Draft again" asked whether the typed text may go. */
  asking: boolean;
  /** Host and guest, as the last read of this stream saw them: they decide whether a draft can be made. */
  seen: string;
  reader: OneRead;
}
const held = new Map<string, Held>();
/** The box on screen, told when anything here changes. */
let tell: (video: string, said?: string) => void = () => undefined;
let adapter: DetailsAdapter;
export function forgetDetails(): void {
  for (const at of held.values()) at.reader.stop();
  held.clear();
  forgetDetailEdits();
}

function hold(video: string): Held {
  const old = held.get(video);
  if (old) return old;
  const at: Held = {
    view: null, trouble: null, saving: null, note: null, asking: false, seen: "",
    reader: oneRead(
      () => adapter.read(video),
      (got) => {
        if (at.saving) return; // the save's own answer draws the box
        if (at.note?.maybe) at.note = null;
        at.trouble = got ? null : "none";
        at.view = got;
        tell(video);
      },
      () => {
        at.trouble = "failed";
        tell(video);
      },
    ),
  };
  held.set(video, at);
  return at;
}

const NAME: Record<Press, string> = { draft: "the draft", dismiss: "Not now", reopen: "opening the draft", publish: "the YouTube details" };
const SAID: Record<Press, string> = { draft: "Asked for. Writing the draft takes about 5 minutes.", dismiss: "Put away. Open the draft brings it back.", reopen: "The draft is open again.", publish: "Going on YouTube." };
/** After an error: does the server hold exactly what was sent? A done one shows no draft, so that is not known of it. */
function landed(press: Press, now: StreamView, rev: number, sent: Content | null): boolean {
  if (now.rev <= rev) return false;
  if (press === "draft") return isWriting(now.state);
  if (press === "dismiss") return now.state === "none" && now.kept;
  if (press === "reopen") return now.state === "ready";
  return (isGoing(now.state) || now.state === "failed") && !!now.draft && !!sent && sameContent(now.draft, sent);
}

async function press(video: string, what: Press): Promise<void> {
  const at = hold(video);
  const view = at.view;
  if (!view || at.saving) return;
  // All of it is taken now: a read or his typing may change it while the answer is out.
  const { rev, draft } = view;
  const edit = heldEdit(video);
  const turn = edit?.turn;
  const sent = what === "publish" && edit ? sendable(edit) : null;
  if (what === "publish" && (!sent || !draft)) return;
  at.saving = what;
  at.note = null;
  at.asking = false;
  tell(video);
  let next: StreamView | null = null;
  let note: Note | null = null;
  let sure = true;
  try {
    next = sent ? await adapter.publish(video, { rev, sha256: draft!.sha256, ...sent }) : await adapter.click(video, what as StreamClick, rev);
  } catch (error) {
    sure = false;
    const status = adapter.status(error);
    // No answer does not mean that it was not saved: read what the server holds. A 409 carries it.
    next = adapter.conflict(error) ?? (await adapter.read(video).catch(() => null));
    if (status === 409) note = { text: next ? `Nothing was saved: ${sentence(adapter.describe(error))} This is how it stands now.` : `Nothing was saved: ${sentence(adapter.describe(error))}`, tone: "info" };
    else if (!next && (status === null || status >= 500)) note = { text: maybeDone(NAME[what]), tone: "err", maybe: true };
    else if (!next || !landed(what, next, rev, sent)) note = { text: `Could not save: ${adapter.describe(error)}`, tone: "err" };
  }
  at.saving = null;
  at.note = note;
  if (!note && edit && heldEdit(video) === edit) {
    // What went is the server's now. Words typed after the press stay, over the draft that he sent.
    if (what !== "dismiss" && what !== "reopen" && edit.turn === turn) dropDetails(video);
    else if (what === "publish" && next?.draft) edit.from = next.draft;
  }
  if (next) {
    at.view = next;
    at.trouble = null;
  }
  // A read that started before the save would draw the old state.
  at.reader.renew();
  tell(video, !note && sure ? SAID[what] : undefined);
}

export interface DetailsBox {
  /** The box for this stream, or null where there is nothing to show. *busy*: the page itself is saving the stream. */
  of(slot: SlotDetail, busy: boolean): HTMLElement | null;
  poll(): void;
  stop(): void;
}
export interface DetailsBoxOptions {
  adapter: DetailsAdapter;
  now: () => number;
  /** The box came or went: the page around it has to be drawn. */
  changed(): void;
}

export function createDetailsBox({ adapter: calls, now, changed }: DetailsBoxOptions): DetailsBox {
  adapter = calls;
  let video: string | null = null;
  let day = "";
  let shown = false;
  let form: DetailsForm | null = null;

  const icon = el("span", { class: "vc-ic" }, videoCheckIcon("playlist"));
  const title = el("h4", { tabindex: "-1" }, "YouTube details");
  const sub = el("p");
  const plain = el("div", { class: "sd-pl" });
  const live = el("p", { class: "ls-live", role: "status", "aria-live": "polite" });
  const root = el("section", { class: "sd vp", "aria-label": "YouTube details" }, el("div", { class: "sd-h" }, icon, el("div", {}, title, sub)), plain, live);

  function button(what: Press, words: string, cls: string, at: Held, icon: SVGElement | null, options: { off?: string; run?: () => void } = {}): HTMLElement {
    const mine = at.saving === what;
    const b = el("button", { type: "button", class: cls, "data-focus-key": `sd:${what}`, "aria-disabled": at.saving || options.off ? "true" : undefined, "aria-busy": mine ? "true" : undefined, "aria-describedby": options.off }, icon, mine ? "Saving" : words);
    b.addEventListener("click", () => {
      const of = video;
      if (of && !hold(of).saving && !options.off) (options.run ?? (() => void press(of, what)))();
    });
    return b;
  }
  /** A new draft takes the place of typed text only after he said so. */
  function again(at: Held): void {
    if (!video) return;
    if (!heldEdit(video)?.typed) return void press(video, "draft");
    at.asking = true;
    draw();
    root.querySelector<HTMLElement>('[data-focus-key="sd:keep"]')?.focus({ preventScroll: true });
  }
  function askNode(at: Held): HTMLElement {
    const keep = el("button", { type: "button", class: "btn btn-quiet vc-b", "data-focus-key": "sd:keep" }, "Keep my text");
    keep.addEventListener("click", () => {
      at.asking = false;
      draw();
      root.querySelector<HTMLElement>('[data-focus-key="sd:draft"]')?.focus({ preventScroll: true });
    });
    return el("div", { class: "vp-ask", role: "group", "aria-label": "Draft again" }, el("p", {}, "A new draft throws away what you typed."), el("div", { class: "sd-acts" }, button("draft", "Draft again", "btn btn-quiet vc-b", at, null), keep));
  }
  const againNode = (at: Held): HTMLElement => (at.asking ? askNode(at) : button("draft", "Draft again", "vp-lnk", at, null, { run: () => again(at) }));

  function doneNodes(at: Held, view: StreamView): Child[] {
    const studio = studioLink(view.video);
    const warnings = view.done?.warnings ?? [];
    return [
      warnings.length ? el("ul", { class: "sd-ws" }, ...warnings.map((text) => el("li", { class: "sd-n" }, videoCheckIcon("warn", 17), el("span", {}, sentence(text))))) : null,
      el("p", { class: "sd-t" }, "Only you can, in YouTube Studio: monetization, chat for subscribers, chat replay."),
      el(
        "div",
        { class: "sd-acts" },
        studio ? el("a", { class: "btn btn-quiet vc-b", href: studio, target: "_blank", rel: "noopener noreferrer", "data-place": "YouTube Studio", "data-focus-key": "sd:studio" }, externalLinkIcon(), "Open Studio") : null,
        view.can_draft.ok ? againNode(at) : null,
      ),
    ];
  }

  /** The states without a form: the line under the title, and what stands below it. */
  function plainOf(at: Held, view: StreamView): [string, Child[]] {
    if (isWriting(view.state)) return ["Writing the draft, about 5 minutes", []];
    if (isGoing(view.state)) return ["Going on YouTube", []];
    if (view.state === "done") return [view.done_at ? `On YouTube since ${dayWords(view.done_at)}` : "On YouTube", doneNodes(at, view)];
    const { ok, why } = view.can_draft;
    // Why the last job failed stays to be read: it may have been half done.
    if (airedAlready(view)) return [why, view.state === "failed" && view.note !== why ? [el("p", { class: "vp-note is-err", role: "alert" }, failedWords(view))] : []];
    const off = ok ? undefined : "sd-why";
    const acts = el(
      "div",
      { class: "sd-acts" },
      button("draft", view.state === "failed" ? "Draft again" : "Draft", "btn btn-primary vc-b", at, videoCheckIcon("draft", 17), { off, run: () => again(at) }),
      view.kept ? button("reopen", "Open the draft", "btn btn-quiet vc-b is-go", at, null) : null,
    );
    if (view.kept) acts.lastElementChild!.append(chevronRightIcon(15));
    const reason = ok ? null : el("p", { class: "sd-t", id: "sd-why" }, why);
    if (view.state === "failed") return ["No draft yet", [el("p", { class: "vp-note is-err", role: "alert" }, failedWords(view)), reason, at.asking ? askNode(at) : acts]];
    return [view.kept ? "A draft is put away" : "Title, description, tags and settings, drafted from the guest's mail", [reason, at.asking ? askNode(at) : acts]];
  }
  const failedWords = (view: StreamView): string => (view.note.trim() ? `It did not work: ${sentence(view.note)}` : "It did not work the last time.");

  function draw(said?: string): void {
    const at = video ? held.get(video) : undefined;
    if (!video || !at) return;
    const had = root.contains(document.activeElement);
    const view = at.view;
    const draft: StreamDraft | null = view && !airedAlready(view) && (view.state === "ready" || view.state === "failed") ? view.draft : null;
    let line = at.trouble === "failed" ? "It could not be read. It is tried again every minute." : "Reading...";
    let nodes: Child[] = [];
    if (view && !draft) [line, nodes] = plainOf(at, view);
    icon.classList.toggle("is-ok", view?.state === "done" && !view.done?.warnings.length);
    if (view && draft) {
      if (form?.video !== video || !form.holds(draft)) {
        form?.root.remove();
        form = createDetailsForm({ video, draft, now, publish: () => void press(view.video, "publish"), dismiss: () => void press(view.video, "dismiss") });
        plain.after(form.root);
      }
      line = form.update({ draft, day, saving: at.saving, failed: view.state === "failed" ? failedWords(view) : null, note: at.note, again: view.can_draft.ok ? againNode(at) : null });
    } else if (form) {
      form.root.remove();
      form = null;
    }
    if (sub.textContent !== line) sub.textContent = line;
    replaceIfChanged(plain, [
      view && at.trouble === "failed" ? el("p", { class: "sd-t", role: "status" }, "The last read failed. This is what was read before.") : null,
      !draft && at.note ? el("p", { class: `vp-note is-${at.note.tone}`, role: at.note.tone === "err" ? "alert" : "status" }, at.note.text) : null,
      ...nodes,
    ]);
    plain.hidden = !plain.childNodes.length;
    if (said) live.textContent = said;
    // What was pressed is gone with its state.
    if (had && !root.contains(document.activeElement) && root.isConnected) title.focus({ preventScroll: true });
  }

  /** Nothing on a stream the server does not know, and nothing to do on one that has aired. */
  const isOn = (view: StreamView | null, trouble: Held["trouble"], past: boolean): boolean => trouble !== "none" && (!past || (!!view && (isGoing(view.state) || view.state === "done")));
  let past = false;

  const mine = (of: string, said?: string): void => {
    if (of !== video) return;
    const at = hold(of);
    draw(said);
    if (isOn(at.view, at.trouble, past) !== shown) changed();
  };
  tell = mine;

  return {
    of: (slot, busy) => {
      const id = videoOf(youtubeHref(slot.youtube_url));
      if (!id) return (video = null);
      const at = hold(id);
      const came = video !== id;
      const seen = `${slot.host} ${slot.guest_email} ${slot.date}`;
      if (at.seen !== seen && !busy) {
        // The host was picked on this page, or the guest came: a draft may be possible now.
        if (at.seen) at.reader.renew();
        else at.reader.poll();
        at.seen = seen;
      } else if (came) at.reader.renew(); // another stream was open, or the tab was drawn again: up to a minute old
      if (came) live.textContent = "";
      video = id;
      day = slot.date;
      past = hasAired(slot);
      shown = isOn(at.view, at.trouble, past);
      if (!shown) return null;
      draw();
      return root;
    },
    poll: () => {
      if (video) hold(video).reader.poll();
    },
    stop: () => {
      if (tell === mine) tell = () => undefined;
      video = null;
    },
  };
}
