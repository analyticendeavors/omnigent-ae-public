// The channel report in Stats (2026-12-31): numbers against the usual week, the channel filter, and the whole text, which
// is read in parts only when it is opened. Every number and idea here is invented.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DetailsAdapter } from "../src/videos/detailsAdmin";
import { createReport, type ReportView } from "../src/videos/report";
import { type Report, reportOf, reportWords, tilesOf } from "../src/videos/reportModel";

const report = (over: Partial<Report> = {}): Report => ({
  date: "2026-12-23", next: "2027-01-13", part: 1, parts: 2, text: "## Week\n\n<img src=x> **bo",
  channels: { ae: { views: 3044, hours: 120.2, subs: -14, gained: 15, lost: 29, usual: { views: 3142.3, hours: 174 }, ideas: ["Fold <b>more</b>"] }, hc: { views: 1728, hours: 81, subs: -12, gained: 9, lost: 21, usual: { views: 2618, hours: 117, subs: -31 }, ideas: ["Iron"] } },
  ...over,
});
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

describe("the numbers", () => {
  it("stand against the usual week", () => {
    const { ae, hc } = report().channels;
    expect(tilesOf(ae!).map((tile) => [tile.value, tile.label, tile.note, tile.tone])).toEqual([["3,044", "views", "3% under the usual week", ""], ["120 h", "watched", "31% under", "down"], ["-14", "subscribers", "15 came, 29 left", "down"]]);
    expect(tilesOf(hc!).map((tile) => [tile.note, tile.tone])).toEqual([["34% under the usual week", "down"], ["31% under", "down"], ["better than the usual -31", "up"]]);
    expect(tilesOf({ views: 120, usual: { views: 100 } })[0]).toMatchObject({ note: "20% over the usual week", tone: "up" });
  });
  it("colour the subscribers only when far from the usual week", () => {
    const of = (subs: number, usual: number) => tilesOf({ subs, gained: 1, lost: 2, usual: { subs: usual } })[0]!;
    expect([of(-12, -14), of(-16, -14), of(1, 0), of(55, 50), of(104, 100)].map((tile) => tile.tone)).toEqual(["up", "down", "", "up", ""]);
    expect([of(2, 0).note, of(40, 50).note, of(-13, -14).note]).toEqual(["better than the usual 0", "under the usual 50", "1 came, 2 left"]);
    expect(tilesOf({ subs: 9 })[0]!.tone).toBe("");
  });
  it("are left out where the report has none", () => {
    expect(tilesOf({ ideas: ["x"], views: null })).toEqual([]);
    expect(tilesOf({ hours: 5 })).toEqual([{ value: "5 h", label: "watched", note: "", tone: "" }]);
    expect(reportWords(report({ next: null }))).toBe("Week to Dec 23");
    expect(reportOf({ date: null, dates: [] })).toBeNull();
  });
});

describe("the report", () => {
  const read = vi.fn<DetailsAdapter["report"]>();
  let view: ReportView;
  const texts = (query: string) => [...view.root.querySelectorAll(query)].map((node) => node.textContent);
  const fold = () => view.root.querySelector<HTMLButtonElement>(".vc-fold")!;
  beforeEach(() => {
    read.mockReset().mockImplementation(async (_date, part = 1) => report(part === 2 ? { part: 2, text: "ld** end" } : {}));
    view = createReport({ report: read } as unknown as DetailsAdapter, vi.fn());
    document.body.replaceChildren(view.root);
  });
  afterEach(() => view.stop());

  it("follows the channel filter, and shows ideas as text", async () => {
    view.show(true, "all", "The other channel");
    await tick();
    expect([view.root.hidden, texts("h4")]).toEqual([false, ["AEAnalytic Endeavors", "HCThe other channel"]]);
    expect(texts("ol li")).toEqual(["Fold <b>more</b>", "Iron"]);
    view.show(true, "hc");
    expect(texts("ol li")).toEqual(["Iron"]);
    view.show(false, "hc");
    expect(view.root.hidden).toBe(true);
  });
  it("is not there without a report", async () => {
    read.mockResolvedValue(null);
    view.show(true, "all");
    await tick();
    expect(view.root.hidden).toBe(true);
  });
  it("reads every part of the text once, when it is opened, and builds it from text", async () => {
    view.show(true, "all");
    await tick();
    expect(read.mock.calls).toEqual([[]]);
    fold().click();
    await tick();
    expect(read.mock.calls.slice(1)).toEqual([["2026-12-23", 1], ["2026-12-23", 2]]);
    expect(view.root.querySelector(".cr-w")!.textContent).toContain("<img src=x> bold end");
    expect(view.root.querySelector(".cr-w img")).toBeNull();
    view.poll();
    await tick();
    expect(read).toHaveBeenCalledTimes(4);
    fold().click();
    fold().click();
    await tick();
    expect(read).toHaveBeenCalledTimes(6);
  });
  it("reads the text again when a report of the same day was corrected", async () => {
    view.show(true, "all");
    await tick();
    fold().click();
    await tick();
    read.mockImplementation(async (_date, part = 1) => report(part === 2 ? { part: 2, text: "new** words" } : { next: "2027-01-20" }));
    view.poll();
    await tick();
    expect(view.root.querySelector(".cr-w")!.textContent).toContain("new words");
  });
  it("says that the report is old while later reads fail", async () => {
    view.show(true, "all");
    await tick();
    read.mockRejectedValueOnce(new Error("down"));
    view.poll();
    await tick();
    expect(view.root.querySelector("[role=status]:not([hidden])")!.textContent).toMatch(/^Could not read it again, this is from \w{3} \d+, \d+:\d\d\s[AP]M\.$/);
    expect(texts("ol li")).toHaveLength(2);
    view.poll();
    await tick();
    expect(view.root.querySelector("[role=status]:not([hidden])")).toBeNull();
  });
  it("offers another try when a part does not come", async () => {
    view.show(true, "all");
    await tick();
    read.mockRejectedValueOnce(new Error("down"));
    fold().click();
    await tick();
    expect(view.root.querySelector("[role=alert]")!.textContent).toContain("could not be read");
    view.root.querySelector<HTMLButtonElement>(".cr-w .vp-lnk")!.click();
    await tick();
    expect(view.root.querySelector(".cr-w")!.textContent).toContain("bold end");
  });
});
