// The Box tab's bands never read as fine when they are not (2026-12-23): failed polls, answers with less
// in them than usual, keys only partly checked, and focus through a redraw.
import { afterEach, describe, expect, it, vi } from "vitest";
import type { BoxHealthView, HomeSecurityStatus, HostStatus, SecretsStatus } from "../src/api";
import { resetAttention, setAttention } from "../src/attentionStore";
import { bandState, notRefreshed, setBandKeys, setBandState } from "../src/board";
import { summaryNode, updateSummary, worstOf } from "../src/boxHealth";
import { tileViews } from "../src/boxTiles";
import { OPEN_SOURCE_EVENT } from "../src/cardNav";
import { focusedControl, restoreFocus } from "../src/dom";
import { stateWords, pathOf, renderHomeSecurity } from "../src/homeSecurity";
import { hostTile, stateText } from "../src/host";
import { servicesOf } from "../src/secretServices";
import { item, overview } from "./attentionFixtures";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

afterEach(() => resetAttention());

const NOW = Date.parse("2026-12-23T18:00:00Z");

const view = (areas: Array<[string, string, string]>, extra: Record<string, unknown> = {}): BoxHealthView =>
  ({
    state: "ok",
    tone: "green",
    age_s: 60,
    needs: [],
    areas: areas.map(([id, tone, value]) => ({ id, tone, value, title: "", label: id })),
    details: {},
    history: { step_s: 900, end: null },
    actions: [],
    ...extra,
  }) as unknown as BoxHealthView;

const tile = (v: BoxHealthView, id: string) => tileViews(v).find((one) => one.id === id)!;

describe("a band whose reads fail", () => {
  it("stays calm for two polls, then says since when", () => {
    const error = new Error("x");
    expect(notRefreshed(NOW - 120_000, error, 60_000, NOW)).toBeNull();
    expect(notRefreshed(NOW - 130_000, null, 60_000, NOW)).toBeNull();
    expect(notRefreshed(NOW - 130_000, error, 60_000, NOW)).toMatchObject({ tone: "warn", text: expect.stringMatching(/^Not refreshed since /) });
  });
});

describe("the folded line", () => {
  it("adds the keys that need the owner after the box's words", () => {
    const node = bandState();
    const folded = () => node.querySelector(".band-folded")?.textContent;
    setBandState(node, { text: "The disk is almost full", short: "Disk almost full", tone: "err" });
    expect(folded()).toBeUndefined();
    setBandKeys(node, 2);
    expect(folded()).toBe("Disk almost full, 2 keys need you");
    expect(node.hasAttribute("data-keys-only")).toBe(false);
    setBandState(node, { text: "The box is fine", tone: "ok" });
    expect(folded()).toBe("2 keys need you");
    expect(node.hasAttribute("data-keys-only")).toBe(true);
    setBandKeys(node, 0);
    expect(folded()).toBeUndefined();
  });
});

describe("the box's words", () => {
  it("never calls a failed service busy", () => {
    const need = { key: "u", area: "system", tone: "red", text: "A service failed", detail: "", owner: null };
    const v = view([["cpu", "red", ""]], { tone: "red", needs: [need] });
    expect(worstOf(v)).toMatchObject({ text: "1 needs you", title: "A service failed" });
  });
});

describe("tiles with less to go on", () => {
  const offer = { id: "docker_prune", owner: "all", bytes: 2 * 1024 ** 3, count: 1, can_run: false, why_not: "A build is running" };
  const bloat = (tone: string, extra: Record<string, unknown>) => tile(view([["bloat", tone, "3 stale"]], extra), "bloat");

  it("says nothing to clear up only when that is known", () => {
    expect(bloat("green", {}).foot).toBe("Nothing to clear up");
    expect(bloat("amber", {})).toMatchObject({ value: "3 stale", plain: true, foot: "" });
    expect(bloat("green", { details: { cleanup: { enabled: false } } })).toMatchObject({ value: "3 stale", foot: "Clean up is off" });
    expect(bloat("amber", { actions: [offer] })).toMatchObject({ value: "2.0 GB", foot: "Can not run now", title: "A build is running" });
  });

  const mounts = [{ path: "/", size_b: 100, used_b: 50, space_pct: 50, inodes_pct: 1 }];

  it("shows the server's words for a grey area and for a fuller mount off the list", () => {
    const grey = view([["memory", "grey", "not read"]], { details: { memory: { total_b: 9, used_b: 1, used_pct: 11 } } });
    expect(tile(grey, "memory")).toMatchObject({ value: "not read", sub: "", line: null, foot: "" });
    const cut = view([["storage", "red", "/data 96%"]], { details: { mounts } });
    expect(tile(cut, "storage")).toMatchObject({ value: "/data 96%", plain: true });
    expect(tile(view([["storage", "green", "/ 50%"]], { details: { mounts } }), "storage").value).toBe("50%");
  });

  it("says when the day's highest reading was", () => {
    const history = { step_s: 900, end: new Date(NOW).toISOString(), cpu_c: [90, 60, 70] };
    const at = new Date(NOW - 1_800_000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    expect(tile(view([["heat", "green", ""]], { history }), "heat").title).toBe(
      `Highest reading of every 15 minutes, last 24 hours\nHighest 90 at about ${at}`,
    );
  });
});

describe("services", () => {
  const key = (name: string, extra: Record<string, unknown> = {}) => ({ key: name, use: name, present: true, ...extra });
  const said = (optional: unknown[]) =>
    servicesOf({ required: [], optional, missing: [] } as unknown as SecretsStatus, new Date(NOW))[0];

  it("says works only when every present key was checked", () => {
    const ok = { check: "ok", checked_at: new Date(NOW).toISOString() };
    const two = [key("AE_DATABRICKS_CLIENT_ID", ok), key("AE_DATABRICKS_CLIENT_SECRET")];
    expect(said(two)).toMatchObject({ tone: "none", words: "1 of 2 checked today" });
    expect(said([two[0], key("AE_DATABRICKS_CLIENT_SECRET", ok)])).toMatchObject({ tone: "ok", words: "Works, checked today" });
  });

  it("goes by the row's own words for a key it does not know exactly", () => {
    expect(said([key("AE_GITHUB_TOKEN_OTHER")])?.name).toBe("AE_GITHUB_TOKEN_OTHER");
  });
});

describe("the host", () => {
  it("reads a state this page does not know as unknown", () => {
    const state = "upgrading" as HostStatus["state"];
    expect(stateText(state)).toBe("Unknown");
    expect(hostTile({ state, host: null } as HostStatus, null)).toMatchObject({ value: "Unknown", health: "idle" });
  });
});

describe("home security", () => {
  const status = (extra: Partial<HomeSecurityStatus> = {}): HomeSecurityStatus => ({
    reachable: true,
    stale: false,
    lastScan: new Date(NOW).toISOString(),
    alerts: 1,
    firewalla: { api: "up", boxOnline: true, checkedAt: null },
    portalUrl: null,
    link: null,
    readAt: "a",
    ...extra,
  });

  it("draws no green line while the firewall box's state is not known", () => {
    const wall = pathOf(status({ firewalla: { api: "up", boxOnline: null, checkedAt: null } }), null)[1];
    expect(wall).toMatchObject({ words: "Not known", tone: "idle" });
    expect(stateWords(status({ alerts: 0, stale: false, firewalla: { api: "up", boxOnline: null, checkedAt: null } }), null)).toMatchObject({ text: "No alerts, firewall not known", tone: "idle" });
    expect(stateWords(status({ alerts: 0, stale: false }), null)).toMatchObject({ text: "All quiet", tone: "ok" });
  });

  it("offers Look into it only with an item, asks for that item, and ignores a new read time", () => {
    const body = document.createElement("div");
    renderHomeSecurity(body, null, status(), null, NOW);
    expect(body.querySelector(".hs-look")).toBeNull();
    setAttention(overview([item("h9", { source: "home" })]));
    renderHomeSecurity(body, null, status(), null, NOW);
    const look = body.querySelector<HTMLButtonElement>(".hs-look")!;
    const asked: unknown[] = [];
    body.addEventListener(OPEN_SOURCE_EVENT, (event) => {
      asked.push((event as CustomEvent).detail);
      event.preventDefault();
    });
    look.click();
    expect(asked).toEqual([{ source: "home", id: "h9" }]);
    renderHomeSecurity(body, null, status({ readAt: "b" }), null, NOW);
    expect(body.querySelector(".hs-look")).toBe(look);
    // The settings hint is there with every answer.
    expect(body.querySelector(".ae-hint-btn")).not.toBeNull();
  });
});

describe("focus through a redraw", () => {
  it("follows a control's key, not its words or place", () => {
    const wrap = document.createElement("div");
    const make = (keys: string[]) => {
      wrap.replaceChildren(
        ...keys.map((key) => {
          const button = document.createElement("button");
          button.dataset.focusKey = key;
          button.textContent = "Rotate";
          return button;
        }),
      );
      return wrap.querySelectorAll("button");
    };
    document.body.replaceChildren(wrap);
    make(["a", "b"])[1]!.focus();
    const mark = focusedControl(wrap);
    make(["b", "a"]);
    restoreFocus(wrap, mark);
    expect((document.activeElement as HTMLElement).dataset.focusKey).toBe("b");
  });
});

describe("Clean up from the tile", () => {
  it("leaves the focus on Details when the button went while its question was open", () => {
    const offer = { id: "docker_prune", owner: "all", bytes: 1024 ** 3, count: 1, files: 0, can_run: true, label: "Prune", confirm: "Prune?", hint: "", why_not: null };
    const full = view([["bloat", "green", "0 stale"]], { actions: [offer], needs: [] });
    const node = summaryNode(full, () => {});
    document.body.replaceChildren(node);
    const clean = node.querySelector<HTMLButtonElement>(".bh-clean")!;
    clean.focus();
    clean.click();
    updateSummary(node, view([["bloat", "green", "0 stale"]]));
    node.querySelector<HTMLButtonElement>(".bh-ask-close")!.click();
    expect(document.activeElement).toBe(node.querySelector(".bh-details"));
  });
});
