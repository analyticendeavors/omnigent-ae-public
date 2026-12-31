// Leaving a post, and the actions that close it (2026-12-21): the text is saved first and nothing is asked. Only text
// that cannot be saved (refused, too long, empty, or changed elsewhere) brings up a question.

import { button, el, replaceChildren } from "../dom";
import { runningChange } from "./postLock";
import type { PostSaver } from "./postSave";

/** Where a visit to a post keeps its question. */
export interface Asker {
  saver: PostSaver;
  /** The question's place: kept through redraws, so no save or read takes the question away. */
  ask: HTMLElement;
  /** Counts the ways out that were pressed: only the last one goes on. */
  leaving: number;
  /** A way out pressed while a change of the post ran: it goes once that has ended. */
  out: (() => void) | null;
  /** Posted is going on to its next place now: a way out that waited is taken instead. */
  led: boolean;
  /** Discard waits (true), or its wait is over: the text box is read-only meanwhile. */
  still: (on: boolean) => void;
}

const HOLD = "leaving";

/**
 * Save, then *go*. *open* says whether the visit is still on screen after the wait. When the text cannot be saved the
 * question comes up, and *go* runs with `discard` once the person gives the text up: it drops the text (at once for a
 * way out, after its request for an action, so a refused action keeps it).
 */
export async function savedFirst(visit: Asker, open: () => boolean, go: (discard: boolean) => void | Promise<void>): Promise<void> {
  const { saver, ask } = visit;
  const turn = ++visit.leaving;
  replaceChildren(ask, []);
  if (saver.idle) return go(false);
  const saved = await saver.flush();
  if (!open() || turn !== visit.leaving) return;
  if (saved) return go(false);
  const discard = button("Discard", {
    kind: "danger",
    title: "Throw away the text that is not saved",
    onClick: async () => {
      replaceChildren(ask, []);
      saver.hold(HOLD);
      visit.still(true);
      try {
        await saver.halt(); // a write on its way ends first: what it left on the server is what the box shows
        if (open() && turn === visit.leaving) await go(true);
      } finally {
        saver.release(HOLD);
        visit.still(false);
      }
    },
  });
  const keep = button("Keep editing", { title: "Go back to the text", onClick: () => replaceChildren(ask, []) });
  replaceChildren(ask, [el("div", { class: "sv-ed-guard", role: "alert" }, el("span", {}, "This text is not saved."), discard, keep)]);
  ask.scrollIntoView?.({ block: "nearest" });
  keep.focus({ preventScroll: true });
}

/**
 * A way out of the post. While Posted, Skip, Move or Reopen runs it waits, and the last one pressed goes; a change that
 * failed clears `out`, so the person stays with the reason and the text.
 */
export function wayOut(visit: Asker, open: () => boolean, go: () => void): void {
  const change = visit.led ? undefined : runningChange(visit.saver.id);
  if (change) {
    const waits = visit.out !== null;
    visit.out = go;
    const resume = () => {
      if (visit.out && open()) wayOut(visit, open, visit.out);
    };
    if (!waits) void change.then(resume, resume);
    return;
  }
  const way = visit.out ?? go;
  visit.out = null;
  void savedFirst(visit, open, (discard) => {
    if (discard) visit.saver.drop();
    way();
  });
}
