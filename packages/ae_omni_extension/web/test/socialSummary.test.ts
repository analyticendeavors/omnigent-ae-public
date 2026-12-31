// The Social tab's summary line (2026-12-11, round 2, the approved v4-a mockup): six chips from the data the
// Social card, the schedule and the Shorts card already read; a dash, never a stale number, for a source that
// failed, has not loaded or is off; the Comments chip keeps the tile's action. Names here are invented.
import { afterEach, describe, expect, it, vi } from "vitest";

import type { SocialComments, SocialScore, SocialView } from "../src/api";
import { resetCardState, setHidden } from "../src/cardState";
import type { LivestreamList, Slot } from "../src/livestreams/model";
import type { Tracker } from "../src/shorts/model";
import {
  DASH,
  mountSummary,
  nextStream,
  resetSummary,
  setSummaryShorts,
  setSummarySocial,
  setSummaryStreams,
  summaryChips,
  type SummaryState,
} from "../src/socialSummary";

const score = (fields: Partial<SocialScore> = {}): SocialScore =>
  ({ week_posted: 3, week_target: 5, on_pace: true, promoted: 2, promoted_of: 3, missed: 0, streak: 6, first_week: false, ...fields }) as SocialScore;
const view = (fields: Partial<SocialScore> = {}): SocialView => ({ score: score(fields) }) as SocialView;
const comments = (toReply: number): SocialComments =>
  ({ items: [], counts: {}, checked_at: { ae: null, hc: null }, month: { replied: 0, skipped: 0 }, to_reply: toReply, sending: 0 }) as unknown as SocialComments;
const slot = (date: string, fields: Partial<Slot> = {}): Slot => ({ key: `ae-${date}`, date, weekday: "Thu", days: 5, guest: "Pat Example", state: "booked", ...fields }) as Slot;
const list = (slots: Slot[]): LivestreamList => ({ slots, site_url: null, read_at: "", stale: false, error: null }) as LivestreamList;
const tracker = (ready: number): Tracker => ({ counts: { waiting: 1, ready, backlog: 0, linked: 0 }, episodes: [] }) as unknown as Tracker;

const full = (): SummaryState => ({
  social: { view: view(), error: null, comments: comments(4), commentsError: null, openComments: null },
  streams: { answer: list([slot("2026-12-24", { guest: "Lee Late" }), slot("2026-12-17")]), error: null },
  shorts: { answer: tracker(2), error: null },
});

const byId = (s: SummaryState) => Object.fromEntries(summaryChips(s).map((chip) => [chip.id, chip]));

afterEach(() => {
  resetCardState();
  resetSummary();
  document.body.replaceChildren();
});

describe("the chips", () => {
  it("draws the six chips in the mockup's order with their numbers and tones", () => {
    const chips = summaryChips(full());
    expect(chips.map((c) => c.id)).toEqual(["week", "promoted", "streak", "comments", "stream", "shorts"]);
    expect(chips.map((c) => [c.value, c.note, c.tone])).toEqual([
      ["3 of 5", "on pace", "ok"],
      ["2 of 3", "", "ok"],
      ["6 wk", "", "warn"],
      ["4", "to reply", "hot"],
      ["Thu Dec 17", "Pat Example", ""],
      ["2 ready", "to link", "warn"],
    ]);
  });

  it("says behind, and warns on a missed promotion", () => {
    const s = full();
    s.social = { ...s.social, view: view({ on_pace: false, missed: 1, week_posted: 5 }) };
    const chips = byId(s);
    expect([chips.week!.note, chips.week!.tone]).toEqual(["behind", "warn"]);
    expect(chips.promoted!.tone).toBe("warn");
    expect(chips.streak!.tone).toBe("ok");
  });

  it("shows a dash, never the last number, for a failed, unloaded or off source", () => {
    const s = full();
    s.social = { ...s.social, error: new Error("down"), commentsError: new Error("down") };
    s.streams = { answer: { off: true } as never, error: null };
    s.shorts = { answer: tracker(3), error: new Error("down") };
    const chips = summaryChips(s);
    expect(chips.every((c) => c.value === DASH && c.tone === "")).toBe(true);
    expect(byId(s).week!.title).toBe("Could not be read");
    expect(byId(s).stream!.title).toBe("Not set up");
    const empty = summaryChips({ social: { view: null, error: null, comments: null, commentsError: null, openComments: null }, streams: { answer: null, error: null }, shorts: { answer: null, error: null } });
    expect(empty.every((c) => c.value === DASH && c.title === "Reading")).toBe(true);
  });

  it("takes the next stream that is still on, by date, and says when none is planned", () => {
    const slots = [slot("2026-12-10", { days: -1 }), slot("2026-12-17", { state: "skipped" }), slot("2026-12-31", { guest: null }), slot("2026-12-24", { state: "no_guest", guest: null })];
    expect(nextStream(slots)?.date).toBe("2026-12-24");
    const s = full();
    s.streams = { answer: list([slot("2026-12-24", { state: "no_guest", guest: null })]), error: null };
    expect([byId(s).stream!.value, byId(s).stream!.note]).toEqual(["Thu Dec 24", "No guest"]);
    s.streams = { answer: list([slot("2026-12-24", { guest: "\u{1F4CC} AE: Robin Sample (She/Her)" })]), error: null };
    expect(byId(s).stream!.note).toBe("Robin Sample");
    s.streams = { answer: list([]), error: null };
    expect([byId(s).stream!.value, byId(s).stream!.note]).toEqual(["None", "planned"]);
  });

  it("is all caught up with nothing to reply", () => {
    const s = full();
    s.social = { ...s.social, comments: comments(0) };
    expect([byId(s).comments!.value, byId(s).comments!.note, byId(s).comments!.tone]).toEqual(["0", "all caught up", ""]);
  });
});

describe("the line", () => {
  it("redraws as each source arrives, as text, with the Comments chip as the one button", () => {
    const host = document.createElement("div");
    document.body.append(host);
    const stop = mountSummary(host);
    expect(host.getAttribute("role")).toBe("group");
    expect(host.getAttribute("aria-label")).toBe("Social summary");
    expect([...host.querySelectorAll(".soc-sum-v")].map((v) => v.textContent)).toEqual(Array(6).fill(DASH));
    // No action on a dash.
    expect(host.querySelector("button")).toBeNull();
    const open = vi.fn();
    const s = full();
    setSummarySocial({ ...s.social, openComments: open });
    setSummaryStreams(s.streams);
    setSummaryShorts(s.shorts);
    expect([...host.querySelectorAll(".soc-sum-v")].map((v) => v.textContent)).toEqual(["3 of 5", "2 of 3", "6 wk", "4", "Thu Dec 17", "2 ready"]);
    expect(host.querySelector('[data-chip="week"]')!.classList.contains("is-ok")).toBe(true);
    const buttons = host.querySelectorAll("button");
    expect(buttons).toHaveLength(1);
    const button = buttons[0]!;
    expect(button.dataset.chip).toBe("comments");
    button.focus();
    button.click();
    expect(open).toHaveBeenCalledWith(button);
    // A redraw keeps the focus on the chip.
    setSummaryShorts({ answer: tracker(0), error: null });
    expect((document.activeElement as HTMLElement).dataset.chip).toBe("comments");
    expect(host.querySelector('[data-chip="shorts"]')!.classList.contains("is-ok")).toBe(true);
    // A failed read turns that chip to a dash at once.
    setSummaryStreams({ answer: s.streams.answer, error: new Error("down") });
    expect(host.querySelector('[data-chip="stream"] .soc-sum-v')!.textContent).toBe(DASH);
    stop();
    setSummaryShorts({ answer: tracker(9), error: null });
    expect(host.querySelector('[data-chip="shorts"] .soc-sum-v')!.textContent).toBe("0 ready");
  });

  it("draws guest names with markup as text", () => {
    const host = document.createElement("div");
    document.body.append(host);
    mountSummary(host);
    setSummaryStreams({ answer: list([slot("2026-12-17", { guest: '<img src=x onerror="alert(1)">' })]), error: null });
    expect(host.querySelector("img")).toBeNull();
    expect(host.querySelector('[data-chip="stream"] .soc-sum-n')!.textContent).toBe('<img src=x onerror="alert(1)">');
  });
});

describe("a hidden card (round 2 review fixes)", () => {
  it("says Card hidden on the dash of a chip whose card the person hid, and redraws when it is hidden", () => {
    const host = document.createElement("div");
    document.body.append(host);
    const stop = mountSummary(host);
    const titleOf = (chip: string) => host.querySelector<HTMLElement>(`[data-chip="${chip}"]`)?.title;
    expect(titleOf("stream")).toBe("Reading");
    setHidden(["livestreams", "shorts_related"]);
    expect(titleOf("stream")).toBe("Card hidden");
    expect(titleOf("shorts")).toBe("Card hidden");
    expect(titleOf("week")).toBe("Reading");
    stop();
  });
});
