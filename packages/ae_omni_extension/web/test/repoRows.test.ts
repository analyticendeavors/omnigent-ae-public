// The pull requests and alerts of an opened repo (2026-12-23, repoRows.ts), with the Needs you list on the same
// page: a row opens below itself, its main button is the list's own, and one press sends one request. Names are made up.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AttentionItem, GitAlert, GitOverview, GitPull, PrCard } from "../src/api";
import { activateAttention, attentionSection, deactivateAttention, REREADING_WORDS } from "../src/attention";
import { getAttention, setAttention } from "../src/attentionStore";
import { pickRepo, publishGit, setGitReader } from "../src/gitStore";
import { createNeedsTable } from "../src/needsTable";
import { CHECKING, SLOW_POLL_MS, UNREAD, UNREAD_MS, resetPrsState } from "../src/prs";
import { NOT_CONFIRMED, resetStarts, START_POLL_MS, START_WAIT_MS, STILL_STARTING } from "../src/startConfirm";
import { mountRepoPane } from "../src/repoPane";
import { bumpOf, closes, raises } from "../src/bumps";
import { item, overview } from "./attentionFixtures";
import { alert, before, branch, calm, DAY, NOW, pr, repo } from "./gitFixtures";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);
vi.mock("../src/boxHealth", () => ({ openCleanup: vi.fn(() => true) }));

type Reply = { ok: boolean; status: number; body: unknown };
const ok = (body: unknown): Reply => ({ ok: true, status: 200, body });
const refused = (status: number, message: string, extra: object = {}): Reply => ({ ok: false, status, body: { error: { code: "refused", message, ...extra } } });

const WEB = "https://github.com/contoso/web";
const card = (number: number, fields: Partial<PrCard> = {}): PrCard => ({
  repo: "contoso/web",
  number,
  url: `${WEB}/pull/${number}`,
  title: `Bump thing ${number}`,
  state: "open",
  draft: false,
  author: "contoso-dev",
  head_ref: "topic",
  base_ref: "main",
  head_sha: "abc1234def",
  updated_at: before(2 * DAY),
  ci: { state: "passing", passing: 3, failing: 0, pending: 0, total: 3 },
  mergeable: { state: "clean", detail: "No conflicts" },
  review: { state: "none", approvals: 0, changes_requested: 0, requested: [] },
  merge: { methods: ["squash", "merge"], default_method: "squash", recommended_method: "squash", recommended_reason: "One commit.", allowed: true, reason: null },
  additions: 4,
  deletions: 2,
  changed_files: 2,
  ...fields,
});
const shut = (reason: string) => ({ ...card(1).merge, allowed: false, reason });

let routes: Record<string, () => Reply | Promise<Reply>>;
let sent: string[];
let bodies: unknown[];
let host: HTMLElement;
let panel: HTMLElement;
let stop: () => void = () => undefined;
const openSession = vi.fn(async () => undefined);
const openExternal = vi.fn(async () => undefined);
const context = {
  view: "fabric",
  server: {
    request: async ({ method, path, body }: { method: string; path: string; body?: unknown }) => {
      sent.push(`${method} ${path}`);
      if (method === "POST") bodies.push(body);
      const found = routes[`${method} ${path.split("?")[0]}`];
      return found ? found() : refused(500, `unexpected ${method} ${path}`);
    },
  },
  navigation: { openSession, openExternal, openPage: vi.fn() },
} as unknown as ExtensionContext;

const settle = async () => {
  for (let i = 0; i < 6; i++) await new Promise<void>((resolve) => setTimeout(resolve, 0));
};
const ready = (n: number, fields: Partial<AttentionItem> = {}) =>
  item(`ready-${n}`, { kind: "pr-ready", tone: "review", title: `Merge #${n} Bump thing ${n}`, url: `${WEB}/pull/${n}`, actions: ["review", "merge", "dismiss"], ...fields });
const failing = (n: number, fields: Partial<AttentionItem> = {}) =>
  item(`failing-${n}`, { title: `Fix #${n} Bump thing ${n}`, url: `${WEB}/pull/${n}`, actions: ["review", "fix", "dismiss"], fix_note: "Pushes a fix.", ...fields });
const toFix = () => item("alerts", { kind: "alerts-fix", title: "Dependabot alerts", url: `${WEB}/security/dependabot`, actions: ["review", "fix", "dismiss"], fix_note: "Opens a draft PR." });
const web = (prs: GitPull[], alerts: GitAlert[] = [], fields = {}): GitOverview => calm({ repos: [repo("contoso/web", { prs, alerts, ...fields })] });

/** The page: the Needs you list and, beside it, the open repo. */
async function show(data: GitOverview, items: AttentionItem[], fields = {}): Promise<void> {
  routes["GET /v1/ae/attention"] ??= () => ok(getAttention().data);
  setAttention(overview(items, fields));
  const table = createNeedsTable({ openTab: vi.fn(), hasTab: () => true, openCard: vi.fn(), measure: () => 1000 });
  activateAttention(context, panel, { waiting: false, table: table.hooks });
  stop = mountRepoPane(context, host);
  publishGit({ data, at: NOW, picked: "contoso/web" });
  await settle();
  sent.length = 0;
}
const poll = (data: GitOverview, items?: AttentionItem[]) => {
  if (items) setAttention(overview(items));
  publishGit({ data, error: null, at: Date.now() });
};
const q = <T extends HTMLElement = HTMLElement>(sel: string, root: HTMLElement = host) => root.querySelector<T>(sel);
const rows = () => [...host.querySelectorAll<HTMLElement>("li.rr")];
const row = (words: string) => rows().find((node) => node.querySelector(".gr-line")!.textContent!.includes(words))!;
const line = (words: string) => q<HTMLButtonElement>(".gr-line", row(words))!;
const main = (words: string) => q<HTMLButtonElement>(".rr-main button", row(words));
const word = (words: string) => q(".gr-state", row(words))!.textContent;
const press = async (node: HTMLElement | null | undefined) => {
  node!.focus();
  node!.click();
  await settle();
};
const facts = (words: string) => Object.fromEntries([...row(words).querySelectorAll(".rr-fact")].map((node) => [node.querySelector("dt")!.textContent, node.querySelector("dd")!.textContent]));
const labels = (words: string) => [...row(words).querySelectorAll(".rr-acts button")].map((node) => node.textContent);
const question = (root: HTMLElement) => root.querySelector<HTMLElement>(".pr-confirm");
const reads = () => sent.filter((call) => /^GET \/v1\/ae\/prs\/[^?]+\/\d+$/.test(call));

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  resetPrsState();
  routes = {};
  for (const n of [12, 13, 14, 30, 31, 32, 33, 34, 41, 42, 43, 44, 45, 46, 47, 48, 51, 52, 53, 54, 55, 56, 57, 58]) {
    routes[`GET /v1/ae/prs/contoso/web/${n}`] = () => ok(card(n));
    routes[`GET /v1/ae/prs/contoso/web/${n}/compliance`] = () => ok({ report: null });
  }
  sent = [];
  bodies = [];
  openSession.mockClear();
  openExternal.mockClear();
  setGitReader({ readScope: vi.fn(), saveChip: vi.fn() });
  host = document.createElement("div");
  panel = attentionSection();
  document.body.replaceChildren(panel, host);
});
afterEach(() => {
  stop();
  setGitReader(null);
  deactivateAttention();
  resetStarts();
  document.querySelectorAll(".ae-dialog").forEach((node) => node.remove());
  vi.useRealTimers();
});

describe("a row opens below itself", () => {
  it("one at a time, with the chevron, aria-expanded and Escape", async () => {
    await show(web([pr(12), pr(13)]), []);
    expect(line("#12").getAttribute("aria-expanded")).toBe("false");
    await press(line("#12"));
    expect(line("#12").getAttribute("aria-expanded")).toBe("true");
    expect(q(".rr-panel", row("#12"))!.id).toBe(line("#12").getAttribute("aria-controls"));
    expect(q(".icon-chevron-down", row("#12"))).not.toBeNull();
    await press(line("#13"));
    expect(host.querySelectorAll(".rr-panel")).toHaveLength(1);
    q('[data-focus$="|github"]')!.focus();
    document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(q(".rr-panel")).toBeNull();
    expect(document.activeElement).toBe(line("#13"));
    expect(openExternal).not.toHaveBeenCalled();
  });

  it("reads the card once when it opens, never for a closed row or a poll", async () => {
    let answer: (reply: Reply) => void = () => undefined;
    routes["GET /v1/ae/prs/contoso/web/12"] = () => new Promise((resolve) => (answer = resolve));
    await show(web([pr(12), pr(13)]), []);
    expect(reads()).toEqual([]);
    await press(line("#12"));
    // What the list knows stands there meanwhile.
    expect(facts("#12")).toEqual({ Checks: "Passed", Conflicts: "None", Changes: "Reading...", Updated: "2 days ago" });
    answer(ok(card(12)));
    await settle();
    expect(facts("#12")).toEqual({ Checks: "3 of 3 passed", Conflicts: "None", Changes: "2 files, 6 lines", Updated: "2 days ago" });
    expect(q(".rr-say")!.textContent).toBe("Opened by contoso-dev. Its checks passed and nothing stands in the way.");
    poll(web([pr(12), pr(13), pr(14)]));
    await settle();
    expect(reads()).toEqual(["GET /v1/ae/prs/contoso/web/12"]);
  });

  it("says a failed read, keeps Open on GitHub and reads again when asked", async () => {
    routes["GET /v1/ae/prs/contoso/web/12"] = () => refused(502, "GitHub answered 502.");
    await show(web([pr(12, { checks: "PENDING", merge_state: "UNSTABLE" })]), []);
    await press(line("#12"));
    expect(q(".rr-note")!.textContent).toContain("could not be read");
    expect(facts("#12")).toMatchObject({ Checks: "Running", Changes: "Not known" });
    expect(labels("#12")).toEqual(["Open on GitHub"]);
    routes["GET /v1/ae/prs/contoso/web/12"] = () => ok(card(12));
    await press(q(".rr-again"));
    expect(q(".rr-note")).toBeNull();
    expect(facts("#12").Changes).toBe("2 files, 6 lines");
  });

  it("reads an open row again, once, when the list says something else, and offers no Merge until then", async () => {
    await show(web([pr(12)]), []);
    await press(line("#12"));
    expect(main("#12")).toBeNull();
    expect(labels("#12")).toEqual(["Merge", "Open on GitHub"]);
    let answer: (reply: Reply) => void = () => undefined;
    routes["GET /v1/ae/prs/contoso/web/12"] = () => new Promise((resolve) => (answer = resolve));
    const later = web([pr(12, { checks: "FAILURE", merge_state: "UNSTABLE" })]);
    poll(later);
    expect(facts("#12").Checks).toBe("Failing");
    expect(labels("#12")).toEqual(["Open on GitHub"]);
    await settle();
    expect(reads()).toHaveLength(2);
    answer(ok(card(12, { ci: { state: "failing", passing: 2, failing: 1, pending: 0, total: 3 } })));
    await settle();
    expect(facts("#12").Checks).toBe("1 of 3 failed");
    poll(later);
    await settle();
    expect(reads()).toHaveLength(2);
  });

  it("is not green after a failed read of the list, and says when it was true", async () => {
    await show(web([pr(12)]), []);
    await press(line("#12"));
    expect(q(".gr-state", row("#12"))!.className).toContain("gr-ok");
    publishGit({ error: new Error("bad gateway") });
    expect(word("#12")).toMatch(/^Ready at \d/);
    expect(q(".gr-state", row("#12"))!.className).toContain("gr-muted");
    expect(q(".rr-note")!.textContent).toMatch(/last read at \d.*may be old/);
  });
});

describe("the merge question", () => {
  // The list remembers a merge for the life of the page, so this one has a number of its own.
  it("is the one Needs you asks, and one double press sends one request", async () => {
    await show(web([pr(30), pr(13)]), [ready(30), ready(13)]);
    await press(panel.querySelector<HTMLElement>('[data-focus="ready-13:merge"]'));
    const there = question(panel)!.textContent!;
    expect(question(host)).toBeNull();
    await press(main("#30"));
    expect(question(row("#30"))!.textContent).toBe(there);
    expect(question(row("#30"))!.querySelectorAll("input")).toHaveLength(2);
    // The list does not ask it a second time, and a second Enter merges nothing.
    expect(panel.querySelectorAll(".pr-confirm")).toHaveLength(1);
    expect(document.activeElement!.textContent).toBe("Cancel");
    let answer: (reply: Reply) => void = () => undefined;
    routes["POST /v1/ae/prs/contoso/web/30/merge"] = () => new Promise((resolve) => (answer = resolve));
    const go = question(row("#30"))!.querySelector<HTMLButtonElement>(".btn-primary")!;
    go.click();
    go.click();
    // A poll while it runs keeps the row, and Needs you cannot start a second one.
    poll(web([pr(30), pr(13), pr(14)]), [ready(30), ready(13), ready(14)]);
    expect(question(row("#30"))!.querySelector(".btn-primary")).toBe(go);
    expect(panel.querySelector<HTMLButtonElement>('[data-focus="ready-30:merge"]')!.disabled).toBe(true);
    answer(ok({ merged: true, repo: "contoso/web", number: 30, method: "squash", sha: "a1b2c3d4e5", message: "", session: null }));
    await settle();
    expect(sent.filter((call) => call.startsWith("POST"))).toEqual(["POST /v1/ae/prs/contoso/web/30/merge"]);
    expect(word("#30")).toBe("Merged");
    expect(q(".gr-note", row("#30"))!.textContent).toBe("Merged #30 (squashed) a1b2c3d");
    expect(document.activeElement).toBe(line("#13"));
    // It goes with the next answer that no longer holds it.
    poll(web([pr(13)]), [ready(13)]);
    expect(rows()).toHaveLength(1);
    expect(q(".rr-gone")).toBeNull();
  });

  it("stands through a poll with its method, beside an open row", async () => {
    await show(web([pr(12), pr(13)]), [ready(12)]);
    await press(line("#13"));
    await press(main("#12"));
    question(host)!.querySelector<HTMLInputElement>('input[value="merge"]')!.click();
    question(host)!.querySelector<HTMLElement>(".btn-primary")!.focus();
    poll(web([pr(12), pr(13), pr(14)]));
    expect(question(host)!.querySelector<HTMLInputElement>('input[value="merge"]')!.checked).toBe(true);
    expect(document.activeElement!.textContent).toBe("Merge into main");
    expect(line("#13").getAttribute("aria-expanded")).toBe("true");
    question(host)!.querySelector<HTMLElement>(".btn-quiet")!.click();
    expect(question(host)).toBeNull();
    expect(document.activeElement).toBe(main("#12"));
  });

  it("leaves with the repo, and never shows in Needs you", async () => {
    await show(web([pr(12)]), [ready(12)]);
    await press(main("#12"));
    pickRepo(null);
    setAttention(overview([ready(12), failing(14)]));
    expect(question(panel)).toBeNull();
    pickRepo("contoso/web");
    expect(question(host)).toBeNull();
  });

  it("says a refusal inside its row, and keeps it over a poll", async () => {
    await show(web([pr(12)]), [ready(12)]);
    routes["POST /v1/ae/prs/contoso/web/12/merge"] = () => refused(409, "The head moved.", { card: card(12, { merge: shut("A check is running.") }) });
    await press(main("#12"));
    await press(question(host)!.querySelector<HTMLElement>(".btn-primary"));
    expect(row("#12").textContent).toContain("Not merged: The head moved.");
    // Merge is off now, so the focus stays on the row.
    expect(document.activeElement).toBe(line("#12"));
    expect(main("#12")!.disabled).toBe(true);
    poll(web([pr(12), pr(13)]));
    expect(row("#12").textContent).toContain("Not merged: The head moved.");
  });
});

describe("which buttons", () => {
  it("an unlisted pull request offers what its card allows", async () => {
    await show(web([pr(12), pr(13, { merge_state: "BEHIND" })]), []);
    expect(main("#12")).toBeNull();
    await press(line("#12"));
    expect(labels("#12")).toEqual(["Merge", "Open on GitHub"]);
    await press(q(".rr-offers button"));
    expect(question(row("#12"))!.nextElementSibling!.className).toBe("rr-panel");
    poll(web([pr(12), pr(13, { merge_state: "BEHIND" }), pr(14)]));
    expect(question(row("#12"))).not.toBeNull();
    routes["POST /v1/ae/prs/contoso/web/12/merge"] = () => ok({ merged: true, repo: "contoso/web", number: 12, method: "squash", sha: null, message: "", session: null });
    await press(question(host)!.querySelector<HTMLElement>(".btn-primary"));
    expect(word("#12")).toBe("Merged");
    routes["GET /v1/ae/prs/contoso/web/13"] = () => ok(card(13, { mergeable: { state: "behind", detail: "Behind" }, merge: shut("Behind."), update_branch: { allowed: true, reason: null } }));
    routes["POST /v1/ae/prs/contoso/web/13/update-branch"] = () => ok({});
    await press(line("#13"));
    expect(labels("#13")).toEqual(["Update branch", "Open on GitHub"]);
    sent.length = 0;
    // The server still rereads GitHub: the list on the page says so and follows it, though a row here asked.
    routes["GET /v1/ae/attention"] = () => ok({ ...getAttention().data, rereading: true });
    await press(q(".rr-offers button"));
    // Read again after the action, once.
    expect(reads()).toEqual(["GET /v1/ae/prs/contoso/web/13"]);
    expect(panel.textContent).toContain(REREADING_WORDS);
  });

  it("a draft, a view only repo and a viewer who may not act get the facts and the link", async () => {
    await show(web([pr(12, { draft: true }), pr(13)]), []);
    routes["GET /v1/ae/prs/contoso/web/12"] = () => ok(card(12, { draft: true, merge: shut("Draft.") }));
    await press(line("#12"));
    expect(labels("#12")).toEqual(["Open on GitHub"]);
    expect(q(".rr-say")!.textContent).toContain("It is a draft, so it cannot merge yet.");
    setAttention(overview([ready(13)], { can_chat: false }));
    await press(line("#13"));
    expect(main("#13")).toBeNull();
    expect(labels("#13")).toEqual(["Open on GitHub"]);
    setAttention(overview([]));
    publishGit({ data: web([pr(13)], [alert(1, "lodash", "fix")], { view_only: true }) });
    expect(labels("#13")).toEqual(["Open on GitHub"]);
    expect(main("lodash")).toBeNull();
  });

  it("shows Update for one behind its base, which updates on GitHub with no chat, and the chat that has a failing one", async () => {
    const chat = { session_id: "s1", title: "Fix the checks", path: "/c/s1", status: "working" as const };
    await show(web([pr(12, { merge_state: "BEHIND" }), pr(13, { checks: "FAILURE", merge_state: "UNSTABLE" })]), [
      failing(12, { kind: "pr-update", title: "Update #12 Bump thing 12" }),
      failing(13, { working: chat }),
    ]);
    expect(main("#12")!.textContent).toBe("Update");
    expect(main("#13")).toBeNull();
    expect(word("#13")).toBe("Checks failing, in a chat");
    await press(line("#13"));
    await press(q(".attn-open-chat"));
    expect(openSession).toHaveBeenCalledWith("s1");
  });

  it("starts a Fix through the list's own dialog, once", async () => {
    await show(web([pr(12, { checks: "FAILURE", merge_state: "UNSTABLE" })]), [failing(12)]);
    routes["POST /v1/ae/attention/session"] = () => ok({ session_id: "s2", path: "/c/s2", existing: false });
    await press(main("#12"));
    const start = [...document.querySelectorAll<HTMLButtonElement>(".ae-dialog button")].find((node) => node.textContent === "Start Fix chat")!;
    expect(sent.some((call) => call.startsWith("POST"))).toBe(false);
    start.click();
    start.click();
    await settle();
    expect(sent.filter((call) => call.startsWith("POST"))).toHaveLength(1);
    expect(word("#12")).toBe("Checks failing, in a chat");
    // The list on the same page knows it too.
    expect(panel.textContent).toContain("Claude is on it");
  });
});

describe("alerts", () => {
  const bump = (n: number, fields: Partial<GitPull> = {}) => pr(n, { title: "deps(deps): bump lodash from 1.4.0 to 2.0.0", author: "dependabot", cross_repo: false, ...fields });

  it("a group says what it is, what its Fix takes on, and which pull request fixes it", async () => {
    const alerts = [alert(1, "lodash", "fix"), alert(2, "lodash", "fix", { severity: "CRITICAL", patched: "2.4.0" }), alert(3, "qs", "fix"), alert(4, "undici", "waiting")];
    routes["GET /v1/ae/prs/contoso/web/12"] = () => ok(card(12, { head_ref: "dependabot/npm_and_yarn/lodash-2.0.0" }));
    await show(web([bump(12)], alerts), [toFix(), ready(12)]);
    // One button beside the heading takes on every row, so no row has its own.
    const all = [...host.querySelectorAll("button")].filter((node) => /^Fix/.test(node.textContent!));
    expect(all.map((node) => [node.textContent, node.getAttribute("aria-label")])).toEqual([["Fix all 3", "Fix all 3 alerts of this repo: lodash, qs"]]);
    expect(all[0]!.closest(".rr-lab")!.querySelector("h4")!.textContent).toBe("Alerts");
    expect(main("2 alerts")).toBeNull();
    expect(main("undici")).toBeNull();
    await press(line("2 alerts"));
    expect(reads()).toEqual([]);
    expect(labels("2 alerts")).toEqual(["Review", "Open on GitHub"]);
    expect(facts("2 alerts")).toEqual({
      Package: "lodash (npm)",
      Installed: "1.4.0",
      "Fixed in": "2.0.0, 2.4.0",
      Where: "package-lock.json",
      "Worst severity": "Critical",
      Opened: "5 days ago",
    });
    expect(q(".rr-go")!.textContent).toBe("Pull request #12 raises lodash to 2.0.0");
    await press(q(".rr-go"));
    expect(line("#12").getAttribute("aria-expanded")).toBe("true");
    expect(document.activeElement).toBe(line("#12"));
    expect(q(".rr-say")!.textContent).toContain("Dependabot raises lodash by a major version. That closes the alert below.");
    // Known now, so the alert's own row says it too.
    await press(line("2 alerts"));
    expect(q(".rr-go")!.textContent).toBe("Pull request #12 raises lodash to 2.0.0, which fixes 1 of the 2");
  });

  it("one alert alone just says Fix", async () => {
    await show(web([], [alert(1, "lodash", "fix")]), [toFix()]);
    expect(main("lodash")!.textContent).toBe("Fix");
  });

  it("links a pull request only on Dependabot's own title, folder and version", () => {
    const at = alert(1, "lodash", "fix");
    expect(raises(bump(1), at)).toBe(true);
    expect(raises(bump(1, { title: "Bump lodash from 1.4.0 to 1.9.9" }), at)).toBe(false);
    expect(raises(bump(1, { title: "Bump lodash from 1.4.0 to 2.0.0-rc.1" }), at)).toBe(false);
    expect(raises(bump(1, { title: "Bump lodash from 1.4.0 to 2.0.0 in /app" }), at)).toBe(false);
    expect(raises(bump(1, { title: "Bump lodash from 1.4.0 to 2.0.0 in /app" }), { ...at, manifest: "app/package-lock.json" })).toBe(true);
    // It closes the alert only from Dependabot's branch for the same ecosystem, into the default branch.
    const from = { head_ref: "dependabot/npm_and_yarn/lodash-2.0.0", base_ref: "main" };
    expect(closes(bump(1), at, from, "main")).toBe(true);
    expect(closes(bump(1), at, null, "main")).toBe(false);
    expect(closes(bump(1), at, { ...from, base_ref: "release" }, "main")).toBe(false);
    expect(closes(bump(1), at, { ...from, head_ref: "dependabot/pip/lodash-2.0.0" }, "main")).toBe(false);
    expect(closes(bump(1), { ...at, ecosystem: "PIP" }, from, "main")).toBe(false);
    expect(closes(bump(1, { cross_repo: undefined }), at, from, "main")).toBe(false);
    expect(bumpOf(bump(1, { author: "dependabot-helper" }))).toBeNull();
    expect(bumpOf(bump(1, { cross_repo: true }))).toBeNull();
    expect(bumpOf(bump(1, { title: "Bump the major group across 1 directory with 7 updates" }))).toBeNull();
  });
});

describe("when the list changes under an open row", () => {
  it("closes one that is gone with one line, and hands the focus on", async () => {
    await show(web([pr(12), pr(13)]), []);
    await press(line("#12"));
    poll(web([pr(13)]));
    expect(q(".rr-gone")!.textContent).toBe("#12 is no longer open: it was merged or closed.");
    expect(document.activeElement).toBe(line("#13"));
    await press(line("#13"));
    expect(q(".rr-gone")).toBeNull();
    poll(web([], [], { branches: [branch("feat/new", DAY)] }));
    expect(document.activeElement!.textContent).toBe("Pull requests");
    expect(q(".rr-gone")!.textContent).toContain("#13");
  });

  it("does not call a cut or unread one closed", async () => {
    await show(web([pr(12)], [alert(1, "lodash", "fix")]), []);
    await press(line("#12"));
    poll({ ...web([], [alert(1, "lodash", "fix")]), list_cut: true });
    expect(q(".rr-gone")!.textContent).toContain("shortened list");
    await press(line("lodash"));
    poll(web([], [alert(1, "lodash", "waiting")]));
    expect(q(".rr-gone")!.textContent).toBe("lodash is fixed on main now and waits on GitHub.");
    poll(web([pr(12)]));
    await press(line("#12"));
    poll(web([], [], { error: "GitHub answered 502." }));
    expect(q(".rr-gone")!.textContent).toBe("#12 is not known now: the repo could not be read.");
  });

  it("draws nothing again when nothing changed", async () => {
    const data = web([pr(12)]);
    await show(data, [ready(12)]);
    await press(line("#12"));
    const was = line("#12");
    poll({ ...data }, [ready(12)]);
    expect(line("#12")).toBe(was);
  });
});

/** An answer the test gives when it wants to. */
const later = (route: string): ((reply: Reply) => Promise<void>) => {
  let answer: (reply: Reply) => void = () => undefined;
  routes[route] = () => new Promise((resolve) => (answer = resolve));
  return async (reply) => {
    answer(reply);
    await settle();
  };
};
const CARD = (n: number) => `GET /v1/ae/prs/contoso/web/${n}`;
const MERGE = (n: number) => `POST /v1/ae/prs/contoso/web/${n}/merge`;
const mergedReply = (number: number) => ok({ merged: true, repo: "contoso/web", number, method: "squash", sha: null, message: "", session: null });
const posts = () => sent.filter((call) => call.startsWith("POST"));
const moved = (n: number) => pr(n, { updated_at: before(DAY) });
const go = () => question(host)!.querySelector<HTMLButtonElement>(".btn-primary")!;
const there = (id: string) => panel.querySelector<HTMLButtonElement>(`[data-focus="${id}:merge"]`);

describe("a merge question belongs to one commit", () => {
  const cases: Array<[string, Partial<PrCard>, string]> = [
    ["new commits", { head_sha: "ffff999" }, "New commits arrived. Press Merge again to merge them."],
    ["a draft", { draft: true, merge: shut("Draft.") }, "It is a draft now"],
    ["a closed one", { state: "closed", merge: shut("Closed.") }, "closed"],
  ];
  for (const [name, fields, words] of cases)
    for (const listed of [true, false])
      it(`${name} closes it, ${listed ? "for an item of Needs you" : "for a plain row"}`, async () => {
        await show(web([pr(12)]), listed ? [ready(12)] : []);
        if (!listed) await press(line("#12"));
        await press(listed ? main("#12") : q(".rr-offers button"));
        expect(question(host)).not.toBeNull();
        const answer = later(CARD(12));
        if (listed) await press(line("#12"));
        poll(web([moved(12)]), listed ? [ready(12)] : []);
        await settle();
        // It stands while the pull request is read again, and its last button waits.
        expect(go().disabled).toBe(true);
        go().click();
        await answer(ok(card(12, fields)));
        expect(question(host)).toBeNull();
        expect(row("#12").textContent).toContain(words);
        expect(posts()).toEqual([]);
        // It does not come back by itself.
        routes[CARD(12)] = () => ok(card(12));
        poll(web([pr(12)]), listed ? [ready(12)] : []);
        await settle();
        expect(question(host)).toBeNull();
      });

  it("sends the commit it was asked on", async () => {
    await show(web([pr(31)]), [ready(31)]);
    routes[MERGE(31)] = () => mergedReply(31);
    await press(main("#31"));
    await press(go());
    expect(bodies).toEqual([expect.objectContaining({ sha: "abc1234def" })]);
  });

  it("the same commit after a new read keeps it", async () => {
    await show(web([pr(12)]), [ready(12)]);
    await press(main("#12"));
    poll(web([moved(12)]), [ready(12)]);
    await settle();
    expect(go().disabled).toBe(false);
  });
});

describe("a merge question never comes or goes by surprise", () => {
  it("leaving the repo before the card is read drops the press", async () => {
    await show(web([pr(12)]), [ready(12)]);
    const answer = later(CARD(12));
    await press(main("#12"));
    pickRepo(null);
    await answer(ok(card(12)));
    pickRepo("contoso/web");
    await settle();
    expect(question(host)).toBeNull();
    expect(question(panel)).toBeNull();
  });

  it("a row that goes takes its press and its question along", async () => {
    await show(web([pr(12), pr(13)]), [ready(12), ready(13)]);
    const answer = later(CARD(12));
    await press(main("#12"));
    poll(web([pr(13)]), [ready(13)]);
    poll(web([pr(12), pr(13)]), [ready(12), ready(13)]);
    await answer(ok(card(12)));
    expect(question(host)).toBeNull();
    await press(main("#13"));
    expect(question(row("#13"))).not.toBeNull();
    poll(web([pr(12)]), [ready(12)]);
    poll(web([pr(12), pr(13)]), [ready(12), ready(13)]);
    await settle();
    expect(document.querySelector(".pr-confirm")).toBeNull();
  });

  it("a card is old when the list changed while it was read", async () => {
    await show(web([pr(12)]), [ready(12)]);
    const answer = later(CARD(12));
    await press(main("#12"));
    poll(web([moved(12)]), [ready(12)]);
    routes[CARD(12)] = () => new Promise(() => undefined);
    await answer(ok(card(12)));
    expect(question(host)?.querySelector<HTMLButtonElement>(".btn-primary")?.disabled ?? true).toBe(true);
    expect(posts()).toEqual([]);
  });

  it("Escape closes it in Needs you as in the row, and gives Merge the focus back", async () => {
    await show(web([pr(12)]), [ready(12)]);
    // The focus needs an open group.
    const group = panel.querySelector(".nt-rows")!.parentElement!.querySelector<HTMLElement>('[aria-expanded="false"]:not(.nt-toggle)');
    if (group) await press(group);
    for (const [root, merge] of [[panel, () => there("ready-12")], [host, () => main("#12")]] as const) {
      await press(merge());
      const cancel = question(root)!.querySelector<HTMLElement>(".btn-quiet")!;
      cancel.focus();
      cancel.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      expect(question(root)).toBeNull();
      expect(document.activeElement).toBe(merge());
    }
  });

  it("says nothing when Needs you asks instead", async () => {
    await show(web([pr(12)]), [ready(12)]);
    await press(main("#12"));
    await press(there("ready-12"));
    expect(question(host)).toBeNull();
    expect(question(panel)).not.toBeNull();
    expect(row("#12").textContent).not.toContain("closed");
  });

  it("a draft, a closed or a merged one offers nothing, whatever Needs you holds", async () => {
    await show(web([pr(12, { draft: true }), pr(13), pr(14)]), [ready(12), failing(13), ready(14)]);
    expect(main("#12")).toBeNull();
    routes[CARD(13)] = () => ok(card(13, { state: "closed", merge: shut("Closed.") }));
    await press(line("#13"));
    expect(main("#13")).toBeNull();
    expect(labels("#13")).toEqual(["Open on GitHub"]);
    expect(word("#13")).toBe("Closed");
    routes[CARD(14)] = () => ok(card(14, { state: "merged", merge: shut("Merged.") }));
    await press(line("#14"));
    expect(main("#14")).toBeNull();
    expect(word("#14")).toBe("Merged");
  });
});

describe("after a merge", () => {
  const start = async (n: number) => {
    await show(web([pr(n)]), [ready(n)]);
    const answer = later(MERGE(n));
    await press(main(`#${n}`));
    await press(go());
    return answer;
  };
  const reread = () => sent.filter((call) => call.startsWith("GET /v1/ae/attention")).length;

  it("an item that left the list meanwhile is no failure", async () => {
    const answer = await start(32);
    poll(web([]), []);
    await answer(mergedReply(32));
    expect(document.body.textContent).not.toContain("Not merged");
    expect(reread()).toBeGreaterThan(0);
  });

  it("a pane that was left is no failure, and Needs you stops offering Merge", async () => {
    const answer = await start(33);
    pickRepo(null);
    routes["GET /v1/ae/attention"] = () => new Promise(() => undefined);
    await answer(mergedReply(33));
    expect(document.body.textContent).not.toContain("Not merged");
    expect(there("ready-33")).toBeNull();
    expect(reread()).toBe(1);
  });

  it("an older answer that still lists it does not open it again", async () => {
    // Merged as a plain row; an older answer of Needs you brings its item after that.
    await show(web([pr(34)]), []);
    routes[MERGE(34)] = () => mergedReply(34);
    await press(line("#34"));
    await press(q(".rr-offers button"));
    await press(go());
    await settle();
    poll(web([pr(34)]), [ready(34)]);
    await settle();
    expect(word("#34")).toBe("Merged");
    expect(main("#34")).toBeNull();
  });
});

describe("one press, one request", () => {
  it("a lost start answer says Still starting, and a second press sends nothing", async () => {
    await show(web([pr(12, { checks: "FAILURE", merge_state: "UNSTABLE" })]), [failing(12)]);
    routes["POST /v1/ae/attention/session"] = () => ({ ok: false, status: 504, body: null });
    await press(main("#12"));
    [...document.querySelectorAll<HTMLButtonElement>(".ae-dialog button")].find((node) => node.textContent === "Start Fix chat")!.click();
    await settle();
    expect(row("#12").textContent).toContain(STILL_STARTING);
    expect(row("#12").textContent).not.toContain("Could not start");
    expect(main("#12")!.disabled).toBe(true);
    main("#12")!.click();
    expect(posts()).toHaveLength(1);
  });

  it("a branch update runs once over a redraw, and its refusal is said on the new row", async () => {
    await show(web([pr(13, { merge_state: "BEHIND" })]), []);
    routes[CARD(13)] = () => ok(card(13, { mergeable: { state: "behind", detail: "Behind" }, merge: shut("Behind."), update_branch: { allowed: true, reason: null } }));
    await press(line("#13"));
    const answer = later("POST /v1/ae/prs/contoso/web/13/update-branch");
    await press(q("[data-update]"));
    poll(web([pr(13, { merge_state: "BEHIND" }), pr(14)]));
    await settle();
    const again = q<HTMLButtonElement>("[data-update]")!;
    expect(again.disabled).toBe(true);
    again.click();
    expect(row("#13").textContent).toContain("The branch update is on its way.");
    await answer(refused(409, "The branch is protected."));
    expect(posts()).toHaveLength(1);
    expect(row("#13").textContent).toContain("Branch not updated: The branch is protected.");
    expect(q<HTMLButtonElement>("[data-update]")!.disabled).toBe(false);
  });
});

describe("what a row claims", () => {
  const bump = (n: number) => pr(n, { title: "deps(deps): bump lodash from 1.4.0 to 2.0.0", author: "dependabot", cross_repo: false });
  const from = { head_ref: "dependabot/npm_and_yarn/lodash-2.0.0" };

  it("a merge that closes the alert moves it to GitHub at once, and out of the counts", async () => {
    routes[CARD(35)] = () => ok(card(35, from));
    routes[`${CARD(35)}/compliance`] = () => ok({ report: null });
    routes[MERGE(35)] = () => mergedReply(35);
    const alerts = [alert(71, "lodash", "fix"), alert(2, "qs", "fix"), alert(3, "semver", "fix")];
    const fix = () => ({ ...toFix(), title: "3 Dependabot alerts: lodash and 2 more packages" });
    await show(web([bump(35)], alerts), [fix(), ready(35)]);
    const all = () => q(".rr-lab .rr-main button")!.textContent;
    expect(all()).toBe("Fix all 3");
    await press(main("#35"));
    await press(go());
    expect(word("1 alert, lodash")).toBe("Waiting on GitHub");
    expect(row("1 alert, lodash").textContent).toContain("fixed by #35");
    expect(all()).toBe("Fix all 2");
    await press(line("1 alert, lodash"));
    expect(q(".rr-say")!.textContent).toContain("Pull request #35 fixed it on main; GitHub still has to close the alert.");
  });

  it("a pull request that does not close the alert leaves it to fix", async () => {
    routes[CARD(36)] = () => ok(card(36, { ...from, base_ref: "release" }));
    routes[`${CARD(36)}/compliance`] = () => ok({ report: null });
    routes[MERGE(36)] = () => mergedReply(36);
    await show(web([bump(36)], [alert(6, "lodash", "fix")]), [toFix(), ready(36)]);
    await press(main("#36"));
    await press(go());
    expect(word("1 alert, lodash")).toBe("To fix");
  });

  it("Fix all counts what the item counts when the list was cut", async () => {
    const alerts = [alert(1, "lodash", "fix"), alert(2, "qs", "fix")];
    await show({ ...web([], alerts), list_cut: true }, [{ ...toFix(), title: "9 Dependabot alerts: lodash and 4 more packages" }]);
    await press(q(".rr-lab button"));
    expect(q(".rr-lab button")!.textContent).toBe("Fix all 9");
    const list = [...document.querySelectorAll(".attn-fix-list li")].map((node) => node.textContent);
    expect(list).toEqual(["lodash, 1 alert", "qs, 1 alert", "7 more alerts the shortened list does not name"]);
  });

  it("says how many alerts of a group have no fix yet", async () => {
    await show(web([], [alert(1, "lodash", "fix"), alert(2, "lodash", "fix"), alert(3, "lodash", "fix", { patched: null })]), []);
    await press(line("lodash"));
    expect(q(".rr-say")!.textContent).toContain("Raising it to 2.0.0 fixes 2 of them; the other 1 has no fix yet.");
  });

  it("does not say when a fix landed that nobody dated", async () => {
    await show(web([], [alert(1, "lodash", "waiting", { waiting_since: null })]), []);
    await press(line("lodash"));
    expect(q(".rr-say")!.textContent).toContain("The fix is on main; GitHub");
    expect(q(".gr-note", row("lodash"))!.textContent).toBe("fixed on main");
  });

  it("unknown checks and a card that could not be read are not known, never none", async () => {
    await show(web([pr(12, { checks: null }), pr(13, { checks: null })]), []);
    routes[CARD(12)] = () => ok(card(12, { ci: { state: "unknown" as never, passing: 0, failing: 0, pending: 0, total: 0 } }));
    routes[CARD(13)] = () => refused(502, "GitHub answered 502.");
    for (const n of ["#12", "#13"]) {
      await press(line(n));
      expect(q(".rr-say")!.textContent).toContain("Checks not known.");
      expect(q(".rr-say")!.textContent).not.toContain("nothing stands in the way");
    }
    expect(facts("#13").Checks).toBe("Not known");
  });

  it("a severity is one word on the closed row, and a snooze says when it ends and still merges", async () => {
    const asleep = ready(12, { snoozed: { at: before(DAY), until: new Date(NOW + 3 * DAY).toISOString() } });
    await show(web([pr(12)], [alert(1, "lodash", "fix", { severity: "HIGH" })]), [], { snoozed: [asleep] });
    expect(q(".rr-sev-out", row("lodash"))!.textContent).toBe("High");
    expect(q(".rr-sev-in", row("lodash"))!.textContent).toBe("High");
    expect(q(".gr-note", row("#12"))!.textContent).toMatch(/snoozed until \w+/);
    expect(main("#12")!.textContent).toBe("Merge");
    await press(line("#12"));
    expect(q(".rr-panel")!.textContent).toMatch(/Snoozed until \w+/);
    await press(main("#12"));
    expect(question(row("#12"))).not.toBeNull();
  });

  it("a draft with conflicts says who acts next", async () => {
    await show(web([pr(12, { draft: true, merge_state: "DIRTY" })]), []);
    routes[CARD(12)] = () => ok(card(12, { draft: true, mergeable: { state: "conflicted", detail: "Conflicts" }, merge: shut("Draft.") }));
    await press(line("#12"));
    expect(q(".rr-say")!.textContent).toContain("contoso-dev has to bring it up to date and mark it ready first.");
  });

  it("one row gives one age, the list's own", async () => {
    routes[CARD(12)] = () => ok(card(12, { updated_at: before(20 * DAY) }));
    await show(web([pr(12)]), []);
    await press(line("#12"));
    expect(facts("#12").Updated).toBe("2 days ago");
  });

  it("a path breaks at its slashes", async () => {
    await show(web([], [alert(1, "lodash", "fix", { manifest: "packages/demo/package-lock.json" })]), []);
    await press(line("lodash"));
    const where = [...host.querySelectorAll(".rr-fact dd")].find((node) => node.textContent!.includes("packages/"))!;
    expect(where.innerHTML).toBe("packages/<wbr>demo/<wbr>package-lock.json");
  });

  it("Read again shows that it runs, and when it last tried", async () => {
    routes[CARD(12)] = () => refused(502, "GitHub answered 502.");
    await show(web([pr(12)]), []);
    await press(line("#12"));
    expect(q(".rr-note")!.textContent).toMatch(/Last tried at \d+:\d\d/);
    const answer = later(CARD(12));
    q(".rr-again")!.focus();
    await press(q(".rr-again"));
    expect(q(".rr-again")!.textContent).toBe("Reading...");
    expect(document.activeElement).toBe(q(".rr-again"));
    vi.setSystemTime(NOW + 5 * 60_000);
    q(".rr-again")!.click();
    expect(reads()).toHaveLength(2);
    await answer(refused(502, "GitHub answered 502."));
    expect(q(".rr-again")!.textContent).toBe("Read again");
  });
});

describe("the pane", () => {
  it("draws its rows again when the same answer comes back", async () => {
    const data = web([pr(12)]);
    await show(data, []);
    publishGit({ data: null });
    expect(rows()).toHaveLength(0);
    publishGit({ data, picked: "contoso/web" });
    expect(rows()).toHaveLength(1);
  });

  it("puts the pressed row back where it was after a draw", async () => {
    const scroller = document.createElement("div");
    scroller.style.overflowY = "auto";
    document.body.append(scroller);
    scroller.append(host);
    Object.defineProperty(scroller, "scrollHeight", { value: 5000 });
    Object.defineProperty(scroller, "clientHeight", { value: 700 });
    await show(web([pr(12)], [alert(1, "lodash", "fix")]), []);
    scroller.scrollTop = 900;
    // A browser moves the page while the pane is empty: the old row is seen at 300, the new one at 1,200.
    const old = row("lodash");
    const rect = vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      const top = this === old ? 300 : 1200;
      return { top, bottom: top + 50, left: 0, right: 0, width: 0, height: 50, x: 0, y: top, toJSON: () => null };
    });
    line("lodash").click();
    rect.mockRestore();
    expect(line("lodash").getAttribute("aria-expanded")).toBe("true");
    expect(scroller.scrollTop).toBe(1800);
  });

  it("a refresh asked by a row that was left still lets Needs you follow the server", async () => {
    await show(web([pr(13, { merge_state: "BEHIND" })]), []);
    routes[CARD(13)] = () => ok(card(13, { mergeable: { state: "behind", detail: "Behind" }, merge: shut("Behind."), update_branch: { allowed: true, reason: null } }));
    routes["POST /v1/ae/prs/contoso/web/13/update-branch"] = () => ok({});
    await press(line("#13"));
    const answer = later("GET /v1/ae/attention");
    await press(q("[data-update]"));
    stop();
    stop = mountRepoPane(context, host);
    await answer(ok({ ...getAttention().data, rereading: true }));
    expect(panel.textContent).toContain(REREADING_WORDS);
  });
});

describe("a merge whose answer got lost", () => {
  const lost = (): Reply => ({ ok: false, status: 504, body: null });
  const tick = (ms = 0) => vi.advanceTimersByTimeAsync(ms);
  const faked = () => vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"], now: NOW });
  /** Ask on the row or in Needs you, then answer yes into a lost line. */
  const press504 = async (from: "row" | "panel", n: number) => {
    await show(web([pr(n)]), [ready(n)]);
    routes[MERGE(n)] = lost;
    await press(from === "row" ? main(`#${n}`) : there(`ready-${n}`));
    faked();
    question(from === "row" ? host : panel)!.querySelector<HTMLButtonElement>(".btn-primary")!.click();
    await tick();
  };

  it("says it is checking, then Merged once GitHub shows it", async () => {
    await press504("row", 41);
    expect(row("#41").textContent).toContain(CHECKING);
    expect(row("#41").textContent).not.toContain("Not merged");
    routes[CARD(41)] = () => ok(card(41, { state: "merged" }));
    await tick(START_POLL_MS);
    expect(word("#41")).toBe("Merged");
    expect(document.body.textContent).not.toContain("Not merged");
  });

  it("says Not merged only after the wait, still open at the asked commit, and sends nothing meanwhile", async () => {
    await press504("row", 42);
    await tick(START_WAIT_MS - START_POLL_MS * 2);
    expect(row("#42").textContent).toContain(CHECKING);
    expect(row("#42").textContent).not.toContain("Not merged");
    question(host)!.querySelector<HTMLButtonElement>(".btn-primary")!.click();
    expect(there("ready-42")!.disabled).toBe(true);
    there("ready-42")!.click();
    await tick(START_POLL_MS * 4);
    expect(row("#42").textContent).toContain("Not merged: GitHub still shows it open.");
    expect(main("#42")!.disabled).toBe(false);
    expect(posts()).toHaveLength(1);
  });

  it("gives no verdict while GitHub cannot be read", async () => {
    await press504("row", 43);
    routes[CARD(43)] = lost;
    await tick(START_WAIT_MS * 3);
    expect(row("#43").textContent).toContain(CHECKING);
    expect(row("#43").textContent).not.toContain("Not merged");
    routes[CARD(43)] = () => ok(card(43, { state: "merged" }));
    await tick(START_WAIT_MS);
    expect(word("#43")).toBe("Merged");
    expect(posts()).toHaveLength(1);
  });

  it("is checked the same way from Needs you", async () => {
    await press504("panel", 44);
    expect(panel.textContent).toContain(CHECKING);
    expect(panel.textContent).not.toContain("Not merged");
    routes[CARD(44)] = () => ok(card(44, { state: "merged" }));
    await tick(START_POLL_MS);
    expect(panel.textContent).toContain("Merged #44");
    expect(posts()).toHaveLength(1);
  });
});

describe("what a merge that did not happen says", () => {
  const tick = (ms = 0) => vi.advanceTimersByTimeAsync(ms);
  const lost = (): Reply => ({ ok: false, status: 504, body: null });
  const faked = () => vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"], now: NOW });
  const ask = async (from: "row" | "panel", n: number, reply: () => Reply) => {
    await show(web([pr(n)]), [ready(n)]);
    routes[MERGE(n)] = reply;
    await press(from === "row" ? main(`#${n}`) : there(`ready-${n}`));
  };
  const yes = (root: HTMLElement) => question(root)!.querySelector<HTMLButtonElement>(".btn-primary")!;

  for (const [code, status, n] of [["merge_refused", 502, 51], ["github_not_configured", 503, 52]] as const)
    it(`gives GitHub's reason at once (${code})`, async () => {
      await ask("row", n, () => ({ ok: false, status, body: { error: { code, message: "GitHub did not merge: Nope" } } }));
      await press(yes(host));
      expect(row(`#${n}`).textContent).toContain("Not merged: GitHub did not merge: Nope");
      expect(row(`#${n}`).textContent).not.toContain(CHECKING);
      expect(main(`#${n}`)!.disabled).toBe(false);
    });

  it("asks GitHub itself before it says Not merged", async () => {
    await ask("row", 55, lost);
    faked();
    yes(host).click();
    await tick();
    sent.length = 0;
    await tick(START_WAIT_MS + START_POLL_MS * 2);
    const asked = sent.filter((call) => call.startsWith("GET /v1/ae/prs/contoso/web/55") && !call.includes("compliance"));
    expect(row("#55").textContent).toContain("Not merged: GitHub still shows it open.");
    expect(asked.filter((call) => call.endsWith("?fresh=true")).length).toBeGreaterThan(0);
    expect(asked[0]).not.toContain("fresh");
  });

  for (const [from, n] of [["row", 53], ["panel", 54]] as const)
    it(`turns the other place's Merge on again (asked in the ${from})`, async () => {
      await ask(from, n, () => refused(409, "Head branch was modified"));
      await press(yes(from === "row" ? host : panel));
      expect(main(`#${n}`)!.disabled).toBe(false);
      expect(there(`ready-${n}`)!.disabled).toBe(false);
      expect((from === "row" ? row(`#${n}`) : panel).textContent).toContain("Not merged: Head branch was modified");
    });

  it("still says it after the pane was mounted again", async () => {
    await ask("row", 56, lost);
    faked();
    yes(host).click();
    await tick();
    stop();
    stop = mountRepoPane(context, host);
    await tick(START_WAIT_MS + START_POLL_MS * 2);
    expect(row("#56").textContent).toContain("Not merged: GitHub still shows it open.");
    expect(main("#56")!.disabled).toBe(false);
    expect(posts()).toHaveLength(1);
  });

  it("still says it when Needs you was left and opened again", async () => {
    await ask("panel", 58, () => ({ ok: false, status: 502, body: { error: { code: "merge_refused", message: "GitHub did not merge: Nope" } } }));
    const held = later(MERGE(58));
    await press(yes(panel));
    stop();
    deactivateAttention();
    activateAttention(context, panel, { waiting: false, table: createNeedsTable({ openTab: vi.fn(), hasTab: () => true, openCard: vi.fn(), measure: () => 1000 }).hooks });
    stop = mountRepoPane(context, host);
    setAttention(overview([ready(58)]));
    await settle();
    await held({ ok: false, status: 502, body: { error: { code: "merge_refused", message: "GitHub did not merge: Nope" } } });
    await settle();
    expect(panel.textContent).toContain("Not merged: GitHub did not merge: Nope");
  });

  it("claims nothing after ten minutes without an answer, reads slowly, and frees the row when GitHub answers", async () => {
    await ask("row", 57, lost);
    routes[CARD(57)] = lost;
    faked();
    yes(host).click();
    await tick();
    await tick(UNREAD_MS + START_WAIT_MS * 2);
    expect(row("#57").textContent).toContain(UNREAD);
    expect(row("#57").textContent).not.toContain("Not merged");
    sent.length = 0;
    await tick(SLOW_POLL_MS);
    expect(sent.filter((call) => call === "GET /v1/ae/prs/contoso/web/57?fresh=true")).toHaveLength(1);
    // Not known to be merged or not: no second merge from this page.
    yes(host).click();
    await tick();
    expect(there("ready-57")!.disabled).toBe(true);
    expect(posts()).toHaveLength(0);
    // GitHub answers again, with another commit: the row says so and is itself again.
    routes[CARD(57)] = () => ok(card(57, { head_sha: "ffff999" }));
    await tick(SLOW_POLL_MS);
    expect(row("#57").textContent).toContain("Not merged");
    expect(row("#57").textContent).not.toContain(UNREAD);
    expect(there("ready-57")!.disabled).toBe(false);
  });
});

describe("the counts after a merge", () => {
  const bump = (n: number) => pr(n, { title: "deps(deps): bump lodash from 1.4.0 to 2.0.0", author: "dependabot", cross_repo: false });
  const counted = (n: number) => ({ ...toFix(), title: `${n} Dependabot alerts: qs and more packages` });
  const merge = async (n: number, alerts: GitAlert[], fields = {}) => {
    routes[CARD(n)] = () => ok(card(n, { head_ref: "dependabot/npm_and_yarn/lodash-2.0.0" }));
    routes[`${CARD(n)}/compliance`] = () => ok({ report: null });
    routes[MERGE(n)] = () => mergedReply(n);
    const data = { ...web([bump(n)], alerts), ...fields };
    await show(data, [counted(data.list_cut ? 9 : 3), ready(n)]);
    await press(main(`#${n}`));
    await press(go());
    return data;
  };

  it("an item read since the merge is not counted down again", async () => {
    const alerts = [alert(171, "lodash", "fix"), alert(172, "qs", "fix"), alert(173, "semver", "fix")];
    await merge(37, alerts);
    poll(web([], alerts), [counted(2)]);
    await settle();
    expect(q(".rr-lab .rr-main button")!.textContent).toBe("Fix all 2");
  });

  it("nor when the list was cut", async () => {
    const alerts = [alert(181, "lodash", "fix"), alert(182, "qs", "fix"), alert(183, "semver", "fix")];
    await merge(38, alerts, { list_cut: true });
    expect(q(".rr-lab .rr-main button")!.textContent).toBe("Fix all 8");
    poll({ ...web([], alerts), list_cut: true }, [counted(8)]);
    await settle();
    expect(q(".rr-lab .rr-main button")!.textContent).toBe("Fix all 8");
  });

  it("an answer composed later does not bring the alert back before half an hour", async () => {
    const alerts = [alert(191, "lodash", "fix"), alert(192, "qs", "fix")];
    await merge(39, alerts);
    const again = () => poll({ ...web([], alerts), updated_at: new Date().toISOString() }, [counted(2)]);
    vi.setSystemTime(NOW + 5 * 60_000);
    again();
    await settle();
    expect(word("1 alert, lodash")).toBe("Waiting on GitHub");
    vi.setSystemTime(NOW + 31 * 60_000);
    again();
    await settle();
    expect(word("1 alert, lodash")).toBe("To fix");
  });
});

describe("one place knows what the other does", () => {
  it("a merge from Needs you turns the row's Merge off", async () => {
    await show(web([pr(45)]), [ready(45)]);
    later(MERGE(45));
    await press(there("ready-45"));
    await press(question(panel)!.querySelector<HTMLButtonElement>(".btn-primary"));
    expect(main("#45")!.disabled).toBe(true);
  });

  it("and a merge from the row turns Needs you's off", async () => {
    await show(web([pr(46)]), [ready(46)]);
    later(MERGE(46));
    await press(main("#46"));
    await press(go());
    expect(there("ready-46")!.disabled).toBe(true);
  });

  it("a start still waiting outlives the pane being mounted again", async () => {
    await show(web([pr(47, { checks: "FAILURE", merge_state: "UNSTABLE" })]), [failing(47)]);
    routes["POST /v1/ae/attention/session"] = () => ({ ok: false, status: 504, body: null });
    await press(main("#47"));
    vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"], now: NOW });
    [...document.querySelectorAll<HTMLButtonElement>(".ae-dialog button")].find((node) => node.textContent === "Start Fix chat")!.click();
    await vi.advanceTimersByTimeAsync(0);
    stop();
    stop = mountRepoPane(context, host);
    await vi.advanceTimersByTimeAsync(START_POLL_MS * 2);
    expect(row("#47").textContent).toContain(STILL_STARTING);
    expect(main("#47")!.disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(START_WAIT_MS);
    expect(row("#47").textContent).toContain(NOT_CONFIRMED);
    expect(posts()).toHaveLength(1);
  });

  it("a blocked pull request's Fix does not claim to bring it up to date", async () => {
    const blocked = item("blocked", { kind: "pr-update", title: "#48 Bump thing 48 is blocked", url: `${WEB}/pull/48`, actions: ["fix"] });
    await show(web([pr(48, { merge_state: "BLOCKED" })]), [blocked]);
    await press(main("#48"));
    expect(document.querySelector(".attn-fix-job")!.textContent).toBe(
      "If it waits on a review, names who has to give it and changes nothing; otherwise brings the pull request up to date. It does not merge.",
    );
  });
});
