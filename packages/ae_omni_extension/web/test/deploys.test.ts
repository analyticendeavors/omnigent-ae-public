// The Admin Center's Deploys section (2026-10-19): first on the page, it says
// which release runs and which waits, and holds the box's automatic deploys for
// 1, 2 or 3 hours with no confirm step. Resume ends a hold. Every call is
// mocked: the routes are /v1/ae/release, GET and POST /v1/ae/deploy/hold and
// POST /v1/ae/deploy/resume. Since 2026-12-22 the card is a line with a gate;
// its words (lineState) and its drawing are in deployLine.test.ts.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DeployHold } from "../src/api";
import type { AttentionOverview } from "../src/api";
import { resetAttention, setAttention } from "../src/attentionStore";
import { resetMenuState } from "../src/cards";
import { whenText } from "../src/databricks";
import { activateDeploys, deactivateDeploys, deploysSection, holdTile, idleText, nextDelay, nextTick, POLL_MS, tooShort, leaveDeploys } from "../src/deploys";
import { activateFabric, deactivateFabric } from "../src/fabric";
import { doingText, timeWords } from "../src/board";
import { resetTiles } from "../src/tiles";
import type { Release } from "../src/header";
import lineCss from "../src/deployLine.css?raw";
import css from "../src/style.css?raw";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

type Reply = { ok: boolean; status: number; body: unknown };

const GET_RELEASE = "GET /v1/ae/release";
const GET_HOLD = "GET /v1/ae/deploy/hold";
const POST_HOLD = "POST /v1/ae/deploy/hold";
const POST_RESUME = "POST /v1/ae/deploy/resume";

const NOW = Date.parse("2026-10-20T02:34:00Z");
/** 1 h 12 min after NOW. */
const UNTIL = "2026-10-20T03:46:00Z";

const release = (extra: Partial<Release> = {}): Release => ({
  running: "ae-v0.18.0.5",
  latest: "ae-v0.18.0.5",
  state: "current",
  mid_turn: 0,
  error: null,
  ...extra,
});

const notHeld = (extra: Partial<DeployHold> = {}): DeployHold => ({
  held: false,
  until: null,
  set_at: null,
  set_by: null,
  remaining_s: 0,
  choices: [1, 2, 3],
  error: null,
  ...extra,
});

const held = (extra: Partial<DeployHold> = {}): DeployHold => ({
  held: true,
  until: UNTIL,
  set_at: "2026-10-20T01:46:00Z",
  set_by: "Owner",
  remaining_s: 72 * 60,
  choices: [1, 2, 3],
  error: null,
  ...extra,
});

const ok = (body: unknown): Reply => ({ ok: true, status: 200, body });
const failed = (status: number, message: string): Reply => ({
  ok: false,
  status,
  body: { error: { code: "x", message } },
});

const theme = () => ({
  getCurrent: vi.fn(async () => ({ theme: "light" })),
  subscribe: vi.fn(async () => ({ dispose: vi.fn() })),
});

type Call = { method: string; path: string; body?: unknown };

/** A context whose server answers from a queue per "METHOD path"; anything unqueued is a 500. */
function stubContext(replies: Record<string, Reply[]>) {
  const request = vi.fn(async ({ method, path }: Call) => {
    const queue = replies[`${method} ${path}`] ?? [];
    // Who sees what (2026-10-28) is asked before the page draws: an admin, unless a test says.
    if (path === "/v1/ae/access" && !queue.length) return ok({ admin: true, box_admin: true });
    return queue.shift() ?? failed(500, `no reply queued for ${path}`);
  });
  const context = {
    view: "fabric",
    server: { request },
    navigation: { openExternal: vi.fn() },
    theme: theme(),
  } as unknown as ExtensionContext;
  return { context, request };
}

/** A context whose every call waits until the test answers it, in order, per "METHOD path". */
function gatedContext() {
  const waiting: Record<string, Array<(reply: Reply) => void>> = {};
  const request = vi.fn(
    ({ method, path }: Call) =>
      new Promise<Reply>((resolve) => {
        (waiting[`${method} ${path}`] ??= []).push(resolve);
      }),
  );
  const context = {
    view: "fabric",
    server: { request },
    theme: theme(),
  } as unknown as ExtensionContext;
  const answer = (key: string, reply: Reply) => {
    const next = waiting[key]?.shift();
    if (!next) throw new Error(`nothing is waiting on ${key}`);
    next(reply);
  };
  return { context, request, answer, pending: (key: string) => waiting[key]?.length ?? 0 };
}

const callsTo = (request: ReturnType<typeof vi.fn>, key: string) =>
  request.mock.calls
    .map(([call]) => call as Call)
    .filter((call) => `${call.method} ${call.path}` === key);

function setVisibility(value: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => value });
}

const flush = () => vi.advanceTimersByTimeAsync(0);

/** Mount the bare section and start it, as activateFabric does. */
async function mount(context: ExtensionContext): Promise<HTMLElement> {
  const node = deploysSection();
  document.getElementById("root")?.appendChild(node);
  activateDeploys(context, node);
  await flush();
  return node;
}

/** The gate's time left ("1 h 12 min left"), or null with no hold on (a gate that lifts is hidden from readers). */
const left = (node: ParentNode) =>
  node.querySelector(".dl-gate:not([hidden]):not([aria-hidden])")?.getAttribute("aria-label")?.replace("Held, ", "") ?? null;

/** The two ends of the line: "v0.18.0.5 Running", "Next release Goes out by itself". */
const ends = (node: ParentNode) =>
  [...node.querySelectorAll(".dl-end")].map(
    (end) => `${end.querySelector(".dl-name")?.textContent} ${end.querySelector(".dl-word")?.textContent}`,
  );

/** The sentences under the line. */
const notes = (node: ParentNode) => [...node.querySelectorAll(".dl-say")].map((say) => say.textContent);

const wrongNotes = (node: ParentNode) => [...node.querySelectorAll(".dl-wrong")].map((say) => say.textContent);

/** The card's buttons, not its header's fold toggle (board.ts). */
const buttons = (node: ParentNode) => [
  ...node.querySelectorAll<HTMLButtonElement>("button:not(.admin-card-toggle):not(.admin-grip):not(.admin-gear)"),
];

/** A segment of the hold control reads "1 h" and is named "Hold 1 h". */
const nameOf = (item: HTMLButtonElement) =>
  item.getAttribute("aria-label") ?? item.textContent?.trim();

const buttonNames = (node: ParentNode) => buttons(node).map(nameOf);

function buttonNamed(node: ParentNode, name: string): HTMLButtonElement {
  const found = buttons(node).find((item) => nameOf(item) === name);
  if (!found) throw new Error(`no button named ${name}`);
  return found;
}

const statusOf = (node: ParentNode) => node.querySelector(".deploy-status")?.textContent ?? "";

beforeEach(() => {
  resetMenuState();
  document.body.replaceChildren();
  const root = document.createElement("div");
  root.id = "root";
  document.body.appendChild(root);
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  deactivateDeploys();
  deactivateFabric();
  vi.useRealTimers();
  setVisibility("visible");
  vi.restoreAllMocks();
});

describe("the words", () => {
  it("says what a hold does, for the label on the hold buttons", () => {
    expect(idleText([1, 2, 3])).toBe(
      "Deploys run automatically. A hold pauses them for up to 3 hours and ends on its own.",
    );
  });

  it("reads every 60 s, or just after a hold that ends sooner", () => {
    expect(nextDelay(null, NOW, NOW)).toBe(POLL_MS);
    expect(nextDelay(notHeld(), NOW, NOW)).toBe(POLL_MS);
    expect(nextDelay(held(), NOW, NOW)).toBe(POLL_MS);
    expect(nextDelay(held({ remaining_s: 20 }), NOW, NOW)).toBe(21_000);
    // The check at the end failed: back to the usual pace. No check yet: soon.
    expect(nextDelay(held({ remaining_s: 20 }), NOW, NOW + 21_000, true)).toBe(POLL_MS);
    expect(nextDelay(held({ remaining_s: 20 }), NOW, NOW + 21_000)).toBe(1000);
    // A server that keeps answering a hold with no time left is not asked every second.
    expect(nextDelay(held({ remaining_s: 0 }), NOW, NOW)).toBe(POLL_MS);
  });
});

describe("the section on the page", () => {
  it("leads the Admin Center, above Fabric capacity, with its own heading", async () => {
    const { context } = stubContext({
      [GET_RELEASE]: [ok(release())],
      [GET_HOLD]: [ok(notHeld())],
      "GET /v1/ae/fabric": [ok({ configured: false, capacities: [], note: "No Fabric." })],
    });
    await activateFabric(context);
    await flush();
    // Since the dashboard redesign (2026-10-20): the first card of the Ship group, which leads the packed board (2026-11-07).
    const first = document.querySelector<HTMLElement>('.admin-card[data-card="deploys"]');
    expect(first?.dataset.card).toBe("deploys");
    const heading = document.getElementById("admin-deploys-h");
    expect(heading?.tagName).toBe("H3");
    expect(heading?.textContent).toBe("Deploys");
    expect(ends(first as HTMLElement)).toEqual(["v0.18.0.5 Running", "Next release Goes out by itself"]);
    expect(notes(first as HTMLElement)).toEqual([]);
    expect(first?.querySelector(".deploy-label")?.getAttribute("title")).toBe(idleText([1, 2, 3]));
    // The same sentence describes the buttons' group, since the label never takes the focus.
    const help = first?.querySelector(".deploy-hold")?.getAttribute("aria-describedby");
    expect(document.getElementById(help ?? "")?.textContent).toBe(idleText([1, 2, 3]));
    // Its settings stay one press away.
    expect(first?.querySelector(".admin-gear")?.getAttribute("aria-label")).toBe("Settings for Deploys");
  });

  it("shows the holder's name only, with the full address in the title", async () => {
    const email = "pat.lee@example.com";
    expect(holdTile(held({ set_by: email }), null, NOW, NOW)).toMatchObject({
      note: "held by pat.lee",
      title: `Held by ${email}`,
    });
    // A value with no "@" shows whole, with no tooltip to add.
    expect(holdTile(held({ set_by: "Owner" }), null, NOW, NOW).title).toBeUndefined();
    const { context } = stubContext({
      [GET_RELEASE]: [ok(release())],
      [GET_HOLD]: [ok(held({ set_by: email }))],
    });
    const node = await mount(context);
    const span = node.querySelector<HTMLElement>(".dl-holder");
    expect(span?.textContent).toBe("pat.lee");
    expect(span?.title).toBe(email);
  });

  it("turns the holder into you once Needs you has named the viewer, with no request of its own", async () => {
    const { context, request } = stubContext({
      [GET_RELEASE]: [ok(release())],
      [GET_HOLD]: [ok(held({ set_by: "pat.lee@example.com" }))],
    });
    const node = await mount(context);
    const before = request.mock.calls.length;
    setAttention({ items: [], me: "Pat.Lee@example.com" } as unknown as AttentionOverview);
    expect(notes(node)[0]).toBe(`Held until ${whenText(Date.parse(UNTIL), NOW)} by you.`);
    expect(request.mock.calls).toHaveLength(before);
    resetAttention();
  });

  it("says what runs, what waits and the time left on a hold, with Resume", async () => {
    const { context } = stubContext({
      [GET_RELEASE]: [ok(release({ latest: "ae-v0.18.0.6", state: "waiting", mid_turn: 2 }))],
      [GET_HOLD]: [ok(held())],
    });
    const node = await mount(context);
    expect(ends(node)).toEqual(["v0.18.0.5 Running", "v0.18.0.6 Waiting"]);
    expect(notes(node)).toEqual([
      `Held until ${whenText(Date.parse(UNTIL), NOW)} by Owner.`,
      "After that it waits for 2 busy chats.",
    ]);
    expect(left(node)).toBe("1 h 12 min left");
    expect(node.querySelector(".dl-clock")?.textContent).toBe("Held 1:12");
    expect(node.querySelector(".deploy-label")?.textContent).toBe("Change hold");
    expect(buttonNames(node)).toEqual(["Hold 1 h", "Hold 2 h", "Hold 3 h", "Resume"]);
    // Icons are decorative Tabler svgs beside the words; no emoji anywhere.
    expect(buttons(node).map((item) => item.querySelectorAll("svg").length)).toEqual([0, 0, 0, 1]);
    const svgs = [...node.querySelectorAll("svg")];
    expect(svgs).toHaveLength(3);
    for (const svg of svgs) {
      expect(svg.getAttribute("aria-hidden")).toBe("true");
    }
    expect(node.textContent).not.toMatch(/\p{Extended_Pictographic}/u);
    expect(node.querySelector(".deploy-status")?.getAttribute("aria-live")).toBe("polite");
  });

  it("counts the time left down between reads", async () => {
    const { context } = stubContext({
      [GET_RELEASE]: [ok(release()), ok(release())],
      [GET_HOLD]: [ok(held()), ok(held({ remaining_s: 71 * 60 }))],
    });
    const node = await mount(context);
    expect(left(node)).toBe("1 h 12 min left");
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(left(node)).toBe("1 h 11 min left");
  });

  it("offers only the Hold buttons when nothing is held, and says one busy chat", async () => {
    const { context } = stubContext({
      [GET_RELEASE]: [ok(release({ latest: "ae-v0.18.0.6", state: "waiting", mid_turn: 1 }))],
      [GET_HOLD]: [ok(notHeld())],
    });
    const node = await mount(context);
    expect(ends(node)).toEqual(["v0.18.0.5 Running", "v0.18.0.6 Waiting"]);
    expect(notes(node)).toEqual(["Waits for 1 busy chat."]);
    expect(left(node)).toBeNull();
    expect(node.querySelector(".deploy-label")?.textContent).toBe("Hold deploys");
    expect(buttonNames(node)).toEqual(["Hold 1 h", "Hold 2 h", "Hold 3 h"]);
  });

  it("says a hold the server could not read lets deploys go ahead", async () => {
    const { context } = stubContext({
      [GET_RELEASE]: [ok(release({ state: "unknown", error: "GitHub answered 502" }))],
      [GET_HOLD]: [ok(notHeld({ error: "the hold file is not valid JSON" }))],
    });
    const node = await mount(context);
    expect(wrongNotes(node)).toEqual([
      "The hold could not be read (the hold file is not valid JSON), so deploys go ahead.",
      "The newest release is unknown (GitHub answered 502).",
    ]);
    expect(buttonNames(node)).toEqual(["Hold 1 h", "Hold 2 h", "Hold 3 h"]);
  });

  it("says why when both reads fail, and still offers a hold", async () => {
    const { context } = stubContext({});
    const node = await mount(context);
    expect(ends(node)).toEqual(["Release Unknown", "Next release Unknown"]);
    expect(wrongNotes(node)).toEqual([
      "The hold could not be read (no reply queued for /v1/ae/deploy/hold).",
      "The release could not be read (GET /v1/ae/release answered 500).",
    ]);
    expect(buttonNames(node)).toEqual(["Hold 1 h", "Hold 2 h", "Hold 3 h"]);
  });
});

describe("hold and resume", () => {
  it("posts the hours at once, holds every button while out, then shows the answer", async () => {
    const gate = gatedContext();
    const node = deploysSection();
    document.getElementById("root")?.appendChild(node);
    activateDeploys(gate.context, node);
    gate.answer(GET_RELEASE, ok(release()));
    gate.answer(GET_HOLD, ok(notHeld()));
    await flush();
    buttonNamed(node, "Hold 2 h").click();
    await flush();
    // No confirm step: the post is out.
    expect(callsTo(gate.request, POST_HOLD)).toEqual([
      { method: "POST", path: "/v1/ae/deploy/hold", body: { hours: 2 } },
    ]);
    expect(buttonNames(node)).toEqual(["Hold 1 h", "Holding...", "Hold 3 h"]);
    expect(buttons(node).every((item) => item.disabled)).toBe(true);
    // A second tap while it is out sends nothing.
    buttonNamed(node, "Hold 1 h").click();
    await flush();
    expect(callsTo(gate.request, POST_HOLD)).toHaveLength(1);
    gate.answer(POST_HOLD, ok(held({ remaining_s: 7200, until: "2026-10-20T04:34:00Z" })));
    await flush();
    const until = whenText(Date.parse("2026-10-20T04:34:00Z"), NOW);
    expect(statusOf(node)).toBe(`Deploys are on hold until ${until}.`);
    expect(node.querySelector(".deploy-status .notice-ok")).not.toBeNull();
    expect(notes(node)[0]).toBe(`Held until ${until} by Owner.`);
    expect(left(node)).toBe("2 h left");
    expect(buttonNames(node)).toEqual(["Hold 1 h", "Hold 2 h", "Hold 3 h", "Resume"]);
    expect(buttons(node).some((item) => item.disabled)).toBe(false);
    // The hold came with the answer; the release is read again.
    expect(gate.pending(GET_RELEASE)).toBe(1);
    expect(gate.pending(GET_HOLD)).toBe(0);
    gate.answer(GET_RELEASE, ok(release({ running: "ae-v0.18.0.6", latest: "ae-v0.18.0.6" })));
    await flush();
    expect(ends(node)[0]).toBe("v0.18.0.6 Running");
    expect(statusOf(node)).toBe(`Deploys are on hold until ${until}.`);
  });

  it("blocks a choice that ends before the hold in force, and frees it as the time counts down", async () => {
    const { context, request } = stubContext({
      [GET_RELEASE]: Array.from({ length: 5 }, () => ok(release())),
      [GET_HOLD]: [ok(held({ remaining_s: 3600 + 30 }))],
      [POST_HOLD]: [ok(held({ remaining_s: 3600 }))],
    });
    const node = await mount(context);
    const blocked = () => buttons(node).filter((item) => item.getAttribute("aria-disabled") === "true").map(nameOf);
    expect(blocked()).toEqual(["Hold 1 h"]);
    const one = buttonNamed(node, "Hold 1 h");
    expect(one.title).toBe("The hold already runs longer. Resume first.");
    one.click();
    await flush();
    expect(callsTo(request, POST_HOLD)).toHaveLength(0);
    // Reachable by keyboard, and the focus stays over the redraw that frees it.
    one.focus();
    await vi.advanceTimersByTimeAsync(30_100);
    expect(blocked()).toEqual([]);
    expect((document.activeElement as HTMLElement).dataset.focusKey).toBe("deploy:hold:1");
    expect(buttonNamed(node, "Hold 1 h").title).toBe("Pause deploys for 1 h from now");
    buttonNamed(node, "Hold 1 h").click();
    await flush();
    expect(callsTo(request, POST_HOLD)).toHaveLength(1);
  });

  it("never blocks a choice that extends the hold, and none with no hold on", () => {
    const runs = held({ remaining_s: 2 * 3600 });
    expect([1, 2, 3].map((hours) => tooShort(hours, runs, NOW, NOW))).toEqual([true, false, false]);
    expect([1, 2, 3].map((hours) => tooShort(hours, runs, NOW, NOW + 3600_000))).toEqual([false, false, false]);
    for (const none of [null, notHeld()]) expect(tooShort(1, none, NOW, NOW)).toBe(false);
  });

  it("keeps the same buttons over a redraw that changes nothing about them", async () => {
    const { context } = stubContext({ [GET_RELEASE]: [ok(release())], [GET_HOLD]: [ok(held())] });
    const node = await mount(context);
    const before = buttons(node);
    await vi.advanceTimersByTimeAsync(59_000);
    window.dispatchEvent(new Event("focus"));
    await flush();
    expect(buttons(node).every((item, i) => item === before[i])).toBe(true);
  });

  it("resumes with a POST and drops Resume", async () => {
    const { context, request } = stubContext({
      [GET_RELEASE]: [ok(release()), ok(release())],
      [GET_HOLD]: [ok(held())],
      [POST_RESUME]: [ok(notHeld())],
    });
    const node = await mount(context);
    buttonNamed(node, "Resume").click();
    await flush();
    expect(callsTo(request, POST_RESUME)).toHaveLength(1);
    expect(statusOf(node)).toBe("Deploys resumed. They run automatically again.");
    expect(buttonNames(node)).toEqual(["Hold 1 h", "Hold 2 h", "Hold 3 h"]);
    expect(ends(node)[1]).toBe("Next release Goes out by itself");
    expect(left(node)).toBeNull();
    expect(callsTo(request, GET_RELEASE)).toHaveLength(2);
    expect(callsTo(request, GET_HOLD)).toHaveLength(1);
  });

  it("drops a failed action's message on the next good status read, 30 seconds on, and on leaving the tab", async () => {
    const { context } = stubContext({
      [GET_RELEASE]: Array.from({ length: 8 }, () => ok(release())),
      [GET_HOLD]: Array.from({ length: 8 }, () => ok(notHeld())),
      [POST_HOLD]: [failed(500, "No."), failed(500, "No.")],
    });
    const node = await mount(context);
    buttonNamed(node, "Hold 1 h").click();
    await flush();
    // The read right after the failure keeps it; the poll a minute later does not.
    expect(statusOf(node)).toBe("Could not hold deploys: No.");
    await vi.advanceTimersByTimeAsync(POLL_MS + 1000);
    expect(statusOf(node)).toBe("");
    buttonNamed(node, "Hold 1 h").click();
    await flush();
    leaveDeploys();
    expect(statusOf(node)).toBe("");
  });

  it("says why an action failed on the status line and frees the buttons", async () => {
    const { context } = stubContext({
      [GET_RELEASE]: [ok(release()), ok(release())],
      [GET_HOLD]: [ok(held())],
      [POST_HOLD]: [failed(500, "The deploy hold could not be saved.")],
    });
    const node = await mount(context);
    buttonNamed(node, "Hold 3 h").click();
    await flush();
    expect(statusOf(node)).toBe("Could not hold deploys: The deploy hold could not be saved.");
    expect(node.querySelector(".deploy-status .notice-error")?.getAttribute("role")).toBe("alert");
    // The hold read before still shows, and every button is back.
    expect(left(node)).toBe("1 h 12 min left");
    expect(buttonNames(node)).toEqual(["Hold 1 h", "Hold 2 h", "Hold 3 h", "Resume"]);
    expect(buttons(node).some((item) => item.disabled)).toBe(false);
  });

  it("keeps an action's hold over a read that began before it", async () => {
    const gate = gatedContext();
    const node = deploysSection();
    document.getElementById("root")?.appendChild(node);
    activateDeploys(gate.context, node);
    gate.answer(GET_RELEASE, ok(release()));
    gate.answer(GET_HOLD, ok(notHeld()));
    await flush();
    // A focus read goes out, then Hold 1 h.
    window.dispatchEvent(new Event("focus"));
    await flush();
    buttonNamed(node, "Hold 1 h").click();
    await flush();
    gate.answer(POST_HOLD, ok(held({ remaining_s: 3600 })));
    await flush();
    expect(buttonNames(node)).toContain("Resume");
    // The focus read answers late with the hold as it was: it is dropped.
    gate.answer(GET_RELEASE, ok(release()));
    gate.answer(GET_HOLD, ok(notHeld()));
    await flush();
    expect(buttonNames(node)).toContain("Resume");
    expect(left(node)).toBe("1 h left");
  });
});

describe("review fixes", () => {
  /** Mount on a gated context with the first two reads answered. */
  async function mountGated(first: DeployHold) {
    const gate = gatedContext();
    const node = deploysSection();
    document.getElementById("root")?.appendChild(node);
    activateDeploys(gate.context, node);
    gate.answer(GET_RELEASE, ok(release()));
    gate.answer(GET_HOLD, ok(first));
    await flush();
    return { gate, node };
  }

  it("keeps the last good hold and Resume when a later hold read fails", async () => {
    const { gate, node } = await mountGated(held());
    vi.advanceTimersByTime(POLL_MS);
    await flush();
    gate.answer(GET_RELEASE, ok(release()));
    gate.answer(GET_HOLD, failed(500, "boom"));
    await flush();
    expect(wrongNotes(node)).toEqual(["The hold could not be read (boom)."]);
    expect(notes(node)).toContain("Showing the last answer.");
    expect(notes(node).some((line) => line?.startsWith("Held until"))).toBe(true);
    expect(left(node)).toBe("1 h 11 min left");
    expect(buttonNames(node)).toContain("Resume");
  });

  it("reads the hold again after a failed action, even past a read already out", async () => {
    const { gate, node } = await mountGated(notHeld());
    // A focus read goes out and stays out.
    window.dispatchEvent(new Event("focus"));
    await flush();
    buttonNamed(node, "Hold 1 h").click();
    await flush();
    gate.answer(POST_HOLD, failed(504, "timed out"));
    await flush();
    expect(statusOf(node)).toBe("Could not hold deploys: timed out");
    // The early read answers with the old state and is dropped.
    gate.answer(GET_RELEASE, ok(release()));
    gate.answer(GET_HOLD, ok(notHeld()));
    await flush();
    expect(buttonNames(node)).not.toContain("Resume");
    // A new pair of reads goes out and shows the hold the server did apply.
    expect(gate.pending(GET_HOLD)).toBe(1);
    gate.answer(GET_RELEASE, ok(release()));
    gate.answer(GET_HOLD, ok(held({ remaining_s: 3600 })));
    await flush();
    expect(left(node)).toBe("1 h left");
    expect(buttonNames(node)).toContain("Resume");
    // The hold now differs from the state at the failure: the failure notice clears.
    expect(statusOf(node)).toBe("");
  });

  it("clears a failure notice when a read shows the hold did apply, with a new end", async () => {
    const { gate, node } = await mountGated(held());
    buttonNamed(node, "Hold 3 h").click();
    await flush();
    gate.answer(POST_HOLD, failed(504, "timed out"));
    await flush();
    expect(statusOf(node)).toBe("Could not hold deploys: timed out");
    gate.answer(GET_RELEASE, ok(release()));
    gate.answer(GET_HOLD, ok(held({ until: "2026-10-20T05:34:00Z", remaining_s: 3 * 3600 })));
    await flush();
    expect(left(node)).toBe("3 h left");
    expect(statusOf(node)).toBe("");
  });

  it("clears the status notice when a read shows the other held state", async () => {
    const { gate, node } = await mountGated(notHeld());
    buttonNamed(node, "Hold 1 h").click();
    await flush();
    gate.answer(POST_HOLD, ok(held({ remaining_s: 3600 })));
    await flush();
    gate.answer(GET_RELEASE, ok(release()));
    await flush();
    expect(statusOf(node)).toMatch(/^Deploys are on hold until/);
    // A read that still shows the hold leaves the notice.
    vi.advanceTimersByTime(POLL_MS);
    await flush();
    gate.answer(GET_RELEASE, ok(release()));
    gate.answer(GET_HOLD, ok(held({ remaining_s: 3500 })));
    await flush();
    expect(statusOf(node)).toMatch(/^Deploys are on hold until/);
    // Someone resumes from another tab: the next read drops the notice.
    vi.advanceTimersByTime(POLL_MS);
    await flush();
    gate.answer(GET_RELEASE, ok(release()));
    gate.answer(GET_HOLD, ok(notHeld()));
    await flush();
    expect(statusOf(node)).toBe("");
  });

  it("puts the focus on the first Hold button after Resume removes its own button", async () => {
    const { gate, node } = await mountGated(held());
    document.body.appendChild(node);
    buttonNamed(node, "Resume").focus();
    buttonNamed(node, "Resume").click();
    await flush();
    gate.answer(POST_RESUME, ok(notHeld()));
    await flush();
    expect(buttonNames(node)).not.toContain("Resume");
    expect(document.activeElement).toBe(buttonNamed(node, "Hold 1 h"));
  });

  it("leaves the focus on a control elsewhere that the user moved to meanwhile", async () => {
    const { gate, node } = await mountGated(notHeld());
    const other = document.createElement("input");
    document.body.appendChild(other);
    buttonNamed(node, "Hold 2 h").focus();
    buttonNamed(node, "Hold 2 h").click();
    await flush();
    other.focus();
    gate.answer(POST_HOLD, ok(held()));
    await flush();
    expect(document.activeElement).toBe(other);
  });
});

describe("keeping it fresh", () => {
  it("reads both every 60 s and on focus, and stops when the page closes", async () => {
    const many = (reply: () => Reply) => Array.from({ length: 6 }, reply);
    const { context, request } = stubContext({
      [GET_RELEASE]: many(() => ok(release())),
      [GET_HOLD]: many(() => ok(notHeld())),
    });
    await mount(context);
    const reads = () => [callsTo(request, GET_RELEASE).length, callsTo(request, GET_HOLD).length];
    expect(reads()).toEqual([1, 1]);
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(reads()).toEqual([2, 2]);
    window.dispatchEvent(new Event("focus"));
    await flush();
    expect(reads()).toEqual([3, 3]);
    deactivateDeploys();
    await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    window.dispatchEvent(new Event("focus"));
    document.dispatchEvent(new Event("visibilitychange"));
    await flush();
    expect(reads()).toEqual([3, 3]);
  });

  it("skips the scheduled read while the tab is hidden and reads on return", async () => {
    const { context, request } = stubContext({
      [GET_RELEASE]: [ok(release()), ok(release())],
      [GET_HOLD]: [ok(notHeld()), ok(notHeld())],
    });
    await mount(context);
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(POLL_MS + 1000);
    expect(callsTo(request, GET_HOLD)).toHaveLength(1);
    setVisibility("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    await flush();
    expect(callsTo(request, GET_HOLD)).toHaveLength(2);
  });

  it("reads again just after a hold ends rather than a minute later", async () => {
    const { context, request } = stubContext({
      [GET_RELEASE]: [ok(release()), ok(release())],
      [GET_HOLD]: [ok(held({ remaining_s: 20 })), ok(notHeld())],
    });
    const node = await mount(context);
    expect(left(node)).toBe("1 min left");
    await vi.advanceTimersByTimeAsync(21_000);
    expect(callsTo(request, GET_HOLD)).toHaveLength(2);
    expect(buttonNames(node)).toEqual(["Hold 1 h", "Hold 2 h", "Hold 3 h"]);
  });

  it("counts from the hold's own answer and redraws at each minute, with the release never answering", async () => {
    const gate = gatedContext();
    const node = await mount(gate.context);
    gate.answer(GET_HOLD, ok(held({ remaining_s: 72 * 60 + 10 })));
    await flush();
    expect(left(node)).toBe("1 h 13 min left");
    const calls = gate.request.mock.calls.length;
    await vi.advanceTimersByTimeAsync(9_000);
    expect(left(node)).toBe("1 h 13 min left");
    await vi.advanceTimersByTimeAsync(1_100);
    expect(left(node)).toBe("1 h 12 min left");
    await vi.advanceTimersByTimeAsync(60_000);
    expect(left(node)).toBe("1 h 11 min left");
    // A late release answer does not restart the hold's clock.
    gate.answer(GET_RELEASE, ok(release()));
    await flush();
    expect(left(node)).toBe("1 h 11 min left");
    expect(gate.request.mock.calls).toHaveLength(calls);
    deactivateDeploys();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("ticks just past the minute, and only while a hold counts down", () => {
    expect(nextTick(held({ remaining_s: 130 }), NOW, NOW)).toBe(10_050);
    expect(nextTick(held({ remaining_s: 120 }), NOW, NOW)).toBe(60_050);
    expect(nextTick(held({ remaining_s: 20 }), NOW, NOW + 20_000)).toBeNull();
    for (const none of [null, notHeld()]) expect(nextTick(none, NOW, NOW)).toBeNull();
  });

  it("drops the gate when a hold's time is up and the reads fail, and reads at the usual pace again", async () => {
    const { context, request } = stubContext({
      [GET_RELEASE]: [ok(release())],
      [GET_HOLD]: [ok(held({ remaining_s: 20 }))],
    });
    const node = await mount(context);
    await vi.advanceTimersByTimeAsync(21_000);
    expect(callsTo(request, GET_HOLD)).toHaveLength(2);
    expect(left(node)).toBeNull();
    expect(wrongNotes(node)[0]).toContain("The hold could not be read");
    expect(notes(node)).toContain(`The hold should have ended at ${whenText(Date.parse(UNTIL), NOW)}; not confirmed yet.`);
    expect(holdTile(held({ remaining_s: 20 }), null, NOW, NOW + 21_000)).toMatchObject({ value: "Unknown", note: "should have ended" });
    // The hold may still be on, so Resume stays.
    expect(buttonNames(node)).toContain("Resume");
    await vi.advanceTimersByTimeAsync(POLL_MS - 100);
    expect(callsTo(request, GET_HOLD)).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(100);
    expect(callsTo(request, GET_HOLD)).toHaveLength(3);
  });

  it("checks a hold's end within a second when a slow release read outlasted it", async () => {
    const gate = gatedContext();
    const node = await mount(gate.context);
    gate.answer(GET_HOLD, ok(held({ remaining_s: 5 })));
    await vi.advanceTimersByTimeAsync(8_000);
    expect(notes(node)[0]).toContain("not confirmed yet");
    gate.answer(GET_RELEASE, ok(release()));
    await flush();
    expect(gate.pending(GET_HOLD)).toBe(0);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(gate.pending(GET_HOLD)).toBe(1);
    gate.answer(GET_HOLD, ok(notHeld()));
    gate.answer(GET_RELEASE, ok(release()));
    await flush();
    expect(ends(node)[1]).toBe("Next release Goes out by itself");
    expect(notes(node)).toEqual([]);
  });

  it("clears the action's own line once its hold is past its end, and keeps a failed action's", async () => {
    const { context } = stubContext({
      [GET_RELEASE]: [ok(release()), ok(release())],
      [GET_HOLD]: [ok(notHeld())],
      [POST_HOLD]: [ok(held({ remaining_s: 20 }))],
      [POST_RESUME]: [failed(500, "server down")],
    });
    const node = await mount(context);
    buttonNamed(node, "Hold 1 h").click();
    await flush();
    expect(statusOf(node)).toContain("Deploys are on hold until");
    await vi.advanceTimersByTimeAsync(20_100);
    expect(statusOf(node)).toBe("");
    expect(notes(node)[0]).toContain("not confirmed yet");
    buttonNamed(node, "Resume").click();
    await flush();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(statusOf(node)).toBe("Could not resume deploys: server down");
  });

  it("lets nothing that answers after the page closed touch the section", async () => {
    const gate = gatedContext();
    const node = deploysSection();
    document.getElementById("root")?.appendChild(node);
    activateDeploys(gate.context, node);
    await flush();
    expect(ends(node)).toEqual(["Release Reading...", "Next release Reading..."]);
    deactivateDeploys();
    gate.answer(GET_RELEASE, ok(release()));
    gate.answer(GET_HOLD, ok(held()));
    await flush();
    expect(ends(node)).toEqual(["Release Reading...", "Next release Reading..."]);
    expect(buttonNames(node)).toEqual(["Hold 1 h", "Hold 2 h", "Hold 3 h"]);
  });

  it("lets an action that answers after the page closed touch nothing", async () => {
    const gate = gatedContext();
    const node = deploysSection();
    document.getElementById("root")?.appendChild(node);
    activateDeploys(gate.context, node);
    gate.answer(GET_RELEASE, ok(release()));
    gate.answer(GET_HOLD, ok(notHeld()));
    await flush();
    buttonNamed(node, "Hold 1 h").click();
    await flush();
    deactivateDeploys();
    gate.answer(POST_HOLD, ok(held()));
    await flush();
    expect(statusOf(node)).toBe("");
    expect(buttonNames(node)).toEqual(["Holding...", "Hold 2 h", "Hold 3 h"]);
    expect(gate.pending(GET_RELEASE)).toBe(0);
  });
});

describe("phone layout", () => {
  it("follows the card's own width and gives the buttons 44 px touch targets", () => {
    expect(lineCss).toContain("container: deploycard / inline-size");
    expect(lineCss).toContain("@container deploycard (max-width: 560px)");
    expect(lineCss).toMatch(/pointer: coarse\) \{\s*\.deploy-seg \.deploy-seg-btn,\s*\.deploy-acts > \.deploy-btn \{\s*min-height: 44px;/);
    // The card's rules left the shared sheet whole.
    expect(css).not.toContain(".deploy-");
  });
});

describe("the Deploys row on the Services tab (2026-12-23)", () => {
  it("says since when it is old after a failed read, and a redraw does not move that time", async () => {
    resetTiles();
    const { context } = stubContext({ [GET_RELEASE]: [ok(release())], [GET_HOLD]: [ok(notHeld())] });
    await mount(context);
    expect(doingText("deploys")).not.toContain("Not refreshed");
    await vi.advanceTimersByTimeAsync(POLL_MS * 3 + 1000);
    expect(doingText("deploys")).toMatch(new RegExp(`^No hold, .*Not refreshed since ${timeWords(NOW)}$`));
  });
});
