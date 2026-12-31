// The Social card on a phone (2026-11-06, part 3): the layout switch, the filter menu, the Week
// agenda and the Month dots, starter text, the Post button, a copy that starts inside the tap,
// and "Did you post it?".

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AUTOSAVE_MS, resetSavers } from "../src/social/postSave";
import { isBusy } from "../src/social/postLock";
import { REQUEST_TIMEOUT_MS } from "../src/requestTimeout";
import css from "../src/style.css?raw";
import type { SocialSlot, SocialView } from "../src/api";
import { LIMIT } from "../src/social/postText";
import { forgetFullDraft, loadedDraft, rememberDraft } from "../src/socialDrafts";
import { bannerNode, dismissBanner, noteReturn, rememberPost, resetPosted, WINDOW_MS } from "../src/socialPosted";
import { closeSocialView, openSocialView, pushSocialView } from "../src/socialView";
import { PHONE_MAX, PHONE_QUERY, starterText, unboldFirstLine } from "../src/socialWords";
import { resetTiles } from "../src/tiles";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);
const copied = vi.hoisted(() => ({ copyText: vi.fn(async (_text: string) => true) }));
vi.mock("../src/lot", () => copied);

// Wednesday 2026-11-11, 12:00 in Los Angeles.
const NOW = Date.parse("2026-11-11T20:00:00Z");
const HOUR = 3_600_000;
const TZ = "America/Los_Angeles";
const at = (hours: number) => new Date(NOW + hours * HOUR).toISOString();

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
  url: null,
  has_draft: true,
  draft_preview: "Preview",
  topic: null,
  draft_by: "auto",
  posted: null,
  ...fields,
});

function view(slots: SocialSlot[], fields: Partial<SocialView> = {}): SocialView {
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
    tools: [],
    uploads_meta: {},
    gaps: {},
    score: {
      week_posted: 1,
      week_target: 3,
      on_pace: true,
      promoted: 7,
      promoted_of: 9,
      missed: 2,
      streak: 4,
      best_streak: 6,
      on_time_pct: 86,
      on_time_of: 14,
      community_30d: { posted: 2, total: 2 },
      weeks: [],
      first_week: false,
      unposted: [],
      unposted_total: 0,
      rotation: [],
      pace: { ae: { long: 1, short: 5, live: 0 }, hc: { long: 0, short: 0, live: 0 } },
    },
    slots,
    slot_count: slots.length,
    truncated: false,
    channel_ids: { ae: "UCexampleChannelOne", hc: "UCexampleChannelTwo" },
    channel_names: { ae: "Analytic Endeavors", hc: "Second Co" },
    ...fields,
  };
}

// One of everything the agenda has to sort.
const overOld = slot("over-old", -30, { title: "Old short", kind: "short", channel: "ae", has_draft: false });
const overToday = slot("over-today", -1, { title: "This morning" });
const doneToday = slot("done-today", -2, { state: "posted", posted: { at: at(-2), url: null, via: "manual" } });
const laterToday = slot("later-today", 3);
const tomorrow = slot("tomorrow", 22, { kind: "video", platform: "yt_community", channel: "ae", title: "Tour" });
const skippedMon = slot("skipped-mon", -60, { state: "skipped" });
const far = slot("far", 24 * 20);
const ALL = [overOld, overToday, doneToday, laterToday, tomorrow, skippedMon, far];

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

/**
 * matchMedia that reports a phone or not, and lets a test change its mind. `touch` answers the
 * `(pointer: coarse)` query (2026-11-07); it is false unless a test asks, so a narrow window
 * is not taken for a finger.
 */
function width(phone: boolean, touch = false) {
  let now = phone;
  const listeners = new Set<(event: { matches: boolean }) => void>();
  const queries: string[] = [];
  window.matchMedia = ((query: string) => {
    queries.push(query);
    return {
      get matches() {
        return query.includes("pointer: coarse") ? touch : now;
      },
      media: query,
      addEventListener: (_: string, listener: (event: { matches: boolean }) => void) => listeners.add(listener),
      removeEventListener: (_: string, listener: (event: { matches: boolean }) => void) => listeners.delete(listener),
    };
  }) as never;
  return {
    queries,
    set: (value: boolean) => {
      now = value;
      for (const listener of [...listeners]) listener({ matches: value });
    },
  };
}

const flush = () => vi.advanceTimersByTimeAsync(0);
const q = (sel: string) => document.querySelector<HTMLElement>(sel);
const all = (sel: string) => [...document.querySelectorAll<HTMLElement>(sel)];
const btn = (label: string) => all("button").find((b) => b.textContent === label) as HTMLButtonElement;
const k = (key: string) => q(`[data-k="${key}"]`) as HTMLButtonElement;

beforeEach(() => {
  resetSavers();
  resetTiles();
  resetPosted();
  copied.copyText.mockClear();
  copied.copyText.mockResolvedValue(true);
  document.body.replaceChildren();
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  closeSocialView();
  vi.useRealTimers();
  delete (window as { matchMedia?: unknown }).matchMedia;
});

const open = (slots: SocialSlot[], handler: (call: Call) => unknown = () => view(slots)) => {
  const s = stub(handler);
  const refresh = vi.fn(async () => undefined);
  openSocialView(s.context, view(slots), null, refresh);
  return { ...s, refresh };
};

describe("the phone breakpoint", () => {
  it("is one number in the JS and the CSS", () => {
    expect(PHONE_QUERY).toBe(`(max-width: ${PHONE_MAX}px)`);
    expect(css).toContain(`@media (max-width: ${PHONE_MAX}px) {\n  .ae-dialog:has(.sv-dialog-card)`);
  });

  it("draws the list alone on a phone and the three panes on a desktop, and follows a resize", () => {
    const w = width(true);
    open(ALL);
    expect(q(".sv-list")).not.toBeNull();
    expect(q(".sv-layout")?.classList.contains("is-three")).toBe(false);
    expect(q(".sv-pane-empty")?.hidden).toBe(true);
    expect(w.queries).toContain(PHONE_QUERY);
    w.set(false);
    expect(q(".sv-layout")?.classList.contains("is-three")).toBe(true);
    expect(q(".sv-pane-empty")?.hidden).toBe(false);
    w.set(true);
    expect(q(".sv-layout")?.classList.contains("is-three")).toBe(false);
  });
});

describe("the bar", () => {
  it("is two rows: tabs with a filter and a gear, then the range with Today on the right", () => {
    width(true);
    open(ALL);
    const top = q(".sv-bar-top") as HTMLElement;
    expect(top.querySelector(".sv-tabs")?.textContent).toBe("WeekMonthScoreComments");
    expect(top.querySelector('[aria-label="Filter posts"]')).not.toBeNull();
    expect(top.querySelector('[aria-label="Settings"]')?.getAttribute("title")).toBeTruthy();
    expect(q(".sv-nav .sv-range")?.textContent).toBe("Nov 9 to 15, 2026");
    expect(q(".sv-nav .sv-today")?.textContent).toBe("Today");
  });

  it("keeps Scorecard as the tab's name on a desktop", () => {
    width(false);
    open(ALL);
    expect(q(".sv-tabs")?.textContent).toBe("WeekMonthScorecardComments");
  });

  it("opens a filter menu with a tick on the active choice, and a dot when a filter is on", () => {
    width(false);
    open(ALL);
    const trigger = q(".sv-filter-btn") as HTMLButtonElement;
    const menu = q(".sv-filter-menu") as HTMLElement;
    expect(menu.hidden).toBe(true);
    expect((q(".sv-filter-dot") as HTMLElement).hidden).toBe(true);
    trigger.click();
    expect(menu.hidden).toBe(false);
    const items = all(".sv-menu-item");
    expect(items.map((i) => i.textContent)).toEqual(["All posts", "LinkedIn only", "YouTube only"]);
    expect(items.map((i) => i.getAttribute("aria-checked"))).toEqual(["true", "false", "false"]);
    items[2].click();
    expect(menu.hidden).toBe(true);
    expect((q(".sv-filter-dot") as HTMLElement).hidden).toBe(false);
    expect(trigger.getAttribute("aria-label")).toContain("YouTube only");
    expect(all(".sv-day .sv-chip").every((c) => c.classList.contains("k-community"))).toBe(true);
    trigger.click();
    expect(all(".sv-menu-item").map((i) => i.getAttribute("aria-checked"))).toEqual(["false", "false", "true"]);
  });

  it("closes the menu on Escape (not the dialog) and on an outside click", () => {
    width(false);
    open(ALL);
    const trigger = q(".sv-filter-btn") as HTMLButtonElement;
    trigger.click();
    expect(document.activeElement?.classList.contains("sv-menu-item")).toBe(true);
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect((q(".sv-filter-menu") as HTMLElement).hidden).toBe(true);
    expect(q(".sv-dialog-card")).not.toBeNull();
    expect(document.activeElement).toBe(trigger);
    trigger.click();
    (q(".sv-body") as HTMLElement).click();
    expect((q(".sv-filter-menu") as HTMLElement).hidden).toBe(true);
    // With nothing open, Escape closes the dialog as before.
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(q(".sv-dialog-card")).toBeNull();
  });

  it("keeps the menu open through a live read", () => {
    width(true);
    open(ALL);
    (q(".sv-filter-btn") as HTMLButtonElement).click();
    pushSocialView(view(ALL), null);
    expect((q(".sv-filter-menu") as HTMLElement).hidden).toBe(false);
  });

  it("opens Settings from the gear", () => {
    width(true);
    open(ALL);
    const gear = q('[aria-label="Settings"]') as HTMLButtonElement;
    gear.click();
    expect((q(".sv-settings") as HTMLElement).hidden).toBe(false);
    expect(gear.getAttribute("aria-expanded")).toBe("true");
  });
});

describe("the Week list", () => {
  it("draws the phone's list as the week's days: late in red, posted dimmed, skipped folded, empty says so", () => {
    width(true);
    open(ALL);
    expect(all(".sv-dh")).toHaveLength(7);
    const rows = all(".sv-lrow");
    expect(rows.map((c) => c.dataset.slot)).not.toContain("skipped-mon");
    expect(q('.sv-lrow[data-slot="over-today"]')?.classList.contains("is-late")).toBe(true);
    expect(q('.sv-lrow[data-slot="done-today"]')?.classList.contains("st-posted")).toBe(true);
    expect(q(".sv-fold")?.textContent).toContain("1 skipped");
    (q(".sv-fold") as HTMLElement).click();
    expect(q('.sv-lrow[data-slot="skipped-mon"]')?.classList.contains("st-skipped")).toBe(true);
    pushSocialView(view([]), null);
    expect(all(".sv-empty").map((e) => e.textContent)).toContain("Nothing planned");
  });

  it("steps a week at a time and opens the editor on a tap", async () => {
    width(true);
    const { request } = open(ALL, ({ path, body }) =>
      path === "/v1/ae/social/slot"
        ? { ...slot((body as { id: string }).id, 3), draft: { text: "Body", topic: null, by: "auto", edited: false } }
        : view(ALL),
    );
    (q('[aria-label="Next week"]') as HTMLElement).click();
    expect(q(".sv-range")?.textContent).toBe("Nov 16 to 22, 2026");
    (q('[aria-label="Previous week"]') as HTMLElement).click();
    expect(q(".sv-range")?.textContent).toBe("Nov 9 to 15, 2026");
    (q('.sv-lrow[data-slot="later-today"]') as HTMLElement).click();
    await flush();
    expect(request).toHaveBeenCalledWith({ method: "POST", path: "/v1/ae/social/slot", body: { id: "later-today" } });
    // The editor is a screen of its own: the bar and the list step aside, a back link appears.
    expect((q(".sv-bar") as HTMLElement).hidden).toBe(true);
    expect((q(".sv-list-pane") as HTMLElement).hidden).toBe(true);
    expect(q(".st-post-back")?.textContent).toBe("Week");
    (q(".st-post-back") as HTMLElement).click();
    expect((q(".sv-bar") as HTMLElement).hidden).toBe(false);
    expect((q(".sv-list-pane") as HTMLElement).hidden).toBe(false);
  });
});

describe("the Month dots", () => {
  it("draws a square per day with a dot per post, today in blue and the picked day listed below", () => {
    width(true);
    open(ALL);
    (all(".sv-seg").find((b) => b.textContent === "Month") as HTMLElement).click();
    expect(all(".sv-cal-dots .sv-day").length).toBeGreaterThanOrEqual(35);
    expect(all(".sv-cal-dots .sv-chip")).toHaveLength(0);
    expect(all(".sv-cal-head span").map((s) => s.textContent).join("")).toBe("MTWTFSS");
    const today = q('.sv-day[data-day="2026-11-11"]') as HTMLElement;
    expect(today.classList.contains("is-today")).toBe(true);
    // Wed Nov 11 holds overdue-this-morning, done-today and later-today: three LinkedIn dots.
    expect(today.querySelectorAll(".sv-dot.d-li")).toHaveLength(3);
    expect((q('.sv-day[data-day="2026-11-12"]') as HTMLElement).querySelectorAll(".sv-dot.d-yt")).toHaveLength(1);
    // Today's posts are listed until another day is picked.
    expect(q(".sv-daylist .sv-ag-head")?.textContent).toBe("Wed, Nov 11" + "3 posts");
    (q('.sv-day[data-day="2026-11-12"]') as HTMLElement).click();
    expect((q('.sv-day[data-day="2026-11-12"]') as HTMLElement).classList.contains("is-selected")).toBe(true);
    expect(all(".sv-daylist .sv-ac").map((c) => c.dataset.slot)).toEqual(["tomorrow"]);
    // Tapping a day lists its posts; it does not open one.
    expect(q(".sv-editor")?.hasAttribute("hidden")).toBe(true);
  });

  it("keeps the desktop month as chips", () => {
    width(false);
    open(ALL);
    (all(".sv-seg").find((b) => b.textContent === "Month") as HTMLElement).click();
    expect(all(".sv-cal-month .sv-chip").length).toBeGreaterThan(0);
    expect(all(".sv-dot")).toHaveLength(0);
  });
});

describe("starter text", () => {
  const upload = (fields: Partial<SocialSlot>) =>
    slot("x", 1, { channel: "ae", title: "Fabric Tips", url: "https://youtu.be/aaaaaaaaaaa", ...fields });

  it("has one template per kind and none for an expert post", () => {
    expect(starterText(upload({ kind: "video" }))).toBe("New video on the Analytic Endeavors channel: Fabric Tips.\n\nhttps://youtu.be/aaaaaaaaaaa");
    expect(starterText(upload({ kind: "video", platform: "yt_community" }))).toBe("New video: Fabric Tips\n\nhttps://youtu.be/aaaaaaaaaaa");
    // The channel's name comes from the server; without it the short code stands in.
    expect(starterText(upload({ kind: "short", channel: "hc", url: "https://www.youtube.com/shorts/bbbbbbbbbbb" }), { hc: "Second Co" })).toBe(
      "New Short on the Second Co channel: Fabric Tips.\n\nhttps://www.youtube.com/shorts/bbbbbbbbbbb",
    );
    expect(starterText(upload({ kind: "short", channel: "hc" }))).toContain("on the HC channel:");
    expect(starterText(upload({ kind: "live" }))).toBe("Live on YouTube soon: Fabric Tips.\n\nhttps://youtu.be/aaaaaaaaaaa");
    expect(starterText(slot("t", 1, { kind: "tool", tool: "Diagram tool", url: "https://tools.example.com/diagram-tool" }))).toBe(
      "Diagram tool: https://tools.example.com/diagram-tool",
    );
    expect(starterText(slot("e", 1, { kind: "expert", topic: "Something", url: null }))).toBe("");
    // No link (an older server) or no title: nothing to start from.
    expect(starterText(upload({ kind: "video", url: null }))).toBe("");
    expect(starterText(upload({ kind: "video", title: null }))).toBe("");
    // A title that ends in a question mark gets no second stop.
    expect(starterText(upload({ kind: "short", title: "Why dbt?" }))).toContain("channel: Why dbt?\n\n");
  });
});

describe("the editor's Post button", () => {
  const noDraft = (fields: Partial<SocialSlot> = {}) =>
    slot("short-1", 2, { kind: "short", channel: "ae", title: "Q", has_draft: false, draft_preview: null, url: "https://www.youtube.com/shorts/bbbbbbbbbbb", ...fields });
  const run = async (target: SocialSlot, draft: { text: string } | null = null) => {
    const s = open([target], ({ path }) =>
      path === "/v1/ae/social/slot" ? { ...target, draft: draft && { text: draft.text, topic: null, by: "auto", edited: false } } : view([target]),
    );
    (q(`[data-slot="${target.id}"]`) as HTMLElement).click();
    await flush();
    k("write")?.click(); // a post with no text yet opens on that
    return s;
  };
  const type = (text: string) => {
    const area = q(".sv-ed-text") as HTMLTextAreaElement;
    area.value = text;
    area.dispatchEvent(new Event("input"));
  };

  it("fills the box with starter text, says so, and does not call it unsaved", async () => {
    width(false);
    await run(noDraft());
    const area = q(".sv-ed-text") as HTMLTextAreaElement;
    expect(unboldFirstLine(area.value)).toBe("New Short on the Analytic Endeavors channel: Q.\n\nhttps://www.youtube.com/shorts/bbbbbbbbbbb");
    expect(q(".sv-ed-dirty")?.textContent).toContain("Starter text");
    expect(q(".sv-ed-dirty")?.textContent).not.toContain("Not saved");
    expect(q(".sv-ed-text")?.closest(".sv-editor")?.getAttribute("data-dirty")).toBeNull();
    // Leaving needs no "Discard?" question.
    btn("Month").click();
    expect(q(".sv-ed-guard")).toBeNull();
  });

  it("calls an edit of the starter text unsaved, and going back to it clean again", async () => {
    width(false);
    await run(noDraft());
    const starter = (q(".sv-ed-text") as HTMLTextAreaElement).value;
    type(`${starter} Edited`);
    expect(q(".sv-ed-dirty")?.textContent).toBe("Not saved yet.");
    expect(q(".sv-ed-dirty")?.textContent).not.toContain("Starter text");
    type(starter);
    expect(q(".sv-ed-dirty")?.textContent).toContain("Starter text");
    expect(q(".sv-editor")?.getAttribute("data-dirty")).toBeNull();
  });

  it("uses a saved draft in place of the starter text", async () => {
    width(false);
    await run(noDraft({ has_draft: true }), { text: "My words" });
    expect((q(".sv-ed-text") as HTMLTextAreaElement).value).toBe("My words");
    expect(q(".sv-ed-dirty")?.textContent).not.toContain("Starter text");
  });

  it("is enabled with an empty box for an expert post, and opens the composer empty", async () => {
    width(false);
    const { openExternal } = await run(slot("expert-1", 2, { has_draft: false, draft_preview: null }));
    expect((q(".sv-ed-text") as HTMLTextAreaElement).value).toBe("");
    const post = k("step-open");
    expect(post.disabled).toBe(false);
    expect(k("copy-text").disabled).toBe(true);
    post.click();
    await flush();
    expect(openExternal).toHaveBeenCalledWith("https://www.linkedin.com/feed/?shareActive=true");
    expect(copied.copyText).not.toHaveBeenCalled();
  });

  it("is disabled over 3,000 characters, with the reason", async () => {
    width(false);
    await run(noDraft());
    type("a".repeat(LIMIT + 1));
    expect(k("step-open").disabled).toBe(true);
    expect(k("copy-text").disabled).toBe(true);
    expect(q('[data-step="open"] small')?.textContent).toBe("Over 3,000 characters");
    type("a".repeat(LIMIT));
    expect(k("step-open").disabled).toBe(false);
    expect(q('[data-step="open"] small')?.textContent).toBe("The text is already filled in");
  });

  it("starts the copy inside the tap, before any await, for Post and for Copy", async () => {
    width(true);
    const { openExternal } = await run(noDraft());
    const text = (q(".sv-ed-text") as HTMLTextAreaElement).value;
    k("copy-text").click();
    expect(copied.copyText).toHaveBeenCalledTimes(1);
    expect(copied.copyText).toHaveBeenCalledWith(text, expect.any(String));
    await flush();
    k("step-open").click();
    // Synchronous: nothing has been awaited since the tap.
    expect(copied.copyText).toHaveBeenCalledTimes(2);
    expect(openExternal).toHaveBeenCalledTimes(1);
    expect(copied.copyText.mock.invocationCallOrder[1]).toBeLessThan(openExternal.mock.invocationCallOrder[0]);
    await flush();
    expect(openExternal.mock.calls[0][0]).toContain("https://www.linkedin.com/feed/?shareActive=true&text=");
  });

  it("says where to paste when the host refuses the link, and does not ask 'Did you post it?'", async () => {
    width(false);
    const { openExternal } = await run(noDraft());
    openExternal.mockRejectedValueOnce(new Error("not allowed"));
    k("step-open").click();
    await flush();
    await flush();
    expect(q(".sv-ed-status")?.textContent).toContain("Draft copied");
    expect(q(".sv-ed-status")?.textContent).toContain("linkedin.com/feed");
    vi.setSystemTime(NOW + 60_000);
    expect(noteReturn(NOW + 60_000)).toBe(false);
  });

  it("asks before the back link throws away text that cannot be saved", async () => {
    width(true);
    await run(noDraft());
    type(" ");
    (q(".st-post-back") as HTMLElement).click();
    await flush();
    expect(q(".sv-ed-guard")).not.toBeNull();
    btn("Keep editing").click();
    expect(q(".sv-ed-text")).not.toBeNull();
  });

  it("opens the editor on a given post when the view opens", async () => {
    width(true);
    const target = noDraft();
    const s = stub(({ path }) => (path === "/v1/ae/social/slot" ? { ...target, draft: null } : view([target])));
    openSocialView(s.context, view([target]), null, vi.fn(async () => undefined), "short-1");
    await flush();
    k("write").click();
    expect(unboldFirstLine((q(".sv-ed-text") as HTMLTextAreaElement).value)).toContain("New Short on the Analytic Endeavors channel");
  });
});

describe("Did you post it?", () => {
  const T0 = NOW;
  const planned = slot("li-1", 3, { kind: "video", channel: "ae", title: "A post" });

  it("raises one banner when the page comes back within 30 minutes, and only once", () => {
    rememberPost("li-1", "linkedin", T0);
    expect(noteReturn(T0 + 10_000)).toBe(true);
    expect(noteReturn(T0 + 20_000)).toBe(false);
  });

  it("ignores the tap's own focus echo, and a return after 30 minutes", () => {
    rememberPost("li-1", "linkedin", T0);
    expect(noteReturn(T0 + 500)).toBe(false);
    expect(noteReturn(T0 + WINDOW_MS + 1)).toBe(false);
    rememberPost("li-2", "linkedin", T0);
    expect(noteReturn(T0 + WINDOW_MS)).toBe(true);
  });

  it("shows in the full view above the list, Yes posts it with no link, then reads the card again", async () => {
    width(true);
    const { request, refresh } = open([planned], ({ path }) => (path === "/v1/ae/social/posted" ? { ok: true } : view([planned])));
    rememberPost("li-1", "linkedin", NOW - 60_000);
    window.dispatchEvent(new Event("focus"));
    expect(noteReturn(NOW)).toBe(true);
    const banner = q(".sv-banner") as HTMLElement;
    expect(banner.textContent).toContain("Back from LinkedIn. Did you post it?");
    expect(banner.textContent).toContain("A post");
    btn("Yes, mark posted").click();
    await flush();
    await flush();
    expect(request).toHaveBeenCalledWith({ method: "POST", path: "/v1/ae/social/posted", body: { id: "li-1" } });
    expect(refresh).toHaveBeenCalled();
    expect(q(".sv-banner")).toBeNull();
  });

  it("says YouTube for a Community post, and Not yet dismisses it for good", () => {
    width(true);
    const community = slot("yc-1", 3, { kind: "video", platform: "yt_community", channel: "ae", title: "Tour" });
    open([community]);
    rememberPost("yc-1", "yt_community", NOW - 60_000);
    noteReturn(NOW);
    expect(q(".sv-banner")?.textContent).toContain("Back from YouTube.");
    btn("Not yet").click();
    expect(q(".sv-banner")).toBeNull();
    expect(noteReturn(NOW + 1_000)).toBe(false);
  });

  it("says what failed and keeps the banner when marking fails", async () => {
    width(true);
    const s = stub(() => view([planned]));
    s.request.mockImplementation(async (call: Call) =>
      call.path === "/v1/ae/social/posted"
        ? ({ ok: false, status: 500, body: { error: { code: "x", message: "disk full" } } } as never)
        : ({ ok: true, status: 200, body: view([planned]) } as never),
    );
    openSocialView(s.context, view([planned]), null, vi.fn(async () => undefined));
    rememberPost("li-1", "linkedin", NOW - 60_000);
    noteReturn(NOW);
    btn("Yes, mark posted").click();
    await flush();
    await flush();
    expect(q(".sv-banner-status")?.textContent).toContain("Could not mark it posted");
    expect(q(".sv-banner-status")?.textContent).toContain("try again");
    expect(q(".sv-banner")).not.toBeNull();
    dismissBanner();
  });

  it("asks a new question about the same post in the full view without the line of the last one", async () => {
    width(true);
    open([planned], ({ path }) => {
      if (path === "/v1/ae/social/posted") throw new Error("server is down");
      return view([planned]);
    });
    rememberPost("li-1", "linkedin", NOW - 60_000);
    noteReturn(NOW);
    btn("Yes, mark posted").click();
    await flush();
    await flush();
    expect(q(".sv-banner-status")?.textContent).toContain("Could not mark it posted");
    rememberPost("li-1", "linkedin", NOW - 30_000);
    noteReturn(NOW);
    expect(q(".sv-banner-status")?.textContent).toBe("");
    dismissBanner();
  });

  it.each(["the request", "the read after it"])("lets go of the post when %s never gets an answer", async (what) => {
    vi.useRealTimers();
    vi.useFakeTimers({ now: NOW });
    const lost = what === "the request";
    const request = vi.fn(() => (lost ? new Promise(() => undefined) : Promise.resolve({ ok: true, status: 200, body: { ok: true } })));
    const refresh = vi.fn(() => (lost ? Promise.resolve() : new Promise<void>(() => undefined)));
    const node = bannerNode({ context: { server: { request } } as never, slotId: "li-1", platform: "linkedin", title: "Kettles", refresh });
    [...node.querySelectorAll("button")].find((b) => b.textContent === "Yes, mark posted")!.click();
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS - 1);
    expect(isBusy("li-1")).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect([isBusy("li-1"), refresh.mock.calls.length]).toEqual([false, lost ? 0 : 1]);
    expect(node.querySelector(".sv-banner-status")!.textContent).toBe(lost ? "The server did not answer, so this may or may not have gone through (mark it posted). Reload the page to see." : "");
  });

  it("keeps its line in the pop-up while a Yes for it is still out, also when the same post is tapped again", async () => {
    width(true);
    let fail = (_: Error): void => undefined;
    open([planned], ({ path }) => (path === "/v1/ae/social/posted" ? new Promise((_, reject) => (fail = reject)) : view([planned])));
    rememberPost("li-1", "linkedin", NOW - 60_000);
    noteReturn(NOW);
    const line = q(".sv-banner");
    btn("Yes, mark posted").click();
    expect(isBusy("li-1")).toBe(true);
    rememberPost("li-1", "linkedin", NOW - 30_000);
    noteReturn(NOW);
    expect(q(".sv-banner")).toBe(line);
    fail(new Error("Down for a moment"));
    await flush();
    await flush();
    expect(q(".sv-banner-status")?.textContent).toContain("Down for a moment");
    // Nothing is out any more: a third tap is a new question.
    rememberPost("li-1", "linkedin", NOW - 10_000);
    noteReturn(NOW);
    expect(q(".sv-banner")).not.toBe(line);
    dismissBanner();
  });

  it("never shows for a post that is no longer planned", () => {
    width(true);
    open([{ ...planned, state: "posted" }]);
    rememberPost("li-1", "linkedin", NOW - 60_000);
    noteReturn(NOW);
    expect(q(".sv-banner")).toBeNull();
  });
});

describe("review round 1 fixes", () => {
  const noDraft = (fields: Partial<SocialSlot> = {}) =>
    slot("short-1", 2, { kind: "short", channel: "ae", title: "Q", has_draft: false, draft_preview: null, url: "https://www.youtube.com/shorts/bbbbbbbbbbb", ...fields });
  const openEditor = async (target: SocialSlot, handler?: (call: Call) => unknown) => {
    const s = open([target], handler ?? (({ path }) => (path === "/v1/ae/social/slot" ? { ...target, draft: null } : view([target]))));
    (q(`[data-slot="${target.id}"]`) as HTMLElement).click();
    await flush();
    k("write")?.click();
    return s;
  };

  it("1: Save drops the compact card's cached full draft for that post", async () => {
    width(false);
    rememberDraft("short-1", "old full text", "aaaa1111");
    expect(loadedDraft(noDraft({ draft_preview: "p".repeat(160), draft_rev: "aaaa1111" }))).toBe("old full text");
    // A new revision (an edit past the preview) misses; so does a save through the editor.
    expect(loadedDraft(noDraft({ draft_preview: "p".repeat(160), draft_rev: "bbbb2222" }))).toBeNull();
    await openEditor(noDraft());
    (q(".sv-ed-text") as HTMLTextAreaElement).value = "My own words";
    q(".sv-ed-text")!.dispatchEvent(new Event("input"));
    await vi.advanceTimersByTimeAsync(AUTOSAVE_MS);
    expect(loadedDraft(noDraft({ draft_preview: "p".repeat(160), draft_rev: "aaaa1111" }))).toBeNull();
    forgetFullDraft("short-1");
  });

  it("2: Post arms 'Did you post it?' before the host call resolves, and forgets it if the call is refused", async () => {
    width(false);
    let release: () => void = () => undefined;
    let refuse: (e: Error) => void = () => undefined;
    const s = await openEditor(noDraft());
    s.openExternal.mockImplementationOnce(() => new Promise<undefined>((resolve, reject) => ((release = () => resolve(undefined)), (refuse = reject))));
    k("step-open").click();
    await vi.advanceTimersByTimeAsync(3_000); // the app switch: the host call is still pending
    expect(noteReturn(Date.now())).toBe(true);
    release();
    await flush();
    resetPosted();
    // A refused link: nothing was opened, so nothing is asked.
    s.openExternal.mockImplementationOnce(() => new Promise<undefined>((_, reject) => (refuse = reject)));
    k("step-open").click();
    refuse(new Error("not allowed"));
    await flush();
    await flush();
    await vi.advanceTimersByTimeAsync(3_000);
    expect(noteReturn(Date.now())).toBe(false);
  });

  it("4: a phone's Week and Month say the list is cut when the server cut it", () => {
    width(true);
    open(ALL);
    pushSocialView(view(ALL, { truncated: true }), null);
    // The Week shows it at the top of its list pane, which is on screen (the left column is not).
    const pane = q(".sv-list-pane") as HTMLElement;
    expect(pane.hidden).toBe(false);
    expect(pane.firstElementChild?.textContent).toContain("The list is cut to fit");
    (q(".sv-overdue") as HTMLElement).click(); // the late-only list says so too
    expect(q(".sv-list-pane .sv-cut")).not.toBeNull();
    (all(".sv-seg").find((b) => b.textContent === "Month") as HTMLElement).click();
    expect(q(".sv-queue")?.textContent).toContain("The list is cut to fit");
    pushSocialView(view(ALL, { truncated: false }), null);
    expect(q(".sv-queue")?.textContent).toBe("");
  });

  it("5: closing the editor with More open removes its listeners, and Back returns focus to the card", async () => {
    width(true);
    const target = noDraft();
    const spy = vi.spyOn(document, "removeEventListener");
    await openEditor(target);
    k("bar-more").click();
    expect(k("more-skip")).not.toBeNull();
    (q(".st-post-back") as HTMLElement).click();
    expect(spy.mock.calls.some(([type]) => type === "paste")).toBe(true);
    expect(document.activeElement?.getAttribute("data-slot")).toBe("short-1");
    spy.mockRestore();
    // The next Escape closes the dialog; nothing swallows it.
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(q(".sv-dialog-card")).toBeNull();
  });
});

describe("the open post on a phone", () => {
  it("gives the card about 58 percent beside the steps, and the steps never less than 330 px", () => {
    expect(css).toContain(".st-post-grid { display: grid; grid-template-columns: minmax(0, 1.4fr) minmax(330px, 1fr);");
  });

  it("uses one column until the card gets 400 px beside them", () => {
    const [, gap] = css.match(/@container stpost \(max-width: 760px\) \{\s*\.st-post-grid \{ gap: (\d+)px/) as RegExpMatchArray;
    const [, one] = css.match(/@container stpost \(max-width: (\d+)px\) \{\s*\.st-post-grid \{ grid-template-columns: minmax\(0, 1fr\)/) as RegExpMatchArray;
    expect(Number(one) + 1).toBe(400 + 330 + Number(gap));
  });

  it("the bar stays inside the pop-up's scrolling pane", () => {
    expect(css).toMatch(/\n\.sv-dialog-card \.is-three \.st-post-bar \{ margin-inline: 0; \}/);
  });

  it.each([["one column", /@container stpost \(max-width: 741px\) \{([^@]*)\n\}/], ["a phone on its side", /@media \(max-height: 480px\) and \(orientation: landscape\) \{\s*(\.st-post-foot[^@]*?)\n\}/]])("the bar stands at the bottom: %s", (_name, block) => {
    const rules = css.match(block)![1]!;
    expect(rules).toContain(".st-post-foot { position: sticky; bottom: 0;");
    expect(rules).toContain(".st-post-bar { display: grid; }");
  });

  it("scrolls the question clear of the bar at the bottom", () => {
    expect(css).toMatch(/\n:is\(\.st-post-ask, \.st-post-panel\) \{ scroll-margin-bottom: 100px/);
  });

  const first = slot("li-1", -3, { kind: "video", channel: "ae", title: "A post" });
  const second = slot("li-2", -1, { kind: "video", channel: "ae", title: "Another post" });
  const answers = (slots: SocialSlot[]) => (call: Call) => {
    const id = (call.body as { id?: string } | undefined)?.id;
    return call.path === "/v1/ae/social/slot" ? { ...slots.find((s) => s.id === id), draft: { text: "Kettles are fine.", topic: null, by: "reid", edited: true }, has_draft: true } : call.path === "/v1/ae/social/posted" ? { ok: true } : view(slots);
  };

  it("keeps the post link and the count through a resize both ways", async () => {
    const w = width(true);
    open([first, second], answers([first, second]));
    (q('.sv-lrow[data-slot="li-1"]') as HTMLElement).click();
    await flush();
    k("add-link").click();
    (k("post-url") as unknown as HTMLInputElement).value = "https://example.com/post";
    const count = q(".sv-count")?.textContent;
    for (const phone of [false, true]) {
      w.set(phone);
      await flush();
      expect([(k("post-url") as unknown as HTMLInputElement).value, q(".sv-count")?.textContent]).toEqual(["https://example.com/post", count]);
    }
  });

  it("the banner's Yes goes through the open post's own Posted: its text is saved and its link goes along", async () => {
    width(false);
    const { request } = open([first, second], answers([first, second]));
    (q('.sv-lrow[data-slot="li-1"]') as HTMLElement).click();
    await flush();
    k("add-link").click();
    (k("post-url") as unknown as HTMLInputElement).value = "https://example.com/post";
    const text = q(".sv-ed-text") as HTMLTextAreaElement;
    text.value = "Kettles are great.";
    text.dispatchEvent(new Event("input"));
    rememberPost("li-1", "linkedin", NOW - 60_000);
    noteReturn(NOW);
    btn("Yes, mark posted").click();
    await flush();
    await flush();
    const sent = request.mock.calls.map(([c]) => c as Call).filter((c) => /draft$|posted$/.test(c.path));
    expect(sent.map((c) => [c.path, (c.body as { text?: string; url?: string }).text ?? (c.body as { url?: string }).url])).toEqual([["/v1/ae/social/draft", "Kettles are great."], ["/v1/ae/social/posted", "https://example.com/post"]]);
    expect(q(".sv-banner")).toBeNull();
  });
});
