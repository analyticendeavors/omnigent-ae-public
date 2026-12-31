// The Overview pages that keep their own layout (adminShell.ts): a server with four cards or fewer and the box
// admin's page, and the Done list (activityPanel.ts). These tests began in the wall's file (2026-11-17); the wall's
// own tests went with wall.ts (2026-12-12).
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createShell, type Shell } from "../src/adminShell";
import { loadActivity, resetActivity } from "../src/activityStore";
import { mountDoneList } from "../src/activityPanel";
import { deactivateAttention } from "../src/attention";
import { resetAttention, setAttention } from "../src/attentionStore";
import { adminCard, type CardId, type CardSet } from "../src/board";
import { type CardRow, resetCardState, setCards } from "../src/cardState";
import { resetTiles } from "../src/tiles";
import { item, overview } from "./attentionFixtures";

vi.mock("@omnigent/extension-sdk", () => ({ defineExtension: vi.fn() }));

const ALL: CardId[] = ["deploys", "git", "social", "box", "home-security", "compute", "credit", "azure", "vault", "decision", "accounts", "presets"];
const SVG = () => document.createElementNS("http://www.w3.org/2000/svg", "svg");
const cardsFor = (ids: CardId[]): CardSet =>
  Object.fromEntries(ids.map((id) => [id, adminCard(id, `Title ${id}`, SVG(), [], "body")])) as CardSet;

const row = (id: string, sources: string[] = [], on = true): CardRow => ({
  id, name: id, group: "ship", description: "d", sources, on, default_on: true, changed_by: null, changed_at: null, fields: [],
});

function context() {
  const store: Record<string, unknown> = {};
  return {
    view: "fabric",
    server: { request: vi.fn(async () => ({ ok: false, status: 500, body: { error: { code: "x", message: "none" } } })) },
    storage: { user: { get: vi.fn(async (key: string) => store[key]), set: vi.fn(async (key: string, value: unknown) => void (store[key] = value)) } },
    navigation: { openExternal: vi.fn(), openPage: vi.fn(), openSession: vi.fn() },
  } as unknown as ExtensionContext;
}

let shell: Shell | null = null;
async function build(ids: CardId[] = ALL, width = 0) {
  shell = createShell({ context: context(), mode: "full", cards: cardsFor(ids), settleMs: 0 });
  document.getElementById("root")!.replaceChildren(shell.main);
  await shell.loadPrefs();
  if (width) resize(width);
  shell.layout();
  return shell;
}
/** The admin container's width: jsdom has no layout, so the page reads this and a window resize tells it. */
function resize(width: number) {
  Object.defineProperty(shell?.main ?? document.body, "clientWidth", { configurable: true, get: () => width });
  window.dispatchEvent(new Event("resize"));
}
const q = <T extends HTMLElement = HTMLElement>(sel: string) => document.querySelector<T>(sel);
const qa = (sel: string) => [...document.querySelectorAll<HTMLElement>(sel)];

beforeEach(() => {
  resetTiles();
  resetAttention();
  resetCardState();
  resetActivity();
  document.body.innerHTML = '<div id="root"></div>';
  delete (window as { matchMedia?: unknown }).matchMedia;
});
afterEach(() => {
  shell?.stop();
  shell = null;
  deactivateAttention();
  resetCardState();
  resetActivity();
});

describe("pages that keep their layout", () => {
  it("gives a server with four cards or fewer no wall and no area tabs: the cards sit under the table", async () => {
    await build(["deploys", "git", "box", "vault"], 1500);
    expect(q("[data-wall]")).toBeNull();
    expect(q(".as-wall")).toBeNull();
    expect(q(".as-rail")).not.toBeNull();
    expect(qa("#as-panel-overview .admin-card").map((card) => card.dataset.card)).toEqual(["deploys", "git", "box", "vault"]);
  });

  it("gives the box admin's page no wall", async () => {
    shell = createShell({ context: context(), mode: "box", cards: cardsFor(["box"]), settleMs: 0 });
    document.getElementById("root")!.replaceChildren(shell.main);
    await shell.loadPrefs();
    shell.layout();
    expect(q(".as-wall")).toBeNull();
    expect(q(".as-ov-box")).not.toBeNull();
  });
});

describe("the Done list", () => {
  const DAY = 86_400_000;
  const answer = (items: Array<[string, number]>, fields: object = {}) => ({
    items: items.map(([title, ago], i) => ({
      id: `d${i}`, source: "git" as const, kind: "pr-ready", title, done_at: new Date(Date.now() - ago).toISOString(), first_seen: null,
    })),
    events: [],
    unknown: [],
    read_at: new Date().toISOString(),
    ...fields,
  });
  async function mount(data: unknown, rows: number | "fit" = 6, activity: (() => void) | null = vi.fn()) {
    const request = vi.fn(async () => ({ ok: true, status: 200, body: data }));
    await loadActivity({ server: { request } } as unknown as ExtensionContext, true);
    const host = document.createElement("section");
    document.body.append(host);
    return { host, handle: mountDoneList(host, { openActivity: activity, rows }), activity };
  }
  const rowsOf = (host: HTMLElement) => [...host.querySelectorAll<HTMLElement>(".done-row")].filter((node) => !node.hidden);

  it("lists today first, then earlier days, each row with what it was, its source and when it left", async () => {
    const { host } = await mount(answer([["Merge A", 1000], ["Merge B", 2000], ["Old one", 2 * DAY]]));
    expect([...host.querySelectorAll(".done-day")].map((n) => n.textContent)[0]).toBe("Today");
    expect(rowsOf(host).map((n) => n.querySelector(".act-what")!.textContent)).toEqual(["Merge A", "Merge B", "Old one"]);
    const first = rowsOf(host)[0]!;
    expect(first.querySelector(".act-src")!.textContent).toBe("Git repos");
    expect(first.querySelector(".act-when")!.textContent).toMatch(/^left /);
    expect(host.querySelector("h3")!.textContent).toBe("Done");
    expect(host.textContent).toContain("no longer reported");
  });

  it("opens the Activity tab from its button", async () => {
    const { host, activity } = await mount(answer([["Merge A", 1000]]));
    host.querySelector<HTMLElement>(".done-all")!.click();
    expect(activity).toHaveBeenCalled();
  });

  it("shows 6 rows when stacked", async () => {
    const { host } = await mount(answer(Array.from({ length: 10 }, (_, i) => [`Merge ${i}`, 1000 + i] as [string, number])), 6);
    expect(rowsOf(host).length).toBe(6);
  });

  it("shows only whole rows in a measured block: it hides trailing rows until nothing is cut, and an orphan day label", async () => {
    const { host, handle } = await mount(answer([["A", 1000], ["B", 2000], ["C", 3000], ["Old", 2 * DAY]]), "fit");
    const list = host.querySelector<HTMLElement>(".done-list")!;
    Object.defineProperty(list, "clientHeight", { configurable: true, get: () => 100 });
    // Each visible child (a day label or a row) is 30 px tall.
    Object.defineProperty(list, "scrollHeight", { configurable: true, get: () => [...list.children].filter((n) => !(n as HTMLElement).hidden).length * 30 });
    handle.fit();
    expect(rowsOf(host).map((n) => n.querySelector(".act-what")!.textContent)).toEqual(["A", "B"]);
    // The earlier day has no row left, so its label goes with it.
    const labels = [...list.querySelectorAll<HTMLElement>(".done-day")].filter((n) => !n.hidden);
    expect(labels.map((n) => n.textContent)).toEqual(["Today"]);
    Object.defineProperty(list, "clientHeight", { configurable: true, get: () => 400 });
    handle.fit();
    expect(rowsOf(host).length).toBe(4);
  });

  it("is one short line, not an empty box, when nothing was done in 7 days", async () => {
    const { host } = await mount(answer([]));
    expect(host.classList.contains("is-empty")).toBe(true);
    expect(host.querySelector<HTMLElement>(".done-list")!.hidden).toBe(true);
    expect(host.querySelector<HTMLElement>(".done-h")!.hidden).toBe(true);
    const line = host.querySelector<HTMLElement>(".done-none")!;
    expect(line.hidden).toBe(false);
    expect(line.textContent).toBe("Nothing was done in the last 7 days.");
  });

  it("says the log could not be read rather than showing an empty week", async () => {
    const { host } = await mount(answer([], { unknown: ["The activity log could not be read"] }));
    expect(host.querySelector('[role="status"]')!.textContent).toBe("The activity log could not be read.");
  });

});

describe("fix round 1", () => {
  const four: CardId[] = ["deploys", "git", "box", "vault"];
  const loadedActivity = async () => {
    const request = vi.fn(async () => ({ ok: true, status: 200, body: { items: [], events: [], unknown: [], read_at: new Date().toISOString() } }));
    await loadActivity({ server: { request } } as unknown as ExtensionContext, true);
  };

  it("H1: four cards with the Activity tab loaded keep their page at every width: cards under the table, the rail, no wall, no Done column", async () => {
    for (const width of [1500, 1000, 600]) {
      shell?.stop();
      resetActivity();
      document.body.innerHTML = '<div id="root"></div>';
      await loadedActivity();
      await build(four, width);
      expect(qa('[role="tab"]').map((t) => t.id)).toContain("as-tab-activity");
      expect(qa('[role="tab"]').map((t) => t.id)).not.toContain("as-tab-ship");
      expect(qa("#as-panel-overview .admin-card").map((c) => c.dataset.card), `width ${width}`).toEqual(four);
      expect(q(".as-rail")).not.toBeNull();
      expect(q(".as-wall")).toBeNull();
      expect(q(".as-done")).toBeNull();
      expect(q("[data-wall]")).toBeNull();
    }
  });

  // Fix round 1 (2026-12-11): the width observer and the wall went with the bands; the store subscriptions remain,
  // now the Overview board's, and stop still releases them.
  it("L10: stop releases the store subscriptions", async () => {
    setCards({ revision: 1, state_ok: true, cards: ALL.map((id) => row(id, id === "git" ? ["git"] : [])) });
    await build(ALL, 1500);
    setAttention(overview([item("a")]));
    const summary = () => q("#as-panel-overview .ob-sum")!.textContent;
    const before = summary();
    expect(before).toContain("1 urgent");
    shell!.stop();
    setAttention(overview([item("a"), item("b")]));
    expect(summary()).toBe(before);
    shell = null;
  });

});

describe("the Done list notes and header", () => {
  const items = [{ id: "d0", source: "git", kind: "pr-ready", title: "Merge A", done_at: new Date(Date.now() - 1000).toISOString(), first_seen: null }];
  const serve = (body: unknown) => ({ server: { request: vi.fn(async () => ({ ok: true, status: 200, body })) } }) as unknown as ExtensionContext;

  it("L1: says the newest read failed, and how many done items the answer cut", async () => {
    await loadActivity(serve({ items, events: [], unknown: [], read_at: "x", more_items: 3 }), true);
    const host = document.createElement("section");
    document.body.append(host);
    mountDoneList(host, { openActivity: null, rows: 6 });
    expect(host.querySelector(".done-notes")!.textContent).toContain("3 more done items not shown.");
    const failing = { server: { request: vi.fn(async () => ({ ok: false, status: 500, body: { error: { code: "x", message: "no" } } })) } } as unknown as ExtensionContext;
    await loadActivity(failing, true);
    expect(host.querySelector(".done-notes")!.textContent).toContain("The newest read failed; this is the last answer.");
  });

  it("L2: builds the header once, so the Activity button keeps its focus through a tick", async () => {
    await loadActivity(serve({ items, events: [], unknown: [], read_at: "x" }), true);
    const host = document.createElement("section");
    document.body.append(host);
    mountDoneList(host, { openActivity: () => {}, rows: 6 });
    const button = host.querySelector<HTMLElement>(".done-all")!;
    button.focus();
    await loadActivity(serve({ items, events: [], unknown: [], read_at: "y" }), true);
    expect(host.querySelector(".done-all")).toBe(button);
    expect(document.activeElement).toBe(button);
  });

  it("L3: always keeps the first whole row, however little room there is", async () => {
    await loadActivity(serve({ items: [...items, { ...items[0]!, id: "d1", title: "Merge B" }], events: [], unknown: [], read_at: "x" }), true);
    const host = document.createElement("section");
    document.body.append(host);
    const handle = mountDoneList(host, { openActivity: null, rows: "fit" });
    const list = host.querySelector<HTMLElement>(".done-list")!;
    Object.defineProperty(list, "clientHeight", { configurable: true, get: () => 10 });
    Object.defineProperty(list, "scrollHeight", { configurable: true, get: () => 500 });
    handle.fit();
    const shown = [...list.querySelectorAll<HTMLElement>(".done-row")].filter((n) => !n.hidden);
    expect(shown.length).toBe(1);
  });
});

