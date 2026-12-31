// The Social tab's four week calendar (2026-12-21). Invented data.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import css from "../src/style.css?raw";
import { type CalendarState, createCalendar, DAY_MAX } from "../src/social/calendar";

const NOW = Date.parse("2026-12-21T18:00:00Z");
const post = (id: string, due: string, over: Record<string, unknown> = {}) => ({ id, kind: "short", platform: "linkedin", channel: "ae", due, state: "planned", title: `Post ${id}`, ...over });
const stream = (key: string, guest: string | null, state: string, open: string[] = []) => ({ key, channel: key.slice(0, 2), date: key.slice(3), weekday: "Thu", start: null, days: 17, guest, title: null, state, steps: [], open });

function state(over: Partial<CalendarState> = {}, viewOver: Record<string, unknown> = {}): CalendarState {
  return {
    sources: {
      view: {
        rules: { tz: "America/Los_Angeles", gap_days: 7 },
        score: { week_posted: 1, week_target: 3 },
        gaps: { ae: { upload_gap: false }, hc: { upload_gap: true } },
        uploads_meta: {},
        slots: [post("a", "2026-12-21T14:00:00Z"), post("yt", "2026-12-22T17:00:00Z", { platform: "yt_community" })],
        ...viewOver,
      },
      streams: { slots: [stream("ae-2027-01-07", "Ada", "booked", ["content"]), stream("hc-2027-01-08", null, "no_guest"), stream("ae-2027-01-14", "Grace", "booked")] },
      shorts: null,
      reviews: null,
    } as never,
    now: NOW, filter: "all", agenda: false, onePane: false, scoreFailed: false, note: null, openId: null, canPost: true,
    ...over,
  };
}

describe("social calendar", () => {
  let root: HTMLElement;
  const hooks = { open: vi.fn(), fillGap: vi.fn(), setFilter: vi.fn() };
  let cal: ReturnType<typeof createCalendar>;
  const q = (sel: string) => root.querySelector<HTMLElement>(sel)!;
  beforeEach(() => {
    vi.clearAllMocks();
    root = document.createElement("div");
    cal = createCalendar(root, hooks);
  });

  it("shows four weeks, one line per item, and colours late posts and streams by their state", () => {
    cal.draw(state());
    expect(q(".st-range").textContent).toBe("Dec 21 to Jan 17");
    expect(root.querySelectorAll(".st-day")).toHaveLength(28);
    expect(q('[data-open="post:a"]').className).toContain("tone-late");
    expect(q('[data-open="post:yt"]').className).toContain("kind-community");
    expect(["stream:ae-2027-01-07", "stream:hc-2027-01-08", "stream:ae-2027-01-14"].map((id) => q(`[data-open="${id}"]`).textContent)).toEqual(["Ada, 1 open", "No guest", "Grace"]);
    q('[data-open="post:yt"]').click();
    expect(hooks.open.mock.calls[0]![0].ref).toEqual({ type: "post", slotId: "yt" });
  });

  it("warns about a channel with nothing scheduled, for the chosen channel, and opens New post", () => {
    cal.draw(state());
    expect(q(".st-gapw b").textContent).toBe("HC has nothing Dec 22 to 28");
    q(".st-fill").click();
    expect(hooks.fillGap.mock.calls[0]![0].channel).toBe("hc");
    cal.draw(state({ filter: "ae" }));
    expect(root.querySelector(".st-gapw")).toBeNull();
    cal.draw(state({ now: Date.parse("2026-12-28T18:00:00Z") }));
    expect(q(".st-gapw b").textContent).toBe("HC has nothing Dec 29 to Jan 4");
  });

  it("shows this week's count, and a dash when the posts could not be read", () => {
    cal.draw(state());
    expect(q(".st-weekn").textContent).toBe("This week 1 LinkedIn post, target 3");
    cal.draw(state({ scoreFailed: true }));
    expect(q(".st-weekn").textContent).not.toContain("1 LinkedIn");
  });

  it("says when the list is cut, and that weeks before last Monday are not listed", () => {
    const cut = () => (q(".st-cal-cut").hidden ? null : q(".st-cal-cut").textContent);
    cal.draw(state());
    expect(cut()).toBeNull();
    cal.draw(state({}, { truncated: true }));
    expect(cut()).toBe("The list is cut to fit: some finished posts are not shown.");
    q('[data-open="cal:prev"]').click();
    expect(cut()).toBe("Finished posts before Dec 14 are not listed here. Stats counts them. The list is cut to fit: some finished posts are not shown.");
  });

  it("an own post's chip starts with its words; its name says whose it is", () => {
    cal.draw(state({}, { slots: [post("own", "2026-12-23T17:00:00Z", { kind: "own", title: null, draft_preview: "Kettles sing" })] }));
    const chip = q('[data-open="post:own"]');
    expect([chip.querySelector(".st-chip-t")!.textContent, chip.getAttribute("aria-label")]).toEqual(["Kettles sing", expect.stringContaining("Your post: Kettles sing")]);
  });

  it("says a failed read left the last answer on screen, with Retry, and drops the line when a read works", () => {
    const retry = vi.fn(async () => undefined);
    cal.draw(state({ heldRetry: retry }));
    const line = q(".st-cal-held");
    expect(line?.textContent).toContain("Could not refresh. Showing the last answer.");
    (line!.querySelector("button") as HTMLElement).click();
    expect(retry).toHaveBeenCalledTimes(1);
    cal.draw(state({ heldRetry: null }));
    expect(q(".st-cal-held")).toBeNull();
  });

  it("gives the held line's Retry a data-open so focus can come back to it", () => {
    cal.draw(state({ heldRetry: async () => undefined }));
    expect(q(".st-cal-held button").dataset.open).toBe("retry:calendar");
  });

  describe("held line, computed with the real stylesheet", () => {
    let style: HTMLStyleElement;
    let frame: HTMLElement;
    beforeEach(() => {
      style = document.createElement("style");
      style.textContent = css;
      document.head.append(style);
      frame = document.createElement("div");
      frame.className = "st";
      document.body.append(frame);
      // The list's own held line, drawn by the same helper, sits beside the calendar.
      frame.append(root);
    });
    afterEach(() => {
      style.remove();
      frame.remove();
    });
    const shown = (mode: string): string => {
      frame.dataset.mode = mode;
      cal.draw(state({ heldRetry: async () => undefined }));
      return getComputedStyle(q(".st-cal-held")).display;
    };
    it("is hidden where the list is beside the calendar (wide and mid)", () => {
      expect(shown("wide")).toBe("none");
      expect(shown("mid")).toBe("none");
    });
    it("shows in one pane (narrow and phone)", () => {
      expect(shown("narrow")).toBe("flex");
      expect(shown("phone")).toBe("flex");
    });
  });

  it("pages by four weeks and comes back with Today", () => {
    cal.draw(state());
    expect(q(".st-today").hidden).toBe(true);
    q('[data-open="cal:next"]').click();
    expect(q(".st-range").textContent).toBe("Jan 18 to Feb 14");
    q(".st-today").click();
    expect(q(".st-range").textContent).toBe("Dec 21 to Jan 17");
  });

  it("folds a full day behind +n more", () => {
    const slots = Array.from({ length: DAY_MAX + 2 }, (_, i) => post(`n${i}`, `2026-12-23T1${i}:00:00Z`));
    cal.draw(state({}, { slots }));
    const day = () => q('[aria-label="Wed Dec 23"]');
    expect(day().querySelectorAll(".st-chip")).toHaveLength(DAY_MAX - 1);
    expect(day().querySelector(".st-day-more")?.textContent).toBe("+3 more");
    day().querySelector<HTMLElement>(".st-day-more")!.click();
    expect(day().querySelectorAll(".st-chip")).toHaveLength(DAY_MAX + 2);
  });

  it("widens a weekend day that holds an item in the weeks shown, and only that day", () => {
    const wide = () => ["has-sat", "has-sun"].map((name) => q(".st-grid").classList.contains(name));
    cal.draw(state());
    expect(wide()).toEqual([false, false]);
    const slots = [post("sun", "2027-01-10T18:00:00Z", { channel: "hc" })];
    cal.draw(state({}, { slots }));
    expect(wide()).toEqual([false, true]);
    cal.draw(state({ filter: "ae" }, { slots }));
    expect(wide()).toEqual([false, false]);
    cal.draw(state({}, { slots }));
    q('[data-open="cal:next"]').click();
    expect(wide()).toEqual([false, false]);
  });

  it("tells a posted post from a skipped one, in the drawing and in the name", () => {
    cal.draw(state({}, { slots: [post("done", "2026-12-21T14:00:00Z", { state: "posted" }), post("no", "2026-12-21T15:00:00Z", { state: "skipped" })] }));
    const look = (id: string) => { const n = q(`[data-open="post:${id}"]`); return [!!n.querySelector(".pr-check"), n.classList.contains("is-skipped"), n.getAttribute("aria-label")]; };
    expect(look("done")).toEqual([true, false, "LinkedIn post, posted: Short: Post done. Open"]);
    expect(look("no")).toEqual([false, true, "LinkedIn post, skipped: Short: Post no. Open"]);
  });

  it("shows the channel switch only while the list is hidden", () => {
    cal.draw(state());
    expect(root.querySelector(".st-seg")).toBeNull();
    cal.draw(state({ onePane: true, filter: "ae" }));
    expect([...root.querySelectorAll(".st-seg-b")].map((b) => `${b.textContent} ${b.getAttribute("aria-pressed")}`)).toEqual(["Both false", "AE true", "HC false"]);
    q('[data-open="filter:hc"]').click();
    expect(hooks.setFilter).toHaveBeenCalledWith("hc");
  });

  it("is an agenda from today on a phone", () => {
    cal.draw(state({ agenda: true }));
    expect(root.querySelector(".st-day")).toBeNull();
    expect([...root.querySelectorAll(".st-ag-h")].map((n) => n.textContent)).toEqual(["Today, Mon Dec 21", "Tue Dec 22", "Thu Jan 7", "Fri Jan 8", "Thu Jan 14"]);
  });
});
