import { describe, expect, it } from "vitest";
import {
  applyChoice,
  dayPlan,
  firstTarget,
  mmss,
  nextClip,
  publishProblems,
  rowSeconds,
  staleState,
  streamSteps,
  studioLink,
  titleProblems,
  watchLink,
} from "../src/shortsReview/model";
import { clip, streamView } from "./fixtures/shortsReview";

const NOW = new Date("2026-12-19T18:00:00Z");

describe("the deep-link target", () => {
  it("lands on the first Short with a low row unticked", () => {
    expect(firstTarget(streamView())).toBe("c07");
  });

  it("lands on a Short with no title once every low row is ticked", () => {
    const view = streamView();
    view.decisions.clips.c07!.speakers_ok = true;
    expect(firstTarget(view)).toBe("c03");
  });

  it("is null when every Short is decided", () => {
    const view = streamView();
    view.decisions.clips.c07!.speakers_ok = true;
    for (const cid of ["c03", "c02"]) view.decisions.clips[cid] = { approved: true, title: "The First Run Is Only the Foundation", speakers_ok: true };
    expect(firstTarget(view)).toBeNull();
  });

  it("skips past a Short the owner skipped", () => {
    expect(nextClip(streamView(), "c07", new Set(["c03"]))).toBe("c02");
  });
});

describe("the stream's steps", () => {
  it("ticks corrections for the owner when none are suggested", () => {
    const captions = streamSteps(streamView()).find((step) => step.id === "captions")!;
    expect(captions).toMatchObject({ done: true, auto: true, tag: "Nothing to do", line: "None suggested", sub: "Ticked for you" });
  });

  it("asks for corrections when there are some", () => {
    const view = streamView();
    view.packet.corrections = { status: "ok", count: 1, changes: [{ start: "0:10", before: "omni gent", after: "OmniGent" }], too_many: false };
    const captions = streamSteps(view).find((step) => step.id === "captions")!;
    expect(captions).toMatchObject({ done: false, auto: false, tag: "To approve" });
  });

  it("says the host needs you once a Short is approved", () => {
    expect(streamSteps(streamView())[0]).toMatchObject({ id: "host", tag: "Needs you", count: "?" });
  });
});

describe("the publish gate", () => {
  it("gives the server's reasons in its words", () => {
    expect(publishProblems(streamView(), null, NOW)).toEqual(["set the host before approving a clip", "c07: tick Who speaks"]);
  });

  it("passes when the host is set and every approved Short is ticked", () => {
    const view = streamView();
    view.decisions.host = "reid";
    view.decisions.clips.c07!.speakers_ok = true;
    expect(publishProblems(view, "2026-12-20", NOW)).toEqual([]);
  });

  it("refuses a date before tomorrow, Pacific time", () => {
    const view = streamView();
    view.decisions.host = "steve";
    view.decisions.clips.c07!.speakers_ok = true;
    expect(publishProblems(view, "2026-12-19", NOW)).toEqual(["the date must be tomorrow or later, Pacific time"]);
  });

  it("names a bad title and nothing approved", () => {
    const view = streamView();
    view.decisions.host = "reid";
    view.decisions.clips.c07 = { approved: true, title: "a title in lower case", speakers_ok: true };
    expect(publishProblems(view, null, NOW)).toEqual(["c07 title is not Title Case (a, title, lower)"]);
    view.decisions.clips = {};
    expect(publishProblems(view, null, NOW)).toEqual(["nothing is approved, so there is nothing to publish"]);
  });

  it("counts titles over 69 characters", () => {
    expect(titleProblems("A".repeat(70))).toContain("is 70 characters; at most 69");
  });
});

describe("links", () => {
  it("sends a Short to Studio's edit page and a stream to its watch page", () => {
    expect(studioLink("AbCdEfGhIjK")).toBe("https://studio.youtube.com/video/AbCdEfGhIjK/edit");
    expect(watchLink("L1u1lLLrd9s")).toBe("https://youtube.com/watch?v=L1u1lLLrd9s");
    expect(studioLink("bad id/../x")).toBeNull();
  });
});

describe("a 409", () => {
  it("carries the current stream to reload", () => {
    const state = streamView({ rev: 9 });
    expect(staleState({ error: "changed", state })?.rev).toBe(9);
    expect(staleState({ error: "changed" })).toBeNull();
  });

  it("applies a choice without touching the original", () => {
    const view = streamView();
    const next = applyChoice(view.decisions, { clip: "c07", speakers_ok: true });
    expect(next.clips.c07!.speakers_ok).toBe(true);
    expect(view.decisions.clips.c07!.speakers_ok).toBe(false);
  });
});

describe("times and the day plan", () => {
  it("places a row at its time inside the Short", () => {
    const c07 = streamView().packet.clips[1]!;
    expect(mmss(rowSeconds(c07, c07.rows[3]!))).toBe("0:12");
    expect(rowSeconds(clip("c09", 1), { row: 1, t: "0:05", line: "", speaker: null, confidence: "low", low: true })).toBe(5);
  });

  it("puts approved Shorts first, one a day", () => {
    const plan = dayPlan(streamView(), "2026-12-20");
    expect(plan.map((slot) => [slot.date, slot.cid, slot.note])).toEqual([
      ["2026-12-20", "c08", "ready"],
      ["2026-12-21", "c07", "needs tick"],
      ["2026-12-22", "c03", "if approved"],
      ["2026-12-23", "c02", "if approved"],
    ]);
  });
});
