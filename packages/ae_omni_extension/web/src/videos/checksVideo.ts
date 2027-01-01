// One video's checks (2026-12-31, the owner's votes 2A and 4B): what is to do, each with one button, then what is done,
// and under an HC video the way to an AE blog post. The list's row is shown at once and the rest is read; a save's own
// answer is drawn, and a read that started before it is dropped (oneRead.ts). A draft of the chapters, the captions or
// the first comment opens under its row (draftOpen.ts), and the rest is drawn again around it.

import { type Child, el, replaceIfChanged } from "../dom";
import { checkIcon, chevronRightIcon, externalLinkIcon, videoCheckIcon } from "../icons";
import { oneRead, type OneRead } from "../oneRead";
import { maybeDone } from "../requestTimeout";
import { studioLink } from "../shortsReview/model";
import { chan } from "../social/rail";
import { type CheckDetail, type CheckRow, footOf, jobUrl, outWords, type Done, postFor, sinceWords, sortOut, type Tick, TICK_LABEL, TICKS, type Todo } from "./checks";
import type { ChecksAdapter } from "./checksAdmin";
import { outLink } from "./checksList";
import { createOpenDraft, type OpenDraft } from "./draftOpen";
import { answeredWith, type Draft, type DraftContent, editText, isPart, landedAs, type Part } from "./drafts";
import { canOpen, type VideoRow } from "./model";

export interface CheckVideoView {
  root: HTMLElement;
  /** Draw *video*; *row* is what the list has of it. Another video than before is read. */
  show(video: string, row: CheckRow | null, posts: VideoRow[], hcName?: string): void;
  channelOf(video: string): string | undefined;
  /** Read it again, unless a read runs. */
  poll(): void;
  /** What was read is old by now. */
  renew(): void;
  clear(): void;
  stop(): void;
}
export interface CheckVideoOptions {
  adapter: ChecksAdapter;
  now: () => number;
  /** To the blog post's own page. */
  openPost(slug: string, opener: HTMLElement): void;
  /** A save went through: the list is old by now. */
  onChange(): void;
}

/** *maybe*: nobody knows whether the save landed, until the next read tells. */
type Note = { text: string; tone: "err" | "info"; maybe?: true; part?: Part };
/** One thing that is saved. */
interface Save {
  /** What it is, on this video: also its button's focus key. */
  what: string;
  run(video: string): Promise<CheckDetail | null>;
  /** The server holds it, whatever became of the answer. */
  landed(at: CheckDetail): boolean;
  /** What may or may not have gone through. */
  name: string;
  /** Read out once it went through. */
  said: string;
  part?: Part;
  /** The draft that is answered. */
  draft?: Draft;
}
const PART_NAME: Record<Part, string> = { chapters: "the chapters", captions: "the captions", comment: "the first comment" };
const isTick = (key: string): key is Tick => (TICKS as readonly string[]).includes(key);

// Per page load, not per view: leaving the tab while a save runs neither forgets it nor lets it be pressed twice.
/** What is being saved on each video (Save.what). One at a time, and it is kept while another video is open,
 *  so no older answer lands over a newer one and nothing is asked twice. */
const saving = new Map<string, string>();
/** What the last save on a video came to, until it was seen. */
const notes = new Map<string, Note>();
/** The views on the page: each hears when a save ends, also one mounted after the press. */
type Heard = (video: string, next: CheckDetail | null, sent: Part | null, words: string | null) => void;
const views = new Set<Heard>();
export const forgetSaves = (): void => {
  saving.clear();
  notes.clear();
};

export function createCheckVideo({ adapter, now, openPost, onChange }: CheckVideoOptions): CheckVideoView {
  let video: string | null = null;
  let row: CheckRow | null = null;
  let detail: CheckDetail | null = null;
  let posts: VideoRow[] = [];
  let hcName: string | undefined;
  let reader: OneRead | null = null;
  /** Never read, not there any more, or the last read failed. */
  let trouble: "failed" | "gone" | null = null;
  let thumbKey = "";
  /** The draft that is open on each video. */
  const opened = new Map<string, Part>();
  let openDraft: OpenDraft | null = null;

  const thumb = el("div", { class: "vc-th" }, videoCheckIcon("playlist", 34));
  const about = el("div", { class: "vc-ab" });
  const top = el("div");
  const tds = el("ul", { class: "vc-tds" });
  const rest = el("div");
  const body = el("div", { class: "vc-body" }, top, tds, rest);
  const live = el("p", { class: "ls-live", role: "status", "aria-live": "polite" });
  const root = el("div", { class: "vc-v" }, el("div", { class: "vc-top" }, thumb, about), body, live);

  function drawThumb(at: CheckDetail): void {
    const sha = at.thumb?.sha256;
    if (!sha) {
      thumbKey = "";
      if (thumb.querySelector("img")) thumb.replaceChildren(videoCheckIcon("playlist", 34));
      return;
    }
    const key = `${at.video}/${sha}`;
    if (key === thumbKey) return;
    thumbKey = key;
    adapter.thumb(at.video, sha).then(
      (src) => {
        if (thumbKey === key) thumb.replaceChildren(el("img", { alt: "", src }));
      },
      () => {
        if (thumbKey === key) thumbKey = ""; // the next read tries again
      },
    );
  }

  function take(next: CheckDetail): void {
    detail = next;
    row = next;
    trouble = null;
    drawThumb(next);
  }

  const tickSave = (tick: Tick, on: boolean): Save => ({
    what: `${on ? "do" : "undo"}:${tick}`,
    run: (at) => adapter.tick(at, tick, on),
    landed: (at) => !!at.ticks?.[tick] === on,
    name: on ? "the tick" : "the Undo",
    said: on ? "Saved, it is in the Done list." : "Taken back, it is in the To do list.",
  });
  const askSave: Save = { what: "do:ask", run: (at) => adapter.blog(at), landed: (at) => !!at.blog && at.blog.state !== "failed", name: "the blog post", said: "Asked for." };
  const undoSave = (part: Part): Save => ({
    what: `undo:${part}`,
    // The rev of the click, not of when the row was drawn: the row is not drawn again for a new rev alone.
    run: (at) => adapter.undoDraft(at, part, detail!.drafts![part]!.rev),
    landed: (at) => at.drafts?.[part]?.answer?.state !== "skipped",
    name: "the Undo",
    said: "Taken back, it is in the To do list.",
  });
  function sendDraft(part: Part, answer: "publish" | "skip", content?: DraftContent): void {
    const has = detail?.drafts?.[part];
    if (!has?.draft) return;
    const { rev, draft } = has;
    void save({
      what: `${answer === "skip" ? "skip" : "send"}:${part}`,
      run: (at) => adapter.draft(at, part, { rev, answer, sha256: draft.sha256, ...(content === undefined ? {} : { content }) }),
      landed: (at) => landedAs(at.drafts?.[part]?.answer, answer, draft.sha256, content),
      name: PART_NAME[part],
      said: answer === "skip" ? "Skipped, it is in the Done list." : "Going on the video.",
      part,
      draft,
    });
  }

  async function save({ what, run, landed, name, said: words, part, draft }: Save): Promise<void> {
    if (!video || saving.has(video)) return;
    const at = video;
    saving.set(at, what);
    notes.delete(at);
    const sent = part ? editText(at, part) : "";
    draw();
    let next: CheckDetail | null = null;
    let said: Note | null = null;
    let sure = true;
    try {
      next = await run(at);
    } catch (error) {
      sure = false;
      const status = adapter.status(error);
      // No answer does not mean that it was not saved: read what the server holds. A 409 carries it.
      next = adapter.conflict(error) ?? (await adapter.read(at).catch(() => null));
      if (status === 409) said = { text: next ? "The video changed meanwhile. This is how it stands now." : "The video changed meanwhile, so nothing was saved.", tone: "info" };
      else if (!next && (status === null || status >= 500)) said = { text: maybeDone(name), tone: "err", maybe: true };
      else if (!next || !landed(next)) said = { text: `Could not save: ${adapter.describe(error)}`, tone: "err" };
    }
    saving.delete(at);
    if (said) notes.set(at, { ...said, part });
    else if (part && draft) answeredWith(at, part, draft, sent, what.startsWith("send:"));
    for (const hear of views) hear(at, next, said ? null : (part ?? null), !said && sure ? words : null);
  }

  /** A save on *at* ended; *sent* is the draft's part that was taken. */
  const heard: Heard = (at, next, sent, words) => {
    // What the person opened meanwhile stays open.
    if (sent && opened.get(at) === sent) opened.delete(at);
    onChange();
    if (video !== at) return;
    if (next) take(next);
    // A read that started before the save would draw the old state.
    reader?.renew();
    const from = focusKey();
    draw();
    if (words) live.textContent = words;
    // What was pressed moved to the other list: go on with the next thing to do.
    if (from && !find(from)) (body.querySelector<HTMLElement>(".vc-td .btn") ?? body.querySelector<HTMLElement>(".vc-g h3"))?.focus({ preventScroll: true });
  };
  views.add(heard);

  const focusKey = (): string | undefined => {
    const at = document.activeElement;
    return at instanceof HTMLElement && body.contains(at) ? at.dataset.focusKey : undefined;
  };
  const find = (key: string): HTMLElement | undefined => [...body.querySelectorAll<HTMLElement>("[data-focus-key]")].find((node) => node.dataset.focusKey === key);

  const isSaving = (what: string): boolean => !!video && saving.get(video) === what;

  /** A button that saves. It keeps the focus while it does, so it is not disabled. */
  function saver(one: Save, cls: string, ...children: Child[]): HTMLElement {
    const busy = video ? saving.get(video) : undefined;
    const mine = busy === one.what;
    const b = el("button", { type: "button", class: cls, "data-focus-key": one.what, "aria-disabled": busy ? "true" : undefined, "aria-busy": mine ? "true" : undefined }, ...children);
    b.addEventListener("click", () => void save(one));
    return b;
  }

  function todoNode(item: Todo, post: VideoRow | null, studio: string | null): HTMLElement {
    let act: HTMLElement | null = null;
    if (item.act === "blog" && post) {
      const b = el("button", { type: "button", class: "btn btn-primary vc-b", "data-open": "check-blog", "data-focus-key": "blog" }, "Approve", chevronRightIcon(15));
      b.addEventListener("click", () => openPost(post.slug, b));
      act = b;
    } else if (item.act === "studio" && studio) {
      act = outLink(studio, "Open Studio", "YouTube Studio", item.title);
      act.dataset.focusKey = `studio:${item.key}`;
    } else if (item.act && isTick(item.act)) act = saver(tickSave(item.act, true), "btn btn-quiet vc-b", checkIcon(), isSaving(`do:${item.act}`) ? "Saving" : TICK_LABEL[item.act]);
    else if (item.act === "read" && isPart(item.key)) {
      const part = item.key;
      act = el("button", { type: "button", class: "btn btn-quiet vc-b", "data-focus-key": `read:${part}`, "aria-expanded": "false", "aria-label": `Read it: ${item.title}` }, "Read it");
      act.addEventListener("click", () => openPart(part));
    }
    return el("li", { class: "vc-td" }, el("span", { class: "vc-ic" }, videoCheckIcon(item.key)), el("div", {}, el("b", {}, item.title), el("p", { class: item.tone && "is-err" }, item.why)), act);
  }

  function openPart(part: Part | null): void {
    if (!video) return;
    if (part) opened.set(video, part);
    else opened.delete(video);
    draw();
    // Another one closed above it: what was opened stays in view.
    if (part) openDraft?.root.querySelector(".vd-h")?.scrollIntoView?.({ block: "nearest" });
  }
  /** The open draft's row, the same node for as long as it is open. */
  function draftNode(item: Todo, part: Part, at: CheckDetail, note: Note | undefined): HTMLElement {
    const mine = isSaving(`send:${part}`) ? "publish" : isSaving(`skip:${part}`) ? "skip" : null;
    const state = { title: item.title, has: at.drafts![part]!, busy: saving.has(at.video), mine, note: note ?? null } as const;
    if (openDraft?.video === at.video && openDraft.part === part) openDraft.update(state);
    else openDraft = createOpenDraft({ video: at.video, part, state, send: (answer, content) => sendDraft(part, answer, content), close: () => openPart(null) });
    return openDraft.root;
  }

  function doneNode(item: Done, post: VideoRow | null): HTMLElement {
    let act: HTMLElement | null = null;
    if (isTick(item.key)) {
      act = saver(tickSave(item.key, false), "vp-lnk vc-undo", isSaving(`undo:${item.key}`) ? "Saving" : "Undo");
      act.setAttribute("aria-label", `Undo: ${item.text}`);
    } else if (item.skipped && isPart(item.key)) {
      act = saver(undoSave(item.key), "vp-lnk vc-undo", isSaving(`undo:${item.key}`) ? "Saving" : "Undo");
      act.setAttribute("aria-label", `Undo: ${item.text}`);
    } else if (item.key === "blog" && post && canOpen(post)) {
      const b = el("button", { type: "button", class: "vp-lnk", "data-open": "check-blog", "data-focus-key": "blog", "aria-label": "Look at the blog post" }, "Look", chevronRightIcon(15));
      b.addEventListener("click", () => openPost(post.slug, b));
      act = b;
    }
    return el("li", {}, checkIcon(), el("span", {}, item.text), act);
  }

  const group = (name: string, count: number): HTMLElement => el("div", { class: "vc-g" }, el("h3", { tabindex: "-1" }, name), el("span", {}, String(count)));

  function footNode(at: CheckDetail, post: VideoRow | null): Child {
    const foot = footOf(at, post, now(), hcName);
    if (!foot) return null;
    const run = jobUrl(foot.run);
    let act: HTMLElement | null = null;
    if (foot.link && post) {
      const b = el("button", { type: "button", class: "btn btn-quiet vc-b", "data-focus-key": "foot-post" }, "Open the draft", chevronRightIcon(15));
      b.addEventListener("click", () => openPost(post.slug, b));
      act = b;
    } else if (foot.ask) {
      if (foot.off) act = el("button", { type: "button", class: "btn btn-quiet vc-b", disabled: true, "aria-describedby": "vc-foot" }, videoCheckIcon("blog", 16), foot.ask);
      else act = saver(askSave, "btn btn-quiet vc-b", videoCheckIcon("blog", 16), isSaving("do:ask") ? "Asking" : foot.ask);
    }
    return el("div", { class: "vc-foot" }, el("p", { id: "vc-foot", class: foot.tone ? "is-err" : undefined, role: "status" }, foot.text), run ? outLink(run, "Open the run", "the run", "AE blog post", "vp-lnk") : null, act);
  }

  /** Put *nodes* in *parent*, when they are new, around *held*: a node that moves loses its cursor. */
  function put(parent: HTMLElement, nodes: Child[], held?: HTMLElement): void {
    const next = nodes.filter((node): node is HTMLElement => node instanceof HTMLElement);
    const html = (all: Element[]): string => all.map((node) => (node === held ? "held" : node.outerHTML)).join("\n");
    if (html(next) === html([...parent.children])) return;
    if (!held || held.parentNode !== parent) return parent.replaceChildren(...next);
    for (const node of [...parent.children]) if (node !== held) node.remove();
    const at = next.indexOf(held);
    held.before(...next.slice(0, at));
    held.after(...next.slice(at + 1));
  }

  function draw(): void {
    if (!video) return;
    const had = body.contains(document.activeElement) ? { key: focusKey() } : null;
    drawAll(video);
    // What had the focus was drawn again: the same control, else the first one.
    if (had && !body.contains(document.activeElement)) ((had.key && find(had.key)) || body.querySelector<HTMLElement>("button, a[href]") || body.querySelector<HTMLElement>(".vc-g h3"))?.focus({ preventScroll: true });
  }
  function drawAll(video: string): void {
    const at = row;
    const studio = studioLink(video);
    replaceIfChanged(about, [
      at ? chan(at.channel) : null,
      at ? el("h3", {}, at.title) : null,
      at ? el("p", {}, outWords(at, now())) : null,
      studio ? el("a", { class: "vp-lnk", href: studio, target: "_blank", rel: "noopener noreferrer", "data-place": "YouTube Studio", "data-focus-key": "studio" }, externalLinkIcon(), "Open in YouTube Studio") : null,
    ]);
    if (!detail) {
      const words = trouble === "gone" ? "This video is not among the checked ones any more." : trouble ? "The checks of this video could not be read. They are tried again every minute." : "Reading the checks...";
      put(top, [el("p", { class: "vp-nt vc-wait", role: "status" }, words)]);
      put(tds, []);
      return put(rest, []);
    }
    const note = notes.get(video);
    const post = postFor(detail, posts);
    const { todo, done, unknown, later } = sortOut(detail, post, now());
    const old = trouble === "failed" ? "The last read failed. This is what was read before." : detail.kept_from ? `${detail.channel.toUpperCase()} could not be read lately: this is from ${sinceWords(detail.kept_from, now())}.` : null;
    const draft = todo.find((item) => item.act === "read" && item.key === opened.get(video));
    const held = draft && draftNode(draft, draft.key as Part, detail, note?.part === draft.key ? note : undefined);
    if (!held) openDraft = null;
    put(top, [
      old ? el("p", { class: "vp-nt vc-age", role: "status" }, old) : null,
      note && !(held && note.part === draft?.key) ? el("p", { class: `vp-note is-${note.tone}`, role: note.tone === "err" ? "alert" : "status" }, note.text) : null,
      group("To do", todo.length),
      todo.length ? null : el("p", { class: "vp-nt" }, "Nothing to do here."),
    ]);
    put(tds, todo.map((item) => (item === draft && held ? held : todoNode(item, post, studio))), held);
    put(rest, [
      later.length ? el("p", { class: "vp-nt vc-later" }, el("b", {}, "Once it is out: "), `${later.join(", ")}.`) : null,
      ...(unknown.length ? [group("Not known", unknown.length), el("ul", { class: "vc-dn is-unk" }, ...unknown.map((item) => el("li", {}, videoCheckIcon(item.key, 16), el("span", {}, item.text))))] : []),
      ...(done.length ? [group("Done", done.length), el("ul", { class: "vc-dn" }, ...done.map((item) => doneNode(item, post)))] : []),
      footNode(detail, post),
    ]);
  }

  function close(): void {
    reader?.stop();
    reader = null;
    openDraft = null;
    video = row = detail = trouble = null;
    thumbKey = live.textContent = "";
  }
  /** Another video, or none: the note on this one was seen. */
  function clear(): void {
    if (video) notes.delete(video);
    close();
  }

  return {
    root,
    show: (next, from, all, name) => {
      posts = all;
      hcName = name;
      if (next !== video) {
        clear();
        video = next;
        row = from;
        // A draft of this video that is on its way opens, so it is seen to be saving.
        const [, going] = /^(?:send|skip):(.*)$/.exec(saving.get(next) ?? "") ?? [];
        if (going && isPart(going)) opened.set(next, going);
        thumb.replaceChildren(videoCheckIcon("playlist", 34));
        reader = oneRead(
          () => adapter.read(next),
          (got) => {
            if (saving.has(next) && detail) return; // the save's own answer draws the video
            if (notes.get(next)?.maybe) notes.delete(next);
            if (got) take(got);
            else {
              detail = null;
              trouble = "gone";
            }
            draw();
          },
          () => {
            trouble = "failed";
            draw();
          },
        );
        reader.poll();
      } else if (!detail && from) row = from;
      draw();
    },
    channelOf: (of) => (of === video ? row?.channel : undefined),
    poll: () => reader?.poll(),
    renew: () => reader?.renew(),
    clear,
    stop: () => {
      views.delete(heard);
      close();
    },
  };
}
