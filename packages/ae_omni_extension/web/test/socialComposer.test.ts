// New post (socialComposer.ts, 2026-12-04): the default time, the Where rules, the body it sends,
// the picture's checks and its upload in 24,000-character parts, the composer in the full view
// (the dashed list row, Cancel's confirm, Add to plan) and the Full episode row in the editor.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetComposerKept } from "../src/social/newPost";
import { resetSavers } from "../src/social/postSave";
import type { SocialSlot, SocialSlotDetail, SocialView } from "../src/api";
import {
  NEW_POST_DAYS,
  newPostBody,
  nextFreeDay,
  PART_CHARS,
  pictureProblem,
  pictureType,
  splitParts,
  toBase64,
  uploadPicture,
  videoChoices,
  wheresFor,
  zonedMs,
} from "../src/socialComposer";
import { closeSocialView, openSocialView } from "../src/socialView";
import { resetTiles } from "../src/tiles";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);
const copied = vi.hoisted(() => ({ copyText: vi.fn(async (_text: string) => true) }));
vi.mock("../src/lot", () => copied);

const NOW = Date.parse("2026-11-11T20:00:00Z"); // Wed Nov 11, 12:00 PM in Los Angeles
const HOUR = 3_600_000;
const TZ = "America/Los_Angeles";
const at = (hours: number) => new Date(NOW + hours * HOUR).toISOString();
const JPEG = [0xff, 0xd8, 0xff, 0xe0];
const PNG = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];

const slot = (id: string, hours: number, fields: Partial<SocialSlot> = {}): SocialSlot => ({
  id,
  kind: "expert",
  platform: "linkedin",
  channel: null,
  anchor: null,
  due: at(hours),
  skippable: false,
  state: "planned",
  rescheduled: false,
  orphan: false,
  draft_error: null,
  title: null,
  tool: null,
  has_draft: false,
  draft_preview: null,
  topic: null,
  draft_by: null,
  posted: null,
  ...fields,
});

function view(slots: SocialSlot[] = defaultSlots()): SocialView {
  return {
    rules: {
      video_li: true,
      video_community: true,
      short_li: true,
      short_li_days: 3,
      live_li: true,
      tool_every_days: 7,
      expert_per_week: 1,
      expert_weekday: 2,
      li_weekly_target: 3,
      gap_days: 7,
      alarm_hhmm: "09:00",
      tz: TZ,
    },
    tools: [
      { id: "diagram", name: "Diagram tool", url: "https://tools.example.com/diagram-tool", note: null, active: true },
      { id: "old", name: "Old tool", url: "https://tools.example.com/old", note: null, active: false },
    ],
    uploads_meta: { ae: { read_at: at(-0.5), ok: true, error: null, count: 1 }, hc: { read_at: at(-0.5), ok: true, error: null, count: 1 } },
    gaps: {
      ae: { read_failed: false, error: null, stale: false, upload_gap: false },
      hc: { read_failed: false, error: null, stale: false, upload_gap: false },
    },
    score: {
      week_posted: 0,
      week_target: 3,
      on_pace: true,
      promoted: 0,
      promoted_of: 0,
      missed: 0,
      streak: 0,
      best_streak: 0,
      on_time_pct: null,
      on_time_of: 0,
      community_30d: { posted: 0, total: 0 },
      weeks: [],
      first_week: false,
      unposted: [],
      unposted_total: 0,
      rotation: [],
      pace: { ae: { long: 0, short: 0, live: 0 }, hc: { long: 0, short: 0, live: 0 } },
    },
    slots,
    slot_count: slots.length,
    truncated: false,
    channel_ids: { ae: "UCexampleChannelOne", hc: "UCexampleChannelTwo" },
  } as SocialView;
}

// Wed Nov 11 has two posts, Thu Nov 12 has a skipped one (it does not count), Fri Nov 13 one.
const defaultSlots = () => [
  slot("li-expert-2026w46-1", 3),
  slot("li-video-hc-bbbbbbbbbbb", 4, { kind: "video", channel: "hc", anchor: "bbbbbbbbbbb", title: "HC tour" }),
  slot("li-skipped", 24, { state: "skipped" }),
  slot("li-tool-2026w46", 50, { kind: "tool", tool: "Diagram tool" }),
];

type Call = { method: string; path: string; body?: unknown };
function stub(handler: (call: Call) => unknown) {
  const request = vi.fn(async (call: Call) => ({ ok: true, status: 200, body: handler(call) }));
  const openExternal = vi.fn(async (_url: string) => undefined);
  const context = {
    view: "fabric",
    server: { request },
    navigation: { openExternal },
    storage: { user: { get: vi.fn(async () => undefined), set: vi.fn(async () => undefined) } },
  } as unknown as ExtensionContext;
  return { context, request, openExternal };
}

const flush = () => vi.advanceTimersByTimeAsync(0);
const q = (sel: string) => document.querySelector<HTMLElement>(sel);
const all = (sel: string) => [...document.querySelectorAll<HTMLElement>(sel)];
const btn = (label: string) => all("button").find((b) => b.textContent === label) as HTMLButtonElement;

beforeEach(() => {
  resetSavers();
  resetComposerKept();
  resetTiles();
  copied.copyText.mockClear();
  document.body.replaceChildren();
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(NOW);
  URL.createObjectURL = vi.fn(() => "blob:picture");
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  closeSocialView();
  vi.useRealTimers();
});

describe("the composer's rules", () => {
  it("turns a wall clock time in the rules' zone into an instant, across a DST change", () => {
    expect(new Date(zonedMs("2026-11-12", 9, 0, TZ)).toISOString()).toBe("2026-11-12T17:00:00.000Z");
    expect(new Date(zonedMs("2026-07-01", 9, 0, TZ)).toISOString()).toBe("2026-07-01T16:00:00.000Z");
    expect(new Date(zonedMs("2026-11-01", 9, 0, TZ)).toISOString()).toBe("2026-11-01T17:00:00.000Z");
  });

  it("suggests 9:00 AM on the next day with no post, skipped posts not counting", () => {
    expect(new Date(nextFreeDay(defaultSlots(), TZ, NOW)).toISOString()).toBe("2026-11-12T17:00:00.000Z");
    const busy = [...defaultSlots(), slot("thu", 26)];
    expect(new Date(nextFreeDay(busy, TZ, NOW)).toISOString()).toBe("2026-11-14T17:00:00.000Z");
  });

  it("keeps expert and tool posts on LinkedIn and a video's promotion on its channel", () => {
    expect(wheresFor("own", null)).toEqual(["ae-li", "hc-li", "ae-yt", "hc-yt"]);
    expect(wheresFor("expert", null)).toEqual(["ae-li", "hc-li"]);
    expect(wheresFor("tool", null)).toEqual(["ae-li", "hc-li"]);
    expect(wheresFor("video", "hc")).toEqual(["hc-li", "hc-yt"]);
  });

  it("lists each upload once as a video to promote, newest first", () => {
    const slots = [
      slot("a", 1, { kind: "video", channel: "ae", anchor: "v1", title: "One" }),
      slot("b", 30, { kind: "short", channel: "hc", anchor: "v2", title: "Two" }),
      slot("c", 40, { kind: "video", platform: "yt_community", channel: "ae", anchor: "v1", title: "One" }),
      slot("d", 50, { kind: "tool", tool: "x" }),
    ];
    expect(videoChoices(slots)).toEqual([
      { id: "v2", channel: "hc", title: "Two" },
      { id: "v1", channel: "ae", title: "One" },
    ]);
  });

  it("builds the body POST /social/new takes, or says what is missing", () => {
    const base = { kind: "own" as const, where: "hc-yt" as const, due: NOW + 24 * HOUR, text: "Hi", tool: null, video: null };
    expect(newPostBody(base, NOW)).toEqual({ kind: "own", platform: "yt_community", channel: "hc", due: "2026-11-12T20:00:00.000Z", text: "Hi" });
    expect(newPostBody({ ...base, kind: "tool", where: "ae-li", tool: "diagram" }, NOW)).toMatchObject({ kind: "tool", platform: "linkedin", channel: "ae", tool: "diagram" });
    expect(newPostBody({ ...base, kind: "video", video: { id: "v1", channel: "hc" } }, NOW)).toMatchObject({ video_id: "v1" });
    expect(newPostBody({ ...base, kind: "tool" }, NOW)).toBe("Pick the tool to promote.");
    expect(newPostBody({ ...base, kind: "video" }, NOW)).toBe("Pick the video to promote.");
    expect(newPostBody({ ...base, due: NOW - 1 }, NOW)).toBe("Pick a time after now.");
    expect(newPostBody({ ...base, due: NOW + 29 * 24 * HOUR }, NOW)).toBe("Pick a time at most 28 days ahead, the span the list shows.");
    expect(newPostBody({ ...base, due: NOW + 27 * 24 * HOUR }, NOW)).toMatchObject({ kind: "own" });
    // An own post needs its text; the others may leave it to the weekly drafter.
    expect(newPostBody({ ...base, text: "  " }, NOW)).toContain("Write the post's text first");
    expect(newPostBody({ ...base, kind: "expert", where: "ae-li", text: "" }, NOW)).toMatchObject({ kind: "expert", text: "" });
    expect(newPostBody({ ...base, text: "a".repeat(3001) }, NOW)).toContain("over 3,000 characters");
  });
});

describe("the picture upload", () => {
  it("knows a JPEG or PNG by its first bytes and refuses anything else or over 3 MB", () => {
    expect(pictureType(new Uint8Array(JPEG))).toBe("image/jpeg");
    expect(pictureType(new Uint8Array(PNG))).toBe("image/png");
    expect(pictureType(new Uint8Array([0x47, 0x49, 0x46, 0x38]))).toBeNull();
    expect(pictureProblem(new Uint8Array([0x47, 0x49, 0x46, 0x38]))).toContain("not a JPEG or PNG");
    const big = new Uint8Array(3 * 1024 * 1024 + 1);
    big.set(JPEG);
    expect(pictureProblem(big)).toContain("the limit is 3 MB");
    expect(pictureProblem(new Uint8Array(JPEG))).toBeNull();
  });

  it("splits the base64 text into 24,000-character parts, the last one shorter", () => {
    const bytes = new Uint8Array(40_000).map((_, i) => i % 251);
    const b64 = toBase64(bytes);
    expect(Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))).toEqual(bytes);
    const parts = splitParts(b64);
    expect(parts.map((p) => p.length)).toEqual([PART_CHARS, PART_CHARS, b64.length - 2 * PART_CHARS]);
    expect(parts.join("")).toBe(b64);
    expect(splitParts("a".repeat(PART_CHARS))).toHaveLength(1);
  });

  it("sends the parts in order and reports each one landing", async () => {
    const { context, request } = stub(() => ({ ok: true }));
    const bytes = new Uint8Array(40_000);
    bytes.set(JPEG);
    const seen: Array<[number, number]> = [];
    await uploadPicture(context, "new-own-1", bytes, (done, total) => seen.push([done, total]));
    expect(seen).toEqual([
      [0, 3],
      [1, 3],
      [2, 3],
      [3, 3],
    ]);
    const bodies = request.mock.calls.map(([call]) => call.body as { id: string; part: number; parts: number; data: string });
    expect(request.mock.calls.every(([call]) => call.path === "/v1/ae/social/upload-picture" && call.method === "POST")).toBe(true);
    const tokens = new Set(request.mock.calls.map(([call]) => (call.body as { token: string }).token));
    expect(tokens.size).toBe(1);
    expect([...tokens][0]).toMatch(/^[0-9a-f]{24}$/);
    await uploadPicture(context, "new-own-1", new Uint8Array(JPEG), () => undefined);
    expect((request.mock.calls.at(-1)?.[0].body as { token: string }).token).not.toBe([...tokens][0]);
    expect(bodies.map((b) => [b.id, b.part, b.parts, b.data.length])).toEqual([
      ["new-own-1", 0, 3, 24_000],
      ["new-own-1", 1, 3, 24_000],
      ["new-own-1", 2, 3, toBase64(bytes).length - 48_000],
    ]);
  });

  it("stops at the first part that fails", async () => {
    let n = 0;
    const request = vi.fn(async () => (n++ === 1 ? { ok: false, status: 409, body: { error: { code: "conflict", message: "Part 1 is missing." } } } : { ok: true, status: 200, body: { ok: true } }));
    const context = { server: { request } } as unknown as ExtensionContext;
    await expect(uploadPicture(context, "x", new Uint8Array(40_000), () => undefined)).rejects.toThrow();
    expect(request).toHaveBeenCalledTimes(2);
  });
});

describe("New post in the full view", () => {
  const created = (fields: Partial<SocialSlotDetail> = {}): SocialSlotDetail => ({
    ...slot("new-own-20261112-abc123", 21, { kind: "own", channel: "ae", has_draft: true, draft_by: "reid" }),
    draft: { text: "My words", topic: null, by: "reid", edited: true },
    ...fields,
  });
  const open = (handler: (call: Call) => unknown = (call) => (call.path === "/v1/ae/social/upload-picture" ? { ok: true } : created())) => {
    const s = stub(handler);
    const refresh = vi.fn(async () => undefined);
    openSocialView(s.context, view(), null, refresh);
    return { ...s, refresh };
  };
  const type = (text: string) => {
    const area = q(".sv-editor .sv-ed-text") as HTMLTextAreaElement;
    area.value = text;
    area.dispatchEvent(new Event("input"));
  };

  it("opens in the middle pane with the suggested time and a dashed row on that day", () => {
    open();
    btn("New post").click();
    expect(q(".sv-editor")?.hidden).toBe(false);
    expect(q(".sv-pane-empty")?.hidden).toBe(true);
    expect(q(".sv-ed-tool")?.textContent).toBe("Add to planPost nowCancel");
    expect(all(".sv-nc-seg")[0].textContent).toBe("Own postExpertToolPromote a video");
    expect((q(".sv-nc-when-in") as HTMLInputElement).value).toBe("2026-11-12T09:00");
    expect(q(".st-np-fold .sv-nc-hint")?.textContent).toBe("Suggested: the next day with no post, 9:00 AM.");
    expect(q(".sv-ed-count")?.textContent).toBe("0 / 3,000");
    const row = q(".sv-lrow-new") as HTMLElement;
    expect(row.textContent).toBe("New post (not saved)9:00 AM · AE page");
    const heads = all(".sv-dh, .sv-lrow-new");
    expect(heads[heads.indexOf(row) - 1].dataset.day).toBe("2026-11-12");
    // Draft it for me (phase 3) shows for Own post, the default kind.
    expect(q(".sv-nc-draft")?.textContent).toBe("Draft it for me");
    expect(q(".st-np-cards")).toBeNull(); // the pop-up's own list stands beside it
  });

  it("gives the focus to what is written from the dashed row: the idea line, or the text of an open fold", () => {
    open();
    btn("New post").click();
    const row = () => q(".sv-lrow-new") as HTMLButtonElement;
    row().focus();
    row().click();
    expect(document.activeElement).toBe(q(".sv-nc-topic"));
    (q(".st-np-line") as HTMLButtonElement).click();
    row().focus();
    row().click();
    expect(document.activeElement).toBe(q(".sv-ed-text"));
  });

  it("goes back to the list without a question and keeps the text", () => {
    open();
    btn("New post").click();
    type("My words");
    (q(".sv-nc-back") as HTMLButtonElement).click();
    expect([q(".sv-ed-guard"), q(".sv-editor")?.hidden]).toEqual([null, true]);
    btn("New post").click();
    expect((q(".sv-ed-text") as HTMLTextAreaElement).value).toBe("My words");
  });

  it("moves the dashed row with Where, and Tool keeps Where on LinkedIn", () => {
    open();
    btn("New post").click();
    (all(".sv-nc-opt").find((b) => b.textContent === "HC YouTube") as HTMLButtonElement).click();
    expect(q(".sv-lrow-new")?.textContent).toContain("HC YouTube");
    (all(".sv-nc-opt").find((b) => b.textContent === "Tool") as HTMLButtonElement).click();
    expect(all(".sv-nc-opt").filter((b) => (b as HTMLButtonElement).disabled).map((b) => b.textContent)).toEqual(["AE YouTube", "HC YouTube"]);
    expect(q(".sv-nc-opt.is-on[data-value='ae-li']")).toBeTruthy();
    expect([...(q(".sv-nc-select") as HTMLSelectElement).options].map((o) => o.textContent)).toEqual(["Diagram tool"]);
  });

  it("asks before Cancel throws away typed text, and closes at once when empty", () => {
    open();
    btn("New post").click();
    type("Something");
    btn("Cancel").click();
    expect(q(".sv-nc-ask")?.textContent).toContain("Discard unsaved edits?");
    expect(q(".sv-lrow-new")).toBeTruthy();
    btn("Discard").click();
    expect(q(".sv-lrow-new")).toBeNull();
    expect(q(".sv-editor")?.hidden).toBe(true);
    btn("New post").click();
    btn("Cancel").click();
    expect(q(".sv-editor")?.hidden).toBe(true);
  });

  it("Add to plan sends the post, uploads the picture in parts, then opens the saved post", async () => {
    const { request, refresh } = open();
    btn("New post").click();
    type("My words");
    const input = q(".sv-nc-file") as HTMLInputElement;
    const bytes = new Uint8Array(30_000);
    bytes.set(JPEG);
    Object.defineProperty(input, "files", { value: [new File([bytes], "me.jpg", { type: "image/jpeg" })], configurable: true });
    input.dispatchEvent(new Event("change"));
    await vi.waitFor(() => expect(q(".sv-nc-chosen img")).toBeTruthy());
    expect(q(".sv-nc-name")?.textContent).toBe("me.jpg");
    btn("Add to plan").click();
    await flush();
    await flush();
    const calls = request.mock.calls.map(([call]) => call);
    expect(calls[0]).toEqual({
      method: "POST",
      path: "/v1/ae/social/new",
      body: { kind: "own", platform: "linkedin", channel: "ae", due: "2026-11-12T17:00:00.000Z", text: "My words" },
    });
    const parts = calls.filter((c) => c.path === "/v1/ae/social/upload-picture").map((c) => c.body as { id: string; part: number; parts: number });
    expect(parts.map((p) => [p.id, p.part, p.parts])).toEqual([
      ["new-own-20261112-abc123", 0, 2],
      ["new-own-20261112-abc123", 1, 2],
    ]);
    expect(refresh).toHaveBeenCalled();
    await flush();
    expect(q(".sv-lrow-new")).toBeNull();
    expect(request.mock.calls.some(([c]) => c.path === "/v1/ae/social/slot")).toBe(true);
    expect(q(".sv-editor")?.dataset.slot).toBe("new-own-20261112-abc123");
  });

  it("refuses a file that is not a JPEG or PNG and keeps the drop", async () => {
    open();
    btn("New post").click();
    const input = q(".sv-nc-file") as HTMLInputElement;
    Object.defineProperty(input, "files", { value: [new File([new Uint8Array([0x47, 0x49, 0x46, 0x38])], "a.gif")], configurable: true });
    input.dispatchEvent(new Event("change"));
    await vi.waitFor(() => expect(q(".sv-ed-status")?.textContent).toContain("not a JPEG or PNG"));
    expect(q(".sv-nc-chosen")).toBeNull();
    expect(q(".sv-nc-drop")).toBeTruthy();
  });

  it("offers Use a video thumbnail only for Promote a video", () => {
    open();
    btn("New post").click();
    expect(btn("Use a video thumbnail")).toBeUndefined();
    (all(".sv-nc-opt").find((b) => b.textContent === "Promote a video") as HTMLButtonElement).click();
    expect(btn("Use a video thumbnail")).toBeTruthy();
    expect(q(".sv-nc-note")?.textContent).toContain("thumbnail goes with this post");
    // The HC upload is the only one, so Where keeps to HC.
    expect(q(".sv-nc-opt.is-on[data-value='hc-li']")).toBeTruthy();
  });

  it("keeps the save error on screen with the text", async () => {
    const { request } = open(() => {
      throw new Error("down");
    });
    request.mockResolvedValueOnce({ ok: false, status: 422, body: { error: { code: "invalid_input", message: "Pick a time after now." } } });
    btn("New post").click();
    type("Keep me");
    btn("Add to plan").click();
    await flush();
    expect(q(".sv-ed-status")?.textContent).toContain("Could not add the post");
    expect((q(".sv-editor .sv-ed-text") as HTMLTextAreaElement).value).toBe("Keep me");
  });
});

describe("the Full episode row", () => {
  it("lists the full episode's file and opens its SharePoint link in a new tab", async () => {
    const short = slot("li-short-ae-ccccccccccc", 5, { kind: "short", channel: "ae", anchor: "ccccccccccc", title: "A Short" });
    const detail: SocialSlotDetail = {
      ...short,
      draft: { text: "Words", topic: null, by: "auto", edited: false },
      collab_steps: {
        page: null,
        word: null,
        video: { name: "short.mp4", url: "https://example.sharepoint.com/short" },
        first_comment: null,
        draft_has_link: false,
        full_file: { name: "episode.mp4", url: "https://example.sharepoint.com/full" },
      },
    };
    const s = stub(() => detail);
    openSocialView(s.context, view([short]), null, vi.fn(async () => undefined));
    (q('[data-slot="li-short-ae-ccccccccccc"]') as HTMLElement).click();
    await flush();
    const row = all(".st-post-row").find((r) => r.textContent?.includes("Full episode")) as HTMLElement;
    expect(row.textContent).toContain("episode.mp4 · SharePoint");
    (row.querySelector("button") as HTMLButtonElement).click();
    await flush();
    expect(s.openExternal).toHaveBeenCalledWith("https://example.sharepoint.com/full");
  });
});

describe("New post, review round 1", () => {
  const created = (): SocialSlotDetail => ({
    ...slot("new-own-20261112-abc123", 21, { kind: "own", channel: "ae", has_draft: true, draft_by: "reid" }),
    draft: { text: "My words", topic: null, by: "reid", edited: true },
  });
  type Pending = { call: Call; resolve: (r: { ok: boolean; status: number; body: unknown }) => void };
  /** A server whose answers the test hands out one at a time. */
  const held = () => {
    const pending: Pending[] = [];
    const request = vi.fn((call: Call) => new Promise<{ ok: boolean; status: number; body: unknown }>((resolve) => pending.push({ call, resolve })));
    const context = {
      view: "fabric",
      server: { request },
      navigation: { openExternal: vi.fn(async () => undefined) },
      storage: { user: { get: vi.fn(async () => undefined), set: vi.fn(async () => undefined) } },
    } as unknown as ExtensionContext;
    const refresh = vi.fn(async () => undefined);
    openSocialView(context, view(), null, refresh);
    const answer = async (body: unknown, ok = true, status = 200) => {
      const next = pending.shift();
      if (!next) throw new Error("no request is waiting");
      next.resolve({ ok, status, body });
      await flush();
      await flush();
      return next.call;
    };
    return { request, pending, answer, refresh };
  };
  const type = (text: string) => {
    const area = q(".sv-editor .sv-ed-text") as HTMLTextAreaElement;
    area.value = text;
    area.dispatchEvent(new Event("input"));
  };
  const choosePicture = async (size = 30_000) => {
    const input = q(".sv-nc-file") as HTMLInputElement;
    const bytes = new Uint8Array(size);
    bytes.set(JPEG);
    Object.defineProperty(input, "files", { value: [new File([bytes], "me.jpg", { type: "image/jpeg" })], configurable: true });
    input.dispatchEvent(new Event("change"));
    await vi.waitFor(() => expect(q(".sv-nc-chosen img")).toBeTruthy());
  };
  const newPaths = (request: { mock: { calls: Array<[Call]> } }) => request.mock.calls.filter(([c]) => c.path === "/v1/ae/social/new").length;

  it("disables every control while saving, so a second click or Cancel does nothing", async () => {
    const { request, answer, pending } = held();
    btn("New post").click();
    type("My words");
    btn("Add to plan").click();
    await flush();
    expect(pending).toHaveLength(1);
    const editor = q(".sv-editor") as HTMLElement;
    const controls = [...editor.querySelectorAll<HTMLButtonElement | HTMLTextAreaElement | HTMLInputElement | HTMLSelectElement>("button, textarea, input, select")];
    expect(controls.length).toBeGreaterThan(10);
    expect(controls.filter((c) => !c.disabled).map((c) => c.textContent || c.className)).toEqual([]);
    expect(editor.getAttribute("aria-busy")).toBe("true");
    // A double click, Post now, Cancel and Back all do nothing.
    btn("Add to plan").click();
    (q(".sv-nc-now") as HTMLButtonElement).click();
    btn("Cancel").click();
    (q(".sv-nc-back") as HTMLButtonElement).click();
    await flush();
    expect(newPaths(request)).toBe(1);
    expect(q(".sv-ed-status")?.textContent).not.toContain("Discard");
    await answer(created());
    expect(newPaths(request)).toBe(1);
    await answer(created()); // the slot read for the editor
    expect(q(".sv-editor")?.dataset.slot).toBe("new-own-20261112-abc123");
  });

  it("keeps the composer open with Retry picture and Done when the picture fails after the save", async () => {
    const { request, answer } = held();
    btn("New post").click();
    type("My words");
    await choosePicture();
    btn("Add to plan").click();
    await flush();
    await answer(created()); // the post
    await answer({ ok: true }); // part 0
    await answer({ error: { code: "internal_error", message: "disk full" } }, false, 500); // part 1
    expect(q(".sv-ed-status")?.textContent).toContain("Post saved. The picture did not upload");
    expect(q(".sv-ed-status")?.textContent).not.toContain("Open the post");
    expect(q(".sv-lrow-new")).toBeTruthy();
    expect(btn("Add to plan").disabled).toBe(true);
    expect(btn("Retry picture").disabled).toBe(false);
    // Leaving now discards nothing: the post is saved.
    expect(q(".sv-editor")?.dataset.dirty).toBeUndefined();
    // Retry sends only the picture, as a new upload.
    btn("Retry picture").click();
    await flush();
    const first = await answer({ ok: true });
    expect(first.path).toBe("/v1/ae/social/upload-picture");
    expect((first.body as { part: number }).part).toBe(0);
    await answer({ ok: true, c: "c1", sha: "0123456789abcdef" });
    expect(newPaths(request)).toBe(1);
    const tokens = request.mock.calls.filter(([c]) => c.path === "/v1/ae/social/upload-picture").map(([c]) => (c.body as { token: string }).token);
    expect(new Set(tokens).size).toBe(2);
    await answer(created()); // the slot read: the saved post opens
    expect(q(".sv-editor")?.dataset.slot).toBe("new-own-20261112-abc123");
  });

  it("Done after a failed picture opens the saved post without sending anything new", async () => {
    const { request, answer } = held();
    btn("New post").click();
    type("My words");
    await choosePicture(100);
    btn("Add to plan").click();
    await flush();
    await answer(created());
    await answer({ error: { code: "conflict", message: "no" } }, false, 409);
    const before = request.mock.calls.length;
    btn("Done").click();
    await flush();
    expect(request.mock.calls.slice(before).map(([c]) => c.path)).toEqual(["/v1/ae/social/slot"]);
    await answer(created());
    expect(q(".sv-lrow-new")).toBeNull();
    expect(q(".sv-editor")?.dataset.slot).toBe("new-own-20261112-abc123");
  });

  it("asks before Cancel when a picture was chosen or a field changed, not only typed text", async () => {
    held();
    btn("New post").click();
    await choosePicture(100);
    btn("Cancel").click();
    expect(q(".sv-nc-ask")?.textContent).toContain("Discard unsaved edits?");
    btn("Discard").click();
    expect(q(".sv-editor")?.hidden).toBe(true);
    btn("New post").click();
    (all(".sv-nc-opt").find((b) => b.textContent === "HC page") as HTMLButtonElement).click();
    btn("Cancel").click();
    expect(q(".sv-nc-ask")?.textContent).toContain("Discard unsaved edits?");
    btn("Keep editing").click();
    expect(q(".sv-lrow-new")).toBeTruthy();
  });

  it("ignores list rows, New post, the week arrows, the tabs and Close while it saves (review round 2)", async () => {
    const { request, answer, pending } = held();
    btn("New post").click();
    type("My words");
    btn("Add to plan").click();
    await flush();
    expect(pending).toHaveLength(1);
    (q('.sv-lrow[data-slot="li-expert-2026w46-1"]') as HTMLElement).click();
    (q('[aria-label="Next week"]') as HTMLElement).click();
    (q(".sv-new-btn") as HTMLElement).click();
    btn("Month").click();
    (q(".ae-dialog-close") as HTMLElement).click();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await flush();
    expect(q(".ae-dialog")).toBeTruthy();
    expect(q(".sv-lrow-new")).toBeTruthy();
    expect(q(".sv-ed-status")?.textContent).not.toContain("Discard");
    expect(request.mock.calls.map(([c]) => c.path)).toEqual(["/v1/ae/social/new"]);
    await answer(created());
    await answer(created()); // the slot read: the saved post opens
    expect(q(".sv-editor")?.dataset.slot).toBe("new-own-20261112-abc123");
    // Saved: the view takes clicks again.
    (q(".ae-dialog-close") as HTMLElement).click();
    expect(q(".ae-dialog")).toBeNull();
  });

  it("reads the card again when another post opens after a failed picture (review round 2)", async () => {
    const { answer, refresh } = held();
    btn("New post").click();
    type("My words");
    await choosePicture(100);
    btn("Add to plan").click();
    await flush();
    await answer(created());
    await answer({ error: { code: "conflict", message: "no" } }, false, 409);
    expect(btn("Retry picture")).toBeTruthy();
    refresh.mockClear();
    (q('.sv-lrow[data-slot="li-expert-2026w46-1"]') as HTMLElement).click();
    await flush();
    expect(q(".sv-ed-status")?.textContent ?? "").not.toContain("Discard");
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(q(".sv-lrow-new")).toBeNull();
    expect(q(".sv-editor")?.dataset.slot).toBe("li-expert-2026w46-1");
  });

  it("opens the saved post once on a double click of Done (review round 2)", async () => {
    const { request, answer } = held();
    btn("New post").click();
    type("My words");
    await choosePicture(100);
    btn("Add to plan").click();
    await flush();
    await answer(created());
    await answer({ error: { code: "conflict", message: "no" } }, false, 409);
    const done = btn("Done");
    const retry = btn("Retry picture");
    done.click();
    done.click();
    await flush();
    expect(done.disabled).toBe(true);
    expect(retry.disabled).toBe(true);
    const reads = () => request.mock.calls.filter(([c]) => c.path === "/v1/ae/social/slot").length;
    expect(reads()).toBe(1);
    await answer(created());
    await flush();
    expect(reads()).toBe(1);
    expect(q(".sv-editor")?.dataset.slot).toBe("new-own-20261112-abc123");
  });

  it("keeps Retry picture one click at a time", async () => {
    const { request, answer } = held();
    btn("New post").click();
    type("My words");
    await choosePicture(100);
    btn("Add to plan").click();
    await flush();
    await answer(created());
    await answer({ error: { code: "conflict", message: "no" } }, false, 409);
    const retry = btn("Retry picture");
    retry.click();
    retry.click();
    await flush();
    expect(request.mock.calls.filter(([c]) => c.path === "/v1/ae/social/upload-picture")).toHaveLength(2);
  });

  it("gives up on a /social/new with no answer after 60 seconds, reads the list again and frees the view", async () => {
    const { request, pending, refresh } = held();
    btn("New post").click();
    type("My words");
    btn("Add to plan").click();
    await flush();
    expect(pending).toHaveLength(1);
    refresh.mockClear();
    await vi.advanceTimersByTimeAsync(59_999);
    expect(btn("Add to plan").disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    await flush();
    expect(refresh).toHaveBeenCalledTimes(1);
    const said = q(".sv-ed-status")?.textContent ?? "";
    expect(said).toContain("The server did not answer in 60 seconds. Try again.");
    expect(said).toContain("Check the list before saving again");
    expect(btn("Add to plan").disabled).toBe(false);
    expect((q(".sv-editor .sv-ed-text") as HTMLTextAreaElement).value).toBe("My words");
    expect(q(".sv-lrow-new")).toBeTruthy(); // the composer and its dashed row stay
    expect(newPaths(request)).toBe(1);
    (q(".ae-dialog-close") as HTMLElement).click();
    expect(q(".ae-dialog")).toBeNull();
  });

  it("gives up on an upload part with no answer after 60 seconds: the post is saved, Retry picture shows", async () => {
    const { pending, answer } = held();
    btn("New post").click();
    type("My words");
    await choosePicture(100);
    btn("Add to plan").click();
    await flush();
    await answer(created());
    expect(pending.map((p) => p.call.path)).toEqual(["/v1/ae/social/upload-picture"]);
    await vi.advanceTimersByTimeAsync(60_000);
    await flush();
    expect(q(".sv-ed-status")?.textContent).toContain("Post saved. The picture did not upload (The server did not answer in 60 seconds. Try again.)");
    expect(btn("Retry picture").disabled).toBe(false);
    expect(q(".sv-editor")?.dataset.busy).toBeUndefined();
  });

  it("refuses a picture over 3 MB by its size, before reading it", async () => {
    held();
    btn("New post").click();
    const input = q(".sv-nc-file") as HTMLInputElement;
    const file = new File([new Uint8Array(8)], "huge.jpg", { type: "image/jpeg" });
    Object.defineProperty(file, "size", { value: 3 * 1024 * 1024 + 1 });
    const read = vi.spyOn(file, "arrayBuffer");
    Object.defineProperty(input, "files", { value: [file], configurable: true });
    input.dispatchEvent(new Event("change"));
    await flush();
    expect(q(".sv-ed-status")?.textContent).toContain("the limit is 3 MB");
    expect(read).not.toHaveBeenCalled();
  });

  it("limits When to the 28 days the list shows, and asks an own post for its text", async () => {
    const { request } = held();
    btn("New post").click();
    expect(NEW_POST_DAYS).toBe(28);
    const when = q(".sv-nc-when-in") as HTMLInputElement;
    expect(when.max).toBe("2026-12-09T12:00");
    expect((q(".sv-editor .sv-ed-text") as HTMLTextAreaElement).placeholder).toBe("Type the post here.");
    btn("Add to plan").click();
    await flush();
    expect(q(".sv-ed-status")?.textContent).toContain("Write the post's text first");
    expect(request).not.toHaveBeenCalled();
    (all(".sv-nc-opt").find((b) => b.textContent === "Expert") as HTMLButtonElement).click();
    expect((q(".sv-editor .sv-ed-text") as HTMLTextAreaElement).placeholder).toContain("weekly drafter");
  });
});
