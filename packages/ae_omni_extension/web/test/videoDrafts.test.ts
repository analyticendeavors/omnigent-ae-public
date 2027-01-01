// The drafts of a recorded video in the Social tab (2026-12-31): what a row says of one, what must be right before it is
// sent, and an open draft that keeps the typed text and the cursor through every read. Every title here is invented.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AeRequestError } from "../src/api";
import { mountSocialTab, REVIEW_POLL_MS } from "../src/social/tab";
import { resetSummary } from "../src/socialSummary";
import type { VideosAdapter } from "../src/videos/adapter";
import { type CheckDetail, type CheckRow, type ChecksList, sortOut } from "../src/videos/checks";
import { adminChecksAdapter, type ChecksAdapter, type DraftSend } from "../src/videos/checksAdmin";
import { forgetSaves } from "../src/videos/checksVideo";
import { chapterProblems, clock, commentProblem, type DraftAnswer, forgetEdits, type Part, secondsOf } from "../src/videos/drafts";

const NOW = Date.parse("2026-12-31T20:00:00Z");
const ID = "abcDEF12345";
const OTHER = "otherVID123";
const ok = { state: "ok" as const, note: "", n: null };
const open = { ...ok, state: "open" as const };
const at = { at: "2026-12-30T20:00:00Z" };
const row = (over: Partial<CheckRow> = {}): CheckRow => ({ video: ID, channel: "ae", title: "How to fold towels", public_at: "2026-12-22T14:00:00Z", squares: { blog: "ok", chapters: "open", captions: "open", comment: "open", studio: "ok" }, open: 3, blog_slug: null, blog_waits: false, ...over });
const chapters = { sha256: "c1", duration_s: 1240, rows: [{ start: 0, title: "Why fold" }, { start: 49, title: "The first &amp; best fold" }, { start: 264, title: "Stacks" }, { start: 641, title: "Drawers" }] };
const captions = { sha256: "k1", words: [{ before: "one lake", after: "OneLake", n: 3 }, { before: "lake house", after: "Lakehouse", n: 1 }], lines: 6, total: 200, more: 0 };
const comment = { sha256: "m1", text: "Fold it.\nStack it.\nStore it.\nArticle: https://example.com/a" };
const answer = (over: Partial<DraftAnswer> = {}): DraftAnswer => ({ id: "d_1", answer: "publish", sha256: "m1", at: "2026-12-31T19:00:00Z", state: "queued", note: "", ...over });
type Drafts = NonNullable<CheckDetail["drafts"]>;
const three = (over: Drafts = {}): Drafts => ({ chapters: { rev: 1, draft: chapters, answer: null }, captions: { rev: 2, draft: captions, answer: null }, comment: { rev: 3, draft: comment, answer: null }, ...over });
const detail = (drafts: Drafts | null = three(), over: Partial<CheckDetail> = {}): CheckDetail => ({ ...row(), kind: "long", checks: { lead: ok, links: ok, playlist: ok, chapters: open, captions: open, comment: open }, ticks: { pinned: at, thumbnail: at, endscreen: at }, blog: null, drafts, ...over });

describe("a row", () => {
  const said = (of: CheckDetail, key: string) => sortOut(of, null, NOW).todo.find((item) => item.key === key);
  it("says what waits, and stays as it was without a draft", () => {
    const why = (of: CheckDetail) => ["chapters", "captions", "comment"].map((key) => [said(of, key)!.why, said(of, key)!.act]);
    expect(why(detail())).toEqual([["A draft of 4 is ready.", "read"], ["6 lines changed.", "read"], ["A draft is ready.", "read"]]);
    expect(said(detail(three({ captions: { rev: 1, draft: { ...captions, lines: 1 }, answer: null } })), "captions")!.why).toBe("1 line changed.");
    expect(said(detail(three({ captions: { rev: 1, draft: { ...captions, words: [], lines: 0 }, answer: null } })), "captions")!.why).toBe("A draft is ready.");
    const without = detail({ chapters: { rev: 0, draft: null, answer: null } });
    expect(why(without)).toEqual(why(detail(null)));
    expect(why(without).map(([, act]) => act)).toEqual(["studio", "studio", "studio"]);
  });
  it.each(["queued", "sent"] as const)("says a %s one goes on the video, with nothing to press", (state) => {
    expect(said(detail({ comment: { rev: 4, draft: comment, answer: answer({ state }) } }), "comment")).toMatchObject({ why: "Going on the video.", act: null });
  });
  it("says why one failed, and offers the draft again", () => {
    expect(said(detail({ comment: { rev: 4, draft: comment, answer: answer({ state: "failed", note: "No word from the job." }) } }), "comment")).toMatchObject({ why: "It did not work: No word from the job.", act: "read", tone: "err" });
  });
  it("puts a skipped one in Done, and leaves the word on a sent one to the check", () => {
    const none = { ...detail().checks, comment: { ...ok, state: "none" as const } };
    const skipped = sortOut(detail({ comment: { rev: 4, draft: comment, answer: answer({ state: "skipped", answer: "skip" }) } }, { checks: none, ticks: {} }), null, NOW);
    expect(skipped.done.at(-1)).toEqual({ key: "comment", text: "First comment, skipped by you", skipped: true });
    // Nothing to pin then; the Undo brings the pin back with the comment.
    expect(JSON.stringify(skipped)).not.toContain("pinned");
    expect(sortOut(detail(three(), { ticks: {} }), null, NOW).todo.map((item) => item.key)).toContain("pinned");
    const done = { comment: { rev: 5, draft: comment, answer: answer({ state: "done" }) } };
    expect(sortOut(detail(done, { checks: { ...detail().checks, comment: ok } }), null, NOW).done.map((item) => item.text)).toContain("First comment is there");
    expect(said(detail(done), "comment")!.act).toBe("studio");
  });
  it("says why a draft is not shown here, with the way to Studio only", () => {
    const left_out = "This draft is too long to show here. Do this one in YouTube Studio.";
    expect(said(detail({ chapters: { rev: 2, draft: null, answer: null, left_out } }), "chapters")).toMatchObject({ why: left_out, act: "studio" });
    expect(said(detail({ chapters: { rev: 2, draft: null, answer: answer({ state: "failed", note: "No word" }), left_out } }), "chapters")!.why).toBe(`It did not work: No word. ${left_out}`);
  });
  it("offers no newer draft of a part that is done, until its check says open", () => {
    const fresh = three({ comment: { rev: 7, draft: { ...comment, sha256: "m2" }, answer: null } });
    const still = sortOut(detail(fresh, { checks: { ...detail().checks, comment: ok } }), null, NOW);
    expect([still.todo.map((item) => item.key), still.done.map((item) => item.key).includes("comment")]).toEqual([["chapters", "captions"], true]);
    expect(said(detail(fresh), "comment")!.act).toBe("read");
  });
  it("offers a draft only where the check reads open, on a recorded video", () => {
    const unsure = sortOut(detail(three(), { checks: { ...detail().checks, comment: { ...ok, state: "unknown" } } }), null, NOW);
    expect([unsure.todo.map((item) => item.key), unsure.unknown.map((item) => item.key)]).toEqual([["chapters", "captions"], ["comment"]]);
    expect(["chapters", "captions", "comment"].map((key) => said(detail(three(), { kind: "live" }), key)!.act)).toEqual(["studio", "studio", "studio"]);
    expect(said(detail({ comment: { rev: 4, draft: comment, answer: answer() } }, { kind: "live" }), "comment")!.why).toBe("Going on the video.");
  });
  it("says why one failed, but offers no draft where none is offered", () => {
    const failed = { comment: { rev: 4, draft: comment, answer: answer({ state: "failed", note: "No word." }) } };
    const unknown = { checks: { ...detail().checks, comment: { ...ok, state: "unknown" as const } } };
    expect(said(detail(failed, { kind: "live" }), "comment")).toMatchObject({ why: "It did not work: No word.", act: "studio", tone: "err" });
    expect(said(detail(failed, unknown), "comment")).toMatchObject({ why: "It did not work: No word.", act: null, tone: "err" });
  });
  it("keeps the comment for later until the video is out", () => {
    const soon = sortOut(detail(three(), { public_at: "2027-01-05T14:00:00Z", checks: { ...detail().checks, comment: { ...ok, state: "later" } } }), null, NOW);
    expect(soon.later).toContain("First comment");
    expect(soon.todo.map((item) => item.key)).toEqual(["chapters", "captions"]);
  });
});

describe("what must be right", () => {
  it("reads and writes m:ss and h:mm:ss", () => {
    expect(["0:00", "4:24", "75:10", "1:04:24", " 10:41 "].map(secondsOf)).toEqual([0, 264, 4510, 3864, 641]);
    expect(["", "90", "4:5", "4:60", "1:60:00", "four"].map(secondsOf)).toEqual([null, null, null, null, null, null]);
    expect([0, 264, 3864].map(clock)).toEqual(["0:00", "4:24", "1:04:24"]);
  });
  const rows = (...times: string[]) => times.map((time) => ({ time, title: "A title" }));
  it.each([
    ["a time that is none", rows("0:00", "x", "2:00"), 1, "Write the time as 4:24 or 1:04:24."],
    ["a first one that is not at the start", rows("0:05", "1:00", "2:00"), 0, "The first chapter starts at 0:00."],
    ["a time before the one above", rows("0:00", "2:00", "1:00"), 2, "This time is not after the one above it."],
    ["two that are too close", rows("0:00", "1:00", "1:09"), 2, "At least 10 seconds after the one above it."],
    ["one at the very end", rows("0:00", "1:00", "9:51"), 2, "At least 10 seconds before the end, which is at 10:00."],
    ["no title", [...rows("0:00", "1:00"), { time: "2:00", title: " " }], 2, "It needs a title."],
    ["a long title", [...rows("0:00", "1:00"), { time: "2:00", title: "x".repeat(101) }], 2, "At most 100 characters. This one has 101."],
    ["a sign YouTube refuses", [...rows("0:00", "1:00"), { time: "2:00", title: "C#" }], 2, "No < > @ or # in a title."],
  ])("names the row of %s", (_name, of, at, text) => expect(chapterProblems(of, 600)).toEqual({ all: null, rows: [expect.objectContaining({ row: at, text })] }));
  it.each(["a\nb", "a\rb", "a\tb", "a\u0007b", "a\u007fb", "a\u2028b", "a\u2029b"])("refuses a control character in a title: %j", (title) => {
    expect(chapterProblems([...rows("0:00", "1:00"), { time: "2:00", title }], 600).rows).toEqual([{ row: 2, field: "title", text: "No line break, tab or other control character in a title." }]);
  });
  it("lets the edges through, and counts the rows", () => {
    expect(chapterProblems([...rows("0:00", "0:10"), { time: "9:50", title: "x".repeat(100) }], 600)).toEqual({ rows: [], all: null });
    expect(chapterProblems(rows("0:00", "1:00")).all).toContain("at least 3");
    expect(chapterProblems(Array.from({ length: 31 }, (_, i) => ({ time: `${i}:00`, title: "A" }))).all).toContain("At most 30");
  });
  it("checks a comment's length and signs", () => {
    expect(commentProblem(comment.text)).toBeNull();
    expect([commentProblem(" "), commentProblem("x".repeat(2001)), commentProblem("a #tag")]).toEqual(["The comment is empty.", "At most 2,000 characters. This one has 2,001.", expect.stringContaining("No < >")]);
  });
});

describe("an open draft", () => {
  let host: HTMLElement;
  let stop: (() => void) | null = null;
  let now: CheckDetail;
  const $ = <T extends HTMLElement = HTMLElement>(query: string) => host.querySelector<T>(query)!;
  const all = (query: string) => [...host.querySelectorAll<HTMLElement>(query)];
  const key = (name: string) => $(`[data-focus-key="${name}"]`);
  const type = (box: HTMLElement, value: string) => {
    (box as HTMLInputElement).value = value;
    box.dispatchEvent(new Event("input", { bubbles: true }));
  };
  const times = () => all(".vd-cr input").map((box) => (box as HTMLInputElement).value);
  const boxes = () => all(".vd-cr textarea") as HTMLTextAreaElement[];
  const settle = () => vi.advanceTimersByTimeAsync(0);
  const poll = () => vi.advanceTimersByTimeAsync(REVIEW_POLL_MS);
  const videosFake: VideosAdapter = { other: "Steve", list: async () => ({ videos: [] }), read: vi.fn(), answer: vi.fn(), picture: async () => "", describe: String, conflict: () => null, status: () => null };
  const draft = vi.fn<(video: string, part: Part, body: DraftSend) => Promise<CheckDetail | null>>();
  const undoDraft = vi.fn<ChecksAdapter["undoDraft"]>();
  const read = vi.fn<ChecksAdapter["read"]>();
  const real = adminChecksAdapter({ server: { request: vi.fn() } } as unknown as ExtensionContext);
  const show = async (video = ID) => {
    $(`.vc [data-open="check:${video}"]`).click();
    await settle();
  };
  const start = async () => {
    const adapter: ChecksAdapter = { ...real, list: async (): Promise<ChecksList> => ({ read_at: "2026-12-31T19:00:00Z", stale: false, need: 1, coming: [], recent: [row(), row({ video: OTHER, title: "Another one" })] }), read, draft, undoDraft };
    stop = mountSocialTab(host, { context: null, needs: document.createElement("div"), board: document.createElement("div"), now: () => NOW, readReviews: async () => null, videos: videosFake, checks: adapter });
    await settle();
    $('[data-open="place:videos"]').click();
    await show();
  };
  /** The server's answer to a click: queued, or skipped. */
  const lands = (part: Part, state: DraftAnswer["state"], over: Partial<DraftAnswer> = {}) => {
    const has = now.drafts![part]!;
    now = detail({ ...now.drafts!, [part]: { ...has, rev: has.rev + 1, answer: answer({ state, answer: state === "skipped" ? "skip" : "publish", sha256: has.draft!.sha256, ...over }) } } as Drafts);
    return now;
  };
  const newer = (part: Part, fresh: object) => {
    now = detail({ ...now.drafts!, [part]: { ...now.drafts![part]!, rev: 9, draft: { ...now.drafts![part]!.draft!, ...fresh } } } as Drafts);
  };
  beforeEach(async () => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    forgetEdits();
    forgetSaves();
    now = detail();
    read.mockImplementation(async (video) => (video === OTHER ? detail(null, { video: OTHER }) : now));
    host = document.createElement("div");
    Object.defineProperty(host, "clientWidth", { configurable: true, value: 1200 });
    document.body.append(host);
    await start();
  });
  afterEach(() => {
    stop?.();
    stop = null;
    host.remove();
    resetSummary();
    vi.useRealTimers();
  });

  it("opens under its row, one at a time, and gives the focus to its close and back", () => {
    const button = key("read:chapters");
    expect([button.textContent, button.getAttribute("aria-expanded")]).toEqual(["Read it", "false"]);
    button.focus();
    button.click();
    expect(all(".vc-tds > li").map((li) => li.classList.contains("vd-op"))).toEqual([true, false, false]);
    expect([document.activeElement, key("read:chapters").getAttribute("aria-label")]).toEqual([key("read:chapters"), "Close: Chapters"]);
    key("read:comment").click();
    expect(all(".vc-tds > li").map((li) => li.classList.contains("vd-op"))).toEqual([false, false, true]);
    key("read:comment").focus();
    key("read:comment").click();
    expect(all(".vd-op")).toEqual([]);
    expect(document.activeElement).toBe(key("read:comment"));
  });

  it("shows the chapters as boxes with a name each, and their titles as text", () => {
    key("read:chapters").click();
    expect(times()).toEqual(["0:00", "0:49", "4:24", "10:41"]);
    expect(boxes()[1]!.value).toBe("The first &amp; best fold");
    expect(all(".vd-cr input, .vd-cr textarea, .vd-cr button").every((node) => /chapter \d/.test(node.getAttribute("aria-label") ?? ""))).toBe(true);
    expect(key("send:chapters").textContent).toBe("Put them on the video");
  });

  it("keeps the box, the cursor and the typed text while a read changes what is around it", async () => {
    key("read:chapters").click();
    const box = boxes()[2]!;
    box.focus();
    type(box, "Tall stacks");
    box.setSelectionRange(4, 4);
    now = detail(now.drafts!, { ticks: { pinned: at } });
    const blurred = vi.fn();
    box.addEventListener("blur", blurred);
    await poll();
    expect(all(".vc-tds > li")).toHaveLength(5);
    expect(boxes()[2]).toBe(box);
    expect([document.activeElement, box.selectionStart, box.value]).toEqual([box, 4, "Tall stacks"]);
    expect(blurred).not.toHaveBeenCalled();
  });

  it("keeps the typed text on the way to another video and back, and when the tab is drawn again", async () => {
    key("read:comment").click();
    type($(".vd-ta"), "My own words");
    $(".st-back").click();
    await show(OTHER);
    expect(all(".vd-op")).toEqual([]);
    $(".st-back").click();
    await show();
    expect($<HTMLTextAreaElement>(".vd-ta").value).toBe("My own words");
    stop!();
    host.replaceChildren();
    await start();
    key("read:comment").click();
    expect($<HTMLTextAreaElement>(".vd-ta").value).toBe("My own words");
  });

  it("says what is wrong at its row before anything is sent, and stops saying it once it is right", async () => {
    key("read:chapters").click();
    const time = all(".vd-cr input")[2]!;
    type(time, "0:52");
    expect(host.querySelector("[aria-invalid]")).toBeNull();
    key("send:chapters").click();
    expect(draft).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(time);
    expect(document.getElementById(time.getAttribute("aria-describedby")!)!.textContent).toBe("At least 10 seconds after the one above it.");
    type(time, "4:30");
    expect(host.querySelector("[aria-invalid]")).toBeNull();
    expect(all(".vd-cr .vd-err").every((err) => err.hidden)).toBe(true);
    draft.mockImplementation(async () => lands("chapters", "queued"));
    key("send:chapters").click();
    await settle();
    const sent = chapters.rows.map((one) => (one.start === 264 ? { ...one, start: 270 } : one));
    expect(draft.mock.calls).toEqual([[ID, "chapters", { rev: 1, answer: "publish", sha256: "c1", content: sent }]]);
    expect(all(".vd-op")).toEqual([]);
    expect($(".vc-tds > li").textContent).toContain("Going on the video.");
    expect($(".vc-tds > li").querySelector("button")).toBeNull();
  });

  it("saves nothing on Enter, and keeps a title on one line", () => {
    key("read:chapters").click();
    for (const box of [all(".vd-cr input")[1]!, boxes()[1]!]) {
      const press = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
      box.dispatchEvent(press);
      if (box instanceof HTMLTextAreaElement) expect(press.defaultPrevented).toBe(true);
    }
    type(boxes()[2]!, "Two\nlines");
    expect(boxes()[2]!.value).toBe("Two lines");
    expect(draft).not.toHaveBeenCalled();
  });

  it("removes a chapter, and puts an added one in its place by its time", () => {
    key("read:chapters").click();
    all(".vd-cr button")[1]!.click();
    expect(times()).toEqual(["0:00", "4:24", "10:41"]);
    expect(document.activeElement).toBe(all(".vd-cr button")[1]);
    key("add:chapters").click();
    const time = all(".vd-cr input")[3]!;
    expect(document.activeElement).toBe(time);
    type(time, "7:00");
    boxes()[3]!.focus();
    expect(times()).toEqual(["0:00", "4:24", "10:41", "7:00"]);
    type(boxes()[3]!, "Shelves");
    key("send:chapters").focus();
    expect(times()).toEqual(["0:00", "4:24", "7:00", "10:41"]);
    expect(boxes()[2]!.getAttribute("aria-label")).toBe("Title of chapter 3");
    draft.mockResolvedValue(null);
    key("send:chapters").click();
    expect((draft.mock.calls[0]![2].content as { title: string }[]).map((one) => one.title)).toEqual(["Why fold", "Stacks", "Shelves", "Drawers"]);
  });

  it("shows each changed word once, and sends the captions without a text", async () => {
    key("read:captions").click();
    expect(all(".vd-ws li").map((li) => [li.querySelector("s")!.textContent, li.querySelector("b")!.textContent, li.lastElementChild!.textContent])).toEqual([["one lake", "OneLake", "3 times"], ["lake house", "Lakehouse", "once"]]);
    draft.mockImplementation(async () => lands("captions", "queued"));
    key("send:captions").click();
    await settle();
    expect(draft.mock.calls).toEqual([[ID, "captions", { rev: 2, answer: "publish", sha256: "k1" }]]);
  });

  it("says when there is nothing to correct, and when not every change is listed", async () => {
    newer("captions", { words: [], lines: 0 });
    await poll();
    key("read:captions").click();
    expect($(".vd-c").textContent).toBe("Nothing to correct. This puts your own transcript on the video instead of the automatic one.");
    key("read:captions").click();
    newer("captions", { sha256: "k2", words: captions.words, lines: 300, more: 12 });
    await poll();
    key("read:captions").click();
    expect($(".vd-c").textContent).toContain("12 more changes are not listed.");
  });

  it("skips one without its text, and takes that back", async () => {
    key("read:comment").click();
    draft.mockImplementation(async () => lands("comment", "skipped"));
    key("skip:comment").click();
    await settle();
    expect(draft.mock.calls).toEqual([[ID, "comment", { rev: 3, answer: "skip", sha256: "m1" }]]);
    expect($(".vc-dn").textContent).toContain("First comment, skipped by you");
    undoDraft.mockImplementation(async () => (now = detail(three({ comment: { rev: 5, draft: comment, answer: null } }))));
    key("undo:comment").click();
    await settle();
    expect(undoDraft.mock.calls).toEqual([[ID, "comment", 4]]);
    expect(key("read:comment")).not.toBeNull();
  });

  it("never puts a newer draft over typed text; it says so, and takes it when asked", async () => {
    key("read:comment").click();
    type($(".vd-ta"), "My own words");
    newer("comment", { sha256: "m2", text: "The box's new words" });
    await poll();
    expect($<HTMLTextAreaElement>(".vd-ta").value).toBe("My own words");
    expect($(".vd-new").hidden).toBe(false);
    expect($(".vd-new").textContent).toContain("A newer draft came. What you typed is still here.");
    // His own words go as the answer to the draft that is there now; a skip would be of one he has not read.
    key("skip:comment").click();
    expect(draft).not.toHaveBeenCalled();
    draft.mockRejectedValue(new AeRequestError(400, {}));
    key("send:comment").click();
    expect(draft.mock.calls[0]![2]).toEqual({ rev: 9, answer: "publish", sha256: "m2", content: "My own words" });
    await settle();
    key("take:comment").click();
    expect([$<HTMLTextAreaElement>(".vd-ta").value, $(".vd-new").hidden]).toEqual(["The box's new words", true]);
  });

  it("calls no draft newer once his own words went as its answer, also when that failed", async () => {
    key("read:comment").click();
    type($(".vd-ta"), "My own words");
    newer("comment", { sha256: "m2", text: "The box's new words" });
    await poll();
    draft.mockImplementation(async () => lands("comment", "queued", { content: "My own words" }));
    key("send:comment").click();
    await settle();
    lands("comment", "failed", { content: "My own words" });
    await poll();
    key("read:comment").click();
    expect([$<HTMLTextAreaElement>(".vd-ta").value, $(".vd-new").hidden, key("skip:comment").getAttribute("aria-disabled")]).toEqual(["My own words", true, null]);
  });

  it.each([
    ["and the server says why", "YouTube refused it"],
    ["and the server has let the answer go", null],
  ])("keeps his own words when their publish failed and a newer draft came, %s", async (_, failed_note) => {
    key("read:comment").click();
    type($(".vd-ta"), "My own words");
    draft.mockImplementation(async () => lands("comment", "queued", { content: "My own words" }));
    key("send:comment").click();
    await settle();
    now = detail(three({ comment: { rev: 9, draft: { ...comment, sha256: "m2", text: "The box's new words" }, answer: null, failed_note } }));
    await poll();
    key("read:comment").click();
    expect([$<HTMLTextAreaElement>(".vd-ta").value, $(".vd-new").hidden]).toEqual(["My own words", false]);
    key("take:comment").click();
    expect($<HTMLTextAreaElement>(".vd-ta").value).toBe("The box's new words");
  });

  it("puts nothing on the video from a draft that is no longer the one on screen", async () => {
    key("read:captions").click();
    newer("captions", { sha256: "k2" });
    await poll();
    expect(key("send:captions").getAttribute("aria-disabled")).toBe("true");
    expect(document.getElementById(key("send:captions").getAttribute("aria-describedby")!)!.textContent).toBe("A newer draft came.");
    key("send:captions").click();
    expect(draft).not.toHaveBeenCalled();
    key("take:captions").click();
    draft.mockResolvedValue(null);
    key("send:captions").click();
    expect(draft.mock.calls[0]![2].sha256).toBe("k2");
  });

  it("opens a failed one with the reason and what he had sent", async () => {
    stop!();
    host.replaceChildren();
    lands("comment", "failed", { note: "YouTube refused it", content: "What I sent" });
    await start();
    key("read:comment").click();
    expect($(".vd-op").textContent).toContain("It did not work: YouTube refused it");
    expect($<HTMLTextAreaElement>(".vd-ta").value).toBe("What I sent");
  });

  it("says above a new draft that the press before it failed, and sends the new one as usual", async () => {
    now = detail(three({ comment: { rev: 8, draft: { ...comment, sha256: "m2" }, answer: null, failed_note: "YouTube refused it" } }));
    await poll();
    expect(all(".vc-tds > li")[2]!.textContent).toContain("It did not work: YouTube refused it.");
    key("read:comment").click();
    expect([$(".vd-op .vp-note.is-err").textContent, $<HTMLTextAreaElement>(".vd-ta").value]).toEqual(["It did not work: YouTube refused it.", comment.text]);
    draft.mockImplementation(async () => lands("comment", "queued"));
    key("send:comment").click();
    await settle();
    expect(draft.mock.calls[0]![2]).toMatchObject({ rev: 8, sha256: "m2" });
    expect($(".vc-body").textContent).not.toContain("It did not work");
  });

  it("keeps the text and says it in the draft when the server refuses it", async () => {
    key("read:comment").click();
    type($(".vd-ta"), "Two\nlines");
    draft.mockRejectedValue(new AeRequestError(400, { error: { code: "bad", message: "The comment needs exactly 3 takeaway lines, not 2." } }));
    key("send:comment").click();
    await settle();
    expect($('.vd-op [role="alert"].vp-note').textContent).toContain("exactly 3 takeaway lines");
    expect(all(".vc-body .vp-note").filter((note) => note.textContent && !note.closest(".vd-op"))).toEqual([]);
    expect([$<HTMLTextAreaElement>(".vd-ta").value, $<HTMLTextAreaElement>(".vd-ta").readOnly]).toEqual(["Two\nlines", false]);
  });

  it("does not know after a lost answer until a read tells, and a 409 shows how it stands with the text kept", async () => {
    key("read:comment").click();
    type($(".vd-ta"), "My own words");
    draft.mockRejectedValueOnce(new AeRequestError(502, {}));
    read.mockRejectedValueOnce(new Error("no")).mockRejectedValueOnce(new Error("no"));
    key("send:comment").click();
    await settle();
    expect($(".vd-op .vp-note.is-err:not(:empty)").textContent).toContain("may or may not have gone through (the first comment)");
    await poll();
    expect($(".vd-op").textContent).not.toContain("may or may not");
    newer("comment", { sha256: "m2", text: "New" });
    draft.mockRejectedValueOnce(new AeRequestError(409, { error: { code: "conflict", message: "Changed." }, state: now }));
    key("send:comment").click();
    await settle();
    expect($(".vd-op").textContent).toContain("This is how it stands now.");
    expect($(".vd-new").hidden).toBe(false);
    expect($<HTMLTextAreaElement>(".vd-ta").value).toBe("My own words");
  });

  it("sends once, holds the text still meanwhile, and lets no other save start", async () => {
    let answerNow: ((value: CheckDetail) => void) | null = null;
    draft.mockImplementation(() => new Promise((resolve) => (answerNow = resolve)));
    key("read:comment").click();
    const button = key("send:comment");
    button.focus();
    button.click();
    button.click();
    key("skip:comment").click();
    expect(draft).toHaveBeenCalledTimes(1);
    expect([button.textContent, button.getAttribute("aria-busy"), $<HTMLTextAreaElement>(".vd-ta").readOnly, document.activeElement]).toEqual(["Saving", "true", true, button]);
    answerNow!(lands("comment", "queued"));
    await settle();
    expect(all(".vd-op")).toEqual([]);
    expect(document.activeElement).toBe(key("read:chapters"));
  });

  const held = () => {
    let done: (value: CheckDetail) => void = () => {};
    draft.mockImplementation(() => new Promise((resolve) => (done = resolve)));
    return (value: CheckDetail) => done(value);
  };
  const remount = async () => {
    stop!();
    host.replaceChildren();
    await start();
  };

  it("knows a running save in a tab that was mounted again, and takes no second press", async () => {
    key("read:comment").click();
    const answerNow = held();
    key("send:comment").click();
    await remount();
    expect([key("send:comment").textContent, key("send:comment").getAttribute("aria-busy")]).toEqual(["Saving", "true"]);
    key("send:comment").click();
    key("skip:comment").click();
    expect(draft).toHaveBeenCalledTimes(1);
    answerNow(lands("comment", "queued"));
    await settle();
    expect(all(".vd-op")).toEqual([]);
    expect($(".vc-tds").textContent).toContain("Going on the video.");
  });

  it("lets go of the text that was sent, and keeps what was typed after the press", async () => {
    key("read:comment").click();
    type($(".vd-ta"), "Sent words");
    const answerNow = held();
    key("send:comment").click();
    await remount();
    type($(".vd-ta"), "Typed later");
    answerNow(lands("comment", "queued", { content: "Sent words" }));
    await settle();
    lands("comment", "failed", { content: "Sent words" });
    await poll();
    key("read:comment").click();
    expect($<HTMLTextAreaElement>(".vd-ta").value).toBe("Typed later");
  });

  it("keeps typed text through a part that reads done, and lets it go once his own answer is taken", async () => {
    key("read:comment").click();
    type($(".vd-ta"), "My own words");
    key("read:comment").click();
    now = detail(three(), { checks: { ...detail().checks, comment: ok } });
    await poll();
    now = detail();
    await poll();
    key("read:comment").click();
    expect($<HTMLTextAreaElement>(".vd-ta").value).toBe("My own words");
    draft.mockImplementation(async () => lands("comment", "skipped"));
    key("skip:comment").click();
    await settle();
    now = detail();
    await poll();
    key("read:comment").click();
    expect($<HTMLTextAreaElement>(".vd-ta").value).toBe(comment.text);
  });

  it.each([
    ["another draft", { sha256: "m0", content: "My own words" }, "Could not save:"],
    ["other words", { content: "Other words" }, "Could not save:"],
    ["what was sent", { content: "My own words" }, null],
  ])("after a lost answer, counts a save as landed by what the server holds: %s", async (_name, holds, says) => {
    key("read:comment").click();
    type($(".vd-ta"), "My own words");
    draft.mockImplementationOnce(async () => {
      lands("comment", "queued", holds);
      throw new AeRequestError(502, {});
    });
    key("send:comment").click();
    await settle();
    if (says) expect($(".vc-body").textContent).toContain(says);
    else expect($(".vc-body").textContent).not.toContain("Could not save");
  });

  it("leaves another draft that was opened meanwhile open, with the focus in it", async () => {
    key("read:comment").click();
    const answerNow = held();
    key("send:comment").click();
    key("read:chapters").click();
    const box = boxes()[1]!;
    box.focus();
    answerNow(lands("comment", "queued"));
    await settle();
    expect(boxes()[1]).toBe(box);
    expect(document.activeElement).toBe(box);
  });

  it("takes a skip back with the rev of the click, not of when the row was drawn", async () => {
    lands("comment", "skipped");
    await poll();
    now = detail({ ...now.drafts!, comment: { ...now.drafts!.comment!, rev: 11 } });
    await poll();
    undoDraft.mockResolvedValue(null);
    key("undo:comment").click();
    await settle();
    expect(undoDraft.mock.calls).toEqual([[ID, "comment", 11]]);
  });

  it("enables the button as soon as typing makes the words his own", async () => {
    key("read:comment").click();
    newer("comment", { sha256: "m2" });
    await poll();
    expect(key("send:comment").getAttribute("aria-disabled")).toBe("true");
    type($(".vd-ta"), "My own words");
    expect(key("send:comment").getAttribute("aria-disabled")).toBeNull();
    expect($(".vd-new").textContent).toContain("What you typed is still here.");
  });

  it("asks at the video's own address", async () => {
    const request = vi.fn(async () => ({ ok: true, status: 200, body: { video: detail() } }));
    const admin = adminChecksAdapter({ server: { request } } as unknown as ExtensionContext);
    expect((await admin.draft(ID, "captions", { rev: 2, answer: "publish", sha256: "k1" }))?.video).toBe(ID);
    await admin.undoDraft(ID, "comment", 4);
    expect(request.mock.calls).toEqual([
      [{ method: "POST", path: `/v1/ae/videos/checks/${ID}/drafts/captions`, body: { rev: 2, answer: "publish", sha256: "k1" } }],
      [{ method: "POST", path: `/v1/ae/videos/checks/${ID}/drafts/comment/undo`, body: { rev: 4 } }],
    ]);
  });
});
