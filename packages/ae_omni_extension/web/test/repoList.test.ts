// The repo list (2026-12-22) mounted alone, with no card and no pane: its status words and their
// order, the filter menu that holds every number the tiles used to, search, the quiet repos, and
// what it keeps over a poll's redraw. Every owner is made up.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GitOverview } from "../src/api";
import { getFilter, resetAttention, setAttention } from "../src/attentionStore";
import { CARD_SETTINGS_EVENT } from "../src/board";
import { getGit, publishGit, repoState, setGitReader } from "../src/gitStore";
import { mountRepoList } from "../src/repoList";
import { mountRepoPane } from "../src/repoPane";
import { item, many, overview } from "./attentionFixtures";
import { alert, before, branch, busy, calm, DAY, HOUR, NOW, pr, repo, run, TOTALS } from "./gitFixtures";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

const saveChip = vi.fn();
const readScope = vi.fn();
let stop: () => void = () => undefined;
let host: HTMLElement;

function show(data: GitOverview): HTMLElement {
  const context = { navigation: { openExternal: vi.fn(async () => undefined) } } as unknown as ExtensionContext;
  stop = mountRepoList(context, host);
  publishGit({ data, at: NOW });
  return host;
}
const q = <T extends HTMLElement = HTMLElement>(sel: string) => host.querySelector<T>(sel);
const texts = (sel: string) => [...host.querySelectorAll<HTMLElement>(sel)].map((node) => node.textContent);
const listed = () => [...host.querySelectorAll<HTMLElement>("[data-repo]")].map((node) => `${node.querySelector(".gr-name")!.textContent}: ${node.querySelector(".gr-state")!.textContent}`);
const chip = (id: string) => q(`[data-chip="${id}"]`)!;
const type = (words: string) => {
  const box = q<HTMLInputElement>(".gr-search-input")!;
  box.value = words;
  box.dispatchEvent(new Event("input"));
};
const tick = () => new Promise<void>((resolve) => queueMicrotask(resolve));

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  resetAttention();
  vi.clearAllMocks();
  setGitReader({ readScope, saveChip });
  host = document.createElement("div");
  document.body.replaceChildren(host);
});
afterEach(() => {
  stop();
  setGitReader(null);
  resetAttention();
  vi.useRealTimers();
});

describe("one status word, worst first", () => {
  const word = (fields: Parameters<typeof repo>[1], items: Parameters<typeof repoState>[1] = []) => {
    const { word: said, tone } = repoState(repo("contoso/web", fields), items, NOW);
    return `${said} ${tone}`;
  };
  const review = item("a", { source: "issues", kind: "issue", tone: "review" });

  it("says each kind", () => {
    expect(word({ error: "GitHub answered 502" })).toBe("Not read err");
    expect(word({ prs: [pr(1, { checks: "FAILURE" })] })).toBe("1 failing err");
    expect(word({ alerts: [alert(1, "x", "fix"), alert(2, "y", "fix")] })).toBe("2 alerts err");
    expect(word({ prs: [pr(1, { merge_state: "DIRTY" })] })).toBe("Conflicts err");
    expect(word({}, [review])).toBe("1 to review warn");
    expect(word({ prs: [pr(1, { draft: true, merge_state: "DIRTY" })] })).toBe("Conflicts warn");
    expect(word({ prs: [pr(1)] })).toBe("1 ready ok");
    expect(word({ prs: [pr(1, { draft: true })] })).toBe("1 draft muted");
    expect(word({ branches: [branch("x", DAY)] })).toBe("1 branch muted");
    expect(word({ view_only: true, prs: [pr(1, { checks: "FAILURE" })] })).toBe("View only muted");
    expect(word({})).toBe("Quiet muted");
  });

  it("an item sets the word when the answer does not hold its row", () => {
    const fix = item("a", { kind: "alerts-fix", url: "https://github.com/contoso/web/security/dependabot" });
    expect(word({}, [fix])).toBe("1 urgent err");
    expect(word({ alerts: [alert(1, "x", "fix")] }, [fix])).toBe("1 alert err");
    const failing = item("b", { url: "https://github.com/contoso/web/pull/7" });
    expect(word({ prs: [pr(8)] }, [failing])).toBe("1 urgent err");
    expect(word({ prs: [pr(7, { checks: "FAILURE" })] }, [failing])).toBe("1 failing err");
  });

  it("the worst one wins", () => {
    const everything = {
      prs: [pr(1), pr(2, { draft: true }), pr(3, { merge_state: "DIRTY" }), pr(4, { checks: "FAILURE" })],
      alerts: [alert(1, "x", "fix")],
    };
    expect(word(everything, [review])).toBe("1 failing err");
    expect(word({ ...everything, prs: everything.prs.slice(0, 3) }, [review])).toBe("1 alert err");
    expect(word({ prs: everything.prs.slice(0, 3) }, [review])).toBe("Conflicts err");
    expect(word({ prs: everything.prs.slice(0, 2) }, [review])).toBe("1 to review warn");
    expect(word({ prs: everything.prs.slice(0, 2) })).toBe("1 ready ok");
  });
});

describe("the list", () => {
  it("lists the active repos worst first, and folds the rest under one line", () => {
    show(busy());
    expect(listed()).toEqual(["broken: Not read", "site: Not read", "web: 1 failing", "api: 1 waiting"]);
    const more = q(".gr-quiet")!;
    expect(more.textContent).toBe("1 quiet repo");
    more.click();
    expect(listed().at(-1)).toBe("legacy: View only");
    expect(q(".gr-quiet")!.getAttribute("aria-expanded")).toBe("true");
  });

  it("lists a repo whose only waiting items are issues, also one the Git read does not name", () => {
    const issue = (id: string, name: string) => item(id, { source: "issues", kind: "issue", tone: "review", url: `https://github.com/contoso/${name}/issues/4` });
    setAttention(overview([issue("a", "web"), issue("b", "elsewhere")]));
    show(calm());
    expect(listed()).toEqual(["web: 1 to review", "elsewhere: 1 to review"]);
    expect(chip("active").textContent).toContain("2 issues for you");
  });

  it("counts an item once when the repo is on both lists", () => {
    const twice = { kind: "pr-update", tone: "review", url: "https://github.com/contoso/web/pull/3" } as const;
    setAttention(overview([item("m", { ...twice, source: "git-mine" }), item("c", twice)]));
    show(calm());
    expect(listed()).toEqual(["web: 1 to review"]);
  });

  it("closes an open repo that only a waiting item named, once the item is gone", () => {
    setAttention(overview([item("a", { source: "issues", kind: "issue", url: "https://github.com/contoso/elsewhere/issues/4" })]));
    show(calm());
    q('[data-repo="contoso/elsewhere"]')!.click();
    expect(getGit().picked).toBe("contoso/elsewhere");
    setAttention(overview([]));
    expect(getGit().picked).toBeNull();
  });

  it("says in red which account could not be read, and why, with a way to it in Needs you", () => {
    show(busy());
    expect(q(".gr-unread button")).toBeNull();
    setAttention(overview([item("acc", { kind: "account", url: "https://github.com/fabrikam" })]));
    q(".gr-unread button")!.click();
    expect(getFilter()).toBe("git");
    expect(q(".gr-unread")!.textContent).toMatch(/^fabrikam could not be read.*AE_GIT_TOKEN_FABRIKAM/);
    expect(q(".gr-foot .gr-err")!.textContent).toBe("1 of 2 accounts read");
  });

  it("says when the repo list could not be read and when the lists were shortened", () => {
    show(calm({ error: "Sweep config could not be read.", list_cut: true }));
    expect(q(".gr-status")!.textContent).toBe("Sweep config could not be read.");
    expect(q(".gr-rows")!.textContent).toContain("Lists shortened to fit");
  });
});

describe("the filter menu", () => {
  it("holds every number the tiles had", () => {
    setAttention(overview(many(3, "issue", { source: "issues", url: "" })));
    show({ ...busy(), totals: { ...busy().totals, prs_ready: 42 } });
    expect(texts("[data-chip]")).toEqual([
      "Active3 issues for you4",
      "Pull requests42 ready to merge7",
      "Alerts1 to fix, 3 waiting on GitHub4",
      "Branches1 old3",
      "View only1",
      "All5",
    ]);
  });

  it("counts from the full totals when the answer was cut, and marks what may be low", () => {
    const totals = { ...TOTALS, prs: 80, alerts_fix: 120, alerts_waiting: 9, branches: 64 };
    show(calm({ list_cut: true, totals, repos: [repo("contoso/web", { branches: [branch("feat/old", 60 * DAY)] })] }));
    expect(texts("[data-chip]")).toEqual(["Active1+", "Pull requests80", "Alerts120 to fix, 9 waiting on GitHub129", "Branches1+ old64", "View only0+", "All1+"]);
  });

  it("filters the list, says which is on, and remembers it", () => {
    show(busy());
    chip("alerts").click();
    expect(listed()).toEqual(["web: 1 failing", "api: 1 waiting"]);
    expect(q(".gr-filter-word")!.textContent).toBe("Alerts");
    expect(chip("alerts").getAttribute("aria-checked")).toBe("true");
    expect(saveChip).toHaveBeenCalledWith("alerts");
    chip("viewonly").click();
    expect(listed()).toEqual(["legacy: View only"]);
    expect(q(".gr-quiet")).toBeNull();
  });

  it("opens on the chosen one and moves with the arrow keys", () => {
    show(busy());
    q(".gr-filter")!.click();
    expect(document.activeElement).toBe(chip("active"));
    const press = (key: string) => document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
    press("ArrowDown");
    expect(document.activeElement).toBe(chip("prs"));
    press("End");
    press("ArrowDown");
    expect(document.activeElement).toBe(chip("active"));
  });
});

describe("search", () => {
  it("finds repos, branches, titles and packages, also among the quiet repos", () => {
    show(busy());
    for (const [words, name] of [["API", "api"], ["feat/old", "web"], ["thing 16", "web"], ["express", "api"]] as const) {
      type(words);
      expect(listed().map((row) => row.split(":")[0])).toEqual([name]);
    }
    type("legacy");
    expect(listed()).toEqual(["legacy: View only"]);
    // Nothing to fold while a search is on.
    expect(q(".gr-quiet")).toBeNull();
    expect(q(".gr-quiet-word")!.textContent).toBe("1 quiet repo");
    type("nothing like it");
    expect(q(".gr-rows")!.textContent).toContain("No repo matches.");
  });
});

describe("the foot", () => {
  const sweep = (fields: Partial<NonNullable<GitOverview["sweep"]>>) => calm({ sweep: { url: "https://github.com/contoso/automation", runs: [], error: null, ...fields } });

  it("says when the sweep ran, and how it went unless it went well", () => {
    show(sweep({ runs: [run(7, HOUR)] }));
    expect(q(".gr-sweep")!.textContent).toMatch(/^Sweep ran [^,]+$/);
    publishGit({ data: sweep({ runs: [run(7, HOUR, "failure")] }) });
    expect(q(".gr-sweep")!.textContent).toMatch(/^Sweep ran .+, .+/);
    expect(q(".gr-sweep .git-dot")!.className).toContain("git-dot-err");
    publishGit({ data: sweep({}) });
    expect(q(".gr-sweep")!.textContent).toBe("The sweep has no runs yet");
    publishGit({ data: sweep({ error: "Not Found" }) });
    expect(q(".gr-foot")!.textContent).toContain("Dependency Sweep could not be read: Not Found");
    publishGit({ data: calm({ sweep: null }) });
    expect(q(".gr-foot")!.textContent).toBe("1 account read");
  });

  it("the gear asks for the Git card's settings", () => {
    show(calm());
    const asked = vi.fn();
    host.addEventListener(CARD_SETTINGS_EVENT, asked);
    q(".gr-gear")!.click();
    expect(asked).toHaveBeenCalledTimes(1);
    expect((asked.mock.calls[0]![0] as CustomEvent).detail).toBe("git");
  });
});

describe("over a redraw", () => {
  it("keeps the open repo, the focus, the search caret and an open menu", () => {
    show(busy());
    q('[data-repo="contoso/api"]')!.click();
    q('[data-repo="contoso/api"]')!.focus();
    publishGit({ data: { ...busy(), totals: { ...TOTALS } } });
    expect(getGit().picked).toBe("contoso/api");
    expect((document.activeElement as HTMLElement).dataset.repo).toBe("contoso/api");
    expect(q('[data-repo="contoso/api"]')!.getAttribute("aria-pressed")).toBe("true");

    const box = q<HTMLInputElement>(".gr-search-input")!;
    box.focus();
    type("api web");
    box.setSelectionRange(2, 5);
    publishGit({ data: busy() });
    expect(document.activeElement).toBe(box);
    expect([box.value, box.selectionStart, box.selectionEnd]).toEqual(["api web", 2, 5]);

    q(".gr-filter")!.click();
    publishGit({ data: { ...busy(), updated_at: before(0) } });
    expect(q(".gr-filter")!.getAttribute("aria-expanded")).toBe("true");
  });

  describe("Back, with both pieces mounted", () => {
    let stopPane: () => void;
    const both = (data: GitOverview) => {
      show(data);
      stopPane = mountRepoPane({ navigation: { openExternal: vi.fn() } } as unknown as ExtensionContext, host);
    };
    const press = (sel: string) => {
      q(sel)!.focus();
      q(sel)!.click();
    };
    afterEach(() => stopPane());

    it("returns to the same place and to the row that opened it", async () => {
      both(busy());
      const scroller = document.scrollingElement ?? document.documentElement;
      scroller.scrollTop = 240;
      press('[data-repo="contoso/web"]');
      await tick();
      scroller.scrollTop = 0;
      press(".gr-back-alone");
      await tick();
      expect(scroller.scrollTop).toBe(240);
      expect((document.activeElement as HTMLElement).dataset.repo).toBe("contoso/web");
    });

    it("returns to the row of the pane that opened it", async () => {
      both(busy());
      press('ul[aria-label="Quiet"] li:last-child .gr-line');
      await tick();
      expect(getGit().picked).toBe("northwind/legacy");
      expect(document.activeElement).toBe(q(".gr-back-beside"));
      press(".gr-back-beside");
      await tick();
      expect(document.activeElement!.textContent).toContain("legacy 3 pull requests");
    });

    it("goes to the closest control when its row is folded away, and leaves a focus elsewhere alone", async () => {
      both(busy());
      publishGit({ picked: "northwind/legacy" });
      press(".gr-back-beside");
      await tick();
      expect(document.activeElement).toBe(q(".gr-quiet"));

      publishGit({ picked: "contoso/web" });
      q(".gr-search-input")!.focus();
      publishGit({ data: calm({ repos: [repo("contoso/api")] }) });
      await tick();
      expect(getGit().picked).toBeNull();
      expect(document.activeElement).toBe(q(".gr-search-input"));
    });

    // A repo that leaves the answer while the owner is at 900, after it was opened at 240.
    it.each([
      ["leaves the page alone when the owner is in another card", { shown: true, focus: "#other" }, 900],
      ["leaves the page and the focus alone when nothing has the focus", { shown: true, focus: null }, 900],
      ["returns to the place when the focus was in the pane", { shown: true, focus: ".gr-back-beside" }, 240],
      ["returns to the place when the focus was in the list", { shown: true, focus: ".gr-search-input" }, 240],
      ["returns to the place when the list was hidden", { shown: false, focus: null }, 240],
    ])("a poll that closes the repo %s", async (_, { shown, focus }, top) => {
      both(busy());
      host.append(Object.assign(document.createElement("button"), { id: "other" }));
      const scroller = document.scrollingElement ?? document.documentElement;
      scroller.scrollTop = 240;
      press('[data-repo="contoso/web"]');
      await tick();
      scroller.scrollTop = 900;
      // jsdom lays nothing out, so it says every element is hidden.
      if (shown) vi.spyOn(q(".gr-list")!, "getClientRects").mockReturnValue([{}] as unknown as DOMRectList);
      if (focus) q(focus)!.focus();
      else (document.activeElement as HTMLElement).blur();
      publishGit({ data: calm({ repos: [repo("contoso/api")] }) });
      await tick();
      expect(getGit().picked).toBeNull();
      expect(scroller.scrollTop).toBe(top);
      if (top === 900) expect(document.activeElement).toBe(focus ? q(focus) : document.body);
    });
  });
});
