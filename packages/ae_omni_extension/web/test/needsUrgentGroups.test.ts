// The Overview's grouped Urgent now (2026-12-10, needsTable.ts urgentSource): a heading per source in oldest-first
// order, a heading per kind by the level 2 rule, three rows then "Show N more", folds remembered per heading,
// Copy oldest only where every row's action is Copy text, and the focus kept on the control a person used.
// needsModel.test.ts covers the grouping itself; every server call here is mocked.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AttentionItem, AttentionOverview } from "../src/api";
import { activateAttention, attentionSection, deactivateAttention, resetAttentionSeen } from "../src/attention";
import { resetAttention, setAttention } from "../src/attentionStore";
import { rememberedFold, resetFolds, saveFold } from "../src/fold";
import { resetAssignedView } from "../src/needsAssign";
import { resetPosts } from "../src/needsPost";
import { createNeedsTable } from "../src/needsTable";
import { resetTiles } from "../src/tiles";
import { item, overview } from "./attentionFixtures";

vi.mock("../src/boxHealth", () => ({ openCleanup: vi.fn(() => true) }));
const actions = vi.hoisted(() => ({
  copyDraft: vi.fn(async (_text: string): Promise<"Copied" | "Copy failed"> => "Copied"),
  openNeedsEditor: vi.fn(() => false),
  openPost: vi.fn(async () => ({ label: "Copied, opened" })),
  postPosted: vi.fn(async () => ({ ok: true })),
  postSkipped: vi.fn(async () => ({ ok: true })),
  canCopyFresh: vi.fn(() => false),
  startFreshCopy: vi.fn(() => null),
}));
vi.mock("../src/socialActions", () => actions);

const flush = () => vi.advanceTimersByTimeAsync(0);
const settle = async () => {
  for (let i = 0; i < 6; i += 1) await flush();
};
const all = (node: ParentNode, sel: string) => [...node.querySelectorAll<HTMLElement>(sel)];
const q = (node: ParentNode, sel: string) => node.querySelector<HTMLElement>(sel);
const ok = (body: unknown) => ({ ok: true, status: 200, body });

let currentList: AttentionOverview;
const slotsAsked: string[] = [];
let slotDraft: string | null = "Draft words";
function stub() {
  const request = vi.fn(async ({ method, path, body }: { method: string; path: string; body?: unknown }) => {
    const key = `${method} ${path}`;
    if (key === "GET /v1/ae/attention") return ok(currentList);
    if (key === "POST /v1/ae/social/slot") {
      const slot = (body as { id?: string; slot?: string } | undefined) ?? {};
      slotsAsked.push(String(slot.id ?? slot.slot ?? JSON.stringify(body)));
      return ok({ id: "x", kind: "video", platform: "linkedin", channel: "ae", title: "T", tool: null, state: "planned", has_draft: slotDraft !== null, draft: slotDraft === null ? null : { text: slotDraft, topic: null, by: "auto", edited: false }, draft_rev: "r1", visual: null });
    }
    if (key === "GET /v1/ae/social") return ok({ channel_ids: {}, slots: [] });
    if (path.startsWith("/v1/ae/attention/history")) return ok({ id: "x", first_seen: null, events: [] });
    return { ok: false, status: 500, body: { error: { code: "x", message: `unexpected ${key}` } } };
  });
  return {
    view: "fabric",
    server: { request },
    navigation: { openSession: vi.fn(), openExternal: vi.fn(), openPage: vi.fn() },
  } as unknown as ExtensionContext;
}

async function mount(list: AttentionOverview): Promise<HTMLElement> {
  const table = createNeedsTable({ openTab: vi.fn(), openCard: vi.fn(), hasTab: () => true, measure: () => 1000 });
  const node = attentionSection();
  document.getElementById("root")?.appendChild(node);
  currentList = list;
  activateAttention(stub(), node, { waiting: false, table: table.hooks });
  await flush();
  return node;
}

const post = (n: number, iso: string, fields: Partial<AttentionItem> = {}) =>
  item(`social:p${n}`, { source: "social", kind: "post-overdue", title: `Post number ${n}`, meta: "due today, not posted", url: "", slot: `p${n}`, actions: ["dismiss"], first_seen: iso, ...fields });
const alert = () => item("git:alerts", { kind: "alerts-fix", title: "3 alerts: css-what", meta: "web · worst is moderate", actions: ["fix", "dismiss"], first_seen: "2026-11-18T12:00:00Z" });
const issue = () =>
  item("issues:1", { source: "issues", kind: "issue-sentinel", title: "build.yml", url: "https://github.com/contoso/web/issues/1", actions: ["dismiss"], first_seen: "2026-12-01T12:00:00Z" });
// Five posts, given newest first: the block shows them oldest first.
const FIVE = () => [5, 4, 3, 2, 1].map((n) => post(n, `2026-12-0${n + 2}T12:00:00Z`));
const SAMPLE = () => overview([...FIVE(), issue(), alert()], { sources: ["git", "social", "issues"] });
const block = (node: HTMLElement) => q(node, ".attn-body > .nt-urgent.nt-ug")!;
const src = (node: HTMLElement, source: string) => q(block(node), `.nt-ug-src[data-source="${source}"]`)!;

beforeEach(() => {
  resetTiles();
  resetAttention();
  resetFolds();
  resetAttentionSeen();
  resetAssignedView();
  resetPosts();
  slotsAsked.length = 0;
  slotDraft = "Draft words";
  actions.copyDraft.mockClear();
  window.localStorage.clear();
  document.body.replaceChildren();
  const root = document.createElement("div");
  root.id = "root";
  document.body.appendChild(root);
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(new Date("2026-12-10T12:00:00Z"));
});

afterEach(() => {
  deactivateAttention();
  vi.useRealTimers();
});

describe("the grouped Urgent now (2026-12-10)", () => {
  it("draws a heading per source, oldest source first, with its icon, name and count", async () => {
    const node = await mount(SAMPLE());
    const heads = all(block(node), ".nt-ug-src > .nt-ug-h .nt-ug-name");
    expect(heads.map((h) => h.textContent)).toEqual(["Git repos", "GitHub issues", "Social posts"]);
    expect(all(block(node), ".nt-ug-src > .nt-ug-h .nt-ug-count").map((c) => c.textContent)).toEqual(["1", "1", "5"]);
    expect(all(block(node), ".nt-ug-src > .nt-ug-h .nt-ug-icon svg")).toHaveLength(3);
    // The community block keeps its own place and flat rows: nothing of it is grouped.
    expect(q(node, ".nt-comm")).toBeNull();
  });

  it("lists an urgent YouTube Studio row under its own heading with Copy desktop prompt as its one action (2026-12-10)", async () => {
    const studio = item("studio:fakeEpis001", {
      source: "studio",
      kind: "studio-link",
      title: "4 Shorts ready to link",
      meta: "AE · Fake episode",
      url: "",
      prompt: "Fake prompt.",
      count: 4,
      actions: ["dismiss"],
      first_seen: "2026-12-09T12:00:00Z",
    });
    const node = await mount(overview([studio, alert()], { sources: ["git", "studio"] }));
    const head = src(node, "studio");
    expect(head.querySelector(".nt-ug-h .nt-ug-name")?.textContent).toBe("YouTube Studio");
    expect(head.querySelector(".nt-ug-h .nt-ug-icon svg")).not.toBeNull();
    const row = head.querySelector<HTMLElement>('[data-id="studio:fakeEpis001"]')!;
    // The title says the kind already, so the row does not repeat it.
    expect(row.querySelector(".nt-kind")).toBeNull();
    expect(row.querySelector(".attn-title")?.textContent).toBe("4 Shorts ready to link");
    // The closed row keeps one action: Copy desktop prompt, as the primary.
    const buttons = all(row, ".attn-actions button[data-focus]");
    expect(buttons.map((b) => b.dataset.focus)).toEqual(["u:studio:fakeEpis001:copy"]);
    expect(buttons[0].textContent).toBe("Copy desktop prompt (4)");
    expect(buttons[0].hasAttribute("data-primary")).toBe(true);
  });

  it("puts a kind heading over five posts, oldest first, and drops the repeated kind words from their rows", async () => {
    const node = await mount(SAMPLE());
    const social = src(node, "social");
    const kind = q(social, ".nt-ug-kind")!;
    expect(q(kind, ".nt-ug-name")!.textContent).toBe("Posts past their slot");
    expect(all(kind, ".nt-row").map((row) => row.dataset.id)).toEqual(["social:p1", "social:p2", "social:p3"]);
    expect(q(kind, ".nt-row .nt-kind")).toBeNull();
    // One kind of three or fewer: rows sit under the source heading and keep their kind words.
    const git = src(node, "git");
    expect(q(git, ".nt-ug-kind")).toBeNull();
    expect(q(git, ".nt-row .nt-kind")!.textContent).toBe("Alerts to fix · ");
    // The age ends the meta line of a grouped row; a post's meta already says how late it is.
    expect(q(git, ".attn-meta")!.textContent).toBe("web · worst is moderate · 22 d");
  });

  it("shows three rows and Show 2 more naming the next titles, then every row and back, with the focus kept", async () => {
    const node = await mount(SAMPLE());
    const more = () => q(src(node, "social"), ".nt-ug-more")!;
    expect(q(more(), ".nt-ug-more-go")!.textContent).toBe("Show 2 more");
    expect(q(more(), ".nt-ug-next")!.textContent).toBe(" · Post number 4, Post number 5");
    more().focus();
    more().click();
    await flush();
    expect(all(src(node, "social"), ".nt-row")).toHaveLength(5);
    expect(more().textContent).toBe("Show fewer");
    expect(more().getAttribute("aria-expanded")).toBe("true");
    expect(document.activeElement).toBe(more());
    more().click();
    await flush();
    expect(all(src(node, "social"), ".nt-row")).toHaveLength(3);
  });

  it("reads Show 17 more under twenty rows", async () => {
    const twenty = Array.from({ length: 20 }, (_, n) => item(`g-${n}`, { first_seen: `2026-12-01T${String(n).padStart(2, "0")}:00:00Z` }));
    const node = await mount(overview(twenty));
    expect(q(src(node, "git"), ".nt-ug-more-go")!.textContent).toBe("Show 17 more");
  });

  it("folds a source and a kind under the keys urgent:<source> and urgent:<source>:<kind>, with a summary and the focus kept", async () => {
    const node = await mount(SAMPLE());
    const head = () => q(src(node, "issues"), ".nt-ug-btn")!;
    expect(head().getAttribute("aria-expanded")).toBe("true");
    head().focus();
    head().click();
    await flush();
    expect(rememberedFold("urgent:issues")).toBe(false);
    expect(head().getAttribute("aria-expanded")).toBe("false");
    expect(q(src(node, "issues"), ".nt-ug-sum")!.textContent).toBe("Workflow failing · build.yml · 9 d");
    expect(q(src(node, "issues"), ".nt-row")).toBeNull();
    expect(document.activeElement).toBe(head());
    const kindHead = () => q(src(node, "social"), ".nt-ug-kind .nt-ug-btn")!;
    kindHead().click();
    await flush();
    expect(rememberedFold("urgent:social:post-overdue")).toBe(false);
    expect(q(src(node, "social"), ".nt-ug-kind .nt-row")).toBeNull();
  });

  it("draws a heading folded when its fold was saved so", async () => {
    saveFold("urgent:git", false);
    const node = await mount(SAMPLE());
    expect(q(src(node, "git"), ".nt-ug-btn")!.getAttribute("aria-expanded")).toBe("false");
    expect(q(src(node, "git"), ".nt-row")).toBeNull();
    expect(q(src(node, "social"), ".nt-ug-btn")!.getAttribute("aria-expanded")).toBe("true");
  });

  it("offers Copy oldest only on a source whose rows all copy, and copies the oldest post's draft", async () => {
    const node = await mount(SAMPLE());
    expect(q(src(node, "git"), ".nt-ug-copy")).toBeNull();
    expect(q(src(node, "issues"), ".nt-ug-copy")).toBeNull();
    const copy = q(src(node, "social"), ".nt-ug-copy")!;
    expect(copy.textContent).toBe("Copy oldest");
    expect(copy.dataset.focus).toBe("u:urgent:social:copy");
    copy.click();
    await settle();
    expect(slotsAsked.join(" ")).toContain("p1");
    expect(actions.copyDraft).toHaveBeenCalledWith("Draft words");
  });

  it("drops Copy oldest when one row has another action", async () => {
    const node = await mount(overview([post(1, "2026-12-03T12:00:00Z"), post(2, "2026-12-04T12:00:00Z", { actions: ["review", "dismiss"] })]));
    expect(q(src(node, "social"), ".nt-ug-copy")).toBeNull();
  });

  it("gives the focus back to an urgent row's toggle when its Close shuts it", async () => {
    const node = await mount(SAMPLE());
    const toggle = () => q(src(node, "git"), '[data-id="git:alerts"] .nt-toggle')!;
    toggle().click();
    await flush();
    const close = q(src(node, "git"), '[data-id="git:alerts"] .nt-close')!;
    expect(document.activeElement).toBe(close);
    close.click();
    await flush();
    expect(document.activeElement).toBe(toggle());
  });

  it("keeps every focus mark in the block on the urgent prefix and the N urgent not shown line", async () => {
    const list = SAMPLE();
    list.more = 4;
    list.counts.urgent += 4;
    const node = await mount(list);
    expect(all(block(node), "[data-focus]").every((mark) => mark.dataset.focus!.startsWith("u:"))).toBe(true);
    expect(q(node, ".nt-urgent-more")!.textContent).toBe("4 urgent not shown");
  });

  it("says No draft yet on Copy oldest itself when the oldest row is folded away (review round 1)", async () => {
    slotDraft = null;
    saveFold("urgent:social", false);
    const node = await mount(SAMPLE());
    expect(q(src(node, "social"), '.nt-row[data-id="social:p1"]')).toBeNull();
    q(src(node, "social"), ".nt-ug-copy")!.click();
    await settle();
    const copy = q(src(node, "social"), ".nt-ug-copy")!;
    expect(copy.textContent).toBe("No draft yet");
    expect(copy.title).toBe("No draft yet. Open the row, then Open the post to write it.");
    expect(actions.copyDraft).not.toHaveBeenCalled();
  });

  it("drops Show fewer once an expanded group is back to three rows (review round 1)", async () => {
    const node = await mount(SAMPLE());
    q(src(node, "social"), ".nt-ug-more")!.click();
    await flush();
    expect(q(src(node, "social"), ".nt-ug-more")!.textContent).toBe("Show fewer");
    setAttention(overview([...FIVE().slice(2), issue(), alert()], { sources: ["git", "social", "issues"] }));
    await flush();
    expect(all(src(node, "social"), ".nt-row")).toHaveLength(3);
    expect(q(src(node, "social"), ".nt-ug-more")).toBeNull();
    // Back to five, the group starts closed again: the stale expanded key was cleared.
    setAttention(SAMPLE());
    await flush();
    expect(q(src(node, "social"), ".nt-ug-more-go")!.textContent).toBe("Show 2 more");
  });

  it("moves the focus to the source heading when a focused kind heading goes on a refresh (review round 1)", async () => {
    const node = await mount(SAMPLE());
    q(src(node, "social"), ".nt-ug-kind .nt-ug-btn")!.focus();
    // Two posts of one kind: no kind heading any more.
    setAttention(overview([...FIVE().slice(3), issue(), alert()], { sources: ["git", "social", "issues"] }));
    await flush();
    expect(q(src(node, "social"), ".nt-ug-kind")).toBeNull();
    expect((document.activeElement as HTMLElement).dataset.focus).toBe("u:urgent:social:fold");
  });

  it("folds the urgent source and kind headings on Collapse all (review round 1)", async () => {
    const node = await mount(SAMPLE());
    all(node, ".attn-tools button").find((b) => b.getAttribute("aria-label") === "Collapse all")!.click();
    await flush();
    for (const key of ["urgent:git", "urgent:issues", "urgent:social", "urgent:social:post-overdue"]) expect(rememberedFold(key)).toBe(false);
    expect(q(block(node), ".nt-row")).toBeNull();
    expect(all(block(node), ".nt-ug-src > .nt-ug-h .nt-ug-btn").every((b) => b.getAttribute("aria-expanded") === "false")).toBe(true);
  });

  it("puts each source toggle in an h3 and each kind toggle in an h4, with Copy oldest outside (review round 1)", async () => {
    const node = await mount(SAMPLE());
    expect(all(block(node), ".nt-ug-src > .nt-ug-h > h3 > .nt-ug-btn")).toHaveLength(3);
    expect(all(block(node), ".nt-ug-kind > .nt-ug-h > h4 > .nt-ug-btn")).toHaveLength(1);
    const copy = q(src(node, "social"), ".nt-ug-copy")!;
    expect(copy.closest("h3, h4")).toBeNull();
    expect(copy.parentElement!.classList.contains("nt-ug-h")).toBe(true);
  });
});
