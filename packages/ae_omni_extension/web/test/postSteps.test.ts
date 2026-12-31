// The rules of the open post's steps and of its previous and next (2026-12-21). Invented posts only.
import { describe, expect, it } from "vitest";

import type { SocialSlotDetail, SocialView } from "../src/api";
import { nextLate, postNav } from "../src/social/postNav";
import { draftAsk, nextStep, postSteps, type StepFacts, type StepId, weeklyRun } from "../src/social/postSteps";

const NOW = Date.parse("2026-11-11T20:00:00Z");
const HOUR = 3_600_000;
const TZ = "America/Los_Angeles";
const slot = (fields: object = {}): SocialSlotDetail =>
  ({ id: "a", kind: "video", platform: "linkedin", channel: "ae", due: new Date(NOW).toISOString(), state: "planned", visual: { kind: "thumbnail" }, title: "Kettles", topic: null, draft: { text: "x", topic: null, by: "auto", edited: false }, ...fields }) as unknown as SocialSlotDetail;
const facts = (fields: Partial<StepFacts> = {}): StepFacts => ({ slot: slot(), tz: TZ, hasText: true, over: false, picture: "ready", size: "1,280 by 720", downloaded: false, linkTried: false, sheet: false, waiting: false, leadsTo: "calendar", ...fields });
const ids = (f: StepFacts) => postSteps(f).steps.map((s) => s.id);
const step = (f: StepFacts, id: StepId) => postSteps(f).steps.find((s) => s.id === id)!;
const COMMENT = { page: null, word: null, video: null, first_comment: { text: "links", full: true }, draft_has_link: false };

describe("postSteps", () => {
  it("counts only the steps the post has", () => {
    expect([postSteps(facts({ slot: slot({ collab_steps: COMMENT }) })).heading, ids(facts({ slot: slot({ collab_steps: COMMENT }) }))]).toEqual(["Post it in four steps", ["picture", "open", "comment", "posted"]]);
    expect([postSteps(facts()).heading, ids(facts())]).toEqual(["Post it in three steps", ["picture", "open", "posted"]]);
    expect(ids(facts({ picture: "none", slot: slot({ visual: undefined }) }))).toEqual(["open", "posted"]);
    expect(ids(facts({ sheet: true }))).toEqual(["share", "posted"]);
  });

  it("keeps the first comment's row, off, while a check of the changed text runs", () => {
    const check = { state: "queued", error: null, at: null, stale: true, hashtags: [] };
    for (const state of ["queued", "claimed"]) expect(step(facts({ slot: slot({ check: { ...check, state } }) }), "comment")).toMatchObject({ off: true, sub: "Waits for the fact check" });
    expect(ids(facts({ slot: slot({ check: { ...check, state: "done" } }) }))).not.toContain("comment");
  });

  it("never offers to copy a picture into a YouTube post, and says its text is pasted there", () => {
    const f = facts({ slot: slot({ platform: "yt_community" }) });
    expect(ids(f)).toEqual(["open", "picture", "posted"]);
    expect([step(f, "picture").title, step(f, "open").sub]).toEqual(["Download the picture", "The text is copied: paste it there"]);
  });

  it("gives a collaborator's Short its video file in place of a picture", () => {
    const f = facts({ slot: slot({ visual_label: "video_file", collab_steps: { ...COMMENT, video: { name: "a.mp4", url: null } } }) });
    expect(ids(f)).toEqual(["video", "open", "comment", "posted"]);
    expect([step(f, "video").off, step(f, "video").sub]).toEqual([true, expect.stringMatching(/archive/i)]);
  });

  it("says why a step cannot be pressed", () => {
    expect([step(facts({ hasText: false }), "open").off, step(facts({ hasText: false }), "open").sub]).toEqual([true, "Needs text"]);
    expect([step(facts({ over: true }), "open").off, step(facts({ over: true }), "open").sub]).toEqual([true, "Over 3,000 characters"]);
    const later = facts({ picture: "none", slot: slot({ visual: undefined, visual_note: "The picture shows once the video is public." }) });
    expect([step(later, "picture").off, step(later, "picture").sub]).toEqual([true, "Once the video is public, Wed Nov 11"]);
  });

  it("highlights one step: the first open one after the last one done", () => {
    const { steps } = postSteps(facts({ slot: slot({ collab_steps: COMMENT }) }));
    expect(nextStep(steps, new Set())).toBe("picture");
    expect(nextStep(steps, new Set<StepId>(["open"]))).toBe("comment");
    expect(nextStep(steps, new Set<StepId>(["picture", "open", "comment"]))).toBe("posted");
    // A picture still loading keeps its turn; one that cannot be had yet does not.
    expect(nextStep(postSteps(facts({ picture: "loading" })).steps, new Set())).toBe("picture");
    expect(nextStep(postSteps(facts({ picture: "none", slot: slot({ visual: undefined, visual_note: "Once the video is public" }) })).steps, new Set())).toBe("open");
  });
});

describe("who the server drafts for", () => {
  it("is the owner's own planned post with a topic, and no other", () => {
    expect(draftAsk(slot({ kind: "own", topic: " Kettles ", draft: null }))?.topic).toBe("Kettles");
    expect(draftAsk(slot({ kind: "own", topic: "Kettles", state: "skipped", draft: null }))).toBeNull();
    expect(draftAsk(slot({ kind: "own", topic: "Kettles", draft: { text: "mine", topic: null, by: "reid", edited: true } }))).toBeNull();
    expect(draftAsk(slot({ kind: "own", topic: null, draft: null }))).toBeNull();
    // Every kind the weekly run drafts can be asked for, from its own subject (2026-12-21).
    expect(draftAsk(slot({ kind: "tool", topic: "Kettles", draft: null }))).toEqual({ topic: "", pictures: true });
    expect(draftAsk(slot({ kind: "expert", topic: "An old draft's topic", draft: null }))).toEqual({ topic: "", pictures: true });
    for (const kind of ["video", "short", "live"] as const) expect(draftAsk(slot({ kind, draft: null }))).toEqual({ topic: "", pictures: false });
    expect(draftAsk(slot({ kind: "video", platform: "yt_community", draft: null }))).toEqual({ topic: "", pictures: false });
    expect(draftAsk(slot({ kind: "video", draft: { text: "mine", topic: null, by: "reid", edited: true } }))).toBeNull();
    expect(draftAsk(slot({ kind: "community", draft: null }))).toBeNull();
  });

  it("the weekly run takes a post seven days before it is due", () => {
    expect(weeklyRun(slot({ due: new Date(NOW + 10 * 24 * HOUR).toISOString() }), NOW, TZ)).toBe("The weekly run drafts it from Sat Nov 14.");
    expect(weeklyRun(slot(), NOW, TZ)).toBe("The next weekly run drafts it.");
  });
});

describe("previous and next", () => {
  const at = (id: string, hours: number, fields: object = {}) => slot({ id, due: new Date(NOW + hours * HOUR).toISOString(), ...fields });
  const view = { rules: { tz: TZ }, slots: [at("n2", 48), at("l3", -1), at("l1", -30), at("l2", -5, { channel: "hc" }), at("gone", -2, { state: "posted" }), at("n1", 24)] } as unknown as SocialView;

  it("walks the late posts while the post is late, for the channel chosen", () => {
    expect(postNav(view, "all", "l2", NOW)).toEqual({ label: "2 of 3 late", prev: "l1", next: "l3" });
    expect(postNav(view, "ae", "l3", NOW)).toEqual({ label: "2 of 2 late", prev: "l1", next: null });
  });

  it("walks the calendar's order otherwise, under the post's day", () => {
    expect(postNav(view, "all", "n1", NOW)).toEqual({ label: "Thursday, Nov 12", prev: "l3", next: "n2" });
    expect(postNav(view, "all", "missing", NOW)).toEqual({ label: "Post", prev: null, next: null });
  });

  it("from a posted post goes to the nearest planned ones, and posts due together keep the calendar's order", () => {
    expect(postNav(view, "all", "gone", NOW)).toMatchObject({ prev: "l2", next: "l3" });
    expect(postNav({ ...view, slots: [at("z", 5), at("skip", 5, { state: "skipped" }), at("a", 5)] } as never, "all", "z", NOW)).toMatchObject({ prev: null, next: "a" });
  });

  it("goes on to the next late post, then round to the oldest, then nowhere", () => {
    expect(nextLate(view, "all", "l1", NOW)).toBe("l2");
    expect(nextLate(view, "all", "l3", NOW)).toBe("l1");
    expect(nextLate({ ...view, slots: [at("l1", -1), at("n1", 30)] }, "all", "l1", NOW)).toBeNull();
  });

  it("goes on to a post due today that is not late yet, and never to a later day's", () => {
    const today = { ...view, slots: [at("l1", -1), at("n1", 5), at("n2", 30)] };
    expect([nextLate(today, "all", "l1", NOW), nextLate(today, "all", "n1", NOW)]).toEqual(["n1", "l1"]);
    expect(nextLate({ ...view, slots: [at("n1", 5), at("n2", 30)] }, "all", "n1", NOW)).toBeNull();
    expect(step(facts({ leadsTo: "late" }), "posted").sub).toBe("Then the next post due opens");
  });
});
