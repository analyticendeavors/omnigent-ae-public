// Deleted posts (2026-12-22): a post deleted from its own page leaves every list at once, and a read of the posts
// that began before the delete, and still holds it, cannot bring it back.

import type { SocialView } from "../api";

const gone: string[] = [];

/** How many posts were deleted so far: taken before a read, it says which ones that read may still hold. */
export const deletedSoFar = (): number => gone.length;

/** Post *id* was deleted since *before* posts were. */
export const deletedSince = (id: string, before: number): boolean => gone.indexOf(id, before) >= 0;

/** Post *id* is gone: *view*, which the calendar, the lists and the arrows share, loses it now. */
export function noteDeleted(id: string, view: SocialView | null): void {
  gone.push(id);
  if (view) view.slots = view.slots.filter((slot) => slot.id !== id);
}

/** *view*, read since *before* posts were deleted, without the ones deleted during the read. */
export function withoutDeleted(view: SocialView, before: number): SocialView {
  const late = gone.slice(before);
  return late.length && Array.isArray(view?.slots) ? { ...view, slots: view.slots.filter((slot) => !late.includes(slot.id)) } : view;
}
