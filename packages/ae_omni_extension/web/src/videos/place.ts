// The Videos place of the Social tab (2026-12-31, the owner's vote 1C): one row per video, and the open post over
// it. tab.ts reads the lists and says what is open; this file draws. Once the server has video checks, their list and
// the open video (checksList.ts, checksVideo.ts) stand in for the rows; until then the blog posts' own rows do.

import { type Child, el, replaceIfChanged } from "../dom";
import type { Filter } from "../social/model";
import { chan } from "../social/rail";
import type { VideosAdapter } from "./adapter";
import { type CheckRow, type ChecksList, needSaid } from "./checks";
import type { ChecksAdapter } from "./checksAdmin";
import { createChecksList } from "./checksList";
import { createCheckVideo } from "./checksVideo";
import { canOpen, dayOf, dayTime, ofChannel, peopleOf, rowWords, type VideoRow, type VideosList, videoItemId } from "./model";
import { createPost } from "./post";
import "./videos.css";

/** The key line, in the squares' order. Only the first is filled so far. */
const SQUARES = ["Blog post", "Chapters", "Captions", "First comment"];
const LATER = "Comes with a later step";

export interface PlaceState {
  list: VideosList | null;
  failed: boolean;
  filter: Filter;
  /** The open post, or null for the rows. */
  open: string | null;
  /** The channel switch, where the left list is not on screen. */
  switcher: HTMLElement | null;
  /** The video checks: undefined until they were asked once, null when there are none. */
  checks?: ChecksList | null;
  /** The last read of the checks failed; *checks* is what was read before. */
  checksFailed?: boolean;
  /** The open video, by its YouTube id; an open post stands over it. */
  check?: string | null;
  channelIds?: Partial<Record<string, string>>;
  /** The HC channel's full name, as the server says it. */
  hcName?: string;
}
export interface VideosPlace {
  draw(state: PlaceState): void;
  /** Time to read again what this place reads itself: the open video. */
  poll(): void;
  /** The channel of the open video, once a row or its own read said it. */
  channelOf(video: string): string | undefined;
  /** Something changed: the open video and the open fold are old by now. */
  renew(): void;
  stop(): void;
}
export interface PlaceOptions {
  adapter: VideosAdapter;
  now?: () => number;
  open(row: VideoRow, opener: HTMLElement): void;
  onRow(row: VideoRow): void;
  /** The video checks, where the page has them. */
  checks?: {
    adapter: ChecksAdapter;
    open(row: CheckRow, opener: HTMLElement): void;
    /** From an open video to its blog post. */
    openPost(slug: string, opener: HTMLElement): void;
    /** Read the checks again. */
    again(): void;
    openJobs(opener: HTMLElement): void;
    onChange(): void;
  } | null;
}

export function createVideosPlace(body: HTMLElement, { adapter, now = () => Date.now(), open, onRow, checks }: PlaceOptions): VideosPlace {
  const post = createPost({ adapter, now, onRow });
  const switchBox = el("div", { class: "st-cal-ch st-cards-ch" });
  const rows = el("div", { class: "vp-list" });
  const checked = el("div", { class: "vp-list vc" });
  const sub = el("span", {});
  const list = el(
    "div",
    {},
    switchBox,
    el("div", { class: "vp-mh" }, el("h2", { tabindex: "-1", "data-stage-title": "" }, "Videos"), sub),
    rows,
    checked,
  );
  const checkList = checks ? createChecksList(checked, { ...checks, now, postNode: rowNode }) : null;
  const checkVideo = checks ? createCheckVideo({
        ...checks,
        now,
        onChange: () => {
          checks.onChange();
          checkList?.renew();
        },
      }) : null;
  body.replaceChildren(el("div", { class: "ls vp" }, list, checkVideo?.root ?? "", post.root));
  post.root.hidden = true;
  if (checkVideo) checkVideo.root.hidden = true;

  function rowNode(row: VideoRow): HTMLElement {
    const words = rowWords(row, now());
    const cells: Child[] = [
      chan(row.channel === "ae" || row.channel === "hc" ? row.channel : null),
      el("b", {}, dayOf(row)),
      el("span", { class: "vp-n" }, row.title),
      el(
        "span",
        { class: "ls-steps", "aria-hidden": "true" },
        ...SQUARES.map((name, i) => el("i", { class: `ls-st${i === 0 && words.square ? ` is-${words.square}` : ""}`, title: i ? LATER : `${name}: ${words.word}` })),
      ),
      el("span", { class: `vp-w is-${words.tone}` }, words.word),
    ];
    if (!canOpen(row)) return el("div", { class: "vp-row" }, ...cells);
    const id = videoItemId(row.slug);
    const b = el("button", { type: "button", class: "vp-row", "data-open": id, "data-focus-key": id, title: row.title }, ...cells);
    b.addEventListener("click", () => open(row, b));
    return b;
  }

  return {
    draw: ({ list: from, failed, filter, open: slug, switcher, checks: found, checksFailed = false, check, channelIds = {}, hcName }) => {
      const row = slug ? from?.videos.find((one) => one.slug === slug) : undefined;
      const wasOpen = !post.root.hidden;
      const video = checkVideo && found && check ? check : null;
      list.hidden = !!row || !!video;
      post.root.hidden = !row;
      if (checkVideo) {
        checkVideo.root.hidden = !video || !!row;
        const all = found ? [...found.coming, ...found.recent] : [];
        // Under an open post it stays as it was read, for the way back.
        if (video) checkVideo.show(video, all.find((one) => one.video === video) ?? checkList?.older(video) ?? null, from?.videos ?? [], hcName);
        else checkVideo.clear();
      }
      if (row) {
        post.show(row, peopleOf(from!));
        return;
      }
      if (wasOpen) post.clear();
      if (video) return;
      switchBox.hidden = !switcher;
      if (switcher) replaceIfChanged(switchBox, [switcher]);
      checked.hidden = !(checkList && found);
      rows.hidden = !checked.hidden;
      sub.textContent = found && checkList ? needSaid(found, filter, from?.videos ?? [], now()).words : "One row per video";
      if (checkList && found) return checkList.draw({ list: found, failed: checksFailed, posts: from?.videos ?? [], filter, channelIds });
      if (checkList && found === undefined) {
        sub.textContent = "";
        return replaceIfChanged(rows, [el("p", { class: "vp-nt", role: "status" }, "Reading the videos...")]);
      }
      if (!from) {
        replaceIfChanged(rows, [el("p", { class: "vp-nt", role: "status" }, failed ? "The videos could not be read. Try again from the list." : "Reading the videos...")]);
        return;
      }
      const shown = ofChannel(from.videos, filter);
      const read = from.read_at ? Date.parse(from.read_at) : Number.NaN;
      replaceIfChanged(rows, [
        from.stale ? el("p", { class: "vp-old", role: "status" }, Number.isNaN(read) ? "This list may be old." : `This list may be old: the website was last read ${dayTime(read)}.`) : null,
        shown.length ? el("p", { class: "vp-key" }, el("span", {}, "Squares:"), ` ${SQUARES.join(", ")}`) : null,
        shown.length ? el("div", { class: "vp-rows" }, ...shown.map(rowNode)) : el("p", { class: "vp-nt" }, "No videos here."),
      ]);
    },
    poll: () => checkVideo?.poll(),
    channelOf: (video) => checkVideo?.channelOf(video),
    renew: () => {
      checkVideo?.renew();
      checkList?.renew();
    },
    stop: () => {
      post.stop();
      checkVideo?.stop();
      checkList?.stop();
      checks?.adapter.close?.();
      adapter.close?.();
    },
  };
}
