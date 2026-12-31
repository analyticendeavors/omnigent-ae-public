// GitHub issues in Needs you (2026-12-09): the name chip, the one Open button, a row that is not
// yours, and the "N reports hidden" link. Every server call is mocked; names are made up.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { notCounted, type AttentionItem, type AttentionOverview } from "../src/api";
import { activateAttention, attentionSection, deactivateAttention, resetAttentionSeen } from "../src/attention";
import { resetAttention } from "../src/attentionStore";
import { resetFolds } from "../src/fold";
import { assignedToMe, resetAdmins, resetAssignedView } from "../src/needsAssign";
import { issueChip, resetQuiet } from "../src/needsIssues";
import type { AttentionIssueAction } from "../src/api";
import { resetHistories } from "../src/needsMore";
import { resetSelection } from "../src/needsSelect";
import { createNeedsTable } from "../src/needsTable";
import { resetTiles } from "../src/tiles";
import { item, overview } from "./attentionFixtures";
import { resetBars } from "../src/footBars";

vi.mock("../src/boxHealth", () => ({ openCleanup: vi.fn(() => true) }));
// The list reload after an action, made to fail on demand (the rest of the module is the real one).
const reload = vi.hoisted(() => ({ fail: false }));
vi.mock("../src/attention", async (importOriginal) => {
  const real = await importOriginal<typeof import("../src/attention")>();
  return {
    ...real,
    reloadPanel: (p: Parameters<typeof real.reloadPanel>[0]) =>
      reload.fail ? Promise.reject(new Error("render failed")) : real.reloadPanel(p),
  };
});

const flush = () => vi.advanceTimersByTimeAsync(0);
const all = (node: ParentNode, sel: string) => [...node.querySelectorAll<HTMLElement>(sel)];
const q = (node: ParentNode, sel: string) => node.querySelector<HTMLElement>(sel);
const ME = "ana@example.com";

function issue(n: number, fields: Partial<AttentionItem> = {}): AttentionItem {
  const url = `https://github.com/contoso/ops/issues/${n}`;
  return item(`issues:contoso/ops#${n}`, {
    source: "issues",
    kind: "issue-hold",
    tone: "urgent",
    title: `Issue ${n}`,
    meta: `Open 1 d · ops #${n}`,
    url,
    actions: ["dismiss"],
    people: ["Ana"],
    for_you: true,
    open_url: url,
    open_label: "Open issue",
    ...fields,
  });
}

async function mount(list: AttentionOverview) {
  const request = vi.fn(async ({ method, path }: { method: string; path: string }) =>
    `${method} ${path}` === "GET /v1/ae/attention"
      ? { ok: true, status: 200, body: list }
      : { ok: false, status: 500, body: { error: { code: "x", message: "unexpected" } } },
  );
  const openExternal = vi.fn(async () => undefined);
  const context = {
    view: "fabric",
    server: { request },
    navigation: { openSession: vi.fn(), openExternal, openPage: vi.fn() },
  } as unknown as ExtensionContext;
  const table = createNeedsTable({ openTab: vi.fn(), openCard: vi.fn(), hasTab: () => true, measure: () => 1000 });
  const node = attentionSection();
  document.getElementById("root")?.appendChild(node);
  activateAttention(context, node, { waiting: false, table: table.hooks });
  await flush();
  return { node, openExternal };
}

const issuesList = (items: AttentionItem[], quiet: AttentionItem[] = []) =>
  overview(items, { me: ME, sources: ["git", "issues"], ...(quiet.length ? { quiet } : {}) });

beforeEach(() => {
  resetBars();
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
  vi.setSystemTime(new Date("2026-12-09T18:00:00Z"));
});

afterEach(() => {
  deactivateAttention();
  vi.useRealTimers();
});

describe("the name chip", () => {
  it("says one name, Both, N people or No one, and nothing without a people list", () => {
    const word = (fields: Partial<AttentionItem>) => issueChip(fields)?.textContent ?? null;
    const tone = (fields: Partial<AttentionItem>) => issueChip(fields)?.className ?? null;
    expect(word({ people: ["Ana"], for_you: true })).toBe("Ana");
    expect(tone({ people: ["Ana"], for_you: true })).toBe("nt-gh-who is-me");
    expect(tone({ people: ["Ben"], for_you: false })).toBe("nt-gh-who is-other");
    expect(word({ people: ["Ana", "Ben"] })).toBe("Both");
    expect(word({ people: ["Ana", "Ben", "Cy"] })).toBe("3 people");
    expect(word({ people: [] })).toBe("No one");
    expect(word({})).toBeNull();
    expect(issueChip({ people: ["Ana", "Ben"] })!.getAttribute("aria-label")).toBe("On GitHub this is for Ana and Ben");
  });
});

describe("counting and the Assigned to me filter", () => {
  it("leaves out an issue for someone else unless it is assigned here", () => {
    const theirs = issue(2, { people: ["Ben"], for_you: false });
    expect(notCounted(theirs, ME)).toBe(true);
    expect(notCounted(issue(1), ME)).toBe(false);
    expect(notCounted({ ...theirs, assigned: { to: ME, by: ME, at: "2026-12-09T17:00:00Z" } }, ME)).toBe(false);
    expect(assignedToMe(issue(1), ME)).toBe(true);
    expect(assignedToMe(theirs, ME)).toBe(false);
  });

  it("treats a hidden Admin Center assignment as none and falls back to GitHub's for_you", () => {
    const at = "2026-12-09T17:00:00Z";
    const hiddenElsewhere = issue(1, { assigned: { to: "ben@example.com", by: ME, at, hidden: true } });
    expect(assignedToMe(hiddenElsewhere, ME)).toBe(true);
    const hiddenMine = issue(2, { people: ["Ben"], for_you: false, assigned: { to: ME, by: ME, at, hidden: true } });
    expect(assignedToMe(hiddenMine, ME)).toBe(false);
    expect(notCounted(hiddenMine, ME)).toBe(true); // the same answer notForYou gives
  });
});

describe("an issue row", () => {
  it("has one primary Open button that opens the link the server chose, and no second GitHub link", async () => {
    const run = "https://github.com/contoso/ops/actions/runs/42";
    const { node, openExternal } = await mount(
      issuesList([issue(1, { kind: "issue-sentinel", open_url: run, open_label: "Open run" })]),
    );
    const row = q(node, '.nt-rows [data-id="issues:contoso/ops#1"]')!;
    const open = q(row, ".nt-issue-open")!;
    expect(open.textContent).toBe("Open run");
    expect(open.hasAttribute("data-primary")).toBe(true);
    expect(all(row, ".nt-issue-open")).toHaveLength(1);
    expect(q(row, '[data-extra="github"]')).toBeNull(); // the issue's own link would differ: it stays
    open.click();
    await flush();
    expect(openExternal).toHaveBeenCalledWith(run);
  });

  it("skips Open on GitHub when Open already goes to the issue, and dims a row that is not yours", async () => {
    const { node } = await mount(issuesList([issue(1), issue(2, { people: ["Ben"], for_you: false })]));
    const mine = q(node, '.nt-rows [data-id="issues:contoso/ops#1"]')!;
    const theirs = q(node, '.nt-rows [data-id="issues:contoso/ops#2"]')!;
    expect(q(mine, '[data-extra="github"]')).toBeNull();
    expect(q(mine, ".nt-gh-who")!.textContent).toBe("Ana");
    expect(mine.classList.contains("is-elsewhere")).toBe(false);
    expect(theirs.classList.contains("is-elsewhere")).toBe(true);
    expect(q(theirs, ".attn-meta .nt-gh-who")!.textContent).toBe("Ben");
  });
});

const REPORTS = '.nt-fbar[data-bar="reports"]';

describe("the hidden reports", () => {
  it("are counted in one line under the issues and shown on demand", async () => {
    const quiet = [issue(3, { kind: "issue-report", tone: "review", quiet: true } as Partial<AttentionItem>)];
    const { node } = await mount(issuesList([issue(1)], quiet));
    // The Reports hidden bar under the lines (2026-12-15): name, count, the kinds, Show.
    const bar = q(node, REPORTS)!;
    expect(bar.closest(".nt-fbars")).not.toBeNull();
    expect(q(bar, ".nt-fbar-name")!.textContent).toBe("Reports hidden");
    expect(q(bar, ".nt-fbar-cnt")!.textContent).toBe("1");
    expect(q(bar, ".nt-fbar-sum")!.textContent).toBe("trackers, digests, parked notes, info reports");
    expect(q(bar, ".nt-fbar-h")!.getAttribute("aria-label")).toBe("Show 1 hidden report: trackers, digests, parked notes, info reports");
    expect(q(node, '.nt-rows [data-id="issues:contoso/ops#3"]')).toBeNull();
    q(bar, ".nt-fbar-h")!.click();
    await flush();
    expect(q(node, '.nt-rows [data-id="issues:contoso/ops#3"]')).not.toBeNull();
    expect(q(node, `${REPORTS} .nt-fbar-lbl`)!.textContent).toBe("Hide");
    expect(q(node, `${REPORTS} .nt-fbar-h`)!.getAttribute("aria-expanded")).toBe("true");
  });

  it("keeps the issues line when every issue is a hidden report", async () => {
    const quiet = [issue(3, { kind: "issue-report", tone: "review", quiet: true } as Partial<AttentionItem>)];
    const { node } = await mount(issuesList([], quiet));
    expect(q(node, `${REPORTS} .nt-fbar-cnt`)!.textContent).toBe("1");
    q(node, `${REPORTS} .nt-fbar-h`)!.click();
    await flush();
    expect(q(node, '.nt-rows [data-id="issues:contoso/ops#3"]')).not.toBeNull();
    expect(node.textContent).not.toMatch(/\d+ (urgent|to review)/); // listed, never counted
  });

  it("says the whole hidden total when the answer was cut to fit", async () => {
    const quiet = [issue(3, { kind: "issue-report", tone: "review", quiet: true } as Partial<AttentionItem>)];
    const { node } = await mount({ ...issuesList([issue(1)], quiet), quiet_total: 7 });
    expect(q(node, `${REPORTS} .nt-fbar-cnt`)!.textContent).toBe("7");
  });

  it("lets a shown report row open and stay open", async () => {
    const quiet = [issue(3, { kind: "issue-report", tone: "review", quiet: true } as Partial<AttentionItem>)];
    const { node } = await mount(issuesList([issue(1)], quiet));
    q(node, `${REPORTS} .nt-fbar-h`)!.click();
    await flush();
    q(node, '.nt-rows [data-id="issues:contoso/ops#3"] .nt-toggle')!.click();
    await flush();
    const row = q(node, '.nt-rows [data-id="issues:contoso/ops#3"]')!;
    expect(row.classList.contains("is-open")).toBe(true);
    expect(q(row, ".nt-toggle")!.getAttribute("aria-expanded")).toBe("true");
  });

  it("stacks the three bars in one place in order: Reports hidden, Snoozed, Dismissed", async () => {
    const quiet = [issue(3, { kind: "issue-report", tone: "review", quiet: true } as Partial<AttentionItem>)];
    const snoozed = [issue(4, { snoozed: { at: "2026-12-15T10:00:00Z", until: "2026-12-16T17:00:00Z" } } as Partial<AttentionItem>)];
    const dismissed = [issue(5, { dismissed: { reason: "", at: "2026-12-15T10:00:00Z", expires_at: "2026-12-20T00:00:00Z" } } as Partial<AttentionItem>)];
    const { node } = await mount({ ...issuesList([issue(1)], quiet), snoozed, dismissed });
    const bars = all(node, ".attn-body > .nt-fbars > .nt-fbar");
    expect(bars.map((b) => b.dataset.bar)).toEqual(["reports", "snoozed", "dismissed"]);
    // On a phone Reports hidden and Dismissed drop their summary; Snoozed keeps "next back ...".
    expect(bars.map((b) => q(b, ".nt-fbar-sum")!.classList.contains("is-wide"))).toEqual([true, false, true]);
  });

  it("shows no line when nothing is hidden", async () => {
    const { node } = await mount(issuesList([issue(1)]));
    expect(q(node, REPORTS)).toBeNull();
  });
});

// ── phase 2: in-place actions ─────────────────────────────────────────────────────────────────

type Answer = { ok: boolean; status: number; body: unknown };

async function mountActs(list: AttentionOverview, act: (body: { id: string }) => Answer) {
  const posts: Array<Record<string, unknown>> = [];
  let reads = 0;
  const request = vi.fn(async ({ method, path, body }: { method: string; path: string; body?: Record<string, unknown> }) => {
    if (`${method} ${path}` === "GET /v1/ae/attention") {
      reads += 1;
      return { ok: true, status: 200, body: list };
    }
    if (`${method} ${path}` === "POST /v1/ae/attention/issue-act") {
      posts.push(body!);
      return act(body as { id: string });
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
  return { node, posts, reads: () => reads };
}

const ok = (body: { id: string }): Answer => ({
  ok: true,
  status: 200,
  body: { id: body.id, action: "reviewed", already: false, message: "Ticked your review box" },
});
const acting = (n: number, act: AttentionIssueAction, fields: Partial<AttentionItem> = {}) =>
  issue(n, { kind: "issue-checklist", tone: "review", act, ...fields });
const REVIEWED: AttentionIssueAction = { do: "reviewed", label: "Mark reviewed", fp: "0123456789abcdef" };

describe("an issue row's in-place action", () => {
  it("takes the closed row's button from Open issue and posts the id, action and fingerprint", async () => {
    const { node, posts, reads } = await mountActs(issuesList([acting(1, REVIEWED)]), ok);
    const row = q(node, '[data-id="issues:contoso/ops#1"]')!;
    const act = q(row, ".nt-issue-act")! as HTMLButtonElement;
    expect(act.textContent).toBe("Mark reviewed");
    expect(act.hasAttribute("data-primary")).toBe(true);
    expect(q(row, ".nt-issue-open")!.hasAttribute("data-primary")).toBe(false); // waits in the opened row
    expect(act.classList.contains("nt-primary")).toBe(false); // the quiet outline look, as Open run
    const before = reads();
    act.click();
    expect(act.disabled).toBe(true); // no second click while it runs
    await flush();
    expect(posts).toEqual([{ id: "issues:contoso/ops#1", action: "reviewed", fingerprint: "0123456789abcdef" }]);
    expect(reads()).toBeGreaterThan(before); // the list is read again
  });

  it("keeps Open issue when the server offers no action (someone who cannot tick)", async () => {
    const { node } = await mountActs(issuesList([issue(1, { kind: "issue-checklist" })]), ok);
    const row = q(node, '[data-id="issues:contoso/ops#1"]')!;
    expect(q(row, ".nt-issue-act")).toBeNull();
    expect(q(row, ".nt-issue-open")!.hasAttribute("data-primary")).toBe(true);
    expect(q(node, ".nt-mark-all")).toBeNull();
  });

  it("says what failed in the row and lets the click be tried again", async () => {
    const refused = (): Answer => ({
      ok: false,
      status: 409,
      body: { error: { code: "attention_changed", message: "The issue changed on GitHub; reload the list" } },
    });
    const { node } = await mountActs(issuesList([acting(1, REVIEWED)]), refused);
    const act = q(node, '[data-id="issues:contoso/ops#1"] .nt-issue-act')! as HTMLButtonElement;
    act.click();
    await flush();
    expect(node.textContent).toContain("Could not tick your review box");
    expect(node.textContent).toContain("The issue changed on GitHub");
    expect(node.textContent).toContain("Nothing changed on GitHub.");
    expect((q(node, '[data-id="issues:contoso/ops#1"] .nt-issue-act') as HTMLButtonElement).disabled).toBe(false);
  });

  it("says to check GitHub, not that nothing changed, when a write may have landed", async () => {
    const unsure = (): Answer => ({
      ok: false,
      status: 502,
      body: { error: { code: "github_failed", message: "GitHub did not confirm the tick", nothing_written: false } },
    });
    const { node } = await mountActs(issuesList([acting(1, REVIEWED)]), unsure);
    q(node, '[data-id="issues:contoso/ops#1"] .nt-issue-act')!.click();
    await flush();
    expect(node.textContent).toContain("GitHub did not confirm the tick");
    expect(node.textContent).toContain("check the issue on GitHub before trying again");
    expect(node.textContent).not.toContain("Nothing changed on GitHub");
  });

  it("trusts the server's nothing_written over the status", async () => {
    const refusedBefore = (): Answer => ({
      ok: false,
      status: 503,
      body: { error: { code: "no_log", message: "Run prune needs the dispatch log", nothing_written: true } },
    });
    const { node } = await mountActs(issuesList([acting(1, REVIEWED)]), refusedBefore);
    q(node, '[data-id="issues:contoso/ops#1"] .nt-issue-act')!.click();
    await flush();
    expect(node.textContent).toContain("Nothing changed on GitHub.");
  });

  it("waits out a lost Run prune answer instead of calling it failed", async () => {
    const prune: AttentionIssueAction = { do: "prune", label: "Run prune", fp: "fedcba9876543210" };
    const lost = (): Answer => {
      throw new Error("Host request timed out");
    };
    const { node } = await mountActs(issuesList([acting(4, prune, { kind: "issue-prune" })]), lost);
    const act = () => q(node, '[data-id="issues:contoso/ops#4"] .nt-issue-act') as HTMLButtonElement;
    act().click();
    await flush();
    expect(node.textContent).toContain("Still starting.");
    expect(node.textContent).not.toContain("Could not start");
    expect(act().disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(63_000);
    expect(node.textContent).toContain("The start is not confirmed.");
    expect(act().disabled).toBe(false);
  });

  it.each([
    ["a row that is only gone proves nothing", () => [], false],
    ["the server's done mark on the row is the proof", () => [issue(4, { kind: "issue-prune", done_fp: "fedcba9876543210" })], true],
  ])("after a lost Run prune answer, %s", async (_name, after, proven) => {
    const prune: AttentionIssueAction = { do: "prune", label: "Run prune", fp: "fedcba9876543210" };
    let sent = false;
    const lost = (): Answer => {
      sent = true;
      throw new Error("Host request timed out");
    };
    const list = issuesList([acting(4, prune, { kind: "issue-prune" })]);
    const rows = list.items;
    Object.defineProperty(list, "items", { enumerable: true, get: () => (sent ? after() : rows) });
    const { node } = await mountActs(list, lost);
    q(node, '[data-id="issues:contoso/ops#4"] .nt-issue-act')!.click();
    await flush();
    await vi.advanceTimersByTimeAsync(63_000);
    if (proven) expect(node.textContent).not.toContain("The start is not confirmed.");
    else expect(node.textContent).toContain("check the workflow's runs");
  });

  it("turns the button back on when the list reload after a done action fails", async () => {
    const { node } = await mountActs(issuesList([acting(1, REVIEWED)]), ok);
    const act = q(node, '[data-id="issues:contoso/ops#1"] .nt-issue-act')! as HTMLButtonElement;
    reload.fail = true;
    try {
      act.click();
      expect(act.disabled).toBe(true);
      await flush();
      expect(act.disabled).toBe(false);
    } finally {
      reload.fail = false;
    }
  });

  it("asks before Run prune with the server's words and sends nothing on Cancel", async () => {
    const prune: AttentionIssueAction = {
      do: "prune",
      label: "Run prune",
      fp: "fedcba9876543210",
      confirm: "Run prune starts the Mailchimp pruning workflow on the 3 reviewed contacts this report lists.",
    };
    const { node, posts } = await mountActs(issuesList([acting(4, prune, { kind: "issue-prune" })]), ok);
    const act = q(node, '[data-id="issues:contoso/ops#4"] .nt-issue-act')!;
    expect(act.textContent).toBe("Run prune");
    act.click();
    await flush();
    const dialog = q(document.body, '[role="dialog"]')!;
    expect(dialog.textContent).toContain("3 reviewed contacts");
    all(dialog, "button").find((b) => b.textContent === "Cancel")!.click();
    await flush();
    expect(q(document.body, '[role="dialog"]')).toBeNull();
    expect(posts).toEqual([]);
    q(node, '[data-id="issues:contoso/ops#4"] .nt-issue-act')!.click();
    await flush();
    all(document.body, '[role="dialog"] button').find((b) => b.textContent === "Run prune")!.click();
    await flush();
    expect(posts).toEqual([{ id: "issues:contoso/ops#4", action: "prune", fingerprint: "fedcba9876543210" }]);
  });
});

describe("Mark all N reviewed on the Your review box heading", () => {
  it("counts only the rows the viewer can tick and sends each one by itself", async () => {
    const approve: AttentionIssueAction = { do: "approve", label: "Approve", fp: "aaaaaaaaaaaaaaaa" };
    const list = issuesList([
      acting(1, REVIEWED),
      acting(2, { ...REVIEWED, fp: "1111111111111111" }),
      acting(3, approve, { kind: "issue-shorts" }),
      issue(5, { kind: "issue-checklist" }),
    ]);
    const { node, posts } = await mountActs(list, ok);
    expect(q(node, '[data-source="issues"] > .nt-grp-head .nt-mark-all')).toBeNull(); // not on the group line any more
    const all_ = q(node, '.nt-kh[data-kind="issue-checklist"] > .nt-mark-all')! as HTMLButtonElement;
    expect(all_.textContent).toBe("Mark all 2 reviewed");
    expect(all_.getAttribute("aria-label")).toBe("Mark all 2 reviewed in GitHub issues");
    expect(all_.dataset.focus).toBe("issues:mark-all");
    expect(q(node, '.nt-kh[data-kind="issue-checklist"] .nt-kh-n')!.textContent).toBe("3"); // every digest row, tickable or not
    all_.click();
    await flush();
    expect(posts).toEqual([
      { id: "issues:contoso/ops#1", action: "reviewed", fingerprint: "0123456789abcdef" },
      { id: "issues:contoso/ops#2", action: "reviewed", fingerprint: "1111111111111111" },
    ]);
    const note = q(node, ".nt-bulk-result")!;
    expect(note.hidden).toBe(false);
    expect(note.textContent).toContain("Marked 2 reviewed");
  });

  it("names a partial failure in the bulk result message with its reason behind Details", async () => {
    const some = (body: { id: string }): Answer =>
      body.id.endsWith("#2")
        ? { ok: false, status: 409, body: { error: { code: "attention_changed", message: "Your box line is not there" } } }
        : ok(body);
    const { node } = await mountActs(issuesList([acting(1, REVIEWED), acting(2, { ...REVIEWED, fp: "1111111111111111" })]), some);
    q(node, ".nt-mark-all")!.click();
    await flush();
    const note = q(node, ".nt-bulk-result")!;
    expect(note.dataset.result).toBe("error");
    expect(note.textContent).toContain("Marked 1 of 2 reviewed; 1 could not be ticked and stay listed");
    expect(q(note, ".nt-bulk-why")!.textContent).toContain("Your box line is not there");
  });
});

describe("Mark all N reviewed while it runs", () => {
  const three = () => issuesList([acting(1, REVIEWED), acting(2, { ...REVIEWED, fp: "1111111111111111" }), acting(3, { ...REVIEWED, fp: "2222222222222222" })]);

  it("sends nothing for a second press while it is busy", async () => {
    const { node, posts } = await mountActs(three(), ok);
    const button = q(node, ".nt-mark-all")!;
    button.click();
    button.click();
    await flush();
    expect(posts.map((post) => post.id)).toEqual(["issues:contoso/ops#1", "issues:contoso/ops#2", "issues:contoso/ops#3"]);
  });

  it("clears its busy mark after a run where one tick fails and the redraw keeps it", async () => {
    const some = (body: { id: string }): Answer =>
      body.id.endsWith("#2") ? { ok: false, status: 409, body: { error: { code: "attention_changed", message: "Your box line is not there" } } } : ok(body);
    const { node } = await mountActs(three(), some);
    const button = q(node, ".nt-mark-all")!;
    button.click();
    expect(button.getAttribute("aria-disabled")).toBe("true");
    await flush();
    expect(q(node, ".nt-bulk-result")!.textContent).toContain("Marked 2 of 3 reviewed");
    const after = q(node, ".nt-mark-all")!;
    expect(after).not.toBeNull();
    expect(after.getAttribute("aria-disabled")).toBeNull();
    expect(button.getAttribute("aria-disabled")).toBeNull();
  });
});

describe("the focus when Mark all N reviewed is no longer drawn", () => {
  /** Two digests and a review row; a tick that works takes its digest off the next answer, as the server does. */
  async function tickAll(fails: (id: string) => boolean) {
    const list = issuesList([acting(1, REVIEWED), acting(2, { ...REVIEWED, fp: "1111111111111111" }), issue(9, { kind: "issue-review", tone: "review" })]);
    const act = (body: { id: string }): Answer => {
      if (fails(body.id)) return { ok: false, status: 409, body: { error: { code: "attention_changed", message: "Your box line is not there" } } };
      list.items = list.items.filter((item) => item.id !== body.id);
      return ok(body);
    };
    const { node, posts } = await mountActs(list, act);
    q(node, '[data-source="issues"] > .nt-grp-head > .nt-grp-btn')!.click(); // a review-only line starts folded
    await flush();
    const button = q(node, ".nt-mark-all")!;
    button.focus();
    expect(document.activeElement).toBe(button);
    button.click();
    button.click(); // a second press while it runs sends nothing more
    // Marked busy without disabled, which would drop the focus to the page before the redraw.
    expect((button as HTMLButtonElement).disabled).toBe(false);
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(document.activeElement).toBe(button);
    await flush();
    expect(posts).toHaveLength(2);
    expect(q(node, ".nt-mark-all")).toBeNull();
    return node;
  }

  it("goes to the one digest left's own Mark reviewed (2 to 1)", async () => {
    const node = await tickAll((id) => id.endsWith("#2"));
    expect(document.activeElement).toBe(q(node, '[data-source="issues"] [data-id="issues:contoso/ops#2"] .nt-issue-act'));
  });

  it("goes to the GitHub issues group button with no digest left (2 to 0)", async () => {
    const node = await tickAll(() => false);
    expect(q(node, '[data-kind="issue-checklist"]')).toBeNull();
    expect(document.activeElement).toBe(q(node, '[data-source="issues"] > .nt-grp-head > .nt-grp-btn'));
  });
});

// ── the kind headings (2026-12-12): the approved mockup's list, 21 rows in 5 kinds, 5 of them review digests ──

/** The reference list's kinds in its order: 1 failing workflow, 1 Shorts, 5 digests, 12 to review, 2 prunes. */
function referenceList(digests = 5): AttentionItem[] {
  const kinds: Array<[string, number]> = [
    ["issue-sentinel", 1],
    ["issue-shorts", 1],
    ["issue-checklist", digests],
    ["issue-review", 12],
    ["issue-prune", 2],
  ];
  let n = 0;
  return kinds.flatMap(([kind, count]) =>
    Array.from({ length: count }, () => {
      n += 1;
      if (kind === "issue-sentinel") return issue(n, { kind, open_label: "Open run" });
      if (kind === "issue-checklist") return acting(n, { ...REVIEWED, fp: `${n}`.padStart(16, "0") });
      return issue(n, { kind, tone: "review" });
    }),
  );
}

const headings = (node: ParentNode) =>
  all(node, '[data-source="issues"] .nt-kh').map((h) => `${q(h, ".nt-kh-name")!.textContent} ${q(h, ".nt-kh-n")!.textContent}`);

describe("the GitHub issues headings per kind", () => {
  it("heads the drawn rows of each kind with its name and its count over the whole list, before and after Show more", async () => {
    const { node } = await mountActs(issuesList(referenceList()), ok);
    // The first five rows: the failing workflow, the Shorts and three digests. The count is all five digests.
    expect(headings(node)).toEqual(["Workflow failing 1", "Shorts to approve 1", "Your review box 5"]);
    const order = all(node, '[data-source="issues"] .nt-rows > *').map((n) => (n.classList.contains("nt-kh") ? `h:${n.dataset.kind}` : n.dataset.kind ?? n.className));
    expect(order.slice(0, 8)).toEqual(["h:issue-sentinel", "issue-sentinel", "h:issue-shorts", "issue-shorts", "h:issue-checklist", "issue-checklist", "issue-checklist", "issue-checklist"]);
    q(node, '[data-focus="attn.issues:more"]')!.click();
    await flush();
    expect(headings(node)).toEqual(["Workflow failing 1", "Shorts to approve 1", "Your review box 5", "To review 12", "Pruning to run 2"]);
    expect(q(node, '[data-source="issues"] .nt-more')!.textContent).toBe("Show fewer");
    const mark = all(node, ".nt-mark-all");
    expect(mark).toHaveLength(1);
    expect(mark[0]!.closest(".nt-kh")!.getAttribute("data-kind")).toBe("issue-checklist");
    expect(mark[0]!.textContent).toBe("Mark all 5 reviewed");
  });

  it("gives each heading a level 3 heading with no checkbox and no toggle", async () => {
    const { node } = await mountActs(issuesList(referenceList()), ok);
    for (const head of all(node, '[data-source="issues"] .nt-kh')) {
      expect(q(head, "h3.nt-kh-hx")).not.toBeNull();
      expect(q(head, "input, .nt-toggle")).toBeNull();
      expect(head.classList.contains("nt-row")).toBe(false);
    }
    expect(q(node, '.nt-kh[data-kind="issue-checklist"] .nt-kh-n')!.getAttribute("aria-label")).toBe("5 items");
    expect(q(node, '.nt-kh[data-kind="issue-sentinel"] .nt-kh-n')!.getAttribute("aria-label")).toBe("1 item");
  });

  it("draws no heading button for one digest: the row's own Mark reviewed is enough", async () => {
    const { node } = await mountActs(issuesList(referenceList(1)), ok);
    expect(headings(node)).toContain("Your review box 1");
    expect(q(node, ".nt-mark-all")).toBeNull();
    expect(q(node, '.nt-rows [data-kind="issue-checklist"] .nt-issue-act')!.textContent).toBe("Mark reviewed");
  });

  it("draws no Your review box heading without a digest", async () => {
    const { node } = await mountActs(issuesList(referenceList(0)), ok);
    expect(headings(node)).toEqual(["Workflow failing 1", "Shorts to approve 1", "To review 12"]);
    expect(q(node, '.nt-kh[data-kind="issue-checklist"]')).toBeNull();
    expect(q(node, ".nt-mark-all")).toBeNull();
  });

  it("drops the kind words under a heading, and the same item keeps them in the urgent block", async () => {
    const { node } = await mountActs(issuesList(referenceList()), ok);
    const listed = q(node, '.nt-rows [data-id="issues:contoso/ops#1"]')!;
    expect(q(listed, ".nt-kind")).toBeNull();
    expect(listed.classList.contains("is-headed")).toBe(true);
    const urgent = q(node, '.nt-urgent [data-id="issues:contoso/ops#1"]')!;
    expect(q(urgent, ".nt-kind")!.textContent).toBe("Workflow failing · ");
  });

  it("heads shown hidden reports with one Hidden heading counted as the link counts them, and no button", async () => {
    const quiet = [30, 31].map((n) => issue(n, { kind: "issue-report", tone: "review", quiet: true } as Partial<AttentionItem>));
    const { node } = await mountActs({ ...issuesList([issue(1, { kind: "issue-sentinel" })], quiet), quiet_total: 7 }, ok);
    expect(headings(node)).toEqual(["Workflow failing 1"]); // none while they are hidden
    q(node, `${REPORTS} .nt-fbar-h`)!.click();
    await flush();
    expect(headings(node)).toEqual(["Workflow failing 1", "Hidden 2 of 7"]); // 2 rows drawn of the link's 7
    expect(q(node, '.nt-kh[data-kind="hidden"] .nt-kh-n')!.getAttribute("aria-label")).toBe("2 of 7 items");
    const order = all(node, '[data-source="issues"] .nt-rows > *').map((n) => (n.classList.contains("nt-kh") ? `h:${n.dataset.kind}` : n.dataset.id ?? n.className));
    expect(order).toEqual(["h:issue-sentinel", "issues:contoso/ops#1", "h:hidden", "issues:contoso/ops#30", "issues:contoso/ops#31"]);
    expect(q(node, '.nt-rows [data-id="issues:contoso/ops#30"] .nt-kind')!.textContent).toBe("Reports · ");
    expect(q(node, '.nt-kh[data-kind="hidden"] button, .nt-kh[data-kind="hidden"] input')).toBeNull();
    q(node, `${REPORTS} .nt-fbar-h`)!.click();
    await flush();
    expect(headings(node)).toEqual(["Workflow failing 1"]); // collapsing takes the heading away
  });

  it("gives the Hidden heading the plain count when every hidden row is drawn", async () => {
    const quiet = [30, 31, 32].map((n) => issue(n, { kind: "issue-report", tone: "review", quiet: true } as Partial<AttentionItem>));
    const { node } = await mountActs({ ...issuesList([issue(1, { kind: "issue-sentinel" })], quiet), quiet_total: 3 }, ok);
    q(node, `${REPORTS} .nt-fbar-h`)!.click();
    await flush();
    expect(q(node, `${REPORTS} .nt-fbar-cnt`)!.textContent).toBe("3"); // the bar's count is unchanged
    expect(headings(node)).toEqual(["Workflow failing 1", "Hidden 3"]);
    expect(q(node, '.nt-kh[data-kind="hidden"] .nt-kh-n')!.getAttribute("aria-label")).toBe("3 items");
  });

  it("puts mixed hidden kinds under the one Hidden heading, with no second heading for a kind listed above", async () => {
    const listed = [1, 2, 3].map((n) => acting(n, { ...REVIEWED, fp: `${n}`.padStart(16, "0") }));
    const quiet = [
      issue(40, { kind: "issue-checklist", tone: "review", quiet: true } as Partial<AttentionItem>), // a digest the viewer ticked
      issue(41, { kind: "issue-report", tone: "review", quiet: true } as Partial<AttentionItem>),
    ];
    const { node } = await mountActs({ ...issuesList(listed, quiet), quiet_total: 5 }, ok);
    q(node, `${REPORTS} .nt-fbar-h`)!.click();
    await flush();
    expect(q(node, `${REPORTS} .nt-fbar-cnt`)!.textContent).toBe("5");
    expect(headings(node)).toEqual(["Your review box 3", "Hidden 2 of 5"]);
    expect(all(node, '.nt-kh[data-kind="issue-checklist"]')).toHaveLength(1);
    expect(q(node, '.nt-rows [data-id="issues:contoso/ops#40"] .nt-kind')!.textContent).toBe("Your review box · ");
    expect(q(node, '.nt-rows [data-id="issues:contoso/ops#41"] .nt-kind')!.textContent).toBe("Reports · ");
    expect(q(node, '.nt-rows [data-id="issues:contoso/ops#1"] .nt-kind')).toBeNull(); // the listed rows stay headed
  });

  it("puts every row of a kind under one heading at the kind's first place", async () => {
    const list = [issue(1, { kind: "issue-review", tone: "review" }), issue(2, { kind: "issue-shorts", tone: "review" }), issue(3, { kind: "issue-review", tone: "review" })];
    const { node } = await mountActs(issuesList(list), ok);
    expect(headings(node)).toEqual(["To review 2", "Shorts to approve 1"]);
    const ids = all(node, '[data-source="issues"] .nt-rows > .nt-row').map((r) => r.dataset.id);
    expect(ids).toEqual(["issues:contoso/ops#1", "issues:contoso/ops#3", "issues:contoso/ops#2"]);
  });

  it("leaves the headings out of select-all and the selected count", async () => {
    const { node } = await mountActs(issuesList(referenceList()), ok);
    const group = q(node, '[data-source="issues"] input[data-pick-group]') as HTMLInputElement;
    group.click();
    await flush();
    expect(group.checked).toBe(true);
    expect(all(node, '[data-source="issues"] .nt-kh input')).toHaveLength(0);
    expect(q(node, ".nt-bulk-n")!.textContent).toBe("21 selected");
  });

  it("draws no heading in any other source", async () => {
    const git = item("git:a", { source: "git", kind: "pr-failing", tone: "urgent", title: "A PR" });
    const { node } = await mountActs(overview([...referenceList(), git], { me: ME, sources: ["git", "issues"] }), ok);
    expect(q(node, '[data-source="git"] .nt-rows [data-id="git:a"]')).not.toBeNull();
    expect(q(node, '[data-source="git"] .nt-kh')).toBeNull();
    expect(all(node, ".nt-kh").every((h) => h.closest('[data-source="issues"]'))).toBe(true);
    expect(all(node, ".nt-kh").length).toBeGreaterThan(0);
  });
});
