// The Videos place's list once the server has video checks (2026-12-31, the owner's votes 1B and 3D): what is wrong on
// top, only while something is; then what comes up, what went out in the last 30 days, and a closed fold with the older
// ones, which asks for its page when it is opened.

import { type Child, el, replaceIfChanged } from "../dom";
import { alertTriangleIcon, chevronDownIcon, chevronRightIcon, externalLinkIcon, videoCheckIcon } from "../icons";
import { oneRead } from "../oneRead";
import type { Filter } from "../social/model";
import { chan } from "../social/rail";
import {
  ageWords, checkRows, type CheckRow, type ChecksList, checkWords, comingWords, dayWords, heldUrl, type Job, jobUrl, jobWords, olderMissing, olderWords, recentWords, sentence, SQUARE_NAME, SQUARES, STATE_NAME, strayPosts,
} from "./checks";
import type { ChecksAdapter } from "./checksAdmin";
import type { VideoRow } from "./model";

export const checkItemId = (video: string): string => `check:${video}`;
export const jobItemId = (job: Job): string => `job:${job.id}`;

export interface ListState {
  list: ChecksList;
  /** The last read failed: *list* is what was read before. */
  failed: boolean;
  posts: VideoRow[];
  filter: Filter;
  /** The channels' ids, for the way to their held comments. */
  channelIds: Partial<Record<string, string>>;
}
export interface ListOptions {
  adapter: ChecksAdapter;
  now: () => number;
  open(row: CheckRow, opener: HTMLElement): void;
  /** Read the list again. */
  again(): void;
  /** Every job, in the tab's Settings. */
  openJobs(opener: HTMLElement): void;
  /** A waiting post's own line, as the list draws it without checks. */
  postNode(post: VideoRow): HTMLElement;
}
export interface ChecksListView {
  draw(state: ListState): void;
  /** A row of the fold, for the video it opens. */
  older(video: string): CheckRow | null;
  /** Something changed: an open fold reads its page again. */
  renew(): void;
  stop(): void;
}

/** *what*: which one it is, for a screen reader, where the same words stand more than once. */
export const outLink = (href: string, words: string, place: string, what: string, cls = "btn btn-quiet vc-b"): HTMLElement =>
  el("a", { class: cls, href, target: "_blank", rel: "noopener noreferrer", "data-place": place, "data-focus-key": href, "aria-label": `${words}: ${what}` }, externalLinkIcon(), words);

const SQUARE_CLASS = { ok: " is-ok", open: " is-due", later: "", none: " is-na", unknown: " is-unk" };

export function createChecksList(root: HTMLElement, { adapter, now, open, again, openJobs, postNode }: ListOptions): ChecksListView {
  let state: ListState | null = null;
  let foldOpen = false;
  let rows: CheckRow[] | null = null;
  /** Pages asked for, pages that are in, and pages there are. */
  let pages = 1;
  let inside = 1;
  let of = 1;
  let failed = false;
  let asked: Filter = "all";

  // All the open pages in one go, so they always fit each other.
  const reader = oneRead(
    async () => {
      const got: CheckRow[] = [];
      let last = 1;
      for (let page = 1; page <= Math.min(pages, last); page++) {
        const next = await adapter.older(page, asked);
        got.push(...next.videos);
        last = next.pages ?? 1;
      }
      return { got: [...new Map(got.map((row) => [row.video, row])).values()], last, asked: pages };
    },
    ({ got, last, asked: count }) => {
      const at = document.activeElement;
      const more = at instanceof HTMLElement && root.contains(at) && at.dataset.focusKey === "older-more";
      const had = rows ? checkRows(rows, asked).length : 0;
      rows = got;
      of = last;
      inside = count;
      failed = false;
      draw();
      // The last page is in and the button is gone: go on with the first new row.
      if (more && !root.querySelector('[data-focus-key="older-more"]')) root.querySelectorAll<HTMLElement>(".vc-older .vp-row")[had]?.focus({ preventScroll: true });
    },
    () => {
      failed = true;
      draw();
    },
  );

  function rowNode(row: CheckRow): HTMLElement {
    const words = checkWords(row, now());
    const id = checkItemId(row.video);
    const says = SQUARES.map((name) => `${SQUARE_NAME[name]} ${STATE_NAME[row.squares[name]] ?? STATE_NAME.unknown}`);
    const b = el(
      "button",
      { type: "button", class: "vp-row", "data-open": id, "data-focus-key": id, title: row.title },
      chan(row.channel),
      el("b", {}, dayWords(row.public_at)),
      el("span", { class: "vp-n" }, row.title),
      el("span", { class: "ls-steps", role: "img", "aria-label": says.join(", ") }, ...SQUARES.map((name, i) => el("i", { class: `ls-st${SQUARE_CLASS[row.squares[name]] ?? SQUARE_CLASS.unknown}`, title: says[i] }))),
      el("span", { class: `vp-w is-${words.tone}` }, words.word),
    );
    b.addEventListener("click", () => open(row, b));
    return b;
  }
  const group = (name: string, words: string, nodes: HTMLElement[]): Child[] =>
    nodes.length ? [el("div", { class: "vc-g" }, el("h3", {}, name), el("span", {}, words)), el("div", { class: "vp-rows" }, ...nodes)] : [];

  function alerts({ list, filter, channelIds }: ListState): Child[] {
    const jobs = (list.jobs ?? []).map((job) => {
      const run = jobUrl(job.url);
      const id = jobItemId(job);
      let details: HTMLElement;
      if (run) details = outLink(run, "Details", "the run", job.label);
      else {
        details = el("button", { type: "button", class: "btn btn-quiet vc-b", "data-open": id, "data-focus-key": id, "aria-label": `Details: ${job.label}` }, "Details", chevronRightIcon(15));
        details.addEventListener("click", () => openJobs(details));
      }
      return el("div", { class: "vc-al" }, alertTriangleIcon(), el("div", {}, el("b", {}, jobWords(job, now())), job.effect ? el("p", {}, sentence(job.effect)) : null), details);
    });
    const held = (["ae", "hc"] as const).map((id) => {
      const n = list.held?.[id];
      if (!n || (filter !== "all" && filter !== id)) return null;
      const url = heldUrl(channelIds[id]);
      return el(
        "div",
        { class: "vc-al is-held" },
        videoCheckIcon("comment"),
        el("div", {}, el("b", {}, chan(id), `YouTube holds ${n} ${n === 1 ? "comment" : "comments"}`), el("p", {}, "Let them through or remove them in Studio.")),
        url ? outLink(url, "Open Studio", "YouTube Studio", `held comments on ${id.toUpperCase()}`) : null,
      );
    });
    return [...jobs, ...held];
  }

  function fold({ list, filter }: ListState): Child[] {
    const missing = olderMissing(list, filter);
    if (!list.older || (!list.older.count && !missing)) return [];
    const toggle = el("button", { type: "button", class: "vc-fold", "aria-expanded": String(foldOpen), "data-focus-key": "older" }, foldOpen ? chevronDownIcon() : chevronRightIcon(), el("b", {}, "Older videos"), el("span", {}, olderWords(missing)));
    toggle.addEventListener("click", () => {
      foldOpen = !foldOpen;
      if (foldOpen) {
        pages = inside = 1;
        reader.renew();
      }
      draw();
    });
    if (!foldOpen) return [toggle];
    const shown = checkRows(rows ?? [], filter);
    const more = (words: string): HTMLElement => {
      const b = el("button", { type: "button", class: "btn btn-quiet vc-more", "data-focus-key": "older-more" }, words);
      b.addEventListener("click", () => {
        if (!failed && inside < pages) return; // on its way
        if (!failed) pages++;
        failed = false;
        reader.renew();
        draw();
      });
      return b;
    };
    return [
      toggle,
      failed ? el("p", { class: "vp-nt", role: "status" }, "The older videos could not be read.") : !rows ? el("p", { class: "vp-nt", role: "status" }, "Reading the older videos...") : shown.length ? null : el("p", { class: "vp-nt" }, "No older video here misses anything."),
      shown.length ? el("div", { class: "vp-rows vc-older" }, ...shown.map(rowNode)) : null,
      failed ? more("Try again") : rows && inside < pages ? more("Reading more...") : rows && pages < of ? more("Show more") : null,
    ];
  }

  /** How old the rows are, and the way to newer ones when the last read failed. */
  function ageNode(words: string, offer: boolean): HTMLElement {
    const line = el("p", { class: "vp-nt vc-age", role: "status" }, words);
    if (!offer) return line;
    const b = el("button", { type: "button", class: "vp-lnk", "data-focus-key": "again" }, "Try again");
    b.addEventListener("click", () => {
      b.textContent = "Reading"; // until the next draw, which each read brings
      again();
    });
    return el("div", { class: "vc-again" }, line, b);
  }

  function draw(): void {
    if (!state) return;
    const { list, posts, filter } = state;
    const coming = checkRows(list.coming, filter);
    const recent = checkRows(list.recent, filter);
    const stray = strayPosts(list, posts, filter);
    const all = [...coming, ...recent];
    const age = ageWords(list, filter, now(), state.failed);
    const unknown = all.some((row) => SQUARES.some((name) => row.squares[name] === "unknown"));
    replaceIfChanged(root, [
      ...alerts(state),
      age ? ageNode(age, state.failed) : null,
      all.length ? el("p", { class: "vp-key" }, el("span", {}, "Squares:"), ` ${SQUARES.map((name) => SQUARE_NAME[name]).join(", ")}${unknown ? ". Striped: not known, it could not be read" : ""}`) : null,
      ...group("Blog posts to approve", "of older videos", stray.map(postNode)),
      ...group("Coming up", comingWords(coming), coming.map(rowNode)),
      ...group("Out in the last 30 days", recentWords(recent), recent.map(rowNode)),
      all.length + stray.length ? null : el("p", { class: "vp-nt" }, "No videos here from the last 30 days, and none coming up."),
      ...fold(state),
    ]);
  }

  return {
    draw: (next) => {
      state = next;
      if (asked !== next.filter) {
        asked = next.filter;
        rows = null;
        pages = inside = 1;
        failed = false;
        if (foldOpen) reader.renew();
      }
      draw();
    },
    older: (video) => rows?.find((row) => row.video === video) ?? null,
    renew: () => {
      if (foldOpen) reader.renew();
    },
    stop: reader.stop,
  };
}
