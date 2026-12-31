// The Admin Center's Git repos card (2026-10-24; the repo list and the opened repo, 2026-12-22): the
// rules that sort everything by who moves next, the card's reading and its remembered view, and the
// tile. Its two pieces have their own files: repoList.test.ts and repoPane.test.ts. Every call is
// mocked; owners are made up (contoso, fabrikam, northwind) and no person's name appears.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GitAlert, GitOverview } from "../src/api";
import { AeRequestError } from "../src/api";
import { resetAttention, setAttention } from "../src/attentionStore";
import { activateGit, deactivateGit, gitSection, gitTile, summaryWords } from "../src/git";
import { ageText, analyze, checksText, getGit, OLD_BRANCH_DAYS, pullPill, STUCK_HOURS, SWEEP_LATE_HOURS, whenShort } from "../src/gitStore";
import { getTile, resetTiles } from "../src/tiles";
import { item, many, overview } from "./attentionFixtures";
import { alert, before, branch, busy, calm, DAY, HOUR, NOW, pr, repo } from "./gitFixtures";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

type Reply = { ok: boolean; status: number; body: unknown };

const GET = "GET /v1/ae/git";

const ok = (body: unknown): Reply => ({ ok: true, status: 200, body });
const failed = (code: number, message: string): Reply => ({
  ok: false,
  status: code,
  body: { error: { code: "x", message } },
});

function stubContext(replies: Reply[], stored?: unknown) {
  const request = vi.fn(async ({ method, path }: { method: string; path: string }) => {
    if (`${method} ${path}` !== GET) return failed(500, `unexpected ${path}`);
    return replies.shift() ?? failed(500, "no reply queued");
  });
  const openExternal = vi.fn(async () => undefined);
  const get = vi.fn(async () => stored);
  const set = vi.fn(async () => undefined);
  const context = {
    view: "fabric",
    server: { request },
    navigation: { openExternal },
    storage: { user: { get, set } },
  } as unknown as ExtensionContext;
  return { context, request, openExternal, get, set };
}

const flush = () => vi.advanceTimersByTimeAsync(0);

async function mount(context: ExtensionContext): Promise<HTMLElement> {
  const node = gitSection();
  document.getElementById("root")?.appendChild(node);
  activateGit(context, node);
  await flush();
  return node;
}

const q = <T extends HTMLElement = HTMLElement>(node: ParentNode, sel: string) =>
  node.querySelector<T>(sel);
const all = (node: ParentNode, sel: string) => [...node.querySelectorAll<HTMLElement>(sel)];
const text = (node: ParentNode, sel: string) => q(node, sel)?.textContent;

beforeEach(() => {
  resetTiles();
  resetAttention();
  document.body.replaceChildren();
  const root = document.createElement("div");
  root.id = "root";
  document.body.appendChild(root);
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  deactivateGit();
  resetAttention();
  vi.useRealTimers();
});

describe("words", () => {
  it("maps draft, merge state and checks to a pill", () => {
    const base = { draft: false, merge_state: "CLEAN", checks: "SUCCESS" };
    expect(pullPill({ ...base, draft: true })).toEqual({ label: "Draft", tone: "muted" });
    expect(pullPill({ ...base, draft: true, merge_state: "DIRTY" })).toEqual({ label: "Draft, conflicts", tone: "warn" });
    expect(pullPill(base)).toEqual({ label: "Ready", tone: "ok" });
    expect(pullPill({ ...base, merge_state: "BEHIND" })).toEqual({ label: "Behind", tone: "warn" });
    expect(pullPill({ ...base, merge_state: "DIRTY" })).toEqual({ label: "Conflicts", tone: "err" });
    expect(pullPill({ ...base, merge_state: "BLOCKED", checks: "FAILURE" })).toEqual({ label: "Checks failing", tone: "err" });
    expect(pullPill({ ...base, merge_state: "UNSTABLE" })).toEqual({ label: "Checks running", tone: "warn" });
    expect(pullPill({ ...base, merge_state: null, checks: null }).label).toBe("unknown");
  });

  it("words the checks, ages and times", () => {
    expect(checksText("SUCCESS")).toBe("checks passed");
    expect(checksText("ERROR")).toBe("checks failing");
    expect(checksText("PENDING")).toBe("checks running");
    expect(checksText(null)).toBe("no checks");
    expect(ageText(before(0), NOW)).toBe("today");
    expect(ageText(before(3 * DAY), NOW)).toBe("3 days");
    expect(ageText(before(35 * DAY), NOW)).toBe("5 weeks");
    expect(ageText(before(120 * DAY), NOW)).toBe("4 months");
    expect(ageText(null)).toBe("");
    expect(whenShort("not a date")).toBe("");
    expect(whenShort("2026-10-18T10:00:00Z", NOW)).toMatch(/Oct/);
  });
});

describe("the lines that are not the owner's to move", () => {
  // The rows for the owner come from the server (git_center.py `needs()`, pinned by
  // gitParity.test.ts); what stays in the card is the other half of the old sort.
  const words = (data: GitOverview) => analyze(data, NOW).motion.map((row) => `${row.title}: ${row.word}`);

  it("files drafts, then checks running, then what waits on GitHub or the sweep, and counts the branches", () => {
    expect(words(busy())).toEqual([
      "#14 Bump thing 14: Draft",
      "#17 Bump thing 17: Checks running",
      "1 alert in api, fixed on main: Waiting on GitHub",
      "1 Dependabot pull request in 1 repo: Sweep updates them",
    ]);
    const { motion, ...branches } = analyze(busy(), NOW);
    expect(branches).toEqual({ oldBranches: 1, recentBranches: 1, keptBranches: 1 });
    expect(motion.map((row) => row.url)).toEqual([
      "https://github.com/contoso/web/pull/14",
      "https://github.com/contoso/web/pull/17",
      "https://github.com/contoso/api/security/dependabot",
      undefined,
    ]);
  });

  it("thresholds: an alert is stuck after 24 hours, a branch old after 14 days", () => {
    expect([STUCK_HOURS, OLD_BRANCH_DAYS, SWEEP_LATE_HOURS]).toEqual([24, 14, 8]);
    const waiting = (ageMs: number, fields: Partial<GitAlert> = {}) =>
      words(calm({ repos: [repo("contoso/web", { alerts: [alert(1, "undici", "waiting", { waiting_since: before(ageMs), created_at: before(ageMs), ...fields })] })] }));
    // Stuck alerts are a Needs you row; only the ones still inside the lag are in motion.
    expect(waiting(24 * HOUR)).toHaveLength(1);
    expect(waiting(24 * HOUR + 1)).toEqual([]);
    expect(waiting(30 * HOUR, { waiting_since: null })).toEqual([]);
    // An older server sends neither date: nothing says it is stuck.
    expect(waiting(30 * HOUR, { waiting_since: undefined, created_at: undefined })).toHaveLength(1);

    const old = (ageMs: number | null, kept = false) =>
      analyze(calm({ repos: [repo("contoso/web", { branches: [branch("feat/x", ageMs, { kept })] })] }), NOW).oldBranches;
    expect(old(14 * DAY)).toBe(0);
    expect(old(14 * DAY + 1)).toBe(1);
    expect(old(null)).toBe(0);
    expect(old(500 * DAY, true)).toBe(0);
  });

  it("leaves view-only repos out", () => {
    const data = calm({ repos: [repo("northwind/legacy", { view_only: true, prs: [pr(4, { draft: true })], branches: [branch("x", DAY)] })] });
    expect(analyze(data, NOW)).toEqual({ oldBranches: 0, recentBranches: 0, keptBranches: 0, motion: [] });
  });

  it("leaves a Dependabot PR to the sweep only when it is BEHIND or UNKNOWN", () => {
    const bot = (state: string, checks = "SUCCESS") =>
      words(calm({ repos: [repo("contoso/web", { prs: [pr(1, { author: "dependabot[bot]", merge_state: state, checks })] })] }));
    for (const state of ["BEHIND", "UNKNOWN"]) expect(bot(state)[0]).toMatch(/Sweep updates them/);
    // BLOCKED, failing and conflicting ones are rows for the owner.
    for (const row of [bot("BLOCKED"), bot("BEHIND", "FAILURE"), bot("DIRTY")]) expect(row).toEqual([]);
    expect(bot("BEHIND", "PENDING")[0]).toMatch(/Checks running/);
  });

  it("copes with a pull request whose author is null", () => {
    expect(words(calm({ repos: [repo("contoso/web", { prs: [pr(1, { author: null, merge_state: "BEHIND" })] })] }))).toEqual([]);
  });
});

describe("the summary and the tile", () => {
  const withGit = (n: number, urgent = n) =>
    setAttention(
      overview([
        ...many(urgent, "pr-failing"),
        ...many(n - urgent, "pr-update", { tone: "review" }),
        item("box-x", { source: "box", kind: "heat" }),
      ]),
    );

  it("says how many need you and how many alerts to fix, from the Needs you count", () => {
    expect(summaryWords(busy())).toBe("1 alert to fix");
    withGit(9);
    expect(summaryWords(busy())).toBe("9 need you, 1 alert to fix");
    withGit(1);
    expect(summaryWords(calm())).toBe("1 needs you, 0 alerts to fix");
    setAttention(overview([item("box-x", { source: "box", kind: "heat" })]));
    expect(summaryWords(calm())).toBe("Nothing needs you");
  });

  it("is a problem with an urgent item, attention with only review items, ok when clear", () => {
    withGit(9);
    expect(gitTile(busy(), null)).toMatchObject({ health: "problem", note: "1 to fix, 3 waiting on GitHub", value: "9 need you", brief: "9 need you" });
    withGit(1, 0);
    expect(gitTile(calm(), null)).toMatchObject({ health: "attention", value: "1 need you" });
    setAttention(overview([]));
    expect(gitTile(calm(), null)).toMatchObject({ health: "ok", value: "All clear", brief: "Git clear" });
  });

  it("does not count an item a working chat is on, but counts one a finished chat holds", () => {
    const hold = { session_id: "s1", title: "Chat", path: "/s/s1" };
    setAttention(overview([item("a", { working: hold })]));
    expect(gitTile(calm(), null)).toMatchObject({ health: "ok", value: "All clear" });
    setAttention(overview([item("a", { working: { ...hold, status: "waiting" } })]));
    expect(gitTile(calm(), null)).toMatchObject({ health: "problem", value: "1 need you" });
  });

  it("waits for the Needs you read before it says anything about the count", () => {
    expect(gitTile(calm(), null)).toMatchObject({ health: "idle", value: "Reading..." });
  });

  it("is at least attention when the answer carries an error or the sweep could not be read", () => {
    setAttention(overview([]));
    expect(gitTile(calm({ error: "The sweep config is not readable JSON." }), null)).toMatchObject({ health: "attention", value: "All clear" });
    const sweep = { url: "https://github.com/contoso/automation", runs: [], error: "boom" };
    expect(gitTile(calm({ sweep }), null).health).toBe("attention");
  });

  it("is idle when not set up, and handles no answer", () => {
    expect(gitTile({ ...calm(), configured: false }, null).health).toBe("idle");
    expect(gitTile(null, null)).toMatchObject({ value: "Reading...", health: "idle" });
    expect(gitTile(null, new Error("x"))).toMatchObject({ value: "Unknown", health: "attention" });
    expect(gitTile(null, new AeRequestError(403, { error: { code: "x", message: "Admins only." } }))).toMatchObject({ value: "Admins", health: "idle" });
  });

  it("gets a failed flag from the Git tile when a not-set-up answer arrives with an error", () => {
    expect(gitTile(calm({ configured: false }), new Error("boom"))).toMatchObject({ notSetUp: true, failed: true });
    expect(gitTile(calm({ configured: false }), null).failed).toBeUndefined();
  });

  it("keeps the card set up when only the personal list is empty", () => {
    const tile = gitTile(calm({ configured: false, scope: "mine", company_configured: true }), null);
    expect(tile).toMatchObject({ value: "None yet", health: "idle" });
    expect(tile.notSetUp).toBeUndefined();
    expect(gitTile(calm({ configured: false, scope: "company" }), null).notSetUp).toBe(true);
    // Neither list set up, or an older server that does not say: the card still needs setup.
    expect(gitTile(calm({ configured: false, scope: "mine", company_configured: false }), null).notSetUp).toBe(true);
    expect(gitTile(calm({ configured: false, scope: "mine" }), null).notSetUp).toBe(true);
  });
});

describe("the card", () => {
  const status = (node: ParentNode) => text(node, ".gr-status");
  const again = async () => {
    window.dispatchEvent(new Event("focus"));
    await flush();
  };

  it("puts the list beside the pane, and asks only for the Git read", async () => {
    const { context, request } = stubContext([ok(busy())]);
    const node = await mount(context);
    expect([...q(node, ".gr-split")!.children].map((child) => child.classList[1])).toEqual(["gr-list", "gr-pane"]);
    expect(request).toHaveBeenCalledTimes(1);
    q(node, '[data-repo="contoso/web"]')!.click();
    await flush();
    expect(q(node, ".gr-split")!.classList).toContain("is-picked");
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("follows the Needs you read: a count arriving later redraws the tile", async () => {
    const { context } = stubContext([ok(busy())]);
    await mount(context);
    expect(getTile("git")?.value).toBe("Reading...");
    setAttention(overview(many(3, "pr-failing")));
    expect(getTile("git")?.value).toBe("3 need you");
  });

  it("says it is not set up, with an idle tile and no pane", async () => {
    const data = { ...calm(), configured: false, setup: "Set AE_GIT_SWEEP_CONFIG or AE_GIT_REPOS.", repos: [], accounts: [] };
    const { context } = stubContext([ok(data)]);
    const node = await mount(context);
    expect(text(node, ".gr-setup")).toMatch(/AE_GIT_SWEEP_CONFIG/);
    expect(q(node, ".gr-pane")!.hidden).toBe(true);
    expect(getTile("git")?.health).toBe("idle");
  });

  it("keeps the last answer and the opened repo when a later read fails, and when it fails again", async () => {
    const { context } = stubContext([ok(busy()), failed(502, "bad gateway"), failed(502, "bad gateway")]);
    const node = await mount(context);
    q(node, '[data-repo="contoso/web"]')!.click();
    for (let n = 0; n < 2; n++) {
      await again();
      expect(status(node)).toMatch(/could not be read.*bad gateway/);
      expect(all(node, ".gr-repo").length).toBeGreaterThan(1);
      expect(text(node, ".gr-pane h3")).toBe("web");
      expect(getTile("git")?.note).toMatch(/last answer/);
    }
  });

  it("says when it cannot read at all", async () => {
    const { context } = stubContext([failed(403, "Admins only.")]);
    const node = await mount(context);
    expect(status(node)).toMatch(/Admins only/);
    expect(getTile("git")?.value).toBe("Admins");
  });

  it("restores the remembered filter, and writes `open` back as it found it", async () => {
    const { context, get, set } = stubContext([ok(busy())], { open: true, chip: "alerts" });
    const node = await mount(context);
    expect(get).toHaveBeenCalledWith("git.view");
    expect(text(node, ".gr-filter-word")).toBe("Alerts");
    q(node, '[data-chip="prs"]')!.click();
    expect(set).toHaveBeenCalledWith("git.view", { open: true, chip: "prs" });
  });

  it("ignores a stored view it does not understand", async () => {
    const { context } = stubContext([ok(busy())], { open: "yes", chip: "nope" });
    expect(text(await mount(context), ".gr-filter-word")).toBe("Active");
  });

  it("works when storage is unavailable", async () => {
    const stub = stubContext([ok(busy())]);
    stub.get.mockRejectedValue(new Error("no storage"));
    stub.set.mockImplementation(() => {
      throw new Error("no storage");
    });
    const node = await mount(stub.context);
    q(node, '[data-chip="all"]')!.click();
    expect(text(node, ".gr-filter-word")).toBe("All");
  });

  it("shows the list again when the open repo leaves both answers, whichever read said so", async () => {
    const { context } = stubContext([ok(calm())]);
    const node = await mount(context);
    setAttention(overview([item("a", { source: "issues", kind: "issue", url: "https://github.com/contoso/elsewhere/issues/4" })]));
    q(node, '[data-repo="contoso/elsewhere"]')!.click();
    expect(q(node, ".gr-split")!.classList).toContain("is-picked");
    setAttention(overview([]));
    expect(q(node, ".gr-split")!.classList).not.toContain("is-picked");
    expect(text(node, ".gr-pane h3")).toBe("In motion");
  });

  it("takes everything down when it leaves", async () => {
    const { context } = stubContext([ok(busy())]);
    const node = await mount(context);
    deactivateGit();
    expect(q(node, ".gr-split")!.children).toHaveLength(0);
    expect(getGit().data).toBeNull();
  });
});
