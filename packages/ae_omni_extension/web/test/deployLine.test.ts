// The Deploys card's line (2026-12-22): what lineState says for every pair of answers, and the gate that
// drops when a hold starts and lifts when it ends. All data is invented.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DeployHold } from "../src/api";
import { REVEAL_CARD_EVENT, goToCard } from "../src/cardNav";
import { whenText } from "../src/databricks";
import css from "../src/deployLine.css?raw";
import { clockLeft, DROP_MS, drawLine, envText, leftText, LIFT_MS, type LineInput, lineNodes, lineState, settleGate } from "../src/deployLine";
import { deploysSection } from "../src/deploys";
import type { Release } from "../src/header";

const NOW = Date.parse("2026-10-20T02:34:00Z");
const UNTIL = "2026-10-20T03:57:00Z";
const UNTIL_TEXT = whenText(Date.parse(UNTIL), NOW);

const release = (extra: Partial<Release> = {}): Release => ({
  running: "ae-v0.18.0.5",
  latest: "ae-v0.18.0.5",
  state: "current",
  mid_turn: 0,
  error: null,
  ...extra,
});
const waiting = (busy = 0) => release({ latest: "ae-v0.18.0.6", state: "waiting", mid_turn: busy });
const hold = (extra: Partial<DeployHold> = {}): DeployHold => ({
  held: true,
  until: UNTIL,
  set_at: "2026-10-20T01:57:00Z",
  set_by: "pat.lee@example.com",
  remaining_s: 83 * 60,
  choices: [1, 2, 3],
  error: null,
  ...extra,
});
const noHold = (extra: Partial<DeployHold> = {}) => hold({ held: false, until: null, set_at: null, set_by: null, remaining_s: 0, ...extra });

const state = (extra: Partial<LineInput>) =>
  lineState({ release: release(), releaseError: null, hold: noHold(), holdError: null, holdAt: NOW, now: NOW, ...extra });
const said = (extra: Partial<LineInput>) => state(extra).notes.map((note) => `${note.wrong ? "! " : ""}${note.text}`);

describe("lineState", () => {
  it("up to date: a green line to the next release, and nothing under it", () => {
    expect(state({})).toEqual({
      from: { name: "v0.18.0.5", word: "Running", tone: "ok", full: "ae-v0.18.0.5" },
      to: { name: "Next release", word: "Goes out by itself", tone: "idle" },
      gate: null,
      held: false,
      wire: "flow",
      notes: [],
    });
  });

  it("held with a release waiting: the gate, who and until when, then what comes after", () => {
    const it = state({ release: waiting(4), hold: hold(), me: "Pat.Lee@example.com" });
    expect(it.gate).toEqual({ clock: "1:23", left: "1 h 23 min left" });
    expect(it.to).toEqual({ name: "v0.18.0.6", word: "Waiting", tone: "wait", full: "ae-v0.18.0.6" });
    expect(it.wire).toBe("held");
    expect(it.notes.map((note) => note.text)).toEqual([
      `Held until ${UNTIL_TEXT} by you.`,
      "After that it waits for 4 busy chats.",
    ]);
    expect(it.notes[0]?.by?.full).toBe("pat.lee@example.com");
  });

  it("counts the hold down from when its answer arrived", () => {
    expect(state({ hold: hold(), now: NOW + 13 * 60_000 }).gate?.clock).toBe("1:10");
    expect(clockLeft(30)).toBe("0:01");
    expect(leftText(7200)).toBe("2 h left");
    expect(leftText(72 * 60 - 1)).toBe("1 h 12 min left");
    expect(leftText(30)).toBe("1 min left");
  });

  it("names the holder when it is someone else or the viewer is not known yet", () => {
    for (const me of [undefined, "", "sam@example.com"]) {
      expect(said({ hold: hold(), me })[0]).toBe(`Held until ${UNTIL_TEXT} by pat.lee.`);
    }
    expect(said({ hold: hold({ set_by: null }) })[0]).toBe(`Held until ${UNTIL_TEXT}.`);
    expect(said({ hold: hold({ set_by: "Owner" }) })[0]).toBe(`Held until ${UNTIL_TEXT} by Owner.`);
  });

  it("names the chat for a chat's hold", () => {
    const chat = { kind: "chat" as const, session_id: "conv_1" };
    expect(said({ hold: hold({ ...chat, title: "Paint the wall" }) })[0]).toBe(
      `Held for the chat "Paint the wall" until ${UNTIL_TEXT} at the latest, by pat.lee.`,
    );
    expect(said({ hold: hold(chat) })[0]).toContain('for the chat "conv_1" until');
    expect(said({ hold: hold({ ...chat, set_by: null }) })[0]).toBe(`Held for the chat "conv_1" until ${UNTIL_TEXT} at the latest.`);
    expect(said({ hold: hold({ kind: "owner" }) })[0]).toBe(`Held until ${UNTIL_TEXT} by pat.lee.`);
  });

  it("says what comes after a hold with no busy chats, and with nothing waiting", () => {
    expect(said({ release: waiting(), hold: hold() })[1]).toBe("After that it goes out by itself.");
    const calm = state({ hold: hold() });
    expect(calm.to.word).toBe("None waiting");
    expect(calm.notes[1]?.text).toBe("After that the next release goes out by itself.");
  });

  it("waiting with no hold: an amber line, and why it waits", () => {
    expect(state({ release: waiting(1) }).wire).toBe("wait");
    expect(said({ release: waiting(1) })).toEqual(["Waits for 1 busy chat."]);
    expect(said({ release: waiting(2) })).toEqual(["Waits for 2 busy chats."]);
    expect(said({ release: waiting() })).toEqual(["It goes out by itself soon."]);
    expect(state({ release: { ...waiting(), latest: null } }).to.name).toBe("Newer release");
  });

  it("an unknown newest release: red with a reason, grey without one", () => {
    const unknown = release({ state: "unknown", error: "GitHub answered 502" });
    expect(said({ release: unknown })).toEqual(["! The newest release is unknown (GitHub answered 502)."]);
    expect(state({ release: unknown })).toMatchObject({ wire: "none", to: { word: "Unknown" }, from: { word: "Running" } });
    expect(said({ release: release({ state: "unknown" }) })).toEqual(["The newest release is unknown."]);
  });

  it("a failed read is red and keeps the last good answer", () => {
    const error = new Error("server down");
    const it = state({ release: waiting(4), releaseError: error, hold: hold(), holdError: error });
    expect(it.gate?.clock).toBe("1:23");
    expect(it.to.name).toBe("v0.18.0.6");
    expect(it.notes.map((note) => [note.wrong, note.text])).toEqual([
      [true, "The hold could not be read (server down)."],
      [true, "The release could not be read (server down)."],
      [false, "Showing the last answer."],
      [false, `Held until ${UNTIL_TEXT} by pat.lee.`],
      [false, "After that it waits for 4 busy chats."],
    ]);
  });

  it("claims nothing about the next release while the hold was never read", () => {
    const it = state({ hold: null, holdError: new Error("down") });
    expect(it.held).toBeNull();
    expect(it.to.word).toBe("None waiting");
    expect(said({ hold: null, holdError: new Error("down") })).toEqual(["! The hold could not be read (down)."]);
  });

  it("a hold the server could not read lets deploys go ahead, in red, with no gate", () => {
    const broken = { hold: noHold({ error: "not valid JSON" }) };
    expect(said(broken)).toEqual(["! The hold could not be read (not valid JSON), so deploys go ahead."]);
    expect(state(broken).gate).toBeNull();
  });

  it("names the settings the server lacks in red, and stays quiet when none or unknown", () => {
    expect(said({ release: release({ env_missing: ["AE_A", "AE_B"] }) })).toEqual([
      "! The server lacks 2 settings config/server.env.example sets: AE_A, AE_B.",
    ]);
    expect(envText(["AE_A"])).toBe("The server lacks 1 setting config/server.env.example sets: AE_A.");
    for (const none of [[], null, undefined]) expect(envText(none)).toBeNull();
  });

  it("past its end and not confirmed over: no gate, and the words say so beside the failed read", () => {
    const late = { hold: hold(), now: NOW + 83 * 60_000 };
    expect(state({ hold: hold(), now: late.now - 1000 }).gate?.clock).toBe("0:01");
    expect(state(late)).toMatchObject({ gate: null, held: false, wire: "none", to: { word: "None waiting" } });
    // Amber would say that no hold is on.
    expect(state({ ...late, release: waiting(4) }).wire).toBe("none");
    const overdue = `The hold should have ended at ${UNTIL_TEXT}; not confirmed yet.`;
    expect(said(late)).toEqual([overdue]);
    expect(said({ ...late, holdError: new Error("down") })).toEqual(["! The hold could not be read (down).", overdue]);
    // It does not promise that a waiting release goes out.
    expect(said({ ...late, release: waiting() })).toEqual([overdue]);
  });

  it("says nothing of what a release waits for while the hold's first answer is out", () => {
    expect(state({ hold: null }).to.word).toBe("Reading...");
    expect(said({ release: waiting(4), hold: null })).toEqual([]);
  });

  it("reads before the first answers", () => {
    const it = state({ release: null, hold: null });
    expect([it.from.word, it.to.word, it.held, it.notes]).toEqual(["Reading...", "Reading...", null, []]);
  });
});

describe("the release number on a narrow card (2026-12-23)", () => {
  it("reads whole down to a 360 px page, and short earlier only beside a gate or a waiting release", () => {
    const rules = css.replace(/\/\*[\s\S]*?\*\//g, "");
    const hides = [...rules.matchAll(/@container deploycard \(max-width: (\d+)px\) \{\s*([^{]*\.dl-front) \{/g)].map((m) => [Number(m[1]), m[2]!.trim()]);
    expect(hides).toEqual([
      [290, ".dl-front"],
      [440, '.dl-track:is([data-wire="held"], [data-wire="wait"]) .dl-front'],
    ]);
  });
});

describe("the drawing", () => {
  const motion = (on: boolean) => {
    window.matchMedia = ((query: string) => ({ matches: on && query.includes("no-preference") })) as unknown as typeof window.matchMedia;
  };
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
    delete (window as { matchMedia?: unknown }).matchMedia;
    document.body.replaceChildren();
  });

  const setup = () => {
    const track = lineNodes();
    const note = document.createElement("p");
    const gate = track.querySelector<HTMLElement>(".dl-gate")!;
    return { track, note, gate, draw: (extra: Partial<LineInput>) => drawLine(track, note, state(extra)) };
  };

  it("drops the gate when a hold starts and lifts it when the hold ends", () => {
    motion(true);
    const { gate, draw } = setup();
    draw({});
    expect(gate.hidden).toBe(true);
    draw({ hold: hold() });
    expect([gate.hidden, gate.classList.contains("is-dropping")]).toEqual([false, true]);
    draw({});
    expect([gate.hidden, gate.classList.contains("is-lifting"), gate.getAttribute("aria-hidden")]).toEqual([false, true, "true"]);
    // The read after the action redraws the card: the lift goes on.
    draw({});
    expect(gate.hidden).toBe(false);
    vi.advanceTimersByTime(LIFT_MS);
    expect([gate.hidden, gate.classList.contains("is-lifting")]).toEqual([true, false]);
  });

  it("keeps the gate when a new hold comes during the lift", () => {
    motion(true);
    const { gate, draw } = setup();
    draw({ hold: hold() });
    draw({});
    draw({ hold: hold() });
    vi.advanceTimersByTime(LIFT_MS);
    expect([gate.hidden, gate.getAttribute("aria-hidden")]).toEqual([false, null]);
  });

  it("ends the drop when it is over, so showing the tab again does not replay it", () => {
    motion(true);
    const { gate, draw } = setup();
    draw({});
    draw({ hold: hold() });
    vi.advanceTimersByTime(DROP_MS - 1);
    // The release read after the action redraws the card: the drop goes on, and still ends on time.
    draw({ hold: hold() });
    expect(gate.classList.contains("is-dropping")).toBe(true);
    vi.advanceTimersByTime(1);
    expect([gate.hidden, gate.className]).toEqual([false, "dl-gate"]);
  });

  it("gives a second lift its whole time after a first one was cut short", () => {
    motion(true);
    const { gate, draw } = setup();
    draw({ hold: hold() });
    draw({});
    vi.advanceTimersByTime(100);
    draw({ hold: hold() });
    vi.advanceTimersByTime(50);
    draw({});
    vi.advanceTimersByTime(LIFT_MS - 1);
    expect([gate.hidden, gate.classList.contains("is-lifting")]).toEqual([false, true]);
    vi.advanceTimersByTime(1);
    expect(gate.hidden).toBe(true);
  });

  it("settles a lift at once when the page closes, and leaves no timer", () => {
    motion(true);
    const { gate, draw, track } = setup();
    draw({ hold: hold() });
    draw({});
    expect(vi.getTimerCount()).toBe(1);
    settleGate(track);
    expect(vi.getTimerCount()).toBe(0);
    expect([gate.hidden, gate.className]).toEqual([true, "dl-gate"]);
  });

  it("moves nothing on a first answer that is already held, or under reduced motion", () => {
    motion(true);
    const first = setup();
    first.draw({ release: null, hold: null });
    first.draw({ hold: hold() });
    expect([first.gate.hidden, first.gate.classList.contains("is-dropping")]).toEqual([false, false]);
    motion(false);
    const still = setup();
    still.draw({});
    still.draw({ hold: hold() });
    expect(still.gate.classList.contains("is-dropping")).toBe(false);
    still.draw({});
    expect(still.gate.hidden).toBe(true);
  });

  it("writes the words as text, colours only the wrong ones, and hides an empty line", () => {
    const { note, draw, track } = setup();
    draw({});
    expect(note.hidden).toBe(true);
    draw({ holdError: new Error("down"), hold: hold({ kind: "chat", title: "<b>Paint</b>" }) });
    expect(note.hidden).toBe(false);
    expect(note.querySelector("b")).toBeNull();
    expect([...note.querySelectorAll(".dl-wrong")].map((n) => n.textContent)).toEqual(["The hold could not be read (down)."]);
    // The whole number is there for a screen reader; a narrow card draws ".5".
    expect(track.querySelector(".dl-from .dl-name")?.textContent).toBe("v0.18.0.5");
    expect(track.querySelector(".dl-front")?.textContent).toBe("v0.18.0");
  });

  it("goToCard shows the card's tab and focuses the card, which has no fold button", () => {
    const card = deploysSection();
    document.body.appendChild(card);
    const revealed = vi.fn();
    document.body.addEventListener(REVEAL_CARD_EVENT, revealed, { once: true });
    expect(goToCard("deploys")).toBe(true);
    expect(revealed).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(card);
    // Off again after the jump: a later mouse press inside the card must not outline all of it.
    expect(card.tabIndex).toBe(-1);
    card.blur();
    expect(card.hasAttribute("tabindex")).toBe(false);
    expect(goToCard("deploys")).toBe(true);
    expect(document.activeElement).toBe(card);
  });
});
