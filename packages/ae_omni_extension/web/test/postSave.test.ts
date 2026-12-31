// @vitest-environment jsdom
// One saver per post (2026-12-21): what is written, when, and what is never written. Invented text only.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

import { REQUEST_TIMEOUT_MS } from "../src/requestTimeout";
import { AUTOSAVE_MS, forgetSaver, type PostSaver, resetSavers, saverFor } from "../src/social/postSave";
import { LIMIT } from "../src/social/postText";

const DRAFT = "/v1/ae/social/draft";
/** The invented server: one post's text, and a revision that follows it. */
let server: { text: string | null; rev: number; state: string; by: string };
const revOf = () => (server.text === null ? "" : `rev${server.rev}`);
let onWrite: ((body: any) => Promise<unknown> | unknown) | null;
let request: ReturnType<typeof vi.fn>;
let saver: PostSaver;
const writes = () => request.mock.calls.map(([c]) => c as any).filter((c) => c.path === DRAFT).map((c) => c.body.text);
const reads = () => request.mock.calls.filter(([c]) => (c as any).path !== DRAFT).length;
const tick = (ms = 0) => vi.advanceTimersByTimeAsync(ms);
const put = (text: string, by = "reid") => Object.assign(server, { text, by, rev: server.rev + 1 });
const write = (body: any) => {
  if (body.rev !== undefined && body.rev !== revOf()) return { ok: false, status: 409, body: { error: { code: "conflict", message: "this post's text was changed elsewhere" } } };
  put(body.text);
  return { ok: true, status: 200, body: { ok: true, draft_rev: revOf() } };
};
/** The next write waits for the returned function. */
const slow = (): (() => void) => {
  let go: () => void = () => undefined;
  const gate = new Promise<void>((r) => (go = r));
  onWrite = async (body) => {
    onWrite = null;
    await gate;
    return write(body);
  };
  return () => go();
};

beforeEach(async () => {
  vi.useFakeTimers();
  resetSavers();
  server = { text: "Old text", rev: 1, state: "planned", by: "auto" };
  onWrite = null;
  request = vi.fn(async ({ path, body }: any) => {
    if (path === DRAFT) return (await onWrite?.(body)) ?? write(body);
    const draft = server.text === null ? null : { text: server.text, topic: null, by: server.by, edited: server.by === "reid" };
    return { ok: true, status: 200, body: { id: body.id, state: server.state, topic: null, draft, ...(draft ? { draft_rev: revOf() } : {}) } };
  });
  saver = saverFor({ server: { request } } as unknown as ExtensionContext, "p1");
  await saver.read();
});
afterEach(() => vi.useRealTimers());

describe("what is written", () => {
  it("one pause, one write, with the revision it started from", async () => {
    saver.type("New");
    saver.type("New text");
    await tick(AUTOSAVE_MS - 1);
    expect(writes()).toEqual([]);
    await tick(1);
    expect(request.mock.calls.at(-1)![0].body).toEqual({ id: "p1", text: "New text", rev: "rev1" });
    saver.type("Newer text");
    await saver.flush();
    expect([writes(), server.text, saver.unsaved]).toEqual([["New text", "Newer text"], "Newer text", false]);
  });

  it("never unchanged, empty, too long, or a posted post's text", async () => {
    for (const text of ["Old text", "", "  \n", "a".repeat(LIMIT + 1)]) {
      saver.type(text);
      await tick(AUTOSAVE_MS * 2);
      expect(await saver.flush()).toBe(text === "Old text");
    }
    server.state = "posted";
    await saver.read();
    saver.type("Too late");
    await tick(AUTOSAVE_MS * 2);
    expect([await saver.flush(), writes()]).toEqual([true, []]);
  });

  it("the starter text fills an empty box and is not written until it is edited", async () => {
    server.text = null;
    const other = saverFor({ server: { request } } as unknown as ExtensionContext, "p2");
    await other.read();
    other.begin("Starter");
    expect([other.box, other.unsaved, await other.flush(), writes()]).toEqual(["Starter", false, true, []]);
    other.type("Starter, edited");
    await tick(AUTOSAVE_MS);
    expect(request.mock.calls.at(-1)![0].body).toEqual({ id: "p2", text: "Starter, edited", rev: "" });
  });

  /** A post with no draft, its box at "Starter". */
  const fresh = async () => {
    server.text = null;
    const other = saverFor({ server: { request } } as unknown as ExtensionContext, "p2");
    await other.read();
    other.begin("Starter");
    return other;
  };

  it("an undo back to the starter text is not saved while there is no draft: not while typing, not after a refusal", async () => {
    const other = await fresh();
    other.type("Edited");
    other.type("Starter");
    await tick(AUTOSAVE_MS * 2);
    expect(writes()).toEqual([]);
    onWrite = () => ((onWrite = null), { ok: false, status: 500, body: { error: { code: "x", message: "disk full" } } });
    other.type("Edited");
    await tick(AUTOSAVE_MS);
    other.type("Starter");
    await tick(AUTOSAVE_MS * 2);
    expect([writes(), other.unsaved, other.idle, await other.flush(), server.text]).toEqual([["Edited"], false, true, true, null]);
  });

  it("the starter text is saved over a draft like any text: after a save that landed, and by leaving", async () => {
    const other = await fresh();
    const go = slow();
    other.type("Edited");
    await tick(AUTOSAVE_MS);
    other.type("Starter");
    go();
    await tick(AUTOSAVE_MS);
    expect([writes(), server.text, other.unsaved]).toEqual([["Edited", "Starter"], "Starter", false]);
    other.type("Edited again");
    await tick(AUTOSAVE_MS);
    other.type("Starter");
    other.leave();
    await tick();
    expect([server.text, other.idle]).toEqual(["Starter", true]);
  });

  it("a save lost under an undo to the starter text stays uncertain, and cannot land as the draft later", async () => {
    const other = await fresh();
    let late: any;
    onWrite = (body) => ((late = body), (onWrite = null), new Promise(() => undefined));
    other.type("Edited");
    await tick(AUTOSAVE_MS);
    other.type("Starter");
    await tick(REQUEST_TIMEOUT_MS - 1);
    // Nothing reads as saved while the answer is out, nor after a read that shows no draft yet.
    expect([other.unsaved, other.idle]).toEqual([true, false]);
    const gate = slow();
    await tick(AUTOSAVE_MS);
    await other.read();
    expect(other.idle).toBe(false);
    gate();
    await tick();
    expect(write(late).status).toBe(409);
    expect([server.text, other.unsaved, other.trouble]).toEqual(["Starter", false, null]);
  });

  it("the lost save landed after the read that found no draft: the starter text goes over it", async () => {
    const other = await fresh();
    let late: any;
    onWrite = (body) => ((late = body), (onWrite = null), new Promise(() => undefined));
    other.type("Edited");
    await tick(AUTOSAVE_MS + REQUEST_TIMEOUT_MS);
    await other.read();
    expect([other.unsaved, other.trouble?.kind]).toEqual([true, "unanswered"]);
    write(late);
    other.type("Starter");
    await tick(AUTOSAVE_MS);
    expect([server.text, other.idle, other.theirs]).toEqual(["Starter", true, null]);
  });

  it("an undo back to the old text during a write ends with the old text on the server", async () => {
    const go = slow();
    saver.type("New text");
    await tick(AUTOSAVE_MS);
    expect(saver.unsaved).toBe(false); // the running write carries what is on screen
    saver.type("Old text");
    expect(saver.unsaved).toBe(true);
    await tick(AUTOSAVE_MS);
    expect(writes()).toEqual(["New text"]);
    go();
    await tick();
    expect([writes(), server.text, saver.unsaved]).toEqual([["New text", "Old text"], "Old text", false]);
  });

  it("a flush during a write waits for it and for the newest text", async () => {
    const go = slow();
    saver.type("One");
    await tick(AUTOSAVE_MS);
    saver.type("Two");
    const done = vi.fn();
    void saver.flush().then(done);
    await tick();
    expect(done).not.toHaveBeenCalled();
    go();
    await tick();
    expect([done.mock.calls, writes()]).toEqual([[[true]], ["One", "Two"]]);
  });
});

describe("what arms nothing", () => {
  it("a read, a second look at the same post, and a refused write", async () => {
    onWrite = () => ({ ok: false, status: 500, body: { error: { code: "x", message: "disk full" } } });
    saver.type("Precious");
    await tick(AUTOSAVE_MS);
    expect([writes().length, saver.trouble, saver.box]).toEqual([1, { kind: "refused", message: "disk full" }, "Precious"]);
    await saver.read();
    saver.leave();
    await tick(AUTOSAVE_MS * 4);
    expect(writes()).toHaveLength(1);
    onWrite = null;
    saver.type("Precious!"); // the next key tries again
    await tick(AUTOSAVE_MS);
    expect([server.text, saver.trouble]).toEqual(["Precious!", null]);
  });

  it("a hold: typing waits until it is released, and Save now still saves", async () => {
    saver.hold("draft");
    saver.type("Held");
    await tick(AUTOSAVE_MS * 2);
    expect(writes()).toEqual([]);
    saver.release("draft");
    await tick(AUTOSAVE_MS);
    saver.hold("draft");
    saver.type("Pressed");
    await saver.flush();
    expect(writes()).toEqual(["Held", "Pressed"]);
  });

  it("a stop: not one write, asked for or not, until it is resumed; a forgotten post never writes", async () => {
    const go = slow();
    saver.type("One");
    await tick(AUTOSAVE_MS);
    const stopped = saver.stop();
    saver.type("Two");
    go();
    await stopped;
    saver.leave();
    expect([await saver.flush(), saver.savable]).toEqual([false, false]);
    await tick(AUTOSAVE_MS * 2);
    expect(writes()).toEqual(["One"]);
    saver.resume();
    await tick(AUTOSAVE_MS);
    expect(writes()).toEqual(["One", "Two"]);
    await saver.stop();
    saver.type("Three");
    forgetSaver("p1");
    saver.resume();
    await saver.flush();
    await tick(AUTOSAVE_MS * 2);
    expect(writes()).toEqual(["One", "Two"]);
  });

  it("dropped text: nothing saves it later", async () => {
    saver.type("Not this");
    saver.drop();
    await tick(AUTOSAVE_MS * 2);
    expect([saver.box, writes()]).toEqual(["Old text", []]);
  });
});

describe("a write nobody answered", () => {
  it("is uncertain: the post is read before the next write, and its own late text is no clash", async () => {
    onWrite = (body) => (write(body), new Promise(() => undefined)); // it landed, the answer did not
    saver.type("Landed");
    await tick(AUTOSAVE_MS + REQUEST_TIMEOUT_MS);
    expect([saver.trouble?.kind, saver.unsaved]).toEqual(["unanswered", true]);
    onWrite = null;
    const before = reads();
    expect(await saver.flush()).toBe(true);
    expect([reads() - before, writes(), saver.trouble]).toEqual([1, ["Landed"], null]);
  });

  it("goes back to the old text when that is what the box holds", async () => {
    onWrite = (body) => (write(body), new Promise(() => undefined));
    saver.type("Landed");
    await tick(AUTOSAVE_MS + REQUEST_TIMEOUT_MS);
    onWrite = null;
    saver.type("Old text");
    await tick(AUTOSAVE_MS);
    expect([writes(), server.text]).toEqual([["Landed", "Old text"], "Old text"]);
  });
});

describe("a write nobody answered that lands late", () => {
  /** "First try" goes out, gets no answer, and has not landed when the post is read again. */
  const lost = async () => {
    onWrite = () => ((onWrite = null), new Promise(() => undefined));
    saver.type("First try");
    await tick(AUTOSAVE_MS + REQUEST_TIMEOUT_MS);
    await saver.read();
    expect([server.text, saver.trouble?.kind, saver.unsaved]).toEqual(["Old text", "unanswered", true]);
  };

  it("is this screen's own text: the newer one goes over it with no question", async () => {
    await lost();
    saver.type("Second try");
    put("First try");
    await tick(AUTOSAVE_MS);
    expect([saver.theirs, server.text, saver.unsaved]).toEqual([null, "Second try", false]);
  });

  it("also when it lands between the read and the next write", async () => {
    await lost();
    saver.type("Second try");
    const plain = request.getMockImplementation() as (call: object) => Promise<unknown>;
    request.mockImplementationOnce(async (call: object) => {
      const answer = await plain(call);
      put("First try");
      return answer;
    });
    await tick(AUTOSAVE_MS);
    expect([saver.theirs, server.text, saver.unsaved]).toEqual([null, "Second try", false]);
  });

  it("an undo is written before it counts as saved, and the late write is refused after it", async () => {
    await lost();
    const from = revOf();
    saver.type("Old text");
    expect(saver.unsaved).toBe(true);
    await tick(AUTOSAVE_MS);
    expect([writes(), saver.unsaved]).toEqual([["First try", "Old text"], false]);
    expect(write({ text: "First try", rev: from }).status).toBe(409);
    expect(server.text).toBe("Old text");
  });

  it("an undo after it landed puts the old text back", async () => {
    await lost();
    put("First try");
    saver.type("Old text");
    await tick(AUTOSAVE_MS);
    expect([saver.theirs, server.text, saver.unsaved]).toEqual([null, "Old text", false]);
  });

  it("every one of them is known, not only the last", async () => {
    await lost();
    onWrite = () => ((onWrite = null), new Promise(() => undefined));
    saver.type("Second try");
    await tick(AUTOSAVE_MS + REQUEST_TIMEOUT_MS);
    put("First try");
    saver.type("Third try");
    await tick(AUTOSAVE_MS);
    expect([saver.theirs, server.text, saver.unsaved]).toEqual([null, "Third try", false]);
  });

  it("after Discard nothing counts as unsaved, and the box follows what landed", async () => {
    await lost();
    saver.drop();
    expect([saver.box, saver.idle]).toEqual(["Old text", true]);
    put("First try");
    await saver.read();
    expect([saver.box, saver.unsaved, saver.theirs]).toEqual(["First try", false, null]);
  });
});

describe("two screens", () => {
  it("a post changed elsewhere stops the writes; Use mine saves over it", async () => {
    put("From the other screen");
    saver.type("Mine");
    await tick(AUTOSAVE_MS);
    expect([saver.theirs, saver.box, server.text]).toEqual([{ text: "From the other screen", rev: "rev2", auto: false }, "Mine", "From the other screen"]);
    saver.type("Mine, longer");
    await tick(AUTOSAVE_MS * 2);
    expect([writes().length, await saver.flush()]).toEqual([1, false]);
    expect(await saver.useMine()).toBe(true);
    expect([server.text, saver.theirs]).toEqual(["Mine, longer", null]);
  });

  it("Load the other keeps what was typed while it was read, and the question", async () => {
    saver.type("Mine");
    put("Theirs");
    await saver.read();
    const loading = saver.loadTheirs();
    saver.type("Mine, longer");
    expect(await loading).toBeNull();
    expect([saver.box, saver.theirs?.text]).toEqual(["Mine, longer", "Theirs"]);
  });

  it("Load the other reads it fresh", async () => {
    saver.type("Mine");
    put("First", "auto");
    await saver.read();
    expect(saver.theirs?.auto).toBe(true);
    await tick(AUTOSAVE_MS * 2); // the pause that was running saves nothing over it
    put("Second");
    await saver.loadTheirs();
    expect([saver.box, saver.unsaved, server.text]).toEqual(["Second", false, "Second"]);
  });

  it("a read that a write overtook does not bring the old text back", async () => {
    let answer: (value: unknown) => void = () => undefined;
    const old = { id: "p1", state: "planned", topic: null, draft: { text: "Old text", topic: null, by: "auto", edited: false }, draft_rev: "rev1" };
    request.mockImplementationOnce(() => new Promise((r) => (answer = r)));
    const late = saver.read();
    saver.type("New text");
    await saver.flush();
    answer({ ok: true, status: 200, body: old });
    expect([(await late).draft?.text, saver.box, saver.theirs]).toEqual(["New text", "New text", null]);
  });
});

it("a hidden page saves what was typed at once", async () => {
  saver.type("Going away");
  window.dispatchEvent(new Event("pagehide"));
  await tick();
  expect(server.text).toBe("Going away");
  saver.type("Going away again");
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
  document.dispatchEvent(new Event("visibilitychange"));
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
  await tick();
  expect(server.text).toBe("Going away again");
});
