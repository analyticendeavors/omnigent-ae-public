// The two line cards of Needs you on the Ship, Box, Cloud and Spend tabs (2026-12-22): the groups and words
// (needsCards.ts), and the drawn card (needsCardNodes.ts, needsTable.ts), where no action of a row may be lost.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AttentionItem, AttentionOverview, PrCard } from "../src/api";
import { activateAttention, attentionSection, deactivateAttention, resetAttentionSeen } from "../src/attention";
import { getFilter, resetAttention, setFilter } from "../src/attentionStore";
import { openCleanup } from "../src/boxHealth";
import { type CardRow, resetCardState, setCards } from "../src/cardState";
import { resetMenuState } from "../src/cards";
import { notice } from "../src/dom";
import { resetFolds } from "../src/fold";
import { resetBars } from "../src/footBars";
import { resetAssignedView } from "../src/needsAssign";
import { cardGroups, drawsCards, emptyWords, inPlainWords, metaOf, statusOf, titleOf } from "../src/needsCards";
import { resetQuiet } from "../src/needsIssues";
import { resetHistories } from "../src/needsMore";
import { resetSelection } from "../src/needsSelect";
import { createNeedsTable } from "../src/needsTable";
import type { DomainId } from "../src/tiles";
import { resetTiles } from "../src/tiles";
import css from "../src/needsCards.css?raw";
import { item, many, overview } from "./attentionFixtures";

vi.mock("../src/boxHealth", () => ({ openCleanup: vi.fn(() => true) }));

const flush = () => vi.advanceTimersByTimeAsync(0);
const all = (node: ParentNode, sel: string) => [...node.querySelectorAll<HTMLElement>(sel)];
const q = (node: ParentNode, sel: string) => node.querySelector<HTMLElement>(sel);
const click = async (node: HTMLElement | null | undefined) => {
  expect(node).toBeTruthy();
  node!.click();
  await flush();
};

const ME = "ana@example.com";
const DAY = 86_400_000;
const NOW = Date.parse("2026-12-22T18:00:00Z");
const ago = (days: number) => new Date(NOW - days * DAY).toISOString();

function issue(n: number, fields: Partial<AttentionItem> = {}): AttentionItem {
  const url = `https://github.com/contoso/ops/issues/${n}`;
  return item(`issue-${n}`, {
    source: "issues", kind: "issue-review", tone: "review", title: `Issue ${n}`, meta: `Open 7 d · ops #${n}`, url,
    actions: ["dismiss"], for_you: true, open_url: url, open_label: "Open issue", ...fields,
  });
}
const digest = (n: number, fields: Partial<AttentionItem> = {}) =>
  issue(n, { kind: "issue-checklist", act: { do: "reviewed", label: "Mark reviewed", fp: "0123456789abcdef" }, ...fields });

let routes: Record<string, unknown> = {};
let sent: Array<{ method: string; path: string; body?: unknown }> = [];
/** Set to hold an answer back, or to fail the next reads of the list. */
let hold: Record<string, Promise<unknown>> = {};
let failing = false;
const openSession = vi.fn(async () => undefined);
const openExternal = vi.fn(async () => undefined);
const openCard = vi.fn();
let table = createNeedsTable({ openTab: vi.fn(), openCard, hasTab: () => true });

async function mount(answer: AttentionOverview | (() => AttentionOverview), area: DomainId | null): Promise<HTMLElement> {
  const request = vi.fn(async ({ method, path, body }: { method: string; path: string; body?: unknown }) => {
    sent.push({ method, path, body });
    const key = `${method} ${path}`;
    await hold[key];
    if (failing && key === "GET /v1/ae/attention") return { ok: false, status: 502, body: { error: { code: "bad_gateway", message: "Bad gateway." } } };
    if (key === "GET /v1/ae/attention") return { ok: true, status: 200, body: typeof answer === "function" ? answer() : answer };
    if (key in routes) return { ok: true, status: 200, body: routes[key] };
    return { ok: false, status: 400, body: { error: { code: "x", message: `unexpected ${key}` } } };
  });
  const context = { view: "fabric", server: { request }, navigation: { openSession, openExternal, openPage: vi.fn() } } as unknown as ExtensionContext;
  table = createNeedsTable({ openTab: vi.fn(), openCard, hasTab: () => true, measure: () => 1000 });
  const node = attentionSection();
  document.getElementById("root")!.appendChild(node);
  if (area) table.setArea(area);
  activateAttention(context, node, { waiting: false, table: table.hooks });
  await flush();
  return node;
}
/** The next read of the list, as the page's own refresh does it. */
const reread = async () => {
  vi.setSystemTime(Date.now() + 120_000);
  window.dispatchEvent(new Event("focus"));
  await flush();
};
const unmount = (node: HTMLElement) => {
  deactivateAttention();
  node.remove();
  resetAttention();
};
const card = (node: ParentNode, id: string) => q(node, `.nt-row[data-id="${id}"]`)!;
const status = (row: ParentNode) => q(row, ".nc-st")!.textContent;
const lead = (row: ParentNode) => q(row, ".nc-lead");
const menu = (row: ParentNode) => all(row, ".nc-menu .menu-item").map((node) => node.textContent);
const keys = (row: ParentNode) => all(row, ".nt-cell [data-focus]").map((node) => node.dataset.focus!.split(":").pop()!);

beforeEach(() => {
  routes = {};
  sent = [];
  hold = {};
  failing = false;
  for (const reset of [resetCardState, resetMenuState, resetBars, resetTiles, resetAttention, resetFolds, resetAttentionSeen, resetSelection, resetHistories, resetAssignedView, resetQuiet]) reset();
  vi.clearAllMocks();
  window.localStorage.clear();
  document.body.replaceChildren(Object.assign(document.createElement("div"), { id: "root" }));
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(NOW);
});
afterEach(() => {
  deactivateAttention();
  vi.useRealTimers();
});

describe("which tabs draw cards", () => {
  it("is Ship, Box, Cloud and Spend, never Social or the Overview", () => {
    expect((["ship", "box", "cloud", "money"] as const).every(drawsCards)).toBe(true);
    expect(drawsCards("social" as DomainId)).toBe(false);
    expect(drawsCards(null)).toBe(false);
  });

  it("leaves the Overview's list as it was", async () => {
    const node = await mount(overview(many(2, "pr-failing")), null);
    expect(node.classList.contains("nt-cards")).toBe(false);
    expect(q(node, ".nc, .nc-list")).toBeNull();
    expect(q(node, ".nt-area")).not.toBeNull();
    table.setArea("ship");
    await flush();
    expect(all(node, ".nc")).toHaveLength(2);
    table.setArea(null);
    await flush();
    expect(q(node, ".nc, .nc-list")).toBeNull();
  });
});

describe("the groups", () => {
  it("is one flat list up to eight items, urgent first", () => {
    const groups = cardGroups([issue(1), ...many(7, "pr-failing")], new Set());
    expect(groups).toHaveLength(1);
    expect(groups[0]!.name).toBe("");
    expect(groups[0]!.shown).toHaveLength(8);
    expect(groups[0]!.shown.at(-1)!.id).toBe("issue-1");
  });

  it("has a heading per kind above eight, five rows each, and never cuts the urgent ones", () => {
    const urgent = many(7, "pr-failing");
    const issues = [1, 2, 3, 4, 5, 6, 7].map((n) => issue(n));
    const groups = cardGroups([...issues, ...urgent], new Set());
    expect(groups.map((g) => [g.name, g.all.length, g.shown.length])).toEqual([["Urgent", 7, 7], ["GitHub issues", 7, 5]]);
    expect(cardGroups([...issues, ...urgent], new Set([groups[1]!.key]))[1]!.shown).toHaveLength(7);
  });

  it("keeps the digests' heading, for Mark all, on a small day with two or more", () => {
    expect(cardGroups([issue(1), digest(2), digest(3)], new Set()).map((g) => [g.name, g.marks])).toEqual([["", false], [expect.stringMatching(/./), true]]);
    expect(cardGroups([issue(1), digest(2)], new Set())).toHaveLength(1);
  });

  it("draws the headings, Show N more, and brings the focus back to it", async () => {
    const node = await mount(overview([...many(2, "pr-failing"), ...[1, 2, 3, 4, 5, 6, 7, 8].map((n) => issue(n)), digest(20), digest(21)], { me: ME }), "ship");
    expect(all(node, ".nc-group .nt-kh-name").map((n) => n.textContent)).toContain("Urgent");
    expect(q(node, '[data-focus="issues:mark-all"]')!.textContent).toBe("Mark all 2 reviewed");
    const more = q(node, ".nc-more")!;
    expect(more.textContent).toBe("Show 3 more");
    const before = all(node, ".nc").length;
    more.focus();
    await click(more);
    expect(all(node, ".nc")).toHaveLength(before + 3);
    expect(q(node, ".nc-more")!.textContent).toBe("Show fewer");
    expect(document.activeElement).toBe(q(node, ".nc-more"));
  });
});

describe("the words", () => {
  it("says for each Social item what is missing, once (2026-12-23)", () => {
    const words = (kind: string, meta: string, fields: Partial<AttentionItem> = {}) => {
      const row = item("s", { source: "social", kind, meta, ...fields });
      return [statusOf(row).words, metaOf(row, "")];
    };
    expect(words("post-overdue", "due today, not posted")).toEqual(["Not posted", "due today"]);
    expect(words("post-overdue", "1 day late")).toEqual(["1 day late", ""]);
    expect(words("post-overdue", "12 days late")).toEqual(["12 days late", ""]);
    expect(words("post-today", "due 17:05")).toEqual(["Due today", "5:05 PM"]);
    expect(words("post-today", "due 00:30")).toEqual(["Due today", "12:30 AM"]);
    expect(words("dbx-live", "aired, not in the tracker", { dbx: { link: "", error: null } })).toEqual(["Not in the tracker", "aired"]);
    expect(words("dbx-live", "tracker send failed", { dbx: { link: "", error: "x" } })).toEqual(["Tracker send failed", ""]);
    expect(words("yt-comments", "2 questions, 1 sending")).toEqual(["To reply", "2 questions, 1 sending"]);
    expect(words("stream-empty", "In 3 days", { source: "streams" })).toEqual(["No guest", "In 3 days"]);
    expect(words("studio-link", "AE · Part one", { source: "studio" })).toEqual(["To link", "AE · Part one"]);
    const shorts = (count: number, tone: "urgent" | "review") => words("shorts-review", "AE · Part one", { source: "shorts", tone, count })[0];
    expect([shorts(2, "review"), shorts(0, "review"), shorts(0, "urgent")]).toEqual(["To review", "To publish", "To fix"]);
    expect(titleOf({ title: "linkedin expert post" })).toBe("LinkedIn expert post");
    expect(titleOf({ title: "yt_community video post" })).toBe("YouTube community video post");
    expect(titleOf({ title: "linkedin and post ideas" })).toBe("linkedin and post ideas");
  });

  it("drops the leading Fix, says the severity as the status, and the age without Open", () => {
    expect(titleOf({ title: "Fix #3345 Home page" })).toBe("#3345 Home page");
    expect(titleOf({ title: "Fix the box" })).toBe("Fix the box");
    expect(titleOf({ title: "Merge #12 Add a chart" })).toBe("#12 Add a chart");
    expect(titleOf({ title: "Merge the two lists" })).toBe("Merge the two lists");
    const alert = item("a", { kind: "alerts-fix", meta: "toolbox · worst is moderate" });
    expect(statusOf(alert).words).toBe("Moderate alert");
    expect(metaOf(alert, "36 d")).toBe("toolbox · 36 d");
    expect(metaOf({ ...item("a", { meta: "resets Dec 25" }), source: "accounts" }, "36 d")).toBe("resets Dec 25 · open 36 days");
    expect(metaOf(issue(3, { back: "the snooze ended" }), "9 d")).toBe("ops #3 · 7 d · back from snooze");
    expect(metaOf(item("p", { meta: "web · checks failing" }), "now")).toBe("web · today");
    expect(metaOf(item("p", { meta: "web · checks failing" }), "24 h")).toBe("web · 24 h");
    expect(metaOf(item("c", { source: "community", kind: "x", meta: "public #5" }), "3 h")).toContain("3 h");
  });

  it("says Conflicts when that is the reason, and names both when both are", () => {
    const pr = (words: string) => item("p", { meta: `web · ${words}` });
    expect([statusOf(pr("conflicts")).words, metaOf(pr("conflicts"), "2 d")]).toEqual(["Conflicts", "web · 2 d"]);
    expect([statusOf(pr("checks failing")).words, metaOf(pr("checks failing"), "2 d")]).toEqual(["Checks failing", "web · 2 d"]);
    expect([statusOf(pr("checks failing, conflicts")).words, metaOf(pr("checks failing, conflicts"), "2 d")]).toEqual(["Checks failing", "web · 2 d · conflicts"]);
  });

  it("keeps the severity on the grey line while the status says a chat is working", async () => {
    const working = { session_id: "s", title: "Bump lib", path: "/c/s", status: "working" } as const;
    const node = await mount(overview([item("w", { kind: "alerts-fix", meta: "web · worst is high", working })]), "ship");
    expect(status(card(node, "w"))).toBe("Chat working");
    expect(q(card(node, "w"), ".attn-meta")!.textContent).toContain("worst is high");
  });

  it("never leaves the status blank, whatever kind the server adds", () => {
    for (const source of ["git", "git-mine", "issues", "community", "box", "host", "home", "vault", "accounts", "databricks", "cost"] as const) {
      expect(statusOf(item("x", { source: source as never, kind: "brand-new-kind" })).words).toMatch(/\S/);
    }
  });
});

const BOX_OFFER = {
  id: "claude_scratch" as const, owner: "UserA", where: "box" as const, label: "Remove 268 folders", confirm: "Remove them.", can_run: true, why_not: null, hint: "Removes stale temp folders.",
};
const NAMES: Record<string, string> = { review: "Review", fix: "Fix", dismiss: "Dismiss", merge: "Merge" };

/** Each kind: its tab, the item, the button in view, what More holds, and whether the clock shows. */
const KINDS: Array<[string, DomainId, AttentionItem, string, string[], boolean]> = [
  ["a failing pull request", "ship", item("k1", { actions: ["review", "fix", "dismiss"] }), "Fix", ["Review", "Dismiss", "Open on GitHub"], true],
  ["an alert", "ship", item("k2", { kind: "alerts-fix", meta: "web · worst is high", actions: ["review", "fix", "dismiss"], url: "https://github.com/contoso/web/security/dependabot" }), "Fix", ["Review", "Dismiss", "Open on GitHub"], true],
  ["a pull request ready to merge", "ship", item("k3", { kind: "pr-ready", tone: "review", actions: ["review", "merge", "dismiss"] }), "Merge", ["Review", "Dismiss", "Open on GitHub"], true],
  ["an issue to review", "ship", issue(4), "Open issue", ["Dismiss"], true],
  ["a digest", "ship", digest(5), "Mark reviewed", ["Open issue", "Dismiss"], true],
  ["a pruning report", "ship", issue(6, { kind: "issue-prune", act: { do: "prune", label: "Run prune", fp: "fedcba9876543210", confirm: "Run it?" } }), "Run prune", ["Open issue", "Dismiss"], true],
  ["a box cleanup", "box", item("k7", { source: "box", kind: "temp", tone: "review", url: "", actions: ["dismiss", "cleanup"], offer: BOX_OFFER as never }), "Remove 268 folders", ["Dismiss"], true],
  ["a failed unit", "box", item("k8", { source: "host", kind: "units", url: "", actions: ["review", "fix", "dismiss"], fix_mode: "command" }), "Fix", ["Review", "Dismiss"], true],
  ["home security", "box", item("k9", { source: "home", kind: "home-alarm", url: "", actions: ["review", "dismiss"] }), "Investigate", ["Dismiss"], true],
  ["a vault key", "cloud", item("k10", { source: "vault", kind: "vault-soon", tone: "review", url: "", actions: ["review", "dismiss"] }), "Review", ["Dismiss"], true],
  ["an account window", "money", item("k11", { source: "accounts", kind: "account-full", tone: "review", url: "", actions: ["review", "dismiss"] }), "Review", ["Dismiss"], true],
];

describe("no action of a row is lost", () => {
  it.each(KINDS)("%s", async (_name, area, it_, main, more, clock) => {
    const list = overview([it_], { me: ME });
    let node = await mount(list, null);
    // The Overview opens nothing by itself: open the lines down to the row.
    for (let i = 0; i < 4 && !card(node, it_.id); i += 1) for (const line of all(node, '.nt-grp-btn[aria-expanded="false"]')) line.click();
    await flush();
    const before = card(node, it_.id);
    expect(before).not.toBeNull();
    const had = keys(before);
    unmount(node);

    node = await mount(list, area);
    const row = card(node, it_.id);
    expect(lead(row)!.textContent).toBe(main);
    expect(menu(row)).toEqual(more);
    expect(!!q(row, ".nt-snooze-menu")).toBe(clock);
    const has = keys(row);
    for (const key of had) expect(has).toContain(key);
    for (const action of it_.actions.filter((a) => a in NAMES && !(it_.source === "home" && a === "review"))) expect([main, ...more]).toContain(NAMES[action]);
    expect(status(row)).toMatch(/\S/);
    // Every icon button has a name and a title.
    for (const icon of all(row, ".nt-cell > .attn-actions .btn-menu")) {
      expect(icon.getAttribute("aria-label")).toBeTruthy();
      expect(icon.title).toBeTruthy();
    }
  });

  it("gives a cost and a databricks item without an action of their own the way to their card", async () => {
    const owner = (id: string, sources: string[]) => ({ id, sources }) as unknown as CardRow;
    setCards({ revision: 1, state_ok: true, cards: [owner("cost", ["cost"]), owner("databricks", ["databricks"])] });
    for (const [source, kind, area] of [["cost", "cost-over", "money"], ["databricks", "credit-over", "money"]] as const) {
      const node = await mount(overview([item("c", { source, kind, tone: "review", url: "", actions: [], dismissible: false })]), area);
      expect(lead(card(node, "c"))!.textContent).toBe("Open card");
      await click(lead(card(node, "c")));
      expect(openCard).toHaveBeenCalled();
      unmount(node);
      openCard.mockClear();
    }
  });

  it("community: the kind as status, Draft reply for the owner, no menu and no clock", async () => {
    const row = card(
      await mount(overview([item("com", { source: "community", kind: "community-issue", tone: "review", url: "https://github.com/contoso/public/issues/5", meta: "public #5", actions: ["draft", "dismiss"], can_draft: true })]), "ship"),
      "com",
    );
    expect(lead(row)!.textContent).toBe("Draft reply");
    expect(q(row, ".nt-cell .btn-menu")).toBeNull();
    expect(status(row)).toMatch(/\S/);
  });

  it("my git repos: Dismiss is the button, Open on GitHub waits in More", async () => {
    const mine = item("mine", { source: "git-mine", kind: "branch", tone: "review", url: "https://github.com/ana/notes/tree/x", actions: ["dismiss"] });
    const row = card(await mount(overview([mine]), "ship"), "mine");
    expect(lead(row)!.textContent).toBe("Dismiss");
    expect(menu(row)).toEqual(["Open on GitHub"]);
  });

  it("a waiting chat leads, with the item's own actions in More", async () => {
    const working = { session_id: "s", title: "Bump lib", path: "/c/s", status: "waiting" } as const;
    const row = card(await mount(overview([item("w", { actions: ["review", "fix", "dismiss"], working })]), "ship"), "w");
    expect(lead(row)!.textContent).toBe("Open chat");
    expect(menu(row)).toEqual(expect.arrayContaining(["Review", "Fix", "Dismiss", "Open on GitHub"]));
    expect(q(row, ".attn-meta")!.textContent).toContain("Bump lib is waiting for you");
    await click(lead(row));
    expect(openSession).toHaveBeenCalled();
    expect(q(row, ".nt-panel")).toBeNull(); // the button does not open the card too
  });

  it("a chat at work shows Chat working and Open chat only", async () => {
    const working = { session_id: "s", title: "Bump lib", path: "/c/s", status: "working" } as const;
    const row = card(await mount(overview([item("w", { actions: ["review", "fix", "dismiss"], working })]), "ship"), "w");
    expect(status(row)).toBe("Chat working");
    expect(lead(row)!.textContent).toBe("Open chat");
    // Dismiss stays reachable in the More menu while the chat works, so it never comes and goes.
    expect(menu(row)).toEqual(["Dismiss"]);
  });

  it("closing Box health after a redraw puts the focus on the card's own button again", async () => {
    const node = await mount(overview([KINDS[6]![2]]), "box");
    const pressed = lead(card(node, "k7"))!;
    vi.mocked(openCleanup).mockClear();
    await click(pressed);
    const [, opener, onClose] = vi.mocked(openCleanup).mock.calls[0]!;
    expect(opener).toBe(pressed);
    table.redraw();
    expect(pressed.isConnected).toBe(false);
    (document.activeElement as HTMLElement | null)?.blur();
    onClose!();
    expect(document.activeElement).toBe(lead(card(node, "k7")));
  });

  it("box cleanup opens the same cleanup, and Dismiss the same dialog, with the focus back on More", async () => {
    const node = await mount(overview([KINDS[6]![2]]), "box");
    const row = card(node, "k7");
    await click(lead(row));
    expect(openCleanup).toHaveBeenCalled();
    await click(q(row, ".nc-menu .btn-menu"));
    await click(all(row, ".nc-menu .menu-item").find((b) => b.textContent === "Dismiss"));
    const dialog = q(document.body, '[role="dialog"]')!;
    expect(dialog).not.toBeNull();
    await click(all(dialog, "button").find((b) => b.textContent === "Cancel"));
    expect(document.activeElement).toBe(q(node, ".nc-menu .btn-menu"));
  });

  it("the focus stays on More over a redraw, and comes back to it from a dialog the list was redrawn under", async () => {
    const node = await mount(overview([item("d", { actions: ["review", "fix", "dismiss"] })]), "ship");
    const more = () => q(card(node, "d"), ".nc-menu .btn-menu")!;
    const first = more();
    first.focus();
    table.redraw();
    expect(more()).not.toBe(first);
    expect(document.activeElement).toBe(more());
    await click(more());
    await click(all(card(node, "d"), ".menu-item").find((b) => b.textContent === "Dismiss"));
    table.redraw();
    await click(all(q(document.body, '[role="dialog"]')!, "button").find((b) => b.textContent === "Cancel"));
    expect(q(document.body, '[role="dialog"]')).toBeNull();
    expect(document.activeElement).toBe(more());
  });

  it("the arrow keys in a menu step over an item that is off", async () => {
    const node = await mount(overview([item("d", { actions: ["review", "fix", "dismiss"] })]), "ship");
    const items = all(card(node, "d"), ".nc-menu .menu-item") as HTMLButtonElement[];
    expect(items.map((b) => b.textContent)).toEqual(["Review", "Dismiss", "Open on GitHub"]);
    items[1]!.disabled = true;
    await click(q(card(node, "d"), ".nc-menu .btn-menu"));
    const press = (key: string) => document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
    expect(document.activeElement).toBe(items[0]);
    press("ArrowDown");
    expect(document.activeElement).toBe(items[2]);
    press("ArrowUp");
    expect(document.activeElement).toBe(items[0]);
    items[2]!.disabled = true;
    press("End");
    expect(document.activeElement).toBe(items[0]);
  });
});

describe("merge on a card", () => {
  const URL = "https://github.com/contoso/web/pull/931";
  const SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678";
  const pull = {
    repo: "contoso/web", number: 931, url: URL, title: "Bump", state: "open", draft: false, author: "x", head_ref: "b", base_ref: "main", head_sha: SHA, updated_at: "2026-12-22T10:00:00Z",
    ci: { state: "passing", passing: 6, failing: 0, pending: 0, total: 6 }, mergeable: { state: "clean", detail: "No conflicts." }, review: { state: "approved", approvals: 1, changes_requested: 0, requested: [] },
    merge: { methods: ["squash"], default_method: "squash", allowed: true, reason: null },
  } as unknown as PrCard;

  it("asks on a line of its own, merges pinned to the head, then reads Merged", async () => {
    routes["GET /v1/ae/prs/contoso/web/931"] = pull;
    routes["POST /v1/ae/prs/contoso/web/931/merge"] = { merged: true, repo: "contoso/web", number: 931, method: "squash", sha: SHA, message: "ok", session: null };
    const node = await mount(overview([item("m", { kind: "pr-ready", tone: "review", title: "Merge #931 Bump", url: URL, actions: ["merge", "dismiss"] })]), "ship");
    await click(lead(card(node, "m")));
    const confirm = q(node, ".nc > .pr-confirm")!;
    expect(q(node, ".attn-merge-facts")!.textContent).toContain("6 of 6 checks passing");
    expect(sent.some((c) => c.path.endsWith("/merge"))).toBe(false);
    await click(all(confirm, "button").find((b) => b.textContent === "Merge as one commit into main"));
    expect(sent.find((c) => c.path.endsWith("/merge"))!.body).toEqual({ sha: SHA, method: "squash" });
    expect(card(node, "m").textContent).toContain("Merged #931 (squashed)");
    expect(status(card(node, "m"))).toBe("Merged");
    expect(all(card(node, "m"), ".nc-ic")).toHaveLength(1);
  });

  const ready = () => item("m", { kind: "pr-ready", tone: "review", title: "Merge #931 Bump", url: URL, actions: ["review", "merge", "dismiss"] });
  /** A merge confirmed and sent whose answer is held back; *answer* lets it come. */
  async function merging(fields: Partial<AttentionItem> = {}): Promise<{ node: HTMLElement; answer: () => Promise<void> }> {
    routes["GET /v1/ae/prs/contoso/web/931"] = pull;
    let release: (value?: unknown) => void = () => undefined;
    hold["POST /v1/ae/prs/contoso/web/931/merge"] = new Promise((resolve) => (release = resolve));
    const node = await mount(overview([{ ...ready(), ...fields }]), "ship");
    const button = [lead(card(node, "m"))!, ...all(card(node, "m"), ".menu-item")].find((b) => b.textContent === "Merge");
    await click(button);
    await click(all(q(node, ".nc > .pr-confirm")!, "button").find((b) => b.textContent === "Merge as one commit into main"));
    return { node, answer: async () => { release(); await flush(); await flush(); } };
  }
  const toggle = (node: HTMLElement) => click(q(card(node, "m"), ".nt-toggle"));

  it("opens and closes while the merge is out, and a refused merge gives every action back", async () => {
    const { node, answer } = await merging();
    await toggle(node);
    expect(card(node, "m").classList.contains("is-open")).toBe(true);
    const panel = q(card(node, "m"), ".nt-panel")!;
    for (const key of ["merge", "review", "dismiss", "github"]) expect(all(panel, `[data-focus="m:${key}"]`)).toHaveLength(1);
    expect(q(panel, ".nc-menu, .menu-item[data-focus$=':dismiss']")).toBeNull();
    await click(q(card(node, "m"), ".nt-close"));
    const row = card(node, "m");
    expect(lead(row)!.textContent).toBe("Merge");
    expect(menu(row)).toEqual(["Review", "Dismiss", "Open on GitHub"]);
    expect(all(row, ".nt-cell > .attn-actions > *")).toHaveLength(3);
    await answer(); // no route: the server refuses
    expect(q(card(node, "m"), ".attn-actions")!.hidden).toBe(false);
    expect(card(node, "m").textContent).toContain("Not merged");
    expect(menu(card(node, "m"))).toEqual(["Review", "Dismiss", "Open on GitHub"]);
  });

  it("keeps the way into a waiting chat when the card opens while its merge is out", async () => {
    const { node, answer } = await merging({ working: { session_id: "s", title: "Look", path: "/c/s", status: "waiting" } });
    await toggle(node);
    expect(all(card(node, "m"), ".attn-open-chat")).toHaveLength(1);
    await click(q(card(node, "m"), ".nt-close"));
    expect(lead(card(node, "m"))!.textContent).toBe("Open chat");
    expect(all(card(node, "m"), ".attn-open-chat")).toHaveLength(1);
    await click(lead(card(node, "m")));
    expect(openSession).toHaveBeenCalledTimes(1);
    await answer(); // a merge left out would be this pull request's in the next test
  });

  it("is a plain row on the Overview while its merge is out, and a card again back on Ship", async () => {
    const shape = (row: HTMLElement) => ({
      row: row.className,
      parts: [...row.children].filter((n) => !n.matches(".pr-confirm")).map((n) => n.className),
      words: [q(row, ".attn-title")!.textContent, q(row, ".attn-meta")!.textContent, q(row, ".attn-meta")!.title],
      actions: all(row, ".nt-cell > .attn-actions > *").map((n) => [n.className, n.dataset.focus, n.getAttribute("role"), n.getAttribute("tabindex")]),
    });
    const unfold = async (node: HTMLElement) => {
      table.setArea(null);
      await flush();
      for (const sel of [".nt-area > .nt-grp-head [aria-expanded='false']", ".nt-grp-head [aria-expanded='false']", ".attn-line[aria-expanded='false']"]) if (!card(node, "m")) await click(q(node, sel));
    };
    const plain = await mount(overview([ready()]), "ship");
    await unfold(plain);
    const want = shape(card(plain, "m"));
    expect(want.words[0]).toBe("Merge #931 Bump");
    unmount(plain);
    const { node, answer } = await merging();
    await unfold(node);
    const row = card(node, "m");
    expect(q(row, ".pr-confirm")).not.toBeNull();
    expect(q(row, ".nc-ic, .nc-st, .nc-menu, .nc-lead")).toBeNull();
    expect(shape(row)).toEqual(want);
    table.setArea("ship");
    await flush();
    expect(card(node, "m")).toBe(row);
    expect([q(row, ".attn-title")!.textContent, status(row), lead(row)!.textContent]).toEqual(["#931 Bump", "Ready to merge", "Merge"]);
    expect(all(row, ".nc-ic, .nc-st")).toHaveLength(2);
    expect(menu(row)).toEqual(["Review", "Dismiss", "Open on GitHub"]);
    await answer();
  });

  it("keeps the card's shape at once, before the list is read again", async () => {
    routes["POST /v1/ae/prs/contoso/web/931/merge"] = { merged: true, repo: "contoso/web", number: 931, method: "squash", sha: SHA, message: "ok", session: null };
    const { node, answer } = await merging();
    hold["GET /v1/ae/attention"] = new Promise(() => undefined); // the refresh never answers
    await answer();
    const row = card(node, "m");
    expect(row.classList.contains("nc")).toBe(true);
    expect([q(row, ".attn-title")!.textContent, status(row)]).toEqual(["#931 Bump", "Merged"]);
    expect(q(row, ".nc-ic")).not.toBeNull();
  });
});

describe("a long list", () => {
  const seven = [1, 2, 3, 4, 5, 6, 7].map((n) => issue(n));
  const tick = (node: HTMLElement, id: string) => click(q(card(node, id), ".nt-pick-in"));

  it("says when a ticked item is behind Show more", async () => {
    const node = await mount(overview([...many(3, "pr-failing"), ...seven], { me: ME }), "ship");
    await click(q(node, ".nc-more"));
    await tick(node, "issue-6");
    const note = () => q(node, ".nt-bulk-note")!.textContent!;
    expect(note()).toBe("");
    await click(q(node, ".nc-more"));
    expect(card(node, "issue-6")).toBeNull();
    expect(note()).toBe("1 selected is behind Show more; the buttons reach it too.");
    table.setArea("box");
    await flush();
    expect(note()).toContain("another tab or filter");
    expect(note()).not.toContain("Show more");
  });

  it.each(["opened", "focused"])("keeps the %s sixth item when a ninth arrives and the headings start", async (how) => {
    let list = overview([item("u"), ...seven], { me: ME });
    const node = await mount(() => list, "ship");
    if (how === "opened") await click(q(card(node, "issue-6"), ".nt-toggle"));
    else lead(card(node, "issue-6"))!.focus();
    list = overview([item("u"), item("u2"), ...seven], { me: ME });
    await reread();
    expect(q(node, ".nt-kh")).not.toBeNull();
    expect(card(node, "issue-6")).not.toBeNull();
    if (how === "focused") expect(document.activeElement).toBe(lead(card(node, "issue-6")));
    else expect(card(node, "issue-6").classList.contains("is-open")).toBe(true);
    // Show fewer still works, and closes the item it folds away.
    expect(q(node, ".nc-more")!.textContent).toBe("Show fewer");
    q(node, ".nc-more")!.focus();
    await click(q(node, ".nc-more"));
    expect(card(node, "issue-6")).toBeNull();
    expect(q(node, ".nc-more")!.textContent).toBe("Show 2 more");
  });
});

describe("the card and its panel", () => {
  it("opens from its text and from the keyboard's button, and keeps the actions in the panel", async () => {
    const node = await mount(overview([item("o", { actions: ["review", "fix", "dismiss"] })]), "ship");
    await click(q(card(node, "o"), ".attn-title"));
    const row = card(node, "o");
    expect(row.classList.contains("is-open")).toBe(true);
    expect(all(row, '.nt-panel [data-focus$=":fix"]')).toHaveLength(1);
    expect(document.activeElement).not.toBeNull();
    expect(q(row, ".nt-toggle")!.getAttribute("aria-expanded")).toBe("true");
  });
});

describe("the bar of tools", () => {
  it("lists each source under Review all, and starts that source's batch", async () => {
    routes["POST /v1/ae/attention/batch"] = { session_id: "s9", title: "Review 2 items: Git repos", path: "/c/s9", item_ids: ["g", "g2"], existing: false };
    const node = await mount(overview([item("g", { actions: ["review"] }), item("g2", { actions: ["review"] }), issue(1, { actions: ["review", "dismiss"] }), issue(2, { actions: ["review", "dismiss"] })], { me: ME }), "ship");
    expect(all(node, ".attn-tools > *").map((n) => n.textContent)[0]).toContain("Assigned to me");
    await click(q(node, ".nt-split-arrow"));
    const lines = all(node, '[data-focus^="tool:review-source:"]');
    expect(lines.map((n) => n.textContent)).toEqual(["Git repos2", "GitHub issues2"]);
    await click(lines[0]);
    const posts = sent.filter((c) => c.method === "POST");
    expect(posts.map((c) => c.path)).toEqual(["/v1/ae/attention/batch"]);
    expect(posts[0]!.body).toEqual({ source: "git", ids: ["g", "g2"] });
    for (const id of ["g", "g2"]) expect(lead(card(node, id))!.textContent).toBe("Open chat");
    expect(lead(card(node, "issue-1"))!.textContent).toBe("Open issue");
  });

  it("says 20 of 25 for a long source, offers it alone too, and sends it once", async () => {
    let release: (value?: unknown) => void = () => undefined;
    hold["POST /v1/ae/attention/batch"] = new Promise((resolve) => (release = resolve));
    const node = await mount(overview(many(25, "pr-failing", { actions: ["review"] }), { me: ME }), "ship");
    const line = () => q(node, '[data-focus="tool:review-source:git"]')!;
    expect(line().textContent).toBe("Git repos20 of 25");
    await click(line());
    table.redraw();
    expect(line().getAttribute("aria-disabled")).toBe("true");
    await click(line());
    const posts = () => sent.filter((c) => c.path === "/v1/ae/attention/batch");
    expect(posts()).toHaveLength(1);
    expect((posts()[0]!.body as { ids: string[] }).ids).toHaveLength(20);
    release();
    await flush();
    expect(line().getAttribute("aria-disabled")).toBe("false");
  });

  it("has no arrow for one short source, whose Review is Review all", async () => {
    const node = await mount(overview(many(3, "pr-failing", { actions: ["review"] }), { me: ME }), "ship");
    expect(q(node, '[data-focus="tool:review-all"]')!.textContent).toContain("Review all 3");
    expect(q(node, ".nt-split-arrow")).toBeNull();
  });

  it("counts the tab's own items under Assigned to me, and shows it only when there are some or it is on", async () => {
    const list = overview([item("g", { assigned: { to: ME } as never }), item("g2"), item("b", { source: "box", kind: "disk", url: "" })], { me: ME });
    const node = await mount(list, "ship");
    const chip = () => q(node, '[data-focus="view:mine"]');
    expect(chip()!.textContent).toBe("Assigned to me1");
    table.setArea("box");
    await flush();
    expect(chip()).toBeNull();
    table.setArea("ship");
    await flush();
    await click(chip());
    table.setArea("box");
    await flush();
    expect(chip()!.getAttribute("aria-pressed")).toBe("true");
    expect(q(node, ".attn-body > .attn-empty")!.textContent).toBe("Nothing on this tab is assigned to you.");
  });

  it("has no colour bar, table head or folds", async () => {
    const node = await mount(overview(many(3, "pr-failing")), "ship");
    expect(q(node, ".nt-comp, .nt-head, .nt-grp-btn")).toBeNull();
    expect(node.textContent).not.toMatch(/Collapse all|Expand urgent|Checked just now/);
  });
});

describe("the bars and the calm day", () => {
  const quiet = [31, 32].map((n) => issue(n, { kind: "issue-report", title: `Report ${n}` }));

  it("says Nothing needs you with the time, no tools, and the bars side by side", async () => {
    const old = issue(40, { dismissed: { at: ago(1), reason: "Known", expires_at: ago(-2) } });
    const node = await mount(overview([], { me: ME, quiet, dismissed: [old] }), "ship");
    expect(q(node, ".nc-calm")!.textContent).toMatch(/^Nothing needs youChecked /);
    expect(all(node, ".attn-tools button")).toHaveLength(0);
    expect(all(node, ".nt-fbar").map((n) => n.dataset.bar)).toEqual(["reports", "dismissed"]);
    await click(q(node, '[data-bar="reports"] .nt-fbar-h'));
    expect(all(node, '[data-bar="reports"] .nc')).toHaveLength(2);
    expect(q(node, '[data-bar="reports"] .nt-pick')).toBeNull();
    expect(lead(card(node, "issue-31"))!.textContent).toBe("Open issue");
    await click(q(node, '[data-bar="dismissed"] .nt-fbar-h'));
    expect(q(node, '[data-bar="dismissed"] li .nc-ic')).not.toBeNull();
    expect(q(node, '[data-bar="dismissed"] .attn-restore')).not.toBeNull();
  });

  it("does not say it when a source could not be read or a filter hides the rows", async () => {
    let node = await mount(overview([], { unknown: ["Key Vault could not be read"] }), "cloud");
    expect(q(node, ".nc-calm")).toBeNull();
    expect(q(node, ".attn-body > .attn-empty")!.textContent).toBe("Could not read Key Vault.");
    unmount(node);
    node = await mount(overview([item("g")]), "cloud");
    expect(q(node, ".nc-calm")).not.toBeNull();
    setFilter("vault");
    await flush();
    expect(q(node, ".nc-calm")).toBeNull();
    expect(q(node, ".attn-filter")).not.toBeNull();
    expect(q(node, ".attn-body > .attn-empty")!.textContent).toBe("Nothing from Key Vault needs you.");
  });

  const empty = (node: HTMLElement) => q(node, ".attn-body > .attn-empty")?.textContent;

  it("says nothing is assigned here, not that nothing needs you, while reports exist", async () => {
    const node = await mount(overview([item("g", { assigned: { to: ME } as never })], { me: ME, quiet }), "ship");
    await click(q(node, '[data-focus="view:mine"]'));
    expect(empty(node)).toBeUndefined();
    unmount(node);
    const other = await mount(overview([item("g")], { me: ME, quiet }), "ship");
    expect(empty(other)).toBe("Nothing on this tab is assigned to you.");
  });

  it("says when the last good read was, after a failed refresh with nothing in hand", async () => {
    const node = await mount(overview([item("g", { assigned: { to: ME } as never })], { me: ME }), "box");
    expect(q(node, ".nc-calm")).not.toBeNull();
    failing = true;
    await reread();
    expect(q(node, ".nc-calm")).toBeNull();
    expect(empty(node)).toMatch(/^Nothing on this tab needed you at the last good read, .+\.$/);
    expect(q(node, '[data-focus="view:mine"]')).toBeNull();
  });

  it("keeps Assigned to me over the calm card while it is on, so it can be turned off", async () => {
    const node = await mount(overview([item("g", { assigned: { to: ME } as never })], { me: ME }), "ship");
    await click(q(node, '[data-focus="view:mine"]'));
    table.setArea("box");
    await flush();
    const chip = () => q(node, '[data-focus="view:mine"]');
    expect(q(node, ".nc-calm")).not.toBeNull();
    expect([chip()!.textContent, chip()!.getAttribute("aria-pressed")]).toEqual(["Assigned to me", "true"]);
    expect(all(node, ".attn-tools > *")).toHaveLength(1);
    await click(chip());
    expect(q(node, ".nc-calm")).not.toBeNull();
    expect(chip()).toBeNull();
  });

  it("says how many the server left out", async () => {
    const node = await mount(overview([], { me: ME, counts: { urgent: 0, review: 2, by_source: { vault: { urgent: 0, review: 2 } } } }), "cloud");
    expect(empty(node)).toBe("2 items on this tab did not fit in the list.");
    expect(q(node, ".attn-more")).toBeNull();
  });

  it("has words for each mix", () => {
    const now = { mine: false, source: null, cut: 0, staleAt: null, unsure: false };
    expect(emptyWords({ ...now, unsure: true })).toBe("Nothing on this tab needs you, as far as could be read.");
    expect(emptyWords({ ...now, mine: true, source: "git", staleAt: "9:00 AM" })).toBe("Nothing from Git repos was assigned to you at the last good read, 9:00 AM.");
    expect(emptyWords({ ...now, mine: true, cut: 1 })).toBe("1 item on this tab did not fit in the list, so some of yours may be missing.");
  });
});

describe("a link that opens a source", () => {
  it("focuses the source's first card and opens its group, with the cards behind Show more", async () => {
    const node = await mount(overview([...many(9, "pr-failing"), ...[1, 2, 3, 4, 5, 6, 7].map((n) => issue(n))], { me: ME }), "ship");
    expect(card(node, "issue-7")).toBeNull();
    expect(table.openSource("issues")).toBe(true);
    expect((document.activeElement as HTMLElement).closest<HTMLElement>(".nc")!.dataset.id).toBe("issue-1");
    expect(card(node, "issue-7")).not.toBeNull();
    expect(table.openSource("vault")).toBe(false);
    expect(getFilter()).toBeNull();
    expect(node.isConnected).toBe(true);
  });

  it("focuses the very item asked for, opening its heading when it is behind Show more (2026-12-23)", async () => {
    const node = await mount(overview([...many(9, "pr-failing"), ...[1, 2, 3, 4, 5, 6, 7].map((n) => issue(n))], { me: ME }), "ship");
    const focused = () => (document.activeElement as HTMLElement).closest<HTMLElement>(".nc")!.dataset.id;
    expect(table.openSource("issues", "issue-3")).toBe(true);
    expect(focused()).toBe("issue-3");
    expect(card(node, "issue-7")).toBeNull();
    expect(table.openSource("issues", "issue-7")).toBe(true);
    expect(focused()).toBe("issue-7");
    expect(table.openSource("issues", "gone")).toBe(true);
    expect(focused()).toBe("issue-1");
  });

  it("points at Assigned to me when that hides the item asked for, never at another item", async () => {
    const node = await mount(overview([item("g", { assigned: { to: ME } as never }), item("g2")], { me: ME }), "ship");
    await click(q(node, '[data-focus="view:mine"]'));
    expect(card(node, "g2")).toBeNull();
    expect(table.openSource("git", "g2")).toBe(false);
    expect(document.activeElement).toBe(q(node, '[data-focus="view:mine"]'));
  });

  it("goes to the Reports bar when the source has only reports", async () => {
    const node = await mount(overview([item("g")], { me: ME, quiet: [issue(31, { kind: "issue-report" })] }), "ship");
    expect(table.openSource("issues")).toBe(true);
    expect(document.activeElement).toBe(q(node, '[data-focus="bar:reports"]'));
  });
});

describe("the look", () => {
  it("is scoped to the four tabs and follows the list's own width", () => {
    const rules = css.replace(/\/\*[\s\S]*?\*\//g, "");
    for (const match of rules.matchAll(/^ *([.#a-z][^{}@;]*)\{/gm)) for (const part of match[1]!.split(/,\n/)) expect(part).toContain(".nt-cards");
    expect(rules).toContain("@container needs-cards (max-width: 560px)");
    // The tick box lies over the card's own toggle, or a press on it would open the card.
    expect(rules).toMatch(/\.nt-row\.nc > \.nt-pick \{\s*z-index: 1;/);
    expect(rules).not.toMatch(/@media \((max|min)-width/);
  });
});

describe("the selection bar and the tick boxes (2026-12-23)", () => {
  const rules = css.replace(/\/\*[\s\S]*?\*\//g, "");

  it("keeps the tick boxes in a narrow card, so they show and hide with the bar", () => {
    // Only a phone page hides them, in style.css, together with the bar.
    expect(rules).not.toMatch(/\.nt-pick[^{}]*\{[^}]*display: none/);
  });

  it("puts the bar, without a frame, and an action's result in the heading's line, so neither moves a row", () => {
    expect(rules).toMatch(/\n\.nt-cards > \.attn-top > \.nt-bulk \{[^}]*padding: 0;\s*border: 0;\s*background: none;/);
    const wide = rules.match(/@container needs-cards \(min-width: 601px\) \{([\s\S]*?)\n\}/)![1]!;
    expect(wide).toMatch(/> \.nt-bulk \{\s*flex: 1 1 0;\s*min-width: min-content;/);
    expect(wide).toMatch(/> \.nt-bulk-result\.is-inline \{\s*flex: 1 1 0;/);
    expect(rules).toMatch(/@media \(pointer: coarse\) \{\s*\.attn\.nt-cards \.nt-bulk \.nt-bulk-btn \{\s*min-height: 44px;/);
  });

  it("wraps the bar's note and keeps the Snooze menu inside the card", () => {
    expect(rules).toMatch(/\.nt-bulk-note \{[^}]*white-space: normal;/);
    expect(rules).toMatch(/\.nt-bulk-menu \{\s*right: 0;\s*left: auto;/);
    const mid = rules.match(/@container needs-cards \(max-width: 860px\) \{([\s\S]*?)\n\}/)![1]!;
    expect(mid).toMatch(/\.nt-bulk-note:not\(:empty\) \{[^}]*width: 0;\s*min-width: 100%;/);
  });

  it("keeps the Undo line apart from the last row", () => {
    expect(rules).toMatch(/\.nt-cards > \.attn-toast:not\(:empty\) \{\s*margin-top: 16px;/);
  });
});

describe("the first tick with no tools (2026-12-23)", () => {
  it("keeps the bar's height on the tools' line while rows can be ticked", async () => {
    const node = await mount(overview([item("m", { kind: "pr-ready", tone: "review", title: "Merge #931", url: "https://github.com/contoso/web/pull/931", actions: ["merge"] })]), "ship");
    const tools = q(node, ".attn-top > .attn-tools")!;
    expect(tools.childElementCount).toBe(0);
    const rules = [...css.matchAll(/(\.nt-cards:has\([^)]*\)[^{]*?)\s*\{\s*min-height: (\d+)px;/g)];
    expect(rules.map((rule) => rule[2])).toEqual(["32", "44"]);
    expect(tools.matches(rules[0][1].trim())).toBe(true);
  });
});

describe("what a closed card says (2026-12-23)", () => {
  const ready = () => item("m", { kind: "pr-ready", tone: "review", title: "Merge #931 Bump", url: "https://github.com/contoso/web/pull/931", actions: ["merge", "dismiss"] });

  it("says Merge once in the Merge button's name", async () => {
    const node = await mount(overview([ready()], { can_chat: true }), "ship");
    const names = [...card(node, "m").querySelectorAll("button")].map((b) => b.getAttribute("aria-label"));
    expect(names).toContain("Merge #931 Bump");
    expect(names.join()).not.toContain("Merge Merge");
  });

  it("shows a failed Snooze inside that card, and names the item on the top line once the card is gone", async () => {
    const node = await mount(overview([ready()]), "ship");
    table.hooks.message!({ root: node } as never, "m", notice("Could not snooze (no).", "error"));
    expect(card(node, "m").querySelector(":scope > .nt-row-msg")!.textContent).toBe("Could not snooze (no).");
    expect(node.querySelector(".nt-page-msg")!.textContent).toBe("");
    card(node, "m").remove();
    table.hooks.message!({ root: node } as never, "m", notice("Could not snooze (no).", "error"));
    expect(node.querySelector(".nt-page-msg")!.textContent).toBe("Merge #931 Bump: Could not snooze (no).");
  });
});

describe("urgent alerts, worst first (2026-12-23)", () => {
  const alert = (id: string, worst: string) =>
    item(id, { source: "git", kind: "alerts-fix", tone: "urgent", title: id, meta: `repo · worst is ${worst}` });

  it("lists them by severity when first seen, and never moves a row for one that arrives later", async () => {
    let rows = [alert("mod", "moderate"), alert("high", "high")];
    const node = await mount(() => overview(rows), "ship");
    const order = () => all(node, ".nc-list .nt-row").map((row) => row.dataset.id);
    expect(order()).toEqual(["high", "mod"]);
    rows = [alert("crit", "critical"), ...rows];
    await reread();
    expect(order()).toEqual(["high", "mod", "crit"]);
    unmount(node);
  });
});

describe("the box's own cards", () => {
  const key = (name: string, kind: string, fields: Partial<AttentionItem> = {}) =>
    item(`secrets:${name}`, { source: "secrets" as never, kind, url: "", title: "Server's words", meta: "server", actions: ["review", "dismiss"], ...fields });
  const said = (it_: AttentionItem) => {
    const [one] = inPlainWords(overview([it_]), new Date(NOW)).items;
    return [one!.title, metaOf(one!, "3 d"), statusOf(one!).words];
  };

  it("counts a key's days by the calendar of this page, beside the date it names", () => {
    // 11 PM here; the key ends tomorrow, under 24 hours away, which the server counts as 0 days.
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 11, 22, 23, 0));
    const soon = (expires: string, days_left: number) =>
      said(key("AE_GITHUB_TOKEN", "secret-soon", { secret: { expires, days_left, checked_at: null } }))[2];
    expect(soon("2026-12-23", 0)).toBe("Ends tomorrow");
    expect(soon("2026-12-22", 0)).toBe("Ends today");
    expect(soon("2026-12-31", 8)).toBe("9 days left");
  });

  it("says which service has trouble and what stops working", () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 11, 23, 12, 0));
    const today = new Date(NOW - 60_000).toISOString();
    const time = new Date(today).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    expect(said(key("AE_GITHUB_TOKEN", "secret-refused", { secret: { expires: null, days_left: null, checked_at: today } }))).toEqual([
      "GitHub refuses its key", expect.stringContaining(`PR cards and Merge stop working · refused ${time}`), "Refused",
    ]);
    expect(said(key("AE_GITHUB_TOKEN", "secret-soon", { secret: { expires: "2027-01-01", days_left: 9, checked_at: null } }))).toEqual([
      "The GitHub key runs out", expect.stringContaining("Jan 1"), "9 days left",
    ]);
    expect(said(key("AE_GITHUB_TOKEN", "secret-expired"))[0]).toBe("The GitHub key ran out");
    expect(said(key("POSTGRES_PASSWORD", "secret-missing"))).toEqual(["The Database key is missing", "The server cannot reach its data", "Missing"]);
  });

  it("keeps the server's title for a key this page does not know, and every id and fingerprint", () => {
    const unknown = key("SOMETHING_NEW", "secret-refused");
    expect(said(unknown)[0]).toBe("Server's words");
    const known = key("AE_GITHUB_TOKEN", "secret-refused");
    const [out] = inPlainWords(overview([known])).items;
    expect([out!.id, out!.kind, out!.fingerprint]).toEqual([known.id, known.kind, known.fingerprint]);
  });

  it("leads a key card with Renew, to its service, and keeps Snooze and the menu", async () => {
    openCard.mockClear();
    const node = await mount(overview([key("AE_GITHUB_TOKEN", "secret-refused")], { me: ME }), "box");
    const row = card(node, "secrets:AE_GITHUB_TOKEN");
    expect(lead(row)!.textContent).toBe("Renew");
    expect(menu(row)).toEqual(["Review", "Dismiss"]);
    expect(q(row, ".nt-snooze-menu")).not.toBeNull();
    await click(lead(row));
    expect(openCard).toHaveBeenCalledWith("secrets:AE_GITHUB_TOKEN", "box");
  });

  it("leads the card of a box that is away with Look, to the Box health band", async () => {
    openCard.mockClear();
    const gone = item("host:offline", { source: "host", kind: "host-failed", tone: "urgent", url: "", title: "The box is not connected", meta: "No chat can start until it is back", actions: ["dismiss"] });
    const node = await mount(overview([gone], { me: ME }), "box");
    const row = card(node, "host:offline");
    expect(lead(row)!.textContent).toBe("Look");
    expect(status(row)).toBe("Not connected");
    await click(lead(row));
    expect(openCard).toHaveBeenCalledWith("box", "box");
  });
});

describe("the grey line on a phone (2026-12-23)", () => {
  it("wraps under 560 px and stays one line above it", () => {
    const rule = /\.attn\.nt-cards \.nt-row\.nc > \.attn-text > \.attn-meta \{[^}]*\}/g;
    const phone = css.slice(css.indexOf("@container needs-cards (max-width: 560px) {"));
    expect(phone.slice(0, phone.indexOf("\n}\n")).match(rule)?.[0]).toContain("white-space: normal");
    expect(css.slice(0, css.indexOf("@container")).match(rule)?.[0]).toContain("white-space: nowrap");
  });
});
