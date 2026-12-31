// One saver per post (2026-12-21): the only code of the post screen that writes a post's text. It is kept by the
// post's id, so it outlives a redraw, leaving the post and coming back.
//
// It holds what the server has (the text and its `draft_rev`), what the box holds, the write that is on its way, and
// why the last one did not land. The rules:
// - One write at a time. When it ends and the box holds something else, the newest text goes next, so an undo during
//   a write ends with the old text on the server.
// - Unsaved means: the box differs from the text the server will have once the running write ends.
// - Only typing arms the timer. Kept text that comes back, a redraw or a read changes the box and arms nothing, and a
//   refused write waits for the next key or for Save now.
// - A write nobody answered may have landed, or may still land. The post is read again before the next write, and its
//   text stays known as this screen's own until a later write succeeds or a read shows it. Until then nothing counts
//   as saved, so an undo is written too: the server refuses a late write once a newer one is in.
// - The starter text is not written while the server has no draft and no write is unanswered: a saved draft stops the
//   weekly run. Once there is a draft, or a lost write may still become one, it is written over it like any text:
//   the run has stopped by then, and a half-typed text left there is worse.
// - Another text on the server while the box holds unsaved text (`theirs`) stops every write until a person picks one.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { describeError, fetchSocialSlot, saveSocialDraft, type SocialSlotDetail } from "../api";
import { withTimeout } from "../requestTimeout";
import { forgetFullDraft } from "../socialDrafts";
import { PREVIEW_CHARS } from "../socialWords";
import { noteChecked } from "./checked";
import { noteRead, picksSoFar } from "./picks";
import { countChars, isGone, LIMIT, wasAnswered } from "./postText";

/** A pause in typing this long saves the text. */
export const AUTOSAVE_MS = 1_500;

/** A stored text: its revision is empty for no draft, and absent from a server older than revisions. */
interface Stored {
  text: string;
  rev: string | undefined;
}

export type Trouble = { kind: "refused" | "unanswered"; message: string };

export class PostSaver {
  /** What the box holds. */
  box = "";
  /** Why the last write did not land. */
  trouble: Trouble | null = null;
  /** Another text that is on the server while the box holds unsaved text; *auto*: the box drafted it. */
  theirs: (Stored & { auto: boolean }) | null = null;
  /** A write landed since the calendar was last read. */
  wrote = false;
  /** The open screen: called after every change that is not typing. */
  onchange: (() => void) | null = null;

  /** What counts as not edited: the stored draft, or the starter text of a post with none. */
  private base: Stored = { text: "", rev: "" };
  private topic: string | null = null;
  private closed = false;
  private sending: string | null = null;
  /** The texts of the writes nobody answered: any of them may be on the server, or land later. */
  private unanswered = new Set<string>();
  /** One of them may still replace what the server has (not once the person gave the text up). */
  private unsure = false;
  /** Something was typed since the last write began: leaving the page may save it. */
  private typed = false;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private holds = new Set<string>();
  private running: Promise<boolean> | null = null;
  /** People waiting for the result (Save now, leaving): the newest text goes out without a pause. */
  private waiting = 0;
  /** The text is about to be thrown away: nothing more is written. */
  private halted = false;
  /** The post is being deleted: nothing is written at all, also not when it is asked for. */
  private stopped = false;
  private writes = 0;
  private reads = 0;
  private newest = 0;

  constructor(
    readonly id: string,
    private context: ExtensionContext,
  ) {}

  /** The view may come back with another context (its tab was drawn again). */
  use(context: ExtensionContext): void {
    this.context = context;
  }

  get saving(): boolean {
    return this.sending !== null;
  }
  /** Typed text waits for a pause. */
  get pausing(): boolean {
    return this.timer !== null;
  }
  get unsaved(): boolean {
    if (this.closed) return false;
    if (this.sending !== null) return this.box !== this.sending;
    return this.unsure || this.box !== this.base.text;
  }
  /** The box may be written as it is. */
  get savable(): boolean {
    return !this.stopped && this.unsaved && !this.theirs && this.box.trim() !== "" && countChars(this.box) <= LIMIT;
  }
  /** Nothing to wait for or to ask about. */
  get idle(): boolean {
    return !this.unsaved && !this.running;
  }

  /** Read the post; what it says of the text is taken in, unless a write overlapped the read. */
  async read(): Promise<SocialSlotDetail> {
    const [turn, writes] = [++this.reads, this.writes];
    const picks = picksSoFar();
    const detail = await withTimeout(fetchSocialSlot(this.context, this.id));
    noteRead(detail, picks);
    noteChecked(detail); // before stamp() puts a newer text in it
    // A read that a write or a later read overtook tells an old text: what is known here stands.
    if (writes === this.writes && this.sending === null && turn > this.newest) {
      this.newest = turn;
      this.take(detail);
    } else this.stamp(detail);
    return detail;
  }

  private take(detail: SocialSlotDetail): void {
    const unsaved = this.unsure || this.box !== this.base.text;
    const now: Stored = { text: detail.draft?.text ?? "", rev: detail.draft ? detail.draft_rev : "" };
    this.topic = detail.topic;
    this.closed = detail.state !== "planned";
    const late = detail.draft !== null && this.unanswered.delete(now.text);
    if (!this.unanswered.size) this.unsure = false;
    if (!detail.draft && this.base.rev === "") {
      this.theirs = null; // still no draft: a starter text stands, and a lost write may still land
    } else if (!unsaved || this.box === now.text) {
      this.base = now;
      this.box = now.text;
      this.theirs = null;
    } else if (late || (detail.draft && now.text === this.base.text)) {
      this.base = now;
      this.theirs = null;
    } else this.theirs = { ...now, auto: detail.draft?.by === "auto" && !detail.draft.edited };
    if (!this.unsaved) this.trouble = null;
  }

  /** Put the stored text into *slot*, which the picture picker and the steps hold on to. */
  stamp(slot: SocialSlotDetail): void {
    const { text, rev } = this.base;
    if (rev === "" || slot.draft?.text === text) return;
    const draft = { text, topic: slot.topic, by: "reid", edited: true };
    Object.assign(slot, { has_draft: true, draft_preview: text.slice(0, PREVIEW_CHARS), draft, ...(rev ? { draft_rev: rev } : {}) });
  }

  /** The starter text of a post with no draft: it fills an empty box and never counts as unsaved. */
  begin(starter: string): void {
    if (this.base.rev !== "" || this.base.text || this.box) return;
    this.base.text = this.box = starter;
  }

  type(text: string): void {
    this.box = text;
    this.typed = true;
    this.disarm();
    if (!this.unsaved) this.trouble = null;
    if (!this.savable || this.holds.size) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.start();
    }, AUTOSAVE_MS);
  }

  private disarm(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }

  /** Stop saving by itself until *why* is released. `flush` still saves. */
  hold(why: string): void {
    this.holds.add(why);
    this.disarm();
  }

  release(why: string): void {
    if (this.holds.delete(why) && this.typed && this.savable && !this.holds.size) this.type(this.box);
  }

  /** Save what the box holds now: true once nothing is unsaved, false when it could not be saved. */
  async flush(): Promise<boolean> {
    this.disarm();
    this.waiting += 1;
    try {
      return await this.start();
    } finally {
      this.waiting -= 1;
    }
  }

  /** The page or the post goes away: typed text goes out without a pause. A refused save is not tried again. */
  leave(): void {
    if (!this.typed || this.holds.size || !this.savable) return;
    this.disarm();
    void this.start();
  }

  /** The running write, if any, has ended. */
  settled(): Promise<unknown> {
    return this.running ?? Promise.resolve();
  }

  /** The running write ends, and no newer text follows it. */
  async halt(): Promise<void> {
    this.halted = true;
    await this.settled();
    this.halted = false;
  }

  /** No write starts from now on, Save now and leaving included, until `resume`; the running one ends first. */
  async stop(): Promise<void> {
    this.stopped = true;
    this.disarm();
    await this.settled();
  }

  /** Writes may start again: what was typed is saved after a pause. */
  resume(): void {
    this.stopped = false;
    if (this.typed && this.savable && !this.holds.size) this.type(this.box);
  }

  private start(): Promise<boolean> {
    this.running ??= this.run().finally(() => {
      this.running = null;
      this.onchange?.();
    });
    return this.running;
  }

  private async run(): Promise<boolean> {
    let clashed = false;
    let fresh = false;
    for (;;) {
      if (this.unsure && !fresh && !this.closed) {
        try {
          await this.read();
        } catch (error) {
          this.trouble = { kind: "unanswered", message: describeError(error) };
          return false;
        }
      }
      fresh = false;
      if (!this.unsaved) this.trouble = null;
      if (!this.savable || this.halted) return !this.unsaved;
      const text = this.box;
      const result = await this.write(text);
      if (result === "clash") {
        // Another text is on the server. Reading it says whose: this screen's own late write is no clash.
        if (clashed) return false;
        clashed = true;
        try {
          await this.read();
        } catch (error) {
          this.trouble = { kind: "refused", message: whyNot(error) };
          return false;
        }
        fresh = true;
        continue;
      }
      if (result === "failed" && this.box === text) return false;
      if (this.timer !== null && !this.waiting) return !this.unsaved; // still typing: the pause saves it
      if (this.holds.size && !this.waiting) return !this.unsaved;
    }
  }

  private async write(text: string): Promise<"saved" | "clash" | "failed"> {
    this.sending = text;
    this.typed = false;
    this.trouble = null;
    this.writes += 1;
    this.onchange?.();
    try {
      const answer = await withTimeout(saveSocialDraft(this.context, this.id, text, this.topic, this.base.rev));
      this.base = { text, rev: answer?.draft_rev };
      this.unanswered.clear();
      this.unsure = false;
      this.wrote = true;
      forgetFullDraft(this.id);
      return "saved";
    } catch (error) {
      const answered = wasAnswered(error);
      if (!answered) {
        this.unanswered.add(text);
        this.unsure = true;
      }
      this.trouble = { kind: answered ? "refused" : "unanswered", message: whyNot(error) };
      return answered && error.status === 409 ? "clash" : "failed";
    } finally {
      this.sending = null;
      this.writes += 1;
    }
  }

  /** Keep the box's text over the other one, and save it. */
  useMine(): Promise<boolean> {
    if (this.theirs) this.base = { text: this.theirs.text, rev: this.theirs.rev };
    this.theirs = null;
    return this.flush();
  }

  /** Take the server's text, read fresh, in place of the box's; null when more was typed meanwhile, which stays. */
  async loadTheirs(): Promise<SocialSlotDetail | null> {
    const was = this.box;
    const detail = await this.read();
    if (this.unsaved && this.box !== was) return null;
    if (this.theirs) this.base = { text: this.theirs.text, rev: this.theirs.rev };
    this.drop();
    return detail;
  }

  /** The post was posted or skipped: nothing is saved any more. */
  finish(): void {
    this.disarm();
    this.closed = true;
  }

  /** Throw the unsaved text away for good. What a write nobody answered left on the server shows when it lands. */
  drop(): void {
    this.disarm();
    this.unsure = false;
    this.box = this.base.text;
    this.typed = false;
    this.theirs = null;
    this.trouble = null;
  }
}

const whyNot = (error: unknown): string => (isGone(error) ? "this post was deleted" : describeError(error));

const savers = new Map<string, PostSaver>();

/** The saver of post *id*, made on first use. */
export function saverFor(context: ExtensionContext, id: string): PostSaver {
  let saver = savers.get(id);
  if (!saver) savers.set(id, (saver = new PostSaver(id, context)));
  saver.use(context);
  return saver;
}

/** Post *id* was deleted: nothing of it is saved or kept any more. */
export function forgetSaver(id: string): void {
  const saver = savers.get(id);
  if (!saver) return;
  saver.finish();
  saver.wrote = false;
  savers.delete(id);
  forgetFullDraft(id);
}

/** Forget every saver and the text it kept (tests start clean). */
export function resetSavers(): void {
  for (const saver of savers.values()) saver.hold("reset");
  savers.clear();
}

// A hidden page may never come back: what was typed goes out now.
const leaveAll = (): void => {
  for (const saver of savers.values()) saver.leave();
};
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") leaveAll();
});
window.addEventListener("pagehide", leaveAll);
