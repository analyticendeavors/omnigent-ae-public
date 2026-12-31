// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReviewAdapter } from "../src/shortsReview/adapter";
import type { StreamView } from "../src/shortsReview/model";
import { createReview, type Review } from "../src/shortsReview/view";
import { streamView } from "./fixtures/shortsReview";

class Refusal extends Error {
  constructor(
    readonly code: number,
    readonly body: unknown,
  ) {
    super(`refused ${code}`);
  }
}

function fakeAdapter(view: StreamView, over: Partial<ReviewAdapter> = {}): ReviewAdapter & { decided: unknown[] } {
  const decided: unknown[] = [];
  return {
    surface: "admin",
    decided,
    list: async () => ({ streams: [{ video: view.video, channel: "ae", title: view.title, made_at: view.made_at, clips: 4, approved: 2, state: "reviewing", last_reply: null, note: null }] }),
    read: async () => structuredClone(view),
    decide: async (_video, rev, set) => {
      decided.push(set);
      return { ok: true, rev: rev + 1 };
    },
    publish: async (_video, rev) => ({ ok: true, rev: rev + 1, job: "j1" }),
    fix: async (_video, rev) => ({ ok: true, rev: rev + 1, job: "j2" }),
    media: async () => "blob:preview",
    copy: async () => true,
    open: () => undefined,
    streamsLink: (video) => `https://streams.example.com/ae-streams/#shorts/${video}`,
    describe: (error) => (error instanceof Error ? error.message : String(error)),
    status: (error) => (error instanceof Refusal ? error.code : null),
    staleState: (error) => ((error instanceof Refusal ? (error.body as { state?: StreamView }).state : null) ?? null),
    ...over,
  };
}

const settle = async (): Promise<void> => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
};

let review: Review | null = null;
afterEach(() => {
  review?.stop();
  review?.root.remove();
  review = null;
});

function mount(adapter: ReviewAdapter, exit?: () => void): Review {
  review = createReview({ adapter, exit, now: () => new Date("2026-12-19T18:00:00Z") });
  document.body.append(review.root);
  return review;
}

const text = (node: Element): string => (node.textContent ?? "").replace(/\s+/g, " ");
const buttonNamed = (root: Element, name: RegExp): HTMLButtonElement =>
  [...root.querySelectorAll("button")].find((b) => name.test(b.getAttribute("aria-label") ?? b.textContent ?? "")) as HTMLButtonElement;

describe("level 3, the stream's hub", () => {
  it("draws the breadcrumb, the Shorts and the steps, with corrections ticked for the owner", async () => {
    const r = mount(fakeAdapter(streamView()));
    await r.open("L1u1lLLrd9s");
    await settle();
    expect(r.level()).toBe("hub");
    const all = text(r.root);
    expect(all).toContain("Social");
    expect(all).toContain("Shorts");
    for (const cid of ["c08", "c07", "c03", "c02"]) expect(all).toContain(cid);
    expect(all).toContain("None suggested");
    expect(all).toContain("Ticked for you");
    expect(all).toMatch(/Continue/);
  });

  it("keeps Publish dimmed with the server's reasons", async () => {
    const r = mount(fakeAdapter(streamView()));
    await r.open("L1u1lLLrd9s");
    await settle();
    const publish = buttonNamed(r.root, /^Publish/);
    expect(publish.getAttribute("aria-disabled")).toBe("true");
    expect(publish.title).toContain("Set the host before approving a clip");
    expect(publish.title).toContain("c07: tick Who speaks");
  });

  it("Back leaves through exit", async () => {
    const exit = vi.fn();
    const r = mount(fakeAdapter(streamView()), exit);
    await r.open("L1u1lLLrd9s");
    await settle();
    buttonNamed(r.root, /^Back to Social/).click();
    expect(exit).toHaveBeenCalled();
  });

  it("shows the off state when the card is off", async () => {
    const r = mount(fakeAdapter(streamView(), { read: async () => ({ off: true }) }));
    await r.open("L1u1lLLrd9s");
    await settle();
    expect(text(r.root)).toMatch(/not turned on|off/i);
  });
});

describe("level 4, one Short", () => {
  it("opens the first Short that needs attention, with its low row and scrub mark", async () => {
    const r = mount(fakeAdapter(streamView()));
    await r.open("L1u1lLLrd9s", { deep: true });
    await settle();
    expect(r.level()).toBe("short");
    const all = text(r.root);
    expect(all).toContain("c07, 2 of 4");
    expect(all).toContain("Who speaks · 1 low row of 12");
    expect(all).toContain("0:12");
    expect(r.root.querySelectorAll(".bar .mk")).toHaveLength(1);
    expect(r.root.querySelector(".mkl")?.textContent).toBe("row 4 · low");
    expect(r.root.querySelector("select.sel")).not.toBeNull();
    expect(buttonNamed(r.root, /^Play row 4/)).toBeTruthy();
  });

  it("saves the tick optimistically with the rev", async () => {
    const adapter = fakeAdapter(streamView());
    const r = mount(adapter);
    await r.open("L1u1lLLrd9s", { deep: true });
    await settle();
    const tick = r.root.querySelector<HTMLInputElement>(".confirm input[type=checkbox]")!;
    tick.checked = true;
    tick.dispatchEvent(new Event("change"));
    expect(r.root.querySelector<HTMLInputElement>(".confirm input[type=checkbox]")!.checked).toBe(true);
    await settle();
    expect(adapter.decided).toEqual([{ clip: "c07", speakers_ok: true }]);
  });

  it("reloads on a 409 and says so in one line", async () => {
    const fresh = streamView({ rev: 12 });
    fresh.decisions.clips.c07!.title = "The First Run Is Only the Foundation";
    const adapter = fakeAdapter(streamView(), {
      decide: async () => {
        throw new Refusal(409, { error: "changed", state: fresh });
      },
    });
    const r = mount(adapter);
    await r.open("L1u1lLLrd9s", { deep: true });
    await settle();
    const tick = r.root.querySelector<HTMLInputElement>(".confirm input[type=checkbox]")!;
    tick.checked = true;
    tick.dispatchEvent(new Event("change"));
    await settle();
    expect(text(r.root)).toContain("This review changed elsewhere since you opened it; reloaded.");
    expect(r.root.querySelector<HTMLInputElement>(".confirm input[type=checkbox]")!.checked).toBe(false);
    const picked = r.root.querySelector<HTMLInputElement>(".topt.on input[type=radio]");
    expect(picked?.getAttribute("aria-label")).toBe("The First Run Is Only the Foundation");
  });

  it("rolls back a save the server refused", async () => {
    const adapter = fakeAdapter(streamView(), {
      decide: async () => {
        throw new Refusal(400, { error: { message: "bad" } });
      },
    });
    const r = mount(adapter);
    await r.open("L1u1lLLrd9s", { deep: true });
    await settle();
    const tick = r.root.querySelector<HTMLInputElement>(".confirm input[type=checkbox]")!;
    tick.checked = true;
    tick.dispatchEvent(new Event("change"));
    await settle();
    expect(r.root.querySelector<HTMLInputElement>(".confirm input[type=checkbox]")!.checked).toBe(false);
  });

  it("Esc goes up one level", async () => {
    const r = mount(fakeAdapter(streamView()));
    await r.open("L1u1lLLrd9s", { deep: true });
    await settle();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(r.level()).toBe("hub");
  });

  it("loads the preview only when play is pressed", async () => {
    const media = vi.fn(async () => "blob:preview");
    const r = mount(fakeAdapter(streamView(), { media }));
    await r.open("L1u1lLLrd9s", { deep: true });
    await settle();
    expect(media).not.toHaveBeenCalled();
    r.root.querySelector<HTMLButtonElement>(".player .play")!.click();
    await settle();
    expect(media).toHaveBeenCalledWith("L1u1lLLrd9s", "c07", "preview", expect.any(String), expect.any(Function));
    expect(r.root.querySelector("video")?.getAttribute("src")).toBe("blob:preview");
  });

  it("links a published Short to Studio's edit page", async () => {
    const view = streamView();
    view.packet.clips[0]!.youtube_id = "AbCdEfGhIjK";
    const open = vi.fn();
    const r = mount(fakeAdapter(view, { open }));
    await r.open("L1u1lLLrd9s", { cid: "c08" });
    await settle();
    buttonNamed(r.root, /^Open in Studio/).click();
    expect(open).toHaveBeenCalledWith("https://studio.youtube.com/video/AbCdEfGhIjK/edit");
  });
});

/** A promise and the hands that settle it, for answers that arrive later. */
function later<T>(): { promise: Promise<T>; resolve: (value: T) => void; reject: (error: unknown) => void } {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

const tickBox = (r: Review): HTMLInputElement => r.root.querySelector<HTMLInputElement>(".confirm input[type=checkbox]")!;
const change = (input: HTMLInputElement, checked: boolean): void => {
  input.checked = checked;
  input.dispatchEvent(new Event("change"));
};

/** c08 approved and ready, the host set and c07 ticked: Publish passes every rule. */
function readyView(): StreamView {
  const v = streamView();
  v.decisions.host = "reid";
  v.decisions.clips.c07!.speakers_ok = true;
  return v;
}

describe("the save chain", () => {
  it("drops a save queued behind a 409, so nothing goes out on a rev the owner has not seen", async () => {
    const first = later<{ ok: boolean; rev: number }>();
    const sent: unknown[] = [];
    const fresh = streamView({ rev: 20 });
    const adapter = fakeAdapter(streamView(), {
      decide: (_video, rev, set) => {
        sent.push({ rev, set });
        return sent.length === 1 ? first.promise : Promise.resolve({ ok: true, rev: rev + 1 });
      },
    });
    const r = mount(adapter);
    await r.open("L1u1lLLrd9s", { deep: true });
    await settle();
    change(tickBox(r), true);
    buttonNamed(r.root, /^Approved; press to undo/).click();
    await settle();
    first.reject(new Refusal(409, { state: fresh }));
    await settle();
    expect(sent).toHaveLength(1);
    expect(text(r.root)).toContain("This review changed elsewhere since you opened it; reloaded.");
  });

  it("keeps the newer rev when a later save is refused for another reason", async () => {
    const revs: number[] = [];
    const adapter = fakeAdapter(streamView(), {
      decide: async (_video, rev) => {
        revs.push(rev);
        if (revs.length === 2) throw new Refusal(400, { error: { message: "bad" } });
        return { ok: true, rev: rev + 1 };
      },
    });
    const r = mount(adapter);
    await r.open("L1u1lLLrd9s", { deep: true });
    await settle();
    change(tickBox(r), true);
    await settle();
    change(tickBox(r), false);
    await settle();
    expect(tickBox(r).checked).toBe(true); // rolled back to the saved tick
    change(tickBox(r), false);
    await settle();
    expect(revs).toEqual([7, 8, 8]);
  });

  it("drops a refusal that comes back after the owner moved to another stream", async () => {
    const other = streamView();
    other.video = other.packet.video = "OtherVid001";
    other.title = other.packet.title = "Second Stream";
    const pending = later<{ ok: boolean; rev: number; job?: string }>();
    const stale = readyView();
    stale.title = stale.packet.title = "Stale First Stream";
    const adapter = fakeAdapter(readyView(), {
      read: async (video) => structuredClone(video === "OtherVid001" ? other : readyView()),
      publish: () => pending.promise,
    });
    const r = mount(adapter);
    await r.open("L1u1lLLrd9s");
    await settle();
    const publish = buttonNamed(r.root, /^Publish/);
    expect(publish.getAttribute("aria-disabled")).toBe("false");
    publish.click();
    await settle();
    await r.open("OtherVid001");
    await settle();
    pending.reject(new Refusal(409, { state: stale }));
    await settle();
    expect(text(r.root)).toContain("Second Stream");
    expect(text(r.root)).not.toContain("Stale First Stream");
    expect(text(r.root)).not.toContain("changed elsewhere");
  });
});

describe("fix round 1", () => {
  it("loads the preview once when play is pressed twice during the download", async () => {
    const arrived = later<string>();
    const media = vi.fn(() => arrived.promise);
    const r = mount(fakeAdapter(streamView(), { media }));
    await r.open("L1u1lLLrd9s", { deep: true });
    await settle();
    const play = r.root.querySelector<HTMLButtonElement>(".player .play")!;
    play.click();
    r.root.querySelector<HTMLButtonElement>(".bar .mk")!.click();
    arrived.resolve("blob:preview");
    await settle();
    expect(media).toHaveBeenCalledTimes(1);
    expect(r.root.querySelectorAll("video")).toHaveLength(1);
  });

  it("builds the player again once the preview reaches the server", async () => {
    const waiting = streamView();
    waiting.media = {};
    let current = waiting;
    const r = mount(fakeAdapter(streamView(), { read: async () => structuredClone(current) }));
    await r.open("L1u1lLLrd9s", { cid: "c07" });
    await settle();
    expect(r.root.querySelector<HTMLButtonElement>(".player .play")!.hidden).toBe(true);
    current = streamView();
    await r.open("L1u1lLLrd9s", { cid: "c07" });
    await settle();
    expect(r.root.querySelector<HTMLButtonElement>(".player .play")!.hidden).toBe(false);
  });

  it("wires the phone bar's Publish to the publish when every rule passes", async () => {
    const view = readyView();
    // Every Short decided, so the last one has no Next and the bar offers Publish.
    for (const clip of view.packet.clips) view.decisions.clips[clip.cid] = { approved: true, title: clip.titles[0] ?? null, speakers_ok: true };
    const publish = vi.fn(async (_video: string, rev: number) => ({ ok: true, rev: rev + 1, job: "j1" }));
    const r = mount(fakeAdapter(view, { publish }));
    await r.open("L1u1lLLrd9s", { cid: "c02" });
    await settle();
    const phone = [...r.root.querySelectorAll<HTMLButtonElement>(".abar button")].find((b) => /Publish/.test(b.textContent ?? ""));
    expect(phone).toBeTruthy();
    phone!.click();
    await settle();
    expect(publish).toHaveBeenCalled();
  });

  it("ignores Esc and stops reading while the review is hidden", async () => {
    const r = mount(fakeAdapter(streamView()));
    await r.open("L1u1lLLrd9s", { deep: true });
    await settle();
    r.root.hidden = true;
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(r.level()).toBe("short");
  });

  it("shows the clip id in the Admin Center's thumbnail box, never an empty square", async () => {
    const r = mount(fakeAdapter(streamView()));
    await r.open("L1u1lLLrd9s");
    await settle();
    const boxes = [...r.root.querySelectorAll(".cr .th")];
    expect(boxes.length).toBeGreaterThan(0);
    for (const box of boxes) expect(box.textContent).toMatch(/^c\d\d$/);
  });

  it("keeps a Streams site thumbnail across draws", async () => {
    const media = vi.fn(async () => "/ae-streams/api/shorts/x/c08/stills.png");
    const r = mount(fakeAdapter(streamView(), { surface: "streams", media }));
    await r.open("L1u1lLLrd9s");
    await settle();
    const calls = media.mock.calls.length;
    await r.open("L1u1lLLrd9s");
    await settle();
    expect(media.mock.calls.length).toBe(calls);
  });
});

describe("the job poll", () => {
  it("never draws over typed text, and keeps an open fold", async () => {
    const queued = streamView();
    queued.jobs = [{ id: "j1", kind: "publish", by: "reid", at: "2026-12-19T17:59:00Z", state: "queued", date: null, retry: [], fix: null, reply: null, error: null, done: false, clips: {}, finished_at: null }];
    let reads = 0;
    const r = mount(fakeAdapter(queued, { read: async () => ({ ...structuredClone(queued), rev: queued.rev + reads++ }) }));
    vi.useFakeTimers();
    try {
      void r.open("L1u1lLLrd9s", { cid: "c07" });
      await vi.advanceTimersByTimeAsync(10);
      const own = r.root.querySelector<HTMLInputElement>('input[aria-label="Own title for c07"]')!;
      own.value = "A Title Being Typed";
      const fold = r.root.querySelector<HTMLDetailsElement>("details")!;
      fold.open = true;
      await vi.advanceTimersByTimeAsync(16_000);
      expect(reads).toBeGreaterThan(1);
      expect(r.root.querySelector<HTMLInputElement>('input[aria-label="Own title for c07"]')!.value).toBe("A Title Being Typed");
      own.value = "";
      await vi.advanceTimersByTimeAsync(16_000);
      expect(r.root.querySelector("details")!.open).toBe(true); // redrawn with the new rev, the fold still open
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("the job poll over an open step pane", () => {
  it("redraws while Chapters is open but untouched, and skips once its text is edited", async () => {
    const queued = streamView();
    queued.packet.chapters.text = "0:00 Intro\n12:30 Agent rules";
    queued.jobs = [{ id: "j1", kind: "publish", by: "reid", at: "2026-12-19T17:59:00Z", state: "queued", date: null, retry: [], fix: null, reply: null, error: null, done: false, clips: {}, finished_at: null }];
    let reads = 0;
    const r = mount(fakeAdapter(queued, { read: async () => ({ ...structuredClone(queued), rev: queued.rev + reads++ }) }));
    vi.useFakeTimers();
    try {
      void r.open("L1u1lLLrd9s");
      await vi.advanceTimersByTimeAsync(10);
      buttonNamed(r.root, /^Read Chapters$/).click();
      const first = r.root.querySelector<HTMLTextAreaElement>('textarea[aria-label="Chapters text"]')!;
      expect(first.value).toBe("0:00 Intro\n12:30 Agent rules");
      await vi.advanceTimersByTimeAsync(16_000);
      const redrawn = r.root.querySelector<HTMLTextAreaElement>('textarea[aria-label="Chapters text"]')!;
      expect(redrawn).not.toBe(first); // the poll drew a fresh pane
      redrawn.value = "0:00 Intro, edited";
      await vi.advanceTimersByTimeAsync(16_000);
      const kept = r.root.querySelector<HTMLTextAreaElement>('textarea[aria-label="Chapters text"]')!;
      expect(kept).toBe(redrawn);
      expect(kept.value).toBe("0:00 Intro, edited");
    } finally {
      vi.useRealTimers();
    }
  });
});
