// Answers slower than the host's 10 second limit (2026-12-23): a refresh the server is still working on,
// and a start whose answer was lost. Every call is mocked; names are made up.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AttentionOverview } from "../src/api";
import { activateAttention, attentionSection, deactivateAttention, REREAD_MS, REREADING_WORDS, resetAttentionSeen } from "../src/attention";
import { resetAttention, sourceRead } from "../src/attentionStore";
import { AeRequestError } from "../src/api";
import { resetFolds } from "../src/fold";
import { takeOn } from "../src/issueReader";
import { createNeedsTable } from "../src/needsTable";
import { confirmStart, isStarting, NOT_CONFIRMED, resetStarts, START_WAIT_MS, StartAbandoned, startVerdict, STILL_STARTING } from "../src/startConfirm";
import { refreshAll, resetTiles } from "../src/tiles";
import { item, overview } from "./attentionFixtures";

type Reply = { ok: boolean; status: number; body: unknown };
const ok = (body: unknown): Reply => ({ ok: true, status: 200, body });
const lost = (): never => {
  throw Object.assign(new Error("Host method server.request timed out"), { code: "Timeout" });
};

const ID = "git:contoso/web#12";
const LIST = "GET /v1/ae/attention";
const FRESH = "GET /v1/ae/attention?fresh=true";
const SESSION = "POST /v1/ae/attention/session";
const WORKING = { session_id: "s9", title: "Review 1 item", path: "/c/s9", status: "working" as const };

function stub(routes: Record<string, () => Reply>) {
  const calls: string[] = [];
  const request = vi.fn(async (call: { method: string; path: string }) => {
    const key = `${call.method} ${call.path}`;
    calls.push(key);
    return routes[key]?.() ?? { ok: false, status: 404, body: {} };
  });
  const context = { view: "fabric", server: { request }, navigation: { openSession: vi.fn(), openPage: vi.fn() } } as unknown as ExtensionContext;
  return { context, count: (key: string) => calls.filter((c) => c === key).length };
}

const tick = (ms = 0) => vi.advanceTimersByTimeAsync(ms);
const q = <T extends HTMLElement = HTMLElement>(node: ParentNode, sel: string) => node.querySelector<T>(sel);
const press = async (node: ParentNode, label: string) => {
  [...node.querySelectorAll("button")].find((b) => b.textContent === label)!.click();
  await tick();
};

async function mount(context: ExtensionContext) {
  const main = document.createElement("main");
  const icon = document.createElement("button");
  icon.className = "admin-refresh";
  const node = attentionSection();
  main.append(icon, node);
  document.body.appendChild(main);
  activateAttention(context, node, { waiting: false });
  await tick();
  return { node, icon };
}

let visibility: DocumentVisibilityState = "visible";
beforeEach(() => {
  resetTiles();
  resetAttention();
  resetFolds();
  resetAttentionSeen();
  window.localStorage.clear();
  document.body.replaceChildren();
  visibility = "visible";
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility });
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
});
afterEach(async () => {
  deactivateAttention();
  await tick(START_WAIT_MS * 2);
  vi.useRealTimers();
});

describe("a refresh the server is still reading", () => {
  const held = (rereading: boolean): AttentionOverview => overview([item(ID)], rereading ? { rereading } : {});

  it("shows the list with no error and reads it again until the mark is gone", async () => {
    let left = 2;
    const { context, count } = stub({ [FRESH]: () => ok(held(true)), [LIST]: () => ok(held(left-- > 1)) });
    left = 3;
    const { node, icon } = await mount(context);
    const before = count(LIST);
    refreshAll();
    await tick();
    expect(node.textContent).toContain(REREADING_WORDS);
    expect(node.textContent).not.toContain("refresh failed");
    expect(icon.hasAttribute("aria-busy")).toBe(true);
    await tick(REREAD_MS * 10);
    expect(count(LIST) - before).toBe(2);
    expect(node.textContent).not.toContain(REREADING_WORDS);
    expect(icon.hasAttribute("aria-busy")).toBe(false);
  });

  it("puts the box's cards in this page's words in every answer, the reread ones too", async () => {
    const key = item("secrets:AE_GITHUB_TOKEN", { source: "secrets" as never, kind: "secret-refused", url: "", title: "Server's words", actions: ["review", "dismiss"] });
    const list = (rereading: boolean) => ok(overview([key], rereading ? { rereading } : {}));
    const { context } = stub({ [FRESH]: () => list(true), [LIST]: () => list(false) });
    const { node } = await mount(context);
    expect(node.textContent).toContain("GitHub refuses its key");
    refreshAll();
    await tick();
    expect(node.textContent).toContain("GitHub refuses its key");
    await tick(REREAD_MS * 2);
    expect(node.textContent).toContain("GitHub refuses its key");
    expect(node.textContent).not.toContain("Server's words");
  });

  it("gives up after six reads", async () => {
    const { context, count } = stub({ [FRESH]: () => ok(held(true)), [LIST]: () => ok(held(true)) });
    const { icon } = await mount(context);
    const before = count(LIST);
    refreshAll();
    await tick(REREAD_MS * 20);
    expect(count(LIST) - before).toBe(6);
    expect(icon.hasAttribute("aria-busy")).toBe(false);
  });

  it("stops when the tab is hidden, a newer refresh starts or the page is left", async () => {
    let fresh = true;
    const { context, count } = stub({ [FRESH]: () => ok(held(fresh)), [LIST]: () => ok(held(true)) });
    const { icon } = await mount(context);
    for (const stop of [
      () => {
        visibility = "hidden";
        document.dispatchEvent(new Event("visibilitychange"));
      },
      () => {
        fresh = false;
        refreshAll();
      },
      () => deactivateAttention(),
    ]) {
      visibility = "visible";
      fresh = true;
      refreshAll();
      await tick();
      expect(icon.hasAttribute("aria-busy")).toBe(true);
      const before = count(LIST);
      stop();
      await tick(REREAD_MS * 8);
      expect(count(LIST)).toBe(before);
      expect(icon.hasAttribute("aria-busy")).toBe(false);
    }
  });
});

describe("a start whose answer was lost", () => {
  const list = (working: boolean) => ok(overview([item(ID, working ? { working: WORKING } : {})]));
  const full = (): Reply => ({ ok: false, status: 409, body: { error: { code: "slots_full", message: "full", working: [], limit: 3, brief: "B" } } });
  const reviewButton = (node: ParentNode) => q<HTMLButtonElement>(node, '[data-focus$=":review"]');

  it("says Still starting, holds the button and then shows Open chat", async () => {
    let started = false;
    const { context } = stub({ [LIST]: () => list(started), [SESSION]: lost });
    const { node } = await mount(context);
    reviewButton(node)!.click();
    await tick();
    expect(node.textContent).toContain(STILL_STARTING);
    expect(node.textContent).not.toContain("Could not start");
    expect(reviewButton(node)!.disabled).toBe(true);
    started = true;
    await tick(3_000);
    expect(node.textContent).not.toContain(STILL_STARTING);
    expect(node.textContent).toContain("Open chat");
  });

  it("after a minute says it is not confirmed and gives the button back", async () => {
    const { context } = stub({ [LIST]: () => list(false), [SESSION]: lost });
    const { node } = await mount(context);
    reviewButton(node)!.click();
    await tick(START_WAIT_MS + 3_000);
    expect(node.textContent).toContain(NOT_CONFIRMED);
    expect(reviewButton(node)!.disabled).toBe(false);
  });

  it("still says Could not start when the server says no", async () => {
    const { context } = stub({
      [LIST]: () => list(false),
      [SESSION]: () => ({ ok: false, status: 403, body: { error: { code: "no", message: "not yours" } } }),
    });
    const { node } = await mount(context);
    reviewButton(node)!.click();
    await tick();
    expect(node.textContent).toContain("Could not start the review (not yours)");
  });

  it("closes the slots-full dialog once the chat shows", async () => {
    let started = false;
    let posts = 0;
    const { context } = stub({ [LIST]: () => list(started), [SESSION]: () => (posts++ ? lost() : full()) });
    const { node } = await mount(context);
    reviewButton(node)!.click();
    await tick();
    const dialog = q(document.body, '[role="dialog"]')!;
    await press(dialog, "Start anyway (over the slot limit)");
    expect(dialog.textContent).toContain(STILL_STARTING);
    expect(dialog.textContent).not.toContain("Could not start");
    expect([...dialog.querySelectorAll("button")].find((b) => b.textContent!.startsWith("Start anyway"))!.disabled).toBe(true);
    started = true;
    await tick(3_000);
    expect(q(document.body, '[role="dialog"]')).toBeNull();
    expect(node.textContent).toContain("Open chat");
  });

  it("does not post twice for items already waiting", async () => {
    const post = vi.fn(async () => lost());
    const first = confirmStart({ ids: ["a"], post, check: async () => true, waiting: () => undefined });
    await expect(confirmStart({ ids: ["a"], post, check: async () => true, waiting: () => undefined })).rejects.toThrow(STILL_STARTING);
    await tick(3_000);
    await expect(first).resolves.toBeNull();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("asks again for a lost Take it on answer", async () => {
    let posts = 0;
    const { context, count } = stub({
      "POST /v1/ae/attention/take-on": () => (posts++ ? ok({ outcome: "exists", title: "T" }) : lost()),
    });
    const said: string[] = [];
    const done = takeOn(context, "community:contoso/web#1", (words, kind) => said.push(`${kind}: ${words}`));
    await tick(3_000);
    await done;
    expect(said).toEqual([`info: ${STILL_STARTING}`, "info: "]);
    expect(count("POST /v1/ae/attention/take-on")).toBe(2);
  });
});

// Fix round 1 (2026-12-23): one test per review finding.
describe("what proves a start, and what ends it", () => {
  const holder = (session_id: string, status: "working" | "waiting" = "working") => ({ ...WORKING, session_id, status });
  const button = (node: ParentNode, sel = '[data-focus$=":review"]') => q<HTMLButtonElement>(node, sel)!;
  const deferred = <T>() => {
    let resolve!: (value: T) => void;
    const promise = new Promise<T>((done) => (resolve = done));
    return { promise, resolve };
  };
  const error = (status: number, code: string, message = "Server sentence.", extra: object = {}) =>
    new AeRequestError(status, { error: { code, message, ...extra } });

  it("never takes an older waiting chat for the new one", async () => {
    let now = holder("old", "waiting");
    const { context } = stub({ [LIST]: () => ok(overview([item(ID, { working: now })])), [SESSION]: lost });
    const { node } = await mount(context);
    button(node).click();
    await tick(6_000);
    expect(node.textContent).toContain(STILL_STARTING);
    now = holder("new");
    await tick(3_000);
    expect(node.textContent).not.toContain(STILL_STARTING);
    expect(node.textContent).not.toContain(NOT_CONFIRMED);
  });

  it("confirms a batch only when one new chat holds all of it", async () => {
    let chats: Array<string | null> = [null, null];
    const ids = [ID, "git:contoso/web#13"];
    const { context } = stub({
      [LIST]: () => ok(overview(ids.map((id, i) => item(id, chats[i] ? { working: holder(chats[i]!) } : {})))),
      "POST /v1/ae/attention/batch": lost,
    });
    const { node } = await mount(context);
    button(node, '[data-focus$=":review-all"]').click();
    for (const next of [["s9", null], ["s8", "s9"]]) {
      chats = next;
      await tick(3_000);
      expect(node.textContent).toContain(STILL_STARTING);
    }
    chats = ["s9", "s9"];
    await tick(3_000);
    expect(node.textContent).not.toContain(STILL_STARTING);
    expect(node.textContent).not.toContain(NOT_CONFIRMED);
  });

  it("confirms a batch around an item a blocked chat keeps, but never on that item alone", async () => {
    const old = { ...holder("s1"), status: "waiting" as const };
    let fresh: string | null = null;
    const { context } = stub({
      [LIST]: () => ok(overview([item(ID, { working: old }), item("git:contoso/web#13", fresh ? { working: holder(fresh) } : {})])),
      "POST /v1/ae/attention/batch": lost,
    });
    const { node } = await mount(context);
    button(node, '[data-focus$=":review-all"]').click();
    await tick(3_000);
    expect(node.textContent).toContain(STILL_STARTING);
    fresh = "s9";
    await tick(3_000);
    expect(node.textContent).not.toContain(STILL_STARTING);
    expect(node.textContent).not.toContain(NOT_CONFIRMED);
  });

  it("reads each answer by its code", () => {
    expect(startVerdict(error(409, "slots_full"))).toBe("no");
    expect(startVerdict(error(503, "session_no_target"))).toBe("no");
    expect(startVerdict(error(503, "draft_reply_off"))).toBe("no");
    expect(startVerdict(error(502, "session_not_created", "x", { nothing_written: true }))).toBe("no");
    expect(startVerdict(error(502, "session_not_created"))).toBe("unsure");
    expect(startVerdict(error(502, "session_brief_not_posted"))).toBe("made");
    expect(startVerdict(new AeRequestError(504, {}))).toBe("unsure");
    expect(startVerdict(new Error("Host request timed out"))).toBe("unsure");
  });

  it("shows an unbriefed chat's own sentence at once, never as success or a wait", async () => {
    const words = "session s9 started but the brief was not posted: x. Post it with post_message.";
    const { context } = stub({
      [LIST]: () => ok(overview([item(ID)])),
      [SESSION]: () => ({ ok: false, status: 502, body: { error: { code: "session_brief_not_posted", message: words } } }),
    });
    const { node } = await mount(context);
    button(node).click();
    await tick();
    expect(node.textContent).toContain(words);
    expect(node.textContent).not.toContain(STILL_STARTING);
    expect(node.textContent).not.toContain("Could not start");
  });

  it("gives the redrawn button back, after no confirmation and after a refusal", async () => {
    let answer = deferred<Reply>();
    const { context } = stub({ [LIST]: () => ok(overview([item(ID)])), [SESSION]: () => answer.promise as unknown as Reply });
    const { node } = await mount(context);
    for (const reply of [
      { ok: false, status: 504, body: {} },
      { ok: false, status: 409, body: { error: { code: "attention_batch_empty", message: "no" } } },
    ]) {
      const first = button(node);
      first.click();
      await tick();
      sourceRead();
      await tick(300);
      resetAttentionSeen();
      refreshAll();
      await tick();
      const redrawn = button(node);
      expect(redrawn).not.toBe(first);
      expect(redrawn.disabled).toBe(true);
      answer.resolve(reply);
      await tick(START_WAIT_MS + 3_000);
      expect(button(node).disabled).toBe(false);
      answer = deferred<Reply>();
    }
  });

  it("drops a list answer older than the one drawn and does not poll from it", async () => {
    const slow = deferred<Reply>();
    let title = "Newer title";
    const { context, count } = stub({
      [FRESH]: () => slow.promise as unknown as Reply,
      [LIST]: () => ok(overview([item(ID, { title })])),
    });
    const { node } = await mount(context);
    refreshAll();
    sourceRead();
    await tick(300);
    const before = count(LIST);
    slow.resolve(ok(overview([item(ID, { title: "Older title" })], { rereading: true })));
    title = "Newer title";
    await tick(REREAD_MS * 3);
    expect(node.textContent).toContain("Newer title");
    expect(node.textContent).not.toContain("Older title");
    expect(count(LIST)).toBe(before);
  });

  it("keeps a newer wait's guard when an old, left wait ends", async () => {
    const start = (alive: () => boolean) =>
      confirmStart({ ids: ["a"], post: async () => lost(), check: async () => false, waiting: () => undefined, alive }).catch((e: unknown) => e);
    let here = true;
    const old = start(() => here);
    await tick();
    here = false;
    resetStarts();
    const newer = start(() => true);
    await tick(3_000);
    expect(await old).toBeInstanceOf(StartAbandoned);
    expect(isStarting("a")).toBe(true);
    await tick(START_WAIT_MS);
    await newer;
  });

  it("asks nothing once the deadline passed or the page was left", async () => {
    for (const late of [true, false]) {
      let here = true;
      const check = vi.fn(async () => true);
      const done = confirmStart({ ids: ["b"], post: async () => lost(), check, waiting: () => undefined, alive: () => here }).catch((e: unknown) => e);
      await tick();
      if (late) vi.setSystemTime(Date.now() + START_WAIT_MS * 2);
      else here = false;
      await tick(3_000);
      expect(await done).toBeInstanceOf(Error);
      expect(check).not.toHaveBeenCalled();
    }
  });

  it("Take it on: shows the written reason of a retry and never posts for a left page", async () => {
    for (const leave of [false, true]) {
      let posts = 0;
      let here = true;
      const { context, count } = stub({
        "POST /v1/ae/attention/take-on": () =>
          posts++ ? { ok: false, status: 503, body: { error: { code: "internal_error", message: "Nothing was filed." } } } : lost(),
      });
      const said: string[] = [];
      const done = takeOn(context, "community:contoso/web#2", (words, kind) => said.push(`${kind}: ${words}`), () => here);
      await tick();
      here = !leave;
      await tick(3_000);
      await done;
      expect(count("POST /v1/ae/attention/take-on")).toBe(leave ? 1 : 2);
      expect(said.at(-1)).toBe(leave ? `info: ${STILL_STARTING}` : "error: Nothing was filed.");
    }
  });
});

it("Review everything: a late group, then slots full, gives its button back and drops the line", async () => {
  const home = "home:alert-1";
  let working = false;
  let posts = 0;
  const { context } = stub({
    [LIST]: () => ok(overview([item(ID, working ? { working: WORKING } : {}), item(home, { source: "home", kind: "home-alert" })], { sources: ["git", "home"] })),
    "POST /v1/ae/attention/review": () => (posts++ ? { ok: false, status: 409, body: { error: { code: "slots_full", message: "full", working: [], limit: 3, brief: "B" } } } : lost()),
  });
  const node = attentionSection();
  document.body.appendChild(node);
  const table = createNeedsTable({ openTab: vi.fn(), openCard: vi.fn(), hasTab: () => true });
  activateAttention(context, node, { waiting: false, table: table.hooks });
  await tick();
  const all = () => q<HTMLButtonElement>(node, '[data-focus="tool:review-all"]')!;
  const opener = all();
  opener.click();
  await tick();
  expect(node.textContent).toContain(STILL_STARTING);
  working = true;
  await tick(3_000);
  expect(q(document.body, '[role="dialog"]')).not.toBeNull();
  expect(node.textContent).not.toContain(STILL_STARTING);
  expect(all().disabled).toBe(false);
});
