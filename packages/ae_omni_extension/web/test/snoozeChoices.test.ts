// The snooze list's rows and time words (2026-12-15): the plan's shared case table, on the home clock
// America/Los_Angeles, so these match the server's own parametrised test.
import { describe, expect, it } from "vitest";
import { backText, dismissedText, pickInstant, snoozeOptions } from "../src/snoozeChoices";

const TZ = "America/Los_Angeles";
/** A Los Angeles wall time in December (PST, UTC-8) as UTC ms. */
const pst = (iso: string): number => Date.parse(`${iso}-08:00`);
const ids = (now: number) => snoozeOptions(now, TZ).map((r) => r.id);
const hint = (now: number, id: string) => snoozeOptions(now, TZ).find((r) => r.id === id)?.hint;

describe("snoozeOptions", () => {
  it("Tue 09:00 offers every row, labelled as the mockup", () => {
    const rows = snoozeOptions(pst("2026-12-15T09:00:00"), TZ);
    expect(rows.map((r) => [r.id, r.label, r.hint, r.sepBefore])).toEqual([
      ["today_1pm", "Later today", "1:00 PM", false],
      ["today_6pm", "Tonight", "6:00 PM", false],
      ["tomorrow_am", "Tomorrow AM", "Wed 9:00 AM", true],
      ["tomorrow_pm", "Tomorrow PM", "Wed 1:00 PM", false],
      ["weekend", "This weekend", "Sat 9:00 AM", false],
      ["next_monday", "Next Monday", "Dec 21, 9:00 AM", false],
      ["next_tuesday", "Next Tuesday", "Dec 22, 9:00 AM", false],
      ["pick", "Pick a date...", "", true],
    ]);
    expect(rows[0].title).toBe("Snooze until 1:00 PM. It comes back sooner if it gets worse.");
  });

  it("the two hour gap is inclusive at 11:00:00 and gone a second later", () => {
    expect(ids(pst("2026-12-15T11:00:00")).slice(0, 2)).toEqual(["today_1pm", "today_6pm"]);
    const late = snoozeOptions(pst("2026-12-15T11:00:01"), TZ);
    expect(late[0]).toMatchObject({ id: "today_6pm", label: "Later today", hint: "6:00 PM" });
    expect(late.filter((r) => r.label === "Tonight")).toEqual([]);
    const evening = snoozeOptions(pst("2026-12-15T16:30:00"), TZ);
    expect(evening[0]).toMatchObject({ id: "tomorrow_am", sepBefore: false });
    expect(evening.map((r) => r.id)).not.toContain("today_1pm");
    expect(evening.map((r) => r.id)).not.toContain("today_6pm");
  });

  it("Monday, Friday and Sunday follow menu.js", () => {
    const mon = pst("2026-12-14T08:00:00");
    expect(hint(mon, "weekend")).toBe("Sat 9:00 AM");
    expect(hint(mon, "next_monday")).toBe("Dec 21, 9:00 AM");
    expect(hint(mon, "next_tuesday")).toBe("Dec 22, 9:00 AM");
    const fri = pst("2026-12-18T08:00:00");
    expect(ids(fri)).not.toContain("weekend");
    expect(hint(fri, "next_monday")).toBe("Dec 21, 9:00 AM");
    const sun = pst("2026-12-20T08:00:00");
    expect(ids(sun)).not.toContain("weekend");
    expect(hint(sun, "next_monday")).toBe("Dec 28, 9:00 AM");
    expect(hint(sun, "next_tuesday")).toBe("Dec 29, 9:00 AM");
  });

  it("Tomorrow AM across the spring-forward night is 9:00 PDT", () => {
    const sat = Date.parse("2027-03-13T20:00:00-08:00");
    expect(hint(sat, "tomorrow_am")).toBe("Sun 9:00 AM");
    expect(pickInstant("2027-03-14", "09:00", TZ, sat)).toMatchObject({ iso: "2027-03-14T16:00:00Z" });
  });
});

describe("time words", () => {
  const now = pst("2026-12-15T09:00:00");
  it("backText: today, a weekday within five days, else the date", () => {
    expect(backText("2026-12-15T21:00:00Z", TZ, now)).toBe("today 1:00 PM");
    expect(backText("2026-12-16T17:00:00Z", TZ, now)).toBe("Wed 9:00 AM");
    expect(backText("2026-12-19T17:00:00Z", TZ, now)).toBe("Sat 9:00 AM");
    expect(backText("2026-12-21T17:00:00Z", TZ, now)).toBe("Mon Dec 21, 9:00 AM");
    expect(backText(undefined, TZ, now)).toBe("");
  });
  it("dismissedText: today, yesterday, a weekday, else the date", () => {
    expect(dismissedText("2026-12-15T16:40:00Z", TZ, now)).toBe("today 8:40 AM");
    expect(dismissedText("2026-12-14T20:00:00Z", TZ, now)).toBe("yesterday");
    expect(dismissedText("2026-12-13T20:00:00Z", TZ, now)).toBe("Sun");
    expect(dismissedText("2026-12-03T20:00:00Z", TZ, now)).toBe("Dec 3");
  });
});

describe("pickInstant", () => {
  const now = pst("2026-12-15T09:00:00");
  it("names the instant on the home clock", () => {
    expect(pickInstant("2026-12-31", "09:00", TZ, now)).toEqual({ iso: "2026-12-31T17:00:00Z", label: "Thu Dec 31, 9:00 AM" });
  });
  it("refuses the past, beyond a year and a bad input", () => {
    expect(pickInstant("2026-12-15", "09:00", TZ, now)).toEqual({ error: "Pick a time at least two minutes from now." });
    expect(pickInstant("2028-01-01", "09:00", TZ, now)).toEqual({ error: "Pick a time within a year." });
    expect(pickInstant("", "09:00", TZ, now)).toEqual({ error: "Choose a date." });
    expect(pickInstant("2026-12-31", "", TZ, now)).toEqual({ error: "Choose a time." });
  });
  it("a DST gap time moves by the skipped hour and the label says the real time", () => {
    const out = pickInstant("2027-03-14", "02:30", TZ, now);
    expect(["Sun Mar 14, 1:30 AM", "Sun Mar 14, 3:30 AM"]).toContain("label" in out ? out.label : out.error);
  });
  it("a DST overlap time keeps its wall time in the label", () => {
    const before = Date.parse("2026-10-20T09:00:00-07:00");
    const out = pickInstant("2026-11-01", "01:30", TZ, before);
    expect("label" in out ? out.label : out.error).toBe("Sun Nov 1, 1:30 AM");
  });
});
