// How the rest of the Admin Center opens the Shorts review (2026-12-19).
//
// Why a seam: the review (levels 3 and 4 of the voted Social tab design) replaces the Social tab's body, and
// more than one place opens it, and each lands where the voted design puts it: the Needs you row "Shorts review"
// on the first Short that needs work (level 4, the default `at: "first"`), the Social tab rail's Review Shorts on
// the stream's checklist hub (level 3, `at: "hub"`), one step after its line in the left list (level 2). Each calls
// openShortsReview with the stream's video id; the Social tab's host (host.ts) registers the one opener when it
// mounts. Nothing here imports the view, so a caller stays light and its tests need no page.

/** Where the review opens: the stream's checklist hub, or the first Short that needs work (the default). */
export interface ShortsReviewAt {
  at: "hub" | "first";
}

export type ShortsReviewOpener = (video: string, where: ShortsReviewAt) => void;

let opener: ShortsReviewOpener | null = null;

/** Register the opener (the Social tab host); returns the call that takes it away again. */
export function setShortsReviewOpener(next: ShortsReviewOpener): () => void {
  opener = next;
  return () => {
    if (opener === next) opener = null;
  };
}

/** Open the review of one stream, at its first Short that needs attention unless *where* says the hub. False
 *  when no Social tab is mounted. */
export function openShortsReview(video: string, where: ShortsReviewAt = { at: "first" }): boolean {
  if (!opener) return false;
  opener(video, where);
  return true;
}

/** The video id in a Needs you item's id (`shorts:<video id>`), or null. */
export function reviewVideoOf(id: string): string | null {
  const video = id.startsWith("shorts:") ? id.slice("shorts:".length) : "";
  return /^[A-Za-z0-9_-]{6,20}$/.test(video) ? video : null;
}
