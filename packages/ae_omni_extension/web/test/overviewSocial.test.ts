// A press on the Overview's Social band against the tab's real controls (2026-12-23). All data is invented.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const selected = vi.hoisted(() => vi.fn());
vi.mock("../src/shorts/card", async (actual) => ({ ...(await actual<object>()), selectEpisode: selected }));
vi.mock("../src/shortsReview/admin", () => ({ adminReviewAdapter: () => ({ surface: "admin", read: () => new Promise(() => undefined) }) }));
vi.mock("../src/api", async (actual) => ({ ...(await actual<object>()), fetchLivestreams: async () => ({ off: true }) }));

import { openOnSocial } from "../src/overviewBand";
import { mountShortsHost } from "../src/shortsReview/host";
import { openShortsReview } from "../src/shortsReview/nav";
import { mountSocialTab } from "../src/social/tab";
import { resetSummary, setSummaryShorts, setSummarySocial, setSummaryStreams } from "../src/socialSummary";
import { item } from "./attentionFixtures";

const NOW = Date.parse("2026-12-19T18:13:00Z");
const post = (id: string, due: string, state = "posted") => ({ id, kind: "short", platform: "linkedin", channel: "ae", due, state, title: id, has_draft: true, skippable: true, draft_preview: id });
const episode = (id: string, shorts: string[]) => ({ id, channel: "ae", title: id, public: true, shorts: shorts.map((short) => ({ id: short, title: short, status: "ready", privacy: "public" })) });
const view = {
  rules: { tz: "America/Los_Angeles" },
  score: { week_posted: 0, week_target: 3, on_time_pct: null, streak: 0, first_week: false, on_pace: true, promoted: 0, promoted_of: 0, missed: 0 },
  // Posted last month, and on a day so full that the calendar folds it away.
  slots: [post("old", "2026-11-24T17:00:00Z"), ...["a", "b", "c", "d", "e"].map((id) => post(id, "2026-12-15T17:00:00Z")), post("folded", "2026-12-15T18:00:00Z")],
  uploads_meta: {},
  gaps: {},
};

let host: HTMLElement;
let panel: HTMLElement;
let stops: Array<() => void> = [];
const pressed: string[] = [];

beforeEach(() => {
  pressed.length = 0;
  setSummarySocial({ view, error: null, comments: null, commentsError: null, openComments: () => undefined, mountStage: () => undefined } as never);
  setSummaryStreams({ answer: { read_at: null, stale: false, error: null, site_url: null, slots: [] } as never, error: null });
  setSummaryShorts({ answer: { episodes: [episode("ep1", ["s1"]), episode("ep2", ["t1", "t2", "t3", "t4", "t5"]), episode("ep3", ["u1"])] } as never, error: null });
  panel = document.createElement("div");
  host = document.createElement("div");
  panel.append(host);
  document.body.append(panel);
  panel.addEventListener("click", (event) => pressed.push((event.target as Element).closest<HTMLElement>("[data-open]")?.dataset.open ?? ""), true);
  stops = [mountSocialTab(host, { context: null, needs: document.createElement("div"), board: document.createElement("div"), now: () => NOW, readReviews: async () => [] })];
});
afterEach(() => {
  for (const stop of stops) stop();
  panel.remove();
  resetSummary();
  selected.mockClear();
});

const studio = (id: string) => item(`studio:${id}`, { source: "studio", kind: "studio-link" });
const dbx = (slot: string) => item("social:dbx:v1", { source: "social", kind: "dbx-live", dbx_slot: slot });

describe("an Overview press on the Social tab's own controls", () => {
  it("opens a public episode by its Short that is ready to link", () => {
    openOnSocial(panel, "studio", studio("ep1"));
    expect(pressed).toContain("link:s1");
    expect(selected).toHaveBeenCalledWith("ep1");
  });

  it("opens the asked episode when the list is too short to name any of its Shorts", () => {
    openOnSocial(panel, "studio", studio("ep3"));
    expect(pressed.at(-1)).toBe("place:shorts");
    expect(selected).toHaveBeenLastCalledWith("ep3");
  });

  it("opens a posted post from an earlier month, and one folded into a full day", () => {
    openOnSocial(panel, "social", dbx("old"));
    expect(pressed.at(-1)).toBe("post:old");
    openOnSocial(panel, "social", dbx("folded"));
    expect(pressed.at(-1)).toBe("post:folded");
  });

  it("leaves an open Shorts review first, and stays on it while it holds unsaved text", () => {
    stops.push(mountShortsHost({ context: {} as never, panel, showTab: () => true }));
    openShortsReview("abcDEF12345");
    const review = panel.querySelector<HTMLElement>(".srv")!;
    const area = document.createElement("textarea");
    area.value = "not saved";
    review.append(area);
    openOnSocial(panel, "studio", studio("ep1"));
    expect(review.isConnected).toBe(true);
    expect(host.hidden).toBe(true);
    expect(document.activeElement).toBe(area);
    expect(pressed).not.toContain("link:s1");

    area.value = "";
    openOnSocial(panel, "studio", studio("ep1"));
    expect(review.isConnected).toBe(false);
    expect(host.hidden).toBe(false);
    expect(pressed).toContain("link:s1");
  });
});
