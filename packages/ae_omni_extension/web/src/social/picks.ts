// The picks of one visit to a post (2026-12-22): which picture was picked, the wait before it counts, and the save.
// The picker is drawn again whenever the post is, so none of this may live in a drawing: a new one binds here, shows
// what was picked last, and hears how its save went.
//
// - A pick counts once the picks stop for SETTLE_MS. Saves go one at a time, and only the newest waiting one is sent.
// - A refused save, or one with no answer in time, goes back to the last pick the server confirmed.
// - A read that began before a pick was saved may still hold the old one: the saved pick stands over it.

import { describeError, type SocialSlot } from "../api";
import { maybeDone, RequestTimeout } from "../requestTimeout";

/** How long the picks must stop before the full picture loads and the pick is saved. */
export const SETTLE_MS = 350;

export interface Pick {
  choice: string;
  by: SocialSlot["visual_choice_by"];
}

/** What a drawing of the picker does for the picks. */
export interface PickDrawing {
  /** *sha* is the made picture that was tapped. */
  send: (choice: string, sha?: string) => Promise<unknown>;
  /** The picks stopped: the picture itself loads. */
  settled: () => void;
  saved: () => void;
  /** The server refused: show *pick* again, and say *why*. */
  refused: (pick: Pick, why: string) => void;
}

let landings = 0;
const begun = new WeakMap<object, number>();
/** Taken before a post is read, for `noteRead`. */
export const picksSoFar = (): number => landings;
/** *slot* was read from *before* on. */
export const noteRead = (slot: object, before: number): void => void begun.set(slot, before);

export class Picks {
  /** Picked here, and not answered by the server yet. */
  private wanted: string | null = null;
  /** The sha of that picture: after a replacement its id names another one. */
  private wantedSha: string | undefined;
  private confirmed: Pick | null = null;
  /** The count at which `confirmed` was saved here. */
  private landed = 0;
  private slot: SocialSlot | null = null;
  private drawing: PickDrawing | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private saving = false;
  private waiting: { choice: string; sha?: string } | null = null;

  /** *drawing* shows *slot* from now on. The pick it must show instead of the one in *slot*, if any. */
  bind(slot: SocialSlot, drawing: PickDrawing): Pick | null {
    this.drawing = drawing;
    if (this.slot === slot) return null; // drawn again from the same answer, which follows the picks
    this.slot = slot;
    const there = (choice: string, sha?: string) => slot.state === "planned" && (choice === "none" || !!slot.visuals?.some((m) => m.id === choice && (!sha || m.key === sha)));
    if (this.confirmed && (begun.get(slot) ?? landings) < this.landed && there(this.confirmed.choice)) {
      if (this.wanted === null) return this.confirmed;
    } else this.confirmed = { choice: slot.visual_choice ?? "c1", by: slot.visual_choice_by };
    if (this.wanted === null) return null;
    if (there(this.wanted, this.wantedSha)) return { choice: this.wanted, by: "reid" };
    this.wanted = this.waiting = null; // the picture is gone, or the post is closed
    this.disarm();
    return null;
  }

  pick(choice: string, sha?: string): void {
    this.wanted = choice;
    this.wantedSha = sha;
    this.disarm();
    this.timer = setTimeout(() => {
      this.timer = null;
      this.waiting = { choice, sha };
      this.drawing?.settled();
      void this.save();
    }, SETTLE_MS);
  }

  private disarm(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }

  private async save(): Promise<void> {
    if (this.saving) return;
    this.saving = true;
    while (this.waiting !== null) {
      const { choice: next, sha } = this.waiting;
      this.waiting = null;
      try {
        await this.drawing?.send(next, sha);
        this.confirmed = { choice: next, by: "reid" };
        this.landed = ++landings;
        if (this.waiting !== null) continue;
        if (this.wanted === next && this.timer === null) this.wanted = null;
        this.drawing?.saved();
      } catch (error) {
        // Picked again while this one was saving: the newer pick decides.
        if (this.waiting !== null || this.timer !== null || this.wanted !== next) continue;
        this.wanted = null;
        this.drawing?.refused(this.confirmed as Pick, error instanceof RequestTimeout ? maybeDone("the picture pick") : `Could not save the picture pick (${describeError(error)}). Try again.`);
      }
    }
    this.saving = false;
  }
}
