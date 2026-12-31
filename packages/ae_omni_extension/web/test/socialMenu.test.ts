// The toolbar's floating menus (2026-12-03): placed from the trigger, kept inside the dialog.
import { afterEach, describe, expect, it } from "vitest";
import { FLOAT_MARGIN, attachPopover, placeFloating } from "../src/socialMenu";

const rect = (left: number, top: number, width: number, height: number) =>
  ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON: () => ({}) }) as DOMRect;

function setup(trigger: DOMRect, card: DOMRect, size = { w: 330, h: 120 }) {
  const dialog = document.createElement("div");
  dialog.className = "ae-dialog-card";
  dialog.getBoundingClientRect = () => card;
  const wrap = document.createElement("div");
  const button = document.createElement("button");
  button.getBoundingClientRect = () => trigger;
  const panel = document.createElement("div");
  Object.defineProperty(panel, "offsetWidth", { value: size.w });
  Object.defineProperty(panel, "offsetHeight", { value: size.h });
  wrap.append(button, panel);
  dialog.append(wrap);
  document.body.append(dialog);
  return { button, panel };
}

afterEach(() => document.body.replaceChildren());

describe("a floating menu", () => {
  const card = rect(16, 40, 1000, 700);

  it("lines its right edge up with the trigger's, under it", () => {
    const { button, panel } = setup(rect(600, 100, 120, 36), card);
    placeFloating(button, panel);
    expect(panel.style.left).toBe(`${720 - 330}px`);
    expect(panel.style.top).toBe("140px");
  });

  it("opens to the right where the left has no room, and stays inside the dialog", () => {
    const { button, panel } = setup(rect(40, 100, 120, 36), card);
    placeFloating(button, panel);
    expect(panel.style.left).toBe("40px");
    const near = setup(rect(950, 100, 60, 36), rect(16, 40, 1000, 700), { w: 330, h: 120 });
    placeFloating(near.button, near.panel);
    expect(Number.parseInt(near.panel.style.left, 10) + 330).toBeLessThanOrEqual(1016 - FLOAT_MARGIN);
  });

  it("flips above the trigger when only above has the room", () => {
    const { button, panel } = setup(rect(600, 650, 120, 36), card);
    placeFloating(button, panel);
    expect(panel.style.top).toBe(`${650 - 4 - 120}px`);
  });

  it("opens and closes with its trigger, placed, and carries the float class", () => {
    const { button, panel } = setup(rect(600, 100, 120, 36), card);
    const pop = attachPopover(button as HTMLButtonElement, panel, undefined, true);
    expect(panel.classList.contains("sv-float")).toBe(true);
    expect(panel.hidden).toBe(true);
    button.click();
    expect(pop.isOpen()).toBe(true);
    expect(panel.hidden).toBe(false);
    expect(panel.style.top).toBe("140px");
    pop.close();
    expect(panel.hidden).toBe(true);
  });
});
