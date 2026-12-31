// Scroll to an Admin Center card and focus its header, or the card where it has none (2026-11-06), opening it first on a phone.
//
// 2026-11-14 (concept D2): the cards live on tabs now, and a card on a tab that is not showing is
// in the page but hidden. The card raises `admin-reveal-card` first; adminShell.ts switches to the
// tab that holds it, so the scroll and the focus land on something visible. The group jump the
// status pills used (goToGroup) left with the pills.
//
// 2026-12-23: the box card holds two bands. "secrets" goes to the Secrets band and "host" to the Box health
// band, whose foot has the host's line; the event still names the card.
//
// "secrets:<KEY>" goes to the service of that key (2026-12-23, the Renew button of Needs you): the band opens its
// panel and takes the focus itself (secrets.ts), also when its keys are still being read.
//
// Why a module of its own: the Key Vault link on the Secrets card (secrets.ts) goes to a card, and
// secrets.ts cannot import the shell's file for this without a cycle. It reads the DOM only.

import type { AttentionSource } from "./api";

/** The event a card raises (bubbles) before it is scrolled to; the shell shows its tab. */
export const REVEAL_CARD_EVENT = "admin-reveal-card";

/** The event the Secrets band gets to open the service of the key in its detail. */
export const OPEN_KEY_EVENT = "admin-open-key";

/** The event a card raises (bubbles) to open one Needs you item; the shell that has a list takes it. */
export const OPEN_SOURCE_EVENT = "admin-open-source";

/** Ask for the item *id* of *source*; false when nothing on this page opened it. */
export function openSourceItem(from: HTMLElement, source: AttentionSource, id: string): boolean {
  return !from.dispatchEvent(
    new CustomEvent(OPEN_SOURCE_EVENT, { bubbles: true, cancelable: true, detail: { source, id } }),
  );
}

/** Go to the card *id* (board.ts CardId), to a band inside the box card, or to a key ("secrets:KEY"); false when this page has no such card. */
export function goToCard(id: string): boolean {
  const key = id.startsWith("secrets:") ? id.slice("secrets:".length) : null;
  // The Secrets band sits in the box card, the Databricks credit in the Cloud bill band.
  const band = key ? "secrets" : id === "secrets" || id === "credit" ? id : null;
  const inside = band ? document.querySelector<HTMLElement>(`.admin-card [data-band="${band}"]${band === "credit" ? ":not([hidden])" : ""}`) : null;
  const card =
    inside?.closest<HTMLElement>(".admin-card") ??
    document.querySelector<HTMLElement>(`.admin-card[data-card="${id === "host" || key ? "box" : id}"]`);
  if (!card) return false;
  card.dispatchEvent(new CustomEvent(REVEAL_CARD_EVENT, { bubbles: true, detail: card.dataset.card }));
  // board.ts folds cards on a phone; the header toggle opens it.
  if (card.classList.contains("is-folded")) {
    card.querySelector<HTMLButtonElement>(".admin-card-toggle")?.click();
  }
  const place = inside ?? card;
  if (key && !place.dispatchEvent(new CustomEvent(OPEN_KEY_EVENT, { cancelable: true, detail: key }))) return true;
  place.scrollIntoView?.({ block: "start", behavior: "smooth" });
  // A card with no toggle (Deploys, since 2026-12-22) and the Secrets band take the focus themselves.
  let target = place.querySelector<HTMLElement>(".admin-card-toggle");
  if (!target) {
    place.tabIndex = -1;
    // Only for this jump: left on, a later mouse press inside the card would focus and outline all of it.
    place.addEventListener("blur", () => place.removeAttribute("tabindex"), { once: true });
    target = place;
  }
  target.focus({ preventScroll: true });
  return true;
}
