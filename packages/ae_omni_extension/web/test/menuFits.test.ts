// Where a row's menu opens (cards.ts place): below, above, or capped to the side with more room.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { holdMenus, holdRowMenu, resetMenuState, rowMenu } from "../src/cards";

/** The stylesheet's gap between button and menu, and the button's height, as the boxes report them. */
const GAP = 6;
const BUTTON = 32;

let top = 0;
let height = 0;
/** jsdom never scrolls, so each node's scrollTop is kept here and moves its items' boxes. */
let scrolls = new WeakMap<Element, number>();
/** An item's height in the faked layout. */
const ITEM = 100;

const rect = (y: number, h: number): DOMRect =>
  ({ x: 10, y, left: 10, right: 210, width: 200, top: y, bottom: y + h, height: h, toJSON: () => ({}) }) as DOMRect;

beforeEach(() => {
  scrolls = new WeakMap();
  Object.defineProperty(HTMLElement.prototype, "scrollTop", {
    configurable: true,
    get(this: HTMLElement) {
      return scrolls.get(this) ?? 0;
    },
    set(this: HTMLElement, value: number) {
      scrolls.set(this, value);
    },
  });
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    if (this.classList.contains("btn-menu")) return rect(top, BUTTON);
    if (this.classList.contains("menu-item")) {
      const menu = this.closest<HTMLElement>(".menu")!;
      const index = [...menu.querySelectorAll(".menu-item")].indexOf(this);
      return rect(menu.getBoundingClientRect().top + index * ITEM - menu.scrollTop, ITEM);
    }
    if (!this.classList.contains("menu")) return rect(0, 0);
    const extra = this.querySelector<HTMLElement>(".extra");
    const full = height + (extra && !extra.hidden ? 200 : 0);
    const shown = this.style.maxHeight ? Math.min(full, parseFloat(this.style.maxHeight)) : full;
    return rect(this.classList.contains("menu-up") ? top - GAP - shown : top + BUTTON + GAP, shown);
  });
});

afterEach(() => {
  resetMenuState();
  delete (HTMLElement.prototype as { scrollTop?: number }).scrollTop;
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.body.replaceChildren();
});

function mount(buttonTop: number, menuHeight: number, windowHeight: number) {
  top = buttonTop;
  height = menuHeight;
  vi.stubGlobal("innerHeight", windowHeight);
  const item = document.createElement("button");
  const more = document.createElement("button");
  more.dataset.keep = "1";
  const extra = document.createElement("div");
  extra.className = "extra";
  extra.hidden = true;
  more.addEventListener("click", () => (extra.hidden = !extra.hidden));
  const wrap = rowMenu({ title: "A" }, [item, more], {}, extra);
  document.body.append(wrap);
  const trigger = wrap.querySelector<HTMLButtonElement>(".btn-menu")!;
  const menu = wrap.querySelector<HTMLElement>(".menu")!;
  const state = () => [menu.classList.contains("menu-up"), menu.style.maxHeight, menu.style.overflowY];
  return { trigger, menu, more, state };
}

describe("where a row's menu opens", () => {
  it("opens below when it fits there", () => {
    const { trigger, state } = mount(100, 300, 900);
    trigger.click();
    expect(state()).toEqual([false, "", ""]);
  });

  it("opens above when it fits there only, measuring the gap", () => {
    const { trigger, state } = mount(700, 300, 900);
    trigger.click();
    expect(state()).toEqual([true, "", ""]);
  });

  it("fits neither way: more room above", () => {
    const { trigger, state } = mount(500, 600, 900);
    trigger.click();
    // 500 - 6 gap - 8 edge.
    expect(state()).toEqual([true, "486px", "auto"]);
  });

  it("fits neither way: more room below", () => {
    const { trigger, state } = mount(300, 600, 900);
    trigger.click();
    // 900 - 8 edge - (300 + 32 + 6).
    expect(state()).toEqual([false, "554px", "auto"]);
  });

  it("drops the cap on close and on a later open in a taller window", () => {
    const { trigger, state } = mount(500, 600, 900);
    trigger.click();
    trigger.click();
    expect(state()).toEqual([false, "", ""]);
    vi.stubGlobal("innerHeight", 1400);
    trigger.click();
    expect(state()).toEqual([false, "", ""]);
  });

  it("is placed again when the extra panel opens and closes", () => {
    const { trigger, more, state } = mount(500, 300, 900);
    trigger.click();
    expect(state()).toEqual([false, "", ""]);
    more.click();
    expect(state()).toEqual([true, "486px", "auto"]);
    more.click();
    expect(state()).toEqual([false, "", ""]);
  });
});

/** Eight rows in a menu of 800 px, capped to 486 above its button. */
function draw() {
  const items = Array.from({ length: 8 }, (_, at) => {
    const item = document.createElement("button");
    item.textContent = `Row ${at}`;
    return item;
  });
  const wrap = rowMenu({ title: "A" }, items);
  const trigger = wrap.querySelector<HTMLButtonElement>(".btn-menu")!;
  trigger.dataset.menuKey = "a";
  const card = document.createElement("article");
  card.className = "card";
  card.dataset.session = "a";
  card.append(wrap);
  const section = document.createElement("section");
  section.id = "rows";
  section.append(card);
  document.body.replaceChildren(section);
  return { trigger, menu: wrap.querySelector<HTMLElement>(".menu")!, items };
}

const press = (key: string) => document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));

function openCapped() {
  top = 500;
  height = 800;
  vi.stubGlobal("innerHeight", 900);
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const drawn = draw();
  drawn.trigger.click();
  return drawn;
}

describe("a capped menu's scroll", () => {
  it("follows the focus to the last row and back", () => {
    const { menu, items } = openCapped();
    press("End");
    expect([document.activeElement, menu.scrollTop]).toEqual([items[7], 800 - 486]);
    press("Home");
    expect([document.activeElement, menu.scrollTop]).toEqual([items[0], 0]);
  });

  describe.each([
    ["holdMenus", holdMenus],
    ["holdRowMenu", holdRowMenu],
  ])("over a redraw held by %s", (_, hold) => {
    const redraw = () => {
      const restore = hold();
      const drawn = draw();
      restore();
      return drawn;
    };

    it("keeps a lower focused row where it showed", () => {
      const { menu } = openCapped();
      for (let at = 0; at < 5; at += 1) press("ArrowDown");
      menu.scrollTop = 300;
      const next = redraw();
      expect([document.activeElement, next.menu.scrollTop]).toEqual([next.items[5], 300]);
    });

    it("stays scrolled away from a focused first row", () => {
      const { menu } = openCapped();
      menu.scrollTop = 300;
      const next = redraw();
      expect([document.activeElement, next.menu.scrollTop]).toEqual([next.items[0], 300]);
    });
  });
});
