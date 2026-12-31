// One change at a time per post (2026-12-21): Posted, Skip, Move and Reopen, from the post, its bar, a toast's Undo
// or the "Did you post it?" question. A second press on any of them while one runs does nothing.

const running = new Map<string, Promise<void>>();
const listeners = new Set<(id: string) => void>();

const tell = (id: string): void => {
  for (const listener of [...listeners]) listener(id);
};

export const isBusy = (id: string): boolean => running.has(id);

/** Called when a change of a post begins and ends; returns the stop function. */
export function onBusy(listener: (id: string) => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Run *act*, unless a change of post *id* is running: then only wait for that one. */
export function once(id: string, act: () => Promise<void>): Promise<void> {
  const have = running.get(id);
  if (have) return have;
  const task = act().finally(() => {
    running.delete(id);
    tell(id);
  });
  running.set(id, task);
  tell(id);
  return task;
}

/** The change of post *id* that is running now, if any. */
export const runningChange = (id: string): Promise<void> | undefined => running.get(id);
