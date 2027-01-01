// `?open=` against the real shell, Needs you list and Social tab (2027-01-01). All data is invented.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@omnigent/extension-sdk", () => ({ defineExtension: vi.fn() }));
const stream = vi.hoisted(() => vi.fn());
vi.mock("../src/livestreams/card", async (actual) => ({ ...(await actual<object>()), selectStream: stream }));
const review = vi.hoisted(() => vi.fn(() => true));
vi.mock("../src/shortsReview/nav", async (actual) => ({ ...(await actual<object>()), openShortsReview: review }));

import { resetActivity } from "../src/activityStore";
import { createShell, type Shell, TAB_KEY } from "../src/adminShell";
import { activateAttention, deactivateAttention } from "../src/attention";
import { resetAttention } from "../src/attentionStore";
import { adminCard, type CardId, type CardSet } from "../src/board";
import { REVEAL_CARD_EVENT } from "../src/cardNav";
import { resetCardState } from "../src/cardState";
import { WAIT_DATA_MS } from "../src/openTarget";
import { resetSummary, setSummaryStreams } from "../src/socialSummary";
import { resetTiles } from "../src/tiles";
import { item, overview } from "./attentionFixtures";

const ALL: CardId[] = ["deploys", "git", "livestreams", "social", "box", "compute", "vault", "accounts"];
const cardsFor = (ids: CardId[]): CardSet =>
  Object.fromEntries(ids.map((id) => [id, adminCard(id, id, document.createElementNS("http://www.w3.org/2000/svg", "svg"), [], "body")])) as CardSet;
const STREAM = "streams:hc-2027-02-05";
const ROWS = [
  item(STREAM, { source: "streams", kind: "stream-empty", url: "" }),
  item("box:disk", { source: "box", kind: "heat", url: "" }),
  item("box:heat", { source: "box", kind: "heat", url: "" }),
  item("shorts:abcDEF12345", { source: "shorts", kind: "shorts-review", url: "" }),
  item("videos:blog", { source: "videos", kind: "blog-posts", url: "" }),
];

let shell: Shell;
let pressed: string[] = [];
/** Answers held back until the test lets them go. */
let hold: Record<string, () => void> = {};

async function build(options: { ids?: CardId[]; held?: string[]; tab?: string } = {}) {
  const answers: Array<[string, unknown]> = [
    ["/v1/ae/attention/done", null],
    ["/v1/ae/attention", overview(ROWS)],
    ["/v1/ae/videos/checks", null],
    ["/v1/ae/videos", { videos: [], read_at: null }],
  ];
  const request = vi.fn(async ({ path }: { path: string }) => {
    const found = answers.find(([start]) => path.startsWith(start));
    if (found && options.held?.includes(found[0])) await new Promise<void>((go) => (hold[found[0]] = go));
    return found?.[1] ? { ok: true, status: 200, body: found[1] } : { ok: false, status: 404, body: {} };
  });
  const context = {
    view: "fabric",
    server: { request },
    storage: { user: { get: async (key: string) => (key === TAB_KEY ? options.tab : undefined), set: async () => undefined } },
    navigation: { openExternal: vi.fn() },
  } as unknown as ExtensionContext;
  shell = createShell({ context, mode: "full", cards: cardsFor(options.ids ?? ALL), settleMs: 0 });
  document.body.replaceChildren(shell.main);
  await shell.loadPrefs();
  return () => {
    shell.layout();
    activateAttention(context, shell.attention, { waiting: false, table: shell.table.hooks });
  };
}
const selected = () => document.querySelector('[role="tab"][aria-selected="true"]')?.id.replace("as-tab-", "");
const pass = (ms: number) => vi.advanceTimersByTimeAsync(ms);
const streams = (days = 14) =>
  setSummaryStreams({ answer: { slots: [{ key: "hc-2027-02-05", date: "2027-02-05", channel: "hc", days, state: "no_guest", guest: null, open: [] }] } as never, error: null });

beforeEach(() => {
  vi.useFakeTimers({ now: Date.parse("2027-01-06T18:00:00Z") });
  pressed = [];
  hold = {};
  review.mockClear();
  stream.mockClear();
  for (const reset of [resetTiles, resetAttention, resetCardState, resetSummary, resetActivity]) reset();
  document.addEventListener("click", press, true);
});
const press = (event: Event) => {
  const id = (event.target as Element).closest<HTMLElement>("[data-open]")?.dataset.open;
  if (id) pressed.push(id);
};
afterEach(() => {
  document.removeEventListener("click", press, true);
  shell.stop();
  deactivateAttention();
  vi.useRealTimers();
});

describe("a link's ?open=", () => {
  it("waits for the tabs and the first list, then opens the very row over the remembered tab", async () => {
    const start = await build({ held: ["/v1/ae/attention"], tab: "vault" });
    shell.open("box:heat");
    await pass(300);
    start();
    await pass(300);
    expect(selected()).not.toBe("box");
    hold["/v1/ae/attention"]!();
    await pass(300);
    expect(selected()).toBe("box");
    expect((document.activeElement?.closest(".nt-row") as HTMLElement | null)?.dataset.id).toBe("box:heat");
  });

  it.each([STREAM, "guest:hc-2027-02-05", "task:hc-2027-02-05:guest_invited"])("opens the stream of %s once the schedule is read", async (id) => {
    (await build())();
    await pass(300);
    shell.open(id);
    await pass(500);
    expect(selected()).toBe("social");
    expect(pressed).toEqual([]);
    streams();
    await pass(200);
    expect(pressed.at(-1)).toBe("stream:hc-2027-02-05");
    expect(stream).toHaveBeenCalledWith("hc-2027-02-05");
  });

  it("opens a stream too far ahead for the list and the calendar in the schedule", async () => {
    (await build())();
    await pass(300);
    streams(35);
    shell.open(STREAM);
    await pass(300);
    expect(pressed.at(-1)).toBe("place:streams");
    expect(stream).toHaveBeenCalledWith("hc-2027-02-05");
  });

  it("opens the place when the schedule never reports", async () => {
    (await build())();
    await pass(300);
    shell.open(STREAM);
    await pass(WAIT_DATA_MS + 200);
    expect(pressed.at(-1)).toBe("place:streams");
  });

  it("opens the Shorts review, and the videos once they are read", async () => {
    (await build({ held: ["/v1/ae/videos"] }))();
    await pass(300);
    shell.open("shorts:abcDEF12345");
    await pass(200);
    expect(review).toHaveBeenCalledWith("abcDEF12345");
    shell.open("videos:blog");
    await pass(500);
    expect(pressed).toEqual([]);
    hold["/v1/ae/videos"]!();
    await pass(300);
    expect(pressed.at(-1)).toBe("place:videos");
  });

  it("opens only the tab for a row that has left, and the two words open theirs", async () => {
    (await build())();
    await pass(300);
    shell.open("streams:hc-2027-01-01");
    streams();
    await pass(WAIT_DATA_MS + 200);
    expect(selected()).toBe("social");
    expect(pressed).toEqual([]);
    shell.open("needs");
    expect(selected()).toBe("overview");
    shell.open("social");
    expect(selected()).toBe("social");
  });

  it.each(["nothing", "constructor:x", "nosuch:row"])("ignores %s", async (id) => {
    (await build())();
    await pass(300);
    shell.open(id);
    await pass(300);
    expect(selected()).toBe("overview");
  });

  it("stops waiting when the person presses something", async () => {
    (await build())();
    await pass(300);
    shell.open(STREAM);
    await pass(200);
    shell.main.dispatchEvent(new Event("pointerdown", { bubbles: true }));
    streams();
    await pass(500);
    expect(pressed).toEqual([]);
  });

  it.each(["videos", "box"])("ignores the bare source name %s", async (id) => {
    (await build({ tab: "vault" }))();
    await pass(300);
    const before = selected();
    shell.open(id);
    await pass(300);
    expect(selected()).toBe(before);
  });

  const reviewOpen = (typed: string) => {
    const panel = document.getElementById("as-panel-social")!;
    const field = document.createElement("textarea");
    const node = document.createElement("div");
    node.className = "srv";
    node.append(field);
    panel.append(node);
    field.value = typed;
    const left = vi.fn(() => node.remove());
    panel.addEventListener(REVEAL_CARD_EVENT, left, true);
    return left;
  };

  it.each(["streams:hc-2027-01-01", "shorts:gone0000000", "social"])("leaves an open review for %s", async (id) => {
    (await build())();
    await pass(300);
    shell.open("social");
    const left = reviewOpen("");
    shell.open(id);
    await pass(300);
    expect(left).toHaveBeenCalled();
    expect(document.querySelector(".srv")).toBeNull();
  });

  it.each(["streams:hc-2027-01-01", "social"])("keeps a review with unsaved text for %s", async (id) => {
    (await build())();
    await pass(300);
    shell.open("social");
    const left = reviewOpen("typed");
    shell.open(id);
    await pass(300);
    expect(left).not.toHaveBeenCalled();
    expect(document.querySelector(".srv")).not.toBeNull();
  });

  it("does nothing with an item on a server with no area tabs", async () => {
    (await build({ ids: ["git", "box"] }))();
    await pass(300);
    shell.open("box:heat");
    await pass(300);
    expect(document.querySelector('.nt-source[data-source="streams"]')).not.toBeNull();
  });
});
