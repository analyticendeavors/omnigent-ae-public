// The Secrets band's services (2026-12-23, secretServices.ts): keys grouped by what they turn on, the worst
// key's state in words, and the order. Demo rows only.
import { describe, expect, it } from "vitest";
import type { SecretKey, SecretsStatus } from "../src/api";
import { problemKeys, serviceName, servicesOf } from "../src/secretServices";

const NOW = new Date(2026, 11, 23, 12, 0);
const at = (day: number, hour = 9) => new Date(2026, 11, day, hour).toISOString();
const row = (key: string, extra: Partial<SecretKey> = {}): SecretKey => ({ key, use: `Use of ${key}`, present: true, expiry_state: "none", ...extra });
const status = (required: SecretKey[], optional: SecretKey[] = [], extra: Partial<SecretsStatus> = {}): SecretsStatus => ({
  required,
  optional,
  missing: required.filter((key) => !key.present && key.where !== "host").map((key) => key.key),
  ...extra,
});
const said = (s: SecretsStatus) => servicesOf(s, NOW).map(({ name, tone, words }) => `${name} | ${tone} | ${words}`);

describe("the names", () => {
  it("gives each known key its service, and an unknown key the server's own words", () => {
    const names: Record<string, string> = {
      POSTGRES_PASSWORD: "Database",
      AE_CF_ACCESS_CLIENT_ID: "Parking lot",
      OMNIGENT_OIDC_COOKIE_SECRET: "Microsoft sign-in",
      CLAUDE_CODE_OAUTH_TOKEN: "Claude on host",
      AE_GITHUB_TOKEN: "GitHub",
      AE_FABRIC_CAPACITIES_KEY: "Fabric capacity",
      AE_FABRIC_WAKE_URL_DEMO: "Fabric on and off",
      AE_FABRIC_SUSPEND_KEY_DEMO: "Fabric on and off",
      AE_DATABRICKS_CLIENT_ID: "Databricks",
      AE_AZURE_COST_TENANT_ID: "Azure cost",
      AE_SHARED_ACCOUNTS_KEY: "Shared accounts",
      AE_CARD_SECRETS_KEY: "Saved tokens",
      AE_DECISION_API_KEY: "Preset advisor",
      AE_SPEECH_KEY: "Spoken replies",
      AE_GUEST_GIST_ID: "Livestreams",
      AE_COMMUNITY_POST_TOKEN: "Draft posts",
      AE_DEMO_KEY: "Use of AE_DEMO_KEY",
    };
    for (const [key, name] of Object.entries(names)) expect(serviceName(row(key)), key).toBe(name);
  });
});

describe("the state", () => {
  it("says each state in words", () => {
    const one = (extra: Partial<SecretKey>, required = false) => {
      const key = row("AE_GITHUB_TOKEN", extra);
      return said(required ? status([key]) : status([], [key]))[0];
    };
    expect(one({})).toBe("GitHub | none | Stored, not tested");
    expect(one({ check: "ok", checked_at: at(23) })).toBe("GitHub | ok | Works, checked today");
    expect(one({ check: "ok", checked_at: at(21) })).toBe("GitHub | ok | Worked Dec 21");
    expect(one({ check: "ok" })).toBe("GitHub | ok | Worked");
    expect(one({ expiry_state: "soon", days_left: 9 })).toBe("GitHub | warn | Expires in 9 days");
    expect(one({ expiry_state: "soon", days_left: 1 })).toBe("GitHub | warn | Expires in 1 day");
    expect(one({ expiry_state: "soon", days_left: 0 })).toBe("GitHub | warn | Expires today");
    // Red only for a key the box cannot run without.
    expect(one({ check: "failed", checked_at: at(23) })).toBe("GitHub | warn | Refused today");
    expect(one({ check: "failed", checked_at: at(20) }, true)).toBe("GitHub | err | Refused Dec 20");
    expect(one({ expiry_state: "expired" })).toBe("GitHub | warn | Expired");
    expect(one({ expiry_state: "expired" }, true)).toBe("GitHub | err | Expired");
    expect(one({ present: false }, true)).toBe("GitHub | err | Missing");
    // The server decides what "soon" is.
    expect(one({ expiry_state: "ok", days_left: 5 })).toBe("GitHub | none | Stored, not tested");
  });

  it("takes the worst key of a service", () => {
    const s = status(
      [],
      [
        row("AE_AZURE_COST_CLIENT_ID", { check: "ok", checked_at: at(23) }),
        row("AE_AZURE_COST_CLIENT_SECRET", { expiry_state: "soon", days_left: 9 }),
        row("AE_AZURE_COST_TENANT_ID", { expiry_state: "expired" }),
      ],
    );
    expect(said(s)).toEqual(["Azure cost | warn | Expired"]);
    expect(servicesOf(s, NOW)[0].problem?.row.key).toBe("AE_AZURE_COST_TENANT_ID");
  });

  it("makes no tile for an optional key that is not set, and one for a key only the missing list names", () => {
    expect(said(status([], [row("AE_SPEECH_KEY", { present: false })]))).toEqual([]);
    const lost = status([row("CLAUDE_CODE_OAUTH_TOKEN", { where: "host" })], [], { host_missing: ["CLAUDE_CODE_OAUTH_TOKEN"] });
    expect(said(lost)).toEqual(["Claude on host | err | Missing"]);
    expect(said(status([], [], { missing: ["POSTGRES_PASSWORD"] }))).toEqual(["Database | err | Missing"]);
  });

  it("puts red first, then amber, then the ones seen working", () => {
    const s = status(
      [row("POSTGRES_PASSWORD"), row("OMNIGENT_OIDC_COOKIE_SECRET", { present: false })],
      [
        row("AE_GITHUB_TOKEN", { check: "ok", checked_at: at(23) }),
        row("AE_SPEECH_KEY", { expiry_state: "soon", days_left: 3 }),
        row("AE_GUEST_GIST_TOKEN", { check: "failed", checked_at: at(23) }),
      ],
    );
    expect(servicesOf(s, NOW).map((service) => service.name)).toEqual([
      "Microsoft sign-in",
      "Livestreams",
      "Spoken replies",
      "GitHub",
      "Database",
    ]);
    expect(problemKeys(s).map((problem) => problem.tone)).toEqual(["err", "warn", "warn"]);
  });
});
