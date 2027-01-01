// @vitest-environment jsdom
// The area registry (src/areas.ts), with no area and then with a made-up one. The order of the two blocks matters:
// the second registers after every shared module is loaded, as a late import would.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { createShell, type Shell } from "../src/adminShell";
import { type Area, registerArea } from "../src/areas";
import { fetchAttention } from "../src/api";
import { buildBlocks, deactivateAttention, GROUPS, SOURCE_ORDER } from "../src/attention";
import { resetAttention, setAttention, SOURCE_NAMES } from "../src/attentionStore";
import { adminCard, type CardId, type CardSet } from "../src/board";
import { CARD_TILES, resetCardState, setCards } from "../src/cardState";
import { el } from "../src/dom";
import { AREA_OF, buildAreas, connectedCards, currentConnected, tabsFor } from "../src/needsModel";
import { DOMAINS, resetTiles, setTile } from "../src/tiles";
import { item, overview } from "./attentionFixtures";

vi.mock("@omnigent/extension-sdk", () => ({ defineExtension: vi.fn() }));

const CARDS: CardId[] = ["deploys", "git", "social", "box", "vault", "accounts"];
const unknown = () => item("gadgets:one", { source: "gadgets", kind: "gadget-loose", tone: "urgent", title: "A loose gadget" });
const icon = () => document.createElementNS("http://www.w3.org/2000/svg", "svg");

let host: HTMLElement;
let shell: Shell | null = null;
const q = <T extends HTMLElement = HTMLElement>(sel: string): T => host.querySelector<T>(sel)!;
const tabs = () => [...host.querySelectorAll('[role="tab"]')].map((node) => node.id.replace("as-tab-", ""));
/** Every attribute and word a person can see or hear. */
const shown = () => host.textContent + [...host.querySelectorAll("[title],[aria-label]")].map((n) => `${n.getAttribute("title")} ${n.getAttribute("aria-label")}`).join(" ");
const context = () =>
  ({
    view: "fabric",
    server: { request: vi.fn(async () => ({ ok: false, status: 500, body: {} })) },
    storage: { user: { get: vi.fn(async () => undefined), set: vi.fn(async () => undefined) } },
    navigation: { openExternal: vi.fn() },
  }) as unknown as ExtensionContext;
async function build() {
  const cards = Object.fromEntries(CARDS.map((id) => [id, adminCard(id, id, icon(), [], "body")])) as CardSet;
  shell = createShell({ context: context(), mode: "full", cards, settleMs: 0 });
  host.replaceChildren(shell.main);
  await shell.loadPrefs();
  shell.layout();
}

beforeEach(() => {
  host = el("div", {});
  document.body.replaceChildren(host);
});
afterEach(() => {
  shell?.stop();
  shell = null;
  deactivateAttention();
  resetAttention();
  resetCardState();
  resetTiles();
});

describe("with no area registered", () => {
  it("draws the shell, the board and the rail, with no extra tab and no raw id for an unknown source", async () => {
    await build();
    setAttention(overview([item("g1"), unknown()], { sources: ["git", "gadgets"] }));
    setTile({ id: "git", value: "2", health: "ok" } as Parameters<typeof setTile>[0]);
    expect(tabs()).toEqual(["overview", "ship", "social", "box", "cloud", "money", "activity", "services"].filter((id) => id !== "activity"));
    expect(q(".ob")).not.toBeNull();
    expect(shown()).not.toMatch(/gadget|undefined/);
  });

  it("leaves an unknown source out of the needs model, and its parked rows where they were", async () => {
    expect(buildBlocks([unknown()])).toEqual([]);
    expect(buildAreas([unknown()])).toEqual([]);
    expect(tabsFor(currentConnected()).map((t) => t.id)).not.toContain("gadgets");
    const answer = overview([], { quiet: [unknown()] });
    const stub = { server: { request: vi.fn(async () => ({ ok: true, status: 200, body: answer })) } } as unknown as ExtensionContext;
    const read = await fetchAttention(stub);
    expect([read.quiet?.length, read.parked]).toEqual([1, undefined]);
  });
});

describe("with a made-up area", () => {
  const opened: string[] = [];
  const area: Area = {
    id: "gadgets",
    label: "Gadgets",
    before: "box",
    icon,
    cardIcon: icon,
    areaIcon: icon,
    kinds: [{ kind: "gadget-loose", name: "Loose gadgets", status: "Loose" }],
    servicesLine: "Shown in the Gadgets tab",
    quietLine: "No gadgets",
    loadPrefs: vi.fn(async () => undefined),
    mountTab: (node) => {
      node.append(el("p", { class: "gadget-page" }, "Gadget page"));
      return { open: (one) => void opened.push(one?.id ?? ""), stop: () => undefined };
    },
    bandCells: (items, open) => {
      const cell = el("button", { type: "button", class: "ob-cell gadget-cell" }, `${items.length} gadget`);
      cell.addEventListener("click", () => open?.(items[0]!));
      return { cells: [cell], covered: items.length };
    },
    bandClass: "gadget-cells",
  };
  beforeAll(() => {
    registerArea(area);
    registerArea(area);
  });

  it("takes its place in every shared table, once", () => {
    expect(DOMAINS.map((d) => d.id)).toEqual(["ship", "social", "gadgets", "box", "cloud", "money"]);
    expect(SOURCE_ORDER.at(-1)).toBe("gadgets");
    expect(SOURCE_ORDER.filter((s) => s === "gadgets")).toHaveLength(1);
    expect(SOURCE_NAMES.gadgets).toBe("Gadgets");
    expect(AREA_OF.gadgets).toBe("gadgets");
    expect(CARD_TILES.gadgets).toEqual([]);
    expect(GROUPS.gadgets).toEqual([{ key: "gadget-loose", name: "Loose gadgets", kinds: ["gadget-loose"] }]);
    expect(buildBlocks([unknown()])[0]!.groups[0]!.name).toBe("Loose gadgets");
  });

  it("shows its tab with its own page, band and rows", async () => {
    await build();
    expect(area.loadPrefs).toHaveBeenCalled();
    expect(tabs()).not.toContain("gadgets");
    setAttention(overview([unknown()], { sources: ["gadgets"] }));
    expect(tabs().slice(2, 4)).toEqual(["social", "gadgets"]);
    const band = q('.ob-band[data-area="gadgets"]');
    expect(band.querySelector(".ob-area")!.textContent).toBe("Gadgets");
    expect(band.querySelector(".ob-cells")!.classList.contains("gadget-cells")).toBe(true);
    // Its cards cover everything, so the band ends like any other: on a phone the head has the chevron instead.
    expect([band.querySelector(".ob-end")!.textContent, band.querySelector(".ob-end")!.classList.contains("ob-wide")]).toEqual(["Open tab: Gadgets", true]);
    q(".gadget-cell").click();
    expect(q("#as-tab-gadgets").getAttribute("aria-selected")).toBe("true");
    expect(q("#as-panel-gadgets .gadget-page")).not.toBeNull();
    expect(opened).toEqual(["gadgets:one"]);
  });

  it("says its own words on its Services row", async () => {
    setCards({
      revision: 1, state_ok: true,
      cards: [{ id: "gadgets", name: "Gadgets", group: "gadgets", description: "Loose ones.", sources: ["gadgets"], on: true, default_on: true, changed_by: null, changed_at: null, fields: [] }],
    });
    await build();
    setAttention(overview([], { sources: ["gadgets"] }));
    shell!.show("services");
    expect(q('#as-panel-services [data-card="gadgets"]').textContent).toContain("Shown in the Gadgets tab");
  });

  it("forgets on reset that the server listed it, so a failed first read shows no tab", () => {
    setAttention(overview([], { sources: ["gadgets"] }));
    expect(connectedCards("gadgets")).toEqual(["gadgets"]);
    resetAttention();
    expect(connectedCards("gadgets")).toEqual([]);
  });

  it("takes its parked rows out of the hidden reports", async () => {
    const answer = overview([], { quiet: [unknown()], quiet_total: 3 });
    const stub = { server: { request: vi.fn(async () => ({ ok: true, status: 200, body: answer })) } } as unknown as ExtensionContext;
    const read = await fetchAttention(stub);
    expect([read.quiet, read.quiet_total, read.parked?.length]).toEqual([[], 2, 1]);
  });
});
