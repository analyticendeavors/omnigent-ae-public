// The blog posts row of Needs you (2026-12-31): its words, its counts, its button, and the page's real way to the
// Videos place. Every name here is invented.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../src/api", async (actual) => ({ ...(await actual<object>()), fetchLivestreams: async () => ({ off: true }) }));

import type { AttentionItem, AttentionOverview } from "../src/api";
import { activateAttention, attentionSection, deactivateAttention } from "../src/attention";
import { resetAttention, setAttention, setRereader } from "../src/attentionStore";
import { areaCounts, buildAreas, unreadAreas } from "../src/needsModel";
import { metaOf, statusOf, titleOf } from "../src/needsCards";
import { createNeedsTable } from "../src/needsTable";
import { areaBand, openOnSocial } from "../src/overviewBand";
import { mountSocialTab, REVIEW_POLL_MS } from "../src/social/tab";
import { resetSummary } from "../src/socialSummary";
import { DOMAINS } from "../src/tiles";
import type { VideosAdapter } from "../src/videos/adapter";
import type { Answer, VideoRow } from "../src/videos/model";
import { item, overview } from "./attentionFixtures";

const NOW = Date.parse("2026-12-31T20:00:00Z");
const blog = (over: Partial<AttentionItem> = {}): AttentionItem =>
  item("videos:blog", { source: "videos", kind: "blog-post", tone: "review", title: "Approve the blog post", meta: "AE · How to fold towels", url: "", actions: ["dismiss"], count: 1, slug: "fold-towels", ...over });
const three = (): AttentionItem => blog({ title: "Approve 3 blog posts", meta: "AE · Next: How to fold towels", count: 3, slug: undefined });
const social = DOMAINS.find((domain) => domain.id === "social")!;
const flush = async () => {
  for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
};

let stops: Array<() => void> = [];
beforeEach(() => document.body.replaceChildren());
afterEach(() => {
  for (const stop of stops) stop();
  stops = [];
  resetAttention();
  resetSummary();
});

describe("the blog posts row", () => {
  it("is one item of the Social area, however many posts it stands for", () => {
    for (const row of [blog(), three()]) {
      setAttention(overview([row], { sources: ["videos"] }));
      expect(areaCounts("social")).toEqual({ urgent: 0, review: 1 });
      expect(buildAreas([row])).toMatchObject([{ id: "social", review: 1, urgent: 0 }]);
    }
    setAttention(overview([blog({ tone: "urgent" })], { sources: ["videos"] }));
    expect(areaCounts("social")).toEqual({ urgent: 1, review: 0 });
    setAttention(overview([], { sources: ["videos"] }));
    expect(areaCounts("social")).toEqual({ urgent: 0, review: 0 });
  });

  it("says To approve and the post's title on the Overview", () => {
    const row = blog();
    expect([titleOf(row), statusOf(row).words, metaOf(row, "", "To approve")]).toEqual(["Approve the blog post", "To approve", "AE · How to fold towels"]);
    expect(metaOf(three(), "", "To approve")).toBe("AE · Next: How to fold towels");
  });

  it("is not read, never nothing waits, after a failed read", () => {
    setAttention(overview([], { sources: ["videos"], unknown: ["Blog posts could not be read"] }));
    expect([...unreadAreas()]).toEqual(["social"]);
    const band = areaBand(social, [], ["videos"], { openTab: vi.fn(), hasTab: () => true, openSource: vi.fn() });
    expect(band.querySelector(".is-unread")!.textContent).toContain("Blog posts could not be read");
  });

  it("has Review as its one button in the list, and says where to go on a page with no Social tab", async () => {
    const openSocial = vi.fn(() => true);
    const answer: AttentionOverview = overview([blog()], { sources: ["videos"] });
    const context = { view: "fabric", server: { request: vi.fn(async () => ({ ok: true, status: 200, body: answer })) }, navigation: {} } as unknown as ExtensionContext;
    const table = createNeedsTable({ openTab: vi.fn(), openCard: vi.fn(), hasTab: () => true, openSocial, measure: () => 1000 });
    const node = attentionSection();
    document.body.append(node);
    activateAttention(context, node, { waiting: false, table: table.hooks });
    stops.push(deactivateAttention);
    await flush();
    const button = () => node.querySelector<HTMLButtonElement>('[data-focus="videos:blog:review-blog"]')!;
    expect(button().textContent).toBe("Review post");
    expect(button().classList.contains("nt-primary") && button().hasAttribute("data-primary")).toBe(true);
    button().click();
    expect(openSocial).toHaveBeenCalledWith(expect.objectContaining({ slug: "fold-towels" }));
    openSocial.mockReturnValue(false);
    button().click();
    await flush();
    expect(node.textContent).toContain("Open the Social tab to review this post.");
  });
});

describe("the way from the row to the Videos place", () => {
  const post = (slug: string, over: Partial<VideoRow> = {}): VideoRow => ({
    slug, video: "abcDEF12345", channel: "ae", title: `Title of ${slug}`, kind: "video", status: "draft", date: "2027-01-19", publish_at: "2027-01-19T14:00:00Z",
    credits: ["Ada Sample"], ai_voice: false, approvable: true, hold: null, page_url: null, pictures: {}, rev: 3, answer: null, waiting: true, ...over,
  });
  const given = (state: Answer["state"]): Partial<VideoRow> => ({
    rev: state === "failed" ? 5 : 4,
    waiting: state === "failed",
    answer: { id: "a_1", answer: "publish", credits: [], ai_voice: false, when: "video", by: "reid", by_name: "Ada", at: "2026-12-31T19:00:00Z", state },
  });
  async function mount(rows: VideoRow[], answer: VideosAdapter["answer"] = vi.fn()): Promise<HTMLElement> {
    const adapter: VideosAdapter = {
      other: "Steve", list: async () => ({ videos: [...rows] }), read: async (slug) => rows.find((row) => row.slug === slug)!, answer, picture: async () => "blob:x",
      describe: String, conflict: () => null, status: () => null,
    };
    const panel = document.createElement("div");
    const host = document.createElement("div");
    panel.append(host);
    document.body.append(panel);
    stops.push(mountSocialTab(host, { context: null, needs: document.createElement("div"), board: document.createElement("div"), now: () => NOW, readReviews: async () => [], videos: adapter }));
    await flush();
    return panel;
  }
  /** The text of the post on screen, or null. */
  const openPost = (panel: HTMLElement) => panel.querySelector(".vp-h b")?.closest("[hidden]") === null ? panel.querySelector(".vp")!.lastElementChild!.textContent : null;

  it("opens the one post, also when the tab is on the other channel", async () => {
    const panel = await mount([post("fold-towels"), post("out", { status: "live", waiting: false })]);
    panel.querySelector<HTMLElement>('[data-open="filter:hc"]')!.click();
    openOnSocial(panel, "videos", blog());
    expect(openPost(panel)).toContain("Title of fold-towels");
  });

  it("opens the Videos place when several wait, or when the post was answered meanwhile", async () => {
    const panel = await mount([post("a"), post("b"), post("c")]);
    for (const row of [three(), blog({ slug: "gone" })]) {
      panel.querySelector<HTMLElement>('[data-open="place:posts"]')!.click();
      openOnSocial(panel, "videos", row);
      expect(panel.querySelector('[data-open="place:videos"]')!.getAttribute("aria-current")).toBe("page");
      expect(openPost(panel)).toBeNull();
    }
  });

  it("shows both channels when several wait and the tab is on the other one", async () => {
    const panel = await mount([post("a"), post("b"), post("c")]);
    panel.querySelector<HTMLElement>('[data-open="filter:hc"]')!.click();
    openOnSocial(panel, "videos", three());
    expect(panel.querySelector('[data-open="filter:all"]')!.getAttribute("aria-pressed")).toBe("true");
    expect(panel.querySelector('[data-open="place:videos"]')!.getAttribute("aria-current")).toBe("page");
  });

  it("reads Needs you again when a post is answered, and again when that answer failed", async () => {
    const reread = vi.fn();
    setRereader(reread);
    stops.push(() => setRereader(null));
    const rows = [post("fold-towels")];
    let poll = (): void => undefined;
    const every = vi.spyOn(globalThis, "setInterval").mockImplementation(((run: () => void, ms: number) => {
      if (ms === REVIEW_POLL_MS) poll = run;
      return 0;
    }) as never);
    stops.push(() => every.mockRestore());
    const panel = await mount(rows, async () => (rows[0] = post("fold-towels", given("queued"))));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    stops.push(() => vi.useRealTimers());
    await vi.advanceTimersByTimeAsync(1000);
    expect(reread).not.toHaveBeenCalled();
    openOnSocial(panel, "videos", blog());
    [...panel.querySelectorAll<HTMLButtonElement>(".vp button")].find((node) => node.textContent!.startsWith("Approve for"))!.click();
    await vi.advanceTimersByTimeAsync(1000);
    expect(reread).toHaveBeenCalledTimes(1);
    rows[0] = post("fold-towels", given("failed"));
    poll();
    await vi.advanceTimersByTimeAsync(1000);
    expect(reread).toHaveBeenCalledTimes(2);
  });
});
