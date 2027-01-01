// The video checks in the Social tab (2026-12-31): what a row and an open video say, the order of the reads, the ticks,
// the alerts, the older fold and the AE blog button of an HC video. Every title and name here is invented.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AeRequestError } from "../src/api";
import { REVEAL_CARD_EVENT } from "../src/cardNav";
import { oneRead } from "../src/oneRead";
import { REQUEST_TIMEOUT_MS } from "../src/requestTimeout";
import { mountSocialTab, REVIEW_POLL_MS } from "../src/social/tab";
import { resetSummary, setSummarySocial } from "../src/socialSummary";
import type { VideosAdapter } from "../src/videos/adapter";
import {
  ageWords, type CheckDetail, type CheckRow, checksOf, type ChecksList, checkWords, detailOf, footOf, heldUrl, type Job, jobUrl, jobWords, needOf, needSaid, olderMissing, olderWords, outWords, postFor, recentWords, sortOut, type Square, type State,
} from "../src/videos/checks";
import { adminChecksAdapter, type ChecksAdapter } from "../src/videos/checksAdmin";
import type { VideoRow } from "../src/videos/model";

const NOW = Date.parse("2026-12-31T20:00:00Z");
const squares = (over: Partial<Record<Square, State>> = {}): Record<Square, State> => ({ blog: "ok", chapters: "ok", captions: "ok", comment: "ok", studio: "ok", ...over });
const row = (over: Partial<CheckRow> = {}): CheckRow => ({ video: "abcDEF12345", channel: "ae", title: "How to fold <b>towels</b>", public_at: "2026-12-22T14:00:00Z", squares: squares(), open: 0, blog_slug: null, blog_waits: false, ...over });
const ok = { state: "ok" as const, note: "", n: null };
const open = { ...ok, state: "open" as const };
const at = { at: "2026-12-30T20:00:00Z" };
const detail = (over: Partial<CheckDetail> = {}): CheckDetail => ({ ...row(), checks: { lead: ok, links: { ...ok, n: 9 }, chapters: { ...ok, n: 8 }, captions: ok, playlist: ok, comment: ok }, ticks: { pinned: at, thumbnail: at, endscreen: at }, blog: null, ...over });
const post = (over: Partial<VideoRow> = {}): VideoRow => ({
  slug: "fold-towels", video: "abcDEF12345", channel: "ae", title: "How to fold towels", kind: "video", status: "draft", date: "2027-01-19", publish_at: "2027-01-19T14:00:00Z", credits: [], ai_voice: false, approvable: true, hold: null, page_url: null, pictures: {}, rev: 1, answer: null, waiting: true, ...over,
});
const list = (over: Partial<ChecksList> = {}): ChecksList => ({ read_at: "2026-12-31T19:00:00Z", stale: false, need: 0, coming: [], recent: [], held: { ae: 0, hc: 0 }, jobs: [], older: { count: 0, missing: 0 }, ...over });
const job = (over: Partial<Job> = {}): Job => ({ id: "cross", label: "Cross-posts", effect: "Two sites wait", state: "late", last_ok: "2026-12-31T14:00:00Z", url: null, ...over });
const flush = async () => {
  for (let i = 0; i < 12; i++) await Promise.resolve();
};

describe("a row", () => {
  it.each<[string, CheckRow, string]>([
    ["a waiting blog post first", row({ blog_waits: true, open: 3 }), "Approve post"],
    ["what is open", row({ open: 2 }), "2 open"],
    ["done once it is out", row(), "Done"],
    ["ready before", row({ public_at: "2027-01-05T14:00:00Z", squares: squares({ studio: "later" }) }), "Ready"],
    ["never done while something is not known", row({ squares: squares({ captions: "unknown" }) }), "Not known"],
    ["the same for a check with no square of its own", row({ unknown: true }), "Not known"],
    ["not done while the blog draft waits for its picture", row({ blog_slug: "fold-towels", squares: squares({ blog: "later" }) }), "Draft waits"],
  ])("says %s", (_name, of, word) => expect(checkWords(of, NOW).word).toBe(word));

  it("counts per channel, with a waiting post that has no row here", () => {
    const all = list({ need: 2, recent: [row({ open: 1 }), row({ video: "hcHCHC12345", channel: "hc", open: 2 }), row({ video: "doneDONE123" })] });
    expect([needOf(all, "all", []), needOf(all, "ae", []), needOf(all, "hc", [])]).toEqual([2, 1, 1]);
    expect(needOf({ ...all, need_by: { hc: 4 } }, "hc", [])).toBe(4);
    expect(needOf(all, "all", [post(), post({ slug: "old", video: "olderVID123" })])).toBe(3);
    expect(recentWords(all.recent)).toBe("2 of 3 still open");
  });

  it("says all done only when that is known of every row", () => {
    const said = (over: Partial<CheckRow>, need = 0) => needSaid(list({ need, recent: [row(over)] }), "all", [], NOW);
    expect(said({})).toEqual({ count: 0, words: "all done", sure: true });
    expect(said({ unknown: true })).toEqual({ count: 0, words: "nothing open", sure: false });
    expect(said({ squares: squares({ blog: "later" }) }).words).toBe("nothing open");
    expect(said({ open: 1, unknown: true }, 1).words).toBe("1 needs you");
    expect(needSaid(list({ recent: [row({ unknown: true })] }), "hc", [], NOW).words).toBe("all done");
  });

  it("offers a blog post only when both reads mean the same one", () => {
    const of = row({ blog_slug: "fold-towels", blog_waits: true, open: 1 });
    expect(postFor(of, [post()])?.slug).toBe("fold-towels");
    expect(postFor(of, [post({ video: "otherVID123" })])).toBeNull();
    expect(postFor(of, [post({ slug: "another" })])).toBeNull();
    expect(postFor(of, [post({ video: "" })])?.slug).toBe("fold-towels");
    expect(postFor(row(), [post({ video: "" })])).toBeNull();
    // Counted once, on its video's row, while the reads differ.
    expect(needOf(list({ need: 1, recent: [of] }), "all", [post({ video: "otherVID123" })])).toBe(1);
  });

  it("gives the older number for the channel, or none when it was not told", () => {
    const all = list({ older: { count: 30, missing: 20 } });
    expect(olderWords(olderMissing(all, "all"))).toBe("20 miss something. Never a reminder.");
    expect(olderWords(olderMissing(all, "hc"))).toBe("Never a reminder.");
    expect(olderWords(1)).toBe("1 misses something. Never a reminder.");
  });

  it("says from when old checks are, by itself too when no newer answer comes", () => {
    expect(ageWords(list(), "all", NOW)).toBeNull();
    expect(ageWords(list({ stale: true, read_at: "2026-12-30T14:00:00Z" }), "all", NOW)).toBe("These checks are from Wed Dec 30, 6 AM. Nothing newer came since.");
    expect(ageWords(list({ read_at: "2026-12-31T05:00:00Z" }), "all", NOW)).toContain("These checks are from");
    expect(ageWords(list(), "all", NOW, true)).toBe("The checks could not be read again. These checks are from 11 AM.");
    const kept = list({ kept_from: { hc: "2026-12-30T14:00:00Z" } });
    expect(ageWords(kept, "all", NOW)).toContain("HC could not be read lately");
    expect(ageWords(kept, "ae", NOW)).toBeNull();
  });

  it("takes no answer that is off or was never read", () => {
    for (const bad of [null, {}, { off: true }, { ...list(), read_at: null }]) expect(checksOf(bad)).toBeNull();
    expect(checksOf(list())).not.toBeNull();
    expect(detailOf({ video: detail() })?.video).toBe("abcDEF12345");
    expect(detailOf(detail())?.video).toBe("abcDEF12345");
    expect(detailOf({ ok: true })).toBeNull();
  });
});

describe("one video", () => {
  const keys = (of: CheckDetail, from: VideoRow | null = null) => sortOut(of, from, NOW).todo.map((item) => [item.key, item.act]);
  it("puts the blog post first, and offers the pin only once there is a comment", () => {
    const of = detail({ blog_waits: true, squares: squares({ blog: "open" }), checks: { ...detail().checks, captions: open, comment: open }, ticks: {} });
    expect(keys(of, post())).toEqual([["blog", "blog"], ["captions", "studio"], ["comment", "studio"], ["pinned", null], ["thumbnail", "thumbnail"], ["endscreen", "endscreen"]]);
    expect(keys(detail({ ticks: { thumbnail: at, endscreen: at } }))).toEqual([["pinned", "pinned"]]);
  });
  it("keeps what is not known out of both lists, and what comes later out of To do", () => {
    const sorted = sortOut(detail({ public_at: "2027-01-05T14:00:00Z", ticks: {}, checks: { ...detail().checks, captions: { ...ok, state: "unknown" }, comment: { ...ok, state: "later" } } }), null, NOW);
    expect(sorted.todo).toEqual([]);
    expect(sorted.unknown.map((item) => item.key)).toEqual(["captions"]);
    expect(sorted.later).toEqual(["First comment", "Pinned comment", "Thumbnail", "End screen"]);
    expect(sorted.done.map((item) => item.text)).toEqual(["First line answers the topic", "All 9 links work", "Chapters, 8 of them", "In its playlist", "Blog post, settled"]);
  });
  it("says of an answered blog post only what is so", () => {
    const answer = (what: "publish" | "skip", state: "queued" | "done" | "failed") => ({ id: "a_1", answer: what, credits: [], ai_voice: false, when: "now" as const, by: "reid", by_name: "Reid", at: "2026-12-31T19:00:00Z", state });
    const said = (over: Partial<VideoRow> | null) => sortOut(detail(), over && post({ waiting: false, ...over }), NOW).done.find((item) => item.key === "blog")!.text;
    const past = "2026-12-22T14:00:00Z";
    expect(said({ status: "live", publish_at: past })).toBe("Blog post is out");
    expect(said({ status: "live" })).toBe("Blog post is approved");
    for (const over of [{ status: "skipped" as const }, { answer: answer("skip", "queued") }, { answer: answer("skip", "done") }]) expect(said(over)).toBe("Blog post was skipped");
    expect(said({ answer: answer("publish", "done"), publish_at: past })).toBe("Blog post is approved");
    expect([said(null), said({})]).toEqual(["Blog post, settled", "Blog post, settled"]);
  });
  it("never puts a draft that waits for its picture under what comes once the video is out", () => {
    const of = detail({ blog_slug: "fold-towels", squares: squares({ blog: "later" }) });
    const sorted = sortOut(of, post({ waiting: false, hold: "no_picture" }), NOW);
    expect([sorted.unknown.map((item) => item.text), sorted.later]).toEqual([["Blog post: the draft waits for its page picture"], []]);
    expect(sortOut(of, null, NOW).unknown[0]!.text).toBe("Blog post: the draft cannot be approved yet");
    expect(sortOut(detail({ public_at: "2027-01-05T14:00:00Z", ticks: {}, squares: squares({ blog: "later" }) }), null, NOW).later[0]).toBe("Blog post");
  });
  it("says how long it is out", () => {
    expect(outWords(row(), NOW)).toBe("Out since Dec 22, 9 days");
    expect(outWords(row({ public_at: "2026-12-31T18:00:00Z" }), NOW)).toBe("Out since Dec 31");
    expect(outWords(row({ public_at: "2027-01-19T14:00:00Z" }), NOW)).toBe("Goes out Tue Jan 19, 6 AM");
  });
  it("offers the AE blog post under an HC video only, and follows it", () => {
    const hc = (over: Partial<CheckDetail> = {}) => footOf(detail({ channel: "hc", squares: squares({ blog: "none" }), ...over }), null, NOW);
    const blog = (state: "queued" | "sent" | "done" | "failed", note = "") => ({ id: "b_1", state, at: "2026-12-31T19:00:00Z", note });
    expect(footOf(detail(), null, NOW)).toBeNull();
    expect(hc()).toMatchObject({ ask: "Make an AE blog post" });
    expect(footOf(detail({ channel: "hc", squares: squares({ blog: "none" }) }), null, NOW, "Sample Channel")!.text).toBe("Sample Channel videos stay off the AE blog.");
    expect(hc({ public_at: "2027-01-05T14:00:00Z" })).toMatchObject({ off: true, text: expect.stringContaining("once the video is out") });
    expect([hc({ blog: blog("queued") })!.ask, hc({ blog: blog("sent") })!.ask, hc({ blog: blog("done") })!.ask]).toEqual([null, null, null]);
    expect(hc({ blog: blog("failed", "No transcript") })).toMatchObject({ ask: "Try again", tone: "err", text: expect.stringContaining("No transcript.") });
    expect(footOf(detail({ channel: "hc", blog_waits: true, blog_slug: "fold-towels", blog: blog("done") }), post(), NOW)).toMatchObject({ link: true, ask: null });
    expect(hc({ blog_slug: "fold-towels" })).toBeNull();
  });
  it("names a stopped job and opens only our own addresses", () => {
    expect(jobWords(job(), NOW)).toBe("Cross-posts: no run since 6 AM");
    expect(jobWords(job({ state: "failed", last_ok: null }), NOW)).toBe("Cross-posts: the last run failed");
    expect(jobUrl("https://github.com/analyticendeavors/omnigent-ae/actions/runs/12")).not.toBeNull();
    for (const bad of ["https://github.com/other/r/actions/runs/12", "javascript:alert(1)", null]) expect(jobUrl(bad)).toBeNull();
    expect(heldUrl(`UC${"a".repeat(22)}`)).toContain("studio.youtube.com/channel/UCa");
    expect(heldUrl("UC/../x")).toBeNull();
  });
});

describe("reading", () => {
  it("runs one at a time, and drops an answer that started before a change", async () => {
    const waiting: ((value: number) => void)[] = [];
    const landed: number[] = [];
    const read = vi.fn(() => new Promise<number>((resolve) => waiting.push(resolve)));
    const one = oneRead(read, (value) => landed.push(value), () => undefined);
    one.poll();
    one.poll();
    expect(read).toHaveBeenCalledTimes(1);
    one.renew();
    expect(read).toHaveBeenCalledTimes(1);
    waiting[0]!(1);
    await flush();
    expect(landed).toEqual([]);
    expect(read).toHaveBeenCalledTimes(2);
    waiting[1]!(2);
    await flush();
    expect(landed).toEqual([2]);
    one.poll();
    one.stop();
    waiting[2]!(3);
    await flush();
    expect(landed).toEqual([2]);
  });

  it("gives every call a time limit, and reads a 404 as no checks", async () => {
    vi.useFakeTimers();
    const hung = adminChecksAdapter({ server: { request: () => new Promise(() => undefined) } } as unknown as ExtensionContext);
    const said = Promise.all([hung.list(), hung.read("a"), hung.jobs(), hung.older(1, "all"), hung.tick("a", "pinned", true)].map((call) => call.then(() => "answer", (error: Error) => error.name)));
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS + 1);
    expect(await said).toEqual(Array(5).fill("RequestTimeout"));
    vi.useRealTimers();
    const calls: { path: string; body?: unknown }[] = [];
    const none = adminChecksAdapter({ server: { request: async (call: { path: string }) => (calls.push(call), { ok: false, status: 404, body: {} }) } } as unknown as ExtensionContext);
    expect([await none.list(), await none.read("a/b")]).toEqual([null, null]);
    await none.older(2, "hc").catch(() => undefined);
    expect(calls.map((call) => call.path)).toEqual(["/v1/ae/videos/checks", "/v1/ae/videos/checks/a%2Fb", "/v1/ae/videos/checks/older?page=2&channel=hc"]);
  });
});

const VIEW = { rules: { tz: "America/Los_Angeles", gap_days: 7 }, tools: [], uploads_meta: {}, gaps: {}, slots: [], slot_count: 0, truncated: false, score: { week_posted: 0, week_target: 3, on_time_pct: 0, streak: 0, first_week: false, on_pace: true, promoted: 0, promoted_of: 0, missed: 0, unposted_total: 0 } };

describe("the Social tab", () => {
  let host: HTMLElement;
  let stop: (() => void) | null = null;
  const $ = <T extends HTMLElement>(query: string) => host.querySelector<T>(query)!;
  const press = (query: string) => $(query).click();
  const text = (query: string) => $(query).textContent ?? "";
  const videosFake = (rows: VideoRow[] = []): VideosAdapter => ({ other: "Steve", list: async () => ({ videos: rows }), read: async () => rows[0]!, answer: async () => rows[0]!, picture: async () => "", describe: String, conflict: () => null, status: () => null });
  const fake = (over: Partial<ChecksAdapter> = {}): ChecksAdapter => ({
    list: vi.fn(async () => list({ need: 1, recent: [row({ open: 1 })] })), older: vi.fn(async () => ({ videos: [] })), jobs: vi.fn(async () => []), read: vi.fn(async () => detail()), tick: vi.fn(async () => detail()), blog: vi.fn(async () => detail()), draft: vi.fn(async () => detail()), undoDraft: vi.fn(async () => detail()),
    thumb: async () => "", describe: String, status: (error) => (error instanceof AeRequestError ? error.status : null), conflict: () => null, ...over,
  });
  const mount = async (checks: ChecksAdapter, rows: VideoRow[] = [], board = document.createElement("div")) => {
    stop = mountSocialTab(host, { context: null, needs: document.createElement("div"), board, now: () => NOW, readReviews: async () => null, videos: videosFake(rows), checks });
    await vi.advanceTimersByTimeAsync(0);
    press('[data-open="place:videos"]');
  };
  const poll = () => vi.advanceTimersByTimeAsync(REVIEW_POLL_MS);
  beforeEach(() => {
    vi.useFakeTimers();
    host = document.createElement("div");
    Object.defineProperty(host, "clientWidth", { configurable: true, value: 1200 });
    document.body.append(host);
  });
  afterEach(() => {
    stop?.();
    stop = null;
    host.remove();
    resetSummary();
    vi.useRealTimers();
  });

  it("groups the rows, names each square, and sets every title as text", async () => {
    await mount(fake({ list: async () => list({ need: 1, coming: [row({ video: "comeCOME123", public_at: "2027-01-19T14:00:00Z" })], recent: [row({ open: 1, squares: squares({ blog: "none", captions: "unknown", studio: "open" }) })] }) }));
    expect([...host.querySelectorAll(".vc .vc-g")].map((n) => n.textContent)).toEqual(["Coming up1 video", "Out in the last 30 days1 of 1 still open"]);
    const steps = host.querySelectorAll('.vc [data-open="check:abcDEF12345"] .ls-steps')[0]!;
    expect(steps.getAttribute("aria-label")).toBe("Blog post not needed, Chapters done, Captions not known, First comment done, Studio open");
    expect([...steps.children].map((n) => n.className)).toEqual(["ls-st is-na", "ls-st is-ok", "ls-st is-unk", "ls-st is-ok", "ls-st is-due"]);
    expect(host.querySelector(".vc .vp-n b")).toBeNull();
    expect(text('[data-open="place:videos"]')).toContain("1 needs you");
    // All is well: no line about jobs or held comments.
    expect(host.querySelector(".vc-al")).toBeNull();
  });

  it("shows the blog posts alone while the server has no checks, and the checks once it has", async () => {
    const answers: (ChecksList | null)[] = [null];
    await mount(fake({ list: async () => answers[0]! }), [post()]);
    expect(text(".vp-key")).not.toContain("Studio");
    expect($(".vp-rows [data-open]").dataset.open).toBe("video:fold-towels");
    answers[0] = list({ need: 1, recent: [row({ open: 1 })] });
    await poll();
    expect($('.vc [data-open="check:abcDEF12345"]')).not.toBeNull();
  });

  it("goes from the video to its blog post and back, with the focus on the way", async () => {
    const of = { blog_waits: true, blog_slug: "fold-towels", open: 1, squares: squares({ blog: "open" as const }) };
    await mount(fake({ list: async () => list({ need: 1, recent: [row(of)] }), read: async () => detail(of) }), [post()]);
    press('.vc [data-open="check:abcDEF12345"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(text(".vc-td")).toContain("Approve the blog post");
    press('[data-open="check-blog"]');
    expect([text(".st-stage-t"), text(".st-back")]).toEqual(["Blog post", "Video"]);
    expect([$(".vp-two").hidden, $(".vc-v").hidden]).toEqual([false, true]);
    press(".st-back");
    expect([$(".vp-two").hidden, $(".vc-v").hidden]).toEqual([true, false]);
    expect((document.activeElement as HTMLElement).dataset.open).toBe("check-blog");
    press(".st-back");
    expect((document.activeElement as HTMLElement).dataset.open).toBe("check:abcDEF12345");
    // The left list's own item still opens the post at once.
    press('.st-rail [data-open="video:fold-towels"]');
    expect(text(".st-back")).toBe("Videos");
  });

  it("saves a tick once, moves it, and never lets a read from before put it back", async () => {
    const without = detail({ ticks: { thumbnail: at, endscreen: at }, open: 1 });
    let slow: ((value: CheckDetail) => void) | null = null;
    const read = vi.fn(async () => without);
    const tick = vi.fn(async () => detail());
    await mount(fake({ read, tick }));
    press('.vc [data-open="check:abcDEF12345"]');
    await vi.advanceTimersByTimeAsync(0);
    read.mockImplementationOnce(() => new Promise((resolve) => (slow = resolve)));
    await poll();
    const button = $('[data-focus-key="do:pinned"]');
    expect(button.textContent).toBe("I pinned it");
    read.mockImplementation(async () => detail());
    button.focus();
    button.click();
    $('[data-focus-key="do:pinned"]').click();
    await vi.advanceTimersByTimeAsync(0);
    expect(tick.mock.calls).toEqual([["abcDEF12345", "pinned", true]]);
    slow!(without);
    await vi.advanceTimersByTimeAsync(0);
    expect(host.querySelector(".vc-td")).toBeNull();
    expect(text(".vc-dn")).toContain("Pinned comment, confirmed by you");
    expect(document.activeElement?.textContent).toBe("To do");
    press('[data-focus-key="undo:pinned"]');
    expect(tick.mock.lastCall).toEqual(["abcDEF12345", "pinned", false]);
  });

  it("says a tick was not saved, but not when the server holds it after all", async () => {
    const without = detail({ ticks: { thumbnail: at, endscreen: at } });
    const read = vi.fn(async () => without);
    await mount(fake({ read, tick: vi.fn().mockRejectedValue(new Error("no answer")) }));
    press('.vc [data-open="check:abcDEF12345"]');
    await vi.advanceTimersByTimeAsync(0);
    press('[data-focus-key="do:pinned"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(text('[role="alert"].vp-note')).toContain("Could not save");
    // The read after it fails too: nobody knows, until a read lands.
    read.mockRejectedValueOnce(new Error("no")).mockRejectedValueOnce(new Error("no"));
    press('[data-focus-key="do:pinned"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(text('[role="alert"].vp-note')).toContain("may or may not have gone through");
    await poll();
    expect(host.querySelector(".vc-body .vp-note")).toBeNull();
    read.mockImplementation(async () => detail());
    press('[data-focus-key="do:pinned"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(host.querySelector(".vc-body .vp-note")).toBeNull();
    expect(host.querySelector(".vc-td")).toBeNull();
  });

  it("takes the video out of a 409, and says how it stands now only with that", async () => {
    const without = detail({ ticks: { thumbnail: at, endscreen: at } });
    const refused = new AeRequestError(409, { error: { code: "conflict", message: "No." }, state: detail() });
    const admin = adminChecksAdapter({ server: { request: async () => ({ ok: true, status: 200, body: {} }) } } as unknown as ExtensionContext);
    expect(admin.conflict(refused)?.video).toBe("abcDEF12345");
    for (const other of [new AeRequestError(500, { state: detail() }), new AeRequestError(409, {}), new Error("no")]) expect(admin.conflict(other)).toBeNull();
    const read = vi.fn(async () => without);
    const tick = vi.fn().mockRejectedValue(refused);
    await mount(fake({ read, tick, conflict: admin.conflict }));
    press('.vc [data-open="check:abcDEF12345"]');
    await vi.advanceTimersByTimeAsync(0);
    read.mockImplementation(() => new Promise(() => undefined));
    press('[data-focus-key="do:pinned"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(text(".vc-body .vp-note")).toBe("The video changed meanwhile. This is how it stands now.");
    expect(host.querySelector(".vc-td")).toBeNull();
    expect(read).toHaveBeenCalledTimes(2); // read again behind it
  });

  it("claims nothing after a 409 that brought no video", async () => {
    const read = vi.fn(async () => detail({ ticks: { thumbnail: at, endscreen: at } }));
    await mount(fake({ read, tick: vi.fn().mockRejectedValue(new AeRequestError(409, {})) }));
    press('.vc [data-open="check:abcDEF12345"]');
    await vi.advanceTimersByTimeAsync(0);
    read.mockRejectedValueOnce(new Error("no"));
    press('[data-focus-key="do:pinned"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(text(".vc-body .vp-note")).toBe("The video changed meanwhile, so nothing was saved.");
  });

  it("keeps a save under way per video while the person moves around, and asks nothing twice", async () => {
    const hc = { channel: "hc" as const, squares: squares({ blog: "none" as const }) };
    const other = { video: "otherVID123", title: "Another one" };
    let answer: ((value: CheckDetail) => void) | null = null;
    const blog = vi.fn(() => new Promise<CheckDetail>((resolve) => (answer = resolve)));
    const read = vi.fn(async (video: string) => (video === other.video ? detail(other) : detail(hc)));
    await mount(fake({ list: async () => list({ recent: [row(hc), row(other)] }), read, blog }));
    press('.vc [data-open="check:abcDEF12345"]');
    await vi.advanceTimersByTimeAsync(0);
    press(".vc-foot .btn");
    press(".st-back");
    press('.vc [data-open="check:otherVID123"]');
    await vi.advanceTimersByTimeAsync(0);
    expect($('[data-focus-key="undo:pinned"]').getAttribute("aria-disabled")).toBeNull();
    press(".st-back");
    press('.vc [data-open="check:abcDEF12345"]');
    await vi.advanceTimersByTimeAsync(0);
    expect([text(".vc-foot .btn"), $(".vc-foot .btn").getAttribute("aria-busy")]).toEqual(["Asking", "true"]);
    press(".vc-foot .btn");
    expect(blog).toHaveBeenCalledTimes(1);
    const asked = detail({ ...hc, blog: { id: "b_1", state: "queued", at: "2026-12-31T19:00:00Z" } });
    read.mockImplementation(async () => asked);
    answer!(asked);
    await vi.advanceTimersByTimeAsync(0);
    expect(text(".vc-foot")).toContain("is asked for");
  });

  it("tells of a save that failed while another video was open", async () => {
    let refuse: ((error: Error) => void) | null = null;
    const other = { video: "otherVID123", title: "Another one" };
    const read = async (video: string) => detail(video === other.video ? other : { ticks: { thumbnail: at, endscreen: at } });
    await mount(fake({ list: async () => list({ recent: [row({ open: 1 }), row(other)] }), read, tick: () => new Promise((_, reject) => (refuse = reject)) }));
    press('.vc [data-open="check:abcDEF12345"]');
    await vi.advanceTimersByTimeAsync(0);
    press('[data-focus-key="do:pinned"]');
    press(".st-back");
    press('.vc [data-open="check:otherVID123"]');
    refuse!(new Error("no answer"));
    await vi.advanceTimersByTimeAsync(0);
    expect(host.querySelector(".vc-body .vp-note")).toBeNull();
    press(".st-back");
    press('.vc [data-open="check:abcDEF12345"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(text(".vc-body .vp-note")).toContain("Could not save");
  });

  it("puts the empty box back when the video has no thumbnail any more", async () => {
    const read = vi.fn(async () => detail({ thumb: { sha256: "aa", bytes: 9, w: 480, h: 270 } }));
    await mount(fake({ read, thumb: async () => "blob:x" }));
    press('.vc [data-open="check:abcDEF12345"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(host.querySelector(".vc-th img")).not.toBeNull();
    read.mockImplementation(async () => detail({ thumb: null }));
    await poll();
    expect([host.querySelector(".vc-th img"), host.querySelectorAll(".vc-th svg").length]).toEqual([null, 1]);
  });

  it("says when the checks could not be read again, from when they are, and tries again", async () => {
    const answers = vi.fn(async (): Promise<ChecksList | null> => list({ recent: [row()] }));
    await mount(fake({ list: answers }));
    expect(host.querySelector(".vc-again")).toBeNull();
    answers.mockRejectedValue(new Error("no"));
    await poll();
    expect(text(".vc-again .vc-age")).toBe("The checks could not be read again. These checks are from 11 AM.");
    expect(host.querySelectorAll(".vc .vp-row")).toHaveLength(1);
    press(".vc-again button");
    expect(text(".vc-again button")).toBe("Reading");
    await vi.advanceTimersByTimeAsync(0);
    expect(text(".vc-again button")).toBe("Try again");
    answers.mockImplementation(async () => list({ recent: [row()] }));
    press(".vc-again button");
    await vi.advanceTimersByTimeAsync(0);
    expect(host.querySelector(".vc-again")).toBeNull();
  });

  it("lets go of the open video when a card is opened from elsewhere", async () => {
    const board = document.createElement("div");
    await mount(fake(), [], board);
    press('.vc [data-open="check:abcDEF12345"]');
    await vi.advanceTimersByTimeAsync(0);
    board.dispatchEvent(new CustomEvent(REVEAL_CARD_EVENT, { detail: "social" }));
    // The channel switch closes an open video of the other channel, which would lead back to the videos.
    press('[data-open="filter:hc"]');
    expect($('.st-place[data-place="posts"]').hidden).toBe(false);
  });

  it("asks once for the AE blog post and says what happens", async () => {
    const hc = { channel: "hc" as const, squares: squares({ blog: "none" as const }) };
    const asked = detail({ ...hc, blog: { id: "b_1", state: "queued", at: "2026-12-31T19:00:00Z" } });
    const blog = vi.fn(async () => asked);
    const read = vi.fn(async () => detail(hc));
    await mount(fake({ list: async () => list({ recent: [row(hc)] }), read, blog }));
    press('.vc [data-open="check:abcDEF12345"]');
    await vi.advanceTimersByTimeAsync(0);
    read.mockImplementation(async () => asked);
    press(".vc-foot .btn");
    await vi.advanceTimersByTimeAsync(0);
    expect(blog).toHaveBeenCalledTimes(1);
    expect(text(".vc-foot")).toContain("is asked for");
    expect(host.querySelector(".vc-foot .btn")).toBeNull();
    // The other channel closes it.
    press('[data-open="filter:ae"]');
    expect($(".vc-v").hidden).toBe(true);
    expect(text(".vc")).toContain("No videos here");
  });

  it("reads the older page only when the fold opens, and keeps the fold and the focus over a refresh", async () => {
    const older = vi.fn(async (page: number) => ({ videos: [row({ video: `older00000${page}`, open: 2 })], page, pages: 2 }));
    let need = 1;
    await mount(fake({ list: async () => list({ need: need++, recent: [row({ open: 1 })], older: { count: 30, missing: 2 } }), older }));
    expect(older).not.toHaveBeenCalled();
    press(".vc-fold");
    await vi.advanceTimersByTimeAsync(0);
    expect(host.querySelectorAll(".vc-older .vp-row")).toHaveLength(1);
    $(".vc-more").focus();
    press(".vc-more");
    await vi.advanceTimersByTimeAsync(0);
    expect((document.activeElement as HTMLElement).dataset.open).toBe("check:older000002");
    await poll();
    expect($(".vc-fold").getAttribute("aria-expanded")).toBe("true");
    expect((document.activeElement as HTMLElement).dataset.open).toBe("check:older000002");
    expect(older.mock.calls.map(([page]) => page)).toEqual([1, 1, 2]);
  });

  it("reads the open fold again after a tick, and brings the older row back into view", async () => {
    const done = new Set<string>();
    const all = [row({ video: "older000001", open: 1 }), row({ video: "older000002", open: 1 })];
    const older = vi.fn(async () => ({ videos: all.filter((one) => !done.has(one.video)) }));
    const of = (video: string) => detail({ video, ticks: done.has(video) ? undefined : { thumbnail: at, endscreen: at } });
    const read = vi.fn(async (video: string) => of(video));
    const tick = vi.fn(async (video: string) => (done.add(video), detail({ video })));
    await mount(fake({ list: async () => list({ older: { count: 30, missing: 2 } }), older, read, tick }));
    press(".vc-fold");
    await vi.advanceTimersByTimeAsync(0);
    press('[data-open="check:older000002"]');
    await vi.advanceTimersByTimeAsync(0);
    const seen: unknown[] = [];
    HTMLElement.prototype.scrollIntoView = function (this: HTMLElement, how?: unknown) {
      seen.push([this.dataset.open, how]);
    };
    press(".st-back");
    delete (HTMLElement.prototype as Partial<HTMLElement>).scrollIntoView;
    expect(seen).toContainEqual(["check:older000002", { block: "nearest" }]);
    press('[data-open="check:older000001"]');
    await vi.advanceTimersByTimeAsync(0);
    const reads = older.mock.calls.length;
    press('[data-focus-key="do:pinned"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(older).toHaveBeenCalledTimes(reads + 1);
    press(".st-back");
    expect([...host.querySelectorAll<HTMLElement>(".vc-older .vp-row")].map((node) => node.dataset.open)).toEqual(["check:older000002"]);
  });

  it("names the links that leave, each with what it is about", async () => {
    const url = "https://github.com/analyticendeavors/omnigent-ae/actions/runs/12";
    const failed = detail({ channel: "hc", squares: squares({ blog: "none" }), blog: { id: "b_1", state: "failed", at: "2026-12-31T19:00:00Z", run_url: url } });
    await mount(fake({ list: async () => list({ held: { ae: 3, hc: 1 }, recent: [row({ channel: "hc" })] }), jobs: async () => [job({ url })], read: async () => failed }));
    setSummarySocial({ view: { ...VIEW, channel_ids: { ae: `UC${"a".repeat(22)}`, hc: `UC${"b".repeat(22)}` } } } as never);
    const names = (query: string) => [...host.querySelectorAll(query)].map((node) => node.getAttribute("aria-label"));
    expect(names(".vc-al.is-held a")).toEqual(["Open Studio: held comments on AE", "Open Studio: held comments on HC"]);
    press('.vc [data-open="check:abcDEF12345"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(names(".vc-foot a")).toEqual(["Open the run: AE blog post"]);
    press('[data-open="place:settings"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(names(".vc-job a")).toEqual(["Open the run: Cross-posts"]);
  });

  it("shows a line only while something is wrong, and leads to every job in Settings and back", async () => {
    const jobs = vi.fn(async () => [job(), job({ id: "b", label: "Shorts report", state: "ok" })]);
    await mount(fake({ list: async () => list({ jobs: [job()], held: { ae: 3, hc: 1 }, recent: [row()] }), jobs }));
    expect([...host.querySelectorAll(".vc-al b")].map((n) => n.textContent)).toEqual(["Cross-posts: no run since 6 AM", "AEYouTube holds 3 comments", "HCYouTube holds 1 comment"]);
    press('[data-open="filter:hc"]');
    expect(host.querySelectorAll(".vc-al")).toHaveLength(2);
    expect(jobs).not.toHaveBeenCalled();
    press(".vc-al button");
    await vi.advanceTimersByTimeAsync(0);
    expect([$(".vc-jobs").hidden, host.querySelectorAll(".vc-job").length, text(".st-back")]).toEqual([false, 2, "Videos"]);
    expect(document.activeElement?.textContent).toBe("Jobs around the videos");
    press(".st-back");
    expect($(".vc-jobs").hidden).toBe(true);
    expect((document.activeElement as HTMLElement).dataset.open).toBe("job:cross");
  });
});
