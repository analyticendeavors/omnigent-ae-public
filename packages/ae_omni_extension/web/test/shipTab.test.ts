// The Ship tab's page (2026-12-22, ship/tab.ts and ship/shell.ts): one place at a time beside the side list, one
// pane with Back on a narrow page, every way in landing on a place that shows, and a poll that moves nothing.
// It runs the real Admin Center shell with the real Needs you table and Git repos pieces.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createShell, type Shell } from "../src/adminShell";
import type { AttentionItem, AttentionSource } from "../src/api";
import { activateAttention, deactivateAttention } from "../src/attention";
import { getFilter, resetAttention, setAttention, showInNeedsYou } from "../src/attentionStore";
import { adminCard, CARD_SETTINGS_EVENT, type CardId, type CardSet } from "../src/board";
import { goToCard } from "../src/cardNav";
import { resetCardState, setCards, setHidden } from "../src/cardState";
import { el } from "../src/dom";
import { activateGit, deactivateGit, gitSection } from "../src/git";
import { getGit, pickRepo, publishGit, setGitChip, setGitScope } from "../src/gitStore";
import { saveAssignedOnly } from "../src/needsAssign";
import { resetShipPlace } from "../src/ship/tab";
import { resetTiles } from "../src/tiles";
import { item, overview } from "./attentionFixtures";
import { calm, pr, repo } from "./gitFixtures";

vi.mock("@omnigent/extension-sdk", () => ({ defineExtension: vi.fn() }));

const settle = () => new Promise((done) => setTimeout(done, 20));
const issue = (n: number, fields: Partial<AttentionItem> = {}): AttentionItem =>
  item(`issues:contoso/books#${n}`, {
    source: "issues", kind: "issue-review", tone: "review", title: `Issue ${n}`, url: `https://github.com/contoso/books/issues/${n}`,
    actions: ["review", "dismiss"], ...fields,
  });
const reports = [issue(40, { kind: "issue-report", title: "Weekly numbers" }), issue(41, { kind: "issue-report", title: "Network report" })];
const failing = item("git:pr", { kind: "pr-failing", title: "Fix #7 The chart", url: "https://github.com/contoso/web/pull/7", actions: ["review", "fix", "dismiss"] });
const dismissed = [{ ...issue(90, { title: "An old reminder" }), dismissed: { by: "a", at: "2026-12-20T10:00:00Z", reason: null, until: null } }];
const snoozed = [{ ...issue(91, { title: "Later" }), snoozed: { by: "a", at: "2026-12-20T10:00:00Z", until: "2099-01-01T00:00:00Z" } }];
const day = (fields: object = {}) =>
  overview([failing, issue(1), issue(2)], { can_chat: true, me: "a", quiet: reports, quiet_total: 2, dismissed, ...fields } as never);
const git = () => calm({ repos: [repo("contoso/web", { prs: [pr(7, { checks: "FAILURE" })] }), repo("contoso/books"), repo("contoso/still")] });

const ALL: CardId[] = ["deploys", "git", "box", "compute", "vault", "accounts", "credit"];
let shell: Shell | null = null;
let width = 1300;
type Sized = Array<{ contentRect: { width: number } }>;
let observers: Array<(entries: Sized) => void> = [];
let list = day();
const gitAnswer = git();
let asked: string[] = [];

async function build(at = 1300, ids: CardId[] = ALL): Promise<void> {
  width = at;
  const body = gitSection();
  const cards = Object.fromEntries(
    ids.map((id) => [id, adminCard(id, `Title ${id}`, document.createElementNS("http://www.w3.org/2000/svg", "svg"), [], id === "git" ? body : el("div", {}))]),
  ) as CardSet;
  const answer = (value: unknown) => ({ ok: true, status: 200, body: structuredClone(value) });
  const context = {
    view: "fabric",
    server: {
      request: vi.fn(async ({ path }: { path: string }) => {
        asked.push(path);
        if (path === "/v1/ae/attention") return answer(list);
        if (path.startsWith("/v1/ae/git")) return answer(gitAnswer);
        return { ok: false, status: 404, body: { error: { code: "x", message: "none" } } };
      }),
    },
    storage: { user: { get: vi.fn(async () => undefined), set: vi.fn(async () => undefined) } },
    navigation: { openExternal: vi.fn(), openPage: vi.fn(), openSession: vi.fn() },
  } as unknown as ExtensionContext;
  shell = createShell({ context, mode: "full", cards, settleMs: 0 });
  document.getElementById("root")!.replaceChildren(shell.main);
  shell.layout();
  if (ids.includes("git")) activateGit(context, cards.git!);
  activateAttention(context, shell.attention, { waiting: false, table: shell.table.hooks });
  await settle();
}
const resize = (to: number): void => {
  width = to;
  for (const run of observers) run([{ contentRect: { width: to } }]);
};
/** Another tab goes, so the shell draws every tab anew. */
const drawTabsAgain = async (): Promise<void> => {
  const old = q(".ship");
  setHidden(["box"]);
  await settle();
  expect(q(".ship")).not.toBe(old);
};
const q = <T extends HTMLElement = HTMLElement>(selector: string) => document.querySelector<T>(selector);
const ship = () => q("#as-panel-ship")!;
const openShip = () => q("#as-tab-ship")!.click();
const entry = (id: string) => q<HTMLButtonElement>(`.ship-entry[data-entry="${id}"]`)!;
const words = (id: string) => entry(id).querySelector(".ship-entry-n")!.textContent;
/** On show: neither it nor anything over it is hidden. */
const shows = (selector: string) => {
  const node = q(selector);
  return node !== null && !node.closest("[hidden], .ship-off");
};
/** A hidden panel has no width, as in a browser. */
const hiddenIsZero = () =>
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
    return this.closest("[hidden]") ? 0 : width;
  });
/** The window is a phone's, so an opened item is a sheet on the body. */
const phoneWindow = () => vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
const sheet = () => q("body > .nt-sheet");
const openItem = (id: string) => q(`#as-panel-ship .nc[data-id="${id}"] .nt-toggle`)!.click();
/** The page's scroll, which a browser cuts short once what filled the page is hidden. */
const pageScroll = (full: () => boolean) => {
  let top = 0;
  Object.defineProperty(document.documentElement, "scrollTop", { configurable: true, get: () => (full() ? top : 0), set: (to: number) => (top = to) });
};
const at = () => q(".ship")!.dataset.at;
const heading = () => ship().querySelector(".attn-h")!.textContent;
const current = () => [...document.querySelectorAll<HTMLElement>(".ship-side [aria-current], .ship-side .is-on.gr-repo")].map((n) => n.dataset.entry ?? n.querySelector(".gr-name")!.textContent);
const repoRow = (name: string) => [...document.querySelectorAll<HTMLButtonElement>(".ship-list .gr-repo")].find((n) => n.textContent!.includes(name))!;
const ticks = () => [...ship().querySelectorAll<HTMLInputElement>('.nc-list input[type="checkbox"]')];

beforeEach(() => {
  resetTiles();
  resetAttention();
  resetCardState();
  resetShipPlace();
  observers = [];
  asked = [];
  list = day();
  document.body.innerHTML = '<div id="root"></div>';
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(() => width);
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(private run: (entries: Sized) => void) {}
      observe() {
        observers.push(this.run);
      }
      unobserve() {}
      disconnect() {
        observers = observers.filter((run) => run !== this.run);
      }
    },
  );
});
afterEach(async () => {
  shell?.stop();
  shell = null;
  delete (document.documentElement as { scrollTop?: number }).scrollTop;
  deactivateGit();
  deactivateAttention();
  pickRepo(null);
  publishGit({ query: "" });
  await settle();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("a wide Ship tab", () => {
  it("counts each place in the side list and starts on Needs you with In motion under it", async () => {
    await build();
    openShip();
    expect([words("needs"), words("reports"), words("dismissed")]).toEqual(["1 urgent", "2", "1"]);
    expect(entry("snoozed").hidden).toBe(true);
    expect(entry("repos").hidden).toBe(true);
    expect(current()).toEqual(["needs"]);
    expect([shows(".ship .attn"), shows(".ship-pane"), shows(".ship-list"), shows(".ship-back")]).toEqual([true, true, true, false]);
    // The list no longer repeats what the side list has.
    expect(ship().querySelector(".nt-fbar")).toBeNull();
  });

  it("shows one place at a time, with one entry filled", async () => {
    list = day({ snoozed });
    await build();
    openShip();
    for (const [id, title, text] of [["reports", "Reports", "Weekly numbers"], ["snoozed", "Snoozed", "Later"], ["dismissed", "Dismissed", "An old reminder"]] as const) {
      entry(id).click();
      expect(current()).toEqual([id]);
      expect(heading()).toBe(title);
      expect(ship().querySelector(".attn")!.textContent).toContain(text);
      expect(shows(".ship-pane")).toBe(false);
    }
    repoRow("web").click();
    await settle();
    expect(current()).toEqual(["web"]);
    expect([at(), shows(".ship .attn"), shows(".ship-pane")]).toEqual(["repo", false, true]);
    entry("needs").click();
    expect(current()).toEqual(["needs"]);
    expect(shows(".ship .attn")).toBe(true);
  });

  it("keeps the place over a tab change, and falls back to Needs you when the open repo goes", async () => {
    await build();
    openShip();
    entry("reports").click();
    q("#as-tab-box")!.click();
    // Another tab has the whole table again.
    expect(q("#as-panel-box .attn")!.dataset.place).toBeUndefined();
    openShip();
    expect([at(), heading()]).toEqual(["reports", "Reports"]);
    repoRow("web").click();
    // Gone from both answers: an item in Needs you still names its repo.
    setAttention(overview([issue(1)], { quiet: reports, quiet_total: 2 } as never));
    publishGit({ data: calm({ repos: [repo("contoso/books")] }) });
    await settle();
    expect(at()).toBe("needs");
    expect(current()).toEqual(["needs"]);
  });

  it("keeps ticks, focus, search words and the open repo over a change of place and a redraw", async () => {
    await build();
    openShip();
    ticks()[1]!.click();
    const ticked = ticks().filter((n) => n.checked).length;
    expect(ticked).toBeGreaterThan(0);
    q(".gr-find")!.click();
    const search = q<HTMLInputElement>(".gr-search-input")!;
    expect(document.activeElement).toBe(search);
    search.value = "we";
    search.dispatchEvent(new Event("input", { bubbles: true }));
    entry("reports").click();
    entry("needs").click();
    expect(ticks().filter((n) => n.checked).length).toBe(ticked);
    repoRow("web").focus();
    repoRow("web").click();
    await settle();
    setAttention(day());
    publishGit({ data: git() });
    await settle();
    expect(at()).toBe("repo");
    expect(search.value).toBe("we");
    expect(document.activeElement).toBe(repoRow("web"));
  });

  it("reads each answer once, not once more for the side list", async () => {
    await build();
    // The Git read makes the page read Needs you once more, 250 ms later (attentionStore.ts sourceRead): on a busy
    // machine that falls inside this test, so let it pass before counting.
    await vi.waitFor(() => expect(asked.filter((path) => path === "/v1/ae/attention")).toHaveLength(2), { timeout: 5000 });
    await settle();
    const before = asked.length;
    openShip();
    entry("reports").click();
    repoRow("web").click();
    await settle();
    expect(asked.length).toBe(before);
    expect(asked.filter((path) => path.startsWith("/v1/ae/git")).length).toBe(1);
  });
});

describe("a narrow Ship tab", () => {
  it("stacks home and gives each other place a pane with Back to the row that opened it", async () => {
    await build(420);
    openShip();
    expect([shows(".ship .attn"), shows(".ship-side"), shows(".ship-list"), shows(".ship-pane")]).toEqual([true, true, false, false]);
    expect(words("repos")).toBe("2 active");
    // The tab order reads as the page does: Needs you, then the rows.
    expect(q(".ship-stage")!.compareDocumentPosition(q(".ship-side")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    for (const id of ["reports", "dismissed", "repos"]) {
      entry(id).click();
      expect([at(), shows(".ship-side"), shows(".ship-line")]).toEqual([id, false, false]);
      expect(document.activeElement).toBe(q(".ship-back"));
      q(".ship-back")!.click();
      expect(at()).toBe("needs");
      expect(document.activeElement).toBe(entry(id));
    }
  });

  it("goes from a repo back to the repos, and from there home", async () => {
    await build(420);
    openShip();
    entry("repos").click();
    expect([shows(".ship-list"), shows(".ship-pane"), shows(".ship .attn")]).toEqual([true, true, false]);
    repoRow("web").click();
    await settle();
    expect([shows(".ship-list"), shows(".ship-back")]).toEqual([false, false]);
    q(".gr-back-alone")!.click();
    await settle();
    expect(at()).toBe("repos");
    expect(document.activeElement).toBe(repoRow("web"));
    q(".ship-back")!.click();
    expect(document.activeElement).toBe(entry("repos"));
  });

  it("follows its own width live, and a hidden tab's 0 px changes nothing", async () => {
    await build();
    openShip();
    for (const [to, mode] of [[1179, "mid"], [939, "narrow"], [599, "phone"], [0, "phone"], [1180, "wide"]] as const) {
      resize(to);
      expect(q(".ship")!.dataset.mode).toBe(mode);
    }
    entry("reports").click();
    resize(420);
    expect(at()).toBe("reports");
    // Nothing led away from home here, so Back still finds the row.
    q(".ship-back")!.click();
    expect(document.activeElement).toBe(entry("reports"));
  });
});

describe.each([["wide", 1300], ["phone", 420]] as const)("every way in, %s", (kind, px) => {
  const phone = kind === "phone";

  it("lands on Needs you from the Overview's Ship band and on the item from its cells", async () => {
    await build(px);
    openShip();
    entry("reports").click();
    q("#as-tab-overview")!.click();
    const cell = q<HTMLElement>('.ob-band[data-area="ship"] .ob-cell')!;
    cell.click();
    expect(at()).toBe("needs");
    expect(document.activeElement!.closest<HTMLElement>(".nc-list .nt-row")!.dataset.id).toBe(cell.dataset.id);
    entry("dismissed").click();
    q("#as-tab-overview")!.click();
    [...document.querySelectorAll<HTMLElement>(".ob-head")].find((n) => n.textContent!.includes("Ship"))!.click();
    expect(at()).toBe("needs");
  });

  it("shows the list for N in Needs you, from an open repo, filtered with its clear chip", async () => {
    await build(px);
    openShip();
    pickRepo("contoso/web");
    await settle();
    expect(at()).toBe("repo");
    showInNeedsYou("git" as AttentionSource);
    await settle();
    expect(at()).toBe("needs");
    expect(getFilter()).toBe("git");
    expect((document.activeElement as HTMLElement).dataset.focus).toBe("filter:clear");
    // The filter belongs to the list: it does not wait behind another place, so the link works again.
    entry("reports").click();
    expect(getFilter()).toBeNull();
    showInNeedsYou("git" as AttentionSource);
    expect(at()).toBe("needs");
  });

  it("brings a card link to the deploy line and to the repos", async () => {
    await build(px);
    expect(goToCard("deploys")).toBe(true);
    await settle();
    expect(shows(".ship-line")).toBe(true);
    expect(q(".admin-card-deploys")!.contains(document.activeElement)).toBe(true);
    entry("reports").click();
    goToCard("deploys");
    expect(shows(".ship-line")).toBe(true);
    goToCard("git");
    await settle();
    expect(shows(".ship-list")).toBe(true);
    expect(document.activeElement).toBe(phone ? q(".ship-back") : q(".ship-list .gr-h"));
  });
});

describe("cards that are off", () => {
  it("has no repos and no In motion without the Git repos card, and says why", async () => {
    await build();
    openShip();
    repoRow("web").click();
    setHidden(["git"]);
    await settle();
    expect([at(), shows(".ship-list"), shows(".ship-pane")]).toEqual(["needs", false, false]);
    expect(q(".ship-note")!.textContent).toBe("Hidden for you: Title git.");
    resize(420);
    expect(entry("repos").hidden).toBe(true);
    entry("reports").click();
    expect(heading()).toBe("Reports");
  });

  it("does not name another tab's hidden card", async () => {
    await build();
    setHidden(["compute"]);
    await settle();
    expect(q<HTMLElement>(".ship-note")!.hidden).toBe(true);
    expect(q(".ship-note")!.textContent).toBe("");
  });

  it("has no deploy line without the Deploys card", async () => {
    await build();
    openShip();
    setHidden(["deploys"]);
    expect(shows(".ship-line")).toBe(false);
    expect(shows(".ship .attn")).toBe(true);
  });

  it("gives the Git repos card its pieces back when the server has too few cards for tabs", async () => {
    await build();
    openShip();
    expect(q(".admin-card-git .gr-list")).toBeNull();
    setHidden(["box", "compute", "vault", "accounts"]);
    await settle();
    expect(q(".ship")).toBeNull();
    expect(q(".admin-card-git .gr-list")).not.toBeNull();
    expect(q(".admin-card-git .gr-scope")).not.toBeNull();
    // The whole table, bars and all, is on the one page again.
    expect(q(".attn .nt-fbar")).not.toBeNull();
  });

  it("opens the Cards panel from Settings", async () => {
    await build();
    openShip();
    const heard = vi.fn();
    shell!.main.addEventListener(CARD_SETTINGS_EVENT, heard);
    entry("settings").click();
    expect(heard).toHaveBeenCalledOnce();
    expect(q("#as-tab-services")!.getAttribute("aria-selected")).toBe("true");
  });
});

// The review of 2026-12-22.
describe("a place that shows, after each way out and back", () => {
  it.each([["as first drawn", false], ["after the tabs were drawn again", true]])("returns to the repo's row and scroll place in one pane, %s", async (_, again) => {
    await build(420);
    if (again) await drawTabsAgain();
    openShip();
    entry("repos").click();
    pageScroll(() => shows(".ship-list"));
    document.documentElement.scrollTop = 640;
    repoRow("web").focus();
    repoRow("web").click();
    await settle();
    expect(document.documentElement.scrollTop).toBe(0);
    q(".gr-back-alone")!.click();
    await settle();
    expect(document.documentElement.scrollTop).toBe(640);
    expect(document.activeElement).toBe(repoRow("web"));
  });

  it("measures a tab that was hidden before a card link chooses the place", async () => {
    hiddenIsZero();
    await build(420);
    goToCard("git");
    await settle();
    expect([q(".ship")!.dataset.mode, at(), shows(".ship-list")]).toEqual(["phone", "repos", true]);
    expect(document.activeElement).toBe(q(".ship-back"));
  });

  it("measures again when the page was resized while another tab was open", async () => {
    hiddenIsZero();
    await build(1300);
    openShip();
    entry("reports").click();
    q("#as-tab-box")!.click();
    // The observer of a hidden panel says 0 px, and the new width only after the jump.
    resize(420);
    expect(q(".ship")!.dataset.mode).toBe("wide");
    goToCard("deploys");
    expect([q(".ship")!.dataset.mode, at(), shows(".ship-line")]).toEqual(["phone", "needs", true]);
    q("#as-tab-box")!.click();
    resize(1300);
    goToCard("git");
    await settle();
    expect([q(".ship")!.dataset.mode, at()]).toEqual(["wide", "needs"]);
    expect(document.activeElement).toBe(q(".ship-list .gr-h"));
  });

  it("closes a phone's opened item before its card shows, and no redraw brings it back", async () => {
    phoneWindow();
    setCards({
      revision: 1,
      state_ok: true,
      cards: ALL.map((id) => ({
        id, name: id, group: "ship", description: "d", sources: id === "git" ? ["git"] : [], on: true, default_on: true, changed_by: null, changed_at: null, fields: [],
        needs_setup: false, needs_setup_words: "", off: "off", hidden_tile: "", hidden: false, deep: false,
      })),
    } as never);
    await build(388);
    openShip();
    openItem("git:pr");
    sheet()!.querySelector<HTMLElement>('[data-focus="git:pr:card"]')!.click();
    await settle();
    // The card of a Git repos row is that item's repo, in the Repos stage.
    expect([at(), getGit().picked, sheet()]).toEqual(["repo", "contoso/web", null]);
    setAttention(day({ read_at: "2026-12-22T10:00:00Z" }));
    await settle();
    expect(sheet()).toBeNull();
    q(".ship-back")!.click();
    expect(sheet()).toBeNull();
  });

  it("closes a phone's opened item for a change of tab and for a repo that opens", async () => {
    phoneWindow();
    await build(388);
    for (const leave of [() => q("#as-tab-services")!.click(), () => q("#as-tab-overview")!.click(), () => pickRepo("contoso/web")]) {
      openShip();
      openItem("git:pr");
      expect(sheet()).not.toBeNull();
      leave();
      await settle();
      expect(sheet()).toBeNull();
      setAttention(day({ read_at: new Date().toISOString() }));
      await settle();
      expect(sheet()).toBeNull();
    }
  });

  it("makes no sheet of an open item whose list is hidden when the page becomes a phone's", async () => {
    await build();
    openShip();
    openItem("git:pr");
    repoRow("web").click();
    phoneWindow();
    resize(388);
    setAttention(day({ read_at: "2026-12-22T10:00:00Z" }));
    await settle();
    expect([at(), sheet()]).toEqual(["repo", null]);
  });

  it.each([["dismissed", "restore"], ["snoozed", "wake"]] as const)("keeps the focus on the same row's button in %s, and takes it to the heading when the row goes", async (place, action) => {
    const rows = place === "dismissed"
      ? [1, 2, 3].map((n) => ({ ...issue(90 + n), dismissed: { by: "a", at: `2026-12-2${n}T10:00:00Z`, reason: null, until: null } }))
      : [1, 2, 3].map((n) => ({ ...issue(90 + n), snoozed: { by: "a", at: "2026-12-20T10:00:00Z", until: `2099-01-0${n}T00:00:00Z` } }));
    list = day({ [place]: rows });
    await build();
    openShip();
    entry(place).click();
    const button = (n: number) => q<HTMLButtonElement>(`[data-focus="issues:contoso/books#${90 + n}:${action}"]`);
    button(2)!.focus();
    setAttention(day({ [place]: rows, read_at: "2026-12-22T10:00:00Z" }));
    await settle();
    expect(document.activeElement).toBe(button(2));
    // Pressed: off while the server answers, so a browser takes the focus away.
    button(2)!.disabled = true;
    (document.activeElement as HTMLElement).blur();
    setAttention(day({ [place]: rows, read_at: "2026-12-22T10:00:20Z" }));
    await settle();
    expect(document.activeElement).toBe(button(2));
    button(2)!.disabled = true;
    (document.activeElement as HTMLElement).blur();
    list = day({ [place]: [rows[0], rows[2]] });
    setAttention(list);
    await settle();
    expect(button(2)).toBeNull();
    expect(document.activeElement).toBe(ship().querySelector(".attn-h"));
  });

  const drop = async (): Promise<void> => {
    setAttention(overview([issue(1)], { quiet: reports, quiet_total: 2 } as never));
    publishGit({ data: calm({ repos: [repo("contoso/books")] }) });
    await settle();
  };

  it("falls back to Needs you in one pane when an answer drops the open repo", async () => {
    await build(420);
    openShip();
    entry("repos").click();
    repoRow("web").click();
    await settle();
    await drop();
    expect([at(), shows(".ship .attn"), shows(".ship-list")]).toEqual(["needs", true, false]);
    expect(document.activeElement).toBe(entry("repos"));
  });

  it.each([["the tab hears it first", false], ["the store hears it first", true]])("falls back to Needs you when Needs you alone named the repo and drops it, %s", async (_, again) => {
    const ghost = item("git:pr", { kind: "pr-failing", title: "Fix #9", url: "https://github.com/contoso/ghost/pull/9", actions: ["review"] });
    list = overview([ghost, issue(1)], { can_chat: true, me: "a" } as never);
    await build(420);
    // The tab is drawn again and listens anew; the store has listened all along.
    if (again) await drawTabsAgain();
    openShip();
    entry("repos").click();
    repoRow("ghost").click();
    await settle();
    expect(at()).toBe("repo");
    setAttention(overview([issue(1)], { can_chat: true, me: "a" } as never));
    await settle();
    expect(getGit().picked).toBeNull();
    expect([at(), shows(".ship .attn"), shows(".ship-list")]).toEqual(["needs", true, false]);
    expect(document.activeElement).toBe(entry("repos"));
  });

  it("moves no page and no focus when the repo is dropped behind another tab", async () => {
    await build(420);
    openShip();
    entry("repos").click();
    repoRow("web").click();
    await settle();
    q("#as-tab-box")!.click();
    q("#as-tab-box")!.focus();
    document.documentElement.scrollTop = 300;
    await drop();
    expect(document.documentElement.scrollTop).toBe(300);
    expect(document.activeElement).toBe(q("#as-tab-box"));
    openShip();
    expect(at()).toBe("needs");
  });

  it("keeps the open repo's row in its place, and gives it the first one only where the list leaves it out", async () => {
    await build();
    openShip();
    const names = () => [...document.querySelectorAll(".ship-list .gr-rows .gr-repo .gr-name")].map((n) => n.textContent);
    const once = () => names().filter((name) => name === "still").length;
    // Listed: no row moves, whichever is opened, the quiet ones too once they are unfolded.
    const folded = names();
    expect(folded).toEqual(["web", "books", "1 quiet repo"]);
    repoRow("books").click();
    expect([current(), names()]).toEqual([["books"], folded]);
    q(".ship-list .gr-quiet")!.click();
    const unfolded = names();
    expect(unfolded).toEqual([...folded, "still"]);
    repoRow("still").click();
    expect([current(), names()]).toEqual([["still"], unfolded]);
    // Folded again, searched past or filtered out: a row of its own on top, once.
    q(".ship-list .gr-quiet")!.click();
    expect([current(), names()]).toEqual([["still"], ["still", ...folded]]);
    publishGit({ query: "still" });
    expect([current(), once()]).toEqual([["still"], 1]);
    publishGit({ query: "web" });
    expect([current(), names()[0]]).toEqual([["still"], "still"]);
    publishGit({ query: "no such repo" });
    expect(current()).toEqual(["still"]);
    expect(q(".ship-list .gr-rows")!.textContent).toContain("No repo matches.");
    publishGit({ query: "" });
    setGitChip("prs");
    expect([current(), names()]).toEqual([["still"], ["still", "web"]]);
    setGitChip("active");
    pickRepo(null);
    expect(names()).not.toContain("still");
  });

  it("brings a wide page's top into view for a repo picked far down the list, and Back returns", async () => {
    await build();
    openShip();
    pageScroll(() => true);
    document.documentElement.scrollTop = 900;
    const top = vi.spyOn(q(".ship-stage")!, "getBoundingClientRect").mockReturnValue({ top: -700 } as DOMRect);
    const seen = (q(".ship-stage")!.scrollIntoView = vi.fn(() => void (document.documentElement.scrollTop = 0)));
    repoRow("web").click();
    await settle();
    expect(seen).toHaveBeenCalledOnce();
    // Another repo from the list: the stage has another page.
    pickRepo("contoso/books");
    await settle();
    expect(seen).toHaveBeenCalledTimes(2);
    // The same repo in a new answer moves nothing.
    publishGit({ data: git() });
    await settle();
    expect(seen).toHaveBeenCalledTimes(2);
    // The deploy line is out of view, the stage's top is not: nothing moves.
    top.mockReturnValue({ top: 12 } as DOMRect);
    vi.spyOn(q(".ship")!, "getBoundingClientRect").mockReturnValue({ top: -70 } as DOMRect);
    repoRow("web").click();
    await settle();
    expect(seen).toHaveBeenCalledTimes(2);
    q(".gr-back-beside")!.click();
    await settle();
    expect(document.documentElement.scrollTop).toBe(900);
  });

  it("arrives at the Needs you heading from the Overview's Ship heading", async () => {
    await build();
    openShip();
    entry("reports").click();
    q("#as-tab-overview")!.click();
    const title = q(".attn-h")!;
    const seen = (title.scrollIntoView = vi.fn());
    [...document.querySelectorAll<HTMLElement>(".ob-head")].find((n) => n.textContent!.includes("Ship"))!.click();
    expect([at(), heading()]).toEqual(["needs", "Needs you"]);
    expect(document.activeElement).toBe(ship().querySelector(".attn-h"));
    expect(seen).toHaveBeenCalled();
  });

  it("is on Needs you when a wide page is dragged narrow after its repo closed", async () => {
    await build();
    openShip();
    repoRow("web").click();
    await settle();
    q(".gr-back-beside")!.click();
    await settle();
    resize(420);
    expect([at(), shows(".ship .attn"), shows(".ship-list")]).toEqual(["needs", true, false]);
  });

  it("opens the repo menu on whose repos when there is no answer to filter", async () => {
    await build();
    openShip();
    publishGit({ data: null, error: new Error("no answer") });
    q(".gr-filter")!.click();
    expect((document.activeElement as HTMLElement).dataset.scope).toBe(getGit().scope);
    expect(document.activeElement!.closest("[hidden]")).toBeNull();
  });
});

describe("N in Needs you of one repo, and Open card (2026-12-23)", () => {
  const other = item("git:other", { kind: "pr-failing", title: "Fix the other", url: "https://github.com/contoso/books/pull/3", actions: ["review"] });
  const listed = () => [...ship().querySelectorAll<HTMLElement>(".nc-list .nc")].map((n) => n.dataset.id);

  it("shows exactly that repo's rows, names it on the chip, and Show all brings the rest back", async () => {
    list = overview([failing, other, issue(1)], { can_chat: true, me: "a" } as never);
    await build();
    openShip();
    showInNeedsYou("git", "contoso/web");
    await settle();
    expect(listed()).toEqual(["git:pr"]);
    const chip = ship().querySelector<HTMLElement>('[data-focus="filter:clear"]')!;
    expect(chip.textContent).toBe("Showing 1 of 3 · Git repos in web · Show all");
    chip.click();
    await settle();
    expect(listed()).toContain("git:other");
    // Every other way in filters by source alone.
    showInNeedsYou("git");
    await settle();
    expect(listed()).toEqual(["git:pr", "git:other"]);
  });
});

describe("Open card's scope and focus, and the pane's count (2026-12-23)", () => {
  const url = "https://github.com/pat/notes/pull/2";
  const mineItem = item("git:mine", { source: "git-mine", kind: "pr-failing", title: "Fix my notes", url, actions: ["review"] });
  /** The server says which card owns a source; without it no item has an "Open card". */
  const gitOwnsItsItems = () =>
    setCards({
      revision: 1,
      state_ok: true,
      cards: ALL.map((id) => ({
        id, name: id, group: "ship", description: "d", sources: id === "git" ? ["git", "git-mine"] : [], on: true, default_on: true, changed_by: null,
        changed_at: null, fields: [], needs_setup: false, needs_setup_words: "", off: "off", hidden_tile: "", hidden: false, deep: false,
      })),
    } as never);
  const openCard = async (id: string) => {
    q(`#as-panel-ship .nc[data-id="${id}"] .nt-toggle`)!.click();
    await settle();
    ship().querySelector<HTMLButtonElement>(`[data-focus="${id}:card"]`)!.click();
    await settle();
  };

  it("focuses the opened repo's heading on a wide page", async () => {
    gitOwnsItsItems();
    await build();
    openShip();
    await openCard("git:pr");
    // The focus moves on a later frame, which a busy machine can take more than settle()'s 20 ms for.
    await vi.waitFor(() => expect(document.activeElement).toBe(q(".ship-repo .gr-pane-head .gr-h")));
  });

  it("switches the scope to All for a repo the scope leaves out", async () => {
    list = overview([failing, mineItem], { can_chat: true, me: "a" } as never);
    gitOwnsItsItems();
    await build();
    openShip();
    setGitScope("company");
    await settle();
    await openCard("git:mine");
    expect(getGit().scope).toBe("all");
    expect(getGit().picked).toBe("pat/notes");
    await vi.waitFor(() => expect(document.activeElement).toBe(q(".ship-repo .gr-pane-head .gr-h")));
  });

  it("lists exactly the items the pane counted for a repo on both lists", async () => {
    const twice: Partial<AttentionItem> = { kind: "pr-update", tone: "review", url: "https://github.com/contoso/web/pull/3", actions: ["review"] };
    list = overview([item("m", { ...twice, source: "git-mine", title: "copy" }), item("c", { ...twice, title: "copy" })], { can_chat: true, me: "a" } as never);
    await build();
    openShip();
    showInNeedsYou("git-mine", "contoso/web");
    await settle();
    expect([...ship().querySelectorAll(".nc-list .nc")]).toHaveLength(0);
    expect(ship().querySelector(".attn-empty")!.textContent).toBe("Nothing from web needs you.");
  });

  it("counts the total of the tab's own items on the chip", async () => {
    const elsewhere = item("box:heat", { source: "box", kind: "heat", url: "", title: "CPU is hot", actions: ["dismiss"] });
    list = overview([failing, elsewhere], { can_chat: true, me: "a" } as never);
    await build();
    openShip();
    showInNeedsYou("git", "contoso/web");
    await settle();
    expect(ship().querySelector('[data-focus="filter:clear"]')!.textContent).toBe("Showing 1 of 1 · Git repos in web · Show all");
  });

  it("names the repo, and counts its own items for Assigned to me", async () => {
    const other = item("git:other", { kind: "pr-failing", title: "Fix the other", url: "https://github.com/contoso/books/pull/3", assignee: "a" } as never);
    list = overview([failing, other], { can_chat: true, me: "a" } as never);
    saveAssignedOnly("a", true);
    await build();
    openShip();
    showInNeedsYou("git", "contoso/web");
    await settle();
    expect(ship().querySelector(".attn-empty")!.textContent).toBe("Nothing from web is assigned to you.");
    saveAssignedOnly("a", false);
  });
});
