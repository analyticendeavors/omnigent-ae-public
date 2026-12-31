// The Shorts review Needs you button (2026-12-19). Every id and title here is made up.
import { afterEach, describe, expect, it, vi } from "vitest";
import { shortsReviewButton } from "../src/needsShorts";
import { setShortsReviewOpener, reviewVideoOf } from "../src/shortsReview/nav";
import { item } from "./attentionFixtures";

const row = () => item("shorts:L1u1lLLrd9s", { source: "shorts", kind: "shorts-review", tone: "review", title: "2 Shorts need you", meta: "AE", url: "" });

describe("the Shorts review row button", () => {
  let off: (() => void) | null = null;
  afterEach(() => {
    off?.();
    off = null;
  });

  it("reads the video from the item id and refuses anything else", () => {
    expect(reviewVideoOf("shorts:L1u1lLLrd9s")).toBe("L1u1lLLrd9s");
    expect(reviewVideoOf("studio:L1u1lLLrd9s")).toBeNull();
    expect(reviewVideoOf("shorts:a b")).toBeNull();
  });

  it("is labelled Review Shorts and opens the stream through the registered opener", () => {
    const opened = vi.fn();
    off = setShortsReviewOpener(opened);
    const button = shortsReviewButton({ root: document.createElement("div") } as never, row(), () => {});
    expect(button.textContent).toBe("Review Shorts");
    expect(button.dataset.focus).toBe("shorts:L1u1lLLrd9s:review-shorts");
    button.click();
    expect(opened).toHaveBeenCalledWith("L1u1lLLrd9s", { at: "first" });
  });

  it("says to open the Social tab when nothing is registered", () => {
    const said: string[] = [];
    shortsReviewButton({} as never, row(), (text) => said.push(text)).click();
    expect(said).toEqual(["Open the Social tab to review these Shorts."]);
  });
});
