// A livestream's YouTube details in the Social tab (2026-12-31): the limits as the server counts them, the box's states,
// and the typed text and the cursor through every read, save and lost answer. Every name and title here is invented.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AeRequestError } from "../src/api";
import { activateLivestreams, deactivateLivestreams, livestreamsSection } from "../src/livestreams/card";
import type { Adapter, LivestreamList, Slot, SlotDetail } from "../src/livestreams/model";
import { createSchedule, type Schedule } from "../src/livestreams/view";
import { mountSocialTab, REVIEW_POLL_MS } from "../src/social/tab";
import { resetSummary } from "../src/socialSummary";
import type { VideosAdapter } from "../src/videos/adapter";
import { bytesOf, type Content, headWords, lineOf, problemsOf, type StreamDraft, type StreamView, tagsSize, videoOf, withTags } from "../src/videos/details";
import { adminDetailsAdapter, type DetailsAdapter } from "../src/videos/detailsAdmin";
import { createDetailsBox, type DetailsBox, forgetDetails } from "../src/videos/detailsBox";
import siteBundle from "../../src/ae_omni_extension/streams/streams.js?raw";

const NOW = Date.parse("2026-12-31T20:00:00Z");
const ID = "abcDEF12345";
const KEY = "ae-2027-01-07";
const draft = (over: Partial<StreamDraft> = {}): StreamDraft => ({
  made_at: "2026-12-31T19:00:00Z", mail: { from: "pat@example.com", at: "2026-12-14T10:00:00Z" }, title: "How to fold towels", description: "Fold it.\nStack it.",
  tags: ["towels", "folding well"], playlists: ["Livestreams", "Laundry"], playlist_choices: ["Livestreams", "Laundry", "Ironing"],
  settings: [{ label: "Latency", now: "low", then: "ultra low" }, { label: "Rewind", now: "on", then: "on" }], blog: { date: "2027-01-05", host: "reid" },
  notes: [{ field: "description", text: "Pat's bio is <b>one line</b> only." }], sha256: "s1", ...over,
});
const view = (over: Partial<StreamView> = {}): StreamView => ({ video: ID, channel: "ae", state: "ready", rev: 3, draft: draft(), kept: false, note: "", done: null, done_at: null, can_draft: { ok: true, why: "" }, ...over });
const slot = (over: Partial<Slot> = {}): Slot => ({ key: KEY, channel: "ae", date: "2027-01-07", weekday: "Thu", start: "9:30 AM PT", days: 7, guest: "Pat Example", title: "Towels", state: "booked", dim: false, steps: [], next: "", ...over });
const detail = (over: Partial<SlotDetail> = {}): SlotDetail => ({
  ...slot(), guest_email: "pat@example.com", youtube_url: `https://www.youtube.com/watch?v=${ID}`, host: "reid", fields: {}, equipment_test_date: null, event_found: true, streamyard_found: true,
  drafts: { reid: null, steve: null }, content_request_template: null, equipment_test_template: null, content_deadline: null, email: { summary: null, last_reply_at: null, messages: [], clipped: 0 }, ...over,
});

describe("the limits and the words", () => {
  const at = (over: Partial<Content>): Content => ({ ...draft(), ...over });
  const wrong = (over: Partial<Content>) => problemsOf(at(over), "2026-12-31", "2027-01-07");
  it("counts as the server does", () => {
    expect([bytesOf("aé😀"), tagsSize(["a", "b c", "d"]), tagsSize([])]).toEqual([7, 9, 0]);
    expect(wrong({})).toEqual({});
    expect(wrong({ title: ` ${"x".repeat(100)} ` })).toEqual({});
    expect(wrong({ title: "x".repeat(101) }).title).toContain("This one has 101.");
    expect(wrong({ title: "  " }).title).toBe("It needs a title.");
    expect(wrong({ description: "é".repeat(2500) })).toEqual({});
    expect(wrong({ description: `${"é".repeat(2500)}x` }).description).toContain("This one has 5,001");
    expect(wrong({ tags: ["x".repeat(249), "y".repeat(250)] })).toEqual({});
    expect(wrong({ tags: ["x".repeat(249), `${"y".repeat(248)} z`] }).tags).toContain("These have 502");
    expect(Object.keys(wrong({ title: "a<b", description: "a>b", tags: ["<"] }))).toEqual(["title", "description", "tags"]);
  });
  it("takes a blog day from today to the stream's own", () => {
    for (const date of [null, "2026-12-31", "2027-01-07"]) expect(wrong({ blog: { date, host: "reid" } })).toEqual({});
    for (const date of ["2026-12-30", "2027-01-08"]) expect(wrong({ blog: { date, host: "reid" } }).blog).toContain("Jan 7");
  });
  it("trims tags before counting, and refuses empty ones and commas", () => {
    expect(tagsSize([" a ", "b "])).toBe(3);
    for (const tags of [["a", "  "], ["a,b"]]) expect(wrong({ tags }).tags).toBe("A tag is empty or has a comma.");
  });
  it("splits typed tags at commas and takes none twice", () => expect(withTags(["Towels"], " towels, two  words ,,x")).toEqual(["Towels", "two words", "x"]));
  it("reads the video's id, and says each part in one line", () => {
    expect([videoOf(`https://www.youtube.com/live/${ID}`), videoOf(`https://www.youtube.com/watch?v=${ID}`), videoOf(null)]).toEqual([ID, ID, null]);
    const all = draft();
    expect([headWords(all), headWords(draft({ notes: [], blog: null }))]).toEqual(["5 of 6 look fine, 1 needs you", "All 5 look fine"]);
    expect([lineOf("tags", all, all), lineOf("playlists", all, all), lineOf("settings", all, all), lineOf("blog", all, all)]).toEqual(["2 of them", "Livestreams, Laundry", "1 changes, a usual one", "Jan 5, Reid"]);
  });
});

const list: LivestreamList = { read_at: "2026-12-31T19:00:00Z", stale: false, error: null, site_url: null, slots: [slot(), slot({ key: "ae-2027-01-21", date: "2027-01-21", days: 21 })] };
let details: Record<string, SlotDetail>;
const streams = (): Adapter => ({ list: async () => list, slot: async (key) => details[key]!, set: async (key) => details[key]!, copy: async () => true, open: async () => undefined, describe: String });
const server = { now: view() as StreamView | null, read: vi.fn<DetailsAdapter["read"]>(), click: vi.fn<DetailsAdapter["click"]>(), publish: vi.fn<DetailsAdapter["publish"]>() };
const real = adminDetailsAdapter({ server: { request: vi.fn() } } as unknown as ExtensionContext);
const calls: DetailsAdapter = { ...real, read: server.read, click: server.click, publish: server.publish, report: async () => null };
const settle = () => vi.advanceTimersByTimeAsync(0);
const $ = <T extends HTMLElement = HTMLElement>(query: string) => document.querySelector<T>(query)!;
const key = (name: string) => $<HTMLButtonElement>(`[data-focus-key="sd:${name}"]`);
const title = () => $<HTMLTextAreaElement>('textarea[aria-label="Title"]');
const said = () => $(".sd-h p").textContent;
const type = (box: HTMLInputElement | HTMLTextAreaElement, value: string) => {
  box.value = value;
  box.dispatchEvent(new Event("input", { bubbles: true }));
};
const refuse = (status: number, message: string, state?: StreamView) => new AeRequestError(status, { error: { code: "x", message }, state });

beforeEach(() => {
  vi.useFakeTimers({ now: NOW });
  vi.resetAllMocks();
  forgetDetails();
  server.now = view();
  server.read.mockImplementation(async () => server.now);
  details = { [KEY]: detail(), "ae-2027-01-21": detail({ key: "ae-2027-01-21", date: "2027-01-21", days: 21, youtube_url: null }) };
  document.body.replaceChildren();
});
afterEach(() => vi.useRealTimers());

describe("the box on a stream", () => {
  let schedule: Schedule;
  let box: DetailsBox;
  const mount = async () => {
    box = createDetailsBox({ adapter: calls, now: () => NOW, changed: () => schedule.redraw() });
    schedule = createSchedule({ adapter: streams(), above: box.of });
    document.body.replaceChildren(schedule.root);
    schedule.setWidth(1400);
    schedule.setList(list, null);
    await settle();
  };
  const unmount = () => {
    box.stop();
    schedule.stop();
  };
  const poll = async () => {
    box.poll();
    await settle();
  };
  afterEach(() => unmount());

  it("opens only the part with a note, and shows the guest's words as text", async () => {
    await mount();
    expect([...document.querySelectorAll<HTMLElement>(".sd-p")].map((part) => [part.dataset.part, part.querySelector<HTMLElement>(".sd-o")!.hidden])).toEqual([["description", false], ["title", true], ["tags", true], ["playlists", true], ["settings", true], ["blog", true]]);
    expect($(".sd-o .sd-n").textContent).toBe("Pat's bio is <b>one line</b> only.");
    expect($(".sd-n b")).toBeNull();
    expect($(".sd-st").textContent).toContain("Latency: low, becomes ultra low");
    // The channel's own playlist has no way out.
    expect([...$('[aria-label="Playlists"].sd-ch').querySelectorAll("button")].map((b) => b.getAttribute("aria-label"))).toEqual(["Remove Laundry"]);
  });

  it("keeps the box, the cursor and the typed text while the page and the draft change around it", async () => {
    await mount();
    key("open:title").click();
    const at = title();
    at.focus();
    type(at, "My own title");
    at.setSelectionRange(3, 3);
    const blurred = vi.fn();
    at.addEventListener("blur", blurred);
    server.now = view({ rev: 4, draft: draft({ title: "A newer one", sha256: "s2" }) });
    await poll();
    list.slots[0]!.next = "Something else";
    schedule.setList({ ...list }, null);
    await settle();
    expect([title(), document.activeElement, at.selectionStart, at.value]).toEqual([at, at, 3, "My own title"]);
    expect(blurred).not.toHaveBeenCalled();
    expect($(".vd-new").textContent).toContain("What you typed is still here.");
    // One screen at a time stands less deep: the box moves, and has the focus again.
    schedule.select(KEY);
    at.focus();
    schedule.setWidth(390);
    expect([title(), document.activeElement]).toEqual([at, at]);
    key("take").click();
    expect(title().value).toBe("A newer one");
  });

  it("lets a newer draft be answered only with his own words, and follows the typing", async () => {
    await mount();
    key("open:title").click();
    server.now = view({ rev: 4, draft: draft({ sha256: "s2" }) });
    // Not typed: the newer one simply stands there. Typed over the old one: his words may go.
    type(title(), "Mine");
    await poll();
    expect([key("publish").getAttribute("aria-disabled"), key("dismiss").getAttribute("aria-disabled")]).toEqual([null, "true"]);
    server.publish.mockResolvedValue(view({ rev: 5, state: "queued" }));
    key("publish").click();
    await settle();
    expect(server.publish).toHaveBeenCalledWith(ID, expect.objectContaining({ rev: 4, sha256: "s2", title: "Mine" }));
  });

  it("never sends stream settings that were not on screen", async () => {
    await mount();
    key("open:title").click();
    type(title(), "Mine");
    const settings = [{ label: "Latency", now: "low", then: "normal" }];
    server.now = view({ rev: 4, draft: draft({ sha256: "s2", settings }) });
    // Pressed before the page read it: the server refuses the old revision, and the new settings come on screen.
    server.publish.mockRejectedValueOnce(refuse(409, "The draft changed meanwhile.", server.now!));
    key("publish").click();
    await settle();
    expect(server.publish.mock.calls[0]![1]).toMatchObject({ rev: 3, sha256: "s1" });
    const part = $('[data-part="settings"]');
    expect(part.querySelector<HTMLElement>(".sd-o")!.hidden).toBe(false);
    expect([part.querySelector(".sd-st")!.textContent, part.querySelector(".sd-st + p")!.textContent]).toEqual(["Latency: low, becomes normal", "These changed in the newer draft."]);
    expect(title().value).toBe("Mine");
    server.publish.mockResolvedValue(view({ rev: 5, state: "queued" }));
    key("publish").click();
    await settle();
    expect(server.publish.mock.calls[1]![1]).toMatchObject({ rev: 4, sha256: "s2", title: "Mine" });
  });

  it("redraws changed settings on a poll, and says nothing where they are the same", async () => {
    await mount();
    type(title(), "Mine");
    server.now = view({ rev: 4, draft: draft({ sha256: "s2" }) });
    await poll();
    expect($(".sd").textContent).not.toContain("These changed");
    server.now = view({ rev: 5, draft: draft({ sha256: "s3", settings: [], notes: [{ field: "settings", text: "Not the usual ones." }] }) });
    await poll();
    expect($('[data-part="settings"] .sd-o').textContent).toBe("Nothing changes.These changed in the newer draft.Not the usual ones.");
  });

  it("shows the question for Draft also after Not now", async () => {
    await mount();
    type(title(), "Mine");
    server.click.mockResolvedValue((server.now = view({ rev: 4, state: "none", draft: null, kept: true })));
    // Typed after the press, so the words are held.
    key("dismiss").click();
    type(title(), "Mine still");
    await settle();
    key("draft").click();
    expect([$(".vp-ask")?.textContent, document.activeElement]).toEqual([expect.stringContaining("throws away what you typed"), key("keep")]);
    key("keep").click();
    expect([$(".vp-ask"), key("reopen")]).toEqual([null, expect.anything()]);
  });

  it.each(["none", "ready", "failed"] as const)("offers nothing on a %s stream that has started", async (state) => {
    server.now = view({ state, kept: true, can_draft: { ok: false, why: "This stream has already aired." } });
    await mount();
    expect([said(), key("draft"), key("publish"), key("dismiss"), key("reopen")]).toEqual(["This stream has already aired.", null, null, null, null]);
  });

  it("asks for a half typed day to be finished, and takes an emptied one", async () => {
    await mount();
    const date = $<HTMLInputElement>(".sd-date");
    let badInput = true;
    Object.defineProperty(date, "validity", { get: () => ({ badInput }), configurable: true });
    type(date, "");
    key("publish").click();
    expect(server.publish).not.toHaveBeenCalled();
    expect([$('[data-part="blog"] .vd-err').textContent, document.activeElement]).toEqual(["Finish the date, or clear it.", date]);
    badInput = false;
    type(date, "");
    server.publish.mockResolvedValue(view({ rev: 4, state: "queued" }));
    key("publish").click();
    await settle();
    expect(server.publish.mock.calls[0]![1].blog).toEqual({ date: null, host: "reid" });
  });

  it("shows a doubled tag once, through every redraw, and names each panel apart", async () => {
    server.now = view({ draft: draft({ tags: ["towels", "Towels ", "towels"] }) });
    await mount();
    await poll();
    key("open:tags").click();
    expect([...document.querySelectorAll('[aria-label="Tags"].sd-ch li')].map((li) => li.textContent)).toEqual(["towels"]);
    const ids = [...document.querySelectorAll("[id]")].map((node) => node.id);
    expect(new Set(ids).size).toBe(ids.length);
    const panel = document.getElementById(key("open:description").getAttribute("aria-controls")!)!;
    expect(panel.classList.contains("sd-o")).toBe(true);
  });

  it("reads a stream at once when he comes back to it", async () => {
    await mount();
    const reads = () => server.read.mock.calls.length;
    const before = reads();
    schedule.select("ae-2027-01-21");
    await settle();
    schedule.select(KEY);
    await settle();
    expect(reads()).toBe(before + 1);
    unmount();
    await mount();
    expect(reads()).toBe(before + 2);
  });

  it("says what is wrong at its part before anything is sent, and until it is right", async () => {
    await mount();
    key("open:title").click();
    type(title(), "x".repeat(101));
    key("open:title").click();
    key("publish").click();
    expect(server.publish).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(title());
    expect(document.getElementById(title().getAttribute("aria-describedby")!)!.textContent).toContain("This one has 101.");
    type(title(), "Right");
    expect(title().hasAttribute("aria-invalid")).toBe(false);
  });

  it("sends all of it, with a tag that was not added yet, once", async () => {
    await mount();
    let answer: (view: StreamView) => void = () => undefined;
    server.publish.mockImplementation(() => new Promise((resolve) => (answer = resolve)));
    type($<HTMLInputElement>('input[aria-label="Add a tag"]'), "linen");
    $('[aria-label="Remove Laundry"]').click();
    key("host:both").click();
    key("publish").click();
    key("publish").click();
    expect(server.publish).toHaveBeenCalledTimes(1);
    expect(server.publish.mock.calls[0]![1]).toEqual({ rev: 3, sha256: "s1", title: "How to fold towels", description: "Fold it.\nStack it.", tags: ["towels", "folding well", "linen"], playlists: ["Livestreams"], blog: { date: "2027-01-05", host: "both" } });
    expect([title().readOnly, key("publish").textContent]).toEqual([true, "Saving"]);
    answer((server.now = view({ rev: 4, state: "queued" })));
    await settle();
    expect([said(), $(".sd-f")]).toEqual(["Going on YouTube", null]);
  });

  it("keeps words that were typed after the press, and what was typed when the box is made anew", async () => {
    await mount();
    let answer: (view: StreamView) => void = () => undefined;
    server.click.mockImplementation(() => new Promise((resolve) => (answer = resolve)));
    key("dismiss").click();
    type(title(), "Typed after it");
    // The tabs are drawn again while the answer is out: the new box knows of the save.
    unmount();
    await mount();
    expect([title().value, key("dismiss").textContent]).toEqual(["Typed after it", "Saving"]);
    key("publish").click();
    expect(server.publish).not.toHaveBeenCalled();
    answer((server.now = view({ rev: 4, state: "none", draft: null, kept: true })));
    await settle();
    server.click.mockResolvedValue((server.now = view({ rev: 5 })));
    key("reopen").click();
    await settle();
    expect(title().value).toBe("Typed after it");
  });

  it("asks before a new draft throws away typed text", async () => {
    await mount();
    type(title(), "Mine");
    key("draft").click();
    expect([server.click.mock.calls.length, document.activeElement]).toEqual([0, key("keep")]);
    key("keep").click();
    expect(title().value).toBe("Mine");
    key("draft").click();
    server.click.mockResolvedValue((server.now = view({ rev: 4, state: "asked" })));
    key("draft").click();
    await settle();
    expect([server.click.mock.calls, said()]).toEqual([[[ID, "draft", 3]], "Writing the draft, about 5 minutes"]);
    server.now = view({ rev: 6, draft: draft({ title: "The new one", sha256: "s3" }) });
    await poll();
    expect(title().value).toBe("The new one");
  });

  it.each([
    ["exactly what was sent", { rev: 4, state: "queued" as const, draft: draft({ title: "Mine" }) }, false],
    ["other words", { rev: 4, state: "queued" as const, draft: draft({ title: "Not mine" }) }, true],
    ["the old state", {}, true],
  ])("counts a lost answer as saved only when the server holds %s", async (_name, holds, bad) => {
    await mount();
    type(title(), "Mine");
    server.publish.mockRejectedValue(refuse(504, "gateway"));
    server.now = view(holds);
    key("publish").click();
    await settle();
    expect(document.querySelector(".sd .vp-note.is-err:not(:empty)") !== null).toBe(bad);
  });

  it("keeps the text when nobody knows, and when it was refused", async () => {
    await mount();
    type(title(), "Mine");
    server.publish.mockRejectedValue(refuse(504, "gateway"));
    server.read.mockRejectedValue(refuse(500, "x"));
    key("publish").click();
    await settle();
    expect($(".sd-f > .vp-note[role=alert]").textContent).toContain("may or may not have gone through");
    server.read.mockImplementation(async () => server.now);
    await poll();
    expect($(".sd-f").textContent).not.toContain("may or may not");
    server.publish.mockRejectedValue(refuse(400, "The title has a line break or a control character."));
    key("publish").click();
    await settle();
    expect([title().value, $(".sd-f > .vp-note[role=alert]").textContent]).toEqual(["Mine", expect.stringContaining("The title has a line break")]);
    server.publish.mockRejectedValue(refuse(409, "The draft changed meanwhile.", view({ rev: 8, draft: draft({ sha256: "s9" }) })));
    key("publish").click();
    await settle();
    expect([title().value, $(".sd-f").textContent]).toEqual(["Mine", expect.stringContaining("This is how it stands now.")]);
  });

  it("shows what he sent after a failed publish, with the reason", async () => {
    server.now = view({ state: "failed", note: "YouTube refused it", draft: draft({ title: "What I sent" }) });
    await mount();
    expect([title().value, $(".sd-f .is-err").textContent]).toEqual(["What I sent", "It did not work: YouTube refused it."]);
  });

  it("says why there is no draft yet, and reads again once the host is picked", async () => {
    server.now = view({ state: "none", rev: 0, draft: null, can_draft: { ok: false, why: "Pick the host first." } });
    details[KEY] = detail({ host: null });
    await mount();
    expect([key("draft").getAttribute("aria-disabled"), $("#sd-why").textContent]).toEqual(["true", "Pick the host first."]);
    key("draft").click();
    expect(server.click).not.toHaveBeenCalled();
    server.now = view({ state: "none", rev: 0, draft: null });
    details[KEY] = detail();
    schedule.setList({ ...list }, null);
    await settle();
    await settle();
    expect(key("draft").getAttribute("aria-disabled")).toBeNull();
  });

  it("says what only Studio can do once it is on YouTube, and what went wrong on the way", async () => {
    server.now = view({ state: "done", draft: null, done_at: "2026-12-31T19:30:00Z", done: { settings: [], playlists: [], blog: false, warnings: ["The blog post did not start"] } });
    await mount();
    expect(said()).toBe("On YouTube since Dec 31");
    expect($(".sd").textContent).toContain("monetization, chat for subscribers, chat replay");
    expect($(".sd-n").textContent).toBe("The blog post did not start.");
    expect(key("studio").getAttribute("href")).toBe(`https://studio.youtube.com/video/${ID}/edit`);
  });

  it.each([["No word from the job.", 1], ["This stream has already aired.", 0]])("still says why a publish failed once the stream has started: %s", async (note, shown) => {
    server.now = view({ state: "failed", note, can_draft: { ok: false, why: "This stream has already aired." } });
    await mount();
    expect([said(), document.querySelectorAll(".vp-note.is-err").length, key("draft"), key("publish")]).toEqual(["This stream has already aired.", shown, null, null]);
  });
  it("is not there for a stream that the server does not know, has no event, or has aired", async () => {
    server.now = null;
    await mount();
    expect($(".sd")).toBeNull();
    server.now = view();
    schedule.select("ae-2027-01-21");
    await settle();
    expect($(".sd")).toBeNull();
    unmount();
    forgetDetails();
    details[KEY] = detail({ days: -1 });
    await mount();
    schedule.select(KEY);
    await settle();
    expect($(".sd")).toBeNull();
  });
});

describe("where the box shows", () => {
  it("only while the videos card is on", async () => {
    let videos: { videos: [] } | null = null;
    const videosFake: VideosAdapter = { other: "Steve", list: async () => videos, read: vi.fn(), answer: vi.fn(), picture: async () => "", describe: String, conflict: () => null, status: () => null };
    const board = document.createElement("div");
    const card = document.createElement("div");
    card.dataset.card = "livestreams";
    card.append(livestreamsSection());
    board.append(card);
    const host = document.createElement("div");
    document.body.append(host);
    const stop = mountSocialTab(host, { context: null, needs: document.createElement("div"), board, now: () => NOW, readReviews: async () => null, videos: videosFake, details: calls });
    activateLivestreams({} as ExtensionContext, card, streams());
    await settle();
    $('[data-open="place:streams"]').click();
    await settle();
    expect([$(".ls-det") !== null, $(".sd"), server.read.mock.calls.length]).toEqual([true, null, 0]);
    videos = { videos: [] };
    await vi.advanceTimersByTimeAsync(REVIEW_POLL_MS);
    expect($(".ls-det .sd")).not.toBeNull();
    videos = null;
    await vi.advanceTimersByTimeAsync(REVIEW_POLL_MS);
    expect($(".sd")).toBeNull();
    stop();
    deactivateLivestreams();
    resetSummary();
  });

  it("never on the streams site: its schedule adds nothing, and its bundle does not hold the box", async () => {
    const schedule = createSchedule({ adapter: streams() });
    document.body.append(schedule.root);
    schedule.setWidth(1400);
    schedule.setList(list, null);
    await settle();
    expect([$(".ls-det") !== null, $(".sd")]).toEqual([true, null]);
    schedule.stop();
    expect(siteBundle.length).toBeGreaterThan(10_000);
    expect(siteBundle).not.toContain("Put it on YouTube");
    expect(siteBundle).not.toContain("/v1/ae/videos/streams");
  });
});
