import { describe, expect, it } from "vitest";
import { accountsWords, accountTiles, paceOf, readAccount } from "../src/accountTiles";
import type { AccountRow } from "../src/api";

const NOW = Date.parse("2026-12-23T20:00:00Z");
const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const WEEK = 10_080;
const iso = (at: number) => new Date(at).toISOString();
const row = (used: number, resetIn: number, extra: Partial<AccountRow> = {}): AccountRow => ({
  harness: "claude",
  account: null,
  label: "Main",
  plan: null,
  five_hour: null,
  weekly: { id: "w", label: "Weekly", used_percent: used, resets_at: iso(NOW + resetIn), window_minutes: WEEK },
  credits: null,
  observed_at: iso(NOW - 60_000),
  live_sessions: null,
  ...extra,
});

describe("the pace", () => {
  const reset = NOW + 5 * DAY;
  it("carries what is used on in a straight line to the reset", () => {
    // Two days in: 40% used is a fast week and ends after five days, 20% lasts.
    expect(paceOf(40, reset, WEEK, NOW)).toEqual({ kind: "out", at: NOW - 2 * DAY + 5 * DAY });
    expect(paceOf(20, reset, WEEK, NOW)).toEqual({ kind: "lasts" });
  });
  it("says nothing it cannot know", () => {
    expect(paceOf(0, reset, WEEK, NOW).kind).toBe("early");
    expect(paceOf(30, NOW + 7 * DAY - 23 * HOUR, WEEK, NOW).kind).toBe("early");
    expect(paceOf(30, null, WEEK, NOW).kind).toBe("unknown");
    expect(paceOf(30, reset, null, NOW).kind).toBe("unknown");
    expect(paceOf(100, reset, WEEK, NOW).kind).toBe("over");
  });
});

describe("a tile", () => {
  it("names each state in words with its pace", () => {
    expect(readAccount(row(40, 5 * DAY), NOW)).toMatchObject({ tone: "warn", word: "Fast week", left: 60 });
    expect(readAccount(row(40, 5 * DAY), NOW).pace).toMatch(/^At this pace it runs out \w{3} \d+ [AP]M$/);
    expect(readAccount(row(20, 5 * DAY), NOW)).toMatchObject({ tone: "ok", word: "Room left", pace: "Lasts until the reset at this pace" });
    expect(readAccount(row(99, 5 * DAY), NOW)).toMatchObject({ tone: "err", word: "Almost used up", pace: "1% left until the reset" });
    expect(readAccount(row(100, 5 * DAY), NOW)).toMatchObject({ tone: "err", word: "Used up", pace: "No room until the reset" });
  });
  it("says when an old reading was taken, and nothing about pace", () => {
    const old = readAccount(row(40, 5 * DAY, { observed_at: iso(NOW - 3 * HOUR) }), NOW);
    expect(old).toMatchObject({ tone: "idle", word: "Old reading" });
    expect(old.pace).toMatch(/^Not read since /);
    expect(readAccount(row(40, -HOUR), NOW)).toMatchObject({ word: "Old reading", left: null });
  });
  it("never says 100% left without a weekly window", () => {
    expect(readAccount(row(0, 0, { weekly: null }), NOW)).toMatchObject({ tone: "idle", left: null });
    const node = accountTiles([row(0, 0, { weekly: null, observed_at: null })], NOW)[0]!;
    expect(node.textContent).toContain("Not known");
    expect(node.textContent).not.toContain("100%");
  });
  it("keeps the five hour window, the running chats and the extra usage in its currency", () => {
    const five = { id: "f", label: "5h", used_percent: 95, resets_at: iso(NOW + HOUR), window_minutes: 300 };
    const credits = { enabled: true, used_minor: 4600, limit_minor: 5000, used_percent: 92, currency: "GBP" };
    const tile = readAccount(row(20, 5 * DAY, { five_hour: five, live_sessions: 2, credits }), NOW);
    expect(tile).toMatchObject({ tone: "warn", word: "5 hours almost used up", extra: { text: "£46 of £50", near: true } });
    expect(tile.more.join()).toContain("2 running chats");
  });
});

describe("what is not known", () => {
  const foot = (credits: AccountRow["credits"]) => accountTiles([row(20, 5 * DAY, { credits })], NOW)[0]!.querySelector(".at-foot")!.textContent!;
  const on = { enabled: true, used_minor: 4600, limit_minor: null, used_percent: null, currency: "USD" };
  it("tells extra usage that is off from one nobody knows", () => {
    expect(foot(null)).toBe("Extra usage not known");
    expect(foot({ ...on, enabled: false })).toBe("No extra usage");
    expect(foot({ ...on, used_minor: null })).toBe("Extra usage on, amount not known");
    expect(foot(on)).toBe("Extra usage $46");
  });
  it("shows an amount in a currency the browser does not accept", () => {
    expect(foot({ ...on, currency: "US$" })).toBe("Extra usage US$ 46");
  });
  it("calls an old full reading and a five hour window that has reset old", () => {
    const full = row(100, 5 * DAY, { observed_at: iso(NOW - 3 * HOUR) });
    expect(readAccount(full, NOW)).toMatchObject({ tone: "idle", word: "Old reading" });
    const five = { id: "f", label: "5h", used_percent: 95, resets_at: iso(NOW - HOUR), window_minutes: 300 };
    expect(readAccount(row(0, 0, { weekly: null, five_hour: five }), NOW)).toMatchObject({ tone: "idle", word: "Old reading" });
    expect(readAccount(row(100, -HOUR), NOW)).toMatchObject({ tone: "idle", word: "Old reading" });
  });
  it("says since when after a failed refresh, and is not green", () => {
    const tile = readAccount(row(20, 5 * DAY), NOW, NOW - 60_000);
    expect(tile).toMatchObject({ tone: "idle", word: "Not refreshed", left: 80 });
    expect(tile.pace).toMatch(/^Not refreshed since /);
    expect(readAccount(row(100, 5 * DAY), NOW, NOW - 60_000)).toMatchObject({ tone: "err", word: "Used up" });
    const only = row(0, 0, { weekly: null, five_hour: { id: "f", label: "5h", used_percent: 10, resets_at: iso(NOW + HOUR), window_minutes: 300 } });
    expect(readAccount(only, NOW).tone).toBe("ok");
    const late = readAccount(only, NOW, NOW - 60_000);
    expect(late).toMatchObject({ tone: "idle", word: "Not refreshed" });
    expect(late.pace).toMatch(/^Not refreshed since /);
  });
});

describe("the band's words", () => {
  it("says the worst first, and drops the green for an old reading", () => {
    const old = row(10, 5 * DAY, { observed_at: iso(NOW - DAY) });
    expect(accountsWords([row(100, DAY), row(95, DAY)], NOW)).toMatchObject({ text: "1 out of room, 1 almost used up", short: "1 out, 1 nearly", tone: "err" });
    expect(accountsWords([row(100, DAY), row(100, DAY)], NOW).text).toBe("2 out of room");
    expect(accountsWords([row(95, DAY), old], NOW)).toMatchObject({ short: "1 almost used up", tone: "err" });
    expect(accountsWords([row(40, 5 * DAY)], NOW)).toMatchObject({ text: "Main runs out early", tone: "warn" });
    expect(accountsWords([row(20, 5 * DAY), old], NOW).tone).toBe("warn");
    expect(accountsWords([row(20, 5 * DAY)], NOW)).toEqual({ text: "Room on every account", tone: "ok" });
  });
});
