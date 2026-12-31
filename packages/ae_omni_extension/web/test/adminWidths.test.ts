// The Admin Center at every width (2026-12-23): how many tabs ask for the two row grid, the Deploys card's
// message on leaving its tab, a finger's targets, and links, which the page's frame cannot open by itself.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createShell, type Shell } from "../src/adminShell";
import { resetAttention } from "../src/attentionStore";
import { adminCard, type CardId, type CardSet } from "../src/board";
import { resetCardState } from "../src/cardState";
import { leaveDeploys } from "../src/deploys";
import homeSecurity from "../src/homeSecurity.ts?raw";
import modelWatch from "../src/modelWatch.ts?raw";
import presets from "../src/presets.ts?raw";
import secrets from "../src/secrets.ts?raw";
import css from "../src/style.css?raw";
import { resetTiles } from "../src/tiles";
import vault from "../src/vault.ts?raw";

vi.mock("@omnigent/extension-sdk", () => ({ defineExtension: vi.fn() }));
vi.mock("../src/deploys", async (original) => ({ ...(await original<typeof import("../src/deploys")>()), leaveDeploys: vi.fn() }));

const SOURCES: Record<string, string> = { homeSecurity, vault, secrets, modelWatch, presets };

let shell: Shell | null = null;
const openExternal = vi.fn(async (_url: string): Promise<void> => {
  throw new Error("not allowed");
});
function build(ids: CardId[]): Shell {
  const cards = Object.fromEntries(
    ids.map((id) => [id, adminCard(id, id, document.createElementNS("http://www.w3.org/2000/svg", "svg"), [], "body")]),
  ) as CardSet;
  const context = {
    view: "fabric",
    server: { request: vi.fn(async () => ({ ok: false, status: 500, body: { error: { code: "x", message: "none" } } })) },
    storage: { user: { get: vi.fn(async () => undefined), set: vi.fn(async () => undefined) } },
    navigation: { openExternal, openPage: vi.fn(), openSession: vi.fn() },
  } as unknown as ExtensionContext;
  shell = createShell({ context, mode: "full", cards, settleMs: 0 });
  document.body.replaceChildren(shell.main);
  shell.layout();
  return shell;
}
const list = () => document.querySelector<HTMLElement>(".as-tabs")!;
const tabs = () => list().querySelectorAll('[role="tab"]').length;

beforeEach(() => {
  resetTiles();
  resetAttention();
  resetCardState();
  vi.clearAllMocks();
});
afterEach(() => {
  shell?.stop();
  shell = null;
});

describe("every tab in sight", () => {
  it.each<[number, CardId[], string | undefined, string]>([
    [2, ["deploys", "box"], undefined, "4"],
    [4, ["deploys", "git", "compute", "vault", "decision"], "few", "4"],
    [5, ["deploys", "git", "box", "compute", "vault"], "few", "3"],
    [6, ["deploys", "git", "box", "compute", "vault", "accounts"], "many", "3"],
    [7, ["deploys", "git", "box", "compute", "vault", "accounts", "social"], "many", "4"],
  ])("lays %i tabs out as their number asks", (count, ids, grid, cols) => {
    build(ids);
    expect(tabs()).toBe(count);
    expect(list().dataset.grid).toBe(grid);
    expect(list().style.getPropertyValue("--as-cols")).toBe(cols);
  });

  it("makes the grid for four or five tabs from 620 px down", () => {
    expect(css).toMatch(/@container admin \(max-width: 620px\) \{\s*\.as-tabs\[data-grid="few"\] \{\s*display: grid;/);
  });
});

describe("a failed hold's message on a small server", () => {
  it("goes when the Overview, which holds the Deploys card there, is left", () => {
    build(["deploys", "box"]);
    expect(document.querySelector("#as-panel-overview .admin-card-deploys")).not.toBeNull();
    document.querySelector<HTMLElement>("#as-tab-services")!.click();
    expect(leaveDeploys).toHaveBeenCalledTimes(1);
  });
});

describe("Key Vault under a finger", () => {
  it("gives the open list's small controls 44 px, on a coarse pointer only", () => {
    const block = /@media \(pointer: coarse\) \{\s*\.vault-search,[\s\S]*?\n\}\n/.exec(css)?.[0] ?? "";
    for (const name of ["search", "chip", "group-head", "set-all", "owner-select"]) expect(block).toContain(`.vault-${name}`);
    expect(block).toMatch(/min-height: 44px/);
    // 20 px inside the border and 12 px each way: 44.
    expect(block).toMatch(/\.vault-owner-btn::after \{\s*content: "";\s*position: absolute;\s*inset: -12px;/);
  });
});

describe("a plain link in the frame", () => {
  it("asks the host, and on a refusal shows the address in its card under the place's name", async () => {
    build(["deploys", "git", "box", "compute", "vault"]);
    const card = document.querySelector<HTMLElement>('.admin-card[data-card="vault"]')!;
    const link = document.createElement("a");
    Object.assign(link, { href: "https://vault.example/key", target: "_blank", textContent: "Edit" });
    link.dataset.place = "Key Vault";
    card.append(link);
    const press = new MouseEvent("click", { bubbles: true, cancelable: true });
    link.dispatchEvent(press);
    await new Promise((done) => setTimeout(done, 0));
    expect(press.defaultPrevented).toBe(true);
    expect(openExternal).toHaveBeenCalledWith("https://vault.example/key");
    expect(card.querySelector(".flash")!.matches(".admin-card > .link-shown")).toBe(true);
    expect(card.querySelector(".flash")!.textContent).toContain("Could not open Key Vault from here (not allowed). Tap and hold to copy: https://vault.example/key");
  });

  it("is named on every link these files draw", () => {
    expect(Object.keys(SOURCES)).toHaveLength(5);
    for (const [file, source] of Object.entries(SOURCES)) {
      const links = source.match(/target: "_blank"/g)?.length ?? 0;
      expect(links, file).toBeGreaterThan(0);
      expect(source.match(/"data-place":/g)?.length, file).toBe(links);
    }
  });
});
