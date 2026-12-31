// The Admin Center's Key Vault card (2026-10-23): every secret in both vaults
// by name, from GET /v1/ae/vault. Every call is mocked.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { VaultInventory, VaultSecret, VaultView } from "../src/api";
import { getTile, resetTiles } from "../src/tiles";
import {
  activateVault,
  alarmWords,
  deactivateVault,
  expiryWords,
  filterCount,
  loadVaultView,
  matches,
  NO_OWNER,
  ownerFilters,
  ownerHue,
  ownerInitials,
  ownerName,
  resetVaultView,
  vaultSection,
  vaultTile,
  vaultWords,
  VIEW_KEY,
} from "../src/vault";
import { resetAttention, setAttention } from "../src/attentionStore";
import { item as needItem, overview as needOverview } from "./attentionFixtures";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

type Reply = { ok: boolean; status: number; body: unknown };

const NOW = Date.parse("2026-10-23T21:00:00Z");
const EDIT = "https://portal.azure.com/#@/asset/Microsoft_Azure_KeyVault/Secret/https://v/secrets/";

function secret(name: string, fields: Partial<VaultSecret> = {}): VaultSecret {
  return {
    name,
    group: name.split("-")[0] ?? name,
    enabled: true,
    updated: "2026-10-20T00:00:00Z",
    updated_days: 3,
    expires: null,
    vault_expires: null,
    source_expires: null,
    expiry_from: null,
    days_left: null,
    expiry_state: "none",
    untouched: false,
    on_box: false,
    box_key: null,
    both_vaults: false,
    edit_url: `${EDIT}${name}`,
    ...fields,
  };
}

function view(vault: string, secrets: VaultSecret[], extra: Partial<VaultView> = {}): VaultView {
  const groups = [...new Set(secrets.map((row) => row.group))].map((id) => ({
    id,
    label: id === "omnigent" ? "OmniGent" : id[0]!.toUpperCase() + id.slice(1),
    count: secrets.filter((row) => row.group === id).length,
    oldest_days: Math.max(...secrets.filter((row) => row.group === id).map((row) => row.updated_days ?? 0)),
  }));
  return {
    vault,
    count: secrets.length,
    counts: {
      expired: secrets.filter((r) => r.expiry_state === "expired").length,
      soon: secrets.filter((r) => r.expiry_state === "soon").length,
      no_expiry: secrets.filter((r) => r.expiry_state === "none").length,
      untouched: secrets.filter((r) => r.untouched).length,
    },
    needs_you: [],
    needs_you_total: 0,
    groups,
    secrets,
    ...extra,
  };
}

function inventory(): VaultInventory {
  const box = view(
    "kv-example-box",
    [
      secret("omnigent-ae-github-token", { on_box: true, box_key: "AE_GITHUB_TOKEN" }),
      secret("hubspot-access-token", { both_vaults: true, untouched: true, updated_days: 183 }),
      secret("databricks-cli-client-secret", {
        expiry_state: "ok",
        expires: "2028-10-23T00:00:00Z",
        days_left: 730,
      }),
      secret("azure-cost-client-secret", {
        on_box: true,
        expiry_state: "soon",
        expires: "2026-11-20T00:00:00Z",
        days_left: 28,
        expiry_from: "entra",
      }),
    ],
    {
      needs_you: [
        { name: "azure-cost-client-secret", kind: "soon", text: "Expires in 28 days, from Entra" },
        { name: "hubspot-access-token", kind: "both", text: "Rotate in both vaults" },
      ],
      needs_you_total: 2,
    },
  );
  const web = view("kv-example-web", [secret("hubspot-access-token", { both_vaults: true })]);
  return { read_at: "2026-10-23T14:07:00Z", stale: false, box_vault: "kv-example-box", vaults: [box, web] };
}

const ok = (body: unknown): Reply => ({ ok: true, status: 200, body });
const failed = (code: number, message: string): Reply => ({
  ok: false,
  status: code,
  body: { error: { code: "x", message } },
});

type Route = (body: unknown) => Reply;

function stubContext(replies: Reply[], saved: unknown = undefined, routes: Record<string, Route> = {}) {
  let served: VaultInventory | null = null;
  const request = vi.fn(async ({ method, path, body }: { method: string; path: string; body?: unknown }) => {
    const route = routes[`${method} ${path}`];
    if (route) return route(body);
    // The card reads the summary, then each vault's rows in pages (2026-10-24): the
    // stub answers the pages from the last summary it handed out, two rows a page.
    const page = /^\/v1\/ae\/vault\/rows\?vault=([^&]+)&start=(\d+)$/.exec(path);
    if (method === "GET" && page) {
      const vault = decodeURIComponent(page[1]!);
      const start = Number(page[2]);
      const rows = served?.vaults.find((v) => v.vault === vault)?.secrets ?? [];
      const end = Math.min(start + 2, rows.length);
      return ok({ vault, secrets: rows.slice(start, end), next: end < rows.length ? end : null });
    }
    if (`${method} ${path}` !== "GET /v1/ae/vault?rows=false") return failed(500, `unexpected ${path}`);
    const reply = replies.shift() ?? failed(500, "no reply queued");
    if (!reply.ok) return reply;
    served = structuredClone(reply.body as VaultInventory);
    const summary = structuredClone(served);
    for (const v of summary.vaults) v.secrets = [];
    return { ...reply, body: summary };
  });
  const set = vi.fn(async () => undefined);
  const get = vi.fn(async () => saved);
  const context = {
    view: "fabric",
    server: { request },
    storage: { user: { get, set } },
  } as unknown as ExtensionContext;
  return { context, request, set };
}

const flush = () => vi.advanceTimersByTimeAsync(0);

async function mount(context: ExtensionContext): Promise<HTMLElement> {
  await loadVaultView(context);
  const node = vaultSection();
  document.getElementById("root")?.appendChild(node);
  activateVault(context, node);
  await flush();
  return node;
}

const q = <T extends HTMLElement = HTMLElement>(node: ParentNode, sel: string) =>
  node.querySelector<T>(sel);
const all = (node: ParentNode, sel: string) => [...node.querySelectorAll<HTMLElement>(sel)];
const names = (node: ParentNode, sel = ".vault-row:not([hidden] *)") =>
  all(node, sel)
    .filter((row) => !row.closest("[hidden]"))
    .map((row) => row.dataset.name);

beforeEach(() => {
  resetVaultView();
  resetTiles();
  document.body.replaceChildren();
  const root = document.createElement("div");
  root.id = "root";
  document.body.appendChild(root);
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  deactivateVault();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("the words", () => {
  it("filters by badge, expiry and age, and searches names and box keys", () => {
    const rows = inventory().vaults[0]!;
    expect(filterCount(rows, "all")).toBe(4);
    expect(filterCount(rows, "box")).toBe(2);
    expect(filterCount(rows, "both")).toBe(1);
    expect(filterCount(rows, "none")).toBe(2);
    expect(filterCount(rows, "old")).toBe(1);
    const github = rows.secrets[0]!;
    expect(matches(github, "all", "GITHUB")).toBe(true);
    expect(matches(github, "all", "ae_github_token")).toBe(true);
    expect(matches(github, "both", "github")).toBe(false);
  });

  it("words an expiry", () => {
    expect(expiryWords(secret("a"))).toBe("no expiry");
    expect(expiryWords(secret("a", { expiry_state: "ok", expires: "2028-10-23T00:00:00Z", days_left: 730 }))).toBe(
      "2028-10-23 · 730d",
    );
    expect(expiryWords(secret("a", { expiry_state: "expired", expires: "2026-10-01T00:00:00Z" }))).toBe(
      "expired 2026-10-01",
    );
  });

  it("builds the tile: both counts, amber when something needs a look", () => {
    expect(vaultTile(inventory(), null)).toMatchObject({
      value: "4 + 1",
      note: "1 to check · 1 expiring, 1 untouched 180d+",
      brief: "1 expiring",
      health: "attention",
    });
    const four = inventory();
    four.vaults = four.vaults.map((v, i) => ({
      ...v,
      needs_you: i === 0 ? [1, 2, 3, 4].map((n) => ({ name: `s${n}`, kind: "both" as const, text: "x" })) : [],
    }));
    expect(vaultTile(four, null).note).toMatch(/^4 to check · /);
    // The answer carries the first 6 needs, worst first: a cut list with no untouched need
    // may hide more checks, so the count says "+"; one that reaches untouched is exact.
    const need = (kind: "soon" | "both" | "untouched", n: number) => ({ name: `${kind}${n}`, kind, text: "x" });
    const cut = inventory();
    cut.vaults = cut.vaults.map((v, i) => ({
      ...v,
      needs_you: i === 0 ? [need("soon", 1), need("soon", 2), ...[1, 2, 3, 4].map((n) => need("both", n))] : [],
      needs_you_total: i === 0 ? 9 : 0,
    }));
    expect(vaultTile(cut, null).note).toMatch(/^4\+ to check · /);
    const exact = inventory();
    exact.vaults = exact.vaults.map((v, i) => ({
      ...v,
      needs_you: i === 0 ? [...[1, 2, 3, 4, 5].map((n) => need("both", n)), need("untouched", 1)] : [],
      needs_you_total: i === 0 ? 9 : 0,
    }));
    expect(vaultTile(exact, null).note).toMatch(/^5 to check · /);
    const none = inventory();
    none.vaults = none.vaults.map((v) => ({ ...v, needs_you: [] }));
    expect(vaultTile(none, null).note).toBe("1 expiring, 1 untouched 180d+");
    const calm = inventory();
    calm.vaults = calm.vaults.map((v) => ({
      ...v,
      counts: { ...v.counts, soon: 0 },
      needs_you: [],
      secrets: v.secrets.map((row) => ({ ...row, expiry_state: "ok" as const })),
    }));
    expect(vaultTile(calm, null).health).toBe("ok");
    expect(vaultTile({ ...calm, vaults: [] }, null).value).toBe("Not read");
    const unset = { ...calm, vaults: [], configured: false };
    // Not configured is not a fault (2026-11-06): idle, and the card leaves the board.
    expect(vaultTile(unset, null)).toMatchObject({
      value: "Not set up",
      note: "vault not configured (AE_VAULT_NAME)",
      health: "idle",
      notSetUp: true,
    });
    // The box not reporting stays amber and keeps the card.
    const silent = vaultTile({ ...calm, vaults: [] }, null);
    expect(silent).toMatchObject({ value: "Not read", note: "the box has not reported", health: "attention" });
    expect(silent.notSetUp).toBeUndefined();
    const stale = vaultTile({ ...calm, stale: true }, null);
    expect(stale.value).toBe("4 + 1");
    expect(stale.health).toBe("attention");
    expect(stale.brief).toBe("vault reading old");
  });

  it("names the reason in the pill brief, never 0 expiring on an amber tile", () => {
    expect(vaultTile(inventory(), null).brief).toMatch(/^\d+ expiring$/);
    const crossed = inventory();
    crossed.vaults = crossed.vaults.map((v) => ({
      ...v,
      counts: { ...v.counts, soon: 0, expired: 0 },
      needs_you: v.needs_you.filter((need) => need.kind !== "soon"),
      secrets: v.secrets.map((row) => ({ ...row, expiry_state: "ok" as const })),
    }));
    const tile = vaultTile(crossed, null);
    expect(tile.health).toBe("attention");
    expect(tile.brief).toBe("1 secret to check");
  });
});

describe("the card", () => {
  it("shows the box vault's counts and needs-you list, with the list folded", async () => {
    const { context } = stubContext([ok(inventory())]);
    const node = await mount(context);
    expect(all(node, ".vault-tab").map((tab) => tab.textContent)).toEqual([
      "kv-example-box",
      "kv-example-web",
    ]);
    expect(q(node, '.vault-tab[aria-pressed="true"]')?.dataset.vault).toBe("kv-example-box");
    // The bars add up to every secret with a date, and a bar with none is no button.
    expect(all(node, ".va-row")).toHaveLength(4);
    expect(q(node, '.va-row[data-age="old"] b')?.textContent).toBe("1");
    expect(q(node, ".va-due")?.textContent).toMatch(/^azure-cost-client-secret r(uns|an) out .*\.$/);
    expect(q(node, ".vault-need")).toBeNull();
    expect(q(node, ".vault-list")?.hidden).toBe(true);
    expect(q(node, ".vault-toggle")?.textContent).toBe("Show all 4");
    expect(q(node, ".vault-refreshed")?.textContent).toMatch(/^Read /);
    expect(getTile("vault")?.value).toBe("4 + 1");
  });

  it("switches vault and remembers it", async () => {
    const { context, set } = stubContext([ok(inventory())]);
    const node = await mount(context);
    q<HTMLButtonElement>(node, '.vault-tab[data-vault="kv-example-web"]')?.click();
    expect(q(node, '.vault-tab[aria-pressed="true"]')?.dataset.vault).toBe("kv-example-web");
    expect(q(node, ".va-intro")?.textContent).toContain("each of the 1 secrets");
    expect(set).toHaveBeenLastCalledWith(VIEW_KEY, { vault: "kv-example-web", open: false });
  });

  it("starts on the remembered vault with the list open", async () => {
    const { context } = stubContext([ok(inventory())], { vault: "kv-example-web", open: true });
    const node = await mount(context);
    expect(q(node, '.vault-tab[aria-pressed="true"]')?.dataset.vault).toBe("kv-example-web");
    expect(q(node, ".vault-list")?.hidden).toBe(false);
  });

  it("opens a grouped list with groups folded, and a group on click", async () => {
    const { context, set } = stubContext([ok(inventory())]);
    const node = await mount(context);
    q<HTMLButtonElement>(node, ".vault-toggle")?.click();
    expect(q(node, ".vault-list")?.hidden).toBe(false);
    expect(set).toHaveBeenLastCalledWith(VIEW_KEY, { vault: null, open: true });
    expect(all(node, ".vault-group-head").map((h) => h.dataset.group)).toEqual([
      "omnigent",
      "hubspot",
      "databricks",
      "azure",
    ]);
    expect(names(node)).toEqual([]);
    q<HTMLButtonElement>(node, '.vault-group-head[data-group="azure"]')?.click();
    expect(names(node)).toEqual(["azure-cost-client-secret"]);
    const row = q(node, '.vault-row[data-name="azure-cost-client-secret"]');
    expect(row?.querySelector(".badge-box")?.textContent).toBe("On box");
    expect(row?.querySelector(".secret-from")?.textContent).toBe(" from Entra");
    expect(row?.querySelector(".vault-expiry")?.textContent).toBe("2026-11-20 · 28d from Entra");
  });

  it("searches and filters, opening every group with a match", async () => {
    const { context } = stubContext([ok(inventory())], { vault: null, open: true });
    const node = await mount(context);
    const search = q<HTMLInputElement>(node, ".vault-search-input")!;
    search.value = "token";
    search.dispatchEvent(new Event("input"));
    expect(names(node)).toEqual(["omnigent-ae-github-token", "hubspot-access-token"]);
    // The input survives the redraw, so typing goes on.
    expect(q(node, ".vault-search-input")).toBe(search);
    // A group folds while the search is on, and opens again.
    q<HTMLButtonElement>(node, '.vault-group-head[data-group="omnigent"]')?.click();
    expect(names(node)).toEqual(["hubspot-access-token"]);
    q<HTMLButtonElement>(node, '.vault-group-head[data-group="omnigent"]')?.click();
    expect(names(node)).toEqual(["omnigent-ae-github-token", "hubspot-access-token"]);
    q<HTMLButtonElement>(node, '.vault-chip[data-filter="both"]')?.click();
    expect(names(node)).toEqual(["hubspot-access-token"]);
    expect(q(node, '.vault-row[data-name="hubspot-access-token"] .badge-both')?.textContent).toBe(
      "Both vaults",
    );
    expect(q(node, '.vault-chip[data-filter="box"] .vault-chip-n')?.textContent).toBe("2");
    search.value = "nothing-like-this";
    search.dispatchEvent(new Event("input"));
    expect(q(node, ".vault-empty")?.textContent).toBe("No secret matches.");
  });

  it("says admins only to anyone else, and the tile stays grey", async () => {
    const { context } = stubContext([failed(403, "Only an OmniGent admin can see it")]);
    const node = await mount(context);
    expect(q(node, ".notice")?.textContent).toBe(
      "Only an OmniGent admin can see the Key Vault inventory.",
    );
    expect(q(node, ".vault-body")?.hidden).toBe(true);
    expect(getTile("vault")).toMatchObject({ value: "Admins", health: "idle" });
  });

  it("says how to start the relay when there is no reading, and fails soft on an old server", async () => {
    const { context } = stubContext([ok({ read_at: null, stale: true, box_vault: "v", vaults: [] })]);
    const node = await mount(context);
    expect(q(node, ".notice")?.textContent).toMatch(/^No Key Vault reading yet/);
    deactivateVault();
    document.getElementById("root")?.replaceChildren();
    const older = stubContext([failed(404, "Not Found")]);
    const again = await mount(older.context);
    expect(q(again, ".notice")?.textContent).toMatch(/^The Key Vault inventory could not be read/);
    expect(getTile("vault")?.health).toBe("attention");
  });

  it("says when a vault's list is carried from an earlier run", async () => {
    const answer = inventory();
    answer.vaults[1] = { ...answer.vaults[1]!, read_from: "2026-10-21T06:15:00Z" };
    const { context } = stubContext([ok(answer)], { vault: "kv-example-web", open: false });
    const node = await mount(context);
    expect(q(node, ".vault-carried")?.textContent).toMatch(
      /^kv-example-web could not be read on the last run; showing its list from Oct 2[01]\.$/,
    );
    q<HTMLButtonElement>(node, '.vault-tab[data-vault="kv-example-box"]')?.click();
    expect(q(node, ".vault-carried")).toBeNull();
  });

  it("works when storage is unavailable", async () => {
    const { context } = stubContext([ok(inventory())]);
    (context.storage.user.get as ReturnType<typeof vi.fn>).mockRejectedValue(new Error("no storage"));
    (context.storage.user.set as ReturnType<typeof vi.fn>).mockImplementation(() => {
      throw new Error("no storage");
    });
    const node = await mount(context);
    q<HTMLButtonElement>(node, ".vault-toggle")?.click();
    expect(q(node, ".vault-list")?.hidden).toBe(false);
  });
});

// Owners and expiry alerts (2026-10-23). Every id is an example.com address.
const ANN = "ann.lee@example.com";
const BO = "bo@example.com";

function owned(): VaultInventory {
  const answer = inventory();
  const box = answer.vaults[0]!;
  const owners: Record<string, string | null> = {
    "omnigent-ae-github-token": ANN,
    "hubspot-access-token": null,
    "databricks-cli-client-secret": ANN,
    "azure-cost-client-secret": BO,
  };
  box.secrets = box.secrets.map((row) => ({
    ...row,
    owner: owners[row.name] ?? null,
    alert: null,
    rotate_url: row.edit_url,
    rotate_hint: "Make a new version in Key Vault.",
  }));
  box.secrets[3] = {
    ...box.secrets[3]!,
    alert: {
      stage: "30",
      alarm_at: "2026-11-20T17:00:00Z",
      sent_at: "2026-10-23T16:00:00Z",
      list: "AE",
      expires: "2026-11-20",
    },
  };
  box.counts = { ...box.counts, no_owner: 1 };
  box.needs_you = [
    { name: "azure-cost-client-secret", kind: "soon", text: "Expires in 28 days, from Entra", owner: BO, alarm_at: "2026-11-20T17:00:00Z" },
    { name: "hubspot-access-token", kind: "both", text: "Rotate in both vaults", owner: null, alarm_at: null },
  ];
  answer.vaults[1]!.secrets = answer.vaults[1]!.secrets.map((row) => ({ ...row, owner: null }));
  answer.vaults[1]!.counts = { ...answer.vaults[1]!.counts, no_owner: 1 };
  answer.owners_editable = true;
  answer.alerts = {
    on: true,
    off_reason: null,
    list: "AE",
    time: "09:00",
    tz: "America/Los_Angeles",
    next: { vault: "kv-example-box", name: "azure-cost-client-secret", alarm_at: "2026-11-20T17:00:00Z" },
    open: 1,
  };
  return answer;
}

const people = (): Reply => ok({ users: [{ id: ANN, is_admin: true }, { id: "cy.park@example.com", is_admin: false }] });

describe("owner words", () => {
  it("names, initials and a stable colour from the id", () => {
    expect(ownerName(ANN)).toBe("Ann Lee");
    expect(ownerInitials(ANN)).toBe("AL");
    expect(ownerInitials(BO)).toBe("B");
    expect(ownerHue(ANN)).toBe(ownerHue("ANN.LEE@example.com"));
    expect(ownerHue(ANN)).toBeGreaterThanOrEqual(0);
    expect(ownerHue(ANN)).toBeLessThan(360);
  });

  it("words an alarm in the browser's clock", () => {
    expect(alarmWords("2026-11-20T17:00:00Z")).toMatch(/^alarm Nov 2[01], \d{1,2}:00 [AP]M$/);
    expect(alarmWords(null)).toBeNull();
    expect(alarmWords("not a date")).toBeNull();
  });

  it("makes a chip per owner, most first, then No owner; none from an older server", () => {
    const box = owned().vaults[0]!;
    expect(ownerFilters(box).map((chip) => [chip.id, chip.label])).toEqual([
      [`owner:${ANN}`, "Ann"],
      [`owner:${BO}`, "Bo"],
      ["nobody", "No owner"],
    ]);
    expect(filterCount(box, `owner:${ANN}`)).toBe(2);
    expect(filterCount(box, "nobody")).toBe(1);
    expect(matches(box.secrets[0]!, `owner:${BO}`, "")).toBe(false);
    expect(ownerFilters(inventory().vaults[0]!)).toEqual([]);
  });

  it("puts the next alarm and the no-owner count on the tile", () => {
    const tile = vaultTile(owned(), null);
    expect(tile.note).toMatch(/^1 to check · 1 expiring · alarm set Nov 2[01] · 2 have no owner$/);
    expect(tile.title).toBe("kv-example-box: 4, kv-example-web: 1; 1 untouched 180d+");
    const one = owned();
    one.alerts = { ...one.alerts!, next: null };
    one.vaults[1]!.counts.no_owner = 0;
    expect(vaultTile(one, null).note).toBe("1 to check · 1 expiring · 1 has no owner");
  });
});

describe("the bars (2026-12-23)", () => {
  it("never says nothing expires from an old, partial or missing reading", () => {
    const calm = inventory();
    calm.vaults = calm.vaults.map((v) => ({
      ...v,
      needs_you: [],
      secrets: v.secrets.map((row) => ({ ...row, expiry_state: "ok" as const })),
    }));
    calm.stale = false;
    expect(vaultWords(calm, null)).toMatchObject({ text: "Nothing expires soon", tone: "ok" });
    expect(vaultWords({ ...calm, stale: true }, null).tone).toBe("warn");
    const partly = { ...calm, vaults: calm.vaults.map((v) => ({ ...v, read_from: "2026-12-20T10:00:00Z" })) };
    expect(vaultWords(partly, null)).toMatchObject({ text: "Partly read", tone: "warn" });
    expect(vaultWords(null, new Error("down")).tone).toBe("warn");
    expect(vaultWords(inventory(), null).tone).not.toBe("ok");
  });

  it("says a disabled secret in use, copies apart and a failed alert pass, worst first", () => {
    const data = inventory();
    data.vaults[0]!.needs_you.push({ name: "example-off", kind: "disabled", text: "Disabled in Key Vault, and the box uses it" });
    data.alerts = { on: true, off_reason: null, list: null, time: "09:00", tz: "UTC", next: null, open: 0, last_error: "down" };
    expect(vaultWords(data, null)).toMatchObject({
      text: "1 expires soon, 1 disabled and in use, 1 to rotate in both vaults, expiry alerts failed",
      tone: "warn",
    });
    data.vaults[0]!.secrets[0]!.expiry_state = "expired";
    expect(vaultWords(data, null)).toMatchObject({ tone: "err" });
    expect(vaultWords(data, null).text).toMatch(/^1 expired, 1 expires soon/);
  });

  it("counts a name held in both vaults once", () => {
    const data = inventory();
    data.vaults[1]!.secrets = [secret("azure-cost-client-secret", { expiry_state: "soon", expires: "2026-11-20T00:00:00Z" })];
    data.vaults[0]!.needs_you = [];
    expect(vaultWords(data, null).text).toBe("1 expires soon");
  });

  it("hands the focus of a bar that fell to 0 to the next bar, else to the list's button", async () => {
    const both = inventory();
    const moved = inventory();
    moved.vaults[0]!.secrets = moved.vaults[0]!.secrets.map((row) => ({ ...row, untouched: false, updated_days: 3 }));
    const younger = inventory();
    younger.vaults[0]!.secrets = younger.vaults[0]!.secrets.map((row) =>
      row.untouched ? row : { ...row, updated_days: 60 },
    );
    const { context } = stubContext([ok(younger), ok(both), ok(moved)]);
    const node = await mount(context);
    const again = async () => {
      window.dispatchEvent(new Event("focus"));
      await flush();
    };
    q<HTMLButtonElement>(node, 'button.va-row[data-age="age-91"]')!.focus();
    await again();
    expect((document.activeElement as HTMLElement).dataset.age).toBe("old");
    await again();
    expect(document.activeElement?.classList.contains("vault-toggle")).toBe(true);
  });

  it("open the list with just their secrets, say so, and clear again", async () => {
    const { context } = stubContext([ok(inventory())]);
    const node = await mount(context);
    q<HTMLButtonElement>(node, 'button.va-row[data-age="old"]')?.click();
    expect(q(node, ".vault-list")?.hidden).toBe(false);
    expect(names(node)).toHaveLength(1);
    expect(q(node, 'button.va-row[data-age="old"]')?.getAttribute("aria-pressed")).toBe("true");
    expect(q(node, '.vault-chip[data-filter="old"]')?.getAttribute("aria-pressed")).toBe("true");
    expect(q(node, ".va-range")?.textContent).toContain("180 days ago or more");
    q<HTMLButtonElement>(node, ".va-clear")?.click();
    expect(q(node, ".va-range")?.hidden).toBe(true);
    expect(all(node, '.va-row[aria-pressed="true"]')).toHaveLength(0);
  });
});

describe("the bars and the line of what runs out", () => {
  const pair = (box: VaultSecret[], web: VaultSecret[]): VaultInventory => ({
    ...inventory(),
    vaults: [view("kv-example-box", box), view("kv-example-web", web)],
  });
  const ends = (name: string, expires: string) => secret(name, { expiry_state: "soon", expires, days_left: 10 });

  it("goes back to all when the vault changes under an age", async () => {
    const { context } = stubContext([ok(inventory())]);
    const node = await mount(context);
    q<HTMLButtonElement>(node, 'button.va-row[data-age="old"]')!.click();
    q<HTMLButtonElement>(node, '.vault-tab[data-vault="kv-example-web"]')!.click();
    expect(q(node, '.vault-chip[data-filter="all"]')?.getAttribute("aria-pressed")).toBe("true");
    expect(q(node, ".va-range")?.hidden).toBe(true);
    expect(q(node, ".vault-empty")).toBeNull();
  });

  it("opens from the line with just those, soonest first, in the vault that has them", async () => {
    const answer = pair(
      [secret("alpha-one"), ends("alpha-late", "2026-12-01T00:00:00Z"), ends("beta-soon", "2026-11-01T00:00:00Z")],
      [secret("web-one")],
    );
    const { context } = stubContext([ok(answer)], { vault: "kv-example-web", open: false });
    const node = await mount(context);
    const line = q<HTMLButtonElement>(node, "button.va-due")!;
    expect(line.dataset.focusKey).toBe("due");
    expect(line.querySelector(".icon")).not.toBeNull();
    line.click();
    expect(q(node, '.vault-tab[data-vault="kv-example-box"]')?.getAttribute("aria-pressed")).toBe("true");
    expect(q(node, ".va-range")?.textContent).toContain("Only secrets that ran out or end within 60 days");
    expect(names(node)).toEqual(["beta-soon", "alpha-late"]);
    q<HTMLButtonElement>(node, '.vault-tab[data-vault="kv-example-web"]')!.click();
    expect(q(node, ".va-range")?.hidden).toBe(true);
  });

  it("hands the focus of the line to the list's button once nothing runs out", async () => {
    const { context } = stubContext([ok(pair([ends("beta-soon", "2026-11-01T00:00:00Z")], [])), ok(pair([secret("beta-soon")], []))]);
    const node = await mount(context);
    q<HTMLButtonElement>(node, "button.va-due")!.focus();
    window.dispatchEvent(new Event("focus"));
    await flush();
    expect(q(node, "button.va-due")).toBeNull();
    expect(document.activeElement?.classList.contains("vault-toggle")).toBe(true);
  });

  it("sorts an age's groups and rows oldest first, and leaves the other filters alone", async () => {
    const aged = (name: string, updated_days: number) => secret(name, { updated_days });
    const { context } = stubContext([ok(pair([aged("alpha-one", 100), aged("beta-one", 95), aged("beta-two", 170)], []))]);
    const node = await mount(context);
    q<HTMLButtonElement>(node, 'button.va-row[data-age="age-179"]')!.click();
    expect(names(node)).toEqual(["beta-two", "beta-one", "alpha-one"]);
    q<HTMLButtonElement>(node, ".va-clear")!.click();
    expect(all(node, ".vault-row").map((row) => row.dataset.name)).toEqual(["alpha-one", "beta-one", "beta-two"]);
  });

  it("says how many of a group Set owner also takes while they are not shown", async () => {
    const answer = owned();
    answer.vaults[0]!.secrets.push(secret("azure-other-secret", { owner: null }));
    const { context } = stubContext([ok(answer)]);
    const node = await mount(context);
    q<HTMLButtonElement>(node, ".vault-toggle")!.click();
    const search = q<HTMLInputElement>(node, ".vault-search-input")!;
    search.value = "cost";
    search.dispatchEvent(new Event("input"));
    expect(q(node, '.vault-set-all[data-group="azure"]')?.textContent).toBe("Set owner for all 2, 1 not shown");
  });
});

describe("owners on the card", () => {
  async function openGroup(node: HTMLElement, group: string): Promise<void> {
    if (q(node, ".vault-list")?.hidden) q<HTMLButtonElement>(node, ".vault-toggle")?.click();
    q<HTMLButtonElement>(node, `.vault-group-head[data-group="${group}"]`)?.click();
    await flush();
  }

  it("says the alarm on the line of what runs out, and filters by owner", async () => {
    const { context } = stubContext([ok(owned())]);
    const node = await mount(context);
    expect(q(node, ".va-due")?.title).toMatch(/^alarm Nov 2[01], \d{1,2}:00 [AP]M$/);
    q<HTMLButtonElement>(node, ".vault-toggle")?.click();
    expect(all(node, ".vault-chip").map((chip) => chip.dataset.filter)).toEqual([
      "all", "box", "both", "none", "old", `owner:${ANN}`, `owner:${BO}`, "nobody",
    ]);
    expect(q(node, '.vault-chip[data-filter="nobody"] .vault-chip-n')?.textContent).toBe("1");
    q<HTMLButtonElement>(node, `.vault-chip[data-filter="owner:${ANN}"]`)?.click();
    expect(names(node)).toEqual(["omnigent-ae-github-token", "databricks-cli-client-secret"]);
    expect(
      all(node, ".vault-row .vault-owner").map((avatar) => avatar.textContent),
    ).toEqual(["AL", "AL"]);
  });

  it("opens a row's strip with people and saves the owner, then reads again", async () => {
    const saves: unknown[] = [];
    const after = owned();
    after.vaults[0]!.secrets[1] = { ...after.vaults[0]!.secrets[1]!, owner: ANN };
    const { context, request } = stubContext([ok(owned()), ok(after)], undefined, {
      "GET /v1/ae/vault/people": people,
      "POST /v1/ae/vault/owner": (body) => {
        saves.push(body);
        return ok({ updated: 1, owners: { "hubspot-access-token": ANN } });
      },
    });
    const node = await mount(context);
    await openGroup(node, "hubspot");
    q(node, '.vault-row[data-name="hubspot-access-token"] .vault-name')?.click();
    await flush();
    const select = q<HTMLSelectElement>(node, ".vault-detail .vault-owner-select")!;
    expect([...select.options].map((o) => [o.value, o.textContent])).toEqual([
      ["", NO_OWNER],
      [ANN, "Ann Lee"],
      [BO, "Bo"],
      ["cy.park@example.com", "Cy Park"],
    ]);
    expect(select.value).toBe("");
    // Rotate goes to the same page as Edit here, so only Edit shows.
    expect(all(node, ".vault-detail-link").map((a) => [a.textContent, a.getAttribute("href")])).toEqual([
      ["Edit in Key Vault", `${EDIT}hubspot-access-token`],
    ]);
    select.value = ANN;
    select.dispatchEvent(new Event("change"));
    expect(q(node, ".vault-owner-status")?.textContent).toBe("Saving...");
    await flush();
    await flush();
    expect(saves).toEqual([{ vault: "kv-example-box", names: ["hubspot-access-token"], owner: ANN }]);
    expect(request.mock.calls.filter(([r]) => r.path === "/v1/ae/vault/people")).toHaveLength(1);
    expect(q(node, ".vault-detail")).toBeNull();
    expect(q(node, '.vault-row[data-name="hubspot-access-token"] .vault-owner')?.textContent).toBe("AL");
  });

  it("sets every secret in a group, and says why a save failed", async () => {
    const answer = owned();
    answer.vaults[0]!.secrets.push(
      secret("azure-other-secret", { owner: null }),
    );
    answer.vaults[0]!.groups = answer.vaults[0]!.groups.map((g) => (g.id === "azure" ? { ...g, count: 2 } : g));
    const saves: unknown[] = [];
    const { context } = stubContext([ok(answer)], undefined, {
      "GET /v1/ae/vault/people": () => failed(403, "admin only"),
      "POST /v1/ae/vault/owner": (body) => {
        saves.push(body);
        return failed(500, "The owner file could not be saved; check /data on the box.");
      },
    });
    const node = await mount(context);
    await openGroup(node, "azure");
    const setAll = q<HTMLButtonElement>(node, '.vault-set-all[data-group="azure"]')!;
    expect(setAll.textContent).toBe("Set owner for all 2");
    setAll.click();
    await flush();
    const select = q<HTMLSelectElement>(node, ".vault-group > .vault-detail .vault-owner-select")!;
    expect(select.value).toBe("mixed");
    // The people list failed: the owners already set are still offered.
    expect([...select.options].map((o) => o.value)).toEqual(["mixed", "", ANN, BO]);
    expect(q(node, ".vault-owner-status")?.textContent).toBe(
      "No people list from the server; showing the owners already set.",
    );
    select.value = BO;
    select.dispatchEvent(new Event("change"));
    await flush();
    expect(saves).toEqual([
      { vault: "kv-example-box", names: ["azure-cost-client-secret", "azure-other-secret"], owner: BO },
    ]);
    expect(q(node, ".vault-owner-error")?.textContent).toBe(
      "Not saved: The owner file could not be saved; check /data on the box.",
    );
  });

  it("links Rotate to the issuer's page with its hint", async () => {
    const answer = owned();
    answer.vaults[0]!.secrets[3] = {
      ...answer.vaults[0]!.secrets[3]!,
      rotate_url: "https://entra.example.com/app/credentials",
      rotate_hint: "Make a new client secret in Entra.",
    };
    const { context } = stubContext([ok(answer)], undefined, { "GET /v1/ae/vault/people": people });
    const node = await mount(context);
    await openGroup(node, "azure");
    q(node, '.vault-row[data-name="azure-cost-client-secret"] .vault-name')?.click();
    await flush();
    const links = all(node, ".vault-detail-link");
    expect(links.map((a) => a.textContent)).toEqual(["Edit in Key Vault", "Rotate"]);
    expect(links[1]?.getAttribute("href")).toBe("https://entra.example.com/app/credentials");
    expect(links[1]?.getAttribute("title")).toBe("Make a new client secret in Entra.");
  });

  it("says when the alert pass failed, and nothing when alerts are off", async () => {
    const answer = owned();
    answer.alerts = { ...answer.alerts!, last_run: "2026-10-23T13:15:00Z", last_error: "the task app did not answer" };
    const { context } = stubContext([ok(answer)]);
    const node = await mount(context);
    expect(q(node, ".vault-alerts-error")?.textContent).toBe("Expiry alerts: the task app did not answer");
    deactivateVault();
    document.getElementById("root")?.replaceChildren();
    const off = owned();
    off.alerts = { ...off.alerts!, on: false, off_reason: "not configured", last_error: "old failure" };
    const again = await mount(stubContext([ok(off)]).context);
    expect(q(again, ".vault-alerts-error")).toBeNull();
  });

  it("hides the pickers when the server cannot save owners", async () => {
    const answer = owned();
    answer.owners_editable = false;
    const { context, request } = stubContext([ok(answer)]);
    const node = await mount(context);
    await openGroup(node, "hubspot");
    expect(q(node, ".vault-set-all")).toBeNull();
    expect(q(node, ".vault-owner-btn")).toBeNull();
    q(node, '.vault-row[data-name="hubspot-access-token"] .vault-name')?.click();
    expect(q(node, ".vault-detail")).toBeNull();
    expect(q(node, '.vault-row[data-name="hubspot-access-token"] .vault-owner.is-none')).not.toBeNull();
    expect(request.mock.calls.some(([r]) => r.path === "/v1/ae/vault/people")).toBe(false);
  });

  it("opens the strip from the avatar button for a keyboard", async () => {
    const { context } = stubContext([ok(owned())], undefined, { "GET /v1/ae/vault/people": people });
    const node = await mount(context);
    await openGroup(node, "databricks");
    const button = q<HTMLButtonElement>(node, '.vault-row[data-name="databricks-cli-client-secret"] .vault-owner-btn')!;
    expect(button.getAttribute("aria-expanded")).toBe("false");
    button.click();
    await flush();
    const again = () => q<HTMLButtonElement>(node, '.vault-row[data-name="databricks-cli-client-secret"] .vault-owner-btn');
    expect(again()?.getAttribute("aria-expanded")).toBe("true");
    expect(q<HTMLSelectElement>(node, ".vault-owner-select")?.value).toBe(ANN);
    again()?.click();
    expect(q(node, ".vault-detail")).toBeNull();
  });
});


describe("the Needs you link (2026-11-06)", () => {
  afterEach(() => resetAttention());

  it("shows its source's count and follows the panel's reads", async () => {
    resetAttention();
    const { context } = stubContext([ok(inventory())]);
    const node = await mount(context);
    const link = () => node.querySelector(".needs-link");
    expect(link()?.textContent).toBe("Reading Needs you...");
    setAttention(needOverview([needItem("vault-1", { source: "vault", kind: "vault-expired" })]));
    expect(link()?.textContent).toBe("1 in Needs you");
    setAttention(needOverview([]));
    expect(link()?.textContent).toBe("Nothing needs you.");
  });
});

describe("counts by name, both vaults (2026-12-23)", () => {
  const need = (kind: "disabled" | "both", name: string) => ({ name, kind, text: "x" });

  it("adds a + only to the kind whose cut list may hide one", () => {
    const data = inventory();
    data.vaults[0]!.needs_you = [need("disabled", "d1"), ...[1, 2, 3, 4, 5].map((n) => need("both", `b${n}`))];
    data.vaults[0]!.needs_you_total = 9;
    expect(vaultWords(data, null).text).toContain("1 disabled and in use, 5+ to rotate in both vaults");
  });

  it("counts an expiring name and a pair apart once on the Overview tile", () => {
    const data = inventory();
    const soon = secret("azure-cost-client-secret", { expiry_state: "soon", expires: "2026-11-20T00:00:00Z" });
    data.vaults[1]!.secrets = [soon];
    data.vaults[1]!.counts.soon = 1;
    data.vaults[1]!.needs_you = [need("both", "hubspot-access-token")];
    data.vaults[1]!.needs_you_total = 1;
    const tile = vaultTile(data, null);
    expect(tile.brief).toBe("1 expiring");
    expect(tile.note).toMatch(/^1 to check · 1 expiring/);
  });
});
