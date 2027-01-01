// The Admin Center's Box health monitor (2026-10-28, boxHealth.ts): the summary's order and
// "+n more", the missing and stale states, the tile, the Details dialog, the hints, and who
// sees what (a box admin who is not an OmniGent admin gets one card and one tile).
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BoxActionOffer, BoxCleanupState, BoxHealthView, BoxUser } from "../src/api";
import { getFilter, resetAttention, setAttention } from "../src/attentionStore";
import { bandCard, cardHealth, openByDefault } from "../src/board";
import {
  activateBoxHealth,
  agoText,
  datedClock,
  BOX_HEALTH_HINTS,
  POLL_MS,
  boxHealthSection,
  countText,
  deactivateBoxHealth,
  detailsBody,
  FAST_POLL_MS,
  offerForNeed,
  openCleanup,
  openDetails,
  rendersText,
  sizeText,
  sparkline,
  summaryNode,
  tileOf,
  updateSummary,
  worstOf,
} from "../src/boxHealth";
import { ACCESS_RETRY_MS, activateFabric, deactivateFabric } from "../src/fabric";
import { HINT_MAX, hasOpenHint } from "../src/hint";
import { getTile, resetTiles } from "../src/tiles";
import { item, overview } from "./attentionFixtures";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

const GIB = 1024 ** 3;

function view(extra: Partial<BoxHealthView> = {}): BoxHealthView {
  return {
    state: "ok",
    tone: "green",
    read_at: "2026-10-28T17:30:00Z",
    age_s: 180,
    slow_read_at: "2026-10-28T17:05:00Z",
    slow_age_s: 1500,
    host: "box-example",
    needs: [],
    areas: [
      { id: "heat", label: "Heat", tone: "green", value: "CPU 91C · SSD 49C", title: "one hot reading" },
      { id: "cpu", label: "CPU", tone: "green", value: "Load 11 of 32", title: "" },
      { id: "memory", label: "Memory", tone: "green", value: "42 of 122 GiB", title: "" },
      { id: "storage", label: "Storage", tone: "green", value: "/tmp 46% inodes", title: "" },
      { id: "bloat", label: "Bloat", tone: "green", value: "Nothing stale", title: "" },
    ],
    details: {
      heat: { cpu_c: 91, nvme_c: 49, chassis_c: 89, gpu_c: 80, gpu_power_w: 112 },
      cpu: { threads: 32, load1: 11, load5: 8, load15: 5, busy_pct: 34, psi_some_avg60: 9 },
      memory: {
        total_b: 122 * GIB,
        used_b: 42 * GIB,
        used_pct: 34,
        shmem_b: 0,
        swap_total_b: 8 * GIB,
        swap_free_b: 4 * GIB,
        tmpfs: [{ path: "/tmp", used_b: 12 * GIB }],
      },
      mounts: [
        { path: "/tmp", fstype: "tmpfs", size_b: 62 * GIB, used_b: 12 * GIB, space_pct: 19, inodes: 1048576, inodes_used: 482000, inodes_pct: 46 },
      ],
      users: [
        {
          label: "UserA",
          kind: "box",
          claude: [{ where: "tmp", readable: true, sessions: 477, stale_sessions: 268, files: 252775, bytes: 13 * GIB }],
          litter: [{ group: "sec-appr-*", entries: 7081, stale: 7000 }],
          worktrees: { count: 24, bytes: 6 * GIB, older_14d: 6, with_changes: 3, partial: false },
        },
        { label: "UserB", kind: "box", claude: [{ where: "tmp", readable: false, top_age_days: 0.3 }], litter: [] },
        { label: "UserB", kind: "container", running: true, writable_b: 293e6, home_b: 1.2 * GIB, claude: [], litter: [] },
      ],
      guard: { running: true, locked: 14, failed: 0, age_s: 10, claude_processes: 12, claude_unmatched: 0, claude_remote: 4 },
      system: { uptime_s: 532000, failed_units: [], failed_user_units: [] },
    },
    history: { step_s: 900, end: null, cpu_c: [60, null, 70], nvme_c: [], load1: [], mem_pct: [], disk_pct: [] },
    settings: [
      { name: "AE_BOX_HEALTH_STALE_MINUTES", side: "server", value: "15", hint: "A reading older than this many minutes turns the card amber." },
      { name: "AE_BOX_USERS", side: "host", value: "set on the box", hint: "Maps box user ids and host containers to the names the card shows." },
    ],
    setup: null,
    ...extra,
  };
}

const need = (n: number, tone: "amber" | "red" = "amber") => ({
  key: `k${n}`,
  area: "bloat",
  tone,
  text: `Need ${n}`,
  detail: `Detail ${n}`,
  owner: null,
});

type Reply = { ok: boolean; status: number; body: unknown };
const ok = (body: unknown): Reply => ({ ok: true, status: 200, body });

function stubContext(replies: Record<string, Reply[]>) {
  const request = vi.fn(async ({ path }: { method: string; path: string }) => {
    return (
      replies[path]?.shift() ?? { ok: false, status: 500, body: { error: { message: `no reply for ${path}` } } }
    );
  });
  const context = {
    view: "fabric",
    server: { request },
    navigation: {},
    theme: {
      getCurrent: vi.fn(async () => ({ theme: "light" })),
      subscribe: vi.fn(async () => ({ dispose: vi.fn() })),
    },
  } as unknown as ExtensionContext;
  return { context, request, paths: () => request.mock.calls.map((c) => c[0].path) };
}

const flush = async () => {
  for (let i = 0; i < 6; i++) await new Promise((resolve) => setTimeout(resolve, 0));
};

beforeEach(() => {
  document.body.replaceChildren();
  const root = document.createElement("div");
  root.id = "root";
  document.body.appendChild(root);
  resetTiles();
  resetAttention();
});

afterEach(() => {
  vi.useRealTimers();
  deactivateBoxHealth();
  deactivateFabric();
  resetTiles();
  resetAttention();
  vi.restoreAllMocks();
});

describe("the words", () => {
  it("shortens sizes, counts and ages", () => {
    expect(sizeText(13 * GIB)).toBe("13 GB");
    expect(sizeText(1.5 * GIB)).toBe("1.5 GB");
    expect(sizeText(null)).toBe("n/a");
    expect(countText(26132)).toBe("26k");
    expect(countText(1204)).toBe("1,204");
    expect(countText(1_050_000)).toBe("1.05M");
    expect(agoText(10)).toBe("just now");
    expect(agoText(180)).toBe("3 m ago");
    expect(agoText(7200)).toBe("2 h ago");
  });
});

describe("the summary", () => {
  it("puts the tiles first, then the cleanup request, then the way to Needs you and Details", () => {
    setAttention(overview([item("b1", { source: "box", kind: "heat" }), item("g1")]));
    const node = summaryNode(view({ needs: [need(1)] }), () => {});
    expect([...node.children].map((n) => n.className)).toEqual(["bh-first", "bt-tiles", "bh-ask-slot", "bh-request", "band-acts"]);
    expect([...node.querySelectorAll(".bt-label")].map((n) => n.textContent)).toEqual(["Heat", "CPU", "Memory", "Disk", "Leftovers"]);
    expect(node.querySelector(".band-acts .needs-link-btn")?.textContent).toBe("See in Needs you");
    // The needs are listed once, in the Needs you panel; the band does not draw them.
    expect(node.querySelector(".bh-need")).toBeNull();
    expect(node.querySelector(".bh-todo")).toBeNull();
  });

  it("opens the panel filtered to the box from the link", () => {
    setAttention(overview([item("b1", { source: "box", kind: "heat" })]));
    const node = summaryNode(view(), () => {});
    node.querySelector<HTMLButtonElement>(".needs-link-btn")!.click();
    expect(getFilter()).toBe("box");
  });

  it("shows no button before the panel's read or when it lists nothing for the box", () => {
    expect(summaryNode(view(), () => {}).querySelector(".needs-link-btn")).toBeNull();
    setAttention(overview([]));
    const node = summaryNode(view(), () => {});
    expect(node.querySelector(".needs-link-btn")).toBeNull();
    expect(node.querySelector(".bh-todo")).toBeNull();
    expect(node.querySelectorAll(".bt")).toHaveLength(5);
  });

  it("draws a missing reading as one grey line plus the setup command", () => {
    const v = view({ state: "missing", tone: "grey", read_at: null, age_s: null, setup: "systemctl --user enable --now x.timer" });
    const node = summaryNode(v, () => {});
    expect(node.textContent).toContain("No reading from the box yet.");
    expect(node.querySelector("code")?.textContent).toBe("systemctl --user enable --now x.timer");
    expect(node.classList.contains("is-stale")).toBe(true);
  });

  it("dims a stale reading", () => {
    const node = summaryNode(view({ state: "stale", tone: "amber", age_s: 2520, needs: [need(1)] }), () => {});
    expect(node.classList.contains("is-stale")).toBe(true);
  });
});

describe("the band's state", () => {
  const worst = (id: string, tone: "amber" | "red") => {
    const v = view({ tone, needs: [{ ...need(1, tone), area: id }] });
    v.areas.find((area) => area.id === id)!.tone = tone;
    return v;
  };

  it("names the trouble in words, in the server's tone", () => {
    expect(worstOf(view())).toMatchObject({ text: "The box is fine", tone: "ok", title: "Read 3 m ago" });
    expect(worstOf(worst("storage", "red"))).toMatchObject({ text: "The disk is almost full", short: "Disk almost full", tone: "err" });
    expect(worstOf(worst("cpu", "amber"))).toMatchObject({ text: "The box is busy", tone: "warn" });
    expect(worstOf(worst("heat", "amber"))).toMatchObject({ text: "The box runs hot", tone: "warn" });
    expect(worstOf(worst("memory", "red"))).toMatchObject({ text: "Memory is tight", tone: "err" });
    expect(worstOf(view({ state: "missing", tone: "grey", age_s: null }))).toEqual({ text: "No reading yet", tone: "idle" });
    expect(worstOf(view({ state: "stale", tone: "amber", age_s: 7200 }))).toMatchObject({ text: "Read 2 h ago", tone: "warn" });
  });

  it("names the area with a problem to solve before one that is only as amber", () => {
    const v = view({ tone: "amber", needs: [{ ...need(1), area: "storage" }] });
    v.areas[1].tone = "amber";
    v.areas[3].tone = "amber";
    expect(worstOf(v).text).toBe("The disk is almost full");
  });

  it("counts the needs when no area carries the tone, and explains why nothing is counted", () => {
    const v = view({ tone: "amber", needs: [need(1), need(2)] });
    // Before the panel's read: the monitor's own count.
    expect(worstOf(v).text).toBe("2 need you");
    // One box item open, one held by a working chat: the panel counts one.
    setAttention(
      overview([
        item("b1", { source: "box", kind: "heat" }),
        item("b2", { source: "box", kind: "units", working: { session_id: "s", title: "t", path: "/s/s" } }),
      ]),
    );
    expect(worstOf(v).text).toBe("1 needs you");
    // A long answer cut rows to fit: the server's full count wins over the rows left.
    setAttention(
      overview([item("b1", { source: "box", kind: "heat" })], {
        more: 3,
        counts: { urgent: 0, review: 4, by_source: { box: { urgent: 0, review: 4 } } },
      }),
    );
    expect(worstOf(v).text).toBe("4 need you");
    // Nothing counts: still amber, never "fine", and the title says why.
    setAttention(overview([]));
    expect(worstOf(v)).toMatchObject({ text: "Nothing needs you", tone: "warn" });
    expect(worstOf(v).title).toMatch(/dismissed or a chat is working/);
  });

  it("is written beside the band's name and follows the poll", async () => {
    const { context } = stubContext({
      "/v1/ae/box-health": [ok(worst("storage", "red")), ok(view())],
    });
    const root = bandCard("box", "Box health", document.createElementNS("http://www.w3.org/2000/svg", "svg"), [boxHealthSection()]);
    document.body.appendChild(root);
    activateBoxHealth(context, root);
    expect(root.querySelector(".band-st")?.textContent).toBe("Reading...");
    await flush();
    expect(root.querySelector(".band-st .band-long")?.textContent).toBe("The disk is almost full");
    expect(root.querySelector<HTMLElement>(".band")?.dataset.tone).toBe("err");
    window.dispatchEvent(new Event("focus"));
    await flush();
    expect(root.querySelector(".band-st")?.textContent).toBe("The box is fine");
    expect(root.querySelector<HTMLElement>(".band")?.dataset.tone).toBe("ok");
  });
});

describe("the tile", () => {
  it("is OK when green and names the worst need otherwise", () => {
    expect(tileOf(view(), null)).toMatchObject({ id: "boxhealth", value: "OK", health: "ok", summary: "Box OK" });
    const bad = tileOf(view({ tone: "red", needs: [need(1, "red"), need(2)] }), null);
    expect(bad).toMatchObject({ value: "Need 1", health: "problem", note: "2 need you" });
    expect(tileOf(view({ state: "missing", tone: "grey" }), null).health).toBe("idle");
    expect(tileOf(null, new Error("x")).health).toBe("attention");
  });

  it("is amber and names the scan when the cleanup count stopped early", () => {
    const capped = {
      key: "scan:capped",
      area: "bloat",
      tone: "amber" as const,
      text: "Temp folder count stopped early",
      detail: "The cleanup scan reached its file or time limit.",
      owner: null,
      action: null,
      facts: { metric: 500000 },
    };
    const v = view({ tone: "amber", needs: [capped] });
    v.areas[4].tone = "amber";
    expect(tileOf(v, null)).toMatchObject({
      value: "Temp folder count stopped early",
      summary: "Temp folder count stopped early",
      health: "attention",
    });
    expect(worstOf(v)).toMatchObject({ text: "Leftovers need a look", tone: "warn" });
  });

  it("makes the card a problem, and unfolds it on a phone, when it is red", async () => {
    const { context } = stubContext({
      "/v1/ae/box-health": [ok(view({ tone: "red", needs: [need(1, "red")] }))],
    });
    const root = boxHealthSection();
    document.body.appendChild(root);
    activateBoxHealth(context, root);
    await flush();
    expect(getTile("boxhealth")?.health).toBe("problem");
    expect(cardHealth("box")).toBe("problem");
    expect(openByDefault("box")).toBe(true);
  });
});

describe("the Details dialog", () => {
  it("opens as a labelled modal, closes on Escape and puts focus back on Details", () => {
    const v = view({ needs: [need(1)] });
    const node = summaryNode(v, (opener) => openDetails(v, opener));
    document.body.appendChild(node);
    const details = node.querySelector<HTMLButtonElement>(".bh-details")!;
    expect(details.getAttribute("aria-haspopup")).toBe("dialog");
    details.focus();
    details.click();
    const card = document.querySelector('[role="dialog"]')!;
    expect(card.getAttribute("aria-modal")).toBe("true");
    expect(document.getElementById(card.getAttribute("aria-labelledby")!)?.textContent).toBe(
      "Box health details",
    );
    document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(document.activeElement).toBe(details);
  });

  it("draws every section from the fixture, per user, with no names", () => {
    const text = detailsBody(view({ needs: [need(1)] })).textContent ?? "";
    for (const heading of ["NEEDS YOU", "HEAT", "CPU", "MEMORY", "STORAGE", "CLAUDE TEMP", "/TMP", "WORKTREES", "CONTAINERS", "OTHER", "SYSTEM", "SETTINGS"]) {
      expect(text.toUpperCase()).toContain(heading);
    }
    expect(text).toContain("not readable (aged by the box rule, changed 0.3 d ago)");
    expect(text).toContain("14 live sessions protected");
    expect(text).toContain("4 Remote Control");
    expect(text).toContain("24 worktrees");
  });

  it("draws the load, the CPU's and the GPU's busy percent, and no GPU line on a box without one", () => {
    const names = (v: BoxHealthView) => [...detailsBody(v).querySelectorAll(".bh-spark-name")].map((n) => n.textContent);
    const v = view();
    expect(names(v)).toEqual(["CPU 24 h", "SSD 24 h", "Load 24 h", "CPU busy 24 h"]);
    expect(detailsBody(v).textContent).not.toContain("CPU and GPU");
    v.details.heat!.gpu_busy_pct = 21.3;
    Object.assign(v.history, { cpu_busy_pct: [10, 99], gpu_busy_pct: [5, 81] });
    expect(names(v)).toEqual(["CPU 24 h", "SSD 24 h", "Load 24 h", "CPU busy 24 h", "GPU busy 24 h"]);
    expect(detailsBody(v).textContent).toContain("CPU and GPU");
    const text = detailsBody(v).textContent;
    expect(text).toContain("GPU busy 21%");
    expect(text).toContain("highest 81");
  });

  it("draws a sparkline that breaks at a gap and says its highest", () => {
    const svg = sparkline([60, null, 70, 72], "CPU temperature over 24 hours");
    expect(svg.getAttribute("role")).toBe("img");
    expect(svg.getAttribute("aria-label")).toBe("CPU temperature over 24 hours, highest 72");
    expect(svg.querySelectorAll("polyline")).toHaveLength(1);
    expect(svg.querySelectorAll("circle")).toHaveLength(1);
  });
});

describe("hints", () => {
  it("gives every [data-hint] control in the section and the dialog a short, plain hint", () => {
    const v = view({ needs: [need(1)] });
    const section = summaryNode(v, () => {});
    const body = detailsBody(v);
    const found = [...section.querySelectorAll("[data-hint]"), ...body.querySelectorAll("[data-hint]")];
    expect(found.length).toBeGreaterThanOrEqual(6);
    for (const control of found) {
      const text = control.getAttribute("data-hint") ?? "";
      expect(text.length).toBeGreaterThan(0);
      expect(text.length).toBeLessThanOrEqual(HINT_MAX);
      expect(text).not.toContain("—");
      expect(text).not.toContain("--");
    }
    for (const text of Object.values(BOX_HEALTH_HINTS)) {
      expect(text.length).toBeLessThanOrEqual(HINT_MAX);
    }
  });
});

describe("who sees what", () => {
  it("shows a box admin who is not an OmniGent admin one card and one tile, and asks for nothing else", async () => {
    const { context, paths } = stubContext({
      "/v1/ae/access": [ok({ admin: false, box_admin: true })],
      "/v1/ae/box-health": [ok(view())],
      // The Needs you panel carries the card's Clean up now; the server answers a box admin the box's items only.
      "/v1/ae/attention": [ok(overview([item("b1", { source: "box", kind: "heat" })], { sources: ["box"], can_chat: false }))],
    });
    await activateFabric(context);
    await flush();
    expect(document.querySelectorAll("[data-card]")).toHaveLength(1);
    expect(document.querySelector("[data-card]")?.getAttribute("data-card")).toBe("box");
    // No tabs and no rail: the table, and the Box health card beside it.
    expect(document.querySelector('[role="tablist"]')?.hasAttribute("hidden")).toBe(true);
    expect(document.querySelector(".rail-block")).toBeNull();
    expect(new Set(paths())).toEqual(new Set(["/v1/ae/access", "/v1/ae/box-health", "/v1/ae/attention"]));
    expect(document.querySelector("#needs-you")).not.toBeNull();
    expect(document.querySelector(".admin-grip")).toBeNull();
    expect(document.querySelector(".admin-board")?.hasAttribute("data-single")).toBe(true);
    expect(document.querySelector(".admin-reset")).toBeNull();
    expect(document.querySelector(".host-list")).toBeNull();
  });

  it("shows a plain user one line, after asking twice who they are", async () => {
    vi.useFakeTimers();
    const none = { admin: false, box_admin: false };
    const { context, paths } = stubContext({ "/v1/ae/access": [ok(none), ok(none)] });
    const done = activateFabric(context);
    await vi.advanceTimersByTimeAsync(ACCESS_RETRY_MS + 10);
    await done;
    expect(document.body.textContent).toContain(
      "The Admin Center is for admins. Ask an admin if you need access.",
    );
    expect(document.querySelectorAll("[data-card]")).toHaveLength(0);
    expect(paths()).toEqual(["/v1/ae/access", "/v1/ae/access"]);
  });

  it("believes a second answer when the first said no (a probe that failed for a moment)", async () => {
    vi.useFakeTimers();
    const { context, paths } = stubContext({
      "/v1/ae/access": [ok({ admin: false, box_admin: false }), ok({ admin: true, box_admin: true })],
      "/v1/ae/box-health": [ok(view())],
    });
    const done = activateFabric(context);
    await vi.advanceTimersByTimeAsync(ACCESS_RETRY_MS + 10);
    await done;
    await vi.advanceTimersByTimeAsync(10);
    expect(document.body.textContent).not.toContain("The Admin Center is for admins");
    expect(document.querySelectorAll("[data-card]").length).toBeGreaterThan(5);
    expect(paths().filter((p) => p === "/v1/ae/access")).toHaveLength(2);
  });

  it("asks again after a box-admin answer, so an admin whose first probe failed gets the whole page", async () => {
    vi.useFakeTimers();
    const { context, paths } = stubContext({
      "/v1/ae/access": [
        ok({ admin: false, box_admin: true }),
        ok({ admin: true, box_admin: true }),
      ],
      "/v1/ae/box-health": [ok(view())],
    });
    const done = activateFabric(context);
    await vi.advanceTimersByTimeAsync(ACCESS_RETRY_MS + 10);
    await done;
    await vi.advanceTimersByTimeAsync(10);
    expect(document.querySelectorAll("[data-card]").length).toBeGreaterThan(5);
    expect(paths().filter((p) => p === "/v1/ae/access")).toHaveLength(2);
  });

  it("keeps the box-only page when the second ask fails after a box-admin answer", async () => {
    vi.useFakeTimers();
    const { context } = stubContext({
      "/v1/ae/access": [ok({ admin: false, box_admin: true }), { ok: false, status: 500, body: {} }],
      "/v1/ae/box-health": [ok(view())],
    });
    const done = activateFabric(context);
    await vi.advanceTimersByTimeAsync(ACCESS_RETRY_MS + 10);
    await done;
    await vi.advanceTimersByTimeAsync(10);
    expect(document.querySelectorAll("[data-card]")).toHaveLength(1);
  });

  it("asks again after an error and uses the answer", async () => {
    vi.useFakeTimers();
    const { context } = stubContext({
      "/v1/ae/access": [
        { ok: false, status: 500, body: {} },
        ok({ admin: false, box_admin: true }),
      ],
      "/v1/ae/box-health": [ok(view())],
    });
    const done = activateFabric(context);
    await vi.advanceTimersByTimeAsync(ACCESS_RETRY_MS + 10);
    await done;
    await vi.advanceTimersByTimeAsync(10);
    expect(document.querySelectorAll("[data-card]")).toHaveLength(1);
  });

  it("draws the whole page for an admin, with the monitor first in the Box health card", async () => {
    const { context } = stubContext({
      "/v1/ae/access": [ok({ admin: true, box_admin: true })],
      "/v1/ae/box-health": [ok(view())],
    });
    await activateFabric(context);
    await flush();
    expect(document.querySelectorAll("[data-card]").length).toBeGreaterThan(5);
    const body = document.querySelector('[data-card="box"] .admin-card-body')!;
    expect(body.firstElementChild?.className).toContain("admin-boxhealth");
    // 2026-12-11: the area-tab Overview is the summary board (its health blocks left with the old Overview).
    expect(document.querySelector("#as-panel-overview .ob")).not.toBeNull();
  });

  it("draws the page as before when /v1/ae/access cannot be read, even on a second try", async () => {
    vi.useFakeTimers();
    const { context, paths } = stubContext({});
    const done = activateFabric(context);
    await vi.advanceTimersByTimeAsync(ACCESS_RETRY_MS + 10);
    await done;
    await vi.advanceTimersByTimeAsync(10);
    expect(document.querySelectorAll("[data-card]").length).toBeGreaterThan(5);
    expect(paths()).toContain("/v1/ae/fabric");
    expect(paths()).toContain("/v1/ae/box-health");
  });
});

describe("the dialog and the poll", () => {
  async function openFromPage(second: Partial<BoxHealthView> = {}) {
    vi.useFakeTimers();
    const { context } = stubContext({
      "/v1/ae/box-health": [ok(view({ age_s: 180 })), ok(view({ age_s: 3600, ...second }))],
    });
    const root = boxHealthSection();
    document.body.appendChild(root);
    activateBoxHealth(context, root);
    await vi.advanceTimersByTimeAsync(0);
    const details = root.querySelector<HTMLButtonElement>(".bh-details")!;
    details.focus();
    details.click();
    return { root, details, advance: (ms: number) => vi.advanceTimersByTimeAsync(ms) };
  }

  it("keeps the Details button through a poll, so closing returns focus to it", async () => {
    const { root, details, advance } = await openFromPage();
    expect(document.querySelector('[role="dialog"]')).not.toBeNull();
    await advance(60_000);
    expect(root.querySelector(".bh-details")).toBe(details);
    expect(details.isConnected).toBe(true);
    document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(document.activeElement).toBe(details);
  });

  it("does not close an open hint on the summary when the poll redraws", async () => {
    const { root, advance } = await openFromPage();
    document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    const hintButton = root.querySelector<HTMLButtonElement>(".band-acts .ae-hint-btn")!;
    hintButton.click();
    expect(hasOpenHint()).toBe(true);
    await advance(60_000);
    expect(root.querySelector(".band-acts .ae-hint-btn")).toBe(hintButton);
    expect(hasOpenHint()).toBe(true);
    expect(hintButton.getAttribute("aria-expanded")).toBe("true");
  });

  it("updates the tiles in place", () => {
    const first = summaryNode(view(), () => {});
    const heat = first.querySelector(".bt");
    updateSummary(first, view({ state: "stale", tone: "amber", age_s: 2520, needs: [need(1)] }));
    expect(first.querySelector(".bt")).toBe(heat);
    expect(first.classList.contains("is-stale")).toBe(true);
    expect(first.querySelectorAll(".needs-link")).toHaveLength(0);
  });

  it("lets an open hint inside the dialog take Escape first, then the dialog closes", () => {
    const v = view();
    const opener = document.createElement("button");
    document.body.appendChild(opener);
    opener.focus();
    openDetails(v, opener);
    const tipButton = document.querySelector<HTMLButtonElement>(".ae-dialog .ae-hint-btn")!;
    tipButton.focus();
    expect(hasOpenHint()).toBe(true);
    tipButton.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(hasOpenHint()).toBe(false);
    expect(document.querySelector('[role="dialog"]')).not.toBeNull();
    tipButton.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it("closes an open hint, and its listeners, when the dialog closes another way", () => {
    const v = view();
    const opener = document.createElement("button");
    document.body.appendChild(opener);
    openDetails(v, opener);
    document.querySelector<HTMLButtonElement>(".ae-dialog .ae-hint-btn")!.click();
    expect(hasOpenHint()).toBe(true);
    document.querySelector<HTMLButtonElement>(".ae-dialog-close")!.click();
    expect(hasOpenHint()).toBe(false);
  });
});

// ── cleanup (2026-10-28, Box health PR 2) ───────────────────────────────────

const offer = (extra: Partial<BoxActionOffer> = {}): BoxActionOffer => ({
  id: "claude_scratch",
  owner: "UserA",
  label: "Remove 268 folders",
  count: 268,
  files: 12000,
  bytes: 3 * GIB,
  confirm: "Remove 268 stale Claude temp folders for UserA, about 3.0 GB. Live sessions are skipped.",
  can_run: true,
  why_not: null,
  hint: "Removes Claude temp folders nothing has touched for the stale age.",
  ...extra,
});

const FOUR: BoxActionOffer[] = [
  offer(),
  offer({ id: "tmp_litter", label: "Remove 7,000 leftovers", count: 7000, confirm: "Remove 7,000 old entries at the top of /tmp for UserA." }),
  offer({ id: "review_checkouts", label: "Remove 5 checkouts", count: 5, confirm: "Remove 5 review checkouts for UserA." }),
  offer({ id: "docker_prune", owner: "all", label: "Free 4.2 GB", count: 1, confirm: "Remove unused Docker images and build cache. Containers keep running." }),
];

const cleanup = (state: BoxCleanupState["state"], extra: Partial<BoxCleanupState> = {}): BoxCleanupState => ({
  state,
  action: "claude_scratch",
  owner: "UserA",
  label: "Claude temp folders",
  by: "UserA",
  requested_at: "2026-10-28T18:00:00Z",
  taken_at: null,
  finished_at: null,
  result: null,
  message: `Message for ${state}.`,
  can_cancel: state === "queued",
  can_retry: ["failed", "expired", "lost"].includes(state),
  ...extra,
});

const withActions = (extra: Partial<BoxHealthView> = {}) =>
  view({ actions: FOUR, details: { ...view().details, cleanup: { enabled: true, auto_aged: [] } }, ...extra });

const click = (node: Element | null | undefined) => (node as HTMLElement).click();
const buttonsIn = (root: ParentNode, text: string) =>
  [...root.querySelectorAll<HTMLButtonElement>("button")].filter((b) => b.textContent === text);

describe("cleanup offers", () => {
  it("shows the server's confirm text verbatim for each of the four actions", () => {
    for (const o of FOUR) {
      document.body.replaceChildren();
      openDetails(withActions(), null);
      click(buttonsIn(document, o.label)[0]);
      expect(document.querySelector(".bh-confirm-text")?.textContent).toBe(o.confirm);
      expect(buttonsIn(document.querySelector(".bh-confirm")!, o.label)).toHaveLength(1);
      expect(buttonsIn(document, "Cancel")).toHaveLength(1);
      click(document.querySelector(".ae-dialog-close"));
    }
  });

  it("draws no offer buttons for an older server or an empty list", () => {
    for (const v of [view(), view({ actions: [] })]) {
      const body = detailsBody(v);
      expect(body.querySelector(".bh-offer")).toBeNull();
      expect(body.textContent).toContain("Nothing to clean up right now.");
    }
  });

  it("disables a button that cannot run, with the reason as its title", () => {
    const blocked = offer({ can_run: false, why_not: "A request is already queued." });
    const body = detailsBody(withActions({ actions: [blocked] }));
    const button = body.querySelector<HTMLButtonElement>(".bh-offer-btn")!;
    expect(button.disabled).toBe(true);
    expect(button.title).toBe("A request is already queued.");
  });

  it("shows why a locked offer is locked, in the list and in the confirm step", () => {
    const blocked = offer({ can_run: false, why_not: "Another cleanup is queued or running." });
    const body = detailsBody(withActions({ actions: [blocked] }));
    const button = body.querySelector<HTMLButtonElement>(".bh-offer-btn")!;
    const why = body.querySelector<HTMLElement>(".bh-offer .bh-why")!;
    expect(why.textContent).toBe("Another cleanup is queued or running.");
    expect(button.getAttribute("aria-describedby")).toBe(why.id);
    openDetails(withActions({ actions: [blocked] }), null, blocked);
    const confirmWhy = document.querySelector<HTMLElement>(".bh-confirm .bh-why")!;
    const primary = document.querySelector<HTMLButtonElement>(".bh-confirm .btn-primary")!;
    expect(confirmWhy.textContent).toBe("Another cleanup is queued or running.");
    expect(primary.getAttribute("aria-describedby")).toBe(confirmWhy.id);
  });

  it("falls back to a plain reason when a locked offer gives none", () => {
    const body = detailsBody(withActions({ actions: [offer({ can_run: false, why_not: null })] }));
    expect(body.querySelector(".bh-why")!.textContent).toBe("The box cannot run this one now.");
  });

  it("shows no reason line for an offer that can run", () => {
    const body = detailsBody(withActions({ actions: [offer()] }));
    expect(body.querySelector(".bh-why")).toBeNull();
    expect(body.querySelector(".bh-offer-btn")!.hasAttribute("aria-describedby")).toBe(false);
    openDetails(withActions({ actions: [offer()] }), null, offer());
    expect(document.querySelector(".bh-confirm .bh-why")).toBeNull();
  });

  it("opens the confirm step with a disabled primary button when it cannot run", () => {
    const blocked = offer({ can_run: false, why_not: "The box is busy." });
    openDetails(withActions({ actions: [blocked] }), null, blocked);
    const primary = document.querySelector<HTMLButtonElement>(".bh-confirm .btn-primary")!;
    expect(primary.disabled).toBe(true);
    expect(primary.title).toBe("The box is busy.");
  });

  it("switches everything off with one line when the box has cleanup disabled", () => {
    const v = withActions({ details: { ...view().details, cleanup: { enabled: false, auto_aged: [] } } });
    const body = detailsBody(v);
    expect(body.textContent).toContain("Cleanup is switched off on the box");
    expect(body.querySelector(".bh-offer-btn")).toBeNull();
  });

  it("says what aged out on its own, by count and label, and hides the line when empty", () => {
    const aged = detailsBody(
      withActions({ details: { ...view().details, cleanup: { enabled: true, auto_aged: [{ owner: "UserB", count: 12 }] } } }),
    );
    expect(aged.textContent).toContain("Aged automatically in the last hour: 12 folders in UserB's container");
    expect(detailsBody(withActions()).textContent).not.toContain("Aged automatically");
  });

  it("counts old scratch items apart from folders, singular when one, hidden when none", () => {
    const one = detailsBody(
      withActions({ details: { ...view().details, cleanup: { enabled: true, auto_aged: [], auto_items: { count: 1, bytes: 5 * 1024 * 1024 } } } }),
    );
    expect(one.textContent).toContain("1 old scratch item in kept chats");
    const many = detailsBody(
      withActions({ details: { ...view().details, cleanup: { enabled: true, auto_aged: [], auto_items: { count: 3, bytes: 0 } } } }),
    );
    expect(many.textContent).toContain("3 old scratch items in kept chats");
    expect(detailsBody(withActions()).textContent).not.toContain("scratch item");
  });

  it("shows one quiet auto-clean line only when the box posted a sweep record", () => {
    const sweep = { at: "2026-11-28T06:17:00Z", removed: 212, bytes: 134 * 1024 * 1024, skipped: 3, failed: 0, partial: false };
    const shown = detailsBody(
      withActions({ details: { ...view().details, cleanup: { enabled: true, auto_aged: [], last_sweep: sweep } } }),
    );
    expect(shown.textContent).toContain("Auto-clean: last run");
    expect(shown.textContent).toContain("removed 212 items, 134 MB");
    expect(detailsBody(withActions()).textContent).not.toContain("Auto-clean");
  });

  it("shows the date on the auto-clean line only when the record is not from today", () => {
    const now = new Date(2026, 10, 28, 9, 0);
    const time = new Date(2026, 10, 28, 6, 17).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    expect(datedClock(new Date(2026, 10, 28, 6, 17).toISOString(), now)).toBe(time);
    const older = datedClock(new Date(2026, 10, 26, 6, 17).toISOString(), now);
    expect(older).toContain("Nov");
    expect(older).toContain("26");
    expect(older).toContain(time);
    expect(datedClock("not a date", now)).toBe("unknown");
    expect(datedClock(null, now)).toBe("never");
  });

  it("matches a Needs-you line to an offer by action and owner (any owner for Docker)", () => {
    const v = withActions();
    const n = (action: string | null, owner: string | null) => ({ ...need(1), action: action as never, owner });
    expect(offerForNeed(v, n("claude_scratch", "UserA"))?.label).toBe("Remove 268 folders");
    expect(offerForNeed(v, n("claude_scratch", "UserB"))).toBeNull();
    expect(offerForNeed(v, n("docker_prune", null))?.id).toBe("docker_prune");
    expect(offerForNeed(v, n(null, "UserA"))).toBeNull();
  });

  it("opens the same Clean up confirm for a row of the Needs you panel", async () => {
    vi.useFakeTimers();
    const { context } = stubContext({ "/v1/ae/box-health": [ok(withActions())] });
    const root = boxHealthSection();
    document.body.appendChild(root);
    // Before the card has read the box there is nothing to match the row against.
    expect(openCleanup({ id: "claude_scratch", owner: "UserA" }, null)).toBe(false);
    activateBoxHealth(context, root);
    await vi.advanceTimersByTimeAsync(0);
    const opener = document.createElement("button");
    document.body.appendChild(opener);
    expect(openCleanup({ id: "claude_scratch", owner: "UserB" }, opener)).toBe(false);
    expect(openCleanup({ id: "claude_scratch", owner: "UserA", where: "box" }, opener)).toBe(true);
    // In the page, with the one that was pressed, though four are on offer.
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(root.querySelector(".bh-ask-text")?.textContent).toBe(FOUR[0].confirm);
    expect(root.querySelectorAll(".bh-ask .bh-act")).toHaveLength(2);
  });

  it("tells the row that opened it when the question closes, once", async () => {
    vi.useFakeTimers();
    const { context } = stubContext({ "/v1/ae/box-health": [ok(withActions())] });
    const root = boxHealthSection();
    document.body.appendChild(root);
    activateBoxHealth(context, root);
    await vi.advanceTimersByTimeAsync(0);
    const closed = vi.fn();
    expect(openCleanup({ id: "claude_scratch", owner: "UserA", where: "box" }, null, closed)).toBe(true);
    expect(closed).not.toHaveBeenCalled();
    root.querySelector<HTMLButtonElement>(".bh-ask-close")!.click();
    expect(root.querySelector(".bh-ask")).toBeNull();
    expect(closed).toHaveBeenCalledTimes(1);
  });

  it("draws no need, and no button of a need, on the band", () => {
    const v = withActions({ needs: [{ ...need(1), action: "claude_scratch", owner: "UserA" }] });
    expect(summaryNode(v, () => {}).querySelector(".bh-need-act")).toBeNull();
  });
});

describe("the Leftovers tile's Clean up button", () => {
  const docker = (bytes: number) => ({ ...offer({ id: "docker_prune", owner: "all", label: "Prune Docker", bytes }) });

  it("opens the confirm step of the one cleanup that can run, with the newest reading", () => {
    const node = summaryNode(view({ actions: [docker(GIB)] }), () => {});
    document.body.appendChild(node);
    updateSummary(node, view({ actions: [docker(3 * GIB)] }));
    const clean = node.querySelector<HTMLButtonElement>(".bh-clean")!;
    expect(node.querySelector('[data-area="bloat"] .bt-now')?.textContent).toBe("3.0 GB can go");
    clean.focus();
    clean.click();
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(node.querySelector(".bh-ask-text")).not.toBeNull();
    expect(clean.getAttribute("aria-expanded")).toBe("true");
    document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(node.querySelector(".bh-ask")).toBeNull();
    expect(clean.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(clean);
  });

  it("opens Details when several can run", () => {
    const node = summaryNode(view({ actions: [docker(GIB), offer({ id: "tmp_litter", bytes: GIB })] }), () => {});
    document.body.appendChild(node);
    node.querySelector<HTMLButtonElement>(".bh-clean")!.click();
    expect(document.querySelector('[role="dialog"] h3')?.textContent).toBe("Box health details");
    expect(document.querySelector('[role="dialog"] .bh-confirm-text')).toBeNull();
    document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  });

  it("keeps the focus across a poll, and gives it to Details when nothing is left", () => {
    const node = summaryNode(view({ actions: [docker(GIB)] }), () => {});
    document.body.appendChild(node);
    const clean = node.querySelector<HTMLButtonElement>(".bh-clean")!;
    clean.focus();
    updateSummary(node, view({ actions: [docker(2 * GIB)] }));
    expect(document.activeElement).toBe(clean);
    updateSummary(node, view({ actions: [] }));
    expect(clean.hidden).toBe(true);
    expect(document.activeElement).toBe(node.querySelector(".bh-details"));
  });
});

describe("cleanup states", () => {
  const summaryOfState = (c: BoxCleanupState) =>
    summaryNode(withActions({ cleanup: c }), () => {});

  it("queued shows the message and Cancel request; running shows none", () => {
    const queued = summaryOfState(cleanup("queued"));
    expect(queued.querySelector(".bh-cleanup-msg")?.textContent).toBe("Message for queued.");
    expect(buttonsIn(queued, "Cancel request")).toHaveLength(1);
    const running = summaryOfState(cleanup("running"));
    expect(running.querySelector(".bh-cleanup-msg")?.textContent).toBe("Message for running.");
    expect(running.querySelector(".bh-cleanup button")).toBeNull();
    expect(summaryOfState(cleanup("untaken")).querySelector(".bh-c-untaken")).not.toBeNull();
  });

  it("puts the queued request in the Needs you panel as its last row, clock first, Cancel last", () => {
    const node = summaryNode(
      withActions({ needs: [{ ...need(1), action: "claude_scratch", owner: "UserA" }], cleanup: cleanup("queued") }),
      () => {},
    );
    const panel = node.querySelector(".bh-todo")!;
    expect(panel.querySelector(".bh-todo-h")?.textContent).toBe("Cleanup request");
    const row = panel.lastElementChild!;
    expect(row.classList.contains("bh-c-queued")).toBe(true);
    expect(row.firstElementChild?.getAttribute("aria-hidden")).toBe("true");
    expect(row.firstElementChild?.tagName.toLowerCase()).toBe("svg");
    const cancel = row.lastElementChild as HTMLElement;
    expect(cancel.textContent).toBe("Cancel request");
    expect(cancel.getAttribute("data-hint")).toBe(BOX_HEALTH_HINTS.cancelRequest);
  });

  it("shows the request alone in the panel when no need is left", () => {
    const node = summaryNode(withActions({ cleanup: cleanup("queued") }), () => {});
    expect(node.querySelector(".bh-todo .bh-needs")).toBeNull();
    expect(node.querySelector(".bh-todo .bh-c-queued")).not.toBeNull();
  });

  it("done is green and lists what was skipped in plain words in the dialog", () => {
    const done = cleanup("done", {
      result: { removed: 200, bytes_freed: GIB, skipped: { live_session: 3, not_old: 0, changed_recently: 2 }, errors: [], partial: false },
    });
    const body = detailsBody(withActions({ cleanup: done }));
    expect(body.querySelector(".bh-c-done")).not.toBeNull();
    const items = [...body.querySelectorAll(".bh-skipped li")].map((li) => li.textContent);
    expect(items).toEqual(["live session: 3", "changed recently: 2"]);
    expect(summaryOfState(done).querySelector(".bh-skipped")).toBeNull();
  });

  it("failed, expired and lost offer Try again, which opens the confirm for the matching offer", () => {
    for (const state of ["failed", "expired", "lost"] as const) {
      document.body.replaceChildren();
      const node = summaryOfState(cleanup(state));
      document.body.appendChild(node);
      click(buttonsIn(node, "Try again")[0]);
      expect(document.querySelector(".bh-confirm-text")?.textContent).toBe(FOUR[0].confirm);
      click(document.querySelector(".ae-dialog-close"));
    }
    const none = summaryNode(view({ actions: [], cleanup: cleanup("failed") }), () => {});
    expect(buttonsIn(none, "Try again")).toHaveLength(0);
  });

  it("gives every cleanup button a short, plain hint and a title", () => {
    const nodes = [
      detailsBody(withActions({ cleanup: cleanup("queued") })),
      summaryNode(
        withActions({
          needs: [{ ...need(1), action: "claude_scratch", owner: "UserA" }],
          cleanup: cleanup("failed"),
        }),
        () => {},
      ),
    ];
    openDetails(withActions(), null, FOUR[0]);
    nodes.push(document.querySelector(".bh-confirm")! as HTMLElement);
    let seen = 0;
    for (const node of nodes) {
      for (const b of node.querySelectorAll<HTMLButtonElement>(".bh-act")) {
        seen++;
        const text = b.getAttribute("data-hint") ?? "";
        expect(text.length).toBeGreaterThan(0);
        expect(text.length).toBeLessThanOrEqual(HINT_MAX);
        expect(text).not.toContain("—");
        expect(text).not.toContain("--");
        expect(b.title.length).toBeGreaterThan(0);
      }
    }
    expect(seen).toBeGreaterThanOrEqual(7);
  });

  it("carries the classes the phone rules style (44 px buttons, wrapping confirm text)", () => {
    openDetails(withActions({ cleanup: cleanup("failed") }), null, FOUR[0]);
    expect(document.querySelectorAll(".bh-confirm .bh-act")).toHaveLength(2);
    expect(document.querySelector(".bh-confirm-text")).not.toBeNull();
    expect(document.querySelector(".bh-confirm-actions")).not.toBeNull();
    expect(detailsBody(withActions()).querySelectorAll(".bh-offer-btn.bh-act")).toHaveLength(4);
  });
});

describe("cleanup requests", () => {
  const POST = "/v1/ae/box-health/cleanup";

  async function openOnPage(replies: Record<string, Reply[]>) {
    const stub = stubContext(replies);
    const root = boxHealthSection();
    document.body.appendChild(root);
    activateBoxHealth(stub.context, root);
    await flush();
    click(root.querySelector(".bh-details"));
    return { ...stub, root };
  }

  it("sends exactly {action, owner, count}, then reads the box again and closes the confirm", async () => {
    const queued = withActions({ actions: [], cleanup: cleanup("queued") });
    const { request } = await openOnPage({
      "/v1/ae/box-health": [ok(withActions()), ok(queued)],
      [POST]: [ok({ state: "queued" })],
    });
    click(buttonsIn(document, "Remove 268 folders")[0]);
    click(document.querySelector(".bh-confirm .btn-primary"));
    await flush();
    const post = request.mock.calls.find((c) => c[0].method === "POST")![0] as unknown as { body: unknown };
    expect(post.body).toEqual({ action: "claude_scratch", owner: "UserA", count: 268 });
    expect(Object.keys(post.body as object).sort()).toEqual(["action", "count", "owner"]);
    expect(document.querySelector(".bh-confirm")).toBeNull();
    expect(document.querySelector(".ae-dialog .bh-c-queued")?.textContent).toContain("Message for queued.");
  });

  it("shows the server's words on a 409 box_health_changed, refreshes and closes the confirm", async () => {
    const { paths } = await openOnPage({
      "/v1/ae/box-health": [ok(withActions()), ok(withActions({ actions: [offer({ count: 270, label: "Remove 270 folders" })] }))],
      [POST]: [{ ok: false, status: 409, body: { error: { code: "box_health_changed", message: "The numbers changed. Look again." } } }],
    });
    click(buttonsIn(document, "Remove 268 folders")[0]);
    click(document.querySelector(".bh-confirm .btn-primary"));
    await flush();
    expect(document.querySelector(".bh-confirm")).toBeNull();
    expect(document.querySelector(".ae-dialog .notice-error")?.textContent).toBe("The numbers changed. Look again.");
    expect(buttonsIn(document, "Remove 270 folders")).toHaveLength(1);
    expect(paths().filter((p) => p === "/v1/ae/box-health")).toHaveLength(2);
  });

  describe("asked in the page", () => {
    const one = (extra: Partial<BoxActionOffer> = {}) => withActions({ actions: [offer(extra)] });
    const running = () => withActions({ actions: [], cleanup: cleanup("queued") });

    async function ask(replies: Record<string, Reply[]>) {
      const stub = stubContext(replies);
      const root = boxHealthSection();
      document.body.appendChild(root);
      activateBoxHealth(stub.context, root);
      await flush();
      const clean = root.querySelector<HTMLButtonElement>(".bh-clean")!;
      clean.focus();
      clean.click();
      return { ...stub, root, clean, strip: () => root.querySelector<HTMLElement>(".bh-ask") };
    }
    const run = (root: ParentNode) => root.querySelector<HTMLButtonElement>(".bh-ask .btn-primary")!;

    it("sends the same body once for two presses, then closes and says what the box says", async () => {
      const { request, root, strip } = await ask({ "/v1/ae/box-health": [ok(one()), ok(running())], [POST]: [ok({ state: "queued" })] });
      const button = run(root);
      button.click();
      button.click();
      run(root).click();
      await flush();
      const posts = request.mock.calls.filter((c) => c[0].method === "POST") as unknown as [{ body: unknown }][];
      expect(posts.map((c) => c[0].body)).toEqual([{ action: "claude_scratch", owner: "UserA", count: 268 }]);
      expect(strip()).toBeNull();
      expect(root.querySelector(".bh-c-queued")?.textContent).toContain("Message for queued.");
      // The Clean up button left with its offer: the neighbour has the focus, not the page.
      expect(document.activeElement).toBe(root.querySelector(".bh-details"));
    });

    it("keeps the question on box_health_busy and says why, once", async () => {
      const { root, strip } = await ask({
        "/v1/ae/box-health": [ok(one()), ok(one())],
        [POST]: [{ ok: false, status: 409, body: { error: { code: "box_health_busy", message: "Another cleanup is running." } } }],
      });
      run(root).click();
      await flush();
      expect(strip()!.querySelector(".notice-error")?.textContent).toBe("Another cleanup is running.");
      expect(root.querySelectorAll(".notice-error")).toHaveLength(1);
      expect(run(root).disabled).toBe(false);
    });

    it("shows the server's words on box_health_changed, without a way to send the old numbers", async () => {
      const { root, strip } = await ask({
        "/v1/ae/box-health": [ok(one()), ok(one({ count: 270, confirm: "Remove 270?" }))],
        [POST]: [{ ok: false, status: 409, body: { error: { code: "box_health_changed", message: "The numbers changed. Look again." } } }],
      });
      run(root).click();
      await flush();
      expect(strip()!.textContent).toContain("The numbers changed. Look again.");
      expect(run(root)).toBeNull();
      expect(strip()!.querySelector(".bh-ask-close")?.textContent).toBe("Close");
    });

    it("stays open, with the focus, over a reading that changes nothing", async () => {
      const { root, strip } = await ask({ "/v1/ae/box-health": [ok(one()), ok(one())] });
      const before = strip();
      expect(document.activeElement?.textContent).toBe("Cancel");
      window.dispatchEvent(new Event("focus"));
      updateSummary(root.querySelector<HTMLElement>(".bh")!, one());
      expect(strip()).toBe(before);
      expect(document.activeElement?.textContent).toBe("Cancel");
    });

    it("says so in words when the offer goes away or its numbers move", async () => {
      const { root, strip } = await ask({ "/v1/ae/box-health": [ok(one())] });
      const summary = root.querySelector<HTMLElement>(".bh")!;
      updateSummary(summary, withActions({ actions: [] }));
      expect(strip()!.textContent).toContain("no longer offers this cleanup");
      expect(run(root)).toBeNull();
      expect(document.activeElement?.textContent).toBe("Close");
      (document.activeElement as HTMLElement).click();
      expect(document.activeElement).toBe(root.querySelector(".bh-details"));
      updateSummary(summary, one());
      root.querySelector<HTMLButtonElement>(".bh-clean")!.click();
      updateSummary(summary, one({ count: 300, confirm: "Remove 300?" }));
      expect(strip()!.textContent).toContain("The numbers changed");
      expect(run(root)).toBeNull();
    });

    it("keeps the guard and the request's error when Details opens while it is on its way", async () => {
      let answer!: (reply: Reply) => void;
      const held = new Promise<Reply>((resolve) => (answer = resolve));
      const { request, root, strip } = await ask({
        "/v1/ae/box-health": [ok(one()), ok(one())],
        [POST]: [held as unknown as Reply],
      });
      run(root).click();
      openDetails(one(), null, offer());
      const again = document.querySelector<HTMLButtonElement>(".bh-confirm .btn-primary")!;
      expect(again.disabled).toBe(true);
      again.disabled = false;
      again.click();
      expect(request.mock.calls.filter((c) => c[0].method === "POST")).toHaveLength(1);
      expect(strip()).not.toBeNull();
      answer({ ok: false, status: 409, body: { error: { code: "box_health_busy", message: "Another cleanup is running." } } });
      await flush();
      expect(document.querySelector(".bh-confirm .notice-error")?.textContent).toBe("Another cleanup is running.");
      expect(strip()!.querySelector(".notice-error")?.textContent).toBe("Another cleanup is running.");
      expect(run(root).disabled).toBe(false);
    });

    it("asks again when the numbers move behind a sentence that rounds them the same", async () => {
      for (const moved of [{ bytes: 3 * GIB + 1 }, { count: 269 }, { files: 12001 }]) {
        document.body.replaceChildren();
        deactivateBoxHealth();
        const { root, strip } = await ask({ "/v1/ae/box-health": [ok(one())] });
        updateSummary(root.querySelector<HTMLElement>(".bh")!, one(moved));
        expect(strip()!.textContent).toContain("The numbers changed");
        expect(run(root)).toBeNull();
      }
    });

    it("shows a refused Cancel request while the question is open", async () => {
      const both = () => withActions({ actions: [offer()], cleanup: cleanup("queued") });
      const { root, strip } = await ask({
        "/v1/ae/box-health": [ok(both()), ok(both())],
        [`${POST}/cancel`]: [{ ok: false, status: 409, body: { error: { message: "The box already took it." } } }],
      });
      expect(strip()).not.toBeNull();
      click(buttonsIn(root.querySelector(".bh-request")!, "Cancel request")[0]);
      await flush();
      expect(root.querySelector(".bh-request .notice-error")?.textContent).toBe("The box already took it.");
      expect(strip()!.querySelector(".notice-error")).toBeNull();
    });

    it("shows why a cleanup cannot run, and a run button that does nothing", async () => {
      const { request, root } = await ask({ "/v1/ae/box-health": [ok(withActions({ actions: [offer({ can_run: false, why_not: "Only an admin may run it." })] }))] });
      expect(root.querySelector(".bh-ask")).toBeNull();
      expect(openCleanup({ id: "claude_scratch", owner: "UserA", where: "box" }, null)).toBe(true);
      expect(run(root).disabled).toBe(true);
      expect(root.querySelector(".bh-ask")!.textContent).toContain("Only an admin may run it.");
      run(root).click();
      expect(request.mock.calls.filter((c) => c[0].method === "POST")).toHaveLength(0);
    });
  });

  it("keeps the confirm open on box_health_busy and says why", async () => {
    await openOnPage({
      "/v1/ae/box-health": [ok(withActions()), ok(withActions())],
      [POST]: [{ ok: false, status: 409, body: { error: { code: "box_health_busy", message: "Another cleanup is running." } } }],
    });
    click(buttonsIn(document, "Remove 268 folders")[0]);
    click(document.querySelector(".bh-confirm .btn-primary"));
    await flush();
    expect(document.querySelector(".bh-confirm")).not.toBeNull();
    expect(document.querySelector(".bh-confirm .notice-error")?.textContent).toBe("Another cleanup is running.");
  });

  it("cancels a queued request with an empty body", async () => {
    const { request } = await openOnPage({
      "/v1/ae/box-health": [ok(withActions({ cleanup: cleanup("queued") })), ok(withActions())],
      [`${POST}/cancel`]: [ok({})],
    });
    click(document.querySelector(".ae-dialog-close"));
    click(buttonsIn(document, "Cancel request")[0]);
    await flush();
    const post = request.mock.calls.find((c) => c[0].method === "POST")![0] as unknown as { path: string; body: unknown };
    expect(post.path).toBe(`${POST}/cancel`);
    expect(post.body).toEqual({});
    expect(buttonsIn(document, "Cancel request")).toHaveLength(0);
  });

  it("polls every 10 seconds while a request is queued, and every 60 after", async () => {
    vi.useFakeTimers();
    const { context, paths } = stubContext({
      "/v1/ae/box-health": [
        ok(withActions({ cleanup: cleanup("queued") })),
        ok(withActions({ cleanup: cleanup("running") })),
        ok(withActions({ cleanup: cleanup("done") })),
        ok(withActions({ cleanup: cleanup("done") })),
      ],
    });
    const root = boxHealthSection();
    document.body.appendChild(root);
    activateBoxHealth(context, root);
    await vi.advanceTimersByTimeAsync(0);
    expect(paths()).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(FAST_POLL_MS);
    expect(paths()).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(FAST_POLL_MS);
    expect(paths()).toHaveLength(3);
    await vi.advanceTimersByTimeAsync(FAST_POLL_MS);
    expect(paths()).toHaveLength(3);
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(paths()).toHaveLength(4);
  });
});

describe("a container walk that skipped a folder", () => {
  it("says some folders were unreadable", () => {
    const base = view();
    const users = (base.details.users as BoxUser[]).map((user) =>
      user.kind === "container"
        ? { ...user, claude: [{ where: "container" as const, readable: true, sessions: 4, stale_sessions: 0, had_unreadable: true }] }
        : user,
    );
    const body = detailsBody(view({ details: { ...base.details, users } }));
    expect(body.textContent).toContain("some folders unreadable");
  });
});

describe("round 1 review of PR 395", () => {
  it("matches a Needs-you line to the offer of its own kind: a container line never opens a box one", () => {
    const v = withActions({
      actions: [offer({ owner: "UserB", where: "container", label: "Remove 12 folders", count: 12 })],
    });
    const line = (key: string) => ({ ...need(1), key, action: "claude_scratch" as const, owner: "UserB" });
    expect(offerForNeed(v, line("claude:UserB:tmp:box"))).toBeNull();
    expect(offerForNeed(v, line("claude:UserB:container:container"))?.label).toBe("Remove 12 folders");
  });

  it("says the box runs it within 5 minutes on the confirm button, never 'now'", () => {
    expect(BOX_HEALTH_HINTS.confirmRun).toContain("within 5 minutes");
    expect(BOX_HEALTH_HINTS.confirmRun).not.toContain(" now");
    expect(BOX_HEALTH_HINTS.confirmRun.length).toBeLessThanOrEqual(HINT_MAX);
  });

  it("keeps focus inside the dialog when a step change redraws it", () => {
    openDetails(withActions(), null);
    const dialog = document.querySelector<HTMLElement>("[role=dialog]")!;
    document.querySelector<HTMLButtonElement>(".bh-offer-btn")!.click();
    const back = [...document.querySelectorAll<HTMLButtonElement>(".bh-confirm button")].find(
      (b) => b.textContent === "Cancel",
    )!;
    back.focus();
    back.click();
    expect(document.activeElement).not.toBe(document.body);
    expect(dialog.contains(document.activeElement)).toBe(true);
  });
});

describe("the render lane line in Details", () => {
  const renders = {
    avail_b: 20 * GIB,
    avail_min_b: 18 * GIB,
    avail_max_b: 22 * GIB,
    lines: 5,
    span_s: 290,
    gpu_b: 21 * GIB,
    frozen: 0,
    running: 2,
    waiting: 3,
    longest_wait_s: 3 * 3600,
    last_kill_age_s: 2 * 3600,
    kills_24h: 1,
    restart_services: 2,
  };

  it("reads GPU memory, queue, last kill and services to restart in one line", () => {
    expect(rendersText(renders)).toBe(
      "GPU memory 21 GB · queue 2 running, 3 waiting, longest wait 3 h · last kill 2 h ago · 2 services need a restart",
    );
    expect(rendersText({ ...renders, last_kill_age_s: null, restart_services: 0, waiting: 0 })).toBe(
      "GPU memory 21 GB · queue 2 running, 0 waiting · last kill none in 7 d",
    );
    const one = rendersText({ ...renders, restart_services: 1, longest_wait_s: 9000 });
    expect(one).toContain("longest wait 2 h ·"); // rounded down, as in the Needs you line
    expect(one).toContain("1 service needs a restart");
  });

  it("draws the line inside Memory, as text, and nothing when the block is missing", () => {
    const withBlock = detailsBody(view({ details: { ...view().details, renders } }));
    const memory = [...withBlock.querySelectorAll(".bh-sec")].find(
      (s) => s.querySelector(".bh-sec-h")?.textContent?.startsWith("Memory"),
    )!;
    expect(memory.textContent).toContain("GPU memory 21 GB");
    const without = detailsBody(view());
    expect(without.textContent).not.toContain("GPU memory");
    expect(rendersText(undefined)).toBeNull();
  });
});

describe("test user trips (2026-12-23)", () => {
  const one = () => withActions({ actions: [offer({ confirm: "Remove 268 folders? The box runs it within 5 minutes." })] });
  async function ask(replies: Record<string, Reply[]>) {
    const stub = stubContext(replies);
    const root = boxHealthSection();
    document.body.appendChild(root);
    activateBoxHealth(stub.context, root);
    await flush();
    const clean = root.querySelector<HTMLButtonElement>(".bh-clean")!;
    clean.click();
    return { ...stub, root, clean, strip: () => root.querySelector<HTMLElement>(".bh-ask") };
  }
  const closeDialog = () => click(document.querySelector(".ae-dialog-close"));

  it("shows a refusal on the strip opened while Details' request was out", async () => {
    let answer!: (reply: Reply) => void;
    const held = new Promise<Reply>((resolve) => (answer = resolve));
    const { root, clean, strip } = await ask({
      "/v1/ae/box-health": [ok(one()), ok(one())],
      "/v1/ae/box-health/cleanup": [held as unknown as Reply],
    });
    click(strip()!.querySelector(".bh-ask-close"));
    openDetails(one(), null, offer({ confirm: one().actions![0]!.confirm }));
    click(document.querySelector(".bh-confirm .btn-primary"));
    closeDialog();
    clean.click();
    expect(root.querySelector<HTMLButtonElement>(".bh-ask .btn-primary")!.disabled).toBe(true);
    answer({ ok: false, status: 409, body: { error: { code: "box_health_busy", message: "Another cleanup is running." } } });
    await flush();
    expect(strip()!.querySelector(".notice-error")?.textContent).toBe("Another cleanup is running.");
    expect(strip()!.querySelector<HTMLButtonElement>(".btn-primary")!.disabled).toBe(false);
  });

  it("keeps a refusal that came while Details was open over the strip", async () => {
    let answer!: (reply: Reply) => void;
    const held = new Promise<Reply>((resolve) => (answer = resolve));
    const { strip } = await ask({
      "/v1/ae/box-health": [ok(one()), ok(one())],
      "/v1/ae/box-health/cleanup": [held as unknown as Reply],
    });
    click(strip()!.querySelector(".btn-primary"));
    openDetails(one(), null);
    answer({ ok: false, status: 409, body: { error: { code: "box_health_busy", message: "Another cleanup is running." } } });
    await flush();
    closeDialog();
    expect(strip()!.querySelector(".notice-error")?.textContent).toBe("Another cleanup is running.");
  });

  it("drops the page's question when Details closes on another request still out", async () => {
    const both = one();
    both.actions = [...both.actions!, offer({ id: "tmp_litter", owner: "other", label: "Other", confirm: "Remove the other? Gone." })];
    let answer!: (reply: Reply) => void;
    const held = new Promise<Reply>((resolve) => (answer = resolve));
    const { root, strip } = await ask({
      "/v1/ae/box-health": [ok(one()), ok(both)],
      "/v1/ae/box-health/cleanup": [held as unknown as Reply],
    });
    openDetails(both, null, both.actions[both.actions.length - 1]);
    click(document.querySelector(".bh-confirm .btn-primary"));
    closeDialog();
    expect(strip()).toBeNull();
    answer({ ok: false, status: 409, body: { error: { code: "box_health_busy", message: "Another cleanup is running." } } });
    await flush();
    expect(root.textContent).toContain("Another cleanup is running.");
  });

  it("keeps the page's question over Details, and drops it once cancelled in there", async () => {
    const { root, strip } = await ask({ "/v1/ae/box-health": [ok(one())] });
    const before = strip()!.textContent;
    click(root.querySelector(".bh-details"));
    openDetails(one(), null);
    closeDialog();
    expect(strip()!.textContent).toBe(before);
    openDetails(one(), null, one().actions![0]);
    click(buttonsIn(document.querySelector(".bh-confirm")!, "Cancel")[0]);
    closeDialog();
    expect(strip()).toBeNull();
  });

  it("promises no time while the box is known to be gone", async () => {
    setAttention(overview([item("host:offline", { source: "host" })]));
    const { strip } = await ask({ "/v1/ae/box-health": [ok(one())] });
    expect(strip()!.textContent).toContain("The box runs it when it is connected again.");
    expect(strip()!.textContent).not.toContain("5 minutes");
    expect(strip()!.querySelector(".btn-primary")!.getAttribute("title") ?? "").not.toContain("5 minutes");
  });

  it("names no time in the queued line either while the box is gone", async () => {
    setAttention(overview([item("host:offline", { source: "host" })]));
    const queued = { ...one(), cleanup: { state: "queued", message: "Queued by a box admin at 21:05 UTC; the box runs it within 5 minutes" } } as BoxHealthView;
    const { root } = await ask({ "/v1/ae/box-health": [ok(queued)] });
    expect(root.querySelector(".bh-cleanup-msg")!.textContent).toBe("Queued by a box admin at 21:05 UTC; the box runs it when it is connected again");
  });
});
