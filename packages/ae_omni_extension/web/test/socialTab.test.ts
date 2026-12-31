// The Social tab's wiring (2026-12-21): the left list, the stage and its places, the toast.
// What opens in the stage, and the guard on unsaved text, is in socialStage.test.ts. The list and the calendar have their own files. All data is invented.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Slot } from "../src/livestreams/model";
import { calendarItems, railGroups, type RailSources, type Sources, streamWords } from "../src/social/model";
import * as shortsCard from "../src/shorts/card";
import { openShortsReview, setShortsReviewOpener } from "../src/shortsReview/nav";
import { modeFor } from "../src/social/shell";
import { mountSocialTab } from "../src/social/tab";
import { REQUEST_TIMEOUT_MS } from "../src/requestTimeout";
import { bannerKeeper } from "../src/socialPosted";
import { resetSummary, setSummaryShorts, setSummarySocial, setSummaryStreams } from "../src/socialSummary";

const NOW = Date.parse("2026-12-19T18:13:00Z");

const post = (id: string, due: string, title: string, state = "planned") => ({
  id, kind: "short", platform: "linkedin", channel: "ae", due, state, title, has_draft: true, skippable: true, draft_preview: title,
});
const steps = () => ["guest", "content", "test", "event", "host", "promo", "wrapup"].map((id) => ({ id, label: id, status: "todo" }));
const stream = (key: string, days: number, guest: string | null, state: string, open: string[] = []): Slot =>
  ({ key, channel: key.slice(0, 2), date: key.slice(3), weekday: "Thu", start: "9:30 AM", days, guest, title: null, state, dim: false, steps: steps(), open, next: "" }) as unknown as Slot;

function view(titles: { late?: string } = {}) {
  return {
    rules: { tz: "America/Los_Angeles" },
    score: { week_posted: 4, week_target: 3, on_time_pct: 18, streak: 1, first_week: false, on_pace: true, promoted: 0, promoted_of: 0, missed: 0 },
    slots: [
      post("p1", "2026-12-18T17:00:00Z", titles.late ?? "Fold and stack towels"),
      post("p2", "2026-12-21T14:00:00Z", "Does a teapot follow the rules?"),
      post("p0", "2026-12-16T17:00:00Z", "Kettle teaser", "posted"),
    ],
    uploads_meta: {}, gaps: {},
  };
}
const slots = (guest = "Ada"): Slot[] => [
  stream("ae-2027-01-07", 19, guest, "booked", ["content-request", "content", "host"]),
  stream("hc-2027-01-08", 20, null, "no_guest"),
  stream("ae-2027-01-14", 26, "Grace", "booked", ["content"]),
];
const answer = (s: Slot[]) => ({ read_at: null, stale: false, error: null, site_url: null, slots: s });
const review = { video: "abcDEF12345", channel: "ae", title: "A talk about pans", made_at: "2026-12-18T00:00:00Z", clips: 4, approved: 2, state: "refused", last_reply: "c07: fix", note: null };

function sources(): Sources {
  return { view: view(), streams: answer(slots()), shorts: null, reviews: [review] } as unknown as Sources;
}

describe("social tab model", () => {
  it("picks the layout from the tab's own width", () => {
    expect([1660, 1180, 1179, 940, 939, 600, 599, 390].map(modeFor)).toEqual(["wide", "wide", "mid", "mid", "narrow", "narrow", "phone", "phone"]);
  });

  it("names stream states in words", () => {
    expect(streamWords(stream("hc-2027-01-08", 20, null, "no_guest")).state).toBe("book");
    expect(streamWords(stream("ae-2027-01-07", 19, "Ada", "booked", ["content"])).state).toBe("1 open");
  });

  it("shows a guest's name alone on the calendar and in the list, with the schedule's own words on hover", () => {
    const s = sources();
    s.streams = answer([stream("ae-2026-12-24", 5, "\u{1F4CC} AE: Robin Sample (He / Him)", "booked", ["content"]), stream("hc-2026-12-25", 6, null, "placeholder")]) as never;
    const items = calendarItems(s, NOW).filter((item) => item.id.startsWith("stream:"));
    expect(items.map((item) => item.title)).toEqual(["Robin Sample, 1 open", "No guest"]);
    expect(items[0]!.full).toContain("\u{1F4CC} AE: Robin Sample (He / Him)");
    expect(items[1]!.full).toContain("only a placeholder");
    const rows = railGroups({ ...s, comments: null, errors: { social: null, streams: null, shorts: null, comments: null } } as RailSources, NOW, "all").find((group) => group.place === "streams")!.items;
    expect(rows[0]!.title).toMatch(/, Robin Sample$/);
    expect(rows[0]!.full).toContain("Robin Sample (He / Him)");
  });

  it("lists every post and stream on the calendar, posted ones included", () => {
    const ids = calendarItems(sources(), NOW).map((i) => i.id);
    expect(ids).toEqual(expect.arrayContaining(["post:p0", "post:p1", "post:p2", "stream:ae-2027-01-07", "stream:hc-2027-01-08"]));
  });
});

describe("shorts review entry", () => {
  it("does nothing until the Social tab's review host registers an opener", () => {
    expect(openShortsReview("abc")).toBe(false);
    const opener = vi.fn();
    const unregister = setShortsReviewOpener(opener);
    expect(openShortsReview("abc")).toBe(true);
    expect(opener).toHaveBeenCalledWith("abc", { at: "first" });
    unregister();
    expect(openShortsReview("abc")).toBe(false);
  });
});

describe("social tab", () => {
  let host: HTMLElement;
  let stop: () => void;
  let unregisterOpener: (() => void) | null = null;
  let reviewRows: unknown[] = [review];
  const social = (over: Record<string, unknown> = {}) =>
    ({ view: view(), error: null, comments: null, commentsError: null, openComments: () => undefined, mountStage: () => undefined, ...over }) as never;
  const byId = (id: string) => host.querySelector<HTMLElement>(`[data-open="${id}"]`)!;
  const list = () => [...host.querySelectorAll<HTMLElement>(".st-it")].map((n) => n.dataset.open);
  const cardShown = (id: string) => {
    const card = host.querySelector<HTMLElement>(`[data-card="${id}"]`)!;
    return !card.closest("[hidden], .st-off");
  };
  const flush = () => new Promise((r) => setTimeout(r, 0));

  function mount(guest = "Ada", late?: string, width = 0) {
    setSummarySocial(social({ view: view({ late }) }));
    setSummaryStreams({ answer: answer(slots(guest)) as never, error: null });
    setSummaryShorts({ answer: null, error: null });
    host = document.createElement("div");
    if (width) Object.defineProperty(host, "clientWidth", { configurable: true, value: width });
    document.body.append(host);
    const board = document.createElement("div");
    for (const id of ["social", "livestreams", "shorts_related"]) {
      const card = document.createElement("article");
      card.dataset.card = id;
      board.append(card);
    }
    const needs = document.createElement("div");
    needs.className = "needs-slot";
    stop = mountSocialTab(host, {
      context: null, needs, board, now: () => NOW,
      readReviews: async () => reviewRows as never,
    });
  }

  beforeEach(() => {
    vi.clearAllMocks();
    reviewRows = [review];
  });
  afterEach(() => {
    stop();
    host.remove();
    resetSummary();
    unregisterOpener?.();
    unregisterOpener = null;
  });

  it("opens the review host's hub for the stream whose line was pressed", async () => {
    reviewRows = [review, { ...review, video: "zyxWVU98765", channel: "hc", title: "Pantry basics", state: "reviewing", approved: 1 }];
    mount();
    await flush();
    const opener = vi.fn();
    // The same registration shortsReview/host.ts makes when the Social panel mounts.
    unregisterOpener = setShortsReviewOpener(opener);
    byId("review:zyxWVU98765").click();
    expect(opener).toHaveBeenCalledTimes(1);
    expect(opener).toHaveBeenCalledWith("zyxWVU98765", { at: "hub" });
    expect(host.querySelector(".st-toast-t")?.textContent ?? "").not.toContain("could not open");
  });

  it("on a phone opens a place as its own screen and goes back to the heading", async () => {
    mount("Ada", undefined, 390);
    await flush();
    const shown = (sel: string) => !host.querySelector<HTMLElement>(sel)!.hidden;
    expect([shown(".st-rail"), shown(".st-stage")]).toEqual([true, false]);
    byId("place:streams").click();
    expect([shown(".st-rail"), shown(".st-stage")]).toEqual([false, true]);
    expect(document.activeElement?.textContent).toBe("Streams");
    (host.querySelector(".st-back") as HTMLElement).click();
    expect([shown(".st-rail"), shown(".st-stage")]).toEqual([true, false]);
    expect((document.activeElement as HTMLElement).dataset.open).toBe("place:streams");
  });

  it("filters the list by channel", async () => {
    mount();
    await flush();
    byId("filter:hc").click();
    expect(list()).toEqual(["stream:hc-2027-01-08"]);
    expect(host.querySelectorAll('.st-chip[data-open^="stream:ae"]')).toHaveLength(0);
  });

  it("has one channel switch state for the list and the calendar in one pane", async () => {
    mount("Ada", undefined, 700);
    await flush();
    byId("filter:hc").click();
    byId("place:posts").click();
    const on = (sel: string) => host.querySelector(`${sel} .st-seg-b[aria-pressed="true"]`)!.textContent;
    expect([on(".st-rail"), on(".st-cal-h")]).toEqual(["HC", "HC"]);
    const both = host.querySelector<HTMLElement>('.st-cal-h [data-open="filter:all"]')!;
    both.focus();
    both.click();
    expect([on(".st-rail"), on(".st-cal-h")]).toEqual(["Both", "Both"]);
    expect(document.activeElement).toBe(host.querySelector('.st-cal-h [data-open="filter:all"]'));
  });

  it("has the same switch over the Shorts in one pane, and tells the tracker the channel", async () => {
    const filtered = vi.spyOn(shortsCard, "filterShorts");
    mount("Ada", undefined, 700);
    await flush();
    byId("filter:hc").click();
    expect(filtered).toHaveBeenLastCalledWith("hc");
    byId("place:shorts").click();
    const on = () => host.querySelector('.st-cards-ch:not([hidden]) .st-seg-b[aria-pressed="true"]')?.textContent;
    expect(on()).toBe("HC");
    const both = host.querySelector<HTMLElement>('.st-cards-ch [data-open="filter:all"]')!;
    both.focus();
    both.click();
    expect([on(), filtered.mock.calls.at(-1), document.activeElement?.closest(".st-cards-ch") !== null]).toEqual(["Both", ["all"], true]);
    byId("place:streams").click();
    expect(on()).toBeUndefined();
  });

  it("shows the Social card's note as a toast and its banner on the list", async () => {
    mount();
    await flush();
    const banner = document.createElement("div");
    banner.textContent = "Did you post it?";
    setSummarySocial(social({ view: view(), note: { text: "That did not go through (no).", tone: "error" }, banner: () => banner }));
    expect(host.querySelector(".st-toast-t")?.textContent).toContain("did not go through");
    expect(host.querySelector(".st-banner")?.textContent).toBe("Did you post it?");
  });

  it("keeps the banner through a redraw of the list, so the line of an answer that never comes is seen", async () => {
    mount();
    await flush();
    vi.useFakeTimers();
    try {
      const keep = bannerKeeper();
      const ask = { context: { server: { request: () => new Promise(() => undefined) } } as never, slotId: "p1", platform: "linkedin" as const, at: 1, title: "Towels", refresh: async () => undefined };
      setSummarySocial(social({ banner: () => keep(ask) }));
      const [yes, notYet] = [...host.querySelectorAll<HTMLButtonElement>(".st-banner button")];
      yes!.click();
      setSummaryStreams({ answer: answer(slots("Bea")) as never, error: null });
      await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS);
      expect(host.querySelector(".st-banner .sv-banner-status")!.textContent).toContain("may or may not have gone through");
      notYet!.focus();
      setSummaryStreams({ answer: answer(slots("Cleo")) as never, error: null });
      expect(host.querySelector(".st-banner .sv-banner-status")!.textContent).toContain("may or may not have gone through");
      expect(document.activeElement).toBe(notYet);
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps the line of a Yes that fails after a new tap on the same post", async () => {
    let refuse: (reason: Error) => void = () => undefined;
    const request = () => new Promise((_, reject) => (refuse = reject));
    const keep = bannerKeeper();
    const ask = { context: { server: { request } } as never, slotId: "p7", platform: "linkedin" as const, title: "Towels", refresh: async () => undefined };
    const first = keep({ ...ask, at: 1 })!;
    first.querySelector("button")!.click();
    expect(keep({ ...ask, at: 2 })).toBe(first);
    refuse(new Error("no line"));
    await flush();
    expect(first.querySelector(".sv-banner-status")!.textContent).toContain("no line");
    // The failed Yes is over: the same tap keeps its line, a newer one asks afresh.
    expect(keep({ ...ask, at: 2 })).toBe(first);
    expect(keep({ ...ask, at: 3 })).not.toBe(first);
  });

  it("shows the place that holds a card when another page reveals it", async () => {
    mount();
    await flush();
    const reveal = (id: string) => host.querySelector(`[data-card="${id}"]`)!.dispatchEvent(new CustomEvent("admin-reveal-card", { bubbles: true, detail: id }));
    reveal("livestreams");
    expect(cardShown("livestreams")).toBe(true);
    reveal("social");
    expect(host.querySelector<HTMLElement>(".st")!.dataset.place).toBe("posts");
  });

  it("says so when a place's card is off, with the way back, and names the right card", async () => {
    mount();
    await flush();
    for (const card of host.querySelectorAll("[data-card]")) card.remove();
    byId("place:streams").click();
    expect(host.querySelector(".st-gone")?.textContent).toContain("Livestream schedule card");
    byId("place:shorts").click();
    expect(host.querySelector(".st-gone")?.textContent).toContain("Shorts: Related video card");
    expect(host.querySelector(".st-gone button")?.textContent).toContain("Card settings");
  });

  it("keeps its layout while hidden (0 px wide) and follows the width again once shown", async () => {
    let resized: (() => void) | null = null;
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(callback: () => void) {
          resized = callback;
        }
        observe() {}
        disconnect() {}
      },
    );
    try {
      mount("Ada", undefined, 1440);
      await flush();
      const mode = () => host.querySelector<HTMLElement>("[data-mode]")?.dataset.mode;
      expect(mode()).toBe("wide");
      Object.defineProperty(host, "clientWidth", { configurable: true, value: 0 });
      resized!();
      expect(mode()).toBe("wide");
      Object.defineProperty(host, "clientWidth", { configurable: true, value: 420 });
      resized!();
      expect(mode()).toBe("phone");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("does not toast a Social card note left from before the tab mounted", async () => {
    setSummarySocial(social({ view: view(), note: { text: "Old note.", tone: "info" } }));
    mount();
    await flush();
    expect((host.querySelector(".st-toast") as HTMLElement).hidden).toBe(true);
  });
});
