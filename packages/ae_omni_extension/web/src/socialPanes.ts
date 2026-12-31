// The Social full view's three panes (2026-12-03, phase 1 of the redesign): the left pane's posts
// grouped by day with a pinned 7-day strip, the facts line under the open post's title, and the
// right pane's files list. The owner picked this layout from mockups (option A of five votes):
// the old view repeated every post three times (calendar, "Posts on <day>", "Not posted yet"),
// gave the editor a third of the width, and showed the picture with a "long-press to save" hint
// and no way to get the Short's video file beside it.
//
// The pure parts (weekGroups, factParts, postFiles) are tested alone; the draw parts take the
// view's state and callbacks and never call the server themselves, except to load a row's
// picture through socialVisual.ts (cached for the page's life).

import type { ExtensionContext } from "@omnigent/extension-sdk";
import type { SocialSlot, SocialSlotDetail, SocialThumb } from "./api";
import { type DayKey, dayKeyOf, dayLabel, type Filter, matches, weekKeys } from "./calendar";
import { el } from "./dom";
import { linkedinIcon, pencilIcon, plusIcon, toolIcon, youtubeIcon } from "./icons";
import { loadPreview, loadVisual, visualUrl } from "./socialVisual";
import { CHANNEL_NAMES, slotTitle, zonedParts } from "./socialWords";

/** A planned post whose time has passed. */
export const isLate = (slot: SocialSlot, now: number): boolean => slot.state === "planned" && Date.parse(slot.due) < now;

export interface DayGroup {
  day: DayKey;
  /** Planned and posted posts, by due time. */
  live: SocialSlot[];
  /** Skipped posts: folded into one "N skipped" line. */
  skipped: SocialSlot[];
  /** How many of the live posts are late. */
  late: number;
  today: boolean;
}

/**
 * The left pane's groups. A week: one group per day, Monday first, empty days included ("Nothing
 * planned"). Late only (the bar's overdue pill): one group per day that holds a late post, from
 * any week, oldest first, with only the late posts.
 */
export function weekGroups(slots: SocialSlot[], tz: string, filter: Filter, day: DayKey, now: number, lateOnly = false): DayGroup[] {
  const shown = slots
    .filter((slot) => matches(slot, filter) && (!lateOnly || isLate(slot, now)))
    .sort((a, b) => Date.parse(a.due) - Date.parse(b.due));
  const byDay = new Map<DayKey, SocialSlot[]>();
  for (const slot of shown) {
    const key = dayKeyOf(Date.parse(slot.due), tz);
    byDay.set(key, [...(byDay.get(key) ?? []), slot]);
  }
  const days = lateOnly ? [...byDay.keys()].sort() : weekKeys(day);
  const today = dayKeyOf(now, tz);
  return days.map((key) => {
    const rows = byDay.get(key) ?? [];
    const live = rows.filter((slot) => slot.state !== "skipped");
    return {
      day: key,
      live,
      skipped: rows.filter((slot) => slot.state === "skipped"),
      late: live.filter((slot) => isLate(slot, now)).length,
      today: key === today,
    };
  });
}

/** "Video", "Short", "Livestream", "Community", "Tool", "Expert": the row's kind word. */
export function kindWord(slot: SocialSlot): string {
  if (slot.platform === "yt_community") return "Community";
  if (slot.kind === "tool") return "Tool";
  if (slot.kind === "expert") return "Expert";
  if (slot.kind === "own") return "Post";
  if (slot.kind === "short") return "Short";
  if (slot.kind === "live") return "Livestream";
  return "Video";
}

const kindClass = (slot: SocialSlot) =>
  slot.platform === "yt_community" ? "k-community" : slot.kind === "tool" ? "k-tool" : slot.kind === "expert" ? "k-expert" : "k-linkedin";

function kindIcon(slot: SocialSlot): SVGElement {
  if (slot.platform === "yt_community") return youtubeIcon(16);
  if (slot.kind === "tool") return toolIcon(16);
  if (slot.kind === "expert") return pencilIcon();
  return linkedinIcon(16);
}

/** The page a post goes on: "HC" for an upload's post, empty for a tool or expert post. */
const pageOf = (slot: SocialSlot): string =>
  slot.channel && slot.kind !== "tool" && slot.kind !== "expert" ? (CHANNEL_NAMES[slot.channel] ?? slot.channel.toUpperCase()) : "";

/** "late · Video · HC", "6:00 AM · Short · HC", "Posted · Tool", "9:00 AM · Own post · AE page · Drafting…". */
export function rowMeta(slot: SocialSlot, now: number, tz: string): string {
  const when =
    slot.state === "posted" ? "Posted" : slot.state === "skipped" ? "Skipped" : isLate(slot, now) ? "late" : zonedParts(Date.parse(slot.due), tz).time;
  // Draft it for me: the box has the post queued or is drafting it (the 20 s refresh redraws it).
  const req = slot.draft_request?.state;
  const drafting = slot.state === "planned" && (req === "queued" || req === "claimed") ? "Drafting\u2026" : "";
  return [when, kindWord(slot), pageOf(slot), drafting].filter(Boolean).join(" · ");
}

/** "Tue Dec 1, 6:00 AM" on the rules' clock. */
export function longWhen(ms: number, tz: string): string {
  const at = zonedParts(ms, tz);
  return at.day ? `${at.weekday} ${at.date}, ${at.time}` : "";
}

export interface PostFile {
  kind: "picture" | "thumb" | "video";
  name: string;
  /** What it is: "JPG · 1280 × 720" once the picture has loaded; the file name for the video. */
  detail: string;
  /** The video's SharePoint link (opens in a new tab); absent for the picture. */
  url?: string;
  /** The full episode's file, not the Short's (2026-12-04). */
  full?: boolean;
  /** Which thumbnail a "thumb" row is (2026-12-29). */
  thumb?: SocialThumb;
}

/**
 * The files that exist for this post: its picture (the thumbnail, the tool image or the made
 * picture chosen), the thumbnails of its Short and its full video, a LinkedIn Short's archived MP4
 * and the full episode's file. A post that shares a thumbnail has it once, as that thumbnail's row.
 * A Short not archived yet has no video row, and no full episode row until that link arrives.
 * *gone* leaves out a thumbnail the server turned out not to have.
 */
export function postFiles(slot: SocialSlotDetail, gone: (thumb: SocialThumb) => boolean = () => false): PostFile[] {
  const files: PostFile[] = [];
  const thumbs = (slot.thumbnails ?? []).filter((thumb) => !gone(thumb));
  // "c0" is the post's own picture among the ones to pick from.
  const shared = thumbs.some(({ key }) => slot.visual?.key === key || slot.visual?.key === `c0:${key}`);
  if (slot.visual && !shared) {
    const made = slot.visual.kind === "made" ? slot.visuals?.find((v) => v.id === slot.visual_choice) : undefined;
    const name = slot.visual.kind === "thumbnail" ? "Thumbnail" : slot.visual.kind === "tool" ? "Tool image" : (made?.label ?? "Picture");
    files.push({ kind: "picture", name, detail: "Picture" });
  }
  for (const thumb of thumbs) files.push({ kind: "thumb", name: thumb.name, detail: "Picture", thumb });
  const video = slot.collab_steps?.video;
  if (video?.url) files.push({ kind: "video", name: "Short for LinkedIn", detail: `${video.name ?? "LinkedIn video file"} · SharePoint`, url: video.url });
  // The full episode's file (2026-12-04): only once the box has sent its link.
  const full = slot.collab_steps?.full_file;
  if (full?.url) files.push({ kind: "video", name: "Full episode", detail: `${full.name ?? "Full episode file"} · SharePoint`, url: full.url, full: true });
  return files;
}

/** "JPG · 1280 × 720": a loaded picture's type and size. */
export function pictureDetail(type: string, width: number, height: number): string {
  const kind = (type.split("/")[1] ?? "").replace("jpeg", "jpg").toUpperCase() || "Picture";
  return width && height ? `${kind} · ${width.toLocaleString("en-US")} × ${height.toLocaleString("en-US")}` : kind;
}

// ── drawing ──

export interface ListOptions {
  context: ExtensionContext;
  slots: SocialSlot[];
  tz: string;
  filter: Filter;
  day: DayKey;
  now: number;
  lateOnly: boolean;
  /** The open post, ringed. */
  openSlot: string | null;
  /** Days whose skipped posts are unfolded. */
  unfolded: Set<DayKey>;
  onOpen: (slot: SocialSlot) => void;
  onFold: (day: DayKey) => void;
  /** The composer's post while New post is open (2026-12-04): a dashed row on its day. */
  draft?: { due: number; meta: string } | null;
  /** A click on the dashed row: back to the composer. */
  onDraft?: () => void;
}

/** The dashed "New post (not saved)" row. */
function draftRow(draft: { due: number; meta: string }, options: ListOptions): HTMLElement {
  const row = el(
    "button",
    { type: "button", class: "sv-lrow sv-lrow-new is-open", "data-new": "1", title: "The post you are writing; Add to plan saves it" },
    el("span", { class: "sv-lrow-pic", "aria-hidden": "true" }, plusIcon(16)),
    el(
      "span",
      { class: "sv-lrow-b" },
      el("span", { class: "sv-lrow-t" }, "New post (not saved)"),
      el("span", { class: "sv-lrow-m" }, [zonedParts(draft.due, options.tz).time, draft.meta].filter(Boolean).join(" · ")),
    ),
  );
  row.addEventListener("click", () => options.onDraft?.());
  return row;
}

/** A row's 64 x 36 picture: the slot's picture or its made pick's tile, else a kind icon. */
function rowPicture(context: ExtensionContext, slot: SocialSlot): HTMLElement {
  const holder = el("span", { class: "sv-lrow-pic", "aria-hidden": "true" }, kindIcon(slot));
  if (!slot.visual) return holder;
  const made = slot.visual.kind === "made" ? slot.visuals?.find((v) => v.id === slot.visual_choice) : undefined;
  const loading = made ? loadPreview(context, slot.id, made) : loadVisual(context, slot);
  void loading.then((blob) => {
    const url = blob ? visualUrl(blob) : null;
    if (url && holder.isConnected !== false) holder.replaceChildren(el("img", { src: url, alt: "" }));
  });
  return holder;
}

function listRow(slot: SocialSlot, options: ListOptions): HTMLElement {
  const late = isLate(slot, options.now);
  const row = el(
    "button",
    {
      type: "button",
      class: `sv-lrow ${kindClass(slot)} st-${slot.state}${late ? " is-late" : ""}${options.openSlot === slot.id ? " is-open" : ""}`,
      "data-slot": slot.id,
      title: slotTitle(slot),
    },
    rowPicture(options.context, slot),
    el(
      "span",
      { class: "sv-lrow-b" },
      el("span", { class: "sv-lrow-t" }, slot.title ?? slot.tool ?? slot.topic ?? slot.draft_request?.topic ?? slotTitle(slot)),
      el("span", { class: "sv-lrow-m" }, late ? el("span", { class: "sv-red" }, "late") : null, late ? ` · ${rowMeta(slot, options.now, options.tz).replace(/^late · /, "")}` : rowMeta(slot, options.now, options.tz)),
    ),
  );
  row.addEventListener("click", () => options.onOpen(slot));
  return row;
}

/** The 7-day strip: a box per day with a dot per live post (red when late); a click jumps to that day. */
function dayStrip(groups: DayGroup[], options: ListOptions, jump: (day: DayKey) => void): HTMLElement {
  const openDay = options.openSlot ? options.slots.find((s) => s.id === options.openSlot) : undefined;
  const selected = openDay ? dayKeyOf(Date.parse(openDay.due), options.tz) : null;
  return el(
    "div",
    { class: "sv-strip", role: "group", "aria-label": "Jump to a day" },
    ...groups.map((group) => {
      const label = dayLabel(group.day);
      const b = el(
        "button",
        {
          type: "button",
          class: `sv-strip-day${group.today ? " is-today" : ""}${group.day === selected ? " is-sel" : ""}`,
          title: `${label}: ${group.live.length} ${group.live.length === 1 ? "post" : "posts"}${group.late ? `, ${group.late} late` : ""}`,
          "aria-label": `${label}, ${group.live.length} ${group.live.length === 1 ? "post" : "posts"}${group.late ? `, ${group.late} late` : ""}`,
          "data-day": group.day,
        },
        el("span", { class: "sv-strip-n" }, el("b", {}, label.slice(0, 1)), ` ${Number(group.day.slice(8, 10))}`),
        el(
          "span",
          { class: "sv-strip-dots" },
          ...(group.live.length
            ? group.live.map((slot) => el("i", { class: isLate(slot, options.now) ? "is-late" : slot.state === "posted" ? "is-done" : "" }))
            : ["–"]),
        ),
      );
      b.addEventListener("click", () => jump(group.day));
      return b;
    }),
  );
}

/**
 * Scroll the list to a day's header, clear of the sticky strip: the header's scroll margin is
 * the strip's height now (the CSS default covers a list not laid out yet).
 */
export function scrollToDay(list: HTMLElement, day: DayKey, smooth: boolean): void {
  const header = list.querySelector<HTMLElement>(`.sv-dh[data-day="${day}"]`);
  if (!header) return;
  const strip = list.querySelector<HTMLElement>(".sv-strip");
  if (strip?.offsetHeight) header.style.scrollMarginTop = `${strip.offsetHeight + 4}px`;
  header.scrollIntoView?.({ block: "start", behavior: smooth ? "smooth" : "auto" });
}

/** The left pane: the pinned strip (a week only), then a header and rows per day. */
export function drawList(options: ListOptions): HTMLElement {
  const groups = weekGroups(options.slots, options.tz, options.filter, options.day, options.now, options.lateOnly);
  const root = el("div", { class: "sv-list", "aria-label": options.lateOnly ? "Late posts" : "Posts this week" });
  const jump = (day: DayKey) => scrollToDay(root, day, true);
  if (!options.lateOnly) root.appendChild(dayStrip(groups, options, jump));
  if (options.lateOnly && !groups.length) root.appendChild(el("p", { class: "sv-empty" }, "Nothing late."));
  for (const group of groups) {
    root.appendChild(
      el(
        "div",
        { class: `sv-dh${group.today ? " is-today" : ""}`, "data-day": group.day },
        el("span", {}, `${dayLabel(group.day)}${group.today ? " · today" : ""}`),
        group.late ? el("span", { class: "sv-red" }, `· ${group.late} late`) : null,
      ),
    );
    const draft = options.draft && !options.lateOnly && dayKeyOf(options.draft.due, options.tz) === group.day ? options.draft : null;
    let drafted = false;
    for (const slot of group.live) {
      if (draft && !drafted && Date.parse(slot.due) > draft.due) {
        root.appendChild(draftRow(draft, options));
        drafted = true;
      }
      root.appendChild(listRow(slot, options));
    }
    if (draft && !drafted) root.appendChild(draftRow(draft, options));
    if (group.skipped.length) {
      const unfolded = options.unfolded.has(group.day);
      const fold = el(
        "button",
        { type: "button", class: "sv-fold", "data-day": group.day, "aria-expanded": unfolded ? "true" : "false" },
        `${group.skipped.length} skipped ${unfolded ? "‹" : "›"}`,
      );
      fold.addEventListener("click", () => options.onFold(group.day));
      root.appendChild(fold);
      if (unfolded) for (const slot of group.skipped) root.appendChild(listRow(slot, options));
    }
    if (!group.live.length && !group.skipped.length && !draft) root.appendChild(el("p", { class: "sv-empty" }, "Nothing planned"));
  }
  return root;
}
