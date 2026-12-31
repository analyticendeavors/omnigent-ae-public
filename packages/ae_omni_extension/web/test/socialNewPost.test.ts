// The cards under New post's idea line (2026-12-22, social/newPostCards.ts): which posts they show, what each
// says, and how a request for a draft goes. Invented data.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import css from "../src/style.css?raw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SocialSlot, SocialView } from "../src/api";
import type { Filter } from "../src/social/model";
import { cardLine, cardSlots, cardTitle, firstCards, newPostCards, type NewPostCards } from "../src/social/newPostCards";
import { DRAFT_POLL_MS } from "../src/social/postText";

const NOW = Date.parse("2026-12-21T18:00:00Z");
const TZ = "America/Los_Angeles";
const make = (id: string, days: number, over = {}): SocialSlot =>
  ({ id, kind: "video", platform: "linkedin", channel: "ae", due: new Date(NOW + days * 86_400_000).toISOString(), state: "planned", title: `Shelf ${id}`, has_draft: false, draft_preview: null, skippable: true, ...over }) as unknown as SocialSlot;
const request = (state: string, over = {}) => ({ state, topic: "", pictures: false, requested_at: "2026-12-21T17:58:00Z", ...over });

let slots: SocialSlot[] = [];
let filter: Filter = "all";
let picking: string | null = null;
let cards: NewPostCards;
let answer: (call: { path: string; body?: { id: string } }) => unknown;
const send = vi.fn();
const refresh = vi.fn(async () => undefined);
const openPost = vi.fn();
const pick = vi.fn();
const settle = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
const shown = () => [...cards.node.querySelectorAll<HTMLElement>(".st-np-card")].map((n) => n.dataset.slot);
const part = (id: string, sel: string) => cards.node.querySelector<HTMLElement>(`[data-slot="${id}"] ${sel}`);
const say = (id: string) => part(id, ".st-np-say")?.textContent;
const act = (id: string) => part(id, ".st-np-act") as HTMLButtonElement | null;
const start = (list: SocialSlot[]) => {
  slots = list;
  cards = newPostCards({
    context: { server: { request: send } } as unknown as ExtensionContext,
    view: () => ({ slots, rules: { tz: TZ } }) as unknown as SocialView,
    filter: () => filter, refresh, openPost, picking: () => picking, pick,
  });
  document.body.append(cards.node);
  cards.draw();
};

beforeEach(() => {
  vi.useFakeTimers({ now: NOW });
  vi.clearAllMocks();
  filter = "all";
  picking = null;
  answer = ({ body }) => ({ ok: true, status: 200, body: { ...slots.find((s) => s.id === body?.id), draft_request: request("queued") } });
  send.mockImplementation(async (call) => answer(call));
});
afterEach(() => {
  cards?.stop();
  document.body.replaceChildren();
  vi.useRealTimers();
});

describe("which posts are cards", () => {
  it("shows planned posts without a text, soonest first, of the chosen channel", () => {
    const list = [make("b", 5), make("a", -1), make("hc", 2, { channel: "hc" }), make("text", 1, { has_draft: true }), make("gone", 1, { state: "posted" })];
    expect(cardSlots(list, "all").map((s) => s.id)).toEqual(["a", "hc", "b"]);
    expect(cardSlots(list, "hc").map((s) => s.id)).toEqual(["hc"]);
  });

  it("starts with full rows only, six on a phone", () => {
    expect([4, 3, 2, 1].map(firstCards)).toEqual([8, 9, 8, 6]);
  });

  it("keeps the rows full over a live resize, and an opened list open", () => {
    let resize = () => undefined as void;
    vi.stubGlobal("ResizeObserver", class {
      constructor(changed: () => void) { resize = changed; }
      observe() {}
      disconnect() {}
    });
    let columns = 4;
    const style = vi.spyOn(window, "getComputedStyle").mockImplementation(() => ({ gridTemplateColumns: Array(columns).fill("200px").join(" ") }) as CSSStyleDeclaration);
    try {
      start(Array.from({ length: 11 }, (_, i) => make(`n${i}`, i + 1)));
      const counts = [shown().length];
      for (columns of [3, 2, 1]) {
        resize();
        counts.push(shown().length);
      }
      expect(counts).toEqual([8, 9, 8, 6]);
      columns = 3;
      resize();
      part("n8", ".st-np-open")!.focus();
      columns = 1;
      resize();
      expect(document.activeElement).toBe(cards.node.querySelector(".st-np-more"));
      cards.node.querySelector<HTMLButtonElement>(".st-np-more")!.click();
      columns = 4;
      resize();
      expect(shown()).toHaveLength(11);
    } finally {
      style.mockRestore();
      vi.unstubAllGlobals();
    }
  });

  it("shows eight, then the rest on a press, with the focus on the first new one", () => {
    const FIRST_CARDS = 8;
    start(Array.from({ length: FIRST_CARDS + 2 }, (_, i) => make(`n${i}`, i + 1)));
    const more = cards.node.querySelector<HTMLButtonElement>(".st-np-more")!;
    expect([shown().length, more.textContent]).toEqual([FIRST_CARDS, "Show 2 more"]);
    more.click();
    expect([shown().length, more.hidden]).toEqual([FIRST_CARDS + 2, true]);
    expect(document.activeElement).toBe(part(`n${FIRST_CARDS}`, ".st-np-open"));
  });

  it("says in one line when none waits, without the heading", () => {
    filter = "hc";
    start([make("a", 1)]);
    expect(cards.node.querySelector<HTMLElement>(".st-np-h")!.hidden).toBe(true);
    expect(cards.node.querySelector(".st-np-none")?.textContent).toBe("No planned HC post is waiting for a text.");
  });
});

describe("what a card says", () => {
  it.each([
    [make("a", 8), "AE, public Dec 29. No text yet.", "due"],
    [make("a", -2), "AE, late since Dec 19. No text yet.", "late"],
    [make("a", 17, { kind: "short", channel: "hc" }), "HC Short, Jan 7. No text yet.", "muted"],
    [make("a", 17, { platform: "yt_community" }), "AE Community, public Jan 7. No text yet.", "muted"],
    [make("a", 9, { kind: "expert", title: null }), "Planned for Wednesday, Dec 30.", "due"],
    [make("a", 8, { has_draft: true }), "AE, public Dec 29.", "due"],
  ])("names the post and its day (%#)", (slot, text, tone) => {
    expect(cardLine(slot, NOW, TZ)).toEqual({ text, tone });
  });

  it("calls only the first tool post the next one", () => {
    start([make("t1", 12, { kind: "tool", tool: "Pans" }), make("t2", 18, { kind: "tool", tool: "Lids" })]);
    expect([part("t1", ".st-np-w")?.textContent, part("t2", ".st-np-w")?.textContent]).toEqual(["Next in the tool rotation, Jan 2.", "Tool rotation, Jan 8."]);
    expect(cardTitle(slots[0]!)).toBe("Pans");
  });
});

describe("asking for a draft", () => {
  it("sends the request, says it is queued, reads again, and opens the post when the draft is there", async () => {
    start([make("a", 3)]);
    act("a")!.focus();
    act("a")!.click();
    expect(act("a")!.disabled).toBe(true);
    await settle();
    expect(send.mock.calls[0]![0]).toMatchObject({ path: "/v1/ae/social/draft-request", body: { id: "a", topic: "" } });
    expect([say("a"), act("a")!.textContent]).toEqual(["Queued: the box picks this up within 5 minutes", "Cancel"]);
    expect(document.activeElement).toBe(act("a"));
    refresh.mockImplementationOnce(async () => void (slots = [make("a", 3, { has_draft: true })]));
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS);
    expect([say("a"), act("a")!.textContent]).toEqual(["The draft is here.", "Open"]);
    act("a")!.click();
    expect(openPost).toHaveBeenCalledWith("a");
  });

  it("says why it was refused and offers Try again", async () => {
    answer = () => ({ ok: false, status: 409, body: { error: { code: "busy", message: "Three drafts are already in progress" } } });
    start([make("a", 3)]);
    act("a")!.click();
    await settle();
    expect([say("a"), act("a")!.textContent]).toEqual(["Could not ask for a draft (Three drafts are already in progress).", "Try again"]);
    act("a")!.click();
    await settle();
    expect(send).toHaveBeenCalledTimes(2);
  });

  it("says why the box could not draft it and asks again", async () => {
    start([make("a", 3, { draft_request: request("failed", { error: "The writer stopped early." }) })]);
    expect(say("a")).toContain("The writer stopped early.");
    expect(act("a")!.textContent).toBe("Try again");
    act("a")!.click();
    await settle();
    expect(act("a")!.textContent).toBe("Cancel");
  });

  it("asks once more with all that was stored where the row says so", async () => {
    start([make("a", 3, { draft_request: request("failed", { note: "One.\n\nTwo.", picture_style: "sketch", picture_count: 2, refs: 1 }) })]);
    act("a")!.click();
    await settle();
    expect(send.mock.calls[0]![0].body).toEqual({ id: "a", again: true });
  });

  it("cancels a queued request", async () => {
    start([make("a", 3, { draft_request: request("queued") })]);
    answer = () => ({ ok: true, status: 200, body: { ...slots[0], draft_request: null } });
    act("a")!.click();
    await settle();
    expect([act("a")!.textContent, part("a", ".st-np-say")!.hidden]).toEqual(["Draft it", true]);
  });

  it("says that another window was first, instead of taking its request for this one", async () => {
    start([make("x", 2, { kind: "expert", title: null })]);
    answer = () => ({ ok: false, status: 409, body: { error: { code: "conflict", message: "a draft is already on its way" } } });
    refresh.mockImplementationOnce(async () => void (slots = [{ ...slots[0], draft_request: request("queued", { note: "Theirs" }) } as unknown as SocialSlot]));
    expect(await cards.ask(slots[0], { note: "Mine" })).toContain("Another window already asked for a draft of this post");
  });

  describe("when no answer came", () => {
    const LONG = `Jars and lids\n\n${"More of it. ".repeat(3)}`;
    const cut = `${"lids ".repeat(39)}lids`; // 199 characters, as the server cuts a longer first line
    const lost = (how: "502" | "dropped") => () => {
      if (how === "dropped") throw new TypeError("Failed to fetch");
      return { ok: false, status: 502, body: {} };
    };
    const queued = (over: object) => refresh.mockImplementationOnce(async () => void (slots = [{ ...slots[0], draft_request: request("queued", over) } as unknown as SocialSlot]));

    it.each(["502", "dropped"] as const)("takes the request it finds with the same idea for its own (%s)", async (how) => {
      start([make("x", 2, { kind: "expert", title: null })]);
      answer = lost(how);
      queued({ topic: "Jars and lids", note: LONG });
      expect(await cards.ask(slots[0], { note: LONG })).toBeNull();
      expect(say("x")).toContain("Queued");
    });

    it.each([["Jars and lids", LONG], ["Jars \u{1F469}\u{1F4BB}", "Jars \u{1F469}\u200D\u{1F4BB}\nMore"], [cut, `${cut} and more words\nSecond line`]])("goes by the first line where the full list leaves the idea out", async (topic, note) => {
      start([make("x", 2, { kind: "expert", title: null })]);
      answer = lost("502");
      queued({ topic, note: null });
      expect(await cards.ask(slots[0], { note })).toBeNull();
    });

    it("takes a topic that is only the start of a long first line for another idea", async () => {
      start([make("x", 2, { kind: "expert", title: null })]);
      answer = lost("502");
      queued({ topic: "lids lids", note: null });
      expect(await cards.ask(slots[0], { note: `${cut} and more words` })).toContain("Another window already asked");
    });

    it("still tells another window's request apart", async () => {
      for (const over of [{ topic: "Pans", note: null }, { topic: "Jars and lids", note: "Jars and lids\n\nTheirs" }]) {
        cards?.stop();
        start([make("x", 2, { kind: "expert", title: null })]);
        answer = lost("502");
        queued(over);
        expect(await cards.ask(slots[0], { note: LONG })).toContain("Another window already asked");
      }
    });
  });

  it("shows a cancel as cancelled when the read after it fails, so the kept idea is not replaced", async () => {
    start([make("a", 2, { draft_request: request("queued", { picture_style: "mix", note: "Kept", refs: 1 }) })]);
    answer = () => ({ ok: true, status: 200, body: { ok: true } });
    refresh.mockRejectedValueOnce(new Error("offline"));
    act("a")!.click();
    await settle();
    expect([say("a"), act("a")!.textContent]).toEqual(["You cancelled this draft", "Try again"]);
    act("a")!.click();
    await settle();
    expect(send.mock.calls.at(-1)![0].body).toEqual({ id: "a", again: true });
  });

  it("moves the note of the ask with a request and a cancel when the read after them fails", async () => {
    const was = { at: "2026-12-20T18:00:00Z", topic: "Pans" };
    const now = { at: "2026-12-21T18:00:00Z", topic: "Lids" };
    start([make("a", 2, { asked: was }), make("o", 3, { kind: "own", asked: was, draft_request: request("queued") })]);
    refresh.mockRejectedValue(new Error("offline"));
    try {
      answer = () => ({ ok: true, status: 200, body: { ...slots[0], asked: now, draft_request: request("queued") } });
      act("a")!.click();
      await settle();
      expect(slots[0]!.asked).toEqual(now);
      answer = () => ({ ok: true, status: 200, body: { ok: true } });
      for (const id of ["a", "o"]) {
        act(id)!.click();
        await settle();
      }
      // An own post keeps it, for its name.
      expect(slots.map((s) => s.asked)).toEqual([null, was]);
    } finally {
      refresh.mockResolvedValue(undefined);
    }
  });

  it("stops its timer when another read ends the last request, and reads once per interval after the next", async () => {
    const running = () => [make("a", 3, { draft_request: request("queued") })];
    start(running());
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS - 1000);
    slots = [make("a", 3)];
    cards.draw();
    expect(vi.getTimerCount()).toBe(0);
    slots = running();
    cards.draw();
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS - 1000);
    expect(refresh).toHaveBeenCalledTimes(0);
    // Ended and started again while the timer's own read runs: still one timer.
    refresh.mockImplementationOnce(async () => {
      slots = [make("a", 3)];
      cards.draw();
      slots = running();
      cards.draw();
    });
    await vi.advanceTimersByTimeAsync(1000);
    expect([refresh.mock.calls.length, vi.getTimerCount()]).toEqual([1, 1]);
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS);
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  it("shows a cancelled draft plainly, with Try again", () => {
    start([make("a", 2, { draft_request: request("failed", { error: "You cancelled this draft" }) })]);
    expect([say("a"), act("a")!.textContent, part("a", ".st-np-say")!.className]).toEqual(["You cancelled this draft", "Try again", "st-np-say is-info"]);
  });

  it("shows why a cancel was refused only while the request stays as it was", async () => {
    start([make("a", 3, { draft_request: request("queued") })]);
    answer = () => ({ ok: false, status: 409, body: { error: { code: "conflict", message: "already started" } } });
    act("a")!.click();
    await settle();
    expect(say("a")).toContain("Could not cancel (already started)");
    expect(say("a")).not.toContain("may have started"); // the server said so itself
    slots = [make("a", 3, { draft_request: request("claimed", { claimed_at: "2026-12-21T17:59:00Z" }) })];
    cards.draw();
    expect(say("a")).toContain("Drafting text");
    slots = [make("a", 3, { draft_request: request("failed", { error: "The writer stopped early." }) })];
    cards.draw();
    expect(say("a")).toContain("The writer stopped early.");
  });

  it("keeps the card and the focus when a request that was running already lands", async () => {
    start([make("a", 3, { draft_request: request("queued") }), make("b", 4)]);
    act("a")!.focus();
    refresh.mockImplementationOnce(async () => void (slots = [make("a", 3, { has_draft: true }), make("b", 4)]));
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS);
    expect([shown(), say("a"), document.activeElement === act("a")]).toEqual([["a", "b"], "The draft is here.", true]);
  });

  it("stops waiting for the picture of a card that is drawn anew or goes", () => {
    const watched = new Set<Element>();
    vi.stubGlobal("IntersectionObserver", class {
      observe(box: Element) { watched.add(box); }
      unobserve(box: Element) { watched.delete(box); }
      disconnect() {}
    });
    try {
      const visual = { rev: "r1" };
      start([make("a", 3, { visual }), make("b", 4, { visual })]);
      expect(watched.size).toBe(2);
      slots = [make("a", 3, { visual, title: "Another name" }), make("b", 4, { visual, state: "skipped" })];
      cards.draw();
      expect([...watched]).toEqual([part("a", ".st-np-pic")]);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("names an expert post by the topic it was asked with", () => {
    expect(cardTitle(make("x", 9, { kind: "expert", title: null, topic: null }))).toBe("Expert post, no topic yet");
    expect(cardTitle(make("x", 9, { kind: "expert", title: null, topic: null, draft_request: { state: "queued", topic: "Kettles" } }))).toBe("Kettles");
  });

  it("gives an expert post the idea line, and keeps no second Draft button for it", () => {
    start([make("x", 9, { kind: "expert", title: null }), make("a", 3)]);
    const other = part("a", ".st-np-open");
    act("x")!.click();
    expect(pick.mock.calls[0]![0]).toMatchObject({ id: "x" });
    picking = "x";
    cards.draw();
    expect([act("x")!.textContent, act("x")!.disabled]).toEqual(["Type its topic above", true]);
    expect(part("a", ".st-np-open")).toBe(other); // an unchanged card keeps its node
  });
});

describe("the style rules", () => {
  const rule = (selector: string) => css.split(`\n${selector} {`)[1]?.split("}")[0] ?? "";

  it("keeps the box around the pop-up's tabs", () => {
    for (const part of ["display: inline-flex", "padding: 2px", "border: 1px solid var(--inner-line)", "background: var(--inner)"]) expect(rule(".sv-tabs")).toContain(part);
  });

  it("shows a card's picture whole, at 16 by 9 at every width", () => {
    expect(rule(".st-np-pic")).toContain("aspect-ratio: 16 / 9");
    expect(css).not.toMatch(/\.st-np-pic \{[^}]*[; ]height:/);
  });
});
