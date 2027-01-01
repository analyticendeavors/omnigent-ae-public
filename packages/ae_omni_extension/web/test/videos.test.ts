// The Videos place and the blog post approval (2026-12-31): what a row says, the times, the two adapters, the post's
// choices and answers, and the co-host's strip. Every name here is invented.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, describe, expect, it, vi } from "vitest";
import { REQUEST_TIMEOUT_MS } from "../src/requestTimeout";
import { FileMoved } from "../src/shortsReview/adapter";
import { type RailSources, railGroups } from "../src/social/model";
import { mountSocialTab, REVIEW_POLL_MS } from "../src/social/tab";
import { resetSummary } from "../src/socialSummary";
import { streamsVideosAdapter } from "../src/streams/videosAdapter";
import { POLL_MS, startStreamsPage } from "../src/streamsSite";
import type { VideosAdapter } from "../src/videos/adapter";
import { adminVideosAdapter } from "../src/videos/admin";
import {
  type Answer, approveLabel, canOpen, choiceOf, conflictRow, listOf, dayTime, pacificInput, pacificMs, pagePicture, pageUrl, peopleOf, rowWords, runUrl, toggleCredit, type VideoRow, type VideosList, videosGroup, whenBody, whenProblem, withRow,
} from "../src/videos/model";
import { createPost } from "../src/videos/post";
import css from "../src/videos/videos.css?raw";

const ADA = "Ada Sample";
const GRACE = "Grace Sample";
const PEOPLE = [ADA, GRACE];
const NOW = Date.parse("2026-12-31T20:00:00Z");
const picture = { sha256: "aa", bytes: 9, w: 1100, h: 2200 };
const row = (over: Partial<VideoRow> = {}): VideoRow => ({
  slug: "fold-towels", video: "abcDEF12345", channel: "ae", title: "How to fold <b>towels</b>", kind: "video", status: "draft", date: "2027-01-19", publish_at: "2027-01-19T14:00:00Z",
  credits: [ADA], ai_voice: false, approvable: true, hold: null, page_url: "https://analyticendeavors.github.io/website_content/x.html", pictures: { wide: picture, thumb: picture }, rev: 3, answer: null, waiting: true, ...over,
});
const answer = (over: Partial<Answer> = {}): Answer => ({ id: "a_1", answer: "publish", credits: [GRACE], ai_voice: false, when: "video", by: "steve", by_name: "Steve", at: "2026-12-31T19:00:00Z", state: "queued", note: null, run_url: null, ...over });
const answered = (over: Partial<Answer> = {}, more: Partial<VideoRow> = {}): VideoRow => row({ rev: 4, waiting: over.state === "failed", answer: answer(over), ...more });
const flush = async () => {
  for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
};

describe("a row's words", () => {
  it.each<[string, VideoRow, string, string | null]>([
    ["waits", row(), "Approve post", "due"],
    ["queued", answered(), "Sending", "ok"],
    ["sent", answered({ state: "sent" }), "Sending", "ok"],
    ["failed", answered({ state: "failed" }), "Failed", "late"],
    ["done, still to come", answered({ state: "done" }), "Ready", "ok"],
    ["done, gone out now", answered({ state: "done", when: "now" }), "Out", "ok"],
    ["skipped", answered({ answer: "skip", state: "done" }), "Skipped", null],
    ["on hold", row({ waiting: false, hold: "no_picture" }), "No picture yet", "due"],
    ["answered, live on the website but not yet for readers", answered({ state: "sent" }, { status: "live" }), "Sending", "ok"],
    ["skip on its way, gone from the website", answered({ answer: "skip", state: "queued" }, { status: "skipped" }), "Sending", null],
    ["live, to come", row({ status: "live", waiting: false }), "Ready", "ok"],
    ["live, out", row({ status: "live", waiting: false, publish_at: "2026-12-10T14:00:00Z" }), "Out", "ok"],
    ["live, no time", row({ status: "live", waiting: false, publish_at: null, date: "2026-12-10" }), "Out", "ok"],
  ])("%s", (_name, of, word, square) => {
    expect(rowWords(of, NOW)).toMatchObject({ word, square });
  });

  it("opens what waits, was answered or is on hold", () => {
    expect([row(), answered(), row({ waiting: false, hold: "no_picture" }), row({ status: "live", waiting: false })].map(canOpen)).toEqual([true, true, true, false]);
  });

  it("takes only its own addresses", () => {
    expect(pageUrl("https://analyticendeavors.com/a")).toBe("https://analyticendeavors.com/a");
    for (const bad of ["http://analyticendeavors.com/a", "https://analyticendeavors.com.example.com/", "javascript:alert(1)", null]) expect(pageUrl(bad)).toBeNull();
    expect(runUrl("https://github.com/other/website_content/actions/runs/12")).toBeNull();
    expect(pagePicture(row(), true)).toBe("wide");
    expect(pagePicture(row({ pictures: {} }), true)).toBeNull();
  });
});

describe("the left list's heading", () => {
  const list = (videos: VideoRow[]) => ({ videos });
  const group = (videos: VideoRow[], filter: "all" | "ae" | "hc" = "all") => videosGroup(list(videos), false, filter, 5, "held")!;
  it("counts what waits, follows the channel and says when all is approved", () => {
    expect(group([row()])).toMatchObject({ status: "1 needs you", tone: "due", items: [{ when: "Jan 19", ref: { type: "video", slug: "fold-towels" } }] });
    expect(group([row(), row({ slug: "b", channel: "hc" })]).status).toBe("2 need you");
    expect(group([row(), row({ slug: "b", channel: "hc" })], "hc").items).toHaveLength(1);
    expect(group([answered({ state: "failed" })]).tone).toBe("late");
    expect(group([answered()])).toMatchObject({ status: "all approved", tone: "ok", items: [] });
    expect(group([row({ waiting: false, hold: "no_picture" })]).status).toBe("1 on hold");
  });
  it("stands between Posts and Streams, and is not there while the card is off", () => {
    const base = { view: null, streams: null, shorts: null, reviews: null, comments: null, errors: { social: null, streams: null, shorts: null, comments: null } } as RailSources;
    expect(railGroups({ ...base, videos: list([row()]) }, NOW, "all").map((g) => g.place)).toEqual(["posts", "videos", "streams", "shorts", "comments", "stats"]);
    expect(railGroups({ ...base, videos: null }, NOW, "all").map((g) => g.place)).not.toContain("videos");
    expect(videosGroup(null, true, "all", 5, "held")).toMatchObject({ status: "not read" });
    expect(videosGroup(list([row()]), true, "all", 5, "held")).toMatchObject({ status: "1 needs you", error: "held", held: true });
  });
  it("reads the card-off answer and a 409's row", () => {
    expect(listOf({ off: true, card: "videos" })).toBeNull();
    expect(listOf({ videos: [] })).toEqual({ videos: [] });
    expect(conflictRow({ state: row() })?.slug).toBe("fold-towels");
    expect(conflictRow({ error: {} })).toBeNull();
  });
});

describe("Pacific time and the choices", () => {
  it("reads a Pacific clock in winter, in summer and across a change", () => {
    expect(pacificInput(Date.parse("2027-01-19T14:00:00Z"))).toBe("2027-01-19T06:00");
    expect(pacificMs("2027-01-19T06:00")).toBe(Date.parse("2027-01-19T14:00:00Z"));
    expect(pacificMs("2027-07-01T06:00")).toBe(Date.parse("2027-07-01T13:00:00Z"));
    expect(pacificMs("2027-03-14T01:30")).toBe(Date.parse("2027-03-14T09:30:00Z"));
    expect(pacificMs("2027-03-14T03:30")).toBe(Date.parse("2027-03-14T10:30:00Z"));
    expect(pacificMs("2027-03-14T02:30")).toBeNull(); // spring skips this hour
    expect(pacificMs("")).toBeNull();
  });
  it("takes the first of the hour that comes twice in November, and says so", () => {
    const first = Date.parse("2027-11-07T08:30:00Z");
    expect(pacificMs("2027-11-07T01:30")).toBe(first);
    expect(dayTime(first)).toMatch(/1:30 AM PDT$/);
    expect([dayTime(first - 3_600_000), dayTime(first + 3_600_000), dayTime(first + 7_200_000)].join()).not.toContain("PDT");
  });
  it("lets both be on, and AI voice turns both off", () => {
    let c = choiceOf(row({ credits: [GRACE] }), NOW);
    c = toggleCredit(c, ADA, PEOPLE);
    expect(c.credits).toEqual([ADA, GRACE]);
    c = toggleCredit(c, "ai", PEOPLE);
    expect(c).toMatchObject({ ai: true, credits: [] });
    expect(toggleCredit(c, GRACE, PEOPLE)).toMatchObject({ ai: false, credits: [GRACE] });
  });
  it("takes the names from the server, else from the rows", () => {
    expect(peopleOf({ people: PEOPLE, videos: [] })).toEqual(PEOPLE);
    expect(peopleOf({ videos: [row({ credits: [GRACE] }), row()] })).toEqual(PEOPLE);
  });
  it("names the day on the button and refuses a time that cannot be", () => {
    const c = choiceOf(row(), NOW);
    expect(approveLabel(c, row(), NOW)).toBe("Approve for Jan 19");
    expect(approveLabel({ ...c, when: "now" }, row(), NOW)).toBe("Approve to go out now");
    expect(approveLabel(c, row({ publish_at: "2026-12-01T14:00:00Z" }), NOW)).toBe("Approve to go out now");
    expect(approveLabel(c, row({ publish_at: null }), NOW)).toBe("Approve");
    const at = { ...c, when: "at" as const, at: "2027-01-22T06:00" };
    expect(approveLabel(at, row(), NOW)).toBe("Approve for Jan 22");
    expect(whenBody(at)).toBe("2027-01-22T14:00:00.000Z");
    expect(whenProblem(at, NOW)).toBeNull();
    expect(whenProblem({ ...at, at: "" }, NOW)).toMatch(/Pick a date/);
    expect(whenProblem({ ...at, at: "2026-12-30T06:00" }, NOW)).toMatch(/still to come/);
    expect(whenProblem({ ...at, at: "2028-12-30T06:00" }, NOW)).toMatch(/400 days/);
  });
  it("starts a failed answer from what was chosen then", () => {
    expect(choiceOf(answered({ state: "failed", when: "2027-01-22T14:00:00Z" }), NOW)).toMatchObject({ credits: [GRACE], when: "at", at: "2027-01-22T06:00" });
  });
  it("goes with the video again when the time picked then has passed, and never promises a time it refuses", () => {
    const late = answered({ state: "failed", when: "2026-12-30T14:00:00Z" });
    const c = choiceOf(late, NOW);
    expect(c).toMatchObject({ when: "video", at: "2027-01-19T06:00" });
    expect([approveLabel(c, late, NOW), whenProblem(c, NOW)]).toEqual(["Approve for Jan 19", null]);
    expect(approveLabel({ ...c, when: "at", at: "2026-12-30T06:00" }, late, NOW)).toBe("Approve");
  });
  it("never puts an older row over a newer one", () => {
    expect(withRow({ videos: [row({ rev: 5 })] }, row({ rev: 4 })).videos[0]!.rev).toBe(5);
    expect(withRow({ videos: [row({ rev: 5 })] }, row({ rev: 6 })).videos[0]!.rev).toBe(6);
  });
});

function fake(over: Partial<VideosAdapter> = {}): VideosAdapter {
  return {
    other: "Steve", list: vi.fn(async () => ({ videos: [row()] })), read: vi.fn(async () => row()), answer: vi.fn(async () => answered({ by_name: "Reid" })), picture: vi.fn(async () => "blob:x"),
    describe: (e) => (e as Error).message, conflict: () => null, status: (e) => (e as { status?: number }).status ?? null, ...over,
  };
}
const button = (root: ParentNode, words: string) => [...root.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === words)!;

describe("one post", () => {
  afterEach(() => document.body.replaceChildren());
  function open(adapter: VideosAdapter, of = row()) {
    const onRow = vi.fn();
    const post = createPost({ adapter, now: () => NOW, onRow });
    document.body.append(post.root);
    post.show(of, PEOPLE);
    return { post, root: post.root, onRow };
  }

  it("sends who made it and when, and shows who answered", async () => {
    const adapter = fake();
    const { root, onRow } = open(adapter);
    button(root, "Grace").click();
    button(root, "Change").click();
    root.querySelector<HTMLInputElement>('input[value="now"]')!.click();
    button(root, "Approve to go out now").click();
    await flush();
    expect(adapter.answer).toHaveBeenCalledWith("fold-towels", { rev: 3, answer: "publish", credits: [ADA, GRACE], ai_voice: false, when: "now" });
    expect(onRow).toHaveBeenCalledTimes(1);
    expect(root.querySelector(".vp-ans")!.textContent).toContain("Reid approved it");
    expect(root.querySelector(".vp-ans")!.textContent).toContain("Sending to the website");
    expect(button(root, "Skip")).toBeUndefined();
  });

  it("says what the post will name with nobody picked", () => {
    const { root } = open(fake());
    button(root, "Ada").click();
    expect(root.textContent).toContain("With nobody picked, the post will name Analytic Endeavors.");
    button(root, "AI voice").click();
    expect(button(root, "AI voice").getAttribute("aria-pressed")).toBe("true");
  });

  it("keeps a typed day while another choice is pressed, and refuses a past one in place", async () => {
    const adapter = fake();
    const { root } = open(adapter);
    button(root, "Change").click();
    root.querySelector<HTMLInputElement>('input[value="at"]')!.click();
    const field = () => root.querySelector<HTMLInputElement>('input[type="datetime-local"]')!;
    field().value = "2027-01-22T06:00";
    field().dispatchEvent(new Event("input"));
    expect(button(root, "Approve for Jan 22")).toBeTruthy();
    button(root, "Grace").click();
    expect(field().value).toBe("2027-01-22T06:00");
    field().value = "2026-01-22T06:00";
    field().dispatchEvent(new Event("input"));
    button(root, "Approve").click();
    await flush();
    expect(adapter.answer).not.toHaveBeenCalled();
    expect(root.querySelector('[role="alert"]')!.textContent).toContain("still to come");
    expect(document.activeElement).toBe(field());
  });

  it("asks before it skips, naming the draft page", async () => {
    const adapter = fake({ answer: vi.fn(async () => answered({ answer: "skip", by_name: "Reid" })) });
    const { root } = open(adapter);
    button(root, "Skip").click();
    expect(adapter.answer).not.toHaveBeenCalled();
    expect(root.querySelector(".vp-ask")!.textContent).toContain("draft page is deleted");
    expect(document.activeElement).toBe(button(root, "Keep it"));
    button(root, "Skip and delete the draft").click();
    await flush();
    expect(adapter.answer).toHaveBeenCalledWith("fold-towels", expect.objectContaining({ answer: "skip", confirm: true }));
    expect(root.textContent).toContain("Reid skipped it");
  });

  it("shows who was first on a 409", async () => {
    const adapter = fake({ answer: vi.fn(async () => Promise.reject(Object.assign(new Error("conflict"), { status: 409 }))), conflict: () => answered() });
    const { root } = open(adapter);
    button(root, "Approve for Jan 19").click();
    await flush();
    expect(root.textContent).toContain("Steve was first.");
    expect(root.textContent).toContain("Steve approved it");
  });

  it("reads the row again when a save got no answer, and says so only when it was not saved", async () => {
    const lost = vi.fn(async () => Promise.reject(new Error("no answer")));
    const saved = open(fake({ answer: lost, read: async () => answered({ by_name: "Reid" }) }));
    button(saved.root, "Approve for Jan 19").click();
    await flush();
    expect(saved.root.textContent).toContain("Reid approved it");
    expect(saved.root.querySelector('[role="alert"]')).toBeNull();
    document.body.replaceChildren();
    const not = open(fake({ answer: lost }));
    button(not.root, "Approve for Jan 19").click();
    await flush();
    expect(not.root.querySelector('[role="alert"]')!.textContent).toBe("Could not save the answer: no answer");
    expect(button(not.root, "Approve for Jan 19").disabled).toBe(false);
  });

  it("shows a failed answer with its note, no link to a strange address, then the choices again", () => {
    const { root } = open(fake(), answered({ state: "failed", note: "<i>The checks failed</i>", run_url: "https://example.com/runs/12" }));
    expect(root.querySelector(".vp-ans")!.textContent).toContain("<i>The checks failed</i>");
    expect(root.querySelector(".vp-ans a")).toBeNull();
    expect(button(root, "Approve for Jan 19")).toBeTruthy();
  });

  it("says why a post with no picture waits", () => {
    const { root } = open(fake(), row({ waiting: false, hold: "no_picture", pictures: {} }));
    expect(root.textContent).toContain("tried again every hour");
    expect(root.querySelector(".btn-primary")).toBeNull();
    expect(root.querySelector(".vp-ph b")!.textContent).toBe("How to fold <b>towels</b>");
  });

  it("offers the picture again when it did not load, and names it when it did", async () => {
    const read = vi.fn().mockRejectedValueOnce(new Error("no")).mockResolvedValue("blob:x");
    const { root } = open(fake({ picture: read }));
    await flush();
    expect(root.querySelector(".vp-pg")!.textContent).toContain("could not load");
    const made: HTMLImageElement[] = [];
    const make = document.createElement.bind(document);
    vi.spyOn(document, "createElement").mockImplementation(((tag: string) => {
      const node = make(tag);
      if (tag === "img") made.push(node as HTMLImageElement);
      return node;
    }) as never);
    button(root, "Try again").click();
    await flush();
    vi.restoreAllMocks();
    made[0]!.dispatchEvent(new Event("load"));
    expect(root.querySelector("img")!.alt).toBe("How to fold <b>towels</b>");
  });

  it("keeps the choices over a poll that brings nothing new about the answer", () => {
    const { post, root } = open(fake());
    button(root, "Grace").click();
    post.show(row({ rev: 5, title: "New words" }), PEOPLE);
    expect(button(root, "Grace").getAttribute("aria-pressed")).toBe("true");
    post.show(row({ rev: 2 }), PEOPLE); // an older read
    post.show(answered({}, { rev: 6 }), PEOPLE);
    expect(root.textContent).toContain("Steve approved it");
  });

  const newer = (over: Partial<VideoRow> = {}) => row({ rev: 4, pictures: { wide: { ...picture, sha256: "bb" }, thumb: picture }, ...over });
  const shas = (adapter: VideosAdapter) => vi.mocked(adapter.picture).mock.calls.map(([of]) => of.pictures.wide!.sha256);
  const CHANGED = "The post changed meanwhile.";
  const conflict = () => Promise.reject(Object.assign(new Error("conflict"), { status: 409 }));
  /** An answer that the test gives when it wants to. */
  const slow = () => {
    const give: ((of: VideoRow) => void)[] = [];
    return { give, answer: vi.fn(() => new Promise<VideoRow>((done) => give.push(done))) };
  };

  it("shows the new picture with the new revision after a 409, with nobody else drawing the row", async () => {
    const adapter = fake({ answer: vi.fn(conflict), conflict: () => newer() });
    const { root } = open(adapter);
    button(root, "Approve for Jan 19").click();
    await flush();
    expect(shas(adapter)).toEqual(["aa", "bb"]);
    expect(root.querySelector('[role="alert"]')!.textContent).toContain(CHANGED);
    button(root, "Approve for Jan 19").click();
    await flush();
    expect(vi.mocked(adapter.answer).mock.calls.map(([, body]) => body.rev)).toEqual([3, 4]);
  });

  it("does the same after a save that failed, and says both", async () => {
    const adapter = fake({ answer: vi.fn(async () => Promise.reject(new Error("no answer"))), read: async () => newer() });
    const { root } = open(adapter);
    button(root, "Approve for Jan 19").click();
    await flush();
    expect(shas(adapter)).toEqual(["aa", "bb"]);
    expect(root.querySelector('[role="alert"]')!.textContent).toBe(`Could not save the answer: no answer. ${CHANGED} Check it, then answer again.`);
  });

  it("closes the Skip question when the post changes under it, and says so", async () => {
    const adapter = fake();
    const { post, root } = open(adapter);
    button(root, "Skip").click();
    const yes = button(root, "Skip and delete the draft");
    post.show(newer(), PEOPLE);
    expect(root.querySelector(".vp-ask")).toBeNull();
    expect(root.querySelector(".vp-note")!.textContent).toContain(CHANGED);
    expect(document.activeElement).toBe(root.querySelector(".vp-h b")); // Keep it had the focus
    // A press on the old question that was already on its way carries no newer revision.
    yes.click();
    await flush();
    expect(vi.mocked(adapter.answer).mock.calls.map(([, body]) => body.rev)).toEqual([3]);
  });

  it("keeps made choices when the post changes, with the new picture and a line; says nothing when none were made", () => {
    const adapter = fake();
    const { post, root } = open(adapter);
    button(root, "Grace").click();
    post.show(newer(), PEOPLE);
    expect(button(root, "Grace").getAttribute("aria-pressed")).toBe("true");
    expect(root.querySelector(".vp-note")!.textContent).toContain(CHANGED);
    expect(shas(adapter)).toEqual(["aa", "bb"]);
    document.body.replaceChildren();
    const plain = open(fake());
    plain.post.show(newer(), PEOPLE);
    expect(plain.root.querySelector(".vp-note")).toBeNull();
  });

  it("drops the answer of a save that was left when a second one is on its way", async () => {
    const { give, answer: save } = slow();
    const { post, root, onRow } = open(fake({ answer: save }));
    button(root, "Approve for Jan 19").click();
    post.clear();
    post.show(row(), PEOPLE);
    button(root, "Approve for Jan 19").click();
    give[0]!(newer());
    await flush();
    expect(onRow).not.toHaveBeenCalled();
    expect(button(root, "Sending").disabled).toBe(true);
    give[1]!(answered({ by_name: "Reid" }, { rev: 5 }));
    await flush();
    expect(root.textContent).toContain("Reid approved it");
  });

  it("keeps the newer row that a poll brought during a save", async () => {
    const { give, answer: save } = slow();
    const { post, root } = open(fake({ answer: save }));
    button(root, "Approve for Jan 19").click();
    post.show(answered({ state: "done", by_name: "Reid" }, { rev: 6 }), PEOPLE);
    give[0]!(answered({ by_name: "Reid" }, { rev: 4 }));
    await flush();
    expect(root.querySelector(".vp-state")!.textContent).toBe("Done");
  });

  it("reads the post again when its picture is another one by now", async () => {
    const read = vi.fn(async () => newer());
    const adapter = fake({ read, picture: vi.fn(async (of: VideoRow) => (of.rev === 3 ? Promise.reject(new FileMoved()) : "blob:new")) });
    const { root, onRow } = open(adapter);
    await flush();
    expect(shas(adapter)).toEqual(["aa", "bb"]);
    expect(onRow).toHaveBeenCalledWith(expect.objectContaining({ rev: 4 }));
    expect(root.querySelector(".vp-pg")!.textContent).not.toContain("could not load");
    // The same picture again: no endless asking.
    document.body.replaceChildren();
    const same = open(fake({ picture: async () => Promise.reject(new FileMoved()) }));
    await flush();
    expect(same.root.querySelector(".vp-pg")!.textContent).toContain("could not load");
  });

  it("tries a picture that could not load again with the next read, once per read", async () => {
    const picture = vi.fn(async (): Promise<string> => Promise.reject(new FileMoved()));
    const { post, root } = open(fake({ picture }));
    await flush();
    const asked = picture.mock.calls.length;
    picture.mockImplementation(async () => "blob:late");
    post.show(row(), PEOPLE);
    await flush();
    expect(picture.mock.calls.length).toBe(asked + 1);
    expect(root.querySelector(".vp-pg")!.textContent).not.toContain("could not load");
    post.show(row(), PEOPLE);
    await flush();
    expect(picture.mock.calls.length).toBe(asked + 1);
  });

  it("tries a lost picture once per read, not with each redraw, also with the focus on the page", async () => {
    const picture = vi.fn(async (): Promise<string> => Promise.reject(new Error("no")));
    const { post, root } = open(fake({ picture }));
    await flush();
    const page = root.querySelector<HTMLElement>(".vp-pg")!;
    document.body.append(root);
    page.focus();
    const same = row();
    post.show(same, PEOPLE);
    await flush();
    expect(picture).toHaveBeenCalledTimes(2);
    post.show(same, PEOPLE);
    expect(page.textContent).toContain("could not load");
    await flush();
    expect(picture).toHaveBeenCalledTimes(2);
    page.querySelector("button")!.focus();
    post.show(row(), PEOPLE);
    await flush();
    expect(picture).toHaveBeenCalledTimes(2);
    root.remove();
  });

  it("follows the draft's own credits while nobody touched the choices", () => {
    const { post, root } = open(fake());
    expect(button(root, "Grace").getAttribute("aria-pressed")).toBe("false");
    post.show({ ...newer(), credits: [PEOPLE[1]!] }, PEOPLE);
    expect(button(root, "Grace").getAttribute("aria-pressed")).toBe("true");
  });

  it("says in a polite live region who answered meanwhile, and moves a lost focus to the heading", () => {
    const { post, root } = open(fake());
    const live = root.querySelector<HTMLElement>('[aria-live="polite"]')!;
    expect(live.textContent).toBe("");
    button(root, "Approve for Jan 19").focus();
    post.show(answered({}, { rev: 4 }), PEOPLE);
    expect(live.isConnected).toBe(true);
    expect(live.textContent).toBe("Steve approved it. Sending to the website.");
    expect(document.activeElement).toBe(root.querySelector(".vp-h b"));
  });
});

describe("the Admin Center", () => {
  const context = (request: (call: { method: string; path: string; body?: unknown }) => unknown) => ({ server: { request: vi.fn(async (c: never) => request(c)) } }) as unknown as ExtensionContext;
  it("reads a 404 and the card-off answer as off, and carries a 409's row", async () => {
    expect(await adminVideosAdapter(context(() => ({ ok: false, status: 404, body: {} }))).list()).toBeNull();
    expect(await adminVideosAdapter(context(() => ({ ok: true, status: 200, body: { off: true, card: "videos" } }))).list()).toBeNull();
    const adapter = adminVideosAdapter(context(() => ({ ok: false, status: 409, body: { state: answered() } })));
    const error = await adapter.answer("fold-towels", { rev: 1, answer: "publish", credits: [], ai_voice: false, when: "video" }).catch((e: unknown) => e);
    expect(adapter.status(error)).toBe(409);
    expect(adapter.conflict(error)?.answer?.by_name).toBe("Steve");
  });
  it("joins a picture's parts, once per picture", async () => {
    let made: Blob | null = null;
    URL.createObjectURL = (blob) => {
      made = blob as Blob;
      return "blob:made";
    };
    const paths: string[] = [];
    const adapter = adminVideosAdapter(context(({ path }) => {
      paths.push(path);
      return { ok: true, status: 200, body: { part: 0, parts: 2, sha256: "aa", type: "image/webp", data: btoa(path.endsWith("/0") ? "one" : "two") } };
    }));
    expect([await adapter.picture(row(), "wide"), await adapter.picture(row(), "wide")]).toEqual(["blob:made", "blob:made"]);
    expect(paths).toEqual(["/v1/ae/videos/fold-towels/picture/wide/0", "/v1/ae/videos/fold-towels/picture/wide/1"]);
    expect(made!).toMatchObject({ size: 6, type: "image/webp" });
  });

  it("keeps no picture under another one's name, and frees what is replaced, broken or left", async () => {
    let sha = "aa";
    let count = 0;
    URL.createObjectURL = () => `blob:${++count}`;
    const freed: string[] = [];
    URL.revokeObjectURL = (src) => void freed.push(src);
    const adapter = adminVideosAdapter(context(() => ({ ok: true, status: 200, body: { part: 0, parts: 1, sha256: sha, type: "image/webp", data: btoa("one") } })));
    const next = row({ rev: 4, pictures: { wide: { ...picture, sha256: "bb" } } });
    expect(await adapter.picture(row(), "wide")).toBe("blob:1");
    await expect(adapter.picture(next, "wide")).rejects.toBeInstanceOf(FileMoved);
    expect(freed).toEqual(["blob:1"]);
    sha = "bb";
    expect(await adapter.picture(next, "wide")).toBe("blob:2");
    adapter.drop!(row(), "wide"); // an older picture's failure leaves the newer one
    expect(await adapter.picture(next, "wide")).toBe("blob:2");
    adapter.drop!(next, "wide");
    expect(await adapter.picture(next, "wide")).toBe("blob:3");
    adapter.close!();
    await flush();
    expect(freed).toEqual(["blob:1", "blob:2", "blob:3"]);
  });

  it("throws away a picture that did not draw, and frees all when the tab goes away", async () => {
    const adapter = fake({ drop: vi.fn(), close: vi.fn() });
    const made: HTMLImageElement[] = [];
    const make = document.createElement.bind(document);
    vi.spyOn(document, "createElement").mockImplementation(((tag: string) => {
      const node = make(tag);
      if (tag === "img") made.push(node as HTMLImageElement);
      return node;
    }) as never);
    const post = createPost({ adapter, now: () => NOW, onRow: vi.fn() });
    post.show(row(), PEOPLE);
    await flush();
    vi.restoreAllMocks();
    made[0]!.dispatchEvent(new Event("error"));
    expect(adapter.drop).toHaveBeenCalledWith(expect.objectContaining({ rev: 3 }), "wide");
    expect(post.root.textContent).toContain("could not load");
    mountSocialTab(document.createElement("div"), { context: null, needs: document.createElement("div"), board: document.createElement("div"), now: () => NOW, readReviews: async () => null, videos: adapter })();
    expect(adapter.close).toHaveBeenCalledTimes(1);
  });

  it("opens a post from its row, and goes back to it", async () => {
    const host = document.createElement("div");
    Object.defineProperty(host, "clientWidth", { configurable: true, value: 1200 });
    document.body.append(host);
    const adapter = fake({ list: vi.fn(async () => ({ videos: [row(), row({ slug: "live", status: "live", waiting: false })] })) });
    const options = { context: null, needs: document.createElement("div"), board: document.createElement("div"), now: () => NOW, readReviews: async () => null };
    const stop = mountSocialTab(host, { ...options, videos: adapter });
    const press = (id: string, within = host as ParentNode) => within.querySelector<HTMLElement>(`[data-open="${id}"]`)!.click();
    await flush();
    press("place:videos");
    expect([...host.querySelectorAll(".vp-row")].map((n) => n.tagName)).toEqual(["BUTTON", "DIV"]);
    press("video:fold-towels", host.querySelector(".vp-rows")!);
    expect(host.querySelector(".st-stage-t")!.textContent).toBe("Blog post");
    const back = host.querySelector<HTMLElement>(".st-back")!;
    expect([back.textContent, back.hidden]).toEqual(["Videos", false]);
    back.click();
    expect(host.querySelector<HTMLElement>(".vp-two")!.hidden).toBe(true);
    expect((document.activeElement as HTMLElement).className).toBe("vp-row");
    press("video:fold-towels", host.querySelector(".st-rail")!);
    // The channel switch leaves a post of the other channel.
    press("filter:hc");
    expect(host.querySelector(".vp-rows")).toBeNull();
    expect(host.querySelector(".vp-list")!.textContent).toContain("No videos here.");
    stop();
    host.remove();
    resetSummary();
  });

  it.each(["elsewhere", "in the list", "on Videos"])("keeps the focus %s when the card goes off with the list in front", async (where) => {
    vi.useFakeTimers();
    const host = document.createElement("div");
    Object.defineProperty(host, "clientWidth", { configurable: true, value: 390 });
    const field = document.createElement("input");
    document.body.append(host, field);
    const list = vi.fn(async (): Promise<VideosList | null> => ({ videos: [] }));
    const stop = mountSocialTab(host, { context: null, needs: document.createElement("div"), board: document.createElement("div"), now: () => NOW, readReviews: async () => null, videos: fake({ list }) });
    await vi.advanceTimersByTimeAsync(0);
    const at = (id: string) => host.querySelector<HTMLElement>(`.st-rail [data-open="${id}"]`)!;
    at("place:videos").click();
    host.querySelector<HTMLElement>(".st-back")!.click();
    if (where === "elsewhere") field.focus();
    else at(where === "in the list" ? "place:streams" : "place:videos").focus();
    list.mockImplementation(async () => null);
    await vi.advanceTimersByTimeAsync(REVIEW_POLL_MS);
    expect(at("place:videos")).toBeNull();
    expect(document.activeElement).toBe(where === "elsewhere" ? field : at(where === "in the list" ? "place:streams" : "place:posts"));
    stop();
    host.remove();
    field.remove();
    resetSummary();
    vi.useRealTimers();
  });

  it("has no place while the card is off", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const options = { context: null, needs: document.createElement("div"), board: document.createElement("div"), now: () => NOW, readReviews: async () => null };
    const stop = mountSocialTab(host, { ...options, videos: fake({ list: async () => null }) });
    await flush();
    expect(host.querySelector('[data-open="place:videos"]')).toBeNull();
    stop();
    host.remove();
    resetSummary();
  });
});

describe("the co-host's page", () => {
  const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  afterEach(() => {
    location.hash = "";
    document.body.replaceChildren();
  });

  it("asks its own API and shows pictures from its own address", async () => {
    const fetcher = vi.fn(async () => json(200, { video: answered() }));
    const adapter = streamsVideosAdapter({ fetch: fetcher as never, go: vi.fn() });
    await adapter.answer("fold-towels", { rev: 1, answer: "publish", credits: [], ai_voice: false, when: "video" });
    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/ae-streams/api/blog/fold-towels/answer");
    expect(new Headers(init.headers).get("X-AE-Streams")).toBe("1");
    expect(await adapter.picture(row(), "thumb")).toBe("/ae-streams/api/blog/fold-towels/thumb.webp?v=aa");
  });

  it("gives a save 60 seconds, and reads the posts one at a time with the same limit", async () => {
    vi.useFakeTimers();
    const never = vi.fn((_url: string, _init?: RequestInit) => new Promise<Response>(() => undefined));
    const adapter = streamsVideosAdapter({ fetch: never as never, go: vi.fn() });
    const failed = vi.fn();
    adapter.answer("fold-towels", { rev: 1, answer: "publish", credits: [], ai_voice: false, when: "video" }).catch(failed);
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS);
    expect(failed).toHaveBeenCalledTimes(1);
    never.mockClear();
    location.hash = "#blog/fold-towels";
    const root = document.createElement("div");
    const page = startStreamsPage(root, {
      go: vi.fn(),
      fetch: ((url: string) => (url.includes("/blog") ? never(url) : Promise.resolve(json(200, { read_at: null, stale: false, error: null, slots: [], viewer: "steve" })))) as never,
    });
    await vi.advanceTimersByTimeAsync(1000);
    await page.refresh();
    expect(never).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS - 1000);
    expect(root.textContent).toContain("The blog posts could not be read.");
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(never.mock.calls.length).toBeGreaterThan(1);
    page.stop();
    vi.useRealTimers();
  });

  it("reads the schedule again after a read that never answered", async () => {
    vi.useFakeTimers();
    const lists = vi.fn(() => new Promise<Response>(() => undefined));
    const page = startStreamsPage(document.createElement("div"), {
      go: vi.fn(),
      fetch: ((url: string) => (url.includes("/blog") ? Promise.resolve(json(200, { videos: [], people: [] })) : lists())) as never,
    });
    const before = lists.mock.calls.length;
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS + POLL_MS + 1000);
    expect(lists.mock.calls.length).toBeGreaterThan(before);
    page.stop();
    vi.useRealTimers();
  });

  it("takes no room with an empty strip", () => {
    const style = document.createElement("style");
    style.textContent = css;
    const strip = document.createElement("div");
    strip.className = "vp-strips";
    document.body.append(style, strip);
    expect(getComputedStyle(strip).display).toBe("grid");
    strip.hidden = true;
    expect(getComputedStyle(strip).display).toBe("none");
  });

  it("has a line per waiting post, opens it, and then says who answered; nothing while the card is off", async () => {
    let videos: VideoRow[] | null = [row(), answered({}, { slug: "older", title: "Older" })];
    const root = document.createElement("div");
    document.body.append(root);
    const page = startStreamsPage(root, {
      go: vi.fn(),
      fetch: (async (url: string, init?: RequestInit) => {
        if (!String(url).includes("/blog")) return json(200, { read_at: null, stale: false, error: null, slots: [], viewer: "steve" });
        if (!videos) return json(404, {});
        if (init?.method !== "POST") return json(200, { videos });
        videos = [answered()];
        return json(200, { video: videos[0] });
      }) as never,
    });
    await flush();
    const strip = root.querySelector<HTMLElement>(".vp-strips")!;
    expect(strip.querySelectorAll(".vp-sb")).toHaveLength(1); // "older" was answered before this visit
    expect(strip.textContent).toContain("You or Reid can answer.");
    expect(strip.querySelector("a")!.getAttribute("href")).toBe("#blog/fold-towels");
    location.hash = "#blog/fold-towels";
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    expect(root.querySelector<HTMLElement>(".st-sched")!.hidden).toBe(true);
    [...root.querySelectorAll<HTMLButtonElement>(".vp-ctl button")].find((b) => b.textContent!.startsWith("Approve"))!.click();
    await flush();
    location.hash = "";
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    expect(strip.textContent).toContain("Steve approved it. Sending to the website.");
    expect(strip.querySelector("a")).toBeNull();
    videos = null;
    await page.refresh();
    await flush();
    expect(strip.hidden).toBe(true);
    page.stop();
  });
});
