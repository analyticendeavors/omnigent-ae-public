// "Your posts" (2026-12-22, social/yourPosts.ts): what is in the list, in which words and order, and the button with
// its panel. How a post opened from it goes back is in socialStage.test.ts. All data is invented.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SocialSlot, SocialView } from "../src/api";
import { DRAFT_POLL_MS } from "../src/social/postText";
import { mountYourPosts, yourCount, type YourPosts, yourPosts, type YourPostsState, yourStatus } from "../src/social/yourPosts";
import css from "../src/style.css?raw";

const NOW = Date.parse("2026-12-23T04:00:00Z");
const ago = (minutes: number) => new Date(NOW - minutes * 60_000).toISOString();
const request = (state: string, over = {}) => ({ topic: "Asked words", instructions: "", visual: "mix", refs: [], state, requested_at: ago(5), claimed_at: null, delivered_at: null, error: null, ...over });
const slot = (id: string, over: Record<string, unknown> = {}): SocialSlot =>
  ({ id, kind: "own", platform: "linkedin", channel: "ae", due: "2026-12-26T17:00:00Z", state: "planned", title: `Post ${id}`, has_draft: false, skippable: true, asked: null, ...over }) as unknown as SocialSlot;
const asked = (minutes: number, topic = "Bake flat bread") => ({ at: ago(minutes), topic });
const ready = (id: string, minutes: number, over = {}) => slot(id, { has_draft: true, draft_preview: `Text ${id}`, asked: asked(minutes, `Topic ${id}`), ...over });
const names = (slots: SocialSlot[]) => yourPosts(slots, "all").map((p) => p.name);

describe("the posts in the list", () => {
  it("says where each stands: the box's work first, then posted, a text, a failure, and else no text", () => {
    const say = (over: Record<string, unknown>) => yourStatus(slot("a", over));
    expect(["queued", "claimed"].map((state) => say({ draft_request: request(state) }))).toEqual(["drafting", "drafting"]);
    expect(say({ has_draft: true, draft_request: request("queued") })).toBe("drafting");
    expect(say({ state: "posted", has_draft: true })).toBe("posted");
    expect(say({ state: "posted", draft_request: request("failed", { error: "down" }) })).toBe("posted");
    expect(say({ has_draft: true, draft_request: request("failed", { error: "down" }) })).toBe("ready");
    expect(["failed", "expired"].map((state) => say({ draft_request: request(state, { error: "down" }) }))).toEqual(["failed", "failed"]);
    expect(say({})).toBe("none");
    expect(say({ draft_request: request("failed", { error: "You cancelled this draft" }) })).toBe("none");
  });

  it("puts the newest ask first, and own posts never asked for after them by due time", () => {
    const rows = [
      slot("late", { due: "2026-12-30T17:00:00Z", draft_preview: "Written later", has_draft: true }),
      ready("old", 90),
      slot("soon", { due: "2026-12-24T17:00:00Z", draft_preview: "Written soon", has_draft: true }),
      ready("new", 3),
    ];
    expect(names(rows)).toEqual(["Topic new", "Topic old", "Written soon", "Written later"]);
  });

  it("holds what was asked for of every kind, and leaves out the week's own posts and skipped ones", () => {
    const rows = [
      slot("fill", { kind: "tool", asked: asked(1), title: "A jar tool" }), slot("week", { kind: "tool" }),
      slot("gone", { state: "skipped", asked: asked(1) }), slot("own"), slot("hc", { channel: "hc" }),
    ];
    expect(yourPosts(rows, "all").map((p) => p.slot.id)).toEqual(["fill", "own", "hc"]);
    expect(yourPosts(rows, "hc").map((p) => p.slot.id)).toEqual(["hc"]);
  });

  it("reads the day's request from an older server, which sends no note of the ask", () => {
    const old = (id: string, over: Record<string, unknown>) => slot(id, { kind: "short", asked: undefined, ...over });
    const rows = [
      old("a", { draft_request: request("claimed") }), old("b", { draft_request: request("failed", { error: "You cancelled this draft" }) }), old("c", {}),
      old("d", { kind: "own", has_draft: true, draft_preview: "\u{1D5D9}\u{1D5F6}\u{1D5FF}\u{1D600}\u{1D601} line\nSecond" }),
    ];
    expect(yourPosts(rows, "all").map((p) => [p.slot.id, p.name])).toEqual([["a", "Asked words"], ["d", "First line"]]);
  });

  it("counts what is being drafted, failed or ready, not what is posted or has no text", () => {
    const rows = [slot("a", { draft_request: request("queued") }), slot("b", { draft_request: request("failed", { error: "x" }) }), ready("c", 1), slot("d", { state: "posted" }), slot("e")];
    expect(yourCount(yourPosts(rows, "all"))).toBe(3);
  });
});

describe("the button and its panel", () => {
  let host: HTMLElement;
  let yours: YourPosts;
  const open = vi.fn();
  const refresh = vi.fn();
  const q = (sel: string) => host.querySelector<HTMLElement>(sel);
  const button = () => q(".st-yp-b")!;
  const panel = () => q(".st-yp-pop")!;
  const rows = () => [...panel().querySelectorAll<HTMLElement>(".st-yp-c")];
  const ids = () => rows().map((n) => n.dataset.slot);
  const draw = (slots: SocialSlot[], over: Partial<YourPostsState> = {}, view = {}) =>
    yours.draw({ view: { slots, rules: { tz: "America/Los_Angeles" }, ...view } as unknown as SocialView, filter: "all", composing: false, ...over });
  const many = (n: number) => Array.from({ length: n }, (_, i) => ready(`r${i}`, i + 1));

  beforeEach(() => {
    vi.useFakeTimers({ now: NOW, toFake: ["Date", "setTimeout", "clearTimeout"] });
    open.mockClear();
    refresh.mockClear();
    const stage = document.createElement("section");
    host = document.createElement("div");
    stage.append(host);
    document.body.append(stage);
    yours = mountYourPosts(host, { context: null, open, refresh });
  });
  afterEach(() => {
    yours.destroy();
    document.body.replaceChildren();
    vi.useRealTimers();
  });

  it("shows the count, says it, and says whether the list is open", () => {
    draw(many(2));
    expect([q(".st-yp-n")!.textContent, q(".st-yp-n")!.hidden, button().getAttribute("aria-label")]).toEqual(["2", false, "Your posts, 2 being drafted, failed or ready"]);
    expect([button().getAttribute("aria-expanded"), panel().hidden]).toEqual(["false", true]);
    button().click();
    expect([button().getAttribute("aria-expanded"), panel().hidden]).toEqual(["true", false]);
    draw([]);
    expect([q(".st-yp-n")!.hidden, button().getAttribute("aria-label")]).toEqual([true, "Your posts"]);
  });

  it("shows a post's words, status and time, the failed one in red and the drafted one with a spinner", () => {
    draw([
      slot("a", { asked: asked(1, "Sharpen a knife"), draft_request: request("claimed", { claimed_at: "2026-12-23T03:57:00Z" }) }),
      slot("b", { asked: asked(2, "Three soups"), draft_request: request("failed", { error: "down" }) }),
      ready("c", 3),
    ]);
    button().click();
    expect(rows().map((n) => [n.querySelector(".st-yp-t")!.textContent, n.querySelector(".st-yp-s")!.textContent])).toEqual([
      ["Sharpen a knife", "Drafting now started 7:57\u00a0PM"], ["Three soups", "Failed Sat Dec 26, 9:00\u00a0AM"], ["Topic c", "Ready Sat Dec 26, 9:00\u00a0AM"],
    ]);
    expect(rows().map((n) => !!n.querySelector(".is-wait"))).toEqual([true, false, false]);
    // No picture: the kind's icon stands in its place.
    expect(rows().every((n) => n.querySelector(".st-yp-p svg"))).toBe(true);
    expect(css).toMatch(/\.st-yp-s\.is-failed \{ color: var\(--err\); \}/);
    expect(css).toMatch(/\.st-yp-t \{[^}]*-webkit-line-clamp: 2/);
  });

  it("has three rows until See all, then every one in its group, and three again the next time", () => {
    draw([...many(4), slot("p", { state: "posted", posted: { at: ago(600) }, asked: asked(700) }), slot("f", { asked: asked(800), draft_request: request("failed", { error: "x" }) })]);
    button().click();
    expect(ids()).toEqual(["r0", "r1", "r2"]);
    const all = q(".st-yp-all")!;
    expect([all.textContent, all.getAttribute("aria-expanded")]).toEqual(["See all", "false"]);
    all.focus();
    panel().scrollTop = 90;
    all.click();
    expect([...panel().querySelectorAll("h3")].map((n) => n.textContent)).toEqual(["Being drafted", "Ready to post", "Posted"]);
    expect(ids()).toEqual(["f", "r0", "r1", "r2", "r3", "p"]);
    // Show fewer is far below: the first row has the focus, at the top of the list.
    expect([document.activeElement, panel().scrollTop, all.textContent, all.getAttribute("aria-expanded")]).toEqual([rows()[0], 0, "Show fewer", "true"]);
    all.click();
    expect([document.activeElement, all.textContent, ids()]).toEqual([all, "See all", ["r0", "r1", "r2"]]);
    all.click();
    button().click();
    button().click();
    expect(ids()).toEqual(["r0", "r1", "r2"]);
  });

  it("says when the list is empty, and offers no See all for three or fewer", () => {
    draw([]);
    button().click();
    expect(panel().textContent).toBe("Nothing yet. A post you ask for shows here.");
    draw(many(1));
    expect([ids(), q(".st-yp-all")]).toEqual([["r0"], null]);
  });

  it("says when the cut reached this list: no other post is in the answer", () => {
    draw(many(1), {}, { truncated: true });
    button().click();
    expect(q(".st-yp-cut")!.textContent).toContain("not complete");
    draw([...many(1), slot("week", { kind: "tool" })], {}, { truncated: true });
    expect(q(".st-yp-cut")).toBeNull();
    // The channel switch says nothing about the cut.
    draw([slot("hc", { channel: "hc" }), ...many(1)], { filter: "hc" }, { truncated: true });
    expect(q(".st-yp-cut")).not.toBeNull();
    draw(many(1), {}, { truncated: false });
    expect(q(".st-yp-cut")).toBeNull();
  });

  it("stays open and unfolded over a new read, with the same rows and the focus on the same post", () => {
    draw(many(6));
    button().click();
    q(".st-yp-all")!.click();
    const third = rows()[2]!;
    third.focus();
    draw([ready("fresh", 0), ...many(6)]);
    expect([panel().hidden, rows().length, document.activeElement === third, third.isConnected]).toEqual([false, 7, true, true]);
    // Its words change: a new row, and the focus is on it.
    draw(many(6).map((s) => (s.id === "r2" ? ready("r2", 3, { state: "posted", posted: { at: ago(1) } }) : s)));
    expect((document.activeElement as HTMLElement).dataset.slot).toBe("r2");
    draw(many(2));
    expect(panel().contains(document.activeElement)).toBe(true);
  });

  it("closes on Escape with the focus back on the button, and closes before a row opens its post", () => {
    draw(many(3));
    button().click();
    rows()[1]!.focus();
    rows()[1]!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect([panel().hidden, document.activeElement]).toEqual([true, button()]);
    button().click();
    open.mockImplementationOnce(() => expect(panel().hidden).toBe(true));
    rows()[1]!.click();
    expect(open.mock.calls).toEqual([["r1"]]);
  });

  it("closes when the button moves to the other pane", () => {
    draw(many(3));
    button().click();
    const list = document.createElement("nav");
    document.body.append(list);
    list.append(host);
    draw(many(3));
    expect(panel().hidden).toBe(true);
  });

  it("ends above the window's end, and the list scrolls inside", () => {
    draw(many(12));
    button().click();
    expect(panel().style.maxHeight).toBe(`${window.innerHeight - 12}px`);
    expect(css).toMatch(/\.st-yp-pop \{[^}]*overflow-y: auto/);
  });

  it("reads again while the box drafts one, with the list closed too, and stops after", () => {
    const busy = [slot("a", { asked: asked(1), draft_request: request("queued") })];
    draw(busy);
    vi.advanceTimersByTime(DRAFT_POLL_MS - 1);
    expect(refresh).not.toHaveBeenCalled();
    draw(busy); // a redraw meanwhile does not put the read off
    vi.advanceTimersByTime(1);
    expect(refresh).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(DRAFT_POLL_MS);
    expect(refresh).toHaveBeenCalledTimes(2);
    draw([ready("a", 1)]);
    vi.advanceTimersByTime(DRAFT_POLL_MS * 3);
    expect(refresh).toHaveBeenCalledTimes(2);
    draw(busy);
    yours.destroy();
    vi.advanceTimersByTime(DRAFT_POLL_MS * 3);
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  it("leaves the reading to New post for the posts New post watches, and reads for the others", () => {
    const watched = [slot("a", { asked: asked(1), draft_request: request("queued") })];
    draw(watched, { composing: true });
    vi.advanceTimersByTime(DRAFT_POLL_MS * 2);
    expect(refresh).not.toHaveBeenCalled();
    draw([slot("a", { asked: asked(1), has_draft: true, draft_request: request("queued") })], { composing: true }); // Draft again: New post has no card for it
    vi.advanceTimersByTime(DRAFT_POLL_MS);
    expect(refresh).toHaveBeenCalledTimes(1);
  });
});
