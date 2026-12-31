// The streams site's page (2026-12-11, Social tab PR 5): the adapter's same-origin calls, the header the
// server asks of every write, a 401 sending the browser to sign in, links opened with no opener, and guest
// text drawn as text. Names here are invented.
import { afterEach, describe, expect, it, vi } from "vitest";

import { LOGIN, LOGOUT, streamsAdapter, StreamsError } from "../src/streams/adapter";
import { startStreamsPage, type StreamsPage } from "../src/streamsSite";

// The server's own 401 body (streams_site._member refusal), so the page is tested against it.
const SIGN_IN = { error: { code: "sign_in", message: "Sign in to see the schedule." } };

const EVIL = '<img src=x onerror="alert(1)"><b>Bold</b>';

function slot(key: string, guest: string | null) {
  return {
    key,
    channel: key.slice(0, 2),
    date: key.slice(3),
    weekday: "Thu",
    start: "9:30 AM PT",
    days: 7,
    guest,
    title: guest ? "Lakehouse basics" : null,
    state: guest ? "booked" : "no_guest",
    dim: false,
    steps: ["guest", "content", "test", "event", "host", "promo", "wrapup"].map((id) => ({ id, label: id, status: "todo" })),
    next: "Content in",
  };
}

const SCHEDULE = {
  read_at: "2026-12-10T17:00:00Z",
  stale: false,
  error: null,
  slots: [slot("ae-2026-12-17", EVIL), slot("hc-2026-12-18", "Sam Sample")],
  viewer: "co-host@example.com",
};

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const settle = async () => {
  for (let i = 0; i < 6; i++) await new Promise((resolve) => setTimeout(resolve, 0));
};

let page: StreamsPage | null = null;
afterEach(() => {
  page?.stop();
  page = null;
  document.body.replaceChildren();
});

describe("streams adapter", () => {
  it("reads same-origin with the streams header and no site link", async () => {
    const fetcher = vi.fn(async () => json(200, { ...SCHEDULE, site_url: "https://streams.example.test/" }));
    const viewer = vi.fn();
    const adapter = streamsAdapter({ fetch: fetcher, go: vi.fn(), onViewer: viewer });
    const answer = await adapter.list();
    expect(fetcher).toHaveBeenCalledTimes(1);
    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/ae-streams/api/schedule");
    expect(init.credentials).toBe("same-origin");
    expect(new Headers(init.headers).get("X-AE-Streams")).toBe("1");
    expect(viewer).toHaveBeenCalledWith("co-host@example.com");
    expect((answer as { site_url: unknown }).site_url).toBeNull();
  });

  it("posts a tick as JSON with the header", async () => {
    const fetcher = vi.fn(async () => json(200, { key: "ae-2026-12-17" }));
    const adapter = streamsAdapter({ fetch: fetcher, go: vi.fn() });
    await adapter.set("ae-2026-12-17", "adRun", true);
    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/ae-streams/api/slot");
    expect(init.method).toBe("POST");
    const headers = new Headers(init.headers);
    expect(headers.get("X-AE-Streams")).toBe("1");
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(JSON.parse(init.body as string)).toEqual({ key: "ae-2026-12-17", field: "adRun", value: true });
  });

  it("sends the browser to sign in on a 401", async () => {
    const go = vi.fn();
    const adapter = streamsAdapter({ fetch: vi.fn(async () => json(401, SIGN_IN)), go });
    await expect(adapter.list()).rejects.toBeInstanceOf(StreamsError);
    expect(go).toHaveBeenCalledWith(LOGIN);
  });

  it("says the server's refusal in its own words", async () => {
    const adapter = streamsAdapter({ fetch: vi.fn(async () => json(403, { error: { code: "forbidden", message: "Refused." } })), go: vi.fn() });
    const failure = await adapter.slot("ae-2026-12-17").catch((error: unknown) => error);
    expect(adapter.describe(failure)).toBe("Refused.");
  });

  it("opens links in a new tab with no opener and no referrer", async () => {
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    const adapter = streamsAdapter({ fetch: vi.fn(), go: vi.fn() });
    await adapter.open("https://www.youtube.com/watch?v=abc123DEF45");
    expect(open).toHaveBeenCalledWith("https://www.youtube.com/watch?v=abc123DEF45", "_blank", "noopener,noreferrer");
    open.mockRestore();
  });
});

describe("streams page", () => {
  it("draws a guest name with markup as text, with the signed-in login and Sign out", async () => {
    const root = document.createElement("div");
    document.body.appendChild(root);
    const answer = async (url: string | URL | Request) => {
      if (String(url) === "/ae-streams/api/schedule") return json(200, SCHEDULE);
      return json(404, { error: { code: "not_found", message: "Not found." } });
    };
    page = startStreamsPage(root, { fetch: vi.fn(answer) as unknown as typeof fetch, go: vi.fn() });
    await settle();
    expect(root.querySelector("img")).toBeNull();
    expect([...root.querySelectorAll("b")].some((b) => b.textContent === "Bold")).toBe(false);
    expect(root.textContent).toContain(EVIL);
    expect(root.textContent).toContain("Sam Sample");
    expect(root.querySelector(".st-who")?.textContent).toBe("co-host@example.com");
    const out = root.querySelector<HTMLAnchorElement>(".st-out");
    expect(out?.getAttribute("href")).toBe(LOGOUT);
    // The Admin Center's copy button has nothing to copy here.
    expect(root.querySelector<HTMLButtonElement>(".ls-copylink")).toBeNull();
    for (const link of root.querySelectorAll<HTMLAnchorElement>("a[target=_blank]")) {
      expect(link.rel).toBe("noopener noreferrer");
    }
  });

  it("shows the Shorts list for a malformed hash and marks the current tab", async () => {
    const root = document.createElement("div");
    document.body.appendChild(root);
    const fetched: string[] = [];
    const answer = async (url: string | URL | Request) => {
      fetched.push(String(url));
      if (String(url) === "/ae-streams/api/schedule") return json(200, SCHEDULE);
      if (String(url) === "/ae-streams/api/shorts") return json(200, { streams: [] });
      return json(404, { error: { code: "not_found", message: "Not found." } });
    };
    location.hash = "#shorts/%E0%A4%A";
    page = startStreamsPage(root, { fetch: vi.fn(answer) as unknown as typeof fetch, go: vi.fn() });
    await settle();
    expect(fetched).toContain("/ae-streams/api/shorts");
    const current = [...root.querySelectorAll(".st-tabs [aria-current]")];
    expect(current.map((node) => [node.textContent, node.getAttribute("aria-current")])).toEqual([["Shorts review", "page"]]);
    location.hash = "";
    root.remove();
  });

  it("reads a stream as off while the review is off on the server", async () => {
    const { streamsReviewAdapter } = await import("../src/streams/shortsAdapter");
    const adapter = streamsReviewAdapter({ fetch: vi.fn(async () => json(404, { error: { code: "not_found", message: "Not found." } })) as unknown as typeof fetch, go: vi.fn() });
    expect(await adapter.read("L1u1lLLrd9s")).toEqual({ off: true });
    const unknown = streamsReviewAdapter({ fetch: vi.fn(async () => json(404, { error: { code: "not_found", message: "no such stream under review; reload the list" } })) as unknown as typeof fetch, go: vi.fn() });
    await expect(unknown.read("L1u1lLLrd9s")).rejects.toThrow(/no such stream/);
  });

  it("offers Retry when the schedule cannot be read, and shows it once the read works", async () => {
    const root = document.createElement("div");
    let broken = true;
    const answer = async (url: string | URL | Request) =>
      String(url) !== "/ae-streams/api/schedule" ? json(404, { error: { code: "not_found", message: "Not found." } }) : broken ? json(503, { error: { code: "down", message: "Try later." } }) : json(200, SCHEDULE);
    page = startStreamsPage(root, { fetch: vi.fn(answer) as unknown as typeof fetch, go: vi.fn() });
    await settle();
    const retry = [...root.querySelectorAll("button")].find((b) => b.textContent === "Retry" && !b.closest("[hidden]"));
    expect(retry).toBeDefined();
    broken = false;
    retry!.click();
    await settle();
    expect(root.querySelectorAll(".ls-row")).toHaveLength(2);
  });

  it("says once that the schedule is off, and gets its own line back when it is on again", async () => {
    const root = document.createElement("div");
    let off = true;
    const answer = async (url: string | URL | Request) =>
      String(url) !== "/ae-streams/api/schedule" ? json(404, { error: { code: "not_found", message: "Not found." } }) : json(200, off ? { off: true } : SCHEDULE);
    page = startStreamsPage(root, { fetch: vi.fn(answer) as unknown as typeof fetch, go: vi.fn() });
    await settle();
    expect([root.querySelector(".st-sub")!.textContent, root.querySelector(".ls")!.textContent]).toEqual(["", "StreamsThe schedule is not set up on the box yet."]);
    off = false;
    await page.refresh();
    await settle();
    expect(root.querySelector(".st-sub")!.textContent).toContain("HC Fridays");
    expect(root.querySelectorAll(".ls-row")).toHaveLength(2);
  });

  it("keeps a row a save changed when the next refresh fails", async () => {
    const root = document.createElement("div");
    let broken = false;
    let saved = false;
    const row = slot("hc-2026-12-18", "Sam Sample");
    const skipped = { ...row, state: "skipped", dim: true, fields: { skip: { value: true, source: "override", by: "sam.sample@company.example" } } };
    const answer = async (url: string | URL | Request) => {
      const path = String(url);
      if (path === "/ae-streams/api/schedule") return broken ? json(503, { error: { code: "down", message: "Try later." } }) : json(200, { ...SCHEDULE, slots: [row] });
      if (path === "/ae-streams/api/slot") saved = true;
      if (broken) return json(503, { error: { code: "down", message: "Try later." } });
      return json(200, saved ? skipped : { ...row, fields: {} });
    };
    page = startStreamsPage(root, { fetch: vi.fn(answer) as unknown as typeof fetch, go: vi.fn() });
    await settle();
    root.querySelector<HTMLElement>('[aria-label="Skip this stream"]')!.click();
    await settle();
    expect(root.querySelector(".ls-row .ls-w")!.textContent).toBe("Skipped");
    broken = true;
    await page.refresh();
    await settle();
    expect(root.textContent).toContain("Try later.");
    expect(root.querySelector(".ls-row .ls-w")!.textContent).toBe("Skipped");
  });

  it("sends the browser to sign in when the first read is a 401", async () => {
    const go = vi.fn();
    const root = document.createElement("div");
    page = startStreamsPage(root, { fetch: vi.fn(async () => json(401, SIGN_IN)), go });
    await settle();
    expect(go).toHaveBeenCalledWith(LOGIN);
  });
});
