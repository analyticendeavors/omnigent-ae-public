// @vitest-environment jsdom
// The open post (2026-12-21): text edited in place, the picture, the steps, and every state. Invented posts only.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);
const copied = vi.hoisted(() => ({ copyText: vi.fn(async (..._args: string[]) => true) }));
vi.mock("../src/lot", async (original) => ({ ...(await original<object>()), copyText: copied.copyText }));

import { REQUEST_TIMEOUT_MS } from "../src/requestTimeout";
import { AUTOSAVE_MS, resetSavers } from "../src/social/postSave";
import type { SocialView } from "../src/api";
import { closePost, leavePost, markOpenPosted, openPost } from "../src/social/post";
import { whenLine } from "../src/social/postCard";
import { DRAFT_POLL_MS, LIMIT } from "../src/social/postText";
import { CLOSING_LINE } from "../src/socialCollab";
import { resetPosted } from "../src/socialPosted";
import { resetShareProbe } from "../src/socialShare";
import { resetVisuals } from "../src/socialVisual";

const NOW = Date.parse("2026-11-11T20:00:00Z");
const HOUR = 3_600_000;
const COMMENT = "Short: https://example.com/s\nFull video: https://example.com/v";
const post = (fields: object = {}): any => ({
  id: "p1", kind: "video", platform: "linkedin", channel: "ae", anchor: "a", due: new Date(NOW - 6 * HOUR).toISOString(), skippable: false, state: "planned",
  rescheduled: false, orphan: false, draft_error: null, title: "Kettles, compared", tool: null, url: "https://example.com/v", topic: null, posted: null,
  visual: { kind: "thumbnail" }, has_draft: true, draft: { text: "Kettles are fine.", topic: null, by: "auto", edited: false },
  collab_steps: { page: null, word: null, video: null, first_comment: { text: COMMENT, full: true }, draft_has_link: false }, ...fields,
});
const VIEW = { rules: { tz: "America/Los_Angeles" }, slots: [], channel_ids: {}, channel_names: { ae: "Example Kitchen" } } as unknown as SocialView;

let slot: any;
let refuse: Record<string, number>;
let host: HTMLElement;
let hooks: Parameters<typeof openPost>[2];
let request: ReturnType<typeof vi.fn>;
let openExternal: ReturnType<typeof vi.fn>;
const go = vi.fn();
const SLOT = "/v1/ae/social/slot";
const DRAFT = "/v1/ae/social/draft";
const calls = (path: string) => request.mock.calls.map(([c]) => c as { path: string; body: any }).filter((c) => c.path === path);
const flush = async () => { for (let i = 0; i < 6; i++) await vi.advanceTimersByTimeAsync(0); };
const q = (sel: string) => host.querySelector<HTMLElement>(sel);
const k = (key: string) => q(`[data-k="${key}"]`) as HTMLButtonElement;
const area = () => q(".sv-ed-text") as HTMLTextAreaElement;
const type = (text: string) => { area().value = text; area().dispatchEvent(new Event("input")); };
const next = () => [...host.querySelectorAll<HTMLElement>(".st-step.is-next")].map((s) => s.dataset.step);
const trouble = () => q(".st-post-trouble")!.textContent;
const state = () => q(".sv-ed-dirty")!.textContent;
const guard = () => q(".sv-ed-guard");
const press = (label: string) => [...host.querySelectorAll("button")].find((b) => b.textContent === label)!.click();
const said = () => q(".sv-ed-status")!.textContent;
const open = async (fields: object = {}, view = VIEW) => {
  slot = post(fields);
  hooks.view = () => view;
  openPost(host, "p1", hooks);
  await flush();
};
/** An aired video's post, whose tracker button is an action: the post is read and drawn again after it. */
const DBX = { dbx: { live: true, state: "none", link: "https://example.com/v" } };
const redraw = async () => { q(".dbx-btn")!.click(); await flush(); };
/** The next request to *path* waits for the returned function; its answer is for the post that was asked about. */
const hold = (path: string) => {
  const plain = request.getMockImplementation() as (call: any) => Promise<any>;
  let release: () => void = () => undefined;
  let held = false;
  request.mockImplementation(async (call: any) => {
    if (call.path === path && !held) {
      held = true;
      await new Promise<void>((r) => (release = r));
    }
    const answer = await plain(call);
    return path === SLOT && call.path === SLOT && answer.ok ? { ...answer, body: { ...answer.body, id: call.body.id } } : answer;
  });
  return async () => { release(); await flush(); };
};
const clipboard = vi.fn(async (_items: unknown[]) => undefined);

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, toFake: ["Date", "setTimeout", "clearTimeout"] });
  resetSavers(); resetPosted(); resetVisuals(); resetShareProbe();
  copied.copyText.mockClear(); clipboard.mockClear(); go.mockClear();
  refuse = {};
  window.matchMedia = (() => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined })) as never;
  URL.createObjectURL = vi.fn(() => "blob:x");
  URL.revokeObjectURL = vi.fn();
  vi.stubGlobal("ClipboardItem", class { constructor(readonly data: unknown) {} });
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { write: clipboard } });
  request = vi.fn(async ({ path, body }: { path: string; body?: any }) => {
    if (refuse[path]) return { ok: false, status: refuse[path], body: { error: { code: "x", message: "disk full" } } };
    if (path === DRAFT) slot = { ...slot, has_draft: true, draft: { text: body.text, topic: null, by: "reid", edited: true } };
    if (path.startsWith("/v1/ae/social/visual/")) return { ok: true, status: 200, body: { type: "image/png", size: 3, parts: 1, part: 0, data: btoa("PNG") } };
    return { ok: true, status: 200, body: structuredClone(slot) };
  });
  openExternal = vi.fn(async () => undefined);
  hooks = {
    context: { server: { request }, navigation: { openExternal, share: vi.fn(async () => ({ available: false })) } } as unknown as ExtensionContext,
    view: () => VIEW, changed: vi.fn(async () => undefined), closed: vi.fn(), deleted: vi.fn(), posted: { leadsTo: () => "late", go },
  };
  host = document.createElement("div");
  document.body.replaceChildren(host);
});
afterEach(() => {
  closePost(host);
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the text, edited in place", () => {
  it("opens with one read and the picture, and a click or a focus saves nothing", async () => {
    await open();
    expect(request.mock.calls.map(([c]) => (c as { path: string }).path)).toEqual([SLOT, expect.stringContaining("/visual/")]);
    area().click();
    area().focus();
    area().dispatchEvent(new Event("input")); // nothing changed
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS * 3);
    expect(calls(DRAFT)).toHaveLength(0);
  });

  it("saves once after a pause in typing, never unchanged, empty or too long text", async () => {
    await open();
    type("Kettles are");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS - 1);
    type("Kettles are great.");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS - 1);
    expect(calls(DRAFT)).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(1);
    expect(calls(DRAFT).map((c) => c.body.text)).toEqual(["Kettles are great."]);
    for (const text of ["", "   ", "a".repeat(LIMIT + 1), "Kettles are great."]) {
      type(text);
      await vi.advanceTimersByTimeAsync(AUTOSAVE_MS * 2);
    }
    expect(calls(DRAFT)).toHaveLength(1);
  });

  it("keeps the saves in order: the second waits for the first and carries the newest text", async () => {
    await open();
    const plain = request.getMockImplementation() as unknown as (call: object) => Promise<unknown>;
    let release: () => void = () => undefined;
    request.mockImplementationOnce(async (call: object) => { await new Promise<void>((r) => (release = r)); return plain(call); });
    type("one");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    type("two");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    type("three");
    expect(calls(DRAFT).map((c) => c.body.text)).toEqual(["one"]);
    release();
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    expect(calls(DRAFT).map((c) => c.body.text)).toEqual(["one", "three"]);
    expect([area().value, host.dataset.dirty]).toEqual(["three", undefined]);
  });

  it("says so when a save is refused, keeps the text, and Save now tries again", async () => {
    await open();
    refuse[DRAFT] = 500;
    type("Precious");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    await flush();
    expect(trouble()).toContain("did not save");
    expect([area().value, state()]).toEqual(["Precious", "Not saved yet."]);
    refuse = {};
    press("Save now");
    await flush();
    expect([trouble(), state()]).toEqual(["", "Saved."]);
  });

  it("reads the card again when a post is left while its save is still going out", async () => {
    await open();
    const plain = request.getMockImplementation() as unknown as (call: object) => Promise<unknown>;
    let release: () => void = () => undefined;
    request.mockImplementationOnce(async (call: object) => { await new Promise<void>((r) => (release = r)); return plain(call); });
    type("Going out");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    closePost(host);
    expect(hooks.changed).not.toHaveBeenCalled();
    release();
    await flush();
    expect(hooks.changed).toHaveBeenCalledTimes(1);
  });

  it("brings back text kept from before, and does not save it by itself", async () => {
    await open();
    refuse[DRAFT] = 500;
    type("Half a thought");
    closePost(host);
    await flush();
    await open();
    expect([area().value, state(), said()]).toEqual(["Half a thought", "Not saved yet.", "Unsaved edits restored."]);
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS * 2);
    expect(calls(DRAFT)).toHaveLength(1); // the refused one, as the post was left
  });

  it("keeps the focus, the cursor and the typed text through a new read", async () => {
    await open(DBX);
    type("Typing here");
    area().focus();
    area().setSelectionRange(3, 3);
    await redraw();
    expect([document.activeElement === area(), area().selectionStart, area().value]).toEqual([true, 3, "Typing here"]);
  });
});

describe("the steps", () => {
  it("walks picture, LinkedIn, comment, posted, one highlighted at a time, and never copies over the picture", async () => {
    await open();
    expect(next()).toEqual(["picture"]);
    k("step-picture").click();
    await flush();
    expect([clipboard.mock.calls.length, next()]).toEqual([1, ["open"]]);
    k("step-open").click();
    await flush();
    expect(copied.copyText).not.toHaveBeenCalled(); // the picture is still on the clipboard
    expect(openExternal).toHaveBeenCalledWith("https://www.linkedin.com/feed/?shareActive=true&text=Kettles%20are%20fine.");
    expect(next()).toEqual(["comment"]);
    k("step-comment").click();
    await flush();
    expect(copied.copyText).toHaveBeenCalledWith(COMMENT);
    expect([next(), host.querySelectorAll(".st-step.is-done").length]).toEqual([["posted"], 3]);
    k("step-posted").click();
    await flush();
    expect([calls("/v1/ae/social/posted").length, go.mock.calls.length]).toEqual([1, 1]);
  });

  it("copies the text when no picture was copied first", async () => {
    await open();
    k("step-open").click();
    await flush();
    expect(copied.copyText).toHaveBeenCalledTimes(1);
  });

  it("the undo handed on after Posted reopens the post", async () => {
    await open();
    k("step-posted").click();
    await flush();
    await go.mock.calls[0][0]();
    expect(calls("/v1/ae/social/reopen").map((c) => c.body)).toEqual([{ id: "p1" }]);
  });

  it("stays on the post, with the reason, when Posted is refused", async () => {
    await open();
    refuse["/v1/ae/social/posted"] = 500;
    k("step-posted").click();
    await flush();
    expect([go.mock.calls.length, said()]).toEqual([0, expect.stringContaining("Could not mark it posted")]);
  });

  it("the pinned bar has the same actions, and its dots open Move and Skip", async () => {
    await open();
    expect([...host.querySelectorAll<HTMLElement>(".st-post-bar-row [data-k]")].map((b) => b.dataset.k)).toEqual(["bar-picture", "bar-open", "bar-comment", "bar-posted", "bar-more"]);
    k("bar-more").click();
    k("more-move").click();
    expect([document.activeElement, k("bar-more").getAttribute("aria-expanded")]).toEqual([q(".sv-ed-when"), "false"]);
  });

  it("the bar has Comment on a post with a first comment and a text: it copies, ticks, says so, and waits for the check", async () => {
    await open();
    expect([k("bar-comment").textContent, k("bar-comment").getAttribute("aria-label")]).toEqual(["Comment", "Copy: Paste the first comment"]);
    q(".st-post-bar")!.style.display = "grid";
    k("bar-comment").click();
    await flush();
    expect([copied.copyText.mock.calls.at(-1), said(), k("bar-comment").querySelector(".pr-check") !== null, q('[data-step="comment"]')!.classList.contains("is-done")]).toEqual([[COMMENT], "Copied the first comment.", true, true]);
    await open({ check: { state: "queued", stale: true } });
    expect([k("bar-comment").disabled, q(".st-post-bar-why")!.textContent]).toEqual([true, "Comment: waits for the fact check"]);
    await open({ kind: "expert", draft: null, has_draft: false });
    k("bar-more").click();
    expect([k("bar-comment"), k("more-comment")?.textContent]).toEqual([null, "Copy the first comment"]);
    await open({ collab_steps: null });
    expect(k("bar-comment")).toBeNull();
  });

  it("names every button", async () => {
    await open({ visual_label: "video_file", collab_steps: { page: "Example Page", word: null, video: { name: "a.mp4", url: "https://example.com/a" }, first_comment: { text: COMMENT, full: true }, draft_has_link: false } });
    k("bar-more").click();
    for (const b of host.querySelectorAll("button")) expect(b.getAttribute("aria-label") || b.textContent?.trim()).toBeTruthy();
  });
});

describe("a collaborator's Short", () => {
  const steps = { page: "Example Page", word: null, video: { name: "a.mp4", url: "https://example.com/a.mp4" }, first_comment: { text: COMMENT, full: true }, draft_has_link: false };

  it("opens the video file, then copies its link on a second press, and copies the page's name", async () => {
    await open({ visual_label: "video_file", collab_steps: steps });
    k("step-video").click();
    await flush();
    expect([openExternal.mock.calls[0][0], next()]).toEqual(["https://example.com/a.mp4", ["open"]]);
    k("step-video").click();
    await flush();
    expect(copied.copyText).toHaveBeenLastCalledWith("https://example.com/a.mp4");
    k("copy-page").click();
    await flush();
    expect(copied.copyText).toHaveBeenLastCalledWith("Example Page");
  });

  it("warns about a link in the text, as it is typed", async () => {
    await open({ visual_label: "video_file", collab_steps: steps });
    const warn = q(".st-post-warn")!;
    expect(warn.hidden).toBe(true);
    type("See https://example.com");
    expect(warn.hidden).toBe(false);
  });
});

describe("the picture", () => {
  const png = () => new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 0])], "a.png", { type: "image/png" });
  const drop = (type: string, key: string, data: object) => Object.assign(new Event(type, { bubbles: true, cancelable: true }), { [key]: data });

  it("offers Retry when it fails, in the card and in the step", async () => {
    const plain = request.getMockImplementation() as unknown as (call: object) => Promise<unknown>;
    let bad = true;
    request.mockImplementation(async (call: { path: string }) => (bad && call.path.includes("/visual/") ? { ok: false, status: 502, body: {} } : plain(call)));
    await open();
    expect([q(".st-post-pic")!.textContent, k("step-picture").textContent]).toEqual([expect.stringContaining("could not load"), "Retry"]);
    bad = false;
    k("step-picture").click();
    await flush();
    expect([q(".st-post-pic img") !== null, k("step-picture").textContent]).toEqual([true, "Copy"]);
  });

  it("downloads it when the clipboard refuses it, and says so", async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    clipboard.mockRejectedValueOnce(new Error("no"));
    await open();
    k("step-picture").click();
    await flush();
    expect([click.mock.calls.length, said()]).toEqual([1, expect.stringContaining("downloaded instead")]);
    expect(said()).not.toContain("(no)"); // the browser's own error is never shown
    k("step-open").click(); // the picture is not on the clipboard, so the text may be
    await flush();
    expect(copied.copyText).toHaveBeenCalledTimes(1);
    click.mockRestore();
  });

  it("says when a video's picture comes, and offers no copy until then", async () => {
    await open({ visual: undefined, visual_note: "The picture shows once the video is public.", due: "2026-11-13T17:00:00Z" });
    expect(q(".st-post-pic")!.textContent).toContain("Fri Nov 13");
    expect([k("step-picture").disabled, next()]).toEqual([true, ["open"]]);
  });

  it("takes a dropped picture and a pasted one, leaves pasted text alone, and refuses a wrong file", async () => {
    await open({ visual: undefined });
    const uploads = () => request.mock.calls.filter(([c]) => /upload|picture/.test((c as { path: string }).path)).length;
    q(".st-post-card")!.dispatchEvent(drop("drop", "dataTransfer", { types: ["Files"], files: [new File(["hello"], "a.txt")] }));
    await vi.waitFor(() => expect(said()).not.toBe(""));
    expect(uploads()).toBe(0);
    document.dispatchEvent(drop("paste", "clipboardData", { files: [png()], getData: () => "words too" }));
    await flush();
    expect(uploads()).toBe(0);
    document.dispatchEvent(drop("paste", "clipboardData", { files: [png()], getData: () => "" }));
    await vi.waitFor(() => expect(uploads()).toBeGreaterThan(0));
  });
});

describe("the states", () => {
  it("no text on a tool post: Draft it for me asks with no topic, beside the weekly run's day and Write it myself", async () => {
    await open({ draft: null, has_draft: false, due: "2026-11-25T17:00:00Z", kind: "tool", tool: "Kettle tool" });
    expect([k("draft").textContent, k("draft").classList.contains("btn-primary"), k("write").classList.contains("btn-primary")]).toEqual(["Draft it for me", true, false]);
    k("draft").click();
    await flush();
    expect(calls("/v1/ae/social/draft-request").map((c) => c.body)).toEqual([{ id: "p1", topic: "", pictures: true }]);
    expect(q(".st-post-empty")!.textContent).toContain("The weekly run drafts it from Wed Nov 18.");
    expect([next(), k("step-open")]).toEqual([["draft"], null]);
    k("write").click();
    expect(document.activeElement).toBe(area());
    expect(calls(DRAFT)).toHaveLength(0);
  });

  it("no text: Write it myself leads where the box drafts nothing", async () => {
    await open({ draft: null, has_draft: false, kind: "community", platform: "yt_community" });
    expect([k("draft"), k("write").classList.contains("btn-primary")]).toEqual([null, true]);
  });

  it("no text on the owner's own post: Draft it for me asks once, and opening it asked nothing", async () => {
    await open({ kind: "own", channel: null, topic: "Kettles", draft: null, has_draft: false, visual: undefined, collab_steps: undefined });
    expect(calls("/v1/ae/social/draft-request")).toHaveLength(0);
    k("draft").click();
    await flush();
    expect(calls("/v1/ae/social/draft-request").map((c) => c.body)).toEqual([expect.objectContaining({ id: "p1", topic: "Kettles" })]);
  });

  it("read failed: a short sentence, Retry reads again, Calendar leaves", async () => {
    refuse[SLOT] = 500;
    await open();
    const [retry, leave] = [...host.querySelectorAll("button")];
    expect([retry.textContent, leave.textContent]).toEqual(["Retry", "Calendar"]);
    refuse = {};
    retry.click();
    await flush();
    expect(area().value).toBe("Kettles are fine.");
    leave.click();
    expect(hooks.closed).toHaveBeenCalled();
  });

  it.each(["posted", "skipped"])("%s: the text is read only, there are no steps, and Reopen puts it back", async (state) => {
    await open({ state, posted: state === "posted" ? { at: new Date(NOW).toISOString(), url: null, via: "manual" } : null });
    expect([area().readOnly, q(".st-steps"), q(".st-post-bar")!.hidden]).toEqual([true, null, true]);
    slot = post();
    k("reopen").click();
    await flush();
    expect([calls("/v1/ae/social/reopen").length, q(".st-steps") !== null]).toEqual([1, true]);
  });

  it("a posted post takes its link later: added, changed, removed, and a refused save keeps the words", async () => {
    const POSTED = "/v1/ae/social/posted";
    const record = { at: new Date(NOW).toISOString(), url: null as string | null, via: "manual" };
    const url = "https://example.com/post";
    const box = () => k("post-url") as unknown as HTMLInputElement;
    const enter = async (words: string, press = () => k("link-save").click()) => { box().value = words; press(); await flush(); };
    const sent = () => calls(POSTED).map((c) => c.body);
    await open({ state: "posted", posted: record });
    expect([k("add-link").textContent, k("link-save"), said()]).toEqual(["Add its link", null, ""]);
    k("add-link").click();
    expect(document.activeElement).toBe(box());
    await enter("http://no");
    expect([said(), box().value, sent()]).toEqual([expect.stringContaining("must start with https://"), "http://no", []]);
    refuse[POSTED] = 500;
    await enter(url);
    expect([said(), box().value, q(".st-post-row")!.contains(q(".sv-ed-status"))]).toEqual([expect.stringContaining("Could not save the link"), url, true]);
    refuse = {};
    slot = post({ state: "posted", posted: { ...record, url } });
    await enter(url, () => box().dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true })));
    expect([sent().at(-1), k("post-url"), k("add-link").textContent, q(".st-post-side")!.textContent]).toEqual([{ id: "p1", edit_link: true, url }, null, "Change", expect.stringContaining(url)]);
    k("add-link").click();
    expect(box().value).toBe(url);
    const before = sent().length;
    await enter(url); // nothing changed: the field only closes
    expect([sent().length, k("post-url"), q(".st-post-left")!.contains(q(".sv-ed-status"))]).toEqual([before, null, true]);
    k("add-link").click();
    slot = post({ state: "posted", posted: record });
    await enter("");
    expect([sent().at(-1), k("add-link").textContent, go.mock.calls.length]).toEqual([{ id: "p1", edit_link: true }, "Add its link", 0]);
    await open({ state: "skipped" });
    expect(k("add-link")).toBeNull();
  });

  it("Escape and Cancel close the link field with the stored link as it was, and the link opens the post", async () => {
    const url = "https://example.com/post";
    await open({ state: "posted", posted: { at: new Date(NOW).toISOString(), url } });
    const box = () => k("post-url") as unknown as HTMLInputElement;
    for (const close of [() => k("link-cancel").click(), () => box().dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }))]) {
      k("add-link").click();
      expect([box().value, box().placeholder]).toEqual([url, "Leave empty to remove the link"]);
      box().value = "";
      close();
      await flush();
      expect([k("post-url"), document.activeElement, k("posted-link").textContent]).toEqual([null, k("add-link"), url]);
    }
    expect(calls("/v1/ae/social/posted")).toEqual([]);
    k("posted-link").click();
    expect(openExternal).toHaveBeenCalledWith(url);
  });

  it("a posted post still copies its first comment, and says so", async () => {
    await open({ state: "posted", posted: { at: new Date(NOW).toISOString(), url: null } });
    k("step-comment").click();
    await flush();
    expect([copied.copyText.mock.calls.at(-1), said()]).toEqual([[COMMENT], "Copied the first comment."]);
  });

  it("while the box drafts, neither way to write it by hand is the bright button", async () => {
    await open({ kind: "own", channel: null, title: null, topic: null, draft: null, has_draft: false, asked: { at: new Date(NOW).toISOString(), topic: "Teapots" }, draft_request: { state: "queued", at: new Date(NOW).toISOString() } });
    const write = [...host.querySelectorAll<HTMLElement>("button")].filter((b) => /^Write/.test(b.textContent ?? ""));
    expect(write.map((b) => b.textContent)).toEqual(expect.arrayContaining(["Write", "Write it myself"]));
    expect(write.filter((b) => b.classList.contains("btn-primary"))).toEqual([]);
  });

  it("Change picture brings the pictures to pick from into view", async () => {
    await open({ visuals: [{ label: "a", kind: "image" }, { label: "b", kind: "image" }], visual_label: "a" });
    const scroll = (Element.prototype.scrollIntoView = vi.fn());
    expect(k("picture").textContent).toBe("Change picture");
    k("picture").click();
    expect((scroll.mock.contexts[0] as HTMLElement).className).toContain("sv-pick-strip");
  });

  it("an answer stands right above the bar where the bar shows, else under the card", async () => {
    await open();
    k("step-text")?.click();
    const bar = q(".st-post-bar")!;
    refuse["/v1/ae/social/posted"] = 500;
    k("step-posted").click();
    await flush();
    expect(q(".st-post-left")!.contains(q(".sv-ed-status"))).toBe(true);
    bar.style.display = "grid";
    k("bar-posted").click();
    await flush();
    expect([q(".sv-ed-status")!.nextElementSibling, host.querySelectorAll(".sv-ed-status").length, said()]).toEqual([bar, 1, expect.stringContaining("Could not mark it posted")]);
  });

  it("the link field is read only while it saves, and open again with its words after a refusal", async () => {
    await open({ state: "posted", posted: { at: new Date(NOW).toISOString(), url: null } });
    k("add-link").click();
    const box = k("post-url") as unknown as HTMLInputElement;
    box.value = "https://example.com/post";
    const release = hold("/v1/ae/social/posted");
    refuse["/v1/ae/social/posted"] = 409;
    k("link-save").click();
    await flush();
    expect(box.readOnly).toBe(true);
    await release();
    expect([box.readOnly, box.isConnected, box.value]).toEqual([false, true, "https://example.com/post"]);
  });

  it.each(["reopen", "top-reopen"])("%s empties the link field, so the next Posted sends no old link", async (key) => {
    await open({ state: "posted", posted: { at: new Date(NOW).toISOString(), url: "https://example.com/old" } });
    k("add-link").click();
    slot = post();
    k(key).click();
    await flush();
    expect([k("post-url"), k("add-link").textContent]).toEqual([null, "Add its link"]);
    k("step-posted").click();
    await flush();
    expect(calls("/v1/ae/social/posted").at(-1)!.body).toEqual({ id: "p1" });
  });

  it.each([[{ url: null }, "Company page, Nov 11"], [{ at: "soon", url: null }, "Company page"]])("a posted record with an odd time still draws the post: %j", async (posted, head) => {
    await open({ state: "posted", posted });
    expect([q(".st-post-top")!.textContent, q(".st-post-head small")!.textContent]).toEqual([expect.stringMatching(/PostedReopen$/), head]);
  });

  it("says when: late today, late yesterday, late before, today, and a day ahead", () => {
    const say = (hours: number) => whenLine(post({ due: new Date(NOW + hours * HOUR).toISOString() }), NOW, "America/Los_Angeles").text;
    expect([say(-6), say(-24), say(-72), say(5), say(24)]).toEqual(["Late since 6 AM today", "Late since 12 PM yesterday", "Late since Sun Nov 8, 12 PM", "Today, 5 PM", "Thursday, Nov 12, 12 PM"]);
  });
});

describe("leaving the post, and the changes that move it", () => {
  const leave = () => {
    const gone = vi.fn();
    leavePost(host, gone);
    return gone;
  };

  it("saves first and asks nothing", async () => {
    await open();
    type("Kettles are great.");
    const gone = leave();
    expect(gone).not.toHaveBeenCalled(); // the save is on its way
    await flush();
    expect([calls(DRAFT).map((c) => c.body.text), gone.mock.calls.length, guard()]).toEqual([["Kettles are great."], 1, null]);
  });

  it.each([["refused", "Precious"], ["too long", "a".repeat(LIMIT + 1)], ["empty", " "]])("asks only about text that cannot be saved: %s", async (why, text) => {
    await open();
    const scroll = (Element.prototype.scrollIntoView = vi.fn());
    if (why === "refused") refuse[DRAFT] = 500;
    type(text);
    const gone = leave();
    await flush();
    expect([gone.mock.calls.length, guard()?.textContent]).toEqual([0, expect.stringContaining("This text is not saved.")]);
    expect([document.activeElement?.textContent, scroll.mock.calls.length]).toEqual(["Keep editing", 1]);
    press("Keep editing");
    expect([guard(), area().value]).toEqual([null, text]);
    const again = leave();
    await flush();
    const sent = calls(DRAFT).length;
    press("Discard");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS * 2);
    expect([again.mock.calls.length, calls(DRAFT).length]).toEqual([1, sent]);
    closePost(host);
    await open();
    expect(area().value).toBe("Kettles are fine.");
  });

  it("a save that lands does not take the question away", async () => {
    await open();
    refuse[DRAFT] = 500;
    type("Precious");
    leave();
    await flush();
    refuse = {};
    press("Save now");
    await flush();
    expect([state(), guard() !== null]).toEqual(["Saved.", true]);
  });

  it("Posted saves the text first; a discarded text is still there when Posted fails", async () => {
    await open();
    type("Kettles are great.");
    k("step-posted").click();
    await flush();
    expect([calls(DRAFT).length, calls("/v1/ae/social/posted").length, go.mock.calls.length]).toEqual([1, 1, 1]);
    closePost(host);
    await open();
    refuse = { [DRAFT]: 500, "/v1/ae/social/posted": 500 };
    type("Precious");
    k("step-posted").click();
    await flush();
    press("Discard");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS * 2);
    expect([said(), area().value, state(), calls(DRAFT).length]).toEqual([expect.stringContaining("Could not mark it posted"), "Precious", "Not saved yet.", 2]);
    closePost(host);
    await open();
    expect(area().value).toBe("Precious");
  });

  it("one change at a time: a second press on any of them does nothing, and the buttons wait", async () => {
    await open();
    let done: () => void = () => undefined;
    const answer = request.getMockImplementation() as (c: unknown) => Promise<unknown>;
    request.mockImplementation(async (c: { path: string }) => {
      if (c.path === "/v1/ae/social/skip") await new Promise<void>((r) => (done = r));
      return answer(c);
    });
    k("skip").click();
    k("skip-now").click();
    await flush();
    expect([k("skip-now").disabled, k("step-posted").disabled]).toEqual([true, true]);
    void markOpenPosted(host, "p1");
    k("move").click();
    expect(k("move-now").disabled).toBe(true);
    slot = { ...slot, state: "skipped" };
    done();
    await flush();
    expect([calls("/v1/ae/social/skip").length, calls("/v1/ae/social/posted").length, calls("/v1/ae/social/reschedule").length]).toEqual([1, 0, 0]);
    expect([k("reopen").disabled, q(".st-post-panel")]).toEqual([false, null]);
  });

  it.each([["error", { ok: false, status: 500, body: { error: { code: "x", message: "late" } } }], ["answer", { ok: true, status: 200, body: null }]])("a late %s of an earlier visit to the same post is dropped", async (_kind, response) => {
    let late: (value: unknown) => void = () => undefined;
    request.mockImplementationOnce(() => new Promise((r) => (late = r)));
    openPost(host, "p1", hooks);
    openPost(host, "p2", hooks);
    await open({ draft: { text: "The newest text", topic: null, by: "reid", edited: true } });
    const card = q(".st-post-card");
    late(response.ok ? { ...response, body: { ...slot, title: "The late one", draft: { text: "An old text", topic: null, by: "reid", edited: true } } } : response);
    await flush();
    expect(q(".st-post-card")).toBe(card); // not drawn again
    expect([area().value, host.textContent?.includes("could not be read")]).toEqual(["The newest text", false]);
  });

  it("a redraw keeps the link typed so far, the Move time and the open panel; a successful Move closes it", async () => {
    await open(DBX);
    k("add-link").click();
    (k("post-url") as unknown as HTMLInputElement).value = "https://example.com/half";
    k("move").click();
    (k("when") as unknown as HTMLInputElement).value = "2027-01-09T09:30";
    await redraw();
    expect([(k("post-url") as unknown as HTMLInputElement).value, (k("when") as unknown as HTMLInputElement).value]).toEqual(["https://example.com/half", "2027-01-09T09:30"]);
    k("move-now").click();
    await flush();
    expect([calls("/v1/ae/social/reschedule").length, q(".st-post-panel"), said()]).toEqual([1, null, expect.stringMatching(/^Moved to Sat, Jan 9, \d+:30 [AP]M\.$/)]);
  });

  it("a post changed on another screen keeps the typed text: Use mine saves it, Load the other takes theirs", async () => {
    const elsewhere = (text: string) => (slot = { ...slot, draft: { text, topic: null, by: "reid", edited: true } });
    for (const [choice, box] of [["Use mine", "Mine"], ["Load the other", "Theirs"]]) {
      closePost(host);
      await open();
      type("Mine");
      elsewhere("Theirs");
      refuse[DRAFT] = 409;
      await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
      await flush();
      expect([trouble(), area().value]).toEqual([expect.stringContaining("changed elsewhere"), "Mine"]);
      refuse = {};
      press(choice);
      await flush();
      expect([area().value, slot.draft.text, trouble(), state()]).toEqual([box, box, "", "Saved."]);
    }
  });
});

describe("the clipboard, the checks and the picture", () => {
  const files = { page: null, word: null, video: null, first_comment: null, draft_has_link: false };

  it("Open LinkedIn leaves the clipboard alone while a picture copy is on its way", async () => {
    await open();
    let landed: () => void = () => undefined;
    clipboard.mockImplementationOnce(() => new Promise<undefined>((r) => (landed = () => r(undefined))));
    k("step-picture").click();
    k("step-open").click();
    await flush();
    expect([openExternal.mock.calls.length, copied.copyText.mock.calls.length]).toEqual([1, 0]);
    landed();
    await flush();
    expect([copied.copyText.mock.calls.length, said()]).toEqual([0, expect.stringContaining("Paste the picture")]);
  });

  it("a picture that was downloaded instead says so, and Open LinkedIn may copy the text", async () => {
    await open();
    clipboard.mockRejectedValueOnce(new Error("no"));
    k("step-picture").click();
    await flush();
    expect(q('[data-step="picture"]')!.textContent).toContain("Downloaded");
    k("step-open").click();
    await flush();
    expect(copied.copyText).toHaveBeenCalledTimes(1);
  });

  it("YouTube Community is done only once the text was copied", async () => {
    await open({ platform: "yt_community", collab_steps: undefined }, { ...VIEW, channel_ids: { ae: "UCexample" } } as unknown as SocialView);
    copied.copyText.mockResolvedValueOnce(false);
    k("step-open").click();
    await flush();
    expect([said(), q('[data-step="open"]')!.classList.contains("is-done")]).toEqual([expect.stringContaining("refused the copy"), false]);
    k("copy-again").click();
    await flush();
    expect([said(), q('[data-step="open"]')!.classList.contains("is-done")]).toEqual([expect.stringContaining("Paste it there"), true]);
  });

  it("takes a check back when what the step used has changed", async () => {
    await open(DBX);
    for (const id of ["picture", "open", "comment"]) {
      k(`step-${id}`).click();
      await flush();
    }
    const done = () => [...host.querySelectorAll<HTMLElement>(".st-step.is-done")].map((s) => s.dataset.step);
    expect(done()).toEqual(["picture", "open", "comment"]);
    type("Other words");
    expect(done()).toEqual(["picture", "comment"]);
    slot = { ...slot, visual: { kind: "tool" }, collab_steps: { ...slot.collab_steps, first_comment: { text: "https://example.com/other", full: true } } };
    await redraw();
    expect(done()).toEqual([]);
  });

  it("a post with no text can be marked posted, from a quiet button, on the bar too", async () => {
    await open({ kind: "video", draft: null, has_draft: false });
    expect([k("step-posted").className.includes("btn-quiet"), q(".st-post-bar")!.hidden]).toEqual([true, false]);
    k("bar-posted").click();
    await flush();
    expect(calls("/v1/ae/social/posted")).toHaveLength(1);
  });

  const DUE = "2026-11-10T20:00:00Z";
  it("shows what an own post was asked with, and Posted never leads the bar while the box drafts it", async () => {
    await open({ kind: "own", channel: null, title: null, topic: null, draft: null, has_draft: false, asked: { at: DUE, topic: "Teapots that pour" }, draft_request: { state: "queued", at: DUE } });
    expect([q(".st-post-empty")!.textContent, q(".st-post-head")!.textContent]).toEqual([expect.stringContaining("Teapots that pour"), expect.stringContaining("Your own profile")]);
    expect([q(".st-post-bar .btn-primary"), q(".is-untexted")!.contains(k("bar-posted"))]).toEqual([null, true]);
  });

  it("a posted post says so above the card, with Reopen", async () => {
    await open({ state: "posted", posted: { at: DUE, url: null } });
    expect(q(".st-post-top")!.textContent).toMatch(/Posted Tue Nov 10Reopen$/);
    k("top-reopen").click();
    await flush();
    expect(calls("/v1/ae/social/reopen")).toHaveLength(1);
  });

  it("a failed picture can be tried again in the Files row, and every place follows", async () => {
    refuse["/v1/ae/social/visual/p1?part=0"] = 502;
    const answer = request.getMockImplementation() as (c: { path: string }) => Promise<unknown>;
    let broken = true;
    request.mockImplementation(async (c: { path: string }) => (broken && c.path.includes("/visual/") ? { ok: false, status: 502, body: {} } : answer(c)));
    await open();
    k("picture").click();
    expect([k("file-picture").textContent, k("retry-picture-panel").textContent, k("step-picture").textContent]).toEqual(["Retry", "Retry", "Retry"]);
    broken = false;
    k("file-picture").click();
    await flush();
    expect([k("file-picture").textContent, k("retry-picture-panel"), k("step-picture").textContent, q(".st-post-pic img") !== null]).toEqual(["Download", null, "Copy", true]);
  });

  it("the step and the Files row of a collaborator Short share one label, and a copied link is done", async () => {
    await open({ visual_label: "video_file", collab_steps: { ...files, page: "Example Page", video: { url: "https://example.com/short.mp4", name: "short.mp4" } } });
    openExternal.mockRejectedValueOnce(new Error("blocked"));
    k("step-video").click();
    await flush();
    expect([k("step-video").textContent, k("file-video").textContent, next()]).toEqual(["Copy link", "Copy link", ["video"]]);
    k("file-video").click();
    await flush();
    expect([copied.copyText.mock.calls.at(-1), q('[data-step="video"]')!.classList.contains("is-done")]).toEqual([["https://example.com/short.mp4"], true]);
  });

  it("Files lists the picture on a posted post too, and gets it together with the video", async () => {
    await open({ state: "posted", posted: { at: "2026-12-21T09:00:00Z", url: null, via: "page" }, visual_label: "video_file", collab_steps: { ...files, video: { url: "https://example.com/short.mp4", name: "short.mp4" } } });
    const clicks = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    expect([k("file-picture").textContent, q(".st-post-side")!.textContent]).toEqual(["Download", expect.stringContaining("PNG")]);
    k("files-all").click();
    await flush();
    expect([clicks.mock.calls.length, openExternal.mock.calls]).toEqual([1, [["https://example.com/short.mp4"]]]);
    clicks.mockRestore();
  });

  it("a picture pasted after the post was closed goes nowhere", async () => {
    await open({ visual: undefined });
    host.remove();
    const paste = Object.assign(new Event("paste"), { clipboardData: { files: [new File(["x"], "a.png", { type: "image/png" })], getData: () => "" } });
    const before = request.mock.calls.length;
    document.dispatchEvent(paste);
    await flush();
    expect([request.mock.calls.length, said()]).toEqual([before, ""]);
  });
});

describe("the first look, from the calendar's row", () => {
  const row = (fields: object = {}) => ({ ...post(), draft_preview: "Kettles, first lines", has_draft: true, ...fields });
  const viewOf = (...slots: object[]) => ({ ...VIEW, slots }) as unknown as SocialView;

  it("shows the channel, the due time and the first lines at once, with nothing to press or edit", async () => {
    const answer = hold(SLOT);
    await open({}, viewOf(row()));
    expect([q(".st-post-card")!.textContent, q(".st-post-when")!.textContent]).toEqual([expect.stringMatching(/Example Kitchen.*Kettles, first lines/), expect.stringContaining("Late since")]);
    expect([host.querySelectorAll("button, textarea, input").length, q('[role="status"]')!.textContent, q(".st-post-nopic") !== null]).toEqual([0, "Loading the post...", true]);
    await answer();
    expect([area().value, k("step-posted") !== null, host.textContent!.includes("Loading the post")]).toEqual(["Kettles are fine.", true, false]);
  });

  it("shows the title of a post with no draft, and the next post's row on the way to it", async () => {
    const answer = hold(SLOT);
    await open({}, viewOf(row({ draft_preview: null, has_draft: false }), row({ id: "p2", channel: null, draft_preview: "Teapots" })));
    expect(q(".st-post-empty")!.textContent).toBe("Kettles, compared");
    hold(SLOT);
    openPost(host, "p2", hooks);
    expect(q(".st-post-card")!.textContent).toMatch(/Your own profile.*Teapots/);
    await answer(); // the first post's late answer
    expect(q(".st-post-card")!.textContent).toContain("Teapots");
  });

  it("keeps the pop-up's way back, and a read that fails replaces it with Retry", async () => {
    delete hooks.posted;
    const answer = hold(SLOT);
    refuse[SLOT] = 500;
    await open({}, viewOf(row()));
    expect([...host.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Week"]);
    await answer();
    expect([q(".st-post-card"), host.textContent]).toEqual([null, expect.stringContaining("could not be read")]);
  });
});

describe("an answer that comes after the post was left", () => {
  /** The post was changed elsewhere, so "Load the other" is on screen. */
  const clash = async () => {
    await open();
    type("Mine");
    slot = { ...slot, draft: { text: "Theirs", topic: null, by: "reid", edited: true } };
    refuse[DRAFT] = 409;
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    await flush();
    refuse = {};
  };

  it("Load the other draws nothing over the post that is open now, so Posted marks that one", async () => {
    await clash();
    const answer = hold(SLOT);
    press("Load the other");
    openPost(host, "p2", hooks);
    await flush();
    const card = q(".st-post-card");
    await answer();
    expect(q(".st-post-card")).toBe(card);
    k("step-posted").click();
    await flush();
    expect(calls("/v1/ae/social/posted").map((c) => c.body.id)).toEqual(["p2"]);
  });

  it("a picture the clipboard refused is not downloaded any more", async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    await open();
    let no: () => void = () => undefined;
    clipboard.mockImplementationOnce(() => new Promise<undefined>((_, reject) => (no = () => reject(new Error("no")))));
    k("step-picture").click();
    await flush();
    closePost(host);
    no();
    await flush();
    expect(click).not.toHaveBeenCalled();
    click.mockRestore();
  });

  it("Get all opens no more files", async () => {
    await open({ visual_label: "video_file", collab_steps: { page: null, word: null, video: { url: "https://example.com/short.mp4", name: "short.mp4" }, full_file: { url: "https://example.com/full.mp4", name: "full.mp4" }, first_comment: null, draft_has_link: false } });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    let opened: () => void = () => undefined;
    openExternal.mockImplementationOnce(() => new Promise<undefined>((r) => (opened = () => r(undefined))));
    k("files-all").click();
    await flush();
    closePost(host);
    opened();
    await flush();
    expect(openExternal).toHaveBeenCalledTimes(1);
    click.mockRestore();
  });
});

describe("the thumbnails under Files (2026-12-29)", () => {
  const SHORT = { id: "short", name: "Short thumbnail", key: "aaaaaaaaaaa" };
  const VIDEO = { id: "video", name: "Video thumbnail", key: "bbbbbbbbbbb" };
  const FIELDS = { kind: "short", anchor: SHORT.key, visual: { kind: "thumbnail", key: SHORT.key }, thumbnails: [SHORT, VIDEO], collab_steps: { page: null, word: null, video: { name: null, url: null }, first_comment: null, draft_has_link: false } };
  const rows = () => [...host.querySelectorAll(".st-post-row")].map((r) => [r.querySelector("b")!.textContent, r.querySelector("small")!.textContent, r.querySelector("button")?.textContent ?? null]);
  const paths = () => request.mock.calls.map(([c]) => (c as { path: string }).path).filter((p) => p.includes("/visual/"));
  /** The picture requests whose path has *words* answer with this status until it is taken away. */
  let bad: Record<string, number> = {};
  let saved: string[] = [];
  let click: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    bad = {};
    saved = [];
    const plain = request.getMockImplementation() as (c: { path: string }) => Promise<any>;
    request.mockImplementation(async (c: { path: string }) => {
      const status = c.path.includes("/visual/") ? Object.entries(bad).find(([words]) => c.path.endsWith(words))?.[1] : undefined;
      if (status) return { ok: false, status, body: {} };
      const answer = await plain(c);
      return c.path.includes("/visual/") ? { ...answer, body: { ...answer.body, type: "image/jpeg" } } : answer;
    });
    click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) { saved.push(this.download); });
  });
  afterEach(() => click.mockRestore());

  it("shows a row for each with its small picture, in place of the plain one", async () => {
    await open(FIELDS);
    expect(rows()).toEqual([["Short thumbnail", "JPG", "Download"], ["Video thumbnail", "JPG", "Download"], ["Short video", "Not archived yet", null]]);
    expect(host.querySelectorAll(".st-post-row.has-pic > img.st-file-pic")).toHaveLength(2);
    expect([k("file-thumb-short"), k("file-thumb-video")].map((b) => b.getAttribute("aria-label"))).toEqual(["Download: Short thumbnail", "Download: Video thumbnail"]);
    expect(paths()).toEqual(expect.arrayContaining(["/v1/ae/social/visual/p1/0", "/v1/ae/social/visual/p1/0?thumb=short", "/v1/ae/social/visual/p1/0?thumb=video"]));
  });

  it("gives each file a name that tells which it is, also after a very long title", async () => {
    await open({ ...FIELDS, title: "Kettles, compared by someone with far too much time and a great many kettles" });
    k("file-thumb-short").click();
    k("file-thumb-video").click();
    expect(saved).toEqual([expect.stringMatching(/^short-thumbnail-kettles-compared-.*\.jpg$/), expect.stringMatching(/^video-thumbnail-kettles-compared-.*\.jpg$/)]);
  });

  it("a video post downloads its own picture once, for the card and the row", async () => {
    await open({ anchor: VIDEO.key, visual: { kind: "thumbnail", key: VIDEO.key }, thumbnails: [VIDEO] });
    expect([rows(), paths()]).toEqual([[["Video thumbnail", "JPG", "Download"]], ["/v1/ae/social/visual/p1/0"]]);
  });

  it("says Loading with Download off, in a box of the same size, until the picture is here", async () => {
    let release: () => void = () => undefined;
    const plain = request.getMockImplementation() as (c: object) => Promise<any>;
    request.mockImplementation(async (c: { path: string }) => {
      if (c.path.endsWith("thumb=video")) await new Promise<void>((r) => (release = r));
      return plain(c);
    });
    await open(FIELDS);
    expect([rows()[1], k("file-thumb-video").disabled, q(".has-pic > div.st-file-pic") !== null]).toEqual([["Video thumbnail", "Loading...", "Download"], true, true]);
    release();
    await flush();
    expect([rows()[1], k("file-thumb-video").disabled]).toEqual([["Video thumbnail", "JPG", "Download"], false]);
  });

  it("a 404 takes the row away, and it stays away while the open post asks again", async () => {
    bad = { "thumb=video": 404 };
    await open(FIELDS);
    expect(rows().map(([name]) => name)).toEqual(["Short thumbnail", "Short video"]);
    expect(k("files-all")).toBeNull();
    openPost(host, "p1", hooks);
    await vi.advanceTimersByTimeAsync(0);
    expect(rows().map(([name]) => name)).not.toContain("Video thumbnail");
    bad = {};
    openPost(host, "p1", hooks);
    await flush();
    expect(rows().map(([name]) => name)).toEqual(["Short thumbnail", "Video thumbnail", "Short video"]);
  });

  it("another failure says so with Retry, which loads that one again", async () => {
    bad = { "thumb=short": 502 };
    await open(FIELDS);
    expect([rows()[0], k("file-thumb-short").getAttribute("aria-label")]).toEqual([["Short thumbnail", "It could not load", "Retry"], "Retry: Short thumbnail"]);
    bad = {};
    k("file-thumb-short").click();
    expect(rows()[0]).toEqual(["Short thumbnail", "Loading...", "Download"]);
    await flush();
    expect([rows()[0], paths().filter((p) => p.endsWith("thumb=video"))]).toEqual([["Short thumbnail", "JPG", "Download"], ["/v1/ae/social/visual/p1/0?thumb=video"]]);
  });

  it("Retry on a video post's row brings the card's picture back too", async () => {
    bad = { "/p1/0": 502 };
    await open({ anchor: VIDEO.key, visual: { kind: "thumbnail", key: VIDEO.key }, thumbnails: [VIDEO] });
    expect([rows(), k("step-picture").textContent]).toEqual([[["Video thumbnail", "It could not load", "Retry"]], "Retry"]);
    bad = {};
    k("file-thumb-video").click();
    await flush();
    expect([rows(), k("step-picture").textContent, q(".st-post-pic img") !== null]).toEqual([[["Video thumbnail", "JPG", "Download"]], "Copy", true]);
  });

  it("a picture the browser cannot show becomes a failed row", async () => {
    await open(FIELDS);
    q("img.st-file-pic")!.dispatchEvent(new Event("error"));
    expect(rows()[0]).toEqual(["Short thumbnail", "It could not load", "Retry"]);
  });

  it("Get all counts and saves each picture once, then opens the files", async () => {
    await open({ ...FIELDS, collab_steps: { ...FIELDS.collab_steps, video: { name: "s.mp4", url: "https://example.com/s.mp4" } } });
    expect(k("files-all").textContent).toBe("Get all 3");
    k("files-all").click();
    await flush();
    expect(saved).toEqual(["short-thumbnail-kettles-compared.jpg", "video-thumbnail-kettles-compared.jpg"]);
    expect(openExternal.mock.calls).toEqual([["https://example.com/s.mp4"]]);
  });

  it("Get all says which picture it could not get", async () => {
    bad = { "thumb=video": 502 };
    await open(FIELDS);
    k("files-all").click();
    await flush();
    expect([saved, said()]).toEqual([["short-thumbnail-kettles-compared.jpg"], "Could not download: Video thumbnail."]);
  });

  it("refuses a thumbnail part from another video, and takes one that names none", async () => {
    const plain = request.getMockImplementation() as (c: object) => Promise<any>;
    let named: Record<string, string> = { "thumb=short": SHORT.key, "thumb=video": "zzzzzzzzzzz" };
    request.mockImplementation(async (c: { path: string }) => {
      const answer = await plain(c);
      const id = Object.entries(named).find(([words]) => c.path.endsWith(words))?.[1];
      return id ? { ...answer, body: { ...answer.body, video_id: id } } : answer;
    });
    await open(FIELDS);
    expect(rows().slice(0, 2)).toEqual([["Short thumbnail", "JPG", "Download"], ["Video thumbnail", "It could not load", "Retry"]]);
    named = {};
    k("file-thumb-video").click();
    await flush();
    expect(rows()[1]).toEqual(["Video thumbnail", "JPG", "Download"]);
  });

  it("refuses a later part that names another video", async () => {
    const plain = request.getMockImplementation() as (c: object) => Promise<any>;
    request.mockImplementation(async (c: { path: string }) => {
      const answer = await plain(c);
      if (!c.path.includes("thumb=video")) return answer;
      return { ...answer, body: { ...answer.body, parts: 2, video_id: c.path.includes("/1?") ? "zzzzzzzzzzz" : VIDEO.key } };
    });
    await open(FIELDS);
    expect(rows()[1]).toEqual(["Video thumbnail", "It could not load", "Retry"]);
  });

  const OTHER = { visual: { kind: "made", key: "c1:1111111111111111" }, visual_choice: "c1", visuals: [{ id: "c1", kind: "picture", label: "Your picture", key: "1111111111111111" }] };

  it("Get all waits for a picture still on its way", async () => {
    let release: () => void = () => undefined;
    const plain = request.getMockImplementation() as (c: object) => Promise<any>;
    request.mockImplementation(async (c: { path: string }) => {
      if (c.path.includes("/p1/0") && !c.path.includes("thumb=")) await new Promise<void>((r) => (release = r));
      return plain(c);
    });
    await open({ ...FIELDS, ...OTHER });
    k("files-all").click();
    await flush();
    expect(saved).toEqual([]);
    release();
    await flush();
    expect(saved).toEqual(["kettles-compared.jpg", "short-thumbnail-kettles-compared.jpg", "video-thumbnail-kettles-compared.jpg"]);
  });

  it("Get all names a post picture that failed", async () => {
    bad = { "c=c1": 502 };
    await open({ ...FIELDS, ...OTHER });
    k("files-all").click();
    await flush();
    expect([saved, said()]).toEqual([["short-thumbnail-kettles-compared.jpg", "video-thumbnail-kettles-compared.jpg"], "Could not download: Your picture."]);
  });

  it("Get all saves the post's other picture beside the thumbnails", async () => {
    const made = { visual: { kind: "made", key: "c1:1111111111111111" }, visual_choice: "c1", visuals: [{ id: "c1", kind: "picture", label: "Your picture", key: "1111111111111111" }] };
    await open({ ...FIELDS, ...made });
    expect(rows().map(([name]) => name)).toEqual(["Your picture", "Short thumbnail", "Video thumbnail", "Short video"]);
    k("files-all").click();
    await flush();
    expect(saved).toEqual(["kettles-compared.jpg", "short-thumbnail-kettles-compared.jpg", "video-thumbnail-kettles-compared.jpg"]);
  });
});

describe("a way out while the post changes", () => {
  const POSTED = "/v1/ae/social/posted";
  const DO: [string, string, () => void][] = [
    ["Posted", POSTED, () => k("step-posted").click()],
    ["Skip", "/v1/ae/social/skip", () => { k("skip").click(); k("skip-now").click(); }],
    ["Move", "/v1/ae/social/reschedule", () => { k("move").click(); k("move-now").click(); }],
  ];

  it.each(DO)("%s that waits for its save still happens, then the way out goes", async (_name, path, act) => {
    await open();
    type("Kettles are great.");
    const saved = hold(DRAFT);
    act();
    const [first, out] = [vi.fn(), vi.fn()];
    leavePost(host, first);
    leavePost(host, out);
    await flush();
    expect([calls(path).length, out.mock.calls.length]).toEqual([0, 0]);
    await saved();
    expect([calls(DRAFT).at(-1)!.body.text, calls(path).length, first.mock.calls.length, out.mock.calls.length]).toEqual(["Kettles are great.", 1, 0, 1]);
  });

  it("Reopen is waited for too", async () => {
    await open({ state: "skipped" });
    const reopened = hold("/v1/ae/social/reopen");
    k("reopen").click();
    const out = vi.fn();
    leavePost(host, out);
    await flush();
    expect(out).not.toHaveBeenCalled();
    await reopened();
    expect(out).toHaveBeenCalledTimes(1);
  });

  it("goes where the person asked, not to Posted's next post", async () => {
    await open();
    const [onward, out] = [vi.fn(), vi.fn(() => closePost(host))];
    hooks.posted!.go = () => leavePost(host, onward);
    const marked = hold(POSTED);
    k("step-posted").click();
    leavePost(host, out);
    await marked();
    expect([onward.mock.calls.length, out.mock.calls.length]).toEqual([0, 1]);
  });

  it("stays when the change failed, with the reason", async () => {
    await open();
    const marked = hold(POSTED);
    refuse[POSTED] = 500;
    k("step-posted").click();
    const out = vi.fn();
    leavePost(host, out);
    await marked();
    expect([out.mock.calls.length, said()]).toEqual([0, expect.stringContaining("Could not mark it posted")]);
    leavePost(host, out);
    await flush();
    expect(out).toHaveBeenCalledTimes(1);
  });

  it("a change nobody answers ends after a minute, says it may have gone through, and lets the person leave", async () => {
    await open();
    hold(POSTED);
    k("step-posted").click();
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS);
    await flush();
    expect([said(), area().readOnly]).toEqual([expect.stringContaining("may or may not have gone through"), false]);
    const out = vi.fn();
    leavePost(host, out);
    expect(out).toHaveBeenCalledTimes(1);
  });

  it("a calendar that cannot be read after Skip does not undo it on screen", async () => {
    await open();
    vi.mocked(hooks.changed).mockRejectedValueOnce(new Error("down"));
    k("skip").click();
    slot = { ...slot, state: "skipped" };
    k("skip-now").click();
    await flush();
    expect([said(), k("reopen") !== null, area().readOnly]).toEqual(["", true, true]);
  });

  it.each(DO.slice(0, 2))("%s makes the text read only, and a failure gives it back with the cursor", async (_name, path, act) => {
    await open();
    type("Kettles are great.");
    area().focus();
    area().setSelectionRange(3, 3);
    const ended = hold(path);
    refuse[path] = 500;
    act();
    await flush();
    expect([calls(path).length, area().readOnly]).toEqual([1, true]);
    k("bold").click(); // the other ways to change the text are off too
    expect(area().value).toBe("Kettles are great.");
    await ended();
    expect([area().readOnly, area().value, area().selectionStart]).toEqual([false, "Kettles are great.", 3]);
  });

  it("the text of a post that is posted now stays read only, and Reopen gives it back", async () => {
    delete hooks.posted;
    await open();
    const answer = request.getMockImplementation() as (c: any) => Promise<unknown>;
    request.mockImplementation(async (c: any) => {
      if (c.path === POSTED) slot = { ...slot, state: "posted" };
      if (c.path === "/v1/ae/social/reopen") slot = { ...slot, state: "planned" };
      return answer(c);
    });
    k("step-posted").click();
    await flush();
    expect([area().readOnly, k("reopen") !== null]).toEqual([true, true]);
    k("reopen").click();
    await flush();
    expect(area().readOnly).toBe(false);
  });
});

describe("Discard while a write is on its way", () => {
  it("waits for it, writes nothing newer, and the text that landed is the post's text", async () => {
    await open();
    refuse[DRAFT] = 500;
    type("Landed");
    leavePost(host, go);
    await flush();
    expect(guard()).not.toBeNull();
    refuse = {};
    const landed = hold(DRAFT);
    press("Save now");
    type("Landed, and more");
    press("Discard");
    await flush();
    expect(go).not.toHaveBeenCalled();
    await landed();
    expect([go.mock.calls.length, calls(DRAFT).map((c) => c.body.text)]).toEqual([1, ["Landed", "Landed"]]);
    openPost(host, "p1", hooks);
    await flush();
    expect([area().value, state(), said()]).toEqual(["Landed", "Saved.", ""]);
  });

  it("the box is read-only while it waits, and open again when the action it was for fails", async () => {
    await open();
    refuse = { [DRAFT]: 500, "/v1/ae/social/skip": 500 };
    type("Precious");
    k("step-posted").click();
    await flush();
    refuse = { "/v1/ae/social/posted": 500 };
    const landed = hold(DRAFT);
    press("Save now");
    expect(area().readOnly).toBe(false);
    press("Discard");
    await flush();
    expect(area().readOnly).toBe(true);
    await landed();
    expect([said(), area().readOnly]).toEqual([expect.stringContaining("Could not mark it posted"), false]);
  });
});

describe("small things kept from the old editor", () => {
  it("the pop-up's back button keeps the focus through a redraw", async () => {
    hooks.posted = undefined;
    await open({ kind: "video", ...DBX });
    const back = q(".st-post-back")!;
    back.focus();
    await redraw();
    expect([q(".st-post-back") === back, document.activeElement === q(".st-post-back")]).toEqual([false, true]);
  });

  it("the starter text again is saved over the draft there is by then", async () => {
    await open({ draft: null, has_draft: false, due: "2026-11-25T17:00:00Z", kind: "tool", tool: "Kettle tool" });
    press("Write it myself");
    const starter = area().value;
    expect([starter.trim() === "", state()]).toEqual([false, "Starter text: edit it before you post."]);
    type("Edited");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    await flush();
    type(starter);
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    await flush();
    expect([calls(DRAFT).map((c) => c.body.text), state()]).toEqual([["Edited", starter], "Saved."]);
  });

  it("Keep mine saves the typed text over a draft that arrived", async () => {
    await open();
    type("Mine");
    slot = { ...slot, draft: { text: "The box's draft", topic: null, by: "auto", edited: false } };
    refuse[DRAFT] = 409;
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    await flush();
    expect(trouble()).toContain("The draft is ready.");
    refuse = {};
    press("Keep mine");
    await flush();
    expect([area().value, slot.draft.text, trouble(), state()]).toEqual(["Mine", "Mine", "", "Saved."]);
  });

  it("Add to post saves once on a double press, and is off once the line is there", async () => {
    await open({ diagram_steps: { url: "https://example.com/d" } });
    const saved = hold(DRAFT);
    k("closing").click();
    k("closing").click();
    await saved();
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS * 2);
    expect([calls(DRAFT).length, area().value, k("closing").textContent, k("closing").disabled]).toEqual([1, `Kettles are fine.\n\n${CLOSING_LINE}`, "Added", true]);
  });

  it("the link warning goes when the link does, also after a redraw", async () => {
    await open({ ...DBX, visual_label: "video_file", draft: { text: "See https://example.com", topic: null, by: "reid", edited: true }, collab_steps: { page: "Example Page", word: null, video: { name: "a.mp4", url: "https://example.com/a.mp4" }, first_comment: null, draft_has_link: true } });
    const hidden = () => q(".st-post-warn")!.hidden;
    expect(hidden()).toBe(false);
    type("No link here");
    expect(hidden()).toBe(true);
    await redraw();
    expect(hidden()).toBe(true);
    type("Back: http://example.com");
    expect(hidden()).toBe(false);
  });

  it("the bar says why its picture button is off, and a chip in the panel closes the menu", async () => {
    await open({ visual: undefined, visuals: [], visual_note: "Once the video is public" });
    expect(q('[data-step="picture"] small')!.textContent).toContain("Once the video is public");
    expect([k("bar-picture").textContent, q(".st-post-bar-why")!.textContent]).toEqual(["Copy picture", expect.stringMatching(/^Picture: once the video is public/)]);
    k("bar-more").click();
    k("move").click();
    expect([k("bar-more").getAttribute("aria-expanded"), k("move-now") !== null]).toEqual(["false", true]);
  });

  it("the bar's More holds the rest, and stays as it was through a redraw", async () => {
    await open(DBX);
    expect(k("more-text")).toBeNull();
    k("bar-more").click();
    expect(["more-comment", "more-text", "more-move", "more-skip"].map((key) => k(key)?.textContent)).toEqual([undefined, "Copy the text", "Move", "Skip"]);
    await redraw();
    expect([k("bar-more").getAttribute("aria-expanded"), k("more-text") !== null]).toEqual(["true", true]);
    k("bar-more").click();
    expect(k("more-text")).toBeNull();
  });
});

describe("deleting a post", () => {
  const DELETE = "/v1/ae/social/delete";
  const MINE = { kind: "own", deletable: true };
  const ask = () => k("delete").click();

  it("is offered only where the server says so: not on a planned post of the week, nor by an older server", async () => {
    for (const fields of [{}, { deletable: false }, { deletable: false, state: "posted" }]) {
      await open(fields);
      k("bar-more")?.click();
      expect([k("delete"), k("more-delete")]).toEqual([null, null]);
    }
    await open(MINE);
    expect(k("delete").textContent).toBe("Delete");
    k("bar-more").click();
    k("more-delete").click();
    expect(document.activeElement).toBe(k("delete-keep")); // never on the red button
  });

  it("asks once in place, sends nothing before the yes, and Keep it goes back to the chip", async () => {
    await open(MINE);
    ask();
    expect(q(".st-post-ask-del p")!.textContent).toBe("Delete this post? Its text, pictures and sources go too. This cannot be undone.");
    expect(k("delete").getAttribute("aria-expanded")).toBe("true");
    k("delete-keep").click();
    expect([q(".st-post-ask-del"), document.activeElement, calls(DELETE).length]).toEqual([null, k("delete"), 0]);
    ask();
    k("delete-now").click();
    await flush();
    expect(calls(DELETE).map((c) => c.body)).toEqual([{ id: "p1" }]);
    expect(hooks.deleted).toHaveBeenCalledExactlyOnceWith("Post deleted.", null);
    expect([host.childElementCount, host.dataset.slot]).toEqual([0, undefined]);
  });

  it("a skipped post's own page has it too", async () => {
    await open({ ...MINE, state: "skipped" });
    ask();
    k("delete-now").click();
    await flush();
    expect(calls(DELETE)).toHaveLength(1);
  });

  it("locks the post while it runs, like Skip, and a second press does nothing", async () => {
    await open(MINE);
    ask();
    const answer = hold(DELETE);
    k("delete-now").click();
    k("delete-now").click();
    await flush();
    expect([k("delete-now").disabled, k("delete-now").textContent, k("delete-keep").disabled, k("step-posted").disabled, area().readOnly]).toEqual([true, "Deleting...", true, true, true]);
    await answer();
    expect(calls(DELETE)).toHaveLength(1);
  });

  it("never saves typed text once Delete is pressed, and no error of a save follows", async () => {
    await open(MINE);
    type("Kettles are great."); // its pause is not over
    ask();
    const answer = hold(DELETE);
    k("delete-now").click();
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS * 3);
    await answer();
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS * 3);
    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("pagehide"));
    await flush();
    expect([calls(DRAFT).length, calls(DELETE).length]).toEqual([0, 1]);
    // Nothing of it is kept: the same id opened again starts from the server's text.
    await open(MINE);
    expect(area().value).toBe("Kettles are fine.");
  });

  it("waits for a save that is on its way", async () => {
    await open(MINE);
    const saved = hold(DRAFT);
    type("Kettles are great.");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    ask();
    k("delete-now").click();
    await flush();
    expect(calls(DELETE)).toHaveLength(0);
    await saved();
    expect([calls(DRAFT).length, calls(DELETE).length]).toEqual([1, 1]);
  });

  it("that fails says why, keeps the text and saves it after all", async () => {
    await open(MINE);
    type("Kettles are great.");
    ask();
    refuse[DELETE] = 409;
    k("delete-now").click();
    await flush();
    expect(said()).toContain("Could not delete it (disk full");
    expect([area().value, area().readOnly, k("delete-now").disabled, k("delete-now").textContent]).toEqual(["Kettles are great.", false, false, "Delete post"]);
    expect(hooks.deleted).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    expect(calls(DRAFT).map((c) => c.body.text)).toEqual(["Kettles are great."]);
  });

  it("that gets no answer says it may have gone through; one that finds no post is done", async () => {
    await open(MINE);
    ask();
    hold(DELETE);
    k("delete-now").click();
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS);
    expect(said()).toContain("may or may not have gone through (delete it)");
    refuse[DELETE] = refuse[SLOT] = 404;
    k("delete-now").click();
    await flush();
    expect(hooks.deleted).toHaveBeenCalledOnce();
  });

  it.each([["is still there", 0], ["cannot be read", 502]])("answered 404 while the post %s: nothing was deleted, and the text can be edited and saved", async (_name, read) => {
    await open(MINE);
    type("Kettles are great.");
    ask();
    refuse[DELETE] = 404; // a server without the route says the same
    refuse[SLOT] = read;
    k("delete-now").click();
    await flush();
    expect(hooks.deleted).not.toHaveBeenCalled();
    expect(said()).toContain("It was not deleted");
    expect([area().value, area().readOnly, k("delete-now").disabled]).toEqual(["Kettles are great.", false, false]);
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    expect(calls(DRAFT).map((c) => c.body.text)).toEqual(["Kettles are great."]);
  });

  it("no save starts while it runs, also not by opening LinkedIn or by leaving", async () => {
    await open(MINE);
    type("Kettles are great.");
    ask();
    const answer = hold(DELETE);
    k("delete-now").click();
    await flush();
    k("step-open").click();
    leavePost(host, vi.fn());
    window.dispatchEvent(new Event("pagehide"));
    await flush();
    expect([openExternal.mock.calls.length, calls(DRAFT).length]).toEqual([1, 0]);
    refuse[DELETE] = 409;
    await answer();
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    expect(calls(DRAFT)).toHaveLength(1); // it failed, so the text is saved after all
  });

  it("hands on the way out that was pressed meanwhile, and takes the post out of the shared view", async () => {
    const view = { ...VIEW, slots: [post(MINE), post({ id: "p2" })] } as unknown as SocialView;
    await open(MINE, view);
    ask();
    const answer = hold(DELETE);
    k("delete-now").click();
    await flush();
    const out = vi.fn();
    leavePost(host, out);
    expect(out).not.toHaveBeenCalled();
    await answer();
    expect(hooks.deleted).toHaveBeenCalledWith("Post deleted.", out);
    expect(view.slots.map((s) => s.id)).toEqual(["p2"]);
  });

  it("on another screen: opening it, or reading it again, says it was deleted and leaves", async () => {
    refuse[SLOT] = 404;
    await open(MINE);
    expect(hooks.deleted).toHaveBeenLastCalledWith("This post was deleted.", null);
    delete refuse[SLOT];
    await open({ ...MINE, check: { state: "queued", error: null, at: null, stale: false, hashtags: [] } });
    refuse[SLOT] = 404;
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS);
    await flush();
    expect(hooks.deleted).toHaveBeenCalledTimes(2);
    delete refuse[SLOT];
    await open({ ...MINE, ...DBX });
    refuse[SLOT] = 404;
    await redraw();
    expect(hooks.deleted).toHaveBeenCalledTimes(3);
  });

  it("on another screen, with typed text here: the text stays to be copied", async () => {
    await open(MINE);
    refuse[SLOT] = refuse[DRAFT] = refuse["/v1/ae/social/skip"] = 404;
    type("Kettles are great.");
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    expect(trouble()).toContain("this post was deleted");
    expect([area().value, (hooks.deleted as ReturnType<typeof vi.fn>).mock.calls.length]).toEqual(["Kettles are great.", 0]);
  });

  it("on another screen, while the text here is being saved: the page stays, and the text with it", async () => {
    await open({ ...MINE, check: { state: "queued", error: null, at: null, stale: false, hashtags: [] } });
    type("Kettles are great.");
    const saved = hold(DRAFT);
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    refuse[SLOT] = refuse[DRAFT] = 404;
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS);
    expect([calls(DRAFT).length, state()]).toEqual([1, "Saving..."]);
    expect(said()).toContain("Copy the text if you still need it");
    await saved();
    expect([area().value, trouble(), (hooks.deleted as ReturnType<typeof vi.fn>).mock.calls.length]).toEqual(["Kettles are great.", expect.stringContaining("this post was deleted"), 0]);
  });

  it("on another screen, found on opening it again: text kept from before can be copied, then given up", async () => {
    await open(MINE);
    type("Kettles are great.");
    refuse[SLOT] = refuse[DRAFT] = 404;
    closePost(host); // the page was drawn again: the text goes out, and is refused
    await flush();
    await open(MINE);
    expect([area().value, area().readOnly, (hooks.deleted as ReturnType<typeof vi.fn>).mock.calls.length]).toEqual(["Kettles are great.", true, 0]);
    press("Copy the text");
    expect(copied.copyText.mock.calls[0][0]).toBe("Kettles are great.");
    press("Go back");
    expect(hooks.deleted).toHaveBeenCalledExactlyOnceWith("This post was deleted.", null);
  });
});
