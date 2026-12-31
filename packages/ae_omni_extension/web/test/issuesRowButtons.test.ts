// GitHub issue rows keep their own button (2026-12-12): no per-row Review (issues are reviewed from the group line's
// Review N and Review all), and a row a chat is working on shows the chip only. Every server call is mocked; names are
// made up.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AttentionIssueAction, AttentionItem, AttentionOverview } from "../src/api";
import { activateAttention, attentionSection, deactivateAttention, resetAttentionSeen } from "../src/attention";
import { resetAttention } from "../src/attentionStore";
import { resetFolds } from "../src/fold";
import { resetAdmins, resetAssignedView } from "../src/needsAssign";
import { resetQuiet } from "../src/needsIssues";
import { resetHistories } from "../src/needsMore";
import { resetSelection } from "../src/needsSelect";
import { createNeedsTable } from "../src/needsTable";
import { resetTiles } from "../src/tiles";
import { item, overview } from "./attentionFixtures";
import css from "../src/style.css?raw";

vi.mock("../src/boxHealth", () => ({ openCleanup: vi.fn(() => true) }));

const flush = () => vi.advanceTimersByTimeAsync(0);
const q = (node: ParentNode, sel: string) => node.querySelector<HTMLElement>(sel);
const all = (node: ParentNode, sel: string) => [...node.querySelectorAll<HTMLElement>(sel)];
const ME = "ana@example.com";
const REVIEWED: AttentionIssueAction = { do: "reviewed", label: "Mark reviewed", fp: "0123456789abcdef" };
const WORKING = { session_id: "s1", title: "Review 2 GitHub issues", path: "/c/s1", status: "working" as const };
const FINISHED = { ...WORKING, status: "waiting" as const, note: "The report names 2 items." };

/** A GitHub issue row the server offers Review on: Open issue is its own button, or Mark reviewed with `act`. */
function issue(n: number, fields: Partial<AttentionItem> = {}): AttentionItem {
  const url = `https://github.com/contoso/ops/issues/${n}`;
  return item(`issues:contoso/ops#${n}`, {
    source: "issues",
    kind: "issue-hold",
    tone: "review",
    title: `Issue ${n}`,
    meta: `Open 1 d · ops #${n}`,
    url,
    actions: ["review", "dismiss"],
    people: ["Ana"],
    for_you: true,
    open_url: url,
    open_label: "Open issue",
    ...fields,
  });
}
const ticking = (n: number, fields: Partial<AttentionItem> = {}) => issue(n, { kind: "issue-checklist", act: REVIEWED, ...fields });

const posts: string[][] = [];
async function mount(list: AttentionOverview) {
  const request = vi.fn(async ({ method, path, body }: { method: string; path: string; body?: { ids?: string[] } }) => {
    if (`${method} ${path}` === "GET /v1/ae/attention") return { ok: true, status: 200, body: list };
    if (["POST /v1/ae/attention/batch", "POST /v1/ae/attention/review"].includes(`${method} ${path}`)) {
      posts.push(body?.ids ?? []);
      return { ok: true, status: 200, body: { session_id: "s9", path: "/s/s9", existing: false } };
    }
    return { ok: false, status: 500, body: { error: { code: "x", message: "unexpected" } } };
  });
  const context = {
    view: "fabric",
    server: { request },
    navigation: { openSession: vi.fn(), openExternal: vi.fn(async () => undefined), openPage: vi.fn() },
  } as unknown as ExtensionContext;
  const table = createNeedsTable({ openTab: vi.fn(), openCard: vi.fn(), hasTab: () => true, measure: () => 1000 });
  const node = attentionSection();
  document.getElementById("root")?.appendChild(node);
  activateAttention(context, node, { waiting: false, table: table.hooks });
  await flush();
  return node;
}

const list = (items: AttentionItem[]) => overview(items, { me: ME, sources: ["git", "issues"] });
const rowOf = (node: ParentNode, n: number) => q(node, `.nt-rows [data-id="issues:contoso/ops#${n}"]`)!;
const reviewIn = (row: HTMLElement) => all(row, '[data-focus$=":review"]');
async function openRow(node: ParentNode, n: number): Promise<HTMLElement> {
  q(rowOf(node, n), ".nt-toggle")!.click();
  await flush();
  const row = rowOf(node, n);
  expect(row.classList.contains("is-open")).toBe(true);
  return row;
}

beforeEach(() => {
  posts.length = 0;
  resetTiles();
  resetAttention();
  resetFolds();
  resetAttentionSeen();
  resetSelection();
  resetHistories();
  resetAdmins();
  resetAssignedView();
  resetQuiet();
  window.localStorage.clear();
  document.body.replaceChildren();
  const root = document.createElement("div");
  root.id = "root";
  document.body.appendChild(root);
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(new Date("2026-12-12T18:00:00Z"));
});

afterEach(() => {
  deactivateAttention();
  vi.useRealTimers();
});

describe("an issue row the server offers Review on", () => {
  it("keeps Open issue as its button and draws no Review, closed and opened", async () => {
    const node = await mount(list([issue(1)]));
    const closed = rowOf(node, 1);
    expect(q(closed, ".nt-issue-open")!.hasAttribute("data-primary")).toBe(true);
    expect(q(closed, ".nt-issue-open")!.textContent).toContain("Open issue");
    expect(reviewIn(closed)).toEqual([]);
    const opened = await openRow(node, 1);
    expect(q(opened, ".nt-issue-open")).not.toBeNull();
    expect(reviewIn(opened)).toEqual([]);
  });

  it("keeps Mark reviewed as its button and draws no Review, closed and opened", async () => {
    const node = await mount(list([ticking(2)]));
    const closed = rowOf(node, 2);
    expect(q(closed, ".nt-issue-act")!.textContent).toBe("Mark reviewed");
    expect(q(closed, ".nt-issue-act")!.hasAttribute("data-primary")).toBe(true);
    expect(reviewIn(closed)).toEqual([]);
    const opened = await openRow(node, 2);
    expect(q(opened, ".nt-issue-act")).not.toBeNull();
    expect(reviewIn(opened)).toEqual([]);
  });

  it("draws no Review in the urgent block either", async () => {
    const node = await mount(list([issue(3, { tone: "urgent" })]));
    expect(all(node, '[data-id="issues:contoso/ops#3"]').length).toBeGreaterThan(0);
    expect(all(node, '[data-focus$="issues:contoso/ops#3:review"]')).toEqual([]);
  });

  it("is still offered on the group line as Review N, counting every row", async () => {
    const node = await mount(list([issue(1), ticking(2)]));
    expect(q(node, ".nt-source[data-source='issues'] .attn-review-source")?.getAttribute("aria-label")).toMatch(/^Review 2 in /);
  });

  it("counts and posts only the viewer's rows, leaving out rows that are another person's", async () => {
    const rows = [issue(1), issue(2, { for_you: false, people: ["Ben"] }), ticking(3), issue(4, { for_you: false, people: ["Cy"] }), issue(5)];
    const node = await mount(list(rows));
    const button = q(node, ".nt-source[data-source='issues'] .attn-review-source")!;
    expect(button.getAttribute("aria-label")).toMatch(/^Review 3 in /);
    button.click();
    await flush();
    expect(posts).toHaveLength(1);
    expect([...posts[0]!].sort()).toEqual(["issues:contoso/ops#1", "issues:contoso/ops#3", "issues:contoso/ops#5"]);
  });

  it("leaves the same rows out of the toolbar's Review all", async () => {
    const node = await mount(list([issue(1), issue(2, { for_you: false, people: ["Ben"] }), ticking(3)]));
    const master = q(node, '.attn-tools .btn[aria-label^="Review all"]')!;
    expect(master.getAttribute("aria-label")).toBe("Review all 2");
    master.click();
    await flush();
    expect(posts.flat().sort()).toEqual(["issues:contoso/ops#1", "issues:contoso/ops#3"]);
  });

  it("keeps a for_you false row whose visible assignee is the viewer, and a row of a source that never sets for_you", async () => {
    const mine = issue(1, { for_you: false, people: ["Ben"], assigned: { to: ME, by: ME, at: "2026-12-12T10:00:00Z" } });
    const node = await mount(list([mine, issue(2), item("g1", { for_you: undefined }), item("g2", { for_you: undefined })]));
    expect(q(node, ".nt-source[data-source='issues'] .attn-review-source")!.getAttribute("aria-label")).toMatch(/^Review 2 in /);
    expect(q(node, ".nt-source[data-source='git'] .attn-review-source")!.getAttribute("aria-label")).toMatch(/^Review 2 in /);
  });

  it("leaves another source's row its own Review", async () => {
    const node = await mount(list([item("g1"), issue(1)]));
    expect(all(node, '.nt-rows [data-id="g1"] [data-focus="g1:review"]')).toHaveLength(1);
    expect(reviewIn(rowOf(node, 1))).toEqual([]);
  });
});

describe("an issue row a chat is working on", () => {
  it("shows the chip only while closed, with Open issue in the opened row (Open issue row)", async () => {
    const node = await mount(list([issue(1, { working: WORKING })]));
    const closed = rowOf(node, 1);
    expect(q(closed, ".attn-status-working")?.textContent).toBe("Chat working");
    expect(q(closed, ".nt-issue-open")).toBeNull();
    // Snooze stays in the row's menu, as on every held row; no button that acts on the item, except Dismiss, which stays.
    expect(all(q(closed, ".attn-actions")!, "button[data-focus]").filter((b) => !b.dataset.focus?.endsWith(":dismiss"))).toEqual([]);
    expect(q(closed, ".attn-working")!.textContent).toContain("Claude is on it: Review 2 GitHub issues");
    const opened = await openRow(node, 1);
    expect(q(opened, ".nt-issue-open")).not.toBeNull();
  });

  it("shows the chip only, and no Mark reviewed until the chat has finished (Mark reviewed row)", async () => {
    const node = await mount(list([ticking(2, { working: WORKING })]));
    const closed = rowOf(node, 2);
    expect(q(closed, ".attn-status-working")).not.toBeNull();
    expect(q(closed, ".nt-issue-act")).toBeNull();
    expect(q(closed, ".nt-issue-open")).toBeNull();
    // Snooze stays in the row's menu, as on every held row; no button that acts on the item, except Dismiss, which stays.
    expect(all(q(closed, ".attn-actions")!, "button[data-focus]").filter((b) => !b.dataset.focus?.endsWith(":dismiss"))).toEqual([]);
    const opened = await openRow(node, 2);
    expect(q(opened, ".nt-issue-act")).toBeNull();
    expect(q(opened, ".nt-issue-open")).not.toBeNull();
  });

  it("gives Open issue back with the finished line and the server's note (Open issue row)", async () => {
    const node = await mount(list([issue(1, { working: FINISHED })]));
    const row = rowOf(node, 1);
    expect(q(row, ".attn-status-working")).toBeNull();
    expect(q(row, ".attn-working.attn-waiting")!.textContent).toContain("Review 2 GitHub issues finished. The report names 2 items.");
    expect(q(row, ".nt-issue-open")!.hasAttribute("data-primary")).toBe(true);
    expect(reviewIn(row)).toEqual([]);
  });

  it("gives Mark reviewed back with the finished line, since that press finishes the item (Mark reviewed row)", async () => {
    const node = await mount(list([ticking(2, { working: FINISHED })]));
    const row = rowOf(node, 2);
    expect(q(row, ".attn-status-working")).toBeNull();
    expect(q(row, ".attn-working.attn-waiting")!.textContent).toContain("The report names 2 items.");
    expect(q(row, ".nt-issue-act")!.hasAttribute("data-primary")).toBe(true);
    expect(reviewIn(row)).toEqual([]);
  });
});

describe("a group line on a phone", () => {
  it("lets its button take its own line when the name and pills do not fit beside it", () => {
    // Three pills and Review N clipped the pills at 390 px while the line could not wrap (2026-12-12).
    const phone = /@container admin \(max-width: 520px\) \{[^@]*?\n {2}\.nt-grp-head \{\n {4}flex-wrap: (\w+);/.exec(css);
    expect(phone?.[1]).toBe("wrap");
  });
});
