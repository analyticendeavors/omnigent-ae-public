// Share to LinkedIn on a phone, the picture, the bold first line, the one-line meta and the
// copy order (2026-11-07).

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetSavers } from "../src/social/postSave";
import type { SocialSlot, SocialView } from "../src/api";
import { copyText } from "../src/lot";
import { copyDraft, startFreshCopy } from "../src/socialActions";
import { LIMIT, countChars } from "../src/social/postText";
import { noteReturn, resetPosted } from "../src/socialPosted";
import { resetShareProbe, shareToLinkedin } from "../src/socialShare";
import { closeSocialView, openSocialView } from "../src/socialView";
import { IMAGE_WAIT_MS } from "../src/social/postText";
import { loadMotion, loadVisual, resetVisuals, setMotion } from "../src/socialVisual";
import { boldFirstLine, draftHtml, isFirstLineBold, unboldFirstLine } from "../src/socialWords";
import { resetTiles } from "../src/tiles";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

const NOW = Date.parse("2026-11-11T20:00:00Z");
const HOUR = 3_600_000;
const SHORT = "https://www.youtube.com/shorts/bbbbbbbbbbb";

const target = (fields: Partial<SocialSlot> = {}): SocialSlot => ({
  id: "li-short-ae-bbbbbbbbbbb",
  kind: "short",
  platform: "linkedin",
  channel: "ae",
  anchor: "bbbbbbbbbbb",
  due: new Date(NOW + 2 * HOUR).toISOString(),
  skippable: false,
  state: "planned",
  rescheduled: false,
  orphan: false,
  draft_error: null,
  title: "My Short",
  tool: null,
  url: SHORT,
  has_draft: false,
  draft_preview: null,
  topic: null,
  draft_by: null,
  posted: null,
  visual: { kind: "thumbnail" },
  ...fields,
});

const view = (slots: SocialSlot[]): SocialView =>
  ({
    rules: { tz: "America/Los_Angeles", gap_days: 7, alarm_hhmm: "09:00" },
    tools: [],
    uploads_meta: {},
    gaps: {},
    score: {
      week_posted: 0, week_target: 3, on_pace: true, promoted: 0, promoted_of: 0, missed: 0, streak: 0,
      best_streak: 0, on_time_pct: null, on_time_of: 0, community_30d: { posted: 0, total: 0 }, weeks: [],
      first_week: false, unposted: [], unposted_total: 0, rotation: [], pace: {},
    },
    slots,
    slot_count: slots.length,
    truncated: false,
    channel_ids: { ae: "UCexampleChannelOne" },
    channel_names: { ae: "Analytic Endeavors" },
  }) as unknown as SocialView;

/** matchMedia: `(pointer: coarse)` is `touch`; the phone query is `phone`. */
function media(touch: boolean, phone = true) {
  window.matchMedia = ((query: string) => ({
    matches: query.includes("pointer: coarse") ? touch : phone,
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  })) as never;
}

const JPEG_B64 = btoa("JPEGBYTES");
function stub(slot: SocialSlot, draft: string | null = null) {
  const request = vi.fn(async (call: { path: string }) => {
    let body: unknown = view([slot]);
    if (call.path === "/v1/ae/social/slot") {
      body = { ...slot, draft: draft && { text: draft, topic: null, by: "reid", edited: true }, has_draft: draft !== null };
    } else if (call.path.startsWith("/v1/ae/social/visual/")) {
      body = { type: "image/jpeg", size: 9, parts: 1, part: 0, data: JPEG_B64 };
    }
    return { ok: true, status: 200, body };
  });
  const openExternal = vi.fn(async (_url: string) => undefined);
  type Options = { text?: string; files?: File[]; probe?: true };
  type Answer = { shared?: true; files_dropped?: true; available?: boolean };
  // A probe says a share sheet exists; anything else is a share that goes through.
  const share = vi.fn(async (options: Options): Promise<Answer> => (options.probe ? { available: true } : { shared: true }));
  const context = {
    view: "fabric",
    server: { request },
    navigation: { openExternal, share },
    storage: { user: { get: vi.fn(async () => undefined), set: vi.fn(async () => undefined) } },
  } as unknown as ExtensionContext;
  return { context, request, openExternal, share };
}

const flush = () => vi.advanceTimersByTimeAsync(0);
const q = (sel: string) => document.querySelector<HTMLElement>(sel);
const k = (key: string) => q(`[data-k="${key}"]`) as HTMLButtonElement;

/** The calls that really shared (a probe shares nothing). */
const shares = (share: { mock: { calls: Array<[{ probe?: true; text?: string; files?: File[] }]> } }) =>
  share.mock.calls.map((c) => c[0]).filter((o) => !o.probe);

async function openEditor(slot: SocialSlot, draft: string | null = null) {
  const s = stub(slot, draft);
  openSocialView(s.context, view([slot]), null, vi.fn(async () => undefined), slot.id);
  await flush();
  await flush();
  k("write")?.click(); // a post with no text yet opens on that, not in the text box
  return s;
}

beforeEach(() => {
  resetSavers();
  resetTiles();
  resetPosted();
  resetVisuals();
  resetShareProbe();
  URL.createObjectURL = vi.fn(() => "blob:picture");
  document.body.replaceChildren();
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  closeSocialView();
  vi.useRealTimers();
  delete (window as { matchMedia?: unknown }).matchMedia;
});

describe("copyText", () => {
  afterEach(() => {
    Reflect.deleteProperty(document, "execCommand");
    Reflect.deleteProperty(navigator, "clipboard");
  });

  it("does the selection copy synchronously, before any await, and the clipboard API only if it failed", async () => {
    const order: string[] = [];
    document.execCommand = vi.fn(() => {
      order.push("exec");
      return true;
    });
    const write = vi.fn(async () => {
      order.push("clipboard");
    });
    Object.defineProperty(navigator, "clipboard", { value: { writeText: write }, configurable: true });
    const done = copyText("hello"); // not awaited: the selection copy has already run
    expect(document.execCommand).toHaveBeenCalledWith("copy");
    expect(order).toEqual(["exec"]);
    await expect(done).resolves.toBe(true);
    expect(write).not.toHaveBeenCalled();

    document.execCommand = vi.fn(() => false);
    await expect(copyText("again")).resolves.toBe(true);
    expect(write).toHaveBeenCalledWith("again");
    write.mockRejectedValueOnce(new Error("denied"));
    await expect(copyText("third")).resolves.toBe(false);
  });
});

describe("draftHtml", () => {
  it("makes one paragraph per line, and an empty paragraph for a blank line", () => {
    expect(draftHtml("one\ntwo\n\nthree")).toBe("<p>one</p><p>two</p><p><br></p><p>three</p>");
    expect(draftHtml("a\r\n\r\n\r\nb")).toBe("<p>a</p><p><br></p><p><br></p><p>b</p>");
    expect(draftHtml("single")).toBe("<p>single</p>");
  });

  it("escapes markup and leaves links and hashtags as text", () => {
    expect(draftHtml(`<b>"A" & 'B'</b>`)).toBe("<p>&lt;b&gt;&quot;A&quot; &amp; &#39;B&#39;&lt;/b&gt;</p>");
    expect(draftHtml("https://example.test/a_b #PowerBI")).toBe("<p>https://example.test/a_b #PowerBI</p>");
    const host = document.createElement("div");
    host.innerHTML = draftHtml("https://example.test/?a=1&b=2");
    expect(host.textContent).toBe("https://example.test/?a=1&b=2");
    expect(host.querySelector("a")).toBeNull();
  });
});

describe("a draft on the clipboard", () => {
  class Item {
    constructor(readonly types: Record<string, Blob | Promise<Blob>>) {}
  }
  const read = async (item: Item, type: string) => (await item.types[type]).text();
  const clipboard = (value: unknown) => Object.defineProperty(navigator, "clipboard", { value, configurable: true });
  const written: Item[] = [];
  const write = vi.fn(async (items: Item[]) => {
    written.push(...items);
  });

  beforeEach(() => {
    written.length = 0;
    write.mockClear();
    vi.stubGlobal("ClipboardItem", Item);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    Reflect.deleteProperty(document, "execCommand");
    Reflect.deleteProperty(navigator, "clipboard");
  });

  /** An execCommand that fires the copy event as a browser does, and keeps what the listener set. */
  const copyEvent = () => {
    const data: Record<string, string> = {};
    const events: Event[] = [];
    document.execCommand = vi.fn(() => {
      const event = new Event("copy", { bubbles: true, cancelable: true });
      Object.defineProperty(event, "clipboardData", { value: { setData: (type: string, value: string) => (data[type] = value) } });
      document.body.dispatchEvent(event);
      events.push(event);
      return true;
    });
    return { data, events };
  };

  it("puts both types on the selection copy, inside the call, and takes its listener away again", async () => {
    const { data, events } = copyEvent();
    const done = copyDraft("one\ntwo");
    expect(data).toEqual({ "text/plain": "one\ntwo", "text/html": "<p>one</p><p>two</p>" });
    expect(events[0].defaultPrevented).toBe(true);
    await expect(done).resolves.toBe("Copied");
    for (const key of Object.keys(data)) delete data[key];
    await copyText("a link"); // no html: exactly as before, and the old listener is gone
    expect(data).toEqual({});
    expect(events[1].defaultPrevented).toBe(false);
  });

  it("writes both types through the clipboard API when the selection copy fails, else plain text", async () => {
    document.execCommand = vi.fn(() => false);
    const writeText = vi.fn(async () => undefined);
    clipboard({ write, writeText });
    await expect(copyText("a\nb", "<p>a</p><p>b</p>")).resolves.toBe(true);
    expect(await read(written[0], "text/plain")).toBe("a\nb");
    expect(await read(written[0], "text/html")).toBe("<p>a</p><p>b</p>");
    expect(writeText).not.toHaveBeenCalled();
    write.mockRejectedValueOnce(new Error("denied"));
    await expect(copyText("c", "<p>c</p>")).resolves.toBe(true);
    expect(writeText).toHaveBeenLastCalledWith("c");
    clipboard({ writeText });
    await expect(copyText("d", "<p>d</p>")).resolves.toBe(true);
    expect(writeText).toHaveBeenLastCalledWith("d");
  });

  it("starts a fresh copy at once with both types read from the one pending text", async () => {
    clipboard({ write });
    let land: (text: string) => void = () => undefined;
    const done = startFreshCopy(new Promise<string>((resolve) => (land = resolve)));
    expect(write).toHaveBeenCalledTimes(1); // before the text arrived
    land("x\n\ny");
    await expect(done).resolves.toBe(true);
    expect(await read(written[0], "text/plain")).toBe("x\n\ny");
    expect(await read(written[0], "text/html")).toBe("<p>x</p><p><br></p><p>y</p>");
  });
});

describe("the bold first line", () => {
  it("maps A-Z, a-z and 0-9 on line 1 to Mathematical Sans-Serif Bold and back", () => {
    expect(boldFirstLine("AZaz09")).toBe("\u{1D5D4}\u{1D5ED}\u{1D5EE}\u{1D607}\u{1D7EC}\u{1D7F5}");
    expect(unboldFirstLine(boldFirstLine("Hello, World 2026!"))).toBe("Hello, World 2026!");
    const text = "Line one\n\nLine two https://youtu.be/aaaaaaaaaaa";
    expect(boldFirstLine(text).split("\n").slice(1).join("\n")).toBe("\nLine two https://youtu.be/aaaaaaaaaaa");
    expect(boldFirstLine("é ü stay")).toContain("é ü ");
    // A link on line 1 is never touched (a bold-lettered link would not open).
    expect(boldFirstLine("Tool: https://a.test/x")).toBe(`${boldFirstLine("Tool:")} https://a.test/x`);
    expect(unboldFirstLine("\u{1D5D4}\nkeep \u{1D5EE}")).toBe("A\nkeep \u{1D5EE}");
  });

  it("knows when line 1 is bold", () => {
    expect(isFirstLineBold(boldFirstLine("Hello there\nrest"))).toBe(true);
    expect(isFirstLineBold("Hello there")).toBe(false);
    expect(isFirstLineBold(`${boldFirstLine("Hi")} there`)).toBe(false); // plain letters mixed in
    expect(isFirstLineBold("")).toBe(false);
    expect(isFirstLineBold("123 !!!")).toBe(false);
    expect(isFirstLineBold(boldFirstLine("Tool: https://a.test/x"))).toBe(true);
  });
});

describe("the editor", () => {
  it("starts a LinkedIn post with line 1 bold, counts code points, and the chip rewrites line 1", async () => {
    media(false);
    await openEditor(target());
    const area = q(".sv-ed-text") as HTMLTextAreaElement;
    const plain = `New Short on the Analytic Endeavors channel: My Short.\n\n${SHORT}`;
    expect(area.value).toBe(boldFirstLine(plain));
    const chip = () => q(".sv-bold") as HTMLButtonElement;
    expect(chip().getAttribute("aria-pressed")).toBe("true");
    expect(q(".sv-ed-count")?.textContent).toBe(`${countChars(area.value)} of ${LIMIT.toLocaleString("en-US")}.`);
    expect(countChars(area.value)).toBeLessThan(area.value.length); // astral letters count once
    chip().click();
    expect(area.value).toBe(plain);
    expect(chip().getAttribute("aria-pressed")).toBe("false");
    chip().click();
    expect(area.value).toBe(boldFirstLine(plain));
    expect(chip().getAttribute("aria-pressed")).toBe("true");
  });

  it("leaves a saved draft as it is and offers the chip off", async () => {
    media(false);
    await openEditor(target({ has_draft: true }), "A saved draft\n\nbody");
    expect((q(".sv-ed-text") as HTMLTextAreaElement).value).toBe("A saved draft\n\nbody");
    expect(q(".sv-bold")?.getAttribute("aria-pressed")).toBe("false");
  });

  it("keeps a Community post plain and hides the chip", async () => {
    media(false);
    await openEditor(target({ platform: "yt_community", kind: "video", visual: undefined }));
    expect((q(".sv-ed-text") as HTMLTextAreaElement).value).toBe(`New video: My Short\n\n${SHORT}`);
    expect(q(".sv-bold")).toBeNull();
  });
});

describe("Share to LinkedIn", () => {
  it("has the share sheet as its step on a touch device and the copy and open steps on a desktop", async () => {
    media(true);
    await openEditor(target());
    expect(k("step-share")).not.toBeNull();
    expect(q('[data-step="share"] small')?.textContent).toBe("The text and the picture go along");
    closeSocialView();
    media(false, false);
    await openEditor(target());
    expect(k("step-open")).not.toBeNull();
    expect(k("step-share")).toBeNull();
  });

  it("asks once whether there is a share sheet, when the view opens, and shares nothing", async () => {
    media(true);
    const { share } = await openEditor(target());
    const probes = share.mock.calls.filter((c) => c[0].probe);
    expect(probes).toHaveLength(1);
    expect(shares(share)).toHaveLength(0);
  });

  it("copies, remembers the tap, then shares the text with the picture as a File, all before any await", async () => {
    media(true);
    const { share, openExternal } = await openEditor(target());
    const calls: string[] = [];
    document.execCommand = vi.fn(() => {
      calls.push("copy");
      return true;
    });
    share.mockImplementation(async () => {
      calls.push("share");
      return { shared: true };
    });
    k("step-share").click();
    expect(calls).toEqual(["copy", "share"]); // synchronous: nothing awaited since the tap
    await flush();
    const options = shares(share)[0];
    expect(options.text).toBe(boldFirstLine(`New Short on the Analytic Endeavors channel: My Short.\n\n${SHORT}`));
    expect(options.files).toHaveLength(1);
    expect(options.files?.[0]).toBeInstanceOf(File);
    expect(options.files?.[0].name).toBe("my-short.jpg");
    expect(options.files?.[0].type).toBe("image/jpeg");
    expect(openExternal).not.toHaveBeenCalled();
    Reflect.deleteProperty(document, "execCommand");
  });

  it("asks 'Did you post it?' at once when the share sheet finishes", async () => {
    media(true);
    await openEditor(target());
    expect(q(".sv-banner")).toBeNull();
    k("step-share").click();
    await flush();
    await flush();
    expect(q(".sv-banner")?.textContent).toContain("Back from LinkedIn. Did you post it?");
    vi.setSystemTime(NOW + 60_000);
    expect(noteReturn(NOW + 60_000)).toBe(false); // not asked a second time
  });

  it("opens the composer link from the tap when the probe said there is no share sheet", async () => {
    media(true);
    const slot = target();
    const s = stub(slot);
    s.share.mockImplementation(async (o) => (o.probe ? { available: false } : { shared: true }));
    openSocialView(s.context, view([slot]), null, vi.fn(async () => undefined)); // the probe runs here
    await flush();
    (q(`[data-slot="${slot.id}"]`) as HTMLElement).click();
    await flush();
    await flush();
    k("write").click();
    expect(k("step-open")).not.toBeNull(); // the label follows the probe
    k("step-open").click();
    await flush();
    expect(shares(s.share)).toHaveLength(0);
    expect(s.openExternal.mock.calls[0][0]).toContain("https://www.linkedin.com/feed/?shareActive=true&text=");
  });

  it("does not open a link late when a share fails with ShareUnavailable: it says to paste", async () => {
    media(true);
    const { share, openExternal } = await openEditor(target());
    document.execCommand = vi.fn(() => true);
    share.mockRejectedValueOnce(Object.assign(new Error("none"), { code: "ShareUnavailable" }));
    k("step-share").click();
    await flush();
    await flush();
    expect(openExternal).not.toHaveBeenCalled();
    expect(q(".sv-ed-status")?.textContent).toContain("Draft copied");
    expect(q(".sv-ed-status")?.textContent).toContain("linkedin.com/feed");
    expect(q(".sv-banner")).toBeNull();
    Reflect.deleteProperty(document, "execCommand");
    vi.setSystemTime(NOW + 60_000);
    expect(noteReturn(NOW + 60_000)).toBe(false); // the tap was forgotten
  });

  it.each(["Timeout", "RequestTimeout"])("treats %s as an unknown outcome: asks 'Did you post it?' and shows no error", async (code) => {
    media(true);
    const { share } = await openEditor(target());
    share.mockRejectedValueOnce(Object.assign(new Error("timed out"), { code }));
    k("step-share").click();
    await flush();
    await flush();
    expect(q(".sv-banner")?.textContent).toContain("Did you post it?");
    expect(q(".sv-ed-status")?.textContent).toBe("");
  });

  it("forgets the tap and shows nothing when the share sheet is cancelled", async () => {
    media(true);
    const { share, openExternal } = await openEditor(target());
    share.mockRejectedValueOnce(Object.assign(new Error("closed"), { code: "ShareCancelled" }));
    k("step-share").click();
    await flush();
    await flush();
    expect(q(".sv-ed-status")?.textContent).toBe("");
    expect(q(".sv-banner")).toBeNull();
    expect(openExternal).not.toHaveBeenCalled();
    vi.setSystemTime(NOW + 60_000);
    expect(noteReturn(NOW + 60_000)).toBe(false);
  });

  it("says what failed and where to paste when the share sheet fails", async () => {
    media(true);
    const { share } = await openEditor(target());
    share.mockRejectedValueOnce(Object.assign(new Error("boom"), { code: "ShareFailed" }));
    k("step-share").click();
    await flush();
    await flush();
    expect(q(".sv-ed-status")?.textContent).toContain("Could not open the share sheet");
    expect(q(".sv-ed-status")?.textContent).toContain("linkedin.com/feed");
    expect(q(".sv-banner")).toBeNull();
  });

  it("tells the user when the share sheet took the text only", async () => {
    media(true);
    const { share } = await openEditor(target());
    share.mockResolvedValueOnce({ shared: true, files_dropped: true });
    k("step-share").click();
    await flush();
    await flush();
    expect(q(".sv-ed-status")?.textContent).toContain("could not take the image");
  });

  it("keeps the desktop path: Post on LinkedIn copies and opens the web composer", async () => {
    media(false, false);
    const { share, openExternal } = await openEditor(target());
    k("step-open").click();
    await flush();
    expect(shares(share)).toHaveLength(0);
    expect(openExternal.mock.calls[0][0]).toContain("https://www.linkedin.com/feed/?shareActive=true&text=");
  });

  it("keeps a Community post on copy plus the Posts tab, even on a touch device", async () => {
    media(true);
    const { share, openExternal } = await openEditor(target({ platform: "yt_community", kind: "video", visual: undefined }));
    expect(k("step-share")).toBeNull();
    k("step-open").click();
    await flush();
    expect(shares(share)).toHaveLength(0);
    expect(openExternal.mock.calls[0][0]).toContain("/posts");
  });
});

describe("waiting for the picture", () => {
  /** An editor whose picture answers only when the test says so (`release`), or fails. */
  async function slowPicture(fail = false) {
    media(true);
    const slot = target();
    const s = stub(slot);
    let release: () => void = () => undefined;
    s.request.mockImplementation(async (call: { path: string }) => {
      if (call.path.startsWith("/v1/ae/social/visual/")) {
        await new Promise<void>((resolve) => (release = resolve));
        return fail
          ? { ok: false, status: 502, body: { error: { message: "no" } } }
          : { ok: true, status: 200, body: { type: "image/jpeg", size: 9, parts: 1, part: 0, data: JPEG_B64 } };
      }
      return { ok: true, status: 200, body: call.path === "/v1/ae/social/slot" ? { ...slot, draft: null } : view([slot]) };
    });
    openSocialView(s.context, view([slot]), null, vi.fn(async () => undefined), slot.id);
    await flush();
    await flush();
    k("write").click();
    return { ...s, release: () => release() };
  }
  const post = () => k("step-share");
  const note = () => q('[data-step="share"] small')?.textContent;

  it("reads Loading image... and is disabled while the picture loads, then shares with it", async () => {
    const s = await slowPicture();
    expect(note()).toBe("Loading the picture...");
    expect(post().disabled).toBe(true);
    s.release();
    await flush();
    await flush();
    expect(post().textContent).toBe("Share");
    expect(post().disabled).toBe(false);
    post().click();
    await flush();
    expect(shares(s.share)[0].files).toHaveLength(1);
  });

  it("enables the button after 8 seconds with a note that the text goes alone", async () => {
    const s = await slowPicture();
    expect(post().disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(IMAGE_WAIT_MS - 1);
    expect(post().disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(2);
    expect(post().disabled).toBe(false);
    expect(post().textContent).toBe("Share");
    expect(note()).toBe("The picture is not ready: only the text goes along");
    post().click();
    await flush();
    expect(shares(s.share)[0].files).toBeUndefined();
  });

  it("enables the button at once, with the note, when the picture fails", async () => {
    const s = await slowPicture(true);
    s.release();
    await flush();
    await flush();
    expect(post().disabled).toBe(false);
    expect(note()).toBe("The picture could not load: the text only");
    expect(q(".st-post-nopic")?.textContent).toContain("The picture could not load.");
  });
});

describe("the picture's identity", () => {
  it("loads again when a tool's image link changes, so the old picture is never shared", async () => {
    media(true);
    const tool = (image: string) =>
      target({ id: "li-tool-2026w46", kind: "tool", anchor: "diagram", tool: "D", title: null, url: "https://x.test/d", visual: { kind: "tool", key: image } });
    const first = await openEditor(tool("https://tools.example.com/a.jpg"));
    const fetches = (r: typeof first.request) => r.mock.calls.filter(([c]) => c.path.startsWith("/v1/ae/social/visual/")).length;
    expect(fetches(first.request)).toBe(1);
    closeSocialView();
    const same = await openEditor(tool("https://tools.example.com/a.jpg"));
    expect(fetches(same.request)).toBe(0); // cached for the same identity
    closeSocialView();
    const changed = await openEditor(tool("https://tools.example.com/b.jpg"));
    expect(fetches(changed.request)).toBe(1); // a new image link is fetched again
  });
});

describe("bold line 1 and the meta line", () => {
  it("skips #hashtags and @mentions as it skips links", () => {
    expect(boldFirstLine("Hello #PowerBI and @Reid at https://a.test/x now")).toBe(
      `${boldFirstLine("Hello")} #PowerBI ${boldFirstLine("and")} @Reid ${boldFirstLine("at")} https://a.test/x ${boldFirstLine("now")}`,
    );
    expect(boldFirstLine("a#b")).toBe(boldFirstLine("a#b")); // a # inside a word is not a hashtag
    expect(unboldFirstLine(boldFirstLine("Go #Fabric"))).toBe("Go #Fabric");
    expect(isFirstLineBold(boldFirstLine("Go #Fabric @me"))).toBe(true);
  });
});

describe("Share with Motion on (2026-12-01)", () => {
  it("hands the share sheet the untouched GIF, and the still once Motion is off", async () => {
    resetVisuals();
    const slot = {
      id: "li-tool-2026w47",
      platform: "linkedin",
      title: "My title",
      visual: { kind: "made", key: "c1:1111111111111111" },
      visuals: [{ id: "c1", kind: "diagram", label: "Steps", key: "1111111111111111", motion: true }],
      visual_choice: "c1",
    } as unknown as SocialSlot;
    const shared: File[] = [];
    const context = {
      server: {
        request: vi.fn(async (call: { path: string }) => {
          const motion = call.path.includes("motion=1");
          const data = motion ? "GIF89a;" : "JPEG";
          return {
            ok: true,
            status: 200,
            body: { type: motion ? "image/gif" : "image/jpeg", size: data.length, parts: 1, part: 0, data: btoa(data) },
          };
        }),
      },
      navigation: {
        share: vi.fn(async (options: { files?: File[] }) => {
          shared.push(...(options.files ?? []));
          return { shared: true };
        }),
      },
    } as unknown as ExtensionContext;
    await loadVisual(context, slot);
    setMotion(slot, true);
    await loadMotion(context, slot);
    await shareToLinkedin({ context, slot, text: "hello" });
    setMotion(slot, false);
    await shareToLinkedin({ context, slot, text: "hello" });
    expect(shared.map((f) => [f.name, f.type, f.size])).toEqual([
      ["my-title.gif", "image/gif", 7],
      ["my-title.jpg", "image/jpeg", 4],
    ]);
  });
});

describe("a share without a picture", () => {
  it("a collaborator Short shares its text alone, at once, though it has a thumbnail", async () => {
    media(true);
    const collab_steps = { page: "Example Page", word: "example", video: { url: "https://example.com/short.mp4", name: "short.mp4" }, first_comment: null, draft_has_link: false };
    const { share } = await openEditor(target({ visual_label: "video_file", collab_steps } as never), "Body of the post");
    expect(k("step-share").disabled).toBe(false);
    k("step-share").click();
    await flush();
    expect([shares(share).length, shares(share)[0].text, shares(share)[0].files]).toEqual([1, "Body of the post", undefined]);
  });

  it("a post whose sheet would carry no text is copied and opened instead, and nothing empties the clipboard", async () => {
    media(true);
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const { share, openExternal } = await openEditor(target({ kind: "expert", visual: undefined } as never));
    k("step-open").click();
    await flush();
    Reflect.deleteProperty(navigator, "clipboard");
    expect([k("step-share"), shares(share).length, openExternal.mock.calls.length, writeText.mock.calls.length]).toEqual([null, 0, 1, 0]);
  });
});
