// The card state module (2026-11-07, card setup): no DOM, shared by the board and the panel.
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  askCards,
  type CardsAnswer,
  cardGone,
  cardHidden,
  cardOff,
  getCards,
  goodCards,
  onCardState,
  resetCardState,
  setCards,
  setHidden,
} from "../src/cardState";

const row = (id: string, on: boolean) => ({
  id,
  name: id,
  group: "ship" as const,
  description: "d",
  sources: [] as string[],
  on,
  default_on: true,
  changed_by: null,
  changed_at: null,
  fields: [],
});
const answer = (): CardsAnswer => ({
  revision: 2,
  state_ok: true,
  cards: [row("git", false), row("vault", true)],
});

beforeEach(() => resetCardState());

describe("card state", () => {
  it("shows everything until the server has answered", () => {
    expect(cardOff("git")).toBe(false);
    expect(cardGone("git")).toBe(false);
  });

  it("treats an off card, and a card the server does not list, as off", () => {
    setCards(answer());
    expect(cardOff("git")).toBe(true);
    expect(cardOff("vault")).toBe(false);
    expect(cardOff("social")).toBe(true);
  });

  it("hides for this viewer only and gone means off or hidden", () => {
    setCards(answer());
    setHidden(["vault"]);
    expect(cardHidden("vault")).toBe(true);
    expect(cardOff("vault")).toBe(false);
    expect(cardGone("vault")).toBe(true);
    expect(cardGone("git")).toBe(true);
  });

  it("tells listeners after every change and stops after the returned function", () => {
    const listener = vi.fn();
    const stop = onCardState(listener);
    setCards(answer());
    setHidden(["git"]);
    expect(listener).toHaveBeenCalledTimes(2);
    stop();
    setHidden([]);
    expect(listener).toHaveBeenCalledTimes(2);
  });
});

describe("which answer is the newest", () => {
  it("takes an answer whose state_ok differs whatever its revision, both ways", () => {
    setCards({ ...answer(), revision: 7 });
    // The server restarted with an unreadable state file: revision 0 and the defaults.
    setCards({ ...answer(), revision: 0, state_ok: false });
    expect(getCards()).toMatchObject({ revision: 0, state_ok: false });
    setCards({ ...answer(), revision: 7 });
    expect(getCards()!.state_ok).toBe(true);
  });

  it("ignores a slow read from before the break, and the older revision as before", () => {
    setCards({ ...answer(), revision: 7 });
    const slow = askCards();
    const next = askCards();
    setCards({ ...answer(), revision: 0, state_ok: false }, next);
    setCards({ ...answer(), revision: 7 }, slow);
    expect(getCards()!.state_ok).toBe(false);
    expect(goodCards()).toBe(next);
    setCards({ ...answer(), revision: 9 });
    setCards({ ...answer(), revision: 8 });
    expect(getCards()!.revision).toBe(9);
  });
});

describe("the off body", () => {
  it("is read as off only with off true and a card id", async () => {
    const { fetchSocial } = await import("../src/api");
    const ctx = (body: unknown) =>
      ({ server: { request: async () => ({ ok: true, status: 200, body }) } }) as never;
    await expect(fetchSocial(ctx({ off: true, card: "social" }))).rejects.toMatchObject({ code: "admin_only" });
    // A route's own `off` field, with no card id, is data, not the off state.
    await expect(fetchSocial(ctx({ off: true }))).resolves.toEqual({ off: true });
  });
});
