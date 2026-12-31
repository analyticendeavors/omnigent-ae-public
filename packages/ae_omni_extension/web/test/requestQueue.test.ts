import { ExtensionApiError, type ExtensionServerRequest } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BACKGROUND_LIMIT, BUSY_RETRY_MS, CLICK_WINDOW_MS, createRequestQueue, PERSON_LIMIT } from "../src/requestQueue";

type Resp = { status: number; ok: boolean; body: unknown };
const ok = (body: unknown = null): Resp => ({ status: 200, ok: true, body });

/** A fake SDK request that holds each call open until the test settles it. */
function fake() {
  const calls: { options: ExtensionServerRequest; resolve: (r: Resp) => void; reject: (e: unknown) => void }[] = [];
  const send = (options: ExtensionServerRequest) =>
    new Promise<Resp>((resolve, reject) => {
      calls.push({ options, resolve, reject });
    });
  return { calls, send };
}
const get = (path: string): ExtensionServerRequest => ({ method: "GET", path });
const quiet = (p: Promise<unknown>) => void p.catch(() => undefined);
const flush = () => vi.advanceTimersByTimeAsync(0);

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(Date.parse("2026-12-21T12:00:00Z"));
});
afterEach(() => {
  vi.useRealTimers();
});

describe("requestQueue", () => {
  it("lets background reads use 20 slots and queues the rest in order", async () => {
    const f = fake();
    const q = createRequestQueue(f.send);
    for (let i = 0; i < 25; i++) quiet(q.request(get(`/v1/ae/r${i}`)));
    await flush();
    expect(f.calls).toHaveLength(BACKGROUND_LIMIT);
    f.calls[0].resolve(ok());
    f.calls[1].resolve(ok());
    await flush();
    expect(f.calls.slice(20).map((c) => c.options.path)).toEqual(["/v1/ae/r20", "/v1/ae/r21"]);
    q.dispose();
  });

  it("lets a POST use slots up to 28 and goes ahead of waiting reads", async () => {
    const f = fake();
    const q = createRequestQueue(f.send);
    for (let i = 0; i < 25; i++) quiet(q.request(get(`/v1/ae/r${i}`)));
    for (let i = 0; i < 10; i++) quiet(q.request({ method: "POST", path: `/v1/ae/p${i}` }));
    await flush();
    expect(f.calls).toHaveLength(PERSON_LIMIT);
    expect(f.calls.slice(20).every((c) => c.options.method === "POST")).toBe(true);
    q.dispose();
  });

  it("treats a GET sent right after a click as a person's, and not after the window", async () => {
    const f = fake();
    const q = createRequestQueue(f.send);
    for (let i = 0; i < 20; i++) quiet(q.request(get(`/v1/ae/bg${i}`)));
    document.dispatchEvent(new Event("pointerdown"));
    quiet(q.request(get("/v1/ae/click")));
    await flush();
    expect(f.calls.at(-1)?.options.path).toBe("/v1/ae/click");
    expect(f.calls).toHaveLength(21);
    await vi.advanceTimersByTimeAsync(CLICK_WINDOW_MS + 1);
    quiet(q.request(get("/v1/ae/late")));
    await flush();
    expect(f.calls).toHaveLength(21);
    q.dispose();
  });

  it("retries a Busy GET once and never a POST", async () => {
    const f = fake();
    const q = createRequestQueue(f.send);
    const g = q.request(get("/v1/ae/a"));
    const p = q.request({ method: "POST", path: "/v1/ae/b", body: { x: 1 } });
    p.catch(() => undefined);
    await flush();
    f.calls[0].reject(new ExtensionApiError("Busy", "Too many extension host requests"));
    f.calls[1].reject(new ExtensionApiError("Busy", "Too many extension host requests"));
    await vi.advanceTimersByTimeAsync(BUSY_RETRY_MS);
    expect(f.calls).toHaveLength(3);
    expect(f.calls[2].options.path).toBe("/v1/ae/a");
    f.calls[2].reject(new ExtensionApiError("Busy", "again"));
    await expect(g).rejects.toMatchObject({ code: "Busy" });
    await expect(p).rejects.toMatchObject({ code: "Busy" });
    await vi.advanceTimersByTimeAsync(BUSY_RETRY_MS * 3);
    expect(f.calls).toHaveLength(3);
    q.dispose();
  });

  it("passes results, errors and the request object through unchanged", async () => {
    const f = fake();
    const q = createRequestQueue(f.send);
    const options: ExtensionServerRequest = { method: "PATCH", path: "/v1/sessions/s1", body: { labels: { "ae.x": "1" } } };
    const a = q.request(options);
    const b = q.request(get("/v1/ae/bad"));
    await flush();
    expect(f.calls[0].options).toBe(options);
    const answer = ok({ n: 1 });
    f.calls[0].resolve(answer);
    const failure = new ExtensionApiError("Timeout", "Host method server.request timed out");
    f.calls[1].reject(failure);
    await expect(a).resolves.toBe(answer);
    await expect(b).rejects.toBe(failure);
    q.dispose();
  });

  it("adds both click listeners with capture and removes both of them with the same capture on dispose", () => {
    const add = vi.spyOn(document, "addEventListener");
    const remove = vi.spyOn(document, "removeEventListener");
    const q = createRequestQueue(fake().send);
    const added = add.mock.calls.filter(([name]) => name === "pointerdown" || name === "keydown");
    expect(added.map(([name]) => name).sort()).toEqual(["keydown", "pointerdown"]);
    expect(added.every(([, , options]) => options === true)).toBe(true);
    q.dispose();
    for (const [name, callback, options] of added) {
      expect(remove).toHaveBeenCalledWith(name, callback, options);
    }
    add.mockRestore();
    remove.mockRestore();
  });

  it("drops waiting requests on dispose and leaves no timer or listener", async () => {
    const f = fake();
    const q = createRequestQueue(f.send);
    const busy = q.request(get("/v1/ae/busy"));
    quiet(busy);
    for (let i = 0; i < 19; i++) quiet(q.request(get(`/v1/ae/r${i}`)));
    await flush();
    f.calls[0].reject(new ExtensionApiError("Busy", "x"));
    await flush();
    // The Busy GET sits on its retry timer; take the free slot, then queue one more behind it.
    expect(vi.getTimerCount()).toBe(1);
    quiet(q.request(get("/v1/ae/fill")));
    const queued = q.request(get("/v1/ae/waiting"));
    quiet(queued);
    await flush();
    q.dispose();
    await expect(queued).rejects.toMatchObject({ code: "Cancelled" });
    await expect(busy).rejects.toMatchObject({ code: "Cancelled" });
    expect(vi.getTimerCount()).toBe(0);
    await expect(q.request(get("/v1/ae/after"))).rejects.toMatchObject({ code: "Cancelled" });
    const before = f.calls.length;
    document.dispatchEvent(new Event("pointerdown"));
    expect(f.calls).toHaveLength(before);
    // A second queue starts empty.
    const g = fake();
    const q2 = createRequestQueue(g.send);
    quiet(q2.request(get("/v1/ae/new")));
    await flush();
    expect(g.calls).toHaveLength(1);
    q2.dispose();
  });
});
