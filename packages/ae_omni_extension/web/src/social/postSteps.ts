// The numbered steps beside an open post (2026-12-21): which ones this post has, in what order, which can be
// pressed now and why the others cannot. Nothing here touches the page, so each rule is a plain test.

import type { SocialSlot, SocialSlotDetail } from "../api";
import { diagramComment, NOT_ARCHIVED } from "../socialCollab";
import { zonedParts } from "../socialWords";
import { activeRequest, checking, countChars, LIMIT } from "./postText";

export type StepId = "draft" | "share" | "picture" | "video" | "open" | "comment" | "posted";

export interface Step {
  id: StepId;
  title: string;
  /** The second line: what it does, or why it cannot be pressed now. */
  sub: string;
  /** The button's word. */
  label: string;
  off: boolean;
  /** Off for a moment only (the picture is loading): it keeps its turn. */
  soon?: boolean;
}

export interface StepFacts {
  slot: SocialSlotDetail;
  /** The rules' time zone. */
  tz: string;
  hasText: boolean;
  /** Over the character limit. */
  over: boolean;
  picture: "none" | "loading" | "ready" | "failed";
  /** "1,280 by 720", once measured. */
  size: string;
  /** The browser would not copy the picture, so it was downloaded. */
  downloaded: boolean;
  /** The video file's link was opened or refused already: its button copies the link. */
  linkTried: boolean;
  /** The phone's share sheet takes the text and the picture in one tap. */
  sheet: boolean;
  /** The share waits for the picture. */
  waiting: boolean;
  /** Where Posted leads: the next post late or due today, or the calendar; null: nowhere else (the pop-up). */
  leadsTo: "late" | "calendar" | null;
}

const DAY = 86_400_000;

/** The kinds the box drafts on request, and those it also makes pictures for (the server's REQUEST_KINDS and
 *  REQUEST_PICTURES_FOR). */
const DRAFTED: SocialSlot["kind"][] = ["own", "video", "short", "live", "tool", "expert"];
const PICTURED: SocialSlot["kind"][] = ["own", "tool", "expert"];

/**
 * What to ask the box for on this post, or null when it cannot draft it: the one place that knows it. An own
 * post needs its topic; an expert post may have one (its old draft's topic is not it: the box picks a new one);
 * every other post is drafted from its video or tool, so its topic stays empty.
 */
export function draftAsk(slot: SocialSlot & { draft?: SocialSlotDetail["draft"] }): { topic: string; pictures: boolean } | null {
  if (!DRAFTED.includes(slot.kind) || slot.state !== "planned" || activeRequest(slot)) return null;
  if (slot.draft && (slot.draft.by === "reid" || slot.draft.edited)) return null;
  const asked = (slot.draft_request?.topic ?? "").trim();
  const topic = slot.kind === "own" ? asked || (slot.topic ?? "").trim() : slot.kind === "expert" ? asked : "";
  if (slot.kind === "own" && !topic) return null;
  return { topic, pictures: canPicture(slot) && (slot.draft_request?.pictures ?? true) };
}

/** The box can make pictures for this post: a LinkedIn post of those kinds that has none yet. */
export const canPicture = (slot: SocialSlot): boolean => PICTURED.includes(slot.kind) && slot.platform === "linkedin" && !slot.visuals?.length;

/** A Short that a collaborator joins carries the video file, not a picture. */
export const fileOnly = (slot: SocialSlotDetail): boolean => slot.visual_label === "video_file";

/** The owner may add a picture: the post is open and its picture goes with it. */
export const canUpload = (slot: SocialSlotDetail): boolean => slot.state === "planned" && !fileOnly(slot);

/** "Tue Dec 22" on the rules' clock. */
export function shortDue(iso: string, tz: string): string {
  const at = zonedParts(Date.parse(iso), tz);
  return `${at.weekday} ${at.date}`.trim();
}

/** "Monday, Jan 4" on the rules' clock. */
export function longDue(iso: string, tz: string): string {
  const at = zonedParts(Date.parse(iso), tz);
  const [month, day, year] = at.day.split("/").map(Number);
  return `${new Date(Date.UTC(year, month - 1, day, 12)).toLocaleDateString("en-US", { weekday: "long", timeZone: "UTC" })}, ${at.date}`;
}

/** The picture is the video's thumbnail and the video is not public yet. */
export const pictureLater = (slot: SocialSlotDetail): boolean => !slot.visual && /once the video is public/i.test(slot.visual_note ?? "");

/** When the weekly run writes this post: it takes the posts due within seven days. */
export function weeklyRun(slot: SocialSlotDetail, now: number, tz: string): string {
  const from = Date.parse(slot.due) - 7 * DAY;
  return from > now ? `The weekly run drafts it from ${shortDue(new Date(from).toISOString(), tz)}.` : "The next weekly run drafts it.";
}

/** What the lines above "Sources:" in a first comment link to, and how many pages stand under it. */
function named(slot: SocialSlotDetail, text: string): string {
  const [links, sources] = text.split(/(?:^|\n)Sources:[^\S\n]*(?:\n|$)/);
  const collab = slot.collab_steps?.first_comment;
  const parts: string[] = [];
  if (collab && links.includes(collab.text)) parts.push(collab.full ? "Short and full video links" : "The Short's link");
  if (slot.diagram_steps && links.includes(slot.diagram_steps.url)) parts.push(parts.length ? "the diagram's" : "The diagram's link");
  if (!parts.length && links.trim()) parts.push(/https:\/\//.test(links) ? "The video's link" : "A line of text");
  const pages = (sources ?? "").split("\n").filter((l) => l.trim()).length;
  if (pages) parts.push(`${pages} ${pages === 1 ? "source" : "sources"}`);
  return parts.length > 2 ? `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}` : parts.join(" and ");
}

/** LinkedIn's limit on one comment, as the server has it. */
export const MAX_FIRST_COMMENT = 1250;

/** Another picture was picked: put its link (or none) in the server's comment and keep the sources, until the post is read again. */
export function relinkComment(slot: SocialSlotDetail): void {
  const whole = slot.first_comment_text;
  if (typeof whole !== "string" && whole !== null) return;
  const sources = (/(?:^|\n)Sources:[^\S\n]*\n([\s\S]*)$/.exec(whole ?? "")?.[1] ?? "").split("\n").filter((l) => l.trim());
  const links = [slot.collab_steps?.first_comment?.text, slot.diagram_steps && diagramComment(slot.diagram_steps.url)].filter(Boolean).join("\n\n");
  // The server's rule (social_sources.first_comment): over the limit the sources go, last first, never a link.
  for (; sources.length; sources.pop()) {
    const text = [links, `Sources:\n${sources.join("\n")}`].filter(Boolean).join("\n\n");
    if (countChars(text) <= MAX_FIRST_COMMENT) return void (slot.first_comment_text = text);
  }
  slot.first_comment_text = links;
}

/** The comment to paste under the post, as the server gives it; null when there is none. A server from before
 *  `first_comment_text` (2026-12-22) gives its parts instead, and so does a picture picked a moment ago. */
export function firstComment(slot: SocialSlotDetail): { text: string; sub: string } | null {
  const whole = slot.first_comment_text;
  if (typeof whole === "string") return whole.trim() ? { text: whole, sub: named(slot, whole) } : null;
  const links = slot.collab_steps?.first_comment;
  const diagram = slot.diagram_steps;
  const parts = [links?.text, diagram && diagramComment(diagram.url)].filter((t): t is string => !!t);
  if (!parts.length) return null;
  const sub = links ? (links.full ? "Short and full video links" : "The Short's link") : "The diagram's link";
  return { text: parts.join("\n\n"), sub: links && diagram ? `${sub}, and the diagram's` : sub };
}

/** A new fact check of a changed text is on its way: it brings the sources for the first comment. */
const commentWaits = (slot: SocialSlotDetail): boolean => slot.platform === "linkedin" && slot.state === "planned" && !!slot.check?.stale && checking(slot.check);

const WORDS = ["zero", "one", "two", "three", "four", "five", "six"];

export function postSteps(f: StepFacts): { heading: string; steps: Step[] } {
  const { slot } = f;
  const steps: Step[] = [];
  const add = (id: StepId, title: string, sub: string, label: string, off = false) => steps.push({ id, title, sub, label, off });
  const linkedin = slot.platform === "linkedin";
  // An expert post starts empty: LinkedIn's own box is a fair place to write it.
  const needsText = !f.hasText && slot.kind !== "expert";
  if (needsText) {
    if (activeRequest(slot)) add("draft", "Get the text", "The box is drafting it", "Write");
    else if (draftAsk(slot)) add("draft", "Get the text", "Draft it, or write it", "Draft");
    else add("draft", "Get the text", "Write it in the post", "Write");
  }
  const tooLong = `Over ${LIMIT.toLocaleString("en-US")} characters`;
  const later = pictureLater(slot);

  const picture = (): void => {
    if (fileOnly(slot)) {
      const url = slot.collab_steps?.video?.url;
      return void add("video", "Get the video file", url ? "This post carries it, not a picture" : NOT_ARCHIVED, f.linkTried && url ? "Copy link" : "Get file", !url);
    }
    const [title, label] = linkedin ? ["Copy the picture", "Copy"] : ["Download the picture", "Download"];
    if (later) return void add("picture", title, `Once the video is public, ${shortDue(slot.due, f.tz)}`, label, true);
    if (f.picture === "failed") return void add("picture", title, "It could not load", "Retry");
    if (f.picture === "loading") return void steps.push({ id: "picture", title, sub: "Loading...", label, off: true, soon: true });
    if (f.picture === "ready") return void add("picture", title, f.downloaded ? "Downloaded: add it to the post there" : f.size || (linkedin ? "Paste it into the post" : "Add it to the post there"), label);
    // No picture: the step stays only while the post is still being put together, as the drawing has it.
    if (needsText && !slot.visual_note) add("picture", title, "None yet", label, true);
  };
  if (f.sheet) {
    const sub = needsText
      ? "Needs text"
      : f.over
        ? tooLong
        : f.waiting
          ? "Loading the picture..."
          : fileOnly(slot)
            ? "The text only. Add the video in LinkedIn"
            : f.picture === "ready"
              ? "The text and the picture go along"
              : f.picture === "failed"
                ? "The picture could not load: the text only"
                : f.picture === "loading"
                  ? "The picture is not ready: only the text goes along"
                  : "The text goes along";
    if (fileOnly(slot)) picture();
    add("share", "Share to LinkedIn", sub, "Share", needsText || f.over || f.waiting);
  } else {
    if (linkedin) picture();
    const off = needsText || f.over;
    const sub = needsText ? "Needs text" : f.over ? tooLong : !f.hasText ? "It opens empty: write it there" : linkedin ? "The text is already filled in" : "The text is copied: paste it there";
    add("open", linkedin ? "Open LinkedIn" : "Open YouTube", sub, "Open", off);
    if (!linkedin) picture();
  }
  // The sources of an old text are left out of the comment until the new check ends, so it is not whole before that.
  if (commentWaits(slot)) steps.push({ id: "comment", title: "Paste the first comment", sub: "Waits for the fact check", label: "Copy", off: true, soon: true });
  else {
    const comment = firstComment(slot);
    if (comment) add("comment", "Paste the first comment", comment.sub, "Copy", needsText);
  }
  add(
    "posted",
    "Mark it posted",
    needsText ? "Posted it already?" : f.leadsTo === "late" ? "Then the next post due opens" : f.leadsTo === "calendar" ? "Then the calendar opens" : "It leaves the plan",
    "Posted",
  );
  const n = steps.length;
  return { heading: needsText ? "To post it, first" : `Post it in ${WORDS[n] ?? n} ${n === 1 ? "step" : "steps"}`, steps };
}

/** The step to do next: the first open one after the last one done, else the first that is not done. */
export function nextStep(steps: Step[], done: ReadonlySet<StepId>): StepId | null {
  let last = -1;
  steps.forEach((s, i) => {
    if (done.has(s.id)) last = i;
  });
  const free = (s: Step) => !done.has(s.id) && (!s.off || s.soon);
  return (steps.slice(last + 1).find(free) ?? steps.find(free))?.id ?? null;
}
