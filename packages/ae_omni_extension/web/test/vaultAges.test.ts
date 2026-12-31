// The Key Vault band's bars and its line (2026-12-23, vaultAges.ts).
import { describe, expect, it, vi } from "vitest";

vi.mock("@omnigent/extension-sdk", () => ({ defineExtension: vi.fn() }));

import type { VaultSecret, VaultView } from "../src/api";
import { ageBars, ageOf, dueLine } from "../src/vaultAges";
import { matches } from "../src/vault";

const NOW = new Date(2026, 11, 23, 12).getTime();
const row = (name: string, extra: Partial<VaultSecret> = {}) =>
  ({ name, untouched: false, updated_days: 3, expires: null, expiry_state: "none", ...extra }) as VaultSecret;
const view = (secrets: VaultSecret[], vault = "example-vault") => ({ vault, secrets }) as VaultView;
const day = (n: number) => new Date(2026, 11, 23 + n, 9).toISOString();

describe("the bars", () => {
  it("sort by days, and the oldest is the server's own untouched, as in the 180d+ filter", () => {
    const ages = [0, 30, 31, 91, 92, 179].map((n) => ageOf(row("x", { updated_days: n })));
    expect(ages).toEqual(["age-30", "age-30", "age-91", "age-91", "age-179", "age-179"]);
    const old = row("x", { updated_days: 180, untouched: true });
    expect(ageOf(old)).toBe("old");
    expect(matches(old, "old", "")).toBe(true);
    expect(matches(old, "age-179", "")).toBe(false);
    expect(ageOf(row("x", { updated_days: null }))).toBeNull();
  });

  it("make an empty bar no button, and name the secrets without a date", () => {
    const open = vi.fn();
    const node = document.createElement("div");
    node.append(...ageBars(view([row("a"), row("b"), row("c", { updated_days: null })]), null, open));
    const buttons = [...node.querySelectorAll("button")];
    expect(buttons).toHaveLength(1);
    expect(buttons[0]?.getAttribute("aria-label")).toBe("2 secrets last changed in the last 30 days. Show them");
    expect(node.querySelector(".va-undated")?.textContent).toBe("1 has no date.");
    buttons[0]?.click();
    expect(open).toHaveBeenCalledWith("age-30");
  });
});

describe("the line of what runs out", () => {
  it("names the first and counts the rest", () => {
    const gone = row("example-secret", { expiry_state: "expired", expires: day(-1) });
    const soon = [row("b", { expiry_state: "soon", expires: day(12) }), row("c", { expiry_state: "soon", expires: day(40) })];
    const all = dueLine([view([...soon, gone])], "example-vault", NOW);
    expect(`${all?.first}${all?.rest}`).toBe("example-secret ran out yesterday, 2 more within 60 days.");
    expect(all?.tone).toBe("err");
    const next = dueLine([view(soon)], "example-vault", NOW);
    expect(`${next?.first}${next?.rest}`).toBe("b runs out in 12 days, 1 more within 60 days.");
    expect(dueLine([view([gone], "other-vault")], "example-vault", NOW)?.first).toBe("example-secret in other-vault ran out yesterday");
    expect(dueLine([view([row("a")])], "example-vault", NOW)).toBeNull();
    const twice = dueLine([view([gone]), view([gone, ...soon], "other-vault")], "example-vault", NOW);
    expect(`${twice?.first}${twice?.rest}`).toBe("example-secret in both vaults ran out yesterday, 2 more within 60 days.");
  });
});
