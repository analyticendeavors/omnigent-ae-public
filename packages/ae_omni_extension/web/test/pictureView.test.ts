// @vitest-environment jsdom
// A post's pictures (2026-12-22): shown whole with the others in a row under them, and at full size over the page.
// Invented posts only.
import { openPictureView } from "../src/social/pictureView";
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

import css from "../src/style.css?raw";
import type { SocialView } from "../src/api";
import { closePost, openPost } from "../src/social/post";
import { resetSavers } from "../src/social/postSave";
import { DRAFT_POLL_MS } from "../src/social/postText";
import { REQUEST_TIMEOUT_MS } from "../src/requestTimeout";
import { SETTLE_MS } from "../src/socialPicker";
import { resetPosted } from "../src/socialPosted";
import { resetVisuals, sizeIn } from "../src/socialVisual";

const NOW = Date.parse("2026-11-11T20:00:00Z");
const made = (n: number, more: object = {}) => ({ id: `c${n}`, kind: "diagram", label: `Kettle chart ${n}`, key: String(n).repeat(16), ...more });
const some = (n: number) => Array.from({ length: n }, (_, i) => made(i + 1));
const VIEW = { rules: { tz: "UTC" }, slots: [], channel_ids: {}, channel_names: {} } as unknown as SocialView;

let slot: any;
let host: HTMLElement;
let request: ReturnType<typeof vi.fn>;
let live: Set<string>;
let made_: number;
let broken: (path: string) => boolean;
let refuse: boolean;
let images: HTMLImageElement[];
/** Whether an image of the view loads by itself (a GIF is loaded by hand), and the pixels each kind has. */
let loads: (img: HTMLImageElement) => boolean;
let pixels: (img: HTMLImageElement) => [number, number];
/** What the server sends for a picture. */
let bytes: string;

const flush = async () => { for (let i = 0; i < 8; i++) await vi.advanceTimersByTimeAsync(0); };
const settle = async () => { await vi.advanceTimersByTimeAsync(SETTLE_MS); await flush(); };
const k = (key: string) => host.querySelector(`[data-k="${key}"]`) as HTMLButtonElement;
const view = () => document.querySelector<HTMLElement>(".st-pv");
const v = (sel: string) => view()?.querySelector(sel) as HTMLElement;
const key = (name: string, more: KeyboardEventInit = {}) => {
  const event = new KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true, ...more });
  (document.activeElement ?? document.body).dispatchEvent(event);
  return event;
};
const picks = () => request.mock.calls.filter(([c]) => c.path.endsWith("/visual-choice")).map(([c]) => c.body.choice);
const paths = () => request.mock.calls.map(([c]) => c.path as string);

const open = async (fields: object = {}) => {
  const visuals = (fields as any).visuals ?? some(3);
  slot = {
    id: "p1", kind: "own", platform: "linkedin", channel: "ae", anchor: "a", due: new Date(NOW + 9e7).toISOString(), skippable: false, state: "planned", rescheduled: false,
    orphan: false, draft_error: null, title: "Kettles", tool: null, url: null, topic: null, posted: null, has_draft: true, draft: { text: "Kettles are fine.", topic: null, by: "auto", edited: false },
    visuals, visual_choice: "c1", visual_choice_by: "auto", visual: { kind: "made", key: `c1:${"1".repeat(16)}` }, ...fields,
  };
  openPost(host, "p1", { context: { server: { request }, navigation: { openExternal: vi.fn(), share: vi.fn(async () => ({ available: false })) } } as unknown as ExtensionContext, view: () => VIEW, changed: async () => undefined, closed: () => undefined, deleted: () => undefined });
  await flush();
};

/** A post the box is drafting: it is read again, and drawn again when the text is there. */
const openPolled = () => open({ has_draft: false, draft: null, draft_request: { state: "queued", topic: "Kettles", at: NOW } });
/** Wait until the next read is only *ms* away. */
const beforePoll = async (ms: number) => { await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS - ms); };
/** The text is there, and the post with *fields* is drawn again, *ms* from now. */
const redrawn = async (fields: object, ms = DRAFT_POLL_MS) => {
  slot = { ...slot, has_draft: true, draft: { text: "Drafted.", topic: null, by: "auto", edited: false }, draft_request: null, ...fields };
  await vi.advanceTimersByTimeAsync(ms);
  await flush();
  expect(host.querySelector<HTMLTextAreaElement>(".sv-ed-text")!.value).toBe("Drafted.");
};
/** The answers for *what* wait for the returned function. */
const hold = (what: string) => {
  const plain = request.getMockImplementation() as (call: any) => Promise<any>;
  const waiting: (() => void)[] = [];
  request.mockImplementation(async (call: any) => {
    if (call.path.includes(what) && !call.path.includes("preview")) await new Promise<void>((r) => waiting.push(r));
    return plain(call);
  });
  return async () => { for (const go of waiting) go(); await flush(); };
};
/** The last GIF that was put in an image, also when it is not on the page yet. */
const gif = () => images.filter((img) => img.className === "is-motion").at(-1)!;

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, toFake: ["Date", "setTimeout", "clearTimeout"] });
  resetSavers(); resetPosted(); resetVisuals();
  live = new Set();
  made_ = 0;
  broken = () => false;
  refuse = false;
  images = [];
  loads = (img) => img.className !== "is-motion";
  pixels = () => [0, 0];
  bytes = "PNG";
  const create = Document.prototype.createElement;
  document.createElement = function (this: Document, ...args: [string]) {
    const node = create.apply(this, args);
    if (node instanceof HTMLImageElement) {
      images.push(node);
      Object.defineProperty(node, "src", {
        get: () => node.getAttribute("src") ?? "",
        set: (src: string) => {
          node.setAttribute("src", src);
          if (loads(node)) queueMicrotask(() => node.dispatchEvent(new Event("load")));
        },
      });
      Object.defineProperties(node, { naturalWidth: { get: () => pixels(node)[0] }, naturalHeight: { get: () => pixels(node)[1] } });
    }
    return node;
  } as typeof document.createElement;
  URL.createObjectURL = vi.fn(() => { const url = `blob:${(made_ += 1)}`; live.add(url); return url; });
  URL.revokeObjectURL = vi.fn((url: string) => void live.delete(url));
  request = vi.fn(async ({ path }: { path: string }) => {
    if (path.includes("/social/visual/")) return broken(path) ? { ok: false, status: 502, body: {} } : { ok: true, status: 200, body: { type: path.includes("motion") ? "image/gif" : "image/png", size: 3, parts: 1, part: 0, data: btoa(bytes) } };
    if (path.endsWith("/visual-choice") && refuse) return { ok: false, status: 409, body: { error: { code: "conflict", message: "closed" } } };
    return { ok: true, status: 200, body: path.endsWith("/slot") ? structuredClone(slot) : { ok: true } };
  });
  host = document.createElement("div");
  document.body.replaceChildren(host);
});
afterEach(() => {
  closePost(host);
  Reflect.deleteProperty(document, "createElement");
  vi.useRealTimers();
});

describe("the picture in the post", () => {
  it("is drawn whole: no rule cuts it or caps its width", () => {
    const rules = [...css.matchAll(/([^{}]*(?:st-pic-|sv-pick|st-pv)[^{}]*)\{([^{}]*)\}/g)];
    expect(rules.length).toBeGreaterThan(10);
    for (const [, name, body] of rules) {
      expect(body, name).not.toMatch(/object-fit:\s*cover/);
      expect(body, name).not.toMatch(/1200 \/ 627/);
      if (/img/.test(name) && !/st-pv/.test(name)) expect(body, name).not.toMatch(/max-(width|height)/);
    }
  });

  it.each([2, 3, 4, 5, 6])("shows a row of %i under it without opening Change it", async (n) => {
    await open({ visuals: some(n) });
    expect(host.querySelectorAll('.sv-pick-strip:not([hidden]) [role="radio"]')).toHaveLength(n);
    expect(host.querySelector(".st-pic-bar")!.textContent).toBe(`${n} pictures to pick fromFull size`);
  });

  it("has no row for one picture, and it still opens at full size", async () => {
    await open({ visuals: some(1) });
    expect(host.querySelector<HTMLElement>(".sv-pick-strip")!.hidden).toBe(true);
    expect(host.querySelector(".st-pic-bar b")!.textContent).toBe("Kettle chart 1");
    k("full-size").click();
    await flush();
    expect(v("h2").textContent).toBe("Kettle chart 1");
    expect([v(".st-pv-film"), v(".st-pv-go")]).toEqual([null, null]);
  });

  it("puts the row back for one picture when the post has none, so it can be used again", async () => {
    await open({ visuals: some(1) });
    k("picture").click();
    k("pick-none").click();
    await settle();
    expect(host.querySelector<HTMLElement>(".sv-pick-strip")!.hidden).toBe(false);
    k("pick-c1").click();
    await settle();
    expect(picks()).toEqual(["none", "c1"]);
  });

  it("offers Retry where the picture failed", async () => {
    broken = (path) => !path.includes("preview");
    await open();
    expect(host.querySelector(".sv-pick-main")!.textContent).toContain("could not load");
    broken = () => false;
    k("retry-picture").click();
    await flush();
    expect(host.querySelector(".sv-pick-main img")).not.toBeNull();
  });

  it("a picture that cannot be shown counts as failed, on its step too", async () => {
    await open({ platform: "youtube" });
    expect(k("step-picture").textContent).toBe("Download");
    host.querySelector(".sv-pick-main img")!.dispatchEvent(new Event("error"));
    expect([host.querySelector(".sv-pick-main")!.textContent, k("step-picture").textContent]).toEqual(["The picture could not load.Retry", "Retry"]);
    request.mockClear();
    k("retry-picture").click();
    await flush();
    expect(paths()).toContain("/v1/ae/social/visual/p1/0?c=c1");
    expect(host.querySelector(".sv-pick-main img")).not.toBeNull();
  });

  it("so does a single picture that is not one of the made ones", async () => {
    await open({ visuals: undefined, visual: { kind: "thumbnail" }, visual_choice: undefined });
    k("open-picture").querySelector("img")!.dispatchEvent(new Event("error"));
    expect(k("open-picture")).toBeNull();
    k("retry-picture").click();
    await flush();
    expect(k("open-picture")).not.toBeNull();
  });

  it.each(["does not load", "cannot be shown"])("one small picture that %s has its own Retry", async (how) => {
    broken = (path) => how === "does not load" && path.includes("c=c2&preview");
    await open();
    if (how === "cannot be shown") k("pick-c2").querySelector("img")!.dispatchEvent(new Event("error"));
    expect([k("pick-c2").textContent, k("retry-c2").hidden, k("retry-c1").hidden]).toEqual([expect.stringContaining("Could not load"), false, true]);
    broken = () => false;
    request.mockClear();
    k("retry-c2").focus();
    k("retry-c2").click();
    await flush();
    expect(paths()).toEqual(["/v1/ae/social/visual/p1/0?c=c2&preview=true"]);
    expect([k("pick-c2").querySelector("img") !== null, k("retry-c2").hidden, document.activeElement === k("pick-c2"), picks()]).toEqual([true, true, true, []]);
  });

  it("points at the row only when there is one", async () => {
    await open({ visuals: some(1) });
    k("picture").click();
    const words = () => host.querySelector(".st-post-panel p")?.textContent;
    expect(words()).toBeUndefined();
    k("pick-none").click();
    await settle();
    expect(words()).toBe("Pick one under the picture, or None.");
    await open();
    k("picture").click();
    expect(words()).toBe("Pick one under the picture, or None.");
  });

  it("shows Still and Motion with Change it closed, for a picture that moves", async () => {
    await open({ visuals: [made(1, { motion: true }), made(2)] });
    expect(host.querySelector<HTMLElement>(".sv-pick-motion")!.hidden).toBe(false);
    k("pick-c2").click();
    await settle();
    expect(host.querySelector<HTMLElement>(".sv-pick-motion")!.hidden).toBe(true);
  });

  it("opens a thumbnail that is not attached, and offers no pick of it", async () => {
    await open({ visuals: undefined, visual: { kind: "thumbnail" }, visual_label: "video_file", visual_choice: undefined, platform: "linkedin" });
    expect(host.querySelector(".st-pic-bar b")!.textContent).toContain("not a picture");
    k("open-picture").click();
    await flush();
    expect(v("h2").textContent).toBe("The video's thumbnail");
    expect(v(".is-use")).toBeNull();
  });

  it("shows a closed post's own picture, with nothing to pick", async () => {
    await open({ state: "skipped" });
    expect(host.querySelector<HTMLElement>(".sv-pick-strip")!.hidden).toBe(true);
    k("open-picture").click();
    await flush();
    expect([v("h2").textContent, v(".is-use"), v(".st-pv-film")]).toEqual(["Kettle chart 1", null, null]);
  });
});

describe("a pick and a redraw", () => {
  const checked = () => host.querySelector<HTMLElement>('.sv-pick-tile[aria-checked="true"]')?.dataset.k;
  /** The save of a pick waits for the returned function. */
  const holdPick = () => {
    const plain = request.getMockImplementation() as (call: any) => Promise<any>;
    let release = () => undefined as void;
    let held = false;
    request.mockImplementation(async (call: any) => {
      if (call.path.endsWith("/visual-choice") && !held) {
        held = true;
        await new Promise<void>((r) => (release = r));
      }
      return plain(call);
    });
    return async () => { release(); await flush(); };
  };

  it("inside the wait: the new drawing shows the pick, and it is saved once", async () => {
    await openPolled();
    await beforePoll(100);
    k("pick-c2").click();
    await redrawn({}, 100); // the server still has the first one
    expect([checked(), picks()]).toEqual(["pick-c2", []]);
    await settle();
    expect([checked(), picks()]).toEqual(["pick-c2", ["c2"]]);
    expect(host.querySelector(".sv-pick-main img")).not.toBeNull();
  });

  it("while it is saved: the next pick waits its turn, and a refusal shows in the new drawing", async () => {
    await openPolled();
    await beforePoll(SETTLE_MS + 100);
    const answer = holdPick();
    k("pick-c2").click();
    await settle();
    await redrawn({}, 100);
    expect([checked(), picks()]).toEqual(["pick-c2", ["c2"]]);
    k("pick-c3").click();
    await settle();
    expect(picks()).toEqual(["c2"]); // one save at a time
    refuse = true;
    await answer();
    expect([picks(), checked()]).toEqual([["c2", "c3"], "pick-c1"]);
    expect(host.querySelector(".sv-ed-status")!.textContent).toContain("Could not save the picture pick");
  });

  it("that gets no answer in time is reported, goes back, and the next one is saved", async () => {
    await open();
    const answer = holdPick();
    k("pick-c2").click();
    await settle();
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS);
    expect(checked()).toBe("pick-c1");
    expect(host.querySelector(".sv-ed-status")!.textContent).toContain("The server did not answer, so this may or may not have gone through (the picture pick).");
    k("pick-c3").click();
    await settle();
    expect([picks(), checked()]).toEqual([["c2", "c3"], "pick-c3"]);
    await answer();
    expect(checked()).toBe("pick-c3");
  });

  it("a read that began before the save does not bring the old picture back; a later one counts", async () => {
    await openPolled();
    const plain = request.getMockImplementation() as (call: any) => Promise<any>;
    const old = structuredClone(slot);
    const waiting: (() => void)[] = [];
    request.mockImplementation(async (call: any) => {
      if (!call.path.endsWith("/slot")) return plain(call);
      await new Promise<void>((r) => waiting.push(r));
      return { ok: true, status: 200, body: { ...old, draft_request: null, draft: { text: "Drafted.", topic: null, by: "auto", edited: false } } };
    });
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS);
    k("pick-c2").click();
    await settle();
    waiting[0]();
    await flush();
    expect([host.querySelector<HTMLTextAreaElement>(".sv-ed-text")!.value, checked()]).toEqual(["Drafted.", "pick-c2"]);
    request.mockImplementation(plain);
    await openPolled(); // the server's own word, from a read that began later
    expect(checked()).toBe("pick-c1");
  });

  it("a picture that is not there any more is not saved", async () => {
    await openPolled();
    await beforePoll(100);
    k("pick-c3").click();
    await redrawn({ visuals: some(2) }, 100);
    await settle();
    expect([checked(), picks()]).toEqual(["pick-c1", []]);
  });
});

describe("full size", () => {
  it("opens from the picture, the row's own zoom and Full size, on the right picture", async () => {
    await open();
    for (const [from, name] of [["open-picture", "Kettle chart 1"], ["zoom-c3", "Kettle chart 3"], ["full-size", "Kettle chart 1"]]) {
      expect(k(from).tagName).toBe("BUTTON");
      k(from).focus();
      k(from).click();
      await flush();
      expect(v("h2").textContent).toBe(name);
      key("Escape");
      expect(view()).toBeNull();
      expect(document.activeElement).toBe(k(from));
    }
    expect(picks()).toEqual([]);
  });

  it("is a labelled dialog that keeps the focus and holds the page still", async () => {
    await open();
    k("full-size").click();
    await flush();
    const dialog = view()!;
    expect([dialog.getAttribute("role"), dialog.getAttribute("aria-modal"), document.getElementById(dialog.getAttribute("aria-labelledby")!)?.textContent]).toEqual(["dialog", "true", "Kettle chart 1"]);
    expect(document.documentElement.classList.contains("st-pv-on")).toBe(true);
    for (let i = 0; i < 12; i++) {
      expect(key("Tab", { shiftKey: i % 3 === 0 }).defaultPrevented).toBe(true);
      expect(dialog.contains(document.activeElement)).toBe(true);
    }
    (v(".is-close") as HTMLButtonElement).click();
    expect(document.documentElement.classList.contains("st-pv-on")).toBe(false);
  });

  it("keeps Escape and the arrow keys to itself", async () => {
    await open();
    const behind = vi.fn();
    document.addEventListener("keydown", behind, true); // as the pop-up under it listens
    k("full-size").click();
    await flush();
    for (const name of ["ArrowRight", "a", "Escape"]) key(name);
    document.removeEventListener("keydown", behind, true);
    expect(behind).not.toHaveBeenCalled();
  });

  it("steps with the arrow keys and the row, round both ends, and loads the full picture", async () => {
    await open();
    k("full-size").click();
    await flush();
    request.mockClear();
    key("ArrowLeft");
    await flush();
    expect([v("h2").textContent, v(".st-pv-n").textContent]).toEqual(["Kettle chart 3", "3 of 3"]);
    expect(paths()).toEqual(["/v1/ae/social/visual/p1/0?c=c3"]);
    key("ArrowRight");
    await flush();
    expect(v("h2").textContent).toBe("Kettle chart 1");
    (view()!.querySelectorAll(".st-pv-f")[1] as HTMLElement).click();
    await flush();
    expect([v("h2").textContent, v('[aria-current="true"]').getAttribute("aria-label")]).toEqual(["Kettle chart 2", "2 of 3: Kettle chart 2"]);
  });

  it("frees every address it made", async () => {
    await open();
    const before = new Set(live);
    k("full-size").click();
    await flush();
    for (let i = 0; i < 5; i++) { key("ArrowRight"); await flush(); }
    expect([...live].filter((u) => !before.has(u))).toHaveLength(3); // one for each picture, however often it is seen
    key("Escape");
    expect([...live].filter((u) => !before.has(u))).toEqual([]);
    k("full-size").click();
    await flush();
    key("ArrowRight"); // closed while one is loading
    key("Escape");
    await flush();
    expect([...live].filter((u) => !before.has(u))).toEqual([]);
  });

  it("picks once, and the post follows", async () => {
    await open();
    k("zoom-c2").click();
    await flush();
    const use = v(".is-use") as HTMLButtonElement;
    expect(use.textContent).toBe("Use this one");
    use.click();
    use.click();
    await settle();
    expect(use.textContent).toBe("In the post");
    expect(picks()).toEqual(["c2"]);
    expect(k("pick-c2").getAttribute("aria-checked")).toBe("true");
    expect(paths()).toContain("/v1/ae/social/visual/p1/0?c=c2");
  });

  it("says so when the pick is refused, and goes back", async () => {
    await open();
    refuse = true;
    k("zoom-c2").click();
    await flush();
    (v(".is-use") as HTMLButtonElement).click();
    await settle();
    expect(v(".st-pv-say").textContent).toContain("Could not save the picture pick");
    expect(v(".is-use").textContent).toBe("Use this one");
  });

  it("offers Retry for a picture that does not load, and Download only with one that did", async () => {
    await open();
    broken = (path) => path.endsWith("c=c2");
    k("zoom-c2").click();
    const save = v(".st-pv-do button") as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    await flush();
    expect(v(".st-pv-wait").textContent).toContain("could not load");
    broken = () => false;
    (v(".st-pv-wait button") as HTMLButtonElement).click();
    await flush();
    expect([v(".st-pv-mid img") !== null, save.disabled]).toEqual([true, false]);
  });

  it("plays a picture that moves", async () => {
    await open({ visuals: [made(1, { motion: true }), made(2)] });
    k("open-picture").click();
    await flush();
    expect(paths()).toContain(`/v1/ae/social/visual/p1/0?c=c1&motion=1&sha=${"1".repeat(16)}`);
    // The still stays until the GIF has really loaded.
    expect([v(".st-pv-mid img").className, v(".st-pv-say").textContent]).toEqual(["", ""]);
    expect(v(".st-pv-note").textContent).toBe("Loading its motion... 100%");
    gif().dispatchEvent(new Event("load"));
    expect([v(".st-pv-mid img").className, v(".st-pv-note").textContent]).toEqual(["is-motion", ""]);
    const asked = paths().length;
    key("ArrowRight");
    await flush();
    key("ArrowLeft"); // both are still here
    expect([v(".st-pv-mid img").className, paths().filter((p) => p.includes("motion"))]).toEqual(["is-motion", [`/v1/ae/social/visual/p1/0?c=c1&motion=1&sha=${"1".repeat(16)}`]]);
    expect(paths().length).toBe(asked + 1); // c2
  });

  it("keeps the still when the GIF cannot be shown, and frees the GIF", async () => {
    await open({ visuals: [made(1, { motion: true }), made(2)] });
    k("open-picture").click();
    await flush();
    const src = gif().src;
    gif().dispatchEvent(new Event("error"));
    expect([v(".st-pv-mid img").className, v(".st-pv-say").textContent]).toEqual(["", "Its motion could not load. This is the still picture."]);
    expect(live.has(src)).toBe(false);
    request.mockClear();
    key("ArrowRight");
    await flush();
    key("ArrowLeft"); // the next look asks for the GIF again, and one left while it loads is freed too
    await flush();
    expect(paths().filter((p) => p.includes("c=c1"))).toEqual([`/v1/ae/social/visual/p1/0?c=c1&motion=1&sha=${"1".repeat(16)}`]);
    expect(v(".st-pv-say").textContent).toBe("");
    const later = gif().src;
    expect(live.has(later)).toBe(true);
    key("Escape");
    expect(live.has(later)).toBe(false);
  });

  it("says nothing more about a GIF that failed, though parts of its download still come in", async () => {
    let part = (_done: number, _parts: number): void => undefined;
    const view = openPictureView({
      pictures: [{ id: "c1", name: "One", load: async () => new Blob(["x"]), motion: (progress) => ((part = progress), Promise.reject(new Error("lost"))) }],
      at: 0,
      fileName: "one",
      back: () => null,
      closed: () => undefined,
    });
    await flush();
    v(".st-pv-mid img")?.dispatchEvent(new Event("load"));
    await flush();
    part(9, 10);
    expect(document.querySelector(".st-pv")?.textContent).toContain("Its motion could not load");
    expect(document.querySelector(".st-pv")?.textContent).not.toContain("Loading its motion");
    view.close();
  });

  it("counts a picture that cannot be shown as failed: Retry asks for it again, and there is nothing to download", async () => {
    await open();
    k("zoom-c2").click();
    await flush();
    v(".st-pv-mid img").dispatchEvent(new Event("error"));
    const save = v(".st-pv-do button") as HTMLButtonElement;
    expect([v(".st-pv-wait").textContent, save.disabled]).toEqual(["The picture could not load.Retry", true]);
    request.mockClear();
    (v(".st-pv-wait button") as HTMLButtonElement).click();
    await flush();
    expect([paths(), v(".st-pv-mid img") !== null, save.disabled]).toEqual([["/v1/ae/social/visual/p1/0?c=c2"], true, false]);
  });

  it("loads each picture once while it is open, and keeps only the post's own when it closes", async () => {
    await open();
    const asked = () => ["c1", "c2", "c3"].map((id) => paths().filter((p) => p.endsWith(`?c=${id}`)).length);
    k("full-size").click();
    await flush();
    for (let i = 0; i < 6; i++) { key("ArrowRight"); await flush(); }
    expect(asked()).toEqual([1, 1, 1]);
    key("Escape");
    k("full-size").click();
    await flush();
    for (let i = 0; i < 6; i++) { key("ArrowRight"); await flush(); }
    expect(asked()).toEqual([1, 2, 2]);
  });

  it("a picture passed by while it loads is asked for once, and is there on the way back", async () => {
    await open();
    k("full-size").click();
    await flush();
    const answer = hold("c=c2");
    request.mockClear();
    for (const by of ["ArrowRight", "ArrowLeft", "ArrowRight"]) { key(by); await flush(); }
    await answer();
    expect([paths(), v("h2").textContent, v(".st-pv-mid img").getAttribute("alt")]).toEqual([["/v1/ae/social/visual/p1/0?c=c2"], "Kettle chart 2", "Kettle chart 2, at full size"]);
  });

  it("a small picture stands in for the full one at its size, and is replaced once that can be shown", async () => {
    pixels = (img) => (img.className === "is-small" ? [360, 180] : [1500, 750]);
    loads = (img) => img.className === "is-small";
    bytes = `\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0${String.fromCharCode(1500 >> 8, 1500 & 255)}\0\0${String.fromCharCode(750 >> 8, 750 & 255)}`;
    await open();
    const tile = k("pick-c2").querySelector("img")!.getAttribute("src")!;
    const save = v(".st-pv-do button") as HTMLButtonElement | undefined;
    expect(save).toBeUndefined();
    const answer = hold("c=c2");
    k("zoom-c2").click();
    await flush();
    const now = () => {
      const img = v(".st-pv-mid img");
      return [img.className, img.style.getPropertyValue("--w"), img.style.getPropertyValue("--h"), v(".st-pv-h").textContent, (v(".st-pv-do button") as HTMLButtonElement).disabled];
    };
    expect(v(".st-pv-mid img").getAttribute("src")).toBe(tile);
    expect(now()).toEqual(["is-small", "1200", "600", "Kettle chart 22 of 3Loading the picture...", true]);
    await answer(); // all here, but not decoded yet: the size is known, and the small one stays
    expect(now()).toEqual(["is-small", "1500", "750", "Kettle chart 22 of 3Loading the picture...", true]);
    images.at(-1)!.dispatchEvent(new Event("load"));
    expect([v(".st-pv-mid img").className, v(".st-pv-mid").children.length, v(".st-pv-h").textContent, (v(".st-pv-do button") as HTMLButtonElement).disabled]).toEqual(["", 1, "Kettle chart 22 of 3, 1,500 by 750", false]);
    key("Escape");
    expect(live.has(tile)).toBe(true); // the page's own
  });

  it("without a small picture it says that the picture is loading", async () => {
    broken = (path) => path.includes("preview");
    await open();
    const answer = hold("c=c2");
    k("zoom-c2").click();
    await flush();
    expect([v(".st-pv-mid").textContent, v(".st-pv-note").textContent]).toEqual(["Loading the picture...", ""]);
    await answer();
    expect(v(".st-pv-mid img")).not.toBeNull();
  });

  it("reads how large a JPEG or PNG is from its start", () => {
    const jpeg = [0xff, 0xd8, 0xff, 0xe0, 0, 4, 1, 2, 0xff, 0xc4, 0, 3, 9, 0xff, 0xc2, 0, 17, 8, 0x05, 0x46, 0x04, 0x38, 3];
    expect(sizeIn(new Uint8Array(jpeg))).toEqual({ width: 1080, height: 1350 });
    expect(sizeIn(new Uint8Array(jpeg.slice(0, 16)))).toBeNull();
    expect(sizeIn(new Uint8Array([1, 2, 3]))).toBeNull();
    expect(sizeIn(new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0, 0, 0, 0, 0, 0, 0, 0]))).toBeNull();
  });

  it("a picture that failed on the card and loads here shows on the card too", async () => {
    broken = (path) => path.endsWith("c=c1");
    await open({ platform: "youtube" });
    expect([k("retry-picture") !== null, k("step-picture").textContent]).toEqual([true, "Retry"]);
    k("full-size").click();
    await flush();
    broken = () => false;
    (v(".st-pv-wait button") as HTMLButtonElement).click();
    await flush();
    expect(v(".st-pv-mid img")).not.toBeNull();
    expect([k("retry-picture"), host.querySelector(".sv-pick-main img") !== null, k("step-picture").textContent]).toEqual([null, true, "Download"]);
  });

  it.each([
    ["the pictures were made again", { visuals: some(3).map((m) => ({ ...m, key: `new${m.id}` })), visual: { kind: "made", key: "c1:newc1" } }, "zoom-c3"],
    ["the picture is gone", { visuals: some(2) }, "full-size"],
    ["the post was posted elsewhere", { state: "posted" }, "full-size"],
  ])("closes on a redraw when %s, and gives the focus back", async (_name, fields, focus) => {
    await openPolled();
    k("zoom-c3").focus();
    k("zoom-c3").click();
    await flush();
    await redrawn(fields);
    expect([view(), document.activeElement === k(focus)]).toEqual([null, true]);
    expect(host.querySelector(".sv-ed-status")!.textContent).toContain("The pictures of this post changed");
  });

  it("stays open over a redraw with the same pictures", async () => {
    await openPolled();
    k("zoom-c3").click();
    await flush();
    await redrawn({});
    expect(v("h2").textContent).toBe("Kettle chart 3");
    (v(".is-use") as HTMLButtonElement).click();
    await settle();
    expect([picks(), k("pick-c3").getAttribute("aria-checked")]).toEqual([["c3"], "true"]);
  });

  it("closes with the post", async () => {
    await open();
    k("full-size").click();
    await flush();
    closePost(host);
    expect(view()).toBeNull();
    expect(document.documentElement.classList.contains("st-pv-on")).toBe(false);
  });
});
