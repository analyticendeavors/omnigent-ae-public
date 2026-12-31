// The YouTube comments inbox (socialComments.ts, 2026-12-09): the Comments tab's answer cards
// (option C, 2026-12-09), the generic picker, the empty state and the compact card's tile,
// against a stubbed server.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SocialComment, SocialComments } from "../src/api";
import { age, checkedLine, commentsPane, commentsTileText, nextAfter, ordered, queuedLabel, THREE_COLUMNS_PX, TWO_COLUMNS_PX } from "../src/socialComments";
import css from "../src/style.css?raw";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

const NOW = Date.parse("2026-12-10T00:15:00Z");
const DAY = 86_400_000;
const ago = (days: number) => new Date(NOW - days * DAY).toISOString();

const comment = (id: string, fields: Partial<SocialComment> = {}): SocialComment => ({
  id,
  channel: "hc",
  thread: `t-${id}`,
  parent: `t-${id}`,
  video: "aaaaaaaaaaa",
  video_title: "Dynamic RLS in Power BI",
  author: "@viewer",
  text: "Nice video",
  published_at: ago(3),
  likes: 0,
  follow_up: false,
  kind: "thanks",
  draft: "Thanks for watching!",
  options: null,
  needs: null,
  state: "open",
  error: null,
  redrafting: false,
  ...fields,
});

function data(items: SocialComment[], fields: Partial<SocialComments> = {}): SocialComments {
  const counts = { question: 0, remark: 0, thanks: 0, generic: 0, noise: 0, unclassified: 0 };
  for (const item of items) counts[item.kind ?? "unclassified"] += 1;
  return {
    items,
    counts,
    checked_at: { ae: new Date(NOW - 5 * 60_000).toISOString(), hc: null },
    month: { replied: 7, skipped: 2 },
    ...fields,
  };
}

const GENERIC = comment("g1", {
  kind: "generic",
  draft: null,
  options: ["Thanks, glad it helped!", "Appreciate you watching.", "Thanks for the kind words!"],
  text: "This video explains dynamic RLS in a clear way.",
});
const QUESTION_OLD = comment("q-old", { kind: "question", channel: "ae", published_at: ago(10), text: "How do I share the deck?", draft: "Here is the deck: [link]", needs: "a link to the deck" });
/** The same card with nothing left to fill in, for the tests that send it. */
const QUESTION_FILLED = { ...QUESTION_OLD, draft: "Here is the deck.", needs: null };
const QUESTION_NEW = comment("q-new", { kind: "question", published_at: ago(2), text: "Does this work in Fabric?", draft: "Yes, it does." });
const THANKS = comment("t1");
const NOISE = comment("n1", { kind: "noise", text: "12:34", draft: null });

interface Call {
  method: string;
  path: string;
  body?: unknown;
}

/** The text the stubbed server gives back for Cancel send. */
let cancelled = "";

function setup(first: SocialComments) {
  let answer = first;
  const calls: Call[] = [];
  const reads: unknown[] = [];
  const holds: Promise<void>[] = [];
  let fails = 0;
  let replies: (call: Call) => unknown = () => undefined;
  const request = vi.fn(async (call: Call) => {
    calls.push(call);
    const held = holds.shift();
    if (held) await held;
    if (fails > 0) {
      fails -= 1;
      return { ok: false, status: 500, body: { error: { code: "x", message: "down" } } };
    }
    const body = replies(call) ?? (call.path.endsWith("/cancel") ? { ok: true, text: cancelled } : { ok: true });
    return { ok: true, status: 200, body };
  });
  const opened: string[] = [];
  let refuses: (url: string) => boolean = () => false;
  const openExternal = vi.fn(async (url: string) => {
    if (refuses(url)) throw new Error("Link is not allowed");
    opened.push(url);
  });
  const context = { view: "fabric", server: { request }, navigation: { openExternal } } as unknown as ExtensionContext;
  const pane = commentsPane({
    context,
    refresh: async (fresh?: boolean) => {
      reads.push(fresh);
      // A read is always a new answer, as the real one is.
      pane.draw({ ...answer }, null, false);
    },
    channelName: (channel) => (channel === "ae" ? "Analytic Endeavors" : "Second Co"),
    tz: () => "America/Los_Angeles",
  });
  document.body.append(pane.pills, pane.node);
  pane.draw(first, null, false);
  return {
    pane,
    calls,
    reads,
    opened,
    /** Which addresses the host refuses to open. */
    refuse: (value: (url: string) => boolean) => {
      refuses = value;
    },
    /** What the server answers to a call (undefined: the default). */
    answerWith: (value: (call: Call) => unknown) => {
      replies = value;
    },
    next: (value: SocialComments) => {
      answer = value;
    },
    /** Make the next server call fail. */
    failNext: () => {
      fails += 1;
    },
    /** Hold the next server call until the returned function is called. */
    hold: () => {
      let release = () => {};
      holds.push(
        new Promise<void>((resolve) => {
          release = resolve;
        }),
      );
      return release;
    },
  };
}

const q = (sel: string) => document.querySelector<HTMLElement>(sel);
const all = (sel: string) => [...document.querySelectorAll<HTMLElement>(sel)];
const buttonNamed = (label: string) => all("button").find((b) => b.textContent === label) as HTMLButtonElement;
const flush = () => new Promise<void>((resolve) => {
  setTimeout(resolve, 0);
});

beforeEach(() => {
  document.body.replaceChildren();
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
});

describe("words", () => {
  it("names the age, the check times and the tile", () => {
    expect(age(ago(10), NOW)).toBe("10 d");
    expect(age(ago(45), NOW)).toBe("1 mo");
    expect(age(new Date(NOW - 3 * 3_600_000).toISOString(), NOW)).toBe("3 h");
    expect(checkedLine(data([]), "America/Los_Angeles")).toBe("Checked 4:10 PM, next check 4:25 PM.");
    expect(checkedLine(data([], { checked_at: { ae: null, hc: null } }))).toContain("Not checked yet");
    expect(commentsTileText(data([THANKS, GENERIC]), null)).toEqual({ value: "2", note: "to reply", hot: true });
    expect(commentsTileText(data([]), null)).toEqual({ value: "0", note: "all caught up", hot: false });
    expect(commentsTileText(null, new Error("x")).note).toBe("could not be read");
  });

  it("leaves queued and sending replies out of the count to reply (review round 1)", () => {
    const queued = comment("s", { state: "queued", reply: "On its way" });
    expect(commentsTileText(data([THANKS, queued]), null)).toEqual({ value: "1", note: "to reply, 1 sending", hot: true });
    expect(commentsTileText(data([queued]), null)).toEqual({ value: "0", note: "all caught up, 1 sending", hot: false });
    // The server's counts win: it also counts rows left out to fit the answer.
    expect(commentsTileText(data([THANKS], { to_reply: 40, sending: 2, more: 39 }), null).note).toBe("to reply, 2 sending");
    expect(commentsTileText(data([THANKS], { to_reply: 40, sending: 2, more: 39 }), null).value).toBe("40");
  });

  it("says when the worker last checked once a queued reply waits past 45 minutes", () => {
    const at = (minutes: number) => ({ ae: new Date(NOW - minutes * 60_000).toISOString(), hc: null });
    expect(queuedLabel(data([], { checked_at: at(44) }), NOW)).toBe("Posts at the next check, within 15 minutes");
    expect(queuedLabel(data([], { checked_at: at(50) }), NOW)).toBe("Waiting to post: the box last checked 50 min ago");
    expect(queuedLabel(data([], { checked_at: { ae: null, hc: null } }), NOW)).toBe("Posts at the next check, within 15 minutes");
  });

  it("orders questions oldest first, then generic, thanks and remarks, new, noise", () => {
    const items = [THANKS, NOISE, GENERIC, QUESTION_OLD, QUESTION_NEW, comment("u", { kind: null })];
    // The server sends questions first and oldest first; the list keeps that order within a group.
    const fromServer = [QUESTION_OLD, QUESTION_NEW, ...items.filter((i) => i.kind !== "question")];
    expect(ordered(fromServer).map((i) => i.id)).toEqual(["q-old", "q-new", "g1", "t1", "u", "n1"]);
    expect(nextAfter(fromServer, "q-new")).toBe("g1");
    expect(nextAfter(fromServer, "n1")).toBe("q-old");
    expect(nextAfter([THANKS], "t1")).toBeNull();
    // Hidden noise is never the next card (review round 1).
    expect(nextAfter(fromServer, "u", (i) => i.kind !== "noise")).toBe("q-old");
  });
});

/** A card by its comment id, and a thing inside it. */
const card = (id: string) => q(`.ytc-card[data-comment="${id}"]`)!;
const inCard = (id: string, sel: string) => card(id).querySelector<HTMLElement>(sel);
const buttonIn = (id: string, label: string) => [...card(id).querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === label) as HTMLButtonElement;

/** The rule body of *selector* inside the `@container ytc (min-width: N px)` block, or the top level. */
function gridRule(min: number | null): string {
  const scope = min === null ? css : (css.split(`@container ytc (min-width: ${min}px) {`)[1] ?? "");
  const at = scope.indexOf(".ytc-grid {");
  return at < 0 ? "" : scope.slice(at, scope.indexOf("}", at));
}

describe("the Comments tab", () => {
  it("draws one answer card per comment in list order, noise behind its pill", () => {
    setup(data([QUESTION_OLD, QUESTION_NEW, GENERIC, THANKS, NOISE]));
    expect(all(".ytc-card").map((n) => n.dataset.comment)).toEqual(["q-old", "q-new", "g1", "t1"]);
    expect(all(".ytc-pill:not([hidden])").map((n) => n.textContent)).toEqual(["2 questions", "1 generic", "1 thanks", "1 hidden"]);
    expect(card("q-old").classList.contains("is-q")).toBe(true);
    expect(card("t1").classList.contains("is-q")).toBe(false);
    expect(inCard("q-old", ".ytc-ch-ae")!.textContent).toBe("AE");
    expect(inCard("q-old", ".ytc-meta .ytc-author")!.textContent).toBe("@viewer");
    expect(inCard("q-old", ".ytc-meta .ytc-age")!.textContent).toBe("10 d");
    expect(inCard("q-old", ".ytc-video")!.textContent).toBe("Dynamic RLS in Power BI");
    expect(inCard("q-old", ".ytc-text")!.textContent).toBe("How do I share the deck?");
    expect(inCard("q-old", ".ytc-needs")!.textContent).toBe("Fill in [link] to send: a link to the deck");
    expect(buttonIn("q-old", "Send now").disabled).toBe(true);
    expect((inCard("q-old", ".ytc-text-in") as HTMLTextAreaElement).value).toBe("Here is the deck: [link]");
    expect([...card("q-old").querySelectorAll(".ytc-acts button")].map((b) => b.textContent)).toEqual(["Send now", "New replies", "Skip"]);
    expect(buttonIn("q-old", "Send now").title).toBe("Post as Analytic Endeavors after 5 seconds to undo");
    expect(buttonIn("q-new", "Send now").title).toBe("Post as Second Co after 5 seconds to undo");
    expect(buttonIn("q-old", "New replies").title).not.toBe("");
    // No Open in Studio: the host opens no studio.youtube.com link without a core patch.
    expect(q(".ytc-studio")).toBeNull();
    buttonNamed("1 hidden").click();
    expect(all(".ytc-card").map((n) => n.dataset.comment)).toEqual(["q-old", "q-new", "g1", "t1", "n1"]);
    expect(q(".ytc-listfoot")!.textContent).toContain("This month: 7 replied, 2 skipped.");
  });

  it("lays the grid out in 3, 2 and 1 columns by the pane's own width", () => {
    // jsdom has no layout: the rules themselves are the check. The pane is a size container,
    // so the columns follow the panel, not the window.
    expect(css).toMatch(/\.ytc \{[^}]*container: ytc \/ inline-size;/);
    expect(gridRule(null)).toContain("grid-template-columns: minmax(0, 1fr);");
    expect(gridRule(TWO_COLUMNS_PX)).toContain("grid-template-columns: repeat(2, minmax(0, 1fr));");
    expect(gridRule(THREE_COLUMNS_PX)).toContain("grid-template-columns: repeat(3, minmax(0, 1fr));");
    expect(TWO_COLUMNS_PX).toBeLessThan(THREE_COLUMNS_PX);
    // A phone (390 px, a pane of about 366) is under the two-column break.
    expect(TWO_COLUMNS_PX).toBeGreaterThan(390);
    // The grid scrolls inside the pane, not the dialog.
    expect(css).toMatch(/\.ytc-scroll \{[^}]*overflow-y: auto;/);
  });

  it("draws comment text as text, never as markup", () => {
    setup(data([comment("x", { kind: "question", author: "<img src=x onerror=alert(1)>", text: "<b>bold</b>", video_title: "<i>t</i>" })]));
    expect(document.querySelector("img, b:not(.ytc-author), .ytc-card i")).toBeNull();
    expect(inCard("x", ".ytc-text")!.textContent).toBe("<b>bold</b>");
    expect(inCard("x", ".ytc-author")!.textContent).toBe("<img src=x onerror=alert(1)>");
  });

  it("sends the edited reply, then moves focus to the next card's reply box", async () => {
    const t = setup(data([QUESTION_OLD, QUESTION_NEW, THANKS]));
    const area = inCard("q-old", ".ytc-text-in") as HTMLTextAreaElement;
    area.value = "Deck: https://example.com/deck";
    area.dispatchEvent(new Event("input"));
    t.next(data([{ ...QUESTION_OLD, state: "queued" }, QUESTION_NEW, THANKS]));
    buttonIn("q-old", "Send now").click();
    await flush();
    expect(t.calls.at(-1)).toEqual({ method: "POST", path: "/v1/ae/social/comments/send", body: { id: "q-old", text: "Deck: https://example.com/deck", close: false } });
    expect(document.activeElement).toBe(inCard("q-new", ".ytc-text-in"));
    expect(card("q-new").classList.contains("is-edit")).toBe(true);
    expect(inCard("q-old", ".ytc-toast")!.textContent).toContain("Posts at the next check, within 15 minutes");
    expect(buttonIn("q-old", "Send now")).toBeUndefined();
  });

  it("moves focus to the first card when no open card follows", async () => {
    const t = setup(data([THANKS]));
    t.next(data([comment("t9")]));
    buttonIn("t1", "Skip").click();
    await flush();
    expect(document.activeElement).toBe(inCard("t9", ".ytc-text-in"));
  });

  it("keeps a typed edit in one card across a read that redraws another", () => {
    const t = setup(data([QUESTION_OLD, THANKS]));
    const area = inCard("q-old", ".ytc-text-in") as HTMLTextAreaElement;
    area.focus();
    area.value = "half a thought";
    area.dispatchEvent(new Event("input"));
    const thanks = card("t1");
    t.pane.draw(data([QUESTION_OLD, { ...THANKS, draft: "Thanks again!" }, comment("t2")]), null, false);
    expect(card("t1")).not.toBe(thanks);
    expect((inCard("t1", ".ytc-text-in") as HTMLTextAreaElement).value).toBe("Thanks again!");
    expect(inCard("q-old", ".ytc-text-in")).toBe(area);
    expect(area.value).toBe("half a thought");
    expect(document.activeElement).toBe(area);
    // Rebuilt for a change of its own, a card keeps the typed text by its id.
    t.pane.draw(data([{ ...QUESTION_OLD, needs: "the slide link" }, THANKS]), null, false);
    expect(inCard("q-old", ".ytc-text-in")).not.toBe(area);
    expect((inCard("q-old", ".ytc-text-in") as HTMLTextAreaElement).value).toBe("half a thought");
  });

  it("opens the card focus goes into and closes the one it left", () => {
    setup(data([QUESTION_OLD, QUESTION_NEW]));
    const first = inCard("q-old", ".ytc-text-in") as HTMLTextAreaElement;
    first.focus();
    expect(card("q-old").classList.contains("is-edit")).toBe(true);
    buttonIn("q-old", "Skip").focus();
    expect(card("q-old").classList.contains("is-edit")).toBe(true);
    (inCard("q-new", ".ytc-text-in") as HTMLTextAreaElement).focus();
    expect(card("q-old").classList.contains("is-edit")).toBe(false);
    expect(card("q-new").classList.contains("is-edit")).toBe(true);
  });

  it("shows an unclassified comment with Writing a suggestion and no Send", () => {
    setup(data([comment("u", { kind: null, draft: null, text: "First!" })]));
    expect(inCard("u", ".ytc-text")!.textContent).toBe("First!");
    expect(inCard("u", ".ytc-writing")!.textContent).toBe("No replies yet. The box writes them at the next 15 minute check.");
    expect(inCard("u", ".ytc-text-in")).toBeNull();
    expect([...card("u").querySelectorAll("button")].map((b) => b.textContent).filter((t) => t?.startsWith("Send"))).toEqual([]);
    expect(card("u").classList.contains("is-q")).toBe(false);
    buttonIn("u", "Write my own").click();
    expect(inCard("u", ".ytc-text-in")).not.toBeNull();
    expect(document.activeElement).toBe(inCard("u", ".ytc-text-in"));
  });

  it("names a failed send and lets it go again", () => {
    setup(data([comment("e", { kind: "question", state: "error", error: "quota exceeded" })]));
    expect(inCard("e", ".notice-error")!.textContent).toBe("quota exceeded");
    expect(inCard("e", ".chip-warn")!.textContent).toBe("Failed");
    expect(buttonIn("e", "Send now").disabled).toBe(false);
  });

  it("cancels a queued send and puts its text back in the reply box (review round 1)", async () => {
    const queued = comment("q1", { kind: "question", state: "queued", reply: "My words", draft: "Suggested" });
    const t = setup(data([queued, THANKS], { checked_at: { ae: new Date(NOW - 60 * 60_000).toISOString(), hc: null } }));
    expect(inCard("q1", ".ytc-toast span")!.textContent).toBe("Waiting to post: the box last checked 60 min ago");
    expect(inCard("q1", ".ytc-draft .ytc-body")!.textContent).toBe("My words");
    expect(buttonIn("q1", "Send now")).toBeUndefined();
    cancelled = "My words";
    t.next(data([{ ...queued, state: "open", reply: null }, THANKS]));
    buttonIn("q1", "Cancel send").click();
    await flush();
    expect(t.calls.at(-1)).toEqual({ method: "POST", path: "/v1/ae/social/comments/cancel", body: { id: "q1" } });
    const area = inCard("q1", ".ytc-text-in") as HTMLTextAreaElement;
    expect(area.value).toBe("My words");
    expect(document.activeElement).toBe(area);
  });

  it("reads again after every change, waiting out a read already in flight", async () => {
    const t = setup(data([THANKS, comment("t2")]));
    t.next(data([comment("t2")]));
    buttonIn("t1", "Skip").click();
    await flush();
    expect(t.reads).toEqual([true]);
  });

  it("says all caught up with the check times and the month", () => {
    setup(data([]));
    expect(q(".ytc-empty b")!.textContent).toBe("All caught up");
    expect(q(".ytc-empty")!.textContent).toContain("Checked 4:10 PM, next check 4:25 PM. This month: 7 replied, 2 skipped.");
    expect(q(".ytc-grid")!.hidden).toBe(true);
    expect(q(".ytc-counts")!.hidden).toBe(true);
  });

  it("draws the same cards on a phone (the grid goes to one column by width)", () => {
    const t = setup(data([QUESTION_OLD, THANKS]));
    const area = inCard("q-old", ".ytc-text-in");
    t.pane.draw(data([QUESTION_OLD, THANKS]), null, true);
    expect(all(".ytc-card")).toHaveLength(2);
    expect(inCard("q-old", ".ytc-text-in")).toBe(area);
  });
});

describe("review round 1", () => {
  it("leaves focus where it moved while an action was in flight", async () => {
    const t = setup(data([QUESTION_OLD, QUESTION_NEW, THANKS]));
    t.next(data([QUESTION_NEW, THANKS]));
    (inCard("q-old", ".ytc-text-in") as HTMLTextAreaElement).focus();
    const release = t.hold();
    buttonIn("q-old", "Skip").click();
    const elsewhere = inCard("t1", ".ytc-text-in") as HTMLTextAreaElement;
    elsewhere.focus();
    release();
    await flush();
    expect(t.calls.at(-1)!.path).toBe("/v1/ae/social/comments/skip");
    expect(document.activeElement).toBe(elsewhere);
  });

  it("still sends when another card's Send is pressed while one card is expanded (phone)", async () => {
    const t = setup(data([QUESTION_OLD, QUESTION_NEW, THANKS]));
    (inCard("q-old", ".ytc-text-in") as HTMLTextAreaElement).focus();
    expect(card("q-old").classList.contains("is-edit")).toBe(true);
    const send = buttonIn("q-new", "Send now");
    // A tap: pointer-down focuses the button. A card being answered changes colours only (no
    // sizes, checked below), so the button does not move before pointer-up and the click.
    send.dispatchEvent(new Event("pointerdown", { bubbles: true }));
    send.focus();
    expect(card("q-new").classList.contains("is-edit")).toBe(true);
    for (const rule of css.match(/\.ytc-card[^{}]*\.is-edit[^{}]*\{[^}]*\}/g) ?? []) expect(rule).not.toMatch(/height|padding|margin|width/);
    send.dispatchEvent(new Event("pointerup", { bubbles: true }));
    send.click();
    await flush();
    expect(t.calls.at(-1)).toEqual({ method: "POST", path: "/v1/ae/social/comments/send", body: { id: "q-new", text: "Yes, it does.", close: false } });
  });

  it("takes one action per card at a time and disables its buttons meanwhile", async () => {
    const t = setup(data([QUESTION_FILLED, THANKS]));
    t.next(data([{ ...QUESTION_OLD, state: "queued" }, THANKS]));
    const release = t.hold();
    buttonIn("q-old", "Send now").click();
    const skip = buttonIn("q-old", "Skip");
    expect(skip.disabled).toBe(true);
    expect(buttonIn("q-old", "New replies").disabled).toBe(true);
    expect(buttonIn("t1", "Skip").disabled).toBe(false);
    skip.disabled = false;
    skip.click();
    release();
    await flush();
    expect(t.calls.map((c) => c.path)).toEqual(["/v1/ae/social/comments/send"]);
  });

  it("shows a suggestion that arrives for a card left in Write my own with nothing typed", () => {
    const t = setup(data([comment("u", { kind: null, draft: null }), comment("v", { kind: null, draft: null })]));
    buttonIn("u", "Write my own").click();
    buttonIn("v", "Write my own").click();
    const typed = inCard("v", ".ytc-text-in") as HTMLTextAreaElement;
    typed.value = "already writing";
    typed.dispatchEvent(new Event("input"));
    t.pane.draw(data([comment("u", { kind: "question", draft: "Here it is" }), comment("v", { kind: "question", draft: "Other" })]), null, false);
    expect((inCard("u", ".ytc-text-in") as HTMLTextAreaElement).value).toBe("Here it is");
    expect(buttonIn("u", "New replies")).toBeTruthy();
    expect((inCard("v", ".ytc-text-in") as HTMLTextAreaElement).value).toBe("already writing");
  });

  it("keeps keyboard focus on the noise toggle across its redraw", () => {
    setup(data([THANKS, NOISE]));
    const toggle = buttonNamed("1 hidden");
    toggle.focus();
    toggle.click();
    expect(document.activeElement).toBe(toggle);
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    expect(all(".ytc-card").map((n) => n.dataset.comment)).toEqual(["t1", "n1"]);
    toggle.click();
    expect(document.activeElement).toBe(toggle);
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
  });

  it("names the author in the reply labels and says Sent or Skipped aloud", async () => {
    const t = setup(data([comment("a", { kind: "question", author: "@ann" }), { ...GENERIC, author: "@gus" }, THANKS]));
    expect(inCard("a", ".ytc-text-in")!.getAttribute("aria-label")).toContain("Reply to @ann");
    expect(inCard("g1", ".ytc-text-in")!.getAttribute("aria-label")).toContain("@gus");
    const live = q(".ytc-live")!;
    expect(live.getAttribute("aria-live")).toBe("polite");
    t.next(data([{ ...GENERIC, author: "@gus" }, THANKS]));
    buttonIn("a", "Send now").click();
    await flush();
    expect(live.textContent).toBe("Posting in 5 seconds. Undo is on its card.");
    t.next(data([THANKS]));
    buttonIn("g1", "Skip").click();
    await flush();
    expect(live.textContent).toBe("Skipped");
  });

  it("says all caught up above the hidden count when only noise is open", () => {
    setup(data([NOISE]));
    expect(q(".ytc-empty b")!.textContent).toBe("All caught up");
    const foot = q(".ytc-listfoot")!;
    expect(foot.hidden).toBe(false);
    expect(foot.textContent).toBe("Hidden: 1 noise comment (timestamps, emoji and spam).");
    expect(q(".ytc-message")!.compareDocumentPosition(foot) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(all(".ytc-card")).toHaveLength(0);
  });

  it("gives the card buttons 44 px on a phone or touch screen and keeps 30 px on a desktop", () => {
    expect(css).toMatch(/\.ytc-card \.ytc-acts \.btn \{\s*min-height: 30px;/);
    expect(css).toMatch(/@media \(pointer: coarse\), \(max-width: 560px\) \{\s*\.ytc-card \.ytc-acts \.btn \{\s*min-height: 44px;/);
  });
});

describe("review round 2", () => {
  it("puts focus back on the control that started a failed action", async () => {
    const t = setup(data([QUESTION_FILLED, THANKS]));
    t.failNext();
    const send = buttonIn("q-old", "Send now");
    send.click();
    await flush();
    expect(q(".ytc-status .notice-error")!.textContent).toContain("That did not go through");
    expect(buttonIn("q-old", "Send now")).toBe(send);
    expect(send.disabled).toBe(false);
    expect(buttonIn("q-old", "Skip").disabled).toBe(false);
    expect(document.activeElement).toBe(send);
  });

  it("leaves focus on another card when a failed action ends", async () => {
    const t = setup(data([QUESTION_FILLED, THANKS]));
    t.failNext();
    const release = t.hold();
    buttonIn("q-old", "Send now").click();
    const elsewhere = inCard("t1", ".ytc-text-in") as HTMLTextAreaElement;
    elsewhere.focus();
    release();
    await flush();
    expect(q(".ytc-status .notice-error")!.textContent).toContain("That did not go through");
    expect(document.activeElement).toBe(elsewhere);
  });

});
