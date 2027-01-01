// What opens in the Social tab's stage (2026-12-21): a post, New post, Comments, Stats and Settings with the
// real view, one stream and one episode with the real cards, and the guard on unsaved text. Invented data.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const copied = vi.hoisted(() => ({ copyText: vi.fn(async (_text: string) => true) }));
vi.mock("../src/lot", async (original) => ({ ...(await original<typeof import("../src/lot")>()), copyText: copied.copyText }));

import { deletedSoFar, noteDeleted, withoutDeleted } from "../src/social/gone";
import { AUTOSAVE_MS, resetSavers } from "../src/social/postSave";
import { isBusy, once } from "../src/social/postLock";
import { REQUEST_TIMEOUT_MS } from "../src/requestTimeout";
import type { SocialView } from "../src/api";
import { activateLivestreams, deactivateLivestreams } from "../src/livestreams/card";
import { activateShorts, deactivateShorts } from "../src/shorts/card";
import { mountSocialTab, REVIEW_POLL_MS, TOAST_MS } from "../src/social/tab";
import { resetComposerKept } from "../src/social/newPost";
import { deactivateSocial, oneRead } from "../src/social";
import { DRAFT_POLL_MS } from "../src/social/postText";
import { getSummary, resetSummary, setSummarySocial } from "../src/socialSummary";
import css from "../src/style.css?raw";
import { dismissBanner, onBannerChange } from "../src/socialPosted";
import type { VideosAdapter } from "../src/videos/adapter";
import type { VideosList } from "../src/videos/model";
import { closeSocialView, openSocialView, pushSocialComments, pushSocialView, resetParkedView, socialViewOpen, stageReady } from "../src/socialView";

const NOW = Date.parse("2026-12-23T18:00:00Z"); // a Wednesday, so yesterday is on the calendar too
const DAY = 86_400_000;
const post = (id: string, days: number, over = {}) => ({
  id, kind: "own", platform: "linkedin", channel: "ae", due: new Date(NOW + days * DAY).toISOString(), state: "planned", title: `Invented post ${id}`,
  has_draft: true, skippable: true, draft_preview: `Text of ${id}`, ...over,
});
const view = (): SocialView => ({
  slots: [post("p1", -1), post("p2", -2), post("h1", -1, { channel: "hc" }), post("v1", -4, { platform: "youtube", dbx: { live: true, state: "none" } })],
  uploads_meta: { ae: { read_at: null, ok: true, error: null }, hc: { read_at: null, ok: true, error: null } }, extras: {},
  rules: { cadence: { linkedin_per_week: 3, video_hour: 9, short_hour: 9, tool_hour: 9, short_gap_min_days: 1, short_gap_max_days: 3, short_target_days: 2 }, gap_days: 7, max_late_days: 2, tz: "America/Los_Angeles" },
  tools: [], late: { total: 4, ae: 3, hc: 1 },
  score: {
    on_time_pct: 40, first_week: false, on_pace: true, promoted: 1, promoted_of: 2, missed: 1, week_posted: 1, week_target: 3, streak: 0, weeks: [], rotation: [], pace: {}, overdue: 0,
    skipped: 0, unposted_total: 1, community_30d: { posted: 1, total: 2 }, unposted: [{ id: "p2", kind: "own", channel: "ae", title: "Went out alone", platform: "linkedin", due: new Date(NOW - 5 * DAY).toISOString() }], days: 30,
  },
  gaps: { ae: { next_upload_at: null, upload_gap: false, gap_from: "", gap_to: "" }, hc: { next_upload_at: null, upload_gap: false, gap_from: "", gap_to: "" } },
}) as unknown as SocialView;
const steps = ["guest", "content", "test", "event", "host", "promo", "wrapup"].map((id) => ({ id, label: id, status: "todo" }));
const stream = (key: string, guest: string) => ({ key, channel: key.slice(0, 2), date: key.slice(3), weekday: "Thu", start: "9:30 AM", days: 9, guest, title: "Pans", state: "booked", dim: false, steps, open: ["host"], next: "" });
const comment = (id: string) => ({
  id, channel: "ae", video: { id: "v", title: "A video" }, video_title: "A video", author: "Nobody", text: `Invented comment ${id}`, published_at: new Date(NOW - DAY).toISOString(),
  kind: "question", state: "open", quick: true, replies: ["Thanks"], reply: null, redrafting: false,
});

let host: HTMLElement;
let board: HTMLElement;
let stop: () => void;
let request: ReturnType<typeof vi.fn>;
let context: ExtensionContext;
let skips: Record<string, unknown> = {};
/** The card's read after a change; a test holds it open to do something meanwhile. */
let refresh: (fresh?: boolean) => Promise<void>;
const holdRefresh = (): (() => void) => {
  let done = (): void => undefined;
  const reading = new Promise<void>((resolve) => (done = resolve));
  refresh = () => reading;
  return () => done();
};
const q = (sel: string) => host.querySelector<HTMLElement>(sel);
const open = (id: string, side = ".st-rail") => q(`${side} [data-open="${id}"]`)!.click();
const button = (label: string) => [...host.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === label && !b.closest("[hidden]"));
const settle = async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0)); };
const title = () => q(".st-stage-t")!.textContent;
/** What the head calls the invented post p1 (its place among the late ones or its day). */
const P1 = expect.stringMatching(/late|Post|, /) as unknown as string;
const area = () => q(".st-view .sv-ed-text") as HTMLTextAreaElement;
const type = (text: string) => {
  // New post keeps its text box in a fold until "Write it myself".
  if (area().closest("[hidden]")) q(".st-np-write")!.click();
  area().value = text;
  area().dispatchEvent(new Event("input"));
};
/** Types, and lets the pause after it save the text. */
const typeAndSave = async (text: string) => {
  vi.useRealTimers();
  vi.useFakeTimers({ now: NOW, toFake: ["Date", "setTimeout", "clearTimeout"] });
  type(text);
  await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
  vi.useRealTimers();
  vi.useFakeTimers({ now: NOW, toFake: ["Date"] });
};
const calendarOpen = () => !q('.st-place[data-place="posts"]')!.hidden;

function mountTab(width = 0): void {
  host = document.createElement("div");
  if (width) Object.defineProperty(host, "clientWidth", { configurable: true, value: width });
  document.body.append(host);
  stop = mountSocialTab(host, { context: null, needs: document.createElement("div"), board, readReviews: async () => null });
}
const detail = (key: string) => ({
  ...stream(key, key.startsWith("ae") ? "Ada" : "Bo"), guest_email: null, youtube_url: null, host: null, fields: {}, equipment_test_date: null, event_found: true, streamyard_found: true,
  drafts: {}, content_request_template: null, equipment_test_template: null, content_deadline: null, email: { summary: null, last_reply_at: null, clipped: 0, messages: [] }, ...(skips[key] ? { state: "skipped" } : {}),
});
const streamAdapter = {
  list: vi.fn(async () => ({ read_at: null, stale: false, error: null, site_url: "https://streams.example.com/", slots: [stream("ae-2027-01-07", "Ada"), stream("hc-2027-01-08", "Bo")] })),
  slot: vi.fn(async (key: string) => detail(key)),
  set: vi.fn(async (key: string, _field: string, value: unknown) => {
    skips[key] = value;
    return detail(key);
  }),
  copy: vi.fn(async () => true), open: vi.fn(async () => undefined), describe: String,
};
const short = (id: string) => ({ id, title: `Short ${id}`, status: "ready" });
const tracker = { read_at: null, counts: { ready: 2 }, episodes: ["epAAAAAAAAA", "epBBBBBBBBB"].map((id) => ({ id, channel: "ae", title: `Episode ${id}`, publish_at: null, public: true, shorts: [short(`s${id.slice(1)}`)] })) };

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  vi.clearAllMocks();
  resetSavers();
  resetComposerKept();
  skips = {};
  refresh = async () => undefined;
  request = vi.fn(async (call: { path: string; body?: { id?: string } }) => {
    const row = call.path === "/v1/ae/social/slot" ? view().slots.find((slot) => slot.id === call.body?.id) : null;
    if (row) return { ok: true, status: 200, body: { ...row, draft: { text: `Text of ${row.id}`, topic: null, by: "auto", edited: false } } };
    return { ok: true, status: 200, body: view() };
  });
  context = { view: "fabric", server: { request }, navigation: { openExternal: vi.fn(async () => undefined) }, storage: { user: { get: vi.fn(async () => undefined), set: vi.fn(async () => undefined) } } } as unknown as ExtensionContext;
  const card = (id: string, cls: string) => {
    const node = document.createElement("article");
    node.dataset.card = id;
    node.innerHTML = `<div class="${cls}"></div>`;
    return node;
  };
  board = document.createElement("div");
  board.append(card("social", "x"), card("livestreams", "admin-livestreams"), card("shorts_related", "admin-shorts"));
  document.body.append(board);
  activateLivestreams(context, board.querySelector<HTMLElement>('[data-card="livestreams"]')!, streamAdapter as never);
  activateShorts(context, board.querySelector<HTMLElement>('[data-card="shorts_related"]')!, { list: async () => tracker, copy: async () => true, open: async () => undefined, describe: String } as never);
  pushSocialComments({ items: [comment("c1"), comment("c2")], counts: { question: 2 }, checked_at: { ae: null, hc: null }, month: { replied: 0, skipped: 0 }, live: true } as never, null);
  setSummarySocial({
    view: view(), error: null, comments: { items: [comment("c1"), comment("c2")], counts: { question: 2 }, checked_at: {}, month: {} } as never, commentsError: null, openComments: null,
    mountStage: (stage) => openSocialView(context, view(), null, (fresh) => refresh(fresh), undefined, undefined, stage),
  });
  mountTab();
  await settle();
});
afterEach(() => {
  stop();
  closeSocialView();
  resetParkedView();
  deactivateLivestreams();
  deactivateShorts();
  resetSummary();
  document.body.replaceChildren();
  vi.useRealTimers();
});

describe("places in the stage", () => {
  it("opens a post, New post, Comments, Stats and Settings there, with no pop-up", async () => {
    open("post:p1");
    await settle();
    expect(area().value).toBe("Text of p1");
    expect([title(), calendarOpen(), document.querySelector(".ae-dialog")]).toEqual([P1, false, null]);
    expect(document.activeElement).toBe(q(".st-stage-t"));
    expect(q('.st-rail [data-open="place:posts"]')!.getAttribute("aria-current")).toBe("page");
    expect(q('.st-rail [data-open="post:p1"]')!.getAttribute("aria-current")).toBe("true");
    open("new");
    expect([title(), q(".sv-editor")!.classList.contains("is-composer")]).toEqual(["New post", true]);
    open("place:comments");
    expect(q(".sv-comments")!.hidden).toBe(false);
    open("place:settings");
    expect([q(".sv-settings")!.hidden, q(".sv-comments")!.hidden]).toEqual([false, true]);
    // Opening changes nothing: the only call is the read of the opened post.
    expect([...new Set(request.mock.calls.map(([call]) => (call as { path: string }).path))]).toEqual(["/v1/ae/social/slot"]);
  });

  it("goes back to the calendar, with the focus on the chip", async () => {
    open("post:p1", ".st-stage");
    await settle();
    expect(q(".st-back")!.textContent).toBe("Calendar");
    q(".st-back")!.click();
    expect([calendarOpen(), document.activeElement?.className.split(" ")[0]]).toEqual([true, "st-chip"]);
  });

  it("says so before the posts are read, and shows the place once they are", () => {
    closeSocialView();
    const s = getSummary().social;
    setSummarySocial({ ...s, view: null, mountStage: null, error: new Error("off") });
    open("place:settings");
    expect(q('.st-place[data-place="settings"]')!.textContent).toContain("could not be read");
    setSummarySocial(s);
    expect(q(".sv-settings")!.hidden).toBe(false);
  });
});

describe("unsaved text", () => {
  const ways: Array<[string, () => void]> = [
    ["another post", () => open("post:p2")],
    ["another place", () => open("place:streams")],
    ["New post", () => open("new")],
    ["another channel", () => open("filter:hc")],
    ["Back", () => q(".st-back")!.click()],
  ];
  it.each(ways)("saves an edited post before %s takes it, and asks only when that is refused", async (_name, go) => {
    open("post:p1");
    await settle();
    type("Better words");
    go();
    await settle();
    expect(q(".st-view .sv-ed-text") && area().value).not.toBe("Better words");
    open("filter:all");
    open("post:p1");
    await settle();
    type("");
    go();
    await settle();
    expect([title(), q(".sv-ed-guard") !== null]).toEqual([P1, true]);
    button("Keep editing")!.click();
    go();
    await settle();
    button("Discard")!.click();
    await settle();
    expect(q(".sv-ed-guard")).toBeNull();
  });

  it("puts a New post with text away without a question, and only Cancel asks", () => {
    open("new");
    type("A new idea");
    open("place:stats");
    expect([q(".sv-ed-guard"), title()]).toEqual([null, "Stats"]);
    open("new");
    expect([title(), area().value]).toEqual(["New post", "A new idea"]);
    button("Cancel")!.click();
    expect(q(".sv-ed-guard")).not.toBeNull();
    button("Discard")!.click();
    expect(calendarOpen()).toBe(true);
  });

  it("waits for a New post that is saving", () => {
    open("new");
    q(".sv-editor")!.dataset.busy = "1";
    open("place:stats");
    expect([title(), q(".st-toast-t")!.textContent]).toEqual(["New post", "The new post is still being saved. Try again in a moment."]);
    delete q(".sv-editor")!.dataset.busy;
  });

  it("pressing the open post again keeps the text and asks nothing", async () => {
    open("post:p1");
    await settle();
    type("Still here");
    open("post:p1");
    expect([area().value, q(".sv-ed-guard")]).toEqual(["Still here", null]);
  });

  it("moves an open New post along when the Admin Center draws its tabs again", () => {
    open("new");
    type("Half a thought");
    stop();
    host.remove();
    mountTab();
    expect([title(), area().value]).toEqual(["New post", "Half a thought"]);
  });

  it("keeps a typed reply and a typed setting over a visit to another place and a fresh read", () => {
    const put = (sel: string, text: string) => {
      const box = q(sel) as HTMLTextAreaElement;
      box.value = text;
      box.dispatchEvent(new Event("input", { bubbles: true }));
    };
    open("place:comments");
    put('.ytc-card[data-comment="c1"] textarea', "My own reply");
    open("place:settings");
    put('.sv-settings [data-rule="gap_days"]', "12");
    open("place:streams");
    pushSocialView(view(), null);
    open("place:comments");
    expect((q('.ytc-card[data-comment="c1"] textarea') as HTMLTextAreaElement).value).toBe("My own reply");
    open("place:settings");
    expect((q('.sv-settings [data-rule="gap_days"]') as HTMLInputElement).value).toBe("12");
  });

  it("brings a New post's text back after the card went away", () => {
    open("new");
    type("Half a thought");
    closeSocialView();
    open("place:posts");
    open("new");
    expect(area().value).toBe("Half a thought");
    expect(q(".sv-ed-status")!.textContent).toBe("Unsaved text restored, for AE page.");
  });

  it("brings a New post's text back with the page it was written for", () => {
    open("new");
    (q('.sv-nc-seg[aria-label="Where"] [data-value="hc-li"]') as HTMLElement).click();
    type("Half a thought");
    closeSocialView();
    open("place:posts");
    open("new");
    expect(area().value).toBe("Half a thought");
    expect(q('.sv-nc-seg[aria-label="Where"] [aria-checked="true"]')!.dataset.value).toBe("hc-li");
    expect(q(".sv-ed-status")!.textContent).toBe("Unsaved text restored, for HC page.");
  });

  // A save that was running when the card went away lands after the text came back. Held: what the save was for.
  async function restoredDuringSave(): Promise<(value: unknown) => void> {
    let land!: (value: unknown) => void;
    const base = request.getMockImplementation() as (call: unknown) => Promise<unknown>;
    request = vi.fn((call: { path: string }) =>
      call.path === "/v1/ae/social/new" ? new Promise((resolve) => (land = resolve)) : base(call));
    (context.server as { request: unknown }).request = request;
    open("new");
    type("Half a thought");
    button("Add to plan")!.click();
    await settle();
    closeSocialView();
    open("place:posts");
    open("new");
    expect(area().value).toBe("Half a thought");
    return (value) => land(value);
  }

  it("takes a restored post's text out when its save lands and nothing else changed", async () => {
    const land = await restoredDuringSave();
    land({ ok: true, status: 200, body: { ...view().slots[0], id: "n1" } });
    await settle();
    expect(area().value).toBe("");
  });

  it("keeps a restored post's kept text when it was moved to another channel and closed before the save landed", async () => {
    const land = await restoredDuringSave();
    (q('.sv-nc-seg[aria-label="Where"] [data-value="hc-li"]') as HTMLElement).click();
    closeSocialView();
    land({ ok: true, status: 200, body: { ...view().slots[0], id: "n1" } });
    await settle();
    open("place:posts");
    open("new");
    expect(area().value).toBe("Half a thought");
  });

  it("keeps a restored post when it was moved to another channel before the save landed", async () => {
    const land = await restoredDuringSave();
    (q('.sv-nc-seg[aria-label="Where"] [data-value="hc-li"]') as HTMLElement).click();
    land({ ok: true, status: 200, body: { ...view().slots[0], id: "n1" } });
    await settle();
    expect(area().value).toBe("Half a thought");
  });
});

describe("one item", () => {
  it("opens the pressed stream beside the list", async () => {
    open("stream:hc-2027-01-08");
    await settle();
    expect(q('.ls-row[data-key="hc-2027-01-08"]')!.getAttribute("aria-current")).toBe("true");
    expect(q('.st-rail [data-open="stream:hc-2027-01-08"]')!.getAttribute("aria-current")).toBe("true");
  });

  it("marks in the list the stream opened in the schedule itself, also one read before", async () => {
    const marked = () => [...host.querySelectorAll<HTMLElement>('.st-rail .st-it[aria-current="true"]')].map((node) => node.dataset.open);
    open("stream:ae-2027-01-07");
    await settle();
    for (const key of ["hc-2027-01-08", "ae-2027-01-07", "hc-2027-01-08", "ae-2027-01-07"]) {
      q(`.ls-row[data-key="${key}"]`)!.click();
      await settle();
      expect(marked()).toEqual([`stream:${key}`]);
    }
  });

  it("filters the schedule with the Both, AE and HC switch, and opens that channel's own stream", async () => {
    open("stream:ae-2027-01-07");
    await settle();
    const keys = () => [...host.querySelectorAll<HTMLElement>(".ls-row")].map((r) => r.dataset.key);
    expect(keys()).toEqual(["ae-2027-01-07", "hc-2027-01-08"]);
    button("HC")!.click();
    await settle();
    expect(keys()).toEqual(["hc-2027-01-08"]);
    expect(q(".ls-row.is-sel")!.dataset.key).toBe("hc-2027-01-08");
    button("Both")!.click();
    await settle();
    expect(keys()).toHaveLength(2);
  });

  it("selects the episode of a Short to link", async () => {
    open("link:spBBBBBBBBB");
    await settle();
    expect([...host.querySelectorAll<HTMLElement>(".sr-eg.is-marked")].map((n) => n.dataset.episode)).toEqual(["epBBBBBBBBB"]);
  });

  it("marks the pressed comment", async () => {
    open("comment:c2");
    await settle();
    expect([...host.querySelectorAll<HTMLElement>(".ytc-card.is-marked")].map((n) => n.dataset.comment)).toEqual(["c2"]);
  });
});

describe("buttons that moved", () => {
  it("sends an aired video to DBX Tracker from the opened post", async () => {
    open("post:v1");
    await settle();
    button("DBX Tracker")!.click();
    await settle();
    expect(request).toHaveBeenCalledWith(expect.objectContaining({ method: "POST", path: "/v1/ae/social/dbx", body: { id: "v1" } }));
  });

  it("shows Quick thanks in Comments", () => {
    open("place:comments");
    expect([...host.querySelectorAll("button")].some((b) => b.textContent?.startsWith("Quick thanks") && !b.closest("[hidden]"))).toBe(true);
  });

  it("copies the link for Steve from the quiet line under the schedule, where the card's settings are", async () => {
    open("place:streams");
    await settle();
    expect(q(".st-stage-h")!.hidden).toBe(true);
    expect([...host.querySelectorAll(".ls-foot button")].map((b) => b.textContent)).toEqual(["Copy link for Steve", "Schedule settings"]);
    button("Copy link for Steve")!.click();
    await settle();
    expect(streamAdapter.copy).toHaveBeenCalledWith("https://streams.example.com/");
    expect(q(".ls-foot")!.textContent).toContain("Link copied.");
  });

  it("opens a post from Post late in Stats", async () => {
    open("place:stats");
    button("Post late")!.click();
    await settle();
    expect([title(), area().value]).toEqual([P1, "Text of p2"]);
  });

  it("offers Undo after Skip, for that stream even when another is open", async () => {
    open("stream:ae-2027-01-07");
    await settle();
    [...host.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.getAttribute("aria-label") === "Skip this stream")!.click();
    await settle();
    expect(q(".st-toast-t")!.textContent).toBe("Stream Jan 7 skipped.");
    open("stream:hc-2027-01-08");
    q(".st-toast-undo")!.click();
    await settle();
    expect(streamAdapter.set).toHaveBeenLastCalledWith("ae-2027-01-07", "skip", null);
    expect(q(".st-toast-t")!.textContent).toBe("Stream back on the schedule.");
  });

  const skipFirst = async () => {
    open("stream:ae-2027-01-07");
    await settle();
    [...host.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.getAttribute("aria-label") === "Skip this stream")!.click();
    await settle();
  };

  it("says so when the Undo fails", async () => {
    await skipFirst();
    streamAdapter.set.mockRejectedValueOnce(new Error("server said no"));
    q(".st-toast-undo")!.click();
    await settle();
    expect(q(".st-toast-t")!.textContent).toBe("Could not put the stream back: Error: server said no. It is still skipped.");
  });

  it("keeps a showing Undo when a Social card note arrives, and shows the note after it", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"], shouldAdvanceTime: true });
    vi.setSystemTime(NOW);
    await skipFirst();
    setSummarySocial({ ...getSummary().social, note: { text: "Marked posted.", tone: "info" } } as never);
    expect(q(".st-toast-undo")).not.toBeNull();
    expect(q(".st-toast-t")!.textContent).toBe("Stream Jan 7 skipped.");
    vi.advanceTimersByTime(TOAST_MS);
    expect(q(".st-toast-t")!.textContent).toBe("Marked posted.");
  });
});

describe("on a phone", () => {
  it("keeps the Earlier fold open over a visit to a post, and gives the focus back to its chip", async () => {
    stop();
    host.remove();
    mountTab(420);
    await settle();
    open("place:posts");
    const fold = q("details.st-ag-earlier") as HTMLDetailsElement;
    fold.open = true;
    fold.dispatchEvent(new Event("toggle"));
    fold.querySelector<HTMLElement>('[data-open="post:v1"], [data-open="post:p2"]')!.click();
    await settle();
    // p2 is in the list too, but it was opened here: Back leads back here (review round, 2026-12-21).
    expect(q(".st-back")!.textContent).toBe("Calendar");
    q(".st-back")!.click();
    expect(calendarOpen()).toBe(true);
    expect((q("details.st-ag-earlier") as HTMLDetailsElement).open).toBe(true);
  });

  it("goes back to where a post was opened: the list or the calendar", async () => {
    stop();
    host.remove();
    mountTab(420);
    await settle();
    open("post:p1");
    await settle();
    expect(q(".st-back")!.textContent).toBe("Social"); // the list it was opened from
    q(".st-back")!.click();
    expect([q(".st-rail")!.hidden, (document.activeElement as HTMLElement).dataset.open]).toEqual([false, "post:p1"]);
  });
});

// The review round on PR 1016 (2026-12-21).
describe("a save that ends after something else was opened", () => {
  it("never replaces a second New post with the first one's saved post", async () => {
    const plain = request.getMockImplementation() as unknown as (call: never) => Promise<{ body: object }>;
    request.mockImplementation(async (call: { path: string }) =>
      call.path === "/v1/ae/social/new" ? { ok: true, status: 200, body: { ...post("p9", 2), draft: null } } : plain(call as never));
    open("new");
    type("The first idea");
    const read = holdRefresh();
    button("Add to plan")!.click();
    await settle();
    expect(request).toHaveBeenCalledWith(expect.objectContaining({ path: "/v1/ae/social/new" }));
    open("place:streams");
    open("new");
    type("The second idea");
    read();
    await settle();
    expect([title(), area().value]).toEqual(["New post", "The second idea"]);
  });

  it("leaves the unsaved mark of what is open now alone", async () => {
    open("post:p1");
    await settle();
    
    const read = holdRefresh();
    await typeAndSave("Better words");
    await settle();
    open("new");
    button("Discard")?.click();
    type("A new idea");
    read();
    await settle();
    button("Cancel")!.click();
    expect([title(), q(".sv-ed-guard") !== null, area().value]).toEqual(["New post", true, "A new idea"]);
  });

  it("leaves the same post's newer drawing alone", async () => {
    open("post:p1");
    await settle();
    
    const read = holdRefresh();
    await typeAndSave("Better words");
    await settle();
    open("place:streams");
    open("post:p1");
    await settle();
    type("Even better words");
    read();
    await settle();
    expect([title(), area().value]).toEqual([P1, "Even better words"]);
  });
});

describe("from one post to the next", () => {
  const k = (key: string) => q(`.st-view [data-k="${key}"]`) as HTMLButtonElement;
  /** Marked posted as the server would, so the card's next read says so. */
  const posting = () => {
    const posted = new Set<string>();
    refresh = async () => {
      const now = { ...view(), slots: view().slots.map((s) => (posted.has(s.id) ? { ...s, state: "posted" } : s)) } as never;
      setSummarySocial({ ...getSummary().social, view: now });
      pushSocialView(now, null);
    };
    const plain = request.getMockImplementation() as unknown as (call: object) => Promise<unknown>;
    request.mockImplementation(async (call: { path: string; body?: { id: string } }) => {
      if (call.path === "/v1/ae/social/posted") posted.add(call.body!.id);
      if (call.path === "/v1/ae/social/reopen") posted.delete(call.body!.id);
      return plain(call);
    });
  };

  it("previous and next walk the late posts, and stop at the ends", async () => {
    open("post:p1");
    await settle();
    expect(title()).toMatch(/^\d of \d late$/);
    const walked = new Set<string>();
    while (!(q('[aria-label="Previous post"]') as HTMLButtonElement).disabled) {
      q('[aria-label="Previous post"]')!.click();
      await settle();
    }
    expect(title()).toMatch(/^1 of /);
    for (;;) {
      walked.add(area().value);
      const next = q('[aria-label="Next post"]') as HTMLButtonElement;
      if (next.disabled) break;
      next.click();
      await settle();
    }
    expect([walked.has("Text of p1"), walked.has("Text of p2"), title()]).toEqual([true, true, `${walked.size} of ${walked.size} late`]);
  });


  it("Posted opens the next late post, then the calendar when none is left, and Undo reopens the last one", async () => {
    posting();
    open("post:p1");
    await settle();
    for (let i = 0; i < 6 && !calendarOpen(); i++) {
      k("step-posted").click();
      await settle();
      expect(q(".st-toast")!.textContent).toMatch(/^Marked posted: Invented post \w+Undo$/);
    }
    expect(calendarOpen()).toBe(true);
    button("Undo")!.click();
    await settle();
    expect(request.mock.calls.filter(([c]) => (c as { path: string }).path === "/v1/ae/social/reopen")).toHaveLength(1);
    expect(q(".st-toast")!.textContent).toContain("back in the plan");
    expect(calendarOpen()).toBe(false); // the post it restored is open
  });

  it("Undo waits for a link save under way, then really reopens the post", async () => {
    posting();
    open("post:p1");
    await settle();
    k("step-posted").click();
    await settle();
    let saved = (): void => undefined;
    void once("p1", () => new Promise<void>((r) => (saved = r)));
    const reopened = () => request.mock.calls.filter(([c]) => (c as { path: string }).path === "/v1/ae/social/reopen").length;
    button("Undo")!.click();
    await settle();
    expect(reopened()).toBe(0);
    saved();
    await settle();
    expect([reopened(), q(".st-toast")!.textContent]).toEqual([1, expect.stringContaining("back in the plan")]);
  });

  it("an Undo that gets no answer lets go of the post after its time, and says it may have gone through", async () => {
    posting();
    open("post:p1");
    await settle();
    k("step-posted").click();
    await settle();
    vi.useRealTimers();
    vi.useFakeTimers({ now: NOW, toFake: ["Date", "setTimeout", "clearTimeout"] });
    refresh = () => new Promise(() => undefined); // the calendar's read never ends
    button("Undo")!.click();
    await vi.advanceTimersByTimeAsync(10);
    expect(isBusy("p1")).toBe(true);
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS);
    expect([isBusy("p1"), q(".st-toast")!.textContent]).toEqual([false, expect.stringContaining("back in the plan")]);
    // The request itself never answers.
    const plain = request.getMockImplementation() as unknown as (call: object) => Promise<unknown>;
    request.mockImplementation((call: { path: string }) => (call.path === "/v1/ae/social/reopen" ? new Promise(() => undefined) : plain(call)));
    refresh = async () => undefined;
    open("post:h1");
    await vi.advanceTimersByTimeAsync(10);
    k("step-posted").click();
    await vi.advanceTimersByTimeAsync(10);
    button("Undo")!.click();
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS + 10);
    expect([isBusy("h1"), q(".st-toast")!.textContent]).toEqual([false, expect.stringContaining("may or may not have gone through (reopen the post)")]);
  });
});

describe("the tab or the card goes away", () => {
  it("closes the view when the tab goes away with no new one, stops its draft poll and keeps the text", async () => {
    const plain = request.getMockImplementation() as unknown as (call: never) => Promise<{ body: object }>;
    request.mockImplementation(async (call: { path: string }) => {
      const answer = await plain(call as never);
      return call.path === "/v1/ae/social/slot" ? { ...answer, body: { ...answer.body, draft_request: { state: "queued", topic: "x", at: new Date(NOW).toISOString() } } } : answer;
    });
    vi.useRealTimers();
    vi.useFakeTimers({ now: NOW, toFake: ["Date", "setTimeout", "clearTimeout"] });
    open("post:p1");
    await vi.advanceTimersByTimeAsync(10);
    type("Words nobody saved");
    const reads = () => request.mock.calls.filter(([call]) => (call as { path: string }).path === "/v1/ae/social/slot").length;
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS + 10);
    expect(reads()).toBe(2); // it polls while it is open
    stop();
    host.remove();
    await vi.advanceTimersByTimeAsync(3 * DRAFT_POLL_MS);
    expect([stageReady(), reads()]).toEqual([false, 2]);
    // The card's own pop-up opens now, with the text.
    openSocialView(context, view(), null, async () => undefined, "p1");
    await vi.advanceTimersByTimeAsync(10);
    expect(document.querySelector<HTMLTextAreaElement>(".ae-dialog .sv-ed-text")!.value).toBe("Words nobody saved");
  });

  it("says so where an open post or New post was, and opens it again when the card is back", async () => {
    const s = getSummary().social;
    for (const [id, text] of [["post:p1", "Words nobody saved"], ["new", "Half a thought"]]) {
      open(id!);
      await settle();
      type(text!);
      deactivateSocial();
      expect(q(".st-view .st-gone")!.textContent).toContain("Reading the posts...");
      setSummarySocial(s);
      await settle();
      expect([q(".st-gone"), area().value]).toEqual([null, text]);
      closeSocialView();
    }
  });
});

describe("New post's own form", () => {
  it("Write it myself starts from the idea, and Cancel with nothing done closes only the form", async () => {
    open("new");
    await settle();
    const idea = q(".sv-nc-topic") as HTMLTextAreaElement;
    idea.value = "Kettles that sing";
    idea.dispatchEvent(new Event("input"));
    q(".st-np-write")!.click();
    expect(area().value).toBe("Kettles that sing");
    button("Cancel")!.click();
    expect([area().closest("[hidden]") !== null, idea.value, area().value, button("Discard") ?? null]).toEqual([true, "Kettles that sing", "", null]);
    type("Kettles that sing, and why");
    await settle();
    button("Cancel")!.click();
    expect([q(".sv-nc-ask")!.textContent, area().value]).toEqual([expect.stringContaining("Discard unsaved edits?"), "Kettles that sing, and why"]);
  });

  it("the copied idea is nothing written: the draft stays on, the copy follows the idea, and edited text follows nothing", async () => {
    open("new");
    await settle();
    const idea = q(".sv-nc-topic") as HTMLTextAreaElement;
    const think = (words: string) => {
      idea.value = words;
      idea.dispatchEvent(new Event("input"));
    };
    const draft = q(".sv-nc-draft") as HTMLButtonElement;
    think("Kettles");
    q(".st-np-write")!.click();
    expect([area().value, draft.disabled]).toEqual(["Kettles", false]);
    think("Kettles that sing");
    expect([area().value, draft.disabled]).toEqual(["Kettles that sing", false]);
    type("My own words");
    think("Teapots");
    expect([area().value, draft.disabled]).toEqual(["My own words", true]);
    type("Teapots"); // typed by hand, the same words are still the person's
    think("Teapots, too");
    expect([area().value, draft.disabled]).toEqual(["Teapots", true]);
    type("");
    q(".st-np-write")!.click();
    const plain = request.getMockImplementation() as (call: { path: string }) => Promise<unknown>;
    request.mockImplementation(async (call: { path: string }) => (["/v1/ae/social/new", "/v1/ae/social/slot"].includes(call.path) ? { ok: true, status: 200, body: { ...post("p9", 2), draft: null } } : plain(call)));
    draft.click();
    await settle();
    expect(request.mock.calls.map(([c]) => c as any).find((c) => c.path === "/v1/ae/social/new")!.body).toMatchObject({ text: "", topic: "Teapots, too" });
  });
});

describe("what the stage shows", () => {
  it("builds no Week list, so Settings and Comments start no picture reads", () => {
    const pictures = view();
    for (const slot of pictures.slots) slot.visual = { kind: "thumb" } as never;
    open("place:settings");
    pushSocialView(pictures, null);
    open("place:comments");
    expect([host.querySelectorAll(".sv-list-pane *").length, request.mock.calls.length]).toEqual([0, 0]);
  });

  it.each([["Back", () => q(".st-back")!.click()], ["Close", () => (q(".st-np-write")!.click(), type("Words"), button("Cancel")!.click(), button("Discard")!.click())]])("asks Did you post it in the list again after %s", async (_name, leave) => {
    const shown: boolean[] = [];
    const off = onBannerChange(() => shown.push(socialViewOpen()));
    open(_name === "Back" ? "post:p1" : "new");
    await settle();
    leave();
    off();
    dismissBanner();
    expect(shown).toEqual([true, false]);
  });

  it("starts New post on the channel whose gap it fills", () => {
    const s = getSummary().social;
    const gap = view();
    gap.gaps.hc!.upload_gap = true;
    setSummarySocial({ ...s, view: gap });
    open("gap:hc", ".st-stage");
    expect([title(), q('.sv-nc-opt[aria-checked="true"][data-value$="-li"]')!.dataset.value]).toEqual(["New post", "hc-li"]);
  });

  it("closes Quick thanks to show a pressed comment, and keeps the line typed there", async () => {
    open("place:comments");
    [...host.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.startsWith("Quick thanks"))!.click();
    const line = q(".ytq-rows textarea") as HTMLTextAreaElement;
    line.value = "My own thanks";
    line.dispatchEvent(new Event("input", { bubbles: true }));
    open("comment:c2");
    await settle();
    const card = q(".ytc-card.is-marked")!;
    expect([card.dataset.comment, card.closest("[hidden]")]).toEqual(["c2", null]);
    expect([...host.querySelectorAll<HTMLTextAreaElement>(".ytc-card textarea")].map((t) => t.value)).toContain("My own thanks");
  });

  it("draws Settings from the newest read after a save, and keeps typing that was not saved", async () => {
    const full = (over: object, note: string): SocialView => ({ ...view(), rules: { ...view().rules, ...over }, tools: [{ id: "t1", name: "A tool", active: true, note }] }) as unknown as SocialView;
    const put = (sel: string, text: string) => {
      const box = q(sel) as HTMLInputElement;
      box.value = text;
      box.dispatchEvent(new Event("input", { bubbles: true }));
    };
    const note = () => (q('.sv-settings [data-field="note"]') as HTMLInputElement).value;
    open("place:settings");
    pushSocialView(full({}, "old words"), null);
    open("place:streams");
    open("place:settings");
    put('[data-field="note"]', "my words");
    const read = holdRefresh();
    button("Save tools")!.click();
    await settle();
    // The read after the save is still out: the older answer must not be drawn over what was just saved.
    open("place:streams");
    open("place:settings");
    expect(note()).toBe("my words");
    read();
    await settle();
    pushSocialView(full({}, "words from elsewhere"), null);
    open("place:streams");
    open("place:settings");
    expect(note()).toBe("words from elsewhere");
    put('[data-field="note"]', "not saved");
    pushSocialView(full({}, "newer still"), null);
    open("place:streams");
    open("place:settings");
    expect(note()).toBe("not saved");
  });
});

// The second review round on PR 1016 (2026-12-21).
describe("typed text while the tab is away", () => {
  const put = (box: HTMLInputElement | HTMLTextAreaElement, text: string) => {
    box.value = text;
    box.dispatchEvent(new Event("input", { bubbles: true }));
  };
  const reply = () => q('.ytc-card[data-comment="c1"] textarea') as HTMLTextAreaElement;
  const lines = () => [...host.querySelectorAll<HTMLTextAreaElement>(".ytq-rows textarea")];
  const target = () => q('.sv-settings [data-rule="gap_days"]') as HTMLInputElement;
  const quick = () => [...host.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.startsWith("Quick thanks"))!;

  it.each([
    ["the tab goes away", () => undefined],
    ["the Social card goes off too", () => deactivateSocial()],
  ])("comes back in Comments, Quick thanks and Settings when %s", async (_name, also) => {
    const s = getSummary().social;
    open("place:settings");
    put(target(), "11");
    open("place:comments");
    put(reply(), "A reply nobody sent");
    quick().click();
    expect(lines().map((l) => l.value).sort()).toEqual(["A reply nobody sent", "Thanks"]);
    put(lines().find((l) => l.value === "Thanks")!, "A line nobody sent");
    stop();
    host.remove();
    also();
    await settle();
    expect([stageReady(), socialViewOpen()]).toEqual([false, false]);
    // Meanwhile the card's own pop-up opens as itself.
    openSocialView(context, view(), null, async () => undefined);
    expect(document.querySelectorAll(".ae-dialog .sv-body:not(.is-stage)")).toHaveLength(1);
    setSummarySocial(s);
    mountTab();
    open("place:settings");
    expect([document.querySelector(".ae-dialog"), target().value]).toEqual([null, "11"]);
    open("place:comments");
    expect(lines().map((l) => l.value).sort()).toEqual(["A line nobody sent", "A reply nobody sent"]);
    open("comment:c1");
    expect([...host.querySelectorAll<HTMLTextAreaElement>(".ytc-card textarea")].map((t) => t.value)).toContain("A reply nobody sent");
  });

  it("reads nothing while it is away, and uses the new card's read when it is back", async () => {
    vi.useRealTimers();
    vi.useFakeTimers({ now: NOW, toFake: ["Date", "setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
    const busy = { items: [{ ...comment("c1"), redrafting: true }], counts: { question: 1 }, checked_at: { ae: null, hc: null }, month: { replied: 0, skipped: 0 }, live: true };
    const old = vi.fn(async () => undefined);
    refresh = old;
    open("place:comments");
    pushSocialComments(busy as never, null);
    pushSocialView(view(), null);
    await vi.advanceTimersByTimeAsync(3100);
    expect(old).toHaveBeenCalledTimes(1); // it reads again while a suggestion is being written
    stop();
    host.remove();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(old).toHaveBeenCalledTimes(1);
    const next = vi.fn(async () => undefined);
    const s = getSummary().social;
    setSummarySocial({ ...s, mountStage: (stage) => openSocialView(context, view(), null, next, undefined, undefined, stage) });
    mountTab();
    open("place:comments");
    await vi.advanceTimersByTimeAsync(3100);
    expect([old.mock.calls.length, next.mock.calls.length]).toEqual([1, 1]);
  });
});

describe("a save and the read after it", () => {
  it("reads the card after Settings saved, not with a read that began before", async () => {
    const full = (note: string): SocialView => ({ ...view(), tools: [{ id: "t1", name: "A tool", active: true, note }] }) as unknown as SocialView;
    const note = () => q('.sv-settings [data-field="note"]') as HTMLInputElement;
    const answers: Array<(note: string) => void> = [];
    refresh = oneRead(() => new Promise<void>((resolve) => answers.push((text) => {
      pushSocialView(full(text), null);
      resolve();
    })));
    open("place:settings");
    pushSocialView(full("old words"), null);
    open("place:streams");
    open("place:settings");
    void refresh(); // the card reads by itself, before the save
    note().value = "my words";
    note().dispatchEvent(new Event("input", { bubbles: true }));
    button("Save tools")!.click();
    await settle();
    answers[0]!("old words");
    await settle();
    open("place:streams");
    open("place:settings");
    expect([note().value, answers.length]).toEqual(["my words", 2]);
    answers[1]!("my words");
  });

  /** Adds a post whose save waits; the tab goes away meanwhile. */
  const saveAndLeave = async () => {
    const plain = request.getMockImplementation() as unknown as (call: never) => Promise<{ body: object }>;
    let end!: (ok: boolean) => void;
    const saving = new Promise<boolean>((resolve) => (end = resolve));
    request.mockImplementation(async (call: { path: string }) => {
      if (call.path !== "/v1/ae/social/new") return plain(call as never);
      return (await saving) ? { ok: true, status: 200, body: { ...post("p9", 2), draft: null } } : { ok: false, status: 500, body: { error: { code: "x", message: "no" } } };
    });
    open("new");
    type("An idea being saved");
    button("Add to plan")!.click();
    await settle();
    stop();
    host.remove();
    await settle();
    return async (ok: boolean) => {
      end(ok);
      await settle();
    };
  };

  it.each([[true, ""], [false, "An idea being saved"]])("keeps a New post's text over a save that ends while the tab is away only when it failed (saved: %s)", async (ok, text) => {
    const end = await saveAndLeave();
    await end(ok);
    mountTab();
    open("new");
    expect(area().value).toBe(text);
  });

  it("takes the text out of the next New post when the save ends after that one opened", async () => {
    const end = await saveAndLeave();
    mountTab();
    open("new");
    expect(area().value).toBe("An idea being saved");
    await end(true);
    expect([title(), area().value]).toEqual(["New post", ""]);
  });

  it("never takes out text that was changed since", async () => {
    const end = await saveAndLeave();
    mountTab();
    open("new");
    type("An idea being saved, and another");
    await end(true);
    expect(area().value).toBe("An idea being saved, and another");
  });
});

describe("a refresh that fails", () => {
  it("keeps every heading and every place on the last answer, with one quiet line and Retry", async () => {
    const s = getSummary().social;
    const words = () => [...host.querySelectorAll(".st-pl-s")].map((n) => n.textContent);
    const was = words();
    const line = "Could not refresh. Showing the last answer.";
    const x = new Error("x");
    setSummarySocial({ ...s, error: x, commentsError: x });
    pushSocialComments(null, x);
    pushSocialView(view(), x);
    expect(words()).toEqual(was);
    expect([...host.querySelectorAll(".st-failed.is-held span")].map((n) => n.textContent)).toEqual([line, line]);
    expect(q(".st-stage")!.textContent).toContain("1 LinkedIn post, target 3");
    const read = vi.fn(async () => undefined);
    refresh = read;
    for (const place of ["comments", "stats"]) {
      open(`place:${place}`);
      const held = [...host.querySelectorAll<HTMLElement>(".sv-held")].filter((n) => !n.closest("[hidden]"));
      expect([place, ...held.map((n) => n.querySelector("span")!.textContent)]).toEqual([place, line]);
      held[0]!.querySelector("button")!.click();
      await settle();
    }
    expect(read).toHaveBeenCalledTimes(2);
    open("place:settings");
    expect(q('.sv-settings [data-rule="gap_days"]')).not.toBeNull();
    expect(host.textContent).not.toMatch(/could not be read|not read/);
  });
});

describe("the calendar's held line keeps focus", () => {
  it("puts focus back on Retry after a redraw", async () => {
    setSummarySocial({ ...getSummary().social, error: "The posts could not be read." });
    await settle();
    const retry = () => q(".st-cal-held button");
    expect(retry()).not.toBeNull();
    retry()!.focus();
    expect(document.activeElement).toBe(retry());
    setSummarySocial({ ...getSummary().social, error: "The posts could not be read." });
    await settle();
    expect(document.activeElement).toBe(retry());
  });
});

describe("New post's idea line and cards", () => {
  const bare = (id: string, days: number, over = {}) => post(id, days, { kind: "video", has_draft: false, draft_preview: null, ...over });
  const start = async (slots = [bare("n1", 3), bare("n2", 4, { channel: "hc" }), bare("x1", 6, { kind: "expert", title: null })]) => {
    open("new");
    pushSocialView({ ...view(), slots } as unknown as SocialView, null);
    await settle();
  };
  const ids = () => [...host.querySelectorAll<HTMLElement>(".st-np-card")].map((n) => n.dataset.slot);
  const idea = () => q(".sv-nc-topic") as HTMLInputElement;
  const typeIdea = (text: string) => {
    idea().value = text;
    idea().dispatchEvent(new Event("input"));
  };

  it("starts on the idea line with every other choice in a closed fold", async () => {
    await start();
    expect([document.activeElement === idea(), q(".st-np-fold")!.hidden, ids()]).toEqual([true, true, ["n1", "n2", "x1"]]);
    q(".st-np-line")!.click();
    expect([q(".st-np-fold")!.hidden, q(".st-np-line")!.getAttribute("aria-expanded")]).toEqual([false, "true"]);
  });

  it("follows the Both, AE, HC switch and keeps the typed idea", async () => {
    await start();
    typeIdea("A shelf for every jar");
    button("HC")!.click();
    expect([ids(), idea().value, title()]).toEqual([["n2"], "A shelf for every jar", "New post"]);
    button("Both")!.click();
    expect([ids(), idea().value]).toEqual([["n1", "n2", "x1"], "A shelf for every jar"]);
  });

  it("asks for an expert post's topic in the idea line, and goes back to the idea typed before", async () => {
    await start();
    typeIdea("My own idea");
    q('[data-slot="x1"] .st-np-act')!.click();
    expect(q(".st-np-for")!.textContent).toContain("For the expert post planned for Tuesday, Dec 29.");
    expect([idea().value, document.activeElement === idea(), q(".st-np-line")!.hidden]).toEqual(["", true, true]);
    typeIdea("Jars and lids");
    q(".sv-nc-draft")!.click();
    await settle();
    const sent = request.mock.calls.map(([c]) => c as { path: string; body?: unknown }).filter((c) => c.path === "/v1/ae/social/draft-request");
    expect(sent).toHaveLength(1);
    expect(sent[0]!.body).toMatchObject({ id: "x1", topic: "Jars and lids" });
    expect([q(".st-np-for")!.hidden, idea().value]).toEqual([true, "My own idea"]);
    // The new post's "Where and when" would read as where that went: it waits until this post is touched.
    expect(q(".st-np-line")!.hidden).toBe(true);
    idea().blur();
    idea().focus();
    expect(q(".st-np-line")!.hidden).toBe(false);
  });

  const where = () => q('.sv-nc-seg[aria-label="Where"] [aria-checked="true"]')!.dataset.value;
  const expert = (id: string, days: number, over = {}) => bare(id, days, { kind: "expert", title: null, ...over });
  const pick = (id: string) => q(`[data-slot="${id}"] .st-np-act`)!.click();
  const push = (slots: unknown[]) => pushSocialView({ ...view(), slots } as unknown as SocialView, null);

  it("opens a card's post without a question and brings everything back", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:invented", revokeObjectURL: () => undefined }));
    const base = request.getMockImplementation() as (call: { path: string }) => Promise<unknown>;
    request.mockImplementation(async (call: { path: string }) => (call.path === "/v1/ae/social/slot" ? { ok: true, status: 200, body: { ...bare("n1", 3), draft: null } } : base(call)));
    await start();
    typeIdea("My own idea");
    q(".st-np-line")!.click();
    (q('.sv-nc-seg[aria-label="Where"] [data-value="hc-li"]') as HTMLElement).click();
    const when = q(".sv-nc-when-in") as HTMLInputElement;
    when.value = "2027-01-05T10:30";
    when.dispatchEvent(new Event("change"));
    const png = new Uint8Array(100);
    png.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
    const file = q(".sv-nc-file") as HTMLInputElement;
    Object.defineProperty(file, "files", { configurable: true, value: [{ name: "shelf.png", size: 100, arrayBuffer: async () => png.buffer }] });
    file.dispatchEvent(new Event("change"));
    await settle();
    area().value = "My own words";
    area().dispatchEvent(new Event("input"));
    q('[data-slot="n1"] .st-np-open')!.click();
    await settle();
    expect([q(".sv-ed-guard"), q(".sv-editor")!.dataset.slot]).toEqual([null, "n1"]);
    q(".st-back")!.click();
    open("new");
    expect([idea().value, area().value, where(), (q(".sv-nc-when-in") as HTMLInputElement).value]).toEqual(["My own idea", "My own words", "hc-li", "2027-01-05T10:30"]);
    expect([q(".st-np-fold")!.hidden, q(".sv-nc-name")!.textContent]).toEqual([false, "shelf.png"]);
  });

  it("keeps the topic of every expert post until it is sent, also while another is picked or a post is open", async () => {
    await start([expert("x1", 6), expert("x2", 9)]);
    pick("x1");
    typeIdea("Jars and lids");
    pick("x2");
    expect(idea().value).toBe("");
    typeIdea("Pans");
    pick("x1");
    expect(idea().value).toBe("Jars and lids");
    open("place:stats");
    open("new");
    expect([q(".st-np-for")!.hidden, idea().value]).toEqual([false, "Jars and lids"]);
    pick("x2");
    expect(idea().value).toBe("Pans");
    q(".sv-nc-draft")!.click();
    await settle();
    open("place:stats");
    open("new");
    push([expert("x1", 6), expert("x2", 9)]);
    pick("x2");
    expect(idea().value).toBe(""); // sent, so it is not offered again
  });

  it("shows a topic whose post takes none any more, and keeps the idea typed beside it", async () => {
    await start();
    typeIdea("My own idea");
    pick("x1");
    typeIdea("Jars and lids");
    push([expert("x1", 6, { has_draft: true })]);
    expect([q(".st-np-for")!.hidden, idea().value]).toEqual([true, "My own idea"]);
    expect(q(".st-np-lost")!.textContent).toContain("The expert post planned for Tuesday, Dec 29 takes no topic any more. You typed: Jars and lids");
    open("place:stats");
    open("new");
    expect([idea().value, q(".st-np-lost")!.textContent!.includes("Jars and lids")]).toEqual(["My own idea", true]);
    q(".st-np-lost button")!.click();
    expect(q(".st-np-lost")!.hidden).toBe(true);
  });

  it("focuses the idea line when a picked expert post comes back beside a typed text", async () => {
    await start();
    type("My own words");
    pick("x1");
    open("place:stats");
    open("new");
    expect([q(".st-np-fold")!.hidden, document.activeElement === idea()]).toEqual([true, true]);
    q(".st-np-plain")!.click();
    expect([q(".st-np-fold")!.hidden, area().value]).toEqual([false, "My own words"]);
  });

  it("says the new date when the picked expert post moved", async () => {
    await start();
    pick("x1");
    push([expert("x1", 7)]);
    expect(q(".st-np-for")!.textContent).toContain("Wednesday, Dec 30");
  });

  it("asks for a read that starts after the request", async () => {
    await start();
    const asked: Array<boolean | undefined> = [];
    refresh = async (fresh) => void asked.push(fresh);
    pick("n1");
    await settle();
    expect(asked).toEqual([true]);
  });

  it("moves the page with the switch until it is chosen by hand", async () => {
    await start();
    button("HC")!.click();
    expect([where(), q(".st-np-line-t")!.textContent]).toEqual(["hc-li", expect.stringContaining("HC LinkedIn")]);
    button("Both")!.click();
    expect(where()).toBe("hc-li");
    button("AE")!.click();
    expect(where()).toBe("ae-li");
    (q('.sv-nc-seg[aria-label="Where"] [data-value="ae-yt"]') as HTMLElement).click();
    button("HC")!.click();
    expect(where()).toBe("ae-yt");
  });

  it("opens an empty New post for the channel chosen meanwhile, and a written one where it was", async () => {
    await start();
    (q(".st-np-line") as HTMLElement).click(); // the fold is open, nothing is written
    const away = async (channel: string): Promise<void> => {
      (q('.st-rail [data-open="place:posts"]') as HTMLElement).click();
      await settle();
      button(channel)!.click();
      button("New post")!.click();
      await settle();
    };
    await away("HC");
    expect(where()).toBe("hc-li");
    const idea = q(".sv-nc-topic") as HTMLInputElement;
    idea.value = "An idea about shelves";
    idea.dispatchEvent(new Event("input", { bubbles: true }));
    await away("AE");
    expect([where(), (q(".sv-nc-topic") as HTMLInputElement).value]).toEqual(["hc-li", "An idea about shelves"]);
  });

  it("keeps the switch and the cards on one channel when the tabs are drawn again", async () => {
    await start();
    button("HC")!.click();
    stop();
    host.remove();
    mountTab();
    expect([button("HC")!.getAttribute("aria-pressed"), ids()]).toEqual(["true", ["n2"]]);
    button("Both")!.click();
    expect(ids()).toEqual(["n1", "n2", "x1"]);
  });

  it("offers a draft on an expert post with no text, through New post", async () => {
    const x1 = expert("x1", 6);
    const base = request.getMockImplementation() as (call: { path: string }) => Promise<unknown>;
    request.mockImplementation(async (call: { path: string }) => (call.path === "/v1/ae/social/slot" ? { ok: true, status: 200, body: { ...x1, draft: null } } : base(call)));
    await start([x1]);
    q('[data-slot="x1"] .st-np-open')!.click();
    await settle();
    button("Draft it for me")!.click();
    await settle();
    expect([title(), q(".st-np-for")!.hidden, document.activeElement === idea()]).toEqual(["New post", false, true]);
    q(".st-np-plain")!.click();
    open("place:stats");
    open("new");
    expect(q(".st-np-for")!.hidden).toBe(true); // picked once, not on every return
    q('[data-slot="x1"] .st-np-open')!.click();
    await settle();
    type("My own words");
    expect(button("Draft it for me")).toBeUndefined();
  });

  it("goes back to a plain new post without asking the box", async () => {
    await start();
    typeIdea("My own idea");
    q('[data-slot="x1"] .st-np-act')!.click();
    q(".st-np-plain")!.click();
    expect([q(".st-np-for")!.hidden, idea().value]).toEqual([true, "My own idea"]);
    expect(request.mock.calls.some(([c]) => (c as { path: string }).path.includes("draft-request"))).toBe(false);
  });
});

describe("your posts, over every page", () => {
  const button_ = () => q(".st-yp-b")!;
  const row = (id: string) => q(`.st-yp-pop [data-slot="${id}"]`)!;
  const openYours = async (id: string) => {
    button_().click();
    row(id).click();
    await settle();
  };

  it("has its button in the stage on every place and over an open post", async () => {
    for (const id of ["place:posts", "place:streams", "place:shorts", "place:comments", "place:stats", "place:settings", "new", "post:p1"]) {
      open(id);
      await settle();
      expect([id, button_().closest("[hidden]"), q(".st-stage")!.contains(button_())]).toEqual([id, null, true]);
    }
    expect(q(".st-stage")!.firstElementChild).toBe(button_().parentElement);
  });

  it.each([["new", "New post"], ["place:streams", "Streams"], ["place:stats", "Stats"], ["place:comments", "Comments"], ["place:posts", "Calendar"]])(
    "goes back from a post to %s, where it was opened, with the focus on the button",
    async (from, name) => {
      for (const width of [1440, 1000, 420]) {
        stop();
        host.remove();
        mountTab(width);
        await settle();
        open(from);
        await settle();
        const before = title();
        await openYours("p2");
        expect([width, q(".sv-view, .st-view .sv-ed-text") !== null, area().value, q(".st-back")!.textContent]).toEqual([width, true, "Text of p2", name]);
        q(".st-back")!.click();
        await settle();
        expect([width, title(), document.activeElement === button_(), q(".st-yp-pop")!.hidden]).toEqual([width, before, true, true]);
        if (from === "place:posts") expect(calendarOpen()).toBe(true);
      }
    },
  );

  it("goes back to the calendar when the Videos card was turned off meanwhile", async () => {
    stop();
    host.remove();
    vi.useFakeTimers({ now: NOW, toFake: ["Date", "setInterval", "clearInterval"] });
    let videos: VideosList | null = { videos: [] };
    host = document.createElement("div");
    document.body.append(host);
    stop = mountSocialTab(host, { context: null, needs: document.createElement("div"), board, readReviews: async () => null, videos: { list: async () => videos } as unknown as VideosAdapter });
    await settle();
    open("place:videos");
    await openYours("p2");
    expect(q(".st-back")!.textContent).toBe("Videos");
    videos = null;
    vi.advanceTimersByTime(REVIEW_POLL_MS);
    await settle();
    q(".st-back")!.click();
    await settle();
    expect([calendarOpen(), q('.st-place[data-place="videos"]')!.hidden, q(".st-back")!.closest("[hidden]") !== null]).toEqual([true, true, true]);
  });

  it("leaves the list in front on one pane when the Videos card was turned off", async () => {
    stop();
    host.remove();
    vi.useFakeTimers({ now: NOW, toFake: ["Date", "setInterval", "clearInterval"] });
    let videos: VideosList | null = { videos: [] };
    host = document.createElement("div");
    Object.defineProperty(host, "clientWidth", { configurable: true, value: 420 });
    document.body.append(host);
    stop = mountSocialTab(host, { context: null, needs: document.createElement("div"), board, readReviews: async () => null, videos: { list: async () => videos } as unknown as VideosAdapter });
    await settle();
    open("place:videos");
    await settle();
    q(".st-back")!.click();
    await settle();
    const stage = q(".st-stage")!;
    expect(stage.hidden).toBe(true);
    videos = null;
    vi.advanceTimersByTime(REVIEW_POLL_MS);
    await settle();
    expect(stage.hidden).toBe(true);
  });

  it("goes back to the post it was opened from, then to where that one was", async () => {
    open("place:stats");
    await openYours("p1");
    await openYours("p2");
    expect([area().value, q(".st-back")!.textContent]).toEqual(["Text of p2", "Post"]);
    q(".st-back")!.click();
    await settle();
    expect([area().value, q(".st-back")!.textContent]).toEqual(["Text of p1", "Stats"]);
    q(".st-back")!.click();
    await settle();
    expect(title()).toBe("Stats");
  });

  const mountAt = async (width: number) => {
    stop();
    host.remove();
    mountTab(width);
    await settle();
  };

  it.each([420, 700])("stands beside New post on the first page of one pane (%i px), and Back leads there again", async (width) => {
    await mountAt(width);
    const inRow = () => [q(".st-stage")!.hidden, button_().closest(".st-new-r") === q(".st-new")!.parentElement, button_().closest("[hidden]")];
    expect(inRow()).toEqual([true, true, null]);
    // Open over a new read, and closed once a page takes it along.
    button_().click();
    row("p2").focus();
    setSummarySocial({ ...getSummary().social, view: view() });
    expect([q(".st-yp-pop")!.hidden, document.activeElement === row("p2")]).toEqual([false, true]);
    button_().click();
    await openYours("p2");
    expect([area().value, q(".st-back")!.textContent, q(".st-stage")!.contains(button_())]).toEqual(["Text of p2", "Social", true]);
    q(".st-back")!.click();
    await settle();
    expect(inRow()).toEqual([true, true, null]);
    expect([document.activeElement === button_(), q(".st-yp-pop")!.hidden]).toEqual([true, true]);
    open("place:stats");
    expect(q(".st-stage")!.firstElementChild).toBe(button_().parentElement);
  });

  it("keeps the side list as it is on wide screens", () => {
    expect([...q(".st-new-r")!.children]).toEqual([q(".st-new")]);
    expect(q(".st-rail .st-yp-b")).toBeNull();
  });

  it("keeps the way back when the open post's own row is pressed in the list", async () => {
    open("place:stats");
    await openYours("p1");
    open("post:p1");
    await settle();
    expect(q(".st-back")!.textContent).toBe("Stats");
    q(".st-back")!.click();
    await settle();
    expect(title()).toBe("Stats");
  });

  it("keeps the way back when the Admin Center draws its tabs again, and forgets it once the tab is gone", async () => {
    open("place:stats");
    await openYours("p1");
    await openYours("p2");
    stop();
    host.remove();
    mountTab();
    await settle();
    expect([area().value, q(".st-back")!.textContent]).toEqual(["Text of p2", "Post"]);
    for (let i = 0; i < 2; i++) {
      q(".st-back")!.click();
      await settle();
    }
    expect(title()).toBe("Stats");
    await openYours("p1");
    stop();
    await settle();
    host.remove();
    mountTab();
    await settle();
    open("post:p1");
    await settle();
    expect(q(".st-back")!.textContent).toBe("Calendar");
  });

  it("keeps its own line above an open stream when a banner is there", () => {
    const [, sel] = css.match(/\n(\.st\[data-place="streams"\][^\n{]*) \{ position: absolute/)!;
    const at = (banner: string) => {
      const box = document.createElement("div");
      box.innerHTML = `<div class="st" data-place="streams"><section class="st-stage"><div class="st-yp"></div><div class="ls" data-screen="stream">${banner}</div></section></div>`;
      document.body.append(box);
      const hit = box.querySelector(".st-yp")!.matches(sel!);
      box.remove();
      return hit;
    };
    expect([at(""), at('<div class="notice ls-banner"></div>'), at('<div class="ls-det"><div class="notice ls-banner"></div></div>')]).toEqual([true, false, true]);
  });

  it("leaves the open post alone when its own row is pressed", async () => {
    open("post:p1");
    await settle();
    await openYours("p1");
    expect([area().value, q(".st-back")!.textContent]).toEqual(["Text of p1", "Calendar"]);
  });

  it("asks before text that cannot be saved is left, and stays when he keeps it", async () => {
    open("post:p1");
    await settle();
    type("");
    await openYours("p2");
    expect([title(), q(".sv-ed-guard") !== null]).toEqual([P1, true]);
    button("Keep editing")!.click();
    await settle();
    expect(q(".sv-ed-guard")).toBeNull();
    await openYours("p2");
    button("Discard")!.click();
    await settle();
    expect(area().value).toBe("Text of p2");
  });

  it("keeps the words in New post while one of his posts is open", async () => {
    open("new");
    type("A half idea");
    await openYours("p1");
    q(".st-back")!.click();
    await settle();
    expect([title(), area().value]).toEqual(["New post", "A half idea"]);
  });

  it("shortens the day in a phone's head and reads it out in full", async () => {
    stop();
    host.remove();
    mountTab(420);
    await settle();
    const s = getSummary().social;
    const slots = [post("w1", 7, { asked: { at: new Date(NOW).toISOString(), topic: "A jar" } })];
    setSummarySocial({ ...s, view: { ...view(), slots } as never });
    request.mockImplementation(async () => ({ ok: true, status: 200, body: { ...slots[0], draft: { text: "Text of w1", topic: null, by: "auto", edited: false } } }));
    open("new");
    await openYours("w1");
    const head = q(".st-stage-t")!;
    expect([head.textContent, head.getAttribute("aria-label")]).toEqual(["Wed, Dec 30", "Post, Wednesday, Dec 30"]);
  });
});

describe("a deleted post", () => {
  const DELETE = "/v1/ae/social/delete";
  const shared = () => getSummary().social.view!;
  const yours_ = async (id: string) => {
    q(".st-yp-b")!.click();
    q(`.st-yp-pop [data-slot="${id}"]`)!.click();
    await settle();
  };
  const confirm = async () => {
    q('[data-k="delete"]')!.click();
    q('[data-k="delete-now"]')!.click();
    await settle();
  };
  /** Every post may be deleted, and the stage draws from the very view the tab has, as the card gives it. */
  const mountShared = async (width = 0) => {
    stop();
    host.remove();
    closeSocialView();
    resetParkedView();
    const plain = request.getMockImplementation() as (call: { path: string }) => Promise<{ body: object }>;
    request.mockImplementation(async (call: { path: string }) => {
      const answer = await plain(call);
      return call.path === "/v1/ae/social/slot" ? { ...answer, body: { ...answer.body, deletable: true } } : answer;
    });
    const one = view();
    setSummarySocial({ ...getSummary().social, view: one, mountStage: (stage) => openSocialView(context, one, null, (fresh) => refresh(fresh), undefined, undefined, stage) });
    mountTab(width);
    await settle();
  };

  it("is off the calendar, the list and Your posts at once, before the posts are read again", async () => {
    await mountShared();
    open("post:p1", ".st-stage");
    await settle();
    const read = holdRefresh();
    await confirm();
    expect(request.mock.calls.filter(([c]) => (c as { path: string }).path === DELETE)).toHaveLength(1);
    expect([calendarOpen(), q(".st-toast")!.textContent, shared().slots.some((s) => s.id === "p1")]).toEqual([true, "Post deleted.", false]);
    expect([...host.querySelectorAll('[data-open="post:p1"], [data-slot="p1"]')]).toEqual([]);
    read();
  });

  it.each([["place:stats", "Stats"], ["place:streams", "Streams"]])("goes back to %s, where it was opened from", async (from, name) => {
    await mountShared();
    open(from);
    await yours_("p2");
    await confirm();
    expect(title()).toBe(name);
  });

  it("goes back to the list on a phone, when it was opened there", async () => {
    await mountShared(420);
    open("post:p1");
    await settle();
    await confirm();
    expect([q(".st-stage")!.hidden, q(".st-rail")!.hidden]).toEqual([true, false]);
  });

  it("goes back past the other open posts, which look as if nothing was deleted", async () => {
    await mountShared();
    open("place:stats");
    for (const id of ["p2", "p1", "p2"]) await yours_(id); // Stats, p2, p1, and p2 again
    await confirm();
    expect(title()).toBe("Stats");
  });

  it("goes where the person pressed while it was being deleted", async () => {
    await mountShared();
    open("place:stats");
    await yours_("p1");
    const plain = request.getMockImplementation() as (call: { path: string }) => Promise<unknown>;
    let answer = (): void => undefined;
    request.mockImplementation(async (call: { path: string }) => {
      if (call.path === DELETE) await new Promise<void>((r) => (answer = r));
      return plain(call);
    });
    await confirm();
    open("place:comments");
    await settle();
    expect(area().value).toBe("Text of p1");
    answer();
    await settle();
    expect(title()).toBe("Comments");
  });

  it.each([["p2", "Stats", ["p1"]], ["p2", "Stats", ["p2", "p1"]]])("another post opened from Your posts meanwhile: Back skips the deleted one", async (next, name, opened) => {
    await mountShared();
    open("place:stats");
    for (const id of opened) await yours_(id);
    const plain = request.getMockImplementation() as (call: { path: string }) => Promise<unknown>;
    let answer = (): void => undefined;
    request.mockImplementation(async (call: { path: string }) => {
      if (call.path === DELETE) await new Promise<void>((r) => (answer = r));
      return plain(call);
    });
    await confirm();
    await yours_(next);
    expect(area().value).toBe("Text of p1");
    answer();
    await settle();
    expect([area().value, q(".st-back")!.textContent]).toEqual(["Text of p2", name]);
    q(".st-back")!.click();
    await settle();
    expect(title()).toBe(name);
  });

  it("opened from a list that does not know yet says so and goes back", async () => {
    await mountShared();
    request.mockImplementation(async () => ({ ok: false, status: 404, body: { error: { code: "not_found", message: "no such post" } } }));
    open("post:p1", ".st-stage");
    await settle();
    expect([calendarOpen(), q(".st-toast")!.textContent, q('[data-open="post:p1"]')]).toEqual([true, "This post was deleted.", null]);
  });

  it("does not come back with a read that began before the delete, only with one that began after it", () => {
    const before = deletedSoFar();
    noteDeleted("p1", null);
    expect(withoutDeleted(view(), before).slots.some((s) => s.id === "p1")).toBe(false);
    expect(withoutDeleted(view(), deletedSoFar()).slots.some((s) => s.id === "p1")).toBe(true);
  });
});
