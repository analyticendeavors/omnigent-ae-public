// The Activity tab as one line of time (2026-12-23): what the store reads and when, the line, the buttons on
// top, the opened row, and the words for every empty, old, failed and unreadable state.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LINE_STALE_MS, githubUrl, mountActivityLine, plainTitle, resetActivityLine } from "../src/activityLine";
import { mountActivity } from "../src/activityPanel";
import { dayBefore, dayIn, getLine, loadActivity, loadLine, resetActivity, thingOf, wantDays } from "../src/activityStore";
import type { AttentionEvent, AttentionOverview, DayAction, DayCount, DayThing } from "../src/api";
import { forgetHistory, histories, resetHistories } from "../src/historyCache";
import { resetAttention, setAttention } from "../src/attentionStore";

vi.mock("@omnigent/extension-sdk", () => ({ defineExtension: vi.fn() }));

const NOW = Date.parse("2026-11-20T18:00:00Z");
const TZ = Intl.DateTimeFormat().resolvedOptions().timeZone;
const ME = "owner@example.com";
const SHOP = "contoso/demo-shop";
const day = (n: number): string => dayIn(NOW - n * 86_400_000, TZ);
const at = (daysAgo: number, minutes: number): string => new Date(NOW - daysAgo * 86_400_000 - minutes * 60_000).toISOString().replace(".000", "");

const q = (sel: string, from: ParentNode = document): HTMLElement | null => from.querySelector<HTMLElement>(sel);
const all = (sel: string, from: ParentNode = document): HTMLElement[] => [...from.querySelectorAll<HTMLElement>(sel)];
const text = (node: Element | null | undefined): string => (node?.textContent ?? "").replace(/\s+/g, " ").trim();
const flush = async (): Promise<void> => {
  for (let i = 0; i < 40; i++) await Promise.resolve();
};

const thing = (n: number, daysAgo: number, minutes: number, more: Partial<DayThing> = {}): DayThing => ({
  id: `git:pr-ready:${SHOP}#${n}`,
  source: "git",
  kind: "pr-ready",
  title: `Merge #${n} Change ${n}`,
  times: 1,
  first_at: at(daysAgo, minutes),
  last_at: at(daysAgo, minutes),
  ...more,
});
const action = (daysAgo: number, minutes: number, more: Partial<DayAction> = {}): DayAction => ({
  id: `git:pr-ready:${SHOP}#1`,
  source: "git",
  what: "snoozed",
  at: at(daysAgo, minutes),
  by: ME,
  mine: true,
  title: "Merge #1 Change 1",
  ...more,
});

interface Server {
  rows: Record<string, DayThing[]>;
  actions: DayAction[];
  history: Record<string, AttentionEvent[]>;
  unknown: boolean;
  tz: string | null;
  /** Paths that fail, by a part of them, with the status. */
  fail: Record<string, number>;
  /** Rows in one answer. */
  page: number;
  asked: string[];
  me: string;
  view: string;
  /** Older steps the history says it left out. */
  older: number;
}
let server: Server;
const openSession = vi.fn(async (_id: string): Promise<void> => undefined);
const openExternal = vi.fn(async (_url: string): Promise<void> => undefined);

function numbers(): DayCount[] {
  return Array.from({ length: 7 }, (_, n) => {
    const rows = server.rows[day(n)] ?? [];
    const things: Record<string, number> = {};
    for (const row of rows) things[row.source] = (things[row.source] ?? 0) + 1;
    const acts = server.actions.filter((a) => dayIn(a.at, TZ) === day(n));
    return { day: day(n), things, left: rows.reduce((s, r) => s + r.times, 0), you: acts.filter((a) => a.mine).length, others: acts.filter((a) => !a.mine).length };
  });
}

function answer(path: string): unknown {
  const url = new URL(path, "https://x.test");
  const frame = { tz: server.tz ?? url.searchParams.get("tz"), unknown: server.unknown ? ["The activity log could not be read"] : [], read_at: "x" };
  const oldest = Number(url.searchParams.get("oldest") ?? 0);
  const paged = <T>(rows: T[]) => {
    const from = oldest ? Math.max(0, rows.length - oldest) : 0;
    const kept = server.unknown ? [] : rows.slice(from, from + server.page);
    return { ...frame, rows: kept, total: rows.length, more: rows.length - from - kept.length, rev: JSON.stringify(rows.slice(0, 1)) + rows.length };
  };
  if (url.pathname.endsWith("/days")) return { ...frame, me: server.me, view: server.view, days: server.unknown ? [] : numbers() };
  if (url.pathname.endsWith("/rows")) return paged(server.rows[url.searchParams.get("day")!] ?? []);
  if (url.pathname.endsWith("/actions")) return paged([...server.actions].sort((a, b) => (a.at < b.at ? 1 : -1)));
  if (url.pathname.endsWith("/history")) return { id: url.searchParams.get("id"), first_seen: null, events: server.history[url.searchParams.get("id")!] ?? [], more: server.older };
  if (url.pathname.endsWith("/done")) return { items: [], events: [], unknown: [], read_at: "x" };
  throw new Error(`unexpected ${path}`);
}

const context = {
  server: {
    request: vi.fn(async ({ path }: { path: string }) => {
      server.asked.push(path.replace("/v1/ae/attention/", ""));
      const bad = Object.entries(server.fail).find(([part]) => path.includes(part));
      return bad ? { ok: false, status: bad[1], body: { error: { code: "x", message: "The server said no" } } } : { ok: true, status: 200, body: answer(path) };
    }),
  },
  navigation: { openSession, openExternal },
} as unknown as ExtensionContext;

let line: ReturnType<typeof mountActivityLine> | null = null;
const openTab = vi.fn();
async function show(): Promise<HTMLElement> {
  const host = document.createElement("div");
  document.body.replaceChildren(host);
  line = mountActivityLine(host, { context, openTab, hasTab: (area) => area !== "cloud" });
  line.shown();
  await flush();
  return host;
}
const again = async (): Promise<void> => {
  await loadLine(context);
  await flush();
};
const titles = (from: ParentNode = document): string[] => all(".al-x b", from).map(text);
const dayOf = (n: number): HTMLElement => q(`[data-day="${day(n)}"]`)!;
const row = (title: string): HTMLButtonElement => all(".al-row").find((node) => text(node).includes(title)) as HTMLButtonElement;
const chip = (filter: string): HTMLButtonElement => q(`[data-filter="${filter}"]`) as HTMLButtonElement;

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, toFake: ["Date", "setInterval", "clearInterval"] });
  server = { rows: {}, actions: [], history: {}, unknown: false, tz: null, fail: {}, page: 100, asked: [], me: ME, view: "box git", older: 0 };
  server.rows[day(0)] = [
    thing(9, 0, 5, { id: "box:units", source: "box", kind: "units", title: "Box health: Failed units", times: 12, first_at: at(0, 200) }),
    thing(7, 0, 10, { id: `git:pr-update:${SHOP}#7`, kind: "pr-update", title: "#7 A <b> -> main is blocked", ids: [`git:pr-failing:${SHOP}#7`, `git:pr-update:${SHOP}#7`] }),
  ];
  server.rows[day(1)] = [thing(1, 1, 5)];
  server.rows[day(3)] = [thing(3, 3, 5), thing(4, 3, 6, { id: "home:alert:x", source: "home", kind: "home-alert", title: "New device" })];
  server.actions = [action(0, 30, { what: "chat-started", chat: "conv_1" }), action(3, 30, { by: "bob@example.com", mine: false })];
});
afterEach(() => {
  line?.stop();
  line = null;
  resetActivity();
  resetActivityLine();
  resetHistories();
  resetAttention();
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("what the line reads", () => {
  it("reads the numbers, what people did, then today and yesterday, one at a time", async () => {
    await show();
    const tz = encodeURIComponent(TZ);
    expect(server.asked).toEqual([`days?tz=${tz}`, `days/actions?tz=${tz}`, `days/rows?day=${day(0)}&tz=${tz}`, `days/rows?day=${day(1)}&tz=${tz}`]);
  });

  it("reads another day when it is opened, and a day again only when its numbers moved", async () => {
    await show();
    server.asked = [];
    q(".al-dt", dayOf(3))!.click();
    await flush();
    expect(server.asked).toHaveLength(1);
    expect(server.asked[0]).toContain(`rows?day=${day(3)}`);
    server.asked = [];
    await again();
    expect(server.asked).toHaveLength(1); // the numbers alone
    server.asked = [];
    server.rows[day(0)]![0]!.times = 13; // the same things, one of them left again
    await again();
    expect(server.asked.map((path) => path.split("&")[0])).toEqual([`days?tz=${encodeURIComponent(TZ)}`, `days/rows?day=${day(0)}`]);
    expect(text(row("Failed units"))).toContain("13 times");
  });

  it("reads a long day in pages until it is whole", async () => {
    server.page = 40;
    server.rows[day(0)] = Array.from({ length: 95 }, (_, n) => thing(n + 1, 0, n + 1));
    await show();
    expect(server.asked.filter((path) => path.includes(`day=${day(0)}`)).map((path) => path.split("oldest=")[1])).toEqual([undefined, "55", "15"]);
    expect(getLine().rows.get(day(0))!.rows).toHaveLength(95);
    expect(text(q(".al-more", dayOf(0)))).toBe("84 more today");
  });

  it("starts a list again when it moved between two parts, so no row is missed", async () => {
    server.page = 40;
    server.rows[day(0)] = Array.from({ length: 95 }, (_, n) => thing(n + 1, 0, n + 1));
    let moved = false;
    const usual = vi.mocked(context.server.request).getMockImplementation()!;
    vi.mocked(context.server.request).mockImplementation((async (asked: { path: string }) => {
      if (!moved && asked.path.includes("oldest=55")) {
        moved = true; // the oldest leaves again: it is on top now, above what was read
        server.rows[day(0)] = [thing(95, 0, 0, { times: 2 }), ...server.rows[day(0)]!.slice(0, 94)];
      }
      return usual(asked as never);
    }) as never);
    try {
      await show();
    } finally {
      vi.mocked(context.server.request).mockImplementation(usual);
    }
    const rows = getLine().rows.get(day(0))!.rows;
    expect(new Set(rows.map((r) => r.id)).size).toBe(95);
    expect(rows).toHaveLength(95);
    expect(rows[0]!.times).toBe(2);
  });

  it("shows every action the numbers count, also two in one second", async () => {
    server.actions = [
      action(0, 30, { what: "assigned", to: "bob@example.com" }),
      action(0, 30, { what: "assigned", to: "carol@example.com" }),
      action(0, 31),
      action(0, 31),
    ];
    await show();
    chip("you").click();
    expect(text(q(".al-dh", dayOf(0)))).toBe("Today you did 4");
    expect(titles(dayOf(0)).sort()).toEqual(["You: assigned #1 Change 1 to bob", "You: assigned #1 Change 1 to carol", "You: snoozed #1 Change 1", "You: snoozed #1 Change 1"]);
  });

  it("reads everything again for another viewer or other sources, though the totals are the same", async () => {
    await show();
    for (const change of [() => (server.view = "box"), () => (server.me = "bob@example.com")]) {
      change();
      server.asked = [];
      server.actions = [action(0, 30, { id: "box:units", source: "box", title: `Now ${server.view} ${server.me}` })];
      server.rows[day(3)] = [thing(3, 3, 5), thing(4, 3, 6, { id: "home:alert:x", source: "home", kind: "home-alert", title: "New device" })];
      server.actions.push(action(3, 30, { by: "bob@example.com", mine: false }));
      await again();
      expect(server.asked.some((path) => path.startsWith("days/actions"))).toBe(true);
      expect(server.asked.filter((path) => path.startsWith("days/rows"))).toHaveLength(2);
      expect(titles(dayOf(0)).at(-1)).toContain(`Now ${server.view} ${server.me}`);
    }
  });

  it("asks once more when something asked during a read", async () => {
    const first = loadLine(context);
    void loadLine(context);
    wantDays(context, [day(0)]);
    await first;
    expect(server.asked.filter((path) => path.startsWith("days?"))).toHaveLength(2);
    expect(getLine().rows.has(day(0))).toBe(true);
  });
});

describe("the line", () => {
  it("shows time, area, title, what it was and how often, with what the viewer did in between", async () => {
    await show();
    expect(titles(dayOf(0))).toEqual(["Failed units", "#7 A <b> -> main", "You: started a chat on #1 Change 1"]);
    const [units, pull, mine] = all(".al-row", dayOf(0));
    expect(text(units)).toMatch(/^\d+:\d\d.*Box: Failed units a service had stopped12 times$/);
    expect(text(q(".al-x .al-mu", pull!))).toBe("demo-shop, was blocked");
    expect(all(".al-x b b", pull!)).toHaveLength(0); // "<b>" is text
    expect(q(".al-pt", units!)!.dataset.who).toBe("thing");
    expect(q(".al-pt", mine!)!.dataset.who).toBe("you");
    expect(q(".al-n", pull!)).toBeNull();
    expect(q(".al-x b", pull!)!.title).toBe("#7 A <b> -> main");
  });

  it("stands open for today and yesterday, and gives each earlier day one line", async () => {
    await show();
    expect(all(".al-dh").map(text)).toEqual([
      "Today 2 left the list, you did 1",
      "Yesterday 1 left the list",
      expect.stringMatching(/^\w+, Nov 18: nothing left the list, and nobody did anything$/),
      expect.stringMatching(/^\w+, Nov 17: 2 left the list, others did 1$/),
      expect.stringContaining("nothing left the list"),
      expect.stringContaining("nothing left the list"),
      expect.stringContaining("nothing left the list"),
    ]);
    expect(all(".al-dt")).toHaveLength(1); // a day with nothing has nothing to open
    q(".al-dt")!.click();
    await flush();
    expect(q(".al-dt")!.getAttribute("aria-expanded")).toBe("true");
    expect(titles(dayOf(3))).toEqual(["#3 Change 3", "New device", "bob snoozed #1 Change 1"]);
    expect(all(".al-pt", dayOf(3)).at(-1)!.dataset.who).toBe("other");
    q(".al-dt")!.click();
    expect(titles(dayOf(3))).toEqual([]);
    expect(document.activeElement).toBe(q(".al-dt"));
  });

  it("ends a long day in a button with the count, and folds it again", async () => {
    server.rows[day(0)] = Array.from({ length: 20 }, (_, n) => thing(n + 1, 0, n + 1));
    server.rows[day(1)] = Array.from({ length: 9 }, (_, n) => thing(n + 1, 1, n + 1));
    await show();
    expect(titles(dayOf(0))).toHaveLength(12);
    expect(titles(dayOf(1))).toHaveLength(7);
    const more = q(".al-more", dayOf(0))!;
    expect(text(more)).toBe("9 more today");
    expect(text(q(".al-more", dayOf(1)))).toBe("All of yesterday");
    more.click();
    expect(titles(dayOf(0))).toHaveLength(21);
    expect(text(more)).toBe("Show fewer");
    more.click();
    expect(titles(dayOf(0))).toHaveLength(12);
    expect(document.activeElement).toBe(more);
  });

  it("closes a long day from its head, back to the rows that stood before", async () => {
    server.rows[day(3)] = Array.from({ length: 20 }, (_, n) => thing(n + 1, 3, n + 1));
    await show();
    q(".al-dt", dayOf(3))!.click();
    await flush();
    const before = titles(dayOf(3));
    expect(q(".al-back", dayOf(3))).toBeNull();
    q(".al-more", dayOf(3))!.click();
    all(".al-row", dayOf(3))[15]!.click();
    await flush();
    q(".al-back", dayOf(3))!.click();
    expect(titles(dayOf(3))).toEqual(before);
    expect(q(".al-op")).toBeNull();
    expect(q(".al-back", dayOf(3))).toBeNull();
    expect(document.activeElement).toBe(q(".al-more", dayOf(3)));
    expect(q(".al-dt", dayOf(3))!.getAttribute("aria-expanded")).toBe("true");
  });

  it("takes only the order in front and the state behind off a title", () => {
    expect(plainTitle("Merge #7 Fix the door", "pr-ready")).toBe("#7 Fix the door");
    expect(plainTitle("Fix #7 It is blocked", "pr-failing")).toBe("#7 It is blocked");
    expect(plainTitle("#7 Door is behind", "pr-update")).toBe("#7 Door");
    expect(plainTitle("Fix the shop's roof", "issue-report")).toBe("Fix the shop's roof");
    expect(plainTitle("Box health: Storage", "mount")).toBe("Storage");
  });

  it("knows one pull request under every kind, and its page on GitHub", () => {
    expect(thingOf(`git:pr-ready:${SHOP}#7`)).toBe(thingOf(`git:pr-update:${SHOP}#7`));
    expect(thingOf(`git-mine:a@example.com:pr-ready:${SHOP}#7`)).not.toBe(thingOf(`git:pr-ready:${SHOP}#7`));
    expect(thingOf(`git:alerts-fix:${SHOP}`)).toBe(`git:alerts-fix:${SHOP}`);
    expect(githubUrl(`git:pr-failing:${SHOP}#7`)).toBe(`https://github.com/${SHOP}/pull/7`);
    expect(githubUrl(`issues:${SHOP}#8`)).toBe(`https://github.com/${SHOP}/issues/8`);
    expect(githubUrl(`git:alerts-fix:${SHOP}`)).toBe(`https://github.com/${SHOP}/security/dependabot`);
    expect(githubUrl("box:units")).toBeNull();
    expect(githubUrl("git:pr-ready:contoso/x/../..#7")).toBeNull();
  });
});

describe("the buttons on top", () => {
  it("names the areas that have something, with the count of the seven days, one on at a time", async () => {
    await show();
    expect(all(".al-chip").map(text)).toEqual(["Everything 7", "Ship 3", "Box 1", "Home 1", "What you did 1"]);
    expect(all('.al-chip[aria-pressed="true"]').map(text)).toEqual(["Everything 7"]);
    chip("ship").click();
    expect(all('.al-chip[aria-pressed="true"]').map(text)).toEqual(["Ship 3"]);
    expect(titles(dayOf(0))).toEqual(["#7 A <b> -> main"]);
    expect(text(q(".al-dh", dayOf(3)))).toMatch(/: 1 left the list$/);
    expect(server.asked.filter((path) => path.includes("rows"))).toHaveLength(2);
  });

  it("shows what the viewer did without reading a day", async () => {
    await show();
    chip("you").click();
    await flush();
    expect(titles()).toEqual(["You: started a chat on #1 Change 1"]);
    expect(text(q(".al-dh", dayOf(1)))).toBe("Yesterday you did nothing");
    expect(server.asked.filter((path) => path.includes("rows"))).toHaveLength(2);
  });

  it("opens the newest day that has some when the open days have none", async () => {
    await show();
    chip("home").click();
    await flush();
    expect(titles()).toEqual(["New device"]);
    expect(text(q(".al-dh", dayOf(0)))).toBe("Today nothing of Home left the list");
  });

  it("keeps the pressed button when its last item goes, and says what is not there", async () => {
    await show();
    chip("home").click();
    await flush();
    server.rows[day(3)] = [thing(3, 3, 5)];
    await again();
    expect(text(chip("home"))).toBe("Home 0");
    expect(text(q(".al-say"))).toBe("Nothing of Home left the list in the last 7 days.");
    chip("all").click();
    expect(chip("home")).toBeNull();
  });
});

describe("the opened row", () => {
  beforeEach(() => {
    server.history = {
      [`git:pr-failing:${SHOP}#7`]: [
        { at: at(0, 90), what: "first-seen", by: null },
        { at: at(0, 60), what: "done", by: null },
      ],
      [`git:pr-update:${SHOP}#7`]: [
        { at: at(0, 70), what: "first-seen", by: null },
        { at: at(0, 40), what: "chat-started", by: ME, chat: "conv_7" },
        { at: at(0, 30), what: "assigned", by: "bob@example.com", to: ME },
        { at: at(0, 10), what: "done", by: null },
      ],
    };
  });
  const steps = () => all(".al-steps dd").map(text);

  it("tells the histories of its kinds as one, oldest first, and opens GitHub and the chat", async () => {
    await show();
    row("#7").click();
    expect(text(q(".al-op"))).toContain("Reading its history...");
    await flush();
    expect(steps()).toEqual(["Listed: a failed check", "Listed: blocked", "Left the list: a failed check", "You started a chat", "bob assigned it to you", "Left the list: blocked"]);
    const buttons = all(".al-op button");
    expect(buttons.map(text)).toEqual(["Open on GitHub", "Open the chat"]);
    buttons[0]!.click();
    buttons[1]!.click();
    expect(openExternal).toHaveBeenCalledWith(`https://github.com/${SHOP}/pull/7`);
    expect(openSession).toHaveBeenCalledWith("conv_7");
  });

  it("offers no chat when the server named none, and the tab where there is no page on GitHub", async () => {
    server.history["box:units"] = [{ at: at(0, 40), what: "chat-started", by: "bob@example.com" }];
    await show();
    row("Failed units").click();
    await flush();
    expect(steps()).toEqual(["bob started a chat"]);
    expect(all(".al-op button").map(text)).toEqual(["Open the Box tab"]);
    q(".al-op button")!.click();
    expect(openTab).toHaveBeenCalledWith("box");
  });

  it("folds listed and left into one line, keeps what people did apart, and opens and closes every step", async () => {
    server.history["box:units"] = [
      ...Array.from({ length: 24 }, (_, n): AttentionEvent => ({ at: at(0, 300 - n * 10), what: n % 2 ? "done" : "back", by: null })),
      { at: at(0, 50), what: "snoozed", by: ME },
      { at: at(0, 40), what: "back", by: null },
    ];
    await show();
    row("Failed units").click();
    await flush();
    const clock = (minutes: number) => new Date(NOW - minutes * 60_000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    expect(steps()).toEqual([`Listed and left 12 times, until ${clock(70)}`, "You snoozed it", "Listed again"]);
    expect(all(".al-steps dt").map(text)[0]).toBe(clock(300).replace(/\s+/g, " "));
    const button = () => all(".al-op button")[0]!;
    expect(text(button())).toBe("Show all 26 steps");
    button().click();
    expect(steps()).toHaveLength(26);
    expect(q(".al-op")!.contains(document.activeElement)).toBe(true);
    expect(text(button())).toBe("Show fewer steps");
    button().click();
    expect(steps()).toHaveLength(3);
  });

  it("shows the newest lines of a long history of what people did", async () => {
    server.history[`git:pr-ready:${SHOP}#1`] = [
      ...Array.from({ length: 12 }, (_, n): AttentionEvent => ({ at: at(4, 300 - n), what: "snoozed", by: ME })),
      { at: at(1, 5), what: "done", by: null },
    ];
    await show();
    q(".al-row", dayOf(1))!.click();
    await flush();
    expect(steps()).toHaveLength(10);
    expect(steps().at(-1)).toBe("Left the list");
    expect(text(q(".al-op button"))).toBe("Show all 13 steps");
  });

  it("is the same history whichever row of the thing opens it", async () => {
    server.actions.push(action(0, 45, { id: "box:units", source: "box", what: "dismissed", title: "Box health: Failed units" }));
    server.history["box:units"] = [
      ...Array.from({ length: 14 }, (_, n): AttentionEvent => ({ at: at(0, 300 - n * 10), what: n % 2 ? "done" : "back", by: null })),
      { at: at(0, 45), what: "dismissed", by: ME },
    ];
    await show();
    row("Box: Failed units").click();
    await flush();
    const first = steps();
    expect(first).toHaveLength(2);
    row("You: dismissed Failed units").click();
    await flush();
    expect(steps()).toEqual(first);
  });

  it("says how many older steps did not fit", async () => {
    server.older = 40;
    server.history["box:units"] = [{ at: at(0, 5), what: "done", by: null }];
    await show();
    row("Failed units").click();
    await flush();
    expect(text(q(".al-op-body"))).toContain("40 older steps are not shown.");
  });

  it("never lets an older answer replace a newer one, also after its row was closed", async () => {
    await show();
    const answers: Array<(events: AttentionEvent[]) => void> = [];
    const usual = vi.mocked(context.server.request).getMockImplementation()!;
    vi.mocked(context.server.request).mockImplementation((async (asked: { path: string }) =>
      asked.path.includes("/history")
        ? new Promise((resolve) => answers.push((events) => resolve({ ok: true, status: 200, body: { id: "box:units", first_seen: null, events } })))
        : usual(asked as never)) as never);
    try {
      row("Failed units").click();
      row("Failed units").click();
      row("Failed units").click();
      await flush();
      expect(answers).toHaveLength(2);
      answers[1]!([{ at: at(0, 9), what: "first-seen", by: null }, { at: at(0, 5), what: "done", by: null }]);
      await flush();
      row("Failed units").click();
      answers[0]!([{ at: at(0, 9), what: "first-seen", by: null }]);
      await flush();
      const held = histories.get("box:units")!.value;
      expect("events" in held && held.events).toHaveLength(2);
      row("Failed units").click();
      expect(steps()).toEqual(["Listed", "Left the list"]);
      // Nor one that was asked for before something was done to the item.
      forgetHistory("box:units");
      vi.advanceTimersByTime(30_000);
      await flush();
      expect(answers).toHaveLength(3);
      forgetHistory("box:units");
      answers[2]!([]);
      await flush();
      expect(histories.has("box:units")).toBe(false);
    } finally {
      vi.mocked(context.server.request).mockImplementation(usual);
    }
  });

  it("reads an open row again when something done in Needs you dropped its history", async () => {
    await show();
    row("Failed units").click();
    await flush();
    expect(text(q(".al-op-body"))).toContain("The log keeps no history of this one any more.");
    server.history["box:units"] = [{ at: at(0, 5), what: "done", by: null }, { at: at(0, 1), what: "snoozed", by: ME }];
    forgetHistory("box:units");
    line!.draw();
    await flush();
    expect(steps()).toEqual(["Left the list", "You snoozed it"]);
  });

  it("names the one of several histories the log let go of", async () => {
    server.fail = { "pr-failing": 404 };
    await show();
    row("#7").click();
    await flush();
    expect(steps()).toHaveLength(4);
    expect(text(q(".al-op-body"))).toContain("The log keeps no history of it as a failed check any more.");
  });

  it("keeps the steps when a new reading fails, says since when, and tries again", async () => {
    server.history["box:units"] = [{ at: at(0, 5), what: "done", by: null }];
    await show();
    row("Failed units").click();
    await flush();
    server.fail = { history: 500 };
    forgetHistory("box:units");
    vi.setSystemTime(NOW + 600_000);
    line!.draw();
    await flush();
    expect(steps()).toEqual(["Left the list"]);
    expect(text(q(".al-op .al-bad"))).toMatch(/^Not refreshed since \d+:\d\d.* \(The server said no\)\.$/);
    server.fail = {};
    server.history["box:units"]!.push({ at: at(0, 1), what: "snoozed", by: ME });
    all(".al-op button").find((node) => text(node) === "Try again")!.click();
    await flush();
    expect(steps()).toEqual(["Left the list", "You snoozed it"]);
    expect(q(".al-op .al-bad")).toBeNull();
  });

  it("is one at a time, and Escape closes it and gives the focus back to its row", async () => {
    await show();
    row("Failed units").click();
    row("#7").click();
    await flush();
    expect(all(".al-op")).toHaveLength(1);
    expect(all('.al-row[aria-expanded="true"]')).toEqual([row("#7")]);
    q(".al-op button")!.focus();
    q(".al-op button")!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(q(".al-op")).toBeNull();
    expect(document.activeElement).toBe(row("#7"));
  });

  it("says inside itself what could not be read or opened", async () => {
    server.fail = { history: 500 };
    openSession.mockRejectedValueOnce(new Error("no such chat"));
    await show();
    row("You: started").click();
    await flush();
    expect(text(q(".al-op .al-bad"))).toBe("The history could not be read (The server said no). This is not an empty history.");
    all(".al-op button").find((node) => text(node) === "Open the chat")!.click(); // the row itself names the chat
    await flush();
    expect(text(q(".al-op-say"))).toBe("The chat could not be opened (no such chat).");
    server.fail = {};
    server.history[`git:pr-ready:${SHOP}#1`] = [{ at: at(0, 30), what: "chat-started", by: ME }];
    all(".al-op button").find((node) => text(node) === "Try again")!.click();
    await flush();
    expect(q(".al-op-body .al-bad")).toBeNull();
    expect(steps()).toEqual(["You started a chat"]);
  });

  it("says so when the log holds no history of it any more", async () => {
    server.fail = { history: 404 };
    await show();
    row("Failed units").click();
    await flush();
    expect(text(q(".al-op-body"))).toContain("The log keeps no history of this one any more.");
  });
});

describe("what is known of an opened thing now", () => {
  const now = () => text(q(".al-now:not([hidden])"));
  const needs = (more: Partial<AttentionOverview> = {}): void =>
    setAttention({ sources: [], can_chat: true, items: [], dismissed: [], counts: {}, unknown: [], read_at: "x", ...more } as unknown as AttentionOverview);
  beforeEach(() => {
    server.history["box:units"] = [{ at: at(0, 200), what: "back", by: null }, { at: at(0, 65), what: "done", by: null }];
    server.rows[day(0)]![0]!.last_at = at(0, 65);
  });

  it("says since when it is quiet, and turns when Needs you lists it again", async () => {
    needs();
    await show();
    row("Failed units").click();
    await flush();
    expect(now()).toMatch(/^Quiet since \d+:\d\d.*, 1 h ago\.$/);
    const asked = server.asked.length;
    needs({ items: [{ id: "box:units", source: "box" }] as AttentionOverview["items"] });
    expect(now()).toBe("On the list again. It is in Needs you now.");
    expect(server.asked).toHaveLength(asked);
    server.history["box:units"]!.push({ at: at(0, 20), what: "back", by: null });
    forgetHistory("box:units");
    line!.draw();
    await flush();
    expect(now()).toMatch(/^On the list again since \d+:\d\d.*\. It is in Needs you now\.$/);
  });

  it("names the row's own newer leave when the history it holds is older and cannot be reread", async () => {
    server.history["box:units"] = [{ at: at(1, 0), what: "done", by: null }];
    server.rows[day(0)]![0]!.last_at = at(1, 0);
    needs();
    await show();
    row("Failed units").click();
    await flush();
    server.rows[day(0)]![0]!.last_at = at(0, 65);
    server.fail = { "/history": 500 };
    await again();
    expect(now()).toMatch(/^Quiet since \d+:\d\d.*, 1 h ago\.$/);
  });

  it("finds a long named pull request that changed state by the hash its id ends in", async () => {
    const long = `${SHOP}-${"long-".repeat(20)}name~0123abcd`;
    expect(`git:pr-failing:${long}`.length).toBeGreaterThan(100);
    expect(thingOf(`git:pr-failing:${long}`)).toBe(thingOf(`git:pr-ready:${long}`));
    server.rows[day(0)] = [thing(7, 0, 10, { id: `git:pr-failing:${long}`, title: "Long named one" })];
    needs({ items: [{ id: `git:pr-ready:${long}`, source: "git" }] as AttentionOverview["items"] });
    await show();
    row("Long named one").click();
    await flush();
    expect(now()).toContain("It is in Needs you now.");
  });

  it("finds a report Needs you keeps under Hidden, and claims nothing when those were cut", async () => {
    server.rows[day(0)] = [thing(7, 0, 10, { id: "issues:report:7", source: "issues", kind: "report", title: "Weekly report" })];
    needs({ quiet: [{ id: "issues:report:7", source: "issues" }] as AttentionOverview["items"] });
    await show();
    row("Weekly report").click();
    await flush();
    expect(now()).toBe("It is among the hidden reports in Needs you now.");
    needs({ quiet: [], quiet_total: 2 });
    expect(now()).toContain("Whether it is back is not known");
  });

  it("says as of when, not now, once the last Needs you read failed", async () => {
    needs({ items: [{ id: "box:units", source: "box" }] as AttentionOverview["items"], read_at: at(0, 30) });
    await show();
    row("Failed units").click();
    await flush();
    setAttention(null, new Error("no"));
    expect(now()).toMatch(/^It was in Needs you at \d+:\d\d.*, when that list was last read\.$/);
  });

  it("never says merged or closed of a pull request, because the log does not know", async () => {
    needs();
    await show();
    row("#7").click();
    await flush();
    expect(now()).toMatch(/^Left the list at \d+:\d\d.*\. The log does not say why\.$/);
    needs({ items: [{ id: `git:pr-ready:${SHOP}#7`, source: "git" }] as AttentionOverview["items"] });
    expect(now()).toContain("It is in Needs you now."); // the same pull request under another kind
  });

  it("claims nothing from a Needs you list that is missing, old, cut or partly unread", async () => {
    await show();
    row("Failed units").click();
    await flush();
    expect(now()).toContain("Whether it is back is not known");
    needs({ unknown: ["Box health could not be read; the count may be low"] });
    expect(now()).toContain("Whether it is back is not known");
    needs({ unknown: ["Key Vault could not be read; the count may be low"] });
    expect(now()).toMatch(/^Quiet since/);
    needs({ more: 3 });
    expect(now()).toContain("Whether it is back is not known");
    needs();
    setAttention(null, new Error("no"));
    expect(now()).toContain("Whether it is back is not known");
  });

  it("says who hid it", async () => {
    server.history["box:units"]!.push({ at: at(0, 30), what: "dismissed", by: ME });
    needs({ dismissed: [{ id: "box:units", source: "box" }] as AttentionOverview["dismissed"] });
    await show();
    row("Failed units").click();
    await flush();
    expect(now()).toMatch(/^Hidden from Needs you: you dismissed it at /);
  });
});

describe("a new reading", () => {
  it("adds rows on top and leaves the open day, the open row and the focus alone", async () => {
    await show();
    q(".al-dt")!.click();
    await flush();
    row("#7").click();
    await flush();
    const open = q(".al-op")!;
    const button = q(".al-op button")!;
    const kept = row("Failed units");
    button.focus();
    server.rows[day(0)]!.unshift(...Array.from({ length: 14 }, (_, n) => thing(100 + n, 0, 1)));
    await again();
    expect(titles(dayOf(0))[0]).toMatch(/^#1\d\d /);
    expect(q(".al-op")).toBe(open);
    expect(document.activeElement).toBe(button);
    expect(row("Failed units")).toBe(kept);
    expect(titles(dayOf(3))).toHaveLength(3);
  });

  it("keeps the focus on a row that moves, and gives it to a neighbour when the row goes", async () => {
    await show();
    row("#7").focus();
    const moved = { ...server.rows[day(0)]![1]!, times: 2, last_at: at(0, 1) };
    server.rows[day(0)] = [moved, server.rows[day(0)]![0]!];
    await again();
    expect(titles(dayOf(0))[0]).toContain("#7");
    expect(document.activeElement).toBe(row("#7"));
    server.rows[day(0)] = [server.rows[day(0)]![1]!];
    await again();
    expect(document.activeElement).toBe(row("Failed units"));
  });

  it("turns Today into Yesterday at midnight without a reload, and reads the new day", async () => {
    await show();
    expect(text(q(".al-dh", dayOf(0)))).toMatch(/^Today/);
    server.asked = [];
    const old = dayOf(1);
    vi.setSystemTime(NOW + 86_400_000);
    vi.advanceTimersByTime(30_000);
    expect(text(q(".al-dh", dayOf(0)))).toMatch(/^Yesterday/);
    expect(text(q(".al-dh", old))).toMatch(/^\w+, Nov 19: /);
    expect(titles(old)).toEqual(["#1 Change 1"]); // it stood open, so it stays open
    expect(server.asked[0]).toMatch(/^days\?/);
  });

  it("counts a day back over a change of the clocks", () => {
    expect(dayBefore("2026-10-26")).toBe("2026-10-25");
    expect(dayBefore("2026-03-01")).toBe("2026-02-28");
    expect(dayIn("2026-11-20T02:00:00Z", "America/New_York")).toBe("2026-11-19");
  });

  it("keeps what the reader chose when the tabs are drawn again", async () => {
    await show();
    chip("ship").click();
    row("#7").click();
    await flush();
    line!.stop();
    await show();
    expect(text(q('.al-chip[aria-pressed="true"]'))).toBe("Ship 3");
    expect(row("#7").getAttribute("aria-expanded")).toBe("true");
  });
});

describe("when there is nothing, or it could not be read", () => {
  const note = () => text(q(".al-warn:not([hidden])"));
  const tone = () => q(".band")!.dataset.tone;

  it("says gone is no proof of a fix, always", async () => {
    await show();
    expect(text(q(".admin-card-top"))).toContain("Gone from the list is not proof that it was fixed.");
    expect(tone()).toBe("ok");
  });

  it("says a week with nothing in it is that", async () => {
    server.rows = {};
    server.actions = [];
    await show();
    expect(text(q(".al-say"))).toBe("Nothing left the list in the last 7 days, and nobody did anything on it.");
    expect(all(".al-day")).toHaveLength(0);
    expect(q(".al-chips")!.hidden).toBe(true);
  });

  it("says one empty day is empty", async () => {
    server.rows[day(0)] = [];
    server.actions = [];
    await show();
    expect(text(q(".al-dh", dayOf(0)))).toBe("Today nothing left the list, and nobody did anything");
  });

  it("never draws an unreadable log as an empty week", async () => {
    server.unknown = true;
    await show();
    expect(text(q(".al-say"))).toContain("This is not an empty week");
    expect(tone()).toBe("warn");
    server.unknown = false;
    await again();
    expect(titles(dayOf(0))).toHaveLength(3);
    server.unknown = true;
    vi.setSystemTime(NOW + 300_000);
    await again();
    expect(note()).toMatch(/^The activity log on the server cannot be read just now\. This is the last answer, from \d+:\d\d.*\(5 min ago\)\.$/);
    expect(titles(dayOf(0))).toHaveLength(3);
    expect(tone()).toBe("warn");
  });

  it("says a first read failed", async () => {
    server.fail = { days: 500 };
    await show();
    expect(text(q(".al-say"))).toBe("Activity could not be read (The server said no). It is tried again in a minute.");
    server.fail = {};
    vi.advanceTimersByTime(60_000);
    await flush();
    expect(titles(dayOf(0))).toHaveLength(3);
  });

  it("keeps the older rows after a failed read, and its age grows by itself", async () => {
    await show();
    server.fail = { days: 500 };
    vi.advanceTimersByTime(60_000);
    await flush();
    expect(titles(dayOf(0))).toHaveLength(3);
    expect(note()).toMatch(/^The newest read failed\. This is the last answer, from .*\(1 min ago\)\.$/);
    const said = q('.al-warn [role="status"]')!.firstChild;
    vi.advanceTimersByTime(120_000);
    expect(note()).toContain("(3 min ago)");
    expect(q('.al-warn [role="status"]')!.firstChild).toBe(said); // read out once
    expect(tone()).toBe("warn");
  });

  it("calls old numbers old even when no read failed", async () => {
    await show();
    line!.draw(NOW + LINE_STALE_MS + 1);
    expect(note()).toContain("has not been read again for a while");
  });

  it("names the day whose rows could not be read, and tries it again", async () => {
    server.fail = { [`day=${day(1)}`]: 500 };
    await show();
    expect(text(q(".al-note", dayOf(1)))).toContain("could not be read");
    expect(tone()).toBe("warn");
    expect(titles(dayOf(0))).toHaveLength(3);
    server.fail = {};
    await again();
    expect(q(".al-note", dayOf(1))!.hidden).toBe(true);
    expect(tone()).toBe("ok");
    expect(titles(dayOf(1))).toEqual(["#1 Change 1"]);
    server.rows[day(1)]![0]!.times = 2;
    server.fail = { [`day=${day(1)}`]: 500 };
    await again();
    expect(text(q(".al-note", dayOf(1)))).toMatch(/^The newest read of this day failed\. These rows are from/);
    expect(titles(dayOf(1))).toEqual(["#1 Change 1"]);
  });

  it("says when what people did is missing", async () => {
    server.fail = { actions: 500 };
    await show();
    expect(note()).toContain("What people did could not be read");
    expect(titles(dayOf(0))).toEqual(["Failed units", "#7 A <b> -> main"]);
  });

  it("says the days are in UTC when the server does not know the zone", async () => {
    server.tz = "UTC";
    if (TZ === "UTC") return;
    await show();
    expect(text(document.body)).toContain("days and times here are in UTC");
  });

  it("lists the days as before on a server without the new reads", async () => {
    server.fail = { "attention/days": 404 };
    await loadActivity(context, true);
    const host = document.createElement("div");
    document.body.replaceChildren(host);
    const tab = mountActivity(host, { context, openTab, hasTab: () => true });
    tab.shown();
    await flush();
    expect(q(".al")!.closest("[hidden]")).not.toBeNull();
    expect(text(q(".as-activity"))).toContain("Nothing was dropped from the list or acted on in the last 7 days.");
    server.fail = {};
    tab.shown();
    await flush();
    expect(q(".as-activity")!.hidden).toBe(true);
    expect(titles(dayOf(0))).toHaveLength(3);
    tab.stop();
  });
});
