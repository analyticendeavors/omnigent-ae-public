// The pane beside the repo list (2026-12-22) mounted alone: what is in motion and what is quiet
// before a repo is picked, then the opened repo, each section only when it has rows, every row
// opening the page it always did. Every owner is made up.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GitOverview } from "../src/api";
import { getFilter, resetAttention, setAttention } from "../src/attentionStore";
import { getGit, pickRepo, publishGit, setGitReader } from "../src/gitStore";
import { mountRepoPane } from "../src/repoPane";
import { item, overview } from "./attentionFixtures";
import { alert, before, branch, busy, calm, DAY, NOW, pr, repo } from "./gitFixtures";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

const openExternal = vi.fn(async () => undefined);
let stop: () => void = () => undefined;
let host: HTMLElement;

function show(data: GitOverview, picked: string | null = null): void {
  stop = mountRepoPane({ navigation: { openExternal } } as unknown as ExtensionContext, host);
  publishGit({ data, at: NOW, picked });
}
const q = <T extends HTMLElement = HTMLElement>(sel: string) => host.querySelector<T>(sel);
const rows = (label: string) =>
  [...host.querySelectorAll<HTMLElement>(`ul[aria-label="${label}"] .gr-line`)].map(
    (node) => `${node.querySelector(".gr-title")!.textContent}: ${node.querySelector(".gr-state")!.textContent}`,
  );
const line = (words: string) => [...host.querySelectorAll<HTMLElement>(".gr-line")].find((node) => node.textContent!.includes(words))!;
const labels = () => [...host.querySelectorAll("h4")].map((node) => node.textContent);
const settle = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  resetAttention();
  openExternal.mockClear();
  setGitReader({ readScope: vi.fn(), saveChip: vi.fn() });
  host = document.createElement("div");
  document.body.replaceChildren(host);
});
afterEach(() => {
  stop();
  setGitReader(null);
  resetAttention();
  vi.useRealTimers();
});

describe("before a repo is picked", () => {
  it("shows what is in motion, then what is quiet", () => {
    show(busy());
    expect(q("h3")!.textContent).toBe("In motion");
    expect(rows("In motion")).toHaveLength(4);
    expect(rows("Quiet")).toEqual([
      "1 old branch with no pull request: Over 14 days",
      "1 recent branch with no pull request: Under 14 days",
      "1 branch kept on purpose: Kept",
      "legacy 3 pull requests, 1 alert: View only",
    ]);
  });

  it("a branch row sets the Branches filter, a view only row opens the repo", () => {
    show(busy());
    line("recent branch").click();
    expect(getGit()).toMatchObject({ chip: "branches", reveal: 1 });
    line("legacy").click();
    expect(getGit().picked).toBe("northwind/legacy");
    expect(q(".gr-tag")!.textContent).toBe("View only");
  });

  it("claims nothing about a view only repo whose lists were cut", () => {
    const repos = [repo("northwind/legacy", { view_only: true })];
    show(calm({ repos }));
    expect(rows("Quiet")).toEqual(["legacy with nothing open: View only"]);
    publishGit({ data: calm({ repos, list_cut: true }) });
    expect(rows("Quiet")).toEqual(["legacy, lists shortened: View only"]);
  });

  it("says so when nothing moves, and hides where Git is not set up", () => {
    show(calm());
    expect(q(".gr-pane")!.textContent).toContain("No drafts, no checks running.");
    expect(labels()).toEqual([]);
    publishGit({ data: calm({ configured: false }) });
    expect(q(".gr-pane")!.hidden).toBe(true);
  });
});

describe("an opened repo", () => {
  const about = (id: string, source: "git" | "issues", kind: string, path: string) =>
    item(id, { source, kind, tone: "review", title: `Row ${id}`, url: `https://github.com/contoso/web/${path}`, first_seen: before(3 * DAY) });
  const report = about("r", "issues", "issue", "issues/9");

  it("lists the reports newest first", () => {
    const aged = (id: string, days: number) => ({ ...about(id, "issues", "issue-report", `issues/${days}`), first_seen: new Date(NOW - days * DAY).toISOString() });
    setAttention({ ...overview([]), quiet: [aged("mid", 5), aged("new", 3), aged("old", 13)] });
    show(busy(), "contoso/web");
    expect(rows("Reports")).toEqual(["Row new: 3 d", "Row mid: 5 d", "Row old: 13 d"]);
  });

  it("lists each kind under its own name, only when it has rows", () => {
    setAttention({ ...overview([about("i", "issues", "issue", "issues/4")]), quiet: [report] });
    show(busy(), "contoso/web");
    expect(labels()).toEqual(["Pull requests", "Alerts", "Issues", "Branches", "Reports"]);
    expect(rows("Issues")).toEqual(["Row i: To review"]);
    expect(rows("Reports")).toEqual(["Row r: 3 d"]);
    expect(rows("Branches")).toEqual(["feat/old: Old, 2 months", "feat/new: Recent, 2 d", "feat/kept: Kept"]);
    pickRepo("contoso/api");
    expect(labels()).toEqual(["Alerts"]);
  });

  it("a draft with conflicts says so", () => {
    show(calm({ repos: [repo("contoso/web", { prs: [pr(1, { draft: true, merge_state: "DIRTY" })] })] }), "contoso/web");
    expect(rows("Pull requests")).toEqual(["#1 Bump thing 1: Draft, conflicts"]);
    expect(line("#1").title).toContain("checks passed");
  });

  it("says checks, last update and commits in grey on the row", () => {
    const branches = [branch("feat/old", 60 * DAY, { ahead: 61 }), branch("feat/kept", 90 * DAY, { kept: true })];
    show(calm({ repos: [repo("contoso/web", { prs: [pr(1), pr(2, { checks: "FAILURE", merge_state: "UNSTABLE" })], branches })] }), "contoso/web");
    const notes = () => [...host.querySelectorAll(".gr-note")].map((node) => node.textContent);
    expect(notes()).toEqual(["checks passed, updated 2 days ago", "updated 2 days ago", "61 commits", "last commit 3 months ago"]);
    publishGit({ data: calm({ repos: [repo("contoso/web", { prs: [pr(1, { draft: true })] })] }), picked: null });
    expect(notes()).toEqual(["web, checks passed, updated 2 days ago"]);
    // The phone's one line says the same in fewer words.
    expect(q(".gr-brief")!.textContent).toBe("web · checks passed · 2 days ago");
  });

  it("joins a package's alerts into one line linking the alerts page", async () => {
    show(calm({ repos: [repo("contoso/web", { alerts: [alert(1, "lodash", "fix"), alert(2, "lodash", "fix"), alert(3, "undici", "waiting")] })] }), "contoso/web");
    expect(rows("Alerts")).toEqual(["2 alerts, lodash: To fix", "1 alert, undici: Waiting on GitHub"]);
    // The row opens below itself; what is in it goes to GitHub.
    const github = async (words: string) => {
      line(words).click();
      q('[data-focus$="|github"]')!.click();
      await settle();
      return openExternal.mock.calls.at(-1);
    };
    expect(await github("lodash")).toEqual(["https://github.com/contoso/web/security/dependabot"]);
    expect(await github("undici")).toEqual(["https://github.com/contoso/web/security/dependabot/3"]);
    expect(line("lodash").textContent).toContain("1.4.0 installed, fixed in 2.0.0");
  });

  it("opens GitHub through the host, and shows the URL when the host refuses", async () => {
    show(busy(), "contoso/web");
    q(".gr-open")!.click();
    line("feat/new").click();
    await settle();
    expect(openExternal.mock.calls).toEqual([["https://github.com/contoso/web"], ["https://github.com/contoso/web/tree/feat/new"]]);
    openExternal.mockRejectedValueOnce(new Error("PopupBlocked"));
    line("feat/new").click();
    await settle();
    expect(q(".link-copy")!.textContent).toBe("https://github.com/contoso/web/tree/feat/new");
  });

  it("links to its rows in Needs you, only when it has some", () => {
    show(busy(), "contoso/web");
    expect(q(".gr-needs")).toBeNull();
    setAttention(overview([about("a", "git", "pr-update", "pull/13"), about("b", "git", "pr-update", "pull/18")]));
    expect(q(".gr-needs")!.textContent).toBe("2 in Needs you");
    q(".gr-needs button")!.click();
    expect(getFilter()).toBe("git");
  });

  it("has one link per source, each with its own count", () => {
    setAttention(overview([about("a", "git", "pr-update", "pull/13"), about("b", "issues", "issue", "issues/1"), about("c", "issues", "issue", "issues/2")]));
    show(busy(), "contoso/web");
    const links = [...host.querySelectorAll<HTMLElement>(".gr-needs button")];
    expect(links.map((node) => node.textContent)).toEqual(["1 Git repos", "2 GitHub issues"]);
    links[1]!.click();
    expect(getFilter()).toBe("issues");
  });

  it("lists a waiting item whose row the answer does not hold, under its own kind", () => {
    setAttention(
      overview([
        about("p", "git", "pr-failing", "pull/99"),
        about("a", "git", "alerts-fix", "security/dependabot"),
        about("b", "git", "branch", "tree/feat/gone"),
        about("s", "git", "sweep", "actions/runs/1"),
      ]),
    );
    show(calm({ list_cut: true }), "contoso/web");
    expect(labels()).toEqual(["Pull requests", "Alerts", "Branches", "Other"]);
    expect(rows("Pull requests")).toEqual(["Row p: To review"]);
    expect(q(".gr-pane")!.textContent).toContain("GitHub may hold more");
    // The row is there: the item is not listed a second time.
    publishGit({ data: calm({ repos: [repo("contoso/web", { prs: [pr(99, { checks: "FAILURE", merge_state: "UNSTABLE" })] })] }) });
    expect(rows("Pull requests")).toEqual(["#99 Bump thing 99: Checks failing"]);
  });

  it("never says Nothing open over a cut answer", () => {
    show(calm({ list_cut: true }), "contoso/web");
    expect(q(".gr-pane")!.textContent).not.toContain("Nothing open.");
  });

  it("says a failed refresh too", () => {
    show(busy(), "contoso/web");
    expect(q(".gr-pane-status")).toBeNull();
    publishGit({ error: new Error("bad gateway") });
    expect(q(".gr-pane-status")!.textContent).toMatch(/could not be read/);
  });

  it("gives every row its own focus key", () => {
    show(calm({ repos: [repo("contoso/web", { alerts: ["lodash", "undici"].flatMap((name, n) => [alert(n * 2 + 1, name, "fix"), alert(n * 2 + 2, name, "fix")]) })] }), "contoso/web");
    line("undici").focus();
    publishGit({ at: NOW + 1 });
    expect(document.activeElement).toBe(line("undici"));
  });

  it("tells one package's rows apart when it is both to fix and waiting on GitHub", () => {
    show(calm({ repos: [repo("contoso/web", { alerts: [1, 2, 3, 4].map((n) => alert(n, "lodash", n < 3 ? "fix" : "waiting")) })] }), "contoso/web");
    expect(rows("Alerts")).toEqual(["2 alerts, lodash: To fix", "2 alerts, lodash: Waiting on GitHub"]);
    line("Waiting on GitHub").focus();
    publishGit({ at: NOW + 1 });
    expect(document.activeElement).toBe(line("Waiting on GitHub"));
  });

  it("says why a repo could not be read, and says when nothing is open", () => {
    show(busy(), "northwind/broken");
    expect(q(".gr-error")!.textContent).toMatch(/502/);
    publishGit({ data: calm(), picked: "contoso/web" });
    expect(q(".gr-pane")!.textContent).toContain("Nothing open.");
  });

  it("keeps the focus over a redraw, and Back returns to what is in motion", () => {
    show(calm({ repos: [repo("contoso/web", { branches: [branch("feat/new", DAY)] })] }), "contoso/web");
    line("feat/new").focus();
    publishGit({ data: calm({ repos: [repo("contoso/web", { prs: [pr(1)], branches: [branch("feat/new", DAY)] })] }) });
    expect(document.activeElement).toBe(line("feat/new"));
    // Two buttons, one shown by the width: the page beside the list, or the one standing in for it.
    expect([...host.querySelectorAll(".gr-back")].map((node) => node.getAttribute("title"))).toEqual(["Back to the repos", "Back to In motion"]);
    q(".gr-back-beside")!.click();
    expect(q("h3")!.textContent).toBe("In motion");
  });
});
