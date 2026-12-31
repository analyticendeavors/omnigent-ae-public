// Where the Shorts review opens (2026-12-19): the Needs you row lands on the first Short that needs work, the
// Social tab rail's Review Shorts on the stream's checklist hub.
import { afterEach, describe, expect, it, vi } from "vitest";

const open = vi.fn(async () => undefined);
// The mocked review keeps its exit (the Back button's call) and a focusable control, as the real one has.
const made: { exit: () => void; root: HTMLElement; back: HTMLButtonElement } = {} as never;
vi.mock("../src/shortsReview/view", () => ({
  createReview: (options: { exit: () => void }) => {
    const root = document.createElement("div");
    const back = document.createElement("button");
    root.append(back);
    Object.assign(made, { exit: options.exit, root, back });
    return { root, open, openList: vi.fn(), level: () => "hub", stop: vi.fn() };
  },
}));
vi.mock("../src/shortsReview/admin", () => ({ adminReviewAdapter: () => ({}) }));
vi.mock("../src/api", () => ({ fetchLivestreams: async () => ({ off: true }) }));

const { mountShortsHost } = await import("../src/shortsReview/host");
const { openShortsReview, setShortsReviewOpener } = await import("../src/shortsReview/nav");
const { REVEAL_CARD_EVENT } = await import("../src/cardNav");

describe("shorts review nav", () => {
  it("opens at the first Short that needs work unless the caller asks for the hub", () => {
    const opener = vi.fn();
    const off = setShortsReviewOpener(opener);
    openShortsReview("abcDEF12345");
    expect(opener).toHaveBeenLastCalledWith("abcDEF12345", { at: "first" });
    openShortsReview("abcDEF12345", { at: "hub" });
    expect(opener).toHaveBeenLastCalledWith("abcDEF12345", { at: "hub" });
    off();
  });
});

describe("shorts review host", () => {
  let stop: (() => void) | null = null;
  afterEach(() => {
    stop?.();
    stop = null;
    open.mockClear();
  });

  const mount = () => {
    const panel = document.createElement("div");
    const tab = document.createElement("div");
    const button = document.createElement("button");
    tab.append(button);
    panel.append(tab);
    document.body.append(panel);
    stop = mountShortsHost({ context: {} as never, panel, showTab: () => true });
    return { panel, tab, button };
  };
  const frame = () => new Promise((resolve) => requestAnimationFrame(() => resolve(undefined)));

  it("opens the hub, not the first Short, when asked for the hub", () => {
    mount();
    openShortsReview("abcDEF12345", { at: "hub" });
    expect(open).toHaveBeenCalledWith("abcDEF12345", { deep: false });
  });

  it("keeps the first Short for callers that name no place", () => {
    mount();
    openShortsReview("abcDEF12345");
    expect(open).toHaveBeenCalledWith("abcDEF12345", { deep: true });
  });

  it("puts focus back on the control that opened the review when Back closes it", async () => {
    const { panel, tab, button } = mount();
    button.focus();
    openShortsReview("abcDEF12345", { at: "hub" });
    expect(tab.hidden).toBe(true);
    made.back.focus();
    made.exit();
    expect(tab.hidden).toBe(false);
    await frame();
    expect(document.activeElement).toBe(button);
    panel.remove();
  });

  it("leaves focus alone when something else took it before the next frame", async () => {
    const { panel, tab, button } = mount();
    const other = document.createElement("button");
    tab.append(other);
    button.focus();
    openShortsReview("abcDEF12345", { at: "hub" });
    made.back.focus();
    made.exit();
    other.focus();
    await frame();
    expect(document.activeElement).toBe(other);
    panel.remove();
  });

  it("closes the review before the tab's own Open card handler, and keeps the card's focus and scroll", async () => {
    const { panel, tab, button } = mount();
    const board = document.createElement("div");
    const card = document.createElement("button");
    board.append(card);
    tab.append(board);
    let tabShownForBoard: boolean | null = null;
    board.addEventListener(REVEAL_CARD_EVENT, () => (tabShownForBoard = !tab.hidden));
    button.focus();
    openShortsReview("abcDEF12345");
    expect(tab.hidden).toBe(true);
    card.dispatchEvent(new CustomEvent(REVEAL_CARD_EVENT, { bubbles: true, detail: "x" }));
    expect(tabShownForBoard).toBe(true);
    card.focus();
    await frame();
    expect(document.activeElement).toBe(card);
    panel.remove();
  });

  it("ignores Open card when no review is open", () => {
    const { tab } = mount();
    const card = document.createElement("section");
    tab.append(card);
    card.dispatchEvent(new CustomEvent(REVEAL_CARD_EVENT, { bubbles: true, detail: "x" }));
    expect(tab.hidden).toBe(false);
  });
});
