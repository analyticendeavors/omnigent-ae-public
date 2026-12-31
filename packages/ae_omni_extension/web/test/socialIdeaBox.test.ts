// @vitest-environment jsdom
// New post, round 2 (2026-12-22): the idea box that grows, its pasted pictures, the picture kinds and the count, and
// what an older server still gets. Invented data.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

import type { SocialSlot, SocialView } from "../src/api";
import { closeComposer, openComposer, putAwayComposer, resetComposerKept } from "../src/social/newPost";
import { PICTURE_KINDS, resetPictureKind } from "../src/social/pictureKind";
import { REF_SIDE, shrinkPicture } from "../src/social/refPictures";
import { ideaFields, MAX_NOTE } from "../src/socialComposer";

const NEW = "/v1/ae/social/new";
const REF = "/v1/ae/social/ref-picture";
const ASK = "/v1/ae/social/draft-request";
const RULES = { tz: "America/Los_Angeles" };
const expert = (over = {}): SocialSlot =>
  ({ id: "x1", kind: "expert", platform: "linkedin", channel: "ae", due: new Date(Date.now() + 86_400_000).toISOString(), state: "planned", title: null, has_draft: false, draft_preview: null, skippable: false, ...over }) as unknown as SocialSlot;

let host: HTMLElement;
let view: SocialView;
let stored: Map<string, unknown>;
let refs = 0;
let answer: (call: { path: string; body: any }) => any;
const send = vi.fn();
const q = <T extends HTMLElement = HTMLElement>(sel: string) => host.querySelector<T>(sel) as T;
const all = <T extends HTMLElement = HTMLElement>(sel: string) => [...host.querySelectorAll<T>(sel)];
const idea = () => q<HTMLTextAreaElement>(".sv-nc-topic");
const draft = () => q<HTMLButtonElement>(".sv-nc-draft");
const hint = () => q(".sv-nc-draft-hint").textContent;
const told = () => q(".st-np-told").textContent;
const said = () => q(".sv-ed-status").textContent;
const isOpen = () => q(".st-np-box").classList.contains("is-open");
const thumbs = () => all(".st-np-thumb");
const tile = (id: string) => q<HTMLButtonElement>(`[data-kind="${id}"]`);
const more = () => q<HTMLButtonElement>('[aria-label="One picture more"]');
const count = () => q(".st-np-step-n").textContent;
const calls = (path: string) => send.mock.calls.map(([c]) => c).filter((c) => c.path === path);
const settle = async () => { for (let i = 0; i < 40; i++) await new Promise((r) => setTimeout(r, 0)); };
const type = (value: string) => { idea().value = value; idea().dispatchEvent(new Event("input")); };
const picture = (name = "shot.png") => new File([new Uint8Array([1, 2, 3])], name, { type: "image/png" });
const paste = (files: File[], text = "", at: EventTarget = idea()) => {
  const event = Object.assign(new Event("paste", { bubbles: true, cancelable: true }), { clipboardData: { files, getData: () => text } });
  at.dispatchEvent(event);
  return event;
};
const key = (init: KeyboardEventInit) => { const e = new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init }); idea().dispatchEvent(e); return e; };
const open = (over: object = { drafter_live: true }, slots: SocialSlot[] = [], cards = false) => {
  view = { slots, rules: RULES, tools: [], channel_ids: {}, ...over } as unknown as SocialView;
  const context = { server: { request: send }, navigation: { openExternal: vi.fn() }, storage: { user: { get: async (k: string) => stored.get(k), set: async (k: string, v: unknown) => void stored.set(k, v) } } } as unknown as ExtensionContext;
  openComposer(host, { context, view: () => view, refresh: async () => undefined, moved: vi.fn(), backLabel: () => "Calendar", closed: vi.fn(), saved: vi.fn(async () => undefined), ...(cards ? { cards: { filter: () => "all", openPost: vi.fn() } } : {}) } as never);
};

beforeEach(() => {
  vi.clearAllMocks();
  resetComposerKept();
  resetPictureKind();
  stored = new Map();
  refs = 0;
  answer = ({ path, body }) => {
    if (path === REF) return { ok: true, status: 200, body: body.part === body.parts - 1 ? { ok: true, ref: `${++refs}`.padStart(16, "0") } : { ok: true } };
    return { ok: true, status: 200, body: { ...expert(), id: "n1", draft: null, draft_request: { state: "queued", topic: "t", requested_at: "" } } };
  };
  send.mockImplementation(async (call) => answer(call));
  vi.stubGlobal("createImageBitmap", vi.fn(async () => ({ width: 3136, height: 1000, close: vi.fn() })));
  HTMLCanvasElement.prototype.getContext = vi.fn(() => ({ fillRect: vi.fn(), drawImage: vi.fn() })) as never;
  HTMLCanvasElement.prototype.toBlob = function (done: BlobCallback) { done(new Blob([new Uint8Array(30_000)], { type: "image/jpeg" })); };
  URL.createObjectURL = vi.fn(() => "blob:x");
  URL.revokeObjectURL = vi.fn();
  host = document.createElement("div");
  document.body.replaceChildren(host);
});
afterEach(() => {
  closeComposer(host);
  vi.unstubAllGlobals();
});

describe("the idea box", () => {
  it("is one line, grows on a second line, and folds without losing a word", () => {
    open();
    expect(isOpen()).toBe(false);
    expect(idea().hasAttribute("maxlength")).toBe(false);
    type("One line");
    expect(isOpen()).toBe(false);
    type("One line\nand another");
    expect(isOpen()).toBe(true);
    const chevron = q<HTMLButtonElement>(".st-np-grow");
    expect(chevron.getAttribute("aria-expanded")).toBe("true");
    chevron.click();
    expect(isOpen()).toBe(false);
    expect(idea().value).toBe("One line\nand another");
    expect(q(".st-np-hid").textContent).toBe("2 lines");
    chevron.click();
    expect(isOpen()).toBe(true);
  });

  it("grows when the text is wider than the line", () => {
    open();
    Object.defineProperty(idea(), "scrollWidth", { value: 900 });
    Object.defineProperty(idea(), "clientWidth", { value: 500 });
    type("A long line that does not fit");
    expect(isOpen()).toBe(true);
  });

  it("drafts on Enter while it is a line; grown, Enter is a new line and Ctrl and Enter drafts", async () => {
    open();
    type("One line");
    expect(key({ key: "Enter", shiftKey: true }).defaultPrevented).toBe(false);
    type("First\nSecond");
    expect(key({ key: "Enter" }).defaultPrevented).toBe(false);
    expect(calls(NEW)).toHaveLength(0);
    expect(key({ key: "Enter", ctrlKey: true }).defaultPrevented).toBe(true);
    await settle();
    expect(calls(NEW)[0].body).toMatchObject({ note: "First\nSecond", pictures: true, picture_style: "mix", picture_count: 3 });
    expect(calls(NEW)[0].body).not.toHaveProperty("topic");
  });

  it("sends a short line as the topic, and a long or many-lined one as a clean note", () => {
    expect(ideaFields("  Short one ")).toEqual({ topic: "Short one" });
    expect(ideaFields("a\r\nb\tc\u0007\u200b")).toEqual({ note: "a\nb  c" });
    expect(ideaFields("x".repeat(201))).toEqual({ note: "x".repeat(201) });
    expect(ideaFields("\u{1F600}".repeat(MAX_NOTE))).toHaveProperty("note");
    expect(ideaFields("x".repeat(MAX_NOTE + 1))).toContain("2,001 characters");
  });

  it("keeps the text, the pictures and the grown box over a trip to another screen", async () => {
    open();
    type("First\nSecond");
    paste([picture()]);
    putAwayComposer(host); // the upload goes on meanwhile
    await settle();
    open();
    expect(idea().value).toBe("First\nSecond");
    expect(isOpen()).toBe(true);
    expect(thumbs()).toHaveLength(1);
    draft().click();
    await settle();
    expect(calls(NEW)[0].body.refs).toEqual(["0000000000000001"]);
  });
});

describe("pictures beside the idea", () => {
  it("takes a pasted image: grows, sends it in parts, holds the draft until it is there, and sends its id", async () => {
    open();
    type("An idea");
    expect(paste([picture()]).defaultPrevented).toBe(true);
    expect(isOpen()).toBe(true);
    expect(thumbs()).toHaveLength(1);
    expect(draft().disabled).toBe(true);
    expect(hint()).toContain("Sending the pictures");
    await settle();
    const parts = calls(REF).map((c) => c.body);
    expect(parts.map((p) => p.part)).toEqual([0, 1]);
    expect(new Set(parts.map((p) => p.token)).size).toBe(1);
    expect(Math.max(...parts.map((p) => p.data.length))).toBeLessThanOrEqual(24_000);
    expect(parts[0]).not.toHaveProperty("id");
    expect(draft().disabled).toBe(false);
    draft().click();
    await settle();
    expect(calls(NEW)[0].body).toMatchObject({ topic: "An idea", refs: ["0000000000000001"] });
  });

  it("leaves a paste of words alone, also when a picture of them comes along", () => {
    open();
    expect(paste([picture()], "Words from a document").defaultPrevented).toBe(false);
    expect(thumbs()).toHaveLength(0);
  });

  it("makes a picture at most 1,568 px on its longest side", async () => {
    const sizes: number[][] = [];
    HTMLCanvasElement.prototype.toBlob = function (done: BlobCallback) { sizes.push([this.width, this.height]); done(new Blob(["x"])); };
    await shrinkPicture(picture());
    expect(sizes).toEqual([[REF_SIDE, 500]]);
  });

  it("holds three at most and says what was left out", async () => {
    open();
    paste([picture("a.png"), picture("b.png")]);
    paste([picture("c.png"), picture("d.png")]);
    expect(thumbs()).toHaveLength(3);
    expect(told()).toBe("At most 3 pictures, so 1 was left out.");
    expect(q(".st-np-add").getAttribute("aria-disabled")).toBe("true");
    await settle();
    q<HTMLButtonElement>(".st-np-thumb-x").click();
    expect(thumbs()).toHaveLength(2);
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(1);
    expect(q(".st-np-add").getAttribute("aria-disabled")).toBe("false");
  });

  it("names the paste keys of the machine, and marks that hint so a touch screen can hide it", async () => {
    const way = () => [q(".st-np-paste").textContent, q(".st-np-paste").classList.contains("is-how")];
    const platform = vi.spyOn(navigator, "platform", "get").mockReturnValue("Win32");
    open();
    expect(way()).toEqual(["or paste one with Ctrl+V", true]);
    paste([picture(), picture(), picture()]);
    await settle();
    expect(way()).toEqual(["3 of 3", false]); // how many there are shows on every screen
    closeComposer(host);
    resetComposerKept();
    platform.mockReturnValue("MacIntel");
    open();
    expect(way()).toEqual(["or paste one with Cmd+V", true]);
    platform.mockRestore();
  });

  it("says when one fails, sends nothing without it, and sends it again on Retry", async () => {
    open();
    type("An idea");
    const works = answer;
    answer = (call) => (call.path === REF ? { ok: false, status: 500, body: { error: { code: "x", message: "disk full" } } } : works(call));
    paste([picture()]);
    await settle();
    expect(q(".st-np-thumb.is-failed").textContent).toContain("Not sent");
    draft().click();
    expect(told()).toContain("disk full");
    expect(calls(NEW)).toHaveLength(0);
    answer = works;
    q<HTMLButtonElement>(".st-np-thumb-r").click();
    await settle();
    draft().click();
    await settle();
    expect(calls(NEW)[0].body.refs).toHaveLength(1);
  });

  it("says when a file cannot be read, or is no picture", async () => {
    open();
    vi.stubGlobal("createImageBitmap", vi.fn(async () => { throw new Error("no"); }));
    paste([picture()]);
    await settle();
    expect(q(".st-np-thumb").title).toContain("could not be read");
    expect(q<HTMLButtonElement>(".st-np-thumb-r").hidden).toBe(true);
    const drop = Object.assign(new Event("drop", { bubbles: true, cancelable: true }), { dataTransfer: { files: [new File(["x"], "a.txt", { type: "text/plain" })], types: ["Files"] } });
    idea().dispatchEvent(drop);
    expect(drop.defaultPrevented).toBe(true);
    expect(told()).toBe("Only pictures go here.");
  });

  it("sends the pictures again when the server no longer knows them", async () => {
    open();
    type("An idea");
    paste([picture()]);
    await settle();
    const works = answer;
    answer = (call) => (call.path === NEW ? { ok: false, status: 422, body: { error: { code: "bad", message: "unknown ref" } } } : works(call));
    draft().click();
    await settle();
    expect(said()).toContain("The pictures are sent again");
    answer = works;
    draft().click();
    await settle();
    expect(calls(NEW)[1].body.refs).toEqual(["0000000000000002"]);
  });
});

describe("the kinds of pictures", () => {
  it("has the six kinds the server takes, each with a hint", () => {
    open();
    expect(PICTURE_KINDS.map((k) => k.id)).toEqual(["mix", "diagram", "animated", "sketch", "isometric", "illustration"]);
    expect(all(".st-np-tile").every((t) => t.title)).toBe(true);
    expect(tile("mix").getAttribute("aria-pressed")).toBe("true");
    expect(count()).toBe("3");
  });

  it("stops at five, and at two for the slow kinds with the reason, and gives the wanted count back after", () => {
    open();
    more().click();
    more().click();
    expect(count()).toBe("5");
    expect(more().disabled).toBe(true);
    for (const slow of ["animated", "illustration"]) {
      tile(slow).click();
      expect(count()).toBe("2");
      expect(more().disabled).toBe(true);
      expect(q(".st-np-why").textContent).toContain("At most 2");
    }
    tile("isometric").click();
    expect(count()).toBe("4");
    expect(more().disabled).toBe(true);
    expect(q(".st-np-why").textContent).toContain("At most 4");
    tile("sketch").click();
    expect(count()).toBe("5");
    const less = q<HTMLButtonElement>('[aria-label="One picture less"]');
    for (let i = 0; i < 9; i++) less.click();
    expect(count()).toBe("1");
    expect(less.disabled).toBe(true);
  });

  it("means no pictures when the picked kind is pressed again", async () => {
    open();
    type("An idea");
    tile("mix").click();
    expect(q(".st-np-why").textContent).toContain("No pictures");
    expect(all(".st-np-tile.is-on")).toHaveLength(0);
    expect(hint()).not.toContain("pictures about two");
    draft().click();
    await settle();
    expect(calls(NEW)[0].body.pictures).toBe(false);
    expect(calls(NEW)[0].body).not.toHaveProperty("picture_style");
  });

  it("remembers the kind and the count on this device", async () => {
    open();
    tile("animated").click();
    expect(stored.get("social.pictures")).toEqual({ id: "animated", count: 3 });
    closeComposer(host);
    resetPictureKind();
    stored.set("social.pictures", { id: "sketch", count: 99 });
    open();
    await settle();
    expect(tile("sketch").getAttribute("aria-pressed")).toBe("true");
    expect(count()).toBe("5");
  });

  it("is hidden for a YouTube Community post", () => {
    open();
    expect(q(".st-np-pics").hidden).toBe(false);
    all(".sv-nc-opt").find((b) => b.dataset.value === "ae-yt")?.click();
    expect(q(".st-np-pics").hidden).toBe(true);
  });

  it("counts for the cards below too", async () => {
    open({ drafter_live: true }, [expert({ topic: "Kettles", draft_request: { state: "failed", topic: "Kettles", pictures: false, requested_at: "" } })], true);
    tile("diagram").click();
    q<HTMLButtonElement>('[data-slot="x1"] .st-np-act').click();
    await settle();
    expect(calls(ASK)[0].body).toEqual({ id: "x1", topic: "Kettles", pictures: true, picture_style: "diagram", picture_count: 3 });
  });
});

describe("when drafting starts", () => {
  it("says at once only while the box listens", () => {
    open();
    expect(hint()).toContain("Drafting starts at once.");
    closeComposer(host);
    open({ drafter_live: false });
    expect(hint()).toContain("Drafting starts within 5 minutes.");
    expect(q(".st-np-pics").hidden).toBe(false);
  });
});

describe("a server from before all this", () => {
  it("gets the line, its words and its body as they were", async () => {
    open({});
    expect(idea().maxLength).toBe(200);
    expect(q(".st-np-pics").hidden).toBe(true);
    expect(q(".st-np-grow").hidden && q(".st-np-quick").hidden).toBe(true);
    expect(hint()).toContain("within 5 minutes");
    type("Two\nlines");
    expect(idea().value).toBe("Two lines");
    expect(isOpen()).toBe(false);
    expect(paste([picture()]).defaultPrevented).toBe(false);
    expect(key({ key: "Enter", shiftKey: true }).defaultPrevented).toBe(true);
    await settle();
    const { body } = calls(NEW)[0];
    expect(body).toMatchObject({ topic: "Two lines", pictures: true, text: "" });
    for (const name of ["note", "refs", "picture_style", "picture_count"]) expect(body).not.toHaveProperty(name);
    expect(calls(REF)).toHaveLength(0);
  });

  it("keeps the typed idea over a trip to another screen", () => {
    open({});
    type("Kept as it was");
    putAwayComposer(host);
    open({});
    expect(idea().value).toBe("Kept as it was");
  });
});

describe("what is sent, kept and given back", () => {
  const pickFirst = () => q<HTMLButtonElement>('[data-slot="x1"] .st-np-act').click();
  const drop = (files: File[]) => {
    const event = Object.assign(new Event("drop", { bubbles: true, cancelable: true }), { dataTransfer: { files, types: ["Files"] } });
    idea().dispatchEvent(event);
    return event;
  };
  /** Counts the picture addresses still held. */
  const urls = () => {
    const held = new Set<string>();
    let n = 0;
    URL.createObjectURL = vi.fn(() => { const url = `blob:${++n}`; held.add(url); return url; });
    URL.revokeObjectURL = vi.fn((url: string) => void held.delete(url));
    return { held, made: () => n };
  };

  it("keeps the idea and its pictures when another window asked for the same post first", async () => {
    open({ drafter_live: true }, [expert()], true);
    pickFirst();
    type("Jars and lids");
    paste([picture()]);
    await settle();
    const base = answer;
    answer = (call) => {
      if (call.path !== ASK) return base(call);
      view.slots = [expert({ draft_request: { state: "queued", topic: "Theirs", requested_at: "" } })];
      return { ok: false, status: 409, body: { error: { code: "conflict", message: "a draft is already on its way" } } };
    };
    draft().click();
    await settle();
    expect(calls(ASK)).toHaveLength(1);
    expect(idea().value).toBe("Jars and lids");
    expect(thumbs()).toHaveLength(1);
    expect(said()).toContain("Another window already asked for a draft of this post");
  });

  it("does not offer a sent topic again when it had pictures", async () => {
    open({ drafter_live: true }, [expert()], true);
    pickFirst();
    type("Jars and lids");
    paste([picture()]);
    await settle();
    draft().click();
    await settle();
    expect(calls(ASK)[0].body.refs).toHaveLength(1);
    putAwayComposer(host);
    open({ drafter_live: true }, [expert()], true);
    pickFirst();
    expect([idea().value, thumbs().length]).toEqual(["", 0]);
  });

  it("never writes out the pictures to see whether the left topics changed", async () => {
    open({ drafter_live: true }, [expert()], true);
    type("My own idea"); // so the topic has no place in the line
    pickFirst();
    type("Jars and lids");
    paste([picture()]);
    await settle();
    view.slots = [expert({ has_draft: true })];
    putAwayComposer(host);
    const spy = vi.spyOn(JSON, "stringify");
    open({ drafter_live: true }, [expert({ has_draft: true })], true);
    const longest = Math.max(...spy.mock.results.map((r) => String(r.value).length));
    spy.mockRestore();
    expect(q(".st-np-lost").textContent).toContain("Jars and lids");
    expect(longest).toBeLessThan(2000);
  });

  it("refuses a drop while the draft is being sent, and says so", async () => {
    open();
    type("Shelves");
    const base = answer;
    let land = () => undefined as void;
    const hold = new Promise<void>((done) => { land = done; });
    send.mockImplementation(async (call) => { if (call.path === NEW) await hold; return base(call); });
    draft().click();
    await settle();
    expect(calls(NEW)).toHaveLength(1);
    expect(drop([picture()]).defaultPrevented).toBe(true); // else the frame opens the file
    expect(thumbs()).toHaveLength(0);
    expect(told()).toBe("Not added: the idea was already being sent.");
    land();
    await settle();
  });

  it("shows where a picture lands while one is held over the box", () => {
    open();
    const over = Object.assign(new Event("dragover", { bubbles: true, cancelable: true }), { dataTransfer: { files: [], types: ["Files"] } });
    idea().dispatchEvent(over);
    expect(q(".st-np-box").classList.contains("is-over")).toBe(true);
    expect(q(".st-np-over").textContent).toBe("Drop to add");
  });

  it("gives the picture addresses back once the post is saved", async () => {
    const { held, made } = urls();
    open();
    type("Shelves");
    paste([picture(), picture("b.png")]);
    await settle();
    expect([made(), held.size]).toEqual([2, 2]);
    draft().click();
    await settle();
    expect(calls(NEW)[0].body.refs).toHaveLength(2);
    expect(held.size).toBe(0);
  });

  it("says what stays only with Try again when a new topic is typed for a cancelled expert post", () => {
    const cancelled = (over: object) => [expert({ draft_request: { state: "failed", error: "You cancelled this draft", topic: "Jars", note: "", picture_style: "mix", picture_count: 3, refs: 2, requested_at: "", ...over } } as never)];
    const left = (over: object) => {
      resetComposerKept();
      view = { slots: cancelled(over), rules: RULES, tools: [], channel_ids: {}, drafter_live: true } as unknown as SocialView;
      const context = { server: { request: send }, storage: { user: { get: async () => undefined, set: async () => undefined } } } as unknown as ExtensionContext;
      openComposer(host, { context, pick: "x1", view: () => view, refresh: async () => undefined, moved: vi.fn(), backLabel: () => "Calendar", closed: vi.fn(), saved: vi.fn(), cards: { filter: () => "all", openPost: vi.fn() } } as never);
      expect(idea().value).toBe("Jars");
      const words = q(".st-np-for").querySelector<HTMLElement>("small");
      return words?.hidden ? "" : (words?.textContent ?? null);
    };
    expect(left({})).toBe("Your 2 pictures stay only with Try again.");
    expect(left({ refs: 1 })).toBe("Your picture stays only with Try again.");
    expect(left({ refs: 0 })).toBe("");
    expect(left({ refs: 0, note: null })).toContain("the rest stays only with Try again");
  });
});
