// The Admin Center's Accounts card (2026-10-21): every signed-in account's
// 5-hour and weekly use. Every call is mocked: the route is
// GET /v1/ae/limits/accounts.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { accountsSection, accountsTile, activateAccounts, deactivateAccounts, POLL_MS } from "../src/accounts";
import type { AccountRow, AccountsAnswer, AccountWindow } from "../src/api";
import { getTile, resetTiles } from "../src/tiles";
import { resetAttention, setAttention } from "../src/attentionStore";
import { item as needItem, overview as needOverview } from "./attentionFixtures";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

type Reply = { ok: boolean; status: number; body: unknown };

const GET = "GET /v1/ae/limits/accounts";
const NOW = Date.parse("2026-10-21T15:00:00Z");
const HOUR = 3_600_000;

function win(id: string, used: number, minutes: number, resetsIn = 2 * HOUR): AccountWindow {
  return {
    id,
    label: id,
    used_percent: used,
    resets_at: new Date(NOW + resetsIn).toISOString(),
    window_minutes: minutes,
  };
}

function row(overrides: Partial<AccountRow> = {}): AccountRow {
  return {
    harness: "claude",
    account: null,
    label: "AE Default",
    plan: "Max",
    five_hour: win("five_hour", 38, 300),
    weekly: win("seven_day", 61, 10080, 3 * 24 * HOUR),
    observed_at: new Date(NOW - 3 * HOUR).toISOString(),
    live_sessions: 2,
    ...overrides,
  };
}

const unread = (label: string, account: string): AccountRow =>
  row({
    account,
    label,
    plan: null,
    five_hour: null,
    weekly: null,
    observed_at: null,
    live_sessions: 0,
  });

const codex = (): AccountRow =>
  row({
    harness: "codex",
    label: "Codex",
    plan: "pro",
    five_hour: win("codex.primary", 12, 300),
    weekly: win("codex.secondary", 92, 10080),
    observed_at: new Date(NOW - 5 * 60_000).toISOString(),
    live_sessions: null,
  });

const answer = (accounts: AccountRow[]): AccountsAnswer => ({
  now: new Date(NOW).toISOString(),
  accounts,
});

const ok = (body: unknown): Reply => ({ ok: true, status: 200, body });
const failed = (code: number, message: string): Reply => ({
  ok: false,
  status: code,
  body: { error: { code: "x", message } },
});

type Call = { method: string; path: string };

function stubContext(replies: Reply[]) {
  const request = vi.fn(async ({ method, path }: Call) => {
    if (`${method} ${path}` !== GET) return failed(500, `unexpected ${method} ${path}`);
    return replies.shift() ?? failed(500, "no reply queued");
  });
  const context = { view: "fabric", server: { request } } as unknown as ExtensionContext;
  return { context, request };
}

const flush = () => vi.advanceTimersByTimeAsync(0);

async function mount(context: ExtensionContext): Promise<HTMLElement> {
  const node = accountsSection();
  document.getElementById("root")?.appendChild(node);
  activateAccounts(context, node);
  await flush();
  return node;
}

const labels = (node: ParentNode) =>
  [...node.querySelectorAll(".at-name")].map((item) => item.textContent);
const notices = (node: ParentNode) =>
  [...node.querySelectorAll(".notice")].map((item) => item.textContent);

beforeEach(() => {
  document.body.replaceChildren();
  const root = document.createElement("div");
  root.id = "root";
  document.body.appendChild(root);
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(NOW);
  resetTiles();
});

afterEach(() => {
  deactivateAccounts();
  resetTiles();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("the tile on the Services tab", () => {
  it("names the accounts without a fresh reading, unless the band's words already do", () => {
    const weekly = win("seven_day", 20, 10080, 3 * 24 * HOUR);
    const fresh = row({ weekly, observed_at: new Date(NOW - 5 * 60_000).toISOString() });
    const old = row({ weekly, observed_at: new Date(NOW - 30 * HOUR).toISOString() });
    const full = row({ observed_at: fresh.observed_at, weekly: { ...weekly, used_percent: 100 } });
    expect(accountsTile([fresh], NOW).also).toBeUndefined();
    expect(accountsTile([full, old, unread("Mine", "m")], NOW).also).toBe("2 without a fresh reading");
    expect(accountsTile([fresh, old], NOW)).toMatchObject({ summary: "1 without a fresh reading" });
    expect(accountsTile([fresh, old], NOW).also).toBeUndefined();
  });
});

describe("the section", () => {
  it("draws the tiles in the server's order and hands the page its tile", async () => {
    const { context } = stubContext([ok(answer([codex(), row(), unread("Mine", "m")]))]);
    const node = await mount(context);
    expect(labels(node)).toEqual(["Codex", "AE Default", "Mine"]);
    expect(getTile("accounts")).toMatchObject({ value: "3", health: "problem", summary: "Codex almost used up" });
  });

  it("reads again every minute and on focus", async () => {
    const { context, request } = stubContext([
      ok(answer([row()])),
      ok(answer([row({ five_hour: win("five_hour", 75, 300) })])),
      ok(answer([row()])),
    ]);
    const node = await mount(context);
    expect(request).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(request).toHaveBeenCalledTimes(2);
    expect(node.querySelector(".at-more")?.textContent).toContain("5 hours: 25% left");
    window.dispatchEvent(new Event("focus"));
    await flush();
    expect(request).toHaveBeenCalledTimes(3);
  });

  it("keeps the last good rows and marks the tile when a read fails", async () => {
    const fresh = row({ observed_at: new Date(Date.now()).toISOString() });
    const { context } = stubContext([ok(answer([fresh])), failed(502, "upstream down")]);
    const node = await mount(context);
    vi.setSystemTime(Date.now() + 1000);
    window.dispatchEvent(new Event("focus"));
    await flush();
    expect(labels(node)).toEqual(["AE Default"]);
    expect(notices(node)).toHaveLength(1);
    expect(notices(node)[0]).toMatch(/^The accounts could not be read/);
    const tile = getTile("accounts");
    expect(tile?.note).toMatch(/last answer$/);
    expect(tile?.health).toBe("attention");
    // The tile itself says it at this draw, not two reads later.
    expect(node.querySelector(".at")?.textContent).toContain("Not refreshed since");
    expect(node.querySelector<HTMLElement>(".at")?.dataset.tone).not.toBe("ok");
  });

  it("does not say the same failure twice", async () => {
    const { context } = stubContext([failed(500, "boom"), failed(500, "boom")]);
    const node = await mount(context);
    const first = node.querySelector(".notice");
    expect(first?.textContent).toMatch(/^The accounts could not be read/);
    window.dispatchEvent(new Event("focus"));
    await flush();
    // Redrawing the alert would make a screen reader announce it again.
    expect(node.querySelector(".notice")).toBe(first);
    expect(getTile("accounts")).toMatchObject({ value: "Unknown", health: "attention" });
  });

  it("says so when no account has signed in", async () => {
    const { context } = stubContext([ok(answer([]))]);
    const node = await mount(context);
    expect(node.querySelector(".accounts-list")?.textContent).toBe("No account has signed in yet.");
  });

  it("stops reading once deactivated", async () => {
    const { context, request } = stubContext([ok(answer([row()])), ok(answer([row()]))]);
    await mount(context);
    deactivateAccounts();
    window.dispatchEvent(new Event("focus"));
    await vi.advanceTimersByTimeAsync(2 * POLL_MS);
    expect(request).toHaveBeenCalledTimes(1);
  });
});


describe("the Needs you link (2026-11-06)", () => {
  afterEach(() => resetAttention());

  it("shows its source's count and follows the panel's reads", async () => {
    resetAttention();
    const { context } = stubContext([ok(answer([row()]))]);
    const node = await mount(context);
    const link = () => node.querySelector(".needs-link");
    expect(link()?.textContent).toBe("Reading Needs you...");
    setAttention(needOverview([needItem("accounts-1", { source: "accounts", kind: "account-full" })]));
    expect(link()?.textContent).toBe("1 in Needs you");
    setAttention(needOverview([]));
    expect(link()?.textContent).toBe("Nothing needs you.");
  });
});
