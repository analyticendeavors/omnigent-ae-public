// The comment cards' second round (2026-12-15, votes 1A, 2A, 3A): ready replies in one box, Send
// now with its undo, Quick thanks, the link to the comment, and a list read page by page.

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { COMMENT_PAGES_MAX, fetchSocialComments, type SocialComment, type SocialComments } from "../src/api";
import { commentsPane, POLL_MS, POSTED_MS } from "../src/socialComments";
import { batches, commentUrl, linesRepeat, newSet, pickLines, repliesOf, shownText, stepSet, typeInto, undoLeft, updateSet } from "../src/socialReplies";
import { quickItems } from "../src/socialQuickThanks";
import css from "../src/style.css?raw";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);

const NOW = Date.parse("2026-12-15T20:00:00Z");
const THREE = ["One, the first reply.", "Two, the second.", "Three."];
const TAKEN = "the box already took that reply and may be posting it; it cannot be cancelled";

const comment = (id: string, fields: Partial<SocialComment> = {}): SocialComment => ({
  id,
  channel: "ae",
  thread: id,
  parent: id,
  video: "dQw4w9WgXcQ",
  video_title: "Medallion in Fabric",
  author: `@${id}`,
  text: "Great job",
  published_at: "2026-12-01T00:00:00Z",
  likes: 0,
  follow_up: false,
  kind: "question",
  draft: THREE[0]!,
  options: null,
  needs: null,
  state: "open",
  error: null,
  redrafting: false,
  reply: null,
  replies: THREE,
  quick: false,
  hold_until: null,
  ...fields,
});

function data(items: SocialComment[], fields: Partial<SocialComments> = {}): SocialComments {
  const counts = { question: 0, remark: 0, thanks: 0, generic: 0, noise: 0, unclassified: 0 };
  for (const item of items) counts[item.kind ?? "unclassified"] += 1;
  return { items, counts, checked_at: { ae: "2026-12-15T19:55:00Z", hc: null }, month: { replied: 0, skipped: 0 }, live: true, next: null, ...fields };
}

interface Call {
  method: string;
  path: string;
  body?: { id?: string; text?: string; ids?: string[]; items?: { id: string; text: string }[] };
}

/** A pane on a small working server: a send is held 5 seconds, a cancel gives the text back. */
function setup(first: SocialComments) {
  let now = first;
  const calls: Call[] = [];
  const opened: string[] = [];
  const server = { refuse: {} as Record<string, string>, down: false, lateCancel: false, no: 0, unread: false, slow: 0, skew: 0, lose: (_call: Call) => false, refusedLink: (_url: string) => false };
  const change = (id: string, fields: Partial<SocialComment>) => {
    now = { ...now, items: now.items.map((item) => (item.id === id ? { ...item, ...fields } : item)) };
  };
  const answer = (call: Call): unknown => {
    const body = call.body ?? {};
    const what = call.path.split("/").at(-1);
    const until = new Date(Date.now() + 5_000 + server.skew).toISOString();
    if (what === "send") {
      change(body.id!, { state: "queued", reply: body.text!, hold_until: until });
      return { ok: true, hold_until: until };
    }
    if (what === "cancel") {
      const text = now.items.find((item) => item.id === body.id)!.reply!;
      change(body.id!, { state: "open", reply: null, hold_until: null });
      return { ok: true, text };
    }
    if (what === "send-many") {
      const refused = body.items!.filter((item) => server.refuse[item.id]).map((item) => ({ id: item.id, error: server.refuse[item.id] }));
      const sent = body.items!.filter((item) => !server.refuse[item.id]);
      for (const item of sent) change(item.id, { state: "queued", reply: item.text, hold_until: until });
      return { ok: true, sent: sent.map((item) => item.id), refused, hold_until: until };
    }
    if (what === "cancel-many") {
      if (server.lateCancel) return { ok: true, cancelled: [], refused: body.ids!.map((id) => ({ id, error: TAKEN })) };
      for (const id of body.ids!) change(id, { state: "open", reply: null, hold_until: null });
      return { ok: true, cancelled: body.ids, refused: [] };
    }
    if (what === "redraft") change(body.id!, { redrafting: true });
    return { ok: true };
  };
  const context = {
    view: "fabric",
    server: {
      request: vi.fn(async (call: Call) => {
        calls.push(call);
        if (server.down) return { ok: false, status: 500, body: { error: { code: "x", message: "down" } } };
        if (server.lateCancel && call.path.endsWith("/cancel")) return { ok: false, status: 409, body: { error: { code: "comments", message: TAKEN } } };
        if (server.no && call.path.includes("/send")) return { ok: false, status: server.no, body: { error: { code: "comments", message: "that comment is not open any more" } } };
        const body = answer(call);
        if (server.slow) await new Promise((resolve) => setTimeout(resolve, server.slow));
        // Done on the server, and the answer lost on the way back.
        if (server.lose(call)) throw new Error("the connection dropped");
        return { ok: true, status: 200, body };
      }),
    },
    navigation: {
      openExternal: vi.fn(async (url: string) => {
        if (server.refusedLink(url)) throw new Error("not allowed");
        opened.push(url);
      }),
    },
  } as unknown as ExtensionContext;
  let last = first;
  const refresh = vi.fn(async () => {
    // A failed read hands the last answer over again; a good one is always a new answer.
    if (server.unread) return pane.draw(last, new Error("no network"), false);
    last = { ...now };
    pane.draw(last, null, false);
  });
  const pane = commentsPane({ context, refresh, channelName: () => "Analytic Endeavors", tz: () => "America/Los_Angeles" });
  document.body.append(pane.pills, pane.node);
  pane.draw(now, null, false);
  return {
    pane,
    calls,
    opened,
    server,
    refresh,
    change,
    /** Swap what the server has, and read it. */
    read: (value: SocialComments) => {
      now = value;
      last = { ...now };
      pane.draw(last, null, false);
    },
  };
}

const q = (sel: string) => document.querySelector<HTMLElement>(sel);
const all = (sel: string) => [...document.querySelectorAll<HTMLElement>(sel)];
const card = (id: string) => q(`.ytc-card[data-comment="${id}"]`)!;
const box = (id: string) => card(id).querySelector<HTMLTextAreaElement>(".ytc-text-in")!;
const named = (root: HTMLElement, label: string) => [...root.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === label)!;
const stepWords = (id: string) => card(id).querySelector(".ytc-step-n")?.textContent;
const settle = () => vi.advanceTimersByTimeAsync(1);
const key = (node: HTMLElement, name: string, shiftKey = false) => {
  const event = new KeyboardEvent("keydown", { key: name, shiftKey, bubbles: true, cancelable: true });
  node.dispatchEvent(event);
  return event;
};
const type = (area: HTMLTextAreaElement, text: string) => {
  area.value = text;
  area.dispatchEvent(new Event("input"));
};

beforeEach(() => {
  document.body.replaceChildren();
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
});

describe("ready replies", () => {
  it("swaps with Tab up to the last reply, and back with Shift and Tab", () => {
    setup(data([comment("a")]));
    box("a").focus();
    expect(box("a").value).toBe(THREE[0]);
    expect(stepWords("a")).toBe("Reply 1 of 3");
    expect(key(box("a"), "Tab").defaultPrevented).toBe(true);
    expect(box("a").value).toBe(THREE[1]);
    key(box("a"), "Tab");
    expect(stepWords("a")).toBe("Reply 3 of 3");
    expect(card("a").querySelectorAll(".ytc-dots i.is-on")).toHaveLength(1);
    expect(q(".ytc-live")!.textContent).toBe("Reply 3 of 3: Three.");
    key(box("a"), "Tab", true);
    expect(box("a").value).toBe(THREE[1]);
  });

  it("lets Tab leave the box after the last reply, and Shift and Tab before the first", () => {
    setup(data([comment("a")]));
    const keys = () => card("a").querySelector(".ytc-keys")!.textContent;
    box("a").focus();
    expect(key(box("a"), "Tab", true).defaultPrevented).toBe(false);
    expect([box("a").value, keys()]).toEqual([THREE[0], "Tab next"]);
    key(box("a"), "Tab");
    key(box("a"), "Tab");
    expect([box("a").value, keys()]).toEqual([THREE[2], "Tab leaves"]);
    expect(key(box("a"), "Tab").defaultPrevented).toBe(false);
    expect(box("a").value).toBe(THREE[2]);
  });

  it("swaps with the chevrons, which are named", () => {
    setup(data([comment("a")]));
    const [back, next] = [...card("a").querySelectorAll<HTMLButtonElement>(".ytc-nav-btn")];
    expect([back!.title, next!.getAttribute("aria-label")]).toEqual(["Previous reply", "Next reply"]);
    next!.click();
    expect(box("a").value).toBe(THREE[1]);
    back!.click();
    back!.click();
    expect(box("a").value).toBe(THREE[2]);
  });

  it("lets Tab go on as normal after Escape, both ways, until the box is used again", () => {
    setup(data([comment("a")]));
    box("a").focus();
    // The dialog leaves this Escape to the box (dialog.ts looks for the mark).
    expect(box("a").hasAttribute("data-menu-open")).toBe(true);
    key(box("a"), "Escape");
    expect(document.activeElement).toBe(card("a").querySelector(".ytc-step"));
    expect(q(".ytc-live")!.textContent).toBe("Left the reply box. Tab moves on.");
    expect(box("a").hasAttribute("data-menu-open")).toBe(false);
    box("a").focus();
    expect(key(box("a"), "Tab", true).defaultPrevented).toBe(false);
    expect(box("a").value).toBe(THREE[0]);
    type(box("a"), "typing again");
    expect(key(box("a"), "Tab").defaultPrevented).toBe(true);
    expect(q(`#${box("a").getAttribute("aria-describedby")}`)!.textContent).toContain("Escape leaves the box");
  });

  it("leaves Tab alone and shows no step line with one reply or none", () => {
    setup(data([comment("one", { replies: ["Only."] }), comment("none", { replies: [], draft: null })]));
    for (const id of ["one", "none"]) {
      expect(card(id).querySelector(".ytc-step")).toBeNull();
      box(id).focus();
      expect(key(box(id), "Tab").defaultPrevented).toBe(false);
      expect(box(id).hasAttribute("data-menu-open")).toBe(false);
    }
    expect(named(card("none"), "Send now").disabled).toBe(true);
  });

  it("keeps an edited reply while swapping, through a read and when new replies arrive", () => {
    const t = setup(data([comment("a")]));
    box("a").focus();
    type(box("a"), "My own words");
    key(box("a"), "Tab");
    key(box("a"), "Tab", true);
    expect(box("a").value).toBe("My own words");
    t.read(data([comment("a", { likes: 4 })]));
    expect(box("a").value).toBe("My own words");
    t.read(data([comment("a", { replies: ["New 1", "New 2", "New 3"] })]));
    expect(box("a").value).toBe("My own words");
    expect(document.activeElement).toBe(box("a"));
    expect(stepWords("a")).toBe("Reply 1 of 4");
    key(box("a"), "Tab");
    expect(box("a").value).toBe("New 1");
  });

  it("shows the first new reply when nothing was typed", () => {
    const t = setup(data([comment("a")]));
    t.read(data([comment("a", { replies: ["New 1", "New 2", "New 3"] })]));
    expect(box("a").value).toBe("New 1");
    expect(stepWords("a")).toBe("Reply 1 of 3");
    expect(q(".ytc-live")!.textContent).toContain("3 new replies");
  });

  it("gives the box the height of its words without a scrollbar", () => {
    setup(data([comment("a")]));
    const grow = card("a").querySelector<HTMLElement>(".ytc-grow")!;
    expect(grow.dataset.value).toBe(THREE[0]);
    type(box("a"), "line\n".repeat(12));
    expect(grow.dataset.value).toBe("line\n".repeat(12));
    expect(css).toMatch(/\.ytc-grow::after \{\s*content: attr\(data-value\) " ";/);
  });

  it("keeps the set's rules apart from the page", () => {
    const set = newSet(["a", "b"]);
    stepSet(set, -1);
    expect(shownText(set)).toBe("b");
    typeInto(set, "b2");
    expect(updateSet(set, ["a", "b"])).toBe(false);
    expect(updateSet(set, ["c"])).toBe(true);
    expect(set.slots.map((slot) => slot.text)).toEqual(["b2", "c"]);
    expect(shownText(set)).toBe("b2");
  });
});

describe("New replies", () => {
  it("says they are being written, polls, and shows them when they arrive", async () => {
    const t = setup(data([comment("a")]));
    named(card("a"), "New replies").click();
    await settle();
    expect(t.calls.at(-1)).toMatchObject({ path: "/v1/ae/social/comments/redraft", body: { id: "a" } });
    expect(card("a").querySelector(".ytc-writing")!.textContent).toBe("Writing new replies. They arrive in under a minute.");
    expect(card("a").querySelector(".ytc-spin")).not.toBeNull();
    expect(named(card("a"), "New replies").disabled).toBe(true);
    const reads = t.refresh.mock.calls.length;
    t.change("a", { redrafting: false, replies: ["New 1", "New 2", "New 3"] });
    await vi.advanceTimersByTimeAsync(POLL_MS + 10);
    expect(t.refresh.mock.calls.length).toBe(reads + 1);
    expect(box("a").value).toBe("New 1");
    expect(card("a").querySelector(".ytc-writing")).toBeNull();
    await vi.advanceTimersByTimeAsync(POLL_MS * 4);
    expect(t.refresh.mock.calls.length).toBe(reads + 1);
  });

  it("says the next 15 minute check does it while the box is not live", () => {
    setup(data([comment("a", { redrafting: true })], { live: false }));
    expect(card("a").querySelector(".ytc-writing")!.textContent).toBe("New replies asked for. The box picks this up at the next 15 minute check.");
  });

  it("stops reading when the pane is gone", async () => {
    const t = setup(data([comment("a", { redrafting: true })]));
    t.pane.node.remove();
    await vi.advanceTimersByTimeAsync(POLL_MS * 10);
    expect(t.refresh).not.toHaveBeenCalled();
  });
});

describe("Send now", () => {
  it("counts down from hold_until, then posts, then says posted and leaves", async () => {
    const t = setup(data([comment("a"), comment("b")]));
    box("a").focus();
    key(box("a"), "Tab");
    named(card("a"), "Send now").click();
    await settle();
    expect(t.calls[0]).toEqual({ method: "POST", path: "/v1/ae/social/comments/send", body: { id: "a", text: THREE[1], close: false } });
    expect(card("a").querySelector(".ytc-toast")!.textContent).toBe("Posting in 5 secondsUndo");
    expect(card("a").querySelector(".ytc-acts")).toBeNull();
    expect(document.activeElement).toBe(box("b"));
    await vi.advanceTimersByTimeAsync(4_200);
    expect(card("a").querySelector(".ytc-toast")!.textContent).toBe("Posting in 1 secondUndo");
    await vi.advanceTimersByTimeAsync(1_000);
    expect(card("a").querySelector(".ytc-toast")!.textContent).toBe("Posting to YouTube");
    expect(document.activeElement).toBe(box("b"));
    t.read(data([comment("b")], { month: { replied: 1, skipped: 0 } }));
    expect(all(".ytc-card").map((c) => c.dataset.comment)).toEqual(["a", "b"]);
    expect(card("a").querySelector(".ytc-toast")!.textContent).toBe("Posted on YouTube");
    await vi.advanceTimersByTimeAsync(POSTED_MS + 50);
    expect(all(".ytc-card").map((c) => c.dataset.comment)).toEqual(["b"]);
  });

  it("puts the edited text back on Undo", async () => {
    const t = setup(data([comment("a"), comment("b")]));
    type(box("a"), "My own words");
    named(card("a"), "Send now").click();
    await settle();
    named(card("a"), "Undo").click();
    await settle();
    expect(t.calls.at(-1)).toEqual({ method: "POST", path: "/v1/ae/social/comments/cancel", body: { id: "a" } });
    expect(box("a").value).toBe("My own words");
    expect(document.activeElement).toBe(box("a"));
    expect(stepWords("a")).toBe("Reply 1 of 3");
  });

  it("says nothing is posted that was not: a card that leaves without a reply counted just goes", async () => {
    const t = setup(data([comment("a", { state: "queued", reply: "x" }), comment("b")]));
    t.read(data([comment("b")]));
    expect(all(".ytc-card").map((c) => c.dataset.comment)).toEqual(["b"]);
  });

  it("waits for the next check with Cancel send while the box is not live", async () => {
    setup(data([comment("a")], { live: false }));
    named(card("a"), "Send now").click();
    await vi.advanceTimersByTimeAsync(5_500);
    expect(card("a").querySelector(".ytc-toast")!.textContent).toBe("Posts at the next check, within 15 minutesCancel send");
    named(card("a"), "Cancel send").click();
    await settle();
    expect(box("a").value).toBe(THREE[0]);
  });

  it("shows why a send failed and keeps the text", async () => {
    const t = setup(data([comment("a")]));
    type(box("a"), "My own words");
    named(card("a"), "Send now").click();
    await settle();
    t.read(data([comment("a", { state: "error", error: "YouTube said no", hold_until: null })]));
    expect(card("a").querySelector(".notice-error")!.textContent).toBe("YouTube said no");
    expect(box("a").value).toBe("My own words");
    expect(named(card("a"), "Send now").disabled).toBe(false);
  });

  it("keeps the text when the server cannot be reached", async () => {
    const t = setup(data([comment("a")]));
    t.server.down = true;
    type(box("a"), "My own words");
    named(card("a"), "Send now").click();
    await settle();
    expect(q(".ytc-status .notice-error")!.textContent).toContain("did not go through");
    expect(box("a").value).toBe("My own words");
  });

  it("ends a window first seen in a read at the server's time or 5 seconds later, whichever is first", () => {
    const at = (ms: number) => ({ until: new Date(NOW + ms).toISOString(), start: 1_000 });
    expect(undoLeft(at(4_000), NOW, 1_000)).toBe(4_000);
    expect(undoLeft(at(-1), NOW, 1_000)).toBe(0);
    // This machine's clock is a minute behind the server's.
    expect(undoLeft(at(65_000), NOW, 4_000)).toBe(2_000);
    expect(undoLeft(at(65_000), NOW, 6_000)).toBe(0);
    expect(undoLeft({ until: "", start: 1_000 }, NOW, 1_000)).toBe(0);
  });

  it("says posting, with no Undo, when the answer comes after the window has closed", async () => {
    const t = setup(data([comment("a")]));
    t.server.slow = 6_000;
    named(card("a"), "Send now").click();
    await vi.advanceTimersByTimeAsync(6_010);
    expect(card("a").querySelector(".ytc-toast")!.textContent).toBe("Posting to YouTube");
    expect(named(card("a"), "Undo")).toBeUndefined();
  });

  it("counts from the press when this machine's clock is behind the server's", async () => {
    const t = setup(data([comment("a")]));
    t.server.skew = 60_000;
    t.server.slow = 3_000;
    named(card("a"), "Send now").click();
    await vi.advanceTimersByTimeAsync(3_010);
    expect(card("a").querySelector(".ytc-toast")!.textContent).toBe("Posting in 2 secondsUndo");
    await vi.advanceTimersByTimeAsync(2_200);
    expect(card("a").querySelector(".ytc-toast")!.textContent).toBe("Posting to YouTube");
    // The next read has the same hold: it does not open the window again.
    await t.refresh();
    expect(card("a").querySelector(".ytc-toast")!.textContent).toBe("Posting to YouTube");
  });

  it("keeps the whole 5 seconds when this machine's clock is ahead of the server's", async () => {
    const t = setup(data([comment("a")]));
    t.server.skew = -60_000;
    named(card("a"), "Send now").click();
    await settle();
    expect(card("a").querySelector(".ytc-toast")!.textContent).toBe("Posting in 5 secondsUndo");
  });

  it("says the reply is already going out when Undo is refused", async () => {
    const t = setup(data([comment("a")]));
    named(card("a"), "Send now").click();
    await settle();
    t.server.lateCancel = true;
    t.change("a", { state: "sending", hold_until: null });
    named(card("a"), "Undo").click();
    await settle();
    expect(q(".ytc-status .notice-error")!.textContent).toBe("That reply is already going out, so it could not be taken back.");
    expect(card("a").querySelector(".ytc-toast")!.textContent).toBe("Posting to YouTube");
  });

  it("shows a reply as sent when its answer was lost, with Undo while the window is open", async () => {
    const t = setup(data([comment("a"), comment("b")]));
    t.server.lose = () => true;
    t.server.slow = 2_000;
    named(card("a"), "Send now").click();
    await vi.advanceTimersByTimeAsync(2_010);
    expect(q(".ytc-status .notice-error")).toBeNull();
    expect(card("a").querySelector(".ytc-toast")!.textContent).toBe("Posting in 3 secondsUndo");
    t.server.slow = 6_000;
    named(card("b"), "Send now").click();
    await vi.advanceTimersByTimeAsync(6_010);
    expect(q(".ytc-status .notice-error")).toBeNull();
    expect(card("b").querySelector(".ytc-toast")!.textContent).toBe("Posting to YouTube");
  });

  it("says a reply may have gone out when the answer was lost and the list cannot be read", async () => {
    const t = setup(data([comment("a")]));
    t.server.lose = () => true;
    t.server.unread = true;
    named(card("a"), "Send now").click();
    await settle();
    expect(q(".ytc-status")!.textContent).toContain("No answer came back (the connection dropped), so this reply may have gone out.");
    expect(q(".ytc-status")!.textContent).not.toContain("did not go through");
  });
});

describe("a blank only the owner can fill in", () => {
  const BLANKS = ["Here it is: [link to the deck]. I used [recording tool].", "Which part are you on?", "See [link to the deck]."];
  const asks = (fields: Partial<SocialComment> = {}) => comment("a", { replies: BLANKS, draft: BLANKS[0]!, needs: "the deck's address and the recorder", ...fields });
  const send = () => named(card("a"), "Send now");
  const line = () => {
    const node = card("a").querySelector<HTMLElement>(".ytc-needs")!;
    return node.hidden ? null : node.textContent;
  };

  it("blocks Send now and says what to fill in", () => {
    const t = setup(data([asks()]));
    expect(send().disabled).toBe(true);
    expect(line()).toBe("Fill in [link to the deck], [recording tool] to send: the deck's address and the recorder");
    send().click();
    expect(t.calls).toEqual([]);
  });

  it("sends once every blank is filled in", async () => {
    const t = setup(data([asks()]));
    type(box("a"), "Here it is: youtu.be/x. I used [recording tool].");
    expect(send().disabled).toBe(true);
    expect(line()).toContain("Fill in [recording tool] to send");
    type(box("a"), "Here it is: youtu.be/x. I used Camtasia.");
    expect(send().disabled).toBe(false);
    expect(line()).toBeNull();
    send().click();
    await settle();
    expect(t.calls.find((call) => call.path.endsWith("/send"))!.body!.text).toBe("Here it is: youtu.be/x. I used Camtasia.");
  });

  it("lets brackets typed by hand through", () => {
    setup(data([asks()]));
    type(box("a"), "It is in the files [see the pinned comment].");
    expect(send().disabled).toBe(false);
    expect(line()).toBeNull();
  });

  it("unblocks on a reply without a blank, and blocks again on the next one that has it", () => {
    setup(data([asks()]));
    const next = card("a").querySelector<HTMLElement>('[aria-label="Next reply"]')!;
    next.click();
    expect(send().disabled).toBe(false);
    expect(line()).toBeNull();
    next.click();
    expect(send().disabled).toBe(true);
    expect(line()).toContain("Fill in [link to the deck] to send");
  });

  it("still knows an older reply's blank after new replies arrive around it", () => {
    const t = setup(data([asks()]));
    type(box("a"), "My words, then [link to the deck].");
    t.read(data([asks({ replies: THREE, needs: null })]));
    expect(box("a").value).toBe("My words, then [link to the deck].");
    expect(send().disabled).toBe(true);
  });

  it("keeps the needs line for replies that carry no blank at all", () => {
    setup(data([asks({ replies: THREE })]));
    expect(send().disabled).toBe(false);
    expect(line()).toBe("Needs from you: the deck's address and the recorder");
  });

  it("does not say the blanks twice when the box only named them", () => {
    setup(data([asks({ replies: [BLANKS[2]!], needs: "Fill in: [link to the deck]" })]));
    expect(line()).toBe("Fill in [link to the deck] to send");
  });

  it("gives Send now back when a card read during a failed send was rebuilt", async () => {
    const t = setup(data([asks({ replies: THREE, needs: null })]));
    t.server.down = true;
    const before = card("a");
    send().click();
    t.read(data([asks({ replies: THREE, needs: null, text: "Great job, edited" })]));
    expect(card("a")).not.toBe(before);
    expect(send().disabled).toBe(true);
    await settle();
    expect(send().disabled).toBe(false);
  });

  it("never joins Quick thanks, even when the server offers it", () => {
    const thanks = (id: string, replies: string[], needs: string | null = null) => comment(id, { kind: "thanks", quick: true, replies, draft: replies[0]!, needs });
    const items = [thanks("ok", ["Thanks for watching!"]), thanks("blank", ["Thank you!", "Thanks! [link to the deck]"]), thanks("needs", ["Glad it helped."], "the date")];
    expect(quickItems(items).map((item) => item.id)).toEqual(["ok"]);
  });
});

describe("Quick thanks", () => {
  const thanks = (id: string, replies: string[], fields: Partial<SocialComment> = {}) => comment(id, { kind: "thanks", quick: true, replies, ...fields });
  const open = () => q(".ytq-open")!.click();
  const row = (id: string) => q(`.ytq-row[data-quick="${id}"]`)!;
  const line = (id: string) => row(id).querySelector("textarea")!;
  const go = () => q(".ytq-foot .btn-primary") as HTMLButtonElement;

  it("picks the shortest line, with no repeat while another is free", () => {
    const picked = pickLines([
      { id: "a", replies: ["Thanks for watching!", "Thank you so much for this."] },
      { id: "b", replies: ["thanks for  watching!"] },
      { id: "c", replies: ["Glad it helped.", "Thanks for watching!"] },
    ]);
    expect(picked.get("a")).toBe("Thank you so much for this.");
    expect([picked.get("b"), picked.get("c")]).toEqual(["thanks for  watching!", "Glad it helped."]);
    expect(linesRepeat([...picked.values()])).toBe(false);
    // No other line is free: the repeat is allowed.
    const twice = pickLines([{ id: "a", replies: ["Thanks!"] }, { id: "b", replies: ["Thanks!"] }]);
    expect([...twice.values()]).toEqual(["Thanks!", "Thanks!"]);
  });

  it("hides the button with nothing quick, and counts what is", () => {
    const t = setup(data([comment("a")]));
    expect(q(".ytq-open")!.hidden).toBe(true);
    t.read(data([comment("a"), thanks("b", ["Thanks!"]), thanks("c", ["Cheers!"], { state: "queued" })]));
    expect(q(".ytq-open")!.hidden).toBe(false);
    expect(q(".ytq-open")!.textContent).toBe("Quick thanks (1)");
  });

  it("sends the ticked lines, edits included, and leaves the unticked on its card", async () => {
    const t = setup(data([comment("q"), thanks("a", ["Thanks!", "Longer thanks."]), thanks("b", ["Thanks!", "Cheers, b."]), thanks("c", ["See you."])]));
    open();
    expect(q(".ytc-grid")!.hidden).toBe(true);
    expect(q(".ytq-open")!.hidden).toBe(true);
    expect(go().textContent).toBe("Send 3");
    expect(q(".ytq-note")!.textContent).toBe("Each line is different, and goes through the Humanizer");
    const tick = row("c").querySelector("input")!;
    tick.checked = false;
    tick.dispatchEvent(new Event("change"));
    expect(go().textContent).toBe("Send 2");
    expect(q(".ytq-note")!.textContent).toBe("The unticked one stays on its card");
    const second = line("b").value;
    type(line("a"), "Changed");
    go().click();
    await settle();
    expect(t.calls[0]).toEqual({ method: "POST", path: "/v1/ae/social/comments/send-many", body: { items: [{ id: "a", text: "Changed" }, { id: "b", text: second }] } });
    expect(q(".ytq")!.hidden).toBe(true);
    expect(q(".ytq-toast")!.textContent).toBe("Posting 2 replies in 5 secondsUndo");
    expect(named(card("c"), "Send now")).toBeTruthy();
    expect(card("a").querySelector(".ytc-toast")).not.toBeNull();
  });

  it("takes the whole batch back with one Undo and opens the list again", async () => {
    const t = setup(data([thanks("a", ["Thanks!"]), thanks("b", ["Cheers!"])]));
    open();
    type(line("a"), "Changed");
    go().click();
    await settle();
    named(q(".ytq-toast")!, "Undo").click();
    await settle();
    expect(t.calls.at(-1)).toEqual({ method: "POST", path: "/v1/ae/social/comments/cancel-many", body: { ids: ["a", "b"] } });
    expect(q(".ytq-toast")).toBeNull();
    expect(line("a").value).toBe("Changed");
    named(q(".ytq")!, "Cancel").click();
    expect(box("a").value).toBe("Changed");
  });

  it("keeps a refused comment in the list with its reason", async () => {
    const t = setup(data([thanks("a", ["Thanks!"]), thanks("b", ["Cheers!"])]));
    t.server.refuse.b = "that comment is not open any more";
    open();
    go().click();
    await settle();
    expect(all(".ytq-row").map((r) => r.dataset.quick)).toEqual(["b"]);
    expect(row("b").querySelector(".ytq-error")!.textContent).toBe("that comment is not open any more");
    expect(q(".ytq-toast")!.textContent).toContain("Posting 1 reply in");
    expect(go().disabled).toBe(false);
  });

  it("splits more than 100 into batches", async () => {
    const many = Array.from({ length: 230 }, (_, n) => thanks(`m${n}`, [`Thanks number ${n}`]));
    const t = setup(data(many));
    open();
    go().click();
    await settle();
    expect(t.calls.map((call) => call.body!.items!.length)).toEqual([100, 100, 30]);
    expect(new Set(t.calls.flatMap((call) => call.body!.items!.map((item) => item.id))).size).toBe(230);
    named(q(".ytq-toast")!, "Undo").click();
    await settle();
    expect(t.calls.slice(3).map((call) => call.body!.ids!.length)).toEqual([100, 100, 30]);
    expect(batches([1, 2, 3], 2)).toEqual([[1, 2], [3]]);
  });

  it("keeps a typed line through a read, drops what left, and adds nothing new unseen", () => {
    const t = setup(data([thanks("a", ["Thanks!"]), thanks("b", ["Cheers!"])]));
    open();
    const area = line("a");
    area.focus();
    type(area, "half a line");
    t.read(data([thanks("a", ["Other"]), thanks("c", ["New one"])]));
    expect(line("a")).toBe(area);
    expect(area.value).toBe("half a line");
    expect(document.activeElement).toBe(area);
    expect(all(".ytq-row").map((r) => r.dataset.quick)).toEqual(["a"]);
  });

  const untick = (id: string) => {
    const tick = row(id).querySelector("input")!;
    tick.checked = false;
    tick.dispatchEvent(new Event("change"));
  };

  it("puts a line changed in the list on its card when the list sends, unticked or failed later", async () => {
    const t = setup(data([thanks("a", ["Thanks!"]), thanks("b", ["Cheers!", "Cheers to you."])]));
    open();
    type(line("a"), "A in my words");
    type(line("b"), "B in my words");
    untick("b");
    go().click();
    await settle();
    expect(box("b").value).toBe("B in my words");
    // It took the place of the line it started from.
    expect(stepWords("b")).toBe("Reply 1 of 2");
    t.change("a", { state: "error", error: "YouTube said no", reply: null, hold_until: null });
    await t.refresh();
    expect(box("a").value).toBe("A in my words");
  });

  it("puts changed lines on their cards on Cancel, and when a comment leaves the list", () => {
    const t = setup(data([thanks("a", ["Thanks!"]), thanks("b", ["Cheers!"]), thanks("c", ["See you."])]));
    open();
    type(line("a"), "A in my words");
    type(line("b"), "B in my words");
    const left = { state: "queued" as const, reply: "Sent elsewhere" };
    t.read(data([thanks("a", ["Thanks!"], left), thanks("b", ["Cheers!"]), thanks("c", ["See you."])]));
    expect(all(".ytq-row").map((r) => r.dataset.quick)).toEqual(["b", "c"]);
    named(q(".ytq")!, "Cancel").click();
    expect(box("b").value).toBe("B in my words");
    expect(box("c").value).toBe("See you.");
    t.read(data([thanks("a", ["Thanks!"]), thanks("b", ["Cheers!"]), thanks("c", ["See you."])]));
    expect(box("a").value).toBe("A in my words");
  });

  it("offers no Undo when the answer comes after the window has closed, whatever the clocks say", async () => {
    const t = setup(data(Array.from({ length: 130 }, (_, n) => thanks(`m${n}`, [`Thanks number ${n}`]))));
    t.server.slow = 6_000;
    t.server.skew = 60_000;
    open();
    go().click();
    await vi.advanceTimersByTimeAsync(6_010);
    expect(q(".ytq-toast")).toBeNull();
    expect(card("m0").querySelector(".ytc-toast")!.textContent).toBe("Posting to YouTube");
    expect(card("m129").querySelector(".ytc-toast")!.textContent).toBe("Posting to YouTube");
  });

  it("says which replies were already going out when Undo is refused", async () => {
    const t = setup(data([thanks("a", ["Thanks!"]), thanks("b", ["Cheers!"])]));
    open();
    go().click();
    await settle();
    t.server.lateCancel = true;
    named(q(".ytq-toast")!, "Undo").click();
    await settle();
    expect(q(".ytc-status")!.textContent).toBe("2 replies are already going out, so they could not be taken back.");
  });

  it("keeps the rows and says why when the server refuses the whole batch", async () => {
    const t = setup(data([thanks("a", ["Thanks!"]), thanks("b", ["Cheers!"])]));
    t.server.no = 422;
    open();
    const reads = t.refresh.mock.calls.length;
    go().click();
    await settle();
    expect(all(".ytq-row")).toHaveLength(2);
    expect(q(".ytq-error")!.textContent).toBe("Not sent (that comment is not open any more)");
    expect(t.refresh.mock.calls.length).toBe(reads);
  });

  it("reads the list before it says Not sent, when a batch gives no answer", async () => {
    const t = setup(data(Array.from({ length: 130 }, (_, n) => thanks(`m${n}`, [`Thanks number ${n}`]))));
    // The second batch is queued and its answer lost; one of its replies did not make it.
    t.server.lose = (call) => {
      if (call.body?.items?.length !== 30) return false;
      t.change("m129", { state: "open", reply: null, hold_until: null });
      return true;
    };
    open();
    go().click();
    await settle();
    expect(all(".ytq-row").map((r) => r.dataset.quick)).toEqual(["m129"]);
    expect(row("m129").querySelector(".ytq-error")!.textContent).toBe("Not sent (the connection dropped)");
    expect(q(".ytq-toast")!.textContent).toBe("Posting 129 replies in 5 secondsUndo");
    named(q(".ytq-toast")!, "Undo").click();
    await settle();
    expect(t.calls.slice(2).flatMap((call) => call.body!.ids!)).toHaveLength(129);
  });

  it("says a line may have gone out when the list cannot be read either", async () => {
    const t = setup(data([thanks("a", ["Thanks!"])]));
    t.server.lose = () => true;
    t.server.unread = true;
    open();
    go().click();
    await settle();
    expect(row("a").querySelector(".ytq-error")!.textContent).toBe("No answer (the connection dropped), so this may have gone out. Sending it again is safe: a reply already on its way is refused.");
  });

  it("does not send an empty ticked line", () => {
    setup(data([thanks("a", ["Thanks!"])]));
    open();
    type(line("a"), "  ");
    expect(go().disabled).toBe(true);
    expect(q(".ytq-note")!.textContent).toBe("1 ticked line is empty: write one or untick it");
  });
});

describe("a comment that one read lacks", () => {
  const ids = () => all(".ytc-card").map((c) => c.dataset.comment);

  it("keeps the card and the words typed in it until two whole reads in a row lack it", () => {
    const t = setup(data([comment("a"), comment("b"), comment("c")]));
    type(box("b"), "My own words");
    const area = box("b");
    area.focus();
    t.read(data([comment("a"), comment("c")]));
    expect(ids()).toEqual(["a", "b", "c"]);
    expect([box("b"), document.activeElement]).toEqual([area, area]);
    t.read(data([comment("a"), comment("b"), comment("c")]));
    expect(box("b").value).toBe("My own words");
    const once = data([comment("a"), comment("c")]);
    t.pane.draw(once, null, false);
    // Drawing the same answer again is not a second read.
    t.pane.draw(once, null, true);
    q(".ytc-counts")!.querySelector<HTMLButtonElement>(".ytc-pill-btn")!.click();
    expect(ids()).toEqual(["a", "b", "c"]);
    t.read(data([comment("a"), comment("c")]));
    expect(ids()).toEqual(["a", "c"]);
    // Its words are still here if it comes back.
    t.read(data([comment("a"), comment("b"), comment("c")]));
    expect(box("b").value).toBe("My own words");
  });

  it("never says a refused reply went out, even when its comment has left the list", async () => {
    const t = setup(data([comment("a"), comment("b")]));
    type(box("b"), "My own words");
    t.read(data([comment("a")]));
    t.server.no = 409;
    named(card("b"), "Send now").click();
    await settle();
    expect(q(".ytc-status .notice-error")!.textContent).toContain("that comment is not open any more");
    expect(document.body.textContent).not.toContain("went out");
  });

  it("lets a typed comment leave a list that is always cut, in the end", () => {
    const t = setup(data([comment("a"), comment("b")], { more: 40 }));
    type(box("b"), "My own words");
    for (let n = 0; n < 5; n += 1) t.read(data([comment("a")], { more: 40 }));
    expect(ids()).toEqual(["a", "b"]);
    t.read(data([comment("a")], { more: 40 }));
    expect(ids()).toEqual(["a"]);
  });

  it("counts a cut list for less, and reads again soon after a whole one", async () => {
    const t = setup(data([comment("a"), comment("b")]));
    type(box("b"), "My own words");
    for (let n = 0; n < 2; n += 1) t.read(data([comment("a")], { next: "k" }));
    expect(ids()).toEqual(["a", "b"]);
    t.read(data([comment("a")]));
    expect(ids()).toEqual(["a", "b"]);
    await vi.advanceTimersByTimeAsync(POLL_MS + 10);
    expect(ids()).toEqual(["a"]);
  });

  it("lets a comment with nothing typed, and one skipped here, leave at once", async () => {
    const t = setup(data([comment("a"), comment("b"), comment("c")]));
    t.read(data([comment("b"), comment("c")]));
    expect(ids()).toEqual(["b", "c"]);
    type(box("b"), "My own words");
    t.refresh.mockImplementationOnce(async () => t.read(data([comment("c")])));
    named(card("b"), "Skip").click();
    await settle();
    expect(ids()).toEqual(["c"]);
  });
});

describe("a row of cards", () => {
  it("keeps the buttons, or the Undo line in their place, at the bottom of the card", () => {
    expect(css).toMatch(/\.ytc-card > \.ytc-acts,\s*\.ytc-card > \.ytc-toast \{\s*margin-top: auto;/);
  });
});

describe("the link to the comment", () => {
  it("opens the comment on YouTube through the host, from a card and from Quick thanks", async () => {
    const t = setup(data([comment("Ugx1.9ab", { kind: "thanks", quick: true })]));
    const link = card("Ugx1.9ab").querySelector<HTMLAnchorElement>("a.ytc-video")!;
    const url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&lc=Ugx1.9ab";
    expect(commentUrl(comment("Ugx1.9ab"))).toBe(url);
    expect(link.getAttribute("href")).toBe(url);
    link.click();
    await settle();
    q(".ytq-open")!.click();
    q(".ytq-row")!.querySelector<HTMLAnchorElement>("a.ytc-video")!.click();
    await settle();
    expect(t.opened).toEqual([url, url]);
  });

  it("opens the video and says so when the host refuses an address that names a comment", async () => {
    const t = setup(data([comment("a")]));
    t.server.refusedLink = (url) => url.includes("&lc=");
    card("a").querySelector<HTMLAnchorElement>("a.ytc-video")!.click();
    await settle();
    expect(t.opened).toEqual(["https://www.youtube.com/watch?v=dQw4w9WgXcQ"]);
    expect(q(".ytc-status")!.textContent).toContain("YouTube opened at the video");
    t.server.refusedLink = () => true;
    card("a").querySelector<HTMLAnchorElement>("a.ytc-video")!.click();
    await settle();
    expect(q(".ytc-status")!.textContent).toContain("https://www.youtube.com/watch?v=dQw4w9WgXcQ&lc=a");
  });
});

describe("the whole comment", () => {
  it("opens in place with Show all and closes with Show less", () => {
    setup(data([comment("a", { text: "word ".repeat(400) })]));
    const more = card("a").querySelector<HTMLButtonElement>(".ytc-more")!;
    const text = card("a").querySelector(".ytc-text")!;
    expect(text.textContent).toHaveLength(2000);
    expect(more.textContent).toBe("Show all");
    more.click();
    expect(text.classList.contains("is-full")).toBe(true);
    expect([more.textContent, more.getAttribute("aria-expanded")]).toEqual(["Show less", "true"]);
    more.click();
    expect(text.classList.contains("is-full")).toBe(false);
  });

  it("reads every page, joins by id and keeps the order", async () => {
    const pages: Record<string, SocialComments> = {
      "/v1/ae/social/comments": data([comment("a"), comment("b")], { next: "k|1(2)" }),
      "/v1/ae/social/comments?after=k%7C1%282%29": data([comment("b", { likes: 9 }), comment("c")], { next: "k2" }),
      "/v1/ae/social/comments?after=k2": data([comment("d")]),
    };
    const asked: string[] = [];
    const context = {
      server: {
        request: async ({ path }: { path: string }) => {
          asked.push(path);
          return { ok: true, status: 200, body: pages[path] };
        },
      },
    } as unknown as ExtensionContext;
    const list = await fetchSocialComments(context);
    expect(asked).toEqual(Object.keys(pages));
    expect(list.items.map((item) => item.id)).toEqual(["a", "b", "c", "d"]);
    expect(list.items[1]!.likes).toBe(9);
    expect(list.next).toBeNull();
  });

  it("keeps the cursor of a list that is too long to read whole, and says how much is shown", async () => {
    let n = 0;
    const context = {
      server: { request: async () => ({ ok: true, status: 200, body: data([comment(`c${n}`)], { next: `k${n++}` }) }) },
    } as unknown as ExtensionContext;
    const list = await fetchSocialComments(context);
    expect(list.items).toHaveLength(COMMENT_PAGES_MAX + 1);
    expect(list.next).toBe(`k${COMMENT_PAGES_MAX}`);
    const t = setup(list);
    expect(q(".ytc-listfoot")!.textContent).toContain("Showing the first 101 comments.");
    t.read({ ...list, next: null });
    expect(q(".ytc-listfoot")!.textContent).not.toContain("Showing the first");
  });

  it("fails the read when a page fails, so no half list is drawn", async () => {
    let n = 0;
    const context = {
      server: {
        request: async () => {
          n += 1;
          return n === 1 ? { ok: true, status: 200, body: data([comment("a")], { next: "k" }) } : { ok: false, status: 500, body: {} };
        },
      },
    } as unknown as ExtensionContext;
    await expect(fetchSocialComments(context)).rejects.toBeTruthy();
  });

  it("stops when a server repeats its cursor", async () => {
    const context = { server: { request: async () => ({ ok: true, status: 200, body: data([comment("a")], { next: "k" }) }) } } as unknown as ExtensionContext;
    expect((await fetchSocialComments(context)).items).toHaveLength(1);
  });
});

describe("an older server", () => {
  const old = (id: string, fields: Partial<SocialComment> = {}) => {
    const { replies: _r, quick: _q, hold_until: _h, ...rest } = comment(id, fields);
    return rest as SocialComment;
  };

  it("draws from the draft, offers no Quick thanks and promises no speed", async () => {
    const view = data([old("a"), old("g", { kind: "generic", draft: null, options: ["One", "Two"] }), old("n", { kind: null, draft: null })]);
    delete view.live;
    delete view.next;
    setup(view);
    expect(repliesOf(old("a"))).toEqual([THREE[0]]);
    expect(quickItems(view.items)).toEqual([]);
    expect(box("a").value).toBe(THREE[0]);
    expect(stepWords("g")).toBe("Reply 1 of 2");
    expect(card("n").querySelector(".ytc-writing")).not.toBeNull();
    expect(q(".ytq-open")!.hidden).toBe(true);
  });
});
