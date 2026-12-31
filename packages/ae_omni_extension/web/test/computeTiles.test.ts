// The Compute band's words and tiles (2026-12-23, computeTiles.ts): the plan's table of states, and a redraw
// that leaves an open step and the focus alone.
import { afterEach, describe, expect, it, vi } from "vitest";
import css from "../src/cloudBands.css?raw";

vi.mock("@omnigent/extension-sdk", () => ({ defineExtension: vi.fn() }));

import { computeWords, drawTiles, fillRow, type Machine, type Report, type Source, type Tile } from "../src/computeTiles";
import { button } from "../src/dom";

const machine = (tone: Machine["tone"], word: string, hourlyUsd: number | null = 0.72): Machine => ({ tone, word, hourlyUsd });
const ON = machine("on", "On");
const OFF = machine("off", "Off");
const words = (fabric: Partial<Report>, databricks: Partial<Report> = { state: "none" }) =>
  computeWords(
    new Map<Source, Report>([
      ["fabric", { state: "ok", machines: [], ...fabric }],
      ["databricks", { state: "ok", machines: [], ...databricks }],
    ]),
  );

describe("the band's words", () => {
  it("counts what is on with its price, and leaves the sum out when one price is unknown", () => {
    expect(words({ machines: [ON, OFF] })).toMatchObject({ text: "1 on, $0.72 an hour", tone: "ok" });
    expect(words({ machines: [ON] }, { machines: [machine("on", "On", null)] }).text).toBe("2 on");
    expect(words({ machines: [OFF] }, { machines: [OFF] })).toMatchObject({ text: "All off", tone: "idle" });
    expect(words({ machines: [OFF, machine("busy", "Starting")] }).text).toBe("1 starting");
  });

  it("puts a failed start first, and never calls an unknown state off", () => {
    expect(words({ machines: [ON, machine("failed", "Did not start")] })).toMatchObject({ text: "1 did not start, 1 on", tone: "err" });
    expect(words({ machines: [OFF, machine("unknown", "Not known")] })).toMatchObject({ text: "1 not known", tone: "idle" });
  });

  it("says what could not be read beside what could, and drops the green", () => {
    expect(words({ machines: [ON] }, { state: "failed" })).toMatchObject({ text: "Databricks not read, 1 on", tone: "warn" });
    expect(words({ state: "failed" })).toMatchObject({ text: "Could not be read", tone: "warn" });
    expect(words({ machines: [OFF], partial: true })).toMatchObject({ text: "List not complete", tone: "warn" });
    const old = { text: "Not refreshed since 1:20 PM", tone: "warn" as const };
    expect(words({ machines: [ON], old })).toMatchObject({ text: "Not refreshed since 1:20 PM, 1 was on", tone: "warn" });
    expect(words({ state: "none" })).toMatchObject({ text: "Not set up", tone: "idle" });
    // One list still out: "All off" would be a guess.
    expect(words({ state: "reading" }, { machines: [OFF] }).text).toBe("Reading...");
  });
});

describe("old, unconfirmed and admin only", () => {
  const kept = { ...ON, word: "Was on", stale: true };

  it("counts a kept row apart, without its price, in yellow", () => {
    expect(words({ machines: [ON, kept] })).toMatchObject({ text: "1 on, $0.72 an hour, 1 was on", tone: "warn" });
    expect(words({ machines: [kept] })).toMatchObject({ text: "1 was on", tone: "warn" });
    expect(words({ machines: [{ ...OFF, stale: true }] })).toMatchObject({ text: "1 not refreshed", tone: "warn" });
  });

  it("lets one old source speak for its own machines only", () => {
    const old = { text: "Not refreshed since 1:20 PM", tone: "warn" as const };
    expect(words({ machines: [ON], old }, { state: "ok", machines: [ON] }).text).toBe("Not refreshed since 1:20 PM, 1 on, 1 was on");
  });

  it("says a start that is not confirmed in yellow, and admins only as its own state", () => {
    const unsure = { ...OFF, word: "Start not confirmed", unsure: true };
    expect(words({ machines: [unsure] })).toMatchObject({ text: "1 start not confirmed", tone: "warn" });
    expect(words({ state: "admins" }, { state: "admins" })).toMatchObject({ text: "Admins only", tone: "idle" });
    expect(words({ state: "admins" }, { state: "none" }).text).toBe("Admins only");
  });

  it("never widens or moves a tile for an open step: only the last one fills its row", () => {
    const spans = (open: number[], n: number) => {
      const tiles = Array.from({ length: n }, (_, i) => {
        const tile = document.createElement("div");
        if (open.includes(i)) tile.innerHTML = '<div class="fabric-panel"></div>';
        return tile;
      });
      fillRow(tiles);
      return tiles.map((tile) => tile.style.getPropertyValue("--span2") || "1").join("");
    };
    expect(spans([1], 3)).toBe("112");
    expect(spans([0], 3)).toBe("112");
    expect(spans([2], 4)).toBe("1111");
  });
});

describe("the tiles", () => {
  afterEach(() => document.body.replaceChildren());
  const tile = (key: string, sig: string, line: string, disabled = false): Tile => ({
    key,
    sig,
    line,
    up: null,
    parts: () => {
      const act = button("Go", { onClick: () => {} });
      act.dataset.focusKey = `${key}:go`;
      act.disabled = disabled;
      return {
        kind: "Fabric", name: key, attr: "data-capacity", id: key, tone: "on", word: "On", size: "F4", hourlyUsd: null,
        line, up: null, acts: [act], under: [], tip: key,
      };
    },
  });

  it("keeps the element when only the running time moved", () => {
    const list = document.createElement("div");
    document.body.append(list);
    drawTiles(list, [tile("a", "1", "On for 1 min."), tile("b", "1", "x")]);
    const first = list.children[0];
    drawTiles(list, [tile("a", "1", "On for 2 min."), tile("b", "2", "x")]);
    expect(list.children[0]).toBe(first);
    expect(first?.querySelector(".ct-line")?.textContent).toBe("On for 2 min.");
    expect(first?.querySelector(".ct-unit")?.textContent).toBe("no price given");
  });

  it("puts an open step outside the tile's body, on a row of its own", () => {
    const list = document.createElement("div");
    const panel = document.createElement("div");
    panel.className = "fabric-panel";
    const open = tile("a", "1", "x");
    drawTiles(list, [{ ...open, parts: () => ({ ...open.parts(), under: [panel] }) }]);
    expect([...list.querySelector(".ct")!.children].map((node) => node.className)).toEqual(["ct-body", "fabric-panel"]);
    expect(list.querySelector(".ct-body > .fabric-acts")).not.toBeNull();
  });

  it("shares its two rows with its neighbours, which a size container could not", () => {
    expect(css).toMatch(/container-type: normal;\n  grid-template-rows: subgrid;\n  grid-row: span 2;/);
  });

  it("wraps a long id of a notice inside the tile", () => {
    expect(css).toMatch(/\.ct-body > \.notice \{[^}]*overflow-wrap: anywhere;/);
  });

  it("lets the last tile fill its row, at four and at two across", () => {
    const spans = (n: number) => {
      const tiles = Array.from({ length: n }, () => document.createElement("div"));
      fillRow(tiles);
      return ["--span4", "--span2"].map((name) => tiles.at(-1)!.style.getPropertyValue(name));
    };
    expect([1, 3, 4, 5, 6].map(spans)).toEqual([["4", "2"], ["2", "2"], ["1", "1"], ["4", "2"], ["3", "1"]]);
  });

  it("keeps the focus over a redraw, and hands it to the tile when its button goes", () => {
    const list = document.createElement("div");
    document.body.append(list);
    drawTiles(list, [tile("a", "1", "x"), tile("b", "1", "x")]);
    list.querySelector<HTMLElement>('[data-focus-key="b:go"]')!.focus();
    drawTiles(list, [tile("a", "1", "x"), tile("b", "2", "x")]);
    expect((document.activeElement as HTMLElement).dataset.focusKey).toBe("b:go");
    drawTiles(list, [tile("a", "1", "x"), tile("b", "3", "x", true)]);
    expect((document.activeElement as HTMLElement).dataset.tile).toBe("b");
  });
});
