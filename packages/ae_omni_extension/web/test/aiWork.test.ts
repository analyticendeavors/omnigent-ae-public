import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { aiWords, type FamilySide, onOpenChat, type PresetSide, publishFamilies, publishPresets, runCostText, startAiWork, stopAiWork } from "../src/aiWork";
import type { FamilyCostAnswer, PresetRow, PresetsAnswer } from "../src/api";
import { familyTile } from "../src/familyCost";
import { presetsSection, presetsTile } from "../src/presets";
import { resetSpend, setSpendDays } from "../src/spend";
import { registerRefresh } from "../src/tiles";

vi.mock("@omnigent/extension-sdk", () => ({ defineExtension: vi.fn() }));

const preset = (name: string, runs: number, median: number, spent: number) =>
  ({ id: name, name, runs, median_cost: median, median_tokens: median * 1000, total_tokens: spent * 1000, daily: [spent] }) as unknown as PresetRow;
const stamp = () => new Date().toISOString();
const presetSide = (days: number, cost: number, extra: Partial<PresetSide> = {}): PresetSide => ({
  days,
  answer: {
    state: "ready", days, asOf: stamp(), show: "cost", takeaways: [],
    kpis: { runs: 10, families: 2, cost, cost_change_pct: 5, median_wall_s: 600, wall_change_s: 0, raises: 0, step_downs: 0, hung_runs: 0 },
    presets: [preset("Alpha", 8, 2, cost)],
  } as unknown as PresetsAnswer,
  error: null, adminOnly: false, suggestions: null, watch: null, at: Date.now(), ...extra,
});
const chat = (id: string, cost: number, flagged = false) =>
  ({ lead_id: id, title: `Chat ${id}`, host: "", cost_usd: cost, tokens: { input: 1, output: 1, cache_read: 0, total: cost * 10 }, today: { cost_usd: flagged ? 99 : 0, tokens_total: 0 }, by_role: [], sessions: 1, restarts: 0, flagged });
const familySide = (days: number, costs: number[], flagged = false): FamilySide => ({
  days,
  answer: { state: "ready", days, unit_default: "dollars", computed_at: stamp(), families: costs.map((c, i) => chat(String(i), c, flagged && i === 0)), totals: { families: costs.length, cost_usd: 1000, tokens_total: 1, flagged: 0 } } as unknown as FamilyCostAnswer,
  error: null, settings: { unit: "dollars", runaway_tokens: 0, runaway_usd: 25 }, at: Date.now(),
});

let node: HTMLElement;
const text = (selector: string) => node.querySelector(selector)?.textContent ?? "";

beforeEach(() => {
  resetSpend();
  node = presetsSection();
  document.body.replaceChildren(node);
  startAiWork(node);
});
afterEach(() => {
  stopAiWork();
  resetSpend();
});

describe("the AI work band", () => {
  it("keeps the old boxes until both answers of the new window are there", () => {
    publishPresets(presetSide(30, 900));
    publishFamilies(familySide(30, [500]));
    expect(text(".ai-figs")).toContain("$1,000");
    setSpendDays(7);
    publishFamilies(familySide(7, [70]));
    expect(text(".ai-chats")).toContain("$500");
    expect(text(".ai-reading")).toBe("Reading 7 days...");
    // The full list below may show 7 days already: what waits says the days it is of.
    expect(text(".ai-chats h4")).toBe("Biggest chats, 30 days");
    expect(text(".ai-presets h4")).toBe("Presets, 30 days");
    expect(text(".ai-figs .sp-lab")).toBe("Worth, 30 days");
    publishPresets(presetSide(7, 100));
    expect(text(".ai-chats")).toContain("$70");
    expect(text(".ai-chats h4")).toBe("Biggest chats");
    expect(text(".ai-reading")).toBe("");
  });

  it("shows five chats, marks one over its limit in words, and opens the pressed one", () => {
    const open = vi.fn();
    onOpenChat(open);
    publishPresets(presetSide(30, 900));
    publishFamilies(familySide(30, [500, 400, 300, 200, 100, 50], true));
    const rows = [...node.querySelectorAll<HTMLElement>(".ai-chats .ai-row")];
    expect(rows).toHaveLength(5);
    expect(rows[0]!.textContent).toContain("over the limit");
    expect(rows[1]!.textContent).toContain("40%");
    rows[1]!.click();
    expect(open).toHaveBeenCalledWith("1");
    expect(node.querySelector<HTMLElement>(".spend-panel-families")!.closest<HTMLElement>(".sp-more")!.hidden).toBe(false);
  });

  it("leaves a row and its focus alone when a poll brings the same answer", () => {
    publishPresets(presetSide(30, 900));
    publishFamilies(familySide(30, [500]));
    const row = node.querySelector<HTMLElement>(".ai-chats .ai-row")!;
    row.focus();
    publishFamilies(familySide(30, [500]));
    expect(node.querySelector(".ai-chats .ai-row")).toBe(row);
    publishFamilies(familySide(30, [510]));
    expect((document.activeElement as HTMLElement).dataset.lead).toBe("0");
  });

  it("says a side could not be read, and draws no empty row", () => {
    publishPresets({ ...presetSide(30, 1), answer: null, error: new Error("x") });
    publishFamilies(familySide(30, [500]));
    expect(text(".ai-presets")).toContain("could not be read");
    expect(text(".ai-figs")).toContain("RunsCould not be read");
    expect(node.querySelector(".ai-parts")).toBeNull();
  });

  it("takes the total from the chats' own answer, in dollars whatever the unit is", () => {
    const side = familySide(30, [500, 250]);
    side.answer!.totals = { families: 2, cost_usd: 1000, tokens_total: 20_000, flagged: 0 };
    side.settings.unit = "tokens";
    const runs = presetSide(30, 900);
    runs.answer!.show = "tokens";
    runs.answer!.kpis!.tokens = 40;
    runs.answer!.kpis!.tokens_change_pct = 244;
    publishPresets(runs);
    publishFamilies(side);
    expect(text(".ai-fig")).toBe("Worth$1,000at list prices, 20.0K tokens");
    expect(text(".ai-figs")).not.toContain("244");
    // 500 x 10 tokens of 20,000: the share of the total that shows.
    expect(text(".ai-chats .ai-row small")).toBe("25%");
    expect(aiWords({ presets: runs, families: side }, Date.now()).text).toBe("$1,000 in 30 days");
  });

  it("gives the Services row the same one sum as the band, not the preset runs' share beside it", () => {
    const side = familySide(30, [500, 250]);
    side.answer!.totals = { families: 2, cost_usd: 1000, tokens_total: 20_000, flagged: 0 };
    const chats = familyTile(side.answer, null, "tokens", 30);
    const runs = presetsTile(presetSide(30, 900).answer, null, 30);
    expect(chats.summary).toContain(aiWords({ presets: null, families: side }, Date.now()).text);
    expect(chats.summary).not.toContain("tokens");
    expect(runs.summary).toMatch(/^\d+ runs?$/);
  });

  it("names the days of the first figures when the switch moved before the other side was ever there", () => {
    publishFamilies(familySide(30, [500]));
    expect(text(".ai-figs")).not.toContain("30 days");
    setSpendDays(7);
    publishPresets({ ...presetSide(7, 1), answer: null });
    expect(text(".ai-fig")).toContain("Worth, 30 days");
    expect(text(".ai-chats")).toContain("Biggest chats, 30 days");
    expect(text(".ai-reading")).toBe("Reading 7 days...");
    publishFamilies(familySide(7, [70]));
    publishPresets(presetSide(7, 100));
    expect(text(".ai-reading")).toBe("");
    expect(text(".ai-figs")).not.toContain("days");
  });

  it("offers one way on where the read of the other period failed", () => {
    publishPresets(presetSide(30, 900));
    publishFamilies(familySide(30, [500]));
    setSpendDays(7);
    const read = vi.fn();
    registerRefresh("presets", read);
    publishFamilies(familySide(7, [70]));
    publishPresets({ ...presetSide(7, 1), answer: null, error: new Error("x") });
    expect(text(".ai-figs")).not.toContain("Not known");
    const buttons = node.querySelectorAll<HTMLButtonElement>(".ai-figs button");
    expect(buttons).toHaveLength(1);
    buttons[0]!.click();
    buttons[0]!.click();
    expect(read).toHaveBeenCalledTimes(1);
    expect(text(".ai-reading")).toBe("Reading 7 days...");
    publishPresets(presetSide(7, 100));
    expect(text(".ai-reading")).toBe("");
    expect(node.querySelector("[data-again]")).toBeNull();
  });

  it("is not green on an old presets answer, one marked refreshing, or after one failed poll", () => {
    const now = Date.now();
    const families = familySide(30, [500]);
    const old = presetSide(30, 900);
    old.answer!.asOf = new Date(now - 3_600_000).toISOString();
    old.answer!.refreshing = true;
    expect(aiWords({ presets: old, families }, now)).toMatchObject({ tone: "warn", text: expect.stringContaining("Not refreshed since") });
    const failed = presetSide(30, 900, { at: now - 60_000, error: new Error("x") });
    expect(aiWords({ presets: failed, families }, now).tone).toBe("warn");
    expect(aiWords({ presets: presetSide(30, 900), families }, now).tone).toBe("ok");
  });

  it("compares the cost of a run of the two most used presets, the dearer first", () => {
    const rows = [preset("Alpha", 9, 2, 1), preset("Beta", 5, 10.5, 1), preset("Rare", 1, 99, 1)];
    expect(runCostText(rows, false)).toBe("A usual run costs $10.50 with Beta, $2.00 with Alpha.");
    expect(runCostText(rows.slice(0, 1), false)).toBe("A usual run costs $2.00 with Alpha.");
  });
});
