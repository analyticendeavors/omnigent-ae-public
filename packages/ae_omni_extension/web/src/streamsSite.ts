// The streams site's page (2026-12-11, Social tab PR 5): the livestream schedule alone, for the co-host,
// at https://<streams host>/ae-streams/. Built by vite.streams.config.ts into ae_omni_extension/streams/
// and served by ae_omni_policies/streams_site.py, whose shell is an empty #streams-app and this script.
//
// The page holds no data until the API answers for a signed-in member. A plain header (the AE name, who
// is signed in, Sign out) replaces the Admin Center's chrome. Polling matches the Admin Center card: every
// 60 s and on focus; a scheduled read is skipped while the tab is hidden. Every guest or pipeline string
// reaches the page as a text node (dom.ts el).
//
// 2026-12-19: the Shorts review (shortsReview/) shares the page. Its hash routes keep the server's one shell
// path: `#shorts` is the list of AE streams with a review, `#shorts/<video>` opens one stream at the first
// Short that needs attention (the Admin Center's Copy link for Steve copies that address).
//
// 2026-12-31: a blog post that waits for approval has a line above the schedule (videos/strip.ts), and
// `#blog/<slug>` opens it with the Admin Center's own view (videos/post.ts). With the card off the page is as before.

import "./style.css";
import "./streams/streams.css";
import { el } from "./dom";
import type { LivestreamsAnswer } from "./livestreams/model";
import { createSchedule } from "./livestreams/view";
import { createReview } from "./shortsReview/view";
import { LOGOUT, streamsAdapter, type StreamsDeps } from "./streams/adapter";
import { streamsReviewAdapter } from "./streams/shortsAdapter";
import { streamsVideosAdapter } from "./streams/videosAdapter";
import { chevronLeftIcon } from "./icons";
import { peopleOf, type VideosList, withRow } from "./videos/model";
import { createPost } from "./videos/post";
import { createStrip } from "./videos/strip";
import "./videos/videos.css";
import { withTimeout } from "./requestTimeout";

export const POLL_MS = 60_000;

export interface StreamsPage {
  refresh(): Promise<void>;
  stop(): void;
}

/** Draw the page into *root* and keep it fresh. */
export function startStreamsPage(root: HTMLElement, deps: Omit<StreamsDeps, "onViewer"> = { fetch: (...args) => fetch(...args), go: (url) => window.location.assign(url) }): StreamsPage {
  const who = el("span", { class: "st-who" });
  const adapter = streamsAdapter({
    ...deps,
    onViewer: (login) => {
      who.textContent = login;
    },
  });
  let answer: LivestreamsAnswer | null = null;
  const view = createSchedule({
    adapter,
    onRetry: () => void refresh(),
    // A save changed a row: a refresh that fails must not show the list from before it.
    onList: (next) => {
      answer = next;
    },
  });
  const videos = streamsVideosAdapter(deps);
  const review = createReview({ adapter: streamsReviewAdapter(deps), parent: "Streams" });
  const toSchedule = el("a", { class: "btn btn-quiet st-nav", href: "#" }, "Schedule");
  const toShorts = el("a", { class: "btn btn-quiet st-nav", href: "#shorts" }, "Shorts review");
  const title = el("h1", { class: "st-title", tabindex: "-1" }, "Livestream schedule");
  const header = el(
    "header",
    { class: "st-head" },
    el("span", { class: "st-brand" }, "Analytic Endeavors"),
    title,
    el("nav", { class: "st-tabs", "aria-label": "Pages" }, toSchedule, toShorts),
    el("span", { class: "st-gap" }),
    who,
    el("a", { class: "btn btn-quiet st-out", href: LOGOUT }, "Sign out"),
  );
  const strip = createStrip(videos);
  const schedule = el("div", { class: "st-sched" }, strip.root, el("div", { class: "st-sub" }, view.sub), view.root);
  review.root.hidden = true;
  const blogNote = el("p", { class: "vp-nt", role: "status", hidden: true });
  const post = createPost({
    adapter: videos,
    onRow: (row) => {
      if (!posts) return;
      postsAsked++; // a read that started before this answer would put the old row back
      posts = withRow(posts, row);
      strip.draw(posts);
    },
  });
  const blog = el("div", { class: "ls vp vp-page", hidden: true }, el("a", { class: "btn btn-quiet st-back", href: "#" }, chevronLeftIcon(), "Schedule"), blogNote, post.root);
  root.replaceChildren(el("div", { class: "st-page" }, header, schedule, review.root, blog));

  let stopped = false;
  let posts: VideosList | null = null;
  let postsFailed = false;
  let postsRead = false;
  let postsAsked = 0;
  /** The post in the address (`#blog/<slug>`), or null. */
  let slug: string | null = null;
  const drawBlog = (): void => {
    strip.draw(posts);
    if (!slug) return;
    const row = posts?.videos.find((one) => one.slug === slug);
    post.root.hidden = !row;
    blogNote.hidden = !!row;
    blogNote.textContent = row ? "" : postsFailed ? "The blog posts could not be read. They are tried again every minute." : postsRead ? "This blog post does not wait for an answer any more." : "Reading the blog post...";
    if (row) post.show(row, peopleOf(posts!));
    else post.clear();
  };
  /** One read at a time; the adapter ends one that gets no answer (requestTimeout.ts). */
  let postsReading: Promise<void> | null = null;
  const readPosts = (): Promise<void> => {
    if (postsReading) return postsReading;
    const mine = ++postsAsked;
    postsReading = videos.list().then(
      (list) => {
        if (stopped || mine !== postsAsked) return;
        posts = list;
        postsRead = true;
        postsFailed = false;
        drawBlog();
      },
      () => {
        if (stopped || mine !== postsAsked) return;
        postsFailed = true; // the last list stays
        drawBlog();
      },
    ).finally(() => {
      postsReading = null;
    });
    return postsReading;
  };

  // `#shorts` and `#shorts/<video>` show the review, `#blog/<slug>` a blog post; anything else shows the schedule.
  const route = (): void => {
    const hash = typeof location !== "undefined" ? location.hash.replace(/^#/, "") : "";
    const shorts = hash === "shorts" || hash.startsWith("shorts/");
    const was = slug;
    slug = /^blog\/([a-z0-9][a-z0-9-]{0,119})$/.exec(hash)?.[1] ?? null;
    schedule.hidden = shorts || !!slug;
    blog.hidden = !slug;
    title.textContent = slug ? "Blog post" : "Livestream schedule";
    drawBlog();
    if (slug !== was) title.focus();
    if (!slug) post.clear();
    review.root.hidden = !shorts;
    for (const [tab, on] of [[toSchedule, !shorts && !slug], [toShorts, shorts]] as const) {
      if (on) tab.setAttribute("aria-current", "page");
      else tab.removeAttribute("aria-current");
    }
    if (!shorts) return;
    let video = "";
    try {
      video = decodeURIComponent(hash.slice("shorts/".length));
    } catch {
      video = ""; // a malformed escape such as #shorts/%E0 shows the list
    }
    if (hash.startsWith("shorts/") && /^[A-Za-z0-9_-]{6,20}$/.test(video)) void review.open(video, { deep: true });
    else void review.openList();
  };
  window.addEventListener("hashchange", route);
  route();

  let error: unknown = null;
  let reading: Promise<void> | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  const refresh = (): Promise<void> => {
    if (reading) return reading;
    void readPosts();
    // With a time limit: a read that never ends would stop every later one.
    reading = withTimeout(adapter.list())
      .then(
        (next) => {
          answer = next;
          error = null;
        },
        (failure: unknown) => {
          error = failure;
        },
      )
      .then(() => {
        if (stopped) return;
        view.setList(answer, error ? adapter.describe(error) : null);
        if (timer) clearTimeout(timer);
        timer = setTimeout(() => {
          if (document.visibilityState === "visible") void refresh();
        }, POLL_MS);
      })
      .finally(() => {
        reading = null;
      });
    return reading;
  };
  const onFocus = () => {
    if (document.visibilityState === "visible") void refresh();
  };
  window.addEventListener("focus", onFocus);
  document.addEventListener("visibilitychange", onFocus);
  view.setList(null, null);
  void refresh();
  return {
    refresh,
    stop: () => {
      stopped = true;
      view.stop();
      review.stop();
      post.stop();
      window.removeEventListener("hashchange", route);
      if (timer) clearTimeout(timer);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onFocus);
    },
  };
}

const mount = typeof document !== "undefined" ? document.getElementById("streams-app") : null;
if (mount) startStreamsPage(mount);
