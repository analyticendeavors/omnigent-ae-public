// A post as a card (2026-11-06): the phone's Month lists the picked day's posts as these cards
// under its dots. Since 2026-12-03 the Week is the day list in socialPanes.ts, on a phone too.

import type { SocialSlot, SocialView } from "./api";
import { type DayKey, dayLabel } from "./calendar";
import { el } from "./dom";
import { checkIcon, linkedinIcon, youtubeIcon } from "./icons";
import { CHANNEL_NAMES, slotTitle, zonedParts } from "./socialWords";

/** "Mon, Nov 9" */
export const agendaDay = (key: DayKey): string => dayLabel(key).replace(" ", ", ");

/** The time for a card's right edge: the clock time, or how long ago for an overdue post. */
export function cardWhen(slot: SocialSlot, now: number, tz: string): string {
  const ms = Date.parse(slot.due);
  const parts = zonedParts(ms, tz);
  if (slot.state === "planned" && ms < now) return now - ms < 6 * 86_400_000 ? parts.weekday : parts.date;
  return parts.time;
}

export interface CardOptions {
  view: SocialView;
  now: number;
  /** The post open in the editor, outlined. */
  openSlot: string | null;
  /** Name the weekday in the time (the EARLIER group mixes days). */
  withDay?: boolean;
  onOpen: (slot: SocialSlot) => void;
}

/** One post as a card: platform badge, title, draft state, time. Tapping it opens the editor. */
export function agendaCard(slot: SocialSlot, options: CardOptions): HTMLElement {
  const { view, now } = options;
  const late = slot.state === "planned" && Date.parse(slot.due) < now;
  const linkedin = slot.platform === "linkedin";
  const channel = slot.channel && slot.kind !== "tool" && slot.kind !== "expert" ? (CHANNEL_NAMES[slot.channel] ?? slot.channel) : "";
  const state =
    slot.state === "posted"
      ? el("span", { class: "sv-ac-ok" }, checkIcon(), "Posted")
      : slot.state === "skipped"
        ? el("span", {}, "Skipped")
        : el("span", { class: slot.has_draft ? "" : "sv-ac-nd" }, slot.has_draft ? "Draft ready" : "No draft");
  const card = el(
    "button",
    {
      type: "button",
      class: `sv-ac${late ? " is-late" : ""} st-${slot.state}${options.openSlot === slot.id ? " is-open" : ""}`,
      "data-slot": slot.id,
    },
    el(
      "span",
      { class: `sv-ac-badge ${linkedin ? "b-li" : "b-yt"}`, title: linkedin ? "LinkedIn" : "YouTube", role: "img", "aria-label": linkedin ? "LinkedIn" : "YouTube" },
      linkedin ? linkedinIcon(14) : youtubeIcon(14),
    ),
    el(
      "span",
      { class: "sv-ac-text" },
      el("span", { class: "sv-ac-title" }, slotTitle(slot)),
      el("span", { class: "sv-ac-sub" }, state, channel ? ` · ${channel}` : "", slot.skippable && slot.state === "planned" ? " · optional" : ""),
    ),
    el("span", { class: "sv-ac-time" }, options.withDay ? `${zonedParts(Date.parse(slot.due), view.rules.tz).weekday} ${cardWhen(slot, now, view.rules.tz)}` : cardWhen(slot, now, view.rules.tz)),
  );
  card.addEventListener("click", () => options.onOpen(slot));
  return card;
}
