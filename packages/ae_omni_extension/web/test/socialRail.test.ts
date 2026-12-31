// The Social tab's left list (2026-12-21): one status and at most five open items per heading. Invented data.
import { describe, expect, it, vi } from "vitest";
import { type RailSources, railGroups } from "../src/social/model";
import { drawRail, type RailState } from "../src/social/rail";
import { overdueCount } from "../src/socialWords";

const NOW = Date.parse("2026-12-21T18:00:00Z"); // Monday, 10:00 in Los Angeles
const post = (id: string, due: string, channel: string | null = "ae") => ({ id, kind: "short", platform: "linkedin", channel, due, state: "planned", title: `Post ${id}` });
const stream = (key: string, days: number, guest: string | null, state: string, open: string[] = []) => ({ key, channel: key.slice(0, 2), date: key.slice(3), weekday: "Thu", start: null, days, guest, title: null, state, steps: [], open });

function sources(over: Record<string, unknown> = {}, viewOver: Record<string, unknown> = {}): RailSources {
  return {
    view: {
      rules: { tz: "America/Los_Angeles", gap_days: 7 },
      score: { on_time_pct: 21, unposted_total: 0 },
      slots: [post("today", "2026-12-21T23:30:00Z", "hc"), post("sun", "2026-12-20T17:00:00Z"), post("six", "2026-12-21T14:00:00Z", "hc"), post("later", "2026-12-23T17:00:00Z")],
      ...viewOver,
    },
    streams: { slots: [stream("ae-2027-01-07", 17, "Ada", "booked", ["content", "host"]), stream("hc-2027-01-08", 18, null, "no_guest"), stream("ae-2027-02-04", 45, null, "no_guest")] },
    shorts: { counts: { ready: 1 }, episodes: [{ id: "e1", channel: "hc", title: "Episode", publish_at: null, public: true, shorts: [{ id: "s1", title: "A Short", status: "ready" }, { id: "s2", title: "Done", status: "linked" }] }] },
    reviews: null,
    comments: { items: [], counts: {}, checked_at: { ae: null, hc: null }, month: {} },
    errors: { social: null, streams: null, shorts: null, comments: null },
    ...over,
  } as unknown as RailSources;
}
const of = (s: RailSources, place: string, filter: "all" | "ae" | "hc" = "all") => railGroups(s, NOW, filter).find((g) => g.place === place)!;
const lines = (s: RailSources, place: string, filter: "all" | "ae" | "hc" = "all") => of(s, place, filter).items.map((i) => `${i.title} | ${i.when} | ${i.tone}`);

describe("social left list, what it says", () => {
  it("lists late posts first, then what is due today, and nothing later", () => {
    expect(lines(sources(), "posts")).toEqual(["Post sun | Sun | late", "Post six | 6 AM | late", "Post today | 3:30 PM | due"]);
    expect(of(sources(), "posts").status).toBe("2 late");
    expect(of(sources({}, { slots: [post("today", "2026-12-21T23:30:00Z")] }), "posts")).toMatchObject({ status: "1 today", tone: "due" });
    expect(of(sources({}, { slots: [] }), "posts")).toMatchObject({ status: "none late", tone: "ok" });
  });

  it("counts the late rows it shows, whatever an older read of the server says", () => {
    const s = sources({}, { late: { total: 1, ae: 1, hc: 0 } });
    expect(of(s, "posts").status).toBe("2 late");
    expect(overdueCount(sources({}, { slots: [{ ...post("none", "2026-12-20T17:00:00Z"), channel: null }] }).view!, NOW, "hc")).toBe(1);
  });

  it("shows the server's late count when the list was cut, and counts the rest as more", () => {
    const s = sources({}, { truncated: true, late: { total: 12, ae: 9, hc: 3 } });
    expect(of(s, "posts")).toMatchObject({ status: "12 late", more: 10 }); // 12 late and 1 today, 3 listed
    expect(of(s, "posts", "hc").status).toBe("3 late");
    expect(overdueCount(s.view!, NOW)).toBe(12);
    // A late post with no channel lists under AE and under HC, so both numbers hold it.
    const none = sources({}, { truncated: true, late: { total: 13, ae: 9, hc: 3 } });
    expect(["all", "ae", "hc"].map((f) => overdueCount(none.view!, NOW, f as "all"))).toEqual([13, 10, 4]);
    expect(overdueCount(sources().view!, NOW, "hc")).toBe(1); // an older server: counted here
  });

  it("lists five items and says how many are left", () => {
    const slots = Array.from({ length: 8 }, (_, i) => post(`n${i}`, `2026-12-20T1${i}:00:00Z`));
    expect(of(sources({}, { slots }), "posts")).toMatchObject({ more: 3 });
    expect(of(sources({}, { slots }), "posts").items).toHaveLength(5);
  });

  it("names streams that need a guest or have open work within three weeks", () => {
    expect(lines(sources(), "streams")).toEqual(["Jan 8 | no guest | late", "Jan 7, Ada | 2 open | due"]);
    expect(of(sources(), "streams").status).toBe("2 need you");
  });

  it("lists Shorts to link and Shorts to review", () => {
    expect(lines(sources(), "shorts")).toEqual(["A Short | link | due"]);
    expect(of(sources(), "shorts").status).toBe("1 ready");
    const row = { video: "v1", channel: "ae", title: "A stream", made_at: "", clips: 4, approved: 1, state: "refused", last_reply: "c2: fix", note: null };
    expect(lines(sources({ reviews: [row] }), "shorts")).toEqual(["A stream | refused | late", "A Short | link | due"]);
  });

  it("says how many Shorts wait for their episode, and all linked only when none does", () => {
    const shorts = (status: string) => ({ counts: { ready: 0, waiting: status === "waiting" ? 10 : 0 }, episodes: [{ id: "e1", channel: "hc", title: "Episode", publish_at: null, public: false, shorts: [{ id: "s1", title: "A Short", status }] }] });
    expect(of(sources({ shorts: shorts("waiting") }), "shorts")).toMatchObject({ status: "10 waiting", tone: "muted", items: [] });
    expect(of(sources({ shorts: shorts("waiting") }), "shorts", "hc").status).toBe("1 waiting"); // no count per channel from the server
    expect(of(sources({ shorts: shorts("waiting") }), "shorts", "ae").status).toBe("all linked");
    expect(of(sources({ shorts: shorts("linked") }), "shorts")).toMatchObject({ status: "all linked", tone: "ok" });
  });

  it("lists every Shorts review, and caps only the Shorts to link", () => {
    const reviews = Array.from({ length: 7 }, (_, i) => ({ video: `v${i}`, channel: "ae", title: `Stream ${i}`, made_at: "", clips: 4, approved: 1, state: "reviewing", last_reply: null, note: null }));
    const shorts = Array.from({ length: 6 }, (_, i) => ({ id: `s${i}`, title: `Short ${i}`, status: "ready" }));
    const g = of(sources({ reviews, shorts: { counts: { ready: 6 }, episodes: [{ id: "e1", channel: "ae", title: "Episode", publish_at: null, public: true, shorts }] } }), "shorts");
    expect([g.items.filter((i) => i.ref.type === "review").length, g.items.length, g.more, g.status]).toEqual([7, 12, 1, "13 need you"]);
  });

  it("leaves out the noise that Comments hides", () => {
    const c = (id: string, kind: string) => ({ id, kind, channel: "ae", state: "open", text: `Invented ${id}`, author: "Nobody", video_title: "A video" });
    const comments = { items: [c("c1", "question"), c("c2", "noise")], counts: { question: 1, noise: 1 }, to_reply: 2, checked_at: { ae: null, hc: null }, month: {} };
    expect(of(sources({ comments }), "comments")).toMatchObject({ status: "1 to reply", more: 0, items: [{ id: "comment:c1" }] });
    expect(of(sources({ comments: { ...comments, items: [c("c2", "noise")], to_reply: 1 } }), "comments")).toMatchObject({ status: "all answered", items: [] });
  });

  it("keeps the last answer's rows and status after a failed refresh, with one quiet line per read", () => {
    const comments = { items: [{ id: "c1", kind: "question", channel: "ae", state: "open", text: "Invented", author: "Nobody", video_title: "A video" }], counts: { question: 1 }, to_reply: 1, checked_at: { ae: null, hc: null }, month: {} };
    const good = railGroups(sources({ comments }), NOW, "all");
    const x = new Error("x");
    const after = railGroups(sources({ comments, errors: { social: x, streams: x, shorts: x, comments: x } }), NOW, "all");
    expect(after.map((g) => [g.status, g.tone, g.items, g.more])).toEqual(good.map((g) => [g.status, g.tone, g.items, g.more]));
    const line = "Could not refresh. Showing the last answer.";
    expect(after.map((g) => g.error)).toEqual([line, line, line, line, null]); // Stats is the posts' read
    expect(after.slice(0, 4).every((g) => g.held)).toBe(true);
  });

  it("says a failed or missing read instead of an old number", () => {
    const s = sources({ view: null, streams: null, errors: { social: new Error("x"), streams: null, shorts: null, comments: null } });
    expect(of(s, "posts")).toMatchObject({ status: "not read", error: "The posts could not be read." });
    expect(of(s, "stats").status).toBe("not read");
    expect(of(s, "streams").status).toBe("reading");
  });

  it("puts Post late on the Stats status only when there is one", () => {
    expect(of(sources(), "stats").status).toBe("on time 21%");
    expect(of(sources({}, { score: { on_time_pct: 21, unposted_total: 2 } }), "stats").status).toBe("2 to post late");
  });
});

describe("social left list, drawn", () => {
  it("marks the open place and item, opens both, retries a failed read and has no post buttons", () => {
    const node = document.createElement("nav");
    const hooks = { newPost: vi.fn(), setFilter: vi.fn(), openPlace: vi.fn(), retry: vi.fn() };
    const s = sources({ errors: { social: null, streams: new Error("x"), shorts: null, comments: null } });
    const state: RailState = { groups: railGroups(s, NOW, "all"), filter: "all", place: "posts", writing: false, openId: "stream:hc-2027-01-08", banner: null, ready: true };
    drawRail(node, state, hooks);
    expect(node.querySelector('[aria-current="page"]')?.textContent).toContain("Posts");
    expect(node.querySelector<HTMLElement>('[aria-current="true"]')?.dataset.open).toBe("stream:hc-2027-01-08");
    const at = (id: string) => node.querySelector<HTMLElement>(`[data-open="${id}"]`)!;
    at("post:sun").click();
    expect(hooks.openPlace).toHaveBeenLastCalledWith("posts", { type: "post", slotId: "sun" }, at("post:sun"));
    at("retry:streams").click();
    expect(hooks.retry).toHaveBeenCalledWith("streams");
    expect(at("post:sun").title).toContain("Post sun");
    expect([...node.querySelectorAll("button")].map((b) => b.textContent)).not.toEqual(expect.arrayContaining(["Posted"]));
    expect(node.lastElementChild?.textContent).toBe("Settings");
  });
});
