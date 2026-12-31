// The parts of an open post that need only the calendar's row (2026-12-21): the card's heading, the due line, and
// the first look, which stands until the post itself is read.

import type { SocialSlot, SocialView } from "../api";
import { el } from "../dom";
import { photoIcon, socialIcon } from "../icons";
import { longWhen } from "../socialPanes";
import { CHANNEL_FULL_NAMES, ideaOf, slotTitle, zonedParts } from "../socialWords";
import { longDue, shortDue } from "./postSteps";

const DAY = 86_400_000;

/** "Late since 6 AM today", "Today, 5 PM" or "Monday, Jan 4, 9 AM", on the rules' clock. */
export function whenLine(slot: SocialSlot, now: number, tz: string): { text: string; late: boolean } {
  const due = Date.parse(slot.due);
  const at = zonedParts(due, tz);
  const time = at.time.replace(":00", "");
  const today = at.day === zonedParts(now, tz).day;
  if (slot.state === "posted") return { text: `Posted ${slot.posted ? shortDue(slot.posted.at, tz) : ""}`.trim(), late: false };
  if (slot.state === "skipped") return { text: "Skipped", late: false };
  if (due < now) {
    const since = today ? `${time} today` : at.day === zonedParts(now - DAY, tz).day ? `${time} yesterday` : `${at.weekday} ${at.date}, ${time}`;
    return { text: `Late since ${since}`, late: true };
  }
  if (today) return { text: `Today, ${time}`, late: false };
  return { text: `${longDue(slot.due, tz)}, ${time}`, late: false };
}

/** Who posts it and where, as the site shows it over the text. */
export function cardHead(slot: SocialSlot, view: SocialView | null, tz: string): HTMLElement {
  const linkedin = slot.platform === "linkedin";
  const at = whenLine(slot, Date.now(), tz);
  const isNow = slot.state === "planned" && (at.late || at.text.startsWith("Today"));
  const who = slot.channel ? (view?.channel_names?.[slot.channel] ?? CHANNEL_FULL_NAMES[slot.channel] ?? slot.channel.toUpperCase()) : "Your own profile";
  const where = linkedin ? (slot.channel ? "Company page" : "LinkedIn") : "YouTube post";
  return el(
    "header",
    { class: "st-post-head" },
    el("span", { class: `st-post-mark${slot.channel ? ` st-post-mark-${slot.channel}` : ""}`, "aria-hidden": "true" }, slot.channel ? slot.channel.toUpperCase() : socialIcon(linkedin ? "linkedin" : "youtube", 24)),
    el("span", {}, el("b", {}, who), el("small", {}, [where, isNow ? "now" : zonedParts(Date.parse(slot.posted?.at ?? slot.due), tz).date].filter(Boolean).join(", "))),
  );
}

/** The side panel's first line: the channel and when the post is due. */
export function dueLine(slot: SocialSlot, tz: string): HTMLElement {
  const at = whenLine(slot, Date.now(), tz);
  const extra = [slot.rescheduled ? "Moved" : "", slot.skippable && slot.state === "planned" ? "Optional" : ""].filter(Boolean).join(", ");
  return el(
    "p",
    { class: "st-post-when" },
    slot.channel ? el("span", { class: `st-ch st-ch-${slot.channel}` }, slot.channel.toUpperCase()) : null,
    el("span", { class: at.late ? "st-late" : "", title: `Due ${longWhen(Date.parse(slot.due), tz)}` }, at.text),
    extra ? el("small", {}, extra) : null,
  );
}

/** The text again with its links and hashtags coloured; it also gives the box its height. */
export function mirrorText(text: string): (Node | string)[] {
  const nodes = text.split(/(https?:\/\/\S+|#[\p{L}\p{N}_]+)/u).map((part, i) => (i % 2 ? el("span", { class: "st-post-tag" }, part) : part));
  return [...nodes, "\u200b"]; // a last empty line keeps its height
}

/** The post as the calendar knows it, in the places the real one takes: nothing in it can be pressed or edited. */
export function firstLook(slot: SocialSlot, view: SocialView | null): HTMLElement {
  const tz = view?.rules.tz ?? "UTC";
  const words = slot.draft_preview
    ? el("div", { class: "st-post-text is-closed" }, el("div", { class: "st-post-mirror is-empty" }, slot.draft_preview))
    : el("div", { class: "st-post-empty" }, el("p", {}, slot.title || ideaOf(slot) || slotTitle(slot)));
  const picture = slot.visual || slot.visuals?.length || slot.state === "planned" ? el("div", { class: "st-post-nopic", "aria-hidden": "true" }, photoIcon()) : null;
  return el(
    "div",
    { class: "st-post" },
    el(
      "div",
      { class: "st-post-grid" },
      el("div", { class: "st-post-left" }, el("article", { class: "st-post-card", "aria-busy": "true" }, cardHead(slot, view, tz), words, picture), el("p", { class: "st-post-quiet", role: "status" }, "Loading the post...")),
      el("div", { class: "st-post-side" }, dueLine(slot, tz)),
    ),
  );
}
