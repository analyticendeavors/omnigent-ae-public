// Needs you on the Social tab (2026-12-11, round 2, the approved v5-a mockup): the Social posts and YouTube
// Studio groups start closed there. Since the Overview summary board (PR 874) every area tab follows one rule:
// each source starts closed on a page load and a person's open holds for the visit (needsTable.ts, visitOpen).
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AttentionOverview } from "../src/api";
import { activateAttention, attentionSection, deactivateAttention, resetAttentionSeen } from "../src/attention";
import { resetAttention } from "../src/attentionStore";
import { resetFolds } from "../src/fold";
import { resetAdmins, resetAssignedView } from "../src/needsAssign";
import { resetSelection } from "../src/needsSelect";
import { createNeedsTable } from "../src/needsTable";
import { resetTiles } from "../src/tiles";
import { item, overview } from "./attentionFixtures";

vi.mock("../src/boxHealth", () => ({ openCleanup: vi.fn(() => true) }));

const flush = () => vi.advanceTimersByTimeAsync(0);
const q = (node: ParentNode, sel: string) => node.querySelector<HTMLElement>(sel);

let table = createNeedsTable({ openTab: vi.fn(), openCard: vi.fn(), hasTab: () => true });

async function mount(list: AttentionOverview): Promise<HTMLElement> {
  const request = vi.fn(async ({ path }: { method: string; path: string }) =>
    path === "/v1/ae/attention" ? { ok: true, status: 200, body: list } : { ok: false, status: 500, body: { error: { code: "x", message: path } } },
  );
  const context = {
    view: "fabric",
    server: { request },
    navigation: { openSession: vi.fn(), openExternal: vi.fn(), openPage: vi.fn() },
  } as unknown as ExtensionContext;
  table = createNeedsTable({ openTab: vi.fn(), openCard: vi.fn(), hasTab: () => true, measure: () => 1000 });
  const node = attentionSection();
  document.getElementById("root")?.appendChild(node);
  activateAttention(context, node, { waiting: false, table: table.hooks });
  await flush();
  return node;
}

beforeEach(() => {
  resetTiles();
  resetAttention();
  resetFolds();
  resetAttentionSeen();
  resetSelection();
  resetAdmins();
  resetAssignedView();
  window.localStorage.clear();
  delete (window as { matchMedia?: unknown }).matchMedia;
  document.body.replaceChildren();
  const root = document.createElement("div");
  root.id = "root";
  document.body.appendChild(root);
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(new Date("2026-11-16T18:00:00Z"));
});

afterEach(() => {
  deactivateAttention();
  vi.useRealTimers();
});

const social = (n: number) =>
  item(`social:p${n}`, { source: "social", kind: "post-overdue", tone: "review", title: `Post number ${n}`, meta: "due today", url: "", slot: `p${n}`, actions: ["dismiss"] });
const studio = () =>
  item("studio:fakeEpis001", { source: "studio", kind: "studio-link", tone: "review", title: "4 Shorts ready to link", meta: "AE", url: "", prompt: "Fake prompt.", count: 4, actions: ["dismiss"] });
const git = (n: number) => item(`g${n}`, { kind: "pr-review", tone: "review" });
const list = () => overview([social(1), social(2), studio(), git(1), git(2)], { sources: ["git", "social", "studio"] });
const line = (node: HTMLElement, source: string) => q(node, `.nt-source[data-source="${source}"] .nt-grp-btn`)!;

describe("Needs you on the Social tab", () => {
  it("starts the Social posts and YouTube Studio groups closed there", async () => {
    const node = await mount(list());
    table.setArea("social");
    await flush();
    expect(line(node, "social").getAttribute("aria-expanded")).toBe("false");
    expect(line(node, "studio").getAttribute("aria-expanded")).toBe("false");
  });

  it("keeps a person's own open for the visit, across a redraw, and starts closed on the next page load", async () => {
    const node = await mount(list());
    table.setArea("social");
    await flush();
    line(node, "social").click();
    await flush();
    expect(line(node, "social").getAttribute("aria-expanded")).toBe("true");
    expect(line(node, "studio").getAttribute("aria-expanded")).toBe("false");
    table.setArea("social");
    await flush();
    expect(line(node, "social").getAttribute("aria-expanded")).toBe("true");
    deactivateAttention();
    document.getElementById("root")!.replaceChildren();
    const again = await mount(list());
    table.setArea("social");
    await flush();
    expect(line(again, "social").getAttribute("aria-expanded")).toBe("false");
    expect(line(again, "studio").getAttribute("aria-expanded")).toBe("false");
  });
});
