// Fix round 1 of the snooze options (2026-12-15): the Pick a date draft survives a redraw, the menu rows are drawn
// when it opens, a narrowed bar counts its drawn rows, a bar with no rows has no toggle, and the sort puts a bad
// time last.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { rowMenu } from "../src/cards";
import { clockIcon } from "../src/icons";
import { barCount, byTime, footBar } from "../src/footBars";
import { clearSnoozeDraft, pickPanel, pruneSnoozeDrafts, snoozeList } from "../src/snoozeMenu";

const TZ = "America/Los_Angeles";
const pst = (iso: string): number => Date.parse(`${iso}-08:00`);
const inputs = (panel: HTMLElement): HTMLInputElement[] => [...panel.querySelectorAll("input")];
const type = (input: HTMLInputElement, value: string): void => {
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
};

afterEach(() => {
  vi.useRealTimers();
  document.body.replaceChildren();
  pruneSnoozeDrafts([]);
  clearSnoozeDraft("bulk");
});

describe("the Pick a date draft", () => {
  const now = pst("2026-12-15T09:00:00");

  it("shows the typed date and time, open, when the panel is built again", () => {
    const { panel, items } = snoozeList("A", () => undefined, "a:snooze", now, "a");
    document.body.append(...items, panel);
    items.find((b) => b.dataset.choice === "pick")!.click();
    expect(panel.hidden).toBe(false);
    const [date, time] = inputs(panel);
    type(date, "2026-12-30");
    type(time, "14:30");
    const again = snoozeList("A", () => undefined, "a:snooze", now, "a");
    expect(again.panel.hidden).toBe(false);
    expect(inputs(again.panel).map((i) => i.value)).toEqual(["2026-12-30", "14:30"]);
    expect(again.items.find((b) => b.dataset.choice === "pick")!.getAttribute("aria-expanded")).toBe("true");
  });

  it("starts fresh after a clear, on Escape and when the item is gone", () => {
    const first = snoozeList("A", () => undefined, undefined, now, "a");
    first.items.find((b) => b.dataset.choice === "pick")!.click();
    type(inputs(first.panel)[1], "15:00");
    clearSnoozeDraft("a");
    expect(inputs(snoozeList("A", () => undefined, undefined, now, "a").panel)[1].value).toBe("09:00");

    const second = snoozeList("A", () => undefined, undefined, now, "a");
    second.items.find((b) => b.dataset.choice === "pick")!.click();
    type(inputs(second.panel)[1], "15:00");
    inputs(second.panel)[1].dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    const after = snoozeList("A", () => undefined, undefined, now, "a").panel;
    expect(after.hidden).toBe(true);
    expect(inputs(after)[1].value).toBe("09:00");

    const third = snoozeList("A", () => undefined, undefined, now, "a");
    third.items.find((b) => b.dataset.choice === "pick")!.click();
    pruneSnoozeDrafts(["b"]);
    expect(snoozeList("A", () => undefined, undefined, now, "a").panel.hidden).toBe(true);
  });

  it("keeps no draft for a panel with no key", () => {
    const panel = pickPanel(() => undefined, now, TZ);
    type(inputs(panel)[1], "16:00");
    expect(inputs(pickPanel(() => undefined, now, TZ))[1].value).toBe("09:00");
  });
});

describe("the menu rows are drawn when it opens", () => {
  beforeEach(() => vi.useFakeTimers());

  it("offers no Tonight or Later today at 11:00:01 to a table drawn at 10:59:59", () => {
    vi.setSystemTime(pst("2026-12-15T10:59:59"));
    const list = snoozeList("A", () => undefined, undefined, Date.now(), "a");
    expect(list.items.map((b) => b.dataset.choice)).toContain("today_6pm");
    const menu = rowMenu({ title: "A" }, list.items, { icon: clockIcon() }, list.panel, list.refresh);
    document.body.append(menu);
    vi.setSystemTime(pst("2026-12-15T11:00:01"));
    menu.querySelector<HTMLButtonElement>(".btn-menu")!.click();
    const ids = [...menu.querySelectorAll<HTMLElement>(".menu-item")].map((b) => b.dataset.choice);
    expect(ids).not.toContain("today_1pm");
    expect(ids[0]).toBe("today_6pm");
    const labels = [...menu.querySelectorAll(".menu-item .snz-l")].map((l) => l.textContent);
    expect(labels).not.toContain("Tonight");
    expect(labels[0]).toBe("Later today");
  });

  it("leaves other menus alone", () => {
    const b = document.createElement("button");
    const menu = rowMenu({ title: "x" }, [b]);
    document.body.append(menu);
    menu.querySelector<HTMLButtonElement>(".btn-menu")!.click();
    expect(menu.querySelector(".menu-item")).toBe(b);
  });
});

describe("the bars", () => {
  it("counts the whole list only when nothing narrows the view", () => {
    expect(barCount(0, 8, false)).toBe(8);
    expect(barCount(3, 8, true)).toBe(3);
    expect(barCount(0, 8, true)).toBe(0);
    expect(barCount(2, undefined, false)).toBe(2);
  });

  it("shows a count with no rows as 'N not listed', with no toggle", () => {
    const bar = footBar({ key: "snoozed", icon: clockIcon(), label: "Snoozed", count: 8, summary: "", name: "n", title: "t", open: false, onToggle: () => undefined, rows: [] });
    expect(bar.querySelector("button")).toBeNull();
    expect(bar.querySelector(".nt-fbar-sum")!.textContent).toBe("8 not listed");
    expect(bar.querySelector(".nt-fbar-cnt")!.textContent).toBe("8");
  });

  it("sorts a missing or unreadable time last, either way", () => {
    const rows = [{ t: "nope" }, { t: "2026-12-16T00:00:00Z" }, { t: undefined }, { t: "2026-12-15T00:00:00Z" }];
    expect(byTime(rows, (r) => r.t, 1).map((r) => r.t)).toEqual(["2026-12-15T00:00:00Z", "2026-12-16T00:00:00Z", "nope", undefined]);
    expect(byTime(rows, (r) => r.t, -1).map((r) => r.t)).toEqual(["2026-12-16T00:00:00Z", "2026-12-15T00:00:00Z", "nope", undefined]);
  });
});
