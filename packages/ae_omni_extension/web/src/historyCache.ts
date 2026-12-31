// The opened row's loaded histories (2026-11-16). A plain module so attention.ts, needsMore.ts and
// needsBulk.ts can all drop an item's entry after something is done to it, without importing each
// other. A cached history is good for HISTORY_TTL_MS; any action on the item forgets it at once, so
// reopening the row shows the action just taken.

import type { AttentionHistory } from "./api";

export const HISTORY_TTL_MS = 30_000;
export const histories = new Map<string, { at: number; value: AttentionHistory | { error: unknown } }>();

// Two reads of one history can finish in the other order, also after the row that asked is closed. Every
// read takes a number first, and an answer older than what is kept, or than the last forgetting, is dropped.
let asks = 0;
let floor = 0;
const floors = new Map<string, number>();

/** The number of a read that starts now, for `keepHistory`. */
export const askHistory = (): number => ++asks;

/** Keep the answer of read number *ask*; false (and nothing kept) when a newer one is here already. */
export function keepHistory(id: string, ask: number, value: AttentionHistory | { error: unknown }): boolean {
  if (ask < Math.max(floor, floors.get(id) ?? 0)) return false;
  floors.set(id, ask);
  histories.set(id, { at: Date.now(), value });
  return true;
}

/** Drop what is cached for *ids* (after a snooze, dismiss, wake or restore of them). */
export function forgetHistory(...ids: string[]): void {
  for (const id of ids) {
    histories.delete(id);
    floors.set(id, asks + 1);
  }
}

/** Forget every loaded history (another viewer, and the tests start clean). */
export function resetHistories(): void {
  histories.clear();
  floors.clear();
  floor = asks + 1;
}
