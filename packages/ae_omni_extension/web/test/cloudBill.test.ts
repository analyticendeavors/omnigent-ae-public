import { describe, expect, it } from "vitest";
import type { AzureView, CostTarget, DatabricksOverview, DatabricksSpend } from "../src/api";
import { azureSection, azureTile } from "../src/azure";
import { bandCard, CARD_SETTINGS_EVENT } from "../src/board";
import { agoText, type AzureSide, billWords, type CreditSide, creditBox, monthChart, monthLine, monthSentence, publishAzure, publishCredit, startBill, stopBill } from "../src/cloudBill";
import { creditTile, databricksStrip } from "../src/databricks";
import spendCss from "../src/spendBands.css?raw";
import styleCss from "../src/style.css?raw";

const NOW = Date.parse("2026-12-23T20:00:00Z");
const day = (n: number, cost: number, month = "2026-12") => ({ date: `${month}-${String(n).padStart(2, "0")}`, cost });
const view = (month: Partial<AzureView["month"]> = {}, daily = [day(3, 10), day(4, 20), day(5, 30)]): AzureView => ({
  currency: "USD",
  month: { spent: 100, pace: 200, lastMonth: 80, through: "2026-12-05", ...month },
  daily,
  subscriptions: [],
  services: [{ name: "Demo service", cost: 60 }, { name: "Other", cost: 5 }],
  flags: [],
});
const spend = (extra: Partial<DatabricksSpend> = {}) =>
  ({ status: "ok", message: null, readAt: new Date(NOW - 3_600_000).toISOString(), asOf: null, monthUsd: 5, totalUsd: 10, creditUsd: 200, cadence: "once", creditStart: "2026-08-19", creditEnd: "2027-08-19", warehouseId: null, note: null, ...extra }) as unknown as DatabricksSpend;
const azure = (extra: Partial<AzureSide> = {}): AzureSide => ({ view: view(), configured: true, adminOnly: false, note: null, error: null, asOf: NOW - 60_000, ...extra });
const credit = (extra: Partial<DatabricksSpend> = {}): CreditSide => ({ spend: spend(extra), configured: true, adminOnly: false, error: null, at: NOW });
const target = (status: CostTarget["status"]) => ({ id: "t", name: "Cap", enabled: true, status, scope: { kind: "subscription", name: "demo-shop" } }) as unknown as CostTarget;
const fine = { rules: [target("ok")], error: null };

describe("the month's line", () => {
  it("draws the days before the list starts as one piece, and invents none", () => {
    const line = monthLine(view(), NOW);
    expect(line.points).toEqual([[0, 0], [2, 40], [3, 50], [4, 70], [5, 100]]);
    expect(line.passed).toBe(5);
    expect(monthSentence(view(), line)).toBe("Passed last month's total on Dec 5. Most of it is Demo service, $60 of $100; next Other $5.00.");
    const calm = view({ lastMonth: 900, pace: 200 });
    expect(monthSentence(calm, monthLine(calm, NOW))).toBe("Has not passed last month's total. Biggest: Demo service $60, Other $5.00.");
  });
  it("leaves out the days of the month before", () => {
    const early = view({ spent: 10, through: "2026-12-01" }, [day(29, 50, "2026-11"), day(30, 50, "2026-11"), day(1, 10)]);
    expect(monthLine(early, NOW).points).toEqual([[0, 0], [1, 10]]);
  });
  it("has a calm picture without last month, without a pace, with one day and with nothing yet", () => {
    const alone = view({ lastMonth: 0, pace: null });
    expect(monthSentence(alone, monthLine(alone, NOW))).toContain("No last month to compare with.");
    const chart = monthChart(alone, monthLine(alone, NOW), 640);
    expect(chart.querySelector(".cb-last, .cb-pace")).toBeNull();
    const empty = view({ spent: 0, pace: null, through: null }, []);
    const line = monthLine(empty, NOW);
    expect(line.points).toEqual([]);
    expect(monthSentence(empty, line)).toBe("No cost posted yet this month.");
    expect(monthChart(empty, line, 300).querySelector(".cb-line")).toBeNull();
    expect(monthSentence(view({ lastMonth: 30 }), monthLine(view({ lastMonth: 30 }), NOW))).toContain("before Dec 3");
  });
  it("says in words what it draws", () => {
    expect(monthChart(view(), monthLine(view(), NOW), 300).getAttribute("aria-label")).toBe(
      "Running total in Azure, Dec 1 to Dec 31. $100 so far. At this pace $200 by the end. Last month $80.",
    );
  });
});

describe("a total that is short, late or not there", () => {
  const sub = (name: string, extra: object = {}) => ({ id: name, name, spent: 10, currency: "USD", counted: true, read: true, error: null, ...extra });
  const draw = (side: AzureSide) => {
    document.body.innerHTML = '<section class="admin-card"><span class="band-st"></span><div class="cb"><div class="cb-two"><div class="cb-azure"></div><div class="cb-dbx"></div></div></div></section>';
    startBill(document.querySelector<HTMLElement>(".cb")!);
    publishAzure(side);
    const text = document.querySelector(".cb-azure")!.textContent!;
    const chart = document.querySelector(".cb-chart");
    stopBill();
    return { text, chart };
  };

  it("says how many subscriptions the total holds, and draws no pace and no comparison from it", () => {
    const part = { ...view({ lastMonth: 900 }), subscriptions: [sub("a"), sub("b", { read: false }), sub("c", { read: false, error: "x" })] };
    const { text, chart } = draw(azure({ view: part }));
    expect(text).toContain("1 of 3 subscriptions read, the total is short");
    expect(text).not.toMatch(/on the way to|Has not passed|last month/i);
    expect(chart!.querySelector(".cb-pace, .cb-last")).toBeNull();
    expect(billWords(azure({ view: part }), fine, credit(), NOW)).toMatchObject({ text: "2 subscriptions not read", tone: "warn" });
  });
  it("calls a total that holds the last readings old, not short, and keeps its pace and comparison", () => {
    const kept = { ...view({ lastMonth: 900 }), subscriptions: [sub("a", { error: "x" }), sub("b", { error: "x" })] };
    const { text, chart } = draw(azure({ view: kept }));
    expect(text).toContain("2 of 2 subscriptions not refreshed, the total holds their last reading.");
    expect(text).not.toMatch(/short|0 of 2|no comparison/);
    expect(text).toMatch(/Has not passed last month/);
    expect(chart!.querySelector(".cb-last")).not.toBeNull();
    expect(billWords(azure({ view: kept }), fine, credit(), NOW)).toMatchObject({ text: "2 subscriptions not refreshed", tone: "warn" });
    expect(azureTile(kept, true, false, null)).toMatchObject({ note: "2 not refreshed", health: "attention" });
    const other = { ...kept, subscriptions: [sub("a"), sub("b", { error: "x", counted: false })] };
    expect(draw(azure({ view: other })).text).toContain("1 of 2 subscriptions not refreshed.");
  });
  it("says Not read, never $0, with no subscription read", () => {
    const none = { ...view({ spent: 0, pace: null, through: null }, []), subscriptions: [sub("a", { read: false, spent: 0 })] };
    const { text, chart } = draw(azure({ view: none }));
    expect(text).toContain("Not read");
    expect(text).not.toContain("$0");
    expect(chart).toBeNull();
    expect(azureTile(none, true, false, null)).toMatchObject({ value: "Not read", health: "attention" });
  });
  it("is not green while Azure turns the readings away", () => {
    const side = azure({ rateLimit: { retryAt: null, lastGoodAt: null } as unknown as AzureSide["rateLimit"] });
    expect(billWords(side, fine, credit(), NOW)).toMatchObject({ text: "Azure is rate limiting", tone: "warn" });
    expect(draw(side).text).toContain("rate limiting");
  });
  it("names the credit it does not know, and is green without a Databricks side", () => {
    const unknown = (extra: Partial<CreditSide>): CreditSide => ({ ...credit(), ...extra });
    for (const side of [unknown({ spend: null }), unknown({ spend: null, at: 0 }), credit({ totalUsd: null, readAt: null })]) {
      const words = billWords(azure(), fine, side, NOW);
      expect(words.text).toBe("Targets fine, credit not read");
      expect(words.tone).not.toBe("ok");
    }
    expect(billWords(azure(), fine, null, NOW).tone).toBe("ok");
    expect(billWords(azure(), fine, unknown({ spend: null, configured: false }), NOW).tone).toBe("ok");
    expect(billWords(null, fine, unknown({ spend: null }), NOW).text).toBe("Credit not read");
  });
  it("draws the calm picture on days the server filled with zeros", () => {
    const first = view({ spent: 0, pace: null, through: null }, [day(30, 50, "2026-11"), day(1, 0), day(2, 0), day(3, 0)]);
    const at = Date.parse("2026-12-03T20:00:00Z");
    expect(monthLine(first, at).points).toEqual([]);
    expect(monthSentence(first, monthLine(first, at))).toBe("No cost posted yet this month.");
  });
  it("says it once, and never as $0.00, while nothing is posted", () => {
    const { text } = draw(azure({ view: view({ spent: 0, pace: null, through: null }, []) }));
    expect(text).toContain("Nothing yet in Azure this month");
    expect(text).not.toContain("$0.00 in Azure");
    expect(text).not.toContain("No cost posted yet");
  });
  it("counts Read today by the calendar day", () => {
    const morning = new Date(2026, 11, 23, 9).getTime();
    expect(agoText(new Date(2026, 11, 22, 23).getTime(), morning)).toBe("Read Dec 22, 1 day ago");
    expect(agoText(new Date(2026, 11, 23, 1).getTime(), morning)).toBe("Read today");
    expect(agoText(new Date(2026, 11, 20, 23).getTime(), morning)).toBe("Read Dec 20, 3 days ago");
  });
  it("drops the credit's green dot after one failed read, here and on the Overview", () => {
    const dot = (failed: boolean) => (creditBox(spend(), NOW, failed)[0] as HTMLElement).dataset.tone;
    expect(dot(false)).toBe("ok");
    expect(dot(true)).toBe("warn");
    const now = Date.now();
    const data = (readAt: number) => ({ configured: true, warehouses: [], spend: spend({ readAt: new Date(readAt).toISOString() }) }) as unknown as DatabricksOverview;
    expect(creditTile(data(now)).health).toBe("ok");
    expect(creditTile(data(now), new Error("x")).health).toBe("attention");
    expect(creditTile(data(now - 3 * 86_400_000)).health).toBe("attention");
    expect(billWords(azure(), fine, { ...credit(), error: new Error("x"), at: NOW - 60_000 }, NOW).tone).toBe("warn");
  });
});

describe("the rules of a phone", () => {
  it("puts a sideways phone's band names on top, and lets a target's name take two lines", () => {
    const sideways = spendCss.slice(spendCss.indexOf("(max-width: 859px)"));
    const band = bandCard("azure", "Cloud bill", document.createElementNS("http://www.w3.org/2000/svg", "svg"), []).querySelector(".band")!;
    const selector = /^\s*(\.band:is\([^{]+\)) \{\s*grid-template-columns: minmax\(0, 1fr\);/m.exec(sideways)![1]!;
    expect(band.matches(selector)).toBe(true);
    const name = /\.azure-target-name \{[^}]*\}/.exec(styleCss)![0];
    expect(name).toContain("-webkit-line-clamp: 2");
    expect(name).not.toContain("nowrap");
  });
});

describe("the gears", () => {
  it("opens the settings of the card that shows, and with both a way to each", () => {
    const body = azureSection(databricksStrip());
    const band = bandCard("azure", "Cloud bill", document.createElementNS("http://www.w3.org/2000/svg", "svg"), [body]);
    document.body.replaceChildren(band);
    const asked: unknown[] = [];
    band.addEventListener(CARD_SETTINGS_EVENT, (event) => asked.push((event as CustomEvent).detail));
    const press = () => band.querySelectorAll<HTMLElement>(".admin-gear:not([hidden])").forEach((gear) => gear.click());
    startBill(body);
    publishAzure(azure());
    publishCredit(credit());
    press();
    expect(asked.splice(0)).toEqual(["azure", "credit"]);
    publishAzure(azure({ view: null, configured: false }));
    press();
    expect(asked).toEqual(["credit"]);
    expect(band.querySelector(".admin-gear")!.getAttribute("aria-label")).toBe("Settings for Databricks credit");
    stopBill();
  });
});

describe("the band's words", () => {
  it("names a passed target, then the credit, then an old reading, else says fine", () => {
    const over = { rules: [target("over")], error: null };
    expect(billWords(azure(), over, credit({ totalUsd: 190 }), NOW)).toMatchObject({ text: "demo-shop over its target", tone: "err" });
    expect(billWords(azure(), fine, credit({ totalUsd: 190 }), NOW)).toMatchObject({ text: "Databricks credit runs low", tone: "warn" });
    expect(billWords(azure(), fine, credit({ readAt: "2026-12-04T00:00:00Z" }), NOW).text).toBe("Databricks reading is old");
    expect(billWords(azure(), fine, credit(), NOW)).toEqual({ text: "Every target is fine", tone: "ok" });
  });
  it("is never fine when a side failed or is not read", () => {
    const bad = new Error("x");
    expect(billWords(azure({ view: null, error: bad }), fine, credit(), NOW).tone).toBe("warn");
    expect(billWords(azure({ error: bad, asOf: NOW - 600_000 }), fine, credit(), NOW).text).toMatch(/^Not refreshed since/);
    expect(billWords(azure(), { rules: null, error: bad }, credit(), NOW).tone).toBe("warn");
    expect(billWords(azure(), fine, credit({ status: "error" }), NOW).text).toBe("Databricks could not be read");
    expect(billWords(azure(), { rules: [target("cannot-evaluate")], error: null }, credit(), NOW).tone).toBe("warn");
  });
});
