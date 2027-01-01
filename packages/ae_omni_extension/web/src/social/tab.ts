// The Social tab (2026-12-21, the owner's vote for a left list beside one stage). This file is the wiring:
// shell.ts is the frame and its widths, rail.ts the left list, calendar.ts the Posts place, model.ts what
// they show. Before it (2026-12-19) the tab was a rail of action cards, a pulse line and a Tools menu.
//
// No read of its own for posts, streams, Shorts and comments: the cards keep reading and push their answers
// into socialSummary.ts, which this view follows. So the shared Needs you table and every card stay mounted
// here, hidden unless their place is open. The reads here are the Shorts review list
// (`GET /v1/ae/shorts-review`; off or missing, the list shows no reviews), the videos (`GET /v1/ae/videos`;
// off or missing, the tab has no Videos place, no YouTube details on a stream and no channel report) and their checks (`GET /v1/ae/videos/checks`; missing, the Videos
// place shows the blog posts alone).

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { describeError } from "../api";
import { CARD_SETTINGS_EVENT, type CardId } from "../board";
import { sourceRead } from "../attentionStore";
import { REVEAL_CARD_EVENT } from "../cardNav";
import { cardGone, cardHidden } from "../cardState";
import { el } from "../dom";
import { chevronRightIcon } from "../icons";
import { filterStreams, onStreamSelect, onStreamSkip, selectedStream, selectStream, setStreamAbove, showStreamList } from "../livestreams/card";
import { isOff as streamsOff, shortDate } from "../livestreams/model";
import { filterShorts, selectEpisode } from "../shorts/card";
import { isOff as shortsOff, type ShortsAnswer } from "../shorts/model";
import { openShortsReview } from "../shortsReview/nav";
import { maybeDone, RequestTimeout } from "../requestTimeout";
import { getSummary, onSummary } from "../socialSummary";
import { shortLine } from "../socialWords";
import { closeStage, filterNewPost, leaveStage, showStage, type StageAt, stageAt, stageBusy, stageReady } from "../socialView";
import { refreshOne } from "../tiles";
import { createCalendar } from "./calendar";
import { deletedSince, deletedSoFar } from "./gone";
import { chipTitle, type Filter, type Place, type PlaceItem, railGroups, type ReviewRow, type Sources } from "./model";
import { nextLate, postNav } from "./postNav";
import { channelSwitch, drawRail } from "./rail";
import { createShell, PLACE_NAME, type Shell } from "./shell";
import { mountYourPosts } from "./yourPosts";
import { oneRead } from "../oneRead";
import type { VideosAdapter } from "../videos/adapter";
import { adminVideosAdapter } from "../videos/admin";
import { type ChecksList, needSaid } from "../videos/checks";
import { adminChecksAdapter, type ChecksAdapter } from "../videos/checksAdmin";
import { type DetailsAdapter, adminDetailsAdapter } from "../videos/detailsAdmin";
import { createDetailsBox } from "../videos/detailsBox";
import { createReport } from "../videos/report";
import { createJobs } from "../videos/checksJobs";
import { checkItemId } from "../videos/checksList";
import { ofChannel, type VideosList, withRow } from "../videos/model";
import { createVideosPlace } from "../videos/place";

export const REVIEW_POLL_MS = 60_000;
export const TOAST_MS = 8_000;

export interface SocialTabOptions {
  context: ExtensionContext | null;
  /** The Needs you table's slot (the shell moves the table in and out). */
  needs: HTMLElement;
  /** The tab's cards (Social, Livestream schedule, Shorts: Related video). */
  board: HTMLElement;
  /** Tests: the time. */
  now?: () => number;
  /** Tests: the Shorts review list read (default: the server's list route). */
  readReviews?: () => Promise<ReviewRow[] | null>;
  /** Tests: the videos (default: the server's own). */
  videos?: VideosAdapter;
  /** Tests: the video checks (default: the server's own). */
  checks?: ChecksAdapter;
  /** Tests: a stream's YouTube details and the channel report (default: the server's own). */
  details?: DetailsAdapter;
}

/** The places whose stage is one of the tab's cards at full width. */
const PLACE_CARD: Partial<Record<Place, CardId>> = { streams: "livestreams", shorts: "shorts_related" };
const CARD_NAME: Partial<Record<Place, string>> = { streams: "Livestream schedule", shorts: "Shorts: Related video" };
/** The read behind each heading, for Retry (the Social card reads the comments too). */
const PLACE_READ: Partial<Record<Place, string>> = { posts: "social", comments: "social", streams: "livestreams", shorts: "shorts" };

/** The list read: an off card, or a server from before the route (404), is no list at all. */
export async function fetchReviewRows(context: ExtensionContext): Promise<ReviewRow[] | null> {
  const response = await context.server.request({ method: "GET", path: "/v1/ae/shorts-review" });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`the Shorts review list answered ${response.status}`);
  const body = response.body as { off?: boolean; streams?: ReviewRow[] } | null;
  if (!body || body.off || !Array.isArray(body.streams)) return null;
  return body.streams;
}

/** The pages that posts were opened from in "Your posts", for the way back: each post opened there adds one. They
 *  outlive a tab that the Admin Center draws again, as the open post does (socialView.ts). */
interface Page {
  at: StageAt | null;
  openItem: string | null;
  here: ReturnType<Shell["here"]>;
}
let pages: Page[] = [];
/** The post a page showed, if it was one. */
const postOf = (page: Page | undefined): string | null => (page?.at?.at === "post" ? page.at.slotId : null);

export function mountSocialTab(host: HTMLElement, options: SocialTabOptions): () => void {
  const now = options.now ?? (() => Date.now());
  let reviews: ReviewRow[] | null = null;
  let videos: VideosList | null = null;
  /** The posts that wait, as Needs you counts them: a change of them reads that list again, so its row never lags. */
  const waits = (list: VideosList): string => list.videos.filter((row) => row.waiting).map((row) => row.slug).sort().join();
  const setVideos = (next: VideosList | null): void => {
    if (videos && next && waits(videos) !== waits(next)) sourceRead();
    videos = next;
  };
  let videosFailed = false;
  /** The last read said the card is off: there is no Videos place. */
  let videosOff = false;
  /** Counts the reads, so an older answer never lands over a newer one. */
  let videosAsked = 0;
  /** The slug of the blog post that is open in the Videos place. */
  let openVideo: string | null = null;
  /** The video checks: undefined until the first answer, null when the server has none. */
  let checks: ChecksList | null | undefined;
  /** The last read of them failed. */
  let checksFailed = false;
  /** The open video (its YouTube id and title); its blog post opens over it. */
  let openCheck: { video: string; title: string } | null = null;
  /** The Details button that led to the jobs in Settings. */
  let jobsFrom: string | null = null;
  let filter: Filter = "all";
  /** The last action note of the Social card, so each one is shown once as a toast. */
  let lastNote: unknown = getSummary().social.note ?? null;
  let stopped = false;

  host.classList.add("st-wrap");
  const shell = createShell(host, {
    changed: () => draw(),
    goBack: (to) =>
      leave(() => {
        if (to === "page" && shell.place() === "settings" && jobsFrom) return backFromJobs();
        if (to === "page") return shell.place() === "videos" && !shell.sub() ? closeVideo() : backToPage();
        if (to === "calendar") return toCalendar();
        openItem = openVideo = openCheck = null;
        showStage(null);
        shell.back();
      }),
    openPost: (slotId) => leave(() => goToPost(slotId, true)),
  });
  const gone = el("div", {});
  /** The channel switch over the Shorts where the list, which holds it, is not on screen. */
  const cardsSwitch = el("div", { class: "st-cal-ch st-cards-ch", hidden: true });
  const cards = el("div", { class: "st-cards", hidden: true }, cardsSwitch, gone, options.needs, options.board);
  options.needs.classList.add("st-off");
  shell.stage.append(cards);
  const yours = mountYourPosts(shell.corner, { context: options.context, open: openYours, refresh: () => refreshOne("social") });
  const calendar = createCalendar(shell.body("posts"), {
    open: (item, opener) => openPlace(item.ref.type === "stream" ? "streams" : item.ref.type === "episode" ? "shorts" : "posts", item.ref, opener),
    fillGap: (gap, opener) => openPlace("new", undefined, opener, gap.channel),
    setFilter,
  });
  const videosAdapter = options.videos ?? (options.context ? adminVideosAdapter(options.context) : null);
  const checksAdapter = options.checks ?? (options.context ? adminChecksAdapter(options.context) : null);
  const videosPlace = videosAdapter
    ? createVideosPlace(shell.body("videos"), {
        adapter: videosAdapter,
        now,
        open: (row, opener) => openPlace("videos", { type: "video", slug: row.slug }, opener),
        onRow: (row) => {
          if (stopped || !videos) return;
          videosAsked++; // a read that started before this answer would put the old row back
          setVideos(withRow(videos, row));
          draw();
          checksRead?.renew();
          videosPlace?.renew();
        },
        checks: checksAdapter && {
          adapter: checksAdapter,
          open: (row, opener) => openPlace("videos", { type: "check", video: row.video, title: row.title }, opener),
          openPost: (slug, opener) => openPlace("videos", { type: "video", slug, from: openCheck?.video }, opener),
          openJobs: (opener) => {
            openPlace("settings", undefined, opener);
            if (shell.place() !== "settings") return; // a new post is still being saved
            jobsFrom = opener.dataset.open ?? null;
            shell.show("settings", { quiet: true, backTo: PLACE_NAME.videos });
            jobs?.focus();
          },
          again: () => checksRead?.poll(),
          onChange: () => checksRead?.renew(),
        },
      })
    : null;
  const jobs = videosAdapter && checksAdapter ? createJobs(checksAdapter, now) : null;
  if (jobs) shell.stage.append(jobs.root);
  const detailsAdapter = options.details ?? (options.context ? adminDetailsAdapter(options.context) : null);
  const aboveStream = (): void => setStreamAbove(details && videos ? details.of : null);
  const details = videosAdapter && detailsAdapter ? createDetailsBox({ adapter: detailsAdapter, now, changed: aboveStream }) : null;
  const report = videosAdapter && detailsAdapter ? createReport(detailsAdapter, (url) => void Promise.resolve(options.context?.navigation.openExternal(url)).catch(() => toast(`Could not open the link from here. Copy it: ${url}`))) : null;
  // Above the scorecard, which is the view's.
  if (report) shell.view.before(report.root);
  /** The videos card was on at the last draw: the box and the report belong to it. */
  let withDetails = false;
  const checksRead = videosAdapter && checksAdapter
    ? oneRead(
        checksAdapter.list,
        (next) => {
          checks = next;
          checksFailed = false;
          // No checks any more: the open video has nothing to show.
          if (!next && openCheck && shell.place() === "videos" && !shell.sub()) return closeVideo(true);
          draw();
        },
        () => {
          checks ??= null; // the blog posts alone, until a read works
          checksFailed = true;
          draw();
        },
      )
    : null;
  const toastNode = el("div", { class: "st-toast", role: "status", "aria-live": "polite", hidden: true });
  host.replaceChildren(shell.root, toastNode);

  const sources = (): Sources => {
    const s = getSummary();
    return { view: s.social.view, streams: s.streams.answer, shorts: s.shorts.answer, reviews };
  };

  // ── toast ────────────────────────────────────────────────────────────────
  let toastTimer: ReturnType<typeof setTimeout> | null = null;
  /** True while the toast offers Undo; a note that can wait (the Social card's) never replaces it. */
  let undoShowing = false;
  let queued: string | null = null;
  const drain = (): void => {
    if (!queued || !toastNode.hidden) return;
    const text = queued;
    queued = null;
    toast(text);
  };
  const toast = (text: string, undo?: () => void, wait = false): void => {
    if (wait && undoShowing && !toastNode.hidden) {
      queued = text;
      return;
    }
    if (toastTimer) clearTimeout(toastTimer);
    const children: Node[] = [el("span", { class: "st-toast-t" }, text)];
    if (undo) {
      const b = el("button", { type: "button", class: "st-toast-undo" }, "Undo");
      b.addEventListener("click", () => {
        toastNode.hidden = true;
        undoShowing = false;
        // The Undo's own result toast normally follows and drains the queue when it hides; this covers an
        // Undo that never saves (another save on that stream still running).
        if (toastTimer) clearTimeout(toastTimer);
        toastTimer = setTimeout(drain, TOAST_MS);
        undo();
      });
      children.push(b);
    }
    toastNode.replaceChildren(...children);
    toastNode.hidden = false;
    undoShowing = !!undo;
    toastTimer = setTimeout(() => {
      toastNode.hidden = true;
      undoShowing = false;
      drain();
    }, TOAST_MS);
  };

  // ── focus ────────────────────────────────────────────────────────────────
  // An item can show in the list and on the calendar with the same id, so a spot is the id and its side.
  interface Spot {
    id: string;
    inRail: boolean;
  }
  const spotOf = (node: Element | null | undefined): Spot | null => {
    const at = node?.closest?.<HTMLElement>("[data-open]");
    return at && host.contains(at) ? { id: at.dataset.open ?? "", inRail: shell.rail.contains(at) } : null;
  };
  /** *show*: scroll to it too, on the way back to a long list. */
  const focusSpot = (spot: Spot | null, show = false): void => {
    if (!spot) return;
    const query = `[data-open="${CSS.escape(spot.id)}"]`;
    // The channel switch is over the calendar and over the Shorts: the one on screen.
    const inStage = () => [...shell.stage.querySelectorAll<HTMLElement>(query)].find((node) => !node.closest("[hidden]"));
    const target = (spot.inRail ? shell.rail.querySelector<HTMLElement>(query) : inStage()) ?? host.querySelector<HTMLElement>(query);
    if (!target) return;
    calendar.reveal(target);
    target.focus({ preventScroll: true });
    if (show) target.scrollIntoView?.({ block: "nearest" });
  };

  // ── opening things ───────────────────────────────────────────────────────
  /** The open item, for its outline in the list and on the calendar. */
  let openItem: string | null = null;
  /** The post or New post in the stage, to open it again when the Social card went away and came back. */
  let openSub: StageAt | null = null;

  /** Today's Social view, drawn in the stage once the posts are read. False: it is not there yet. */
  function ensureView(): boolean {
    const mount = getSummary().social.mountStage;
    if (mount && (!stageReady() || !shell.view.hasChildNodes()))
      mount({
        into: shell.view,
        moved: (at) => {
          if (at?.at === "post") {
            openSub = at;
            openItem = `post:${at.slotId}`;
            shell.show("posts", { sub: "post", opener: openItem });
          } else toCalendar();
        },
        openPost: (slotId) => openPlace("posts", { type: "post", slotId }),
        pickTopic: (slotId) => openPlace("new", undefined, undefined, undefined, slotId),
        leadsTo: (slotId) => (nextLate(getSummary().social.view, filter, slotId, now()) ? "late" : "calendar"),
        deleted: (_slotId, words, out) => {
          // Back to where it was opened from, but never onto another post: that looks as if nothing was deleted.
          pages = pages.filter((page) => !postOf(page));
          openSub = null;
          if (out) out();
          else shell.goBack();
          toast(words);
          draw();
        },
        posted: (slotId, undo) => {
          // Another post takes its place with the same button in the same spot: the toast names the one it is about.
          const slot = getSummary().social.view?.slots.find((s) => s.id === slotId);
          const to = nextLate(getSummary().social.view, filter, slotId, now());
          leave(() => (to ? goToPost(to) : toCalendar()));
          toast(slot ? `Marked posted: ${shortLine(chipTitle(slot), 40)}` : "Marked posted.", () => void undo().then(() => {
            if (stopped) return;
            leave(() => goToPost(slotId));
            toast("The post is back in the plan.");
          }, (error: unknown) => toast(error instanceof RequestTimeout ? maybeDone("reopen the post") : `Could not reopen the post: ${describeError(error)}. It is still marked posted.`)));
        },
      });
    return stageReady() && shell.view.hasChildNodes();
  }

  /** Every way out of an open post or New post: a post's text is saved first, New post is put away as it is, and a
   *  save of a new post is waited for. */
  function leave(go: () => void): void {
    if (stageBusy()) toast("The new post is still being saved. Try again in a moment.");
    else leaveStage(go);
  }

  /** Another post in the stage: an arrow beside the title keeps the focus, Posted gives it to the title. */
  function goToPost(slotId: string, quiet = false): void {
    if (!ensureView()) return toast("The posts are not read yet. Try again in a moment.");
    openItem = `post:${slotId}`;
    openSub = { at: "post", slotId };
    shell.show("posts", { sub: "post", opener: openItem, quiet, backTo: lastPage() });
    showStage(openSub);
    draw();
  }

  /** The name of the page that Back leads to, or undefined where it goes its usual way. */
  function lastPage(): string | undefined {
    const here = pages[pages.length - 1]?.here;
    if (!here) return undefined;
    const { sub } = here.options;
    return here.list ? "Social" : sub === "new" ? "New post" : sub ? "Post" : here.place === "posts" ? "Calendar" : PLACE_NAME[here.place];
  }

  /** A row of "Your posts": its post opens over the page that is open now, and Back leads there again. */
  function openYours(slotId: string): void {
    const at = stageAt();
    if (at?.at === "post" && at.slotId === slotId) return;
    const page = { at: at?.at === "new" ? openSub : at, openItem, here: shell.here() };
    const left = postOf(page);
    const before = deletedSoFar();
    leave(() => {
      if (!ensureView()) return toast("The posts are not read yet. Try again in a moment.");
      // Deleted while this waited: Back leads to the page before it, never to this very post.
      if (!left || !deletedSince(left, before)) pages.push(page);
      else if (postOf(pages[pages.length - 1]) === slotId) pages.pop();
      goToPost(slotId);
    });
  }

  function backToPage(): void {
    const page = pages.pop();
    if (!page) return toCalendar();
    // The Videos card was turned off meanwhile.
    const gone = page.here.place === "videos" && !page.here.options.sub && videosOff;
    if (gone) openVideo = openCheck = null;
    openItem = gone ? null : page.openItem;
    if (page.here.options.sub) openSub = page.at;
    if (gone) shell.show("posts", { quiet: true });
    else shell.show(page.here.place, { ...page.here.options, backTo: page.here.options.sub ? lastPage() : page.here.options.backTo, quiet: true });
    showStage(page.at);
    if (page.here.list) shell.back();
    draw();
    yours.focus();
  }

  /** From an open blog post or video back to the videos, with the focus on its row. A post that was opened from a
   *  video goes back to that video, unless *all*. */
  function closeVideo(all = false): void {
    if (openVideo && openCheck && !all) {
      openVideo = null;
      openItem = checkItemId(openCheck.video);
      shell.show("videos", { opener: openItem, title: openCheck.title, backTo: PLACE_NAME.videos });
      focusSpot({ id: "check-blog", inRail: false });
      return;
    }
    const from = openCheck ? checkItemId(openCheck.video) : openItem;
    openItem = openVideo = openCheck = null;
    shell.show("videos");
    if (from) focusSpot({ id: from, inRail: false }, true);
  }

  /** From the jobs in Settings back to the videos, with the focus on the Details button that led there. */
  function backFromJobs(): void {
    const from = jobsFrom;
    jobsFrom = null;
    showStage(null);
    shell.show("videos");
    if (from) focusSpot({ id: from, inRail: false });
  }

  function toCalendar(): void {
    pages = [];
    openVideo = openCheck = null;
    const from = openItem;
    openItem = null;
    showStage(null);
    shell.show("posts");
    if (from) focusSpot({ id: from, inRail: false });
  }

  /** The one way anything on this tab opens: a place, or one item in it, always in the stage. */
  function openPlace(place: Place | "new", item?: PlaceItem, opener?: HTMLElement, channel?: "ae" | "hc", pick?: string): void {
    if (item?.type === "review") {
      // The voted path: the stream's checklist hub, then one Short. It opens over the tab and closes nothing here.
      if (!openShortsReview(item.video, { at: "hub" })) toast("The Shorts review could not open here. Open the Admin Center's Social tab and try again.");
      return;
    }
    const spot = spotOf(opener);
    const from = { opener: spot?.id, fromList: spot?.inRail ?? true };
    const at = stageAt();
    // Pressing what is already open must not reload it over your edits.
    if ((item?.type === "post" && at?.at === "post" && at.slotId === item.slotId) || (place === "new" && at?.at === "new")) {
      shell.show("posts", { sub: item ? "post" : "new", ...from, backTo: shell.here().options.backTo });
      return;
    }
    leave(() => {
      pages = [];
      jobsFrom = null;
      openVideo = item?.type === "video" ? item.slug : null;
      openCheck = item?.type === "check" ? { video: item.video, title: item.title } : item?.type === "video" && item.from && item.from === openCheck?.video ? openCheck : null;
      openItem = item?.type === "check" ? checkItemId(item.video) : item?.type === "video" ? `video:${item.slug}` : opener?.dataset.open && item ? opener.dataset.open : item?.type === "post" ? `post:${item.slotId}` : null;
      if (place === "new" || item?.type === "post") {
        if (!ensureView()) return toast("The posts are not read yet. Try again in a moment.");
        openSub = item?.type === "post" ? { at: "post", slotId: item.slotId } : { at: "new", channel: channel ?? (filter === "all" ? undefined : filter), filter };
        shell.show("posts", { sub: item ? "post" : "new", ...from });
        // Picked once: the same New post, opened again later, goes on with what it is for by then.
        showStage(openSub.at === "new" ? { ...openSub, pick } : openSub);
        draw();
        return;
      }
      const viewPlace = place === "comments" || place === "stats" || place === "settings";
      if (viewPlace) ensureView();
      // From the list, one pane at a time, the way back is the list; else the rows.
      shell.show(
        place,
        openVideo ? { ...from, title: "Blog post", backTo: openCheck ? "Video" : shell.onePane() && from.fromList ? undefined : PLACE_NAME.videos } : openCheck ? { ...from, title: openCheck.title, backTo: PLACE_NAME.videos } : from,
      );
      showStage(place === "comments" ? { at: "comments", id: item?.type === "comment" ? item.id : undefined } : place === "stats" ? { at: "score" } : place === "settings" ? { at: "settings" } : null);
      if (item?.type === "stream") selectStream(item.key);
      else if (place === "streams") showStreamList();
      if (item?.type === "episode") selectEpisode(item.id);
      draw();
    });
  }

  function filterCards(next: Filter): void {
    filterStreams(next);
    filterShorts(next);
  }

  /** The channel switch, in the list and over the calendar: one state for the whole tab. */
  function setFilter(next: Filter): void {
    if (next === filter) return;
    // New post stays open: its cards follow the switch and the typed idea stays.
    if (shell.sub() === "new" && stageAt()?.at === "new") {
      filter = next;
      filterCards(next);
      openSub = { at: "new", filter };
      filterNewPost(next);
      return draw();
    }
    leave(() => {
      filter = next;
      filterCards(next);
      // The open post may not be of that channel: the calendar shows what is.
      if (shell.sub()) toCalendar();
      else if (openCheck && next !== "all" && videosPlace?.channelOf(openCheck.video) !== next) closeVideo(true);
      else if (openVideo && videos && !ofChannel(videos.videos, next).some((row) => row.slug === openVideo)) closeVideo();
      else draw();
    });
  }

  // ── drawing ──────────────────────────────────────────────────────────────
  /** The Social view's places before the posts are read, or with the Social card off: say so. */
  function drawMissing(): void {
    const place = shell.place();
    if (shell.view.hidden) return;
    // A post or New post sits over the calendar: that body is the calendar's own, so its notice takes the view's box.
    const sub = shell.sub();
    const body = sub ? shell.view : shell.body(place);
    if (stageReady()) return sub ? undefined : body.replaceChildren();
    if (!sub) shell.view.replaceChildren();
    // Read since the place was opened: show it now.
    if (getSummary().social.mountStage) {
      if (!sub) body.replaceChildren();
      ensureView();
      showStage(sub ? openSub : { at: place === "comments" ? "comments" : place === "stats" ? "score" : "settings" });
      return;
    }
    const failed = !!getSummary().social.error;
    const off = cardHidden("social") || cardGone("social");
    const text = failed ? "The posts could not be read, so this has nothing to show." : off ? "The Social card is off, so this has nothing to show." : "Reading the posts...";
    if (body.querySelector("p")?.firstChild?.textContent === text) return;
    const settings = el("button", { type: "button", class: "btn btn-quiet st-go" }, "Card settings", chevronRightIcon(14));
    settings.addEventListener("click", () => settings.dispatchEvent(new CustomEvent(CARD_SETTINGS_EVENT, { bubbles: true, detail: "social" })));
    body.replaceChildren(el("p", { class: "notice st-gone", role: "status" }, text, settings));
  }

  /** Streams and Shorts: the place's card at full width, or why it is not there. */
  function drawCards(): void {
    const place = shell.place();
    drawMissing();
    const id = PLACE_CARD[place];
    cards.hidden = !id;
    const switched = place === "shorts" && shell.onePane();
    cardsSwitch.hidden = !switched;
    cardsSwitch.replaceChildren(...(switched ? [channelSwitch(filter, setFilter)] : []));
    if (!id) return;
    for (const card of options.board.querySelectorAll<HTMLElement>("[data-card]")) card.classList.toggle("st-off", card.dataset.card !== id);
    const card = options.board.querySelector<HTMLElement>(`[data-card="${id}"]`);
    if (card && !card.hidden && !cardHidden(id) && !cardGone(id)) {
      gone.replaceChildren();
      return;
    }
    // Drawn once per reason, so a redraw never takes the focus off its button.
    const why = `The ${CARD_NAME[place]} card ${cardHidden(id) ? "is hidden for you" : "is turned off or not set up on this server"}. Show it again in Card settings.`;
    if (gone.querySelector("p")?.firstChild?.textContent === why) return;
    const settings = el("button", { type: "button", class: "btn btn-quiet st-go" }, "Card settings", chevronRightIcon(14));
    settings.addEventListener("click", () => settings.dispatchEvent(new CustomEvent(CARD_SETTINGS_EVENT, { bubbles: true, detail: id })));
    gone.replaceChildren(el("p", { class: "notice st-gone", role: "status" }, why, settings));
  }

  function calendarNote(): string | null {
    const s = getSummary();
    const allOff =
      !s.social.view &&
      !!s.social.error &&
      !!s.streams.answer &&
      streamsOff(s.streams.answer) &&
      !!s.shorts.answer &&
      shortsOff(s.shorts.answer as ShortsAnswer);
    if (allOff) return "Nothing to plan here yet: the Social, Livestreams and Shorts cards are off or not set up. Settings is at the bottom of the list.";
    if (!s.social.view && !s.streams.answer && !s.shorts.answer && !s.social.error && !s.streams.error && !s.shorts.error) return "Reading the posts, streams and Shorts...";
    return null;
  }

  function draw(): void {
    if (stopped) return;
    const spot = spotOf(document.activeElement);
    const s = getSummary();
    const from = sources();
    const t = now();
    const place = shell.place();
    const stream = place === "streams" ? selectedStream() : null;
    const openId = stream ? `stream:${stream}` : openItem;
    // The Social card's action notes belong where the action was taken: each shows once, as a toast.
    const note = s.social.note ?? null;
    if (note && note !== lastNote) toast(note.text, undefined, true);
    lastNote = note;
    const groups = railGroups(
      { ...from, comments: s.social.comments, videos, videosFailed, videosNeed: checks && videos ? needSaid(checks, filter, videos.videos, t) : null, errors: { social: s.social.error, streams: s.streams.error, shorts: s.shorts.error, comments: s.social.commentsError } },
      t,
      filter,
    );
    drawRail(
      shell.rail,
      {
        groups,
        filter,
        place,
        writing: shell.sub() === "new",
        openId,
        banner: s.social.banner?.() ?? null,
        ready: !!s.social.mountStage,
      },
      {
        newPost: (opener) => openPlace("new", undefined, opener),
        setFilter,
        openPlace,
        retry: (place) => {
          if (place !== "videos") return refreshOne(PLACE_READ[place] ?? "social");
          loadVideos();
          checksRead?.poll();
        },
      },
    );
    calendar.draw({
      sources: from,
      now: t,
      filter,
      agenda: shell.mode() === "phone",
      onePane: shell.onePane(),
      scoreFailed: !!s.social.error && !s.social.view,
      note: calendarNote(),
      openId,
      canPost: !!s.social.mountStage,
      heldRetry: groups.some((g) => g.held && g.place !== "comments" && g.place !== "videos")
        ? async () => {
            for (const g of groups) if (g.held && g.place !== "comments" && g.place !== "videos") refreshOne(PLACE_READ[g.place] ?? "social");
          }
        : null,
    });
    drawCards();
    if (withDetails !== !!videos) {
      withDetails = !!videos;
      aboveStream();
    }
    report?.show(place === "stats" && !shell.sub() && !!videos, filter, s.social.view?.channel_names?.hc);
    jobs?.show(place === "settings" && !shell.sub() && !!checks && !!videos);
    if (place === "videos")
      videosPlace?.draw({ list: videos, failed: videosFailed, filter, open: openVideo, switcher: shell.onePane() ? channelSwitch(filter, setFilter) : null, checks, checksFailed, check: openCheck?.video, channelIds: s.social.view?.channel_ids, hcName: s.social.view?.channel_names?.hc });
    yours.draw({ view: s.social.view, filter, composing: shell.sub() === "new" });
    const at = stageAt();
    if (shell.sub() === "post" && at?.at === "post") shell.setPost(postNav(s.social.view, filter, at.slotId, t));
    if (spot && !host.contains(document.activeElement)) focusSpot(spot);
  }

  // ── wiring ───────────────────────────────────────────────────────────────
  // A stream opened in the schedule itself: the list and the calendar mark it.
  onStreamSelect(() => {
    if (shell.place() === "streams") draw();
  });
  onStreamSkip((r) => {
    if (r.error) toast(`Could not put the stream back: ${r.error}. It is still skipped.`);
    else if (r.skipped) toast(`Stream ${shortDate(r.slot.date)} skipped.`, r.undo);
    else toast("Stream back on the schedule.");
  });
  // "Open card" elsewhere (Overview, Needs you) raises this on a card before it scrolls to it (cardNav.ts):
  // open the place that holds it. The Social card is not shown any more; the calendar stands in for it.
  const onReveal = (event: Event): void => {
    const id = (event as CustomEvent<string>).detail;
    leave(() => {
      pages = [];
      openItem = openVideo = openCheck = null;
      showStage(null);
      shell.show((Object.keys(PLACE_CARD) as Place[]).find((place) => PLACE_CARD[place] === id) ?? "posts", { quiet: true });
    });
  };
  options.board.addEventListener(REVEAL_CARD_EVENT, onReveal);
  const stopSummary = onSummary(draw);

  let reviewTimer: ReturnType<typeof setInterval> | null = null;
  const readReviews = options.readReviews ?? (options.context ? () => fetchReviewRows(options.context as ExtensionContext) : null);
  const loadReviews = (): void => {
    if (!readReviews) return;
    readReviews().then(
      (rows) => {
        if (stopped) return;
        reviews = rows;
        draw();
      },
      () => undefined, // the list simply shows no reviews; the Shorts review page reports its own errors
    );
  };
  loadReviews();
  function loadVideos(): void {
    if (!videosAdapter) return;
    const mine = ++videosAsked;
    videosAdapter.list().then(
      (list) => {
        if (stopped || mine !== videosAsked) return;
        setVideos(list);
        videosFailed = false;
        videosOff = !list;
        // The card went off, or the open post left the list: its place has nothing to show.
        if (shell.place() === "videos" && !shell.sub()) {
          if (!list && shell.here().list) {
            // One pane with the list in front: it stays there, and so does the focus, wherever it is.
            const spot = spotOf(document.activeElement);
            openVideo = openCheck = null;
            shell.show("posts", { quiet: true });
            shell.back(true);
            draw();
            if (spot && !host.contains(document.activeElement)) focusSpot(spot);
            // It was on the Videos heading itself, which is gone.
            if (spot && !host.contains(document.activeElement)) focusSpot({ id: "place:posts", inRail: true });
            return;
          }
          if (!list) return toCalendar();
          if (openVideo && !list.videos.some((row) => row.slug === openVideo)) return closeVideo();
        }
        draw();
      },
      () => {
        if (stopped || mine !== videosAsked) return;
        videosFailed = true;
        draw();
      },
    );
  }
  loadVideos();
  checksRead?.poll();
  // The Admin Center drew its tabs again with a part of the view open: it moves here, typed text and all.
  const was = stageAt();
  if (stageReady()) ensureView();
  if (!was || !stageReady()) pages = [];
  else {
    openItem = was.at === "post" ? `post:${was.slotId}` : null;
    openSub = was;
    // The new switch starts at Both; the cards kept the channel they were on.
    if (was.at === "new" && was.filter) filterCards((filter = was.filter));
    const sub = was.at === "post" || was.at === "new" ? was.at : undefined;
    shell.show(was.at === "comments" ? "comments" : was.at === "score" ? "stats" : was.at === "settings" ? "settings" : "posts", { sub, quiet: true, backTo: lastPage() });
  }
  if (readReviews || videosAdapter) reviewTimer = setInterval(() => {
    if (document.visibilityState !== "visible") return;
    loadReviews();
    loadVideos();
    checksRead?.poll();
    videosPlace?.poll();
    jobs?.poll();
    if (videos && shell.place() === "streams") details?.poll();
    report?.poll();
  }, REVIEW_POLL_MS);
  draw();

  return () => {
    stopped = true;
    stopSummary();
    shell.destroy();
    yours.destroy();
    videosPlace?.stop();
    checksRead?.stop();
    jobs?.stop();
    details?.stop();
    report?.stop();
    setStreamAbove(null);
    if (reviewTimer) clearInterval(reviewTimer);
    if (toastTimer) clearTimeout(toastTimer);
    onStreamSkip(null);
    onStreamSelect(null);
    filterCards("all"); // the next tab's switch starts at Both
    options.board.removeEventListener(REVEAL_CARD_EVENT, onReveal);
    // A rebuild of the tabs mounts the next Social tab in this same turn, and it takes the view over; with no next
    // one the view must not stay open where nobody sees it (its draft poll, and the pop-up that would aim at it).
    queueMicrotask(() => closeStage(shell.view));
  };
}
