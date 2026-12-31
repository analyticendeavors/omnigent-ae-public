// The busiest hour of the last day (2026-12-23, boxBusiest.ts): the hour it names, and when it says nothing.
import { describe, expect, it } from "vitest";
import type { BoxHealthView } from "../src/api";
import { busiestHour } from "../src/boxBusiest";

// Local noon, so the words hold in every zone the tests run in.
const END = new Date(2026, 11, 23, 12, 0);

function view(load1: (number | null)[], extra: Record<string, unknown> = {}, history: Record<string, unknown> = {}): BoxHealthView {
  return {
    state: "ok",
    details: { cpu: { threads: 32 } },
    history: { step_s: 900, end: END.toISOString(), cpu_c: load1.map(() => 70), load1, load1_mean: load1, ...history },
    ...extra,
  } as unknown as BoxHealthView;
}
/** A day of quarter hours at *base*, with *hours* written over it from *at*. */
const day = (base: number, at = 0, hours: (number | null)[] = []) => {
  const load: (number | null)[] = Array.from({ length: 96 }, () => base);
  load.splice(at, hours.length, ...hours);
  return load;
};
/** Drawn when the history ends, whatever the day the tests run on. */
const hourOf = (v: BoxHealthView, now = END) => busiestHour(v, now);
const clock = (h: number, m = 0) => new Date(2026, 11, 23, h, m).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

describe("the busiest hour", () => {
  it("names the four readings in a row with the highest average, and that hour's heat", () => {
    const heat = day(60, 90, [80, 99.4]);
    expect(hourOf(view(day(5, 88, [40, 41, 42, 41]), {}, { cpu_c: heat }))).toEqual({
      head: `Busiest ${clock(10)} to ${clock(11)}`,
      facts: "Load 41 on average, 99C",
    });
  });

  it("says yesterday, from the history's own end", () => {
    expect(hourOf(view(day(5, 27, [40, 40, 40, 40])))!.head).toBe(`Busiest ${clock(18, 45)} to ${clock(19, 45)} yesterday`);
  });

  it("does not count an hour with a missing reading", () => {
    expect(hourOf(view(day(9, 40, [null, 90, 90, 90, null, 9, 9, 9, 30, 30, 30, 30])))!.facts).toBe("Load 30 on average, 70C");
  });

  it("calls a day under a quarter of the cores calm, and never one whose cores are unknown", () => {
    expect(hourOf(view(day(7.9)))).toEqual({ head: "Calm all day", facts: "" });
    expect(hourOf(view(day(8)))!.head).toMatch(/^Busiest/);
    expect(hourOf(view(day(1), { details: {} }))!.head).toMatch(/^Busiest/);
  });

  it("says nothing without history, with a stale reading or under four hours of it", () => {
    expect(hourOf(view(day(20), { state: "stale" }))).toBeNull();
    expect(hourOf(view(day(20), { history: undefined }))).toBeNull();
    expect(hourOf(view(day(20), {}, { end: null }))).toBeNull();
    const short = (n: number) => [...Array.from({ length: 96 - n }, () => null), ...Array.from({ length: n }, () => 20)];
    expect(hourOf(view(short(15)))).toBeNull();
    expect(hourOf(view(short(16)))).not.toBeNull();
  });

  it("leaves the heat out when that hour has none", () => {
    expect(hourOf(view(day(20), {}, { cpu_c: [] }))!.facts).toBe("Load 20 on average");
  });

  it("ranks and words the hour by the mean load, not the chart's peaks, and says nothing without it", () => {
    // Spikes at 3 AM give the highest peaks; the steady hour at 10 has the highest mean.
    const peaks = day(5, 12, [90, 90, 90, 90]);
    const means = day(5, 12, [12, 12, 12, 12]);
    means.splice(88, 4, 40, 40, 40, 40);
    const v = view(peaks, {}, { load1_mean: means });
    expect(hourOf(v)).toEqual({ head: `Busiest ${clock(10)} to ${clock(11)}`, facts: "Load 40 on average, 70C" });
    expect(hourOf(view(peaks, {}, { load1_mean: undefined }))).toBeNull();
  });

  it("calls the hour yesterday's once midnight has passed, though the history has not moved", () => {
    const v = view(day(5, 88, [40, 40, 40, 40]));
    expect(hourOf(v, new Date(2026, 11, 23, 23, 59))!.head).toBe(`Busiest ${clock(10)} to ${clock(11)}`);
    expect(hourOf(v, new Date(2026, 11, 24, 0, 1))!.head).toBe(`Busiest ${clock(10)} to ${clock(11)} yesterday`);
  });
});
