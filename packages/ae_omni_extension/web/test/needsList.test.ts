// The Needs you list as the shell mounts it (needsTable.ts, adminShell.ts): lines, areas and rows open in place,
// the line checkboxes, the toolbar, the master Review all button, the filters and Expand urgent and Collapse all.
// These tests began in the pane's file (2026-11-18); since 2026-12-11 the shell mounts no pane, and the list runs on
// a small server's Overview, which keeps the list. The pane's own tests went with needsPane.ts (2026-12-12).
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createShell, type Shell } from "../src/adminShell";
import { activateAttention, deactivateAttention, resetAttentionSeen } from "../src/attention";
import { resetAttention, setFilter } from "../src/attentionStore";
import { adminCard, type CardId, type CardSet } from "../src/board";
import { type CardRow, resetCardState, setCards } from "../src/cardState";
import { resetFolds, rememberedFold, saveFold } from "../src/fold";
import { isPicked, pickedCount, resetSelection } from "../src/needsSelect";
import { saveAssignedOnly, resetAssignedView } from "../src/needsAssign";
import { resetTiles } from "../src/tiles";
import css from "../src/style.css?raw";
import { item, overview } from "./attentionFixtures";
import type { AttentionOverview } from "../src/api";

vi.mock("@omnigent/extension-sdk", () => ({ defineExtension: vi.fn() }));
vi.mock("../src/boxHealth", async (original) => ({
  ...(await original<typeof import("../src/boxHealth")>()),
  lastCpuHistory: () => null,
  openCleanup: vi.fn(() => true),
}));

const IDS: CardId[] = ["deploys", "git", "social", "box", "home-security", "compute", "credit", "azure", "vault", "decision", "accounts", "presets"];
const SVG = () => document.createElementNS("http://www.w3.org/2000/svg", "svg");
const cardsFor = (ids: CardId[]): CardSet =>
  Object.fromEntries(ids.map((id) => [id, adminCard(id, `Title ${id}`, SVG(), [], "body")])) as CardSet;
const cardRow = (id: string, sources: string[] = []): CardRow => ({
  id, name: id, group: "ship", description: "d", sources, on: true, default_on: true, changed_by: null, changed_at: null, fields: [],
});
const flush = () => vi.advanceTimersByTimeAsync(0);
const q = <T extends HTMLElement = HTMLElement>(sel: string, from: ParentNode = document) => from.querySelector<T>(sel);
const qa = (sel: string, from: ParentNode = document) => [...from.querySelectorAll<HTMLElement>(sel)];

const ANSWER = (): AttentionOverview =>
  overview(
    [
      item("g1", { title: "Fix #1 first" }),
      item("g2", { title: "Fix #2 second" }),
      item("gm", { source: "git-mine", title: "Mine alone", actions: ["dismiss"] }),
      item("b1", { source: "box", kind: "heat", url: "", title: "CPU hot", actions: ["dismiss"] }),
    ],
    { sources: ["git", "git-mine", "box"] },
  );

let shell: Shell | null = null;
let reviewPosts: string[][] = [];
let failPost = 0;
let holdPosts = false;
let releasePosts: Array<() => void> = [];
function context(answer: AttentionOverview) {
  return {
    view: "fabric",
    server: {
      request: vi.fn(async ({ method, path, body }: { method: string; path: string; body?: unknown }) => {
        if (`${method} ${path}` === "POST /v1/ae/attention/review") {
          reviewPosts.push((body as { ids: string[] }).ids);
          if (reviewPosts.length === failPost) return { ok: false, status: 422, body: { error: { code: "x", message: "boom" } } };
          if (holdPosts) await new Promise<void>((resolve) => releasePosts.push(resolve));
          return { ok: true, status: 200, body: { session_id: `s${reviewPosts.length}`, path: "/s/x", existing: false } };
        }
        return `${method} ${path}` === "GET /v1/ae/attention"
          ? { ok: true, status: 200, body: answer }
          : { ok: false, status: 500, body: { error: { code: "x", message: "none" } } };
      }),
    },
    storage: { user: { get: vi.fn(async () => undefined), set: vi.fn(async () => undefined) } },
    navigation: { openExternal: vi.fn(), openPage: vi.fn(), openSession: vi.fn() },
  } as unknown as ExtensionContext;
}

function resize(width: number) {
  Object.defineProperty(shell?.main ?? document.body, "clientWidth", { configurable: true, get: () => width });
  window.dispatchEvent(new Event("resize"));
}

// A server with four or fewer cards (fix round 1, 2026-12-11): no area tabs, so its Overview keeps the list, and the
// tests of rows that open in place run there.
const SMALL: CardId[] = ["git", "box"];

async function build(width = 1500, answer: AttentionOverview = ANSWER(), ids: CardId[] = IDS) {
  setCards({ revision: 1, state_ok: true, cards: ids.map((id) => cardRow(id, id === "git" ? ["git", "git-mine"] : id === "box" ? ["box"] : [])) });
  const ctx = context(answer);
  shell = createShell({ context: ctx, mode: "full", cards: cardsFor(ids), settleMs: 0 });
  document.getElementById("root")!.replaceChildren(shell.main);
  await shell.loadPrefs();
  resize(width);
  shell.layout();
  activateAttention(ctx, shell.attention, { waiting: false, table: shell.table.hooks });
  await flush();
  return shell;
}

const line = (source: string) => q<HTMLButtonElement>(`.nt-source[data-source="${source}"] .nt-grp-btn`)!;
const areaLine = (area: string) => q<HTMLButtonElement>(`.nt-area[data-area="${area}"] > .nt-grp-head .nt-grp-btn`)!;

beforeEach(() => {
  resetTiles();
  resetAttention();
  resetCardState();
  resetFolds();
  resetAttentionSeen();
  resetSelection();
  resetAssignedView();
  reviewPosts = [];
  failPost = 0;
  holdPosts = false;
  releasePosts = [];
  window.localStorage.clear();
  document.body.innerHTML = '<div id="root"></div>';
  delete (window as { matchMedia?: unknown }).matchMedia;
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(new Date("2026-11-18T12:00:00Z"));
});
afterEach(() => {
  shell?.stop();
  shell = null;
  deactivateAttention();
  resetCardState();
  vi.useRealTimers();
});

describe("a line at the wide band", () => {
  it("keeps the area line plain below the wide band: no arrow, no tab button and no shared column", async () => {
    await build(900);
    const areaHead = q(".nt-area[data-area='ship'] > .nt-grp-head")!;
    expect(areaHead.classList.contains("has-opens")).toBe(false);
    expect(q(".nt-opens", areaHead)).toBeNull();
    expect(q(".nt-go", areaHead)).toBeNull();
  });

  it("keeps the chevron and no arrow below the wide band", async () => {
    await build(900);
    const head = q(".nt-source[data-source='git'] > .nt-grp-head")!;
    expect(head.classList.contains("has-opens")).toBe(false);
    expect(q(".nt-opens", head)).toBeNull();
    expect(q(".nt-chev", head)).not.toBeNull();
  });

  it("lets a long source name truncate before the pills (the style sheet)", () => {
    const rule = (sel: string) => css.split("}").find((r) => r.includes("\n" + sel + " {") || r.trim().startsWith(sel + " {")) ?? "";
    expect(rule(".nt-source .nt-grp-name")).toMatch(/min-width: 0;[\s\S]*overflow: hidden;[\s\S]*text-overflow: ellipsis/);
  });
});

describe("below the wide band", () => {
  it("opens a line in place as before, with no pane (a small server's Overview, fix round 1)", async () => {
    await build(1000, ANSWER(), SMALL);
    line("git").click();
    expect(q(".as-pane")).toBeNull();
    expect(line("git").getAttribute("aria-expanded")).toBe("true");
    expect(q(".nt-source[data-source='git'] .nt-rows")!.hidden).toBe(false);
    expect(rememberedFold("attn.git")).toBe(true);
  });

});

// ── gap fixes after the owner's desktop test (2026-11-18) ───────────────────────────────────────────────────────
const ME = "owner@example.com";
const MINE_ANSWER = (): AttentionOverview =>
  overview(
    [
      item("g1", { title: "Fix #1 first", assigned: { to: ME, by: ME, at: "2026-11-18T10:00:00Z" } }),
      item("g2", { title: "Fix #2 second" }),
      item("gm", { source: "git-mine", title: "Mine alone", actions: ["dismiss"] }),
      item("b1", { source: "box", kind: "heat", tone: "review", url: "", title: "CPU hot", actions: ["dismiss"] }),
    ],
    { sources: ["git", "git-mine", "box"], me: ME },
  );
const groupBox = (root: ParentNode) => q<HTMLInputElement>("input[data-pick-group]", root)!;
const chev = (area: string) => q<HTMLButtonElement>(`.nt-area[data-area="${area}"] > .nt-grp-head .nt-fold`)!;

describe("line checkboxes at the wide band", () => {
  it("select every listed row of a source though its line draws closed, with the bulk bar and mixed state", async () => {
    await build();
    const src = q(".nt-source[data-source='git']")!;
    expect(groupBox(src).disabled).toBe(false);
    groupBox(src).click();
    await flush();
    expect(pickedCount()).toBe(2);
    expect(q(".nt-bulk")!.hidden).toBe(false);
    expect(isPicked("g1") && isPicked("g2")).toBe(true);
    q<HTMLInputElement>("input[data-pick='g1']")?.click();
    // The area line over Git repos and My Git repos shows the mixed state (2 of 3).
    const area = groupBox(q(".nt-area[data-area='ship']")!.querySelector(":scope > .nt-grp-head")!);
    expect(area.indeterminate).toBe(true);
    area.click();
    await flush();
    expect(pickedCount()).toBe(3);
  });

  it("follows Assigned to me: only the assigned rows are selected", async () => {
    saveAssignedOnly(ME, true);
    await build(1500, MINE_ANSWER());
    groupBox(q(".nt-source[data-source='git']")!).click();
    await flush();
    expect(pickedCount()).toBe(1);
    expect(isPicked("g1")).toBe(true);
  });

  it("select a closed line's rows below wide too", async () => {
    await build(1000);
    expect(line("git").getAttribute("aria-expanded")).toBe("false");
    const box = groupBox(q(".nt-source[data-source='git']")!);
    expect(box.disabled).toBe(false);
    box.click();
    await flush();
    expect(pickedCount()).toBe(2);
  });
});

describe("an area's chevron", () => {
  it("folds in place below wide too, and the line then folds with it", async () => {
    await build(1000);
    const body = () => q(".nt-area[data-area='ship'] > .nt-grp-body")!;
    expect(chev("ship").getAttribute("aria-expanded")).toBe("true");
    expect(body().hidden).toBe(false);
    chev("ship").click();
    expect(chev("ship").getAttribute("aria-expanded")).toBe("false");
    expect(areaLine("ship").getAttribute("aria-expanded")).toBe("false");
    expect(body().hidden).toBe(true);
    expect(rememberedFold("nt.area.ship")).toBe(false);
    areaLine("ship").click();
    expect(chev("ship").getAttribute("aria-expanded")).toBe("true");
    expect(body().hidden).toBe(false);
  });

});

describe("the toolbar with Assigned to me", () => {
  const tools = () => q(".attn-tools")!;
  const labels = () => qa(".attn-tools .btn, .attn-tools .nt-view-chip").map((b) => (b.textContent ?? "").replace(/\d+$/, "").trim()).filter((l) => l !== "Review all");

  it("keeps the same buttons in both modes, even with nothing assigned, and a padded empty line", async () => {
    await build(1500, ANSWER_WITH_ME());
    const before = labels();
    expect(before).toEqual(expect.arrayContaining(["Assigned to me", "Collapse all"]));
    expect(before).not.toContain("Expand urgent");
    q(".nt-view-chip")!.click();
    await flush();
    expect(labels()).toEqual(before);
    expect(qa(".attn-tools .btn").every((b) => (b as HTMLButtonElement).disabled)).toBe(true);
    expect(tools().querySelector(".nt-view-chip")).not.toBeNull();
    expect(q(".attn-empty")!.textContent).toBe("Nothing is assigned to you.");
  });

});

describe("the master Review all button", () => {
  const master = () => q<HTMLButtonElement>('.attn-tools [data-mark="tool:review-all"], .attn-tools .btn[aria-label^="Review all"]');
  const HOME = (id: string) => item(id, { source: "home", kind: "home-alarm", url: "", actions: ["review", "dismiss"] });

  it("is the first toolbar button, primary, and counts every reviewable item listed", async () => {
    await build(1500, ANSWER());
    const first = q(".attn-tools")!.querySelector<HTMLButtonElement>(".btn")!;
    expect(first).toBe(master());
    expect(first.getAttribute("aria-label")).toBe("Review all 2");
    expect(first.classList.contains("btn-primary")).toBe(true);
    expect(first.querySelector("svg.icon-list-check")).not.toBeNull();
    expect(first.title).toContain("Opens 1 chat");
  });

  it("is hidden when nothing is reviewable", async () => {
    await build(1500, overview([item("b1", { source: "box", kind: "heat", url: "", actions: ["dismiss"] })], { sources: ["box"] }));
    expect(master()).toBeNull();
  });

  it("honours Assigned to me", async () => {
    await build(1500, MINE_ANSWER());
    expect(master()!.getAttribute("aria-label")).toBe("Review all 2");
    q(".nt-view-chip")!.click();
    await flush();
    expect(master()!.getAttribute("aria-label")).toBe("Review all 1");
  });

  it("starts one review per safe group: home alone, the rest together", async () => {
    await build(1500, overview([item("g1"), item("g2"), HOME("h1")], { sources: ["git", "home"] }));
    expect(master()!.getAttribute("aria-label")).toBe("Review all 3");
    expect(master()!.title).toContain("Opens 2 chats");
    master()!.click();
    await flush();
    expect(reviewPosts).toEqual([["g1", "g2"], ["h1"]]);
  });

  it("counts issues and starts them in a chat of their own, and says two chats started", async () => {
    const ISSUE = (id: string) =>
      item(id, { source: "issues", kind: "issue-hold", url: "https://github.com/contoso/web/issues/1", actions: ["review", "dismiss"] });
    await build(1500, overview([item("g1"), ISSUE("i1"), ISSUE("i2")], { sources: ["git", "issues"] }));
    expect(master()!.getAttribute("aria-label")).toBe("Review all 3");
    expect(master()!.title).toContain("Opens 2 chats");
    master()!.click();
    await flush();
    expect(reviewPosts).toEqual([["g1"], ["i1", "i2"]]);
    expect(q(".attn")!.textContent).toContain("2 chats started: GitHub issues are reviewed in a chat of their own that can only read.");
  });

  it("puts Review N on the GitHub issues line for a viewer the server offers Review", async () => {
    const ISSUE = (id: string, actions: string[]) =>
      item(id, { source: "issues", kind: "issue-hold", url: "https://github.com/contoso/web/issues/1", actions: actions as never });
    await build(1500, overview([ISSUE("i1", ["review", "dismiss"]), ISSUE("i2", ["review", "dismiss"])], { sources: ["issues"] }));
    expect(q(".nt-source[data-source='issues'] .attn-review-source")?.getAttribute("aria-label")).toMatch(/^Review 2 in /);
    await build(1500, overview([ISSUE("i1", ["dismiss"]), ISSUE("i2", ["dismiss"])], { sources: ["issues"] }));
    expect(q(".nt-source[data-source='issues'] .attn-review-source")).toBeNull();
  });

  it("ignores a click on the redrawn button while the first run is starting", async () => {
    holdPosts = true;
    await build(1500, overview([item("g1"), item("g2"), HOME("h1")], { sources: ["git", "home"] }));
    const first = master()!;
    first.click();
    await flush();
    // A filter change redraws the toolbar: the button is a new element, enabled, and must not start the groups again.
    setFilter("git");
    await flush();
    const redrawn = master()!;
    expect(redrawn).not.toBe(first);
    expect(redrawn.disabled).toBe(false);
    redrawn.click();
    await flush();
    expect(reviewPosts).toEqual([["g1", "g2"]]);
    // Let both groups finish so the run settles and the next test starts clean.
    for (let round = 0; round < 2; round += 1) {
      releasePosts.splice(0).forEach((release) => release());
      await flush();
    }
    expect(reviewPosts).toEqual([["g1", "g2"], ["h1"]]);
  });

  it("keeps the first group's chat and reports partial failure when group 2 fails", async () => {
    failPost = 2;
    await build(1500, overview([item("g1"), item("g2"), HOME("h1")], { sources: ["git", "home"] }));
    master()!.click();
    await flush();
    expect(reviewPosts).toEqual([["g1", "g2"], ["h1"]]);
    const text = q(".attn")!.textContent ?? "";
    expect(text).toContain("1 chat started; group 2 of 2 (1 item) failed");
    expect(text).not.toContain("Could not start the review");
    // The started group's rows read as worked.
    expect(qa(".nt-row[data-id='g1']").length).toBeGreaterThan(0);
  });

  it("is hidden without chat rights", async () => {
    await build(1500, { ...ANSWER(), can_chat: false });
    expect(master()).toBeNull();
  });

  it("follows the source filter", async () => {
    await build(1500, ANSWER());
    expect(master()!.getAttribute("aria-label")).toBe("Review all 2");
    setFilter("box");
    await flush();
    expect(master()).toBeNull();
    setFilter("git");
    await flush();
    expect(master()!.getAttribute("aria-label")).toBe("Review all 2");
  });
});

function ANSWER_WITH_ME(): AttentionOverview {
  const a = ANSWER();
  a.me = ME;
  return a;
}

describe("two filters at once", () => {
  it("reads as one line with one Show all that clears both, and the strip keeps every source", async () => {
    saveAssignedOnly(ME, true);
    await build(1500, MINE_ANSWER());
    const strip = () => qa(".nt-seg").map((b) => b.textContent);
    const all = strip();
    expect(all.length).toBeGreaterThan(1);
    q<HTMLButtonElement>(".nt-seg[aria-label*='Box health']")?.click();
    await flush();
    const chip = q<HTMLButtonElement>(".attn-chip")!;
    expect(chip.textContent).toBe("Assigned to you in Box health: nothing · Show all");
    expect(qa(".attn-empty").map((n) => n.textContent)).not.toContain("Nothing is assigned to you.");
    expect(strip()).toEqual(all);
    chip.click();
    await flush();
    expect(q(".attn-chip")).toBeNull();
    expect(qa(".nt-view-chip.is-on")).toHaveLength(0);
  });
});

describe("Expand urgent and Collapse all act on what is listed (review round 1)", () => {
  const tool = (words: string) => qa(".attn-tools .btn").find((b) => b.textContent!.includes(words))!;

  it("leaves the folds of a filtered-out area alone when it collapses all", async () => {
    await build();
    saveFold("nt.area.ship", true);
    q<HTMLButtonElement>(".nt-seg[aria-label^='Box health']")!.click();
    await flush();
    tool("Collapse all").click();
    await flush();
    expect(rememberedFold("nt.area.ship")).toBe(true);
    expect(rememberedFold("nt.area.box")).toBe(false);
  });

  // 2026-12-11: an area tab's lines are open for the visit only, so Expand urgent opens them on screen and saves
  // nothing; the Overview's saved folds are untouched.
  it("offers neither on a tab of cards, and a visit there saves nothing (2026-12-22)", async () => {
    await build(1000, MINE_ANSWER());
    saveFold("nt.area.box", true);
    saveFold("attn.box", true);
    shell!.table.setArea("ship");
    await flush();
    expect([...document.querySelectorAll<HTMLElement>(".attn-tools button")].map((b) => b.getAttribute("aria-label") ?? b.textContent).join()).not.toMatch(/Expand urgent|Collapse all/);
    expect(rememberedFold("attn.git")).toBeNull();
    expect(rememberedFold("nt.area.box")).toBe(true);
    expect(rememberedFold("attn.box")).toBe(true);
  });
});

describe("an urgent row by keyboard and across a band change (fix round 1, items B and F)", () => {
  const urgentToggle = () => q<HTMLButtonElement>(".nt-urgent .nt-row .nt-toggle")!;

  // Fix round 1 (2026-12-11): runs on a small server's Overview; the half that opened the pane at the wide band went
  // with the pane.
  it("keeps a named toggle in the tab order that opens the row in place", async () => {
    await build(1000, ANSWER(), SMALL);
    const toggle = urgentToggle();
    expect(toggle).not.toBeNull();
    expect(toggle.tabIndex).not.toBe(-1);
    expect(toggle.textContent!.trim().length).toBeGreaterThan(0);
    expect(toggle.dataset.focus).toMatch(/^u:.+:toggle$/);
    toggle.click();
    await flush();
    expect(urgentToggle().getAttribute("aria-expanded")).toBe("true");
    expect(q(".nt-urgent .nt-panel")).not.toBeNull();
    // The rest look keeps the toggle out of sight, with the focus ring drawn on the row.
    expect(css).toContain(":not(.nt-panel):not(.nt-toggle) {");
    expect(css).toContain(".attn .nt-urgent .nt-row:has(> .nt-toggle:focus-visible) {");
  });

});

describe("a From the community row on the wide Overview (review round 1, item A, 2026-12-10)", () => {
  const COMMUNITY = (): AttentionOverview =>
    overview(
      [
        ...ANSWER().items,
        item("community:contoso/skins#1", {
          source: "community",
          kind: "community-new",
          tone: "review",
          title: "Outside ask",
          meta: "skins #1 · from outside-user · no reply yet",
          url: "https://github.com/contoso/skins/issues/1",
          since: "2026-11-17T12:00:00Z",
          actions: ["dismiss"],
        }),
      ],
      { sources: ["git", "git-mine", "box", "community"] },
    );
  const toggle = () => q<HTMLButtonElement>('.nt-comm [data-id="community:contoso/skins#1"] .nt-toggle')!;
  const panel = () => q('.nt-comm [data-id="community:contoso/skins#1"] .nt-panel');

  // Fix round 1 (2026-12-11): the community block still runs on a small server's Overview; the pane checks went.
  it("opens in place with Dismiss and the Snooze list, by keyboard and by mouse, and gives the focus back", async () => {
    await build(1500, COMMUNITY(), SMALL);
    // The Overview's area lines never hold a community row.
    expect(q('[data-source="community"]')).toBeNull();
    // Keyboard: the focused toggle is a button, so Enter or Space clicks it.
    toggle().focus();
    toggle().click();
    await flush();
    expect(toggle().getAttribute("aria-expanded")).toBe("true");
    expect(panel()!.querySelector('[data-focus$=":dismiss"]')).not.toBeNull();
    for (const label of ["Tomorrow AM", "Next Monday", "Pick a date..."]) expect(panel()!.textContent).toContain(label);
    expect(document.activeElement?.closest('.nt-comm [data-id="community:contoso/skins#1"]')).not.toBeNull();
    toggle().click();
    await flush();
    expect(panel()).toBeNull();
    expect(document.activeElement).toBe(toggle());
    // Mouse: a click on the row's text opens it the same way.
    q('.nt-comm [data-id="community:contoso/skins#1"] .attn-meta')!.click();
    await flush();
    expect(panel()).not.toBeNull();
  });
});

describe("the Review all split button", () => {
  const master = () => q<HTMLButtonElement>('.attn-tools .btn[aria-label^="Review all"]')!;
  const arrow = () => q<HTMLButtonElement>(".attn-tools .nt-split-arrow");
  const menu = () => q(".attn-tools .nt-split-menu")!;
  const rows = () => qa(".nt-split-item");
  const URGENT = (id: string, fields: Parameters<typeof item>[1] = {}) => item(id, { tone: "urgent", ...fields });
  const HOME = URGENT("h1", { source: "home", kind: "home-alarm", url: "", actions: ["review", "dismiss"] });
  const REVIEW = (id: string) => item(id, { tone: "review" });
  const MIXED = () => overview([URGENT("g1"), REVIEW("g2"), HOME], { sources: ["git", "home"] });

  it("has no arrow when no reviewable item is urgent, or every one is", async () => {
    await build(1500, overview([REVIEW("g1"), REVIEW("g2")], { sources: ["git"] }));
    expect(master()).not.toBeNull();
    expect(arrow()).toBeNull();
    shell!.stop();
    deactivateAttention();
    resetAttention();
    document.body.innerHTML = '<div id="root"></div>';
    await build(1500, overview([URGENT("g1"), URGENT("g2")], { sources: ["git"] }));
    expect(master()).not.toBeNull();
    expect(arrow()).toBeNull();
  });

  it("offers two rows with their counts, and the main part still takes everything", async () => {
    await build(1500, MIXED(), SMALL);
    expect(arrow()!.title).not.toBe("");
    expect(arrow()!.getAttribute("aria-expanded")).toBe("false");
    expect(menu().hidden).toBe(true);
    arrow()!.click();
    expect(arrow()!.getAttribute("aria-expanded")).toBe("true");
    expect(menu().hidden).toBe(false);
    expect(rows().map((r) => r.querySelector(".nt-split-words")!.textContent)).toEqual(["Urgent only2 items, 2 chats", "Everything3 items, 2 chats"]);
    expect(rows().every((r) => r.title !== "")).toBe(true);
    expect(document.activeElement).toBe(rows()[0]);
    master().click();
    await flush();
    expect(reviewPosts).toEqual([["g1", "g2"], ["h1"]]);
  });

  it("starts only the urgent items, in the same safe groups", async () => {
    await build(1500, MIXED(), SMALL);
    arrow()!.click();
    rows()[0].click();
    await flush();
    expect(reviewPosts).toEqual([["g1"], ["h1"]]);
  });

  it("starts everything from the second row", async () => {
    await build(1500, MIXED(), SMALL);
    arrow()!.click();
    rows()[1].click();
    await flush();
    expect(reviewPosts).toEqual([["g1", "g2"], ["h1"]]);
  });

  it("moves with the arrow keys and closes on Escape and on an outside click", async () => {
    await build(1500, MIXED(), SMALL);
    const key = (name: string) => document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key: name, bubbles: true }));
    arrow()!.click();
    key("ArrowDown");
    expect(document.activeElement).toBe(rows()[1]);
    key("ArrowDown");
    expect(document.activeElement).toBe(rows()[0]);
    key("Escape");
    expect(menu().hidden).toBe(true);
    expect(document.activeElement).toBe(arrow());
    arrow()!.click();
    document.body.click();
    expect(menu().hidden).toBe(true);
  });

  it("stays open, with the focus on its row, through a redraw", async () => {
    await build(1500, MIXED(), SMALL);
    arrow()!.click();
    const before = rows()[0];
    setFilter("git");
    await flush();
    expect(rows()[0]).not.toBe(before);
    expect(menu().hidden).toBe(false);
    expect(document.activeElement).toBe(rows()[0]);
    expect(rows()[1].querySelector(".nt-split-words")!.textContent).toBe("Everything2 items, 1 chat");
  });

  it("moves the focus to Review all when a redraw removes the arrow or its menu", async () => {
    await build(1500, MIXED(), SMALL);
    for (const open of [false, true]) {
      setFilter(null);
      await flush();
      if (open) arrow()!.click();
      else arrow()!.focus();
      expect(document.activeElement).toBe(open ? rows()[0] : arrow());
      setFilter("home"); // only the urgent item is left
      await flush();
      expect(arrow()).toBeNull();
      expect(document.activeElement).toBe(master());
    }
  });
});
