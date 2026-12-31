// The picture picker on a tool or expert post: tiles in rank order, a pick saves at once and the
// share sheet takes it, None shares the text only, a refused pick goes back (2026-11-15).

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetSavers } from "../src/social/postSave";
import type { SocialMadeVisual, SocialSlot, SocialView } from "../src/api";
import { CLOSING_LINE } from "../src/socialCollab";
import { IMAGE_WAIT_MS } from "../src/social/postText";
import { HINT_MOTION, HINT_MOTION_ON, MOTION_BROKEN, MOTION_FAILED, MOTION_REFRESHED, SETTLE_MS, pickLabel } from "../src/socialPicker";
import { resetPosted } from "../src/socialPosted";
import { resetShareProbe } from "../src/socialShare";
import { closeSocialView, openSocialView } from "../src/socialView";
import { resetVisuals } from "../src/socialVisual";
import { resetTiles } from "../src/tiles";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

const NOW = Date.parse("2026-11-11T20:00:00Z");
const HOUR = 3_600_000;

const MADE: SocialMadeVisual[] = [
  { id: "c1", kind: "screenshot", label: "A real skin", key: "1111111111111111" },
  { id: "c2", kind: "picture", label: "Re-skin and contrast", key: "2222222222222222" },
  { id: "c3", kind: "diagram", label: "Contrast while you build", key: "3333333333333333" },
  { id: "c4", kind: "diagram", label: "13 skins and tools", key: "4444444444444444" },
  { id: "c5", kind: "picture", label: "Swatches", key: "5555555555555555" },
];

const toolSlot = (fields: Partial<SocialSlot> = {}): SocialSlot => ({
  id: "li-tool-2026w47",
  kind: "tool",
  platform: "linkedin",
  channel: null,
  anchor: "skins",
  due: new Date(NOW + 2 * HOUR).toISOString(),
  skippable: false,
  state: "planned",
  rescheduled: false,
  orphan: false,
  draft_error: null,
  title: null,
  tool: "Skins tool",
  url: "https://tools.example.com/skins",
  has_draft: true,
  draft_preview: "Skins tool is coming soon.",
  topic: null,
  draft_by: "auto",
  posted: null,
  visual: { kind: "made", key: "c1:1111111111111111" },
  visuals: MADE,
  visual_choice: "c1",
  visual_choice_by: "auto",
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
    channel_ids: {},
    channel_names: {},
  }) as unknown as SocialView;

function media(touch: boolean) {
  window.matchMedia = ((query: string) => ({
    matches: query.includes("pointer: coarse") ? touch : true,
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  })) as never;
}

function stub(slot: SocialSlot, refuse = false) {
  const request = vi.fn(async (call: { path: string; body?: unknown }) => {
    let body: unknown = view([slot]);
    if (call.path === "/v1/ae/social/slot") {
      body = { ...structuredClone(slot), draft: { text: "Skins tool is coming soon.", topic: null, by: "auto", edited: false } };
    } else if (call.path.startsWith("/v1/ae/social/visual/")) {
      body = { type: "image/jpeg", size: 9, parts: 1, part: 0, data: btoa(`JPEG ${call.path}`) };
    } else if (call.path === "/v1/ae/social/visual-choice" && refuse) {
      return { ok: false, status: 409, body: { error: { code: "conflict", message: "closed" } } };
    } else if (call.path === "/v1/ae/social/visual-choice") {
      body = { ok: true };
    }
    return { ok: true, status: 200, body };
  });
  const share = vi.fn(async (options: { probe?: true }) => (options.probe ? { available: true } : { shared: true }));
  const context = {
    view: "fabric",
    server: { request },
    navigation: { openExternal: vi.fn(async () => undefined), share },
    storage: { user: { get: vi.fn(async () => undefined), set: vi.fn(async () => undefined) } },
  } as unknown as ExtensionContext;
  return { context, request, share };
}

const flush = async () => {
  for (let i = 0; i < 4; i += 1) await vi.advanceTimersByTimeAsync(0);
};
/** Past the settle delay, then let the save and the loads finish. */
const settle = async () => {
  await vi.advanceTimersByTimeAsync(SETTLE_MS);
  await flush();
};
const choices = (request: { mock: { calls: Array<[{ path: string; body?: unknown }]> } }) =>
  request.mock.calls.filter((c) => c[0].path === "/v1/ae/social/visual-choice").map((c) => c[0].body);
const q = (sel: string) => document.querySelector<HTMLElement>(sel);
const all = (sel: string) => [...document.querySelectorAll<HTMLElement>(sel)];
const paths = (request: { mock: { calls: Array<[{ path: string }]> } }) => request.mock.calls.map((c) => c[0].path);

async function open(slot: SocialSlot, refuse = false) {
  const s = stub(slot, refuse);
  openSocialView(s.context, view([slot]), null, vi.fn(async () => undefined), slot.id);
  await flush();
  return s;
}

beforeEach(() => {
  resetSavers();
  resetTiles();
  resetPosted();
  resetVisuals();
  resetShareProbe();
  let n = 0;
  URL.createObjectURL = vi.fn(() => `blob:picture-${(n += 1)}`);
  document.body.replaceChildren();
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(NOW);
  media(false);
});

afterEach(() => {
  closeSocialView();
  vi.useRealTimers();
  delete (window as { matchMedia?: unknown }).matchMedia;
});

describe("pickLabel", () => {
  it("names the rank, the kind, the label and who picked", () => {
    expect(pickLabel(toolSlot())).toBe("1 of 5 · Screenshot: A real skin · the drafter's pick");
    expect(pickLabel(toolSlot({ visual_choice: "c3", visual_choice_by: "reid" }))).toBe(
      "3 of 5 · Diagram: Contrast while you build · your pick",
    );
    expect(pickLabel(toolSlot({ visual_choice: "none" }))).toBe("No picture: this post shares the text only.");
  });
});

describe("the picker", () => {
  it("shows every candidate in rank order, the first checked, as one radio group", async () => {
    const { request } = await open(toolSlot());
    const group = q(".sv-pick-strip");
    expect(group?.getAttribute("role")).toBe("radiogroup");
    const tiles = all(".sv-pick-tile");
    expect(tiles.map((t) => t.getAttribute("aria-label"))).toEqual([
      "1 of 5: Screenshot, A real skin",
      "2 of 5: Picture, Re-skin and contrast",
      "3 of 5: Diagram, Contrast while you build",
      "4 of 5: Diagram, 13 skins and tools",
      "5 of 5: Picture, Swatches",
    ]);
    expect(tiles.map((t) => [t.querySelector("b")?.textContent, t.querySelector(".st-pic-state")?.textContent]).slice(0, 2)).toEqual([
      ["A real skin", "In the post"],
      ["Re-skin and contrast", "Use this one"],
    ]);
    expect(q(".st-pic-bar b")?.textContent).toBe("5 pictures to pick from");
    expect(tiles.map((t) => t.getAttribute("aria-checked"))).toEqual(["true", "false", "false", "false", "false"]);
    expect(tiles.map((t) => t.tabIndex)).toEqual([0, -1, -1, -1, -1]);
    expect(q(".sv-pick-label")?.textContent).toBe("1 of 5 · Screenshot: A real skin · the drafter's pick");
    // The chosen picture is asked for by its id, the tiles as previews.
    expect(paths(request)).toContain("/v1/ae/social/visual/li-tool-2026w47/0?c=c1");
    expect(paths(request)).toContain("/v1/ae/social/visual/li-tool-2026w47/0?c=c4&preview=true");
    expect(q(".sv-pick-img")?.tagName).toBe("IMG");
    expect(q(".sv-ed-vis")).toBeNull(); // the old single-picture row is not drawn
  });

  it("a choice whose picture did not load says so, and Retry fills the row again", async () => {
    const s = stub(toolSlot());
    const answer = s.request.getMockImplementation()!;
    s.request.mockImplementation(async (call) => (call.path.includes("/social/visual/") ? { ok: false, status: 502, body: {} } : answer(call)) as never);
    openSocialView(s.context, view([toolSlot()]), null, vi.fn(async () => undefined), "li-tool-2026w47");
    await flush();
    expect(all(".st-pic-frame").map((f) => f.textContent)).toEqual(Array(5).fill("Could not load"));
    s.request.mockImplementation(answer);
    q('[data-k="retry-picture"]')?.click();
    await flush();
    expect(all(".st-pic-frame img")).toHaveLength(5);
    expect(q(".st-pic-lost")).toBeNull();
  });

  it("a tap picks, saves at once and loads that picture", async () => {
    const { request } = await open(toolSlot());
    all(".sv-pick-tile")[2].click();
    await settle();
    const choice = request.mock.calls.find((c) => c[0].path === "/v1/ae/social/visual-choice");
    expect(choice?.[0].body).toEqual({ id: "li-tool-2026w47", choice: "c3", sha: "3333333333333333" }); // the picture tapped, not only its place
    expect(all(".sv-pick-tile")[2].getAttribute("aria-checked")).toBe("true");
    expect(q(".sv-pick-label")?.textContent).toBe("3 of 5 · Diagram: Contrast while you build · your pick");
    expect(paths(request)).toContain("/v1/ae/social/visual/li-tool-2026w47/0?c=c3");
  });

  it("arrow keys move the pick like a radio group", async () => {
    const { request } = await open(toolSlot());
    const first = all(".sv-pick-tile")[0];
    first.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
    await settle();
    // Left from the first wraps to the last picture, never to None.
    expect(all(".sv-pick-tile")[4].getAttribute("aria-checked")).toBe("true");
    expect(document.activeElement).toBe(all(".sv-pick-tile")[4]);
    const sent = request.mock.calls.filter((c) => c[0].path === "/v1/ae/social/visual-choice").map((c) => c[0].body);
    expect(sent).toEqual([{ id: "li-tool-2026w47", choice: "c5", sha: "5555555555555555" }]);
  });

  it("Share takes the picture just picked", async () => {
    media(true);
    const { share } = await open(toolSlot());
    all(".sv-pick-tile")[1].click();
    await settle();
    const shareButton = q('[data-k="step-share"]') as HTMLButtonElement | null;
    expect(shareButton?.disabled).toBe(false);
    shareButton?.click();
    await flush();
    const sent = share.mock.calls.map((c) => c[0] as { probe?: true; files?: File[] }).filter((o) => !o.probe);
    expect(sent).toHaveLength(1);
    expect(await sent[0].files?.[0].text()).toBe("JPEG /v1/ae/social/visual/li-tool-2026w47/0?c=c2");
  });

  it("None shares the text only and says so", async () => {
    media(true);
    const { request } = await open(toolSlot());
    expect(q('[data-k="pick-none"]')).toBeNull(); // it stands under Picture
    q('[data-k="picture"]')!.click();
    q('[data-k="pick-none"]')!.click();
    await settle();
    expect(choices(request)).toEqual([{ id: "li-tool-2026w47", choice: "none" }]);
    expect(q('[data-k="pick-none"]')?.getAttribute("aria-pressed")).toBe("true");
    expect(all(".st-pic-state").map((s) => s.textContent)).toEqual(Array(5).fill("Use this one"));
    expect(q(".sv-pick-img")?.textContent).toBe("No picture");
    expect(q(".sv-pick-label")?.textContent).toBe("No picture: this post shares the text only.");
    expect(q('[data-step="share"] small')?.textContent).toBe("The text goes along");
  });

  it("a refused pick goes back and says why", async () => {
    await open(toolSlot(), true);
    all(".sv-pick-tile")[1].click();
    await settle();
    expect(all(".sv-pick-tile")[0].getAttribute("aria-checked")).toBe("true");
    expect(q(".sv-pick-label")?.textContent).toBe("1 of 5 · Screenshot: A real skin · the drafter's pick");
    expect(q(".sv-ed-status")?.textContent).toContain("Could not save the picture pick");
  });

  it("quick picks send one save, for the last one, and Share waits until they settle", async () => {
    media(true);
    const { request } = await open(toolSlot());
    all(".sv-pick-tile")[1].click();
    all(".sv-pick-tile")[2].click();
    all(".sv-pick-tile")[3].click();
    await flush();
    const share = () => q('[data-k="step-share"]') as HTMLButtonElement;
    expect(q('[data-step="share"] small')?.textContent).toBe("Loading the picture...");
    expect(share().disabled).toBe(true);
    expect(choices(request)).toEqual([]);
    expect(paths(request)).not.toContain("/v1/ae/social/visual/li-tool-2026w47/0?c=c2");
    await settle();
    expect(choices(request)).toEqual([{ id: "li-tool-2026w47", choice: "c4", sha: "4444444444444444" }]);
    expect(share().disabled).toBe(false);
  });

  it("a saved pick reads the card again so its other views share it", async () => {
    const s = stub(toolSlot());
    const changed = vi.fn(async () => undefined);
    openSocialView(s.context, view([toolSlot()]), null, changed, "li-tool-2026w47");
    await flush();
    expect(changed).not.toHaveBeenCalled();
    all(".sv-pick-tile")[1].click();
    await settle();
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it("the comment step and the closing line follow the pick, and Add to post saves once and goes off", async () => {
    const link = "https://analyticendeavors.com/diagram-tool?d=0123456789abcdef";
    const visuals = MADE.map((m) => (m.id === "c3" ? { ...m, diagram_url: link } : m));
    const { request } = await open(toolSlot({ visuals }));
    const k = (key: string) => q(`[data-k="${key}"]`) as HTMLButtonElement;
    expect([k("step-comment"), k("closing")]).toEqual([null, null]);
    all(".sv-pick-tile")[2].click();
    expect(q('[data-step="comment"] small')?.textContent).toBe("The diagram's link");
    all(".sv-pick-tile")[1].click();
    expect([k("step-comment"), k("closing")]).toEqual([null, null]);
    all(".sv-pick-tile")[2].click();
    await settle();
    k("closing").click();
    await flush();
    const saves = request.mock.calls.filter((c) => c[0].path === "/v1/ae/social/draft");
    expect(saves.map((c) => (c[0].body as { text: string }).text)).toEqual([`Skins tool is coming soon.\n\n${CLOSING_LINE}`]);
    expect((q(".sv-ed-text") as HTMLTextAreaElement).value).toBe(`Skins tool is coming soon.\n\n${CLOSING_LINE}`);
    expect(k("closing").disabled).toBe(true);
  });

  it("a post picked as none opens with nothing checked and no picture", async () => {
    const { visual: _drop, ...rest } = toolSlot();
    await open({ ...rest, visual_choice: "none", visual_choice_by: "reid", visual_note: "No picture: you picked none." });
    expect(all('.sv-pick-tile[aria-checked="true"]')).toEqual([]);
    expect(all(".sv-pick-tile").map((t) => t.tabIndex)).toEqual([0, -1, -1, -1, -1]);
    expect(q(".sv-pick-img")?.textContent).toBe("No picture");
  });
});

describe("Still or Motion", () => {
  const moving = (fields: Partial<SocialSlot> = {}): SocialSlot => toolSlot({ ...fields, visuals: MADE.map((m) => (m.id === "c1" ? { ...m, motion: true } : m)) });
  const MOTION_PATH = "/v1/ae/social/visual/li-tool-2026w47/0?c=c1&motion=1&sha=1111111111111111";
  const modes = () => all(".sv-pick-mode") as HTMLButtonElement[];
  const pressed = () => modes().map((b) => b.getAttribute("aria-pressed"));

  it("shows no switch for a candidate without motion", async () => {
    await open(toolSlot());
    expect(q(".sv-pick-motion")?.hidden).toBe(true);
  });

  it("is two buttons in a named group with helper text, and loads nothing until asked", async () => {
    const { request } = await open(moving());
    const group = q(".sv-pick-modes");
    expect(group?.getAttribute("role")).toBe("group");
    expect(group?.getAttribute("aria-label")).toBe("Still picture or motion");
    expect(modes().map((b) => [b.tagName, b.type, b.textContent])).toEqual([
      ["BUTTON", "button", "Still"],
      ["BUTTON", "button", "Motion"],
    ]);
    expect(pressed()).toEqual(["true", "false"]);
    expect(q(".sv-pick-motion-hint")?.textContent).toBe(HINT_MOTION);
    expect(q(".sv-pick-get")?.hidden).toBe(true);
    expect(paths(request)).not.toContain(MOTION_PATH);
  });

  it("plays the GIF in an img, offers the file, and revokes its URL on Still and on close", async () => {
    const revoke = vi.fn();
    URL.revokeObjectURL = revoke;
    const { request } = await open(moving());
    modes()[1].click();
    expect(q(".sv-pick-img")?.textContent).toContain("Loading motion");
    await flush();
    expect(paths(request)).toContain(MOTION_PATH);
    const img = q("img.sv-pick-img.is-motion");
    expect(img).not.toBeNull();
    expect(pressed()).toEqual(["false", "true"]);
    expect(q(".sv-pick-get")?.hidden).toBe(false);
    expect(q(".sv-pick-motion-hint")?.textContent).toContain(HINT_MOTION_ON);
    const first = img?.getAttribute("src");
    modes()[0].click();
    await flush();
    expect(revoke).toHaveBeenCalledWith(first);
    expect(q("img.sv-pick-img.is-motion")).toBeNull();
    modes()[1].click();
    await flush();
    const second = q("img.sv-pick-img.is-motion")?.getAttribute("src");
    closeSocialView();
    expect(revoke).toHaveBeenCalledWith(second);
  });

  it("goes back to Still and says so when the GIF cannot load", async () => {
    const s = stub(moving());
    const real = s.request.getMockImplementation()!;
    s.request.mockImplementation(async (call) =>
      call.path === MOTION_PATH ? { ok: false, status: 404, body: { error: { code: "not_found", message: "gone" } } } : real(call),
    );
    openSocialView(s.context, view([moving()]), null, vi.fn(async () => undefined), "li-tool-2026w47");
    await flush();
    modes()[1].click();
    await flush();
    expect(pressed()).toEqual(["true", "false"]);
    expect(q(".sv-pick-motion-note")?.textContent).toBe(MOTION_FAILED);
  });

  /** A stub whose GIF answers only when `release` is called. */
  function held(fields: Partial<SocialSlot> = {}) {
    const s = stub(moving(fields));
    const real = s.request.getMockImplementation()!;
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => (release = resolve));
    s.request.mockImplementation(async (call) => {
      if (call.path === MOTION_PATH) await gate;
      return real(call);
    });
    return { ...s, release: () => release() };
  }
  const start = async (s: ReturnType<typeof held>) => {
    openSocialView(s.context, view([moving()]), null, vi.fn(async () => undefined), "li-tool-2026w47");
    await flush();
  };
  const share = () => q('[data-k="step-share"]') as HTMLButtonElement;
  const motionCalls = (s: ReturnType<typeof held>) => paths(s.request).filter((p) => p === MOTION_PATH).length;

  it("holds Share while the GIF loads, past an earlier wait's timer", async () => {
    media(true);
    const s = held();
    await start(s);
    modes()[1].click();
    await vi.advanceTimersByTimeAsync(IMAGE_WAIT_MS + 1);
    expect(share().disabled).toBe(true);
    s.release();
    await flush();
    expect(share().disabled).toBe(false);
  });

  it("leaves Share settled when the editor is redrawn mid-download", async () => {
    media(true);
    const s = held({ dbx: { live: true, state: "none", link: "https://example.com/v" } });
    await start(s);
    modes()[1].click();
    expect(share().disabled).toBe(true);
    q(".dbx-btn")!.click(); // an action: the post is read and drawn again
    await flush();
    const settled = () => [share().textContent, share().disabled, pressed()];
    expect(settled()).toEqual(["Share", false, ["true", "false"]]);
    expect(q(".sv-pick-motion-note")?.textContent).toBe(MOTION_REFRESHED);
    s.release();
    await flush();
    expect(settled()).toEqual(["Share", false, ["true", "false"]]);
  });

  it("shares one download between quick taps", async () => {
    const s = held();
    await start(s);
    for (const i of [1, 0, 1]) modes()[i].click();
    await flush();
    expect(motionCalls(s)).toBe(1);
    s.release();
    await flush();
    expect(q("img.sv-pick-img.is-motion")).not.toBeNull();
    // Back on Still the GIF is let go, so Motion reads it again.
    modes()[0].click();
    modes()[1].click();
    await flush();
    expect(motionCalls(s)).toBe(2);
  });

  it("goes back to Still when the img cannot show the GIF", async () => {
    media(true);
    await open(moving());
    modes()[1].click();
    await flush();
    q("img.sv-pick-img.is-motion")!.dispatchEvent(new Event("error"));
    await flush();
    expect(pressed()).toEqual(["true", "false"]);
    expect(q(".sv-pick-motion-note")?.textContent).toBe(MOTION_BROKEN);
    expect(share().disabled).toBe(false);
  });
});

describe("the picture's hint", () => {
  it("copies in the step and downloads from the Picture panel without a share sheet, on a phone too", async () => {
    window.matchMedia = ((query: string) => ({ matches: !query.includes("pointer: coarse"), media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as never;
    await open(toolSlot());
    expect(q(".sv-pick-hint")).toBeNull();
    expect((q('[data-k="step-picture"]') as HTMLButtonElement).disabled).toBe(false);
    q('[data-k="picture"]')!.click();
    expect((q('[data-k="save-picture"]') as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("the focus", () => {
  it("stays on the choice when the post is drawn again", async () => {
    await open(toolSlot({ dbx: { live: true, state: "none", link: "https://example.com/v" } }));
    const tile = all(".sv-pick-tile")[2] as HTMLButtonElement;
    tile.focus();
    tile.click();
    await settle();
    const now = all(".sv-pick-tile")[2];
    expect(document.activeElement).toBe(now);
    q(".dbx-btn")!.click(); // an action: the post is read and drawn again
    await settle();
    expect(all(".sv-pick-tile")[2]).not.toBe(now);
    expect(document.activeElement).toBe(all(".sv-pick-tile")[2]);
  });
});
