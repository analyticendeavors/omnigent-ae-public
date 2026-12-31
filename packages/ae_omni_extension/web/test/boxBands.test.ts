// The Box tab's bands (2026-12-23, board.ts bandCard, cardNav.ts, boxBands.css): the state line, the fold that
// takes the Secrets band along, the jumps, and a finger's sizes.
import { beforeEach, describe, expect, it, vi } from "vitest";
import css from "../src/boxBands.css?raw";
import { arrange, bandCard, setBandState } from "../src/board";
import { goToCard, REVEAL_CARD_EVENT } from "../src/cardNav";
import { secretsSection } from "../src/secrets";
import { resetSectionState } from "../src/sections";
import { resetTiles, setTile } from "../src/tiles";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

const icon = () => document.createElementNS("http://www.w3.org/2000/svg", "svg");

function page(width: number) {
  const secrets = secretsSection();
  const box = bandCard("box", "Box health", icon(), [document.createElement("p")], secrets);
  const board = document.createElement("div");
  board.className = "admin-board as-board";
  document.body.replaceChildren(board);
  arrange(board, { box }, width < 520 ? 1 : 3, true, undefined, width, "box");
  return { box, secrets, toggle: box.querySelector<HTMLButtonElement>(".admin-card-toggle")! };
}

beforeEach(() => {
  resetSectionState();
  resetTiles();
});

describe("a band", () => {
  it("folds with the Secrets band on a phone and keeps its state on the line", () => {
    setTile({ id: "host", value: "Connected", summary: "Host connected", note: "", health: "ok" }, 1);
    const { box, secrets, toggle } = page(390);
    const state = box.querySelector<HTMLElement>(".band-st")!;
    setBandState(state, { text: "The box is fine", tone: "ok" });
    expect(box.classList.contains("is-folded")).toBe(true);
    expect([box.querySelector<HTMLElement>(".admin-card-body")!.hidden, secrets.hidden]).toEqual([true, true]);
    expect(state.closest("[hidden]")).toBeNull();
    expect(box.querySelector(".admin-card-sum")?.textContent).toContain("Host connected");
    // The words are read with the button that folds them.
    expect(toggle.getAttribute("aria-describedby")!.split(" ").map((id) => document.getElementById(id))).toEqual([
      state,
      box.querySelector(".admin-card-sum"),
    ]);
    toggle.click();
    expect([box.querySelector<HTMLElement>(".admin-card-body")!.hidden, secrets.hidden]).toEqual([false, false]);
  });

  it("does not write the same words twice, so a live region stays quiet", () => {
    const state = page(1300).box.querySelector<HTMLElement>(".band-st")!;
    setBandState(state, { text: "All quiet", tone: "ok" });
    const [dot] = state.children;
    setBandState(state, { text: "All quiet", tone: "ok", title: "Read again" });
    expect(state.children[0]).toBe(dot);
    expect(state.title).toBe("Read again");
    setBandState(state, { text: "1 alert", tone: "warn" });
    expect(state.textContent).toBe("1 alert");
    expect(state.hasAttribute("title")).toBe(false);
  });
});

describe("the jumps", () => {
  it("lands on the Secrets band, and on Box health for the box and the host", () => {
    const { box, secrets, toggle } = page(390);
    const revealed: string[] = [];
    document.addEventListener(REVEAL_CARD_EVENT, (event) => revealed.push((event as CustomEvent<string>).detail));
    expect(goToCard("secrets")).toBe(true);
    expect(document.activeElement).toBe(secrets);
    expect(box.classList.contains("is-folded")).toBe(false);
    for (const id of ["host", "box"]) {
      expect(goToCard(id)).toBe(true);
      expect(document.activeElement).toBe(toggle);
    }
    // The shell knows cards, not bands.
    expect(revealed).toEqual(["box", "box", "box"]);
  });
});

describe("the sheet", () => {
  it("gives a finger 44 px on every control of the bands", () => {
    const at = css.indexOf("@media (pointer: coarse), (max-width: 520px) {");
    const block = css.slice(at, css.indexOf("\n}\n", at));
    for (const selector of [".band-btn", ".band-link", ".svc-link", ".svc-close", ".svc-panel-top", ".bh-ask-acts .btn", ".host-card .btn", ".band .needs-link-btn"]) expect(block).toContain(selector);
    expect(block.match(/min-height: 44px;/g)).toHaveLength(4);
  });
});

describe("See in Needs you, once", () => {
  it("hides the panel's button only while the foot has one", () => {
    const selector = /^(.*\.host-card \.needs-button-slot) \{\n  display: none;/m.exec(css)![1]!;
    document.body.innerHTML = `<div class="band" data-band="box"><div class="admin-boxhealth"><span class="bh-needs-slot"><button class="needs-link-btn"></button></span></div><div class="host-card"><span class="needs-button-slot"></span></div></div>`;
    const panel = document.querySelector(".needs-button-slot")!;
    expect(panel.matches(selector)).toBe(true);
    document.querySelector(".bh-needs-slot button")!.remove();
    expect(panel.matches(selector)).toBe(false);
  });
});

describe("a phone's header buttons", () => {
  it("lifts a hint button above the fold button's cover, as the gear is", () => {
    expect(css).toMatch(/\.admin-gear,\n\.admin-board\[data-columns="1"\] \.band > \.admin-card-top \.ae-hint-btn \{\n  position: relative;/);
    expect(css).toMatch(/\.ae-hint-btn \{\n  z-index: 1;/);
  });
});
