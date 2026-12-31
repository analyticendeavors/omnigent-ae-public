// Draft it for me (Social phase 3, 2026-12-04): the composer's topic box and the body it sends,
// the editor's request line with its 20 s poll (stopped when the editor closes or the post
// changes, never reloading over unsaved edits), Cancel and Try again, and the list row's
// "Drafting…".

import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SocialDraftRequest, SocialSlot, SocialSlotDetail, SocialView } from "../src/api";
import { newPostBody } from "../src/socialComposer";
import { resetComposerKept } from "../src/social/newPost";
import { resetSavers } from "../src/social/postSave";
import { DRAFT_POLL_MS, requestLine } from "../src/social/postText";
import { rowMeta } from "../src/socialPanes";
import { closeSocialView, openSocialView } from "../src/socialView";
import { resetTiles } from "../src/tiles";

const sdk = vi.hoisted(() => ({ defineExtension: vi.fn() }));
vi.mock("@omnigent/extension-sdk", () => sdk);
vi.mock("../src/lot", () => ({ copyText: vi.fn(async () => true) }));

const NOW = Date.parse("2026-11-11T20:00:00Z"); // Wed Nov 11, 12:00 PM in Los Angeles
const HOUR = 3_600_000;
const TZ = "America/Los_Angeles";
const at = (hours: number) => new Date(NOW + hours * HOUR).toISOString();
const TOPIC = "Why a weekly plan beats a daily one";
const SID = "new-own-20261112-abc123";

const slot = (id: string, hours: number, fields: Partial<SocialSlot> = {}): SocialSlot => ({
  id,
  kind: "expert",
  platform: "linkedin",
  channel: null,
  anchor: null,
  due: at(hours),
  skippable: false,
  state: "planned",
  rescheduled: false,
  orphan: false,
  draft_error: null,
  title: null,
  tool: null,
  has_draft: false,
  draft_preview: null,
  topic: null,
  draft_by: null,
  posted: null,
  ...fields,
});

const request = (state: SocialDraftRequest["state"], fields: Partial<SocialDraftRequest> = {}): SocialDraftRequest => ({
  state,
  topic: TOPIC,
  pictures: true,
  requested_at: at(-0.1),
  claimed_at: state === "queued" || state === "expired" ? null : "2026-11-11T22:05:00Z",
  error: null,
  ...fields,
});

const own = (req: SocialDraftRequest | null, fields: Partial<SocialSlotDetail> = {}): SocialSlotDetail => ({
  ...slot(SID, 21, { kind: "own", channel: "ae", draft_request: req }),
  draft: null,
  ...fields,
});

const drafted = (): SocialSlotDetail =>
  own(request("done"), { has_draft: true, draft_by: "auto", draft: { text: "The box's draft", topic: null, by: "auto", edited: false } });

function view(slots: SocialSlot[]): SocialView {
  return {
    rules: {
      video_li: true,
      video_community: true,
      short_li: true,
      short_li_days: 3,
      live_li: true,
      tool_every_days: 7,
      expert_per_week: 1,
      expert_weekday: 2,
      li_weekly_target: 3,
      gap_days: 7,
      alarm_hhmm: "09:00",
      tz: TZ,
    },
    tools: [],
    uploads_meta: { ae: { read_at: at(-0.5), ok: true, error: null, count: 0 }, hc: { read_at: at(-0.5), ok: true, error: null, count: 0 } },
    gaps: {
      ae: { read_failed: false, error: null, stale: false, upload_gap: false },
      hc: { read_failed: false, error: null, stale: false, upload_gap: false },
    },
    score: {
      week_posted: 0,
      week_target: 3,
      on_pace: true,
      promoted: 0,
      promoted_of: 0,
      missed: 0,
      streak: 0,
      best_streak: 0,
      on_time_pct: null,
      on_time_of: 0,
      community_30d: { posted: 0, total: 0 },
      weeks: [],
      first_week: false,
      unposted: [],
      unposted_total: 0,
      rotation: [],
      pace: { ae: { long: 0, short: 0, live: 0 }, hc: { long: 0, short: 0, live: 0 } },
    },
    slots,
    slot_count: slots.length,
    truncated: false,
    channel_ids: { ae: "UCexampleChannelOne", hc: "UCexampleChannelTwo" },
  } as SocialView;
}

type Call = { method: string; path: string; body?: unknown };
function stub(handler: (call: Call) => unknown) {
  const request = vi.fn(async (call: Call) => ({ ok: true, status: 200, body: handler(call) }));
  const context = {
    view: "fabric",
    server: { request },
    navigation: { openExternal: vi.fn(async () => undefined) },
    storage: { user: { get: vi.fn(async () => undefined), set: vi.fn(async () => undefined) } },
  } as unknown as ExtensionContext;
  return { context, request };
}

const flush = () => vi.advanceTimersByTimeAsync(0);
const q = (sel: string) => document.querySelector<HTMLElement>(sel);
const all = (sel: string) => [...document.querySelectorAll<HTMLElement>(sel)];
const btn = (label: string) => all("button").find((b) => b.textContent === label) as HTMLButtonElement;
const slotReads = (calls: Array<[Call]>) => calls.filter(([c]) => c.path === "/v1/ae/social/slot").length;

beforeEach(() => {
  resetSavers();
  resetComposerKept();
  resetTiles();
  document.body.replaceChildren();
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  closeSocialView();
  vi.useRealTimers();
});

describe("the composer's Draft it for me box", () => {
  const base = { kind: "own" as const, where: "ae-li" as const, due: NOW + 24 * HOUR, text: "", tool: null, video: null };

  it("sends an own post with empty text and the topic, pictures only on LinkedIn without a picture of yours", () => {
    expect(newPostBody({ ...base, topic: `  ${TOPIC} ` }, NOW, true)).toEqual({
      kind: "own",
      platform: "linkedin",
      channel: "ae",
      due: "2026-11-12T20:00:00.000Z",
      text: "",
      topic: TOPIC,
      pictures: true,
    });
    expect(newPostBody({ ...base, topic: TOPIC, where: "hc-yt" }, NOW, true)).toMatchObject({ topic: TOPIC, pictures: false });
    expect(newPostBody({ ...base, topic: TOPIC, ownPicture: true }, NOW, true)).toMatchObject({ pictures: false });
    // Text wins: the topic is not sent with words of your own.
    expect(newPostBody({ ...base, text: "Mine", topic: TOPIC }, NOW, true)).not.toHaveProperty("topic");
    expect(newPostBody(base, NOW, true)).toContain("or type an idea and press Draft it for me");
    expect(newPostBody({ ...base, topic: "x".repeat(201) }, NOW, true)).toBe("Keep the topic to 200 characters.");
  });

  it("sends the topic only from the Draft button, and refuses invisible characters in it", () => {
    // Add to plan and Post now never queue a request: an own post with no text is refused.
    expect(newPostBody({ ...base, topic: TOPIC }, NOW)).toBe("Write the post's text first, or press Draft it for me to have the box write it.");
    const typed = newPostBody({ ...base, text: "Mine", topic: TOPIC }, NOW);
    expect(typed).not.toHaveProperty("topic");
    expect(typed).not.toHaveProperty("pictures");
    expect(newPostBody({ ...base, topic: "Plans\u200bthat work" }, NOW, true)).toBe("Keep the topic to one line of plain text.");
    expect(newPostBody({ ...base, topic: "Plans\u200dthat work" }, NOW, true)).toBe("Keep the topic to one line of plain text.");
  });

  const openComposer = () => {
    const s = stub((call) => (call.path === "/v1/ae/social/new" ? own(request("queued")) : own(request("queued"))));
    openSocialView(s.context, view([]), null, vi.fn(async () => undefined));
    btn("New post").click();
    return s;
  };

  it("stands above every other choice, says what will be used, and drafts an idea only as an own post", async () => {
    const { request: req } = openComposer();
    const line = () => q(".st-np-line-t")?.textContent ?? "";
    const draft = q(".sv-nc-draft") as HTMLButtonElement;
    const sent = () => req.mock.calls.some(([c]) => (c as { path: string }).path === "/v1/ae/social/new");
    expect((q(".st-np-fold") as HTMLElement).hidden).toBe(true);
    expect(line()).toMatch(/^AE LinkedIn, your own post, \w{3} \w{3} \d+, 9:00 AM$/);
    expect((q(".sv-nc-topic") as HTMLInputElement).maxLength).toBe(200);
    expect(draft.textContent).toBe("Draft it for me");
    expect(q(".sv-nc-draft-hint")?.textContent).toBe("Drafting starts within 5 minutes. Text takes about a minute, pictures about two. You can leave this page meanwhile.");
    draft.click();
    expect(q(".sv-ed-status")?.textContent).toContain("Type your idea first");
    expect(document.activeElement).toBe(q(".sv-nc-topic"));
    (all(".sv-nc-opt").find((b) => b.dataset.value === "ae-yt") as HTMLButtonElement).click();
    expect(line()).toContain("AE YouTube Community, your own post");
    expect(q(".sv-nc-draft-hint")?.textContent).toContain("Text takes about a minute. You");
    (all(".sv-nc-opt").find((b) => b.textContent === "Expert") as HTMLButtonElement).click();
    expect(line()).toContain("AE LinkedIn, an expert post");
    draft.click();
    expect(q(".sv-ed-status")?.textContent).toContain("Choose Own post under Kind");
    expect((q(".st-np-fold") as HTMLElement).hidden).toBe(false);
    await flush();
    expect(sent()).toBe(false);
  });

  it("saves the post with the topic and opens it in the editor with its queued line", async () => {
    const { request: req } = openComposer();
    const topic = q(".sv-nc-topic") as HTMLInputElement;
    topic.value = TOPIC;
    topic.dispatchEvent(new Event("input"));
    const draft = q(".sv-nc-draft") as HTMLButtonElement;
    expect(draft.disabled).toBe(false);
    draft.click();
    await flush();
    await flush();
    const sent = req.mock.calls.map(([c]) => c).find((c) => c.path === "/v1/ae/social/new");
    expect(sent?.body).toMatchObject({ kind: "own", text: "", topic: TOPIC, pictures: true });
    await vi.waitFor(() => expect(q(".sv-editor")?.dataset.slot).toBe(SID));
    await vi.waitFor(() => expect(q(".sv-ed-req")?.textContent).toContain("Queued: the box picks this up within 5 minutes"));
  });

  it("Add to plan with only a topic saves nothing and points at the Draft button", async () => {
    const { request: req } = openComposer();
    const topic = q(".sv-nc-topic") as HTMLInputElement;
    topic.value = TOPIC;
    topic.dispatchEvent(new Event("input"));
    btn("Add to plan").click();
    await flush();
    expect(req.mock.calls.some(([c]) => c.path === "/v1/ae/social/new")).toBe(false);
    expect(q(".sv-nc-say.is-error")?.textContent).toContain("press Draft it for me");
  });

  it("will not draft over text you typed", () => {
    openComposer();
    const topic = q(".sv-nc-topic") as HTMLInputElement;
    topic.value = TOPIC;
    topic.dispatchEvent(new Event("input"));
    const area = q(".sv-editor .sv-ed-text") as HTMLTextAreaElement;
    area.value = "My own words";
    area.dispatchEvent(new Event("input"));
    expect((q(".sv-nc-draft") as HTMLButtonElement).disabled).toBe(true);
    expect(q(".sv-nc-draft-hint")?.textContent).toContain("Clear the text");
  });
});

describe("the editor's request line", () => {
  it("says what the request is doing, in each state", () => {
    const line = (state: SocialDraftRequest["state"], fields: Partial<SocialDraftRequest> = {}) => requestLine(own(request(state, fields)), TZ);
    expect(line("queued")).toEqual({ text: "Queued: the box picks this up within 5 minutes", tone: "info", action: "cancel" });
    expect(line("claimed")?.text).toBe("Drafting text and pictures, started 2:05 PM");
    expect(line("claimed", { pictures: false })?.text).toBe("Drafting text, started 2:05 PM");
    expect(line("done")).toBeNull();
    expect(line("failed", { error: "the model did not answer" })).toEqual({ text: "Could not draft: the model did not answer", tone: "error", action: "retry" });
    expect(line("lost")).toMatchObject({ text: "Could not draft: the box stopped answering", action: "retry" });
    expect(line("expired")).toEqual({ text: "Expired: the box did not pick this up in a day", tone: "error", action: "retry" });
    expect(requestLine(own(null), TZ)).toBeNull();
  });

  const openPost = (answers: SocialSlotDetail[], extra: (call: Call) => unknown = () => ({ ok: true })) => {
    let n = 0;
    const s = stub((call) => {
      if (call.path === "/v1/ae/social/slot") return answers[Math.min(n++, answers.length - 1)];
      return extra(call);
    });
    const first = answers[0];
    openSocialView(s.context, view([first, slot("li-expert-2026w46-1", 30)]), null, vi.fn(async () => undefined));
    (q(`.sv-lrow[data-slot='${SID}']`) as HTMLButtonElement).click();
    return s;
  };

  it("polls every 20 s while queued or drafting and loads the draft when it lands", async () => {
    const { request: req } = openPost([own(request("queued")), own(request("queued")), own(request("claimed")), drafted()]);
    await vi.waitFor(() => expect(q(".sv-ed-req")?.textContent).toContain("Queued"));
    expect(slotReads(req.mock.calls)).toBe(1);
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS);
    expect(slotReads(req.mock.calls)).toBe(2);
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS);
    await vi.waitFor(() => expect(q(".sv-ed-req")?.textContent).toContain("Drafting text and pictures, started 2:05 PM"));
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS);
    await vi.waitFor(() => expect((q(".sv-editor .sv-ed-text") as HTMLTextAreaElement).value).toBe("The box's draft"));
    const reads = slotReads(req.mock.calls);
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS * 3);
    expect(slotReads(req.mock.calls)).toBe(reads); // done: no more polling
  });

  it("never reloads over unsaved edits: it offers Load it", async () => {
    openPost([own(request("claimed")), drafted()]);
    await vi.waitFor(() => expect(q(".sv-ed-req")?.textContent).toContain("Drafting"));
    const area = q(".sv-editor .sv-ed-text") as HTMLTextAreaElement;
    area.value = "Typing my own start";
    area.dispatchEvent(new Event("input"));
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS);
    await vi.waitFor(() => expect(q(".sv-ed-req")?.textContent).toContain("The draft is ready"));
    expect(area.value).toBe("Typing my own start");
    btn("Load it").click();
    await vi.waitFor(() => expect((q(".sv-editor .sv-ed-text") as HTMLTextAreaElement).value).toBe("The box's draft"));
  });

  it("stops polling when the editor closes or another post opens", async () => {
    const { request: req } = openPost([own(request("queued"))]);
    await vi.waitFor(() => expect(q(".sv-ed-req")?.textContent).toContain("Queued"));
    (q(".sv-lrow[data-slot='li-expert-2026w46-1']") as HTMLButtonElement).click();
    await flush();
    const reads = req.mock.calls.filter(([c]) => c.path === "/v1/ae/social/slot" && (c.body as { id: string }).id === SID).length;
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS * 3);
    expect(req.mock.calls.filter(([c]) => c.path === "/v1/ae/social/slot" && (c.body as { id: string }).id === SID).length).toBe(reads);
    closeSocialView();
    await vi.advanceTimersByTimeAsync(DRAFT_POLL_MS * 3);
    expect(req.mock.calls.filter(([c]) => c.path === "/v1/ae/social/slot" && (c.body as { id: string }).id === SID).length).toBe(reads);
  });

  it("Cancel calls the cancel route while queued", async () => {
    const { request: req } = openPost([own(request("queued")), own(null)]);
    await vi.waitFor(() => expect(btn("Cancel")).toBeTruthy());
    btn("Cancel").click();
    await vi.waitFor(() => expect(req.mock.calls.some(([c]) => c.path === "/v1/ae/social/draft-request/cancel")).toBe(true));
    const sent = req.mock.calls.map(([c]) => c).find((c) => c.path === "/v1/ae/social/draft-request/cancel");
    expect(sent?.body).toEqual({ id: SID });
    await vi.waitFor(() => expect(q(".sv-ed-req")?.hidden).toBe(true));
  });

  it("Try again asks for the same topic after a failure or an expiry", async () => {
    for (const state of ["failed", "expired", "lost"] as const) {
      closeSocialView();
      const { request: req } = openPost([own(request(state, { error: state === "failed" ? "model error" : null })), own(request("queued"))], () => own(request("queued")));
      await vi.waitFor(() => expect(btn("Try again")).toBeTruthy());
      btn("Try again").click();
      await vi.waitFor(() => expect(req.mock.calls.some(([c]) => c.path === "/v1/ae/social/draft-request")).toBe(true));
      const sent = req.mock.calls.map(([c]) => c).find((c) => c.path === "/v1/ae/social/draft-request");
      expect(sent?.body).toEqual({ id: SID, topic: TOPIC, pictures: true });
      await vi.waitFor(() => expect(q(".sv-ed-req")?.textContent).toContain("Queued"));
    }
  });
});

describe("the list row", () => {
  it("shows Drafting… while the request is queued or drafting", () => {
    const row = (req: SocialDraftRequest | null, state: SocialSlot["state"] = "planned") => rowMeta(slot(SID, 21, { kind: "own", channel: "ae", state, draft_request: req }), NOW, TZ);
    expect(row(request("queued"))).toMatch(/ · Drafting…$/);
    expect(row(request("claimed"))).toMatch(/ · Drafting…$/);
    expect(row(request("done"))).not.toContain("Drafting");
    expect(row(request("failed"))).not.toContain("Drafting");
    expect(row(null)).not.toContain("Drafting");
    expect(row(request("queued"), "skipped")).not.toContain("Drafting");
  });
});
