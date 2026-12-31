// The Shorts review inside the Admin Center's Social tab (2026-12-19; voted design: level 3 replaces the tab's
// body, level 4 replaces level 3, Back returns to the tab at the same scroll).
//
// adminShell.ts calls mountShortsHost once it builds the Social panel. The host registers the one opener
// (nav.ts) that the Needs you row "Shorts review" and, later, the Social tab's rail card call. Opening hides the
// panel's own children (they keep their state and timers), shows the review in their place and keeps the scroll
// position; leaving puts them back and scrolls to where the owner was.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { fetchLivestreams } from "../api";
import { REVEAL_CARD_EVENT } from "../cardNav";
import { adminReviewAdapter } from "./admin";
import { type ShortsReviewAt, setShortsReviewOpener } from "./nav";
import { createReview, type Review } from "./view";

export interface ShortsHostOptions {
  context: ExtensionContext;
  /** The Social tab's panel. */
  panel: HTMLElement;
  /** Bring the Social tab forward; false when this page has none. */
  showTab: () => boolean;
}

function scroller(node: HTMLElement): HTMLElement {
  for (let at: HTMLElement | null = node.parentElement; at; at = at.parentElement) {
    const overflow = getComputedStyle(at).overflowY;
    if ((overflow === "auto" || overflow === "scroll") && at.scrollHeight > at.clientHeight) return at;
  }
  return (document.scrollingElement as HTMLElement | null) ?? document.documentElement;
}

function httpsOnly(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  try {
    return new URL(raw).protocol === "https:" ? raw : null;
  } catch {
    return null;
  }
}

/** Mount the host; returns the call that takes the opener away and stops the review. */
export function mountShortsHost(options: ShortsHostOptions): () => void {
  const { context, panel, showTab } = options;
  let review: Review | null = null;
  let site: string | null = null;
  let siteAsked = false;
  let hidden: HTMLElement[] = [];
  let scroll: { node: HTMLElement; top: number } | null = null;
  // The control that opened the review (a rail button, a Needs you row); Back puts keyboard focus there again.
  let opener: HTMLElement | null = null;

  const learnSite = (): void => {
    if (siteAsked) return;
    siteAsked = true;
    // The Streams site's address rides on the livestreams answer; Copy link for Steve needs it, nothing else does.
    void fetchLivestreams(context).then(
      (answer) => {
        site = "off" in answer ? null : httpsOnly((answer as { site_url?: unknown }).site_url);
      },
      () => undefined,
    );
  };

  // restore: put the scroll and the focus back where they were (Back, Esc, teardown). "Open card" passes false:
  // it scrolls to and focuses its own card, which a restore on the next frame would undo.
  const leave = (restore = true): void => {
    if (!review) return;
    review.root.remove();
    for (const node of hidden) node.hidden = false;
    hidden = [];
    const back = scroll;
    scroll = null;
    const focus = opener;
    opener = null;
    if (!restore) return;
    requestAnimationFrame(() => {
      if (back) back.node.scrollTop = back.top;
      // Only when nothing else took focus meanwhile (the review's own control went with it), and only to a
      // control still on the page: a redraw while the review was open may have replaced the button.
      const active = document.activeElement;
      const free = !active || active === document.body || !active.isConnected;
      if (free && focus?.isConnected) focus.focus({ preventScroll: true });
    });
  };

  const ensure = (): Review => {
    if (review) return review;
    review = createReview({ adapter: adminReviewAdapter(context, () => site), exit: () => leave(), parent: "Social" });
    return review;
  };

  const enter = (video: string, where: ShortsReviewAt = { at: "first" }): void => {
    if (!showTab()) return;
    learnSite();
    const current = ensure();
    if (!current.root.isConnected) {
      const node = scroller(panel);
      scroll = { node, top: node.scrollTop };
      opener = document.activeElement instanceof HTMLElement && document.activeElement !== document.body ? document.activeElement : null;
      hidden = [...panel.children].filter((child): child is HTMLElement => child instanceof HTMLElement && !child.hidden);
      for (const child of hidden) child.hidden = true;
      panel.append(current.root);
    }
    void current.open(video, { deep: where.at !== "hub" }).then(() => {
      current.root.scrollIntoView?.({ block: "start" });
    });
  };

  const unregister = setShortsReviewOpener(enter);
  // "Open card" from Overview or Needs you targets a card under the hidden tab: close the review first (capture
  // phase, so it runs before the tab's own handler shows the card's section).
  const onReveal = (): void => leave(false);
  panel.addEventListener(REVEAL_CARD_EVENT, onReveal, true);
  return () => {
    unregister();
    panel.removeEventListener(REVEAL_CARD_EVENT, onReveal, true);
    leave();
    review?.stop();
    review = null;
  };
}
